#!/usr/bin/env python3
"""对正在运行的服务做端到端验证：静态 SPA、账号登录、全部演练剧本 API、
角色协作流程（顾客补证申请→客服批准预留→交寄→到场→验收→补发→妥投）以及供应商限域协同全链路。

用法：
    cd backend
    .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000   # 另开终端
    .venv/bin/python scripts/verify_e2e.py
"""
import re
import sys

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
PW = "demo123"
ACCOUNTS = {
    "lin": "customer", "he": "customer", "cs01": "cs", "wh01": "warehouse",
    "wh02": "warehouse", "fin01": "finance", "dp01": "dispatch",
    "sup01": "supplier", "sup02": "supplier", "sup03": "supplier", "admin": "admin",
}
failures: list[str] = []


def check(name: str, ok: bool, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail if not ok else ''}")
    if not ok:
        failures.append(f"{name}: {detail}")


def login(c: httpx.Client, username: str) -> str:
    r = c.post(f"{BASE}/api/auth/login", json={"username": username, "password": PW})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def main() -> int:
    with httpx.Client(timeout=60) as c:
        # 1. 健康检查
        r = c.get(f"{BASE}/api/health")
        check("health", r.status_code == 200 and r.json()["ok"] is True, r.text)

        # 2. 前端静态托管与 SPA 深链接回退
        r = c.get(f"{BASE}/")
        check("GET / 返回 SPA index.html", r.status_code == 200 and 'id="root"' in r.text, f"{r.status_code}")
        m = re.search(r'src="(/assets/[^"]+\.js)"', r.text)
        check("index.html 引用构建 JS", bool(m), r.text[:200])
        if m:
            rj = c.get(f"{BASE}{m.group(1)}")
            check("构建资源 /assets/*.js 可访问", rj.status_code == 200 and len(rj.content) > 50000,
                  f"{rj.status_code} len={len(rj.content)}")
        r = c.get(f"{BASE}/drill")
        check("深链接 /drill 回退 index.html", r.status_code == 200 and 'id="root"' in r.text, str(r.status_code))
        r = c.get(f"{BASE}/cs")
        check("深链接 /cs 回退 index.html", r.status_code == 200 and 'id="root"' in r.text, str(r.status_code))
        r = c.get(f"{BASE}/collab")
        check("深链接 /collab 回退 index.html", r.status_code == 200 and 'id="root"' in r.text, str(r.status_code))

        # 3. 全部演示账号可登录且角色正确
        for username, role in ACCOUNTS.items():
            r = c.post(f"{BASE}/api/auth/login", json={"username": username, "password": PW})
            ok = r.status_code == 200 and r.json()["user"]["role"] == role
            check(f"账号 {username} 登录角色 {role}", ok, r.text[:200])
        r = c.post(f"{BASE}/api/auth/login", json={"username": "lin", "password": "wrong"})
        check("错误密码 401", r.status_code == 401, str(r.status_code))
        r = c.get(f"{BASE}/api/rmas")
        check("无令牌访问受保护 API 返回 401", r.status_code == 401, str(r.status_code))

        admin = auth(login(c, "admin"))

        # 4. 通过 HTTP 运行全部演练剧本
        r = c.post(f"{BASE}/api/drill/run-all", headers=admin)
        check("run-all 200", r.status_code == 200, r.text[:300])
        summaries = r.json().get("summaries", [])
        check("14 个剧本全部运行", len(summaries) == 14, f"n={len(summaries)}")
        for s in summaries:
            check(f"剧本通过 {s['key']} ({s['checks_passed']}/{s['checks_total']})", s["ok"], s.get("error") or "")

        # 5. 经典五日样例最终状态（经 HTTP 再跑一次，验证响应序列化）
        r = c.post(f"{BASE}/api/drill/run/canonical-five-days", headers=admin)
        body = r.json()
        f = body.get("final", {})
        check("五日样例 A 完成补发", f.get("rma_A") == "COMPLETED", str(f))
        check("五日样例 B 撤销", f.get("rma_B") == "CANCELLED", str(f))
        check("五日样例 C/D 均交付", f.get("order_C") == "DELIVERED" and f.get("order_D") == "DELIVERED", str(f))
        check("五日样例最终库存 1/0/1", f.get("inventory") == {"on_hand": 1, "reserved": 0, "quarantine": 1, "available": 1}, str(f.get("inventory")))

        # 6. 真实 HTTP 角色协作：lin 对未知交付日期订单补证申请换货
        lin = auth(login(c, "lin"))
        cs = auth(login(c, "cs01"))
        wh = auth(login(c, "wh01"))
        dp = auth(login(c, "dp01"))

        r = c.post(f"{BASE}/api/rmas", headers=lin, json={
            "order_id": "O-SEED-004", "unit_ids": ["U-L-SEED-004-1"], "type": "EXCHANGE"})
        check("未知交付日期无补证被 400 PROOF_REQUIRED",
              r.status_code == 400 and r.json().get("code") == "PROOF_REQUIRED", r.text[:200])

        r = c.post(f"{BASE}/api/rmas", headers=lin, json={
            "order_id": "O-SEED-004", "unit_ids": ["U-L-SEED-004-1"], "type": "EXCHANGE",
            "proof_text": "HTTP 验证补证：顺丰 SF-HTTP-004 于 2026-11-17 签收"})
        check("带补证申请成功", r.status_code == 200, r.text[:300])
        rid = r.json()["id"]
        item_id = r.json()["items"][0]["id"]

        r = c.post(f"{BASE}/api/rmas/{rid}/cs-decision", headers=lin, json={"decision": "APPROVE"})
        check("顾客调用客服端点被 403", r.status_code == 403, str(r.status_code))

        r = c.post(f"{BASE}/api/rmas/{rid}/cs-decision", headers=cs,
                   json={"decision": "APPROVE", "note": "HTTP 验证：补证有效，同款规格"})
        check("客服批准并预留", r.status_code == 200 and r.json()["reservations"][0]["status"] == "ACTIVE", r.text[:300])

        r = c.post(f"{BASE}/api/rmas/{rid}/return-handover", headers=lin, json={"tracking_no": "RT-HTTP-004"})
        check("顾客登记交寄", r.status_code == 200, r.text[:200])
        sid = r.json()["id"]

        r = c.post(f"{BASE}/api/sim/return-shipments/{sid}/arrive", headers=wh)
        check("仓管登记到场", r.status_code == 200, r.text[:200])

        r = c.post(f"{BASE}/api/rmas/{rid}/inspect", headers=wh,
                   json={"results": [{"item_id": item_id, "result": "PASS", "note": "HTTP 验证合格"}]})
        check("逐件验收合格 → REPLACEMENT_READY", r.status_code == 200 and r.json()["status"] == "REPLACEMENT_READY", r.text[:300])

        r = c.post(f"{BASE}/api/rmas/{rid}/ship-replacement", headers=dp, json={"tracking_no": "SF-HTTP-OUT-004"})
        check("补发岗真实发货", r.status_code == 200, r.text[:200])
        out_sid = r.json()["id"]
        r = c.post(f"{BASE}/api/sim/shipments/{out_sid}/deliver", headers=dp)
        check("承运妥投", r.status_code == 200, r.text[:200])

        r = c.get(f"{BASE}/api/rmas/{rid}", headers=lin)
        check("换货单最终 COMPLETED 且预留 CONSUMED",
              r.json()["status"] == "COMPLETED" and r.json()["reservations"][0]["status"] == "CONSUMED",
              r.text[:300])

        # 7. 供应商协同：限域授权、中转/直答、越权拦截、撤权冻结、换件复核、冲突决定
        lin2 = auth(login(c, "lin"))
        cs2 = auth(login(c, "cs01"))
        sup1 = auth(login(c, "sup01"))   # u_sup_acme
        sup3 = auth(login(c, "sup03"))   # 无授权供应商

        # 供应商通用端点全部 403
        r = c.get(f"{BASE}/api/rmas", headers=sup1)
        check("供应商访问通用 /api/rmas 被 403", r.status_code == 403, str(r.status_code))
        r = c.get(f"{BASE}/api/ops/reconcile", headers=sup1)
        check("供应商访问运营对账被 403", r.status_code == 403, str(r.status_code))

        # lin 对 O-SEED-002（键盘）建售后单作为协同载体
        r = c.post(f"{BASE}/api/rmas", headers=lin2, json={
            "order_id": "O-SEED-002", "unit_ids": ["U-L-SEED-002-1"],
            "type": "RETURN_REFUND", "reason": "键盘装不上/轴体异常，需厂家协同"})
        check("协同载体售后单创建", r.status_code == 200, r.text[:200])
        crma = r.json()["id"]
        citem = r.json()["items"][0]["id"]

        # 付款证据字段硬禁止
        r = c.post(f"{BASE}/api/collab/grants", headers=cs2, json={
            "rma_id": crma, "supplier_user_id": "u_sup_acme", "mode": "RELAY",
            "rma_item_ids": [citem], "allowed_fields": ["symptom", "payment_no"],
            "scope_summary": "x", "handback_user_id": "u_chen"})
        check("付款证据字段授权被 400 FIELD_FORBIDDEN",
              r.status_code == 400 and r.json().get("code") == "FIELD_FORBIDDEN", r.text[:200])

        r = c.post(f"{BASE}/api/collab/grants", headers=cs2, json={
            "rma_id": crma, "supplier_user_id": "u_sup_acme", "mode": "RELAY",
            "rma_item_ids": [citem], "allowed_fields": ["symptom", "item_spec", "inspect", "attachments"],
            "scope_summary": "仅本单键盘件的现象/规格/验收/附件", "handback_user_id": "u_chen"})
        check("商家发起 RELAY 授权", r.status_code == 200 and r.json()["status"] == "PENDING_CONSENT", r.text[:200])
        gid = r.json()["id"]

        # 同意前供应商看不到
        r = c.get(f"{BASE}/api/collab/supplier/rmas/{crma}", headers=sup1)
        check("顾客同意前供应商视图 403", r.status_code == 403 and r.json().get("code") == "GRANT_NOT_ACTIVE", r.text[:200])

        r = c.post(f"{BASE}/api/collab/grants/{gid}/consent", headers=lin2, json={"agree": True})
        check("顾客同意授权", r.status_code == 200 and r.json()["status"] == "ACTIVE", r.text[:200])

        # 建题；未转交供应商不可答
        r = c.post(f"{BASE}/api/collab/questions", headers=cs2, json={
            "grant_id": gid, "rma_item_id": citem, "title": "键盘为何装不上", "detail": "顾客反馈轴体卡滞"})
        check("商家建题", r.status_code == 200, r.text[:200])
        qid = r.json()["id"]
        r = c.post(f"{BASE}/api/collab/questions/{qid}/supplier-answer", headers=sup1,
                   json={"kind": "FACT", "content": "抢答"})
        check("未转交供应商作答被 409 NOT_FORWARDED",
              r.status_code == 409 and r.json().get("code") == "NOT_FORWARDED", r.text[:200])

        r = c.post(f"{BASE}/api/collab/questions/{qid}/forward", headers=cs2)
        check("商家正式转交", r.status_code == 200, r.text[:200])
        r = c.post(f"{BASE}/api/collab/questions/{qid}/supplier-answer", headers=sup1,
                   json={"kind": "SUGGEST", "content": "厂家判断工艺瑕疵，建议退100元", "suggested_refund_fen": 10000})
        check("供应商答复建议100元（仅建议）", r.status_code == 200, r.text[:200])

        # 冲突 100 vs 50
        r = c.post(f"{BASE}/api/collab/questions/{qid}/merchant-decision", headers=cs2, json={
            "final_decision": "PARTIAL", "reason": "商家规则仅认可50元",
            "merchant_rule_fen": 5000, "final_refund_fen": 5000})
        check("商家并列两口径并决定50元",
              r.status_code == 200 and r.json()["supplier_suggested_fen"] == 10000
              and r.json()["merchant_rule_fen"] == 5000, r.text[:200])
        r = c.post(f"{BASE}/api/collab/questions/{qid}/merchant-reply", headers=cs2,
                   json={"content": "两口径说明后正式按50元办理", "close": True})
        check("商家复核后正式回复并关闭", r.status_code == 200 and r.json()["status"] == "CLOSED", r.text[:200])

        # 外厂试取被 403；导出越权 403
        r = c.get(f"{BASE}/api/collab/supplier/rmas/{crma}", headers=sup3)
        check("无授权供应商试取被 403", r.status_code == 403 and r.json().get("code") == "GRANT_SCOPE_VIOLATION", r.text[:200])
        r = c.get(f"{BASE}/api/collab/grants/{gid}/export", headers=sup3)
        check("无授权供应商导出被 403", r.status_code == 403, str(r.status_code))
        # 授权供应商限域视图无付款/地址字段
        r = c.get(f"{BASE}/api/collab/supplier/rmas/{crma}", headers=sup1)
        check("限域视图屏蔽付款/地址且仅授权件",
              r.status_code == 200 and "payment_no" in r.json()["redacted_fields"]
              and "shipping_address" not in r.json() and len(r.json()["items"]) == 1, r.text[:200])

        # 供应商私改收款人/触发支付无路径（财务端点 403）
        r = c.post(f"{BASE}/api/finance/refunds/RF-X/submit", headers=sup1, json={"pay_mode": "SUCCESS"})
        check("供应商无法触发任何退款/改收款人（403）", r.status_code == 403, str(r.status_code))

        # 撤权：冻结、供应商再写 403、未决交回商家
        r = c.post(f"{BASE}/api/collab/grants/{gid}/revoke", headers=cs2,
                   json={"reason": "合同终止", "handback_user_id": "u_chen"})
        check("商家撤权并指定接收人", r.status_code == 200 and r.json()["status"] == "REVOKED", r.text[:200])
        r = c.post(f"{BASE}/api/collab/questions/{qid}/supplier-answer", headers=sup1,
                   json={"kind": "FACT", "content": "撤权后答"})
        check("撤权后供应商写入被 403", r.status_code == 403 and r.json().get("code") == "GRANT_NOT_ACTIVE", r.text[:200])
        r = c.get(f"{BASE}/api/collab/merchant/workbench", headers=cs2)
        check("商家协同工作台可查接回/复核队列", r.status_code == 200 and "handback_queue" in r.json(), r.text[:200])
        r = c.get(f"{BASE}/api/collab/metrics", headers=cs2)
        check("协同计时/转述/披露统计可查", r.status_code == 200 and r.json()["totals"]["questions"] >= 1, r.text[:200])
        r = c.get(f"{BASE}/api/collab/access-logs", headers=cs2)
        check("越权访问审计留痕（含拒绝记录）",
              r.status_code == 200 and any(not x["granted"] for x in r.json()), r.text[:200])

        # 8. 对账
        r = c.get(f"{BASE}/api/ops/reconcile", headers=admin)
        rep = r.json()
        check("全局对账通过", rep.get("ok") is True,
              str([x for x in rep.get("checks", []) if not x["ok"]])[:500])

    print("\n" + ("=" * 60))
    if failures:
        print(f"VERIFY_FAILED: {len(failures)} 项失败")
        for f in failures:
            print(" -", f)
        return 1
    print("VERIFY_OK: HTTP 端到端验证全部通过（静态托管/鉴权/14 剧本/角色流程/供应商限域协同/对账）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
