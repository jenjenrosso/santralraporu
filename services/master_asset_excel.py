"""
Kurumsal Varlık & Ana Veri Merkezi — Excel Şablon ve Toplu İçe Aktarım
Borusan EnBW Enerji — Santral İşletme Platformu
"""

from __future__ import annotations

import io
import logging
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from repositories import master_asset_repo as repo

logger = logging.getLogger("MasterAssetService")

TEMPLATE_COLUMNS: Dict[str, List[str]] = {
    "Santraller": ["plant_id", "display_name", "plant_type", "capacity_mw", "province", "latitude", "longitude", "altitude_m", "epias_id", "commissioning_date", "notes"],
    "Türbinler": ["plant_id", "turbine_code", "oem", "model", "serial_no", "rated_kw", "hub_height_m", "rotor_diameter_m", "total_altitude_m", "pc_curve_name", "status", "notes"],
    "Güç Trafoları": ["plant_id", "name", "role", "brand", "serial_no", "mfg_year", "rated_mva", "voltage_kv", "vector_group", "cooling_type", "uk_percent", "oltc_type", "oltc_taps", "thermal_plant_key", "status", "notes"],
    "Şalt Ekipmanları (CT/VT/Kesici)": ["plant_id", "bay_type", "asset_type", "tag_code", "brand_model", "serial_no", "voltage_kv", "ratio_or_rating", "insulation_type", "mfg_year", "status", "notes"],
    "Personel": ["full_name", "username", "plant_id", "title", "role", "email", "phone", "representatives", "status", "notes"],
    "🌳 Hiyerarşik Varlık / Alt Ekipmanlar": ["plant_id", "parent_asset_code", "asset_code", "name", "asset_type", "manufacturer", "model", "serial_no", "mfg_year", "commissioning_date", "warranty_end_date", "status", "specs_json", "notes"],
}


def _align_df_columns(cur: pd.DataFrame, cols: List[str]) -> pd.DataFrame:
    """Mevcut DataFrame'i hedef şablon sütun sırasına hizalar."""
    keep = [c for c in cols if c in cur.columns]
    df = cur[keep].copy()
    for c in cols:
        if c not in df.columns:
            df[c] = ""
    return df[cols]


def _filter_df_allowed_plants(df: pd.DataFrame, allowed_plants: Optional[List[str]]) -> pd.DataFrame:
    """`allowed_plants` verilmişse satırları yalnızca yetkili `plant_id`'lere indirger.

    Boş liste (kısıtlı kullanıcının hiç yetkili sahası yok) → satırsız çerçeve döner;
    mevcut veri doldurulmaz, yalnızca başlık şablonu üretilir.
    """
    if df is None or getattr(df, "empty", True):
        return df
    if allowed_plants is None:
        return df
    allowed = {str(p).strip() for p in allowed_plants if str(p).strip()}
    if not allowed or "plant_id" not in df.columns:
        return df.iloc[0:0].copy()
    mask = df["plant_id"].astype(str).str.strip().isin(allowed)
    return df[mask].copy()


def _row_plant_allowed(rec: Dict[str, Any], allowed_set: set) -> bool:
    """İçe aktarma satırının plant_id'si yetkili kümede mi (fail-closed)."""
    pid = str(rec.get("plant_id") or "").strip()
    return bool(pid and pid in allowed_set)


