"""
Şalt Sahası & ENH Arıza / Bakım / Duruş Veritabanı (SQLite WAL)
Borusan EnBW Enerji — Santral İşletme & Operasyon Modülü
"""
from __future__ import annotations

import datetime
import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Dict, Generator, List, Optional

import pandas as pd

_DB_LOCK = threading.RLock()
_INITIALIZED_PATHS: set[str] = set()

SUBSTATION_CATEGORIES: List[str] = [
    "Planlı Şalt Bakımı",
    "ENH / Koruma Rölesi Açması",
    "TEİAŞ / Şebeke Kesintisi",
    "ENH Bakım / Bağlantı",
    "Şalt Ekipman Arıza / Değişim",
    "Diğer Şalt Kesintisi",
]

VOLTAGE_LEVELS: List[str] = [
    "154 kV",
    "154 kV / 30 kV",
    "30 kV / OG",
    "Diğer",
]

PLANNED_TYPES: List[str] = [
    "Plansız Arıza / Açma",
    "Planlı Bakım / Çalışma",
]


def get_substation_db_path() -> str:
    try:
        from config.data_paths import oku_ortak
        return str(oku_ortak("substation_outages.db"))
    except Exception:
        return os.path.join("data", "ortak", "substation_outages.db")


@contextmanager
def _conn_ctx(db_path: Optional[str] = None) -> Generator[sqlite3.Connection, None, None]:
    path = db_path or get_substation_db_path()
    os.makedirs(os.path.dirname(path) or "data/ortak", exist_ok=True)
    conn = sqlite3.connect(path, timeout=20.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=8000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_substation_db(db_path: Optional[str] = None) -> str:
    path = db_path or get_substation_db_path()
    with _DB_LOCK:
        if path in _INITIALIZED_PATHS and os.path.exists(path):
            return path
        with _conn_ctx(path) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS substation_outages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plant_id TEXT NOT NULL,
                    voltage_level TEXT DEFAULT '154 kV',
                    event_category TEXT DEFAULT 'Diğer Şalt Kesintisi',
                    planned_type TEXT DEFAULT 'Plansız Arıza / Açma',
                    status TEXT DEFAULT 'Tamamlandı',
                    start_ts TEXT NOT NULL,
                    end_ts TEXT,
                    is_ongoing INTEGER DEFAULT 0,
                    duration_hours REAL DEFAULT 0.0,
                    description TEXT DEFAULT '',
                    action_taken TEXT DEFAULT '',
                    source TEXT DEFAULT 'Manuel',
                    islem_kaydi_id TEXT DEFAULT '',
                    created_by TEXT DEFAULT '',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_sub_out_plant ON substation_outages(plant_id);
                CREATE INDEX IF NOT EXISTS idx_sub_out_start ON substation_outages(start_ts);
                CREATE TABLE IF NOT EXISTS substation_alert_dismissals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alert_key TEXT UNIQUE NOT NULL,
                    plant_id TEXT NOT NULL,
                    start_ts TEXT NOT NULL,
                    end_ts TEXT NOT NULL,
                    dismissed_by TEXT DEFAULT '',
                    reason TEXT DEFAULT '',
                    dismissed_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_sub_alert_dis_plant ON substation_alert_dismissals(plant_id);
                """
            )
        _INITIALIZED_PATHS.add(path)
    return path


def _ensure_dismissals_table(conn) -> None:
    """Uzun çalışan Streamlit sürecinde eski DB'de tablo yoksa oluşturur."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS substation_alert_dismissals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alert_key TEXT UNIQUE NOT NULL,
            plant_id TEXT NOT NULL,
            start_ts TEXT NOT NULL,
            end_ts TEXT NOT NULL,
            dismissed_by TEXT DEFAULT '',
            reason TEXT DEFAULT '',
            dismissed_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sub_alert_dis_plant ON substation_alert_dismissals(plant_id);"
    )


def make_substation_alert_key(plant_id: str, start_ts: str, end_ts: str) -> str:
    """Uyarı için deterministik anahtar üretir (dakika çözünürlüğü)."""
    s = pd.Timestamp(start_ts).strftime("%Y-%m-%d %H:%M")
    e = pd.Timestamp(end_ts).strftime("%Y-%m-%d %H:%M")
    return f"{str(plant_id).strip()}|{s}|{e}"


_DISMISSAL_COLS = [
    "id", "alert_key", "plant_id", "start_ts", "end_ts",
    "dismissed_by", "reason", "dismissed_at",
]


