import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import numpy as np
import datetime
from theme import inject_corporate_css, render_section_header
from config.plant_registry import get_default_plant_id
from navigation.sidebar import render_page_header_with_plant

inject_corporate_css()
render_page_header_with_plant("Performans ve Güç Eğrisi", "Türbin bazlı performans kutucukları, güç eğrisi analizi ve karşılaştırması", "📈")
active_plant = st.session_state.get('selected_plant') or get_default_plant_id()

if 'df_scada' not in st.session_state or st.session_state['df_scada'] is None or st.session_state['df_scada'].empty:
    st.warning("Lütfen veri yükleme sayfasından SCADA verilerini yükleyin.")
    st.stop()
    
df_scada_raw = st.session_state['df_scada']
df_event_raw = st.session_state.get('df_event', pd.DataFrame())

from utils.column_resolver import resolve_columns
_perf_cols = resolve_columns(df_scada_raw, st.session_state.get('selected_plant'))
wind_col = _perf_cols['wind']
power_col = _perf_cols['power']
dir_col = _perf_cols['dir']
temp_col = _perf_cols['temp']

if not wind_col or not power_col:
    st.error("Gerekli rüzgar hızı veya aktif güç sütunları bulunamadı.")
    st.stop()

time_col = None
for col in df_scada_raw.columns:
    if pd.api.types.is_datetime64_any_dtype(df_scada_raw[col]):
        time_col = col
        break

if not time_col:
    time_col = df_scada_raw.columns[0]
    # P3-Y7 (P2 notu): oturumdaki paylaşılan çerçeveye yerinde yazım yok — kopya üzerinde dönüştür.
    if not pd.api.types.is_datetime64_any_dtype(df_scada_raw[time_col]):
        df_scada_raw = df_scada_raw.copy()
        df_scada_raw[time_col] = pd.to_datetime(df_scada_raw[time_col], errors='coerce')

from services.plant_data_service import session_plant_desc as _session_plant_desc
_desc = _session_plant_desc()
min_date = _desc.get('min_date') or df_scada_raw[time_col].min().date()
max_date = _desc.get('max_date') or df_scada_raw[time_col].max().date()

turbines = _desc.get('turbines') or sorted(df_scada_raw['Turbine'].unique().tolist())

# =========================================================================
# PERFORMANS VE GÜÇ EĞRİSİ SEKME MENÜSÜ
# =========================================================================
perf_tab_options = [
    "📊 Türbin Bazlı Performans Tablosu",
    "🧬 Deneysel Power Curve Analizi",
    "📈 Power Curve Analizi",
    "🔲 Power Curve Analizi",
    "📐 Karşılaştırmalı Pitch Analizi",
    "🧭 Kuzey Ayarı ve Yaw Gear & Yaw Ring Monitoring (Deneysel)"
]

if 'perf_tab_target' in st.session_state and st.session_state['perf_tab_target'] in perf_tab_options:
    st.session_state['perf_active_tab_nav'] = st.session_state.pop('perf_tab_target')
    st.session_state['perf_tab_radio_widget'] = st.session_state['perf_active_tab_nav']

saved_perf_tab = st.session_state.get('perf_active_tab_nav', perf_tab_options[0])
if saved_perf_tab not in perf_tab_options:
    saved_perf_tab = perf_tab_options[0]
# Deneysel yaw sekmesi yalnız Sistem Yöneticisi'ne görünür.
try:
    _perf_is_admin = ((st.session_state.get('user', {}) or {}).get('role', '') == 'Sistem Yöneticisi')
except Exception:
    _perf_is_admin = False
