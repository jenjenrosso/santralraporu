"""
Kurumsal E-Posta Sablon ve HTML Uretim Modulu (Mail Builder)
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu

Tum anomali bildirim e-postalarinin (Power Curve, Yaw Misalignment,
Pitch Dinamikleri, Utility Availability ve Manuel OEM Bildirimi)
HTML govde ve tablo sablonlarini kurumsal kimlige uygun olarak uretir.
"""

from typing import List, Dict, Any


def build_power_curve_email_html(
    df_anomalies,
    df_sub_threshold,
    recipient_emails: List[str],
    cc_emails: List[str],
    plant_name: str,
    date_str: str,
    threshold_pct: float,
    chart_base64: str = "",
    for_outlook: bool = False,
    tot_loss_mwh: float = 0.0,
    tot_sub_loss: float = 0.0
) -> str:
    """Power Curve anomali bildirimi icin tam HTML e-posta govdesi uretir."""
    img_src_tag = (
        '<img src="cid:anomaly_chart" alt="Power Curve Chart" style="max-width: 100%; border: 1px solid #e2e8f0; border-radius: 8px;" />'
        if for_outlook else
        f'<img src="data:image/png;base64,{chart_base64}" alt="Power Curve Chart" style="max-width: 100%; border: 1px solid #e2e8f0; border-radius: 8px;" />'
    ) if chart_base64 else ""
    chart_section_html = f"""
            <div style='margin: 22px 0; text-align: center;'>
                <div style='font-size: 13px; font-weight: bold; color: #1e293b; margin-bottom: 8px;'>📈 Guc Egrisi ve Anomali Dagilim Grafigi:</div>
                {img_src_tag}
            </div>""" if chart_base64 else ""
    to_display = ", ".join(recipient_emails) if recipient_emails else "—"
    cc_display = ", ".join(cc_emails) if cc_emails else "—"

    # Tablo satirlari
    rows_html = ""
    if df_anomalies is not None and not df_anomalies.empty:
        for r_anom in df_anomalies.itertuples():
            r = r_anom._asdict()
            rows_html += f"""
            <tr style='border-bottom: 1px solid #e2e8f0;'>
                <td style='padding: 8px 12px; font-weight: bold; color: #007BC0;'>{r.get('Turbine', '-')}</td>
                <td style='padding: 8px 12px; color: #64748b;'>{r.get('PC_No', '-')}</td>
                <td style='padding: 8px 12px; text-align: right;'>{float(r.get('Gross_Expected_MWh', 0.0)):,.1f}</td>
                <td style='padding: 8px 12px; text-align: right;'>{float(r.get('Actual_MWh', 0.0)):,.1f}</td>
                <td style='padding: 8px 12px; text-align: right; color: #64748b;'>-{float(r.get('Downtime_Loss_MWh', 0.0)):,.1f}</td>
                <td style='padding: 8px 12px; text-align: right; color: #ef4444; font-weight: bold;'>-{float(r.get('Underperf_Loss_MWh', 0.0)):,.1f}</td>
                <td style='padding: 8px 12px; text-align: center; color: #dc2626; font-weight: bold; background: #fee2e2; border-radius: 4px;'>%{float(r.get('Deviation_Pct', 0.0)):.1f}</td>
                <td style='padding: 8px 12px; font-size: 11px; color: #334155;'>{r.get('Action_Note', '-')}</td>
            </tr>
            """
    else:
        rows_html = f"""
        <tr>
            <td colspan='8' style='padding: 12px; text-align: center; color: #16a34a; font-weight: bold; background: #f0fdf4;'>
                ✅ Incelenen {date_str} doneminde %{threshold_pct:.0f} kritik esigini asan turbin bulunmamaktadir.
            </td>
        </tr>
        """

    # Esik alti izleme tablosu (saf sapma = seçim kriteri; güç sapması = grafikteki sayı)
    sub_table_section = ""
    if df_sub_threshold is not None and not df_sub_threshold.empty:
        sub_rows_html = ""
        for r_sub in df_sub_threshold.head(10).itertuples():
            _pc_raw = getattr(r_sub, "PC_Deviation_Pct", None)
            try:
                pc_dev_val = float(_pc_raw)
                if pc_dev_val != pc_dev_val:  # NaN
                    raise ValueError
            except (TypeError, ValueError):
                pc_dev_val = float(r_sub.Deviation_Pct)
            sub_rows_html += f"""
            <tr style='border-bottom: 1px solid #f1f5f9;'>
                <td style='padding: 6px 10px; font-weight: bold; color: #0284c7;'>{r_sub.Turbine}</td>
                <td style='padding: 6px 10px; color: #64748b;'>{r_sub.PC_No}</td>
                <td style='padding: 6px 10px; text-align: right;'>{float(r_sub.Actual_MWh):,.1f}</td>
                <td style='padding: 6px 10px; text-align: right; color: #d97706; font-weight: bold;'>-{float(r_sub.Underperf_Loss_MWh):,.1f}</td>
                <td style='padding: 6px 10px; text-align: center; color: #b45309; font-weight: bold; background: #fef3c7; border-radius: 4px;'>%{float(r_sub.Deviation_Pct):.1f}</td>
                <td style='padding: 6px 10px; text-align: center; color: #0f172a; font-weight: bold;'>%{pc_dev_val:+.1f}</td>
                <td style='padding: 6px 10px; font-size: 11px; color: #475569; text-align: center;'>{date_str}</td>
                <td style='padding: 6px 10px; font-size: 11px; color: #059669;'>Yakin Takip / Onleyici Izleme</td>
            </tr>
            """
        sub_table_section = f"""
        <div style='margin-top: 20px;'>
            <div style='margin-bottom: 6px;'>
                <span style='background: #f59e0b; color: #ffffff; font-size: 10px; font-weight: bold; padding: 2px 7px; border-radius: 4px; margin-right: 6px;'>ERKEN UYARI & IZLEME</span>
                <strong style='font-size: 13px; color: #0f172a;'>Esik Alti Guc Kaybi Izleme Listesi (%{threshold_pct:.0f} Alti Turbinler — {date_str})</strong>
            </div>
            <div style='font-size: 11.5px; color: #64748b; margin-bottom: 8px;'>
                Asagidaki turbinler %{threshold_pct:.0f} kritik esiginin altinda kalmasina ragmen toplam <strong>{tot_sub_loss:,.1f} MWh</strong> guc kaybi yasamistir:
            </div>
            <table style='width: 100%; border-collapse: collapse; font-size: 11.5px; margin-bottom: 16px;'>
                <thead>
                    <tr style='background: #f8fafc; color: #334155; text-align: left; border-bottom: 2px solid #e2e8f0;'>
                        <th style='padding: 7px 10px;'>Turbin</th>
                        <th style='padding: 7px 10px;'>PC No</th>
                        <th style='padding: 7px 10px; text-align: right;'>Gerceklesen (MWh)</th>
                        <th style='padding: 7px 10px; text-align: right;'>Performans Kaybi (MWh)</th>
                        <th style='padding: 7px 10px; text-align: center;'>Brüt Sapma</th>
                        <th style='padding: 7px 10px; text-align: center;'>Net Güç Sapması (Underperformance-Overperformance)</th>
                        <th style='padding: 7px 10px; text-align: center;'>Kayip Donemi</th>
                        <th style='padding: 7px 10px;'>Izleme Durumu</th>
                    </tr>
                </thead>
                <tbody>{sub_rows_html}</tbody>
            </table>
        </div>
        """

    anom_count = len(df_anomalies) if df_anomalies is not None else 0

    return f"""
    <div style='font-family: Arial, sans-serif; max-width: 720px; margin: auto; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; overflow: hidden;'>
        <div style='background: #020a1a; padding: 18px 24px; border-bottom: 3px solid #F47B20;'>
            <div style='font-size: 20px; font-weight: bold;'>
                <span style='color: #F47B20;'>BORUSAN</span> <span style='color: #ffffff;'>|</span> <span style='color: #007BC0;'>EnBW</span>
            </div>
            <div style='color: #94a3b8; font-size: 11px; margin-top: 4px; letter-spacing: 1px;'>RUZGAR SANTRALI ISLETME PLATFORMU — POWER CURVE ANOMALI BILDIRIMI</div>
        </div>
        
        <div style='padding: 24px;'>
            <div style='background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 10px 14px; margin-bottom: 18px; font-size: 12px; color: #475569; line-height: 1.6;'>
                <div><strong>📬 Kime (To):</strong> <span style='color: #0284c7;'>{to_display}</span></div>
                <div><strong>📋 Bilgi (CC):</strong> <span style='color: #0d9488;'>{cc_display}</span></div>
            </div>
            
            <h3 style='color: #0f172a; margin-top: 0;'>⚠️ {plant_name} — Power Curve Sapma Anomali Raporu</h3>
            <p style='color: #475569; font-size: 14px; line-height: 1.5;'>Sayin Santral Yoneticisi ve Saha Teknik Ekibi,</p>
            <p style='color: #475569; font-size: 14px; line-height: 1.5;'>SCADA olcum verileri ile teorik guc egrileri karsilastirilmis olup <strong>%{threshold_pct:.0f} esiginin uzerinde performans kaybi</strong> yasayan turbinler tespit edilmistir.</p>
            
            <div style='background: #f8fafc; border-left: 4px solid #F47B20; padding: 12px 16px; margin: 18px 0; border-radius: 4px;'>
                <p style='margin: 0; font-size: 13px; color: #334155;'><strong>📅 Analiz Donemi:</strong> {date_str}</p>
                <p style='margin: 4px 0 0 0; font-size: 13px; color: #334155;'><strong>🔴 Kritik Turbin Sayisi:</strong> {anom_count} adet (Toplam Uretim Altinda Kalma Kaybi: <strong>{tot_loss_mwh:,.1f} MWh</strong>)</p>
            </div>
            
            <table style='width: 100%; border-collapse: collapse; font-size: 12px; margin: 18px 0;'>
                <thead>
                    <tr style='background: #f1f5f9; color: #1e293b; text-align: left;'>
                        <th style='padding: 8px 12px;'>Turbin</th>
                        <th style='padding: 8px 12px;'>PC No</th>
                        <th style='padding: 8px 12px; text-align: right;'>Brut Beklenen</th>
                        <th style='padding: 8px 12px; text-align: right;'>Gerceklesen</th>
                        <th style='padding: 8px 12px; text-align: right;'>Durus Kaybi</th>
                        <th style='padding: 8px 12px; text-align: right;'>Guc Sapma Kaybi</th>
                        <th style='padding: 8px 12px; text-align: center;'>Sapma</th>
                        <th style='padding: 8px 12px;'>Aksiyon</th>
                    </tr>
                </thead>
                <tbody>{rows_html}</tbody>
            </table>
            
            {sub_table_section}

            {chart_section_html}
        </div>
    </div>
    """


