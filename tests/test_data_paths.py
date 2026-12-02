"""data_paths: yeni duzen uretimi + eski-duzen geriye uyumlulugu."""
from config import data_paths as DP


def test_yeni_yollar_uretilir():
    assert "santraller" in str(DP.scada_path("2 - Bandirma WPP"))
    assert str(DP.event_path("A")).endswith("event.parquet")
    assert str(DP.daily_path("A", "_curtailed")).endswith("daily_summary_curtailed.parquet")
    assert str(DP.provenance_path("A")).endswith("daily_summary_provenance.json")
    assert str(DP.imputed_path("A", "with_density")).endswith("imputed_with_density.parquet")
    assert "ortak" in str(DP.ortak("plants.json"))
    assert "giden" in str(DP.GIDEN_DIR)
    assert "gelen_belgeler" in str(DP.gelen_belge("rejected"))


def test_slug_guvenli():
    assert DP.slug("A/B:C WPP") == "A_B_C WPP"
    assert DP.slug("") == ""


def test_ilk_varolan_sirasi(tmp_path):
    eski = tmp_path / "eski.parquet"
    eski.write_text("x", encoding="utf-8")
    yeni = tmp_path / "yeni.parquet"
    assert DP.ilk_varolan(yeni, eski) == eski  # eski varsa o doner
    assert DP.ilk_varolan(yeni, tmp_path / "yok.parquet") == yeni  # hicbiri yoksa yazim yolu


def test_yazima_hazirla_klasor_acar(tmp_path):
    p = DP.yazima_hazirla(tmp_path / "alt" / "x.parquet")
    assert (tmp_path / "alt").is_dir()
    assert str(p).endswith("x.parquet")


def test_canli_cozumleyici_gercek_dosyayi_bulur():
    import os
    p = DP.oku_scada("2 - Bandirma WPP")
    assert os.path.exists(str(p)), "Bandirma scada bulunamali"
    assert "santraller" in str(p)
    assert os.path.exists(str(DP.oku_ortak("plants.json")))
    assert os.path.exists(str(DP.oku_event("Tümü")))
