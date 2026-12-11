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
    "TEİAŞ Kaynaklı Duruşlar",
})

# Hem YAT/RCS talimatlarını hem de gerçek şebeke/gerilim arızalarını barındırabilen OEM Utility sınıfları
UTILITY_CATEGORIES = frozenset({
    "Utility",
    "Grid / Utility",
})

import re as _re

# Kademe 1 — kesin harici kısıntı / uzaktan talimat metin desenleri.
# Yalnızca dar kategori + dar metin eşleşmesinde True üretir (Kademe 2'ye dokunulmaz).
# a) Owner + Vestas RCS uzaktan duruşu / güç sıfırlama — DARALTILMIŞ:
#    YALNIZCA `remote pow=0` VEYA metinde açıkça `utility` geçen
#    `pause over RCS` (örn. `Pause over RCS 1 (Utility)`) True döner.
#    `Pause over RCS 13/2/__ (Remote pause by Owner)` gibi tekil türbin
#    durdurmalar kesinlikle False kalır (sahada tekil stop için de kullanılıyor).
_OWNER_RCS_TEXT_REGEX = _re.compile(r"(?i)pause\s+over\s+rcs")
_OWNER_UTILITY_WORD_REGEX = _re.compile(r"(?i)\butility\b")
_OWNER_REMOTE_POW_REGEX = _re.compile(r"(?i)remote\s+pow\s*=\s*0")
# b) Harici kesinti (FCIF ExternalCutOut) — bakım/majör kategorilerinde DEĞİLSE:
_FCIF_EXTERNAL_CUTOUT_REGEX = _re.compile(r"(?i)fcif\s+wtg\s+externalcutout")
_MAINTENANCE_CATEGORY_REGEX = _re.compile(r"(?i)(?:bak[ıi]m|bakim|maintenance|maj[öo]r|major)")
# c) State + Gamesa frekans/aktif güç regülatörü (%100 YAT/PPC).
# NOT: `Stop by OPC` koşulsuz YAT sayılmaz — Kıyıköy'de ilkbahar/sonbahar
# kuş göçü koridor duruşlarında da (Vestas `Pause over RCS 13` ile aynı
# saniyede) kullanıldığı doğrulandı; bu yüzden bu desende YOKTUR.
_STATE_EXTERNAL_STOP_REGEX = _re.compile(
    r"(?i)stop\s+due\s+to\s+active\s*-\s*frequency\s+regulator"
)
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
    - Kademe 1 kesin harici kısıntı (metin kolonu varsa, kategori + metin birlikte):
      a) `Owner` + `remote pow=0` VEYA metinde açıkça `utility` geçen
         `pause over RCS` (örn. `Pause over RCS 1 (Utility)`). `Pause over
         RCS 13/2/__ (Remote pause by Owner)` gibi tekil türbin durdurmalar
         False kalır (sahada tekil stop için de kullanılıyor),
      b) `fcif wtg externalcutout` metni bakım/majör kategorisinde DEĞİLSE
         (örn. `Diğer Türbin Duruşları`, `TEİAŞ Kaynaklı Duruşlar`),
      c) `State` + `stop due to active-frequency regulator`
         (Gamesa frekans/aktif güç regülatörü, %100 YAT/PPC). `Stop by OPC`
         bilerek YOKTUR: Kıyıköy kuş göçü koridor duruşlarında da
         kullanıldığı için koşulsuz YAT yapılmaz,
      Kademe 2'ye dokunulmaz: `HMI WTG Manual Stop`, `Stop by operator`,
      `Windturbine STOP/PAUSE`, tek başına `Pause`, `Şalt Sahası / Nakil Hattı`
      altındaki `Remote stop - Owner`, `New SERVICE state`, `Manufacturer`
      altındaki `Pause over RCS 14`, gerçek elektriksel/mekanik arızalar False kalır.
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

    txt_col = "Event text" if "Event text" in df_event.columns else ("Event" if "Event" in df_event.columns else None)
    if txt_col is None:
        if not is_utility_cat.any():
            return is_explicit_yat
        # Metin kolonu yoksa geriye dönük güvenli varsayılan: Utility kategorisini YAT say
        return is_explicit_yat | is_utility_cat

    txt_s = df_event[txt_col].fillna("").astype(str)
    is_kadem1 = _kadem1_mask(cat_s, txt_s)
    if not is_utility_cat.any():
        return is_explicit_yat | is_kadem1

    is_yat_text = txt_s.str.contains(YAT_EVENT_TEXT_REGEX, na=False).to_numpy(dtype=bool)
    return is_explicit_yat | (is_utility_cat & is_yat_text) | is_kadem1