def build_yaw_email_html(
    anom_yaw_list: List[Dict[str, Any]],
    plant_name: str,
    notes: str = ""
) -> str:
    """Yaw Misalignment bildirim e-postasi HTML govdesi uretir."""
    rows_html = ""
    for r in anom_yaw_list:
        bg_color = "#fee2e2" if "🔴" in r.get("Diagnosis", "") else "#e0f2fe"
        rows_html += f"""
        <tr style="background-color: {bg_color};">
            <td style="padding: 8px; border: 1px solid #cbd5e1; font-weight: bold;">{r.get('Turbine', '-')}</td>
            <td style="padding: 8px; border: 1px solid #cbd5e1;">{r.get('Model', '-')}</td>
            <td style="padding: 8px; border: 1px solid #cbd5e1; text-align: right;">{float(r.get('Abs_Bias_Deg', 0.0)):+.2f}°</td>
            <td style="padding: 8px; border: 1px solid #cbd5e1; text-align: right;">%{float(r.get('Loss_Pct', 0.0)):.2f}</td>
            <td style="padding: 8px; border: 1px solid #cbd5e1; text-align: right; font-weight: bold;">{float(r.get('Rec_Offset_Deg', 0.0)):+.2f}°</td>
            <td style="padding: 8px; border: 1px solid #cbd5e1;">{r.get('Diagnosis', '-')}</td>
            <td style="padding: 8px; border: 1px solid #cbd5e1;">{r.get('Action', '-')}</td>
        </tr>
        """
    notes_html = notes.replace("\n", "<br>") if notes else "Belirtilmedi."
    return f"""
    <div style="font-family: Arial, sans-serif; color: #1e293b; max-width: 800px; padding: 20px; border: 1px solid #e2e8f0; border-radius: 8px;">
        <h2 style="color: #0f172a; margin-top: 0;">🎯 {plant_name} — Yaw Offset Hatası Bildirim Raporu</h2>
        <p>Yapilan SCADA analizi sonucunda santraldeki <b>{len(anom_yaw_list)}</b> turbinde yonlenme (Yaw) sapmasi tespit edilmistir.</p>
        <table style="width: 100%; border-collapse: collapse; margin-top: 15px; font-size: 13px;">
            <thead>
                <tr style="background-color: #0f172a; color: white;">
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Turbin</th>
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Model</th>
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Sapma (°)</th>
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Kayip (%)</th>
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Onerilen PLC Ofseti</th>
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Teshis</th>
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Onerilen Aksiyon</th>
                </tr>
            </thead>
            <tbody>
                {rows_html if rows_html else '<tr><td colspan="7" style="text-align: center; padding: 10px;">Anomali tespit edilmedi.</td></tr>'}
            </tbody>
        </table>
        <div style='background: #fffbeb; border: 1px solid #fef3c7; border-radius: 6px; padding: 12px; margin-top: 18px;'>
            <strong style='color: #b45309; font-size: 12px;'>📌 Yetkili Muhendis Notu:</strong>
            <div style='color: #78350f; font-size: 12.5px; margin: 6px 0 0 0; line-height: 1.5;'>{notes_html}</div>
        </div>
        <p style="margin-top: 20px; font-size: 12px; color: #64748b;">Bu rapor Borusan EnBW Enerji SCADA Analiz Modulu tarafindan otomatik olusturulmustur.</p>
    </div>
    """


