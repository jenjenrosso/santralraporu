"""
Ariza Bildirimi ve Anomali Yonetimi Sekme Bilesenleri
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu
"""
from .tab_consolidated import render_tab_consolidated
from .tab_power_curve import render_tab_power_curve
from .tab_yaw import render_tab_yaw
from .tab_pitch import render_tab_pitch
from .tab_availability import render_tab_availability
from .tab_manual import render_tab_manual

__all__ = [
    'render_tab_consolidated',
    'render_tab_power_curve',
    'render_tab_yaw',
    'render_tab_pitch',
    'render_tab_availability',
    'render_tab_manual'
]
