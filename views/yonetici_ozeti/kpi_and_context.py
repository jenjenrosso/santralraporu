"""
Yonetici Ozeti cekirdegi (hesap + render fonksiyonlari).
Bu modul importta hicbir sey render etmez; akis `main()` icindedir.
Kullanicilar: views/1_Yonetici_Ozeti.py (canli sayfa),
views/15_Ruzgar_Senaryosu_Deneysel.py (deneysel sayfa).
"""
import os
import streamlit as st
import pandas as pd
import numpy as np
from loaders.column_resolver import resolve_run_counter_col
import plotly.express as px
import plotly.graph_objects as go
import datetime

from theme import render_section_header, render_metric_card
from config.plant_registry import get_default_plant_id
from data_processor import get_imputed_scada_for_plant, get_or_load_daily_summary, resolve_scada_schema
import logging
logger = logging.getLogger(__name__)

MONTH_NAMES = {
    '01': 'OCAK', '02': 'ŞUBAT', '03': 'MART', '04': 'NİSAN', '05': 'MAYIS', '06': 'HAZİRAN',
    '07': 'TEMMUZ', '08': 'AĞUSTOS', '09': 'EYLÜL', '10': 'EKİM', '11': 'KASIM', '12': 'ARALIK'
}



def _natural_sort_key(t):
    """Türbin kodlarını doğal sıralama için (T01, T02... T10) sayısal anahtara çevirir."""
    digits = ''.join(filter(str.isdigit, str(t)))
    return (0, int(digits)) if digits else (1, str(t))


def _format_month_labels(month_series):
    """'YYYY-MM' formatındaki dizileri 'AY YYYY' (örn: OCAK 2026) şeklinde hızla haritalar."""
    labels = []
    for s in month_series:
        s_str = str(s)
        if '-' in s_str:
            parts = s_str.split('-')
            labels.append(f"{MONTH_NAMES.get(parts[1], parts[1])} {parts[0]}")
        else:
            labels.append(s_str)
    return labels


def _get_turbine_rated_mw(t_code, pc_mapping, pc_curves):
    """Türbin güç eğrisi referansından anma gücünü (MW) çözer."""
    if pc_mapping and pc_curves:
        mapped_pc = pc_mapping.get(t_code)
        if mapped_pc and mapped_pc in pc_curves:
            d_c = pc_curves[mapped_pc]
            return d_c[d_c.columns[1]].max() / 1000.0
    return 3.45