def build_pitch_email_html(
    anom_pitch_list: List[Dict[str, Any]],
    plant_name: str,
    notes: str = ""
) -> str:
    """Pitch 0-Noktasi ve mekanik anomali bildirim HTML govdesi uretir."""
    rows_html = ""
    for r in anom_pitch_list:
        bg_color = "#fee2e2" if "🔴" in r.get("Diagnosis", "") else "#fef3c7"
        rows_html += f"""
        <tr style="background-color: {bg_color};">
            <td style="padding: 8px; border: 1px solid #cbd5e1; font-weight: bold;">{r.get('Turbine', '-')}</td>
            <td style="padding: 8px; border: 1px solid #cbd5e1;">{r.get('Model', '-')}</td>
            <td style="padding: 8px; border: 1px solid #cbd5e1;">{r.get('Pitch_Type', '-')}</td>
            <td style="padding: 8px; border: 1px solid #cbd5e1; text-align: right;">{float(r.get('Base_Pitch_Deg', 0.0)):.2f}°</td>
            <td style="padding: 8px; border: 1px solid #cbd5e1; text-align: right; font-weight: bold;">{float(r.get('Model_Offset_Deg', 0.0)):+.2f}°</td>
            <td style="padding: 8px; border: 1px solid #cbd5e1; text-align: right;">%{float(r.get('PC_Loss_Pct', 0.0)):.1f}</td>
            <td style="padding: 8px; border: 1px solid #cbd5e1;">{r.get('Diagnosis', '-')}</td>
            <td style="padding: 8px; border: 1px solid #cbd5e1;">{r.get('Action', '-')}</td>
        </tr>
        """
    notes_html = notes.replace("\n", "<br>") if notes else "Belirtilmedi."
    return f"""
    <div style="font-family: Arial, sans-serif; color: #1e293b; max-width: 850px; padding: 20px; border: 1px solid #e2e8f0; border-radius: 8px;">
        <h2 style="color: #0f172a; margin-top: 0;">📐 {plant_name} — Pitch 0 Kalibrasyon & Mekanik Bildirim Raporu</h2>
        <p>SCADA analizi sonucunda santraldeki <b>{len(anom_pitch_list)}</b> turbinde kanat erken kapanmasi / Pitch 0-noktasi sapmasi tespit edilmistir.</p>
        <table style="width: 100%; border-collapse: collapse; margin-top: 15px; font-size: 13px;">
            <thead>
                <tr style="background-color: #0f172a; color: white;">
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Turbin</th>
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Model</th>
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Pitch Tipi</th>
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Taban Pitch</th>
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Sapma</th>
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Guc Kaybi</th>
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Teshis</th>
                    <th style="padding: 8px; border: 1px solid #cbd5e1;">Onerilen Saha Aksiyonu</th>
                </tr>
            </thead>
            <tbody>
                {rows_html if rows_html else '<tr><td colspan="8" style="text-align: center; padding: 10px;">Anomali tespit edilmedi.</td></tr>'}
            </tbody>
        </table>
        <div style='background: #fffbeb; border: 1px solid #fef3c7; border-radius: 6px; padding: 12px; margin-top: 18px;'>
            <strong style='color: #b45309; font-size: 12px;'>📌 Yetkili Muhendis Notu:</strong>
            <div style='color: #78350f; font-size: 12.5px; margin: 6px 0 0 0; line-height: 1.5;'>{notes_html}</div>
        </div>
        <p style="margin-top: 20px; font-size: 12px; color: #64748b;">Bu rapor Borusan EnBW Enerji SCADA Analiz Modulu tarafindan otomatik olusturulmustur.</p>
    </div>
    """


