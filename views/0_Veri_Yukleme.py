import streamlit as st
import pandas as pd
import os
import re
import logging
from data_processor import load_parquet_cached
from theme import inject_corporate_css, render_section_header, render_metric_card, render_horizontal_tabs
from services.plant_data_service import load_scada_for_plant, load_event_for_plant, apply_density_mode
from services.ingestion_service import invalidate_plant_daily_caches
from utils.recipient_helper import is_authorized_trial_email
from config.plant_registry import get_default_plant_id
from views.components import upload_widget as _upload_widget

logger = logging.getLogger(__name__)

inject_corporate_css()

# Aktif seçili santral (app.py tarafından merkezi olarak yönetilir)
active_plant = st.session_state.get('selected_plant') or get_default_plant_id()
safe_plant = active_plant.replace("/", "_").replace("\\", "_").replace(":", "_")
from config.data_paths import oku_scada as _dp_oku_scada0, oku_event as _dp_oku_event0
from navigation.sidebar import render_page_header_with_plant
scada_path = str(_dp_oku_scada0(active_plant))
event_path = str(_dp_oku_event0(active_plant))

# TEMBEL YÜKLEME (Lazy Loading):
# Matris veya salt-okunur durumdayken 1.2M satırlık SCADA'yı RAM'e açma!
# Sadece veri detayı veya editör gerektiğinde yükle.
# Santral degisimi tespiti: Farkli bir santral secildiginde onceki santralin verilerini bellekten dusur
if st.session_state.get('_loaded_plant_yukleme') != active_plant:
    for _k in ('df_scada', 'df_event', 'df_scada_recent'):
        st.session_state.pop(_k, None)
    st.session_state['_loaded_plant_yukleme'] = active_plant

cur_tab = st.session_state.get('yukleme_active_tab_nav', '')
need_full_dfs = ("Veri Yükleme & Saha Özeti" in cur_tab) or ("Veri İnceleme & Düzenleme" in cur_tab) or (not cur_tab)

if need_full_dfs:
    if 'df_scada' not in st.session_state or st.session_state.get('df_scada') is None:
        df_scada, df_recent = load_scada_for_plant(active_plant)
        if df_scada is not None:
            st.session_state['df_scada'] = df_scada
            if df_recent is not None:
                st.session_state['df_scada_recent'] = df_recent
            else:
                st.session_state.pop('df_scada_recent', None)
        else:
            st.session_state.pop('df_scada', None)
            st.session_state.pop('df_scada_recent', None)

    if 'df_event' not in st.session_state or st.session_state.get('df_event') is None:
        df_event = load_event_for_plant(active_plant)
        if df_event is not None:
            st.session_state['df_event'] = df_event
        else:
            st.session_state.pop('df_event', None)
else:
    # Matris sekmesindeyken veya yükleme anında RAM'i sıfırda tut
    for _k in ('df_scada', 'df_event', 'df_scada_recent'):
        st.session_state.pop(_k, None)

# Hava yoğunluğu butonuna basıldığında anında parquet içindeki ilgili kolonu aktif et (Sıfır CPU / Sıfır Gecikme)
use_density = st.session_state.get('use_air_density_correction', True)
apply_density_mode(st.session_state.get('df_event'), use_density)

render_page_header_with_plant("Veri Yükleme", f"Aktif Saha: {active_plant} — SCADA, Event Log ve Power Curve verileri", "📤")

# Ekranın Ortasında 2 Saniye Görünen Başarı Bildirimi
if st.session_state.get('upload_success_banner'):
    msg = st.session_state.pop('upload_success_banner')
    st.markdown(f"""
    <div id='upload-success-toast' style='
        background: linear-gradient(135deg, #059669, #10b981);
        color: #ffffff;
        padding: 18px 26px;
        border-radius: 12px;
        box-shadow: 0 10px 25px -5px rgba(16, 185, 129, 0.4), 0 8px 10px -6px rgba(16, 185, 129, 0.2);
        margin: 15px auto;
        max-width: 650px;
        text-align: center;
        font-size: 15px;
        font-weight: 700;
        border: 2px solid #34d399;
        animation: fadeOutToast 2.5s forwards;
    '>
        <div style='font-size: 24px; margin-bottom: 4px;'>🎉</div>
        {msg}
    </div>
    <style>
    @keyframes fadeOutToast {{
        0% {{ opacity: 1; transform: scale(1); }}
        70% {{ opacity: 1; transform: scale(1); }}
        100% {{ opacity: 0; transform: scale(0.95); display: none; }}
    }}
    </style>
    """, unsafe_allow_html=True)

