"""
Filo Sektörel Üretim (Radar) Izgarası
"""
import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go


def render_radar_grid(
    df_scada_filtered: pd.DataFrame,
    turbines: list,
    p_col: str,
    d_col: str,
    _mapping: dict
):
    if not d_col:
        st.warning("SCADA verisinde Rüzgar Yönü (Wind Direction) sütunu bulunamadı.")
        return

    st.markdown("""
    <div style="background: #f8fafc; border-left: 4px solid #10b981; padding: 10px 16px; border-radius: 6px; margin-bottom: 15px; font-size: 13px; color: #1e293b;">
        🧭 <strong>16 Sektör Polar Üretim & Wake Gölgeleme Izgarası:</strong> 
        Her türbinin 16 pusula yönündeki üretim enerjisini (MWh) yan yana polar diyagramlarla inceleyin. 
        Önünde başka türbin olan veya tepe/vadi arkasında kalan yönlerdeki üretim daralmalarını anında kıyaslayın.
    </div>
    """, unsafe_allow_html=True)
    
    sectors_16_angles = np.linspace(0, 360, 16, endpoint=False)
    sectors_16_labels = ['K', 'KKY', 'KD', 'DKD', 'D', 'DGD', 'GD', 'GGD', 'G', 'GGB', 'GB', 'BGB', 'B', 'BNB', 'KB', 'KNB']
    
    _plant_rad = st.session_state.get('selected_plant') or 'default'
    sel_radar_turbs = st.multiselect(
        "Görüntülenecek Türbinler:",
        options=turbines,
        default=turbines,
        key=f"grid_radar_turb_selector_{_plant_rad}"
    )
    
    _df_rad_valid = df_scada_filtered[['Turbine', d_col, p_col]].dropna(subset=[d_col, p_col])
    if not _df_rad_valid.empty:
        _sec_all = (np.floor((_df_rad_valid[d_col].to_numpy(dtype=float) % 360.0 + 11.25) / 22.5).astype(int) % 16)
        _mwh_all = (
            pd.DataFrame({
                'Turbine': _df_rad_valid['Turbine'].to_numpy(),
                'Sec_Idx': _sec_all,
                p_col: np.clip(_df_rad_valid[p_col].to_numpy(dtype=float), 0.0, None),
            })
            .groupby(['Turbine', 'Sec_Idx'])[p_col]
            .sum() * (10.0 / 60.0) / 1000.0
        )
    else:
        _mwh_all = pd.Series(dtype=float)

    cols_wnd = st.columns(3)
    for idx, t_name in enumerate(sel_radar_turbs):
        with cols_wnd[idx % 3]:
            if _mwh_all.empty or t_name not in _mwh_all.index.get_level_values(0):
                st.caption(f"{t_name} için yön verisi yok.")
                continue
            mwh_by_sec = _mwh_all.loc[t_name]
            r_values = [max(0.0, float(mwh_by_sec.get(i, 0.0))) for i in range(16)]
            # Polar kapanması için ilk elemanı sona ekle
            r_closed = r_values + [r_values[0]]
            theta_closed = list(sectors_16_angles) + [sectors_16_angles[0]]
            
            total_mwh = sum(r_values)
            has_prod = total_mwh > 0.01
            r_max = max(r_values) if has_prod else 1.0
            
            fig_wnd = go.Figure()
            if has_prod:
                fig_wnd.add_trace(go.Scatterpolar(
                    r=r_closed,
                    theta=theta_closed,
                    mode='lines',
                    fill='toself',
                    fillcolor='rgba(16, 185, 129, 0.25)',
                    line=dict(color='#10b981', width=2.5),
                    hovertemplate="%{theta}°: <b>%{r:.1f} MWh</b><extra></extra>"
                ))
            else:
                fig_wnd.add_trace(go.Scatterpolar(
                    r=[0.0] * len(theta_closed),
                    theta=theta_closed,
                    mode='lines',
                    line=dict(color='#cbd5e1', width=1, dash='dot'),
                    hovertemplate="%{theta}°: <b>0.0 MWh (Üretim Yok)</b><extra></extra>"
                ))
            
            _badge_text = f"<b>Top: {total_mwh:,.0f} MWh</b>" if has_prod else "<b>Üretim Yok (Duruşta)</b>"
            _badge_fg = "#10b981" if has_prod else "#dc2626"
            _badge_bg = "#ecfdf5" if has_prod else "#fef2f2"
            fig_wnd.update_layout(
                title=dict(
                    text=f"<b>{t_name}</b> <span style='font-size:11px;color:#64748b;'>({_mapping.get(t_name, 'PC')})</span>",
                    x=0.05, y=0.96
                ),
                annotations=[
                    dict(
                        x=0.98, y=1.12, xref="paper", yref="paper",
                        text=_badge_text,
                        showarrow=False,
                        font=dict(color=_badge_fg, size=11),
                        bgcolor=_badge_bg, bordercolor=_badge_fg, borderwidth=1, borderpad=3
                    )
                ],
                polar=dict(
                    radialaxis=dict(visible=True, showticklabels=False, range=[0.0, r_max * 1.1]),
                    angularaxis=dict(direction="clockwise", rotation=90, tickmode='array', tickvals=sectors_16_angles, ticktext=sectors_16_labels)
                ),
                height=300,
                margin=dict(l=35, r=35, t=45, b=30),
                showlegend=False
            )
            st.plotly_chart(fig_wnd, width="stretch")
            
            if st.button(f"🔍 {t_name} Wake Simülatörüne Git ➔", key=f"btn_nav_wnd_grid_{_plant_rad}_{t_name}", width="stretch"):
                st.session_state['nav_page_target'] = "Rüzgar Analizi"
                st.session_state['ruzgar_tab_target'] = "🗺️ Topoğrafik Harita & Dinamik Wake Simülatörü [Deneysel Model]"
                st.session_state['sel_prof_turb'] = t_name
                st.session_state['sim_include_terrain'] = True
                st.rerun()
