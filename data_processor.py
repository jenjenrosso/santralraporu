"""
data_processor.py - Unified Facade Interface
Borusan EnBW Enerji — Ruzgar Santrali Isletme ve Analiz Platformu

Bu modul, projedeki geriye donuk uyumlulugu (100% Backward Compatibility) saglamak amaciyla
tum hesaplama fonksiyonlarini 'calculators/' ve tum veri yukleme fonksiyonlarini 'loaders/'
paketlerinden disari aktaran temiz bir Facade (On Cephe) arayuzudur.
"""

from calculators.atmospheric import (
    calculate_air_density,
    normalize_wind_speed_iec
)
from calculators.aerodynamics import (
    haversine_distance_meters,
    circular_mean_deg,
    calculate_iec_turbulence_metrics,
    calculate_fleet_spatial_yaw_misalignment
)
from calculators.imputation import (
    get_turbine_neighbors,
    get_imputed_scada_with_possible_power
)
from calculators.losses import (
    get_imputed_scada_for_plant,
    calculate_event_losses,
    calculate_power_curve_anomalies_cached
)
from calculators.kpi_metrics import (
    format_duration_hms,
    calculate_plant_deviations_and_champions,
    calculate_net_deviations
)

from loaders.parquet_loader import (
    optimize_dtypes,
    get_parquet_date_bounds,
    load_parquet_cached
)
from loaders.meteo_service import (
    get_open_meteo_data
)
from loaders.metadata_loader import (
    load_power_curve_master,
    load_turbine_metadata,
    load_curtailment_intervals,
    load_bandirma_curtailment_intervals,
    filter_curtailment_scada
)
from loaders.event_processor import (
    process_scada_data,
    process_event_data,
    merge_consecutive_events,
    filter_and_clip_event_data,
    build_daily_summary,
    get_or_load_daily_summary
)
from loaders.column_resolver import (
    resolve_scada_schema,
    ScadaSchema
)

__all__ = [
    'calculate_air_density',
    'normalize_wind_speed_iec',
    'haversine_distance_meters',
    'circular_mean_deg',
    'calculate_iec_turbulence_metrics',
    'calculate_fleet_spatial_yaw_misalignment',
    'get_turbine_neighbors',
    'get_imputed_scada_with_possible_power',
    'get_imputed_scada_for_plant',
    'calculate_event_losses',
    'calculate_power_curve_anomalies_cached',
    'format_duration_hms',
    'calculate_plant_deviations_and_champions',
    'calculate_net_deviations',
    'optimize_dtypes',
    'get_parquet_date_bounds',
    'load_parquet_cached',
    'get_open_meteo_data',
    'load_power_curve_master',
    'load_turbine_metadata',
    'load_curtailment_intervals',
    'load_bandirma_curtailment_intervals',
    'filter_curtailment_scada',
    'process_scada_data',
    'process_event_data',
    'merge_consecutive_events',
    'filter_and_clip_event_data',
    'build_daily_summary',
    'get_or_load_daily_summary',
    'resolve_scada_schema',
    'ScadaSchema'
]
