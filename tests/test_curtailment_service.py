"""
Unit tests for Curtailment & Derate Service
"""
import datetime
import pandas as pd
import pytest
from services.curtailment_service import (
    load_curtailment_dataframe,
    add_curtailment_entry,
    delete_curtailment_entry,
    validate_curtailment_entry,
    audit_curtailment_dataframe,
    VALID_TALIMAT_TURLERI
)

def test_curtailment_service_operations(monkeypatch, tmp_path):
    """Ekleme/güncelleme/kopyalama/silme akışı — izole kopya parquet üzerinde.

    Canlı `data/ortak/curtailment_intervals.parquet` dosyasına hiçbir koşulda
    dokunulmaz (P0-1: `get_parquet_path` teste özel geçici dosyaya yönlendirilir).
    """
    import services.curtailment_service as cs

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

    # 1. Okuma
    df_init = cs.load_curtailment_dataframe()
    init_len = len(df_init)
    assert init_len == 1, "Tohum kayıt okunamadı"

    # 2. Ekleme (maks 1 saat kuralına uygun)
    start = datetime.datetime(2026, 10, 21, 14, 0)
    end = datetime.datetime(2026, 10, 21, 15, 0)
    ok, msg = cs.add_curtailment_entry(
        santral_adi="Saros",
        start_dt=start,
        end_dt=end,
        talimat_turu="YAT TALİMATI",
        kayip_mwh=12.5,
        kgup_mwh=45.0,
        talimat_mwh=15.0,
        aciklama="Otomasyon Test Talimatı",
        ekleyen_kullanici="Unit Test"
    )
    assert ok, f"Ekleme başarısız: {msg}"

    df_after_add = cs.load_curtailment_dataframe()
    assert len(df_after_add) == init_len + 1, "Kayıt sayısı 1 artmalıydı"

    # Eklenen kaydı bul
    test_matches = df_after_add[df_after_add["uyari"] == "Otomasyon Test Talimatı"]
    assert len(test_matches) == 1, "Eklenen test kaydı bulunamadı"
    del_target_idx = test_matches.index[0]

    # 3. Güncelleme (satır sayısı sabit kalmalı)
    ok_upd, msg_upd = cs.update_curtailment_entry(
        index=int(del_target_idx),
        santral_adi="Saros",
        start_dt=start,
        end_dt=end,
        talimat_turu="YAT TALİMATI",
        kayip_mwh=10.0,
        kgup_mwh=45.0,
        talimat_mwh=15.0,
        aciklama="Otomasyon Test Talimatı",
        duzenleyen_kullanici="Unit Test",
    )
    assert ok_upd, f"Güncelleme başarısız: {msg_upd}"
    assert len(cs.load_curtailment_dataframe()) == init_len + 1

    # 4. Kopyalama (sonraki saate, satır sayısı +1)
    ok_cpy, msg_cpy = cs.duplicate_curtailment_entry(index=int(del_target_idx))
    assert ok_cpy, f"Kopyalama başarısız: {msg_cpy}"
    assert len(cs.load_curtailment_dataframe()) == init_len + 2

    # 5. Silme (kopya silinir, sayı eski haline döner)
    df_before_del = cs.load_curtailment_dataframe()
    kopya_idx = df_before_del[df_before_del["uyari"].str.contains("Kopya", na=False)].index
    assert len(kopya_idx) == 1, "Kopyalanan kayıt bulunamadı"
    ok_del, msg_del = cs.delete_curtailment_entry(int(kopya_idx[0]))
    assert ok_del, f"Silme başarısız: {msg_del}"

    df_after_del = cs.load_curtailment_dataframe()
    assert len(df_after_del) == init_len + 1, "Silme sonrası kayıt sayısı eski haline dönmeli"

    # 6. Test kaydı temizlenir
    kalan_idx = df_after_del[df_after_del["uyari"] == "Otomasyon Test Talimatı"].index
    assert len(kalan_idx) == 1
    ok_del2, msg_del2 = cs.delete_curtailment_entry(int(kalan_idx[0]))
    assert ok_del2, f"Temizlik silmesi başarısız: {msg_del2}"
    df_final = cs.load_curtailment_dataframe()
    assert len(df_final) == init_len, "Son durumda yalnızca tohum kayıt kalmalı"
    assert len(df_final[df_final["uyari"] == "Otomasyon Test Talimatı"]) == 0, "Test kaydı silinmemiş"


