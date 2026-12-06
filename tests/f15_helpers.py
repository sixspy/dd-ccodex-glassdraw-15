"""Shared fixture helpers for glassdraw cut #15 (检修牌未摘禁开拉管机次)."""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from backend.db.connection import get_connection, init_database
from backend.db.schema import TABLE_NAMES

LANE_B = "炉线乙"            # the label on the hang tag and in the operator request
LANE_B_CANONICAL = "二号线"  # the lane name stored in the plant tables
PLATE_REASON = "清炉"


def _normalize_lane(lane: str) -> str:
    aliases = {"炉线乙": "二号线", "乙线": "二号线", "二号线": "二号线"}
    return aliases.get(lane.strip(), lane.strip())


def reset_plant() -> None:
    """Recreate the seeded plant and pin the incident plate on 炉线乙."""
    conn = get_connection()
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        for table in TABLE_NAMES:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.commit()
    finally:
        conn.close()

    init_database(force_seed=True)

    conn = get_connection()
    try:
        plate = fetch_active_plate(conn)
        assert plate is not None, "incident fixture must leave the plate hanging"
        conn.execute(
            "UPDATE maint_plates SET reason = ?, furnace_lane = ?, lifted_at = NULL, active = 1"
            " WHERE id = ?",
            (PLATE_REASON, LANE_B_CANONICAL, plate["id"]),
        )
        conn.commit()
    finally:
        conn.close()


def reproduce_incident_opening() -> dict[str, Any]:
    """Make the production opening attempt: plate hanging on 炉线乙, open M-15.

    On the faulty build this appends M-15 to the formal ledger — exactly the
    state to reproduce.  On a correct build the attempt is refused.
    """
    from backend.furnace import service as furnace_svc

    return furnace_svc.create_run_draft(
        {
            "run_code": "M-15",
            "furnace_lane": LANE_B,
            "target_celsius": 1210,
            "draw_speed_mm_min": 14,
            "notes": "挂牌期间的开次尝试",
        },
        operator_id=1,
    )


def reset_incident_db() -> None:
    """Incident fixture: 检修牌仍挂炉线乙，机次 M-15 已生成（faulty build）。"""
    reset_plant()
    reproduce_incident_opening()


def login(client) -> str:
    r = client.post("/api/v1/auth/login", json={"username": "op01", "password": "op01"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def fetch_active_plate(conn=None, lane: str = LANE_B) -> dict[str, Any] | None:
    own = conn is None
    if own:
        conn = get_connection()
    try:
        cur = conn.execute(
            "SELECT * FROM maint_plates WHERE furnace_lane = ? AND active = 1 LIMIT 1",
            (_normalize_lane(lane),),
        )
        row = cur.fetchone()
        return dict(row) if row else None
    finally:
        if own:
            conn.close()


def fetch_run(conn=None, run_code: str = "M-15") -> dict[str, Any] | None:
    own = conn is None
    if own:
        conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM furnace_runs WHERE run_code = ?", (run_code,)
        ).fetchone()
        return dict(row) if row else None
    finally:
        if own:
            conn.close()


def count_runs(conn=None) -> int:
    own = conn is None
    if own:
        conn = get_connection()
    try:
        return int(conn.execute("SELECT COUNT(*) AS c FROM furnace_runs").fetchone()["c"])
    finally:
        if own:
            conn.close()


def count_active_runs(conn=None) -> int:
    own = conn is None
    if own:
        conn = get_connection()
    try:
        return int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM furnace_runs WHERE batch_status = 'active'"
            ).fetchone()["c"]
        )
    finally:
        if own:
            conn.close()


def table_exists(name: str) -> bool:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def chronicle(event_type: str | None = None) -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        if event_type:
            rows = conn.execute(
                "SELECT * FROM chronicle_events WHERE event_type = ? ORDER BY id",
                (event_type,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM chronicle_events ORDER BY id").fetchall()
        return [dict(r) for r in rows]
    except sqlite3.OperationalError:
        return []


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    return datetime.fromisoformat(text)
