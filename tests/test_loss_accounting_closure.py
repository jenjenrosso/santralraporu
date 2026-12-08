"""
Loss Accounting Closure and Regression Tests (Faz 1, 2, 3)
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

import numpy as np
import pandas as pd
import pytest

from calculators.losses import (
    calculate_power_curve_anomalies_cached,
    calculate_event_losses,
    integrate_power_series_kwh,
    integrate_power_series_mwh
)


def _sample_pc_curves():
    """Doğrusal referans güç eğrisi: 0 m/s -> 0 kW, 15 m/s -> 3000 kW (Rated)."""
    ws = np.linspace(0, 25, 26)
    p = np.clip(ws * 200.0, 0.0, 3000.0)
    return {"PC_TEST": pd.DataFrame({"WindSpeed": ws, "ActivePower": p})}


def test_loss_accounting_exact_closure():
    """
    Kayıp Muhasebesi Kapanış Eşitliği:
    Beklenen Enerji = Fiili Enerji + Duruş Kaybı + Düşük Performans Kaybı - Aşırı Üretim Kazancı
    (Gross_Expected = Actual + Downtime_Loss + Underperf_Loss - Overperf_Gain)
    """
    n = 30
    ts = pd.date_range("2026-03-01 00:00", periods=n, freq="10min")
    rng = np.random.default_rng(42)

    # 10 duruş, 10 underperf, 10 overperf
    powers = np.concatenate([
        np.zeros(10),  # Duruş
        np.full(10, 1000.0),  # Beklenen 1600 iken 1000 (Underperf)
        np.full(10, 2200.0)   # Beklenen 1600 iken 2200 (Overperf)
    ])
    winds = np.full(n, 8.0)  # 8 m/s -> Beklenen 1600 kW

    df = pd.DataFrame({
        "PCTimeStamp": ts,
        "Turbine": ["T01"] * n,
        "Wind": winds,
        "Power": powers
    })

    res = calculate_power_curve_anomalies_cached(
        df_filtered=df,
        wind_col="Wind",
        power_col="Power",
        wind_speed_range=(3.0, 25.0),
        pc_mapping={"T01": "PC_TEST"},
        pc_curves=_sample_pc_curves(),
        plant_meta={},
        use_density=False
    )

    assert not res.empty
    row = res.iloc[0]

    gross_exp = row["Gross_Expected_MWh"]
    actual = row["Actual_MWh"]
    downtime = row["Downtime_Loss_MWh"]
    underperf = row["Underperf_Loss_MWh"]
    overperf = row["Overperf_Gain_MWh"]

    # Matematiksel denklik kontrolü:
    reconstructed_actual = gross_exp - downtime - underperf + overperf
    assert abs(actual - reconstructed_actual) < 1e-5, (
        f"Kayıp muhasebesi kapanmadı! Fiili: {actual}, Yeniden Kurulan: {reconstructed_actual}"
    )


def test_discontinuous_downtime_no_artificial_inflation():
    """
    Zaman Serisi Parçalanma Testi (76 saatlik aralık bug'ı):
    Pazartesi 10:00'da 1 dilim duruş + Perşembe 14:00'te 1 dilim duruş.
    Eski kodda iki duruş arası np.diff ile 1 saate (60 dk) kırpılıp şişiyordu.
    Yeni kodda her duruş kendi 10 dakikalık (0.1667 h) gerçek süresiyle hesaplanmalıdır.
    """
    ts = pd.to_datetime([
        "2026-03-02 10:00",  # Pazartesi duruş (10 dk)
        "2026-03-02 10:10",  # Çalışma
        "2026-03-02 10:20",  # Çalışma
        "2026-03-05 14:00",  # Perşembe duruş (10 dk) - Arada 76 saat var!
    ])
    # 8 m/s rüzgar -> 1600 kW beklenen güç
    winds = [8.0, 8.0, 8.0, 8.0]
    powers = [0.0, 1600.0, 1600.0, 0.0]

    df = pd.DataFrame({
        "PCTimeStamp": ts,
        "Turbine": ["T01"] * 4,
        "Wind": winds,
        "Power": powers
    })

    res = calculate_power_curve_anomalies_cached(
        df_filtered=df,
        wind_col="Wind",
        power_col="Power",
        wind_speed_range=(3.0, 25.0),
        pc_mapping={"T01": "PC_TEST"},
        pc_curves=_sample_pc_curves(),
        plant_meta={},
        use_density=False
    )

    row = res.iloc[0]
    # 2 duruş dilimi var: Her biri 10 dk (1/6 saat) x 1600 kW = 266.67 kWh = 0.2667 MWh
    # Toplam duruş kaybı: 2 x 0.2667 = 0.5333 MWh olmalıdır.
    # Eski hatalı kodda 1.0h tavanı yüzünden 1.6 MWh + 0.266 MWh = ~1.86 MWh çıkıyordu!
    assert abs(row["Downtime_Loss_MWh"] - (2 * 1600.0 * (10.0 / 60.0) / 1000.0)) < 1e-4
    # Büyük veri boşluğu tespiti: Aradaki 76 saatlik kopma şeffafça yakalanmalı
    assert row["Missing_Data_Hours"] > 70.0
    assert "Veri Boşluğu" in row["Data_Quality_Flag"]


def test_algebraic_closure_and_optional_wind_filter():
    """
    Analyst Geri Bildirimi Doğrulaması:
    1. Net_Loss_MWh == Downtime_Loss_MWh + Underperf_Loss_MWh - Overperf_Gain_MWh (Cebirsel özdeşlik)
    2. wind_speed_range=None ile tüm rüzgar aralıklarının (0-50 m/s) tam muhasebeye girmesi.
    """
    ts = pd.date_range("2026-03-01 00:00", periods=6, freq="10min")
    # 2.0 m/s (düşük), 8.0 m/s (normal), 28.0 m/s (fırtına)
    winds = [2.0, 8.0, 8.0, 8.0, 28.0, 8.0]
    powers = [0.0, 1400.0, 1800.0, 0.0, 0.0, 1600.0]
    df = pd.DataFrame({
        "PCTimeStamp": ts,
        "Turbine": ["T01"] * 6,
        "Wind": winds,
        "Power": powers
    })

    # wind_speed_range=None ile çağrıldığında 2.0 m/s ve 28.0 m/s elenmez (6 kaydın 6'sı da kalır)
    res = calculate_power_curve_anomalies_cached(
        df_filtered=df,
        wind_col="Wind",
        power_col="Power",
        wind_speed_range=None,
        pc_mapping={"T01": "PC_TEST"},
        pc_curves=_sample_pc_curves(),
        plant_meta={},
        use_density=False
    )

    row = res.iloc[0]
    assert row["Record_Count"] == 6
    # Cebirsel kapanış: Total_Loss == Net_Loss == Down + Under - Over
    expected_net = row["Downtime_Loss_MWh"] + row["Underperf_Loss_MWh"] - row["Overperf_Gain_MWh"]
    assert abs(row["Total_Loss_MWh"] - expected_net) < 1e-5
    assert abs(row["Net_Loss_MWh"] - expected_net) < 1e-5


def test_missing_pc_curve_returns_nan_not_five_percent():
    """
    Power Curve Olmayan Türbin Testi:
    Güç eğrisi bulunamadığında yapay actual * 1.05 yazılmaz; NaN ve dürüst durum dönülür.
    """
    ts = pd.date_range("2026-03-01 00:00", periods=5, freq="10min")
    df = pd.DataFrame({
        "PCTimeStamp": ts,
        "Turbine": ["T99"] * 5,
        "Wind": [8.0] * 5,
        "Power": [1500.0] * 5
    })

    res = calculate_power_curve_anomalies_cached(
        df_filtered=df,
        wind_col="Wind",
        power_col="Power",
        wind_speed_range=(3.0, 25.0),
        pc_mapping={"T99": "MISSING_PC"},
        pc_curves={},  # PC kataloğu boş
        plant_meta={},
        use_density=False
    )

    assert not res.empty
    row = res.iloc[0]
    assert np.isnan(row["Gross_Expected_MWh"])
    assert np.isnan(row["Total_Loss_MWh"])
    assert np.isnan(row["Net_Loss_MWh"])
    assert np.isnan(row["Deviation_Pct"])
    assert "Tanımsız" in row["Diagnosis"]


def test_calculate_event_losses_dynamic_dt():
    """
    calculate_event_losses fonksiyonunun dinamik zaman adımı entegrasyonu.
    """
    ts = pd.date_range("2026-03-01 10:00", periods=6, freq="10min")
    df_scada = pd.DataFrame({
        "PCTimeStamp": ts,
        "Turbine": ["T01"] * 6,
        "Calculated_Possible_Power_kW": [1200.0] * 6,
        "Data_Source": ["Orijinal"] * 6
    })

    df_event = pd.DataFrame({
        "Turbine": ["T01"],
        "Time from": ["2026-03-01 10:00"],
        "Time to": ["2026-03-01 10:30"],  # 4 dilim (10:00, 10:10, 10:20, 10:30)
        "Duration (Min)": [30.0]
    })

    res = calculate_event_losses(
        df_event=df_event,
        df_scada=df_scada,
        mapping={"T01": "PC_TEST"},
        curves=_sample_pc_curves(),
        use_density=False
    )

    assert not res.empty
    # 10:00-10:30 olayi tam 30 dk'dir: 3 dilim x 1200 kW x (10/60) h = 600 kWh.
    # (02/2026 duzeltmesi: bitis anindaki 10:30 ornegi tam dilim sayilmaz;
    # eski kilit 800 kWh %33 fazla sayiyordu.)
    lost_kwh = res.iloc[0]["Calculated Lost kWh (Standart)"]
    assert abs(lost_kwh - 600.0) < 1.0
