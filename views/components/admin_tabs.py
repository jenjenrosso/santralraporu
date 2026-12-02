"""
Admin Paneli Sekme Arayüz Bileşenleri (Admin Tabs Component)
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

views/4_Admin_Paneli.py için modüler sekme render fonksiyonları.
"""

import os
import glob
import json
import time
import datetime
import pandas as pd
import streamlit as st
import plotly.graph_objects as go
from audit_logger import log_activity
from data_processor import load_power_curve_master
from theme import render_horizontal_tabs
from services.admin_service import (
    create_new_user,
    update_existing_user,
    delete_user_account,
    save_plants_dict,
    approve_user_request,
    reject_user_request,
    save_role_permissions
)
from utils.role_manager import ALL_MODULES, STANDARD_ROLES, load_role_permissions, get_user_override, save_user_override, remove_user_override

available_form_roles = [
    "Enerji Santralleri Genel Müdür Yardımcısı",
    "Santraller İşletme Müdürü",
    "Santraller İş Zekası ve Bölge Müdürü",
    "Santraller Elektrik Altyapı ve Bölge Müdürü",
    "Santral Yöneticisi",
    "Mühendis",
    "Şef Teknisyen",
    "Saha Teknisyeni",
    "Teknisyen",
    "Operatör",
    "Sistem Yöneticisi"
]


def _resolve_temsilcilik(sel_val: str, custom_val: str) -> str:
    """Seçilen temsilcilik ve özel girdi değerinden nihai temsilcilik metnini üretir."""
    if sel_val == "Özel / Diğer Temsilcilik" and custom_val.strip():
        return custom_val.strip()
    return "—" if sel_val == "Yok (—)" else sel_val


def _render_module_page_checkboxes(curr_modules: list, curr_pages: dict, mod_prefix: str, pg_prefix: str):
    """Modül ve alt sayfa yetki onay kutularını ortak render eder."""
    new_modules, new_pages = [], {}
    for mod_id, mod_data in ALL_MODULES.items():
        if st.checkbox(f"{mod_data['icon']} {mod_data['name']}", value=(mod_id in curr_modules), key=f"{mod_prefix}_{mod_id}"):
            new_modules.append(mod_id)
            sub_pages = mod_data["pages"]
            allowed_pgs = curr_pages.get(mod_id, sub_pages)
            new_pages[mod_id] = [
                pg for idx, pg in enumerate(sub_pages)
                if st.checkbox(pg, value=(pg in allowed_pgs), key=f"{pg_prefix}_{mod_id}_{idx}")
            ]
        else:
            new_pages[mod_id] = []
    return new_modules, new_pages


def render_users_tab(users, plant_names, temsilcilik_options):
    """Kullanıcı yönetimi sekmesini render eder."""
    st.markdown("<div class='section-header'>📋 Sisteme Kayıtlı Kullanıcılar</div>", unsafe_allow_html=True)
    user_data = []
    for uname, details in users.items():
        temsil_val = details.get("temsilcilik", "—")
        if not temsil_val or temsil_val.strip() == "":
            temsil_val = "—"
        user_data.append({
            "Kullanıcı Adı": uname,
            "İsim Soyisim": details.get("name", ""),
            "Rol": details.get("role", ""),
            "Temsilcilik": temsil_val,
            "Sorumlu Saha": details.get("plant", ""),
            "E-Posta": details.get("email", ""),
            "Telefon": details.get("phone", "")
        })
    st.dataframe(user_data, width="stretch", hide_index=True)
    
    col_add, col_edit = st.columns(2)
    
    with col_add:
        st.markdown("<div class='section-header'>➕ Yeni Personel Kaydı</div>", unsafe_allow_html=True)
        with st.form("new_user_form", clear_on_submit=True):
            new_username = st.text_input("Kullanıcı Adı (Örn: ali.yilmaz)*")
            new_name = st.text_input("Ad Soyad*")
            new_password = st.text_input("Şifre*", type="password")
            new_email = st.text_input("E-Posta Adresi")
            new_phone = st.text_input("Telefon Numarası")
            new_role = st.selectbox("Görev / Rol", available_form_roles)
            new_plant = st.selectbox("Sorumlu Olduğu Santral / Saha*", plant_names)
            new_temsil = st.selectbox("Temsilcilik Görevi (Opsiyonel):", temsilcilik_options, index=0)
            new_temsil_custom = st.text_input("Özel Temsilcilik Adı (Yukarıda Özel seçildiyse):")
            
            submitted = st.form_submit_button("Personeli Kaydet", width="stretch")
            if submitted:
                final_temsil = _resolve_temsilcilik(new_temsil, new_temsil_custom)
                ok, msg = create_new_user(new_username, new_name, new_password, new_email, new_phone, new_role, new_plant, final_temsil)
                if ok:
                    log_activity(
                        modul="Admin & Sistem Yönetimi",
                        menu="Kullanıcı ve Rol Yönetimi",
                        sekme="Kullanıcı Yönetimi",
                        islem_tipi="➕ Veri Ekleme",
                        detay=f"Yeni personel eklendi: {new_name} ({new_role})",
                        saha=new_plant,
                        etkilenen_alan=f"Kullanıcı ({new_username})"
                    )
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

    with col_edit:
        st.markdown("<div class='section-header'>✏️ Personel Düzenle / Sil</div>", unsafe_allow_html=True)
        user_keys = list(users.keys())
        if user_keys:
            selected_user = st.selectbox("İşlem Yapılacak Personel:", user_keys)
            if selected_user:
                u_info = users[selected_user]
                with st.form("edit_user_form"):
                    e_name = st.text_input("Ad Soyad*", value=u_info.get("name", ""))
                    e_password = st.text_input("Yeni Şifre (Değiştirmek istemiyorsanız boş bırakın):", value="", type="password")
                    e_email = st.text_input("E-Posta Adresi", value=u_info.get("email", ""))
                    e_phone = st.text_input("Telefon Numarası", value=u_info.get("phone", ""))
                    
                    roles = list(dict.fromkeys(available_form_roles + [u_info.get("role")])) if u_info.get("role") else available_form_roles
                    curr_role = u_info.get("role", "Santral Yöneticisi")
                    role_idx = roles.index(curr_role) if curr_role in roles else 0
                    e_role = st.selectbox("Görev / Rol", roles, index=role_idx)
                    
                    curr_plant = u_info.get("plant", plant_names[0] if plant_names else "")
                    plant_idx = plant_names.index(curr_plant) if curr_plant in plant_names else 0
                    e_plant = st.selectbox("Sorumlu Olduğu Santral", plant_names, index=plant_idx)
                    
                    curr_temsil = u_info.get("temsilcilik", "—")
                    t_idx = temsilcilik_options.index(curr_temsil) if curr_temsil in temsilcilik_options else (0 if curr_temsil in ["—", "Yok (—)", "", None] else len(temsilcilik_options) - 1)
                    e_temsil = st.selectbox("Temsilcilik Görevi (Opsiyonel):", temsilcilik_options, index=t_idx)
                    e_temsil_custom = st.text_input("Özel Temsilcilik Adı:", value=curr_temsil if curr_temsil not in temsilcilik_options and curr_temsil != "—" else "")
                    
                    col_btn1, col_btn2 = st.columns(2)
                    with col_btn1:
                        updated = st.form_submit_button("Güncelle", width="stretch")
                    with col_btn2:
                        deleted = st.form_submit_button("Sil", type="primary", width="stretch")
                        
                    if updated:
                        final_e_temsil = _resolve_temsilcilik(e_temsil, e_temsil_custom)
                        ok, msg = update_existing_user(selected_user, e_name, e_password, e_email, e_phone, e_role, e_plant, final_e_temsil)
                        if ok:
                            log_activity(
                                modul="Admin & Sistem Yönetimi",
                                menu="Kullanıcı ve Rol Yönetimi",
                                sekme="Kullanıcı Yönetimi",
                                islem_tipi="✏️ Veri Güncelleme",
                                detay=f"Personel güncellendi: {e_name} ({e_role})",
                                saha=e_plant,
                                etkilenen_alan=f"Kullanıcı ({selected_user})"
                            )
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)
                            
                    if deleted:
                        curr_active_uname = st.session_state.get('username') or st.session_state.get('user', {}).get('name')
                        if selected_user == curr_active_uname:
                            st.error("Kendi hesabınızı silemezsiniz!")
                        else:
                            ok, msg = delete_user_account(selected_user)
                            if ok:
                                log_activity(
                                    modul="Admin & Sistem Yönetimi",
                                    menu="Kullanıcı ve Rol Yönetimi",
                                    sekme="Kullanıcı Yönetimi",
                                    islem_tipi="🗑️ Veri Silme",
                                    detay=f"Personel silindi: {selected_user}",
                                    saha="Tümü",
                                    etkilenen_alan=f"Kullanıcı ({selected_user})"
                                )
                                st.success(msg)
                                st.rerun()
                            else:
                                st.error(msg)


