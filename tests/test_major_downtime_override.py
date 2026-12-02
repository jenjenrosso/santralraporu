"""
Majör Komponent Duruş Listesi — Birim & Sözleşme Testleri
"""
from __future__ import annotations

import datetime
from pathlib import Path

import pandas as pd

import repositories.major_downtime_repo as repo
import services.major_downtime_service as svc


def test_override_drops_contained_and_clips_partial_events(tmp_path: Path, monkeypatch):
    test_db = tmp_path / "major_test.db"
    monkeypatch.setattr(repo, "MAJOR_DB_PATH", test_db)
    monkeypatch.setattr(repo, "_SCHEMA_READY", False)

    repo.upsert_major_downtime(
        {
            "plant_id": "2 - Bandirma WPP",
            "turbine": "WTG01",
            "component": "Gearbox (Dişli Kutusu)",
            "category": "Majör Komponent Hasarı",
            "damage_reason": "Yüksek hızlı şaft rulman hasarı",
            "start_ts": "2026-10-10 10:00:00",
            "end_ts": "2026-10-12 10:00:00",
            "is_ongoing": 0,
            "manual_lost_kwh": 12000.0,
            "computed_lost_kwh": 12000.0,
            "loss_source": "Manuel Giriş",
        },
        db_path=test_db,
    )

    df_raw = pd.DataFrame(
        [
            # 1) Tamamen dışarıda -> korunmalı
            {
                "Turbine": "WTG01",
                "Category": "Manufacturer",
                "Event": 101,
                "Event text": "Normal Stop",
                "Time from": pd.Timestamp("2026-10-09 08:00:00"),
                "Time to": pd.Timestamp("2026-10-09 09:00:00"),
                "Duration (Min)": 60.0,
                "Lost kWh": 100.0,
                "Calculated Lost kWh (Selected)": 100.0,
            },
            # 2) Kısmen taşan (sol sınır: 08:00 -> 12:00, yarısı dışarıda) -> 120 dk & 200 kWh'a kırpılmalı
            {
                "Turbine": "WTG01",
                "Category": "Manufacturer",
                "Event": 102,
                "Event text": "Partial Overlap",
                "Time from": pd.Timestamp("2026-10-10 08:00:00"),
                "Time to": pd.Timestamp("2026-10-10 12:00:00"),
                "Duration (Min)": 240.0,
                "Lost kWh": 400.0,
                "Calculated Lost kWh (Selected)": 400.0,
            },
            # 3) Tamamen içeride -> tamamen ezilmeli
            {
                "Turbine": "WTG01",
                "Category": "Manufacturer",
                "Event": 103,
                "Event text": "GearOil press low",
                "Time from": pd.Timestamp("2026-10-11 00:00:00"),
                "Time to": pd.Timestamp("2026-10-11 06:00:00"),
                "Duration (Min)": 360.0,
                "Lost kWh": 900.0,
                "Calculated Lost kWh (Selected)": 900.0,
            },
            # 4) Başka türbin (WTG02) -> kesinlikle etkilenmemeli
            {
                "Turbine": "WTG02",
                "Category": "Manufacturer",
                "Event": 104,
                "Event text": "Other Turbine",
                "Time from": pd.Timestamp("2026-10-11 00:00:00"),
                "Time to": pd.Timestamp("2026-10-11 02:00:00"),
                "Duration (Min)": 120.0,
                "Lost kWh": 300.0,
                "Calculated Lost kWh (Selected)": 300.0,
            },
        ]
    )

    df_out = svc.apply_major_downtime_overrides(df_raw, "2 - Bandirma WPP")

    # Event 103 (tamamen içeride) yok olmalı
    assert 103 not in df_out["Event"].tolist()
    # Event 102 kırpılmış olmalı (120 dk, 200 kWh)
    ev102 = df_out[df_out["Event"] == 102].iloc[0]
    assert abs(ev102["Duration (Min)"] - 120.0) < 1e-3
    assert abs(ev102["Calculated Lost kWh (Selected)"] - 200.0) < 1e-3
    assert ev102["Time to"] == pd.Timestamp("2026-10-10 10:00:00")
    # Majör duruş satırı eklenmiş olmalı (48 saat = 2880 dk, 12000 kWh)
    maj_rows = df_out[df_out["Event"].astype(str).str.startswith("MAJÖR-")]
    assert len(maj_rows) == 1
    assert abs(maj_rows.iloc[0]["Duration (Min)"] - 2880.0) < 1e-3
    assert abs(maj_rows.iloc[0]["Calculated Lost kWh (Selected)"] - 12000.0) < 1e-3
    # WTG02 dokunulmamış olmalı
    assert len(df_out[df_out["Turbine"] == "WTG02"]) == 1


