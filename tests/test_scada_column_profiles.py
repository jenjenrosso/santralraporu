"""M1: sayfa bazli dar sutun profilleri sozlesme testleri.

- Gercek 10 santral semasi uzerinde (salt okunur metadata) profillerin
  gerekli kolonlari sectigi, gereksizleri disladigi dogrulanir.
- `resolve_columns_for_profile` sonuclari, gercek
  `loaders.column_resolver` kurallariyla capraz kilitlenir (kural kaymasi
  testi kirmizi yapar).
- `PROFILE_CORE_PC` Bandirma semasinda sutun sayisini anlamli daraltir.
- `PAGE_SCADA_PROFILE` kapsama sozlesmesi: haritadaki her sayfa profili,
  o sayfanin ihtiyac duydugu rolleri Bandirma semasinda cozer.
- Tanimlanmayan sayfa her zaman "full" alir (fail-safe).

NOT: `data/` yazilmaz; yalnizca parquet semasi okunur.
"""
import pathlib

import pyarrow.parquet as pq
import pytest

KOK = pathlib.Path(__file__).resolve().parent.parent
DATA = KOK / "data" / "santraller"

WPP_SANTRALLER = [
    "1 - Balabanli WPP",
    "2 - Bandirma WPP",
    "3 - Fuat WPP",
    "4 - Harmanlik WPP",
    "5 - Kartaldagi WPP",
    "6 - Kiyikoy WPP",
    "7 - Koru WPP",
    "8 - Mut WPP",
    "9 - Saros WPP",
    "10 - Pelit WPP",
]


def _sema(santral):
    p = DATA / santral / "scada.parquet"
    assert p.exists(), f"semasi okunacak dosya yok: {p}"
    return pq.ParquetFile(str(p)).schema_arrow.names


def test_m1_tum_wpp_semalari_okunur():
    for s in WPP_SANTRALLER:
        names = _sema(s)
        assert "PCTimeStamp" in names and "Turbine" in names


def test_m1_full_profili_dead_kolonlari_budar():
    from config.scada_column_profiles import (
        resolve_columns_for_profile as R, DEAD_SCADA_COLS,
    )
    names = _sema("2 - Bandirma WPP")
    full = R(names, "full")
    for d in DEAD_SCADA_COLS:
        if d in names:
            assert d not in full, f"olu kolon elenmeli: {d}"
    assert set(full) == set(names) - (set(names) & set(DEAD_SCADA_COLS))
    # Sira korunur.
    assert full == [c for c in names if c not in DEAD_SCADA_COLS]


def test_m1_bilinmeyen_profil_full_duser():
    from config.scada_column_profiles import resolve_columns_for_profile as R
    names = _sema("2 - Bandirma WPP")
    assert R(names, "boyle_bir_profil_yok") == R(names, "full")
    assert R(names, None) == R(names, "full")
    assert R(names, "") == R(names, "full")


def test_m1_core_pc_bandirmada_anlamli_daraltir():
    from config.scada_column_profiles import resolve_columns_for_profile as R
    names = _sema("2 - Bandirma WPP")
    core = R(names, "core_pc")
    full = R(names, "full")
    # 8'e 15: analiz-dışı tüm aileler (pitch/std/limit/derate/rpm/yön/dead)
    # elenir; oran eşiği bilinçli gevşek tutulur, asıl kilit içeriktedir.
    assert len(core) <= len(full) * 0.6, \
        f"core_pc daraltmali: core={len(core)} full={len(full)}"
    for zorunlu in ("PCTimeStamp", "Turbine", "ActivePower_kW", "WindSpeed_ms",
                    "AmbientTemp_C", "Is_Pure_Normal",
                    "HourCounters Average Run Avg."):
        assert zorunlu in core, f"core_pc eksik: {zorunlu}"
    for elenen in ("Blades PitchAngle Avg.", "ActivePowerLimit_kW",
                   "Grid Production Power InternalDerateState",
                   "Generator RPM Avg.", "WindDir_deg"):
        assert elenen not in core, f"core_pc'de olmamali: {elenen}"


