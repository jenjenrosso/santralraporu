"""
Unit tests for Curtailment & Derate Service
"""
import datetime
from services.curtailment_service import (
    load_curtailment_dataframe,
    add_curtailment_entry,
    delete_curtailment_entry,
    VALID_TALIMAT_TURLERI
)

def test_curtailment_service_operations():
    # 1. Okuma
    df_init = load_curtailment_dataframe()
    init_len = len(df_init)
    assert init_len > 0, "Curtailment parquet boş olamaz"

    # 2. Ekleme (maks 1 saat kuralına uygun)
    start = datetime.datetime(2026, 10, 21, 14, 0)
    end = datetime.datetime(2026, 10, 21, 15, 0)
    ok, msg = add_curtailment_entry(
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

    df_after_add = load_curtailment_dataframe()
    assert len(df_after_add) == init_len + 1, "Kayıt sayısı 1 artmalıydı"

    # Eklenen son kaydı bul
    last_idx = len(df_after_add) - 1
    # Dosya tarihe göre sıralandığı için eklenen kaydı filtre ile bul
    test_matches = df_after_add[df_after_add["uyari"] == "Otomasyon Test Talimatı"]
    assert len(test_matches) == 1, "Eklenen test kaydı bulunamadı"
    del_target_idx = test_matches.index[0]

    # 3. Silme
    ok_del, msg_del = delete_curtailment_entry(del_target_idx)
    assert ok_del, f"Silme başarısız: {msg_del}"

    df_after_del = load_curtailment_dataframe()
    assert len(df_after_del) == init_len, "Silme sonrası kayıt sayısı eski haline dönmeli"
    assert len(df_after_del[df_after_del["uyari"] == "Otomasyon Test Talimatı"]) == 0, "Test kaydı silinmemiş"

    print("ALL CURTAILMENT SERVICE TESTS PASSED!")


if __name__ == "__main__":
    test_curtailment_service_operations()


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


def test_excel_parquet_uret_web_form_korumasi(monkeypatch, tmp_path):
    """Excel yenilemesi web_form / web_form_edit satırlarını ezemez."""
    import pandas as pd
    import scripts.build_yat_parquet as byp

    xls = tmp_path / "talimat.xlsx"
    with pd.ExcelWriter(xls, engine="openpyxl") as w:
        pd.DataFrame({
            "Tarih": ["2026-03-20", "2026-03-20"],
            "Başlangıç Saati": ["14:00:00", "15:00:00"],
            "Bitiş Saati": ["15:00:00", "16:00:00"],
            "SAATLİK KAYIP": [10.0, 12.0],
            "KGÜP": [40.0, 42.0],
        }).to_excel(w, index=False, sheet_name="Saros")

    hedef = tmp_path / "curtailment_intervals.parquet"
    pd.DataFrame([
        {
            "sheet_name": "Saros",
            "start_dt": pd.Timestamp("2026-03-20 10:00:00"),
            "end_dt": pd.Timestamp("2026-03-20 11:00:00"),
            "kaynak": "web_form (Test)",
            "saatlik_kayip_mwh": 3.0, "talimat_turu": "YAT TALİMATI",
        },
        {
            "sheet_name": "Saros",
            "start_dt": pd.Timestamp("2026-03-20 14:00:00"),
            "end_dt": pd.Timestamp("2026-03-20 15:00:00"),
            "kaynak": "web_form_edit (Test)",
            "saatlik_kayip_mwh": 9.9, "talimat_turu": "YAT TALİMATI",
        },
    ]).to_parquet(hedef, index=False)

    monkeypatch.setattr(byp, "oku_ortak", lambda ad: hedef if ad == byp.PARQUET_AD else tmp_path / ad)
    tum, yol = byp.excel_parquet_uret(xls, dry_run=False, preserve_web_entries=True)

    assert str(yol) == str(hedef)
    out = pd.read_parquet(hedef)
    # İki web satırı da korunur
    assert len(out[out["kaynak"] == "web_form (Test)"]) == 1
    web_edit = out[out["kaynak"] == "web_form_edit (Test)"]
    assert len(web_edit) == 1
    assert float(web_edit.iloc[0]["saatlik_kayip_mwh"]) == 9.9
    # Çakışan eski Excel satırı (14:00) ezilmiş, çakışmayan (15:00) duruyor
    kalan_excel = out[out["kaynak"] == "excel"]
    assert set(pd.to_datetime(kalan_excel["start_dt"]).dt.strftime("%H:%M")) == {"15:00"}
    assert len(out) == 3


def test_yat_sayfasi_yenileme_butonu_web_form_korumali():
    """16_YAT_Talimat_Kayiplari._excel_parquet_yenile: bozuk mod.oku_ortak yok, cache temizlenir."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "views" / "16_YAT_Talimat_Kayiplari.py").read_text(encoding="utf-8")
    assert "mod.oku_ortak" not in src
    assert "oku_ortak(EXCEL_AD)" in src
    assert "clear_curtailment_caches" in src


def test_saat_parca_1900_kaymasi():
    """1900-kaymalı saatlerde parça korunur; yalnızca 00:00:00 bitiş 24:00 olur."""
    import pandas as pd
    import scripts.build_yat_parquet as byp

    tarih = pd.Series(["2026-05-16"])
    # '1900-01-03 13:00:00' bitiş olsa bile 13:00 kalır (ASLA 24:00 değil!)
    s1 = byp._saat_parca(pd.Series(["1900-01-03 13:00:00"]), tarih, is_end=True)
    assert s1.iloc[0] == pd.Timestamp("2026-05-16 13:00:00")
    # Başlangıç kolonu da aynı parçayı verir
    s1b = byp._saat_parca(pd.Series(["1900-01-03 13:00:00"]), tarih, is_end=False)
    assert s1b.iloc[0] == pd.Timestamp("2026-05-16 13:00:00")
    # Tam gece yarısı bitiş -> ertesi gün 00:00
    s2 = byp._saat_parca(pd.Series(["1900-01-01 00:00:00"]), tarih, is_end=True)
    assert s2.iloc[0] == pd.Timestamp("2026-05-17 00:00:00")
