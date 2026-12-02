"""
Regression & End-to-End Mathematical Calculation Test Suite.
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu
"""
import pytest
import pandas as pd
import numpy as np
from data_processor import resolve_scada_schema, calculate_air_density

def test_scada_schema_resolution_robustness():
    """Farklı sütun sıralarında ve adlandırmalarda şemanın doğru çözümlendiğini doğrular."""
    # 1. Standart SCADA veri çerçevesi
    df_std = pd.DataFrame({
        "PCTimeStamp": pd.date_range("2026-01-01", periods=5, freq="10min"),
        "ActivePower": [1200.0, 1500.0, 1800.0, 2100.0, 2300.0],
        "WindSpeed": [6.5, 7.2, 8.1, 9.4, 10.5],
        "Turbine": ["T01", "T01", "T01", "T01", "T01"]
    })
    schema_std = resolve_scada_schema(df_std)
    assert schema_std.is_valid is True
    assert schema_std.time_col == "PCTimeStamp"
    assert schema_std.power_col == "ActivePower"
    assert schema_std.wind_col == "WindSpeed"
    assert schema_std.turbine_col == "Turbine"

    # 2. Sütun sırası karışık ve Türkçe adlandırılmış veri çerçevesi
    df_tr = pd.DataFrame({
        "Türbin": ["T02"] * 5,
        "Rüzgar Hızı": [5.0, 6.0, 7.0, 8.0, 9.0],
        "Aktif Güç": [800.0, 1100.0, 1400.0, 1700.0, 2000.0],
        "Zaman": pd.date_range("2026-01-01", periods=5, freq="10min")
    })
    schema_tr = resolve_scada_schema(df_tr)
    assert schema_tr.is_valid is True
    assert schema_tr.time_col == "Zaman"
    assert schema_tr.power_col == "Aktif Güç"
    assert schema_tr.wind_col == "Rüzgar Hızı"
    assert schema_tr.turbine_col == "Türbin"

    # 3. Güç sütunu eksik veri çerçevesi (Asla rastgele kolon seçmemeli, is_valid=False dönmeli)
    df_broken = pd.DataFrame({
        "PCTimeStamp": pd.date_range("2026-01-01", periods=5, freq="10min"),
        "BearingTemp": [45.0, 46.0, 47.0, 48.0, 49.0],  # Güç değil sıcaklık!
        "WindSpeed": [7.0, 7.5, 8.0, 8.5, 9.0]
    })
    schema_broken = resolve_scada_schema(df_broken)
    assert schema_broken.is_valid is False
    assert schema_broken.power_col is None
    assert any("Aktif Güç" in w for w in schema_broken.warnings)

def test_air_density_calculation_regression():
    """IEC 61400-12 standart hava yoğunluğu formülünün doğruluğunu test eder."""
    # Deniz seviyesi (0 m irtifa, 15 °C) standart yoğunluk ~1.225 kg/m³
    rho_std = calculate_air_density(ambient_temp_c=15.0, hub_altitude_m=0.0)
    assert round(rho_std, 3) == 1.225

    # Soğuk hava (0 °C) -> daha yüksek yoğunluk
    rho_cold = calculate_air_density(ambient_temp_c=0.0, hub_altitude_m=0.0)
    assert rho_cold > rho_std

    # Yüksek irtifa (1000 m) -> daha düşük yoğunluk
    rho_high = calculate_air_density(ambient_temp_c=15.0, hub_altitude_m=1000.0)
    assert rho_high < rho_std