def test_ongoing_major_downtime_extends_to_now(tmp_path: Path, monkeypatch):
    test_db = tmp_path / "major_ong.db"
    monkeypatch.setattr(repo, "MAJOR_DB_PATH", test_db)
    monkeypatch.setattr(repo, "_SCHEMA_READY", False)

    repo.upsert_major_downtime(
        {
            "plant_id": "2 - Bandirma WPP",
            "turbine": "WTG03",
            "component": "Generator (Jeneratör)",
            "damage_reason": "Stator sargı arızası",
            "start_ts": "2026-11-27 10:00:00",
            "end_ts": None,
            "is_ongoing": 1,
            "manual_lost_kwh": 5000.0,
        },
        db_path=test_db,
    )

    fixed_now = datetime.datetime(2026, 11, 28, 10, 0, 0)
    df_sum = svc.get_major_downtimes_summary_for_period(
        "2 - Bandirma WPP",
        datetime.date(2026, 11, 27),
        datetime.date(2026, 11, 28),
        now_dt=fixed_now,
    )
    assert len(df_sum) == 1
    assert abs(df_sum.iloc[0]["Dönem İçi Duruş (Saat)"] - 24.0) < 1e-2
    assert "Devam Ediyor" in df_sum.iloc[0]["Bitiş"]


def test_derate_record_does_not_override_stop_events_and_supports_custom_kw(tmp_path: Path, monkeypatch):
    test_db = tmp_path / "major_derate.db"
    monkeypatch.setattr(repo, "MAJOR_DB_PATH", test_db)
    monkeypatch.setattr(repo, "_SCHEMA_READY", False)

    repo.upsert_major_downtime(
        {
            "plant_id": "9 - Saros WPP",
            "turbine": "WTG04",
            "component": "Main Bearing (Ana Rulman)",
            "event_type": "Güç Kısıtı (Derate)",
            "power_limit_kw": 2000.0,
            "damage_reason": "CMS nedeniyle 2000 kW kısıt",
            "start_ts": "2026-10-01 00:00:00",
            "end_ts": "2026-10-05 00:00:00",
            "is_ongoing": 0,
            "manual_lost_kwh": 3500.0,
        },
        db_path=test_db,
    )

    df_raw = pd.DataFrame(
        [
            {
                "Turbine": "WTG04",
                "Category": "Manufacturer",
                "Event": 501,
                "Event text": "Short Trip",
                "Time from": pd.Timestamp("2026-10-02 10:00:00"),
                "Time to": pd.Timestamp("2026-10-02 12:00:00"),
                "Duration (Min)": 120.0,
                "Lost kWh": 300.0,
                "Calculated Lost kWh (Selected)": 300.0,
            }
        ]
    )
    df_out = svc.apply_major_downtime_overrides(df_raw, "9 - Saros WPP")
    # Güç Kısıtı (Derate) ham duruş eventini EZMEMELİ
    assert 501 in df_out["Event"].tolist()
    assert len(df_out) == 1

    df_sum = svc.get_major_downtimes_summary_for_period(
        "9 - Saros WPP", datetime.date(2026, 10, 1), datetime.date(2026, 10, 5)
    )
    assert len(df_sum) == 1
    assert "2000 kW" in df_sum.iloc[0]["Tip"]
    assert df_sum.iloc[0]["Dönem İçi Duruş (Saat)"] == 0.0
    assert abs(df_sum.iloc[0]["Dönem İçi Kısıt (Saat)"] - 96.0) < 1e-2
