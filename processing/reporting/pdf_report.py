"""
Bölüm 16: Borusan EnBW Kurumsal Logolu, Grafik Destekli ve Türkçe UTF-8 Uyumlu Yönetici PDF Rapor Oluşturucu.
"""
from datetime import datetime
import io
import os
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm, mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import HRFlowable, Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from loaders.metadata_loader import load_turbine_metadata, resolve_turbine_meta

# Proje kökü: processing/reporting/pdf_report.py -> parents[2] = depo kökü
LOGO_PATH = Path(__file__).resolve().parents[2] / "assets" / "borusan_enbw_logo.jpg"


def _register_fonts():
    """Windows ve Linux ortamlarında Türkçe karakterleri (ğ, ü, ş, ı, ö, ç, İ) destekleyen fontları tesciller."""
    font_candidates = [
        ("Arial", "C:/Windows/Fonts/arial.ttf", "Arial-Bold", "C:/Windows/Fonts/arialbd.ttf"),
        ("DejaVuSans", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "DejaVuSans-Bold", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    for n_name, n_path, b_name, b_path in font_candidates:
        if os.path.exists(n_path):
            try:
                pdfmetrics.registerFont(TTFont(n_name, n_path))
                if os.path.exists(b_path):
                    pdfmetrics.registerFont(TTFont(b_name, b_path))
                    return n_name, b_name
                return n_name, n_name
            except Exception:
                pass
    return "Helvetica", "Helvetica-Bold"


def _configure_matplotlib_fonts():
    """Matplotlib grafiklerinde Türkçe karakterleri ve kurumsal stili ayarlar."""
    plt.rcParams["font.sans-serif"] = ["Arial", "DejaVu Sans", "sans-serif"]
    plt.rcParams["axes.unicode_minus"] = False


def _create_bat_vs_fault_donut_chart(bat_mwh: float, fault_mwh: float, bat_pct: float, fault_pct: float) -> Optional[Image]:
    """Bat Shield vs. Teknik Arıza kayıp payını gösteren kurumsal donut grafik üretir."""
    try:
        _configure_matplotlib_fonts()
        fig, ax = plt.subplots(figsize=(2.5, 1.8), dpi=200)

        if (bat_mwh + fault_mwh) <= 0:
            sizes = [1, 1]
            labels = ["Bat Shield\n%0.0", "Teknik Arıza\n%0.0"]
        else:
            sizes = [bat_mwh, fault_mwh]
            labels = [f"Bat Shield\n%{bat_pct}", f"Teknik Arıza\n%{fault_pct}"]

        colors_list = ["#F47B20", "#0F2D59"]

        ax.pie(
            sizes,
            labels=labels,
            colors=colors_list,
            startangle=90,
            wedgeprops=dict(width=0.45, edgecolor="white", linewidth=1.5),
            textprops=dict(fontsize=6.5, weight="bold", color="#0F172A"),
        )
        ax.set_title("Kayıp Payı (MWh)", fontsize=8, weight="bold", color="#0F2D59", pad=4)
        plt.tight_layout()

        buf = io.BytesIO()
        fig.savefig(buf, format="png", bbox_inches="tight", dpi=200)
        plt.close(fig)
        buf.seek(0)
        return Image(buf, width=5.8 * cm, height=3.6 * cm)
    except Exception:
        return None


def _create_top5_causes_bar_chart(top_rc: pd.DataFrame) -> Optional[Image]:
    """En çok kayba yol açan ilk 5 arızanın MWh dağılımını gösteren yatay bar grafik."""
    if top_rc is None or top_rc.empty:
        return None
    try:
        _configure_matplotlib_fonts()
        df_plot = top_rc.head(5).iloc[::-1]

        causes = [f"#{row.get('Event', '')} {str(row.get('Event text', ''))[:15]}" for _, row in df_plot.iterrows()]
        mwh_vals = [float(row.get("Toplam_Kayıp_MWh", 0)) for _, row in df_plot.iterrows()]

        fig, ax = plt.subplots(figsize=(2.7, 1.9), dpi=200)
        bars = ax.barh(causes, mwh_vals, height=0.55, color="#0F2D59", edgecolor="white", linewidth=0.5)

        max_val = max(mwh_vals) if mwh_vals else 1.0
        ax.set_xlim(0, max_val * 1.35 if max_val > 0 else 1.0)

        for bar in bars:
            w = bar.get_width()
            ax.text(
                w + (max_val * 0.03),
                bar.get_y() + bar.get_height() / 2,
                f"{w:,.1f}",
                ha="left",
                va="center",
                fontsize=6,
                weight="bold",
                color="#0F2D59",
            )

        ax.set_title("Top 5 Arıza Kaybı (MWh)", fontsize=8, weight="bold", color="#0F2D59", pad=4)
        ax.tick_params(axis="y", labelsize=6)
        ax.tick_params(axis="x", labelsize=5.5)
        ax.grid(axis="x", linestyle="--", alpha=0.4)
        ax.set_axisbelow(True)
        for spine in ["top", "right"]:
            ax.spines[spine].set_visible(False)
        for spine in ["left", "bottom"]:
            ax.spines[spine].set_color("#CBD5E1")

        plt.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png", bbox_inches="tight", dpi=200)
        plt.close(fig)
        buf.seek(0)
        return Image(buf, width=5.8 * cm, height=4.0 * cm)
    except Exception:
        return None


def _create_turbines_stacked_bar_chart(turbines_df: pd.DataFrame) -> Optional[Image]:
    """14 türbinin Bat Shield ve Teknik Arıza kayıplarını yığılmış (stacked) gösteren grafik."""
    if turbines_df is None or turbines_df.empty:
        return None
    try:
        _configure_matplotlib_fonts()
        turbines = turbines_df["Turbine"].tolist()
        bat_mwh = [float(x) for x in turbines_df["Bat_Shield_MWh"]]
        fault_mwh = [float(x) for x in turbines_df["Arıza_MWh"]]
        totals = [float(x) for x in turbines_df["Toplam_Kayıp_MWh"]]

        fig, ax = plt.subplots(figsize=(7.6, 2.5), dpi=200)
        x = np.arange(len(turbines))
        width = 0.55

        ax.bar(x, bat_mwh, width=width, label="Bat Shield Kısıntısı", color="#F47B20", edgecolor="white", linewidth=0.5)
        ax.bar(x, fault_mwh, width=width, bottom=bat_mwh, label="Teknik Arızalar", color="#0F2D59", edgecolor="white", linewidth=0.5)

        max_tot = max(totals) if totals else 1.0
        for i, tot in enumerate(totals):
            if tot > 0:
                ax.text(
                    i,
                    tot + (max_tot * 0.02),
                    f"{tot:,.1f}",
                    ha="center",
                    va="bottom",
                    fontsize=6.5,
                    weight="bold",
                    color="#0F172A",
                )

        ax.set_xticks(x)
        ax.set_xticklabels(turbines, fontsize=7.5, weight="bold")
        ax.set_ylabel("Kayıp (MWh)", fontsize=7.5, weight="bold", color="#0F2D59")
        ax.set_title("14 Türbin Enerji Kaybı Kırılımı (Bat Shield vs. Teknik Arıza, MWh)", fontsize=8.5, weight="bold", color="#0F2D59", pad=6)
        ax.legend(loc="upper left", frameon=True, facecolor="#F8FAFC", edgecolor="#E2E8F0", fontsize=7)
        ax.grid(axis="y", linestyle="--", alpha=0.4)
        ax.set_axisbelow(True)
        ax.set_ylim(0, max_tot * 1.15 if max_tot > 0 else 10)
        for spine in ["top", "right"]:
            ax.spines[spine].set_visible(False)
        for spine in ["left", "bottom"]:
            ax.spines[spine].set_color("#CBD5E1")

        plt.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png", bbox_inches="tight", dpi=200)
        plt.close(fig)
        buf.seek(0)
        return Image(buf, width=18.6 * cm, height=6.2 * cm)
    except Exception:
        return None


def generate_executive_pdf_report(
    analytics_bundle: Dict[str, Any],
    file_name: str = "",
    date_range_str: str = "",
    plant_name: str = "6 - Kiyikoy WPP",
) -> bytes:
    """
    Borusan EnBW kurumsal logolu, grafik destekli 2 sayfalık kompakt Yönetici Özet PDF raporu üretir.
    """
    font_norm, font_bold = _register_fonts()
    buf = io.BytesIO()

    # Sayfa kenar boşlukları: 12 mm
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
    )

    # Özel Kurumsal Stiller
    c_navy = colors.HexColor("#0F2D59")
    c_orange = colors.HexColor("#F47B20")
    c_dark = colors.HexColor("#0F172A")
    c_muted = colors.HexColor("#64748B")
    c_bg_light = colors.HexColor("#F8FAFC")
    c_border = colors.HexColor("#E2E8F0")

    style_title = ParagraphStyle(
        "CorpTitle",
        fontName=font_bold,
        fontSize=15,
        leading=18,
        textColor=c_navy,
    )
    style_subtitle = ParagraphStyle(
        "CorpSubtitle",
        fontName=font_norm,
        fontSize=9,
        leading=12,
        textColor=c_muted,
    )
    style_sec_head = ParagraphStyle(
        "CorpSecHead",
        fontName=font_bold,
        fontSize=11,
        leading=14,
        textColor=c_navy,
        spaceBefore=6,
        spaceAfter=3,
    )
    style_tbl_hdr = ParagraphStyle(
        "CorpTblHdr",
        fontName=font_bold,
        fontSize=7.5,
        leading=9.5,
        textColor=colors.white,
        alignment=1,  # Center
    )
    style_tbl_cell = ParagraphStyle(
        "CorpTblCell",
        fontName=font_norm,
        fontSize=7.5,
        leading=9.5,
        textColor=c_dark,
        alignment=0,  # Left
    )
    style_tbl_cell_center = ParagraphStyle(
        "CorpTblCellC",
        fontName=font_norm,
        fontSize=7.5,
        leading=9.5,
        textColor=c_dark,
        alignment=1,  # Center
    )

    story = []

    kpis = analytics_bundle.get("kpis", {})
    bat = analytics_bundle.get("bat_shield", {})
    faults = analytics_bundle.get("faults", {})
    turbines_df = analytics_bundle.get("turbines_df", pd.DataFrame())
    top_rc = analytics_bundle.get("top_root_causes", pd.DataFrame())
    worst_turbines = analytics_bundle.get("worst_turbines", [])

    # --- 1. HEADER (LOGO + BAŞLIK) ---
    logo_flowable = Paragraph("<b>BORUSAN EnBW</b>", style_title)
    if LOGO_PATH.exists():
        try:
            logo_flowable = Image(str(LOGO_PATH), width=4.5 * cm, height=1.35 * cm)
        except Exception:
            pass

    header_text = [
        Paragraph("<b>BORUSAN EnBW ENERJİ &nbsp;|&nbsp; KIYIKÖY RES</b>", style_title),
        Paragraph(
            f"<b>Santral Duruş ve Üretim Kaybı Yönetici Analiz Raporu</b><br/>"
            f"Kaynak Dosya: {file_name or 'SCADA Gamesa AWS'} &nbsp;|&nbsp; Rapor Tarihi: {datetime.now().strftime('%d.%m.%Y %H:%M')}",
            style_subtitle,
        ),
    ]

    header_table = Table(
        [[logo_flowable, header_text]],
        colWidths=[4.8 * cm, 13.8 * cm],
    )
    header_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (0, 0), (0, 0), "LEFT"),
        ("ALIGN", (1, 0), (1, 0), "LEFT"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(header_table)
    story.append(Spacer(1, 2 * mm))
    story.append(HRFlowable(width="100%", thickness=2, color=c_orange, spaceBefore=1, spaceAfter=6))

    # --- 2. YÖNETİCİ KPI KARTLARI (4 KUTU) ---
    tot_hours = kpis.get("total_downtime_hours", 0.0)
    tot_events = kpis.get("total_events", 0)
    tot_uncorr = kpis.get("total_loss_uncorr_mwh", 0.0)
    tot_corr = kpis.get("total_loss_corr_mwh", None)
    bat_mwh = bat.get("mwh", 0.0)
    bat_pct = bat.get("pct", 0.0)
    fault_mwh = faults.get("mwh", 0.0)
    fault_pct = faults.get("pct", 0.0)

    kpi_card_data = [
        [
            Paragraph(
                f"<font size=6.5 color='#64748b'><b>TOPLAM SANTRAL DURUŞU</b></font><br/>"
                f"<font size=12 color='#0F2D59'><b>{tot_hours:,.1f} Saat</b></font><br/>"
                f"<font size=7 color='#0F172A'>{tot_events:,} Adet Net Duruş</font>",
                style_tbl_cell_center,
            ),
            Paragraph(
                f"<font size=6.5 color='#64748b'><b>TOPLAM ÜRETİM KAYBI</b></font><br/>"
                f"<font size=12 color='#DC2626'><b>{tot_uncorr:,.2f} MWh</b></font><br/>"
                f"<font size=7 color='#0F172A'>{tot_uncorr*1000:,.0f} kWh (Düzeltmesiz)</font>",
                style_tbl_cell_center,
            ),
            Paragraph(
                f"<font size=6.5 color='#64748b'><b>BAT SHIELD KISINTI KAYBI</b></font><br/>"
                f"<font size=12 color='#F47B20'><b>{bat_mwh:,.2f} MWh</b></font><br/>"
                f"<font size=7 color='#0F172A'><b>%{bat_pct}</b> Santral Kayıp Payı</font>",
                style_tbl_cell_center,
            ),
            Paragraph(
                f"<font size=6.5 color='#64748b'><b>TEKNİK ARIZA KAYBI</b></font><br/>"
                f"<font size=12 color='#991B1B'><b>{fault_mwh:,.2f} MWh</b></font><br/>"
                f"<font size=7 color='#0F172A'><b>%{fault_pct}</b> Santral Kayıp Payı</font>",
                style_tbl_cell_center,
            ),
        ]
    ]

    card_table = Table(kpi_card_data, colWidths=[4.65 * cm, 4.65 * cm, 4.65 * cm, 4.65 * cm])
    card_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), c_bg_light),
        ("BOX", (0, 0), (-1, -1), 1, c_border),
        ("INNERGRID", (0, 0), (-1, -1), 1, c_border),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(card_table)
    story.append(Spacer(1, 3 * mm))

    # --- 3. KISINTI (BAT SHIELD) vs. TEKNİK ARIZA AYRIŞTIRMASI & DONUT GRAFİK ---
    story.append(Paragraph("1. Kısıntı (Bat Shield) ve Gerçek Teknik Arıza Dağılımı", style_sec_head))

    cat_table_data = [
        [
            Paragraph("Duruş / Kısıntı Kategorisi", style_tbl_hdr),
            Paragraph("Adet", style_tbl_hdr),
            Paragraph("Duruş (Saat)", style_tbl_hdr),
            Paragraph("Kayıp (MWh)", style_tbl_hdr),
            Paragraph("Düzeltmeli", style_tbl_hdr),
            Paragraph("Pay (%)", style_tbl_hdr),
        ],
        [
            Paragraph("<b>Bat Shield (Yarasa Kısıntısı)</b>", style_tbl_cell),
            Paragraph(f"{bat.get('count', 0):,}", style_tbl_cell_center),
            Paragraph(f"{bat.get('hours', 0):,.1f}", style_tbl_cell_center),
            Paragraph(f"{bat.get('mwh', 0):,.2f}", style_tbl_cell_center),
            Paragraph(f"{bat.get('corr_mwh', 0):,.2f}" if bat.get('corr_mwh') is not None else "-", style_tbl_cell_center),
            Paragraph(f"<b>%{bat_pct}</b>", style_tbl_cell_center),
        ],
        [
            Paragraph("<b>Teknik Arızalar / Plan Dışı</b>", style_tbl_cell),
            Paragraph(f"{faults.get('count', 0):,}", style_tbl_cell_center),
            Paragraph(f"{faults.get('hours', 0):,.1f}", style_tbl_cell_center),
            Paragraph(f"{faults.get('mwh', 0):,.2f}", style_tbl_cell_center),
            Paragraph(f"{faults.get('corr_mwh', 0):,.2f}" if faults.get('corr_mwh') is not None else "-", style_tbl_cell_center),
            Paragraph(f"<b>%{fault_pct}</b>", style_tbl_cell_center),
        ],
        [
            Paragraph("<b>TOPLAM SANTRAL</b>", style_tbl_cell),
            Paragraph(f"<b>{tot_events:,}</b>", style_tbl_cell_center),
            Paragraph(f"<b>{tot_hours:,.1f}</b>", style_tbl_cell_center),
            Paragraph(f"<b>{tot_uncorr:,.2f}</b>", style_tbl_cell_center),
            Paragraph(f"<b>{tot_corr:,.2f}</b>" if tot_corr is not None else "-", style_tbl_cell_center),
            Paragraph("<b>%100.0</b>", style_tbl_cell_center),
        ],
    ]

    cat_table = Table(
        cat_table_data,
        colWidths=[4.7 * cm, 1.3 * cm, 1.8 * cm, 1.7 * cm, 1.6 * cm, 1.4 * cm],
    )
    cat_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), c_navy),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, c_bg_light]),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#FEF3C7")),
        ("GRID", (0, 0), (-1, -1), 0.5, c_border),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))

    donut_img = _create_bat_vs_fault_donut_chart(bat_mwh, fault_mwh, bat_pct, fault_pct)
    if donut_img:
        combined_sec1 = Table([[cat_table, donut_img]], colWidths=[12.5 * cm, 6.1 * cm])
        combined_sec1.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (1, 0), (1, 0), "CENTER"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ]))
        story.append(combined_sec1)
    else:
        story.append(cat_table)

    story.append(Spacer(1, 3 * mm))

    # --- 4. EN ÇOK KAYBETTİREN İLK 3 TÜRBİN BİLGİLENDİRME KUTUSU ---
    if worst_turbines:
        w_txt = " &nbsp;|&nbsp; ".join([
            f"<b>{w['turbine']}</b>: {w['loss_mwh']:,.1f} MWh (%{w['share']}, {w['hours']:,.1f} saat)"
            for w in worst_turbines
        ])
        story.append(Paragraph(
            f"<font color='#991B1B'><b>⚠️ Kritik Performans Uyarısı (En Çok Enerji Kaybettiren İlk 3 Türbin):</b></font><br/>"
            f"{w_txt}",
            ParagraphStyle("WarnBox", fontName=font_norm, fontSize=8, leading=11, textColor=c_dark),
        ))
        story.append(Spacer(1, 2.5 * mm))

    # --- 5. EN ÇOK KAYBA YOL AÇAN İLK 5 KÖK NEDEN & BAR GRAFİK ---
    story.append(Paragraph("2. En Çok Üretim Kaybına Yol Açan İlk 5 Kök Neden (Teknik Arıza)", style_sec_head))

    rc_rows = [
        [
            Paragraph("Sıra", style_tbl_hdr),
            Paragraph("Kod", style_tbl_hdr),
            Paragraph("Arıza Tanımı / Olay Açıklaması", style_tbl_hdr),
            Paragraph("Adet", style_tbl_hdr),
            Paragraph("Saat", style_tbl_hdr),
            Paragraph("Kayıp (MWh)", style_tbl_hdr),
            Paragraph("Pay (%)", style_tbl_hdr),
        ]
    ]

    for idx, r_row in top_rc.iterrows():
        rc_rows.append([
            Paragraph(f"#{idx+1}", style_tbl_cell_center),
            Paragraph(str(r_row["Event"]), style_tbl_cell_center),
            Paragraph(str(r_row["Event text"])[:28], style_tbl_cell),
            Paragraph(f"{int(r_row['Olay_Adedi']):,}", style_tbl_cell_center),
            Paragraph(f"{r_row['Toplam_Saat']:,.1f}", style_tbl_cell_center),
            Paragraph(f"<b>{r_row['Toplam_Kayıp_MWh']:,.1f}</b>", style_tbl_cell_center),
            Paragraph(f"%{r_row['Kayıp_Payı_%']}", style_tbl_cell_center),
        ])

    rc_table = Table(
        rc_rows,
        colWidths=[0.8 * cm, 1.2 * cm, 5.1 * cm, 1.2 * cm, 1.3 * cm, 1.5 * cm, 1.4 * cm],
    )
    rc_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), c_navy),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, c_bg_light]),
        ("GRID", (0, 0), (-1, -1), 0.5, c_border),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))

    bar_img = _create_top5_causes_bar_chart(top_rc)
    if bar_img:
        combined_sec2 = Table([[rc_table, bar_img]], colWidths=[12.5 * cm, 6.1 * cm])
        combined_sec2.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (1, 0), (1, 0), "CENTER"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ]))
        story.append(combined_sec2)
    else:
        story.append(rc_table)

    # --- 6. TÜRBİN BAZLI DETAYLI PERFORMANS TABLOSU (SAYFA 2) ---
    story.append(PageBreak())

    story.append(Paragraph("3. Türbin Bazlı Duruş ve Üretim Kaybı Karşılaştırma Matrisi (14 Türbin)", style_sec_head))
    story.append(Paragraph(
        "Kıyıköy RES bünyesindeki 14 türbinin göbek kotları (Rakım + 78m Hub), güç eğrileri, Bat Shield kısıntı ve teknik arıza üretim kayıpları:",
        style_subtitle,
    ))
    story.append(Spacer(1, 2 * mm))

    turb_table_data = [
        [
            Paragraph("Türbin", style_tbl_hdr),
            Paragraph("Model / PC", style_tbl_hdr),
            Paragraph("Rakım", style_tbl_hdr),
            Paragraph("Toplam Kot", style_tbl_hdr),
            Paragraph("Duruş Saati", style_tbl_hdr),
            Paragraph("Adet", style_tbl_hdr),
            Paragraph("Bat Shield (MWh)", style_tbl_hdr),
            Paragraph("Arıza (MWh)", style_tbl_hdr),
            Paragraph("Toplam Kayıp", style_tbl_hdr),
            Paragraph("Pay (%)", style_tbl_hdr),
        ]
    ]

    all_meta = load_turbine_metadata()
    plant_meta = all_meta.get(plant_name, {}) if isinstance(all_meta, dict) else {}

    for _, t_row in turbines_df.iterrows():
        t_name = str(t_row["Turbine"])
        meta = resolve_turbine_meta(plant_meta, t_name)
        alt_str = f"{int(meta.get('altitude_m', 0))} m"
        tot_hub_str = f"{int(meta.get('total_hub_altitude_m', 0))} m"
        model_str = f"{meta.get('model', '')} ({meta.get('power_curve', '')})"

        turb_table_data.append([
            Paragraph(f"<b>{t_name}</b>", style_tbl_cell_center),
            Paragraph(model_str, style_tbl_cell_center),
            Paragraph(alt_str, style_tbl_cell_center),
            Paragraph(tot_hub_str, style_tbl_cell_center),
            Paragraph(f"{t_row['Duruş_Saati']:,.1f}", style_tbl_cell_center),
            Paragraph(f"{int(t_row['Duruş_Adedi']):,}", style_tbl_cell_center),
            Paragraph(f"{t_row['Bat_Shield_MWh']:,.2f}", style_tbl_cell_center),
            Paragraph(f"{t_row['Arıza_MWh']:,.2f}", style_tbl_cell_center),
            Paragraph(f"<b>{t_row['Toplam_Kayıp_MWh']:,.2f}</b>", style_tbl_cell_center),
            Paragraph(f"%{t_row['Santral_Payı_%']}", style_tbl_cell_center),
        ])

    tot_bat_mwh_sum = turbines_df["Bat_Shield_MWh"].sum() if not turbines_df.empty else 0.0
    tot_fault_mwh_sum = turbines_df["Arıza_MWh"].sum() if not turbines_df.empty else 0.0
    turb_table_data.append([
        Paragraph("<b>TOPLAM</b>", style_tbl_cell_center),
        Paragraph(f"<b>{len(turbines_df)} Türbin</b>", style_tbl_cell_center),
        Paragraph("-", style_tbl_cell_center),
        Paragraph("-", style_tbl_cell_center),
        Paragraph(f"<b>{tot_hours:,.1f}</b>", style_tbl_cell_center),
        Paragraph(f"<b>{tot_events:,}</b>", style_tbl_cell_center),
        Paragraph(f"<b>{tot_bat_mwh_sum:,.2f}</b>", style_tbl_cell_center),
        Paragraph(f"<b>{tot_fault_mwh_sum:,.2f}</b>", style_tbl_cell_center),
        Paragraph(f"<b>{tot_uncorr:,.2f}</b>", style_tbl_cell_center),
        Paragraph("<b>%100.0</b>", style_tbl_cell_center),
    ])

    turb_matrix_table = Table(
        turb_table_data,
        colWidths=[1.8 * cm, 2.3 * cm, 1.4 * cm, 1.6 * cm, 1.8 * cm, 1.4 * cm, 2.4 * cm, 2.1 * cm, 2.5 * cm, 1.3 * cm],
    )
    turb_matrix_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), c_navy),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, c_bg_light]),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#FEF3C7")),
        ("GRID", (0, 0), (-1, -1), 0.5, c_border),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
    ]))
    story.append(turb_matrix_table)
    story.append(Spacer(1, 3 * mm))

    # --- 7. 14 TÜRBİN ENERJİ KAYBI KIRILIMI YIĞILMIŞ (STACKED) BAR GRAFİĞİ ---
    turb_bar_img = _create_turbines_stacked_bar_chart(turbines_df)
    if turb_bar_img:
        story.append(turb_bar_img)
        story.append(Spacer(1, 3 * mm))

    # --- 8. METODOLOJİ VE IEC 61400-12 NOTU ---
    density_note = ""
    if kpis.get("has_temperature") and kpis.get("density_diff_mwh") is not None:
        diff_val = kpis.get("density_diff_mwh")
        diff_pct = kpis.get("density_diff_pct")
        density_note = (
            f"<b>IEC 61400-12 Hava Yoğunluğu Düzeltmesi:</b> Rakım ve ölçülen sıcaklık bazlı hava yoğunluğu düzeltmesi "
            f"sonucunda teorik kayıp <b>{tot_uncorr:,.2f} MWh</b>'den <b>{tot_corr:,.2f} MWh</b>'e normalize edilmiştir "
            f"(Fark: {diff_val:,.2f} MWh / %{diff_pct})."
        )
    else:
        density_note = "<b>Hava Yoğunluğu Düzeltmesi:</b> Sıcaklık verisi bulunamadığı için kayıplar düzeltmesiz referans güç eğrisi ile hesaplanmıştır."

    story.append(Paragraph(
        f"<font size=7 color='#64748B'>"
        f"<b>Notlar & Metodoloji:</b> Bu rapor SCADA 10 dakikalık ortalama rüzgar hızları ve IEC 61400-12 standardı uyarınca üretilmiştir. "
        f"Bat Shield bölmesi Gamesa 17576 kuralına göre yapılmıştır. {density_note}<br/>"
        f"<b>Borusan EnBW Enerji &nbsp;|&nbsp; Kıyıköy RES Operasyonel Raporlama &nbsp;|&nbsp; Gizli / Kurumsal İçi Kullanım</b>"
        f"</font>",
        style_tbl_cell,
    ))

    doc.build(story)
    buf.seek(0)
    return buf.getvalue()


# Geriye dönük uyumluluk için alias
generate_ceo_pdf_report = generate_executive_pdf_report
