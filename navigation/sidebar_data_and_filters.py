"""
Navigation Sidebar Plant Data Loader & Engineering/Date Filters
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Santral seçici, SCADA/Event Parquet yükleme orkestrasyonu, merkezi tarih filtresi
ve mühendislik normalizasyon anahtarlarını yönetir.
"""

import datetime
import logging
import pandas as pd
import streamlit as st

from utils.state_manager import clear_all_caches, enforce_memory_budget, release_os_memory
from services.plant_data_service import (
    get_power_curve_metadata,
    load_scada_for_plant,
    load_event_for_plant,
    apply_density_mode,
)

try:
    from config.scada_column_profiles import profile_covers as _profile_covers
except Exception:  # pragma: no cover
    def _profile_covers(_loaded, _wanted):
        # Sözleşme modülü yoksa güvenli tarafta kal: her zaman yeniden yükle.
        return False

# M3: istenen profil sayfa bazlı çözülür (sayfa menüsü çizilmeden ÖNCEki
# etikete göre; bir adım gecikme kapsama kuralıyla tolere edilir).
# Tanınmayan sayfa "full" alır (fail-safe). Modül düzeyi yedek:
_WANTED_SCADA_PROFILE = "full"


def _wanted_profile_for_sidebar(key_suffix, page_label):
    """O anki sidebar sayfası için istenen SCADA profili (ad ya da ad listesi)."""
    try:
        from config.scada_column_profiles import wanted_scada_profile as _wsp
        return _wsp(key_suffix, page_label)
    except Exception:
        return "full"

try:
    from config.plant_registry import get_default_plant_id as _default_plant_id
except Exception:  # pragma: no cover
    def _default_plant_id() -> str:
        return "2 - Bandirma WPP"

logger = logging.getLogger("Sidebar")

HEADER_PLANT_KEY = "header_active_plant"
HEADER_PLANT_PENDING = "_hdr_plant_pending"


