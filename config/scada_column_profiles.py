"""Sayfa bazli dar sutun profilleri (M1 - Faz 1).

Saf modul: dosya/DB/Streamlit/yogun kutuphane bagimliligi yok. Tek girdi,
parquet semasindaki sutun adlari listesidir (`pq.ParquetFile(path).schema_arrow.names`).

Tasarim notlari (envanter: Dalga M1):
- View katmaninda ham SCADA kolonu neredeyse hic literal gecmez; ruzgar/guc/
  sicaklik/yon kolon adlari `loaders/column_resolver.py` kurallariyla veya
  parametre (`w_col`, `p_col`, ...) ile tasinir. Literal gorunen tek yaygin
  kolon `Turbine`'dir; bayrak kolonlari `Is_Pure_Normal`, `Data_Source`,
  `Gap_Filled` adiyla sabittir.
- Bu modul, resolver kurallarini aynen yineleyen eslestiriciler (matcher)
  icerir; dogrulugu `tests/test_scada_column_profiles.py` icinde gercek
  resolver ciktisiyla capraz kilitlidir (kural kaymasi testi kirmizi yapar).
- `PROFILE_FULL`, mevcut davranisi birebir korur: `DEAD_SCADA_COLS` disinda
  kalan her sey okunur (`loaders/parquet_loader.py:188` ile ayni kural).
- `PAGE_SCADA_PROFILE` tanimadigi sayfa icin her zaman `"full"` dondurur
  (fail-safe: eksik sutunla sessiz calisma yasaktir).
"""

import logging

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Profil adlari
# ---------------------------------------------------------------------------
PROFILE_CORE_PC = "core_pc"
PROFILE_WIND_DIR = "wind_dir"
PROFILE_PITCH_YAW = "pitch_yaw"
PROFILE_AVAILABILITY_FAULT = "availability_fault"
PROFILE_FULL = "full"

_KNOWN_PROFILES = frozenset({
    PROFILE_CORE_PC,
    PROFILE_WIND_DIR,
    PROFILE_PITCH_YAW,
    PROFILE_AVAILABILITY_FAULT,
    PROFILE_FULL,
})

# Mevcut tam-okuma davranisiyle birebir ayni dislama kumesi
# (infrastructure.memory.DEAD_SCADA_COLS aynisi; burada kopyalanir ki bu
# modul stdlib-disi hicbir seye bagimli olmasin; esitlik testle kilitlidir).
DEAD_SCADA_COLS = frozenset([
    "Blades BladeA Load",
    "Blades BladeB Load",
    "Blades BladeC Load",
    "Blades BladeA StdLoad",
    "Blades BladeB StdLoad",
    "Blades BladeC StdLoad",
    "Ambient WindDir Relative Avg.",
    "Ambient WindSpeed StdDev",
    "Blades PitchAngle StdDev",
    "Production LatestAverage Total Reactive Power Avg.",
    "Generator Phase1 Temp. Avg.",
    "Generator Phase2 Temp. Avg.",
    "Generator Phase3 Temp. Avg.",
])


# ---------------------------------------------------------------------------
# Yardimcilar
# ---------------------------------------------------------------------------
def _norm(c):
    return str(c or "").lower().strip()


def _norm_nosep(c):
    return str(c or "").lower().replace(" ", "").replace("_", "").replace("-", "")


# ---------------------------------------------------------------------------
# Esles tiriciler: available -> eslesen kolon (tekil) veya None.
# Kurallar loaders/column_resolver.py oncelikleriyle birebir aynidir.
# ---------------------------------------------------------------------------
def _m_time(cols):
    prio = ["pctimestamp", "timestamp", "datetime", "zaman", "tarih", "time",
            "date", "pctime", "tarih_saat"]
    for p in prio:
        for c in cols:
            if _norm(c) == p:
                return c
    for p in ["timestamp", "pctime", "tarih_saat"]:
        for c in cols:
            if p in _norm(c):
                return c
    return cols[0] if cols else None


def _m_exact(cols, names):
    low = {_norm(c): c for c in cols}
    for n in names:
        if n in low:
            return low[n]
    return None


def _m_turbine(cols):
    hit = _m_exact(cols, ["turbine", "türbin", "turbs", "wtg", "unit", "sistem"])
    if hit:
        return hit
    for c in cols:
        if "turbine" in _norm(c):
            return c
    return None


