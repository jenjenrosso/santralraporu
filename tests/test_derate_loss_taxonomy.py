# -*- coding: utf-8 -*-
"""
Test Suite: 3'lü Kayıp Ayrıştırması & Analiz Veri Temizliği (IEC 61400-12 & IEC 61400-26)
"""

import numpy as np
import pandas as pd
import pytest
from loaders.event_processor import build_daily_summary


def test_derate_and_micro_down_decomposition():
    timestamps = pd.date_range('2026-03-01 00:00', periods=4, freq='10min')
    
    df_scada = pd.DataFrame({
        'PCTimeStamp': timestamps,
        'Turbine': ['WTG01'] * 4,
        'ActivePower': [100.0, 750.0, 1800.0, 0.0],
        'WindSpeed': [12.0, 12.0, 12.0, 12.0],
        'Ambient Temp': [15.0, 15.0, 15.0, 15.0],
        'Grid Production PossiblePower Avg.': [3000.0, 3000.0, 3000.0, 3000.0],
        'Active power limit': [250.0, 750.0, 3000.0, 3000.0],
        'HourCounters Average Run Avg.': [94.0, 600.0, 600.0, 0.0],
        'HourCounters Average AlarmActive Avg.': [506.0, 0.0, 0.0, 600.0],
        'Grid Production Power InternalDerateState': [0.0, 0.0, 0.0, 0.0],
        'Grid Production Power InternalDerateTime': [0.0, 0.0, 0.0, 0.0]
    })

    curve_df = pd.DataFrame({
        'WindSpeed': [0.0, 5.0, 10.0, 12.0, 25.0],
        'Power': [0.0, 200.0, 1500.0, 3000.0, 3000.0]
    })
    curves = {'PC1': curve_df}
    mapping = {'WTG01': 'PC1'}

    df_daily = build_daily_summary(
        plant_name='Test Plant',
        df_scada=df_scada,
        df_event=None,
        mapping=mapping,
        curves=curves
    )

    assert not df_daily.empty
    row = df_daily.iloc[0]

    # Row 0 (Run=94, Limit=250, Poss=3000, Act=100) -> tüm markalar standart ayrıştırmada
    # Power Limit nedeniyle Derate_Loss (2750) + Underperf (150); Row 3 (Act=0, Event yok) -> Underperf (3000)
    assert row['Micro_Down_Loss_MWh'] == 0.0
    assert pytest.approx(row['Derate_Loss_MWh'], rel=1e-2) == ((2750.0 + 2250.0) * (10.0 / 60.0) / 1000.0)
    assert pytest.approx(row['Underperf_MWh'], rel=1e-2) == ((150.0 + 1200.0 + 3000.0) * (10.0 / 60.0) / 1000.0)


def test_pure_normal_flag_filtering():
    df = pd.DataFrame({
        'HourCounters Average Run Avg.': [600.0, 300.0, 600.0, 600.0],
        'HourCounters Average AlarmActive Avg.': [0.0, 0.0, 50.0, 0.0],
        'Active power limit': [3000.0, 3000.0, 3000.0, 1500.0],
        'Grid Production Power InternalDerateState': [0.0, 0.0, 0.0, 0.0]
    })

    run_ok = (df['HourCounters Average Run Avg.'] >= 595.0)
    alarm_ok = (df['HourCounters Average AlarmActive Avg.'] == 0.0)
    limit_ok = (df['Active power limit'] >= 2900.0)
    derate_ok = (df['Grid Production Power InternalDerateState'] == 0.0)

    is_pure = run_ok & alarm_ok & limit_ok & derate_ok
    assert is_pure.tolist() == [True, False, False, False]


def test_state_18_is_not_derated():
    """State 18 normal çalışma durumudur, tek başına kısıntı sayılmamalıdır."""
    df = pd.DataFrame({
        'HourCounters Average Run Avg.': [600.0],
        'HourCounters Average AlarmActive Avg.': [0.0],
        'Active power limit': [3000.0],
        'Grid Production Power InternalDerateState': [18.0],
        'Grid Production Power InternalDerateTime': [0.0]
    })
    run_ok = (df['HourCounters Average Run Avg.'] >= 595.0)
    alarm_ok = (df['HourCounters Average AlarmActive Avg.'] == 0.0)
    limit_ok = (df['Active power limit'] >= 2900.0)
    derate_ok = (~df['Grid Production Power InternalDerateState'].isin([19.0, 35.0, 37.0])) | (df['Grid Production Power InternalDerateTime'] <= 10.0)
    is_pure = run_ok & alarm_ok & limit_ok & derate_ok
    assert is_pure.iloc[0] == True


