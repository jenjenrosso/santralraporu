"""
Navigation Sidebar Module
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Modül bazlı yan menü orkestrasyonunu yönetir; CSS stilleri `sidebar_styles.py`
ve santral/tarih/mühendislik filtreleri `sidebar_data_and_filters.py` modüllerinden
sağlanır (geriye dönük uyumlu facade re-exportları korunur).
"""

import logging
import streamlit as st

from utils.role_manager import filter_menu_items
from auth.auth_manager import get_logo_base64
from navigation.sidebar_styles import (  # noqa: F401
    render_sidebar_active_css,
    render_sidebar_nav_css,
)
from navigation.sidebar_data_and_filters import (  # noqa: F401
    HEADER_PLANT_KEY,
    HEADER_PLANT_PENDING,
    render_plant_selector_and_load_data,
    render_page_header_with_plant,
    render_header_plant_selector,
    render_date_and_engineering_filters,
)

logger = logging.getLogger("Sidebar")


def render_logout_button(key_suffix: str):
    """Renders logout button and clears all session state properly."""
    if st.button("Çıkış Yap", key=f"side_logout_{key_suffix}"):
        st.query_params.clear()
        st.session_state.logged_in = False
        if 'user' in st.session_state:
            del st.session_state['user']
        st.session_state.pop('_loaded_plant', None)
        st.session_state.pop('df_scada', None)
        st.session_state.pop('df_event', None)
        st.session_state.pop('active_module', None)
        st.rerun()


def render_sidebar_footer(module_key: str):
    """Renders the common logout button (user hub yalnızca portalda)."""
    st.markdown("---")
    render_logout_button(key_suffix=module_key)


def render_module_switch_button(key_suffix: str = ""):
    """Renders the common Switch Module / Back to Portal button."""
    btn_key = f"switch_mod_{key_suffix}_btn" if key_suffix else "switch_mod_btn"
    if st.button("🔄 Modül Değiştir (Portal)", width="stretch", key=btn_key):
        st.session_state['active_module'] = None
        st.rerun()


def render_sidebar_header():
    """Renders the top logo and user information in the sidebar."""
    render_sidebar_active_css()
    logo_b64 = get_logo_base64()
    if logo_b64:
        st.markdown(f"""
        <div style='text-align: center; margin-bottom: 10px; padding: 5px 0;'>
            <img src='data:image/jpeg;base64,{logo_b64}' style='width: 180px; mix-blend-mode: multiply;' />
        </div>
        """, unsafe_allow_html=True)

    user_name = st.session_state.user.get('name', 'Kullanıcı')
    user_role = st.session_state.user.get('role', '')
    st.markdown(f"👤 **{user_name}** · *{user_role}*")


def _render_module_switch_and_banner(btn_key: str, banner_html: str | None = None):
    """Ortak Modül Değiştir (Portal) butonu ve opsiyonel modül başlık şeridini çizer."""
    st.markdown("<div style='margin-bottom: 5px;'></div>", unsafe_allow_html=True)
    if st.button("🎛️ Modül Değiştir (Portal)", width="stretch", key=btn_key):
        st.session_state['active_module'] = None
        st.rerun()
    st.markdown("---")
    if banner_html:
        st.markdown(banner_html, unsafe_allow_html=True)


def _resolve_nav_target_if_any(state_key: str, menu_items: list[str]):
    """Session'da bekleyen `nav_page_target` varsa geçerli menü öğesine yönlendirir."""
    if 'nav_page_target' in st.session_state:
        from navigation.route_targets import resolve_nav_target
        tgt = st.session_state.pop('nav_page_target')
        matched = resolve_nav_target(tgt, menu_items)
        if matched:
            st.session_state[state_key] = matched


