"""
Plant Registry — TEK KAYNAK birlesik santral kaydi.

Okuma onceligi:
  1. config/plant_registry.yaml  (zengin konfigurasyon: koordinat, scada_format, guc egrisi)
  2. data/ortak/plants.json      (turbin envanteri; yaml'da olmayan santral buradan devralinir)

Yeni firma: sadece plant_registry.yaml'i doldurun. Kod hicbir santral adini bilmez,
varsayilan santral icin config.company.get_default_plant() kullanilir.
"""

import json
import os
import yaml
from pathlib import Path
from typing import Dict, List, Optional, Any

REGISTRY_PATH = Path(__file__).resolve().parent / "plant_registry.yaml"
try:
    from config.data_paths import oku_ortak as _dp_ortak
    PLANTS_JSON = Path(str(_dp_ortak("plants.json")))
except Exception:
    PLANTS_JSON = Path(__file__).resolve().parent.parent / "data" / "plants.json"

_DEFAULT_SCADA = {
    "wind_speed_col": "WindSpeed_ms",
    "active_power_col": "ActivePower_kW",
    "pitch_angle_col": "Pitch_Angle",
    "rpm_col": "Rotor_Speed",
}

# Dosya bazinda (yol, mtime_ns, size) imzali RAM onbellegi: dosya degismedigi
# surece YAML/JSON parse tekrarlanmaz (Streamlit bagimliligi yok; CLI/test uyumlu).
# Yol monkeypatch edilirse imza degisir ve onbellek aninda tazelenir.
# Her dosya bagimsiz izlenir (tek birlesik anahtar, diger dosyanin bayat
# verisini sizdirmasin diye).
_REG_CACHE: Dict[str, Any] = {"yaml": None, "json": None}


def _file_sig(p: Path):
    try:
        _st = os.stat(p)
        return (str(p), _st.st_mtime_ns, _st.st_size)
    except OSError:
        return (str(p), None, None)


def load_plant_registry() -> List[Dict[str, Any]]:
    """YAML dosyasından santral konfigürasyonlarını yükler (mtime imzalı önbellekli)."""
    _sig = _file_sig(REGISTRY_PATH)
    _ent = _REG_CACHE["yaml"]
    if _ent is not None and _ent[0] == _sig:
        return [dict(p) for p in _ent[1]]
    plants: List[Dict[str, Any]] = []
    if REGISTRY_PATH.exists():
        try:
            with open(REGISTRY_PATH, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
                raw = data.get("plants", []) if isinstance(data, dict) else []
            plants = [p for p in raw if isinstance(p, dict) and p.get("id")]
        except Exception:
            plants = []
    _REG_CACHE["yaml"] = (_sig, plants)
    return [dict(p) for p in plants]


def _load_plants_json() -> Dict[str, Any]:
    if not PLANTS_JSON.exists():
        return {}
    _sig = _file_sig(PLANTS_JSON)
    _ent = _REG_CACHE["json"]
    if _ent is not None and _ent[0] == _sig:
        return dict(_ent[1])
    try:
        with open(PLANTS_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
            data = data if isinstance(data, dict) else {}
    except Exception:
        data = {}
    _REG_CACHE["json"] = (_sig, data)
    return dict(data)


def list_plants() -> List[Dict[str, Any]]:
    """Birlesik santral listesi: yaml esastir, json'daki fazla santraller varsayilanla eklenir."""
    yaml_plants = {p["id"]: dict(p) for p in load_plant_registry()}
    inv = _load_plants_json()
    for pid, body in inv.items():
        if pid not in yaml_plants:
            turbines = (body or {}).get("turbines", []) if isinstance(body, dict) else []
            cap = round(sum(float(t.get("capacity_mw", 0) or 0) for t in turbines), 2)
            yaml_plants[pid] = {
                "id": pid,
                "display_name": pid,
                "turbine_count": len(turbines),
                "capacity_mw": cap,
                "coordinates": {"lat": None, "lon": None},
                "scada_format": dict(_DEFAULT_SCADA),
                "power_curve": "",
            }
    # turbin sayisi/kapasite her zaman envanterle dogrulanir (envanter varsa)
    for pid, body in inv.items():
        if pid in yaml_plants and isinstance(body, dict):
            turbines = body.get("turbines", []) or []
            if turbines:
                yaml_plants[pid]["turbine_count"] = len(turbines)
                yaml_plants[pid]["capacity_mw"] = round(
                    sum(float(t.get("capacity_mw", 0) or 0) for t in turbines), 2)
    return [yaml_plants[k] for k in sorted(yaml_plants)]


def get_plant_config(plant_id: str) -> Optional[Dict[str, Any]]:
    """Belirli bir santral ID'sine ait birlesik tanimi dondurur."""
    if not plant_id:
        return None
    for p in list_plants():
        if p.get("id") == plant_id or p.get("display_name") == plant_id:
            return p
    return None


def list_plant_ids() -> List[str]:
    """Sistemde kayıtlı santral ID listesini döndürür (birlesik)."""
    return [p["id"] for p in list_plants() if p.get("id")]


def get_scada_mapping(plant_id: str) -> Dict[str, str]:
    """Santralin SCADA kolon eslemesini dondurur (yoksa varsayilan)."""
    cfg = get_plant_config(plant_id) or {}
    fmt = cfg.get("scada_format") or {}
    merged = dict(_DEFAULT_SCADA)
    for k, v in fmt.items():
        if v:
            merged[k] = v
    return merged


def get_turbines(plant_id: str) -> List[Dict[str, Any]]:
    """Envanterdeki turbin listesini kanonik WTGxx kodlariyla dondurur."""
    inv = _load_plants_json()
    body = inv.get(plant_id) or {}
    turbines = body.get("turbines", []) if isinstance(body, dict) else []
    if not isinstance(turbines, list):
        return []
    try:
        from loaders.metadata_loader import canonical_turbine_code, load_turbine_metadata
        p_meta = (load_turbine_metadata() or {}).get(plant_id, {}) or {}
    except Exception:
        canonical_turbine_code = None
        p_meta = {}
    out: List[Dict[str, Any]] = []
    for t in turbines:
        if not isinstance(t, dict):
            continue
        item = dict(t)
        raw = str(item.get("id") or item.get("designation") or item.get("name") or "").strip()
        if raw and canonical_turbine_code is not None:
            canon = canonical_turbine_code(p_meta, raw)
            if canon:
                if canon != raw:
                    item.setdefault("serial_no", raw)
                item["id"] = canon
                item["name"] = canon
        out.append(item)
    return out


def get_default_plant_id() -> str:
    """Varsayilan santral: company.yaml > defaults.plant, yoksa ilk santral."""
    try:
        from config.company import get_default_plant
        default = get_default_plant()
    except Exception:
        default = "2 - Bandirma WPP"
    ids = list_plant_ids()
    if default in ids:
        return default
    return ids[0] if ids else default


def plant_filename_slug(plant_id: str) -> str:
    """Parquet/json dosya adlarinda kullanilan guvenli santral etiketi.
    Tum veri dosyalari bu etiketten turetilir (scada_<slug>.parquet vb.);
    yeni firmanin santral adlari otomatik ayri dosyalara duser, cakisma olmaz."""
    return str(plant_id or "").replace("/", "_").replace("\\", "_").replace(":", "_").strip()
