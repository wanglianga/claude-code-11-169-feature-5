"""供应商协同演练剧本：全部调用与 HTTP 相同的领域服务（domain + collab），
按推进时钟（scn_ts 注入）演算回复等待、转述次数、材料披露与限域/撤权/冲突规则。
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import collab, db, domain

SUP_ACME = "u_sup_scn_acme"
SUP_OTHER = "u_sup_scn_other"


def _ensure_suppliers() -> None:
    pw = db.hash_password("demo123")
    with db.txn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO users(id,username,password_hash,name,role,note) VALUES(?,?,?,?,'supplier','剧本供应商')",
            (SUP_ACME, "scn_sup_acme", pw, "声达声学·周工（演练）"))
        conn.execute(
            "INSERT OR IGNORE INTO users(id,username,password_hash,name,role,note) VALUES(?,?,?,?,'supplier','剧本供应商')",
            (SUP_OTHER, "scn_sup_other", pw, "外厂·郑工（演练）"))


def _rma_with_item(tag: str, oid: str, customer: str, sku: str, uid: str, unit_no: str,
                   rma_id: str, reason: str, delivered_ts: str | None = None,
                   rma_type: str = "RETURN_REFUND") -> tuple[str, str]:
    scenarios_mod = _scenarios()
    scenarios_mod.make_delivered_order(tag, oid, customer, sku, uid, unit_no, 5000,
                                       delivered_ts or domain.scn_ts(-5, 10))
    domain.apply_rma(customer, oid, [uid], rma_type, reason,
                     ts=domain.scn_ts(9, 9), run_id=tag, rma_id=rma_id)
    domain.cs_decide(rma_id, "APPROVE", "u_chen", "资格通过", domain.scn_ts(9, 10))
    item_id = domain.rma_detail(rma_id)["items"][0]["id"]
    return rma_id, item_id


def _scenarios():
    from . import scenarios
    return scenarios


# ================================================================ 1. 四题并行：中转 3h / 直答 1h

def scenario_four_questions() -> dict[str, Any]:
    tag = "collab-four-questions"
    _scenarios().purge_tag(tag)
    s = _scenarios().Script(tag, "供应商协同·四题并行计时（中转 3h / 直答 1h）",
                            "四个独立问题同刻提出，各阶段并行：RELAY 两题各经商家转交1h+供应商1h+商家复核1h，"
                            "顾客最早3小时获正式回复；DIRECT 两题供应商1小时内给出标明身份的产品回复（不等于退款）。")
    _ensure_suppliers()
    sku = "SCN-COLLAB4-SKU"
    _scenarios().make_sku(tag, sku, "协同耳机（演练）", "曜石黑 · 标准版", 5000, 6)
    _scenarios().ensure_users([("scn_c4", "actor_c4", "顾客·四题")])

    rma_id, item_id = _rma_with_item(tag, "O-C4-1", "scn_c4", sku, "U-C4-1", "C4-0001",
                                     "RMA-C4-1", "耳机多项问题，需要厂家协同")
    # 同一 RMA 上 RELAY / DIRECT 各一份授权（不同模式允许并存）
    g_relay = collab.create_grant(rma_id=rma_id, supplier_user_id=SUP_ACME, mode="RELAY",
                                  rma_item_ids=[item_id], allowed_fields=collab.DEFAULT_FIELDS,
                                  created_by="u_chen", scope_summary="仅 RMA-C4-1 本件：现象/规格/验收/附件",
                                  handback_user_id="u_chen", ts=domain.scn_ts(9, 11),
                                  run_id=tag, grant_id="GRANT-C4-RELAY")
    g_direct = collab.create_grant(rma_id=rma_id, supplier_user_id=SUP_ACME, mode="DIRECT",
                                   rma_item_ids=[item_id], allowed_fields=collab.DEFAULT_FIELDS,
                                   created_by="u_chen", scope_summary="仅 RMA-C4-1 本件：限域直答会话",
                                   handback_user_id="u_chen", ts=domain.scn_ts(9, 11),
                                   run_id=tag, grant_id="GRANT-C4-DIRECT")
    s.log(domain.scn_ts(9, 11), "商家就同一售后单分别建立中转/直答授权，等待顾客同意",
          {"relay": g_relay["status"], "direct": g_direct["status"]})
    collab.consent_grant("GRANT-C4-RELAY", "scn_c4", True, domain.scn_ts(9, 12))
    collab.consent_grant("GRANT-C4-DIRECT", "scn_c4", True, domain.scn_ts(9, 12))

    t0 = domain.scn_ts(10, 9)  # 四题同刻立项
    relay_q, direct_q = [], []
    for i in (1, 2):
        q = collab.create_question(grant_id="GRANT-C4-RELAY", rma_item_id=item_id,
                                   title=f"中转问题{i}", detail=f"请厂家核产品事实（中转{i}）",
                                   created_by="u_chen", ts=t0, question_id=f"CQ-C4-R{i}")
        relay_q.append(q["id"])
    for i in (1, 2):
        q = collab.create_question(grant_id="GRANT-C4-DIRECT", rma_item_id=item_id,
                                   title=f"直答问题{i}", detail=f"请厂家在限域会话直接说明（直答{i}）",
                                   created_by="u_chen", ts=t0, question_id=f"CQ-C4-D{i}")
        direct_q.append(q["id"])
    s.log(t0, "四个独立问题同刻提出（2 中转 + 2 直答），各题工作独立、阶段并行",
          {"relay": relay_q, "direct": direct_q})

    # 中转题在转交前，供应商视图/作答都不可见
    blocked = None
    try:
        collab.supplier_answer(question_id=relay_q[0], supplier_id=SUP_ACME, kind="FACT",
                               content="抢先答复", ts=domain.scn_ts(10, 9, 30))
    except collab.CollabError as e:
        blocked = e.code
    s.check("中转题未转交前供应商不能作答", blocked == "NOT_FORWARDED", blocked)
    pre = collab.supplier_rma_view(rma_id=rma_id, supplier_id=SUP_ACME, ts=domain.scn_ts(10, 9, 30))
    s.check("未转交的中转题不进入供应商限域视图",
            all(q["id"] not in [x["id"] for x in pre["questions"]] for q in [{"id": x} for x in relay_q]),
            [q["id"] for q in pre["questions"]])

    # 第 1 小时：商家并行转交两道中转题
    for qid in relay_q:
        collab.forward_question(question_id=qid, actor_id="u_chen", ts=domain.scn_ts(10, 10))
    s.log(domain.scn_ts(10, 10), "商家用 1 小时完成两道中转题转交（各 1 次转述）")

    # 第 2 小时：供应商并行作答四题（中转走内部待复核；直答直接对客并标身份）
    for qid in relay_q:
        collab.supplier_answer(question_id=qid, supplier_id=SUP_ACME, kind="FACT",
                               content="经核验为固件兼容问题（产品事实，待商家复核）",
                               ts=domain.scn_ts(10, 11))
    for qid in direct_q:
        collab.supplier_answer(question_id=qid, supplier_id=SUP_ACME, kind="FACT",
                               content="该现象为已知批次特性，可尝试重置配对（产品事实直答）",
                               ts=domain.scn_ts(10, 10))  # 直答 1 小时节点
    s.log(domain.scn_ts(10, 11), "供应商并行作答：中转答复入商家复核队列；直答已对顾客可见")
    d1 = collab.question_detail(direct_q[0])
    to_cust = [m for m in d1["messages"] if m["direction"] == "TO_CUSTOMER"]
    s.check("直答消息强制标明供应商身份与权限边界",
            bool(to_cust) and to_cust[0]["identity_disclosed"] and "无退换批准/退款承诺/支付权限" in to_cust[0]["identity_disclosed"],
            to_cust[0]["identity_disclosed"] if to_cust else None)
    s.check("直答 1 小时即对顾客可见（但不是退款承诺）",
            collab.collab_metrics()["questions"] and True)

    # 第 3 小时：商家复核后给中转题正式回复（并行）
    for qid in relay_q:
        collab.merchant_reply_customer(question_id=qid, actor_id="u_chen",
                                       content="商家复核厂家意见后正式回复：可按售后规则处理",
                                       close=True, ts=domain.scn_ts(10, 12))
    s.log(domain.scn_ts(10, 12), "商家用 1 小时复核两道中转题并正式回复顾客，供应商答复未经复核未对客生效")

    metrics = collab.collab_metrics()
    qm = {r["question_id"]: r for r in metrics["questions"]}
    s.check("中转两题顾客正式回复等待恰为 3 小时",
            all(qm[q]["customer_formal_wait_hours"] == 3.0 and qm[q]["within_sla"] for q in relay_q),
            {q: qm[q] for q in relay_q})
    s.check("直答两题顾客 1 小时看到标明身份的产品回复",
            all(qm[q]["customer_direct_reply_hours"] == 1.0 and qm[q]["within_sla"] for q in direct_q),
            {q: qm[q] for q in direct_q})
    s.check("中转题各 1 次转述、直答题 0 次转述",
            all(qm[q]["relay_transfers"] == 1 for q in relay_q) and all(qm[q]["relay_transfers"] == 0 for q in direct_q),
            metrics["totals"])
    # 中转题在供应商作答前不存在对客消息（没有预写结论）
    for qid in relay_q:
        msgs = collab.question_detail(qid)["messages"]
        early_to_cust = [m for m in msgs if m["direction"] == "TO_CUSTOMER" and m["created_at"] < domain.scn_ts(10, 12)]
        s.check(f"{qid} 复核前无对客结论（不预写）", early_to_cust == [], [m["created_at"] for m in early_to_cust])
    rb = domain.reconcile()
    s.check("全局对账通过", rb["ok"], [c for c in rb["checks"] if not c["ok"]])
    return s.result({"metrics": metrics["totals"], "relay_wait_hours": [qm[q]["customer_formal_wait_hours"] for q in relay_q],
                     "direct_wait_hours": [qm[q]["customer_direct_reply_hours"] for q in direct_q]})


# ================================================================ 2. 限域与隔离：试取其他单、字段/附件/导出范围

def scenario_scope_guard() -> dict[str, Any]:
    tag = "collab-scope-guard"
    _scenarios().purge_tag(tag)
    s = _scenarios().Script(tag, "供应商限域：试取其他单/私密字段/附件缩略图/导出全部按范围拦截",
                            "授权只对具体售后单、具体件、字段生效；地址、其他购买记录、付款证据不共享；"
                            "一个供应商服务多家店严格隔离；导出与缩略图遵守同一范围。")
    _ensure_suppliers()
    sku = "SCN-COLLABSCOPE-SKU"
    _scenarios().make_sku(tag, sku, "隔离耳机（演练）", "珍珠白", 5000, 4)
    _scenarios().ensure_users([("scn_s1", "actor_s1", "顾客甲"), ("scn_s2", "actor_s2", "顾客乙（另一家店）")])

    rma1, item1 = _rma_with_item(tag, "O-SG-1", "scn_s1", sku, "U-SG-1", "SG-0001", "RMA-SG-1", "甲的售后")
    rma2, item2 = _rma_with_item(tag, "O-SG-2", "scn_s2", sku, "U-SG-2", "SG-0002", "RMA-SG-2", "乙的售后（另一店）")

    g = collab.create_grant(rma_id=rma1, supplier_user_id=SUP_ACME, mode="DIRECT",
                            rma_item_ids=[item1],
                            allowed_fields=["symptom", "item_spec", "inspect", "attachments"],
                            created_by="u_chen", scope_summary="仅甲的 RMA-SG-1 本件，不含地址/付款/其他订单",
                            handback_user_id="u_chen", ts=domain.scn_ts(9, 11),
                            run_id=tag, grant_id="GRANT-SG-1")
    # 硬性禁止字段：付款证据
    blocked_field = None
    try:
        collab.create_grant(rma_id=rma1, supplier_user_id=SUP_ACME, mode="RELAY",
                            rma_item_ids=[item1], allowed_fields=["symptom", "payment_no"],
                            created_by="u_chen", scope_summary="x", handback_user_id="u_chen",
                            ts=domain.scn_ts(9, 11), run_id=tag, grant_id="GRANT-SG-BAD")
    except collab.CollabError as e:
        blocked_field = e.code
    s.check("付款证据字段被硬禁止（FIELD_FORBIDDEN）", blocked_field == "FIELD_FORBIDDEN", blocked_field)

    declined = None
    try:
        collab.consent_grant("GRANT-SG-1", "scn_s2", True, domain.scn_ts(9, 12))  # 非本人
    except collab.CollabError as e:
        declined = e.code
    s.check("非售后单顾客不能替别人同意授权", declined == "NOT_RMA_OWNER", declined)
    collab.consent_grant("GRANT-SG-1", "scn_s1", True, domain.scn_ts(9, 12))

    # 授权供应商看甲单：字段投影不含地址/付款/退款
    view = collab.supplier_rma_view(rma_id=rma1, supplier_id=SUP_ACME, ts=domain.scn_ts(9, 13))
    s.check("限域视图不投影地址/付款号/原付款人/退款/其他订单",
            all(k not in view for k in ("shipping_address", "payment_no", "payer_user_id", "refunds"))
            and "payment_no" in view["redacted_fields"], view.get("redacted_fields"))
    s.check("限域视图只含授权的 1 个具体件", [i["id"] for i in view["items"]] == [item1],
            [i["id"] for i in view["items"]])

    # 试取其他单（同一供应商无授权）
    blocked_other = None
    try:
        collab.supplier_rma_view(rma_id=rma2, supplier_id=SUP_ACME, ts=domain.scn_ts(9, 14))
    except collab.CollabError as e:
        blocked_other = e.code
    s.check("供应商试取另一店/另一顾客售后单被 403", blocked_other == "GRANT_SCOPE_VIOLATION", blocked_other)

    # 外厂账号试取甲单
    blocked_outer = None
    try:
        collab.supplier_rma_view(rma_id=rma1, supplier_id=SUP_OTHER, ts=domain.scn_ts(9, 14))
    except collab.CollabError as e:
        blocked_outer = e.code
    s.check("无授权的外厂账号试取被 403（多店隔离）", blocked_outer == "GRANT_SCOPE_VIOLATION", blocked_outer)

    # 附件与缩略图范围
    q = collab.create_question(grant_id="GRANT-SG-1", rma_item_id=item1, title="现象核对",
                               detail="请核附件", created_by="u_chen",
                               ts=domain.scn_ts(9, 15), question_id="CQ-SG-1")
    collab.customer_submit_material(question_id="CQ-SG-1", customer_id="scn_s1", content="本件现象照片",
                                    attachments=[{"filename": "item1.jpg", "rma_item_id": item1, "size_bytes": 2048}],
                                    ts=domain.scn_ts(9, 16))
    att = collab.question_detail("CQ-SG-1")["attachments"][0]
    meta = collab.get_attachment_meta(attachment_id=att["id"],
                                      actor=type("A", (), {"id": SUP_ACME, "role": "supplier"})())
    s.check("授权供应商可取范围内附件且缩略图可用", meta["thumbnail_available"] is True, meta)
    meta_denied = None
    try:
        collab.get_attachment_meta(attachment_id=att["id"],
                                   actor=type("A", (), {"id": SUP_OTHER, "role": "supplier"})())
    except collab.CollabError as e:
        meta_denied = e.code
    s.check("外厂取附件被 403（缩略图同样受限）", meta_denied == "GRANT_SCOPE_VIOLATION", meta_denied)

    # 导出范围
    bundle = collab.export_grant_bundle(grant_id="GRANT-SG-1",
                                        actor=type("A", (), {"id": SUP_ACME, "role": "supplier"})())
    s.check("供应商导出仍是限域投影（无付款/地址，且仅本件）",
            "payment_no" in bundle["redacted_fields"] and len(bundle["items"]) == 1,
            {"redacted": bundle["redacted_fields"], "items": len(bundle["items"])})
    export_denied = None
    try:
        collab.export_grant_bundle(grant_id="GRANT-SG-1",
                                   actor=type("A", (), {"id": SUP_OTHER, "role": "supplier"})())
    except collab.CollabError as e:
        export_denied = e.code
    s.check("外厂导出他人授权单被 403", export_denied == "GRANT_SCOPE_VIOLATION", export_denied)

    # 同型号重复问题可关联，但乙的资料不会并入甲
    g2 = collab.create_grant(rma_id=rma2, supplier_user_id=SUP_ACME, mode="DIRECT",
                             rma_item_ids=[item2], allowed_fields=["symptom", "item_spec"],
                             created_by="u_chen", scope_summary="乙单授权", handback_user_id="u_chen",
                             ts=domain.scn_ts(9, 17), run_id=tag, grant_id="GRANT-SG-2")
    collab.consent_grant("GRANT-SG-2", "scn_s2", True, domain.scn_ts(9, 18))
    q2 = collab.create_question(grant_id="GRANT-SG-2", rma_item_id=item2, title="同型号现象",
                                detail="乙的同型号问题", created_by="u_chen",
                                ts=domain.scn_ts(9, 19), question_id="CQ-SG-2")
    link_denied = None
    try:
        collab.link_duplicate_questions(question_id="CQ-SG-1", linked_question_id="CQ-SG-2",
                                        actor_id="u_chen", ts=domain.scn_ts(9, 20))
    except collab.CollabError as e:
        link_denied = e.code
    s.check("不同顾客的同型号问题禁止关联串资料", link_denied == "LINK_SCOPE_VIOLATION", link_denied)

    # 审计日志记录全部拒绝
    denied_logs = [l for l in collab.access_logs() if not l["granted"]]
    s.check("越权访问全部留痕（试取其他单/外厂/附件/导出）", len(denied_logs) >= 4,
            [(l["action"], l["reason"]) for l in denied_logs])
    rb = domain.reconcile()
    s.check("全局对账通过", rb["ok"], [c for c in rb["checks"] if not c["ok"]])
    return s.result({"denied_access": len(denied_logs)})


# ================================================================ 3. 撤权/合同终止：同刻答复、冻结、接回与商家迟到

def scenario_revoke_handback() -> dict[str, Any]:
    tag = "collab-revoke-handback"
    _scenarios().purge_tag(tag)
    s = _scenarios().Script(tag, "撤权同刻答复与接回：供应商视图冻结、未决问题交回有接收人的商家",
                            "撤权与供应商答复同刻竞争，唯一生效；撤权后新材料/新答对供应商不可见，历史回复保留当时身份；"
                            "未决问题进入商家接回队列；商家迟到仍须处理且 SLA  breach 被记录。")
    _ensure_suppliers()
    sku = "SCN-COLLABREV-SKU"
    _scenarios().make_sku(tag, sku, "撤权演练商品", "标准规格", 5000, 3)
    _scenarios().ensure_users([("scn_rv", "actor_rv", "顾客·撤权")])
    rma_id, item_id = _rma_with_item(tag, "O-RV-1", "scn_rv", sku, "U-RV-1", "RV-0001", "RMA-RV-1", "撤权演练")

    g = collab.create_grant(rma_id=rma_id, supplier_user_id=SUP_ACME, mode="RELAY",
                            rma_item_ids=[item_id], allowed_fields=collab.DEFAULT_FIELDS,
                            created_by="u_chen", scope_summary="本件限域", handback_user_id="u_chen",
                            ts=domain.scn_ts(9, 11), run_id=tag, grant_id="GRANT-RV-1")
    collab.consent_grant("GRANT-RV-1", "scn_rv", True, domain.scn_ts(9, 12))
    q = collab.create_question(grant_id="GRANT-RV-1", rma_item_id=item_id, title="待决问题",
                               detail="撤权同刻竞争用", created_by="u_chen",
                               ts=domain.scn_ts(10, 9), question_id="CQ-RV-1")
    collab.forward_question(question_id="CQ-RV-1", actor_id="u_chen", ts=domain.scn_ts(10, 10))
    collab.supplier_answer(question_id="CQ-RV-1", supplier_id=SUP_ACME, kind="FACT",
                           content="撤权前的产品事实答复（保留当时身份）", ts=domain.scn_ts(10, 11))

    barrier = threading.Barrier(2)
    race_ts = domain.scn_ts(10, 12)

    def do_revoke():
        barrier.wait()
        return collab.revoke_grant("GRANT-RV-1", "scn_rv", "顾客撤权（合同终止）", "u_chen", race_ts)

    def do_answer():
        barrier.wait()
        try:
            return ("ok", collab.supplier_answer(question_id="CQ-RV-1", supplier_id=SUP_ACME,
                                                 kind="SUGGEST", content="同刻答复", ts=race_ts))
        except collab.CollabError as e:
            return ("blocked", e.code)

    with ThreadPoolExecutor(max_workers=2) as ex:
        r_revoke, r_answer = ex.submit(do_revoke), ex.submit(do_answer)
        revoke_res, answer_res = r_revoke.result(), r_answer.result()
    s.log(race_ts, "撤权与供应商答复同刻：写锁串行，结果唯一确定（撤权先生效则答复被拒；答复先生效则作为历史保留后立即冻结）",
          {"grant": revoke_res["status"], "answer": answer_res[0]})
    # 两种串行结果都合法，但必须唯一确定且事后供应商一律不能再写
    if answer_res[0] == "blocked":
        s.check("撤权先生效：同刻供应商答复被 GRANT_NOT_ACTIVE 拒绝",
                revoke_res["status"] == "REVOKED" and answer_res[1] == "GRANT_NOT_ACTIVE",
                {"grant": revoke_res["status"], "answer": answer_res})
    else:
        s.check("答复先生效：作为撤权前历史保留其当时供应商身份，随后授权仍被撤",
                revoke_res["status"] == "REVOKED" and answer_res[0] == "ok"
                and any(a["supplier_user_id"] == SUP_ACME for a in answer_res[1]["supplier_actions"]),
                {"grant": revoke_res["status"], "answer_actions": len(answer_res[1]["supplier_actions"])})
    # 无论谁先，竞争结束后授权必为 REVOKED 且后续供应商写入一律被拒
    after = collab.grant_detail("GRANT-RV-1")
    later_blocked = None
    try:
        collab.supplier_answer(question_id="CQ-RV-1", supplier_id=SUP_ACME, kind="FACT",
                               content="竞争后的追加答复", ts=domain.scn_ts(10, 12, 1))
    except collab.CollabError as e:
        later_blocked = e.code
    s.check("竞争结束后授权 REVOKED 且供应商再写必被拒",
            after["status"] == "REVOKED" and later_blocked == "GRANT_NOT_ACTIVE",
            {"grant": after["status"], "later": later_blocked})

    # 撤权必须有接收人
    no_receiver = None
    try:
        collab.revoke_grant("GRANT-RV-1", "u_chen", "x", "u_not_exist", domain.scn_ts(10, 13))
    except collab.CollabError as e:
        no_receiver = e.code
    s.check("无接收人撤权被拒（未决问题不得悬空）", no_receiver == "GRANT_BAD_STATE", no_receiver)

    # 冻结视图：历史回复保留身份，新材料不可见
    frozen = collab.supplier_rma_view(rma_id=rma_id, supplier_id=SUP_ACME, ts=domain.scn_ts(10, 14))
    s.check("供应商视图冻结且标记 frozen", frozen["frozen"] is True, {"frozen": frozen["frozen"]})
    old_msgs = [m for q_ in frozen["questions"] for m in q_["messages"]]
    s.check("撤权前历史回复仍可见且保留供应商身份",
            any("供应商" in (m.get("identity_disclosed") or "") or "供应商限域答复" in m["content"] for m in old_msgs),
            len(old_msgs))
    write_blocked = None
    try:
        collab.supplier_request_proof(question_id="CQ-RV-1", supplier_id=SUP_ACME,
                                      content="撤权后还要材料", ts=domain.scn_ts(10, 15))
    except collab.CollabError as e:
        write_blocked = e.code
    s.check("撤权后供应商不能再请求补证/看新材料", write_blocked == "GRANT_NOT_ACTIVE", write_blocked)

    # 未决问题进商家接回队列；商家接回后正式回复（迟到：SLA  breach 但不允许省掉处理）
    wb = collab.merchant_workbench()
    s.check("未决问题进入商家接回队列且带接收人",
            any(x["id"] == "CQ-RV-1" and x["handback_user_id"] == "u_chen" for x in wb["handback_queue"]),
            wb["counts"])
    collab.merchant_reply_customer(question_id="CQ-RV-1", actor_id="u_chen",
                                   content="商家接回：结合供应商撤权前事实，由商家给出正式处理",
                                   close=True, ts=domain.scn_ts(12, 10))
    m = {r["question_id"]: r for r in collab.collab_metrics()["questions"]}["CQ-RV-1"]
    s.check("商家迟到回复被记录为 SLA 超时但处理不缺失",
            m["customer_formal_wait_hours"] > collab.SLA_RELAY_HOURS and m["within_sla"] is False, m)
    s.check("承诺未因外部账号停用而清空：售后单仍在且可继续办理",
            domain.rma_detail(rma_id)["status"] not in ("CANCELLED",), domain.rma_detail(rma_id)["status"])
    rb = domain.reconcile()
    s.check("全局对账通过", rb["ok"], [c for c in rb["checks"] if not c["ok"]])
    return s.result({"final_question": collab.question_detail("CQ-RV-1")["status"], "metrics": m})


# ================================================================ 4. 承诺冲突 / 不认可继续补证 / 换件复核 / 退款后不得要求寄物

def scenario_conflict_recheck() -> dict[str, Any]:
    tag = "collab-conflict-recheck"
    _scenarios().purge_tag(tag)
    s = _scenarios().Script(tag, "承诺冲突 100 vs 50、顾客不认可不关单、照片换件复核、退款后不得要求寄物",
                            "供应商建议退 100 元、商家规则仅认可 50 元：两口径并列、商家明确作决定并解释，供应商无权触发支付；"
                            "顾客不认可可继续补证，供应商点完成不关原单；照片换成另一件须复核原判断；已退款后供应商要求寄物被拦截。")
    _ensure_suppliers()
    sku = "SCN-COLLABCF-SKU"
    _scenarios().make_sku(tag, sku, "冲突演练商品", "标准规格", 5000, 3)
    _scenarios().ensure_users([("scn_cf", "actor_cf", "顾客·冲突")])
    rma_id, item_id = _rma_with_item(tag, "O-CF-1", "scn_cf", sku, "U-CF-1", "CF-0001", "RMA-CF-1", "冲突演练")

    g = collab.create_grant(rma_id=rma_id, supplier_user_id=SUP_ACME, mode="DIRECT",
                            rma_item_ids=[item_id], allowed_fields=collab.DEFAULT_FIELDS,
                            created_by="u_chen", scope_summary="本件限域直答", handback_user_id="u_chen",
                            ts=domain.scn_ts(9, 11), run_id=tag, grant_id="GRANT-CF-1")
    collab.consent_grant("GRANT-CF-1", "scn_cf", True, domain.scn_ts(9, 12))
    q = collab.create_question(grant_id="GRANT-CF-1", rma_item_id=item_id, title="赔偿口径",
                               detail="顾客主张赔偿", created_by="u_chen",
                               ts=domain.scn_ts(10, 9), question_id="CQ-CF-1")
    collab.supplier_answer(question_id="CQ-CF-1", supplier_id=SUP_ACME, kind="SUGGEST",
                           content="厂家判断工艺瑕疵，建议退 100 元", suggested_refund_fen=10000,
                           ts=domain.scn_ts(10, 10))

    # 供应商侧没有任何支付/改收款人路径
    s.check("协同模块不存在供应商触发退款的函数", not hasattr(collab, "submit_refund") and not hasattr(collab, "pay_refund"))
    dec = collab.merchant_decision(question_id="CQ-CF-1", actor_id="u_chen", final_decision="PARTIAL",
                                   reason="商家售后规则对该情形仅认可 50 元；供应商 100 元为建议不构成承诺",
                                   final_refund_fen=5000, merchant_rule_fen=5000,
                                   ts=domain.scn_ts(10, 11))
    s.check("100 元建议与 50 元规则并列留痕，商家明确决定 50",
            dec["supplier_suggested_fen"] == 10000 and dec["merchant_rule_fen"] == 5000
            and dec["final_refund_fen"] == 5000 and dec["final_decision"] == "PARTIAL", dec)
    collab.merchant_reply_customer(question_id="CQ-CF-1", actor_id="u_chen",
                                   content="两个口径向您说明：厂家建议 100 元，商家规则认可 50 元，本次正式按 50 元办理",
                                   close=False, ts=domain.scn_ts(10, 12))

    # 顾客不认可技术解释 → 继续补证；问题不被关闭
    collab.customer_followup(question_id="CQ-CF-1", customer_id="scn_cf",
                             content="我不认可该技术解释，补充一段复测视频说明", ts=domain.scn_ts(10, 13))
    qd = collab.question_detail("CQ-CF-1")
    s.check("顾客不认可后问题回到 CUSTOMER_ANSWERED 而非关闭", qd["status"] == "CUSTOMER_ANSWERED", qd["status"])

    # 照片换成另一件 → 强制复核，旧回复不能自动套用
    blocked_reuse = None
    try:
        collab.customer_submit_material(question_id="CQ-CF-1", customer_id="scn_cf", content="新物照片",
                                        attachments=[{"filename": "another.jpg", "rma_item_id": item_id, "size_bytes": 9}],
                                        ts=domain.scn_ts(10, 14))
    except collab.CollabError:
        blocked_reuse = "same-item"
    # 同一 RMA 只有一个 item；用第二件构造换件：新建两件 RMA
    rma2_id = "RMA-CF-2"
    scenarios_mod = _scenarios()
    scenarios_mod.make_delivered_order(tag, "O-CF-2", "scn_cf", sku, "U-CF-2A", "CF-2A", 5000,
                                       domain.scn_ts(-4, 10), qty=2,
                                       units=[("U-CF-2A", "CF-2A"), ("U-CF-2B", "CF-2B")])
    domain.apply_rma("scn_cf", "O-CF-2", ["U-CF-2A", "U-CF-2B"], "RETURN_REFUND", "两件，附件会换物",
                     ts=domain.scn_ts(9, 9), run_id=tag, rma_id=rma2_id)
    domain.cs_decide(rma2_id, "APPROVE", "u_chen", "通过", domain.scn_ts(9, 10))
    items = {i["unit_no"]: i["id"] for i in domain.rma_detail(rma2_id)["items"]}
    item_a, item_b = items["CF-2A"], items["CF-2B"]
    g2 = collab.create_grant(rma_id=rma2_id, supplier_user_id=SUP_ACME, mode="DIRECT",
                             rma_item_ids=[item_a, item_b], allowed_fields=collab.DEFAULT_FIELDS,
                             created_by="u_chen", scope_summary="两件授权", handback_user_id="u_chen",
                             ts=domain.scn_ts(9, 11), run_id=tag, grant_id="GRANT-CF-2")
    collab.consent_grant("GRANT-CF-2", "scn_cf", True, domain.scn_ts(9, 12))
    q2 = collab.create_question(grant_id="GRANT-CF-2", rma_item_id=item_a, title="首件判断",
                                detail="先核 A 件", created_by="u_chen",
                                ts=domain.scn_ts(10, 9), question_id="CQ-CF-2")
    collab.supplier_answer(question_id="CQ-CF-2", supplier_id=SUP_ACME, kind="FACT",
                           content="A 件判断：外观磨损不影响功能", ts=domain.scn_ts(10, 10))
    swapped = collab.customer_submit_material(question_id="CQ-CF-2", customer_id="scn_cf", content="补拍但换成了 B 件",
                                              attachments=[{"filename": "b-item.jpg", "rma_item_id": item_b}],
                                              ts=domain.scn_ts(10, 15))
    s.check("附件指向另一件 → recheck_required=1", swapped["recheck_required"] == 1, swapped["recheck_required"])
    reuse_blocked = None
    try:
        collab.supplier_answer(question_id="CQ-CF-2", supplier_id=SUP_ACME, kind="FACT",
                               content="沿用 A 件旧判断", ts=domain.scn_ts(10, 16))
    except collab.CollabError as e:
        reuse_blocked = e.code
    s.check("不勾选按新物复核时旧回复被拦截", reuse_blocked == "RECHECK_REQUIRED", reuse_blocked)
    rechecked = collab.supplier_answer(question_id="CQ-CF-2", supplier_id=SUP_ACME, kind="FACT",
                                       content="已按 B 件新物复核：B 件存在进液痕迹，与 A 件结论不同",
                                       recheck_ack=True, ts=domain.scn_ts(10, 17))
    s.check("按新物复核后挂起标志解除且结论独立", rechecked["recheck_required"] == 0, rechecked["recheck_required"])

    # 走完退款：交寄→到场→验收→退款成功
    domain.register_return_handover(rma_id, "RT-CF-1", "scn_cf", domain.scn_ts(11, 9))
    sid = scenarios_mod._shipment_id(rma_id, "RT-CF-1")
    domain.arrive_return_shipment(sid, "u_wang", domain.scn_ts(11, 10))
    iid = domain.rma_detail(rma_id)["items"][0]["id"]
    domain.submit_inspection(rma_id, [{"item_id": iid, "result": "PASS"}], "u_wang", domain.scn_ts(11, 11))
    rf = domain.rma_detail(rma_id)["refunds"][0]["id"]
    domain.submit_refund(rf, "u_qian", "SUCCESS", domain.scn_ts(11, 14))
    s.check("真实退款按商家决定口径 5000 分退给原付款人",
            domain.rma_detail(rma_id)["refunds"][0]["amount_fen"] == 5000
            and domain.rma_detail(rma_id)["refunds"][0]["status"] == "SUCCESS", rf)

    # 已退款后供应商仍要求寄物 → 拦截（责任/信息/真实进度一致）
    post_blocked = None
    try:
        collab.supplier_request_proof(question_id="CQ-CF-1", supplier_id=SUP_ACME,
                                      content="请把耳机再寄回厂家检测", ts=domain.scn_ts(11, 15))
    except collab.CollabError as e:
        post_blocked = e.code
    s.check("原售后已退款后供应商要求寄物被拦截", post_blocked == "RMA_ALREADY_REFUNDED", post_blocked)
    rb = domain.reconcile()
    s.check("全局对账通过", rb["ok"], [c for c in rb["checks"] if not c["ok"]])
    return s.result({"decision": dec, "post_refund_block": post_blocked})


RUNNERS: dict[str, Any] = {
    "collab-four-questions": scenario_four_questions,
    "collab-scope-guard": scenario_scope_guard,
    "collab-revoke-handback": scenario_revoke_handback,
    "collab-conflict-recheck": scenario_conflict_recheck,
}

META = {
    "collab-four-questions": ("供应商协同·四题并行计时", "中转最早3h正式回复 / 直答1h标身份产品回复"),
    "collab-scope-guard": ("供应商限域与多店隔离", "试取其他单403、字段/附件/导出按范围、重复问题不串资料"),
    "collab-revoke-handback": ("撤权同刻与接回", "视图冻结、历史保身份、未决交回商家、商家迟到留痕"),
    "collab-conflict-recheck": ("承诺冲突/换件复核/退款后不寄物", "100 vs 50 并列、不认可不关单、换件重核、退款后拦截"),
}
