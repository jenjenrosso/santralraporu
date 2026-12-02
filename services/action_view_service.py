"""
Aksiyon ve Bildirim Takip Servisi (Action View Service)
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Aksiyon KPI hesaplama, SLA ve gecikme analizi, anomali dağılımı
ve e-posta şablon formatlama işlemlerini yönetir.
"""

import logging
from datetime import datetime
import pandas as pd

logger = logging.getLogger(__name__)


def compute_action_summary(actions):
    """Aksiyonların durum, gecikme ve toplam risk özetlerini hesaplar."""
    open_actions = [a for a in actions if "Çözüldü" not in a.get("status", "") and "Kapatıldı" not in a.get("status", "")]
    closed_actions = [a for a in actions if "Çözüldü" in a.get("status", "") or "Kapatıldı" in a.get("status", "")]

    today_date = datetime.now().date()
    due_reminders = []
    for a in open_actions:
        r_str = a.get("next_reminder_date")
        if r_str:
            try:
                r_d = datetime.strptime(r_str, "%d.%m.%Y").date()
                if r_d <= today_date:
                    due_reminders.append(a)
            except Exception as ex_date:
                logger.debug(f"Hatırlatma tarihi parse: {ex_date}")

    total_risk_mwh = sum(float(a.get("impact_mwh", 0)) for a in open_actions)

    anom_type_counts = {
        "Power Curve": 0,
        "Yaw Misalignment": 0,
        "Blade Pitch": 0,
        "Utility Availability": 0,
        "Diğer": 0
    }
    anom_loss_by_type = {
        "Power Curve": 0.0,
        "Yaw Misalignment": 0.0,
        "Blade Pitch": 0.0,
        "Utility Availability": 0.0,
        "Diğer": 0.0
    }

    for a in actions:
        at = a.get("anomaly_type", "").lower()
        loss = float(a.get("impact_mwh", 0.0))
        if "power curve" in at or "üretim" in at:
            anom_type_counts["Power Curve"] += 1
            anom_loss_by_type["Power Curve"] += loss
        elif "yaw" in at or "rüzgar takip" in at:
            anom_type_counts["Yaw Misalignment"] += 1
            anom_loss_by_type["Yaw Misalignment"] += loss
        elif "pitch" in at or "kanat" in at:
            anom_type_counts["Blade Pitch"] += 1
            anom_loss_by_type["Blade Pitch"] += loss
        elif "availability" in at or "duruş" in at or "emre amadelik" in at:
            anom_type_counts["Utility Availability"] += 1
            anom_loss_by_type["Utility Availability"] += loss
        else:
            anom_type_counts["Diğer"] += 1
            anom_loss_by_type["Diğer"] += loss

    oem_counts = {}
    for a in open_actions:
        comp = a.get("target_company", "Diğer")
        oem_counts[comp] = oem_counts.get(comp, 0) + 1
    top_target = max(oem_counts, key=oem_counts.get) if oem_counts else "—"

    return {
        "total_count": len(actions),
        "open_count": len(open_actions),
        "closed_count": len(closed_actions),
        "overdue_count": len(due_reminders),
        "total_risk_mwh": total_risk_mwh,
        "open_actions": open_actions,
        "closed_actions": closed_actions,
        "due_reminders": due_reminders,
        "anom_type_counts": anom_type_counts,
        "anom_loss_by_type": anom_loss_by_type,
        "top_target": top_target
    }
