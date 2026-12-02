"""Kenar boşluğu doldurma (fill_edge_range) regresyon testleri."""
import pandas as pd

from services.ingestion_service import fill_edge_range


def _df():
    idx = pd.date_range('2026-02-04 15:30', '2026-02-04 17:00', freq='10min')
    return pd.DataFrame({
        'PCTimeStamp': list(idx) + list(idx),
        'Turbine': ['WTG11'] * len(idx) + ['WTG01'] * len(idx),
        'Production LatestAverage Total Active Power Avg.': [1500.0] * len(idx) + [1200.0] * len(idx),
        'Ambient WindSpeed Avg.': [8.0] * len(idx) + [8.5] * len(idx),
        'HourCounters Average Run Avg.': [600.0] * (2 * len(idx)),
        'HourCounters Average AlarmActive Avg.': [0.0] * (2 * len(idx)),
    })


def test_edge_fill_adds_missing_leading_slots():
    df = _df()
    filled, n = fill_edge_range(df, 'WTG11', '2026-02-04 14:00', '2026-02-04 15:20')
    assert n == 9
    w11 = filled[filled['Turbine'] == 'WTG11'].sort_values('PCTimeStamp')
    assert str(w11.iloc[0]['PCTimeStamp']) == '2026-02-04 14:00:00'
    first = w11.iloc[0]
    assert first['Production LatestAverage Total Active Power Avg.'] == 0.0
    assert first['HourCounters Average Run Avg.'] == 0.0
    assert first['HourCounters Average AlarmActive Avg.'] == 600.0
    assert bool(first['Gap_Filled']) is True
    # O saatlerde komşunun da verisi yok → NaN kalır (imputation tamamlar)
    assert pd.isna(first['Ambient WindSpeed Avg.'])


def test_edge_fill_skips_existing_and_is_idempotent():
    df = _df()
    filled, n1 = fill_edge_range(df, 'WTG11', '2026-02-04 15:30', '2026-02-04 17:00')
    assert n1 == 0
    filled2, n2 = fill_edge_range(filled, 'WTG11', '2026-02-04 14:00', '2026-02-04 15:20')
    assert n2 == 9
    filled3, n3 = fill_edge_range(filled2, 'WTG11', '2026-02-04 14:00', '2026-02-04 15:20')
    assert n3 == 0