if __name__ == "__main__":
    # Doğrudan çalıştırma canlı dosyaya dokunmasın diye devre dışı;
    # akış pytest ile izole kopya üzerinde test edilir.
    raise SystemExit("pytest ile çalıştırın: pytest tests/test_curtailment_service.py -q")


# --- Yeni testler: hepsi tmp_path + monkeypatch ile, canlı data/'ya dokunulmaz ---

def _seed_df():
    import pandas as pd
    return pd.DataFrame([
        {
            "sheet_name": "Saros",
            "start_dt": pd.Timestamp("2026-03-20 14:00:00"),
            "end_dt": pd.Timestamp("2026-03-20 15:00:00"),
            "tarih": 0, "baslangic_saat": 14.0, "bitis_saat": 15.0,
            "possible_power_mwh": 45.0, "kgup_mwh": 40.0,
            "yat_talimati_mwh": 10.0, "enerji_ticaret_curtailment_mwh": None,
            "yal_talimati_mwh": None, "osos_uretim_mwh": 30.0,
            "talimat_suresi_saat": 1.0, "saatlik_kayip_mwh": 5.0,
            "yat_kgup_orani": "Talimat: 10.0 MW", "uyari": "ilk kayit",
            "talimat_turu": "YAT TALİMATI", "kaynak": "web_form (Test)",
        },
        {
            "sheet_name": "Saros",
            "start_dt": pd.Timestamp("2026-03-20 15:00:00"),
            "end_dt": pd.Timestamp("2026-03-20 16:00:00"),
            "tarih": 0, "baslangic_saat": 15.0, "bitis_saat": 16.0,
            "possible_power_mwh": 44.0, "kgup_mwh": 41.0,
            "yat_talimati_mwh": 9.0, "enerji_ticaret_curtailment_mwh": None,
            "yal_talimati_mwh": None, "osos_uretim_mwh": 31.0,
            "talimat_suresi_saat": 1.0, "saatlik_kayip_mwh": 4.0,
            "yat_kgup_orani": "Talimat: 9.0 MW", "uyari": "ikinci kayit",
            "talimat_turu": "YAT TALİMATI", "kaynak": "excel",
        },
    ])


def test_update_curtailment_entry_tmp(monkeypatch, tmp_path):
    """Satır güncelleme: şema, web_form_edit damgası, 23:00-00:00 -> 24.0, satır sayısı sabit."""
    import pandas as pd
    import services.curtailment_service as cs

    p = tmp_path / "curtailment_intervals.parquet"
    _seed_df().to_parquet(p, index=False)
    monkeypatch.setattr(cs, "get_parquet_path", lambda: str(p))

    ok, msg = cs.update_curtailment_entry(
        index=0,
        santral_adi="Saros",
        start_dt=datetime.datetime(2026, 3, 20, 23, 0),
        end_dt=datetime.datetime(2026, 3, 21, 0, 0),
        talimat_turu="Enerji Ticaret Curtailment",
        kayip_mwh=7.5,
        kgup_mwh=42.0,
        talimat_mwh=20.0,
        possible_power_mwh=46.0,
        osos_uretim_mwh=32.0,
        aciklama="duzeltildi",
        duzenleyen_kullanici="Test Editor",
    )
    assert ok, f"Güncelleme başarısız: {msg}"

    df = cs.load_curtailment_dataframe()
    assert len(df) == 2, "Satır sayısı değişmemeli"
    row = df[df["uyari"] == "duzeltildi"]
    assert len(row) == 1
    row = row.iloc[0]
    assert row["talimat_turu"] == "Enerji Ticaret Curtailment"
    assert float(row["saatlik_kayip_mwh"]) == 7.5
    assert float(row["bitis_saat"]) == 24.0
    assert str(row["kaynak"]).startswith("web_form_edit")
    assert str(row["kaynak"]) == "web_form_edit (Test Editor)"

    # Geçersiz indeks reddedilir
    ok_bad, _ = cs.update_curtailment_entry(
        99, "Saros", datetime.datetime(2026, 3, 20, 10, 0),
        datetime.datetime(2026, 3, 20, 11, 0), "YAT TALİMATI",
    )
    assert not ok_bad
    ok_neg, _ = cs.update_curtailment_entry(
        -1, "Saros", datetime.datetime(2026, 3, 20, 10, 0),
        datetime.datetime(2026, 3, 20, 11, 0), "YAT TALİMATI",
    )
    assert not ok_neg

    # 60 dk üstü reddedilir
    ok_long, _ = cs.update_curtailment_entry(
        0, "Saros", datetime.datetime(2026, 3, 20, 10, 0),
        datetime.datetime(2026, 3, 20, 11, 30), "YAT TALİMATI",
    )
    assert not ok_long
    assert len(cs.load_curtailment_dataframe()) == 2


