"""
Turbine 2D Visualization Component
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Bu modül, rüzgar profili, wake gölgeleme ve arazi kesit grafiklerinde
kullanılan 2D rüzgar türbini (kule, makine dairesi, hub, aerodinamik kanatlar)
çizimini tekilleştirir. 4 farklı sayfadaki (~400 satır) kod tekrarını ortadan kaldırır.
"""

import plotly.graph_objects as go
from typing import Dict

TURBINE_VIZ_STYLES: Dict[str, Dict[str, float]] = {
    "wake": {
        "bw": 14.0,
        "tw": 6.0,
        "n_front": -10.0,
        "n_rear": 35.0,
        "nh": 5.0,
        "h_front": -30.0,
        "hx": -24.0,
        "b_w1": 8.0,
        "b_w2": 4.0,
        "b_w3": 5.0,
    },
    "profile": {
        "bw": 5.0,
        "tw": 2.8,
        "n_front": -4.0,
        "n_rear": 14.0,
        "nh": 3.6,
        "h_front": -10.5,
        "hx": -8.5,
        "b_w1": 3.0,
        "b_w2": 1.5,
        "b_w3": 2.0,
    },
}


def draw_turbine_2d(
    fig_target: go.Figure,
    x_p: float,
    z_b: float,
    z_h: float,
    r_r: float,
    turb_lbl: str,
    is_tgt: bool = False,
    is_wake: bool = False,
    def_pct: float = 0.0,
    style: str = "wake",
    **kwargs
) -> None:
    """
    Belirtilen Plotly go.Figure nesnesine 2D türbin geometrisini çizer.
    - style: 'wake' (RCA / Wake analizi için geniş ölçek) veya 'profile' (Rüzgar profili için kompakt ölçek).
    """
    s = TURBINE_VIZ_STYLES.get(style, TURBINE_VIZ_STYLES["wake"])

    if is_tgt:
        c_tower = '#0f172a'
        c_nac = '#0284c7'
        c_blade = '#38bdf8'
        c_hub = '#0369a1'
        t_title = f"{turb_lbl} (Hedef Türbin)"
    elif is_wake:
        c_tower = '#7f1d1d'
        c_nac = '#dc2626'
        c_blade = '#f87171'
        c_hub = '#991b1b'
        t_title = f"🚨 {turb_lbl} (Wake Kaynağı: -%{def_pct:.1f})"
    else:
        c_tower = '#334155'
        c_nac = '#64748b'
        c_blade = '#94a3b8'
        c_hub = '#475569'
        t_title = f"{turb_lbl}"

    # 1. Konik Kule Gövdesi (Tabanda geniş, tepede dar)
    bw, tw = s["bw"], s["tw"]
    fig_target.add_trace(go.Scatter(
        x=[x_p - bw, x_p - tw, x_p + tw, x_p + bw, x_p - bw],
        y=[z_b, z_h, z_h, z_b, z_b],
        mode='lines',
        fill='toself',
        fillcolor=c_tower,
        line=dict(color=c_tower, width=1.5),
        name=f'{turb_lbl} Kulesi',
        hoverinfo='skip',
        showlegend=False
    ))

    # 2. Makina Dairesi (Nacelle)
    n_front = x_p + s["n_front"]
    n_rear = x_p + s["n_rear"]
    nh = s["nh"]
    fig_target.add_trace(go.Scatter(
        x=[n_front, n_rear, n_rear, n_front, n_front],
        y=[z_h + nh, z_h + nh*0.8, z_h - nh*0.6, z_h - nh*0.8, z_h + nh],
        mode='lines',
        fill='toself',
        fillcolor=c_nac,
        line=dict(color='#0f172a', width=1.5),
        name=f'{t_title}',
        hovertemplate=f"<b>{t_title}</b><br>Göbek Kotu: <b>{z_h:.1f} m</b><br>Zemin Kotu: <b>{z_b:.1f} m</b><br>Rotor Çapı: <b>{r_r*2:.0f} m</b><extra></extra>",
        showlegend=(is_tgt or is_wake)
    ))

    # 3. Hub / Burun Konisi
    h_front = x_p + s["h_front"]
    fig_target.add_trace(go.Scatter(
        x=[n_front, h_front, n_front, n_front],
        y=[z_h + nh*0.9, z_h, z_h - nh*0.8, z_h + nh*0.9],
        mode='lines',
        fill='toself',
        fillcolor=c_hub,
        line=dict(color='#0f172a', width=1.5),
        name=f'{turb_lbl} Hub',
        hoverinfo='skip',
        showlegend=False
    ))

    # 4. Aerodinamik Kanatlar
    hx = x_p + s["hx"]
    b_w1, b_w2, b_w3 = s["b_w1"], s["b_w2"], s["b_w3"]

    # Üst Kanat
    fig_target.add_trace(go.Scatter(
        x=[hx, hx - b_w1, hx - b_w2, hx + b_w3, hx],
        y=[z_h + 2.5, z_h + r_r*0.35, z_h + r_r, z_h + r_r*0.35, z_h + 2.5],
        mode='lines',
        fill='toself',
        fillcolor=c_blade,
        line=dict(color='#0f172a', width=1.2),
        name=f'{turb_lbl} Üst Kanat',
        hoverinfo='skip',
        showlegend=False
    ))
    # Alt Kanat
    fig_target.add_trace(go.Scatter(
        x=[hx, hx - b_w1, hx - b_w2, hx + b_w3, hx],
        y=[z_h - 2.5, z_h - r_r*0.35, z_h - r_r, z_h - r_r*0.35, z_h - 2.5],
        mode='lines',
        fill='toself',
        fillcolor=c_blade,
        line=dict(color='#0f172a', width=1.2),
        name=f'{turb_lbl} Alt Kanat',
        hoverinfo='skip',
        showlegend=False
    ))
    # Rotor Düzlem Çizgisi
    fig_target.add_trace(go.Scatter(
        x=[hx, hx],
        y=[z_h - r_r, z_h + r_r],
        mode='lines+markers',
        marker=dict(size=5, color=c_hub),
        line=dict(color=c_hub, width=2, dash='dot'),
        name=f'{turb_lbl} Rotor Süpürme Alanı',
        hoverinfo='skip',
        showlegend=False
    ))

    # Uyarı Kutusu (Wake)
    if is_wake and def_pct > 0:
        fig_target.add_annotation(
            x=x_p,
            y=z_h + r_r + 15,
            text=f"🚨 <b>{turb_lbl}</b><br><span style='font-size:10px; color:#ef4444;'>Wake: -%{def_pct:.1f}</span>",
            showarrow=True,
            arrowhead=2,
            arrowsize=1,
            arrowwidth=2,
            arrowcolor="#ef4444",
            ax=0,
            ay=-30,
            bgcolor="#ffffff",
            bordercolor="#ef4444",
            borderwidth=1.5,
            borderpad=3,
            font=dict(size=11, color="#1e293b")
        )
