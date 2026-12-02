"""
Duval Üçgenleri (1, 2, 4, 5) Plotly İnteraktif Ternary Grafik Bileşeni
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu bileşen:
- Duval Üçgeni 1, 2, 4 ve 5 için gerçek renkli poligon dolguları üretir.
- Numune noktasını (pa, pb, pc) üçgen üzerinde vurgular.
- Tarayıcı RAM tüketimini ultra hafif tutar (vektörel poligonlar, döngüsüz).
"""

from typing import Any
import plotly.graph_objects as go
import streamlit as st

from services.dga.duval import (
    DUVAL1_POLYGONS,
    TRIANGLES_CONFIG,
    ZONE_META,
    DuvalTriangleResult,
)


def _hex_to_rgba(hex_code: str, alpha: float = 0.28) -> str:
    """Hex renk kodunu RGBA formatına çevirir."""
    hex_code = hex_code.lstrip("#")
    if len(hex_code) == 6:
        r = int(hex_code[0:2], 16)
        g = int(hex_code[2:4], 16)
        b = int(hex_code[4:6], 16)
        return f"rgba({r}, {g}, {b}, {alpha})"
    return f"rgba(149, 165, 166, {alpha})"


def build_duval1_figure(result: DuvalTriangleResult) -> go.Figure:
    """Duval Üçgeni 1 için Plotly Ternary Figürü oluşturur."""
    fig = go.Figure()

    # 1. Poligon bölgelerini çiz (Arka plan dolgusu)
    for zone_code, poly_list in DUVAL1_POLYGONS.items():
        meta = ZONE_META.get(zone_code, {"name": zone_code, "col": "#95a5a6"})
        fill_alpha = 0.58 if zone_code == "PD" else 0.32
        line_width = 2.2 if zone_code == "PD" else 1.2
        color_rgba = _hex_to_rgba(meta["col"], alpha=fill_alpha)
        border_col = meta["col"]

        for i, poly in enumerate(poly_list):
            if not poly:
                continue
            # Poligonu kapatmak için ilk noktayı sona ekle
            closed_poly = poly + [poly[0]]
            a_vals = [pt[0] for pt in closed_poly]
            b_vals = [pt[1] for pt in closed_poly]
            c_vals = [pt[2] for pt in closed_poly]

            fig.add_trace(go.Scatterternary(
                a=a_vals,
                b=b_vals,
                c=c_vals,
                mode="lines",
                fill="toself",
                fillcolor=color_rgba,
                line=dict(color=border_col, width=line_width),
                cliponaxis=False,
                name=meta["name"],
                legendgroup=zone_code,
                hoverinfo="text",
                text=f"<b>{meta['name']}</b>",
                showlegend=(i == 0)
            ))

    # 2. Numune Noktasını Çiz (Eğer geçerli bir nokta varsa)
    if result.point is not None:
        p = result.point
        marker_color = "#e74c3c" if result.is_applicable else "#7f8c8d"
        fig.add_trace(go.Scatterternary(
            a=[p.pa],
            b=[p.pb],
            c=[p.pc],
            mode="markers+text",
            marker=dict(
                size=15,
                color=marker_color,
                symbol="circle",
                line=dict(color="#ffffff", width=2.5)
            ),
            cliponaxis=False,
            text=[f"Numune ({result.zone})"],
            textposition="top center",
            name="Mevcut Numune",
            hoverinfo="text",
            hovertext=(
                f"<b>Numune Noktası</b><br>"
                f"% CH₄: {p.pa:.1f}%<br>"
                f"% C₂H₄: {p.pb:.1f}%<br>"
                f"% C₂H₂: {p.pc:.1f}%<br>"
                f"Bölge: {result.zone_name}"
            ),
            showlegend=True
        ))

    fig.update_layout(
        title=dict(
            text="<b>Duval Üçgeni 1</b> (Klasik Teşhis — IEC 60599 Ek B)",
            font=dict(size=15, color="#1e293b"),
            x=0.05
        ),
        ternary=dict(
            sum=100,
            aaxis=dict(title="% CH₄", min=0, linewidth=2, ticks="outside", tickcolor="#64748b"),
            baxis=dict(title="% C₂H₄", min=0, linewidth=2, ticks="outside", tickcolor="#64748b"),
            caxis=dict(title="% C₂H₂", min=0, linewidth=2, ticks="outside", tickcolor="#64748b"),
            bgcolor="#f8fafc"
        ),
        margin=dict(l=40, r=40, t=55, b=40),
        height=480,
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=-0.28,
            xanchor="center",
            x=0.5,
            font=dict(size=10)
        )
    )

    return fig


