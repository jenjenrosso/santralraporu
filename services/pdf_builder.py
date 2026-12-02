"""
Kurumsal PDF Rapor Üretici (ReportLab) — Servis Katmanı
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Faz 2: views/components/all_reports_suite.py içindeki saf PDF fonksiyonu
birebir buraya taşındı (imza + çıktı aynı). Eski konum re-export eder;
mevcut çağrıcılar kırılmaz. Bu modülde Streamlit bağımlılığı yoktur
(scheduler.py worker'ından güvenle çağrılabilir).
"""

import io
import datetime

from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm

from utils.font_resolver import register_reportlab_fonts

def _init_reportlab_fonts():
    norm, bold, _ = register_reportlab_fonts()
    return norm, bold
from utils.text import strip_emojis
import logging
logger = logging.getLogger(__name__)
def generate_corporate_pdf(
    title: str,
    plant_name: str,
    date_str: str,
    kpis: list,
    table_headers: list,
    table_data: list,
    manager_note: str = "",
    theme_hex: str = "#007BC0",
    table_title: str = "Detaylı Rapor Veri Özeti",
    extra_tables: list = None,
    table_col_widths: list = None,
    table_wrap: bool = False,
    chart_image_path: str = None
) -> bytes:
    """Evrensel kurumsal PDF rapor üretici (ReportLab) — Türkçe Karakter Uyumlu (ArialTR)

    Opsiyonel (varsayılan kapalı, mevcut çağrıcılar etkilenmez):
    - table_col_widths: ana tablo sütun genişlikleri (mm listesi)
    - table_wrap: hücre metinlerini kaydır (uzun metin taşmasını önler)
    - chart_image_path: KPI bölümünden sonra gömülecek grafik PNG dosyası
    """
    f_norm, f_bold = _init_reportlab_fonts()

    title = strip_emojis(title)
    plant_name = strip_emojis(plant_name)
    date_str = strip_emojis(date_str)
    table_title = strip_emojis(table_title)
    manager_note = strip_emojis(manager_note)

    if kpis:
        kpis = [{"label": strip_emojis(k.get('label', '')), "val": strip_emojis(k.get('val', '')), "color": k.get('color', '#0F2D59')} for k in kpis]

    if table_headers:
        table_headers = [strip_emojis(str(h)) for h in table_headers]
    if table_data:
        table_data = [[strip_emojis(str(c)) for c in row] for row in table_data]

    if extra_tables:
        cleaned_extra = []
        for xt in extra_tables:
            cleaned_extra.append({
                "title": strip_emojis(xt.get("title", "")),
                "headers": [strip_emojis(str(h)) for h in xt.get("headers", [])],
                "data": [[strip_emojis(str(c)) for c in row] for row in xt.get("data", [])]
            })
        extra_tables = cleaned_extra

    pdf_buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        pdf_buffer,
        pagesize=A4,
        leftMargin=15*mm,
        rightMargin=15*mm,
        topMargin=15*mm,
        bottomMargin=15*mm
    )
    styles = getSampleStyleSheet()
    styles['Normal'].fontName = f_norm

    title_style = ParagraphStyle(
        'CorpPdfTitle',
        parent=styles['Heading1'],
        fontName=f_bold,
        fontSize=14,
        leading=17,
        textColor=colors.HexColor('#0F2D59'),
        spaceAfter=3
    )
    subtitle_style = ParagraphStyle(
        'CorpPdfSub',
        parent=styles['Normal'],
        fontName=f_norm,
        fontSize=8,
        leading=10,
        textColor=colors.HexColor('#64748B'),
        spaceAfter=8
    )
    sec_title_style = ParagraphStyle(
        'CorpPdfSec',
        parent=styles['Heading2'],
        fontName=f_bold,
        fontSize=10,
        leading=12,
        textColor=colors.HexColor('#0F2D59'),
        spaceBefore=6,
        spaceAfter=4
    )
    kpi_val_style = ParagraphStyle(
        'KpiValStyle',
        parent=styles['Normal'],
        fontName=f_bold,
        fontSize=11,
        leading=13,
        alignment=1
    )

    elements = []

    # 1. Başlık ve Kurumsal Logo/Kimlik
    try:
        from config.company import brand_text as _pbt
        _pb = _pbt()
    except Exception:
        _pb = ""
    elements.append(Paragraph(f"<b>{_pb}</b> &nbsp;&nbsp;|&nbsp;&nbsp; Rüzgar Santrali İşletme Platformu", ParagraphStyle('CorpPdfBrand', fontName=f_bold, fontSize=10, textColor=colors.HexColor('#F47B20'), spaceAfter=4)))
    elements.append(Paragraph(f"<b>{title}</b>", title_style))
    elements.append(Paragraph(f"Aktif Saha: <b>{plant_name}</b> &nbsp;&nbsp;|&nbsp;&nbsp; Rapor Dönemi: <b>{date_str}</b> &nbsp;&nbsp;|&nbsp;&nbsp; Rapor Tarihi: {datetime.datetime.now().strftime('%d.%m.%Y %H:%M')}", subtitle_style))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor(theme_hex), spaceAfter=10))

    # 2. KPI Kutuları Tablosu
    if kpis:
        kpi_cells = []
        for k in kpis[:4]:
            val_col = k.get('color', '#0F2D59')
            p = Paragraph(f"<font size=7.5 color='#64748B'>{k.get('label', '')}</font><br/><font color='{val_col}'><b>{k.get('val', '')}</b></font>", kpi_val_style)
            kpi_cells.append(p)
        t_kpi = Table([kpi_cells], colWidths=[180*mm / len(kpi_cells)] * len(kpi_cells))
        t_kpi.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,-1), colors.HexColor('#F8FAFC')),
            ('BOX', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
            ('INNERGRID', (0,0), (-1,-1), 0.5, colors.HexColor('#E2E8F0')),
            ('TOPPADDING', (0,0), (-1,-1), 6),
            ('BOTTOMPADDING', (0,0), (-1,-1), 6),
            ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ]))
        elements.append(t_kpi)
        elements.append(Spacer(1, 10))

    # 2b. Opsiyonel grafik görseli (varsayılan kapalı)
    if chart_image_path:
        try:
            import os as _os
            if _os.path.exists(chart_image_path):
                _img = Image(chart_image_path)
                _img.drawWidth = 170 * mm
                _img.drawHeight = 170 * mm * float(_img.imageHeight) / max(float(_img.imageWidth), 1.0)
                elements.append(_img)
                elements.append(Spacer(1, 10))
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] generate_corporate_pdf: %s", e)

    # 3. Ana Veri Tablosu
    _cell_head = ParagraphStyle("CellHead", parent=styles["Normal"], fontName=f_bold, fontSize=7.5, leading=9, alignment=1)
    _cell_body = ParagraphStyle("CellBody", parent=styles["Normal"], fontName=f_norm, fontSize=7, leading=9)
    if table_headers and table_data:
        elements.append(Paragraph(f"<b>{table_title}</b>", sec_title_style))
        pdf_table_rows = [table_headers] + table_data[:18]
        if table_col_widths and len(table_col_widths) == len(table_headers):
            col_ws = [float(w) * mm for w in table_col_widths]
        else:
            col_w = 180 * mm / len(table_headers)
            col_ws = [col_w] * len(table_headers)
        if table_wrap:
            pdf_table_rows = [[Paragraph(str(c), _cell_head) for c in pdf_table_rows[0]]] + [
                [Paragraph(str(c), _cell_body) for c in row] for row in pdf_table_rows[1:]
            ]
        t_data = Table(pdf_table_rows, colWidths=col_ws)
        t_data.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(theme_hex)),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), f_bold),
            ('FONTSIZE', (0, 0), (-1, 0), 7.5),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 4),
            ('TOPPADDING', (0, 0), (-1, 0), 4),
            ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#FFFFFF')),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CBD5E1')),
            ('FONTNAME', (0, 1), (-1, -1), f_norm),
            ('FONTSIZE', (0, 1), (-1, -1), 7),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ]))
        elements.append(t_data)
        elements.append(Spacer(1, 10))

    # İlave Tablolar (Örn: Görev / Dağıtım Bilgileri)
    if extra_tables:
        for xt in extra_tables:
            xt_title = xt.get('title', '')
            xt_hdrs = xt.get('headers', [])
            xt_rows = xt.get('data', [])
            if xt_hdrs and xt_rows:
                elements.append(Paragraph(f"<b>{xt_title}</b>", sec_title_style))
                col_w_x = 180*mm / len(xt_hdrs)
                xt_body = [xt_hdrs] + xt_rows
                if table_wrap:
                    xt_body = [[Paragraph(str(c), _cell_head) for c in xt_body[0]]] + [
                        [Paragraph(str(c), _cell_body) for c in row] for row in xt_body[1:]
                    ]
                t_x = Table(xt_body, colWidths=[col_w_x] * len(xt_hdrs))
                t_x.setStyle(TableStyle([
                    ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#334155')),
                    ('TEXTCOLOR', (0,0), (-1,0), colors.white),
                    ('FONTNAME', (0,0), (-1,0), f_bold),
                    ('FONTSIZE', (0,0), (-1,0), 7.5),
                    ('BOTTOMPADDING', (0,0), (-1,0), 4),
                    ('TOPPADDING', (0,0), (-1,0), 4),
                    ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
                    ('FONTNAME', (0,1), (-1,-1), f_norm),
                    ('FONTSIZE', (0,1), (-1,-1), 7),
                    ('ALIGN', (0,0), (-1,-1), 'CENTER'),
                ]))
                elements.append(t_x)
                elements.append(Spacer(1, 10))

    # 4. Yönetici Notu
    if manager_note:
        elements.append(Paragraph("<b>Yönetici Notu ve Teknik Değerlendirme:</b>", sec_title_style))
        note_clean = manager_note.replace('\n', '<br/>')
        elements.append(Paragraph(f"<font size=7.5 color='#334155'>{note_clean}</font>", ParagraphStyle('NoteStyle', parent=styles['Normal'], fontName=f_norm, leading=11)))
        elements.append(Spacer(1, 10))

    # 5. Altbilgi
    elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor('#CBD5E1'), spaceAfter=4))
    try:
        from config.company import footer_text as _pft
        _pf = _pft()
    except Exception:
        _pf = ""
    elements.append(Paragraph(_pf, subtitle_style))

    doc.build(elements)
    pdf_buffer.seek(0)
    return pdf_buffer.getvalue()


