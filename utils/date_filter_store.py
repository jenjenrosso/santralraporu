"""
Tarih filtresi tek-kaynak yazıcısı (Streamlit bağımlılığı yok).
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Faz 2 kilidi: sidebar'daki tüm tarih yazımları buradan geçer.
Yazılan anahtarlar ve değerler birebir korunur; yalnızca yazım
noktası tekilleşir. Okuma tarafları (view'lar) değişmez.
"""
from typing import Any, Dict, List, Optional, Tuple
import calendar as _calendar
import datetime as _datetime

# Preset uygulandığında yazılan anahtarlar (sıra korunur)
PRESET_KEYS_WIDGET = [
    "global_date_picker_widget",
    "global_date_picker_widget_turb",
    "global_date_picker_widget_an",
    "pc_page_date_picker_widget",
]
PRESET_KEYS_MIRROR = [
    "pc_page_date_picker",
    "pc_date_filter",
    "yaw_anom_date_filter",
    "pitch_anom_date_filter",
    "avail_date_filter",
    "rep_date_filter",
]


def month_range(year: int, month: int, min_d: Any, max_d: Any) -> Optional[Tuple[Any, Any]]:
    """Seçili yılın ayını veritabanı sınırlarına kırparak döndürür.

    Ay tamamen veri aralığının dışındaysa None döner (buton pasifleşir).
    Saf fonksiyondur; Streamlit bağımlılığı yoktur.
    """
    import datetime as _dt
    try:
        y, m = int(year), int(month)
        if not 1 <= m <= 12:
            return None
        first = _dt.date(y, m, 1)
        last = _dt.date(y, m, _calendar.monthrange(y, m)[1])
    except Exception:
        return None
    try:
        s = max(first, min_d) if min_d is not None else first
        e = min(last, max_d) if max_d is not None else last
    except Exception:
        return None
    if s is None or e is None or s > e:
        return None
    return (s, e)


def months_span(selection: Any, min_d: Any, max_d: Any) -> Optional[Tuple[Any, Any]]:
    """Çoklu ay seçiminden `(en-erken ilk gün, en-geç son gün)` aralığı üretir.

    `selection`, `(yıl, ay)` çiftlerinden oluşan bir listedir; sonuç
    veritabanı sınırlarına kırpılır. Boş/geçersiz seçimde None döner.
    """
    try:
        pairs = [(int(y), int(m)) for y, m in (selection or [])]
    except Exception:
        return None
    pairs = [(y, m) for y, m in pairs if 1 <= m <= 12]
    if not pairs:
        return None
    try:
        firsts = [_datetime.date(y, m, 1) for y, m in pairs]
        lasts = [_datetime.date(y, m, _calendar.monthrange(y, m)[1]) for y, m in pairs]
        s = min(firsts)
        e = max(lasts)
        if min_d is not None:
            s = max(s, min_d)
        if max_d is not None:
            e = min(e, max_d)
    except Exception:
        return None
    if s is None or e is None or s > e:
        return None
    return (s, e)


def set_global_range(session: Dict[str, Any], start: Any, end: Any, mode: str) -> Tuple[Any, Any]:
    """Preset aralığını tüm ayna anahtarlara yazar. Davranış: sidebar._apply_preset_date ile aynı."""
    range_tuple = (start, end)
    session["active_filter_mode"] = mode
    session["global_date_picker"] = range_tuple
    for k in PRESET_KEYS_WIDGET:
        session[k] = range_tuple
    for k in PRESET_KEYS_MIRROR:
        session[k] = range_tuple
    session["global_start_date"] = start
    session["global_end_date"] = end
    return range_tuple


def apply_custom_range(
    session: Dict[str, Any],
    selected: Any,
    presets: List[Tuple[Any, Any]],
    skip_keys: Tuple[str, ...] = (),
) -> bool:
    """Özel tarih seçimini yazar. True dönerse çağıran st.rerun() yapmalıdır.

    Davranış: sidebar date_input dalı ile aynı (2 elemanlı seçimde yazar,
    preset'e denk gelmiyorsa modu 'custom' yapar).
    skip_keys: bu turda ZATEN kurulmuş widget anahtarlarıdır; Streamlit,
    kurulmuş widget'ın anahtarına yazımı yasaklar (StreamlitAPIException).
    Atlanan anahtarın değeri zaten widget'ın kendisindedir, kayıp olmaz.
    """
    if not isinstance(selected, (tuple, list)) or len(selected) != 2:
        return False
    if selected == session.get("global_date_picker"):
        return False
    _skip = set(skip_keys or ())
    session["global_date_picker"] = selected
    # Ayna anahtarlar best-effort yazılır: o turda kurulu bir Streamlit
    # widget'ına ait anahtarlar StreamlitAPIException üretir; o anahtar
    # atlanıp diğerleri yazılmaya devam edilir (sayfa çökmez).
    for k in PRESET_KEYS_WIDGET:
        if k in _skip:
            continue
        try:
            session[k] = selected
        except Exception:
            continue
    for k in PRESET_KEYS_MIRROR:
        if k in _skip:
            continue
        try:
            session[k] = selected
        except Exception:
            continue
    if selected not in presets:
        session["active_filter_mode"] = "custom"
    session["global_start_date"] = selected[0]
    session["global_end_date"] = selected[1]
    return True


