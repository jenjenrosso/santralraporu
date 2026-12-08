import os, sys
try:
    from utils.lttb_downsampler import downsample_lttb
except ImportError:
    # If called directly
    sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
    from utils.lttb_downsampler import downsample_lttb

import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import os
from config.plant_registry import get_default_plant_id
from data_processor import normalize_wind_speed_iec, calculate_air_density
from domain.operational_limits import resolve_reference_density
import logging
logger = logging.getLogger(__name__)

from domain.tab_context import PerformanceTabContext
from services.performance_pipeline import filter_full_operation_slices


def render(**kwargs):
    ctx = PerformanceTabContext.from_kwargs(**kwargs)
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
    active_plant = ctx.active_plant
    turb_dev_map = ctx.turb_dev_map
    model_champions = ctx.model_champions
    model_turb_map = ctx.model_turb_map
    all_champions = ctx.all_champions
    period_hours = ctx.period_hours
    p_col = ctx.p_col
    w_col = ctx.w_col
    _mapping = ctx._mapping
    pc_mapping = ctx.pc_mapping
    pc_curves = ctx.pc_curves

    if 'pc_single_turb_sel' not in st.session_state or st.session_state['pc_single_turb_sel'] not in turbines:
        if turbines:
            st.session_state['pc_single_turb_sel'] = turbines[0]
            
    curr_turb = st.session_state.get('pc_single_turb_sel', turbines[0] if turbines else '')
    curr_idx = turbines.index(curr_turb) if curr_turb in turbines else 0

    def _step_pc_turb(step: int):
        target_idx = curr_idx + step
        if 0 <= target_idx < len(turbines):
            st.session_state['pc_single_turb_sel'] = turbines[target_idx]

    col_nav1, col_nav2, col_nav3 = st.columns([1.2, 4, 1.2])
    with col_nav1:
        st.markdown("<div style='margin-top: 28px;'></div>", unsafe_allow_html=True)
        st.button("◀ Önceki", width="stretch", key="pc_btn_prev_turb", disabled=(curr_idx <= 0), on_click=_step_pc_turb, args=(-1,))
    with col_nav3:
        st.markdown("<div style='margin-top: 28px;'></div>", unsafe_allow_html=True)
        st.button("Sonraki ▶", width="stretch", key="pc_btn_next_turb", disabled=(curr_idx >= len(turbines) - 1), on_click=_step_pc_turb, args=(1,))
    with col_nav2:
        selected_turbine = st.selectbox(
            f"İncelenecek Türbini Seçiniz ({curr_idx + 1} / {len(turbines)}):",
            turbines,
            key="pc_single_turb_sel"
        )

    df_filtered = df_scada_filtered[df_scada_filtered['Turbine'] == selected_turbine].copy() if df_scada_filtered is not None else pd.DataFrame()

    if 'deleted_points' in st.session_state and st.session_state['deleted_points']:
        df_filtered = df_filtered[~df_filtered.index.isin(st.session_state['deleted_points'])]
    if 'Data_Source' in df_filtered.columns:
        df_filtered = df_filtered[df_filtered['Data_Source'] == 'Orijinal']

    # Saf-normal filtresi (filo ızgarasıyla aynı kural): arızalı/kısıtlı dilimler
    # eğri + kayıp + scatter'dan çıkar.
    if 'Is_Pure_Normal' in df_filtered.columns:
        _pn0 = len(df_filtered)
        df_filtered = df_filtered[df_filtered['Is_Pure_Normal'] == True]
        _pn1 = len(df_filtered)
        if _pn0 != _pn1:
            st.caption(f"🛡️ Saf-normal filtre aktif: {(_pn0 - _pn1):,} arızalı/kısıtlı dilim elendi.")

    # Tam-çalışır filtresi yalnızca güvenilir Run sayacında uygulanır;
    # Gamesa/GE'de sıfır veya seyrek sayaç eğriyi boşaltmaz.
    _run_col_tekil = next((c for c in df_filtered.columns if any(k in str(c).lower() for k in ['hourcounters average run', 'run avg', 'run_hours'])), None)
    if _run_col_tekil:
        _rn0 = len(df_filtered)
        df_filtered = filter_full_operation_slices(df_filtered, _run_col_tekil, min_run_seconds=599.0)
        if len(df_filtered) != _rn0:
            st.caption(f"⏱️ Tam-çalışır filtresi aktif (run ≥ 599 sn): {(_rn0 - len(df_filtered)):,} dilim elendi.")

    # Sol menü YAT filtresi: açıkken talimat aralığındaki dilimler eğri + kayıp +
    # scatter'dan çıkar; kapalıyken YAT scatterleri de gösterilir.
    try:
        from data_processor import filter_curtailment_scada
        _yat_on = st.session_state.get('use_curtailment_filter', True)
        _yat_plant = st.session_state.get('selected_plant') or get_default_plant_id()
        if _yat_on and not df_filtered.empty:
            _n0 = len(df_filtered)
            df_filtered = filter_curtailment_scada(df_filtered, plant_name=_yat_plant)
            _n1 = len(df_filtered)
            if _n0 != _n1:
                st.caption(f"⚡ YAT filtresi aktif: {(_n0 - _n1):,} talimat dilimi grafikten çıkarıldı.")
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] render: %s", e)

    t_meta = plant_meta.get(selected_turbine, {})
    h_alt = float(t_meta.get('total_hub_altitude_m', 550.0))
    rho_ref = resolve_reference_density(t_meta)

    _temp_vals = pd.to_numeric(df_filtered[temp_col[0]], errors='coerce') if (temp_col and temp_col[0] in df_filtered.columns) else pd.Series(dtype=float)
    if use_density and len(_temp_vals) and _temp_vals.notna().any():
        turb_w_arr = normalize_wind_speed_iec(df_filtered[wind_col[0]].values, _temp_vals.fillna(_temp_vals.median()).values, hub_altitude_m=h_alt, rho_ref=rho_ref)
        turb_rho_arr = calculate_air_density(_temp_vals.fillna(_temp_vals.median()).values, hub_altitude_m=h_alt)
        turb_avg_rho = float(np.nanmean(turb_rho_arr))
        st.caption(f"⚡ **IEC 61400-12-1 Düzeltmesi Aktif:** `{selected_turbine}` (Toplam Rakım: **{h_alt:.0f} m**) için dönem ortalama hava yoğunluğu: **{turb_avg_rho:.3f} kg/m³**")
    else:
        if use_density:
            st.caption("⚠️ **Yoğunluk düzeltmesi uygulanamadı** (sıcaklık verisi yok) — ham rüzgar kullanılıyor.")
        turb_w_arr = df_filtered[wind_col[0]].values if wind_col and wind_col[0] in df_filtered.columns else np.array([])
        turb_rho_arr = None

    df_emp_calc = df_filtered.copy()
    df_emp_calc['Wind_Plot'] = turb_w_arr
    df_emp_calc['Wind_Bin'] = np.round(df_emp_calc['Wind_Plot'] * 2) / 2
    df_running = df_emp_calc[df_emp_calc[power_col[0]] > 0.0] if power_col and power_col[0] in df_emp_calc.columns else pd.DataFrame()
    _run_col = next((c for c in df_running.columns if any(k in str(c).lower() for k in ['hourcounters average run', 'run avg', 'run_hours'])), None)
    if _run_col is not None and not df_running.empty:
        df_running = filter_full_operation_slices(df_running, _run_col, min_run_seconds=599.0)

    if df_running.empty:
        emp_curve = pd.DataFrame({'Wind_Bin': [], power_col[0]: []})
    else:
        _grp = df_running.groupby('Wind_Bin')[power_col[0]].agg(['mean', 'count']).reset_index()
        if 'mean' in _grp.columns:
            # Bin eşiği 10 nokta: 3 noktalı ince kuyruklar çizgiye girmiyor.
            emp_curve = _grp[_grp['count'] >= 10].rename(columns={'mean': power_col[0]}).drop(columns=['count']).sort_values(by='Wind_Bin').reset_index(drop=True)
        else:
            emp_curve = pd.DataFrame({'Wind_Bin': [], power_col[0]: []})

    has_theo = False
    m_pc = 'Teorik'
    if 'pc_mapping' in st.session_state and 'pc_curves' in st.session_state:
        m_pc = st.session_state['pc_mapping'].get(selected_turbine, 'Teorik')
        if m_pc and m_pc in st.session_state['pc_curves']:
            d_pc = st.session_state['pc_curves'][m_pc].copy()
            has_theo = True

    if has_theo and not emp_curve.empty:
        emp_curve['Theo_Power'] = np.interp(emp_curve['Wind_Bin'], d_pc[d_pc.columns[0]], d_pc[d_pc.columns[1]])
    else:
        emp_curve['Theo_Power'] = np.nan

    fig = go.Figure()
    scatter_name = 'SCADA (IEC Normalize)' if use_density else 'SCADA (10dk)'

    # GLOBAL SCATTER TOGGLE CHECK (Sol Menü Kontrolü - Default: Kapalı)
    show_global_scatter = st.session_state.get('show_scatter_plots', False)
    if show_global_scatter:
        df_scatter_plot = df_emp_calc[df_emp_calc[power_col[0]] > 0.0] if power_col and power_col[0] in df_emp_calc.columns else pd.DataFrame()
        # Bu sayfaya özel: scatter nokta limiti kaldırıldı (LTTB seyreltme yok),
        # tüm noktalar çizilir. Diğer sayfalardaki limitler aynen duruyor.
        t_col_name = time_col[0] if isinstance(time_col, (list, tuple)) else time_col
        if t_col_name and t_col_name in df_scatter_plot.columns:
            time_series = pd.to_datetime(df_scatter_plot[t_col_name], errors='coerce').dt.strftime('%d.%m.%Y %H:%M').fillna(df_scatter_plot[t_col_name].astype(str))
        else:
            time_series = df_scatter_plot.index.astype(str)

        # Aktif Power Set Point / Limit Sütununu Tespit Etme
        sp_col = None
        for col in df_scatter_plot.columns:
            cl = str(col).lower().strip()
            if any(k in cl for k in ['activepowerlimit', 'active power limit', 'power limit', 'power_limit', 'active power setpoint', 'power setpoint', 'setpoint', 'set_point']):
                sp_col = col
                break

        if sp_col and sp_col in df_scatter_plot.columns:
            sp_series = pd.to_numeric(df_scatter_plot[sp_col], errors='coerce').map(lambda v: f"{v:,.1f} kW" if pd.notna(v) else "-")
        else:
            sp_series = pd.Series(["-"] * len(df_scatter_plot), index=df_scatter_plot.index)

        # Derate kodu tespiti (RCA ile aynı kural: state not in [0,18] & time>10)
        dr_state_col = next((c for c in df_scatter_plot.columns
                             if any(k in str(c).lower() for k in ['internalderatestate', 'deratestate'])
                             and 'time' not in str(c).lower()), None)
        dr_time_col = next((c for c in df_scatter_plot.columns
                            if any(k in str(c).lower() for k in ['internalderatetime', 'deratetime'])), None)
        if dr_state_col and dr_time_col:
            _dr_s = pd.to_numeric(df_scatter_plot[dr_state_col], errors='coerce').fillna(0.0)
            _dr_t = pd.to_numeric(df_scatter_plot[dr_time_col], errors='coerce').fillna(0.0)
            dr_mask = ((_dr_t > 10.0) & (~_dr_s.isin([0.0, 18.0]))).values
            dr_txt = pd.Series([
                f"Derate kodu: {int(s)} / {t:.0f} sn" if m else "Derate yok"
                for s, t, m in zip(_dr_s.values, _dr_t.values, dr_mask)
            ], index=df_scatter_plot.index)
        else:
            dr_mask = np.zeros(len(df_scatter_plot), dtype=bool)
            dr_txt = pd.Series(["Derate bilgisi yok"] * len(df_scatter_plot), index=df_scatter_plot.index)

        custom_data_arr = np.column_stack((df_scatter_plot.index, time_series, sp_series, dr_txt.values)) if not df_scatter_plot.empty else np.empty((0, 4))
        # Yoğunluk: aynı hücredeki nokta sayısına göre boyut + baloncuk bilgisi.
        _dens_cnt = np.ones(len(df_scatter_plot), dtype=float)
        if not df_scatter_plot.empty:
            try:
                _wx = pd.to_numeric(df_scatter_plot['Wind_Plot'], errors='coerce').round(1).fillna(-999.0)
                _wy = (pd.to_numeric(df_scatter_plot[power_col[0]], errors='coerce') / 25.0).round() * 25.0
                _wy = _wy.fillna(-999.0)
                _cell = _wx.astype(str) + '|' + _wy.astype(str)
                _cc = _cell.map(_cell.value_counts())
                _dens_cnt = pd.to_numeric(_cc, errors='coerce').fillna(1.0).values
            except Exception as e:
                logger.debug("sessiz gecildi [Exception/gec] render: %s", e)
        _dens_size = np.minimum(20.0, 4.0 + 1.5 * np.sqrt(_dens_cnt))
        custom_data_arr = np.column_stack((custom_data_arr, _dens_cnt)) if len(custom_data_arr) else np.empty((0, 5))
        _hover_base = ("📅 <b>Tarih/Saat:</b> %{customdata[1]}<br>🌬️ <b>Rüzgar Hızı:</b> %{x:.2f} m/s"
                       "<br>⚡ <b>Aktif Güç:</b> %{y:,.1f} kW<br>🎯 <b>Aktif Power Set Point:</b> %{customdata[2]}"
                       "<br>🔧 <b>Derate:</b> %{customdata[3]}<br>🔵 <b>Bu konumda:</b> %{customdata[4]:,.0f} nokta<extra>SCADA</extra>")
        _norm_idx = np.where(~dr_mask)[0]
        _dr_idx = np.where(dr_mask)[0]
        # Beklenenden düşük üretim (derate kodu yokken): teorik eğrinin %90 altı.
        _low_mask = np.zeros(len(df_scatter_plot), dtype=bool)
        try:
            _pc_map_sc = st.session_state.get('pc_mapping', {})
            _pc_curves_sc = st.session_state.get('pc_curves', {})
            _pc_name_sc = (_pc_map_sc.get(selected_turbine) if isinstance(_pc_map_sc, dict) else None)
            if _pc_name_sc and isinstance(_pc_curves_sc, dict) and _pc_name_sc in _pc_curves_sc:
                _dpc = _pc_curves_sc[_pc_name_sc]
                _exp_pt = np.interp(df_scatter_plot['Wind_Plot'].values,
                                    _dpc[_dpc.columns[0]].values, _dpc[_dpc.columns[1]].values,
                                    left=0, right=0)
                _act_pt = pd.to_numeric(df_scatter_plot[power_col[0]], errors='coerce').fillna(0.0).values
                _low_mask = (_act_pt < 0.9 * _exp_pt) & (_act_pt > 0) & (~dr_mask)
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] render: %s", e)
        _low_idx = np.where(_low_mask)[0]
        _norm_idx = np.where(~dr_mask & ~_low_mask)[0]
        # Tarayıcı koruması: derate + düşük noktaların TAMAMI çizilir (nadir ve
        # teşhis için kritik); kalabalık normal sınıf 2.000 noktayla sınırlandırılır.
        _SCAT_CAP = 2000
        if len(_norm_idx) > _SCAT_CAP:
            _step_n = max(1, len(_norm_idx) // _SCAT_CAP)
            _norm_idx = np.sort(_norm_idx[::_step_n])
            st.caption(f"ℹ️ Normal noktalar grafikte {len(_norm_idx):,} adet örnekle gösteriliyor (derate + düşük noktaların tamamı çizili).")
        if len(_dr_idx) > _SCAT_CAP:
            _step_d = max(1, len(_dr_idx) // _SCAT_CAP)
            _dr_idx = np.sort(_dr_idx[::_step_d])
        if len(_low_idx) > _SCAT_CAP:
            _step_l = max(1, len(_low_idx) // _SCAT_CAP)
            _low_idx = np.sort(_low_idx[::_step_l])
        fig.add_trace(go.Scattergl(
            x=df_scatter_plot['Wind_Plot'].values[_norm_idx],
            y=df_scatter_plot[power_col[0]].values[_norm_idx],
            mode='markers',
            name=scatter_name,
            marker=dict(color='rgba(135, 206, 250, 0.45)', size=4),
            customdata=custom_data_arr[_norm_idx] if len(custom_data_arr) else custom_data_arr,
            hovertemplate=_hover_base
        ))
        if len(_dr_idx):
            fig.add_trace(go.Scattergl(
                x=df_scatter_plot['Wind_Plot'].values[_dr_idx],
                y=df_scatter_plot[power_col[0]].values[_dr_idx],
                mode='markers',
                name='Derate/Kısıtlı Nokta',
                marker=dict(color='#1D4ED8', size=5),
                customdata=custom_data_arr[_dr_idx] if len(custom_data_arr) else custom_data_arr,
                hovertemplate=_hover_base
            ))
        if len(_low_idx):
            fig.add_trace(go.Scattergl(
                x=df_scatter_plot['Wind_Plot'].values[_low_idx],
                y=df_scatter_plot[power_col[0]].values[_low_idx],
                mode='markers',
                name='Düşük Üretim (deratesiz)',
                marker=dict(color='#EF4444', size=5),
                customdata=custom_data_arr[_low_idx] if len(custom_data_arr) else custom_data_arr,
                hovertemplate=_hover_base
            ))

    if has_theo and not emp_curve.empty:
        emp_curve['Sapma_kW'] = emp_curve[power_col[0]] - emp_curve['Theo_Power']
        fig.add_trace(go.Scatter(
            x=emp_curve['Wind_Bin'],
            y=emp_curve[power_col[0]],
            mode='lines',
            name='Gerçekleşen Eğri',
            line=dict(color='#F47B20', width=4),
            customdata=np.stack((emp_curve['Theo_Power'], emp_curve['Sapma_kW']), axis=-1),
            hovertemplate="Gerçekleşen: %{y:.2f} kW<br>Sapma: %{customdata[1]:.1f} kW<extra>Gerçekleşen</extra>"
        ))

        d_pc_interp_actual = np.interp(d_pc[d_pc.columns[0]], emp_curve['Wind_Bin'], emp_curve[power_col[0]], left=0, right=(emp_curve[power_col[0]].iloc[-1] if not emp_curve.empty else 0))
        d_pc_sapma = d_pc_interp_actual - d_pc[d_pc.columns[1]]

        fig.add_trace(go.Scatter(
            x=d_pc[d_pc.columns[0]],
            y=d_pc[d_pc.columns[1]],
            mode='lines',
            name=f'Teorik ({m_pc})',
            line=dict(color='#e11d48', width=3, dash='dash'),
            customdata=np.stack((d_pc_interp_actual, d_pc_sapma), axis=-1),
            hovertemplate=f"%{{y:.2f}} kW<extra>{m_pc}</extra>"
        ))
    else:
        fig.add_trace(go.Scatter(
            x=emp_curve['Wind_Bin'],
            y=emp_curve[power_col[0]],
            mode='lines',
            name='Gerçekleşen Eğri',
            line=dict(color='#F47B20', width=4),
            hovertemplate="<b>Rüzgar Hızı:</b> %{x:.2f} m/s<br><b>Gerçekleşen Güç:</b> %{y:.2f} kW<extra>Gerçekleşen</extra>"
        ))

    fig.update_layout(
        height=600,
        xaxis=dict(title='Rüzgar Hızı (m/s)', showgrid=True),
        yaxis=dict(title='Aktif Güç (kW)', showgrid=True),
        hovermode='closest'
    )

    event = st.plotly_chart(fig, width="stretch", on_select='rerun')

    def _drop_selected_points(points):
        for p in points:
            idx = p['customdata'][0] if isinstance(p['customdata'], list) else p['customdata']
            st.session_state['deleted_points'].add(int(idx))

    def _reset_deleted_points():
        st.session_state['deleted_points'] = set()

    col_pt1, col_pt2 = st.columns([1, 1])
    with col_pt1:
        if event and 'selection' in event and event['selection']['points']:
            st.write(f"Seçilen nokta sayısı: {len(event['selection']['points'])}")
            st.button("✂️ Seçili Noktaları Eğri Hesabından Çıkar", key="pc_drop_pts_btn", on_click=_drop_selected_points, args=(event['selection']['points'],))
    with col_pt2:
        if 'deleted_points' in st.session_state and st.session_state['deleted_points']:
            st.button("🔄 Tüm Silinenleri Geri Al", key="pc_reset_pts_btn", on_click=_reset_deleted_points)

    st.markdown("<br>", unsafe_allow_html=True)
    with st.expander(f"📧 '{selected_turbine}' İçin Temizlenmiş Veriyle Anomali Bildirimi Gönder", expanded=False):
        if not st.toggle("✉️ E-Posta Bildirim Taslağını ve Grafiğini Hazırla", value=False, key="pc_prepare_email_toggle"):
            st.caption("ℹ️ Sayfa ve türbin geçiş hızını korumak için e-posta grafiği ve Outlook taslağı yalnızca bu anahtar açıldığında hazırlanır.")
        else:
            import matplotlib
            matplotlib.use('Agg')
            import matplotlib.pyplot as plt
            df_filtered_run = df_filtered[df_filtered[power_col[0]] > 0.0] if power_col and power_col[0] in df_filtered.columns else pd.DataFrame()
            actual_pow_s = df_filtered_run[power_col[0]] if power_col and power_col[0] in df_filtered_run.columns else pd.Series(dtype=float)
            t_actual_mwh = float(actual_pow_s.sum() * (10.0 / 60.0) / 1000.0)
            t_expected_mwh = 0.0
            exp_kw = None

            if has_theo and not df_filtered_run.empty:
                d_pc_calc = st.session_state['pc_curves'][m_pc]
                pc_w_v = d_pc_calc[d_pc_calc.columns[0]].values
                pc_p_v = d_pc_calc[d_pc_calc.columns[1]].values
                # Grafikle aynı fizik: yoğunluk açıksa normalize rüzgarla hesapla.
                if use_density and temp_col and temp_col[0] in df_filtered_run.columns:
                    _t_run = pd.to_numeric(df_filtered_run[temp_col[0]], errors='coerce')
                    _w_run_raw = pd.to_numeric(df_filtered_run[wind_col[0]], errors='coerce')
                    _w_run = normalize_wind_speed_iec(_w_run_raw.fillna(0.0).values,
                                                      _t_run.fillna(_t_run.median()).values,
                                                      hub_altitude_m=h_alt, rho_ref=rho_ref)
                else:
                    _w_run = df_filtered_run[wind_col[0]].values
                # Modele duyarlı kuyruk: cut-in altı ve cut-out üstü 0 (duran türbin);
                # tablo bitimiyle cut-out arası nominal plato uzatılır (keyfi sıfır yok).
                from domain.operational_limits import get_turbine_operational_limits
                _t_lim = get_turbine_operational_limits(t_meta.get('model', selected_turbine))
                _cut_in = float(getattr(_t_lim, 'cut_in_speed_m_s', 3.0) or 3.0)
                _cut_out = float(getattr(_t_lim, 'cut_out_speed_m_s', 25.0) or 25.0)
                _rated = float(np.nanmax(pc_p_v)) if len(pc_p_v) else 0.0
                exp_kw = np.interp(_w_run, pc_w_v, pc_p_v, left=0.0, right=_rated)
                exp_kw = np.where((_w_run >= _cut_in) & (_w_run <= _cut_out), exp_kw, 0.0)
                t_expected_mwh = float(np.nansum(exp_kw) * (10.0 / 60.0) / 1000.0)
            else:
                t_expected_mwh = t_actual_mwh

            t_loss_mwh = max(0.0, t_expected_mwh - t_actual_mwh)
            # Kırpılmış kayıp dilim bazlıdır: sum(max(0, exp - act)) — net fark
            # fazla üretimi eksikten düşürmez.
            try:
                _act_arr = pd.to_numeric(actual_pow_s, errors='coerce').fillna(0.0).to_numpy(dtype=float)
                _exp_arr = np.asarray(exp_kw, dtype=float) if exp_kw is not None else np.array([])
                if _exp_arr.size == _act_arr.size and _act_arr.size:
                    t_loss_mwh = float(np.nansum(np.maximum(0.0, _exp_arr - _act_arr)) * (10.0 / 60.0) / 1000.0)
            except Exception:
                pass
            t_dev_pct = (t_loss_mwh / t_expected_mwh * 100.0) if t_expected_mwh > 0 else 0.0
            # İşaretli net sapma: fazla üretim eksikten düşer (muhasebe bakışı).
            t_net_pct = ((t_expected_mwh - t_actual_mwh) / t_expected_mwh * 100.0) if t_expected_mwh > 0 else 0.0

            col_dev1, col_dev2 = st.columns(2)
            with col_dev1:
                st.metric("Kayıp (kırpılmış)", f"%{t_dev_pct:.1f}", f"{t_loss_mwh:,.1f} MWh")
            with col_dev2:
                st.metric("Net Sapma (işaretli)", f"%{t_net_pct:+.1f}",
                          "Fazla üretim eksikten düşer" if t_net_pct < t_dev_pct else None)

            st.caption("ℹ️ Sunucu modunda otomatik e-posta gönderimi devre dışıdır; güç eğrisi raporunu PDF olarak indirebilirsiniz.")
