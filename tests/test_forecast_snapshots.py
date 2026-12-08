# -*- coding: utf-8 -*-
"""4 Saatlik Sabit Tahmin Anlık Görüntü (Snapshot) ve Duvar Saati Testleri."""

import datetime
from pathlib import Path

from repositories.forecast_snapshot_repo import (
    has_snapshot_run,
    list_plant_snapshots,
    record_snapshot_run,
    save_plant_snapshot_rows,
)
from services.forecast_snapshot_service import (
    get_latest_snapshot_slot,
    get_next_snapshot_slot,
)


def test_wall_clock_4h_slots_never_drift():
    assert get_latest_snapshot_slot(datetime.datetime(2026, 12, 3, 0, 0))[:2] == ("2026-12-03", "00:00")
    assert get_latest_snapshot_slot(datetime.datetime(2026, 12, 3, 3, 59))[:2] == ("2026-12-03", "00:00")
    assert get_next_snapshot_slot(datetime.datetime(2026, 12, 3, 3, 59))[:2] == ("2026-12-03", "04:00")
    assert get_latest_snapshot_slot(datetime.datetime(2026, 12, 3, 17, 42))[:2] == ("2026-12-03", "16:00")
    assert get_next_snapshot_slot(datetime.datetime(2026, 12, 3, 17, 42))[:2] == ("2026-12-03", "20:00")
    assert get_next_snapshot_slot(datetime.datetime(2026, 12, 3, 21, 15))[:2] == ("2026-12-04", "00:00")


def test_snapshot_repo_idempotent_on_restart(tmp_path: Path):
    db = tmp_path / "test_snaps.db"
    assert has_snapshot_run("2026-12-03", "04:00", db_path=db) is False

    rows = [
        {
            "target_ts": "2026-12-04 04:00:00",
            "horizon_hours": 24,
            "pred_v2_mwh": 42.5,
            "pred_v1_mwh": 45.0,
            "wind_speed_100m": 11.2,
            "calibrated_wind_ms": 11.5,
            "icing_risk_pct": 0.0,
        }
    ]
    save_plant_snapshot_rows("2026-12-03", "04:00", "2026-12-03 04:01:00", "2 - Bandirma WPP", rows, db_path=db)
    # Restart sonrası aynı slot tekrar yazılmaya çalışılsa da satır sayısı 1 kalır
    save_plant_snapshot_rows("2026-12-03", "04:00", "2026-12-03 04:05:00", "2 - Bandirma WPP", rows, db_path=db)
    record_snapshot_run("2026-12-03", "04:00", "2026-12-03 04:01:00", "OK", 1, 1, db_path=db)

    assert has_snapshot_run("2026-12-03", "04:00", db_path=db) is True
    df = list_plant_snapshots("2 - Bandirma WPP", days_back=30, db_path=db)
    assert len(df) == 1
    assert float(df["pred_v2_mwh"].iloc[0]) == 42.5