def test_m1_cozumleyici_capraz_kilit():
    """Profil eslestirmesi, gercek resolver ile ayni kolonlari bulur."""
    from config import scada_column_profiles as P
    from loaders.column_resolver import (
        resolve_scada_columns, resolve_wind_speed_col, resolve_run_counter_col,
    )
    for santral in WPP_SANTRALLER:
        names = _sema(santral)
        sema = resolve_scada_columns(names)
        core = P.resolve_columns_for_profile(names, "core_pc")
        for rol, beklenen in (
            ("wind", sema.wind_col),
            ("power", sema.power_col),
            ("temp", sema.temp_col),
            ("time", sema.time_col),
            ("turbine", sema.turbine_col),
        ):
            if beklenen is not None:
                assert beklenen in core, \
                    f"{santral}: resolver {rol}={beklenen} core_pc'de yok"
        w = resolve_wind_speed_col(names)
        if w is not None:
            assert w in core, f"{santral}: wind_speed_col core'da yok"
        r = resolve_run_counter_col(names)
        if r is not None:
            assert r in core, f"{santral}: run kolonu core'da yok"


def test_m1_tum_sayfa_profillleri_gecerli():
    from config.scada_column_profiles import PAGE_SCADA_PROFILE, _KNOWN_PROFILES
    assert PAGE_SCADA_PROFILE, "Harita bos olamaz"
    for sayfa, prof in PAGE_SCADA_PROFILE.items():
        adlar = prof if isinstance(prof, (list, tuple, set)) else [prof]
        for a in adlar:
            assert a in _KNOWN_PROFILES, f"{sayfa}: bilinmeyen profil {a}"


