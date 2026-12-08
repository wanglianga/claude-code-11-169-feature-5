"""本地演练剧本：每个场景都调用与 HTTP 端点相同的领域服务，按实际动作演算，
不预置任何完成日期/结果数据集。剧本时间通过 ts 注入（脚本日历），并发场景用真实线程竞争。
"""
from __future__ import annotations

import json
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from . import collab_scenarios, db, domain

# 剧本固定日历锚点见 domain.scn_ts（2026-12-01 起）

SCENARIO_KEYS = [
    "canonical-five-days",
    "short-pack",
    "wrong-extra",
    "duplicate-unit",
    "cancel-race",
    "last-unit-race",
    "payment-lost",
    "miscount-stock",
    "post-exchange-adjust",
    "stockout-choice",
    # 供应商协同（见 collab_scenarios.py）
    "collab-four-questions",
    "collab-scope-guard",
    "collab-revoke-handback",
    "collab-conflict-recheck",
]


class Script:
    def __init__(self, key: str, title: str, desc: str):
        self.key = key
        self.title = title
        self.desc = desc
        self.trace: list[dict[str, Any]] = []
        self.checks: list[dict[str, Any]] = []

    def log(self, ts: str, action: str, detail: Any = None, ok: bool = True) -> None:
        self.trace.append({"seq": len(self.trace) + 1, "ts": ts, "action": action,
                           "detail": detail if detail is not None else {}, "ok": ok})

    def check(self, name: str, ok: bool, detail: Any = None) -> None:
        self.checks.append({"name": name, "ok": bool(ok), "detail": detail if detail is not None else {}})

    def result(self, final: dict[str, Any], ok: bool | None = None) -> dict[str, Any]:
        all_ok = all(c["ok"] for c in self.checks) if self.checks else True
        return {"key": self.key, "title": self.title, "description": self.desc,
                "protocol": "APPROVE_RESERVE_V1", "trace": self.trace, "checks": self.checks,
                "final": final, "ok": all_ok if ok is None else (all_ok and ok)}


def purge_tag(tag: str) -> None:
    """重跑同一剧本前清理该 tag 的全部演算数据（确定性 ID + run_id 标记）。"""
    with db.txn() as conn:
        for table in ["rma_events", "rma_items", "review_cases", "shipments", "reservations",
                      "refunds", "money_ledger", "waitlist", "adjustments", "stock_ledger",
                      "order_units", "order_lines", "orders", "rmas", "products",
                      "collab_access_logs", "collab_attachments", "collab_messages",
                      "collab_supplier_actions", "collab_decisions", "collab_questions",
                      "collab_grants"]:
            col = "run_id"
            try:
                conn.execute(f"DELETE FROM {table} WHERE {col}=?", (tag,))
            except Exception:
                pass
        conn.execute("DELETE FROM drill_runs WHERE scenario_key=?", (tag,))


def ensure_users(ids: list[tuple[str, str, str]]) -> None:
    pw = db.hash_password("demo123")
    with db.txn() as conn:
        for uid, username, name in ids:
            conn.execute(
                "INSERT OR IGNORE INTO users(id,username,password_hash,name,role,note) VALUES(?,?,?,?, 'customer','剧本演员')",
                (uid, username, pw, name),
            )


def make_sku(tag: str, sku: str, title: str, spec: str, price_fen: int, stock: int,
             model: str = "演练型号") -> None:
    ts = domain.scn_ts(0, 8)
    with db.txn() as conn:
        conn.execute(
            "INSERT INTO products(sku_key,product_id,model,title,spec_name,list_price_fen,stock_on_hand,stock_reserved,stock_quarantine,run_id)"
            " VALUES(?,?,?,?,?,?,?,0,0,?)",
            (sku, "P-" + sku, model, title, spec, price_fen, stock, tag),
        )
        conn.execute(
            "INSERT INTO stock_ledger(ts,sku_key,delta_on_hand,delta_reserved,delta_quarantine,"
            "balance_on_hand,balance_reserved,balance_quarantine,reason,ref_type,ref_id,actor_id,note,run_id)"
            " VALUES(?,?,?,0,0,?,?,0,'OPENING_BALANCE','scenario',?,'drill','剧本初始可售库存',?)",
            (ts, sku, stock, stock, stock, tag + "-opening", tag),
        )


def make_delivered_order(tag: str, oid: str, customer: str, sku: str, unit_id: str, unit_no: str,
                         price_fen: int, delivered_ts: str, qty: int = 1,
                         units: list[tuple[str, str]] | None = None) -> str:
    created = domain.parse_ts(delivered_ts) - __import__("datetime").timedelta(days=2)
    created_s = created.isoformat(timespec="seconds")
    line_id = "L-" + oid
    if units is None:
        units = [(unit_id, unit_no)] if qty == 1 else [(f"{unit_id}-{i}", f"{unit_no}-{i}") for i in range(1, qty + 1)]
    with db.txn() as conn:
        conn.execute(
            "INSERT INTO orders(id,customer_id,payer_user_id,payment_no,status,total_fen,created_at,paid_at,delivered_at,delivery_proof,run_id)"
            " VALUES(?,?,?,?, 'DELIVERED',?,?,?,?,NULL,?)",
            (oid, customer, customer, "PAY-" + oid, price_fen * qty, created_s, created_s, delivered_ts, tag),
        )
        conn.execute(
            "INSERT INTO money_ledger(ts,direction,amount_fen,kind,ref_type,ref_id,payer_user_id,actor_id,note,idempotency_key,run_id)"
            " VALUES(?,'IN',?,'PURCHASE','order',?,?,?,'剧本订单实付（演练）',?,?)",
            (created_s, price_fen * qty, oid, customer, customer, f"MONEY:PURCHASE:{oid}", tag),
        )
        p = conn.execute("SELECT title,model,spec_name FROM products WHERE sku_key=?", (sku,)).fetchone()
        conn.execute(
            "INSERT INTO order_lines(id,order_id,sku_key,product_title,model,spec_name,unit_price_fen,qty,delivered_qty,run_id)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (line_id, oid, sku, p["title"], p["model"], p["spec_name"], price_fen, qty, qty, tag),
        )
        for uid, uno in units:
            conn.execute(
                "INSERT INTO order_units(id,line_id,order_id,sku_key,unit_no,status,current_rma_id,run_id)"
                " VALUES(?,?,?,?,?, 'DELIVERED',NULL,?)",
                (uid, line_id, oid, sku, uno, tag),
            )
    return line_id


def sku_balance(sku: str) -> dict[str, int]:
    with db.txn() as conn:
        p = conn.execute("SELECT stock_on_hand oh, stock_reserved rs, stock_quarantine q FROM products WHERE sku_key=?", (sku,)).fetchone()
        return {"on_hand": p["oh"], "reserved": p["rs"], "quarantine": p["q"], "available": p["oh"] - p["rs"]}


# ================================================================ 1. 经典五日样例（协议一）

