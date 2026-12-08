# -*- coding: utf-8 -*-
"""daily_summary provenance (bayatlık) doğrulama testleri.

Kök neden: get_or_load_daily_summary geçerliliği yalnızca dosya mtime'ına
bakıyordu; hesaplama kodu veya SCADA şeması değişince bozuk özet ekranda
kalıyordu. Artık code_hash + deps_hash + schema_hash karşılaştırılıyor.
"""
import inspect

from loaders.daily_summary_builder import (
    PROVENANCE_COMPARE_KEYS,
    _source_fingerprint,
    provenance_mismatch,
    scada_schema_signature,
    daily_build_provenance,
)
from loaders.column_resolver import resolve_wind_speed_col


def _prov(code="a", deps="b", schema="c"):
    return {"code_hash": code, "deps_hash": deps, "schema_hash": schema}


def test_ayni_damga_gecerli():
    assert provenance_mismatch(_prov(), _prov()) == []


def test_kod_degisimi_yakalanir():
    assert "code_hash" in provenance_mismatch(_prov(), _prov(code="yeni"))


def test_yardimci_modul_degisimi_yakalanir():
    # Ana fonksiyon aynı kalsa bile bağımlı modül değişirse bayatlamalı.
    assert "deps_hash" in provenance_mismatch(_prov(), _prov(deps="yeni"))


def test_sema_degisimi_yakalanir():
    # wideclean ile kolon kaldırılması gibi.
    assert "schema_hash" in provenance_mismatch(_prov(), _prov(schema="yeni"))


def test_provenance_dosyasi_yoksa_yeniden_uret():
    assert provenance_mismatch(None, _prov()) == ["provenance_yok"]
    assert provenance_mismatch({}, _prov()) == ["provenance_yok"]


def test_eski_formattaki_damga_bir_kez_yenilenir():
    # deps/schema alanı olmayan eski provenance -> bayat sayılıp yeniden yazılır.
    eski = {"code_hash": "a", "pc_map_hash": "x", "curves_hash": "y"}
    nedenler = provenance_mismatch(eski, _prov())
    assert "deps_hash_eksik" in nedenler
    assert "schema_hash_eksik" in nedenler


def test_arguman_bagli_hashler_karsilastirilmaz():
    # pc_map/curves/meta çağrı argümanına bağlı; karşılaştırılırsa her çağrıda
    # gereksiz yeniden üretim olur. Kapsam dışı kalmalılar.
    assert "pc_map_hash" not in PROVENANCE_COMPARE_KEYS
    assert "curves_hash" not in PROVENANCE_COMPARE_KEYS
    assert "meta_hash" not in PROVENANCE_COMPARE_KEYS


def test_kaynak_parmak_izi_kod_degisimine_duyarli():
    a = _source_fingerprint([resolve_wind_speed_col])
    b = _source_fingerprint([provenance_mismatch])
    assert a != b
    assert len(a) == 12


def test_kaynak_parmak_izi_kaynak_kodu_kullanir():
    beklenen = inspect.getsource(resolve_wind_speed_col)
    assert beklenen  # fonksiyonun kaynağı okunabiliyor
    assert _source_fingerprint([resolve_wind_speed_col]) == _source_fingerprint([resolve_wind_speed_col])


def test_sema_imzasi_gercek_dosya_ve_kolon_farki(tmp_path):
    import pandas as pd

    p1 = tmp_path / "a.parquet"
    pd.DataFrame({"WindSpeed_ms": [1.0], "ActivePower_kW": [2.0]}).to_parquet(p1)
    p2 = tmp_path / "b.parquet"
    # wideclean benzeri: kanonik kolon kalmış, ham kolon gitmiş
    pd.DataFrame({"WindSpeed_ms": [1.0]}).to_parquet(p2)
    s1 = scada_schema_signature(str(p1))
    s2 = scada_schema_signature(str(p2))
    assert s1 != s2, "Kolon kaldırılması şema imzasını değiştirmeli"
    assert scada_schema_signature(str(tmp_path / "yok.parquet")) == "unknown"


def test_uretilen_damga_yeni_alanlari_icerir():
    prov = daily_build_provenance("2 - Bandirma WPP")
    for key in PROVENANCE_COMPARE_KEYS:
        assert key in prov, f"Damgada {key} eksik"
    # Aynı çağrı aynı damgayı üretmeli (deterministik, built_at hariç)
    prov2 = daily_build_provenance("2 - Bandirma WPP")
    assert provenance_mismatch(prov, prov2) == []


def test_fleet_readers_check_provenance_freshness():
    """Filo Özeti ve Portföy Performans servisi doğrudan parquet okumadan önce provenance tazeliğini kontrol etmeli."""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    filo_src = (root / "views" / "9_Filo_Ozeti.py").read_text(encoding="utf-8")
    port_src = (root / "services" / "portfolio_perf_service.py").read_text(encoding="utf-8")
    assert "is_daily_summary_cache_fresh" in filo_src
    assert "is_daily_summary_cache_fresh" in port_src


def test_is_daily_summary_cache_fresh_for_nonexistent_plant():
    from loaders.daily_summary_builder import is_daily_summary_cache_fresh
    assert is_daily_summary_cache_fresh("__nonexistent_test_plant__") is False
