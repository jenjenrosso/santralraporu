"""
UI Navigation Module (Re-export)
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

from navigation.router import route_active_module, render_module_hub
# Geriye dönük uyumluluk alias'ı
handle_routing = route_active_module

from navigation.sidebar import (
    render_sidebar_turbine,
    render_sidebar_operations,
    render_sidebar_analysis,
    render_sidebar_inventory,
    render_sidebar_forecast,
    render_sidebar_header,
    render_logout_button
)

__all__ = [
    "route_active_module",
    "handle_routing",
    "render_module_hub",
    "render_sidebar_turbine",
    "render_sidebar_operations",
    "render_sidebar_analysis",
    "render_sidebar_inventory",
    "render_sidebar_forecast",
    "render_sidebar_header",
    "render_logout_button"
]