def build_excel_template(
    entity_type: str,
    include_existing: bool = True,
    db_path: Optional[str] = None,
    allowed_plants: Optional[List[str]] = None,
) -> bytes:
    """Seçili varlık türü için hazır Excel şablonu (isteğe bağlı mevcut kayıtlarla) üretir.

    `allowed_plants` verilmişse (kısıtlı kullanıcı) mevcut veri yalnızca bu santrallerle
    süzülür; PII/varlık satırları başka sahaya sızmaz. `None` yalnızca tüm-saha yetkili
    çağrılar içindir.
    """
    cols = TEMPLATE_COLUMNS[entity_type]
    df = pd.DataFrame(columns=cols)
    if include_existing:
        if entity_type == "🌳 Hiyerarşik Varlık / Alt Ekipmanlar":
            cur_all = repo.list_assets(db_path=db_path)
            if cur_all is not None and not cur_all.empty:
                id_to_code = dict(zip(cur_all["asset_id"], cur_all["asset_code"]))
                cur = cur_all.copy()
                cur["parent_asset_code"] = cur["parent_asset_id"].map(lambda x: id_to_code.get(x, ""))
                cur = _filter_df_allowed_plants(cur, allowed_plants)
                if not cur.empty:
                    df = _align_df_columns(cur, cols)
        else:
            loaders = {
                "Santraller": repo.list_plants,
                "Türbinler": repo.list_turbines,
                "Güç Trafoları": repo.list_transformers,
                "Şalt Ekipmanları (CT/VT/Kesici)": repo.list_substation_assets,
                "Personel": repo.list_personnel,
            }
            cur = loaders[entity_type](db_path=db_path)
            cur = _filter_df_allowed_plants(cur, allowed_plants)
            if cur is not None and not cur.empty:
                df = _align_df_columns(cur, cols)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Veri")
    return buf.getvalue()


# Raporlarda kullanılan geriye dönük isim takma adı
build_master_excel_template = build_excel_template


def import_excel_bulk(
    entity_type: str,
    file_bytes: bytes,
    username: str = "sistem",
    db_path: Optional[str] = None,
    allowed_plants: Optional[List[str]] = None,
) -> Tuple[int, List[str]]:
    """Excel şablonundan toplu upsert yapar; (başarılı_sayı, hata_listesi) döner."""
    df = pd.read_excel(io.BytesIO(file_bytes))
    ok_count = 0
    errors: List[str] = []
    allowed_set = None
    if allowed_plants is not None:
        allowed_set = {str(p).strip() for p in allowed_plants if str(p).strip()}

    if entity_type == "🌳 Hiyerarşik Varlık / Alt Ekipmanlar":
        rows_data = [
            (idx, {k: ("" if pd.isna(v) else v) for k, v in row.to_dict().items()})
            for idx, row in df.iterrows()
        ]
        for idx, rec in rows_data:
            try:
                pid = str(rec.get("plant_id") or "").strip()
                if allowed_set is not None and not _row_plant_allowed(rec, allowed_set):
                    raise PermissionError(f"'{pid or '(boş)'}' santrali için yetkiniz yok.")
                pcode = str(rec.get("parent_asset_code") or "").strip()
                parent_id = ""
                if pcode:
                    parent = repo.get_asset_by_code(pid, pcode, db_path=db_path)
                    if not parent:
                        raise ValueError(f"Üst varlık kodu bulunamadı: {pid} / {pcode}")
                    parent_id = parent["asset_id"]
                rec["parent_asset_id"] = parent_id
                repo.upsert_asset(rec, username=username, db_path=db_path)
                ok_count += 1
            except Exception as exc:
                errors.append(f"Satır {idx + 2}: {exc}")
        return ok_count, errors

    upserters = {
        "Santraller": repo.upsert_plant,
        "Türbinler": repo.upsert_turbine,
        "Güç Trafoları": repo.upsert_transformer,
        "Şalt Ekipmanları (CT/VT/Kesici)": repo.upsert_substation_asset,
        "Personel": repo.upsert_personnel,
    }
    fn = upserters[entity_type]
    for idx, row in df.iterrows():
        rec = {k: ("" if pd.isna(v) else v) for k, v in row.to_dict().items()}
        try:
            if allowed_set is not None and not _row_plant_allowed(rec, allowed_set):
                pid = str(rec.get("plant_id") or "").strip()
                raise PermissionError(f"'{pid or '(boş)'}' santrali için yetkiniz yok.")
            fn(rec, username=username, db_path=db_path)
            ok_count += 1
        except Exception as exc:
            errors.append(f"Satır {idx + 2}: {exc}")
    return ok_count, errors
