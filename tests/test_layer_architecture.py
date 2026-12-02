"""
Clean Architecture Layer Isolation and Decoupling Tests
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

import ast
import os
import pytest


def test_calculators_have_no_services_dependency():
    """
    Clean Architecture Kuralı:
    Calculators katmanı en alt düzey saf hesaplama katmanıdır.
    Hiçbir calculator dosyası üst katman olan 'services' paketini import etmemelidir.
    """
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    calculators_dir = os.path.join(base_dir, "calculators")

    for fname in os.listdir(calculators_dir):
        if not fname.endswith(".py"):
            continue

        fpath = os.path.join(calculators_dir, fname)
        with open(fpath, "r", encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=fname)

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("services"), (
                        f"Ters bağımlılık tespit edildi! {fname} dosyası 'services' ({alias.name}) import ediyor."
                    )
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    assert not node.module.startswith("services"), (
                        f"Ters bağımlılık tespit edildi! {fname} dosyası 'services' ({node.module}) import ediyor."
                    )


def test_ui_navigation_imports_cleanly():
    """
    ui.navigation modülünün ImportError vermeden başarıyla yüklendiğini
    ve handle_routing alias'ının route_active_module fonksiyonuna işaret ettiğini doğrular.
    """
    from ui.navigation import route_active_module, handle_routing, render_module_hub
    assert callable(route_active_module)
    assert handle_routing == route_active_module
    assert callable(render_module_hub)


def test_domain_operational_limits_registry_and_facade():
    """
    domain.operational_limits ve services.operational_limits modüllerinin
    uyumunu ve veri modellerini doğrular.
    """
    from domain.operational_limits import (
        TurbineOperationalLimits,
        TURBINE_LIMITS_REGISTRY,
        get_turbine_operational_limits
    )
    from services.operational_limits import (
        get_turbine_operational_limits as service_get_limits,
        TurbineOperationalLimits as ServiceLimits
    )

    assert ServiceLimits is TurbineOperationalLimits
    v90_limits = get_turbine_operational_limits("V90")
    assert v90_limits.turbine_model == "Vestas V90-3.0MW"
    assert v90_limits.reference_air_density_kg_m3 == 1.225

    service_v112 = service_get_limits("V112")
    assert service_v112.reference_air_density_kg_m3 == 1.150


def test_rca_engine_facade_and_root_cause_calculator():
    """
    calculators.root_cause modülünün saf fonksiyonlarını ve
    services.rca_engine cephesinin bu fonksiyonları doğru delege ettiğini doğrular.
    """
    from calculators.root_cause import (
        COORDS,
        get_turbine_coords,
        calculate_blockers,
        calculate_synthetic_terrain_profile
    )
    from services.rca_engine import (
        get_turbine_coords as svc_coords,
        calculate_blockers as svc_blockers
    )

    coords_calc = get_turbine_coords("WTG 01")
    coords_svc = svc_coords("WTG 01")
    assert coords_calc == coords_svc
    assert coords_calc == (450700, 4296500, 1150)

    blockers = calculate_blockers("WTG 01", 180.0)
    assert isinstance(blockers, list)
