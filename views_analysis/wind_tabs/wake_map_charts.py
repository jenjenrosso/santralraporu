"""
GIS Wake Haritası, 2B Arazi Enkesiti ve Radar Görselleştirme Bileşenleri
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu
"""

from __future__ import annotations

from typing import Any, Dict, List
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from theme import render_section_header
from calculators.wake_simulator import (
    C16_NAMES,
    compass_sector_index,
    compute_terrain_cross_section_and_radar,
    wind_unit_vectors,
)


def render_gis_wake_map(
    df_turb_geo: pd.DataFrame,
    wake_interaction_lines: List[Dict[str, Any]],
    center_lat: float,
    center_lon: float,
    sim_wind_dir: float,
    sim_wind_speed: float,
    active_sector_str: str,
    active_plant_gis: str,
    show_wake_cones: bool,
    show_wake_lines: bool,
    k_wake: float = 0.075,
) -> None:
    """İnteraktif GIS Haritası (Wake Konileri, Etkileşim Okları, Nasel/Kanatlar ve Markerlar)."""
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header(f"🗺️ {active_plant_gis} — İnteraktif Wake ve Türbin Yerleşim Haritası ({sim_wind_dir}° {active_sector_str})")

    u_x, u_y, n_x, n_y = wind_unit_vectors(sim_wind_dir)
    fig_map = go.Figure()

    def m_to_ll(xm, ym):
        lat_out = center_lat + (ym / 110540.0)
        lon_out = center_lon + (xm / (111320.0 * np.cos(np.radians(center_lat))))
        return lat_out, lon_out

    _use_maplibre = hasattr(go, "Scattermap")
    _ScatterMapTrace = go.Scattermap if _use_maplibre else go.Scattermapbox

    if show_wake_cones:
        cone_length_m = 900.0
        for r_w in df_turb_geo.to_dict('records'):
            t_x, t_y, r_orig = r_w['x_m'], r_w['y_m'], r_w['R_m']
            r_end = r_orig + k_wake * cone_length_m
            p1 = m_to_ll(t_x + r_orig * n_x, t_y + r_orig * n_y)
            p2 = m_to_ll(t_x - r_orig * n_x, t_y - r_orig * n_y)
            p3 = m_to_ll(t_x + cone_length_m * u_x - r_end * n_x, t_y + cone_length_m * u_y - r_end * n_y)
            p4 = m_to_ll(t_x + cone_length_m * u_x + r_end * n_x, t_y + cone_length_m * u_y + r_end * n_y)

            fig_map.add_trace(_ScatterMapTrace(
                lat=[p1[0], p4[0], p3[0], p2[0], p1[0], None],
                lon=[p1[1], p4[1], p3[1], p2[1], p1[1], None],
                mode='lines',
                fill='toself',
                fillcolor='rgba(239, 68, 68, 0.12)',
                line=dict(color='rgba(239, 68, 68, 0.25)', width=1),
                hoverinfo='skip',
                showlegend=False,
            ))

    if show_wake_lines and wake_interaction_lines:
        for w_line in wake_interaction_lines:
            fig_map.add_trace(_ScatterMapTrace(
                lat=[w_line['src_lat'], w_line['tgt_lat'], None],
                lon=[w_line['src_lon'], w_line['tgt_lon'], None],
                mode='lines',
                line=dict(color='#dc2626', width=2),
                hoverinfo='skip',
                showlegend=False,
            ))

    nac_lats, nac_lons, blade_lats, blade_lons = [], [], [], []
    nacelle_length_m = 45.0
    for r_t in df_turb_geo.to_dict('records'):
        r_rad = r_t['R_m']
        tail_x = r_t['x_m'] - (nacelle_length_m * 0.6) * u_x
        tail_y = r_t['y_m'] - (nacelle_length_m * 0.6) * u_y
        hub_x = r_t['x_m'] + (nacelle_length_m * 0.4) * u_x
        hub_y = r_t['y_m'] + (nacelle_length_m * 0.4) * u_y
        tail_lat, tail_lon = m_to_ll(tail_x, tail_y)
        hub_lat, hub_lon = m_to_ll(hub_x, hub_y)
        nac_lats.extend([tail_lat, hub_lat, None])
        nac_lons.extend([tail_lon, hub_lon, None])

        b1_lat, b1_lon = m_to_ll(hub_x + r_rad * n_x, hub_y + r_rad * n_y)
        b2_lat, b2_lon = m_to_ll(hub_x - r_rad * n_x, hub_y - r_rad * n_y)
        blade_lats.extend([b1_lat, b2_lat, None])
        blade_lons.extend([b1_lon, b2_lon, None])

    fig_map.add_trace(_ScatterMapTrace(
        lat=nac_lats, lon=nac_lons, mode='lines',
        line=dict(color='#0f172a', width=5), name='Nasel Yönü',
        hoverinfo='skip', showlegend=False,
    ))
    fig_map.add_trace(_ScatterMapTrace(
        lat=blade_lats, lon=blade_lons, mode='lines',
        line=dict(color='#0284c7', width=3), name='Rotor Kanatları',
        hoverinfo='skip', showlegend=False,
    ))

    custom_data_turb = np.stack((
        df_turb_geo['Turbine'],
        df_turb_geo['Model'],
        df_turb_geo['total_hub_alt'],
        df_turb_geo['Eff_Wind_Speed'],
        df_turb_geo['Wake_Deficit_Pct'],
        df_turb_geo['Terrain_Deficit_Pct'],
        df_turb_geo['Deficit_Pct'],
        df_turb_geo['Power_kW'],
        df_turb_geo['Blockers'],
        df_turb_geo['Diagnosis'],
    ), axis=-1)

    fig_map.add_trace(_ScatterMapTrace(
        lat=df_turb_geo['lat'],
        lon=df_turb_geo['lon'],
        mode='markers+text',
        text=df_turb_geo['Turbine'],
        textposition='top center',
        textfont=dict(size=11, color='#0f172a', family='Arial Black'),
        marker=dict(
            size=14,
            color=df_turb_geo['Deficit_Pct'],
            colorscale='YlOrRd',
            cmin=0, cmax=30,
            showscale=True,
            colorbar=dict(title=dict(text="Toplam Kayıp (%)", side='right'), thickness=16, len=0.85),
        ),
        customdata=custom_data_turb,
        hovertemplate=(
            "<b>⚡ %{customdata[0]}</b> (%{customdata[1]})<br>"
            "🏔️ Toplam Rakım: <b>%{customdata[2]:.0f} m</b><br>"
            "🌬️ Serbest Hız (v₀): <b>" + f"{sim_wind_speed:.1f} m/s" + "</b><br>"
            "💨 Efektif Rüzgar Hızı: <b>%{customdata[3]:.2f} m/s</b><br>"
            "🔴 Türbin Wake Kaybı: <b>%%%{customdata[4]:.1f}</b><br>"
            "🏔️ Topoğrafik Engel: <b>%%%{customdata[5]:.1f}</b><br>"
            "💥 Toplam Hız Kaybı: <b>%%%{customdata[6]:.1f}</b><br>"
            "⚡ Üretilen Güç: <b>%{customdata[7]:,.0f} kW</b><br>"
            "🛡️ Engel Kaynağı: <b>%{customdata[8]}</b><br>"
            "📌 Teşhis: <b>%{customdata[9]}</b><extra></extra>"
        ),
        name='Türbinler',
    ))

    map_cfg = dict(
        center=dict(lat=center_lat, lon=center_lon),
        zoom=13.2,
        style='white-bg',
        layers=[{
            'below': 'traces',
            'sourcetype': 'raster',
            'source': ['https://a.tile.opentopomap.org/{z}/{x}/{y}.png'],
        }],
    )
    _map_layout_kwargs = {'map': map_cfg} if _use_maplibre else {'mapbox': map_cfg}
    fig_map.update_layout(height=600, margin=dict(t=20, b=20, l=10, r=10), showlegend=False, **_map_layout_kwargs)
    st.plotly_chart(fig_map, width="stretch")


