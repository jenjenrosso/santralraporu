"""
Recipient Helper Module
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Centralized logic for parsing users, plant recipients (TO), and corporate CC lists.
Eliminates code duplication across views (e.g. 6_Ariza_Bildirimi and 7_Otomatik_Raporlama).
"""

import os
import json
from config.settings import settings
import logging
logger = logging.getLogger(__name__)

def is_authorized_trial_email(val: str) -> bool:
    """Deneme sürecinde izin verilen adres filtrelemesi."""
    if not settings.trial_mode:
        return True
    s = str(val or "").lower().strip()
    return any(k.lower() in s for k in settings.trial_recipients)

def load_notification_recipients(active_plant: str, users_file: str = None) -> dict:
    """
    Reads users.json and extracts plant recipients (TO), management recipients (CC),
    and all user options formatted for Streamlit selectboxes.
    Deneme sürecinde kullanıcının kendi e-postaları haricindeki tüm adresler filtrelenir.
    """
    if not users_file:
        try:
            from config.data_paths import oku_ortak as _dp_ortak
            users_file = str(_dp_ortak("users.json"))
        except Exception:
            users_file = "data/users.json"
    plant_recipients = []
    cc_recipients = []
    all_user_options = {}

    if os.path.exists(users_file):
        try:
            with open(users_file, "r", encoding="utf-8") as f:
                u_data = json.load(f)
                for u_k, u_v in u_data.items():
                    u_plant = u_v.get("plant", "")
                    u_email = u_v.get("email", "")
                    u_name = u_v.get("name", u_k)
                    u_role = u_v.get("role", "Kullanıcı")
                    
                    # Deneme sürecinde başkasına mail gitmemesi için sadece yetkili mailler listelenir
                    if not (is_authorized_trial_email(u_email) or is_authorized_trial_email(u_name) or is_authorized_trial_email(u_k)):
                        continue

                    label = f"{u_name} ({u_role}) — {u_email}"
                    all_user_options[label] = u_email
                    plant_recipients.append(label)
                    cc_recipients.append(label)
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] load_notification_recipients: %s", e)

    # Garanti varsayılan: Yönetici adresi her zaman mevcut olsun
    if not all_user_options:
        def_lbl = f"{settings.admin_name} (Sistem Yöneticisi) — {settings.admin_email}"
        all_user_options[def_lbl] = settings.admin_email
        plant_recipients = [def_lbl]
        cc_recipients = [def_lbl]

    default_selected_to = plant_recipients[:1]
    default_selected_cc = []

    return {
        "all_user_options": all_user_options,
        "plant_recipients": plant_recipients,
        "cc_recipients": cc_recipients,
        "default_selected_to": default_selected_to,
        "default_selected_cc": default_selected_cc
    }
