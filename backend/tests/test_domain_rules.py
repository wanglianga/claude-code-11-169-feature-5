"""领域层关键不变量的针对性测试。"""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import db, domain, scenarios


def _fresh_sku(tag: str, stock: int, price: int = 5000) -> str:
    scenarios.purge_tag(tag)
    scenarios.ensure_users([(f"u_{tag}", f"user_{tag}", "演员")])
    sku = f"SCN-TEST-{tag.upper()}"
    scenarios.make_sku(tag, sku, "测试商品", "测试规格", price, stock)
    return sku


def test_same_unit_cannot_occupy_two_open_rmas():
    tag = "unit-lock"
    sku = _fresh_sku(tag, 5)
    scenarios.make_delivered_order(tag, "O-T-1", f"u_{tag}", sku, "U-T-1", "T-1", 5000,
                                  domain.scn_ts(-2, 10))
    domain.apply_rma(f"u_{tag}", "O-T-1", ["U-T-1"], "EXCHANGE", "x",
                     ts=domain.scn_ts(0, 9), run_id=tag, rma_id="RMA-T-1")
    domain.cs_decide("RMA-T-1", "APPROVE", "u_chen", ts=domain.scn_ts(0, 10))
    with pytest.raises(domain.BusinessError) as ei:
        domain.apply_rma(f"u_{tag}", "O-T-1", ["U-T-1"], "RETURN_REFUND", "y",
                         ts=domain.scn_ts(0, 11), run_id=tag, rma_id="RMA-T-2")
    assert ei.value.code == "UNIT_OCCUPIED"
    # 撤销后释放，可再次申请
    domain.cancel_rma("RMA-T-1", f"u_{tag}", "cancel", domain.scn_ts(1, 9))
    r2 = domain.apply_rma(f"u_{tag}", "O-T-1", ["U-T-1"], "EXCHANGE", "z",
                          ts=domain.scn_ts(1, 10), run_id=tag, rma_id="RMA-T-2")
    assert r2["id"] == "RMA-T-2"


def test_refund_only_qualified_units_at_original_price_to_payer():
    tag = "partial-refund"
    sku = _fresh_sku(tag, 5, price=5000)
    scenarios.make_delivered_order(tag, "O-PR-1", f"u_{tag}", sku, "U-PR-1", "PR-1", 5000,
                                   domain.scn_ts(-3, 10), qty=2,
                                   units=[("U-PR-1", "PR-0001"), ("U-PR-2", "PR-0002")])
    domain.apply_rma(f"u_{tag}", "O-PR-1", ["U-PR-1", "U-PR-2"], "RETURN_REFUND",
                     ts=domain.scn_ts(0, 9), run_id=tag, rma_id="RMA-PR")
    domain.cs_decide("RMA-PR", "APPROVE", "u_chen", ts=domain.scn_ts(0, 10))
    domain.register_return_handover("RMA-PR", "RT-PR", f"u_{tag}", domain.scn_ts(1, 10))
    shp = scenarios._shipment_id("RMA-PR", "RT-PR")
    domain.arrive_return_shipment(shp, "u_wang", domain.scn_ts(2, 10))
    items = {i["unit_no"]: i["id"] for i in domain.rma_detail("RMA-PR")["items"]}
    domain.submit_inspection("RMA-PR", [
        {"item_id": items["PR-0001"], "result": "PASS"},
        {"item_id": items["PR-0002"], "result": "MISSING", "note": "少件"},
    ], "u_wang", domain.scn_ts(3, 10))
    case = [r for r in domain.rma_detail("RMA-PR")["reviews"]][0]["id"]
    with pytest.raises(domain.BusinessError) as ei:
        domain.review_dispute(case, "CONFIRM", "u_wang", "self", domain.scn_ts(3, 11))
    assert ei.value.code == "REVIEWER_CONFLICT"
    domain.review_dispute(case, "CONFIRM", "u_li", "复核确认", domain.scn_ts(4, 9))
    rf = domain.rma_detail("RMA-PR")["refunds"][0]
    assert rf["amount_fen"] == 5000          # 只退合格 1 件 × 50 元
    assert rf["payer_user_id"] == f"u_{tag}"  # 原付款人
    paid = domain.submit_refund(rf["id"], "u_qian", "SUCCESS", domain.scn_ts(4, 10))
    assert paid["refund"]["status"] == "SUCCESS"
    money = scenarios._money_for_refund(rf["id"])
    assert money == [{"amount": 5000, "payer": f"u_{tag}"}]