def scenario_canonical() -> dict[str, Any]:
    tag = "canonical-five-days"
    purge_tag(tag)
    s = Script(tag, "经典五日样例：批准即预留协议",
               "同款可售2件；A/B 第0日获准换货（立即各预留1件）；B 未寄且第2日撤销（仅释放自己的预留）；"
               "C/D 第1日各买1件进入等待；C 在第2日 B 释放后取得一件；A 第3日退物合格并实际补发；D 等第5日补货。")
    SKU = "SCN-CANON-SKU"
    ensure_users([("scn_a", "actor_a", "顾客A"), ("scn_b", "actor_b", "顾客B"),
                  ("scn_c", "actor_c", "顾客C"), ("scn_d", "actor_d", "顾客D")])
    make_sku(tag, SKU, "经典样例同款商品", "标准款 · 黑色", 5000, 2, model="CanonModel")
    t0 = domain.scn_ts(0, 10)
    make_delivered_order(tag, "O-CANON-A", "scn_a", SKU, "U-CANON-A", "CANON-A-0001", 5000, domain.scn_ts(-10, 15))
    make_delivered_order(tag, "O-CANON-B", "scn_b", SKU, "U-CANON-B", "CANON-B-0001", 5000, domain.scn_ts(-9, 15))

    s.log(domain.scn_ts(0, 9), "初始库存", {"sku": SKU, "可售": 2, "在库": 2, "预留": 0})

    a = domain.apply_rma("scn_a", "O-CANON-A", ["U-CANON-A"], "EXCHANGE", "A 申请同款换货",
                        ts=domain.scn_ts(0, 9, 30), run_id=tag, rma_id="RMA-CANON-A")
    s.log(domain.scn_ts(0, 9, 30), "A 提交换货申请", {"rma": "RMA-CANON-A", "unit": "U-CANON-A"})
    b = domain.apply_rma("scn_b", "O-CANON-B", ["U-CANON-B"], "EXCHANGE", "B 申请同款换货",
                        ts=domain.scn_ts(0, 9, 40), run_id=tag, rma_id="RMA-CANON-B")
    s.log(domain.scn_ts(0, 9, 40), "B 提交换货申请", {"rma": "RMA-CANON-B", "unit": "U-CANON-B"})

    domain.cs_decide("RMA-CANON-A", "APPROVE", "u_chen", "资格与规格核对通过，批准并立即预留替换件", t0)
    s.log(t0, "客服批准 A → 同事务预留 RSV-A", sku_balance(SKU))
    domain.cs_decide("RMA-CANON-B", "APPROVE", "u_chen", "资格与规格核对通过，批准并立即预留替换件", domain.scn_ts(0, 10, 5))
    s.log(domain.scn_ts(0, 10, 5), "客服批准 B → 同事务预留 RSV-B（两件替换库存已被 A/B 占满）", sku_balance(SKU))
    bal = sku_balance(SKU)
    s.check("第0日 A/B 各占1件预留，可售为0", bal == {"on_hand": 2, "reserved": 2, "quarantine": 0, "available": 0}, bal)

    c = domain.create_purchase("scn_c", SKU, 1, ts=domain.scn_ts(1, 9), run_id=tag, order_id="O-CANON-C")
    d = domain.create_purchase("scn_d", SKU, 1, ts=domain.scn_ts(1, 9, 5), run_id=tag, order_id="O-CANON-D")
    s.log(domain.scn_ts(1, 9), "C 第1日依序购买1件 → 无现货，进入销售等待队列", c)
    s.log(domain.scn_ts(1, 9, 5), "D 第1日依序购买1件 → 无现货，进入销售等待队列", d)
    s.check("C/D 第1日均无现货可即时成交", c["allocated"] is False and d["allocated"] is False, {"C": c, "D": d})

    domain.register_return_handover("RMA-CANON-A", "RT-CANON-A", "scn_a", domain.scn_ts(0, 16))
    s.log(domain.scn_ts(0, 16), "A 将原物交本地承运（交寄记录）", {"tracking": "RT-CANON-A"})

    canc = domain.cancel_rma("RMA-CANON-B", "scn_b", "B 未寄回，改变主意撤销", domain.scn_ts(2, 11), actor_role="customer")
    s.log(domain.scn_ts(2, 11), "B 第2日撤销 → 仅释放 B 自己的预留；队列 FIFO 分配给 C",
          {"cancel_status": canc["status"], "allocations": canc.get("cancel_allocations"), "balance": sku_balance(SKU)})
    s.check("B 撤销后 RMA 为 CANCELLED", canc["status"] == "CANCELLED", {"status": canc["status"]})
    s.check("释放的1件按队列分给 C（C 第2日取得）",
            any(a.get("ref_id") == "O-CANON-C" for a in canc.get("cancel_allocations", [])),
            canc.get("cancel_allocations"))
    c_order = next(o for o in domain.list_orders() if o["id"] == "O-CANON-C")
    s.check("C 订单第2日已交付", c_order["status"] == "DELIVERED" and c_order["delivered_at"] == domain.scn_ts(2, 11),
            {"status": c_order["status"], "delivered_at": c_order["delivered_at"]})
    s.check("B 撤销后库存 = 在库1 / 预留1(A) / 可售0",
            sku_balance(SKU) == {"on_hand": 1, "reserved": 1, "quarantine": 0, "available": 0}, sku_balance(SKU))

    shp_a = domain.arrive_return_shipment(_shipment_id("RMA-CANON-A", "RT-CANON-A"),
                                          "u_wang", domain.scn_ts(3, 9, 30))
    s.log(domain.scn_ts(3, 9, 30), "A 退件包裹到场（仅记录到场，非验收）", {"shipment": shp_a["id"]})
    ra = domain.rma_detail("RMA-CANON-A")
    item_a = ra["items"][0]["id"]
    insp = domain.submit_inspection("RMA-CANON-A", [{"item_id": item_a, "result": "PASS", "note": "逐件验收合格，规格一致"}],
                                    "u_wang", domain.scn_ts(3, 10))
    s.log(domain.scn_ts(3, 10), "A 退物逐件验收合格 → 原物入隔离桶；A 进入待补发",
          {"status": insp["status"], "balance": sku_balance(SKU)})
    s.check("A 验收合格后状态 REPLACEMENT_READY（预留早已在第0日形成）", insp["status"] == "REPLACEMENT_READY", {"status": insp["status"]})
    s.check("A 退回原物入隔离桶且不计可售", sku_balance(SKU)["quarantine"] == 1, sku_balance(SKU))

    out_a = domain.ship_replacement("RMA-CANON-A", "u_zhao", ts=domain.scn_ts(3, 11), tracking_no="SF-CANON-A-OUT")
    s.log(domain.scn_ts(3, 11), "补发岗办理 A 的真实补发出库（扣在库+扣预留，预留转 CONSUMED）",
          {"tracking": out_a["tracking_no"], "balance": sku_balance(SKU)})
    domain.deliver_shipment(out_a["id"], "carrier-sim", domain.scn_ts(3, 16))
    ra = domain.rma_detail("RMA-CANON-A")
    s.log(domain.scn_ts(3, 16), "A 替换件承运妥投 → A 售后单 COMPLETED", {"status": ra["status"]})
    s.check("A 第3日实际补发并完成", ra["status"] == "COMPLETED" and any(sh["tracking_no"] == "SF-CANON-A-OUT" and sh["status"] == "DELIVERED" for sh in ra["shipments"]),
            {"status": ra["status"], "shipments": [(sh["tracking_no"], sh["kind"], sh["status"]) for sh in ra["shipments"]]})
    rsv_a = [r for r in ra["reservations"]][0]
    s.check("A 的预留已 CONSUMED（发出后不会又释放回可售）", rsv_a["status"] == "CONSUMED", rsv_a)

    rs = domain.restock(SKU, 2, actor_id="u_admin", ts=domain.scn_ts(5, 9), note="第5日补货2件到仓", run_id=tag)
    s.log(domain.scn_ts(5, 9), "第5日补货2件到仓 → FIFO 分配等待队列中的 D",
          {"balance": rs["balances"], "allocations": rs["allocations"]})
    d_order = next(o for o in domain.list_orders() if o["id"] == "O-CANON-D")
    s.check("D 第5日补货后取得1件并交付", d_order["status"] == "DELIVERED" and d_order["delivered_at"] == domain.scn_ts(5, 9),
            {"status": d_order["status"], "delivered_at": d_order["delivered_at"]})

    final_bal = sku_balance(SKU)
    s.check("最终账目：可售在库1（2-C售1-A出库1+补货2-D售1）、预留0、隔离1（A原物）",
            final_bal == {"on_hand": 1, "reserved": 0, "quarantine": 1, "available": 1}, final_bal)
    rb = domain.reconcile()
    s.check("全局对账通过", rb["ok"], {"failed": [c for c in rb["checks"] if not c["ok"]]})
    final = {"inventory": final_bal,
             "rma_A": domain.rma_detail("RMA-CANON-A")["status"],
             "rma_B": domain.rma_detail("RMA-CANON-B")["status"],
             "order_C": c_order["status"], "order_D": d_order["status"]}
    return s.result(final)


def _shipment_id(rma_id: str, tracking: str) -> str:
    d = domain.rma_detail(rma_id)
    for sh in d["shipments"]:
        if sh["tracking_no"] == tracking:
            return sh["id"]
    raise RuntimeError(f"shipment {tracking} not found for {rma_id}")