def render_plants_tab(plants_dict, plant_names):
    """Santral ve türbin yönetim sekmesini render eder."""
    st.markdown("<div class='section-header'>🏭 Kayıtlı Santraller ve Türbin Detayları</div>", unsafe_allow_html=True)
    
    for p_name in plant_names:
        p_data = plants_dict.get(p_name, {})
        turbines = p_data.get("turbines", [])
        total_mw = sum(t.get("capacity_mw", 0.0) for t in turbines)
        
        with st.expander(f"⚙️ {p_name} — ({len(turbines)} Türbin | Toplam Güç: {total_mw:.1f} MW)", expanded=(len(plant_names) == 1)):
            if turbines:
                st.markdown("##### 📌 Mevcut Türbin Listesi (Düzenlenebilir)")
                st.caption("Tablodaki hücrelere çift tıklayarak mevcut verileri değiştirebilirsiniz.")
                
                for t in turbines:
                    if "pc_no" not in t:
                        t["pc_no"] = ""
                
                df_turb = pd.DataFrame(turbines)[["name", "model", "capacity_mw", "pc_no"]]
                df_turb.columns = ["Türbin Kodu / Adı", "Türbin Modeli", "Güç (MW)", "Power Curve No"]
                
                edited_df = st.data_editor(df_turb, width="stretch", hide_index=True, num_rows="dynamic", key=f"editor_{p_name}")
                
                if st.button("💾 Tablodaki Değişiklikleri Kaydet", key=f"btn_save_grid_{p_name}", type="primary"):
                    new_turbines = []
                    for _, row in edited_df.iterrows():
                        t_name = str(row["Türbin Kodu / Adı"]).strip()
                        if not t_name or t_name == "nan":
                            continue
                        new_turbines.append({
                            "name": t_name,
                            "model": str(row["Türbin Modeli"]).strip(),
                            "capacity_mw": float(row["Güç (MW)"]) if pd.notna(row["Güç (MW)"]) else 0.0,
                            "pc_no": str(row["Power Curve No"]).strip() if pd.notna(row["Power Curve No"]) else ""
                        })
                    plants_dict[p_name]["turbines"] = new_turbines
                    save_plants_dict(plants_dict)
                    st.success("Türbin tablosu başarıyla güncellendi!")
                    st.rerun()
                
                t_names_del = [t.get("name") for t in turbines]
                col_del_t1, col_del_t2 = st.columns([3, 1])
                with col_del_t1:
                    selected_t_to_del = st.selectbox(f"Silinecek Türbin ({p_name}):", t_names_del, key=f"sel_del_{p_name}")
                with col_del_t2:
                    st.markdown("<br>", unsafe_allow_html=True)
                    if st.button("🗑️ Türbini Sil", key=f"btn_del_t_{p_name}", width="stretch"):
                        plants_dict[p_name]["turbines"] = [t for t in turbines if t.get("name") != selected_t_to_del]
                        save_plants_dict(plants_dict)
                        st.success(f"'{selected_t_to_del}' türbini silindi!")
                        st.rerun()
            else:
                st.info(f"'{p_name}' santrali için henüz türbin kaydı bulunmamaktadır.")
            
            st.markdown("---")
            st.markdown(f"##### ➕ '{p_name}' Santraline Yeni Türbin Ekle")
            with st.form(key=f"add_turbine_form_{p_name}", clear_on_submit=True):
                col_t1, col_t2, col_t3, col_t4 = st.columns([2, 3, 2, 2])
                with col_t1:
                    new_t_name = st.text_input("Türbin Kodu / Adı*", key=f"tname_{p_name}")
                with col_t2:
                    new_t_model = st.text_input("Türbin Modeli*", key=f"tmodel_{p_name}")
                with col_t3:
                    new_t_cap = st.number_input("Türbin Gücü (MW)*", min_value=0.1, max_value=25.0, value=3.0, step=0.1, key=f"tcap_{p_name}")
                with col_t4:
                    new_t_pc = st.text_input("Power Curve No", key=f"tpc_{p_name}")
                    
                add_t_btn = st.form_submit_button("➕ Türbini Santrale Kaydet", width="stretch")
                if add_t_btn:
                    if not new_t_name or not new_t_model:
                        st.error("Lütfen Türbin Adı ve Modelini doldurunuz.")
                    else:
                        existing_names = [t.get("name") for t in turbines]
                        if new_t_name in existing_names:
                            st.error(f"'{new_t_name}' türbini bu santralde zaten var!")
                        else:
                            if "turbines" not in plants_dict[p_name]:
                                plants_dict[p_name]["turbines"] = []
                            plants_dict[p_name]["turbines"].append({
                                "name": new_t_name,
                                "model": new_t_model,
                                "capacity_mw": float(new_t_cap),
                                "pc_no": new_t_pc
                            })
                            save_plants_dict(plants_dict)
                            st.success(f"'{new_t_name}' türbini santrale eklendi!")
                            st.rerun()