def _to_page_date(val: Any) -> Optional[Any]:
    """Tek değeri `datetime.date`'e indirger (datetime/str/Timestamp kabul edilir)."""
    if val is None:
        return None
    if isinstance(val, _datetime.datetime):
        return val.date()
    if isinstance(val, _datetime.date):
        return val
    try:
        return _datetime.date.fromisoformat(str(val).strip()[:10])
    except Exception:
        return None


def clamp_page_dates(val: Any, min_d: Any, max_d: Any) -> Tuple[Any, Any]:
    """Sayfa tarih seçicisini `[min_d, max_d]` aralığına güvenle kırpar (saf).

    Tek tarih, 2'li tuple/list, ters sıra (`start > end`), `None` ve sınır
    aşımı durumlarının tamamını kapsar; `min_d > max_d` ise sınırlar önce
    normalize edilir. Dönüş her zaman `(start, end)` ikilisidir; sınırlar
    bilinmiyorsa seçim aynen korunur.
    """
    lo, hi = _to_page_date(min_d), _to_page_date(max_d)
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo

    def _k(v: Any, fb: Any) -> Any:
        d = _to_page_date(v)
        if d is None:
            return fb
        if lo is not None and d < lo:
            return lo
        if hi is not None and d > hi:
            return hi
        return d

    if isinstance(val, (tuple, list)):
        items = list(val)
        if len(items) >= 2:
            s, e = _k(items[0], lo), _k(items[1], hi)
            if s is None or e is None:
                return (lo, hi)
            return (e, s) if s > e else (s, e)
        if len(items) == 1:
            d = _k(items[0], lo)
            if d is None:
                return (lo, hi)
            return (d, d)
        return (lo, hi)
    d = _to_page_date(val)
    if d is None:
        return (lo, hi)
    dd = _k(d, lo)
    if dd is None:
        return (lo, hi)
    return (dd, dd)


def sync_page_date_widget(session: Dict[str, Any], widget_key: str,
                          plant_tracker_key: str, active_plant: Any,
                          seed: Any, min_d: Any, max_d: Any) -> Tuple[Any, Any]:
    """Sayfa tarih widget'ını santral değişiminde sıfırlar, her koşuda kırpar.

    Santral değiştiyse (`plant_tracker_key` farklı) tohum (`seed`, örn. güncel
    `global_date_picker`) kırpılıp yazılır; aynı santralde mevcut widget değeri
    korunup yalnızca sınırlara kırpılır. Dönüş kırpılmış `(start, end)` ikilisi.
    """
    try:
        changed = session.get(plant_tracker_key) != active_plant
    except Exception:
        changed = True
    if changed:
        try:
            session[widget_key] = clamp_page_dates(seed, min_d, max_d)
        except Exception:
            pass
        try:
            session[plant_tracker_key] = active_plant
        except Exception:
            pass
    else:
        try:
            if widget_key in session:
                session[widget_key] = clamp_page_dates(
                    session.get(widget_key), min_d, max_d)
            else:
                session[widget_key] = clamp_page_dates(seed, min_d, max_d)
        except Exception:
            pass
    try:
        cur = session.get(widget_key)
    except Exception:
        cur = None
    if isinstance(cur, (tuple, list)) and len(cur) >= 2:
        return (cur[0], cur[1])
    return clamp_page_dates(cur, min_d, max_d)