# ================================================================ 2. 拆包少件（两件各50，只退合格1件→50）

def scenario_short_pack() -> dict[str, Any]:
    tag = "short-pack"
    purge_tag(tag)
    s = Script(tag, "拆包少件：两件实付各50，合格退1件只退50",
               "顾客退回2件同款（各实付5000分），仓管拆包逐件验收：1件合格、1件少件未见；"
               "少件差异由非原经办复核确认；退款严格按合格1件的原实付5000分付给原付款人。")
    SKU = "SCN-SHORT-SKU"
    ensure_users([("scn_short", "actor_short", "顾客·少件")])
    make_sku(tag, SKU, "短袖T恤（演练）", "M码 · 白色", 5000, 5, model="TeeDemo")
    make_delivered_order(tag, "O-SHORT-1", "scn_short", SKU, "U-SHORT-1", "SHORT-0001", 5000,
                         domain.scn_ts(-4, 12), qty=2,
                         units=[("U-SHORT-1", "SHORT-0001"), ("U-SHORT-2", "SHORT-0002")])

    rma = domain.apply_rma("scn_short", "O-SHORT-1", ["U-SHORT-1", "U-SHORT-2"], "RETURN_REFUND",
                           "拆包后申请退两件", ts=domain.scn_ts(0, 10), run_id=tag, rma_id="RMA-SHORT-1")
    s.log(domain.scn_ts(0, 10), "顾客对2个具体件提交退货退款", {"rma": "RMA-SHORT-1"})
    domain.cs_decide("RMA-SHORT-1", "APPROVE", "u_chen", "资格通过", domain.scn_ts(0, 11))
    domain.register_return_handover("RMA-SHORT-1", "RT-SHORT-1", "scn_short", domain.scn_ts(1, 10))
    shp = _shipment_id("RMA-SHORT-1", "RT-SHORT-1")
    domain.arrive_return_shipment(shp, "u_wang", domain.scn_ts(2, 10))
    s.log(domain.scn_ts(2, 10), "包裹到场，仓管准备拆包逐件清点")

    items = {i["unit_no"]: i["id"] for i in rma["items"]}
    insp = domain.submit_inspection(
        "RMA-SHORT-1",
        [{"item_id": items["SHORT-0001"], "result": "PASS", "note": "件1齐全且合格"},
         {"item_id": items["SHORT-0002"], "result": "MISSING", "note": "拆包清点：包裹内仅1件，第二件未见（少件）"}],
        "u_wang", domain.scn_ts(3, 14))
    s.log(domain.scn_ts(3, 14), "逐件验收：SHORT-0001 合格；SHORT-0002 少件，生成争议复核单",
          {"status": insp["status"], "reviews": [(r["id"], r["discrepancy_type"], r["status"]) for r in insp["reviews"]]})
    case_missing = next(r["id"] for r in insp["reviews"] if r["discrepancy_type"] == "MISSING")

    blocked = None
    try:
        domain.review_dispute(case_missing, "CONFIRM", "u_wang", "原经办试图自审", domain.scn_ts(3, 15))
    except domain.BusinessError as e:
        blocked = {"code": e.code, "message": e.message}
    s.check("原经办 u_wang 不能复核自己的验收差异（403）", blocked is not None and blocked["code"] == "REVIEWER_CONFLICT", blocked)

    domain.review_dispute(case_missing, "CONFIRM", "u_li", "复核称重与拆包录像：确认少寄1件，该件不予退款", domain.scn_ts(4, 9))
    rma = domain.rma_detail("RMA-SHORT-1")
    s.log(domain.scn_ts(4, 9), "非原经办 u_li 复核确认少件", {"status": rma["status"]})
    rf = rma["refunds"][0]
    s.check("退款单金额仅5000分（合格1件×50），不是整单10000", rf["amount_fen"] == 5000, rf)

    paid = domain.submit_refund(rf["id"], "u_qian", "SUCCESS", domain.scn_ts(4, 10))
    s.log(domain.scn_ts(4, 10), "财务按原退款号发起退款并成功", {"refund": paid["refund"]["id"], "amount": paid["refund"]["amount_fen"]})
    rma = domain.rma_detail("RMA-SHORT-1")
    money = _money_for_refund(rf["id"])
    s.check("退款状态 SUCCESS 且钱账唯一一笔5000，付给原付款人 scn_short",
            paid["refund"]["status"] == "SUCCESS" and money == [{"amount": 5000, "payer": "scn_short"}], money)
    s.check("售后单办结 COMPLETED", rma["status"] == "COMPLETED", {"status": rma["status"]})
    bal = sku_balance(SKU)
    s.check("仅合格1件进入隔离桶（少件无实物入账）", bal["quarantine"] == 1, bal)
    rb = domain.reconcile()
    s.check("全局对账通过", rb["ok"], [c for c in rb["checks"] if not c["ok"]])
    return s.result({"refund_amount_fen": 5000, "refund_id": rf["id"], "inventory": bal, "rma_status": rma["status"]})


def _money_for_refund(refund_id: str) -> list[dict[str, Any]]:
    with db.txn() as conn:
        rows = conn.execute("SELECT amount_fen, payer_user_id FROM money_ledger WHERE idempotency_key=?",
                            (f"MONEY:REFUND:{refund_id}",)).fetchall()
        return [{"amount": r["amount_fen"], "payer": r["payer_user_id"]} for r in rows]


# ================================================================ 3. 错物 + 多塞一件

def scenario_wrong_extra() -> dict[str, Any]:
    tag = "wrong-extra"
    purge_tag(tag)
    s = Script(tag, "错物与多塞一件：独立核查，不按整单退款",
               "退回2件：1件实为不同型号（错物，不混入本规格库存）；另1件合格但包裹多塞1件无主物（登记保管、不入库不退款）。")
    SKU = "SCN-WRONG-SKU"
    ensure_users([("scn_wrong", "actor_wrong", "顾客·错物")])
    make_sku(tag, SKU, "键界 K87 机械键盘", "87键 · 青轴 · 蓝光", 25900, 3, model="K87")
    make_delivered_order(tag, "O-WRONG-1", "scn_wrong", SKU, "U-W1", "K87-BLU-0001", 25900, domain.scn_ts(-6, 11), qty=2,
                         units=[("U-W1", "K87-BLU-0001"), ("U-W2", "K87-BLU-0002")])
    rma = domain.apply_rma("scn_wrong", "O-WRONG-1", ["U-W1", "U-W2"], "RETURN_REFUND", "退回两把键盘",
                           ts=domain.scn_ts(0, 10), run_id=tag, rma_id="RMA-WRONG-1")
    domain.cs_decide("RMA-WRONG-1", "APPROVE", "u_chen", "通过", domain.scn_ts(0, 11))
    domain.register_return_handover("RMA-WRONG-1", "RT-WRONG-1", "scn_wrong", domain.scn_ts(1, 10))
    domain.arrive_return_shipment(_shipment_id("RMA-WRONG-1", "RT-WRONG-1"), "u_wang", domain.scn_ts(2, 10))
    items = {i["unit_no"]: i["id"] for i in rma["items"]}
    insp = domain.submit_inspection(
        "RMA-WRONG-1",
        [{"item_id": items["K87-BLU-0001"], "result": "WRONG_ITEM",
          "note": "拆包发现该件实为 M2 无线鼠标（石墨黑），与申请规格 K87青轴 完全不符，不得按同型号名混用"},
         {"item_id": items["K87-BLU-0002"], "result": "PASS",
          "note": "本规格键盘合格；包裹内另多出1件无主鼠标（多塞一件），已登记差异保管，不入库存、不退款"}],
        "u_wang", domain.scn_ts(3, 15))
    case_wrong = next(r["id"] for r in insp["reviews"] if r["discrepancy_type"] == "WRONG_ITEM")
    domain.review_dispute(case_wrong, "CONFIRM", "u_li", "复核确认错物：错物单独保管并联系顾客取回，不计入 K87 任何库存桶", domain.scn_ts(4, 10))
    rma = domain.rma_detail("RMA-WRONG-1")
    rf = rma["refunds"][0]
    domain.submit_refund(rf["id"], "u_qian", "SUCCESS", domain.scn_ts(4, 11))
    s.log(domain.scn_ts(4, 11), "仅对合格的 K87-BLU-0002 退款 25900；错物与多塞物均未入可售/隔离账",
          {"refund": rf["amount_fen"], "inventory": sku_balance(SKU)})
    s.check("退款仅 25900（1件合格），非整单 51800", rf["amount_fen"] == 25900, rf)
    bal = sku_balance(SKU)
    s.check("本 SKU 隔离桶仅 +1（合格键盘）；错物/多塞物未混入", bal["quarantine"] == 1 and bal["on_hand"] == 3, bal)
    # 错物描述留在事件/差异记录中可追溯
    ev_notes = " ".join(e.get("detail") or "" for e in rma["events"])
    s.check("错物与多塞一件均有独立核查记录", "WRONG_ITEM" in ev_notes and "多塞" in ev_notes, {"events": len(rma["events"])})
    rb = domain.reconcile()
    s.check("全局对账通过", rb["ok"], [c for c in rb["checks"] if not c["ok"]])
    return s.result({"refund_amount_fen": 25900, "inventory": bal})