def render_grouped_sidebar_navigation(
    menu_items: list[str],
    groups: list[tuple[str, list[str]]],
    standalone_items: list[str],
    state_key: str,
    key_prefix: str,
    menu_title: str = "",
    muted_items: set[str] | None = None,
    disabled_items: set[str] | None = None,
    purple_items: set[str] | None = None,
) -> str:
    """
    Tüm modüller için ortak çalışan expander ve buton gezinme yöneticisi.
    Aktif sayfanın grubunu otomatik açar (expanded=True) ve breadcrumb konumunu gösterir.
    """
    if menu_title:
        st.caption(menu_title)

    if not menu_items:
        return "Yetkisiz"

    _enabled_items = [m for m in menu_items if not (disabled_items and m in disabled_items)]
    _fallback_item = _enabled_items[0] if _enabled_items else menu_items[0]
    if st.session_state.get(state_key) not in menu_items or (disabled_items and st.session_state.get(state_key) in disabled_items):
        st.session_state[state_key] = _fallback_item

    _active_page = st.session_state.get(state_key)
    _active_group = next((_gt for _gt, _gi2 in groups if _active_page in _gi2), None)
    if _active_page in standalone_items:
        _active_group = _active_page

    if _active_page:
        _loc = f"📍 {_active_group} › {_active_page}" if _active_group and _active_group != _active_page else f"📍 {_active_page}"
        st.caption(_loc)

    def _nav_button(_label, _key):
        _is_disabled = bool(disabled_items and _label in disabled_items)
        if _is_disabled:
            st.button(_label, key=f"{_key}_disabled", width="stretch", disabled=True)
            return
        _active = (_label == st.session_state.get(state_key))
        _is_purple = bool(purple_items and _label in purple_items)
        _is_muted = bool(muted_items and _label in muted_items)
        _mark = "▶ " if _active else ""
        _variant = "purple_" if _is_purple else ("muted_" if _is_muted else "")
        _state_key = f"{_key}_{_variant}{'on' if _active else 'off'}"
        if st.button(f"{_mark}{_label}", key=_state_key, width="stretch"):
            st.session_state[state_key] = _label
            st.rerun()

    for _opt in standalone_items:
        if _opt in menu_items:
            _nav_button(_opt, f"{key_prefix}_standalone_btn")

    for _gi, (_gtitle, _gitems) in enumerate(groups):
        _visible = [_o for _o in _gitems if _o in menu_items]
        if not _visible:
            continue
        with st.expander(_gtitle, expanded=(_gtitle == _active_group)):
            for _ii, _opt in enumerate(_visible):
                _nav_button(_opt, f"{key_prefix}_grp_btn_{_gi}_{_ii}")

    return st.session_state.get(state_key, menu_items[0])


def render_sidebar_turbine() -> str:
    """Renders Module 1 (Turbine Monitoring & Reporting) sidebar. Returns selected page."""
    with st.sidebar:
        render_sidebar_header()
        _render_module_switch_and_banner("switch_mod_btn")

        # Bu sayfalar yalnızca daily_summary.parquet veya kendi hafif servisleriyle çalışır;
        # sidebar'da 150 MB'lık ham scada.parquet'i boşu boşuna RAM'e yüklememelidir.
        # NOT: tarih filtresi UI'ı bundan bağımsızdır — global aralık kullanan tüm
        # veri sayfalarında görünür (yalnızca tarihle işi olmayan sayfalarda gizlenir).
        _NO_SCADA_PAGES = {
            '',
            '📊 Filo Özeti',
            '📈 Performans & Üretim Özeti',
            '⚡ YAT Talimat Kayıpları',
            '🩺 Veri Tamlığı & Sistem Sağlığı',
            'Veri Yükleme',
            'Admin Paneli',
            '🎯 Aksiyon Takibi',
            '🛡️ Değişiklik & Denetim Logları',
        }
        _NO_DATE_FILTER_PAGES = {
            'Veri Yükleme',
            'Admin Paneli',
            '🛡️ Değişiklik & Denetim Logları',
            '🎯 Aksiyon Takibi',
            '📊 Filo Özeti',
        }
        _EVENT_ONLY_PAGES = {'Arıza ve Duruş Analizi', 'Otomatik Raporlama'}
        _cur_page = st.session_state.get('sidebar_menu_radio', '')
        _need_scada = (_cur_page not in _NO_SCADA_PAGES) and (_cur_page not in _EVENT_ONLY_PAGES)
        _need_event = (_cur_page not in _NO_SCADA_PAGES) or (_cur_page in _EVENT_ONLY_PAGES)
        render_plant_selector_and_load_data(
            key_suffix="turb",
            load_data=True,
            load_scada=_need_scada,
            load_event=_need_event
        )

        menu_items = [
            "📊 Filo Özeti",
            "📈 Performans & Üretim Özeti",
            "Arıza ve Duruş Analizi",
            "⚡ YAT Talimat Kayıpları",
            "Otomatik Raporlama"
        ]
        user_role = st.session_state.user.get('role', '')
        curr_username = st.session_state.get('username') or st.session_state.user.get('username')
        _is_msk = (str(curr_username or '').strip().lower() == "mskaraoglu")
        if _is_msk:
            menu_items.extend([
                "🌪️ Rüzgar Senaryosu (Deneysel)",
                "🛠️ Anomali & Arıza Teşhisi",
                "🎯 Aksiyon Takibi",
            ])
        if user_role == "Sistem Yöneticisi" or _is_msk:
            menu_items.append("🩺 Veri Tamlığı & Sistem Sağlığı")
        if user_role == "Sistem Yöneticisi":
            menu_items.append("🛡️ Değişiklik & Denetim Logları")
            menu_items.append("Admin Paneli")
        menu_items = filter_menu_items(user_role, 'turbine', menu_items, username=curr_username)

        if not menu_items:
            return "Yetkisiz"

        _resolve_nav_target_if_any('sidebar_menu_radio', menu_items)

        _TURBINE_GROUPS = [
            ("📈 Raporlama", ["📊 Filo Özeti", "📈 Performans & Üretim Özeti",
                              "Arıza ve Duruş Analizi", "⚡ YAT Talimat Kayıpları",
                              "Otomatik Raporlama", "🌪️ Rüzgar Senaryosu (Deneysel)"]),
            ("🛠️ Anomali & Aksiyon Takibi", ["🛠️ Anomali & Arıza Teşhisi",
                                             "🎯 Aksiyon Takibi"]),
            ("🛡️ Admin Paneli", ["🩺 Veri Tamlığı & Sistem Sağlığı", "🛡️ Değişiklik & Denetim Logları", "Admin Paneli"]),
        ]
        _TURBINE_PURPLE = {
            "🌪️ Rüzgar Senaryosu (Deneysel)",
            "🛠️ Anomali & Arıza Teşhisi",
            "🎯 Aksiyon Takibi",
        }

        page = render_grouped_sidebar_navigation(
            menu_items=menu_items,
            groups=_TURBINE_GROUPS,
            standalone_items=[],
            state_key="sidebar_menu_radio",
            key_prefix="turb",
            menu_title="RAPORLAMA & KPI MENÜSÜ",
            purple_items=_TURBINE_PURPLE,
        )
        if page not in _NO_DATE_FILTER_PAGES:
            render_date_and_engineering_filters(key_suffix="turb")

        render_logout_button(key_suffix="turb")

    return page


