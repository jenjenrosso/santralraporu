"""P0 güvenlik ve bütünlük düzeltmeleri için birim testleri.

Kapsam:
- P0-1: curtailment CRUD akışının izole kopya parquet üzerinde çalışması,
  canlı `data/` dosyasına dokunulmaması.
- P0-2: düzenleme öncesi doğrulama hatalarının kullanıcıya gösterilip
  kaydın engellenmesi (`_validate_guncelleme`).
- P0-3: yetki servisi çökerse fail-closed yedekler
  (`_guvenli_yetki_cercevesi`).
- P0-4: varsayılan rollerin STANDARD_ROLES içinde olması.
- P0-6: santral seçim listesinin yetkiye göre filtrelenmesi.
- P0-12: silme sonrası ID benzersizliği (max+1) ve talimat
  kopyalama/silme havuzlarının filtredeki tüm kayıtları kapsaması.

NOT: `data/` ve `tests/test_kpi_golden_lock.py` dosyalarına dokunulmaz.
"""
import datetime
import pathlib
import sys
import types

import pandas as pd
import pytest

KOK = pathlib.Path(__file__).resolve().parent.parent


def _st_stub_ekle(monkeypatch):
    """Streamlit çalışma ortamı yokken modül importları için kör stub."""
    stub = types.ModuleType("streamlit")
    def _yok(*a, **k):
        raise RuntimeError("streamlit stub: UI çağrısı testte çalışmaz")
    for _ad in ("cache_data", "cache_resource", "dialog", "fragment",
                "selectbox", "multiselect", "button", "checkbox", "columns",
                "container", "dataframe", "date_input", "error", "expander",
                "form", "form_submit_button", "info", "markdown", "metric",
                "number_input", "radio", "rerun", "select_slider", "session_state",
                "sidebar", "slider", "stop", "success", "text_area", "text_input",
                "time_input", "warning", "caption", "data_editor", "download_button",
                "empty", "header", "plotly_chart", "pyplot", "query_params",
                "subheader", "table", "tabs", "title", "write", "divider",
                "file_uploader", "color_picker", "toggle"):
        setattr(stub, _ad, _yok)
    stub.session_state = {}
    stub.secrets = {}
    monkeypatch.setitem(sys.modules, "streamlit", stub)
    return stub


def _modul_yukle(monkeypatch, gorece_yol, mod_adi):
    import importlib.util
    _st_stub_ekle(monkeypatch)
    spec = importlib.util.spec_from_file_location(mod_adi, str(KOK / gorece_yol))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- P0-4
def test_p0_4_varsayilan_roller_gecerli():
    from utils.role_manager import STANDARD_ROLES
    assert "Operatör" in STANDARD_ROLES
    assert "Operasyon" not in STANDARD_ROLES
    assert "Kullanıcı" not in STANDARD_ROLES


def test_p0_4_kaynakta_gecersiz_varsayilan_yok():
    hub_src = (KOK / "utils" / "user_hub.py").read_text(encoding="utf-8")
    assert '"Operasyon"' not in hub_src, "user_hub.py içinde 'Operasyon' rol yedeği kalmış"
    auth_src = (KOK / "auth" / "auth_manager.py").read_text(encoding="utf-8")
    assert '.get("role", "Kullanıcı")' not in auth_src, "auth_manager.py içinde 'Kullanıcı' rol yedeği kalmış"


# ---------------------------------------------------------------- P0-6
def test_p0_6_secim_kutusu_yetkiyle_filtrelenir():
    src = (KOK / "views_isletme" / "7_Talimat_Girisleri.py").read_text(encoding="utf-8")
    assert "filter_authorized_plants(SANTRAL_LISTESI" in src
    assert "yetkili santral bulunamadı" in src


