# -*- coding: utf-8 -*-
"""Wide SCADA eritme ve türbin kapsamı regresyon testleri.

02.12.2026 Bandırma yüklemesi: `WindSpeed_ms` ve `AmbientTemp_C` kolonları
wide parser tarafından sahte `WindSpeed` ve `AmbientTemp` türbinlerine
parçalandı. Kapsam kontrolü ham wide dosyada `Turbine` olmadığı için geçti.
"""
import pandas as pd
import pytest

from loaders.event_processor import process_scada_data
from services.ingestion_service import (
    ingest_scada_dataframe,
    validate_scada_turbine_scope,
)


def test_wide_kanonik_kolonlar_sahte_turbin_uretmez():
    df = pd.DataFrame({
        "PCTimeStamp": ["2026-10-01 00:00", "2026-10-01 00:10"],
        "WTG01_ActivePower": [1000.0, 1100.0],
        "WTG02_ActivePower": [900.0, 950.0],
        "WindSpeed_ms": [7.0, 7.2],
        "AmbientTemp_C": [12.0, 12.1],
    })
    out = process_scada_data(df)
    assert set(out["Turbine"]) == {"WTG01", "WTG02"}
    assert "WindSpeed" not in set(out["Turbine"])
    assert "AmbientTemp" not in set(out["Turbine"])
    assert "ActivePower" in out.columns


def test_wide_metrik_once_turbin_sonra_formati():
    df = pd.DataFrame({
        "PCTimeStamp": ["2026-10-01 00:00"],
        "Active Power_WTG01": [1000.0],
        "Wind Speed_WTG01": [7.0],
        "WindSpeed_ms": [7.0],
        "AmbientTemp_C": [12.0],
    })
    out = process_scada_data(df)
    assert set(out["Turbine"]) == {"WTG01"}
    assert float(out["Active Power"].iloc[0]) == 1000.0
    assert float(out["Wind Speed"].iloc[0]) == 7.0


def test_t_kodu_wtg_olarak_normalize_edilir():
    df = pd.DataFrame({
        "PCTimeStamp": ["2026-10-01 00:00"],
        "Active Power_T01": [1000.0],
        "WindSpeed_ms": [7.0],
    })
    out = process_scada_data(df)
    assert set(out["Turbine"]) == {"WTG01"}


def test_turbin_kodsuz_wide_dosya_sahte_uretmez_ve_hata_verir():
    df = pd.DataFrame({
        "PCTimeStamp": ["2026-10-01 00:00"],
        "WindSpeed_ms": [7.0],
        "AmbientTemp_C": [12.0],
    })
    with pytest.raises(ValueError, match="türbin eşleşmesi"):
        process_scada_data(df)


def test_post_process_kapsam_kontrolu_sahte_turbini_yakalar():
    df = pd.DataFrame({
        "PCTimeStamp": ["2026-10-01 00:00"] * 3,
        "Turbine": ["WTG01", "WindSpeed", "AmbientTemp"],
    })
    with pytest.raises(ValueError, match="geçersiz türbin kodları"):
        validate_scada_turbine_scope(
            df,
            "2 - Bandirma WPP",
            expected_turbines=["WTG01", "WTG02"],
        )


def test_ingest_wide_donusumden_sonra_kapsam_kontrolu_yapar(monkeypatch):
    """Merkezi ingestion, parser başka bir hatayla bozulsa bile diske yazmadan durmalı."""
    def _sahte_process(df, version=2):
        return pd.DataFrame({
            "PCTimeStamp": ["2026-10-01 00:00"],
            "Turbine": ["WindSpeed"],
            "ActivePower_kW": [0.0],
        })

    monkeypatch.setattr(
        "services.ingestion_service.process_scada_data",
        _sahte_process,
    )
    with pytest.raises(ValueError, match="geçersiz türbin kodları"):
        ingest_scada_dataframe(
            pd.DataFrame({"PCTimeStamp": ["2026-10-01 00:00"]}),
            "__disk_yazmayan_test_santrali__",
            expected_turbines=["WTG01"],
        )


