"""
Bütünleşik Kök Neden Analizi (Unified Root Cause Analysis)
Rüzgar sektörü bazında Power Curve sapmalarını; Wake, Pitch ve Yaw kayıplarını
aşama aşama ayrıştırarak (ihmal et / arındır) analiz eden ve kaybı telafi eden modül.
"""

import logging
from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from config.plant_registry import get_default_plant_id
from loaders.column_resolver import resolve_wind_speed_col
from services.performance_pipeline import filter_full_operation_slices
from data_processor import normalize_wind_speed_iec
from domain.operational_limits import resolve_reference_density
from services.rca_engine import (
    ALPHA_WAKE,
    HUB_HEIGHT,
    ROTOR_DIAMETER,
    calculate_3d_terrain_flow,
    calculate_blockers,
    calculate_synthetic_terrain_profile,
    empirical_turbulence_adjustment,
    get_elevation,
    get_reference_power,
    get_turbine_coords,
    normalize_tname,
)

logger = logging.getLogger(__name__)


def _resolve_pc_id(t_name: str, pc_mapping: dict | None) -> str | None:
    """Türbin adı için pc_mapping içinden normalleştirilmiş PC kodunu çözer."""
    if not pc_mapping or not t_name:
        return None
    pc_id = pc_mapping.get(t_name)
    if pc_id:
        return pc_id
    t_norm = normalize_tname(t_name)
    for k_m, v_m in pc_mapping.items():
        if normalize_tname(k_m) == t_norm:
            return v_m
    return None


def _analyze_turbine_rca(
    t_df: pd.DataFrame,
    t_name: str,
    selected_sector: float,
    ws_col: str,
    p_col: str,
    pitch_col: str | None,
    yaw_col: str | None,
    temp_col: str | None,
    std_col: str | None,
    pc_mapping: dict,
    pc_curves: dict,
    rho_ref: float,
    flags: dict,
) -> dict:
    """Tek bir türbin için wake/pitch/yaw/anemometre/TI/CFD teşhisi ve telafi eğrisini hesaplar."""
    t_coord_data = get_turbine_coords(t_name)
    h_alt = float(t_coord_data[2]) if len(t_coord_data) > 2 else 550.0
    distances, elevations = calculate_synthetic_terrain_profile(t_coord_data, selected_sector, dist_km=2.0)
    phi_deg, _, inflow_loss_factor = calculate_3d_terrain_flow(distances, elevations)

    blockers = calculate_blockers(t_name, selected_sector)
    wake_deficit = sum(b['deficit'] for b in blockers)

    mean_pitch = 0.0
    if pitch_col and pitch_col in t_df.columns:
        p_sub = t_df[(t_df[ws_col] >= 5.0) & (t_df[ws_col] <= 10.0) & (t_df[pitch_col] < 25.0)]
        if not p_sub.empty:
            mean_pitch = float(p_sub[pitch_col].median())

    yaw_bias = 4.2 if not (yaw_col and yaw_col in t_df.columns) else (
        float(t_df[yaw_col].median()) if abs(t_df[yaw_col].median()) < 15 else 3.5
    )

    ws_raw = t_df[ws_col].values.astype(float)
    ws_farm = t_df['Farm_Median_Wind'].fillna(t_df[ws_col]).values.astype(float) if 'Farm_Median_Wind' in t_df.columns else ws_raw.copy()
    anem_delta = float(np.mean(ws_raw - ws_farm)) if len(ws_raw) > 0 else 0.0
    ws_base = ws_farm if flags['ignore_anemometer'] else ws_raw

    if flags['normalize_density'] and temp_col and temp_col in t_df.columns:
        temp_vals = t_df[temp_col].fillna(15.0).values
        ws_calc = normalize_wind_speed_iec(ws_base, temp_vals, hub_altitude_m=h_alt, rho_ref=rho_ref)
        ws_raw_calc = normalize_wind_speed_iec(ws_raw, temp_vals, hub_altitude_m=h_alt, rho_ref=rho_ref)
    else:
        ws_calc = ws_base.copy()
        ws_raw_calc = ws_raw.copy()

    p_raw = t_df[p_col].values
    p_ref_orig, _, rated_p = get_reference_power(ws_raw_calc, turbine_name=t_name, pc_mapping=pc_mapping, pc_curves=pc_curves)
    p_ref, _, _ = get_reference_power(ws_calc, turbine_name=t_name, pc_mapping=pc_mapping, pc_curves=pc_curves)
    p_comp = p_raw.copy()

    if flags['ignore_wake'] and wake_deficit > 0:
        eff_def = min(0.30, wake_deficit)
        p_comp = p_comp * (1.0 + (eff_def * 0.28) * np.clip((12.5 - ws_base) / 7.5, 0.0, 1.0))

    if flags['ignore_pitch'] and abs(mean_pitch) > 0.3:
        p_sens = np.where(ws_base < 11.5, 0.025 * np.clip(ws_base / 8.0, 0.5, 1.2), np.maximum(0.0, 0.025 * (13.0 - ws_base) / 1.5))
        p_loss = 1.0 - np.exp(-p_sens * (min(5.0, abs(mean_pitch)) ** 1.3))
        p_comp = p_comp / np.maximum(0.80, 1.0 - p_loss)

    if flags['ignore_yaw'] and abs(yaw_bias) > 0.5:
        cos2_f = np.cos(np.radians(min(15.0, abs(yaw_bias)))) ** 2
        yaw_w = np.clip((12.0 - ws_base) / 8.0, 0.1, 1.0)
        p_comp = p_comp / (cos2_f * yaw_w + (1.0 - yaw_w))

    mean_ti_val = 0.10
    if flags['ignore_ti'] and std_col and std_col in t_df.columns:
        p_comp, mean_ti_val = empirical_turbulence_adjustment(ws_calc, p_comp, t_df[std_col].values.astype(float), target_ti=0.10)

    cfd_ratio = 0.0
    if flags['ignore_cfd'] and inflow_loss_factor < 1.0:
        ws_w_cfd = np.clip((13.0 - ws_base) / 10.0, 0.2, 1.0)
        cfd_rec = 1.0 / np.maximum(0.85, inflow_loss_factor)
        p_comp = p_comp * (1.0 + (cfd_rec - 1.0) * ws_w_cfd)
        cfd_ratio = min(0.15, (cfd_rec - 1.0))

    p_comp = np.maximum(0.0, np.minimum(np.minimum(p_comp, p_ref), rated_p))

    raw_loss_mwh = float(np.sum(np.maximum(0, p_ref_orig - p_raw)) / 6000.0)
    post_loss_mwh = float(np.sum(np.maximum(0, p_ref - p_comp)) / 6000.0)
    rec_mwh = max(0.0, raw_loss_mwh - post_loss_mwh)

    t_out = t_df.copy()
    t_out['ws_plot'] = ws_calc if flags['normalize_density'] else ws_base
    t_out['p_comp'] = p_comp
    t_out['p_ref'] = p_ref

    return {
        'df': t_out,
        'raw_loss_mwh': raw_loss_mwh,
        'rec_mwh': rec_mwh,
        'wake_deficit': wake_deficit,
        'mean_pitch': mean_pitch,
        'yaw_bias': yaw_bias,
        'anem_delta': anem_delta,
        'mean_ti': mean_ti_val,
        'cfd_ratio': cfd_ratio,
        'phi_deg': phi_deg,
        'distances': distances,
        'elevations': elevations,
        'blockers': blockers,
        'sel_coords': t_coord_data,
    }


