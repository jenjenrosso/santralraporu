"""
Ruzgar Santrali Isletme ve Analiz Platformu (Borusan EnBW Enerji)
Modular Application Entry Point (Refactored - Phase 1 and 2)
"""

import logging
import streamlit as st

logger = logging.getLogger("SantralApp")

try:
    import truststore
    truststore.inject_into_ssl()
except Exception as e_trust:
    logger.warning("truststore SSL enjeksiyonu atlandı: %s", e_trust)

from theme import inject_corporate_css, render_mobile_navigation
from auth.auth_manager import load_users, check_persisted_session, render_login_page
from navigation.router import route_active_module

# 1. Page Configuration & Base Styling
st.set_page_config(page_title="Rüzgar Santrali İşletme Raporu", page_icon="⚡", layout="wide")
inject_corporate_css()

# 2. Session State Initialization
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False
if "active_module" not in st.session_state:
    st.session_state["active_module"] = None
    st.session_state["sidebar_menu_radio"] = "📊 Filo Özeti"


@st.cache_data(ttl=30, show_spinner=False)
def _load_users_cached() -> dict:
    return load_users()


# 3. Background Services Bootstrap (yalnızca oturum başına 1 kez)
if not st.session_state.get('_app_services_bootstrapped'):
    try:
        # Sunucu modunda EPİAŞ + Open-Meteo tekil alt-süreç zamanlayıcısı (PowerShell gerektirmez)
        from services.auto_sync_scheduler import ensure_auto_sync_scheduler_started
        ensure_auto_sync_scheduler_started()
    except Exception as e:
        logger.warning("Arka plan servis bootstrap uyarısı: %s", e)
    st.session_state['_app_services_bootstrapped'] = True

# 4-5. Persistent Session & Authentication Gate (oturum açılmışsa load_users atlanır)
if not st.session_state.logged_in:
    USERS = _load_users_cached()
    check_persisted_session(USERS)
    render_login_page(USERS)
else:
    # 6. Deep Linking / Query Parameter Routing
    query_mod = st.query_params.get("mod")
    if query_mod:
        if query_mod == 'hub':
            if st.session_state.get('active_module') is not None:
                st.session_state['active_module'] = None
                st.query_params.clear()
                st.rerun()
        elif query_mod == 'executive':
            if st.session_state.get('active_module') != 'turbine' or st.session_state.get('sidebar_menu_radio') not in ['📈 Performans & Üretim Özeti', 'Yönetici Özeti']:
                st.session_state['active_module'] = 'turbine'
                st.session_state['nav_page_target'] = '📈 Performans & Üretim Özeti'
                st.query_params.clear()
                st.rerun()
        elif query_mod == 'reports':
            if st.session_state.get('active_module') != 'turbine' or st.session_state.get('sidebar_menu_radio') != 'Otomatik Raporlama':
                st.session_state['active_module'] = 'turbine'
                st.session_state['nav_page_target'] = 'Otomatik Raporlama'
                st.query_params.clear()
                st.rerun()
        elif query_mod in ['turbine', 'operations', 'analysis', 'inventory', 'forecast']:
            if st.session_state.get('active_module') != query_mod:
                st.session_state['active_module'] = query_mod
                st.query_params.clear()
                st.rerun()

    active_module = st.session_state.get('active_module')

    # 7. Lifecycle Memory Release on Module Switching
    prev_module = st.session_state.get('_last_active_module', None)
    if prev_module != active_module:
        data_heavy_modules = {'turbine', 'analysis', 'forecast'}
        if active_module not in data_heavy_modules:
            # Aynı santralin taban çerçeveleri (df_scada/df_event) modül geçişinde korunur
            # (ekstra RAM harcamaz, geri dönüşte disk okuması önlenir); yalnızca taşan
            # türetilmiş kopyalar bellek bütçesine çekilir.
            try:
                from utils.state_manager import enforce_memory_budget_bytes
                enforce_memory_budget_bytes()
            except Exception:
                pass

        # Teknik Analiz için tarih filtresi izolasyonu (P3-Y7: merkezi tek-yazıcı üzerinden).
        if prev_module == 'analysis':
            st.session_state['_saved_date_picker_an'] = st.session_state.get('global_date_picker')
            st.session_state['_saved_filter_mode_an'] = st.session_state.get('active_filter_mode')
            if '_saved_date_picker_other' in st.session_state:
                from utils.date_filter_store import set_global_range as _sgr_other
                _r_other = st.session_state.get('_saved_date_picker_other')
                _m_other = st.session_state.get('_saved_filter_mode_other', st.session_state.get('active_filter_mode'))
                if (isinstance(_r_other, (tuple, list)) and len(_r_other) >= 2
                        and _r_other[0] and _r_other[1] and _m_other):
                    _sgr_other(st.session_state, _r_other[0], _r_other[1], _m_other)
                else:
                    st.session_state['global_date_picker'] = _r_other
                    if '_saved_filter_mode_other' in st.session_state:
                        st.session_state['active_filter_mode'] = st.session_state['_saved_filter_mode_other']
        elif active_module == 'analysis':
            st.session_state['_saved_date_picker_other'] = st.session_state.get('global_date_picker')
            st.session_state['_saved_filter_mode_other'] = st.session_state.get('active_filter_mode')
            if '_saved_date_picker_an' in st.session_state:
                from utils.date_filter_store import set_global_range as _sgr_an
                _r_an = st.session_state.get('_saved_date_picker_an')
                _m_an = st.session_state.get('_saved_filter_mode_an', st.session_state.get('active_filter_mode'))
                if (isinstance(_r_an, (tuple, list)) and len(_r_an) >= 2
                        and _r_an[0] and _r_an[1] and _m_an):
                    _sgr_an(st.session_state, _r_an[0], _r_an[1], _m_an)
                else:
                    st.session_state['global_date_picker'] = _r_an
                    st.session_state['active_filter_mode'] = st.session_state.get('_saved_filter_mode_an', '30d')
            else:
                st.session_state.pop('global_date_picker', None)
                st.session_state['active_filter_mode'] = '30d'

        st.session_state['_last_active_module'] = active_module

    # 8. Mobile Bottom Navigation
    nav_tag = "hub" if active_module is None else active_module
    if active_module == "turbine":
        cur_sub = st.session_state.get('sidebar_menu_radio', '')
        if "Yönetici" in cur_sub or "Performans" in cur_sub or "Özeti" in cur_sub:
            nav_tag = "executive"
        elif "Rapor" in cur_sub:
            nav_tag = "reports"
    render_mobile_navigation(active_item=nav_tag)

    # 9. Module Routing & View Dispatch
    route_active_module(active_module)
