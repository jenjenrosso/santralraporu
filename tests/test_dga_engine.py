"""
Unit test suite for DGA (Dissolved Gas Analysis) Engine.
Validates test vectors V1 to V9 as specified in docs/DGA_Entegrasyon_ve_Duzeltme_Plani.md.
"""

import math
import pytest
from services.dga.limits import DEFAULT_LIMITS, LimitsConfig
from services.dga.engine import (
    safe_ratio,
    lt,
    gt,
    between,
    between_inc,
    analyze_dga,
    evaluate_level_gate,
    evaluate_iec60599,
    evaluate_rogers,
    evaluate_dornenburg,
    evaluate_co2co,
    evaluate_cigre,
)
from services.dga.duval import (
    classify_duval1,
    evaluate_extra_triangle,
    DUVAL1_POLYGONS,
    TRIANGLES_CONFIG,
    _point_in_polygon,
    _ternary_to_2d,
)


def test_v5_safe_ratio_and_operators():
    """V5: 0/0 and None safe mathematical operators."""
    # 0/0 -> None (undefined)
    assert safe_ratio(0.0, 0.0) is None
    assert safe_ratio(None, 5.0) is None
    assert safe_ratio(5.0, None) is None
    assert safe_ratio(None, None) is None

    # a > 0, b = 0 -> math.inf
    assert safe_ratio(5.0, 0.0) == math.inf

    # normal division
    assert safe_ratio(10.0, 2.0) == 5.0
    assert safe_ratio(0.0, 5.0) == 0.0

    # lt, gt, between with None
    assert lt(None, 0.1) is False
    assert gt(None, 0.1) is False
    assert between(None, 0.1, 1.0) is False
    assert between_inc(None, 0.1, 1.0) is False

    # lt, gt with inf
    assert lt(math.inf, 10.0) is False
    assert gt(math.inf, 10.0) is True
    assert between(math.inf, 0.1, 10.0) is False


def test_v1_toreks_1():
    """
    V1: Toreks Sample -1 (Pre-treatment oil):
    H2: 2.01, CH4: 3.98, CO: 173.03, CO2: 2933.15, C2H6: 0, C2H4: 8.47, C2H2: 0, O2: 9128.73, N2: 21389.02
    Expected:
    - Level gate NOT passed (all combustible gases below IEC 90% typical limits)
    - TDCG = 187.49 ppm (Normal)
    - Overall status is Normal
    - Ratio methods (IEC, Rogers, Dörnenburg) not applicable / normal note
    - CIGRE flags: 0
    - CO2/CO: not valid (CO <= 500)
    - IEEE 2008 Condition: Condition 2 driven by CO2 (2933.15 > 2500)
    """
    g = {
        "H2": 2.01,
        "CH4": 3.98,
        "CO": 173.03,
        "CO2": 2933.15,
        "C2H6": 0.0,
        "C2H4": 8.47,
        "C2H2": 0.0,
        "O2": 9128.73,
        "N2": 21389.02,
    }
    res = analyze_dga(g, source="main", treatment_stage="öncesi")

    assert res.gate_passed is False
    assert res.tdcg == 187.49
    assert res.tdcg_status == "normal"
    assert res.overall_status == "normal"

    # IEC & Rogers gate
    assert res.iec60599.is_applicable is False
    assert res.iec60599.code == "NORMAL"
    assert res.rogers.is_applicable is False
    assert res.rogers.code == "NORMAL"

    # Dörnenburg step 1 failed (all < 2*L1)
    assert res.dornenburg.is_applicable is False
    assert res.dornenburg.code == "UYGULANAMAZ"

    # CIGRE: 0 flags
    flags = [item["flag"] for item in res.cigre]
    assert all(f is False for f in flags)

    # CO2/CO: invalid because CO <= 500
    assert res.co2co["valid"] is False

    # IEEE 2008 Condition
    assert res.ieee_2008_condition["overall"] == 2
    assert "CO2" in res.ieee_2008_condition["drivers"]

    # Duval 1: not applicable due to gate
    assert res.duval1.is_applicable is False


