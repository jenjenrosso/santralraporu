# -*- coding: utf-8 -*-
"""Düşük bellekli (sütun projeksiyonlu + türbin/yıl parçalı) günlük özet üreticisi testleri."""
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from loaders.daily_summary_builder import (
    _build_daily_summary_from_parquet_low_mem,
    _select_daily_summary_scada_cols,
    build_daily_summary,
)


def _sample_curves():
    ws = np.linspace(0.0, 25.0, 26)
    pw = np.clip((ws - 3.0) * 350.0, 0.0, 3450.0)
    pw[ws < 3.0] = 0.0
    return (
        {"WTG01": "C1", "WTG02": "C1"},
        {"C1": pd.DataFrame({"WindSpeed": ws, "Power_kW": pw})},
        {
            "WTG01": {"capacity_kw": 3450, "oem": "Vestas", "total_hub_altitude_m": 500.0},
            "WTG02": {"capacity_kw": 3450, "oem": "Vestas", "total_hub_altitude_m": 500.0},
        },
    )


def test_select_daily_summary_scada_cols_drops_unused_sensors(tmp_path):
    df = pd.DataFrame(
        {
            "PCTimeStamp": pd.date_range("2026-01-01", periods=6, freq="10min"),
            "Turbine": ["WTG01"] * 6,
            "ActivePower_kW": [1000.0] * 6,
            "WindSpeed_ms": [8.0] * 6,
            "AmbientTemp_C": [12.0] * 6,
            "GearboxBearingTemp": [55.0] * 6,
            "GeneratorPhase1Temp": [60.0] * 6,
            "PitchAngleA": [1.2] * 6,
            "YawPosition": [180.0] * 6,
            "RotorRPM": [12.5] * 6,
            "ActivePowerLimit_kW": [3450.0] * 6,
            "External Power Limit": [3450.0] * 6,
            "Internal Power Limit": [3450.0] * 6,
            "HourCounters Average Run Avg.": [600.0] * 6,
            "Gap_Filled": [False] * 6,
        }
    )
    p = tmp_path / "scada.parquet"
    df.to_parquet(p, index=False)
    pf = pq.ParquetFile(p)
    keep, t_col, has_turb = _select_daily_summary_scada_cols(pf.schema_arrow)

    assert t_col == "PCTimeStamp"
    assert has_turb is True
    for req in (
        "PCTimeStamp",
        "Turbine",
        "ActivePower_kW",
        "WindSpeed_ms",
        "AmbientTemp_C",
        "ActivePowerLimit_kW",
        "External Power Limit",
        "Internal Power Limit",
        "HourCounters Average Run Avg.",
        "Gap_Filled",
    ):
        assert req in keep
    for unused in ("GearboxBearingTemp", "GeneratorPhase1Temp", "PitchAngleA", "YawPosition", "RotorRPM"):
        assert unused not in keep