def test_iki_wide_dosya_concat_sonrasi_tum_metrikler_korunur():
    """V90 + V112 gibi iki wide dosyada coalesce öncesi yapılmamalı."""
    v90 = pd.DataFrame({
        "PCTimeStamp": ["2026-10-01 00:00"],
        "WTG01_Active Power Avg. (1)": [1000.0],
        "WTG01_Ambient WindSpeed Avg. (1)": [7.0],
        "WTG01_Ambient Temp. Avg. (1)": [12.0],
    })
    v112 = pd.DataFrame({
        "PCTimeStamp": ["2026-10-01 00:00"],
        "WTG21_Active Power Avg. (21)": [2000.0],
        "WTG21_Ambient WindSpeed Avg. (21)": [8.0],
        "WTG21_Ambient Temp. Avg. (21)": [13.0],
    })
    raw = pd.concat([v90, v112], ignore_index=True)
    out = process_scada_data(raw)
    assert set(out["Turbine"]) == {"WTG01", "WTG21"}
    for metric in ("Active Power Avg.", "Ambient WindSpeed Avg.", "Ambient Temp. Avg."):
        assert metric in out.columns, f"Metrik kayboldu: {metric}"
    assert float(out.loc[out["Turbine"] == "WTG01", "Active Power Avg."].iloc[0]) == 1000.0
    assert float(out.loc[out["Turbine"] == "WTG21", "Active Power Avg."].iloc[0]) == 2000.0


def test_upload_wide_concat_oncesi_coalesce_uygulamaz():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "views" / "components" / "upload_widget.py").read_text(encoding="utf-8")
    assert "_coalesce_canonical_scada_columns(pd.concat" not in src
    assert "else pd.concat(raw_frames, ignore_index=True)" in src


def test_ingest_gecerli_turbinlerde_erken_durdurmaz(monkeypatch):
    """Aynı merkezi kontrol, geçerli long veriyi yanlışlıkla reddetmemeli."""
    df = pd.DataFrame({
        "PCTimeStamp": ["2026-10-01 00:00", "2026-10-01 00:00"],
        "Turbine": ["WTG01", "T02"],
    })
    validate_scada_turbine_scope(
        df,
        "2 - Bandirma WPP",
        expected_turbines=["WTG01", "WTG02"],
    )


def test_wide_object_sentinel_ve_virgullu_hucreler_pivot_cokertmez():
    """Object tipindeki '-', 'N/A', '#N/A' ve ondalık virgüllü hücreler mean pivot'unu çökertmemeli."""
    df = pd.DataFrame({
        "PCTimeStamp": ["2026-10-01 00:00", "2026-10-01 00:10", "2026-10-01 00:20"],
        "WTG01_Active Power": ["1.234,5", "-", "1500.0"],
        "WTG01_Wind Speed": ["7,5", "N/A", "8.2"],
        "WTG02_Active Power": ["No Data", "950,25", "#VALUE!"],
        "WTG02_Wind Speed": [6.5, "7,1", "6.8"],
    })
    out = process_scada_data(df)
    assert set(out["Turbine"]) == {"WTG01", "WTG02"}
    w1_t0 = out[(out["Turbine"] == "WTG01") & (out["PCTimeStamp"] == pd.Timestamp("2026-10-01 00:00"))]
    assert pytest.approx(float(w1_t0["Active Power"].iloc[0]), rel=1e-4) == 1234.5
    assert pytest.approx(float(w1_t0["Wind Speed"].iloc[0]), rel=1e-4) == 7.5
    w2_t1 = out[(out["Turbine"] == "WTG02") & (out["PCTimeStamp"] == pd.Timestamp("2026-10-01 00:10"))]
    assert pytest.approx(float(w2_t1["Active Power"].iloc[0]), rel=1e-4) == 950.25
    assert pytest.approx(float(w2_t1["Wind Speed"].iloc[0]), rel=1e-4) == 7.1


def test_wide_metin_status_kolonu_sayisal_pivotu_bozmaz():
    """Tamamen metin olan durum kolonları sayısal kolonları object'e düşürmemeli."""
    df = pd.DataFrame({
        "PCTimeStamp": ["2026-10-01 00:00", "2026-10-01 00:10"],
        "WTG01_Active Power": [1000.0, 1100.0],
        "WTG01_Status": ["RUN", "STOP"],
        "WTG02_Active Power": [900.0, 950.0],
        "WTG02_Status": ["RUN", "RUN"],
    })
    out = process_scada_data(df)
    assert set(out["Turbine"]) == {"WTG01", "WTG02"}
    assert "Active Power" in out.columns
    assert "Status" in out.columns
    assert pd.api.types.is_numeric_dtype(out["Active Power"])
    w1_s = out.loc[out["Turbine"] == "WTG01"].sort_values("PCTimeStamp")["Status"].tolist()
    assert w1_s == ["RUN", "STOP"]
