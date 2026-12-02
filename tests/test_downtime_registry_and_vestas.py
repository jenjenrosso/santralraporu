"""
Faz 1 Doğrulama Testleri:
- Çoklu OEM İskelet (Registry, Saha Bazlı Üretici Filtreleme, Türbin Sahiplik Doğrulaması)
- VestasEngine (Mevcut process_event_data ile birebir diff=0 uyumluluğu)
"""

import io
import pandas as pd
import pytest

from loaders.event_processor import process_event_data
from processing.downtime import (
    PlaceholderEngine,
    TurbineOwnershipError,
    get_engine,
    list_engines_for_plant,
    validate_turbine_ownership,
)
from processing.downtime.engines.vestas import VestasEngine


def test_list_engines_for_kiyikoy_only_shows_gamesa_and_vestas():
    items = list_engines_for_plant("6 - Kiyikoy WPP")
    oems = [x["oem"] for x in items]
    assert oems == ["Gamesa", "Vestas"]

    by_oem = {x["oem"]: x for x in items}
    assert by_oem["Gamesa"]["turbine_count"] == 14
    assert by_oem["Gamesa"]["turbines"][0] == "WTG01"
    assert by_oem["Gamesa"]["turbines"][-1] == "WTG14"
    assert set(by_oem["Gamesa"]["models"]) == {"G90", "G97"}

    assert by_oem["Vestas"]["turbine_count"] == 20
    assert by_oem["Vestas"]["turbines"][0] == "WTG15"
    assert by_oem["Vestas"]["turbines"][-1] == "WTG34"
    assert by_oem["Vestas"]["models"] == ["V136"]
    assert by_oem["Vestas"]["ready"] is True


def test_list_engines_for_single_oem_plant_bandirma():
    items = list_engines_for_plant("2 - Bandirma WPP")
    assert len(items) == 1
    assert items[0]["oem"] == "Vestas"
    assert items[0]["turbine_count"] == 29
    assert items[0]["ready"] is True


def test_list_engines_for_balabanli_shows_nordex_ready_and_siemens_not_ready():
    items = list_engines_for_plant("1 - Balabanli WPP")
    by_oem = {x["oem"]: x for x in items}
    assert list(by_oem.keys()) == ["Nordex", "Siemens"]
    assert by_oem["Nordex"]["ready"] is True
    assert by_oem["Siemens"]["ready"] is False
    eng_siemens = get_engine("Siemens")
    assert isinstance(eng_siemens, PlaceholderEngine)
    with pytest.raises(NotImplementedError):
        eng_siemens.run({})


def test_turbine_ownership_validation_blocks_mismatch():
    df_mixed = pd.DataFrame(
        [
            {"Turbine": "WTG01", "Time from": "2026-10-01 00:00:00", "Time to": "2026-10-01 01:00:00"},
            {"Turbine": "WTG15", "Time from": "2026-10-01 02:00:00", "Time to": "2026-10-01 03:00:00"},
        ]
    )
    ok_gamesa, bad_gamesa, msg_g = validate_turbine_ownership(df_mixed, "6 - Kiyikoy WPP", "Gamesa")
    assert ok_gamesa is False
    assert bad_gamesa == ["WTG15"]
    assert "Vestas" in msg_g

    ok_vestas, bad_vestas, msg_v = validate_turbine_ownership(df_mixed, "6 - Kiyikoy WPP", "Vestas")
    assert ok_vestas is False
    assert bad_vestas == ["WTG01"]
    assert "Gamesa" in msg_v

    df_vestas_only = df_mixed[df_mixed["Turbine"] == "WTG15"].copy()
    ok_only, bad_only, _ = validate_turbine_ownership(df_vestas_only, "6 - Kiyikoy WPP", "Vestas")
    assert ok_only is True
    assert bad_only == []


def test_vestas_engine_parity_exact_match_with_legacy_process_event_data():
    df_raw = pd.DataFrame(
        [
            {
                "Turbine": "WTG15",
                "Category": "Technical Fault",
                "Event": "102",
                "Event text": "Pitch error",
                "Time from": "2026-10-05 10:00:00",
                "Time to": "2026-10-05 10:15:00",
                "Duration": "00:15:00",
                "Lost kWh": 125.5,
            },
            {
                "Turbine": "WTG15",
                "Category": None,
                "Event": None,
                "Event text": None,
                "Time from": "2026-10-05 10:20:00",
                "Time to": "2026-10-05 10:25:00",
                "Duration": "00:05:00",
                "Lost kWh": 40.0,
            },
            {
                "Turbine": "WTG16",
                "Category": "Curtailment",
                "Event": "200",
                "Event text": "Grid curtailment",
                "Time from": "2026-10-05 12:00:00",
                "Time to": "2026-10-05 13:00:00",
                "Duration": "01:00:00",
                "Lost kWh": 450.0,
            },
        ]
    )

    expected = process_event_data(df_raw.copy(), skip_merge=False)

    # 1. DataFrame üzerinden
    engine = VestasEngine()
    res_df = engine.run_dataframe(df_raw, plant_name="6 - Kiyikoy WPP", validate_ownership=True)
    pd.testing.assert_frame_equal(res_df.df_events, expected)

    # 2. Excel baytları üzerinden
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df_raw.to_excel(writer, sheet_name="Event", index=False)
    excel_bytes = buf.getvalue()
    expected_from_excel = process_event_data(pd.read_excel(io.BytesIO(excel_bytes), sheet_name="Event"), skip_merge=False)
    res_bytes = engine.run({"alarm_log": excel_bytes}, plant_name="6 - Kiyikoy WPP")
    pd.testing.assert_frame_equal(res_bytes.df_events, expected_from_excel)

    # 3. Yanlış türbin (Gamesa WTG01) verildiğinde durdurmalı
    df_wrong = df_raw.copy()
    df_wrong.loc[0, "Turbine"] = "WTG01"
    with pytest.raises(TurbineOwnershipError):
        engine.run_dataframe(df_wrong, plant_name="6 - Kiyikoy WPP", validate_ownership=True)
