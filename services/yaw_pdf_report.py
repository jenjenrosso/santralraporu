import io
import datetime
import pandas as pd
import numpy as np
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm

from utils.font_resolver import register_reportlab_fonts
import logging
logger = logging.getLogger(__name__)

def _setup_fonts():
    return register_reportlab_fonts()

def generate_turbine_yaw_audit_pdf(
    turbine: str,
    target_row: dict,
    df_scada_full: pd.DataFrame,
    plant_name: str,
    time_col: str,
    wind_col: str,
    power_col: str,
    abs_dir_col: str,
    date_start_str: str,
    date_end_str: str,
    w_min: float = 4.0,
    w_max: float = 12.0,
    p_min: float = 50.0
) -> bytes:
    """
    Seçilen tek bir türbin için 4 Adımlı Statik Yaw Sapması ve Kalibrasyon Denetim PDF Raporu üretir.
    1. Adım: Veri Kapsamı & Filtre Kriterleri
    2. Adım: Dairesel Fark Formülü & Komşu Medyan Kümeleme
    3. Adım: SCADA Zaman-Senkron Kanıt Kayıtları (Tablo)
    4. Adım: Durum Ne Zaman Başladı? (Ofset Tarihçesi & Kök Neden Analizi)
    """
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm
    )

    f_norm, f_bold, f_italic = _setup_fonts()
    styles = getSampleStyleSheet()

    # Custom typography
    style_title = ParagraphStyle(
        'DocTitle', parent=styles['Normal'],
        fontName=f_bold, fontSize=16, leading=20, textColor=colors.HexColor('#0F2D59')
    )
    style_subtitle = ParagraphStyle(
        'DocSub', parent=styles['Normal'],
        fontName=f_norm, fontSize=9, leading=13, textColor=colors.HexColor('#64748B')
    )
    style_h1 = ParagraphStyle(
        'SecH1', parent=styles['Normal'],
        fontName=f_bold, fontSize=11, leading=15, textColor=colors.HexColor('#007BC0'),
        spaceBefore=6, spaceAfter=3
    )
    style_body = ParagraphStyle(
        'Body', parent=styles['Normal'],
        fontName=f_norm, fontSize=8.5, leading=12, textColor=colors.HexColor('#1E293B')
    )
    style_bold_body = ParagraphStyle(
        'BodyBold', parent=styles['Normal'],
        fontName=f_bold, fontSize=8.5, leading=12, textColor=colors.HexColor('#0F172A')
    )
    style_code = ParagraphStyle(
        'CodeStyle', parent=styles['Normal'],
        fontName=f_bold, fontSize=8.5, leading=12, textColor=colors.HexColor('#0284C7')
    )
    style_tbl_header = ParagraphStyle(
        'TH', parent=styles['Normal'],
        fontName=f_bold, fontSize=8, leading=10, textColor=colors.white, alignment=1
    )
    style_tbl_cell = ParagraphStyle(
        'TC', parent=styles['Normal'],
        fontName=f_norm, fontSize=7.5, leading=10, textColor=colors.HexColor('#1E293B'), alignment=1
    )
    style_tbl_cell_bold = ParagraphStyle(
        'TCB', parent=styles['Normal'],
        fontName=f_bold, fontSize=7.5, leading=10, textColor=colors.HexColor('#0F172A'), alignment=1
    )

    story = []

    # -------------------------------------------------------------
    # 0. HEADER & METRIC BANNER
    # -------------------------------------------------------------
    status_text = str(target_row.get('Status', ''))
    bias_val = float(target_row.get('Spatial_Yaw_Bias', 0.0))
    plc_offset = float(target_row.get('Rec_PLC_Offset', 0.0))
    
    header_data = [
        [
            Paragraph(f"<b>{plant_name}</b> | Rüzgar Türbini Statik Yaw Sapması Denetim Raporu", style_subtitle),
            Paragraph(f"Tarih: {datetime.date.today().strftime('%d.%m.%Y')}", ParagraphStyle('TR', parent=style_subtitle, alignment=2))
        ],
        [
            Paragraph(f"<b>{turbine}</b> — Statik Yaw &amp; Kalibrasyon Kök Neden Analizi", style_title),
            Paragraph(f"<b>Durum:</b> {status_text}", ParagraphStyle('TR2', parent=style_bold_body, alignment=2, textColor=colors.HexColor('#991B1B') if '🔴' in status_text else colors.HexColor('#059669')))
        ]
    ]
    t_head = Table(header_data, colWidths=[130*mm, 52*mm])
    t_head.setStyle(TableStyle([
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('BOTTOMPADDING', (0,0), (-1,-1), 2),
        ('TOPPADDING', (0,0), (-1,-1), 1),
    ]))
    story.append(t_head)
    story.append(Spacer(1, 2*mm))
    story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor('#007BC0'), spaceAfter=8))

    # KPI Highlight Box
    kpi_box = [
        [
            Paragraph("<b>Tespit Edilen Statik Yaw Sapması:</b>", style_body),
            Paragraph(f"<font color='{'#991B1B' if abs(bias_val)>=5 else '#059669'}'><b>{bias_val:+.2f}°</b></font>", style_bold_body),
            Paragraph("<b>Önerilen PLC Ofseti:</b>", style_body),
            Paragraph(f"<font color='#007BC0'><b>{plc_offset:+.2f}°</b></font>", style_bold_body),
            Paragraph("<b>En Yakın Komşu:</b>", style_body),
            Paragraph(f"<b>{target_row.get('Nearest_Turbine', '-')}</b> ({target_row.get('Nearest_Dist_m', 0):.0f}m)", style_body),
        ]
    ]
    t_kpi = Table(kpi_box, colWidths=[40*mm, 20*mm, 32*mm, 20*mm, 28*mm, 42*mm])
    t_kpi.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), colors.HexColor('#F8FAFC')),
        ('BOX', (0,0), (-1,-1), 0.8, colors.HexColor('#CBD5E1')),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('TOPPADDING', (0,0), (-1,-1), 4),
        ('BOTTOMPADDING', (0,0), (-1,-1), 4),
    ]))
    story.append(t_kpi)
    story.append(Spacer(1, 4*mm))

    # -------------------------------------------------------------
    # 1. ADIM: VERİ KAPSAMI VE FİLTRELEME KRİTERLERİ
    # -------------------------------------------------------------
    story.append(Paragraph("1. Adım: Veri Kapsamı ve Filtreleme Kriterleri", style_h1))
    step1_desc = (
        f"Analiz, <b>{plant_name}</b> sahasındaki SCADA veritabanından "
        f"<b>{date_start_str}</b> ile <b>{date_end_str}</b> tarihleri arasındaki tüm 10 dakikalık kayıtlar taranarak gerçekleştirilmiştir. "
        f"Rüzgar takip sisteminin kapalı çevrimde çalıştığı ve güvenilir açı verisi ürettiği anları izole etmek için şu filtreler uygulanmıştır:<br/>"
        f"• <b>Çalışma Rüzgar Hızı Aralığı:</b> {w_min:.1f} m/s – {w_max:.1f} m/s (Düşük rüzgardaki kararsız fırıldak dönüşleri filtrelenmiştir)<br/>"
        f"• <b>Minimum Aktif Güç:</b> {p_min:.0f} kW (Türbinin şebekeye senkron ve aktif üretimde olduğu saatler)<br/>"
        f"• <b>Eşleştirilen Coğrafi Komşular (k-NN):</b> {target_row.get('Neighbors_Detail', '-')}"
    )
    story.append(Paragraph(step1_desc, style_body))
    story.append(Spacer(1, 3*mm))

    # -------------------------------------------------------------
    # 2. ADIM: DAİRESEL FARK FORMÜLÜ VE MEDYAN KÜMELEME
    # -------------------------------------------------------------
    story.append(Paragraph("2. Adım: Dairesel Fark Formülü ve Matematiksel Medyan İşlemleri", style_h1))
    step2_desc = (
        f"Rüzgar yönü dairesel ($0° - 360°$) olduğundan; Kuzey geçişlerindeki ($359° \\leftrightarrow 1°$) atlamaları doğru hesaplamak adına "
        f"zaman-senkron her kayıt için standart <b>Dairesel Açısal Fark Formülü</b> işletilmiştir:<br/>"
        f"&nbsp;&nbsp;&nbsp;&nbsp;<b>Δθ = ((θ_{{{turbine}}} - θ_{{Komşu}} + 180°) mod 360°) - 180°</b><br/>"
        f"Dönem boyunca her bir komşu ile olan farkların medyanı alınarak santral topografyası ve tek bir sensör arızası riski elenmiştir:"
    )
    story.append(Paragraph(step2_desc, style_body))
    story.append(Spacer(1, 2*mm))

    # Komşu medyan detay tablosu
    neighbor_details_str = str(target_row.get('Neighbors_Detail', ''))
    n_tokens = [tok.strip() for tok in neighbor_details_str.split('|') if tok.strip()]
    n_table_rows = [[
        Paragraph("Komşu Türbin", style_tbl_header),
        Paragraph("Mesafe", style_tbl_header),
        Paragraph(f"{turbine} ile Medyan Açısal Farkı", style_tbl_header),
        Paragraph("Yorum / Etki", style_tbl_header)
    ]]
    for tok in n_tokens:
        # Example: WTG29 (241m: -84.0°)
        try:
            parts = tok.split('(')
            n_name = parts[0].strip()
            sub_parts = parts[1].replace(')', '').split(':')
            n_dist = sub_parts[0].strip()
            n_diff = sub_parts[1].strip()
            n_table_rows.append([
                Paragraph(f"<b>{n_name}</b>", style_tbl_cell_bold),
                Paragraph(n_dist, style_tbl_cell),
                Paragraph(f"<b>{n_diff}</b>", style_tbl_cell_bold),
                Paragraph("Kalıcı sapma / açısal kayıklık", style_tbl_cell)
            ])
        except Exception:
            n_table_rows.append([Paragraph(tok, style_tbl_cell), Paragraph("-", style_tbl_cell), Paragraph("-", style_tbl_cell), Paragraph("-", style_tbl_cell)])

    n_table_rows.append([
        Paragraph(f"<b>3-NN Medyan Bileşkesi</b>", style_tbl_cell_bold),
        Paragraph("<b>Cluster Bias</b>", style_tbl_cell),
        Paragraph(f"<b>{bias_val:+.2f}°</b>", style_tbl_cell_bold),
        Paragraph(f"<b>Önerilen PLC Ofseti: {plc_offset:+.2f}°</b>", style_tbl_cell_bold)
    ])

    t_neighbors = Table(n_table_rows, colWidths=[35*mm, 28*mm, 45*mm, 74*mm])
    t_neighbors.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0F2D59')),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
        ('BACKGROUND', (0,-1), (-1,-1), colors.HexColor('#F1F5F9')),
        ('TOPPADDING', (0,0), (-1,-1), 3),
        ('BOTTOMPADDING', (0,0), (-1,-1), 3),
    ]))
    story.append(t_neighbors)
    story.append(Spacer(1, 4*mm))

    # -------------------------------------------------------------
    # 3. ADIM: SCADA ZAMAN-SENKRON KANIT KAYITLARI (NUMUNELER)
    # -------------------------------------------------------------
    story.append(Paragraph(f"3. Adım: SCADA Zaman-Senkron Kanıt Kayıtları ({turbine} vs. Komşuları)", style_h1))
    
    # Extract real 8 sample rows from scada
    sample_rows = []
    nearest_n = target_row.get('Nearest_Turbine', '')
    if df_scada_full is not None and not df_scada_full.empty and abs_dir_col in df_scada_full.columns:
        try:
            m_act = (
                (df_scada_full[wind_col] >= w_min) & 
                (df_scada_full[wind_col] <= w_max) & 
                (df_scada_full[power_col] > p_min)
            )
            df_active_sample = df_scada_full[m_act]
            piv_sample = df_active_sample.pivot_table(index=time_col, columns='Turbine', values=abs_dir_col)
            
            if turbine in piv_sample.columns and nearest_n in piv_sample.columns:
                pair_df = piv_sample[[turbine, nearest_n]].dropna().copy()
                pair_df['diff'] = ((pair_df[turbine] - pair_df[nearest_n] + 180.0) % 360.0) - 180.0
                
                # Pick 6 nicely distributed samples
                idx_len = len(pair_df)
                if idx_len > 0:
                    step = max(1, idx_len // 7)
                    chosen_indices = [min(i * step, idx_len - 1) for i in range(min(7, idx_len))]
                    chosen_sub = pair_df.iloc[chosen_indices]
                    
                    for ts, r in chosen_sub.iterrows():
                        ts_str = pd.to_datetime(ts).strftime('%d.%m.%Y %H:%M')
                        sample_rows.append([
                            Paragraph(ts_str, style_tbl_cell),
                            Paragraph(f"{r[turbine]:.1f}°", style_tbl_cell_bold),
                            Paragraph(f"{r[nearest_n]:.1f}°", style_tbl_cell),
                            Paragraph(f"<b>{r['diff']:+.1f}°</b>", style_tbl_cell_bold),
                            Paragraph("Aynı anda esen rüzgarda sabit sapma", style_tbl_cell)
                        ])
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] generate_turbine_yaw_audit_pdf: %s", e)

    scada_table_data = [[
        Paragraph("Zaman Damgası (Timestamp)", style_tbl_header),
        Paragraph(f"{turbine} Rüzgar Yönü", style_tbl_header),
        Paragraph(f"{nearest_n} Rüzgar Yönü", style_tbl_header),
        Paragraph("Açısal Fark (Δθ)", style_tbl_header),
        Paragraph("SCADA Durum Tespiti", style_tbl_header)
    ]]
    if sample_rows:
        scada_table_data.extend(sample_rows)
    else:
        scada_table_data.append([Paragraph("Seçilen kriterlerde numune bulunamadı", style_tbl_cell)] * 5)

    t_scada = Table(scada_table_data, colWidths=[38*mm, 32*mm, 32*mm, 28*mm, 52*mm])
    t_scada.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0F2D59')),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#F8FAFC')]),
        ('TOPPADDING', (0,0), (-1,-1), 2.5),
        ('BOTTOMPADDING', (0,0), (-1,-1), 2.5),
    ]))
    story.append(t_scada)
    story.append(Spacer(1, 4*mm))

    # -------------------------------------------------------------
    # 4. ADIM: DURUM NE ZAMAN BAŞLADI? (OFSET TARİHÇESİ VE KÖK NEDEN)
    # -------------------------------------------------------------
    story.append(Paragraph("4. Adım: Durum Ne Zaman Başladı? (Tarihçe &amp; Kök Neden Analizi)", style_h1))
    
    # Check monthly progression if full data is available
    history_findings = []
    if df_scada_full is not None and not df_scada_full.empty and abs_dir_col in df_scada_full.columns:
        try:
            df_temp = df_scada_full.copy()
            df_temp['Month'] = pd.to_datetime(df_temp[time_col]).dt.to_period('M')
            t_sub = df_temp[df_temp['Turbine'] == turbine]
            n_sub = df_temp[df_temp['Turbine'] == nearest_n]
            m_join = pd.merge(
                t_sub[[time_col, 'Month', abs_dir_col]],
                n_sub[[time_col, abs_dir_col]],
                on=time_col, suffixes=('_t', '_n')
            )
            m_join['diff'] = ((m_join[f'{abs_dir_col}_t'] - m_join[f'{abs_dir_col}_n'] + 180.0) % 360.0) - 180.0
            
            monthly_medians = m_join.groupby('Month')['diff'].median()
            for m_p, med_val in monthly_medians.items():
                history_findings.append(f"{m_p}: <b>{med_val:+.1f}°</b>")
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] generate_turbine_yaw_audit_pdf: %s", e)

    history_str = " | ".join(history_findings) if history_findings else "Tarihsel aylık veri bulunamadı."
    
    if abs(bias_val) > 15.0:
        root_cause_explanation = (
            f"<b>Kritik Teşhis:</b> {turbine} türbininde tespit edilen <b>{bias_val:+.2f}°</b> sapma, fiziksel bir aerodinamik yaw hatasından "
            f"ziyade doğrudan <b>SCADA Nacelle Pozisyonu / Gerçek Kuzey (North Calibration) Enkoder Kaymasıdır</b>. "
            f"Türbin bu derece yüksek bir açıyla rüzgara yan durarak elektrik üretemez; dolayısıyla türbin fiziksel olarak rüzgara dönmekte fakat "
            f"kontrolör / SCADA'ya açı değerini yaklaşık <b>{abs(bias_val):.1f}° kayık</b> bildirmektedir.<br/><br/>"
            f"<b>Aylık Sapma Geçmişi ({turbine} vs {nearest_n}):</b><br/>"
            f"{history_str}<br/><br/>"
            f"<b>Önerilen Saha Mühendisliği Aksiyonu:</b><br/>"
            f"1. Türbin gövdesinde (nacelle) kablo büküm (cable untwist) sayacı ve enkoder sıfırlaması kontrol edilmelidir.<br/>"
            f"2. Gerçek Kuzey (North Alignment) kalibrasyonu yapılarak SCADA parametrelerine <b>{plc_offset:+.2f}°</b> düzeltme ofseti tanımlanmalıdır.<br/>"
            f"3. Rüzgar gülü fiziksel montaj pimi ve flanş mekanik boşlukları kontrol edilmelidir."
        )
    else:
        root_cause_explanation = (
            f"<b>Aerodinamik Değerlendirme:</b> {turbine} türbininde tespit edilen <b>{bias_val:+.2f}°</b> sapma, "
            f"rüzgar gülünün (wind vane) montaj hizalamasından kaynaklanan <b>Aerodinamik Statik Yaw Sapmasıdır</b>. "
            f"Bu durum türbinin rüzgarı hafif yan almasına ve yıllık yaklaşık <b>%{target_row.get('Power_Loss_Pct', 0):.2f}</b> "
            f"(~{target_row.get('Lost_MWh', 0):.1f} MWh) üretim kaybı yaşamasına neden olmaktadır.<br/><br/>"
            f"<b>Aylık Sapma Geçmişi ({turbine} vs {nearest_n}):</b><br/>"
            f"{history_str}<br/><br/>"
            f"<b>Önerilen Saha Mühendisliği Aksiyonu:</b><br/>"
            f"1. Türbin kontrolörüne (PLC) <b>{plc_offset:+.2f}°</b> Yaw Kalibrasyon Ofseti girilmelidir.<br/>"
            f"2. Gövde üstü rüzgar gülü montaj açısı bir sonraki periyodik bakımda mekanik olarak doğrulanmalıdır."
        )

    t_box_root = Table([[Paragraph(root_cause_explanation, style_body)]], colWidths=[182*mm])
    t_box_root.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), colors.HexColor('#FEF2F2') if abs(bias_val)>15 else colors.HexColor('#FFFBEB')),
        ('BOX', (0,0), (-1,-1), 1, colors.HexColor('#EF4444') if abs(bias_val)>15 else colors.HexColor('#F59E0B')),
        ('TOPPADDING', (0,0), (-1,-1), 6),
        ('BOTTOMPADDING', (0,0), (-1,-1), 6),
        ('LEFTPADDING', (0,0), (-1,-1), 8),
        ('RIGHTPADDING', (0,0), (-1,-1), 8),
    ]))
    story.append(t_box_root)

    # Footer note
    story.append(Spacer(1, 4*mm))
    story.append(Paragraph(
        "<i>Not: Bu denetim raporu Antigravity SCADA Analitik Motoru tarafından otomatik olarak derlenmiştir. "
        "Veriler 10 dakikalık zaman-senkron SCADA kayıtlarına dayanmaktadır.</i>",
        ParagraphStyle('Foot', parent=styles['Normal'], fontName=f_italic, fontSize=7, textColor=colors.HexColor('#94A3B8'))
    ))

    doc.build(story)
    return buf.getvalue()
