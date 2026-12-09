"""
Çoklu OEM Duruş Elleçleme Motor Sözleşmesi ve Doğrulama Yardımcıları.
Tüm OEM motorları aynı kanonik şemayı ve türbin sahiplik doğrulamasını paylaşır.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, Tuple, runtime_checkable

import pandas as pd

from loaders.event_processor import normalize_turbine_code
from loaders.metadata_loader import load_turbine_metadata, resolve_turbine_meta

CANONICAL_COLUMNS: List[str] = [
    "Turbine",
    "Category",
    "Event",
    "Event text",
    "Time from",
    "Time to",
    "Duration",
    "Lost kWh",
]


class TurbineOwnershipError(ValueError):
    """Yüklenen dosyada seçilen üreticiye/sahaya ait olmayan türbinler tespit edildiğinde fırlatılır."""

    def __init__(self, message: str, invalid_turbines: Optional[List[str]] = None):
        super().__init__(message)
        self.invalid_turbines = invalid_turbines or []


@dataclass(frozen=True)
class InputSpec:
    """Bir OEM motorunun UI'dan talep ettiği dosya girişi tanımı."""

    key: str
    label: str
    required: bool = True
    file_types: Tuple[str, ...] = ("xlsx", "xls")
    help_text: str = ""
    required_tags: Tuple[str, ...] = ()
    recommended_tags: Tuple[str, ...] = ()


@dataclass
class EngineResult:
    """Tüm OEM motorlarının döndürdüğü standart elleçleme sonucu."""

    df_events: pd.DataFrame
    oem: str
    engine_version: str
    audit: Dict[str, Any] = field(default_factory=dict)
    quality_warnings: List[str] = field(default_factory=list)


@runtime_checkable
class DowntimeEngine(Protocol):
    """Her OEM elleçleme motorunun uyması gereken tek sözleşme."""

    oem: str
    version: str
    ready: bool

    def required_inputs(self) -> List[InputSpec]:
        ...

    def run(
        self,
        inputs: Dict[str, bytes],
        plant_name: Optional[str] = None,
        **options: Any,
    ) -> EngineResult:
        ...


class PlaceholderEngine:
    """Elleçleme kuralları ve golden test verisi henüz tanımlanmamış OEM'ler için güvenli yer tutucu."""

    def __init__(self, oem: str, version: str = "0.0.0-unimplemented"):
        self.oem = oem
        self.version = version
        self.ready = False

    def required_inputs(self) -> List[InputSpec]:
        return []

    def run(
        self,
        inputs: Dict[str, bytes],
        plant_name: Optional[str] = None,
        **options: Any,
    ) -> EngineResult:
        raise NotImplementedError(
            f"'{self.oem}' üreticisi için elleçleme kuralları henüz tanımlanmadı ve doğrulanmadı."
        )


def validate_canonical_schema(df: pd.DataFrame) -> pd.DataFrame:
    """
    Motor çıktısının kanonik sütunları içerdiğini ve temel veri tiplerinin
    (Time from/to datetime, Duration metin, Lost kWh sayısal) temiz olduğunu garanti eder.
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=CANONICAL_COLUMNS)

    out = df.copy()
    missing = [c for c in ["Turbine", "Time from", "Time to"] if c not in out.columns]
    if missing:
        raise ValueError(f"Kanonik şema hatası: zorunlu sütunlar eksik: {missing}")

    out["Turbine"] = out["Turbine"].apply(normalize_turbine_code)
    out["Time from"] = pd.to_datetime(out["Time from"], errors="coerce")
    out["Time to"] = pd.to_datetime(out["Time to"], errors="coerce")

    if "Category" not in out.columns:
        out["Category"] = ""
    if "Event" not in out.columns:
        out["Event"] = ""
    if "Event text" not in out.columns:
        out["Event text"] = ""
    if "Duration" not in out.columns:
        secs = (out["Time to"] - out["Time from"]).dt.total_seconds().clip(lower=0).fillna(0).astype(int)
        out["Duration"] = secs.apply(
            lambda s: f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"
        )
    else:
        out["Duration"] = out["Duration"].astype(str).replace("NaT", "")

    if "Lost kWh" not in out.columns:
        out["Lost kWh"] = 0.0
    else:
        out["Lost kWh"] = pd.to_numeric(out["Lost kWh"], errors="coerce").fillna(0.0)

    return out


def validate_turbine_ownership(
    df_events: pd.DataFrame,
    plant_name: str,
    selected_oem: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, List[str], str]:
    """
    Karar #3: Yüklenen dosyadaki tüm türbinlerin seçilen sahaya ve üreticiye ait olup olmadığını doğrular.
    Uyumsuz tek bir türbin bile varsa (False, invalid_list, hata_mesajı) döner; kısmi işlem yapılmaz.
    """
    if df_events is None or df_events.empty or "Turbine" not in df_events.columns:
        return True, [], ""

    meta = metadata if metadata is not None else load_turbine_metadata()
    plant_meta = meta.get(plant_name, {}) if isinstance(meta, dict) else {}
    if not plant_meta:
        return True, [], ""

    allowed_turbines = set()
    for t_code, t_info in plant_meta.items():
        if not isinstance(t_info, dict):
            continue
        if str(t_info.get("manufacturer", "")).strip().lower() == selected_oem.strip().lower():
            allowed_turbines.add(normalize_turbine_code(t_code))
            desig = str(t_info.get("designation", "")).strip()
            if desig:
                allowed_turbines.add(normalize_turbine_code(desig))

    found_turbines = sorted(
        {
            normalize_turbine_code(t)
            for t in df_events["Turbine"].dropna().astype(str).tolist()
            if str(t).strip()
        }
    )

    invalid = [t for t in found_turbines if t not in allowed_turbines]
    if invalid:
        detail_parts = []
        for t in invalid:
            info = resolve_turbine_meta(plant_meta, t) or plant_meta.get(t)
            if info:
                detail_parts.append(f"{t} ({info.get('manufacturer', 'Bilinmiyor')})")
            else:
                detail_parts.append(f"{t} (Sahada kayıtlı değil)")
        msg = (
            f"Dosyada '{plant_name}' sahasının '{selected_oem}' üreticisine ait olmayan "
            f"türbinler tespit edildi: {', '.join(detail_parts)}. İşlem durduruldu."
        )
        return False, invalid, msg

    return True, [], ""
