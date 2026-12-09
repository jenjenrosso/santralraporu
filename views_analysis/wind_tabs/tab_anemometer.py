"""
Tab 2: Anemometre & FT Sensör Anomali Tespiti (Çapraz Saha Doğrulama)
"""
import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from theme import render_section_header, render_metric_card


ANEMOMETER_VIEW_OPTS = [
    "📊 Filo Hız Sapması (ΔV) Histogram Izgarası",
    "🔍 Tekil Türbin Anemometre & Sensör Analizi",
]


@st.cache_data(ttl=600, max_entries=4, show_spinner=False)
def _sensor_pivot_cached(df_scada, time_col, ws_col):
    """1.1M satırlık yön/rüzgar pivotu önbelleklidir (filtre değişince yenilenir)."""
    pvt = df_scada.pivot_table(index=time_col, columns='Turbine', values=ws_col)
    median_wind_mat = pvt.median(axis=1)
    return pvt, median_wind_mat


def render_anemometer_tab(
    df_scada: pd.DataFrame,
    time_col: str,
    power_col: list,
    wind_speed_col: list,
    dir_col: str
) -> None:
    """Renders Anemometer and FT sensor anomaly detection view (Fleet Grid + Single Turbine)."""
    ws_col = wind_speed_col[0] if wind_speed_col else None
    act_pow_col = power_col[0] if power_col else None

    if not ws_col:
        st.warning("SCADA verisinde rüzgar hızı sütunu bulunamadı.")
        return

    _pending_view = st.session_state.pop("_pending_anem_view_sel", None)
    if _pending_view in ANEMOMETER_VIEW_OPTS:
        st.session_state["_saved_anem_view"] = _pending_view
        st.session_state["anemometer_view_sel"] = _pending_view
    _saved_anem = st.session_state.get("_saved_anem_view")
    if _saved_anem not in ANEMOMETER_VIEW_OPTS:
        _w_anem = st.session_state.get("anemometer_view_sel")
        _saved_anem = _w_anem if _w_anem in ANEMOMETER_VIEW_OPTS else ANEMOMETER_VIEW_OPTS[0]
        st.session_state["_saved_anem_view"] = _saved_anem
    if st.session_state.get("anemometer_view_sel") != _saved_anem:
        st.session_state["anemometer_view_sel"] = _saved_anem

    def _on_anem_view_change():
        _v = st.session_state.get("anemometer_view_sel")
        if _v in ANEMOMETER_VIEW_OPTS:
            st.session_state["_saved_anem_view"] = _v

    _anem_idx = ANEMOMETER_VIEW_OPTS.index(_saved_anem)

    st.markdown("""
    <style>
    div.st-key-anemometer_view_sel label p {
        font-size: 12.5px !important;
        font-weight: 700 !important;
        color: #0F2D59 !important;
    }
    div.st-key-anemometer_view_sel div[data-baseweb="select"] > div {
        background: #ffffff !important;
        border: 2px solid #007BC0 !important;
        border-radius: 10px !important;
        box-shadow: 0 3px 10px rgba(0, 123, 192, 0.14) !important;
        font-weight: 700 !important;
        color: #0f172a !important;
    }
    </style>
    """, unsafe_allow_html=True)

    _c_an_sel, _ = st.columns([3.8, 6.2])
    with _c_an_sel:
        selected_anem_view = st.selectbox(
            "🔎 Anemometre Analizi Seçimi:",
            ANEMOMETER_VIEW_OPTS,
            index=_anem_idx,
            key="anemometer_view_sel",
            on_change=_on_anem_view_change,
        )
    st.session_state["_saved_anem_view"] = selected_anem_view
    st.markdown("<div style='margin-bottom: 8px;'></div>", unsafe_allow_html=True)

    if selected_anem_view == ANEMOMETER_VIEW_OPTS[0]:
        from views_analysis.wind_tabs.tab_anemometer_grid import render_anemometer_hist_grid
        render_anemometer_hist_grid(
            df_scada=df_scada,
            time_col=time_col,
            ws_col=ws_col,
            dir_col=dir_col,
            power_col=act_pow_col,
        )
        return

    st.markdown("""
    <div style='background: #f8fafc; border-left: 4px solid #F47B20; padding: 12px 18px; border-radius: 6px; margin-bottom: 15px; font-size: 13.5px; color: #1e293b;'>
        💡 <strong>Anemometre & FT Ultrasonik Sensör Anomali Analizi:</strong><br>
        Her bir türbinin rüzgar hızı ölçümü, aynı zaman dilimindeki <strong>Santral Medyan Rüzgar Hızı</strong> ile karşılaştırılır. 
        Aşırı yüksek okumalar (<strong>Sahte Cut-Off Riski</strong>) ve aşırı düşük okumalar (<strong>Donma / Kirlilik / Devreye Girememe</strong>) anında tespit edilir.
    </div>
    """, unsafe_allow_html=True)

    # Filtre Kontrolleri (4 Kolonlu Düzen)
    col_flt1, col_flt2, col_flt3, col_flt4 = st.columns([1.2, 1.2, 1.4, 1.2])
    
    with col_flt1:
        all_sensor_turbines = sorted(df_scada['Turbine'].dropna().unique().tolist()) if 'Turbine' in df_scada.columns else []
        _pending_turb = st.session_state.pop("_pending_sel_sens_turb", None)
        if _pending_turb in all_sensor_turbines:
            st.session_state["sel_sens_turb"] = _pending_turb
        elif "sel_sens_turb" in st.session_state and st.session_state["sel_sens_turb"] not in all_sensor_turbines and all_sensor_turbines:
            st.session_state["sel_sens_turb"] = all_sensor_turbines[0]
        selected_sensor_turb = st.selectbox(
            "🔍 İncelenecek Türbin:",
            options=all_sensor_turbines,
            index=all_sensor_turbines.index("WTG18") if "WTG18" in all_sensor_turbines else 0,
            key="sel_sens_turb"
        )
        
    with col_flt2:
        delta_threshold = st.slider(
            "⚡ Sapma Eşik (|ΔV| m/s):",
            min_value=2.0, max_value=8.0, value=4.0, step=0.5,
            help="Türbin rüzgar hızı ile santral medyanı arasındaki fark bu eşiği aşarsa anomali sayılır."
        )
        
    with col_flt3:
        dir_range = st.slider(
            "🧭 Rüzgar Yönü / Sektörü (°):",
            min_value=0, max_value=360, value=(0, 360), step=5,
            help="Belirli bir rüzgar açısındaki (örn: 30°-60° Kuzeydoğu) sensör sapmalarını incelemek için yön aralığı seçin."
        )
        invert_dir = st.toggle(
            "🔄 Seçili Yön Haricini Göster",
            value=False,
            help="Açıldığında belirlediğiniz açı aralığının DIŞINDA kalan tüm rüzgar yönlerini gösterir."
        )
        
    with col_flt4:
        anomaly_filter_type = st.selectbox(
            "Anomali Türü:",
            ["Tümü", "Yüksek Okuma (Over-Reading)", "Düşük Okuma (Under-Reading)"],
            index=0,
            key="sel_anom_type"
        )

    # Seçilen Türbin İçin İnceleme ve Yön Filtresi (Tek-slot önbellekli santral medyanı)
    _fmw_key = (int(len(df_scada)), str(time_col), str(ws_col), str(df_scada[time_col].iloc[0]) if not df_scada.empty else "", str(df_scada[time_col].iloc[-1]) if not df_scada.empty else "")
    _fmw_cached = st.session_state.get("_farm_median_wind_cache")
    if _fmw_cached is not None and _fmw_cached[0] == _fmw_key:
        farm_median_wind = _fmw_cached[1]
    else:
        farm_median_wind = df_scada.groupby(time_col)[ws_col].median().rename('Farm_Median_Wind')
        st.session_state["_farm_median_wind_cache"] = (_fmw_key, farm_median_wind)
    df_st_raw = df_scada[df_scada['Turbine'] == selected_sensor_turb].sort_values(by=time_col).reset_index(drop=True)
    df_st = df_st_raw.merge(farm_median_wind, on=time_col, how='left')
    df_st['Wind_Delta'] = df_st[ws_col] - df_st['Farm_Median_Wind']
    
    dir_badge_text = ""
    if dir_col and dir_col in df_st.columns:
        if invert_dir and dir_range != (0, 360):
            # Haricini Filtrele: Açı aralığı dışındakiler (< min veya > max)
            df_st = df_st[(df_st[dir_col] < dir_range[0]) | (df_st[dir_col] > dir_range[1])].copy()
            dir_badge_text = f"🧭 Yön Filtresi: <b>{dir_range[0]}° — {dir_range[1]}° DIŞINDAKİLER</b> ({len(df_st):,} kayıt)"
        elif not invert_dir and dir_range != (0, 360):
            # Dahil Et: Açı aralığı içindekiler (>= min ve <= max)
            df_st = df_st[(df_st[dir_col] >= dir_range[0]) & (df_st[dir_col] <= dir_range[1])].copy()
            dir_badge_text = f"🧭 Yön Filtresi: <b>{dir_range[0]}° — {dir_range[1]}°</b> ({len(df_st):,} kayıt)"
        
    if df_st.empty:
        msg_dir = f"{dir_range[0]}° — {dir_range[1]}° DIŞINDA" if invert_dir else f"{dir_range[0]}° — {dir_range[1]}° aralığında"
        st.warning(f"Seçilen yön kriterinde ({msg_dir}) veri kaydı bulunamadı. Lütfen yön ayarını değiştiriniz.")
        return
    
    # Anomali maskeleri
    high_mask = df_st['Wind_Delta'] >= delta_threshold
    low_mask = df_st['Wind_Delta'] <= -delta_threshold
    
    # Sahte Cut-off riski: Türbin >= 24 m/s okurken santral medyanı < 18 m/s ve Güç <= 100 kW
    if act_pow_col and act_pow_col in df_st.columns:
        false_cutoff_mask = (df_st[ws_col] >= 24.0) & (df_st['Farm_Median_Wind'] < 18.0) & (df_st[act_pow_col] <= 100.0)
    else:
        false_cutoff_mask = (df_st[ws_col] >= 24.0) & (df_st['Farm_Median_Wind'] < 18.0)
        
    total_high_spikes = int(high_mask.sum())
    total_low_spikes = int(low_mask.sum())
    total_false_cutoffs = int(false_cutoff_mask.sum())
    
    # Pearson Korelasyon R^2
    corr = df_st[[ws_col, 'Farm_Median_Wind']].dropna().corr().iloc[0, 1]
    r_squared = (corr ** 2) if not pd.isna(corr) else 0.0
    
    # Üst KPI Kartları
    k_s1, k_s2, k_s3, k_s4 = st.columns(4)
    with k_s1:
        render_metric_card("Korelasyon (R²)", f"{r_squared:.3f}", "R²", "green" if r_squared >= 0.85 else ("orange" if r_squared >= 0.70 else "red"))
    with k_s2:
        render_metric_card("Yüksek Okuma (+ΔV)", f"{total_high_spikes:,}", "adet", "red" if total_high_spikes > 10 else "blue")
    with k_s3:
        render_metric_card("Düşük Okuma (-ΔV)", f"{total_low_spikes:,}", "adet", "orange" if total_low_spikes > 10 else "blue")
    with k_s4:
        render_metric_card("Sahte Cut-off Duruşu", f"{total_false_cutoffs:,}", "olay", "red" if total_false_cutoffs > 0 else "green")

    # Yön Metni Sütunu (Vektörel — satır satır .apply() yerine)
    if dir_col and dir_col in df_st.columns:
        _c16 = np.array([
            'K (0°)', 'KKY (22.5°)', 'KD (45°)', 'DKD (67.5°)',
            'D (90°)', 'DGD (112.5°)', 'GD (135°)', 'GGD (157.5°)',
            'G (180°)', 'GGB (202.5°)', 'GB (225°)', 'BGB (247.5°)',
            'B (270°)', 'BNB (292.5°)', 'KB (315°)', 'KNB (337.5°)',
        ])
        _d_num = pd.to_numeric(df_st[dir_col], errors='coerce').to_numpy(dtype=float)
        _valid_d = ~np.isnan(_d_num)
        _labels = np.full(len(_d_num), "—", dtype=object)
        if _valid_d.any():
            _dv = _d_num[_valid_d] % 360.0
            _idx = (np.floor((_dv + 11.25) / 22.5).astype(int) % 16)
            _labels[_valid_d] = [f"{v:.1f}° ({s})" for v, s in zip(_dv, _c16[_idx])]
        df_st['Dir_Label'] = _labels
        df_st['Dir_Val'] = _d_num
    else:
        df_st['Dir_Label'] = "—"
        df_st['Dir_Val'] = 0.0

    pow_vals = df_st[act_pow_col].values if (act_pow_col and act_pow_col in df_st.columns) else np.zeros(len(df_st))
    df_st['Power_Disp'] = pow_vals

    # Sunucu tarafı stride: çizgi serileri en fazla 2000 nokta (anomali
    # işaretçileri ve istatistikler tam veriden hesaplanmaya devam eder).
    _TS_MAX = 2000
    if len(df_st) > _TS_MAX:
        _df_line = df_st.iloc[:: max(1, len(df_st) // _TS_MAX)].copy()
    else:
        _df_line = df_st

    # -------------------------------------------------------------
    # GRAFİK 1: ZAMAN SERİSİ KARŞILAŞTIRMASI & ANOMALİ VURGULARI
    # -------------------------------------------------------------
    st.markdown("<br>", unsafe_allow_html=True)
    dir_badge = f" · {dir_badge_text}" if dir_badge_text else ""
    render_section_header(f"📈 {selected_sensor_turb} — Rüzgar Sensörü Zaman Serisi ve Sapma Analizi{dir_badge}")
    
    fig_ts = go.Figure()
    
    # Santral Medyanı (Gri Kesikli Çizgi - WebGL Hızlandırmalı)
    fig_ts.add_trace(go.Scattergl(
        x=_df_line[time_col], y=_df_line['Farm_Median_Wind'],
        mode='lines', name='Santral Medyan Rüzgarı',
        connectgaps=False,
        line=dict(color='#94a3b8', width=1.5, dash='dot'),
        customdata=np.stack((_df_line[ws_col], _df_line['Wind_Delta'], _df_line['Dir_Label']), axis=-1),
        hovertemplate="<b>📅 %{x}</b><br>📊 Santral Medyanı: <b>%{y:.2f} m/s</b><br>🌬️ Türbin Hızı: <b>%{customdata[0]:.2f} m/s</b><br>🧭 Rüzgar Yönü: <b>%{customdata[2]}</b><extra>Santral Medyan</extra>"
    ))

    # Türbin Rüzgarı (Mavi Çizgi - WebGL Hızlandırmalı)
    fig_ts.add_trace(go.Scattergl(
        x=_df_line[time_col], y=_df_line[ws_col],
        mode='lines', name=f'{selected_sensor_turb} Anemometre',
        connectgaps=False,
        line=dict(color='#007BC0', width=2),
        customdata=np.stack((_df_line['Farm_Median_Wind'], _df_line['Wind_Delta'], _df_line['Dir_Label'], _df_line['Power_Disp']), axis=-1),
        hovertemplate=f"<b>📅 %{{x}}</b><br>🌬️ <b>{selected_sensor_turb} Hızı: %{{y:.2f}} m/s</b><br>📊 Santral Medyanı: <b>%{{customdata[0]:.2f}} m/s</b><br>⚡ Fark (ΔV): <b>%{{customdata[1]:+.2f}} m/s</b><br>🧭 Rüzgar Yönü: <b>%{{customdata[2]}}</b><br>⚡ Aktif Güç: <b>%{{customdata[3]:,.0f}} kW</b><extra>{selected_sensor_turb}</extra>"
    ))
    
    # Yüksek Okuma Noktaları (Kırmızı Üçgenler - WebGL)
    _show_high = anomaly_filter_type in ("Tümü", "Yüksek Okuma (Over-Reading)")
    _show_low = anomaly_filter_type in ("Tümü", "Düşük Okuma (Under-Reading)")
    if total_high_spikes > 0 and _show_high:
        df_high = df_st[high_mask]
        fig_ts.add_trace(go.Scattergl(
            x=df_high[time_col], y=df_high[ws_col],
            mode='markers', name=f'Yüksek Okuma (+ΔV ≥ {delta_threshold} m/s)',
            marker=dict(color='#dc2626', size=7, symbol='triangle-up'),
            customdata=np.stack((df_high['Farm_Median_Wind'], df_high['Wind_Delta'], df_high['Dir_Label'], df_high['Power_Disp']), axis=-1),
            hovertemplate="<b>🔴 YÜKSEK OKUMA ANOMALİSİ</b><br>📅 Tarih: %{x}<br>🌬️ Türbin Hızı: <b>%{y:.2f} m/s</b><br>📊 Santral Medyanı: <b>%{customdata[0]:.2f} m/s</b><br>⚡ Sapma (ΔV): <b>%{customdata[1]:+.2f} m/s</b><br>🧭 Rüzgar Yönü: <b>%{customdata[2]}</b><br>⚡ Aktif Güç: <b>%{customdata[3]:,.0f} kW</b><extra>Yüksek Okuma</extra>"
        ))
        
    # Düşük Okuma Noktaları (Turuncu Ters Üçgenler - WebGL)
    if total_low_spikes > 0 and _show_low:
        df_low = df_st[low_mask]
        fig_ts.add_trace(go.Scattergl(
            x=df_low[time_col], y=df_low[ws_col],
            mode='markers', name=f'Düşük Okuma (-ΔV ≤ -{delta_threshold} m/s)',
            marker=dict(color='#f97316', size=7, symbol='triangle-down'),
            customdata=np.stack((df_low['Farm_Median_Wind'], df_low['Wind_Delta'], df_low['Dir_Label'], df_low['Power_Disp']), axis=-1),
            hovertemplate="<b>🟠 DÜŞÜK OKUMA ANOMALİSİ</b><br>📅 Tarih: %{x}<br>🌬️ Türbin Hızı: <b>%{y:.2f} m/s</b><br>📊 Santral Medyanı: <b>%{customdata[0]:.2f} m/s</b><br>⚡ Sapma (ΔV): <b>%{customdata[1]:+.2f} m/s</b><br>🧭 Rüzgar Yönü: <b>%{customdata[2]}</b><br>⚡ Aktif Güç: <b>%{customdata[3]:,.0f} kW</b><extra>Düşük Okuma</extra>"
        ))
        
    fig_ts.update_layout(
        title=f"<b>{selected_sensor_turb} Rüzgar Sensörü vs Santral Medyanı Zaman Serisi</b>",
        xaxis_title="Zaman",
        yaxis_title="Rüzgar Hızı (m/s)",
        height=430,
        margin=dict(t=50, b=30, l=40, r=20),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
    )
    st.plotly_chart(fig_ts, width="stretch")

    # -------------------------------------------------------------
    # GRAFİK 2 & 3: ÇAPRAZ KORELASYON VE HIZ FARKI DAĞILIMI
    # -------------------------------------------------------------
    col_g1, col_g2 = st.columns(2)
    
    with col_g1:
        show_scatter = st.session_state.get('show_scatter_plots', False)
        max_v = max(df_st[ws_col].max(), df_st['Farm_Median_Wind'].max(), 25.0)
        fig_scat = go.Figure()

        if show_scatter:
            # Scatter: Türbin vs Santral Medyanı
            if len(df_st) > 3000:
                df_scat_view = df_st.sample(3000, random_state=42)
            else:
                df_scat_view = df_st

            st_time_series = pd.to_datetime(df_scat_view[time_col], errors='coerce').dt.strftime('%d.%m.%Y %H:%M').fillna(df_scat_view[time_col].astype(str)) if time_col in df_scat_view.columns else df_scat_view.index.astype(str)
            fig_scat.add_trace(go.Scattergl(
                x=df_scat_view['Farm_Median_Wind'], y=df_scat_view[ws_col],
                mode='markers', name=f'Ölçüm Noktaları ({len(df_scat_view)} Nokta)',
                marker=dict(color='#0284c7', size=4, opacity=0.45),
                customdata=np.stack((df_scat_view['Wind_Delta'], df_scat_view['Dir_Label'], st_time_series), axis=-1),
                hovertemplate="📅 <b>Tarih/Saat:</b> %{customdata[2]}<br>📊 <b>Santral Medyan:</b> %{x:.2f} m/s<br>🌬️ <b>Türbin:</b> %{y:.2f} m/s<br>⚡ <b>Fark (ΔV):</b> %{customdata[0]:+.2f} m/s<br>🧭 <b>Rüzgar Yönü:</b> %{customdata[1]}<extra>Ölçüm</extra>"
            ))
        else:
            # Hızlı & Hafif Mod: Binned Medyan Trend Çizgisi
            df_st['farm_bin'] = pd.cut(df_st['Farm_Median_Wind'], bins=np.arange(0, 26, 1.0))
            b_trend = df_st.groupby('farm_bin', observed=False).agg({
                'Farm_Median_Wind': 'mean',
                ws_col: 'median'
            }).dropna()
            if not b_trend.empty:
                fig_scat.add_trace(go.Scatter(
                    x=b_trend['Farm_Median_Wind'], y=b_trend[ws_col],
                    mode='lines+markers', name=f'{selected_sensor_turb} Medyan Eğilim (1 m/s Bin)',
                    line=dict(color='#0284c7', width=3),
                    marker=dict(size=6, color='#0369a1'),
                    hovertemplate="Santral Medyanı: %{x:.1f} m/s<br>Türbin Medyanı: <b>%{y:.2f} m/s</b><extra></extra>"
                ))

        # 45 Derece İdeal Çizgi
        fig_scat.add_trace(go.Scatter(
            x=[0, max_v], y=[0, max_v],
            mode='lines', name='İdeal Eşleşme (y = x)',
            line=dict(color='#dc2626', dash='dash', width=2)
        ))
        # +Threshold ve -Threshold Güvenlik Bantları
        fig_scat.add_trace(go.Scatter(
            x=[0, max_v], y=[delta_threshold, max_v + delta_threshold],
            mode='lines', name=f'+{delta_threshold} m/s Eşik',
            line=dict(color='#fca5a5', dash='dot', width=1)
        ))
        fig_scat.add_trace(go.Scatter(
            x=[0, max_v], y=[-delta_threshold, max_v - delta_threshold],
            mode='lines', name=f'-{delta_threshold} m/s Eşik',
            line=dict(color='#fdba74', dash='dot', width=1)
        ))
        
        scat_mode_note = "Scatter Açık" if show_scatter else "RAM Tasarrufu: Trend Çizgisi (Noktalar için sol menüdeki toggle'ı açın)"
        fig_scat.update_layout(
            title=f"<b>{selected_sensor_turb} Çapraz Korelasyon (R² = {r_squared:.3f})</b><br><span style='font-size:0.75rem;color:#64748b;'>{scat_mode_note}</span>",
            xaxis_title="Santral Medyan Rüzgar Hızı (m/s)",
            yaxis_title=f"{selected_sensor_turb} Rüzgar Hızı (m/s)",
            height=380,
            margin=dict(t=55, b=30, l=40, r=20),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
        )
        st.plotly_chart(fig_scat, width="stretch")

    with col_g2:
        # Hata Dağılımı Histogramı (Delta V Dağılımı)
        fig_hist = go.Figure()
        fig_hist.add_trace(go.Histogram(
            x=df_st['Wind_Delta'],
            nbinsx=50,
            marker_color='#0d9488',
            hovertemplate="Sapma Aralığı: %{x:.2f} m/s<br>Frekans: %{y:,} kayıt<extra></extra>"
        ))
        fig_hist.add_vline(x=delta_threshold, line_dash="dash", line_color="#dc2626", annotation_text=f"+{delta_threshold} m/s")
        fig_hist.add_vline(x=-delta_threshold, line_dash="dash", line_color="#f97316", annotation_text=f"-{delta_threshold} m/s")
        fig_hist.add_vline(x=0, line_dash="solid", line_color="#1e293b")
        fig_hist.update_layout(
            title=f"<b>{selected_sensor_turb} Hız Sapması (ΔV) Histogram Dağılımı</b>",
            xaxis_title="Hız Farkı: Türbin - Santral Medyanı (m/s)",
            yaxis_title="Kayıt Sayısı (Frekans)",
            height=380,
            margin=dict(t=50, b=30, l=40, r=20)
        )
        st.plotly_chart(fig_hist, width="stretch")

    # -------------------------------------------------------------
    # TÜM SANTRAL SENSÖR SAĞLIK MATRİSİ VE SKOR TABLOSU
    # -------------------------------------------------------------
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("📋 Santral Geneli Anemometre / FT Sensör Sağlık Matrisi")
    
    sensor_stats = []
    try:
        # Vektörel Hızlı Matris: 1.1M satırı döngüye sokmak yerine sütun matrisi üzerinden hesaplanır.
        pvt, median_wind_mat = _sensor_pivot_cached(df_scada, time_col, ws_col)
        deltas = pvt.sub(median_wind_mat, axis=0)

        mean_w = pvt.mean()
        max_w = pvt.max()
        mean_delta = deltas.mean()
        std_delta = deltas.std()
        high_spikes = (deltas >= delta_threshold).sum()
        low_spikes = (deltas <= -delta_threshold).sum()
        corrs = (pvt.corrwith(median_wind_mat) ** 2).fillna(0.0)

        for t_code in pvt.columns:
            n_high = int(high_spikes[t_code])
            n_low = int(low_spikes[t_code])
            r2_val = float(corrs[t_code])

            # Teşhis
            if n_high >= 100 or r2_val < 0.75:
                diagnosis = "🔴 Yüksek Okuma / Sahte Cut-Off Riski"
            elif n_low >= 100:
                diagnosis = "🟠 Düşük Okuma / Donma / Kirlilik Riski"
            elif n_high >= 20 or n_low >= 20 or r2_val < 0.85:
                diagnosis = "🟡 Şüpheli / Kalibrasyon Gerekli"
            else:
                diagnosis = "🟢 Sağlıklı Sensör"

            sensor_stats.append({
                "Turbine": t_code,
                "Mean_Wind": float(mean_w[t_code]),
                "Max_Wind": float(max_w[t_code]),
                "Mean_Delta": float(mean_delta[t_code]),
                "Std_Delta": float(std_delta[t_code]),
                "High_Spikes": n_high,
                "Low_Spikes": n_low,
                "R_Squared": r2_val,
                "Diagnosis": diagnosis
            })
    except Exception as _ex_mat:
        sensor_stats = []

    df_sensor_table = pd.DataFrame(sensor_stats).sort_values(by=['High_Spikes', 'Low_Spikes'], ascending=False).reset_index(drop=True)
    df_sensor_table.columns = [
        'Türbin', 'Ort. Hız (m/s)', 'Maks. Hız (m/s)', 'Ort. Sapma (ΔV)',
        'Sapma Standart Sapması', f'Yüksek Okuma (≥+{delta_threshold} m/s)',
        f'Düşük Okuma (≤-{delta_threshold} m/s)', 'Korelasyon (R²)', 'Sensör Teşhisi'
    ]
    
    st.dataframe(
        df_sensor_table.style.format({
            'Ort. Hız (m/s)': "{:.2f}",
            'Maks. Hız (m/s)': "{:.2f}",
            'Ort. Sapma (ΔV)': "{:+.2f} m/s",
            'Sapma Standart Sapması': "{:.2f}",
            f'Yüksek Okuma (≥+{delta_threshold} m/s)': "{:,} adet",
            f'Düşük Okuma (≤-{delta_threshold} m/s)': "{:,} adet",
            'Korelasyon (R²)': "{:.3f}"
        }).set_properties(**{'border': '1px solid #e2e8f0'}),
        width="stretch",
        hide_index=True
    )

    # Sayfa sonu release_os_memory() menü/sekme geçişlerinde page-fault gecikmesine
    # yol açtığı için kaldırıldı.