# ================================================================ 4. 跨申请重复退同一具体件

def scenario_duplicate_unit() -> dict[str, Any]:
    tag = "duplicate-unit"
    purge_tag(tag)
    s = Script(tag, "跨申请重复退同一具体件被拦截",
               "同一实物件 U-DUP-1 在 RMA-DUP-1 未结束时尝试再次申请，系统以具体件唯一占用拒绝；撤销释放后才可再次申请。")
    SKU = "SCN-DUP-SKU"
    ensure_users([("scn_dup", "actor_dup", "顾客·重复退")])
    make_sku(tag, SKU, "降噪耳机（演练）", "标准版 · 米白", 19900, 4)
    make_delivered_order(tag, "O-DUP-1", "scn_dup", SKU, "U-DUP-1", "DUP-0001", 19900, domain.scn_ts(-2, 10))
    r1 = domain.apply_rma("scn_dup", "O-DUP-1", ["U-DUP-1"], "EXCHANGE", "第一次申请换货",
                          ts=domain.scn_ts(0, 9), run_id=tag, rma_id="RMA-DUP-1")
    domain.cs_decide("RMA-DUP-1", "APPROVE", "u_chen", "批准并预留", domain.scn_ts(0, 10))
    s.log(domain.scn_ts(0, 10), "RMA-DUP-1 批准，U-DUP-1 处于 IN_RMA 占用，替换件预留 ACTIVE", sku_balance(SKU))

    blocked = None
    try:
        domain.apply_rma("scn_dup", "O-DUP-1", ["U-DUP-1"], "RETURN_REFUND", "试图就同一件再申请退款",
                         ts=domain.scn_ts(0, 11), run_id=tag, rma_id="RMA-DUP-2-BAD")
    except domain.BusinessError as e:
        blocked = {"code": e.code, "message": e.message, "extra": e.extra}
    s.log(domain.scn_ts(0, 11), "第二次申请同一具体件 → 被拒绝", blocked, ok=blocked is not None and blocked["code"] == "UNIT_OCCUPIED")
    s.check("跨申请重复退同物被 UNIT_OCCUPIED 拦截", blocked is not None and blocked["code"] == "UNIT_OCCUPIED"
            and blocked["extra"].get("rma_id") == "RMA-DUP-1", blocked)
    s.check("被拒申请没有产生 RMA 数据",
            _count_rma("RMA-DUP-2-BAD") == 0, {"count": _count_rma("RMA-DUP-2-BAD")})

    domain.cancel_rma("RMA-DUP-1", "scn_dup", "误操作，撤销第一单", domain.scn_ts(1, 9))
    s.log(domain.scn_ts(1, 9), "撤销 RMA-DUP-1：具体件释放、预留释放", {"unit": _unit_state("U-DUP-1"), "balance": sku_balance(SKU)})
    r2 = domain.apply_rma("scn_dup", "O-DUP-1", ["U-DUP-1"], "EXCHANGE", "释放后重新申请换货",
                          ts=domain.scn_ts(1, 10), run_id=tag, rma_id="RMA-DUP-2")
    domain.cs_decide("RMA-DUP-2", "APPROVE", "u_chen", "重新批准并预留", domain.scn_ts(1, 11))
    s.check("释放后同一具体件可在新申请 RMA-DUP-2 中使用", r2["id"] == "RMA-DUP-2" and _unit_state("U-DUP-1") == "IN_RMA",
            {"unit": _unit_state("U-DUP-1")})
    s.check("任意时刻该件只关联一张未结束申请", _dup_unit_count() == 0, {"dup": _dup_unit_count()})
    rb = domain.reconcile()
    s.check("全局对账通过", rb["ok"], [c for c in rb["checks"] if not c["ok"]])
    return s.result({"second_rma": "RMA-DUP-2", "balance": sku_balance(SKU)})


def _count_rma(rma_id: str) -> int:
    with db.txn() as conn:
        return conn.execute("SELECT COUNT(*) n FROM rmas WHERE id=?", (rma_id,)).fetchone()["n"]


def _unit_state(uid: str) -> str:
    with db.txn() as conn:
        return conn.execute("SELECT status, current_rma_id FROM order_units WHERE id=?", (uid,)).fetchone()["status"]


def _dup_unit_count() -> int:
    with db.txn() as conn:
        return conn.execute(
            "SELECT COUNT(*) n FROM (SELECT unit_id FROM rma_items ri JOIN rmas r ON r.id=ri.rma_id "
            "WHERE r.status NOT IN ('CANCELLED','CS_REJECTED') GROUP BY unit_id HAVING COUNT(DISTINCT rma_id)>1)").fetchone()["n"]


# ================================================================ 5. 撤销与收货同刻（真实线程竞争，多轮）