def render_pending_users_tab(pending, plant_names, temsilcilik_options):
    """Onay bekleyen kullanıcı başvuruları sekmesini render eder."""
    st.markdown("<div class='section-header'>🔔 Onay Bekleyen Kullanıcı Başvuruları</div>", unsafe_allow_html=True)
    if not pending:
        st.info("Şu anda onay bekleyen başvuru bulunmamaktadır.")
        return

    st.markdown(f"**{len(pending)} adet başvuru** onayınızı bekliyor.")
    for p_username, p_info in list(pending.items()):
        st.markdown(f"""<div class='pending-card'>
            <h3 style='margin:0 0 5px 0; color: #92400e;'>📋 {p_info.get('name', '')}</h3>
            <p style='margin:0; color: #78716c; font-size: 13px;'>Kullanıcı Adı: <code>{p_username}</code> · {p_info.get('email','-')} · {p_info.get('phone','-')}</p>
            <p style='margin:5px 0 0 0; color: #78716c; font-size: 13px;'>Talep Edilen Rol: <b>{p_info.get('role','-')}</b> · Santral: <b>{p_info.get('plant','-')}</b></p>
        </div>""", unsafe_allow_html=True)
        
        col_a, col_r, col_s = st.columns([1.5, 1.5, 3])
        with col_a:
            if st.button("✅ Onayla", key=f"approve_{p_username}", width="stretch", type="primary"):
                ok, msg = approve_user_request(p_username, p_info.get('role', 'Mühendis'), p_info.get('plant', plant_names[0]))
                if ok:
                    st.success(msg)
                    st.rerun()
        with col_r:
            if st.button("❌ Reddet", key=f"reject_{p_username}", width="stretch"):
                ok, msg = reject_user_request(p_username)
                if ok:
                    st.warning(msg)
                    st.rerun()
        st.markdown("---")