def test_p0_6_kismi_yetkili_kullanici():
    from utils.role_manager import filter_authorized_plants
    liste = ["Balabanlı", "Bandırma", "Fuat", "Saros"]
    # Bandırma profilindeki kullanıcı yalnızca Bandırma'yı görür.
    out = filter_authorized_plants(liste, role="Mühendis", user_plant="2 - Bandirma WPP")
    assert out == ["Bandırma"], out
    # Hiçbir eşleşme yoksa BOŞ liste döner (fail-closed; asla tümü açılmaz).
    out2 = filter_authorized_plants(liste, role="Mühendis", user_plant="Bilinmeyen Saha")
    assert out2 == []


# ---------------------------------------------------------------- P0-2
def test_p0_2_dogrulama_hatasi_kaydi_engeller():
    from views_isletme.components.talimat_edit_panel import _validate_guncelleme
    df = pd.DataFrame([{
        "sheet_name": "Saros",
        "start_dt": pd.Timestamp("2026-11-28 10:00:00"),
        "end_dt": pd.Timestamp("2026-11-28 11:00:00"),
        "talimat_turu": "YAT TALİMATI",
        "saatlik_kayip_mwh": 800.0,  # Saros kapasitesinin çok üstünde -> hata
        "kgup_mwh": 100.0,
    }])
    errs, _warns = _validate_guncelleme(
        df, "Saros",
        datetime.datetime(2026, 11, 28, 10, 0),
        datetime.datetime(2026, 11, 28, 11, 0),
        kayip_yaz=800.0, e_pos=100.0, e_osos=40.0, orig_idx=0,
    )
    assert errs, "Kapasite tavanını aşan kayıt hata üretmeli (backend koruması UI'da da canlı)"


def test_p0_2_gecerli_kayit_hatasiz_gecer():
    from views_isletme.components.talimat_edit_panel import _validate_guncelleme
    df = pd.DataFrame([{
        "sheet_name": "Saros",
        "start_dt": pd.Timestamp("2026-11-28 10:00:00"),
        "end_dt": pd.Timestamp("2026-11-28 11:00:00"),
        "talimat_turu": "YAT TALİMATI",
        "saatlik_kayip_mwh": 5.0,
        "kgup_mwh": 100.0,
    }])
    errs, _warns = _validate_guncelleme(
        df, "Saros",
        datetime.datetime(2026, 11, 28, 14, 0),
        datetime.datetime(2026, 11, 28, 15, 0),
        kayip_yaz=5.0, e_pos=100.0, e_osos=40.0, orig_idx=5,
    )
    assert errs == [], f"Beklenmeyen hata: {errs}"


# ---------------------------------------------------------------- P0-3
def test_p0_3_yetki_cokunce_fail_closed(monkeypatch):
    salt = _modul_yukle(monkeypatch, "views_isletme/11_Salt_Ariza_Bakim.py", "salt_mod_p0")
    assert hasattr(salt, "_guvenli_yetki_cercevesi")
    # role_manager importunu patlat -> fail-closed beklenir
    monkeypatch.setitem(sys.modules, "utils.role_manager", None)
    can_see, fdf, ipa, hata = salt._guvenli_yetki_cercevesi()
    assert can_see is False
    assert hata, "Hata bilgisi dönmeli (log + uyarı için)"
    assert ipa("2 - Bandirma WPP") is False
    assert ipa("") is False
    df = pd.DataFrame([{"plant_id": "2 - Bandirma WPP", "x": 1}])
    out = fdf(df, "plant_id")
    assert out.empty, "Fail-closed filtre boş çerçeve döndürmeli"


