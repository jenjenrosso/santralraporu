# -*- coding: utf-8 -*-
"""
===============================================================================
PERFORMANS KAYBI GRAFİĞİ & DETAYLI ÜRETİM KAYBI ANALİZ RAPORU
===============================================================================
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Bu rapor modülü:
1. Santral genelinde türbin bazlı performans kaynaklı üretim kayıplarının (MWh)
   karşılaştırmalı bar grafiğini,
2. Grid (Small Multiples) formatında türbinlerin gerçekleşen ve teorik güç eğrilerini,
3. Türbin türbin ayrı başlıklar altında, üretim kaybının hangi rüzgar aralığında
   (3-5, 5-7, 7-9, 9-11, 11-13, 13-16, 16-25 m/s) daha yoğun gerçekleştiğini
   ve kayıp paylarını,
4. Seçilen tarih aralığına göre dinamik hesaplamayı ve kurumsal PDF/Outlook çıktısını
   sağlar.
===============================================================================
"""

import streamlit as st
import pandas as pd
import numpy as np
from loaders.column_resolver import resolve_run_counter_col
import plotly.express as px
import plotly.graph_objects as go
import datetime
import logging

from theme import render_section_header, render_metric_card
from calculators.atmospheric import normalize_wind_speed_iec
from domain.operational_limits import resolve_reference_density
from loaders.metadata_loader import resolve_turbine_meta
from views.components.all_reports_suite import (
    _ensure_scada_context,
    generate_corporate_pdf,
    render_report_export_and_outlook_section
)

logger = logging.getLogger(__name__)

# Standart Rüzgar Hızı Aralıkları (Binler)
WIND_BINS = [3.0, 5.0, 7.0, 9.0, 11.0, 13.0, 16.0, 25.0]
WIND_BIN_LABELS = [
    "3.0 - 5.0 m/s (Cut-in)",
    "5.0 - 7.0 m/s (Rampa)",
    "7.0 - 9.0 m/s (Knee)",
    "9.0 - 11.0 m/s (Nominal Yaklaşım)",
    "11.0 - 13.0 m/s (Nominal Plato)",
    "13.0 - 16.0 m/s (Yüksek Rüzgar)",
    "16.0 - 25.0 m/s (Fırtına Sınırı)"
]


def _resolve_pc_curves_and_mapping(active_plant: str):
    """Session state veya diskten power_curves.parquet / pc_mapping.parquet eğrilerini ve eşleşmelerini çözer."""
    pc_mapping = st.session_state.get('pc_mapping', {})
    pc_curves = st.session_state.get('pc_curves', {})
    if not pc_curves or not pc_mapping:
        try:
            from services.plant_data_service import get_power_curve_metadata
            map_all, curves_all, _ = get_power_curve_metadata()
            pc_curves = curves_all or {}
            pc_mapping = map_all.get(active_plant, {}) if isinstance(map_all, dict) else {}
        except Exception as e:
            logger.debug(f"Power curve metadata yuklenemedi: {e}")
    return pc_mapping, pc_curves


