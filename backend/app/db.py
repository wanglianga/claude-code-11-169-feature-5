"""SQLite 数据层：连接、事务、Schema 与演示种子数据。

所有金额均以「整数分」存储；所有库存数量按 SKU（商品+规格的精确键）记账。
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DB_PATH = Path(os.environ.get("AFTERSALES_DB", str(PROJECT_ROOT / "data" / "aftersales.db")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

CST = timezone(timedelta(hours=8))


def now_iso() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def iso_days_ago(days: int, hour: int = 10) -> str:
    return (datetime.now(CST) - timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")


def hash_password(pw: str) -> str:
    return hashlib.sha256(("aftersales-demo-salt::" + pw).encode("utf-8")).hexdigest()


SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    note TEXT
);

-- SKU = 商品型号 + 规格 的精确键；同型号不同规格是不同 SKU，库存绝不混用
CREATE TABLE IF NOT EXISTS products (
    sku_key TEXT PRIMARY KEY,
    product_id TEXT NOT NULL,
    model TEXT NOT NULL,
    title TEXT NOT NULL,
    spec_name TEXT NOT NULL,
    list_price_fen INTEGER NOT NULL,
    stock_on_hand INTEGER NOT NULL DEFAULT 0,   -- 可售新件在库（含已预留部分）
    stock_reserved INTEGER NOT NULL DEFAULT 0,   -- 已形成承诺的换货替换预留（未出库）
    stock_quarantine INTEGER NOT NULL DEFAULT 0,  -- 退回合格件隔离保管桶（不可直接售）
    run_id TEXT DEFAULT 'seed'
);

CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    payer_user_id TEXT NOT NULL,                  -- 原付款人快照
    payment_no TEXT,
    status TEXT NOT NULL,                         -- WAIT_STOCK|PAID|DELIVERED|CANCELLED
    total_fen INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    paid_at TEXT,
    delivered_at TEXT,                            -- 未知交付日期时为 NULL（须补证，禁止用下单日替代）
    delivery_proof TEXT,
    run_id TEXT DEFAULT 'seed'
);

CREATE TABLE IF NOT EXISTS order_lines (
    id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL,
    sku_key TEXT NOT NULL,
    product_title TEXT NOT NULL,
    model TEXT NOT NULL,
    spec_name TEXT NOT NULL,
    unit_price_fen INTEGER NOT NULL,             -- 整数分实付单价快照
    qty INTEGER NOT NULL,
    delivered_qty INTEGER NOT NULL DEFAULT 0,    -- 已交付量
    run_id TEXT DEFAULT 'seed'
);

-- 同一具体件（实物单件）；售后占用以 unit 为粒度
CREATE TABLE IF NOT EXISTS order_units (
    id TEXT PRIMARY KEY,
    line_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    sku_key TEXT NOT NULL,
    unit_no TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'DELIVERED',    -- DELIVERED|IN_RMA|RETURNED_QUARANTINE|PENDING_STOCK
    current_rma_id TEXT,
    run_id TEXT DEFAULT 'seed'
);

CREATE TABLE IF NOT EXISTS rmas (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    customer_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    payer_user_id TEXT NOT NULL,
    type TEXT NOT NULL,                          -- RETURN_REFUND | EXCHANGE
    reason TEXT,
    status TEXT NOT NULL,
    cs_actor_id TEXT,
    cs_decided_at TEXT,
    cs_note TEXT,
    delivery_known INTEGER DEFAULT 1,
    proof_text TEXT,
    proof_submitted_at TEXT,
    commitment_protocol TEXT DEFAULT 'APPROVE_RESERVE_V1',
    customer_decision TEXT,                       -- WAIT_RESTOCK | SWITCH_REFUND
    decision_at TEXT,
    converted_to_refund INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    cancelled_at TEXT,
    cancel_actor_id TEXT,
    cancel_reason TEXT,
    closed_at TEXT
);

CREATE TABLE IF NOT EXISTS rma_items (
    id TEXT PRIMARY KEY,
    rma_id TEXT NOT NULL,
    unit_id TEXT NOT NULL,
    line_id TEXT NOT NULL,
    sku_key TEXT NOT NULL,
    unit_no TEXT NOT NULL,
    unit_price_fen INTEGER NOT NULL,
    inspect_status TEXT NOT NULL DEFAULT 'PENDING', -- PENDING|PASSED|WRONG_ITEM|MISSING|DAMAGED
    inspect_note TEXT,
    discrepancy_note TEXT,
    inspect_actor_id TEXT,
    inspected_at TEXT,
    refund_eligible INTEGER NOT NULL DEFAULT 0,
    review_status TEXT NOT NULL DEFAULT 'NONE',   -- NONE|PENDING|CONFIRMED|OVERTURNED
    reviewer_id TEXT,
    reviewed_at TEXT,
    review_note TEXT,
    run_id TEXT
);

CREATE TABLE IF NOT EXISTS rma_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rma_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    actor_id TEXT,
    role TEXT,
    action TEXT NOT NULL,
    detail TEXT,
    run_id TEXT
);

CREATE TABLE IF NOT EXISTS shipments (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    kind TEXT NOT NULL,                          -- RETURN | REPLACEMENT | SALE_DELIVERY
    rma_id TEXT,
    order_id TEXT,
    carrier TEXT NOT NULL DEFAULT '本地演练承运（无真实快递）',
    tracking_no TEXT UNIQUE,
    status TEXT NOT NULL,                        -- CREATED|HANDED_OVER|ARRIVED|DELIVERED|CANCELLED
    item_ids TEXT,                               -- JSON 数组
    qty INTEGER DEFAULT 1,
    created_at TEXT NOT NULL,
    handed_at TEXT,
    arrived_at TEXT,
    delivered_at TEXT,
    actor_id TEXT,
    note TEXT
);

CREATE TABLE IF NOT EXISTS reservations (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    rma_id TEXT NOT NULL,
    rma_item_id TEXT NOT NULL,
    sku_key TEXT NOT NULL,
    qty INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,                        -- ACTIVE|WAITING|RELEASED|CONSUMED
    created_at TEXT NOT NULL,
    activated_at TEXT,
    released_at TEXT,
    consumed_at TEXT
);

CREATE TABLE IF NOT EXISTS stock_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    sku_key TEXT NOT NULL,
    delta_on_hand INTEGER NOT NULL DEFAULT 0,
    delta_reserved INTEGER NOT NULL DEFAULT 0,
    delta_quarantine INTEGER NOT NULL DEFAULT 0,
    balance_on_hand INTEGER NOT NULL,
    balance_reserved INTEGER NOT NULL,
    balance_quarantine INTEGER NOT NULL,
    reason TEXT NOT NULL,
    ref_type TEXT,
    ref_id TEXT,
    actor_id TEXT,
    note TEXT,
    run_id TEXT
);

CREATE TABLE IF NOT EXISTS waitlist (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    sku_key TEXT NOT NULL,
    kind TEXT NOT NULL,                          -- EXCHANGE | SALE
    ref_id TEXT NOT NULL,                        -- reservation.id 或 order.id
    rma_id TEXT,
    qty INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,                        -- WAITING|ALLOCATED|CANCELLED
    created_at TEXT NOT NULL,
    allocated_at TEXT
);

CREATE TABLE IF NOT EXISTS refunds (
    id TEXT PRIMARY KEY,                        -- 退款号（支付结果未知时按此号查询）
    run_id TEXT,
    rma_id TEXT NOT NULL,
    adjustment_id TEXT,
    payer_user_id TEXT NOT NULL,                -- 始终退给原付款人
    amount_fen INTEGER NOT NULL,
    status TEXT NOT NULL,                       -- DRAFT|PAYING|SUCCESS|UNKNOWN|FAILED|CANCELLED
    idempotency_key TEXT UNIQUE NOT NULL,
    gateway_ref TEXT,
    pay_mode TEXT,
    created_at TEXT NOT NULL,
    submitted_at TEXT,
    paid_at TEXT,
    query_count INTEGER NOT NULL DEFAULT 0,
    last_query_at TEXT,
    note TEXT
);

CREATE TABLE IF NOT EXISTS money_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    direction TEXT NOT NULL,                    -- IN | OUT
    amount_fen INTEGER NOT NULL,
    kind TEXT NOT NULL,                         -- PURCHASE|REFUND|ADJUST_REFUND
    ref_type TEXT,
    ref_id TEXT,
    payer_user_id TEXT,
    actor_id TEXT,
    note TEXT,
    idempotency_key TEXT UNIQUE,
    run_id TEXT
);

-- 本地支付演练网关的「网关侧」交易记录：模拟回执丢失但网关已实际处理
CREATE TABLE IF NOT EXISTS sim_gateway_txn (
    ref_no TEXT PRIMARY KEY,
    amount_fen INTEGER NOT NULL,
    state TEXT NOT NULL,                        -- SUCCESS|FAILED|PENDING
    mode TEXT NOT NULL,                         -- SUCCESS|LOST|FAILED
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_cases (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    rma_id TEXT NOT NULL,
    rma_item_id TEXT NOT NULL,
    discrepancy_type TEXT NOT NULL,
    original_actor_id TEXT NOT NULL,            -- 原经办（复核人不得为同一人）
    status TEXT NOT NULL,                       -- PENDING|REVIEWED
    decision TEXT,                             -- CONFIRM|OVERTURN
    reviewer_id TEXT,
    note TEXT,
    created_at TEXT NOT NULL,
    reviewed_at TEXT
);

-- 获准调整：真实付款/出库/库存更正只能经由审批后的调整执行，不覆写历史
CREATE TABLE IF NOT EXISTS adjustments (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    kind TEXT NOT NULL,                         -- RESHELF|INVENTORY_CORRECTION|MONEY_ADJUST|MISCOUNT_BLOCKED_DEMO
    ref_type TEXT,
    ref_id TEXT,
    payload TEXT,                               -- JSON
    status TEXT NOT NULL,                       -- PROPOSED|APPROVED|REJECTED|EXECUTED|BLOCKED
    proposer_id TEXT,
    proposed_at TEXT,
    approver_id TEXT,
    approved_at TEXT,
    execute_actor_id TEXT,
    executed_at TEXT,
    note TEXT,
    result TEXT
);

CREATE TABLE IF NOT EXISTS drill_runs (
    id TEXT PRIMARY KEY,
    scenario_key TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    ok INTEGER NOT NULL DEFAULT 0,
    trace TEXT,
    checks TEXT,
    summary TEXT
);

-- ============================================================ 供应商协同（限域授权）
-- 供应商为本地模拟账号（users.role='supplier'），不对接真实客服/邮件。
-- 一个供应商可服务多家店：users.id 即供应商标识，授权按 (rma, unit, field) 精确限定，跨店严格隔离。

CREATE TABLE IF NOT EXISTS collab_grants (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    rma_id TEXT NOT NULL,
    supplier_user_id TEXT NOT NULL,
    mode TEXT NOT NULL,                          -- RELAY 商家唯一窗口中转 | DIRECT 限域服务会话直答
    rma_item_ids TEXT NOT NULL,                  -- JSON 数组：授权生效的具体 rma_item（具体件级）
    allowed_fields TEXT NOT NULL,                -- JSON 数组：授权可见字段白名单
    status TEXT NOT NULL,                        -- PENDING_CONSENT|ACTIVE|REVOKED|EXPIRED
    customer_consent TEXT NOT NULL DEFAULT 'PENDING', -- PENDING|AGREED|DECLINED
    consented_at TEXT,
    created_by TEXT NOT NULL,                    -- 发起授权的商家客服
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    revoke_actor_id TEXT,
    revoke_reason TEXT,
    handback_user_id TEXT,                       -- 撤权/终止后的商家接收人
    handback_at TEXT,
    handback_note TEXT,
    scope_summary TEXT                           -- 授权范围文字说明（对顾客明示）
);

-- 商家从基础售后单发起的「明确问题」；每题独立工作、可并行
CREATE TABLE IF NOT EXISTS collab_questions (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    grant_id TEXT NOT NULL,
    rma_id TEXT NOT NULL,
    rma_item_id TEXT NOT NULL,                   -- 问题绑定的具体件
    supplier_user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    detail TEXT NOT NULL,
    status TEXT NOT NULL,                        -- OPEN|SUPPLIER_ANSWERED|NEED_MORE_PROOF|CUSTOMER_ANSWERED|MERCHANT_REPLIED|CLOSED
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    forwarded_at TEXT,                           -- 商家转交供应商时间（中转模式计时起点）
    answered_at TEXT,                            -- 供应商答复时间
    merchant_replied_at TEXT,                    -- 商家复核后正式回复顾客时间（中转模式计时终点）
    closed_at TEXT,
    close_actor_id TEXT,
    merchant_decision_id TEXT,                   -- 承诺冲突时关联的商家决定
    linked_question_id TEXT,                     -- 顾客重复提同一问题时的关联（不并资料）
    recheck_required INTEGER NOT NULL DEFAULT 0  -- 照片换成另一件 → 须复核原判断
);

-- 限域会话消息（DIRECT 模式供应商可直接对顾客；RELAY 模式仅商家↔供应商内部备注）
CREATE TABLE IF NOT EXISTS collab_messages (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    question_id TEXT NOT NULL,
    rma_id TEXT NOT NULL,
    sender_id TEXT NOT NULL,
    sender_role TEXT NOT NULL,                   -- customer|cs|supplier
    direction TEXT NOT NULL,                     -- INTERNAL 仅商家与供应商 | TO_CUSTOMER 对顾客 | FROM_CUSTOMER 顾客来件
    content TEXT NOT NULL,
    visible_to_customer INTEGER NOT NULL DEFAULT 0,
    identity_disclosed TEXT,                     -- DIRECT 对客消息标明的供应商身份与权限说明
    created_at TEXT NOT NULL,
    read_by_merchant INTEGER NOT NULL DEFAULT 0
);

-- 附件（本地模拟：只存元数据与文字描述，不接真实对象存储/邮箱）
CREATE TABLE IF NOT EXISTS collab_attachments (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    question_id TEXT NOT NULL,
    rma_id TEXT NOT NULL,
    rma_item_id TEXT,                            -- 附件所指具体件；换件拍照时与原 item 不同 → 触发复核
    uploader_id TEXT NOT NULL,
    uploader_role TEXT NOT NULL,
    filename TEXT NOT NULL,
    content_type TEXT,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    thumb_status TEXT NOT NULL DEFAULT 'GRANT_SCOPED', -- GRANT_SCOPED 仅授权范围内可看缩略图 | HIDDEN 超范围不返回
    created_at TEXT NOT NULL
);

-- 供应商处理建议（仅产品事实/建议处理/请求补证；退款承诺不生效）
CREATE TABLE IF NOT EXISTS collab_supplier_actions (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    question_id TEXT NOT NULL,
    rma_id TEXT NOT NULL,
    supplier_user_id TEXT NOT NULL,
    kind TEXT NOT NULL,                          -- FACT 产品事实 | SUGGEST 建议处理 | REQUEST_PROOF 请求补证
    content TEXT NOT NULL,
    suggested_refund_fen INTEGER,                -- 建议金额（如 100 元=10000 分），不构成退款承诺
    created_at TEXT NOT NULL
);

-- 商家对供应商建议的正式决定（并列来源与理由；供应商无权触发支付）
CREATE TABLE IF NOT EXISTS collab_decisions (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    question_id TEXT NOT NULL,
    rma_id TEXT NOT NULL,
    supplier_action_id TEXT,
    supplier_suggested_fen INTEGER,
    merchant_rule_fen INTEGER,                   -- 商家规则认可金额（如 50 元=5000 分）
    final_decision TEXT NOT NULL,                -- ACCEPT 采纳建议 | PARTIAL 按商家规则 | REJECT 不采纳
    final_refund_fen INTEGER,
    reason TEXT NOT NULL,
    decided_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    explained_to_customer_at TEXT
);

-- 限域访问审计：供应商每次读取/尝试越权都留痕，用于演示试取其他单与范围控制
CREATE TABLE IF NOT EXISTS collab_access_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,                   -- rma|question|attachment|export|refund
    target_id TEXT,
    granted INTEGER NOT NULL,                    -- 1 放行 0 拒绝
    reason TEXT,
    run_id TEXT
);

CREATE INDEX IF NOT EXISTS idx_rma_items_rma ON rma_items(rma_id);
CREATE INDEX IF NOT EXISTS idx_rma_items_unit ON rma_items(unit_id);
CREATE INDEX IF NOT EXISTS idx_events_rma ON rma_events(rma_id);
CREATE INDEX IF NOT EXISTS idx_ledger_sku ON stock_ledger(sku_key);
CREATE INDEX IF NOT EXISTS idx_waitlist_sku ON waitlist(sku_key, status);
CREATE INDEX IF NOT EXISTS idx_reservations_rma ON reservations(rma_id);
CREATE INDEX IF NOT EXISTS idx_refunds_rma ON refunds(rma_id);
CREATE INDEX IF NOT EXISTS idx_grants_rma ON collab_grants(rma_id);
CREATE INDEX IF NOT EXISTS idx_grants_supplier ON collab_grants(supplier_user_id);
CREATE INDEX IF NOT EXISTS idx_questions_grant ON collab_questions(grant_id);
CREATE INDEX IF NOT EXISTS idx_messages_question ON collab_messages(question_id);
CREATE INDEX IF NOT EXISTS idx_attachments_question ON collab_attachments(question_id);
CREATE INDEX IF NOT EXISTS idx_access_actor ON collab_access_logs(actor_id);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=20, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=20000")
    return conn


@contextmanager
def txn(conn: sqlite3.Connection | None = None) -> Iterator[sqlite3.Connection]:
    own = conn is None
    c = conn or connect()
    try:
        c.execute("BEGIN IMMEDIATE")
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        if own:
            c.close()


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = connect()
    try:
        c.executescript(SCHEMA)
        c.commit()
        if c.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"] == 0:
            seed(c)
            c.commit()
    finally:
        c.close()


def reset_database() -> None:
    """删除全部表并重新播种（管理员重置演练环境）。"""
    c = connect()
    try:
        c.execute("PRAGMA journal_mode=DELETE")
        tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        for t in tables:
            if t == "sqlite_sequence":
                continue
            c.execute(f"DROP TABLE IF EXISTS {t}")
        c.commit()
        c.executescript(SCHEMA)
        seed(c)
        c.commit()
    finally:
        c.close()


def seed(c: sqlite3.Connection) -> None:
    """主演示数据集：账号、规格 SKU、已交付订单与具体件。"""
    ts = now_iso()
    pw = hash_password("demo123")
    users = [
        ("u_lin", "lin", pw, "林晓", "customer", "主顾客 / 原付款人"),
        ("u_he", "he", pw, "何雨", "customer", "第二位顾客"),
        ("u_chen", "cs01", pw, "陈静", "cs", "客服：核资格与约定、供应商协同发起/接回"),
        ("u_wang", "wh01", pw, "王仓", "warehouse", "仓管：逐件验收（原经办）"),
        ("u_li", "wh02", pw, "李复核", "warehouse", "仓检争议复核（非原经办）"),
        ("u_qian", "fin01", pw, "钱进", "finance", "财务：退款"),
        ("u_zhao", "dp01", pw, "赵发", "dispatch", "补发岗：真实发货"),
        ("u_sup_acme", "sup01", pw, "声达声学·周工", "supplier", "本地模拟供应商账号：SoundPro X1 耳机厂家技术支持（服务本店与另一家店，授权按单隔离）"),
        ("u_sup_keytech", "sup02", pw, "键界原厂·吴工", "supplier", "本地模拟供应商账号：K87 键盘厂家技术支持"),
        ("u_sup_other", "sup03", pw, "外厂·郑工", "supplier", "本地模拟供应商账号：无本店任何授权，用于演示越权访问被拒"),
        ("u_admin", "admin", pw, "管理员", "admin", "演练管理 / 重置"),
    ]
    c.executemany("INSERT INTO users(id,username,password_hash,name,role,note) VALUES(?,?,?,?,?,?)", users)

    skus = [
        ("P-EP-X1-BLK", "P-EP-X1", "SoundPro X1", "SoundPro X1 真无线耳机", "曜石黑 · 标准版", 39900, 6),
        ("P-EP-X1-WHT", "P-EP-X1", "SoundPro X1", "SoundPro X1 真无线耳机", "珍珠白 · 标准版", 39900, 4),
        ("P-KB-K87-BLU", "P-KB-K87", "K87", "键界 K87 机械键盘", "87键 · 青轴 · 蓝光", 25900, 8),
        ("P-KB-K87-RED", "P-KB-K87", "K87", "键界 K87 机械键盘", "87键 · 红轴 · 白光", 25900, 5),
        ("P-MC-M2-BLK", "P-MC-M2", "M2", "微动 M2 无线鼠标", "石墨黑 · 2.4G", 12900, 10),
    ]
    for sku, pid, model, title, spec, price, stock in skus:
        c.execute(
            "INSERT INTO products(sku_key,product_id,model,title,spec_name,list_price_fen,stock_on_hand,stock_reserved,stock_quarantine,run_id)"
            " VALUES(?,?,?,?,?,?,?,0,0,'seed')",
            (sku, pid, model, title, spec, price, stock),
        )
        c.execute(
            "INSERT INTO stock_ledger(ts,sku_key,delta_on_hand,delta_reserved,delta_quarantine,"
            "balance_on_hand,balance_reserved,balance_quarantine,reason,ref_type,ref_id,actor_id,note,run_id)"
            " VALUES(?,?,?,0,0,?,?,0,'OPENING_BALANCE','seed',?,'system','期初可售库存','seed')",
            (ts, sku, stock, stock, stock, "seed:" + sku),
        )

    def order(oid, uid, payment_no, created, paid, delivered, proof, lines):
        total = sum(price * qty for _, _, price, qty, _ in lines)
        c.execute(
            "INSERT INTO orders(id,customer_id,payer_user_id,payment_no,status,total_fen,created_at,paid_at,delivered_at,delivery_proof,run_id)"
            " VALUES(?,?,?,?, 'DELIVERED',?,?,?,?,?,'seed')",
            (oid, uid, uid, payment_no, total, created, paid, delivered, proof),
        )
        c.execute(
            "INSERT INTO money_ledger(ts,direction,amount_fen,kind,ref_type,ref_id,payer_user_id,actor_id,note,idempotency_key,run_id)"
            " VALUES(?, 'IN', ?, 'PURCHASE','order',?,?,'system','订单实付（本地演练支付）',?,'seed')",
            (paid or created, total, oid, uid, "money:seed:" + oid),
        )
        for line_id, sku, price, qty, unit_prefix in lines:
            p = c.execute("SELECT title,model,spec_name FROM products WHERE sku_key=?", (sku,)).fetchone()
            c.execute(
                "INSERT INTO order_lines(id,order_id,sku_key,product_title,model,spec_name,unit_price_fen,qty,delivered_qty,run_id)"
                " VALUES(?,?,?,?,?,?,?,?,?,'seed')",
                (line_id, oid, sku, p["title"], p["model"], p["spec_name"], price, qty, qty),
            )
            for i in range(1, qty + 1):
                uid_unit = f"U-{line_id}-{i}"
                c.execute(
                    "INSERT INTO order_units(id,line_id,order_id,sku_key,unit_no,status,current_rma_id,run_id)"
                    " VALUES(?,?,?,?,?, 'DELIVERED',NULL,'seed')",
                    (uid_unit, line_id, oid, sku, f"{unit_prefix}-{i:04d}"),
                )

    order(
        "O-SEED-001", "u_lin", "PAY-SEED-001", iso_days_ago(14, 9), iso_days_ago(14, 9), iso_days_ago(12, 15), None,
        [("L-SEED-001", "P-EP-X1-BLK", 39900, 2, "EPX1BK")],
    )
    order(
        "O-SEED-002", "u_lin", "PAY-SEED-002", iso_days_ago(27, 9), iso_days_ago(27, 9), iso_days_ago(25, 11), None,
        [("L-SEED-002", "P-KB-K87-BLU", 25900, 1, "K87BLU")],
    )
    order(
        "O-SEED-003", "u_lin", "PAY-SEED-003", iso_days_ago(47, 9), iso_days_ago(47, 9), iso_days_ago(45, 10), None,
        [("L-SEED-003", "P-KB-K87-RED", 25900, 2, "K87RED")],
    )
    # 未知交付日期：delivered_at 为空，且尚无补证 —— 申请时必须补证
    order(
        "O-SEED-004", "u_lin", "PAY-SEED-004", iso_days_ago(20, 9), iso_days_ago(20, 9), None, None,
        [("L-SEED-004", "P-EP-X1-WHT", 39900, 1, "EPX1WHT")],
    )
    order(
        "O-SEED-005", "u_he", "PAY-SEED-005", iso_days_ago(8, 9), iso_days_ago(8, 9), iso_days_ago(5, 16), None,
        [("L-SEED-005", "P-MC-M2-BLK", 12900, 1, "M2BLK")],
    )


def row_to_dict(r: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(r) if r is not None else None


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]