def render_plant_selector_and_load_data(key_suffix: str, load_data: bool = True, load_scada: bool = True, load_event: bool = True, apply_event_overrides: bool = True) -> str:
    """
    Renders the plant dropdown or display, detects plant changes,
    and delegates SCADA + Event Parquet data loading to PlantDataService.
    `apply_event_overrides=False` iken event ham okunur (majör ezme atlanır);
    gerçekten event kullanan sekme override'u kendisi uygular.
    Returns the active plant name.
    """
    if not load_data:
        load_scada = False
        load_event = False

    mapping_dict_all = st.session_state.get('pc_mapping_all')
    curves_dict = st.session_state.get('pc_curves')
    site_list = st.session_state.get('pc_site_list')
    if not (mapping_dict_all and curves_dict and site_list):
        mapping_dict_all, curves_dict, site_list = get_power_curve_metadata()
        if mapping_dict_all:
            st.session_state['pc_mapping_all'] = mapping_dict_all
            st.session_state['pc_curves'] = curves_dict
        if site_list:
            st.session_state['pc_site_list'] = site_list

    from utils.role_manager import (
        has_all_plants_access as _has_all_plants,
        filter_authorized_plants as _filter_auth_plants,
    )
    _uobj = st.session_state.get('user') or {}
    try:
        user_plant = _uobj.get('plant', 'Tümü')
        user_role = _uobj.get('role', '')
    except Exception:
        user_plant = ''
        user_role = ''
    try:
        _has_all = bool(_has_all_plants(user_role, user_plant))
    except Exception as exc_role:
        logger.warning("Tüm-saha yetkisi denetlenemedi (%s); kısıtlı görünüm uygulanıyor.", exc_role)
        _has_all = False
    if _has_all:
        allowed_plants = list(site_list or [])
    else:
        try:
            allowed_plants = list(
                _filter_auth_plants(site_list or [], role=user_role, user_plant=user_plant) or []
            )
        except Exception as exc_flt:
            logger.warning("Yetkili santral listesi çözülemedi (%s); fail-closed boş liste.", exc_flt)
            allowed_plants = []
    if not allowed_plants:
        # Kısıtlı kullanıcının atanmış sahası rüzgâr listesinde yoksa (örn. HPP) veya
        # yetki çözülemezse serbest seçiciye / site_list[0]'a ASLA düşme.
        st.session_state['selected_plant'] = None
        for _k in (
            'df_scada', 'df_event', 'df_scada_recent', '_loaded_plant',
            '_loaded_plant_yukleme', '_plant_desc', '_loaded_mode', 'pc_mapping',
        ):
            st.session_state.pop(_k, None)
        try:
            st.warning("Bu modül için yetkili rüzgâr santrali bulunamadı.")
        except Exception:
            pass
        return None

    if _has_all:
        _dp = _default_plant_id()
        _sel = st.session_state.get('selected_plant')
        active_plant = (
            _sel if _sel in allowed_plants
            else (_dp if _dp in allowed_plants else allowed_plants[0])
        )
    else:
        if user_plant in allowed_plants:
            active_plant = user_plant
        else:
            _sel = st.session_state.get('selected_plant')
            active_plant = _sel if _sel in allowed_plants else allowed_plants[0]
        st.markdown(f"📍 Sorumlu Saha: **{active_plant}**")

    st.session_state['selected_plant'] = active_plant
    if mapping_dict_all and active_plant in mapping_dict_all:
        st.session_state['pc_mapping'] = mapping_dict_all[active_plant]

    _LIGHT_PAGES = {
        "📈 Performans & Üretim Özeti", "Performans & Üretim Özeti", "Yönetici Özeti",
        "🌪️ Rüzgar Senaryosu (Deneysel)", "Rüzgar Senaryosu (Deneysel)", "Bütçe & Rüzgar Senaryosu Analizi (Deneysel)",
        "⚡ Türbin Mikro-Üretim Tahmini", "Türbin Mikro-Üretim Tahmini",
        "❄️ Buzlanma & İSG Emniyeti [Deneysel Model]", "Buzlanma & İSG Emniyeti [Deneysel Model]",
        "🎯 Tahmin vs. Gerçekleşen Doğrulama", "Tahmin vs. Gerçekleşen Doğrulama",
        "📊 GÖP Tahmin Performans & KPI", "GÖP Tahmin Performans & KPI",
    }
    _menu_key = {"turb": "sidebar_menu_radio", "op": "op_menu_radio",
                 "an": "an_menu_radio", "fc": "fc_menu_radio"}.get(key_suffix, "")
    _is_light = bool(_menu_key) and st.session_state.get(_menu_key) in _LIGHT_PAGES
    if _is_light:
        if st.session_state.get('_loaded_plant') != active_plant:
            for _k in ('df_scada', 'df_event', 'df_scada_recent'):
                st.session_state.pop(_k, None)
            try:
                from utils.state_manager import enforce_memory_budget_bytes as _emb
                _emb()
            except Exception:
                pass
        try:
            from services.plant_data_service import describe_plant as _desc_p
            _dl = st.session_state.get('_plant_desc')
            if not _dl or _dl.get('plant') != active_plant:
                _dl = _desc_p(active_plant)
                _dl['plant'] = active_plant
                st.session_state['_plant_desc'] = _dl
        except Exception:
            pass
        return active_plant

    want_window = (key_suffix == "an")
    prev_mode = st.session_state.get('_loaded_mode')
    mode = 'window' if want_window else 'ytd'
    mode_changed = (prev_mode is not None and prev_mode != mode)

    plant_changed = (st.session_state.get('_loaded_plant') != active_plant)
    if not load_data or (not load_scada and not load_event):
        if plant_changed:
            for _k in ('df_scada', 'df_event', 'df_scada_recent', '_loaded_scada_profile'):
                st.session_state.pop(_k, None)
            try:
                clear_all_caches()
                release_os_memory()
            except Exception:
                pass
        return active_plant

    scada_missing = load_scada and ('df_scada' not in st.session_state or st.session_state.get('df_scada') is None or getattr(st.session_state.get('df_scada'), 'empty', False))
    event_missing = load_event and ('df_event' not in st.session_state or st.session_state.get('df_event') is None or getattr(st.session_state.get('df_event'), 'empty', False))

    # M2 profil izleme: yüklü profil isteneni kapsamıyorsa (dar -> geniş geçiş)
    # yeniden yüklenir; yüklü profil daha genişse disk okuması atlanır.
    # M3: istenen profil o anki sidebar sayfasından çözülür (fail-safe "full").
    _page_label_now = st.session_state.get(_menu_key) if _menu_key else None
    _WANTED_SCADA_PROFILE = _wanted_profile_for_sidebar(key_suffix, _page_label_now)
    _loaded_profile = st.session_state.get('_loaded_scada_profile')
    _profile_yetersiz = bool(
        load_scada
        and _loaded_profile is not None
        and not _profile_covers(_loaded_profile, _WANTED_SCADA_PROFILE)
    )

    eff_start = None
    eff_end = None
    range_gap = False
    try:
        from services.plant_data_service import default_start_for_plant as _ytd_start
        from services.plant_data_service import describe_plant as _desc_plant
        _ytd = _ytd_start(active_plant)
        if want_window:
            _g = st.session_state.get('global_date_picker')

            def _iso(x):
                try:
                    return x.isoformat()[:10] if hasattr(x, 'isoformat') else str(x)[:10]
                except Exception:
                    return None

            def _default_30d():
                _desc0 = st.session_state.get('_plant_desc')
                if not _desc0 or _desc0.get('plant') != active_plant:
                    _desc0 = _desc_plant(active_plant)
                    _desc0['plant'] = active_plant
                    st.session_state['_plant_desc'] = _desc0
                import datetime as _dt
                _mx = _desc0.get('max_date') or _dt.date.today()
                if hasattr(_mx, 'isoformat'):
                    _mx = _mx.isoformat()[:10]
                _e = str(_mx)
                _s = (_dt.date.fromisoformat(_e) - _dt.timedelta(days=29)).isoformat()
                return _s, _e

            loaded_start = st.session_state.get('_loaded_range_start')
            loaded_end = st.session_state.get('_loaded_range_end')
            _act_mode = st.session_state.get('active_filter_mode')
            if plant_changed and _act_mode in ('all', '30d', '7d', '24h'):
                _desc0 = _desc_plant(active_plant)
                _desc0['plant'] = active_plant
                st.session_state['_plant_desc'] = _desc0
                import datetime as _dt
                _mn = _desc0.get('min_date')
                _mx = _desc0.get('max_date') or _dt.date.today()
                if _act_mode == 'all' and _mn is not None:
                    eff_start, eff_end = _iso(_mn), _iso(_mx)
                elif _act_mode == '7d':
                    eff_start, eff_end = _iso(max(_mn, _mx - _dt.timedelta(days=6)) if _mn else (_mx - _dt.timedelta(days=6))), _iso(_mx)
                elif _act_mode == '24h':
                    _now_d = _dt.datetime.now()
                    eff_start, eff_end = _iso((_now_d - _dt.timedelta(hours=24)).date()), _iso(_now_d.date())
                else:
                    eff_start, eff_end = _default_30d()
                range_gap = True
            elif mode_changed:
                eff_start, eff_end = _default_30d()
                range_gap = True
            elif isinstance(_g, (tuple, list)) and len(_g) >= 2 and _g[0] and _g[1]:
                eff_start, eff_end = _iso(_g[0]), _iso(_g[1])
                range_gap = bool(
                    not loaded_start or not loaded_end
                    or (eff_start and loaded_start and eff_start < loaded_start)
                    or (eff_end and loaded_end and eff_end > loaded_end))
            elif loaded_start and loaded_end:
                eff_start, eff_end = loaded_start, loaded_end
                range_gap = False
            else:
                eff_start, eff_end = _default_30d()
                range_gap = True
        else:
            _g = st.session_state.get('global_date_picker')
            need_start = None
            if isinstance(_g, (tuple, list)) and len(_g) >= 1 and _g[0]:
                _g0 = _g[0]
                need_start = _g0.isoformat()[:10] if hasattr(_g0, 'isoformat') else str(_g0)[:10]
            eff_start = need_start if (need_start and (_ytd is None or need_start < _ytd)) else None
            loaded_start = st.session_state.get('_loaded_range_start')
            range_gap = bool(eff_start and loaded_start and eff_start < loaded_start)
    except Exception:
        eff_start, eff_end, range_gap = None, None, False

    if plant_changed or scada_missing or event_missing or range_gap or mode_changed or _profile_yetersiz:
        if plant_changed or mode_changed or range_gap:
            st.session_state.pop('df_daily_summary', None)
            st.session_state.pop('_daily_summary_plant', None)
            st.session_state.pop('_cache_perf_grid_summary', None)
        if plant_changed or mode_changed:
            st.session_state.pop('df_scada', None)
            st.session_state.pop('df_event', None)
            st.session_state.pop('df_scada_recent', None)
            st.session_state.pop('_loaded_scada_profile', None)
            if mode_changed:
                st.session_state.pop('global_date_picker_an_initialized', None)
            st.session_state.pop('_loaded_range_start', None)
            st.session_state.pop('_loaded_range_end', None)
            if plant_changed:
                st.session_state['_prev_date_picker_for_switch'] = st.session_state.get('global_date_picker')
                st.session_state.pop('_plant_desc', None)
                st.session_state.pop('global_date_picker', None)
                st.session_state.pop('global_start_date', None)
                st.session_state.pop('global_end_date', None)
                st.session_state.pop('_date_filter_plant', None)
                # Sayfa tarih widget'ı eski santralin aralığını taşıyıp
                # st.date_input'ı patlatmasın: görünüm tohumdan kırpıp kurar.
                st.session_state.pop('pc_page_date_picker_widget', None)
                st.session_state.pop('pc_page_date_picker', None)
                st.session_state.pop('_pc_date_widget_plant', None)
                for _wk in [k for k in list(st.session_state.keys()) if str(k).startswith('global_date_picker_widget_')]:
                    st.session_state.pop(_wk, None)
            clear_all_caches()
            enforce_memory_budget()

        st.session_state['_loaded_plant'] = active_plant
        st.session_state['_loaded_mode'] = mode

        if load_scada:
            # Yalnızca profil yükseltmesi gerekiyorsa aynı pencere yeniden okunur;
            # aralık/tesis/mode değişmediyse eff_* değerleri aynen korunur.
            if _profile_yetersiz and not (plant_changed or mode_changed or range_gap or scada_missing):
                eff_start = st.session_state.get('_loaded_range_start') or eff_start
                eff_end = st.session_state.get('_loaded_range_end') or eff_end
            df_scada, df_recent = load_scada_for_plant(active_plant, start_date=eff_start, end_date=eff_end,
                                                       column_profile=_WANTED_SCADA_PROFILE)
            if df_scada is not None:
                st.session_state['df_scada'] = df_scada
                st.session_state['_loaded_scada_profile'] = _WANTED_SCADA_PROFILE
                if df_recent is not None:
                    st.session_state['df_scada_recent'] = df_recent
                else:
                    st.session_state.pop('df_scada_recent', None)
            else:
                st.session_state.pop('df_scada', None)
                st.session_state.pop('df_scada_recent', None)
                st.session_state.pop('_loaded_scada_profile', None)

        if load_event:
            df_event = load_event_for_plant(active_plant, apply_overrides=apply_event_overrides)
            if df_event is not None:
                st.session_state['df_event'] = df_event
            else:
                st.session_state.pop('df_event', None)

        try:
            st.session_state['_loaded_range_start'] = eff_start or _ytd_start(active_plant)
            if eff_end:
                st.session_state['_loaded_range_end'] = eff_end
            else:
                st.session_state.pop('_loaded_range_end', None)
        except Exception:
            pass

    return active_plant


