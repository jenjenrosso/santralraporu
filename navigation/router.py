"""
Navigation Router Module
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Handles page routing and view rendering for all modules.
"""

import streamlit as st
from views.loader import render_view
from utils.role_manager import can_access_module
from navigation.sidebar import render_sidebar_turbine, render_sidebar_operations, render_sidebar_analysis, render_sidebar_inventory, render_sidebar_forecast, render_sidebar_active_css, render_logout_button
from utils.user_hub import render_sidebar_user_hub
from auth.auth_manager import get_logo_base64
from navigation.route_targets import (
    TURBINE_VIEW_MAP,
    OPERATIONS_VIEW_MAP,
    FORECAST_VIEW_MAP,
    ASSETS_VIEW_MAP,
    resolve_view,
)

def render_html(html_str: str):
    clean_html = "\n".join(line.strip() for line in html_str.splitlines())
    if hasattr(st, 'html'):
        st.html(clean_html)
    else:
        st.markdown(clean_html, unsafe_allow_html=True)

def render_module_hub():
    """Renders the main module selection portal (Hub) upon login."""
    # Sistem Yöneticisi Hub üzerindeyken Admin Paneli'ni açtıysa ana ekranda tam genişlikte render et:
    if st.session_state.get('hub_nav_admin'):
        with st.sidebar:
            render_sidebar_active_css()
            logo_b64_sidebar = get_logo_base64()
            if logo_b64_sidebar:
                st.markdown(f"""
                <div style='text-align: center; margin-bottom: 15px; padding: 10px 0;'>
                    <img src='data:image/jpeg;base64,{logo_b64_sidebar}' style='width: 190px; mix-blend-mode: multiply;' />
                </div>
                """, unsafe_allow_html=True)
            st.markdown(f"👤 **{st.session_state.user['name']}**")
            st.markdown(f"*{st.session_state.user['role']}*")
            st.markdown(f"📍 Sorumlu Saha: **{st.session_state.user.get('plant', 'Tümü')}**")
            st.markdown("---")
            if st.button("⬅️ Modül Portalına Dön", width="stretch", key="btn_admin_back_to_hub", type="primary"):
                st.session_state['hub_nav_admin'] = False
                st.rerun()
            render_logout_button(key_suffix="admin_hub")

        # Ana İçerik Konteynerında (Wide Layout) Admin Paneli Render
        render_view("views/4_Admin_Paneli.py")
        return

    # Sadece Sistem Yoneticisi Hub uzerindeyken Veri Yonetim Panelini actiysa:
    if st.session_state.get('hub_nav_data_manager'):
        with st.sidebar:
            render_sidebar_active_css()
            logo_b64_sidebar = get_logo_base64()
            if logo_b64_sidebar:
                st.markdown(f"""
                <div style='text-align: center; margin-bottom: 15px; padding: 10px 0;'>
                    <img src='data:image/jpeg;base64,{logo_b64_sidebar}' style='width: 190px; mix-blend-mode: multiply;' />
                </div>
                """, unsafe_allow_html=True)
            st.markdown(f"👤 **{st.session_state.user['name']}**")
            st.markdown(f"*{st.session_state.user['role']}*")
            st.markdown(f"📍 Sorumlu Saha: **{st.session_state.user.get('plant', 'Tümü')}**")
            st.markdown("---")
            if st.button("⬅️ Modül Portalına Dön", width="stretch", key="btn_data_mgr_back_to_hub", type="primary"):
                st.session_state['hub_nav_data_manager'] = False
                st.rerun()
            render_logout_button(key_suffix="data_mgr_hub")

        render_view("views/0_Veri_Yukleme.py")
        return

    with st.sidebar:
        render_sidebar_active_css()
        logo_b64_sidebar = get_logo_base64()
        if logo_b64_sidebar:
            st.markdown(f"""
            <div style='text-align: center; margin-bottom: 15px; padding: 10px 0;'>
                <img src='data:image/jpeg;base64,{logo_b64_sidebar}' style='width: 190px; mix-blend-mode: multiply;' />
            </div>
            """, unsafe_allow_html=True)
        st.markdown(f"👤 **{st.session_state.user['name']}**")
        st.markdown(f"*{st.session_state.user['role']}*")
        st.markdown(f"📍 Sorumlu Saha: **{st.session_state.user.get('plant', 'Tümü')}**")
        render_sidebar_user_hub(module_key="hub")
        try:
            from views.components.upload_widget import render_hub_upload_expander
            render_hub_upload_expander()
        except Exception:
            pass
        render_logout_button(key_suffix="hub")

    logo_b64 = get_logo_base64()
    if logo_b64:
        render_html(f"""
        <div style='text-align: center; margin-top: 5px; margin-bottom: 14px;'>
            <img src='data:image/jpeg;base64,{logo_b64}' style='height: 64px; max-width: 90%; object-fit: contain; mix-blend-mode: multiply; margin-bottom: 6px;' />
            <h2 style='color: #0f172a; margin: 4px 0 2px 0; font-size: 20px; font-weight: 800;'>Rüzgar Santrali Yönetim Dashboardı</h2>
            <p style='color: #64748b; font-size: 13px; margin: 0;'>Lütfen çalışmak istediğiniz operasyonel veya teknik analiz modülünü seçiniz</p>
        </div>
        """)
    else:
        try:
            from config.company import get_company as _rc
            _rname = _rc("short_name", "Portal")
        except Exception:
            _rname = "Portal"
        render_html(f"""
        <div style='text-align: center; margin-top: 5px; margin-bottom: 14px;'>
            <h1 style='color: #0f172a; margin: 0; font-size: 24px;'>{_rname}</h1>
            <h2 style='color: #0f172a; margin: 6px 0 2px 0; font-size: 20px; font-weight: 800;'>Rüzgar Santrali Yönetim Dashboardı</h2>
            <p style='color: #64748b; font-size: 13px; margin: 0;'>Lütfen çalışmak istediğiniz operasyonel veya teknik analiz modülünü seçiniz</p>
        </div>
        """)

    render_html("""
    <style>
        div[class*="st-key-hub_card_"] button {
            min-height: 182px !important;
            height: 100% !important;
            padding: 22px 24px !important;
            border-radius: 14px !important;
            display: flex !important;
            flex-direction: column !important;
            justify-content: flex-start !important;
            align-items: flex-start !important;
            text-align: left !important;
            white-space: normal !important;
            transition: transform 0.18s ease, box-shadow 0.18s ease, border-color 0.18s ease !important;
            cursor: pointer !important;
        }
        div[class*="st-key-hub_card_"] button > div {
            width: 100% !important;
            max-width: 100% !important;
            flex: 1 1 100% !important;
            align-self: stretch !important;
            margin: 0 !important;
            text-align: left !important;
        }
        div[class*="st-key-hub_card_"] button div[data-testid="stMarkdownContainer"] {
            width: 100% !important;
            max-width: 100% !important;
            align-self: stretch !important;
            margin: 0 !important;
            text-align: left !important;
            display: flex !important;
            flex-direction: column !important;
            align-items: flex-start !important;
            white-space: normal !important;
            overflow: visible !important;
        }
        div[class*="st-key-hub_card_"] button div[data-testid="stMarkdownContainer"] p {
            display: block !important;
            width: 100% !important;
            white-space: normal !important;
            overflow: visible !important;
            text-overflow: clip !important;
        }
        div[class*="st-key-hub_card_"] button div[data-testid="stMarkdownContainer"] p:nth-child(1) {
            font-size: 18.5px !important;
            font-weight: 800 !important;
            color: #0f172a !important;
            margin: 0 0 4px 0 !important;
            line-height: 1.3 !important;
        }
        div[class*="st-key-hub_card_"] button div[data-testid="stMarkdownContainer"] p:nth-child(2) {
            font-size: 11px !important;
            font-weight: 800 !important;
            letter-spacing: 0.65px !important;
            text-transform: uppercase !important;
            margin: 0 0 12px 0 !important;
            line-height: 1.2 !important;
        }
        div[class*="st-key-hub_card_"] button div[data-testid="stMarkdownContainer"] p:nth-child(3) {
            font-size: 13.5px !important;
            font-weight: 400 !important;
            color: #475569 !important;
            margin: 0 !important;
            line-height: 1.55 !important;
        }

        /* Turuncu — Raporlama & Santral KPI */
        div.st-key-hub_card_turbine button {
            background: linear-gradient(165deg, #ffffff 0%, #fff7ed 100%) !important;
            border: 1.5px solid rgba(244, 123, 32, 0.38) !important;
            border-top: 5px solid #F47B20 !important;
            box-shadow: 0 4px 14px rgba(244, 123, 32, 0.08) !important;
        }
        div.st-key-hub_card_turbine button:hover:not(:disabled) {
            transform: translateY(-3px) !important;
            box-shadow: 0 10px 24px rgba(244, 123, 32, 0.18) !important;
            border-color: #F47B20 !important;
        }
        div.st-key-hub_card_turbine button div[data-testid="stMarkdownContainer"] p:nth-child(2) {
            color: #F47B20 !important;
        }

        /* Mavi — Santral İşletme & Operasyon */
        div.st-key-hub_card_operations button {
            background: linear-gradient(165deg, #ffffff 0%, #f0f9ff 100%) !important;
            border: 1.5px solid rgba(0, 123, 192, 0.38) !important;
            border-top: 5px solid #007BC0 !important;
            box-shadow: 0 4px 14px rgba(0, 123, 192, 0.08) !important;
        }
        div.st-key-hub_card_operations button:hover:not(:disabled) {
            transform: translateY(-3px) !important;
            box-shadow: 0 10px 24px rgba(0, 123, 192, 0.18) !important;
            border-color: #007BC0 !important;
        }
        div.st-key-hub_card_operations button div[data-testid="stMarkdownContainer"] p:nth-child(2) {
            color: #007BC0 !important;
        }

        /* Lacivert — Türbin Teknik Analiz */
        div.st-key-hub_card_analysis button {
            background: linear-gradient(165deg, #ffffff 0%, #f1f5f9 100%) !important;
            border: 1.5px solid rgba(15, 45, 89, 0.38) !important;
            border-top: 5px solid #0F2D59 !important;
            box-shadow: 0 4px 14px rgba(15, 45, 89, 0.08) !important;
        }
        div.st-key-hub_card_analysis button:hover:not(:disabled) {
            transform: translateY(-3px) !important;
            box-shadow: 0 10px 24px rgba(15, 45, 89, 0.18) !important;
            border-color: #0F2D59 !important;
        }
        div.st-key-hub_card_analysis button div[data-testid="stMarkdownContainer"] p:nth-child(2) {
            color: #0F2D59 !important;
        }

        /* Yeşil — Varlık ve Ana Veri Merkezi */
        div.st-key-hub_card_inventory button {
            background: linear-gradient(165deg, #ffffff 0%, #f0fdf4 100%) !important;
            border: 1.5px solid rgba(5, 150, 105, 0.38) !important;
            border-top: 5px solid #059669 !important;
            box-shadow: 0 4px 14px rgba(5, 150, 105, 0.08) !important;
        }
        div.st-key-hub_card_inventory button:hover:not(:disabled) {
            transform: translateY(-3px) !important;
            box-shadow: 0 10px 24px rgba(5, 150, 105, 0.18) !important;
            border-color: #059669 !important;
        }
        div.st-key-hub_card_inventory button div[data-testid="stMarkdownContainer"] p:nth-child(2) {
            color: #059669 !important;
        }

        /* Mor — Üretim & Hava Tahmin */
        div.st-key-hub_card_forecast button {
            background: linear-gradient(165deg, #ffffff 0%, #faf5ff 100%) !important;
            border: 1.5px solid rgba(126, 34, 206, 0.38) !important;
            border-top: 5px solid #7e22ce !important;
            box-shadow: 0 4px 14px rgba(126, 34, 206, 0.08) !important;
        }
        div.st-key-hub_card_forecast button:hover:not(:disabled) {
            transform: translateY(-3px) !important;
            box-shadow: 0 10px 24px rgba(126, 34, 206, 0.18) !important;
            border-color: #7e22ce !important;
        }
        div.st-key-hub_card_forecast button div[data-testid="stMarkdownContainer"] p:nth-child(2) {
            color: #7e22ce !important;
        }

        /* Deaktif kart görünümü */
        div[class*="st-key-hub_card_"] button:disabled,
        div[class*="st-key-hub_card_"] button[disabled] {
            background: #f8fafc !important;
            border: 1.5px solid #cbd5e1 !important;
            border-top: 5px solid #94a3b8 !important;
            box-shadow: none !important;
            opacity: 0.62 !important;
            cursor: not-allowed !important;
            transform: none !important;
        }
    </style>
    """)

    user_role = st.session_state.user.get('role', '') if ('user' in st.session_state and isinstance(st.session_state.user, dict)) else ''
    curr_username = st.session_state.get('username') or (st.session_state.user.get('username') if isinstance(st.session_state.get('user'), dict) else None)

    portal_cards = [
        {
            "key": "turbine",
            "icon": "🌪️",
            "title": "Raporlama & Santral KPI Portalı",
            "subtitle": "OPERASYONEL PERFORMANS",
            "desc": "SCADA veri entegrasyonu, santral üretim ve KPI özeti, arıza & duruş analitiği, anomali tespiti ve kurumsal periyodik raporlama.",
            "enabled": can_access_module(user_role, 'turbine', username=curr_username),
        },
        {
            "key": "operations",
            "icon": "⚙️",
            "title": "Santral İşletme & Operasyon",
            "subtitle": "SAHA İŞLETME YÖNETİMİ",
            "desc": "Saha operasyon yönetimi, teknik müdahale ve işlem kayıtları, periyodik muayene takvimi ile personel yetkinlik ve eğitim süreçlerinin takibi.",
            "enabled": can_access_module(user_role, 'operations', username=curr_username),
        },
        {
            "key": "analysis",
            "icon": "📈",
            "title": "Türbin Teknik Analiz Portalı",
            "subtitle": "MÜHENDİSLİK ANALİZLERİ",
            "desc": "Güç eğrisi ve performans analitiği, kök neden değerlendirmesi (RCA), türbin filosu karşılaştırmalı matrisleri ve olay anı yüksek çözünürlüklü SCADA zaman serisi analizi.",
            "enabled": can_access_module(user_role, 'analysis', username=curr_username),
        },
        {
            "key": "forecast",
            "icon": "🛰️",
            "title": "Üretim & Hava Tahmin Yönetimi",
            "subtitle": "METEOROLOJİ & TAHMİN",
            "desc": "Sayısal meteorolojik hava ve rüzgar tahmin modelleri, türbin bazında mikro-üretim kestirimi ve buzlanma risk analizi.",
            "enabled": can_access_module(user_role, 'forecast', username=curr_username),
        },
    ]

    for row_idx in range(0, len(portal_cards), 2):
        col_left, col_right = st.columns(2, gap="medium")
        for col, card in zip((col_left, col_right), portal_cards[row_idx:row_idx + 2]):
            with col:
                status_tag = "" if card["enabled"] else "  ·  ⚪ DEAKTİF MODÜL"
                btn_label = f"{card['icon']}  {card['title']}\n\n{card['subtitle']}{status_tag}\n\n{card['desc']}"
                if st.button(
                    btn_label,
                    key=f"hub_card_{card['key']}",
                    width="stretch",
                    disabled=not card["enabled"],
                ):
                    st.session_state['active_module'] = card['key']
                    st.rerun()
        if row_idx + 2 < len(portal_cards):
            render_html("<div style='margin-top: 10px;'></div>")