def load_summary_context(need_scada=False):
    """Yönetici özeti için veri setlerini, oturum parametrelerini ve tarih sınırlarını yükler.

    Özet-öncelikli mimari: Günlük özet (daily_summary.parquet) diskte mevcutsa,
    600 MB'lık ham SCADA veya 400 MB'lık imputed veri RAM'e yüklenmez.
    Bellek ayak izi ~1.3 GB'tan ~40 MB'a iner; sayfa milisaniyeler içinde açılır.
    """
    active_plant = st.session_state.get('selected_plant') or get_default_plant_id()
    use_density = st.session_state.get('use_air_density_correction', True)
    meta_all = st.session_state.get('turbine_metadata', {})
    plant_meta = meta_all.get(active_plant, {})
    pc_mapping = st.session_state.get('pc_mapping', {})
    pc_curves = st.session_state.get('pc_curves', {})

    # 1. Önce doğrudan hafif günlük özet (daily_summary) yüklenmeyi dener
    df_daily = get_or_load_daily_summary(
        active_plant,
        _df_scada=None,
        _df_event=None,
        _pc_mapping=pc_mapping,
        _pc_curves=pc_curves,
        _turbine_meta=plant_meta,
        use_curtailment=False
    )

    # 2. Eğer günlük özet diskte yoksa veya boşsa ya da açıkça SCADA gerekiyorsa yükle
    if (df_daily is None or df_daily.empty) or need_scada:
        safe_plant = active_plant.replace("/", "_").replace("\\", "_").replace(":", "_")
        from config.data_paths import oku_scada as _dp_oku_scadaY, oku_event as _dp_oku_eventY
        scada_path = str(_dp_oku_scadaY(active_plant))
        event_path = str(_dp_oku_eventY(active_plant))
        if os.path.exists(scada_path):
            try:
                from loaders.parquet_loader import load_parquet_cached
                g_start_ctx = st.session_state.get('global_start_date')
                g_end_ctx = st.session_state.get('global_end_date')
                if g_start_ctx is None or g_end_ctx is None:
                    _g_p_ctx = st.session_state.get('global_date_picker')
                    if isinstance(_g_p_ctx, (tuple, list)) and len(_g_p_ctx) == 2 and _g_p_ctx[0] and _g_p_ctx[1]:
                        g_start_ctx, g_end_ctx = _g_p_ctx[0], _g_p_ctx[1]
                # Hafif sayfa (need_scada=False) tam SCADA kopyasını oturuma yazmaz;
                # yalnızca gerçekten SCADA gereken çağrıda oturum çerçevesi doldurulur.
                if need_scada:
                    st.session_state['df_scada'] = load_parquet_cached(
                        scada_path, start_date=g_start_ctx, end_date=g_end_ctx, copy=True
                    )
                    st.session_state['_loaded_plant'] = active_plant
                if os.path.exists(event_path):
                    _df_ev_ctx = load_parquet_cached(event_path, copy=True)
                    try:
                        from services.major_downtime_service import apply_major_downtime_overrides
                        _df_ev_ctx = apply_major_downtime_overrides(_df_ev_ctx, active_plant)
                    except Exception:
                        pass
                    st.session_state['df_event'] = _df_ev_ctx
            except Exception as e:
                logger.debug("load_summary_context SCADA yukleme hatasi: %s", e)

        g_start = st.session_state.get('global_start_date')
        g_end = st.session_state.get('global_end_date')
        if g_start is None or g_end is None:
            _g_p = st.session_state.get('global_date_picker')
            if isinstance(_g_p, (tuple, list)) and len(_g_p) == 2 and _g_p[0] and _g_p[1]:
                g_start, g_end = _g_p[0], _g_p[1]

        df_scada_raw = get_imputed_scada_for_plant(active_plant, use_density=use_density, start_date=g_start, end_date=g_end)
        df_event_raw = st.session_state.get('df_event', pd.DataFrame())

        if df_daily is None or df_daily.empty:
            df_daily = get_or_load_daily_summary(
                active_plant,
                _df_scada=df_scada_raw,
                _df_event=df_event_raw,
                _pc_mapping=pc_mapping,
                _pc_curves=pc_curves,
                _turbine_meta=plant_meta,
                use_curtailment=False
            )
    else:
        df_scada_raw = pd.DataFrame()
        df_event_raw = pd.DataFrame()

    if df_daily is None or df_daily.empty:
        from navigation.sidebar import render_page_header_with_plant
        render_page_header_with_plant(
            "Performans & Üretim Özeti",
            f"Aktif Saha: {active_plant} — Özet verisi bulunamadı",
            "📊",
        )
        st.warning(f"⚠️ '{active_plant}' sahası için özet verisi bulunamadı. Lütfen Veri Yükleme sayfasından veri yükleyiniz.")
        st.stop()

    # Tarih sınırları
    min_data_date = df_daily['Date'].min() if 'Date' in df_daily.columns else datetime.date.today()
    max_data_date = df_daily['Date'].max() if 'Date' in df_daily.columns else datetime.date.today()
    if hasattr(min_data_date, 'date'):
        min_data_date = min_data_date.date()
    if hasattr(max_data_date, 'date'):
        max_data_date = max_data_date.date()

    start_date = st.session_state.get('global_start_date') or min_data_date
    end_date = st.session_state.get('global_end_date') or max_data_date
    if not hasattr(start_date, 'strftime'):
        start_date = min_data_date
    if not hasattr(end_date, 'strftime'):
        end_date = max_data_date

    total_days = max(1, (end_date - start_date).days + 1)
    date_str = f"{start_date.strftime('%d.%m.%Y')} – {end_date.strftime('%d.%m.%Y')} ({total_days} Gün)"

    # P-hotfix (OOM): maske dilimde `.copy()` YOK — ebeveyn df_daily çağrı başına taze
    # pd.read_parquet çıktısıdır (paylaşılan önbellek yok) ve aşağı akış (compute_plant_kpis,
    # strip_boundary_tail_days, render_* ) dilime yerinde yazmaz (yalnızca okuma + yeniden atama).
    # Tam-aralıkta 12+ MB'lık ikinci kopya 4 GB sunucuda ArrayMemoryError veriyordu.
    df_daily_sub = df_daily[(df_daily['Date'] >= start_date) & (df_daily['Date'] <= end_date)]

    # Hızlı sıcaklık ortalaması: merkezi kolon tespiti + seçili tarih filtresi.
    # SCADA'nın tamamını yüklemek yerine time+temp kolonları diskten okunur.
    avg_temp = 15.0
    avg_temp_is_default = True
    try:
        from config.data_paths import oku_scada
        from loaders.column_resolver import resolve_scada_columns
        scada_p = str(oku_scada(active_plant))
        if os.path.exists(scada_p):
            import pyarrow.parquet as pq
            _names = pq.ParquetFile(scada_p).schema.names
            _sch = resolve_scada_columns(_names, plant_id=active_plant)
            _temp_col = _sch.temp_col
            _time_col_p = _sch.time_col
            if _temp_col and _temp_col in _names and _time_col_p and _time_col_p in _names:
                _s_ts = pd.Timestamp(start_date)
                _e_ts = pd.Timestamp(end_date) + pd.Timedelta(days=1)
                _t = pd.read_parquet(
                    scada_p,
                    columns=[_time_col_p, _temp_col],
                    filters=[(_time_col_p, ">=", _s_ts), (_time_col_p, "<", _e_ts)],
                )
                if not _t.empty:
                    _v = pd.to_numeric(_t[_temp_col], errors="coerce").dropna()
                    if not _v.empty:
                        avg_temp = float(_v.mean())
                        avg_temp_is_default = False
    except Exception as e_t:
        logger.debug("Ortalama sicaklik okunamadi: %s", e_t)

    time_col = 'Date'
    p_col = 'Prod_MWh'
    w_col = 'Wind_Mean'
    ev_time_col = 'Time from'
    period_hours = total_days * 24.0

    if need_scada and not df_scada_raw.empty:
        schema = resolve_scada_schema(df_scada_raw)
        time_col = schema.time_col or 'PCTimeStamp'
        p_col = schema.power_col or 'ActivePower'
        w_col = schema.wind_col
        df_scada = df_scada_raw[(df_scada_raw[time_col].dt.date >= start_date) & (df_scada_raw[time_col].dt.date <= end_date)].copy()
        df_event = st.session_state.get('df_event', pd.DataFrame())
    else:
        df_scada = pd.DataFrame()
        df_event = pd.DataFrame()

    return {
        'active_plant': active_plant,
        'df_scada_raw': df_scada_raw,
        'df_event_raw': df_event_raw,
        'df_scada': df_scada,
        'df_event': df_event,
        'df_daily_sub': df_daily_sub,
        'time_col': time_col,
        'p_col': p_col,
        'w_col': w_col,
        'ev_time_col': ev_time_col,
        'start_date': start_date,
        'end_date': end_date,
        'min_data_date': min_data_date,
        'max_data_date': max_data_date,
        'avg_temp': avg_temp,
        'avg_temp_is_default': avg_temp_is_default,
        'total_days': total_days,
        'date_str': date_str,
        'period_hours': period_hours,
        'use_density': use_density,
        'plant_meta': plant_meta,
        'pc_mapping': pc_mapping,
        'pc_curves': pc_curves
    }


