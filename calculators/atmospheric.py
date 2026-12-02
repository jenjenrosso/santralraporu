import numpy as np
import pandas as pd

AMBIENT_TEMP_MIN_C = -35.0
AMBIENT_TEMP_MAX_C = 55.0
AMBIENT_TEMP_ISO_FALLBACK_C = 15.0


def sanitize_ambient_temp_c(ambient_temp_c, fallback_c: float = AMBIENT_TEMP_ISO_FALLBACK_C):
    """
    Yalnızca çevre sıcaklığı (ambient temperature) için fiziksel sensör koruma bandı (-35 °C .. +55 °C).
    Aralık dışı (-3264 °C, +205 °C vb.) veya NaN değerleri yapay uçlara kırpmak yerine
    serinin geçerli medyanıyla (geçerli nokta yoksa ISO 15 °C ile) değiştirir.
    """
    if isinstance(ambient_temp_c, (pd.Series, np.ndarray, list)):
        t_arr = np.asarray(ambient_temp_c, dtype=float)
        valid = np.isfinite(t_arr) & (t_arr >= AMBIENT_TEMP_MIN_C) & (t_arr <= AMBIENT_TEMP_MAX_C)
        if valid.all():
            return t_arr
        fill_val = float(np.median(t_arr[valid])) if valid.any() else float(fallback_c)
        return np.where(valid, t_arr, fill_val)
    try:
        v = float(ambient_temp_c)
    except (TypeError, ValueError):
        return float(fallback_c)
    if (not np.isfinite(v)) or v < AMBIENT_TEMP_MIN_C or v > AMBIENT_TEMP_MAX_C:
        return float(fallback_c)
    return v


def calculate_air_density(ambient_temp_c, hub_altitude_m=500.0):
    """
    IEC 61400-12-1 standardına göre ISA atmosferik basınç ve ortam sıcaklığı kullanarak
    anlık hava yoğunluğunu (kg/m^3) hesaplar.
    
    P(H) = 101325 * (1 - 0.0065 * H / 288.15) ** 5.25588
    rho = P / (287.058 * (T_c + 273.15))
    """
    h = np.clip(float(hub_altitude_m), 0.0, 3500.0)
    p_pa = 101325.0 * ((1.0 - (0.0065 * h / 288.15)) ** 5.25588)
    
    clean_t = sanitize_ambient_temp_c(ambient_temp_c)
    if isinstance(clean_t, np.ndarray):
        t_k = clean_t + 273.15
        return p_pa / (287.058 * t_k)
    else:
        t_k = float(clean_t) + 273.15
        return float(p_pa / (287.058 * t_k))


def normalize_wind_speed_iec(v_measured, ambient_temp_c, hub_altitude_m=500.0, rho_ref=1.225, rho_0=None):
    """
    IEC 61400-12-1 standardına göre ölçülen rüzgar hızını hedef güç eğrisi referans hava yoğunluğuna göre normalize eder:
    v_norm = v_measured * (rho_act / rho_ref) ** (1/3)
    
    Önemli Not (IEC 61400-12-1):
    rho_ref standartta varsayılan olarak 1.225 kg/m^3 kabul edilir. Ancak sahada kullanılan spesifik
    güç eğrisi farklı bir referans yoğunlukta türetilmişse (örn. Bandırma V112 PC1 için 1.15 kg/m^3),
    rho_ref değeri eğrinin kendi referans yoğunluğu olarak verilmelidir.
    """
    effective_rho_ref = float(rho_0) if rho_0 is not None else float(rho_ref)
    effective_rho_ref = max(0.5, effective_rho_ref)
    
    rho_act = calculate_air_density(ambient_temp_c, hub_altitude_m)
    ratio = np.maximum(0.1, rho_act / effective_rho_ref)
    return v_measured * (ratio ** (1.0 / 3.0))


def normalize_wind_speed_to_density(v_measured, rho_actual, rho_ref=1.225):
    """
    Önceden hesaplanmış gerçek yoğunluk ile güç eğrisi referans yoğunluğu arasındaki normalizasyon.
    """
    ref = max(0.5, float(rho_ref))
    ratio = np.maximum(0.1, np.asarray(rho_actual, dtype=float) / ref)
    return np.asarray(v_measured, dtype=float) * (ratio ** (1.0 / 3.0))




