"""
Kurumsal Varlık & Ana Veri Merkezi — Hiyerarşik Varlık Ağacı, Şablonlar,
Yaşam Döngüsü Geçmişi, Temsilcilikler ve Merkezi Parametre Sözlüğü
Borusan EnBW Enerji — Santral İşletme Platformu
"""

from __future__ import annotations

import datetime
import json
import uuid
from typing import Any, Dict, List, Optional

import pandas as pd

from repositories.master_asset_schema import (
    _DB_LOCK,
    _conn_ctx,
    _now_str,
    _query_df,
    _to_int,
    init_master_db,
)


# ---------------------------------------------------------------------------
# HİYERARŞİK VARLIK AĞACI (ASSETS), DİNAMİK ŞABLONLAR & YAŞAM DÖNGÜSÜ
# ---------------------------------------------------------------------------

def list_asset_templates(category: Optional[str] = None, db_path: Optional[str] = None) -> pd.DataFrame:
    if category and category != "Tümü":
        return _query_df(
            "SELECT * FROM asset_type_templates WHERE category = ? ORDER BY category, display_name",
            (category,),
            db_path,
        )
    return _query_df("SELECT * FROM asset_type_templates ORDER BY category, display_name", (), db_path)


def get_asset_template(type_code: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    init_master_db(db_path)
    with _conn_ctx(db_path) as conn:
        row = conn.execute("SELECT * FROM asset_type_templates WHERE type_code = ?", (type_code,)).fetchone()
        return dict(row) if row else None


def upsert_asset_template(data: Dict[str, Any], username: str = "sistem", db_path: Optional[str] = None) -> str:
    init_master_db(db_path)
    tcode = str(data.get("type_code") or "").strip().upper().replace(" ", "_")
    dname = str(data.get("display_name") or "").strip()
    if not tcode or not dname:
        raise ValueError("Tip kodu ve Görünen Ad zorunludur.")
    schema = data.get("spec_schema_json", "[]")
    if isinstance(schema, (list, dict)):
        schema_str = json.dumps(schema, ensure_ascii=False)
    else:
        schema_str = str(schema or "[]").strip() or "[]"
        json.loads(schema_str)
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        conn.execute(
            """
            INSERT INTO asset_type_templates (
                type_code, display_name, icon, category, allowed_parent_types,
                spec_schema_json, is_system, notes, updated_by, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(type_code) DO UPDATE SET
                display_name=excluded.display_name,
                icon=excluded.icon,
                category=excluded.category,
                allowed_parent_types=excluded.allowed_parent_types,
                spec_schema_json=excluded.spec_schema_json,
                notes=excluded.notes,
                updated_by=excluded.updated_by,
                updated_at=excluded.updated_at
            """,
            (
                tcode,
                dname,
                str(data.get("icon") or "⚙️").strip(),
                str(data.get("category") or "GENEL").strip().upper(),
                str(data.get("allowed_parent_types") or "*").strip(),
                schema_str,
                1 if data.get("is_system") else 0,
                str(data.get("notes") or "").strip(),
                username,
                _now_str(),
            ),
        )
    return tcode


def list_assets(
    plant_id: Optional[str] = None,
    parent_asset_id: Optional[str] = None,
    asset_type: Optional[str] = None,
    include_inactive: bool = True,
    db_path: Optional[str] = None,
) -> pd.DataFrame:
    clauses: List[str] = []
    params: List[Any] = []
    if plant_id and plant_id != "Tümü":
        clauses.append("plant_id = ?")
        params.append(plant_id)
    if parent_asset_id is not None:
        clauses.append("parent_asset_id = ?")
        params.append(parent_asset_id)
    if asset_type and asset_type != "Tümü":
        clauses.append("asset_type = ?")
        params.append(asset_type)
    if not include_inactive:
        clauses.append("status != 'Değiştirildi / Demonte'")
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return _query_df(f"SELECT * FROM assets{where} ORDER BY plant_id, asset_code", tuple(params), db_path)


def get_asset(asset_id: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    init_master_db(db_path)
    with _conn_ctx(db_path) as conn:
        row = conn.execute("SELECT * FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()
        return dict(row) if row else None


def get_asset_by_code(plant_id: str, asset_code: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    init_master_db(db_path)
    with _conn_ctx(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM assets WHERE plant_id = ? AND asset_code = ?",
            (plant_id, asset_code),
        ).fetchone()
        return dict(row) if row else None


def upsert_asset(data: Dict[str, Any], username: str = "sistem", db_path: Optional[str] = None) -> str:
    init_master_db(db_path)
    pid = str(data.get("plant_id") or "").strip()
    acode = str(data.get("asset_code") or "").strip()
    name = str(data.get("name") or acode).strip()
    atype = str(data.get("asset_type") or "").strip().upper()
    if not pid or not acode or not atype:
        raise ValueError("Santral, Varlık Kodu ve Ekipman Tipi zorunludur.")

    aid = str(data.get("asset_id") or "").strip()
    parent_id = str(data.get("parent_asset_id") or "").strip()
    specs = data.get("specs_json", "{}")
    if isinstance(specs, dict):
        specs_str = json.dumps(specs, ensure_ascii=False)
    else:
        specs_str = str(specs if specs is not None else "{}").strip() or "{}"
        try:
            json.loads(specs_str)
        except Exception as exc:
            # Geçersiz JSON sessizce "{}" yapılmaz (şablon tarafıyla tutarlı: hata fırlat).
            raise ValueError(f"specs_json geçerli bir JSON olmalıdır: {exc}") from exc

    with _DB_LOCK, _conn_ctx(db_path) as conn:
        if not aid:
            ex = conn.execute(
                "SELECT asset_id FROM assets WHERE plant_id=? AND asset_code=?",
                (pid, acode),
            ).fetchone()
            aid = ex["asset_id"] if ex else str(uuid.uuid4())
        if parent_id == aid:
            raise ValueError("Bir varlık kendi kendisinin üst varlığı olamaz.")
        if parent_id:
            # Çok adımlı döngü koruması (A -> B -> A): yeni ebeveynden yukarı
            # yürünürken bu varlığa geri dönülüyorsa atama reddedilir.
            _seen: set[str] = set()
            _cur_parent = parent_id
            while _cur_parent and _cur_parent not in _seen:
                if _cur_parent == aid:
                    raise ValueError(
                        "Varlık hiyerarşisinde döngü olamaz: seçilen üst varlık bu varlığın alt ekipmanıdır."
                    )
                _seen.add(_cur_parent)
                _prow = conn.execute(
                    "SELECT parent_asset_id FROM assets WHERE asset_id = ?",
                    (_cur_parent,),
                ).fetchone()
                _cur_parent = str(_prow["parent_asset_id"] or "").strip() if _prow else ""
        conn.execute(
            """
            INSERT INTO assets (
                asset_id, plant_id, parent_asset_id, asset_code, name, asset_type,
                manufacturer, model, serial_no, mfg_year, commissioning_date,
                warranty_end_date, status, specs_json, linked_entity_table,
                linked_entity_id, notes, updated_by, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(plant_id, asset_code) DO UPDATE SET
                parent_asset_id=excluded.parent_asset_id,
                name=excluded.name,
                asset_type=excluded.asset_type,
                manufacturer=excluded.manufacturer,
                model=excluded.model,
                serial_no=excluded.serial_no,
                mfg_year=excluded.mfg_year,
                commissioning_date=excluded.commissioning_date,
                warranty_end_date=excluded.warranty_end_date,
                status=excluded.status,
                specs_json=excluded.specs_json,
                linked_entity_table=excluded.linked_entity_table,
                linked_entity_id=excluded.linked_entity_id,
                notes=excluded.notes,
                updated_by=excluded.updated_by,
                updated_at=excluded.updated_at
            """,
            (
                aid,
                pid,
                parent_id,
                acode,
                name,
                atype,
                str(data.get("manufacturer") or "").strip(),
                str(data.get("model") or "").strip(),
                str(data.get("serial_no") or "").strip(),
                _to_int(data.get("mfg_year")),
                str(data.get("commissioning_date") or "").strip(),
                str(data.get("warranty_end_date") or "").strip(),
                str(data.get("status") or "Aktif").strip(),
                specs_str,
                str(data.get("linked_entity_table") or "").strip(),
                str(data.get("linked_entity_id") or "").strip(),
                str(data.get("notes") or "").strip(),
                username,
                _now_str(),
            ),
        )
    return aid


def delete_asset_subtree(asset_id: str, db_path: Optional[str] = None) -> int:
    """Belirtilen varlığı ve altındaki tüm alt-ekipmanları (özyinelemeli) siler."""
    init_master_db(db_path)
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        rows = conn.execute(
            """
            WITH RECURSIVE sub(id) AS (
                SELECT asset_id FROM assets WHERE asset_id = ?
                UNION
                SELECT a.asset_id FROM assets a JOIN sub s ON a.parent_asset_id = s.id
            )
            SELECT id FROM sub
            """,
            (asset_id,),
        ).fetchall()
        ids = [r["id"] for r in rows]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        # Silinen varlıkların geçmiş kayıtları da aynı transaction içinde temizlenir
        # (FK/cascade yok; yetim asset_history satırı bırakılmaz).
        conn.execute(f"DELETE FROM asset_history WHERE asset_id IN ({placeholders})", tuple(ids))
        cur = conn.execute(f"DELETE FROM assets WHERE asset_id IN ({placeholders})", tuple(ids))
        return cur.rowcount


def add_asset_history(data: Dict[str, Any], username: str = "sistem", db_path: Optional[str] = None) -> str:
    init_master_db(db_path)
    hid = str(data.get("history_id") or uuid.uuid4())
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        conn.execute(
            """
            INSERT INTO asset_history (
                history_id, asset_id, plant_id, event_type, event_date,
                old_serial_no, new_serial_no, replaced_by_asset_id,
                description, recorded_by, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                hid,
                str(data.get("asset_id") or "").strip(),
                str(data.get("plant_id") or "").strip(),
                str(data.get("event_type") or "Revizyon").strip(),
                str(data.get("event_date") or datetime.date.today().isoformat()).strip(),
                str(data.get("old_serial_no") or "").strip(),
                str(data.get("new_serial_no") or "").strip(),
                str(data.get("replaced_by_asset_id") or "").strip(),
                str(data.get("description") or "").strip(),
                username,
                _now_str(),
            ),
        )
    return hid


def list_asset_history(
    asset_id: Optional[str] = None,
    plant_id: Optional[str] = None,
    db_path: Optional[str] = None,
) -> pd.DataFrame:
    if asset_id:
        return _query_df(
            "SELECT * FROM asset_history WHERE asset_id = ? ORDER BY event_date DESC, recorded_at DESC",
            (asset_id,),
            db_path,
        )
    if plant_id and plant_id != "Tümü":
        return _query_df(
            "SELECT * FROM asset_history WHERE plant_id = ? ORDER BY event_date DESC, recorded_at DESC",
            (plant_id,),
            db_path,
        )
    return _query_df("SELECT * FROM asset_history ORDER BY event_date DESC, recorded_at DESC", (), db_path)


# ---------------------------------------------------------------------------
# TEMSİLCİLİK LİSTESİ & PERSONEL ATAMA
# ---------------------------------------------------------------------------

DEFAULT_REPRESENTATIVES: List[str] = [
    "İSG Temsilcisi",
    "Çevre Temsilcisi",
    "IT & Siber Güvenlik Temsilcisi",
    "Yangın & Acil Durum Temsilcisi",
    "Enerji & Verimlilik Temsilcisi",
    "Kalite Yönetim Temsilcisi",
    "EKAT Yüksek Gerilim Sorumlusu",
]


def list_representative_types(db_path: Optional[str] = None) -> List[str]:
    init_master_db(db_path)
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        cnt = int(conn.execute("SELECT COUNT(*) FROM representative_types").fetchone()[0])
        if cnt == 0:
            for rname in DEFAULT_REPRESENTATIVES:
                conn.execute(
                    "INSERT OR IGNORE INTO representative_types (rep_name, created_by, created_at) VALUES (?, ?, ?)",
                    (rname, "oto-tohum", _now_str()),
                )
        rows = conn.execute("SELECT rep_name FROM representative_types ORDER BY rep_name").fetchall()
        return [str(r["rep_name"]) for r in rows]


def add_representative_type(rep_name: str, description: str = "", username: str = "sistem", db_path: Optional[str] = None) -> str:
    init_master_db(db_path)
    name = str(rep_name or "").strip()
    if not name:
        raise ValueError("Temsilcilik adı boş olamaz.")
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        conn.execute(
            """
            INSERT INTO representative_types (rep_name, description, created_by, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(rep_name) DO UPDATE SET description=excluded.description
            """,
            (name, str(description or "").strip(), username, _now_str()),
        )
    return name


def delete_representative_type(rep_name: str, db_path: Optional[str] = None) -> bool:
    init_master_db(db_path)
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        cur = conn.execute("DELETE FROM representative_types WHERE rep_name = ?", (rep_name,))
        return cur.rowcount > 0


def update_personnel_representatives(
    person_id: str,
    representatives: List[str],
    username: str = "sistem",
    db_path: Optional[str] = None,
) -> None:
    init_master_db(db_path)
    rep_str = ", ".join(r.strip() for r in representatives if str(r).strip())
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        conn.execute(
            "UPDATE personnel SET representatives = ?, updated_by = ?, updated_at = ? WHERE person_id = ?",
            (rep_str, username, _now_str(), person_id),
        )


# ---------------------------------------------------------------------------
# MERKEZİ PARAMETRE & AÇILIR LİSTE SÖZLÜĞÜ (MASTER LOOKUP MATRIX)
# ---------------------------------------------------------------------------

DEFAULT_LOOKUP_CATEGORIES: List[str] = [
    "Temsilcilikler",
    "Santraller",
    "Roller",
    "Unvanlar",
    "Türbin Markaları",
    "Türbin Modelleri",
    "Türbin Kapasiteleri (kW)",
    "Hub Yükseklikleri (m)",
    "Gearbox Markaları",
    "Gearbox Modelleri",
    "Jeneratör Markaları",
    "Kanat Modelleri",
    "Trafo Markaları",
    "Şalt Markaları",
]


def list_lookup_categories(db_path: Optional[str] = None) -> List[str]:
    init_master_db(db_path)
    with _conn_ctx(db_path) as conn:
        rows = conn.execute(
            "SELECT DISTINCT category FROM master_lookup_values ORDER BY category"
        ).fetchall()
        found = [str(r["category"]) for r in rows]
    ordered = [c for c in DEFAULT_LOOKUP_CATEGORIES if c in found]
    extras = sorted(c for c in found if c not in DEFAULT_LOOKUP_CATEGORIES)
    return ordered + extras


def get_lookup_options(category: str, fallback: Optional[List[str]] = None, db_path: Optional[str] = None) -> List[str]:
    """Belirli bir parametre kategorisi için güncel açılır liste seçeneklerini döner."""
    init_master_db(db_path)
    with _conn_ctx(db_path) as conn:
        rows = conn.execute(
            "SELECT value FROM master_lookup_values WHERE category = ? AND TRIM(value) != '' ORDER BY sort_order, value",
            (category,),
        ).fetchall()
        vals = [str(r["value"]) for r in rows]
    if not vals and fallback:
        return list(fallback)
    return vals


def get_lookup_matrix_df(categories: Optional[List[str]] = None, db_path: Optional[str] = None) -> pd.DataFrame:
    """Tüm parametre kategorilerini tek SQL sorgusuyla Excel benzeri sütunlu DataFrame olarak döner."""
    cats = categories or list_lookup_categories(db_path=db_path)
    if not cats:
        cats = DEFAULT_LOOKUP_CATEGORIES[:]
    col_lists: Dict[str, List[str]] = {c: [] for c in cats}
    init_master_db(db_path)
    with _conn_ctx(db_path) as conn:
        rows = conn.execute(
            "SELECT category, value FROM master_lookup_values WHERE TRIM(value) != '' ORDER BY category, sort_order, value"
        ).fetchall()
    for r in rows:
        cat = str(r["category"])
        if cat in col_lists:
            col_lists[cat].append(str(r["value"]))
    max_len = max((len(v) for v in col_lists.values()), default=0)
    if max_len == 0:
        return pd.DataFrame(columns=cats)
    padded = {c: vals + [""] * (max_len - len(vals)) for c, vals in col_lists.items()}
    return pd.DataFrame(padded, columns=cats)


def save_lookup_matrix_df(df_matrix: pd.DataFrame, username: str = "sistem", db_path: Optional[str] = None) -> Dict[str, int]:
    """Yan yana sütunlu DataFrame'deki tüm değerleri master_lookup_values tablosuna yazar."""
    init_master_db(db_path)
    counts: Dict[str, int] = {}
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        for col in df_matrix.columns:
            cat = str(col).strip()
            if not cat:
                continue
            seen: set[str] = set()
            clean_vals: List[str] = []
            for raw in df_matrix[col].tolist():
                if raw is None or (isinstance(raw, float) and pd.isna(raw)):
                    continue
                val = str(raw).strip()
                if not val or val in seen:
                    continue
                seen.add(val)
                clean_vals.append(val)

            # Bu matris sütununda önceki kayıtlı değerler (kontrollü temsilcilik düşümü için)
            prev_rows = conn.execute(
                "SELECT value FROM master_lookup_values WHERE category = ?", (cat,)
            ).fetchall()
            prev_values = [str(r["value"]) for r in prev_rows]

            conn.execute("DELETE FROM master_lookup_values WHERE category = ?", (cat,))
            for idx, val in enumerate(clean_vals):
                conn.execute(
                    """
                    INSERT INTO master_lookup_values (category, value, sort_order, updated_by, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (cat, val, idx, username, _now_str()),
                )
            counts[cat] = len(clean_vals)

            if cat == "Temsilcilikler":
                # TÜM representative_types tablosunu silme: mevcut kayıtların açıklamaları
                # ve başka yoldan eklenen temsilcilikler korunur. Yalnızca yeni değerler
                # eklenir; bu matris sütunundan çıkarılan (önceki lookup değerlerinde olup
                # yeni listede bulunmayan) temsilcilikler kontrollü olarak düşürülür.
                for val in clean_vals:
                    conn.execute(
                        "INSERT OR IGNORE INTO representative_types (rep_name, created_by, created_at) VALUES (?, ?, ?)",
                        (val, username, _now_str()),
                    )
                removed = [v for v in prev_values if v not in seen]
                if removed:
                    placeholders = ",".join("?" for _ in removed)
                    conn.execute(
                        f"DELETE FROM representative_types WHERE rep_name IN ({placeholders})",
                        tuple(removed),
                    )
    return counts


def upsert_lookup_values(category: str, values: List[str], username: str = "sistem", db_path: Optional[str] = None) -> int:
    init_master_db(db_path)
    cat = str(category or "").strip()
    if not cat:
        return 0
    added = 0
    with _DB_LOCK, _conn_ctx(db_path) as conn:
        existing_rows = conn.execute("SELECT value FROM master_lookup_values WHERE category = ?", (cat,)).fetchall()
        existing = {str(r["value"]) for r in existing_rows}
        next_ord = len(existing)
        for raw in values:
            val = str(raw or "").strip()
            if not val or val in existing:
                continue
            conn.execute(
                "INSERT INTO master_lookup_values (category, value, sort_order, updated_by, updated_at) VALUES (?, ?, ?, ?, ?)",
                (cat, val, next_ord, username, _now_str()),
            )
            existing.add(val)
            next_ord += 1
            added += 1
    return added