def test_m1_sayfa_kapsama_sozlesmesi_bandirma():
    """Haritadaki her sayfa profili, sayfanin ihtiyac duydugu rolleri
    Bandirma semasinda (en zengin sema) eksiksiz cozer."""
    from config import scada_column_profiles as P
    from loaders.column_resolver import resolve_scada_columns as _res
    names = _sema("2 - Bandirma WPP")
    sema = _res(names)
    # Sayfa -> zorunlu roller (M1 envanterinden).
    gereksinim = {
        "views/components/tab_power_curve": ["wind", "power", "temp", "time",
                                              "turbine", "run", "limit", "derate"],
        "views/components/tab_pitch": ["wind", "power", "time", "turbine",
                                       "pitch", "run"],
        "views/components/tab_yaw": ["wind", "power", "time", "turbine",
                                     "yaw_rel", "yaw_abs"],
        "views/components/tab_rca": ["wind", "power", "temp", "dir", "pitch",
                                     "time", "turbine", "run", "limit",
                                     "derate", "possible"],
        "views/components/tab_before_after_pc": ["wind", "power", "temp",
                                                "time", "turbine", "run"],
        "views/components/tab_period_compare_pc": ["wind", "power", "temp",
                                                  "time", "turbine", "run"],
        "views/components/tab_perf_grid": ["wind", "power", "time", "turbine",
                                           "run"],
        "views/components/tab_unified_pc": ["wind", "power", "temp", "pitch",
                                            "yaw_rel", "limit", "time",
                                            "turbine", "run"],
        "views/components/tab_unified_pitch": ["wind", "power", "time",
                                               "turbine", "pitch"],
        "views/components/tab_data_editor": ["__full__"],
        "views/0_Veri_Yukleme": ["__full__"],
        "views/1_Yonetici_Ozeti": ["wind", "power", "temp", "time", "turbine"],
        "views/15_Ruzgar_Senaryosu_Deneysel": ["wind", "power", "temp",
                                              "time", "turbine"],
        "views_analysis/1_Performans_ve_Guc_Egrisi": ["wind", "power",
                                                      "temp", "pitch",
                                                      "yaw_rel", "limit",
                                                      "time", "turbine",
                                                      "run"],
        "views_analysis/5_Ruzgar_Analizi": ["wind", "power", "time",
                                            "turbine", "dir"],
        "views_analysis/filo_tabs/tab_power_grid": ["wind", "power", "time",
                                                   "turbine", "run"],
        "views_analysis/filo_tabs/tab_pitch_grid": ["wind", "power", "time",
                                                   "turbine", "pitch"],
        "views_analysis/filo_tabs/tab_radar_grid": ["wind", "power", "time",
                                                   "turbine", "dir"],
        "views_analysis/wind_tabs/tab_anemometer": ["wind", "power", "time",
                                                   "turbine", "dir"],
        "views_analysis/wind_tabs/tab_rca_diagnostic": ["wind", "power",
                                                        "time", "turbine",
                                                        "pitch"],
        "views/components/fault_notification/tab_power_curve": ["wind",
                                                               "power",
                                                               "time",
                                                               "turbine"],
        "views/components/fault_notification/tab_pitch": ["wind", "time",
                                                         "turbine", "pitch"],
        "views/components/fault_notification/tab_availability": ["time",
                                                                "turbine",
                                                                "run"],
        "views/components/performance_loss_report": ["wind", "power",
                                                    "temp", "time",
                                                    "turbine", "run"],
    }
    rol_coz = {
        "wind": sema.wind_col, "power": sema.power_col,
        "temp": sema.temp_col, "dir": sema.dir_col or sema.yaw_col,
        "yaw": sema.yaw_col or sema.dir_col,
        "pitch": sema.pitch_col, "time": sema.time_col,
        "turbine": sema.turbine_col,
    }
    from loaders.column_resolver import resolve_run_counter_col as _rrc
    rol_coz["run"] = _rrc(names)

    def _vardir(*alts):
        low = [str(n).lower() for n in names]
        return any(any(a in li for a in alts) for li in low)

    def _vardir_canli(*alts):
        # Olumlu kural (M3): olu kolonlar full yuklemede de yoktur; dar
        # profilden beklenen kolonlar yalnizca CANLI semada aranir.
        return any(any(a in str(n).lower() for a in alts)
                   for n in names if n not in P.DEAD_SCADA_COLS)

    for sayfa, roller in gereksinim.items():
        prof = P.profile_for_page(sayfa)
        cozulen = set(P.resolve_columns_for_profile(names, prof))
        for rol in roller:
            if rol == "__full__":
                assert set(names) - set(P.DEAD_SCADA_COLS) <= cozulen, sayfa
                continue
            if rol == "yaw_rel":
                if not _vardir_canli("relative", "misalignment", "yaw error"):
                    continue  # canli semada non-dead relative yoksa aranmaz
                assert any("relative" in str(c).lower() for c in cozulen), \
                    f"{sayfa}: yaw_rel yok"
                continue
            if rol == "yaw_abs":
                if not _vardir_canli("absolute", "mutlak"):
                    # Mutlak kolon yoksa abs cozumu WindDir'e duser (non-dead).
                    assert any("winddir" in str(c).lower().replace(" ", "")
                               or "direction" in str(c).lower()
                               for c in cozulen), f"{sayfa}: yaw_abs/yön yok"
                    continue
                assert any(("absolute" in str(c).lower()
                            or "mutlak" in str(c).lower())
                           for c in cozulen), f"{sayfa}: yaw_abs yok"
                continue
            if rol in ("limit", "derate", "possible"):
                anahtar = {"limit": ("limit", "setpoint"),
                           "derate": ("derate",),
                           "possible": ("possible",)}[rol]
                if not _vardir(*anahtar):
                    continue  # semada karsilik yoksa aranmaz
                norm = [str(c).lower().replace(" ", "").replace("_", "")
                        for c in cozulen]
                assert any(any(a in n for a in anahtar) for n in norm), \
                    f"{sayfa}: {rol} yok"
                continue
            if rol == "pitch":
                assert any("pitch" in str(c).lower() for c in cozulen), \
                    f"{sayfa}: pitch yok"
                continue
            beklenen = rol_coz.get(rol)
            assert beklenen is not None, f"Bandirma semasinda {rol} cozule medi"
            assert beklenen in cozulen, f"{sayfa}: {rol}={beklenen} cozulmedi"


def test_m1_profile_for_page_fail_safe():
    from config.scada_column_profiles import profile_for_page
    assert profile_for_page("boyle_bir_sayfa_yok") == "full"
    assert profile_for_page("") == "full"
    assert profile_for_page(None) == "full"
    assert profile_for_page("views/components/tab_yaw") == "wind_dir"


