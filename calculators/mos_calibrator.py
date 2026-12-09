"""
Adaptive Bias Correction (MOS — Model Output Statistics) & HSE Calculator
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu

2D İstatistiksel Bias Matrisi (16 Rüzgar Sektörü x 25 Hız Bini),
Topografik çarpanlar, Hız tapering, Üstel Hareketli Ortalama (EMA),
Hava yoğunluğu, Buzlanma riski ve Vinç operasyonel limitleri.
"""

from typing import Tuple, Dict, Any, Optional
import numpy as np


def get_sector_index_16(direction_deg: float) -> int:
    """Rüzgar yönünü (0-360°) 16 sektör indeksine (0-15) dönüştürür. Her sektör 22.5°'dir."""
    normalized_dir = float(direction_deg) % 360.0
    idx = int(np.floor((normalized_dir + 11.25) / 22.5)) % 16
    return idx


def get_speed_bin_index_25(speed_ms: float) -> int:
    """Rüzgar hızını (0-25 m/s) 25 binden birine eşler."""
    return int(np.clip(int(np.floor(speed_ms)), 0, 24))


def create_initial_mos_matrix() -> np.ndarray:
    """
    16 sektör x 25 hız bini boyutunda temel topografik çarpan matrisini üretir.
    - Sektör 0 (Kuzey - N): +12% (1.12)
    - Sektör 1-2 (Poyraz - NE): +20% (1.20)
    - Sektör 9-10 (Lodos - SW): +10% (1.10)
    - Diğer sektörler: -5% (0.95)
    Hız Tapering:
    - Hız > 11 m/s: -8%
    - Hız > 16 m/s: -15%
    """
    matrix = np.ones((16, 25), dtype=float)

    # 1. Sektörel temel çarpanlar
    for s in range(16):
        if s == 0:  # N
            base_mult = 1.12
        elif s in [1, 2]:  # NE (Poyraz)
            base_mult = 1.20
        elif s in [9, 10]:  # SW (Lodos)
            base_mult = 1.10
        else:
            base_mult = 0.95
        matrix[s, :] = base_mult

    # 2. Hız Tapering
    for v in range(25):
        if v > 16:
            matrix[:, v] *= 0.85
        elif v > 11:
            matrix[:, v] *= 0.92

    return matrix


def calibrate_wind_forecast(
    forecast_speed: float,
    forecast_direction: float,
    mos_matrix: Optional[np.ndarray] = None
) -> float:
    """
    Ham hava tahmin rüzgar hızını 2D MOS matrisiyle kalibre eder:
    v_calibrated = forecast_speed * MOS_Matrix[sector, speed_bin]
    """
    if mos_matrix is None:
        mos_matrix = create_initial_mos_matrix()

    s_idx = get_sector_index_16(forecast_direction)
    v_idx = get_speed_bin_index_25(forecast_speed)

    multiplier = mos_matrix[s_idx, v_idx]
    calibrated_speed = float(forecast_speed * multiplier)
    return max(0.0, calibrated_speed)


def update_mos_matrix_ema(
    mos_matrix: np.ndarray,
    actual_speed: float,
    forecast_speed: float,
    direction: float,
    alpha: float = 0.10
) -> np.ndarray:
    """
    Ölçülen fiili rüzgar ile tahmin edilen rüzgar arasındaki orana göre
    ilgili hücreyi Üstel Hareketli Ortalama (EMA) ile günceller:
    Matrix_new = (1 - alpha) * Matrix_old + alpha * (Actual / Forecast)
    """
    if forecast_speed <= 0.1:
        return mos_matrix

    s_idx = get_sector_index_16(direction)
    v_idx = get_speed_bin_index_25(forecast_speed)

    current_ratio = float(actual_speed / forecast_speed)
    current_ratio = float(np.clip(current_ratio, 0.5, 2.0))

    updated_matrix = mos_matrix.copy()
    old_val = updated_matrix[s_idx, v_idx]
    updated_matrix[s_idx, v_idx] = float((1.0 - alpha) * old_val + alpha * current_ratio)
    return updated_matrix


