import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from theme import render_section_header, render_metric_card

from domain.tab_context import PerformanceTabContext


def render(**kwargs):
    ctx = PerformanceTabContext.from_kwargs(**kwargs)
    df_scada_filtered = ctx.df_scada_filtered
    df_scada_raw = ctx.df_scada_raw
    df_event_raw = ctx.df_event_raw
    df_event_filtered = ctx.df_event_filtered
    turbines = ctx.turbines
    wind_col = ctx.wind_col
    power_col = ctx.power_col
    temp_col = ctx.temp_col
    dir_col = ctx.dir_col
    time_col = ctx.time_col
    start_date = ctx.start_date
    end_date = ctx.end_date
    plant_meta = ctx.plant_meta
    use_density = ctx.use_density
    active_plant = ctx.active_plant
    turb_dev_map = ctx.turb_dev_map
    model_champions = ctx.model_champions
    model_turb_map = ctx.model_turb_map
    all_champions = ctx.all_champions
    rated_kw_default = ctx.rated_kw_default
    rated_mw_default = ctx.rated_mw_default
    period_hours = ctx.period_hours
    p_col = ctx.p_col
    w_col = ctx.w_col
    _mapping = ctx._mapping
    pc_mapping = ctx.pc_mapping
    pc_curves = ctx.pc_curves

    # Kanat açısı (Pitch) sütunlarını dinamik tespit et
    pitch_cols = [c for c in df_scada_filtered.columns if 'pitch' in c.lower() or 'pitchangle' in c.lower() or 'kanat açısı' in c.lower()]
    pitch_avg_cols = [c for c in pitch_cols if 'std' not in c.lower() and 'min' not in c.lower() and 'max' not in c.lower()]
    pitch_col_name = pitch_avg_cols[0] if pitch_avg_cols else (pitch_cols[0] if pitch_cols else None)

    pitch_std_cols = [c for c in pitch_cols if 'std' in c.lower()]
    pitch_std_col_name = pitch_std_cols[0] if pitch_std_cols else None

    if not pitch_col_name:
        st.warning('⚠️ Yüklenen SCADA verisinde "Pitch Açısı (PitchAngle)" sütunu bulunamadı. Lütfen güncel SCADA verisini kullanınız.')
        return

    _mapping = st.session_state.get('pc_mapping', {})
    _curves = st.session_state.get('pc_curves', {})

    model_champions = {}
    model_turb_map = {}
    if _mapping:
        for m_pc in set(_mapping.values()):
            m_turbs = [t for t, p in _mapping.items() if p == m_pc and t in turbines]
            if m_turbs:
                model_turb_map[m_pc] = m_turbs
                best_t = min(m_turbs, key=lambda t: turb_dev_map.get(t, 999.0))
                model_champions[m_pc] = best_t

    all_champions = set(model_champions.values())

    st.markdown("""
        <div style='background: #f8fafc; border: 1px solid #e2e8f0; border-left: 4px solid #007BC0; padding: 12px 16px; border-radius: 8px; font-size: 13px; color: #0f172a; margin-bottom: 15px;'>
            <b>📐 Çift Eksenli Güç & Pitch Analiz Modülü:</b> Bu ekranda türbinlerin güç üretimi ile kanat pitch açıları eşzamanlı incelenir. 
            Her model grubu (PC) için <b>kendi teorik eğrisine en sadık çalışan türbin otomatik olarak 'Referans Türbin'</b> seçilir ve yeşil etiketle vurgulanır.
        </div>
        """, unsafe_allow_html=True)

    c_p1, c_p2, c_p3, c_p4 = st.columns([1.3, 1.3, 1.0, 1.4])

    def format_ref_label(t):
        t_pc = _mapping.get(t, 'PC')
        dev_val = turb_dev_map.get(t, 0.0)
        if t in all_champions:
            return f"🎯 {t} [{t_pc} Referansı — Sapma: %{dev_val:.1f}]"
        return f"{t} [{t_pc} — Sapma: %{dev_val:.1f}]"

    with c_p1:
        default_tgt_idx = 0
        p_tgt_turb = st.selectbox(
            "🔍 İncelenecek Hedef Türbin:",
            options=turbines,
            index=default_tgt_idx,
            format_func=format_ref_label,
            key="p_tgt_turb_sel"
        )
    p_tgt_model = _mapping.get(p_tgt_turb, 'Bilinmiyor')

    with c_p2:
        if _mapping:
            same_model_turbs = [t for t in turbines if _mapping.get(t) == p_tgt_model]
        else:
            same_model_turbs = turbines
        p_ref_options = [t for t in same_model_turbs if t != p_tgt_turb]
        if not p_ref_options:
            p_ref_options = same_model_turbs

        champ_t = model_champions.get(p_tgt_model)
        if champ_t in p_ref_options:
            default_ref_idx = p_ref_options.index(champ_t)
        else:
            default_ref_idx = 0

        p_ref_turb = st.selectbox(
            "🎯 Referans Türbin:",
            options=p_ref_options,
            index=default_ref_idx,
            format_func=format_ref_label,
            key=f"p_ref_turb_sel_{p_tgt_turb}"
        )
    p_ref_model = _mapping.get(p_ref_turb, 'Bilinmiyor')

    with c_p3:
        p_bin_step = st.selectbox(
            "Rüzgar Aralığı (Bin):",
            options=[0.5, 1.0],
            index=0,
            format_func=lambda x: f"{x} m/s",
            key="p_bin_step_sel"
        )

    with c_p4:
        p_w_min, p_w_max = st.slider(
            "Rüzgar Hızı Filtresi (m/s):",
            min_value=2.0,
            max_value=25.0,
            value=(3.0, 20.0),
            step=0.5,
            key="p_wind_slider"
        )

    if p_ref_model != p_tgt_model and p_ref_model != 'Bilinmiyor' and p_tgt_model != 'Bilinmiyor':
        st.markdown(f"""
            <div style='background: #fffbeb; border: 1px solid #fde68a; border-left: 4px solid #f59e0b; padding: 10px 14px; border-radius: 6px; margin-bottom: 12px; font-size: 13px; color: #92400e;'>
                ⚠️ <b>Farklı Model Uyarısı:</b> {p_ref_turb} (<b>{p_ref_model}</b>) ile {p_tgt_turb} (<b>{p_tgt_model}</b>) farklı tasarımlara aittir. Aerodinamik güç ve pitch dinamikleri fiziksel olarak farklıdır.
            </div>
            """, unsafe_allow_html=True)

    def _calc_pitch_bins(df_t_sub, w_c, p_c, pit_c, pit_std_c, b_step, w_low, w_high):
        sub = df_t_sub[(df_t_sub[w_c] >= w_low) & (df_t_sub[w_c] <= w_high)].copy()
        if sub.empty:
            return pd.DataFrame()
        sub['Wind_Bin'] = np.floor(sub[w_c] / b_step) * b_step + (b_step / 2.0)
        agg = {p_c: ['mean', 'count'], pit_c: 'mean'}
        if pit_std_c and pit_std_c in sub.columns:
            agg[pit_std_c] = 'mean'
        grp = sub.groupby('Wind_Bin').agg(agg)
        res = pd.DataFrame()
        res['Wind_Bin'] = grp.index
        res['Power_kW'] = grp[(p_c, 'mean')].values
        res['Count'] = grp[(p_c, 'count')].values
        res['Pitch_Deg'] = grp[(pit_c, 'mean')].values
        if pit_std_c and pit_std_c in sub.columns:
            res['Pitch_Std'] = grp[(pit_std_c, 'mean')].values
        else:
            res['Pitch_Std'] = 0.0
        return res.sort_values('Wind_Bin').reset_index(drop=True)

    df_p_ref = df_scada_filtered[df_scada_filtered['Turbine'] == p_ref_turb]
    df_p_tgt = df_scada_filtered[df_scada_filtered['Turbine'] == p_tgt_turb]

    binned_ref = _calc_pitch_bins(df_p_ref, w_col, p_col, pitch_col_name, pitch_std_col_name, p_bin_step, p_w_min, p_w_max)
    binned_tgt = _calc_pitch_bins(df_p_tgt, w_col, p_col, pitch_col_name, pitch_std_col_name, p_bin_step, p_w_min, p_w_max)

    if binned_ref.empty or binned_tgt.empty:
        st.warning('Seçilen filtrelerde karşılaştırma için yeterli veri bulunamadı.')
        return

    merged_p = pd.merge(binned_ref, binned_tgt, on='Wind_Bin', suffixes=('_ref', '_tgt'), how='inner')
    merged_p['Delta_Pitch'] = merged_p['Pitch_Deg_ref'] - merged_p['Pitch_Deg_tgt']
    merged_p['Delta_Power'] = merged_p['Power_kW_ref'] - merged_p['Power_kW_tgt']

    fine_p = merged_p[(merged_p['Wind_Bin'] >= 4.0) & (merged_p['Wind_Bin'] <= 9.0)]
    ref_fine_p = fine_p['Pitch_Deg_ref'].mean() if not fine_p.empty else 0.0
    tgt_fine_p = fine_p['Pitch_Deg_tgt'].mean() if not fine_p.empty else 0.0
    z_offset = tgt_fine_p - ref_fine_p

    high_p = merged_p[(merged_p['Wind_Bin'] >= 12.0) & (merged_p['Wind_Bin'] <= 16.0)]
    mean_d_pitch_high = high_p['Delta_Pitch'].mean() if not high_p.empty else 0.0

    r_knee = binned_ref[binned_ref['Power_kW'] >= binned_ref['Power_kW'].max() * 0.95]['Wind_Bin'].min()
    t_knee = binned_tgt[binned_tgt['Power_kW'] >= binned_tgt['Power_kW'].max() * 0.95]['Wind_Bin'].min()
    knee_diff = (t_knee - r_knee) if (pd.notna(t_knee) and pd.notna(r_knee)) else 0.0

    st.markdown("<div style='margin-top: 10px;'></div>", unsafe_allow_html=True)
    render_section_header('📊 Otomatik Teşhis ve Karşılaştırma Özeti')

    pk1, pk2, pk3, pk4 = st.columns(4)
    with pk1:
        render_metric_card(
            f"{p_ref_turb} ({p_ref_model}) Taban Pitch",
            f"{ref_fine_p:.2f}°",
            "4-9 m/s Referans Sıfır",
            "blue"
        )
    with pk2:
        c_zero = "green" if abs(z_offset) < 0.4 else ("orange" if abs(z_offset) < 1.0 else "red")
        render_metric_card(
            f"{p_tgt_turb} Sıfır Kalibrasyon Sapması",
            f"{z_offset:+.2f}°",
            "Mekanik Sıfır Kayması",
            c_zero
        )
    with pk3:
        c_mask = "green" if mean_d_pitch_high < 1.0 else ("orange" if mean_d_pitch_high < 2.0 else "red")
        render_metric_card(
            "Fırtınada Pitch Farkı (12-16 m/s)",
            f"{mean_d_pitch_high:+.2f}°",
            "ΔPitch (Ref - Hedef)",
            c_mask
        )
    with pk4:
        c_knee = "green" if knee_diff <= 0.5 else "orange"
        render_metric_card(
            "Nominal Güce Ulaşma Farkı",
            f"{knee_diff:+.1f} m/s",
            "Diz Noktası Kayması",
            c_knee
        )

    p_alerts = []
    if abs(z_offset) >= 0.6:
        p_alerts.append(f"🔴 <b style='color:#991b1b;'>Mekanik Sıfır Noktası Hatası:</b> <b>{p_tgt_turb}</b>, 4–9 m/s kısmi yükte referans <b>{p_ref_turb}</b>'e göre <b>{z_offset:+.2f}°</b> farklı bir taban açısıyla çalışmaktadır. Kanat sıfır kalibrasyonu (Pitch Zero Calibration) kontrol edilmelidir.")

    if mean_d_pitch_high >= 1.5:
        p_alerts.append(f"🔴 <b style='color:#991b1b;'>Pitch ile Maskelenen Aerodinamik / Yaw Kaybı:</b> <b>{p_tgt_turb}</b>, 12–16 m/s yüksek rüzgarda referans <b>{p_ref_turb}</b> ile benzer güç üretmesine rağmen kanatlarını <b>{mean_d_pitch_high:.2f}° daha dik (kapalı)</b> tutmak zorunda kalmaktadır. Yaw Offset Hatası veya kanat kaldırma kuvveti düşüklüğü şüphesi.")

    if knee_diff >= 1.0:
        p_alerts.append(f"🟡 <b style='color:#92400e;'>Geç Nominal Güce Ulaşma (Knee-point Gecikmesi):</b> <b>{p_tgt_turb}</b>, maksimum gücüne referans <b>{p_ref_turb}</b>'den <b>{knee_diff:.1f} m/s daha geç</b> ulaşmaktadır. Kanat hücum kenarı kirliliği veya aerodinamik aşınma şüphesi.")

    if not p_alerts:
        st.markdown(f"""
            <div style='background: #f0fdf4; border: 1px solid #bbf7d0; border-left: 4px solid #16a34a; padding: 12px 16px; border-radius: 8px; font-size: 13.5px; color: #166534; margin: 10px 0;'>
                ✅ <b>Mükemmel Aerodinamik Uyum:</b> <b>{p_tgt_turb}</b> ile <b>{p_ref_turb}</b> arasında hem güç eğrisi hem pitch açısı karakteristiği açısından tam bir aerodinamik uyum gözlemlenmektedir.
            </div>
            """, unsafe_allow_html=True)
    else:
        for alt_html in p_alerts:
            st.markdown(f"""
                <div style='background: #fef2f2; border: 1px solid #fecaca; border-left: 4px solid #dc2626; padding: 12px 16px; border-radius: 8px; font-size: 13.5px; color: #0f172a; margin: 8px 0; line-height: 1.5;'>
                    {alt_html}
                </div>
                """, unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("📈 Çift Eksenli Güç & Pitch Karşılaştırma Grafiği")

    fig_p = make_subplots(
        rows=2, cols=1,
        shared_xaxes=True,
        vertical_spacing=0.08,
        row_heights=[0.7, 0.3],
        specs=[[{"secondary_y": True}], [{"secondary_y": False}]]
    )

    # 1. 1. Türbin (Referans) Güç Eğrisi (Sol Eksen - Kesintisiz Mavi)
    fig_p.add_trace(
        go.Scatter(
            x=merged_p['Wind_Bin'],
            y=merged_p['Power_kW_ref'],
            name=f"⚡ {p_ref_turb} [{p_ref_model}] Güç (kW)",
            mode="lines+markers",
            line=dict(color="#007BC0", width=3),
            marker=dict(size=6, symbol="circle"),
            hovertemplate=f"<b>{p_ref_turb} Güç</b><br>Rüzgar: %{{x}} m/s<br>Güç: %{{y:,.0f}} kW<extra></extra>"
        ),
        row=1, col=1, secondary_y=False
    )

    # 2. 2. Türbin (İncelenen) Güç Eğrisi (Sol Eksen - Kesintisiz Turuncu)
    fig_p.add_trace(
        go.Scatter(
            x=merged_p['Wind_Bin'],
            y=merged_p['Power_kW_tgt'],
            name=f"⚡ {p_tgt_turb} [{p_tgt_model}] Güç (kW)",
            mode="lines+markers",
            line=dict(color="#F47B20", width=3),
            marker=dict(size=6, symbol="square"),
            hovertemplate=f"<b>{p_tgt_turb} Güç</b><br>Rüzgar: %{{x}} m/s<br>Güç: %{{y:,.0f}} kW<extra></extra>"
        ),
        row=1, col=1, secondary_y=False
    )

    # 3. Teorik Güç Eğrisi (Sol Eksen - Kesikli Gri)
    if p_ref_model in _curves:
        c_theo = _curves[p_ref_model]
        sub_th = c_theo[(c_theo[c_theo.columns[0]] >= p_w_min) & (c_theo[c_theo.columns[0]] <= p_w_max)]
        fig_p.add_trace(
            go.Scatter(
                x=sub_th[sub_th.columns[0]],
                y=sub_th[sub_th.columns[1]],
                name=f"📋 {p_ref_model} Teorik Güç Eğrisi",
                mode="lines",
                line=dict(color="#94a3b8", width=1.5, dash="dash"),
                hovertemplate=f"<b>{p_ref_model} Teorik</b><br>Rüzgar: %{{x}} m/s<br>Güç: %{{y:,.0f}} kW<extra></extra>"
            ),
            row=1, col=1, secondary_y=False
        )

    # 4. 1. Türbin (Referans) Pitch Eğrisi (Sağ Eksen - Kesikli Mavi)
    fig_p.add_trace(
        go.Scatter(
            x=merged_p['Wind_Bin'],
            y=merged_p['Pitch_Deg_ref'],
            name=f"📐 {p_ref_turb} [{p_ref_model}] Pitch (°)",
            mode="lines+markers",
            line=dict(color="#007BC0", width=2.5, dash="dash"),
            marker=dict(size=6, symbol="diamond"),
            hovertemplate=f"<b>{p_ref_turb} Pitch</b><br>Rüzgar: %{{x}} m/s<br>Açı: %{{y:.2f}}°<extra></extra>"
        ),
        row=1, col=1, secondary_y=True
    )

    # 5. 2. Türbin (İncelenen) Pitch Eğrisi (Sağ Eksen - Kesikli Turuncu)
    fig_p.add_trace(
        go.Scatter(
            x=merged_p['Wind_Bin'],
            y=merged_p['Pitch_Deg_tgt'],
            name=f"📐 {p_tgt_turb} [{p_tgt_model}] Pitch (°)",
            mode="lines+markers",
            line=dict(color="#F47B20", width=2.5, dash="dash"),
            marker=dict(size=6, symbol="cross"),
            hovertemplate=f"<b>{p_tgt_turb} Pitch</b><br>Rüzgar: %{{x}} m/s<br>Açı: %{{y:.2f}}°<extra></extra>"
        ),
        row=1, col=1, secondary_y=True
    )

    # 6. Alt Grafik: Pitch Farkı (ΔPitch = Ref - Hedef)
    bar_colors_p = ['#ef4444' if abs(d) >= 1.5 else ('#f59e0b' if abs(d) >= 0.6 else '#3b82f6') for d in merged_p['Delta_Pitch']]
    fig_p.add_trace(
        go.Bar(
            x=merged_p['Wind_Bin'],
            y=merged_p['Delta_Pitch'],
            name="ΔPitch Farkı (Ref - Hedef)",
            marker_color=bar_colors_p,
            hovertemplate="<b>Pitch Farkı (Ref - Hedef)</b><br>Rüzgar: %{x} m/s<br>Fark: %{y:+.2f}°<extra></extra>"
        ),
        row=2, col=1
    )

    fig_p.update_layout(
        title_text=f"<b>{p_ref_turb} ({p_ref_model})</b> vs. <b>{p_tgt_turb} ({p_tgt_model})</b> — Güç ve Pitch Dinamikleri",
        legend=dict(orientation="h", yanchor="bottom", y=1.04, xanchor="center", x=0.5),
        margin=dict(t=80, b=40, l=60, r=60),
        height=680,
        hovermode="x unified"
    )

    fig_p.update_xaxes(title_text="Rüzgar Hızı (m/s)", row=2, col=1, range=[p_w_min, p_w_max])
    fig_p.update_yaxes(title_text="<b>Aktif Güç (kW)</b>", row=1, col=1, secondary_y=False)
    fig_p.update_yaxes(title_text="<b>Pitch Açısı (°)</b>", row=1, col=1, secondary_y=True)
    fig_p.update_yaxes(title_text="<b>ΔPitch (°)</b>", row=2, col=1, zeroline=True, zerolinewidth=1.5, zerolinecolor="#94a3b8")

    st.plotly_chart(fig_p, width="stretch")

    # =========================================================================
    # SANTRAL GENELİ MODEL BAZLI PITCH SAĞLIK VE KALİBRASYON MATRİSİ
    # =========================================================================
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("📋 Santral Geneli Model Bazlı Pitch Sağlık ve Kalibrasyon Matrisi")

    p_records = []
    f_sub = df_scada_filtered[(df_scada_filtered[w_col] >= 4.0) & (df_scada_filtered[w_col] <= 9.0)]
    h_sub = df_scada_filtered[(df_scada_filtered[w_col] >= 13.0) & (df_scada_filtered[w_col] <= 17.0)]

    m_medians = {}
    if _mapping and not f_sub.empty:
        for pc_k, pc_turbs in model_turb_map.items():
            sub_pc = f_sub[f_sub['Turbine'].isin(pc_turbs)]
            if not sub_pc.empty:
                m_medians[pc_k] = sub_pc[pitch_col_name].median()

    for t_item in turbines:
        t_m_group = _mapping.get(t_item, 'Genel')
        t_f = f_sub[f_sub['Turbine'] == t_item]
        t_h = h_sub[h_sub['Turbine'] == t_item]

        m_fine = t_f[pitch_col_name].mean() if not t_f.empty else np.nan
        m_med = m_medians.get(t_m_group, np.nan)
        off_ref = (m_fine - m_med) if (pd.notna(m_fine) and pd.notna(m_med)) else np.nan

        m_high = t_h[pitch_col_name].mean() if not t_h.empty else np.nan
        m_s = df_scada_filtered[df_scada_filtered['Turbine'] == t_item][pitch_std_col_name].mean() if (pitch_std_col_name and pitch_std_col_name in df_scada_filtered.columns) else np.nan

        is_champ = t_item in all_champions
        t_label = f"🎯 {t_item} [REFERANS]" if is_champ else t_item

        if pd.isna(off_ref):
            stt = "⚪ Veri Yetersiz"
        elif abs(off_ref) >= 1.0:
            stt = "🔴 Kalibrasyon Gerekli"
        elif abs(off_ref) >= 0.5:
            stt = "🟡 İzlemeye Al"
        else:
            stt = "🟢 Mükemmel"

        p_records.append({
            'Türbin': t_label,
            'Model Grubu': t_m_group,
            'Power Curve Sapması': turb_dev_map.get(t_item, 0.0),
            'Taban Pitch (4-9 m/s)': m_fine,
            'Model Medyanına Göre Sapma': off_ref,
            'Fırtınada Pitch (13-17 m/s)': m_high,
            'Ortalama Pitch StdDev': m_s,
            'Kalibrasyon Durumu': stt
        })

    df_p_mat = pd.DataFrame(p_records).sort_values(by=['Model Grubu', 'Model Medyanına Göre Sapma'], ascending=[True, False])

    def _style_pitch_row(row):
        if '[REFERANS]' in str(row['Türbin']):
            return ['background-color: #dcfce7; color: #166534; font-weight: bold;'] * len(row)
        return [''] * len(row)

    def _color_stt_col(val):
        if '🔴' in str(val):
            return 'background-color: #fee2e2; color: #991b1b; font-weight: bold;'
        elif '🟡' in str(val):
            return 'background-color: #fef3c7; color: #92400e; font-weight: bold;'
        elif '🟢' in str(val):
            return 'background-color: #dcfce7; color: #166534; font-weight: bold;'
        return ''

    fmt_p = {
        'Power Curve Sapması': '%{:.1f}',
        'Taban Pitch (4-9 m/s)': '{:.2f}°',
        'Model Medyanına Göre Sapma': '{:+.2f}°',
        'Fırtınada Pitch (13-17 m/s)': '{:.2f}°',
        'Ortalama Pitch StdDev': '{:.2f}°'
    }

    styled_p_table = (
        df_p_mat.style
        .format(fmt_p, na_rep='-')
        .apply(_style_pitch_row, axis=1)
        .map(_color_stt_col, subset=['Kalibrasyon Durumu'])
    )

    st.dataframe(styled_p_table, width="stretch", hide_index=True)