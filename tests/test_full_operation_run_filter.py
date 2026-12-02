# -*- coding: utf-8 -*-
"""Run sayacı güvenilirliği — güç eğrisi filtre regresyonları.

Kıyıköy Gamesa (Run=0/NaN) ve Saros GE (seyrek Run) verisinde
`p>0 & run>=599` bütün gerçekleşen eğriyi siliyordu.
"""
import numpy as np
import pandas as pd

from services.performance_pipeline import filter_full_operation_slices

RUN = "HourCounters Average Run Avg."


def test_guvenilir_sayacta_tam_calisir_sarti_korunur():
    df = pd.DataFrame({RUN: [600.0, 600.0, 0.0, 300.0], "ActivePower_kW": [100.0] * 4})
    out = filter_full_operation_slices(df, RUN)
    assert len(out) == 2


def test_gamesa_sifir_sayac_egriyi_bosaltmaz():
    df = pd.DataFrame({
        "Turbine": ["WTG01"] * 4,
        RUN: [0.0, 0.0, np.nan, 0.0],
        "ActivePower_kW": [100.0] * 4,
    })
    out = filter_full_operation_slices(df, RUN)
    assert len(out) == 4


def test_ge_seyrek_sayac_egriyi_bosaltmaz():
    df = pd.DataFrame({
        "Turbine": ["WTG01"] * 20,
        RUN: [600.0] + [np.nan] * 19,  # %5 dolu
        "ActivePower_kW": [100.0] * 20,
    })
    out = filter_full_operation_slices(df, RUN)
    assert len(out) == 20


def test_turbin_bazinda_karma_guvenilirlik():
    df = pd.DataFrame({
        "Turbine": ["WTG01", "WTG01", "WTG02", "WTG02", "WTG02"],
        RUN: [0.0, np.nan, 600.0, 0.0, 600.0],
        "ActivePower_kW": [100.0] * 5,
    })
    out = filter_full_operation_slices(df, RUN)
    # WTG01 sayacı güvenilmez -> iki satır da kalır.
    # WTG02 güvenilir -> yalnızca iki tam-çalışır satır kalır.
    assert len(out[out["Turbine"] == "WTG01"]) == 2
    assert len(out[out["Turbine"] == "WTG02"]) == 2


def test_run_kolonu_yoksa_dokunmaz():
    df = pd.DataFrame({"ActivePower_kW": [100.0, 0.0]})
    out = filter_full_operation_slices(df, None)
    pd.testing.assert_frame_equal(out, df)


def test_gercek_kiyikoy_gamesa_noktasi_kaybolmaz():
    from config.data_paths import oku_scada
    d = pd.read_parquet(str(oku_scada("6 - Kiyikoy WPP")), columns=["Turbine", RUN, "ActivePower_kW"])
    d = d[d["Turbine"] == "WTG01"]
    out = filter_full_operation_slices(d, RUN)
    assert (out["ActivePower_kW"] > 0).sum() > 1000


def test_gercek_saros_ge_noktasi_kaybolmaz():
    from config.data_paths import oku_scada
    d = pd.read_parquet(str(oku_scada("9 - Saros WPP")), columns=["Turbine", RUN, "ActivePower_kW"])
    d = d[d["Turbine"] == "WTG01"]
    out = filter_full_operation_slices(d, RUN)
    assert (out["ActivePower_kW"] > 0).sum() > 1000