_YAW_TAB = "🧭 Kuzey Ayarı ve Yaw Gear & Yaw Ring Monitoring (Deneysel)"
_visible_perf_opts = list(perf_tab_options) if _perf_is_admin else [o for o in perf_tab_options if o != _YAW_TAB]
# GEÇİCİ DONDURMA (kullanıcı talebi): sarı/kırmızı statülü sekmeler menüde
# gizlenir. Geri almak için kümeden çıkarmak yeterli; dosya/veri silinmez,
# yönlendirici dalları ve DEACTIVE kaydı yerinde durur.
FROZEN_PERF_TABS = {"🧬 Deneysel Power Curve Analizi", "📈 Power Curve Analizi"}
_visible_perf_opts = [o for o in _visible_perf_opts if o not in FROZEN_PERF_TABS]
if saved_perf_tab not in _visible_perf_opts:
    saved_perf_tab = _visible_perf_opts[0]
    st.session_state['perf_active_tab_nav'] = saved_perf_tab
perf_tab_idx = _visible_perf_opts.index(saved_perf_tab)

from theme import render_horizontal_tabs

active_perf_tab = render_horizontal_tabs(
    _visible_perf_opts,
    key="perf_active_tab_nav",
    default_tab=saved_perf_tab
)
st.markdown("<div style='margin-bottom: 14px;'></div>", unsafe_allow_html=True)
st.session_state['perf_active_tab_nav'] = active_perf_tab

# Lazy event override: sidebar ham event yükler (ucuz parquet okuma); majör
# ezme yalnızca gerçekten event kullanan sekmede bir kez uygulanır. Power
# Curve ve diğer SCADA-sekmeler bu bloğu hiç beklemez.
_EVENT_TABS_NEED_OVERRIDE = frozenset({
    "📊 Türbin Bazlı Performans Tablosu",
    "🧭 Kuzey Ayarı ve Yaw Gear & Yaw Ring Monitoring (Deneysel)",
})
if active_perf_tab in _EVENT_TABS_NEED_OVERRIDE:
    try:
        from services.plant_data_service import load_event_for_plant as _ld_ev_an
        from services.major_downtime_service import apply_major_downtime_overrides as _apply_ov_an
        _ev_an = st.session_state.get('df_event')
        if _ev_an is None or getattr(_ev_an, 'empty', True):
            try:
                _ev_an = _ld_ev_an(active_plant, apply_overrides=False)
                if _ev_an is not None:
                    st.session_state['df_event'] = _ev_an
            except Exception:
                _ev_an = None
        if _ev_an is not None and not getattr(_ev_an, 'empty', True) and not dict(getattr(_ev_an, 'attrs', {}) or {}).get("major_overrides_applied"):
            st.session_state['df_event'] = _apply_ov_an(_ev_an, active_plant)
            df_event_raw = st.session_state.get('df_event', df_event_raw)
    except Exception:
        # Sessiz geç: event'siz de tablo SCADA ile render olur.
        pass

# Kendi zaman penceresini / tam geçmiş SCADA verisini kullanan alt görünümler:
# bu görünümlerde üstteki genel sıcaklık/tarih filtreleri gizlenir ve kullanılmayan
# filo snapshot hesabı tamamen atlanır.
SELF_WINDOWED_PC_VIEWS = frozenset({
    "🔄 Müdahale Öncesi / Sonrası Karşılaştırması",
    "📅 Çoklu Dönem Power Curve Karşılaştırması",
    "📉 Bozulma & İyileşme Tarihi Tespiti",
    "🚨 Toplu Bozulma & OEM Müdahale Tespiti",
})
_active_pc_subview = (
    st.session_state.get("_pending_unified_pc_view_sel")
    or st.session_state.get("unified_pc_view_sel")
    or st.session_state.get("_saved_unified_pc_view")
    or ""
)
_is_self_windowed_pc_view = (
    active_perf_tab == "🔲 Power Curve Analizi"
    and _active_pc_subview in SELF_WINDOWED_PC_VIEWS
)
_is_perf_grid_tab = (active_perf_tab == "📊 Türbin Bazlı Performans Tablosu")

