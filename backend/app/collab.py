"""供应商协同领域服务（本地模拟，不接真实客服/邮件/对象存储）。

协作组织（两种均实现，按授权单选择，顾客在授权时已知情同意）：
- RELAY  商家唯一窗口：商家发起问题并转交 → 供应商只在限域内答复 → 商家复核后正式回复顾客；
- DIRECT 限域服务会话：供应商在授权范围内可直接向顾客补问/说明获准的产品事实，
  每条对客消息强制标明供应商身份与权限，商家可看待决事项并接回。

硬规则：
1. 授权按「具体售后单 + 具体件 + 字段」生效；顾客地址、其他购买记录、私密付款证据绝不因同型号自动共享。
2. 供应商只核产品事实、给处理建议、请求补证；退换批准、退款收款人与商家责任始终归原商家，
   供应商的技术答复/金额建议不构成退款承诺，也没有任何触发支付的路径。
3. 撤权/合同终止后供应商不能再看新材料与新答（视图冻结在撤权时点），历史回复保留其当时身份；
   未决问题必须交回有接收人的商家。
4. 一个供应商服务多家店时按授权严格隔离；重复问题可关联但不合并他人资料；
   照片换成另一件时强制复核原判断，旧回复不会自动贴到新物。
"""
from __future__ import annotations

import functools
import json
import threading
from typing import Any

from . import db, domain

# 供应商可被授权的字段白名单（授权单须逐项列明）
FIELD_CATALOG: dict[str, str] = {
    "symptom": "顾客描述的故障现象与补问内容",
    "item_spec": "本件型号/规格/具体件号",
    "inspect": "商家仓检逐件验收结论",
    "proof_text": "顾客提交的交付/签收补证文字",
    "attachments": "本件现象照片/视频附件（缩略图与下载均按授权范围）",
    "order_line": "订单行商品名与规格（不含付款信息）",
    "shipping_address": "顾客收货地址（默认不授权，须单独勾选并经顾客同意）",
}
DEFAULT_FIELDS = ["symptom", "item_spec", "inspect", "attachments"]
# 私密付款证据与其他购买记录：任何情况下都不得进入供应商授权字段
HARD_BLOCKED_FIELDS = {"payment_no", "payer_user_id", "refunds", "money_ledger", "other_orders"}
IDENTITY_DIRECT = "【供应商 {supplier}｜限域服务会话：仅就本售后单本授权件的产品事实作答，无退换批准/退款承诺/支付权限，正式决定由商家作出】"
SLA_RELAY_HOURS = 3.0   # 中转模式：转交 1h + 供应商 1h + 商家复核 1h
SLA_DIRECT_HOURS = 1.0  # 直答模式：供应商 1h 内给出标明身份的产品回复


class CollabError(domain.BusinessError):
    pass


def _gid(prefix: str) -> str:
    return domain.new_id(prefix)


def _event(conn, rma_id: str, action: str, ts: str, actor_id: str, role: str, detail: Any,
           run_id: str | None = None) -> None:
    domain._event(conn, rma_id, action, ts, actor_id, role, detail, run_id)


def log_access(actor_id: str, action: str, target_type: str, target_id: str | None,
               granted: bool, reason: str, run_id: str | None = None, ts: str | None = None) -> None:
    _audit_write([(ts or db.now_iso(), actor_id, action, target_type, target_id,
                   1 if granted else 0, reason, run_id)])


# 审计必须在业务事务回滚后仍存活：先缓冲到线程局部，服务函数退出（提交/回滚均已释放写锁）后独立连接落库
_audit_local = threading.local()


def _audit_buffer() -> list[tuple] | None:
    return getattr(_audit_local, "items", None)


def _audit_write(rows: list[tuple]) -> None:
    if not rows:
        return
    conn = db.connect()
    try:
        conn.executemany(
            "INSERT INTO collab_access_logs(ts,actor_id,action,target_type,target_id,granted,reason,run_id)"
            " VALUES(?,?,?,?,?,?,?,?)", rows)
        conn.commit()
    finally:
        conn.close()


def _audited(fn):
    """让限域访问审计独立于业务事务：拒绝导致的回滚不会抹掉留痕。"""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        _audit_local.items = []
        try:
            result = fn(*args, **kwargs)
        except Exception:
            _audit_write(list(_audit_local.items))
            raise
        else:
            _audit_write(list(_audit_local.items))
            return result
        finally:
            _audit_local.items = None
    return wrapper


def _log_access_conn(conn, actor_id: str, action: str, target_type: str, target_id: str | None,
                     granted: bool, reason: str, run_id: str | None = None, ts: str | None = None) -> None:
    rec = (ts or db.now_iso(), actor_id, action, target_type, target_id, 1 if granted else 0, reason, run_id)
    buf = _audit_buffer()
    if buf is None:
        _audit_write([rec])  # 无装饰器上下文时直接独立落库
    else:
        buf.append(rec)


# ================================================================ 授权单

def create_grant(*, rma_id: str, supplier_user_id: str, mode: str, rma_item_ids: list[str],
                 allowed_fields: list[str], created_by: str, scope_summary: str,
                 handback_user_id: str, ts: str | None = None, run_id: str | None = None,
                 grant_id: str | None = None) -> dict[str, Any]:
    if mode not in ("RELAY", "DIRECT"):
        raise CollabError(400, "BAD_MODE", "协作模式必须是 RELAY（商家窗口中转）或 DIRECT（限域直答会话）")
    if not rma_item_ids:
        raise CollabError(400, "NO_ITEMS", "授权必须指定至少一个具体件")
    bad_fields = [f for f in allowed_fields if f in HARD_BLOCKED_FIELDS]
    if bad_fields:
        raise CollabError(400, "FIELD_FORBIDDEN", f"付款证据/其他购买记录禁止对供应商共享: {bad_fields}")
    unknown = [f for f in allowed_fields if f not in FIELD_CATALOG]
    if unknown:
        raise CollabError(400, "FIELD_UNKNOWN", f"未知授权字段: {unknown}")
    ts = ts or db.now_iso()
    with db.txn() as conn:
        rma = domain._get_rma(conn, rma_id)
        sup = conn.execute("SELECT * FROM users WHERE id=? AND role='supplier'", (supplier_user_id,)).fetchone()
        if sup is None:
            raise CollabError(404, "SUPPLIER_NOT_FOUND", f"供应商账号不存在或不是供应商角色: {supplier_user_id}")
        receiver = conn.execute("SELECT id FROM users WHERE id=? AND role IN ('cs','admin')", (handback_user_id,)).fetchone()
        if receiver is None:
            raise CollabError(400, "HANDBACK_USER_REQUIRED", "撤权接回人必须是商家客服/管理员账号")
        valid_items = {r["id"] for r in conn.execute("SELECT id FROM rma_items WHERE rma_id=?", (rma_id,)).fetchall()}
        if not set(rma_item_ids) <= valid_items:
            raise CollabError(400, "GRANT_SCOPE_VIOLATION", "授权件必须属于该售后单的具体件")
        # 同一供应商对同一售后单的同一种协作模式只能有一份未结束授权（RELAY/DIRECT 各一）
        dup = conn.execute(
            "SELECT id FROM collab_grants WHERE rma_id=? AND supplier_user_id=? AND mode=? "
            "AND status IN ('PENDING_CONSENT','ACTIVE')",
            (rma_id, supplier_user_id, mode)).fetchone()
        if dup:
            raise CollabError(409, "GRANT_DUPLICATE", f"该供应商在此售后单的 {mode} 模式已有未结束授权 {dup['id']}，请先撤权或改派")
        gid = grant_id or _gid("GRANT")
        conn.execute(
            "INSERT INTO collab_grants(id,run_id,rma_id,supplier_user_id,mode,rma_item_ids,allowed_fields,status,"
            "customer_consent,created_by,created_at,handback_user_id,scope_summary)"
            " VALUES(?,?,?,?,?,?,?, 'PENDING_CONSENT','PENDING',?,?,?,?)",
            (gid, run_id, rma_id, supplier_user_id, mode, json.dumps(rma_item_ids, ensure_ascii=False),
             json.dumps(allowed_fields, ensure_ascii=False), created_by, ts, handback_user_id, scope_summary),
        )
        _event(conn, rma_id, "COLLAB_GRANT_REQUESTED", ts, created_by, "cs",
               {"grant_id": gid, "supplier": supplier_user_id, "mode": mode, "items": rma_item_ids,
                "fields": allowed_fields, "scope": scope_summary, "note": "等待顾客同意披露范围；不同意则供应商看不到任何资料"},
               run_id)
    return grant_detail(gid)


