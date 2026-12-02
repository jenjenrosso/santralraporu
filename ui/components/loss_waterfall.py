"""
Loss Waterfall Component
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

from typing import Dict, Any
import plotly.graph_objects as go
import streamlit as st
from ui.theme.colors import BORUSAN_BLUE, POSITIVE_GREEN, DOWNTIME_RED


def create_waterfall_figure(metrics: Dict[str, Any]) -> go.Figure:
    """
    IEC 61400-26 uyumlu kayıp waterfall (şelale) Plotly figürünü oluşturur.
    """
    theo = float(metrics.get('total_possible_mwh', 0.0))
    prod_gross = float(metrics.get('total_gross_prod_mwh', metrics.get('total_production_mwh', 0.0)))
    prod = prod_gross
    down = float(metrics.get('total_lost_mwh', 0.0))
    micro_down = float(metrics.get('total_micro_down_mwh', 0.0))
    c_down = float(metrics.get('curtail_down_mwh', 0.0))
    c_der = float(metrics.get('curtail_derate_mwh', 0.0))
    curt_tot = float(metrics.get('total_curtail_mwh', 0.0))
    der = float(metrics.get('total_derate_mwh', 0.0))
    under = float(metrics.get('total_underperf_mwh', 0.0))
    over = float(metrics.get('total_overperf_mwh', 0.0))

    if theo <= 0:
        theo = prod + down + curt_tot + der + under - over

    # Adımlar
    x = ["Possible Power", "Arıza Duruşu", "Mikro Duruş", "YAT/Kısıntı", "Dahili Derate", "Underperf", "Overperf (Kazanç)", "Fiili Brüt Üretim"]
    y = [theo, -down, -micro_down, -(c_down + c_der), -der, -under, over, prod]
    measure = ["absolute", "relative", "relative", "relative", "relative", "relative", "relative", "total"]

    fig = go.Figure(go.Waterfall(
        name="Enerji Dengesi",
        orientation="v",
        measure=measure,
        x=x,
        textposition="outside",
        text=[f"{abs(v):,.1f} MWh" for v in y],
        y=y,
        connector={"line": {"color": "#94a3b8"}},
        decreasing={"marker": {"color": DOWNTIME_RED}},
        increasing={"marker": {"color": POSITIVE_GREEN}},
        totals={"marker": {"color": BORUSAN_BLUE}}
    ))

    fig.update_layout(
        title="<b>Enerji Dengesi ve Kayıp Waterfall Köprüsü</b>",
        font=dict(family="Segoe UI, sans-serif", size=12),
        margin=dict(l=30, r=30, t=50, b=40),
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)",
        yaxis=dict(title="Enerji (MWh)", showgrid=True, gridcolor="#f1f5f9"),
        xaxis=dict(tickangle=-15)
    )
    return fig


def render_loss_waterfall_chart(metrics: Dict[str, Any]) -> None:
    """Waterfall grafiğini Streamlit sayfasında render eder."""
    fig = create_waterfall_figure(metrics)
    st.plotly_chart(fig, width="stretch")