def render_power_curve_master_tab():
    """Santral, türbin ve power curve master kütüphanesi sekmesini render eder."""
    st.markdown("<div class='section-header'>📋 Santral, Türbin ve Power Curve Master Kütüphanesi (Excel & Parquet Veritabanı)</div>", unsafe_allow_html=True)
    
    pc_mapping_all, pc_curves_all = load_power_curve_master()
    
    from config.data_paths import oku_ortak as _dp_ortak_ad
    master_pq_path = str(_dp_ortak_ad("turbine_master_all.parquet"))
    df_turb_master = pd.read_parquet(master_pq_path) if os.path.exists(master_pq_path) else pd.DataFrame()
    sub_pq_path = str(_dp_ortak_ad("substation_summary.parquet"))
    df_sub_master = pd.read_parquet(sub_pq_path) if os.path.exists(sub_pq_path) else pd.DataFrame()
    
    total_pcs = len(pc_curves_all)
    total_matched_turbs = len(df_turb_master) if not df_turb_master.empty else sum(len(m) for m in pc_mapping_all.values())
    total_matched_plants = len(df_turb_master['Santral / Saha'].unique()) if not df_turb_master.empty else len(pc_mapping_all)
    total_cap_mw = df_turb_master['Nominal Güç (MW)'].sum() if not df_turb_master.empty else 787.0
    
    col_pc_m1, col_pc_m2, col_pc_m3, col_pc_m4 = st.columns(4)
    with col_pc_m1:
        st.markdown(f"""<div class='metric-card blue'>
            <div class='metric-label'>Kayıtlı Santral</div>
            <div class='metric-value'>{total_matched_plants} Saha</div>
        </div>""", unsafe_allow_html=True)
    with col_pc_m2:
        st.markdown(f"""<div class='metric-card orange'>
            <div class='metric-label'>Toplam Türbin & Güç</div>
            <div class='metric-value'>{total_matched_turbs} Türbin <span style='font-size:15px; color:#6b7280;'>({total_cap_mw:.1f} MW)</span></div>
        </div>""", unsafe_allow_html=True)
    with col_pc_m3:
        st.markdown(f"""<div class='metric-card green'>
            <div class='metric-label'>Power Curve Modeli</div>
            <div class='metric-value'>{total_pcs} Model (PC1-PC25)</div>
        </div>""", unsafe_allow_html=True)
    with col_pc_m4:
        st.markdown(f"""<div class='metric-card blue'>
            <div class='metric-label'>Veri Formatı & Hız</div>
            <div class='metric-value' style='font-size:22px; margin-top:6px;'>⚡ Parquet (&lt;5 ms)</div>
        </div>""", unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)
    sub_pc_options = [
        "🌐 Santral & Türbin Master Envanteri",
        "📈 Power Curve Eğrileri ve Sayısal Veri Tabloları",
        "⚡ Trafo & Şalt Merkezi Özeti (Substation Summary)"
    ]
    active_sub_pc = render_horizontal_tabs(
        sub_pc_options,
        key="admin_sub_pc_tabs_active"
    )
    st.markdown("<div style='margin-bottom: 14px;'></div>", unsafe_allow_html=True)
    
    if active_sub_pc == sub_pc_options[0]:
        st.markdown("##### 🔍 Santrallerin Tüm Türbin Detayları")
        if not df_turb_master.empty:
            col_f1, col_f2, col_sync_btn = st.columns([1.5, 2.5, 1.2])
            with col_f1:
                plant_opts = ["Tümü (10 Santral)"] + sorted(list(df_turb_master['Santral / Saha'].unique()))
                sel_pl_filter = st.selectbox("Santrale Göre Filtrele:", plant_opts, key="master_pl_filter")
            with col_f2:
                search_q = st.text_input("🔍 Hızlı Arama:", placeholder="Örn: WTG09, PC21, Vestas...", key="master_search_input")
            with col_sync_btn:
                st.markdown("<div style='margin-top: 28px;'></div>", unsafe_allow_html=True)
                if st.button("🔄 Excel'den Yeniden Oku", width="stretch"):
                    st.cache_data.clear()
                    load_power_curve_master(str(_dp_ortak_ad("PowerCurveMaster.xlsx")))
                    st.success("Tüm santral ve türbin detayları yeniden yüklendi!")
                    st.rerun()

            df_view_master = df_turb_master.copy()
            if sel_pl_filter != "Tümü (10 Santral)":
                df_view_master = df_view_master[df_view_master['Santral / Saha'] == sel_pl_filter]
                
            if search_q:
                q_low = search_q.strip().lower()
                mask = df_view_master.astype(str).apply(lambda row: row.str.lower().str.contains(q_low).any(), axis=1)
                df_view_master = df_view_master[mask]
                
            st.dataframe(df_view_master, width="stretch", height=450, hide_index=True)
        else:
            st.warning("Master türbin verisi bulunamadı.")
            
    elif active_sub_pc == sub_pc_options[1]:
        st.markdown("##### 🔍 Power Curve Modeli Seçimi ve Önizleme")
        sorted_pc_names = sorted(list(pc_curves_all.keys()), key=lambda x: int(''.join(c for c in x if c.isdigit()) or 0))
        if sorted_pc_names:
            selected_pc = st.selectbox("İncelenecek Power Curve Eğrisi:", sorted_pc_names, key="admin_sel_pc_curve")
            if selected_pc in pc_curves_all:
                df_c = pc_curves_all[selected_pc].copy()
                ws_col, p_col = df_c.columns[0], df_c.columns[1]
                fig = go.Figure()
                fig.add_trace(go.Scatter(x=df_c[ws_col], y=df_c[p_col], mode='lines+markers', line=dict(color='#10b981', width=3), name=selected_pc))
                fig.update_layout(title=f"<b>{selected_pc}</b> — Güç Eğrisi Karakteristiği", xaxis_title="Rüzgar Hızı (m/s)", yaxis_title="Aktif Güç (kW)", template="plotly_dark", height=420)
                st.plotly_chart(fig, width="stretch")
                
    elif active_sub_pc == sub_pc_options[2]:
        st.markdown("##### ⚡ Trafo Merkezi Özeti")
        if not df_sub_master.empty:
            st.dataframe(df_sub_master, width="stretch", height=380, hide_index=True)


def show_saved_success_modal(target_name: str, subtitle: str = "Yetkilendirme ayarları başarıyla kaydedildi ve uygulandı."):
    """Ekranın tam ortasında 2 saniye boyunca yeşil yuvarlak tik (Kaydedildi) animasyonlu modal gösterir."""
    modal_placeholder = st.empty()
    modal_html = f"""
    <div style="
        position: fixed;
        top: 0;
        left: 0;
        width: 100vw;
        height: 100vh;
        background: rgba(15, 23, 42, 0.65);
        backdrop-filter: blur(4px);
        display: flex;
        align-items: center;
        justify-content: center;
        z-index: 9999999;
    ">
        <div style="
            background: #1e293b;
            border-radius: 20px;
            padding: 36px 44px;
            box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.5);
            display: flex;
            flex-direction: column;
            align-items: center;
            text-align: center;
            max-width: 440px;
            width: 90%;
            border: 1.5px solid #334155;
            animation: modalFadeIn 0.3s cubic-bezier(0.16, 1, 0.3, 1);
        ">
            <style>
                @keyframes modalFadeIn {{
                    from {{ opacity: 0; transform: scale(0.92); }}
                    to {{ opacity: 1; transform: scale(1); }}
                }}
                @keyframes checkPulse {{
                    0% {{ transform: scale(0.8); opacity: 0; }}
                    50% {{ transform: scale(1.1); }}
                    100% {{ transform: scale(1); opacity: 1; }}
                }}
            </style>
            <div style="
                width: 76px;
                height: 76px;
                border-radius: 50%;
                background: rgba(16, 185, 129, 0.15);
                border: 3px solid #10b981;
                display: flex;
                align-items: center;
                justify-content: center;
                margin-bottom: 18px;
                animation: checkPulse 0.4s ease-out;
            ">
                <svg width="42" height="42" viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round">
                    <polyline points="20 6 9 17 4 12"></polyline>
                </svg>
            </div>
            <div style="font-size: 22px; font-weight: 700; color: #f8fafc; margin-bottom: 6px;">
                Kaydedildi!
            </div>
            <div style="font-size: 14px; font-weight: 600; color: #34d399; margin-bottom: 8px;">
                {target_name}
            </div>
            <div style="font-size: 13px; color: #94a3b8; line-height: 1.5;">
                {subtitle}
            </div>
        </div>
    </div>
    """
    modal_placeholder.markdown(modal_html, unsafe_allow_html=True)
    time.sleep(2.0)
    modal_placeholder.empty()


