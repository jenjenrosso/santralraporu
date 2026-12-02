"""
OEM Turbine Operational and Safety Limits Service (Facade)
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Clean Architecture: Sınırlar ve veri modelleri domain.operational_limits modülünde tanımlanmıştır.
Bu servis geriye dönük uyumluluk ve orkestrasyon amacıyla re-export sağlar.
"""
from domain.operational_limits import (
    TurbineOperationalLimits,
    TURBINE_LIMITS_REGISTRY,
    GENERIC_LIMITS,
    get_turbine_operational_limits
)

__all__ = [
    "TurbineOperationalLimits",
    "TURBINE_LIMITS_REGISTRY",
    "GENERIC_LIMITS",
    "get_turbine_operational_limits"
]
