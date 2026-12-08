# -*- coding: utf-8 -*-
"""Filo çaplı olası kısıntı dedektörü testleri."""
import numpy as np
import pandas as pd

from services.fleet_curtailment_detector import (
    curtailment_intervals_to_mask,
    detect_fleet_curtailment_intervals,
)

TS = "PCTimeStamp"


def _df(n_slices=3, turbines=("WTG01", "WTG02", "WTG03"), ratio=1.0, expected=1000.0):
    rows = []
    for i in range(n_slices):
        for t in turbines:
            rows.append({
                TS: pd.Timestamp("2026-05-01") + pd.Timedelta(minutes=10 * i),
                "Turbine": t,
                "ActivePower_kW": expected * ratio,
                "Theo_kW": expected,
            })
    return pd.DataFrame(rows)


def test_filo_genelinde_dusus_30_dakikadan_uzunsa_yakalanir():
    intervals = detect_fleet_curtailment_intervals(_df(n_slices=3, ratio=0.80), TS)
    assert len(intervals) == 1
    start, end = intervals[0]
    assert start == pd.Timestamp("2026-05-01")
    assert end == pd.Timestamp("2026-05-01 00:30")


def test_tek_turbin_dususu_kisinti_sayilmaz():
    df = _df(n_slices=3, ratio=1.0)
    df.loc[df["Turbine"] == "WTG01", "ActivePower_kW"] *= 0.5
    assert detect_fleet_curtailment_intervals(df, TS) == []


def test_iki_dilimlik_dusus_min_sureyi_gecmez():
    assert detect_fleet_curtailment_intervals(_df(n_slices=2, ratio=0.80), TS) == []


def test_dusuk_beklenen_gucte_oran_kullanilmaz():
    df = _df(n_slices=3, ratio=0.5, expected=100.0)  # anma 1000'in %10'u
    rated = {f"WTG0{i}": 1000.0 for i in range(1, 4)}
    assert detect_fleet_curtailment_intervals(df, TS, rated_by_turbine=rated) == []


def test_kapsam_yetersizse_kisinti_uretilmez():
    # 4 türbinli filoda yalnızca 2 türbin geçerli veri sağlıyorsa %70 kapsam sağlanmaz.
    df = _df(n_slices=3, turbines=("WTG01", "WTG02", "WTG03", "WTG04"), ratio=0.8)
    df.loc[df["Turbine"].isin(["WTG03", "WTG04"]), "ActivePower_kW"] = np.nan
    assert detect_fleet_curtailment_intervals(df, TS) == []

    # Yalnız 2 türbin satırı gelse bile filo anma haritası 4 türbinliyse kapsam %50 kalır.
    df_two = df[df["Turbine"].isin(["WTG01", "WTG02"])].copy()
    rated4 = {f"WTG0{i}": 1000.0 for i in range(1, 5)}
    assert detect_fleet_curtailment_intervals(df_two, TS, rated_by_turbine=rated4) == []

    # 4 türbinli filoda yalnızca 2 türbin düşükse çoğunluk şartı sağlanmaz
    df4 = _df(n_slices=3, turbines=("WTG01", "WTG02", "WTG03", "WTG04"), ratio=1.0)
    df4.loc[df4["Turbine"].isin(["WTG01", "WTG02"]), "ActivePower_kW"] *= 0.8
    assert detect_fleet_curtailment_intervals(df4, TS) == []


def test_sifir_uretim_de_kisinti_oranina_girer():
    df = _df(n_slices=3, ratio=0.0)
    assert len(detect_fleet_curtailment_intervals(df, TS)) == 1


def test_tek_turbinli_filo_kisinti_uretmez():
    df = _df(n_slices=3, turbines=("WTG01",), ratio=0.5)
    assert detect_fleet_curtailment_intervals(df, TS) == []


def test_araliklar_maskesi_dogru():
    ts = pd.date_range("2026-05-01", periods=4, freq="10min")
    intervals = [(pd.Timestamp("2026-05-01 00:10"), pd.Timestamp("2026-05-01 00:30"))]
    mask = curtailment_intervals_to_mask(ts, intervals)
    assert mask.tolist() == [False, True, True, False]


def test_snapshot_pipeline_cleans_suspected_fleet_curtailment():
    from services.performance_pipeline import build_fleet_performance_snapshot

    curve = pd.DataFrame({"Wind": [0.0, 5.0, 10.0, 15.0, 25.0], "Power": [0.0, 500.0, 2000.0, 3000.0, 3000.0]})
    curves = {"PC_TEST": curve}
    mapping = {"WTG01": "PC_TEST", "WTG02": "PC_TEST", "WTG03": "PC_TEST"}

    rows = []
    # 4 normal dilim + 3 filo kısıntı dilimi (%50 güçte)
    for i in range(7):
        ts = pd.Timestamp("2026-05-01") + pd.Timedelta(minutes=10 * i)
        pwr = 1500.0 if i >= 4 else 3000.0
        for t in mapping:
            rows.append({
                "PCTimeStamp": ts,
                "Turbine": t,
                "WindSpeed_ms": 15.0,
                "ActivePower_kW": pwr,
                "AmbientTemp_C": 15.0,
                "Is_Pure_Normal": True,
            })
    df_scada = pd.DataFrame(rows)
    for density_flag in (False, True):
        snap = build_fleet_performance_snapshot(
            df_scada_period=df_scada,
            active_plant="TEST_PLANT",
            turbines=list(mapping.keys()),
            wind_col="WindSpeed_ms",
            power_col="ActivePower_kW",
            temp_col="AmbientTemp_C",
            time_col="PCTimeStamp",
            pc_mapping=mapping,
            pc_curves=curves,
            plant_meta={},
            use_density=density_flag,
            use_curtailment=True,
            use_pure_normal=True,
        )
        assert snap.suspected_curtailment_intervals_count == 1
        assert snap.removed_suspected_curtailment_rows == 9
        assert len(snap.df_clean) == 12
        assert (snap.df_clean["ActivePower_kW"] == 3000.0).all()


def test_fill_missing_temp_from_local_cache_fills_nan_and_falls_back(tmp_path):
    from loaders.meteo_service import fill_missing_temp_from_local_cache

    cache_p = tmp_path / "open_meteo_cache.parquet"
    pd.DataFrame(
        {
            "Plant": ["TEST_PLANT", "TEST_PLANT", "OTHER_PLANT"],
            "PCTimeStamp": pd.to_datetime(["2026-05-01 10:00", "2026-05-01 11:00", "2026-05-01 12:00"]),
            "WindSpeed": [7.0, 8.0, 9.0],
            "Temperature": [21.5, 23.0, 5.0],
        }
    ).to_parquet(cache_p, index=False)

    ts = pd.to_datetime(["2026-05-01 10:20", "2026-05-01 11:30", "2026-05-01 12:10", "2026-05-01 10:40"])
    temps = [np.nan, np.nan, np.nan, 19.0]  # 12:10 cache'te yok -> 15.0 fallback; 10:40 mevcut -> 19.0 korunur
    filled = fill_missing_temp_from_local_cache(
        ts, temps, plant_name="TEST_PLANT", fallback_c=15.0, cache_path=str(cache_p)
    )
    assert np.allclose(filled, [21.5, 23.0, 15.0, 19.0])