def consent_grant(grant_id: str, customer_id: str, agree: bool, ts: str | None = None) -> dict[str, Any]:
    ts = ts or db.now_iso()
    with db.txn() as conn:
        g = _get_grant(conn, grant_id)
        rma = domain._get_rma(conn, g["rma_id"])
        if rma["customer_id"] != customer_id:
            raise CollabError(403, "NOT_RMA_OWNER", "只有该售后单顾客本人能决定授权同意")
        if g["status"] != "PENDING_CONSENT":
            raise CollabError(409, "GRANT_BAD_STATE", f"授权单状态 {g['status']}，无需再次同意")
        if agree:
            conn.execute(
                "UPDATE collab_grants SET status='ACTIVE', customer_consent='AGREED', consented_at=? WHERE id=?",
                (ts, grant_id))
            _event(conn, g["rma_id"], "COLLAB_CONSENT_AGREED", ts, customer_id, "customer",
                   {"grant_id": grant_id, "supplier": g["supplier_user_id"], "mode": g["mode"],
                    "fields": json.loads(g["allowed_fields"]), "items": json.loads(g["rma_item_ids"]),
                    "note": "顾客按列明范围同意；地址/付款证据/其他购买记录不在范围内"}, g["run_id"])
        else:
            conn.execute("UPDATE collab_grants SET status='EXPIRED', customer_consent='DECLINED' WHERE id=?", (grant_id,))
            _event(conn, g["rma_id"], "COLLAB_CONSENT_DECLINED", ts, customer_id, "customer",
                   {"grant_id": grant_id, "note": "顾客拒绝披露，供应商无法看到任何资料，问题留商家处理"}, g["run_id"])
    return grant_detail(grant_id)


def revoke_grant(grant_id: str, actor_id: str, reason: str, handback_user_id: str | None = None,
                 ts: str | None = None) -> dict[str, Any]:
    """撤权或合同终止：冻结供应商视图，未决问题交回商家接收人；历史回复保留当时身份。"""
    ts = ts or db.now_iso()
    with db.txn() as conn:
        g = _get_grant(conn, grant_id)
        if g["status"] in ("REVOKED", "EXPIRED"):
            raise CollabError(409, "GRANT_BAD_STATE", f"授权单已结束: {g['status']}")
        receiver = handback_user_id or g["handback_user_id"]
        u = conn.execute("SELECT id FROM users WHERE id=? AND role IN ('cs','admin')", (receiver,)).fetchone()
        if u is None:
            raise CollabError(400, "HANDBACK_USER_REQUIRED", "撤权必须指定商家接收人，未决问题不得悬空")
        open_n = conn.execute(
            "SELECT COUNT(*) n FROM collab_questions WHERE grant_id=? AND status NOT IN ('CLOSED','MERCHANT_REPLIED')",
            (grant_id,)).fetchone()["n"]
        conn.execute(
            "UPDATE collab_grants SET status='REVOKED', revoked_at=?, revoke_actor_id=?, revoke_reason=?,"
            "handback_user_id=?, handback_at=?, handback_note=? WHERE id=?",
            (ts, actor_id, reason, receiver, ts, f"未决问题 {open_n} 个交回 {receiver}", grant_id))
        _event(conn, g["rma_id"], "COLLAB_GRANT_REVOKED", ts, actor_id,
               "customer" if actor_id == domain._get_rma(conn, g["rma_id"])["customer_id"] else "cs",
               {"grant_id": grant_id, "reason": reason, "handback_user_id": receiver, "open_questions": open_n,
                "note": "供应商即刻起不能看新材料/新答；历史回复保留其当时身份；承诺不因此清空"}, g["run_id"])
        for q in conn.execute("SELECT id FROM collab_questions WHERE grant_id=? AND status NOT IN ('CLOSED','MERCHANT_REPLIED')",
                              (grant_id,)).fetchall():
            _event(conn, g["rma_id"], "COLLAB_QUESTION_HANDBACK", ts, actor_id, "cs",
                   {"question_id": q["id"], "receiver": receiver, "note": "撤权接回：商家接收人继续处理，不许用选择省掉商家处理"},
                   g["run_id"])
    return grant_detail(grant_id)


def _get_grant(conn, grant_id: str) -> dict[str, Any]:
    r = conn.execute("SELECT * FROM collab_grants WHERE id=?", (grant_id,)).fetchone()
    if r is None:
        raise CollabError(404, "GRANT_NOT_FOUND", f"授权单不存在: {grant_id}")
    return dict(r)


def grant_detail(grant_id: str) -> dict[str, Any]:
    with db.txn() as conn:
        return _grant_detail_conn(conn, grant_id)


def _grant_detail_conn(conn, grant_id: str) -> dict[str, Any]:
    g = _get_grant(conn, grant_id)
    g["rma_item_ids"] = json.loads(g["rma_item_ids"])
    g["allowed_fields"] = json.loads(g["allowed_fields"])
    g["questions"] = db.rows_to_dicts(
        conn.execute("SELECT * FROM collab_questions WHERE grant_id=? ORDER BY created_at", (grant_id,)).fetchall())
    sup = conn.execute("SELECT id,username,name,role,note FROM users WHERE id=?", (g["supplier_user_id"],)).fetchone()
    g["supplier"] = dict(sup)
    return g


