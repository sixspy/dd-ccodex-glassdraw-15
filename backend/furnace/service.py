from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from backend.chronicle import service as chronicle
from backend.db.connection import (
    fetch_all,
    fetch_one,
    get_connection,
    immediate_transaction,
)
from backend.furnace.lanes import normalize_lane
from backend.stubs.registry import run_cut_checks

MIN_FURNACE_CELSIUS = 1180.0
PRECISE_FMT = "%Y-%m-%dT%H:%M:%S.%fZ"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime(PRECISE_FMT)


def list_runs(status: str | None = None) -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        if status:
            return fetch_all(conn, "SELECT * FROM furnace_runs WHERE batch_status = ? ORDER BY id DESC", (status,))
        return fetch_all(conn, "SELECT * FROM furnace_runs ORDER BY id DESC LIMIT 200")
    finally:
        conn.close()


def get_run(run_id: int) -> dict[str, Any] | None:
    conn = get_connection()
    try:
        return fetch_one(conn, "SELECT * FROM furnace_runs WHERE id = ?", (run_id,))
    finally:
        conn.close()


def wizard_validate_step(run_id: int | None, step: int, payload: dict[str, Any]) -> dict[str, Any]:
    """多步向导逐步校验：炉_lane → 目标温 → 拉速 → 开次确认。

    检修牌校验放在第 1 步（选炉线时）和第 4 步（确认开次时）。第 4 步不看牌
    就会亮出成功灯，而牌上的清炉原因还在——那正是本切口的假绿点。
    """
    issues: list[str] = []
    lane = normalize_lane(str(payload.get("furnace_lane", "")).strip())
    if step in (1, 4):
        if step == 1 and not lane:
            issues.append("请选择炉 Lane")
        maint = _active_maint_for_lane(lane) if lane else None
        if maint:
            issues.append(f"检修牌未摘：{maint['plate_code']}")
    if step == 2:
        target = float(payload.get("target_celsius", 0))
        if target < MIN_FURNACE_CELSIUS:
            issues.append(f"目标炉温不得低于 {MIN_FURNACE_CELSIUS}℃")
    elif step == 3:
        speed = float(payload.get("draw_speed_mm_min", 0))
        if speed <= 0 or speed > 40:
            issues.append("拉速须在 0～40 mm/min 合理区间")
        if run_id:
            run = get_run(run_id)
            if run and run.get("batch_status") == "closed":
                issues.append("机次已结批，禁止手改拉速")
    elif step == 4:
        peak = payload.get("actual_peak_celsius")
        if peak is not None and float(peak) < MIN_FURNACE_CELSIUS:
            issues.append("炉温未达线，禁止开拉管机次")
    return {"step": step, "ok": not issues, "issues": issues}


def create_run_draft(
    payload: dict[str, Any],
    operator_id: int,
    *,
    actor: str | None = None,
    permissions: list[str] | None = None,
) -> dict[str, Any]:
    """正式机次写入。甲写法：摘牌状态与机次插入在同一数据库事务里判定。

    权限只说明“这个人可以开次”，不能替代摘牌；牌未摘（清炉原因仍在）时，
    事务内读到的 active 牌直接让插入不提交，正式机次册零改动。
    """
    lane = normalize_lane(str(payload["furnace_lane"]))
    code = payload.get("run_code") or ""

    with immediate_transaction() as conn:
        plate = _active_maint_for_lane(lane, conn=conn)
        if plate:
            chronicle.record(
                conn,
                "draw_run_open_blocked_plate",
                actor=actor or operator_id,
                run_code=code or None,
                plate=plate,
                detail={
                    "run_code": code,
                    "requested_lane": payload["furnace_lane"],
                    "reason": "plate_not_lifted",
                    "permission": "open_draw_run" in (permissions or []),
                },
            )
            return {
                "ok": False,
                "reason": "检修牌未摘禁开拉管机次",
                "plate": plate,
                "permission_does_not_lift_plate": True,
            }

        cuts = run_cut_checks(
            "open_draw_run",
            {
                "lane": lane,
                "target_celsius": payload.get("target_celsius", 0),
                "maint_active": 0,
            },
        )
        blocking = [c for c in cuts if c.get("block")]
        if blocking:
            chronicle.record(
                conn,
                "draw_run_open_blocked_cut",
                actor=actor or operator_id,
                run_code=code or None,
                detail={"cuts": blocking},
            )
            return {"ok": False, "cuts": blocking}

        if not code:
            code = _next_run_code(conn)
        opened_at = _opened_after_last_lift(conn, lane)
        conn.execute(
            "INSERT INTO furnace_runs (run_code, furnace_lane, target_celsius, draw_speed_mm_min,"
            " batch_status, maint_plate_on, operator_id, notes, opened_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                code,
                lane,
                float(payload["target_celsius"]),
                float(payload.get("draw_speed_mm_min", 12.0)),
                "active",
                0,
                operator_id,
                payload.get("notes", ""),
                opened_at,
            ),
        )
        chronicle.record(
            conn,
            "draw_run_opened",
            actor=actor or operator_id,
            run_code=code,
            detail={
                "run_code": code,
                "furnace_lane": lane,
                "opened_at": opened_at,
                "plate_cleared_before_open": True,
            },
            created_at=opened_at,
        )
        row = fetch_one(conn, "SELECT * FROM furnace_runs WHERE run_code = ?", (code,))
        return {"ok": True, "run": row}


