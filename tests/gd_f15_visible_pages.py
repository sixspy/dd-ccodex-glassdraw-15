"""Cut #15 visible pages: the plate must stay visible where operators look.

Red-first targets on the faulty build: the wizard's success lamp, the overview
dashboard's run counter, and the kiln-slot occupancy board where a hanging
plate must not look like freed-up space.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.main import app

from f15_helpers import (
    LANE_B,
    count_active_runs,
    fetch_active_plate,
    fetch_run,
    headers,
    login,
    reset_plant,
)

client = TestClient(app)


def test_overview_dashboard_counts_no_phantom_run():
    reset_plant()
    token = login(client)
    baseline = count_active_runs()

    r = client.post(
        "/api/v1/furnace/runs",
        headers=headers(token),
        json={
            "run_code": "M-15",
            "furnace_lane": LANE_B,
            "target_celsius": 1210,
            "draw_speed_mm_min": 14,
        },
    )
    assert r.status_code == 400

    stats = client.get("/api/v1/furnace/stats", headers=headers(token)).json()
    assert stats["active_runs"] == baseline
    assert fetch_run(None, "M-15") is None


def test_kiln_slots_board_shows_the_hanging_plate():
    reset_plant()
    token = login(client)

    slots = client.get("/api/v1/shipping/slots", headers=headers(token)).json()["items"]
    lane_b_slots = [s for s in slots if s.get("furnace_lane") == "二号线"]
    assert lane_b_slots, "窑位占用上应能看到炉线乙的窑位"
    plate = fetch_active_plate()
    for slot in lane_b_slots:
        assert slot["maint_plate_active"] == 1, "窑位占用上看不到这张检修牌"
        assert slot["maint_plate_code"] == plate["plate_code"]
        assert slot["maint_plate_reason"] == "清炉"


def test_anneal_first_segment_cannot_be_scheduled_for_blocked_run():
    reset_plant()
    token = login(client)

    # The blocked opening never created a run, so there is no id to hang a
    # segment on; a segment request against the non-existent run is refused.
    blocked = client.post(
        "/api/v1/furnace/runs",
        headers=headers(token),
        json={
            "run_code": "M-15",
            "furnace_lane": LANE_B,
            "target_celsius": 1210,
            "draw_speed_mm_min": 14,
        },
    )
    assert blocked.status_code == 400
    r = client.put(
        "/api/v1/anneal/runs/9999/segments",
        headers=headers(token),
        json={
            "segment_no": 1,
            "hold_minutes": 30,
            "setpoint_celsius": 500,
            "cool_rate_c_per_min": 0.5,
        },
    )
    assert r.status_code == 400
    assert "机次不存在" in r.text


def test_first_anneal_segment_refused_while_plate_hangs_on_existing_run():
    """Even an existing run on 炉线乙 cannot take a new segment while the plate hangs."""
    reset_plant()
    token = login(client)
    from backend.db.connection import get_connection

    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO furnace_runs (run_code, furnace_lane, target_celsius, draw_speed_mm_min,"
            " batch_status, maint_plate_on, operator_id, opened_at)"
            " VALUES ('M-15-LEGACY','二号线',1210,14,'active',0,1,'2026-04-03T06:00:00Z')"
        )
        conn.commit()
        run_id = conn.execute(
            "SELECT id FROM furnace_runs WHERE run_code = 'M-15-LEGACY'"
        ).fetchone()["id"]
    finally:
        conn.close()

    r = client.put(
        f"/api/v1/anneal/runs/{run_id}/segments",
        headers=headers(token),
        json={
            "segment_no": 1,
            "hold_minutes": 30,
            "setpoint_celsius": 500,
            "cool_rate_c_per_min": 0.5,
        },
    )
    assert r.status_code == 400
    assert "检修牌未摘" in r.text


def test_shipping_page_never_shows_a_lot_for_m15():
    """出窑合格不应出现 M-15：被拒的开次没有批次可挂。"""
    reset_plant()
    token = login(client)

    blocked = client.post(
        "/api/v1/furnace/runs",
        headers=headers(token),
        json={
            "run_code": "M-15",
            "furnace_lane": LANE_B,
            "target_celsius": 1210,
            "draw_speed_mm_min": 14,
        },
    )
    assert blocked.status_code == 400

    lots = client.get("/api/v1/shipping/lots", headers=headers(token)).json()["items"]
    assert not any((lot.get("run_code") or "") == "M-15" for lot in lots)

    # A lot cannot be hung off the rejected run either.
    created = client.post(
        "/api/v1/shipping/lots",
        headers=headers(token),
        json={
            "run_id": 9999,
            "in_tube_count": 20,
            "trial_batch": 0,
        },
    )
    assert created.status_code == 400
