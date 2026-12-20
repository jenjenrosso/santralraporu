"""Paket S1: Saha Kapsami (Plant Scope SSOT) testleri.

Kapsam disi alanlara dokunulmaz; data/'ya yazilmaz (tmp_path / bellek ici).
"""
import pandas as pd

from utils import role_manager as rm


def _tech_saros():
    return "İşletme Teknisyeni", "9 - Saros WPP"


def test_saros_technician_cannot_access_other_plants():
    role, plant = _tech_saros()
    assert rm.has_all_plants_access(role, plant) is False
    assert rm.is_plant_authorized("9 - Saros WPP", role, plant) is True
    assert rm.is_plant_authorized("Saros", role, plant) is True
    assert rm.is_plant_authorized("2 - Bandirma WPP", role, plant) is False
    assert rm.is_plant_authorized("", role, plant) is False
    assert rm.is_plant_authorized("Tümü", role, plant) is False
    assert rm.is_plant_authorized("Tüm Santraller", role, plant) is False


def test_has_all_plants_access_reads_session_when_no_args():
    import streamlit as st
    from unittest import mock

    tech = {"user": {"role": "İşletme Teknisyeni", "plant": "9 - Saros WPP"}}
    with mock.patch.object(st, "session_state", dict(tech)):
        assert rm.has_all_plants_access() is False
        assert rm.is_plant_authorized("9 - Saros WPP") is True
        assert rm.is_plant_authorized("2 - Bandirma WPP") is False
    adm = {"user": {"role": "Sistem Yöneticisi", "plant": "9 - Saros WPP"}}
    with mock.patch.object(st, "session_state", dict(adm)):
        assert rm.has_all_plants_access() is True


def test_plant_manager_is_restricted_to_assigned_plant():
    assert rm.has_all_plants_access("Santral Yöneticisi", "9 - Saros WPP") is False
    assert rm.is_plant_authorized("10 - Pelit WPP", "Santral Yöneticisi", "9 - Saros WPP") is False
    assert rm.is_plant_authorized("Saros", "Santral Yöneticisi", "9 - Saros WPP") is True


def test_upper_management_and_admin_have_all_plants_access():
    assert rm.has_all_plants_access("Sistem Yöneticisi", "9 - Saros WPP") is True
    assert rm.has_all_plants_access("Santraller İşletme Müdürü", "9 - Saros WPP") is True
    assert rm.has_all_plants_access("Santraller İşletme Müdürü", "") is True
    assert rm.has_all_plants_access("Enerji Santralleri Genel Müdür Yardımcısı", "X") is True


def test_multi_plant_comma_separated_user():
    up = "9 - Saros WPP, 10 - Pelit WPP"
    assert rm.has_all_plants_access("İşletme Teknisyeni", up) is False
    assert rm.is_plant_authorized("9 - Saros WPP", "İşletme Teknisyeni", up) is True
    assert rm.is_plant_authorized("10 - Pelit WPP", "İşletme Teknisyeni", up) is True
    assert rm.is_plant_authorized("2 - Bandirma WPP", "İşletme Teknisyeni", up) is False
    assert rm.filter_authorized_plants(
        ["9 - Saros WPP", "10 - Pelit WPP", "2 - Bandirma WPP"],
        "İşletme Teknisyeni", up,
    ) == ["9 - Saros WPP", "10 - Pelit WPP"]


def test_filter_df_by_authorized_plants_fail_closed():
    df = pd.DataFrame({
        "plant_id": ["9 - Saros WPP", "9 - Saros WPP", "2 - Bandirma WPP", "10 - Pelit WPP"],
        "v": [1, 2, 3, 4],
    })
    out = rm.filter_df_by_authorized_plants(df, "plant_id", "İşletme Teknisyeni", "9 - Saros WPP")
    assert out["plant_id"].tolist() == ["9 - Saros WPP", "9 - Saros WPP"]
    # Kapsam disi saha -> sifir satir (asla tum tablo acilmaz).
    out2 = rm.filter_df_by_authorized_plants(df, "plant_id", "İşletme Teknisyeni", "1 - Balabanli WPP")
    assert len(out2) == 0
    # Tumu yetkili -> aynen.
    out3 = rm.filter_df_by_authorized_plants(df, "plant_id", "Sistem Yöneticisi", "")
    assert len(out3) == 4
    # Kolon yoksa: kisitli kullanici bos cerceve alir (fail-closed); tum-saha yetkilisi aynen alir.
    out_col = rm.filter_df_by_authorized_plants(df, "yok", "X", "Y")
    assert out_col.empty and list(out_col.columns) == list(df.columns)
    assert rm.filter_df_by_authorized_plants(df, "yok", "Sistem Yöneticisi", "") is df
    assert rm.filter_df_by_authorized_plants(pd.DataFrame(), "plant_id", "X", "Y").empty


def test_core_token_matching_handles_short_and_full_names():
    assert rm._plant_core_token("9 - Saros WPP") == "saros"
    assert rm._plant_core_token("Saros WPP") == "saros"
    assert rm._plant_core_token("Saros RES") == "saros"
    assert rm._plant_core_token("Saros") == "saros"
    assert rm._plant_core_token("2 - Bandirma WPP") == "bandirma"
    assert rm.is_plant_authorized("1 - Balabanli WPP", "İşletme Teknisyeni", "9 - Saros WPP") is False


def test_get_session_user_scope_shape():
    has_all, plants = rm.get_session_user_scope("İşletme Teknisyeni", "9 - Saros WPP")
    assert has_all is False
    assert plants == ["9 - Saros WPP"]
    has_all2, _ = rm.get_session_user_scope("Sistem Yöneticisi", "")
    assert has_all2 is True


def test_s1_views_use_ssot_plant_scope():
    import re

    checks = {
        "views_isletme/10_Major_Durus_Listesi.py": [
            "filter_authorized_plants",
            "filter_df_by_authorized_plants",
            "is_plant_authorized",
            "can_see_all = has_all_plants_access()",
        ],
        "views/components/major_downtime_charts.py": [
            "filter_df_by_authorized_plants",
            "has_all_plants_access",
        ],
        "views/components/major_downtime_edit_tab.py": [
            "is_plant_authorized",
            "can_see_all",
            "filter_authorized_plants",
        ],
        "views_isletme/11_Salt_Ariza_Bakim.py": [
            "filter_df_by_authorized_plants",
            "is_plant_authorized",
        ],
        "views/14_Aksiyon_ve_Bildirim_Takibi.py": [
            "can_see_all",
            "is_plant_authorized",
        ],
        "views_isletme/4_Periyodik_Termin_Takibi.py": [
            "has_all_plants_access(user_role, user_plant)",
            "filter_authorized_plants",
        ],
        "views_isletme/2_Yetkinlik_ve_Egitimler.py": [
            "filter_df_by_authorized_plants",
            "is_plant_authorized",
        ],
    }
    for path, needles in checks.items():
        src = open(path, encoding="utf-8").read()
        for n in needles:
            assert n in src, f"{path}: {n!r} bulunamadi"
    per = open("views_isletme/4_Periyodik_Termin_Takibi.py", encoding="utf-8").read()
    assert '"müdür" in user_role.lower()' not in per
    assert '"yönetici" in user_role.lower()' not in per and "'yönetici' in user_role.lower()" not in per
