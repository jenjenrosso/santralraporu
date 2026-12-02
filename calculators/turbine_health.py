"""
Turbine 360° Health Check & Scoring Calculator
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu

6 Eksenli Türbin Kontrolü ve Kurumsal Sağlık Skoru Formülü:
Health_Score = 100 - (Red_Count * 10 + Orange_Count * 5)
Saf Matematik ve Fizik Algoritması — Sıfır UI Bağımlılığı.
"""

from typing import Dict, List
from domain.models import TurbineHealthScore


def evaluate_360_axis(
    value: float,
    red_threshold: float,
    orange_threshold: float,
    higher_is_worse: bool = True
) -> str:
    """Belirli bir eksenin değerini eşiklere göre renk kategorisine ayırır (Kırmızı/Turuncu/Yeşil)."""
    if higher_is_worse:
        if value >= red_threshold:
            return "🔴 Kırmızı"
        elif value >= orange_threshold:
            return "🟡 Turuncu"
        else:
            return "🟢 Yeşil"
    else:
        if value <= red_threshold:
            return "🔴 Kırmızı"
        elif value <= orange_threshold:
            return "🟡 Turuncu"
        else:
            return "🟢 Yeşil"


def calculate_turbine_360_health(
    turbine_id: str,
    power_curve_dev_pct: float = 0.0,
    yaw_bias_deg: float = 0.0,
    pitch_dev_deg: float = 0.0,
    wake_deficit_pct: float = 0.0,
    rpm_dev_pct: float = 0.0,
    thermal_phase_delta_c: float = 0.0
) -> TurbineHealthScore:
    """
    Tek bir türbin için 6 eksenli sağlık durumunu ve skorunu hesaplar:
    1. Power Curve sapması (Eşik: >10% Kırmızı, >5% Turuncu)
    2. Yaw bias (Eşik: >7° Kırmızı, >4° Turuncu)
    3. Pitch dinamikleri / erken feathering (Eşik: >3° Kırmızı, >1.5° Turuncu)
    4. Wake etkisi kaybı (Eşik: >20% Kırmızı, >10% Turuncu)
    5. RPM stabilite sapması (Eşik: >15% Kırmızı, >7% Turuncu)
    6. Termal faz dengesizliği (Eşik: >15°C Kırmızı, >10°C Turuncu)
    """
    axis_status: Dict[str, str] = {}
    diagnostics: List[str] = []

    # 1. Power Curve
    pc_status = evaluate_360_axis(abs(power_curve_dev_pct), 10.0, 5.0)
    axis_status["Power Curve"] = pc_status
    if "Kırmızı" in pc_status:
        diagnostics.append(f"Güç eğrisinde %{power_curve_dev_pct:.1f} kritik sapma tespit edildi.")
    elif "Turuncu" in pc_status:
        diagnostics.append(f"Güç eğrisinde %{power_curve_dev_pct:.1f} orta düzey sapma.")

    # 2. Yaw Misalignment
    yaw_status = evaluate_360_axis(abs(yaw_bias_deg), 7.0, 4.0)
    axis_status["Yaw Misalignment"] = yaw_status
    if "Kırmızı" in yaw_status:
        diagnostics.append(f"Yaw açısında {yaw_bias_deg:.1f}° kritik statik kayıklık.")
    elif "Turuncu" in yaw_status:
        diagnostics.append(f"Yaw açısında {yaw_bias_deg:.1f}° orta düzey kayıklık.")

    # 3. Pitch Dynamics
    pitch_status = evaluate_360_axis(abs(pitch_dev_deg), 3.0, 1.5)
    axis_status["Pitch Dinamikleri"] = pitch_status
    if "Kırmızı" in pitch_status:
        diagnostics.append(f"Kanat açısında {pitch_dev_deg:.1f}° erken feathering / sapma.")
    elif "Turuncu" in pitch_status:
        diagnostics.append(f"Kanat açısında {pitch_dev_deg:.1f}° hafif sapma.")

    # 4. Wake Deficit
    wake_status = evaluate_360_axis(wake_deficit_pct, 20.0, 10.0)
    axis_status["Wake Etkisi"] = wake_status
    if "Kırmızı" in wake_status:
        diagnostics.append(f"Komşu türbin wake kaynaklı hız kaybı %{wake_deficit_pct:.1f}.")

    # 5. RPM Stability
    rpm_status = evaluate_360_axis(abs(rpm_dev_pct), 15.0, 7.0)
    axis_status["RPM Stabilitesi"] = rpm_status
    if "Kırmızı" in rpm_status:
        diagnostics.append(f"Jeneratör RPM değerinde %{rpm_dev_pct:.1f} dengesizlik.")

    # 6. Thermal Imbalance
    thermal_status = evaluate_360_axis(thermal_phase_delta_c, 15.0, 10.0)
    axis_status["Termal Denge"] = thermal_status
    if "Kırmızı" in thermal_status:
        diagnostics.append(f"Jeneratör fazları arasında {thermal_phase_delta_c:.1f}°C aşırı sıcaklık farkı.")
    elif "Turuncu" in thermal_status:
        diagnostics.append(f"Jeneratör fazları arasında {thermal_phase_delta_c:.1f}°C sıcaklık farkı.")

    # Sayımları yap
    red_count = sum(1 for s in axis_status.values() if "Kırmızı" in s)
    orange_count = sum(1 for s in axis_status.values() if "Turuncu" in s)
    green_count = 6 - (red_count + orange_count)

    # Sağlık Skoru Formülü: 100 - (Red * 10 + Orange * 5)
    score = max(0.0, float(100 - (red_count * 10 + orange_count * 5)))

    # Rozet Belirleme
    if score >= 90.0:
        badge = "🟢"
    elif score >= 70.0:
        badge = "🟡"
    else:
        badge = "🔴"

    if not diagnostics:
        diagnostics.append("Tüm 6 eksen normal çalışma limitleri dahilindedir.")

    return TurbineHealthScore(
        turbine_id=turbine_id,
        score=score,
        status_badge=badge,
        red_count=red_count,
        orange_count=orange_count,
        green_count=green_count,
        axis_status=axis_status,
        diagnostics=diagnostics
    )