_CANON_WIND = ["WindSpeed_ms", "wind_speed_ms", "Ambient WindSpeed Avg.",
               "Wind Speed Avg.", "Wind Speed"]
_WIND_KEYS = ("windspeed", "wind speed", "wind_speed", "rüzgar hızı", "ruzgar hizi")
_WIND_EX = ("dir", "yön", "yon", "std", "stddev", "std_dev", "deviation",
            "min", "max", "estim", "calculated")


def _m_wind(cols):
    for canon in _CANON_WIND:
        for c in cols:
            if str(c) == canon:
                return c
    cands = []
    for c in cols:
        cl = _norm(c)
        if any(k in cl for k in _WIND_KEYS) and not any(e in cl for e in _WIND_EX):
            cands.append(c)
    if cands:
        cands.sort(key=lambda c: 0 if ("avg" in _norm(c) or "mean" in _norm(c)) else 1)
        return cands[0]
    for c in cols:
        cl = _norm(c)
        if any(k in cl for k in ("wind", "rüzgar", "ruzgar")) and not any(e in cl for e in _WIND_EX):
            return c
    return None


_PWR_KEYS = ("activepower_kw", "activepower", "active power", "aktif güç",
             "aktif guc", "grid active power", "grid production power",
             "power avg", "power_kw", "power_mw")
_PWR_EX = ("possible", "reactive", "reaktif", "temp", "bearing", "rate",
           "derate", "state", "time", "target", "order", "loss", "kayip",
           "limit", "setpoint", "curtail")


def _m_power(cols):
    for c in cols:
        cl = _norm(c)
        if any(k in cl for k in _PWR_KEYS) and not any(e in cl for e in _PWR_EX):
            return c
    return None


def _m_temp(cols):
    for c in cols:
        if str(c) == "AmbientTemp_C":
            return c
    for c in cols:
        cl = _norm(c)
        if any(k in cl for k in ("temp", "sıcaklık", "sicaklik")) and not any(
                ex in cl for ex in ("gear", "bearing", "gen", "oil", "inverter",
                                    "phase", "wind", "dir", "power")):
            return c
    return None


def _m_dir(cols):
    for c in cols:
        if str(c) == "WindDir_deg":
            return c
    for c in cols:
        cl = _norm(c)
        if any(k in cl for k in ("winddir absolute", "winddir", "direction", "yön",
                                 "yon", "vane", "nacelle", "yaw", "dir")) \
                and "pitch" not in cl and "relative" not in cl:
            return c
    return _m_yaw(cols)


def _m_yaw(cols):
    for c in cols:
        cl = _norm(c)
        if any(k in cl for k in ("nacelle position", "yaw position", "nacelle pos",
                                 "gövde pozisyonu", "gövde pozisyonu".replace("ö", "o"),
                                 "rotordir", "direction")):
            return c
    return None


def _m_pitch(cols):
    # Sekme davranışı esastır (`tab_pitch.py:42-44` ile birebir): 'pitch' /
    # 'pitchangle' / 'kanat açısı' içerenler aday, std/min/max içermeyen
    # ilk aday avg kabul edilir. NOT: `loaders/column_resolver` kuralı
    # ('pitch angle' boşluklu) "PitchAngle" (bitişik) şemalarda ıskalar;
    # profil burada sekmeyi izler (fark Bölüm 12'ye P1 olarak işlendi).
    cands = [c for c in cols
             if ("pitch" in _norm(c) or "pitchangle" in _norm(c)
                 or "kanat açısı" in _norm(c) or "kanat acisi" in _norm(c))]
    if not cands:
        return None
    for c in cands:
        cl = _norm(c)
        if "std" not in cl and "min" not in cl and "max" not in cl:
            return c
    return cands[0]


def _m_pitch_std(cols):
    for c in cols:
        cl = _norm(c)
        if "pitch" in cl and "std" in cl:
            return c
    return None


def _m_rpm(cols):
    for c in cols:
        if str(c) == "Rotor_Speed":
            return c
    for c in cols:
        if "rpm" in _norm(c):
            return c
    return None


_RUN_KEYS = ("hourcounters average run", "run avg", "run_hours")


def _m_run(cols):
    for c in cols:
        if any(k in _norm(c) for k in _RUN_KEYS):
            return c
    return None


def _m_flag(cols, name):
    for c in cols:
        if _norm(c) == name:
            return c
    return None


def _match_all(cols, predicate):
    """Coklu eslesme: ailedeki tum kolonlari dondurur (limit/derate/yaw)."""
    return [c for c in cols if predicate(c)]


