"""Filo eksik-veri dinamik bildirimi testleri.

Kapsam: services.kpi_engine.flag_incomplete_plant_coverage + 1_Yonetici_Ozeti kablosu.
Hesap degistirmez; yalnizca raporlar.
"""
from services.kpi_engine import flag_incomplete_plant_coverage as flag


def _rng(short, covered, req=334):
    return {
        "plant_id": f"X - {short} WPP",
        "plant_short": short,
        "min_date": None,
        "max_date": None,
        "covered_days": covered,
        "capacity_mw": 10.0,
        "turbine_count": 5,
    }


def test_p_fleet_flag_lists_partial_plants_sorted():
    rows = [_rng("Pelit", 154), _rng("Saros", 334), _rng("Koru", 300)]
    out = flag(rows, 334)
    assert [f["plant_short"] for f in out] == ["Pelit", "Koru"]
    pelit = out[0]
    assert pelit["covered_days"] == 154
    assert pelit["requested_days"] == 334
    assert pelit["missing_days"] == 180
    assert pelit["coverage_pct"] == round(154 / 334 * 100.0, 1)


def test_p_fleet_flag_all_complete_returns_empty():
    rows = [_rng("Bandirma", 334), _rng("Saros", 334)]
    assert flag(rows, 334) == []


def test_p_fleet_flag_guards_degenerate_input():
    assert flag([], 334) == []
    assert flag(None, 334) == []
    assert flag([_rng("Pelit", 100)], 0) == []
    assert flag([_rng("Pelit", 100)], None) == []
    assert flag([{"plant_short": "X"}], 334)[0]["covered_days"] == 0
    assert flag("bozuk", 334) == []


def test_p_fleet_flag_wired_in_executive_view():
    src = open("views/1_Yonetici_Ozeti.py", encoding="utf-8").read()
    assert "flag_incomplete_plant_coverage as _flag_cov" in src
    assert "Eksik Verili Santraller" in src
