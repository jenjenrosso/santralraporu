"""
Sekme 1: Power Curve Anomalileri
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
from loaders.column_resolver import resolve_run_counter_col
from services.performance_pipeline import filter_full_operation_slices

def render_tab_power_curve(
    df_scada,
    time_col,
    wind_col,
    power_col,
    active_plant,
    min_date,
    max_date,
    plant_recipients,
    cc_recipients,
    all_user_options,
    sender_options,
    current_user_email,
    dispatch_outlook_mail,
    get_anomaly_timestamp
):
    """Power curve sapma analizi ve bildirim sekmesini render eder."""
    st.markdown("<span style='background:#dcfce7; color:#166534; padding:2px 10px; border-radius:6px; font-weight:700; font-size:12px;'>KULLAN — birincil alarm kaynağı</span> <span style='font-size:12px; color:#475569;'>En sıkı filtre + kırpılmış sapma metriği.</span>", unsafe_allow_html=True)
    render_section_header("⚙️ Power Curve Tespit Kriterleri ve Eşik Ayarları")
    col_f1, col_f2, col_f3 = st.columns([2, 3.2, 2])

    with col_f1:
        threshold_pct = st.slider("🔴 Minimum Güç Sapma Eşiği (%):", min_value=5.0, max_value=30.0, value=10.0, step=1.0, help="Teorik güç eğrisine göre bu oranın üzerinde üretim kaybı yaşayan türbinler anomali listesine alınır.")

    from utils.date_filter_store import apply_custom_range, clamp_date_range
    default_ab_dates = clamp_date_range(
        st.session_state.get('global_date_picker', (min_date, max_date)),
        min_date,
        max_date,
        session=st.session_state,
        widget_key="pc_date_filter",
    )
    with col_f2:
        c_dt, c_curt = st.columns([1.5, 1.5])
        with c_dt:
            selected_dates = st.date_input("📅 Analiz Tarih Aralığı:", value=default_ab_dates, min_value=min_date, max_value=max_date, key="pc_date_filter")
        with c_curt:
            st.markdown("<div style='margin-top: 28px;'></div>", unsafe_allow_html=True)
            if 'filter_curtailment_anom' not in st.session_state:
                st.session_state['filter_curtailment_anom'] = st.session_state.get('use_curtailment_filter', True)

            def on_anom_curt_change():
                val = st.session_state['filter_curtailment_anom']
                st.session_state['use_curtailment_filter'] = val
                st.session_state['global_curtailment_toggle'] = val
                for k in ['filter_curtailment_pc', 'grid_filter_curtailment_cb']:
                    st.session_state[k] = val

            filter_curt_anom = st.checkbox(
                "Curtailment / YAT Filtrele",
                key="filter_curtailment_anom",
                on_change=on_anom_curt_change
            )

    with col_f3:
        wind_speed_range = st.slider("🌪️ Rüzgar Hızı Aralığı (m/s):", min_value=0.0, max_value=25.0, value=(3.0, 25.0), step=0.5, help="Analize dahil edilecek rüzgar hızı aralığı.")
        
    if isinstance(selected_dates, (tuple, list)) and len(selected_dates) == 2:
        if apply_custom_range(st.session_state, tuple(selected_dates), [], skip_keys=("pc_date_filter",)):
            st.rerun()

    # Tarih filtrelemesi (boolean maske zaten yeni çerçeve döndürür; ek .copy()
    # 4 GB sunucuda bellek baskısı yaratıyordu).
    if len(selected_dates) == 2:
        start_d, end_d = selected_dates
        df_filtered = df_scada[(df_scada[time_col] >= pd.Timestamp(start_d)) & (df_scada[time_col] < pd.Timestamp(end_d) + pd.Timedelta(days=1))]
    else:
        df_filtered = df_scada

    # Curtailment / YAT talimat filtrelemesi
    if st.session_state.get('use_curtailment_filter', True):
        from data_processor import filter_curtailment_scada
        df_filtered = filter_curtailment_scada(df_filtered, time_col=time_col, plant_name=active_plant)

    # Eğer manuel silinen aykırı noktalar varsa onları da hesaplamadan ve grafiklerden çıkar
    del_pts = st.session_state.get('deleted_points', set())
    if del_pts:
        df_filtered = df_filtered[~df_filtered.index.isin(del_pts)]

    # TAM ÇALIŞIR ARALIK FİLTRESİ (run-hours): kısmi çalışmış dilimlerin
    # 10-dk ortalama gücü düşük görünüp sapmayı şişirmesini engeller.
    # Tam-çalışır şartı yalnızca güvenilir sayaçta uygulanır; Gamesa/GE'de
    # sıfır veya seyrek Run sayacı bütün güç eğrisini boşaltmaz.
    # Kolon yoksa eski davranış korunur (tüm dilimler).
    run_col_pc = resolve_run_counter_col(df_filtered.columns)
    if run_col_pc:
        n_before_run = len(df_filtered)
        df_filtered = filter_full_operation_slices(df_filtered, run_col_pc, min_run_seconds=599.0)
        st.caption(f"⏱️ Tam-çalışır filtresi (güvenilir sayaçta, run ≥ 599 sn): {n_before_run - len(df_filtered)} duruş/eksik dilim elendi, {len(df_filtered)} çalışır dilim analizde. Duruş kayıpları Arıza ve Duruş Analizi sayfasında izlenir.")
    else:
        st.caption("ℹ️ Run-hours kolonu bulunamadı; tüm dilimler dahil edildi (duruş dilimleri sonucu etkileyebilir).")

    # SAF-NORMAL FİLTRESİ: arızalı/kısıtlı/derateli dilimler eğri ve sapma hesabından çıkar.
    if 'Is_Pure_Normal' in df_filtered.columns:
        _pn0 = len(df_filtered)
        df_filtered = df_filtered[df_filtered['Is_Pure_Normal'] == True].copy()
        _pn1 = len(df_filtered)
        if _pn0 != _pn1:
            st.caption(f"🛡️ Saf-normal filtre aktif: {(_pn0 - _pn1):,} arızalı/kısıtlı dilim elendi.")

    if df_filtered.empty:
        if st.session_state.get('active_filter_mode') == '24h':
            st.warning("⚠️ Son 24 saate ait veri bulunamamaktadır.")
        else:
            st.warning("Seçilen tarih aralığında analiz edilecek SCADA verisi bulunamadı.")
        st.stop()

    # Power Curve Sapma Hesaplama Motoru
    pc_mapping = st.session_state.get('pc_mapping', {})
    pc_curves = st.session_state.get('pc_curves', {})
    use_density = st.session_state.get('use_air_density_correction', False)
    meta_all = st.session_state.get('turbine_metadata', {})
    plant_meta = meta_all.get(active_plant, {})
    temp_col_anom = next((c for c in df_filtered.columns if any(k in c.lower() for k in ['ambient temp', 'dış ortam', 'sicaklik', 'temperature']) and not any(ex in c.lower() for ex in ['phase', 'bearing', 'gear', 'gen'])), None)

    from data_processor import calculate_power_curve_anomalies_cached
    df_results = calculate_power_curve_anomalies_cached(
        df_filtered=df_filtered,
        wind_col=wind_col,
        power_col=power_col,
        wind_speed_range=wind_speed_range,
        pc_mapping=pc_mapping,
        pc_curves=pc_curves,
        plant_meta=plant_meta,
        use_density=use_density,
        temp_col=temp_col_anom,
        threshold_pct=threshold_pct
    )
    df_anomalies = df_results[df_results['Is_Anomaly']].sort_values(by='Deviation_Pct', ascending=False)
    # Merkezi işaretli güç eğrisi sapması (grafik + mail tablosu aynı sayı):
    # SADECE üreten dilimler (run ≥ 599 sn VE power > 0): duruş/rölanti
    # dilimleri paydaya girmez. Pozitif = kayıp, negatif = overperformans.
    # Seçim kriterleri (Is_Anomaly, saf eşik) değişmez.
    # Not: hesap motoru önbelleklidir; kopya üzerinde çalışılır.
    df_results = df_results.copy()
    if "Exp_Run_MWh" in df_results.columns and "Act_Run_MWh" in df_results.columns:
        _exp_c = df_results["Exp_Run_MWh"].to_numpy(dtype=float)
        _act_c = df_results["Act_Run_MWh"].to_numpy(dtype=float)
    else:
        # Eski önbellek girdisiyle uyumluluk (30 dk içinde kendiliğinden tazelenir)
        _exp_c = df_results["Gross_Expected_MWh"].to_numpy(dtype=float)
        _act_c = df_results["Actual_MWh"].to_numpy(dtype=float)
    df_results["PC_Deviation_Pct"] = np.where(
        _exp_c > 0, (_exp_c - _act_c) / np.maximum(_exp_c, 1e-9) * 100.0, 0.0
    )
    df_results["Overperf_MWh"] = np.where(
        _exp_c > 0, np.maximum(_act_c - _exp_c, 0.0), 0.0
    )
    analysis_results = df_results.to_dict('records')
    all_turbines = sorted(df_results['Turbine'].tolist()) if not df_results.empty else []

    # Metrik Kartları
    render_section_header("📊 Power Curve Anomali ve Kayıp Ayrıştırma Özeti")
    kpi1, kpi2, kpi3, kpi4 = st.columns(4)

    total_turb_count = len(df_results)
    anomaly_turb_count = len(df_anomalies)
    total_underperf_loss = df_anomalies['Underperf_Loss_MWh'].sum() if not df_anomalies.empty else 0.0
    total_downtime_loss = df_anomalies['Downtime_Loss_MWh'].sum() if not df_anomalies.empty else 0.0
    avg_dev_pct = df_anomalies['Deviation_Pct'].mean() if not df_anomalies.empty else 0.0

    with kpi1:
        render_metric_card("İncelenen Türbin", f"{total_turb_count}", "adet", "blue")
    with kpi2:
        card_color = "red" if anomaly_turb_count > 0 else "green"
        render_metric_card(f"%{threshold_pct:.0f}+ Saf Sapma Gösteren", f"{anomaly_turb_count}", "türbin", card_color)
    with kpi3:
        render_metric_card("Performans Kaybı", f"{total_underperf_loss:,.1f}", "MWh", "orange")
    with kpi4:
        render_metric_card("Anomali Ort. Performans Sapması", f"%{avg_dev_pct:.1f}", "kayıp", "red" if avg_dev_pct > 15 else "orange")

    # Anomali Tablosu
    render_section_header(f"🚨 %{threshold_pct:.0f} ve Üzeri Performans Kaybı Gösteren Türbin Listesi")

    if df_anomalies.empty:
        st.success(f"🎉 Harika! Seçili tarih aralığında ve %{threshold_pct:.0f} eşiğinde teorik eğrisine göre anomali gösteren türbin bulunamadı.")
    else:
        st.warning(f"⚠️ **{len(df_anomalies)} adet** türbinde teorik güç eğrisine göre **%{threshold_pct:.0f}'den fazla performans kaybı (underperformance)** tespit edildi.")
        
        display_df = df_anomalies.copy()
        display_df['Tespit Tarih & Saati'] = display_df['Turbine'].apply(lambda t: get_anomaly_timestamp(active_plant, t, "Power Curve"))
        display_df['Tespit Türü'] = "🤖 Otomatik (SCADA)"
        display_df['Gross_Expected_MWh'] = display_df['Gross_Expected_MWh'].apply(lambda x: f"{x:,.1f}")
        display_df['Actual_MWh'] = display_df['Actual_MWh'].apply(lambda x: f"{x:,.1f}")
        display_df['Downtime_Loss_MWh'] = display_df['Downtime_Loss_MWh'].apply(lambda x: f"{x:,.1f}")
        display_df['Underperf_Loss_MWh'] = display_df['Underperf_Loss_MWh'].apply(lambda x: f"{x:,.1f}")
        display_df['Total_Loss_MWh'] = display_df['Total_Loss_MWh'].apply(lambda x: f"{x:,.1f}")
        display_df['Deviation_Pct'] = display_df['Deviation_Pct'].apply(lambda x: f"%{x:.1f}")
        
        display_df = display_df.rename(columns={
            "Turbine": "Türbin Kodu",
            "PC_No": "Power Curve No",
            "Gross_Expected_MWh": "Brüt Beklenen (MWh)",
            "Actual_MWh": "Gerçekleşen (MWh)",
            "Downtime_Loss_MWh": "Arıza/Duruş Kaybı (MWh)",
            "Underperf_Loss_MWh": "Performans Kaybı (MWh)",
            "Total_Loss_MWh": "Toplam Kayıp (MWh)",
            "Deviation_Pct": "Performans Sapma Oranı (%)",
            "Diagnosis": "Teşhis",
            "Action_Note": "Önerilen Aksiyon"
        })
        
        st.dataframe(
            display_df[["Tespit Tarih & Saati", "Tespit Türü", "Türbin Kodu", "Power Curve No", "Brüt Beklenen (MWh)", "Gerçekleşen (MWh)", "Arıza/Duruş Kaybı (MWh)", "Performans Kaybı (MWh)", "Toplam Kayıp (MWh)", "Performans Sapma Oranı (%)", "Teşhis", "Önerilen Aksiyon"]],
            width="stretch",
            hide_index=True
        )

    # Grafikler
    render_section_header("📈 Anomali Güç Eğrisi ve Sapma Kıyaslama Grafikleri")
    plot_subtab_options = ["🔍 Tekil Türbin Güç Eğrisi Detayı", "📊 Tüm Sahada Sapma Sıralaması"]
    
    # Anomali türbin yoksa varsayılan görünüm otomatik olarak "📊 Tüm Sahada Sapma Sıralaması"na geçer
    curr_anom_state = "empty" if df_anomalies.empty else "has_anomalies"
    if st.session_state.get('_last_pc_anom_presence') != curr_anom_state:
        st.session_state['_last_pc_anom_presence'] = curr_anom_state
        if df_anomalies.empty:
            st.session_state['pc_anom_plot_subtab_nav'] = plot_subtab_options[1]
        else:
            st.session_state['pc_anom_plot_subtab_nav'] = plot_subtab_options[0]

    if 'pc_anom_plot_subtab_nav' not in st.session_state or st.session_state['pc_anom_plot_subtab_nav'] not in plot_subtab_options:
        st.session_state['pc_anom_plot_subtab_nav'] = plot_subtab_options[1] if df_anomalies.empty else plot_subtab_options[0]

    active_plot_subtab = st.radio(
        "Grafik Görünüm Seçimi",
        plot_subtab_options,
        index=plot_subtab_options.index(st.session_state.get('pc_anom_plot_subtab_nav', plot_subtab_options[1] if df_anomalies.empty else plot_subtab_options[0])),
        horizontal=True,
        key="pc_anom_plot_subtab_nav",
        label_visibility="collapsed"
    )
    st.markdown("<div style='margin-bottom: 12px;'></div>", unsafe_allow_html=True)

    anom_turb_list = df_anomalies['Turbine'].tolist() if not df_anomalies.empty else []
    turbines_to_plot = anom_turb_list + [t for t in all_turbines if t not in anom_turb_list] if all_turbines else []

    # Bir önceki çalışmadan devreden bekleyen türbin seçimi varsa widget oluşmadan uygula
    _pending_turb = st.session_state.pop('_pc_anom_plot_turb_pending', None)
    if _pending_turb in turbines_to_plot:
        st.session_state['pc_anom_plot_turb_sel'] = _pending_turb
    # Eğer anomali tespit edilmişse ve mevcut seçim anomali türbinlerinden biri değilse (örn: varsayılan WTG01 kalmışsa), doğrudan ilk anomaliye geç
    elif anom_turb_list:
        if st.session_state.get('pc_anom_plot_turb_sel') not in anom_turb_list:
            st.session_state['pc_anom_plot_turb_sel'] = anom_turb_list[0]
    elif 'pc_anom_plot_turb_sel' not in st.session_state or st.session_state['pc_anom_plot_turb_sel'] not in turbines_to_plot:
        st.session_state['pc_anom_plot_turb_sel'] = turbines_to_plot[0] if turbines_to_plot else ""

    selected_plot_turb = st.session_state.get(
        'pc_anom_plot_turb_sel', 
        (anom_turb_list[0] if anom_turb_list else (turbines_to_plot[0] if turbines_to_plot else ""))
    )

    if active_plot_subtab == plot_subtab_options[0]:
        curr_anom_turb = st.session_state.get('pc_anom_plot_turb_sel', selected_plot_turb)
        curr_anom_idx = turbines_to_plot.index(curr_anom_turb) if curr_anom_turb in turbines_to_plot else 0

        def _step_anom_turb(step: int):
            target_idx = curr_anom_idx + step
            if 0 <= target_idx < len(turbines_to_plot):
                st.session_state['pc_anom_plot_turb_sel'] = turbines_to_plot[target_idx]

        col_an_nav1, col_an_nav2, col_an_nav3 = st.columns([1.2, 4, 1.2])
        with col_an_nav1:
            st.markdown("<div style='margin-top: 28px;'></div>", unsafe_allow_html=True)
            st.button("◀ Önceki", width="stretch", key="btn_anom_prev_turb", disabled=(curr_anom_idx <= 0), on_click=_step_anom_turb, args=(-1,))

        with col_an_nav3:
            st.markdown("<div style='margin-top: 28px;'></div>", unsafe_allow_html=True)
            st.button("Sonraki ▶", width="stretch", key="btn_anom_next_turb", disabled=(curr_anom_idx >= len(turbines_to_plot) - 1), on_click=_step_anom_turb, args=(1,))

        def _fmt_pc_turb_label(t):
            if t in anom_turb_list:
                try:
                    dev_v = df_anomalies[df_anomalies['Turbine'] == t]['Deviation_Pct'].values[0]
                    return f"🚨 {t} (Anomali: -%{dev_v:.1f})"
                except Exception:
                    return f"🚨 {t} (Anomali)"
            return t

        with col_an_nav2:
            selected_plot_turb = st.selectbox(
                f"Grafiğini İncelemek İstediğiniz Türbini Seçiniz ({curr_anom_idx + 1} / {len(turbines_to_plot)}):",
                options=turbines_to_plot,
                format_func=_fmt_pc_turb_label,
                key="pc_anom_plot_turb_sel"
            )
        
        df_turb_plot = df_filtered[df_filtered['Turbine'] == selected_plot_turb].copy()
        df_turb_plot['Wind_Bin'] = np.round(df_turb_plot[wind_col] * 2) / 2
        df_r = df_turb_plot[df_turb_plot[power_col] > 0]
        emp_curve = df_r.groupby('Wind_Bin')[power_col].mean().reset_index()
        # Sunucu tarafı stride alt-örnekleme (istatistik tam veriden, scatter en fazla 2000 nokta).
        _SCAT_MAX_FP = 2000
        if len(df_turb_plot) > _SCAT_MAX_FP:
            _df_scat = df_turb_plot.iloc[:: max(1, len(df_turb_plot) // _SCAT_MAX_FP)].copy()
        else:
            _df_scat = df_turb_plot
        
        fig_single = go.Figure()
        show_scatter = st.session_state.get('show_scatter_plots', False)
        if show_scatter:
            turb_time_series = pd.to_datetime(_df_scat[time_col], errors='coerce').dt.strftime('%d.%m.%Y %H:%M').fillna(_df_scat[time_col].astype(str)) if time_col in _df_scat.columns else _df_scat.index.astype(str)

            # Aktif Power Set Point / Limit Sütununu Tespit Etme
            sp_col = None
            for col in _df_scat.columns:
                cl = str(col).lower().strip()
                if any(k in cl for k in ['activepowerlimit', 'active power limit', 'power limit', 'power_limit', 'active power setpoint', 'power setpoint', 'setpoint', 'set_point']):
                    sp_col = col
                    break

            if sp_col and sp_col in _df_scat.columns:
                sp_series = pd.to_numeric(_df_scat[sp_col], errors='coerce').map(lambda v: f"{v:,.1f} kW" if pd.notna(v) else "-")
            else:
                sp_series = pd.Series(["-"] * len(_df_scat), index=_df_scat.index)

            turb_customdata = np.column_stack((turb_time_series, sp_series)) if not _df_scat.empty else np.empty((0, 2))

            fig_single.add_trace(go.Scattergl(
                x=_df_scat[wind_col], y=_df_scat[power_col],
                mode='markers', name='SCADA Noktaları (10dk)',
                marker=dict(color='rgba(135, 206, 250, 0.3)', size=3),
                customdata=turb_customdata,
                hovertemplate="📅 <b>Tarih/Saat:</b> %{customdata[0]}<br>🌬️ <b>Rüzgar Hızı:</b> %{x:.2f} m/s<br>⚡ <b>Aktif Güç:</b> %{y:,.1f} kW<br>🎯 <b>Aktif Power Set Point:</b> %{customdata[1]}<extra>SCADA</extra>"
            ))
        
        fig_single.add_trace(go.Scatter(
            x=emp_curve['Wind_Bin'], y=emp_curve[power_col],
            mode='lines', name='Gerçekleşen Güç Eğrisi',
            line=dict(color='#F47B20', width=3.5),
            hovertemplate="Rüzgar Hızı: %{x:.2f} m/s<br>Aktif Güç: %{y:.2f} kW<extra>Gerçekleşen</extra>"
        ))
        
        t_pc_no = pc_mapping.get(selected_plot_turb)
        if t_pc_no and t_pc_no in pc_curves:
            d_pc = pc_curves[t_pc_no]
            fig_single.add_trace(go.Scatter(
                x=d_pc[d_pc.columns[0]], y=d_pc[d_pc.columns[1]],
                mode='lines', name=f'Teorik ({t_pc_no})',
                line=dict(color='#22c55e', width=2.5, dash='dash'),
                hovertemplate="Rüzgar Hızı: %{x:.2f} m/s<br>Aktif Güç: %{y:.2f} kW<extra>Teorik</extra>"
            ))
            
            # Tolerans Sınırı (%10 altı)
            fig_single.add_trace(go.Scatter(
                x=d_pc[d_pc.columns[0]], y=d_pc[d_pc.columns[1]] * (1.0 - threshold_pct / 100.0),
                mode='lines', name=f'-%{threshold_pct:.0f} Sapma Sınırı',
                line=dict(color='#ef4444', width=1.5, dash='dot'),
                hovertemplate="Tolerans Alt Sınırı: %{y:.2f} kW<extra></extra>"
            ))
            
        fig_single.update_layout(
            title=f"<b>{selected_plot_turb} — Güç Eğrisi ve Anomali Analizi</b>",
            xaxis=dict(title="Rüzgar Hızı (m/s)", showgrid=True),
            yaxis=dict(title="Aktif Güç (kW)", showgrid=True),
            height=480,
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
        )
        st.plotly_chart(fig_single, width="stretch")

    elif active_plot_subtab == plot_subtab_options[1]:
        if not df_results.empty:
            # İşaretli sapma merkezi kolondan gelir (yukarıda hesaplandı).
            df_bar = df_results.sort_values(by='PC_Deviation_Pct', ascending=False).copy()

            def _pc_color(v):
                if v >= threshold_pct:
                    return '#ef4444'
                if v >= 5:
                    return '#F47B20'
                if v <= -2.0:
                    return '#007BC0'
                return '#22c55e'

            df_bar['Color'] = df_bar['PC_Deviation_Pct'].apply(_pc_color)

            fig_bar = go.Figure(go.Bar(
                x=df_bar['Turbine'],
                y=df_bar['PC_Deviation_Pct'],
                marker_color=df_bar['Color'],
                text=df_bar['PC_Deviation_Pct'].apply(lambda x: f"%{x:+.1f}" if x < 0 else f"%{x:.1f}"),
                textposition='outside',
                customdata=np.stack((
                    df_bar['Gross_Expected_MWh'],
                    df_bar['Actual_MWh'],
                    df_bar['Downtime_Loss_MWh'],
                    df_bar['Underperf_Loss_MWh'],
                    df_bar['Total_Loss_MWh'],
                    df_bar['Overperf_MWh']
                ), axis=-1),
                hovertemplate="<b>%{x}</b><br>Güç Eğrisi Sapması: %{y:.2f}%<br>Brüt Beklenen: %{customdata[0]:,.1f} MWh<br>Gerçekleşen: %{customdata[1]:,.1f} MWh<br>Arıza/Duruş Kaybı: %{customdata[2]:,.1f} MWh<br>Saf Güç Eğrisi Kaybı: %{customdata[3]:,.1f} MWh<br>Toplam Kayıp: %{customdata[4]:,.1f} MWh<br>Fazla Üretim: %{customdata[5]:,.1f} MWh<extra></extra>"
            ))
            
            fig_bar.add_shape(
                type="line",
                x0=-0.5, x1=len(df_bar)-0.5,
                y0=threshold_pct, y1=threshold_pct,
                line=dict(color="#ef4444", width=2, dash="dash")
            )
            
            fig_bar.add_annotation(
                x=len(df_bar)-1, y=threshold_pct + 1,
                text=f"Eşik Değeri (%{threshold_pct:.0f})",
                showarrow=False, font=dict(color="#ef4444", size=11)
            )
            
            fig_bar.update_layout(
                title="<b>Saha Geneli Türbin Güç Eğrisi Sapma Oranları Sıralaması (%)</b><br><span style='font-size:11px;color:#64748b;'>Pozitif = beklentinin altında (kayıp); negatif (mavi) = beklentinin üstünde (overperformans). Yalnızca üreten dilimler (run≥599 sn ve güç&gt;0); duruş/rölanti hariç.</span>",
                xaxis_title="Türbin",
                yaxis_title="Güç Eğrisi Sapması (%)",
                height=500,
                margin=dict(t=90, b=40, l=50, r=40)
            )
            st.plotly_chart(fig_bar, width="stretch")

    # Power Curve E-Posta Bildirim Formu
    st.markdown("<br>", unsafe_allow_html=True)
    with st.container():
        st.markdown("""
