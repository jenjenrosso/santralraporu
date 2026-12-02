"""
Kurumsal Rapor Stüdyosu — Veri Toplama & Çoklu Format (PDF / İnteraktif HTML / Excel) Motoru.

Mimari İlkeler:
- Tek hesaplama geçişi (Single Pass): Seçili santral + tarih + bloklar için bir kez
  `ReportBundle` üretilir; PDF, İnteraktif HTML ve Excel çıktıları aynı veriden üretilir.
- Sunucu Güvenliği (Windows Server 2016 / 4 GB RAM):
  * PDF grafikleri Chrome/Kaleido yerine `matplotlib (Agg)` + `ReportLab` ile üretilir.
  * Ağır ham SCADA dosyaları yalnızca `tech_wind_rose` seçilirse kolon projeksiyonu ile
    okunur ve hemen `gc.collect()` ile bellekten serbest bırakılır.
  * Seçili dönemde verisi eksik olan santraller proaktif olarak `warnings` listesinde raporlanır.
"""
from __future__ import annotations

import html as _html
import io
import logging
import os
import re
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import plotly.graph_objects as go
import plotly.io as pio


logger = logging.getLogger(__name__)

# Kurumsal Renk Paleti (Borusan EnBW)
NAVY = "#0F2D59"
BLUE = "#007BC0"
ORANGE = "#F47B20"
GREEN = "#10B981"
RED = "#DC2626"
AMBER = "#F59E0B"
SLATE = "#475569"

KNOWN_CAPACITIES_MW: Dict[str, float] = {
    "balabanli": 96.8,
    "bandirma": 91.05,
    "fuat": 33.9,
    "harmanlik": 55.2,
    "kartaldagi": 65.55,
    "kiyikoy": 100.0,
    "koru": 55.05,
    "mut": 55.2,
    "pelit": 82.6,
    "saros": 148.5,
    "aksu": 11.62,
    "yedigol": 27.27,
}





# ==============================================================================
# EXPORTER 1: KURUMSAL PDF (ReportLab + Matplotlib Agg — Sıfır Chrome/Kaleido)
# ==============================================================================
def _render_matplotlib_png(chart_spec: Dict[str, Any], title: str) -> bytes:
    ctype = chart_spec.get("type")
    fig, ax = plt.subplots(figsize=(7.6, 3.4), dpi=150)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("#F8FAFC")

    if ctype == "bar":
        x = [str(v) for v in chart_spec["x"]]
        y = [float(v) for v in chart_spec["y"]]
        ax.bar(x, y, color=chart_spec.get("color", BLUE), edgecolor="none", width=0.62)
        ax.set_ylabel(chart_spec.get("ylabel", ""), fontsize=8.5, color=NAVY)
        ax.tick_params(axis="x", labelsize=7.5, rotation=32)
    elif ctype == "grouped_bar":
        x = [str(v) for v in chart_spec["x"]]
        series = chart_spec["series"]
        idx = np.arange(len(x))
        w = 0.78 / max(1, len(series))
        for si, s in enumerate(series):
            offset = (si - (len(series) - 1) / 2.0) * w
            ax.bar(idx + offset, [float(v) for v in s["y"]], width=w, label=s["name"], color=s.get("color", BLUE))
        ax.set_xticks(idx)
        ax.set_xticklabels(x, fontsize=7.5, rotation=28, ha="right")
        ax.set_ylabel(chart_spec.get("ylabel", ""), fontsize=8.5, color=NAVY)
        ax.legend(fontsize=7.5, frameon=False, loc="upper right")
    elif ctype == "hbar":
        y_lbl = [str(v)[:32] for v in chart_spec["y"]]
        x_val = [float(v) for v in chart_spec["x"]]
        ax.barh(y_lbl, x_val, color=chart_spec.get("color", ORANGE), height=0.65)
        ax.set_xlabel(chart_spec.get("xlabel", ""), fontsize=8.5, color=NAVY)
        ax.tick_params(axis="y", labelsize=7.5)
    elif ctype == "waterfall":
        x = [str(v) for v in chart_spec["x"]]
        y = [float(v) for v in chart_spec["y"]]
        measures = chart_spec.get("measure", ["relative"] * len(y))
        running = 0.0
        bottoms, heights, cols = [], [], []
        for val, m in zip(y, measures):
            if m == "absolute":
                bottoms.append(0.0); heights.append(val); cols.append(BLUE); running = val
            elif m == "total":
                bottoms.append(0.0); heights.append(val); cols.append(NAVY)
            else:
                if val >= 0:
                    bottoms.append(running); heights.append(val); cols.append(GREEN)
                else:
                    bottoms.append(running + val); heights.append(abs(val)); cols.append(RED)
                running += val
        ax.bar(x, heights, bottom=bottoms, color=cols, width=0.58)
        ax.set_ylabel(chart_spec.get("ylabel", ""), fontsize=8.5, color=NAVY)
        ax.tick_params(axis="x", labelsize=7.5, rotation=22)

    ax.set_title(title, fontsize=9.5, fontweight="bold", color=NAVY, pad=8)
    ax.grid(axis="y" if ctype != "hbar" else "x", linestyle="--", alpha=0.35, color="#94A3B8")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    return buf.getvalue()


