from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from backend.furnace import service as furnace_svc
from backend.identity.routes import _require_session

router = APIRouter(prefix="/furnace", tags=["furnace"])


class WizardStepBody(BaseModel):
    step: int = Field(ge=1, le=4)
    payload: dict = Field(default_factory=dict)
    run_id: int | None = None


class CreateRunBody(BaseModel):
    run_code: str | None = Field(default=None, min_length=1, max_length=32)
    furnace_lane: str
    target_celsius: float
    draw_speed_mm_min: float = 12.0
    notes: str = ""


class SpeedBody(BaseModel):
    draw_speed_mm_min: float = Field(gt=0, le=40)


class PeakBody(BaseModel):
    actual_peak_celsius: float


@router.get("/runs")
def runs(status: str | None = None, authorization: str | None = Header(default=None)) -> dict:
    _require_session(authorization)
    return {"items": furnace_svc.list_runs(status)}


@router.get("/runs/{run_id}")
def run_detail(run_id: int, authorization: str | None = Header(default=None)) -> dict:
    _require_session(authorization)
    row = furnace_svc.get_run(run_id)
    if not row:
        raise HTTPException(status_code=404, detail="机次不存在")
    return row


@router.post("/wizard/validate")
def wizard_validate(body: WizardStepBody, authorization: str | None = Header(default=None)) -> dict:
    _require_session(authorization)
    return furnace_svc.wizard_validate_step(body.run_id, body.step, body.payload)


@router.post("/runs")
def create_run(body: CreateRunBody, authorization: str | None = Header(default=None)) -> dict:
    session = _require_session(authorization)
    result = furnace_svc.create_run_draft(
        body.model_dump(),
        session["user_id"],
        actor=session.get("username"),
        permissions=session.get("permissions", []),
    )
    if not result.get("ok"):
        raise HTTPException(
            status_code=400,
            detail={
                "reason": result.get("reason"),
                "plate": result.get("plate"),
                "cuts": result.get("cuts"),
            },
        )
    return result


@router.get("/maint-plates")
def maint_plates(active_only: bool = True, authorization: str | None = Header(default=None)) -> dict:
    _require_session(authorization)
    return {"items": furnace_svc.list_maint_plates(active_only)}


@router.post("/maint-plates/{plate_id}/lift")
def lift_plate(plate_id: int, authorization: str | None = Header(default=None)) -> dict:
    session = _require_session(authorization)
    result = furnace_svc.lift_maint_plate(plate_id, actor=session.get("username"))
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("reason"))
    return result


@router.patch("/runs/{run_id}/speed")
def patch_speed(run_id: int, body: SpeedBody, authorization: str | None = Header(default=None)) -> dict:
    _require_session(authorization)
    result = furnace_svc.update_run_speed(run_id, body.draw_speed_mm_min)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("reason"))
    return result


@router.post("/runs/{run_id}/close")
def close_run(run_id: int, authorization: str | None = Header(default=None)) -> dict:
    _require_session(authorization)
    return furnace_svc.close_run_batch(run_id)


@router.post("/runs/{run_id}/peak")
def record_peak(run_id: int, body: PeakBody, authorization: str | None = Header(default=None)) -> dict:
    _require_session(authorization)
    result = furnace_svc.record_peak_temperature(run_id, body.actual_peak_celsius)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("reason"))
    return result


@router.get("/stats")
def stats(authorization: str | None = Header(default=None)) -> dict:
    _require_session(authorization)
    return furnace_svc.dashboard_furnace_stats()