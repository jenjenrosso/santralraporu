# -*- coding: utf-8 -*-
"""
Yönetici Özeti Çekirdek Cephesi (Facade)
========================================
Geriye dönük uyumluluk için tüm fonksiyonları `views/yonetici_ozeti/` alt paketinden dışa aktarır.
"""
from views.yonetici_ozeti.kpi_and_context import (
    _natural_sort_key,
    _format_month_labels,
    _get_turbine_rated_mw,
    load_summary_context,
    check_scada_coverage,
    _plant_has_run_counter,
    calculate_fleet_summary_kpis,
    calculate_summary_kpis,
    calculate_turbine_losses,
    get_plant_oem_turbine_groups,
    _filter_df_by_turbines,
    filter_frames_by_oem,
    render_oem_selector_and_filter,
)
from views.yonetici_ozeti.charts_and_tables import (
    render_energy_waterfall,
    render_monthly_table,
    render_loss_breakdown,
    render_turbine_ranking,
    render_energy_balance_table,
)
from views.yonetici_ozeti.overview_widgets import (
    show_turbine_cards_popup,
    render_executive_overview_widgets,
    render_kpi_cards,
    render_methodology_guide,
    render_major_downtimes_section,
)
from services.kpi_engine import compute_hybrid_turbine_availability  # noqa: F401
from theme import inject_corporate_css, render_page_header  # noqa: F401
from data_processor import calculate_air_density  # noqa: F401
