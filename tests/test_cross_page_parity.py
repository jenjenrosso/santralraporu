# -*- coding: utf-8 -*-
"""
Golden Parity Kilit Testleri: Ekranlar Arası %100 Sapma ve Filtre Tutarlılığı
- 1_Performans_ve_Guc_Egrisi.py, 3_Filo_Izgara_Analizleri.py ve performance_loss_report.py
  ortak `services.performance_pipeline.build_fleet_performance_snapshot` hattını kullanır.
- Kirli (Is_Pure_Normal=False) satırlar eklendiğinde her iki ekranın sapma (%)
  ve net sapma (%) değerleri 1e-9 hassasiyetle birebir aynı kalır.
"""

from pathlib import Path
import pandas as pd
import numpy as np

from services.performance_pipeline import (
    build_fleet_performance_snapshot,
    resolve_session_flags,
    apply_pure_normal_filter,
    DEFAULT_USE_DENSITY,
    DEFAULT_USE_CURTAILMENT,
    DEFAULT_USE_PURE_NORMAL,
)


def _sample_curves():
    winds = np.arange(0.0, 26.0, 1.0)
    powers = np.clip((winds - 3.0) * 300.0, 0.0, 3000.0)
    return {"PC21": pd.DataFrame({"Wind": winds, "Power": powers})}


def _sample_scada(include_dirty: bool = True) -> pd.DataFrame:
    n_clean = 30
    ts_clean = pd.date_range("2026-09-02", periods=n_clean, freq="10min")
    df_clean = pd.DataFrame({
        "PCTimeStamp": ts_clean,
        "Turbine": ["WTG01"] * n_clean,
        "Ambient WindSpeed Avg.": [9.0] * n_clean,
        "Production LatestAverage Total Active Power Avg.": [1750.0] * n_clean,
        "Ambient Temp. Avg.": [22.0] * n_clean,
        "HourCounters Average Run Avg.": [600.0] * n_clean,
        "Is_Pure_Normal": [True] * n_clean,
    })
    if not include_dirty:
        return df_clean

    n_dirty = 15
    ts_dirty = pd.date_range("2026-09-03", periods=n_dirty, freq="10min")
    df_dirty = pd.DataFrame({
        "PCTimeStamp": ts_dirty,
        "Turbine": ["WTG01"] * n_dirty,
        "Ambient WindSpeed Avg.": [10.0] * n_dirty,
        "Production LatestAverage Total Active Power Avg.": [200.0] * n_dirty,
        "Ambient Temp. Avg.": [22.0] * n_dirty,
        "HourCounters Average Run Avg.": [600.0] * n_dirty,
        "Is_Pure_Normal": [False] * n_dirty,
    })
    return pd.concat([df_clean, df_dirty], ignore_index=True)


def test_default_session_flags_unified():
    dens, curt, pure = resolve_session_flags({})
    assert dens is DEFAULT_USE_DENSITY is True
    assert curt is DEFAULT_USE_CURTAILMENT is True
    assert pure is DEFAULT_USE_PURE_NORMAL is True


def test_pure_normal_filter_removes_dirty_rows():
    df_mixed = _sample_scada(include_dirty=True)
    df_out, removed = apply_pure_normal_filter(df_mixed, enabled=True)
    assert removed == 15
    assert len(df_out) == 30
    assert bool(df_out["Is_Pure_Normal"].all()) is True


def test_snapshot_immunity_to_abnormal_rows():
    """Kirli (Is_Pure_Normal=False) dilimler sapma ve net sapmayı değiştiremez."""
    curves = _sample_curves()
    mapping = {"WTG01": "PC21"}
    meta = {"WTG01": {"total_hub_altitude_m": 550.0}}

    snap_clean = build_fleet_performance_snapshot(
        df_scada_period=_sample_scada(include_dirty=False),
        active_plant="2 - Bandirma WPP",
        turbines=["WTG01"],
        wind_col="Ambient WindSpeed Avg.",
        power_col="Production LatestAverage Total Active Power Avg.",
        temp_col="Ambient Temp. Avg.",
        time_col="PCTimeStamp",
        pc_mapping=mapping,
        pc_curves=curves,
        plant_meta=meta,
        use_density=True,
        use_curtailment=False,
        use_pure_normal=True,
    )

    snap_mixed = build_fleet_performance_snapshot(
        df_scada_period=_sample_scada(include_dirty=True),
        active_plant="2 - Bandirma WPP",
        turbines=["WTG01"],
        wind_col="Ambient WindSpeed Avg.",
        power_col="Production LatestAverage Total Active Power Avg.",
        temp_col="Ambient Temp. Avg.",
        time_col="PCTimeStamp",
        pc_mapping=mapping,
        pc_curves=curves,
        plant_meta=meta,
        use_density=True,
        use_curtailment=False,
        use_pure_normal=True,
    )

    assert snap_mixed.removed_abnormal_rows == 15
    assert abs(snap_clean.turb_dev_map["WTG01"] - snap_mixed.turb_dev_map["WTG01"]) < 1e-9
    assert abs(snap_clean.turb_net_map["WTG01"] - snap_mixed.turb_net_map["WTG01"]) < 1e-9
    assert abs(snap_clean.turb_knee_dev_map["WTG01"] - snap_mixed.turb_knee_dev_map["WTG01"]) < 1e-9


def test_views_wired_to_central_pipeline():
    """Analiz sayfası ve rapor bileşeni merkezi pipeline'a bağlı olmalı."""
    root = Path(__file__).resolve().parent.parent
    perf_src = (root / "views_analysis" / "1_Performans_ve_Guc_Egrisi.py").read_text(encoding="utf-8")
    rep_src = (root / "views" / "components" / "performance_loss_report.py").read_text(encoding="utf-8")

    assert "build_fleet_performance_snapshot" in perf_src
    assert "build_fleet_performance_snapshot" in rep_src
