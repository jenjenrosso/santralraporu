"""
Authentication & User Management Module
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Handles user authentication, password verification, registration requests,
and login page UI rendering with corporate animations.
"""

import streamlit as st
import json
import os
import datetime
import base64
import time
import sqlite3
import threading
import logging
from werkzeug.security import generate_password_hash, check_password_hash
from utils.config_manager import config as plant_config
try:
    from config.settings import settings
except Exception:  # pragma: no cover
    settings = None

logger = logging.getLogger(__name__)

try:
    from config.data_paths import oku_ortak as _dp_ortak
    USER_FILE = str(_dp_ortak("users.json"))
    USER_DB_FILE = str(_dp_ortak("users.db"))
    PLANT_FILE = str(_dp_ortak("plants.json"))
    PENDING_FILE = str(_dp_ortak("pending_users.json"))
except Exception:
    USER_FILE = "data/users.json"
    USER_DB_FILE = "data/users.db"
    PLANT_FILE = "data/plants.json"
    PENDING_FILE = "data/pending_users.json"

_user_db_lock = threading.Lock()
_user_db_initialized = False


def _get_user_db_conn():
    os.makedirs(os.path.dirname(USER_DB_FILE) or "data", exist_ok=True)
    conn = sqlite3.connect(USER_DB_FILE, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_user_storage():
    """ACID garantili SQLite altyapısını ve users tablosunu başlatır; JSON senkronizasyonunu sağlar."""
    global _user_db_initialized
    if _user_db_initialized:
        return
    with _user_db_lock:
        if _user_db_initialized:
            return
        os.makedirs("data", exist_ok=True)
        try:
            with _get_user_db_conn() as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS users (
                        username TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        password_hash TEXT NOT NULL,
                        plant TEXT,
                        email TEXT,
                        phone TEXT,
                        role TEXT,
                        extra_json TEXT,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
                conn.commit()

                # Migration: SQLite boşsa ve users.json varsa aktar
                cur = conn.execute("SELECT COUNT(*) FROM users")
                if cur.fetchone()[0] == 0:
                    if os.path.exists(USER_FILE):
                        try:
                            with open(USER_FILE, "r", encoding="utf-8-sig") as f:
                                j_data = json.load(f)
                            if isinstance(j_data, dict):
                                for u_name, u_info in j_data.items():
                                    # Güvenlik: plaintext 'password' asla DB'ye yazılmaz (hash yeterlidir).
                                    extras = {k: v for k, v in u_info.items() if k not in ["name", "password_hash", "password", "plant", "email", "phone", "role"]}
                                    conn.execute("""
                                        INSERT OR REPLACE INTO users (username, name, password_hash, plant, email, phone, role, extra_json)
                                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                                    """, (
                                        u_name,
                                        u_info.get("name", u_name),
                                        u_info.get("password_hash") or generate_password_hash(u_info.get("password") or (settings.default_admin_password if hasattr(settings, "default_admin_password") and settings.default_admin_password else "Borusan2026!")),
                                        u_info.get("plant", "Tümü"),
                                        u_info.get("email", ""),
                                        u_info.get("phone", "-"),
                                        u_info.get("role") or "Operatör",
                                        json.dumps(extras) if extras else None
                                    ))
                                conn.commit()
                        except Exception as ex_m:
                            logger.warning(f"Kullanıcı JSON migration uyarısı: {ex_m}")
                    else:
                        init_pass = (settings.default_admin_password if hasattr(settings, "default_admin_password") and settings.default_admin_password else os.getenv("DEFAULT_ADMIN_PASSWORD", "Borusan2026!"))
                        default_users = {
                            "can.yakut": {
                                "name": "Can Yakut",
                                "password_hash": generate_password_hash(init_pass),
                                "plant": "Tümü",
                                "email": "can.yakut@example.com",
                                "phone": "+90 555 123 45 67",
                                "role": "Santral Yöneticisi"
                            },
                            "admin": {
                                "name": "Admin",
                                "password_hash": generate_password_hash(init_pass),
                                "plant": "Tümü",
                                "email": settings.admin_email,
                                "phone": "-",
                                "role": "Sistem Yöneticisi"
                            }
                        }
                        for u_name, u_info in default_users.items():
                            conn.execute("""
                                INSERT OR REPLACE INTO users (username, name, password_hash, plant, email, phone, role)
                                VALUES (?, ?, ?, ?, ?, ?, ?)
                            """, (
                                u_name,
                                u_info["name"],
                                u_info["password_hash"],
                                u_info["plant"],
                                u_info["email"],
                                u_info["phone"],
                                u_info["role"]
                            ))
                        conn.commit()
                        _sync_users_to_json(default_users)
            _user_db_initialized = True
        except Exception as e:
            logger.error(f"User DB başlatma hatası: {e}")

    if not os.path.exists(PLANT_FILE):
        try:
            from config.plant_registry import list_plant_ids as _auth_pids
            default_plants = ["Tümü"] + _auth_pids()
        except Exception:
            default_plants = ["Tümü"]
        with open(PLANT_FILE, "w", encoding="utf-8") as f:
            json.dump(default_plants, f, ensure_ascii=False, indent=4)


def _sync_users_to_json(users: dict):
    """Kullanıcı sözlüğünü atomik olarak users.json dosyasına senkronize eder."""
    try:
        os.makedirs(os.path.dirname(USER_FILE) or "data", exist_ok=True)
        tmp_file = f"{USER_FILE}.tmp"
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(users, f, ensure_ascii=False, indent=4)
        os.replace(tmp_file, USER_FILE)
    except Exception as e:
        logger.warning(f"Kullanıcı JSON senkronizasyon hatası: {e}")


def load_users() -> dict:
    """ACID SQLite WAL veritabanından kullanıcı sözlüğünü okur; gerektiğinde JSON fallback yapar."""
    init_user_storage()
    try:
        with _get_user_db_conn() as conn:
            cur = conn.execute("SELECT * FROM users")
            rows = cur.fetchall()
            users_dict = {}
            for r in rows:
                u_item = {
                    "name": r["name"],
                    "password_hash": r["password_hash"],
                    "plant": r["plant"],
                    "email": r["email"],
                    "phone": r["phone"],
                    "role": r["role"]
                }
                if r["extra_json"]:
                    try:
                        extras = json.loads(r["extra_json"])
                        if isinstance(extras, dict):
                            u_item.update(extras)
                    except (json.JSONDecodeError, TypeError, ValueError) as ex_extra:
                        logger.debug(f"Kullanıcı extra_json parse atlandı: {ex_extra}")
                users_dict[r["username"]] = u_item
            if users_dict:
                return users_dict
    except Exception as e:
        logger.warning(f"SQLite users okuma hatası, JSON fallback devreye giriyor: {e}")

    if os.path.exists(USER_FILE):
        try:
            with open(USER_FILE, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception as je:
            logger.error(f"Fallback users.json okuma hatası: {je}")
    return {}


def save_users(users: dict):
    """Kullanıcıları ACID SQLite veritabanına ve eşzamanlı olarak atomik JSON'a kaydeder."""
    init_user_storage()
    with _user_db_lock:
        try:
            with _get_user_db_conn() as conn:
                for u_name, u_info in users.items():
                    # Güvenlik: plaintext 'password' asla DB'ye yazılmaz (hash yeterlidir).
                    extras = {k: v for k, v in u_info.items() if k not in ["name", "password_hash", "password", "plant", "email", "phone", "role"]}
                    conn.execute("""
                        INSERT OR REPLACE INTO users (username, name, password_hash, plant, email, phone, role, extra_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        u_name,
                        u_info.get("name", u_name),
                        u_info.get("password_hash", ""),
                        u_info.get("plant", "Tümü"),
                        u_info.get("email", ""),
                        u_info.get("phone", "-"),
                        u_info.get("role") or "Operatör",
                        json.dumps(extras) if extras else None
                    ))
                cur = conn.execute("SELECT username FROM users")
                db_users = [row[0] for row in cur.fetchall()]
                for db_u in db_users:
                    if db_u not in users:
                        conn.execute("DELETE FROM users WHERE username = ?", (db_u,))
                conn.commit()
        except Exception as e:
            logger.error(f"SQLite users kaydetme hatası: {e}")

        _sync_users_to_json(users)

def check_persisted_session(users: dict) -> bool:
    """
    Checks query params for 'u' parameter.
    Güvenlik: URL parametresi (?u=...) ile doğrudan şifresiz oturum açılması engellendi.
    Bunun yerine yalnızca giriş formundaki kullanıcı adını otomatik doldurur (pre-fill).
    """
    if not st.session_state.get('logged_in'):
        saved_u = st.query_params.get("u")
        if saved_u and saved_u in users:
            st.session_state["prefill_username"] = saved_u
    return False

def verify_and_migrate_password(user_data: dict, password: str) -> tuple[bool, bool]:
    """
    Verifies password against password_hash or plaintext password.
    Returns (auth_ok, needs_hash_migration).
    """
    stored_hash = user_data.get("password_hash", "")
    stored_plain = user_data.get("password", "")
    if stored_hash and check_password_hash(stored_hash, password):
        return True, False
    elif stored_plain and stored_plain == password:
        return True, True
    return False, False

def authenticate_user(identifier: str, password: str, users: dict) -> tuple[bool, str | None]:
    """
    Checks username or email against users dictionary.
    Migrates plaintext passwords if matched.
    Returns (success, matched_username).
    """
    raw_u = identifier.strip().lower()
    auth_success = False
    matched_key = None
    needs_update = False

    if raw_u in users:
        auth_ok, needs_update = verify_and_migrate_password(users[raw_u], password)
        if auth_ok:
            auth_success = True
            matched_key = raw_u

    if not auth_success:
        for u_k, u_v in users.items():
            if str(u_v.get("email", "")).strip().lower() == raw_u:
                auth_ok, needs_update = verify_and_migrate_password(u_v, password)
                if auth_ok:
                    auth_success = True
                    matched_key = u_k
                    break

    if auth_success and needs_update and matched_key:
        users[matched_key]["password_hash"] = generate_password_hash(password)
        users[matched_key].pop("password", None)
        save_users(users)

    return auth_success, matched_key

from theme import get_logo_base64

_AUTH_ASSET_CACHE: dict = {}


def _cached_b64_file(path: str):
    if not path or not os.path.exists(path):
        return None
    try:
        st_res = os.stat(path)
        sig = (os.path.abspath(path), st_res.st_mtime_ns, st_res.st_size)
    except OSError:
        return None
    ent = _AUTH_ASSET_CACHE.get(sig[0])
    if ent is not None and ent[0] == sig:
        return ent[1]
    try:
        with open(path, "rb") as f:
            val = base64.b64encode(f.read()).decode("utf-8")
        _AUTH_ASSET_CACHE[sig[0]] = (sig, val)
        return val
    except Exception:
        return None


def get_bg_base64():
    return _cached_b64_file("assets/login_bg.jpg")


def get_app_logo_base64():
    """Uygulamaya ozel logo (acilis animasyonunda kullanilir).
    Once ventiq yatay PNG, yoksa SVG yedegi doner. (mime, base64) dondurur."""
    for aday, mime in (("assets/borusan_enbw_logo.jpg", "image/jpeg"),
                       (os.path.join(os.getcwd(), "assets", "borusan_enbw_logo.jpg"), "image/jpeg")):
        b64 = _cached_b64_file(aday)
        if b64:
            return mime, b64
    return None, None

def render_login_overlay(users: dict):
    """Renders the logo-reveal splash overlay and pre-warms caches."""
    # Yeni girişten önce önceki kullanıcıdan kalan rapor/Excel/veri/önbellek artıklarını temizle.
    try:
        from utils.state_manager import clear_user_session_state as _clear_user_session_state
        _login_target_username = st.session_state.get('username')
        _clear_user_session_state(session_state=st.session_state)
        if _login_target_username is not None:
            st.session_state['username'] = _login_target_username
    except Exception as ex_clear_sess:
        logger.warning("Oturum artıkları temizlenemedi: %s", ex_clear_sess)
    # GECICI: acilista sirket logosu (ventiq yerine). Kalici cozum faz 2'de:
    # company.yaml logo_path secimi.
    _sirket_logo = None
    try:
        from theme import get_logo_base64 as _glb
        _sirket_logo = _glb()
    except Exception:
        _sirket_logo = None
    if _sirket_logo:
        _logo_html = ("<img src='data:image/jpeg;base64," + _sirket_logo + "' "
                      "style='width:min(400px,72vw);height:auto;display:block;border-radius:14px;' />")
        _mime, _app_logo = None, None
    else:
        _mime, _app_logo = get_app_logo_base64()
    if not _sirket_logo:
        if _app_logo:
            _logo_html = ("<img src='data:" + _mime + ";base64," + _app_logo + "' "
                          "style='width:min(400px,72vw);height:auto;display:block;border-radius:14px;' />")
        else:
            _logo_html = ("<div style='font-family:Arial,sans-serif;font-size:44px;font-weight:800;color:#F47B20;'>"
                          "SANTRAL RAPORU</div>")
    st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Caveat:wght@700&family=Dancing+Script:wght@700&family=Outfit:wght@300;600;800&display=swap');

@keyframes turbineSpin {
    0% { transform: rotate(0deg); }
    100% { transform: rotate(360deg); }
}

@keyframes writeLetterOrange {
    0% {
        opacity: 0;
        transform: translateY(6px) scale(0.85);
        color: transparent;
        text-shadow: 0 0 0px transparent;
        -webkit-text-stroke: 1.5px rgba(244, 123, 32, 0.4);
    }
    40% {
        opacity: 1;
        color: rgba(244, 123, 32, 0.3);
        -webkit-text-stroke: 2px #ffaa00;
        text-shadow: 0 0 15px #F47B20, 0 0 25px #ffaa00;
    }
    80% {
        opacity: 1;
        color: #F47B20;
        -webkit-text-stroke: 1px #fff;
        text-shadow: 0 0 20px #F47B20, 0 0 35px #ff8800, 0 0 50px rgba(244, 123, 32, 0.6);
    }
    100% {
        opacity: 1;
        transform: translateY(0) scale(1);
        color: #F47B20;
        -webkit-text-stroke: 0px transparent;
        text-shadow: 0 0 18px #F47B20, 0 0 35px #ff7700, 0 0 60px rgba(244, 123, 32, 0.7);
    }
}

@keyframes writeLetterBlue {
    0% {
        opacity: 0;
        transform: translateY(6px) scale(0.85);
        color: transparent;
        text-shadow: 0 0 0px transparent;
        -webkit-text-stroke: 1.5px rgba(0, 123, 192, 0.4);
    }
    40% {
        opacity: 1;
        color: rgba(0, 123, 192, 0.3);
        -webkit-text-stroke: 2px #00c3ff;
        text-shadow: 0 0 15px #00c3ff, 0 0 25px #007BC0;
    }
    80% {
        opacity: 1;
        color: #007BC0;
        -webkit-text-stroke: 1px #fff;
        text-shadow: 0 0 20px #00c3ff, 0 0 35px #007BC0, 0 0 50px rgba(0, 195, 255, 0.6);
    }
    100% {
        opacity: 1;
        transform: translateY(0) scale(1);
        color: #007BC0;
        -webkit-text-stroke: 0px transparent;
        text-shadow: 0 0 18px #00c3ff, 0 0 35px #007BC0, 0 0 60px rgba(0, 195, 255, 0.7);
    }
}

@keyframes writeDivider {
    0% { opacity: 0; transform: scaleY(0.2); }
    100% { opacity: 0.7; transform: scaleY(1); }
}

@keyframes lineDraw {
    0% { width: 0%; opacity: 0; }
    50% { width: 60%; opacity: 0.8; }
    100% { width: 100%; opacity: 0.9; }
}

@keyframes loadBar {
    0% { width: 0%; }
    100% { width: 100%; }
}

@keyframes logoReveal {
    0% { opacity: 0; transform: translateY(14px) scale(0.94); filter: blur(6px); }
    60% { opacity: 1; transform: translateY(0) scale(1.01); filter: blur(0); }
    100% { opacity: 1; transform: translateY(0) scale(1); filter: blur(0); }
}

.app-logo-glow {
    display: flex; justify-content: center; align-items: center;
    padding: 30px 40px; border-radius: 26px;
    box-shadow: 0 0 36px rgba(0,123,192,0.30), 0 0 110px rgba(0,123,192,0.12);
    background:
        linear-gradient(100deg, transparent 25%, rgba(0,123,192,0.28) 40%, rgba(244,123,32,0.28) 58%, transparent 78%) no-repeat,
        radial-gradient(circle at 50% 50%, rgba(0,123,192,0.30) 0%, rgba(0,123,192,0.13) 32%, rgba(244,123,32,0.10) 62%, transparent 82%);
    background-size: 280% 100%, cover;
    animation: logoReveal 1.4s ease-out 0.2s both, renkAkis 7s linear 0.4s both;
}

@keyframes renkAkis {
    0% { background-position: -130% 0, center; }
    100% { background-position: 130% 0, center; }
}

.handwriting-container {
    display: flex;
    align-items: center;
    justify-content: center;
    font-family: 'Caveat', 'Dancing Script', 'Brush Script MT', cursive;
    font-size: 82px;
    font-weight: 700;
    user-select: none;
    letter-spacing: 2px;
    margin-bottom: 5px;
}

.char-orange {
    display: inline-block;
    opacity: 0;
}

.char-blue {
    display: inline-block;
    opacity: 0;
}

.let-B1  { animation: writeLetterOrange 0.65s cubic-bezier(0.2, 0.8, 0.3, 1) 0.35s forwards; }
.let-o1  { animation: writeLetterOrange 0.60s cubic-bezier(0.2, 0.8, 0.3, 1) 0.85s forwards; }
.let-r   { animation: writeLetterOrange 0.60s cubic-bezier(0.2, 0.8, 0.3, 1) 1.35s forwards; }
.let-u   { animation: writeLetterOrange 0.60s cubic-bezier(0.2, 0.8, 0.3, 1) 1.85s forwards; }
.let-s   { animation: writeLetterOrange 0.60s cubic-bezier(0.2, 0.8, 0.3, 1) 2.35s forwards; }
.let-a   { animation: writeLetterOrange 0.60s cubic-bezier(0.2, 0.8, 0.3, 1) 2.85s forwards; }
.let-n1  { animation: writeLetterOrange 0.65s cubic-bezier(0.2, 0.8, 0.3, 1) 3.35s forwards; }

.let-div {
    display: inline-block;
    opacity: 0;
    font-family: 'Outfit', sans-serif;
    font-weight: 200;
    font-size: 55px;
    color: #94a3b8;
    margin: 0 16px;
    animation: writeDivider 0.5s ease 3.90s forwards;
}

.let-E   { animation: writeLetterBlue 0.65s cubic-bezier(0.2, 0.8, 0.3, 1) 4.35s forwards; }
.let-n2  { animation: writeLetterBlue 0.60s cubic-bezier(0.2, 0.8, 0.3, 1) 4.85s forwards; }
.let-B2  { animation: writeLetterBlue 0.60s cubic-bezier(0.2, 0.8, 0.3, 1) 5.35s forwards; }
.let-W   { animation: writeLetterBlue 0.70s cubic-bezier(0.2, 0.8, 0.3, 1) 5.85s forwards; }
</style>

<div id="energy-overlay" style="position:fixed!important;top:0!important;left:0!important;right:0!important;bottom:0!important;width:100vw!important;height:100vh!important;background:radial-gradient(circle at 50% 40%, #0c1e3a 0%, #040d1c 60%, #01040a 100%)!important;z-index:999999!important;display:flex!important;flex-direction:column!important;justify-content:center!important;align-items:center!important;margin:0!important;padding:0!important;overflow:hidden!important;">

<div style="text-align:center;margin-bottom:25px;">
    <div class="app-logo-glow">__APP_LOGO__</div>
    <div style="width:420px;height:3px;margin:14px auto 0 auto;background:linear-gradient(90deg, transparent, #F47B20 30%, #00c3ff 70%, transparent);box-shadow:0 0 18px rgba(244,123,32,0.8);animation:lineDraw 5.5s ease-out 0.8s forwards;"></div>
</div>

<div style="text-align:center;margin-top:20px;">
    <h2 style="color:#ffffff!important;font-weight:300!important;letter-spacing:5px!important;font-family:'Outfit',sans-serif!important;font-size:20px!important;margin:0;">SİSTEME BAĞLANILIYOR</h2>
    <p style="color:#00c3ff!important;font-size:13px!important;letter-spacing:1.5px!important;margin-top:6px!important;font-family:'Outfit',sans-serif!important;opacity:0.9;">Türbin verileri senkronize ediliyor... Oturum başlatılıyor.</p>
    <div style="margin:16px auto 0 auto;width:340px;height:5px;background:#162e4a;border-radius:4px;overflow:hidden;box-shadow:0 0 12px rgba(0,195,255,0.3);">
        <div style="height:100%;background:linear-gradient(90deg, #F47B20, #ffea00, #007BC0);border-radius:4px;animation:loadBar 7.0s ease-in-out forwards;"></div>
    </div>
</div>

</div>
""".replace("__APP_LOGO__", _logo_html), unsafe_allow_html=True)

    t_prewarm_start = time.time()
    target_username = st.session_state.get('username')
    user_obj = users.get(target_username, {})
    try:
        from config.plant_registry import get_default_plant_id as _dpid
        _dp = _dpid()
    except Exception:
        _dp = ""
    user_plant = user_obj.get('plant', _dp) or _dp
    if user_plant == 'Tümü':
        user_plant = _dp

    st.session_state['selected_plant'] = user_plant
    st.session_state['_loaded_plant'] = user_plant
    if 'use_curtailment_filter' not in st.session_state:
        st.session_state['use_curtailment_filter'] = True
    if 'global_curtailment_toggle' not in st.session_state:
        st.session_state['global_curtailment_toggle'] = True

    try:
        from data_processor import load_power_curve_master
        mapping_all, curves_all = load_power_curve_master()
        if mapping_all:
            st.session_state['pc_mapping_all'] = mapping_all
        if curves_all:
            st.session_state['pc_curves'] = curves_all
        if user_plant in mapping_all:
            st.session_state['pc_mapping'] = mapping_all[user_plant]
    except Exception as ex_pc:
        logger.warning(f"PowerCurve master önbellekleme uyarısı: {ex_pc}")

    elapsed = time.time() - t_prewarm_start
    remaining_sleep = max(0.0, 7.0 - elapsed)
    if remaining_sleep > 0:
        time.sleep(remaining_sleep)

    st.session_state.show_overlay = False
    st.session_state.logged_in = True
    st.session_state.user = users.get(st.session_state.username, {})
    st.session_state.user['username'] = st.session_state.username
    st.query_params["u"] = st.session_state.username
    st.rerun()

def send_admin_registration_alert(r_name, r_username, r_email, r_phone, r_role, r_plant, users):
    """Sunucu modunda otomatik e-posta bildirimi devre dışıdır."""
    return False, "Sunucu modunda otomatik e-posta bildirimi devre dışıdır."


def _resolve_sso_auto_login_user(detected_os_user, users):
    """SSO otomatik giriş hedefi: yalnızca sistemde kayıtlı OS kullanıcısı.

    Kayıtlı olmayan OS kullanıcısı için `None` döner; `admin` gibi başka bir
    hesaba kesinlikle yönlendirilmez (fail-closed).
    """
    if not isinstance(users, dict):
        return None
    raw = str(detected_os_user or "").strip()
    if not raw:
        return None
    if detected_os_user in users:
        return detected_os_user
    low = raw.lower()
    for key in users.keys():
        if str(key).strip().lower() == low:
            return key
    return None

def render_login_page(users: dict):
    """Renders the corporate login page with SSO button, login form, and registration expander."""
    if st.session_state.get('show_overlay', False):
        render_login_overlay(users)
        return

    logo_b64 = get_logo_base64()
    bg_b64 = get_bg_base64()

    if logo_b64:
        logo_img_tag = f"<img src='data:image/jpeg;base64,{logo_b64}' style='height: 48px; display: block; margin: 0 auto;' />"
    else:
        try:
            from config.company import get_company as _lc
            _lname = _lc("short_name", "Portal")
        except Exception:
            _lname = "Portal"
        logo_img_tag = f"""
        <div style='display: flex; align-items: center; justify-content: center; gap: 8px;'>
            <span style='font-weight: 800; font-size: 26px; color: #e2e8f0;'>{_lname}</span>
        </div>"""

    bg_rule = f"background: url('data:image/jpeg;base64,{bg_b64}') no-repeat center center fixed !important; background-size: cover !important;" if bg_b64 else "background: radial-gradient(circle at 50% 35%, #1a3c63 0%, #0a1b33 55%, #02060f 100%) !important;"

    login_css = """
    <style>
        [data-testid="stAppViewContainer"] {
            """ + bg_rule + """
        }
        [data-testid="stHeader"] {
            background: transparent !important;
        }
        [data-testid="stMainBlockContainer"] {
            padding-top: 0 !important;
        }
        
        [data-testid="stForm"] {
            background: rgba(15, 30, 56, 0.65) !important;
            backdrop-filter: blur(25px) !important;
            -webkit-backdrop-filter: blur(25px) !important;
            border: 1.5px solid rgba(0, 195, 255, 0.4) !important;
            border-radius: 20px !important;
            padding: 45px 40px 30px 40px !important;
            box-shadow: 0 25px 60px rgba(0, 0, 0, 0.7), 0 0 50px rgba(0, 195, 255, 0.15) !important;
            margin-top: 50px !important;
        }
        
        [data-testid="stForm"] label, 
        [data-testid="stExpander"] label {
            color: #e2e8f0 !important;
            font-weight: 500 !important;
            font-size: 13px !important;
        }
        
        [data-testid="stForm"] div[data-baseweb="input"],
        [data-testid="stExpander"] div[data-baseweb="input"],
        [data-testid="stExpander"] div[data-baseweb="select"] {
            background-color: rgba(255, 255, 255, 0.08) !important;
            border: 1px solid rgba(255, 255, 255, 0.15) !important;
            border-radius: 12px !important;
            transition: all 0.3s ease !important;
        }
        
        [data-testid="stForm"] div[data-baseweb="input"] input,
        [data-testid="stExpander"] div[data-baseweb="input"] input {
            background-color: transparent !important;
            color: #ffffff !important;
        }
        
        [data-testid="stForm"] div[data-baseweb="input"] > div,
        [data-testid="stExpander"] div[data-baseweb="input"] > div {
            background-color: transparent !important;
        }
        
        [data-testid="stForm"] div[data-baseweb="input"]:focus-within,
        [data-testid="stExpander"] div[data-baseweb="input"]:focus-within {
            border-color: #00c3ff !important;
            box-shadow: 0 0 15px rgba(0, 195, 255, 0.6), inset 0 0 8px rgba(0, 195, 255, 0.3) !important;
            background-color: rgba(255, 255, 255, 0.12) !important;
        }
        
        [data-testid="stFormSubmitButton"] button,
        [data-testid="stFormSubmitButton"] button:active,
        [data-testid="stFormSubmitButton"] button:focus {
            background: linear-gradient(90deg, #F47B20 0%, #007BC0 100%) !important;
            color: #ffffff !important;
            font-weight: 700 !important;
            font-size: 15px !important;
            letter-spacing: 1.5px !important;
            text-transform: uppercase !important;
            border: none !important;
            border-radius: 20px !important;
            padding: 12px 20px !important;
            box-shadow: 0 4px 20px rgba(244, 123, 32, 0.4) !important;
            margin-top: 10px !important;
            transition: all 0.3s ease !important;
            width: 100% !important;
        }
        
        [data-testid="stFormSubmitButton"] button p {
            color: #ffffff !important;
            font-weight: 700 !important;
            margin: 0 !important;
            padding: 0 !important;
        }
        
        [data-testid="stFormSubmitButton"] button:hover {
            background: linear-gradient(90deg, #ff8c36 0%, #0093e6 100%) !important;
            box-shadow: 0 6px 25px rgba(0, 195, 255, 0.6) !important;
            transform: translateY(-2px) !important;
        }
        
        [data-testid="stForm"] div[data-baseweb="input"] button {
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
            padding: 0 12px !important;
            width: auto !important;
            margin: 0 !important;
            border-radius: 0 !important;
            color: #F47B20 !important;
        }
        [data-testid="stForm"] div[data-baseweb="input"] button svg {
            fill: #F47B20 !important;
            color: #F47B20 !important;
            transition: all 0.2s ease !important;
        }
        [data-testid="stForm"] div[data-baseweb="input"] button:hover svg {
            fill: #007BC0 !important;
            color: #007BC0 !important;
        }
        [data-testid="stForm"] div[data-baseweb="input"] button:hover {
            transform: none !important;
            background: transparent !important;
        }
        
        [data-testid="stExpander"] {
            background: rgba(15, 30, 56, 0.5) !important;
            border: 1px solid rgba(0, 195, 255, 0.3) !important;
            border-radius: 16px !important;
            margin-top: 15px !important;
        }
        
        [data-testid="stExpander"] summary span {
            color: #F47B20 !important;
            font-weight: 600 !important;
        }
        
        .login-footer {
            margin-top: 30px;
            text-align: center;
            color: rgba(255,255,255,0.4);
            font-size: 12px;
            letter-spacing: 1px;
        }
    </style>
    """

    spacer1, center, spacer2 = st.columns([1.2, 1.6, 1.2])
    with center:
        st.markdown(login_css, unsafe_allow_html=True)

        is_local_user = False
        _allow_local_sso = (
            getattr(settings, "allow_local_sso", True)
            and not getattr(settings, "server_mode", False)
            and os.environ.get("ALLOW_LOCAL_SSO", "true").strip().lower() not in ("0", "false", "no")
            and os.environ.get("SERVER_MODE", "false").strip().lower() not in ("1", "true", "yes")
        )
        if _allow_local_sso:
            try:
                client_ip = getattr(st.context, 'ip_address', None)
                if client_ip and str(client_ip).strip() in ('127.0.0.1', '::1'):
                    is_local_user = True
            except Exception:
                is_local_user = False

        card_top = f"""
        <div style='background: rgba(15, 30, 56, 0.7); backdrop-filter: blur(25px); border: 1.5px solid rgba(0, 195, 255, 0.4); border-radius: 20px; padding: 35px 35px 25px 35px; box-shadow: 0 25px 60px rgba(0, 0, 0, 0.7); margin-top: 30px;'>
            <div style='text-align: center;'>
                <div style='background: #ffffff; border-radius: 12px; padding: 10px 18px; display: inline-block; box-shadow: 0 4px 20px rgba(0,0,0,0.3); margin-bottom: 12px;'>
                    {logo_img_tag}
                </div>
                <p style='color: #94a3b8; font-size: 11px; margin-top: 0px; margin-bottom: 8px; letter-spacing: 2px; text-transform: uppercase; font-weight: 600;'>RÜZGAR SANTRALİ İŞLETME PLATFORMU</p>
                <h2 style='color: #ffffff; font-size: 22px; font-weight: 700; margin: 0 0 15px 0;'>Kurumsal Giriş Portalı</h2>
            </div>
        """
        st.markdown(card_top, unsafe_allow_html=True)

        if is_local_user:
            try:
                detected_os_user = os.getlogin().lower().strip()
            except Exception:
                detected_os_user = os.environ.get("USERNAME", os.environ.get("USER", "kullanici")).lower().strip()

            matched_os_user_info = users.get(detected_os_user)
            detected_name = matched_os_user_info.get("name", detected_os_user.title()) if matched_os_user_info else detected_os_user.title()

            st.markdown(f"""
            <div style='background: rgba(0, 120, 212, 0.12); border: 1px solid rgba(0, 195, 255, 0.35); border-radius: 14px; padding: 14px 18px; margin-bottom: 15px; text-align: center;'>
                <div style='font-size: 11px; color: #38bdf8; font-weight: 700; text-transform: uppercase; letter-spacing: 1px; margin-bottom: 4px;'>
                    🔐 KURUMSAL SINGLE SIGN-ON
                </div>
                <div style='font-size: 12px; color: #cbd5e1;'>
                    Aktif Oturum: <strong style='color: #ffffff;'>{detected_name}</strong> <span style='color: #94a3b8;'>({detected_os_user})</span>
                </div>
            </div>
            """, unsafe_allow_html=True)

            btn_ms_sso = st.button("🔷 Kurumsal Hesap ile Giriş Yap (Microsoft 365 / SSO)", type="primary", use_container_width=True, key="btn_ms_sso_unified_action")
            if btn_ms_sso:
                if getattr(settings, "allow_sso_auto_login", False):
                    target_auth_user = _resolve_sso_auto_login_user(detected_os_user, users)
                    if not target_auth_user:
                        st.error("Kurumsal kullanıcı sistemde tanımlı değil.")
                    else:
                        st.session_state.show_overlay = True
                        st.session_state.username = target_auth_user
                        st.session_state["active_module"] = None
                        st.session_state["sidebar_menu_radio"] = "📊 Filo Özeti"
                        st.session_state.pop("nav_page_target", None)
                        st.rerun()
                else:
                    st.info("ℹ️ Güvenlik Politikası: Kurumsal SSO geçici olarak devre dışıdır. Lütfen aşağıdaki formdan şifrenizle giriş yapınız.")

            st.markdown("""
            <div style='display: flex; align-items: center; text-align: center; margin: 20px 0 15px 0;'>
                <div style='flex: 1; border-bottom: 1px solid rgba(255, 255, 255, 0.2);'></div>
                <div style='padding: 0 12px; color: #94a3b8; font-size: 11px; text-transform: uppercase; letter-spacing: 1px; font-weight: 600;'>veya farklı kullanıcı girişi</div>
                <div style='flex: 1; border-bottom: 1px solid rgba(255, 255, 255, 0.2);'></div>
            </div>
            """, unsafe_allow_html=True)
        else:
            st.markdown("""
            <div style='background: rgba(30, 41, 59, 0.5); border: 1px solid rgba(255, 255, 255, 0.15); border-radius: 12px; padding: 10px 16px; margin-bottom: 18px; text-align: center;'>
                <span style='color: #38bdf8; font-size: 12px; font-weight: 600;'>🔐 Kurumsal Kimlik Bilgilerinizle Oturum Açın</span>
            </div>
            """, unsafe_allow_html=True)

        with st.form("login_form"):
            prefill_val = st.session_state.get("prefill_username", "")
            username = st.text_input("Kullanıcı Adı veya E-posta", value=prefill_val, placeholder="Örn: can.yakut veya murat.ozsahin@borusan.com")
            password = st.text_input("Şifre", type="password", placeholder="••••••••")

            st.markdown("<div style='text-align: right; margin-top: -10px; margin-bottom: 15px;'><a href='#' style='color: #94a3b8; font-size: 11px; text-decoration: none;'>Şifremi Unuttum?</a></div>", unsafe_allow_html=True)

            submitted = st.form_submit_button("Giriş Yap ➔", use_container_width=True, type="primary" if not is_local_user else "secondary")

            if submitted:
                auth_success, matched_key = authenticate_user(username, password, users)
                if auth_success and matched_key:
                    st.session_state.show_overlay = True
                    st.session_state.username = matched_key
                    st.session_state["active_module"] = None
                    st.session_state["sidebar_menu_radio"] = "📊 Filo Özeti"
                    st.session_state.pop("nav_page_target", None)
                    st.rerun()
                else:
                    st.error("Kullanıcı adı / E-posta veya şifre hatalı!")

        st.markdown("</div>", unsafe_allow_html=True)

        st.markdown("<div style='text-align:left; margin: 15px 0 5px 5px;'><span style='color: #cbd5e1; font-size: 13px; font-weight: 500;'>Hesabınız yok mu?</span></div>", unsafe_allow_html=True)

        plants_list = ["Tümü"] + plant_config.get_all_plants()

        with st.expander("📝 Yeni Hesap Başvurusu"):
            with st.form("register_form", clear_on_submit=True):
                r_name = st.text_input("Ad Soyad*")
                r_username = st.text_input("İstediğiniz Kullanıcı Adı* (Örn: ali.yilmaz)")
                r_password = st.text_input("Şifre Belirleyin*", type="password")
                r_email = st.text_input("E-Posta Adresi*")
                r_phone = st.text_input("Telefon Numarası")
                r_role = st.selectbox("Görev / Rol", ["Santral Yöneticisi", "Şef Teknisyen", "Saha Teknisyeni", "Mühendis", "Teknisyen", "Operatör"])
                r_plant = st.selectbox("Sorumlu Olduğunuz Santral / Saha", plants_list)

                r_submitted = st.form_submit_button("Başvuru Gönder", use_container_width=True)
                if r_submitted:
                    if not r_name or not r_username or not r_password or not r_email:
                        st.error("Lütfen (*) ile işaretli zorunlu alanları doldurun.")
                    elif r_username in users:
                        st.error("Bu kullanıcı adı zaten kullanılıyor.")
                    else:
                        pending = {}
                        if os.path.exists(PENDING_FILE):
                            try:
                                with open(PENDING_FILE, "r", encoding="utf-8") as pf2:
                                    pending = json.load(pf2)
                            except Exception:
                                pending = {}

                        pending[r_username] = {
                            "name": r_name,
                            "password_hash": generate_password_hash(r_password),
                            "plant": r_plant,
                            "email": r_email,
                            "phone": r_phone,
                            "role": r_role,
                            "created_at": datetime.datetime.now().strftime('%d.%m.%Y %H:%M:%S')
                        }
                        with open(PENDING_FILE, "w", encoding="utf-8") as pf3:
                            json.dump(pending, pf3, ensure_ascii=False, indent=4)

                        mail_ok, mail_msg = send_admin_registration_alert(
                            r_name, r_username, r_email, r_phone, r_role, r_plant, users
                        )
                        if mail_ok:
                            st.success(f"✅ Başvurunuz başarıyla alındı! {mail_msg}")
                        else:
                            st.warning(f"Başvurunuz kaydedildi. ({mail_msg})")

        try:
            from config.company import footer_text as _fft
            _ff = _fft()
        except Exception:
            _ff = ""
        st.markdown(f"<div class='login-footer'>{_ff}</div>", unsafe_allow_html=True)