def render_roles_tab(users):
    """Rol ve yetki matrisi sekmesini render eder."""
    st.markdown("<div class='section-header'>🔐 Rol ve Yetki Matrisi Tanımları</div>", unsafe_allow_html=True)
    
    # Canlı yeşil buton ve arayüz stilleri
    st.markdown("""
    <style>
    div.st-key-save_role_perm_btn button, div.st-key-save_user_perm_btn button {
        background: linear-gradient(135deg, #10b981 0%, #059669 100%) !important;
        border: 1px solid #047857 !important;
        color: #ffffff !important;
        font-weight: 600 !important;
        font-size: 15px !important;
        padding: 0.6rem 1.2rem !important;
        border-radius: 8px !important;
        box-shadow: 0 4px 12px rgba(16, 185, 129, 0.25) !important;
        transition: all 0.2s ease !important;
    }
    div.st-key-save_role_perm_btn button:hover, div.st-key-save_user_perm_btn button:hover {
        background: linear-gradient(135deg, #059669 0%, #047857 100%) !important;
        box-shadow: 0 6px 16px rgba(16, 185, 129, 0.35) !important;
        transform: translateY(-1px) !important;
    }
    </style>
    """, unsafe_allow_html=True)
    
    role_perms = load_role_permissions()
    user_roles = [u.get("role") for u in users.values() if u.get("role")]
    all_available_roles = sorted(list(set(STANDARD_ROLES + user_roles)))
    
    perm_mode = st.radio(
        "Yetkilendirme Kapsamı:",
        ["🛡️ Rol Bazlı Genel Yetkilendirme", "📋 Matris: Kullanıcı × Modül"],
        horizontal=True,
        key="perm_management_mode"
    )
    st.markdown("---")
    
    if perm_mode == "🛡️ Rol Bazlı Genel Yetkilendirme":
        selected_role = st.selectbox("🛡️ Yapılandırılacak Rolü Seçiniz:", all_available_roles, key="admin_perm_role_selector")
        if selected_role == "Sistem Yöneticisi":
            st.info("ℹ️ **Sistem Yöneticisi** rolü tam yetkiye sahiptir ve kısıtlanamaz.")
        else:
            current_cfg = role_perms.get(selected_role, {"modules": [], "pages": {}})
            curr_modules = current_cfg.get("modules", [])
            curr_pages = current_cfg.get("pages", {})
            
            st.markdown(f"##### 📌 **{selected_role}** Rolü Modül ve Sayfa İzinleri")
            new_modules, new_pages = _render_module_page_checkboxes(
                curr_modules, curr_pages, f"chk_mod_{selected_role}", f"chk_pg_{selected_role}"
            )
            st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)
            if st.button("💾 Rol Yetkilerini Kaydet ve Uygula", type="primary", width="stretch", key="save_role_perm_btn"):
                role_perms[selected_role] = {"modules": new_modules, "pages": new_pages}
                save_role_permissions(role_perms)
                show_saved_success_modal(f"{selected_role} Rol Yetkileri", "Rol yetki matrisi başarıyla güncellendi.")
                st.rerun()

    else:
        st.markdown("##### 📋 Kullanıcı × Modül Yetki Matrisi")
        st.caption("Satırlar kullanıcılar, sütunlar modüller. İşaretleyip tek tuşla kaydedin; sayfa izinleri korunur (detay editör aşağıda).")
        _KISA_MODUL = {"turbine": "Raporlama", "operations": "İşletme", "analysis": "Analiz",
                       "inventory": "Varlık & Ana Veri", "forecast": "Tahmin", "oem_loss": "OEM Kayıp"}
        _matris_kullanicilar = sorted(
            [u for u, b in users.items() if b.get("role") != "Sistem Yöneticisi"])
        if not _matris_kullanicilar:
            st.info("Matriste gösterilecek kullanıcı yok.")
        else:
            _mod_ids = list(ALL_MODULES.keys())
            _baslik = st.columns([2.2] + [1.4] * len(_mod_ids))
            with _baslik[0]:
                st.markdown("**Kullanıcı**")
            for _i, _mid in enumerate(_mod_ids):
                with _baslik[_i + 1]:
                    st.markdown(f"<div style='text-align:center;' title='{ALL_MODULES[_mid]['name']}'>"
                                f"<div style='font-size:18px;'>{ALL_MODULES[_mid]['icon']}</div>"
                                f"<div style='font-size:10.5px; font-weight:700;'>{_KISA_MODUL.get(_mid, _mid)}</div></div>",
                                unsafe_allow_html=True)
            for _uname in _matris_kullanicilar:
                _urol = (users.get(_uname, {}) or {}).get("role", "")
                _ov = get_user_override(_uname)
                _varsayilan = (_ov if _ov is not None else (role_perms.get(_urol, {}) or {})).get("modules", [])
                _satir = st.columns([2.2] + [1.4] * len(_mod_ids))
                with _satir[0]:
                    _yildiz = " ⭐" if _ov is not None else ""
                    st.markdown(f"**{_uname}**{_yildiz}<br><span style='font-size:11px; color:#64748b;'>{_urol}</span>",
                                unsafe_allow_html=True)
                for _i, _mid in enumerate(_mod_ids):
                    with _satir[_i + 1]:
                        st.checkbox(" ", value=(_mid in _varsayilan), key=f"mx_{_uname}_{_mid}",
                                    label_visibility="collapsed")
            st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)
            if st.button("💾 Matrisi Kaydet ve Uygula", type="primary", width="stretch", key="save_matrix_perm_btn"):
                _kaydedilen = 0
                for _uname in _matris_kullanicilar:
                    _urol = (users.get(_uname, {}) or {}).get("role", "")
                    _secili = [_mid for _mid in _mod_ids if st.session_state.get(f"mx_{_uname}_{_mid}", False)]
                    _ov = get_user_override(_uname)
                    _rol_cfg = role_perms.get(_urol, {"modules": [], "pages": {}})
                    _taban_sayfa = (_ov if _ov is not None else _rol_cfg).get("pages", {})
                    _yeni_sayfa = {m: list(_taban_sayfa.get(m, [])) if m in _secili else [] for m in _mod_ids}
                    if _secili == list(_rol_cfg.get("modules", [])) and _ov is None:
                        continue
                    if _secili == list(_rol_cfg.get("modules", [])) and _ov is not None:
                        remove_user_override(_uname)
                    else:
                        save_user_override(_uname, _secili, _yeni_sayfa)
                    _kaydedilen += 1
                show_saved_success_modal("Yetki Matrisi", f"{_kaydedilen} kullanıcı profili güncellendi.")
                st.rerun()

        st.markdown("---")
        st.markdown("##### 📄 Kullanıcı Sayfa Detayı (bireysel editör)")
        st.caption("Eski 2. sekmenin icerigi: tek kullanicinin sayfa izinleri.")
        user_list = sorted(list(users.keys()))

        def format_user_label(uname):
            u_info = users.get(uname, {})
            badge = " ⭐ (Özel Yetkili)" if get_user_override(uname) is not None else ""
            return f"{uname} — {u_info.get('name', '')} [{u_info.get('role', 'Rol Yok')}]{badge}"

        selected_username = st.selectbox(
            "👤 Özel Yetki Tanımlanacak Kullanıcıyı Seçiniz:",
            user_list,
            format_func=format_user_label,
            key="admin_perm_user_selector"
        )
        user_role = users.get(selected_username, {}).get("role", "")

        if user_role == "Sistem Yöneticisi":
            st.info("ℹ️ Bu kullanıcı **Sistem Yöneticisi** rolüne sahip olduğu için sistemde tam yetkiye sahiptir.")
        else:
            user_override = get_user_override(selected_username)
            role_cfg = role_perms.get(user_role, {"modules": [], "pages": {}})
            if user_override is not None:
                st.success(f"⭐ **{selected_username}** kullanıcısı için bireysel yetki istisnası aktiftir. Seçili modül ve sayfalar genel rol kurallarını geçersiz kılar.")
                curr_modules, curr_pages = user_override.get("modules", []), user_override.get("pages", {})
            else:
                st.info(f"ℹ️ **{selected_username}** şu anda bağlı olduğu **{user_role}** rolünün genel izinlerini devralıyor. Aşağıdaki seçimleri değiştirip kaydettiğinizde kullanıcıya özel yetkilendirme profili oluşturulacaktır.")
                curr_modules, curr_pages = role_cfg.get("modules", []), role_cfg.get("pages", {})

            st.markdown(f"##### 👤 **{selected_username}** ({user_role}) İçin Aktif İzinler")
            new_user_modules, new_user_pages = _render_module_page_checkboxes(
                curr_modules, curr_pages, f"chk_usr_mod_{selected_username}", f"chk_usr_pg_{selected_username}"
            )
                    
            st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)
            col_save, col_reset = st.columns([1, 1] if user_override is not None else [1, 0.01])
            with col_save:
                if st.button("💾 Kullanıcı Özel Yetkilerini Kaydet", type="primary", width="stretch", key="save_user_perm_btn"):
                    save_user_override(selected_username, new_user_modules, new_user_pages)
                    show_saved_success_modal(f"{selected_username} Özel Yetkileri", f"{selected_username} için özel yetki profili başarıyla kaydedildi.")
                    st.rerun()
            if user_override is not None:
                with col_reset:
                    if st.button("🔄 Özel Yetkileri Sil (Role Dön)", width="stretch", key="reset_user_perm_btn"):
                        remove_user_override(selected_username)
                        show_saved_success_modal(f"{selected_username} Yetkileri Sıfırlandı", f"{selected_username} artık {user_role} rolünün genel yetkilerini kullanacak.")
                        st.rerun()

