"""
Admin Paneli (Kullanıcı ve Santral Yönetimi)
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

UI / Sunum Katmanı (Hafifletilmiş Orkestratör).
İş mantığı: services.admin_service
Arayüz bileşenleri: views.components.admin_tabs
"""

import os
import base64
import streamlit as st
from theme import inject_corporate_css
from services.admin_service import (
    get_admin_summary,
    get_all_users,
    get_plants_dict,
    get_pending_users
)
from views.components.admin_tabs import (
    render_users_tab,
    render_plants_tab,
    render_power_curve_master_tab,
    render_pending_users_tab,
    render_roles_tab,
    render_code_audit_tab,
    render_config_history_tab,
    render_master_data_audit_tab
)

inject_corporate_css()

# ---------- GÜVENLİK KONTROLÜ (FAIL-CLOSED) ----------
logged_user = st.session_state.get('user', {})
if logged_user.get('role') != "Sistem Yöneticisi":
    st.error("⛔ Bu sayfayı görüntüleme yetkiniz bulunmamaktadır. Yalnızca Sistem Yöneticisi erişebilir.")
    st.stop()

# ---------- KURUMSAL BAŞLIK & LOGO ----------
def get_logo_b64():
    logo_path = "assets/borusan_enbw_logo.jpg"
    if os.path.exists(logo_path):
        with open(logo_path, "rb") as f:
            return base64.b64encode(f.read()).decode("utf-8")
    return None

logo_b64 = get_logo_b64()
if logo_b64:
    st.markdown(f"""
    <div style='display: flex; align-items: center; gap: 20px; margin-bottom: 10px; padding-bottom: 15px; border-bottom: 3px solid; border-image: linear-gradient(90deg, #F47B20, #007BC0) 1;'>
        <img src='data:image/jpeg;base64,{logo_b64}' style='height: 50px; mix-blend-mode: multiply;' />
        <div>
            <h1 style='margin: 0; font-size: 26px; color: #1e293b; font-weight: 700;'>Admin Paneli</h1>
            <p style='margin: 0; font-size: 13px; color: #6b7280; letter-spacing: 1px;'>Kullanıcı, Santral ve Yetki Yönetimi Portalı</p>
        </div>
    </div>
    """, unsafe_allow_html=True)
else:
    st.title("⚙️ Admin Paneli (Kullanıcı ve Santral Yönetimi)")

st.markdown("""
<style>
    .metric-card {
        background: linear-gradient(135deg, #f8fafc, #eef2ff);
        border-radius: 12px;
        padding: 20px;
        border-left: 4px solid;
        box-shadow: 0 2px 8px rgba(0,0,0,0.06);
    }
    .metric-card.blue { border-left-color: #007BC0; }
    .metric-card.orange { border-left-color: #F47B20; }
    .metric-card.green { border-left-color: #059669; }
    .metric-card.red { border-left-color: #dc2626; }
    .metric-value { font-size: 32px; font-weight: 800; color: #1e293b; }
    .metric-label { font-size: 13px; color: #6b7280; text-transform: uppercase; letter-spacing: 1px; }
    .section-header {
        background: linear-gradient(135deg, #1a365d, #2d5a87);
        color: white;
        padding: 12px 20px;
        border-radius: 10px;
        margin: 25px 0 15px 0;
        font-size: 18px;
        font-weight: 600;
    }
    .pending-card {
        background: #fffbeb;
        border: 1px solid #fbbf24;
        border-radius: 12px;
        padding: 20px;
        margin-bottom: 15px;
    }
</style>
""", unsafe_allow_html=True)

# ---------- VERİLERİ SERVİSTEN ÇEK ----------
summary = get_admin_summary()
users = get_all_users()
plants_dict = get_plants_dict()
plant_names = list(plants_dict.keys()) or ["Tümü"]
user_plant_options = ["Tümü"] + [p for p in plant_names if p != "Tümü"]
pending = get_pending_users()
pending_count = summary["pending_count"]

# ---------- DASHBOARD KARTLARI ----------
col_m1, col_m2, col_m3, col_m4 = st.columns(4)
with col_m1:
    st.markdown(f"""<div class='metric-card blue'>
        <div class='metric-label'>Toplam Personel</div>
        <div class='metric-value'>{summary['user_count']}</div>
    </div>""", unsafe_allow_html=True)
