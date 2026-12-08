# -*- coding: utf-8 -*-
"""
DENEYSEL: Rüzgar Senaryosu Analizi.

Performans & Üretim Özeti sayfasının akışı üzerine inşa edilmiştir.
- Rüzgar duyarlılık slider'ı ile varsayımsal senaryo üretimini simüle eder.
- Gerçekleşen (Baz) ve Senaryo 2'li aylık karşılaştırma bar grafiğini çizer.
"""

import logging
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from theme import inject_corporate_css, render_section_header
from services.scenario_wind import rebuild_scenario_daily, scenario_power
from navigation.sidebar import render_page_header_with_plant
from views.yonetici_ozeti_core import (
    calculate_summary_kpis,
    calculate_turbine_losses,
    check_scada_coverage,
    load_summary_context,
    render_energy_balance_table,
    render_energy_waterfall,
    render_executive_overview_widgets,
    render_kpi_cards,
    render_loss_breakdown,
    render_methodology_guide,
    render_monthly_table,
    render_turbine_ranking,
)

logger = logging.getLogger(__name__)


def _farm_rated_mw(df_scada, pc_curves, turbine_count, p_col, active_plant):
    rated_kw = 3450.0
    if pc_curves:
        c = list(pc_curves.values())[0]
        if hasattr(c, 'columns'):
            rated_kw = c[c.columns[1]].max()
        elif isinstance(c, dict) and 'p_active' in c:
            rated_kw = max(c['p_active'])
    elif df_scada is not None and not df_scada.empty and p_col in df_scada.columns:
        rated_kw = df_scada[p_col].quantile(0.99)
    try:
        _meta_all = st.session_state.get('turbine_metadata', {}) or {}
        _pmeta = _meta_all.get(active_plant, {}) or {}
    except Exception:
        _pmeta = {}
    _turbs = sorted(df_scada['Turbine'].dropna().unique().tolist()) if (df_scada is not None and not df_scada.empty and 'Turbine' in df_scada.columns) else list(_pmeta.keys())
    from loaders.metadata_loader import resolve_turbine_meta as _rsv_tmeta
    _caps = []
    for _t in _turbs:
        try:
            _caps.append(float((_rsv_tmeta(_pmeta, _t) or {}).get('capacity_kw', 0) or 0))
        except (TypeError, ValueError):
            _caps.append(0.0)
    if _turbs and _caps and all(_c > 0 for _c in _caps):
        return sum(_caps) / 1000.0
    return (rated_kw * turbine_count) / 1000.0


def _load_slim_scada_for_scenario(active_plant: str, start_date, end_date, use_density: bool = True):
    """
    Rüzgar senaryo simülasyonu için diskten yalnızca 5 sütunu (Timestamp, Turbine, Wind, Power, Temp)
    ve yalnızca seçilen tarih aralığını filtreleyerek okur.
    Tüm 50 sütunluk 600 MB SCADA'yı RAM'e almaz; bellek kullanımı ~20 MB seviyesinde kalır.
    """
    import os
    import pyarrow.parquet as pq
    from config.data_paths import oku_imputed, oku_scada
    from loaders.column_resolver import resolve_scada_schema

    candidate_paths = []
    if use_density:
        p_dens = str(oku_imputed(active_plant, "with_density"))
        if os.path.exists(p_dens):
            candidate_paths.append(p_dens)
    p_nodens = str(oku_imputed(active_plant, "no_density"))
    if os.path.exists(p_nodens):
        candidate_paths.append(p_nodens)
    p_imp = str(oku_imputed(active_plant))
    if os.path.exists(p_imp):
        candidate_paths.append(p_imp)
    p_scada = str(oku_scada(active_plant))
    if os.path.exists(p_scada):
        candidate_paths.append(p_scada)

    if not candidate_paths:
        return pd.DataFrame(), None

    for parquet_path in candidate_paths:
        try:
            pf = pq.ParquetFile(parquet_path)
            dummy_df = pd.DataFrame([{c: 1 for c in pf.schema.names}])
            schema = resolve_scada_schema(dummy_df, plant_id=active_plant)
            if not schema.is_valid or not schema.time_col or not schema.wind_col or not schema.power_col:
                continue

            needed_cols = [schema.time_col, schema.turbine_col, schema.wind_col, schema.power_col]
            if schema.temp_col and schema.temp_col in pf.schema.names:
                needed_cols.append(schema.temp_col)

            filters = []
            if start_date:
                filters.append((schema.time_col, '>=', pd.Timestamp(start_date)))
            if end_date:
                filters.append((schema.time_col, '<=', pd.Timestamp(end_date) + pd.Timedelta(days=1)))

            df = pd.read_parquet(parquet_path, columns=needed_cols, filters=filters if filters else None)
            if df is None or df.empty:
                continue

            if schema.turbine_col in df.columns:
                df[schema.turbine_col] = df[schema.turbine_col].astype('category')
            for c in [schema.wind_col, schema.power_col]:
                if c in df.columns:
                    df[c] = df[c].astype('float32')
            if schema.temp_col and schema.temp_col in df.columns:
                df[schema.temp_col] = df[schema.temp_col].astype('float32')

            return df, schema
        except Exception as e:
            logger.warning(f"Slim SCADA projection yüklenemedi ({parquet_path}): {e}")
            continue

    return pd.DataFrame(), None