def render_page_header_with_plant(title, subtitle="", icon=""):
    """Sayfa başlığı (sol) + ortak santral seçici (sağ, ◀ select ▶)."""
    from theme import render_page_header
    h1, h2 = st.columns([7, 3])
    with h1:
        render_page_header(title, subtitle, icon, border=False)
    with h2:
        render_header_plant_selector()
    st.markdown("<div style='height:3px; background: linear-gradient(90deg, #F47B20, #007BC0); "
                "border-radius:2px; margin: 2px 0 12px 0;'></div>", unsafe_allow_html=True)
    return st.session_state.get('selected_plant')


def render_header_plant_selector():
    """Sayfa başlığı sağına konan ortak santral seçici (◀ select ▶)."""
    from config.plant_registry import get_default_plant_id as _dpid_h
    try:
        site_list = st.session_state.get('pc_site_list')
        if not site_list:
            from services.plant_data_service import get_power_curve_metadata as _gpcm_h
            _, _, site_list = _gpcm_h()
            if site_list:
                st.session_state['pc_site_list'] = site_list
    except Exception:
        site_list = []
    from utils.role_manager import (
        has_all_plants_access as _has_all_plants_h,
        filter_authorized_plants as _filter_auth_plants_h,
    )
    try:
        _uobj = st.session_state.get('user') or {}
        _uplant = _uobj.get('plant', 'Tümü')
        _urole = _uobj.get('role', '')
    except Exception:
        _uplant = ''
        _urole = ''
    try:
        _has_all_h = bool(_has_all_plants_h(_urole, _uplant))
    except Exception as exc_role_h:
        logger.warning("Header tüm-saha yetkisi denetlenemedi (%s); kısıtlı görünüm uygulanıyor.", exc_role_h)
        _has_all_h = False
    if _has_all_h:
        _options = list(site_list or [])
    else:
        try:
            _options = list(
                _filter_auth_plants_h(site_list or [], role=_urole, user_plant=_uplant) or []
            )
        except Exception as exc_flt_h:
            logger.warning("Header yetkili santral listesi çözülemedi (%s); fail-closed boş liste.", exc_flt_h)
            _options = []
    if not _options:
        if not _has_all_h:
            st.session_state['selected_plant'] = None
            try:
                st.warning("Bu modül için yetkili rüzgâr santrali bulunamadı.")
            except Exception:
                pass
            return None
        return st.session_state.get('selected_plant') or _dpid_h()
    if not _has_all_h and len(_options) == 1:
        st.session_state['selected_plant'] = _options[0]
        return _options[0]
    _dp = _dpid_h()
    cur = st.session_state.get('selected_plant') or _dp
    if cur not in _options:
        cur = _options[0]
    _bekleyen = st.session_state.pop(HEADER_PLANT_PENDING, None)
    if _bekleyen in _options:
        st.session_state[HEADER_PLANT_KEY] = _bekleyen
        st.session_state['selected_plant'] = _bekleyen
        cur = _bekleyen
    if st.session_state.get(HEADER_PLANT_KEY) not in _options:
        st.session_state[HEADER_PLANT_KEY] = cur
    c_prev, c_sel, c_next = st.columns([1, 6, 1], gap="small")
    with c_prev:
        st.markdown("<div style='margin-top: 29px;'></div>", unsafe_allow_html=True)
        if st.button("◀", key="hdr_prev_plant", help="Önceki Santral", width="stretch"):
            try:
                _b = _options.index(st.session_state.get(HEADER_PLANT_KEY, cur))
            except ValueError:
                _b = 0
            st.session_state['selected_plant'] = _options[(_b - 1) % len(_options)]
            st.session_state[HEADER_PLANT_PENDING] = st.session_state['selected_plant']
            st.rerun()
    with c_sel:
        def _on_hdr():
            _sec = st.session_state.get(HEADER_PLANT_KEY)
            if _sec and _sec != st.session_state.get('selected_plant'):
                st.session_state['selected_plant'] = _sec
        try:
            _idx = _options.index(st.session_state.get(HEADER_PLANT_KEY, cur))
        except ValueError:
            _idx = 0
        st.selectbox("🏭 Aktif Santral", _options, index=_idx,
                     key=HEADER_PLANT_KEY, on_change=_on_hdr)
    with c_next:
        st.markdown("<div style='margin-top: 29px;'></div>", unsafe_allow_html=True)
        if st.button("▶", key="hdr_next_plant", help="Sonraki Santral", width="stretch"):
            try:
                _b = _options.index(st.session_state.get(HEADER_PLANT_KEY, cur))
            except ValueError:
                _b = 0
            st.session_state['selected_plant'] = _options[(_b + 1) % len(_options)]
            st.session_state[HEADER_PLANT_PENDING] = st.session_state['selected_plant']
            st.rerun()
    return st.session_state.get('selected_plant') or cur


