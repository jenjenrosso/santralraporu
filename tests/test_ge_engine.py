"""
Faz 6 (GE / Saros) Doğrulama Testleri:
- GEEngine kayıt ve sözleşme testleri (9 - Saros WPP)
- Pass 1 (Cascade + EVENT_411 + EVENT_003 Manual Stop), Pass 1.5 (Trailing OFFs),
  Pass 2 (5 sn Bounce), Pass 3 (Kapanmamış arıza)
- Gerçek Saros Event Log (10).xlsx dosyası ile uçtan uca test (mevcutsa)
"""

import glob
import io
import openpyxl
import pandas as pd
import pytest

from processing.downtime import (
    TurbineOwnershipError,
    get_engine,
    list_engines_for_plant,
)
from processing.downtime.engines.ge import GEEngine


def _make_ge_event_excel(rows) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Event Log"
    ws.cell(2, 1, "Event Log")
    headers = ["System", "Timestamp", "Status", "Name", "Description", "Category", "Event Type"]
    for c_i, h in enumerate(headers, start=1):
        ws.cell(12, c_i, h)
    for r_i, r in enumerate(rows, start=13):
        for c_i, v in enumerate(r, start=1):
            ws.cell(r_i, c_i, v)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_ge_engine_registered_and_ready_in_saros():
    items = list_engines_for_plant("9 - Saros WPP")
    assert len(items) == 1
    assert items[0]["oem"] == "GE"
    assert items[0]["ready"] is True
    assert items[0]["turbine_count"] == 27
    assert isinstance(get_engine("GE"), GEEngine)


def test_ge_engine_cascade_bounce_manual_stop_and_event_411():
    raw_bytes = _make_ge_event_excel([
        # Normal Information -> filtrelenmeli
        ("T01", "2026-11-20 08:00:00", "ON", "EVENT_166", "Normal operation", "No Fault", "Information"),
        # 1. Cascade + 4 sn bounce birleştirme -> tek duruş [09:00:00 .. 09:15:04]
        ("T01", "2026-11-20 09:00:00", "ON", "EVENT_102", "Pitch fault", "Turbine", "Fault"),
        ("T01", "2026-11-20 09:02:00", "ON", "EVENT_105", "Secondary alarm", "Turbine", "Fault"),
        ("T01", "2026-11-20 09:05:00", "OFF", "EVENT_105", "Secondary alarm", "Turbine", "Fault"),
        ("T01", "2026-11-20 09:10:00", "OFF", "EVENT_102", "Pitch fault", "Turbine", "Fault"),
        ("T01", "2026-11-20 09:10:04", "ON", "EVENT_102", "Pitch fault", "Turbine", "Fault"),
        ("T01", "2026-11-20 09:15:04", "OFF", "EVENT_102", "Pitch fault", "Turbine", "Fault"),
        # 2. Manual Stop (EVENT_003, Event Type=Information) -> dahil edilmeli
        ("T02", "2026-11-20 10:00:00", "ON", "EVENT_003", "Manual Stop", "No Fault", "Information"),
        ("T02", "2026-11-20 10:30:00", "OFF", "EVENT_003", "Manual Stop", "No Fault", "Information"),
        # 3. EVENT_411 şebeke toparlanma modu + kapanmamış arıza olmamalı
        ("T03", "2026-11-20 11:00:00", "ON", "EVENT_201", "Grid loss", "Grid", "Safety Critical fault"),
        ("T03", "2026-11-20 11:10:00", "OFF", "EVENT_411", "Grid restored", "Grid", "Fault"),
        ("T03", "2026-11-20 11:11:00", "ON", "EVENT_202", "PLC boot", "Grid", "Fault"),
        ("T03", "2026-11-20 11:12:00", "OFF", "EVENT_202", "PLC boot", "Grid", "Fault"),
    ])

    eng = get_engine("GE")
    res = eng.run({"alarm_log": raw_bytes}, plant_name="9 - Saros WPP")
    df = res.df_events

    assert len(df) == 3
    t01 = df[df["Turbine"] == "WTG01"].iloc[0]
    assert pd.Timestamp(t01["Time from"]) == pd.Timestamp("2026-11-20 09:00:00")
    assert pd.Timestamp(t01["Time to"]) == pd.Timestamp("2026-11-20 09:15:04")
    assert t01["Duration"] == "00:15:04"

    t02 = df[df["Turbine"] == "WTG02"].iloc[0]
    assert t02["Event"] == "EVENT_003"
    assert t02["Duration"] == "00:30:00"

    t03 = df[df["Turbine"] == "WTG03"].iloc[0]
    assert pd.Timestamp(t03["Time from"]) == pd.Timestamp("2026-11-20 11:00:00")
    assert pd.Timestamp(t03["Time to"]) == pd.Timestamp("2026-11-20 11:12:00")


