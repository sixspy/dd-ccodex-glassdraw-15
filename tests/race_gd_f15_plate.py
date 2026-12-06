"""并发双请求：一边摘牌，一边开次。

This module is both importable (from gd_f15_lift_race.py) and executable as a
small standalone probe.  It never asserts; it only drives the two requests and
returns the observed raw verdicts.
"""
from __future__ import annotations

import threading
from typing import Any


def lift(client, token: str, plate_id: int) -> dict[str, Any]:
    r = client.post(
        f"/api/v1/furnace/maint-plates/{plate_id}/lift",
        headers={"Authorization": f"Bearer {token}"},
    )
    return {"status": r.status_code, "body": _json(r)}


def open_run(client, token: str, run_code: str = "M-15", lane: str = "炉线乙") -> dict[str, Any]:
    r = client.post(
        "/api/v1/furnace/runs",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "run_code": run_code,
            "furnace_lane": lane,
            "target_celsius": 1210,
            "draw_speed_mm_min": 14,
        },
    )
    return {"status": r.status_code, "body": _json(r)}


def open_then_lift(client, token: str, plate_id: int) -> dict[str, Any]:
    """Sequential deliberately-bad order: the opening races ahead of the lift."""
    return {"open": open_run(client, token), "lift": lift(client, token, plate_id)}


def lift_then_open(client, token: str, plate_id: int) -> dict[str, Any]:
    return {"lift": lift(client, token, plate_id), "open": open_run(client, token)}


def concurrent_lift_and_open(client, token: str, plate_id: int) -> dict[str, Any]:
    """Two real HTTP requests released at the same instant by a barrier."""
    barrier = threading.Barrier(2)
    results: dict[str, Any] = {}

    def do_lift() -> None:
        barrier.wait()
        results["lift"] = lift(client, token, plate_id)

    def do_open() -> None:
        barrier.wait()
        results["open"] = open_run(client, token)

    t_lift = threading.Thread(target=do_lift, name="gd15-lift")
    t_open = threading.Thread(target=do_open, name="gd15-open")
    t_lift.start()
    t_open.start()
    t_lift.join()
    t_open.join()
    return results


def _json(resp) -> Any:
    try:
        return resp.json()
    except Exception:  # pragma: no cover - defensive
        return resp.text


if __name__ == "__main__":  # pragma: no cover
    from fastapi.testclient import TestClient

    from backend.main import app
    from tests.f15_helpers import fetch_active_plate, login, reset_incident_db

    reset_incident_db()
    c = TestClient(app)
    tok = login(c)
    plate = fetch_active_plate()
    print(concurrent_lift_and_open(c, tok, plate["id"]))
