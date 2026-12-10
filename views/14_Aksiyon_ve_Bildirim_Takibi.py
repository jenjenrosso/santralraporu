"""
Aksiyon & Bildirim Takip Merkezi (Orchestrator)
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu
"""

import logging
import streamlit as st
from theme import inject_corporate_css
from utils.action_tracker import load_actions
from views.components.action_tracking_tab import render_action_tracking_tab
from views.components.action_performance_tab import render_action_performance_tab
from config.plant_registry import get_default_plant_id
from navigation.sidebar import render_page_header_with_plant

logger = logging.getLogger(__name__)

inject_corporate_css()

# Kimlik ve Yetkilendirme Guvenlik Dogrulamasi (Fail-Closed)
logged_user = st.session_state.get('user', {})
if not logged_user:
    st.warning("⚠️ Bu sayfayi goruntulemek ve aksiyon yonetmek icin lutfen sisteme giris yapiniz.")
    st.stop()

current_user_name = logged_user.get('name', 'Bilinmeyen Kullanici')
current_user_email = logged_user.get('email', '')
current_user_role = logged_user.get('role', 'Kullanici')
current_user_phone = logged_user.get('phone', '')

# Kullanici profillerini yukle
all_users_dict = {}
try:
    from auth.auth_manager import load_users
    all_users_dict = load_users()
except Exception as ex_u:
    logger.warning(f"Kullanici profilleri yukleme uyarisi: {ex_u}")

# Gonderici profil secenekleri
sender_profile_options = {}
default_sender_idx = 0
for idx_u, (u_k, u_v) in enumerate(all_users_dict.items()):
    u_n = u_v.get("name", u_k)
    u_r = u_v.get("role", "Kullanici")
    u_e = u_v.get("email", "")
    lbl = f"{u_n} ({u_r}) — {u_e}"
    sender_profile_options[lbl] = u_v
    if u_e.lower() == current_user_email.lower() or u_n.lower() == current_user_name.lower():
        default_sender_idx = idx_u

render_page_header_with_plant(
    "Aksiyon & Bildirim Takip Merkezi",
    "Acik Aksiyon Takibi, Otomatik Hatirlaticilar ve Sirket / Kisi Bazli Cozum Performansi & SLA Analitigi",
    "🎯"
)

active_plant = st.session_state.get('selected_plant') or get_default_plant_id()
try:
    from utils.role_manager import has_all_plants_access as _haa_act, is_plant_authorized as _ipa_act
    can_see_all = bool(_haa_act())
except Exception:
    can_see_all = True
    _ipa_act = lambda _p: True
if can_see_all:
    show_all_plants = st.checkbox("🌐 Tüm sahaların aksiyonlarını göster", value=False, key="act_show_all_plants")
else:
    show_all_plants = False

# Saha değişince eski filtre/seçim state'lerini sıfırla (başka sahanın ekranı kalmasın)
if st.session_state.get('_act_scope_plant') != (active_plant, show_all_plants):
    st.session_state['_act_scope_plant'] = (active_plant, show_all_plants)
    for _k in ('act_filter_plant', 'perf_plant_sel', 'act_selected_id', 'act_prev_selected_id',
               'act_page_no', 'act_filter_sig', 'act_search_q', 'act_filter_comp', 'act_filter_stat'):
        st.session_state.pop(_k, None)

all_actions = load_actions()
if show_all_plants and can_see_all:
    actions = all_actions
elif not can_see_all:
    if not _ipa_act(active_plant):
        from utils.role_manager import get_session_user_scope as _gscope_act

        _, _my_plants = _gscope_act()
        active_plant = _my_plants[0] if _my_plants else active_plant
    actions = [a for a in all_actions if _ipa_act(a.get("plant") or "")]
else:
    actions = [a for a in all_actions if (a.get("plant") or "") == active_plant]

from theme import render_horizontal_tabs

action_tab_options = [
    "📋 Canli Aksiyon Takibi & Yonetim",
    "📊 Cozum Performansi & SLA Analitigi (Sirket & Kisi Karnesi)"
]
active_action_tab = render_horizontal_tabs(
    action_tab_options,
    key="action_tracking_active_tab"
)
st.markdown("<div style='margin-bottom: 16px;'></div>", unsafe_allow_html=True)

if active_action_tab == action_tab_options[0]:
    render_action_tracking_tab(
        actions=actions,
        active_plant=active_plant,
        current_user_name=current_user_name,
        current_user_email=current_user_email,
        current_user_role=current_user_role,
        current_user_phone=current_user_phone,
        all_users_dict=all_users_dict,
        sender_profile_options=sender_profile_options,
        default_sender_idx=default_sender_idx
    )
elif active_action_tab == action_tab_options[1]:
    render_action_performance_tab(actions=actions, active_plant=active_plant)