# Hava Yoğunluğu, Meta Veri ve Temel Sabitler
from services.plant_data_service import ensure_plant_power_curve_state
meta_all = st.session_state.get('turbine_metadata', {})
plant_meta = meta_all.get(active_plant, {})
_mapping, _curves = ensure_plant_power_curve_state(active_plant, st.session_state)

p_col = power_col[0]
w_col = wind_col[0]

if 'deleted_points' not in st.session_state:
    st.session_state['deleted_points'] = set()

if 'draft_reports' not in st.session_state:
    st.session_state['draft_reports'] = []

if _is_self_windowed_pc_view or _is_perf_grid_tab:
    from services.performance_pipeline import resolve_session_flags
    use_density, _, _ = resolve_session_flags(st.session_state)
    if _is_perf_grid_tab:
        # Sol menü / üst başlık tarih aralığını kullan; yön/sıcaklık filtresi ve ağır
        # güç eğrisi snapshot hesabı SSOT günlük özet tablosunda gerekmediğinden atlanır.
        _gp_dates = st.session_state.get('global_date_picker', (min_date, max_date))
        if isinstance(_gp_dates, (tuple, list)) and len(_gp_dates) == 2:
            start_date, end_date = _gp_dates[0], _gp_dates[1]
        elif isinstance(_gp_dates, (tuple, list)) and len(_gp_dates) == 1:
            start_date = end_date = _gp_dates[0]
        else:
            start_date, end_date = min_date, max_date
        df_recent = st.session_state.get('df_scada_recent')
        if df_recent is not None and not df_recent.empty and time_col in df_recent.columns and start_date >= df_recent[time_col].min().date():
            _src_pg = df_recent
        else:
            _src_pg = df_scada_raw
        _ts_s = pd.Timestamp(start_date)
        _ts_e = pd.Timestamp(end_date) + pd.Timedelta(days=1)
        _t_pg = _src_pg[time_col]
        df_scada_period = _src_pg[(_t_pg >= _ts_s) & (_t_pg < _ts_e)]
        df_scada_filtered = df_scada_period
    else:
        start_date, end_date = min_date, max_date
        df_scada_filtered = pd.DataFrame()
        df_scada_period = pd.DataFrame()
    turb_dev_map = {}
    turb_net_map = None
    turb_knee_dev_map = {}
    model_champions = {}
    model_turb_map = {}
    all_champions = []
    removed_abnormal_rows = 0