def render_sidebar_operations() -> str:
    """Renders Module 2 (Plant Operations) sidebar. Returns selected page."""
    with st.sidebar:
        render_sidebar_header()
        _render_module_switch_and_banner(
            "switch_mod_op_btn",
            "<div style='background: #ecfeff; border-left: 3px solid #007BC0; padding: 8px 12px; border-radius: 6px; font-size: 12px; font-weight: bold; color: #0f172a; margin-bottom: 15px;'>⚙️ Modül: Santral İşletme & Operasyon</div>",
        )

        render_plant_selector_and_load_data(key_suffix="op", load_data=False)

        op_menu_items = [
            "⚡ Kısıntı & Derate Talimat Girişleri [Test Aşamasında]",
            "📝 İşlem Kaydı [Test Aşamasında]",
            "🛑 Majör Duruş Listesi",
            "⚡ Şalt Arıza Bakım ve Duruş Listesi",
            "⏱️ Periyodik Muayene & Termin Takibi [Test Aşamasında]",
            "🎓 Yetkinlik ve Eğitimler [Test Aşamasında]",
            "⚡ EPİAŞ Gerçekleşen Üretim [Demo]",
            "🔬 DGA Yağ Analizi [Demo]",
            "⏱️ Saatlik Emre Amadelik [Demo]",
            "🌡️ Trafo Termal İzleme"
        ]
        user_role = st.session_state.user.get('role', '')
        if user_role == "Sistem Yöneticisi":
            op_menu_items.append("🛡️ Değişiklik & Denetim Logları")

        curr_username = st.session_state.get('username') or st.session_state.user.get('username')
        op_menu_items = filter_menu_items(user_role, 'operations', op_menu_items, username=curr_username)
        if not op_menu_items:
            op_menu_items = ["Yetkisiz"]

        _resolve_nav_target_if_any('op_menu_radio', op_menu_items)

        _OP_GROUPS = [
            ("⚙️ Operasyon Süreçleri", [
                "🛑 Majör Duruş Listesi",
                "⚡ Şalt Arıza Bakım ve Duruş Listesi",
                "⚡ Kısıntı & Derate Talimat Girişleri [Test Aşamasında]",
                "📝 İşlem Kaydı [Test Aşamasında]",
                "⏱️ Periyodik Muayene & Termin Takibi [Test Aşamasında]",
                "🎓 Yetkinlik ve Eğitimler [Test Aşamasında]",
                "🛡️ Değişiklik & Denetim Logları"
            ]),
            ("📁 Demo Çalışmalar", [
                "⚡ EPİAŞ Gerçekleşen Üretim [Demo]",
                "🔬 DGA Yağ Analizi [Demo]",
                "⏱️ Saatlik Emre Amadelik [Demo]",
                "🌡️ Trafo Termal İzleme"
            ])
        ]
        _OP_MUTED = {
            "⚡ Kısıntı & Derate Talimat Girişleri [Test Aşamasında]",
            "📝 İşlem Kaydı [Test Aşamasında]",
            "⏱️ Periyodik Muayene & Termin Takibi [Test Aşamasında]",
            "🎓 Yetkinlik ve Eğitimler [Test Aşamasında]",
        }

        page = render_grouped_sidebar_navigation(
            menu_items=op_menu_items,
            groups=_OP_GROUPS,
            standalone_items=[],
            state_key="op_menu_radio",
            key_prefix="op",
            menu_title="",
            muted_items=_OP_MUTED,
        )

        render_logout_button(key_suffix="op")
    return page