def test_excel_bagi_kaldirildi_kaynak_sozlesmesi():
    """Excel bağı tamamen kalktı: views/services/loaders/scripts altında
    Excel dosya adı, dönüştürücü ve yenileme fonksiyonuna referans yok."""
    from pathlib import Path
    kok = Path(__file__).resolve().parent.parent
    assert not (kok / "scripts" / "build_yat_parquet.py").exists()
    yasak = ["Talimat Kaynaklı Üretim Kayıpları", "build_yat_parquet", "excel_parquet_uret", "_excel_parquet_yenile"]
    ihlal = []
    for alt in ("views", "services", "loaders", "scripts"):
        for p in sorted((kok / alt).rglob("*.py")):
            try:
                src = p.read_text(encoding="utf-8")
            except Exception:
                continue
            for y in yasak:
                if y in src:
                    ihlal.append(f"{p.relative_to(kok)}: {y}")
    assert not ihlal, "Excel bağı kalıntısı: " + "; ".join(ihlal)


def test_load_curtailment_intervals_parquet_yokken_excel_okumaz(monkeypatch, tmp_path):
    """Parquet yoksa Excel'e düşmeden temiz [] döner (tek kaynak parquet)."""
    import pandas as pd
    import config.data_paths as dp
    from loaders import metadata_loader as ml

    # Eşleşen sayfalı sahte Excel: eski yedek kod olsaydı aralık üretirdi.
    xls = tmp_path / "talimat.xlsx"
    with pd.ExcelWriter(xls, engine="openpyxl") as w:
        pd.DataFrame({
            "Tarih": ["2026-03-20"],
            "Başlangıç Saati": ["14:00:00"],
            "Bitiş Saati": ["15:00:00"],
        }).to_excel(w, index=False, sheet_name="Saros")

    def _sahte_oku(ad):
        if ad == "curtailment_intervals.parquet":
            return tmp_path / "yok.parquet"
        return tmp_path / "talimat.xlsx"

    monkeypatch.setattr(dp, "oku_ortak", _sahte_oku)
    assert ml.load_curtailment_intervals("Saros") == []



def _kapi_tohum_df():
    return pd.DataFrame([
        {
            "sheet_name": "Saros",
            "start_dt": pd.Timestamp("2026-11-28 10:00:00"),
            "end_dt": pd.Timestamp("2026-11-28 11:00:00"),
            "talimat_turu": "YAT TALİMATI",
            "talimat_suresi_saat": 1.0,
            "possible_power_mwh": 100.0,
            "kgup_mwh": 100.0,
            "yat_talimati_mwh": 60.0,
            "osos_uretim_mwh": 40.0,
            "saatlik_kayip_mwh": 5.0,
            "yat_kgup_orani": "Talimat: 60.0 MW",
            "uyari": "tohum-1",
            "kaynak": "web_form (Test)",
        },
        {
            "sheet_name": "Saros",
            "start_dt": pd.Timestamp("2026-11-28 14:00:00"),
            "end_dt": pd.Timestamp("2026-11-28 15:00:00"),
            "talimat_turu": "YAT TALİMATI",
            "talimat_suresi_saat": 1.0,
            "possible_power_mwh": 100.0,
            "kgup_mwh": 100.0,
            "yat_talimati_mwh": 60.0,
            "osos_uretim_mwh": 40.0,
            "saatlik_kayip_mwh": 6.0,
            "yat_kgup_orani": "Talimat: 60.0 MW",
            "uyari": "tohum-2",
            "kaynak": "web_form (Test)",
        },
    ])


def _kapi_giris(monkeypatch, tmp_path):
    import services.curtailment_service as cs
    p = tmp_path / "kapi.parquet"
    _kapi_tohum_df().to_parquet(p, index=False)
    monkeypatch.setattr(cs, "get_parquet_path", lambda: str(p))
    return cs


