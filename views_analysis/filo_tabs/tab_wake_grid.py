"""
Filo Topoğrafik & Wake Etkisi
"""
import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from calculators.wake import calculate_jensen_wake_deficit
from data_processor import calculate_iec_turbulence_metrics
from views.components.turbine_viz import draw_turbine_2d


def _pick_max_wake_turbine(df_turb_geo):
    """Özet bandı için gerçek en yüksek wake kaybına sahip türbini (sıralamadan bağımsız) döner."""
    if df_turb_geo is None or getattr(df_turb_geo, "empty", True) or "Wake_Deficit_Pct" not in getattr(df_turb_geo, "columns", []):
        return "Yok", 0.0
    _s = pd.to_numeric(df_turb_geo["Wake_Deficit_Pct"], errors="coerce").dropna()
    if _s.empty:
        return "Yok", 0.0
    _idx = _s.idxmax()
    _val = float(_s.loc[_idx])
    if _val > 0.5:
        return str(df_turb_geo.loc[_idx, "Turbine"]), _val
    return "Yok", _val


def render_wake_grid(
    df_scada_raw: pd.DataFrame,
    plant_meta: dict,
    active_plant: str,
    wind_col: list,
    d_col: str
):
    st.markdown("### 🌪️ Filo Topoğrafik & Wake Etkisi [Deneysel Model]")
    st.markdown("Seçilen rüzgar açısına göre her türbinin **3'lü analitik grafiğini (Rüzgar Doğrultusunda Arazi Enkesiti + 360° Çevre Radar Kotu + Sektörel Türbülans Gülü)** aynı anda inceleyin; türbinleri anlık wake gölgeleme kaybına göre dinamik olarak sıralayın.")

    def _set_grid_wind_dir(deg: int):
        st.session_state['grid_topo_wind_dir'] = deg

    p1_deg, p2_deg = 35, 170
    if d_col in df_scada_raw.columns:
        s_dir = df_scada_raw[d_col].dropna()
        if len(s_dir) > 0:
            counts, edges = np.histogram(s_dir, bins=36, range=(0, 360))
            sorted_idx = np.argsort(counts)[::-1]
            p1_deg = int((edges[sorted_idx[0]] + edges[sorted_idx[0]+1]) / 2)
            for idx in sorted_idx[1:]:
                deg = int((edges[idx] + edges[idx+1]) / 2)
                if min(abs(deg - p1_deg), 360 - abs(deg - p1_deg)) > 45:
                    p2_deg = deg
                    break

    c16_short = ['K', 'KKY', 'KD', 'DKD', 'D', 'DGD', 'GD', 'GGD', 'G', 'GGB', 'GB', 'BGB', 'B', 'BNB', 'KB', 'KNB']
    p1_str = c16_short[int(np.floor((float(p1_deg) % 360 + 11.25) / 22.5)) % 16]
    p2_str = c16_short[int(np.floor((float(p2_deg) % 360 + 11.25) / 22.5)) % 16]

    c_ctrl1, c_ctrl2, c_ctrl3, c_ctrl4 = st.columns([1.3, 1.1, 1.2, 1.0])
    
    with c_ctrl1:
        c_p1, c_p2 = st.columns(2)
        with c_p1:
            st.button(f"💨 1. Hakim ({p1_deg}° {p1_str})", key="btn_grid_p35", width="stretch", on_click=_set_grid_wind_dir, args=(p1_deg,))
        with c_p2:
            st.button(f"💨 2. Hakim ({p2_deg}° {p2_str})", key="btn_grid_p170", width="stretch", on_click=_set_grid_wind_dir, args=(p2_deg,))
                
        grid_sim_wind_dir = st.slider(
            "🧭 Rüzgar Geliş Yönü (°):",
            min_value=0, max_value=359, value=st.session_state.get('grid_topo_wind_dir', 35), step=1,
            key="grid_topo_wind_dir"
        )
        
    with c_ctrl2:
        sort_order = st.selectbox(
            "🔽 Dinamik Sıralama Ölçütü:",
            [
                "🔻 En Yüksek Wake Kaybı (Azalan)",
                "🔺 En Düşük Wake Kaybı (Artan)",
                "🏔️ Rotor Arazi Blokajı (Azalan)",
                "🔤 Türbin Adı (A-Z)"
            ],
            index=0,
            key="grid_topo_sort"
        )
        grid_prof_dist_m = st.select_slider(
            "📏 Çevre Tarama Yarıçapı:",
            options=[500, 1000, 1500, 2000],
            value=1000,
            format_func=lambda x: f"{x} metre",
            key="grid_topo_dist_m"
        )
        
    with c_ctrl3:
        filter_only_wake = st.checkbox(
            "🎯 Sadece Wake Gölgesinde Kalanlar (> %0)",
            value=False,
            key="grid_filter_only_wake"
        )
        display_limit_opt = st.selectbox(
            "📋 Gösterilecek Türbin Sayısı:",
            ["İlk 3 Türbin", "İlk 6 Türbin", "İlk 9 Türbin", "Tüm Türbinler"],
            index=1,
            key="grid_display_limit"
        )
        
    with c_ctrl4:
        c16_names_arr = ['K (0°)', 'KKY (22.5°)', 'KD (45°)', 'DKD (67.5°)', 'D (90°)', 'DGD (112.5°)', 'GD (135°)', 'GGD (157.5°)', 'G (180°)', 'GGB (202.5°)', 'GB (225°)', 'BGB (247.5°)', 'B (270°)', 'BNB (292.5°)', 'KB (315°)', 'KNB (337.5°)']
        sec_idx = int(np.floor((float(grid_sim_wind_dir) % 360 + 11.25) / 22.5)) % 16
        grid_sec_str = c16_names_arr[sec_idx]
        grid_opp_str = c16_names_arr[(sec_idx + 8) % 16]
        st.markdown(f"""
        <div style='background: rgba(2,132,199,0.08); border: 1px solid rgba(2,132,199,0.25); border-radius: 8px; padding: 10px 12px; font-size: 12px; color: #0369a1; text-align: center; margin-top: 5px;'>
            <b>Rüzgar Akışı:</b><br>
            <span style='font-size: 15px; font-weight: 800;'>{grid_sim_wind_dir}° ({grid_sec_str})</span><br>
            <span style='color: #64748b;'>{grid_sec_str} ➔ {grid_opp_str}</span>
        </div>
        """, unsafe_allow_html=True)
        
    # 2. VERİ HAZIRLIĞI VE GEOMETRİ
    from loaders.metadata_loader import canonical_turbine_code as _canon_wg
    geo_list = []
    for t_k, t_data in plant_meta.items():
        if not isinstance(t_data, dict):
            continue
        lat_v = float(t_data.get('latitude', 0.0))
        lon_v = float(t_data.get('longitude', 0.0))
        if lat_v != 0.0 and lon_v != 0.0:
            t_canon = _canon_wg(plant_meta, t_k) or str(t_k)
            alt_v = float(t_data.get('altitude_m', 500.0))
            hub_v = float(t_data.get('hub_height_m', 80.0))
            m_code = str(t_data.get('model', '')).lower()
            _rot_raw = t_data.get('rotor_diameter_m')
            if _rot_raw and float(_rot_raw) > 0:
                rot_d = float(_rot_raw)
            elif '112' in m_code or ('bandirma' in active_plant.lower() and int(''.join(filter(str.isdigit, t_canon)) or 0) >= 21):
                rot_d = 112.0
            else:
                rot_d = 90.0
            geo_list.append({
                'Turbine': t_canon,
                'lat': lat_v,
                'lon': lon_v,
                'altitude_m': alt_v,
                'hub_height_m': hub_v,
                'total_hub_alt': alt_v + hub_v,
                'rotor_diameter_m': rot_d,
                'R_m': rot_d / 2.0
            })
            
    df_turb_geo = pd.DataFrame(geo_list)
    
    if df_turb_geo.empty:
        st.warning("Türbin koordinat ve yükseklik verileri eksik. Topoğrafya ve Wake analizi yapılamıyor.")
        return

    center_lat = df_turb_geo['lat'].mean()
    center_lon = df_turb_geo['lon'].mean()
    df_turb_geo['x_m'] = (df_turb_geo['lon'] - center_lon) * 111320.0 * np.cos(np.radians(center_lat))
    df_turb_geo['y_m'] = (df_turb_geo['lat'] - center_lat) * 110540.0
    
    sim_rad = np.radians(grid_sim_wind_dir)
    u_x = np.sin(sim_rad)
    u_y = np.cos(sim_rad)
    k_wake = 0.04
    Ct_val = 0.78
    
    # 3. DİNAMİK WAKE VE TOPOĞRAFİK BLOKAJ HESAPLAMASI
    wake_def_list = []
    blockers_list = []
    blockage_list = []

    turb_geo_records = df_turb_geo.to_dict('records')
    n_tg = len(turb_geo_records)
    geo_x = df_turb_geo['x_m'].to_numpy()
    geo_y = df_turb_geo['y_m'].to_numpy()
    geo_alt = df_turb_geo['altitude_m'].to_numpy()
    
    for idx_tgt in range(n_tg):
        r_tgt = turb_geo_records[idx_tgt]
        t_hub = float(r_tgt['total_hub_alt'])
        t_rot = float(r_tgt['R_m'])
        t_bot = t_hub - t_rot
        tgt_x = r_tgt['x_m']
        tgt_y = r_tgt['y_m']
        
        # Topografik Blokaj
        pt_x_up = tgt_x - grid_prof_dist_m * u_x
        pt_y_up = tgt_y - grid_prof_dist_m * u_y
        dists_up = np.sqrt((geo_x - pt_x_up)**2 + (geo_y - pt_y_up)**2)
        w_up = 1.0 / np.maximum(dists_up, 50.0)**2
        up_elev = float(np.sum(w_up * geo_alt) / np.sum(w_up))
        b_m = max(0.0, up_elev - t_bot)
        blockage_pct = min(100.0, (b_m / t_rot) * 100.0)
        blockage_list.append(blockage_pct)
        
        # N.O. Jensen 3D Wake Gölgesi
        max_def_pct = 0.0
        blocker_name = "— (Serbest Akım)"
        
        for idx_src in range(n_tg):
            if idx_tgt == idx_src:
                continue
            r_src = turb_geo_records[idx_src]
            dx = tgt_x - r_src['x_m']
            dy = tgt_y - r_src['y_m']
            
            x_down = dx * u_x + dy * u_y
            if x_down > 0:  # r_tgt rüzgaraltında
                dz = t_hub - float(r_src['total_hub_alt'])
                y_cross = abs(-dx * u_y + dy * u_x)
                dist_3d = np.sqrt(y_cross**2 + dz**2)
                w_res = calculate_jensen_wake_deficit(
                    distance_downwind_m=x_down,
                    lateral_offset_m=dist_3d,
                    rotor_diameter_m=float(r_src['rotor_diameter_m']),
                    ct_val=Ct_val,
                    wake_decay_k=k_wake
                )
                d_pct = float(w_res.value) * 100.0
                if d_pct > max_def_pct:
                    max_def_pct = d_pct
                    blocker_name = f"{r_src['Turbine']} (-%{d_pct:.1f})"

        wake_def_list.append(max_def_pct)
        blockers_list.append(blocker_name)
        
    df_turb_geo['Wake_Deficit_Pct'] = wake_def_list
    df_turb_geo['Blockers'] = blockers_list
    df_turb_geo['Blockage_Pct'] = blockage_list
    
    # 4. SIRALAMA VE FİLTRELEME
    if "En Yüksek Wake" in sort_order:
        df_turb_geo = df_turb_geo.sort_values(by=['Wake_Deficit_Pct', 'Turbine'], ascending=[False, True])
    elif "En Düşük Wake" in sort_order:
        df_turb_geo = df_turb_geo.sort_values(by=['Wake_Deficit_Pct', 'Turbine'], ascending=[True, True])
    elif "Blokaj" in sort_order:
        df_turb_geo = df_turb_geo.sort_values(by=['Blockage_Pct', 'Turbine'], ascending=[False, True])
    else:
        df_turb_geo = df_turb_geo.sort_values(by=['Turbine'])
        
    if filter_only_wake:
        df_turb_geo = df_turb_geo[df_turb_geo['Wake_Deficit_Pct'] > 0.1]
        
    if "İlk 3" in display_limit_opt:
        limit_n = 3
    elif "İlk 6" in display_limit_opt:
        limit_n = 6
    elif "İlk 9" in display_limit_opt:
        limit_n = 9
    else:
        limit_n = len(df_turb_geo)
        
    df_display = df_turb_geo.head(limit_n)
    
    # Özet Durum Bandı
    total_affected = int((df_turb_geo['Wake_Deficit_Pct'] > 0.5).sum()) if not df_turb_geo.empty else 0
    # Sıralama kullanıcı tarafından değiştirilse bile özet gerçek maksimum wake kaybını gösterir
    max_wake_t, max_wake_val = _pick_max_wake_turbine(df_turb_geo)
    
    st.markdown(f"""
    <div style='background: #f8fafc; border: 1px solid #e2e8f0; border-left: 5px solid #0284c7; border-radius: 8px; padding: 10px 16px; margin: 12px 0 16px 0; font-size: 13px; color: #334155;'>
        🌪️ <b>{grid_sim_wind_dir}° ({grid_sec_str}) Rüzgarında Filo Durumu:</b> 
        Toplam <b>{len(df_turb_geo)}</b> türbinden <b>{total_affected}</b> tanesi komşularının wake gölgesindedir. 
        En çok etkilenen: <b>{max_wake_t}</b> (<b>-%{max_wake_val:.1f}</b> kayıp). 
        Şu an ızgarada <b>{len(df_display)}</b> türbin listelenmektedir.
    </div>
    """, unsafe_allow_html=True)
    
    # 5. TÜRBÜLANS VERİSİ HAZIRLIĞI
    w_col_cand = wind_col[0] if wind_col else None
    std_cands = [c for c in df_scada_raw.columns if ('stddev' in c.lower() or 'std' in c.lower()) and ('wind' in c.lower() or 'speed' in c.lower())]
    std_col_prof = std_cands[0] if std_cands else None
    
    prof_x = np.linspace(-grid_prof_dist_m, grid_prof_dist_m, 35)

    # 6. HER TÜRBİN İÇİN 3'LÜ ANALİZ KARTI
    for _, r_t in df_display.iterrows():
        t_name = r_t['Turbine']
        t_base_alt = float(r_t['altitude_m'])
        t_hub_alt = float(r_t['total_hub_alt'])
        t_rot_r = float(r_t['R_m'])
        t_tip_alt = t_hub_alt + t_rot_r
        w_def_pct = float(r_t['Wake_Deficit_Pct'])
        blk_pct = float(r_t['Blockage_Pct'])
        blocker_text = r_t['Blockers']
        
        wake_badge = f"<span style='background:#fee2e2; color:#991b1b; padding:3px 8px; border-radius:6px; font-weight:700; font-size:12px; margin-left:6px;'>🔴 -%{w_def_pct:.1f} Wake Kaybı (🚨 {blocker_text})</span>" if w_def_pct > 0.5 else "<span style='background:#dcfce7; color:#166534; padding:3px 8px; border-radius:6px; font-weight:700; font-size:12px; margin-left:6px;'>🟢 Serbest Akım (%0.0)</span>"
        blk_badge = f"<span style='background:#fef3c7; color:#92400e; padding:3px 8px; border-radius:6px; font-size:11px; margin-left:4px;'>🏔️ Arazi Blokajı: %{blk_pct:.0f}</span>" if blk_pct > 0 else ""
        
        with st.container():
            st.markdown(f"""
            <div style='background: white; border: 1px solid #cbd5e1; border-top: 4px solid #007BC0; border-radius: 10px; padding: 14px 16px; margin-bottom: 24px; box-shadow: 0 2px 8px rgba(0,0,0,0.04);'>
                <div style='display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; border-bottom: 1px solid #f1f5f9; padding-bottom: 8px;'>
                    <div>
                        <span style='font-size:18px; font-weight:900; color:#0f172a;'>🏭 {t_name}</span>
                        {wake_badge} {blk_badge}
                    </div>
                    <div style='font-size:12px; color:#64748b;'>
                        Zemin: <b>{t_base_alt:.0f}m</b> | Göbek: <b>{t_hub_alt:.0f}m</b> | Rotor: <b>{t_rot_r*2:.0f}m</b>
                    </div>
                </div>
            """, unsafe_allow_html=True)
            
            # --- GRAFİK 1: Rüzgar Doğrultusunda Arazi Enkesiti ---
            prof_y = []
            for dist_x in prof_x:
                pt_x = r_t['x_m'] + dist_x * u_x
                pt_y = r_t['y_m'] + dist_x * u_y
                dists_pt = np.sqrt((df_turb_geo['x_m'] - pt_x)**2 + (df_turb_geo['y_m'] - pt_y)**2)
                w_pt = 1.0 / np.maximum(dists_pt, 50.0)**2
                prof_y.append(float(np.sum(w_pt * df_turb_geo['altitude_m']) / np.sum(w_pt)))
                
            fig_cs = go.Figure()
            fig_cs.add_trace(go.Scatter(
                x=prof_x, y=prof_y,
                mode='lines', fill='tozeroy',
                fillcolor='rgba(100, 116, 139, 0.20)',
                line=dict(color='#334155', width=2.5),
                name='Arazi Yüzeyi', hovertemplate="Mesafe: %{x:+.0f} m<br>Kot: %{y:.1f} m<extra></extra>"
            ))
            
            # Sadece hedef türbine WAKE ETKİSİ OLAN türbinler
            for _, r_o in df_turb_geo.iterrows():
                if r_o['Turbine'] == t_name:
                    continue
                dx_o = r_o['x_m'] - r_t['x_m']
                dy_o = r_o['y_m'] - r_t['y_m']
                dz_o = float(r_o['total_hub_alt']) - t_hub_alt
                x_cs = dx_o * u_x + dy_o * u_y
                y_cs_horiz = abs(-dx_o * u_y + dy_o * u_x)
                y_cs_3d = np.sqrt(y_cs_horiz**2 + dz_o**2)
                
                if x_cs < 0 and abs(x_cs) <= (grid_prof_dist_m * 1.15):
                    o_hub = float(r_o['total_hub_alt'])
                    o_rot = float(r_o['R_m'])
                    dist_w = abs(x_cs)
                    r_w_tgt = o_rot + k_wake * dist_w
                    causes_w = (y_cs_3d <= (r_w_tgt + t_rot_r))
                    
                    if not causes_w:
                        continue
                        
                    d_base = (1.0 - np.sqrt(1.0 - Ct_val)) / ((1.0 + (2.0 * k_wake * dist_w / r_o['rotor_diameter_m'])) ** 2)
                    if y_cs_3d > (r_w_tgt - t_rot_r):
                        overlap = (r_w_tgt + t_rot_r - y_cs_3d) / (2.0 * t_rot_r)
                        d_pct = d_base * float(np.clip(overlap, 0.10, 1.0)) * 100.0
                    else:
                        d_pct = d_base * 100.0
                        
                    draw_turbine_2d(fig_cs, x_cs, float(r_o['altitude_m']), o_hub, o_rot, r_o['Turbine'], is_tgt=False, is_wake=True, def_pct=d_pct, style='profile')
                    
                    wake_poly_x = [x_cs, 0, 0, x_cs, x_cs]
                    wake_poly_y = [
                        o_hub + o_rot,
                        o_hub + r_w_tgt,
                        o_hub - r_w_tgt,
                        o_hub - o_rot,
                        o_hub + o_rot
                    ]
                    fig_cs.add_trace(go.Scatter(
                        x=wake_poly_x,
                        y=wake_poly_y,
                        mode='lines',
                        fill='toself',
                        fillcolor='rgba(239, 68, 68, 0.16)',
                        line=dict(color='rgba(239, 68, 68, 0.65)', width=1.5, dash='dash'),
                        name=f"{r_o['Turbine']} Wake Gölgesi",
                        hoverinfo='skip'
                    ))
                    fig_cs.add_annotation(
                        x=x_cs, y=o_hub + o_rot + 14,
                        text=f"<b>🚨 {r_o['Turbine']}</b><br><span style='font-size:9px;'>Wake: -%{d_pct:.1f}</span>",
                        showarrow=True, arrowhead=2, arrowsize=1, arrowwidth=1.5,
                        arrowcolor='#dc2626',
                        font=dict(size=10, color='#dc2626'),
                        bgcolor="rgba(255,255,255,0.90)",
                        bordercolor='#dc2626',
                        borderwidth=1,
                        borderpad=2
                    )
                    
            draw_turbine_2d(fig_cs, 0, t_base_alt, t_hub_alt, t_rot_r, t_name, is_tgt=True, style='profile')
            
            fig_cs.add_annotation(
                x=-grid_prof_dist_m * 0.50, y=max(prof_y + [t_tip_alt]) + 15,
                ax=-grid_prof_dist_m * 0.85, ay=max(prof_y + [t_tip_alt]) + 15,
                xref="x", yref="y", axref="x", ayref="y",
                showarrow=True, arrowhead=3, arrowsize=1.2, arrowwidth=2.0,
                arrowcolor="#10b981", text=f"Rüzgar ({grid_sim_wind_dir}°)",
                font=dict(size=10, color="#10b981", family="Arial Black")
            )
            
            fig_cs.update_layout(
                title=f"📈 {t_name} — Rüzgar Doğrultusunda Arazi Enkesiti ({grid_sim_wind_dir}° {grid_sec_str})",
                title_font=dict(size=13),
                xaxis=dict(title="Mesafe (m) [ < Geliş Yönü | Gidiş Yönü > ]", zeroline=True, zerolinecolor='#0284c7', gridcolor='#f1f5f9'),
                yaxis=dict(title="Rakım (m)", range=[max(0, min(prof_y) - 30), max(prof_y + [t_tip_alt]) + 50], gridcolor='#f1f5f9'),
                height=280, margin=dict(t=35, b=30, l=45, r=20), showlegend=False
            )
            st.plotly_chart(fig_cs, width="stretch", config={'displayModeBar': False})
            
            # --- ALT GRAFİKLER: Radar Kotu & Türbülans Gülü ---
            col_sub1, col_sub2 = st.columns(2)
            
            with col_sub1:
                c16_angles = np.linspace(0, 360, 16, endpoint=False)
                elev_16 = []
                for ang in c16_angles:
                    rad = np.radians(ang)
                    dx_p = grid_prof_dist_m * np.sin(rad)
                    dy_p = grid_prof_dist_m * np.cos(rad)
                    dists_to = np.sqrt((df_turb_geo['x_m'] - (r_t['x_m'] + dx_p))**2 + (df_turb_geo['y_m'] - (r_t['y_m'] + dy_p))**2)
                    w_to = 1.0 / np.maximum(dists_to, 50.0)**2
                    elev_16.append(float(np.sum(w_to * df_turb_geo['altitude_m']) / np.sum(w_to)))
                    
                fig_pol = go.Figure()
                fig_pol.add_trace(go.Scatterpolar(
                    r=elev_16, theta=c16_names_arr, fill='toself',
                    fillcolor='rgba(14, 165, 233, 0.20)', line=dict(color='#0284c7', width=2),
                    name='Arazi Kotu (m)', hovertemplate="<b>%{theta}</b>: %{r:.1f} m<extra></extra>"
                ))
                fig_pol.add_trace(go.Scatterpolar(
                    r=[t_base_alt]*16, theta=c16_names_arr, mode='lines',
                    line=dict(color='#64748b', width=1.2, dash='dash'), name='Zemin Kotu', hoverinfo='skip'
                ))
                fig_pol.add_trace(go.Scatterpolar(
                    r=[t_hub_alt]*16, theta=c16_names_arr, mode='lines',
                    line=dict(color='#dc2626', width=1.5, dash='dot'), name='Göbek Kotu', hoverinfo='skip'
                ))
                fig_pol.update_layout(
                    title=f"🧭 {t_name} — 360° Çevre Radar Kotu ({grid_prof_dist_m}m)",
                    title_font=dict(size=12),
                    polar=dict(
                        radialaxis=dict(visible=True, range=[max(0, min(elev_16 + [t_base_alt]) - 40), max(elev_16 + [t_tip_alt]) + 40], tickfont=dict(size=8)),
                        angularaxis=dict(direction='clockwise', period=16, rotation=90, tickfont=dict(size=8))
                    ),
                    height=280, margin=dict(t=35, b=15, l=25, r=25), showlegend=False
                )
                st.plotly_chart(fig_pol, width="stretch", config={'displayModeBar': False})
                
            with col_sub2:
                df_t_scada = df_scada_raw[df_scada_raw['Turbine'] == t_name]
                ti_res = calculate_iec_turbulence_metrics(
                    df_t_scada, wind_col=w_col_cand, std_col=std_col_prof, dir_col=d_col
                ) if (w_col_cand and std_col_prof) else {}
                
                sec_ti = ti_res.get('sector_ti')
                if sec_ti is not None and not sec_ti.empty:
                    fig_ti_p = go.Figure()
                    fig_ti_p.add_trace(go.Barpolar(
                        r=sec_ti['mean'], theta=sec_ti['Sector'],
                        name="Ortalama TI (%)", marker_color="#0284c7", opacity=0.75,
                        hovertemplate="Sektör: %{theta}<br>Ortalama TI: %{r:.1f}%<extra></extra>"
                    ))
                    fig_ti_p.add_trace(go.Scatterpolar(
                        r=sec_ti['p90'], theta=sec_ti['Sector'],
                        mode='lines+markers', name="90. Persentil TI (%)",
                        line=dict(color="#ea580c", width=2), marker=dict(size=5, symbol='diamond'),
                        hovertemplate="Sektör: %{theta}<br>90. Persentil: %{r:.1f}%<extra></extra>"
                    ))
                    fig_ti_p.update_layout(
                        title=f"🌪️ {t_name} — Sektörel Türbülans Gülü (Wake Tespiti)",
                        title_font=dict(size=12),
                        polar=dict(
                            radialaxis=dict(visible=True, range=[0, max(25, float(sec_ti['p90'].max() + 2))], tickfont=dict(size=8)),
                            angularaxis=dict(direction='clockwise', period=16, tickfont=dict(size=8))
                        ),
                        height=280, margin=dict(t=35, b=15, l=25, r=25), showlegend=False
                    )
                    st.plotly_chart(fig_ti_p, width="stretch", config={'displayModeBar': False})
                else:
                    st.info("Türbülans verisi hesaplanamadı.")
                    
            st.markdown("</div>", unsafe_allow_html=True)