def _cf_pct(production_mwh, farm_rated_mw, period_hours_single):
    tot = farm_rated_mw * period_hours_single
    if tot > 0:
        return min(100.0, max(0.0, (production_mwh / tot) * 100.0))
    return 0.0


def main():
    if st.session_state.get('user', {}).get('role', '') != "Sistem Yöneticisi":
        st.error("⛔ Bu sayfa yalnızca Sistem Yöneticisi yetkisine sahip kullanıcılara açıktır (hedef dışı / deneysel içerik).")
        st.stop()
    inject_corporate_css()

    ctx = load_summary_context(need_scada=False)
    active_plant = ctx['active_plant']
    df_scada_raw = ctx['df_scada_raw']
    df_event_raw = ctx['df_event_raw']
    df_event = ctx['df_event']
    df_daily_sub = ctx['df_daily_sub']
    time_col = ctx['time_col']
    p_col = ctx['p_col']
    w_col = ctx['w_col']
    ev_time_col = ctx['ev_time_col']
    start_date = ctx['start_date']
    end_date = ctx['end_date']
    total_days = ctx['total_days']
    date_str = ctx['date_str']
    use_density = ctx['use_density']
    pc_mapping = ctx['pc_mapping']
    pc_curves = ctx['pc_curves']

    render_page_header_with_plant(
        "Rüzgar Senaryosu Analizi (Deneysel)",
        f"Rüzgar hızı duyarlılık & üretim senaryo simülasyonu — Dönem: {date_str}",
        "🧪",
    )

    if not check_scada_coverage(df_scada_raw, time_col, start_date, end_date, df_event_raw, ev_time_col,
                                min_date=ctx.get('min_data_date'), max_date=ctx.get('max_data_date')):
        return
    if df_daily_sub.empty:
        st.warning("Seçilen tarih aralığında veri bulunamadı.")
        st.stop()

    # --- RÜZGAR SENARYO SLIDER ---
    pct = st.slider(
        "Rüzgar hızı değişimi (%) — negatif: daha az esti, pozitif: daha çok esti",
        min_value=-30, max_value=30, value=-10, step=5, key="senaryo_wind_pct",
    )

    df_slim, schema = _load_slim_scada_for_scenario(active_plant, start_date, end_date, use_density)
    if df_slim.empty or not schema or not schema.wind_col or not schema.power_col:
        st.warning("Senaryo simülasyonu için SCADA zaman serisi bulunamadı.")
        st.stop()

    scen_time_col = schema.time_col
    scen_wind_col = schema.wind_col
    scen_power_col = schema.power_col
    scen_temp_col = schema.temp_col
    scen_turbine_col = schema.turbine_col or 'Turbine'

    res = scenario_power(
        df_slim, scen_wind_col, scen_power_col, pct, pc_mapping, pc_curves,
        temp_col=scen_temp_col, turbine_meta=ctx['plant_meta'],
        turbine_col=scen_turbine_col,
    )
    p_scen, factor, unmapped = res['power'], res['wind_factor'], res['unmapped']

    df_scen = df_slim[[scen_time_col, scen_turbine_col]].copy()
    df_scen['_scen_w'] = df_slim[scen_wind_col] * factor
    df_scen['_scen_p'] = p_scen
    df_scen['_scen_theo'] = res['theo_std']
    df_scen['_scen_theo_iec'] = res['theo_iec']
    df_scen['_scen_over'] = res['over_std']
    df_scen['_scen_over_iec'] = res['over_iec']
    df_daily_scen = rebuild_scenario_daily(
        df_daily_sub, df_scen, scen_time_col,
        turbine_col=scen_turbine_col,
    )

    mean_w_base = float(df_slim[scen_wind_col].mean()) if scen_wind_col in df_slim.columns else 0.0
    mean_w_scen = float(mean_w_base * factor)

    # Hesaplama bittiğinde büyük ara dataframe'leri serbest bırak
    del df_slim, df_scen, res, p_scen
    import gc
    gc.collect()

    if unmapped:
        st.info(f"ℹ️ Eğri bulunamayan {len(unmapped)} türbinde baz üretim korundu: "
                f"{', '.join(sorted(map(str, unmapped))[:10])}"
                f"{' …' if len(unmapped) > 10 else ''}")

    from services.kpi_engine import resolve_calculated_event_loss_col
    dur_col = 'Duration (Min)'
    loss_col = resolve_calculated_event_loss_col(df_event, use_density=use_density) or 'Calculated Lost kWh (Selected)'

    m_base = calculate_summary_kpis(
        df_daily_sub, pd.DataFrame(), df_event, use_density, total_days,
        time_col, p_col, dur_col, loss_col,
    )
    m_scen = calculate_summary_kpis(
        df_daily_scen, pd.DataFrame(), df_event, use_density, total_days,
        time_col, p_col, dur_col, loss_col,
    )
    farm_rated_mw = _farm_rated_mw(None, pc_curves, m_scen['turbine_count'], p_col, active_plant)
    cf_base = _cf_pct(m_base['total_production_mwh'], farm_rated_mw, m_base['period_hours_single'])
    cf_scen = _cf_pct(m_scen['total_production_mwh'], farm_rated_mw, m_scen['period_hours_single'])
    m_scen['capacity_factor_pct'] = cf_scen
    m_scen['farm_rated_mw'] = farm_rated_mw

    act_prod_mwh = m_base['total_production_mwh']
    scen_prod_mwh = m_scen['total_production_mwh']

    # --- BÜTÇE HEDEFİ ENTEGRASYONU (services/budget_service.py) ---
    from services.budget_service import (
        get_annual_budget,
        get_monthly_budget_distribution,
        load_budget_targets,
        save_budget_targets,
    )
    _budget_year = int(getattr(end_date, "year", None) or getattr(start_date, "year", 2026))
    _saved_annual_budget = get_annual_budget(active_plant, _budget_year)
    with st.expander(f"🎯 Yıllık Net Üretim Bütçe Hedefi ({active_plant} · {_budget_year})", expanded=False):
        bc1, bc2 = st.columns([2.5, 1])
        with bc1:
            _new_annual_budget = st.number_input(
                f"{_budget_year} Yıllık Net Bütçe Hedefi (MWh)",
                min_value=0.0,
                max_value=5_000_000.0,
                value=float(_saved_annual_budget),
                step=1000.0,
                key=f"scen_budget_input_{active_plant}_{_budget_year}",
                help="0 girilirse bütçe karşılaştırması gizlenir; girilen yıllık hedef aylık gerçekleşen profiline göre dağıtılır.",
            )
        with bc2:
            st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
            if st.button("💾 Bütçeyi Kaydet", key=f"scen_budget_save_{active_plant}_{_budget_year}", width="stretch"):
                _all_b = load_budget_targets()
                _all_b.setdefault(active_plant, {})[str(_budget_year)] = float(_new_annual_budget)
                if save_budget_targets(_all_b):
                    _saved_annual_budget = float(_new_annual_budget)
                    st.success(f"✅ {active_plant} ({_budget_year}) bütçe hedefi kaydedildi.")
    monthly_budget_map, period_budget_mwh = get_monthly_budget_distribution(
        active_plant, _budget_year, df_daily_sub=df_daily_sub
    )

    # --- GERÇEKLEŞEN VS SENARYO DELTA KARTLARI ---
    render_section_header("🧪 Rüzgar Senaryosu Performans Özeti")
    if period_budget_mwh > 0:
        k1, k2, k3, k4 = st.columns(4)
    else:
        k1, k2, k3 = st.columns(3)
        k4 = None

    with k1:
        st.metric(
            "⚡ Gerçekleşen (Brüt)",
            f"{act_prod_mwh:,.1f} MWh",
            delta=f"Kapasite Faktörü: %{cf_base:.1f}",
            delta_color="off",
            help="SCADA gerçekleşen brüt üretim (Prod_Clip_MWh)"
        )
    with k2:
        d_scen = scen_prod_mwh - act_prod_mwh
        d_scen_pct = (d_scen / act_prod_mwh * 100.0) if act_prod_mwh > 0 else 0.0
        st.metric(
            f"🧪 Senaryo (%{pct:+d} Rüzgar)",
            f"{scen_prod_mwh:,.1f} MWh",
            delta=f"{d_scen:+,.1f} MWh ({d_scen_pct:+.1f}% baza göre)",
            help="Rüzgar senaryosunda tahmini üretim"
        )
    with k3:
        st.metric(
            "🌬️ Ort. Rüzgar Hızı",
            f"{mean_w_base:.2f} m/s",
            delta=f"Senaryo: {mean_w_scen:.2f} m/s ({mean_w_scen - mean_w_base:+.2f})",
            help="SCADA ortalama rüzgar hızı"
        )
    if k4 is not None:
        with k4:
            d_bud = scen_prod_mwh - period_budget_mwh
            d_bud_pct = (d_bud / period_budget_mwh * 100.0) if period_budget_mwh > 0 else 0.0
            st.metric(
                f"🎯 Dönem Bütçesi ({_budget_year})",
                f"{period_budget_mwh:,.1f} MWh",
                delta=f"Senaryo farkı: {d_bud:+,.1f} MWh ({d_bud_pct:+.1f}%)",
                help="Yıllık bütçe hedefinin seçili dönemdeki aylık profil dağılımı"
            )

    # --- AYLIK 2'Lİ BAR GRAFİĞİ (Gerçekleşen vs Senaryo) ---
    try:
        b = df_daily_sub.copy()
        b['_m'] = pd.to_datetime(b['Date']).dt.strftime('%Y-%m')
        s = df_daily_scen.copy()
        s['_m'] = pd.to_datetime(s['Date']).dt.strftime('%Y-%m')
        months = sorted(set(b['_m'].dropna()) | set(s['_m'].dropna()))

        y_b = [float(b.loc[b['_m'] == m, 'Prod_Clip_MWh'].sum()) for m in months]
        y_s = [float(s.loc[s['_m'] == m, 'Prod_Clip_MWh'].sum()) for m in months]

        fig_bar = go.Figure()
        fig_bar.add_bar(x=months, y=y_b, name='Gerçekleşen (Baz)', marker_color='#0284c7')
        fig_bar.add_bar(x=months, y=y_s, name=f'Senaryo (%{pct:+d} Rüzgar)', marker_color='#F47B20')
        if monthly_budget_map:
            y_bud = [float(monthly_budget_map.get(m, 0.0)) for m in months]
            if any(v > 0 for v in y_bud):
                fig_bar.add_trace(
                    go.Scatter(
                        x=months,
                        y=y_bud,
                        name='Bütçe Hedefi (MWh)',
                        mode='lines+markers',
                        line=dict(color='#16a34a', width=2.5, dash='dash'),
                        marker=dict(size=7),
                    )
                )

        fig_bar.update_layout(
            title='Aylık Üretim Karşılaştırması: Gerçekleşen vs Senaryo (MWh)',
            barmode='group',
            template='plotly_white',
            height=380,
            margin=dict(l=20, r=20, t=50, b=20),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5)
        )
        st.plotly_chart(fig_bar, width="stretch")
    except Exception as e:
        st.caption(f"Aylık karşılaştırma çizilemedi: {e}")

    st.markdown("<hr style='margin: 24px 0;'>", unsafe_allow_html=True)

    # --- Kaynak sayfanın birebir akışı (senaryo verisiyle) ---
    period_hours_single = m_scen['period_hours_single']
    render_executive_overview_widgets(
        m_scen, df_daily_scen, pd.DataFrame(), df_event, period_hours_single,
        pc_mapping, pc_curves,
    )
    render_kpi_cards(m_scen)
    render_energy_waterfall(m_scen)
    render_monthly_table(
        df_daily_scen, pd.DataFrame(), df_event, time_col, p_col, w_col,
        ev_time_col, dur_col, m_scen['turbine_count'], farm_rated_mw,
        m_scen['availability_pct'],
    )
    df_t_loss = calculate_turbine_losses(df_daily_scen, use_density,
                                         ctx['plant_meta'], pc_mapping)
    if not df_t_loss.empty:
        render_loss_breakdown(df_t_loss)
    render_turbine_ranking(df_daily_scen, pd.DataFrame(), df_event, p_col, dur_col,
                           period_hours_single)
    render_energy_balance_table(df_daily_scen, use_density)
    render_methodology_guide(active_plant, date_str, m_scen)
    st.info(
        f"🧪 **Senaryo yöntem notu:** rüzgar ×{factor:.2f}; her üretken dilimde "
        f"P' = P + [eğri(v') − eğri(v)] (ölçülen güç korunur, yalnızca rüzgar "
        f"etkisi eklenir; 0 kW altı ve anma güç üstü kırpılır). Teorik güç ve "
        f"Overperformance dilim seviyesinde kurucuyla aynı kuralla yeniden "
        f"hesaplanır; Underperformance oranla ölçeklenir. Kayıp kalemleri ve "
        f"duruş saatleri bazla aynıdır. Kaydırıcı %0 iken sonuçlar kaynak "
        f"sayfayla birebir aynıdır."
    )

    try:
        from utils.state_manager import release_os_memory
        release_os_memory()
    except Exception:
        pass


if __name__ == '__main__' or True:
    main()
