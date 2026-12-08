# -*- coding: utf-8 -*-
"""Üretim Tahmini v2 (Saha Gerçekleşme & Yüksek Rüzgâr Duruş Modeli) Birim Testleri."""

import numpy as np
import pandas as pd

from services.forecast_realization import (
    filter_active_power_limit_mask,
    filter_non_weather_events_for_realization,
)
from services.forecast_service import (
    apply_forecast_v2_realization,
    compute_icing_risk_pct,
    icing_band_from_pct,
)


def _make_sample_curve():
    return pd.DataFrame(
        {
            "Wind": [0.0, 3.0, 10.0, 15.0, 20.0, 24.0, 25.0],
            "Power": [0.0, 50.0, 2000.0, 3000.0, 3000.0, 3000.0, 3000.0],
        }
    )


def test_v2_applies_high_wind_realization_and_cutout_zero():
    df_fc = pd.DataFrame(
        {
            "time": pd.date_range("2026-12-01 00:00", periods=3, freq="h"),
            "calibrated_wind_speed": [10.0, 22.0, 28.0],
            "air_density": [1.225, 1.225, 1.225],
        }
    )
    turbines = ["WTG01"]
    turb_wind_dict = {"WTG01": np.array([10.0, 22.0, 28.0])}
    mapping = {"WTG01": "PC1"}
    curves = {"PC1": _make_sample_curve()}
    profile_df = pd.DataFrame(
        {
            "Wind_Bin": [10, 22],
            "Sample_Count": [200, 80],
            "Mean_Actual_kW": [1960.0, 2100.0],
            "Mean_Theo_kW": [2000.0, 3000.0],
            "Realization_Factor": [0.98, 0.70],
            "Stop_Rate_Pct": [1.0, 28.0],
            "Is_Empirical": [True, True],
        }
    )

    df_v2, _ = apply_forecast_v2_realization(
        df_fc=df_fc,
        turbines=turbines,
        turb_wind_dict=turb_wind_dict,
        mapping=mapping,
        curves=curves,
        major_constraints={},
        profile_df=profile_df,
        min_apply_wind=0.0,
    )

    # 10 m/s -> 2.0 MWh * 0.98 = 1.96 MWh
    assert np.isclose(df_v2["V2_Realistic_MWh"].iloc[0], 1.96)
    # 22 m/s -> 3.0 MWh * 0.70 = 2.10 MWh (v1 katalog 3.0 MWh idi)
    assert np.isclose(df_v2["V1_Catalog_MWh"].iloc[1], 3.0)
    assert np.isclose(df_v2["V2_Realistic_MWh"].iloc[1], 2.10)
    # 28 m/s (cut-out üstü) -> kesinlikle 0.0 MWh (right=0.0 koruması)
    assert df_v2["V1_Catalog_MWh"].iloc[2] == 0.0
    assert df_v2["V2_Realistic_MWh"].iloc[2] == 0.0


def test_v2_high_wind_only_scope_and_insufficient_samples_fallback():
    df_fc = pd.DataFrame(
        {
            "time": pd.date_range("2026-12-01 00:00", periods=2, freq="h"),
            "calibrated_wind_speed": [10.0, 20.0],
            "air_density": [1.225, 1.225],
        }
    )
    turbines = ["WTG01"]
    turb_wind_dict = {"WTG01": np.array([10.0, 20.0])}
    mapping = {"WTG01": "PC1"}
    curves = {"PC1": _make_sample_curve()}
    profile_df = pd.DataFrame(
        {
            "Wind_Bin": [10, 20],
            "Sample_Count": [200, 10],  # 20 m/s yetersiz gözlem -> Is_Empirical=False
            "Mean_Actual_kW": [1800.0, 1500.0],
            "Mean_Theo_kW": [2000.0, 3000.0],
            "Realization_Factor": [0.90, 1.0],
            "Stop_Rate_Pct": [2.0, 50.0],
            "Is_Empirical": [True, False],
        }
    )

    df_v2, _ = apply_forecast_v2_realization(
        df_fc=df_fc,
        turbines=turbines,
        turb_wind_dict=turb_wind_dict,
        mapping=mapping,
        curves=curves,
        major_constraints={},
        profile_df=profile_df,
        min_apply_wind=14.0,  # Yalnızca >= 14 m/s uygula
    )

    # 10 m/s < 14 m/s olduğu için dokunulmaz (2.0 MWh)
    assert np.isclose(df_v2["V2_Realistic_MWh"].iloc[0], 2.0)
    # 20 m/s yetersiz gözlem (Is_Empirical=False) olduğu için katalogda kalır (3.0 MWh)
    assert np.isclose(df_v2["V2_Realistic_MWh"].iloc[1], 3.0)


