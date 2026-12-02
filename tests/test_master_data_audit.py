"""master_data_audit: saf denetim mantigi testleri (dosya/ekran yok)."""
from services.master_data_audit import denetle, ozet


def _taban(**kw):
    v = {"registry": [], "plants": {}, "metadata": {},
         "curves": {}, "mapping": [], "dosya_durumu": {},
         "varsayilan_santral": ""}
    v.update(kw)
    return v


def test_tutarli_tabloda_bulgu_yok():
    v = _taban(
        registry=[{"id": "P", "display_name": "P", "turbine_count": 1, "capacity_mw": 3.0}],
        plants={"P": {"turbines": [{"name": "T1", "model": "M", "capacity_mw": 3.0, "pc_no": "PC1"}]}},
        metadata={"P": {"T1": {}}},
        curves={"PC1": [(3.0, 10.0), (4.0, 100.0)]},
        mapping=[("P", "T1", "PC1")],
        dosya_durumu={"P": {"scada": True, "event": True, "daily": True}},
        varsayilan_santral="P",
    )
    b = denetle(**v)
    assert b == [], b
    assert ozet(b) == {"hata": 0, "uyari": 0, "bilgi": 0, "toplam": 0}


def test_kume_farki_ve_varsayilan():
    b = denetle(**_taban(
        registry=[{"id": "A", "turbine_count": 0, "capacity_mw": 0}],
        plants={"B": {"turbines": []}},
        varsayilan_santral="YOK",
    ))
    alanlar = {(x["seviye"], x["alan"]) for x in b}
    assert ("Uyari", "Kayit Kumesi") in alanlar
    assert any(x["seviye"] == "Hata" and x["alan"] == "Varsayilan Santral" for x in b)


def test_egri_kodu_olmayan_turbin_hata():
    b = denetle(**_taban(
        plants={"P": {"turbines": [{"name": "T1", "model": "M", "capacity_mw": 3.0, "pc_no": "PCX"}]}},
        curves={"PC1": [(3.0, 10.0), (4.0, 100.0)]},
    ))
    assert any(x["seviye"] == "Hata" and "PCX" in x["mesaj"] for x in b)


def test_kapasite_sapmasi_uyari():
    b = denetle(**_taban(
        registry=[{"id": "P", "turbine_count": 1, "capacity_mw": 99.0}],
        plants={"P": {"turbines": [{"name": "T1", "model": "M", "capacity_mw": 3.0, "pc_no": ""}]}},
    ))
    assert any(x["alan"] == "Sayi/Kapasite" and "99" in x["mesaj"] for x in b)


def test_yetim_klasor_ama_tumu_degil():
    b = denetle(**_taban(dosya_durumu={"Hayalet": {"scada": True}, "Tümü": {"scada": True}}))
    mesajlar = [x["mesaj"] for x in b]
    assert any("Hayalet" in m for m in mesajlar)
    assert not any("Tümü" in m for m in mesajlar)


def test_mapping_satiri_eksik():
    b = denetle(**_taban(
        plants={"P": {"turbines": [{"name": "T1", "model": "M", "capacity_mw": 3.0, "pc_no": "PC1"}]}},
        curves={"PC1": [(3.0, 10.0), (4.0, 100.0)]},
        mapping=[],
    ))
    assert any(x["alan"] == "Eslesme Tablosu" for x in b)


def test_canli_veride_hata_yok_kritik_esikler():
    # Canli tabanda Hata duzeyinde bulgu olmamali (sistem calisiyor).
    from services.master_data_audit import run_master_data_audit
    s = run_master_data_audit()
    assert s["ozet"]["hata"] == 0, [b for b in s["bulgular"] if b["seviye"] == "Hata"]
    assert s["ozet"]["toplam"] > 0  # denetim gercekten calisiyor


def test_canli_ad_standardi_kilitli():
    """Ad standardi kilidi: envanter adlari SCADA-dili olmali.
    T01-tarzi designation ve '.0' artigi yasaktir; metadata ile birebir eslesir."""
    import json
    from config.data_paths import oku_ortak as _oo
    plants = json.loads(_oo("plants.json").read_text(encoding="utf-8"))
    metadata = json.loads(_oo("turbine_metadata.json").read_text(encoding="utf-8"))
    for pid, govde in plants.items():
        for t in govde.get("turbines", []):
            ad = str(t.get("name", ""))
            assert not ad.startswith("T0"), f"{pid}/{ad}: designation kullanimi yasak"
            assert not ad.endswith(".0"), f"{pid}/{ad}: float artigi yasak"
        env = sorted(str(t.get("name", "")) for t in govde.get("turbines", []))
        met = sorted(str(k) for k in (metadata.get(pid, {}) or {}).keys())
        assert env == met, f"{pid}: envanter-metadata ad farki: {sorted(set(env) ^ set(met))[:5]}"