# ---------------------------------------------------------------- P0-12
def test_p0_12_silme_sonrasi_id_benzersizligi(monkeypatch):
    m3 = _modul_yukle(monkeypatch, "views_isletme/3_Islem_Kaydi.py", "islem_p0")
    veriler = [{"id": "ISL-2026-001"}, {"id": "ISL-2026-002"}, {"id": "ISL-2026-005"}]
    assert m3._sonraki_islem_no(veriler) == 6
    # Ortadaki kayıt silinse bile sayaç geriye sarmaz.
    veriler2 = [{"id": "ISL-2026-001"}, {"id": "ISL-2026-005"}]
    assert m3._sonraki_islem_no(veriler2) == 6
    assert m3._sonraki_islem_no([]) == 1
    # Bozuk ID'ler atlanır.
    assert m3._sonraki_islem_no([{"id": "bozuk"}, {}]) == 1

    m4 = _modul_yukle(monkeypatch, "views_isletme/4_Periyodik_Termin_Takibi.py", "termin_p0")
    assert m4._sonraki_termin_no([{"id": "TRM-2026-001"}, {"id": "TRM-2026-009"}]) == 10
    assert m4._sonraki_termin_no([]) == 1

    mc = _modul_yukle(monkeypatch, "views_isletme/training_tabs/tab_certificates.py", "cert_p0")
    assert mc._sonraki_sertifika_no([{"id": "CERT-101"}, {"id": "CERT-150"}]) == 151
    assert mc._sonraki_sertifika_no([]) == 101

    mp = _modul_yukle(monkeypatch, "views_isletme/training_tabs/tab_plans.py", "plan_p0")
    assert mp._sonraki_plan_no([{"id": "PLAN-2026-001"}, {"id": "PLAN-2026-007"}]) == 8
    assert mp._sonraki_plan_no([]) == 1


def test_p0_12_talimat_kopya_silme_havuzu_tum_kayitlar():
    src = (KOK / "views_isletme" / "7_Talimat_Girisleri.py").read_text(encoding="utf-8")
    assert "df_table.head(30)" not in src, "Kopya havuzundaki ilk-30 dilimi kalkmalı"
    assert "df_scope.index[-20:]" not in src, "Silme havuzundaki son-20 dilimi kalkmalı"


# ---------------------------------------------------------------- P0-1
def test_p0_1_canli_dosyaya_dokunulmaz(monkeypatch, tmp_path):
    """CRUD akışı izole kopyada çalışır; canlı parquet değişmez."""
    import services.curtailment_service as cs

    canli = KOK / "data" / "ortak" / "curtailment_intervals.parquet"
    canli_var = canli.exists()
    if canli_var:
        mt_once = (canli.stat().st_mtime_ns, canli.stat().st_size)
    else:
        mt_once = None

    tohum = pd.DataFrame([{
        "sheet_name": "Saros",
        "start_dt": pd.Timestamp("2026-10-21 13:00:00"),
        "end_dt": pd.Timestamp("2026-10-21 14:00:00"),
        "talimat_turu": "YAT TALİMATI",
        "talimat_suresi_saat": 1.0,
        "possible_power_mwh": 45.0,
        "kgup_mwh": 40.0,
        "saatlik_kayip_mwh": 4.0,
        "uyari": "tohum kayit",
        "kaynak": "web_form (Test)",
    }])
    p = tmp_path / "curtailment_intervals.parquet"
    tohum.to_parquet(p, index=False)
    monkeypatch.setattr(cs, "get_parquet_path", lambda: str(p))

    assert len(cs.load_curtailment_dataframe()) == 1
    ok, msg = cs.add_curtailment_entry(
        santral_adi="Saros",
        start_dt=datetime.datetime(2026, 10, 21, 14, 0),
        end_dt=datetime.datetime(2026, 10, 21, 15, 0),
        talimat_turu="YAT TALİMATI", kayip_mwh=12.5,
        kgup_mwh=45.0, talimat_mwh=15.0,
        aciklama="P0-1 izolasyon", ekleyen_kullanici="Unit Test",
    )
    assert ok, msg
    assert len(cs.load_curtailment_dataframe()) == 2
    df = cs.load_curtailment_dataframe()
    idx = int(df[df["uyari"] == "P0-1 izolasyon"].index[0])
    ok_u, _ = cs.update_curtailment_entry(
        index=idx, santral_adi="Saros",
        start_dt=datetime.datetime(2026, 10, 21, 14, 0),
        end_dt=datetime.datetime(2026, 10, 21, 15, 0),
        talimat_turu="YAT TALİMATI", kayip_mwh=10.0,
        aciklama="P0-1 izolasyon", duzenleyen_kullanici="Unit Test",
    )
    assert ok_u
    ok_c, _ = cs.duplicate_curtailment_entry(index=idx)
    assert ok_c
    assert len(cs.load_curtailment_dataframe()) == 3
    df2 = cs.load_curtailment_dataframe()
    kpy = df2[df2["uyari"].str.contains("Kopya", na=False)].index
    assert len(kpy) == 1
    ok_d, _ = cs.delete_curtailment_entry(int(kpy[0]))
    assert ok_d
    assert len(cs.load_curtailment_dataframe()) == 2

    if canli_var:
        mt_son = (canli.stat().st_mtime_ns, canli.stat().st_size)
        assert mt_son == mt_once, "Canlı parquet değişmiş!"


