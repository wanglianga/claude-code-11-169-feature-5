"""FastAPI HTTP 层端到端冒烟：登录鉴权、顾客换货全流程、退款全流程、演练端点。"""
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


def test_health_login_and_auth_guard(client):
    assert client.get("/api/health").json()["ok"] is True
    assert client.post("/api/auth/login", json={"username": "lin", "password": "bad"}).status_code == 401
    t = _token(client, "lin")
    me = client.get("/api/auth/me", headers=_h(t)).json()
    assert me["role"] == "customer" and me["name"] == "林晓"
    assert client.get("/api/rmas").status_code == 401
    accounts = client.get("/api/meta/demo-accounts").json()["accounts"]
    assert {a["username"] for a in accounts} >= {"lin", "cs01", "wh01", "wh02", "fin01", "dp01", "admin"}


def test_api_exchange_flow_with_proof_and_role_separation(client):
    lin = _token(client, "lin")
    cs = _token(client, "cs01")
    wh = _token(client, "wh01")
    dp = _token(client, "dp01")

    # O-SEED-004 交付日期未知且无补证 -> 必须补证，禁止用下单日顶替
    r = client.post("/api/rmas", headers=_h(lin), json={
        "order_id": "O-SEED-004", "unit_ids": ["U-L-SEED-004-1"], "type": "EXCHANGE"})
    assert r.status_code == 400 and r.json()["code"] == "PROOF_REQUIRED", r.text

    r = client.post("/api/rmas", headers=_h(lin), json={
        "order_id": "O-SEED-004", "unit_ids": ["U-L-SEED-004-1"], "type": "EXCHANGE",
        "proof_text": "顺丰签收单号 SF-SEED-004，顾客于 2026-11-17 签收（补证）"})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    item_id = r.json()["items"][0]["id"]

    # 顾客不能行使客服职权
    assert client.post(f"/api/rmas/{rid}/cs-decision", headers=_h(lin),
                       json={"decision": "APPROVE"}).status_code == 403
    # 客服批准 → 协议一在同事务预留 P-EP-X1-WHT
    r = client.post(f"/api/rmas/{rid}/cs-decision", headers=_h(cs),
                    json={"decision": "APPROVE", "note": "补证有效，同款同规格"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "AWAIT_RETURN"
    assert r.json()["reservations"][0]["status"] == "ACTIVE"

    r = client.post(f"/api/rmas/{rid}/return-handover", headers=_h(lin),
                    json={"tracking_no": "RT-API-004"})
    assert r.status_code == 200
    return_sid = r.json()["id"]

    assert client.post(f"/api/sim/return-shipments/{return_sid}/arrive", headers=_h(wh)).status_code == 200
    r = client.post(f"/api/rmas/{rid}/inspect", headers=_h(wh),
                    json={"results": [{"item_id": item_id, "result": "PASS"}]})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "REPLACEMENT_READY"

    # 仓管不能办理补发（角色分离）
    assert client.post(f"/api/rmas/{rid}/ship-replacement", headers=_h(wh),
                       json={"tracking_no": "SF-API-OUT-004"}).status_code == 403
    r = client.post(f"/api/rmas/{rid}/ship-replacement", headers=_h(dp),
                    json={"tracking_no": "SF-API-OUT-004"})
    assert r.status_code == 200, r.text
    out_sid = r.json()["id"]
    assert client.post(f"/api/sim/shipments/{out_sid}/deliver", headers=_h(dp)).status_code == 200

    detail = client.get(f"/api/rmas/{rid}", headers=_h(lin)).json()
    assert detail["status"] == "COMPLETED"
    assert detail["reservations"][0]["status"] == "CONSUMED"

    rep = client.get("/api/ops/reconcile", headers=_h(lin)).json()
    assert rep["ok"], [c for c in rep["checks"] if not c["ok"]]


def test_api_return_refund_flow(client):
    lin = _token(client, "lin")
    cs = _token(client, "cs01")
    wh = _token(client, "wh01")
    fin = _token(client, "fin01")

    r = client.post("/api/rmas", headers=_h(lin), json={
        "order_id": "O-SEED-002", "unit_ids": ["U-L-SEED-002-1"], "type": "RETURN_REFUND",
        "reason": "键盘轴体故障"})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    item_id = r.json()["items"][0]["id"]
    assert client.post(f"/api/rmas/{rid}/cs-decision", headers=_h(cs),
                       json={"decision": "APPROVE"}).status_code == 200
    r = client.post(f"/api/rmas/{rid}/return-handover", headers=_h(lin), json={})
    assert r.status_code == 200
    return_sid = r.json()["id"]
    client.post(f"/api/sim/return-shipments/{return_sid}/arrive", headers=_h(wh))
    r = client.post(f"/api/rmas/{rid}/inspect", headers=_h(wh),
                    json={"results": [{"item_id": item_id, "result": "PASS"}]})
    assert r.status_code == 200
    detail = client.get(f"/api/rmas/{rid}", headers=_h(fin)).json()
    rf_id = detail["refunds"][0]["id"]
    assert detail["refunds"][0]["amount_fen"] == 25900  # K87 青轴实付单价

    r = client.post(f"/api/finance/refunds/{rf_id}/submit", headers=_h(fin),
                    json={"pay_mode": "SUCCESS"})
    assert r.status_code == 200, r.text
    assert r.json()["refund"]["status"] == "SUCCESS"
    final = client.get(f"/api/rmas/{rid}", headers=_h(lin)).json()
    assert final["status"] == "COMPLETED"

    # 财务列表能看到退款
    refunds = client.get("/api/finance/refunds", headers=_h(fin)).json()
    assert any(x["id"] == rf_id and x["status"] == "SUCCESS" for x in refunds)


def test_api_drill_run_endpoint(client):
    admin = _token(client, "admin")
    r = client.post("/api/drill/run/canonical-five-days", headers=_h(admin))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert all(c["ok"] for c in body["checks"])
    w = client.get("/api/drill/whatif/protocol-b", headers=_h(admin)).json()
    assert w["protocol"] == "AFTER_ACCEPTANCE_RESERVE_V2"
    meta = client.get("/api/meta/protocol", headers=_h(admin)).json()
    assert meta["implemented"] == "APPROVE_RESERVE_V1"