def _is_limit_col(c):
    # Sekme heuristic listesiyle birebir (tab_power_curve.py): bosluksuz
    # karsilastirma yapilir, o yuzden anahtarlar da bosluksuz yazilir.
    cl = _norm_nosep(c)
    return any(k in cl for k in ("activepowerlimit", "powerlimit",
                                 "activepowersetpoint", "powersetpoint",
                                 "setpoint"))


def _is_derate_col(c):
    return "derate" in _norm_nosep(c)


def _is_possible_col(c):
    cl = _norm_nosep(c)
    return ("possiblepower" in cl) or ("oem_poss" in cl)


def _is_yaw_rel_col(c):
    cl = _norm(c)
    return any(k in cl for k in ("relative", "bağıl", "bagil", "yaw error",
                                 "misalignment"))


def _is_yaw_abs_col(c):
    cl = _norm(c)
    return (any(k in cl for k in ("absolute", "mutlak", "winddir"))
            and "relative" not in cl)


# ---------------------------------------------------------------------------
# Rol -> eslestirici tablosu
# ---------------------------------------------------------------------------
_ROLE_MATCHERS = {
    "time": _m_time,
    "turbine": _m_turbine,
    "wind": _m_wind,
    "power": _m_power,
    "temp": _m_temp,
    "dir": _m_dir,
    "yaw": _m_yaw,
    "pitch": _m_pitch,
    "pitch_std": _m_pitch_std,
    "rpm": _m_rpm,
    "run": _m_run,
    "flag_pure": lambda cols: _m_flag(cols, "is_pure_normal"),
    "flag_source": lambda cols: _m_flag(cols, "data_source"),
    "flag_gap": lambda cols: _m_flag(cols, "gap_filled"),
}

_ROLE_MULTI = {
    "limit": _is_limit_col,
    "derate": _is_derate_col,
    "possible": _is_possible_col,
    "yaw_rel": _is_yaw_rel_col,
    "yaw_abs": _is_yaw_abs_col,
}

# Profil -> rol kumesi (birlestirilebilir; PAGE haritasi liste de verebilir).
PROFILES = {
    PROFILE_CORE_PC: frozenset([
        "time", "turbine", "wind", "power", "temp", "run",
        "flag_pure", "flag_source", "flag_gap",
    ]),
    PROFILE_WIND_DIR: frozenset([
        "time", "turbine", "wind", "power", "temp", "run",
        "flag_pure", "flag_source", "flag_gap",
        "dir", "yaw", "yaw_rel", "yaw_abs",
    ]),
    PROFILE_PITCH_YAW: frozenset([
        "time", "turbine", "wind", "power", "temp", "run",
        "flag_pure", "flag_source", "flag_gap",
        "pitch", "pitch_std", "yaw", "yaw_rel", "yaw_abs",
    ]),
    PROFILE_AVAILABILITY_FAULT: frozenset([
        "time", "turbine", "power", "run",
        "flag_pure", "flag_source", "flag_gap",
        "limit", "derate", "possible",
    ]),
    PROFILE_FULL: frozenset(["__full__"]),
}


def normalize_profile_name(profile) -> str:
    """Bilinmeyen/boş profil adını güvenli `"full"` değere indirger."""
    try:
        name = str(profile or "").strip().lower()
    except Exception:
        return PROFILE_FULL
    return name if name in _KNOWN_PROFILES else PROFILE_FULL


# Geriye uyumluluk takma adı (M2 bağlantısı bu adı da kabul eder).
def normalize_profile(profile) -> str:
    """`normalize_profile_name` ile birebir aynıdır."""
    return normalize_profile_name(profile)


def roles_of_profile(profile) -> frozenset:
    """Profilin kapsadığı rol kümesini döndürür (kapsama karşılaştırması için)."""
    return _profiles_to_roles(profile)


def _loaded_is_full(loaded) -> bool:
    if isinstance(loaded, str):
        return loaded.strip().lower() == PROFILE_FULL
    if isinstance(loaded, (list, tuple, set, frozenset)):
        return any(isinstance(x, str) and x.strip().lower() == PROFILE_FULL
                   for x in loaded)
    return False


