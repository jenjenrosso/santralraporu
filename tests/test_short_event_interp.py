"""Kisa-sure olay enterpolasyon testleri (saf hesap, UI yok)."""
import numpy as np
import pandas as pd

from calculators.losses import calculate_event_losses


def _curve():
    w = np.array([0, 3, 4, 6, 8, 10, 12, 25], dtype=float)
    p = np.array([0, 0, 200, 800, 1500, 3000, 3450, 3450], dtype=float)
    return pd.DataFrame({'Wind': w, 'Power': p})


def _scada(src='Orijinal'):
    idx = pd.date_range('2026-08-01 10:00', periods=4, freq='10min')
    return pd.DataFrame({
        'PCTimeStamp': idx,
        'Turbine': ['T1'] * 4,
        'WindSpeed': [8.0] * 4,
        'Calculated_Possible_Power_kW': [1500.0] * 4,
        'Data_Source': [src] * 4,
    })


def _run(df_ev, df_sc):
    return calculate_event_losses(df_ev, df_sc, {'T1': 'c1'}, {'c1': _curve()})


def test_short_event_interpolated():
    # 10:02-10:04 arasi 2 dk'lik durus; komsular 10:00/10:10, ruzgar 8 -> P=1500.
    df_ev = pd.DataFrame([{'Turbine': 'T1', 'Time from': pd.Timestamp('2026-08-01 10:02'),
                           'Time to': pd.Timestamp('2026-08-01 10:04')}])
    out = _run(df_ev, _scada())
    assert out.loc[0, 'Calculated Lost kWh (IEC)'] == 50.0
    assert out.loc[0, 'Calculated Lost kWh (Standart)'] == 50.0
    assert out.loc[0, 'Veri Durumu'] == 'Kısa Süre (Enterpolasyon)'


def test_filled_neighbor_stays_zero():
    df_ev = pd.DataFrame([{'Turbine': 'T1', 'Time from': pd.Timestamp('2026-08-01 10:02'),
                           'Time to': pd.Timestamp('2026-08-01 10:04')}])
    out = _run(df_ev, _scada(src='Open-Meteo'))
    assert out.loc[0, 'Calculated Lost kWh (IEC)'] == 0.0
    assert out.loc[0, 'Veri Durumu'] == 'Kısa Süre'


def test_long_event_without_points_stays_zero():
    df_sc = pd.DataFrame({
        'PCTimeStamp': [pd.Timestamp('2026-08-01 10:00'), pd.Timestamp('2026-08-01 12:00')],
        'Turbine': ['T1'] * 2, 'WindSpeed': [8.0] * 2,
        'Calculated_Possible_Power_kW': [1500.0] * 2, 'Data_Source': ['Orijinal'] * 2})
    df_ev = pd.DataFrame([{'Turbine': 'T1', 'Time from': pd.Timestamp('2026-08-01 10:20'),
                           'Time to': pd.Timestamp('2026-08-01 10:45')}])
    out = _run(df_ev, df_sc)
    assert out.loc[0, 'Calculated Lost kWh (IEC)'] == 0.0
    assert out.loc[0, 'Veri Durumu'] == 'Kısa Süre'


def test_no_curve_stays_zero():
    df_ev = pd.DataFrame([{'Turbine': 'T9', 'Time from': pd.Timestamp('2026-08-01 10:02'),
                           'Time to': pd.Timestamp('2026-08-01 10:04')}])
    df_sc = _scada()
    df_sc['Turbine'] = 'T9'
    out = calculate_event_losses(df_ev, df_sc, {'T1': 'c1'}, {'c1': _curve()})
    assert out.loc[0, 'Calculated Lost kWh (IEC)'] == 0.0


def test_normal_event_unchanged():
    # Icinde nokta olan olay kesin slot cakisma suresiyle hesaplanir:
    # [10:00-10:10) + [10:10-10:20) + ([10:20-10:30) olay disi, 0 dk)
    # = 20 dk x 1500 kW / 60 = 500 kWh. (02/2026 duzeltmesi: bitis sinirindaki
    # ornek tam dilim sayilmaz; eski kilit 750 kWh %50 fazla sayiyordu.)
    df_ev = pd.DataFrame([{'Turbine': 'T1', 'Time from': pd.Timestamp('2026-08-01 10:00'),
                           'Time to': pd.Timestamp('2026-08-01 10:20')}])
    out = _run(df_ev, _scada())
    assert out.loc[0, 'Calculated Lost kWh (IEC)'] == 500.0
    assert out.loc[0, 'Veri Durumu'] != 'Kısa Süre (Enterpolasyon)'
