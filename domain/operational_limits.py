"""
OEM Turbine Operational and Safety Limits (Domain Model & Registry)
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""
from dataclasses import dataclass
from typing import Dict, Optional


@dataclass(frozen=True)
class TurbineOperationalLimits:
    """
    Rüzgar türbini modeli ve denetleyici yazılımına özel işletme ve emniyet sınırları.
    """
    turbine_model: str
    cut_in_speed_m_s: float = 3.5
    cut_out_speed_m_s: float = 25.0
    hysteresis_cut_in_m_s: float = 20.0
    rated_rotor_rpm: float = 16.1
    generator_overspeed_rpm: float = 1680.0
    generator_bearing_max_temp_c: float = 95.0
    generator_winding_max_temp_c: float = 120.0
    gearbox_bearing_max_temp_c: float = 85.0
    hydraulic_oil_max_temp_c: float = 65.0
    max_pitch_deviation_deg: float = 2.0
    max_phase_temp_imbalance_c: float = 8.0
    reference_air_density_kg_m3: float = 1.225
    config_source: str = "OEM_SPEC"


# Bilinen santral türbin modellerine özel OEM limit kataloğu
TURBINE_LIMITS_REGISTRY: Dict[str, TurbineOperationalLimits] = {
    # Vestas V90 3.0MW
    "V90": TurbineOperationalLimits(
        turbine_model="Vestas V90-3.0MW",
        cut_in_speed_m_s=3.5,
        cut_out_speed_m_s=25.0,
        hysteresis_cut_in_m_s=20.0,
        rated_rotor_rpm=16.1,
        generator_overspeed_rpm=1680.0,
        generator_bearing_max_temp_c=95.0,
        generator_winding_max_temp_c=120.0,
        gearbox_bearing_max_temp_c=85.0,
        max_pitch_deviation_deg=2.0,
        reference_air_density_kg_m3=1.225,
        config_source="Vestas V90 3.0MW VCS Spec"
    ),
    # Vestas V112 3.0MW / 3.3MW (Bandırma RES gibi sahalarda 1.15 kg/m3 güç eğrisi referansı)
    "V112": TurbineOperationalLimits(
        turbine_model="Vestas V112-3.0/3.3MW",
        cut_in_speed_m_s=3.0,
        cut_out_speed_m_s=25.0,
        hysteresis_cut_in_m_s=20.0,
        rated_rotor_rpm=14.5,
        generator_overspeed_rpm=1650.0,
        generator_bearing_max_temp_c=95.0,
        generator_winding_max_temp_c=120.0,
        gearbox_bearing_max_temp_c=85.0,
        max_pitch_deviation_deg=2.0,
        reference_air_density_kg_m3=1.150,  # Bandırma V112 PC1 referans yoğunluğu
        config_source="Vestas V112 3.0MW General Specification (1.15 kg/m3 curve)"
    ),
    # GE 3.2-103
    "GE3.2": TurbineOperationalLimits(
        turbine_model="GE 3.2-103",
        cut_in_speed_m_s=3.0,
        cut_out_speed_m_s=25.0,
        hysteresis_cut_in_m_s=22.0,
        rated_rotor_rpm=14.0,
        generator_overspeed_rpm=1750.0,
        generator_bearing_max_temp_c=95.0,
        generator_winding_max_temp_c=120.0,
        gearbox_bearing_max_temp_c=80.0,
        max_pitch_deviation_deg=2.5,
        reference_air_density_kg_m3=1.225,
        config_source="GE 3.2 MW Technical Documentation"
    ),
    # Siemens SWT
    "SWT": TurbineOperationalLimits(
        turbine_model="Siemens SWT-3.2",
        cut_in_speed_m_s=3.0,
        cut_out_speed_m_s=25.0,
        hysteresis_cut_in_m_s=22.0,
        rated_rotor_rpm=14.0,
        generator_overspeed_rpm=1680.0,
        generator_bearing_max_temp_c=95.0,
        generator_winding_max_temp_c=120.0,
        gearbox_bearing_max_temp_c=85.0,
        max_pitch_deviation_deg=2.0,
        reference_air_density_kg_m3=1.225,
        config_source="Siemens SWT Technical Spec"
    ),
    # Nordex N117/N131/N163
    "NORDEX": TurbineOperationalLimits(
        turbine_model="Nordex N117/N131/N163",
        cut_in_speed_m_s=3.0,
        cut_out_speed_m_s=25.0,
        hysteresis_cut_in_m_s=20.0,
        rated_rotor_rpm=13.5,
        generator_overspeed_rpm=1650.0,
        generator_bearing_max_temp_c=95.0,
        generator_winding_max_temp_c=120.0,
        gearbox_bearing_max_temp_c=80.0,
        max_pitch_deviation_deg=2.5,
        reference_air_density_kg_m3=1.225,
        config_source="Nordex Technical Spec"
    ),
    "N163": TurbineOperationalLimits(
        turbine_model="Nordex N163/5.X",
        cut_in_speed_m_s=3.0,
        cut_out_speed_m_s=25.0,
        hysteresis_cut_in_m_s=20.0,
        rated_rotor_rpm=11.8,
        generator_overspeed_rpm=1650.0,
        generator_bearing_max_temp_c=95.0,
        generator_winding_max_temp_c=120.0,
        gearbox_bearing_max_temp_c=80.0,
        max_pitch_deviation_deg=2.5,
        reference_air_density_kg_m3=1.225,
        config_source="Nordex N163/5.X Technical Spec"
    ),
    # Gamesa / Siemens Gamesa (G97, G114, SG)
    "GAMESA": TurbineOperationalLimits(
        turbine_model="Siemens Gamesa G97/G114",
        cut_in_speed_m_s=3.0,
        cut_out_speed_m_s=25.0,
        hysteresis_cut_in_m_s=21.0,
        rated_rotor_rpm=14.5,
        generator_overspeed_rpm=1700.0,
        generator_bearing_max_temp_c=95.0,
        generator_winding_max_temp_c=120.0,
        gearbox_bearing_max_temp_c=85.0,
        max_pitch_deviation_deg=2.0,
        reference_air_density_kg_m3=1.225,
        config_source="Siemens Gamesa Technical Spec"
    ),
    # GE 3.6 / 3.8 / 5.5 Cypress
    "GE5.5": TurbineOperationalLimits(
        turbine_model="GE 5.5-158 Cypress",
        cut_in_speed_m_s=3.0,
        cut_out_speed_m_s=25.0,
        hysteresis_cut_in_m_s=22.0,
        rated_rotor_rpm=11.5,
        generator_overspeed_rpm=1750.0,
        generator_bearing_max_temp_c=95.0,
        generator_winding_max_temp_c=120.0,
        gearbox_bearing_max_temp_c=80.0,
        max_pitch_deviation_deg=2.5,
        reference_air_density_kg_m3=1.225,
        config_source="GE 5.5-158 Cypress Spec"
    ),
    # Vestas V136 / V150 / V162
    "V136": TurbineOperationalLimits(
        turbine_model="Vestas V136-3.45/4.2MW",
        cut_in_speed_m_s=3.0,
        cut_out_speed_m_s=25.0,
        hysteresis_cut_in_m_s=20.0,
        rated_rotor_rpm=13.0,
        generator_overspeed_rpm=1650.0,
        generator_bearing_max_temp_c=95.0,
        generator_winding_max_temp_c=120.0,
        gearbox_bearing_max_temp_c=85.0,
        max_pitch_deviation_deg=2.0,
        reference_air_density_kg_m3=1.225,
        config_source="Vestas V136 Spec"
    ),
}

GENERIC_LIMITS = TurbineOperationalLimits(
    turbine_model="GENERIC_TURBINE",
    cut_in_speed_m_s=3.5,
    cut_out_speed_m_s=25.0,
    hysteresis_cut_in_m_s=20.0,
    rated_rotor_rpm=15.0,
    generator_overspeed_rpm=1750.0,
    generator_bearing_max_temp_c=95.0,
    generator_winding_max_temp_c=120.0,
    gearbox_bearing_max_temp_c=85.0,
    max_pitch_deviation_deg=2.5,
    max_phase_temp_imbalance_c=8.0,
    reference_air_density_kg_m3=1.225,
    config_source="GENERIC_FALLBACK_DEFAULT"
)


def get_turbine_operational_limits(turbine_model_or_name: Optional[str] = None) -> TurbineOperationalLimits:
    """
    Verilen türbin model adına veya koduna göre uygun OEM sınırlarını döndürür.
    Model bulunamazsa güvenli genel (generic) sınırları döndürür.
    """
    if not turbine_model_or_name:
        return GENERIC_LIMITS

    key = str(turbine_model_or_name).upper().replace("-", "").replace(" ", "").replace("_", "")
    # En spesifik kural önce denenir. Rakam içeren model kodu anahtarları (örn. N163,
    # V112, GE5.5) genel üretici anahtarlarından (örn. NORDEX, GAMESA) önce gelir;
    # kendi grubunda en uzun anahtar en kısadan önce eşleşir. Böylece "Nordex N163"
    # girdisinde genel "NORDEX" kuralı spesifik "N163" modelini ezmez.
    for reg_key, limits in sorted(
        TURBINE_LIMITS_REGISTRY.items(),
        key=lambda kv: (any(ch.isdigit() for ch in kv[0]), len(kv[0])),
        reverse=True,
    ):
        if reg_key.upper() in key:
            return limits

    return GENERIC_LIMITS


def resolve_reference_density(t_meta) -> float:
    """
    Türbin metasından IEC referans hava yoğunluğunu çözer (örn. V112 → 1.150,
    diğerleri → 1.225). Meta yoksa veya model tanınmazsa güvenli varsayılan döner.
    """
    t_meta = t_meta or {}
    try:
        lim = get_turbine_operational_limits(t_meta.get('model'))
    except Exception:
        lim = GENERIC_LIMITS
    base = getattr(lim, 'reference_air_density_kg_m3', 1.225)
    try:
        return float(t_meta.get('reference_air_density_kg_m3', base))
    except (TypeError, ValueError):
        try:
            return float(base)
        except (TypeError, ValueError):
            return 1.225
