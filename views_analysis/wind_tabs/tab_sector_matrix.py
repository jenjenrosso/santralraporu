"""
Tab 3: Sektörel Sapma Matrisi (Yön & Hız Isı Haritası)
"""
import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from theme import render_section_header


def render_sector_matrix_tab(
    df_scada: pd.DataFrame,
    time_col: str,
    power_col: list,
    wind_speed_col: list,
    dir_col: str
) -> None:
    """Renders Sectoral and Wind Speed Deviation Heatmap Matrix."""
    st.markdown("""
    <div style='background: #f8fafc; border-left: 4px solid #007BC0; padding: 12px 18px; border-radius: 6px; margin-bottom: 15px; font-size: 13.5px; color: #1e293b;'>
        🧭 <strong>Sektörel ve Hız Bazlı Sapma Matrisi (2D Heatmap):</strong><br>
        Seçilen türbinin <strong>16 rüzgar yönü sektöründe</strong> ve <strong>farklı rüzgar hızı aralıklarında</strong> santral ortalamasına/medyanına göre ne kadar 
        <strong>üstünde (+ Pozitif / Kırmızı)</strong> veya <strong>altında (- Negatif / Mavi)</strong> seyrettiğini iki boyutlu ısı haritası ve polar profille analiz edin.
    </div>
    """, unsafe_allow_html=True)
    
    ws_col = wind_speed_col[0] if wind_speed_col else None
    act_pow_col = power_col[0] if power_col else None
    
    if not ws_col:
        st.warning("SCADA verisinde rüzgar hızı sütunu bulunamadı.")
        return

    # Santral Medyanlarını Zaman Damgası Bazında Hesapla
    farm_med_wind = df_scada.groupby(time_col)[ws_col].median().rename('Farm_Med_Wind')
    df_sec_all = df_scada.merge(farm_med_wind, on=time_col, how='left')
    df_sec_all['Wind_Delta'] = df_sec_all[ws_col] - df_sec_all['Farm_Med_Wind']
    
    if act_pow_col and act_pow_col in df_scada.columns:
        farm_med_pow = df_scada.groupby(time_col)[act_pow_col].median().rename('Farm_Med_Power')
        df_sec_all = df_sec_all.merge(farm_med_pow, on=time_col, how='left')
        df_sec_all['Power_Delta_kW'] = df_sec_all[act_pow_col] - df_sec_all['Farm_Med_Power']
        # Yüzdesel Güç Sapması
        df_sec_all['Power_Delta_Pct'] = np.where(df_sec_all['Farm_Med_Power'] > 50, (df_sec_all['Power_Delta_kW'] / df_sec_all['Farm_Med_Power']) * 100.0, 0.0)
    else:
        df_sec_all['Power_Delta_kW'] = 0.0
        df_sec_all['Power_Delta_Pct'] = 0.0
        
    # 16 Pusula Sektörü Listesi
    sectors_16_names = [
        'K (0°)', 'KKY (22.5°)', 'KD (45°)', 'DKD (67.5°)', 
        'D (90°)', 'DGD (112.5°)', 'GD (135°)', 'GGD (157.5°)', 
        'G (180°)', 'GGB (202.5°)', 'GB (225°)', 'BGB (247.5°)', 
        'B (270°)', 'BNB (292.5°)', 'KB (315°)', 'KNB (337.5°)'
    ]
    
    def assign_sector_name(deg):
        if pd.isna(deg): return '—'
        idx = int(np.floor((float(deg) % 360 + 11.25) / 22.5)) % 16
        return sectors_16_names[idx]
        
    if dir_col and dir_col in df_sec_all.columns:
        df_sec_all['Sector_Name'] = df_sec_all[dir_col].apply(assign_sector_name)
    else:
        df_sec_all['Sector_Name'] = 'Genel'

    # Kontroller (3 Kolon)
    c_m1, c_m2, c_m3 = st.columns([1.5, 1.5, 1.5])
    
    with c_m1:
        all_matrix_turbines = sorted(df_sec_all['Turbine'].unique().tolist()) if 'Turbine' in df_sec_all.columns else []
        selected_mat_turb = st.selectbox(
            "🔍 İncelenecek Türbin:",
            options=all_matrix_turbines,
            index=all_matrix_turbines.index("WTG18") if "WTG18" in all_matrix_turbines else 0,
            key="sel_mat_turb"
        )
        
    with c_m2:
        matrix_metric = st.selectbox(
            "📊 Analiz Edilecek Metrik:",
            [
                "Rüzgar Hızı Sapması (ΔV m/s)", 
                "Aktif Güç Sapması (ΔP kW)", 
                "Aktif Güç Sapma Oranı (ΔP %)"
            ] if act_pow_col else ["Rüzgar Hızı Sapması (ΔV m/s)"],
            index=0,
            key="sel_mat_metric"
        )
        
    with c_m3:
        bin_option = st.selectbox(
            "⚡ Rüzgar Hızı Aralıkları:",
            [
                "3 m/s Standart Aralıklar (0-4, 4-7, 7-10, 10-13, 13-16, 16-20, 20+)",
                "2 m/s Hassas Aralıklar (0-3, 3-5, 5-7, 7-9, 9-11, 11-13, 13-15, 15-18, 18+)"
            ],
            index=0,
            key="sel_mat_bins"
        )

    # Hız Aralıklarını Tanımla
    if "3 m/s" in bin_option:
        speed_bins = [0, 4, 7, 10, 13, 16, 20, 40]
        speed_labels = ['0-4 m/s', '4-7 m/s', '7-10 m/s', '10-13 m/s', '13-16 m/s', '16-20 m/s', '20+ m/s']
    else:
        speed_bins = [0, 3, 5, 7, 9, 11, 13, 15, 18, 40]
        speed_labels = ['0-3 m/s', '3-5 m/s', '5-7 m/s', '7-9 m/s', '9-11 m/s', '11-13 m/s', '13-15 m/s', '15-18 m/s', '18+ m/s']
        
    df_sec_all['Speed_Bin'] = pd.cut(df_sec_all['Farm_Med_Wind'], bins=speed_bins, labels=speed_labels, right=False)

    # Seçilen Türbin İçin Veri
    df_mt = df_sec_all[df_sec_all['Turbine'] == selected_mat_turb].copy()
    
    # Metrik Seçimine Göre Sütun Belirle
    if "Hızı Sapması" in matrix_metric:
        target_metric_col = 'Wind_Delta'
        metric_unit = 'm/s'
        color_label = 'Ortalama Hız Farkı (ΔV m/s)'
    elif "Oranı" in matrix_metric:
        target_metric_col = 'Power_Delta_Pct'
        metric_unit = '%'
        color_label = 'Ortalama Güç Sapma Oranı (%)'
    else:
        target_metric_col = 'Power_Delta_kW'
        metric_unit = 'kW'
        color_label = 'Ortalama Güç Farkı (ΔP kW)'

    # 2D Pivot Matrisi Oluştur (Y: Hız Aralığı, X: 16 Sektör)
    pivot_val = df_mt.pivot_table(index='Speed_Bin', columns='Sector_Name', values=target_metric_col, aggfunc='mean', observed=False)
    pivot_count = df_mt.pivot_table(index='Speed_Bin', columns='Sector_Name', values=ws_col, aggfunc='count', observed=False).fillna(0)
    
    # Eksik sektörleri ve hız aralıklarını sıraya diz
    pivot_val = pivot_val.reindex(index=speed_labels, columns=sectors_16_names)
    pivot_count = pivot_count.reindex(index=speed_labels, columns=sectors_16_names).fillna(0)
    
    # Isı Haritası Metin Matrisi ve Özel Hover
    text_matrix = []
    custom_matrix = []
    
    for s_bin in speed_labels:
        row_text = []
        row_custom = []
        for sec_n in sectors_16_names:
            v = pivot_val.loc[s_bin, sec_n]
            cnt = int(pivot_count.loc[s_bin, sec_n])
            if pd.isna(v) or cnt == 0:
                row_text.append("—")
                row_custom.append([0.0, 0, sec_n, s_bin])
            else:
                if metric_unit == 'm/s':
                    row_text.append(f"{v:+.2f}")
                elif metric_unit == '%':
                    row_text.append(f"{v:+.1f}%")
                else:
                    row_text.append(f"{v:+,.0f}")
                row_custom.append([v, cnt, sec_n, s_bin])
        text_matrix.append(row_text)
        custom_matrix.append(row_custom)
        
    custom_arr = np.array(custom_matrix, dtype=object)

    # Maksimum mutlak sapma (renk skalasını simetrik yapmak için)
    valid_vals = pivot_val.values[~np.isnan(pivot_val.values)]
    max_abs_val = float(np.percentile(np.abs(valid_vals), 95)) if len(valid_vals) > 0 else 3.0
    if max_abs_val == 0: max_abs_val = 1.0

    # -------------------------------------------------------------
    # GRAFİK 1: 2D ISI HARİTASI (HEATMAP MATRİSİ)
    # -------------------------------------------------------------
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header(f"🗺️ {selected_mat_turb} — Yön & Rüzgar Hızı Sapma Isı Haritası ({metric_unit})")
    st.caption("🔴 **Kırmızı Hücreler:** Türbinin santral ortalamasından **daha yüksek** seyrettiği (Over-reading / Yüksek Üretim) alanlar. 🔵 **Mavi Hücreler:** Santral ortalamasının **altında** seyrettiği (Under-reading / Wake Kaybı) alanlar.")

    fig_heat = go.Figure(data=go.Heatmap(
        z=pivot_val.values,
        x=sectors_16_names,
        y=speed_labels,
        text=text_matrix,
        texttemplate="%{text}",
        textfont=dict(size=11, color='#0f172a', family='Arial Black'),
        colorscale='RdBu_r',
        zmid=0,
        zmin=-max_abs_val,
        zmax=max_abs_val,
        colorbar=dict(
            title=dict(text=color_label, side='right'),
            thickness=18,
            len=0.95
        ),
        customdata=custom_arr,
        hovertemplate="<b>🧭 Sektör: %{customdata[2]}</b><br>⚡ Rüzgar Hızı Aralığı: <b>%{customdata[3]}</b><br>📊 Ortalama Sapma: <b>%{customdata[0]:+.2f} " + metric_unit + "</b><br>📋 Ölçüm Sayısı: <b>%{customdata[1]:,} kayıt</b><extra>" + selected_mat_turb + "</extra>"
    ))

    fig_heat.update_layout(
        title=f"<b>{selected_mat_turb} — Sektörel Sapma Matrisi ({color_label})</b>",
        xaxis_title="Rüzgar Yönü Sektörü (°)",
        yaxis_title="Santral Rüzgar Hızı Aralığı",
        height=460,
        margin=dict(t=50, b=40, l=60, r=40),
        xaxis=dict(tickangle=-35)
    )
    st.plotly_chart(fig_heat, width="stretch")

    # -------------------------------------------------------------
    # GRAFİK 2 & 3: POLAR SAPMA PROFİLİ VE EN ÇOK SAPAN SEKTÖRLER
    # -------------------------------------------------------------
    col_m_sub1, col_m_sub2 = st.columns([1.3, 1.7])
    
    with col_m_sub1:
        # Polar Bar: Sektör Bazında Ortalama Sapma
        sec_agg = df_mt.groupby('Sector_Name')[target_metric_col].mean().reindex(sectors_16_names).fillna(0)
        sec_angles_16 = np.linspace(0, 337.5, 16)
        
        polar_colors = ['#dc2626' if v >= 0 else '#0284c7' for v in sec_agg.values]
        
        fig_pol = go.Figure()
        fig_pol.add_trace(go.Barpolar(
            r=np.abs(sec_agg.values),
            theta=sec_angles_16,
            width=20,
            marker_color=polar_colors,
            opacity=0.85,
            customdata=np.stack((sec_agg.values, sectors_16_names), axis=-1),
            hovertemplate="<b>🧭 %{customdata[1]}</b><br>Net Sapma: <b>%{customdata[0]:+.2f} " + metric_unit + "</b><extra></extra>"
        ))
        fig_pol.update_layout(
            title=dict(text=f"<b>{selected_mat_turb} Polar Sapma Dağılımı ({metric_unit})</b>", font=dict(size=13.5)),
            polar=dict(
                radialaxis=dict(showticklabels=True, ticks='', angle=45, tickfont=dict(size=8)),
                angularaxis=dict(direction="clockwise", period=360, tickfont=dict(size=9.5))
            ),
            margin=dict(l=20, r=20, t=40, b=30),
            height=350,
            showlegend=False
        )
        st.plotly_chart(fig_pol, width="stretch")

    with col_m_sub2:
        # Sektörel Sıralama Tablosu
        st.markdown(f"#### 📋 {selected_mat_turb} — Sektörel Sapma Özeti")
        
        if target_metric_col == 'Wind_Delta':
            sec_summary = df_mt.groupby('Sector_Name').agg(
                Turb_Avg=(ws_col, 'mean'),
                Farm_Avg=('Farm_Med_Wind', 'mean'),
                Delta_Avg=(target_metric_col, 'mean'),
                Rec_Count=(ws_col, 'count')
            ).reindex(sectors_16_names).dropna().reset_index()
            _val_unit = 'm/s'
            _pos_thr, _neg_thr = 0.5, -0.5
        else:
            # Güç metriklerinde türbin/santral ortalaması kW'tır (m/s değil);
            # başlıklar da buna göre yazılır, Net Sapma seçili birimde kalır.
            _p_col = act_pow_col if (act_pow_col and act_pow_col in df_mt.columns) else ws_col
            _f_col = 'Farm_Med_Power' if 'Farm_Med_Power' in df_mt.columns else ws_col
            sec_summary = df_mt.groupby('Sector_Name').agg(
                Turb_Avg=(_p_col, 'mean'),
                Farm_Avg=(_f_col, 'mean'),
                Delta_Avg=(target_metric_col, 'mean'),
                Rec_Count=(ws_col, 'count')
            ).reindex(sectors_16_names).dropna().reset_index()
            _val_unit = 'kW'
            _pos_thr, _neg_thr = (50.0, -50.0) if target_metric_col == 'Power_Delta_kW' else (5.0, -5.0)

        sec_summary['Status'] = sec_summary['Delta_Avg'].apply(
            lambda x: "🔴 Santral Üstü (+Sapma)" if x >= _pos_thr else ("🔵 Santral Altı (-Sapma / Wake)" if x <= _neg_thr else "🟢 Santralle Uyumlu")
        )

        sec_summary = sec_summary.sort_values(by='Delta_Avg', ascending=False).reset_index(drop=True)
        sec_summary.columns = ['Rüzgar Sektörü', f'{selected_mat_turb} Ort. ({_val_unit})', f'Santral Ort. ({_val_unit})', f'Net Sapma ({metric_unit})', 'Kayıt Sayısı', 'Sektör Durumu']

        _fmt_val = "{:.2f}" if _val_unit == 'm/s' else "{:,.0f}"
        _fmt_delta = "{:+.2f}" if metric_unit == 'm/s' else ("{:+.1f}%" if metric_unit == '%' else "{:+,.0f}")
        st.dataframe(
            sec_summary.style.format({
                f'{selected_mat_turb} Ort. ({_val_unit})': _fmt_val,
                f'Santral Ort. ({_val_unit})': _fmt_val,
                f'Net Sapma ({metric_unit})': _fmt_delta,
                'Kayıt Sayısı': "{:,} adet"
            }).set_properties(**{'border': '1px solid #e2e8f0'}),
            width="stretch",
            hide_index=True,
            height=300
        )