def test_v2_toreks_2():
    """
    V2: Toreks Sample -2 (Post-treatment degassed oil):
    H2: 0, CH4: 0.89, CO: 4.59, CO2: 455.79, C2H6: 0, C2H4: 0, C2H2: 0, O2: 12653.95, N2: 19902.73
    Expected:
    - Level gate NOT passed
    - TDCG = 5.48 ppm (Normal)
    - All ratio diagnostic methods are not applicable
    - CIGRE flags: 0
    - Duval 1 not applicable
    """
    g = {
        "H2": 0.0,
        "CH4": 0.89,
        "CO": 4.59,
        "CO2": 455.79,
        "C2H6": 0.0,
        "C2H4": 0.0,
        "C2H2": 0.0,
        "O2": 12653.95,
        "N2": 19902.73,
    }
    res = analyze_dga(g, source="main", treatment_stage="sonrası")

    assert res.gate_passed is False
    assert res.tdcg == 5.48
    assert res.tdcg_status == "normal"
    assert res.overall_status == "normal"

    assert res.iec60599.is_applicable is False
    assert res.rogers.is_applicable is False
    assert res.dornenburg.is_applicable is False
    assert res.duval1.is_applicable is False

    flags = [item["flag"] for item in res.cigre]
    assert all(f is False for f in flags)
    assert res.co2co["valid"] is False


def test_v3_mut_res_ocr():
    """
    V3: Mut RES GÜÇ TR Sample:
    H2: 0, CH4: 0.06, CO: 125.0, CO2: 1431.0, C2H6: 0, C2H4: 0, C2H2: 0, O2: 24372.0, N2: 51932.0
    Expected:
    - Level gate NOT passed
    - TDCG = 125.06 ppm (Normal)
    - Ratio methods not applicable
    """
    g = {
        "H2": 0.0,
        "CH4": 0.06,
        "CO": 125.0,
        "CO2": 1431.0,
        "C2H6": 0.0,
        "C2H4": 0.0,
        "C2H2": 0.0,
        "O2": 24372.0,
        "N2": 51932.0,
    }
    res = analyze_dga(g)

    assert res.gate_passed is False
    assert res.tdcg == 125.06
    assert res.overall_status == "normal"
    assert res.iec60599.is_applicable is False
    assert res.rogers.is_applicable is False
    assert res.dornenburg.is_applicable is False
    assert res.duval1.is_applicable is False


def test_v4_html_sample():
    """
    V4: HTML sample vector (dga_app.html L670):
    H2: 8139, CH4: 2405, CO: 41, CO2: 396, C2H6: 298, C2H4: 1, C2H2: 0
    Expected:
    - Gate passed (H2=8139 >> 150, CH4=2405 >> 130)
    - Duval 1: CH4=2405, C2H4=1, C2H2=0 -> %CH4 = 99.96% >= 98% -> PD
    - Rogers: CH4/H2=0.295, C2H2/C2H4=0, C2H4/C2H6=0.0033 -> Case 0 (Normal)
    - Dörnenburg: H2 > 200 (Step 1 passed)
    """
    g = {
        "H2": 8139.0,
        "CH4": 2405.0,
        "CO": 41.0,
        "CO2": 396.0,
        "C2H6": 298.0,
        "C2H4": 1.0,
        "C2H2": 0.0,
        "O2": 1000.0,
        "N2": 5000.0,
    }
    res = analyze_dga(g)

    assert res.gate_passed is True
    assert "H2" in str(res.gate_exceeded_gases)
    assert res.duval1.is_applicable is True
    assert res.duval1.zone == "PD"

    # Rogers
    assert res.rogers.is_applicable is True
    assert res.rogers.code == "Case 0"

    # Dörnenburg step 1 passed
    assert res.dornenburg.is_applicable is True


def test_v6_duval1_grid_coverage():
    """
    V6: Duval Triangle 1 grid classification integrity & polygon match.
    Every valid ternary point must classify into one of the canonical zones
    and match DUVAL1_POLYGONS geometry without gaps.
    """
    zones = set()
    for ia in range(0, 101):
        for ib in range(0, 101 - ia):
            ic = 100 - ia - ib
            a, b, c = float(ia), float(ib), float(ic)
            cls = classify_duval1(a, b, c)
            assert cls is not None
            z_code, pa, pb, pc = cls
            assert z_code in {"PD", "T1", "T2", "T3", "D1", "D2", "DT"}
            zones.add(z_code)

            # Verify point is inside the corresponding DUVAL1_POLYGONS zone
            pt_2d = _ternary_to_2d(pa, pb, pc)
            matched_polys = [
                z for z, plist in DUVAL1_POLYGONS.items()
                if any(_point_in_polygon(pt_2d, [_ternary_to_2d(*v) for v in p]) for p in plist)
            ]
            assert z_code in matched_polys, f"Point ({a},{b},{c}) rule={z_code} not in polygons {matched_polys}"

    assert zones == {"PD", "T1", "T2", "T3", "D1", "D2", "DT"}


