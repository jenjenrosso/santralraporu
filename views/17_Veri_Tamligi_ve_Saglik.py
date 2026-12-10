"""
views/17_Veri_Tamligi_ve_Saglik.py
Yalnızca yetkili yönetici (Admin / mskaraoglu) tarafından erişilebilen
Veri Tamlığı ve Sistem Sağlık Takip Ekranı.
"""
import pandas as pd
import streamlit as st

from services.data_health_service import build_system_data_health_report
from theme import (
    inject_corporate_css,
    render_metric_card,
    render_page_header,
    render_section_header,
)


def _is_authorized() -> bool:
    user = st.session_state.get("user") or {}
    role = str(user.get("role") or "").strip()
    uname = str(st.session_state.get("username") or user.get("username") or "").strip().lower()
    return uname == "mskaraoglu" or role == "Sistem Yöneticisi"


def render():
    inject_corporate_css()
    if not _is_authorized():
        st.error("⛔ Bu sayfa yalnızca sistem yöneticisi tarafından görüntülenebilir.")
        return

    render_page_header(
        "🩺 Veri Tamlığı ve Sistem Sağlık Takibi",
        "Tüm santrallerin 10 dk SCADA, Event, Open-Meteo, EPİAŞ, Termal, DGA, YAT, Majör Duruş ve ortak sistem verilerinin tek ekrandan izlenmesi",
        "🩺",
    )

    col_sp, col_btn = st.columns([5, 1])
    with col_btn:
        if st.button("🔄 Taramayı Yenile", key="btn_refresh_data_health", width="stretch"):
            if hasattr(build_system_data_health_report, "clear"):
                build_system_data_health_report.clear()
            st.rerun()

    with st.spinner("Tüm santral ve sistem veri kaynakları taranıyor..."):
        report = build_system_data_health_report()

    plant_rows = report.get("plant_rows", [])
    alerts = report.get("alerts", [])
    global_sources = report.get("global_sources", [])
    from utils.role_manager import has_all_plants_access as _h_dh, filter_df_by_authorized_plants as _f_dh, is_plant_authorized as _i_dh
    _dh_see_all = bool(_h_dh())
    if not _dh_see_all:
        plant_rows = [r for r in plant_rows if _i_dh((r or {}).get("Santral"))]

    df_plants = pd.DataFrame(plant_rows)
    df_alerts = pd.DataFrame(alerts) if alerts else pd.DataFrame(columns=["Seviye", "Santral", "Kaynak", "Detay"])
    df_global = pd.DataFrame(global_sources)
    if not _dh_see_all:
        df_plants = _f_dh(df_plants, "Santral")
        df_alerts = _f_dh(df_alerts, "Santral")

    ok_cnt = int((df_plants["Durum"] == "🟢 Tam").sum()) if not df_plants.empty else 0
    crit_cnt = int((df_alerts["Seviye"] == "🔴 Kritik").sum()) if not df_alerts.empty else 0
    warn_cnt = int((df_alerts["Seviye"] == "🟡 Uyarı").sum()) if not df_alerts.empty else 0
    avg_comp = round(float(df_plants["SCADA Doluluk (%)"].mean()), 1) if not df_plants.empty else 0.0

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_metric_card("Sorunsuz Santral", f"{ok_cnt} / {len(df_plants)}", "saha", "green")
    with k2:
        render_metric_card("Ort. SCADA Doluluk", f"%{avg_comp:.1f}", "10 dk slot", "blue")
    with k3:
        render_metric_card("Kritik Veri Uyarısı", f"{crit_cnt}", "adet", "red" if crit_cnt else "green")
    with k4:
        render_metric_card("Dikkat / Eksik Uyarısı", f"{warn_cnt}", "adet", "orange" if warn_cnt else "green")

    # 1. Uyarılar ve Eksik Veri Özeti
    render_section_header("🚨 Eksik Veri ve Tazelik Uyarıları")
    if df_alerts.empty:
        st.success("✅ Tüm santral ve sistem kaynakları tam ve güncel görünüyor.")
    else:
        sev_opts = ["Tümü"] + sorted(df_alerts["Seviye"].unique().tolist())
        sel_sev = st.selectbox("Uyarı Seviyesi Filtresi:", sev_opts, key="dh_sev_filter")
        df_a_view = df_alerts if sel_sev == "Tümü" else df_alerts[df_alerts["Seviye"] == sel_sev]
        st.dataframe(df_a_view, width="stretch", hide_index=True)

    # 2. Santral x Veri Kaynakları Matrisi
    render_section_header("🏭 Santral Bazlı Tüm Veri Kaynakları Matrisi")
    if not df_plants.empty:
        show_cols = [c for c in df_plants.columns if not c.startswith("_")]
        st.dataframe(df_plants[show_cols], width="stretch", hide_index=True)

        missing_plants = [r for r in plant_rows if r.get("Eksik Gün", 0) > 0]
        if missing_plants:
            with st.expander("📅 Eksik SCADA Günleri Detayı (İlk 12 Örnek Tarih)"):
                for r in missing_plants:
                    st.markdown(f"- **{r['Santral']}** ({r['Eksik Gün']} gün eksik): `{', '.join(r.get('_missing_dates', []))}`")

    # 3. Ortak / Sistem Geneli Kaynaklar
    if _dh_see_all:
        render_section_header("🌐 Ortak ve Dış Sistem Veri Kaynakları")
        if not df_global.empty:
            st.dataframe(df_global, width="stretch", hide_index=True)