def render_performance_loss_report(
    active_plant: str,
    df_scada=None,
    time_col=None,
    wind_col=None,
    power_col=None,
    start_date=None,
    end_date=None
):
    render_section_header(f"📉 {active_plant} — Performans Kaybı Grafiği ve Detaylı Kayıp Analizi")

    # =========================================================================
    # 1. VERİ HAZIRLIĞI VE FİLTRELEME
    # =========================================================================
    df_scada, time_col, wind_col, power_col = _ensure_scada_context(
        active_plant, df_scada, time_col, wind_col, power_col,
        start_date=start_date, end_date=end_date
    )

    if df_scada is None or (isinstance(df_scada, pd.DataFrame) and df_scada.empty):
        st.warning("⚠️ Bu rapor için SCADA verisi bulunamadı. Lütfen sol menüden Veri Yükleme adımını kontrol ediniz.")
        return

    # Tarih aralığı filtresi
    if start_date is not None and end_date is not None:
        df_filtered = df_scada[
            (df_scada[time_col].dt.date >= start_date) &
            (df_scada[time_col].dt.date <= end_date)
        ].copy()
        date_str = f"{start_date.strftime('%d.%m.%Y')} – {end_date.strftime('%d.%m.%Y')}"
    else:
        df_filtered = df_scada.copy()
        date_str = f"{df_scada[time_col].min().strftime('%d.%m.%Y')} – {df_scada[time_col].max().strftime('%d.%m.%Y')}"

    if df_filtered.empty:
        st.warning(f"⚠️ Seçilen {date_str} tarih aralığında veri bulunamadı.")
        return

    # Parametre ve Ayar Çubuğu
    with st.expander("⚙️ Analiz Parametreleri ve Filtre Ayarları", expanded=False):
        c_p1, c_p2, c_p3 = st.columns(3)
        with c_p1:
            use_density = st.checkbox("IEC 61400-12-1 Hava Yoğunluğu Düzeltmesi", value=True, key="perf_loss_density_toggle")
        with c_p2:
            pure_normal = st.checkbox("Saf Normal Çalışma Filtresi (Run ≥ 599s & Alarm = 0)", value=True, key="perf_loss_pure_toggle")
        with c_p3:
            wind_speed_range = st.slider("Rüzgar Hızı Aralığı (m/s):", min_value=3.0, max_value=25.0, value=(3.0, 25.0), step=0.5, key="perf_loss_ws_slider")

    # Metadata & Referans Eğriler
    pc_mapping, pc_curves = _resolve_pc_curves_and_mapping(active_plant)
    meta_all = st.session_state.get('turbine_metadata', {})
    plant_meta = meta_all.get(active_plant, {}) if isinstance(meta_all, dict) else {}
    temp_col = next((c for c in df_filtered.columns if 'temp' in c.lower() and 'ambient' in c.lower()), None)
    turbs = sorted(df_filtered['Turbine'].dropna().unique().tolist()) if 'Turbine' in df_filtered.columns else []
    if not turbs:
        st.warning("SCADA verisinde türbin kimliği ('Turbine') bulunamadı.")
        return

    # Tek Merkezli Filtreleme ve Sapma Pipeline'ı (Single Source of Truth)
    from services.performance_pipeline import build_fleet_performance_snapshot, filter_full_operation_slices
    _snapshot = build_fleet_performance_snapshot(
        df_scada_period=df_filtered,
        active_plant=active_plant,
        turbines=turbs,
        wind_col=wind_col,
        power_col=power_col,
        temp_col=temp_col,
        time_col=time_col,
        pc_mapping=pc_mapping,
        pc_curves=pc_curves,
        plant_meta=plant_meta,
        use_density=use_density,
        use_curtailment=st.session_state.get('use_curtailment_filter', True),
        use_pure_normal=pure_normal,
    )
    df_filtered = _snapshot.df_clean

    # Rüzgar Hızı ve Aktif Üretim (P > 0) Kırpması (kpi_metrics ile birebir aynı)
    df_filtered = df_filtered[
        (df_filtered[wind_col] >= wind_speed_range[0]) &
        (df_filtered[wind_col] <= wind_speed_range[1]) &
        (df_filtered[power_col] > 0.0)
    ].copy()
    _run_col_perf = resolve_run_counter_col(df_filtered.columns)
    if _run_col_perf is not None and pure_normal:
        df_filtered = filter_full_operation_slices(df_filtered, _run_col_perf, min_run_seconds=599.0)

    if df_filtered.empty:
        st.warning("Seçilen rüzgar ve çalışma kriterlerinde kayıt bulunamadı.")
        return

    # =========================================================================
    # 2. TÜRBİN VE RÜZGAR ARALIĞI BAZLI PERFORMANS KAYBI HESAPLAMA MOTORU
    # =========================================================================
    turbine_metrics = []
    turbine_bin_data = {}
    plant_bin_loss = {lbl: 0.0 for lbl in WIND_BIN_LABELS}
    plant_bin_exp = {lbl: 0.0 for lbl in WIND_BIN_LABELS}
    plant_bin_act = {lbl: 0.0 for lbl in WIND_BIN_LABELS}

    total_plant_loss_mwh = 0.0
    total_plant_act_mwh = 0.0
    total_plant_exp_mwh = 0.0
    skipped_no_curve = []

    dt_hours = 10.0 / 60.0  # Standart 10-dakikalık SCADA adımı

    for t_name in turbs:
        df_t = df_filtered[df_filtered['Turbine'] == t_name].copy()
        if df_t.empty:
            continue

        t_model = pc_mapping.get(t_name, "PC")
        has_curve = t_model in pc_curves

        # Rüzgar hızı değerlendirmesi (Hava yoğunluğu düzeltmesi varsa normalize et)
        _t_meta = resolve_turbine_meta(plant_meta, t_name)
        _h_alt = float(_t_meta.get('total_hub_altitude_m', 550.0))
        _rho_ref = resolve_reference_density(_t_meta)

        w_raw = pd.to_numeric(df_t[wind_col], errors='coerce').fillna(0.0).values
        if use_density and temp_col and temp_col in df_t.columns:
            _tv = pd.to_numeric(df_t[temp_col], errors='coerce')
            if _tv.notna().any():
                w_eval = normalize_wind_speed_iec(w_raw, _tv.fillna(_tv.median()).values, hub_altitude_m=_h_alt, rho_ref=_rho_ref)
            else:
                w_eval = w_raw
        else:
            w_eval = w_raw

        p_act = np.maximum(0.0, pd.to_numeric(df_t[power_col], errors='coerce').fillna(0.0).values)

        if has_curve:
            d_pc = pc_curves[t_model]
            pc_x = d_pc[d_pc.columns[0]].values
            pc_y = d_pc[d_pc.columns[1]].values
            p_exp = np.interp(w_eval, pc_x, pc_y, left=0.0, right=0.0)
        else:
            # Güç eğrisi yoksa uydurma kayıp üretilmez (p_act * 1.05 YASAK);
            # türbin dışlanır ve uyarı listesine eklenir.
            skipped_no_curve.append(f"{t_name} ({t_model})")
            continue

        # Dilim bazında kayıp (Underperformance) kW
        p_loss_kw = np.maximum(0.0, p_exp - p_act)

        # MWh Entegrasyonu
        e_loss_mwh = (p_loss_kw * dt_hours) / 1000.0
        e_act_mwh = (p_act * dt_hours) / 1000.0
        e_exp_mwh = (p_exp * dt_hours) / 1000.0

        t_tot_loss_mwh = float(np.sum(e_loss_mwh))
        t_tot_act_mwh = float(np.sum(e_act_mwh))
        t_tot_exp_mwh = float(np.sum(e_exp_mwh))

        total_plant_loss_mwh += t_tot_loss_mwh
        total_plant_act_mwh += t_tot_act_mwh
        total_plant_exp_mwh += t_tot_exp_mwh

        t_dev_pct = ((t_tot_loss_mwh / t_tot_exp_mwh) * 100.0) if t_tot_exp_mwh > 0 else 0.0

        # Rüzgar hızı aralıklarına göre kayıp dağılımı (Binleme)
        df_t_calc = pd.DataFrame({
            'Wind_Eval': w_eval,
            'P_Act': p_act,
            'P_Exp': p_exp,
            'Loss_MWh': e_loss_mwh,
            'Act_MWh': e_act_mwh,
            'Exp_MWh': e_exp_mwh
        })

        df_t_calc['Bin'] = pd.cut(
            df_t_calc['Wind_Eval'],
            bins=WIND_BINS,
            labels=WIND_BIN_LABELS,
            include_lowest=True,
            right=False
        )

        bin_summary = []
        max_loss_bin = "—"
        max_loss_bin_val = 0.0

        for b_lbl in WIND_BIN_LABELS:
            df_b = df_t_calc[df_t_calc['Bin'] == b_lbl]
            b_loss = float(df_b['Loss_MWh'].sum()) if not df_b.empty else 0.0
            b_act = float(df_b['Act_MWh'].sum()) if not df_b.empty else 0.0
            b_exp = float(df_b['Exp_MWh'].sum()) if not df_b.empty else 0.0
            b_count = len(df_b)
            b_share = ((b_loss / t_tot_loss_mwh) * 100.0) if t_tot_loss_mwh > 0 else 0.0
            b_avg_p_loss = (float(df_b['P_Exp'].mean() - df_b['P_Act'].mean())) if not df_b.empty else 0.0

            bin_summary.append({
                "Bin": b_lbl,
                "Kayıp (MWh)": round(b_loss, 2),
                "Kayıp Payı (%)": round(b_share, 1),
                "Fiili Üretim (MWh)": round(b_act, 2),
                "Beklenen Üretim (MWh)": round(b_exp, 2),
                "Ort. Güç Kaybı (kW)": round(max(0.0, b_avg_p_loss), 1),
                "Kayıt Sayısı": b_count,
                "Süre (Saat)": round(b_count * dt_hours, 1)
            })

            # Santral geneli toplamlar
            plant_bin_loss[b_lbl] += b_loss
            plant_bin_exp[b_lbl] += b_exp
            plant_bin_act[b_lbl] += b_act

            if b_loss > max_loss_bin_val:
                max_loss_bin_val = b_loss
                max_loss_bin = b_lbl

        turbine_bin_data[t_name] = pd.DataFrame(bin_summary)

        # 0.5 m/s Binlenmiş Güç Eğrisi (Small Multiples Grid için)
        df_t_calc['Wind_Curve_Bin'] = np.round(df_t_calc['Wind_Eval'] * 2.0) / 2.0
        df_curve = df_t_calc[df_t_calc['P_Act'] > 0.0].groupby('Wind_Curve_Bin').agg({
            'P_Act': 'mean',
            'P_Exp': 'mean'
        }).reset_index().rename(columns={'Wind_Curve_Bin': 'Wind_Speed'})
        df_curve = df_curve.sort_values(by='Wind_Speed').reset_index(drop=True)

        turbine_metrics.append({
            "Turbine": t_name,
            "Model": t_model,
            "Loss_MWh": round(t_tot_loss_mwh, 2),
            "Act_MWh": round(t_tot_act_mwh, 2),
            "Exp_MWh": round(t_tot_exp_mwh, 2),
            "Dev_Pct": round(t_dev_pct, 1),
            "Peak_Loss_Bin": max_loss_bin,
            "Peak_Loss_MWh": round(max_loss_bin_val, 2),
            "Peak_Loss_Share": round((max_loss_bin_val / t_tot_loss_mwh * 100.0) if t_tot_loss_mwh > 0 else 0.0, 1),
            "Curve_Data": df_curve,
            "Record_Count": len(df_t)
        })

    if skipped_no_curve:
        st.warning("Güç eğrisi bulunamadığı için dışlanan türbinler (kayıp uydurulmadı): " + ", ".join(skipped_no_curve))

    if not turbine_metrics:
        st.warning("Türbinler için hesaplanabilir metrik bulunamadı.")
        return

    df_turbs_summary = pd.DataFrame(turbine_metrics).sort_values(by="Loss_MWh", ascending=False).reset_index(drop=True)

    # Santral genelinde en kritik rüzgar aralığı
    peak_plant_bin = max(plant_bin_loss.keys(), key=lambda k: plant_bin_loss[k])
    peak_plant_bin_val = plant_bin_loss[peak_plant_bin]
    peak_plant_bin_pct = (peak_plant_bin_val / total_plant_loss_mwh * 100.0) if total_plant_loss_mwh > 0 else 0.0

    avg_plant_dev = (total_plant_loss_mwh / total_plant_exp_mwh * 100.0) if total_plant_exp_mwh > 0 else 0.0
    worst_turb = df_turbs_summary.iloc[0]['Turbine']
    worst_turb_loss = df_turbs_summary.iloc[0]['Loss_MWh']

    # =========================================================================
    # 3. KPI KARTLARI ÖZETİ
    # =========================================================================
    kp1, kp2, kp3, kp4, kp5 = st.columns(5)
    with kp1:
        render_metric_card("Toplam Performans Kaybı", f"{total_plant_loss_mwh:,.1f}", "MWh kayıp", "red")
    with kp2:
        render_metric_card("Ortalama Güç Sapması", f"-%{avg_plant_dev:.1f}", "teorik eğriye göre", "orange")
    with kp3:
        render_metric_card("En Çok Kayıp Yaşayan", f"{worst_turb}", f"{worst_turb_loss:,.1f} MWh", "red")
    with kp4:
        render_metric_card("En Kritik Rüzgar Bandı", f"{peak_plant_bin.split('(')[0].strip()}", f"%{peak_plant_bin_pct:.1f} kayıp payı", "blue")
    with kp5:
        render_metric_card("Seçili Dilim Üretimi", f"{total_plant_act_mwh:,.1f}", "MWh (saf-normal + rüzgar aralığı)", "green")

    st.markdown("<div style='margin-bottom: 20px;'></div>", unsafe_allow_html=True)

    # =========================================================================
    # 4. TÜRBİN BAZLI PERFORMANS KAYNAKLI ÜRETİM KAYIPLARI (BAR GRAFİĞİ)
    # =========================================================================
    st.markdown("### 📊 Türbin Bazlı Performans Kaynaklı Üretim Kayıpları (MWh)")
    st.caption("Aşağıdaki bar grafik, santraldeki tüm türbinlerin IEC teorik güç eğrisine göre çalışan dilimlerdeki üretim kayıplarını (Underperformance) gösterir.")

    col_sort, col_view = st.columns([1.5, 3])
    with col_sort:
        sort_opt = st.selectbox(
            "Sıralama Ölçütü:",
            ["En Yüksek Kayıptan (Azalan)", "Türbin Koduna Göre (WTG01 -> WTG29)", "En Düşük Kayıptan (Artan)"],
            key="perf_loss_bar_sort"
        )

    if "En Yüksek" in sort_opt:
        df_bar_plot = df_turbs_summary.sort_values(by="Loss_MWh", ascending=False)
    elif "En Düşük" in sort_opt:
        df_bar_plot = df_turbs_summary.sort_values(by="Loss_MWh", ascending=True)
    else:
        df_bar_plot = df_turbs_summary.sort_values(
            by="Turbine",
            key=lambda col: col.map(lambda x: int(''.join(filter(str.isdigit, x))) if any(c.isdigit() for c in x) else 0)
        )

    fig_bar = px.bar(
        df_bar_plot,
        x="Turbine",
        y="Loss_MWh",
        color="Loss_MWh",
        color_continuous_scale=["#10B981", "#F59E0B", "#EF4444"],
        text="Loss_MWh",
        custom_data=["Dev_Pct", "Act_MWh", "Peak_Loss_Bin", "Model"]
    )
    fig_bar.update_traces(
        texttemplate='%{text:.1f}',
        textposition='outside',
        hovertemplate="<b>%{x}</b> (%{customdata[3]})<br>" +
                      "🔴 Performans Kaybı: <b>%{y:.1f} MWh</b><br>" +
                      "📉 Güç Sapması: <b>-%{customdata[0]:.1f}%</b><br>" +
                      "⚡ Fiili Üretim: <b>%{customdata[1]:.1f} MWh</b><br>" +
                      "🎯 En Kritik Hız: <b>%{customdata[2]}</b><extra></extra>"
    )
    fig_bar.update_layout(
        height=380,
        margin=dict(t=25, b=25, l=15, r=15),
        xaxis_title="Türbin",
        yaxis_title="Performans Kaybı (MWh)",
        coloraxis_showscale=False,
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)"
    )
    st.plotly_chart(fig_bar, width="stretch")

    st.markdown("<div style='margin-bottom: 24px;'></div>", unsafe_allow_html=True)

    # =========================================================================
    # 5. GRID GÖRÜNÜMLÜ POWER CURVELER (SMALL MULTIPLES GRID)
    # =========================================================================
    st.markdown("### 🔲 Filo Güç Eğrisi Izgarası (Small Multiples Grid)")
    st.caption("Her türbinin gerçekleşen güç eğrisi (turuncu) ile teorik katalog eğrisi (kırmızı kesikli) yan yana ızgara formatında karşılaştırılır.")

    col_flt_t, col_flt_m = st.columns([3, 1])
    with col_flt_t:
        selected_grid_turbs = st.multiselect(
            "Görüntülenecek Türbinler:",
            options=turbs,
            default=turbs,
            key="perf_loss_grid_turbs_sel"
        )
    with col_flt_m:
        st.markdown(f"<div style='font-size: 13px; color: #475569; padding-top: 32px;'>Seçili Türbin: <b>{len(selected_grid_turbs)} / {len(turbs)}</b></div>", unsafe_allow_html=True)

    if not selected_grid_turbs:
        st.info("Izgarada görüntülemek için lütfen en az bir türbin seçiniz.")
    else:
        grid_cols = st.columns(3)
        for idx, t_code in enumerate(selected_grid_turbs):
            t_row = df_turbs_summary[df_turbs_summary['Turbine'] == t_code]
            if t_row.empty:
                continue
            t_info = t_row.iloc[0]
            df_cur = t_info['Curve_Data']

            with grid_cols[idx % 3]:
                # Kart Rozeti
                loss_val = t_info['Loss_MWh']
                dev_val = t_info['Dev_Pct']
                if dev_val <= 2.0:
                    badge_color, badge_bg = "#16a34a", "#f0fdf4"
                elif dev_val <= 5.0:
                    badge_color, badge_bg = "#d97706", "#fef3c7"
                else:
                    badge_color, badge_bg = "#dc2626", "#fee2e2"

                fig_mini = go.Figure()

                if not df_cur.empty:
                    # Gerçekleşen Eğri
                    fig_mini.add_trace(go.Scatter(
                        x=df_cur['Wind_Speed'],
                        y=df_cur['P_Act'],
                        mode='lines',
                        name='Gerçekleşen',
                        line=dict(color='#F47B20', width=2.5),
                        hovertemplate="%{x:.1f} m/s: <b>%{y:.0f} kW</b>"
                    ))
                    # Teorik Eğri
                    fig_mini.add_trace(go.Scatter(
                        x=df_cur['Wind_Speed'],
                        y=df_cur['P_Exp'],
                        mode='lines',
                        name=f"Teorik ({t_info['Model']})",
                        line=dict(color='#dc2626', width=1.8, dash='dot'),
                        hovertemplate="%{x:.1f} m/s: <b>%{y:.0f} kW</b>"
                    ))

                fig_mini.update_layout(
                    title=dict(
                        text=f"<b>{t_code}</b> <span style='font-size:11px; color:#64748b;'>({t_info['Model']})</span>",
                        font=dict(size=14, color="#0F2D59")
                    ),
                    height=240,
                    margin=dict(t=35, b=25, l=15, r=15),
                    xaxis=dict(title=None, range=[wind_speed_range[0], wind_speed_range[1]], showgrid=True),
                    yaxis=dict(title=None, showgrid=True),
                    showlegend=False,
                    plot_bgcolor="#ffffff",
                    paper_bgcolor="#ffffff"
                )

                st.markdown(f"""
                <div style='background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 8px 12px; margin-bottom: 8px; box-shadow: 0 1px 2px rgba(0,0,0,0.03);'>
                    <div style='display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;'>
                        <span style='font-size: 14px; font-weight: bold; color: #0F2D59;'>{t_code}</span>
                        <span style='background: {badge_bg}; color: {badge_color}; font-size: 11px; font-weight: 700; padding: 2px 7px; border-radius: 10px; border: 1px solid {badge_color}30;'>
                            Kayıp: {loss_val:.1f} MWh (-%{dev_val:.1f})
                        </span>
                    </div>
                    <div style='font-size: 10.5px; color: #64748b;'>
                        🎯 Kritik Aralık: <b>{t_info['Peak_Loss_Bin']}</b> ({t_info['Peak_Loss_MWh']:.1f} MWh, %{t_info['Peak_Loss_Share']:.0f})
                    </div>
                </div>
                """, unsafe_allow_html=True)
                st.plotly_chart(fig_mini, width="stretch")

    st.markdown("<div style='margin-bottom: 24px;'></div>", unsafe_allow_html=True)

    # =========================================================================
    # 6. TÜRBİN TÜRBİN AYRI BAŞLIKLAR ALTINDA RÜZGAR ARALIĞI DETAYI
    # =========================================================================
    st.markdown("### 🌪️ Türbin Bazlı Rüzgar Hızı Aralığı & Üretim Kaybı Kırılımı")
    st.caption("Performans kaybının hangi rüzgar hızı aralıklarında (Knee, Rampa, vb.) yoğunlaştığı türbin bazında aşağıda listelenmiştir.")

    # A. Santral Geneli Rüzgar Hızı Kayıp Dağılımı (Konsolide Bakış)
    df_plant_bins = pd.DataFrame([
        {
            "Rüzgar Aralığı": b_lbl,
            "Toplam Kayıp (MWh)": round(plant_bin_loss[b_lbl], 2),
            "Kayıp Payı (%)": round((plant_bin_loss[b_lbl] / total_plant_loss_mwh * 100.0) if total_plant_loss_mwh > 0 else 0.0, 1),
            "Fiili Üretim (MWh)": round(plant_bin_act[b_lbl], 2),
            "Beklenen Üretim (MWh)": round(plant_bin_exp[b_lbl], 2)
        }
        for b_lbl in WIND_BIN_LABELS
    ])

    with st.expander("🌐 Santral Geneli Rüzgar Hızı Kayıp Dağılım Grafiği (Tüm Filo Konsolide)", expanded=True):
        fig_pb = px.bar(
            df_plant_bins,
            x="Rüzgar Aralığı",
            y="Toplam Kayıp (MWh)",
            color="Toplam Kayıp (MWh)",
            color_continuous_scale=["#38bdf8", "#f59e0b", "#ef4444"],
            text="Toplam Kayıp (MWh)",
            custom_data=["Kayıp Payı (%)", "Fiili Üretim (MWh)", "Beklenen Üretim (MWh)"]
        )
        fig_pb.update_traces(
            texttemplate='%{text:.1f} MWh',
            textposition='outside',
            hovertemplate="<b>%{x}</b><br>" +
                          "🔴 Santral Kaybı: <b>%{y:.1f} MWh</b><br>" +
                          "📊 Filo Kayıp Payı: <b>%%{customdata[0]:.1f}</b><br>" +
                          "⚡ Fiili Üretim: <b>%{customdata[1]:.1f} MWh</b><br>" +
                          "🎯 Beklenen Üretim: <b>%{customdata[2]:.1f} MWh</b><extra></extra>"
        )
        fig_pb.update_layout(
            height=300,
            margin=dict(t=25, b=20, l=15, r=15),
            coloraxis_showscale=False,
            yaxis_title="Toplam Kayıp (MWh)",
            xaxis_title=None
        )
        st.plotly_chart(fig_pb, width="stretch")

    # B. Türbin Türbin Ayrı Başlıklar / Seçici
    st.markdown("#### 🔍 Türbin Detay Görünümü")
    sel_detail_turb = st.selectbox(
        "Derinlemesine İncelenecek Türbini Seçiniz:",
        options=turbs,
        index=0,
        key="perf_loss_detail_turb_select"
    )

    t_detail_row = df_turbs_summary[df_turbs_summary['Turbine'] == sel_detail_turb].iloc[0]
    df_t_bins = turbine_bin_data.get(sel_detail_turb, pd.DataFrame())

    st.markdown(f"""
    <div style='background: #f8fafc; border-left: 5px solid #F47B20; border-radius: 8px; padding: 14px 18px; margin: 10px 0 16px 0; box-shadow: 0 1px 3px rgba(0,0,0,0.04);'>
        <div style='display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap;'>
            <div>
                <span style='font-size: 17px; font-weight: 700; color: #0F2D59;'>{sel_detail_turb} — Performans Kaybı Detayı</span>
                <span style='background: #e0f2fe; color: #0369a1; font-size: 11px; font-weight: 700; padding: 3px 8px; border-radius: 12px; margin-left: 8px;'>Model: {t_detail_row['Model']}</span>
            </div>
            <div style='font-size: 13px; font-weight: 600; color: #dc2626;'>
                Toplam Kayıp: <b>{t_detail_row['Loss_MWh']:.1f} MWh</b> (-%{t_detail_row['Dev_Pct']:.1f} Sapma)
            </div>
        </div>
        <div style='font-size: 13px; color: #334155; margin-top: 8px;'>
            ⚠️ <b>En Çok Kayıp Yaşanan Rüzgar Aralığı:</b> <span style='color: #ea580c; font-weight: bold;'>{t_detail_row['Peak_Loss_Bin']}</span>
            (Bu hız bandında <b>{t_detail_row['Peak_Loss_MWh']:.1f} MWh</b> kayıp oluştu — türbinin toplam kaybının <b>%{t_detail_row['Peak_Loss_Share']:.1f}'lik</b> kısmını oluşturuyor).
        </div>
    </div>
    """, unsafe_allow_html=True)

    col_tb1, col_tb2 = st.columns([1.3, 1.7])
    with col_tb1:
        st.markdown(f"##### 📊 {sel_detail_turb} Rüzgar Hızı Kayıp Barı")
        if not df_t_bins.empty:
            fig_t_bin = px.bar(
                df_t_bins,
                x="Bin",
                y="Kayıp (MWh)",
                color="Kayıp (MWh)",
                color_continuous_scale=["#10B981", "#F59E0B", "#EF4444"],
                text="Kayıp (MWh)"
            )
            fig_t_bin.update_traces(
                texttemplate='%{text:.1f}',
                textposition='outside',
                hovertemplate="<b>%{x}</b><br>Kayıp: <b>%{y:.1f} MWh</b><extra></extra>"
            )
            fig_t_bin.update_layout(
                height=320,
                margin=dict(t=20, b=20, l=10, r=10),
                coloraxis_showscale=False,
                xaxis_title=None,
                yaxis_title="Kayıp (MWh)"
            )
            st.plotly_chart(fig_t_bin, width="stretch")

    with col_tb2:
        st.markdown(f"##### 📋 {sel_detail_turb} Rüzgar Aralığı Detay Tablosu")
        if not df_t_bins.empty:
            st.dataframe(
                df_t_bins[[
                    "Bin", "Kayıp (MWh)", "Kayıp Payı (%)",
                    "Fiili Üretim (MWh)", "Beklenen Üretim (MWh)",
                    "Ort. Güç Kaybı (kW)", "Süre (Saat)"
                ]],
                width="stretch",
                hide_index=True
            )

    # C. Tüm Türbinlerin Ayrı Ayrı Başlıklar Halinde Listesi (Expander Listesi)
    st.markdown("<br>", unsafe_allow_html=True)
    with st.expander("📑 Tüm Türbinleri Ayrı Başlıklar Altında İncele (Genişletilmiş Liste)", expanded=False):
        for t_code in turbs:
            t_data = df_turbs_summary[df_turbs_summary['Turbine'] == t_code].iloc[0]
            tb_df = turbine_bin_data.get(t_code, pd.DataFrame())
            st.markdown(f"#### 🔹 {t_code} ({t_data['Model']}) — Toplam Kayıp: {t_data['Loss_MWh']:.1f} MWh | En Yüksek Kayıp: {t_data['Peak_Loss_Bin']}")
            if not tb_df.empty:
                st.dataframe(
                    tb_df[["Bin", "Kayıp (MWh)", "Kayıp Payı (%)", "Fiili Üretim (MWh)", "Beklenen Üretim (MWh)", "Ort. Güç Kaybı (kW)", "Süre (Saat)"]],
                    width="stretch",
                    hide_index=True
                )
            st.markdown("<hr style='border: 0.5px solid #e2e8f0; margin: 12px 0;'>", unsafe_allow_html=True)

    # =========================================================================
    # 7. KURUMSAL PDF VE OUTLOOK BİLDİRİM PANELİ
    # =========================================================================
    kpis_pdf = [
        {"label": "Toplam Kayıp", "val": f"{total_plant_loss_mwh:,.1f} MWh", "bg": "#fef2f2", "color": "#dc2626"},
        {"label": "Ortalama Sapma", "val": f"-%{avg_plant_dev:.1f}", "bg": "#fffbeb", "color": "#d97706"},
        {"label": "En Yüksek Kayıp", "val": f"{worst_turb} ({worst_turb_loss:,.1f} MWh)", "bg": "#fee2e2", "color": "#b91c1c"},
        {"label": "Kritik Rüzgar Bandı", "val": f"{peak_plant_bin.split('(')[0].strip()}", "bg": "#f0f9ff", "color": "#0284c7"}
    ]

    tbl_hdrs = ["Türbin", "Model", "Kayıp (MWh)", "Sapma (%)", "En Kritik Rüzgar Aralığı", "Fiili Üretim (MWh)"]
    tbl_rows = []
    for _, r_t in df_turbs_summary.iterrows():
        tbl_rows.append([
            r_t['Turbine'],
            r_t['Model'],
            f"{r_t['Loss_MWh']:,.1f} MWh",
            f"-%{r_t['Dev_Pct']:.1f}",
            r_t['Peak_Loss_Bin'].split('(')[0].strip(),
            f"{r_t['Act_MWh']:,.1f} MWh"
        ])

    def_subj = f"[PERFORMANS KAYBI GRAFİĞİ RAPORU] {active_plant} — {date_str}"
    def_note = (
        f"Sayın Santral ve Teknik Yönetim Ekibi,\n\n"
        f"{date_str} dönemine ait {active_plant} sahası Performans Kaybı Grafiği ve Rüzgar Hızı Kırılım Raporu ekte sunulmuştur.\n"
        f"İncelenen dönemde santral genelinde toplam {total_plant_loss_mwh:,.1f} MWh performans kaynaklı eksik üretim gerçekleşmiş olup, "
        f"ortalama güç eğrisi sapması -%{avg_plant_dev:.1f} olarak hesaplanmıştır. En yüksek üretim kaybı {worst_turb} türbininde ({worst_turb_loss:,.1f} MWh) "
        f"ve filo genelinde en kritik kayıp rüzgar bandı {peak_plant_bin} olarak tespit edilmiştir. Bilgilerinize sunarız."
    )

    pdf_bytes = generate_corporate_pdf(
        title="Performans Kaybı Grafiği & Kayıp Analizi Raporu",
        plant_name=active_plant,
        date_str=date_str,
        kpis=kpis_pdf,
        table_headers=tbl_hdrs,
        table_data=tbl_rows,
        manager_note=def_note,
        theme_hex="#F47B20"
    )
    pdf_filename = f"{active_plant.replace(' ', '_')}_Performans_Kaybi_Grafigi_{datetime.datetime.now().strftime('%Y%m%d')}.pdf"

    render_report_export_and_outlook_section(
        active_plant=active_plant,
        report_title="Performans Kaybı Grafiği Raporu",
        report_key="performance_loss",
        pdf_bytes=pdf_bytes,
        pdf_filename=pdf_filename,
        default_subject=def_subj,
        default_note=def_note,
        kpi_cards=kpis_pdf,
        table_headers=tbl_hdrs,
        table_rows=tbl_rows,
        date_str=date_str,
        theme_hex="#F47B20"
    )