def render_terrain_cross_section_and_radars(
    df_scada: pd.DataFrame,
    df_turb_geo: pd.DataFrame,
    wind_speed_col: List[str],
    dir_col: str,
    sim_wind_dir: float,
    active_sector_str: str,
    gis_turbs: List[str],
) -> None:
    """360° Arazi Enkesiti, Yükselti Radar Kotu, Türbülans Gülü ve Teşhis Özeti."""
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("🏔️ 360° Arazi Enkesiti ve Yükselti Profili (Terrain Cross-Section Radar)")

    if 'sel_prof_turb_sb' not in st.session_state or st.session_state['sel_prof_turb_sb'] not in gis_turbs:
        st.session_state['sel_prof_turb_sb'] = st.session_state.get('sel_prof_turb', gis_turbs[0])
        if st.session_state['sel_prof_turb_sb'] not in gis_turbs:
            st.session_state['sel_prof_turb_sb'] = gis_turbs[0]
        st.session_state['sel_prof_turb'] = st.session_state['sel_prof_turb_sb']

    cur_prof_idx = gis_turbs.index(st.session_state['sel_prof_turb_sb'])

    def on_prof_prev_click():
        c_idx = gis_turbs.index(st.session_state['sel_prof_turb_sb'])
        new_t = gis_turbs[(c_idx - 1) % len(gis_turbs)]
        st.session_state['sel_prof_turb_sb'] = new_t
        st.session_state['sel_prof_turb'] = new_t

    def on_prof_next_click():
        c_idx = gis_turbs.index(st.session_state['sel_prof_turb_sb'])
        new_t = gis_turbs[(c_idx + 1) % len(gis_turbs)]
        st.session_state['sel_prof_turb_sb'] = new_t
        st.session_state['sel_prof_turb'] = new_t

    def on_prof_select_change():
        st.session_state['sel_prof_turb'] = st.session_state['sel_prof_turb_sb']

    col_t_ctrl1, col_t_ctrl2 = st.columns([1.3, 1])
    with col_t_ctrl1:
        st.caption(f"İncelenecek Türbini Seçiniz ({cur_prof_idx + 1} / {len(gis_turbs)}):")
        c_prev, c_sel, c_next = st.columns([0.24, 0.52, 0.24])
        with c_prev:
            st.button("◀ Önceki", key="btn_prof_prev_turb", on_click=on_prof_prev_click, width="stretch")
        with c_sel:
            st.selectbox("Türbin Seç", options=gis_turbs, key="sel_prof_turb_sb", on_change=on_prof_select_change, label_visibility="collapsed")
        with c_next:
            st.button("Sonraki ▶", key="btn_prof_next_turb", on_click=on_prof_next_click, width="stretch")

    with col_t_ctrl2:
        st.caption("Çevre Tarama Yarıçapı (Mesafe):")
        prof_dist_m = st.select_slider(
            "Mesafe",
            options=[500, 1000, 1500, 2000],
            value=1000,
            format_func=lambda x: f"{x} metre",
            key="prof_dist_slider",
            label_visibility="collapsed",
        )

    sel_prof_turb = st.session_state['sel_prof_turb']
    cs_res = compute_terrain_cross_section_and_radar(df_turb_geo, sel_prof_turb, sim_wind_dir, prof_dist_m)
    t_base_alt = cs_res['t_base_alt']
    t_hub_alt = cs_res['t_hub_alt']
    t_rot_r = cs_res['t_rot_r']
    t_tip_alt = cs_res['t_tip_alt']
    terrain_elev_16 = cs_res['terrain_elev_16']
    prof_x = cs_res['prof_x']
    prof_y = cs_res['prof_y']
    wake_upstream_info = cs_res['wake_upstream_info']
    wake_cones_2d = cs_res['wake_cones_2d']

    # 1. ÜST GRAFİK: 2D Dağ/Vadi Enkesit Profili
    st.markdown(f"<h5 style='font-size: 14px; font-weight: 700; color: #1e293b; margin-bottom: 8px;'>📈 Rüzgar Doğrultusunda Arazi Enkesiti ({sim_wind_dir}° {active_sector_str})</h5>", unsafe_allow_html=True)
    fig_cs = go.Figure()
    fig_cs.add_trace(go.Scatter(
        x=prof_x, y=prof_y, mode='lines', fill='tozeroy',
        fillcolor='rgba(100, 116, 139, 0.22)', line=dict(color='#334155', width=3),
        name='Arazi Yüzeyi (Topografya)',
        hovertemplate="Mesafe: <b>%{x:+.0f} m</b><br>Arazi Kotu: <b>%{y:.1f} m</b><extra></extra>",
    ))

    from views.components.turbine_viz import draw_turbine_2d as _draw_turbine_2d
    def draw_turbine_2d(*args, **kwargs):
        kwargs.setdefault('style', 'profile')
        return _draw_turbine_2d(*args, **kwargs)

    wake_label_queue = []
    for wc in wake_cones_2d:
        draw_turbine_2d(fig_cs, wc['x_cs'], wc['o_base'], wc['o_hub'], wc['o_rot_r'], wc['name'], is_tgt=False, is_wake=True, def_pct=wc['deficit_pct'])
        fig_cs.add_trace(go.Scatter(
            x=[wc['x_cs'], 0, 0, wc['x_cs'], wc['x_cs']],
            y=[wc['o_hub'] + wc['o_rot_r'], wc['o_hub'] + wc['r_wake_at_target'], wc['o_hub'] - wc['r_wake_at_target'], wc['o_hub'] - wc['o_rot_r'], wc['o_hub'] + wc['o_rot_r']],
            mode='lines', fill='toself', fillcolor='rgba(239, 68, 68, 0.16)',
            line=dict(color='rgba(239, 68, 68, 0.65)', width=1.5, dash='dash'),
            name=f"🌪️ {wc['name']} ➔ {sel_prof_turb} Wake Gölgesi (-%{wc['deficit_pct']:.1f})",
            hoverinfo='skip',
        ))
        wake_label_queue.append({'x_cs': wc['x_cs'], 'y_tip': wc['o_hub'] + wc['o_rot_r'], 'name': wc['name'], 'deficit_pct': wc['deficit_pct']})

    wake_label_queue.sort(key=lambda item: item['x_cs'])
    placed_xs = []
    _STAGGER_AY = [-26, -68, -110, -152]
    _STAGGER_AX = [0, -52, 52, -85]
    for wl in wake_label_queue:
        near_cnt = sum(1 for px_val in placed_xs if abs(wl['x_cs'] - px_val) < max(160.0, prof_dist_m * 0.24))
        tier = near_cnt % len(_STAGGER_AY)
        placed_xs.append(wl['x_cs'])
        fig_cs.add_annotation(
            x=wl['x_cs'], y=wl['y_tip'] + 8, ax=_STAGGER_AX[tier], ay=_STAGGER_AY[tier],
            text=f"<b>🚨 {wl['name']}</b><br><span style='font-size:9px;'>Wake: -%{wl['deficit_pct']:.1f}</span>",
            showarrow=True, arrowhead=2, arrowsize=1, arrowwidth=1.5, arrowcolor='#dc2626',
            font=dict(size=10, color='#dc2626'), bgcolor="rgba(255,255,255,0.95)",
            bordercolor='#dc2626', borderwidth=1.2, borderpad=3,
        )

    draw_turbine_2d(fig_cs, 0, t_base_alt, t_hub_alt, t_rot_r, sel_prof_turb, is_tgt=True)
    fig_cs.add_annotation(
        x=-prof_dist_m * 0.55, y=max(prof_y + [t_tip_alt]) + 20,
        ax=-prof_dist_m * 0.90, ay=max(prof_y + [t_tip_alt]) + 20,
        xref="x", yref="y", axref="x", ayref="y",
        showarrow=True, arrowhead=3, arrowsize=1.5, arrowwidth=2.5, arrowcolor="#10b981",
        text=f"Rüzgar Akışı ({sim_wind_dir}°)", font=dict(size=11, color="#10b981", family="Arial Black"),
    )
    fig_cs.update_layout(
        xaxis=dict(title="Rüzgar Eksenel Mesafesi (m) [ < Geliş Yönü (Upwind) | Gidiş Yönü (Downwind) > ]", zeroline=True, zerolinecolor='#0284c7', zerolinewidth=2, gridcolor='#f1f5f9'),
        yaxis=dict(title="Rakım / Kot Yüksekliği (m)", range=[max(0, min(prof_y) - 40), max(prof_y + [t_tip_alt]) + 65], gridcolor='#f1f5f9'),
        height=380, margin=dict(t=30, b=40, l=40, r=20), legend=dict(orientation='h', y=-0.22, x=0.0),
    )
    st.plotly_chart(fig_cs, width="stretch")

    # 2. ALT GRAFİKLER: 360° Arazi Radar Kotu & Sektörel Türbülans Gülü
    st.markdown("<div style='margin-top: 15px;'></div>", unsafe_allow_html=True)
    col_pr1, col_pr2 = st.columns(2)
    with col_pr1:
        st.markdown(f"<h5 style='font-size: 14px; font-weight: 700; color: #1e293b; margin-bottom: 8px;'>🧭 {sel_prof_turb} — 360° Çevre Arazi Radar Kotu ({prof_dist_m}m)</h5>", unsafe_allow_html=True)
        fig_polar = go.Figure()
        fig_polar.add_trace(go.Scatterpolar(r=terrain_elev_16, theta=C16_NAMES, fill='toself', fillcolor='rgba(14, 165, 233, 0.20)', line=dict(color='#0284c7', width=2.5), name=f'{prof_dist_m}m Çevre Arazi Kotu (m)', hovertemplate="<b>%{theta}</b><br>Arazi Kotu: <b>%{r:.1f} m</b><extra></extra>"))
        fig_polar.add_trace(go.Scatterpolar(r=[t_base_alt] * 16, theta=C16_NAMES, mode='lines', line=dict(color='#64748b', width=1.5, dash='dash'), name=f'Zemin Kotu ({t_base_alt:.0f} m)', hoverinfo='skip'))
        fig_polar.add_trace(go.Scatterpolar(r=[t_hub_alt] * 16, theta=C16_NAMES, mode='lines', line=dict(color='#dc2626', width=2, dash='dot'), name=f'Göbek Kotu ({t_hub_alt:.0f} m)', hoverinfo='skip'))
        fig_polar.update_layout(
            polar=dict(radialaxis=dict(visible=True, range=[max(0, min(terrain_elev_16 + [t_base_alt]) - 60), max(terrain_elev_16 + [t_tip_alt]) + 60], tickfont=dict(size=10, color='#64748b')), angularaxis=dict(direction='clockwise', period=16, rotation=90)),
            height=380, margin=dict(t=30, b=20, l=30, r=30), legend=dict(orientation='h', y=-0.15, x=0.0),
        )
        st.plotly_chart(fig_polar, width="stretch")

    with col_pr2:
        st.markdown(f"<h5 style='font-size: 14px; font-weight: 700; color: #1e293b; margin-bottom: 8px;'>🌪️ {sel_prof_turb} — Sektörel Türbülans Gülü (Wake Tespiti)</h5>", unsafe_allow_html=True)
        df_prof_t = df_scada[df_scada['Turbine'] == sel_prof_turb]
        w_col_cand = wind_speed_col[0] if wind_speed_col else None
        std_cands = [c for c in df_scada.columns if ('stddev' in c.lower() or 'std' in c.lower()) and ('wind' in c.lower() or 'speed' in c.lower())]
        std_col_prof = std_cands[0] if std_cands else None
        from data_processor import calculate_iec_turbulence_metrics
        prof_ti_res = calculate_iec_turbulence_metrics(df_prof_t, wind_col=w_col_cand, std_col=std_col_prof, dir_col=dir_col) if (w_col_cand and std_col_prof) else {}
        sector_ti_prof = prof_ti_res.get('sector_ti')
        if sector_ti_prof is not None and not sector_ti_prof.empty:
            fig_ti_polar = go.Figure()
            fig_ti_polar.add_trace(go.Barpolar(r=sector_ti_prof['mean'], theta=sector_ti_prof['Sector'], name="Ortalama TI (%)", marker_color="#0284c7", opacity=0.75, hovertemplate="Sektör: <b>%{theta}</b><br>Ortalama TI: <b>%%{r:.1f}</b><extra></extra>"))
            fig_ti_polar.add_trace(go.Scatterpolar(r=sector_ti_prof['p90'], theta=sector_ti_prof['Sector'], mode='lines+markers', name="90. Persentil TI (%)", line=dict(color="#ea580c", width=2.5), marker=dict(size=6, symbol='diamond'), hovertemplate="Sektör: <b>%{theta}</b><br>90. Persentil: <b>%%{r:.1f}</b><extra></extra>"))
            fig_ti_polar.update_layout(
                polar=dict(radialaxis=dict(visible=True, range=[0, max(25, float(sector_ti_prof['p90'].max() + 2))], tickfont=dict(size=10, color='#64748b')), angularaxis=dict(direction='clockwise', period=16, rotation=90)),
                height=380, margin=dict(t=30, b=20, l=30, r=30), legend=dict(orientation='h', y=-0.15, x=0.0),
            )
            st.plotly_chart(fig_ti_polar, width="stretch")
        else:
            st.info(f"'{sel_prof_turb}' için SCADA yönsel türbülans verisi bulunamadı.")

    # Topoğrafik & Wake Teşhis Kartı
    upwind_idx = compass_sector_index(sim_wind_dir)
    upwind_elev = terrain_elev_16[upwind_idx]
    delta_elev = upwind_elev - t_hub_alt
    t_bottom_tip_alt = t_hub_alt - t_rot_r
    blocked_blade_m = max(0.0, upwind_elev - t_bottom_tip_alt)
    blocked_blade_pct = min(100.0, (blocked_blade_m / (t_rot_r * 2)) * 100.0)
    blocked_half_blade_pct = min(100.0, (blocked_blade_m / t_rot_r) * 100.0)

    if wake_upstream_info:
        wake_items_str = ", ".join([f"<strong>{w['name']}</strong> ({w['dist_m']:.0f}m önde, Yan kaçıklık: {w['lateral_m']:.0f}m, Kayıp: -%{w['deficit_pct']:.1f})" for w in wake_upstream_info])
        wake_diag_text = f"🌪️ <strong>Türbin Wake Gölgelemesi Tespit Edildi:</strong> {sel_prof_turb} türbini, {sim_wind_dir}° rüzgar açısında {wake_items_str} türbininin wake rüzgaraltı konisinde kalmaktadır. Efektif rüzgar hızı düşmektedir."
    else:
        wake_diag_text = f"✅ <strong>Doğrudan Türbin Wake Engeli Yok:</strong> {sim_wind_dir}° açısında {prof_dist_m}m menzilde {sel_prof_turb} türbinini doğrudan gölgeleyen öncül türbin bulunmamaktadır."

    if blocked_blade_pct > 0:
        blockage_text = f"🚨 <strong>Kısmi Arazi Blokajı:</strong> Rüzgarın geldiği doğrultudaki tepe, kanadın en alt uç kotunun ({t_bottom_tip_alt:.0f} m) <strong>{blocked_blade_m:.1f} m</strong> üzerindedir. Alt kanadın yaklaşık <strong>%{blocked_half_blade_pct:.0f}'lik kısmı</strong> engelin gölgesindedir."
    else:
        blockage_text = f"✅ <strong>Temiz Arazi Süpürme Alanı:</strong> Kanadın en alt uç kotu ({t_bottom_tip_alt:.0f} m), önündeki araziden daha yüksekte olup topoğrafik engelden aridir."

    c_diag_bg = "#fef2f2" if (wake_upstream_info or blocked_blade_pct > 5 or delta_elev > 10) else ("#f0fdf4" if delta_elev < -30 else "#f8fafc")
    c_diag_border = "#ef4444" if (wake_upstream_info or blocked_blade_pct > 5 or delta_elev > 10) else ("#16a34a" if delta_elev < -30 else "#0284c7")

    st.markdown(f"""
    <div style='background: {c_diag_bg}; border: 1px solid {c_diag_border}; border-left: 6px solid {c_diag_border}; border-radius: 8px; padding: 14px 18px; margin-top: 15px;'>
        <div style='font-size: 13.5px; line-height: 1.6; color: #0f172a;'>
            <div style='font-weight: 700; color: #1e293b; margin-bottom: 6px;'>🗺️ Topoğrafik ve Wake Teşhis Özeti ({sel_prof_turb} — {sim_wind_dir}° {active_sector_str} Rüzgarı):</div>
            <div>{wake_diag_text}</div>
            <div style='margin-top: 6px;'>• {blockage_text}</div>
            <div style='margin-top: 4px;'>• Rüzgarın geldiği doğrultudaki {prof_dist_m}m arazi kotu: <strong>{upwind_elev:.1f} m</strong> (Türbin Göbek Kotu: <strong>{t_hub_alt:.0f} m</strong>, Kot Farkı: <strong>{delta_elev:+.1f} m</strong>)</div>
            <div style='margin-top: 4px;'>• <strong>Mühendislik Yorumu:</strong> {'🛑 <strong>Yüksek Tepe/Sırt Engeli:</strong> Rüzgarın geldiği yöndeki sırtlar türbin göbeğinden daha yüksektir. Rüzgar akımı yukarı aşarak türbinde hız kaybı ve türbülans yaratır.' if delta_elev > 10 else ('🟢 <strong>Açık Sırt / Tepe Üstü:</strong> Türbin çevredeki araziden belirgin şekilde yüksektedir, sıkışma ve hızlanma (speed-up) etkisiyle laminer serbest rüzgar alır.' if delta_elev < -30 else '🟡 <strong>Düz / Hafif Eğimli Arazi:</strong> Topoğrafik engel etkisi düşüktür, türbin wake etkileşimleri baskındır.')}</div>
        </div>
    </div>
    """, unsafe_allow_html=True)


