import hashlib
import json
import streamlit as st
import pandas as pd
import numpy as np
from loaders.column_resolver import resolve_run_counter_col
import textwrap

from theme import render_metric_card
from data_processor import format_duration_hms


def _default_plant() -> str:
    try:
        from config.plant_registry import get_default_plant_id
        return get_default_plant_id()
    except Exception:
        return ""


def _get_turbine_rated_mw(t_code, pc_mapping, pc_curves, default_mw=3.45, plant_meta=None):
    """Türbin güç eğrisi veya turbine_metadata referansından anma gücünü (MW) çözer."""
    if pc_mapping and pc_curves:
        mapped_pc = pc_mapping.get(t_code)
        if mapped_pc and mapped_pc in pc_curves:
            d_c = pc_curves[mapped_pc]
            if hasattr(d_c, 'columns') and len(d_c.columns) > 1:
                return float(d_c[d_c.columns[1]].max() / 1000.0)
    if plant_meta and isinstance(plant_meta, dict):
        try:
            from loaders.metadata_loader import resolve_turbine_meta
            t_meta = resolve_turbine_meta(plant_meta, str(t_code)) or {}
            cap_kw = float(t_meta.get('capacity_kw') or 0.0)
            if cap_kw > 0:
                return cap_kw / 1000.0
        except Exception:
            pass
    return default_mw


from domain.tab_context import PerformanceTabContext


def _single_col_name(col):
    """Kolon adayını tek kolon adına indirger (resolver liste[] döndürebilir).

    `utils.column_resolver.resolve_columns()` `power` gibi alanlari liste döndürür
    (örn. `['ActivePower_kW']`) ve `ctx.power_col` bu liste ile gelir. Imza
    fonksiyonu `col in df.columns` kontrolu tek string bekler; liste dogrudan
    kontrol edilirse pandas Index hash'i `TypeError: unhashable type: 'list'`
    ile patlar (Bandirma WPP, 21.12.2026). Liste/tuple'dan ilk dolu stringi
    secer; string'i aynen dondurur; bos/uygunsiz turde None doner.
    """
    if isinstance(col, (list, tuple)):
        for c in col:
            if isinstance(c, str) and c:
                return c
        return None
    return col if isinstance(col, str) and col else None


def _df_content_sig(df, time_col=None, power_col=None):
    """Önbellek imzası için bellek adresinden bağımsız içerik özeti.

    (satır sayısı, zaman min, zaman max, türbin sayısı, toplam güç) döndürür.
    `id(df)` yerine kullanılır: aynı içerikli yeni DataFrame aynı imzayı verir,
    içerik değiştiğinde (satır/zaman/türbin/güç) imza değişir.
    `time_col`/`power_col` liste olarak gelirse ilk kolon adi kullanilir.
    """
    if df is None or getattr(df, "empty", True):
        return (0, None, None, 0, 0.0)
    time_col = _single_col_name(time_col)
    power_col = _single_col_name(power_col)
    try:
        n = int(len(df))
    except Exception:
        n = 0
    tmin = tmax = None
    t_candidates = []
    if time_col and time_col in df.columns:
        t_candidates.append(time_col)
    for c in ("Date", "Time from", "PCTimeStamp", "Timestamp", "Start_Time", "Start Time"):
        if c in df.columns and c not in t_candidates:
            t_candidates.append(c)
    for c in df.columns:
        if c not in t_candidates and pd.api.types.is_datetime64_any_dtype(df[c]):
            t_candidates.append(c)
    for c in t_candidates:
        try:
            ts = pd.to_datetime(df[c], errors="coerce").dropna()
        except Exception:
            continue
        if not ts.empty:
            tmin, tmax = str(ts.min()), str(ts.max())
            break
    n_turb = 0
    for c in ("Turbine", "Turbine_ID", "Unit"):
        if c in df.columns:
            try:
                n_turb = int(df[c].dropna().astype(str).nunique())
            except Exception:
                n_turb = 0
            break
    total = 0.0
    p_cols = []
    if power_col and power_col in df.columns:
        p_cols.append(power_col)
    for c in ("Prod_MWh", "Prod_Clip_MWh", "ActivePower_kW", "ActivePower", "Power_kW"):
        if c in df.columns and c not in p_cols:
            p_cols.append(c)
    for c in p_cols:
        try:
            total += float(pd.to_numeric(df[c], errors="coerce").fillna(0.0).sum())
        except Exception:
            pass
    return (n, tmin, tmax, n_turb, round(total, 4))