def test_kapi_cakisma_reddeder(monkeypatch, tmp_path):
    """Aynı santral + çakışan aralık -> add reddeder."""
    import datetime
    cs = _kapi_giris(monkeypatch, tmp_path)
    ok, msg = cs.add_curtailment_entry(
        santral_adi="Saros",
        start_dt=datetime.datetime(2026, 11, 28, 10, 30),
        end_dt=datetime.datetime(2026, 11, 28, 11, 30),
        talimat_turu="YAT TALİMATI", kayip_mwh=5.0,
    )
    assert not ok
    assert "çakışan" in msg


def test_kapi_bitisik_aralik_kabul(monkeypatch, tmp_path):
    """Bitişik aralıklar (10:00-11:00 ve 11:00-12:00) çakışma sayılmaz."""
    import datetime
    cs = _kapi_giris(monkeypatch, tmp_path)
    ok, msg = cs.add_curtailment_entry(
        santral_adi="Saros",
        start_dt=datetime.datetime(2026, 11, 28, 11, 0),
        end_dt=datetime.datetime(2026, 11, 28, 12, 0),
        talimat_turu="YAT TALİMATI", kayip_mwh=5.0,
    )
    assert ok, msg


def test_kapi_guncelleme_kendi_satiriyla_cakismaz_baskasini_reddeder(monkeypatch, tmp_path):
    """update: kendi dilimi serbest, başkasının dilimine taşma yasak."""
    import datetime
    cs = _kapi_giris(monkeypatch, tmp_path)
    ok, msg = cs.update_curtailment_entry(
        0, "Saros", datetime.datetime(2026, 11, 28, 10, 0),
        datetime.datetime(2026, 11, 28, 11, 0), "YAT TALİMATI", kayip_mwh=5.0,
    )
    assert ok, msg
    ok2, msg2 = cs.update_curtailment_entry(
        0, "Saros", datetime.datetime(2026, 11, 28, 14, 30),
        datetime.datetime(2026, 11, 28, 15, 30), "YAT TALİMATI", kayip_mwh=5.0,
    )
    assert not ok2
    assert "çakışan" in msg2


def test_kapi_kurulu_guc_asimi_reddeder(monkeypatch, tmp_path):
    """Fuat 33,9 MW'ta 761 MWh kayıp yazılamaz."""
    import datetime
    cs = _kapi_giris(monkeypatch, tmp_path)
    ok, msg = cs.add_curtailment_entry(
        santral_adi="Fuat",
        start_dt=datetime.datetime(2026, 5, 16, 10, 0),
        end_dt=datetime.datetime(2026, 5, 16, 11, 0),
        talimat_turu="YAT TALİMATI", kayip_mwh=761.0, osos_uretim_mwh=30.0,
    )
    assert not ok
    assert "kurulu g" in msg


def test_kapi_osos_kayip_toplam_asimi_reddeder(monkeypatch, tmp_path):
    """Bandırma 91,05 MW'ta OSOS 73,2 + kayıp 78,7 = 151,9 > 104,7 reddedilir."""
    import datetime
    cs = _kapi_giris(monkeypatch, tmp_path)
    ok, msg = cs.add_curtailment_entry(
        santral_adi="Bandırma",
        start_dt=datetime.datetime(2026, 11, 28, 10, 0),
        end_dt=datetime.datetime(2026, 11, 28, 11, 0),
        talimat_turu="YAT TALİMATI", kayip_mwh=78.7, osos_uretim_mwh=73.2,
        possible_power_mwh=100.0,
    )
    assert not ok
    assert "sınırını aş" in msg


