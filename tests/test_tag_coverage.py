"""Tag kapsama matrisinde OEM + model ayrımı ve kanonik kolon çözümleme testleri."""

from processing.downtime.tag_coverage import (
    _match_tag_columns,
    _oem_turbine_counts,
    get_plant_monthly_tag_coverage,
)


def test_oem_turbine_counts_splits_multiple_models_per_oem():
    plant_meta = {
        **{f"WTG{i:02d}": {"manufacturer": "Vestas", "model": "V90"} for i in range(1, 21)},
        **{f"WTG{i:02d}": {"manufacturer": "Vestas", "model": "V112"} for i in range(21, 30)},
    }
    counts = _oem_turbine_counts(plant_meta)
    assert counts == {"Vestas — V112": 9, "Vestas — V90": 20}


def test_oem_turbine_counts_keeps_single_model_oem_compact():
    plant_meta = {
        f"WTG{i:02d}": {"manufacturer": "Vestas", "model": "V112"} for i in range(1, 17)
    }
    assert _oem_turbine_counts(plant_meta) == {"Vestas": 16}


def test_match_tag_columns_prefers_canonical_and_ignores_wind_stddev():
    cols = [
        "PCTimeStamp",
        "Turbine",
        "Ambient WindSpeed StdDev",
        "Generator Phase1 Temp. Avg.",
        "Grid Production Power InternalDerateState",
        "Grid Production Power InternalDerateTime",
        "HourCounters Average Run Avg.",
        "ActivePower_kW",
        "WindSpeed_ms",
        "AmbientTemp_C",
        "ActivePowerLimit_kW",
    ]
    matched = _match_tag_columns(cols)
    assert matched["Güç (Active Power)"] == "ActivePower_kW"
    assert matched["Rüzgâr (Wind Speed)"] == "WindSpeed_ms"
    assert matched["Sıcaklık (Ambient Temp)"] == "AmbientTemp_C"
    assert matched["Power Limit"] == "ActivePowerLimit_kW"
    assert matched["Run Hours"] == "HourCounters Average Run Avg."


def test_bandirma_and_koru_tag_coverage_groups_and_canonical_tags():
    bandirma = get_plant_monthly_tag_coverage("2 - Bandirma WPP")
    assert set(bandirma["oem_tables"].keys()) == {"Vestas — V90", "Vestas — V112"}
    assert bandirma["oem_summaries"]["Vestas — V90"]["turbines"] == 20
    assert bandirma["oem_summaries"]["Vestas — V112"]["turbines"] == 9
    assert bandirma["tag_cols"]["Güç (Active Power)"] == "ActivePower_kW"
    assert bandirma["tag_cols"]["Rüzgâr (Wind Speed)"] == "WindSpeed_ms"
    assert bandirma["tag_cols"]["Sıcaklık (Ambient Temp)"] == "AmbientTemp_C"
    assert bandirma["tag_cols"]["Power Limit"] == "ActivePowerLimit_kW"

    koru = get_plant_monthly_tag_coverage("7 - Koru WPP")
    assert set(koru["oem_tables"].keys()) == {"Vestas — V112", "Vestas — V112B"}
    assert koru["oem_summaries"]["Vestas — V112"]["turbines"] == 15
    assert koru["oem_summaries"]["Vestas — V112B"]["turbines"] == 1
