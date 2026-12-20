"""
Filo Pitch Açısı (0°-90°) Davranış Izgarası
"""
import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go


def _pitch_grid_fine_summary(fine_zone, pit_col_name):
    """4-9 m/s Fine Pitch özeti: veri yoksa 0.0 değil NaN + 'Veri Yok' rozeti döner."""
    if fine_zone is None or getattr(fine_zone, "empty", True):
        return float("nan"), "⚪ Veri Yok", "#64748b", "#f1f5f9"
    val = pd.to_numeric(fine_zone[pit_col_name], errors="coerce").mean()
    if pd.isna(val):
        return float("nan"), "⚪ Veri Yok", "#64748b", "#f1f5f9"
    val = float(val)
    if abs(val) <= 1.0:
        return val, "🟢 Optimal 0°", "#16a34a", "#f0fdf4"
    if abs(val) <= 2.5:
        return val, "🟡 Hafif Sapma", "#d97706", "#fef3c7"
    return val, "🔴 Erken Açılma / Ofset", "#dc2626", "#fee2e2"


def render_pitch_grid(
    df_scada_filtered: pd.DataFrame,
    turbines: list,
    w_col: str,
    p_col: str,
    _mapping: dict
):
    pitch_cols = [c for c in df_scada_filtered.columns if 'pitch' in c.lower() or 'kanat açısı' in c.lower()]
    pitch_avg_cols = [c for c in pitch_cols if 'std' not in c.lower() and 'min' not in c.lower() and 'max' not in c.lower()]
    pit_col_name = pitch_avg_cols[0] if pitch_avg_cols else (pitch_cols[0] if pitch_cols else None)
    
    if not pit_col_name:
        st.warning("SCADA verisinde Kanat Pitch Açısı sütunu bulunamadı.")
        return

    st.markdown("""
    <div style="background: #f8fafc; border-left: 4px solid #F47B20; padding: 10px 16px; border-radius: 6px; margin-bottom: 15px; font-size: 13px; color: #1e293b;">
        💡 <strong>Pitch Açısı (0° - 90°) Karşılaştırma Izgarası:</strong> 
        Tüm türbinlerin kanat açısı kontrolünü yan yana kıyaslayın. <strong>3 - 10 m/s</strong> (Fine Pitch) bölgesinde açının 
        <strong>0° civarında sabit kalması</strong> gerekir. 2.5° üzerine erken açılan kanatlar ciddi güç kaybına yol açar.
    </div>
    """, unsafe_allow_html=True)
    
    _plant_pit = st.session_state.get('selected_plant') or 'default'
    sel_pitch_turbs = st.multiselect(
        "Görüntülenecek Türbinler:",
        options=turbines,
        default=turbines,
        key=f"grid_pitch_turb_selector_{_plant_pit}"
    )
    
    _wbin_all = np.round(df_scada_filtered[w_col].to_numpy(dtype=float) * 2.0) / 2.0
    _m_pit = (_wbin_all >= 3.0) & (_wbin_all <= 20.0) & (df_scada_filtered[p_col].to_numpy(dtype=float) > 50.0)
    _df_pit_all = pd.DataFrame({
        'Turbine': df_scada_filtered['Turbine'].to_numpy()[_m_pit],
        'Wind_Bin': _wbin_all[_m_pit],
        pit_col_name: df_scada_filtered[pit_col_name].to_numpy()[_m_pit],
    })
    _pit_grouped = _df_pit_all.groupby(['Turbine', 'Wind_Bin'], sort=True)[pit_col_name].mean().reset_index()
    _pit_by_turb = {k: v for k, v in _pit_grouped.groupby('Turbine', sort=False)}

    cols_pit = st.columns(3)
    for idx, t_name in enumerate(sel_pitch_turbs):
        with cols_pit[idx % 3]:
            grp_pit = _pit_by_turb.get(t_name)
            if grp_pit is None or grp_pit.empty:
                st.caption(f"{t_name} için yeterli pitch verisi yok.")
                continue
            fine_zone = grp_pit[(grp_pit['Wind_Bin'] >= 4.0) & (grp_pit['Wind_Bin'] <= 9.0)]
            fine_pitch_avg, p_stat, p_clr, p_bg = _pitch_grid_fine_summary(fine_zone, pit_col_name)
                
            fig_pit = go.Figure()
            fig_pit.add_trace(go.Scatter(
                x=grp_pit['Wind_Bin'], y=grp_pit[pit_col_name],
                mode='lines+markers', name='Pitch Açısı (°)',
                line=dict(color='#8b5cf6', width=3),
                marker=dict(size=4),
                hovertemplate="%{x:.1f} m/s: <b>%{y:.2f}°</b>"
            ))
            # İdeal Fine Pitch Bandı (0° - 1.5°)
            fig_pit.add_hrect(y0=-0.5, y1=1.5, fillcolor="rgba(34, 197, 94, 0.15)", line_width=0, annotation_text="Optimum Pitch 0°", annotation_position="bottom right")
            
            fig_pit.update_layout(
                title=dict(
                    text=f"<b>{t_name}</b> <span style='font-size:11px;color:#64748b;'>({_mapping.get(t_name, 'PC')})</span>",
                    x=0.05, y=0.96
                ),
                annotations=[
                    dict(
                        x=0.98, y=1.12, xref="paper", yref="paper",
                        text=(
                            f"<b>Pitch 0: {fine_pitch_avg:+.1f}°</b>"
                            if pd.notna(fine_pitch_avg)
                            else "<b>Pitch 0: Veri Yok</b>"
                        ),
                        showarrow=False,
                        font=dict(color=p_clr, size=11),
                        bgcolor=p_bg, bordercolor=p_clr, borderwidth=1, borderpad=3
                    )
                ],
                height=300,
                margin=dict(l=50, r=25, t=45, b=38),
                xaxis=dict(showgrid=True, autorange=True, title="Rüzgar Hızı (m/s)"),
                yaxis=dict(showgrid=True, autorange=True, title="Pitch Açısı (°)"),
                hovermode="x unified"
            )
            st.plotly_chart(fig_pit, width="stretch")
            
            if st.button(f"🔍 {t_name} Pitch Analizine Git ➔", key=f"btn_nav_pit_grid_{t_name}", width="stretch"):
                st.session_state['nav_page_target'] = "📈 Performans ve Güç Eğrisi"
                st.session_state['perf_tab_target'] = "📐 Karşılaştırmalı Pitch Analizi"
                st.session_state['p_tgt_turb_sel'] = t_name
                st.rerun()
