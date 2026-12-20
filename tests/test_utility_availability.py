"""Utility Emreamadelik (YAT dahil) birim testleri.

SSOT: services.kpi_engine.compute_hybrid_turbine_availability +
services.dashboard_agg.daily_kpis parity.
"""
import numpy as np
import pandas as pd

from services.kpi_engine import compute_hybrid_turbine_availability as hybrid
from services.dashboard_agg import daily_kpis


def _counter_df(run=20.0, ext=4.0, down=0.0):
    return pd.DataFrame({
        "Turbine": ["WTG01", "WTG01"],
        "Date": pd.to_datetime(["2026-11-01", "2026-11-02"]),
        "Run_Hours": [run / 2, run / 2],
        "Down_Hours": [down / 2, down / 2],
        "External_Grid_Hours": [ext / 2, ext / 2],
        "Has_Run_Counter": [True, True],
    })


def _nocounter_df(down=2.0, ext=4.0):
    return pd.DataFrame({
        "Turbine": ["WTG01", "WTG01"],
        "Date": pd.to_datetime(["2026-11-01", "2026-11-02"]),
        "Run_Hours": [0.0, 0.0],
        "Down_Hours": [down / 2, down / 2],
        "External_Grid_Hours": [ext / 2, ext / 2],
        "Has_Run_Counter": [False, False],
    })


def test_counter_single_period_values():
    df = pd.DataFrame({
        "Turbine": ["WTG01"],
        "Date": pd.to_datetime(["2026-11-01"]),
        "Run_Hours": [20.0],
        "Down_Hours": [0.0],
        "External_Grid_Hours": [4.0],
        "Has_Run_Counter": [True],
    })
    out_u, _ = hybrid(df, pd.DataFrame(), 24.0, plant_name="TEST")
    assert out_u.iloc[0]["Availability_Pct"] == 20.0 / 24.0 * 100.0  # %83.33
    out_t, _ = hybrid(df, pd.DataFrame(), 24.0, plant_name="TEST", include_yat_as_downtime=False)
    assert out_t.iloc[0]["Availability_Pct"] == 100.0


def test_nocounter_single_period_values():
    df = pd.DataFrame({
        "Turbine": ["WTG01"],
        "Date": pd.to_datetime(["2026-11-01"]),
        "Run_Hours": [0.0],
        "Down_Hours": [2.0],
        "External_Grid_Hours": [4.0],
        "Has_Run_Counter": [False],
    })
    out_u, _ = hybrid(df, pd.DataFrame(), 24.0, plant_name="TEST")
    assert out_u.iloc[0]["Availability_Pct"] == (1.0 - 6.0 / 24.0) * 100.0  # %75.0
    out_t, _ = hybrid(df, pd.DataFrame(), 24.0, plant_name="TEST", include_yat_as_downtime=False)
    assert out_t.iloc[0]["Availability_Pct"] == (1.0 - 2.0 / 24.0) * 100.0  # %91.67


def test_nocounter_overlap_capped_at_24h():
    df = pd.DataFrame({
        "Turbine": ["WTG01", "WTG01"],
        "Date": pd.to_datetime(["2026-11-01", "2026-11-02"]),
        "Run_Hours": [0.0, 0.0],
        "Down_Hours": [20.0, 20.0],
        "External_Grid_Hours": [10.0, 10.0],
        "Has_Run_Counter": [False, False],
    })
    out_u, _ = hybrid(df, pd.DataFrame(), 48.0, plant_name="TEST")
    # gun basina min(24, 30) = 24 -> toplam 48/48 -> %0
    assert out_u.iloc[0]["Availability_Pct"] == 0.0


def test_availability_nan_when_period_hours_nonpositive():
    """period_hours <= 0 iken emre amadelik sessizce %100 değil NaN dönmeli."""
    df = pd.DataFrame({
        "Turbine": ["WTG01"],
        "Date": pd.to_datetime(["2026-11-01"]),
        "Run_Hours": [20.0],
        "Down_Hours": [0.0],
        "External_Grid_Hours": [4.0],
        "Has_Run_Counter": [True],
    })
    for period_hours in (0.0, -24.0):
        out_u, _ = hybrid(df, pd.DataFrame(), period_hours, plant_name="TEST")
        assert np.isnan(out_u.iloc[0]["Availability_Pct"]), f"period={period_hours}"
        assert out_u.iloc[0]["Effective_Avail_Hours"] == 0.0
        out_t, _ = hybrid(
            df, pd.DataFrame(), period_hours, plant_name="TEST", include_yat_as_downtime=False
        )
        assert np.isnan(out_t.iloc[0]["Availability_Pct"]), f"period={period_hours} (teknik)"


def test_dashboard_agg_parity_with_kpi_engine():
    df_c = pd.DataFrame([{
        "Run_Hours": 20.0, "Down_Hours": 0.0,
        "External_Grid_Hours": 4.0, "Has_Run_Counter": True,
    }])
    k_c, _ = hybrid(
        df_c.assign(Turbine="WTG01", Date=pd.Timestamp("2026-11-01")),
        pd.DataFrame(), 24.0, plant_name="TEST",
    )
    d_c = daily_kpis(df_c, 10.0)
    assert d_c.iloc[0]["Availability"] == round(float(k_c.iloc[0]["Availability_Pct"]), 1)

    df_n = pd.DataFrame([{
        "Run_Hours": 0.0, "Down_Hours": 2.0,
        "External_Grid_Hours": 4.0, "Has_Run_Counter": False,
    }])
    k_n, _ = hybrid(
        df_n.assign(Turbine="WTG01", Date=pd.Timestamp("2026-11-01")),
        pd.DataFrame(), 24.0, plant_name="TEST",
    )
    d_n = daily_kpis(df_n, 10.0)
    assert d_n.iloc[0]["Availability"] == round(float(k_n.iloc[0]["Availability_Pct"]), 1)

    # Teknik modda da parity korunur.
    k_t, _ = hybrid(
        df_n.assign(Turbine="WTG01", Date=pd.Timestamp("2026-11-01")),
        pd.DataFrame(), 24.0, plant_name="TEST", include_yat_as_downtime=False,
    )
    d_t = daily_kpis(df_n, 10.0, include_yat_as_downtime=False)
    assert d_t.iloc[0]["Availability"] == round(float(k_t.iloc[0]["Availability_Pct"]), 1)


def test_technical_mode_preserves_old_behavior():
    df = pd.DataFrame({
        "Turbine": ["WTG01"],
        "Date": pd.to_datetime(["2026-11-01"]),
        "Run_Hours": [18.0],
        "Down_Hours": [2.0],
        "External_Grid_Hours": [4.0],
        "Has_Run_Counter": [True],
    })
    out_u, _ = hybrid(df, pd.DataFrame(), 24.0, plant_name="TEST")
    assert out_u.iloc[0]["Availability_Pct"] == 75.0
    out_t, _ = hybrid(df, pd.DataFrame(), 24.0, plant_name="TEST", include_yat_as_downtime=False)
    assert out_t.iloc[0]["Availability_Pct"] == (18.0 + 4.0) / 24.0 * 100.0