<div style='background: linear-gradient(135deg, #0c1e3c, #163a6a); border-radius: 12px; padding: 22px; border-left: 4px solid #F47B20; margin-bottom: 20px;'>
<h4 style='color: #ffffff; margin: 0 0 8px 0;'>✉️ Power Curve Anomali Bildirim Formu</h4>
<p style='color: #94a3b8; font-size: 13px; margin: 0;'>Tespit edilen güç eğrisi anomali raporunu sahanın teknik ekibine iletirken, <strong>Santraller İşletme ve Bölge Müdürlerini</strong> otomatik olarak Bilgi (CC) listesine ekler.</p>
</div>
""", unsafe_allow_html=True)

        col_mail1, col_mail2 = st.columns([3, 2])
        
        with col_mail1:
            selected_sender = st.selectbox(
                "📤 Gönderici (Kimden / From):",
                options=sender_options,
                index=0,
                key="pc_sender_sel"
            )
            
            default_selected_to = [lbl for lbl in plant_recipients if any(k in lbl for k in ["Santral", "Teknisyen", "Şef", "Murat", "Can", "Yakuphan", "Deneme"])]
            selected_recipients = st.multiselect(
                "📬 Kime (To) — Saha Yöneticisi & Teknisyenler:",
                options=list(all_user_options.keys()),
                default=default_selected_to if default_selected_to else list(all_user_options.keys())[:2],
                key="pc_recipients_sel"
            )
            
            default_selected_cc = [lbl for lbl in cc_recipients if any(k in lbl for k in ["Serkan", "Sefa", "Ali Rıza", "Santraller", "Bölge"])]
            selected_cc = st.multiselect(
                "📋 Bilgi (CC) — Santraller İşletme & Bölge Müdürleri (Otomatik):",
                options=list(all_user_options.keys()),
                default=default_selected_cc if default_selected_cc else [lbl for lbl in cc_recipients[:3]],
                key="pc_cc_sel"
            )            
            
            # --- DİNAMİK E-POSTA VE YÖNETİCİ NOTU MOTORU ---
            flagged_turb_names = df_anomalies['Turbine'].tolist() if not df_anomalies.empty else []
            anom_turb_names_str = ", ".join(flagged_turb_names) if flagged_turb_names else "Yok"

            if isinstance(selected_dates, (tuple, list)) and len(selected_dates) >= 2:
                date_str_pc = f"{selected_dates[0].strftime('%d.%m.%Y')} – {selected_dates[1].strftime('%d.%m.%Y')}"
            elif isinstance(selected_dates, (tuple, list)) and len(selected_dates) == 1:
                date_str_pc = f"{selected_dates[0].strftime('%d.%m.%Y')}"
            else:
                date_str_pc = "Seçili Dönem"

            # Eşik Altı Güç Kaybı Yaşayan Türbinlerin Tespiti (% threshold_pct altı ama Underperf_Loss_MWh > 0)
            df_sub_threshold = (
                df_results[(~df_results['Is_Anomaly']) & (df_results['Underperf_Loss_MWh'] > 0)]
                .sort_values(by='Deviation_Pct', ascending=False)
            ) if not df_results.empty else pd.DataFrame()

            sub_turb_count = len(df_sub_threshold)
            tot_sub_loss = df_sub_threshold['Underperf_Loss_MWh'].sum() if not df_sub_threshold.empty else 0.0

            sub_details_list = []
            for r_s in df_sub_threshold.head(6).itertuples():
                sub_details_list.append(f"{r_s.Turbine} (Sapma: %{r_s.Deviation_Pct:.1f}, Kayıp: {r_s.Underperf_Loss_MWh:,.1f} MWh)")
            sub_details_txt = "; ".join(sub_details_list) if sub_details_list else "Yok"

            top_details = []
            for r in df_anomalies.head(5).itertuples():
                top_details.append(f"{r.Turbine} (Sapma: %{r.Deviation_Pct:.1f}, Kayıp: {r.Underperf_Loss_MWh:,.1f} MWh)")
            top_details_txt = "; ".join(top_details) if top_details else "Yok"

            # Görünüm tipine (Tüm Saha Sıralaması vs Tekil Türbin) ve anomali durumuna göre dinamik başlık ve not üretimi
            # OTOMATİK DAVRANIŞ: Eğer anomali türbin yoksa (df_anomalies.empty) veya Tüm Saha Sıralaması seçilmişse, tüm saha formatı kullanılır.
            if active_plot_subtab == plot_subtab_options[1] or df_anomalies.empty:
                # TÜM SAHADA SAPMA SIRALAMASI GÖRÜNÜMÜ
                if anomaly_turb_count > 0:
                    dynamic_pc_subj = f"[TÜM SAHA UYARI] {active_plant} [{date_str_pc}] — Güç Sapma Sıralaması ve Türbin Performans Kayıp Raporu"
                    dynamic_pc_notes = (
                        f"İncelenen dönemde ({date_str_pc}) saha genelinde tüm türbinler için teorik güç eğrisine göre kayıp ayrıştırma analizi gerçekleştirilmiştir.\n\n"
                        f"• Analiz & Tespit Dönemi: {date_str_pc}\n"
                        f"• 🔴 Kritik Eşik Üstü Türbinler (%{threshold_pct:.0f}+): {top_details_txt} (Toplam Saf Kayıp: {total_underperf_loss:,.1f} MWh)\n"
                        f"• ⚠️ Eşik Altı Güç Kaybı Yaşayan Türbinler (%{threshold_pct:.0f} altı — {date_str_pc} arası gerçekleşen kayıplar):\n"
                        f"  {sub_details_txt} (Toplam Eşik Altı Kayıp: {tot_sub_loss:,.1f} MWh)\n\n"
                        f"Not: Belirtilen eşik altı türbinler kritik alarm limitinin altında kalmasına rağmen, {date_str_pc} tarihleri arasında sürekli performans kaybı (underperformance) ürettiklerinden dolayı saha teknik ekipleri tarafından anemometre, pitch açı kalibrasyonu ve yaw hizalama kontrolleri için yakın takibe ve önleyici kontrollere alınmalıdır."
                    )
                else:
                    dynamic_pc_subj = f"[TÜM SAHA BİLGİ] {active_plant} [{date_str_pc}] — Saha Geneli Güç Sapma Sıralaması Raporu (%{threshold_pct:.0f} Eşik Aşımı Yok)"
                    sub_txt_line = f"\n• ⚠️ Eşik Altı Güç Kaybı Olan Türbinler (%{threshold_pct:.0f} altı — {date_str_pc} arası):\n  {sub_details_txt} (Toplam Kayıp: {tot_sub_loss:,.1f} MWh)\n\nBu türbinlerin {date_str_pc} tarih aralığındaki kümülatif kayıplarının artmaması için saha teknik kontrollerinin periyodik bakımlarda gözden geçirilmesi önerilir." if sub_details_list else "\n• Saha genelinde tüm türbinler nominal güç eğrisi bandında yüksek verimlilikle çalışmaktadır."
                    dynamic_pc_notes = (
                        f"İncelenen dönemde ({date_str_pc}) saha genelinde tüm türbinler analiz edilmiş olup belirlenen %{threshold_pct:.0f} kritik eşiğinin üzerinde saf sapma gösteren anomali türbin tespit edilmemiştir.\n\n"
                        f"• Analiz Dönemi: {date_str_pc}\n"
                        f"• Kritik Eşik: %{threshold_pct:.0f}\n"
                        f"• Saha Durumu: Kritik eşik üstünde anomali türbin bulunmamaktadır. Ekli grafikte tüm sahadaki türbinlerin performans sapma dağılımı sunulmuştur."
                        f"{sub_txt_line}"
                    )
            else:
                # TEKİL TÜRBİN GÖRÜNÜMÜ (Yalnızca anomali varsa ve tekil sekme seçiliyse)
                dynamic_pc_subj = f"[OTOMATİK UYARI] {active_plant} [{date_str_pc}] — %{threshold_pct:.0f}+ Güç Eğrisi Sapması: {anom_turb_names_str} ({total_underperf_loss:,.1f} MWh Kayıp)"
                sub_info_single = f"\n• ⚠️ Eşik Altı Güç Kaybı Olan Diğer Türbinler (%{threshold_pct:.0f} altı — {date_str_pc}): {sub_details_txt} (Toplam: {tot_sub_loss:,.1f} MWh)" if sub_details_list else ""
                dynamic_pc_notes = (
                    f"İncelenen dönemde ({date_str_pc}) %{threshold_pct:.0f} eşiğinde toplam {anomaly_turb_count} adet türbinde ({anom_turb_names_str}) teorik güç eğrisine göre performans kaybı (underperformance) tespit edilmiştir.\n\n"
                    f"• Analiz & Tespit Dönemi: {date_str_pc}\n"
                    f"• Toplam Saf Performans Kaybı: {total_underperf_loss:,.1f} MWh ({date_str_pc} tarihleri arasındaki kümülatif kayıp)\n"
                    f"• Ortalama Performans Sapması: %{avg_dev_pct:.1f}\n"
                    f"• Tespit Edilen Türbinler: {top_details_txt}"
                    f"{sub_info_single}\n\n"
                    f"Lütfen saha teknik ekiplerinin ve türbin servis sağlayıcısının ilgili türbinlerde ({anom_turb_names_str}) anemometre, pitch sıfır noktası ve rüzgar takip (yaw) kontrollerini yapmasını rica ederiz."
                )

            # Filtre/anomali/grafik görünümü değiştiğinde widget session state'ini anında dinamik güncelle
            current_pc_sig = f"{active_plant}_{threshold_pct}_{date_str_pc}_{wind_speed_range}_{anomaly_turb_count}_{anom_turb_names_str}_{total_underperf_loss:.1f}_{tot_sub_loss:.1f}_{active_plot_subtab}"
            if st.session_state.get('_last_pc_filter_sig') != current_pc_sig:
                st.session_state['_last_pc_filter_sig'] = current_pc_sig
                st.session_state['pc_subj'] = dynamic_pc_subj
                st.session_state['pc_notes'] = dynamic_pc_notes
                if flagged_turb_names:
                    # Widget bu çalışmada zaten oluştu; doğrudan yazmak yasak.
                    # Değeri bir sonraki çalışmaya devret.
                    st.session_state['_pc_anom_plot_turb_pending'] = flagged_turb_names[0]
                    st.rerun()

            # Filtre/anomali/grafik görünümü değiştiğinde konu ve not yukarıda
            # otomatik yenilenir (imza: _last_pc_filter_sig); manuel buton gerekmez.
            st.caption("✨ Metin ve konu başlığı uygulanan filtre ve tespit edilen anomalilere göre dinamik olarak güncellenir.")

            additional_notes = st.text_area(
                "📝 Mühendis / Yönetici Notu (E-postaya eklenecektir):",
                value=st.session_state.get('pc_notes', dynamic_pc_notes),
                key="pc_notes",
                height=130
            )

            custom_emails = st.text_input("➕ Ek E-Posta Adresleri (Virgülle ayırarak yazabilirsiniz):", placeholder="ornek1@borusan.com, ornek2@enbw.com", key="pc_custom_em")
            
            email_subject = st.text_input(
                "📌 E-Posta Konusu:",
                value=st.session_state.get('pc_subj', dynamic_pc_subj),
                key="pc_subj"
            )

        recipient_email_list = [all_user_options[lbl] for lbl in selected_recipients if lbl in all_user_options]
        if custom_emails:
            for c_em in custom_emails.split(","):
                c_em = c_em.strip()
                if c_em and c_em not in recipient_email_list:
                    recipient_email_list.append(c_em)
                    
        cc_email_list = [all_user_options[lbl] for lbl in selected_cc if lbl in all_user_options]
        sender_display_name = selected_sender.split("—")[0].strip()
        sender_email_address = selected_sender.split("—")[-1].strip() if "—" in selected_sender else current_user_email

        # P2-K11: PNG/base64 grafik üretimi yalnızca önizleme açıkken veya gönderimde çalışır
        # (her filtre/rerun'da otomatik üretim 4 GB sunucuda OOM'a yol açıyordu).
        pc_mail_preview_on = st.toggle(
            "👁️ E-posta önizlemesi ve grafik üretimi",
            value=False,
            key="pc_mail_preview_toggle",
            help="Açıkken anomali grafiği (PNG/base64) üretilir ve önizleme gösterilir. Kapalıyken her filtre değişiminde grafik üretilmez; gönderim sırasında grafik otomatik üretilir.",
        )

        # Power Curve Grafik Üretimi: yalnızca anomali türbin varsa VE önizleme açıksa.
        # Anomali yoksa grafik üretilmez (boş mailde ilk türbinin eğrisi yanıltıcı olur).
        chart_base64 = ""
        from config.data_paths import mail_gecici as _dp_mg_fpc
        chart_img_path = str(_dp_mg_fpc("temp_email_pc_chart.png"))
        from services.fault.attachment_builder import generate_power_curve_chart_images
        from services.fault.mail_builder import build_power_curve_email_html

        target_turb = selected_plot_turb if (selected_plot_turb and selected_plot_turb in all_turbines) else (
            df_anomalies['Turbine'].iloc[0] if not df_anomalies.empty else ""
        )
        chart_section_title = f"📈 {target_turb} — Güç Eğrisi ve Anomali Analiz Grafiği:"
        plot_turbines = [target_turb] if target_turb else []

        has_anomaly_chart = bool(plot_turbines) and not df_anomalies.empty
        if has_anomaly_chart and pc_mail_preview_on:
            chart_img_path, chart_base64 = generate_power_curve_chart_images(
                df_filtered=df_filtered,
                wind_col=wind_col,
                power_col=power_col,
                plot_turbines=plot_turbines,
                pc_mapping=pc_mapping,
                pc_curves=pc_curves,
                threshold_pct=threshold_pct,
                wind_speed_range=wind_speed_range,
                chart_img_path=chart_img_path
            )
            if not chart_base64:
                chart_base64 = ""

        def build_pc_html_email(for_outlook=False, _b64=None):
            return build_power_curve_email_html(
                df_anomalies=df_anomalies,
                df_sub_threshold=df_sub_threshold,
                recipient_emails=recipient_email_list,
                cc_emails=cc_email_list,
                plant_name=active_plant,
                date_str=date_str_pc,
                threshold_pct=threshold_pct,
                chart_base64=(_b64 if _b64 is not None else chart_base64),
                for_outlook=for_outlook,
                tot_loss_mwh=total_underperf_loss,
                tot_sub_loss=tot_sub_loss
            )
        if pc_mail_preview_on:
            html_email_preview = build_pc_html_email(for_outlook=False)
            with col_mail2:
                st.markdown("##### 👁️ E-Posta Önizlemesi (Grafikli)")
                st.components.v1.html(html_email_preview, height=530, scrolling=True)
        else:
            with col_mail2:
                st.caption("👁️ Önizleme kapalı — grafik üretimi için yukarıdaki düğmeyi açın (RAM koruması). Gönderim sırasında grafik otomatik üretilir.")

        st.markdown("<br>", unsafe_allow_html=True)
        send_btn = st.button("📌 Açık Aksiyon Kaydı Oluştur", type="primary", width="stretch", key="pc_send_btn")

        if send_btn:
            with st.spinner("Açık aksiyon kaydı oluşturuluyor..."):
                # P2-K11: önizleme kapalıysa gönderim anında grafik üretilir (akış bozulmaz).
                send_chart_b64 = chart_base64
                if has_anomaly_chart and not send_chart_b64:
                    try:
                        chart_img_path, send_chart_b64 = generate_power_curve_chart_images(
                            df_filtered=df_filtered,
                            wind_col=wind_col,
                            power_col=power_col,
                            plot_turbines=plot_turbines,
                            pc_mapping=pc_mapping,
                            pc_curves=pc_curves,
                            threshold_pct=threshold_pct,
                            wind_speed_range=wind_speed_range,
                            chart_img_path=chart_img_path
                        )
                    except Exception:
                        send_chart_b64 = ""
                    if not send_chart_b64:
                        send_chart_b64 = ""
                html_email_outlook = build_pc_html_email(for_outlook=True, _b64=send_chart_b64)
                pc_turbine_details = []
                if not df_anomalies.empty:
                    for r_a in df_anomalies.itertuples():
                        r_d = r_a._asdict()
                        pc_turbine_details.append({
                            "turbine": str(r_d['Turbine']),
                            "impact_mwh": float(r_d.get('Underperf_Loss_MWh', 0.0)),
                            "deviation_pct": float(r_d.get('Deviation_Pct', 0.0)),
                            "action": str(r_d.get('Action_Note', ''))
                        })

                if not df_sub_threshold.empty and active_plot_subtab == plot_subtab_options[1]:
                    for r_s in df_sub_threshold.head(5).itertuples():
                        r_sd = r_s._asdict()
                        if not any(x['turbine'] == str(r_sd['Turbine']) for x in pc_turbine_details):
                            pc_turbine_details.append({
                                "turbine": str(r_sd['Turbine']),
                                "impact_mwh": float(r_sd.get('Underperf_Loss_MWh', 0.0)),
                                "deviation_pct": float(r_sd.get('Deviation_Pct', 0.0)),
                                "action": "Eşik Altı Güç Kaybı / Yakın Takip"
                            })

                all_reported_turbines = (
                    (df_anomalies['Turbine'].tolist() if not df_anomalies.empty else []) +
                    (df_sub_threshold['Turbine'].head(5).tolist() if not df_sub_threshold.empty and active_plot_subtab == plot_subtab_options[1] else [])
                )
                success, msg = dispatch_outlook_mail(
                    recipient_email_list,
                    cc_email_list,
                    email_subject,
                    html_email_outlook,
                    img_attachment_path=chart_img_path,
                    auto_send=True,
                    action_metadata={
                        "plant": active_plant,
                        "turbines": all_reported_turbines if all_reported_turbines else ["Tüm Saha"],
                        "anomaly_type": "Power Curve / Üretim Sapması",
                        "impact_mwh": float(total_underperf_loss + (tot_sub_loss if active_plot_subtab == plot_subtab_options[1] else 0.0)),
                        "deviation_desc": f"%{threshold_pct:.0f}+ Güç Sapması ({anomaly_turb_count} kritik, {sub_turb_count} izleme türbini - {date_str_pc})",
                        "analysis_period": date_str_pc,
                        "notes": additional_notes,
                        "split_by_turbine": True,
                        "per_turbine_details": pc_turbine_details
                    }
                )
                if success:
                    st.markdown(f"<div style='background:#f0fdf4; border:1px solid #bbf7d0; border-radius:8px; padding:15px; margin:15px 0; font-size:13.5px; color:#166534;'>{msg}</div>", unsafe_allow_html=True)
                    st.balloons()
                else:
                    st.error(f"❌ {msg}")


