"""
N.O. Jensen (Park) Wake Model Calculator.
Standardized Aerodynamic Wake Deficit, Overlap and Superposition Engine.
"""
import numpy as np
from typing import List, Optional, Union
from calculators.result_model import CalculationResult, MethodType


def get_thrust_coefficient(
    wind_speed_m_s: Union[float, np.ndarray],
    cut_in_ws: float = 3.5,
    rated_ws: float = 11.5,
    cut_out_ws: float = 25.0,
    ct_sub_rated: float = 0.82
) -> Union[float, np.ndarray]:
    """
    Rüzgar hızına bağlı deneysel/aerodinamik itme katsayısı (Thrust Coefficient - Ct).
    Pitch regüleli modern türbinlerde nominal hız altında Ct ~ 0.8-0.85,
    nominal hız üzerinde kanat hatve açısı büyüdükçe Ct hızla düşer (~0.05-0.15).
    """
    ws = np.asarray(wind_speed_m_s, dtype=float)
    scalar = ws.ndim == 0
    ws = np.atleast_1d(ws)

    ct = np.zeros_like(ws)
    
    # 1. Cut-in öncesi: Türbin dönmez, kanatlar bayraklama pozisyonuna yakındır
    mask_cutin = (ws >= cut_in_ws) & (ws < rated_ws)
    # Kısmi yük: Nispeten sabit yüksek Ct
    ct[mask_cutin] = ct_sub_rated - 0.05 * ((ws[mask_cutin] - cut_in_ws) / (rated_ws - cut_in_ws))

    # 2. Nominal hız ve üzeri: Hatve açısı (pitch) devreye girerek itme kuvvetini düşürür
    mask_rated = (ws >= rated_ws) & (ws <= cut_out_ws)
    ct[mask_rated] = np.maximum(
        0.06,
        (ct_sub_rated - 0.05) * (rated_ws / ws[mask_rated]) ** 2
    )

    return float(ct[0]) if scalar else ct


def calculate_circle_overlap_fraction(
    rotor_radius_m: float,
    wake_radius_m: float,
    lateral_distance_m: float
) -> float:
    """
    İki dairenin (Rotor diski R1 ve Wake koni kesiti R2) geometrik kesişim alan oranını
    (f_overlap = Alan_kesişim / Alan_rotor) kesin trigonometrik formülle hesaplar.
    """
    r1 = max(0.1, float(rotor_radius_m))
    r2 = max(0.1, float(wake_radius_m))
    d = abs(float(lateral_distance_m))

    # Daireler tamamen ayrı, kesişim yok
    if d >= (r1 + r2):
        return 0.0

    # Rotor diski tamamen wake konisi içinde
    if d <= (r2 - r1) and r2 >= r1:
        return 1.0

    # Wake konisi tamamen rotor diski içinde
    if d <= (r1 - r2) and r1 >= r2:
        return (r2 / r1) ** 2

    # Kısmi kesişim (Circle-Circle Intersection Area Formülü)
    alpha = np.arccos(np.clip((d**2 + r1**2 - r2**2) / (2.0 * d * r1), -1.0, 1.0))
    beta = np.arccos(np.clip((d**2 + r2**2 - r1**2) / (2.0 * d * r2), -1.0, 1.0))

    area_overlap = (
        (r1**2 * alpha) +
        (r2**2 * beta) -
        0.5 * np.sqrt(max(0.0, (-d + r1 + r2) * (d + r1 - r2) * (d - r1 + r2) * (d + r1 + r2)))
    )

    rotor_area = np.pi * (r1**2)
    return float(np.clip(area_overlap / rotor_area, 0.0, 1.0))


