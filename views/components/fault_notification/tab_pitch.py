"""
Sekme 3: Pitch Dinamikleri Anomalileri
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu
"""
import re
import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go
from theme import render_section_header, render_metric_card
from loaders.column_resolver import resolve_run_counter_col
from loaders.metadata_loader import resolve_turbine_meta
from services.performance_pipeline import filter_full_operation_slices


def _resolve_pitch_plant(active_plant) -> str:
    """Pitch meta çözümü için aktif saha: önce fonksiyon parametresi, sonra oturum."""
    return str(active_plant or st.session_state.get('selected_plant', '') or '')


def _resolve_pitch_meta(meta_all_p, active_plant_p, turbine_code) -> dict:
    """Seçili sahanın türbin metasını `resolve_turbine_meta` ile çözer (seri-no uyumlu)."""
    plant_meta = meta_all_p.get(active_plant_p, {}) if isinstance(meta_all_p, dict) else {}
    return resolve_turbine_meta(plant_meta, turbine_code) or {}


def _is_hydraulic_pitch_system(m_model: str, plant_lower: str, m_str: str) -> bool:
    """Pitch sistemi sınıflandırması (hidrolik LVDT mi, elektrikli motor mu).

    'pc1' eşleşmesi tam token olarak aranır (`\\bpc1\\b`); böylece 'pc10'..'pc19'
    gibi kodlar yanlışlıkla 'pc1' alt-metnine takılmaz.
    """
    m_model = str(m_model or '').lower()
    plant_lower = str(plant_lower or '').lower()
    m_str = str(m_str or '').lower()
    return bool(
        any(k in m_model for k in ['v90', 'v112', 'v126', 'v136', 'vestas', 'g90', 'g97', 'g114', 'sg', 'swt', 'siemens', 'gamesa']) or
        any(k in plant_lower for k in ['bandirma', 'balabanli', 'kiyikoy', 'fuat', 'pelit']) or
        any(k in m_str for k in ['vestas', 'v90', 'v112', 'siemens', 'gamesa', 'sgre', 'g90', 'g97', 'sg', 'pc18', 'pc21', 'pc22', 'pc23', 'pc24', 'pc25']) or
        re.search(r'\bpc1\b', m_str) is not None
    )

