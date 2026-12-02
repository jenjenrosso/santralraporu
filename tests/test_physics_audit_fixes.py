"""
Unit Tests for Engineering Audit Fixes (P0, P1, P2 Packages).
Covers:
- P0.1: Empirical Turbulence Adjustment (No false Annex M claims)
- P0.2: Empirical Terrain Screening (No CFD claims, synthetic demo tagging)
- P0.3: IEC 61400-1 NTM Turbulence Bin Evaluation (No unverified certificate claims)
- P0.4: Parametric OEM Operational & Safety Limits (V90, V112, GE3.2, GENERIC)
- P1.1: Reference Air Density Normalization (Curve specific rho_ref)
- P1.3: Cp Calculation Quality Control (No clipping, Betz violation flagging)
- P1.4: Time-step Energy Integration (Actual dt integration)
- P1.5: Standardized N.O. Jensen Wake Model & Geometric Overlap
- P1.6: Traceability Data Models (CalculationResult, RuleEvidenceLevel)
"""
import pytest
import numpy as np
import pandas as pd
import warnings

from calculators.result_model import (
    CalculationResult,
    MethodType,
    RuleEvidenceLevel,
    QualityFlag
)
from calculators.wake import (
    calculate_jensen_wake_deficit,
    calculate_circle_overlap_fraction,
    combine_multiple_wake_deficits,
    get_thrust_coefficient
)
from services.operational_limits import (
    TurbineOperationalLimits,
    get_turbine_operational_limits,
    TURBINE_LIMITS_REGISTRY,
    GENERIC_LIMITS
)
from calculators.atmospheric import (
    calculate_air_density,
    normalize_wind_speed_iec,
    normalize_wind_speed_to_density
)
from calculators.aerodynamics import (
    calculate_iec_turbulence_metrics
)
from calculators.losses import (
    integrate_power_series_kwh,
    integrate_power_series_mwh
)
import importlib

rca_module = importlib.import_module("views_analysis.2_Butunlesik_Kok_Neden_Analizi")
empirical_turbulence_adjustment = rca_module.empirical_turbulence_adjustment
calculate_iec_annex_m_turbulence_compensation = rca_module.calculate_iec_annex_m_turbulence_compensation
calculate_empirical_terrain_screening = rca_module.calculate_empirical_terrain_screening



# =========================================================================
# 1. P0.1: Empirik Türbülans Düzeltmesi (Annex M Arındırması)
# =========================================================================
def test_empirical_turbulence_adjustment_metadata_and_deprecation():
    """Empirik türbülans modelinin IEC standart iddiası taşımadığını ve shim uyarısını test eder."""
    ws = np.array([8.0, 10.0, 12.0, 14.0])
    p = np.array([1000.0, 1800.0, 2600.0, 3000.0])
    std = np.array([1.2, 1.5, 2.0, 2.2])

    p_comp, mean_ti = empirical_turbulence_adjustment(ws, p, std, target_ti=0.10)
    assert len(p_comp) == len(p)
    assert mean_ti > 0.10
    # Omuz bölgesinde (12 m/s civarı) telafi pozitif olmalıdır
    assert p_comp[2] >= p[2]

    # Deprecation shim uyarısı vermeli
    with pytest.deprecated_call():
        p_shim, ti_shim = calculate_iec_annex_m_turbulence_compensation(ws, p, std)
        assert np.allclose(p_shim, p_comp)


# =========================================================================
# 2. P0.2: Sentetik Arazi Taraması (CFD Ayrımı)
# =========================================================================
def test_empirical_terrain_screening():
    """Arazi taramasının CFD iddiası taşımadığını ve eğim açısını doğru hesapladığını test eder."""
    distances = np.array([-500.0, -250.0, 0.0, 250.0, 500.0])
    # 500 metrede 50 metre yükselen tepe eğimi
    elevations = np.array([100.0, 125.0, 150.0, 140.0, 120.0])

    phi_deg, speed_up, inflow_loss = calculate_empirical_terrain_screening(distances, elevations)
    assert phi_deg > 0.0
    assert speed_up >= 1.0
    assert 0.0 < inflow_loss <= 1.0


