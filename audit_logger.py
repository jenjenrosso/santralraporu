"""
Audit Logger Module
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

ACID uyumlu, thread-safe, yüksek performanslı denetim izi (Audit Logging) motoru.
SQLite (WAL modu) altyapısı ile eşzamanlı (concurrency) veri kaybı ve yarış durumu (race condition) riskini asgariye indirir (ACID ve WAL garantisiyle yüksek eşzamanlılık sağlar).
Eski JSON verilerini otomatik olarak SQLite veritabanına taşır (auto-migration).
"""

import sqlite3
import threading
import time
import uuid
import json
import os
import datetime
import logging
import streamlit as st

try:
    from config.data_paths import oku_ortak as _dp_ortak
    DB_FILE = str(_dp_ortak("audit.db"))
    LEGACY_JSON_FILE = str(_dp_ortak("audit_logs.json"))
except Exception:
    DB_FILE = "data/audit.db"
    LEGACY_JSON_FILE = "data/audit_logs.json"
_db_lock = threading.Lock()
_initialized = False

# JSON yedeği her log kaydında değil, periyodik yazılır (varsayılan en fazla 5 dakikada bir).
# SQLite her zaman güncel ve tek doğruluk kaynağıdır; JSON yalnızca harici araçlar için yedektir.
_LEGACY_SYNC_INTERVAL_SEC = 300
_last_legacy_sync = 0.0

logger = logging.getLogger(__name__)