def render_code_audit_tab():
    """
    Renders the Static AST Code Security & Architecture Audit tab in the Admin Panel.
    Displays genuine findings: RCE risks (exec/eval), hardcoded secrets/keys, missing plant filters,
    broad exception swallowing, unvectorized iterrows loops, and SSL bypasses.
    """
    from services.code_auditor import get_latest_suggestions, scan_all_codebase

    st.markdown("<div class='section-header'>🛡️ Statik Kod Güvenliği & Mimari Denetimi (AST Engine)</div>", unsafe_allow_html=True)
    st.caption("Python AST (Abstract Syntax Tree) motoru, projedeki tüm Python kaynak dosyalarını tarayarak RCE/exec() açıklarını, sabit anahtar sızıntılarını, eksik santral filtrelerini ve kararlılık risklerini nesnel olarak raporlar.")

    # 1. Action Bar: Rescan & Filters
    col_btn, col_f = st.columns([1, 2])
    with col_btn:
        if st.button("🔄 Kod Tabanını Yeniden Tara (AST)", key="btn_rescan_code", type="primary", width="stretch"):
            with st.spinner("Kod tabanı AST kurallarıyla taranıyor..."):
                scan_all_codebase()
            st.success("AST taraması tamamlandı! Güvenlik ve kalite raporu güncellendi.")
            st.rerun()

    # 2. Load suggestions
    report = get_latest_suggestions()
    suggestions = report.get("suggestions", [])
    total_issues = len(suggestions)
    
    crit_count = sum(1 for s in suggestions if s.get("severity") == "Kritik")
    high_count = sum(1 for s in suggestions if s.get("severity") == "Yüksek")
    med_count = sum(1 for s in suggestions if s.get("severity") == "Orta")
    low_count = sum(1 for s in suggestions if s.get("severity") == "Düşük")

    with col_f:
        sev_filter = st.selectbox(
            "Filtrele:",
            ["Tümü", "🛑 Kritik (RCE & Anahtar Sızıntısı)", "🔴 Yüksek Öncelik (Veri Filtresi & Performans)", "🟡 Orta Öncelik (Hata Yutma & Ağ)", "🟢 Düşük Öncelik (Mimari & Taşınabilirlik)"],
            key="audit_sev_filter"
        )

    # 3. Metric KPI Cards
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.metric("Toplam Bulgu", f"{total_issues} nokta")
    with k2:
        st.metric("🛑 Kritik Güvenlik", f"{crit_count} adet")
    with k3:
        st.metric("🔴 Yüksek Risk", f"{high_count} adet")
    with k4:
        st.metric("Son Tarama", report.get("last_scan", "Bilinmiyor"))

    st.markdown("<hr style='margin: 15px 0;'>", unsafe_allow_html=True)

    # 4. Filter list
    filtered_list = suggestions
    if "Kritik" in sev_filter:
        filtered_list = [s for s in suggestions if s.get("severity") == "Kritik"]
    elif "Yüksek" in sev_filter:
        filtered_list = [s for s in suggestions if s.get("severity") == "Yüksek"]
    elif "Orta" in sev_filter:
        filtered_list = [s for s in suggestions if s.get("severity") == "Orta"]
    elif "Düşük" in sev_filter:
        filtered_list = [s for s in suggestions if s.get("severity") == "Düşük"]

    if not filtered_list:
        st.info("Seçili filtreye uygun herhangi bir bulgu bulunamadı. Kod tabanı temiz!")
        return

    # 5. Render as Interactive Table
    table_rows = []
    for s in filtered_list:
        sev = s.get("severity", "Orta")
        sev_icon = "🛑 Kritik" if sev == "Kritik" else ("🔴 Yüksek" if sev == "Yüksek" else ("🟡 Orta" if sev == "Orta" else "🟢 Düşük"))
        table_rows.append({
            "Kritiklik": sev_icon,
            "Kural ID": s.get("rule_id", "GEN-001"),
            "Politika": s.get("policy_id", "—"),
            "Kategori": s.get("category", "—"),
            "Dosya & Satır": f"{s.get('file')}:{s.get('line')}",
            "Başlık / Tehdit": s.get("title", "—"),
            "Risk & Sebebi": s.get("reason", "—"),
            "Sistem / Güvenlik Etkisi": s.get("impact", "—"),
            "Önerilen Düzeltme / Kod": s.get("recommendation", "—")
        })

    df_suggestions = pd.DataFrame(table_rows)

    st.dataframe(
        df_suggestions,
        width="stretch",
        hide_index=True,
        height=550,
        column_config={
            "Kritiklik": st.column_config.TextColumn("Kritiklik", width="small"),
            "Kural ID": st.column_config.TextColumn("Kural ID", width="small"),
            "Politika": st.column_config.TextColumn("Politika (POL-D-32)", width="small"),
            "Kategori": st.column_config.TextColumn("Kategori", width="medium"),
            "Dosya & Satır": st.column_config.TextColumn("Dosya & Satır", width="medium"),
            "Başlık / Tehdit": st.column_config.TextColumn("Başlık / Tehdit", width="medium"),
            "Risk & Sebebi": st.column_config.TextColumn("Risk & Sebebi", width="large"),
            "Sistem / Güvenlik Etkisi": st.column_config.TextColumn("Sistem / Güvenlik Etkisi", width="medium"),
            "Önerilen Düzeltme / Kod": st.column_config.TextColumn("Önerilen Düzeltme / Kod", width="large")
        }
    )

    st.markdown("<div style='height: 14px;'></div>", unsafe_allow_html=True)