def list_grants(actor: domain.Actor | Any) -> list[dict[str, Any]]:
    with db.txn() as conn:
        if getattr(actor, "role", None) == "supplier":
            rows = conn.execute("SELECT * FROM collab_grants WHERE supplier_user_id=? ORDER BY created_at DESC",
                                (actor.id,)).fetchall()
        elif getattr(actor, "role", None) == "customer":
            rows = conn.execute("SELECT * FROM collab_grants g JOIN rmas r ON r.id=g.rma_id "
                                "WHERE r.customer_id=? ORDER BY g.created_at DESC", (actor.id,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM collab_grants ORDER BY created_at DESC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["rma_item_ids"] = json.loads(d["rma_item_ids"])
            d["allowed_fields"] = json.loads(d["allowed_fields"])
            out.append(d)
        return out


# ================================================================ 问题与消息

def create_question(*, grant_id: str, rma_item_id: str, title: str, detail: str, created_by: str,
                    ts: str | None = None, question_id: str | None = None) -> dict[str, Any]:
    if not title.strip() or not detail.strip():
        raise CollabError(400, "EMPTY_QUESTION", "问题标题与内容不能为空（商家须发起明确问题）")
    ts = ts or db.now_iso()
    with db.txn() as conn:
        g = _get_grant(conn, grant_id)
        if g["status"] != "ACTIVE":
            raise CollabError(409, "GRANT_NOT_ACTIVE", f"授权单状态 {g['status']}，顾客同意后才能转交问题")
        if rma_item_id not in json.loads(g["rma_item_ids"]):
            raise CollabError(403, "GRANT_SCOPE_VIOLATION", "该具体件不在授权范围内，不能就其发起供应商问题")
        qid = question_id or _gid("CQ")
        # 建题=商家内部立项（中转模式第 1 小时开始）；RELAY 须再显式 forward 才计时转交，DIRECT 立项即入限域会话
        conn.execute(
            "INSERT INTO collab_questions(id,run_id,grant_id,rma_id,rma_item_id,supplier_user_id,title,detail,"
            "status,created_at,created_by) VALUES(?,?,?,?,?,?,?,?,'OPEN',?,?)",
            (qid, g["run_id"], grant_id, g["rma_id"], rma_item_id, g["supplier_user_id"], title, detail,
             ts, created_by),
        )
        if g["mode"] == "DIRECT":
            conn.execute(
                "INSERT INTO collab_messages(id,run_id,question_id,rma_id,sender_id,sender_role,direction,content,"
                "visible_to_customer,created_at) VALUES(?,?,?,?,?, 'cs', 'INTERNAL',?,0,?)",
                (_gid("CMSG"), g["run_id"], qid, g["rma_id"], created_by,
                         f"限域会话已开启，供应商可直接对客（须标明身份）：{title} —— {detail}", ts),
            )
        _event(conn, g["rma_id"], "COLLAB_QUESTION_OPENED", ts, created_by, "cs",
               {"question_id": qid, "grant_id": grant_id, "mode": g["mode"], "item": rma_item_id,
                "title": title, "note": "商家从基础售后单发起明确问题（中转计时起点：商家内部立项）"}, g["run_id"])
    return question_detail(qid)


def forward_question(*, question_id: str, actor_id: str, ts: str | None = None) -> dict[str, Any]:
    """RELAY 模式商家把问题正式转交供应商（商家第 1 小时结束）；DIRECT 无需转交。"""
    ts = ts or db.now_iso()
    with db.txn() as conn:
        q = _get_question(conn, question_id)
        g = _get_grant(conn, q["grant_id"])
        if g["mode"] != "RELAY":
            raise CollabError(400, "BAD_MODE", "限域直答(DIRECT)模式无需商家转交，供应商可直接在会话内处理")
        if g["status"] != "ACTIVE":
            raise CollabError(409, "GRANT_NOT_ACTIVE", f"授权状态 {g['status']}，不能转交")
        if q["forwarded_at"] is not None:
            raise CollabError(409, "ALREADY_FORWARDED", "该问题已转交供应商，请勿重复转交")
        conn.execute("UPDATE collab_questions SET forwarded_at=? WHERE id=?", (ts, question_id))
        conn.execute(
            "INSERT INTO collab_messages(id,run_id,question_id,rma_id,sender_id,sender_role,direction,content,"
            "visible_to_customer,created_at) VALUES(?,?,?,?,?, 'cs', 'INTERNAL',?,0,?)",
            (_gid("CMSG"), g["run_id"], question_id, q["rma_id"], actor_id,
             f"商家正式转交供应商（第 1 次转述）：{q['title']} —— {q['detail']}", ts),
        )
        _event(conn, q["rma_id"], "COLLAB_QUESTION_FORWARDED", ts, actor_id, "cs",
               {"question_id": question_id, "relay_index": 1,
                "note": "商家转交完成（第1小时）；供应商作答第2小时；商家复核正式回复第3小时"}, g["run_id"])
    return question_detail(question_id)


def _get_question(conn, qid: str) -> dict[str, Any]:
    r = conn.execute("SELECT * FROM collab_questions WHERE id=?", (qid,)).fetchone()
    if r is None:
        raise CollabError(404, "QUESTION_NOT_FOUND", f"协同问题不存在: {qid}")
    return dict(r)


def _assert_supplier_write(conn, q: dict, supplier_id: str, ts: str) -> dict[str, Any]:
    g = _get_grant(conn, q["grant_id"])
    if g["supplier_user_id"] != supplier_id:
        _log_access_conn(conn, supplier_id, "supplier_write_other_grant", "question", q["id"], False,
                         "供应商账号与授权单不符", g["run_id"], ts)
        raise CollabError(403, "NOT_GRANT_SUPPLIER", "该问题未授权给当前供应商账号（多店/多供应商严格隔离）")
    if g["status"] != "ACTIVE":
        _log_access_conn(conn, supplier_id, "supplier_write_revoked", "question", q["id"], False,
                         f"授权已 {g['status']}，供应商冻结写入", g["run_id"], ts)
        raise CollabError(403, "GRANT_NOT_ACTIVE", "授权已撤权/终止：供应商不能再提交新答复或查看新材料，未决问题已交回商家")
    if q["rma_item_id"] not in json.loads(g["rma_item_ids"]):
        raise CollabError(403, "GRANT_SCOPE_VIOLATION", "问题具体件不在授权范围")
    if g["mode"] == "RELAY" and q["forwarded_at"] is None:
        raise CollabError(409, "NOT_FORWARDED", "商家尚未正式转交该问题，供应商暂不可见/不可答（商家保持唯一对客窗口）")
    return g


@_audited
def supplier_answer(*, question_id: str, supplier_id: str, kind: str, content: str,
                    suggested_refund_fen: int | None = None, to_customer: bool | None = None,
                    recheck_ack: bool = False, ts: str | None = None) -> dict[str, Any]:
    """供应商答复：kind=FACT 产品事实 / SUGGEST 建议处理。金额建议只是建议，不构成退款承诺。

    照片换成另一件（recheck_required=1）时，必须 recheck_ack=True 按新物重新核验，
    旧回复不会自动贴到新物；复核后解除挂起标志。
    """
    if kind not in ("FACT", "SUGGEST"):
        raise CollabError(400, "BAD_KIND", "供应商答复类型必须是 FACT（产品事实）或 SUGGEST（处理建议）")
    if not content.strip():
        raise CollabError(400, "EMPTY_CONTENT", "答复内容不能为空")
    if suggested_refund_fen is not None and suggested_refund_fen < 0:
        raise CollabError(400, "BAD_AMOUNT", "建议金额不能为负")
    ts = ts or db.now_iso()
    with db.txn() as conn:
        q = _get_question(conn, question_id)
        g = _assert_supplier_write(conn, q, supplier_id, ts)
        if q["recheck_required"] and not recheck_ack:
            raise CollabError(409, "RECHECK_REQUIRED",
                              "顾客照片已换成另一件：原判断已挂起，必须基于新物重新核验并勾选「按新物复核作答」，"
                              "不得把旧回复自动贴到新物")
        if q["status"] in ("CLOSED", "MERCHANT_REPLIED"):
            raise CollabError(409, "QUESTION_BAD_STATE", f"问题状态 {q['status']}，供应商不能再答复（如有新情况请商家重开）")
        aid = _gid("CSA")
        conn.execute(
            "INSERT INTO collab_supplier_actions(id,run_id,question_id,rma_id,supplier_user_id,kind,content,"
            "suggested_refund_fen,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (aid, g["run_id"], question_id, q["rma_id"], supplier_id, kind, content, suggested_refund_fen, ts),
        )
        direct = g["mode"] == "DIRECT" if to_customer is None else to_customer
        if direct and g["mode"] == "DIRECT":
            identity = IDENTITY_DIRECT.format(supplier=_supplier_name(conn, supplier_id))
            conn.execute(
                "INSERT INTO collab_messages(id,run_id,question_id,rma_id,sender_id,sender_role,direction,content,"
                "visible_to_customer,identity_disclosed,created_at) VALUES(?,?,?,?,?, 'supplier','TO_CUSTOMER',?,1,?,?)",
                (_gid("CMSG"), g["run_id"], question_id, q["rma_id"], supplier_id,
                 f"{identity}\n{content}", identity, ts),
            )
        else:
            conn.execute(
                "INSERT INTO collab_messages(id,run_id,question_id,rma_id,sender_id,sender_role,direction,content,"
                "visible_to_customer,created_at) VALUES(?,?,?,?,?, 'supplier','INTERNAL',?,0,?)",
                (_gid("CMSG"), g["run_id"], question_id, q["rma_id"], supplier_id,
                 f"供应商限域答复（待商家复核，未对顾客生效）：{content}", ts),
            )
        conn.execute(
            "UPDATE collab_questions SET status='SUPPLIER_ANSWERED', answered_at=?,"
            "recheck_required=CASE WHEN ? THEN 0 ELSE recheck_required END WHERE id=?",
            (ts, 1 if recheck_ack else 0, question_id))
        _log_access_conn(conn, supplier_id, "supplier_answer", "question", question_id, True,
                         f"{kind} 答复已记录；DIRECT 对客消息已标明身份" if direct else "答复进入商家复核队列",
                         g["run_id"], ts)
        _event(conn, q["rma_id"], "COLLAB_SUPPLIER_ANSWER", ts, supplier_id, "supplier",
               {"question_id": question_id, "kind": kind, "suggested_refund_fen": suggested_refund_fen,
                "to_customer": bool(direct and g["mode"] == "DIRECT"), "recheck_ack": bool(recheck_ack),
                "note": "供应商仅核产品事实/给建议；不触发退款、不改收款人、不批准退换；换件复核已按新物重新判断" if recheck_ack
                        else "供应商仅核产品事实/给建议；不触发退款、不改收款人、不批准退换"}, g["run_id"])
    return question_detail(question_id)


@_audited
def supplier_request_proof(*, question_id: str, supplier_id: str, content: str, ts: str | None = None) -> dict[str, Any]:
    if not content.strip():
        raise CollabError(400, "EMPTY_CONTENT", "补证请求内容不能为空")
    ts = ts or db.now_iso()
    with db.txn() as conn:
        q = _get_question(conn, question_id)
        g = _assert_supplier_write(conn, q, supplier_id, ts)
        # 真实办理进度一致性：已退款办结的单，供应商不能再要求顾客寄物
        rma = domain._get_rma(conn, q["rma_id"])
        paid_refund = conn.execute(
            "SELECT 1 FROM refunds WHERE rma_id=? AND status='SUCCESS' LIMIT 1", (q["rma_id"],)).fetchone()
        if paid_refund or rma["status"] == "COMPLETED":
            _log_access_conn(conn, supplier_id, "supplier_request_shipping_after_refund", "question", question_id,
                             False, f"售后单 {rma['status']} 且已有成功退款，要求寄物与真实进度冲突", g["run_id"], ts)
            raise CollabError(409, "RMA_ALREADY_REFUNDED",
                              "该售后单已退款/办结：供应商不得再要求顾客寄回实物；责任与真实办理进度必须一致，"
                              "如有产品事实需要请由商家在内部核查，不得向顾客新增寄物义务")
        aid = _gid("CSA")
        conn.execute(
            "INSERT INTO collab_supplier_actions(id,run_id,question_id,rma_id,supplier_user_id,kind,content,created_at)"
            " VALUES(?,?,?,?,?, 'REQUEST_PROOF',?,?)",
            (aid, g["run_id"], question_id, q["rma_id"], supplier_id, content, ts),
        )
        if g["mode"] == "DIRECT":
            identity = IDENTITY_DIRECT.format(supplier=_supplier_name(conn, supplier_id))
            conn.execute(
                "INSERT INTO collab_messages(id,run_id,question_id,rma_id,sender_id,sender_role,direction,content,"
                "visible_to_customer,identity_disclosed,created_at) VALUES(?,?,?,?,?, 'supplier','TO_CUSTOMER',?,1,?,?)",
                (_gid("CMSG"), g["run_id"], question_id, q["rma_id"], supplier_id,
                 f"{identity}\n补证请求：{content}", identity, ts),
            )
        else:
            conn.execute(
                "INSERT INTO collab_messages(id,run_id,question_id,rma_id,sender_id,sender_role,direction,content,"
                "visible_to_customer,created_at) VALUES(?,?,?,?,?, 'supplier','INTERNAL',?,0,?)",
                (_gid("CMSG"), g["run_id"], question_id, q["rma_id"], supplier_id,
                     f"供应商请求顾客补证（待商家转达）：{content}", ts),
        )
        conn.execute("UPDATE collab_questions SET status='NEED_MORE_PROOF' WHERE id=?", (question_id,))
        _event(conn, q["rma_id"], "COLLAB_SUPPLIER_REQUEST_PROOF", ts, supplier_id, "supplier",
               {"question_id": question_id, "direct": g["mode"] == "DIRECT", "content": content}, g["run_id"])
    return question_detail(question_id)


def customer_submit_material(*, question_id: str, customer_id: str, content: str,
                             attachments: list[dict[str, Any]] | None = None,
                             ts: str | None = None) -> dict[str, Any]:
    """顾客按授权范围给出本件现象与附件；附件所指件与问题件不同 → 强制复核原判断。"""
    ts = ts or db.now_iso()
    with db.txn() as conn:
        q = _get_question(conn, question_id)
        g = _get_grant(conn, q["grant_id"])
        rma = domain._get_rma(conn, q["rma_id"])
        if rma["customer_id"] != customer_id:
            raise CollabError(403, "NOT_RMA_OWNER", "只有该售后单顾客能提交现象与附件")
        if g["status"] not in ("ACTIVE",):
            raise CollabError(409, "GRANT_NOT_ACTIVE", "授权未生效或已撤权，不能向该供应商提交材料")
        if content.strip():
            conn.execute(
                "INSERT INTO collab_messages(id,run_id,question_id,rma_id,sender_id,sender_role,direction,content,"
                "visible_to_customer,created_at) VALUES(?,?,?,?,?, 'customer','FROM_CUSTOMER',?,1,?)",
                (_gid("CMSG"), g["run_id"], question_id, q["rma_id"], customer_id, content, ts),
            )
        recheck = False
        for a in attachments or []:
            if "attachments" not in json.loads(g["allowed_fields"]):
                raise CollabError(403, "FIELD_FORBIDDEN", "本授权未包含附件字段，不能上传附件")
            target_item = a.get("rma_item_id") or q["rma_item_id"]
            valid = {r["id"] for r in conn.execute("SELECT id FROM rma_items WHERE rma_id=?", (q["rma_id"],)).fetchall()}
            if target_item not in valid:
                raise CollabError(403, "ATTACHMENT_OUT_OF_SCOPE", "附件所指具体件不属于该售后单")
            if target_item != q["rma_item_id"]:
                recheck = True  # 照片换成了另一件
            conn.execute(
                "INSERT INTO collab_attachments(id,run_id,question_id,rma_id,rma_item_id,uploader_id,uploader_role,"
                "filename,content_type,size_bytes,note,thumb_status,created_at) VALUES(?,?,?,?,?,?, 'customer',?,?,?,?,'GRANT_SCOPED',?)",
                (_gid("CATT"), g["run_id"], question_id, q["rma_id"], target_item, customer_id,
                 a["filename"], a.get("content_type", "image/jpeg"), int(a.get("size_bytes", 0)),
                 a.get("note"), ts),
            )
        if recheck:
            conn.execute(
                "UPDATE collab_questions SET status='CUSTOMER_ANSWERED', recheck_required=1 WHERE id=?",
                (question_id,))
            _event(conn, q["rma_id"], "COLLAB_RECHECK_FLAGGED", ts, customer_id, "customer",
                   {"question_id": question_id, "note": "新附件指向另一件：原供应商判断挂起，必须按新物复核，旧回复不自动套用"},
                   g["run_id"])
        else:
            conn.execute("UPDATE collab_questions SET status='CUSTOMER_ANSWERED' WHERE id=?", (question_id,))
        _event(conn, q["rma_id"], "COLLAB_CUSTOMER_MATERIAL", ts, customer_id, "customer",
               {"question_id": question_id, "attachments": len(attachments or []), "recheck_required": recheck,
                "disclosure": "仅本授权单、本授权件、授权字段"}, g["run_id"])
    return question_detail(question_id)


def customer_followup(*, question_id: str, customer_id: str, content: str, ts: str | None = None) -> dict[str, Any]:
    """顾客不认可技术解释可继续补证/追问；供应商点完成不会关单，商家决定才闭环。"""
    ts = ts or db.now_iso()
    with db.txn() as conn:
        q = _get_question(conn, question_id)
        rma = domain._get_rma(conn, q["rma_id"])
        if rma["customer_id"] != customer_id:
            raise CollabError(403, "NOT_RMA_OWNER", "只有顾客本人能追问")
        g = _get_grant(conn, q["grant_id"])
        if g["status"] != "ACTIVE":
            raise CollabError(409, "GRANT_NOT_ACTIVE", "授权已结束；继续补证请联系商家（接回人处理）")
        conn.execute(
            "INSERT INTO collab_messages(id,run_id,question_id,rma_id,sender_id,sender_role,direction,content,"
            "visible_to_customer,created_at) VALUES(?,?,?,?,?, 'customer','FROM_CUSTOMER',?,1,?)",
            (_gid("CMSG"), g["run_id"], question_id, q["rma_id"], customer_id,
             f"顾客不认可/继续补证：{content}", ts),
        )
        conn.execute("UPDATE collab_questions SET status='CUSTOMER_ANSWERED' WHERE id=?", (question_id,))
        _event(conn, q["rma_id"], "COLLAB_CUSTOMER_FOLLOWUP", ts, customer_id, "customer",
               {"question_id": question_id, "note": "顾客不认可技术解释，原单不因此关闭；供应商/商家须继续处理"},
               g["run_id"])
    return question_detail(question_id)


def merchant_relay_note(*, question_id: str, actor_id: str, content: str, ts: str | None = None) -> dict[str, Any]:
    """RELAY 模式下商家向供应商追加转述（统计转述次数）。"""
    ts = ts or db.now_iso()
    with db.txn() as conn:
        q = _get_question(conn, question_id)
        g = _get_grant(conn, q["grant_id"])
        if g["status"] not in ("ACTIVE", "REVOKED"):
            raise CollabError(409, "GRANT_BAD_STATE", f"授权状态 {g['status']}")
        n = conn.execute("SELECT COUNT(*) n FROM collab_messages WHERE question_id=? AND direction='INTERNAL' AND sender_role='cs'",
                         (question_id,)).fetchone()["n"]
        conn.execute(
            "INSERT INTO collab_messages(id,run_id,question_id,rma_id,sender_id,sender_role,direction,content,"
            "visible_to_customer,created_at) VALUES(?,?,?,?,?, 'cs','INTERNAL',?,0,?)",
            (_gid("CMSG"), g["run_id"], question_id, q["rma_id"], actor_id,
             f"商家转述（第 {n + 1} 次）：{content}", ts),
        )
        _event(conn, q["rma_id"], "COLLAB_MERCHANT_RELAY", ts, actor_id, "cs",
               {"question_id": question_id, "relay_index": n + 1}, g["run_id"])
    return question_detail(question_id)


def merchant_reply_customer(*, question_id: str, actor_id: str, content: str, close: bool = False,
                            ts: str | None = None) -> dict[str, Any]:
    """商家复核供应商答复后正式回复顾客（RELAY 的对客终点；DIRECT 下商家亦可接回发言）。"""
    ts = ts or db.now_iso()
    with db.txn() as conn:
        q = _get_question(conn, question_id)
        g = _get_grant(conn, q["grant_id"])
        if q["status"] not in ("SUPPLIER_ANSWERED", "NEED_MORE_PROOF", "CUSTOMER_ANSWERED", "OPEN"):
            raise CollabError(409, "QUESTION_BAD_STATE", f"问题状态 {q['status']}，暂不能正式回复")
        conn.execute(
            "INSERT INTO collab_messages(id,run_id,question_id,rma_id,sender_id,sender_role,direction,content,"
            "visible_to_customer,created_at) VALUES(?,?,?,?,?, 'cs','TO_CUSTOMER',?,1,?)",
            (_gid("CMSG"), g["run_id"], question_id, q["rma_id"], actor_id,
             f"商家正式回复（已复核供应商意见）：{content}", ts),
        )
        new_status = "CLOSED" if close else "MERCHANT_REPLIED"
        if close:
            conn.execute(
                "UPDATE collab_questions SET status=?, merchant_replied_at=?, closed_at=?, close_actor_id=? WHERE id=?",
                (new_status, ts, ts, actor_id, question_id))
        else:
            conn.execute(
                "UPDATE collab_questions SET status=?, merchant_replied_at=? WHERE id=?",
                (new_status, ts, question_id))
        _event(conn, q["rma_id"], "COLLAB_MERCHANT_REPLY", ts, actor_id, "cs",
               {"question_id": question_id, "closed": close,
                "note": "商家保持唯一责任窗口：复核后才对客；供应商答复未经商家复核不构成承诺"}, g["run_id"])
    return question_detail(question_id)


def merchant_decision(*, question_id: str, actor_id: str, final_decision: str, reason: str,
                      final_refund_fen: int | None = None, merchant_rule_fen: int | None = None,
                      ts: str | None = None) -> dict[str, Any]:
    """承诺冲突处理：并列供应商建议与商家规则来源/理由，商家明确作决定；供应商无权触发支付。"""
    if final_decision not in ("ACCEPT", "PARTIAL", "REJECT"):
        raise CollabError(400, "BAD_DECISION", "决定必须是 ACCEPT/PARTIAL/REJECT")
    ts = ts or db.now_iso()
    with db.txn() as conn:
        q = _get_question(conn, question_id)
        g = _get_grant(conn, q["grant_id"])
        sug = conn.execute(
            "SELECT * FROM collab_supplier_actions WHERE question_id=? AND suggested_refund_fen IS NOT NULL "
            "ORDER BY created_at DESC LIMIT 1", (question_id,)).fetchone()
        supplier_fen = sug["suggested_refund_fen"] if sug else None
        # 商家规则口径：调用方可显式给出（如商家规则仅认可 50 元）；缺省取该件原实付
        item = conn.execute("SELECT * FROM rma_items WHERE id=?", (q["rma_item_id"],)).fetchone()
        rule_fen = merchant_rule_fen if merchant_rule_fen is not None else (item["unit_price_fen"] if item else None)
        did = _gid("CD")
        conn.execute(
            "INSERT INTO collab_decisions(id,run_id,question_id,rma_id,supplier_action_id,supplier_suggested_fen,"
            "merchant_rule_fen,final_decision,final_refund_fen,reason,decided_by,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (did, g["run_id"], question_id, q["rma_id"], sug["id"] if sug else None, supplier_fen,
             rule_fen, final_decision, final_refund_fen, reason, actor_id, ts),
        )
        conn.execute("UPDATE collab_questions SET merchant_decision_id=? WHERE id=?", (did, question_id))
        _event(conn, q["rma_id"], "COLLAB_MERCHANT_DECISION", ts, actor_id, "cs",
               {"question_id": question_id, "decision_id": did, "supplier_suggested_fen": supplier_fen,
                "merchant_rule_fen": rule_fen, "final_decision": final_decision, "final_refund_fen": final_refund_fen,
                "reason": reason,
                "note": "两种口径并列留痕；商家明确作决定并向顾客解释；任何退款仍走商家既有审批/财务付款流程，供应商不能触发支付"},
               g["run_id"])
    return decision_detail(did)


def close_question(*, question_id: str, actor_id: str, note: str, ts: str | None = None) -> dict[str, Any]:
    ts = ts or db.now_iso()
    with db.txn() as conn:
        q = _get_question(conn, question_id)
        if q["status"] == "CLOSED":
            raise CollabError(409, "QUESTION_BAD_STATE", "问题已关闭")
        conn.execute("UPDATE collab_questions SET status='CLOSED', closed_at=?, close_actor_id=? WHERE id=?",
                     (ts, actor_id, question_id))
        _event(conn, q["rma_id"], "COLLAB_QUESTION_CLOSED", ts, actor_id, "cs",
               {"question_id": question_id, "note": note}, q["run_id"])
    return question_detail(question_id)


def link_duplicate_questions(*, question_id: str, linked_question_id: str, actor_id: str,
                             ts: str | None = None) -> dict[str, Any]:
    """同一顾客/同型号重复提问可关联；关联不共享附件、不合并任何人的资料。"""
    ts = ts or db.now_iso()
    with db.txn() as conn:
        q1, q2 = _get_question(conn, question_id), _get_question(conn, linked_question_id)
        g1, g2 = _get_grant(conn, q1["grant_id"]), _get_grant(conn, q2["grant_id"])
        r1 = domain._get_rma(conn, q1["rma_id"])
        r2 = domain._get_rma(conn, q2["rma_id"])
        if r1["customer_id"] != r2["customer_id"]:
            raise CollabError(403, "LINK_SCOPE_VIOLATION",
                              "只能关联同一顾客的重复问题；不同顾客资料严禁因同型号互相串看")
        conn.execute("UPDATE collab_questions SET linked_question_id=? WHERE id=?", (linked_question_id, question_id))
        _event(conn, q1["rma_id"], "COLLAB_DUPLICATE_LINKED", ts, actor_id, "cs",
               {"question_id": question_id, "linked_question_id": linked_question_id,
                "note": "仅建立关联索引：两份授权范围不变，附件/消息互不并入"}, g1["run_id"])
    return question_detail(question_id)


# ================================================================ 限域视图（供应商）

def _supplier_name(conn, supplier_id: str) -> str:
    u = conn.execute("SELECT name FROM users WHERE id=?", (supplier_id,)).fetchone()
    return u["name"] if u else supplier_id


def _granted_question_set(conn, g: dict) -> set[str]:
    return {r["id"] for r in conn.execute(
        "SELECT id FROM collab_questions WHERE grant_id=?", (g["id"],)).fetchall()}


@_audited
def supplier_rma_view(*, rma_id: str, supplier_id: str, ts: str | None = None) -> dict[str, Any]:
    """供应商限域视图：按授权件与字段投影；撤权后冻结（看不到撤权后的新材料/新答）。"""
    ts = ts or db.now_iso()
    with db.txn() as conn:
        return _supplier_rma_view_conn(conn, rma_id=rma_id, supplier_id=supplier_id, ts=ts)


def _supplier_rma_view_conn(conn, *, rma_id: str, supplier_id: str, ts: str | None = None) -> dict[str, Any]:
    ts = ts or db.now_iso()
    g_rows = conn.execute(
        "SELECT * FROM collab_grants WHERE rma_id=? AND supplier_user_id=? ORDER BY created_at, id",
        (rma_id, supplier_id)).fetchall()
    if not g_rows:
        _log_access_conn(conn, supplier_id, "supplier_read_rma", "rma", rma_id, False,
                         "无该售后单任何授权（试取其他单）", ts=ts)
        raise CollabError(403, "GRANT_SCOPE_VIOLATION",
                          "当前供应商账号没有该售后单的授权：看不到顾客地址、其他购买记录或任何单据内容")
    grants = [dict(r) for r in g_rows]
    if all(g["status"] == "PENDING_CONSENT" for g in grants):
        _log_access_conn(conn, supplier_id, "supplier_read_rma", "rma", rma_id, False,
                         "顾客尚未同意任何授权", grants[0]["run_id"], ts)
        raise CollabError(403, "GRANT_NOT_ACTIVE", "顾客尚未同意授权，供应商看不到任何资料")
    # 一个供应商在同一 RMA 可同时持有 RELAY/DIRECT 授权：范围取并集，冻结状态逐授权标记
    effective = [g for g in grants if g["status"] != "PENDING_CONSENT"]
    all_frozen = all(g["status"] in ("REVOKED", "EXPIRED") for g in effective)
    allowed_items: set[str] = set()
    fields: set[str] = set()
    for g in effective:
        allowed_items |= set(json.loads(g["rma_item_ids"]))
        fields |= set(json.loads(g["allowed_fields"]))
    g = effective[0]
    full = domain.rma_detail_conn(conn, rma_id)
    view: dict[str, Any] = {
        "rma_id": rma_id, "supplier_user_id": supplier_id,
        "grant_id": g["id"], "mode": g["mode"], "grant_status": g["status"], "frozen": all_frozen,
        "grants": [{"id": x["id"], "mode": x["mode"], "status": x["status"],
                    "frozen": x["status"] in ("REVOKED", "EXPIRED"),
                    "revoked_at": x["revoked_at"],
                    "items": json.loads(x["rma_item_ids"]), "fields": json.loads(x["allowed_fields"])}
                   for x in grants],
        "identity": _supplier_name(conn, supplier_id),
        "scope": {"items": sorted(allowed_items), "fields": sorted(fields)},
        "redacted_fields": sorted({"shipping_address", "payment_no", "payer_user_id", "refunds",
                                   "other_orders", "money_ledger"}),
    }
    if "item_spec" in fields:
        view["items"] = [{
            "id": i["id"], "unit_no": i["unit_no"], "sku_key": i["sku_key"],
            "inspect_status": i["inspect_status"] if "inspect" in fields else "【未授权字段】",
            "inspect_note": i["inspect_note"] if "inspect" in fields else None,
        } for i in full["items"] if i["id"] in allowed_items]
    else:
        view["items"] = []
    if "symptom" in fields:
        view["reason"] = full["reason"]
    if "proof_text" in fields:
        view["proof_text"] = full["proof_text"]
    if "order_line" in fields:
        view["order_lines"] = [{"sku_key": l["sku_key"], "title": l["product_title"], "spec_name": l["spec_name"]}
                               for l in full["order_lines"]]
    # 地址仅在明确授权时返回；付款字段任何情况下都不投影
    order = full["order"]
    if "shipping_address" in fields:
        view["shipping_address"] = order.get("shipping_address")
    # 限域问题/消息/附件：逐授权按其撤权时点冻结
    questions = []
    for g in effective:
        frozen_g = g["status"] in ("REVOKED", "EXPIRED")
        g_items = set(json.loads(g["rma_item_ids"]))
        g_fields = set(json.loads(g["allowed_fields"]))
        q_rows = conn.execute("SELECT * FROM collab_questions WHERE grant_id=? ORDER BY created_at", (g["id"],)).fetchall()
        for qr in q_rows:
            q = dict(qr)
            q["grant_mode"] = g["mode"]
            # RELAY 未正式转交的问题对供应商不可见（商家窗口尚未开口）
            if g["mode"] == "RELAY" and not q["forwarded_at"]:
                continue
            if frozen_g and q["created_at"] > (g["revoked_at"] or q["created_at"]):
                continue
            m_rows = conn.execute("SELECT id,sender_role,direction,content,visible_to_customer,identity_disclosed,created_at "
                                  "FROM collab_messages WHERE question_id=? ORDER BY created_at", (q["id"],)).fetchall()
            messages = []
            for m in m_rows:
                if frozen_g and m["created_at"] > g["revoked_at"]:
                    continue  # 撤权后的新答/新材料对供应商不可见
                messages.append(dict(m))
            a_rows = conn.execute("SELECT id,question_id,rma_item_id,filename,content_type,size_bytes,note,thumb_status,created_at "
                                  "FROM collab_attachments WHERE question_id=? ORDER BY created_at", (q["id"],)).fetchall()
            attachments = []
            for a in a_rows:
                if frozen_g and a["created_at"] > g["revoked_at"]:
                    continue
                ad = dict(a)
                ad["thumbnail_available"] = (ad["thumb_status"] == "GRANT_SCOPED"
                                             and ad["rma_item_id"] in g_items and "attachments" in g_fields)
                attachments.append(ad)
            q["messages"] = messages
            q["attachments"] = attachments
            questions.append(q)
    view["questions"] = questions
    _log_access_conn(conn, supplier_id, "supplier_read_rma", "rma", rma_id, True,
                     "限域视图" + ("（全部授权撤权冻结）" if all_frozen else "（含有效授权）"),
                     grants[0]["run_id"], ts)
    return view


def supplier_list_questions(supplier_id: str) -> list[dict[str, Any]]:
    with db.txn() as conn:
        rows = conn.execute(
            "SELECT q.*, g.status grant_status, g.mode FROM collab_questions q JOIN collab_grants g ON g.id=q.grant_id "
            "WHERE q.supplier_user_id=? ORDER BY q.created_at DESC", (supplier_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            # RELAY 未转交问题不进入供应商工作台
            if d["mode"] == "RELAY" and not d["forwarded_at"]:
                continue
            if d["grant_status"] in ("REVOKED", "EXPIRED") and d["status"] not in ("CLOSED", "MERCHANT_REPLIED"):
                d["handback"] = "已交回商家，供应商只读冻结历史，不能再写"
            out.append(d)
        return out


def supplier_list_grants(supplier_id: str) -> list[dict[str, Any]]:
    with db.txn() as conn:
        rows = conn.execute("SELECT * FROM collab_grants WHERE supplier_user_id=? ORDER BY created_at DESC",
                            (supplier_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["rma_item_ids"] = json.loads(d["rma_item_ids"])
            d["allowed_fields"] = json.loads(d["allowed_fields"])
            out.append(d)
        return out


def question_detail(question_id: str) -> dict[str, Any]:
    with db.txn() as conn:
        q = _get_question(conn, question_id)
        q["messages"] = db.rows_to_dicts(
            conn.execute("SELECT * FROM collab_messages WHERE question_id=? ORDER BY created_at", (question_id,)).fetchall())
        q["attachments"] = db.rows_to_dicts(
            conn.execute("SELECT * FROM collab_attachments WHERE question_id=? ORDER BY created_at", (question_id,)).fetchall())
        q["supplier_actions"] = db.rows_to_dicts(
            conn.execute("SELECT * FROM collab_supplier_actions WHERE question_id=? ORDER BY created_at", (question_id,)).fetchall())
        q["decisions"] = db.rows_to_dicts(
            conn.execute("SELECT * FROM collab_decisions WHERE question_id=? ORDER BY created_at", (question_id,)).fetchall())
        g = _get_grant(conn, q["grant_id"])
        q["grant"] = {"id": g["id"], "mode": g["mode"], "status": g["status"], "supplier_user_id": g["supplier_user_id"]}
        return q


@_audited
def get_attachment_meta(*, attachment_id: str, actor: Any) -> dict[str, Any]:
    with db.txn() as conn:
        a = conn.execute("SELECT * FROM collab_attachments WHERE id=?", (attachment_id,)).fetchone()
        if a is None:
            raise CollabError(404, "ATTACHMENT_NOT_FOUND", "附件不存在")
        a = dict(a)
        q = _get_question(conn, a["question_id"])
        g = _get_grant(conn, q["grant_id"])
        if getattr(actor, "role", None) == "supplier":
            if actor.id != g["supplier_user_id"]:
                _log_access_conn(conn, actor.id, "supplier_read_attachment", "attachment", attachment_id, False,
                                 "非授权供应商", g["run_id"])
                raise CollabError(403, "GRANT_SCOPE_VIOLATION", "附件不在你的供应商授权范围内")
            if g["status"] in ("REVOKED", "EXPIRED") and a["created_at"] > g["revoked_at"]:
                _log_access_conn(conn, actor.id, "supplier_read_attachment_revoked", "attachment", attachment_id, False,
                                 "撤权后新附件不可见", g["run_id"])
                raise CollabError(403, "GRANT_NOT_ACTIVE", "授权已撤权：该附件是撤权后新材料，你无权查看")
            if "attachments" not in json.loads(g["allowed_fields"]) or a["rma_item_id"] not in json.loads(g["rma_item_ids"]):
                raise CollabError(403, "ATTACHMENT_OUT_OF_SCOPE", "附件超出授权字段/具体件范围（缩略图同样受限）")
            a["thumbnail_available"] = True
            _log_access_conn(conn, actor.id, "supplier_read_attachment", "attachment", attachment_id, True, "范围内附件", g["run_id"])
        return a


@_audited
def export_grant_bundle(*, grant_id: str, actor: Any) -> dict[str, Any]:
    """导出同样遵守授权范围：供应商只能导出自己授权单的限域投影。"""
    with db.txn() as conn:
        g = _get_grant(conn, grant_id)
        if getattr(actor, "role", None) == "supplier":
            if actor.id != g["supplier_user_id"]:
                _log_access_conn(conn, actor.id, "export_grant", "export", grant_id, False, "非授权供应商导出")
                raise CollabError(403, "GRANT_SCOPE_VIOLATION", "不能导出非本账号授权单")
            _log_access_conn(conn, actor.id, "export_grant", "export", grant_id, True, "限域导出", g["run_id"])
            return _supplier_rma_view_conn(conn, rma_id=g["rma_id"], supplier_id=actor.id)
        _log_access_conn(conn, actor.id, "export_grant", "export", grant_id, True, "商家全量导出（含授权范围标注）", g["run_id"])
        return _grant_detail_conn(conn, grant_id)


# ================================================================ 商家工作台与计时统计

def merchant_workbench() -> dict[str, Any]:
    with db.txn() as conn:
        pending_consent = db.rows_to_dicts(conn.execute(
            "SELECT g.* FROM collab_grants g WHERE g.status='PENDING_CONSENT' ORDER BY g.created_at").fetchall())
        awaiting_review = db.rows_to_dicts(conn.execute(
            "SELECT q.*, g.mode FROM collab_questions q JOIN collab_grants g ON g.id=q.grant_id "
            "WHERE q.status='SUPPLIER_ANSWERED' ORDER BY q.answered_at").fetchall())
        handback = db.rows_to_dicts(conn.execute(
            "SELECT q.*, g.handback_user_id, g.revoke_reason FROM collab_questions q JOIN collab_grants g ON g.id=q.grant_id "
            "WHERE g.status='REVOKED' AND q.status NOT IN ('CLOSED','MERCHANT_REPLIED') ORDER BY g.revoked_at").fetchall())
        conflicts = db.rows_to_dicts(conn.execute(
            "SELECT d.* FROM collab_decisions d WHERE d.final_decision='PARTIAL' ORDER BY d.created_at DESC").fetchall())
        for rows in (pending_consent,):
            for r in rows:
                r["rma_item_ids"] = json.loads(r["rma_item_ids"])
                r["allowed_fields"] = json.loads(r["allowed_fields"])
        return {"pending_consent": pending_consent, "awaiting_review": awaiting_review,
                "handback_queue": handback, "conflict_decisions": conflicts,
                "counts": {"pending_consent": len(pending_consent), "awaiting_review": len(awaiting_review),
                           "handback": len(handback), "conflicts": len(conflicts)}}


def _hours_between(a: str, b: str) -> float:
    return round((domain.parse_ts(b) - domain.parse_ts(a)).total_seconds() / 3600.0, 2)


def collab_metrics() -> dict[str, Any]:
    """按推进时钟与实际任务记录统计：回复等待、转述次数、材料披露（不预写结论）。"""
    with db.txn() as conn:
        questions = db.rows_to_dicts(conn.execute("SELECT * FROM collab_questions ORDER BY created_at").fetchall())
        rows = []
        for q in questions:
            g = _get_grant(conn, q["grant_id"])
            if g["mode"] == "RELAY":
                relays = conn.execute(
                    "SELECT COUNT(*) n FROM collab_messages WHERE question_id=? AND direction='INTERNAL' AND sender_role='cs'",
                    (q["id"],)).fetchone()["n"]
            else:
                relays = 0  # 限域直答无商家中转转述
            disclosures = conn.execute(
                "SELECT COUNT(*) n FROM collab_messages WHERE question_id=? AND direction='FROM_CUSTOMER'",
                (q["id"],)).fetchone()["n"]
            attachments = conn.execute(
                "SELECT COUNT(*) n FROM collab_attachments WHERE question_id=?", (q["id"],)).fetchone()["n"]
            m = {"question_id": q["id"], "mode": g["mode"], "status": q["status"], "relay_transfers": relays,
                 "material_disclosures": disclosures, "attachments": attachments, "recheck_required": q["recheck_required"]}
            if g["mode"] == "RELAY":
                m["question_opened_at"] = q["created_at"]
                m["forwarded_at"] = q["forwarded_at"]
                if q["forwarded_at"]:
                    m["merchant_prepare_hours"] = _hours_between(q["created_at"], q["forwarded_at"])
                if q["answered_at"] and q["forwarded_at"]:
                    m["supplier_answer_hours"] = _hours_between(q["forwarded_at"], q["answered_at"])
                if q["merchant_replied_at"]:
                    # 顾客正式回复等待 = 商家立项(1h) + 供应商作答(1h) + 商家复核(1h)，最早 3 小时
                    m["customer_formal_wait_hours"] = _hours_between(q["created_at"], q["merchant_replied_at"])
                    m["within_sla"] = m["customer_formal_wait_hours"] <= SLA_RELAY_HOURS
            else:
                first_direct = conn.execute(
                    "SELECT MIN(created_at) t FROM collab_messages WHERE question_id=? AND direction='TO_CUSTOMER' AND sender_role='supplier'",
                    (q["id"],)).fetchone()["t"]
                if first_direct:
                    m["customer_direct_reply_hours"] = _hours_between(q["created_at"], first_direct)
                    m["within_sla"] = m["customer_direct_reply_hours"] <= SLA_DIRECT_HOURS
                    m["identity_disclosed"] = True
            rows.append(m)
        totals = {
            "questions": len(rows),
            "relay_questions": sum(1 for r in rows if r["mode"] == "RELAY"),
            "direct_questions": sum(1 for r in rows if r["mode"] == "DIRECT"),
            "relay_transfers_total": sum(r["relay_transfers"] for r in rows),
            "material_disclosures_total": sum(r["material_disclosures"] for r in rows),
            "attachments_total": sum(r["attachments"] for r in rows),
            "sla_breached": sum(1 for r in rows if r.get("within_sla") is False),
        }
        return {"sla": {"relay_hours": SLA_RELAY_HOURS, "direct_hours": SLA_DIRECT_HOURS}, "totals": totals, "questions": rows}


def decision_detail(decision_id: str) -> dict[str, Any]:
    with db.txn() as conn:
        r = conn.execute("SELECT * FROM collab_decisions WHERE id=?", (decision_id,)).fetchone()
        if r is None:
            raise CollabError(404, "DECISION_NOT_FOUND", "商家决定不存在")
        return dict(r)


def access_logs(limit: int = 100) -> list[dict[str, Any]]:
    with db.txn() as conn:
        return db.rows_to_dicts(conn.execute(
            "SELECT * FROM collab_access_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall())


def list_suppliers() -> list[dict[str, Any]]:
    """商家可选的本地模拟供应商账号目录（不含密码）。"""
    with db.txn() as conn:
        return db.rows_to_dicts(conn.execute(
            "SELECT id, username, name, role, note FROM users WHERE role='supplier' ORDER BY username").fetchall())
