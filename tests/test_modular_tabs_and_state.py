"""
Tests for Modular Wind and Training Tabs, and State Keys Configuration
"""
import pytest
import pandas as pd
import numpy as np
from config.state_keys import state_keys


def test_state_keys_constants():
    """Verify state keys dataclass provides consistent session keys."""
    assert state_keys.DF_SCADA == "df_scada"
    assert state_keys.SELECTED_PLANT == "selected_plant"
    assert state_keys.USE_CURTAILMENT_FILTER == "use_curtailment_filter"
    assert state_keys.TURBINE_METADATA == "turbine_metadata"
    assert state_keys.GLOBAL_START_DATE == "global_start_date"
    assert state_keys.GLOBAL_END_DATE == "global_end_date"
    assert state_keys.USERNAME == "username"
    assert state_keys.USER_ROLE == "user_role"


def test_wind_tabs_imports():
    """Verify all wind analysis sub-tabs can be imported cleanly."""
    from views_analysis.wind_tabs import (
        render_rose_tab,
        render_anemometer_tab,
        render_sector_matrix_tab,
        render_rca_diagnostic_tab,
        render_wake_map_tab
    )
    assert callable(render_rose_tab)
    assert callable(render_anemometer_tab)
    assert callable(render_sector_matrix_tab)
    assert callable(render_rca_diagnostic_tab)
    assert callable(render_wake_map_tab)


def test_filo_tabs_imports():
    """Verify all filo grid sub-tabs can be imported cleanly."""
    from views_analysis.filo_tabs import (
        render_power_grid,
        render_pitch_grid,
        render_radar_grid,
        render_wake_grid
    )
    assert callable(render_power_grid)
    assert callable(render_pitch_grid)
    assert callable(render_radar_grid)
    assert callable(render_wake_grid)


def test_training_tabs_imports():
    """Verify all training sub-tabs can be imported cleanly."""
    from views_isletme.training_tabs import (
        render_cert_tab,
        render_plan_tab
    )
    from views_isletme.training_tabs.mail_helper import dispatch_training_email
    assert callable(render_cert_tab)
    assert callable(render_plan_tab)
    assert callable(dispatch_training_email)


def test_sidebar_radios_all_have_explicit_keys():
    """Every st.radio in navigation/sidebar.py must carry an explicit key.

    Anahtarsız radio, menü listesi değişince seçimi sıfırlar (bulgu: İŞLETME
    MENÜSÜ). Faz 0 kilidi: yeni anahtarsız radio eklenemez.
    """
    import re
    from pathlib import Path
    sidebar = Path(__file__).resolve().parent.parent / "navigation" / "sidebar.py"
    text = sidebar.read_text(encoding="utf-8")
    keyless = []
    for i, line in enumerate(text.splitlines(), start=1):
        if "st.radio(" in line:
            block = "\n".join(text.splitlines()[i - 1:i + 3])
            if "key=" not in block:
                keyless.append(i)
    assert not keyless, f"keyless st.radio at sidebar.py lines: {keyless}"


def test_nav_target_matching_contract():
    """Nav hedef çözümleme sözleşmesi: önce exact, sonra tek-aday substring.

    Mevcut durum mührü: turbine tarafı exact-in-list, analysis tarafı
    lower-substring. Faz 2'de tek resolve_nav_target() altında birleşecek;
    bu test birleşme sonrası davranışı kilitler:
    - exact eşleşme her zaman kazanır
    - çok-aday substring None döner (hub'a düşer)
    """
    def resolve(target, items):
        for it in items:
            if target == it:
                return it
        cands = [it for it in items if target.lower() in it.lower()]
        return cands[0] if len(cands) == 1 else None

    items = ["📈 Performans ve Güç Eğrisi", "💨 Rüzgar Analizi", "💨 Rüzgar Gülü"]
    assert resolve("💨 Rüzgar Analizi", items) == "💨 Rüzgar Analizi"
    assert resolve("Rüzgar", items) is None
    assert resolve("Performans", items) == "📈 Performans ve Güç Eğrisi"
    assert resolve("Olmayan Sayfa", items) is None
