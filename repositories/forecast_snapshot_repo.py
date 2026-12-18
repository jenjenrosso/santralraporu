"""
4 Saatlik Sabit Tahmin Anlık Görüntüleri (Snapshots) SQLite WAL Veri Erişim Katmanı.
Borusan EnBW Enerji — Santral İşletme & Tahmin Platformu

Her 4 saatte bir (00:00, 04:00, 08:00, 12:00, 16:00, 20:00) hesaplanan
24 saatlik tahminleri dondurarak (data/ortak/forecast_snapshots.db) saklar;
restart sonrası mükerrer kayıtları UNIQUE kısıtıyla engeller.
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
    SNAPSHOT_DB_PATH = Path(str(_dp_ortak("forecast_snapshots.db")))
except Exception:
    SNAPSHOT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "ortak" / "forecast_snapshots.db"

_DB_LOCK = threading.Lock()
_SCHEMA_READY = False


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    target = Path(db_path) if db_path else SNAPSHOT_DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


_SNAPSHOT_EXTRA_COLUMNS = (
    ("pred_ges_pot_mwh", "REAL DEFAULT NULL"),
    ("pred_ges_export_mwh", "REAL DEFAULT NULL"),
    ("pred_ges_clipped_mwh", "REAL DEFAULT NULL"),
    ("pred_hybrid_mwh", "REAL DEFAULT NULL"),
    ("gti_wm2", "REAL DEFAULT NULL"),
    ("cloud_pct", "REAL DEFAULT NULL"),
    ("temp_c", "REAL DEFAULT NULL"),
    ("ges_pr_used", "REAL DEFAULT NULL"),
    ("model_source", "TEXT DEFAULT 'open_meteo_default'"),
)


def _opt_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        return None if pd.isna(f) else f
    except (TypeError, ValueError):
        return None


def _migrate_snapshot_columns(conn: sqlite3.Connection) -> None:
    existing = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(forecast_snapshots)").fetchall()
    }
    for col_name, col_ddl in _SNAPSHOT_EXTRA_COLUMNS:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE forecast_snapshots ADD COLUMN {col_name} {col_ddl};")


def init_snapshot_db(db_path: Optional[Path] = None) -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY and db_path is None:
        return
    with _DB_LOCK:
        if _SCHEMA_READY and db_path is None:
            return
        with get_connection(db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS snapshot_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_date TEXT NOT NULL,
                    run_slot TEXT NOT NULL,
                    run_ts TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'OK',
                    plants_count INTEGER NOT NULL DEFAULT 0,
                    rows_count INTEGER NOT NULL DEFAULT 0,
                    notes TEXT DEFAULT '',
                    UNIQUE(run_date, run_slot)
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS forecast_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_date TEXT NOT NULL,
                    run_slot TEXT NOT NULL,
                    run_ts TEXT NOT NULL,
                    plant_id TEXT NOT NULL,
                    target_ts TEXT NOT NULL,
                    horizon_hours INTEGER NOT NULL,
                    pred_v2_mwh REAL NOT NULL,
                    pred_v1_mwh REAL NOT NULL,
                    wind_speed_100m REAL,
                    calibrated_wind_ms REAL,
                    icing_risk_pct REAL DEFAULT 0.0,
                    pred_ges_pot_mwh REAL DEFAULT NULL,
                    pred_ges_export_mwh REAL DEFAULT NULL,
                    pred_ges_clipped_mwh REAL DEFAULT NULL,
                    pred_hybrid_mwh REAL DEFAULT NULL,
                    gti_wm2 REAL DEFAULT NULL,
                    cloud_pct REAL DEFAULT NULL,
                    temp_c REAL DEFAULT NULL,
                    ges_pr_used REAL DEFAULT NULL,
                    model_source TEXT DEFAULT 'open_meteo_default',
                    UNIQUE(run_date, run_slot, plant_id, target_ts)
                );
                """
            )
            _migrate_snapshot_columns(conn)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_fs_plant_target ON forecast_snapshots(plant_id, target_ts);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_fs_run_slot ON forecast_snapshots(run_date, run_slot);"
            )
            conn.commit()
        if db_path is None:
            _SCHEMA_READY = True


