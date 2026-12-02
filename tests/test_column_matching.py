"""Güç/rüzgar kolon eşleşmesi: limit ve StdDev kolonları elenmeli (Harmanlık vakası)."""
import pandas as pd

from loaders.column_resolver import resolve_scada_schema
from loaders.event_processor import normalize_turbine_code
from utils.column_resolver import resolve_columns


def _df():
    return pd.DataFrame({
        'PCTimeStamp': pd.date_range('2026-01-01', periods=3, freq='10min'),
        'Turbine': ['WTG01'] * 3,
        'Active power limit': [3450.0, 3450.0, 1000.0],
        'Ambient WindSpeed Avg.': [8.0, 9.0, 7.0],
        'Ambient WindSpeed StdDev': [0.5, 0.6, 0.4],
        'Production LatestAverage Total Active Power Avg.': [1500.0, 2000.0, 1200.0],
    })


def test_schema_power_skips_limit():
    s = resolve_scada_schema(_df())
    assert s.is_valid
    assert s.power_col == 'Production LatestAverage Total Active Power Avg.'
    assert s.wind_col == 'Ambient WindSpeed Avg.'


def test_central_resolver_power_skips_limit():
    r = resolve_columns(_df())
    assert r['power'][0] == 'Production LatestAverage Total Active Power Avg.'
    assert 'Active power limit' not in r['power']
    assert r['wind'][0] == 'Ambient WindSpeed Avg.'
    assert 'Ambient WindSpeed StdDev' not in r['wind']


def test_normalize_turbine_code():
    assert normalize_turbine_code('T01') == 'WTG01'
    assert normalize_turbine_code('wtg7') == 'WTG7'
    assert normalize_turbine_code('WTG01') == 'WTG01'
    assert normalize_turbine_code('53197363.0') == '53197363'
    assert normalize_turbine_code('2307378') == '2307378'