def _find_corporate_logo_path() -> Optional[str]:
    """Kurumsal yatay Borusan EnBW logosunun mutlak yolunu döner."""
    proj_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for rel in ("assets/borusan_enbw_logo.jpg", "assets/borusan_enbw_logo_original.jpg"):
        cand = os.path.join(proj_root, rel)
        if os.path.exists(cand):
            return cand
    return None


def export_bundle_to_pdf(bundle: Dict[str, Any]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import HRFlowable, Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from utils.font_resolver import register_reportlab_fonts

    font_reg, font_bold, _ = register_reportlab_fonts()
    meta = bundle["meta"]
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=1.5 * cm, rightMargin=1.5 * cm, topMargin=1.5 * cm, bottomMargin=1.6 * cm
    )

    styles = getSampleStyleSheet()
    s_corp_r = ParagraphStyle("BCorpR", parent=styles["Normal"], fontName=font_bold, fontSize=12.5, leading=15, textColor=colors.HexColor(NAVY), alignment=TA_RIGHT)
    s_corp_sub = ParagraphStyle("BCorpSub", parent=styles["Normal"], fontName=font_reg, fontSize=8.3, leading=11.5, textColor=colors.HexColor(SLATE), alignment=TA_RIGHT)
    s_title = ParagraphStyle("BTitle", parent=styles["Title"], fontName=font_bold, fontSize=16.5, leading=20, textColor=colors.HexColor(NAVY), alignment=0, spaceBefore=10, spaceAfter=3)
    s_blue_sub = ParagraphStyle("BBlueSub", parent=styles["Normal"], fontName=font_reg, fontSize=10.5, leading=14, textColor=colors.HexColor(BLUE), spaceAfter=10)
    s_meta = ParagraphStyle("BMeta", parent=styles["Normal"], fontName=font_reg, fontSize=8.5, leading=12.5, textColor=colors.HexColor("#334155"))
    s_sec = ParagraphStyle("BSec", parent=styles["Heading2"], fontName=font_bold, fontSize=11.2, leading=14, textColor=colors.HexColor(NAVY), spaceBefore=12, spaceAfter=5)
    s_warn = ParagraphStyle("BWarn", parent=styles["Normal"], fontName=font_reg, fontSize=8.2, leading=11, textColor=colors.HexColor("#92400E"), backColor=colors.HexColor("#FEF3C7"), borderPadding=6, spaceAfter=6)
    s_cell = ParagraphStyle("BCell", parent=styles["Normal"], fontName=font_reg, fontSize=7.4, leading=9.2)
    s_hdr = ParagraphStyle("BHdr", parent=styles["Normal"], fontName=font_bold, fontSize=7.6, leading=9.5, textColor=colors.white)

    story = []

    # 1. Kurumsal Antet (Sol: Borusan EnBW Logosu | Sağ: BORUSAN ENBW ENERJİ başlık bloğu)
    logo_path = _find_corporate_logo_path()
    if logo_path:
        try:
            from PIL import Image as PILImage
            with PILImage.open(logo_path) as im:
                aspect = im.size[0] / max(1, im.size[1])
            logo_w = 5.5 * cm
            logo_h = logo_w / aspect
            logo_flow = RLImage(logo_path, width=logo_w, height=logo_h)
        except Exception:
            logo_flow = Paragraph("<b>BORUSAN | EnBW</b>", ParagraphStyle("FallbackLogo", fontName=font_bold, fontSize=13, textColor=colors.HexColor(NAVY)))
    else:
        logo_flow = Paragraph("<b>BORUSAN | EnBW</b>", ParagraphStyle("FallbackLogo", fontName=font_bold, fontSize=13, textColor=colors.HexColor(NAVY)))

    right_hdr = [
        Paragraph("BORUSAN ENBW ENERJİ", s_corp_r),
        Paragraph("Santral İşletme &amp; Operasyon — Performans ve Güvenilirlik Değerlendirmesi", s_corp_sub),
        Paragraph("Kurumsal Teknik ve Operasyonel Raporlama Standardı", s_corp_sub),
    ]
    hdr_tbl = Table([[logo_flow, right_hdr]], colWidths=[6.2 * cm, 11.8 * cm])
    hdr_tbl.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(hdr_tbl)
    story.append(HRFlowable(width="100%", thickness=3.0, color=colors.HexColor(NAVY), spaceAfter=6))

    # 2. Büyük Kurumsal Başlık & Mavi Alt Başlık
    plants_str = ", ".join(meta["plants"]) if len(meta["plants"]) <= 6 else f"Seçili Filo ({len(meta['plants'])} Santral)"
    title_upper = meta["title"].replace("i", "İ").replace("ı", "I").upper()
    story.append(Paragraph(_html.escape(title_upper), s_title))
    story.append(Paragraph(
        f"{_html.escape(plants_str)} — Performans, Arıza ve Operasyonel Değerlendirme Raporu",
        s_blue_sub,
    ))

    # 3. Kurumsal Özet Bilgi Kartı
    meta_box = Table(
        [[Paragraph(
            f"<b>Kapsam:</b> {_html.escape(', '.join(meta['plants']))}<br/>"
            f"<b>Analiz Dönemi:</b> {meta['start_date']} – {meta['end_date']} ({meta['period_days']} Gün) &nbsp;&nbsp;|&nbsp;&nbsp; "
            f"<b>Rapor Bölümü:</b> {len(bundle.get('sections', []))} Adet &nbsp;&nbsp;|&nbsp;&nbsp; "
            f"<b>Hazırlayan:</b> {_html.escape(meta['generated_by'])} ({meta['generated_at']})",
            s_meta,
        )]],
        colWidths=[18.0 * cm],
    )
    meta_box.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
        ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#CBD5E1")),
        ("LINEBEFORE", (0, 0), (0, -1), 3.0, colors.HexColor(BLUE)),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(meta_box)
    story.append(Spacer(1, 8))

    if bundle.get("warnings"):
        w_html = "<b>Veri Kapsamı Notları:</b><br/>" + "<br/>".join(f"• {_html.escape(w)}" for w in bundle["warnings"][:8])
        story.append(Paragraph(w_html, s_warn))

    for sec in bundle.get("sections", []):
        story.append(Paragraph(f"{_html.escape(sec['group'])} — {_html.escape(sec['title'])}", s_sec))

        if sec.get("kpis"):
            k_items = sec["kpis"]
            rows_k = []
            for idx in range(0, len(k_items), 4):
                chunk = k_items[idx:idx + 4]
                row_cells = [Paragraph(f"<font size=7 color='#64748b'>{_html.escape(k)}</font><br/><b><font size=10 color='{NAVY}'>{_html.escape(v)}</font></b>", s_cell) for k, v in chunk]
                while len(row_cells) < 4:
                    row_cells.append(Paragraph("", s_cell))
                rows_k.append(row_cells)
            kt = Table(rows_k, colWidths=[4.5 * cm] * 4)
            kt.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
                ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#CBD5E1")),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#E2E8F0")),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ]))
            story.append(kt)
            story.append(Spacer(1, 6))

        if sec.get("chart_spec"):
            try:
                png_bytes = _render_matplotlib_png(sec["chart_spec"], sec["title"])
                story.append(RLImage(io.BytesIO(png_bytes), width=17.8 * cm, height=7.9 * cm))
                story.append(Spacer(1, 5))
            except Exception as exc:
                logger.warning("PDF grafik çizilemedi (%s): %s", sec["id"], exc)

        df_t = sec.get("table_df")
        if df_t is not None and not df_t.empty:
            df_show = df_t.head(30).copy()
            cols_t = list(df_show.columns)[:10]
            data_t = [[Paragraph(_html.escape(str(c)), s_hdr) for c in cols_t]]
            for _, r in df_show[cols_t].iterrows():
                data_t.append([Paragraph(_html.escape(str(v) if pd.notna(v) else "—"), s_cell) for v in r.values])
            col_w = (18.0 * cm) / max(1, len(cols_t))
            tbl = Table(data_t, colWidths=[col_w] * len(cols_t), repeatRows=1)
            tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(NAVY)),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ]))
            story.append(tbl)
            story.append(Spacer(1, 8))

    def _footer(canvas, _doc):
        canvas.saveState()
        # Alt çizgi ve sayfa bilgisi
        canvas.setStrokeColor(colors.HexColor("#CBD5E1"))
        canvas.setLineWidth(0.5)
        canvas.line(1.5 * cm, 1.25 * cm, A4[0] - 1.5 * cm, 1.25 * cm)
        canvas.setFont(font_reg, 7.5)
        canvas.setFillColor(colors.HexColor("#64748B"))
        canvas.drawString(1.5 * cm, 0.85 * cm, f"Borusan EnBW Enerji | {meta['title']} | {meta['start_date']} – {meta['end_date']}")
        canvas.drawRightString(A4[0] - 1.5 * cm, 0.85 * cm, f"Sayfa {_doc.page}")
        # 2. sayfadan itibaren ince üst antet satırı
        if _doc.page > 1:
            canvas.line(1.5 * cm, A4[1] - 1.15 * cm, A4[0] - 1.5 * cm, A4[1] - 1.15 * cm)
            canvas.drawString(1.5 * cm, A4[1] - 0.95 * cm, f"{meta['generated_at']}")
            canvas.drawRightString(A4[0] - 1.5 * cm, A4[1] - 0.95 * cm, f"BORUSAN ENBW ENERJİ — {meta['title']}")
        canvas.restoreState()

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