def scenario_cancel_race() -> dict[str, Any]:
    tag = "cancel-race"
    purge_tag(tag)
    s = Script(tag, "撤销与收货同刻：条件状态机 + 写锁保证只有一个结果",
               "每轮构造一张已批准已预留、退件已到场的换货单，两个线程在同一时刻分别执行「顾客撤销」与「仓管验收合格」；"
               "SQLite 写事务串行化 + 状态条件守卫，保证恰有一个动作生效、另一个得到冲突，且钱物账始终一致。")
    SKU = "SCN-CANCELRACE-SKU"
    ROUNDS = 8
    ensure_users([("scn_race", "actor_race", "顾客·同刻")])
    make_sku(tag, SKU, "竞争演练同款", "标准规格", 5000, ROUNDS * 3)
    outcomes: list[dict[str, Any]] = []
    for i in range(1, ROUNDS + 1):
        rid = f"RMA-RACE-{i}"
        uid = f"U-RACE-{i}"
        oid = f"O-RACE-{i}"
        make_delivered_order(tag, oid, "scn_race", SKU, uid, f"RACE-{i:04d}", 5000, domain.scn_ts(-3, 10))
        domain.apply_rma("scn_race", oid, [uid], "EXCHANGE", f"第{i}轮竞争单", ts=domain.scn_ts(6, 9), run_id=tag, rma_id=rid)
        domain.cs_decide(rid, "APPROVE", "u_chen", "批准预留", domain.scn_ts(6, 10))
        domain.register_return_handover(rid, f"RT-RACE-{i}", "scn_race", domain.scn_ts(6, 15))
        domain.arrive_return_shipment(_shipment_id(rid, f"RT-RACE-{i}"), "u_wang", domain.scn_ts(7, 9))
        item_id = domain.rma_detail(rid)["items"][0]["id"]
        barrier = threading.Barrier(2)
        race_ts = domain.scn_ts(7, 12)

        def do_cancel() -> dict[str, Any]:
            barrier.wait()
            try:
                d = domain.cancel_rma(rid, "scn_race", "同刻撤销", race_ts)
                return {"actor": "cancel", "ok": True, "status": d["status"]}
            except domain.BusinessError as e:
                return {"actor": "cancel", "ok": False, "code": e.code, "message": e.message}

        def do_inspect() -> dict[str, Any]:
            barrier.wait()
            try:
                d = domain.submit_inspection(rid, [{"item_id": item_id, "result": "PASS"}], "u_wang", race_ts)
                return {"actor": "inspect", "ok": True, "status": d["status"]}
            except domain.BusinessError as e:
                return {"actor": "inspect", "ok": False, "code": e.code, "message": e.message}

        with ThreadPoolExecutor(max_workers=2) as ex:
            futs = [ex.submit(do_cancel), ex.submit(do_inspect)]
            res = [f.result() for f in futs]
        cancel_res = next(r for r in res if r["actor"] == "cancel")
        inspect_res = next(r for r in res if r["actor"] == "inspect")
        final = domain.rma_detail(rid)
        winner = "cancel" if final["status"] == "CANCELLED" else "inspect"
        round_ok = True
        detail: dict[str, Any] = {"cancel": cancel_res, "inspect": inspect_res, "final_status": final["status"], "winner": winner}
        if winner == "cancel":
            round_ok = (cancel_res["ok"] and not inspect_res["ok"] and inspect_res.get("code") == "BAD_STATE"
                        and final["reservations"][0]["status"] == "RELEASED" and _unit_state(uid) == "DELIVERED")
        else:
            round_ok = (inspect_res["ok"] and not cancel_res["ok"] and cancel_res.get("code") == "CANCEL_STATE"
                        and final["status"] == "REPLACEMENT_READY" and final["reservations"][0]["status"] == "ACTIVE"
                        and _unit_state(uid) == "RETURNED_QUARANTINE")
        outcomes.append({"round": i, **detail, "consistent": round_ok})
        s.log(race_ts, f"第{i}轮同刻竞争结果：{winner} 生效", detail, ok=round_ok)
        s.check(f"第{i}轮恰有一个结果且账目一致", round_ok, detail)
    wins_cancel = sum(1 for o in outcomes if o["winner"] == "cancel")
    s.log(domain.scn_ts(7, 13), f"8轮竞争完成：撤销胜 {wins_cancel} 轮，验收胜 {ROUNDS - wins_cancel} 轮（两种串行结果均合法，关键是唯一生效）",
          {"cancel_wins": wins_cancel, "inspect_wins": ROUNDS - wins_cancel})
    rb = domain.reconcile()
    s.check("竞争后全局对账通过", rb["ok"], [c for c in rb["checks"] if not c["ok"]])
    return s.result({"rounds": ROUNDS, "cancel_wins": wins_cancel, "inspect_wins": ROUNDS - wins_cancel, "outcomes": outcomes})


# ================================================================ 6. 旧库存页抢末件（真实并发购买）

def scenario_last_unit_race() -> dict[str, Any]:
    tag = "last-unit-race"
    purge_tag(tag)
    s = Script(tag, "旧库存页抢最后一件：原子占用只许一人成功",
               "两个浏览器页都看到可售1件（旧快照）并同时提交购买；后端写锁串行 + 可售守卫，仅一人取得有效出库，另一人进入等待。")
    SKU = "SCN-LASTUNIT-SKU"
    ensure_users([("scn_buy1", "actor_buy1", "买家甲"), ("scn_buy2", "actor_buy2", "买家乙")])
    make_sku(tag, SKU, "末件竞争商品", "唯一规格", 9900, 1)
    stale = sku_balance(SKU)
    s.log(domain.scn_ts(8, 9), "两个旧库存页快照均显示可售 1 件", {"stale_page_view": stale, "tabs": ["页面甲", "页面乙"]})
    barrier = threading.Barrier(2)
    ts = domain.scn_ts(8, 10)

    def buy(cid: str, oid: str) -> dict[str, Any]:
        barrier.wait()
        try:
            r = domain.create_purchase(cid, SKU, 1, ts=ts, run_id=tag, order_id=oid)
            return {"customer": cid, "ok": True, "allocated": r["allocated"], "status": r["status"], "order_id": oid}
        except domain.BusinessError as e:
            return {"customer": cid, "ok": False, "code": e.code, "message": e.message}

    with ThreadPoolExecutor(max_workers=2) as ex:
        futs = [ex.submit(buy, "scn_buy1", "O-LAST-1"), ex.submit(buy, "scn_buy2", "O-LAST-2")]
        results = [f.result() for f in futs]
    winners = [r for r in results if r.get("allocated") is True]
    losers = [r for r in results if r.get("allocated") is False]
    s.log(ts, "两个并发购买请求完成", {"results": results, "final_balance": sku_balance(SKU)})
    s.check("恰有一人取得最后一件有效出库", len(winners) == 1, {"winners": winners})
    s.check("另一人无货并进入等待队列（不产生负库存）", len(losers) == 1, {"losers": losers})
    bal = sku_balance(SKU)
    s.check("最终在库0、预留0（正常销售直接出库）", bal == {"on_hand": 0, "reserved": 0, "quarantine": 0, "available": 0}, bal)
    rb = domain.reconcile()
    s.check("全局对账通过", rb["ok"], [c for c in rb["checks"] if not c["ok"]])
    return s.result({"results": results, "balance": bal})


# ================================================================ 7. 支付回执丢失（按原退款号查询，不另退）

def scenario_payment_lost() -> dict[str, Any]:
    tag = "payment-lost"
    purge_tag(tag)
    s = Script(tag, "支付回执丢失：按原退款号查询确认，绝不另退一次",
               "合格退件1件（5000分）生成退款；财务发起时演练网关回执丢失（网关侧已成功）→ 退款 UNKNOWN；"
               "重复发起被拒；按原退款号查询得到 SUCCESS 并幂等补记唯一一笔钱账。")
    SKU = "SCN-PAYLOST-SKU"
    ensure_users([("scn_pay", "actor_pay", "顾客·回执丢失")])
    make_sku(tag, SKU, "退款演练商品", "标准规格", 5000, 3)
    make_delivered_order(tag, "O-PAY-1", "scn_pay", SKU, "U-PAY-1", "PAY-0001", 5000, domain.scn_ts(-2, 10))
    domain.apply_rma("scn_pay", "O-PAY-1", ["U-PAY-1"], "RETURN_REFUND", "退货退款",
                     ts=domain.scn_ts(0, 10), run_id=tag, rma_id="RMA-PAY-1")
    domain.cs_decide("RMA-PAY-1", "APPROVE", "u_chen", "通过", domain.scn_ts(0, 11))
    domain.register_return_handover("RMA-PAY-1", "RT-PAY-1", "scn_pay", domain.scn_ts(1, 10))
    domain.arrive_return_shipment(_shipment_id("RMA-PAY-1", "RT-PAY-1"), "u_wang", domain.scn_ts(2, 10))
    item_id = domain.rma_detail("RMA-PAY-1")["items"][0]["id"]
    domain.submit_inspection("RMA-PAY-1", [{"item_id": item_id, "result": "PASS"}], "u_wang", domain.scn_ts(3, 10))
    rma = domain.rma_detail("RMA-PAY-1")
    rf_id = rma["refunds"][0]["id"]
    s.log(domain.scn_ts(3, 11), "验收合格，生成退款单（退款号即原退款号）", {"refund_id": rf_id, "amount": 5000})

    lost = domain.submit_refund(rf_id, "u_qian", "LOST", domain.scn_ts(3, 12))
    s.log(domain.scn_ts(3, 12), "发起退款：支付回执丢失 → 退款 UNKNOWN（网关侧实为 SUCCESS）", lost)
    s.check("退款状态为 UNKNOWN 且尚未记出钱账", lost["refund"]["status"] == "UNKNOWN" and _money_for_refund(rf_id) == [],
            {"refund_status": lost["refund"]["status"], "money": _money_for_refund(rf_id)})

    blocked = None
    try:
        domain.submit_refund(rf_id, "u_qian", "SUCCESS", domain.scn_ts(3, 13))
    except domain.BusinessError as e:
        blocked = {"code": e.code, "message": e.message}
    s.check("UNKNOWN 状态禁止再次发起退款（提示按原号查询）", blocked is not None and blocked["code"] == "PAY_UNKNOWN_QUERY", blocked)

    q1 = domain.query_refund(rf_id, "u_qian", domain.scn_ts(4, 9))
    s.log(domain.scn_ts(4, 9), "财务按原退款号查询 → 网关返回 SUCCESS，幂等补记出款", q1)
    money1 = _money_for_refund(rf_id)
    s.check("查询后退款 SUCCESS，钱账恰有一笔 5000", q1["refund"]["status"] == "SUCCESS" and money1 == [{"amount": 5000, "payer": "scn_pay"}],
            {"status": q1["refund"]["status"], "money": money1})
    q2 = domain.query_refund(rf_id, "u_qian", domain.scn_ts(4, 10))
    money2 = _money_for_refund(rf_id)
    s.check("再次查询不重复入账（幂等）", len(money2) == 1, {"money": money2, "query_count": q2["refund"]["query_count"]})
    rma = domain.rma_detail("RMA-PAY-1")
    s.check("退款确认后售后单 COMPLETED", rma["status"] == "COMPLETED", {"status": rma["status"]})
    rb = domain.reconcile()
    s.check("全局对账通过", rb["ok"], [c for c in rb["checks"] if not c["ok"]])
    return s.result({"refund_id": rf_id, "final_status": q2["refund"]["status"], "money_rows": money2})


