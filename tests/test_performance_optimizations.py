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
        "views_forecast/5_ERA5_Ruzgar_Sapma_Haritasi.py",
        "views_isletme/9_Trafo_Termal_Izleme.py",
    ):
        txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "st.tabs(" not in txt, f"{rel} gizli sekme yükü oluşturan st.tabs kullanmamalı"
        assert "render_horizontal_tabs" in txt, f"{rel} yatay sekme (render_horizontal_tabs) kullanmalı"

    fml = (REPO_ROOT / "views/components/fleet_mode_loader.py").read_text(encoding="utf-8")
    assert "ttl=120" not in fml, "fleet_mode_loader.py mtime imzalı olmalı, ttl=120 olmamalı"
