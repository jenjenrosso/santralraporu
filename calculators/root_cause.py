"""
Root Cause Physics Calculator (RCA Physics & Geometry)
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu

Bu modül, Deneysel Power Curve Analizi için saha koordinatlarını,
Jensen wake modelini, deneysel arazi taramasını (terrain screening) ve
türbülans düzeltme algoritmalarını saf Python ve NumPy fonksiyonları olarak sunar.
Clean Architecture: Calculators katmanı saf matematiktir, üst katmanlara (services/views) bağımlı değildir.
"""

import numpy as np
import warnings
from typing import Dict, Tuple, List, Optional, Any

# Topoğrafya ve türbin koordinatları (Saha sabitleri)
COORDS: Dict[str, Tuple[float, float, float]] = {
    'WTG 01': (450700, 4296500, 1150), 'WTG 02': (451100, 4296600, 1160),
    'WTG 03': (451500, 4296700, 1155), 'WTG 04': (451900, 4296800, 1140),
    'WTG 05': (452300, 4296900, 1130), 'WTG 06': (452700, 4297000, 1125),
    'WTG 07': (453100, 4297100, 1135), 'WTG 08': (453500, 4297200, 1150),
    'WTG 09': (453900, 4297300, 1170), 'WTG 10': (454300, 4297400, 1185),
    'WTG 11': (450900, 4295800, 1120), 'WTG 12': (451300, 4295900, 1135),
    'WTG 13': (451700, 4296000, 1140), 'WTG 14': (452100, 4296100, 1130),
    'WTG 15': (452500, 4296200, 1115), 'WTG 16': (452900, 4296300, 1110),
    'WTG 17': (453300, 4296400, 1120), 'WTG 18': (453700, 4296500, 1135),
    'WTG 19': (454100, 4296600, 1155), 'WTG 20': (454500, 4296700, 1170),
    'WTG 21': (451100, 4295100, 1090), 'WTG 22': (451500, 4295200, 1105),
    'WTG 23': (451900, 4295300, 1110), 'WTG 24': (452300, 4295400, 1100),
    'WTG 25': (452700, 4295500, 1085), 'WTG 26': (453100, 4295600, 1080),
    'WTG 27': (453500, 4295700, 1095), 'WTG 28': (453900, 4295800, 1110),
    'WTG 29': (454300, 4295900, 1130), 'WTG 30': (454700, 4296000, 1145)
}

# Jensen Wake parametreleri
ROTOR_DIAMETER = 117.0
HUB_HEIGHT = 90.0
ALPHA_WAKE = 0.05


def normalize_tname(name: Any) -> str:
    """Türbin adını karşılaştırma için standartlaştırır (örn. 'WTG 09' -> 'wtg9')"""
    s = str(name).strip().lower().replace(" ", "").replace("_", "").replace("-", "")
    if s.startswith("wtg0"):
        s = "wtg" + s[4:]
    elif s.startswith("t0"):
        s = "t" + s[2:]
    return s


def get_turbine_coords(t_name: Any) -> Tuple[float, float, float]:
    """
    Türbin adına göre (WTG09, WTG 09, T09, 9 vb.) koordinat ve rakım döndürür.
    Bulamazsa grid konumu tahmin eder.
    """
    t_norm = normalize_tname(t_name)
    for k, v in COORDS.items():
        if normalize_tname(k) == t_norm:
            return v
    digits = "".join([c for c in str(t_name) if c.isdigit()])
    idx = int(digits) if digits else 1
    col = (idx - 1) % 10
    row = (idx - 1) // 10
    synth_x = 450700 + col * 400
    synth_y = 4296500 - row * 700
    synth_z = 1140 - row * 20 + col * 5
    return (synth_x, synth_y, synth_z)


def get_elevation(x: float, y: float) -> float:
    """Sentetik topoğrafya yükselti fonksiyonu."""
    val = 1100.0 + 40.0 * np.sin(x / 1500.0) * np.cos(y / 1200.0) + 20.0 * np.cos(x / 800.0)
    return float(val)


