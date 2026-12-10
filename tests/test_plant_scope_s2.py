"""Paket S2: DGA / Termal / Log / Saglik saha kapsami testleri. data/'ya yazmaz."""
import pandas as pd

from utils import role_manager as rm


def test_s2a_core_token_paren_stripping():
    assert rm._plant_core_token("6 - Kiyikoy WPP (Kirklareli)") == "kiyikoy"
    assert rm._plant_core_token("6 - Kiyikoy WPP (Tekirdag)") == "kiyikoy"
    assert rm._plant_core_token("6 - Kiyikoy WPP") == "kiyikoy"
    assert rm.is_plant_authorized("6 - Kiyikoy WPP (Kirklareli)", "X", "6 - Kiyikoy WPP") is True
    assert rm.is_plant_authorized("6 - Kiyikoy WPP (Tekirdag)", "X", "6 - Kiyikoy WPP") is True
    assert rm.is_plant_authorized("1 - Balabanli WPP", "X", "6 - Kiyikoy WPP") is False
    # "Tümü" asla eslesmez (fail-closed).
    assert rm.is_plant_authorized("Tümü", "X", "6 - Kiyikoy WPP") is False


def test_s2b_epias_and_thermal_scope_filtering():
    # EPİAŞ: Saros teknisyeni yalnizca Saros satirini görür.
    df_epias = pd.DataFrame({
        "Plant_Key": ["9 - Saros WPP", "2 - Bandirma WPP", "9 - Saros WPP", "Aksu"],
        "v": [1, 2, 3, 4],
    })
    out = rm.filter_df_by_authorized_plants(df_epias, "Plant_Key", "İşletme Teknisyeni", "9 - Saros WPP")
    assert out["Plant_Key"].tolist() == ["9 - Saros WPP", "9 - Saros WPP"]
    out_none = rm.filter_df_by_authorized_plants(df_epias, "Plant_Key", "İşletme Teknisyeni", "6 - Kiyikoy WPP")
    assert len(out_none) == 0

    # Termal: thermal_plant_key allowlist mantigi (görünüm kodundakiyle ayni).
    df_master = pd.DataFrame({
        "plant_id": ["9 - Saros WPP", "9 - Saros WPP", "2 - Bandirma WPP"],
        "thermal_plant_key": ["Saros Ana", "Saros Tali", "Bandirma"],
    })
    auth_master = rm.filter_df_by_authorized_plants(df_master, "plant_id", "İşletme Teknisyeni", "9 - Saros WPP")
    allowed = set(auth_master["thermal_plant_key"].tolist())
    assert allowed == {"Saros Ana", "Saros Tali"}
    df_daily = pd.DataFrame({"thermal_key": ["Saros Ana", "Bandirma", "Saros Tali", "Koru"]})
    df_daily_f = df_daily[df_daily["thermal_key"].astype(str).isin(allowed)]
    assert sorted(df_daily_f["thermal_key"].tolist()) == ["Saros Ana", "Saros Tali"]


def test_s2c_dga_transformer_allowlist():
    df_tr = pd.DataFrame({
        "trafo_id": ["t-saros-1", "t-bandirma-1", "t-saros-2"],
        "plant": ["9 - Saros WPP", "2 - Bandirma WPP", "9 - Saros WPP"],
    })
    df_s = pd.DataFrame({
        "trafo_id": ["t-saros-1", "t-bandirma-1", "t-saros-2", "t-orphan"],
        "plant": ["9 - Saros WPP", "2 - Bandirma WPP", "9 - Saros WPP", "9 - Saros WPP"],
    })
    # Görünümdeki mantik: önce trafo envanteri süzülür, sonra numuneler trafo_id allowlist + plant yetkisiyle.
    df_tr_f = rm.filter_df_by_authorized_plants(df_tr, "plant", "İşletme Teknisyeni", "9 - Saros WPP")
    assert set(df_tr_f["trafo_id"].tolist()) == {"t-saros-1", "t-saros-2"}
    auth_tids = set(df_tr_f["trafo_id"].astype(str).tolist())
    keep = df_s["trafo_id"].astype(str).isin(auth_tids)
    keep = keep | df_s["plant"].apply(lambda v: bool(rm.is_plant_authorized(v, "İşletme Teknisyeni", "9 - Saros WPP")))
    df_s_f = df_s[keep]
    assert "t-bandirma-1" not in df_s_f["trafo_id"].tolist()
    assert set(df_s_f["trafo_id"].tolist()) == {"t-saros-1", "t-saros-2", "t-orphan"}