def check_scada_coverage(df_scada_raw, time_col, start_date, end_date, df_event_raw, ev_time_col, min_date=None, max_date=None):
    """10-dakikalık SCADA veri kapsamı eksikliklerini denetler ve gerekirse uyarı kutusunu gösterir."""
    scada_min_date = min_date
    scada_max_date = max_date
    if scada_min_date is None and df_scada_raw is not None and not df_scada_raw.empty and time_col in df_scada_raw.columns:
        scada_min_date = df_scada_raw[time_col].dropna().min().date()
    if scada_max_date is None and df_scada_raw is not None and not df_scada_raw.empty and time_col in df_scada_raw.columns:
        scada_max_date = df_scada_raw[time_col].dropna().max().date()

    has_scada_coverage_issue = False
    if scada_min_date is None or scada_max_date is None:
        has_scada_coverage_issue = True
    elif start_date < scada_min_date or end_date > scada_max_date:
        has_scada_coverage_issue = True

    if not has_scada_coverage_issue:
        return True

    scada_range_str = f"{scada_min_date.strftime('%d.%m.%Y')} – {scada_max_date.strftime('%d.%m.%Y')}" if (scada_min_date and scada_max_date) else "Mevcut Değil"
    sub_outage_note = ""
    try:
        from repositories.substation_outage_repo import list_substation_outages as list_outages
        _sel_p = st.session_state.get("selected_plant", "")
        if _sel_p:
            _df_sub = list_outages(plant_id=_sel_p)
            if _df_sub is not None and not _df_sub.empty and "start_time" in _df_sub.columns:
                _st_s = pd.to_datetime(_df_sub["start_time"], errors="coerce").dt.date
                _et_s = pd.to_datetime(_df_sub.get("end_time", _df_sub["start_time"]), errors="coerce").dt.date.fillna(_st_s)
                _ov = _df_sub[(_st_s <= end_date) & (_et_s >= start_date)]
                if not _ov.empty:
                    sub_outage_note = f"<br>• <strong>🔌 İlişkili Şalt Arıza / Bakım Kaydı:</strong> Dönemle kesişen <strong>{len(_ov)}</strong> şalt kesintisi kaydı mevcut."
    except Exception as exc_sub:
        logger.warning("Şalt kesintisi notu hazırlanamadı: %s", exc_sub)
    st.markdown(f"""
    <div style='background: #fffbeb; border: 2px solid #f59e0b; border-radius: 10px; padding: 18px 22px; margin-bottom: 20px;'>
        <div style='display: flex; align-items: center; gap: 10px; margin-bottom: 8px;'>
            <span style='font-size: 22px;'>⚠️</span>
            <span style='font-size: 16px; font-weight: 800; color: #92400e;'>10-Dakikalık SCADA Verisi Eksikliği Uyarısı</span>
        </div>
        <div style='font-size: 13.5px; color: #78350f; line-height: 1.6;'>
            Filtrelenen tarih aralığında (<strong>{start_date.strftime('%d.%m.%Y')} – {end_date.strftime('%d.%m.%Y')}</strong>) 10-dakikalık SCADA üretim ve meteoroloji verisi bulunmamaktadır veya dönemi tam kapsamamaktadır.<br>
            • <strong>10-Dakikalık SCADA Veri Kapsamı:</strong> <strong>{scada_range_str}</strong><br>
            • <strong>Olay Kütüğü (Event Log) Kapsamı:</strong> <strong>2021 – 2026</strong> (Tarihsel Arıza Kayıtları){sub_outage_note}<br><br>
            Hatalı ve yanıltıcı KPI oluşmaması (örneğin 5 yıllık arıza süresiyle 8 aylık üretimin birbirine karışmaması) amacıyla <strong>10-dakikalık SCADA üretim metrikleri ve Waterfall enerji köprüsü ekrana yazdırılmamaktadır</strong>.
        </div>
    </div>
    """, unsafe_allow_html=True)

    if scada_min_date and scada_max_date:
        col_b1, col_b2 = st.columns([3.5, 4.5])
        with col_b1:
            if st.button(f"🔄 2026 SCADA Veri Aralığını Seç ({scada_range_str})", type="primary", width="stretch"):
                # Tek yazıcı kuralı: aralık sidebar'daki bekleyen aralık mekanizması
                # üzerinden (set_global_range ile) uygulanır; doğrudan yazım yok.
                st.session_state['_pending_global_date_range'] = (scada_min_date, scada_max_date, 'custom')
                st.rerun()

    if not df_event_raw.empty and ev_time_col and ev_time_col in df_event_raw.columns:
        ev_sub = df_event_raw[(df_event_raw[ev_time_col].dt.date >= start_date) & (df_event_raw[ev_time_col].dt.date <= end_date)]
        if not ev_sub.empty:
            st.markdown("---")
            render_section_header(f"📋 Seçili Dönem Olay Kütüğü (Event Log) Özeti ({len(ev_sub):,} Olay)")
            c1, c2, c3 = st.columns(3)
            with c1:
                render_metric_card("Toplam Olay Sayısı", f"{len(ev_sub):,}", "adet", "blue")
            with c2:
                tot_ev_h = ev_sub['Duration (Min)'].sum() / 60.0
                render_metric_card("Toplam Arıza Süresi", f"{tot_ev_h:,.0f} Saat", "", "orange")
            with c3:
                from services.kpi_engine import resolve_calculated_event_loss_col
                _ev_lcol = resolve_calculated_event_loss_col(ev_sub)
                tot_ev_loss = pd.to_numeric(ev_sub[_ev_lcol], errors='coerce').fillna(0).sum() / 1000.0 if _ev_lcol else 0.0
                render_metric_card("Hesaplanan Kayıp Enerji", f"{tot_ev_loss:,.1f}", "MWh", "red")
    return False