def profile_covers(loaded, wanted) -> bool:
    """Yüklü profil istenen profili kapsıyor mu? (ALTIN GÜVENLİK KURALI)

    - Yüklü profil yoksa (`None`/boş) ya da tanınmıyorsa hiçbir şeyi
      kapsamaz -> yeniden yüklenir (fail-safe).
    - İstenen `"full"` ise yalnızca `"full"` yüklüyse kapsar.
    - Yüklü `"full"` ise her şeyi kapsar (gereksiz disk okuması yapılmaz).
    - Aksi halde rol-kümesi kapsamasına bakılır (`loaded ⊇ wanted`).
    - Tanımsız İSTENEN profil `"full"` sayılır (daraltma yapılmaz).
    """
    if loaded is None:
        return False
    if isinstance(loaded, str) and not loaded.strip():
        return False
    wnames = (list(wanted) if isinstance(wanted, (list, tuple, set, frozenset))
              else [wanted])
    wnames = [normalize_profile_name(x) for x in wnames]
    if PROFILE_FULL in wnames:
        return _loaded_is_full(loaded)
    if _loaded_is_full(loaded):
        return True
    if isinstance(loaded, str):
        if loaded.strip().lower() not in _KNOWN_PROFILES:
            return False
        lroles = roles_of_profile(loaded)
    elif isinstance(loaded, (list, tuple, set, frozenset)):
        lnames = [normalize_profile_name(x) for x in loaded]
        if any(n not in _KNOWN_PROFILES for n in lnames):
            return False
        lroles = roles_of_profile(list(loaded))
    else:
        return False
    return lroles >= roles_of_profile(wnames)


def _profiles_to_roles(profile) -> frozenset:
    if isinstance(profile, (list, tuple, set, frozenset)):
        names = [normalize_profile_name(p) for p in profile]
    else:
        names = [normalize_profile_name(profile)]
    if PROFILE_FULL in names:
        return frozenset(["__full__"])
    roles = set()
    for n in names:
        roles |= set(PROFILES[n])
    return frozenset(roles)


def resolve_columns_for_profile(available_columns, profile=PROFILE_FULL):
    """Verilen şemadan profilin ihtiyaç duyduğu sütunları döndürür.

    - `available_columns`: parquet şemasındaki kolon adları listesi.
    - `profile`: profil adı ya da ad listesi (birleştirilir).
    - Dönüş: okunacak kolon listesi (girdi sırası korunur, tekrarsız).
    - `"full"` (veya tanımsız profil): `DEAD_SCADA_COLS` dışındakilerin tamamı.
    - ÖLÜ-KOLON KURALI: dar profiller de `DEAD_SCADA_COLS` içinden asla
      kolon seçmez. Böylece her dar çözüm `full` çözümün alt kümesidir;
      sayfa, dar profilde `full` yüklemede görmediği yeni bir kolonu
      asla görmez (örn. Bandırma'da `Ambient WindDir Relative Avg.`
      yaw sayfasında bugün de yoktur, darda da olmaz — davranış birebir).
    """
    cols = [c for c in (available_columns or []) if c is not None]
    roles = _profiles_to_roles(profile)
    if "__full__" in roles:
        return [c for c in cols if c not in DEAD_SCADA_COLS]
    live = [c for c in cols if c not in DEAD_SCADA_COLS]
    wanted = []
    seen = set()
    for role in sorted(roles):
        if role in _ROLE_MATCHERS:
            hit = _ROLE_MATCHERS[role](live)
            hits = [hit] if hit else []
        elif role in _ROLE_MULTI:
            pred = _ROLE_MULTI[role]
            hits = _match_all(live, pred)
        else:
            continue
        for h in hits:
            if h not in seen:
                seen.add(h)
                wanted.append(h)
    order = {c: i for i, c in enumerate(cols)}
    return sorted(wanted, key=lambda c: order.get(c, len(order)))