def test_s2d_s2_views_use_ssot_and_fail_closed():
    checks = {
        "views_isletme/6_Epias_Gerceklesen_Uretim.py": [
            "filter_df_by_authorized_plants",
            "has_all_plants_access",
            "disabled=(not can_see_all",
        ],
        "views_isletme/8_DGA_Yag_Analizi.py": [
            "filter_df_by_authorized_plants",
            "is_plant_authorized",
            "_auth_tids",
        ],
        "views/components/dga/portfolio_panel.py": [
            "filter_df_by_authorized_plants",
            "has_all_plants_access",
            "_port_see_all",
        ],
        "views/components/dga/health_dashboard.py": [
            "filter_df_by_authorized_plants",
        ],
        "views_isletme/9_Trafo_Termal_Izleme.py": [
            "filter_df_by_authorized_plants",
            "allowed_tkeys",
            "can_see_all",
        ],
        "views/components/thermal/integrated_panel.py": [
            "filter_df_by_authorized_plants",
        ],
        "views/8_Degisiklik_Loglari.py": [
            "filter_df_by_authorized_plants",
            "_dl_see_all",
        ],
        "views/17_Veri_Tamligi_ve_Saglik.py": [
            "filter_df_by_authorized_plants",
            "_dh_see_all",
        ],
    }
    for path, needles in checks.items():
        src = open(path, encoding="utf-8").read()
        for n in needles:
            assert n in src, f"{path}: {n!r} bulunamadi"
    # Fail-closed: yetki importu basarisizken tüm sahalari açan yedek dal olmamali.
    for path in checks:
        src = open(path, encoding="utf-8").read()
        assert "can_see_all = True" not in src, f"{path}: fail-open yedegi"
        assert "_dl_see_all = True" not in src, f"{path}: fail-open yedegi"
        assert "_dh_see_all = True" not in src, f"{path}: fail-open yedegi"


def test_s2e_assets_views_use_ssot_and_fail_closed():
    checks = {
        "views_assets/1_Envanter_Ozeti.py": [
            "filter_df_by_authorized_plants",
            "is_plant_authorized",
            "has_all_plants_access",
        ],
        "views_assets/2_Santral_ve_Turbinler.py": [
            "filter_df_by_authorized_plants",
            "is_plant_authorized",
            "has_all_plants_access",
        ],
        "views_assets/3_Trafo_ve_Salt_Ekipmanlari.py": [
            "filter_df_by_authorized_plants",
            "is_plant_authorized",
            "has_all_plants_access",
        ],
        "views_assets/4_Personel_Sicili.py": [
            "filter_df_by_authorized_plants",
            "is_plant_authorized",
            "has_all_plants_access",
        ],
        "views_assets/6_Varlik_Agaci_ve_Alt_Ekipmanlar.py": [
            "filter_df_by_authorized_plants",
            "is_plant_authorized",
            "has_all_plants_access",
        ],
    }
    for path, needles in checks.items():
        src = open(path, encoding="utf-8").read()
        for n in needles:
            assert n in src, f"{path}: {n!r} bulunamadi"
    for path in checks:
        src = open(path, encoding="utf-8").read()
        assert "can_see_all = True" not in src, f"{path}: fail-open yedegi"
        assert "can_see_all_inv = True" not in src, f"{path}: fail-open yedegi"
