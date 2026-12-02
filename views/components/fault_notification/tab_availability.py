"""
Sekme 4: Utility Availability Anomalileri
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu
"""
import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from theme import render_section_header, render_metric_card

def render_tab_availability(
    df_scada,
    time_col,
    wind_col,
    power_col,
    active_plant,
    all_turbines,
    min_date,
    max_date,
    plant_recipients,
    cc_recipients,
    all_user_options,
    default_selected_to,
    default_selected_cc,
    sender_options,
    current_user_email,
    dispatch_outlook_mail,
    get_anomaly_timestamp
):
    """Emre amadelik analizi ve durus bildirim sekmesini render eder."""
    render_section_header("⚙️ Utility Availability Tespit Kriterleri ve Eşik Ayarları")
    col_a1, col_a2 = st.columns([1, 2])

    with col_a1:
        avail_threshold = st.slider("🔴 Minimum Utility Availability Eşiği (%):", min_value=70.0, max_value=99.0, value=95.0, step=0.5, help="Bu oranın altında Utility Availability değerine sahip türbinler anomali olarak işaretlenir.")

    from utils.date_filter_store import clamp_date_range
    default_avail_dates = clamp_date_range(
        st.session_state.get('global_date_picker', (min_date, max_date)),
        min_date,
        max_date,
        session=st.session_state,
        widget_key="avail_date_filter",
    )
    with col_a2:
        selected_avail_dates = st.date_input(
            "📅 Analiz Tarih Aralığı:",
            value=default_avail_dates,
            min_value=min_date,
            max_value=max_date,
            key="avail_date_filter"
        )

    if selected_avail_dates != default_avail_dates and isinstance(selected_avail_dates, (tuple, list)) and len(selected_avail_dates) >= 1:
        st.session_state['global_date_picker'] = selected_avail_dates
        st.session_state['global_start_date'] = selected_avail_dates[0]
        st.session_state['global_end_date'] = selected_avail_dates[1] if len(selected_avail_dates) == 2 else selected_avail_dates[0]
        st.rerun()

    if len(selected_avail_dates) == 2:
        a_start, a_end = selected_avail_dates
        df_avail_filtered = df_scada[(df_scada[time_col] >= pd.Timestamp(a_start)) & (df_scada[time_col] <= pd.Timestamp(a_end) + pd.Timedelta(days=1))].copy()
    else:
        a_start, a_end = min_date, max_date
        df_avail_filtered = df_scada.copy()

    # Event log verisini kontrol et ve tarih filtrelemesi uygula
    df_event_raw = st.session_state.get('df_event')
    df_event_avail = None
    
    if df_event_raw is not None and not df_event_raw.empty:
        from data_processor import filter_and_clip_event_data
        _pc_m = st.session_state.get('pc_mapping', {})
        _pc_c = st.session_state.get('pc_curves', {})
        df_event_avail = filter_and_clip_event_data(df_event_raw, a_start, a_end, df_scada, _pc_m, _pc_c)

    avail_analysis_list = []
    for turb in all_turbines:
        df_at = df_avail_filtered[df_avail_filtered['Turbine'] == turb].copy()
        if df_at.empty:
            continue
            
        n_total_rec = len(df_at)
        total_hours = n_total_rec * (10.0 / 60.0)
        
        # Event log varsa gerçek duruş sürelerini (Duration Min) ve kayıpları oradan al
        has_event_for_turb = False
        downtime_hours = 0.0
        lost_mwh_avail = 0.0
        event_count = 0
        top_event_reason = "Normal Çalışma / Kayıtlı Arıza Yok"
        
        if df_event_avail is not None and not df_event_avail.empty and 'Turbine' in df_event_avail.columns:
            df_ev_turb = df_event_avail[df_event_avail['Turbine'] == turb]
            event_count = len(df_ev_turb)
            
            # Duration (Min) - Sayısal dakika sütununu güvenle çek
            if 'Duration (Min)' in df_ev_turb.columns:
                dur_series = pd.to_numeric(df_ev_turb['Duration (Min)'], errors='coerce').fillna(0)
                downtime_hours = float(dur_series.sum() / 60.0)
                has_event_for_turb = True
            else:
                dur_cols = [c for c in df_ev_turb.columns if any(k in c.lower() for k in ['duration', 'süre', 'sure']) and 'min' in c.lower()]
                if dur_cols:
                    dur_series = pd.to_numeric(df_ev_turb[dur_cols[0]], errors='coerce').fillna(0)
                    downtime_hours = float(dur_series.sum() / 60.0)
                    has_event_for_turb = True
                
            # Fiziksel Hesaplanan Kayıp (IEC/Standart — ham OEM Lost kWh kullanılmaz)
            from services.kpi_engine import resolve_calculated_event_loss_col
            _calc_lcol = resolve_calculated_event_loss_col(df_ev_turb)
            if _calc_lcol:
                lost_series = pd.to_numeric(df_ev_turb[_calc_lcol], errors='coerce').fillna(0)
                lost_mwh_avail = float(lost_series.sum() / 1000.0)
                
            # Başlıca Arıza Nedeni
            desc_cols = [c for c in df_ev_turb.columns if any(k in c.lower() for k in ['event text', 'category', 'desc', 'tanım', 'açıklama', 'alarm', 'message'])]
            if desc_cols and not df_ev_turb.empty:
                top_event_reason = str(df_ev_turb[desc_cols[0]].mode()[0]) if not df_ev_turb[desc_cols[0]].empty else "Genel Arıza Kaydı"

        # Eğer Event Log yoksa SCADA 10dk verisinden hesapla
        if not has_event_for_turb:
            df_running = df_at[df_at[power_col] > 0]
            n_running_rec = len(df_running)
            running_hours = n_running_rec * (10.0 / 60.0)
            downtime_hours = max(0.0, total_hours - running_hours)
            
            df_wind_down = df_at[(df_at[power_col] <= 0) & (df_at[wind_col] >= 3.5)]
            lost_mwh_avail = (df_wind_down[wind_col].apply(lambda w: min(3000, max(0, (w-3.5)**2 * 30))).sum() * (10.0 / 60.0)) / 1000.0
            if downtime_hours > 5.0:
                top_event_reason = "SCADA Sıfır Güç Duruşu (Rüzgar Beklemesi / Kesinti)"
        
        # Utility Availability % Hesabı
        running_hours = max(0.0, total_hours - downtime_hours)
        avail_pct = max(0.0, min(100.0, (running_hours / total_hours * 100.0))) if total_hours > 0 else 100.0
        
        is_avail_anomaly = (avail_pct < avail_threshold)
        
        if avail_pct < 85.0:
            diag_avail = "🔴 Kritik Düşük Utility Availability (Ağır Duruş)"
            action_avail = "Acil Müdahale: Uzun süreli arıza kök neden analizi ve saha kontrolü yapılmalıdır."
        elif avail_pct < avail_threshold:
            diag_avail = "🟠 Hedef Altı Utility Availability"
            action_avail = "Tekrarlayan arızalar, sensör ve bakım kayıtları incelenmeli."
        else:
            diag_avail = "🟢 Yüksek Utility Availability"
            action_avail = "Hedeflenen çalışma süresi toleransları dahilinde."
            
        avail_analysis_list.append({
            "Turbine": turb,
            "Total_Hours": total_hours,
            "Running_Hours": running_hours,
            "Downtime_Hours": downtime_hours,
            "Availability_Pct": avail_pct,
            "Lost_MWh": lost_mwh_avail,
            "Event_Count": event_count,
            "Top_Reason": top_event_reason,
            "Is_Anomaly": is_avail_anomaly,
            "Diagnosis": diag_avail,
            "Action": action_avail
        })

    df_avail_res = pd.DataFrame(avail_analysis_list)
    df_avail_anomalies = df_avail_res[df_avail_res['Is_Anomaly']].sort_values(by='Availability_Pct', ascending=True)

    # Utility Availability Metrik Kartları
    render_section_header("📊 Utility Availability Anomali Özeti")
    akpi1, akpi2, akpi3, akpi4 = st.columns(4)

    total_avail_turb = len(df_avail_res)
    anom_avail_count = len(df_avail_anomalies)
    site_mean_avail = df_avail_res['Availability_Pct'].mean() if not df_avail_res.empty else 0.0
    total_downtime_hours = df_avail_anomalies['Downtime_Hours'].sum() if not df_avail_anomalies.empty else 0.0

    with akpi1:
        render_metric_card("İncelenen Türbin", f"{total_avail_turb}", "adet", "blue")
    with akpi2:
        card_col_a = "red" if anom_avail_count > 0 else "green"
        render_metric_card(f"%{avail_threshold:.1f} Altı Utility Availability", f"{anom_avail_count}", "türbin", card_col_a)
    with akpi3:
        render_metric_card("Santral Ort. Utility Availability", f"%{site_mean_avail:.1f}", "hedef: %95", "green" if site_mean_avail >= 95 else "orange")
    with akpi4:
        from data_processor import format_duration_hms
        render_metric_card("Toplam Duruş Kaybı", format_duration_hms(total_downtime_hours), "", "red" if total_downtime_hours > 50 else "orange")

    # Utility Availability Anomali Tablosu
    render_section_header(f"🚨 %{avail_threshold:.1f} Altında Kalan Düşük Utility Availability Türbinleri")

    if df_avail_anomalies.empty:
        st.success(f"🎉 Harika! Seçili tarih aralığında %{avail_threshold:.1f} Utility Availability eşiğinin altında kalan problemli türbin bulunamadı.")
    else:
        st.warning(f"⚠️ **{len(df_avail_anomalies)} adet** türbinde hedeflenen **%{avail_threshold:.1f}** eşiğinin altında Utility Availability ve yüksek duruş tespit edildi.")
        
        display_avail_df = df_avail_anomalies.copy()
        display_avail_df['Tespit Tarih & Saati'] = display_avail_df['Turbine'].apply(lambda t: get_anomaly_timestamp(active_plant, t, "Utility Availability"))
        display_avail_df['Tespit Türü'] = "🤖 Otomatik (SCADA)"
        display_avail_df['Availability_Pct'] = display_avail_df['Availability_Pct'].apply(lambda x: f"%{x:.1f}")
        display_avail_df['Downtime_Hours'] = display_avail_df['Downtime_Hours'].apply(format_duration_hms)
        display_avail_df['Lost_MWh'] = display_avail_df['Lost_MWh'].apply(lambda x: f"{x:,.1f} MWh")
        
        st.dataframe(
            display_avail_df[["Tespit Tarih & Saati", "Tespit Türü", "Turbine", "Availability_Pct", "Downtime_Hours", "Lost_MWh", "Event_Count", "Top_Reason", "Diagnosis", "Action"]].rename(columns={
                "Turbine": "Türbin Kodu",
                "Availability_Pct": "Utility Availability (%)",
                "Downtime_Hours": "Duruş Süresi (s:d:s)",
                "Lost_MWh": "Tahmini Kayıp",
                "Event_Count": "Kayıtlı Olay",
                "Top_Reason": "Başlıca Duruş Nedeni",
                "Diagnosis": "Teşhis",
                "Action": "Önerilen Aksiyon"
            }),
            width="stretch",
            hide_index=True
        )

    # Utility Availability Grafikleri
    render_section_header("📊 Saha Utility Availability Dağılımı ve Duruş Sıralaması")
    col_ag1, col_ag2 = st.columns(2)

    with col_ag1:
        if not df_avail_res.empty:
            df_bar_a = df_avail_res.sort_values(by='Availability_Pct', ascending=True).copy()
            df_bar_a['Color'] = df_bar_a['Availability_Pct'].apply(lambda x: '#ef4444' if x < avail_threshold else ('#F47B20' if x < 95.0 else '#22c55e'))
            
            fig_a_bar = go.Figure(go.Bar(
                x=df_bar_a['Turbine'],
                y=df_bar_a['Availability_Pct'],
                marker_color=df_bar_a['Color'],
                text=df_bar_a['Availability_Pct'].apply(lambda x: f"%{x:.1f}"),
                textposition='outside',
                hovertemplate="<b>%{x}</b><br>Utility Availability: %{y:.1f}%<extra></extra>"
            ))
            
            fig_a_bar.add_shape(
                type="line",
                x0=-0.5, x1=len(df_bar_a)-0.5,
                y0=avail_threshold, y1=avail_threshold,
                line=dict(color="#ef4444", width=2, dash="dash")
            )
            
            fig_a_bar.update_layout(
                title=f"<b>Türbin Bazlı Utility Availability Sıralaması (%)</b>",
                xaxis_title="Türbin",
                yaxis_title="Utility Availability (%)",
                yaxis=dict(range=[max(0, df_bar_a['Availability_Pct'].min()-10), 105]),
                height=420
            )
            st.plotly_chart(fig_a_bar, width="stretch")

    with col_ag2:
        if not df_avail_res.empty:
            df_down = df_avail_res.sort_values(by='Downtime_Hours', ascending=False).copy()
            fig_down = go.Figure(go.Bar(
                x=df_down['Turbine'],
                y=df_down['Downtime_Hours'],
                marker_color='#F47B20',
                text=df_down['Downtime_Hours'].apply(lambda x: f"{x:.1f} sa"),
                textposition='outside',
                hovertemplate="<b>%{x}</b><br>Duruş Süresi: %{y:.1f} saat<extra></extra>"
            ))
            fig_down.update_layout(
                title="<b>Türbin Duruş Süreleri Sıralaması (Saat)</b>",
                xaxis_title="Türbin",
                yaxis_title="Duruş Süresi (Saat)",
                height=420
            )
            st.plotly_chart(fig_down, width="stretch")

    # Utility Availability E-Posta Bildirim Formu
    st.markdown("<br>", unsafe_allow_html=True)
    with st.container():
        st.markdown("""
<div style='background: linear-gradient(135deg, #0c1e3c, #163a6a); border-radius: 12px; padding: 22px; border-left: 4px solid #007BC0; margin-bottom: 20px;'>
<h4 style='color: #ffffff; margin: 0 0 8px 0;'>✉️ Utility Availability ve Duruş Anomali Bildirim Formu</h4>
<p style='color: #94a3b8; font-size: 13px; margin: 0;'>Hedefin altında kalan türbinler için Utility Availability raporunu sahanın teknik ekibine iletirken, <strong>Santraller İşletme ve Bölge Müdürlerini</strong> otomatik olarak Bilgi (CC) listesine ekler.</p>
</div>
""", unsafe_allow_html=True)

        col_am1, col_am2 = st.columns([3, 2])
        
        with col_am1:
            selected_sender_a = st.selectbox(
                "📤 Gönderici (Kimden / From):",
                options=sender_options,
                index=0,
                key="avail_sender_sel"
            )
            
            selected_recipients_a = st.multiselect(
                "📬 Kime (To) — Saha Yöneticisi & Teknisyenler:",
                options=list(all_user_options.keys()),
                default=default_selected_to if default_selected_to else list(all_user_options.keys())[:2],
                key="avail_recipients_sel"
            )
            
            selected_cc_a = st.multiselect(
                "📋 Bilgi (CC) — Santraller İşletme & Bölge Müdürleri (Otomatik):",
                options=list(all_user_options.keys()),
                default=default_selected_cc if default_selected_cc else [lbl for lbl in cc_recipients[:3]],
                key="avail_cc_sel"
            )
            
            # --- DİNAMİK UTILITY AVAILABILITY E-POSTA VE YÖNETİCİ NOTU MOTORU ---
            anom_avail_rows = [r for r in avail_analysis_list if r.get("Is_Anomaly")]
            anom_avail_turbs = [r['Turbine'] for r in anom_avail_rows]
            anom_avail_str = ", ".join(anom_avail_turbs) if anom_avail_turbs else "Yok"
            avail_anom_cnt = len(anom_avail_turbs)
            tot_avail_lost_mwh = sum([float(r.get('Lost_MWh', 0.0) or 0.0) for r in anom_avail_rows])

            if isinstance(selected_avail_dates, (tuple, list)) and len(selected_avail_dates) >= 2:
                date_str_avail = f"{selected_avail_dates[0].strftime('%d.%m.%Y')} – {selected_avail_dates[1].strftime('%d.%m.%Y')}"
            elif isinstance(selected_avail_dates, (tuple, list)) and len(selected_avail_dates) == 1:
                date_str_avail = f"{selected_avail_dates[0].strftime('%d.%m.%Y')}"
            else:
                date_str_avail = "Seçili Dönem"

            if avail_anom_cnt > 0:
                dynamic_avail_subj = f"⏱️ [EMREAMADELİK UYARISI] {active_plant} [{date_str_avail}] — %{avail_threshold:.1f} Altı {avail_anom_cnt} Türbin: {anom_avail_str} ({total_downtime_hours:,.1f} Saat Duruş)"
                top_avail_items = [f"{r['Turbine']} (UA: %{r['Availability_Pct']:.1f}, Duruş: {r['Downtime_Hours']:.1f} sa)" for r in anom_avail_rows[:5]]
                top_avail_txt = "; ".join(top_avail_items)

                dynamic_avail_notes = (
                    f"İncelenen dönemde ({date_str_avail}) santralde toplam {avail_anom_cnt} adet türbin ({anom_avail_str}) belirlenen %{avail_threshold:.1f} Utility Availability hedefinin altında kalmıştır.\n\n"
                    f"• Analiz & Tespit Dönemi: {date_str_avail}\n"
                    f"• Toplam Duruş Süresi: {total_downtime_hours:,.1f} Saat\n"
                    f"• Tahmini Toplam Üretim Kaybı: {tot_avail_lost_mwh:,.1f} MWh ({date_str_avail} tarihleri arası kümülatif kayıp)\n"
                    f"• Hedef Altı Türbinler: {top_avail_txt}\n\n"
                    f"Saha operasyon ve teknik bakım ekiplerinin türbin duruş kök nedenlerini, arıza loglarını ve servis müdahale planlarını ivedilikle incelemesini rica ederiz."
                )
            else:
                dynamic_avail_subj = f"ℹ️ [BİLGİ] {active_plant} [{date_str_avail}] — Utility Availability Durumu (%{avail_threshold:.1f}+ Hedef Sağlandı)"
                dynamic_avail_notes = f"İncelenen dönemde ({date_str_avail}) santraldeki tüm türbinler belirlenen %{avail_threshold:.1f} Utility Availability hedefinin üzerinde performans göstermiştir."

            avail_sig = f"{active_plant}_{avail_threshold}_{date_str_avail}_{avail_anom_cnt}_{anom_avail_str}_{total_downtime_hours:.1f}"
            if st.session_state.get('_last_avail_filter_sig') != avail_sig:
                st.session_state['_last_avail_filter_sig'] = avail_sig
                st.session_state['avail_subj'] = dynamic_avail_subj
                st.session_state['avail_notes'] = dynamic_avail_notes

            # Filtre/anomali değiştiğinde konu ve not yukarıda otomatik yenilenir
            # (imza: _last_avail_filter_sig); manuel buton gerekmez.
            st.caption("✨ Başlık ve açıklama uygulanan emreamadelik eşiğine (%) ve tespit edilen türbinlere göre dinamik güncellenir.")

            custom_emails_a = st.text_input("➕ Ek E-Posta Adresleri (Virgülle ayırarak yazabilirsiniz):", placeholder="ornek1@borusan.com, ornek2@enbw.com", key="avail_custom_em")
            
            email_subject_a = st.text_input(
                "📌 E-Posta Konusu:",
                value=st.session_state.get('avail_subj', dynamic_avail_subj),
                key="avail_subj"
            )
            
            additional_notes_a = st.text_area(
                "📝 Mühendis / Yönetici Notu (E-postaya eklenecektir):",
                value=st.session_state.get('avail_notes', dynamic_avail_notes),
                key="avail_notes",
                height=130
            )

        recipient_email_list_a = [all_user_options[lbl] for lbl in selected_recipients_a if lbl in all_user_options]
        if custom_emails_a:
            for c_em in custom_emails_a.split(","):
                c_em = c_em.strip()
                if c_em and c_em not in recipient_email_list_a:
                    recipient_email_list_a.append(c_em)
                    
        cc_email_list_a = [all_user_options[lbl] for lbl in selected_cc_a if lbl in all_user_options]
        sender_display_name_a = selected_sender_a.split("—")[0].strip()
        sender_email_address_a = selected_sender_a.split("—")[-1].strip() if "—" in selected_sender_a else current_user_email

        # Utility Availability Grafik Üretimi
        chart_base64_a = None
        from config.data_paths import mail_gecici as _dp_mg_fa
        chart_img_path_a = str(_dp_mg_fa("temp_email_avail_chart.png"))
        from services.fault.attachment_builder import generate_availability_chart_images
        from services.fault.mail_builder import build_availability_email_html

        _, chart_base64_a = generate_availability_chart_images(
            df_avail_res=df_avail_res,
            avail_threshold=avail_threshold,
            plant_name=active_plant,
            chart_img_path=chart_img_path_a
        )

        date_str_a = f"{selected_avail_dates[0].strftime('%d.%m.%Y')} – {selected_avail_dates[1].strftime('%d.%m.%Y')}" if len(selected_avail_dates) == 2 else ""

        def build_avail_html_email(for_outlook=False):
            return build_availability_email_html(
                df_avail_anomalies=df_avail_anomalies,
                recipient_emails=recipient_email_list_a,
                cc_emails=cc_email_list_a,
                plant_name=active_plant,
                date_str=date_str_a,
                avail_threshold=avail_threshold,
                site_mean_avail=site_mean_avail,
                total_downtime_hours=total_downtime_hours,
                sender_name=sender_display_name_a,
                sender_email=sender_email_address_a,
                chart_base64=chart_base64_a,
                for_outlook=for_outlook
            )
        html_avail_preview = build_avail_html_email(for_outlook=False)
        html_avail_outlook = build_avail_html_email(for_outlook=True)

        with col_am2:
            st.markdown("##### 👁️ E-Posta Önizlemesi (Grafikli)")
            st.components.v1.html(html_avail_preview, height=530, scrolling=True)

        st.markdown("<br>", unsafe_allow_html=True)
        btn_col_a1, btn_col_a2 = st.columns([1, 1])
        
        with btn_col_a1:
            send_btn_a = st.button("🚀 Outlook Üzerinden Doğrudan Gönder", type="primary", width="stretch", key="avail_send_btn")
        with btn_col_a2:
            open_outlook_btn_a = st.button("📩 Outlook Penceresinde Aç & İncele", width="stretch", key="avail_open_btn")
            
        if send_btn_a or open_outlook_btn_a:
            if not recipient_email_list_a:
                st.error("Lütfen en az bir alıcı (Kime) e-posta adresi seçiniz!")
            else:
                is_auto_a = bool(send_btn_a)
                action_text_a = "E-posta Outlook üzerinden gönderiliyor..." if is_auto_a else "E-posta Outlook uygulamasında açılıyor..."
                with st.spinner(action_text_a):
                    avail_turbine_details = []
                    if not df_avail_anomalies.empty:
                        for _, r_row in df_avail_anomalies.iterrows():
                            avail_turbine_details.append({
                                "turbine": str(r_row['Turbine']),
                                "impact_mwh": float(r_row['Lost_MWh']),
                                "downtime_hours": float(r_row['Downtime_Hours']),
                                "availability_pct": float(r_row['Availability_Pct']),
                                "action": str(r_row.get('Action', '')),
                                "top_reason": str(r_row.get('Top_Reason', ''))
                            })

                    success_a, msg_a = dispatch_outlook_mail(
                        recipient_email_list_a,
                        cc_email_list_a,
                        email_subject_a,
                        html_avail_outlook,
                        img_attachment_path=chart_img_path_a,
                        auto_send=is_auto_a,
                        action_metadata={
                            "plant": active_plant,
                            "turbines": anom_avail_turbs,
                            "anomaly_type": "Utility Availability / Duruş & Emre Amadelik",
                            "impact_mwh": float(tot_avail_lost_mwh),
                            "analysis_period": date_str_avail,
                            "deviation_desc": f"%{avail_threshold:.1f} Altı Düşük Utility Availability ({avail_anom_cnt} türbin: {anom_avail_str}, {total_downtime_hours:,.1f} sa duruş, {date_str_avail})",
                            "notes": additional_notes_a,
                            "split_by_turbine": True,
                            "per_turbine_details": avail_turbine_details
                        }
                    )
                    if success_a:
                        st.markdown(f"<div style='background:#f0fdf4; border:1px solid #bbf7d0; border-radius:8px; padding:15px; margin:15px 0; font-size:13.5px; color:#166534;'>{msg_a}</div>", unsafe_allow_html=True)
                        st.balloons()
                    else:
                        st.error(f"❌ {msg_a}")


