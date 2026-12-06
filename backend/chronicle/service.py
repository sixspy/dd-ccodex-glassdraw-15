"""编年审计：append-only event trail for opening / lifting decisions.

The trail is what makes a blocked opening distinguishable from an opened one.
A blocked attempt may leave a `draw_run_open_blocked_plate` line, but it must
never leave a `draw_run_opened` line while the plate is still hanging.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from backend.db.connection import UTC_FMT, fetch_all, fetch_one, get_connection


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime(UTC_FMT)


def record(
    conn,
    event_type: str,
    *,
    actor: str | int | None = None,
    run_code: str | None = None,
    plate: dict[str, Any] | None = None,
    detail: dict[str, Any] | None = None,
    created_at: str | None = None,
) -> None:
    """Append one event on the caller's connection (no commit here)."""
    payload = dict(detail or {})
    if run_code:
        payload.setdefault("run_code", run_code)
    conn.execute(
        "INSERT INTO chronicle_events (event_type, actor, furnace_lane, run_code,"
        " plate_code, detail_json, created_at) VALUES (?,?,?,?,?,?,?)",
        (
            event_type,
            None if actor is None else str(actor),
            (plate or {}).get("furnace_lane"),
            run_code,
            (plate or {}).get("plate_code"),
            json.dumps(payload, ensure_ascii=False),
            created_at or _utc_now(),
        ),
    )


def list_events(event_type: str | None = None) -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        if event_type:
            return fetch_all(
                conn,
                "SELECT * FROM chronicle_events WHERE event_type = ? ORDER BY id",
                (event_type,),
            )
        return fetch_all(conn, "SELECT * FROM chronicle_events ORDER BY id")
    finally:
        conn.close()