def test_v2_level2_icing_matrix_and_dry_cold_distinction():
    # Kuru soğuk (-3°C, %45 nem, Td=-12°C) -> buzlanma riski < %40 (Normal = 0)
    # Islak buzlanma (-1°C, %95 nem, Td=-1.5°C) -> buzlanma riski >= %70 (Yüksek = 2)
    risks = compute_icing_risk_pct([-3.0, -1.0], [45.0, 95.0], [-12.0, -1.5])
    bands = icing_band_from_pct(risks)
    assert bands[0] == 0  # Kuru ayazda buzlanma yok
    assert bands[1] == 2  # Islak soğukta yüksek buzlanma

    df_fc = pd.DataFrame(
        {
            "time": pd.date_range("2026-12-01 00:00", periods=3, freq="h"),
            "calibrated_wind_speed": [10.0, 10.0, 10.0],
            "air_density": [1.225, 1.225, 1.225],
            "icing_risk_pct": [10.0, 80.0, 55.0],  # Normal, Yüksek, Orta
        }
    )
    turbines = ["WTG01"]
    turb_wind_dict = {"WTG01": np.array([10.0, 10.0, 10.0])}
    mapping = {"WTG01": "PC1"}
    curves = {"PC1": _make_sample_curve()}
    profile_df = pd.DataFrame(
        {
            "Wind_Bin": [10],
            "Sample_Count": [500],
            "Mean_Actual_kW": [1960.0],
            "Mean_Theo_kW": [2000.0],
            "Realization_Factor": [0.98],
            "Stop_Rate_Pct": [1.0],
            "Is_Empirical": [True],
        }
    )
    # 10 m/s'de Normal (%99) ve Yüksek Buzlanma (%75) empirik; Orta buzlanma yetersiz gözlem (False)
    icing_matrix_df = pd.DataFrame(
        {
            "Wind_Bin": [10, 10, 10],
            "Icing_Band": [0, 1, 2],
            "Icing_Label": ["Normal (<%40)", "Orta (%40–%70)", "Yüksek (≥%70)"],
            "Sample_Count": [400, 12, 60],
            "Mean_Actual_kW": [1980.0, 1600.0, 1500.0],
            "Mean_Theo_kW": [2000.0, 2000.0, 2000.0],
            "Realization_Factor": [0.99, 1.0, 0.75],
            "Stop_Rate_Pct": [0.5, 5.0, 10.0],
            "Is_Empirical": [True, False, True],
        }
    )

    df_v2, _ = apply_forecast_v2_realization(
        df_fc=df_fc,
        turbines=turbines,
        turb_wind_dict=turb_wind_dict,
        mapping=mapping,
        curves=curves,
        major_constraints={},
        profile_df=profile_df,
        min_apply_wind=0.0,
        icing_matrix_df=icing_matrix_df,
        use_icing_calibration=True,
    )

    # Saat 0 (Normal): 2.0 * 0.99 = 1.98 MWh
    assert np.isclose(df_v2["V2_Realistic_MWh"].iloc[0], 1.98)
    assert bool(df_v2["icing_calibrated"].iloc[0]) is False
    # Saat 1 (Yüksek Buzlanma, empirik): 2.0 * 0.75 = 1.50 MWh
    assert np.isclose(df_v2["V2_Realistic_MWh"].iloc[1], 1.50)
    assert bool(df_v2["icing_calibrated"].iloc[1]) is True
    # Saat 2 (Orta Buzlanma, yetersiz gözlem): Normal rejime düşer -> 2.0 * 0.99 = 1.98 MWh
    assert np.isclose(df_v2["V2_Realistic_MWh"].iloc[2], 1.98)
    assert bool(df_v2["icing_calibrated"].iloc[2]) is False


def test_filter_non_weather_events_preserves_swds_and_cutout():
    ts = pd.date_range("2026-01-10 00:00", periods=6, freq="10min")
    df_scada = pd.DataFrame(
        {
            "PCTimeStamp": ts,
            "Turbine": ["WTG01"] * 6,
            "WindSpeed_ms": [21.0, 22.0, 22.5, 23.0, 23.5, 18.0],
            "ActivePower_kW": [3000.0, 0.0, 0.0, 0.0, 0.0, 2900.0],
        }
    )
    df_events = pd.DataFrame(
        {
            "Turbine": ["WTG01", "WTG01", "WTG01", "WTG01"],
            "Category": [
                "Manufacturer",
                "Unscheduled maintenance",
                "Environmental",
                "Utility",
            ],
            "Event text": [
                "Gearbox Oil Pressure Fault",
                "Pitch Sensor Replacement",
                "3424 - SWDS High Wind: 22.5m/s",
                "Storm / High wind cut-out protection",
            ],
            "Time from": [ts[1], ts[2], ts[3], ts[4]],
            "Time to": [ts[1], ts[2], ts[3], ts[4]],
        }
    )

    out = filter_non_weather_events_for_realization(
        df_scada, df_events, time_col="PCTimeStamp", turb_col="Turbine"
    )
    kept_ts = set(out["PCTimeStamp"])
    assert ts[0] in kept_ts  # normal çalışma korunur
    assert ts[1] not in kept_ts  # Manufacturer arıza çıkarılır
    assert ts[2] not in kept_ts  # Unscheduled maintenance çıkarılır
    assert ts[3] in kept_ts  # SWDS High Wind korunur
    assert ts[4] in kept_ts  # Storm / high wind cut-out korunur
    assert ts[5] in kept_ts  # normal çalışma korunur


def test_filter_active_power_limit_mask():
    df_scada = pd.DataFrame(
        {
            "Turbine": ["WTG01", "WTG01", "WTG01", "WTG01", "WTG01"],
            "ActivePowerLimit_kW": [0.0, 1500.0, 2990.0, 3000.0, np.nan],
        }
    )
    mask = filter_active_power_limit_mask(
        df_scada,
        limit_col="ActivePowerLimit_kW",
        turb_col="Turbine",
        rated_kw_by_turb={"WTG01": 3000.0},
    )
    assert list(mask) == [False, True, False, False, False]

    # Vestas dinamik takip limiti (ActivePowerLimit_kW = 1570 kW, Theo_kW = 1270 kW -> kısıt değil)
    mask_theo = filter_active_power_limit_mask(
        df_scada,
        limit_col="ActivePowerLimit_kW",
        turb_col="Turbine",
        rated_kw_by_turb={"WTG01": 3000.0},
        theo_kw=np.array([2000.0, 1270.0, 3000.0, 3000.0, 2000.0]),
    )
    assert list(mask_theo) == [False, False, False, False, False]