def test_ge_engine_blocks_unknown_turbine_in_saros():
    raw_bytes = _make_ge_event_excel([
        ("T99", "2026-11-20 10:00:00", "ON", "EVENT_102", "Pitch fault", "Turbine", "Fault"),
        ("T99", "2026-11-20 10:10:00", "OFF", "EVENT_102", "Pitch fault", "Turbine", "Fault"),
    ])
    eng = get_engine("GE")
    with pytest.raises(TurbineOwnershipError) as exc:
        eng.run({"alarm_log": raw_bytes}, plant_name="9 - Saros WPP")
    assert "WTG99" in exc.value.invalid_turbines


def test_ge_engine_state_machine_triple_signature_and_orphan_carryover():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Event Log"
    ws.cell(2, 1, "Event Log")
    ws.cell(3, 1, "Start Time:10/1/2026    End Time:11/1/2026")
    headers = ["System", "Timestamp", "Status", "Name", "Description", "Category", "Event Type", "Power (kW)"]
    for c_i, h in enumerate(headers, start=1):
        ws.cell(12, c_i, h)
    rows = [
        ("T07", "2026-10-05 10:00:00", "ON", "EVENT_351", "Service idle command with fault", "Turbine", "Fault", 0.0),
        ("T07", "2026-10-10 10:00:00", "ON", "EVENT_181", "Spinning position", "No Fault", "Information", 1.5),
        ("T10", "2026-10-01 04:00:00", "OFF", "EVENT_351", "Service idle command with fault", "Turbine", "Fault", 0.0),
        ("T10", "2026-10-01 04:00:00", "ON", "EVENT_006", "System OK", "No Fault", "Information", 0.0),
        ("T10", "2026-10-02 00:00:00", "ON", "EVENT_183", "Load operation", "No Fault", "Information", 3200.0),
        # T11: Harici TEİAŞ/YAT durdurma (EVENT_965) ayrı kategoride izlenmeli
        ("T11", "2026-10-05 14:00:00", "ON", "EVENT_965", "Demand to stop by an external device", "Grid", "Information", 0.0),
        ("T11", "2026-10-05 15:30:00", "OFF", "EVENT_965", "Demand to stop by an external device", "Grid", "Information", 0.0),
    ]
    for r_i, r in enumerate(rows, start=13):
        for c_i, v in enumerate(r, start=1):
            ws.cell(r_i, c_i, v)
    buf = io.BytesIO()
    wb.save(buf)

    res = get_engine("GE").run({"alarm_log": buf.getvalue()}, plant_name="9 - Saros WPP")
    df = res.df_events

    t07 = df[df["Turbine"] == "WTG07"].iloc[0]
    assert pd.Timestamp(t07["Time from"]) == pd.Timestamp("2026-10-01 00:00:00")
    assert pd.Timestamp(t07["Time to"]) == pd.Timestamp("2026-11-01 00:00:00")

    t10 = df[df["Turbine"] == "WTG10"].iloc[0]
    assert pd.Timestamp(t10["Time from"]) == pd.Timestamp("2026-10-01 00:00:00")
    assert pd.Timestamp(t10["Time to"]) == pd.Timestamp("2026-10-01 04:00:00")
    assert t10["Duration"] == "04:00:00"

    t11 = df[df["Turbine"] == "WTG11"].iloc[0]
    assert t11["Event"] == "EVENT_965"
    assert t11["Category"] == "Demand / Harici Kısıtlama (TEİAŞ/YAT)"
    assert t11["Duration"] == "01:30:00"


def test_ge_engine_real_saros_event_log_10():
    matches = glob.glob(r"C:\Users\mskaraoglu\Downloads\*\santral*\saros\Event Log (10).xlsx")
    if not matches:
        pytest.skip("Gerçek Saros Event Log (10).xlsx bulunamadı.")

    with open(matches[0], "rb") as f:
        raw_bytes = f.read()

    eng = get_engine("GE")
    res = eng.run({"alarm_log": raw_bytes}, plant_name="9 - Saros WPP")
    df = res.df_events
    assert not df.empty
    assert set(df["Turbine"].unique()).issubset({f"WTG{i:02d}" for i in range(1, 28)})
    print(f"Real Saros Event Log (10) merged events: {len(df)}")
