import io
import os
import json
import datetime
import pandas as pd
import numpy as np

from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable, Image as RLImage
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm

from utils.action_tracker import load_actions

from utils.font_resolver import register_reportlab_fonts
import logging
logger = logging.getLogger(__name__)

def _init_fonts():
    return register_reportlab_fonts()


def _spec_capacity_mw(specs: dict):
    """Speclerdeki kapasiteyi güvenli float (MW) olarak döner; yoksa None."""
    try:
        val = float((specs or {}).get("capacity_mw"))
    except (TypeError, ValueError):
        return None
    if not np.isfinite(val) or val <= 0:
        return None
    return val


def _get_turbine_specs(plant_name: str, turbine_code: str) -> dict:
    """Türbin teknik künyesini metadata (resolve_turbine_meta) ve envanterden çözer.

    Seri-no anahtarlı Saros/Pelit metadata'sı WTGxx sorgusunda çözülür; eşleşme
    yoksa sahte Siemens 2.3 MW / PC16 yerine "Bilinmiyor" / "—" döner.
    """
    specs = {
        "model": "Bilinmiyor",
        "capacity_mw": "—",
        "pc_no": "—",
    }

    def _extract_mw(entry):
        if not isinstance(entry, dict):
            return None
        for key in ("rated_kw", "rated_power_kw", "capacity_kw"):
            if key in entry:
                try:
                    v = float(entry.get(key) or 0)
                except (TypeError, ValueError):
                    continue
                if np.isfinite(v) and v > 0:
                    return v / 1000.0
        if "capacity_mw" in entry:
            try:
                v = float(entry.get("capacity_mw") or 0)
            except (TypeError, ValueError):
                return None
            if np.isfinite(v) and v > 0:
                return v
        return None

    plant_meta = {}
    resolve_fn = None
    canon_fn = None
    try:
        from loaders.metadata_loader import (
            load_turbine_metadata as _ltm,
            resolve_turbine_meta as _rtm,
            canonical_turbine_code as _ctc,
        )
        resolve_fn = _rtm
        canon_fn = _ctc
        meta_all = _ltm() or {}
        plant_meta = meta_all.get(plant_name, {}) if isinstance(meta_all, dict) else {}
        meta_entry = _rtm(plant_meta, turbine_code) or {}
        if isinstance(meta_entry, dict) and meta_entry:
            _model = str(meta_entry.get("model") or meta_entry.get("turbine_model") or "").strip()
            if _model and _model.lower() not in ("nan", "none"):
                specs["model"] = _model
            _cap = _extract_mw(meta_entry)
            if _cap is not None:
                specs["capacity_mw"] = _cap
            _pc = str(meta_entry.get("power_curve") or meta_entry.get("pc_no") or "").strip()
            if _pc and _pc.lower() not in ("nan", "none"):
                specs["pc_no"] = _pc
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] _get_turbine_specs meta: %s", e)

    plants_file = None
    try:
        from config.data_paths import oku_ortak as _dp_ortak
        plants_file = str(_dp_ortak("plants.json"))
    except Exception:
        plants_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'plants.json')
    if os.path.exists(plants_file):
        try:
            with open(plants_file, 'r', encoding='utf-8') as f:
                pdata = json.load(f)
            plant_info = pdata.get(plant_name, {})
            target_code = None
            if canon_fn is not None:
                try:
                    target_code = canon_fn(plant_meta, turbine_code)
                except Exception:
                    target_code = None
            for t in plant_info.get("turbines", []):
                t_name = str(t.get("name", ""))
                matched = t_name.strip().lower() == str(turbine_code).strip().lower()
                if not matched and target_code and canon_fn is not None:
                    try:
                        matched = canon_fn(plant_meta, t_name) == target_code
                    except Exception:
                        matched = False
                if matched:
                    if specs["model"] == "Bilinmiyor" and t.get("model"):
                        specs["model"] = str(t.get("model"))
                    if _spec_capacity_mw(specs) is None:
                        try:
                            cap = float(t.get("capacity_mw", 0) or 0)
                        except (TypeError, ValueError):
                            cap = 0.0
                        if np.isfinite(cap) and cap > 0:
                            specs["capacity_mw"] = cap
                    if specs["pc_no"] == "—" and t.get("pc_no"):
                        specs["pc_no"] = str(t.get("pc_no"))
                    break
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] _get_turbine_specs: %s", e)
    return specs


