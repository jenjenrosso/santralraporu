# -*- coding: utf-8 -*-
"""Çoklu-OEM santral veri özeti (Quick View + Segmented Bar) testleri."""

import os
import pandas as pd

from processing.downtime.health_matrix import (
    get_plant_data_summary_by_group,
    get_plant_fleet_groups,
)


def test_multi_oem_summary_separates_dates_rows_and_populated_tags(tmp_path):
    """Vestas'ta dolu olan bir tag Gamesa'da tamamen NaN ise Gamesa tag listesine girmemeli."""
    scada_fp = tmp_path / "scada.parquet"
    event_fp = tmp_path / "event.parquet"

    df_scada = pd.DataFrame({
        "PCTimeStamp": pd.to_datetime([
            "2026-01-01 00:00",
            "2026-10-31 23:50",
            "2026-01-01 00:00",
            "2026-12-01 00:00",
        ]),
        "Turbine": ["WTG01", "WTG02", "WTG15", "WTG16"],
        "ActivePower_kW": [1000.0, 1200.0, 2000.0, 2100.0],
        "WindSpeed_ms": [7.0, 8.0, 7.5, 8.5],
        "Vestas_Only_Tag": [None, None, 1.0, 2.0],
        "Gamesa_Only_Tag": [5.0, 6.0, None, None],
    })
    df_scada.to_parquet(scada_fp, index=False)

    df_event = pd.DataFrame({
        "Turbine": ["WTG01", "WTG15", "WTG16"],
        "Time from": pd.to_datetime(["2026-01-05 10:00", "2026-02-01 08:00", "2026-11-29 12:00"]),
        "Time to": pd.to_datetime(["2026-01-05 12:00", "2026-02-01 09:00", "2026-11-30 00:00"]),
        "Category": ["Owner", "Manufacturer", "Environmental"],
    })
    df_event.to_parquet(event_fp, index=False)

    meta = {
        "Test Multi WPP": {
            "WTG01": {"manufacturer": "Gamesa", "model": "G114", "capacity_kw": 2500},
            "WTG02": {"manufacturer": "Gamesa", "model": "G114", "capacity_kw": 2500},
            "WTG15": {"manufacturer": "Vestas", "model": "V117", "capacity_kw": 3450},
            "WTG16": {"manufacturer": "Vestas", "model": "V117", "capacity_kw": 3450},
        }
    }

    summary = get_plant_data_summary_by_group(
        "Test Multi WPP",
        str(scada_fp),
        str(event_fp),
        metadata=meta,
    )

    assert len(summary["groups"]) == 2
    assert summary["all"]["scada"]["rows"] == 4
    assert summary["all"]["event"]["rows"] == 3

    g_gamesa = summary["by_key"]["Gamesa"]
    g_vestas = summary["by_key"]["Vestas"]

    assert g_gamesa["scada"]["rows"] == 2
    assert g_gamesa["scada"]["max_date"] == pd.Timestamp("2026-10-31 23:50")
    assert "Gamesa_Only_Tag" in g_gamesa["scada"]["tags"]
    assert "Vestas_Only_Tag" not in g_gamesa["scada"]["tags"]
    assert g_gamesa["event"]["rows"] == 1
    assert g_gamesa["event"]["max_date"] == pd.Timestamp("2026-01-05 12:00")

    assert g_vestas["scada"]["rows"] == 2
    assert g_vestas["scada"]["max_date"] == pd.Timestamp("2026-12-01 00:00")
    assert "Vestas_Only_Tag" in g_vestas["scada"]["tags"]
    assert "Gamesa_Only_Tag" not in g_vestas["scada"]["tags"]
    assert g_vestas["event"]["rows"] == 2
    assert g_vestas["event"]["max_date"] == pd.Timestamp("2026-11-30 00:00")


def test_real_kiyikoy_groups_and_summary():
    """Gerçek 6 - Kiyikoy WPP verisinde Gamesa (14) ve Vestas (20) doğru ayrışmalı."""
    groups = get_plant_fleet_groups("6 - Kiyikoy WPP")
    keys = {g["group_key"]: len(g["turbines"]) for g in groups}
    assert keys == {"Gamesa": 14, "Vestas": 20}

    scada_p = os.path.join("data", "santraller", "6 - Kiyikoy WPP", "scada.parquet")
    event_p = os.path.join("data", "santraller", "6 - Kiyikoy WPP", "event.parquet")
    if os.path.exists(scada_p):
        res = get_plant_data_summary_by_group("6 - Kiyikoy WPP", scada_p, event_p)
        assert res["all"]["scada"]["rows"] == (
            res["by_key"]["Gamesa"]["scada"]["rows"] + res["by_key"]["Vestas"]["scada"]["rows"]
        )
        assert len(res["by_key"]["Gamesa"]["scada"]["turbines"]) <= 14
        assert len(res["by_key"]["Vestas"]["scada"]["turbines"]) <= 20


def test_gamesa_xminutals_extracts_nacelle_and_pitch_across_split_sheets(tmp_path):
    """Gamesa XMinutals Excel'deki Nacelle Position ve Pitch Angle (devam sekmesi dahil) korunmalı."""
    import openpyxl
    from processing.scada.gamesa_xminutals import parse_gamesa_xminutals_excel
    from services.ingestion_service import _coalesce_canonical_scada_columns

    fp = tmp_path / "gamesa_xminutals.xlsx"
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "T01"
    ws1.append(["Report: XMinutals"])
    ws1.append([
        "Power Plant",
        "Device",
        "Date",
        "Average Active Power 10M (kW)",
        "Average Ambient Temperature 10M (°C)",
        "Average Wind Speed 10M (m/s)",
    ])
    ws1.append(["KIYIKOY", "T01", "01.01.2026 00:00:00.000", 638.2113, -3.8332, 6.6313])
    ws1.append(["KIYIKOY", "T01", "01.01.2026 00:10:00.000", 693.0597, -3.8522, 7.0423])

    # Yatay taşan devam sekmesi: yalnızca Nacelle Position + Pitch Angle taşısın
    ws2 = wb.create_sheet("T01 (2)")
    ws2.append(["Report: XMinutals"])
    ws2.append([
        "Power Plant",
        "Device",
        "Date",
        "Average Nacelle Position 10M (°)",
        "Average Pitch Angle 10M (°)",
    ])
    ws2.append(["KIYIKOY", "T01", "01.01.2026 00:00:00.000", 323.7983, 0.0185])
    ws2.append(["KIYIKOY", "T01", "01.01.2026 00:10:00.000", 335.4040, -0.2397])
    wb.save(fp)

    df_out, warns = parse_gamesa_xminutals_excel(str(fp))
    assert len(df_out) == 2
    assert set(df_out["Turbine"]) == {"WTG01"}
    assert "WindDir_deg" in df_out.columns
    assert "Blades PitchAngle Avg." in df_out.columns
    assert abs(float(df_out["WindDir_deg"].iloc[0]) - 323.7983) < 1e-4
    assert abs(float(df_out["Blades PitchAngle Avg."].iloc[1]) - (-0.2397)) < 1e-4
    assert any("T01 (2)" in w for w in warns)

    # Coalesce sonrası da korunmalı
    df_coal = _coalesce_canonical_scada_columns(df_out.copy())
    assert "WindDir_deg" in df_coal.columns
    assert "Blades PitchAngle Avg." in df_coal.columns
    assert df_coal["WindDir_deg"].notna().all()
    assert df_coal["Blades PitchAngle Avg."].notna().all()