# ---------------------------------------------------------------------------
# Sayfa -> profil haritasi (M1). Anahtar: projedeki gorece yol (uzantisiz).
# Ornek: "views/components/tab_power_curve".
# Listelenmeyen sayfa her zaman "full" alir (fail-safe).
# ---------------------------------------------------------------------------
_PAGE_PROFILE_PATHS = {
    # Veri yukleme / matris: tum kolonlar.
    "views/0_Veri_Yukleme": PROFILE_FULL,
    "views/components/tab_data_editor": PROFILE_FULL,
    # Yonetici ozeti: zaman + sicaklik + SCADA yedegi (uretim/ruzgar).
    "views/1_Yonetici_Ozeti": PROFILE_CORE_PC,
    # Ariza/durus: tarih + turbin kapsami (event agirlikli).
    "views/3_Ariza_ve_Durus_Analizi": PROFILE_CORE_PC,
    # Ariza bildirimi: 4 alt sekmenin birlesimi.
    "views/6_Ariza_Bildirimi": [PROFILE_CORE_PC, PROFILE_PITCH_YAW,
                                PROFILE_AVAILABILITY_FAULT, PROFILE_WIND_DIR],
    # Ruzgar senaryosu: slim SCADA (zaman/turbin/ruzgar/guc/[sicaklik]).
    "views/15_Ruzgar_Senaryosu_Deneysel": PROFILE_CORE_PC,
    # Guc egrisi ailesi.
    "views/components/tab_power_curve": [PROFILE_CORE_PC,
                                         PROFILE_AVAILABILITY_FAULT],
    "views/components/tab_before_after_pc": PROFILE_CORE_PC,
    "views/components/tab_period_compare_pc": PROFILE_CORE_PC,
    "views/components/tab_perf_grid": PROFILE_CORE_PC,
    "views/components/tab_unified_pc": [PROFILE_CORE_PC, PROFILE_PITCH_YAW,
                                        PROFILE_AVAILABILITY_FAULT,
                                        PROFILE_WIND_DIR],
    "views/components/tab_unified_pitch": PROFILE_PITCH_YAW,
    "views/components/tab_pitch": PROFILE_PITCH_YAW,
    "views/components/tab_yaw": PROFILE_WIND_DIR,
    "views/components/tab_rca": [PROFILE_CORE_PC, PROFILE_WIND_DIR,
                                 PROFILE_PITCH_YAW,
                                 PROFILE_AVAILABILITY_FAULT],
    "views/components/tab_changepoint_pc": PROFILE_CORE_PC,
    "views/components/tab_fleet_changepoint_alerts": PROFILE_CORE_PC,
    # Performans & guc egrisi sayfasi (tum alt sekmelerin birlesimi).
    "views_analysis/1_Performans_ve_Guc_Egrisi": [
        PROFILE_CORE_PC, PROFILE_PITCH_YAW,
        PROFILE_AVAILABILITY_FAULT, PROFILE_WIND_DIR],
    "views_analysis/2_Butunlesik_Kok_Neden_Analizi": [
        PROFILE_CORE_PC, PROFILE_WIND_DIR,
        PROFILE_PITCH_YAW, PROFILE_AVAILABILITY_FAULT],
    # Ruzgar analizi ailesi.
    "views_analysis/5_Ruzgar_Analizi": [PROFILE_CORE_PC, PROFILE_WIND_DIR],
    "views_analysis/filo_tabs/tab_power_grid": PROFILE_CORE_PC,
    "views_analysis/filo_tabs/tab_pitch_grid": PROFILE_PITCH_YAW,
    "views_analysis/filo_tabs/tab_radar_grid": PROFILE_WIND_DIR,
    "views_analysis/filo_tabs/tab_wake_grid": PROFILE_WIND_DIR,
    "views_analysis/wind_tabs/tab_anemometer": [PROFILE_CORE_PC,
                                                PROFILE_WIND_DIR],
    "views_analysis/wind_tabs/tab_anemometer_grid": [PROFILE_CORE_PC,
                                                     PROFILE_WIND_DIR],
    "views_analysis/wind_tabs/tab_rca_diagnostic": [PROFILE_CORE_PC,
                                                    PROFILE_PITCH_YAW],
    "views_analysis/wind_tabs/tab_rose": PROFILE_WIND_DIR,
    "views_analysis/wind_tabs/tab_sector_matrix": [PROFILE_CORE_PC,
                                                  PROFILE_WIND_DIR],
    "views_analysis/wind_tabs/tab_wake_map": PROFILE_CORE_PC,
    # Ariza bildirimi alt sekmeleri.
    "views/components/fault_notification/tab_power_curve": PROFILE_CORE_PC,
    "views/components/fault_notification/tab_pitch": PROFILE_PITCH_YAW,
    "views/components/fault_notification/tab_availability":
        PROFILE_AVAILABILITY_FAULT,
    "views/components/fault_notification/tab_consolidated": [
        PROFILE_CORE_PC, PROFILE_PITCH_YAW,
        PROFILE_AVAILABILITY_FAULT, PROFILE_WIND_DIR],
    # Rapor / filtre yardimcilari.
    "views/components/performance_loss_report": PROFILE_CORE_PC,
}