def test_chunked_turbine_build_exact_parity_with_missing_day_grid(tmp_path):
    """WTG02'nin 2. günde hiç SCADA satırı olmadığı ama Event kaydı olduğu durumda
    parçalı (türbin bazlı) üretim ile tek parça build_daily_summary birebir eşit olmalı."""
    mapping, curves, meta = _sample_curves()

    ts_day1 = pd.date_range("2026-01-01 00:00", periods=144, freq="10min")
    ts_day2 = pd.date_range("2026-01-02 00:00", periods=144, freq="10min")

    df_t1 = pd.DataFrame(
        {
            "PCTimeStamp": ts_day1.append(ts_day2),
            "Turbine": "WTG01",
            "ActivePower_kW": 1500.0,
            "WindSpeed_ms": 8.0,
            "AmbientTemp_C": 15.0,
            "UnusedSensor1": 99.0,
            "UnusedSensor2": 42.0,
        }
    )
    # WTG02 yalnızca 1. günde SCADA veriyor; 2. günde tam gün haberleşme/duruşta
    df_t2 = pd.DataFrame(
        {
            "PCTimeStamp": ts_day1,
            "Turbine": "WTG02",
            "ActivePower_kW": 1200.0,
            "WindSpeed_ms": 7.5,
            "AmbientTemp_C": 15.0,
            "UnusedSensor1": 88.0,
            "UnusedSensor2": 11.0,
        }
    )
    df_scada = pd.concat([df_t1, df_t2], ignore_index=True)
    p = tmp_path / "scada.parquet"
    df_scada.to_parquet(p, index=False)

    df_event = pd.DataFrame(
        {
            "Turbine": ["WTG02", "WTG01"],
            "Time from": [pd.Timestamp("2026-01-02 02:00"), pd.Timestamp("2026-01-01 06:00")],
            "Time to": [pd.Timestamp("2026-01-02 10:00"), pd.Timestamp("2026-01-01 08:00")],
            "Category": ["Fault", "Curtailment"],
            "Event text": ["Gearbox fault", "YAT Talimatı"],
        }
    )

    ref = build_daily_summary("TestPlant", df_scada, df_event=df_event, mapping=mapping, curves=curves, turbine_meta=meta)
    low = _build_daily_summary_from_parquet_low_mem(
        "TestPlant",
        str(p),
        df_event=df_event,
        mapping=mapping,
        curves=curves,
        turbine_meta=meta,
        chunk_row_threshold=10,
    )

    ref = ref.sort_values(["Date", "Turbine"]).reset_index(drop=True)
    low = low.sort_values(["Date", "Turbine"]).reset_index(drop=True)
    assert len(low) == len(ref) == 4
    assert list(low.columns) == list(ref.columns)

    # WTG02'nin SCADA'sız 2. günündeki 8 saatlik arıza saati ve Fault_Count korunmuş olmalı
    row_t2_d2 = low[(low["Turbine"] == "WTG02") & (low["Date"] == pd.Timestamp("2026-01-02").date())].iloc[0]
    assert row_t2_d2["Down_Hours"] == 8.0
    assert row_t2_d2["Fault_Count"] == 1

    for col in ref.columns:
        if col == "Has_Run_Counter":
            assert low[col].fillna(False).astype(bool).tolist() == ref[col].fillna(False).astype(bool).tolist()
        elif pd.api.types.is_numeric_dtype(ref[col]):
            np.testing.assert_allclose(
                pd.to_numeric(low[col], errors="coerce").to_numpy(dtype=float),
                pd.to_numeric(ref[col], errors="coerce").to_numpy(dtype=float),
                rtol=0.0,
                atol=1e-9,
                equal_nan=True,
                err_msg=f"Sütun farkı: {col}",
            )
        else:
            assert low[col].astype(str).tolist() == ref[col].astype(str).tolist(), f"Sütun farkı: {col}"


def test_chunked_year_fallback_single_turbine_exact_parity(tmp_path):
    """Tek türbinli çok yıllık büyük SCADA dosyasında yıl-bazlı parçalı üretim
    tek parça build_daily_summary ile birebir eşit olmalı."""
    mapping, curves, meta = _sample_curves()
    ts_2025 = pd.date_range("2025-12-31 00:00", periods=144, freq="10min")
    ts_2026 = pd.date_range("2026-01-01 00:00", periods=144, freq="10min")
    df_scada = pd.DataFrame(
        {
            "PCTimeStamp": ts_2025.append(ts_2026),
            "Turbine": "WTG01",
            "ActivePower_kW": 1800.0,
            "WindSpeed_ms": 8.5,
            "AmbientTemp_C": 10.0,
            "ExtraCol": 123.0,
        }
    )
    p = tmp_path / "single_turb.parquet"
    df_scada.to_parquet(p, index=False)

    df_event = pd.DataFrame(
        {
            "Turbine": ["WTG01"],
            "Time from": [pd.Timestamp("2025-12-31 22:00")],
            "Time to": [pd.Timestamp("2026-01-01 04:00")],
            "Category": ["Fault"],
            "Event text": ["Yılbaşı geçiş arızası"],
        }
    )

    ref = build_daily_summary("TestPlant", df_scada, df_event=df_event, mapping=mapping, curves=curves, turbine_meta=meta)
    low = _build_daily_summary_from_parquet_low_mem(
        "TestPlant",
        str(p),
        df_event=df_event,
        mapping=mapping,
        curves=curves,
        turbine_meta=meta,
        chunk_row_threshold=10,
    )

    ref = ref.sort_values(["Date", "Turbine"]).reset_index(drop=True)
    low = low.sort_values(["Date", "Turbine"]).reset_index(drop=True)
    assert len(low) == len(ref) == 2
    for col in ref.columns:
        if col == "Has_Run_Counter":
            assert low[col].fillna(False).astype(bool).tolist() == ref[col].fillna(False).astype(bool).tolist()
        elif pd.api.types.is_numeric_dtype(ref[col]):
            np.testing.assert_allclose(
                pd.to_numeric(low[col], errors="coerce").to_numpy(dtype=float),
                pd.to_numeric(ref[col], errors="coerce").to_numpy(dtype=float),
                rtol=0.0,
                atol=1e-9,
                equal_nan=True,
                err_msg=f"Sütun farkı: {col}",
            )