def get_connection():
    """SQLite veritabanı bağlantısı açar ve yüksek eşzamanlılık parametrelerini ayarlar."""
    os.makedirs(os.path.dirname(DB_FILE) or "data", exist_ok=True)
    conn = sqlite3.connect(DB_FILE, timeout=15.0)
    conn.row_factory = sqlite3.Row
    # Eşzamanlı okuma ve yazmayı kilitlemeyen WAL (Write-Ahead Logging) modu
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_db():
    """Tablo şemasını oluşturur ve varsa eski JSON verilerini SQLite'a aktarır."""
    global _initialized
    if _initialized:
        return
    with _db_lock:
        if _initialized:
            return
        conn = None
        try:
            # sqlite3 bağlam yöneticisi bağlantıyı kapatmaz; finally'de kesin close().
            conn = get_connection()
            with conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS audit_logs (
                        id TEXT PRIMARY KEY,
                        timestamp TEXT NOT NULL,
                        kullanici TEXT,
                        rol TEXT,
                        email TEXT,
                        modul TEXT,
                        menu TEXT,
                        sekme TEXT,
                        islem_tipi TEXT,
                        saha TEXT,
                        etkilenen_alan TEXT,
                        eski_deger TEXT,
                        yeni_deger TEXT,
                        detay TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit_logs(timestamp);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_modul ON audit_logs(modul);")
                conn.commit()

                # Eski JSON kayıtları varsa ve SQLite boşsa otomatik migrate et
                cursor = conn.execute("SELECT COUNT(*) FROM audit_logs")
                count = cursor.fetchone()[0]
                if count == 0 and os.path.exists(LEGACY_JSON_FILE):
                    try:
                        with open(LEGACY_JSON_FILE, "r", encoding="utf-8") as f:
                            legacy_data = json.load(f)
                        if isinstance(legacy_data, list) and legacy_data:
                            for entry in legacy_data:
                                conn.execute("""
                                    INSERT OR IGNORE INTO audit_logs (
                                        id, timestamp, kullanici, rol, email, modul, menu, sekme,
                                        islem_tipi, saha, etkilenen_alan, eski_deger, yeni_deger, detay
                                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """, (
                                    entry.get("id") or f"LOG-LEGACY-{uuid.uuid4().hex[:12].upper()}",
                                    entry.get("timestamp", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                                    entry.get("kullanici", "Bilinmeyen"),
                                    entry.get("rol", "-"),
                                    entry.get("email", "-"),
                                    entry.get("modul", "-"),
                                    entry.get("menu", "-"),
                                    entry.get("sekme", "-"),
                                    entry.get("islem_tipi", "-"),
                                    entry.get("saha", "-"),
                                    entry.get("etkilenen_alan", "-"),
                                    str(entry.get("eski_deger", "-")),
                                    str(entry.get("yeni_deger", "-")),
                                    entry.get("detay", "-")
                                ))
                            conn.commit()
                    except Exception as me:
                        logger.warning(f"Audit log legacy migration uyarısı: {me}")
            _initialized = True
        except Exception as e:
            logger.error(f"Audit DB başlatma hatası: {e}")
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass


def get_current_user_info():
    """Streamlit oturumundan mevcut kullanıcı bilgilerini döner."""
    try:
        user = st.session_state.get('user', {})
        if user:
            name = user.get('name', 'Bilinmeyen Kullanıcı')
            role = user.get('role', 'Kullanıcı')
            email = user.get('email', '-')
            return name, role, email
    except Exception as e:
        logger.debug(f"Streamlit oturum bilgisi okunamadı: {e}")
    return "Sistem (Arka Plan)", "Sistem Servisi", "system@borusanenbw.com"


def load_audit_logs(limit: int = 2000):
    """
    Tüm denetim izi ve değişiklik loglarını SQLite'tan okur.
    Geriye dönük %100 uyumluluk için Python list of dicts döner.
    """
    init_db()
    conn = None
    try:
        conn = get_connection()
        with conn:
            cursor = conn.execute("""
                SELECT 
                    id, timestamp, kullanici, rol, email, modul, menu, sekme,
                    islem_tipi, saha, etkilenen_alan, eski_deger, yeni_deger, detay
                FROM audit_logs 
                ORDER BY timestamp DESC, id DESC 
                LIMIT ?
            """, (limit,))
            rows = cursor.fetchall()
            return [dict(row) for row in rows]
    except Exception as e:
        logger.error(f"Audit log yükleme hatası: {e}")
        # Hata durumunda legacy JSON'a fallback yap
        if os.path.exists(LEGACY_JSON_FILE):
            try:
                with open(LEGACY_JSON_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as je:
                logger.warning(f"Legacy JSON fallback okuma hatası: {je}")
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def log_activity(
    modul: str,
    menu: str,
    sekme: str,
    islem_tipi: str,
    detay: str,
    saha: str = "-",
    etkilenen_alan: str = "-",
    eski_deger: str = "-",
    yeni_deger: str = "-",
    custom_user: str = None
):
    """
    Sistemde yapılan herhangi bir veri ekleme, silme, güncelleme veya ayar değişikliğini
    ACID garantili SQLite veritabanına ve eşzamanlı korumalı olarak işler.
    Çakışmasız UUID tabanlı benzersiz ID üretir.
    """
    init_db()
    try:
        name, role, email = get_current_user_info()
        if custom_user:
            name = custom_user

        now = datetime.datetime.now()
        now_str = now.strftime("%Y-%m-%d %H:%M:%S")
        # Benzersiz ve çakışmasız ID üretimi (Tarih + 12 haneli Hex UUID)
        log_id = f"LOG-{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:12].upper()}"

        with _db_lock:
            conn = None
            try:
                conn = get_connection()
                with conn:
                    conn.execute("""
                        INSERT INTO audit_logs (
                            id, timestamp, kullanici, rol, email, modul, menu, sekme,
                            islem_tipi, saha, etkilenen_alan, eski_deger, yeni_deger, detay
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        log_id,
                        now_str,
                        name,
                        role,
                        email,
                        modul,
                        menu,
                        sekme,
                        islem_tipi,
                        saha if saha else "-",
                        etkilenen_alan if etkilenen_alan else "-",
                        str(eski_deger) if eski_deger is not None else "-",
                        str(yeni_deger) if yeni_deger is not None else "-",
                        detay
                    ))
                    conn.commit()
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass

        # Ekstra Güvenlik: Harici araçlar ve entegrasyonlar için JSON yedeğini periyodik olarak canlı tut.
        # (Her kayıtta 2000 satırlık dosya yeniden yazılmaz; en fazla 5 dakikada bir senkronize edilir.)
        try:
            global _last_legacy_sync
            now = time.time()
            if now - _last_legacy_sync >= _LEGACY_SYNC_INTERVAL_SEC:
                _sync_legacy_json()
                _last_legacy_sync = now
        except Exception as se:
            logger.warning(f"Legacy JSON senkronizasyon çağrısı başarısız: {se}")

        return True
    except Exception as e:
        logger.error(f"Log kaydı hatası: {e}")
        return False


def _sync_legacy_json():
    """Geriye dönük uyumluluk için en güncel logları audit_logs.json dosyasına senkronize eder."""
    try:
        logs = load_audit_logs(limit=2000)
        temp_file = f"{LEGACY_JSON_FILE}.tmp"
        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(logs, f, ensure_ascii=False, indent=4)
        os.replace(temp_file, LEGACY_JSON_FILE)
    except Exception as e:
        logger.warning(f"Legacy JSON senkronizasyon yazma hatası: {e}")