def build_extra_duval_figure(tri_key: str, result: DuvalTriangleResult) -> go.Figure:
    """Duval 2, 4 veya 5 için Plotly Ternary Figürü oluşturur."""
    cfg = TRIANGLES_CONFIG[tri_key]
    fig = go.Figure()

    zones_dict = cfg.get("zones", {})
    order = cfg.get("order", list(zones_dict.keys()))

    for zone_code in order:
        poly_list = zones_dict.get(zone_code, [])
        meta = ZONE_META.get(zone_code, {"name": zone_code, "col": "#95a5a6"})
        fill_alpha = 0.55 if zone_code == "PD" else 0.30
        line_width = 2.2 if zone_code == "PD" else 1.2
        color_rgba = _hex_to_rgba(meta["col"], alpha=fill_alpha)
        border_col = meta["col"]

        for i, poly in enumerate(poly_list):
            if not poly:
                continue
            closed_poly = poly + [poly[0]]
            a_vals = [pt[0] for pt in closed_poly]
            b_vals = [pt[1] for pt in closed_poly]
            c_vals = [pt[2] for pt in closed_poly]

            fig.add_trace(go.Scatterternary(
                a=a_vals,
                b=b_vals,
                c=c_vals,
                mode="lines",
                fill="toself",
                fillcolor=color_rgba,
                line=dict(color=border_col, width=line_width),
                cliponaxis=False,
                name=meta["name"],
                legendgroup=zone_code,
                hoverinfo="text",
                text=f"<b>{meta['name']}</b>",
                showlegend=(i == 0)
            ))

    # Numune noktası
    if result.point is not None:
        p = result.point
        marker_color = "#e74c3c" if result.is_applicable else "#7f8c8d"
        fig.add_trace(go.Scatterternary(
            a=[p.pa],
            b=[p.pb],
            c=[p.pc],
            mode="markers+text",
            marker=dict(
                size=15,
                color=marker_color,
                symbol="circle",
                line=dict(color="#ffffff", width=2.5)
            ),
            cliponaxis=False,
            text=[f"Numune ({result.zone})"],
            textposition="top center",
            name="Mevcut Numune",
            hoverinfo="text",
            hovertext=(
                f"<b>Numune Noktası</b><br>"
                f"{cfg['axes'][0]}: {p.pa:.1f}%<br>"
                f"{cfg['axes'][1]}: {p.pb:.1f}%<br>"
                f"{cfg['axes'][2]}: {p.pc:.1f}%<br>"
                f"Bölge: {result.zone_name}"
            ),
            showlegend=True
        ))

    fig.update_layout(
        title=dict(
            text=f"<b>{cfg['title']}</b>",
            font=dict(size=14, color="#1e293b"),
            x=0.05
        ),
        ternary=dict(
            sum=100,
            aaxis=dict(title=cfg["axes"][0], min=0, linewidth=2, ticks="outside"),
            baxis=dict(title=cfg["axes"][1], min=0, linewidth=2, ticks="outside"),
            caxis=dict(title=cfg["axes"][2], min=0, linewidth=2, ticks="outside"),
            bgcolor="#f8fafc"
        ),
        margin=dict(l=35, r=35, t=55, b=35),
        height=450,
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=-0.25,
            xanchor="center",
            x=0.5,
            font=dict(size=10)
        )
    )

    return fig


