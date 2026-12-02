"""
Plotly Chart Factory
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

import plotly.graph_objects as go
from typing import Dict, Any

def get_corporate_layout(
    title: str = "",
    xaxis_title: str = "",
    yaxis_title: str = "",
    height: int = 450,
    dark_mode: bool = False
) -> Dict[str, Any]:
    """Kurumsal standartlara uygun Plotly layout konfigürasyonu döndürür."""
    bg_color = "#0f172a" if dark_mode else "#ffffff"
    font_color = "#f8fafc" if dark_mode else "#1e293b"
    grid_color = "#334155" if dark_mode else "#f1f5f9"

    return dict(
        title=dict(text=title, font=dict(family="Arial, sans-serif", size=16, color=font_color)),
        xaxis=dict(
            title=xaxis_title,
            showgrid=True,
            gridcolor=grid_color,
            tickfont=dict(color=font_color)
        ),
        yaxis=dict(
            title=yaxis_title,
            showgrid=True,
            gridcolor=grid_color,
            tickfont=dict(color=font_color)
        ),
        plot_bgcolor=bg_color,
        paper_bgcolor=bg_color,
        font=dict(family="Arial, sans-serif", color=font_color),
        height=height,
        margin=dict(l=40, r=20, t=50, b=40)
    )

def create_styled_figure(
    title: str = "",
    xaxis_title: str = "",
    yaxis_title: str = "",
    height: int = 450,
    dark_mode: bool = False
) -> go.Figure:
    """Kurumsal stilde boş bir Plotly Figure üretir."""
    fig = go.Figure()
    layout = get_corporate_layout(
        title=title,
        xaxis_title=xaxis_title,
        yaxis_title=yaxis_title,
        height=height,
        dark_mode=dark_mode
    )
    fig.update_layout(**layout)
    return fig
