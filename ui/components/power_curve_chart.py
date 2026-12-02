"""
Power Curve Chart Component
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

from typing import Optional, Dict
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import streamlit as st
from ui.theme.colors import BORUSAN_BLUE, BORUSAN_ORANGE


from calculators.downsampling import lttb_downsample


def create_power_curve_figure(
    df_scada: pd.DataFrame,
    ws_col: str,
    pwr_col: str,
    theoretical_curve: Optional[Dict[float, float]] = None,
    turbine_id: Optional[str] = None
) -> go.Figure:
    """
    Ölçülen SCADA verileri ile teorik güç eğrisini kıyaslayan Plotly grafiğini üretir.
    LTTB (Largest Triangle Three Buckets) algoritmasıyla geometrik saçılım korunur.
    """
    fig = go.Figure()

    if df_scada is not None and not df_scada.empty and ws_col in df_scada.columns and pwr_col in df_scada.columns:
        # LTTB ile geometriyi koruyarak downsample et
        df_clean = df_scada[[ws_col, pwr_col]].dropna().sort_values(ws_col)
        if len(df_clean) > 3000:
            x_down, y_down = lttb_downsample(df_clean[ws_col].values, df_clean[pwr_col].values, threshold=3000)
        else:
            x_down, y_down = df_clean[ws_col].values, df_clean[pwr_col].values

        fig.add_trace(go.Scattergl(
            x=x_down,
            y=y_down,
            mode='markers',
            marker=dict(size=4, color='#94a3b8', opacity=0.4),
            name=f"SCADA Ölçüm ({turbine_id or 'Türbin'})"
        ))

        # Binning (0.5 m/s aralıklarla ortalama)
        df_clean['ws_bin'] = (df_clean[ws_col] * 2).round() / 2
        binned = df_clean.groupby('ws_bin')[pwr_col].mean().reset_index()

        fig.add_trace(go.Scatter(
            x=binned['ws_bin'],
            y=binned[pwr_col],
            mode='lines+markers',
            line=dict(color=BORUSAN_BLUE, width=3),
            name="Ortalama Ölçülen Güç"
        ))

    # Teorik OEM Eğrisi
    if theoretical_curve:
        ws_sorted = sorted(theoretical_curve.keys())
        pwr_sorted = [theoretical_curve[w] for w in ws_sorted]
        fig.add_trace(go.Scatter(
            x=ws_sorted,
            y=pwr_sorted,
            mode='lines',
            line=dict(color=BORUSAN_ORANGE, width=2.5, dash='dash'),
            name="Teorik / Garanti Eğri"
        ))

    fig.update_layout(
        title=f"<b>Güç Eğrisi Analizi</b> {f'- {turbine_id}' if turbine_id else ''}",
        xaxis=dict(title="Rüzgar Hızı (m/s)", range=[0, 25], showgrid=True, gridcolor="#f1f5f9"),
        yaxis=dict(title="Aktif Güç (kW)", showgrid=True, gridcolor="#f1f5f9"),
        font=dict(family="Segoe UI, sans-serif", size=12),
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
    )
    return fig


def render_power_curve_chart(
    df_scada: pd.DataFrame,
    ws_col: str,
    pwr_col: str,
    theoretical_curve: Optional[Dict[float, float]] = None,
    turbine_id: Optional[str] = None
) -> None:
    """Güç eğrisi grafiğini sayfada render eder."""
    fig = create_power_curve_figure(df_scada, ws_col, pwr_col, theoretical_curve, turbine_id)
    st.plotly_chart(fig, width="stretch")
