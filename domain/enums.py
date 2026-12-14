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

    Kenar/geçiş dilimi korumalı:
    - Kural 1 (uzun duruş, `dur >= 12 dk`): yalnızca olayın **tam iç** 10 dk
      dilimlerine (`[s_ns + 600sn, e_ns]`, kenar dilimler hariç) bakılır. İç dilim
      varsa ve sonlu güç değerlerinin **minimumu** `> 50.0 kW` ise veto edilir
      (türbin olay boyunca tek bir tam dilimde bile durmamış). Tek geçiş dilimi
      yüzünden gerçek duruş veto edilmez.
    - Kural 2 (kısa kısıtlı geçiş, `dur < 10 dk`): olayın kendi geçiş dilimindeki
      limite DEĞİL (3600→0 ortalaması tuzağı), **önceki** (`[f0-600sn, f0)`) VE
      **sonraki** (`(c0, c0+600sn]`) komşu dilimlere bakılır
      (`f0 = floor_10m(s)`, `c0 = ceil_10m(e)`). Olay dilimlerinde
      (`[f0, c0]`) güç hiç `<= 50 kW`'a inmemişse VE her iki komşu dilimde de
      sürekli kısmi güç limiti (`50 < lim < 3000`) varsa veto edilir.
    Hız: SCADA en başta yalnızca aday olayların takvim günlerine daraltılır.
    Saf yardımcıdır; hata durumunda `result` aynen döner.
    """
    import numpy as _np
    import pandas as _pd

    _DAY_NS = 86_400_000_000_000
    _BIN_NS = 600_000_000_000
    try:
        out0 = _np.asarray(result, dtype=bool)
        if not bool(out0.any()):
            return result
        tcol = _bird_scada_time_col(df_scada)
        if tcol is None or "Turbine" not in df_scada.columns or "Turbine" not in df_event.columns:
            return result
        has_limit = "ActivePowerLimit_kW" in df_scada.columns
        try:
            _ev_ns_full = t_from.to_numpy(dtype="datetime64[ns]").astype("int64")
        except Exception:
            _ev_ns_full = _pd.to_datetime(t_from, errors="coerce").to_numpy(dtype="datetime64[ns]").astype("int64")
        _ev_ok = t_from.notna().to_numpy(dtype=bool) & out0
        if not bool(_ev_ok.any()):
            return result
        cand_days = _np.unique((_ev_ns_full[_ev_ok] // _DAY_NS) * _DAY_NS)

        _scol = df_scada[tcol]
        try:
            if _pd.api.types.is_datetime64_any_dtype(_scol):
                sc_time = _scol
            else:
                sc_time = _pd.to_datetime(_scol, errors="coerce")
        except Exception:
            sc_time = _pd.to_datetime(_scol, errors="coerce")
        try:
            sc_ns_full = sc_time.to_numpy(dtype="datetime64[ns]").astype("int64")
        except Exception:
            return result
        sc_ok_full = sc_time.notna().to_numpy(dtype=bool)
        if not bool(sc_ok_full.any()):
            return result
        sc_day_full = (sc_ns_full // _DAY_NS) * _DAY_NS
        keep = sc_ok_full & _np.isin(sc_day_full, cand_days)
        if not bool(keep.any()):
            return result
        _kidx = _np.flatnonzero(keep)
        try:
            sc_turb = df_scada["Turbine"].iloc[_kidx].astype(str).to_numpy()
        except Exception:
            return result
        try:
            sc_pow = _pd.to_numeric(df_scada["ActivePower_kW"].iloc[_kidx], errors="coerce").to_numpy(dtype=float)
        except Exception:
            return result
        sc_lim = None
        if has_limit:
            try:
                sc_lim = _pd.to_numeric(df_scada["ActivePowerLimit_kW"].iloc[_kidx], errors="coerce").to_numpy(dtype=float)
            except Exception:
                sc_lim = None
        sc_ns_all = sc_ns_full[_kidx]
        # Türbin bazında sıralı dizinler (dar zaman filtresi searchsorted ile)
        out = out0.copy()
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
        t_from_ns = _ev_ns_full
        t_from_ok = t_from.notna().to_numpy(dtype=bool)
        dur = _np.asarray(dur_arr, dtype=float)

        for _turb in _pd.unique(ev_turb[ev_idx_all]):
            _e_sel = ev_idx_all[ev_turb[ev_idx_all] == _turb]
            _s_sel = _np.flatnonzero(sc_turb == _turb)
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
                # Kural 1 — Uzun duruş tam-duruş kontrolü (tam iç dilimler)
                if _d >= 12.0:
                    _l = int(_np.searchsorted(_st, _s_ns + _BIN_NS, side="left"))
                    _r = int(_np.searchsorted(_st, _e_ns, side="right"))
                    if _r > _l:
                        _win = _sp[_l:_r]
                        _fin = _win[_np.isfinite(_win)]
                        if len(_fin) > 0 and bool(_np.min(_fin) > 50.0):
                            out[_ei] = False
                            continue
                # Kural 2 — Kısa kısıtlı çalışma geçiş vetosu (komşu dilimler)
                if _d < 10.0 and _sl is not None:
                    _f0 = (_s_ns // _BIN_NS) * _BIN_NS
                    _c0 = ((_e_ns + _BIN_NS - 1) // _BIN_NS) * _BIN_NS
                    _le = int(_np.searchsorted(_st, _f0, side="left"))
                    _re = int(_np.searchsorted(_st, _c0, side="right"))
                    if _re <= _le:
                        continue
                    _evp = _sp[_le:_re]
                    _evf = _evp[_np.isfinite(_evp)]
                    if len(_evf) == 0 or not bool(_np.min(_evf) > 50.0):
                        continue
                    _l1 = int(_np.searchsorted(_st, _f0 - _BIN_NS, side="left"))
                    _r1 = int(_np.searchsorted(_st, _f0, side="left"))
                    _l2 = int(_np.searchsorted(_st, _c0, side="right"))
                    _r2 = int(_np.searchsorted(_st, _c0 + _BIN_NS, side="right"))
                    _prev_ok = False
                    if _r1 > _l1:
                        _pp = _sp[_l1:_r1]
                        _pl = _sl[_l1:_r1]
                        _prev_ok = bool(_np.any((_pp > 50.0) & _np.isfinite(_pl) & (_pl > 50.0) & (_pl < 3000.0)))
                    _next_ok = False
                    if _r2 > _l2:
                        _npw = _sp[_l2:_r2]
                        _nl = _sl[_l2:_r2]
                        _next_ok = bool(_np.any((_npw > 50.0) & _np.isfinite(_nl) & (_nl > 50.0) & (_nl < 3000.0)))
                    if _prev_ok and _next_ok:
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
        month_ok = _np.isin(months, [3, 4, 5, 8, 9, 10])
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
        win = 120 * 1_000_000_000

        def _cross_sync(base_mask):
            _base = _np.asarray(base_mask, dtype=bool)
            if not bool(_base.any()):
                return _np.zeros(n, dtype=bool)
            _bg = _base & is_gamesa
            _bv = _base & is_vestas
            if not bool(_bg.any()) or not bool(_bv.any()):
                return _np.zeros(n, dtype=bool)
            _gt = _np.sort(t_ns[_bg])
            _vt = _np.sort(t_ns[_bv])
            _q = t_ns[_base]
            _cg = _np.searchsorted(_gt, _q + win, side="right") - _np.searchsorted(_gt, _q - win, side="left")
            _cv = _np.searchsorted(_vt, _q + win, side="right") - _np.searchsorted(_vt, _q - win, side="left")
            _sync = (_cg >= 3) & (_cv >= 3)
            _res = _np.zeros(n, dtype=bool)
            _idx = _np.flatnonzero(_base)
            _res[_idx[_sync]] = True
            return _res

        result = _cross_sync(eligible)

        if df_scada is not None and not getattr(df_scada, "empty", True) and "ActivePower_kW" in df_scada.columns:
            try:
                result = _apply_bird_scada_veto(df_event, df_scada, result, dur, t_from)
                # Veto sonrası çapraz-OEM re-sync: Vestas'ı veto edilen saatlerde
                # yetim kalan Gamesa satırları da otomatik elenir.
                try:
                    result = _cross_sync(result)
                except Exception:
                    pass
            except Exception:
                pass
        return result
    except Exception:
        return _np.zeros(n, dtype=bool)



def _is_yat_dispatch_event_mask_fast(df_event, precomputed_bat=None):
    """split_utility_and_yat_categories için tek-geçişli hızlı YAT maskesi.

    `is_yat_dispatch_event_mask` ile %100 birebir aynı boolean sonucu üretir,
    ancak önceden hesaplanan `precomputed_bat` maskesini paylaşır ve `_base=True`
    satırlarında kuş metin adayı yoksa kuş taramasını gereksiz yere çalıştırmaz.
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
        return is_explicit_yat | is_utility_cat

    txt_s = df_event[txt_col].fillna("").astype(str)
    is_kadem1 = _kadem1_mask(cat_s, txt_s)
    if not is_utility_cat.any():
        _base = is_explicit_yat | is_kadem1
    else:
        is_yat_text = _np.zeros(n, dtype=bool)
        is_yat_text[is_utility_cat] = txt_s.iloc[_np.flatnonzero(is_utility_cat)].str.contains(
            YAT_EVENT_TEXT_REGEX, na=False
        ).to_numpy(dtype=bool)
        _base = is_explicit_yat | is_yat_text | is_kadem1

    if not bool(_base.any()):
        return _base

    try:
        if precomputed_bat is not None and len(precomputed_bat) == len(_base):
            _bat = _np.asarray(precomputed_bat, dtype=bool)
        else:
            _bat = _np.asarray(is_bat_shield_event_mask(df_event), dtype=bool)
        if len(_bat) == len(_base) and bool(_bat.any()):
            _base = _base & (~_bat)
    except Exception:
        pass
    if not bool(_base.any()):
        return _base
    try:
        _b_idx = _np.flatnonzero(_base)
        _b_txt = txt_s.iloc[_b_idx]
        _has_bird_overlap = bool(
            _b_txt.str.contains(_GAMESA_OPC_REGEX, na=False).any()
            or _b_txt.str.contains(_VESTAS_RCS13_REGEX, na=False).any()
        )
        if _has_bird_overlap:
            _bird = _np.asarray(is_bird_migration_event_mask(df_event, df_scada=None), dtype=bool)
            if len(_bird) == len(_base) and bool(_bird.any()):
                _base = _base & (~_bird)
    except Exception:
        pass
    return _base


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
    """Kademe 1 kesin harici kısıntı: dar kategori + dar metin eşleşmesi (yalnızca ilgili alt-kümelerde regex)."""
    import numpy as _np

    n = len(cat_s)
    if txt_s is None or n == 0:
        return _np.zeros(n, dtype=bool)
    try:
        cat_norm = cat_s.str.strip()
        is_owner = (cat_norm == "Owner").to_numpy(dtype=bool)
        is_state = (cat_norm == "State").to_numpy(dtype=bool)

        out = _np.zeros(n, dtype=bool)

        if bool(is_owner.any()):
            _oi = _np.flatnonzero(is_owner)
            _ot = txt_s.iloc[_oi]
            _rcs = _ot.str.contains(_OWNER_RCS_TEXT_REGEX, na=False).to_numpy(dtype=bool)
            _pow = _ot.str.contains(_OWNER_REMOTE_POW_REGEX, na=False).to_numpy(dtype=bool)
            _hit_o = _pow.copy()
            if bool(_rcs.any()):
                _util = _ot.iloc[_np.flatnonzero(_rcs)].str.contains(_OWNER_UTILITY_WORD_REGEX, na=False).to_numpy(dtype=bool)
                _hit_o[_np.flatnonzero(_rcs)] |= _util
            if bool(_hit_o.any()):
                out[_oi[_hit_o]] = True

        if bool(is_state.any()):
            _si = _np.flatnonzero(is_state)
            _st = txt_s.iloc[_si]
            _hit_s = _st.str.contains(_STATE_EXTERNAL_STOP_REGEX, na=False).to_numpy(dtype=bool)
            if bool(_hit_s.any()):
                out[_si[_hit_s]] = True

        is_fcif = txt_s.str.contains(_FCIF_EXTERNAL_CUTOUT_REGEX, na=False).to_numpy(dtype=bool)
        if bool(is_fcif.any()):
            _fi = _np.flatnonzero(is_fcif)
            _fm = cat_s.iloc[_fi].str.contains(_MAINTENANCE_CATEGORY_REGEX, na=False).to_numpy(dtype=bool)
            _hit_f = ~_fm
            if bool(_hit_f.any()):
                out[_fi[_hit_f]] = True

        return out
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
    try:
        is_bat = _np.asarray(is_bat_shield_event_mask(df_event), dtype=bool)
    except Exception:
        is_bat = _np.zeros(len(cat_out), dtype=bool)

    is_yat = _np.asarray(_is_yat_dispatch_event_mask_fast(df_event, precomputed_bat=is_bat), dtype=bool)
    m_bat_assign = _np.zeros(len(cat_out), dtype=bool)
    is_explicit = cat_out.isin(YAT_EXPLICIT_CATEGORIES).to_numpy(dtype=bool)
    if len(is_yat) == len(cat_out) and bool(is_yat.any()):
        yat_assign = ((~is_explicit) & is_yat)
        cat_out.loc[yat_assign] = "YAT / RCS (Talimat)"
    else:
        yat_assign = _np.zeros(len(cat_out), dtype=bool)
    try:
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

