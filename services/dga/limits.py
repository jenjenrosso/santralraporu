"""
DGA Standart Limitleri ve Eşik Yapılandırması
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu modüldeki tüm sayısal değerler ilgili standartlara referanslanmıştır.
Detaylı açıklamalar ve güven etiketleri (🔴/🟠/🟡) için docs/DGA_Entegrasyon_ve_Duzeltme_Plani.md
belgesine başvurunuz.
"""

from dataclasses import dataclass, field
from typing import Dict, Tuple, Optional, Any


@dataclass
class IeeeThreshold:
    """IEEE C57.104 D11d Type-1 alarm sınırları: Normal (<n), Dikkat (n..c), Uyarı (>c)."""
    n: float
    c: float


@dataclass
class IecThreshold:
    """IEC 60599 Ek A Tablo A.1 — %90 tipik gaz konsantrasyon aralıkları (ppm)."""
    lo: float
    hi: float


# 1. IEEE C57.104 D11d Varsayılan Limitleri (🟡 sürüm taslak)
IEEE_DEFAULT_THRESHOLDS: Dict[str, IeeeThreshold] = {
    "H2": IeeeThreshold(n=100.0, c=700.0),
    "CH4": IeeeThreshold(n=120.0, c=400.0),
    "CO": IeeeThreshold(n=350.0, c=570.0),
    "C2H6": IeeeThreshold(n=65.0, c=100.0),
    "C2H4": IeeeThreshold(n=50.0, c=100.0),
    "C2H2": IeeeThreshold(n=2.0, c=5.0),
}

# 2. IEC 60599 Tablo A.1 Varsayılan Tipik Konsantrasyon Limitleri (🟡 hafıza teyitli)
IEC_DEFAULT_THRESHOLDS: Dict[str, IecThreshold] = {
    "H2": IecThreshold(lo=50.0, hi=150.0),
    "CH4": IecThreshold(lo=30.0, hi=130.0),
    "C2H6": IecThreshold(lo=20.0, hi=90.0),
    "C2H4": IecThreshold(lo=60.0, hi=280.0),
    "C2H2": IecThreshold(lo=2.0, hi=20.0),
    "CO": IecThreshold(lo=400.0, hi=600.0),
    "CO2": IecThreshold(lo=3800.0, hi=14000.0),
}

# 3. IEC 60599 §5.6 — Hava ile dengede çözünürlük referansı (Alarm limiti değildir)
IEC_AIR_EQUILIBRIUM_REF: Dict[str, float] = {
    "O2": 32000.0,
    "N2": 64000.0,
}

# 4. IEEE C57.104-2008 Tablo 1 — Condition 1-4 Sınırları [C1 üst, C2 üst, C3 üst] (>C3 = C4) (🟠)
# Not: C2H2 satırı [1, 9, 35] 2008 revizyonudur; 1991'de [35, 50, 80] idi.
IEEE_2008_CONDITION_LIMITS: Dict[str, Tuple[float, float, float]] = {
    "H2": (100.0, 700.0, 1800.0),
    "CH4": (120.0, 400.0, 1000.0),
    "C2H2": (1.0, 9.0, 35.0),
    "C2H4": (50.0, 100.0, 200.0),
    "C2H6": (65.0, 100.0, 150.0),
    "CO": (350.0, 570.0, 1400.0),
    "CO2": (2500.0, 4000.0, 10000.0),
    "TDCG": (720.0, 1920.0, 4630.0),
}

# 5. Dörnenburg L1 Sınırları (IEEE C57.104-1991 Tablo 4) (🟠)
DORNENBURG_L1_LIMITS: Dict[str, float] = {
    "H2": 100.0,
    "CH4": 120.0,
    "CO": 350.0,
    "C2H2": 35.0,
    "C2H4": 50.0,
    "C2H6": 65.0,
}

# Yanıcı gazlar (IEEE TDCG kapsamı)
COMBUSTIBLE_GASES = ["H2", "CH4", "CO", "C2H6", "C2H4", "C2H2"]
ALL_GAS_KEYS = ["H2", "CH4", "CO", "CO2", "C2H6", "C2H4", "C2H2", "O2", "N2", "H2O"]


@dataclass
class LimitsConfig:
    """Yönetici tarafından özelleştirilebilen ve Parquet'ye kaydedilen limit yapılandırması."""
    ieee: Dict[str, IeeeThreshold] = field(default_factory=lambda: {k: IeeeThreshold(v.n, v.c) for k, v in IEEE_DEFAULT_THRESHOLDS.items()})
    iec: Dict[str, IecThreshold] = field(default_factory=lambda: {k: IecThreshold(v.lo, v.hi) for k, v in IEC_DEFAULT_THRESHOLDS.items()})
    is_custom: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_custom": self.is_custom,
            "IEEE": {k: {"n": v.n, "c": v.c} for k, v in self.ieee.items()},
            "IEC": {k: {"lo": v.lo, "hi": v.hi} for k, v in self.iec.items()},
        }

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "LimitsConfig":
        if not data or not isinstance(data, dict):
            return cls()
        
        cfg = cls()
        cfg.is_custom = bool(data.get("is_custom", False))
        
        ieee_raw = data.get("IEEE", {})
        if isinstance(ieee_raw, dict):
            for k, val in ieee_raw.items():
                if k in cfg.ieee and isinstance(val, dict):
                    n = float(val.get("n", cfg.ieee[k].n))
                    c = float(val.get("c", cfg.ieee[k].c))
                    cfg.ieee[k] = IeeeThreshold(n=n, c=c)
                    cfg.is_custom = True
        
        iec_raw = data.get("IEC", {})
        if isinstance(iec_raw, dict):
            for k, val in iec_raw.items():
                if k in cfg.iec and isinstance(val, dict):
                    lo = float(val.get("lo", cfg.iec[k].lo))
                    hi = float(val.get("hi", cfg.iec[k].hi))
                    cfg.iec[k] = IecThreshold(lo=lo, hi=hi)
                    cfg.is_custom = True

        return cfg


DEFAULT_LIMITS = LimitsConfig()