def clamp_date_range(
    dates: Any,
    min_date: Any,
    max_date: Any,
    session: Dict[str, Any] = None,
    widget_key: str = None,
) -> Tuple[Any, Any]:
    """Verilen tarih aralığını [min_date, max_date] içine güvenli şekilde kırpar.

    Hem dönen (start, end) tuple'ını hem de (varsa) st.session_state[widget_key]
    değerini sınırlar içine çekerek StreamlitAPIException hatalarını önler.
    """
    if min_date is not None and max_date is not None and min_date > max_date:
        min_date, max_date = max_date, min_date

    def _clamp_one(val: Any, fallback: Any) -> Any:
        d = val if val is not None else fallback
        if min_date is not None and d < min_date:
            d = min_date
        if max_date is not None and d > max_date:
            d = max_date
        return d

    def _norm(raw: Any) -> Tuple[Any, Any]:
        if isinstance(raw, (tuple, list)) and len(raw) >= 2:
            s, e = _clamp_one(raw[0], min_date), _clamp_one(raw[1], max_date)
        elif isinstance(raw, (tuple, list)) and len(raw) == 1:
            s = e = _clamp_one(raw[0], min_date)
        else:
            s, e = min_date, max_date
        if s is not None and e is not None and s > e:
            return (min_date, max_date)
        return (s, e)

    clamped = _norm(dates)
    if session is not None and widget_key and widget_key in session:
        session[widget_key] = _norm(session[widget_key])
    return clamped


def resolve_global_date_range(session, fallback_start=None, fallback_end=None):
    """Sol menü global tarih filtresini tek kaynaktan okur (saf; Streamlit yok).

    Öncelik: `global_start_date` + `global_end_date` ikisi de doluysa onlar;
    değilse 2 elemanlı `global_date_picker` (tuple/list) iki ucu doluysa o;
    ikisi de yoksa `(fallback_start, fallback_end)`.

    `start > end` gelirse normalize edilir `(end, start)`. VERİ SINIRLARINA
    KIRPMA YAPILMAZ: veri dışı bir yıl/ay seçildiğinde sessizce başka bir
    yıla düşülmez, seçim aynen döndürülür (boş sonuç + uyarı üretilir).
    """
    def _to_date(v):
        if v is None:
            return None
        if isinstance(v, _datetime.datetime):
            return v.date()
        if isinstance(v, _datetime.date):
            return v
        try:
            return _datetime.date.fromisoformat(str(v).strip()[:10])
        except Exception:
            return None

    try:
        _gs = session.get("global_start_date") if hasattr(session, "get") else None
        _ge = session.get("global_end_date") if hasattr(session, "get") else None
    except Exception:
        _gs, _ge = None, None
    s, e = _to_date(_gs), _to_date(_ge)
    if s is None or e is None:
        s, e = None, None
        try:
            _p = session.get("global_date_picker") if hasattr(session, "get") else None
        except Exception:
            _p = None
        if isinstance(_p, (tuple, list)) and len(_p) >= 2 and _p[0] and _p[1]:
            s, e = _to_date(_p[0]), _to_date(_p[1])
    if s is None or e is None:
        return (fallback_start, fallback_end)
    if s > e:
        s, e = e, s
    return (s, e)


def resolve_plant_switch_range(
    session: Dict[str, Any],
    presets_by_mode: Dict[str, Tuple[Any, Any]],
    min_date: Any,
    max_date: Any,
    default_mode: str = "30d",
) -> Tuple[Any, Any]:
    """Saha değişiminde seçili aktif filtre modunu ('all', '30d', '7d', '24h', 'custom')
    koruyarak yeni sahanın tarih sınırlarına göre aralığı günceller."""
    mode = session.get("active_filter_mode")
    if mode in presets_by_mode:
        s, e = presets_by_mode[mode]
        return set_global_range(session, s, e, mode)
    if mode == "custom":
        cur = session.get("global_date_picker") or session.get("_prev_date_picker_for_switch")
        if isinstance(cur, (tuple, list)) and len(cur) >= 2 and cur[0] is not None and cur[1] is not None:
            if not (cur[1] < min_date or cur[0] > max_date):
                s, e = clamp_date_range(cur, min_date, max_date)
                session.pop("_prev_date_picker_for_switch", None)
                return set_global_range(session, s, e, "custom")
    session.pop("_prev_date_picker_for_switch", None)
    fallback = presets_by_mode.get(default_mode, (min_date, max_date))
    return set_global_range(
        session,
        fallback[0],
        fallback[1],
        default_mode if default_mode in presets_by_mode else "all",
    )


def compute_ytd_range(today: Any, min_d: Any, max_d: Any) -> Tuple[Any, Any]:
    """Yıl başından bugüne aralığını veritabanı sınırlarına kırparak döndürür.

    Bu yılda veri yoksa (`start > end`), veritabanındaki en güncel yılın
    başından son gününe düşer. Saf fonksiyondur; Streamlit bağımlılığı yoktur.
    """
    import datetime as _dt

    jan1 = _dt.date(today.year, 1, 1)
    start = max(jan1, min_d)
    end = min(today, max_d)
    if start <= end:
        return (start, end)
    latest_jan1 = _dt.date(max_d.year, 1, 1)
    return (max(latest_jan1, min_d), max_d)

