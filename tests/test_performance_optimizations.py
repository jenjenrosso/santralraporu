"""Performans & önbellek regresyon testleri (Paket 1A, 1B ve Paket 2).

Canlı `data/` dosyalarına dokunmadan tüm garantileri tmp_path + sözleşme
testleriyle kilitler.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

import pandas as pd


REPO_ROOT = Path(__file__).resolve().parent.parent


def test_per_plant_curtailment_signature_isolates_plants(tmp_path):
    """Fuat'a yeni YAT satırı eklenince Bandırma'nın imzası değişmemeli."""
    from loaders.daily_summary_builder import _plant_curtailment_signature

    pq_path = tmp_path / "curtailment_intervals.parquet"
    df1 = pd.DataFrame([
        {"sheet_name": "Fuat", "start_dt": pd.Timestamp("2026-05-01 10:00"), "end_dt": pd.Timestamp("2026-05-01 11:00"),
         "talimat_turu": "YAT", "saatlik_kayip_mwh": 10.0, "kgup_mwh": 25.0},
        {"sheet_name": "Bandırma", "start_dt": pd.Timestamp("2026-05-01 10:00"), "end_dt": pd.Timestamp("2026-05-01 11:00"),
         "talimat_turu": "YAT", "saatlik_kayip_mwh": 30.0, "kgup_mwh": 80.0},
    ])
    df1.to_parquet(pq_path, index=False)

    f1 = _plant_curtailment_signature("3 - Fuat WPP", str(pq_path))
    b1 = _plant_curtailment_signature("2 - Bandirma WPP", str(pq_path))
    k1 = _plant_curtailment_signature("7 - Koru WPP", str(pq_path))
    assert f1 != "empty" and b1 != "empty" and k1 == "empty"

    # Yalnızca Fuat'a yeni kayıt ekle
    time.sleep(0.02)
    df2 = pd.concat([df1, pd.DataFrame([{
        "sheet_name": "Fuat", "start_dt": pd.Timestamp("2026-05-02 12:00"), "end_dt": pd.Timestamp("2026-05-02 13:00"),
        "talimat_turu": "YAT", "saatlik_kayip_mwh": 12.5, "kgup_mwh": 25.0,
    }])], ignore_index=True)
    df2.to_parquet(pq_path, index=False)

    f2 = _plant_curtailment_signature("3 - Fuat WPP", str(pq_path))
    b2 = _plant_curtailment_signature("2 - Bandirma WPP", str(pq_path))
    assert f2 != f1, "Fuat kaydı değişince Fuat imzası değişmeli"
    assert b2 == b1, "Fuat kaydı değişince Bandırma imzası değişmemeli!"


def test_per_plant_major_signature_isolates_plants(tmp_path):
    """Bir santrale majör duruş eklendiğinde diğer santrallerin imzası değişmemeli."""
    from loaders.daily_summary_builder import _plant_major_signature

    db_path = tmp_path / "major_downtimes.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """CREATE TABLE major_downtimes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plant_id TEXT, turbine TEXT, start_ts TEXT, end_ts TEXT,
            is_ongoing INTEGER, event_type TEXT, power_limit_kw REAL,
            manual_lost_kwh REAL, computed_lost_kwh REAL, status TEXT, updated_at TEXT
        )"""
    )
    conn.execute(
        "INSERT INTO major_downtimes VALUES (NULL,'3 - Fuat WPP','WTG01','2026-05-01 00:00','2026-05-02 00:00',0,'Tam Duruş',NULL,NULL,1000.0,'Aktif','2026-05-02')"
    )
    conn.execute(
        "INSERT INTO major_downtimes VALUES (NULL,'2 - Bandirma WPP','WTG05','2026-05-01 00:00','2026-05-02 00:00',0,'Tam Duruş',NULL,NULL,2000.0,'Aktif','2026-05-02')"
    )
    conn.commit()
    conn.close()

    f1 = _plant_major_signature("3 - Fuat WPP", str(db_path))
    b1 = _plant_major_signature("2 - Bandirma WPP", str(db_path))
    assert f1 != "empty" and b1 != "empty"

    time.sleep(0.02)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO major_downtimes VALUES (NULL,'3 - Fuat WPP','WTG02','2026-05-03 00:00','2026-05-04 00:00',0,'Tam Duruş',NULL,NULL,1500.0,'Aktif','2026-05-04')"
    )
    conn.commit()
    conn.close()

    f2 = _plant_major_signature("3 - Fuat WPP", str(db_path))
    b2 = _plant_major_signature("2 - Bandirma WPP", str(db_path))
    assert f2 != f1
    assert b2 == b1


def test_provenance_mismatch_plant_shared_keys_and_legacy():
    from loaders.daily_summary_builder import provenance_mismatch

    base = {"code_hash": "aaa", "deps_hash": "bbb", "schema_hash": "ccc"}
    curr = {**base, "plant_curt_hash": "c1", "plant_major_hash": "m1"}
    # Eski provenance (plant_* anahtarsız): provenance_mismatch geriye uyumlu boş döner
    assert provenance_mismatch(base, curr) == []
    # Yeni provenance aynıysa boş döner
    assert provenance_mismatch({**base, "plant_curt_hash": "c1", "plant_major_hash": "m1"}, curr) == []
    # Yalnızca bu santralin curtailment'i değişirse yakalar
    assert provenance_mismatch({**base, "plant_curt_hash": "c0", "plant_major_hash": "m1"}, curr) == ["plant_curt_hash"]
    # Yalnızca bu santralin major'u değişirse yakalar
    assert provenance_mismatch({**base, "plant_curt_hash": "c1", "plant_major_hash": "m0"}, curr) == ["plant_major_hash"]


def test_role_permissions_mtime_cache_and_isolation(tmp_path, monkeypatch):
    import utils.role_manager as rm

    pfile = tmp_path / "role_permissions.json"
    monkeypatch.setattr(rm, "ROLE_PERMISSIONS_FILE", str(pfile))
    rm._ROLE_PERMS_CACHE["sig"] = None
    rm._ROLE_PERMS_CACHE["data"] = None

    init_data = rm.get_default_permissions()
    rm.save_role_permissions(init_data)

    d1 = rm.load_role_permissions()
    first_role = next(k for k in d1 if k != "Sistem Yöneticisi" and not k.startswith("_"))
    orig_mods = list(d1[first_role]["modules"])
    # Dış mutasyon önbelleği kirletmemeli
    d1[first_role]["modules"] = []
    d2 = rm.load_role_permissions()
    assert d2[first_role]["modules"] == orig_mods

    # Dosya güncellenince önbellek anında tazelenmeli
    time.sleep(0.02)
    d2["TestRol"] = {"modules": ["turbine"], "pages": {"turbine": ["📊 Filo Özeti"]}}
    rm.save_role_permissions(d2)
    d3 = rm.load_role_permissions()
    assert "TestRol" in d3


def test_theme_css_mtime_cache(tmp_path, monkeypatch):
    import ui.styles.theme as th

    css_f = tmp_path / "corporate.css"
    css_f.write_text(".a { color: red; }", encoding="utf-8")
    monkeypatch.setattr(th, "CSS_PATH", str(css_f))
    th._ASSET_CACHE["css"] = None

    assert ".a { color: red; }" in th._read_corporate_css()
    time.sleep(0.02)
    css_f.write_text(".b { color: blue; }", encoding="utf-8")
    assert ".b { color: blue; }" in th._read_corporate_css()


def test_perf_source_contracts():
    """Kaldırılan darboğazların geri sızmasını engelleyen sözleşme kilitleri."""
    for rel in (
        "views/1_Yonetici_Ozeti.py",
        "views/3_Ariza_ve_Durus_Analizi.py",
        "views/6_Ariza_Bildirimi.py",
    ):
        txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "release_os_memory(" not in txt, f"{rel} içinde sayfa sonu release_os_memory yasak"

    for rel in (
        "views_isletme/6_Epias_Gerceklesen_Uretim.py",
        "views_isletme/7_Talimat_Girisleri.py",
        "views_isletme/9_Trafo_Termal_Izleme.py",
        "views_isletme/10_Major_Durus_Listesi.py",
        "views_isletme/11_Salt_Ariza_Bakim.py",
        "views_isletme/3_Islem_Kaydi.py",
        "views_forecast/5_ERA5_Ruzgar_Sapma_Haritasi.py",
        "views_assets/2_Santral_ve_Turbinler.py",
        "views_assets/3_Trafo_ve_Salt_Ekipmanlari.py",
        "views_assets/6_Varlik_Agaci_ve_Alt_Ekipmanlar.py",
    ):
        txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "st.tabs(" not in txt, f"{rel} gizli sekme yükü oluşturan st.tabs kullanmamalı"
        assert "render_horizontal_tabs" in txt, f"{rel} yatay sekme (render_horizontal_tabs) kullanmalı"

    fml = (REPO_ROOT / "views/components/fleet_mode_loader.py").read_text(encoding="utf-8")
    assert "ttl=120" not in fml, "fleet_mode_loader.py mtime imzalı olmalı, ttl=120 olmamalı"

    fo = (REPO_ROOT / "views/9_Filo_Ozeti.py").read_text(encoding="utf-8")
    assert "ttl=600" not in fo, "9_Filo_Ozeti.py mtime imzalı olmalı, ttl=600 olmamalı"
    assert "plants_tuple, mtimes_sig" in fo, "9_Filo_Ozeti.py yetkili santralleri cache anahtarına almalı"

    uh = (REPO_ROOT / "utils/user_hub.py").read_text(encoding="utf-8")
    assert "st.tabs(" not in uh, "user_hub.py gizli sekme yükü oluşturan st.tabs kullanmamalı"
    assert "render_horizontal_tabs" in uh


def test_substation_alert_disk_cache_and_pyarrow_filter(tmp_path):
    """Şalt uyarı servisi 2026+ filtresiyle okur ve disk önbelleğinden 2. çağrıda döner."""
    from services.substation_alert_service import (
        detect_plant_outage_candidates_cached,
        _substation_disk_cache_path,
    )

    sc_path = tmp_path / "scada.parquet"
    # 2025 + 2026 sentetik veri: 2026'da 1 gerçek kesinti (6 dilim, 0 kW + telemetri kaybı)
    ts_2025 = pd.date_range("2025-06-01 00:00", periods=6, freq="10min")
    ts_2026 = pd.date_range("2026-04-10 10:00", periods=10, freq="10min")
    rows = []
    for t in ts_2025:
        for turb in ("WTG01", "WTG02", "WTG03", "WTG04"):
            rows.append({"PCTimeStamp": t, "Turbine": turb, "ActivePower_kW": 0.0, "WindSpeed_ms": float("nan"), "Gap_Filled": True})
    for idx, t in enumerate(ts_2026):
        is_out = (2 <= idx <= 7)
        for turb in ("WTG01", "WTG02", "WTG03", "WTG04"):
            rows.append({
                "PCTimeStamp": t,
                "Turbine": turb,
                "ActivePower_kW": 0.0 if is_out else 1500.0,
                "WindSpeed_ms": float("nan") if is_out else 8.0,
                "Gap_Filled": bool(is_out),
            })
    pd.DataFrame(rows).to_parquet(sc_path, index=False)

    mt = os.path.getmtime(sc_path)
    detect_plant_outage_candidates_cached.clear()
    df1 = detect_plant_outage_candidates_cached("Test WPP", str(sc_path), mt, min_year=2026)
    assert len(df1) == 1
    assert pd.Timestamp(df1.iloc[0]["start_dt"]).year == 2026
    assert os.path.exists(_substation_disk_cache_path(str(sc_path), 2026))

    # RAM önbelleği temizlense bile disk önbelleği aynı sonucu döner
    detect_plant_outage_candidates_cached.clear()
    df2 = detect_plant_outage_candidates_cached("Test WPP", str(sc_path), mt, min_year=2026)
    assert len(df2) == 1
    assert df2.iloc[0]["alert_key"] == df1.iloc[0]["alert_key"]


def test_reconcile_curtailment_incremental_isolates_unchanged_plants(monkeypatch):
    """Tek santral değiştiğinde yalnızca o santral yeniden uzlaştırılır, diğeri önbellekten gelir."""
    import services.curtailment_major_reconciler as cmr

    cmr.clear_reconciler_plant_cache()
    calls = []
    orig = cmr.reconcile_curtailment_with_major_downtimes

    def _spy(df_in, *args, **kwargs):
        calls.extend(df_in["sheet_name"].unique().tolist())
        return orig(df_in, *args, **kwargs)

    monkeypatch.setattr(cmr, "reconcile_curtailment_with_major_downtimes", _spy)

    df1 = pd.DataFrame([
        {"sheet_name": "Fuat", "start_dt": pd.Timestamp("2026-05-01 10:00"), "end_dt": pd.Timestamp("2026-05-01 11:00"),
         "talimat_turu": "YAT", "talimat_suresi_saat": 1.0, "saatlik_kayip_mwh": 10.0, "possible_power_mwh": 20.0},
        {"sheet_name": "Koru", "start_dt": pd.Timestamp("2026-05-01 10:00"), "end_dt": pd.Timestamp("2026-05-01 11:00"),
         "talimat_turu": "YAT", "talimat_suresi_saat": 1.0, "saatlik_kayip_mwh": 15.0, "possible_power_mwh": 30.0},
    ])
    res1 = cmr.reconcile_curtailment_incremental(df1, use_scada=False, include_routine_faults=False)
    assert len(res1) == 2
    assert set(calls) == {"Fuat", "Koru"}

    calls.clear()
    # Yalnızca Fuat satırını değiştir
    df2 = df1.copy()
    df2.loc[0, "saatlik_kayip_mwh"] = 12.0
    res2 = cmr.reconcile_curtailment_incremental(df2, use_scada=False, include_routine_faults=False)
    assert len(res2) == 2
    assert calls == ["Fuat"], f"Koru yeniden hesaplanmamalıydı, çağrılanlar: {calls}"
    assert list(res2["sheet_name"]) == ["Fuat", "Koru"]
    cmr.clear_reconciler_plant_cache()


def test_reconcile_curtailment_disk_cache_survives_ram_clear(tmp_path, monkeypatch):
    """RAM önbelleği sıfırlansa bile (sunucu restartı) disk önbelleği 0 yeniden hesaplamayla döner."""
    import services.curtailment_major_reconciler as cmr

    cmr.clear_reconciler_plant_cache()
    calls = []
    orig = cmr.reconcile_curtailment_with_major_downtimes

    def _spy(df_in, *args, **kwargs):
        calls.extend(df_in["sheet_name"].unique().tolist())
        return orig(df_in, *args, **kwargs)

    monkeypatch.setattr(cmr, "reconcile_curtailment_with_major_downtimes", _spy)
    cdir = str(tmp_path / ".yat_reconciled_cache")

    df1 = pd.DataFrame([
        {"sheet_name": "Fuat", "start_dt": pd.Timestamp("2026-05-01 10:00"), "end_dt": pd.Timestamp("2026-05-01 11:00"),
         "talimat_turu": "YAT", "talimat_suresi_saat": 1.0, "saatlik_kayip_mwh": 10.0, "possible_power_mwh": 20.0},
        {"sheet_name": "Koru", "start_dt": pd.Timestamp("2026-05-01 10:00"), "end_dt": pd.Timestamp("2026-05-01 11:00"),
         "talimat_turu": "YAT", "talimat_suresi_saat": 1.0, "saatlik_kayip_mwh": 15.0, "possible_power_mwh": 30.0},
    ])
    res1 = cmr.reconcile_curtailment_incremental(df1, use_scada=False, include_routine_faults=False, disk_cache_dir=cdir)
    assert set(calls) == {"Fuat", "Koru"}

    # Sunucu restart simülasyonu: RAM önbelleğini tamamen temizle
    cmr.clear_reconciler_plant_cache()
    calls.clear()
    res2 = cmr.reconcile_curtailment_incremental(df1, use_scada=False, include_routine_faults=False, disk_cache_dir=cdir)
    assert calls == [], f"Restart sonrası disk önbelleğinden gelmeliydi, çağrılanlar: {calls}"
    assert list(res2["saatlik_kayip_mwh"]) == list(res1["saatlik_kayip_mwh"])
    cmr.clear_reconciler_plant_cache()


def test_meteo_local_cache_and_cooldown(tmp_path, monkeypatch):
    """Open-Meteo yerel parquet'i mtime ile önbellekler ve başarısız/eksik ağ çağrısını cooldown'a alır."""
    import loaders.meteo_service as ms

    pq = tmp_path / "open_meteo_cache.parquet"
    pd.DataFrame({
        "Plant": ["Test WPP"],
        "PCTimeStamp": [pd.Timestamp("2026-05-01 10:00")],
        "WindSpeed": [8.5],
        "Temperature": [18.0],
        "WindDirection": [210.0],
    }).to_parquet(pq, index=False)

    ms._METEO_PARQUET_CACHE.clear()
    ms._METEO_FETCH_COOLDOWN.clear()

    arr = ms.fill_missing_temp_from_local_cache(
        [pd.Timestamp("2026-05-01 10:20"), pd.Timestamp("2026-05-02 10:00")],
        [float("nan"), float("nan")],
        "Test WPP",
        fallback_c=15.0,
        cache_path=str(pq),
    )
    assert float(arr[0]) == 18.0
    assert float(arr[1]) == 15.0
    assert str(os.path.abspath(pq)) in ms._METEO_PARQUET_CACHE

    # Cooldown testi: aynı eksik aralıkta 2. çağrıda requests.get tekrar tetiklenmemeli
    net_calls = []

    def _fail_get(*args, **kwargs):
        net_calls.append(kwargs.get("timeout"))
        raise RuntimeError("offline")

    monkeypatch.setattr(ms.requests, "get", _fail_get)
    monkeypatch.setattr("config.data_paths.oku_ortak", lambda name: pq)
    ms.get_open_meteo_data("Test WPP", 40.0, 27.0, "2026-05-02 00:00", "2026-05-02 02:00")
    ms.get_open_meteo_data("Test WPP", 40.0, 27.0, "2026-05-02 00:00", "2026-05-02 02:00")
    assert len(net_calls) == 1, "Cooldown aynı eksik aralık için ikinci HTTP çağrısını engellemeli"
    assert net_calls[0] == ms._METEO_HTTP_TIMEOUT


def test_enums_yat_and_split_exact_parity_with_bird_and_bat():
    """domain/enums.py hızlandırılmış alt-küme taraması tam anlamıyla aynı maskeleri üretir."""
    from domain.enums import is_yat_dispatch_event_mask, split_utility_and_yat_categories, BAT_SHIELD_CATEGORY

    df = pd.DataFrame([
        {"Turbine": "WTG01", "Category": "Owner", "Event text": "Pause over RCS 1 (Utility)", "Time from": "2026-04-03 10:00", "Duration (Min)": 20.0},
        {"Turbine": "WTG02", "Category": "Owner", "Event text": "Pause over RCS 13 (Remote pause by Owner)", "Time from": "2026-04-03 10:00", "Duration (Min)": 20.0},
        {"Turbine": "WTG03", "Category": "State", "Event text": "Stop due to active-frequency regulator", "Time from": "2026-04-03 10:00", "Duration (Min)": 20.0},
        {"Turbine": "WTG04", "Category": "State", "Event text": "Stop by OPC", "Time from": "2026-04-03 10:00", "Duration (Min)": 20.0},
        {"Turbine": "WTG05", "Category": "Utility", "Event text": "Grid volt above stop lim", "Time from": "2026-04-03 10:00", "Duration (Min)": 20.0},
        {"Turbine": "WTG06", "Category": "Utility", "Event text": "Remote Pow=0,Reactive possible", "Time from": "2026-04-03 10:00", "Duration (Min)": 20.0},
        {"Turbine": "WTG07", "Category": "Environment", "Event text": "WTG paused by Bat Shield", "Time from": "2026-08-10 22:00", "Duration (Min)": 60.0},
    ])
    m = is_yat_dispatch_event_mask(df)
    assert list(m) == [True, False, True, False, False, True, False]
    cats = split_utility_and_yat_categories(df, df_scada=None)
    assert cats.iloc[0] == "YAT / RCS (Talimat)"
    assert cats.iloc[1] == "Owner"
    assert cats.iloc[2] == "YAT / RCS (Talimat)"
    assert cats.iloc[4] == "Utility"
    assert cats.iloc[5] == "YAT / RCS (Talimat)"
    assert cats.iloc[6] == BAT_SHIELD_CATEGORY

