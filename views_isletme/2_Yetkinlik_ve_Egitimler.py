"""
Yetkinlik ve Eğitim Yönetimi Modülü
Refactored into clean modular architecture using views_isletme.training_tabs
"""
import streamlit as st
import pandas as pd
import datetime

from theme import inject_corporate_css, render_horizontal_tabs
from services.training_service import (
    load_certificates,
    load_training_plans,
    determine_cert_status,
)
from views_isletme.training_tabs import render_cert_tab, render_plan_tab
from navigation.sidebar import render_page_header_with_plant


def render(*args, **kwargs) -> None:
    """Main rendering entrypoint for Competency & Training Management view."""
    inject_corporate_css()
    render_page_header_with_plant(
        "Yetkinlik ve Eğitim Yönetimi [Test Aşamasında]",
        "Saha personeli GWO, EKAT, Elektrik ve İSG sertifikalarının geçerlilik, planlama ve yenileme takibi (Örnek Şablon Veritabanı)",
        "🎓",
    )

    cert_data = load_certificates()
    plan_data = load_training_plans()

    try:
        from utils.role_manager import filter_df_by_authorized_plants as _fdf_tr, is_plant_authorized as _ipa_tr
        plan_data = [p for p in (plan_data or []) if isinstance(p, dict) and _ipa_tr(p.get("saha"))]
    except Exception:
        pass

    planned_keys = set()
    for p in plan_data:
        if p.get("durum") == "📅 Planlandı":
            key = (p.get("personel", "").strip().lower(), p.get("egitim_adi", "").strip().lower())
            planned_keys.add(key)

    if cert_data:
        try:
            from config.plant_registry import get_default_plant_id as _dpid3
            _dp3 = _dpid3()
        except Exception:
            _dp3 = ""
        df_certs = pd.DataFrame(cert_data)
        if "saha" not in df_certs.columns:
            df_certs["saha"] = _dp3
        df_certs["saha"] = df_certs["saha"].fillna(_dp3)

        today = datetime.date.today()
        df_certs["baslangic_dt"] = pd.to_datetime(df_certs["baslangic_tarihi"], errors="coerce")
        df_certs["bitis_dt"] = pd.to_datetime(df_certs["bitis_tarihi"], errors="coerce")
        df_certs["kalan_gun"] = (df_certs["bitis_dt"].dt.date - today).apply(lambda d: d.days if pd.notna(d) else 0)
        df_certs["durum"] = df_certs["kalan_gun"].apply(determine_cert_status)

        def check_is_planned(row):
            k = (str(row["personel"]).strip().lower(), str(row["egitim_adi"]).strip().lower())
            return k in planned_keys or row.get("planlandi", False) is True

        df_certs["planlandi"] = df_certs.apply(check_is_planned, axis=1)
    else:
        df_certs = pd.DataFrame()

    try:
        from utils.role_manager import filter_df_by_authorized_plants as _fdf_tr2
        df_certs = _fdf_tr2(df_certs, "saha")
    except Exception:
        pass

    yetkinlik_tab_options = [
        "📋 Personel Yetkinlik & Sertifika Takibi",
        "📅 Eğitim & Yenileme Planlama Takvimi (1 Hafta Kala Hatırlatma)",
    ]
    active_yetkinlik_tab = render_horizontal_tabs(
        yetkinlik_tab_options,
        key="yetkinlik_active_tab",
    )
    st.markdown("<div style='margin-bottom: 16px;'></div>", unsafe_allow_html=True)

    if active_yetkinlik_tab == yetkinlik_tab_options[0]:
        render_cert_tab(df_certs, cert_data, plan_data)
    elif active_yetkinlik_tab == yetkinlik_tab_options[1]:
        render_plan_tab(df_certs, cert_data, plan_data)


if __name__ == "__main__":
    render()
