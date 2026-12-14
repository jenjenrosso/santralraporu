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

# Çevresel duruş kırılım kategorileri (Utility Emre Amadelik dışına çıkarılmaz;
# yalnızca Arıza ve Duruş Analizi pasta/Gantt kırılımında ayrı görünür).
BAT_SHIELD_CATEGORY = "Yarasa Koruması (Bat Shield)"
BIRD_MIGRATION_CATEGORY = "Kuş Göçü Duruşu"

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

# Yarasa koruması metin desenleri (kanonik, saf, vektörel):
#  1) Gamesa: `WTG paused by Bat Shield`
#  2) Vestas Kıyıköy: `SWDS Low Wind: X.Xm/s dir:YYY`
# `SWDS High Wind` ve `UPS Battery` / `HubSafetySystem Batt` bilerek eşleşmez.
_BAT_SHIELD_REGEX = _re.compile(r"(?i)bat\s*shield")
_SWDS_LOW_WIND_REGEX = _re.compile(r"(?i)\bswds\s+low\s+wind\b")

# Kuş göçü tam-duruş aday desenleri (yalnızca tam duruş; derate/regülatör asla aday olamaz):
#  Gamesa: `Stop by OPC` | Vestas: `Pause over RCS 13`
_GAMESA_OPC_REGEX = _re.compile(r"(?i)stop\s+by\s+opc")
_VESTAS_RCS13_REGEX = _re.compile(r"(?i)pause\s+over\s+rcs\s*13\b")


def is_bat_shield_event_mask(df_event):
    """Yarasa koruması duruşlarını işaretleyen kanonik boolean maske.

    `Event text` (yoksa `Event`) alanında `bat shield` veya `SWDS Low Wind`
    geçen satırlar True döner. `SWDS High Wind` (yüksek rüzgar/sektör yönetimi)
    ve `UPS Battery` / `HubSafetySystem Batt` kesinlikle False kalır.
    Metin kolonu yoksa veya tablo boşsa tamamı False döner.
    """
    import numpy as _np

    if df_event is None or getattr(df_event, "empty", True):
        return _np.zeros(0, dtype=bool)
    n = len(df_event)
    txt_col = "Event text" if "Event text" in df_event.columns else ("Event" if "Event" in df_event.columns else None)
    if txt_col is None:
        return _np.zeros(n, dtype=bool)
    try:
        txt_s = df_event[txt_col].fillna("").astype(str)
        m1 = txt_s.str.contains(_BAT_SHIELD_REGEX, na=False).to_numpy(dtype=bool)
        m2 = txt_s.str.contains(_SWDS_LOW_WIND_REGEX, na=False).to_numpy(dtype=bool)
        return (m1 | m2)
    except Exception:
        return _np.zeros(n, dtype=bool)


def _bird_scada_time_col(df_scada):
    """SCADA zaman kolonunu kanonik öncelikle çözer (PCTimeStamp öncelikli)."""
    for _c in ("PCTimeStamp", "Timestamp", "Time", "Time from", "time", "timestamp"):
        if _c in df_scada.columns:
            return _c
    return None


