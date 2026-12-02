"""Belge denetim cikarma kurallari: isim/TC regresyon testleri (OCR'siz, hizli).

Kapsanan gercek vaka: ISG dosyasinda mufredat satiri ('Calisanlarin yasal
hak ve sorumluluklari') isim sanilmis, vergi dairesi numarasi TC sanilmisti.
"""
from services.doc_audit_service import (
    extract_person_name as ad,
    extract_tc_or_winda_id as tc,
    _tc_gecerli_mi as gecerli,
    _ad_uzlastir as uzlastir,
    kisi_dosya_uyarisi as uyari,
    batch_tc_tamamla as tamamla,
)


def test_mufredat_satiri_isim_degildir():
    metin = ("Calisanlarin yasal hak ve sorumluluklari\n"
             "Biyolojik ve psikososyal risk etmenleri")
    assert ad(metin, "x.pdf") is None


def test_tc_checksum_vergi_ayrimi():
    assert gecerli("10039645110") is True
    assert gecerli("32923055859") is False
    assert gecerli("10039645111") is False  # son hane bozuk
    assert gecerli("01234567890") is False  # sifirla baslayamaz
    assert tc("Meram V.D. 3292305586") is None
    assert tc("T.C. Kimlik No 10039645110") == "10039645110"
    assert tc("WINDA ID MK974479TR") == "WINDA: MK974479TR"


def test_ocr_bozuklugu_dosya_adiyla_duzelir():
    assert ad("ADI SOYADI:\nAhmet Aeslaa", "AHMET ARSLAN-ISG EVRAKLARI.pdf") == "Ahmet Arslan"


def test_dosya_adi_fallback():
    assert ad("rastgele icerik", "AHMET ARSLAN-ISG EVRAKLARI.pdf") == "Ahmet Arslan"


def test_uzlastir_guvenli_sinir():
    # Tum jetonlar farkliysa metin korunur (dosya adi dayatilmaz)
    assert uzlastir("Larin Yasal", "Ahmet Arslan") == "Larin Yasal"
    assert uzlastir("Ahmet Arslan", "Ahmet Arslan") == "Ahmet Arslan"


def test_etiketli_isim_hala_calisir():
    assert ad("Personel Adı Soyadı: Mehmet Kara", "x.pdf") == "Mehmet Kara"


def test_kurum_kelime_sinirli():
    from services.doc_audit_service import detect_document_type_and_issuer as kur
    # "taahhutname" icindeki "tuv" parcasi kurumu TUV sanmamali
    assert kur("is guvenligi talimatnamesi ve taahhutname hazirlandi", "x.pdf")[1] == "-"
    assert kur("TUV Rheinland denetim raporu", "y.pdf")[1] == "TÜV"
    assert kur("sosyal guvenlik kurumu ise giris", "z.pdf")[1] == "SGK"


def test_dosya_kisi_uyumsuzlugu_uyarir():
    u = uyari("AHMET ARSLAN-ISG EVRAKLARI.pdf", "Ali Cali")
    assert "AHMET ARSLAN" in u.upper() and "Ali Cali" in u
    assert uyari("AHMET ARSLAN-SGK.pdf", "Ahmet Arslan") == ""
    assert uyari("belge.pdf", "Ahmet Arslan") == ""


def test_batch_tc_tamamlar():
    satirlar = [
        {"personel_adi": "Ahmet Arslan", "tc_kimlik": "10039645110"},
        {"personel_adi": "Ahmet Arslan", "tc_kimlik": "-"},
        {"personel_adi": "Ali Cali", "tc_kimlik": "-"},
    ]
    assert tamamla(satirlar) == 1
    assert satirlar[1]["tc_kimlik"] == "10039645110"
    assert satirlar[2]["tc_kimlik"] == "-"  # farkli kisi, dokunulmaz


def test_batch_tc_gecersiz_kaynaktan_bulasmaz():
    satirlar = [
        {"personel_adi": "X", "tc_kimlik": "32923055859"},
        {"personel_adi": "X", "tc_kimlik": "-"},
    ]
    assert tamamla(satirlar) == 0
    assert satirlar[1]["tc_kimlik"] == "-"