else:
    # =========================================================================
    # GENEL FİLTRELER
    # =========================================================================
    render_section_header("⚙️ Genel Analiz Filtreleri")
    col_d, col_temp, col_date = st.columns(3)

    if dir_col:
        selected_dir_col = dir_col[0]
        with col_d:
            selected_dir_range = st.slider("Rüzgar Yönü Sektörü (°)", 0.0, 360.0, (0.0, 360.0), step=5.0, key=f"perf_dir_slider_{active_plant}")
    else:
        selected_dir_range = (0.0, 360.0)

    if temp_col:
        selected_temp_col = temp_col[0]
        # Filter out extreme sensor glitches (e.g. 205°C) for realistic slider limits
        _dq_low, _dq_high = _desc.get('temp_q_low'), _desc.get('temp_q_high')
        if _dq_low is not None and _dq_high is not None:
            q_low, q_high = float(_dq_low), float(_dq_high)
        else:
            q_low = float(df_scada_raw[selected_temp_col].quantile(0.0005))
            q_high = float(df_scada_raw[selected_temp_col].quantile(0.9995))
        min_t = float(max(-25.0, np.floor(q_low)))
        max_t = float(min(55.0, np.ceil(q_high)))
        with col_temp:
            selected_temp_range = st.slider("Ortam Sıcaklığı (°C)", min_t, max_t, (min_t, max_t), step=1.0, key=f"perf_temp_slider_{active_plant}")
    else:
        selected_temp_range = None

    default_pc_dates = st.session_state.get('global_date_picker', (min_date, max_date))

    # Santral değişiminde eski aralığın yeni [min_date, max_date] sınırlarını
    # aşması st.date_input'ı StreamlitValueAboveMaxError ile çökertir; tohum
    # her koşuda kırpılır, santral değiştiyse widget değeri sıfırlanır.
    from utils.date_filter_store import clamp_page_dates as _clamp_date_range
    from utils.date_filter_store import sync_page_date_widget as _sync_pc_widget
    _sync_pc_widget(st.session_state, 'pc_page_date_picker_widget',
                    '_pc_date_widget_plant', active_plant,
                    default_pc_dates, min_date, max_date)

    def on_pc_date_change():
        _sd = st.session_state.get('pc_page_date_picker_widget')
        if isinstance(_sd, (tuple, list)) and len(_sd) == 2:
            from utils.date_filter_store import apply_custom_range
            apply_custom_range(st.session_state, _sd, [],
                               skip_keys=("pc_page_date_picker_widget",))

    with col_date:
        c_d1, c_d2 = st.columns([1, 1])
        with c_d1:
            selected_dates = st.date_input(
                "Tarih Aralığı Seçiniz",
                min_value=min_date,
                max_value=max_date,
                key="pc_page_date_picker_widget",
                on_change=on_pc_date_change
            )
        with c_d2:
            pass
        filter_curtailment = st.session_state.get('use_curtailment_filter', True)

    if isinstance(selected_dates, (tuple, list)) and len(selected_dates) >= 1:
        pass
    else:
        selected_dates = _clamp_date_range(default_pc_dates, min_date, max_date)

    # Filtrelenmiş Ana SCADA Verisi
    if isinstance(selected_dates, (tuple, list)) and len(selected_dates) == 2:
        start_date, end_date = selected_dates
    elif isinstance(selected_dates, (tuple, list)) and len(selected_dates) == 1:
        start_date, end_date = selected_dates[0], selected_dates[0]
    else:
        start_date, end_date = min_date, max_date

    # Pencere kontrolü: Seçilen tarih aralığı bellekteki df_scada_raw'ın GERÇEK sınırlarını aşıyorsa parquet'den yükle
    _tc = time_col
    _raw_min = df_scada_raw[_tc].min().date() if (_tc in df_scada_raw.columns and not df_scada_raw.empty and pd.notna(df_scada_raw[_tc].min())) else None
    _raw_max = df_scada_raw[_tc].max().date() if (_tc in df_scada_raw.columns and not df_scada_raw.empty and pd.notna(df_scada_raw[_tc].max())) else None
    if _raw_min and _raw_max and (start_date < _raw_min or end_date > _raw_max):
        from services.plant_data_service import load_scada_for_plant
        from config.scada_column_profiles import get_profile_for_page as _page_prof
        _wanted_prof = _page_prof("views_analysis/1_Performans_ve_Guc_Egrisi.py")
        _fresh_scada, _fresh_rec = load_scada_for_plant(
            active_plant,
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
            column_profile=_wanted_prof,
        )
        if _fresh_scada is not None and not _fresh_scada.empty:
            df_scada_raw = _fresh_scada
            st.session_state['df_scada'] = _fresh_scada
            st.session_state['_loaded_scada_profile'] = _wanted_prof
            if _fresh_rec is not None:
                st.session_state['df_scada_recent'] = _fresh_rec
            st.session_state['_loaded_range_start'] = start_date.isoformat()
            st.session_state['_loaded_range_end'] = end_date.isoformat()

    # Hızlı RAM önbelleği (df_scada_recent): İstenen tarih son 30 günün içindeyse 1M satır yerine 125K satırdan dilimle
    df_recent = st.session_state.get('df_scada_recent')
    if df_recent is not None and not df_recent.empty and time_col in df_recent.columns and start_date >= df_recent[time_col].min().date():
        df_scada_source = df_recent
    else:
        df_scada_source = df_scada_raw

    _ts_s = pd.Timestamp(start_date)
    _ts_e = pd.Timestamp(end_date) + pd.Timedelta(days=1)
    _t_src = df_scada_source[time_col]
    df_scada_filtered = df_scada_source[(_t_src >= _ts_s) & (_t_src < _ts_e)]
    df_scada_period = df_scada_filtered

    if dir_col and selected_dir_range != (0.0, 360.0):
        df_scada_filtered = df_scada_filtered[(df_scada_filtered[selected_dir_col] >= selected_dir_range[0]) & (df_scada_filtered[selected_dir_col] <= selected_dir_range[1])]

    if temp_col and selected_temp_range and selected_temp_range != (min_t, max_t):
        df_scada_filtered = df_scada_filtered[(df_scada_filtered[selected_temp_col] >= selected_temp_range[0]) & (df_scada_filtered[selected_temp_col] <= selected_temp_range[1])]

    from services.performance_pipeline import build_fleet_performance_snapshot
    _snapshot = build_fleet_performance_snapshot(
        df_scada_period=df_scada_filtered,
        active_plant=active_plant,
        turbines=turbines,
        wind_col=w_col,
        power_col=p_col,
        temp_col=temp_col[0] if temp_col else None,
        time_col=time_col,
        pc_mapping=_mapping,
        pc_curves=_curves,
        plant_meta=plant_meta,
    )

    use_density = _snapshot.use_density
    df_scada_filtered = _snapshot.df_clean
    turb_dev_map = _snapshot.turb_dev_map
    turb_net_map = _snapshot.turb_net_map
    turb_knee_dev_map = _snapshot.turb_knee_dev_map
    model_champions = _snapshot.model_champions
    model_turb_map = _snapshot.model_turb_map
    all_champions = _snapshot.all_champions
    removed_abnormal_rows = _snapshot.removed_abnormal_rows

    if getattr(_snapshot, "removed_suspected_curtailment_rows", 0) > 0:
        st.caption(
            f"🛡️ Auto/Suspected Filo Kısıntı Koruması: Etiketsiz **{_snapshot.suspected_curtailment_intervals_count} dönem** "
            f"({_snapshot.removed_suspected_curtailment_rows:,} dilim) yalnızca güç eğrisi görünümünden temizlendi; üretim ve kayıp toplamları değişmedi."
        )

