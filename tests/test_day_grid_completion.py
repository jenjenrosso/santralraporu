"""Gun x turbin izgara tamamlama testleri (tum kurulu filo x tum gunler)."""
import pandas as pd

from loaders.event_processor import _complete_day_turbine_grid


def _daily(rows):
    return pd.DataFrame(rows, columns=['Date', 'Turbine', 'Prod_MWh', 'Wind_Mean'])


def test_shared_span_unchanged():
    df = _daily([
        ('2026-08-01', 'T1', 10.0, 6.0),
        ('2026-08-02', 'T1', 11.0, 6.5),
        ('2026-08-01', 'T2', 9.0, 6.0),
        ('2026-08-02', 'T2', 9.5, 6.2),
    ])
    out = _complete_day_turbine_grid(df)
    assert len(out) == 4
    assert out['Prod_MWh'].sum() == 39.5


def test_full_fleet_grid_completed():
    df = _daily([
        ('2026-08-01', 'T1', 10.0, 6.0),
        ('2026-08-02', 'T1', 11.0, 6.5),
        ('2026-09-01', 'T2', 9.0, 6.0),
        ('2026-09-02', 'T2', 9.5, 6.2),
    ])
    out = _complete_day_turbine_grid(df)
    # Tum kurulu turbinler tum gozlenen gunlerde yer alir (eksik gunler: Prod=0, Wind=NaN).
    assert len(out) == 8
    assert set(out[out['Turbine'] == 'T1']['Date']) == {'2026-08-01', '2026-08-02', '2026-09-01', '2026-09-02'}
    assert set(out[out['Turbine'] == 'T2']['Date']) == {'2026-08-01', '2026-08-02', '2026-09-01', '2026-09-02'}
    assert out['Prod_MWh'].sum() == 39.5


def test_inner_gap_still_filled_zero_wind_nan():
    df = _daily([
        ('2026-08-01', 'T1', 10.0, 6.0),
        ('2026-08-03', 'T1', 12.0, 7.0),
        ('2026-08-02', 'T2', 5.0, 5.0),
        ('2026-08-03', 'T2', 6.0, 5.5),
    ])
    out = _complete_day_turbine_grid(df)
    assert len(out) == 6  # 3 gun x 2 turbin
    mid = out[(out['Date'] == '2026-08-02') & (out['Turbine'] == 'T1')].iloc[0]
    assert mid['Prod_MWh'] == 0.0
    assert pd.isna(mid['Wind_Mean'])


def test_empty_safe():
    assert _complete_day_turbine_grid(pd.DataFrame()).empty