# ==============================================================================
# EXPORTER 2: İNTERAKTİF HTML (Canlı Plotly Grafikleri — Tek Dosya)
# ==============================================================================
def _build_plotly_fig(chart_spec: Dict[str, Any], title: str) -> go.Figure:
    ctype = chart_spec.get("type")
    fig = go.Figure()
    if ctype == "bar":
        fig.add_bar(x=chart_spec["x"], y=chart_spec["y"], name=chart_spec.get("name", ""), marker_color=chart_spec.get("color", BLUE))
        fig.update_yaxes(title_text=chart_spec.get("ylabel", ""))
    elif ctype == "grouped_bar":
        for s in chart_spec["series"]:
            fig.add_bar(x=chart_spec["x"], y=s["y"], name=s["name"], marker_color=s.get("color", BLUE))
        fig.update_layout(barmode="group")
        fig.update_yaxes(title_text=chart_spec.get("ylabel", ""))
    elif ctype == "hbar":
        fig.add_bar(x=chart_spec["x"], y=chart_spec["y"], orientation="h", name=chart_spec.get("name", ""), marker_color=chart_spec.get("color", ORANGE))
        fig.update_xaxes(title_text=chart_spec.get("xlabel", ""))
    elif ctype == "waterfall":
        fig.add_trace(go.Waterfall(
            x=chart_spec["x"],
            y=chart_spec["y"],
            measure=chart_spec.get("measure"),
            decreasing={"marker": {"color": RED}},
            increasing={"marker": {"color": GREEN}},
            totals={"marker": {"color": NAVY}},
            textposition="outside",
            text=[f"{v:+,.0f}" if m == "relative" else f"{v:,.0f}" for v, m in zip(chart_spec["y"], chart_spec.get("measure", []))],
        ))
        fig.update_yaxes(title_text=chart_spec.get("ylabel", ""))
    fig.update_layout(
        title=dict(text=title, font=dict(size=14, color=NAVY)),
        template="plotly_white",
        height=370,
        margin=dict(l=30, r=20, t=48, b=30),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1.0),
    )
    return fig