def test_kapi_possible_osos_uyarir_engellemez_ve_audit_yakalar(monkeypatch, tmp_path):
    """possible (0,86) < osos (12,83): uyarı verir ama eklemeye engel olmaz;
    audit hem çakışmayı hem tutarsızlığı yakalar."""
    import datetime
    cs = _kapi_giris(monkeypatch, tmp_path)
    errs, warns = cs.validate_curtailment_entry(
        _kapi_tohum_df(), "Fuat",
        datetime.datetime(2026, 11, 28, 10, 0), datetime.datetime(2026, 11, 28, 11, 0),
        kayip_mwh=2.0, possible_power_mwh=0.86, osos_uretim_mwh=12.83,
    )
    assert errs == []
    assert any("Possible Power" in w for w in warns)

    df = pd.DataFrame([
        {"sheet_name": "Saros", "start_dt": pd.Timestamp("2026-11-28 10:00:00"),
         "end_dt": pd.Timestamp("2026-11-28 11:00:00"), "talimat_turu": "YAT TALİMATI",
         "talimat_suresi_saat": 1.0, "possible_power_mwh": 100.0, "kgup_mwh": 100.0,
         "osos_uretim_mwh": 40.0, "saatlik_kayip_mwh": 5.0},
        {"sheet_name": "Saros", "start_dt": pd.Timestamp("2026-11-28 10:30:00"),
         "end_dt": pd.Timestamp("2026-11-28 11:30:00"), "talimat_turu": "YAT TALİMATI",
         "talimat_suresi_saat": 1.0, "possible_power_mwh": 100.0, "kgup_mwh": 100.0,
         "osos_uretim_mwh": 40.0, "saatlik_kayip_mwh": 6.0},
        {"sheet_name": "Fuat", "start_dt": pd.Timestamp("2026-11-28 12:00:00"),
         "end_dt": pd.Timestamp("2026-11-28 13:00:00"), "talimat_turu": "YAT TALİMATI",
         "talimat_suresi_saat": 1.0, "possible_power_mwh": 0.86, "kgup_mwh": 10.0,
         "osos_uretim_mwh": 12.83, "saatlik_kayip_mwh": 2.0},
    ])
    rep = cs.audit_curtailment_dataframe(df)
    assert set(rep["issue_type"]) >= {"zaman_cakismasi", "possible_osos_tutarsizligi"}

from services.curtailment_service import _norm_sheet_key


def test_norm_buyuk_i_eslesmesi():
    assert _norm_sheet_key("İSTANBUL") == _norm_sheet_key("istanbul")
    assert _norm_sheet_key("KIYIKÖY") == _norm_sheet_key("Kıyıköy")
    assert _norm_sheet_key("IĞDIR") == _norm_sheet_key("iğdir")


def _satir(sheet, basla, bit, poss, osos, kayip=0.0, tur="YAT TALİMATI"):
    return {
        "sheet_name": sheet,
        "start_dt": pd.Timestamp(basla),
        "end_dt": pd.Timestamp(bit),
        "talimat_turu": tur,
        "talimat_suresi_saat": 1.0,
        "possible_power_mwh": poss,
        "kgup_mwh": 20.0,
        "osos_uretim_mwh": osos,
        "saatlik_kayip_mwh": kayip,
    }


def test_audit_gurultu_uretmeyen_normal_fark():
    """poss=18.0, osos=18.5, kayip=0 -> %2.7 fark normaldir, bayrak yok."""
    df = pd.DataFrame([_satir("Koru", "2026-05-01 10:00:00", "2026-05-01 11:00:00", 18.0, 18.5, 0.0)])
    out = audit_curtailment_dataframe(df)
    assert out.empty


def test_audit_kwh_hatasini_yakalar():
    """poss=0.86, osos=12.83, kayip=0 -> kW/MWh olcek hatasi yakalanir."""
    df = pd.DataFrame([_satir("Fuat", "2026-05-16 10:00:00", "2026-05-16 11:00:00", 0.86, 12.83, 0.0)])
    out = audit_curtailment_dataframe(df)
    assert not out.empty
    assert "possible_osos_tutarsizligi" in set(out["issue_type"])


def test_talimat_listesi_tarih_filtreli_ust_kopyasiz():
    """Kaynak sözleşmesi: üst hızlı kopya butonu yok, santral-bazlı tarih filtresi var."""
    import os as _os
    _p = _os.path.join(_os.path.dirname(__file__), "..", "views_isletme", "7_Talimat_Girisleri.py")
    src = open(_p, encoding="utf-8").read()
    assert "btn_quick_clone_top" not in src
    assert "table_filt_tarih_" in src