def _plant_has_run_counter(df_daily_sub, df_scada, plant_name=None) -> bool:
    """SCADA'da (veya seçili türbinlerde) gerçek Run Hours sayacı olup olmadığını belirler."""
    # Karma OEM'li sahalarda seçili türbinlerin OEM'i Vestas/GE değilse (örn. Gamesa) Run Hours sayacı yoktur.
    try:
        active_p = plant_name or st.session_state.get('selected_plant')
        if active_p and df_daily_sub is not None and not df_daily_sub.empty and 'Turbine' in df_daily_sub.columns:
            from loaders.metadata_loader import load_turbine_metadata, resolve_turbine_meta
            p_meta = (load_turbine_metadata() or {}).get(active_p, {}) or {}
            if p_meta:
                sel_turbs = df_daily_sub['Turbine'].dropna().unique().tolist()
                oems = {
                    str((resolve_turbine_meta(p_meta, t) or {}).get('oem') or (resolve_turbine_meta(p_meta, t) or {}).get('manufacturer') or '').strip().lower()
                    for t in sel_turbs
                } - {''}
                if oems and not any(o == 'vestas' for o in oems):
                    return False
    except Exception:
        pass
    if df_daily_sub is not None and not df_daily_sub.empty and 'Has_Run_Counter' in df_daily_sub.columns:
        return bool(df_daily_sub['Has_Run_Counter'].any())
    if df_scada is not None and not df_scada.empty:
        if resolve_run_counter_col(df_scada.columns) is not None:
            return True
    try:
        active_p = plant_name or st.session_state.get('selected_plant')
        if active_p:
            from config.data_paths import oku_scada
            import pyarrow.parquet as pq
            sp = str(oku_scada(active_p))
            if os.path.exists(sp):
                names = pq.ParquetFile(sp).schema_arrow.names
                return resolve_run_counter_col(names) is not None
    except Exception:
        pass
    return False


def calculate_fleet_summary_kpis(plant_daily_map, use_density, total_days, plant_event_map=None):
    """Filo Modu için tüm üretim, kayıp, bulunabilirlik, majör hasar ve CF metriklerini SSOT filo motoruyla hesaplar."""
    from services.kpi_engine import compute_fleet_kpis
    k = compute_fleet_kpis(
        plant_daily_map,
        requested_days=total_days,
        use_density=use_density,
        plant_event_map=plant_event_map,
    )
    return {
        'total_production_mwh': k['prod_mwh'],
        'total_gross_prod_mwh': k['gross_prod_mwh'],
        'total_internal_consumption_mwh': k['internal_cons_mwh'],
        'total_downtime_hours': k['down_hours'],
        'external_grid_hours': float(k.get('external_grid_hours', 0.0)),
        'total_lost_mwh': k['down_loss_mwh'],
        'total_major_down_mwh': k['major_down_loss_mwh'],
        'total_major_down_hours': k['major_down_hours'],
        'total_major_down_count': k['major_down_count'],
        'total_routine_down_mwh': k['routine_down_loss_mwh'],
        'total_event_down_mwh': k['event_down_loss_mwh'],
        'total_micro_down_mwh': k['micro_down_loss_mwh'],
        'total_all_loss_mwh': k['total_loss_mwh'],
        'total_net_loss_mwh': k['net_loss_mwh'],
        'total_lost_kwh': k['down_loss_mwh'] * 1000.0,
        'total_curtail_mwh': k['curtail_loss_mwh'],
        'curtail_down_mwh': k['curtail_down_loss_mwh'],
        'curtail_derate_mwh': k['curtail_derate_loss_mwh'],
        'total_derate_mwh': k['derate_loss_mwh'],
        'availability_pct': k['availability_pct'],
        'mw_weighted_availability_pct': k.get('mw_weighted_availability_pct', k['availability_pct']),
        'availability_source': k['availability_source'],
        'capacity_factor_pct': k['cf_pct'],
        'farm_rated_mw': k['capacity_mw'],
        'total_possible_mwh': k['theo_mwh'],
        'total_underperf_mwh': k['underperf_loss_mwh'],
        'total_overperf_mwh': k['overperf_mwh'],
        'total_scada_possible_mwh': k['oem_poss_mwh'],
        'turbine_count': k['turbine_count'],
        'plant_count': k.get('plant_count', 0),
        'period_hours_single': k['period_hours'],
        'covered_days': k['covered_days'],
        'requested_days': k['requested_days'],
        'total_possible_farm_hours': k.get('total_possible_farm_hours', 0.0),
        'total_possible_mw_hours': k.get('total_possible_mw_hours', 0.0),
        'missing_power_slices': k.get('missing_power_slices', 0),
        'missing_power_days': k.get('missing_power_days', 0),
        'loss_source': k.get('loss_source', 'scada_slice'),
        'coverage_summary': k.get('coverage_summary', {}),
        'per_plant_kpis': k.get('per_plant_kpis', []),
        'dropped_tail_days': k.get('dropped_tail_days', []),
        'sanity_issues': k.get('sanity_issues', []),
    }