def has_snapshot_run(
    run_date: str,
    run_slot: str,
    db_path: Optional[Path] = None,
) -> bool:
    init_snapshot_db(db_path)
    with _DB_LOCK, get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT status FROM snapshot_runs WHERE run_date = ? AND run_slot = ? LIMIT 1",
            (str(run_date), str(run_slot)),
        ).fetchone()
    if row is None:
        return False
    return str(row["status"] or "") in ("OK", "PARTIAL")


def save_plant_snapshot_rows(
    run_date: str,
    run_slot: str,
    run_ts: str,
    plant_id: str,
    rows: List[Dict[str, Any]],
    db_path: Optional[Path] = None,
) -> int:
    if not rows:
        return 0
    init_snapshot_db(db_path)
    payload = [
        (
            str(run_date),
            str(run_slot),
            str(run_ts),
            str(plant_id),
            str(r["target_ts"]),
            int(r["horizon_hours"]),
            float(r["pred_v2_mwh"]),
            float(r["pred_v1_mwh"]),
            float(r.get("wind_speed_100m") or 0.0),
            float(r.get("calibrated_wind_ms") or 0.0),
            float(r.get("icing_risk_pct") or 0.0),
            _opt_float(r.get("pred_ges_pot_mwh")),
            _opt_float(r.get("pred_ges_export_mwh")),
            _opt_float(r.get("pred_ges_clipped_mwh")),
            _opt_float(r.get("pred_hybrid_mwh")),
            _opt_float(r.get("gti_wm2")),
            _opt_float(r.get("cloud_pct")),
            _opt_float(r.get("temp_c")),
            _opt_float(r.get("ges_pr_used")),
            str(r.get("model_source") or "open_meteo_default"),
        )
        for r in rows
    ]
    with _DB_LOCK, get_connection(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO forecast_snapshots (
                run_date, run_slot, run_ts, plant_id, target_ts,
                horizon_hours, pred_v2_mwh, pred_v1_mwh,
                wind_speed_100m, calibrated_wind_ms, icing_risk_pct,
                pred_ges_pot_mwh, pred_ges_export_mwh, pred_ges_clipped_mwh,
                pred_hybrid_mwh, gti_wm2, cloud_pct, temp_c, ges_pr_used, model_source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_date, run_slot, plant_id, target_ts) DO UPDATE SET
                run_ts = excluded.run_ts,
                horizon_hours = excluded.horizon_hours,
                pred_v2_mwh = excluded.pred_v2_mwh,
                pred_v1_mwh = excluded.pred_v1_mwh,
                wind_speed_100m = excluded.wind_speed_100m,
                calibrated_wind_ms = excluded.calibrated_wind_ms,
                icing_risk_pct = excluded.icing_risk_pct,
                pred_ges_pot_mwh = COALESCE(excluded.pred_ges_pot_mwh, forecast_snapshots.pred_ges_pot_mwh),
                pred_ges_export_mwh = COALESCE(excluded.pred_ges_export_mwh, forecast_snapshots.pred_ges_export_mwh),
                pred_ges_clipped_mwh = COALESCE(excluded.pred_ges_clipped_mwh, forecast_snapshots.pred_ges_clipped_mwh),
                pred_hybrid_mwh = COALESCE(excluded.pred_hybrid_mwh, forecast_snapshots.pred_hybrid_mwh),
                gti_wm2 = COALESCE(excluded.gti_wm2, forecast_snapshots.gti_wm2),
                cloud_pct = COALESCE(excluded.cloud_pct, forecast_snapshots.cloud_pct),
                temp_c = COALESCE(excluded.temp_c, forecast_snapshots.temp_c),
                ges_pr_used = COALESCE(excluded.ges_pr_used, forecast_snapshots.ges_pr_used),
                model_source = COALESCE(excluded.model_source, forecast_snapshots.model_source)
            """,
            payload,
        )
        conn.commit()
    return len(payload)


def record_snapshot_run(
    run_date: str,
    run_slot: str,
    run_ts: str,
    status: str,
    plants_count: int,
    rows_count: int,
    notes: str = "",
    db_path: Optional[Path] = None,
) -> None:
    init_snapshot_db(db_path)
    with _DB_LOCK, get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO snapshot_runs (run_date, run_slot, run_ts, status, plants_count, rows_count, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_date, run_slot) DO UPDATE SET
                run_ts = excluded.run_ts,
                status = excluded.status,
                plants_count = excluded.plants_count,
                rows_count = excluded.rows_count,
                notes = excluded.notes
            """,
            (str(run_date), str(run_slot), str(run_ts), str(status), int(plants_count), int(rows_count), str(notes)),
        )
        conn.commit()