def route_active_module(active_module: str | None):
    """Dispatches the active module to its respective sidebar and view renderer."""
    user_role = st.session_state.user.get('role', '') if ('user' in st.session_state and isinstance(st.session_state.user, dict)) else ''
    curr_username = st.session_state.get('username') or (st.session_state.user.get('username') if isinstance(st.session_state.get('user'), dict) else None)


    # 1. Hub Portal
    if active_module is None:
        render_module_hub()

    # 2. Module 1: Turbine
    elif active_module == 'turbine':
        if not can_access_module(user_role, 'turbine', username=curr_username):
            st.warning("⚠️ Bu modüle erişim yetkiniz bulunmamaktadır.")
            if st.button("⬅️ Portala Dön", key="guard_back_turbine"):
                st.session_state['active_module'] = None
                st.rerun()
            st.stop()

        page = render_sidebar_turbine()

        # Exact-eşleşmeli dispatch (Faz 2): etiket->view haritası, eşleşmezse sessizce boş.
        target_view = resolve_view(TURBINE_VIEW_MAP, page)
        if target_view:
            render_view(target_view)

    # 3. Module 2: Operations
    elif active_module == 'operations':
        if not can_access_module(user_role, 'operations', username=curr_username):
            st.warning("⚠️ Bu modüle erişim yetkiniz bulunmamaktadır.")
            if st.button("⬅️ Portala Dön", key="guard_back_operations"):
                st.session_state['active_module'] = None
                st.rerun()
            st.stop()

        page_op = render_sidebar_operations()

        # Exact-eşleşmeli dispatch (Faz 2): substring yerine tam etiket.
        target_view = resolve_view(OPERATIONS_VIEW_MAP, page_op)
        if target_view:
            render_view(target_view)

    # 4. Module 3: Technical Analysis
    elif active_module == 'analysis':
        if not can_access_module(user_role, 'analysis', username=curr_username):
            st.warning("⚠️ Bu modüle erişim yetkiniz bulunmamaktadır.")
            if st.button("⬅️ Portala Dön", key="guard_back_analysis"):
                st.session_state['active_module'] = None
                st.rerun()
            st.stop()

        page_an = render_sidebar_analysis()

        if st.session_state.get('last_selected_page_an') != page_an:
            st.session_state['last_selected_page_an'] = page_an
            for k in ['chk_ignore_wake', 'chk_ignore_pitch', 'chk_ignore_yaw', 'chk_ignore_ti', 'chk_ignore_cfd', 'rca_hide_scatter']:
                if k in st.session_state:
                    st.session_state.pop(k, None)

        if st.session_state.get('dash_nav_active'):
            from views_dashboard import render_dashboard_leaf
            render_dashboard_leaf(st.session_state.get('dash_active_leaf', '🌀 Türbin Performansı (Aylık)'))
        elif page_an == "📈 Performans ve Güç Eğrisi":
            render_view("views_analysis/1_Performans_ve_Guc_Egrisi.py")
        elif page_an == "💨 Rüzgar Analizi":
            render_view("views_analysis/5_Ruzgar_Analizi.py")
        elif page_an == "🛡️ Değişiklik & Denetim Logları":
            render_view("views/8_Degisiklik_Loglari.py")

    # 5. Module 4: Varlık ve Ana Veri Merkezi (internal key: 'inventory')
    elif active_module == 'inventory':
        if not can_access_module(user_role, 'inventory', username=curr_username):
            st.warning("⚠️ Bu modüle erişim yetkiniz bulunmamaktadır.")
            if st.button("⬅️ Portala Dön", key="guard_back_inventory"):
                st.session_state['active_module'] = None
                st.rerun()
            st.stop()

        asset_page = render_sidebar_inventory()
        target_view = resolve_view(ASSETS_VIEW_MAP, asset_page) or "views_assets/1_Envanter_Ozeti.py"
        render_view(target_view)

    # 6. Module 5: Forecast
    elif active_module == 'forecast':
        if not can_access_module(user_role, 'forecast', username=curr_username):
            st.warning("⚠️ Bu modüle erişim yetkiniz bulunmamaktadır.")
            if st.button("⬅️ Portala Dön", key="guard_back_forecast"):
                st.session_state['active_module'] = None
                st.rerun()
            st.stop()

        fc_page = render_sidebar_forecast()

        # Exact-eşleşmeli dispatch (Faz 2): substring yerine tam etiket.
        target_view = resolve_view(FORECAST_VIEW_MAP, fc_page)
        if target_view:
            render_view(target_view)

