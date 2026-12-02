"""
N.O. Jensen Wake & Topoğrafik Arazi Engeli Fiziksel Hesaplama Motoru
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Saf NumPy/Pandas hesaplama katmanı (Streamlit bağımlılığı içermez).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple
import numpy as np
import pandas as pd

C16_SHORT = ['K', 'KKY', 'KD', 'DKD', 'D', 'DGD', 'GD', 'GGD', 'G', 'GGB', 'GB', 'BGB', 'B', 'BNB', 'KB', 'KNB']
C16_NAMES = [
    'K (0°)', 'KKY (22.5°)', 'KD (45°)', 'DKD (67.5°)',
    'D (90°)', 'DGD (112.5°)', 'GD (135°)', 'GGD (157.5°)',
    'G (180°)', 'GGB (202.5°)', 'GB (225°)', 'BGB (247.5°)',
    'B (270°)', 'BNB (292.5°)', 'KB (315°)', 'KNB (337.5°)',
]


def compass_sector_index(deg: float) -> int:
    return int(np.floor((float(deg) % 360 + 11.25) / 22.5)) % 16


def wind_unit_vectors(sim_wind_dir: float) -> Tuple[float, float, float, float]:
    """Rüzgar akış (u_x, u_y) ve yatay dik (n_x, n_y) birim vektörlerini döner."""
    theta_rad = np.radians(sim_wind_dir)
    u_x = float(-np.sin(theta_rad))
    u_y = float(-np.cos(theta_rad))
    n_x = float(np.cos(theta_rad))
    n_y = float(-np.sin(theta_rad))
    return u_x, u_y, n_x, n_y


def _infer_rotor_and_pc(
    t_k: str,
    t_data: Dict[str, Any],
    active_plant: str,
    pc_mapping: Dict[str, str],
) -> Tuple[float, float, str]:
    m_code = str(t_data.get('model', '')).lower()
    is_bandirma = 'bandirma' in str(active_plant).lower()
    try:
        t_num = int(str(t_k).replace('WTG', '').replace('T', ''))
    except Exception:
        t_num = 0

    if '112' in m_code or (is_bandirma and t_num >= 21):
        rot_d, rated_kw = 112.0, 3450.0
    elif '126' in m_code:
        rot_d, rated_kw = 126.0, 3450.0
    elif '163' in m_code:
        rot_d, rated_kw = 163.0, 5700.0
    elif 'ge' in m_code or '158' in m_code:
        rot_d, rated_kw = 158.0, 5500.0
    elif '108' in m_code or 'swt' in m_code:
        rot_d, rated_kw = 108.0, 2300.0
    else:
        rot_d, rated_kw = 90.0, 3000.0

    pc_code = t_data.get('power_curve')
    if not pc_code and pc_mapping:
        pc_code = pc_mapping.get(t_k)
        if not pc_code:
            t_norm = str(t_k).replace('WTG', '').replace('T', '').lstrip('0')
            for km, vm in pc_mapping.items():
                if km.replace('WTG', '').replace('T', '').lstrip('0') == t_norm:
                    pc_code = vm
                    break
    if not pc_code:
        pc_code = 'PC1' if ('112' in m_code or (is_bandirma and t_num >= 21)) else 'PC21'
    return rot_d, rated_kw, str(pc_code)


def build_turbine_geo_df(
    plant_meta_gis: Dict[str, Dict[str, Any]],
    active_plant: str,
    pc_mapping: Optional[Dict[str, str]] = None,
) -> Tuple[pd.DataFrame, float, float]:
    """Türbin meta verisinden metrik projeksiyonlu DataFrame ve merkez koordinatları üretir."""
    pc_map = pc_mapping or {}
    gis_turbs = sorted(plant_meta_gis.keys())
    geo_list = []
    for t_k in gis_turbs:
        t_data = plant_meta_gis[t_k]
        lat_v = float(t_data.get('latitude', 0.0))
        lon_v = float(t_data.get('longitude', 0.0))
        alt_v = float(t_data.get('altitude_m', 500.0))
        hub_v = float(t_data.get('hub_height_m', 80.0))
        rot_d, rated_kw, pc_code = _infer_rotor_and_pc(t_k, t_data, active_plant, pc_map)
        geo_list.append({
            'Turbine': t_k,
            'lat': lat_v,
            'lon': lon_v,
            'altitude_m': alt_v,
            'hub_height_m': hub_v,
            'total_hub_alt': alt_v + hub_v,
            'rotor_diameter_m': rot_d,
            'R_m': rot_d / 2.0,
            'Rated_kW': rated_kw,
            'Model': t_data.get('model', 'Vestas'),
            'Power_Curve': pc_code,
        })

    df_turb_geo = pd.DataFrame(geo_list)
    center_lat = float(df_turb_geo['lat'].mean())
    center_lon = float(df_turb_geo['lon'].mean())
    df_turb_geo['x_m'] = (df_turb_geo['lon'] - center_lon) * 111320.0 * np.cos(np.radians(center_lat))
    df_turb_geo['y_m'] = (df_turb_geo['lat'] - center_lat) * 110540.0
    return df_turb_geo, center_lat, center_lon


def compute_dominant_wind_directions(
    df_scada: pd.DataFrame,
    dir_col: str,
    power_col: Optional[List[str]] = None,
) -> Tuple[int, int]:
    """SCADA verisinden en çok üretim yapılan 1. ve 2. hakim rüzgar yönlerini hesaplar."""
    p1_dir_deg, p2_dir_deg = 35, 170
    if dir_col and dir_col in df_scada.columns:
        s_dir = df_scada[dir_col].dropna()
        if len(s_dir) > 0:
            counts, edges = np.histogram(s_dir, bins=36, range=(0, 360))
            sorted_idx = np.argsort(counts)[::-1]
            p1_dir_deg = int((edges[sorted_idx[0]] + edges[sorted_idx[0] + 1]) / 2)
            for idx in sorted_idx[1:]:
                deg = int((edges[idx] + edges[idx + 1]) / 2)
                if min(abs(deg - p1_dir_deg), 360 - abs(deg - p1_dir_deg)) > 45:
                    p2_dir_deg = deg
                    break

    act_pow_col = power_col[0] if power_col else None
    if dir_col and dir_col in df_scada.columns and act_pow_col and act_pow_col in df_scada.columns:
        df_valid_dir = df_scada[[dir_col, act_pow_col]].dropna()
        if not df_valid_dir.empty:
            dir_bin = (np.round(df_valid_dir[dir_col] / 5.0) * 5.0) % 360
            dir_pow_sum = df_valid_dir.groupby(dir_bin)[act_pow_col].sum()
            if not dir_pow_sum.empty:
                p1_dir_deg = int(dir_pow_sum.idxmax())
                other_dirs = dir_pow_sum[abs((dir_pow_sum.index - p1_dir_deg + 180) % 360 - 180) >= 60]
                if not other_dirs.empty:
                    p2_dir_deg = int(other_dirs.idxmax())
                else:
                    p2_dir_deg = int((p1_dir_deg + 180) % 360)
    return p1_dir_deg, p2_dir_deg


def compute_terrain_loss_by_turbine(
    df_scada: pd.DataFrame,
    time_col: str,
    wind_speed_col: Optional[List[str]],
    dir_col: str,
    sim_wind_dir: float,
) -> Dict[str, float]:
    """Seçili rüzgar yönünün ±15° sektöründeki SCADA farkından arazi engel oranını hesaplar."""
    terrain_loss_dict: Dict[str, float] = {}
    ws_col = wind_speed_col[0] if wind_speed_col else None
    if not (dir_col and dir_col in df_scada.columns and ws_col and ws_col in df_scada.columns):
        return terrain_loss_dict

    deg_min = (sim_wind_dir - 15) % 360
    deg_max = (sim_wind_dir + 15) % 360
    if deg_min < deg_max:
        sub_sec = df_scada[(df_scada[dir_col] >= deg_min) & (df_scada[dir_col] <= deg_max)]
    else:
        sub_sec = df_scada[(df_scada[dir_col] >= deg_min) | (df_scada[dir_col] <= deg_max)]

    farm_med_cur = df_scada.groupby(time_col)[ws_col].median() if time_col in df_scada.columns else None
    if not sub_sec.empty and farm_med_cur is not None:
        sub_med = farm_med_cur.reindex(sub_sec[time_col]).mean() if time_col in sub_sec.columns else sub_sec[ws_col].median()
        t_sec_deltas = sub_sec.groupby('Turbine')[ws_col].mean() - sub_med
        mean_sec_w = sub_sec[ws_col].mean()
        for t_name, d_v in t_sec_deltas.items():
            if d_v < 0 and mean_sec_w > 0:
                terrain_loss_dict[t_name] = min(0.35, float(abs(d_v) / mean_sec_w))
            else:
                terrain_loss_dict[t_name] = 0.0
    return terrain_loss_dict


def _interp_turbine_power(
    ws_val: float,
    pc_code_val: str,
    pc_curves: Dict[str, pd.DataFrame],
    turb_name: str,
    missing_pc_warnings: Set[str],
) -> float:
    if ws_val < 3.0 or ws_val > 25.0:
        return 0.0
    if pc_curves and pc_code_val and str(pc_code_val) in pc_curves:
        df_c = pc_curves[str(pc_code_val)]
        w_arr = df_c[df_c.columns[0]].values
        p_arr = df_c[df_c.columns[1]].values
        p_rated = float(np.nanmax(p_arr))
        return float(np.interp(ws_val, w_arr, p_arr, left=0.0, right=p_rated))
    missing_pc_warnings.add(f"{turb_name} ({pc_code_val or 'Tanımsız'})")
    return 0.0


def run_jensen_wake_simulation(
    df_turb_geo: pd.DataFrame,
    sim_wind_dir: float,
    sim_wind_speed: float,
    pc_curves: Dict[str, pd.DataFrame],
    terrain_loss_dict: Dict[str, float],
    include_terrain: bool = True,
    k_wake: float = 0.075,
    ct_val: float = 0.80,
) -> Tuple[pd.DataFrame, List[Dict[str, Any]], float, float, Set[str]]:
    """5 aşamalı N.O. Jensen + Katic RSS wake simülasyonunu çalıştırır."""
    u_x, u_y, n_x, n_y = wind_unit_vectors(sim_wind_dir)
    turb_geo_list = df_turb_geo.to_dict('records')
    gis_turbs = [r['Turbine'] for r in turb_geo_list]

    deficits_dict: Dict[str, List[float]] = {t: [] for t in gis_turbs}
    upstream_blockers: Dict[str, List[str]] = {t: [] for t in gis_turbs}
    wake_interaction_lines: List[Dict[str, Any]] = []

    n_turb = len(turb_geo_list)
    for i in range(n_turb):
        row_i = turb_geo_list[i]
        x_i, y_i, alt_i = row_i['x_m'], row_i['y_m'], row_i['total_hub_alt']
        r_m_i, rot_diam_i, t_name_i = row_i['R_m'], row_i['rotor_diameter_m'], row_i['Turbine']
        lat_i, lon_i = row_i['lat'], row_i['lon']

        for j in range(n_turb):
            if i == j:
                continue
            row_j = turb_geo_list[j]
            dx = row_j['x_m'] - x_i
            dy = row_j['y_m'] - y_i
            dist_downwind = dx * u_x + dy * u_y
            if dist_downwind <= 0:
                continue

            dz = row_j['total_hub_alt'] - alt_i
            dist_crosswind_horiz = abs(dx * n_x + dy * n_y)
            dist_crosswind_3d = float(np.sqrt(dist_crosswind_horiz**2 + dz**2))
            r_wake = r_m_i + k_wake * dist_downwind
            r_m_j = row_j['R_m']

            if dist_crosswind_3d <= (r_wake + r_m_j):
                deficit_base = (1.0 - np.sqrt(1.0 - ct_val)) / ((1.0 + (2.0 * k_wake * dist_downwind / rot_diam_i)) ** 2)
                if dist_crosswind_3d > (r_wake - r_m_j):
                    overlap_frac = (r_wake + r_m_j - dist_crosswind_3d) / (2.0 * r_m_j)
                    deficit = deficit_base * float(np.clip(overlap_frac, 0.10, 1.0))
                else:
                    deficit = deficit_base

                t_name_j = row_j['Turbine']
                deficits_dict[t_name_j].append(deficit)
                upstream_blockers[t_name_j].append(f"{t_name_i} (Δz:{dz:+.0f}m, -%{deficit*100:.1f})")
                wake_interaction_lines.append({
                    'src_lat': lat_i, 'src_lon': lon_i,
                    'tgt_lat': row_j['lat'], 'tgt_lon': row_j['lon'],
                    'src_t': t_name_i, 'tgt_t': t_name_j,
                    'deficit_pct': deficit * 100.0,
                    'dist_m': dist_downwind,
                    'dz_m': dz,
                })

    eff_speeds, wake_def_pcts, terrain_def_pcts, total_def_pcts = [], [], [], []
    powers_kw, blockers_str, diagnosis_str = [], [], []
    missing_pc_warnings: Set[str] = set()
    gross_power_kw = 0.0

    for row_t in turb_geo_list:
        t_k = row_t['Turbine']
        pc_t = row_t.get('Power_Curve', '')

        def_list = deficits_dict[t_k]
        tot_wake_def = min(float(np.sqrt(np.sum(np.square(def_list)))) if def_list else 0.0, 0.60)
        t_loss = terrain_loss_dict.get(t_k, 0.0) if include_terrain else 0.0
        tot_combined_def = min(float(np.sqrt(tot_wake_def**2 + t_loss**2)), 0.60)

        eff_v = sim_wind_speed * (1.0 - tot_combined_def)
        w_pct, t_pct, tot_pct = tot_wake_def * 100.0, t_loss * 100.0, tot_combined_def * 100.0

        p_out = _interp_turbine_power(eff_v, pc_t, pc_curves, t_k, missing_pc_warnings)
        gross_power_kw += _interp_turbine_power(sim_wind_speed, pc_t, pc_curves, t_k, missing_pc_warnings)

        eff_speeds.append(eff_v)
        wake_def_pcts.append(w_pct)
        terrain_def_pcts.append(t_pct)
        total_def_pcts.append(tot_pct)
        powers_kw.append(p_out)

        b_list = upstream_blockers[t_k]
        if b_list and t_pct > 3.0:
            blockers_str.append(f"{', '.join(b_list)} + 🏔️ Topoğrafik Vadi Engeli")
            diagnosis_str.append("🔴 Wake + 🏔️ Topoğrafik Engel")
        elif b_list:
            blockers_str.append(", ".join(b_list))
            diagnosis_str.append("🔴 Türbin Wake Gölgelemesi")
        elif t_pct > 4.0:
            blockers_str.append(f"🏔️ Topoğrafik Sırt/Vadi Engeli (-%{t_pct:.1f})")
            diagnosis_str.append("🏔️ Topoğrafik Arazi Engeli (Önü Açık)")
        else:
            blockers_str.append("— (Serbest Akım / Tepe Üstü)")
            diagnosis_str.append("🟢 Serbest Akım (Engelsiz)")

    df_sim = df_turb_geo.copy()
    df_sim['Eff_Wind_Speed'] = eff_speeds
    df_sim['Wake_Deficit_Pct'] = wake_def_pcts
    df_sim['Terrain_Deficit_Pct'] = terrain_def_pcts
    df_sim['Deficit_Pct'] = total_def_pcts
    df_sim['Power_kW'] = powers_kw
    df_sim['Blockers'] = blockers_str
    df_sim['Diagnosis'] = diagnosis_str

    net_power_kw = float(df_sim['Power_kW'].sum())
    return df_sim, wake_interaction_lines, gross_power_kw, net_power_kw, missing_pc_warnings


def compute_terrain_cross_section_and_radar(
    df_turb_geo: pd.DataFrame,
    sel_prof_turb: str,
    sim_wind_dir: float,
    prof_dist_m: float,
    k_wake: float = 0.075,
    ct_val: float = 0.80,
) -> Dict[str, Any]:
    """Seçili türbin için 360° çevre kotunu, 2B arazi enkesitini ve öncül wake konilerini hesaplar."""
    u_x, u_y, n_x, n_y = wind_unit_vectors(sim_wind_dir)
    t_prof_row = df_turb_geo[df_turb_geo['Turbine'] == sel_prof_turb].iloc[0]
    tx0, ty0 = float(t_prof_row['x_m']), float(t_prof_row['y_m'])
    t_base_alt = float(t_prof_row['altitude_m'])
    t_hub_alt = float(t_prof_row['total_hub_alt'])
    t_rot_r = float(t_prof_row['R_m'])

    all_x = df_turb_geo['x_m'].to_numpy()
    all_y = df_turb_geo['y_m'].to_numpy()
    all_alt = df_turb_geo['altitude_m'].to_numpy()

    c16_angles = np.linspace(0, 360, 16, endpoint=False)
    terrain_elev_16 = []
    for ang_deg in c16_angles:
        rad_a = np.radians(ang_deg)
        dists = np.sqrt((all_x - (tx0 + prof_dist_m * np.sin(rad_a)))**2 + (all_y - (ty0 + prof_dist_m * np.cos(rad_a)))**2)
        weights = 1.0 / np.maximum(dists, 50.0)**2
        terrain_elev_16.append(float(np.sum(weights * all_alt) / np.sum(weights)))

    prof_x = np.linspace(-prof_dist_m, prof_dist_m, 31)
    prof_y = []
    for dist_x in prof_x:
        dists_pt = np.sqrt((all_x - (tx0 + dist_x * u_x))**2 + (all_y - (ty0 + dist_x * u_y))**2)
        w_pt = 1.0 / np.maximum(dists_pt, 50.0)**2
        prof_y.append(float(np.sum(w_pt * all_alt) / np.sum(w_pt)))

    wake_upstream_info = []
    wake_cones_2d = []
    for r_other in df_turb_geo.to_dict('records'):
        if r_other['Turbine'] == sel_prof_turb:
            continue
        dx_o = r_other['x_m'] - tx0
        dy_o = r_other['y_m'] - ty0
        dz_o = r_other['total_hub_alt'] - t_hub_alt
        x_cs = dx_o * u_x + dy_o * u_y
        y_cs_horiz = abs(dx_o * n_x + dy_o * n_y)
        y_cs_3d = float(np.sqrt(y_cs_horiz**2 + dz_o**2))

        if abs(x_cs) <= (prof_dist_m * 1.15) and y_cs_horiz <= (r_other['rotor_diameter_m'] * 3.0) and x_cs < 0:
            dist_wake = abs(x_cs)
            o_rot_r = float(r_other['R_m'])
            r_wake_at_target = o_rot_r + k_wake * dist_wake
            if y_cs_3d <= (r_wake_at_target + t_rot_r):
                def_base = (1.0 - np.sqrt(1.0 - ct_val)) / ((1.0 + (2.0 * k_wake * dist_wake / r_other['rotor_diameter_m'])) ** 2)
                if y_cs_3d > (r_wake_at_target - t_rot_r):
                    overlap_f = (r_wake_at_target + t_rot_r - y_cs_3d) / (2.0 * t_rot_r)
                    deficit_val = def_base * float(np.clip(overlap_f, 0.10, 1.0))
                else:
                    deficit_val = def_base
                deficit_pct = deficit_val * 100.0
                o_hub = float(r_other['total_hub_alt'])
                o_name = str(r_other['Turbine'])
                wake_upstream_info.append({
                    'name': o_name,
                    'dist_m': dist_wake,
                    'lateral_m': y_cs_horiz,
                    'dz_m': dz_o,
                    'deficit_pct': deficit_pct,
                })
                wake_cones_2d.append({
                    'x_cs': x_cs,
                    'o_base': float(r_other['altitude_m']),
                    'o_hub': o_hub,
                    'o_rot_r': o_rot_r,
                    'r_wake_at_target': r_wake_at_target,
                    'name': o_name,
                    'deficit_pct': deficit_pct,
                })

    return {
        't_base_alt': t_base_alt,
        't_hub_alt': t_hub_alt,
        't_rot_r': t_rot_r,
        't_tip_alt': t_hub_alt + t_rot_r,
        'terrain_elev_16': terrain_elev_16,
        'prof_x': prof_x,
        'prof_y': prof_y,
        'wake_upstream_info': wake_upstream_info,
        'wake_cones_2d': wake_cones_2d,
    }
