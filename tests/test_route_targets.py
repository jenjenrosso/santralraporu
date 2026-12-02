"""
Faz 2 kilit testleri: navigasyon çözümleyici + tarih tek-kaynak.
Saf modüller (Streamlit yok), hızlı çalışır.
"""
from pathlib import Path

from navigation.route_targets import (
    TURBINE_VIEW_MAP,
    OPERATIONS_VIEW_MAP,
    FORECAST_VIEW_MAP,
    ANALYSIS_VIEW_MAP,
    ASSETS_VIEW_MAP,
    resolve_view,
    resolve_nav_target,
)
from utils.date_filter_store import (
    PRESET_KEYS_WIDGET,
    PRESET_KEYS_MIRROR,
    set_global_range,
    apply_custom_range,
)


def test_view_maps_point_to_existing_files():
    """Haritadaki tüm view dosyaları diskte olmalı (ölü route yasak)."""
    root = Path(__file__).resolve().parent.parent
    for name, mp in [
        ("turbine", TURBINE_VIEW_MAP),
        ("operations", OPERATIONS_VIEW_MAP),
        ("forecast", FORECAST_VIEW_MAP),
        ("analysis", ANALYSIS_VIEW_MAP),
        ("assets", ASSETS_VIEW_MAP),
    ]:
        assert mp, f"{name} haritası boş"
        for label, path in mp.items():
            assert (root / path).exists(), f"{name}: '{label}' -> {path} diskte yok"


def test_sidebar_menu_labels_covered():
    """Sidebar menü etiketleri haritalarda exact bulunmalı."""
    import re
    sidebar = (Path(__file__).resolve().parent.parent / "navigation" / "sidebar.py").read_text(encoding="utf-8")
    for label in OPERATIONS_VIEW_MAP:
        assert label in sidebar, f"operations etiketi sidebar'da yok: {label}"
    for label in FORECAST_VIEW_MAP:
        assert label in sidebar, f"forecast etiketi sidebar'da yok: {label}"
    for label in ASSETS_VIEW_MAP:
        assert label in sidebar, f"assets etiketi sidebar'da yok: {label}"


def test_resolve_view_exact_only():
    assert resolve_view(TURBINE_VIEW_MAP, "Otomatik Raporlama") == "views/7_Otomatik_Raporlama.py"
    assert resolve_view(OPERATIONS_VIEW_MAP, "Sistem ve Bağlantı İzleme") is None
    assert resolve_view(FORECAST_VIEW_MAP, "Buzlanma") is None
    assert resolve_view(TURBINE_VIEW_MAP, "Yetkisiz") is None
    assert resolve_view(TURBINE_VIEW_MAP, None) is None
    assert resolve_view(TURBINE_VIEW_MAP, "") is None


def test_resolve_nav_target_contract():
    items = ["📈 Performans ve Güç Eğrisi", "💨 Rüzgar Analizi", "💨 Rüzgar Gülü"]
    assert resolve_nav_target("💨 Rüzgar Analizi", items) == "💨 Rüzgar Analizi"
    assert resolve_nav_target("Rüzgar", items) is None
    assert resolve_nav_target("Performans", items) == "📈 Performans ve Güç Eğrisi"
    assert resolve_nav_target("Yok", items) is None
    assert resolve_nav_target(None, items) is None
    assert resolve_nav_target("Rüzgar", []) is None


def test_set_global_range_writes_all_keys():
    session = {}
    set_global_range(session, "2026-01-01", "2026-01-31", "30d")
    assert session["active_filter_mode"] == "30d"
    assert session["global_date_picker"] == ("2026-01-01", "2026-01-31")
    for k in PRESET_KEYS_WIDGET + PRESET_KEYS_MIRROR:
        assert session[k] == ("2026-01-01", "2026-01-31"), k
    assert session["global_start_date"] == "2026-01-01"
    assert session["global_end_date"] == "2026-01-31"


def test_apply_custom_range_contract():
    session = {"global_date_picker": ("2026-01-01", "2026-01-31")}
    presets = [("2026-01-01", "2026-01-31")]
    # Aynı seçim: yazma yok, rerun yok
    assert apply_custom_range(session, ("2026-01-01", "2026-01-31"), presets) is False
    # Preset-dışı seçim: yazar + custom modu + rerun işareti
    assert apply_custom_range(session, ("2026-02-01", "2026-02-10"), presets) is True
    assert session["active_filter_mode"] == "custom"
    assert session["global_start_date"] == "2026-02-01"
    assert session["pc_page_date_picker_widget"] == ("2026-02-01", "2026-02-10")
    for k in PRESET_KEYS_MIRROR:
        assert session[k] == ("2026-02-01", "2026-02-10"), k
    # Preset'e denk seçim: mod alanına dokunulmaz (eski davranışla aynı)
    assert apply_custom_range(session, ("2026-01-01", "2026-01-31"), presets) is True
    assert session["active_filter_mode"] == "custom"
    # Tek eleman: yazma yok
    assert apply_custom_range(session, ("2026-02-01",), presets) is False