def calculate_summary_kpis(df_daily_sub, df_scada, df_event, use_density, total_days, time_col, p_col, dur_col, loss_col, plant_name=None):
    """Yönetici özeti ekranı için tüm üretim, kayıp, bulunabilirlik ve overperformance metriklerini SSOT motoruyla hesaplar."""
    k = None
    if not df_daily_sub.empty:
        from services.kpi_engine import compute_plant_kpis
        _pid = plant_name or st.session_state.get('selected_plant', '')
        k = compute_plant_kpis(
            _pid,
            df_daily_sub,
            requested_days=total_days,
            use_density=use_density,
            df_scada=df_scada,
            df_event=df_event,
        )
        return {
            'total_production_mwh': k['prod_mwh'],
            'total_gross_prod_mwh': k['gross_prod_mwh'],
            'total_internal_consumption_mwh': k['internal_cons_mwh'],
            'total_downtime_hours': k['down_hours'],
            'external_grid_hours': float(k.get('external_grid_hours', 0.0)),
            'total_lost_mwh': k['down_loss_mwh'],
            'total_major_down_mwh': k['major_down_loss_mwh'],
            'total_major_down_hours': k['major_down_hours'],
            'total_major_down_count': k['major_down_count'],
            'total_routine_down_mwh': k['routine_down_loss_mwh'],
            'total_event_down_mwh': k['event_down_loss_mwh'],
            'total_micro_down_mwh': k['micro_down_loss_mwh'],
            'total_all_loss_mwh': k['total_loss_mwh'],
            'total_net_loss_mwh': k['net_loss_mwh'],
            'total_lost_kwh': k['down_loss_mwh'] * 1000.0,
            'total_curtail_mwh': k['curtail_loss_mwh'],
            'curtail_down_mwh': k['curtail_down_loss_mwh'],
            'curtail_derate_mwh': k['curtail_derate_loss_mwh'],
            'total_derate_mwh': k['derate_loss_mwh'],
            'availability_pct': k['availability_pct'],
            'availability_source': k['availability_source'],
            'total_possible_mwh': k['theo_mwh'],
            'total_underperf_mwh': k['underperf_loss_mwh'],
            'total_overperf_mwh': k['overperf_mwh'],
            'total_scada_possible_mwh': k['oem_poss_mwh'],
            'turbine_count': k['turbine_count'],
            'period_hours_single': k['period_hours'],
            'covered_days': k['covered_days'],
            'requested_days': k['requested_days'],
            'missing_power_slices': k.get('missing_power_slices', 0),
            'missing_power_days': k.get('missing_power_days', 0),
            'loss_source': k.get('loss_source', 'scada_slice'),
            'sanity_issues': k.get('sanity_issues', []),
            'capacity_factor_pct': k.get('cf_pct', 0.0),
            'farm_rated_mw': k.get('capacity_mw', 0.0),
        }
    else:
        total_net_prod_mwh = (df_scada[p_col].sum() * (10.0 / 60.0)) / 1000.0 if p_col in df_scada.columns else 0.0
        total_gross_prod_mwh = (df_scada[p_col].clip(lower=0).sum() * (10.0 / 60.0)) / 1000.0 if p_col in df_scada.columns else 0.0
        total_production_mwh = total_gross_prod_mwh
        total_internal_consumption_mwh = max(0.0, total_gross_prod_mwh - total_net_prod_mwh)
        total_curtail_mwh = 0.0
        curtail_down_mwh = 0.0
        curtail_derate_mwh = 0.0
        total_derate_mwh = 0.0

        if not df_event.empty and dur_col in df_event.columns:
            dur_series = pd.to_numeric(df_event[dur_col], errors='coerce').fillna(0)
            total_downtime_hours = float(dur_series.sum() / 60.0)
        else:
            total_downtime_hours = float(len(df_scada[df_scada[p_col] <= 0]) * (10.0 / 60.0)) if (p_col in df_scada.columns and not df_scada.empty) else 0.0

        if not df_event.empty and loss_col in df_event.columns:
            lost_series = pd.to_numeric(df_event[loss_col], errors='coerce').fillna(0)
            total_lost_kwh = float(lost_series.sum())
            total_lost_mwh = total_lost_kwh / 1000.0
        else:
            total_lost_kwh = 0.0
            total_lost_mwh = 0.0

        total_micro_down_mwh = 0.0
        total_event_down_mwh = total_lost_mwh

        turbine_count = df_scada['Turbine'].nunique() if 'Turbine' in df_scada.columns else 1
        if not df_scada.empty and time_col in df_scada.columns:
            min_t = df_scada[time_col].min()
            max_t = df_scada[time_col].max()
            period_hours_single = max(1.0, (max_t - min_t).total_seconds() / 3600.0 + (10.0 / 60.0))
        else:
            period_hours_single = float(total_days * 24.0)
        total_possible_farm_hours = period_hours_single * turbine_count
        run_col = resolve_run_counter_col(df_scada.columns) if (df_scada is not None and not df_scada.empty) else None
        if run_col and run_col in df_scada.columns:
            from calculators.kpi_metrics import normalize_run_counter_to_seconds
            scada_run_hours = float(pd.Series(normalize_run_counter_to_seconds(df_scada[run_col], run_col), index=df_scada.index).fillna(0).sum() / 3600.0)
            availability_pct = max(0.0, min(100.0, (scada_run_hours / total_possible_farm_hours) * 100.0)) if total_possible_farm_hours > 0 else 100.0
            availability_source = 'scada_counter'
        else:
            availability_pct = max(0.0, min(100.0, (1.0 - (total_downtime_hours / total_possible_farm_hours)) * 100.0)) if total_possible_farm_hours > 0 else 100.0
            availability_source = 'event_log'

        total_possible_mwh = 0.0
        total_underperf_mwh = 0.0
        total_overperf_mwh = 0.0

        poss_col = next((c for c in df_scada.columns if 'possible' in c.lower() and 'calculated' not in c.lower() and ('power' in c.lower() or 'güç' in c.lower())), None)
        total_scada_possible_mwh = (df_scada[poss_col].sum() * (10.0 / 60.0)) / 1000.0 if (poss_col and poss_col in df_scada.columns) else 0.0

    return {
        'total_production_mwh': total_production_mwh,
        'total_gross_prod_mwh': total_gross_prod_mwh,
        'total_internal_consumption_mwh': total_internal_consumption_mwh,
        'total_downtime_hours': total_downtime_hours,
        'total_lost_mwh': total_lost_mwh,
        'total_event_down_mwh': total_event_down_mwh,
        'total_micro_down_mwh': total_micro_down_mwh,
        'total_lost_kwh': total_lost_kwh,
        'total_curtail_mwh': total_curtail_mwh,
        'curtail_down_mwh': curtail_down_mwh,
        'curtail_derate_mwh': curtail_derate_mwh,
        'total_derate_mwh': total_derate_mwh,
        'availability_pct': availability_pct,
        'availability_source': availability_source,
        'total_possible_mwh': total_possible_mwh,
        'total_underperf_mwh': total_underperf_mwh,
        'total_overperf_mwh': total_overperf_mwh,
        'total_scada_possible_mwh': total_scada_possible_mwh,
        'turbine_count': turbine_count,
        'period_hours_single': period_hours_single,
        'capacity_factor_pct': (k.get('cf_pct', 0.0) if isinstance(k, dict) else 0.0),
        'farm_rated_mw': (k.get('capacity_mw', 0.0) if isinstance(k, dict) else 0.0),
    }