# ================================================================ P0-5: DGA
@pytest.fixture
def _dga_izole(monkeypatch, tmp_path):
    """DGA parquet dosyalarını tmp dizinine yönlendirir (canlı data'ya yazılmaz)."""
    import services.dga_service as ds
    monkeypatch.setattr(ds, "SAMPLES_FILE", tmp_path / "dga_samples.parquet")
    monkeypatch.setattr(ds, "TRANSFORMERS_FILE", tmp_path / "dga_transformers.parquet")
    monkeypatch.setattr(ds, "AUDIT_FILE", tmp_path / "dga_audit.parquet")
    monkeypatch.setattr(
        ds, "get_transformers_df",
        lambda *a, **k: pd.DataFrame(columns=ds.TRANSFORMER_COLS),
    )
    ds.clear_dga_cache()
    return ds


def _ornek(trafa="TR-1", **gaz):
    d = {"trafo_id": "T-TEST-1", "trafo_name": trafa, "plant": "Test WPP",
         "sample_date": "2026-11-01", "source": "main", "treatment_stage": "yok"}
    d.update(gaz)
    return d


def test_p0_5_tdcg_her_zaman_gaz_toplamindan(_dga_izole):
    ds = _dga_izole
    sid = ds.upsert_sample(_ornek(h2=10.0, ch4=20.0, co=30.0, c2h6=5.0,
                                  c2h4=5.0, c2h2=0.0, tdcg=9999.0), username="t")
    df = ds.get_samples_df()
    row = df[df["sample_id"] == sid].iloc[0]
    assert float(row["tdcg"]) == pytest.approx(70.0), \
        "Gaz toplamı > 0 iken dışarıdan gelen tdcg hesaplananı ezemez"


def test_p0_5_tdcg_yedek_sadece_gazlar_bosken(_dga_izole):
    ds = _dga_izole
    sid = ds.upsert_sample(_ornek(tdcg=123.4), username="t")
    df = ds.get_samples_df()
    row = df[df["sample_id"] == sid].iloc[0]
    assert float(row["tdcg"]) == pytest.approx(123.4)


def test_p0_5_negatif_gaz_reddedilir(_dga_izole):
    ds = _dga_izole
    with pytest.raises(ValueError):
        ds.upsert_sample(_ornek(h2=-5.0), username="t")
    df = ds.get_samples_df()
    assert df.empty, "Reddedilen kayıt dosyaya yazılmamalı"


def test_p0_5_verified_varsayilan_false(_dga_izole):
    ds = _dga_izole
    sid = ds.upsert_sample(_ornek(h2=5.0), username="t")
    df = ds.get_samples_df()
    row = df[df["sample_id"] == sid].iloc[0]
    assert bool(row["verified"]) is False, \
        "verified açıkça verilmedikçe False olmalı"


