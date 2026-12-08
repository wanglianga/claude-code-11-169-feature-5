"""售后退换货领域服务。

落实的唯一库存协议：**APPROVE_RESERVE_V1 —— 客服批准换货申请的同一事务内，
把同款同规格替换件从可售库存原子转为「预留」**。
- 预留(reserved)是对在库(on_hand)的承诺性占用，不等于出库；
- 撤销只释放本申请名下尚未消耗的预留；
- 替换件真实出库时才同时扣减 on_hand 与 reserved；
- 批准时若可售不足，则登记 WAITING 预留与 FIFO 等待队列，明确「库存承诺尚未形成」，
  顾客须选择继续等待补货或明确改退款，绝不假称批准即保证现货。

所有金额单位：整数分。所有时间戳：ISO8601（演练剧本可传入脚本时间）。
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import Any

from . import db

# ---------------------------------------------------------------- 常量与错误

class BusinessError(Exception):
    def __init__(self, status_code: int, code: str, message: str, extra: dict | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra or {}


RMA_TERMINAL = {"COMPLETED", "CANCELLED", "CS_REJECTED", "DISPUTE_RESOLVED"}
CANCELABLE_STATES = {
    "SUBMITTED", "NEED_PROOF", "AWAIT_RETURN", "RETURN_IN_TRANSIT",
    "RETURN_ARRIVED", "WAIT_REPLACEMENT_STOCK",
}
INSPECTABLE_STATES = {"RETURN_ARRIVED"}
WINDOW_DAYS = 30  # 虚构商家售后期限


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12].upper()}"


def parse_ts(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def scn_ts(day_offset: int, hour: int = 9, minute: int = 0) -> str:
    """剧本脚本时间：以固定锚点 2026-12-01 00:00 +08:00 起按天偏移。"""
    base = datetime(2026, 12, 1, 0, 0, 0, tzinfo=db.CST)
    return (base + timedelta(days=day_offset, hours=hour, minutes=minute)).isoformat(timespec="seconds")


# ---------------------------------------------------------------- 通用辅助

def _event(conn, rma_id: str, action: str, ts: str, actor_id: str | None = "system",
           role: str | None = "system", detail: Any = None, run_id: str | None = None) -> None:
    conn.execute(
        "INSERT INTO rma_events(rma_id,ts,actor_id,role,action,detail,run_id) VALUES(?,?,?,?,?,?,?)",
        (rma_id, ts, actor_id, role, action, json.dumps(detail, ensure_ascii=False) if detail is not None else None, run_id),
    )


def _get_rma(conn, rma_id: str) -> dict:
    r = conn.execute("SELECT * FROM rmas WHERE id=?", (rma_id,)).fetchone()
    if r is None:
        raise BusinessError(404, "RMA_NOT_FOUND", f"售后单不存在: {rma_id}")
    return dict(r)


def _get_order(conn, order_id: str) -> dict:
    r = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if r is None:
        raise BusinessError(404, "ORDER_NOT_FOUND", f"订单不存在: {order_id}")
    return dict(r)


def insert_shipment(conn, *, sid: str, run_id: str | None, kind: str, tracking_no: str, status: str,
                   qty: int, ts: str, item_ids: list[str] | str | None = None,
                   rma_id: str | None = None, order_id: str | None = None,
                   carrier: str = "本地演练承运（无真实快递）", handed_at: str | None = None,
                   arrived_at: str | None = None, delivered_at: str | None = None,
                   actor_id: str | None = None, note: str | None = None) -> dict:
    if item_ids is None:
        item_json = "[]"
    elif isinstance(item_ids, str):
        item_json = item_ids
    else:
        item_json = json.dumps(item_ids, ensure_ascii=False)
    conn.execute(
        "INSERT INTO shipments(id,run_id,kind,rma_id,order_id,carrier,tracking_no,status,item_ids,qty,"
        "created_at,handed_at,arrived_at,delivered_at,actor_id,note) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (sid, run_id, kind, rma_id, order_id, carrier, tracking_no, status, item_json, qty,
         ts, handed_at, arrived_at, delivered_at, actor_id, note),
    )
    return dict(conn.execute("SELECT * FROM shipments WHERE id=?", (sid,)).fetchone())


def rma_detail(rma_id: str) -> dict[str, Any]:
    with db.txn() as conn:
        return rma_detail_conn(conn, rma_id)


def rma_detail_conn(conn, rma_id: str) -> dict[str, Any]:
    rma = _get_rma(conn, rma_id)
    rma["items"] = db.rows_to_dicts(conn.execute("SELECT * FROM rma_items WHERE rma_id=? ORDER BY id", (rma_id,)).fetchall())
    rma["events"] = db.rows_to_dicts(conn.execute("SELECT * FROM rma_events WHERE rma_id=? ORDER BY id", (rma_id,)).fetchall())
    rma["shipments"] = db.rows_to_dicts(conn.execute("SELECT * FROM shipments WHERE rma_id=? ORDER BY created_at", (rma_id,)).fetchall())
    rma["refunds"] = db.rows_to_dicts(conn.execute("SELECT * FROM refunds WHERE rma_id=? ORDER BY created_at", (rma_id,)).fetchall())
    rma["reservations"] = db.rows_to_dicts(conn.execute("SELECT * FROM reservations WHERE rma_id=? ORDER BY id", (rma_id,)).fetchall())
    rma["reviews"] = db.rows_to_dicts(conn.execute("SELECT * FROM review_cases WHERE rma_id=? ORDER BY id", (rma_id,)).fetchall())
    order = _get_order(conn, rma["order_id"])
    rma["order"] = order
    rma["order_lines"] = db.rows_to_dicts(conn.execute("SELECT * FROM order_lines WHERE order_id=?", (order["id"],)).fetchall())
    cust = conn.execute("SELECT id,username,name,role FROM users WHERE id=?", (rma["customer_id"],)).fetchone()
    rma["customer"] = dict(cust) if cust else {"id": rma["customer_id"], "name": rma["customer_id"]}
    return rma


# ---------------------------------------------------------------- 库存台账

def stock_move(conn, sku_key: str, *, d_on_hand: int = 0, d_reserved: int = 0, d_quarantine: int = 0,
               reason: str, ref_type: str | None = None, ref_id: str | None = None,
               actor_id: str | None = None, note: str | None = None, ts: str | None = None,
               run_id: str | None = None) -> dict[str, int]:
    """在已持有 BEGIN IMMEDIATE 写锁的事务内移动库存桶并追加台账。"""
    ts = ts or db.now_iso()
    p = conn.execute("SELECT * FROM products WHERE sku_key=?", (sku_key,)).fetchone()
    if p is None:
        raise BusinessError(404, "SKU_NOT_FOUND", f"规格不存在: {sku_key}")
    no, nr, nq = p["stock_on_hand"] + d_on_hand, p["stock_reserved"] + d_reserved, p["stock_quarantine"] + d_quarantine
    if no < 0 or nr < 0 or nq < 0:
        raise BusinessError(409, "STOCK_NEGATIVE", f"库存桶不允许为负: {sku_key} -> on_hand={no}, reserved={nr}, quarantine={nq}")
    if no - nr < 0:
        raise BusinessError(409, "AVAILABLE_NEGATIVE", f"可售库存(在库-预留)不得为负: {sku_key} -> {no}-{nr}")
    conn.execute(
        "UPDATE products SET stock_on_hand=?, stock_reserved=?, stock_quarantine=? WHERE sku_key=?",
        (no, nr, nq, sku_key),
    )
    conn.execute(
        "INSERT INTO stock_ledger(ts,sku_key,delta_on_hand,delta_reserved,delta_quarantine,"
        "balance_on_hand,balance_reserved,balance_quarantine,reason,ref_type,ref_id,actor_id,note,run_id)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ts, sku_key, d_on_hand, d_reserved, d_quarantine, no, nr, nq, reason, ref_type, ref_id, actor_id, note, run_id),
    )
    return {"on_hand": no, "reserved": nr, "quarantine": nq, "available": no - nr}


def inventory_list() -> list[dict[str, Any]]:
    with db.txn() as conn:
        rows = db.rows_to_dicts(conn.execute("SELECT * FROM products ORDER BY sku_key").fetchall())
        for p in rows:
            p["available"] = p["stock_on_hand"] - p["stock_reserved"]
        return rows


def ledger_list(sku_key: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    with db.txn() as conn:
        if sku_key:
            rows = conn.execute("SELECT * FROM stock_ledger WHERE sku_key=? ORDER BY id DESC LIMIT ?", (sku_key, limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM stock_ledger ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return db.rows_to_dicts(rows)


def restock(sku_key: str, qty: int, actor_id: str = "admin", ts: str | None = None,
            note: str = "本地演练补货入库", run_id: str | None = None) -> dict[str, Any]:
    if qty <= 0:
        raise BusinessError(400, "BAD_QTY", "补货数量必须为正整数")
    ts = ts or db.now_iso()
    with db.txn() as conn:
        bal = stock_move(conn, sku_key, d_on_hand=qty, reason="RESTOCK", ref_type="restock",
                         ref_id=new_id("RS"), actor_id=actor_id, note=note, ts=ts, run_id=run_id)
        allocations = allocate_waitlist(conn, sku_key, ts, run_id)
        return {"sku_key": sku_key, "balances": bal, "allocations": allocations}


# ---------------------------------------------------------------- 等待队列与 FIFO 分配

def allocate_waitlist(conn, sku_key: str, ts: str, run_id: str | None = None) -> list[dict[str, Any]]:
    """库存释放/补货后，按创建顺序为等待队列分配：换货等待 -> 激活预留；销售等待 -> 真实出库交付。"""
    out: list[dict[str, Any]] = []
    entries = conn.execute(
        "SELECT * FROM waitlist WHERE sku_key=? AND status='WAITING' ORDER BY created_at ASC, id ASC", (sku_key,)
    ).fetchall()
    for w in entries:
        p = conn.execute("SELECT stock_on_hand, stock_reserved FROM products WHERE sku_key=?", (sku_key,)).fetchone()
        avail = p["stock_on_hand"] - p["stock_reserved"]
        if w["kind"] == "SALE":
            if avail < w["qty"]:
                continue
            order = _get_order(conn, w["ref_id"])
            stock_move(conn, sku_key, d_on_hand=-w["qty"], reason="SALE_ALLOC", ref_type="order", ref_id=order["id"],
                      note="等待队列分配出库", ts=ts, run_id=run_id)
            conn.execute("UPDATE orders SET status='DELIVERED', delivered_at=? WHERE id=?", (ts, order["id"]))
            line = conn.execute("SELECT * FROM order_lines WHERE order_id=? ORDER BY id LIMIT 1", (order["id"],)).fetchone()
            conn.execute("UPDATE order_lines SET delivered_qty=? WHERE id=?", (w["qty"], line["id"]))
            shipment_id = new_id("SHP")
            tracking = "YD" + uuid.uuid4().hex[:12].upper()
            for i in range(1, w["qty"] + 1):
                uid = new_id("U")
                conn.execute(
                    "INSERT INTO order_units(id,line_id,order_id,sku_key,unit_no,status,current_rma_id,run_id)"
                    " VALUES(?,?,?,?,?, 'DELIVERED',NULL,?)",
                    (uid, line["id"], order["id"], sku_key, f"{sku_key}-ALLOC-{i:02d}-{uid[-6:]}", run_id),
                )
            insert_shipment(conn, sid=shipment_id, run_id=run_id, kind="SALE_DELIVERY",
                            tracking_no=tracking, status="DELIVERED", qty=w["qty"], ts=ts,
                            order_id=order["id"], handed_at=ts, arrived_at=ts, delivered_at=ts,
                            actor_id="system", note="等待队列分配后本地即时妥投")
            conn.execute("UPDATE waitlist SET status='ALLOCATED', allocated_at=? WHERE id=?", (ts, w["id"]))
            out.append({"waitlist_id": w["id"], "kind": "SALE", "ref_id": order["id"], "qty": w["qty"], "shipment_id": shipment_id})
        else:  # EXCHANGE：ref_id 为 reservations.id
            rsv = conn.execute("SELECT * FROM reservations WHERE id=?", (w["ref_id"],)).fetchone()
            if rsv is None or rsv["status"] != "WAITING":
                conn.execute("UPDATE waitlist SET status='CANCELLED' WHERE id=?", (w["id"],))
                continue
            if avail < 1:
                continue
            stock_move(conn, sku_key, d_reserved=1, reason="EXCHANGE_RESERVE", ref_type="reservation", ref_id=rsv["id"],
                       note="补货/释放后按队列形成替换预留", ts=ts, run_id=run_id)
            conn.execute("UPDATE reservations SET status='ACTIVE', activated_at=? WHERE id=?", (ts, rsv["id"]))
            conn.execute("UPDATE waitlist SET status='ALLOCATED', allocated_at=? WHERE id=?", (ts, w["id"]))
            rma = _get_rma(conn, rsv["rma_id"])
            new_status = derive_rma_status(conn, rma)
            conn.execute("UPDATE rmas SET status=?, updated_at=? WHERE id=?", (new_status, ts, rma["id"]))
            _event(conn, rma["id"], "RESERVE_ALLOCATED", ts, "system", "system",
                   {"reservation_id": rsv["id"], "note": "等待队列分配，库存承诺此刻形成"}, run_id)
            out.append({"waitlist_id": w["id"], "kind": "EXCHANGE", "ref_id": rsv["id"], "rma_id": rma["id"]})
    return out


def derive_rma_status(conn, rma: dict) -> str:
    """根据验收/物流/预留事实推导非终态 RMA 状态。"""
    if rma["status"] in RMA_TERMINAL or rma["status"] in ("DISPUTE_REVIEW", "REFUND_PENDING", "REPLACEMENT_SHIPPED"):
        return rma["status"]
    items = conn.execute("SELECT * FROM rma_items WHERE rma_id=?", (rma["id"],)).fetchall()
    pending_reviews = conn.execute("SELECT COUNT(*) AS n FROM review_cases WHERE rma_id=? AND status='PENDING'", (rma["id"],)).fetchone()["n"]
    if pending_reviews:
        return "DISPUTE_REVIEW"
    passed = [i for i in items if i["inspect_status"] == "PASSED"]
    inspected_any = any(i["inspect_status"] != "PENDING" for i in items)
    if rma["type"] == "RETURN_REFUND" or rma["converted_to_refund"]:
        if passed:
            return "REFUND_PENDING"
        if inspected_any:
            return "DISPUTE_RESOLVED"
    if rma["type"] == "EXCHANGE" and not rma["converted_to_refund"]:
        if passed:
            rsvs = conn.execute(
                "SELECT rma_item_id, status FROM reservations WHERE rma_id=?", (rma["id"],)
            ).fetchall()
            rsv_by_item = {r["rma_item_id"]: r["status"] for r in rsvs}
            waiting = any(rsv_by_item.get(i["id"]) == "WAITING" for i in passed)
            if waiting:
                return "WAIT_REPLACEMENT_STOCK"
            return "REPLACEMENT_READY"
        if inspected_any:
            return "DISPUTE_RESOLVED"
    # 尚未验收：按退回物流进度
    arr = conn.execute("SELECT COUNT(*) AS n FROM shipments WHERE rma_id=? AND kind='RETURN' AND status IN ('ARRIVED','DELIVERED')", (rma["id"],)).fetchone()["n"]
    hand = conn.execute("SELECT COUNT(*) AS n FROM shipments WHERE rma_id=? AND kind='RETURN' AND status IN ('HANDED_OVER','ARRIVED','DELIVERED')", (rma["id"],)).fetchone()["n"]
    if arr:
        return "RETURN_ARRIVED"
    if hand:
        return "RETURN_IN_TRANSIT"
    return "AWAIT_RETURN"


# ---------------------------------------------------------------- 钱（本地演练支付/退款网关）

def add_money(conn, *, direction: str, amount_fen: int, kind: str, ref_type: str, ref_id: str,
              payer_user_id: str | None, actor_id: str | None = None, note: str | None = None,
              ts: str | None = None, idem_key: str | None = None, run_id: str | None = None) -> None:
    ts = ts or db.now_iso()
    try:
        conn.execute(
            "INSERT INTO money_ledger(ts,direction,amount_fen,kind,ref_type,ref_id,payer_user_id,actor_id,note,idempotency_key,run_id)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (ts, direction, amount_fen, kind, ref_type, ref_id, payer_user_id, actor_id, note, idem_key, run_id),
        )
    except sqlite3.IntegrityError:
        # 幂等键冲突 = 同一笔钱已记过账（如回执查询补记），不得重复入账
        if idem_key:
            return
        raise


def gateway_pay(conn, ref_no: str, amount_fen: int, mode: str, ts: str) -> dict[str, str]:
    """本地支付演练网关。mode: SUCCESS 正常回执；LOST 网关已扣款但回执丢失；FAILED 明确失败。"""
    existing = conn.execute("SELECT * FROM sim_gateway_txn WHERE ref_no=?", (ref_no,)).fetchone()
    if existing:
        return {"ref_no": ref_no, "state": existing["state"], "mode": existing["mode"]}
    if mode == "LOST":
        state = "SUCCESS"  # 网关侧真实处理成功，仅响应丢失
    elif mode == "FAILED":
        state = "FAILED"
    else:
        state = "SUCCESS"
    conn.execute(
        "INSERT INTO sim_gateway_txn(ref_no,amount_fen,state,mode,created_at,updated_at) VALUES(?,?,?,?,?,?)",
        (ref_no, amount_fen, state, mode, ts, ts),
    )
    return {"ref_no": ref_no, "state": state, "mode": mode}


def gateway_query(ref_no: str) -> dict[str, Any]:
    with db.txn() as conn:
        g = conn.execute("SELECT * FROM sim_gateway_txn WHERE ref_no=?", (ref_no,)).fetchone()
        if g is None:
            return {"ref_no": ref_no, "state": "NOT_FOUND"}
        return dict(g)


# ---------------------------------------------------------------- 商城下单（演练购买）

def create_purchase(customer_id: str, sku_key: str, qty: int = 1, *, ts: str | None = None,
                   run_id: str | None = None, order_id: str | None = None) -> dict[str, Any]:
    if qty <= 0:
        raise BusinessError(400, "BAD_QTY", "购买数量必须为正整数")
    ts = ts or db.now_iso()
    with db.txn() as conn:
        sku = conn.execute("SELECT * FROM products WHERE sku_key=?", (sku_key,)).fetchone()
        if sku is None:
            raise BusinessError(404, "SKU_NOT_FOUND", f"规格不存在: {sku_key}")
        order_id = order_id or new_id("O")
        payment_no = "PAY-" + uuid.uuid4().hex[:12].upper()
        total = sku["list_price_fen"] * qty
        conn.execute(
            "INSERT INTO orders(id,customer_id,payer_user_id,payment_no,status,total_fen,created_at,paid_at,delivered_at,delivery_proof,run_id)"
            " VALUES(?,?,?,?, 'PAID',?,?,?,NULL,NULL,?)",
            (order_id, customer_id, customer_id, payment_no, total, ts, ts, run_id),
        )
        add_money(conn, direction="IN", amount_fen=total, kind="PURCHASE", ref_type="order", ref_id=order_id,
                  payer_user_id=customer_id, actor_id=customer_id, note="商城购买（本地演练支付成功）", ts=ts,
                  idem_key=f"MONEY:PURCHASE:{order_id}", run_id=run_id)
        line_id = new_id("L")
        conn.execute(
            "INSERT INTO order_lines(id,order_id,sku_key,product_title,model,spec_name,unit_price_fen,qty,delivered_qty,run_id)"
            " VALUES(?,?,?,?,?,?,?,?,0,?)",
            (line_id, order_id, sku_key, sku["title"], sku["model"], sku["spec_name"], sku["list_price_fen"], qty, run_id),
        )
        avail = sku["stock_on_hand"] - sku["stock_reserved"]
        if avail >= qty:
            stock_move(conn, sku_key, d_on_hand=-qty, reason="SALE_OUT", ref_type="order", ref_id=order_id,
                       actor_id=customer_id, note="正常销售出库", ts=ts, run_id=run_id)
            conn.execute("UPDATE orders SET status='DELIVERED', delivered_at=? WHERE id=?", (ts, order_id))
            conn.execute("UPDATE order_lines SET delivered_qty=? WHERE id=?", (qty, line_id))
            shipment_id = new_id("SHP")
            tracking = "YD" + uuid.uuid4().hex[:12].upper()
            for i in range(1, qty + 1):
                uid = new_id("U")
                conn.execute(
                    "INSERT INTO order_units(id,line_id,order_id,sku_key,unit_no,status,current_rma_id,run_id)"
                    " VALUES(?,?,?,?,?, 'DELIVERED',NULL,?)",
                    (uid, line_id, order_id, sku_key, f"{sku_key}-NEW-{i:02d}-{uid[-6:]}", run_id),
                )
            insert_shipment(conn, sid=shipment_id, run_id=run_id, kind="SALE_DELIVERY",
                            tracking_no=tracking, status="DELIVERED", qty=qty, ts=ts,
                            order_id=order_id, handed_at=ts, arrived_at=ts, delivered_at=ts,
                            actor_id="system", note="本地演练支付后即时妥投")
            return {"order_id": order_id, "allocated": True, "status": "DELIVERED", "shipment_id": shipment_id,
                    "available_after": avail - qty}
        wid = new_id("WL")
        conn.execute(
            "INSERT INTO waitlist(id,run_id,sku_key,kind,ref_id,rma_id,qty,status,created_at)"
            " VALUES(?,?,?, 'SALE',?,NULL,?,'WAITING',?)",
            (wid, run_id, sku_key, order_id, qty, ts),
        )
        conn.execute("UPDATE orders SET status='WAIT_STOCK' WHERE id=?", (order_id,))
        return {"order_id": order_id, "allocated": False, "status": "WAIT_STOCK", "waitlist_id": wid, "available_now": avail}


def list_orders(customer_id: str | None = None) -> list[dict[str, Any]]:
    with db.txn() as conn:
        if customer_id:
            orders = conn.execute("SELECT * FROM orders WHERE customer_id=? ORDER BY created_at DESC", (customer_id,)).fetchall()
        else:
            orders = conn.execute("SELECT * FROM orders ORDER BY created_at DESC").fetchall()
        result = []
        for o in orders:
            d = dict(o)
            d["lines"] = db.rows_to_dicts(conn.execute("SELECT * FROM order_lines WHERE order_id=?", (o["id"],)).fetchall())
            d["units"] = db.rows_to_dicts(conn.execute("SELECT * FROM order_units WHERE order_id=?", (o["id"],)).fetchall())
            d["shipments"] = db.rows_to_dicts(conn.execute("SELECT * FROM shipments WHERE order_id=?", (o["id"],)).fetchall())
            result.append(d)
        return result


# ---------------------------------------------------------------- 售后申请

def apply_rma(customer_id: str, order_id: str, unit_ids: list[str], rma_type: str,
              reason: str | None = None, proof_text: str | None = None, *,
              ts: str | None = None, run_id: str | None = None, rma_id: str | None = None) -> dict[str, Any]:
    if rma_type not in ("RETURN_REFUND", "EXCHANGE"):
        raise BusinessError(400, "BAD_TYPE", "售后类型必须是 RETURN_REFUND 或 EXCHANGE")
    if not unit_ids:
        raise BusinessError(400, "NO_ITEMS", "请至少选择一个具体件")
    if len(set(unit_ids)) != len(unit_ids):
        raise BusinessError(400, "DUP_UNIT", "同一具体件不能在一张申请内重复选择")
    ts = ts or db.now_iso()
    with db.txn() as conn:
        order = _get_order(conn, order_id)
        if order["customer_id"] != customer_id:
            raise BusinessError(403, "NOT_OWNER", "只能为本人订单申请售后")
        units = []
        for uid in unit_ids:
            u = conn.execute("SELECT * FROM order_units WHERE id=?", (uid,)).fetchone()
            if u is None or u["order_id"] != order_id:
                raise BusinessError(404, "UNIT_NOT_FOUND", f"具体件不存在或不属于该订单: {uid}")
            units.append(dict(u))
        skus = {u["sku_key"] for u in units}
        if len(skus) > 1:
            raise BusinessError(400, "SPEC_MIX", "一张退换申请只能包含同一精确规格(SKU)的具体件；同型号不同规格不可混用")
        for u in units:
            if u["status"] != "DELIVERED" or u["current_rma_id"]:
                open_rma = conn.execute(
                    "SELECT r.id FROM rma_items ri JOIN rmas r ON r.id=ri.rma_id "
                    "WHERE ri.unit_id=? AND r.status NOT IN ('CANCELLED','CS_REJECTED') LIMIT 1", (u["id"],)
                ).fetchone()
                ref = open_rma["id"] if open_rma else u["current_rma_id"]
                raise BusinessError(409, "UNIT_OCCUPIED", f"具体件 {u['unit_no']} 已占用在未结束售后单 {ref} 中，不能重复申请",
                                    {"unit_id": u["id"], "rma_id": ref})
        if not order["delivered_at"] and not (proof_text and proof_text.strip()):
            raise BusinessError(400, "PROOF_REQUIRED",
                                "该订单交付日期未知：必须先补证（物流签收凭证/交付证明），不得改用下单日期作为交付日期")
        rma_id = rma_id or new_id("RMA")
        conn.execute(
            "INSERT INTO rmas(id,run_id,customer_id,order_id,payer_user_id,type,reason,status,delivery_known,"
            "proof_text,proof_submitted_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?, 'SUBMITTED',?,?,?,?,?)",
            (rma_id, run_id, customer_id, order_id, order["payer_user_id"], rma_type, reason,
             1 if order["delivered_at"] else 0, proof_text, ts if proof_text else None, ts, ts),
        )
        for u in units:
            line = conn.execute("SELECT * FROM order_lines WHERE id=?", (u["line_id"],)).fetchone()
            ri_id = new_id("RI")
            conn.execute(
                "INSERT INTO rma_items(id,rma_id,unit_id,line_id,sku_key,unit_no,unit_price_fen,inspect_status,review_status,run_id)"
                " VALUES(?,?,?,?,?,?,?, 'PENDING','NONE',?)",
                (ri_id, rma_id, u["id"], u["line_id"], u["sku_key"], u["unit_no"], line["unit_price_fen"], run_id),
            )
            conn.execute("UPDATE order_units SET status='IN_RMA', current_rma_id=? WHERE id=?", (rma_id, u["id"]))
        _event(conn, rma_id, "APPLY", ts, customer_id, "customer",
               {"type": rma_type, "unit_ids": unit_ids, "reason": reason, "proof": proof_text}, run_id)
    return rma_detail(rma_id)


def submit_proof(rma_id: str, proof_text: str, actor_id: str, ts: str | None = None) -> dict[str, Any]:
    if not proof_text or not proof_text.strip():
        raise BusinessError(400, "EMPTY_PROOF", "补证内容不能为空")
    ts = ts or db.now_iso()
    with db.txn() as conn:
        rma = _get_rma(conn, rma_id)
        if rma["customer_id"] != actor_id:
            raise BusinessError(403, "NOT_OWNER", "只能为本人售后单补证")
        if rma["status"] not in ("SUBMITTED", "NEED_PROOF"):
            raise BusinessError(409, "BAD_STATE", f"当前状态 {rma['status']} 无需补证")
        conn.execute("UPDATE rmas SET proof_text=?, proof_submitted_at=?, status='SUBMITTED', updated_at=? WHERE id=?",
                     (proof_text, ts, ts, rma_id))
        _event(conn, rma_id, "PROOF_SUBMIT", ts, actor_id, "customer", {"proof": proof_text})
    return rma_detail(rma_id)


def cs_request_proof(rma_id: str, note: str, actor_id: str, ts: str | None = None) -> dict[str, Any]:
    ts = ts or db.now_iso()
    with db.txn() as conn:
        rma = _get_rma(conn, rma_id)
        if rma["status"] != "SUBMITTED":
            raise BusinessError(409, "BAD_STATE", f"当前状态 {rma['status']} 不能要求补证")
        conn.execute("UPDATE rmas SET status='NEED_PROOF', cs_note=?, updated_at=? WHERE id=?", (note, ts, rma_id))
        _event(conn, rma_id, "CS_REQUEST_PROOF", ts, actor_id, "cs", {"note": note})
    return rma_detail(rma_id)


# ---------------------------------------------------------------- 客服核资格 + 库存承诺形成

def cs_decide(rma_id: str, decision: str, actor_id: str, note: str | None = None,
              ts: str | None = None) -> dict[str, Any]:
    if decision not in ("APPROVE", "REJECT"):
        raise BusinessError(400, "BAD_DECISION", "decision 必须为 APPROVE/REJECT")
    ts = ts or db.now_iso()
    with db.txn() as conn:
        rma = _get_rma(conn, rma_id)
        if rma["status"] not in ("SUBMITTED", "NEED_PROOF"):
            raise BusinessError(409, "BAD_STATE", f"售后单当前状态 {rma['status']}，客服不能再核资格")
        conn.execute("UPDATE rmas SET cs_actor_id=?, cs_decided_at=?, cs_note=?, updated_at=? WHERE id=?",
                     (actor_id, ts, note, ts, rma_id))
        if decision == "REJECT":
            conn.execute("UPDATE rmas SET status='CS_REJECTED', closed_at=? WHERE id=?", (ts, rma_id))
            for it in conn.execute("SELECT unit_id FROM rma_items WHERE rma_id=?", (rma_id,)).fetchall():
                conn.execute("UPDATE order_units SET status='DELIVERED', current_rma_id=NULL WHERE id=?", (it["unit_id"],))
            _event(conn, rma_id, "CS_REJECT", ts, actor_id, "cs", {"note": note})
            return rma_detail_conn(conn, rma_id)

        order = _get_order(conn, rma["order_id"])
        if not order["delivered_at"] and not rma["proof_text"]:
            raise BusinessError(409, "PROOF_MISSING", "交付日期未知且顾客未补证，不能批准（禁止用下单日顶替交付日）")
        if order["delivered_at"]:
            age = (parse_ts(ts) - parse_ts(order["delivered_at"])).days
            if age > WINDOW_DAYS:
                raise BusinessError(409, "WINDOW_EXPIRED",
                                    f"已交付 {age} 天，超过商家 {WINDOW_DAYS} 天售后期限；客服可驳回并说明",
                                    {"delivered_at": order["delivered_at"], "age_days": age, "window": WINDOW_DAYS})

        if rma["type"] == "RETURN_REFUND":
            conn.execute("UPDATE rmas SET status='AWAIT_RETURN' WHERE id=?", (rma_id,))
            _event(conn, rma_id, "CS_APPROVE", ts, actor_id, "cs",
                   {"note": note, "window_days": (parse_ts(ts) - parse_ts(order["delivered_at"])).days if order["delivered_at"] else None})
            return rma_detail_conn(conn, rma_id)

        # EXCHANGE：批准与预留同一事务 —— 这是本协议下库存承诺形成的唯一时点
        items = conn.execute("SELECT * FROM rma_items WHERE rma_id=? ORDER BY id", (rma_id,)).fetchall()
        active_n = waiting_n = 0
        for it in items:
            rsv_id = new_id("RSV")
            conn.execute(
                "INSERT INTO reservations(id,run_id,rma_id,rma_item_id,sku_key,qty,status,created_at)"
                " VALUES(?,?,?,?,?,1, 'WAITING',?)",
                (rsv_id, rma["run_id"], rma_id, it["id"], it["sku_key"], ts),
            )
            p = conn.execute("SELECT stock_on_hand, stock_reserved FROM products WHERE sku_key=?", (it["sku_key"],)).fetchone()
            if p["stock_on_hand"] - p["stock_reserved"] >= 1:
                stock_move(conn, it["sku_key"], d_reserved=1, reason="EXCHANGE_RESERVE", ref_type="reservation",
                           ref_id=rsv_id, actor_id=actor_id, note="客服批准换货，同款替换件预留（承诺形成）",
                           ts=ts, run_id=rma["run_id"])
                conn.execute("UPDATE reservations SET status='ACTIVE', activated_at=? WHERE id=?", (ts, rsv_id))
                active_n += 1
                _event(conn, rma_id, "RESERVE_ACTIVE", ts, actor_id, "cs",
                       {"reservation_id": rsv_id, "item": it["unit_no"], "sku": it["sku_key"],
                        "meaning": "替换件已从可售转为预留；预留≠出库，撤销仅释放本件"})
            else:
                wid = new_id("WL")
                conn.execute(
                    "INSERT INTO waitlist(id,run_id,sku_key,kind,ref_id,rma_id,qty,status,created_at)"
                    " VALUES(?,?,?, 'EXCHANGE',?,?,1,'WAITING',?)",
                    (wid, rma["run_id"], it["sku_key"], rsv_id, rma_id, ts),
                )
                waiting_n += 1
                _event(conn, rma_id, "RESERVE_WAITING", ts, actor_id, "cs",
                       {"reservation_id": rsv_id, "item": it["unit_no"], "sku": it["sku_key"],
                        "meaning": "批准已通过但可售为0：库存承诺尚未形成，进入等待队列，须明示顾客等待或改退款"})
        new_status = "AWAIT_RETURN" if waiting_n == 0 else "WAIT_REPLACEMENT_STOCK"
        conn.execute("UPDATE rmas SET status=? WHERE id=?", (new_status, rma_id))
        _event(conn, rma_id, "CS_APPROVE", ts, actor_id, "cs",
               {"note": note, "reserve_active": active_n, "reserve_waiting": waiting_n,
                "protocol": "APPROVE_RESERVE_V1"})
        return rma_detail_conn(conn, rma_id)


# ---------------------------------------------------------------- 顾客交寄 / 承运到场

def register_return_handover(rma_id: str, tracking_no: str | None, actor_id: str,
                             ts: str | None = None, carrier: str = "本地演练承运（无真实快递）") -> dict[str, Any]:
    ts = ts or db.now_iso()
    with db.txn() as conn:
        rma = _get_rma(conn, rma_id)
        if rma["customer_id"] != actor_id:
            raise BusinessError(403, "NOT_OWNER", "只能为本人售后单登记交寄")
        if rma["status"] not in ("AWAIT_RETURN", "WAIT_REPLACEMENT_STOCK"):
            raise BusinessError(409, "BAD_STATE", f"售后单状态 {rma['status']}，不能登记交寄（须客服先批准）")
        tracking = tracking_no or ("RT" + uuid.uuid4().hex[:12].upper())
        if conn.execute("SELECT 1 FROM shipments WHERE tracking_no=?", (tracking,)).fetchone():
            tracking = "RT" + uuid.uuid4().hex[:12].upper()
        items = db.rows_to_dicts(conn.execute("SELECT id FROM rma_items WHERE rma_id=?", (rma_id,)).fetchall())
        sid = new_id("SHP")
        insert_shipment(conn, sid=sid, run_id=rma["run_id"], kind="RETURN", tracking_no=tracking,
                        status="HANDED_OVER", qty=len(items), ts=ts, rma_id=rma_id, carrier=carrier,
                        item_ids=[i["id"] for i in items], handed_at=ts, actor_id=actor_id,
                        note="顾客交寄，承运已揽收（本地演练）")
        conn.execute("UPDATE rmas SET status='RETURN_IN_TRANSIT', updated_at=? WHERE id=?", (ts, rma_id))
        _event(conn, rma_id, "RETURN_HANDOVER", ts, actor_id, "customer",
               {"shipment_id": sid, "tracking_no": tracking, "carrier": carrier})
        return dict(conn.execute("SELECT * FROM shipments WHERE id=?", (sid,)).fetchone())


def arrive_return_shipment(shipment_id: str, actor_id: str = "warehouse", ts: str | None = None) -> dict[str, Any]:
    ts = ts or db.now_iso()
    with db.txn() as conn:
        shp = conn.execute("SELECT * FROM shipments WHERE id=?", (shipment_id,)).fetchone()
        if shp is None:
            raise BusinessError(404, "SHIPMENT_NOT_FOUND", "承运包裹不存在")
        if shp["kind"] != "RETURN":
            raise BusinessError(400, "BAD_KIND", "该包裹不是退件包裹")
        if shp["status"] not in ("HANDED_OVER", "CREATED"):
            raise BusinessError(409, "BAD_STATE", f"包裹状态 {shp['status']}，不能登记到场")
        conn.execute("UPDATE shipments SET status='ARRIVED', arrived_at=? WHERE id=?", (ts, shipment_id))
        rma = _get_rma(conn, shp["rma_id"])
        if rma["status"] not in ("CANCELLED", "CS_REJECTED", "COMPLETED"):
            conn.execute("UPDATE rmas SET status='RETURN_ARRIVED', updated_at=? WHERE id=?", (ts, rma["id"]))
        _event(conn, rma["id"], "PACKAGE_ARRIVED", ts, actor_id, "warehouse",
               {"shipment_id": shipment_id, "tracking_no": shp["tracking_no"],
                "note": "包裹到场仅记录实物到达，不代表验收合格，客服不冒充实收"})
        return dict(conn.execute("SELECT * FROM shipments WHERE id=?", (shipment_id,)).fetchone())


# ---------------------------------------------------------------- 仓管逐件验收 + 差异复核

INSPECT_CODES = {"PASS", "WRONG_ITEM", "MISSING", "DAMAGED"}


def submit_inspection(rma_id: str, results: list[dict[str, str]], actor_id: str,
                      ts: str | None = None) -> dict[str, Any]:
    """results: [{item_id, result: PASS|WRONG_ITEM|MISSING|DAMAGED, note}]，逐件记录。"""
    ts = ts or db.now_iso()
    with db.txn() as conn:
        rma = _get_rma(conn, rma_id)
        if rma["status"] not in INSPECTABLE_STATES:
            raise BusinessError(409, "BAD_STATE", f"售后单状态 {rma['status']}，须包裹到场后才能逐件验收")
        items = {i["id"]: dict(i) for i in conn.execute("SELECT * FROM rma_items WHERE rma_id=?", (rma_id,)).fetchall()}
        given = {r["item_id"]: r for r in results}
        missing = [iid for iid in items if iid not in given]
        if missing:
            raise BusinessError(400, "INCOMPLETE_INSPECT", f"必须逐件给出验收结果，缺少: {missing}")
        for iid, r in given.items():
            if iid not in items:
                raise BusinessError(404, "ITEM_NOT_FOUND", f"验收明细不存在: {iid}")
            code = r.get("result")
            if code not in INSPECT_CODES:
                raise BusinessError(400, "BAD_RESULT", f"非法验收结果: {code}")
            it = items[iid]
            if code == "PASS":
                conn.execute(
                    "UPDATE rma_items SET inspect_status='PASSED', inspect_note=?, discrepancy_note=NULL, "
                    "inspect_actor_id=?, inspected_at=?, refund_eligible=1, review_status='NONE' WHERE id=?",
                    (r.get("note"), actor_id, ts, iid),
                )
                stock_move(conn, it["sku_key"], d_quarantine=1, reason="RETURN_IN_QUARANTINE", ref_type="rma_item",
                           ref_id=iid, actor_id=actor_id, note="逐件验收合格，退回实物入隔离保管桶（不计可售）",
                           ts=ts, run_id=rma["run_id"])
                conn.execute("UPDATE order_units SET status='RETURNED_QUARANTINE' WHERE id=?", (it["unit_id"],))
                _event(conn, rma_id, "INSPECT_PASS", ts, actor_id, "warehouse",
                       {"item_id": iid, "unit_no": it["unit_no"], "sku": it["sku_key"], "note": r.get("note")})
            else:
                conn.execute(
                    "UPDATE rma_items SET inspect_status=?, inspect_note=?, discrepancy_note=?, inspect_actor_id=?, "
                    "inspected_at=?, refund_eligible=0, review_status='PENDING' WHERE id=?",
                    (code, r.get("note"), r.get("note"), actor_id, ts, iid),
                )
                rc_id = new_id("RC")
                conn.execute(
                    "INSERT INTO review_cases(id,run_id,rma_id,rma_item_id,discrepancy_type,original_actor_id,status,created_at,note)"
                    " VALUES(?,?,?,?,?,?,'PENDING',?,?)",
                    (rc_id, rma["run_id"], rma_id, iid, code, actor_id, ts, r.get("note")),
                )
                _event(conn, rma_id, "INSPECT_DISCREPANCY", ts, actor_id, "warehouse",
                       {"item_id": iid, "unit_no": it["unit_no"], "type": code, "note": r.get("note"), "review_case": rc_id})
        finalize_after_inspection(conn, rma, ts)
    return rma_detail(rma_id)


def finalize_after_inspection(conn, rma: dict, ts: str) -> None:
    pending = conn.execute("SELECT COUNT(*) AS n FROM review_cases WHERE rma_id=? AND status='PENDING'", (rma["id"],)).fetchone()["n"]
    if rma["type"] == "RETURN_REFUND" or rma["converted_to_refund"]:
        ensure_refund_draft(conn, rma, ts)
        if pending:
            status = "DISPUTE_REVIEW"
        else:
            eligible = conn.execute("SELECT COUNT(*) AS n FROM rma_items WHERE rma_id=? AND refund_eligible=1", (rma["id"],)).fetchone()["n"]
            status = "REFUND_PENDING" if eligible else "DISPUTE_RESOLVED"
    else:
        if pending:
            status = "DISPUTE_REVIEW"
        else:
            status = derive_rma_status(conn, rma)
    conn.execute("UPDATE rmas SET status=?, updated_at=? WHERE id=?", (status, ts, rma["id"]))


def review_dispute(case_id: str, decision: str, reviewer_id: str, note: str | None, ts: str | None = None) -> dict[str, Any]:
    if decision not in ("CONFIRM", "OVERTURN"):
        raise BusinessError(400, "BAD_DECISION", "复核决定必须为 CONFIRM/OVERTURN")
    ts = ts or db.now_iso()
    with db.txn() as conn:
        case = conn.execute("SELECT * FROM review_cases WHERE id=?", (case_id,)).fetchone()
        if case is None:
            raise BusinessError(404, "CASE_NOT_FOUND", "复核单不存在")
        if case["status"] != "PENDING":
            raise BusinessError(409, "BAD_STATE", f"复核单已处理: {case['status']}")
        if reviewer_id == case["original_actor_id"]:
            raise BusinessError(403, "REVIEWER_CONFLICT", "仓检争议必须由非原经办人员复核，原验收人不能自审")
        conn.execute("UPDATE review_cases SET status='REVIEWED', decision=?, reviewer_id=?, note=?, reviewed_at=? WHERE id=?",
                     (decision, reviewer_id, note, ts, case_id))
        it = conn.execute("SELECT * FROM rma_items WHERE id=?", (case["rma_item_id"],)).fetchone()
        rma = _get_rma(conn, case["rma_id"])
        if decision == "CONFIRM":
            conn.execute("UPDATE rma_items SET review_status='CONFIRMED', reviewer_id=?, reviewed_at=?, review_note=? WHERE id=?",
                         (reviewer_id, ts, note, it["id"]))
            # 确认不符：释放该件名下尚未消耗的替换预留（仅放自己的件）
            rsv = conn.execute("SELECT * FROM reservations WHERE rma_item_id=? AND status='ACTIVE'", (it["id"],)).fetchone()
            if rsv:
                stock_move(conn, it["sku_key"], d_reserved=-1, reason="RESERVE_RELEASE", ref_type="reservation",
                           ref_id=rsv["id"], actor_id=reviewer_id, note=f"复核确认{case['discrepancy_type']}，释放该件替换预留",
                           ts=ts, run_id=rma["run_id"])
                conn.execute("UPDATE reservations SET status='RELEASED', released_at=? WHERE id=?", (ts, rsv["id"]))
            wl = conn.execute("SELECT * FROM waitlist WHERE ref_id=? AND status='WAITING'", (rsv["id"] if rsv else "",)).fetchone()
            if wl:
                conn.execute("UPDATE waitlist SET status='CANCELLED' WHERE id=?", (wl["id"],))
            allocate_waitlist(conn, it["sku_key"], ts, rma["run_id"])
            _event(conn, rma["id"], "REVIEW_CONFIRM", ts, reviewer_id, "warehouse",
                   {"case_id": case_id, "item": it["unit_no"], "type": case["discrepancy_type"], "note": note})
        else:
            conn.execute(
                "UPDATE rma_items SET inspect_status='PASSED', refund_eligible=1, review_status='OVERTURNED', "
                "reviewer_id=?, reviewed_at=?, review_note=? WHERE id=?",
                (reviewer_id, ts, note, it["id"]),
            )
            stock_move(conn, it["sku_key"], d_quarantine=1, reason="RETURN_IN_QUARANTINE", ref_type="rma_item",
                       ref_id=it["id"], actor_id=reviewer_id, note="复核改判合格，退回实物入隔离保管桶",
                       ts=ts, run_id=rma["run_id"])
            conn.execute("UPDATE order_units SET status='RETURNED_QUARANTINE' WHERE id=?", (it["unit_id"],))
            _event(conn, rma["id"], "REVIEW_OVERTURN", ts, reviewer_id, "warehouse",
                   {"case_id": case_id, "item": it["unit_no"], "note": note})
        finalize_after_inspection(conn, rma, ts)
    return rma_detail(case["rma_id"])


# ---------------------------------------------------------------- 顾客撤销 / 等待选择

def cancel_rma(rma_id: str, actor_id: str, reason: str | None = None, ts: str | None = None,
               actor_role: str = "customer") -> dict[str, Any]:
    ts = ts or db.now_iso()
    with db.txn() as conn:
        rma = _get_rma(conn, rma_id)
        if actor_role == "customer" and rma["customer_id"] != actor_id:
            raise BusinessError(403, "NOT_OWNER", "只能撤销本人售后单")
        if rma["status"] not in CANCELABLE_STATES:
            raise BusinessError(409, "CANCEL_STATE", f"售后单当前状态 {rma['status']}，不可撤销（已验收/已补发/退款中须走对应调整）")
        conn.execute("UPDATE rmas SET status='CANCELLED', cancelled_at=?, cancel_actor_id=?, cancel_reason=?, closed_at=?, updated_at=? WHERE id=?",
                     (ts, actor_id, reason, ts, ts, rma_id))
        released = []
        skus: set[str] = set()
        for it in conn.execute("SELECT * FROM rma_items WHERE rma_id=?", (rma_id,)).fetchall():
            conn.execute("UPDATE order_units SET status='DELIVERED', current_rma_id=NULL WHERE id=?", (it["unit_id"],))
            skus.add(it["sku_key"])
            for rsv in conn.execute("SELECT * FROM reservations WHERE rma_item_id=?", (it["id"],)).fetchall():
                if rsv["status"] == "ACTIVE":
                    stock_move(conn, it["sku_key"], d_reserved=-1, reason="RESERVE_RELEASE", ref_type="reservation",
                               ref_id=rsv["id"], actor_id=actor_id, note="申请撤销，仅释放本单本件未消耗的替换预留",
                               ts=ts, run_id=rma["run_id"])
                    conn.execute("UPDATE reservations SET status='RELEASED', released_at=? WHERE id=?", (ts, rsv["id"]))
                    released.append(rsv["id"])
                elif rsv["status"] == "WAITING":
                    conn.execute("UPDATE reservations SET status='RELEASED', released_at=? WHERE id=?", (ts, rsv["id"]))
                conn.execute("UPDATE waitlist SET status='CANCELLED' WHERE ref_id=? AND status='WAITING'", (rsv["id"],))
        conn.execute("UPDATE shipments SET status='CANCELLED' WHERE rma_id=? AND kind='RETURN' AND status IN ('CREATED','HANDED_OVER')", (rma_id,))
        _event(conn, rma_id, "CANCEL", ts, actor_id, actor_role,
               {"reason": reason, "released_reservations": released,
                "note": "撤销只释放自己名下未用替换件；已出库消耗的预留不会被释放回可售"})
        allocations = []
        for sku in skus:
            allocations.extend(allocate_waitlist(conn, sku, ts, rma["run_id"]))
    detail = rma_detail(rma_id)
    detail["cancel_allocations"] = allocations
    return detail


def customer_decision(rma_id: str, decision: str, actor_id: str, ts: str | None = None) -> dict[str, Any]:
    if decision not in ("WAIT_RESTOCK", "SWITCH_REFUND"):
        raise BusinessError(400, "BAD_DECISION", "decision 必须为 WAIT_RESTOCK 或 SWITCH_REFUND")
    ts = ts or db.now_iso()
    with db.txn() as conn:
        rma = _get_rma(conn, rma_id)
        if rma["customer_id"] != actor_id:
            raise BusinessError(403, "NOT_OWNER", "只能由本人做出选择")
        if rma["status"] != "WAIT_REPLACEMENT_STOCK":
            raise BusinessError(409, "BAD_STATE", f"当前状态 {rma['status']}，无需做出库存选择")
        conn.execute("UPDATE rmas SET customer_decision=?, decision_at=?, updated_at=? WHERE id=?", (decision, ts, ts, rma_id))
        if decision == "WAIT_RESTOCK":
            _event(conn, rma_id, "CUSTOMER_WAIT_RESTOCK", ts, actor_id, "customer",
                   {"note": "顾客明确选择继续等待补货；到货后按队列形成预留并发货"})
            return rma_detail_conn(conn, rma_id)
        # 改退款：仅当没有任何已形成承诺(ACTIVE)的替换预留时可整单转换
        active = conn.execute(
            "SELECT COUNT(*) AS n FROM reservations r JOIN rma_items i ON i.id=r.rma_item_id "
            "WHERE r.rma_id=? AND r.status='ACTIVE'", (rma_id,)).fetchone()["n"]
        if active:
            raise BusinessError(409, "PARTIAL_PROMISE",
                                "部分替换件已形成库存承诺并在履约中；请对未承诺部分单独联系客服走调整，不能整单改退款")
        for rsv in conn.execute("SELECT * FROM reservations WHERE rma_id=? AND status='WAITING'", (rma_id,)).fetchall():
            conn.execute("UPDATE reservations SET status='RELEASED', released_at=? WHERE id=?", (ts, rsv["id"]))
            conn.execute("UPDATE waitlist SET status='CANCELLED' WHERE ref_id=? AND status='WAITING'", (rsv["id"],))
        conn.execute("UPDATE rmas SET converted_to_refund=1, type='RETURN_REFUND', status='REFUND_PENDING' WHERE id=?", (rma_id,))
        rma = _get_rma(conn, rma_id)
        refund = ensure_refund_draft(conn, rma, ts)
        _event(conn, rma_id, "SWITCH_TO_REFUND", ts, actor_id, "customer",
               {"note": "顾客明确同意不再等待替换，改为按合格件原实付退款", "refund_id": refund["id"] if refund else None})
    return rma_detail(rma_id)


# ---------------------------------------------------------------- 退款

def ensure_refund_draft(conn, rma: dict, ts: str) -> dict | None:
    if rma["type"] != "RETURN_REFUND" and not rma["converted_to_refund"]:
        return None
    amount = conn.execute(
        "SELECT COALESCE(SUM(unit_price_fen),0) AS a FROM rma_items WHERE rma_id=? AND refund_eligible=1",
        (rma["id"],)).fetchone()["a"]
    existing = conn.execute(
        "SELECT * FROM refunds WHERE rma_id=? AND adjustment_id IS NULL AND status!='CANCELLED' ORDER BY created_at LIMIT 1",
        (rma["id"],)).fetchone()
    if existing:
        if existing["status"] == "DRAFT" and existing["amount_fen"] != amount:
            conn.execute("UPDATE refunds SET amount_fen=? WHERE id=?", (amount, existing["id"]))
        return dict(existing)
    if amount <= 0:
        return None
    rid = new_id("RF")
    conn.execute(
        "INSERT INTO refunds(id,run_id,rma_id,adjustment_id,payer_user_id,amount_fen,status,idempotency_key,created_at,note)"
        " VALUES(?,?,?,NULL,?,?,'DRAFT',?,?, '按合格可退件原实付单价汇总，退给原付款人')",
        (rid, rma["run_id"], rma["id"], rma["payer_user_id"], amount, f"NORMAL:{rma['id']}", ts),
    )
    _event(conn, rma["id"], "REFUND_DRAFT", ts, "finance", "finance",
           {"refund_id": rid, "amount_fen": amount, "rule": "仅合格可退件 × 原实付单价 → 原付款人"})
    return dict(conn.execute("SELECT * FROM refunds WHERE id=?", (rid,)).fetchone())


def submit_refund(refund_id: str, actor_id: str, pay_mode: str = "SUCCESS", ts: str | None = None) -> dict[str, Any]:
    ts = ts or db.now_iso()
    if pay_mode not in ("SUCCESS", "LOST", "FAILED"):
        raise BusinessError(400, "BAD_MODE", "pay_mode 必须为 SUCCESS/LOST/FAILED")
    with db.txn() as conn:
        rf = conn.execute("SELECT * FROM refunds WHERE id=?", (refund_id,)).fetchone()
        if rf is None:
            raise BusinessError(404, "REFUND_NOT_FOUND", "退款单不存在")
        rf = dict(rf)
        if rf["status"] == "UNKNOWN":
            raise BusinessError(409, "PAY_UNKNOWN_QUERY",
                                "该退款支付结果未知：请按原退款号查询结果，不得再次发起退款", {"refund_id": refund_id})
        if rf["status"] in ("SUCCESS", "PAYING"):
            raise BusinessError(409, "REFUND_ALREADY_"+rf["status"], f"退款单已处于 {rf['status']}，不能重复发起")
        conn.execute("UPDATE refunds SET status='PAYING', submitted_at=?, pay_mode=? WHERE id=?", (ts, pay_mode, refund_id))
        gw = gateway_pay(conn, refund_id, rf["amount_fen"], pay_mode, ts)
        if gw["state"] == "SUCCESS" and pay_mode != "LOST":
            conn.execute("UPDATE refunds SET status='SUCCESS', gateway_ref=?, paid_at=? WHERE id=?", (gw["ref_no"], ts, refund_id))
            add_money(conn, direction="OUT", amount_fen=rf["amount_fen"], kind="REFUND", ref_type="refund",
                      ref_id=refund_id, payer_user_id=rf["payer_user_id"], actor_id=actor_id,
                      note="退款出款（本地演练支付网关成功）", ts=ts, idem_key=f"MONEY:REFUND:{refund_id}", run_id=rf["run_id"])
            _event(conn, rf["rma_id"], "REFUND_PAID", ts, actor_id, "finance", {"refund_id": refund_id, "amount_fen": rf["amount_fen"]})
            _complete_rma_if_refund_done(conn, rf["rma_id"], ts)
            return {"refund": dict(conn.execute("SELECT * FROM refunds WHERE id=?", (refund_id,)).fetchone()), "gateway": gw}
        if pay_mode == "LOST":
            conn.execute("UPDATE refunds SET status='UNKNOWN' WHERE id=?", (refund_id,))
            _event(conn, rf["rma_id"], "PAY_RESULT_UNKNOWN", ts, actor_id, "finance",
                   {"refund_id": refund_id, "note": "支付回执丢失；网关侧可能已处理，只能按原退款号查询，不另退一次"})
            return {"refund": dict(conn.execute("SELECT * FROM refunds WHERE id=?", (refund_id,)).fetchone()), "gateway": gw, "response": "LOST"}
        conn.execute("UPDATE refunds SET status='FAILED' WHERE id=?", (refund_id,))
        _event(conn, rf["rma_id"], "REFUND_PAY_FAILED", ts, actor_id, "finance", {"refund_id": refund_id})
        return {"refund": dict(conn.execute("SELECT * FROM refunds WHERE id=?", (refund_id,)).fetchone()), "gateway": gw}


def query_refund(refund_id: str, actor_id: str | None = None, ts: str | None = None) -> dict[str, Any]:
    ts = ts or db.now_iso()
    with db.txn() as conn:
        rf = conn.execute("SELECT * FROM refunds WHERE id=?", (refund_id,)).fetchone()
        if rf is None:
            raise BusinessError(404, "REFUND_NOT_FOUND", "退款单不存在")
        rf = dict(rf)
        conn.execute("UPDATE refunds SET query_count=query_count+1, last_query_at=? WHERE id=?", (ts, refund_id))
        gw = conn.execute("SELECT * FROM sim_gateway_txn WHERE ref_no=?", (refund_id,)).fetchone()
        gw_state = dict(gw) if gw else {"state": "NOT_FOUND"}
        if gw is not None and gw["state"] == "SUCCESS" and rf["status"] != "SUCCESS":
            conn.execute("UPDATE refunds SET status='SUCCESS', gateway_ref=?, paid_at=? WHERE id=?", (refund_id, ts, refund_id))
            add_money(conn, direction="OUT", amount_fen=rf["amount_fen"], kind="REFUND", ref_type="refund",
                      ref_id=refund_id, payer_user_id=rf["payer_user_id"], actor_id=actor_id or "finance",
                      note="回执丢失后按原退款号查询确认成功，补记一次出款（幂等）", ts=ts,
                      idem_key=f"MONEY:REFUND:{refund_id}", run_id=rf["run_id"])
            _event(conn, rf["rma_id"], "REFUND_PAID_VIA_QUERY", ts, actor_id or "finance", "finance",
                   {"refund_id": refund_id, "query_count": rf["query_count"] + 1})
            _complete_rma_if_refund_done(conn, rf["rma_id"], ts)
        return {"refund": dict(conn.execute("SELECT * FROM refunds WHERE id=?", (refund_id,)).fetchone()), "gateway": gw_state}


def _complete_rma_if_refund_done(conn, rma_id: str, ts: str) -> None:
    rma = _get_rma(conn, rma_id)
    if rma["type"] == "RETURN_REFUND" or rma["converted_to_refund"]:
        pending = conn.execute(
            "SELECT COUNT(*) AS n FROM refunds WHERE rma_id=? AND adjustment_id IS NULL AND status NOT IN ('SUCCESS','CANCELLED')",
            (rma_id,)).fetchone()["n"]
        if pending == 0:
            conn.execute("UPDATE rmas SET status='COMPLETED', closed_at=?, updated_at=? WHERE id=?", (ts, ts, rma_id))
            _event(conn, rma_id, "RMA_COMPLETED", ts, "finance", "finance", {"reason": "退款已到原付款人，售后办结"})


def list_refunds(status: str | None = None) -> list[dict[str, Any]]:
    with db.txn() as conn:
        if status:
            rows = conn.execute("SELECT * FROM refunds WHERE status=? ORDER BY created_at DESC", (status,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM refunds ORDER BY created_at DESC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            rma = conn.execute("SELECT id,type,status,customer_id,payer_user_id FROM rmas WHERE id=?", (r["rma_id"],)).fetchone()
            d["rma"] = dict(rma) if rma else None
            out.append(d)
        return out


def customer_request_refund(rma_id: str, actor_id: str, ts: str | None = None) -> dict[str, Any]:
    """顾客对售后单发起退款诉求；已履约换货必须走获准调整，不允许直接退款。"""
    ts = ts or db.now_iso()
    with db.txn() as conn:
        rma = _get_rma(conn, rma_id)
        if rma["customer_id"] != actor_id:
            raise BusinessError(403, "NOT_OWNER", "只能对本人售后单操作")
        if rma["type"] == "RETURN_REFUND" or rma["converted_to_refund"]:
            refund = ensure_refund_draft(conn, rma, ts)
            _event(conn, rma_id, "CUSTOMER_REQUEST_REFUND", ts, actor_id, "customer", {"refund_id": refund["id"] if refund else None})
            return {"allowed": True, "refund": refund}
        consumed = conn.execute(
            "SELECT COUNT(*) AS n FROM reservations WHERE rma_id=? AND status='CONSUMED'", (rma_id,)).fetchone()["n"]
        shipped = conn.execute("SELECT COUNT(*) AS n FROM shipments WHERE rma_id=? AND kind='REPLACEMENT' AND status IN ('HANDED_OVER','ARRIVED','DELIVERED')",
                               (rma_id,)).fetchone()["n"]
        if consumed or shipped or rma["status"] in ("REPLACEMENT_SHIPPED", "COMPLETED"):
            raise BusinessError(409, "EXCHANGE_FULFILLED",
                                "同款替换件已真实发出履约，不能直接再退原款（否则双履约）。请提交「换货后退款调整」，由客服另核、财务经获准调整付款。")
        if rma["status"] == "WAIT_REPLACEMENT_STOCK":
            raise BusinessError(409, "USE_DECISION", "当前替换库存未形成承诺：请在售后单上明确选择「继续等补货」或「改退款」")
        raise BusinessError(409, "NOT_REFUNDABLE_YET", f"售后单状态 {rma['status']}：退款仅在退回件逐件验收合格后按合格件办理")


# ---------------------------------------------------------------- 补发真实出库

def ship_replacement(rma_id: str, actor_id: str, item_ids: list[str] | None = None,
                     ts: str | None = None, tracking_no: str | None = None) -> dict[str, Any]:
    ts = ts or db.now_iso()
    with db.txn() as conn:
        rma = _get_rma(conn, rma_id)
        if rma["type"] != "EXCHANGE" or rma["converted_to_refund"]:
            raise BusinessError(400, "NOT_EXCHANGE", "仅同款换货单办理替换补发")
        if rma["status"] != "REPLACEMENT_READY":
            raise BusinessError(409, "BAD_STATE", f"售后单状态 {rma['status']}，须验收合格且替换预留有效后才能发货")
        items = conn.execute("SELECT * FROM rma_items WHERE rma_id=? AND inspect_status='PASSED'", (rma_id,)).fetchall()
        if item_ids:
            items = [i for i in items if i["id"] in set(item_ids)]
        ship_items = []
        for it in items:
            rsv = conn.execute("SELECT * FROM reservations WHERE rma_item_id=? AND status='ACTIVE'", (it["id"],)).fetchone()
            if rsv is None:
                continue
            ship_items.append((it, rsv))
        if not ship_items:
            raise BusinessError(409, "NO_ACTIVE_RESERVATION", "没有可出库的有效替换预留（两人争末件时只有取得有效占用者能发货）")
        tracking = tracking_no or ("SF" + uuid.uuid4().hex[:12].upper())
        sid = new_id("SHP")
        ids = [it["id"] for it, _ in ship_items]
        insert_shipment(conn, sid=sid, run_id=rma["run_id"], kind="REPLACEMENT", tracking_no=tracking,
                        status="HANDED_OVER", qty=len(ids), ts=ts, rma_id=rma_id, item_ids=ids,
                        handed_at=ts, actor_id=actor_id, note="补发岗办理真实出库并交承运")
        for it, rsv in ship_items:
            stock_move(conn, it["sku_key"], d_on_hand=-1, d_reserved=-1, reason="EXCHANGE_OUT",
                       ref_type="shipment", ref_id=sid, actor_id=actor_id,
                       note="替换件真实出库：同时扣减在库与预留；预留转为已消耗，不可再释放回可售",
                       ts=ts, run_id=rma["run_id"])
            conn.execute("UPDATE reservations SET status='CONSUMED', consumed_at=? WHERE id=?", (ts, rsv["id"]))
        conn.execute("UPDATE rmas SET status='REPLACEMENT_SHIPPED', updated_at=? WHERE id=?", (ts, rma_id))
        _event(conn, rma_id, "REPLACEMENT_SHIP", ts, actor_id, "dispatch",
               {"shipment_id": sid, "tracking_no": tracking, "item_ids": ids, "qty": len(ids)})
        return dict(conn.execute("SELECT * FROM shipments WHERE id=?", (sid,)).fetchone())


def deliver_shipment(shipment_id: str, actor_id: str = "carrier-sim", ts: str | None = None) -> dict[str, Any]:
    ts = ts or db.now_iso()
    with db.txn() as conn:
        shp = conn.execute("SELECT * FROM shipments WHERE id=?", (shipment_id,)).fetchone()
        if shp is None:
            raise BusinessError(404, "SHIPMENT_NOT_FOUND", "运单不存在")
        conn.execute("UPDATE shipments SET status='DELIVERED', delivered_at=? WHERE id=?", (ts, shipment_id))
        if shp["kind"] == "REPLACEMENT":
            rma = _get_rma(conn, shp["rma_id"])
            remaining = conn.execute(
                "SELECT COUNT(*) AS n FROM rma_items i WHERE i.rma_id=? AND i.inspect_status='PASSED' "
                "AND NOT EXISTS (SELECT 1 FROM reservations r WHERE r.rma_item_id=i.id AND r.status='CONSUMED')",
                (rma["id"],)).fetchone()["n"]
            _event(conn, rma["id"], "REPLACEMENT_DELIVERED", ts, actor_id, "carrier",
                   {"shipment_id": shipment_id, "tracking_no": shp["tracking_no"]})
            if remaining == 0:
                conn.execute("UPDATE rmas SET status='COMPLETED', closed_at=?, updated_at=? WHERE id=?", (ts, ts, rma["id"]))
                _event(conn, rma["id"], "RMA_COMPLETED", ts, "dispatch", "dispatch", {"reason": "同款替换件已真实妥投"})
        return dict(conn.execute("SELECT * FROM shipments WHERE id=?", (shipment_id,)).fetchone())


# ---------------------------------------------------------------- 获准调整

def propose_adjustment(kind: str, payload: dict, proposer_id: str, note: str | None = None,
                       run_id: str | None = None, ref_type: str | None = None, ref_id: str | None = None) -> dict[str, Any]:
    adj_id = new_id("ADJ")
    ts = db.now_iso()
    with db.txn() as conn:
        conn.execute(
            "INSERT INTO adjustments(id,run_id,kind,ref_type,ref_id,payload,status,proposer_id,proposed_at,note)"
            " VALUES(?,?,?,?,?,?, 'PROPOSED',?,?,?)",
            (adj_id, run_id, kind, ref_type, ref_id, json.dumps(payload, ensure_ascii=False), proposer_id, ts, note),
        )
    return get_adjustment(adj_id)


def get_adjustment(adj_id: str) -> dict[str, Any]:
    with db.txn() as conn:
        r = conn.execute("SELECT * FROM adjustments WHERE id=?", (adj_id,)).fetchone()
        if r is None:
            raise BusinessError(404, "ADJ_NOT_FOUND", "调整单不存在")
        return dict(r)


def list_adjustments(status: str | None = None) -> list[dict[str, Any]]:
    with db.txn() as conn:
        if status:
            rows = conn.execute("SELECT * FROM adjustments WHERE status=? ORDER BY proposed_at DESC", (status,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM adjustments ORDER BY proposed_at DESC").fetchall()
        return db.rows_to_dicts(rows)


def review_adjustment(adj_id: str, decision: str, reviewer_id: str, note: str | None = None,
                      ts: str | None = None) -> dict[str, Any]:
    if decision not in ("APPROVE", "REJECT"):
        raise BusinessError(400, "BAD_DECISION", "decision 必须为 APPROVE/REJECT")
    ts = ts or db.now_iso()
    with db.txn() as conn:
        adj = conn.execute("SELECT * FROM adjustments WHERE id=?", (adj_id,)).fetchone()
        if adj is None:
            raise BusinessError(404, "ADJ_NOT_FOUND", "调整单不存在")
        if adj["status"] != "PROPOSED":
            raise BusinessError(409, "BAD_STATE", f"调整单状态 {adj['status']}")
        status = "APPROVED" if decision == "APPROVE" else "REJECTED"
        conn.execute("UPDATE adjustments SET status=?, approver_id=?, approved_at=?, note=? WHERE id=?",
                     (status, reviewer_id, ts, note or adj["note"], adj_id))
        if adj["ref_type"] == "rma" and adj["ref_id"]:
            _event(conn, adj["ref_id"], "ADJUSTMENT_REVIEW", ts, reviewer_id, "cs",
                   {"adjustment_id": adj_id, "decision": decision, "kind": adj["kind"], "note": note})
    return get_adjustment(adj_id)


def execute_adjustment(adj_id: str, actor_id: str, ts: str | None = None, pay_mode: str = "SUCCESS") -> dict[str, Any]:
    ts = ts or db.now_iso()
    adj = get_adjustment(adj_id)
    if adj["status"] != "APPROVED":
        raise BusinessError(409, "BAD_STATE", f"调整单状态 {adj['status']}，只有已批准调整可执行")
    payload = json.loads(adj["payload"] or "{}")
    kind = adj["kind"]
    if kind == "MISCOUNT_BLOCKED_DEMO":
        raise BusinessError(422, "ADJUSTMENT_REJECTED",
                            "错误的库存调整被拦截：换货退回的原物在「隔离保管桶」，未经再上架质检与获准调整，"
                            "不得直接计入可售库存，否则会把已履约退回件当成新可售件重复销售。")
    with db.txn() as conn:
        result: dict[str, Any] = {}
        if kind == "RESHELF":
            sku, qty = payload["sku_key"], int(payload["qty"])
            bal = stock_move(conn, sku, d_quarantine=-qty, d_on_hand=+qty, reason="ADJUST_RESHELF",
                             ref_type="adjustment", ref_id=adj_id, actor_id=actor_id,
                             note="获准的退件再上架调整（隔离桶→可售）", ts=ts, run_id=adj["run_id"])
            alloc = allocate_waitlist(conn, sku, ts, adj["run_id"])
            result = {"balances": bal, "allocations": alloc}
        elif kind == "INVENTORY_CORRECTION":
            d_on = int(payload.get("d_on_hand", 0))
            d_res = int(payload.get("d_reserved", 0))
            d_q = int(payload.get("d_quarantine", 0))
            # 硬规则：退回隔离桶的实物不得借通用更正直接转入可售；再上架必须走 RESHELF 专项审批
            if d_q < 0 and d_on > 0:
                raise BusinessError(422, "ADJUSTMENT_REJECTED",
                                    "退回隔离保管桶的件转可售属于「再上架」，必须使用 RESHELF 调整并附质检/审批；"
                                    "通用库存更正不得把换货退回原物直接计为销售库存。")
            bal = stock_move(conn, payload["sku_key"], d_on_hand=d_on, d_reserved=d_res, d_quarantine=d_q,
                             reason="ADJUST_CORRECTION", ref_type="adjustment", ref_id=adj_id,
                             actor_id=actor_id, note=payload.get("note", "获准库存更正"), ts=ts, run_id=adj["run_id"])
            result = {"balances": bal}
        elif kind == "MONEY_ADJUST":
            rma_id = payload["rma_id"]
            rma = _get_rma(conn, rma_id)
            amount = int(payload["amount_fen"])
            rid = new_id("RF")
            conn.execute(
                "INSERT INTO refunds(id,run_id,rma_id,adjustment_id,payer_user_id,amount_fen,status,idempotency_key,created_at,note)"
                " VALUES(?,?,?,?,?,?,'DRAFT',?,?,?)",
                (rid, adj["run_id"], rma_id, adj_id, rma["payer_user_id"], amount, f"ADJUST:{adj_id}", ts,
                 "换货后退款获准调整：单独审核、单独付款，不与原换货履约重复"),
            )
            gw = gateway_pay(conn, rid, amount, pay_mode, ts)
            if gw["state"] == "SUCCESS":
                conn.execute("UPDATE refunds SET status='SUCCESS', gateway_ref=?, paid_at=?, submitted_at=? WHERE id=?",
                             (rid, ts, ts, rid))
                add_money(conn, direction="OUT", amount_fen=amount, kind="ADJUST_REFUND", ref_type="adjustment",
                          ref_id=adj_id, payer_user_id=rma["payer_user_id"], actor_id=actor_id,
                          note="获准调整后的退款出款", ts=ts, idem_key=f"MONEY:ADJUST:{adj_id}", run_id=adj["run_id"])
            result = {"refund_id": rid, "gateway": gw}
            _event(conn, rma_id, "ADJUSTMENT_REFUND_PAID", ts, actor_id, "finance",
                   {"adjustment_id": adj_id, "refund_id": rid, "amount_fen": amount})
        else:
            raise BusinessError(400, "UNKNOWN_ADJUST_KIND", f"未知调整类型: {kind}")
        conn.execute("UPDATE adjustments SET status='EXECUTED', execute_actor_id=?, executed_at=?, result=? WHERE id=?",
                     (actor_id, ts, json.dumps(result, ensure_ascii=False), adj_id))
    return get_adjustment(adj_id)


# ---------------------------------------------------------------- 工作台与对账

def workbench() -> dict[str, Any]:
    with db.txn() as conn:
        def q(sql, args=()):
            return db.rows_to_dicts(conn.execute(sql, args).fetchall())
        cs_queue = q("SELECT r.*, o.id AS order_id2 FROM rmas r JOIN orders o ON o.id=r.order_id "
                     "WHERE r.status IN ('SUBMITTED','NEED_PROOF') ORDER BY r.created_at")
        customer_wait = q("SELECT * FROM rmas WHERE status IN ('AWAIT_RETURN','RETURN_IN_TRANSIT','WAIT_REPLACEMENT_STOCK') ORDER BY updated_at")
        arrive_queue = q("SELECT s.*, r.status AS rma_status FROM shipments s JOIN rmas r ON r.id=s.rma_id "
                         "WHERE s.kind='RETURN' AND s.status='HANDED_OVER' ORDER BY s.handed_at")
        inspect_queue = q("SELECT * FROM rmas WHERE status='RETURN_ARRIVED' ORDER BY updated_at")
        review_queue = q("SELECT rc.*, i.unit_no, i.sku_key FROM review_cases rc JOIN rma_items i ON i.id=rc.rma_item_id "
                        "WHERE rc.status='PENDING' ORDER BY rc.created_at")
        refund_queue = q("SELECT * FROM refunds WHERE status IN ('DRAFT','PAYING','UNKNOWN','FAILED') ORDER BY created_at")
        money_adj_queue = q("SELECT * FROM adjustments WHERE kind='MONEY_ADJUST' AND status IN ('PROPOSED','APPROVED') ORDER BY proposed_at")
        dispatch_queue = q("SELECT * FROM rmas WHERE status='REPLACEMENT_READY' ORDER BY updated_at")
        ship_queue = q("SELECT * FROM shipments WHERE kind='REPLACEMENT' AND status='HANDED_OVER' ORDER BY handed_at")
        counts = {
            "cs": len(cs_queue), "customer_wait": len(customer_wait), "arrive": len(arrive_queue),
            "inspect": len(inspect_queue), "review": len(review_queue), "refund": len(refund_queue),
            "money_adjust": len(money_adj_queue), "dispatch": len(dispatch_queue), "replacement_in_transit": len(ship_queue),
        }
        return {"counts": counts, "cs_queue": cs_queue, "customer_wait": customer_wait, "arrive_queue": arrive_queue,
                "inspect_queue": inspect_queue, "review_queue": review_queue, "refund_queue": refund_queue,
                "money_adjust_queue": money_adj_queue, "dispatch_queue": dispatch_queue, "ship_queue": ship_queue}


def reconcile() -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: Any):
        checks.append({"key": name, "name": name, "ok": bool(ok), "detail": detail})

    with db.txn() as conn:
        # 1. 库存桶非负且可售非负；台账重算与余额一致
        for p in conn.execute("SELECT * FROM products ORDER BY sku_key").fetchall():
            ok = p["stock_on_hand"] >= 0 and p["stock_reserved"] >= 0 and p["stock_quarantine"] >= 0 and p["stock_on_hand"] - p["stock_reserved"] >= 0
            sums = conn.execute(
                "SELECT COALESCE(SUM(delta_on_hand),0) a, COALESCE(SUM(delta_reserved),0) r, COALESCE(SUM(delta_quarantine),0) q "
                "FROM stock_ledger WHERE sku_key=?", (p["sku_key"],)).fetchone()
            ledger_ok = sums["a"] == p["stock_on_hand"] and sums["r"] == p["stock_reserved"] and sums["q"] == p["stock_quarantine"]
            add(f"库存桶与台账一致·{p['sku_key']}", ok and ledger_ok,
                {"counters": {"on_hand": p["stock_on_hand"], "reserved": p["stock_reserved"], "quarantine": p["stock_quarantine"],
                              "available": p["stock_on_hand"] - p["stock_reserved"]},
                 "ledger_sum": dict(sums)})
            rsv_sum = conn.execute("SELECT COALESCE(SUM(qty),0) n FROM reservations WHERE sku_key=? AND status='ACTIVE'",
                                   (p["sku_key"],)).fetchone()["n"]
            add(f"有效预留=reserved·{p['sku_key']}", rsv_sum == p["stock_reserved"],
                {"active_reservation_qty": rsv_sum, "stock_reserved": p["stock_reserved"]})

        # 2. 同一具体件不得同时占两张未结束申请
        dup = conn.execute(
            "SELECT unit_id, COUNT(DISTINCT rma_id) n, GROUP_CONCAT(DISTINCT rma_id) rmas "
            "FROM rma_items ri JOIN rmas r ON r.id=ri.rma_id "
            "WHERE r.status NOT IN ('CANCELLED','CS_REJECTED') GROUP BY unit_id HAVING n>1").fetchall()
        add("同一具体件不跨未结束申请重复占用", len(dup) == 0, db.rows_to_dicts(dup))

        # 3. order_units 占用指针与 rma_items 一致
        bad_ptr = conn.execute(
            "SELECT u.id, u.current_rma_id FROM order_units u WHERE u.current_rma_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM rma_items ri WHERE ri.unit_id=u.id AND ri.rma_id=u.current_rma_id)").fetchall()
        add("具体件占用指针有效", len(bad_ptr) == 0, db.rows_to_dicts(bad_ptr))

        # 4. 退款金额 = 合格可退件原实付之和；成功退款必有且仅有一笔钱账
        for rf in conn.execute("SELECT * FROM refunds").fetchall():
            if rf["adjustment_id"]:
                continue
            expected = conn.execute(
                "SELECT COALESCE(SUM(ri.unit_price_fen),0) a FROM rma_items ri WHERE ri.rma_id=? AND ri.refund_eligible=1",
                (rf["rma_id"],)).fetchone()["a"]
            add(f"退款金额=合格件原实付·{rf['id']}", rf["amount_fen"] == expected,
                {"refund": rf["amount_fen"], "expected": expected, "status": rf["status"]})
            if rf["status"] == "SUCCESS":
                m = conn.execute("SELECT COUNT(*) n, COALESCE(SUM(amount_fen),0) a FROM money_ledger WHERE idempotency_key=?",
                                 (f"MONEY:REFUND:{rf['id']}",)).fetchone()
                add(f"成功退款钱账唯一·{rf['id']}", m["n"] == 1 and m["a"] == rf["amount_fen"], dict(m))

        # 5. 换货出库数量 = CONSUMED 预留数；COMPLETED 换货单无未消耗合格件
        for rma in conn.execute("SELECT * FROM rmas WHERE type='EXCHANGE'").fetchall():
            consumed = conn.execute("SELECT COUNT(*) n FROM reservations WHERE rma_id=? AND status='CONSUMED'", (rma["id"],)).fetchone()["n"]
            ship_qty = conn.execute("SELECT COALESCE(SUM(qty),0) q FROM shipments WHERE rma_id=? AND kind='REPLACEMENT'", (rma["id"],)).fetchone()["q"]
            add(f"换货出库与消耗预留一致·{rma['id']}", consumed == ship_qty, {"consumed": consumed, "shipment_qty": ship_qty, "status": rma["status"]})
            if rma["status"] == "COMPLETED" and not rma["converted_to_refund"]:
                pending = conn.execute(
                    "SELECT COUNT(*) n FROM rma_items i WHERE i.rma_id=? AND i.inspect_status='PASSED' "
                    "AND NOT EXISTS (SELECT 1 FROM reservations r WHERE r.rma_item_id=i.id AND r.status='CONSUMED')",
                    (rma["id"],)).fetchone()["n"]
                add(f"已完成换货无漏发·{rma['id']}", pending == 0, {"unshipped_passed": pending})

        # 6. 钱账借贷平衡概览（演练环境无真实银行）
        money = conn.execute("SELECT direction, COALESCE(SUM(amount_fen),0) a FROM money_ledger GROUP BY direction").fetchall()
        add("钱款台账汇总", True, db.rows_to_dicts(money))

        # 7. 等待队列与预留/订单状态一致
        bad_wl = conn.execute(
            "SELECT w.* FROM waitlist w WHERE w.status='WAITING' AND w.kind='EXCHANGE' AND "
            "NOT EXISTS (SELECT 1 FROM reservations r WHERE r.id=w.ref_id AND r.status='WAITING')").fetchall()
        add("换货等待队列对应 WAITING 预留", len(bad_wl) == 0, db.rows_to_dicts(bad_wl))
        bad_sale = conn.execute(
            "SELECT w.* FROM waitlist w WHERE w.status='WAITING' AND w.kind='SALE' AND "
            "NOT EXISTS (SELECT 1 FROM orders o WHERE o.id=w.ref_id AND o.status='WAIT_STOCK')").fetchall()
        add("销售等待队列对应 WAIT_STOCK 订单", len(bad_sale) == 0, db.rows_to_dicts(bad_sale))

    ok_all = all(c["ok"] for c in checks)
    return {"ok": ok_all, "checks": checks,
            "summary": {"total": len(checks), "passed": sum(1 for c in checks if c["ok"]), "failed": sum(1 for c in checks if not c["ok"])}}