def test_v7_duval_extra_triangles():
    """
    V7: Duval 2, 4, 5 polygons, boundary inclusivity, and applicability checks.
    """
    for tri_key in ["T2", "T4", "T5"]:
        cfg = TRIANGLES_CONFIG[tri_key]
        assert len(cfg["zones"]) > 0

    # Corner / boundary inclusivity when two gases are 0 ppm (e.g., Toreks-2 CH4=0.89, H2=0, C2H6=0)
    r_corner_t4 = evaluate_extra_triangle("T4", {"H2": 0.0, "C2H6": 0.0, "CH4": 0.89}, source="main", t1_zone="PD")
    assert r_corner_t4.zone == "C"

    r_corner_t5 = evaluate_extra_triangle("T5", {"CH4": 0.89, "C2H6": 0.0, "C2H4": 0.0}, source="main", t1_zone="T2")
    assert r_corner_t5.zone == "O"

    # Test applicability rules (C16)
    # T2 applies only to OLTC source
    clean_g = {"CH4": 100.0, "C2H4": 200.0, "C2H2": 50.0, "C2H6": 50.0, "H2": 50.0}
    r_main = evaluate_extra_triangle("T2", clean_g, source="main", t1_zone="T2")
    assert r_main.is_applicable is False
    assert "OLTC" in r_main.status_note

    r_oltc = evaluate_extra_triangle("T2", clean_g, source="oltc", t1_zone="T2")
    assert r_oltc.is_applicable is True

    # T4 applies only if T1 zone was PD, T1, or T2
    r_t4_pd = evaluate_extra_triangle("T4", clean_g, source="main", t1_zone="PD")
    assert r_t4_pd.is_applicable is True

    r_t4_d2 = evaluate_extra_triangle("T4", clean_g, source="main", t1_zone="D2")
    assert r_t4_d2.is_applicable is False

    # T5 applies only if T1 zone was T2 or T3
    r_t5_t2 = evaluate_extra_triangle("T5", clean_g, source="main", t1_zone="T2")
    assert r_t5_t2.is_applicable is True

    r_t5_pd = evaluate_extra_triangle("T5", clean_g, source="main", t1_zone="PD")
    assert r_t5_pd.is_applicable is False


def test_v8_rogers_case1_pd():
    """
    V8: Rogers Oran Testi (C4 Karar D1).
    Test Case 1 (PD): CH4/H2 < 0.1, C2H2/C2H4 < 0.1, C2H4/C2H6 < 1.0 when gate passed.
    """
    # H2=300 (> 150 limit so gate passes), CH4=15 (CH4/H2 = 0.05 < 0.1)
    # C2H4=10, C2H6=40 (C2H4/C2H6 = 0.25 < 1.0)
    # C2H2=0 (C2H2/C2H4 = 0 < 0.1)
    g = {
        "H2": 300.0,
        "CH4": 15.0,
        "C2H4": 10.0,
        "C2H6": 40.0,
        "C2H2": 0.0,
        "CO": 100.0,
        "CO2": 1000.0,
    }
    res = analyze_dga(g)
    assert res.gate_passed is True
    assert res.rogers.is_applicable is True
    assert res.rogers.code == "Case 1"
    assert "PD" in res.rogers.name


def test_v9_missing_gas_handling():
    """
    V9: Handling missing gas values (C19).
    Omitting a gas should be recorded in missing_gases and not crash calculations.
    """
    g = {
        "H2": 50.0,
        "CH4": 20.0,
        "CO": 100.0,
        # C2H6 is omitted
        # C2H4 is None
        "C2H4": None,
        "C2H2": 0.0,
    }
    res = analyze_dga(g)
    assert "C2H6" in res.missing_gases
    assert "C2H4" in res.missing_gases
    assert res.tdcg == 170.0
