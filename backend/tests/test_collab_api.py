"""供应商协同 HTTP 层测试：限域鉴权、RELAY/DIRECT 全流程、越权 403、撤权冻结、换件复核。

更细的领域规则（100 vs 50 冲突、退款后寄物拦截、同刻竞争、多店隔离、计时 SLA）由
collab_scenarios 的 4 个剧本（42 项断言）覆盖，并通过 test_scenarios.test_all_scenarios_pass 统跑。
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _token(client: TestClient, username: str, password: str = "demo123") -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_supplier_accounts_exist_and_generic_endpoints_blocked(client):
    accounts = client.get("/api/meta/demo-accounts").json()["accounts"]
    assert {a["username"] for a in accounts} >= {"sup01", "sup02", "sup03"}
    sup = _token(client, "sup01")
    # 供应商只有 /api/collab 限域入口，通用列表/运营/财务端点一律 403
    for path in ["/api/rmas", "/api/orders", "/api/catalog/skus", "/api/finance/refunds",
                 "/api/ops/reconcile", "/api/ops/inventory", "/api/workbench", "/api/adjustments"]:
        r = client.get(path, headers=_h(sup))
        assert r.status_code == 403, (path, r.status_code)
    # 供应商不能运行演练剧本
    assert client.post("/api/drill/run-all", headers=_h(sup)).status_code == 403
    # 供应商不能行使客服/财务职权
    assert client.post("/api/rmas/RMA-X/cs-decision", headers=_h(sup),
                       json={"decision": "APPROVE"}).status_code == 403


def test_collab_full_relay_direct_flow_with_scope_and_revoke(client):
    lin, cs, sup1, sup3 = (_token(client, u) for u in ("lin", "cs01", "sup01", "sup03"))

    # lin 用 O-SEED-001 的两个具体件发起售后
    r = client.post("/api/rmas", headers=_h(lin), json={
        "order_id": "O-SEED-001", "unit_ids": ["U-L-SEED-001-1", "U-L-SEED-001-2"],
        "type": "RETURN_REFUND", "reason": "耳机协同排查"})
    assert r.status_code == 200, r.text
    rma_id = r.json()["id"]
    item1, item2 = (r.json()["items"][0]["id"], r.json()["items"][1]["id"])

    # 1) 商家发起 RELAY 授权（按单/按件/按字段）
    r = client.post("/api/collab/grants", headers=_h(cs), json={
        "rma_id": rma_id, "supplier_user_id": "u_sup_acme", "mode": "RELAY",
        "rma_item_ids": [item1, item2],
        "allowed_fields": ["symptom", "item_spec", "inspect", "attachments"],
        "scope_summary": "仅本单两件耳机的现象/规格/验收/附件", "handback_user_id": "u_chen"})
    assert r.status_code == 200, r.text
    grant_relay = r.json()["id"]
    assert r.json()["status"] == "PENDING_CONSENT"

    # 私密付款证据字段硬性禁止
    r = client.post("/api/collab/grants", headers=_h(cs), json={
        "rma_id": rma_id, "supplier_user_id": "u_sup_acme", "mode": "DIRECT",
        "rma_item_ids": [item1], "allowed_fields": ["symptom", "payment_no"],
        "scope_summary": "x", "handback_user_id": "u_chen"})
    assert r.status_code == 400 and r.json()["code"] == "FIELD_FORBIDDEN"

    # 顾客未同意前供应商看不到任何资料
    r = client.get(f"/api/collab/supplier/rmas/{rma_id}", headers=_h(sup1))
    assert r.status_code == 403 and r.json()["code"] == "GRANT_NOT_ACTIVE"

    # 2) 顾客同意授权
    r = client.post(f"/api/collab/grants/{grant_relay}/consent", headers=_h(lin), json={"agree": True})
    assert r.status_code == 200 and r.json()["status"] == "ACTIVE"

    # 3) 商家建题；未转交前供应商工作台看不到、作答被拒
    r = client.post("/api/collab/questions", headers=_h(cs), json={
        "grant_id": grant_relay, "rma_item_id": item1, "title": "蓝牙为何连不上", "detail": "配对失败"})
    assert r.status_code == 200
    q_relay = r.json()["id"]
    listed = client.get("/api/collab/supplier/questions", headers=_h(sup1)).json()
    assert all(q["id"] != q_relay for q in listed)
    r = client.post(f"/api/collab/questions/{q_relay}/supplier-answer", headers=_h(sup1),
                    json={"kind": "FACT", "content": "抢先答"})
    assert r.status_code == 409 and r.json()["code"] == "NOT_FORWARDED"

    # 4) 商家转交 → 供应商作答（建议退 100 元，仅建议）
    assert client.post(f"/api/collab/questions/{q_relay}/forward", headers=_h(cs)).status_code == 200
    r = client.post(f"/api/collab/questions/{q_relay}/supplier-answer", headers=_h(sup1),
                    json={"kind": "SUGGEST", "content": "厂家判断工艺瑕疵，建议退100元",
                          "suggested_refund_fen": 10000})
    assert r.status_code == 200
    # 中转答复未对顾客可见
    qd = client.get(f"/api/collab/questions/{q_relay}", headers=_h(cs)).json()
    assert all(not (m["direction"] == "TO_CUSTOMER") for m in qd["messages"])

    # 5) 承诺冲突：供应商 100 vs 商家规则 50，并列留痕、商家作决定
    r = client.post(f"/api/collab/questions/{q_relay}/merchant-decision", headers=_h(cs), json={
        "final_decision": "PARTIAL", "reason": "商家规则仅认可50元",
        "final_refund_fen": 5000, "merchant_rule_fen": 5000})
    assert r.status_code == 200
    dec = r.json()
    assert (dec["supplier_suggested_fen"], dec["merchant_rule_fen"], dec["final_refund_fen"]) == (10000, 5000, 5000)
    r = client.post(f"/api/collab/questions/{q_relay}/merchant-reply", headers=_h(cs),
                    json={"content": "两口径并列说明后，正式按50元办理", "close": True})
    assert r.status_code == 200 and r.json()["status"] == "CLOSED"

    # 6) DIRECT 授权：供应商直答且强制标明身份
    r = client.post("/api/collab/grants", headers=_h(cs), json={
        "rma_id": rma_id, "supplier_user_id": "u_sup_acme", "mode": "DIRECT",
        "rma_item_ids": [item2],
        "allowed_fields": ["symptom", "item_spec", "inspect", "attachments"],
        "scope_summary": "第二件限域直答", "handback_user_id": "u_chen"})
    grant_direct = r.json()["id"]
    client.post(f"/api/collab/grants/{grant_direct}/consent", headers=_h(lin), json={"agree": True})
    r = client.post("/api/collab/questions", headers=_h(cs), json={
        "grant_id": grant_direct, "rma_item_id": item2, "title": "右耳无声", "detail": "右单元无声"})
    q_direct = r.json()["id"]
    r = client.post(f"/api/collab/questions/{q_direct}/supplier-answer", headers=_h(sup1),
                    json={"kind": "FACT", "content": "振膜脱胶是常见原因"})
    assert r.status_code == 200
    to_customer = [m for m in r.json()["messages"] if m["direction"] == "TO_CUSTOMER"]
    assert to_customer and "无退换批准/退款承诺/支付权限" in to_customer[0]["identity_disclosed"]

    # 7) 换件附件 → 复核拦截 → 显式按新物复核
    r = client.post(f"/api/collab/questions/{q_direct}/customer-material", headers=_h(lin), json={
        "content": "补拍但换成了另一件",
        "attachments": [{"filename": "other-item.jpg", "rma_item_id": item1, "size_bytes": 1024}]})
    assert r.status_code == 200 and r.json()["recheck_required"] == 1
    r = client.post(f"/api/collab/questions/{q_direct}/supplier-answer", headers=_h(sup1),
                    json={"kind": "FACT", "content": "沿用旧判断"})
    assert r.status_code == 409 and r.json()["code"] == "RECHECK_REQUIRED"
    r = client.post(f"/api/collab/questions/{q_direct}/supplier-answer", headers=_h(sup1),
                    json={"kind": "FACT", "content": "已按新物复核，结论不同", "recheck_ack": True})
    assert r.status_code == 200 and r.json()["recheck_required"] == 0

    # 8) 限域视图：无地址/付款字段，只有授权件
    view = client.get(f"/api/collab/supplier/rmas/{rma_id}", headers=_h(sup1)).json()
    assert "payment_no" in view["redacted_fields"] and "shipping_address" not in view
    assert {i["id"] for i in view["items"]} <= {item1, item2}

    # 9) 外厂/无授权供应商试取 → 403 且留痕
    r = client.get(f"/api/collab/supplier/rmas/{rma_id}", headers=_h(sup3))
    assert r.status_code == 403 and r.json()["code"] == "GRANT_SCOPE_VIOLATION"
    r = client.get(f"/api/collab/grants/{grant_direct}/export", headers=_h(sup3))
    assert r.status_code == 403
    logs = client.get("/api/collab/access-logs", headers=_h(cs)).json()
    assert any(not l["granted"] for l in logs)

    # 10) 撤权：供应商冻结、不能再写；顾客也不能再向该授权提交材料
    r = client.post(f"/api/collab/grants/{grant_direct}/revoke", headers=_h(cs),
                    json={"reason": "合同终止", "handback_user_id": "u_chen"})
    assert r.status_code == 200 and r.json()["status"] == "REVOKED"
    r = client.post(f"/api/collab/questions/{q_direct}/supplier-answer", headers=_h(sup1),
                    json={"kind": "FACT", "content": "撤权后答"})
    assert r.status_code == 403 and r.json()["code"] == "GRANT_NOT_ACTIVE"
    r = client.post(f"/api/collab/questions/{q_direct}/customer-followup", headers=_h(lin),
                    json={"content": "还有问题"})
    assert r.status_code == 409 and r.json()["code"] == "GRANT_NOT_ACTIVE"
    frozen = client.get(f"/api/collab/supplier/rmas/{rma_id}", headers=_h(sup1)).json()
    direct_grant_view = next(g for g in frozen["grants"] if g["id"] == grant_direct)
    assert direct_grant_view["frozen"] is True and direct_grant_view["status"] == "REVOKED"
    # 撤权前的问题与历史回复仍保留（冻结可见、保其当时身份）；撤权后无法新增（上面两个 403/409 已验证）
    dq = next((q for q in frozen["questions"] if q["id"] == q_direct), None)
    assert dq is not None
    assert all(m["created_at"] <= direct_grant_view["revoked_at"] for m in dq["messages"])

    # 11) 计时与披露统计可查，且不包含预写结论
    metrics = client.get("/api/collab/metrics", headers=_h(cs)).json()
    qm = {q["question_id"]: q for q in metrics["questions"]}
    assert qm[q_relay]["relay_transfers"] == 1 and qm[q_direct]["relay_transfers"] == 0
    assert metrics["totals"]["attachments_total"] >= 1

    # 12) 供应商没有任何退款/改收款人端点可调（私改收款人无从发生）
    assert client.post(f"/api/finance/refunds/RF-X/submit", headers=_h(sup1),
                       json={"pay_mode": "SUCCESS"}).status_code == 403