def calculate_air_density(pressure_hpa: float, temp_c: float) -> float:
    """
    İdeal gaz denklemine göre yerel hava yoğunluğunu (kg/m³) hesaplar:
    rho = (P * 100) / (287.058 * (T + 273.15))
    """
    t_kelvin = temp_c + 273.15
    if t_kelvin <= 0:
        return 1.225
    return float((pressure_hpa * 100.0) / (287.058 * t_kelvin))


def calculate_normalized_speed(wind_speed: float, air_density: float, rho_ref: float = 1.225) -> float:
    """
    IEC 61400-12-1 10m/hub standardına göre normalize edilmiş rüzgar hızı:
    v_norm = v * (rho / rho_ref)^(1/3)

    rho_ref varsayılanı 1.225 kg/m³ (deniz seviyesi standardı, geriye uyumlu).
    V112 gibi düşük referans yoğunluklu sahalar için metadata'dan gelen
    gerçek değer geçirilir (örn. Bandırma V112 -> 1.150; bkz. domain.operational_limits.resolve_reference_density).
    """
    if air_density <= 0 or rho_ref <= 0:
        return float(wind_speed)
    return float(wind_speed * ((air_density / rho_ref) ** (1.0 / 3.0)))


def calculate_icing_risk(temp_c: float, rh_pct: float, dew_point_c: float) -> Tuple[float, bool]:
    """
    Buzlanma riskini ve uyarı durumunu hesaplar:
    T_risk = clip((2.0 - T_2m) / 5.0, 0, 1)
    RH_risk = clip((RH_2m - 75.0) / 25.0, 0, 1)
    Dew_spread = max(0, T_2m - Dew_2m)
    Dew_risk = clip((2.5 - Dew_spread) / 2.5, 0, 1)
    Icing_Risk_Pct = (T_risk * 0.4 + RH_risk * 0.4 + Dew_risk * 0.2) * 100
    Returns: (icing_risk_pct, is_warning_active)
    """
    t_risk = float(np.clip((2.0 - temp_c) / 5.0, 0.0, 1.0))
    rh_risk = float(np.clip((rh_pct - 75.0) / 25.0, 0.0, 1.0))
    dew_spread = max(0.0, float(temp_c - dew_point_c))
    dew_risk = float(np.clip((2.5 - dew_spread) / 2.5, 0.0, 1.0))

    risk_pct = float((t_risk * 0.4 + rh_risk * 0.4 + dew_risk * 0.2) * 100.0)
    is_warning = risk_pct >= 60.0
    return round(risk_pct, 1), is_warning


def check_crane_operation_limits(
    v_100m: float,
    gust_10m: float,
    precipitation_mm: float = 0.0
) -> Dict[str, Any]:
    """
    Saha vinç çalışma emniyet limitlerini kontrol eder:
    Koşul: v_100m <= 9.0 m/s AND gust_10m <= 13.0 m/s AND precipitation <= 0.1 mm
    """
    wind_ok = v_100m <= 9.0
    gust_ok = gust_10m <= 13.0
    precip_ok = precipitation_mm <= 0.1

    can_operate = wind_ok and gust_ok and precip_ok
    reasons = []
    if not wind_ok:
        reasons.append(f"100m rüzgar hızı ({v_100m:.1f} m/s) emniyet limiti olan 9.0 m/s üzerinde.")
    if not gust_ok:
        reasons.append(f"10m hamle rüzgarı ({gust_10m:.1f} m/s) emniyet limiti olan 13.0 m/s üzerinde.")
    if not precip_ok:
        reasons.append(f"Yağış miktarı ({precipitation_mm:.1f} mm) vinç çalışmasına uygun değil.")

    return {
        "can_operate": can_operate,
        "wind_ok": wind_ok,
        "gust_ok": gust_ok,
        "precip_ok": precip_ok,
        "reasons": reasons
    }