def _df_columns_sig(df) -> tuple:
    """Çerçeve kolon adlarının sıralı demeti (ucuz içerik imzası bileşeni)."""
    if df is None or not hasattr(df, "columns"):
        return ()
    try:
        return tuple(str(c) for c in df.columns)
    except Exception:
        return ()


def _pc_mapping_sig(pc_mapping) -> tuple:
    """pc_mapping sözlüğünün deterministik özeti."""
    if not isinstance(pc_mapping, dict) or not pc_mapping:
        return ()
    try:
        return tuple(sorted((str(k), str(v)) for k, v in pc_mapping.items()))
    except Exception:
        return ()


def _pc_curves_sig(pc_curves) -> tuple:
    """Güç eğrisi sözlüğünün (ad, kolonlar, satır, içerik hash) özeti."""
    if not isinstance(pc_curves, dict) or not pc_curves:
        return ()
    out = []
    try:
        for k in sorted(pc_curves.keys(), key=lambda x: str(x)):
            dfc = pc_curves[k]
            try:
                if isinstance(dfc, pd.DataFrame) and not dfc.empty:
                    h = int(pd.util.hash_pandas_object(dfc, index=False).sum())
                    out.append((str(k), tuple(str(c) for c in dfc.columns), int(len(dfc)), h))
                else:
                    out.append((str(k), repr(dfc)[:200]))
            except Exception:
                out.append((str(k), repr(dfc)[:200]))
    except Exception:
        return ()
    return tuple(out)