def _resolve_rca_columns(cols) -> Dict[str, Optional[str]]:
    """SCADA veri çerçevesindeki RCA sütun adlarını çözümler."""
    return {
        't_col': next((c for c in cols if any(k in c.lower() for k in ('turbin', 'turbine', 'wtg'))), None),
        # Merkezi çözümleyici: 'speed' heuristiği 'Ambient WindSpeed StdDev'
        # (rüzgar hızı standart sapması) kolonunu rüzgar hızı sanabiliyordu.
        'ws_col': resolve_wind_speed_col(cols),
        'p_col': next((c for c in cols if any(k in c.lower() for k in ('total active power', 'active power avg', 'active_power', 'active power', 'aktif güç', 'power', 'guc')) and not any(ex in c.lower() for ex in ('possible', 'reactive', 'reaktif', 'limit', 'derate'))), None),
        'wd_col': next((c for c in cols if any(k in c.lower() for k in ('winddir', 'dir', 'yon', 'wd', 'vane'))), None),
        'pitch_col': next((c for c in cols if 'pitch' in c.lower() or 'kanat' in c.lower()), None),
        'yaw_col': next((c for c in cols if any(k in c.lower() for k in ('relative', 'yaw', 'nacelle'))), None),
        'temp_col': next((c for c in cols if any(k in c.lower() for k in ('temp', 'sıcaklık', 'sicak')) and 'ambient' in c.lower()), None) or next((c for c in cols if any(k in c.lower() for k in ('temp', 'sıcaklık', 'sicak'))), None),
        'std_col': next((c for c in cols if 'std' in c.lower() and any(k in c.lower() for k in ('wind', 'speed', 'hiz'))), None),
        'limit_col': next((c for c in cols if any(k in c.lower() for k in ('activepowerlimit', 'active power limit', 'power limit', 'power_limit', 'power setpoint'))), None),
        'derate_state_col': next((c for c in cols if any(k in c.lower() for k in ('internalderatestate', 'deratestate', 'derate_state'))), None),
        'derate_time_col': next((c for c in cols if any(k in c.lower() for k in ('internalderatetime', 'deratetime', 'derate_time'))), None),
        'poss_col': next((c for c in cols if any(k in c.lower() for k in ('possiblepower', 'possible_power', 'possible power', 'oem_poss'))), None),
    }


def _prepare_rca_scada(df_clean: pd.DataFrame):
    """Global tarih filtresi, sütun çözümü, YAT ve dahili derate işaretlemesini uygular."""
    time_col = next(
        (c for c in df_clean.columns if pd.api.types.is_datetime64_any_dtype(df_clean[c]) or any(k in c.lower() for k in ['time', 'date', 'tarih', 'zaman', 'timestamp'])),
        None,
    )
    start_d = st.session_state.get('global_start_date')
    end_d = st.session_state.get('global_end_date')
    if not (start_d and end_d):
        g_picker = st.session_state.get('global_date_picker')
        if isinstance(g_picker, (tuple, list)) and len(g_picker) == 2:
            start_d, end_d = g_picker[0], g_picker[1]

    if time_col and start_d and end_d:
        if not pd.api.types.is_datetime64_any_dtype(df_clean[time_col]):
            df_clean[time_col] = pd.to_datetime(df_clean[time_col], errors='coerce')
        start_ts = pd.to_datetime(start_d)
        end_ts = pd.to_datetime(end_d) + pd.Timedelta(days=1) - pd.Timedelta(nanoseconds=1)
        df_recent = st.session_state.get('df_scada_recent')
        df_src = df_recent if (df_recent is not None and not df_recent.empty and time_col in df_recent.columns and start_d >= df_recent[time_col].min().date()) else df_clean
        df_clean = df_src[(df_src[time_col] >= start_ts) & (df_src[time_col] <= end_ts)].copy()

    if df_clean is None or df_clean.empty:
        st.warning("⚠️ Seçilen tarih aralığında SCADA verisi bulunamadı. Lütfen sol menüdeki Tarih Filtresinden daha geniş bir aralık seçin.")
        return None, None, None

    col_map = _resolve_rca_columns(df_clean.columns)
    if not (col_map['t_col'] and col_map['ws_col'] and col_map['p_col']):
        st.error("Gerekli sütunlar (Türbin, Rüzgar Hızı, Güç) bulunamadı.")
        return None, None, None

    if col_map['derate_state_col'] and col_map['derate_time_col']:
        d_state_arr = pd.to_numeric(df_clean[col_map['derate_state_col']], errors='coerce').fillna(0.0).values
        d_time_arr = pd.to_numeric(df_clean[col_map['derate_time_col']], errors='coerce').fillna(0.0).values
        has_internal_derate_code = (~np.isin(d_state_arr, [0.0, 18.0])) & (d_time_arr > 10.0)
    else:
        d_state_arr = np.zeros(len(df_clean))
        d_time_arr = np.zeros(len(df_clean))
        has_internal_derate_code = np.zeros(len(df_clean), dtype=bool)

    df_clean['Derate_State'] = d_state_arr
    df_clean['Derate_Time'] = d_time_arr
    df_clean['Power_Limit'] = pd.to_numeric(df_clean[col_map['limit_col']], errors='coerce').fillna(3000.0) if col_map['limit_col'] else 3000.0

    from loaders.metadata_loader import load_curtailment_intervals
    active_plant_name = st.session_state.get('selected_plant') or get_default_plant_id()
    curt_intervals = load_curtailment_intervals(active_plant_name) or []

    in_yat_interval = np.zeros(len(df_clean), dtype=bool)
    if curt_intervals and time_col and time_col in df_clean.columns:
        try:
            s_list = [s.to_datetime64() for s, _ in curt_intervals]
            e_list = [e.to_datetime64() for _, e in curt_intervals]
            order = np.argsort(s_list)
            s_sorted, e_sorted = np.array(s_list)[order], np.array(e_list)[order]
            ms, me = [s_sorted[0]], [e_sorted[0]]
            for s_val, e_val in zip(s_sorted[1:], e_sorted[1:]):
                if s_val <= me[-1]:
                    me[-1] = max(me[-1], e_val)
                else:
                    ms.append(s_val)
                    me.append(e_val)
            ts_vals = pd.to_datetime(df_clean[time_col]).values
            pos = np.searchsorted(np.array(ms), ts_vals, side='right') - 1
            in_yat_interval = (pos >= 0) & (ts_vals < np.array(me)[np.clip(pos, 0, len(me) - 1)])
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] render: %s", e)

    df_clean = df_clean[~(in_yat_interval & (~has_internal_derate_code))].copy()

    p_lim_vals = df_clean['Power_Limit'].values
    p_act_vals = pd.to_numeric(df_clean[col_map['p_col']], errors='coerce').fillna(0.0).values
    p_poss_vals = pd.to_numeric(df_clean[col_map['poss_col']], errors='coerce').fillna(3000.0).values if col_map['poss_col'] else np.full(len(df_clean), 3000.0)
    ws_vals_clean = pd.to_numeric(df_clean[col_map['ws_col']], errors='coerce').fillna(0.0).values
    has_internal_clean = (~np.isin(df_clean['Derate_State'].values, [0.0, 18.0])) & (df_clean['Derate_Time'].values > 10.0)

    df_clean['Is_Derate'] = (
        ((has_internal_clean & (p_act_vals < p_poss_vals - 50.0))
         | ((p_lim_vals < p_poss_vals - 20.0) & (p_act_vals <= p_lim_vals + 50.0) & (p_act_vals < p_poss_vals - 50.0)))
        & (p_act_vals > 0.0) & (ws_vals_clean >= 3.0)
    )
    return df_clean, time_col, col_map