def test_p0_5_olculmemis_deger_nan_korunur(_dga_izole):
    import services.dga_service as ds
    # Ölçülmemiş gazla dosyaya yazılmış bir parquet okununca NaN korunur
    # (eski davranış 0.0 gömüyordu).
    df0 = pd.DataFrame([{
        "sample_id": "S-NAN-1", "trafo_id": "T-TEST-1", "trafo_name": "TR-1",
        "plant": "Test WPP", "sample_date": "2026-11-01",
        "source": "main", "treatment_stage": "yok",
        "h2": 5.0, "ch4": float("nan"),
    }])
    df0.to_parquet(ds.SAMPLES_FILE, index=False)
    ds.clear_dga_cache()
    df = ds.get_samples_df()
    row = df[df["sample_id"] == "S-NAN-1"].iloc[0]
    assert pd.isna(row["ch4"]), \
        f"Ölçülmemiş gaz NaN kalmalı (0.0 gömülmemeli), bulunan: {row['ch4']!r}"


def test_p0_5_motor_nan_eksik_sayar():
    from services.dga.engine import analyze_dga
    import math
    res = analyze_dga({"H2": math.nan, "CH4": 10.0, "CO": 0.0, "CO2": 0.0,
                       "C2H6": 0.0, "C2H4": 0.0, "C2H2": 0.0,
                       "O2": 0.0, "N2": 0.0, "H2O": 0.0})
    assert "H2" in res.missing_gases, "NaN gaz eksik sayılmalı"


# ================================================================ P0-7
def test_p0_7_bildirim_metadatasiz_false_doner():
    from services.fault.notification import dispatch_anomaly_notification
    ok, msg = dispatch_anomaly_notification(
        plant_name="Test", turbine_id="WTG01",
        subject="x", html_body="<p>x</p>",
        to_emails=["a@b.c"], cc_emails=[],
        action_metadata=None,
    )
    assert ok is False
    assert "aksiyon bilgisi" in msg


def test_p0_7_metadatasiz_to_cc_yok_sayilmaz_hata_vermez():
    from services.fault.notification import dispatch_anomaly_notification
    ok, msg = dispatch_anomaly_notification(
        plant_name="Test", turbine_id="WTG01",
        subject="x", html_body="<p>x</p>",
    )
    assert ok is False and isinstance(msg, str) and msg


def test_p0_7_kapali_kontrolu_merkezi_ve_tutarli():
    from services.fault.notification import is_action_closed, is_action_open
    for kapali in ["Çözüldü", "Kapatıldı", "Çözüldü & Kapatıldı",
                   "x Çözüldü y", "Kapatıldı (test)"]:
        assert is_action_closed(kapali) is True, kapali
        assert is_action_open(kapali) is False, kapali
    for acik in ["Açık", "Açık (Yanıt Bekleniyor)", "İncelemede / Müdahale Planlandı",
                 "Beklemede (Yedek Parça vb.)", "", None]:
        assert is_action_closed(acik) is False, repr(acik)
        assert is_action_open(acik) is True, repr(acik)


def test_p0_7_iki_dosyada_da_merkezi_fonksiyon():
    kok = pathlib.Path(__file__).resolve().parent.parent
    takip = (kok / "views" / "components" / "action_tracking_tab.py").read_text(encoding="utf-8")
    detay = (kok / "views" / "components" / "action_detail_panel.py").read_text(encoding="utf-8")
    assert "_is_action_open(" in takip
    assert "_is_action_closed(" in detay
    assert '"Çözüldü" not in' not in takip and "'Çözüldü' not in" not in takip
    assert '("Çözüldü" in a_status' not in detay


# ================================================================ P0-9
def test_p0_9_crc32_deterministik():
    import zlib
    from services.era5_service import _crc32
    assert _crc32("w_2026_9_İzmir") == zlib.crc32("w_2026_9_İzmir".encode("utf-8"))
    assert _crc32("w_2026_9_İzmir") == _crc32("w_2026_9_İzmir")
    assert _crc32("a") != _crc32("b")