def build_availability_email_html(
    df_avail_anomalies,
    recipient_emails: List[str],
    cc_emails: List[str],
    plant_name: str,
    date_str: str,
    avail_threshold: float,
    site_mean_avail: float,
    total_downtime_hours: float,
    sender_name: str,
    sender_email: str,
    chart_base64: str = "",
    for_outlook: bool = False
) -> str:
    """Utility Availability durus bildirim e-postasi HTML govdesi uretir."""
    img_src_tag = (
        '<img src="cid:anomaly_chart" alt="Availability Chart" style="max-width: 100%; border: 1px solid #e2e8f0; border-radius: 8px;" />'
        if for_outlook else
        f'<img src="data:image/png;base64,{chart_base64}" alt="Availability Chart" style="max-width: 100%; border: 1px solid #e2e8f0; border-radius: 8px;" />'
    )
    to_display = ", ".join(recipient_emails) if recipient_emails else "—"
    cc_display = ", ".join(cc_emails) if cc_emails else "—"

    rows_html = ""
    if df_avail_anomalies is not None and not df_avail_anomalies.empty:
        for _, r in df_avail_anomalies.iterrows():
            rows_html += f"""
            <tr style='border-bottom: 1px solid #e2e8f0;'>
                <td style='padding: 8px 12px; font-weight: bold; color: #007BC0;'>{r['Turbine']}</td>
                <td style='padding: 8px 12px; text-align: center; color: #dc2626; font-weight: bold; background: #fee2e2; border-radius: 4px;'>%{float(r['Availability_Pct']):.1f}</td>
                <td style='padding: 8px 12px; text-align: right;'>{float(r['Downtime_Hours']):,.1f} sa</td>
                <td style='padding: 8px 12px; text-align: right; color: #ef4444; font-weight: bold;'>-{float(r['Lost_MWh']):,.1f} MWh</td>
                <td style='padding: 8px 12px; font-size: 11px; color: #64748b;'>{r['Top_Reason']}</td>
                <td style='padding: 8px 12px; font-size: 11px; color: #334155;'>{r['Action']}</td>
            </tr>
            """

    anom_count = len(df_avail_anomalies) if df_avail_anomalies is not None else 0

    return f"""
    <div style='font-family: Arial, sans-serif; max-width: 680px; margin: auto; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; overflow: hidden;'>
        <div style='background: #020a1a; padding: 18px 24px; border-bottom: 3px solid #007BC0;'>
            <div style='font-size: 20px; font-weight: bold;'>
                <span style='color: #F47B20;'>BORUSAN</span> <span style='color: #ffffff;'>|</span> <span style='color: #007BC0;'>EnBW</span>
            </div>
            <div style='color: #94a3b8; font-size: 11px; margin-top: 4px; letter-spacing: 1px;'>RUZGAR SANTRALI ISLETME PLATFORMU — UTILITY AVAILABILITY ANOMALI BILDIRIMI</div>
        </div>
        
        <div style='padding: 24px;'>
            <div style='background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 10px 14px; margin-bottom: 18px; font-size: 12px; color: #475569; line-height: 1.6;'>
                <div><strong>📤 Gonderen:</strong> {sender_name} &lt;{sender_email}&gt;</div>
                <div><strong>📬 Kime (To):</strong> <span style='color: #0284c7;'>{to_display}</span></div>
                <div><strong>📋 Bilgi (CC):</strong> <span style='color: #0d9488;'>{cc_display}</span></div>
            </div>
            
            <h3 style='color: #0f172a; margin-top: 0;'>⚠️ {plant_name} — Utility Availability ve Durus Anomali Raporu</h3>
            <p style='color: #475569; font-size: 14px; line-height: 1.5;'>Sayin Santral Yoneticisi ve Saha Teknik Ekibi,</p>
            <p style='color: #475569; font-size: 14px; line-height: 1.5;'>SCADA calisma verilerine gore hedeflenen <strong>%{avail_threshold:.1f} Utility Availability esiginin altinda kalan</strong> turbinler tespit edilmistir.</p>
            
            <div style='background: #f8fafc; border-left: 4px solid #007BC0; padding: 12px 16px; margin: 18px 0; border-radius: 4px;'>
                <p style='margin: 0; font-size: 13px; color: #334155;'><strong>📅 Analiz Donemi:</strong> {date_str}</p>
                <p style='margin: 4px 0 0 0; font-size: 13px; color: #334155;'><strong>🔴 Dusuk Availability Turbin:</strong> {anom_count} adet (Santral Ortalamasi: <strong>%{site_mean_avail:.1f}</strong>, Toplam Durus: <strong>{total_downtime_hours:,.1f} sa</strong>)</p>
            </div>
            
            <table style='width: 100%; border-collapse: collapse; font-size: 12px; margin: 18px 0;'>
                <thead>
                    <tr style='background: #f1f5f9; color: #1e293b; text-align: left;'>
                        <th style='padding: 8px 12px;'>Turbin</th>
                        <th style='padding: 8px 12px; text-align: center;'>Utility Availability</th>
                        <th style='padding: 8px 12px; text-align: right;'>Durus Suresi</th>
                        <th style='padding: 8px 12px; text-align: right;'>Kayip</th>
                        <th style='padding: 8px 12px;'>Ana Sebep</th>
                        <th style='padding: 8px 12px;'>Onerilen Aksiyon</th>
                    </tr>
                </thead>
                <tbody>{rows_html}</tbody>
            </table>
            
            <div style='margin: 22px 0; text-align: center;'>
                <div style='font-size: 13px; font-weight: bold; color: #1e293b; margin-bottom: 8px;'>📈 Santral Geneli Utility Availability Dagilim Grafigi:</div>
                {img_src_tag}
            </div>
        </div>
    </div>
    """