def render_config_history_tab():
    """
    Config Geçmişi & Veri Parmak İzi sekmesi: bekçinin yedeklediği değişiklik
    günlüğü, tek tıkla geri yükleme, veri dosyası parmak izleri ve kurulum
    provenance kayıtları. Yalnızca Admin Paneli'nden çağrılır.
    """
    from services import config_guard as _cg

    st.markdown("<div class='section-header'>🗂️ Config Geçmişi & Veri Parmak İzi</div>", unsafe_allow_html=True)
    st.caption("plants.json, türbin metadata, güç eğrileri ve kısıntı aralıkları dosya "
               "katmanında izlenir — uygulamadan, ajandan veya insandan gelen her değişiklik "
               "yedeklenir ve buraya düşer.")

    # 1. Değişiklik günlüğü + geri yükleme
    st.markdown("**1) Değişiklik Günlüğü**")
    logs = _cg.read_change_log(50)
    with_backup = [(i, r) for i, r in enumerate(logs) if r.get("backup")]
    if not logs:
        st.info("Henüz kayıtlı config değişikliği yok.")
    else:
        t_rows = [{"Zaman": r.get("ts", "—"), "Dosya": r.get("file", "—"),
                   "Olay": r.get("event", "—"), "Detay": str(r.get("detail", "—"))[:90]}
                  for r in logs]
        st.dataframe(t_rows, width="stretch", hide_index=True)
    if with_backup:
        _opts = [f"{r.get('ts', '?')} | {r.get('file', '?')} | {r.get('event', '?')}"
                 for _, r in with_backup]
        _sel = st.selectbox("Geri yüklenecek kayıt:", _opts, key="cfg_restore_sel")
        if st.button("↩️ Seçili Yedeği Geri Yükle", key="cfg_restore_btn", type="primary"):
            _r = with_backup[_opts.index(_sel)][1]
            ok, msg = _cg.restore_config(_r.get("file", ""), _r.get("backup", ""))
            if ok:
                st.success(f"✅ {msg}")
                st.rerun()
            else:
                st.error(f"Geri yükleme başarısız: {msg}")
    else:
        st.caption("Geri yüklenecek yedek henüz yok.")

    st.markdown("<hr style='margin: 15px 0;'>", unsafe_allow_html=True)

    # 2. Veri parmak izi (yalnızca dosya damgası: anlık, ucuz)
    st.markdown("**2) Veri Dosyası Parmak İzi**")
    _fp = []
    try:
        from config.data_paths import oku_ortak as _dp_ortak_fp
        _names = sorted(os.path.basename(p) for p in
                        glob.glob(os.path.join(str(_dp_ortak_fp("")), "*.parquet")) +
                        glob.glob(os.path.join(str(_dp_ortak_fp("")), "*.json")) +
                        glob.glob(os.path.join(str(_dp_ortak_fp("")), "*.xlsx")))
        for _n in _names:
            try:
                _st = os.stat(os.path.join(str(_dp_ortak_fp("")), _n))
                _fp.append({"Dosya": _n,
                            "Boyut (MB)": round(_st.st_size / 1048576.0, 1),
                            "Değişiklik": datetime.datetime.fromtimestamp(_st.st_mtime).strftime("%d.%m.%Y %H:%M")})
            except OSError:
                continue
    except Exception as ex_fp:
        st.caption(f"Parmak izi okunamadı: {ex_fp}")
    if _fp:
        st.dataframe(_fp, width="stretch", hide_index=True, height=320)

    st.markdown("<hr style='margin: 15px 0;'>", unsafe_allow_html=True)

    # 3. Kurulum provenance (hangi kod+eğriyle kuruldu)
    st.markdown("**3) Özet Kurulum Damgaları**")
    _prov = []
    try:
        from config.data_paths import SANTRALLER_DIR as _dp_san
        _prov_dosyalar = sorted(glob.glob(os.path.join(str(_dp_san), "*", "daily_summary_provenance.json")))
        _prov_dosyalar += sorted(glob.glob(os.path.join(str(_dp_san), "*", "daily_summary_curtailed_provenance.json")))
        _prov_dosyalar += sorted(glob.glob(os.path.join("data", "daily_summary_*_provenance.json")))
        for _p in _prov_dosyalar:
            try:
                with open(_p, "r", encoding="utf-8") as _f:
                    _d = json.load(_f)
                _prov.append({"Santral": _d.get("plant", "?"), "Kurulum": _d.get("built_at", "?"),
                              "Kod": _d.get("code_hash", "?"), "Eğriler": _d.get("curves_hash", "?")})
            except (OSError, ValueError):
                continue
    except Exception as ex_pv:
        st.caption(f"Provenance okunamadı: {ex_pv}")
    if _prov:
        st.dataframe(_prov, width="stretch", hide_index=True)
    else:
        st.caption("Provenance kaydı bulunamadı.")


