"""Cut #15 / path 甲: the plate must block the formal run ledger insert.

Correctness line: plate-lift state and the run INSERT live in one atomic
database transaction.  While the plate is not lifted the commit must fail and
the formal run ledger must stay unchanged.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.db.connection import get_connection
from backend.furnace import service as furnace_svc
from backend.main import app

from f15_helpers import (
    LANE_B,
    chronicle,
    count_runs,
    fetch_active_plate,
    fetch_run,
    reset_plant,
)

client = TestClient(app)


def test_plate_on_lane_b_blocks_service_insert():
    """挂牌夹具：牌仍挂炉线乙，机次 M-15 不得进入正式机次册。"""
    reset_plant()
    assert fetch_active_plate() is not None, "plate must still hang on 炉线乙"
    before = count_runs()

    result = furnace_svc.create_run_draft(
        {
            "run_code": "M-15",
            "furnace_lane": LANE_B,
            "target_celsius": 1210,
            "draw_speed_mm_min": 14.0,
            "notes": "挂牌期间的开次尝试",
        },
        operator_id=1,
    )

    assert result["ok"] is False, result
    assert result.get("reason") == "检修牌未摘禁开拉管机次", result
    assert result.get("plate", {}).get("reason") == "清炉"
    assert fetch_run(None, "M-15") is None, "挂牌状态下插入了正式机次 M-15"
    assert count_runs() == before, "挂牌状态下正式机次册发生了变化"


def test_blocked_attempt_is_chronicled_as_blocked_not_opened():
    reset_plant()
    furnace_svc.create_run_draft(
        {"run_code": "M-15", "furnace_lane": LANE_B, "target_celsius": 1210},
        operator_id=1,
    )

    blocked = chronicle("draw_run_open_blocked_plate")
    assert blocked, "编年须留下一条因挂牌被拦下的开次留痕"
    assert any("M-15" in (e.get("detail_json") or "") for e in blocked)

    opened = chronicle("draw_run_opened")
    assert not any("M-15" in (e.get("detail_json") or "") for e in opened), (
        "编年留下了牌仍挂着的开次"
    )


def test_no_anneal_segment_can_hang_off_rejected_opening():
    reset_plant()
    furnace_svc.create_run_draft(
        {"run_code": "M-15", "furnace_lane": LANE_B, "target_celsius": 1210},
        operator_id=1,
    )

    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT c.* FROM anneal_curves c JOIN furnace_runs r ON r.id = c.run_id "
            "WHERE r.run_code = 'M-15'"
        ).fetchall()
        assert rows == [], "退火第一段不得挂在被拒的开次上"
    finally:
        conn.close()