def render_sidebar_analysis() -> str:
    """Renders Module 3 (Technical Analysis) sidebar. Returns selected page."""
    with st.sidebar:
        render_sidebar_header()
        _render_module_switch_and_banner(
            "switch_mod_an_btn",
            "<div style='background: #fdf4ff; border-left: 3px solid #c026d3; padding: 8px 12px; border-radius: 6px; font-size: 12px; font-weight: bold; color: #4a044e; margin-bottom: 15px;'>🔬 Modül: Teknik İnceleme</div>",
        )

        _cur_an_page = st.session_state.get('an_menu_radio', "📈 Performans ve Güç Eğrisi")
        _need_an_scada = (_cur_an_page != "🛡️ Değişiklik & Denetim Logları")
        # Event yalnızca gerçekten kullanan sekme açıkken yüklenir (ham okuma;
        # majör override'u ilgili sekme lazy uygular). Power Curve açılırken
        # apply_major_downtime_overrides hiç beklemez.
        _perf_tab_now = st.session_state.get('perf_active_tab_nav')
        _EVENT_TABS_AN = {
            "📊 Türbin Bazlı Performans Tablosu",
            "🧭 Kuzey Ayarı ve Yaw Gear & Yaw Ring Monitoring (Deneysel)",
        }
        _need_an_event = (_cur_an_page == "📈 Performans ve Güç Eğrisi") and ((_perf_tab_now in _EVENT_TABS_AN) if _perf_tab_now else True)
        render_plant_selector_and_load_data(
            key_suffix="an",
            load_data=_need_an_scada or _need_an_event,
            load_scada=_need_an_scada,
            load_event=_need_an_event,
            apply_event_overrides=False,
        )

        an_menu_items = [
            "📈 Performans ve Güç Eğrisi",
            "💨 Rüzgar Analizi"
        ]
        user_role = st.session_state.user.get('role', '')
        if user_role == "Sistem Yöneticisi":
            an_menu_items.append("🛡️ Değişiklik & Denetim Logları")

        curr_username = st.session_state.get('username') or st.session_state.user.get('username')
        an_menu_items = filter_menu_items(user_role, 'analysis', an_menu_items, username=curr_username)
        if not an_menu_items:
            an_menu_items = ["Yetkisiz"]

        _resolve_nav_target_if_any('an_menu_radio', an_menu_items)

        _AN_GROUPS = [
            ("📊 Türbin Analiz", [
                "📈 Performans ve Güç Eğrisi",
                "💨 Rüzgar Analizi",
                "🛡️ Değişiklik & Denetim Logları"
            ]),
        ]

        page = render_grouped_sidebar_navigation(
            menu_items=an_menu_items,
            groups=_AN_GROUPS,
            standalone_items=[],
            state_key="an_menu_radio",
            key_prefix="an",
            menu_title=""
        )

        render_date_and_engineering_filters(key_suffix="an")

        render_logout_button(key_suffix="an")
    return page