def calculate_turbine_losses(df_daily_sub, use_density, plant_meta, pc_mapping, plant_name=None):
    """Türbin bazında kayıp kırılımlarını ve beklenen üretim sapmalarını gruplar."""
    if df_daily_sub.empty:
        return pd.DataFrame(columns=[
            'Turbine', 'Model', 'PC_No', 'Prod_MWh', 'Down_Loss_MWh',
            'Major_Loss_MWh', 'Routine_Down_Loss_MWh',
            'Underperf_MWh', 'Total_Loss_MWh', 'Exp_MWh', 'Dev_Pct'
        ])

    prod_col = 'Prod_Clip_MWh' if 'Prod_Clip_MWh' in df_daily_sub.columns else 'Prod_MWh'
    loss_col_name = 'Down_Loss_MWh_IEC' if use_density else 'Down_Loss_MWh_Standart'
    if loss_col_name not in df_daily_sub.columns:
        loss_col_name = 'Down_Loss_MWh' if 'Down_Loss_MWh' in df_daily_sub.columns else None

    micro_col_name = 'Micro_Down_Loss_MWh_IEC' if use_density else 'Micro_Down_Loss_MWh'
    if micro_col_name not in df_daily_sub.columns:
        micro_col_name = 'Micro_Down_Loss_MWh' if 'Micro_Down_Loss_MWh' in df_daily_sub.columns else None

    curt_col_name = 'Curtail_Loss_MWh_IEC' if use_density else 'Curtail_Loss_MWh'
    if curt_col_name not in df_daily_sub.columns:
        curt_col_name = 'Curtail_Loss_MWh' if 'Curtail_Loss_MWh' in df_daily_sub.columns else None

    derate_col_name = 'Derate_Loss_MWh_IEC' if use_density else 'Derate_Loss_MWh'
    if derate_col_name not in df_daily_sub.columns:
        derate_col_name = 'Derate_Loss_MWh' if 'Derate_Loss_MWh' in df_daily_sub.columns else None

    theo_col = 'Theo_MWh_IEC' if use_density else 'Theo_MWh'
    if theo_col not in df_daily_sub.columns:
        theo_col = 'Theo_MWh' if 'Theo_MWh' in df_daily_sub.columns else None

    exp_col = 'Underperf_Exp_MWh_IEC' if use_density else 'Underperf_Exp_MWh'
    if exp_col not in df_daily_sub.columns:
        exp_col = 'Exp_Run_MWh_IEC' if use_density else 'Exp_Run_MWh'
        if exp_col not in df_daily_sub.columns:
            exp_col = theo_col

    under_col = 'Underperf_MWh_IEC' if use_density else 'Underperf_MWh'
    if under_col not in df_daily_sub.columns:
        under_col = 'Underperf_MWh' if 'Underperf_MWh' in df_daily_sub.columns else None

    agg_dict = {}
    for col in [prod_col, loss_col_name, micro_col_name, curt_col_name, derate_col_name, under_col, theo_col, exp_col]:
        if col and col in df_daily_sub.columns and col not in agg_dict:
            agg_dict[col] = 'sum'

    t_loss_grp = df_daily_sub.groupby('Turbine').agg(agg_dict).reset_index()

    rename_map = {}
    if prod_col in t_loss_grp.columns: rename_map[prod_col] = 'Prod_MWh'
    if loss_col_name and loss_col_name in t_loss_grp.columns: rename_map[loss_col_name] = 'Down_Loss_MWh'
    if micro_col_name and micro_col_name in t_loss_grp.columns: rename_map[micro_col_name] = 'Micro_Down_Loss_MWh'
    if curt_col_name and curt_col_name in t_loss_grp.columns: rename_map[curt_col_name] = 'Curtail_Loss_MWh'
    if derate_col_name and derate_col_name in t_loss_grp.columns: rename_map[derate_col_name] = 'Derate_Loss_MWh'
    if under_col and under_col in t_loss_grp.columns: rename_map[under_col] = 'Underperf_MWh'
    if theo_col and theo_col in t_loss_grp.columns: rename_map[theo_col] = 'Exp_MWh'
    if exp_col and exp_col in t_loss_grp.columns and exp_col != theo_col: rename_map[exp_col] = 'Exp_Run_MWh'

    t_loss_grp.rename(columns=rename_map, inplace=True)

    for req_col in ['Prod_MWh', 'Down_Loss_MWh', 'Micro_Down_Loss_MWh', 'Curtail_Loss_MWh', 'Derate_Loss_MWh', 'Underperf_MWh', 'Exp_MWh']:
        if req_col not in t_loss_grp.columns:
            t_loss_grp[req_col] = 0.0

    if 'Exp_Run_MWh' not in t_loss_grp.columns:
        t_loss_grp['Exp_Run_MWh'] = t_loss_grp['Exp_MWh']

    t_loss_grp['Total_Loss_MWh'] = (
        t_loss_grp['Down_Loss_MWh'] +
        t_loss_grp['Curtail_Loss_MWh'] +
        t_loss_grp['Derate_Loss_MWh'] +
        t_loss_grp['Underperf_MWh']
    )

    # SCADA verisi olmayan dönemde (Gap_Filled 0 kW) türbin bazlı kayıpları
    # Event Log + Open-Meteo (`Calculated Lost kWh (Selected)`) üzerinden doldur.
    _p_name = plant_name or st.session_state.get('selected_plant')
    if (
        _p_name
        and 'Date' in df_daily_sub.columns
        and float(t_loss_grp['Prod_MWh'].sum()) <= 0.01
        and float(t_loss_grp['Exp_MWh'].sum()) <= 0.01
        and float(t_loss_grp['Total_Loss_MWh'].sum()) <= 0.01
    ):
        try:
            from services.kpi_engine import (
                classify_external_grid_events,
                load_clipped_event_window,
                resolve_calculated_event_loss_col,
            )
            _dt_fb = pd.to_datetime(df_daily_sub['Date'], errors='coerce').dropna()
            if not _dt_fb.empty:
                _ev_fb = load_clipped_event_window(
                    _p_name,
                    _dt_fb.min().date(),
                    _dt_fb.max().date(),
                    turbines=t_loss_grp['Turbine'].tolist(),
                    use_density=use_density,
                )
                _lcol_fb = resolve_calculated_event_loss_col(_ev_fb, use_density=use_density)
                if _lcol_fb and not _ev_fb.empty:
                    _is_y = classify_external_grid_events(_ev_fb)
                    _ev_f = _ev_fb.loc[~_is_y]
                    _ev_y = _ev_fb.loc[_is_y]
                    if not _ev_f.empty:
                        _f_map = (
                            _ev_f.groupby(_ev_f['Turbine'].astype(str).str.strip())[_lcol_fb]
                            .apply(lambda s: float(pd.to_numeric(s, errors='coerce').fillna(0.0).sum() / 1000.0))
                            .to_dict()
                        )
                        t_loss_grp['Down_Loss_MWh'] = t_loss_grp['Turbine'].astype(str).str.strip().map(_f_map).fillna(0.0)
                    if not _ev_y.empty:
                        _y_map = (
                            _ev_y.groupby(_ev_y['Turbine'].astype(str).str.strip())[_lcol_fb]
                            .apply(lambda s: float(pd.to_numeric(s, errors='coerce').fillna(0.0).sum() / 1000.0))
                            .to_dict()
                        )
                        t_loss_grp['Curtail_Loss_MWh'] = t_loss_grp['Turbine'].astype(str).str.strip().map(_y_map).fillna(0.0)
                    t_loss_grp['Total_Loss_MWh'] = (
                        t_loss_grp['Down_Loss_MWh'] +
                        t_loss_grp['Curtail_Loss_MWh'] +
                        t_loss_grp['Derate_Loss_MWh'] +
                        t_loss_grp['Underperf_MWh']
                    )
        except Exception as _ex_tfb:
            logger.debug("Türbin bazlı Event Log kayıp fallback atlandı: %s", _ex_tfb)

    # Türbin bazlı Majör Komponent Hasarı kırılımı (Down_Loss_MWh içinden mükerrer sayım olmadan ayrılır)
    maj_by_turb = {}
    if _p_name and 'Date' in df_daily_sub.columns:
        try:
            from services.major_downtime_service import get_major_downtimes_summary_for_period
            _dt_s = pd.to_datetime(df_daily_sub['Date'], errors='coerce').dropna()
            if not _dt_s.empty:
                df_maj = get_major_downtimes_summary_for_period(_p_name, _dt_s.min().date(), _dt_s.max().date())
                if df_maj is not None and not df_maj.empty and 'Türbin' in df_maj.columns:
                    _m_vals = pd.to_numeric(df_maj.get('Dönem İçi Kayıp (MWh)', 0.0), errors='coerce').fillna(0.0)
                    maj_by_turb = (
                        df_maj.assign(_m=_m_vals)
                        .groupby(df_maj['Türbin'].astype(str).str.strip())['_m']
                        .sum()
                        .to_dict()
                    )
        except Exception as _ex_tmaj:
            logger.debug("Türbin bazlı majör kayıp ayrıştırması atlandı: %s", _ex_tmaj)

    _raw_maj = t_loss_grp['Turbine'].astype(str).str.strip().map(maj_by_turb).fillna(0.0).to_numpy(dtype=float)
    _down_arr = pd.to_numeric(t_loss_grp['Down_Loss_MWh'], errors='coerce').fillna(0.0).to_numpy(dtype=float)
    t_loss_grp['Major_Loss_MWh'] = np.minimum(np.maximum(0.0, _down_arr), np.maximum(0.0, _raw_maj))
    t_loss_grp['Routine_Down_Loss_MWh'] = np.maximum(0.0, _down_arr - t_loss_grp['Major_Loss_MWh'].to_numpy(dtype=float))

    t_loss_grp['Dev_Pct'] = np.where(
        t_loss_grp['Exp_Run_MWh'] > 0,
        (t_loss_grp['Underperf_MWh'] / t_loss_grp['Exp_Run_MWh']) * 100.0,
        0.0
    )

    from loaders.metadata_loader import resolve_turbine_meta as _rtm_kc

    def _mm(_t):
        try:
            _m = ((_rtm_kc(plant_meta, _t) or {}).get('model')
                  or (plant_meta.get(_t, {}) or {}).get('model'))
            return _m or 'V90'
        except Exception:
            return 'V90'

    model_map = {t: _mm(t) for t in t_loss_grp['Turbine']}
    t_loss_grp['Model'] = t_loss_grp['Turbine'].map(model_map).fillna('V90')
    t_loss_grp['PC_No'] = t_loss_grp['Turbine'].map(pc_mapping).fillna('-')
    return t_loss_grp