def _render_triangle_summary_card(result: DuvalTriangleResult, gate_passed: bool):
    """Herhangi bir Duval üçgeni için sağ sütun teşhis özeti ve % koordinat kartını çizer."""
    st.markdown(f"#### {result.title} Özeti")
    if not gate_passed:
        st.markdown(
            f"""
            <div style="background:#f0fdf4; border-left:4px solid #16a34a; padding:14px; border-radius:6px; margin-bottom:15px;">
                <div style="font-size:12px; color:#15803d; font-weight:700;">IEC 60599 §6.1 SEVİYE KAPISI</div>
                <div style="font-size:17px; font-weight:700; color:#166534; margin:4px 0;">🟢 Normal — Eşik Altı (Arıza Teşhisi Uygulanmaz)</div>
                <div style="font-size:12px; color:#334155;">Gaz konsantrasyonları tipik normal sınırların altında olduğu için Duval bölgesi ({result.zone}) arıza göstergesi olarak değerlendirilmez.</div>
            </div>
            """,
            unsafe_allow_html=True
        )
    else:
        st.markdown(
            f"""
            <div style="background:#f8fafc; border-left:4px solid {result.color}; padding:14px; border-radius:6px; margin-bottom:15px;">
                <div style="font-size:13px; color:#64748b; font-weight:600;">TEŞHİS BÖLGESİ</div>
                <div style="font-size:18px; font-weight:700; color:{result.color}; margin:4px 0;">{result.zone_name}</div>
                <div style="font-size:12px; color:#475569;">{result.status_note}</div>
            </div>
            """,
            unsafe_allow_html=True
        )

    if result.point is not None:
        p = result.point
        st.markdown(
            f"""
            **Üçgen Gaz Yüzdeleri:**
            - **{result.axes[0]}:** `{p.pa:.2f} %`
            - **{result.axes[1]}:** `{p.pb:.2f} %`
            - **{result.axes[2]}:** `{p.pc:.2f} %`
            - **Toplam Karışım:** `{result.total_gas:.2f} ppm`
            """
        )
    else:
        st.info("İlgili 3 gazın toplamı 0 ppm olduğundan oran hesaplanamadı.")


def render_duval_section(dga_res: Any):
    """Duval sekmesi görünümü."""
    st.markdown("### 📐 Duval Üçgenleri Analizi")

    c1, c2 = st.columns([1.2, 0.8])
    with c1:
        fig1 = build_duval1_figure(dga_res.duval1)
        st.plotly_chart(fig1, width="stretch")

    with c2:
        _render_triangle_summary_card(dga_res.duval1, dga_res.gate_passed)

    st.markdown("---")
    st.markdown("#### 🔍 Ek Duval Üçgenleri (Özel Durum Teşhisleri)")

    is_oltc = str(getattr(dga_res, "source", "main") or "main").lower() == "oltc"
    extra_defs = []
    if is_oltc:
        extra_defs.append(("Duval 2 (OLTC)", "T2", dga_res.duval2, "ℹ️ **Uygulanabilirlik:** Kademe Değiştirici (OLTC) yağ numunesi aktif olduğu için gösterilmektedir."))
    extra_defs.append(("Duval 4 (Düşük Sıcaklık)", "T4", dga_res.duval4, "ℹ️ **Uygulanabilirlik:** Duval 1 sonucu PD, T1 veya T2 olduğunda düşük sıcaklık ayrımı (stray gassing) için önerilir."))
    extra_defs.append(("Duval 5 (Termal & Karbonlaşma)", "T5", dga_res.duval5, "ℹ️ **Uygulanabilirlik:** Duval 1 sonucu T2 veya T3 olduğunda termal arıza ve karbonlaşma ayrımı için önerilir."))

    tabs = st.tabs([d[0] for d in extra_defs])
    for tab_obj, (t_label, t_key, t_res, t_note) in zip(tabs, extra_defs):
        with tab_obj:
            st.caption(t_note)
            if t_key in ("T4", "T5"):
                st.caption("⚪ **Not:** Grafikteki beyaz alanlar CIGRE TB 771 standardı gereği **ND (Tanımsız Bölge)** olup, bu koordinatlarda tanımlı bir arıza modeli bulunmamaktadır.")
            tc1, tc2 = st.columns([1.2, 0.8])
            with tc1:
                st.plotly_chart(build_extra_duval_figure(t_key, t_res), width="stretch")
            with tc2:
                _render_triangle_summary_card(t_res, dga_res.gate_passed)