def test_locked_loss_engine_dual_output_hh59_ska_and_mandatory_note(monkeypatch, tmp_path):
    """Kilitli kayıp motoru: HH:00->HH:59=1 sa, SKA limitleri, Limit Aşımı+Fiili Kayıp, Sözlü YTM zorunlu not."""
    import services.curtailment_service as cs

    # 1) HH:00 -> HH:59 uyarısız 1.00 saat sayılmalı
    assert cs.normalize_curtailment_duration_hours(
        datetime.datetime(2026, 11, 23, 13, 0),
        datetime.datetime(2026, 11, 23, 13, 59),
    ) == 1.0
    assert abs(cs.normalize_curtailment_duration_hours(
        datetime.datetime(2026, 11, 23, 13, 0),
        datetime.datetime(2026, 11, 23, 13, 30),
    ) - 0.5) < 1e-6

    # 2) SKA varsayılanları (Lisans - AK)
    assert cs.get_default_ska_limit_mw("Saros") == 138.0
    assert cs.get_default_ska_limit_mw("Pelit") == 74.3
    assert cs.get_default_ska_limit_mw("Harmanlık") == 50.0
    assert cs.get_default_ska_limit_mw("Koru") == 50.0

    # 3) Çift çıktı + Limit Aşımı uyarısı (Hedef=80, Possible=100, OSOS=90 -> Talimat=20, Fiili=10, Limit Aşıldı=+10)
    det = cs.calculate_curtailment_loss_detailed(
        talimat_turu="YAT TALİMATI",
        possible_mwh=100.0,
        kgup_mwh=100.0,
        talimat_mw=20.0,
        osos_mwh=90.0,
        sure_saat=1.0,
    )
    assert det["hedef_mw"] == 80.0
    assert det["talimat_kayip_mwh"] == 20.0
    assert det["fiili_kayip_mwh"] == 10.0
    assert det["limit_asildi"] is True
    assert det["limit_asim_mwh"] == 10.0

    # 4) Hibrit Saros SKA: RES=120 + GES=68 = 188 > 138 -> 50 MWh SKA kaybı
    det_ska = cs.calculate_curtailment_loss_detailed(
        talimat_turu="Sistem Kullanım Anlaşması (SKA) Kısıntısı",
        possible_mwh=120.0,
        kgup_mwh=0.0,
        talimat_mw=138.0,
        osos_mwh=138.0,
        sure_saat=1.0,
        ges_possible_mw=68.0,
    )
    assert det_ska["talimat_kayip_mwh"] == 50.0
    assert det_ska["limit_asildi"] is False

    # 5) Bölge YTM Sözlü Talimat: açıklama boşsa reddedilmeli; dolu + enforce_formula_lock=True ile elle kayıp ezilememeli
    p = tmp_path / "curt_lock.parquet"
    pd.DataFrame(columns=["sheet_name", "start_dt", "end_dt"]).to_parquet(p, index=False)
    monkeypatch.setattr(cs, "get_parquet_path", lambda: str(p))

    ok_empty, _ = cs.add_curtailment_entry(
        santral_adi="Saros",
        start_dt=datetime.datetime(2026, 11, 25, 13, 0),
        end_dt=datetime.datetime(2026, 11, 25, 13, 59),
        talimat_turu="Bölge YTM Sözlü Talimat",
        kayip_mwh=99.0,
        talimat_mwh=80.0,
        possible_power_mwh=100.0,
        osos_uretim_mwh=80.0,
        aciklama="",
        enforce_formula_lock=True,
    )
    assert not ok_empty

    ok_lock, _ = cs.add_curtailment_entry(
        santral_adi="Saros",
        start_dt=datetime.datetime(2026, 11, 25, 13, 0),
        end_dt=datetime.datetime(2026, 11, 25, 13, 59),
        talimat_turu="Bölge YTM Sözlü Talimat",
        kayip_mwh=99.0,  # kilit ezmeli -> 100 - 80 = 20.0 MWh (1.00 saat!)
        talimat_mwh=80.0,
        possible_power_mwh=100.0,
        osos_uretim_mwh=80.0,
        aciklama="Trakya YTM 12:55 telefon",
        enforce_formula_lock=True,
    )
    assert ok_lock
    df_saved = cs.load_curtailment_dataframe()
    assert float(df_saved.loc[0, "talimat_suresi_saat"]) == 1.0
    assert float(df_saved.loc[0, "saatlik_kayip_mwh"]) == 20.0
    assert float(df_saved.loc[0, "fiili_kayip_mwh"]) == 20.0