def get_plant_oem_turbine_groups(plant_name: str, plant_meta: dict | None = None) -> dict:
    """
    Santrale ait türbinleri OEM + Model bazında gruplar.
    - Tek OEM + tek model olan homojen sahalarda {} döner (seçici gizli kalır).
    - Birden fazla model/OEM varsa her 'OEM Model' grubu listelenir; bir OEM'in
      birden fazla modeli varsa ayrıca '<OEM> (Tümü)' grup seçeneği de eklenir.
    """
    meta = plant_meta
    if not meta:
        try:
            from loaders.metadata_loader import load_turbine_metadata
            meta = (load_turbine_metadata() or {}).get(plant_name, {}) or {}
        except Exception:
            meta = {}

    oem_turbs: dict = {}
    oem_models: dict = {}
    model_turbs: dict = {}

    for t_code, info in (meta or {}).items():
        if not isinstance(info, dict):
            continue
        oem = str(info.get("oem") or info.get("manufacturer") or "").strip()
        model = str(info.get("model") or "").strip()
        label = f"{oem} {model}".strip() or oem or model
        if not label:
            continue
        t_str = str(t_code)
        model_turbs.setdefault(label, []).append(t_str)
        if oem:
            oem_turbs.setdefault(oem, []).append(t_str)
            oem_models.setdefault(oem, set()).add(label)

    if len(model_turbs) < 2 and len(oem_turbs) < 2:
        return {}

    groups: dict = {}
    for oem in sorted(oem_models.keys()):
        models_for_oem = sorted(oem_models[oem])
        if len(models_for_oem) > 1 and len(oem_turbs) > 1:
            groups[f"{oem} (Tümü)"] = sorted(oem_turbs[oem])
        for m_lbl in models_for_oem:
            groups[m_lbl] = sorted(model_turbs[m_lbl])

    # OEM alanı boş olan olası modeller için güvenli ekleme
    for m_lbl in sorted(model_turbs.keys()):
        if m_lbl not in groups:
            groups[m_lbl] = sorted(model_turbs[m_lbl])

    return groups


