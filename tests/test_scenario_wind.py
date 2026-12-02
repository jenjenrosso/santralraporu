"""Deneysel ruzgar senaryosu cekirdek testleri (saf hesap, UI yok)."""
import numpy as np
import pandas as pd

from services.scenario_wind import rebuild_scenario_daily, scenario_power

STEP = 10.0 / 60.0 / 1000.0


def _toy_curve():
    # Kubik bolge + anma cap + cut-out (egri 25 m/s'de biter, disi 0).
    w = np.array([0, 3, 4, 6, 8, 10, 12, 25], dtype=float)
    p = np.array([0, 0, 200, 800, 1800, 3000, 3450, 3450], dtype=float)
    return pd.DataFrame({'Wind': w, 'Power': p})


def _toy_scada():
    idx = pd.date_range('2026-08-01 00:00', periods=8, freq='10min')
    # T1 uretiyor (6 m/s), son dilim arizali (P=0); T2 yuksek ruzgarda (12 m/s, anma).
    return pd.DataFrame({
        'PCTimeStamp': list(idx) + list(idx),
        'Turbine': ['T1'] * 8 + ['T2'] * 8,
        'Wind': [6.0] * 8 + [12.0] * 8,
        'Power': [800.0] * 7 + [0.0] + [3450.0] * 8,
    })


def _maps():
    pc = {'c1': _toy_curve()}
    return {'T1': 'c1', 'T2': 'c1'}, pc


def _res(df, pct, **kw):
    m, pc = _maps()
    return scenario_power(df, 'Wind', 'Power', pct, m, pc, **kw)


def test_less_wind_less_energy():
    df = _toy_scada()
    e_base = float(_res(df, 0)['power'].sum())
    e_neg = float(_res(df, -10)['power'].sum())
    assert e_neg < e_base


def test_more_wind_more_energy_below_rated():
    df = _toy_scada()
    t1 = df['Turbine'] == 'T1'
    e_base = float(_res(df[t1], 0)['power'].sum())
    e_pos = float(_res(df[t1], 10)['power'].sum())
    assert e_pos > e_base


def test_rated_cap_and_cutout():
    df = _toy_scada()
    p_big = _res(df, 300)['power']
    # 12 m/s * 4 = 48 > cut-out -> uretken dilim sifira iner; 6*4=24 cap'li
    t2 = df['Turbine'] == 'T2'
    assert float(p_big[t2].max()) == 0.0
    t1 = (df['Turbine'] == 'T1').to_numpy()
    assert float(p_big[t1].max()) <= 3450.0


def test_fault_interval_stays_zero():
    df = _toy_scada()
    p_pos = _res(df, 20)['power']
    fault_row = (df['Turbine'] == 'T1') & (df['Power'] == 0)
    assert float(p_pos[fault_row].sum()) == 0.0


def test_unmapped_turbine_keeps_base():
    df = _toy_scada()
    df_dead = df.copy()
    df_dead['Power'] = 0.0
    r = scenario_power(df_dead, 'Wind', 'Power', -10, {}, {})
    assert set(r['unmapped']) == {'T1', 'T2'}
    assert float((r['power'] - df_dead['Power']).abs().sum()) == 0.0


def test_zero_pct_invariant():
    # %0: P'=P, Theo'=egri(w), Over'=max(0, P-Theo); gunluk bazla birebir.
    idx = pd.date_range('2026-08-01 00:00', periods=2, freq='10min')
    df = pd.DataFrame({'PCTimeStamp': idx, 'Turbine': ['T1'] * 2,
                       'Wind': [6.0, 6.0], 'Power': [800.0, 900.0]})
    r = _res(df, 0)
    assert float((r['power'] - df['Power']).abs().sum()) == 0.0
    assert list(r['theo_std'].round(6)) == [800.0, 800.0]
    assert list(r['over_std'].round(6)) == [0.0, 100.0]
    base = pd.DataFrame([{
        'Date': pd.Timestamp('2026-08-01'), 'Turbine': 'T1',
        'Prod_Clip_MWh': 1700.0 * STEP, 'Prod_MWh': 1700.0 * STEP,
        'Wind_Mean': 6.0, 'Down_Hours': 0.0,
        'Theo_MWh_IEC': 1600.0 * STEP, 'Theo_MWh': 1600.0 * STEP,
        'Overperf_MWh_IEC': 100.0 * STEP, 'Overperf_MWh': 100.0 * STEP,
        'Underperf_MWh_IEC': 0.0, 'Down_Loss_MWh_IEC': 0.0,
    }])
    scen = df.assign(_scen_w=df['Wind'], _scen_p=r['power'],
                     _scen_theo=r['theo_std'], _scen_theo_iec=r['theo_iec'],
                     _scen_over=r['over_std'], _scen_over_iec=r['over_iec'])
    out = rebuild_scenario_daily(base, scen, 'PCTimeStamp')
    for c in ['Prod_Clip_MWh', 'Theo_MWh_IEC', 'Theo_MWh',
              'Overperf_MWh_IEC', 'Overperf_MWh']:
        assert abs(out.loc[0, c] - base.loc[0, c]) < 1e-9, c


def test_zero_pct_keeps_negatives_and_spikes_without_meta():
    # Meta yoksa tavan uygulanmaz; %0 uretimi aynen korur.
    idx = pd.date_range('2026-08-01 00:00', periods=3, freq='10min')
    df = pd.DataFrame({'PCTimeStamp': idx, 'Turbine': ['T1'] * 3,
                       'Wind': [6.0, 6.0, 6.0], 'Power': [-50.0, 800.0, 5000.0]})
    r = _res(df, 0)
    assert float((r['power'] - df['Power']).abs().sum()) == 0.0


