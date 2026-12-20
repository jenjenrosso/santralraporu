# -*- coding: utf-8 -*-
"""
Etiketsiz YAT / Kısıntı Uyarı Kapatma (Dismiss / Restore) Deposu
==================================================================
SQLite tabanlı (`data/ortak/curtailment_alerts.db`):
  - Operatör tarafından "YAT / Kısıntı Değil (Kapat)" olarak işaretlenen
    şüpheli aralıkları kalıcı saklar.
  - Gerekirse "Geri Al" ile listeden çıkarılır (DELETE).
  - Tüm fonksiyonlar testler için opsiyonel `db_path` alır; canlı `data/` dışı
    izole `tmp_path` testlerine %100 uyumludur.
"""
from __future__ import annotations

from contextlib import contextmanager
import os
import sqlite3
from typing import Optional

import pandas as pd


DB_FILENAME = "curtailment_alerts.db"
_INITIALIZED_PATHS: set[str] = set()

_DISMISSAL_COLS = [
    "id",
    "alert_key",
    "plant_id",
    "start_ts",
    "end_ts",
    "source_type",
    "dismissed_by",
    "reason",
    "dismissed_at",
]


def resolve_curtailment_alert_db_path(db_path: Optional[str] = None) -> str:
    if db_path:
        return str(db_path)
    try:
        from config.data_paths import oku_ortak

        return str(oku_ortak(DB_FILENAME))
    except Exception:
        return os.path.join("data", "ortak", DB_FILENAME)


def _connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA synchronous=NORMAL;")
    except sqlite3.OperationalError:
        pass
    return conn


@contextmanager
def _conn_ctx(path: str):
    conn = _connect(path)
    try:
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _ensure_dismissals_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS curtailment_alert_dismissals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alert_key TEXT UNIQUE NOT NULL,
            plant_id TEXT NOT NULL,
            start_ts TEXT NOT NULL,
            end_ts TEXT NOT NULL,
            source_type TEXT DEFAULT '',
            dismissed_by TEXT DEFAULT '',
            reason TEXT DEFAULT '',
            dismissed_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_curt_alert_dis_plant "
        "ON curtailment_alert_dismissals(plant_id);"
    )


def init_curtailment_alert_db(db_path: Optional[str] = None) -> str:
    path = os.path.abspath(resolve_curtailment_alert_db_path(db_path))
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    if path not in _INITIALIZED_PATHS or not os.path.exists(path):
        with _conn_ctx(path) as conn:
            _ensure_dismissals_table(conn)
        _INITIALIZED_PATHS.add(path)
    return path


def make_curtailment_alert_key(plant_id: str, start_ts: object, end_ts: object) -> str:
    """Uyarı için deterministik anahtar üretir (dakika çözünürlüğü)."""
    s = pd.Timestamp(start_ts).strftime("%Y-%m-%d %H:%M")
    e = pd.Timestamp(end_ts).strftime("%Y-%m-%d %H:%M")
    return f"{str(plant_id).strip()}|{s}|{e}"


def list_dismissed_curtailment_alerts(
    plant_id: Optional[str] = None,
    db_path: Optional[str] = None,
) -> pd.DataFrame:
    path = init_curtailment_alert_db(db_path)
    with _conn_ctx(path) as conn:
        _ensure_dismissals_table(conn)
        if plant_id:
            rows = conn.execute(
                "SELECT * FROM curtailment_alert_dismissals "
                "WHERE plant_id = ? ORDER BY dismissed_at DESC, id DESC",
                (str(plant_id).strip(),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM curtailment_alert_dismissals "
                "ORDER BY dismissed_at DESC, id DESC"
            ).fetchall()
    if not rows:
        return pd.DataFrame(columns=_DISMISSAL_COLS)
    return pd.DataFrame([dict(r) for r in rows])


def dismiss_curtailment_alert(
    plant_id: str,
    start_ts: object,
    end_ts: object,
    source_type: str = "",
    dismissed_by: str = "",
    reason: str = "",
    db_path: Optional[str] = None,
) -> str:
    """Uyarıyı kalıcı olarak kapatır (yoksayar). Idempotent: INSERT OR REPLACE."""
    path = init_curtailment_alert_db(db_path)
    alert_key = make_curtailment_alert_key(plant_id, start_ts, end_ts)
    s_norm = pd.Timestamp(start_ts).strftime("%Y-%m-%d %H:%M:%S")
    e_norm = pd.Timestamp(end_ts).strftime("%Y-%m-%d %H:%M:%S")
    with _conn_ctx(path) as conn:
        _ensure_dismissals_table(conn)
        conn.execute(
            """
            INSERT OR REPLACE INTO curtailment_alert_dismissals
                (alert_key, plant_id, start_ts, end_ts, source_type, dismissed_by, reason)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                alert_key,
                str(plant_id).strip(),
                s_norm,
                e_norm,
                str(source_type or "").strip(),
                str(dismissed_by or "").strip(),
                str(reason or "").strip(),
            ),
        )
    return alert_key


def restore_curtailment_alert(alert_key: str, db_path: Optional[str] = None) -> bool:
    """Kapatılmış YAT/kısıntı uyarısını geri alır (listeye döner)."""
    path = init_curtailment_alert_db(db_path)
    with _conn_ctx(path) as conn:
        _ensure_dismissals_table(conn)
        cur = conn.execute(
            "DELETE FROM curtailment_alert_dismissals WHERE alert_key = ?",
            (str(alert_key).strip(),),
        )
        return cur.rowcount > 0