if st.session_state.get('upload_temp_warning'):
    st.warning(st.session_state.pop('upload_temp_warning'))


def _clear_upload_caches():
    """Yükleme sonrası tüm önbellekleri tek seferde temizler."""
    _upload_widget.clear_upload_caches(active_plant)

# ---------- KULLANICI YETKİLENDİRME ----------
current_username = str(st.session_state.get('username', '')).strip().lower()
user_data = st.session_state.get('user', {})
user_email = str(user_data.get('email', '')).strip().lower()
user_role = str(user_data.get('role', '')).strip()

is_editor_authorized = (
    user_role == 'Sistem Yöneticisi' or 
    is_authorized_trial_email(current_username) or 
    is_authorized_trial_email(user_email)
)

# ---------- SAYFA İÇİ SEKMELER (LAZY NAVİGASYON) ----------
if is_editor_authorized:
    yukleme_tab_options = [
        "📊 Tüm Santraller Veri Matrisi",
        "📥 Veri Yükleme & Saha Özeti",
        "✏️ Veri İnceleme & Düzenleme (Nihai Veri)"
    ]
    active_yukleme_tab = render_horizontal_tabs(
        yukleme_tab_options,
        key="yukleme_active_tab_nav"
    )
    st.markdown("<div style='margin-bottom: 12px;'></div>", unsafe_allow_html=True)
else:
    active_yukleme_tab = "📥 Veri Yükleme & Saha Özeti"

if active_yukleme_tab == "📊 Tüm Santraller Veri Matrisi":
    render_section_header("🌐 Borusan EnBW Santralleri Veri Varlığı & Sağlık Durumu")

    from processing.downtime.health_matrix import build_plant_oem_health_matrix

    df_matrix = build_plant_oem_health_matrix()
    st.dataframe(df_matrix, width="stretch", height=480, hide_index=True)
    
    st.markdown("""
    <div style='background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px 16px; font-size: 13px; color: #475569; margin-top: 15px;'>
        💡 <strong>Not:</strong> Seçili santral için <strong>📥 Veri Yükleme & Saha Özeti</strong> sekmesinden 10 dk SCADA verisi ve ham OEM alarm logunu yüklediğinizde bu tablo anlık güncellenir.
    </div>
    """, unsafe_allow_html=True)

    st.markdown("<hr style='margin: 18px 0; border-color: #e2e8f0;'>", unsafe_allow_html=True)
    from views.components.plant_tag_matrix import render_plant_monthly_tag_matrix
    render_plant_monthly_tag_matrix()

