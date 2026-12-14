"""
Anomali ve Aksiyon Bildirim Modulu (Fault Notification)
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu

Sunucu modunda otomatik e-posta gonderimi devre disidir; yalnizca acik aksiyon karti olusturur.
"""

import logging
from typing import Dict, Any, Optional, Tuple

logger = logging.getLogger(__name__)


def is_action_closed(status: Any) -> bool:
    """Aksiyon durumu kapalı sayılır mı? ("Çözüldü" veya "Kapatıldı" içerir).

    Orijinal iki UI dosyasındaki birebir mantığın merkezi hâlidir (P0-7);
    davranış farkı yaratmamak için büyük/küçük harf duyarlıdır.
    """
    try:
        s = str(status or "")
    except Exception:
        return False
    return ("Çözüldü" in s) or ("Kapatıldı" in s)


def is_action_open(status: Any) -> bool:
    """Aksiyon durumu açık sayılır mı? (kapalı değilse açıktır)."""
    return not is_action_closed(status)


def dispatch_anomaly_notification(
    plant_name: str,
    turbine_id: str,
    subject: str,
    html_body: str,
    to_emails: list = None,
    cc_emails: list = None,
    action_metadata: Optional[Dict[str, Any]] = None
) -> Tuple[bool, str]:
    """
    Sunucu modunda otomatik e-posta gonderimi devre disidir; action_metadata verilmisse aksiyon kaydi acar.
    """
    if action_metadata:
        try:
            from utils.action_tracker import create_action
            create_action(
                plant=action_metadata.get('plant', plant_name),
                turbines=action_metadata.get('turbines', [turbine_id]),
                anomaly_type=action_metadata.get('anomaly_type', 'Genel Anomali'),
                subject=subject,
                recipients=to_emails or [],
                cc_list=cc_emails or [],
                created_by=action_metadata.get('created_by', 'Arıza Bildirimi'),
                impact_mwh=action_metadata.get('impact_mwh', 0.0),
                deviation_desc=action_metadata.get('deviation_desc', ''),
                notes=action_metadata.get('notes', ''),
                analysis_period=action_metadata.get('analysis_period', ''),
            )
            return True, "Açık Aksiyon Başlatıldı (Sunucu modunda otomatik e-posta devre dışı)."
        except Exception as e:
            logger.error("Aksiyon kaydı oluşturma hatası: %s", e)
            return False, f"Aksiyon kaydı oluşturulamadı: {e}"
    # P0-7: ne aksiyon açılıyor ne e-posta gidiyor → başarısız sayılır.
    return False, "Sunucu modunda otomatik e-posta devre dışı ve aksiyon bilgisi verilmedi."


send_fault_notification = dispatch_anomaly_notification

__all__ = [
    'dispatch_anomaly_notification',
    'send_fault_notification',
    'is_action_closed',
    'is_action_open',
]
