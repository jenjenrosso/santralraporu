"""
Varlık ve Ana Veri Merkezi — 2. Santraller & Türbin Envanteri
"""
import pandas as pd
import streamlit as st

from theme import inject_corporate_css, render_page_header
from services.master_asset_service import ensure_master_assets_seeded
from repositories import master_asset_repo as repo
from utils.role_manager import can_edit_master_assets
from audit_logger import log_activity


def render():
    inject_corporate_css()
    render_page_header(
        "Santraller & Türbin Envanteri",
        "Santral kurulu güç, koordinat, rakım bilgileri ve türbin marka, model, seri no, güç eğrisi (PC) kayıtları",
        "🏭",
    )

    ensure_master_assets_seeded()
    user = st.session_state.get("user", {}) or {}
    username = user.get("username", "sistem")
    can_edit = can_edit_master_assets(user.get("role", ""), username=username)
    from utils.role_manager import filter_df_by_authorized_plants, has_all_plants_access, is_plant_authorized
    can_see_all = bool(has_all_plants_access())

    from theme import render_horizontal_tabs as _svt_htabs
    _svt_tab_labels = ["🏭 Santral & Tesis Sicili", "🌀 Türbin Envanteri"]
    _active_svt_tab = _svt_htabs(_svt_tab_labels, key="assets_plants_turbs_tab")
    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    # ------------------------------------------------------------------
    # TAB 1: SANTRALLER
    # ------------------------------------------------------------------
    if _active_svt_tab == _svt_tab_labels[0]:
        df_p = filter_df_by_authorized_plants(repo.list_plants(), "plant_id")
        p_list = df_p["plant_id"].tolist() if not df_p.empty else []
        if not can_see_all and not p_list:
            st.warning("Yetkili olduğunuz santral bulunamadı.")
        st.dataframe(df_p, width="stretch", hide_index=True)

        if can_edit and p_list:
            with st.expander("➕ Santral Ekle / Güncelle", expanded=False):
                existing_ids = (["+ Yeni Santral"] + p_list) if can_see_all else p_list
                sel_pid = st.selectbox("Düzenlenecek Santral:", existing_ids, key="ma_sel_plant")
                cur = {}
                if sel_pid != "+ Yeni Santral" and not df_p.empty:
                    cur = df_p[df_p["plant_id"] == sel_pid].iloc[0].to_dict()

                with st.form("ma_plant_form"):
                    c1, c2, c3 = st.columns(3)
                    plant_id = c1.text_input("Santral ID *", value=str(cur.get("plant_id") or ""), disabled=(sel_pid != "+ Yeni Santral"))
                    display_name = c2.text_input("Görünen Ad *", value=str(cur.get("display_name") or ""))
                    ptypes = ["RES", "HES", "GES", "Hibrit (RES+GES)"]
                    cur_pt = str(cur.get("plant_type") or "RES")
                    plant_type = c3.selectbox("Santral Tipi", ptypes, index=ptypes.index(cur_pt) if cur_pt in ptypes else 0)

                    c4, c5, c6 = st.columns(3)
                    capacity_mw = c4.number_input("Kurulu Güç (MW)", min_value=0.0, value=float(cur["capacity_mw"]) if pd.notna(cur.get("capacity_mw")) else 0.0, step=0.5)
                    province = c5.text_input("İl / Bölge", value=str(cur.get("province") or ""))
                    altitude_m = c6.number_input("Ortalama Rakım (m)", min_value=0.0, value=float(cur["altitude_m"]) if pd.notna(cur.get("altitude_m")) else 0.0, step=10.0)

                    c7, c8, c9 = st.columns(3)
                    epias_id = c7.text_input("EPİAŞ Santral ID", value=str(cur.get("epias_id") or ""))
                    comm_date = c8.text_input("İşletmeye Alma Tarihi", value=str(cur.get("commissioning_date") or ""), placeholder="YYYY-AA-GG")
                    notes = c9.text_input("Notlar", value=str(cur.get("notes") or ""))

                    if st.form_submit_button("💾 Santral Kaydını Kaydet", type="primary", width="stretch"):
                        _target_pid = sel_pid if sel_pid != "+ Yeni Santral" else plant_id
                        if not is_plant_authorized(_target_pid):
                            st.error("Bu santral için kayıt yetkiniz yok.")
                        else:
                            try:
                                pid_saved = repo.upsert_plant({
                                    "plant_id": _target_pid,
                                    "display_name": display_name,
                                    "plant_type": plant_type,
                                    "capacity_mw": capacity_mw if capacity_mw > 0 else None,
                                    "province": province,
                                    "altitude_m": altitude_m if altitude_m > 0 else None,
                                    "epias_id": epias_id,
                                    "commissioning_date": comm_date,
                                    "notes": notes,
                                }, username=username)
                                log_activity("Varlık ve Ana Veri Merkezi", "Santraller", "Santral Sicili", "✏️ Kayıt Güncelleme", f"Santral kaydedildi: {pid_saved}", saha=pid_saved)
                                st.success(f"✅ `{pid_saved}` kaydedildi.")
                                st.rerun()
                            except Exception as exc:
                                st.error(f"❌ Kayıt hatası: {exc}")

    # ------------------------------------------------------------------
    # TAB 2: TÜRBİNLER
    # ------------------------------------------------------------------
    elif _active_svt_tab == _svt_tab_labels[1]:
        df_p = filter_df_by_authorized_plants(repo.list_plants(), "plant_id")
        p_list = df_p["plant_id"].tolist() if not df_p.empty else []
        plant_opts = (["Tümü"] + p_list) if can_see_all else p_list
        if not plant_opts:
            st.warning("Yetkili olduğunuz santral bulunamadı.")
            return
        f_col1, f_col2 = st.columns([2, 2])
        with f_col1:
            sel_filter_p = st.selectbox("Santral Filtresi:", plant_opts, key="ma_turb_filter_p", disabled=(not can_see_all and len(plant_opts) <= 1))
        df_tb = filter_df_by_authorized_plants(repo.list_turbines(None if (can_see_all and sel_filter_p == "Tümü") else sel_filter_p), "plant_id")
        with f_col2:
            q_tb = st.text_input("Türbin / Model / OEM Ara:", placeholder="WTG01, Vestas, V112...", key="ma_turb_q")
        if q_tb and not df_tb.empty:
            ql = q_tb.strip().lower()
            df_tb = df_tb[
                df_tb["turbine_code"].astype(str).str.lower().str.contains(ql, na=False)
                | df_tb["oem"].astype(str).str.lower().str.contains(ql, na=False)
                | df_tb["model"].astype(str).str.lower().str.contains(ql, na=False)
                | df_tb["serial_no"].astype(str).str.lower().str.contains(ql, na=False)
            ]

        st.caption(f"Listelenen türbin sayısı: **{len(df_tb)}**")
        st.dataframe(df_tb.drop(columns=["turbine_uid"], errors="ignore"), width="stretch", hide_index=True)

        if can_edit:
            with st.expander("➕ Türbin Ekle / Güncelle", expanded=False):
                with st.form("ma_turbine_form"):
                    oem_opts = repo.get_lookup_options("Türbin Markaları", fallback=["Vestas", "Nordex", "Gamesa", "GE", "Siemens", "Diğer"])
                    model_opts = repo.get_lookup_options("Türbin Modelleri", fallback=[])
                    c1, c2, c3 = st.columns(3)
                    t_plant = c1.selectbox("Santral *", p_list if p_list else [""], disabled=(not can_see_all and len(p_list) <= 1))
                    t_code = c2.text_input("Türbin Kodu *", placeholder="Örn: WTG01")
                    t_oem = c3.selectbox("Üretici (OEM)", oem_opts)

                    c4, c5, c6 = st.columns(3)
                    t_model = c4.selectbox("Model", [""] + model_opts) if model_opts else c4.text_input("Model", placeholder="Örn: V112-3.45MW")
                    t_serial = c5.text_input("Seri No", placeholder="Örn: 53197363")
                    t_pc = c6.text_input("Güç Eğrisi (PC)", placeholder="Örn: PC21")

                    c7, c8, c9, c10 = st.columns(4)
                    t_kw = c7.number_input("Anma Gücü (kW)", min_value=0.0, value=3450.0, step=50.0)
                    t_hub = c8.number_input("Hub Yüksekliği (m)", min_value=0.0, value=84.0, step=1.0)
                    t_rot = c9.number_input("Rotor Çapı (m)", min_value=0.0, value=112.0, step=1.0)
                    t_alt = c10.number_input("Toplam Rakım (m)", min_value=0.0, value=500.0, step=5.0)

                    t_notes = st.text_input("Notlar", placeholder="Opsiyonel saha/revizyon notu...")
                    if st.form_submit_button("💾 Türbin Kaydını Kaydet", type="primary", width="stretch"):
                        if not is_plant_authorized(t_plant):
                            st.error("Bu santral için kayıt yetkiniz yok.")
                        else:
                            try:
                                repo.upsert_turbine({
                                    "plant_id": t_plant,
                                    "turbine_code": t_code,
                                    "oem": t_oem,
                                    "model": t_model,
                                    "serial_no": t_serial,
                                    "rated_kw": t_kw if t_kw > 0 else None,
                                    "hub_height_m": t_hub if t_hub > 0 else None,
                                    "rotor_diameter_m": t_rot if t_rot > 0 else None,
                                    "total_altitude_m": t_alt if t_alt > 0 else None,
                                    "pc_curve_name": t_pc,
                                    "notes": t_notes,
                                }, username=username)
                                log_activity("Varlık ve Ana Veri Merkezi", "Türbinler", "Türbin Envanteri", "➕ Veri Ekleme", f"{t_plant} / {t_code} ({t_oem} {t_model}) kaydedildi.", saha=t_plant)
                                st.success(f"✅ `{t_plant} — {t_code}` kaydedildi.")
                                st.rerun()
                            except Exception as exc:
                                st.error(f"❌ Kayıt hatası: {exc}")


if __name__ == "__main__":
    render()