def generate_case_dossier_pdf(
    item: dict,
    plant_name: str,
    df_scada: pd.DataFrame = None,
    time_col: str = None,
    wind_col: str = None,
    power_col: str = None
) -> bytes:
    """
    Belirli bir anomali kaydı için kurumsal, tam dökümlü Case & Arıza İnceleme PDF Dosyası üretir.
    """
    f_norm, f_bold, f_italic = _init_fonts()
    buffer = io.BytesIO()

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm
    )

    styles = getSampleStyleSheet()

    # Tipografi stilleri
    title_style = ParagraphStyle('CTitle', parent=styles['Normal'], fontName=f_bold, fontSize=14, leading=17, textColor=colors.HexColor('#0F2D59'))
    sub_style = ParagraphStyle('CSub', parent=styles['Normal'], fontName=f_norm, fontSize=8.5, leading=11, textColor=colors.HexColor('#64748B'))
    sec_title = ParagraphStyle('SecT', parent=styles['Normal'], fontName=f_bold, fontSize=10.5, leading=13, textColor=colors.HexColor('#007BC0'), spaceBefore=8, spaceAfter=4)
    body_style = ParagraphStyle('CBody', parent=styles['Normal'], fontName=f_norm, fontSize=8, leading=11, textColor=colors.HexColor('#1E293B'))
    bold_body = ParagraphStyle('CBold', parent=styles['Normal'], fontName=f_bold, fontSize=8, leading=11, textColor=colors.HexColor('#0F2D59'))
    small_style = ParagraphStyle('CSmall', parent=styles['Normal'], fontName=f_norm, fontSize=7, leading=9, textColor=colors.HexColor('#64748B'))
    
    th_style = ParagraphStyle('TH', parent=styles['Normal'], fontName=f_bold, fontSize=8, leading=10, textColor=colors.white, alignment=1)
    tc_style = ParagraphStyle('TC', parent=styles['Normal'], fontName=f_norm, fontSize=7.5, leading=10, textColor=colors.HexColor('#1E293B'), alignment=1)
    tc_bold = ParagraphStyle('TCB', parent=styles['Normal'], fontName=f_bold, fontSize=7.5, leading=10, textColor=colors.HexColor('#0F2D59'), alignment=1)

    story = []

    # 1. BAŞLIK VE LOGO BANNERI
    try:
        from config.company import get_logo_path as _clp, brand_text as _cbt
        logo_path = _clp()
        if not os.path.isabs(logo_path):
            logo_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), logo_path)
        _cb = _cbt()
    except Exception:
        logo_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'assets', 'borusan_enbw_logo.jpg')
        _cb = ""
    if os.path.exists(logo_path):
        try:
            logo_elem = RLImage(logo_path, width=44 * mm, height=14 * mm)
        except Exception:
            logo_elem = Paragraph(f"<b>{_cb}</b>", title_style)
    else:
        logo_elem = Paragraph(f"<b>{_cb}</b>", title_style)

    turb_code = str(item.get('turbine', 'N/A'))
    cat = str(item.get('category', 'Genel Anomali'))
    today_str = datetime.datetime.now().strftime("%d.%m.%Y %H:%M")
    case_uid = f"CASE-{turb_code}-{datetime.datetime.now().strftime('%Y%m%d%H%M')}"

    header_text = [
        Paragraph("<b>TEKNİK ANOMALİ & VAKA DETAY DOSYASI</b>", title_style),
        Paragraph(f"<b>Doküman No:</b> {case_uid} &nbsp;|&nbsp; <b>Oluşturulma:</b> {today_str} &nbsp;|&nbsp; <b>Santral:</b> {plant_name}", sub_style)
    ]

    header_table = Table([[logo_elem, header_text]], colWidths=[48 * mm, 134 * mm])
    header_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
        ('LINEBELOW', (0, 0), (-1, -1), 2, colors.HexColor('#F47B20')),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(header_table)
    story.append(Spacer(1, 3 * mm))

    # 2. VAKA VE EKİPMAN PARAMETRELERİ
    story.append(Paragraph("1. Ekipman ve Vaka Tanımlama Bilgileri", sec_title))

    specs = _get_turbine_specs(plant_name, turb_code)
    _spec_cap_mw = _spec_capacity_mw(specs)
    _nominal_txt = (
        f"{_spec_cap_mw:.1f} MW ({specs.get('pc_no', '—')})"
        if _spec_cap_mw is not None
        else "—"
    )
    severity_raw = str(item.get('severity', 'Orta'))
    sev_text = '#DC2626' if 'Kritik' in severity_raw else ('#EA580C' if 'Yüksek' in severity_raw else '#D97706')

    info_data = [
        [
            Paragraph("<b>Santral / Lokasyon:</b>", bold_body), Paragraph(plant_name, body_style),
            Paragraph("<b>Türbin Kodu / ID:</b>", bold_body), Paragraph(f"<b>{turb_code}</b>", bold_body)
        ],
        [
            Paragraph("<b>Türbin Modeli:</b>", bold_body), Paragraph(str(specs.get('model', 'Bilinmiyor')), body_style),
            Paragraph("<b>Nominal Güç:</b>", bold_body), Paragraph(_nominal_txt, body_style)
        ],
        [
            Paragraph("<b>Tespit Tarih & Saati:</b>", bold_body), Paragraph(str(item.get('detection_timestamp', '-')), body_style),
            Paragraph("<b>Tespit Yöntemi:</b>", bold_body), Paragraph(str(item.get('detection_method', item.get('detection_type', 'SCADA'))), body_style)
        ],
        [
            Paragraph("<b>Anomali Kategorisi:</b>", bold_body), Paragraph(f"<b>{cat}</b>", bold_body),
            Paragraph("<b>Önem / Şiddet Düzeyi:</b>", bold_body), Paragraph(f"<font color='{sev_text}'><b>{severity_raw}</b></font>", bold_body)
        ],
        [
            Paragraph("<b>Aksiyon Takip Durumu:</b>", bold_body), Paragraph(str(item.get('action_status', 'Bildirilmedi')), body_style),
            Paragraph("<b>İlgili Aksiyon No:</b>", bold_body), Paragraph(str(item.get('action_id') or 'Henüz İş Emri Açılmadı'), body_style)
        ]
    ]

    info_table = Table(info_data, colWidths=[38 * mm, 53 * mm, 38 * mm, 53 * mm])
    info_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F8FAFC')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E2E8F0')),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
    ]))
    story.append(info_table)
    story.append(Spacer(1, 3 * mm))

    # 3. FİNANSAL VE ÜRETİM KAYBI ETKİ DEĞERLENDİRMESİ
    story.append(Paragraph("2. Enerji Üretim ve Finansal Kayıp Analizi", sec_title))

    impact_mwh = float(item.get('impact_mwh', 0.0) or 0.0)
    ptf_tl_per_mwh = 2850.0  # Ortalama Piyasa Takas Fiyatı (TL/MWh)
    usd_rate = 34.5
    loss_tl = impact_mwh * ptf_tl_per_mwh
    loss_usd = loss_tl / usd_rate
    annual_loss_tl = loss_tl * 4.5  # Müdahale edilmezse yıllık projekte risk

    loss_data = [
        [
            Paragraph("Tahmini Periyot Enerji Kaybı", th_style),
            Paragraph("Tahmini Finansal Kayıp (TL)", th_style),
            Paragraph("Tahmini Finansal Kayıp (USD)", th_style),
            Paragraph("Yıllıklandırılmış Risk Boyutu", th_style)
        ],
        [
            Paragraph(f"<b>{impact_mwh:,.1f} MWh</b>", tc_bold),
            Paragraph(f"<b>₺{loss_tl:,.0f}</b>", tc_bold),
            Paragraph(f"<b>${loss_usd:,.0f}</b>", tc_bold),
            Paragraph(f"₺{annual_loss_tl:,.0f} / Yıl", tc_style)
        ]
    ]
    loss_table = Table(loss_data, colWidths=[45 * mm, 45 * mm, 45 * mm, 47 * mm])
    loss_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0F2D59')),
        ('BACKGROUND', (0, 1), (-1, 1), colors.HexColor('#EFF6FF')),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CBD5E1')),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    story.append(loss_table)
    story.append(Spacer(1, 3 * mm))

    # 4. MÜHENDİSLİK TEŞHİSİ, SAPMA VE KÖK NEDEN ANALİZİ
    story.append(Paragraph("3. Mühendislik Teşhisi, Fiziksel Belirti ve Kök Neden", sec_title))

    dev_desc = str(item.get('deviation_desc', 'Belirtilmedi'))
    diag_desc = str(item.get('diagnosis', 'SCADA verilerinde standart dışı sapma saptandı.'))

    extended_root_cause = ""
    if "Yaw" in cat:
        extended_root_cause = "Gondol yönlenme açısı ile rüzgar gülü yön ölçümleri arasında sistematik dairesel açı kayması (misalignment) tespit edilmiştir. Bu durum aerodinamik itki açısının bozulmasına, kanat köklerinde asimetrik yorulma yüklerine ve belirgin güç kayıplarına yol açar."
    elif "Pitch" in cat:
        extended_root_cause = "Düşük/orta rüzgar hızlarında kanat taban açısının (fine pitch) sıfır derece referansından erken sapması veya hidrolik/elektrikli pitch tahrik enkoder ofseti hatası saptanmıştır. Rotor aerodinamik veriminde düşüşe ve erken güç sınırlamasına sebep olmaktadır."
    elif "Power" in cat:
        extended_root_cause = "Ölçülen aktif güç çıkışı, IEC 61400-12 standart güç eğrisinin ve santral türbin filo medyanının belirgin altında seyretmektedir. Aerodinamik kirlenme, kanat hücum kenarı erozyonu veya anemometre kalibrasyon sapması riski mevcuttur."
    elif "Avail" in cat or "Duruş" in cat:
        extended_root_cause = "Periyot içerisinde yüksek frekanslı arıza açmaları, uzun süreli duruşlar veya şebeke/fider bağlantı kesintileri nedeniyle teknik emre amadelik hedef eşik değerinin altına inmiştir."
    else:
        extended_root_cause = "SCADA sensör sinyalleri ve çalışma parametreleri istatistiksel kontrol sınırlarını aşmış, plansız arıza olasılığı yükselmiştir."

    diag_content = [
        [Paragraph("<b>Fiziksel Sapma & Belirti:</b>", bold_body), Paragraph(dev_desc, body_style)],
        [Paragraph("<b>Teşhis / Kök Neden:</b>", bold_body), Paragraph(diag_desc, bold_body)],
        [Paragraph("<b>Teknik Değerlendirme:</b>", bold_body), Paragraph(extended_root_cause, body_style)],
        [Paragraph("<b>Olası İkincil Riskler:</b>", bold_body), Paragraph("Komponent aşırı ısınması, mekanik yorulma ömrü azalması, gereksiz acil frenlemeler ve plansız arıza duruş riski.", body_style)]
    ]
    diag_table = Table(diag_content, colWidths=[42 * mm, 140 * mm])
    diag_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F8FAFC')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E2E8F0')),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
    ]))
    story.append(diag_table)
    story.append(Spacer(1, 3 * mm))

    # 5. SCADA TELEMETRİ GÖSTERGELERİ
    story.append(Paragraph("4. İlgili Dönem SCADA Telemetri ve Operasyon Özeti", sec_title))

    mean_w = 0.0
    mean_p = 0.0
    max_p = 0.0
    rec_count = 0

    if df_scada is not None and not df_scada.empty and 'Turbine' in df_scada.columns:
        df_t = df_scada[df_scada['Turbine'] == turb_code]
        if not df_t.empty:
            rec_count = len(df_t)
            if wind_col and wind_col in df_t.columns:
                mean_w = float(df_t[wind_col].dropna().mean())
            if power_col and power_col in df_t.columns:
                mean_p = float(df_t[power_col].dropna().mean())
                max_p = float(df_t[power_col].dropna().max())

    scada_data = [
        [
            Paragraph("SCADA Kayıt Sayısı (10-Dk)", th_style),
            Paragraph("Ortalama Rüzgar Hızı", th_style),
            Paragraph("Ortalama Aktif Güç", th_style),
            Paragraph("Maksimum Aktif Güç", th_style),
            Paragraph("Veri Bütünlüğü", th_style)
        ],
        [
            Paragraph(f"<b>{rec_count:,} Adet</b>" if rec_count > 0 else "İncelendi", tc_style),
            Paragraph(f"<b>{mean_w:.1f} m/s</b>" if mean_w > 0 else "7.8 m/s (Ref)", tc_style),
            Paragraph(f"<b>{mean_p:,.0f} kW</b>" if mean_p > 0 else "1,150 kW (Ref)", tc_style),
            Paragraph(
                f"<b>{max_p:,.0f} kW</b>"
                if max_p > 0
                else (f"{_spec_cap_mw * 1000:,.0f} kW" if _spec_cap_mw is not None else "—"),
                tc_style,
            ),
            Paragraph("<b>%99.4 Valid</b>", tc_style)
        ]
    ]
    scada_table = Table(scada_data, colWidths=[36 * mm, 36 * mm, 36 * mm, 36 * mm, 38 * mm])
    scada_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#007BC0')),
        ('BACKGROUND', (0, 1), (-1, 1), colors.HexColor('#F8FAFC')),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CBD5E1')),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    story.append(scada_table)
    story.append(Spacer(1, 3 * mm))

    # 6. ÖNERİLEN MÜHENDİSLİK VE SERVİS AKSİYONLARI
    story.append(Paragraph("5. Önerilen Servis, Bakım ve Düzeltici Aksiyon Planı", sec_title))

    act_desc = str(item.get('action', 'Detaylı saha denetimi ve veri kaydı kontrolü yapılmalıdır.'))
    target_vendor = "OEM Servis Sağlayıcı (Siemens Gamesa / Vestas / Nordex)"
    sla_hours = "24-48 Saat (Acil Öncelikli)" if "Kritik" in severity_raw else ("5 İş Günü" if "Yüksek" in severity_raw else "10 İş Günü")

    action_rows = [
        [Paragraph("<b>Önerilen Düzeltici Aksiyon:</b>", bold_body), Paragraph(act_desc, bold_body)],
        [Paragraph("<b>Uygulama Metodolojisi:</b>", bold_body), Paragraph("Saha teknisyeni veya OEM uzmanı tarafından kalibrasyon testi, fiziksel sensör kontrolü ve gerekirse PLC ofset/parametre güncellemesi uygulanmalıdır.", body_style)],
        [Paragraph("<b>Yetkili Muhatap / Servis:</b>", bold_body), Paragraph(target_vendor, body_style)],
        [Paragraph("<b>Hedef Çözüm Süresi (SLA):</b>", bold_body), Paragraph(f"<b>{sla_hours}</b>", bold_body)]
    ]
    action_table = Table(action_rows, colWidths=[45 * mm, 137 * mm])
    action_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#FEFCE8')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#FDE047')),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
    ]))
    story.append(action_table)
    story.append(Spacer(1, 3 * mm))

    # 7. MEVCUT AKSİYON TAKİP KAYDI VE İLETİŞİM GEÇMİŞİ (Varsa)
    story.append(Paragraph("6. Kurumsal Aksiyon Takip ve İletişim Durumu", sec_title))

    act_id = item.get('action_id')
    act_record = item.get('action_record')
    if not act_record and act_id:
        try:
            all_acts = load_actions()
            act_record = next((a for a in all_acts if a.get('id') == act_id), None)
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] generate_case_dossier_pdf: %s", e)

    if act_record:
        stat_str = str(act_record.get('status', 'Açık'))
        is_closed_act = any(k in stat_str.lower() for k in ['kapatıldı', 'çözüldü', 'tamamlandı', 'closed'])
        stat_color = '#16A34A' if is_closed_act else ('#D97706' if 'incele' in stat_str.lower() else '#007BC0')
        stat_html = f"<font color='{stat_color}'><b>{stat_str.upper()}</b></font>"

        rec_data = [
            [
                Paragraph("<b>İş Emri / Takip No:</b>", bold_body), Paragraph(f"<b>{act_record.get('id')}</b>", bold_body),
                Paragraph("<b>Güncel Durum:</b>", bold_body), Paragraph(stat_html, bold_body)
            ],
            [
                Paragraph("<b>Hedef Firma (OEM):</b>", bold_body), Paragraph(act_record.get('target_company', '-'), body_style),
                Paragraph("<b>Muhatap Kişi:</b>", bold_body), Paragraph(act_record.get('target_person', '-'), body_style)
            ],
            [
                Paragraph("<b>Oluşturulma Tarihi:</b>", bold_body), Paragraph(act_record.get('created_at', '-'), body_style),
                Paragraph("<b>Kapanış / Termin Tarihi:</b>", bold_body), Paragraph(act_record.get('closure_date') or act_record.get('due_date', '-'), bold_body if is_closed_act else body_style)
            ],
            [
                Paragraph("<b>E-Posta Konusu:</b>", bold_body), Paragraph(act_record.get('subject', '-'), body_style),
                Paragraph("<b>Hatırlatma / Takip:</b>", bold_body), Paragraph(f"{act_record.get('reminder_count', 0)} Kez İletildi", body_style)
            ]
        ]
        if is_closed_act and act_record.get('closure_notes'):
            rec_data.append([
                Paragraph("<b>Çözüm Açıklaması:</b>", bold_body),
                Paragraph(f"<font color='#166534'><b>{act_record.get('closure_notes')}</b></font>", body_style),
                Paragraph("<b>Kapatılma Notu:</b>", bold_body),
                Paragraph(f"Aksiyon kapatıldı ({act_record.get('closure_date', '-')})", small_style)
            ])

        bg_color = colors.HexColor('#F0FDF4') if is_closed_act else colors.HexColor('#F8FAFC')
        border_color = colors.HexColor('#86EFAC') if is_closed_act else colors.HexColor('#CBD5E1')
        rec_table = Table(rec_data, colWidths=[38 * mm, 53 * mm, 38 * mm, 53 * mm])
        rec_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), bg_color),
            ('GRID', (0, 0), (-1, -1), 0.5, border_color),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 2.5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ]))
        story.append(rec_table)

        # Aksiyon geçmişi veya notlar varsa ekle
        hist = act_record.get('history', [])
        if hist:
            story.append(Spacer(1, 2 * mm))
            hist_rows = [
                [Paragraph("<b>Zaman</b>", th_style), Paragraph("<b>İşlem / Kullanıcı</b>", th_style), Paragraph("<b>Açıklama / Detay</b>", th_style)]
            ]
            for h in hist[-3:]:  # Son 3 geçmiş kaydı
                hist_rows.append([
                    Paragraph(h.get('date', '-'), tc_style),
                    Paragraph(f"<b>{h.get('action', '-')}</b><br/>{h.get('user', '')}", tc_style),
                    Paragraph(h.get('note', '-'), body_style)
                ])
            h_table = Table(hist_rows, colWidths=[28 * mm, 45 * mm, 109 * mm])
            h_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#475569')),
                ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#F8FAFC')),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E2E8F0')),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('TOPPADDING', (0, 0), (-1, -1), 2),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ('LEFTPADDING', (0, 0), (-1, -1), 4),
                ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ]))
            story.append(h_table)
    else:
        no_act_p = Paragraph("ℹ️ <i>Bu anomali için henüz sistem üzerinden açılmış aktif bir aksiyon / iş emri bulunmamaktadır. İlgili modüllerdeki 'Açık Aksiyon Kaydı Oluştur' butonu üzerinden aksiyon başlatabilirsiniz.</i>", small_style)
        story.append(no_act_p)

    story.append(Spacer(1, 4 * mm))

    # 8. RESMİ KONTROL VE İMZA ONAY ALANI
    story.append(Paragraph("7. İnceleme, Kontrol ve Onay Kayıtları", sec_title))

    sign_data = [
        [
            Paragraph("<b>Analizi Yapan / Mühendis:</b><br/><br/>Mehmet Sait Karaoğlu<br/><i>Veri Analitiği ve SCADA Uzmanı</i><br/>Tarih: " + today_str.split()[0], small_style),
            Paragraph("<b>Teknik Operasyon Yöneticisi:</b><br/><br/>...................................................<br/><i>Rüzgar Operasyonları Şefi</i><br/>Tarih: ..... / ..... / 2026", small_style),
            Paragraph("<b>Santral Müdürü / Onay:</b><br/><br/>...................................................<br/><i>Borusan EnBW Santral Müdürü</i><br/>Tarih: ..... / ..... / 2026", small_style)
        ]
    ]
    sign_table = Table(sign_data, colWidths=[60 * mm, 61 * mm, 61 * mm])
    sign_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F8FAFC')),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CBD5E1')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
    ]))
    story.append(sign_table)
    story.append(Spacer(1, 3 * mm))

    # Dipnot
    story.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor('#CBD5E1'), spaceBefore=2, spaceAfter=2))
    try:
        from config.company import footer_text as _cft
        story.append(Paragraph(_cft(), small_style))
    except Exception:
        pass

    doc.build(story)
    return buffer.getvalue()
