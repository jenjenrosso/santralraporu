"""
Faz 2 Doğrulama Testleri:
- GamesaAutologEngine kayıt ve sözleşme testleri
- Kıyıköy gerçek veri parite testi (6.545 olay, mevcutsa)
- Türbin sahiplik doğrulaması (WTG15 Vestas türbini Gamesa'ya verilirse durur)
"""

import io
from pathlib import Path
import pandas as pd
import pytest

from processing.downtime import (
    TurbineOwnershipError,
    get_engine,
    list_engines_for_plant,
)
from processing.downtime.engines.gamesa import GamesaAutologEngine


def _make_autolog_excel(rows):
    df = pd.DataFrame(rows)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="KIYIKOY", index=False)
    return buf.getvalue()


def test_gamesa_engine_registered_and_ready_in_kiyikoy():
    items = {x["oem"]: x for x in list_engines_for_plant("6 - Kiyikoy WPP")}
    assert items["Gamesa"]["ready"] is True
    assert items["Gamesa"]["engine_version"] == "2.0.0-autolog"

    eng = get_engine("Gamesa")
    assert isinstance(eng, GamesaAutologEngine)
    keys = [spec.key for spec in eng.required_inputs()]
    assert keys == ["alarm_log", "wind_speed"]


def test_gamesa_engine_bat_shield_split_and_no_comm_filter():
    raw_bytes = _make_autolog_excel([
        {"Device": "T01", "Start Date": "14.10.2026 10:00:00", "End Date": "14.10.2026 10:10:00", "Category": "State", "Event": "Windturbine RUNNING", "Subevent": ""},
        {"Device": "T01", "Start Date": "14.10.2026 10:10:00", "End Date": "14.10.2026 10:20:00", "Category": "State", "Event": "WTG paused by Bat Shield", "Subevent": ""},
        {"Device": "T01", "Start Date": "14.10.2026 10:20:00", "End Date": "14.10.2026 10:35:00", "Category": "Alarm", "Event": "501 - Pitch Fault", "Subevent": ""},
        {"Device": "T01", "Start Date": "14.10.2026 10:35:00", "End Date": "14.10.2026 11:00:00", "Category": "State", "Event": "Windturbine RUNNING", "Subevent": ""},
        # Saf haberleşme penceresi -> elenmeli
        {"Device": "T01", "Start Date": "14.10.2026 11:00:05", "End Date": "14.10.2026 11:05:00", "Category": "State", "Event": "No communicate with WTG", "Subevent": ""},
        {"Device": "T01", "Start Date": "14.10.2026 11:05:00", "End Date": "14.10.2026 11:30:00", "Category": "State", "Event": "Windturbine RUNNING", "Subevent": ""},
    ])

    eng = get_engine("Gamesa")
    res = eng.run({"alarm_log": raw_bytes}, plant_name="6 - Kiyikoy WPP")
    df = res.df_events

    assert len(df) == 2
    assert list(df["Turbine"].unique()) == ["WTG01"]
    assert pd.Timestamp(df.iloc[0]["Time to"]) == pd.Timestamp("2026-10-14 10:20:00")
    assert int(float(df.iloc[1]["Event"])) == 501


def test_gamesa_engine_blocks_vestas_turbine_in_kiyikoy():
    raw_bytes = _make_autolog_excel([
        {"Device": "T15", "Start Date": "2026-10-04 10:00:00", "End Date": "2026-10-04 10:10:00", "Category": "State", "Event": "Windturbine RUNNING", "Subevent": ""},
        {"Device": "T15", "Start Date": "2026-10-04 10:10:00", "End Date": "2026-10-04 10:20:00", "Category": "Alarm", "Event": "501 - Pitch Fault", "Subevent": ""},
        {"Device": "T15", "Start Date": "2026-10-04 10:20:00", "End Date": "2026-10-04 10:30:00", "Category": "State", "Event": "Windturbine RUNNING", "Subevent": ""},
    ])
    eng = get_engine("Gamesa")
    with pytest.raises(TurbineOwnershipError) as exc:
        eng.run({"alarm_log": raw_bytes}, plant_name="6 - Kiyikoy WPP")
    assert "WTG15" in exc.value.invalid_turbines


def test_gamesa_engine_kiyikoy_real_file_parity_6545():
    real_path = Path(r"C:\Users\mskaraoglu\Downloads\geçici\readyFileName_Full AWS (1).xlsx")
    if not real_path.exists():
        pytest.skip("Gerçek Kıyıköy Autolog dosyası bulunamadı.")

    eng = get_engine("Gamesa")
    res = eng.run(
        {"alarm_log": real_path.read_bytes()},
        plant_name="6 - Kiyikoy WPP",
        file_name=real_path.name,
    )
    assert len(res.df_events) == 6545
    assert set(res.df_events["Turbine"].unique()).issubset({f"WTG{i:02d}" for i in range(1, 15)})