def render_sidebar_inventory() -> str:
    """Renders Module 4 (Varlık ve Ana Veri Merkezi) sidebar. Returns selected page."""
    with st.sidebar:
        render_sidebar_header()
        _render_module_switch_and_banner(
            "switch_mod_inv_btn",
            "<div style='background: #f0fdf4; border-left: 3px solid #16a34a; padding: 8px 12px; border-radius: 6px; font-size: 12px; font-weight: bold; color: #14532d; margin-bottom: 15px;'>🏛️ Modül: Varlık ve Ana Veri Merkezi</div>",
        )

        user = st.session_state.get('user', {}) or {}
        user_role = user.get('role', '')
        curr_username = user.get('username')

        all_assets_items = [
            "📊 Envanter Özeti & Veri Sağlığı",
            "🏭 Santraller & Türbin Envanteri",
            "⚡ Güç Trafoları & Şalt Ekipmanları",
            "👷 Personel & Temsilcilik Sicili",
            "📋 Parametre & Açılır Liste Sözlüğü",
            "📥 Toplu Excel Aktarım & Şablonlar",
        ]
        assets_menu_items = filter_menu_items(user_role, 'inventory', all_assets_items, username=curr_username)
        if not assets_menu_items:
            assets_menu_items = ["📊 Envanter Özeti & Veri Sağlığı"]

        _ASSETS_GROUPS = [
            ("🏛️ Ana Veri Sicili", [
                "🏭 Santraller & Türbin Envanteri",
                "⚡ Güç Trafoları & Şalt Ekipmanları",
                "👷 Personel & Temsilcilik Sicili",
            ]),
            ("📥 Veri Yönetimi", [
                "📋 Parametre & Açılır Liste Sözlüğü",
                "📥 Toplu Excel Aktarım & Şablonlar",
            ]),
        ]
        _ASSETS_STANDALONE = ["📊 Envanter Özeti & Veri Sağlığı"]

        page = render_grouped_sidebar_navigation(
            menu_items=assets_menu_items,
            groups=_ASSETS_GROUPS,
            standalone_items=_ASSETS_STANDALONE,
            state_key="assets_menu_radio",
            key_prefix="ast",
            menu_title=""
        )

        render_logout_button(key_suffix="inv")
    return page


def render_sidebar_forecast() -> str:
    """Renders Module 5 (Forecast & Weather) sidebar. Returns selected page."""
    with st.sidebar:
        render_sidebar_header()
        _render_module_switch_and_banner(
            "switch_mod_fc_btn",
            "<div style='background: #f0f9ff; border-left: 3px solid #0284c7; padding: 8px 12px; border-radius: 6px; font-size: 12px; font-weight: bold; color: #0c4a6e; margin-bottom: 15px;'>🌤️ Modül: Tahmin & Meteoroloji</div>",
        )

        render_plant_selector_and_load_data(key_suffix="fc", load_data=False)

        user_role = st.session_state.user.get('role', '')
        curr_username = st.session_state.get('username') or st.session_state.user.get('username')
        _is_msk = (str(curr_username or '').strip().lower() == "mskaraoglu")
        fc_menu_items = [
            "⚡ Türbin Mikro-Üretim Tahmini",
            "❄️ Buzlanma & İSG Emniyeti [Deneysel Model]",
            "🎯 Tahmin vs. Gerçekleşen Doğrulama",
        ]
        if _is_msk:
            fc_menu_items.extend([
                "🗺️ ERA5 İklim & Rüzgar Sapma Haritası",
            ])

        fc_menu_items = filter_menu_items(user_role, 'forecast', fc_menu_items, username=curr_username)
        if not fc_menu_items:
            fc_menu_items = ["Yetkisiz"]

        _resolve_nav_target_if_any('fc_menu_radio', fc_menu_items)

        _FC_GROUPS = [
            ("🌤️ Üretim & Hava", [
                "⚡ Türbin Mikro-Üretim Tahmini",
                "❄️ Buzlanma & İSG Emniyeti [Deneysel Model]",
                "🎯 Tahmin vs. Gerçekleşen Doğrulama",
                "🗺️ ERA5 İklim & Rüzgar Sapma Haritası"
            ])
        ]

        page = render_grouped_sidebar_navigation(
            menu_items=fc_menu_items,
            groups=_FC_GROUPS,
            standalone_items=[],
            state_key="fc_menu_radio",
            key_prefix="fc",
            menu_title=""
        )

        render_logout_button(key_suffix="fc")
    return page
