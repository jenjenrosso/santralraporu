"""
Training & Certification Management Service
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu
"""

import os
import json
import datetime
from typing import List, Dict, Tuple, Any
import logging
logger = logging.getLogger(__name__)

try:
    from config.data_paths import oku_ortak as _dp_ortak
    CERT_FILE = str(_dp_ortak("personel_egitimler.json"))
    PLAN_FILE = str(_dp_ortak("egitim_planlari.json"))
    SCHEDULE_FILE = str(_dp_ortak("cert_mail_schedule.json"))
except Exception:
    CERT_FILE = "data/personel_egitimler.json"
    PLAN_FILE = "data/egitim_planlari.json"
    SCHEDULE_FILE = "data/cert_mail_schedule.json"

DEFAULT_SCHEDULE_CONFIG = {
    "enabled": True,
    "frequency": "Haftalık (Her Pazartesi 09:00)",
    "hour": 9,
    "minute": 0,
    "threshold_days": 90,
    "reminder_days_before": 7,
    "last_sent": "2026-08-25 09:00:00"
}


def load_certificates(cert_file: str = CERT_FILE) -> List[Dict[str, Any]]:
    """Saha personeli sertifika ve yetkinlik kayıtlarını JSON dosyasından yükler."""
    if not os.path.exists(cert_file):
        return []
    try:
        with open(cert_file, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def save_certificates(data: List[Dict[str, Any]], cert_file: str = CERT_FILE) -> bool:
    """Sertifika kayıtlarını JSON dosyasına atomik/güvenli olarak kaydeder."""
    try:
        os.makedirs(os.path.dirname(cert_file) or ".", exist_ok=True)
        tmp_file = f"{cert_file}.tmp"
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
        os.replace(tmp_file, cert_file)
        return True
    except Exception:
        return False


def load_training_plans(plan_file: str = PLAN_FILE) -> List[Dict[str, Any]]:
    """Eğitim ve yenileme planlarını JSON dosyasından yükler."""
    if not os.path.exists(plan_file):
        return []
    try:
        with open(plan_file, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def save_training_plans(data: List[Dict[str, Any]], plan_file: str = PLAN_FILE) -> bool:
    """Eğitim ve yenileme planlarını JSON dosyasına atomik olarak kaydeder."""
    try:
        os.makedirs(os.path.dirname(plan_file) or ".", exist_ok=True)
        tmp_file = f"{plan_file}.tmp"
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
        os.replace(tmp_file, plan_file)
        return True
    except Exception:
        return False


def get_schedule_config(schedule_file: str = SCHEDULE_FILE) -> Dict[str, Any]:
    """E-posta zamanlama ve bildirim konfigürasyonunu yükler."""
    if not os.path.exists(schedule_file):
        try:
            os.makedirs(os.path.dirname(schedule_file) or ".", exist_ok=True)
            with open(schedule_file, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_SCHEDULE_CONFIG, f, ensure_ascii=False, indent=4)
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] get_schedule_config: %s", e)
        return DEFAULT_SCHEDULE_CONFIG.copy()

    try:
        with open(schedule_file, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return DEFAULT_SCHEDULE_CONFIG.copy()


def save_schedule_config(cfg: Dict[str, Any], schedule_file: str = SCHEDULE_FILE) -> bool:
    """E-posta zamanlama ayarlarını JSON dosyasına kaydeder."""
    try:
        os.makedirs(os.path.dirname(schedule_file) or ".", exist_ok=True)
        tmp_file = f"{schedule_file}.tmp"
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=4)
        os.replace(tmp_file, schedule_file)
        return True
    except Exception:
        return False


def calculate_next_run(cfg: Dict[str, Any]) -> Tuple[datetime.datetime, str, int, int, int, int]:
    """Bir sonraki e-posta gönderim zamanını hesaplar."""
    now = datetime.datetime.now()
    freq = cfg.get("frequency", "Haftalık (Her Pazartesi 09:00)")
    hour = int(cfg.get("hour", 9))
    minute = int(cfg.get("minute", 0))

    if "Günlük" in freq:
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target <= now:
            target += datetime.timedelta(days=1)
    elif "15 Günlük" in freq:
        target1 = now.replace(day=1, hour=hour, minute=minute, second=0, microsecond=0)
        target15 = now.replace(day=15, hour=hour, minute=minute, second=0, microsecond=0)
        if target1 > now:
            target = target1
        elif target15 > now:
            target = target15
        else:
            if now.month == 12:
                target = datetime.datetime(now.year + 1, 1, 1, hour, minute, 0)
            else:
                target = datetime.datetime(now.year, now.month + 1, 1, hour, minute, 0)
    elif "Aylık" in freq:
        target = now.replace(day=1, hour=hour, minute=minute, second=0, microsecond=0)
        if target <= now:
            if now.month == 12:
                target = datetime.datetime(now.year + 1, 1, 1, hour, minute, 0)
            else:
                target = datetime.datetime(now.year, now.month + 1, 1, hour, minute, 0)
    else:
        # Haftalık (Pazartesi)
        days_ahead = 0 - now.weekday()
        if days_ahead <= 0:
            days_ahead += 7
        target = (now + datetime.timedelta(days=days_ahead)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if now.weekday() == 0:
            today_target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if today_target > now:
                target = today_target

    diff = target - now
    days = diff.days
    hours = diff.seconds // 3600
    minutes = (diff.seconds % 3600) // 60
    seconds = diff.seconds % 60
    day_names = {0: "Pazartesi", 1: "Salı", 2: "Çarşamba", 3: "Perşembe", 4: "Cuma", 5: "Cumartesi", 6: "Pazar"}
    target_str = f"{target.strftime('%d.%m.%Y')} {day_names.get(target.weekday(), '')} — Saat {target.strftime('%H:%M:%S')}"

    return target, target_str, days, hours, minutes, seconds


def determine_cert_status(kalan: float) -> str:
    """Kalan gün sayısına göre sertifikanın geçerlilik durum rozetini belirler."""
    if kalan < 0:
        return "🔴 Süresi Doldu"
    elif kalan <= 30:
        return "🟠 Kritik (<30 Gün)"
    elif kalan <= 90:
        return "🟡 Yaklaşıyor (<90 Gün)"
    else:
        return "🟢 Geçerli"