def _plant_meta_sig(plant_meta) -> str:
    """plant_meta sözlüğünün (türbin meta) içerik hash özeti."""
    if not plant_meta:
        return ""
    try:
        raw = json.dumps(plant_meta, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.md5(raw.encode("utf-8")).hexdigest()
    except Exception:
        try:
            return hashlib.md5(repr(plant_meta).encode("utf-8", errors="replace")).hexdigest()
        except Exception:
            return ""


def render(**kwargs):
    ctx = PerformanceTabContext.from_kwargs(
        default_rated_kw=3450.0,
        default_rated_mw=3.45,
        default_period_hours=24.0,
        **kwargs,
    )
    df_scada_filtered = ctx.df_scada_filtered
    df_scada_raw = ctx.df_scada_raw
    df_event_raw = ctx.df_event_raw
    df_event_filtered = ctx.df_event_filtered
    turbines = ctx.turbines
    wind_col = ctx.wind_col
    power_col = ctx.power_col
    temp_col = ctx.temp_col
    dir_col = ctx.dir_col
    time_col = ctx.time_col
    start_date = ctx.start_date
    end_date = ctx.end_date
    plant_meta = ctx.plant_meta
    use_density = ctx.use_density
    active_plant = ctx.active_plant or _default_plant()
    turb_dev_map = ctx.turb_dev_map
    model_champions = ctx.model_champions
    model_turb_map = ctx.model_turb_map
    all_champions = ctx.all_champions
    rated_kw_default = ctx.rated_kw_default
    rated_mw_default = ctx.rated_mw_default
    period_hours = ctx.period_hours
    p_col = ctx.p_col
    w_col = ctx.w_col
    _mapping = ctx._mapping
    pc_mapping = ctx.pc_mapping or _mapping or st.session_state.get('pc_mapping', {})
    pc_curves = ctx.pc_curves or st.session_state.get('pc_curves', {})

    from services.portfolio_perf_service import load_portfolio_turbine_perf, short_plant_name
    from utils.role_manager import has_all_plants_access

    _uobj = st.session_state.get('user') or {}
    _can_all_plants = has_all_plants_access(_uobj.get('role', ''), _uobj.get('plant', 'Tümü'))
    _active_short = short_plant_name(active_plant)
    _scope_single = f"📍 Sadece Aktif Santral ({_active_short})"
    _scope_all = "🌍 Tüm Portföy (Tüm Santraller)"

    is_portfolio_mode = False
    if _can_all_plants:
        _scope_sel = st.radio(
            "Kapsam:",
            [_scope_single, _scope_all],
            horizontal=True,
            key="perf_grid_scope_mode",
        )
        is_portfolio_mode = (_scope_sel == _scope_all)

    coverage_notes = []
    if is_portfolio_mode and start_date and end_date:
        df_perf_summary, coverage_notes = load_portfolio_turbine_perf(start_date, end_date)
    else:
        # Günlük özet (df_daily_summary) kontrolü — santral kimliği ve tarih kapsamı ile doğrulanır
        df_daily = None
        if st.session_state.get('_daily_summary_plant') == active_plant:
            _cand_daily = kwargs.get('df_daily_summary')
            if _cand_daily is None or _cand_daily.empty:
                _cand_daily = st.session_state.get('df_daily_summary')
            if _cand_daily is not None and not _cand_daily.empty and 'Date' in _cand_daily.columns:
                _d_min = _cand_daily['Date'].min()
                _d_max = _cand_daily['Date'].max()
                if (not start_date or _d_min <= start_date) and (not end_date or _d_max >= end_date):
                    df_daily = _cand_daily

        if (df_daily is None or df_daily.empty) and active_plant:
            try:
                from data_processor import get_or_load_daily_summary
                df_daily = get_or_load_daily_summary(
                    active_plant,
                    _df_scada=None,
                    _df_event=None,
                    _pc_mapping=pc_mapping,
                    _pc_curves=pc_curves,
                    _turbine_meta=plant_meta,
                    use_curtailment=False
                )
                if df_daily is not None and not df_daily.empty:
                    st.session_state['df_daily_summary'] = df_daily
                    st.session_state['_daily_summary_plant'] = active_plant
            except Exception:
                df_daily = None

        df_daily_sub = pd.DataFrame()
        if df_daily is not None and not df_daily.empty and start_date and end_date:
            df_daily_sub = df_daily[(df_daily['Date'] >= start_date) & (df_daily['Date'] <= end_date)].copy()

        _perf_sig = (
            active_plant,
            start_date,
            end_date,
            bool(use_density),
            _df_content_sig(df_daily, time_col='Date'),
            len(df_daily_sub),
            _df_content_sig(df_scada_filtered, time_col=time_col, power_col=power_col or p_col),
            _df_content_sig(df_event_filtered, time_col='Time from'),
            tuple(turbines),
            _df_columns_sig(df_daily),
            _df_columns_sig(df_scada_filtered),
            _df_columns_sig(df_event_filtered),
            _pc_mapping_sig(pc_mapping),
            _pc_curves_sig(pc_curves),
            _plant_meta_sig(plant_meta),
        )
        _perf_cache = st.session_state.get('_cache_perf_grid_summary')
        if _perf_cache and _perf_cache.get('sig') == _perf_sig:
            df_perf_summary = _perf_cache['df']
        else:
            perf_list = []

            if not df_daily_sub.empty:
                # SSOT KPI Motoru: Yönetici Özeti, Filo Özeti ve Raporlarla %100 birebir uyumlu (Net Prod_MWh + hibrit Availability)
                from services.kpi_engine import compute_turbine_kpis
                _t_ssot = compute_turbine_kpis(
                    active_plant, df_daily_sub, use_density=use_density, df_scada=df_scada_filtered,
                    pc_mapping=pc_mapping, pc_curves=pc_curves,
                )
                if not _t_ssot.empty:
                    _t_ssot = _t_ssot[_t_ssot['Turbine'].isin(turbines)].copy()
                    for _, _r in _t_ssot.iterrows():
                        _tc = str(_r['Turbine'])
                        perf_list.append({
                            'Plant_ID': active_plant,
                            'Plant_Short': _active_short,
                            'Turbine': _tc,
                            'Display_Label': f"{_tc} - {_active_short}",
                            'Availability_Pct': float(_r['Availability_Pct']),
                            'Downtime_Hours': float(_r['Downtime_Hours']),
                            'Effective_Avail_Hours': float(_r.get('Effective_Avail_Hours', 0.0)),
                            'Period_Hours': float(_r.get('Period_Hours', float(_r.get('Covered_Days', 1)) * 24.0)),
                            'Capacity_Factor_Pct': float(_r['Capacity_Factor_Pct']),
                            'Production_MWh': float(_r['Production_MWh']),
                            'Mean_Wind': float(_r['Mean_Wind']),
                            'Fault_Count': int(_r['Fault_Count']),
                            'Rated_MW': float(_r['Rated_MW']),
                            'Covered_Days': int(_r.get('Covered_Days', 1)),
                        })
            else:
                # Fallback: SCADA ve Event verisi üzerinden hesaplama (curtailment filtresiz dönem SCADA'sı tercih edilir)
                scada_source = kwargs.get('df_scada_period')
                if scada_source is None or scada_source.empty:
                    if df_scada_raw is not None and not df_scada_raw.empty and time_col in df_scada_raw.columns and start_date and end_date:
                        _ts_s = pd.Timestamp(start_date)
                        _ts_e = pd.Timestamp(end_date) + pd.Timedelta(days=1)
                        scada_source = df_scada_raw[(df_scada_raw[time_col] >= _ts_s) & (df_scada_raw[time_col] < _ts_e)]
                    else:
                        scada_source = df_scada_filtered if df_scada_filtered is not None else pd.DataFrame()

                run_col = resolve_run_counter_col(scada_source.columns) if not scada_source.empty else None
                _sc_groups = {k: g for k, g in scada_source.groupby('Turbine', sort=False)} if (not scada_source.empty and 'Turbine' in scada_source.columns) else {}
                _ev_groups = {k: g for k, g in df_event_filtered.groupby('Turbine', sort=False)} if (df_event_filtered is not None and not df_event_filtered.empty and 'Turbine' in df_event_filtered.columns) else {}

                for t_code in turbines:
                    df_t = _sc_groups.get(t_code)
                    if df_t is None or df_t.empty:
                        continue

                    prod_mwh = float(df_t[p_col].clip(lower=0).sum() * (10.0 / 60.0) / 1000.0) if p_col in df_t.columns else 0.0
                    mean_wind = float(df_t[w_col].mean()) if w_col in df_t.columns else 0.0
                    t_rated_mw = _get_turbine_rated_mw(t_code, pc_mapping, pc_curves, rated_mw_default)

                    downtime_hours = 0.0
                    fault_count = 0
                    df_ev_t = _ev_groups.get(t_code)
                    if df_ev_t is not None and not df_ev_t.empty:
                        fault_count = len(df_ev_t)
                        dur_col_name = next((c for c in df_ev_t.columns if any(k in c.lower() for k in ['duration', 'süre', 'sure'])), None)
                        if dur_col_name:
                            dur_s = pd.to_numeric(df_ev_t[dur_col_name], errors='coerce').fillna(0)
                            downtime_hours = float(dur_s.sum() / 60.0)
                    elif p_col in df_t.columns:
                        df_zero = df_t[df_t[p_col] <= 0]
                        downtime_hours = float(len(df_zero) * (10.0 / 60.0))

                    if run_col and run_col in df_t.columns:
                        scada_run_hours = float(df_t[run_col].fillna(0).sum() / 3600.0)
                        avail_pct = max(0.0, min(100.0, (scada_run_hours / period_hours) * 100.0)) if period_hours > 0 else 100.0
                    elif period_hours > 0:
                        avail_pct = max(0.0, min(100.0, (1.0 - (downtime_hours / period_hours)) * 100.0))
                    else:
                        avail_pct = 100.0

                    if (t_rated_mw * period_hours) > 0:
                        cap_factor = max(0.0, min(100.0, (prod_mwh / (t_rated_mw * period_hours)) * 100.0))
                    else:
                        cap_factor = 0.0

                    perf_list.append({
                        'Plant_ID': active_plant,
                        'Plant_Short': _active_short,
                        'Turbine': t_code,
                        'Display_Label': f"{t_code} - {_active_short}",
                        'Availability_Pct': avail_pct,
                        'Downtime_Hours': downtime_hours,
                        'Capacity_Factor_Pct': cap_factor,
                        'Production_MWh': prod_mwh,
                        'Mean_Wind': mean_wind,
                        'Fault_Count': fault_count,
                        'Rated_MW': t_rated_mw
                    })

            df_perf_summary = pd.DataFrame(perf_list)
            st.session_state['_cache_perf_grid_summary'] = {'sig': _perf_sig, 'df': df_perf_summary}

    if df_perf_summary.empty:
        if st.session_state.get('active_filter_mode') == '24h':
            st.warning("⚠️ Son 24 saate ait veri bulunamamaktadır.")
        else:
            st.warning("Seçilen filtrelerde türbin verisi bulunamadı.")
        return

    if 'Display_Label' not in df_perf_summary.columns:
        df_perf_summary = df_perf_summary.copy()
        df_perf_summary['Display_Label'] = df_perf_summary['Turbine'].astype(str) + f" - {_active_short}"
        df_perf_summary['Plant_Short'] = _active_short

    if is_portfolio_mode and coverage_notes:
        st.info("ℹ️ **Portföy Veri Kapsamı Notu:** " + " · ".join(coverage_notes))

    # Portföy modunda isteğe bağlı Santral Çoklu Filtresi
    if is_portfolio_mode and 'Plant_Short' in df_perf_summary.columns:
        _plant_opts = sorted(df_perf_summary['Plant_Short'].dropna().unique().tolist())
        sel_plants_port = st.multiselect(
            "🏭 Santral Filtrele (Portföy):",
            options=_plant_opts,
            default=[],
            placeholder=f"Tüm santraller ({len(_plant_opts)} santral · {len(df_perf_summary)} türbin) gösteriliyor...",
            key="perf_portfolio_plant_flt",
        )
        if sel_plants_port:
            df_perf_summary = df_perf_summary[df_perf_summary['Plant_Short'].isin(sel_plants_port)].copy()

    # Santral / Portföy Geneli Metrik Kartları (SSOT ağırlıklı: MW-saat CF, türbin-saat Availability)
    farm_prod_tot = float(df_perf_summary['Production_MWh'].sum())
    farm_down_tot = float(df_perf_summary['Downtime_Hours'].sum())

    if 'Period_Hours' in df_perf_summary.columns:
        _p_hrs_vec = pd.to_numeric(df_perf_summary['Period_Hours'], errors='coerce').fillna(0.0)
    elif 'Covered_Days' in df_perf_summary.columns:
        _p_hrs_vec = pd.to_numeric(df_perf_summary['Covered_Days'], errors='coerce').fillna(0.0) * 24.0
    else:
        _p_hrs_vec = pd.Series(float(period_hours or 24.0), index=df_perf_summary.index)

    _tot_t_hrs = float(_p_hrs_vec.sum())
    if _tot_t_hrs > 0 and 'Effective_Avail_Hours' in df_perf_summary.columns and float(pd.to_numeric(df_perf_summary['Effective_Avail_Hours'], errors='coerce').fillna(0.0).sum()) > 0:
        farm_avail_avg = max(0.0, min(100.0, (float(pd.to_numeric(df_perf_summary['Effective_Avail_Hours'], errors='coerce').fillna(0.0).sum()) / _tot_t_hrs) * 100.0))
    elif _tot_t_hrs > 0:
        farm_avail_avg = max(0.0, min(100.0, float((pd.to_numeric(df_perf_summary['Availability_Pct'], errors='coerce').fillna(0.0) * _p_hrs_vec).sum() / _tot_t_hrs)))
    else:
        farm_avail_avg = float(df_perf_summary['Availability_Pct'].mean())

    _mw_hrs_den = float((pd.to_numeric(df_perf_summary.get('Rated_MW', 0.0), errors='coerce').fillna(0.0) * _p_hrs_vec).sum())
    if _mw_hrs_den > 0:
        farm_cf_avg = max(0.0, min(100.0, (farm_prod_tot / _mw_hrs_den) * 100.0))
    else:
        farm_cf_avg = float(df_perf_summary['Capacity_Factor_Pct'].mean())

    col_k1, col_k2, col_k3, col_k4 = st.columns(4)
    with col_k1:
        render_metric_card("Portföy Toplam Üretim" if is_portfolio_mode else "Santral Toplam Üretim", f"{farm_prod_tot:,.1f}", "MWh", "blue")
    with col_k2:
        render_metric_card("Ortalama Utility Availability", f"% {farm_avail_avg:.2f}", "", "green")
    with col_k3:
        render_metric_card("Ortalama Kapasite Faktörü", f"% {farm_cf_avg:.2f}", "", "purple")
    with col_k4:
        render_metric_card("Toplam Duruş Süresi", format_duration_hms(farm_down_tot), "", "red")

    st.markdown("<br>", unsafe_allow_html=True)

    # Filtre ve Kontrol Çubuğu (Santral bazlı dinamik etiket ve widget key izolasyonu)
    _scope_key_sfx = "portfolio" if is_portfolio_mode else str(active_plant)
    _turb_sorted_codes = sorted(
        df_perf_summary['Turbine'].dropna().astype(str).unique().tolist(),
        key=lambda t: (int(''.join(filter(str.isdigit, t))) if any(c.isdigit() for c in t) else 0, t),
    )
    if is_portfolio_mode or not _turb_sorted_codes:
        _code_sort_lbl = "Türbin Koduna Göre (A → Z)"
    else:
        _code_sort_lbl = f"Türbin Koduna Göre ({_turb_sorted_codes[0]} → {_turb_sorted_codes[-1]})"

    col_sort, col_filter, col_view = st.columns([2, 2, 1.5])
    with col_sort:
        sort_option = st.selectbox(
            "🔢 Sıralama Ölçütü:",
            [
                _code_sort_lbl,
                'Emreamadeliğe Göre (Düşükten Yükseğe)',
                'Emreamadeliğe Göre (Yüksekten Düşüğe)',
                'Duruş Süresine Göre (Yüksekten Düşüğe)',
                'Üretime Göre (Yüksekten Düşüğe)',
                'Üretime Göre (Düşükten Yükseğe)',
                'Kapasite Faktörüne Göre (Yüksekten Düşüğe)',
                'Kapasite Faktörüne Göre (Düşükten Yükseğe)'
            ],
            key=f"perf_sort_sel_{_scope_key_sfx}"
        )

    _filter_col = 'Display_Label' if is_portfolio_mode else 'Turbine'
    with col_filter:
        search_turb = st.multiselect(
            "🎯 Türbin Filtrele (İsteğe Bağlı):",
            options=df_perf_summary[_filter_col].tolist(),
            default=[],
            placeholder=f"Tüm türbinler ({len(df_perf_summary)} adet) gösteriliyor...",
            key=f"perf_turb_filter_{_scope_key_sfx}"
        )

    with col_view:
        view_mode = st.radio(
            "Görünüm:",
            ['🔲 Kutu Görünümü', '📋 Tablo Görünümü'],
            horizontal=True,
            key="perf_view_mode"
        )

    # Sıralama Mantığı
    if sort_option == 'Üretime Göre (Yüksekten Düşüğe)':
        df_perf_sorted = df_perf_summary.sort_values(by='Production_MWh', ascending=False)
    elif sort_option == 'Üretime Göre (Düşükten Yükseğe)':
        df_perf_sorted = df_perf_summary.sort_values(by='Production_MWh', ascending=True)
    elif sort_option == 'Emreamadeliğe Göre (Yüksekten Düşüğe)':
        df_perf_sorted = df_perf_summary.sort_values(by='Availability_Pct', ascending=False)
    elif sort_option == 'Emreamadeliğe Göre (Düşükten Yükseğe)':
        df_perf_sorted = df_perf_summary.sort_values(by='Availability_Pct', ascending=True)
    elif sort_option == 'Duruş Süresine Göre (Yüksekten Düşüğe)':
        df_perf_sorted = df_perf_summary.sort_values(by='Downtime_Hours', ascending=False)
    elif sort_option == 'Kapasite Faktörüne Göre (Yüksekten Düşüğe)':
        df_perf_sorted = df_perf_summary.sort_values(by='Capacity_Factor_Pct', ascending=False)
    elif sort_option == 'Kapasite Faktörüne Göre (Düşükten Yükseğe)':
        df_perf_sorted = df_perf_summary.sort_values(by='Capacity_Factor_Pct', ascending=True)
    else:
        df_perf_sorted = df_perf_summary.assign(
            _tnum=df_perf_summary['Turbine'].map(lambda t: int(''.join(filter(str.isdigit, str(t)))) if any(c.isdigit() for c in str(t)) else 0)
        ).sort_values(by=['Plant_Short', '_tnum', 'Turbine']).drop(columns=['_tnum'])

    if search_turb:
        df_perf_sorted = df_perf_sorted[df_perf_sorted[_filter_col].isin(search_turb)]

    st.markdown("<br>", unsafe_allow_html=True)

    if view_mode == '🔲 Kutu Görünümü':
        cols_per_row = 4
        records = df_perf_sorted.to_dict('records')
        if is_portfolio_mode and len(records) > 24:
            _lim_choice = st.radio(
                f"Gösterilecek Kutu Sayısı (Toplam {len(records)} türbin):",
                ["İlk 24", "İlk 48", "İlk 100", "Tümü"],
                horizontal=True,
                index=0,
                key="perf_portfolio_card_limit",
            )
            if _lim_choice == "İlk 24":
                records = records[:24]
            elif _lim_choice == "İlk 48":
                records = records[:48]
            elif _lim_choice == "İlk 100":
                records = records[:100]
        for i in range(0, len(records), cols_per_row):
            row_items = records[i:i + cols_per_row]
            cols = st.columns(cols_per_row)
            for idx, r in enumerate(row_items):
                with cols[idx]:
                    av_val = r['Availability_Pct']
                    if av_val >= 97.0:
                        card_bg = 'linear-gradient(180deg, #f0fdf4 0%, #ffffff 55px)'
                        card_border = '#86efac'
                        card_top = '#16a34a'
                        badge_bg = '#dcfce7'
                        badge_fg = '#14532d'
                        badge_border = '#86efac'
                        status_icon = '🟢'
                    elif av_val >= 95.0:
                        card_bg = 'linear-gradient(180deg, #fffbeb 0%, #ffffff 55px)'
                        card_border = '#fde68a'
                        card_top = '#d97706'
                        badge_bg = '#fef3c7'
                        badge_fg = '#78350f'
                        badge_border = '#fde68a'
                        status_icon = '🟡'
                    else:
                        card_bg = 'linear-gradient(180deg, #fef2f2 0%, #ffffff 55px)'
                        card_border = '#fca5a5'
                        card_top = '#dc2626'
                        badge_bg = '#fee2e2'
                        badge_fg = '#991b1b'
                        badge_border = '#fca5a5'
                        status_icon = '🔴'

                    if r['Downtime_Hours'] >= 50.0:
                        down_bg = '#fee2e2'
                        down_border = '#fca5a5'
                        down_border_left = '#dc2626'
                        down_lbl_col = '#991b1b'
                        down_val_col = '#b91c1c'
                    else:
                        down_bg = '#f1f5f9'
                        down_border = '#cbd5e1'
                        down_border_left = '#64748b'
                        down_lbl_col = '#475569'
                        down_val_col = '#1e293b'

                    card_html = textwrap.dedent(f"""
                    <div style="background: {card_bg}; border: 1.5px solid {card_border}; border-top: 4.5px solid {card_top}; border-radius: 12px; padding: 14px 15px; margin-bottom: 16px; box-shadow: 0 4px 12px rgba(0,0,0,0.06);">
                        <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid rgba(0,0,0,0.06); padding-bottom: 8px; margin-bottom: 10px;">
                            <div style="display: flex; align-items: center; gap: 7px;">
                                <span style="font-size: 14px;">{status_icon}</span>
                                <span style="font-weight: 900; font-size: 15.5px; color: #0f172a; letter-spacing: -0.3px;">{r.get('Display_Label', r['Turbine']) if is_portfolio_mode else r['Turbine']}</span>
                            </div>
                            <div style="background: {badge_bg}; border: 1.5px solid {badge_border}; padding: 3px 9px; border-radius: 7px; display: flex; align-items: center; gap: 5px; box-shadow: 0 1px 2px rgba(0,0,0,0.04);">
                                <span style="font-size: 9.5px; font-weight: 700; color: #475569; text-transform: uppercase;">Emr:</span>
                                <span style="color: {badge_fg}; font-weight: 900; font-size: 13.5px;">%{av_val:.1f}</span>
                            </div>
                        </div>
                        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 8px; font-size: 12px;">
                            <div style="background: #eff6ff; border: 1px solid #bfdbfe; border-left: 3.5px solid #007BC0; padding: 7px 9px; border-radius: 8px;">
                                <div style="color: #1e40af; font-size: 10px; font-weight: 700; text-transform: uppercase;">Üretim</div>
                                <div style="font-weight: 900; color: #0284c7; font-size: 14.5px; margin-top: 2px;">{r['Production_MWh']:,.1f} <span style="font-size: 10px; font-weight: 600;">MWh</span></div>
                            </div>
                            <div style="background: #fff7ed; border: 1px solid #fed7aa; border-left: 3.5px solid #F47B20; padding: 7px 9px; border-radius: 8px;">
                                <div style="color: #9a3412; font-size: 10px; font-weight: 700; text-transform: uppercase;">Kapasite Fak.</div>
                                <div style="font-weight: 900; color: #ea580c; font-size: 14.5px; margin-top: 2px;">%{r['Capacity_Factor_Pct']:.1f}</div>
                            </div>
                            <div style="background: {down_bg}; border: 1px solid {down_border}; border-left: 3.5px solid {down_border_left}; padding: 7px 9px; border-radius: 8px;">
                                <div style="color: {down_lbl_col}; font-size: 10px; font-weight: 700; text-transform: uppercase;">Duruş Süresi</div>
                                <div style="font-weight: 900; color: {down_val_col}; font-size: 14.5px; margin-top: 2px;">{format_duration_hms(r['Downtime_Hours'])}</div>
                            </div>
                            <div style="background: #f0fdfa; border: 1px solid #99f6e4; border-left: 3.5px solid #0d9488; padding: 7px 9px; border-radius: 8px;">
                                <div style="color: #115e59; font-size: 10px; font-weight: 700; text-transform: uppercase;">Ort. Rüzgar</div>
                                <div style="font-weight: 900; color: #0f766e; font-size: 14.5px; margin-top: 2px;">{r['Mean_Wind']:.1f} <span style="font-size: 10px; font-weight: 600;">m/s</span></div>
                            </div>
                        </div>
                    </div>
                    """).strip()
                    st.markdown(card_html, unsafe_allow_html=True)
    else:
        df_table_show = df_perf_sorted.copy()
        df_table_show['Duruş Süresi (s:d:s)'] = df_table_show['Downtime_Hours'].apply(format_duration_hms)
        _t_col_disp = 'Display_Label' if is_portfolio_mode else 'Turbine'
        df_table_show = df_table_show[[
            _t_col_disp,
            'Availability_Pct',
            'Duruş Süresi (s:d:s)',
            'Capacity_Factor_Pct',
            'Production_MWh',
            'Mean_Wind',
            'Fault_Count',
            'Rated_MW'
        ]]
        df_table_show.columns = [
            'Türbin',
            'Utility Availability (%)',
            'Duruş Süresi (s:d:s)',
            'Kapasite Faktörü (%)',
            'Toplam Üretim (MWh)',
            'Ort. Rüzgar (m/s)',
            'Arıza Sayısı (Adet)',
            'Nominal Kapasite (MW)'
        ]

        def color_avail_tab(val):
            if pd.isna(val):
                return ''
            if val >= 97.0:
                return 'background-color: #dcfce7; color: #166534; font-weight: bold;'
            elif val >= 95.0:
                return 'background-color: #fef3c7; color: #92400e; font-weight: bold;'
            return 'background-color: #fee2e2; color: #991b1b; font-weight: bold;'

        styled_perf_df = df_table_show.style.format({
            'Utility Availability (%)': '{:.2f}%',
            'Kapasite Faktörü (%)': '{:.2f}%',
            'Toplam Üretim (MWh)': '{:,.1f}',
            'Ort. Rüzgar (m/s)': '{:.2f}',
            'Arıza Sayısı (Adet)': '{:,}',
            'Nominal Kapasite (MW)': '{:.1f} MW'
        }).map(color_avail_tab, subset=['Utility Availability (%)']).set_properties(**{'border': '1px solid #e2e8f0'})

        st.dataframe(styled_perf_df, width="stretch", hide_index=True)
