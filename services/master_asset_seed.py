"""
Kurumsal Varlık & Ana Veri Merkezi — İlk Tohumlama (Seeding) & Şablon Sabitleri
Borusan EnBW Enerji — Santral İşletme Platformu
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from repositories import master_asset_repo as repo

logger = logging.getLogger("MasterAssetService")

SUBSTATION_BAY_TYPES = [
    "Açık Şalt (154 kV AIS)",
    "Açık Şalt (380 kV AIS)",
    "Kapalı Şalt (33–36 kV GIS / Metal-Clad)",
    "Yardımcı Sistemler (110V DC / AC / Koruma)",
]

SUBSTATION_ASSET_TYPES = [
    "Akım Trafosu (CT)",
    "Gerilim Trafosu (VT / CVT)",
    "Kesici (SF6 / Vakum)",
    "Ayırıcı / Topraklama Bıçağı",
    "Parafudr (Surge Arrester)",
    "110V DC Akü & Redresör",
    "Koruma Rölesi",
    "İç İhtiyaç / Topraklama Trafosu",
    "Diğer Şalt Ekipmanı",
]

# Termal kamera CSV'sindeki 13 + Pelit standart trafo tohum listesi
DEFAULT_THERMAL_TRANSFORMERS: List[Dict[str, Any]] = [
    {"plant_id": "1 - Balabanli WPP", "name": "TR-A", "role": "Ana Güç Trafosu", "voltage_kv": "154/33 kV", "thermal_plant_key": "Balabanli"},
    {"plant_id": "2 - Bandirma WPP", "name": "TR-1", "role": "Ana Güç Trafosu", "voltage_kv": "154/33 kV", "thermal_plant_key": "Bandirma"},
    {"plant_id": "3 - Fuat WPP", "name": "TR-1", "role": "Ana Güç Trafosu", "voltage_kv": "154/33 kV", "thermal_plant_key": "Fuat"},
    {"plant_id": "4 - Harmanlik WPP", "name": "TR-1", "role": "Ana Güç Trafosu", "voltage_kv": "154/33 kV", "thermal_plant_key": "Harmanik"},
    {"plant_id": "5 - Kartaldagi WPP", "name": "TR-1", "role": "Ana Güç Trafosu", "voltage_kv": "154/33 kV", "thermal_plant_key": "Kartaldagi"},
    {"plant_id": "6 - Kiyikoy WPP", "name": "TR-1", "role": "Ana Güç Trafosu", "voltage_kv": "154/33 kV", "thermal_plant_key": "Kiyikoy Tr1"},
    {"plant_id": "6 - Kiyikoy WPP", "name": "TR-2", "role": "Ana Güç Trafosu", "voltage_kv": "154/33 kV", "thermal_plant_key": "Kiyikoy Tr2"},
    {"plant_id": "7 - Koru WPP", "name": "TR-1", "role": "Ana Güç Trafosu", "voltage_kv": "154/33 kV", "thermal_plant_key": "Koru"},
    {"plant_id": "8 - Mut WPP", "name": "TR-1", "role": "Ana Güç Trafosu", "voltage_kv": "154/33 kV", "thermal_plant_key": "Mut"},
    {"plant_id": "9 - Saros WPP", "name": "TR-Ana", "role": "Ana Güç Trafosu", "voltage_kv": "154/33 kV", "thermal_plant_key": "Saros Ana"},
    {"plant_id": "9 - Saros WPP", "name": "TR-Tali", "role": "Yardımcı / Tali Trafo", "voltage_kv": "33/0.4 kV", "thermal_plant_key": "Saros Tali"},
    {"plant_id": "10 - Pelit WPP", "name": "TR-1", "role": "Ana Güç Trafosu", "voltage_kv": "154/33 kV", "thermal_plant_key": ""},
    {"plant_id": "Aksu HPP", "name": "TR-1", "role": "Ana Güç Trafosu", "voltage_kv": "154/10.5 kV", "thermal_plant_key": "Aksu"},
    {"plant_id": "Yedigol HPP", "name": "TR-1", "role": "Ana Güç Trafosu", "voltage_kv": "154/10.5 kV", "thermal_plant_key": "Yedigol"},
]

# Dinamik Ekipman Tipi Şablonları (ISO 14224 / RDS-PP)
DEFAULT_ASSET_TYPE_TEMPLATES: List[Dict[str, Any]] = [
    {
        "type_code": "SYSTEM_SALT",
        "display_name": "Şalt & İletim Sistemi",
        "icon": "⚡",
        "category": "SALT",
        "allowed_parent_types": "ROOT",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "voltage_level_kv", "label": "Şalt Gerilim Seviyesi", "unit": "kV", "field_type": "text"},
            {"key": "switchgear_type", "label": "Şalt Tipi", "unit": "", "field_type": "select", "options": ["AIS (Açık Şalt)", "GIS (Kapalı Şalt)", "Karma"]},
        ],
    },
    {
        "type_code": "SYSTEM_GEN",
        "display_name": "Üretim Üniteleri",
        "icon": "🌀",
        "category": "GENEL",
        "allowed_parent_types": "ROOT",
        "is_system": 1,
        "spec_schema_json": [],
    },
    {
        "type_code": "SYSTEM_AUX",
        "display_name": "Yardımcı Tesisler",
        "icon": "🏢",
        "category": "YARDIMCI",
        "allowed_parent_types": "ROOT",
        "is_system": 1,
        "spec_schema_json": [],
    },
    {
        "type_code": "TURBINE",
        "display_name": "Rüzgar Türbini",
        "icon": "🌀",
        "category": "RES",
        "allowed_parent_types": "SYSTEM_GEN,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "rated_kw", "label": "Anma Gücü", "unit": "kW", "field_type": "number"},
            {"key": "hub_height_m", "label": "Hub Yüksekliği", "unit": "m", "field_type": "number"},
            {"key": "rotor_diameter_m", "label": "Rotor Çapı", "unit": "m", "field_type": "number"},
            {"key": "tower_type", "label": "Kule Tipi", "unit": "", "field_type": "select", "options": ["Çelik Boru", "Hibrit Beton-Çelik", "Kafes"]},
        ],
    },
    {
        "type_code": "GEARBOX",
        "display_name": "Dişli Kutusu (Gearbox)",
        "icon": "⚙️",
        "category": "RES",
        "allowed_parent_types": "TURBINE,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "gear_ratio", "label": "Dişli Oranı", "unit": "", "field_type": "text"},
            {"key": "stages", "label": "Kademe Yapısı", "unit": "", "field_type": "text"},
            {"key": "oil_type", "label": "Yağ Tipi", "unit": "", "field_type": "text"},
            {"key": "oil_volume_l", "label": "Yağ Hacmi", "unit": "L", "field_type": "number"},
            {"key": "weight_kg", "label": "Ağırlık", "unit": "kg", "field_type": "number"},
        ],
    },
    {
        "type_code": "GENERATOR",
        "display_name": "Jeneratör (RES)",
        "icon": "🔋",
        "category": "RES",
        "allowed_parent_types": "TURBINE,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "rated_kw", "label": "Anma Gücü", "unit": "kW", "field_type": "number"},
            {"key": "voltage_v", "label": "Anma Gerilimi", "unit": "V", "field_type": "number"},
            {"key": "gen_type", "label": "Jeneratör Tipi", "unit": "", "field_type": "select", "options": ["DFIG", "PMSG", "Asenkron", "Senkron"]},
            {"key": "cooling", "label": "Soğutma Tipi", "unit": "", "field_type": "text"},
            {"key": "insulation_class", "label": "Yalıtım Sınıfı", "unit": "", "field_type": "text"},
        ],
    },
    {
        "type_code": "BLADE",
        "display_name": "Türbin Kanadı (Blade)",
        "icon": "🪶",
        "category": "RES",
        "allowed_parent_types": "TURBINE,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "position", "label": "Kanat Pozisyonu", "unit": "", "field_type": "select", "options": ["Kanat A", "Kanat B", "Kanat C"]},
            {"key": "length_m", "label": "Kanat Uzunluğu", "unit": "m", "field_type": "number"},
            {"key": "weight_kg", "label": "Ağırlık", "unit": "kg", "field_type": "number"},
            {"key": "lps_type", "label": "Yıldırım Koruma (LPS)", "unit": "", "field_type": "text"},
        ],
    },
    {
        "type_code": "MAIN_BEARING",
        "display_name": "Ana Rulman (Main Bearing)",
        "icon": "⭕",
        "category": "RES",
        "allowed_parent_types": "TURBINE,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "bearing_code", "label": "Rulman Kodu", "unit": "", "field_type": "text"},
            {"key": "grease_type", "label": "Gres Tipi", "unit": "", "field_type": "text"},
        ],
    },
    {
        "type_code": "TURBINE_TRAFO",
        "display_name": "Türbin Trafosu (Kule / Köşk)",
        "icon": "🔌",
        "category": "RES",
        "allowed_parent_types": "TURBINE,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "rated_kva", "label": "Anma Gücü", "unit": "kVA", "field_type": "number"},
            {"key": "voltage_kv", "label": "Gerilim Oranı", "unit": "kV", "field_type": "text"},
            {"key": "trafo_type", "label": "Tipi", "unit": "", "field_type": "select", "options": ["Kuru Tip", "Yağlı Tip"]},
            {"key": "vector_group", "label": "Vektör Grubu", "unit": "", "field_type": "text"},
        ],
    },
    {
        "type_code": "CONVERTER",
        "display_name": "Konvertör / Güç Elektroniği",
        "icon": "🎛️",
        "category": "RES",
        "allowed_parent_types": "TURBINE,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "rated_kw", "label": "Anma Gücü", "unit": "kW", "field_type": "number"},
            {"key": "cooling", "label": "Soğutma", "unit": "", "field_type": "select", "options": ["Sıvı Soğutmalı", "Hava Soğutmalı"]},
        ],
    },
    {
        "type_code": "HYDRO_UNIT",
        "display_name": "HES Üretim Ünitesi",
        "icon": "💧",
        "category": "HES",
        "allowed_parent_types": "SYSTEM_GEN,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "rated_mw", "label": "Anma Gücü", "unit": "MW", "field_type": "number"},
            {"key": "turbine_type", "label": "Türbin Tipi", "unit": "", "field_type": "select", "options": ["Francis", "Pelton", "Kaplan"]},
            {"key": "net_head_m", "label": "Net Düşü", "unit": "m", "field_type": "number"},
            {"key": "design_flow_m3s", "label": "Tasarım Debisi", "unit": "m³/s", "field_type": "number"},
        ],
    },
    {
        "type_code": "HYDRO_RUNNER",
        "display_name": "HES Türbin Çarkı (Runner)",
        "icon": "🌊",
        "category": "HES",
        "allowed_parent_types": "HYDRO_UNIT,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "material", "label": "Malzeme Alaşımı", "unit": "", "field_type": "text"},
            {"key": "rpm", "label": "Anma Devri", "unit": "rpm", "field_type": "number"},
        ],
    },
    {
        "type_code": "SYNC_GENERATOR",
        "display_name": "Senkron Jeneratör (HES)",
        "icon": "⚡",
        "category": "HES",
        "allowed_parent_types": "HYDRO_UNIT,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "rated_mva", "label": "Anma Gücü", "unit": "MVA", "field_type": "number"},
            {"key": "voltage_kv", "label": "Stator Gerilimi", "unit": "kV", "field_type": "number"},
            {"key": "excitation_type", "label": "İkaz Sistemi", "unit": "", "field_type": "text"},
        ],
    },
    {
        "type_code": "GOVERNOR",
        "display_name": "Hız Regülatörü (Governor)",
        "icon": "🎚️",
        "category": "HES",
        "allowed_parent_types": "HYDRO_UNIT,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "oil_pressure_bar", "label": "Hidrolik Basınç", "unit": "bar", "field_type": "number"},
        ],
    },
    {
        "type_code": "GES_BLOCK",
        "display_name": "GES Bloğu / Köşk",
        "icon": "☀️",
        "category": "GES",
        "allowed_parent_types": "SYSTEM_GEN,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "dc_capacity_kwp", "label": "DC Kurulu Güç", "unit": "kWp", "field_type": "number"},
            {"key": "ac_capacity_kwe", "label": "AC Kurulu Güç", "unit": "kWe", "field_type": "number"},
        ],
    },
    {
        "type_code": "SOLAR_INVERTER",
        "display_name": "GES İnverter",
        "icon": "🔲",
        "category": "GES",
        "allowed_parent_types": "GES_BLOCK,SYSTEM_GEN,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "inverter_type", "label": "İnverter Tipi", "unit": "", "field_type": "select", "options": ["String", "Merkezi (Central)"]},
            {"key": "ac_power_kw", "label": "AC Güç", "unit": "kW", "field_type": "number"},
            {"key": "max_dc_v", "label": "Maks. DC Gerilim", "unit": "V", "field_type": "number"},
            {"key": "mppt_count", "label": "MPPT Sayısı", "unit": "adet", "field_type": "number"},
        ],
    },
    {
        "type_code": "PV_PANEL_ARRAY",
        "display_name": "PV Panel Dizisi (String)",
        "icon": "🟦",
        "category": "GES",
        "allowed_parent_types": "SOLAR_INVERTER,GES_BLOCK,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "panel_wp", "label": "Panel Gücü", "unit": "Wp", "field_type": "number"},
            {"key": "cell_tech", "label": "Hücre Teknolojisi", "unit": "", "field_type": "select", "options": ["Mono PERC", "TOPCon", "Bifacial", "HJT", "Polikristal"]},
            {"key": "panel_count", "label": "Panel Adedi", "unit": "adet", "field_type": "number"},
            {"key": "string_count", "label": "Dizi (String) Sayısı", "unit": "adet", "field_type": "number"},
            {"key": "tilt_deg", "label": "Eğim Açısı (Tilt)", "unit": "°", "field_type": "number"},
        ],
    },
    {
        "type_code": "SOLAR_TRACKER",
        "display_name": "Solar Tracker",
        "icon": "🧭",
        "category": "GES",
        "allowed_parent_types": "GES_BLOCK,PV_PANEL_ARRAY,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "axis_type", "label": "Eksen Tipi", "unit": "", "field_type": "select", "options": ["Tek Eksenli (1P)", "Tek Eksenli (2P)", "Çift Eksenli"]},
            {"key": "max_angle_deg", "label": "Maks. Dönüş Açısı", "unit": "°", "field_type": "number"},
        ],
    },
    {
        "type_code": "POWER_TRAFO",
        "display_name": "Güç Trafosu",
        "icon": "⚡",
        "category": "SALT",
        "allowed_parent_types": "SYSTEM_SALT,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "rated_mva", "label": "Anma Gücü", "unit": "MVA", "field_type": "number"},
            {"key": "voltage_kv", "label": "Gerilim Oranı", "unit": "kV", "field_type": "text"},
            {"key": "vector_group", "label": "Vektör Grubu", "unit": "", "field_type": "text"},
            {"key": "cooling_type", "label": "Soğutma Sınıfı", "unit": "", "field_type": "text"},
            {"key": "uk_percent", "label": "Kısa Devre Empedansı (Uk)", "unit": "%", "field_type": "number"},
            {"key": "oil_volume_l", "label": "Yağ Hacmi", "unit": "L", "field_type": "number"},
        ],
    },
    {
        "type_code": "CIRCUIT_BREAKER",
        "display_name": "Kesici (SF6 / Vakum)",
        "icon": "🔌",
        "category": "SALT",
        "allowed_parent_types": "SYSTEM_SALT,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "voltage_kv", "label": "Gerilim", "unit": "kV", "field_type": "text"},
            {"key": "rated_current_a", "label": "Anma Akımı", "unit": "A", "field_type": "number"},
            {"key": "insulation", "label": "Yalıtım", "unit": "", "field_type": "select", "options": ["SF6", "Vakum", "Hava"]},
        ],
    },
    {
        "type_code": "CT_VT",
        "display_name": "Akım / Gerilim Trafosu (CT-VT)",
        "icon": "📏",
        "category": "SALT",
        "allowed_parent_types": "SYSTEM_SALT,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "ratio", "label": "Çevirme Oranı", "unit": "", "field_type": "text"},
            {"key": "accuracy_class", "label": "Doğruluk Sınıfı", "unit": "", "field_type": "text"},
        ],
    },
    {
        "type_code": "DC_SYSTEM",
        "display_name": "110V DC Redresör & Akü Grubu",
        "icon": "🔋",
        "category": "SALT",
        "allowed_parent_types": "SYSTEM_SALT,SYSTEM_AUX,*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "dc_voltage_v", "label": "DC Gerilim", "unit": "V", "field_type": "number"},
            {"key": "capacity_ah", "label": "Akü Kapasitesi", "unit": "Ah", "field_type": "number"},
            {"key": "cell_count", "label": "Hücre Adedi", "unit": "adet", "field_type": "number"},
        ],
    },
    {
        "type_code": "SUB_COMPONENT",
        "display_name": "Alt Komponent / Yedek Parça",
        "icon": "🧩",
        "category": "GENEL",
        "allowed_parent_types": "*",
        "is_system": 1,
        "spec_schema_json": [
            {"key": "part_number", "label": "Parça / OEM Kodu", "unit": "", "field_type": "text"},
            {"key": "location_detail", "label": "Montaj Konumu", "unit": "", "field_type": "text"},
        ],
    },
]


def ensure_master_assets_seeded(db_path: Optional[str] = None) -> Dict[str, int]:
    """
    master_assets.db boşsa mevcut platform kaynaklarından (plant_registry.yaml,
    turbine_metadata.json, pc_mapping.parquet, dga_transformers, users.db)
    otomatik ilk tohumlamayı yapar. Var olan kayıtları asla ezmez.
    """
    repo.init_master_db(db_path)
    counts = repo.get_table_counts(db_path)

    if counts["plants"] == 0:
        _seed_plants(db_path)
    if counts["turbines"] == 0:
        _seed_turbines(db_path)
    if counts["transformers"] == 0:
        _seed_transformers(db_path)
    if counts["personnel"] == 0:
        _seed_personnel(db_path)
    if counts["asset_type_templates"] == 0 or counts["assets"] == 0:
        ensure_asset_hierarchy_seeded(db_path)
    ensure_lookup_dictionary_seeded(db_path)

    return repo.get_table_counts(db_path)


def _seed_plants(db_path: Optional[str] = None) -> None:
    try:
        import yaml
        reg_path = os.path.join("config", "plant_registry.yaml")
        if os.path.exists(reg_path):
            with open(reg_path, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            for p in cfg.get("plants", []) or []:
                pid = p.get("id")
                if not pid:
                    continue
                repo.upsert_plant(
                    {
                        "plant_id": pid,
                        "display_name": p.get("display_name") or pid,
                        "plant_type": "Hibrit (RES+GES)" if "saros" in str(pid).lower() else "RES",
                        "capacity_mw": p.get("capacity_mw"),
                        "province": p.get("province") or p.get("city") or "",
                        "latitude": p.get("lat") or p.get("latitude"),
                        "longitude": p.get("lon") or p.get("longitude"),
                        "altitude_m": p.get("altitude_m"),
                        "epias_id": str(p.get("epias_id") or ""),
                    },
                    username="oto-tohum",
                    db_path=db_path,
                )
    except Exception as exc:
        logger.debug("plant_registry.yaml tohumlama atlandı: %s", exc)

    for hes in (
        {"plant_id": "Aksu HPP", "display_name": "Aksu HES", "plant_type": "HES"},
        {"plant_id": "Yedigol HPP", "display_name": "Yedigöl HES", "plant_type": "HES"},
    ):
        repo.upsert_plant(hes, username="oto-tohum", db_path=db_path)


def _seed_turbines(db_path: Optional[str] = None) -> None:
    meta_path = os.path.join("data", "ortak", "turbine_metadata.json")
    pc_map_all: Dict[str, Dict[str, str]] = {}
    try:
        from services.plant_data_service import get_power_curve_metadata
        pc_map_all, _, _ = get_power_curve_metadata()
    except Exception:
        pass

    if os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f) or {}
            for plant_id, t_dict in meta.items():
                if not isinstance(t_dict, dict):
                    continue
                site_pc = pc_map_all.get(plant_id, {}) if isinstance(pc_map_all, dict) else {}
                for t_code, info in t_dict.items():
                    if not isinstance(info, dict):
                        continue
                    model_str = str(info.get("model") or info.get("turbine_type") or "")
                    oem = str(info.get("oem") or info.get("manufacturer") or "")
                    if not oem:
                        ml = model_str.lower()
                        if ml.startswith("v") or "vestas" in ml:
                            oem = "Vestas"
                        elif ml.startswith("n") or "nordex" in ml:
                            oem = "Nordex"
                        elif ml.startswith("g") or "gamesa" in ml:
                            oem = "Gamesa"
                        elif "ge" in ml:
                            oem = "GE"
                    repo.upsert_turbine(
                        {
                            "plant_id": plant_id,
                            "turbine_code": str(t_code),
                            "oem": oem,
                            "model": model_str,
                            "serial_no": str(info.get("serial_no") or ""),
                            "rated_kw": info.get("rated_power_kw") or info.get("rated_kw"),
                            "hub_height_m": info.get("hub_height_m"),
                            "rotor_diameter_m": info.get("rotor_diameter_m"),
                            "total_altitude_m": info.get("total_hub_altitude_m") or info.get("altitude_m"),
                            "pc_curve_name": str(site_pc.get(t_code) or ""),
                            "status": "Aktif",
                        },
                        username="oto-tohum",
                        db_path=db_path,
                    )
        except Exception as exc:
            logger.debug("turbine_metadata.json tohumlama atlandı: %s", exc)


def _seed_transformers(db_path: Optional[str] = None) -> None:
    for tr in DEFAULT_THERMAL_TRANSFORMERS:
        repo.upsert_transformer(tr, username="oto-tohum", db_path=db_path)

    try:
        from services.dga_service import get_transformers_df
        df_dga = get_transformers_df()
        if df_dga is not None and not df_dga.empty:
            for _, r in df_dga.iterrows():
                p_raw = str(r.get("plant") or "").strip()
                matched_pid = "1 - Balabanli WPP" if "balaban" in p_raw.lower() else p_raw
                raw_pw = str(r.get("power_kva") or "").strip()
                mva_val = None
                try:
                    num = float(raw_pw.split()[0].replace(",", "."))
                    if "kva" in raw_pw.lower() and num > 500:
                        mva_val = round(num / 1000.0, 2)
                    elif 1.0 <= num <= 500.0 and "2026" not in raw_pw:
                        mva_val = num
                except Exception:
                    mva_val = None
                repo.upsert_transformer(
                    {
                        "trafo_id": str(r.get("trafo_id") or ""),
                        "plant_id": matched_pid,
                        "name": str(r.get("name") or "TR-1"),
                        "brand": str(r.get("brand") or ""),
                        "serial_no": str(r.get("serial_no") or ""),
                        "mfg_year": r.get("mfg_year"),
                        "rated_mva": mva_val,
                        "voltage_kv": str(r.get("voltage_hv") or ""),
                        "vector_group": str(r.get("vector_group") or ""),
                        "cooling_type": str(r.get("cooling_type") or ""),
                        "uk_percent": r.get("uk_percent"),
                        "oltc_type": str(r.get("oltc_type") or ""),
                        "oltc_taps": r.get("oltc_tap_count"),
                        "thermal_plant_key": "Balabanli" if "balaban" in p_raw.lower() else "",
                    },
                    username="oto-tohum",
                    db_path=db_path,
                )
    except Exception as exc:
        logger.debug("DGA trafo zenginleştirme atlandı: %s", exc)


def _seed_personnel(db_path: Optional[str] = None) -> None:
    users_db = os.path.join("data", "ortak", "users.db")
    if os.path.exists(users_db):
        try:
            conn = sqlite3.connect(users_db, timeout=15.0)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                rows = conn.execute("SELECT username, name, plant, email, phone, role, extra_json FROM users").fetchall()
            finally:
                conn.close()
            for r in rows:
                reps = ""
                try:
                    extra = json.loads(r["extra_json"] or "{}")
                    reps = str(extra.get("temsilcilik") or "")
                except Exception:
                    pass
                repo.upsert_personnel(
                    {
                        "full_name": r["name"] or r["username"],
                        "username": r["username"],
                        "plant_id": r["plant"] or "Tümü",
                        "title": r["role"] or "",
                        "role": r["role"] or "",
                        "email": r["email"] or "",
                        "phone": r["phone"] or "",
                        "representatives": reps,
                        "status": "Aktif",
                    },
                    username="oto-tohum",
                    db_path=db_path,
                )
        except Exception as exc:
            logger.debug("users.db personel tohumlama atlandı: %s", exc)


def ensure_asset_hierarchy_seeded(db_path: Optional[str] = None) -> None:
    """Ekipman şablonlarını ve mevcut Santral -> Şalt/Üretim -> Türbin/Trafo ağacını senkronize eder (idempotent)."""
    repo.init_master_db(db_path)

    existing_tpls = repo.list_asset_templates(db_path=db_path)
    existing_codes = set(existing_tpls["type_code"].tolist()) if not existing_tpls.empty else set()
    for tpl in DEFAULT_ASSET_TYPE_TEMPLATES:
        if tpl["type_code"] not in existing_codes:
            repo.upsert_asset_template(tpl, username="oto-tohum", db_path=db_path)

    df_plants = repo.list_plants(db_path=db_path)
    if df_plants.empty:
        return

    plant_roots: Dict[Tuple[str, str], str] = {}
    for _, p in df_plants.iterrows():
        pid = str(p["plant_id"])
        ptype = str(p.get("plant_type") or "RES").upper()
        unit_root_name = {
            "RES": "Rüzgar Türbinleri (Üretim)",
            "HES": "HES Üretim Üniteleri",
            "GES": "GES Blokları & İnverterler",
        }.get(ptype, "Üretim Üniteleri")

        for code, rname, rtype in [
            ("SYS-SALT", "Şalt & İletim Sistemi", "SYSTEM_SALT"),
            ("SYS-URETIM", unit_root_name, "SYSTEM_GEN"),
            ("SYS-YARDIMCI", "Yardımcı Tesisler", "SYSTEM_AUX"),
        ]:
            ex = repo.get_asset_by_code(pid, code, db_path=db_path)
            if ex:
                aid = ex["asset_id"]
            else:
                aid = repo.upsert_asset(
                    {
                        "plant_id": pid,
                        "parent_asset_id": "",
                        "asset_code": code,
                        "name": rname,
                        "asset_type": rtype,
                        "status": "Aktif",
                    },
                    username="oto-tohum",
                    db_path=db_path,
                )
            plant_roots[(pid, code)] = aid

    df_tb = repo.list_turbines(db_path=db_path)
    if not df_tb.empty:
        for _, tb in df_tb.iterrows():
            pid = str(tb["plant_id"])
            tcode = str(tb["turbine_code"])
            parent_id = plant_roots.get((pid, "SYS-URETIM"), "")
            if not repo.get_asset_by_code(pid, tcode, db_path=db_path):
                specs = {
                    k: float(tb.get(k))
                    for k in ("rated_kw", "hub_height_m", "rotor_diameter_m")
                    if tb.get(k) is not None and not pd.isna(tb.get(k))
                }
                repo.upsert_asset(
                    {
                        "plant_id": pid,
                        "parent_asset_id": parent_id,
                        "asset_code": tcode,
                        "name": f"Türbin {tcode}",
                        "asset_type": "TURBINE",
                        "manufacturer": str(tb.get("oem") or ""),
                        "model": str(tb.get("model") or ""),
                        "serial_no": str(tb.get("serial_no") or ""),
                        "status": str(tb.get("status") or "Aktif"),
                        "specs_json": specs,
                        "linked_entity_table": "turbines",
                        "linked_entity_id": str(tb.get("turbine_uid") or ""),
                    },
                    username="oto-tohum",
                    db_path=db_path,
                )

    df_tr = repo.list_transformers(db_path=db_path)
    if not df_tr.empty:
        for _, tr in df_tr.iterrows():
            pid = str(tr["plant_id"])
            tname = str(tr["name"])
            acode = f"TRF-{tname}".replace(" ", "-")
            parent_id = plant_roots.get((pid, "SYS-SALT"), "")
            if not repo.get_asset_by_code(pid, acode, db_path=db_path):
                specs = {}
                if tr.get("rated_mva") is not None and not pd.isna(tr.get("rated_mva")):
                    specs["rated_mva"] = float(tr["rated_mva"])
                for k in ("voltage_kv", "vector_group", "cooling_type"):
                    if str(tr.get(k) or "").strip():
                        specs[k] = str(tr[k]).strip()
                if tr.get("uk_percent") is not None and not pd.isna(tr.get("uk_percent")):
                    specs["uk_percent"] = float(tr["uk_percent"])
                repo.upsert_asset(
                    {
                        "plant_id": pid,
                        "parent_asset_id": parent_id,
                        "asset_code": acode,
                        "name": tname,
                        "asset_type": "POWER_TRAFO",
                        "manufacturer": str(tr.get("brand") or ""),
                        "serial_no": str(tr.get("serial_no") or ""),
                        "mfg_year": tr.get("mfg_year"),
                        "status": str(tr.get("status") or "Aktif"),
                        "specs_json": specs,
                        "linked_entity_table": "transformers",
                        "linked_entity_id": str(tr.get("trafo_id") or ""),
                    },
                    username="oto-tohum",
                    db_path=db_path,
                )


def ensure_lookup_dictionary_seeded(db_path: Optional[str] = None) -> None:
    """Merkezi Parametre & Açılır Liste Sözlüğünü mevcut veritabanı kayıtlarından otomatik tohumlar."""
    repo.init_master_db(db_path)
    existing_cats = set(repo.list_lookup_categories(db_path=db_path))

    def _seed_if_missing(cat: str, values: List[str]) -> None:
        if cat not in existing_cats and values:
            repo.upsert_lookup_values(cat, values, username="oto-tohum", db_path=db_path)

    _seed_if_missing("Temsilcilikler", repo.list_representative_types(db_path=db_path))

    df_p = repo.list_plants(db_path=db_path)
    if not df_p.empty:
        _seed_if_missing("Santraller", df_p["plant_id"].dropna().astype(str).tolist())

    try:
        from utils.role_manager import STANDARD_ROLES
        _seed_if_missing("Roller", list(STANDARD_ROLES))
    except Exception:
        _seed_if_missing("Roller", ["Sistem Yöneticisi", "Santral Yöneticisi", "Mühendis", "Şef Teknisyen", "Teknisyen", "Operatör"])

    df_per = repo.list_personnel(db_path=db_path)
    titles = sorted({str(x).strip() for x in df_per["title"].dropna().tolist() if str(x).strip()}) if not df_per.empty else []
    _seed_if_missing("Unvanlar", titles or ["İşletme Mühendisi", "Bakım Mühendisi", "Şef Teknisyen", "Saha Teknisyeni", "Santral Yöneticisi"])

    df_tb = repo.list_turbines(db_path=db_path)
    if not df_tb.empty:
        oems = sorted({str(x).strip() for x in df_tb["oem"].dropna().tolist() if str(x).strip()})
        models = sorted({str(x).strip() for x in df_tb["model"].dropna().tolist() if str(x).strip()})
        caps = sorted({str(int(round(float(x)))) for x in df_tb["rated_kw"].dropna().tolist()}, key=lambda s: int(s))
        hubs = sorted({str(round(float(x), 1)).rstrip("0").rstrip(".") for x in df_tb["hub_height_m"].dropna().tolist()}, key=lambda s: float(s))
    else:
        oems, models, caps, hubs = [], [], [], []
    _seed_if_missing("Türbin Markaları", oems or ["Vestas", "Nordex", "Enercon", "GE", "Siemens Gamesa"])
    _seed_if_missing("Türbin Modelleri", models or ["V112-3.3MW", "V136-3.6MW", "N117/3600", "N149/4.5", "E-82 E2"])
    _seed_if_missing("Türbin Kapasiteleri (kW)", caps or ["2000", "3000", "3300", "3600", "4500", "6000"])
    _seed_if_missing("Hub Yükseklikleri (m)", hubs or ["80", "84", "91", "94", "105", "112", "120"])

    _seed_if_missing("Gearbox Markaları", ["Winergy", "ZF Wind Power", "Bosch Rexroth", "Moventas", "NGC", "Eickhoff"])
    _seed_if_missing("Gearbox Modelleri", ["PZAB 3456", "PEAB 4410", "EH 805", "Redulus GPV"])
    _seed_if_missing("Jeneratör Markaları", ["ABB", "Weier", "Elin", "Siemens", "Cantare", "VEM"])
    _seed_if_missing("Kanat Modelleri", ["V112-54.8m", "V136-66.7m", "NR58.5", "NR73.5", "LM 58.7"])

    df_tr = repo.list_transformers(db_path=db_path)
    tr_brands = sorted({str(x).strip() for x in df_tr["brand"].dropna().tolist() if str(x).strip()}) if not df_tr.empty else []
    _seed_if_missing("Trafo Markaları", tr_brands or ["ABB", "Siemens", "Best", "Astor", "Ulusoy", "Beta", "Končar"])
    _seed_if_missing("Şalt Markaları", ["ABB", "Siemens", "Schneider Electric", "GE Grid", "Arteche", "Esitaş", "Hapam"])