# Toplam dönem saati
total_days = (end_date - start_date).days + 1
period_hours = float(total_days * 24.0)

# Türbin nominal MW gücü (_curves varsa tam SCADA quantile taramasından kaçın)
if _curves:
    c_sample = list(_curves.values())[0]
    rated_kw_default = c_sample[c_sample.columns[1]].max()
else:
    rated_kw_default = df_scada_raw[p_col].quantile(0.99)
rated_mw_default = rated_kw_default / 1000.0

st.markdown("<div style='margin-bottom: 12px;'></div>", unsafe_allow_html=True)

# Lazy + tek-yuvali Event Log kirpmasi: yalnizca kullanan sekmelerde hesaplanir
df_event_filtered = pd.DataFrame()
if active_perf_tab == "📊 Türbin Bazlı Performans Tablosu" and not df_event_raw.empty:
    from views.components.tab_perf_grid import (
        _df_columns_sig as _ev_cols_sig,
        _df_content_sig as _ev_content_sig,
        _pc_curves_sig as _ev_pc_curves_sig,
        _pc_mapping_sig as _ev_pc_mapping_sig,
        _plant_meta_sig as _ev_plant_meta_sig,
    )
    _ev_sig = (
        active_plant,
        str(start_date),
        str(end_date),
        bool(use_density),
        _ev_content_sig(df_event_raw, time_col='Time from'),
        _ev_cols_sig(df_event_raw),
        _ev_pc_mapping_sig(_mapping),
        _ev_pc_curves_sig(_curves),
        _ev_plant_meta_sig(plant_meta),
    )
    _ev_cache = st.session_state.get('_cache_an_event_filtered')
    if _ev_cache and _ev_cache.get('sig') == _ev_sig:
        df_event_filtered = _ev_cache['df']
    else:
        from data_processor import filter_and_clip_event_data
        # Event dosyasinda IEC/Standart kayip sutunlari zaten varsa 4 yillik tam
        # SCADA uzerinden yeniden imputasyon tetikleme (RAM + hiz korumasi).
        _has_precalc_ev = any(
            c in df_event_raw.columns
            for c in ('Calculated Lost kWh (IEC)', 'Calculated Lost kWh (Standart)', 'Calculated Lost kWh (Selected)')
        )
        _sc_for_ev = None if _has_precalc_ev else df_scada_filtered
        df_event_filtered = filter_and_clip_event_data(
            df_event_raw, start_date, end_date, _sc_for_ev, _mapping, _curves,
            use_density=use_density, turbine_meta=plant_meta
        )
        st.session_state['_cache_an_event_filtered'] = {'sig': _ev_sig, 'df': df_event_filtered}

