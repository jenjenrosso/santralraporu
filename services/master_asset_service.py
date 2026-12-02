"""
Kurumsal Varlık & Ana Veri Merkezi — Servis Katmanı
Borusan EnBW Enerji — Santral İşletme Platformu

Tohumlama & şablon sabitleri `master_asset_seed.py`, Excel şablon/aktarım ve
DGA senkronu `master_asset_excel.py` modüllerinden sağlanır; geriye dönük uyumlu
tüm dışa aktarımlar burada korunur.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from repositories import master_asset_repo as repo
from services.master_asset_seed import (  # noqa: F401
    SUBSTATION_BAY_TYPES,
    SUBSTATION_ASSET_TYPES,
    DEFAULT_THERMAL_TRANSFORMERS,
    DEFAULT_ASSET_TYPE_TEMPLATES,
    ensure_master_assets_seeded,
    ensure_asset_hierarchy_seeded,
    ensure_lookup_dictionary_seeded,
)
from services.master_asset_excel import (  # noqa: F401
    TEMPLATE_COLUMNS,
    sync_transformer_to_dga,
    build_excel_template,
    import_excel_bulk,
)

logger = logging.getLogger("MasterAssetService")


def apply_component_template_to_plant_units(
    plant_id: str,
    parent_asset_type: str,
    component_defs: List[Dict[str, Any]],
    username: str = "sistem",
    db_path: Optional[str] = None,
) -> Tuple[int, int]:
    """Bir santraldeki tüm hedef ünitelerin altına seçili alt komponent iskeletini topluca oluşturur."""
    units = repo.list_assets(plant_id=plant_id, asset_type=parent_asset_type, include_inactive=False, db_path=db_path)
    if units.empty or not component_defs:
        return 0, 0
    created = 0
    skipped = 0
    for _, u in units.iterrows():
        u_id = str(u["asset_id"])
        u_code = str(u["asset_code"])
        for cdef in component_defs:
            suffix = str(cdef.get("code_suffix") or cdef.get("asset_type") or "CMP").strip().upper()
            acode = f"{u_code}-{suffix}"
            if repo.get_asset_by_code(plant_id, acode, db_path=db_path):
                skipped += 1
                continue
            repo.upsert_asset(
                {
                    "plant_id": plant_id,
                    "parent_asset_id": u_id,
                    "asset_code": acode,
                    "name": str(cdef.get("name") or suffix).strip(),
                    "asset_type": str(cdef.get("asset_type") or "SUB_COMPONENT").strip().upper(),
                    "manufacturer": str(cdef.get("manufacturer") or "").strip(),
                    "model": str(cdef.get("model") or "").strip(),
                    "status": "Aktif",
                    "specs_json": cdef.get("specs_json") or {},
                },
                username=username,
                db_path=db_path,
            )
            created += 1
    return created, skipped


def replace_asset_component(
    old_asset_id: str,
    new_manufacturer: str,
    new_model: str,
    new_serial_no: str,
    new_mfg_year: Optional[int],
    event_date: str,
    reason: str,
    new_specs: Optional[Dict[str, Any]] = None,
    username: str = "sistem",
    db_path: Optional[str] = None,
) -> str:
    """Mevcut bir komponenti silmeden 'Değiştirildi / Demonte' durumuna alır, tarihçe kaydeder
    ve aynı üst varlık altına yeni seri numaralı aktif komponenti ekler."""
    old = repo.get_asset(old_asset_id, db_path=db_path)
    if not old:
        raise ValueError("Değiştirilecek varlık bulunamadı.")

    old_code = str(old["asset_code"])
    arch_suffix = f"-OLD-{event_date.replace('-', '')}"
    arch_code = f"{old_code}{arch_suffix}"
    idx = 1
    while repo.get_asset_by_code(old["plant_id"], arch_code, db_path=db_path):
        idx += 1
        arch_code = f"{old_code}{arch_suffix}-{idx}"

    with repo._DB_LOCK, repo._conn_ctx(db_path) as conn:
        conn.execute(
            """
            UPDATE assets
            SET asset_code = ?, status = 'Değiştirildi / Demonte', updated_by = ?, updated_at = ?
            WHERE asset_id = ?
            """,
            (arch_code, username, repo._now_str(), old_asset_id),
        )

    new_id = repo.upsert_asset(
        {
            "plant_id": old["plant_id"],
            "parent_asset_id": old["parent_asset_id"],
            "asset_code": old_code,
            "name": old["name"],
            "asset_type": old["asset_type"],
            "manufacturer": new_manufacturer or old.get("manufacturer", ""),
            "model": new_model or old.get("model", ""),
            "serial_no": new_serial_no,
            "mfg_year": new_mfg_year,
            "commissioning_date": event_date,
            "status": "Aktif",
            "specs_json": new_specs if new_specs is not None else old.get("specs_json", "{}"),
            "notes": f"Önceki kayıt ({old.get('serial_no') or old_asset_id[:8]}) yerine takıldı. {reason}".strip(),
        },
        username=username,
        db_path=db_path,
    )

    repo.add_asset_history(
        {
            "asset_id": old_asset_id,
            "plant_id": old["plant_id"],
            "event_type": "Değişim (Demonte)",
            "event_date": event_date,
            "old_serial_no": str(old.get("serial_no") or ""),
            "new_serial_no": str(new_serial_no or ""),
            "replaced_by_asset_id": new_id,
            "description": reason or "Komponent değişimi nedeniyle demonte edildi.",
        },
        username=username,
        db_path=db_path,
    )
    repo.add_asset_history(
        {
            "asset_id": new_id,
            "plant_id": old["plant_id"],
            "event_type": "Değişim (Yeni Montaj)",
            "event_date": event_date,
            "old_serial_no": str(old.get("serial_no") or ""),
            "new_serial_no": str(new_serial_no or ""),
            "replaced_by_asset_id": old_asset_id,
            "description": reason or "Yeni komponent montajı tamamlandı.",
        },
        username=username,
        db_path=db_path,
    )
    return new_id


def get_data_health_report(db_path: Optional[str] = None) -> List[Dict[str, str]]:
    """Eksik etiket ve ana veri boşluklarını tek listede döner."""
    issues: List[Dict[str, str]] = []

    df_tr = repo.list_transformers(db_path=db_path)
    if not df_tr.empty:
        miss_mva = df_tr[df_tr["rated_mva"].isna()]
        for _, r in miss_mva.iterrows():
            issues.append({
                "Kategori": "⚡ Güç Trafosu",
                "Santral": str(r["plant_id"]),
                "Varlık": str(r["name"]),
                "Eksik / Uyarı": "Anma gücü (MVA) tanımlı değil — sıcak nokta ve yük % hesabı için gerekli.",
            })
        miss_brand = df_tr[df_tr["brand"].fillna("").astype(str).str.strip() == ""]
        if len(miss_brand) > 0:
            issues.append({
                "Kategori": "⚡ Güç Trafosu",
                "Santral": "Portföy Geneli",
                "Varlık": f"{len(miss_brand)} trafo",
                "Eksik / Uyarı": "Marka / seri no / soğutma sınıfı (ONAN-ONAF) etiket bilgileri eksik.",
            })

    df_tb = repo.list_turbines(db_path=db_path)
    if not df_tb.empty:
        miss_pc = df_tb[df_tb["pc_curve_name"].fillna("").astype(str).str.strip() == ""]
        if len(miss_pc) > 0:
            issues.append({
                "Kategori": "🌀 Türbin",
                "Santral": "Portföy Geneli",
                "Varlık": f"{len(miss_pc)} türbin",
                "Eksik / Uyarı": "Güç eğrisi (PC) eşleşmesi boş.",
            })
        miss_alt = df_tb[df_tb["total_altitude_m"].isna()]
        if len(miss_alt) > 0:
            issues.append({
                "Kategori": "🌀 Türbin",
                "Santral": "Portföy Geneli",
                "Varlık": f"{len(miss_alt)} türbin",
                "Eksik / Uyarı": "Toplam rakım (m) boş — IEC yoğunluk düzeltmesi varsayılan değer kullanır.",
            })

    df_sub = repo.list_substation_assets(db_path=db_path)
    if df_sub.empty:
        issues.append({
            "Kategori": "🔌 Şalt Ekipmanı",
            "Santral": "Portföy Geneli",
            "Varlık": "CT / VT / Kesici / 110V DC",
            "Eksik / Uyarı": "Henüz açık/kapalı şalt ekipmanı (CT, VT, Kesici, Parafudr, DC) girilmemiş.",
        })

    df_per = repo.list_personnel(db_path=db_path)
    if not df_per.empty:
        miss_mail = df_per[df_per["email"].fillna("").astype(str).str.strip() == ""]
        if len(miss_mail) > 0:
            issues.append({
                "Kategori": "👷 Personel",
                "Santral": "Portföy Geneli",
                "Varlık": f"{len(miss_mail)} personel",
                "Eksik / Uyarı": "E-posta adresi boş — otomatik bildirim listesine giremez.",
            })

    return issues