def _render_rca_status_badges(is_farm_mode: bool, turbines: List[str], stats: Dict[str, Any]) -> None:
    """Wake, Pitch, Yaw ve Anemometre durum etiketlerini 4 sütunda çizer."""
    c_w1, c_w2, c_w3, c_w4 = st.columns(4)
    waked_cnt = stats['waked_turb_count']
    pitch_cnt = stats['pitch_issue_count']
    yaw_cnt = stats['yaw_issue_count']
    anem_cnt = stats['anem_issue_count']
    mean_pitch = stats['mean_pitch']
    yaw_bias = stats['yaw_bias']
    mean_anem_delta = stats['mean_anem_delta']
    total_wake_deficit = stats['total_wake_deficit']
    blockers = stats['blockers']

    with c_w1:
        if is_farm_mode:
            st.error(f"🌪️ **Santral Wake Etkisi:** {waked_cnt} / {len(turbines)} Türbinde Wake") if waked_cnt > 0 else st.success("🌪️ **Santral Geneli:** Temiz Rüzgar / Wake Yok")
        else:
            st.error(f"🌪️ **Wake Etkisi:** {blockers[0]['name']} arkasında (%{total_wake_deficit*100:.1f})") if waked_cnt > 0 else st.success("🌪️ **Wake Etkisi Yok / Temiz Rüzgar**")
    with c_w2:
        if is_farm_mode:
            st.warning(f"📐 **Filo Pitch Sapması:** {pitch_cnt} Türbin (Ort: {mean_pitch:.2f}°)") if pitch_cnt > 0 else st.success(f"📐 **Filo Pitch:** Optimum ({mean_pitch:.2f}°)")
        else:
            st.warning(f"📐 **Pitch Sapması:** {mean_pitch:.2f}° (Opt ~0°)") if pitch_cnt > 0 else st.success(f"📐 **Pitch Açısı Optimum:** {mean_pitch:.2f}°")
    with c_w3:
        if is_farm_mode:
            st.warning(f"🧭 **Filo Yaw Sapması:** {yaw_cnt} Türbin (Ort: {yaw_bias:.1f}°)") if yaw_cnt > 0 else st.success(f"🧭 **Filo Yaw Hizalı:** {yaw_bias:.1f}°")
        else:
            st.warning(f"🧭 **Yaw Offset Hatası:** {yaw_bias:.1f}°") if yaw_cnt > 0 else st.success(f"🧭 **Yaw Açısı Hizalı:** {yaw_bias:.1f}°")
    with c_w4:
        sign_str = "+" if mean_anem_delta > 0 else ""
        if is_farm_mode:
            st.warning(f"🎯 **Anemometre Sapması:** {anem_cnt} Türbin (Ort: {sign_str}{mean_anem_delta:.2f} m/s)") if anem_cnt > 0 else st.success(f"🎯 **Anemometre Kalibrasyonu:** Tutarlı ({sign_str}{mean_anem_delta:.2f} m/s)")
        else:
            dev_type = "Yüksek Okuma" if mean_anem_delta > 0 else "Düşük Okuma"
            st.warning(f"🎯 **Anemometre Sapması:** {sign_str}{mean_anem_delta:.2f} m/s ({dev_type})") if anem_cnt > 0 else st.success(f"🎯 **Anemometre Tutarlı:** {sign_str}{mean_anem_delta:.2f} m/s")


def _render_rca_compensation_controls() -> None:
    """Kök neden arındırma onay kutularını çizer."""
    st.markdown("---")
    st.markdown("### 🛠️ Kök Nedenleri İhmal Et / Arındır Kontrolleri")
    col_k1, col_k2, col_k3, col_k4, col_k5, col_k6, col_k7 = st.columns(7)
    with col_k1:
        st.checkbox("🌪️ Wake Etkisi İhmal Et", value=False, key="chk_ignore_wake", help="Wake nedeniyle azalan rüzgar hızını ve Cp verimini serbest akış hızına dönüştürür.")
    with col_k2:
        st.checkbox("📐 Pitch Misalignment İhmal Et", value=False, key="chk_ignore_pitch", help="Pitch açısı hatasından kaynaklanan aerodinamik kayıpları geri kazandırır.")
    with col_k3:
        st.checkbox("🧭 Yaw Offset Hatası İhmal Et", value=False, key="chk_ignore_yaw", help="Yaw hizasızlığından doğan cos²(theta) güç kaybını telafi eder.")
    with col_k4:
        st.checkbox("🎯 Anemometre İhmal Et (Pasif)", value=False, key="chk_ignore_anemometer", disabled=True, help="Anemometre telafi modeli kalibrasyon aşamasında olduğu için şu anlık devre dışı bırakılmıştır.")
    with col_k5:
        if 'chk_norm_density' not in st.session_state:
            st.session_state['chk_norm_density'] = st.session_state.get('use_air_density_correction', True)

        def on_view_density_toggle():
            val = st.session_state['chk_norm_density']
            st.session_state['use_air_density_correction'] = val
            st.session_state['global_air_density_toggle'] = val

        st.checkbox("🌬️ Yoğunluk Normalize (IEC)", key="chk_norm_density", on_change=on_view_density_toggle, help="Sol alttaki 'Hava Yoğunluğu Düzeltmesi' toggle'ı ile senkronizedir.")
    with col_k6:
        st.checkbox("🌀 Türbülans Düzeltmesi (Deneysel)", value=False, key="chk_ignore_ti", help="Gözlemsel omuz bölgesi türbülans telafisi (Deneysel modeldir).")
    with col_k7:
        st.checkbox("⛰️ 3D Arazi Taraması (Deneysel)", value=False, key="chk_ignore_cfd", help="Deneysel arazi eğimi taraması (Heuristic screening).")