# =========================================================================
# SEKME YÖNLENDİRİCİSİ (MODÜLER FONKSİYON MİMARİSİ)
# =========================================================================
tab_ctx = {
    'df_scada_filtered': df_scada_filtered,
    'df_scada_raw': df_scada_raw,
    'df_event_raw': df_event_raw,
    'df_event_filtered': df_event_filtered,
    'turbines': turbines,
    'wind_col': wind_col,
    'power_col': power_col,
    'temp_col': temp_col,
    'dir_col': dir_col,
    'time_col': time_col,
    'start_date': start_date,
    'end_date': end_date,
    'plant_meta': plant_meta,
    'use_density': use_density,
    'active_plant': active_plant,
    'turb_dev_map': turb_dev_map,
    'turb_net_map': turb_net_map,
    'turb_knee_dev_map': turb_knee_dev_map,
    'removed_abnormal_rows': removed_abnormal_rows,
    'model_champions': model_champions,
    'model_turb_map': model_turb_map,
    'all_champions': all_champions,
    'rated_kw_default': rated_kw_default,
    'rated_mw_default': rated_mw_default,
    'period_hours': period_hours,
    'p_col': p_col,
    'w_col': w_col,
    '_mapping': _mapping,
    '_curves': _curves,
    'df_scada_period': df_scada_period,
    'df_daily_summary': st.session_state.get('df_daily_summary')
}

# Birlesik sekme canlandirildi (izgara + tekil dropdown); liste su an bos.
DEACTIVE_PERF_TABS = set()

if active_perf_tab in DEACTIVE_PERF_TABS:
    st.info("ℹ️ **Bu sekme şimdilik deaktif.** Yakında yeniden açılacaktır.")

elif active_perf_tab == "📊 Türbin Bazlı Performans Tablosu":
    from views.components.tab_perf_grid import render as render_perf_grid
    render_perf_grid(**tab_ctx)

elif active_perf_tab == "🧬 Deneysel Power Curve Analizi":
    from views.components.tab_rca import render as render_rca
    render_rca(**tab_ctx)

elif active_perf_tab == "📈 Power Curve Analizi":
    from views.components.tab_power_curve import render as render_power_curve
    render_power_curve(**tab_ctx)

elif active_perf_tab == "🔲 Power Curve Analizi":
    # BIRLESIK SEKME: dropdown ile filo izgarasi / tekil egri.
    from views.components.tab_unified_pc import render as render_unified_pc
    render_unified_pc(**tab_ctx)

elif active_perf_tab == "📐 Karşılaştırmalı Pitch Analizi":
    from views.components.tab_unified_pitch import render as render_unified_pitch
    render_unified_pitch(**tab_ctx)