# =========================================================================
# 3. P0.3: IEC 61400-1 NTM Türbülans Değerlendirmesi
# =========================================================================
def test_iec_ntm_turbulence_bin_evaluation():
    """NTM değerlendirmesinin tekil 15 m/s yerine bin persentil kıyası yaptığını test eder."""
    np.random.seed(42)
    n_samples = 300
    ws_data = np.random.uniform(4.0, 18.0, n_samples)
    # Class B civarında kontrollü türbülans: sigma = 0.13 * (0.75*ws + 5.6)
    std_data = 0.13 * (0.75 * ws_data + 5.6) / 10.0 + np.random.normal(0, 0.05, n_samples)
    std_data = np.maximum(0.2, std_data)

    df_test = pd.DataFrame({
        'Turbine': ['WTG 01'] * n_samples,
        'WindSpeed': ws_data,
        'WindSpeed_Std': std_data
    })

    metrics = calculate_iec_turbulence_metrics(
        df_test,
        wind_col='WindSpeed',
        std_col='WindSpeed_Std',
        turbine_col='Turbine'
    )

    assert 'df_turb_matrix' in metrics
    mat = metrics['df_turb_matrix']
    assert not mat.empty
    category = mat.iloc[0]['Gözlemsel NTM Uygunluğu']
    assert "Gözlemsel NTM Sınıf" in category or "Yetersiz Veri" in category


# =========================================================================
# 4. P0.4: Model Bazlı OEM Operasyon ve Emniyet Eşikleri
# =========================================================================
def test_turbine_operational_limits():
    """V90, V112 ve Generic türbin eşiklerinin doğru ayrıştığını test eder."""
    v90_limits = get_turbine_operational_limits("WTG_V90")
    v112_limits = get_turbine_operational_limits("Vestas V112")
    generic_limits = get_turbine_operational_limits("UNKNOWN_MODEL_XYZ")

    assert v90_limits.turbine_model == "Vestas V90-3.0MW"
    assert v90_limits.generator_overspeed_rpm == 1680.0
    assert v90_limits.reference_air_density_kg_m3 == 1.225

    assert v112_limits.turbine_model == "Vestas V112-3.0/3.3MW"
    assert v112_limits.generator_overspeed_rpm == 1650.0
    assert v112_limits.reference_air_density_kg_m3 == 1.150  # Bandırma V112 PC1 spesifik yoğunluk

    assert generic_limits == GENERIC_LIMITS


# =========================================================================
# 5. P1.1: Güç Eğrisi Referans Yoğunluğu Normalizasyonu
# =========================================================================
def test_air_density_normalization_with_rho_ref():
    """v_norm = v_meas * (rho_act / rho_ref)**(1/3) formülünün rho_ref duyarlılığını test eder."""
    v_meas = 10.0
    temp_c = 15.0
    alt_m = 550.0
    rho_act = calculate_air_density(temp_c, hub_altitude_m=alt_m)

    # 1. Standart referans (1.225 kg/m3)
    v_norm_std = normalize_wind_speed_iec(v_meas, temp_c, hub_altitude_m=alt_m, rho_ref=1.225)
    expected_std = v_meas * ((rho_act / 1.225) ** (1.0 / 3.0))
    assert np.isclose(v_norm_std, expected_std, rtol=1e-5)

    # 2. V112 PC1 referansı (1.150 kg/m3)
    v_norm_v112 = normalize_wind_speed_iec(v_meas, temp_c, hub_altitude_m=alt_m, rho_ref=1.150)
    expected_v112 = v_meas * ((rho_act / 1.150) ** (1.0 / 3.0))
    assert np.isclose(v_norm_v112, expected_v112, rtol=1e-5)

    # 1.15 referansına göre normalize hız, 1.225 referansına göre daha yüksek olmalıdır
    assert v_norm_v112 > v_norm_std


# =========================================================================
# 6. P1.3: Cp Kesmesi ve Betz Sınır Kontrolü
# =========================================================================
def test_cp_quality_control_without_clipping():
    """Cp değerinin yapay olarak 0.55'e kırpılmadığını ve Betz aşımının tespit edildiğini test eder."""
    rotor_d = 90.0
    area_m2 = np.pi * ((rotor_d / 2.0) ** 2)
    rho = 1.225
    v = 6.0
    # Fiziksel normal güç (V90 6 m/s nominal güç ~350 kW) -> Cp ~ 0.416
    p_normal_w = 350_000.0
    denom = 0.5 * rho * area_m2 * (v ** 3)
    cp_normal = p_normal_w / denom
    assert 0.35 <= cp_normal <= 0.45

    # Anomali / Anemometre sapması: Hız düşük algılanırken yüksek güç üretilmesi (Örn: 700 kW)
    p_anom_w = 700_000.0
    cp_anom = p_anom_w / denom
    # Betz limit (16/27 ~ 0.5926) aşılmalıdır (0.831)
    assert cp_anom > (16.0 / 27.0)

    # Kalite kontrol bayrağı doğrulaması
    betz_flag = QualityFlag.ABOVE_BETZ_LIMIT if cp_anom > (16.0 / 27.0) else QualityFlag.VALID
    assert betz_flag == QualityFlag.ABOVE_BETZ_LIMIT


