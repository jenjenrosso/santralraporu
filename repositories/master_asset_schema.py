"""
Kurumsal Varlık & Ana Veri Merkezi — Şema, Bağlantı ve Yardımcı Katman (SQLite WAL)
Borusan EnBW Enerji — Santral İşletme Platformu
"""

from __future__ import annotations

import datetime
import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Generator, Optional

import pandas as pd

_DB_LOCK = threading.RLock()
_INITIALIZED_PATHS: set[str] = set()
_SCHEMA_VERSION = "v4"


def get_master_db_path() -> str:
    try:
        from config.data_paths import oku_ortak
        return str(oku_ortak("master_assets.db"))
    except Exception:
        return os.path.join("data", "ortak", "master_assets.db")


@contextmanager
def _conn_ctx(db_path: Optional[str] = None) -> Generator[sqlite3.Connection, None, None]:
    path = db_path or get_master_db_path()
    os.makedirs(os.path.dirname(path) or "data/ortak", exist_ok=True)
    conn = sqlite3.connect(path, timeout=20.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=8000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_master_db(db_path: Optional[str] = None) -> str:
    """Tüm ana veri tablolarını ve indekslerini oluşturur (idempotent)."""
    path = db_path or get_master_db_path()
    cache_key = f"{path}::{_SCHEMA_VERSION}"
    with _DB_LOCK:
        if cache_key in _INITIALIZED_PATHS and os.path.exists(path):
            return path
        with _conn_ctx(path) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS plants (
                    plant_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    plant_type TEXT DEFAULT 'RES',
                    capacity_mw REAL,
                    province TEXT DEFAULT '',
                    latitude REAL,
                    longitude REAL,
                    altitude_m REAL,
                    epias_id TEXT DEFAULT '',
                    commissioning_date TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    updated_by TEXT DEFAULT 'sistem',
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS turbines (
                    turbine_uid TEXT PRIMARY KEY,
                    plant_id TEXT NOT NULL,
                    turbine_code TEXT NOT NULL,
                    oem TEXT DEFAULT '',
                    model TEXT DEFAULT '',
                    serial_no TEXT DEFAULT '',
                    rated_kw REAL,
                    hub_height_m REAL,
                    rotor_diameter_m REAL,
                    total_altitude_m REAL,
                    pc_curve_name TEXT DEFAULT '',
                    status TEXT DEFAULT 'Aktif',
                    notes TEXT DEFAULT '',
                    updated_by TEXT DEFAULT 'sistem',
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(plant_id, turbine_code)
                );

                CREATE TABLE IF NOT EXISTS transformers (
                    trafo_id TEXT PRIMARY KEY,
                    plant_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    role TEXT DEFAULT 'Ana Güç Trafosu',
                    brand TEXT DEFAULT '',
                    serial_no TEXT DEFAULT '',
                    mfg_year INTEGER,
                    rated_mva REAL,
                    voltage_kv TEXT DEFAULT '',
                    vector_group TEXT DEFAULT '',
                    cooling_type TEXT DEFAULT '',
                    uk_percent REAL,
                    oltc_type TEXT DEFAULT '',
                    oltc_taps INTEGER,
                    thermal_plant_key TEXT DEFAULT '',
                    status TEXT DEFAULT 'Aktif',
                    notes TEXT DEFAULT '',
                    updated_by TEXT DEFAULT 'sistem',
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(plant_id, name)
                );

                CREATE TABLE IF NOT EXISTS substation_assets (
                    asset_id TEXT PRIMARY KEY,
                    plant_id TEXT NOT NULL,
                    bay_type TEXT DEFAULT 'Açık Şalt (154 kV AIS)',
                    asset_type TEXT NOT NULL,
                    tag_code TEXT NOT NULL,
                    brand_model TEXT DEFAULT '',
                    serial_no TEXT DEFAULT '',
                    voltage_kv TEXT DEFAULT '',
                    ratio_or_rating TEXT DEFAULT '',
                    insulation_type TEXT DEFAULT '',
                    mfg_year INTEGER,
                    status TEXT DEFAULT 'Aktif',
                    notes TEXT DEFAULT '',
                    updated_by TEXT DEFAULT 'sistem',
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(plant_id, tag_code)
                );

                CREATE TABLE IF NOT EXISTS personnel (
                    person_id TEXT PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    username TEXT DEFAULT '',
                    plant_id TEXT DEFAULT 'Tümü',
                    title TEXT DEFAULT '',
                    role TEXT DEFAULT '',
                    email TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    representatives TEXT DEFAULT '',
                    status TEXT DEFAULT 'Aktif',
                    notes TEXT DEFAULT '',
                    updated_by TEXT DEFAULT 'sistem',
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS thermal_channels (
                    tag_id INTEGER PRIMARY KEY,
                    trafo_id TEXT NOT NULL,
                    spot_name TEXT NOT NULL,
                    roi_description TEXT DEFAULT '',
                    offset_c REAL DEFAULT 0.0,
                    warn_c REAL,
                    crit_c REAL,
                    updated_by TEXT DEFAULT 'sistem',
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS asset_type_templates (
                    type_code TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    icon TEXT DEFAULT '⚙️',
                    category TEXT DEFAULT 'GENEL',
                    allowed_parent_types TEXT DEFAULT '*',
                    spec_schema_json TEXT DEFAULT '[]',
                    is_system INTEGER DEFAULT 0,
                    notes TEXT DEFAULT '',
                    updated_by TEXT DEFAULT 'sistem',
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS assets (
                    asset_id TEXT PRIMARY KEY,
                    plant_id TEXT NOT NULL,
                    parent_asset_id TEXT DEFAULT '',
                    asset_code TEXT NOT NULL,
                    name TEXT NOT NULL,
                    asset_type TEXT NOT NULL,
                    manufacturer TEXT DEFAULT '',
                    model TEXT DEFAULT '',
                    serial_no TEXT DEFAULT '',
                    mfg_year INTEGER,
                    commissioning_date TEXT DEFAULT '',
                    warranty_end_date TEXT DEFAULT '',
                    status TEXT DEFAULT 'Aktif',
                    specs_json TEXT DEFAULT '{}',
                    linked_entity_table TEXT DEFAULT '',
                    linked_entity_id TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    updated_by TEXT DEFAULT 'sistem',
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(plant_id, asset_code)
                );

                CREATE TABLE IF NOT EXISTS asset_history (
                    history_id TEXT PRIMARY KEY,
                    asset_id TEXT NOT NULL,
                    plant_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    old_serial_no TEXT DEFAULT '',
                    new_serial_no TEXT DEFAULT '',
                    replaced_by_asset_id TEXT DEFAULT '',
                    description TEXT DEFAULT '',
                    recorded_by TEXT DEFAULT 'sistem',
                    recorded_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS representative_types (
                    rep_name TEXT PRIMARY KEY,
                    description TEXT DEFAULT '',
                    created_by TEXT DEFAULT 'sistem',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS master_lookup_values (
                    category TEXT NOT NULL,
                    value TEXT NOT NULL,
                    sort_order INTEGER DEFAULT 0,
                    updated_by TEXT DEFAULT 'sistem',
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (category, value)
                );

                CREATE INDEX IF NOT EXISTS idx_lookup_cat ON master_lookup_values(category, sort_order, value);
                CREATE INDEX IF NOT EXISTS idx_turbines_plant ON turbines(plant_id);
                CREATE INDEX IF NOT EXISTS idx_transformers_plant ON transformers(plant_id);
                CREATE INDEX IF NOT EXISTS idx_substation_plant ON substation_assets(plant_id);
                CREATE INDEX IF NOT EXISTS idx_personnel_plant ON personnel(plant_id);
                CREATE INDEX IF NOT EXISTS idx_assets_plant ON assets(plant_id);
                CREATE INDEX IF NOT EXISTS idx_assets_parent ON assets(parent_asset_id);
                CREATE INDEX IF NOT EXISTS idx_assets_type ON assets(asset_type);
                CREATE INDEX IF NOT EXISTS idx_asset_history_asset ON asset_history(asset_id);
                CREATE INDEX IF NOT EXISTS idx_asset_history_plant ON asset_history(plant_id);
                """
            )
        _INITIALIZED_PATHS.add(cache_key)
    return path


def _now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _to_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        f = float(str(val).replace(",", ".").strip())
        return None if pd.isna(f) else f
    except (ValueError, TypeError):
        return None


def _to_int(val: Any) -> Optional[int]:
    f = _to_float(val)
    return int(round(f)) if f is not None else None


def _query_df(sql: str, params: tuple = (), db_path: Optional[str] = None) -> pd.DataFrame:
    init_master_db(db_path)
    with _conn_ctx(db_path) as conn:
        cur = conn.execute(sql, params)
        rows = cur.fetchall()
        if not rows:
            cols = [d[0] for d in (cur.description or [])]
            return pd.DataFrame(columns=cols)
        return pd.DataFrame([dict(r) for r in rows])
