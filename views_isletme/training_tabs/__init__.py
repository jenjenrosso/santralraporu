"""
Training Tabs Package (Yetkinlik ve Eğitim Modülü Modüler Sekmeleri)
"""
from views_isletme.training_tabs.tab_certificates import render_cert_tab
from views_isletme.training_tabs.tab_plans import render_plan_tab

__all__ = [
    "render_cert_tab",
    "render_plan_tab"
]
