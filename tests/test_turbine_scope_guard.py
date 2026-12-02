"""
Türbin kapsam bekçisi testleri: saha-dışı kod tespiti + gerçek veride sıfır
yanlış alarm. Salt gözlem fonksiyonudur; hesap/UI değiştirmez.
"""
import pandas as pd
from loaders.metadata_loader import log_unknown_turbines, load_turbine_metadata


def test_unknown_detected():
    meta = {"WTG01": {}, "WTG02": {}}
    n = log_unknown_turbines(pd.Series(["WTG01", "T99", "WTG02"]), meta, "test")
    assert n == 1


def test_all_known_silent():
    meta = {"WTG01": {}, "WTG02": {}}
    assert log_unknown_turbines(pd.Series(["WTG01", "WTG02"]), meta, "test") == 0


def test_empty_meta_silent():
    assert log_unknown_turbines(pd.Series(["X"]), {}, "test") == 0
    assert log_unknown_turbines(pd.Series([], dtype=object), {"WTG01": {}}, "test") == 0


def test_real_bandirma_no_false_alarm():
    from config.data_paths import oku_scada as _dp_oku_scada_t
    df = pd.read_parquet(str(_dp_oku_scada_t("2 - Bandirma WPP")), columns=["Turbine"])
    meta = load_turbine_metadata().get("2 - Bandirma WPP", {})
    assert meta, "Bandırma metadata boş olmamalı"
    assert log_unknown_turbines(df["Turbine"], meta, "gercek-veri") == 0


def test_cross_plant_pollution_detected():
    meta = load_turbine_metadata().get("2 - Bandirma WPP", {})
    from config.data_paths import oku_scada as _dp_oku_scada_t2
    df = pd.read_parquet(str(_dp_oku_scada_t2("2 - Bandirma WPP")), columns=["Turbine"])
    polluted = pd.concat([df["Turbine"], pd.Series(["HARMANLIK-T01", "WTG01"])],
                         ignore_index=True)
    assert log_unknown_turbines(polluted, meta, "sızıntı-simulasyonu") >= 1
