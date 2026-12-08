"""
Domain Enumerations
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

from enum import Enum

class UserRole(str, Enum):
    ADMIN = "Sistem Yöneticisi"
    MANAGER = "Santral Müdürü"
    ENGINEER = "Mühendis / Uzman"
    OPERATOR = "Teknisyen / Operatör"
    VIEWER = "Kullanıcı"

class ModuleName(str, Enum):
    HUB = "hub"
    TURBINE = "turbine"
    OPERATIONS = "operations"
    ANALYSIS = "analysis"
    INVENTORY = "inventory"
    FORECAST = "forecast"
    OEM_LOSS = "oem_loss"

class EventCategory(str, Enum):
    DOWNTIME = "Downtime (Arıza/Duruş)"
    CURTAILMENT = "Curtailment (YAT/Kısıntı)"
    INTERNAL_DERATE = "Dahili Derate"
    MICRO_DOWN = "Mikro Duruş"
    NORMAL = "Normal Çalışma"

class ActionStatus(str, Enum):
    OPEN = "Açık"
    IN_PROGRESS = "İnceleniyor"
    RESOLVED = "Çözüldü"
    CLOSED = "Kapatıldı"

class AnomalySeverity(str, Enum):
    LOW = "Düşük"
    MEDIUM = "Orta"
    HIGH = "Yüksek"
    CRITICAL = "Kritik"

class DensityCorrectionMode(str, Enum):
    ACTIVE = "IEC_ACTIVE"
    STANDARD = "STANDARD_OFF"

class DerateState(int, Enum):
    NORMAL = 0
    CURTAILMENT = 1
    INTERNAL_DERATE = 2


# Kanonik harici şebeke / TEİAŞ / YAT duruş kategorileri (tüm OEM motorları: Vestas, GE, Nordex)
EXTERNAL_GRID_CATEGORIES = frozenset({
    "Utility",
    "Demand / Harici Kısıtlama (TEİAŞ/YAT)",
    "TEİAŞ Kaynaklı Duruşlar (YAT Talimatı)",
    "Grid / Utility",
})

# Kategori bazında doğrudan YAT / TEİAŞ talimatı olan sınıflar (GE, Siemens, Nordex)
YAT_EXPLICIT_CATEGORIES = frozenset({
    "Demand / Harici Kısıtlama (TEİAŞ/YAT)",
    "TEİAŞ Kaynaklı Duruşlar (YAT Talimatı)",
})

# Hem YAT/RCS talimatlarını hem de gerçek şebeke/gerilim arızalarını barındırabilen OEM Utility sınıfları
UTILITY_CATEGORIES = frozenset({
    "Utility",
    "Grid / Utility",
})

import re as _re

# Vestas / GE / Siemens / Nordex YAT / RCS uzaktan durdurma metin desenleri
# (Grid volt, High voltage, Frequency error, Emergency, GearOil vb. YAT dışı Utility olayları eşleşmez.)
YAT_EVENT_TEXT_REGEX = _re.compile(
    r"(?i)(?:"
    r"pause\s+over\s+rcs"
    r"|remote\s+pow\s*=\s*0"
    r"|demand\s+to\s+stop\s+by\s+an\s+external\s+device"
    r"|fcif\s+wtg\s+externalcutout"
    r"|remote\s+stop\s*-\s*owner"
    r"|\byat\b"
    r"|curtailment"
    r"|te[iİı]a[sş]"
    r")"
)


def is_yat_dispatch_event_mask(df_event):
    """Yalnızca gerçek YAT / RCS / TEİAŞ talimatı olaylarını işaretleyen kanonik boolean maske.

    - `YAT_EXPLICIT_CATEGORIES` içindeki tüm satırlar True döner.
    - `UTILITY_CATEGORIES` (`Utility`, `Grid / Utility`) içindeki satırlardan yalnızca
      `Event text` / `Event` alanı YAT/RCS talimatı olanlar (`Pause over RCS ...`,
      `Remote Pow=0,Reactive possible` vb.) True döner.
    - `Utility` altındaki şebeke gerilim/frekans kesintileri ve diğer arızalar
      (`Grid volt above stop lim`, `High voltage`, `Frequency error`, `GearOil`, `Emergency` vb.)
      False döner ve `Toplam Duruş` (`Down_Hours`) + `Arıza Duruş Kaybı` kapsamında kalır.
    """
    import numpy as _np

    if df_event is None or getattr(df_event, "empty", True):
        return _np.zeros(0, dtype=bool)
    n = len(df_event)
    if "Category" not in df_event.columns:
        return _np.zeros(n, dtype=bool)

    cat_s = df_event["Category"].astype(str)
    is_explicit_yat = cat_s.isin(YAT_EXPLICIT_CATEGORIES).to_numpy(dtype=bool)
    is_utility_cat = cat_s.isin(UTILITY_CATEGORIES).to_numpy(dtype=bool)
    if not is_utility_cat.any():
        return is_explicit_yat

    txt_col = "Event text" if "Event text" in df_event.columns else ("Event" if "Event" in df_event.columns else None)
    if txt_col is None:
        # Metin kolonu yoksa geriye dönük güvenli varsayılan: Utility kategorisini YAT say
        return is_explicit_yat | is_utility_cat

    txt_s = df_event[txt_col].fillna("").astype(str)
    is_yat_text = txt_s.str.contains(YAT_EVENT_TEXT_REGEX, na=False).to_numpy(dtype=bool)
    return is_explicit_yat | (is_utility_cat & is_yat_text)


def split_utility_and_yat_categories(df_event):
    """Grafik ve pasta kırılımı için `Utility` altındaki YAT/RCS olaylarını ayrı kategoriye böler.

    `Category == 'Utility'` olup YAT/RCS talimatı olan satırlar `'YAT / RCS (Talimat)'` olarak
    etiketlenir; şebeke gerilim/frekans/diğer `Utility` olayları `'Utility'` olarak kalır.
    """
    import pandas as _pd

    if df_event is None or getattr(df_event, "empty", True) or "Category" not in df_event.columns:
        return _pd.Series([], dtype=object)

    cat_out = df_event["Category"].astype(str).copy()
    is_yat = is_yat_dispatch_event_mask(df_event)
    is_util = cat_out.isin(UTILITY_CATEGORIES).to_numpy(dtype=bool)
    cat_out.loc[is_util & is_yat] = "YAT / RCS (Talimat)"
    return cat_out