elif active_perf_tab == _YAW_TAB:
    from views.components.tab_yaw import render as render_yaw
    render_yaw(**tab_ctx)

# =========================================================================
# METODOLOJİ, VERİ KAYNAKLARI VE MATEMATİKSEL HESAPLAMA KILAVUZU
# =========================================================================
st.markdown("<br><hr style='border: 1px solid #e2e8f0;'>", unsafe_allow_html=True)
with st.expander("📖 Metodoloji, Veri Kaynakları & Matematiksel Hesaplama Kılavuzu (Performans ve Güç Eğrisi)", expanded=False):
    st.markdown(r"""
### 1. 📊 Veri Kaynakları ve Sütun Eşleşmeleri
Bu sayfadaki mühendislik sekmeleri aşağıdaki SCADA parametrelerini ve referansları kullanır:
* **Güç & Rüzgar:** `Active Power Avg. (kW)`, `Ambient WindSpeed Avg. (m/s)`, `Ambient Temp. Avg. (°C)`
* **Aerodinamik & Pitch:** `Blade Pitch Angle (A/B/C) Avg. (°)` (LVDT Hidrolik veya Elektrik Encoder)
* **Yön & Yaw Hizalaması:** `Wind Direction (°)` (Nacelle rüzgar gülü), `Nacelle Position (°)` (Kule yön açısı)
* **Katalog Referansı:** `power_curves.parquet / pc_mapping.parquet` ($PC_1 - PC_{25}$)

---

### 2. 🧮 Aktif Sekmelerin Matematiksel ve Fiziksel İlkeleri

#### A. Power Curve Analizi (Filo & Tekil Güç Eğrisi, Sapma ve Rozet Renkleri)
Sapma yüzdeleri yalnızca **3.0 – 25.0 m/s** rüzgâr aralığındaki, **pozitif güçlü (`> 0 kW`)**, YAT/kısıntı ve arızadan arındırılmış, tam çalışılan (`≥ 599 sn` / `≥ 0.165 sa`) 10 dakikalık SCADA kayıtlarının enerji ağırlıklı toplamı üzerinden hesaplanır:

1. **Net Sapma (`Net Sapma: %±...`):**
$$\text{Net Sapma (\%)} = \frac{\sum_{i=1}^N P_{\text{Gerçekleşen}, i} - \sum_{i=1}^N P_{\text{Teorik}}(v_i)}{\sum_{i=1}^N P_{\text{Teorik}}(v_i)} \times 100$$
   * Eğri üstü fazla üretimler, eğri altı eksiklerden **düşülür** (net bilanço):
     * **`+` (Artı) değer** *(ör. `Net Sapma: %+3.7`)*: Türbin toplamda katalog eğrisinin **%3.7 üzerinde** üretmiştir (**kazanç / iyi**).
     * **`−` (Eksi) değer** *(ör. `Net Sapma: %-1.7`)*: Türbin net olarak katalog eğrisinin **%1.7 altında** kalmıştır (**kayıp**).

2. **🟢 🟡 🔴 Kutucuk / Rozet Renkleri:**
   Kutucuk rengi doğrudan **Net Sapma** değerine göre belirlenir:
   * **🟢 Yeşil (`Net Sapma ≥ %-2.0`):** İyi / Kazanç — Katalog eğrisinin üzerinde veya %2.0 içinde ihmal edilebilir kayıp.
   * **🟡 Sarı (`%-5.0 ≤ Net Sapma < %-2.0`):** İzle — Orta düzey performans düşüşü.
   * **🔴 Kırmızı (`Net Sapma < %-5.0`):** Kritik — Ciddi güç eğrisi altı çalışma; Pitch, Yaw veya rüzgâr sensörü kontrolü gerektirir.

* **Neden Benzer Görünen Grafiklerin Sapmaları Farklı Çıkar?**
  1. **Knee (Geçiş / Omuz) Bölgesi Ağırlığı (6 – 13 m/s):** Türbin çalışma süresinin %75-80'i bu hızlarda gerçekleşir. Bu rampa bölgesinde teorik eğrinin 200-300 kW altında kalmak dönemsel toplam kaybı (%4+) hızla büyütür.
  2. **Aritmetik Bin Ortalaması vs. Enerji Ağırlığı:** $22\text{ m/s}$ hızında yalnızca birkaç adet SCADA noktası varken, $10\text{ m/s}$ hızında binlerce nokta bulunur. Dolayısıyla 10 m/s'deki küçük bir sapma genel yüzdeyi doğrudan belirler.
  3. **Katalog Referans Farkları:** Türbinler farklı yazılım/kanat modlarına göre ($PC_1 - PC_{25}$) kıyaslanır.

#### B. Karşılaştırmalı Pitch Analizi ($0^\circ \rightarrow 90^\circ$ Kuralı)
* **$0^\circ \le \beta \le 2^\circ$ (Fine Pitch):** Rüzgar enerjisini maksimum yakalamak için kanatların tamamen açık olduğu üretim bölgesidir ($v < 10\text{ m/s}$).
* **$\beta \rightarrow 90^\circ$ (Feathering / Fren):** Yüksek rüzgarda ($v > 11\text{ m/s}$) jeneratörü nominal güçte tutmak veya duruşta fren yapmak için kanatların kapanmasıdır.
* **Erken Kapanma Hatası:** $v < 10\text{ m/s}$ iken kanat açısının $\beta > 2.5^\circ$ olması ağır aerodinamik kayba (*underperformance*) yol açar.

#### C. Kuzey Ayarı ve Yaw Gear & Ring Monitoring
Rüzgar açısı ($\phi_{\text{wind}}$) ile rotor ekseni ($\theta_{\text{nacelle}}$) arasındaki açısal farktır ($\gamma = \phi_{\text{wind}} - \theta_{\text{nacelle}}$). Yaw sapması nedeniyle kaçan güç $P_{\text{gerçek}} = P_{\text{ideal}} \times \cos^p(\gamma)$ ($p \approx 2 - 3$) oranında düşer; $\gamma > 4^\circ$ üzerindeki sapmalar mekanik yaw kalibrasyonu gerektirir.
1. **🧭 Gerçek Yaw Sapması (Pusula / 3-NN Medyan):** Arızasız çalışma anlarında (varsayılan $4-12\text{ m/s}$, $\ge 50\text{ kW}$) her türbin coğrafi en yakın 3 komşusunun medyanıyla karşılaştırılarak pusula veya rüzgâr gülü montaj ofseti tespit edilir.
2. **🚩 Rüzgar Takip Hatası (Vane Error):** Nasel arkasındaki rüzgâr bayrağının sıfır noktasından ortalama sapmasıdır (ideal durumda $0.0^\circ$'ye yakın olmalıdır).
3. **📊 Yaw StdDev (Takip Oynaklığı):** Rüzgâr takip açısının standart sapmasıdır ($\sigma_{\text{yaw}}$); yüksek değerler ($\pm 8^\circ - 10^\circ+$) aşırı türbülans veya mekanik/hidrolik gecikmeye işaret eder.

#### D. Güç Eğrisi Hesaplamasında 0 ve Altı Değerlerin Filtrelenmesi
Fiziksel olmayan üretim eğrisi bozulmalarını (örneğin duruş anında iç tüketim nedeniyle oluşan negatif veya sıfır üretimler) engellemek amacıyla, **tüm güç eğrisi (Power Curve) ve sapma hesaplamalarında 0 kW ve altındaki SCADA verileri hesaplamaya dahil edilmez**.
""")

# Not: release_os_memory() her tıklamada Windows çalışma kümesini page-out
# ederek sonraki tıklamada hard page fault gecikmesine yol açtığı için kaldırıldı;
# bellek temizliği santral/modül değişiminde sidebar tarafından yapılır.





