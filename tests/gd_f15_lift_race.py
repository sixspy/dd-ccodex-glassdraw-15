"""Cut #15 race: an opening may only land if the lift landed first."""
from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import app

sys.path.insert(0, str(Path(__file__).resolve().parent))
import race_gd_f15_plate as race  # noqa: E402

from f15_helpers import (  # noqa: E402
    count_runs,
    fetch_active_plate,
    fetch_run,
    login,
    parse_ts,
    reset_plant,
)

client = TestClient(app)


def test_opening_before_lift_never_lands_in_formal_ledger():
    """开次早于摘牌仍是违规：formal run M-15 must not exist."""
    reset_plant()
    token = login(client)
    plate = fetch_active_plate()

    outcome = race.open_then_lift(client, token, plate["id"])

    assert outcome["open"]["status"] == 400, outcome
    assert fetch_run(None, "M-15") is None, "开次早于摘牌却落成了正式机次"
    assert count_runs() == 2  # the two seeded runs only


def test_lift_before_open_lands_with_lift_timestamp_earlier():
    """摘牌时间早于开次才算数。"""
    reset_plant()
    token = login(client)
    plate = fetch_active_plate()

    outcome = race.lift_then_open(client, token, plate["id"])
    assert outcome["lift"]["status"] == 200, outcome
    assert outcome["open"]["status"] == 200, outcome

    run = fetch_run(None, "M-15")
    assert run is not None
    lifted = outcome["lift"]["body"]["plate"]["lifted_at"]
    assert parse_ts(lifted) < parse_ts(run["opened_at"])


def test_concurrent_lift_and_open_never_records_open_before_lift():
    """两边同时进行时，若机次落成，摘牌时间必须更早；否则机次不得存在。"""
    for _ in range(5):
        reset_plant()
        token = login(client)
        plate = fetch_active_plate()
        outcome = race.concurrent_lift_and_open(client, token, plate["id"])

        run = fetch_run(None, "M-15")
        if run is not None:
            assert fetch_active_plate() is None, "机次已落成但检修牌仍挂着"
            lift_body = outcome.get("lift", {}).get("body") or {}
            plate_row = lift_body.get("plate") or {}
            assert parse_ts(plate_row.get("lifted_at")) < parse_ts(run["opened_at"]), (
                "开次先于摘牌落成机次"
            )
            assert count_runs() == 3
        else:
            assert outcome["open"]["status"] == 400, outcome