def test_curtailment_and_internal_derate_separation():
    """YAT/Curtailment talimatı saatleri ile talimat dışı dahili derating'lerin ayrıştırıldığını doğrular."""
    from config.data_paths import oku_daily as _dp_gunluk
    df_daily = pd.read_parquet(str(_dp_gunluk("2 - Bandirma WPP")))
    assert 'Curtail_Loss_MWh' in df_daily.columns
    assert 'Curtail_Down_Loss_MWh' in df_daily.columns
    assert 'Curtail_Derate_Loss_MWh' in df_daily.columns
    assert 'Derate_Loss_MWh' in df_daily.columns
    assert 'Down_Loss_MWh' in df_daily.columns
    assert 'Underperf_MWh' in df_daily.columns

    # Bandırma genelinde YAT kısıntısı ~14.1 GWh, talimat dışı derate ~0.7 GWh
    total_curtail = df_daily['Curtail_Loss_MWh'].sum()
    total_derate = df_daily['Derate_Loss_MWh'].sum()
    assert total_curtail > 10000.0  # >10 GWh
    assert total_derate > 100.0     # >100 MWh


def test_micro_down_presence_and_event_separation():
    """Tüm markalarda standart kayıp ayrıştırması gereği Micro_Down=0 ve arıza kaybının Event Log'a eşit olduğunu doğrular."""
    from config.data_paths import oku_daily as _dp_gunluk2
    df_daily = pd.read_parquet(str(_dp_gunluk2("2 - Bandirma WPP")))
    assert 'Micro_Down_Loss_MWh_IEC' in df_daily.columns
    assert 'Down_Loss_MWh_IEC' in df_daily.columns
    assert 'Event_Down_Loss_MWh_IEC' in df_daily.columns

    micro_sum = df_daily['Micro_Down_Loss_MWh_IEC'].sum()
    down_sum = df_daily['Down_Loss_MWh_IEC'].sum()
    event_sum = df_daily['Event_Down_Loss_MWh_IEC'].sum()

    assert micro_sum == pytest.approx(0.0)
    assert event_sum > 4500.0
    assert down_sum == pytest.approx(event_sum)


def test_ge_external_vs_internal_power_limit_separation_and_closure():
    """GE External Power Limit -> YAT/Curtailment, Internal Power Limit -> Derate_Loss (sıfır çift sayım)."""
    from loaders.daily_summary_builder import compute_pure_normal_mask

    ts = pd.date_range("2026-11-10 00:00", periods=4, freq="10min")
    # Theo = 5000 kW her 4 dilimde
    df_scada = pd.DataFrame(
        {
            "PCTimeStamp": ts,
            "Turbine": ["WTG01"] * 4,
            "ActivePower_kW": [5000.0, 2500.0, 3500.0, 2400.0],
            "WindSpeed_ms": [12.0, 12.0, 12.0, 12.0],
            "AmbientTemp_C": [15.0, 15.0, 15.0, 15.0],
            # Kolon sırası kasıtlı: Internal önce, External sonra, ActivePowerLimit en sonda
            "Internal Power Limit": [5530.0, 5530.0, 3500.0, 4000.0],
            "External Power Limit": [6636.0, 2500.0, 6636.0, 2500.0],
            "ActivePowerLimit_kW": [5530.0, 2500.0, 3500.0, 2500.0],
        }
    )
    curve_df = pd.DataFrame({"WindSpeed": [0.0, 12.0, 25.0], "Power": [0.0, 5000.0, 5000.0]})
    curves = {"PC_GE": curve_df}
    mapping = {"WTG01": "PC_GE"}
    t_meta = {"WTG01": {"manufacturer": "GE", "capacity_kw": 5530.0}}

    pure = compute_pure_normal_mask(
        df_scada,
        plant_name="Test GE Plant",
        mapping=mapping,
        curves=curves,
        turbine_meta=t_meta,
    )
    # Yalnızca 0. dilim saf normal; 1 (External), 2 (Internal), 3 (İkisi birden) False olmalı
    assert pure.tolist() == [True, False, False, False]

    ds = build_daily_summary(
        plant_name="Test GE Plant",
        df_scada=df_scada,
        df_event=None,
        mapping=mapping,
        curves=curves,
        turbine_meta=t_meta,
    )
    row = ds.iloc[0]
    k = 10.0 / 60.0 / 1000.0  # kW -> MWh (10 dk)
    # External Curtailment: dilim 1 (2500 kW) + dilim 3 (4000->2500 = 1500 kW) = 4000 kW
    assert row["Curtail_Derate_Loss_MWh"] == pytest.approx(4000.0 * k, rel=1e-4)
    # Internal Derate: dilim 2 (1500 kW) + dilim 3 (5000->4000 = 1000 kW) = 2500 kW
    assert row["Derate_Loss_MWh"] == pytest.approx(2500.0 * k, rel=1e-4)
    # Pure Underperf: dilim 3'te 2500 limitinin altında kalan 100 kW
    assert row["Underperf_MWh"] == pytest.approx(100.0 * k, rel=1e-4)
    # Enerji bilançosu kapanışı: Prod + Curtail + Derate + Underperf == Theo
    lhs = row["Prod_MWh"] + row["Curtail_Loss_MWh"] + row["Derate_Loss_MWh"] + row["Underperf_MWh"]
    assert lhs == pytest.approx(row["Theo_MWh"], rel=1e-4)