def test_m1_deterministik_ve_sirali():
    from config.scada_column_profiles import resolve_columns_for_profile as R
    names = _sema("9 - Saros WPP")
    a = R(names, ["core_pc", "wind_dir"])
    b = R(names, ["wind_dir", "core_pc"])
    assert a == b, "Profil birlesimi sira bagimsiz olmali"
    assert a == sorted(a, key=lambda c: names.index(c)), "Girdi sirasi korunmali"
    assert len(a) == len(set(a)), "Tekrar olmamali"


def test_m1_limit_derate_ailesi_saros():
    """GE semasindaki limit/setpoint varyantlari yakalanir; derate ailesi
    Kiyikoy (Nordex) semasinda dogrulanir (Saros semasinda derate kolonu yok)."""
    from config.scada_column_profiles import resolve_columns_for_profile as R
    names = _sema("9 - Saros WPP")
    got = R(names, "availability_fault")
    assert "ActivePowerLimit_kW" in got
    assert "Internal Power Limit" in got
    assert "External Power Limit" in got
    assert "Electric Power Setpoint" in got
    k_names = _sema("6 - Kiyikoy WPP")
    k_got = R(k_names, "availability_fault")
    assert any("derate" in str(c).lower().replace(" ", "").replace("_", "")
               for c in k_got), k_got


# ================================================================ M2
def test_m2_dar_genis_onbellek_izolasyonu(tmp_path):
    """Dar profil ile full profil önbellekte birbirini ezmez."""
    import pandas as pd
    from loaders import parquet_loader as _pq
    df = pd.DataFrame({
        "PCTimeStamp": pd.date_range("2026-01-01", periods=12, freq="10min"),
        "Turbine": ["WTG01"] * 12,
        "ActivePower_kW": range(12),
        "WindSpeed_ms": [5.0] * 12,
        "AmbientTemp_C": [15.0] * 12,
        "Blades PitchAngle Avg.": [1.0] * 12,
        "Is_Pure_Normal": [True] * 12,
        "Gap_Filled": [False] * 12,
        "Data_Source": ["Orijinal"] * 12,
    })
    p = tmp_path / "m2_iso.parquet"
    df.to_parquet(p, index=False)
    sp = str(p)
    _pq.load_parquet_cached.clear()
    dar = _pq.load_parquet_cached(sp, column_profile="core_pc")
    full = _pq.load_parquet_cached(sp, column_profile="full")
    assert set(dar.columns) < set(full.columns), "Dar profil alt kume olmali"
    assert "Blades PitchAngle Avg." not in dar.columns
    assert "Blades PitchAngle Avg." in full.columns
    # Dar sonucu kirletmek full'u etkilememeli (kopya izolasyonu).
    dar["ActivePower_kW"] = -999.0
    full2 = _pq.load_parquet_cached(sp, column_profile="full")
    assert (full2["ActivePower_kW"] >= 0).all()
    # Tekrar dar okuma onbellekten ayni dar kumeyi dondurur (genis ezmemis).
    dar2 = _pq.load_parquet_cached(sp, column_profile="core_pc")
    assert list(dar2.columns) == list(dar.columns)
    _pq.load_parquet_cached.clear()


def test_m2_acik_columns_parametresi_profili_ezer():
    """Açık `columns` verilirse profil işletilmez (eski davranış korunur)."""
    import pandas as pd
    from loaders import parquet_loader as _pq
    df = pd.DataFrame({
        "PCTimeStamp": pd.date_range("2026-01-01", periods=4, freq="10min"),
        "Turbine": ["WTG01"] * 4,
        "ActivePower_kW": [1.0, 2.0, 3.0, 4.0],
        "WindSpeed_ms": [5.0] * 4,
    })
    p = _pq.os.path.join(str(KOK), "data", "santraller", "2 - Bandirma WPP", "scada.parquet")
    assert __import__("os").path.exists(p), "Bandirma parquet yok"
    _pq.load_parquet_cached.clear()
    got = _pq.load_parquet_cached(
        p, columns=("Turbine", "ActivePower_kW"), column_profile="core_pc",
    )
    assert list(got.columns) == ["Turbine", "ActivePower_kW"]
    _pq.load_parquet_cached.clear()


