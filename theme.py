"""
Root Theme Compatibility Shim
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Bu modül geriye dönük tam uyumluluk sağlamak amacıyla ui.styles.theme
modülündeki kurumsal tema, CSS ve mobil fonksiyonları dışa aktarır.
"""

from ui.styles.theme import (
    get_logo_base64,
    inject_corporate_css,
    render_page_header,
    render_section_header,
    render_metric_card,
    render_mobile_navigation,
    get_all_local_ips,
    get_local_network_ip,
    render_mobile_connect_card,
)
from ui.components.horizontal_nav import render_horizontal_tabs

__all__ = [
    "get_logo_base64",
    "inject_corporate_css",
    "render_page_header",
    "render_section_header",
    "render_metric_card",
    "render_mobile_navigation",
    "get_all_local_ips",
    "get_local_network_ip",
    "render_mobile_connect_card",
    "render_horizontal_tabs",
]

