"""Adim 2+4+5+8: birlesik registry, kolon-esleme onceligi, modul anahtari, dosya slug."""
import pandas as pd


def test_registry_has_all_plants():
    from config.plant_registry import list_plant_ids, list_plants
    ids = list_plant_ids()
    assert len(ids) == 10, ids
    assert "2 - Bandirma WPP" in ids and "9 - Saros WPP" in ids
    by_id = {p["id"]: p for p in list_plants()}
    assert by_id["2 - Bandirma WPP"]["capacity_mw"] == 91.05
    assert by_id["2 - Bandirma WPP"]["scada_format"]["wind_speed_col"] == "WindSpeed_ms"


def test_registry_scada_mapping_defaults():
    from config.plant_registry import get_scada_mapping
    m = get_scada_mapping("9 - Saros WPP")
    assert m["active_power_col"] == "ActivePower_kW"
    m2 = get_scada_mapping("olmayan-santral")
    assert m2["wind_speed_col"] == "WindSpeed_ms"


def test_resolver_prefers_registry_mapping():
    from loaders.column_resolver import resolve_scada_schema
    df = pd.DataFrame({
        "PCTimeStamp": pd.date_range("2024-01-01", periods=3, freq="10min"),
        "WindSpeed_ms": [5.0, 6.0, 7.0],
        "ActivePower_kW": [100.0, 200.0, 300.0],
    })
    s = resolve_scada_schema(df, plant_id="2 - Bandirma WPP")
    assert s.is_valid and s.wind_col == "WindSpeed_ms" and s.power_col == "ActivePower_kW"


def test_resolver_missing_column_names_expected():
    from loaders.column_resolver import resolve_scada_schema
    df = pd.DataFrame({
        "PCTimeStamp": pd.date_range("2024-01-01", periods=3, freq="10min"),
        "BaskaKolon": [1, 2, 3],
    })
    s = resolve_scada_schema(df, plant_id="2 - Bandirma WPP")
    assert not s.is_valid
    assert any("WindSpeed_ms" in w or "ActivePower_kW" in w for w in s.warnings)


def test_company_module_toggle_gates_access(tmp_path, monkeypatch):
    import config.company as C
    from utils import role_manager as RM
    p = tmp_path / "nomod.yaml"
    p.write_text("modules:\n  inventory: false\n", encoding="utf-8")
    monkeypatch.setenv("COMPANY_CONFIG_PATH", str(p))
    C.reload_company_config()
    try:
        assert RM.can_access_module("Sistem Yöneticisi", "inventory") is False
        assert RM.filter_menu_items("Sistem Yöneticisi", "inventory", ["a", "b"]) == []
        assert RM.can_access_module("Sistem Yöneticisi", "turbine") is True
    finally:
        monkeypatch.delenv("COMPANY_CONFIG_PATH", raising=False)
        C.reload_company_config()
    assert RM.can_access_module("Sistem Yöneticisi", "inventory") is True


def test_filename_slug_keeps_isolation():
    from config.plant_registry import plant_filename_slug
    assert plant_filename_slug("A/B:C WPP") == "A_B_C WPP"
    assert plant_filename_slug("2 - Bandirma WPP") == "2 - Bandirma WPP"
