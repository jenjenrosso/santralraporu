"""EPİAŞ etiket dürüstlüğü + İleri Mühendislik owner kapısı regresyon testleri. data/'ya yazmaz."""
from pathlib import Path

from utils.role_manager import is_owner_user

REPO = Path(__file__).resolve().parent.parent


def test_epias_page_has_no_demo_label():
    src = (REPO / "views_isletme" / "6_Epias_Gerceklesen_Uretim.py").read_text(encoding="utf-8")
    assert "Demo Verisi" not in src
    assert "demo gösterim" not in src
    assert "EPİAŞ Şeffaflık Verisi (Saatlik)" in src


def test_engineering_panel_is_owner_gated_with_defaults_outside():
    src = (REPO / "navigation" / "sidebar_data_and_filters.py").read_text(encoding="utf-8")
    assert "from utils.role_manager import is_owner_user" in src
    assert "mskaraoglu" not in src
    exp_idx = src.index("İleri Mühendislik & Normalizasyon")
    gate_idx = src.index("is_owner_user")
    assert gate_idx < exp_idx
    for needle in [
        "st.session_state.setdefault('use_curtailment_filter', True)",
        "st.session_state.setdefault('global_show_scatter', False)",
        "st.session_state.setdefault('show_scatter_plots', False)",
        "load_turbine_metadata()",
    ]:
        assert needle in src, needle
        assert src.index(needle) < exp_idx, needle


def test_is_owner_user_only_true_for_owner():
    assert is_owner_user("mskaraoglu") is True
    assert is_owner_user("MSKARAOGLU") is True
    assert is_owner_user("sistemyoneticisi") is False
    assert is_owner_user("santral.muduru") is False
    assert is_owner_user("teknisyen1") is False
    assert is_owner_user("") is False
