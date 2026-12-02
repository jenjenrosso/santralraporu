"""
Sekme 2: Yaw Misalignment Anomalileri
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu
"""
import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go
import json
from theme import render_section_header, render_metric_card
from data_processor import calculate_fleet_spatial_yaw_misalignment

def render_tab_yaw(
    df_scada,
    time_col,
    wind_col,
    power_col,
    active_plant,
    all_turbines,
    min_date,
    max_date,
    default_ab_dates,
    plant_recipients,
    cc_recipients,
    all_user_options,
    dispatch_outlook_mail,
    get_anomaly_timestamp
):
    """Ruzgar sapma (yaw misalignment) tespiti ve bildirim sekmesini render eder."""
    render_section_header("⚙️ Yaw Offset Hatası Tespit Kriterleri ve Eşik Ayarları")
    col_y1, col_y2, col_y3 = st.columns([2, 3, 2])

    with col_y1:
        yaw_threshold = st.slider(
            "🔴 Minimum Yaw Sapma Eşiği (°):",
            min_value=1.0, max_value=10.0, value=4.0, step=0.5,
            help="Model ortalamasından bu dereceden fazla sapan türbinler anomali listesine alınır."
        )

    from utils.date_filter_store import clamp_date_range
    default_ab_dates = clamp_date_range(
        default_ab_dates, min_date, max_date, session=st.session_state, widget_key="yaw_anom_date_filter"
    )
    with col_y2:
        selected_yaw_dates = st.date_input("📅 Analiz Tarih Aralığı:", value=default_ab_dates, min_value=min_date, max_value=max_date, key="yaw_anom_date_filter")

    with col_y3:
        yaw_w_range = st.slider("🌪️ Aktif Üretim Rüzgar Aralığı (m/s):", min_value=4.0, max_value=20.0, value=(6.0, 15.0), step=0.5, key="yaw_anom_w_range")

    if selected_yaw_dates != default_ab_dates and isinstance(selected_yaw_dates, (tuple, list)) and len(selected_yaw_dates) >= 1:
        st.session_state['global_date_picker'] = selected_yaw_dates
        st.session_state['global_start_date'] = selected_yaw_dates[0]
        st.session_state['global_end_date'] = selected_yaw_dates[1] if len(selected_yaw_dates) == 2 else selected_yaw_dates[0]
        st.rerun()

    if len(selected_yaw_dates) == 2:
        y_start_d, y_end_d = selected_yaw_dates
        df_yw_filtered = df_scada[(df_scada[time_col] >= pd.Timestamp(y_start_d)) & (df_scada[time_col] <= pd.Timestamp(y_end_d) + pd.Timedelta(days=1))].copy()
    else:
        df_yw_filtered = df_scada.copy()

    if st.session_state.get('use_curtailment_filter', True):
        from data_processor import filter_curtailment_scada
        df_yw_filtered = filter_curtailment_scada(df_yw_filtered, time_col=time_col, plant_name=active_plant)

    del_pts = st.session_state.get('deleted_points', set())
    if del_pts:
        df_yw_filtered = df_yw_filtered[~df_yw_filtered.index.isin(del_pts)]

    # Kolon tespitleri
    abs_dir_col_name = next((c for c in df_yw_filtered.columns if 'absolute' in c.lower() and 'dir' in c.lower()), None)
    rel_dir_col_name = next((c for c in df_yw_filtered.columns if ('relative' in c.lower() or 'vane' in c.lower()) and 'dir' in c.lower() and 'std' not in c.lower()), None)
    
    # Santral meta verisi (Koordinatlar)
    plant_meta_all = st.session_state.get('turbine_metadata', {}).get(active_plant, {})
    if not plant_meta_all:
        try:
            from config.data_paths import oku_ortak as _dp_ortak_fy
            with open(str(_dp_ortak_fy('turbine_metadata.json')), 'r', encoding='utf-8') as f_m:
                plant_meta_all = json.load(f_m).get(active_plant, {})
        except Exception:
            plant_meta_all = {}

    # Modern Coğrafi Zaman-Senkron k-NN (3-NN Medyan) Analizi
    df_fleet_yaw, extra_geo = calculate_fleet_spatial_yaw_misalignment(
        df_scada=df_yw_filtered,
        plant_meta=plant_meta_all,
        wind_col=wind_col,
        power_col=power_col,
        abs_dir_col=abs_dir_col_name,
        time_col=time_col,
        w_min=yaw_w_range[0],
        w_max=yaw_w_range[1],
        p_min=50.0,
        k_neighbors=3
    )

    yaw_analysis_results = []
    _mapping = st.session_state.get('pc_mapping', {})

    if not df_fleet_yaw.empty:
        for row in df_fleet_yaw.itertuples():
            t_item = row.Turbine
            t_m_group = _mapping.get(t_item, "Genel")
            bias_deg = row.Spatial_Yaw_Bias
            abs_bias = row.Abs_Yaw_Bias
            rec_offset = row.Rec_PLC_Offset
            power_loss_pct = row.Power_Loss_Pct
            lost_mwh = row.Lost_MWh
            status_text = row.Status

            if abs_bias > 15.0:
                y_diag = "🔴 SCADA/Kuzey Ofseti Arızası"
                y_action = f"Pusula/Nacelle enkoder sıfırlaması yapılmalı; PLC'ye {rec_offset:+.2f}° ofset girilmelidir."
                is_y_anom = True
            elif abs_bias >= yaw_threshold:
                y_diag = "🔴 Ağır Yaw Sapması (Kalibrasyon Gerekli)"
                y_action = f"PLC'ye {rec_offset:+.2f}° kompanzasyon ofseti girilmeli veya lazer tarama yapılmalıdır."
                is_y_anom = True
            elif abs_bias >= 2.0:
                y_diag = "🟡 Orta Seviye Sapma (İzlemeye Al)"
                y_action = "Rüzgar takibi izlenmeli; sonraki periyodik bakımda kontrol listesine eklenmeli."
                is_y_anom = False
            else:
                y_diag = "🟢 Normal Hizalanma"
                y_action = "Hizalanma toleranslar dahilinde."
                is_y_anom = False

            yaw_analysis_results.append({
                "Turbine": t_item,
                "Model": t_m_group,
                "Abs_Bias_Deg": bias_deg,
                "Rel_Vane_Deg": 0.0,
                "Vane_Std_Deg": 0.0,
                "Loss_Pct": power_loss_pct if power_loss_pct is not None else np.nan,
                "Est_Loss_MWh": lost_mwh if lost_mwh is not None else 0.0,
                "Rec_Offset_Deg": rec_offset,
                "Diagnosis": y_diag,
                "Action": y_action,
                "Is_Anomaly": is_y_anom
            })

    anom_yaw_list = [r for r in yaw_analysis_results if r["Is_Anomaly"]]
    valid_losses = [r["Est_Loss_MWh"] for r in anom_yaw_list if pd.notna(r["Est_Loss_MWh"])]
    total_yaw_loss_mwh = sum(valid_losses) if valid_losses else 0.0
    valid_biases = [abs(r["Abs_Bias_Deg"]) for r in anom_yaw_list if pd.notna(r["Abs_Bias_Deg"])]
    avg_anom_bias = float(np.mean(valid_biases)) if valid_biases else 0.0

    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("📊 Yaw Offset Hatası Anomali ve Kayıp Özeti")
    
    ky1, ky2, ky3, ky4 = st.columns(4)
    with ky1:
        render_metric_card("İNCELENEN TÜRBİN", f"{len(all_turbines)}", "adet", "blue")
    with ky2:
        render_metric_card(f"YAW ANOMALİSİ", f"{len(anom_yaw_list)}", "türbin", "red" if anom_yaw_list else "green")
    with ky3:
        render_metric_card("TAHMİNİ YAW ENERJİ KAYBI", f"{total_yaw_loss_mwh:,.1f}", "MWh", "red" if total_yaw_loss_mwh > 0 else "blue")
    with ky4:
        render_metric_card("ORTALAMA ANOMALİ SAPMASI", f"{avg_anom_bias:.1f}°", "açısal sapma", "red" if avg_anom_bias >= yaw_threshold else "blue")

    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header(f"📋 Tespit Edilen Yaw Offset Hatası Anomali Listesi ({len(anom_yaw_list)} Türbin)")

    if anom_yaw_list:
        df_y_show = pd.DataFrame(anom_yaw_list)[[
            "Turbine", "Model", "Abs_Bias_Deg", "Rel_Vane_Deg", "Loss_Pct", "Est_Loss_MWh", "Rec_Offset_Deg", "Diagnosis", "Action"
        ]].rename(columns={
            "Turbine": "Türbin Kodu",
            "Model": "Model Grubu",
            "Abs_Bias_Deg": "Gerçek Yaw Sapması (°)",
            "Rel_Vane_Deg": "Rüzgar Takip Hatası (°)",
            "Loss_Pct": "Tahmini Güç Kaybı (%)",
            "Est_Loss_MWh": "Tahmini Enerji Kaybı (MWh)",
            "Rec_Offset_Deg": "Önerilen PLC Ofseti (°)",
            "Diagnosis": "Teşhis",
            "Action": "Önerilen Saha Aksiyonu"
        })

        df_y_show['Tespit Tarih & Saati'] = df_y_show['Türbin Kodu'].apply(lambda t: get_anomaly_timestamp(active_plant, t, "Yaw Misalignment"))
        df_y_show['Tespit Türü'] = "🤖 Otomatik (SCADA)"

        fmt_y_dict = {
            "Gerçek Yaw Sapması (°)": "{:+.2f}°",
            "Rüzgar Takip Hatası (°)": "{:+.2f}°",
            "Tahmini Güç Kaybı (%)": "%{:.2f}",
            "Tahmini Enerji Kaybı (MWh)": "{:,.1f}",
            "Önerilen PLC Ofseti (°)": "{:+.2f}°"
        }

        def _style_y_diag(val):
            if '🔴' in str(val): return 'background-color: #fee2e2; color: #991b1b; font-weight: bold;'
            elif '🔵' in str(val): return 'background-color: #e0f2fe; color: #075985; font-weight: bold;'
            elif '🟡' in str(val): return 'background-color: #fef3c7; color: #92400e; font-weight: bold;'
            return ''

        y_cols = ["Tespit Tarih & Saati", "Tespit Türü", "Türbin Kodu", "Model Grubu", "Gerçek Yaw Sapması (°)", "Rüzgar Takip Hatası (°)", "Tahmini Güç Kaybı (%)", "Tahmini Enerji Kaybı (MWh)", "Önerilen PLC Ofseti (°)", "Teşhis", "Önerilen Saha Aksiyonu"]
        styled_y_table = df_y_show[y_cols].style.format(fmt_y_dict, na_rep="-").map(_style_y_diag, subset=['Teşhis'])
        st.dataframe(styled_y_table, width="stretch", hide_index=True)
    else:
        st.success("✅ Seçili kriterlere göre santralde kritik bir Yaw Offset Hatası (Rüzgara Yan Bakma) anomalisi tespit edilmedi.")

    # Karşılaştırma Grafiği
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("📉 Santral Geneli Yaw Sapma Grafiği")
    
    df_all_y = pd.DataFrame(yaw_analysis_results).sort_values(by="Abs_Bias_Deg", ascending=False)
    fig_y_bar = go.Figure()
    
    colors_y = []
    for r in df_all_y.itertuples():
        if '🔴' in r.Diagnosis: colors_y.append("#ef4444")
        elif '🔵' in r.Diagnosis: colors_y.append("#0284c7")
        elif '🟡' in r.Diagnosis: colors_y.append("#f59e0b")
        else: colors_y.append("#10b981")
        
    fig_y_bar.add_trace(go.Bar(
        x=df_all_y["Turbine"],
        y=df_all_y["Abs_Bias_Deg"],
        marker_color=colors_y,
        hovertemplate="<b>%{x}</b><br>Sapma: %{y:+.2f}°<extra></extra>"
    ))
    fig_y_bar.add_hline(y=yaw_threshold, line_dash="dash", line_color="#ef4444", annotation_text=f"+{yaw_threshold}° Eşik")
    fig_y_bar.add_hline(y=-yaw_threshold, line_dash="dash", line_color="#ef4444", annotation_text=f"-{yaw_threshold}° Eşik")
    fig_y_bar.update_layout(
        title="<b>Tüm Türbinlerin Mutlak Pusula (Yaw) Sapmaları (°)</b>",
        xaxis_title="<b>Türbin</b>",
        yaxis_title="<b>Statik Yaw Sapması (°)</b>",
        height=380,
        margin=dict(t=50, b=40, l=50, r=40)
    )
    st.plotly_chart(fig_y_bar, width="stretch")

    # OUTLOOK BİLDİRİM BÖLÜMÜ
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("📧 Yaw Kalibrasyon Talimatı E-Posta Bildirimi")

    col_ym1, col_ym2 = st.columns([1, 1])
    with col_ym1:
        sel_rec_y = st.multiselect(
            "📬 Alıcılar (Kime):",
            options=list(all_user_options.keys()),
            default=[lbl for lbl in plant_recipients if any(k in lbl for k in ["Santral", "Teknisyen", "Şef", "Murat", "Can", "Yakuphan", "Deneme"])] if plant_recipients else list(all_user_options.keys())[:2],
            key="yaw_rec_emails"
        )
        recipient_email_list_y = [all_user_options[lbl] for lbl in sel_rec_y if lbl in all_user_options]

        sel_cc_y = st.multiselect(
            "📋 Bilgi (CC):",
            options=list(all_user_options.keys()),
            default=[lbl for lbl in cc_recipients if any(k in lbl for k in ["Serkan", "Sefa", "Ali Rıza", "Santraller", "Bölge"])] if cc_recipients else list(all_user_options.keys())[:2],
            key="yaw_cc_emails"
        )
        cc_email_list_y = [all_user_options[lbl] for lbl in sel_cc_y if lbl in all_user_options]
        # --- DİNAMİK YAW E-POSTA VE YÖNETİCİ NOTU MOTORU ---
        anom_yaw_turbs = [r['Turbine'] for r in anom_yaw_list]
        anom_yaw_str = ", ".join(anom_yaw_turbs) if anom_yaw_turbs else "Yok"
        yaw_count = len(anom_yaw_turbs)
        max_bias_val = max([abs(r['Abs_Bias_Deg']) for r in anom_yaw_list]) if anom_yaw_list else 0.0
        tot_yaw_loss_mwh = sum([float(r.get('Est_Loss_MWh', 0.0) or 0.0) for r in anom_yaw_list])

        if isinstance(selected_yaw_dates, (tuple, list)) and len(selected_yaw_dates) >= 2:
            date_str_yaw = f"{selected_yaw_dates[0].strftime('%d.%m.%Y')} – {selected_yaw_dates[1].strftime('%d.%m.%Y')}"
        elif isinstance(selected_yaw_dates, (tuple, list)) and len(selected_yaw_dates) == 1:
            date_str_yaw = f"{selected_yaw_dates[0].strftime('%d.%m.%Y')}"
        else:
            date_str_yaw = "Seçili Dönem"

        if yaw_count > 0:
            dynamic_yaw_subj = f"🎯 [YAW UYARISI] {active_plant} [{date_str_yaw}] — {yaw_count} Türbinde Rüzgar Takip (Yaw) Sapması: {anom_yaw_str} (Maks {max_bias_val:+.1f}°, {tot_yaw_loss_mwh:,.1f} MWh Kayıp)"
            top_yaw_items = [f"{r['Turbine']} ({r['Abs_Bias_Deg']:+.1f}°, PLC Ofseti: {r['Rec_Offset_Deg']:+.1f}°)" for r in anom_yaw_list[:5]]
            top_yaw_txt = "; ".join(top_yaw_items)
            
            dynamic_yaw_notes = (
                f"SCADA ve rüzgar takip analizi sonucunda ({date_str_yaw}) santraldeki toplam {yaw_count} adet türbinde ({anom_yaw_str}) belirlenen ±{yaw_threshold:.1f}° eşiğinin üzerinde statik Yaw Offset Hatası (rüzgara yan bakma) tespit edilmiştir.\n\n"
                f"• Analiz / Tespit Dönemi: {date_str_yaw}\n"
                f"• Tahmini Toplam Üretim Kaybı: {tot_yaw_loss_mwh:,.1f} MWh ({date_str_yaw} tarihleri arasındaki kümülatif kayıp)\n"
                f"• Maksimum Sapma: {max_bias_val:+.1f}°\n"
                f"• Önerilen PLC Ofsetleri: {top_yaw_txt}\n\n"
                f"İlgili türbinlerin PLC ve rüzgar bayrağı ofset parametrelerinde tabloda belirtilen düzeltmelerin uygulanmasını ve saha kontrolünün yapılmasını rica ederiz."
            )
        else:
            dynamic_yaw_subj = f"ℹ️ [BİLGİ] {active_plant} [{date_str_yaw}] — Yaw Durum Raporu (±{yaw_threshold:.1f}° Eşiğinde Sapma Yok)"
            dynamic_yaw_notes = f"Santral genelinde ({date_str_yaw}) ±{yaw_threshold:.1f}° üzerinde statik yönlenme (yaw) sapması gösteren kritik bir türbin tespit edilmemiştir.\n\n• Analiz Dönemi: {date_str_yaw}"

        yaw_sig = f"{active_plant}_{yaw_threshold}_{date_str_yaw}_{yaw_count}_{anom_yaw_str}_{max_bias_val:.2f}"
        if st.session_state.get('_last_yaw_filter_sig') != yaw_sig:
            st.session_state['_last_yaw_filter_sig'] = yaw_sig
            st.session_state['yaw_subj'] = dynamic_yaw_subj
            st.session_state['yaw_notes'] = dynamic_yaw_notes

        # Filtre/anomali değiştiğinde konu ve not yukarıda otomatik yenilenir
        # (imza: _last_yaw_filter_sig); manuel buton gerekmez.
        st.caption("✨ Başlık ve açıklama uygulanan eşik açısına (°) ve tespit edilen türbinlere göre dinamik güncellenir.")

        email_subject_y = st.text_input("📝 E-Posta Konusu:", value=st.session_state.get('yaw_subj', dynamic_yaw_subj), key="yaw_subj")
        additional_notes_y = st.text_area("📝 Mühendis / Yönetici Notu (E-postaya eklenecektir):", value=st.session_state.get('yaw_notes', dynamic_yaw_notes), key="yaw_notes", height=130)

    # HTML Hazirlama (services.fault.mail_builder)
    from services.fault.mail_builder import build_yaw_email_html
    def build_yaw_html_email():
        return build_yaw_email_html(
            anom_yaw_list=anom_yaw_list,
            plant_name=active_plant,
            notes=additional_notes_y
        )
    html_yaw_preview = build_yaw_html_email()
    with col_ym2:
        st.markdown("##### 👁️ E-Posta Önizlemesi")
        st.components.v1.html(html_yaw_preview, height=380, scrolling=True)

    y_btn1, y_btn2 = st.columns([1, 1])
    with y_btn1:
        send_btn_y = st.button("🚀 Outlook Üzerinden Doğrudan Gönder", type="primary", width="stretch", key="yaw_send_btn")
    with y_btn2:
        open_btn_y = st.button("📩 Outlook Penceresinde Aç & İncele", width="stretch", key="yaw_open_btn")

    if send_btn_y or open_btn_y:
        if not recipient_email_list_y:
            st.error("Lütfen en az bir alıcı e-posta adresi seçiniz!")
        else:
            is_auto_y = bool(send_btn_y)
            with st.spinner("E-posta işleniyor..."):
                yaw_turbine_details = []
                for r_y in anom_yaw_list:
                    yaw_turbine_details.append({
                        "turbine": str(r_y['Turbine']),
                        "impact_mwh": float(r_y.get('Est_Loss_MWh', 0.0) or (tot_yaw_loss_mwh / len(anom_yaw_list) if len(anom_yaw_list) > 0 else 0.0)),
                        "bias_deg": float(r_y.get('Abs_Bias_Deg', 0.0)),
                        "offset_deg": float(r_y.get('Rec_Offset_Deg', 0.0)),
                        "action": str(r_y.get('Action', ''))
                    })

                success_y, msg_y = dispatch_outlook_mail(
                    recipient_email_list_y, cc_email_list_y, email_subject_y, html_yaw_preview, auto_send=is_auto_y,
                    action_metadata={
                        "plant": active_plant,
                        "turbines": anom_yaw_turbs,
                        "anomaly_type": "Yaw Misalignment / Rüzgar Takip Hatası",
                        "impact_mwh": float(tot_yaw_loss_mwh),
                        "deviation_desc": f"Statik Yaw Sapması (Maks {max_bias_val:+.1f}°, {yaw_count} türbin: {anom_yaw_str} - {date_str_yaw})",
                        "analysis_period": date_str_yaw,
                        "notes": additional_notes_y,
                        "split_by_turbine": True,
                        "per_turbine_details": yaw_turbine_details
                    }
                )
                if success_y:
                    st.markdown(f"<div style='background:#f0fdf4; border:1px solid #bbf7d0; border-radius:8px; padding:15px; margin:15px 0; font-size:13.5px; color:#166534;'>{msg_y}</div>", unsafe_allow_html=True)
                    st.balloons()
                else:
                    st.error(f"❌ {msg_y}")


