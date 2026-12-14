"""
Filo Güç Eğrisi (P-v) & Cp Verim Izgarası
"""
import streamlit as st
import pandas as pd
import numpy as np
from loaders.column_resolver import resolve_run_counter_col
import plotly.graph_objects as go
from data_processor import calculate_air_density, normalize_wind_speed_iec
from domain.operational_limits import resolve_reference_density
from loaders.metadata_loader import resolve_turbine_meta
from config.plant_registry import get_default_plant_id


def render_power_grid(
    df_scada_filtered: pd.DataFrame,
    turbines: list,
    w_col: str,
    p_col: str,
    temp_col: list,
    _mapping: dict,
    _curves: dict,
    plant_meta: dict,
    turb_dev_map: dict,
    turb_knee_dev_map: dict,
    get_sorted_turbines_fn,
    turb_net_map: dict = None,
    use_density: bool = None,
    removed_abnormal_rows: int = 0,
    already_cleaned: bool = False,
):
    _plant_grid = st.session_state.get('selected_plant') or get_default_plant_id()
    _first_t = turbines[0] if turbines else "WTG01"
    _last_t = turbines[-1] if turbines else "WTG"
    _code_sort_label = f"🔢 Türbin Koduna Göre ({_first_t} → {_last_t})"

    col_c1, col_c2, col_c3, col_c4 = st.columns([1.3, 1.3, 1.6, 1.8])
    with col_c1:
        grid_metric_mode = st.radio(
            "📊 Analiz Türü Seçimi:",
            ["⚡ Aktif Güç (kW) vs Rüzgar", "🌀 Cp (Aerodinamik Güç Katsayısı) vs Rüzgar"],
            index=0,
            key="grid_pc_metric_toggle"
        )
    with col_c2:
        sort_pc_grid = st.selectbox(
            "🔀 Sıralama Ölçütü:",
            [
                _code_sort_label,
                "🎯 En İyi Performanstan (Düşük Sapma → Yüksek)",
                "⚠️ En Yüksek Sapmadan (Anomali Öncelikli)"
            ],
            key=f"sort_pc_grid_sel_{_plant_grid}"
        )
    with col_c3:
        sel_pc_turbs = st.multiselect(
            "Görüntülenecek Türbinler:",
            options=turbines,
            default=turbines,
            key=f"sel_pc_turbines_multi_{_plant_grid}"
        )
    with col_c4:
        wind_speed_range = st.slider(
            "🌪️ Rüzgar Hızı Aralığı (m/s):",
            min_value=0.0,
            max_value=25.0,
            value=(3.0, 25.0),
            step=0.5,
            key="grid_wind_range_slider",
            help="Güç eğrisi ve verim ızgaralarında analize dahil edilecek rüzgar hızı aralığı."
        )

    # Birleşik çizim şartları (tek merkezli pipeline ile aynı): YAT + saf-normal.
    # run ≥ 599 ve p > 0 aşağıda türbin döngüsünde uygulanır.
    # Snapshot'tan gelen veri (`already_cleaned=True`) zaten YAT + saf-normal
    # (+şüpheli kısıntı) temizlidir; yeniden filtreleme yalnızca ek tarama
    # maliyetidir ve idempotent olduğu için atlanır.
    from services.performance_pipeline import resolve_session_flags, apply_pure_normal_filter, filter_full_operation_slices
    _s_dens, _s_curt, _s_pure = resolve_session_flags()
    _grid_base = df_scada_filtered
    _tcol_grid = next((c for c in _grid_base.columns if pd.api.types.is_datetime64_any_dtype(_grid_base[c])), None)
    _plant_grid = st.session_state.get('selected_plant') or get_default_plant_id()
    if not already_cleaned and _s_curt and _tcol_grid is not None and not _grid_base.empty:
        from data_processor import filter_curtailment_scada as _fcs_grid
        _n0 = len(_grid_base)
        _grid_base = _fcs_grid(_grid_base, time_col=_tcol_grid, plant_name=_plant_grid)
        if _n0 != len(_grid_base):
            st.caption(f"⚡ YAT filtresi aktif: {(_n0 - len(_grid_base)):,} talimat dilimi ızgaradan çıkarıldı.")
    if not already_cleaned:
        _grid_base, _extra_removed = apply_pure_normal_filter(_grid_base, enabled=_s_pure)
    else:
        _extra_removed = 0
    _total_pure_removed = int(removed_abnormal_rows or 0) + int(_extra_removed or 0)
    if _total_pure_removed > 0:
        st.caption(f"🛡️ Saf-normal filtre aktif: {_total_pure_removed:,} arızalı/kısıtlı dilim elendi.")
    df_scada_filtered = _grid_base
    _use_dens_grid = bool(_s_dens if use_density is None else use_density)

    ordered_pc_turbs = get_sorted_turbines_fn(sel_pc_turbs, sort_pc_grid)

    # Tek geciste on-filtreleme + turbin bazli indeksleme (34x tam tablo tarama ve .copy() kaldirildi)
    _tmp_g = temp_col[0] if (temp_col and temp_col[0] in df_scada_filtered.columns) else None
    _run_col_filo = resolve_run_counter_col(df_scada_filtered.columns)
    _need_cols = ['Turbine', w_col, p_col]
    if _tmp_g and _tmp_g not in _need_cols:
        _need_cols.append(_tmp_g)
    if _run_col_filo and _run_col_filo not in _need_cols:
        _need_cols.append(_run_col_filo)
    _df_slim = df_scada_filtered[_need_cols]
    # Gamesa/GE'de sıfır veya seyrek Run sayacı bütün eğriyi yok etmesin;
    # tam-çalışır şartı yalnızca güvenilir sayacı olan türbinlere uygulanır.
    _df_slim = filter_full_operation_slices(_df_slim, _run_col_filo, min_run_seconds=599.0)
    _mask_run = (_df_slim[p_col] > 0.0)
    _turb_groups = {k: v for k, v in _df_slim[_mask_run].groupby('Turbine', sort=False)}

    st.caption(
        "🎨 **Rozet Renkleri (Net Sapma — `Fiili − Teorik`):** 🟢 ≥ %-2.0 (İyi / Kazanç) · 🟡 %-2.0 ile %-5.0 arası (İzle) · 🔴 < %-5.0 (Kritik)  |  "
        "**`+` (artı)** = Teoriğin **üzerinde** üretim (kazanç), **`−` (eksi)** = Teoriğin **altında** üretim (kayıp)."
    )
    st.markdown("<div style='margin-top: 6px;'></div>", unsafe_allow_html=True)
    cols_grid = st.columns(3)

    for idx, t_name in enumerate(ordered_pc_turbs):
        with cols_grid[idx % 3]:
            df_t = _turb_groups.get(t_name)
            t_model = _mapping.get(t_name, "PC")
            dev_val = turb_dev_map.get(t_name, 0.0)
            net_val = (turb_net_map or {}).get(t_name, None)

            # Net Sapma (Fiili - Teorik): + kazanç, - kayıp
            _net_disp = -float(net_val) if net_val is not None else -float(dev_val)
            # Badge Rengi (Net Sapmaya göre: ≥ -%2.0 İyi, -%5.0..-2.0 İzle, < -%5.0 Kritik)
            if _net_disp >= -2.0:
                b_clr, b_bg = "#16a34a", "#f0fdf4"
            elif _net_disp >= -5.0:
                b_clr, b_bg = "#d97706", "#fef3c7"
            else:
                b_clr, b_bg = "#dc2626", "#fee2e2"

            fig_sub = go.Figure()

            if df_t is None or df_t.empty:
                emp_curve = pd.DataFrame({'Wind_Bin': [], p_col: []})
            else:
                _t_meta_g = resolve_turbine_meta(plant_meta, t_name)
                _h_alt_g = float(_t_meta_g.get('total_hub_altitude_m', 550.0))
                _rho_ref_g = resolve_reference_density(_t_meta_g)
                _wraw_g = pd.to_numeric(df_t[w_col], errors='coerce').to_numpy(dtype=float)
                if _use_dens_grid and _tmp_g is not None and _wraw_g.size:
                    _tv_g = pd.to_numeric(df_t[_tmp_g], errors='coerce')
                    if _tv_g.notna().any():
                        _wplot_g = normalize_wind_speed_iec(_wraw_g, _tv_g.fillna(_tv_g.median()).to_numpy(dtype=float), hub_altitude_m=_h_alt_g, rho_ref=_rho_ref_g)
                    else:
                        _wplot_g = _wraw_g
                else:
                    _wplot_g = _wraw_g
                _wbin = np.round(_wplot_g * 2.0) / 2.0
                _in_rng = (_wbin >= wind_speed_range[0]) & (_wbin <= wind_speed_range[1])
                if not _in_rng.any():
                    emp_curve = pd.DataFrame({'Wind_Bin': [], p_col: []})
                else:
                    _p_vals = df_t[p_col].to_numpy()[_in_rng]
                    _grp_filo = pd.DataFrame({'Wind_Bin': _wbin[_in_rng], p_col: _p_vals}).groupby('Wind_Bin', sort=True)[p_col].agg(['mean', 'count']).reset_index()
                    emp_curve = _grp_filo[_grp_filo['count'] >= 10].rename(columns={'mean': p_col}).drop(columns=['count']).reset_index(drop=True)
            
            has_theo = False
            if t_model in _curves:
                d_pc = _curves[t_model]
                has_theo = True
                emp_curve['Theo_Power'] = np.interp(emp_curve['Wind_Bin'], d_pc[d_pc.columns[0]], d_pc[d_pc.columns[1]])
            
            if "Aktif Güç" in grid_metric_mode:
                # 1. SCADA Gerçekleşen Ortalama Eğrisi
                fig_sub.add_trace(go.Scatter(
                    x=emp_curve['Wind_Bin'], y=emp_curve[p_col],
                    mode='lines', name='Gerçekleşen',
                    line=dict(color='#F47B20', width=3),
                    hovertemplate="%{x:.1f} m/s: <b>%{y:.0f} kW</b>"
                ))
                # 2. Teorik Katalog
                if has_theo:
                    fig_sub.add_trace(go.Scatter(
                        x=d_pc[d_pc.columns[0]], y=d_pc[d_pc.columns[1]],
                        mode='lines', name=f'Teorik ({t_model})',
                        line=dict(color='#dc2626', width=2, dash='dot'),
                        hovertemplate="%{x:.1f} m/s: <b>%{y:.0f} kW</b>"
                    ))
                y_title = "Güç (kW)"
                _emp_max = float(pd.to_numeric(emp_curve[p_col], errors='coerce').max()) if not emp_curve.empty else 0.0
                _theo_max = float(pd.to_numeric(d_pc[d_pc.columns[1]], errors='coerce').max()) if has_theo else 0.0
                _rated_g = float(resolve_turbine_meta(plant_meta, t_name).get('capacity_kw') or 0.0)
                _peak_kw = max(_emp_max if np.isfinite(_emp_max) else 0.0, _theo_max if np.isfinite(_theo_max) else 0.0, _rated_g, 1000.0)
                _y_top = float(np.ceil((_peak_kw * 1.12) / 200.0) * 200.0)
                y_range = [0, _y_top]
            else:
                # Cp (Güç Katsayısı) Hesabı - Model Bazlı Rotor Çapı & Süpürme Alanı
                t_meta = resolve_turbine_meta(plant_meta, t_name)
                t_mod_str = str(t_meta.get('model', _mapping.get(t_name, ''))).upper()
                _meta_d = float(t_meta.get('rotor_diameter_m') or 0.0)
                if _meta_d > 0.0:
                    rotor_d = _meta_d
                elif '112' in t_mod_str or 'PC1' in str(_mapping.get(t_name, '')):
                    rotor_d = 112.0
                elif '108' in t_mod_str:
                    rotor_d = 108.0
                elif '163' in t_mod_str:
                    rotor_d = 163.0
                elif '158' in t_mod_str:
                    rotor_d = 158.0
                elif '117' in t_mod_str:
                    rotor_d = 117.0
                elif '90' in t_mod_str or any(k in str(_mapping.get(t_name, '')) for k in ['PC21', 'PC22', 'PC23', 'PC18']):
                    rotor_d = 90.0
                else:
                    rotor_d = 90.0
                    
                area_m2 = np.pi * ((rotor_d / 2.0) ** 2)
                
                h_alt = float(t_meta.get('total_hub_altitude_m', 550.0))
                if df_t is not None and not df_t.empty and temp_col and temp_col[0] in df_t.columns:
                    _t_mean_cp = pd.to_numeric(df_t[temp_col[0]], errors='coerce').mean()
                    rho_calc = float(calculate_air_density(_t_mean_cp, hub_altitude_m=h_alt)) if pd.notna(_t_mean_cp) else float(calculate_air_density(15.0, hub_altitude_m=h_alt))
                else:
                    rho_calc = float(calculate_air_density(15.0, hub_altitude_m=h_alt))
                if not np.isfinite(rho_calc) or rho_calc <= 0:
                    rho_calc = 1.225
                
                # Cp = P_watt / (0.5 * rho * A * v^3)
                v_arr = emp_curve['Wind_Bin'].values
                p_watts = emp_curve[p_col].values * 1000.0
                v_cube = np.maximum(v_arr ** 3, 0.001)
                denom = 0.5 * rho_calc * area_m2 * v_cube
                
                emp_cp = np.where((v_arr >= 3.5) & (denom > 0), p_watts / denom, 0.0)
                emp_cp = np.maximum(0.0, emp_cp)
                betz_violation = np.any(emp_cp > 0.5926)
                
                # 1. SCADA Gerçekleşen Cp
                trace_name = 'Gerçekleşen Cp ⚠️ (Betz Aşımı)' if betz_violation else 'Gerçekleşen Cp'
                fig_sub.add_trace(go.Scatter(
                    x=v_arr, y=emp_cp,
                    mode='lines', name=trace_name,
                    line=dict(color='#dc2626' if betz_violation else '#007BC0', width=3),
                    hovertemplate="%{x:.1f} m/s: <b>Cp = %{y:.3f}</b>"
                ))
                
                # 2. Teorik Katalog Cp Eğrisi
                if has_theo:
                    v_th = d_pc[d_pc.columns[0]].values
                    p_th_w = d_pc[d_pc.columns[1]].values * 1000.0
                    v_th_cube = np.maximum(v_th ** 3, 0.001)
                    denom_th = 0.5 * rho_calc * area_m2 * v_th_cube
                    theo_cp = np.where((v_th >= 3.5) & (denom_th > 0), p_th_w / denom_th, 0.0)
                    theo_cp = np.maximum(0.0, theo_cp)
                    
                    fig_sub.add_trace(go.Scatter(
                        x=v_th, y=theo_cp,
                        mode='lines', name=f'Teorik Cp ({t_model})',
                        line=dict(color='#dc2626', width=2, dash='dot'),
                        hovertemplate="%{x:.1f} m/s: <b>Teorik Cp = %{y:.3f}</b>"
                    ))
                    
                # Betz Limiti Çizgisi (16/27 ~ 0.593)
                fig_sub.add_hline(y=0.593, line_dash="dash", line_color="#ef4444", annotation_text="Betz Limiti (0.593)", annotation_position="top right")
                y_title = "Cp Verim Katsayısı"
                max_observed = max(0.65, float(np.nanmax(emp_cp)) * 1.05) if len(emp_cp) > 0 else 0.65
                y_range = [0, max_observed]

            _net_str = "%0.0" if round(_net_disp, 1) == 0.0 else f"%{_net_disp:+.1f}"
            _badge_txt = f"<b>Net Sapma: {_net_str}</b>"

            fig_sub.update_layout(
                title=dict(
                    text=f"<b>{t_name}</b> <span style='font-size:11px;color:#64748b;'>({t_model})</span>",
                    x=0.05, y=0.96
                ),
                annotations=[
                    dict(
                        x=0.98, y=0.06, xref="paper", yref="paper",
                        xanchor="right", yanchor="bottom",
                        text=_badge_txt,
                        showarrow=False,
                        font=dict(color=b_clr, size=10.5),
                        bgcolor=b_bg, bordercolor=b_clr, borderwidth=1, borderpad=4
                    )
                ],
                height=300,
                margin=dict(l=50, r=25, t=45, b=38),
                showlegend=True,
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1.0, font=dict(size=9.5)),
                xaxis=dict(showgrid=True, autorange=True, title="Rüzgar (m/s)"),
                yaxis=dict(showgrid=True, title=y_title, range=y_range),
                hovermode="x unified"
            )
            
            st.plotly_chart(fig_sub, width="stretch")
            
            if st.button(f"🔍 {t_name} Power Curve Detayına Git ➔", key=f"btn_nav_pc_grid_{t_name}", width="stretch"):
                st.session_state['nav_page_target'] = "📈 Performans ve Güç Eğrisi"
                st.session_state['perf_tab_target'] = "🔲 Power Curve Analizi"
                st.session_state['_pending_unified_pc_view_sel'] = "📈 Tekil Power Curve Analizi"
                st.session_state['pc_single_turb_sel'] = t_name
                st.rerun()