def _filter_df_by_turbines(df: pd.DataFrame, target_norm_set: set) -> pd.DataFrame:
    if df is None or df.empty or "Turbine" not in df.columns:
        return df
    from loaders.event_processor import normalize_turbine_code
    mask = df["Turbine"].astype(str).map(normalize_turbine_code).isin(target_norm_set)
    return df.loc[mask].copy()


def filter_frames_by_oem(
    oem_groups: dict,
    selected_oem: str | None,
    df_daily_sub: pd.DataFrame,
    df_scada: pd.DataFrame,
    df_event: pd.DataFrame,
):
    """Seçilen OEM/Model grubuna göre günlük özet, SCADA ve olay çerçevelerini filtreler."""
    if not selected_oem or selected_oem not in oem_groups:
        return df_daily_sub, df_scada, df_event
    from loaders.event_processor import normalize_turbine_code
    target_norm = {normalize_turbine_code(t) for t in oem_groups[selected_oem]}
    return (
        _filter_df_by_turbines(df_daily_sub, target_norm),
        _filter_df_by_turbines(df_scada, target_norm),
        _filter_df_by_turbines(df_event, target_norm),
    )


def render_oem_selector_and_filter(
    active_plant: str,
    plant_meta: dict | None,
    df_daily_sub: pd.DataFrame,
    df_scada: pd.DataFrame,
    df_event: pd.DataFrame,
):
    """
    Heterojen sahalarda (örn. Bandırma V90/V112, Kıyıköy Gamesa G90/G97 + Vestas V136,
    Balabanlı Siemens/Nordex, Koru V112/V112B) OEM/Model kırılım seçicisini çizer ve verileri filtreler.
    """
    oem_groups = get_plant_oem_turbine_groups(active_plant, plant_meta)
    if not oem_groups:
        return None, df_daily_sub, df_scada, df_event

    # Toplam benzersiz türbin sayısı (OEM Tümü gruplarını çift saymadan)
    all_unique_turbs = set()
    for turbs in oem_groups.values():
        all_unique_turbs.update(turbs)
    all_label = f"Tümü ({len(all_unique_turbs)} Türbin)"
    opt_to_oem = {all_label: None}
    options = [all_label]
    for grp_name, turbs in oem_groups.items():
        lbl = f"{grp_name} ({len(turbs)} Türbin)"
        options.append(lbl)
        opt_to_oem[lbl] = grp_name

    import re as _re
    from theme import render_horizontal_tabs
    safe_p = _re.sub(r"[^a-zA-Z0-9_]", "_", str(active_plant or ""))
    st.markdown("**🏭 Üretici / Türbin Modeli Kırılımı:**")
    choice = render_horizontal_tabs(
        options,
        key=f"yo_oem_filter_{safe_p}",
    )
    selected_oem = opt_to_oem.get(choice)
    f_daily, f_scada, f_event = filter_frames_by_oem(
        oem_groups, selected_oem, df_daily_sub, df_scada, df_event
    )
    return selected_oem, f_daily, f_scada, f_event