def list_dismissed_substation_alerts(
    plant_id: Optional[str] = None, db_path: Optional[str] = None
) -> pd.DataFrame:
    path = init_substation_db(db_path)
    with _conn_ctx(path) as conn:
        _ensure_dismissals_table(conn)
        if plant_id:
            rows = conn.execute(
                "SELECT * FROM substation_alert_dismissals WHERE plant_id = ? ORDER BY dismissed_at DESC, id DESC",
                (str(plant_id),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM substation_alert_dismissals ORDER BY dismissed_at DESC, id DESC"
            ).fetchall()
    if not rows:
        return pd.DataFrame(columns=_DISMISSAL_COLS)
    return pd.DataFrame([dict(r) for r in rows])


def dismiss_substation_alert(
    plant_id: str,
    start_ts: str,
    end_ts: str,
    dismissed_by: str = "",
    reason: str = "",
    db_path: Optional[str] = None,
) -> str:
    """Uyarıyı kalıcı olarak kapatır (yoksayar). Idempotent: INSERT OR REPLACE."""
    path = init_substation_db(db_path)
    alert_key = make_substation_alert_key(plant_id, start_ts, end_ts)
    s_norm = pd.Timestamp(start_ts).strftime("%Y-%m-%d %H:%M:%S")
    e_norm = pd.Timestamp(end_ts).strftime("%Y-%m-%d %H:%M:%S")
    with _conn_ctx(path) as conn:
        _ensure_dismissals_table(conn)
        conn.execute(
            """
            INSERT OR REPLACE INTO substation_alert_dismissals
                (alert_key, plant_id, start_ts, end_ts, dismissed_by, reason)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                alert_key,
                str(plant_id).strip(),
                s_norm,
                e_norm,
                str(dismissed_by or "").strip(),
                str(reason or "").strip(),
            ),
        )
    return alert_key


def restore_dismissed_substation_alert(alert_key: str, db_path: Optional[str] = None) -> bool:
    """Kapatılmış uyarıyı geri alır (listeye döner)."""
    path = init_substation_db(db_path)
    with _conn_ctx(path) as conn:
        _ensure_dismissals_table(conn)
        cur = conn.execute(
            "DELETE FROM substation_alert_dismissals WHERE alert_key = ?",
            (str(alert_key).strip(),),
        )
        return cur.rowcount > 0


def classify_substation_event(description: str) -> tuple[str, str, str]:
    """Açıklamadan (event_category, planned_type, voltage_level) otomatik sınıflandırır."""
    txt = str(description or "").upper()
    # Gerilim seviyesi
    if "154" in txt and ("30" in txt or "OG" in txt):
        voltage = "154 kV / 30 kV"
    elif "OG" in txt or "30 KV" in txt or "FİDER" in txt or "FIDER" in txt:
        voltage = "30 kV / OG"
    else:
        voltage = "154 kV"

    # Kategori & Planlı/Plansız
    _equip_keys = ("KABLO BAŞLIĞ", "KABLO BASLIG", "AKIM TRAFO", "KESİCİ", "KESICI", "İZOLATÖR", "IZOLATOR", "HYDRAN")
    if "ŞALT BAKIM" in txt or "SALT BAKIM" in txt:
        return "Planlı Şalt Bakımı", "Planlı Bakım / Çalışma", voltage
    if any(k in txt for k in ("MESAFE KOR", "RÖLE", "ROLE", "AÇMA", "ACMA", "AÇTI", "ACTI", "FİBER", "FIBER", "PATLADI")):
        if any(k in txt for k in _equip_keys):
            return "Şalt Ekipman Arıza / Değişim", "Plansız Arıza / Açma", voltage
        return "ENH / Koruma Rölesi Açması", "Plansız Arıza / Açma", voltage
    # TEİAŞ/AKÇALAR/TM ÇALIŞMA kontrolü genel ARIZA kelimesinden ÖNCE gelir:
    # "TEİAŞ ENH ... ARIZA" gibi metinler yanlışlıkla koruma rölesi dalına düşmez.
    if any(k in txt for k in ("TEİAŞ", "TEIAS", "AKÇALAR", "AKCALAR", "TM ÇALIŞMA", "TM CALISMA")):
        return "TEİAŞ / Şebeke Kesintisi", "Planlı Bakım / Çalışma", voltage
    if "ARIZA" in txt:
        if any(k in txt for k in _equip_keys):
            return "Şalt Ekipman Arıza / Değişim", "Plansız Arıza / Açma", voltage
        return "ENH / Koruma Rölesi Açması", "Plansız Arıza / Açma", voltage
    if any(k in txt for k in ("AKIM TRAFO", "İZOLATÖR", "IZOLATOR", "HYDRAN", "DEĞİŞİM", "DEGISIM", "MONTAJ", "KABLO BAŞLIĞ")):
        is_plan = "Planlı Bakım / Çalışma" if any(k in txt for k in ("MONTAJ", "DEĞİŞİM", "DEGISIM")) else "Plansız Arıza / Açma"
        return "Şalt Ekipman Arıza / Değişim", is_plan, voltage
    if any(k in txt for k in ("ENH BAKIM", "ENH", "İRTİBAT", "IRTIBAT", "BAĞLANMA", "BAGLANMA", "İKAZ TOPU", "IKAZ TOPU")):
        return "ENH Bakım / Bağlantı", "Planlı Bakım / Çalışma", voltage
    return "Diğer Şalt Kesintisi", "Plansız Arıza / Açma", voltage


def list_substation_outages(plant_id: Optional[str] = None, db_path: Optional[str] = None) -> pd.DataFrame:
    path = init_substation_db(db_path)
    with _conn_ctx(path) as conn:
        if plant_id:
            rows = conn.execute(
                "SELECT * FROM substation_outages WHERE plant_id = ? ORDER BY start_ts DESC, id DESC",
                (str(plant_id),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM substation_outages ORDER BY start_ts DESC, id DESC"
            ).fetchall()
    if not rows:
        return pd.DataFrame(
            columns=[
                "id", "plant_id", "voltage_level", "event_category", "planned_type",
                "status", "start_ts", "end_ts", "is_ongoing", "duration_hours",
                "description", "action_taken", "source", "islem_kaydi_id", "created_by",
                "created_at", "updated_at",
            ]
        )
    return pd.DataFrame([dict(r) for r in rows])


def get_substation_outage(record_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    path = init_substation_db(db_path)
    with _conn_ctx(path) as conn:
        row = conn.execute("SELECT * FROM substation_outages WHERE id = ?", (int(record_id),)).fetchone()
    return dict(row) if row else None


def upsert_substation_outage(record: Dict[str, Any], db_path: Optional[str] = None) -> int:
    path = init_substation_db(db_path)
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rec_id = record.get("id")
    is_ongoing = 1 if bool(record.get("is_ongoing")) else 0
    end_ts = None if is_ongoing else record.get("end_ts")

    # Süre otomatik hesapla; bitmemiş (is_ongoing=False) kayıtta end < start reddedilir.
    dur_h = float(record.get("duration_hours") or 0.0)
    s_dt = pd.to_datetime(record.get("start_ts"), errors="coerce")
    e_dt = pd.Timestamp(datetime.datetime.now()) if is_ongoing else pd.to_datetime(end_ts, errors="coerce")
    if (not is_ongoing) and pd.notna(s_dt) and pd.notna(e_dt) and e_dt < s_dt:
        raise ValueError("Bitiş zamanı başlangıç zamanından önce olamaz.")
    try:
        if pd.notna(s_dt) and pd.notna(e_dt) and e_dt >= s_dt:
            dur_h = round((e_dt - s_dt).total_seconds() / 3600.0, 2)
    except Exception:
        pass

    payload = (
        str(record["plant_id"]).strip(),
        str(record.get("voltage_level") or "154 kV").strip(),
        str(record.get("event_category") or "Diğer Şalt Kesintisi").strip(),
        str(record.get("planned_type") or "Plansız Arıza / Açma").strip(),
        str(record.get("status") or ("Aktif" if is_ongoing else "Tamamlandı")).strip(),
        str(record["start_ts"]).strip(),
        str(end_ts).strip() if end_ts else None,
        is_ongoing,
        dur_h,
        str(record.get("description") or "").strip(),
        str(record.get("action_taken") or "").strip(),
        str(record.get("source") or "Manuel").strip(),
        str(record.get("islem_kaydi_id") or "").strip(),
        str(record.get("created_by") or "").strip(),
        now_iso,
    )

    with _conn_ctx(path) as conn:
        if rec_id is not None and str(rec_id).strip() != "":
            conn.execute(
                """
                UPDATE substation_outages
                SET plant_id=?, voltage_level=?, event_category=?, planned_type=?, status=?,
                    start_ts=?, end_ts=?, is_ongoing=?, duration_hours=?, description=?,
                    action_taken=?, source=?, islem_kaydi_id=?, created_by=?, updated_at=?
                WHERE id=?
                """,
                payload + (int(rec_id),),
            )
            return int(rec_id)
        cur = conn.execute(
            """
            INSERT INTO substation_outages (
                plant_id, voltage_level, event_category, planned_type, status,
                start_ts, end_ts, is_ongoing, duration_hours, description,
                action_taken, source, islem_kaydi_id, created_by, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            payload,
        )
        return int(cur.lastrowid)


def delete_substation_outage(record_id: int, db_path: Optional[str] = None) -> bool:
    path = init_substation_db(db_path)
    with _conn_ctx(path) as conn:
        cur = conn.execute("DELETE FROM substation_outages WHERE id = ?", (int(record_id),))
        return cur.rowcount > 0