def render_wake_methodology_expander() -> None:
    st.markdown("<div style='margin-top: 14px;'></div>", unsafe_allow_html=True)
    with st.expander("📐 Wake & Topoğrafik Kayıp Hesaplama Metodolojisi (Model Varsayımları)", expanded=False):
        st.markdown(r"""
Bu ekrandaki **Brüt Potansiyel**, **Net Üretim**, **Santral Wake Kaybı** ve **Santral Wake Verimi** değerleri, seçili serbest rüzgar hızı ($v_0$) ve geliş açısı ($\theta$) için **5 aşamalı N.O. Jensen + Katic RSS** modeliyle hesaplanır:

1. **3B Jensen Wake Konisi ($k = 0.075$, $C_t = 0.80$):**
   Her öncül türbin $i$ ile rüzgaraltındaki hedef türbin $j$ arasındaki rüzgar doğrultusu mesafesi ($x$) ve 3B eksen kaçıklığı ($d_{3\text{D}} = \sqrt{d_{\text{yan}}^2 + \Delta z^2}$) hesaplanır. Wake konisi yarıçapı $R_{\text{wake}} = R_i + k \cdot x$ hedef rotora temas ediyorsa tekil rüzgar hızı düşüş oranı:
   $$\delta_{ij} = \frac{1 - \sqrt{1 - C_t}}{\left(1 + \dfrac{2 k x}{D_i}\right)^2} \times f_{\text{çakışma}}$$
   *(Kısmi örtüşmede $f_{\text{çakışma}} = \text{clip}\big(\frac{R_{\text{wake}} + R_j - d_{3\text{D}}}{2 R_j},\ 0.10,\ 1.0\big)$, tam örtüşmede $1.0$ alınır.)*

2. **Çoklu Wake Birleştirme (Katic RSS):**
   Bir türbini birden fazla öncül türbin gölgeliyorsa tekil hız kayıpları kareler toplamının kareköküyle birleştirilir (fiziksel tavan `%60`):
   $$\delta_{\text{wake}} = \min\left(0.60,\ \sqrt{\sum_i \delta_{ij}^2}\right)$$

3. **Topoğrafik Arazi Engeli *(opsiyonel — "Topoğrafik Engeli Dahil Et" seçiliyse)*:**
   Seçili rüzgar yönünün $\pm 15^\circ$ sektöründeki SCADA verisinden, türbinin ortalama rüzgar hızı santral medyanının altındaysa bağıl hız açığı $\delta_{\text{arazi}} = \min(0.35,\ |\Delta v| / \bar{v})$ hesaplanır ve wake ile RSS olarak birleştirilir:
   $$\delta_{\text{toplam}} = \min\left(0.60,\ \sqrt{\delta_{\text{wake}}^2 + \delta_{\text{arazi}}^2}\right)$$

4. **Efektif Rüzgar ve Resmi Güç Eğrisi İnterpolasyonu:**
   Her türbinin gördüğü efektif rüzgar $v_{\text{efektif}} = v_0 \cdot (1 - \delta_{\text{toplam}})$ olarak bulunur. Her türbinin kendi resmi güç eğrisinden (`PowerCurveMaster.xlsx`) hem **Brüt Güç** $P_i(v_0)$ hem de **Net Güç** $P_i(v_{\text{efektif}})$ interpole edilir.

5. **Santral Özet KPI Formülleri:**
   * **Brüt Potansiyel (MW):** $\sum_i P_i(v_0) / 1000$
   * **Net Üretim (MW):** $\sum_i P_i(v_{\text{efektif}}) / 1000$
   * **Santral Wake Kaybı (MW & %):** $\text{Brüt} - \text{Net}$ ve $\frac{\text{Brüt} - \text{Net}}{\text{Brüt}} \times 100$
   * **Santral Wake Verimi (%):** $\frac{\text{Net}}{\text{Brüt}} \times 100$

> **Mühendislik Notu (Deneysel Model Sınırları):**
> * İtme katsayısı sabit $C_t = 0.80$ alınır; nominal hızın üzerindeki ($> 13\text{–}14\text{ m/s}$) rüzgarlarda gerçek $C_t$ düştüğü için model hafif muhafazakâr (yüksek) kayıp verebilir.
> * **Topoğrafik Engeli Dahil Et** kutusu açıkken SCADA sektörel rüzgar farkı içinde gerçek wake etkisi de kısmen yer alabildiğinden, saf türbin-türbin wake kaybını görmek için bu kutu kapatılabilir.
> * Sonuçlar seçili tek $(v_0, \theta)$ senaryosu için **anlık güç (MW)** hesabıdır; yıllık ortalama AEP kaybı değildir.
        """)