# ================================================================ 8. 换货后原物被误计销售库存

def scenario_miscount() -> dict[str, Any]:
    tag = "miscount-stock"
    purge_tag(tag)
    s = Script(tag, "换货退回原物被误计销售库存：错误调整被拦截，正确再上架须获批",
               "完成一单同款换货后，退回原物在隔离桶；仓管试图用调整把它直接计入可售（重复销售风险）被系统拒绝；"
               "经质检与获准的 RESHELF 调整才允许隔离桶→可售，全程留痕。")
    SKU = "SCN-MISC-SKU"
    ensure_users([("scn_misc", "actor_misc", "顾客·误计")])
    make_sku(tag, SKU, "库存误计演练商品", "标准规格", 5000, 2)
    make_delivered_order(tag, "O-MISC-1", "scn_misc", SKU, "U-MISC-1", "MISC-0001", 5000, domain.scn_ts(-2, 10))
    domain.apply_rma("scn_misc", "O-MISC-1", ["U-MISC-1"], "EXCHANGE", "换货", ts=domain.scn_ts(0, 9), run_id=tag, rma_id="RMA-MISC-1")
    domain.cs_decide("RMA-MISC-1", "APPROVE", "u_chen", "批准预留", domain.scn_ts(0, 10))
    domain.register_return_handover("RMA-MISC-1", "RT-MISC-1", "scn_misc", domain.scn_ts(0, 15))
    domain.arrive_return_shipment(_shipment_id("RMA-MISC-1", "RT-MISC-1"), "u_wang", domain.scn_ts(1, 10))
    item_id = domain.rma_detail("RMA-MISC-1")["items"][0]["id"]
    domain.submit_inspection("RMA-MISC-1", [{"item_id": item_id, "result": "PASS"}], "u_wang", domain.scn_ts(1, 14))
    out = domain.ship_replacement("RMA-MISC-1", "u_zhao", ts=domain.scn_ts(2, 10), tracking_no="SF-MISC-OUT")
    domain.deliver_shipment(out["id"], "carrier-sim", domain.scn_ts(2, 16))
    s.log(domain.scn_ts(2, 16), "换货全流程完成：替换件已出库，退回原物在隔离桶", sku_balance(SKU))
    s.check("换货完成后账目：在库1 / 预留0 / 隔离1", sku_balance(SKU) == {"on_hand": 1, "reserved": 0, "quarantine": 1, "available": 1},
            sku_balance(SKU))

    bad_adj = domain.propose_adjustment("INVENTORY_CORRECTION",
                                        {"sku_key": SKU, "d_on_hand": 1, "d_quarantine": -1,
                                         "note": "误把换货退回原物直接计入可售（未走再上架质检）"},
                                        "u_wang", "仓管误操作：退件想直接计入销售库存", run_id=tag,
                                        ref_type="rma", ref_id="RMA-MISC-1")
    domain.review_adjustment(bad_adj["id"], "APPROVE", "u_admin",
                             "审批虽通过，执行层库存协议仍拦截：隔离桶转可售必须走 RESHELF", domain.scn_ts(3, 8))
    blocked = None
    try:
        domain.execute_adjustment(bad_adj["id"], "u_admin", domain.scn_ts(3, 9))
    except domain.BusinessError as e:
        blocked = {"code": e.code, "message": e.message}
    s.log(domain.scn_ts(3, 9), "执行「退件直接转可售」的更正调整 → 执行层拦截（422）", blocked, ok=blocked is not None)
    s.check("错误误计调整返回 422 ADJUSTMENT_REJECTED", blocked is not None and blocked["code"] == "ADJUSTMENT_REJECTED", blocked)
    s.check("拦截后库存桶未被改动（仍为 1/0/1）", sku_balance(SKU) == {"on_hand": 1, "reserved": 0, "quarantine": 1, "available": 1},
            sku_balance(SKU))
    ledger_reasons = _ledger_reasons(SKU)
    s.check("没有产生错误更正台账（历史不被覆写）", "ADJUST_CORRECTION" not in ledger_reasons, ledger_reasons)

    good_adj = domain.propose_adjustment("RESHELF", {"sku_key": SKU, "qty": 1}, "u_wang",
                                         "退回原物经质检合格，申请再上架为可售", run_id=tag)
    domain.review_adjustment(good_adj["id"], "APPROVE", "u_admin", "质检记录齐全，批准再上架", domain.scn_ts(3, 10))
    executed = domain.execute_adjustment(good_adj["id"], "u_admin", domain.scn_ts(3, 11))
    s.log(domain.scn_ts(3, 11), "获准的 RESHELF 调整执行：隔离桶 -1 → 可售 +1", {"result": executed["result"], "balance": sku_balance(SKU)})
    s.check("正确再上架后：在库2 / 隔离0，台账留痕 ADJUST_RESHELF",
            sku_balance(SKU) == {"on_hand": 2, "reserved": 0, "quarantine": 0, "available": 2}
            and "ADJUST_RESHELF" in _ledger_reasons(SKU), sku_balance(SKU))
    rb = domain.reconcile()
    s.check("全局对账通过", rb["ok"], [c for c in rb["checks"] if not c["ok"]])
    return s.result({"after": sku_balance(SKU), "blocked_adjustment": bad_adj["id"], "reshelf_adjustment": good_adj["id"]})


def _ledger_reasons(sku: str) -> list[str]:
    with db.txn() as conn:
        return [r["reason"] for r in conn.execute("SELECT reason FROM stock_ledger WHERE sku_key=?", (sku,)).fetchall()]


# ================================================================ 9. 换货已发后又请求退钱 → 另核调整

