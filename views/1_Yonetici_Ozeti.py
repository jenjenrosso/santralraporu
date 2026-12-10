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
    calculate_fleet_summary_kpis,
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
    # Tek-santral grafik/tablolarına da kuyruk-günü temizliği uygulanır
    # (SSOT içi hesap zaten kırpılmış dilimle çalışır).
    try:
        from services.kpi_engine import strip_boundary_tail_days as _strip_t
        if df_daily_sub is not None and not df_daily_sub.empty and "Date" in df_daily_sub.columns:
            df_daily_sub, _ = _strip_t(df_daily_sub)
    except Exception:
        pass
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
        from utils.role_manager import has_all_plants_access
        render_header_plant_selector()
        _uobj = st.session_state.get("user") or {}
        _can_fleet = has_all_plants_access(_uobj.get("role", ""), _uobj.get("plant", "Tümü"))
        if _can_fleet:
            is_fleet_mode = st.toggle(
                "🌐 Tüm Santraller (Filo Modu)",
                value=st.session_state.get("perf_summary_fleet_mode", False),
                key="perf_summary_fleet_mode",
                help="Ağır SCADA yüklemeden tüm RES santrallerinin günlük özetlerini santral bazında ağırlıklandırarak filo performansını gösterir.",
            )
        else:
            is_fleet_mode = False

    if is_fleet_mode:
        from views.components.fleet_mode_loader import (
            list_fleet_wind_plants,
            load_fleet_daily_summary_by_plant_cached,
            _short_plant,
        )
        from services.kpi_engine import (
            compute_fleet_monthly_kpis,
            compute_fleet_turbine_kpis,
            strip_boundary_tail_days,
        )
        import datetime as _dt
        import pandas as pd

        s_iso = start_date.isoformat() if hasattr(start_date, "isoformat") else str(start_date)[:10]
        e_iso = end_date.isoformat() if hasattr(end_date, "isoformat") else str(end_date)[:10]
        auth_plants = tuple(list_fleet_wind_plants(apply_auth=True))
        plant_daily_map, covered_plants, missing_plants = load_fleet_daily_summary_by_plant_cached(
            s_iso, e_iso, plants_tuple=auth_plants
        )
        df_event = pd.DataFrame()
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
        if not plant_daily_map:
            st.warning("Seçilen tarih aralığında filo düzeyinde günlük özet verisi bulunamadı.")
            return

        kpi_metrics = calculate_fleet_summary_kpis(plant_daily_map, use_density, total_days)
        fleet_monthly_df = compute_fleet_monthly_kpis(plant_daily_map)
        fleet_turbine_df = compute_fleet_turbine_kpis(plant_daily_map, use_density=use_density)

        # Eşit olmayan veri kapsamı uyarısı + Ortak Dönem / 2026 kısayolları
        cov = kpi_metrics.get("coverage_summary") or {}
        if cov.get("has_unequal_coverage"):
            c_min_d = cov.get("min_covered_days", 0)
            c_max_d = cov.get("max_covered_days", 0)
            c_s = cov.get("common_start_date")
            c_e = cov.get("common_end_date")
            st.info(
                f"ℹ️ **Filo Veri Kapsamı Notu:** Seçili aralıkta santrallerin kapsanan gün sayıları "
                f"**{c_min_d} – {c_max_d} gün** arasında değişmektedir. Kapasite Faktörü (MW-saat ağırlıklı) "
                f"ve Emre Amadelik (türbin-saat ağırlıklı) her santralin kendi gerçek gün sayısıyla "
                f"hesaplanmıştır; toplam MWh değerleri mevcut verilerin toplamıdır."
            )
            # Dinamik eksik-veri bildirimi: kapsama tam olmayan her santral isimle listelenir
            # (örn. Pelit 154/334 gün). Tam-kayıp santraller yukarıdaki info satırında zaten ayrıca belirtilir.
            from services.kpi_engine import flag_incomplete_plant_coverage as _flag_cov
            _lagging = _flag_cov(cov.get("per_plant_ranges"), total_days)
            if _lagging:
                _lag_txt = ", ".join(
                    f"{f['plant_short']} ({f['covered_days']}/{f['requested_days']} gün, %{f['coverage_pct']:.0f})"
                    for f in _lagging
                )
                st.warning(
                    f"⚠️ **Eksik Verili Santraller:** Seçili aralıkta verisi tam olmayan santraller: {_lag_txt}. "
                    f"Bu santrallerin KPI'ları kendi gerçek gün sayılarıyla hesaplanmıştır."
                )
            _btn_cols = st.columns([2.2, 2.2, 5.6])
            if c_s and c_e and (c_s != start_date or c_e != end_date):
                with _btn_cols[0]:
                    if st.button(
                        f"📅 Ortak Döneme Kırp ({c_s:%d.%m.%Y}–{c_e:%d.%m.%Y})",
                        key="fleet_yo_common_period_btn",
                        width="stretch",
                    ):
                        st.session_state["_pending_global_date_range"] = (c_s, c_e, "custom")
                        st.rerun()
            if start_date < _dt.date(2026, 1, 1) and end_date >= _dt.date(2026, 1, 1):
                with _btn_cols[1]:
                    if st.button(
                        f"📅 2026 Filo Dönemi (01.01.2026–{end_date:%d.%m.%Y})",
                        key="fleet_yo_2026_btn",
                        width="stretch",
                    ):
                        st.session_state["_pending_global_date_range"] = (_dt.date(2026, 1, 1), end_date, "custom")
                        st.rerun()
            per_r = cov.get("per_plant_ranges") or []
            if per_r:
                with st.expander("📋 Santral Bazlı Tarih Kapsamı ve Gün Sayıları", expanded=False):
                    _cov_df = pd.DataFrame([
                        {
                            "Santral": r["plant_short"],
                            "Başlangıç": r["min_date"].strftime("%d.%m.%Y") if r.get("min_date") else "—",
                            "Bitiş": r["max_date"].strftime("%d.%m.%Y") if r.get("max_date") else "—",
                            "Kapsanan Gün": r["covered_days"],
                            "Türbin": r["turbine_count"],
                            "Kurulu Güç (MW)": round(r["capacity_mw"], 2),
                        }
                        for r in per_r
                    ])
                    st.dataframe(_cov_df, width="stretch", hide_index=True)

        dropped_tails = kpi_metrics.get("dropped_tail_days") or []
        if dropped_tails:
            _t_txt = ", ".join(
                f"{t['plant_short']} ({t['date']}, {t['max_slices']} dilim)"
                for t in dropped_tails
            )
            st.caption(f"ℹ️ Komşu aya taşan ≤1 saatlik sınır sızıntıları hesaplama dışı bırakıldı: {_t_txt}.")

        # Enerji dengesi tablosu için sınır kuyrukları temizlenmiş birleşik çerçeve
        _bal_frames = []
        for _pid, _dfp in plant_daily_map.items():
            _dfc, _ = strip_boundary_tail_days(_dfp)
            _sp = _short_plant(_pid)
            _dfc = _dfc.copy()
            _dfc["Plant"] = _sp
            _dfc["Turbine"] = _sp + " - " + _dfc["Turbine"].astype(str)
            _bal_frames.append(_dfc)
        df_daily_sub = pd.concat(_bal_frames, ignore_index=True) if _bal_frames else pd.DataFrame()

        dur_col = 'Duration (Min)'
        turbine_count = kpi_metrics['turbine_count']
        period_hours_single = kpi_metrics['period_hours_single']
        farm_rated_mw = kpi_metrics['farm_rated_mw']

        render_executive_overview_widgets(
            kpi_metrics, df_daily_sub, df_scada, df_event, period_hours_single,
            {}, {}, fleet_turbine_df=fleet_turbine_df,
        )
        render_kpi_cards(kpi_metrics, df_daily_sub, None, start_date, end_date, use_density)
        render_energy_waterfall(kpi_metrics, df_daily_sub, start_date, end_date)
        render_monthly_table(
            df_daily_sub, df_scada, df_event, time_col, p_col, w_col,
            ev_time_col, dur_col, turbine_count, farm_rated_mw, kpi_metrics['availability_pct'],
            fleet_monthly_df=fleet_monthly_df,
        )
        render_turbine_ranking(
            df_daily_sub, df_scada, df_event, p_col, dur_col, period_hours_single,
            fleet_turbine_df=fleet_turbine_df,
        )
        render_energy_balance_table(df_daily_sub, use_density)
        render_methodology_guide(active_plant_disp, date_str, kpi_metrics)
        return

    density_badge_html = ""
    avg_temp = ctx.get('avg_temp', 15.0)
    _temp_default = bool(ctx.get('avg_temp_is_default', False))
    # Secili santralin gercek ortalama hub+arazi rakim (m); meta yoksa 550.0 yedegi korunur.
    _alt_vals = []
    try:
        for _tm in (plant_meta or {}).values():
            if isinstance(_tm, dict) and _tm.get('total_hub_altitude_m') is not None:
                _af = float(_tm.get('total_hub_altitude_m'))
                if _af > 0:
                    _alt_vals.append(_af)
    except Exception:
        _alt_vals = []
    hub_alt = float(sum(_alt_vals) / len(_alt_vals)) if _alt_vals else 550.0
    if use_density:
        avg_rho = calculate_air_density(avg_temp, hub_altitude_m=hub_alt)
        _temp_lbl = f"{avg_temp:.1f}°C (varsayılan)" if _temp_default else f"{avg_temp:.1f}°C"
        density_badge_html = f"<div style='margin-top: 6px; font-size: 11.5px; color: #38bdf8;'>⚡ <strong>IEC 61400-12-1 Hava Yoğunluğu Düzeltmesi: AKTİF</strong> (Dönem Ort. Sıcaklık: <strong>{_temp_lbl}</strong> · Rakım: <strong>{hub_alt:.0f} m</strong> · Ort. Yoğunluk: <strong>{avg_rho:.3f} kg/m³</strong>)</div>"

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

    # SSOT ilk kaynaktır: kpi_engine çıktısındaki cf/capacity doğrudan kullanılır,
    # yeniden hesaplanmaz. Yalnızca SSOT üretemediyse eski yedek devreye girer.
    cf_pct = float(kpi_metrics.get('capacity_factor_pct', 0.0) or 0.0)
    farm_rated_mw = float(kpi_metrics.get('farm_rated_mw', 0.0) or 0.0)
    if farm_rated_mw <= 0:
        rated_kw = 3450.0  # son çare yedek; metadata çözümü önceliklidir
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
    render_kpi_cards(kpi_metrics, df_daily_sub, df_event, start_date, end_date, use_density)
    render_major_downtimes_section(active_plant, start_date, end_date)
    render_energy_waterfall(kpi_metrics, df_daily_sub, start_date, end_date)

    render_monthly_table(
        df_daily_sub, df_scada, df_event, time_col, p_col, w_col,
        ev_time_col, dur_col, turbine_count, farm_rated_mw, kpi_metrics['availability_pct']
    )

    df_t_loss = calculate_turbine_losses(df_daily_sub, use_density, plant_meta, pc_mapping, plant_name=active_plant)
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