def test_meta_cap_clips_only_when_pct_nonzero():
    idx = pd.date_range('2026-08-01 00:00', periods=2, freq='10min')
    df = pd.DataFrame({'PCTimeStamp': idx, 'Turbine': ['T1'] * 2,
                       'Wind': [6.0, 6.0], 'Power': [800.0, 5000.0]})
    meta = {'T1': {'capacity_kw': 3000.0}}
    r0 = scenario_power(df, 'Wind', 'Power', 0, *_maps(), turbine_meta=meta)
    assert float((r0['power'] - df['Power']).abs().sum()) == 0.0
    # Overperf tavanli gucten: spike dilim max(0, 3000-800)=2200
    assert list(r0['over_std'].round(6)) == [0.0, 2200.0]
    r1 = scenario_power(df, 'Wind', 'Power', 10, *_maps(), turbine_meta=meta)
    assert float(r1['power'].max()) <= 3000.0


def test_fallback_theo_zero_at_zero_pct():
    # Eslesik olmayan turbinde kurucu Theo=0 verir; %0'da ayni kalir.
    idx = pd.date_range('2026-08-01 00:00', periods=6, freq='10min')
    df = pd.DataFrame({'PCTimeStamp': idx, 'Turbine': ['TX'] * 6,
                       'Wind': [6.0, 6.1, 6.2, 7.0, 7.1, 7.2],
                       'Power': [800.0, 820.0, 810.0, 1200.0, 1210.0, 1190.0]})
    r = scenario_power(df, 'Wind', 'Power', 0, {}, {})
    assert 'TX' not in r['unmapped']  # yedek egri kuruldu
    assert float(r['theo_std'].abs().sum()) == 0.0
    assert float((r['power'] - df['Power']).abs().sum()) == 0.0


def test_overperf_recomputes_with_wind():
    # Asiri ureten turbin (P > egri): ruzgar dusunce uretim/teo degisir.
    idx = pd.date_range('2026-08-01 00:00', periods=2, freq='10min')
    df = pd.DataFrame({'PCTimeStamp': idx, 'Turbine': ['T1'] * 2,
                       'Wind': [6.0, 6.0], 'Power': [800.0, 900.0]})
    r = _res(df, -10)
    scen = df.assign(_scen_w=df['Wind'] * 0.9, _scen_p=r['power'],
                     _scen_theo=r['theo_std'], _scen_theo_iec=r['theo_iec'],
                     _scen_over=r['over_std'], _scen_over_iec=r['over_iec'])
    base = pd.DataFrame([{
        'Date': pd.Timestamp('2026-08-01'), 'Turbine': 'T1',
        'Prod_Clip_MWh': 1700.0 * STEP, 'Prod_MWh': 1700.0 * STEP,
        'Wind_Mean': 6.0, 'Down_Hours': 0.0,
        'Theo_MWh_IEC': 1600.0 * STEP, 'Overperf_MWh_IEC': 100.0 * STEP,
    }])
    out = rebuild_scenario_daily(base, scen, 'PCTimeStamp')
    # egri(5.4)=620: P'=[620,720], Theo'=1240, Over'=100 dilim-kW
    assert abs(out.loc[0, 'Prod_Clip_MWh'] - 1340.0 * STEP) < 1e-9
    assert abs(out.loc[0, 'Theo_MWh_IEC'] - 1240.0 * STEP) < 1e-9
    assert abs(out.loc[0, 'Overperf_MWh_IEC'] - 100.0 * STEP) < 1e-9
    assert out.loc[0, 'Overperf_MWh_IEC'] >= 0.0


def test_rebuild_daily_coherent():
    base = pd.DataFrame([{
        'Date': pd.Timestamp('2026-08-01'), 'Turbine': 'T1',
        'Prod_Clip_MWh': 10.0, 'Prod_MWh': 9.8, 'Internal_Cons_MWh': 0.2,
        'Wind_Mean': 6.0, 'Down_Hours': 1.0,
        'Theo_MWh_IEC': 12.0, 'Underperf_MWh_IEC': 2.0,
        'Down_Loss_MWh_IEC': 1.5,
    }])
    idx = pd.date_range('2026-08-01 00:00', periods=6, freq='10min')
    scen = pd.DataFrame({
        'PCTimeStamp': idx, 'Turbine': ['T1'] * 6,
        '_scen_w': [5.4] * 6, '_scen_p': [600.0] * 6,
    })
    out = rebuild_scenario_daily(base, scen, 'PCTimeStamp')
    assert set(out.columns) == set(base.columns)
    assert out.loc[0, 'Prod_Clip_MWh'] == 0.6  # 600 kW * 6 dilim * 1/6 sa / 1000
    assert abs(out.loc[0, 'Wind_Mean'] - 5.4) < 1e-9
    assert out.loc[0, 'Down_Hours'] == 1.0  # kayip kalemleri korunur
    assert out.loc[0, 'Down_Loss_MWh_IEC'] == 1.5
    assert out.loc[0, 'Underperf_MWh_IEC'] >= 0.0
    # k = 0.6/10 = 0.06 -> Theo 0.72, Underperf oranla 0.12
    assert abs(out.loc[0, 'Theo_MWh_IEC'] - 0.72) < 1e-9
    assert abs(out.loc[0, 'Underperf_MWh_IEC'] - 0.12) < 1e-9
