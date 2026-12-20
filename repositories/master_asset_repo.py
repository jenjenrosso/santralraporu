"""
Kurumsal Varlık & Ana Veri Merkezi — İlişkisel Depo Katmanı (SQLite WAL)
Borusan EnBW Enerji — Santral İşletme Platformu

Şema/bağlantı primitives `master_asset_schema.py`, hiyerarşik varlık ağacı &
parametre sözlüğü `master_asset_tree_repo.py` modüllerine ayrıştırılmıştır;
geriye dönük uyumlu tüm dışa aktarımlar bu facade üzerinden korunur.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

import pandas as pd

from repositories.master_asset_schema import (  # noqa: F401
    _DB_LOCK,
    _INITIALIZED_PATHS,
    _SCHEMA_VERSION,
    _conn_ctx,
    _now_str,
    _query_df,
    _to_float,
    _to_int,
    get_master_db_path,
    init_master_db,
)
from repositories.master_asset_tree_repo import (  # noqa: F401
    DEFAULT_LOOKUP_CATEGORIES,
    DEFAULT_REPRESENTATIVES,
    add_asset_history,
    add_representative_type,
    delete_asset_subtree,
    delete_representative_type,
    get_asset,
    get_asset_by_code,
    get_asset_template,
    get_lookup_matrix_df,
    get_lookup_options,
    list_asset_history,
    list_asset_templates,
    list_assets,
    list_lookup_categories,
    list_representative_types,
    save_lookup_matrix_df,
    update_personnel_representatives,
    upsert_asset,
    upsert_asset_template,
    upsert_lookup_values,
)


# ---------------------------------------------------------------------------
# LIST / READ
# ---------------------------------------------------------------------------

def list_plants(db_path: Optional[str] = None) -> pd.DataFrame:
    return _query_df("SELECT * FROM plants ORDER BY plant_id", (), db_path)


def list_turbines(plant_id: Optional[str] = None, db_path: Optional[str] = None) -> pd.DataFrame:
    if plant_id and plant_id != "Tümü":
        return _query_df("SELECT * FROM turbines WHERE plant_id = ? ORDER BY turbine_code", (plant_id,), db_path)
    return _query_df("SELECT * FROM turbines ORDER BY plant_id, turbine_code", (), db_path)


def list_transformers(plant_id: Optional[str] = None, db_path: Optional[str] = None) -> pd.DataFrame:
    if plant_id and plant_id != "Tümü":
        return _query_df("SELECT * FROM transformers WHERE plant_id = ? ORDER BY name", (plant_id,), db_path)
    return _query_df("SELECT * FROM transformers ORDER BY plant_id, name", (), db_path)


def list_substation_assets(plant_id: Optional[str] = None, db_path: Optional[str] = None) -> pd.DataFrame:
    if plant_id and plant_id != "Tümü":
        return _query_df("SELECT * FROM substation_assets WHERE plant_id = ? ORDER BY bay_type, asset_type, tag_code", (plant_id,), db_path)
    return _query_df("SELECT * FROM substation_assets ORDER BY plant_id, bay_type, asset_type, tag_code", (), db_path)


def list_personnel(plant_id: Optional[str] = None, db_path: Optional[str] = None) -> pd.DataFrame:
    if plant_id and plant_id != "Tümü":
        return _query_df("SELECT * FROM personnel WHERE plant_id = ? ORDER BY full_name", (plant_id,), db_path)
    return _query_df("SELECT * FROM personnel ORDER BY plant_id, full_name", (), db_path)


def get_table_counts(db_path: Optional[str] = None) -> Dict[str, int]:
    init_master_db(db_path)
    out: Dict[str, int] = {}
    with _conn_ctx(db_path) as conn:
        for tbl in (
            "plants",
            "turbines",
            "transformers",
            "substation_assets",
            "personnel",
            "thermal_channels",
            "assets",
            "asset_type_templates",
            "asset_history",
            "representative_types",
            "master_lookup_values",
        ):
            out[tbl] = int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
    return out


# ---------------------------------------------------------------------------
# UPSERT / DELETE
# ---------------------------------------------------------------------------

def upsert_plant(data: Dict[str, Any], username: str = "sistem", db_path: Optional[str] = None) -> str:
    init_master_db(db_path)
    pid = str(data.get("plant_id") or "").strip()
    if not pid:
        raise ValueError("Santral ID boş olamaz.")
    disp = str(data.get("display_name") or pid).strip()
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        conn.execute(
            """
            INSERT INTO plants (
                plant_id, display_name, plant_type, capacity_mw, province,
                latitude, longitude, altitude_m, epias_id, commissioning_date,
                notes, updated_by, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(plant_id) DO UPDATE SET
                display_name=excluded.display_name,
                plant_type=excluded.plant_type,
                capacity_mw=excluded.capacity_mw,
                province=excluded.province,
                latitude=excluded.latitude,
                longitude=excluded.longitude,
                altitude_m=excluded.altitude_m,
                epias_id=excluded.epias_id,
                commissioning_date=excluded.commissioning_date,
                notes=excluded.notes,
                updated_by=excluded.updated_by,
                updated_at=excluded.updated_at
            """,
            (
                pid, disp, str(data.get("plant_type") or "RES").strip(),
                _to_float(data.get("capacity_mw")), str(data.get("province") or "").strip(),
                _to_float(data.get("latitude")), _to_float(data.get("longitude")),
                _to_float(data.get("altitude_m")), str(data.get("epias_id") or "").strip(),
                str(data.get("commissioning_date") or "").strip(),
                str(data.get("notes") or "").strip(), username, _now_str(),
            ),
        )
    return pid


def upsert_turbine(data: Dict[str, Any], username: str = "sistem", db_path: Optional[str] = None) -> str:
    init_master_db(db_path)
    pid = str(data.get("plant_id") or "").strip()
    tcode = str(data.get("turbine_code") or "").strip()
    if not pid or not tcode:
        raise ValueError("Santral ID ve Türbin Kodu zorunludur.")
    uid = str(data.get("turbine_uid") or f"{pid}::{tcode}").strip()
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        conn.execute(
            """
            INSERT INTO turbines (
                turbine_uid, plant_id, turbine_code, oem, model, serial_no,
                rated_kw, hub_height_m, rotor_diameter_m, total_altitude_m,
                pc_curve_name, status, notes, updated_by, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(plant_id, turbine_code) DO UPDATE SET
                oem=excluded.oem,
                model=excluded.model,
                serial_no=excluded.serial_no,
                rated_kw=excluded.rated_kw,
                hub_height_m=excluded.hub_height_m,
                rotor_diameter_m=excluded.rotor_diameter_m,
                total_altitude_m=excluded.total_altitude_m,
                pc_curve_name=excluded.pc_curve_name,
                status=excluded.status,
                notes=excluded.notes,
                updated_by=excluded.updated_by,
                updated_at=excluded.updated_at
            """,
            (
                uid, pid, tcode, str(data.get("oem") or "").strip(),
                str(data.get("model") or "").strip(), str(data.get("serial_no") or "").strip(),
                _to_float(data.get("rated_kw")), _to_float(data.get("hub_height_m")),
                _to_float(data.get("rotor_diameter_m")), _to_float(data.get("total_altitude_m")),
                str(data.get("pc_curve_name") or "").strip(),
                str(data.get("status") or "Aktif").strip(),
                str(data.get("notes") or "").strip(), username, _now_str(),
            ),
        )
    return uid


def upsert_transformer(data: Dict[str, Any], username: str = "sistem", db_path: Optional[str] = None) -> str:
    init_master_db(db_path)
    pid = str(data.get("plant_id") or "").strip()
    name = str(data.get("name") or "").strip()
    if not pid or not name:
        raise ValueError("Santral ve Trafo Adı zorunludur.")
    tid = str(data.get("trafo_id") or "").strip()
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        if not tid:
            existing = conn.execute(
                "SELECT trafo_id FROM transformers WHERE plant_id=? AND name=?", (pid, name)
            ).fetchone()
            tid = existing["trafo_id"] if existing else str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO transformers (
                trafo_id, plant_id, name, role, brand, serial_no, mfg_year,
                rated_mva, voltage_kv, vector_group, cooling_type, uk_percent,
                oltc_type, oltc_taps, thermal_plant_key, status, notes,
                updated_by, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(plant_id, name) DO UPDATE SET
                role=excluded.role,
                brand=excluded.brand,
                serial_no=excluded.serial_no,
                mfg_year=excluded.mfg_year,
                rated_mva=excluded.rated_mva,
                voltage_kv=excluded.voltage_kv,
                vector_group=excluded.vector_group,
                cooling_type=excluded.cooling_type,
                uk_percent=excluded.uk_percent,
                oltc_type=excluded.oltc_type,
                oltc_taps=excluded.oltc_taps,
                thermal_plant_key=excluded.thermal_plant_key,
                status=excluded.status,
                notes=excluded.notes,
                updated_by=excluded.updated_by,
                updated_at=excluded.updated_at
            """,
            (
                tid, pid, name, str(data.get("role") or "Ana Güç Trafosu").strip(),
                str(data.get("brand") or "").strip(), str(data.get("serial_no") or "").strip(),
                _to_int(data.get("mfg_year")), _to_float(data.get("rated_mva")),
                str(data.get("voltage_kv") or "").strip(), str(data.get("vector_group") or "").strip(),
                str(data.get("cooling_type") or "").strip(), _to_float(data.get("uk_percent")),
                str(data.get("oltc_type") or "").strip(), _to_int(data.get("oltc_taps")),
                str(data.get("thermal_plant_key") or "").strip(),
                str(data.get("status") or "Aktif").strip(),
                str(data.get("notes") or "").strip(), username, _now_str(),
            ),
        )
    return tid


def upsert_substation_asset(data: Dict[str, Any], username: str = "sistem", db_path: Optional[str] = None) -> str:
    init_master_db(db_path)
    pid = str(data.get("plant_id") or "").strip()
    tag = str(data.get("tag_code") or "").strip()
    atype = str(data.get("asset_type") or "").strip()
    if not pid or not tag or not atype:
        raise ValueError("Santral, Ekipman Türü ve Tag Kodu zorunludur.")
    aid = str(data.get("asset_id") or "").strip()
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        if not aid:
            existing = conn.execute(
                "SELECT asset_id FROM substation_assets WHERE plant_id=? AND tag_code=?", (pid, tag)
            ).fetchone()
            aid = existing["asset_id"] if existing else str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO substation_assets (
                asset_id, plant_id, bay_type, asset_type, tag_code, brand_model,
                serial_no, voltage_kv, ratio_or_rating, insulation_type, mfg_year,
                status, notes, updated_by, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(plant_id, tag_code) DO UPDATE SET
                bay_type=excluded.bay_type,
                asset_type=excluded.asset_type,
                brand_model=excluded.brand_model,
                serial_no=excluded.serial_no,
                voltage_kv=excluded.voltage_kv,
                ratio_or_rating=excluded.ratio_or_rating,
                insulation_type=excluded.insulation_type,
                mfg_year=excluded.mfg_year,
                status=excluded.status,
                notes=excluded.notes,
                updated_by=excluded.updated_by,
                updated_at=excluded.updated_at
            """,
            (
                aid, pid, str(data.get("bay_type") or "Açık Şalt (154 kV AIS)").strip(),
                atype, tag, str(data.get("brand_model") or "").strip(),
                str(data.get("serial_no") or "").strip(), str(data.get("voltage_kv") or "").strip(),
                str(data.get("ratio_or_rating") or "").strip(), str(data.get("insulation_type") or "").strip(),
                _to_int(data.get("mfg_year")), str(data.get("status") or "Aktif").strip(),
                str(data.get("notes") or "").strip(), username, _now_str(),
            ),
        )
    return aid


def upsert_personnel(data: Dict[str, Any], username: str = "sistem", db_path: Optional[str] = None) -> str:
    init_master_db(db_path)
    full_name = str(data.get("full_name") or "").strip()
    if not full_name:
        raise ValueError("Ad Soyad zorunludur.")
    pid_key = str(data.get("person_id") or "").strip()
    uname = str(data.get("username") or "").strip()
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        if not pid_key and uname:
            # username eşleşmesi de full_name gibi büyük/küçük harfe duyarsız
            ex = conn.execute(
                "SELECT person_id FROM personnel WHERE LOWER(username) = LOWER(?)", (uname,)
            ).fetchone()
            if ex:
                pid_key = ex["person_id"]
        if not pid_key:
            ex = conn.execute("SELECT person_id FROM personnel WHERE LOWER(full_name)=LOWER(?)", (full_name,)).fetchone()
            pid_key = ex["person_id"] if ex else str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO personnel (
                person_id, full_name, username, plant_id, title, role,
                email, phone, representatives, status, notes, updated_by, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(person_id) DO UPDATE SET
                full_name=excluded.full_name,
                username=excluded.username,
                plant_id=excluded.plant_id,
                title=excluded.title,
                role=excluded.role,
                email=excluded.email,
                phone=excluded.phone,
                representatives=excluded.representatives,
                status=excluded.status,
                notes=excluded.notes,
                updated_by=excluded.updated_by,
                updated_at=excluded.updated_at
            """,
            (
                pid_key, full_name, uname, str(data.get("plant_id") or "Tümü").strip(),
                str(data.get("title") or "").strip(), str(data.get("role") or "").strip(),
                str(data.get("email") or "").strip(), str(data.get("phone") or "").strip(),
                str(data.get("representatives") or "").strip(),
                str(data.get("status") or "Aktif").strip(),
                str(data.get("notes") or "").strip(), username, _now_str(),
            ),
        )
    return pid_key


def delete_record(table: str, pk_col: str, pk_val: str, db_path: Optional[str] = None) -> bool:
    allowed = {
        "plants": "plant_id",
        "turbines": "turbine_uid",
        "transformers": "trafo_id",
        "substation_assets": "asset_id",
        "personnel": "person_id",
        "asset_type_templates": "type_code",
    }
    if allowed.get(table) != pk_col:
        raise ValueError(f"Geçersiz silme hedefi: {table}.{pk_col}")
    init_master_db(db_path)
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        cur = conn.execute(f"DELETE FROM {table} WHERE {pk_col} = ?", (pk_val,))
        return cur.rowcount > 0
