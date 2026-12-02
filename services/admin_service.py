"""
Kurumsal Yönetim ve Yetkilendirme Servisi (Admin & Governance Service)
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Kullanıcı CRUD, santral ve türbin konfigürasyonu, onay bekleyen kayıtlar
ve rol/yetki matrisini UI katmanından bağımsız olarak yönetir.
"""

import os
import json
import logging
from werkzeug.security import generate_password_hash
from auth.auth_manager import load_users, save_users

logger = logging.getLogger(__name__)

try:
    from config.data_paths import oku_ortak as _dp_ortak
    USER_FILE = str(_dp_ortak("users.json"))
    PLANT_FILE = str(_dp_ortak("plants.json"))
    PENDING_FILE = str(_dp_ortak("pending_users.json"))
    ROLE_PERMS_FILE = str(_dp_ortak("role_permissions.json"))
except Exception:
    USER_FILE = "data/users.json"
    PLANT_FILE = "data/plants.json"
    PENDING_FILE = "data/pending_users.json"
    ROLE_PERMS_FILE = "data/role_permissions.json"

def _load_json_atomic(filepath, default_val=None):
    if default_val is None:
        default_val = {}
    if os.path.exists(filepath):
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"Error loading {filepath}: {e}")
            return default_val
    return default_val

def _save_json_atomic(filepath, data):
    os.makedirs(os.path.dirname(filepath) or "data", exist_ok=True)
    tmp_path = f"{filepath}.tmp_{os.getpid()}"
    try:
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
        if os.path.exists(filepath):
            os.replace(tmp_path, filepath)
        else:
            os.rename(tmp_path, filepath)
        return True
    except Exception as e:
        logger.error(f"Error saving {filepath}: {e}")
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError as ex_rm:
                logger.debug(f"Geçici dosya temizleme atlandı ({tmp_path}): {ex_rm}")
        return False

# ---------- DASHBOARD & METRICS ----------
def get_admin_summary():
    """Admin paneli üst metrik kartları için özet bilgileri döndürür."""
    users = load_users()
    plants = get_plants_dict()
    pending = get_pending_users()
    total_turbines = sum(len(p.get("turbines", [])) for p in plants.values())
    return {
        "user_count": len(users),
        "plant_count": len(plants),
        "turbine_count": total_turbines,
        "pending_count": len(pending)
    }

# ---------- KULLANICI YÖNETİMİ ----------
def get_all_users():
    """Tüm kullanıcıları SQLite WAL / users.json üzerinden yükler."""
    return load_users()

def create_new_user(username, name, password, email, phone, role, plant, temsilcilik="Yok (—)"):
    """Yeni personel hesabı oluşturur ve kaydeder."""
    users = load_users()
    u_clean = username.strip()
    if not u_clean or not name.strip() or not password:
        return False, "Kullanıcı adı, isim ve şifre zorunludur."
    if u_clean in users:
        return False, f"'{u_clean}' kullanıcı adı zaten kullanımda!"
    
    users[u_clean] = {
        "name": name.strip(),
        "password_hash": generate_password_hash(password),
        "email": email.strip(),
        "phone": phone.strip(),
        "role": role,
        "plant": plant,
        "temsilcilik": temsilcilik
    }
    save_users(users)
    return True, f"'{name}' ({u_clean}) kullanıcısı başarıyla eklendi."

def update_existing_user(username, name, new_password, email, phone, role, plant, temsilcilik):
    """Mevcut kullanıcının profilini günceller."""
    users = load_users()
    if username not in users:
        return False, "Kullanıcı bulunamadı."
    
    users[username]["name"] = name.strip()
    users[username]["email"] = email.strip()
    users[username]["phone"] = phone.strip()
    users[username]["role"] = role
    users[username]["plant"] = plant
    users[username]["temsilcilik"] = temsilcilik
    
    if new_password and new_password.strip():
        users[username]["password_hash"] = generate_password_hash(new_password.strip())
    
    save_users(users)
    return True, f"'{username}' bilgileri başarıyla güncellendi."

def delete_user_account(username):
    """Kullanıcı hesabını siler."""
    users = load_users()
    if username not in users:
        return False, "Kullanıcı bulunamadı."
    del users[username]
    save_users(users)
    return True, f"'{username}' kullanıcısı başarıyla silindi."

# ---------- SANTRAL & TÜRBİN YÖNETİMİ ----------
def get_plants_dict():
    """Kayıtlı santralleri ve türbin detaylarını döndürür."""
    raw = _load_json_atomic(PLANT_FILE, {})
    if isinstance(raw, list):
        return {p: {"turbines": []} for p in raw}
    elif isinstance(raw, dict):
        return raw
    return {}

def save_plants_dict(plants_dict):
    """Santral konfigürasyonunu atomik olarak kaydeder."""
    return _save_json_atomic(PLANT_FILE, plants_dict)

# ---------- ONAY BEKLEYENLER ----------
def get_pending_users():
    """Kayıt onayı bekleyen kullanıcı listesini döndürür."""
    return _load_json_atomic(PENDING_FILE, {})

def approve_user_request(req_id, assigned_role, assigned_plant):
    """Bekleyen kullanıcı başvurusunu onaylar ve ana kullanıcı tablosuna aktarır."""
    pending = get_pending_users()
    if req_id not in pending:
        return False, "Onay talebi bulunamadı."
    
    req_data = pending[req_id]
    username = req_data.get("username", req_id)
    users = load_users()
    
    users[username] = {
        "name": req_data.get("name", username),
        "password_hash": req_data.get("password_hash"),
        "email": req_data.get("email", ""),
        "phone": req_data.get("phone", ""),
        "role": assigned_role,
        "plant": assigned_plant,
        "temsilcilik": req_data.get("temsilcilik", "Yok (—)")
    }
    save_users(users)
    
    del pending[req_id]
    _save_json_atomic(PENDING_FILE, pending)
    return True, f"'{username}' başvurusu onaylandı ve sisteme eklendi."

def reject_user_request(req_id):
    """Bekleyen kullanıcı başvurusunu siler/reddeder."""
    pending = get_pending_users()
    if req_id in pending:
        del pending[req_id]
        _save_json_atomic(PENDING_FILE, pending)
        return True, "Başvuru reddedildi."
    return False, "Talep bulunamadı."

# ---------- ROL VE YETKİLER ----------
def get_role_permissions():
    """Rol izin matrisini yükler."""
    return _load_json_atomic(ROLE_PERMS_FILE, {})

def save_role_permissions(perms_dict):
    """Rol izin matrisini atomik olarak kaydeder."""
    return _save_json_atomic(ROLE_PERMS_FILE, perms_dict)