def render_tab_pitch(
    df_scada,
    time_col,
    wind_col,
    active_plant,
    all_turbines,
    min_date,
    max_date,
    default_ab_dates,
    plant_recipients,
    cc_recipients,
    all_user_options,
    dispatch_outlook_mail,
    get_anomaly_timestamp,
    _mapping=None,
    model_turb_map=None,
    turb_dev_map=None
):
    """Kanat acisi dinamikleri ve 0-noktasi anomali sekmesini render eder."""
    if _mapping is None:
        _mapping = {}
    if model_turb_map is None:
        model_turb_map = {}
    if turb_dev_map is None:
        turb_dev_map = {}
    render_section_header("⚙️ Pitch Tespit Kriterleri ve Eşik Ayarları")
    col_p1, col_p2, col_p3 = st.columns([2, 3, 2])

    with col_p1:
        pitch_threshold = st.slider(
            "🔴 Minimum Taban Pitch Sapma Eşiği (°):",
            min_value=1.0, max_value=6.0, value=3.0, step=0.5,
            help="4-9 m/s kısmi yük bölgesinde model medyanına göre bu açıdan fazla sapan (erken kapanan) türbinler anomali sayılır."
        )

    from utils.date_filter_store import apply_custom_range, clamp_date_range
    default_ab_dates = clamp_date_range(
        default_ab_dates, min_date, max_date, session=st.session_state, widget_key="pitch_anom_date_filter"
    )
    with col_p2:
        selected_pitch_dates = st.date_input("📅 Analiz Tarih Aralığı:", value=default_ab_dates, min_value=min_date, max_value=max_date, key="pitch_anom_date_filter")

    with col_p3:
        storm_pitch_w = st.slider("🌪️ Fırtına Bölgesi (m/s):", min_value=12.0, max_value=22.0, value=(13.0, 17.0), step=0.5, key="pitch_anom_storm_w")

    if isinstance(selected_pitch_dates, (tuple, list)) and len(selected_pitch_dates) == 2:
        if apply_custom_range(st.session_state, tuple(selected_pitch_dates), [], skip_keys=("pitch_anom_date_filter",)):
            st.rerun()

    # Boolean maske zaten yeni çerçeve döndürür; ek .copy() 4 GB sunucuda
    # bellek baskısı yaratıyordu.
    if len(selected_pitch_dates) == 2:
        p_start_d, p_end_d = selected_pitch_dates
        df_pt_filtered = df_scada[(df_scada[time_col] >= pd.Timestamp(p_start_d)) & (df_scada[time_col] < pd.Timestamp(p_end_d) + pd.Timedelta(days=1))]
    else:
        df_pt_filtered = df_scada

    if st.session_state.get('use_curtailment_filter', True):
        from data_processor import filter_curtailment_scada
        df_pt_filtered = filter_curtailment_scada(df_pt_filtered, time_col=time_col, plant_name=active_plant)

    del_pts = st.session_state.get('deleted_points', set())
    if del_pts:
        df_pt_filtered = df_pt_filtered[~df_pt_filtered.index.isin(del_pts)]

    # TAM ÇALIŞIR ARALIK FİLTRESİ (run-hours): arızalı/duruş dilimlerindeki
    # tüylenmiş (feather) pitch açıları istatistiği kirletmesin diye yalnızca
    # tam çalışmış 10 dk dilimler (run ≥ 599 sn) analize alınır.
    # Kolon yoksa eski davranış korunur (tüm dilimler).
    run_col_pitch = resolve_run_counter_col(df_pt_filtered.columns)
    run_filter_n_out = 0
    if run_col_pitch:
        n_before_run = len(df_pt_filtered)
        df_pt_filtered = filter_full_operation_slices(df_pt_filtered, run_col_pitch, min_run_seconds=599.0)
        run_filter_n_out = n_before_run - len(df_pt_filtered)
        st.caption(f"⏱️ Tam-çalışır filtresi aktif (run ≥ 599 sn): {run_filter_n_out} duruş/eksik dilim elendi, {len(df_pt_filtered)} çalışır dilim analizde.")
    else:
        st.caption("ℹ️ Run-hours kolonu bulunamadı; tüm dilimler dahil edildi (duruş dilimleri sonucu etkileyebilir).")

    # Kolon tespitleri
    pitch_col_name = next((c for c in df_pt_filtered.columns if 'pitch' in c.lower() and 'std' not in c.lower()), None)
    pitch_std_col_name = next((c for c in df_pt_filtered.columns if 'pitch' in c.lower() and 'std' in c.lower()), None)

    f_sub = df_pt_filtered[(df_pt_filtered[wind_col] >= 4.0) & (df_pt_filtered[wind_col] <= 9.0)]
    h_sub = df_pt_filtered[(df_pt_filtered[wind_col] >= storm_pitch_w[0]) & (df_pt_filtered[wind_col] <= storm_pitch_w[1])]

    m_medians = {}
    if _mapping and not f_sub.empty and pitch_col_name:
        for pc_k, pc_turbs in model_turb_map.items():
            sub_pc = f_sub[f_sub['Turbine'].isin(pc_turbs)]
            if not sub_pc.empty:
                m_medians[pc_k] = sub_pc[pitch_col_name].median()

    pitch_analysis_results = []

    for t_item in all_turbines:
        t_m_group = _mapping.get(t_item, "Genel")
        t_f = f_sub[f_sub['Turbine'] == t_item]
        t_h = h_sub[h_sub['Turbine'] == t_item]
        
        m_fine = t_f[pitch_col_name].mean() if not t_f.empty and pitch_col_name else np.nan
        m_med = m_medians.get(t_m_group, np.nan)
        off_ref = (m_fine - m_med) if pd.notna(m_fine) and pd.notna(m_med) else np.nan
        m_high = t_h[pitch_col_name].mean() if not t_h.empty and pitch_col_name else np.nan
        m_s = df_pt_filtered[df_pt_filtered['Turbine'] == t_item][pitch_std_col_name].mean() if pitch_std_col_name and pitch_std_col_name in df_pt_filtered.columns else np.nan
        
        m_str = str(t_m_group).lower()
        # Portföy Kuralı: Vestas ve Siemens Gamesa -> Hidrolik Pistonlu (LVDT)
        #                 Nordex ve GE -> Elektrik Motorlu (Encoder/Servo)
        meta_all_p = st.session_state.get('turbine_metadata', {})
        active_plant_p = _resolve_pitch_plant(active_plant)
        p_meta = _resolve_pitch_meta(meta_all_p, active_plant_p, t_item)
        m_model = str(p_meta.get('model', '')).lower()
        plant_lower = str(active_plant_p).lower()
        
        is_hydraulic = _is_hydraulic_pitch_system(m_model, plant_lower, m_str)
        p_type = "Hidrolik Pistonlu (LVDT)" if is_hydraulic else "Elektrikli Motorlu (Encoder)"
        brand_label = "Vestas / SGRE" if is_hydraulic else "Nordex / GE"
        
        t_pc_loss = turb_dev_map.get(t_item, 0.0) if turb_dev_map else 0.0
        t_gross = 1000.0
        
        # TEŞHİS MANTIĞI
        if pd.isna(off_ref):
            p_diag = "⚪ Veri Yetersiz"
            p_action = "Yeterli SCADA kaydı bulunamadı."
            is_p_anom = False
            est_p_loss_mwh = 0.0
        elif off_ref >= pitch_threshold or (pd.notna(m_fine) and m_fine >= 5.5):
            p_diag = "🔴 Kritik Erken Kapanma (Pitch 0 Hatası)"
            if is_hydraulic:
                p_action = f"{brand_label} hidrolik silindir mekanik 0 pimi (Zero-pin) ve LVDT lineer sensör sıfırlaması yapılmalıdır."
            else:
                p_action = f"{brand_label} mekanik sıfır pimi ve elektrikli pitch motor enkoderi/sürücüsü yeniden kalibre edilmelidir."
            is_p_anom = True
            est_p_loss_mwh = (max(0.0, t_pc_loss) / 100.0) * t_gross
        elif pd.notna(m_high) and m_high < 8.0:
            p_diag = "🔴 Fırtınada Kapanmama (Rüzgar Dökememe)"
            if is_hydraulic:
                p_action = f"{brand_label} hidrolik oransal valf, silindir sızdırmazlığı ve acil durum akümülatör basınçları kontrol edilmelidir."
            else:
                p_action = f"{brand_label} pitch motor sürücüsü, acil durum fren bataryaları ve fren balataları test edilmelidir."
            is_p_anom = True
            est_p_loss_mwh = 0.0
        elif pd.notna(m_s) and m_s > 2.0:
            p_diag = "🟡 Pitch Titremesi / Kararsızlık"
            if is_hydraulic:
                p_action = f"{brand_label} hidrolik oransal valf avlanması (hunting) ve hidrolik yağ kirliliği/filtreleri kontrol edilmelidir."
            else:
                p_action = f"{brand_label} pitch servo PID kontrol parametreleri ve pinyon dişli boşluğu incelenmelidir."
            is_p_anom = False
            est_p_loss_mwh = 0.0
        elif off_ref >= 1.5:
            p_diag = "🟡 Hafif Erken Kapanma (İzlemeye Al)"
            p_action = "Üretim sapması izlenmeli; taban açısı periyodik kontrole alınmalı."
            is_p_anom = False
            est_p_loss_mwh = (max(0.0, t_pc_loss) / 100.0) * t_gross * 0.3
        else:
            p_diag = "🟢 Normal Pitch Dinamiği"
            p_action = "Pitch kontrolü nominal sınırlar içinde."
            is_p_anom = False
            est_p_loss_mwh = 0.0
            
        pitch_analysis_results.append({
            "Turbine": t_item,
            "Model": t_m_group,
            "Pitch_Type": p_type,
            "Base_Pitch_Deg": m_fine,
            "Model_Offset_Deg": off_ref,
            "Storm_Pitch_Deg": m_high,
            "Pitch_Std_Deg": m_s,
            "PC_Loss_Pct": t_pc_loss,
            "Est_Loss_MWh": est_p_loss_mwh,
            "Diagnosis": p_diag,
            "Action": p_action,
            "Is_Anomaly": is_p_anom
        })

    anom_pitch_list = [r for r in pitch_analysis_results if r["Is_Anomaly"]]
    total_pitch_loss_mwh = sum(r["Est_Loss_MWh"] for r in anom_pitch_list)
    critical_zero_count = len([r for r in anom_pitch_list if "Pitch 0 Hatası" in r["Diagnosis"]])

    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("📊 Pitch Dinamikleri Anomali ve Kayıp Özeti")
    
    kp1, kp2, kp3, kp4 = st.columns(4)
    with kp1:
        render_metric_card("İNCELENEN TÜRBİN", f"{len(all_turbines)}", "adet", "blue")
    with kp2:
        render_metric_card("PITCH ANOMALİSİ", f"{len(anom_pitch_list)}", "türbin", "red" if anom_pitch_list else "green")
    with kp3:
        render_metric_card("PITCH 0 HATALI TÜRBİN", f"{critical_zero_count}", "adet (Acil)", "red" if critical_zero_count > 0 else "green")
    with kp4:
        render_metric_card("ERKEN KAPANMA KAYBI", f"{total_pitch_loss_mwh:,.1f}", "MWh", "red" if total_pitch_loss_mwh > 0 else "blue")
    if not turb_dev_map:
        st.caption("\u2139\uFE0F G\u00fc\u00e7 e\u011frisi sapma haritas\u0131 bu ekranda bo\u015F; erken kapanma kayb\u0131 tahmin edilemedi (0 g\u00f6steriliyor).")

    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header(f"📋 Tespit Edilen Pitch Dinamiği Anomali Listesi ({len(anom_pitch_list)} Türbin)")

    if anom_pitch_list:
        df_p_show = pd.DataFrame(anom_pitch_list)[[
            "Turbine", "Model", "Pitch_Type", "Base_Pitch_Deg", "Model_Offset_Deg", "Storm_Pitch_Deg", "PC_Loss_Pct", "Est_Loss_MWh", "Diagnosis", "Action"
        ]].rename(columns={
            "Turbine": "Türbin Kodu",
            "Model": "Model Grubu",
            "Pitch_Type": "Pitch Sistemi Tipi",
            "Base_Pitch_Deg": "Taban Pitch (4-9 m/s)",
            "Model_Offset_Deg": "Model Sapması (°)",
            "Storm_Pitch_Deg": "Fırtına Pitch (13-17 m/s)",
            "PC_Loss_Pct": "Power Curve Kaybı (%)",
            "Est_Loss_MWh": "Tahmini Kayıp (MWh)",
            "Diagnosis": "Teşhis",
            "Action": "Önerilen Saha Aksiyonu"
        })

        df_p_show['Tespit Tarih & Saati'] = df_p_show['Türbin Kodu'].apply(lambda t: get_anomaly_timestamp(active_plant, t, "Blade Pitch"))
        df_p_show['Tespit Türü'] = "🤖 Otomatik (SCADA)"

        fmt_p_dict = {
            "Taban Pitch (4-9 m/s)": "{:.2f}°",
            "Model Sapması (°)": "{:+.2f}°",
            "Fırtına Pitch (13-17 m/s)": "{:.2f}°",
            "Power Curve Kaybı (%)": "%{:.1f}",
            "Tahmini Kayıp (MWh)": "{:,.1f}"
        }

        def _style_p_diag(val):
            if '🔴' in str(val): return 'background-color: #fee2e2; color: #991b1b; font-weight: bold;'
            elif '🟡' in str(val): return 'background-color: #fef3c7; color: #92400e; font-weight: bold;'
            return ''

        p_cols = ["Tespit Tarih & Saati", "Tespit Türü", "Türbin Kodu", "Model Grubu", "Pitch Sistemi Tipi", "Taban Pitch (4-9 m/s)", "Model Sapması (°)", "Fırtına Pitch (13-17 m/s)", "Power Curve Kaybı (%)", "Tahmini Kayıp (MWh)", "Teşhis", "Önerilen Saha Aksiyonu"]
        styled_p_table = df_p_show[p_cols].style.format(fmt_p_dict, na_rep="-").map(_style_p_diag, subset=['Teşhis'])
        st.dataframe(styled_p_table, width="stretch", hide_index=True)
    else:
        st.success("✅ Seçili kriterlere göre santralde kritik bir Pitch 0 / Erken Kapanma anomalisi tespit edilmedi.")

    # Karşılaştırma Grafiği
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("📉 Taban Pitch (4-9 m/s) ve Model Medyan Sapma Grafiği")
    
    df_all_p = pd.DataFrame(pitch_analysis_results).sort_values(by="Base_Pitch_Deg", ascending=False)
    fig_p_bar = go.Figure()
    
    colors_p = []
    for r in df_all_p.itertuples():
        if '🔴' in r.Diagnosis: colors_p.append("#ef4444")
        elif '🟡' in r.Diagnosis: colors_p.append("#f59e0b")
        else: colors_p.append("#10b981")
        
    fig_p_bar.add_trace(go.Bar(
        x=df_all_p["Turbine"],
        y=df_all_p["Base_Pitch_Deg"],
        marker_color=colors_p,
        hovertemplate="<b>%{x}</b><br>Taban Pitch: %{y:.2f}°<extra></extra>"
    ))
    fig_p_bar.add_hline(y=5.5, line_dash="dash", line_color="#ef4444", annotation_text="5.5° Kritik Erken Kapanma Sınırı")
    fig_p_bar.update_layout(
        title="<b>Tüm Türbinlerin Kısmi Yük (4-9 m/s) Taban Pitch Açıları (°)</b><br><span style='font-size:11px;color:#64748b;'>Sıralama taban pitch değerine göredir; renkler teşhise göredir (🔴 kritik/🟡 izlem/🟢 normal — örn. fırtına kuralından kızaran türbin düşük değerde de kırmızı görünür)</span>",
        xaxis_title="<b>Türbin</b>",
        yaxis_title="<b>Taban Pitch Açısı (°)</b>",
        height=400,
        margin=dict(t=80, b=40, l=50, r=40)
    )
    st.plotly_chart(fig_p_bar, width="stretch")

    # OUTLOOK BİLDİRİM BÖLÜMÜ
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("📧 Pitch Mekanik Sıfırlama & Hidrolik Kontrol Talimatı")

    col_pm1, col_pm2 = st.columns([1, 1])
    with col_pm1:
        sel_rec_p = st.multiselect(
            "📬 Alıcılar (Kime):",
            options=list(all_user_options.keys()),
            default=[lbl for lbl in plant_recipients if any(k in lbl for k in ["Santral", "Teknisyen", "Şef", "Murat", "Can", "Yakuphan", "Deneme"])] if plant_recipients else list(all_user_options.keys())[:2],
            key="pitch_rec_emails"
        )
        recipient_email_list_p = [all_user_options[lbl] for lbl in sel_rec_p if lbl in all_user_options]

        sel_cc_p = st.multiselect(
            "📋 Bilgi (CC):",
            options=list(all_user_options.keys()),
            default=[lbl for lbl in cc_recipients if any(k in lbl for k in ["Serkan", "Sefa", "Ali Rıza", "Santraller", "Bölge"])] if cc_recipients else list(all_user_options.keys())[:2],
            key="pitch_cc_emails"
        )
        cc_email_list_p = [all_user_options[lbl] for lbl in sel_cc_p if lbl in all_user_options]
        
        # --- DİNAMİK PITCH E-POSTA VE YÖNETİCİ NOTU MOTORU ---
        anom_pitch_turbs = [r['Turbine'] for r in anom_pitch_list]
        anom_pitch_str = ", ".join(anom_pitch_turbs) if anom_pitch_turbs else "Yok"
        pitch_count = len(anom_pitch_turbs)
        tot_pitch_loss_val = float(total_pitch_loss_mwh)

        if isinstance(selected_pitch_dates, (tuple, list)) and len(selected_pitch_dates) >= 2:
            date_str_pitch = f"{selected_pitch_dates[0].strftime('%d.%m.%Y')} – {selected_pitch_dates[1].strftime('%d.%m.%Y')}"
        elif isinstance(selected_pitch_dates, (tuple, list)) and len(selected_pitch_dates) == 1:
            date_str_pitch = f"{selected_pitch_dates[0].strftime('%d.%m.%Y')}"
        else:
            date_str_pitch = "Seçili Dönem"

        if pitch_count > 0:
            dynamic_pitch_subj = f"📐 [PITCH UYARISI] {active_plant} [{date_str_pitch}] — {pitch_count} Türbinde Kanat 0 Sapması: {anom_pitch_str} ({tot_pitch_loss_val:,.1f} MWh Kayıp)"
            top_pitch_items = [f"{r['Turbine']} (Offset: {r['Model_Offset_Deg']:+.2f}°, Kayıp: %{r['PC_Loss_Pct']:.1f})" for r in anom_pitch_list[:5]]
            top_pitch_txt = "; ".join(top_pitch_items)
            
            dynamic_pitch_notes = (
                f"SCADA kanat dinamikleri analizi sonucunda ({date_str_pitch}) santraldeki toplam {pitch_count} adet türbinde ({anom_pitch_str}) taban pitch sapma eşiği ({pitch_threshold:.1f}°) üzerinde erken kanat kapanması tespit edilmiştir.\n\n"
                f"• Analiz / Tespit Dönemi: {date_str_pitch}\n"
                f"• Tahmini Toplam Üretim Kaybı: {tot_pitch_loss_val:,.1f} MWh ({date_str_pitch} tarihleri arasındaki kümülatif kayıp)\n"
                f"• Öne Çıkan Türbinler: {top_pitch_txt}\n\n"
                f"Saha servis ekibinin türbinlerde kanat mekanik sıfır (zero-pin) pim kontrolü, enkoder kalibrasyonu ve hidrolik basınç testlerini gerçekleştirmesini rica ederiz."
            )
        else:
            dynamic_pitch_subj = f"ℹ️ [BİLGİ] {active_plant} [{date_str_pitch}] — Pitch Dinamikleri Raporu ({pitch_threshold:.1f}° Eşiğinde Sapma Yok)"
            dynamic_pitch_notes = f"Santral genelinde ({date_str_pitch}) {pitch_threshold:.1f}° üzerinde taban pitch açısı sapması gösteren kritik bir türbin tespit edilmemiştir.\n\n• Analiz Dönemi: {date_str_pitch}"

        pitch_sig = f"{active_plant}_{pitch_threshold}_{date_str_pitch}_{pitch_count}_{anom_pitch_str}_{tot_pitch_loss_val:.1f}"
        if st.session_state.get('_last_pitch_filter_sig') != pitch_sig:
            st.session_state['_last_pitch_filter_sig'] = pitch_sig
            st.session_state['pitch_subj'] = dynamic_pitch_subj
            st.session_state['pitch_notes'] = dynamic_pitch_notes

        # Filtre/anomali değiştiğinde konu ve not yukarıda otomatik yenilenir
        # (imza: _last_pitch_filter_sig); manuel buton gerekmez.
        st.caption("✨ Başlık ve açıklama uygulanan eşik açısına (°) ve tespit edilen türbinlere göre dinamik güncellenir.")

        email_subject_p = st.text_input("📝 E-Posta Konusu:", value=st.session_state.get('pitch_subj', dynamic_pitch_subj), key="pitch_subj")
        additional_notes_p = st.text_area("📝 Mühendis / Yönetici Notu (E-postaya eklenecektir):", value=st.session_state.get('pitch_notes', dynamic_pitch_notes), key="pitch_notes", height=130)

    # HTML Hazirlama (services.fault.mail_builder)
    from services.fault.mail_builder import build_pitch_email_html
    def build_pitch_html_email():
        return build_pitch_email_html(
            anom_pitch_list=anom_pitch_list,
            plant_name=active_plant,
            notes=additional_notes_p
        )
    html_pitch_preview = build_pitch_html_email()
    with col_pm2:
        st.markdown("##### 👁️ E-Posta Önizlemesi")
        st.components.v1.html(html_pitch_preview, height=380, scrolling=True)

    send_btn_p = st.button("📌 Açık Aksiyon Kaydı Oluştur", type="primary", width="stretch", key="pitch_send_btn")

    if send_btn_p:
        with st.spinner("Açık aksiyon kaydı oluşturuluyor..."):
            pitch_turbine_details = []
            for r_p in anom_pitch_list:
                pitch_turbine_details.append({
                    "turbine": str(r_p['Turbine']),
                    "impact_mwh": float(r_p.get('Est_Loss_MWh', 0.0) or (tot_pitch_loss_val / len(anom_pitch_list) if len(anom_pitch_list) > 0 else 0.0)),
                    "offset_deg": float(r_p.get('Model_Offset_Deg', 0.0)),
                    "base_pitch": float(r_p.get('Base_Pitch_Deg', 0.0)),
                    "action": str(r_p.get('Action', ''))
                })

            success_p, msg_p = dispatch_outlook_mail(
                recipient_email_list_p, cc_email_list_p, email_subject_p, html_pitch_preview, auto_send=True,
                action_metadata={
                    "plant": active_plant,
                    "turbines": anom_pitch_turbs,
                    "anomaly_type": "Blade Pitch / Kanat Açısı Hatası",
                    "impact_mwh": float(tot_pitch_loss_val),
                    "analysis_period": date_str_pitch,
                    "deviation_desc": f"Erken Kanat Kapanması / Pitch 0 Hatası ({pitch_count} türbin: {anom_pitch_str}, {date_str_pitch})",
                    "notes": additional_notes_p,
                    "split_by_turbine": True,
                    "per_turbine_details": pitch_turbine_details
                }
            )
            if success_p:
                st.markdown(f"<div style='background:#f0fdf4; border:1px solid #bbf7d0; border-radius:8px; padding:15px; margin:15px 0; font-size:13.5px; color:#166534;'>{msg_p}</div>", unsafe_allow_html=True)
                st.balloons()
            else:
                st.error(f"❌ {msg_p}")