def test_p0_9_builtin_hash_kullanilmiyor():
    import re
    src = (KOK / "services" / "era5_service.py").read_text(encoding="utf-8")
    for i, satir in enumerate(src.splitlines(), 1):
        s = satir.strip()
        if s.startswith("#") or s.startswith('"""') or "_crc32" in s or "zlib" in s or "hashlib" in s:
            continue
        assert not re.search(r"(?<![\w_.])hash\s*\(", s), \
            f"Satır {i}: built-in hash() kalmış: {s[:100]}"


def test_p0_9_kaynak_etiketi_durust_ve_uretim_deterministik(monkeypatch, tmp_path):
    import services.era5_service as era
    monkeypatch.setattr(era, "PARQUET_FILE", "era5_test_demo.parquet")
    monkeypatch.setattr(era, "get_parquet_path", lambda: str(tmp_path / "era5_test_demo.parquet"))
    df1 = era._generate_realistic_era5_anomalies()
    df2 = era._generate_realistic_era5_anomalies()
    assert set(df1["kaynak"].unique()) == {"Sentetik İklim Profili (Demo — Gerçek ERA5 Değil)"}
    assert "ECMWF" not in " ".join(df1["kaynak"].unique())
    pd.testing.assert_frame_equal(df1.reset_index(drop=True), df2.reset_index(drop=True))


def test_p0_9_ekranda_demo_uyarisi_var():
    src = (KOK / "views_forecast" / "5_ERA5_Ruzgar_Sapma_Haritasi.py").read_text(encoding="utf-8")
    assert "Demo Verisi" in src and "gerçek ERA5" in src


# ================================================================ P0-10
def test_p0_10_borusan_aktif_santral_uyumu():
    from services.epias_service import BORUSAN_PLANTS
    from services.data_health_service import ACTIVE_PLANTS
    klasorler = {str(p.get("plant_key", "")).split("(")[0].strip() for p in BORUSAN_PLANTS}
    assert klasorler, "BORUSAN_PLANTS boş olamaz"
    eksik = [k for k in klasorler if k not in ACTIVE_PLANTS]
    assert not eksik, f"Sağlık raporunda görünmeyen santrallar: {eksik}"
    kiyikoy = [k for k in ACTIVE_PLANTS if "Kiyikoy" in k]
    assert kiyikoy == ["6 - Kiyikoy WPP"], f"Kıyıköy tek klasörde birleşmeli: {kiyikoy}"


def test_p0_10_kiyikoy_iki_parca_birlesir_tekil_kayip_yok():
    ts = pd.Timestamp("2026-05-01 10:00:00")
    kirklareli = pd.DataFrame([{
        "Timestamp": ts, "Plant_Key": "6 - Kiyikoy WPP (Kirklareli)",
        "Generation_MWh": 60.0}])
    tekirdag = pd.DataFrame([{
        "Timestamp": ts, "Plant_Key": "6 - Kiyikoy WPP (Tekirdag)",
        "Generation_MWh": 40.0}])
    birlesik = (pd.concat([kirklareli, tekirdag], ignore_index=True)
                .drop_duplicates(subset=["Timestamp", "Plant_Key"], keep="last"))
    assert len(birlesik) == 2, "İki parça farklı Plant_Key ile korunmalı"
    ayni = pd.concat([kirklareli, kirklareli], ignore_index=True) \
        .drop_duplicates(subset=["Timestamp", "Plant_Key"], keep="last")
    assert len(ayni) == 1, "Aynı (zaman, santral) tekrarı tekilleşmeli"