elif active_yukleme_tab == "📥 Veri Yükleme & Saha Özeti":
    render_section_header(f"📤 '{active_plant}' Veri Yükleme Merkezi")
    _upload_widget.render_upload_center(active_plant, safe_plant, is_editor_authorized=is_editor_authorized)
    st.markdown("<hr style='margin: 18px 0; border-color: #e2e8f0;'>", unsafe_allow_html=True)

    # ---------- DURUM KARTLARI ----------
    render_section_header(f"📋 '{active_plant}' Sisteme Yüklü Veri Durumu")
    col1, col2, col3 = st.columns(3)

    has_scada = 'df_scada' in st.session_state and st.session_state['df_scada'] is not None and not st.session_state['df_scada'].empty
    has_event = 'df_event' in st.session_state and st.session_state['df_event'] is not None and not st.session_state['df_event'].empty
    has_pc = 'pc_curves' in st.session_state and st.session_state['pc_curves'] is not None

    with col1:
        if has_scada:
            render_metric_card("SCADA Verisi", f"{len(st.session_state['df_scada']):,}", "satır", "blue")
        else:
            st.warning(f"'{active_plant}' için SCADA verisi henüz yüklenmedi.")

    with col2:
        if has_event:
            render_metric_card("Event Log Verisi", f"{len(st.session_state['df_event']):,}", "kayıt", "orange")
        else:
            st.warning(f"'{active_plant}' için Event Log verisi henüz yüklenmedi.")
            
    with col3:
        if has_pc:
            render_metric_card("Power Curve Master", f"{len(st.session_state['pc_curves'])}", "eğri", "green")
        else:
            st.warning("Power Curve Master dosyası bulunamadı.")

    # Günlük özet sürüm damgası (hangi eğri/meta/kod ile kurulduğu)
    try:
        import json as _json
        from config.data_paths import oku_provenance as _dp_prov0
        _prov_path = str(_dp_prov0(active_plant))
        if os.path.exists(_prov_path):
            with open(_prov_path, 'r', encoding='utf-8') as _pf:
                _prov = _json.load(_pf)
            st.caption(f"🔖 Günlük özet damgası — kurulma: {_prov.get('built_at', '—')} · "
                       f"eğri: {_prov.get('pc_map_hash', '?')}/{_prov.get('curves_hash', '?')} · "
                       f"meta: {_prov.get('meta_hash', '?')} · kod: {_prov.get('code_hash', '?')}")
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] <modul>: %s", e)

    # ---------- TARİH ARALIĞI VE DETAY BİLGİLERİ ----------
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header(f"📅 '{active_plant}' Yüklü Verilerin Tarih Aralığı ve Detayları")

    if not has_scada and not has_event:
        st.info(f"ℹ️ **'{active_plant}'** sahası için kayıtlı SCADA veya Event Log verisi bulunmuyor. Yukarıdaki Veri Yükleme Merkezinden 10 dk SCADA dosyasını ve ham OEM arıza logunu yükleyebilirsiniz.")
    else:
        col_d1, col_d2 = st.columns(2)

        with col_d1:
            if has_scada:
                df_s = st.session_state['df_scada']
                time_col = next((c for c in df_s.columns if pd.api.types.is_datetime64_any_dtype(df_s[c])), df_s.columns[0])
                min_date = df_s[time_col].min()
                max_date = df_s[time_col].max()
                turbine_count = df_s['Turbine'].nunique() if 'Turbine' in df_s.columns else "?"
                turbine_list = sorted(df_s['Turbine'].unique().tolist()) if 'Turbine' in df_s.columns else []
                
                # Çekilen tag'ler (metrik sütunları)
                exclude_cols = {time_col, 'Turbine'}
                tag_list = sorted([col for col in df_s.columns if col not in exclude_cols])
                tag_count = len(tag_list)
                tag_html = ""
                for i, tag in enumerate(tag_list):
                    num = i + 1
                    tag_html += f"<span style='display:inline-block;background:rgba(0,123,192,0.2);border:1px solid rgba(0,195,255,0.3);border-radius:6px;padding:3px 8px;margin:2px 3px;font-size:11px;color:#00c3ff;'>{num}. {tag}</span>"
                
                st.markdown(f"""
        <div style='background: linear-gradient(135deg, #0c1e3c, #163a6a); border-radius: 12px; padding: 20px; border-left: 4px solid #007BC0;'>
        <h4 style='color: #ffffff; margin: 0 0 12px 0;'>📊 10 Dakikalık SCADA Verileri</h4>
        <table style='width: 100%; color: #e2e8f0; font-size: 14px;'>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Başlangıç Tarihi:</td><td style='text-align: right; font-weight: 600;'>{min_date.strftime('%d.%m.%Y %H:%M')}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Bitiş Tarihi:</td><td style='text-align: right; font-weight: 600;'>{max_date.strftime('%d.%m.%Y %H:%M')}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Toplam Satır:</td><td style='text-align: right; font-weight: 600;'>{len(df_s):,}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Türbin Sayısı:</td><td style='text-align: right; font-weight: 600;'>{turbine_count}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Türbinler:</td><td style='text-align: right; font-weight: 600; font-size: 12px;'>{', '.join(turbine_list)}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Çekilen Tag Sayısı:</td><td style='text-align: right; font-weight: 600;'>{tag_count}</td></tr>
        </table>
        <div style='margin-top: 10px; padding-top: 10px; border-top: 1px solid rgba(0,195,255,0.15);'>
        <p style='color: #94a3b8; font-size: 12px; margin-bottom: 6px;'>📡 Çekilen Tag Listesi:</p>
        {tag_html}
        </div>
        </div>
        """, unsafe_allow_html=True)
            else:
                st.info(f"'{active_plant}' için SCADA verisi henüz yüklenmedi.")

        with col_d2:
            if has_event:
                df_e = st.session_state['df_event']
                min_ev = df_e['Time from'].min() if 'Time from' in df_e.columns else None
                max_ev = df_e['Time to'].max() if 'Time to' in df_e.columns else None
                ev_turbine_count = df_e['Turbine'].nunique() if 'Turbine' in df_e.columns else "?"
                ev_turbine_list = sorted(df_e['Turbine'].unique().tolist()) if 'Turbine' in df_e.columns else []
                
                min_str = min_ev.strftime('%d.%m.%Y %H:%M') if min_ev is not None and pd.notna(min_ev) else "—"
                max_str = max_ev.strftime('%d.%m.%Y %H:%M') if max_ev is not None and pd.notna(max_ev) else "—"
                
                st.markdown(f"""
        <div style='background: linear-gradient(135deg, #2d1a08, #5c3a11); border-radius: 12px; padding: 20px; border-left: 4px solid #F47B20;'>
        <h4 style='color: #ffffff; margin: 0 0 12px 0;'>📋 Event Log (Olay Kayıtları)</h4>
        <table style='width: 100%; color: #e2e8f0; font-size: 14px;'>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Başlangıç Tarihi:</td><td style='text-align: right; font-weight: 600;'>{min_str}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Bitiş Tarihi:</td><td style='text-align: right; font-weight: 600;'>{max_str}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Toplam Kayıt:</td><td style='text-align: right; font-weight: 600;'>{len(df_e):,}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Türbin Sayısı:</td><td style='text-align: right; font-weight: 600;'>{ev_turbine_count}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Türbinler:</td><td style='text-align: right; font-weight: 600; font-size: 12px;'>{', '.join(ev_turbine_list)}</td></tr>
        </table>
        </div>
        """, unsafe_allow_html=True)
            else:
                st.info(f"'{active_plant}' için Event Log verisi henüz yüklenmedi.")

            # ---------- POWER CURVE EŞLEŞME DURUMU ----------
            st.markdown("<br>", unsafe_allow_html=True)
            try:
                _pc_all = st.session_state.get('pc_mapping_all') or {}
                _pc_curves = st.session_state.get('pc_curves') or {}
                _pc_map = _pc_all.get(active_plant, {}) if isinstance(_pc_all, dict) else {}
                if not _pc_map:
                    from loaders.metadata_loader import load_power_curve_master as _lpcm
                    _m_all, _c_all = _lpcm()
                    _pc_map = _m_all.get(active_plant, {})
                    if not _pc_curves:
                        _pc_curves = _c_all or {}
                _norm_map = {re.sub(r'^(WTG|T)\s*(\d+)$', r'WTG\2', str(k).upper().replace(' ', ''))
                             if re.match(r'^(WTG|T)\s*\d+$', str(k).upper().replace(' ', '')) else str(k).upper().replace(' ', ''): v
                             for k, v in (_pc_map or {}).items()}
                _scope = list(turbine_list) if has_scada else sorted((_pc_map or {}).keys())
                _ok_n = 0
                _pc_html = ""
                for _t in _scope:
                    _tn = str(_t).upper().replace(' ', '')
                    _tn = re.sub(r'^(WTG|T)\s*(\d+)$', r'WTG\2', _tn) if re.match(r'^(WTG|T)\s*\d+$', _tn) else _tn
                    _pc = _norm_map.get(_tn)
                    if _pc:
                        _ok_n += 1
                        _curve_ok = (not _pc_curves) or (str(_pc) in _pc_curves)
                        _icon = "✅" if _curve_ok else "⚠️"
                        _pc_html += f"<span style='display:inline-block;background:rgba(34,197,94,0.15);border:1px solid rgba(34,197,94,0.4);border-radius:6px;padding:3px 8px;margin:2px 3px;font-size:11px;color:#4ade80;'>{_icon} {_t} → {_pc}</span>"
                    else:
                        _pc_html += f"<span style='display:inline-block;background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.4);border-radius:6px;padding:3px 8px;margin:2px 3px;font-size:11px;color:#f87171;'>❌ {_t} → eşleşme yok</span>"
                if not _scope:
                    _pc_html = "<p style='color: #94a3b8; font-size: 12px;'>Bu saha için türbin bulunamadı.</p>"
                st.markdown(f"""
        <div style='background: linear-gradient(135deg, #052e1b, #0b5c36); border-radius: 12px; padding: 20px; border-left: 4px solid #22C55E;'>
        <h4 style='color: #ffffff; margin: 0 0 12px 0;'>📈 Power Curve Eşleşmesi</h4>
        <table style='width: 100%; color: #e2e8f0; font-size: 14px;'>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Eşleşen Türbin:</td><td style='text-align: right; font-weight: 600;'>{_ok_n}/{len(_scope)}</td></tr>
        </table>
        <div style='margin-top: 10px; padding-top: 10px; border-top: 1px solid rgba(34,197,94,0.2);'>
        {_pc_html}
        </div>
        </div>
        """, unsafe_allow_html=True)
            except Exception as _ex_pc:
                st.warning(f"Power Curve eşleşmesi okunamadı: {_ex_pc}")

    # ---------- VERİ DENETİMİ (BEKLENEN vs GELEN SATIR) ----------
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header(f"🧾 '{active_plant}' Veri Denetimi (Beklenen vs Gelen)")
    st.caption("Seçili aralıkta her türbinden 10 dk'da bir satır beklenir. Beklenen = dilim sayısı × türbin sayısı; Eksik = Beklenen − Gelen.")
    _df_audit = st.session_state.get('df_scada')
    if _df_audit is None or _df_audit.empty:
        st.info(f"'{active_plant}' için SCADA verisi yok — denetim yapılamadı.")
    else:
        _tcol_a = next((c for c in _df_audit.columns if pd.api.types.is_datetime64_any_dtype(_df_audit[c])), _df_audit.columns[0])
        _ts_a = pd.to_datetime(_df_audit[_tcol_a], errors='coerce')
        _t_valid = _ts_a.dropna()
        _d_min, _d_max = _t_valid.min().date(), _t_valid.max().date()
        _ac1, _ac2 = st.columns(2)
        with _ac1:
            _a_start = st.date_input("Denetim başlangıcı", value=_d_min, min_value=_d_min, max_value=_d_max, key=f"audit_start_{safe_plant}")
        with _ac2:
            _a_end = st.date_input("Denetim bitişi", value=_d_max, min_value=_d_min, max_value=_d_max, key=f"audit_end_{safe_plant}")
        if _a_start > _a_end:
            st.error("Başlangıç tarihi bitişten sonra olamaz.")
        else:
            _s_dt = pd.Timestamp(_a_start)
            _e_dt = pd.Timestamp(_a_end)
            _slots = len(pd.date_range(_s_dt, _e_dt, freq='10min'))
            _mask_a = _ts_a.between(_s_dt, _e_dt)
            _turbs_a = sorted(_df_audit['Turbine'].astype(str).unique().tolist()) if 'Turbine' in _df_audit.columns else []
            _n_t = len(_turbs_a)
            _expected = _slots * _n_t
            _actual = int(_mask_a.sum())
            _missing = max(0, _expected - _actual)
            _cov = (100.0 * _actual / _expected) if _expected else 0.0
            _m1, _m2, _m3, _m4 = st.columns(4)
            with _m1:
                render_metric_card("Beklenen Satır", f"{_expected:,}", f"{_slots:,} dilim × {_n_t} türbin", "blue")
            with _m2:
                render_metric_card("Gelen Satır", f"{_actual:,}", f"% {_cov:.1f} kapsama", "green")
            with _m3:
                render_metric_card("Eksik Satır", f"{_missing:,}", f"≈ {_missing / 6.0:,.1f} türbin-saati", "red")
            with _m4:
                render_metric_card("Türbin", f"{_n_t}", f"{_a_start:%d.%m.%Y} – {_a_end:%d.%m.%Y}", "orange")
            if _missing > 0 and _n_t:
                _per = _df_audit.loc[_mask_a]
                _cnt = _per['Turbine'].astype(str).value_counts()
                _rows = [{'Türbin': t, 'Beklenen': _slots, 'Gelen': int(_cnt.get(t, 0)),
                          'Eksik': max(0, _slots - int(_cnt.get(t, 0)))} for t in _turbs_a]
                _aud_df = pd.DataFrame(_rows).sort_values('Eksik', ascending=False).reset_index(drop=True)
                with st.expander(f"📋 Türbin Bazında Eksik Satırlar ({_n_t} türbin)", expanded=False):
                    st.dataframe(_aud_df, width="stretch", hide_index=True)
            elif _missing == 0 and _expected:
                st.success("✅ Seçili aralıkta eksik satır yok — ızgara tam.")

            # ---------- OEM GRUP KAPSAMA (Gamesa / Vestas ...) ----------
            # Hangi uretici grubunun hangi donemde ne kadar veri getirdigi.
            _meta_all_cov = st.session_state.get('turbine_metadata', {}) or {}
            _pmeta_cov = _meta_all_cov.get(active_plant, {}) or {}
            if _pmeta_cov and _n_t:
                try:
                    from services.coverage_service import (
                        group_tag_matrix, oem_coverage, oem_map_for_plant,
                    )
                    _omap = oem_map_for_plant(_pmeta_cov)
                    _cov_df = oem_coverage(_df_audit, _tcol_a, _omap, _a_start, _a_end)
                    if not _cov_df.empty:
                        with st.expander(f"🏭 OEM Grup Kapsama ({len(_cov_df)} grup) — hangi üreticinin verisi eksik?", expanded=False):
                            st.dataframe(_cov_df, width="stretch", hide_index=True)
                            _tmat = group_tag_matrix(_df_audit, _tcol_a, _omap)
                            if _tmat:
                                _disp = {'Guc': 'Güç', 'Ruzgar': 'Rüzgar', 'Yon': 'Yön',
                                         'Sicaklik': 'Sıcaklık', 'Pitch': 'Pitch',
                                         'Calisma sayaci': 'Çalışma sayacı',
                                         'Uretilebilecek guc': 'Üretilebilecek güç'}
                                _mrows = [{**{'Sinyal': _disp[r]},
                                           **{g: ('✅' if _tmat[g].get(r) else '—') for g in _tmat}}
                                          for r in _disp]
                                st.caption("Grup × sinyal varlığı (tüm dönem):")
                                st.dataframe(pd.DataFrame(_mrows), width="stretch", hide_index=True)
                except Exception as _ex_cov:
                    st.warning(f"OEM kapsama okunamadı: {_ex_cov}")

    # ---------- EKSİK SCADA SATIRI KONTROLÜ (10 DK IZGARA) ----------
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header(f"🔍 '{active_plant}' Eksik SCADA Satırı Kontrolü (10 Dk Izgara)")
    st.caption("Her türbinde 10 dklık ızgarada hiç gelmemiş dilimler aranır. Eksik dilim = türbinde enerji yok (arıza) kabul edilir; doldurulursa Güç=0, Run=0, AlarmActive=600 yazılır.")
    _gap_done_msg = st.session_state.pop('gap_filled_msg_last', None)
    if _gap_done_msg:
        st.success(_gap_done_msg)
    if st.button("🧮 Kayıp Enerjileri Yeniden Hesapla (kısa-süre enterpolasyonu dahil)", key=f"recalc_loss_{safe_plant}"):
        _df_ev_rc = st.session_state.get('df_event')
        _df_sc_rc = st.session_state.get('df_scada')
        _pc_m_rc = st.session_state.get('pc_mapping', {}) or {}
        _pc_c_rc = st.session_state.get('pc_curves', {}) or {}
        if _df_ev_rc is None or _df_ev_rc.empty:
            st.warning("Event Log yok — önce olay verisi yükleyin.")
        elif _df_sc_rc is None or _df_sc_rc.empty:
            st.warning("SCADA yok — enterpolasyon komşu SCADA ister; önce SCADA yükleyin.")
        elif not _pc_m_rc or not _pc_c_rc:
            st.warning("Güç eğrisi eşleşmesi yok — önce Power Curve Master yükleyin/eşleştirin.")
        else:
            with st.spinner("Kayıplar yeniden hesaplanıyor..."):
                try:
                    from calculators.losses import calculate_event_losses
                    from services.ingestion_service import save_parquet_atomic
                    _meta_all_rc = st.session_state.get('turbine_metadata', {}) or {}
                    _pmeta_rc = _meta_all_rc.get(active_plant, {}) or {}
                    _out = calculate_event_losses(
                        _df_ev_rc, _df_sc_rc, _pc_m_rc, _pc_c_rc,
                        use_density=st.session_state.get('use_air_density_correction', True),
                        turbine_meta=_pmeta_rc,
                    )
                    save_parquet_atomic(_out, event_path)
                    st.session_state['df_event'] = _out
                    _clear_upload_caches()
                    _n_int = int((_out['Veri Durumu'] == 'Kısa Süre (Enterpolasyon)').sum()) if 'Veri Durumu' in _out.columns else 0
                    st.success(f"✅ {_n_int} kısa olaya enterpolasyon kaybı yazıldı; {len(_out):,} olay yeniden hesaplandı.")
                    st.rerun()
                except Exception as _ex_rc:
                    st.error(f"Yeniden hesaplama başarısız: {_ex_rc}")
    if st.button("🔍 Eksik Satırları Tara", key=f"gap_scan_{safe_plant}"):
        with st.spinner("Zaman ızgarası taranıyor..."):
            from services.ingestion_service import find_missing_scada_slots, find_gap_intervals
            df_g = st.session_state.get('df_scada')
            df_ev_g = st.session_state.get('df_event')
            st.session_state['gap_report'] = find_missing_scada_slots(df_g) if df_g is not None else pd.DataFrame()
            # Boşluk aralıklarını olay loguyla çakıştır (birinci katman doğrulama)
            iv = find_gap_intervals(df_g) if df_g is not None else pd.DataFrame()
            if not iv.empty and df_ev_g is not None and not df_ev_g.empty and 'Turbine' in df_ev_g.columns:
                ev_tmp = df_ev_g.copy()
                tf = next((c for c in ev_tmp.columns if 'time from' in c.lower() or 'start' in c.lower()), 'Time from')
                tt = 'Time to' if 'Time to' in ev_tmp.columns else tf
                ev_tmp[tf] = pd.to_datetime(ev_tmp[tf], errors='coerce')
                ev_tmp[tt] = pd.to_datetime(ev_tmp[tt], errors='coerce')
                ev_tmp = ev_tmp.dropna(subset=[tf, tt])
                txt_col = next((c for c in ev_tmp.columns if 'event text' in c.lower()), None)
                cat_col = 'Category' if 'Category' in ev_tmp.columns else None
                conf, conf_txt = [], []
                for _t in iv['Turbine'].unique():
                    _iv = iv[iv['Turbine'] == _t].sort_values('gap_start')
                    _ev = ev_tmp[ev_tmp['Turbine'] == _t].sort_values(tf)
                    if _ev.empty:
                        conf.extend([False] * len(_iv))
                        conf_txt.extend(['—'] * len(_iv))
                        continue
                    _s = _ev[tf].values
                    _e = _ev[tt].values
                    for _, _r in _iv.iterrows():
                        gs, ge = _r['gap_start'], _r['gap_end']
                        hit = (_s <= ge) & (_e >= gs)
                        if hit.any():
                            v = _ev[hit].iloc[0]
                            conf.append(True)
                            _parts = []
                            if cat_col:
                                _parts.append(str(v.get(cat_col, '')))
                            if txt_col:
                                _parts.append(str(v.get(txt_col, ''))[:60])
                            conf_txt.append(' | '.join([p for p in _parts if p]) or 'Kayıt var')
                        else:
                            conf.append(False)
                            conf_txt.append('—')
                iv = iv.copy()
                iv['Olay Doğrulaması'] = ['✅ ' + t if c else '❌ Kayıt yok' for c, t in zip(conf, conf_txt)]
                st.session_state['gap_confirmed'] = int(sum(conf))
                st.session_state['gap_conf_total'] = len(conf)
            else:
                st.session_state['gap_confirmed'] = None
                st.session_state['gap_conf_total'] = None
            st.session_state['gap_intervals'] = iv
            st.session_state['gap_report_plant'] = active_plant
            st.session_state['gap_fill_armed'] = False
            st.rerun()
    gap_rep = st.session_state.get('gap_report') if st.session_state.get('gap_report_plant') == active_plant else None
    if gap_rep is not None:
        if gap_rep.empty:
            st.success("✅ Eksik satır yok — ızgara tam.")
        else:
            tot_m = int(gap_rep['missing_count'].sum())
            st.warning(f"⚠️ Toplam **{tot_m:,} eksik satır** ({tot_m / 6.0:,.1f} türbin-saati) bulundu.")
            st.dataframe(gap_rep, width="stretch", hide_index=True)
            _gc = st.session_state.get('gap_confirmed')
            _gt = st.session_state.get('gap_conf_total')
            _iv_show = st.session_state.get('gap_intervals')
            if _gc is not None and _gt:
                st.info(f"🔔 **Olay logu doğrulaması:** { _gt:,} boşluk aralığının **{_gc} tanesinde olay kaydı VAR**, {_gt - _gc} tanesinde kayıt yok. (Kayıt yoksa arıza yoktur anlamına gelmez — log da susmuş olabilir.)")
            if _iv_show is not None and not _iv_show.empty:
                with st.expander(f"📋 Boşluk Aralıkları + Olay Doğrulaması ({len(_iv_show):,} aralık)", expanded=False):
                    _disp = _iv_show.copy()
                    _disp['gap_start'] = pd.to_datetime(_disp['gap_start']).dt.strftime('%d.%m.%Y %H:%M')
                    _disp['gap_end'] = pd.to_datetime(_disp['gap_end']).dt.strftime('%d.%m.%Y %H:%M')
                    st.dataframe(_disp, width="stretch", hide_index=True)
            if is_editor_authorized:
                if not st.session_state.get('gap_fill_armed'):
                    if st.button("⚠️ Eksik Satırları Arıza Olarak Doldur (Alarm=600)", key=f"gap_arm_{safe_plant}", type="primary"):
                        st.session_state['gap_fill_armed'] = True
                        st.rerun()
                else:
                    st.error(f"**Onay:** {tot_m:,} eksik dilim; Güç=0, Run=0, AlarmActive=600, Rüzgar/Sıcaklık=komşu ortalaması yazılarak doldurulacak. Önce yedek alınacak. Emin misin?")
                    cc1, cc2 = st.columns(2)
                    with cc1:
                        if st.button("✅ Onayla ve Doldur", key=f"gap_fill_go_{safe_plant}", type="primary"):
                            with st.spinner("Satırlar dolduruluyor ve önbellekler tazeleniyor..."):
                                import shutil
                                import datetime as _dt
                                from services.ingestion_service import (
                                    fill_missing_scada_rows, find_missing_scada_slots,
                                    save_parquet_atomic, invalidate_plant_daily_caches,
                                )
                                df_cur = st.session_state.get('df_scada')
                                df_filled, n_added = fill_missing_scada_rows(df_cur)
                                if n_added > 0:
                                    from config.data_paths import backups_dir as _dp_yedek0
                                    _dp_yedek0(active_plant, mkdir=True)
                                    bak = str(_dp_yedek0(active_plant) / f"scada_backup_gapfill_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.parquet")
                                    shutil.copyfile(scada_path, bak)
                                    save_parquet_atomic(df_filled, scada_path)
                                    st.session_state['df_scada'] = df_filled
                                    st.session_state.pop('df_scada_recent', None)
                                    st.session_state['gap_report'] = find_missing_scada_slots(df_filled)
                                    st.session_state['gap_intervals'] = pd.DataFrame()
                                    st.session_state['gap_confirmed'] = None
                                    st.session_state['gap_conf_total'] = None
                                    invalidate_plant_daily_caches(active_plant)
                                    getattr(load_parquet_cached, 'clear', lambda: None)()
                                    try:
                                        st.cache_data.clear()
                                    except Exception as e:
                                        logger.debug("sessiz gecildi [Exception/gec] <modul>: %s", e)
                                    try:
                                        from data_processor import get_or_load_daily_summary
                                        get_or_load_daily_summary.clear()
                                    except Exception as e:
                                        logger.debug("sessiz gecildi [Exception/gec] <modul>: %s", e)
                                    st.session_state['gap_filled_msg_last'] = (
                                        f"✅ {n_added:,} eksik satır arıza olarak dolduruldu (yedek: {bak}). Günlük özet yeniden üretilecek."
                                    )
                                else:
                                    st.session_state['gap_filled_msg_last'] = "ℹ️ Doldurulacak satır bulunamadı."
                                st.session_state['gap_fill_armed'] = False
                                st.rerun()
                    with cc2:
                        if st.button("Vazgeç", key=f"gap_fill_cancel_{safe_plant}"):
                            st.session_state['gap_fill_armed'] = False
                            st.rerun()
            else:
                st.info("ℹ️ Doldurma işlemi sistem yöneticisi yetkisi gerektirir.")

elif active_yukleme_tab == "✏️ Veri İnceleme & Düzenleme (Nihai Veri)":
    from views.components import tab_data_editor
    tab_data_editor.render(active_plant=active_plant)