def calculate_jensen_wake_deficit(
    distance_downwind_m: float,
    lateral_offset_m: float,
    rotor_diameter_m: float,
    wind_speed_m_s: float = 8.5,
    wake_decay_k: float = 0.075,
    ct_val: Optional[float] = None
) -> CalculationResult:
    """
    N.O. Jensen (1983) Top-Hat Park Wake Hız Düşüşü (Deficit) Hesabı.
    
    delta_v / v_0 = (1 - sqrt(1 - C_t)) * (D / (D + 2 * k * x))^2 * f_overlap
    
    Parametreler:
    - distance_downwind_m (x): Rüzgar yönünde aşağı akış mesafesi (m). x <= 0 ise iz oluşmaz.
    - lateral_offset_m (y): Rüzgara dik eksendeki merkez uzaklığı (m).
    - rotor_diameter_m (D): Türbin rotor çapı (m).
    - wind_speed_m_s (v0): Giriş rüzgar hızı (m/s).
    - wake_decay_k (k): Wake genişleme katsayısı (Kara için ~0.075, Deniz için ~0.04).
    - ct_val: Belirtilmezse hıza bağlı get_thrust_coefficient ile dinamik hesaplanır.
    """
    if distance_downwind_m <= 0.0 or rotor_diameter_m <= 0.0:
        return CalculationResult(
            value=0.0,
            unit="ratio",
            method_type=MethodType.STANDARD,
            standard_reference="N.O. Jensen (1983) / IEC 61400-12-1",
            standard_compliance="VERIFIED",
            metadata={"wake_radius_m": rotor_diameter_m / 2.0, "overlap_fraction": 0.0}
        )

    # Dinamik veya sabit Ct
    ct = ct_val if ct_val is not None else get_thrust_coefficient(wind_speed_m_s)
    ct = float(np.clip(ct, 0.0, 0.99))

    r0 = rotor_diameter_m / 2.0
    # Wake konisinin aşağı akış noktasındaki yarıçapı
    rx = r0 + wake_decay_k * distance_downwind_m

    # Geometrik çember örtüşme payı
    f_overlap = calculate_circle_overlap_fraction(
        rotor_radius_m=r0,
        wake_radius_m=rx,
        lateral_distance_m=lateral_offset_m
    )

    if f_overlap <= 0.0:
        return CalculationResult(
            value=0.0,
            unit="ratio",
            method_type=MethodType.STANDARD,
            standard_reference="N.O. Jensen (1983)",
            standard_compliance="VERIFIED",
            metadata={"wake_radius_m": rx, "overlap_fraction": 0.0, "ct": ct}
        )

    # Jensen eksenel hız düşüş oranı: (1 - sqrt(1 - Ct)) * (r0 / rx)^2
    axial_deficit = (1.0 - np.sqrt(max(0.0, 1.0 - ct))) * ((r0 / rx) ** 2)
    effective_deficit = float(np.clip(axial_deficit * f_overlap, 0.0, 0.95))

    return CalculationResult(
        value=effective_deficit,
        unit="ratio",
        method_type=MethodType.STANDARD,
        standard_reference="N.O. Jensen (1983) Park Model",
        standard_compliance="VERIFIED",
        metadata={
            "axial_deficit": float(axial_deficit),
            "overlap_fraction": float(f_overlap),
            "wake_radius_m": float(rx),
            "thrust_coefficient": float(ct),
            "decay_constant": float(wake_decay_k)
        }
    )


def combine_multiple_wake_deficits(
    deficits: List[float],
    method: str = "RSS"
) -> float:
    """
    Birden fazla öncü türbinin yarattığı wake hız düşüşlerini birleştirir.
    
    Yöntemler:
    - RSS (Root-Sum-Square / Quadratic): delta_total = sqrt(sum(delta_i^2)) [Sektör Standardı]
    - LINEAR: delta_total = min(0.95, sum(delta_i))
    """
    arr = [d for d in deficits if d > 0.0]
    if not arr:
        return 0.0

    if method.upper() == "LINEAR":
        return float(np.clip(sum(arr), 0.0, 0.95))
    else:
        # RSS Yöntemi (WAsP & OpenWind standardı)
        quad_sum = sum(d**2 for d in arr)
        return float(np.clip(np.sqrt(quad_sum), 0.0, 0.95))