def test_recalculate_curtailment_history_transform_rules():
    """Dry-run geçmiş veri dönüşümü: Talimat Yok (Limit/KGÜP/OSOS), KGÜP'e Uy ve Saros 138 SKA doğru sınıflanmalı."""
    from scripts.recalculate_curtailment_history import transform_curtailment_history

    df_in = pd.DataFrame(
        [
            # 1) Saros 138 MW -> SKA Kısıntısı + HH:00-HH:59 -> 1.00 saat
            {
                "sheet_name": "Saros",
                "start_dt": pd.Timestamp("2026-11-23 16:00:00"),
                "end_dt": pd.Timestamp("2026-11-23 16:59:00"),
                "talimat_turu": "Enerji Ticaret Curtailment",
                "possible_power_mwh": 143.5,
                "kgup_mwh": 141.5,
                "yat_talimati_mwh": None,
                "enerji_ticaret_curtailment_mwh": 138.0,
                "osos_uretim_mwh": 138.0,
                "talimat_suresi_saat": 0.9833,
                "saatlik_kayip_mwh": 5.41,
                "uyari": None,
            },
            # 2) Talimat Yok + KGÜP dolu -> Enerji Ticaret Curtailment (Set=KGÜP)
            {
                "sheet_name": "Bandırma",
                "start_dt": pd.Timestamp("2026-02-15 00:00:00"),
                "end_dt": pd.Timestamp("2026-02-15 01:00:00"),
                "talimat_turu": "Talimat Yok",
                "possible_power_mwh": 89.7,
                "kgup_mwh": 84.1,
                "yat_talimati_mwh": None,
                "enerji_ticaret_curtailment_mwh": None,
                "osos_uretim_mwh": 83.53,
                "talimat_suresi_saat": 1.0,
                "saatlik_kayip_mwh": 6.17,
                "uyari": None,
            },
            # 3) Talimat Yok + KGÜP boş + Limit boş (Alt Grup 3B) -> Set=OSOS vekil + şeffaf not
            {
                "sheet_name": "Balabanlı",
                "start_dt": pd.Timestamp("2026-06-19 11:00:00"),
                "end_dt": pd.Timestamp("2026-06-19 12:00:00"),
                "talimat_turu": "Talimat Yok",
                "possible_power_mwh": 86.55,
                "kgup_mwh": None,
                "yat_talimati_mwh": None,
                "enerji_ticaret_curtailment_mwh": None,
                "osos_uretim_mwh": 80.36,
                "talimat_suresi_saat": 1.0,
                "saatlik_kayip_mwh": 6.19,
                "uyari": None,
            },
        ]
    )
    df_out, st_map = transform_curtailment_history(df_in)
    assert df_out.loc[0, "talimat_turu"] == "Sistem Kullanım Anlaşması (SKA) Kısıntısı"
    assert float(df_out.loc[0, "talimat_suresi_saat"]) == 1.0
    assert float(df_out.loc[0, "saatlik_kayip_mwh"]) == 5.5
    assert df_out.loc[1, "talimat_turu"] == "Enerji Ticaret Curtailment"
    assert float(df_out.loc[1, "enerji_ticaret_curtailment_mwh"]) == 84.1
    assert float(df_out.loc[1, "saatlik_kayip_mwh"]) == 5.6
    assert df_out.loc[2, "talimat_turu"] == "Enerji Ticaret Curtailment"
    assert float(df_out.loc[2, "enerji_ticaret_curtailment_mwh"]) == 80.36
    assert float(df_out.loc[2, "saatlik_kayip_mwh"]) == 6.19
    assert "Set=OSOS" in str(df_out.loc[2, "uyari"])
    assert st_map["reclassified_ska"] == 1
    assert st_map["hh59_normalized_to_1h"] == 1