def calculate_synthetic_terrain_profile(
    p_target: Tuple[float, float],
    wind_dir: float,
    dist_km: float = 2.0,
    num_points: int = 100
) -> Tuple[np.ndarray, np.ndarray]:
    theta_rad = np.radians(wind_dir)
    distances = np.linspace(-dist_km * 1000, dist_km * 1000, num_points)
    coords_x = p_target[0] - distances * np.sin(theta_rad)
    coords_y = p_target[1] - distances * np.cos(theta_rad)
    elevations = [get_elevation(x, y) for x, y in zip(coords_x, coords_y)]
    return distances, np.array(elevations)


def calculate_blockers(target_t: str, wind_dir: float, max_dist: float = 2000.0) -> List[Dict[str, Any]]:
    """Hedef türbini wake gölgesine düşüren rüzgar önü (upwind) türbinleri ve kayıp yüzdelerini hesaplar."""
    t_coord = np.array(get_turbine_coords(target_t)[:2])
    target_norm = normalize_tname(target_t)
    upwind_angle = wind_dir
    blockers = []

    for name, coord in COORDS.items():
        if normalize_tname(name) == target_norm:
            continue
        c = np.array(coord[:2])
        vec = c - t_coord
        dist = np.linalg.norm(vec)
        if dist > max_dist or dist < 10:
            continue
        angle_to_blocker = (np.degrees(np.arctan2(vec[0], vec[1]))) % 360
        angle_diff = (angle_to_blocker - upwind_angle + 180) % 360 - 180

        rad_wake = (ROTOR_DIAMETER / 2.0) + ALPHA_WAKE * dist
        spread_deg = np.degrees(np.arctan2(rad_wake, dist))

        if abs(angle_diff) <= spread_deg:
            d_axial = dist * np.cos(np.radians(angle_diff))
            d_radial = dist * np.sin(np.radians(angle_diff))
            r_wake = (ROTOR_DIAMETER / 2.0) + ALPHA_WAKE * d_axial
            deficit = 0.0
            if d_radial < r_wake:
                ct = 0.8
                deficit = (1 - np.sqrt(max(0, 1 - ct))) / ((1 + (2 * ALPHA_WAKE * d_axial / ROTOR_DIAMETER)) ** 2)

            if deficit > 0.01:
                blockers.append({
                    'name': name,
                    'dist': dist,
                    'angle_diff': angle_diff,
                    'deficit': deficit,
                    'coord': coord
                })
    blockers.sort(key=lambda x: x['dist'])
    return blockers


def get_reference_power(
    ws: Any,
    turbine_name: Optional[str] = None,
    pc_mapping: Optional[Dict[str, Any]] = None,
    pc_curves: Optional[Dict[str, Any]] = None
) -> Tuple[np.ndarray, Optional[str], float]:
    """
    Seçilen türbine atanmış Referans Güç Eğrisini (Power Curve) kullanarak
    rüzgar hızları için referans güç değerlerini enterpolasyonla üretir.
    Döndürür: (p_array, pc_id, rated_power)
    """
    ws = np.asarray(ws, dtype=float)
    if pc_mapping and pc_curves and turbine_name:
        pc_id = pc_mapping.get(turbine_name)
        if not pc_id:
            norm_t = normalize_tname(turbine_name)
            for k_m, v_m in pc_mapping.items():
                if normalize_tname(k_m) == norm_t:
                    pc_id = v_m
                    break
        if pc_id and pc_id in pc_curves:
            df_curve = pc_curves[pc_id]
            w_col = df_curve.columns[0]
            p_col = df_curve.columns[1]
            p_vals = df_curve[p_col].values
            rated_p = float(np.nanmax(p_vals))
            p_interp = np.interp(ws, df_curve[w_col].values, p_vals, left=0.0, right=rated_p)
            return p_interp, pc_id, rated_p

    return np.zeros_like(ws, dtype=float), None, 0.0


