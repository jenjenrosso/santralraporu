"""White-label Adim 1: company.yaml yukleyici + geriye uyumluluk."""
import textwrap


def test_company_defaults_match_current_branding():
    from config.company import get_branding, get_company, get_default_plant, get_module_enabled
    assert get_branding("primary") == "#007BC0"
    assert get_branding("secondary") == "#F47B20"
    assert get_company("logo_path") == "assets/borusan_enbw_logo.jpg"
    assert get_default_plant() == "2 - Bandirma WPP"
    assert get_module_enabled("inventory") is True


def test_company_override(tmp_path, monkeypatch):
    import config.company as C
    p = tmp_path / "x.yaml"
    p.write_text(textwrap.dedent("""\
        company:
          name: "X Enerji"
          app_title: "X Portal"
          sender_email: "a@x.com"
          logo_path: "assets/x.png"
        branding:
          primary: "#111111"
        modules:
          inventory: false
        defaults:
          plant: "Plant A"
    """), encoding="utf-8")
    monkeypatch.setenv("COMPANY_CONFIG_PATH", str(p))
    C.reload_company_config()
    try:
        assert C.get_company("name") == "X Enerji"
        assert C.get_branding("primary") == "#111111"
        # yazilmayan anahtar varsayilana duser
        assert C.get_branding("secondary") == "#F47B20"
        assert C.get_module_enabled("inventory") is False
        assert C.get_default_plant() == "Plant A"
    finally:
        monkeypatch.delenv("COMPANY_CONFIG_PATH", raising=False)
        C.reload_company_config()


def test_constants_follow_company(tmp_path, monkeypatch):
    import importlib
    import config.company as C
    p = tmp_path / "y.yaml"
    p.write_text('branding:\n  primary: "#ABCDEF"\n', encoding="utf-8")
    monkeypatch.setenv("COMPANY_CONFIG_PATH", str(p))
    C.reload_company_config()
    try:
        import config.constants as K
        importlib.reload(K)
        assert K.COLOR_PRIMARY == "#ABCDEF"
    finally:
        monkeypatch.delenv("COMPANY_CONFIG_PATH", raising=False)
        C.reload_company_config()
        importlib.reload(K)
