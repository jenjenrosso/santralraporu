import os
import json
import sqlite3
import threading
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

try:
    from config.data_paths import oku_ortak as _dp_ortak
    DATA_DIR = str(_dp_ortak(""))
    MANUAL_ANOMALIES_FILE = str(_dp_ortak('manual_anomalies.json'))
    ANOMALIES_DB_FILE = str(_dp_ortak('manual_anomalies.db'))
except Exception:
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data')
    MANUAL_ANOMALIES_FILE = os.path.join(DATA_DIR, 'manual_anomalies.json')
    ANOMALIES_DB_FILE = os.path.join(DATA_DIR, 'manual_anomalies.db')

_lock = threading.RLock()
_initialized = False

def _get_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(ANOMALIES_DB_FILE, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn

def _init_db():
    global _initialized
    if _initialized:
        return
    with _lock:
        if _initialized:
            return
        try:
            with _get_db() as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS manual_anomalies (
                        id TEXT PRIMARY KEY,
                        plant TEXT NOT NULL,
                        turbine TEXT NOT NULL,
                        category TEXT NOT NULL,
                        diagnosis TEXT,
                        action TEXT,
                        impact_mwh REAL DEFAULT 0.0,
                        deviation_desc TEXT,
                        severity TEXT DEFAULT 'Yüksek',
                        detection_type TEXT DEFAULT 'Manuel Tespit',
                        detection_method TEXT DEFAULT '👤 Manuel (Mühendis İncelemesi)',
                        detection_timestamp TEXT,
                        detected_by TEXT,
                        notes TEXT,
                        created_at TEXT
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_man_plant ON manual_anomalies(plant);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_man_turb ON manual_anomalies(turbine);")

                cur = conn.execute("SELECT COUNT(*) as cnt FROM manual_anomalies")
                if cur.fetchone()["cnt"] == 0 and os.path.exists(MANUAL_ANOMALIES_FILE):
                    try:
                        with open(MANUAL_ANOMALIES_FILE, "r", encoding="utf-8") as f:
                            data = json.load(f)
                        if isinstance(data, list):
                            for rec in data:
                                conn.execute("""
                                    INSERT OR IGNORE INTO manual_anomalies (
                                        id, plant, turbine, category, diagnosis, action,
                                        impact_mwh, deviation_desc, severity, detection_type,
                                        detection_method, detection_timestamp, detected_by, notes, created_at
                                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """, (
                                    rec.get("id"),
                                    rec.get("plant", ""),
                                    rec.get("turbine", ""),
                                    rec.get("category", "Manuel Tespit"),
                                    rec.get("diagnosis", ""),
                                    rec.get("action", ""),
                                    float(rec.get("impact_mwh", 0.0) or 0.0),
                                    rec.get("deviation_desc", ""),
                                    rec.get("severity", "Yüksek"),
                                    rec.get("detection_type", "Manuel Tespit"),
                                    rec.get("detection_method", "👤 Manuel (Mühendis İncelemesi)"),
                                    rec.get("detection_timestamp", ""),
                                    rec.get("detected_by", "Mühendis"),
                                    rec.get("notes", ""),
                                    rec.get("created_at", "")
                                ))
                    except Exception as ex_mig:
                        logger.warning("Manual anomalies migration note: %s", ex_mig)
            _initialized = True
        except Exception as e:
            logger.error("manual_anomalies DB init error: %s", e)

def _sync_to_json_atomic(all_records):
    """Geriye dönük uyumluluk için JSON dosyasını atomik (.tmp + os.replace) günceller."""
    tmp_file = MANUAL_ANOMALIES_FILE + f".tmp_{os.getpid()}"
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(all_records, f, ensure_ascii=False, indent=4)
        if os.path.exists(MANUAL_ANOMALIES_FILE):
            os.replace(tmp_file, MANUAL_ANOMALIES_FILE)
        else:
            os.rename(tmp_file, MANUAL_ANOMALIES_FILE)
    except Exception as ex:
        logger.warning("manual_anomalies JSON sync error: %s", ex)
        if os.path.exists(tmp_file):
            try:
                os.remove(tmp_file)
            except OSError as ex_rm:
                logger.debug("Geçici dosya silme atlandı (%s): %s", tmp_file, ex_rm)

def load_manual_anomalies(plant=None):
    """Kayıtlı manuel anomalileri SQLite WAL deposundan yükler; opsiyonel santral filtresi uygular."""
    _init_db()
    with _lock:
        try:
            with _get_db() as conn:
                if plant and plant != "Tümü":
                    cur = conn.execute("SELECT * FROM manual_anomalies WHERE plant = ? ORDER BY created_at DESC", (plant,))
                else:
                    cur = conn.execute("SELECT * FROM manual_anomalies ORDER BY created_at DESC")
                rows = cur.fetchall()
                results = []
                for r in rows:
                    results.append({k: r[k] for k in r.keys()})
                return results
        except Exception as e:
            logger.error("load_manual_anomalies SQLite error: %s", e)
            if os.path.exists(MANUAL_ANOMALIES_FILE):
                try:
                    with open(MANUAL_ANOMALIES_FILE, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                        if isinstance(data, list):
                            if plant and plant != "Tümü":
                                return [a for a in data if a.get('plant') == plant]
                            return data
                except (OSError, json.JSONDecodeError) as ex_j:
                    logger.warning("Legacy JSON fallback okuma uyarısı: %s", ex_j)
            return []

def _next_manual_anomaly_id(all_anomalies, now_dt=None) -> str:
    """Gün içi mevcut en yüksek `MAN-YYYYMMDD-NNN` sıra numarasının +1'ini üretir.

    Kayıt sayımına dayanmadığı için aradan bir kayıt silindiğinde mevcut bir
    ID'yi yeniden üretip `INSERT` ile ezmez.
    """
    now_dt = now_dt or datetime.now()
    prefix = f"MAN-{now_dt.strftime('%Y%m%d')}-"
    max_seq = 0
    for a in all_anomalies or []:
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id") or "")
        if not aid.startswith(prefix):
            continue
        tail = aid[len(prefix):]
        seq_part = tail.split("-", 1)[0]
        if seq_part.isdigit():
            max_seq = max(max_seq, int(seq_part))
    return f"{prefix}{max_seq + 1:03d}"


def save_manual_anomaly(
    plant: str,
    turbine: str,
    category: str,
    diagnosis: str,
    action: str,
    impact_mwh: float = 0.0,
    deviation_desc: str = "",
    severity: str = "Yüksek",
    detection_timestamp: str = None,
    detected_by: str = "Mühendis",
    notes: str = ""
):
    """Yeni bir manuel anomali kaydı oluşturur, SQLite WAL tablosuna ve atomik JSON'a kaydeder.

    SQLite yazımı başarısız olursa sahte başarı döndürmez; `None` döner.
    """
    _init_db()
    with _lock:
        all_anomalies = load_manual_anomalies()
        new_id = _next_manual_anomaly_id(all_anomalies)

        if not detection_timestamp:
            detection_timestamp = datetime.now().strftime("%d.%m.%Y %H:%M:%S")

        created_at = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        
        rec = {
            "id": new_id,
            "plant": plant,
            "turbine": turbine.strip(),
            "category": category,
            "diagnosis": diagnosis.strip(),
            "action": action.strip(),
            "impact_mwh": float(impact_mwh or 0.0),
            "deviation_desc": deviation_desc.strip(),
            "severity": severity,
            "detection_type": "Manuel Tespit",
            "detection_method": "👤 Manuel (Mühendis İncelemesi)",
            "detection_timestamp": detection_timestamp,
            "detected_by": detected_by,
            "notes": notes.strip(),
            "created_at": created_at
        }
        
        try:
            with _get_db() as conn:
                conn.execute("""
                    INSERT INTO manual_anomalies (
                        id, plant, turbine, category, diagnosis, action,
                        impact_mwh, deviation_desc, severity, detection_type,
                        detection_method, detection_timestamp, detected_by, notes, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    rec["id"], rec["plant"], rec["turbine"], rec["category"],
                    rec["diagnosis"], rec["action"], rec["impact_mwh"],
                    rec["deviation_desc"], rec["severity"], rec["detection_type"],
                    rec["detection_method"], rec["detection_timestamp"],
                    rec["detected_by"], rec["notes"], rec["created_at"]
                ))
        except Exception as e:
            logger.error("save_manual_anomaly SQLite write error: %s", e)
            return None

        full_list = load_manual_anomalies()
        _sync_to_json_atomic(full_list)
        return rec

def delete_manual_anomaly(anomaly_id: str) -> bool:
    """Belirtilen ID'ye sahip manuel anomali kaydını SQLite ve JSON'dan siler.

    Dönüş: gerçekten bir satır silindiyse `True`; kayıt yoksa veya SQLite
    hatası oluşursa `False`.
    """
    _init_db()
    with _lock:
        try:
            with _get_db() as conn:
                cur = conn.execute("DELETE FROM manual_anomalies WHERE id = ?", (anomaly_id,))
                deleted = bool(cur.rowcount is not None and cur.rowcount > 0)
        except Exception as e:
            logger.error("delete_manual_anomaly SQLite error: %s", e)
            return False

        if deleted:
            full_list = load_manual_anomalies()
            _sync_to_json_atomic(full_list)
        return deleted