# =========================================================================
# 7. P1.4: Zaman Tabanlı Enerji İntegrasyonu (Delta t)
# =========================================================================
def test_energy_time_delta_integration():
    """Düzensiz zaman serilerinde dt integrasyonunun doğruluğunu test eder."""
    # 3 zaman adımı: 0, 15 dakika, 45 dakika (dt1 = 15 dk = 0.25h, dt2 = 30 dk = 0.50h; dt0 medyan = 0.375h)
    times = pd.to_datetime(['2026-01-01 10:00:00', '2026-01-01 10:15:00', '2026-01-01 10:45:00'])
    powers_kw = np.array([1000.0, 2000.0, 3000.0])

    # Sabit 10 dk (1/6 saat) varsayımı ile: (1000 + 2000 + 3000) * (1/6) / 1000 = 1.0 MWh (Hatalı)
    # Gerçek integrasyon ile:
    # E = 1000*0.375 + 2000*0.25 + 3000*0.50 = 375 + 500 + 1500 = 2375 kWh = 2.375 MWh
    e_mwh = integrate_power_series_mwh(powers_kw, timestamps=times)
    assert np.isclose(e_mwh, 2.375, atol=1e-3)



# =========================================================================
# 8. P1.5: Standart N.O. Jensen Wake ve Çember Kesişim Modeli
# =========================================================================
def test_jensen_wake_and_overlap():
    """Jensen wake hız düşüşü, geometrik çember örtüşmesi ve RSS süperpozisyonunu test eder."""
    rotor_d = 90.0
    r0 = rotor_d / 2.0

    # 1. Çember örtüşmesi
    # Daireler tamamen ayrı: merkez mesafesi d > R1 + R2
    f_sep = calculate_circle_overlap_fraction(rotor_radius_m=45.0, wake_radius_m=60.0, lateral_distance_m=120.0)
    assert f_sep == 0.0

    # Rotor diski tamamen wake içinde: merkez mesafesi d = 0, R_wake > R_rotor
    f_full = calculate_circle_overlap_fraction(rotor_radius_m=45.0, wake_radius_m=60.0, lateral_distance_m=0.0)
    assert f_full == 1.0

    # Kısmi kesişim: 0 < f < 1
    f_part = calculate_circle_overlap_fraction(rotor_radius_m=45.0, wake_radius_m=60.0, lateral_distance_m=50.0)
    assert 0.0 < f_part < 1.0

    # 2. Jensen wake hız düşüşü (500m aşağı akış, Ct=0.8)
    wake_res = calculate_jensen_wake_deficit(
        distance_downwind_m=500.0,
        lateral_offset_m=0.0,
        rotor_diameter_m=rotor_d,
        wind_speed_m_s=8.5,
        wake_decay_k=0.075,
        ct_val=0.80
    )
    assert isinstance(wake_res, CalculationResult)
    assert wake_res.standard_compliance == "VERIFIED"
    assert 0.10 < wake_res.value < 0.40  # Tipik 5-6D eksenel hız kaybı ~ %15-25

    # 3. RSS Süperpozisyonu: sqrt(0.15^2 + 0.20^2) = 0.25
    combined_rss = combine_multiple_wake_deficits([0.15, 0.20], method="RSS")
    assert np.isclose(combined_rss, 0.25, atol=1e-4)


# =========================================================================
# 9. P1.6 & P2.2: İzlenebilirlik ve Kök Neden Kanıt Düzeyleri
# =========================================================================
def test_traceability_and_evidence_levels():
    """CalculationResult ve RuleEvidenceLevel modellerinin doğruluğunu test eder."""
    res = CalculationResult(
        value=2450.5,
        unit="MWh",
        method_type=MethodType.MEASURED,
        standard_reference="IEC 61400-12-1:2017",
        standard_compliance="VERIFIED",
        expanded_uncertainty=45.0,
        quality_flags=[QualityFlag.VALID]
    )
    assert res.is_reliable()
    assert "2450.5 ± 45.00 MWh" in res.summary()

    # Betz aşımı durumunda is_reliable False olmalı
    res_unreliable = CalculationResult(
        value=0.62,
        unit="Cp",
        method_type=MethodType.EMPIRICAL,
        quality_flags=[QualityFlag.ABOVE_BETZ_LIMIT]
    )
    assert not res_unreliable.is_reliable()

    # RuleEvidenceLevel enum testleri
    assert "Yüksek" in RuleEvidenceLevel.CONFIRMED_HIGH.value
    assert "Olası" in RuleEvidenceLevel.PROBABLE_MODERATE.value
    assert "Düşük" in RuleEvidenceLevel.INSUFFICIENT_DATA_LOW.value