def render_date_and_engineering_filters(key_suffix: str):
    """
    Renders central date filter presets (24h, 7d, 30d, all, custom),
    air density toggle, curtailment filter toggle, and scatter plot toggle.
    """
    _df_scada_curr = st.session_state.get('df_scada')
    _has_df = (_df_scada_curr is not None and not getattr(_df_scada_curr, 'empty', True))
    _active_p = st.session_state.get('selected_plant', '')
    from services.plant_data_service import session_plant_desc, describe_plant
    _pdesc = session_plant_desc()
    if not _pdesc or _pdesc.get('plant') != _active_p:
        _pdesc = describe_plant(_active_p)
        _pdesc['plant'] = _active_p
        st.session_state['_plant_desc'] = _pdesc
    if not (_has_df or (_pdesc.get('min_date') and _pdesc.get('max_date'))):
        return
    if _has_df:
        _time_col_g = None
        for _c in _df_scada_curr.columns:
            if pd.api.types.is_datetime64_any_dtype(_df_scada_curr[_c]):
                _time_col_g = _c
                break
        if not _time_col_g:
            _time_col_g = _df_scada_curr.columns[0]
            if not pd.api.types.is_datetime64_any_dtype(_df_scada_curr[_time_col_g]):
                _df_scada_curr[_time_col_g] = pd.to_datetime(_df_scada_curr[_time_col_g], errors='coerce')
    else:
        _time_col_g = _pdesc.get('time_col')
        if not _time_col_g:
            return
        _df_scada_curr = None
    _min_d = _pdesc.get('min_date')
    _max_d = _pdesc.get('max_date')
    if _min_d is None or _max_d is None:
        if _df_scada_curr is None:
            return
        _min_d = _df_scada_curr[_time_col_g].min().date()
        _max_d = _df_scada_curr[_time_col_g].max().date()
    if _df_scada_curr is not None:
        del _df_scada_curr
        _df_scada_curr = None

    st.markdown("<hr style='margin: 10px 0; border-color: rgba(255,255,255,0.1);'/>", unsafe_allow_html=True)
    st.markdown(f"<div style='margin-bottom:10px;'><strong style='font-size: 14px; color: #f8fafc;'>🗓️ Tarih Filtresi</strong><br/><span style='font-size: 11px; color: #94a3b8;'>Veritabanı: {_min_d.strftime('%d.%m.%Y')} - {_max_d.strftime('%d.%m.%Y')}</span></div>", unsafe_allow_html=True)

    _now = datetime.datetime.now()
    _today = _now.date()

    _range_24h = ((_now - datetime.timedelta(hours=24)).date(), _today)
    _range_7d = (max(_min_d, _max_d - datetime.timedelta(days=6)), _max_d)
    _range_30d = (max(_min_d, _max_d - datetime.timedelta(days=29)), _max_d)
    _range_all = (_min_d, _max_d)

    if key_suffix == "an":
        _curr_plant = st.session_state.get('selected_plant', '')
        if 'global_date_picker_an_initialized' not in st.session_state:
            from utils.date_filter_store import set_global_range
            set_global_range(st.session_state, _range_30d[0], _range_30d[1], '30d')
            st.session_state['global_date_picker_an_initialized'] = True
            st.session_state['_loaded_plant_an_last'] = _curr_plant
        elif st.session_state.get('_loaded_plant_an_last') != _curr_plant or 'global_date_picker' not in st.session_state:
            from utils.date_filter_store import resolve_plant_switch_range
            resolve_plant_switch_range(
                st.session_state,
                {'all': _range_all, '30d': _range_30d, '7d': _range_7d, '24h': _range_24h},
                _min_d,
                _max_d,
                default_mode='30d',
            )
            st.session_state['_loaded_plant_an_last'] = _curr_plant
    else:
        _plant_df_changed = (st.session_state.get('_date_filter_plant') != _active_p)
        _cur_gp = st.session_state.get('global_date_picker')
        _out_of_bounds = (
            isinstance(_cur_gp, (tuple, list)) and len(_cur_gp) >= 2
            and isinstance(_cur_gp[0], datetime.date) and isinstance(_cur_gp[1], datetime.date)
            and (_cur_gp[1] < _min_d or _cur_gp[0] > _max_d)
        )
        if 'global_date_picker' not in st.session_state or _plant_df_changed or _out_of_bounds:
            from utils.date_filter_store import resolve_plant_switch_range
            resolve_plant_switch_range(
                st.session_state,
                {'all': _range_all, '30d': _range_30d, '7d': _range_7d, '24h': _range_24h},
                _min_d,
                _max_d,
                default_mode='30d',
            )
            st.session_state['_date_filter_plant'] = _active_p

    _pending_dr = st.session_state.pop('_pending_global_date_range', None)
    if isinstance(_pending_dr, (tuple, list)) and len(_pending_dr) >= 2 and _pending_dr[0] and _pending_dr[1]:
        from utils.date_filter_store import set_global_range as _set_gr_pend
        _p_mode = str(_pending_dr[2]) if len(_pending_dr) >= 3 and _pending_dr[2] else 'custom'
        _set_gr_pend(st.session_state, _pending_dr[0], _pending_dr[1], _p_mode)

    _curr_r = st.session_state.get('global_date_picker', _range_30d)
    if not isinstance(_curr_r, (tuple, list)) or len(_curr_r) < 2:
        _curr_r = _range_30d if key_suffix == "an" else (_min_d, _max_d)

    # 4 GB RAM koruması: `df_scada_recent` 30 günlük ikinci kopyası artık
    # peşin oluşturulmaz; analiz ekranları doğrudan `df_scada` üzerinden dilimler.

    _curr_mode = st.session_state.get('active_filter_mode')
    _is_24h = (_curr_mode == '24h' and _curr_r == _range_24h)
    _is_7d = (_curr_mode == '7d' and _curr_r == _range_7d) or (_curr_r == _range_7d and _curr_mode is None)
    _is_30d = (_curr_mode == '30d' and _curr_r == _range_30d) or (_curr_r == _range_30d and _curr_mode is None)
    _is_all = (_curr_mode == 'all' and _curr_r == _range_all) or (_curr_r == _range_all and _curr_mode is None)

    _is_custom = not (_is_24h or _is_7d or _is_30d or _is_all)
    if _is_custom:
        # P3-Y7: mod yazımı da merkezi tek-yazıcıdan (ayna anahtarlar senkron kalır).
        if isinstance(_curr_r, (tuple, list)) and len(_curr_r) >= 2 and _curr_r[0] and _curr_r[1]:
            from utils.date_filter_store import set_global_range as _sgr_custom
            _sgr_custom(st.session_state, _curr_r[0], _curr_r[1], 'custom')
        else:
            st.session_state['active_filter_mode'] = 'custom'

    def _apply_preset_date(range_tuple, mode_name):
        from utils.date_filter_store import set_global_range
        set_global_range(st.session_state, range_tuple[0], range_tuple[1], mode_name)
        st.rerun()

    # Yıl + ay hızlı seçimi: en üstte yıl, altında 3x4 ay ızgarası, en altta manuel aralık.
    from utils.date_filter_store import month_range as _month_range
    from utils.date_filter_store import months_span as _months_span
    _mon_key = f"date_months_sel_{key_suffix}"
    _sel_months = st.session_state.get(_mon_key)
    if not isinstance(_sel_months, list):
        _sel_months = []
        st.session_state[_mon_key] = _sel_months
    try:
        _sel_set = {(int(y), int(m)) for y, m in _sel_months}
    except Exception:
        _sel_set = set()
    _db_years = list(range(_min_d.year, _max_d.year + 1))
    # Varsayılan her zaman en güncel yıl; kullanıcı seçimi widget anahtarında korunur.
    _def_year = _max_d.year
    _year_key = f"date_year_sel_{key_suffix}"
    _pending_ykey = f"_pending_{_year_key}"
    # Selectbox oluşturulmadan önce bekleyen yıl değişimini uygula
    # (oluşturulmuş widget anahtarına yazmak StreamlitAPIException patlatır).
    _pend_y = st.session_state.pop(_pending_ykey, None)
    try:
        _pend_y = int(_pend_y)
    except (TypeError, ValueError):
        _pend_y = None
    if _pend_y in _db_years:
        st.session_state[_year_key] = _pend_y
    if _year_key not in st.session_state or st.session_state.get(_year_key) not in _db_years:
        st.session_state[_year_key] = _def_year
        st.session_state[f"date_months_sel_{key_suffix}"] = []
    _sel_year = st.selectbox("📅 Yıl:", _db_years, key=_year_key)
    try:
        _sel_year = int(_sel_year)
    except Exception:
        _sel_year = _def_year
    _MON_SHORT = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]
    for _mr in range(4):
        _mcols = st.columns(3)
        for _mc in range(3):
            _m = _mr * 3 + _mc + 1
            _mrng = _month_range(_sel_year, _m, _min_d, _max_d)
            _mlab = _MON_SHORT[_m - 1]
            with _mcols[_mc]:
                if _mrng is None:
                    st.button(_mlab, width="stretch", disabled=True, key=f"date_mon_{_sel_year}_{_m:02d}_{key_suffix}")
                else:
                    _is_mon = (_sel_year, _m) in _sel_set
                    if st.button(_mlab, width="stretch", type="primary" if _is_mon else "secondary", key=f"date_mon_{_sel_year}_{_m:02d}_{key_suffix}"):
                        _pair = (_sel_year, _m)
                        if _pair in _sel_set:
                            _sel_set.discard(_pair)
                        else:
                            _sel_set.add(_pair)
                        _new_sel = sorted(_sel_set)
                        st.session_state[_mon_key] = [[int(y), int(m)] for y, m in _new_sel]
                        _span = _months_span(_new_sel, _min_d, _max_d)
                        if _span is None:
                            _span = _months_span([(_sel_year, mm) for mm in range(1, 13)], _min_d, _max_d) or (_min_d, _max_d)
                        _apply_preset_date(_span, 'custom')
    _ytd_col, _clr_col = st.columns(2)
    with _ytd_col:
        if st.button("📅 Yıl Başı–Bugün", width="stretch", key=f"date_mon_ytd_{key_suffix}", help="Sene başından (01.01) günümüze kadar filtreler"):
            from utils.date_filter_store import compute_ytd_range as _ytd_range
            _ytd_s, _ytd_e = _ytd_range(_today, _min_d, _max_d)
            if _ytd_e.year in _db_years:
                st.session_state[_pending_ykey] = _ytd_e.year
            _ytd_months = []
            _yy, _mm = _ytd_s.year, _ytd_s.month
            while (_yy, _mm) <= (_ytd_e.year, _ytd_e.month):
                _ytd_months.append([int(_yy), int(_mm)])
                _mm += 1
                if _mm > 12:
                    _mm = 1
                    _yy += 1
            st.session_state[_mon_key] = _ytd_months
            _apply_preset_date((_ytd_s, _ytd_e), 'custom')
    with _clr_col:
        if st.button("✖ Temizle", width="stretch", key=f"date_mon_clr_{key_suffix}", help="Ay seçimini temizler ve seçili yılın tamamını gösterir"):
            st.session_state[_mon_key] = []
            _fully = _months_span([(_sel_year, mm) for mm in range(1, 13)], _min_d, _max_d) or (_min_d, _max_d)
            _apply_preset_date(_fully, 'custom')

    st.markdown("<div style='margin-top: 10px;'></div>", unsafe_allow_html=True)

    if _is_custom:
        st.markdown("<div class='custom-date-active'>", unsafe_allow_html=True)
    else:
        st.markdown("<div class='custom-date-inactive'>", unsafe_allow_html=True)

    _curr_plant = st.session_state.get('selected_plant', '')
    if st.session_state.get('_last_date_picker_plant') != _curr_plant:
        st.session_state['_last_date_picker_plant'] = _curr_plant
        # P3-Y7: santral geçişi senkronu merkezi tek-yazıcıdan (aynalar + widget anahtarları).
        _plant_sw_mode = st.session_state.get('active_filter_mode') or 'custom'
        if isinstance(_curr_r, (tuple, list)) and len(_curr_r) >= 2 and _curr_r[0] and _curr_r[1]:
            from utils.date_filter_store import set_global_range as _sgr_plant
            _sgr_plant(st.session_state, _curr_r[0], _curr_r[1], _plant_sw_mode)
        else:
            _picker_key = f"global_date_picker_widget_{key_suffix}"
            st.session_state[_picker_key] = _curr_r
            st.session_state['global_date_picker'] = _curr_r

    _min_picker_limit = min(_min_d, _range_24h[0])
    _max_picker_limit = max(_max_d, _today)

    _picker_key = f"global_date_picker_widget_{key_suffix}"

    _p_val = st.session_state.get(_picker_key)
    if isinstance(_p_val, (tuple, list)) and len(_p_val) > 0:
        if isinstance(_p_val[0], datetime.date):
            _min_picker_limit = min(_min_picker_limit, _p_val[0])
        if len(_p_val) > 1 and isinstance(_p_val[1], datetime.date):
            _max_picker_limit = max(_max_picker_limit, _p_val[1])

    if _picker_key not in st.session_state:
        st.session_state[_picker_key] = _curr_r
    elif not isinstance(st.session_state[_picker_key], (tuple, list)):
        st.session_state[_picker_key] = _curr_r
    elif len(st.session_state[_picker_key]) == 0:
        st.session_state[_picker_key] = _curr_r

    _w_val = st.session_state.get(_picker_key)
    if isinstance(_w_val, (tuple, list)) and len(_w_val) >= 2:
        _d0, _d1 = _w_val[0], _w_val[1]
        if isinstance(_d0, datetime.date) and isinstance(_d1, datetime.date):
            if _d0 < _min_picker_limit or _d1 > _max_picker_limit:
                _min_picker_limit = min(_min_picker_limit, _d0)
                _max_picker_limit = max(_max_picker_limit, _d1)

    _g_sel_dates = st.date_input(
        "Özel Tarih Aralığı:",
        min_value=_min_picker_limit,
        max_value=_max_picker_limit,
        key=_picker_key
    )
    st.markdown("</div>", unsafe_allow_html=True)

    if isinstance(_g_sel_dates, (tuple, list)) and len(_g_sel_dates) == 2:
        from utils.date_filter_store import apply_custom_range
        if apply_custom_range(
            st.session_state, _g_sel_dates,
            [_range_all, _range_30d, _range_7d, _range_24h],
            skip_keys=(_picker_key,),
        ):
            st.rerun()

    # IEC 61400-12-1 Hava Yoğunluğu Düzeltmesi standart olarak her zaman aktiftir (sıcaklık verisi yoksa güvenli fallback).
    st.session_state['use_air_density_correction'] = True
    st.session_state['chk_norm_density'] = True
    apply_density_mode(st.session_state.get('df_event'), True)

    try:
        from utils.role_manager import is_owner_user as _is_owner_eng

        _is_owner_eng_v = bool(_is_owner_eng())
    except Exception:
        _is_owner_eng_v = False

    # Varsayılan state + metadata: her kullanıcıda her zaman çalışır (owner kapısının DIŞINDA).
    st.session_state.setdefault('use_curtailment_filter', True)
    st.session_state.setdefault('global_curtailment_toggle', True)
    st.session_state.setdefault('global_show_scatter', False)
    st.session_state.setdefault('show_scatter_plots', False)
    if 'turbine_metadata' not in st.session_state or not st.session_state['turbine_metadata']:
        from data_processor import load_turbine_metadata
        st.session_state['turbine_metadata'] = load_turbine_metadata()

    _eng_on = sum([
        1 if st.session_state.get('use_curtailment_filter', True) else 0,
        1 if st.session_state.get('global_show_scatter', False) else 0,
    ])
    if not _is_owner_eng_v:
        return
    with st.expander(f"⚙️ İleri Mühendislik & Normalizasyon ({_eng_on}/2 açık)", expanded=False):
        def on_global_curt_toggle():
            val = st.session_state.get(f'global_curtailment_toggle_{key_suffix}', True)
            st.session_state['use_curtailment_filter'] = val
            for k in ['filter_curtailment_pc', 'filter_curtailment_anom', 'grid_filter_curtailment_cb']:
                st.session_state[k] = val

        curtailment_toggle = st.toggle(
            "📉 Curtailment / YAT Bozulmalarını Filtrele",
            value=st.session_state.get('use_curtailment_filter', True),
            key=f"global_curtailment_toggle_{key_suffix}",
            on_change=on_global_curt_toggle,
            help="Saha talimat kayıtlarındaki kısıntı noktalarını güç eğrisi ve anomali analizlerinden temizler."
        )
        st.session_state['use_curtailment_filter'] = curtailment_toggle

        def on_global_scatter_toggle():
            val = st.session_state.get(f'global_show_scatter_{key_suffix}', False)
            st.session_state['show_scatter_plots'] = val

        scatter_toggle = st.toggle(
            "📊 Scatter Plotları Göster (Ham Noktalar)",
            value=st.session_state.get('global_show_scatter', False),
            key=f"global_show_scatter_{key_suffix}",
            on_change=on_global_scatter_toggle,
            help="Varsayılan olarak kapalıdır (RAM ve tarayıcı performansını korur)."
        )
        st.session_state['show_scatter_plots'] = scatter_toggle

        try:
            _pc_role = (st.session_state.get('user', {}) or {}).get('role', '')
        except Exception:
            _pc_role = ''
        if _pc_role == 'Sistem Yöneticisi':
            st.toggle(
                "⚡ Hesap Önbelleği (Hızlandırma)",
                value=st.session_state.get('perf_cache_toggle', False),
                key="perf_cache_toggle",
                help="Açıkken analiz hesap sonuçları bu oturumda (3 GB bütçeyle) saklanır; aynı filtreye dönüşler anında açılır. Kapalıyken her seferinde yeniden hesaplanır. Varsayılan: kapalı. Yalnızca yöneticilerde görünür."
            )

        st.markdown("<div style='font-size: 11px; color: #0284c7; background: #e0f2fe; border-left: 3px solid #0284c7; padding: 4px 8px; border-radius: 4px; margin-bottom: 4px;'>⚡ <strong>IEC 61400-12-1 Aktif (Standart):</strong> Rüzgar hızları anlık hava yoğunluğu (<i>ρ</i>) ile normalize ediliyor.</div>", unsafe_allow_html=True)
        if curtailment_toggle:
            st.markdown("<div style='font-size: 11px; color: #16a34a; background: #f0fdf4; border-left: 3px solid #16a34a; padding: 4px 8px; border-radius: 4px;'>📉 <strong>YAT / Curtailment Filtresi Aktif:</strong> Talimat saatlerindeki kısıntı bozulmaları filtreleniyor.</div>", unsafe_allow_html=True)
        if not scatter_toggle:
            st.markdown("<div style='font-size: 11px; color: #64748b; background: #f8fafc; border-left: 3px solid #94a3b8; padding: 4px 8px; border-radius: 4px; margin-bottom: 4px;'>🚀 <strong>RAM Koruma Aktif:</strong> Ağır scatter noktaları gizlendi.</div>", unsafe_allow_html=True)