def test_m2_load_scada_for_plant_profil_parametresi():
    """`load_scada_for_plant` profil parametresini aynen geçirir."""
    from services import plant_data_service as _pd
    df_full, _ = _pd.load_scada_for_plant("2 - Bandirma WPP")
    df_dar, _ = _pd.load_scada_for_plant("2 - Bandirma WPP",
                                         column_profile="core_pc")
    assert df_full is not None and df_dar is not None
    assert set(df_dar.columns) <= set(df_full.columns)
    assert len(df_dar.columns) < len(df_full.columns)
    assert "ActivePower_kW" in df_dar.columns
    assert "PCTimeStamp" in df_dar.columns


def test_m2_profil_kapsama_sozlesmesi():
    """Yükseltme kuralı: dar->geniş yeniden yükler, geniş->dar okumaz."""
    from config.scada_column_profiles import profile_covers
    assert profile_covers("core_pc", "core_pc") is True
    assert profile_covers("full", "core_pc") is True
    assert profile_covers("full", "full") is True
    assert profile_covers("core_pc", "full") is False
    assert profile_covers("core_pc", "wind_dir") is False
    assert profile_covers("wind_dir", "core_pc") is True
    assert profile_covers("pitch_yaw", "core_pc") is True
    assert profile_covers("core_pc", "pitch_yaw") is False
    assert profile_covers(None, "core_pc") is False
    assert profile_covers("", "core_pc") is False
    assert profile_covers("bilinmeyen", "core_pc") is False


def test_m2_sidebar_profil_izleme_kablolu():
    """Sidebar profil takibi + kapsama kuralını kullanır (M2 kablo)."""
    src = (KOK / "navigation" / "sidebar_data_and_filters.py").read_text(
        encoding="utf-8")
    assert "_loaded_scada_profile" in src
    assert "profile_covers" in src
    assert "column_profile=_WANTED_SCADA_PROFILE" in src or \
        "column_profile = _WANTED_SCADA_PROFILE" in src or \
        "column_profile=_WANTED_SCADA_PROFILE" in src


# ================================================================ M3
def test_m3_dar_cozum_fullun_alt_kumesi_tum_santraller():
    """ÖLÜ-KOLON KURALI: her dar profil çözümü full çözümün alt kümesidir.

    Kilitlenen davranış: dar profilde full'de olmayan yeni kolon asla
    görünmez (Bandırma `Relative Avg.` / `Pitch StdDev` vakası).
    """
    from config import scada_column_profiles as P
    profiller = ["core_pc", "wind_dir", "pitch_yaw", "availability_fault",
                 ["core_pc", "wind_dir"],
                 ["core_pc", "pitch_yaw", "availability_fault", "wind_dir"]]
    for santral in WPP_SANTRALLER:
        names = _sema(santral)
        full = set(P.resolve_columns_for_profile(names, "full"))
        for prof in profiller:
            dar = set(P.resolve_columns_for_profile(names, prof))
            assert dar <= full, f"{santral} {prof}: full disi {sorted(dar - full)}"


def test_m3_olu_kolon_darda_asla_yok_bandirma():
    from config import scada_column_profiles as P
    names = _sema("2 - Bandirma WPP")
    assert "Ambient WindDir Relative Avg." in names  # semada var,
    assert "Blades PitchAngle StdDev" in names      # ama ikisi de ölü.
    for prof in ("core_pc", "wind_dir", "pitch_yaw", "availability_fault",
                 "full"):
        got = P.resolve_columns_for_profile(names, prof)
        assert "Ambient WindDir Relative Avg." not in got, prof
        assert "Blades PitchAngle StdDev" not in got, prof
    # Yaw sayfası bugünkü full davranışla aynı kolonu görür (WindDir_deg).
    yaw = P.resolve_columns_for_profile(names, "wind_dir")
    assert "WindDir_deg" in yaw