def build_manual_fault_email_html(
    plant_name: str,
    target_company: str,
    event_id: str,
    event_cat: str,
    event_label: str,
    row_count: int,
    tot_unproduced_kwh: float,
    tot_unproduced_mwh: float,
    table_rows_html: str,
    sender_name: str,
    sender_role: str,
    sender_email: str,
    custom_intro: str = ""
) -> str:
    """Manuel OEM Ariza ve Warning bildirimi HTML govdesi uretir."""
    intro_html = f"<div style='background: #f8fafc; border-left: 3px solid #007BC0; padding: 10px; margin: 10px 0;'>{custom_intro}</div>" if custom_intro else ""
    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>
            body {{ font-family: 'Segoe UI', Arial, sans-serif; line-height: 1.6; color: #1e293b; margin: 0; padding: 15px; }}
            .container {{ max-width: 820px; margin: 0 auto; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 20px; }}
            .header {{ border-bottom: 2px solid #F47B20; padding-bottom: 12px; margin-bottom: 20px; }}
            .header h2 {{ margin: 0; color: #020a1a; font-size: 20px; }}
            .badge {{ display: inline-block; padding: 3px 8px; border-radius: 4px; font-size: 11px; font-weight: bold; background: #e0f2fe; color: #0369a1; }}
            .kpi-row {{ display: flex; margin: 15px 0; background: #f8fafc; border-radius: 6px; padding: 12px; }}
            .kpi-col {{ flex: 1; text-align: center; border-right: 1px solid #e2e8f0; }}
            .kpi-col:last-child {{ border-right: none; }}
            .kpi-val {{ font-size: 18px; font-weight: bold; color: #F47B20; }}
            .kpi-lbl {{ font-size: 11px; color: #64748b; }}
            table {{ width: 100%; border-collapse: collapse; margin: 18px 0; font-size: 12px; }}
            th {{ background: #0f172a; color: #ffffff; padding: 8px 10px; text-align: left; }}
            td {{ padding: 8px 10px; border-bottom: 1px solid #e2e8f0; }}
            .signature {{ margin-top: 25px; padding-top: 15px; border-top: 1px solid #e2e8f0; font-size: 12px; color: #475569; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <h2>⚠️ {plant_name} — Turbin Warning / Ariza Bildirimi</h2>
                <div style="margin-top: 5px;">
                    <span class="badge">{target_company}</span>
                    <span style="font-size: 12px; color: #64748b; margin-left: 8px;">Olay: <strong>{event_label} ({event_id})</strong></span>
                </div>
            </div>

            {intro_html}

            <div class="kpi-row">
                <div class="kpi-col">
                    <div class="kpi-val">{row_count}</div>
                    <div class="kpi-lbl">Toplam Olay Sayisi</div>
                </div>
                <div class="kpi-col">
                    <div class="kpi-val">{tot_unproduced_kwh:,.0f} kWh</div>
                    <div class="kpi-lbl">Uretilemeyen Enerji</div>
                </div>
                <div class="kpi-col">
                    <div class="kpi-val">{tot_unproduced_mwh:,.2f} MWh</div>
                    <div class="kpi-lbl">MWh Cinsinden Kayip</div>
                </div>
            </div>

            <table>
                <thead>
                    <tr>
                        <th>Turbin</th>
                        <th>Baslangic</th>
                        <th>Bitis</th>
                        <th>Sure</th>
                        <th>Hata Kodu</th>
                        <th>Aciklama</th>
                    </tr>
                </thead>
                <tbody>
                    {table_rows_html}
                </tbody>
            </table>

            <div class="signature">
                <p><strong>{sender_name}</strong><br>
                {sender_role}<br>
                Borusan EnBW Enerji — {plant_name}<br>
                E-Posta: {sender_email}</p>
            </div>
        </div>
    </body>
    </html>
    """
