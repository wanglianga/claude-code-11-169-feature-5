"""全部演练剧本必须通过其内置断言（含并发竞争与对账）。"""
from app import scenarios


def test_all_scenarios_pass():
    failures = []
    for key in scenarios.SCENARIO_KEYS:
        r = scenarios.run(key)
        if not r.get("ok"):
            failures.append((key, r.get("error"), [c for c in r.get("checks", []) if not c["ok"]]))
    assert not failures, failures


def test_canonical_five_days_matches_prompt():
    r = scenarios.run("canonical-five-days")
    assert r["ok"], r.get("error")
    final = r["final"]
    # 协议一（批准即预留）下的题目期望路径
    assert final["rma_A"] == "COMPLETED"          # A 第3日实际补发
    assert final["rma_B"] == "CANCELLED"          # B 第2日撤销
    assert final["order_C"] == "DELIVERED"        # C 第2日取得释放件
    assert final["order_D"] == "DELIVERED"        # D 第5日补货后取得
    inv = final["inventory"]
    assert inv == {"on_hand": 1, "reserved": 0, "quarantine": 1, "available": 1}


def test_protocol_b_whatif_is_pure_and_complete():
    w = scenarios.protocol_b_whatif()
    assert w["protocol"] == "AFTER_ACCEPTANCE_RESERVE_V2"
    days = [s["day"] for s in w["steps"]]
    assert "第0日" in days and "第1日" in days and "第2日" in days and "第3日" in days
    assert w["branch_wait"] and w["branch_refund"]