def _build_page_map():
    """Yol anahtarlari + benzersiz kok adlari icin otomatik takma adlar."""
    m = dict(_PAGE_PROFILE_PATHS)
    stems = {}
    for path in _PAGE_PROFILE_PATHS:
        stem = path.replace("\\", "/").split("/")[-1]
        stems.setdefault(stem, []).append(path)
    for stem, paths in stems.items():
        if len(paths) == 1 and stem not in m:
            m[stem] = m[paths[0]]
    return m


PAGE_SCADA_PROFILE = _build_page_map()

def profile_for_page(page_key, default=PROFILE_FULL):
    """Sayfa anahtarının profilini döndürür; tanımsızsa `default` ("full").

    `default` her zaman güvenli taraftadır: bilinmeyen sayfa dar profille
    asla açılmaz.
    """
    try:
        key = str(page_key or "").strip()
    except Exception:
        return PROFILE_FULL
    if not key:
        return default if default in _KNOWN_PROFILES else PROFILE_FULL
    hit = PAGE_SCADA_PROFILE.get(key)
    if hit is None:
        # Dosya yolu / "views/x" / nav etiketi varyantlarını köke indirgemeye çalış.
        base = key.replace("\\", "/").split("/")[-1]
        if "." in base:
            base = base.rsplit(".", 1)[0]
        hit = PAGE_SCADA_PROFILE.get(base, default)
    return hit if hit else default


def get_profile_for_page(page_key, default=PROFILE_FULL):
    """`profile_for_page` ile birebir aynıdır (görünüm katmanı takma adı)."""
    return profile_for_page(page_key, default)


# ---------------------------------------------------------------------------
# Sidebar -> profil çözümü (M3). Sidebar SCADA'yı sayfa menüsü çizilmeden
# ÖNCE yüklediği için o anki etiket bir önceki sayfaya ait olabilir; bu
# bilinçli tolere edilir: `_loaded_scada_profile` + `profile_covers`
# kapsama kuralı sayesinde dar sayfaya geçişte yeniden okuma yapılmaz,
# geniş sayfaya geçişte aynı pencere profili yükseltilerek okunur.
# SCADA yüklemeyen sayfalar (özet/log/event-only) bu haritada yoktur;
# onlar için yükleme zaten atlanır, değer kullanılmaz.
# ---------------------------------------------------------------------------
_SIDEBAR_LABEL_VIEW = {
    # Türbin modülü (key_suffix="turb") — SCADA yükleyen sayfalar.
    "🌪️ Rüzgar Senaryosu (Deneysel)": "views/15_Ruzgar_Senaryosu_Deneysel",
    "🧪 Rüzgar Senaryosu (Deneysel)": "views/15_Ruzgar_Senaryosu_Deneysel",
    "Rüzgar Senaryosu (Deneysel)": "views/15_Ruzgar_Senaryosu_Deneysel",
    "Bütçe & Rüzgar Senaryosu Analizi (Deneysel)": "views/15_Ruzgar_Senaryosu_Deneysel",
    "🛠️ Anomali & Arıza Teşhisi": "views/6_Ariza_Bildirimi",
    "🚨 Anomali & Arıza Teşhisi": "views/6_Ariza_Bildirimi",
    "Anomali Tespiti ve Bildirimi": "views/6_Ariza_Bildirimi",
    # Teknik inceleme modülü (key_suffix="an").
    "📈 Performans ve Güç Eğrisi": "views_analysis/1_Performans_ve_Guc_Egrisi",
    "💨 Rüzgar Analizi": "views_analysis/5_Ruzgar_Analizi",
}


def wanted_scada_profile(key_suffix, page_label, default=PROFILE_FULL):
    """Sidebar'ın o anki sayfası için istenen SCADA profilini döndürür.

    Dönüş tek ad ya da ad listesidir (sayfa birleşimi). Tanınmayan
    sayfa/etiket her zaman `"full"` döner (fail-safe: eksik kolonla
    sessiz çalışma yasaktır). `key_suffix` bugün yalnızca belgeleme
    amaçlıdır (etiketler modüller arası çakışmaz); yükleme kararı
    `load_scada` bayrağıyla birlikte verilir.
    """
    try:
        label = str(page_label or "").strip()
    except Exception:
        return PROFILE_FULL
    if not label:
        return PROFILE_FULL
    view = _SIDEBAR_LABEL_VIEW.get(label)
    if view is None:
        return default if default in _KNOWN_PROFILES else PROFILE_FULL
    return profile_for_page(view, default)