def test_p0_10_epias_birlestirme_sozlesmesi_kilitli():
    src = (KOK / "services" / "epias_service.py").read_text(encoding="utf-8")
    assert src.count('drop_duplicates(subset=["Timestamp", "Plant_Key"]') >= 4, \
        "Kıyıköy birleştirme sözleşmesi (Timestamp+Plant_Key) korunmalı"


# ================================================================ P0-11
def test_p0_11_form_uyari_esigi_degismedi():
    from services.curtailment_service import validate_curtailment_entry
    df = pd.DataFrame([{
        "sheet_name": "Saros",
        "start_dt": pd.Timestamp("2026-06-01 10:00:00"),
        "end_dt": pd.Timestamp("2026-06-01 11:00:00"),
        "talimat_turu": "YAT TALİMATI", "talimat_suresi_saat": 1.0,
        "possible_power_mwh": 9.5, "kgup_mwh": 20.0, "osos_uretim_mwh": 10.0,
        "saatlik_kayip_mwh": 0.0}])
    errs, warns = validate_curtailment_entry(
        df, "Saros",
        datetime.datetime(2026, 6, 1, 12, 0), datetime.datetime(2026, 6, 1, 13, 0),
        kayip_mwh=0.0, possible_power_mwh=9.5, osos_uretim_mwh=10.0)
    assert errs == []
    assert any("Possible Power" in w for w in warns), \
        "0.98 form uyarısı aynen çalışmalı (Bölüm 2.7 değişmedi)"


def test_p0_11_denetim_detayi_gercek_esigi_yaziyor():
    from services.curtailment_service import audit_curtailment_dataframe
    df = pd.DataFrame([{
        "sheet_name": "Fuat",
        "start_dt": pd.Timestamp("2026-05-16 10:00:00"),
        "end_dt": pd.Timestamp("2026-05-16 11:00:00"),
        "talimat_turu": "YAT TALİMATI", "talimat_suresi_saat": 1.0,
        "possible_power_mwh": 0.86, "kgup_mwh": 10.0, "osos_uretim_mwh": 12.83,
        "saatlik_kayip_mwh": 0.0}])
    rep = audit_curtailment_dataframe(df)
    assert not rep.empty
    tut = rep[rep["issue_type"] == "possible_osos_tutarsizligi"]
    assert not tut.empty
    detay = str(tut.iloc[0]["detail"])
    assert "x 0.98" not in detay, f"Yanlış eşik metni kalmış: {detay}"
    assert "0.80" in detay and "0.95" in detay, f"Gerçek eşikler yazılmalı: {detay}"


# ================================================== Eğitim sekmeleri fail-closed
def test_p0_tabs_yetki_cokunce_kayit_engellenir(monkeypatch):
    import sys as _sys
    cert = _modul_yukle(monkeypatch, "views_isletme/training_tabs/tab_certificates.py", "cert_p0x")
    plan = _modul_yukle(monkeypatch, "views_isletme/training_tabs/tab_plans.py", "plan_p0x")
    assert hasattr(cert, "_saha_yetkili_mi") and hasattr(plan, "_saha_yetkili_mi")
    # role_manager importu patlat -> iki sekmede de fail-closed False
    monkeypatch.setitem(_sys.modules, "utils.role_manager", None)
    assert cert._saha_yetkili_mi("2 - Bandirma WPP") is False
    assert plan._saha_yetkili_mi("2 - Bandirma WPP") is False


def test_p0_tabs_fail_open_deseni_kalmadi():
    for rel in ("views_isletme/training_tabs/tab_certificates.py",
                "views_isletme/training_tabs/tab_plans.py"):
        src = (KOK / rel).read_text(encoding="utf-8")
        assert "_saha_ok = True" not in src, f"{rel}: fail-open yedek kalmış"
        assert "_plan_saha_ok = True" not in src, f"{rel}: fail-open yedek kalmış"
        assert 'saha_list = ["-- Saha Seçiniz --", "Tümü / Merkez"]' not in src, \
            f"{rel}: kısıtsız saha listesi yedeği kalmış"
