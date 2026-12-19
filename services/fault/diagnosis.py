"""
Anomali Teshis ve Siddet Derecelendirme Modulu (Fault Diagnosis)
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu

Bu modul; anomali turune gore sapma yuzdesi, uretim kaybi (MWh) ve
durus surelerini (saat) analiz ederek standart kurumsal siddet seviyesi
(Kritik, Yuksek, Orta, Dusuk) atamasini ve teshis ozetini uretir.
"""

import logging
import unicodedata
from typing import Dict, Any, Tuple

logger = logging.getLogger(__name__)

_TR_ASCII_MAP = str.maketrans({
    "ı": "i", "İ": "i", "I": "i", "ş": "s", "Ş": "s", "ğ": "g", "Ğ": "g",
    "ü": "u", "Ü": "u", "ö": "o", "Ö": "o", "ç": "c", "Ç": "c",
    "â": "a", "î": "i", "û": "u",
})


def _normalize_tr(text: Any) -> str:
    """Türkçe karakterleri ASCII'ye indirip küçük harfe çevirir."""
    s = str(text or "").translate(_TR_ASCII_MAP).lower()
    # Kalan aksanlı karakterleri (varsa) taban harfe indir
    s = "".join(
        ch for ch in unicodedata.normalize("NFKD", s)
        if not unicodedata.combining(ch)
    )
    return s


def classify_anomaly_severity(
    category: str,
    deviation_pct: float = 0.0,
    impact_mwh: float = 0.0,
    downtime_hours: float = 0.0
) -> Tuple[str, str]:
    """
    Anomali siddet seviyesini ve renk kodunu belirler.
    Dondurulen deger: (severity_label, color_code)
    """
    cat_lower = _normalize_tr(category)
    
    # 1. Power Curve Sapmasi
    if "power curve" in cat_lower or "guc" in cat_lower:
        if deviation_pct >= 20.0 or impact_mwh >= 50.0:
            return "Kritik", "#dc2626"
        elif deviation_pct >= 10.0 or impact_mwh >= 20.0:
            return "Yuksek", "#ea580c"
        elif deviation_pct >= 5.0 or impact_mwh >= 5.0:
            return "Orta", "#f59e0b"
        else:
            return "Dusuk", "#16a34a"

    # 2. Yaw Misalignment (Ruzgar Sapma)
    elif "yaw" in cat_lower or "sapma" in cat_lower:
        abs_dev = abs(deviation_pct)
        if abs_dev >= 10.0:
            return "Kritik", "#dc2626"
        elif abs_dev >= 7.0:
            return "Yuksek", "#ea580c"
        elif abs_dev >= 4.0:
            return "Orta", "#f59e0b"
        else:
            return "Dusuk", "#16a34a"

    # 3. Blade Pitch (Kanat Acisi)
    elif "pitch" in cat_lower or "kanat" in cat_lower:
        abs_pitch_dev = abs(deviation_pct)
        if abs_pitch_dev >= 4.0:
            return "Kritik", "#dc2626"
        elif abs_pitch_dev >= 2.5:
            return "Yuksek", "#ea580c"
        elif abs_pitch_dev >= 1.5:
            return "Orta", "#f59e0b"
        else:
            return "Dusuk", "#16a34a"

    # 4. Utility Availability (Emre Amadelik)
    elif "availability" in cat_lower or "durus" in cat_lower or "amadelik" in cat_lower:
        if deviation_pct < 85.0 or downtime_hours >= 72.0 or impact_mwh >= 100.0:
            return "Kritik", "#dc2626"
        elif deviation_pct < 92.0 or downtime_hours >= 24.0 or impact_mwh >= 40.0:
            return "Yuksek", "#ea580c"
        elif deviation_pct < 95.0 or downtime_hours >= 8.0:
            return "Orta", "#f59e0b"
        else:
            return "Dusuk", "#16a34a"

    # 5. Diger / Manuel Arıza
    else:
        if impact_mwh >= 50.0 or downtime_hours >= 48.0:
            return "Kritik", "#dc2626"
        elif impact_mwh >= 15.0 or downtime_hours >= 12.0:
            return "Yuksek", "#ea580c"
        else:
            return "Orta", "#f59e0b"


def compute_fault_diagnosis_summary(anomalies_list: list) -> Dict[str, Any]:
    """
    Anomali listesi icin toplu teshis ozeti uretir.
    """
    total_count = len(anomalies_list)
    total_loss_mwh = sum(float(a.get("impact_mwh", 0.0)) for a in anomalies_list)
    
    severity_counts = {"Kritik": 0, "Yuksek": 0, "Orta": 0, "Dusuk": 0}
    for a in anomalies_list:
        sev = a.get("severity", "Orta")
        if sev in severity_counts:
            severity_counts[sev] += 1
        else:
            severity_counts["Orta"] += 1
            
    return {
        "total_anomalies": total_count,
        "total_loss_mwh": round(total_loss_mwh, 2),
        "severity_counts": severity_counts,
        "critical_ratio_pct": round((severity_counts["Kritik"] / total_count * 100) if total_count > 0 else 0.0, 1)
    }
