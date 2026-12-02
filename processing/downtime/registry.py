"""
OEM Elleçleme Motoru Kayıt Defteri (Registry).
Saha ve türbin bilgisine göre doğru OEM motorunu ve saha bazlı üretici listesini döner.
"""

from collections import defaultdict
from typing import Any, Dict, List, Optional

from loaders.event_processor import normalize_turbine_code
from loaders.metadata_loader import load_turbine_metadata
from processing.downtime.base import DowntimeEngine, PlaceholderEngine
from processing.downtime.engines.gamesa import GamesaAutologEngine
from processing.downtime.engines.ge import GEEngine
from processing.downtime.engines.nordex import NordexEngine
from processing.downtime.engines.vestas import VestasEngine

_ENGINE_REGISTRY: Dict[str, DowntimeEngine] = {}


def register_engine(engine: DowntimeEngine) -> None:
    """Bir OEM motorunu kayıt defterine ekler (büyük/küçük harf duyarsız anahtar)."""
    _ENGINE_REGISTRY[engine.oem.strip().lower()] = engine


def get_engine(oem: str) -> DowntimeEngine:
    """
    Verilen üretici adı için kayıtlı motoru döner.
    Kayıtlı değilse kural uydurmaz; ready=False olan PlaceholderEngine döner.
    """
    key = str(oem or "").strip().lower()
    if key in _ENGINE_REGISTRY:
        return _ENGINE_REGISTRY[key]
    return PlaceholderEngine(oem=oem or "Bilinmiyor")


def list_all_oems() -> List[str]:
    """Kayıtlı tüm OEM adlarını döner."""
    return [eng.oem for eng in _ENGINE_REGISTRY.values()]


def _format_turbine_range(turbines: List[str]) -> str:
    """['WTG01', 'WTG02', ..., 'WTG14'] -> 'WTG01–WTG14 (14 türbin)' biçiminde özetler."""
    if not turbines:
        return ""
    sorted_t = sorted(turbines)
    if len(sorted_t) == 1:
        return f"{sorted_t[0]} (1 türbin)"
    return f"{sorted_t[0]}–{sorted_t[-1]} ({len(sorted_t)} türbin)"


def list_engines_for_plant(
    plant_name: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """
    Seçilen sahadaki türbinleri üreticiye (manufacturer) göre gruplar.
    Başka sahaların üreticileri kesinlikle bu listede yer almaz.
    """
    meta = metadata if metadata is not None else load_turbine_metadata()
    plant_meta = meta.get(plant_name, {}) if isinstance(meta, dict) else {}
    if not plant_meta:
        return []

    by_oem: Dict[str, List[str]] = defaultdict(list)
    models_by_oem: Dict[str, set] = defaultdict(set)

    for t_code, info in plant_meta.items():
        if not isinstance(info, dict):
            continue
        mfr = str(info.get("manufacturer", "")).strip()
        if not mfr:
            continue
        norm_code = normalize_turbine_code(info.get("designation") or t_code)
        by_oem[mfr].append(norm_code)
        mdl = str(info.get("model", "")).strip()
        if mdl:
            models_by_oem[mfr].add(mdl)

    result: List[Dict[str, Any]] = []
    for oem_name in sorted(by_oem.keys()):
        turbines = sorted(by_oem[oem_name])
        models = sorted(models_by_oem[oem_name])
        engine = get_engine(oem_name)
        range_str = _format_turbine_range(turbines)
        models_str = ", ".join(models) if models else "-"
        result.append(
            {
                "oem": oem_name,
                "turbines": turbines,
                "turbine_count": len(turbines),
                "models": models,
                "ready": bool(getattr(engine, "ready", False)),
                "engine_version": getattr(engine, "version", "0.0.0"),
                "label": f"{oem_name}: {range_str} | Model: {models_str}",
            }
        )

    return result


# Varsayılan motor kayıtları (Faz 1, Faz 2 & Faz 6 GE)
register_engine(VestasEngine())
register_engine(GamesaAutologEngine())
register_engine(GEEngine())
register_engine(NordexEngine())
register_engine(PlaceholderEngine("Siemens"))
