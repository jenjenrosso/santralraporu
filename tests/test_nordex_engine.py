"""Nordex Duruş Elleçleme Motoru (Faz 7 — Pelit RES) doğrulama testleri."""

import io
import os

import pandas as pd
import pytest

from processing.downtime.base import TurbineOwnershipError
from processing.downtime.engines.nordex import (
    NordexEngine,
    _build_serial_to_wtg_map,
    normalize_nordex_turbine,
)
from processing.downtime.registry import get_engine, list_engines_for_plant


def _to_excel_bytes(df: pd.DataFrame, sheet_name: str = "Ham data") -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name=sheet_name, index=False)
    return buf.getvalue()


def test_nordex_engine_registered_and_ready_in_pelit():
    items = list_engines_for_plant("10 - Pelit WPP")
    assert len(items) == 1
    assert items[0]["oem"] == "Nordex"
    assert items[0]["ready"] is True
    assert items[0]["turbine_count"] == 14
    assert get_engine("Nordex").ready is True


def test_nordex_turbine_normalization():
    assert normalize_nordex_turbine("14WEA94989") == "WTG14"
    assert normalize_nordex_turbine("01WEA94976") == "WTG01"
    assert normalize_nordex_turbine("01/94976 N163d") == "WTG01"
    # Balabanli: Nordex yerel kodu 01WEA94469 olsa bile serial_number (94469) -> WTG26 eşleşmeli
    bal_map = _build_serial_to_wtg_map("1 - Balabanli WPP")
    assert normalize_nordex_turbine("01WEA94469", serial_map=bal_map) == "WTG26"
    assert normalize_nordex_turbine("94470", serial_map=bal_map) == "WTG30"


def test_nordex_dedup_cascade_and_pretrigger_window():
    rows = [
        # 14WEA94989: 07:19:11 FM0 OFF + FE6 + kaskad + 08:40:47 FM0 ON (çift satırlarla)
        ("14WEA94989", "2026-07-03 07:19:11", -1, "FM0", "WTG System ok", "ALM", "OFF"),
        ("14WEA94989", "2026-07-03 07:19:11", -1, "FM0", "WTG System ok", "ALM", "OFF"),
        ("14WEA94989", "2026-07-03 07:19:11", -1, "FE6", "HMI WTG Manual Stop", "ALM", "ON"),
        ("14WEA94989", "2026-07-03 07:19:11", -1, "FE6", "HMI WTG Manual Stop", "ALM", "ON"),
        ("14WEA94989", "2026-07-03 07:51:54", 0, "FE10", "PLC Memory Reset", "ALM", "ON"),
        ("14WEA94989", "2026-07-03 07:55:35", 0, "FE11", "PLC Reboot active", "ALM", "ON"),
        ("14WEA94989", "2026-07-03 08:40:47", 0, "FM0", "WTG System ok", "ALM", "ON"),
        ("14WEA94989", "2026-07-03 08:40:47", 0, "FM0", "WTG System ok", "ALM", "ON"),
        # 01WEA94976: FE6, FM0 OFF'tan 2 sn önce düşüyor
        ("01WEA94976", "2026-06-03 06:28:41", -1, "FE6", "HMI WTG Manual Stop", "ALM", "ON"),
        ("01WEA94976", "2026-06-03 06:28:43", -1, "FM0", "WTG System ok", "ALM", "OFF"),
        ("01WEA94976", "2026-06-03 08:11:46", -1, "FE2006", "PIT Tower damp triggered", "ALM", "ON"),
        ("01WEA94976", "2026-06-03 08:11:57", -1, "FM0", "WTG System ok", "ALM", "ON"),
    ]
    df = pd.DataFrame(rows, columns=["index", "date", "oper", "name", "message", "group", "status"])
    raw = _to_excel_bytes(df)

    eng = NordexEngine()
    res = eng.run({"alarm_log": raw}, plant_name="10 - Pelit WPP")
    ev = res.df_events

    assert len(ev) == 2
    r1 = ev[ev["Turbine"] == "WTG01"].iloc[0]
    assert r1["Event"] == "FE6"
    assert r1["Time from"] == pd.Timestamp("2026-06-03 06:28:41")
    assert r1["Time to"] == pd.Timestamp("2026-06-03 08:11:57")

    r14 = ev[ev["Turbine"] == "WTG14"].iloc[0]
    assert r14["Event"] == "FE6"
    assert r14["Time from"] == pd.Timestamp("2026-07-03 07:19:11")
    assert r14["Time to"] == pd.Timestamp("2026-07-03 08:40:47")
    assert r14["Duration"] == "01:21:36"


def test_nordex_blocks_wrong_plant_ownership():
    df = pd.DataFrame(
        [
            ("14WEA94989", "2026-07-03 07:19:11", -1, "FM0", "WTG System ok", "ALM", "OFF"),
            ("14WEA94989", "2026-07-03 07:19:11", -1, "FE6", "HMI WTG Manual Stop", "ALM", "ON"),
            ("14WEA94989", "2026-07-03 08:40:47", 0, "FM0", "WTG System ok", "ALM", "ON"),
        ],
        columns=["index", "date", "oper", "name", "message", "group", "status"],
    )
    with pytest.raises(TurbineOwnershipError):
        NordexEngine().run({"alarm_log": _to_excel_bytes(df)}, plant_name="9 - Saros WPP")


def test_nordex_real_pelit_ekim_2026_golden():
    path = r"C:\Users\mskaraoglu\Downloads\geçici\santral raporu final hedef\tüm sahalar\Pelit Ekim-2026.xlsx"
    if not os.path.exists(path):
        pytest.skip("Gerçek Pelit Ekim-2026.xlsx dosyası bulunamadı.")

    with open(path, "rb") as f:
        raw = f.read()

    res = NordexEngine().run({"alarm_log": raw}, plant_name="10 - Pelit WPP")
    ev = res.df_events
    assert not ev.empty
    assert ev["Turbine"].nunique() == 14
    # Ham data'da 2399 tekil FM0 OFF penceresi var; çıktı ~2380-2405 aralığında olmalı
    assert 2350 <= len(ev) <= 2420