def export_bundle_to_html(bundle: Dict[str, Any]) -> bytes:
    meta = bundle["meta"]
    plants_str = ", ".join(meta["plants"])
    parts: List[str] = []
    first_plotly = True

    for sec in bundle.get("sections", []):
        sec_html = [f'<section class="card"><h2>{_html.escape(sec["group"])} — {_html.escape(sec["title"])}</h2>']
        if sec.get("kpis"):
            sec_html.append('<div class="kpi-grid">')
            for k, v in sec["kpis"]:
                sec_html.append(f'<div class="kpi"><div class="kpi-l">{_html.escape(k)}</div><div class="kpi-v">{_html.escape(v)}</div></div>')
            sec_html.append("</div>")
        if sec.get("chart_spec"):
            fig = _build_plotly_fig(sec["chart_spec"], sec["title"])
            inc_js = "cdn" if first_plotly else False
            first_plotly = False
            sec_html.append(pio.to_html(fig, full_html=False, include_plotlyjs=inc_js))
        df_t = sec.get("table_df")
        if df_t is not None and not df_t.empty:
            sec_html.append('<div class="tbl-wrap">' + df_t.to_html(index=False, classes="rep-table", border=0, na_rep="—") + "</div>")
        sec_html.append("</section>")
        parts.append("\n".join(sec_html))

    warn_html = ""
    if bundle.get("warnings"):
        items = "".join(f"<li>{_html.escape(w)}</li>" for w in bundle["warnings"])
        warn_html = f'<div class="warn-box"><strong>⚠️ Veri Kapsamı Notları</strong><ul>{items}</ul></div>'

    logo_tag = '<div style="font-size:20px;font-weight:800;color:#0F2D59;">BORUSAN | EnBW</div>'
    logo_path = _find_corporate_logo_path()
    if logo_path:
        try:
            import base64
            b64 = base64.b64encode(open(logo_path, "rb").read()).decode("ascii")
            logo_tag = f'<img src="data:image/jpeg;base64,{b64}" alt="Borusan EnBW Enerji" style="height:44px;width:auto;display:block;" />'
        except Exception:
            pass

    title_upper = meta["title"].replace("i", "İ").replace("ı", "I").upper()
    full_html = f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{_html.escape(meta['title'])} — Borusan EnBW Enerji</title>
