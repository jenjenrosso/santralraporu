"""PAKET 5 kilitleri: RAM cap, Scattergl, tarih sınırları, navigasyon sözleşmesi.

Headless + izole; `data/` dizinine dokunulmaz, view import edilmez
(kaynak-sözleşme testleri).
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _src(*parts):
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def test_scatter_caps_and_webgl():
    yaw = _src("views", "components", "tab_yaw.py")
    assert "_SCAT_CAP" not in yaw or "2000" in yaw
    assert "go.Scattergl" in yaw
    assert "@st.cache_data" in yaw
    fp = _src("views", "components", "fault_notification", "tab_power_curve.py")
    assert "_SCAT_MAX_FP = 2000" in fp
    assert "_df_scat" in fp
    pc = _src("views", "components", "tab_power_curve.py")
    assert "go.Scattergl" in pc
    ba = _src("views", "components", "tab_before_after_pc.py")
    assert "_SCAT_CAP = 1500" in ba
    assert "go.Scattergl" in ba
    an = _src("views_analysis", "wind_tabs", "tab_anemometer.py")
    assert "_TS_MAX = 2000" in an
    assert "_sensor_pivot_cached" in an
    tm = _src("views_dashboard", "1_Turbine_Monthly.py")
    assert "max(1, len(_s) // 2000)" in tm


def test_boundary_half_open():
    import re as _re
    for rel in [
        ("views", "components", "fault_notification", "tab_power_curve.py"),
        ("views", "components", "fault_notification", "tab_availability.py"),
        ("views", "components", "fault_notification", "tab_yaw.py"),
        ("views", "components", "fault_notification", "tab_pitch.py"),
        ("views", "15_Ruzgar_Senaryosu_Deneysel.py"),
    ]:
        src = _src(*rel)
        _s = src.replace("'", '"')
        assert not _re.search(r"<= *pd\.Timestamp\(.+?\) *\+ *pd\.Timedelta\(days=1\)", _s), rel
        assert _re.search(r"< *pd\.Timestamp\(.+?\) *\+ *pd\.Timedelta\(days=1\)", _s) or \
            ', "<", pd.Timestamp(end_date) + pd.Timedelta(days=1)' in _s, rel


def test_navigation_contracts():
    grid = _src("views_analysis", "filo_tabs", "tab_power_grid.py")
    assert '"🔲 Power Curve Analizi"' in grid
    assert "Karşılaştırmalı Power Curve Analizi" not in grid
    kpi = _src("views", "yonetici_ozeti", "kpi_and_context.py")
    assert "_pending_global_date_range" in kpi
    assert "st.session_state['global_date_picker_widget'] = " not in kpi
    yat = _src("views", "16_YAT_Talimat_Kayiplari.py")
    assert "global_date_picker" in yat
