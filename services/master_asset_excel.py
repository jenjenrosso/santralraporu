"""
Kurumsal Varlık & Ana Veri Merkezi — Excel Şablon, Toplu İçe Aktarım ve DGA Senkronu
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


def sync_transformer_to_dga(data: Dict[str, Any], username: str = "sistem") -> None:
    """Ana Veri Merkezi'nde kaydedilen trafoyu DGA Parquet envanteriyle de senkronlar."""
    try:
        from services.dga_service import upsert_transformer as dga_upsert
        mva = data.get("rated_mva")
        dga_upsert(
            {
                "trafo_id": data.get("trafo_id") or "",
                "plant": data.get("plant_id") or "",
                "name": data.get("name") or "",
                "brand": data.get("brand") or "",
                "serial_no": data.get("serial_no") or "",
                "mfg_year": str(data.get("mfg_year") or ""),
                "power_kva": f"{mva} MVA" if mva else "",
                "voltage_hv": data.get("voltage_kv") or "",
                "vector_group": data.get("vector_group") or "",
                "cooling_type": data.get("cooling_type") or "",
                "uk_percent": str(data.get("uk_percent") or ""),
                "oltc_type": data.get("oltc_type") or "",
                "oltc_tap_count": str(data.get("oltc_taps") or ""),
            },
            username=username,
        )
    except Exception as exc:
        logger.debug("DGA senkronizasyonu atlandı: %s", exc)


def _align_df_columns(cur: pd.DataFrame, cols: List[str]) -> pd.DataFrame:
    """Mevcut DataFrame'i hedef şablon sütun sırasına hizalar."""
    keep = [c for c in cols if c in cur.columns]
    df = cur[keep].copy()
    for c in cols:
        if c not in df.columns:
            df[c] = ""
    return df[cols]


def build_excel_template(entity_type: str, include_existing: bool = True, db_path: Optional[str] = None) -> bytes:
    """Seçili varlık türü için hazır Excel şablonu (isteğe bağlı mevcut kayıtlarla) üretir."""
    cols = TEMPLATE_COLUMNS[entity_type]
    df = pd.DataFrame(columns=cols)
    if include_existing:
        if entity_type == "🌳 Hiyerarşik Varlık / Alt Ekipmanlar":
            cur = repo.list_assets(db_path=db_path)
            if not cur.empty:
                id_to_code = dict(zip(cur["asset_id"], cur["asset_code"]))
                cur = cur.copy()
                cur["parent_asset_code"] = cur["parent_asset_id"].map(lambda x: id_to_code.get(x, ""))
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
            if not cur.empty:
                df = _align_df_columns(cur, cols)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Veri")
    return buf.getvalue()


def import_excel_bulk(entity_type: str, file_bytes: bytes, username: str = "sistem", db_path: Optional[str] = None) -> Tuple[int, List[str]]:
    """Excel şablonundan toplu upsert yapar; (başarılı_sayı, hata_listesi) döner."""
    df = pd.read_excel(io.BytesIO(file_bytes))
    ok_count = 0
    errors: List[str] = []

    if entity_type == "🌳 Hiyerarşik Varlık / Alt Ekipmanlar":
        rows_data = [
            (idx, {k: ("" if pd.isna(v) else v) for k, v in row.to_dict().items()})
            for idx, row in df.iterrows()
        ]
        for idx, rec in rows_data:
            try:
                pid = str(rec.get("plant_id") or "").strip()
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
            fn(rec, username=username, db_path=db_path)
            if entity_type == "Güç Trafoları":
                sync_transformer_to_dga(rec, username=username)
            ok_count += 1
        except Exception as exc:
            errors.append(f"Satır {idx + 2}: {exc}")
    return ok_count, errors