def test_payment_lost_query_is_idempotent():
    tag = "pay-lost-unit"
    sku = _fresh_sku(tag, 3)
    scenarios.make_delivered_order(tag, "O-PL", f"u_{tag}", sku, "U-PL", "PL-1", 5000,
                                   domain.scn_ts(-2, 10))
    domain.apply_rma(f"u_{tag}", "O-PL", ["U-PL"], "RETURN_REFUND", ts=domain.scn_ts(0, 9),
                     run_id=tag, rma_id="RMA-PL")
    domain.cs_decide("RMA-PL", "APPROVE", "u_chen", ts=domain.scn_ts(0, 10))
    domain.register_return_handover("RMA-PL", "RT-PL", f"u_{tag}", domain.scn_ts(1, 10))
    domain.arrive_return_shipment(scenarios._shipment_id("RMA-PL", "RT-PL"), "u_wang", domain.scn_ts(2, 10))
    iid = domain.rma_detail("RMA-PL")["items"][0]["id"]
    domain.submit_inspection("RMA-PL", [{"item_id": iid, "result": "PASS"}], "u_wang", domain.scn_ts(3, 10))
    rf_id = domain.rma_detail("RMA-PL")["refunds"][0]["id"]
    lost = domain.submit_refund(rf_id, "u_qian", "LOST", domain.scn_ts(3, 11))
    assert lost["refund"]["status"] == "UNKNOWN"
    with pytest.raises(domain.BusinessError) as ei:
        domain.submit_refund(rf_id, "u_qian", "SUCCESS", domain.scn_ts(3, 12))
    assert ei.value.code == "PAY_UNKNOWN_QUERY"
    domain.query_refund(rf_id, "u_qian", domain.scn_ts(4, 9))
    domain.query_refund(rf_id, "u_qian", domain.scn_ts(4, 10))
    assert len(scenarios._money_for_refund(rf_id)) == 1
    assert domain.rma_detail("RMA-PL")["status"] == "COMPLETED"


def test_last_unit_race_has_single_winner():
    tag = "last-race-unit"
    sku = _fresh_sku(tag, 1)
    scenarios.ensure_users([(f"buy1_{tag}", f"buy1_{tag}", "甲"), (f"buy2_{tag}", f"buy2_{tag}", "乙")])
    barrier = threading.Barrier(2)
    ts = domain.scn_ts(8, 10)

    def buy(cid, oid):
        barrier.wait()
        return domain.create_purchase(cid, sku, 1, ts=ts, run_id=tag, order_id=oid)

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(buy, f"buy1_{tag}", "O-LR-1")
        f2 = ex.submit(buy, f"buy2_{tag}", "O-LR-2")
        r1, r2 = f1.result(), f2.result()
    allocated = [r for r in (r1, r2) if r["allocated"]]
    waiting = [r for r in (r1, r2) if not r["allocated"]]
    assert len(allocated) == 1 and len(waiting) == 1
    bal = scenarios.sku_balance(sku)
    assert bal["on_hand"] == 0 and bal["reserved"] == 0


def test_cancel_and_inspect_race_always_one_outcome():
    tag = "cancel-race-unit"
    sku = _fresh_sku(tag, 20)
    scenarios.ensure_users([(f"race_{tag}", f"race_{tag}", "竞争顾客")])
    winners = {"cancel": 0, "inspect": 0}
    for i in range(6):
        rid, uid, oid = f"RMA-CR-{i}", f"U-CR-{i}", f"O-CR-{i}"
        scenarios.make_delivered_order(tag, oid, f"race_{tag}", sku, uid, f"CR-{i}", 5000,
                                       domain.scn_ts(-3, 10))
        domain.apply_rma(f"race_{tag}", oid, [uid], "EXCHANGE", ts=domain.scn_ts(6, 9),
                         run_id=tag, rma_id=rid)
        domain.cs_decide(rid, "APPROVE", "u_chen", ts=domain.scn_ts(6, 10))
        domain.register_return_handover(rid, f"RT-CR-{i}", f"race_{tag}", domain.scn_ts(6, 15))
        domain.arrive_return_shipment(scenarios._shipment_id(rid, f"RT-CR-{i}"), "u_wang", domain.scn_ts(7, 9))
        item_id = domain.rma_detail(rid)["items"][0]["id"]
        barrier = threading.Barrier(2)
        ts = domain.scn_ts(7, 12)

        def cancel():
            barrier.wait()
            try:
                d = domain.cancel_rma(rid, f"race_{tag}", "同刻", ts)
                return ("cancel", True, d["status"])
            except domain.BusinessError:
                return ("cancel", False, None)

        def inspect():
            barrier.wait()
            try:
                d = domain.submit_inspection(rid, [{"item_id": item_id, "result": "PASS"}], "u_wang", ts)
                return ("inspect", True, d["status"])
            except domain.BusinessError:
                return ("inspect", False, None)

        with ThreadPoolExecutor(max_workers=2) as ex:
            rc, ri = ex.submit(cancel), ex.submit(inspect)
            c_res, i_res = rc.result(), ri.result()
        final = domain.rma_detail(rid)
        if final["status"] == "CANCELLED":
            winners["cancel"] += 1
            assert c_res[1] and not i_res[1]
            assert final["reservations"][0]["status"] == "RELEASED"
        else:
            winners["inspect"] += 1
            assert i_res[1] and not c_res[1]
            assert final["status"] == "REPLACEMENT_READY"
            assert final["reservations"][0]["status"] == "ACTIVE"
    assert sum(winners.values()) == 6


def test_reconcile_clean_after_full_scenario_run():
    for key in scenarios.SCENARIO_KEYS:
        scenarios.run(key)
    rep = domain.reconcile()
    assert rep["ok"], [c for c in rep["checks"] if not c["ok"]]
