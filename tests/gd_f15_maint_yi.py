"""Cut #15 / path 乙: the wizard must never paint a plate-blocked opening as success.

A permission flag may not substitute for lifting the 清炉 plate.  There is one
write path only: after a genuine lift the opening is promoted, atomically with
the lift, and no shadow opening intent is left behind.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.db.connection import get_connection
from backend.main import app

from f15_helpers import (
    LANE_B,
    count_active_runs,
    fetch_active_plate,
    fetch_run,
    headers,
    login,
    parse_ts,
    reset_plant,
    table_exists,
)

client = TestClient(app)


def test_wizard_reports_plate_not_success():
    reset_plant()
    token = login(client)

    step1 = client.post(
        "/api/v1/furnace/wizard/validate",
        headers=headers(token),
        json={"step": 1, "payload": {"furnace_lane": LANE_B}},
    )
    assert step1.status_code == 200
    assert step1.json()["ok"] is False, "挂牌状态下来向导第1步仍放行"
    assert any("检修牌未摘" in issue for issue in step1.json()["issues"])

    step4 = client.post(
        "/api/v1/furnace/wizard/validate",
        headers=headers(token),
        json={
            "step": 4,
            "payload": {
                "furnace_lane": LANE_B,
                "target_celsius": 1210,
                "draw_speed_mm_min": 14,
                "actual_peak_celsius": 1212,
            },
        },
    )
    assert step4.status_code == 200
    assert step4.json()["ok"] is False, "挂牌状态下来向导第4步仍报成功"
    assert any("检修牌未摘" in issue for issue in step4.json()["issues"])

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
    assert r.status_code == 400, r.text
    assert fetch_run(None, "M-15") is None


def test_open_permission_does_not_replace_plate_lift():
    reset_plant()
    token = login(client)
    me = client.get("/api/v1/auth/me", headers=headers(token)).json()
    perms = me.get("permissions") or []
    assert "open_draw_run" in perms, "当班操作员应显示有开次权限"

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
    assert r.status_code == 400, "有开次权限不能跳过摘牌"
    assert "检修牌未摘" in r.text
    assert fetch_run(None, "M-15") is None


def test_lift_then_open_is_one_atomic_write_path():
    reset_plant()
    token = login(client)
    plate = fetch_active_plate()
    assert plate is not None

    lift = client.post(
        f"/api/v1/furnace/maint-plates/{plate['id']}/lift", headers=headers(token)
    )
    assert lift.status_code == 200, lift.text
    assert fetch_active_plate() is None
    lifted = lift.json()["plate"]

    created = client.post(
        "/api/v1/furnace/runs",
        headers=headers(token),
        json={
            "run_code": "M-15",
            "furnace_lane": LANE_B,
            "target_celsius": 1210,
            "draw_speed_mm_min": 14,
        },
    )
    assert created.status_code == 200, created.text
    run = created.json()["run"]
    assert run["run_code"] == "M-15"
    assert run["furnace_lane"] == "二号线"

    # 摘牌时间必须早于开次时间。
    assert parse_ts(lifted["lifted_at"]) < parse_ts(run["opened_at"])

    # 两条写路径只能留一条：正式机次有且只有一条，且不存在影子开次意图。
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM furnace_runs WHERE run_code = 'M-15'"
        ).fetchall()
        assert len(rows) == 1
    finally:
        conn.close()
    assert not table_exists("shadow_open_intents"), "不得混用乙写法的影子开次意图"


def test_dashboard_count_follows_ledger_after_blocked_attempt():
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
    assert stats["active_runs"] == baseline, "看板机次数不能因挂牌失败尝试而加一"
