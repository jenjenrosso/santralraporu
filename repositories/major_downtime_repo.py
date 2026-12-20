"""
Majör Komponent Duruşları SQLite (WAL) Veri Erişim Katmanı.
Borusan EnBW Enerji — Santral İşletme & Raporlama Platformu

Ham event.parquet dosyalarına dokunmadan tüm majör komponent duruşlarını
ACID garantili tek bir merkezi veritabanında (data/ortak/major_downtimes.db) saklar.
"""
from __future__ import annotations

import datetime
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

try:
    from config.data_paths import oku_ortak as _dp_ortak
    MAJOR_DB_PATH = Path(str(_dp_ortak("major_downtimes.db")))
except Exception:
    MAJOR_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "ortak" / "major_downtimes.db"

_DB_LOCK = threading.Lock()
_SCHEMA_READY = False


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    target = Path(db_path) if db_path else MAJOR_DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_major_downtime_db(db_path: Optional[Path] = None) -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY and db_path is None:
        return
    with _DB_LOCK:
        if _SCHEMA_READY and db_path is None:
            return
        with get_connection(db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS major_downtimes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plant_id TEXT NOT NULL,
                    turbine TEXT NOT NULL,
                    component TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'Majör Komponent Hasarı',
                    damage_reason TEXT NOT NULL,
                    start_ts TEXT NOT NULL,
                    end_ts TEXT,
                    is_ongoing INTEGER NOT NULL DEFAULT 0,
                    event_type TEXT NOT NULL DEFAULT 'Tam Duruş',
                    action_type TEXT NOT NULL DEFAULT 'Komponent Değişimi',
                    power_limit_kw REAL,
                    manual_lost_kwh REAL,
                    computed_lost_kwh REAL DEFAULT 0.0,
                    loss_source TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'Aktif',
                    created_by TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    updated_by TEXT DEFAULT ''
                );
                """
            )
            # Mevcut veritabanları için geriye dönük güvenli sütun göçü
            existing_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(major_downtimes)").fetchall()
            }
            if "event_type" not in existing_cols:
                conn.execute(
                    "ALTER TABLE major_downtimes ADD COLUMN event_type TEXT NOT NULL DEFAULT 'Tam Duruş'"
                )
            if "power_limit_kw" not in existing_cols:
                conn.execute("ALTER TABLE major_downtimes ADD COLUMN power_limit_kw REAL")
            if "action_type" not in existing_cols:
                conn.execute(
                    "ALTER TABLE major_downtimes ADD COLUMN action_type TEXT NOT NULL DEFAULT 'Komponent Değişimi'"
                )
            if "updated_by" not in existing_cols:
                conn.execute(
                    "ALTER TABLE major_downtimes ADD COLUMN updated_by TEXT DEFAULT ''"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_major_plant_turb ON major_downtimes(plant_id, turbine, status);"
            )
            conn.commit()
        if db_path is None:
            _SCHEMA_READY = True


def list_major_downtimes(
    plant_id: Optional[str] = None,
    include_archived: bool = False,
    db_path: Optional[Path] = None,
) -> pd.DataFrame:
    init_major_downtime_db(db_path)
    clauses: List[str] = []
    params: List[Any] = []
    if plant_id and plant_id != "Tümü":
        clauses.append("plant_id = ?")
        params.append(plant_id)
    if not include_archived:
        clauses.append("status != 'Arşiv'")

    sql = "SELECT * FROM major_downtimes"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY is_ongoing DESC, start_ts DESC, id DESC"

    with get_connection(db_path) as conn:
        df = pd.read_sql_query(sql, conn, params=params)
    return df


def get_major_downtime(record_id: int, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    init_major_downtime_db(db_path)
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM major_downtimes WHERE id = ?", (int(record_id),)).fetchone()
    return dict(row) if row is not None else None


def upsert_major_downtime(
    payload: Dict[str, Any],
    db_path: Optional[Path] = None,
    preserve_audit: bool = False,
) -> int:
    """Majör duruş kaydı ekler/günceller (geriye dönük uyumlu).

    INSERT: `created_by`, `created_at = now_iso`, `updated_at = now_iso`, `updated_by = ''`.
    UPDATE (`preserve_audit=False`): `created_by`/`created_at` korunur;
        `updated_at = now_iso`, `updated_by = payload["updated_by"]` yazılır.
    UPDATE (`preserve_audit=True`): `updated_at`/`updated_by` alanlarına DOKUNULMAZ
        (sistemin arka plan MWh yenilemesi insan düzenleme izini ezmesin).
    """
    init_major_downtime_db(db_path)
    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    rec_id = payload.get("id")
    is_ongoing = 1 if payload.get("is_ongoing") else 0
    end_ts = None if is_ongoing else (payload.get("end_ts") or None)
    status = str(payload.get("status") or ("Aktif" if is_ongoing else "Tamamlandı")).strip()
    event_type = str(payload.get("event_type") or "Tam Duruş").strip()
    default_action = "Kısıtlı İşletme (Derate)" if event_type != "Tam Duruş" else "Komponent Değişimi"
    action_type = str(payload.get("action_type") or default_action).strip()

    power_limit_kw = payload.get("power_limit_kw")
    if event_type == "Tam Duruş":
        power_limit_kw = None
    elif power_limit_kw is not None and str(power_limit_kw).strip() != "":
        try:
            power_limit_kw = float(power_limit_kw)
        except (TypeError, ValueError):
            power_limit_kw = None
    else:
        power_limit_kw = None

    manual_lost = payload.get("manual_lost_kwh")
    if manual_lost is not None and str(manual_lost).strip() != "":
        try:
            manual_lost = float(manual_lost)
        except (TypeError, ValueError):
            manual_lost = None
    else:
        manual_lost = None

    try:
        computed_lost = float(payload.get("computed_lost_kwh") or 0.0)
    except (TypeError, ValueError):
        computed_lost = 0.0

    with _DB_LOCK:
        with get_connection(db_path) as conn:
            if rec_id:
                _base_vals = (
                    str(payload["plant_id"]).strip(),
                    str(payload["turbine"]).strip(),
                    str(payload["component"]).strip(),
                    str(payload.get("category") or "Majör Komponent Hasarı").strip(),
                    str(payload.get("damage_reason") or "").strip(),
                    str(payload["start_ts"]).strip(),
                    str(end_ts).strip() if end_ts else None,
                    is_ongoing,
                    event_type,
                    action_type,
                    power_limit_kw,
                    manual_lost,
                    computed_lost,
                    str(payload.get("loss_source") or "").strip(),
                    str(payload.get("notes") or "").strip(),
                    status,
                )
                if preserve_audit:
                    cur = conn.execute(
                        """
                        UPDATE major_downtimes
                           SET plant_id = ?,
                               turbine = ?,
                               component = ?,
                               category = ?,
                               damage_reason = ?,
                               start_ts = ?,
                               end_ts = ?,
                               is_ongoing = ?,
                               event_type = ?,
                               action_type = ?,
                               power_limit_kw = ?,
                               manual_lost_kwh = ?,
                               computed_lost_kwh = ?,
                               loss_source = ?,
                               notes = ?,
                               status = ?
                         WHERE id = ?
                        """,
                        (*_base_vals, int(rec_id)),
                    )
                else:
                    cur = conn.execute(
                        """
                        UPDATE major_downtimes
                           SET plant_id = ?,
                               turbine = ?,
                               component = ?,
                               category = ?,
                               damage_reason = ?,
                               start_ts = ?,
                               end_ts = ?,
                               is_ongoing = ?,
                               event_type = ?,
                               action_type = ?,
                               power_limit_kw = ?,
                               manual_lost_kwh = ?,
                               computed_lost_kwh = ?,
                               loss_source = ?,
                               notes = ?,
                               status = ?,
                               updated_at = ?,
                               updated_by = ?
                         WHERE id = ?
                        """,
                        (
                            *_base_vals,
                            now_iso,
                            str(payload.get("updated_by") or "").strip(),
                            int(rec_id),
                        ),
                    )
                if cur.rowcount == 0:
                    # Sessizce rec_id döndürme: çağıran taraf başarı sanmasın.
                    raise ValueError(f"Majör duruş kaydı bulunamadı: id={rec_id}")
                conn.commit()
                return int(rec_id)
            else:
                cur = conn.execute(
                    """
                    INSERT INTO major_downtimes (
                        plant_id, turbine, component, category, damage_reason,
                        start_ts, end_ts, is_ongoing, event_type, action_type, power_limit_kw,
                        manual_lost_kwh, computed_lost_kwh,
                        loss_source, notes, status, created_by, created_at, updated_at, updated_by
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(payload["plant_id"]).strip(),
                        str(payload["turbine"]).strip(),
                        str(payload["component"]).strip(),
                        str(payload.get("category") or "Majör Komponent Hasarı").strip(),
                        str(payload.get("damage_reason") or "").strip(),
                        str(payload["start_ts"]).strip(),
                        str(end_ts).strip() if end_ts else None,
                        is_ongoing,
                        event_type,
                        action_type,
                        power_limit_kw,
                        manual_lost,
                        computed_lost,
                        str(payload.get("loss_source") or "").strip(),
                        str(payload.get("notes") or "").strip(),
                        status,
                        str(payload.get("created_by") or "").strip(),
                        now_iso,
                        now_iso,
                        "",
                    ),
                )
                conn.commit()
                return int(cur.lastrowid)


def delete_major_downtime(record_id: int, db_path: Optional[Path] = None) -> bool:
    init_major_downtime_db(db_path)
    with _DB_LOCK:
        with get_connection(db_path) as conn:
            cur = conn.execute("DELETE FROM major_downtimes WHERE id = ?", (int(record_id),))
            conn.commit()
            return cur.rowcount > 0
