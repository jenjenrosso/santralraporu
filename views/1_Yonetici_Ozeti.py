"""
Performans & Uretim Ozeti (ince sarmalayici).
Gerceklesme views/yonetici_ozeti_core.py icindedir; bu dosya yalnizca
main() akisini tutar. Deneysel Ruzgar Senaryosu sayfasi da ayni
cekirdegi kullanir (kopya kod yok).
SILME NOTU: deneysel sayfa kaldirilirken bu dosyaya dokunulmaz.
"""
import streamlit as st

from views.yonetici_ozeti_core import (
    inject_corporate_css,
    load_summary_context,
    calculate_air_density,
    render_page_header,
    check_scada_coverage,
    calculate_summary_kpis,
    render_executive_overview_widgets,
    render_kpi_cards,
    render_energy_waterfall,
    render_monthly_table,
    calculate_turbine_losses,
    render_loss_breakdown,
    render_turbine_ranking,
    render_energy_balance_table,
    render_methodology_guide,
    render_oem_selector_and_filter,
    render_major_downtimes_section,
)


def main():
    inject_corporate_css()

    ctx = load_summary_context()
    active_plant = ctx['active_plant']
    df_scada_raw = ctx['df_scada_raw']
    df_event_raw = ctx['df_event_raw']
    df_scada = ctx['df_scada']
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
    period_hours = ctx['period_hours']
    use_density = ctx['use_density']
    plant_meta = ctx['plant_meta']
    pc_mapping = ctx['pc_mapping']
    pc_curves = ctx['pc_curves']

    _h1, _h2 = st.columns([7, 3])
    with _h1:
        render_page_header("Yönetici Özeti", f"Santral Performansının Özeti — Seçili Dönem: {date_str}", "📊")
    with _h2:
        from navigation.sidebar import render_header_plant_selector
        render_header_plant_selector()
        is_fleet_mode = st.toggle(
            "🌐 Tüm Santraller (Filo Modu)",
            value=st.session_state.get("perf_summary_fleet_mode", False),
            key="perf_summary_fleet_mode",
            help="Ağır SCADA yüklemeden tüm RES santrallerinin günlük özetlerini birleştirerek filo performansını gösterir.",
        )

    if is_fleet_mode:
        from views.components.fleet_mode_loader import (
            load_fleet_daily_summary_cached,
            load_fleet_events_cached,
            get_fleet_total_capacity_mw,
        )
        import pandas as pd

        s_iso = start_date.isoformat() if hasattr(start_date, "isoformat") else str(start_date)[:10]
        e_iso = end_date.isoformat() if hasattr(end_date, "isoformat") else str(end_date)[:10]
        df_daily_sub, covered_plants, missing_plants = load_fleet_daily_summary_cached(s_iso, e_iso)
        df_event, _, _ = load_fleet_events_cached(s_iso, e_iso, use_density=use_density)
        df_scada = pd.DataFrame()
        active_plant_disp = f"Tüm Filo ({len(covered_plants)} Santral)"

        st.markdown(
            f"<div style='background: #0d2240; padding: 12px 18px; border-radius: 8px; border-left: 4px solid #F47B20; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: center;'>"
            f"<div style='color: #ffffff; font-size: 13px;'><strong>📅 İncelenen Veri Aralığı:</strong> <span style='color: #38bdf8; font-weight: bold;'>{date_str}</span></div>"
            f"<div style='color: #94a3b8; font-size: 12px;'>Aktif Kapsam: <span style='color: #F47B20; font-weight: bold;'>🌐 {active_plant_disp}</span></div>"
            f"</div>",
            unsafe_allow_html=True,
        )
        if missing_plants:
            st.info(f"ℹ️ Seçili dönemde günlük özet verisi bulunmayan santraller: {', '.join(missing_plants)}")
        if df_daily_sub.empty:
            st.warning("Seçilen tarih aralığında filo düzeyinde günlük özet verisi bulunamadı.")
            return

        dur_col = 'Duration (Min)'
        loss_col = 'Calculated Lost kWh (Selected)' if (not df_event.empty and 'Calculated Lost kWh (Selected)' in df_event.columns) else 'Lost kWh'
        kpi_metrics = calculate_summary_kpis(
            df_daily_sub, df_scada, df_event, use_density, total_days,
            time_col, p_col, dur_col, loss_col
        )
        turbine_count = kpi_metrics['turbine_count']
        period_hours_single = kpi_metrics['period_hours_single']
        farm_rated_mw = get_fleet_total_capacity_mw(covered_plants)
        tot_rated_energy = farm_rated_mw * period_hours_single
        kpi_metrics['capacity_factor_pct'] = min(100.0, max(0.0, (kpi_metrics['total_production_mwh'] / tot_rated_energy) * 100.0)) if tot_rated_energy > 0 else 0.0
        kpi_metrics['farm_rated_mw'] = farm_rated_mw

        render_executive_overview_widgets(
            kpi_metrics, df_daily_sub, df_scada, df_event, period_hours_single,
            {}, {}
        )
        render_kpi_cards(kpi_metrics)
        render_energy_waterfall(kpi_metrics)
        render_monthly_table(
            df_daily_sub, df_scada, df_event, time_col, p_col, w_col,
            ev_time_col, dur_col, turbine_count, farm_rated_mw, kpi_metrics['availability_pct']
        )
        render_turbine_ranking(df_daily_sub, df_scada, df_event, p_col, dur_col, period_hours_single)
        render_energy_balance_table(df_daily_sub, use_density)
        render_methodology_guide(active_plant_disp, date_str, kpi_metrics)
        return

    density_badge_html = ""
    avg_temp = ctx.get('avg_temp', 14.9)
    if use_density:
        avg_rho = calculate_air_density(avg_temp, hub_altitude_m=550.0)
        density_badge_html = f"<div style='margin-top: 6px; font-size: 11.5px; color: #38bdf8;'>⚡ <strong>IEC 61400-12-1 Hava Yoğunluğu Düzeltmesi: AKTİF</strong> (Dönem Ort. Sıcaklık: <strong>{avg_temp:.1f}°C</strong> · Ort. Yoğunluk: <strong>{avg_rho:.3f} kg/m³</strong>)</div>"

    st.markdown(f"""<div style='background: #0d2240; padding: 12px 18px; border-radius: 8px; border-left: 4px solid #F47B20; margin-bottom: 18px; display: flex; justify-content: space-between; align-items: center;'><div><div style='color: #ffffff; font-size: 13px;'><strong>📅 İncelenen Veri Aralığı:</strong> <span style='color: #38bdf8; font-weight: bold;'>{date_str}</span></div>{density_badge_html}</div><div style='color: #94a3b8; font-size: 12px; text-align: right;'>Aktif Santral: <span style='color: #F47B20; font-weight: bold;'>{active_plant}</span></div></div>""", unsafe_allow_html=True)

    # 10-Dakikalık SCADA veri kapsam kontrolü
    if not check_scada_coverage(df_scada_raw, time_col, start_date, end_date, df_event_raw, ev_time_col, min_date=ctx.get('min_data_date'), max_date=ctx.get('max_data_date')):
        return

    if df_daily_sub.empty and df_scada.empty:
        st.warning("Seçilen tarih aralığında SCADA kaydı bulunamadı. Lütfen sol paneldeki tarih aralığını genişletiniz.")
        st.stop()

    selected_oem, df_daily_sub, df_scada, df_event = render_oem_selector_and_filter(
        active_plant, plant_meta, df_daily_sub, df_scada, df_event
    )
    if df_daily_sub.empty and df_scada.empty:
        st.info(f"ℹ️ '{active_plant}' sahasındaki **{selected_oem}** türbinleri için seçili dönemde henüz SCADA verisi yüklenmedi.")
        return

    from services.kpi_engine import resolve_calculated_event_loss_col
    dur_col = 'Duration (Min)'
    loss_col = resolve_calculated_event_loss_col(df_event, use_density=use_density) or 'Calculated Lost kWh (Selected)'

    kpi_metrics = calculate_summary_kpis(
        df_daily_sub, df_scada, df_event, use_density, total_days,
        time_col, p_col, dur_col, loss_col, plant_name=active_plant
    )
    if kpi_metrics.get('covered_days') and kpi_metrics.get('requested_days') and kpi_metrics['covered_days'] < kpi_metrics['requested_days']:
        st.info(
            f"ℹ️ **Veri Kapsama Notu:** Seçili **{kpi_metrics['requested_days']}** takvim gününün "
            f"**{kpi_metrics['covered_days']}** gününde veri bulunmaktadır. Kapasite Faktörü ve Emre Amadelik "
            f"tüm modüllerle tutarlı olarak verisi bulunan **{kpi_metrics['covered_days']} gün** üzerinden hesaplanmıştır."
        )
    if kpi_metrics.get('missing_power_slices', 0) > 0:
        st.warning(
            f"⚠️ **Eksik Aktif Güç Telemetrisi:** Seçili aralıkta **{kpi_metrics['missing_power_days']}** günde toplam "
            f"**{kpi_metrics['missing_power_slices']:,}** adet 10 dk'lık SCADA diliminde Aktif Güç verisi eksik (`NaN`) "
            f"olduğu için bu dilimler teorik üretim ve kayıp hesabından hariç tutuldu."
        )
    turbine_count = kpi_metrics['turbine_count']
    period_hours_single = kpi_metrics['period_hours_single']

    rated_kw = 3450.0
    if pc_curves:
        c = list(pc_curves.values())[0]
        rated_kw = c[c.columns[1]].max()
    elif p_col in df_scada.columns:
        rated_kw = df_scada[p_col].quantile(0.99)
    # Karışık filo düzeltmesi: tek eğri × tüm türbin yerine türbin bazında
    # kapasitelerin toplamı (örn. Bandırma: 20×3.0 + 9×3.45 = 91.05 MW).
    try:
        _meta_all = st.session_state.get('turbine_metadata', {}) or {}
        _pmeta = _meta_all.get(active_plant, {}) or {}
    except Exception:
        _pmeta = {}
    _turbs = sorted(df_daily_sub['Turbine'].dropna().unique().tolist()) if not df_daily_sub.empty else (sorted(df_scada['Turbine'].dropna().unique().tolist()) if 'Turbine' in df_scada.columns else [])
    from loaders.metadata_loader import resolve_turbine_meta as _resolve_tmeta
    _caps = []
    for _t in _turbs:
        try:
            _caps.append(float((_resolve_tmeta(_pmeta, _t) or {}).get('capacity_kw', 0) or 0))
        except (TypeError, ValueError):
            _caps.append(0.0)
    if _turbs and _caps and all(_c > 0 for _c in _caps):
        farm_rated_mw = sum(_caps) / 1000.0
    else:
        farm_rated_mw = (rated_kw * turbine_count) / 1000.0

    tot_rated_energy = farm_rated_mw * period_hours_single
    if tot_rated_energy > 0:
        cf_pct = min(100.0, max(0.0, (kpi_metrics['total_production_mwh'] / tot_rated_energy) * 100.0))
    else:
        cf_pct = 0.0
    kpi_metrics['capacity_factor_pct'] = cf_pct
    kpi_metrics['farm_rated_mw'] = farm_rated_mw

    render_executive_overview_widgets(
        kpi_metrics, df_daily_sub, df_scada, df_event, period_hours_single,
        pc_mapping, pc_curves
    )
    render_kpi_cards(kpi_metrics)
    render_major_downtimes_section(active_plant, start_date, end_date)
    render_energy_waterfall(kpi_metrics)

    render_monthly_table(
        df_daily_sub, df_scada, df_event, time_col, p_col, w_col,
        ev_time_col, dur_col, turbine_count, farm_rated_mw, kpi_metrics['availability_pct']
    )

    df_t_loss = calculate_turbine_losses(df_daily_sub, use_density, plant_meta, pc_mapping)
    if not df_t_loss.empty:
        render_loss_breakdown(df_t_loss)

    render_turbine_ranking(df_daily_sub, df_scada, df_event, p_col, dur_col, period_hours_single)
    render_energy_balance_table(df_daily_sub, use_density)
    render_methodology_guide(active_plant, date_str, kpi_metrics)

    try:
        from utils.state_manager import release_os_memory
        release_os_memory()
    except Exception:
        pass


if __name__ == '__main__' or True:
    main()