def scenario_post_exchange_adjust() -> dict[str, Any]:
    tag = "post-exchange-adjust"
    purge_tag(tag)
    s = Script(tag, "换货已发后又请求退钱：直接退款被拒，走获准调整",
               "换货替换件已真实补发妥投后，顾客又提出退钱；系统拒绝在原换货单上直接退款（避免双履约），"
               "顾客提交「换货后退款调整」→ 客服另核批准 → 财务经调整单单独付款，原换货履约不被覆写。")
    SKU = "SCN-ADJ-SKU"
    ensure_users([("scn_adj", "actor_adj", "顾客·换货后退款")])
    make_sku(tag, SKU, "换货后调整演练商品", "标准规格", 5000, 2)
    make_delivered_order(tag, "O-ADJ-1", "scn_adj", SKU, "U-ADJ-1", "ADJ-0001", 5000, domain.scn_ts(-2, 10))
    domain.apply_rma("scn_adj", "O-ADJ-1", ["U-ADJ-1"], "EXCHANGE", "换货", ts=domain.scn_ts(0, 9), run_id=tag, rma_id="RMA-ADJ-1")
    domain.cs_decide("RMA-ADJ-1", "APPROVE", "u_chen", "批准", domain.scn_ts(0, 10))
    domain.register_return_handover("RMA-ADJ-1", "RT-ADJ-1", "scn_adj", domain.scn_ts(0, 15))
    domain.arrive_return_shipment(_shipment_id("RMA-ADJ-1", "RT-ADJ-1"), "u_wang", domain.scn_ts(1, 10))
    item_id = domain.rma_detail("RMA-ADJ-1")["items"][0]["id"]
    domain.submit_inspection("RMA-ADJ-1", [{"item_id": item_id, "result": "PASS"}], "u_wang", domain.scn_ts(1, 14))
    out = domain.ship_replacement("RMA-ADJ-1", "u_zhao", ts=domain.scn_ts(2, 10), tracking_no="SF-ADJ-OUT")
    domain.deliver_shipment(out["id"], "carrier-sim", domain.scn_ts(2, 16))

    blocked = None
    try:
        domain.customer_request_refund("RMA-ADJ-1", "scn_adj", domain.scn_ts(3, 9))
    except domain.BusinessError as e:
        blocked = {"code": e.code, "message": e.message}
    s.log(domain.scn_ts(3, 9), "换货妥投后顾客直接请求退原款 → 被拒绝（须另核调整）", blocked, ok=blocked is not None)
    s.check("直接退款返回 EXCHANGE_FULFILLED", blocked is not None and blocked["code"] == "EXCHANGE_FULFILLED", blocked)

    adj = domain.propose_adjustment("MONEY_ADJUST",
                                    {"rma_id": "RMA-ADJ-1", "amount_fen": 5000, "condition": "顾客同意退回替换件/按协商方案处理"},
                                    "scn_adj", "换货已收到但仍申请退钱，附协商说明", run_id=tag,
                                    ref_type="rma", ref_id="RMA-ADJ-1")
    domain.review_adjustment(adj["id"], "APPROVE", "u_chen", "客服另核：符合调整情形，批准按原实付5000分调整退款", domain.scn_ts(3, 11))
    executed = domain.execute_adjustment(adj["id"], "u_qian", domain.scn_ts(3, 12))
    s.log(domain.scn_ts(3, 12), "财务执行获准调整 → 生成独立调整退款并真实出款", executed["result"])

    rma = domain.rma_detail("RMA-ADJ-1")
    normal_refunds = [r for r in rma["refunds"] if not r["adjustment_id"]]
    adj_refund = [r for r in rma["refunds"] if r["adjustment_id"] == adj["id"]]
    money = _money_for_adjustment(adj["id"])
    s.check("原换货单没有普通退款（未双履约）", normal_refunds == [], {"normal": len(normal_refunds)})
    s.check("存在且仅存在一笔调整退款 5000 且 SUCCESS",
            len(adj_refund) == 1 and adj_refund[0]["amount_fen"] == 5000 and adj_refund[0]["status"] == "SUCCESS",
            adj_refund)
    s.check("调整钱账唯一一笔5000，替换发货仍为 DELIVERED（历史未覆写）",
            money == [{"amount": 5000, "payer": "scn_adj"}]
            and any(sh["tracking_no"] == "SF-ADJ-OUT" and sh["status"] == "DELIVERED" for sh in rma["shipments"]),
            {"money": money, "shipments": [(sh["tracking_no"], sh["status"]) for sh in rma["shipments"]]})
    s.check("原换货单仍 COMPLETED，调整以独立单据挂接", rma["status"] == "COMPLETED", {"status": rma["status"]})
    rb = domain.reconcile()
    s.check("全局对账通过", rb["ok"], [c for c in rb["checks"] if not c["ok"]])
    return s.result({"adjustment_id": adj["id"], "adjustment_refund": adj_refund[0]["id"] if adj_refund else None, "money": money})


def _money_for_adjustment(adj_id: str) -> list[dict[str, Any]]:
    with db.txn() as conn:
        rows = conn.execute("SELECT amount_fen, payer_user_id FROM money_ledger WHERE idempotency_key=?",
                            (f"MONEY:ADJUST:{adj_id}",)).fetchall()
        return [{"amount": r["amount_fen"], "payer": r["payer_user_id"]} for r in rows]


# ================================================================ 10. 缺货选择：继续等 vs 明确改退款

def scenario_stockout_choice() -> dict[str, Any]:
    tag = "stockout-choice"
    purge_tag(tag)
    s = Script(tag, "无库存时批准/验收：承诺未形成，顾客明确等补货或改退款",
               "SKU 初始可售0：E/F 第0日获准换货但只能登记 WAITING；第3日两人退物均合格仍无替换件；"
               "E 明确选择继续等待，第5日补货1件按队列形成预留并发货；F 明确选择改退款，财务按5000退原付款人。")
    SKU = "SCN-CHOICE-SKU"
    ensure_users([("scn_e", "actor_e", "顾客E·等待"), ("scn_f", "actor_f", "顾客F·改退款")])
    make_sku(tag, SKU, "缺货选择演练商品", "标准规格", 5000, 0)
    make_delivered_order(tag, "O-CHOICE-E", "scn_e", SKU, "U-CHOICE-E", "CHOICE-E-0001", 5000, domain.scn_ts(-3, 10))
    make_delivered_order(tag, "O-CHOICE-F", "scn_f", SKU, "U-CHOICE-F", "CHOICE-F-0001", 5000, domain.scn_ts(-3, 11))

    re = domain.apply_rma("scn_e", "O-CHOICE-E", ["U-CHOICE-E"], "EXCHANGE", "E 换货",
                          ts=domain.scn_ts(0, 9), run_id=tag, rma_id="RMA-CHOICE-E")
    rf_ = domain.apply_rma("scn_f", "O-CHOICE-F", ["U-CHOICE-F"], "EXCHANGE", "F 换货",
                           ts=domain.scn_ts(0, 9, 5), run_id=tag, rma_id="RMA-CHOICE-F")
    ce = domain.cs_decide("RMA-CHOICE-E", "APPROVE", "u_chen", "资格通过但当前0库存，登记等待", domain.scn_ts(0, 10))
    cf = domain.cs_decide("RMA-CHOICE-F", "APPROVE", "u_chen", "资格通过但当前0库存，登记等待", domain.scn_ts(0, 10, 5))
    s.log(domain.scn_ts(0, 10), "E/F 批准：无可用库存 → WAITING 预留 + 等待队列，明确不构成现货承诺",
          {"E_status": ce["status"], "F_status": cf["status"], "balance": sku_balance(SKU)})
    s.check("批准时无库存，两单均为 WAIT_REPLACEMENT_STOCK 且预留 WAITING",
            ce["status"] == "WAIT_REPLACEMENT_STOCK" and cf["status"] == "WAIT_REPLACEMENT_STOCK"
            and ce["reservations"][0]["status"] == "WAITING", {"E": ce["status"], "F": cf["status"]})

    for rid, who, track in [("RMA-CHOICE-E", "scn_e", "RT-CHOICE-E"), ("RMA-CHOICE-F", "scn_f", "RT-CHOICE-F")]:
        domain.register_return_handover(rid, track, who, domain.scn_ts(1, 10))
        domain.arrive_return_shipment(_shipment_id(rid, track), "u_wang", domain.scn_ts(2, 10))
        iid = domain.rma_detail(rid)["items"][0]["id"]
        domain.submit_inspection(rid, [{"item_id": iid, "result": "PASS"}], "u_wang", domain.scn_ts(3, 10))
    s.log(domain.scn_ts(3, 10), "E/F 退物均验收合格入隔离桶，但替换库存仍为0 → 继续等待/改退款必须顾客明确选择",
          {"balance": sku_balance(SKU), "E": domain.rma_detail("RMA-CHOICE-E")["status"],
           "F": domain.rma_detail("RMA-CHOICE-F")["status"]})

    domain.customer_decision("RMA-CHOICE-E", "WAIT_RESTOCK", "scn_e", domain.scn_ts(3, 11))
    df = domain.customer_decision("RMA-CHOICE-F", "SWITCH_REFUND", "scn_f", domain.scn_ts(3, 11, 30))
    s.log(domain.scn_ts(3, 11), "E 选择继续等补货；F 明确同意改退款（WAITING 预留/队列取消）",
          {"E_decision": "WAIT_RESTOCK", "F_status": df["status"], "F_refund": df["refunds"][0]["id"] if df["refunds"] else None})
    s.check("F 改退款后状态 REFUND_PENDING 且生成5000退款单",
            df["status"] == "REFUND_PENDING" and df["refunds"] and df["refunds"][0]["amount_fen"] == 5000,
            {"status": df["status"], "refunds": df["refunds"]})
    f_rf = df["refunds"][0]["id"]
    domain.submit_refund(f_rf, "u_qian", "SUCCESS", domain.scn_ts(3, 12))
    f_done = domain.rma_detail("RMA-CHOICE-F")
    s.check("F 退款5000到原付款人 scn_f 且办结", f_done["status"] == "COMPLETED" and _money_for_refund(f_rf) == [{"amount": 5000, "payer": "scn_f"}],
            {"status": f_done["status"], "money": _money_for_refund(f_rf)})

    rs = domain.restock(SKU, 1, actor_id="u_admin", ts=domain.scn_ts(5, 9), note="补货1件（仅够E）", run_id=tag)
    s.log(domain.scn_ts(5, 9), "第5日补货1件 → 队列中仅剩 E（F 已改退款退出）→ E 预留激活并待发", rs["allocations"])
    e = domain.rma_detail("RMA-CHOICE-E")
    s.check("补货后 E 的 WAITING 预留转为 ACTIVE 且状态 REPLACEMENT_READY",
            e["reservations"][0]["status"] == "ACTIVE" and e["status"] == "REPLACEMENT_READY",
            {"rsv": e["reservations"][0]["status"], "status": e["status"]})
    out = domain.ship_replacement("RMA-CHOICE-E", "u_zhao", ts=domain.scn_ts(5, 10), tracking_no="SF-CHOICE-E")
    domain.deliver_shipment(out["id"], "carrier-sim", domain.scn_ts(5, 15))
    e_done = domain.rma_detail("RMA-CHOICE-E")
    bal = sku_balance(SKU)
    s.check("E 第5日实际补发完成", e_done["status"] == "COMPLETED", {"status": e_done["status"]})
    s.check("最终库存：在库0（补货1已出库）/预留0/隔离2（E、F原物均合格退回保管）",
            bal == {"on_hand": 0, "reserved": 0, "quarantine": 2, "available": 0}, bal)
    rb = domain.reconcile()
    s.check("全局对账通过", rb["ok"], [c for c in rb["checks"] if not c["ok"]])
    return s.result({"E": "COMPLETED_VIA_RESTOCK", "F": "REFUNDED_5000", "inventory": bal})