with col_m2:
    st.markdown(f"""<div class='metric-card orange'>
        <div class='metric-label'>Kayıtlı Santral</div>
        <div class='metric-value'>{summary['plant_count']}</div>
    </div>""", unsafe_allow_html=True)
with col_m3:
    st.markdown(f"""<div class='metric-card green'>
        <div class='metric-label'>Toplam Türbin</div>
        <div class='metric-value'>{summary['turbine_count']}</div>
    </div>""", unsafe_allow_html=True)
with col_m4:
    badge_class = "red" if pending_count > 0 else "green"
    st.markdown(f"""<div class='metric-card {badge_class}'>
        <div class='metric-label'>Onay Bekleyen</div>
        <div class='metric-value'>{pending_count}</div>
    </div>""", unsafe_allow_html=True)

st.markdown("<br>", unsafe_allow_html=True)

# ---------- SEKMELER ----------
temsilcilik_options = [
    "Yok (—)",
    "İSG Temsilcisi",
    "Çevre Temsilcisi",
    "IT & Siber Güvenlik Temsilcisi",
    "Yangın & Acil Durum Temsilcisi",
    "Kalite & Dokümantasyon Temsilcisi",
    "Enerji & Verimlilik Temsilcisi",
    "Özel / Diğer Temsilcilik"
]

from theme import render_horizontal_tabs

admin_tab_options = [
    "👥 Kullanıcı Yönetimi",
    "🏭 Santral ve Türbin Yönetimi",
    "📈 Power Curve Master Kütüphanesi",
    f"🔔 Onay Bekleyenler ({pending_count})",
    "🔐 Rol & Yetki Tanımları",
    "🤖 AI Kod & Mimari Önerileri",
    "🗂️ Config Geçmişi & Veri İzi",
    "🧬 Ana Veri Denetimi"
]

active_admin_tab = render_horizontal_tabs(
    admin_tab_options,
    key="admin_panel_active_tab"
)
st.markdown("<div style='margin-bottom: 16px;'></div>", unsafe_allow_html=True)

if active_admin_tab == admin_tab_options[0]:
    render_users_tab(users, user_plant_options, temsilcilik_options)
elif active_admin_tab == admin_tab_options[1]:
    render_plants_tab(plants_dict, plant_names)
elif active_admin_tab == admin_tab_options[2]:
    render_power_curve_master_tab()
elif active_admin_tab == admin_tab_options[3]:
    render_pending_users_tab(pending, user_plant_options, temsilcilik_options)
elif active_admin_tab == admin_tab_options[4]:
    render_roles_tab(users)
elif active_admin_tab == admin_tab_options[5]:
    render_code_audit_tab()
elif active_admin_tab == admin_tab_options[6]:
    render_config_history_tab()
elif active_admin_tab == admin_tab_options[7]:
    render_master_data_audit_tab()

with st.expander("📊 RAM İzleyici (sayfa başına bellek teşhisi)", expanded=False):
    st.caption("Her sayfa açılışında süreç belleği (RSS) kaydedilir. Tek prosesli sunucuda değerler tüm kullanıcıların toplamını yansıtır; sayfa karşılaştırması için tepe/ortalama sütunlarına bakın.")
    try:
        from utils.ram_tracker import ram_summary, read_ram_log, clear_ram_log, current_rss_mb
        st.metric("Anlık süreç belleği", f"{current_rss_mb():,.0f} MB")
        _ram_sum = ram_summary()
        if not _ram_sum.empty:
            st.dataframe(_ram_sum, width="stretch", hide_index=True)
            st.caption("Son kayıtlar")
            st.dataframe(read_ram_log(limit=30), width="stretch", hide_index=True)
        else:
            st.info("Henüz kayıt yok — sayfalar açıldıkça buraya düşecek.")
        if st.button("🧹 RAM kaydını temizle", key="btn_clear_ram_log"):
            clear_ram_log()
            st.rerun()
    except Exception as ex_ram:
        st.warning(f"RAM izleyici okunamadı: {ex_ram}")