def list_snapshot_runs(
    limit: int = 60,
    db_path: Optional[Path] = None,
) -> pd.DataFrame:
    init_snapshot_db(db_path)
    with _DB_LOCK, get_connection(db_path) as conn:
        df = pd.read_sql_query(
            "SELECT run_date, run_slot, run_ts, status, plants_count, rows_count, notes "
            "FROM snapshot_runs ORDER BY run_date DESC, run_slot DESC LIMIT ?",
            conn,
            params=(int(limit),),
        )
    return df


def list_plant_snapshots(
    plant_id: str,
    days_back: int = 30,
    db_path: Optional[Path] = None,
) -> pd.DataFrame:
    init_snapshot_db(db_path)
    cutoff = (datetime.datetime.now() - datetime.timedelta(days=int(days_back))).strftime("%Y-%m-%d")
    with _DB_LOCK, get_connection(db_path) as conn:
        df = pd.read_sql_query(
            """
            SELECT run_date, run_slot, run_ts, plant_id, target_ts, horizon_hours,
                   pred_v2_mwh, pred_v1_mwh, wind_speed_100m, calibrated_wind_ms, icing_risk_pct,
                   pred_ges_pot_mwh, pred_ges_export_mwh, pred_ges_clipped_mwh, pred_hybrid_mwh,
                   gti_wm2, cloud_pct, temp_c, ges_pr_used, model_source
            FROM forecast_snapshots
            WHERE plant_id = ? AND run_date >= ?
            ORDER BY run_date ASC, run_slot ASC, target_ts ASC
            """,
            conn,
            params=(str(plant_id), cutoff),
        )
    return df


def list_solar_calibration_snapshots(
    plant_id: str,
    days_back: int = 120,
    db_path: Optional[Path] = None,
) -> pd.DataFrame:
    """GES kalibrasyonu için yalnızca gündüz (`pred_ges_pot_mwh >= 5.0`) snapshot satırlarını dar okur."""
    init_snapshot_db(db_path)
    cutoff = (datetime.datetime.now() - datetime.timedelta(days=int(days_back))).strftime("%Y-%m-%d")
    with _DB_LOCK, get_connection(db_path) as conn:
        df = pd.read_sql_query(
            """
            SELECT run_date, run_slot, run_ts, target_ts, horizon_hours,
                   pred_v2_mwh, pred_ges_pot_mwh, pred_ges_export_mwh, pred_ges_clipped_mwh,
                   pred_hybrid_mwh, gti_wm2, cloud_pct, temp_c, ges_pr_used
            FROM forecast_snapshots
            WHERE plant_id = ?
              AND run_date >= ?
              AND pred_ges_pot_mwh IS NOT NULL
              AND pred_ges_pot_mwh >= 5.0
              AND horizon_hours BETWEEN 1 AND 24
            ORDER BY target_ts ASC, horizon_hours ASC
            """,
            conn,
            params=(str(plant_id), cutoff),
        )
    return df
