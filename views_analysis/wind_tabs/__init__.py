"""
Wind Analysis Tabs Package (Rüzgar Analizi Modüler Sekmeler)
"""
from views_analysis.wind_tabs.tab_rose import render_rose_tab
from views_analysis.wind_tabs.tab_anemometer import render_anemometer_tab
from views_analysis.wind_tabs.tab_sector_matrix import render_sector_matrix_tab
from views_analysis.wind_tabs.tab_rca_diagnostic import render_rca_diagnostic_tab
from views_analysis.wind_tabs.tab_wake_map import render_wake_map_tab

__all__ = [
    "render_rose_tab",
    "render_anemometer_tab",
    "render_sector_matrix_tab",
    "render_rca_diagnostic_tab",
    "render_wake_map_tab"
]