def lift_maint_plate(plate_id: int, *, actor: str | None = None) -> dict[str, Any]:
    """摘牌。与后续开次使用同一把写锁；摘牌时间早于开次才算数。"""
    with immediate_transaction() as conn:
        plate = fetch_one(conn, "SELECT * FROM maint_plates WHERE id = ?", (plate_id,))
        if not plate:
            return {"ok": False, "reason": "检修牌不存在"}
        if not plate.get("active") or plate.get("lifted_at"):
            return {"ok": False, "reason": "检修牌已摘", "plate": plate}
        lifted_at = _utc_now()
        conn.execute(
            "UPDATE maint_plates SET lifted_at = ?, active = 0 WHERE id = ?",
            (lifted_at, plate_id),
        )
        updated = fetch_one(conn, "SELECT * FROM maint_plates WHERE id = ?", (plate_id,))
        chronicle.record(
            conn,
            "maint_plate_lifted",
            actor=actor,
            plate=updated,
            detail={"lifted_at": lifted_at},
            created_at=lifted_at,
        )
        return {"ok": True, "plate": updated}


def list_maint_plates(active_only: bool = True) -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        if active_only:
            return fetch_all(conn, "SELECT * FROM maint_plates WHERE active = 1 ORDER BY id")
        return fetch_all(conn, "SELECT * FROM maint_plates ORDER BY id")
    finally:
        conn.close()


def update_run_speed(run_id: int, draw_speed: float) -> dict[str, Any]:
    run = get_run(run_id)
    if not run:
        return {"ok": False, "reason": "机次不存在"}
    if run["batch_status"] == "closed":
        return {"ok": False, "reason": "机次结批后禁手改拉速设定"}
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE furnace_runs SET draw_speed_mm_min = ? WHERE id = ?",
            (draw_speed, run_id),
        )
        conn.commit()
        return {"ok": True, "run": get_run(run_id)}
    finally:
        conn.close()


def close_run_batch(run_id: int) -> dict[str, Any]:
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE furnace_runs SET batch_status = 'closed', closed_at = ? WHERE id = ?",
            (_utc_now(), run_id),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def record_peak_temperature(run_id: int, peak: float) -> dict[str, Any]:
    if peak < MIN_FURNACE_CELSIUS:
        return {"ok": False, "reason": "炉温未达线禁开拉管机次", "peak": peak}
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE furnace_runs SET actual_peak_celsius = ? WHERE id = ?",
            (peak, run_id),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def _next_run_code(conn) -> str:
    cur = conn.execute("SELECT COUNT(*) AS c FROM furnace_runs")
    n = int(cur.fetchone()["c"]) + 1
    return f"FR-{datetime.now().strftime('%Y%m%d')}-{n:04d}"


def _opened_after_last_lift(conn, lane: str) -> str:
    """开次时间不得早于该炉线最近一次摘牌时间。"""
    row = fetch_one(
        conn,
        "SELECT MAX(lifted_at) AS lifted_at FROM maint_plates WHERE furnace_lane = ?",
        (lane,),
    )
    now = _utc_now()
    lifted = (row or {}).get("lifted_at")
    if lifted and _parse_precise(lifted) >= _parse_precise(now):
        return (_parse_precise(lifted) + timedelta(microseconds=1)).strftime(PRECISE_FMT)
    return now


def _parse_precise(value: str) -> datetime:
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    return datetime.fromisoformat(text)


def _active_maint_for_lane(lane: str, conn=None) -> dict[str, Any] | None:
    """按归一后的炉线查在挂牌。调用方无连接时自建连接。"""
    own = conn is None
    if own:
        conn = get_connection()
    try:
        return fetch_one(
            conn,
            "SELECT * FROM maint_plates WHERE furnace_lane = ? AND active = 1 LIMIT 1",
            (normalize_lane(lane),),
        )
    finally:
        if own:
            conn.close()


def dashboard_furnace_stats() -> dict[str, Any]:
    conn = get_connection()
    try:
        active = fetch_one(conn, "SELECT COUNT(*) AS c FROM furnace_runs WHERE batch_status = 'active'")
        closed = fetch_one(conn, "SELECT COUNT(*) AS c FROM furnace_runs WHERE batch_status = 'closed'")
        below = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM furnace_runs WHERE actual_peak_celsius IS NOT NULL "
            "AND actual_peak_celsius < ?",
            (MIN_FURNACE_CELSIUS,),
        )
        plates = fetch_all(conn, "SELECT * FROM maint_plates WHERE active = 1 ORDER BY id")
        return {
            "active_runs": active["c"] if active else 0,
            "closed_runs": closed["c"] if closed else 0,
            "below_line_runs": below["c"] if below else 0,
            "min_line_celsius": MIN_FURNACE_CELSIUS,
            "active_maint_plates": plates,
        }
    finally:
        conn.close()