def test_m3_sidebar_etiket_haritasi():
    from config.scada_column_profiles import wanted_scada_profile as W
    assert W("turb", "🌪️ Rüzgar Senaryosu (Deneysel)") == "core_pc"
    assert W("turb", "🧪 Rüzgar Senaryosu (Deneysel)") == "core_pc"
    assert W("an", "💨 Rüzgar Analizi") == ["core_pc", "wind_dir"]
    uni = W("an", "📈 Performans ve Güç Eğrisi")
    assert set(uni) == {"core_pc", "pitch_yaw", "availability_fault",
                        "wind_dir"}, uni
    uni2 = W("turb", "🛠️ Anomali & Arıza Teşhisi")
    assert set(uni2) == set(uni)
    assert W("turb", "Arıza ve Duruş Analizi") == "full"
    assert W("an", "🛡️ Değişiklik & Denetim Logları") == "full"
    assert W("turb", "boyle bir sayfa yok") == "full"
    assert W("turb", None) == "full"
    assert W("turb", "") == "full"


def test_m3_yukleyici_liste_profili_kabul_eder(tmp_path):
    """Liste profil (sayfa birleşimi) yükleyicide full'e düşmez."""
    import pandas as pd
    from loaders import parquet_loader as _pq
    df = pd.DataFrame({
        "PCTimeStamp": pd.date_range("2026-01-01", periods=12, freq="10min"),
        "Turbine": ["WTG01"] * 12,
        "ActivePower_kW": range(12),
        "WindSpeed_ms": [5.0] * 12,
        "WindDir_deg": [180.0] * 12,
        "Blades BladeA Load": [0.0] * 12,  # ölü kolon
    })
    p = tmp_path / "m3_liste.parquet"
    df.to_parquet(p, index=False)
    _pq.load_parquet_cached.clear()
    try:
        got = _pq.load_parquet_cached(str(p), column_profile=["core_pc", "wind_dir"])
        assert "WindDir_deg" in got.columns
        assert "Blades BladeA Load" not in got.columns
        assert "ActivePower_kW" in got.columns
    finally:
        _pq.load_parquet_cached.clear()


def test_m3_sidebar_dinamik_istenen_profil():
    """Sidebar sayfa etiketinden dinamik profil çözer (M3 kablo)."""
    src = (KOK / "navigation" / "sidebar_data_and_filters.py").read_text(
        encoding="utf-8")
    assert "_wanted_profile_for_sidebar" in src
    assert "wanted_scada_profile" in src
    assert "column_profile=_WANTED_SCADA_PROFILE" in src


def test_m3_ruzgar_analizi_kapsam_kilidi():
    """Rüzgar Analizi [core+wind_dir] sayar çünkü RCA sekmesi DONUKTUR.

    "Otomatik Kök Neden" sekmesi yeniden etkinleştirilirse bu test
    kırmızıya döner; o gün sayfa profili pitch_yaw ile genişletilecek.
    """
    src = (KOK / "views_analysis" / "5_Ruzgar_Analizi.py").read_text(
        encoding="utf-8")
    assert "Otomatik Kök Neden Analizi" in src
    assert "DISABLED_RUZGAR_TABS" in src
    # Dört etkin sekme pitch/limit/derate okumaz (kapsam varsayımı).
    import re
    for sekme in ("tab_rose.py", "tab_anemometer.py", "tab_sector_matrix.py",
                  "tab_wake_map.py"):
        t = (KOK / "views_analysis" / "wind_tabs" / sekme).read_text(
            encoding="utf-8")
        assert not re.search(r"pitch|Pitch|Limit|limit|Derate|derate|"
                             r"Possible|possible", t), sekme


def test_m3_senaryo_slim_kapsam_kilidi():
    """Senaryo sayfası kendi 5 kolonluk okumasını yapar (core_pc yeterli).

    Slim liste değişirse bu test kırmızıya döner; profil yeniden
    değerlendirilecek.
    """
    src = (KOK / "views" / "15_Ruzgar_Senaryosu_Deneysel.py").read_text(
        encoding="utf-8")
    assert "_load_slim_scada_for_scenario" in src
    assert ("needed_cols = [schema.time_col, schema.turbine_col, "
            "schema.wind_col, schema.power_col]") in src