def calculate_empirical_terrain_screening(
    distances: np.ndarray,
    elevations: np.ndarray,
    demo_mode: bool = True
) -> Tuple[float, float, float]:
    """
    Deneysel Arazi Eğimi ve Akış Taraması (Terrain Screening - Heuristic).
    UYARI: CFD çözücüsü değildir; eğim ve upflow açısı tarar.
    """
    idx_0 = np.argmin(np.abs(distances))
    idx_upwind = max(0, idx_0 - int(300 / max(1.0, (distances[1] - distances[0]))))
    if idx_0 == idx_upwind:
        return 0.0, 1.0, 1.0

    dz = elevations[idx_0] - elevations[idx_upwind]
    dx = distances[idx_0] - distances[idx_upwind]
    slope = dz / dx if dx != 0 else 0

    phi_rad = np.arctan(slope)
    phi_deg = float(np.degrees(phi_rad))

    rotor_tilt = np.radians(5.0)
    effective_phi = phi_rad - rotor_tilt

    inflow_loss_factor = float(np.cos(effective_phi) ** 3)
    speed_up_factor = float(1.0 + 1.2 * max(0, slope))

    return phi_deg, speed_up_factor, inflow_loss_factor


# Geriye dönük uyumluluk alias'ı
calculate_3d_terrain_flow = calculate_empirical_terrain_screening


def empirical_turbulence_adjustment(
    ws_arr: Any,
    p_arr: Any,
    std_arr: Any,
    target_ti: float = 0.10
) -> Tuple[np.ndarray, float]:
    """
    Deneysel Türbülans Düzeltmesi (Gözlemsel Omuz Bölgesi Telafisi).
    Yöntem Tipi: EMPIRICAL (Gözlemsel Deneysel Model)
    """
    ws = np.asarray(ws_arr, dtype=float)
    p = np.asarray(p_arr, dtype=float)
    std = np.asarray(std_arr, dtype=float)

    valid = (ws >= 3.0) & (ws <= 25.0) & (p > 0.0) & (~np.isnan(std))
    if not np.any(valid):
        return p.copy(), 0.0

    p_comp = p.copy()
    site_ti = np.where(ws > 0.5, std / ws, 0.10)
    delta_ti = np.maximum(0.0, site_ti - target_ti)

    ti_shoulder_weight = np.exp(-0.5 * ((ws - 12.2) / 1.8) ** 2)
    recovery_ratio = 1.0 + (delta_ti * 0.45 * ti_shoulder_weight)

    p_comp[valid] = p[valid] * recovery_ratio[valid]
    mean_site_ti = float(np.nanmedian(site_ti[valid])) if np.any(valid) else 0.10
    return p_comp, mean_site_ti


def calculate_iec_annex_m_turbulence_compensation(*args, **kwargs) -> Tuple[np.ndarray, float]:
    """Deprecation shim: Kullanıcıları empirical_turbulence_adjustment fonksiyonuna yönlendirir."""
    warnings.warn(
        "calculate_iec_annex_m_turbulence_compensation fonksiyonu kaldırılmış olup yerine "
        "empirical_turbulence_adjustment kullanılmalıdır. (IEC 61400-12-1 Annex M sertifikasyonu taşımamaktadır)",
        DeprecationWarning,
        stacklevel=2
    )
    return empirical_turbulence_adjustment(*args, **kwargs)


__all__ = [
    "COORDS",
    "ROTOR_DIAMETER",
    "HUB_HEIGHT",
    "ALPHA_WAKE",
    "normalize_tname",
    "get_turbine_coords",
    "get_elevation",
    "calculate_synthetic_terrain_profile",
    "calculate_blockers",
    "get_reference_power",
    "calculate_empirical_terrain_screening",
    "calculate_3d_terrain_flow",
    "empirical_turbulence_adjustment",
    "calculate_iec_annex_m_turbulence_compensation"
]