def _apply_bird_scada_veto(df_event, df_scada, result, dur_arr, t_from):
    """Kuş adaylarında SCADA tam-duruş doğrulaması: kısıtlı çalışanı ele.

    - Uzun duruşlar (`dur >= 10 dk`): olay aralığındaki SCADA diliminde
      `ActivePower_kW > 50` varsa veto (türbin gerçekten durmamış).
    - Kısıtlı çalışma geçişi (tüm adaylar): olayın bulunduğu 10 dk dilimde
      `ActivePower_kW > 50` VE `50 < ActivePowerLimit_kW < 3000` varsa veto
      (kısmi curtailment altında çalışıyor, tam durmamış).
    Saf yardımcıdır; hata durumunda `result` aynen döner.
    """
    import numpy as _np
    import pandas as _pd

    try:
        if result is None or not bool(_np.asarray(result, dtype=bool).any()):
            return result
        tcol = _bird_scada_time_col(df_scada)
        if tcol is None or "Turbine" not in df_scada.columns or "Turbine" not in df_event.columns:
            return result
        has_limit = "ActivePowerLimit_kW" in df_scada.columns
        sc_time = _pd.to_datetime(df_scada[tcol], errors="coerce")
        sc_turb = df_scada["Turbine"].astype(str).to_numpy()
        sc_pow = _pd.to_numeric(df_scada["ActivePower_kW"], errors="coerce").to_numpy(dtype=float)
        sc_lim = _pd.to_numeric(df_scada["ActivePowerLimit_kW"], errors="coerce").to_numpy(dtype=float) if has_limit else None
        ok_sc = sc_time.notna().to_numpy(dtype=bool)
        if not bool(ok_sc.any()):
            return result
        sc_ns_all = sc_time.to_numpy(dtype="datetime64[ns]").astype("int64")
        # Türbin bazında sıralı dizinler (dar zaman filtresi searchsorted ile)
        out = _np.asarray(result, dtype=bool).copy()
        ev_turb = df_event["Turbine"].astype(str).to_numpy()
        ev_idx_all = _np.flatnonzero(out)
        # Time to çözümü (yoksa start + süre)
        if "Time to" in df_event.columns:
            t_to = _pd.to_datetime(df_event["Time to"], errors="coerce")
            t_to_ns = t_to.to_numpy(dtype="datetime64[ns]").astype("int64")
            t_to_ok = t_to.notna().to_numpy(dtype=bool)
        else:
            t_to_ns = None
            t_to_ok = _np.zeros(len(df_event), dtype=bool)
        t_from_ns = t_from.to_numpy(dtype="datetime64[ns]").astype("int64")
        t_from_ok = t_from.notna().to_numpy(dtype=bool)
        dur = _np.asarray(dur_arr, dtype=float)

        for _turb in _pd.unique(ev_turb[ev_idx_all]):
            _e_sel = ev_idx_all[ev_turb[ev_idx_all] == _turb]
            _s_sel = _np.flatnonzero(ok_sc & (sc_turb == _turb))
            if len(_s_sel) == 0:
                continue
            _ord = _np.argsort(sc_ns_all[_s_sel], kind="mergesort")
            _s_sorted = _s_sel[_ord]
            _st = sc_ns_all[_s_sorted]
            _sp = sc_pow[_s_sorted]
            _sl = sc_lim[_s_sorted] if sc_lim is not None else None
            for _ei in _e_sel:
                if not bool(t_from_ok[_ei]):
                    continue
                _s_ns = int(t_from_ns[_ei])
                _d = float(dur[_ei]) if _ei < len(dur) else float("nan")
                if not _np.isfinite(_d):
                    continue
                # Bitiş: Time to geçerliyse o, yoksa start + süre
                if t_to_ns is not None and bool(t_to_ok[_ei]) and int(t_to_ns[_ei]) > _s_ns:
                    _e_ns = int(t_to_ns[_ei])
                else:
                    _e_ns = _s_ns + int(round(_d * 60.0 * 1_000_000_000))
                # 1) Uzun duruş tam-duruş kontrolü
                if _d >= 10.0:
                    _l = int(_np.searchsorted(_st, _s_ns, side="left"))
                    _r = int(_np.searchsorted(_st, _e_ns, side="right"))
                    if _r > _l and bool(_np.nanmax(_sp[_l:_r] > 50.0)):
                        out[_ei] = False
                        continue
                # 2) Kısıtlı çalışma geçiş elemesi (bulunduğu 10 dk dilim)
                if _sl is not None:
                    _f0 = (_s_ns // 600_000_000_000) * 600_000_000_000
                    _f1 = _f0 + 600_000_000_000
                    _l2 = int(_np.searchsorted(_st, _f0, side="left"))
                    _r2 = int(_np.searchsorted(_st, _f1, side="left"))
                    if _r2 > _l2:
                        _pw = _sp[_l2:_r2]
                        _lm = _sl[_l2:_r2]
                        _hit = (_pw > 50.0) & _np.isfinite(_lm) & (_lm > 50.0) & (_lm < 3000.0)
                        if bool(_np.any(_hit)):
                            out[_ei] = False
        return out
    except Exception:
        return result


def is_bird_migration_event_mask(df_event, df_scada=None):
    """Kıyıköy çapraz-OEM manuel kuş göçü duruşlarını işaretleyen kanonik maske.

    Yalnızca tam duruş adayları (Gamesa `Stop by OPC`, Vestas `Pause over
    RCS 13`) değerlendirilir; kısmi derate/regülatör olayları asla aday olamaz.
    Şartlar (tümü birlikte): göç ayları `{3,4,5,8,9,10}`, gündüz `07–19`,
    `0 < süre <= 120 dk`, `±120 sn` penceresinde en az `3` Gamesa + `3`
    Vestas birlikte başlangıcı (`O(N log N)` vektörel `searchsorted`).
    Gerekli kolonlar yoksa veya tek OEM sahaysa tamamı False döner.
    `df_scada` verilip `ActivePower_kW` varsa tam-duruş doğrulaması uygulanır;
    `None` ise event-bazlı kural geriye dönük uyumlu çalışır.
    """
    import numpy as _np
    import pandas as _pd

    if df_event is None or getattr(df_event, "empty", True):
        return _np.zeros(0, dtype=bool)
    n = len(df_event)
    if "Time from" not in df_event.columns or "Turbine" not in df_event.columns:
        return _np.zeros(n, dtype=bool)
    txt_col = "Event text" if "Event text" in df_event.columns else ("Event" if "Event" in df_event.columns else None)
    if txt_col is None:
        return _np.zeros(n, dtype=bool)
    has_timeto = "Time to" in df_event.columns
    has_dur = "Duration (Min)" in df_event.columns
    if not has_timeto and not has_dur:
        return _np.zeros(n, dtype=bool)
    try:
        txt_s = df_event[txt_col].fillna("").astype(str)
        is_gamesa = txt_s.str.contains(_GAMESA_OPC_REGEX, na=False).to_numpy(dtype=bool)
        is_vestas = txt_s.str.contains(_VESTAS_RCS13_REGEX, na=False).to_numpy(dtype=bool)
        is_cand = is_gamesa | is_vestas
        if not bool(is_cand.any()):
            return _np.zeros(n, dtype=bool)
        if not bool(is_gamesa.any()) or not bool(is_vestas.any()):
            return _np.zeros(n, dtype=bool)

        t_from = _pd.to_datetime(df_event["Time from"], errors="coerce")
        if has_dur:
            dur = _pd.to_numeric(df_event["Duration (Min)"], errors="coerce").to_numpy(dtype=float)
            if has_timeto:
                try:
                    _t_to = _pd.to_datetime(df_event["Time to"], errors="coerce")
                    _calc = (_t_to - t_from).dt.total_seconds().to_numpy(dtype=float) / 60.0
                    _need = (~_np.isfinite(dur)) | (dur <= 0)
                    _use = _need & _np.isfinite(_calc) & (_calc > 0)
                    if bool(_use.any()):
                        dur = dur.copy()
                        dur[_use] = _calc[_use]
                except Exception:
                    pass
        else:
            _t_to = _pd.to_datetime(df_event["Time to"], errors="coerce")
            dur = (_t_to - t_from).dt.total_seconds().to_numpy(dtype=float) / 60.0

        months = t_from.dt.month.to_numpy(dtype=float)
        hours = t_from.dt.hour.to_numpy(dtype=float)
        month_ok = _np.array([(m in (3, 4, 5, 8, 9, 10)) for m in months], dtype=bool)
        hour_ok = _np.isfinite(hours) & (hours >= 7) & (hours <= 19)
        dur_ok = _np.isfinite(dur) & (dur > 0) & (dur <= 120.0)
        eligible = is_cand & month_ok & hour_ok & dur_ok & t_from.notna().to_numpy(dtype=bool)
        if not bool(eligible.any()):
            return _np.zeros(n, dtype=bool)

        elig_g = eligible & is_gamesa
        elig_v = eligible & is_vestas
        if not bool(elig_g.any()) or not bool(elig_v.any()):
            return _np.zeros(n, dtype=bool)

        t_ns = t_from.to_numpy(dtype="datetime64[ns]").astype("int64")
        g_times = _np.sort(t_ns[elig_g])
        v_times = _np.sort(t_ns[elig_v])
        q = t_ns[eligible]
        win = 120 * 1_000_000_000
        cg = _np.searchsorted(g_times, q + win, side="right") - _np.searchsorted(g_times, q - win, side="left")
        cv = _np.searchsorted(v_times, q + win, side="right") - _np.searchsorted(v_times, q - win, side="left")
        sync_elig = (cg >= 3) & (cv >= 3)
        result = _np.zeros(n, dtype=bool)
        elig_idx = _np.flatnonzero(eligible)
        result[elig_idx[sync_elig]] = True

        if df_scada is not None and not getattr(df_scada, "empty", True) and "ActivePower_kW" in df_scada.columns:
            try:
                result = _apply_bird_scada_veto(df_event, df_scada, result, dur, t_from)
            except Exception:
                pass
        return result
    except Exception:
        return _np.zeros(n, dtype=bool)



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
        _base = is_explicit_yat | is_kadem1
    else:
        is_yat_text = txt_s.str.contains(YAT_EVENT_TEXT_REGEX, na=False).to_numpy(dtype=bool)
        _base = is_explicit_yat | (is_utility_cat & is_yat_text) | is_kadem1

    # UTILITY EMRE AMADELİK KİLİDİ: Yarasa Koruması ve Kuş Göçü duruşları
    # kesinlikle YAT sayılmaz (Down_Hours / Down_Loss ve Availability içinde kalır).
    try:
        _bat = _np.asarray(is_bat_shield_event_mask(df_event), dtype=bool)
        if len(_bat) == len(_base) and bool(_bat.any()):
            _base = _base & (~_bat)
    except Exception:
        pass
    try:
        _bird = _np.asarray(is_bird_migration_event_mask(df_event, df_scada=None), dtype=bool)
        if len(_bird) == len(_base) and bool(_bird.any()):
            _base = _base & (~_bird)
    except Exception:
        pass
    return _base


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


def split_utility_and_yat_categories(df_event, df_scada=None):
    """Grafik ve pasta kırılımı için YAT/RCS + çevresel kategori ayrımı yapar.

    Öncelik sırası:
      1. `YAT_EXPLICIT_CATEGORIES` kendi adını korur;
         `(~explicit) & is_yat_dispatch_event_mask` → `'YAT / RCS (Talimat)'`.
      2. Kalanlar içinden `is_bat_shield_event_mask` → `'Yarasa Koruması (Bat Shield)'`.
      3. Kalanlar içinden `is_bird_migration_event_mask(df_event, df_scada)` →
         `'Kuş Göçü Duruşu'`.
      4. Diğer satırlar ham `Category` değerini korur (`Majör Komponent Hasarı`
         dahil hiçbir majör/ariza kategorisi ezilmez).

    Yarasa ve kuş duruşları Utility Emre Amadelik / Down hesaplarından
    çıkarılmaz; yalnızca kırılım görünürlüğü için ayrıştırılır.
    """
    import numpy as _np
    import pandas as _pd

    if df_event is None or getattr(df_event, "empty", True) or "Category" not in df_event.columns:
        return _pd.Series([], dtype=object)

    cat_out = df_event["Category"].astype(str).copy()
    is_yat = _np.asarray(is_yat_dispatch_event_mask(df_event), dtype=bool)
    m_bat_assign = _np.zeros(len(cat_out), dtype=bool)
    if len(is_yat) == len(cat_out) and bool(is_yat.any()):
        is_explicit = cat_out.isin(YAT_EXPLICIT_CATEGORIES).to_numpy(dtype=bool)
        yat_assign = ((~is_explicit) & is_yat)
        cat_out.loc[yat_assign] = "YAT / RCS (Talimat)"
    else:
        is_explicit = cat_out.isin(YAT_EXPLICIT_CATEGORIES).to_numpy(dtype=bool)
        yat_assign = _np.zeros(len(cat_out), dtype=bool)
    try:
        is_bat = _np.asarray(is_bat_shield_event_mask(df_event), dtype=bool)
        if len(is_bat) == len(cat_out) and bool(is_bat.any()):
            rem = (~is_explicit) & (~yat_assign)
            m_bat_assign = rem & is_bat
            if bool(m_bat_assign.any()):
                cat_out.loc[m_bat_assign] = BAT_SHIELD_CATEGORY
    except Exception:
        m_bat_assign = _np.zeros(len(cat_out), dtype=bool)
    try:
        is_bird = _np.asarray(is_bird_migration_event_mask(df_event, df_scada=df_scada), dtype=bool)
        if len(is_bird) == len(cat_out) and bool(is_bird.any()):
            rem2 = (~is_explicit) & (~yat_assign) & (~m_bat_assign)
            m_bird = rem2 & is_bird
            if bool(m_bird.any()):
                cat_out.loc[m_bird] = BIRD_MIGRATION_CATEGORY
    except Exception:
        pass
    return cat_out