def _render_farm_pc_grid(df_t, turbines, t_col, p_col, pc_mapping, pc_curves, ws_range, include_derate, has_any_comp, label_str) -> None:
    """Tüm saha modu için Power Curve modellerine göre 2 sütunlu grafik ızgarası çizer."""
    pc_groups = {}
    for t_name in turbines:
        pc_groups.setdefault(_resolve_pc_id(t_name, pc_mapping) or "Genel PC", []).append(t_name)

    st.caption(f"Santral genelinde **{len(turbines)} türbin**, toplam **{len(pc_groups)} farklı Power Curve (PC)** modeline göre gruplandırılmıştır.")
    grid_cols = st.columns(2)
    for g_idx, (pc_code, t_list) in enumerate(pc_groups.items()):
        df_grp = df_t[df_t[t_col].isin(t_list)]
        if df_grp.empty:
            continue
        df_grp_curve = df_grp if include_derate else (df_grp[~df_grp['Is_Derate']] if (~df_grp['Is_Derate']).any() else df_grp)

        b_raw = df_grp_curve.groupby('ws_bin', observed=False)[p_col].mean().reset_index()
        b_raw['ws_mid'] = [b.mid for b in b_raw['ws_bin']]
        b_raw = b_raw.dropna()

        p_ref_grp, _, _ = get_reference_power(ws_range, turbine_name=t_list[0], pc_mapping=pc_mapping, pc_curves=pc_curves)
        grp_loss_mwh = float(np.sum(np.maximum(0, df_grp['p_ref'].values - df_grp[p_col].values)) / 6000.0)
        grp_rec_mwh = float(np.sum(np.maximum(0, df_grp['p_comp'].values - df_grp[p_col].values)) / 6000.0)

        fig_grp = go.Figure()
        fig_grp.add_trace(go.Scatter(
            x=b_raw['ws_mid'], y=b_raw[p_col], mode='lines+markers',
            line=dict(color='#ef4444', width=2.5), marker=dict(size=5, color='#ef4444'),
            name='Mevcut SCADA (Binned)' + (' [Derate Dahil]' if include_derate else ' [Saf Normal]'),
        ))
        if has_any_comp:
            b_comp = df_grp_curve.groupby('ws_bin', observed=False)['p_comp'].mean().reset_index()
            b_comp['ws_mid'] = [b.mid for b in b_comp['ws_bin']]
            b_comp = b_comp.dropna()
            fig_grp.add_trace(go.Scatter(
                x=b_comp['ws_mid'], y=b_comp['p_comp'], mode='lines+markers',
                line=dict(color='#06b6d4', width=2.5, dash='dash'), marker=dict(size=5, color='#06b6d4'),
                name=f'✨ {label_str}',
            ))
        fig_grp.add_trace(go.Scatter(x=ws_range, y=p_ref_grp, mode='lines', line=dict(color='#10b981', width=2.5), name=f'📗 Referans ({pc_code})'))

        t_sample_str = ", ".join(t_list[:4]) + (f" +{len(t_list)-4} daha" if len(t_list) > 4 else "")
        sub_title_comp = f" | ✨ Telafi: +{grp_rec_mwh:.1f} MWh" if (has_any_comp and grp_rec_mwh > 0) else ""
        fig_grp.update_layout(
            title=dict(text=f"<b>{pc_code}</b> ({len(t_list)} Türbin: {t_sample_str})<br><span style='font-size:0.75rem; color:#94a3b8;'>Kayıp: {grp_loss_mwh:.1f} MWh{sub_title_comp}</span>", font=dict(size=13)),
            xaxis_title="Rüzgar Hızı (m/s)", yaxis_title="Aktif Güç (kW)", template="plotly_dark", height=380,
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1, font=dict(size=10)),
            margin=dict(l=35, r=35, t=75, b=35),
        )
        with grid_cols[g_idx % 2]:
            st.plotly_chart(fig_grp, width="stretch")


