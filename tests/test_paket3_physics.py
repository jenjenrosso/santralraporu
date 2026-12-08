"""PAKET 3 (fizik) regresyon kilitleri: limit birliği, sayaç birimi, IEC kapısı.

Headless + izole; `data/` dizinine yazılmaz.
"""
import numpy as np
import pandas as pd


def test_unified_effective_limit_takes_minimum():
    from loaders.daily_summary_builder import _resolve_effective_power_limit
    df = pd.DataFrame({
        "generic": [2500.0, np.nan, np.nan],
        "ext": [np.nan, 2000.0, np.nan],
        "internal": [np.nan, np.nan, np.nan],
    })
    p_lim, has = _resolve_effective_power_limit(
        df, "generic", "ext", "internal", np.array([3000.0, 3000.0, 3000.0]))
    assert has is True
    assert list(p_lim) == [2500.0, 2000.0, 3000.0]


def test_unified_effective_limit_no_columns():
    from loaders.daily_summary_builder import _resolve_effective_power_limit
    df = pd.DataFrame({"x": [1.0, 2.0]})
    p_lim, has = _resolve_effective_power_limit(df, None, None, None, np.array([3000.0, 3000.0]))
    assert has is False
    assert bool(np.all(np.isinf(p_lim)))


def test_run_counter_hour_vs_second():
    from calculators.kpi_metrics import normalize_run_counter_to_seconds
    h = normalize_run_counter_to_seconds(pd.Series([0.25, 0.5]), "run_hours")
    assert list(h) == [900.0, 1800.0]
    s = normalize_run_counter_to_seconds(pd.Series([600.0, 300.0]), "HourCounters Average Run Avg.")
    assert list(s) == [600.0, 300.0]
    s2 = normalize_run_counter_to_seconds(pd.Series([np.nan, 599.0]), "Run Avg")
    assert np.isnan(s2[0]) and s2[1] == 599.0


def test_pure_normal_fallback_is_per_turbine():
    from services.performance_pipeline import apply_pure_normal_filter
    df = pd.DataFrame({
        "Turbine": ["WTA"] * 4 + ["WTB"] * 4,
        "ActivePowerLimit": [3000.0] * 4 + [3450.0] * 4,
    })
    out, _ = apply_pure_normal_filter(df, enabled=True)
    # Eski filo-geneli max (3450-50) WTA satırlarının tamamını silerdi.
    assert len(out) == 8


def test_selected_follows_density_flag():
    from loaders.event_processor import filter_and_clip_event_data
    df = pd.DataFrame({
        "Time from": pd.to_datetime(["2026-01-01 10:00"]),
        "Time to": pd.to_datetime(["2026-01-01 11:00"]),
        "Turbine": ["T01"],
        "Calculated Lost kWh (IEC)": [100.0],
        "Calculated Lost kWh (Standart)": [80.0],
        "Calculated Lost kWh (Selected)": [999.0],
    })
    out_f = filter_and_clip_event_data(df, "2026-01-01", "2026-01-01", use_density=False)
    assert list(out_f["Calculated Lost kWh (Selected)"]) == [80.0]
    out_t = filter_and_clip_event_data(df, "2026-01-01", "2026-01-01", use_density=True)
    assert list(out_t["Calculated Lost kWh (Selected)"]) == [100.0]
