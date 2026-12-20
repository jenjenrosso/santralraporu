"""
Varlık ve Ana Veri Merkezi — 1. Envanter Özeti & Veri Sağlığı
"""
import pandas as pd
import streamlit as st

from theme import inject_corporate_css, render_page_header, render_section_header, render_metric_card
from services.master_asset_service import ensure_master_assets_seeded, get_data_health_report
from repositories import master_asset_repo as repo
from utils.role_manager import can_edit_master_assets


def render():
    inject_corporate_css()
    render_page_header(
        "Varlık ve Ana Veri Merkezi",
        "Santraller, türbinler, güç trafoları, açık/kapalı şalt ekipmanları için tek doğruluk kaynağı",
        "🏛️",
    )

    counts = ensure_master_assets_seeded()
    user = st.session_state.get("user", {}) or {}
    can_edit = can_edit_master_assets(user.get("role", ""), username=user.get("username"))
    from utils.role_manager import filter_df_by_authorized_plants, has_all_plants_access, is_plant_authorized
    can_see_all_inv = bool(has_all_plants_access())
    df_p = filter_df_by_authorized_plants(repo.list_plants(), "plant_id")
    df_t = filter_df_by_authorized_plants(repo.list_turbines(), "plant_id")
    df_tr = filter_df_by_authorized_plants(repo.list_transformers(), "plant_id")
    df_sub = filter_df_by_authorized_plants(repo.list_substation_assets(), "plant_id")
    df_per = filter_df_by_authorized_plants(repo.list_personnel(), "plant_id")
    df_a = filter_df_by_authorized_plants(repo.list_assets(), "plant_id")
    n_plants = counts.get("plants", 0) if can_see_all_inv else len(df_p)
    n_turb = counts.get("turbines", 0) if can_see_all_inv else len(df_t)
    n_tr = counts.get("transformers", 0) if can_see_all_inv else len(df_tr)
    n_sub = counts.get("substation_assets", 0) if can_see_all_inv else len(df_sub)
    n_per = counts.get("personnel", 0) if can_see_all_inv else len(df_per)
    n_assets = counts.get("assets", 0) if can_see_all_inv else len(df_a)

    if can_edit:
        st.success("🔓 **Düzenleme Yetkisi Aktif:** Tüm varlık tablolarında kayıt ekleyebilir, güncelleyebilir ve toplu Excel aktarımı yapabilirsiniz.")
    else:
        st.info("🔒 **Salt Okunur Görünüm:** Envanter kayıtlarını inceleyebilirsiniz. Düzenleme yetkisi Sistem Yöneticisi tarafından Admin Panelinden verilebilir.")

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    with c1:
        render_metric_card("Santral / Tesis", f"{n_plants}", "kayıtlı saha", "blue")
    with c2:
        render_metric_card("Türbin Envanteri", f"{n_turb}", "adet türbin", "blue")
    with c3:
        render_metric_card("Güç Trafoları", f"{n_tr}", "ana & tali", "orange")
    with c4:
        render_metric_card("Varlık Ağacı", f"{n_assets}", f"{counts.get('asset_type_templates', 0)} şablon", "green")
    with c5:
        render_metric_card("Şalt Ekipmanları", f"{n_sub}", "CT / VT / Kesici", "purple")
    with c6:
        render_metric_card("Personel Sicili", f"{n_per}", "kayıtlı kişi", "green")

    st.markdown("<div style='margin-top: 18px;'></div>", unsafe_allow_html=True)
    render_section_header("🩺 Ana Veri Sağlığı & Eksik Etiket Denetimi")

    issues = get_data_health_report()
    if not can_see_all_inv:
        issues = [iss for iss in (issues or []) if is_plant_authorized((iss or {}).get("Santral"))]
    if not issues:
        st.success("✅ Tüm ana veri tabloları eksiksiz ve tutarlı görünüyor.")
    else:
        st.warning(f"⚠️ Sistem genelinde tamamlanması önerilen **{len(issues)}** ana veri eksikliği tespit edildi:")
        st.dataframe(pd.DataFrame(issues), width="stretch", hide_index=True)

    st.markdown("<div style='margin-top: 18px;'></div>", unsafe_allow_html=True)
    render_section_header("🏭 Santral Bazlı Varlık Dağılımı")
    if not df_p.empty:
        rows = []
        for _, p in df_p.iterrows():
            pid = p["plant_id"]
            rows.append({
                "Santral": p["display_name"] or pid,
                "Tür": p["plant_type"] or "RES",
                "Kurulu Güç (MW)": p["capacity_mw"] if pd.notna(p["capacity_mw"]) else "-",
                "Türbin": int((df_t["plant_id"] == pid).sum()) if not df_t.empty else 0,
                "Güç Trafosu": int((df_tr["plant_id"] == pid).sum()) if not df_tr.empty else 0,
                "Şalt Ekipmanı": int((df_sub["plant_id"] == pid).sum()) if not df_sub.empty else 0,
                "Personel": int((df_per["plant_id"] == pid).sum()) if not df_per.empty else 0,
            })
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)


if __name__ == "__main__":
    render()