def render_master_data_audit_tab():
    """Ana Veri Denetimi sekmesi — SALT-OKUNUR tutarlilik raporu (yazma yok)."""
    st.markdown("**🧬 Ana Veri Denetimi** — registry / envanter / metadata / egriler / veri dosyalari "
                "karsilastirmasi. Bu sekme hicbir dosyayi degistirmez.")
    if st.button("🔍 Denetimi Calistir / Yenile", key="btn_master_audit_run"):
        st.cache_data.clear()

    @st.cache_data(ttl=3600, show_spinner="Ana veri denetleniyor...")
    def _denetim_urec():
        from services.master_data_audit import run_master_data_audit
        return run_master_data_audit()

    try:
        sonuc = _denetim_urec()
    except Exception as ex:
        st.error(f"Denetim calistirilemedi: {ex}")
        return
    oz = sonuc.get("ozet", {})
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("🔴 Hata", oz.get("hata", 0))
    c2.metric("🟠 Uyari", oz.get("uyari", 0))
    c3.metric("🔵 Bilgi", oz.get("bilgi", 0))
    c4.metric("Toplam Bulgu", oz.get("toplam", 0))
    bulgular = sonuc.get("bulgular", [])
    if not bulgular:
        st.success("✅ Tum ana-veri kaynaklari tutarli — duzenleme fazina gecilebilir.")
        return
    if oz.get("hata", 0) > 0:
        st.warning("Hata duzeyinde bulgu var — duzenleme ekranindan once bunlar kapatilmali.")
    for seviye, baslik in (("Hata", "🔴 Hatalar"), ("Uyari", "🟠 Uyarilar"), ("Bilgi", "🔵 Bilgiler")):
        alt = [b for b in bulgular if b.get("seviye") == seviye]
        if not alt:
            continue
        with st.expander(f"{baslik} ({len(alt)})", expanded=(seviye == "Hata")):
            st.dataframe(pd.DataFrame([{"Alan": b.get("alan", ""), "Mesaj": b.get("mesaj", ""),
                                        "Detay": b.get("detay", "")} for b in alt]),
                         width="stretch", hide_index=True)