<style>
  body {{ font-family: 'Segoe UI', system-ui, sans-serif; background: #f1f5f9; color: #0f172a; margin: 0; padding: 24px; }}
  .container {{ max-width: 1220px; margin: 0 auto; background: #fff; padding: 28px 34px; border-radius: 12px; box-shadow: 0 4px 20px rgba(15,45,89,0.08); }}
  .letterhead {{ display: flex; justify-content: space-between; align-items: center; padding-bottom: 12px; border-bottom: 4px solid {NAVY}; margin-bottom: 16px; gap: 16px; flex-wrap: wrap; }}
  .lh-right {{ text-align: right; }}
  .lh-brand {{ font-size: 18px; font-weight: 800; color: {NAVY}; letter-spacing: 0.4px; }}
  .lh-sub {{ font-size: 12px; color: #475569; margin-top: 2px; }}
  .report-title {{ font-size: 24px; font-weight: 800; color: {NAVY}; margin: 0 0 4px 0; letter-spacing: 0.2px; }}
  .report-subtitle {{ font-size: 14.5px; font-weight: 500; color: {BLUE}; margin: 0 0 14px 0; }}
  .meta-box {{ background: #f8fafc; border: 1px solid #cbd5e1; border-left: 4px solid {BLUE}; border-radius: 8px; padding: 10px 14px; font-size: 12.5px; color: #334155; margin-bottom: 18px; }}
  .warn-box {{ background: #fef3c7; border-left: 4px solid #d97706; padding: 12px 16px; border-radius: 8px; margin-bottom: 16px; font-size: 13px; color: #92400e; }}
  .warn-box ul {{ margin: 6px 0 0 18px; padding: 0; }}
  .card {{ background: #fff; border-radius: 10px; padding: 16px 20px; margin-bottom: 18px; border: 1px solid #e2e8f0; }}
  .card h2 {{ margin: 0 0 14px 0; font-size: 15.5px; color: {NAVY}; border-bottom: 2px solid #e2e8f0; padding-bottom: 6px; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; margin-bottom: 14px; }}
  .kpi {{ background: #f8fafc; border: 1px solid #e2e8f0; border-top: 3px solid {BLUE}; border-radius: 8px; padding: 10px 12px; }}
  .kpi-l {{ font-size: 11px; color: #64748b; text-transform: uppercase; font-weight: 700; }}
  .kpi-v {{ font-size: 18px; color: {NAVY}; font-weight: 800; margin-top: 3px; }}
  .tbl-wrap {{ overflow-x: auto; margin-top: 10px; }}
  .rep-table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  .rep-table th {{ background: {NAVY}; color: #fff; text-align: left; padding: 7px 10px; font-weight: 600; }}
  .rep-table td {{ padding: 6px 10px; border-bottom: 1px solid #e2e8f0; }}
  .rep-table tr:nth-child(even) td {{ background: #f8fafc; }}
  @media print {{ body {{ background: #fff; padding: 0; }} .container {{ box-shadow: none; padding: 0; }} .card {{ page-break-inside: avoid; }} }}
</style>
</head>
<body>
<div class="container">
  <div class="letterhead">
    <div>{logo_tag}</div>
    <div class="lh-right">
      <div class="lh-brand">BORUSAN ENBW ENERJİ</div>
      <div class="lh-sub">Santral İşletme &amp; Operasyon — Performans ve Güvenilirlik Değerlendirmesi</div>
      <div class="lh-sub">Kurumsal Teknik ve Operasyonel Raporlama Standardı</div>
    </div>
  </div>
  <h1 class="report-title">{_html.escape(title_upper)}</h1>
  <div class="report-subtitle">{_html.escape(plants_str)} — Performans, Arıza ve Operasyonel Değerlendirme Raporu</div>
  <div class="meta-box"><strong>Santraller:</strong> {_html.escape(plants_str)} &nbsp;|&nbsp; <strong>Dönem:</strong> {meta['start_date']} – {meta['end_date']} ({meta['period_days']} gün) &nbsp;|&nbsp; <strong>Hazırlayan:</strong> {_html.escape(meta['generated_by'])} ({meta['generated_at']})</div>
  {warn_html}
  {''.join(parts)}
</div>
</body>
</html>"""
    return full_html.encode("utf-8")


# ==============================================================================
# EXPORTER 3: ÇOK SEKMELİ EXCEL VERİ PAKETİ (openpyxl)
# ==============================================================================
def export_bundle_to_excel(bundle: Dict[str, Any]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws0 = wb.active
    ws0.title = "Rapor Özeti"
    meta = bundle["meta"]

    hdr_fill = PatternFill(start_color="0F2D59", end_color="0F2D59", fill_type="solid")
    hdr_font = Font(color="FFFFFF", bold=True, size=10)
    title_font = Font(color="0F2D59", bold=True, size=13)

    ws0["A1"] = meta["title"]
    ws0["A1"].font = title_font
    ws0.append(["Santraller", ", ".join(meta["plants"])])
    ws0.append(["Dönem", f"{meta['start_date']} – {meta['end_date']} ({meta['period_days']} gün)"])
    ws0.append(["Oluşturan", meta["generated_by"]])
    ws0.append(["Oluşturma Zamanı", meta["generated_at"]])
    ws0.append([])
    if bundle.get("warnings"):
        ws0.append(["Veri Kapsamı Uyarıları"])
        ws0.cell(ws0.max_row, 1).font = Font(bold=True, color="B45309")
        for w in bundle["warnings"]:
            ws0.append([w])
    ws0.column_dimensions["A"].width = 24
    ws0.column_dimensions["B"].width = 72

    used_names = {"Rapor Özeti"}
    for idx, sec in enumerate(bundle.get("sections", []), 1):
        df_t = sec.get("table_df")
        if df_t is None or df_t.empty:
            continue
        raw_name = re.sub(r"[\[\]\*\?/\\:]", "", sec["title"]).strip()[:28]
        sname = raw_name or f"Bölüm_{idx}"
        if sname in used_names:
            sname = f"{sname[:24]}_{idx}"
        used_names.add(sname)

        ws = wb.create_sheet(title=sname)
        cols = list(df_t.columns)
        ws.append(cols)
        for ci in range(1, len(cols) + 1):
            c = ws.cell(1, ci)
            c.fill = hdr_fill
            c.font = hdr_font
            c.alignment = Alignment(horizontal="center", vertical="center")

        for row in df_t.itertuples(index=False, name=None):
            clean_row = [None if pd.isna(v) else (v.item() if hasattr(v, "item") else v) for v in row]
            ws.append(clean_row)

        for ci, col_name in enumerate(cols, 1):
            max_len = max([len(str(col_name))] + [len(str(v)) for v in df_t[col_name].head(40).tolist()])
            ws.column_dimensions[ws.cell(1, ci).column_letter].width = min(45, max(12, max_len + 3))

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
