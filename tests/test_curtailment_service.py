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