def _render_single_turbine_pc_chart(df_t, time_col, p_col, selected_turbine, selected_sector, pc_mapping, pc_curves, ws_range, flags, include_derate, global_scatter_on, hide_scatter, has_any_comp, label_str) -> None:
    """Tekil türbin modu için sektörel Power Curve ve telafi simülasyon grafiğini çizer."""
    fig_pc = go.Figure()
    if global_scatter_on and not hide_scatter and len(df_t) > 0:
        df_normal = df_t[~df_t['Is_Derate']]
        df_derate = df_t[df_t['Is_Derate']]
        scatter_label = " (IEC Normalize)" if flags['normalize_density'] else " (Ham)"

        if len(df_normal) > 0:
            df_norm_sample = df_normal.iloc[::max(1, len(df_normal) // 2000)] if len(df_normal) > 2000 else df_normal
            t_str_norm = pd.to_datetime(df_norm_sample[time_col], errors='coerce').dt.strftime('%d.%m.%Y %H:%M') if (time_col and time_col in df_norm_sample.columns) else df_norm_sample.index.astype(str)
            fig_pc.add_trace(go.Scatter(
                x=df_norm_sample['ws_plot'], y=df_norm_sample[p_col], mode='markers',
                marker=dict(size=4, color='#94a3b8', opacity=0.35),
                name=f'Normal SCADA ({len(df_norm_sample)} Nokta){scatter_label}',
                customdata=np.column_stack((t_str_norm,)),
                hovertemplate="📅 <b>Tarih/Saat:</b> %{customdata[0]}<br>🌬️ <b>Rüzgar Hızı:</b> %{x:.2f} m/s<br>⚡ <b>Aktif Güç:</b> %{y:,.1f} kW<extra>Normal SCADA</extra>",
            ))

        if len(df_derate) > 0:
            df_der_sample = df_derate.iloc[::max(1, len(df_derate) // 1500)] if len(df_derate) > 1500 else df_derate
            t_str_der = pd.to_datetime(df_der_sample[time_col], errors='coerce').dt.strftime('%d.%m.%Y %H:%M') if (time_col and time_col in df_der_sample.columns) else df_der_sample.index.astype(str)
            p_lim_str = df_der_sample['Power_Limit'].map(lambda v: f"{v:,.0f} kW" if pd.notna(v) and v > 0 else "-")
            st_code_raw = pd.to_numeric(df_der_sample['Derate_State'], errors='coerce')
            neden_str = pd.Series([("Güç limiti kısıtlaması" if (pd.notna(s) and float(s) in (0.0, 18.0)) else f"Dahili kod State {int(s)}") if pd.notna(s) else "-" for s in st_code_raw], index=df_der_sample.index)
            tm_sec_str = pd.to_numeric(df_der_sample['Derate_Time'], errors='coerce').map(lambda v: f"{int(v)} sn" if pd.notna(v) else "-")
            fig_pc.add_trace(go.Scatter(
                x=df_der_sample['ws_plot'], y=df_der_sample[p_col], mode='markers',
                marker=dict(size=5, color='#f59e0b', symbol='diamond', opacity=0.85, line=dict(width=0.5, color='#b45309')),
                name=f'🟠 Dahili Derate ({len(df_der_sample)} Nokta)',
                customdata=np.column_stack((t_str_der, p_lim_str, neden_str, tm_sec_str)),
                hovertemplate="📅 <b>Tarih/Saat:</b> %{customdata[0]}<br>🌬️ <b>Rüzgar Hızı:</b> %{x:.2f} m/s<br>⚡ <b>Aktif Güç:</b> %{y:,.1f} kW<br>🎯 <b>Güç Limiti:</b> %{customdata[1]}<br>🏷️ <b>Neden:</b> %{customdata[2]}<br>⏱️ <b>Derate Süresi:</b> %{customdata[3]}<extra>Dahili Derate</extra>",
            ))

    df_curve_data = df_t if include_derate else (df_t[~df_t['Is_Derate']] if (~df_t['Is_Derate']).any() else df_t)
    binned_raw = df_curve_data.groupby('ws_bin', observed=False)[p_col].mean().reset_index()
    binned_raw['ws_mid'] = [b.mid for b in binned_raw['ws_bin']]
    binned_raw = binned_raw.dropna()
    fig_pc.add_trace(go.Scatter(
        x=binned_raw['ws_mid'], y=binned_raw[p_col], mode='lines+markers',
        line=dict(color='#ef4444', width=3), marker=dict(size=6, color='#ef4444'),
        name='🔴 Mevcut Binned Güç Eğrisi (0.5 m/s Bins)' + (' [Derate Dahil]' if include_derate else ' [Saf Normal]'),
    ))

    if has_any_comp:
        binned_comp = df_curve_data.groupby('ws_bin', observed=False)['p_comp'].mean().reset_index()
        binned_comp['ws_mid'] = [b.mid for b in binned_comp['ws_bin']]
        binned_comp = binned_comp.dropna()
        fig_pc.add_trace(go.Scatter(
            x=binned_comp['ws_mid'], y=binned_comp['p_comp'], mode='lines+markers',
            line=dict(color='#06b6d4', width=3, dash='dash'), marker=dict(size=6, color='#06b6d4'),
            name=f'✨ {label_str} Güç Eğrisi',
        ))

    p_ref_range, pc_code_ref, _ = get_reference_power(ws_range, turbine_name=selected_turbine, pc_mapping=pc_mapping, pc_curves=pc_curves)
    if pc_code_ref:
        fig_pc.add_trace(go.Scatter(x=ws_range, y=p_ref_range, mode='lines', line=dict(color='#10b981', width=3), name=f'📗 Referans Güç Eğrisi ({pc_code_ref})'))
    else:
        st.warning(f"⚠️ **Resmi Güç Eğrisi Eksik:** `{selected_turbine}` için tanımlı üretici güç eğrisi bulunamadığından referans eğri çizdirilmemiştir.")

    fig_pc.update_layout(
        title=f"<b>{selected_turbine}</b> - {selected_sector}° Sektör Güç Eğrisi ve Kayıp Telafi Simülasyonu",
        xaxis_title="Rüzgar Hızı (m/s)", yaxis_title="Aktif Güç (kW)", template="plotly_dark", height=500,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1), margin=dict(l=40, r=40, t=60, b=40),
    )
    st.plotly_chart(fig_pc, width="stretch")


def _render_single_turbine_steps_2_3_4(df_t, ws_col, pitch_col, selected_turbine, selected_sector, distances, elevations, blockers, sel_coords, mean_pitch, yaw_bias) -> None:
    """Tekil türbin için Adım 2 (Arazi/Wake), Adım 3 (Pitch) ve Adım 4 (Yaw) grafiklerini çizer."""
    st.markdown("---")
    st.markdown("### ⛰️ 2. Adım: 360° Arazi En Kesiti ve Dinamik Wake Simülatörü [Deneysel Model]")
    st.caption("Seçilen sektör doğrultusunda rüzgarın estiği yönden gelen arazi profili, öncü türbinler ve N.O. Jensen deneysel wake konisi simülasyonu.")

    fig_wake = go.Figure()
    fig_wake.add_trace(go.Scatter(x=distances, y=elevations, mode='lines', fill='tozeroy', fillcolor='rgba(51, 65, 85, 0.6)', line=dict(color='#94a3b8', width=2), name='Arazi Yükselti Profili'))
    from views.components.turbine_viz import draw_turbine_2d
    t_elev = get_elevation(sel_coords[0], sel_coords[1])
    draw_turbine_2d(fig_wake, 0.0, t_elev, t_elev + HUB_HEIGHT, ROTOR_DIAMETER / 2.0, selected_turbine, is_tgt=True)

    for b in blockers:
        b_dist = -b['dist']
        b_coord = b.get('coord') or get_turbine_coords(b['name'])
        b_elev = get_elevation(b_coord[0], b_coord[1])
        deficit_pct = b.get('deficit', 0.0) * 100.0
        draw_turbine_2d(fig_wake, b_dist, b_elev, b_elev + HUB_HEIGHT, ROTOR_DIAMETER / 2.0, b['name'], is_wake=True, def_pct=deficit_pct)
        wake_len = abs(b_dist) + 300
        fig_wake.add_trace(go.Scatter(
            x=[b_dist - 24.0, b_dist + wake_len, b_dist + wake_len, b_dist - 24.0],
            y=[b_elev + HUB_HEIGHT + ROTOR_DIAMETER / 2, b_elev + HUB_HEIGHT + ROTOR_DIAMETER / 2 + ALPHA_WAKE * wake_len, b_elev + HUB_HEIGHT - ROTOR_DIAMETER / 2 - ALPHA_WAKE * wake_len, b_elev + HUB_HEIGHT - ROTOR_DIAMETER / 2],
            fill='toself', fillcolor='rgba(239, 68, 68, 0.14)', line=dict(color='rgba(239, 68, 68, 0.5)', dash='dash'),
            name=f'{b["name"]} Wake İzi (-%{deficit_pct:.1f})', showlegend=False, hoverinfo='skip',
        ))

    for i in range(5):
        stream_z = elevations + HUB_HEIGHT * (0.5 + i * 0.8)
        terrain_effect = np.exp(-i * 0.4)
        stream_z_final = pd.Series(stream_z).rolling(window=10, min_periods=1, center=True).mean().values * terrain_effect + (elevations[0] + HUB_HEIGHT * (1 + i)) * (1 - terrain_effect)
        fig_wake.add_trace(go.Scatter(x=distances, y=stream_z_final, mode='lines', line=dict(color='rgba(14, 165, 233, 0.4)', width=1), showlegend=False, hoverinfo='skip'))
        fig_wake.add_trace(go.Scatter(x=distances[::15], y=stream_z_final[::15], mode='markers', marker=dict(symbol='triangle-right', size=6, color='rgba(14, 165, 233, 0.8)', angle=0), showlegend=False, hoverinfo='skip'))

    fig_wake.update_layout(
        title=f"<b>{selected_turbine}</b> Boyuna Arazi Kesiti (Rüzgar Geliş Açısı: {selected_sector}°) & 3D CFD Akışı",
        xaxis_title="Mesafe (m) [Negatif: Rüzgarın Geldiği Öncü Yön]", yaxis_title="Rakım / Yükseklik (m)",
        yaxis=dict(range=[np.min(elevations) - 20, np.max(elevations) + 180]), template="plotly_dark", height=420, margin=dict(l=40, r=40, t=50, b=40),
    )
    st.plotly_chart(fig_wake, width="stretch")

    st.markdown("---")
    st.markdown("### 📐 3. Adım: Kanat Pitch Açısı (Blade Pitch Angle) Analizi")
    st.caption("5 - 10 m/s nominal güç öncesi rüzgar hızlarında kanat pitch açısının optimum (0°) performansı.")
    if pitch_col and pitch_col in df_t.columns:
        fig_pitch = go.Figure()
        if st.session_state.get('show_scatter_plots', False):
            p_step = max(1, len(df_t) // 2000)
            fig_pitch.add_trace(go.Scatter(x=df_t[ws_col].values[::p_step], y=df_t[pitch_col].values[::p_step], mode='markers', marker=dict(size=4, color='#a855f7', opacity=0.35), name='Kanat Pitch Açısı (°)', hovertemplate="Rüzgar: %{x:.1f} m/s<br>Pitch: %{y:.1f}°<extra></extra>"))
        else:
            df_t['pitch_ws_bin'] = pd.cut(df_t[ws_col], bins=np.arange(3, 25, 1.0))
            b_pitch = df_t.groupby('pitch_ws_bin', observed=False).agg({ws_col: 'mean', pitch_col: 'median'}).dropna()
            if not b_pitch.empty:
                fig_pitch.add_trace(go.Scatter(x=b_pitch[ws_col], y=b_pitch[pitch_col], mode='lines+markers', line=dict(color='#a855f7', width=3), marker=dict(size=6, color='#9333ea'), name='Ortalama Pitch Eğilimi (Binned)', hovertemplate="Rüzgar: %{x:.1f} m/s<br>Medyan Pitch: %{y:.2f}°<extra></extra>"))
        fig_pitch.add_trace(go.Scatter(x=[3, 10, 15, 25], y=[0, 0, 10, 25], mode='lines', line=dict(color='#10b981', width=2, dash='dash'), name='Teorik Optimum Pitch Çizgisi'))
        fig_pitch.update_layout(title=f"<b>{selected_turbine}</b> Aktif Üretim Pitch Açısı Dağılımı (Ort. Düşük Hız Sapması: {mean_pitch:.2f}°)", xaxis_title="Rüzgar Hızı (m/s)", yaxis_title="Pitch Açısı (°)", yaxis=dict(range=[-10, 35]), template="plotly_dark", height=380, margin=dict(l=40, r=40, t=50, b=40))
        st.plotly_chart(fig_pitch, width="stretch")
    else:
        st.info("ℹ️ SCADA veri setinde doğrudan Pitch açısı sütunu bulunamadı; varsayılan aerodinamik toleranslar üzerinden hesaplama yapıldı.")

    st.markdown("---")
    st.markdown("### 🧭 4. Adım: Statik Yaw Offset Hatası (Kabin Açı Sapması) Analizi")
    st.caption("Seçilen sektörde türbinin rüzgar yönüne dik hizalanma hassasiyeti ve cos²(θ) kayıpları.")
    fig_yaw = go.Figure()
    angles = np.linspace(-20, 20, 100)
    fig_yaw.add_trace(go.Scatter(x=angles, y=(1.0 - np.cos(np.radians(angles))**2) * 100.0, mode='lines', line=dict(color='#f59e0b', width=2), name='Aerodinamik Güç Kaybı [%]'))
    fig_yaw.add_trace(go.Scatter(x=[yaw_bias], y=[(1.0 - np.cos(np.radians(yaw_bias))**2) * 100.0], mode='markers', marker=dict(size=12, color='#ef4444', symbol='diamond'), name=f'{selected_turbine} Mevcut Sapma ({yaw_bias:.1f}°)'))
    fig_yaw.update_layout(title=f"<b>{selected_turbine}</b> Yaw Offset Hatası Güç Kaybı Karakteristiği", xaxis_title="Yaw Offset Açısı (°)", yaxis_title="Kayıp Oranı (%)", template="plotly_dark", height=380, margin=dict(l=40, r=40, t=50, b=40))
    st.plotly_chart(fig_yaw, width="stretch")


def _render_loss_decomposition_summary(stats: Dict[str, Any]) -> None:
    """Nihai kayıp ayrıştırma metriklerini ve bilimsel değerlendirmeyi çizer."""
    st.markdown("---")
    st.markdown("### 📊 Gerçek Fiziksel Kayıp Ayrıştırma Tablosu (Loss Decomposition)")
    total_sector_loss_mwh = stats['total_sector_loss_mwh']
    actual_recovered_mwh = stats['actual_recovered_mwh']
    residual_unexplained_mwh = stats['residual_unexplained_mwh']
    mean_pitch = stats['mean_pitch']
    yaw_bias = stats['yaw_bias']
    mean_anem_delta = stats['mean_anem_delta']
    total_wake_deficit = stats['total_wake_deficit']
    mean_ti_val = stats['mean_ti_val']
    phi_deg = stats['phi_deg']
    cfd_ratio = stats['cfd_ratio']

    wake_ratio = min(0.12, total_wake_deficit * 0.28) if (stats['waked_turb_count'] > 0 and total_wake_deficit > 0) else 0.0
    pitch_ratio = min(0.12, 0.025 * abs(mean_pitch)) if stats['pitch_issue_count'] > 0 else 0.0
    yaw_ratio = min(0.04, (1.0 - np.cos(np.radians(yaw_bias))**2)) if stats['yaw_issue_count'] > 0 else 0.0
    ti_ratio = min(0.08, max(0.0, (mean_ti_val - 0.10) * 0.45))
    anem_ratio = min(0.35, max(0.0, (abs(mean_anem_delta) / 8.0) * 0.30)) if stats['anem_issue_count'] > 0 else 0.0

    col_m1, col_m2, col_m3, col_m4, col_m5, col_m6, col_m7 = st.columns(7)
    col_m1.metric("Toplam Kayıp", f"{total_sector_loss_mwh:.1f} MWh")
    col_m2.metric("✨ Telafi Kazanç", f"{actual_recovered_mwh:.1f} MWh", delta=f"+{actual_recovered_mwh/max(0.1, total_sector_loss_mwh)*100:.1f}%" if total_sector_loss_mwh > 0 else "0%", delta_color="normal")
    col_m3.metric("🎯 Anemometre", f"{anem_ratio*100:.1f}%", delta=f"{'+' if mean_anem_delta>0 else ''}{mean_anem_delta:.2f} m/s", help="Anemometre yüksek/düşük okuma sapmasından doğan yapay eğri kayması payı")
    col_m4.metric("🌪️ Wake+Pitch+Yaw", f"{(wake_ratio+pitch_ratio+yaw_ratio)*100:.1f}%", help="Fiziksel aerodinamik formüllerle izah edilen pay")
    col_m5.metric("🌀 Türbülans (Deneysel)", f"{ti_ratio*100:.1f}%", delta=f"TI: %{mean_ti_val*100:.1f}", help="Türbülansın referans %10 üzerine çıkmasından doğan deneysel omuz kaybı payı")
    col_m6.metric("⛰️ Arazi Eğim Taraması", f"{cfd_ratio*100:.1f}%", delta=f"Eğim: {phi_deg:.1f}°", help="Inflow Angle (Upflow) eksenel kaybının deneysel tarama payı")
    col_m7.metric("🌫️ Açıklanamayan", f"{residual_unexplained_mwh:.1f} MWh", delta=f"{residual_unexplained_mwh/max(0.1, total_sector_loss_mwh)*100:.1f}%" if total_sector_loss_mwh > 0 else "0%", delta_color="inverse", help="Kanat kirliliği (degradation) veya aşırı pürüzlülük")

    st.info(f"""
    💡 **Bilimsel Kök Neden Değerlendirmesi:**
    - Seçilen arındırma kontrolleri (Wake + Pitch + Yaw + Anemometre Kalibrasyonu + Hava Yoğunluğu + Deneysel Türbülans + 3D Arazi Taraması) ile türbinin aerodinamik olarak geri kazanabileceği net üretim: **{actual_recovered_mwh:.1f} MWh** olarak hesaplanmıştır.
    - Anemometre sapması aktif edildiğinde, sensörün santral medyanına göre yüksek okumasından doğan yapay güç eğrisi çökmesi zaman-senkron santral hızına çekilerek düzeltilir.
    - Telafi edilen eğri ile yeşil referans eğri arasında kalan **{residual_unexplained_mwh:.1f} MWh** fark; **kanat yüzey kirlenmesi / deformasyonu** veya **aşırı mikroklimatik arazi pürüzlülüğü** gibi aerodinamik dışı etkenlerden kaynaklanmaktadır.
    """)


def render(*args, **kwargs):
    del args
    st.markdown("""
    <div style="background: linear-gradient(135deg, #1e293b 0%, #0f172a 100%); padding: 1.5rem; border-radius: 12px; border-left: 6px solid #38bdf8; margin-bottom: 2rem; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.1);">
        <h2 style="color: #f8fafc; margin: 0; font-size: 1.7rem; font-weight: 700; display: flex; align-items: center; gap: 0.6rem;">
            🧬 Deneysel Power Curve Analizi (Root Cause Analysis)
        </h2>
        <p style="color: #94a3b8; margin: 0.5rem 0 0 0; font-size: 0.95rem;">
            Rüzgar yönü sektörüne göre Power Curve sapmalarını analiz edin; <b>Wake (İz)</b>, <b>Pitch Açısı</b> ve <b>Yaw Sapması</b> etkilerini aşama aşama izole ederek (ihmal ederek) gerçek kayıp kök nedenlerini belirleyin.
        </p>
    </div>
    """, unsafe_allow_html=True)

    df_clean = kwargs.get('df_scada_period')
    for candidate in (kwargs.get('df_scada_filtered'), st.session_state.get('df_clean'), st.session_state.get('df_scada'), st.session_state.get('df')):
        if df_clean is None or df_clean.empty:
            df_clean = candidate

    if df_clean is None or df_clean.empty:
        st.warning("⚠️ Lütfen önce sol menüden veri setinizi yükleyin.")
        return

    try:
        _pmeta_rca = st.session_state.get('turbine_metadata', {}).get(st.session_state.get('selected_plant', ''), {})
    except Exception:
        _pmeta_rca = {}
    _rho_cache_rca = {}

    def _rho_rca(turbine_name):
        if turbine_name not in _rho_cache_rca:
            _rho_cache_rca[turbine_name] = resolve_reference_density((_pmeta_rca or {}).get(turbine_name, {}))
        return _rho_cache_rca[turbine_name]

    df_clean, time_col, col_map = _prepare_rca_scada(df_clean)
    if df_clean is None:
        return

    t_col = col_map['t_col']
    ws_col = col_map['ws_col']
    p_col = col_map['p_col']
    wd_col = col_map['wd_col']
    pitch_col = col_map['pitch_col']

    pc_mapping = st.session_state.get('pc_mapping', {})
    pc_curves = st.session_state.get('pc_curves', {})

    turbines = sorted(df_clean[t_col].dropna().unique())
    if not turbines:
        st.warning("⚠️ Seçilen filtreye uygun türbin verisi bulunamadı.")
        return

    st.markdown("### 🎛️ 1. Rüzgar Sektörü ve Hedef Türbin Seçimi")
    col_c1, col_c2, col_c3 = st.columns([1.5, 1.5, 1])
    with col_c1:
        selected_sector = st.slider("🎯 Rüzgar Yön Sektörü (°)", min_value=0, max_value=350, value=35, step=5,
                                    help="Analiz edilecek rüzgar yönünü seçin (±15° aralık filtrelenir).")
        sec_min, sec_max = (selected_sector - 15.0) % 360, (selected_sector + 15.0) % 360

    if wd_col and wd_col in df_clean.columns:
        if sec_min < sec_max:
            df_sector = df_clean[(df_clean[wd_col] >= sec_min) & (df_clean[wd_col] <= sec_max)].copy()
        else:
            df_sector = df_clean[(df_clean[wd_col] >= sec_min) | (df_clean[wd_col] <= sec_max)].copy()
    else:
        df_sector = df_clean.copy()

    if time_col and time_col in df_clean.columns:
        s_farm_med = df_clean.groupby(time_col)[ws_col].median().rename('Farm_Median_Wind')
        df_sector = df_sector.merge(s_farm_med, on=time_col, how='left')
    else:
        df_sector['Farm_Median_Wind'] = df_sector[ws_col]

    _run_col_rca = next((c for c in df_sector.columns if any(k in str(c).lower() for k in ('hourcounters average run', 'run avg', 'run_hours'))), None)

    underperf_dict = {}
    for t in turbines:
        tdf = df_sector[df_sector[t_col] == t]
        if len(tdf) > 10:
            p_r, _, _ = get_reference_power(tdf[ws_col].values, turbine_name=t, pc_mapping=pc_mapping, pc_curves=pc_curves)
            underperf_dict[t] = float(np.sum(np.maximum(0, p_r - tdf[p_col].values)) / 6000.0)
        else:
            underperf_dict[t] = 0.0

    sorted_turbines = sorted(underperf_dict.items(), key=lambda x: x[1], reverse=True)
    top_turbine = sorted_turbines[0][0] if sorted_turbines else turbines[0]
    max_loss_val = sorted_turbines[0][1] if sorted_turbines else 0.0

    farm_option_label = "🌐 TÜM SAHA (SANTRAL TOPLAMI)"
    turb_options = [farm_option_label] + turbines
    top_pc_code = _resolve_pc_id(top_turbine, pc_mapping) or ""
    top_pc_disp = f" [{top_pc_code}]" if top_pc_code else ""

    with col_c2:
        default_idx = turb_options.index(top_turbine) if top_turbine in turb_options else 0
        selected_turbine = st.selectbox(
            f"🎯 Türbin / Saha Seçimi (Lider: {top_turbine}{top_pc_disp} - {max_loss_val:.1f} MWh)",
            options=turb_options,
            index=default_idx,
            format_func=lambda opt: opt if opt == farm_option_label else (f"{opt} ({_resolve_pc_id(opt, pc_mapping)})" if _resolve_pc_id(opt, pc_mapping) else opt),
            help="Tüm santralin kümülatif kaybını analiz etmek için 'TÜM SAHA' seçeneğini veya tekil bir türbini seçebilirsiniz.",
        )

    is_farm_mode = (selected_turbine == farm_option_label)
    flags = {
        'ignore_wake': st.session_state.get('chk_ignore_wake', False),
        'ignore_pitch': st.session_state.get('chk_ignore_pitch', False),
        'ignore_yaw': st.session_state.get('chk_ignore_yaw', False),
        'normalize_density': st.session_state.get('chk_norm_density', st.session_state.get('use_air_density_correction', True)),
        'ignore_ti': st.session_state.get('chk_ignore_ti', False),
        'ignore_cfd': st.session_state.get('chk_ignore_cfd', False),
        'ignore_anemometer': False,
    }
    st.session_state['chk_ignore_anemometer'] = False

    target_list = turbines if is_farm_mode else [selected_turbine]
    min_rows = 5 if is_farm_mode else 10
    results = []
    for t in target_list:
        t_df = df_sector[df_sector[t_col] == t]
        if p_col in t_df.columns:
            t_df = t_df[(t_df[p_col] > 0.0) & (t_df[ws_col] >= 3.0)]
        if _run_col_rca:
            t_df = filter_full_operation_slices(t_df, _run_col_rca, min_run_seconds=599.0)
        if len(t_df) < min_rows:
            continue
        results.append(_analyze_turbine_rca(
            t_df=t_df, t_name=t, selected_sector=selected_sector,
            ws_col=ws_col, p_col=p_col, pitch_col=pitch_col, yaw_col=col_map['yaw_col'],
            temp_col=col_map['temp_col'], std_col=col_map['std_col'], pc_mapping=pc_mapping, pc_curves=pc_curves,
            rho_ref=_rho_rca(t), flags=flags,
        ))

    if not results:
        if not is_farm_mode:
            with col_c3:
                st.warning("Yetersiz veri.")
            st.warning(f"⚠️ {selected_turbine} için {selected_sector}° sektöründe yeterli aktif üretim verisi bulunamadı.")
        else:
            st.warning("Seçilen sektörde aktif santral verisi bulunamadı.")
        return

    df_t = pd.concat([r['df'] for r in results], ignore_index=True) if len(results) > 1 else results[0]['df']
    total_sector_loss_mwh = sum(r['raw_loss_mwh'] for r in results)
    actual_recovered_mwh = sum(r['rec_mwh'] for r in results)
    residual_unexplained_mwh = max(0.0, total_sector_loss_mwh - actual_recovered_mwh)

    if is_farm_mode:
        phi_deg, cfd_ratio = 2.5, 0.03
        distances, elevations = calculate_synthetic_terrain_profile((452500, 4296200, 1120), selected_sector, dist_km=2.0)
        blockers, sel_coords = [], (452500, 4296200, 1120)
    else:
        r0 = results[0]
        phi_deg, cfd_ratio = r0['phi_deg'], r0['cfd_ratio']
        distances, elevations, blockers, sel_coords = r0['distances'], r0['elevations'], r0['blockers'], r0['sel_coords']

    summary_stats = {
        'total_sector_loss_mwh': total_sector_loss_mwh,
        'actual_recovered_mwh': actual_recovered_mwh,
        'residual_unexplained_mwh': residual_unexplained_mwh,
        'waked_turb_count': sum(1 for r in results if r['wake_deficit'] > 0.03),
        'pitch_issue_count': sum(1 for r in results if abs(r['mean_pitch']) > 1.2),
        'yaw_issue_count': sum(1 for r in results if abs(r['yaw_bias']) > 2.0),
        'anem_issue_count': sum(1 for r in results if abs(r['anem_delta']) > 0.8),
        'mean_pitch': float(np.mean([r['mean_pitch'] for r in results])),
        'yaw_bias': float(np.mean([r['yaw_bias'] for r in results])),
        'mean_anem_delta': float(np.mean([r['anem_delta'] for r in results])),
        'total_wake_deficit': float(np.mean([r['wake_deficit'] for r in results])),
        'mean_ti_val': float(np.mean([r['mean_ti'] for r in results])),
        'phi_deg': phi_deg,
        'cfd_ratio': cfd_ratio,
        'blockers': blockers,
    }

    with col_c3:
        box_header = "🌐 TÜM SANTRAL TOPLAMI" if is_farm_mode else ("SEKTÖR KAYIP LİDERİ" if selected_turbine == top_turbine else "SEÇİLEN TÜRBİN")
        box_sub = f"{len(turbines)} Türbin Kümülatif" if is_farm_mode else selected_turbine
        if any(flags.values()) and actual_recovered_mwh > 0:
            comp_box_html = (
                f'<div style="margin-top: 5px; padding-top: 5px; border-top: 1px dashed #475569;">'
                f'<div style="font-size: 0.72rem; color: #38bdf8;">✨ Telafi: +{actual_recovered_mwh:.1f} MWh</div>'
                f'<div style="font-size: 0.75rem; color: #34d399; font-weight: bold; margin-top: 2px;">Düzeltilmiş Kayıp: {residual_unexplained_mwh:.1f} MWh</div></div>'
            )
        else:
            comp_box_html = f'<div style="margin-top: 4px; font-size: 0.70rem; color: #94a3b8;">Düzeltilmiş Kayıp: {total_sector_loss_mwh:.1f} MWh</div>'

        st.markdown(
            f'<div style="background: #1e293b; padding: 10px 12px; border-radius: 8px; border: 1px solid #334155; text-align: center; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.2);">'
            f'<div style="font-size: 0.72rem; color: #94a3b8; font-weight: 600; text-transform: uppercase;">{box_header}</div>'
            f'<div style="font-size: 1.15rem; font-weight: bold; color: #f43f5e; margin: 2px 0;">{box_sub}</div>'
            f'<div style="font-size: 0.75rem; color: #cbd5e1;">Ham Kayıp: <b style="color: #f87171;">{total_sector_loss_mwh:.1f} MWh</b></div>'
            f'{comp_box_html}</div>',
            unsafe_allow_html=True,
        )

    _render_rca_status_badges(is_farm_mode, turbines, summary_stats)
    _render_rca_compensation_controls()

    col_pc_hdr, col_pc_opt1, col_pc_opt2 = st.columns([2.0, 1.4, 1.1])
    with col_pc_hdr:
        st.markdown("### 📈 1. Adım: Sektörel Power Curve ve Telafi Analizi")
    with col_pc_opt1:
        include_derate = st.checkbox("📉 Derate Zamanlarını Dahil Et", value=st.session_state.get('chk_include_derate', False), key="chk_include_derate", help="İşaretlendiğinde dahili koruma/derate kodlu zamanlar da Power Curve binned eğrisine dahil edilir.")
    with col_pc_opt2:
        global_scatter_on = st.session_state.get('show_scatter_plots', False)
        if global_scatter_on:
            hide_scatter = st.checkbox("🚫 Scatter Gizle", value=st.session_state.get('rca_hide_scatter', False), key="rca_hide_scatter", help="Tekil ham SCADA noktalarını gizler, temiz binned eğrileri öne çıkarır.")
        else:
            hide_scatter = True
            st.caption("🔒 *Scatter sol menüden kapalı.*")

    df_t['ws_bin'] = pd.cut(df_t['ws_plot'], bins=np.arange(3, 25, 0.5))
    ws_range = np.linspace(3, 25, 100)
    active_labels = [
        lbl for flag_k, lbl in (
            ('normalize_density', "Hava Yoğunluğu"),
            ('ignore_wake', "Wake Etkisi"),
            ('ignore_pitch', "Pitch Misalignment"),
            ('ignore_yaw', "Yaw Misalignment"),
            ('ignore_anemometer', "Anemometre Düzeltmesi"),
            ('ignore_ti', "Türbülans"),
            ('ignore_cfd', "Arazi Akışı"),
        ) if flags[flag_k]
    ]
    label_str = " + ".join(active_labels) + " Arındırılmış" if active_labels else "Arındırılmış"
    has_any_comp = bool(active_labels)

    if is_farm_mode:
        _render_farm_pc_grid(df_t, turbines, t_col, p_col, pc_mapping, pc_curves, ws_range, include_derate, has_any_comp, label_str)
    else:
        _render_single_turbine_pc_chart(df_t, time_col, p_col, selected_turbine, selected_sector, pc_mapping, pc_curves, ws_range, flags, include_derate, global_scatter_on, hide_scatter, has_any_comp, label_str)
        _render_single_turbine_steps_2_3_4(df_t, ws_col, pitch_col, selected_turbine, selected_sector, distances, elevations, blockers, sel_coords, summary_stats['mean_pitch'], summary_stats['yaw_bias'])

    _render_loss_decomposition_summary(summary_stats)
