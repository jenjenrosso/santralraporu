"""
RCA Engine (Root Cause Analysis Orchestration Service & Facade)
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Clean Architecture: Fiziksel modeller, Jensen wake ve arazi tarama hesaplamaları
calculators.root_cause modülünde yer alır. Bu servis geriye dönük uyumluluk ve
servis katmanı orkestrasyonu sağlar.
"""

from calculators.root_cause import (
    COORDS,
    ROTOR_DIAMETER,
    HUB_HEIGHT,
    ALPHA_WAKE,
    normalize_tname,
    get_turbine_coords,
    get_elevation,
    calculate_synthetic_terrain_profile,
    calculate_blockers,
    get_reference_power,
    calculate_empirical_terrain_screening,
    calculate_3d_terrain_flow,
    empirical_turbulence_adjustment,
    calculate_iec_annex_m_turbulence_compensation
)

__all__ = [
    "COORDS",
    "ROTOR_DIAMETER",
    "HUB_HEIGHT",
    "ALPHA_WAKE",
    "normalize_tname",
    "get_turbine_coords",
    "get_elevation",
    "calculate_synthetic_terrain_profile",
    "calculate_blockers",
    "get_reference_power",
    "calculate_empirical_terrain_screening",
    "calculate_3d_terrain_flow",
    "empirical_turbulence_adjustment",
    "calculate_iec_annex_m_turbulence_compensation"
]