# ================================================================ 协议二纯算对照（不建第二库存引擎）

def protocol_b_whatif() -> dict[str, Any]:
    """按题目给定的「验收入仓后才预留」承诺，对同一五日样例做纯演算对照（不写库）。"""
    steps: list[dict[str, Any]] = []
    sellable = 2

    def st(day: str, action: str, **kw):
        steps.append({"day": day, "action": action, "sellable": sellable, **kw})

    st("第0日", "A、B 申请并经客服批准换货：仅核资格，不形成库存承诺、不预留", reserved=0, promise="未形成")
    st("第1日", "C 买1件 → 即时成交出库", sold="C", sellable_after=1)
    sellable -= 1
    st("第1日", "D 依序买1件 → 即时成交出库（两件可售被 C/D 买走）", sold="D", sellable_after=0)
    sellable -= 1
    st("第2日", "B 未寄且撤销：本协议下 B 从未占用库存，无预留可释放", effect="无库存动作")
    st("第3日", "A 退物逐件验收合格入仓 → 尝试为 A 预留替换件，但可售=0", reserve_result="失败",
       options=["继续等第5日补货", "明确同意改退款"])
    branch_wait = [
        {"day": "第5日", "action": "补货到达，按等待队列优先为 A 预留1件并真实补发", "a_outcome": "A 第5日收到替换件"},
    ]
    branch_refund = [
        {"day": "第3日后", "action": "A 明确选择改退款，按合格原实付退给原付款人", "a_outcome": "A 退款办结（不发货）"},
    ]
    return {
        "protocol": "AFTER_ACCEPTANCE_RESERVE_V2",
        "note": "纯计算对照：商家认可的第二种承诺时点。本应用实际落实的是 APPROVE_RESERVE_V1（批准即预留），"
                "此对照仅用于承诺说明页向顾客解释两种协议的差异，不产生任何库存/钱款写入。",
        "initial_sellable": 2, "steps": steps, "branch_wait": branch_wait, "branch_refund": branch_refund,
        "key_difference": "协议二下 C/D 第1日直接买走2件；A 验收合格时无替换件，必须等待补货或明确改退款，"
                          "客服批准本身不保证现货。",
    }


RUNNERS: dict[str, Callable[[], dict[str, Any]]] = {
    "canonical-five-days": scenario_canonical,
    "short-pack": scenario_short_pack,
    "wrong-extra": scenario_wrong_extra,
    "duplicate-unit": scenario_duplicate_unit,
    "cancel-race": scenario_cancel_race,
    "last-unit-race": scenario_last_unit_race,
    "payment-lost": scenario_payment_lost,
    "miscount-stock": scenario_miscount,
    "post-exchange-adjust": scenario_post_exchange_adjust,
    "stockout-choice": scenario_stockout_choice,
    **collab_scenarios.RUNNERS,
}

META = {
    "canonical-five-days": ("经典五日样例（批准即预留）", "A/B/C/D 五日时间线完整演算"),
    "short-pack": ("拆包少件 · 合格只退50", "两件各50，少1件，非原经办复核"),
    "wrong-extra": ("错物 / 多塞一件独立核查", "规格不符不混库存，额外物不退款"),
    "duplicate-unit": ("跨申请重复退同物", "具体件唯一占用 + 释放后恢复"),
    "cancel-race": ("撤销与收货同刻竞争", "8 轮真实线程并发，唯一生效"),
    "last-unit-race": ("旧库存页抢末件", "并发购买只有一人取得"),
    "payment-lost": ("支付回执丢失", "按原退款号查询，幂等不重退"),
    "miscount-stock": ("退件误计销售库存", "错误调整拦截 + 获批再上架"),
    "post-exchange-adjust": ("换货后又请求退钱", "直接退款被拒，获准调整付款"),
    "stockout-choice": ("缺货：等补货或改退款", "顾客明确选择的两条路径"),
    **collab_scenarios.META,
}


def run(key: str) -> dict[str, Any]:
    if key not in RUNNERS:
        raise KeyError(f"未知剧本: {key}")
    started = db.now_iso()
    try:
        result = RUNNERS[key]()
        ok = bool(result.get("ok"))
        error = None
    except Exception as exc:  # 剧本失败也要落库并把 traceback 带回，便于演练页/验证定位
        ok = False
        error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
        result = {"key": key, "title": META[key][0], "ok": False, "trace": [], "checks": [], "final": {}, "error": error}
    finished = db.now_iso()
    with db.txn() as conn:
        conn.execute(
            "INSERT INTO drill_runs(id,scenario_key,started_at,finished_at,ok,trace,checks,summary)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (db.new_id("DR") if hasattr(db, "new_id") else domain.new_id("DR"), key, started, finished, 1 if ok else 0,
             json.dumps(result.get("trace", []), ensure_ascii=False),
             json.dumps(result.get("checks", []), ensure_ascii=False),
             json.dumps({"final": result.get("final", {}), "error": result.get("error")}, ensure_ascii=False)),
        )
    return result


def run_all() -> list[dict[str, Any]]:
    summaries = []
    for key in SCENARIO_KEYS:
        r = run(key)
        summaries.append({"key": key, "title": META[key][0], "ok": r.get("ok"),
                          "checks_passed": sum(1 for c in r.get("checks", []) if c["ok"]),
                          "checks_total": len(r.get("checks", [])), "error": r.get("error")})
    return summaries


def list_runs(limit: int = 20) -> list[dict[str, Any]]:
    with db.txn() as conn:
        rows = conn.execute("SELECT id,scenario_key,started_at,finished_at,ok,summary FROM drill_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return db.rows_to_dicts(rows)