def _kadem1_mask(cat_s, txt_s):
    """Kademe 1 kesin harici kısıntı: dar kategori + dar metin eşleşmesi (metinsiz kolda boş maske)."""
    import numpy as _np

    n = len(cat_s)
    if txt_s is None:
        return _np.zeros(n, dtype=bool)
    try:
        cat_norm = cat_s.str.strip()
        is_owner = (cat_norm == "Owner").to_numpy(dtype=bool)
        is_state = (cat_norm == "State").to_numpy(dtype=bool)
        has_rcs = txt_s.str.contains(_OWNER_RCS_TEXT_REGEX, na=False).to_numpy(dtype=bool)
        has_util_word = txt_s.str.contains(_OWNER_UTILITY_WORD_REGEX, na=False).to_numpy(dtype=bool)
        has_pow = txt_s.str.contains(_OWNER_REMOTE_POW_REGEX, na=False).to_numpy(dtype=bool)
        is_fcif = txt_s.str.contains(_FCIF_EXTERNAL_CUTOUT_REGEX, na=False).to_numpy(dtype=bool)
        is_maint_cat = cat_s.str.contains(_MAINTENANCE_CATEGORY_REGEX, na=False).to_numpy(dtype=bool)
        is_owner_rcs = is_owner & ((has_rcs & has_util_word) | has_pow)
        is_fcif_non_maint = is_fcif & (~is_maint_cat)
        is_state_stop = (is_state & txt_s.str.contains(_STATE_EXTERNAL_STOP_REGEX, na=False).to_numpy(dtype=bool))
        return is_owner_rcs | is_fcif_non_maint | is_state_stop
    except Exception:
        return _np.zeros(n, dtype=bool)


def split_utility_and_yat_categories(df_event):
    """Grafik ve pasta kırılımı için YAT/RCS talimatı olaylarını ayrı kategoriye böler.

    `is_yat_dispatch_event_mask` True olup `YAT_EXPLICIT_CATEGORIES` içinde OLMAYAN
    satırlar (Utility, Owner, State, Diğer Türbin Duruşları içinden yakalanan kesin
    YAT/RCS/OPC/ExternalCutOut kayıtları) `'YAT / RCS (Talimat)'` olarak etiketlenir;
    şebeke gerilim/frekans/diğer `Utility` olayları `'Utility'` olarak kalır.
    `YAT_EXPLICIT_CATEGORIES` üyeleri kendi açık kategori adını korur.
    """
    import numpy as _np
    import pandas as _pd

    if df_event is None or getattr(df_event, "empty", True) or "Category" not in df_event.columns:
        return _pd.Series([], dtype=object)

    cat_out = df_event["Category"].astype(str).copy()
    is_yat = _np.asarray(is_yat_dispatch_event_mask(df_event), dtype=bool)
    if len(is_yat) == len(cat_out) and bool(is_yat.any()):
        is_explicit = cat_out.isin(YAT_EXPLICIT_CATEGORIES).to_numpy(dtype=bool)
        cat_out.loc[(~is_explicit) & is_yat] = "YAT / RCS (Talimat)"
    return cat_out