def test_recalculate_curtailment_history_nan_inputs_stay_finite():
    """NaN/Inf possible, OSOS ve eski kayıp değerleri kilitli motora NaN olarak girmemeli."""
    import numpy as np
    from scripts.recalculate_curtailment_history import transform_curtailment_history, _safe_float

    for bad in (float("nan"), float("inf"), float("-inf"), None, "gecersiz"):
        assert _safe_float(bad) == 0.0, f"_safe_float({bad!r}) 0.0 dönmeli"
    assert _safe_float("12.5") == 12.5
    assert _safe_float(3.5) == 3.5

    df_in = pd.DataFrame([
        {
            "sheet_name": "Bandırma",
            "start_dt": pd.NaT,
            "end_dt": pd.NaT,
            "talimat_turu": "Talimat Yok",
            "possible_power_mwh": float("nan"),
            "kgup_mwh": float("nan"),
            "yat_talimati_mwh": None,
            "enerji_ticaret_curtailment_mwh": float("nan"),
            "osos_uretim_mwh": float("nan"),
            "talimat_suresi_saat": 1.0,
            "saatlik_kayip_mwh": 5.0,
            "uyari": None,
        }
    ])
    df_out, st_map = transform_curtailment_history(df_in)
    for col in ("enerji_ticaret_curtailment_mwh", "saatlik_kayip_mwh", "fiili_kayip_mwh"):
        val = float(df_out.loc[0, col])
        assert np.isfinite(val), f"{col} NaN/sonsuz olmamalı: {val}"
    # OSOS vekili NaN yerine güvenli 0.0 olmalı
    assert float(df_out.loc[0, "enerji_ticaret_curtailment_mwh"]) == 0.0
    assert np.isfinite(float(st_map["new_total_mwh"]))
    assert np.isfinite(float(st_map["new_fiili_mwh"]))


def test_empty_form_does_not_trigger_limit_asildi_warning():
    """Form henüz boşken (Possible=0 veya YAT'ta KGÜP=0) OSOS dolu diye sahte limit aşımı uyarısı üretilmemeli."""
    import services.curtailment_service as cs

    det_empty_yat = cs.calculate_curtailment_loss_detailed(
        talimat_turu="YAT TALİMATI",
        possible_mwh=0.0,
        kgup_mwh=0.0,
        talimat_mw=0.0,
        osos_mwh=88.76,
        sure_saat=1.0,
    )
    assert det_empty_yat["limit_asildi"] is False
    assert det_empty_yat["limit_asim_mwh"] == 0.0

    det_no_kgup_yat = cs.calculate_curtailment_loss_detailed(
        talimat_turu="YAT TALİMATI",
        possible_mwh=120.0,
        kgup_mwh=0.0,
        talimat_mw=20.0,
        osos_mwh=88.76,
        sure_saat=1.0,
    )
    assert det_no_kgup_yat["limit_asildi"] is False


def test_epias_generation_window_half_open_single_hour(monkeypatch, tmp_path):
    """15:00–16:00 penceresi yalnızca 15:00 saatini toplamalı (16:00 çift sayılmamalı); 15:15–15:45 de 15:00'i yakalamalı."""
    import datetime
    import services.curtailment_service as cs

    pq = tmp_path / "epias_realtime_generation.parquet"
    pd.DataFrame(
        [
            {"Timestamp": pd.Timestamp("2026-12-12 15:00:00"), "Plant_Key": "Saros", "EPIAS_Plant_Name": "SAROS RES", "Generation_MWh": 88.76},
            {"Timestamp": pd.Timestamp("2026-12-12 16:00:00"), "Plant_Key": "Saros", "EPIAS_Plant_Name": "SAROS RES", "Generation_MWh": 48.21},
        ]
    ).to_parquet(pq, index=False)

    monkeypatch.setattr(cs, "oku_ortak", lambda name: pq if name == "epias_realtime_generation.parquet" else tmp_path / name)
    if hasattr(cs.fetch_epias_generation_for_window, "clear"):
        cs.fetch_epias_generation_for_window.clear()

    r_full = cs.fetch_epias_generation_for_window("Saros", datetime.datetime(2026, 12, 12, 15, 0), datetime.datetime(2026, 12, 12, 16, 0))
    assert r_full["found"] is True
    assert r_full["total_mwh"] == 88.76
    assert len(r_full["hourly"]) == 1

    r_sub = cs.fetch_epias_generation_for_window("Saros", datetime.datetime(2026, 12, 12, 15, 15), datetime.datetime(2026, 12, 12, 15, 45))
    assert r_sub["found"] is True
    assert r_sub["total_mwh"] == 88.76
    assert len(r_sub["hourly"]) == 1

    r_59 = cs.fetch_epias_generation_for_window("Saros", datetime.datetime(2026, 12, 12, 15, 0), datetime.datetime(2026, 12, 12, 15, 59))
    assert r_59["found"] is True
    assert r_59["total_mwh"] == 88.76
    assert len(r_59["hourly"]) == 1

