"""
Yonetici Ozeti cekirdegi (hesap + render fonksiyonlari).
Bu modul importta hicbir sey render etmez; akis `main()` icindedir.
Kullanicilar: views/1_Yonetici_Ozeti.py (canli sayfa),
views/15_Ruzgar_Senaryosu_Deneysel.py (deneysel sayfa).
"""
import streamlit as st
import pandas as pd
import numpy as np
from loaders.column_resolver import resolve_run_counter_col
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from theme import render_section_header
from config.plant_registry import get_default_plant_id
import logging
logger = logging.getLogger(__name__)

MONTH_NAMES = {
    '01': 'OCAK', '02': 'ŞUBAT', '03': 'MART', '04': 'NİSAN', '05': 'MAYIS', '06': 'HAZİRAN',
    '07': 'TEMMUZ', '08': 'AĞUSTOS', '09': 'EYLÜL', '10': 'EKİM', '11': 'KASIM', '12': 'ARALIK'
}



from views.yonetici_ozeti.kpi_and_context import _format_month_labels
from services.kpi_engine import compute_hybrid_turbine_availability

def render_energy_waterfall(metrics, df_daily_sub=None, start_date=None, end_date=None):
    """Enerji Denge Eşitliğini ve Waterfall (Şelale) Grafiğini çizer."""
    render_section_header("🌊 Enerji Dengesi ve Kayıp Ayrıştırma Köprüsü (Waterfall)")

    theo = float(metrics.get('total_possible_mwh', 0.0))
    gross_prod = float(metrics.get('total_gross_prod_mwh', metrics.get('total_production_mwh', 0.0)))
    down = float(metrics.get('total_lost_mwh', 0.0))
    ev_down = float(metrics.get('total_event_down_mwh', down))
    maj_down = min(ev_down, float(metrics.get('total_major_down_mwh', 0.0)))
    rutin_ev_down = max(0.0, ev_down - maj_down)
    micro_down = float(metrics.get('total_micro_down_mwh', 0.0))
    c_down = float(metrics.get('curtail_down_mwh', 0.0))
    c_der = float(metrics.get('curtail_derate_mwh', 0.0))
    curt_tot = float(metrics.get('total_curtail_mwh', 0.0))
    der = float(metrics.get('total_derate_mwh', 0.0))
    under = float(metrics.get('total_underperf_mwh', 0.0))
    over = float(metrics.get('total_overperf_mwh', 0.0))

    if theo <= 0:
        theo = gross_prod + down + curt_tot + der + under - over

    # Matematiksel Eşitlik ve Bire Bir Örtüşme Analizi
    sum_losses = down + c_down + c_der + der + under
    raw_sum = gross_prod + sum_losses
    overperf_adj_sum = raw_sum - over
    net_diff = overperf_adj_sum - theo
    net_diff_pct = (abs(net_diff) / theo * 100.0) if theo > 0 else 0.0

    st.markdown(f"""
    <div style='background: linear-gradient(135deg, #f8fafc, #f1f5f9); border: 1.5px solid #cbd5e1; border-left: 5px solid #007BC0; border-radius: 10px; padding: 16px 20px; margin-bottom: 16px;'>
        <div style='display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;'>
            <span style='font-size: 14px; font-weight: 800; color: #0f172a;'>📐 Matematiksel Güç & Enerji Dengesi Eşitliği (IEC 61400-26)</span>
            <span style='font-size: 11px; background: #e0f2fe; color: #0369a1; padding: 3px 9px; border-radius: 6px; font-weight: 700;'>Birebir Örtüşme Analizi</span>
        </div>
        <div style='font-size: 13.5px; color: #0f172a; font-family: Consolas, monospace; background: #ffffff; padding: 10px 14px; border-radius: 7px; border: 1px solid #cbd5e1; line-height: 1.6;'>
            <strong>E<sub>olası</sub> (Possible Power)</strong> = <strong>E<sub>brüt üretim</sub></strong> + <strong>E<sub>arıza</sub></strong> + <strong>E<sub>YAT duruş</sub></strong> + <strong>E<sub>YAT kısıntı</sub></strong> + <strong>E<sub>dahili derate</sub></strong> + <strong>E<sub>power curve</sub></strong> − <strong>E<sub>overperf</sub></strong>
        </div>
        <div style='margin-top: 10px;'>
            <div style='background: #ffffff; border: 1px solid #bfdbfe; border-left: 4px solid #0284c7; border-radius: 8px; padding: 10px 16px; display: flex; justify-content: space-between; align-items: center;'>
                <div style='font-size: 11.5px; font-weight: 700; color: #0369a1; text-transform: uppercase;'>Nominal Tavan / Yuvarlama Farkı (Delta)</div>
                <div style='font-weight: 800; color: #0284c7; font-size: 15px;'>Δ = {net_diff:+,.1f} MWh (%{net_diff_pct:.2f})</div>
            </div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    _step = 1
    x_labels = [f"{_step}. Possible Power (Calculated)"]
    y_values = [theo]
    measures = ["absolute"]

    def _add_step(label, val, measure="relative"):
        nonlocal _step
        _step += 1
        x_labels.append(f"{_step}. {label}")
        y_values.append(val)
        measures.append(measure)

    if maj_down > 0:
        _add_step("Majör Hasar Kaybı", -maj_down)

    if (rutin_ev_down + micro_down) > 0:
        _add_step("Türbin Arızası Duruşları" if maj_down > 0 else "Arıza Duruşları", -(rutin_ev_down + micro_down))

    yat_total = float(c_down + c_der)
    if yat_total <= 0 and curt_tot > 0:
        yat_total = float(curt_tot)
    if yat_total > 0:
        _add_step("YAT & Curtailment Kayıpları", -yat_total)

    if der > 0:
        _add_step("Dahili Derate Kaybı", -der)

    if under > 0:
        _add_step("Performans Kaybı", -under)

    if over > 0:
        _add_step("Overperformance Gain", over)

    _add_step("Üretim Miktarı (Brüt)", gross_prod, measure="total")

    hover_texts = []
    text_values = []
    for v, m in zip(y_values, measures):
        v_round = round(float(v), 1)
        if m == "relative":
            text_values.append(f"<b>{v_round:+,.0f}</b><br><span style='font-size:9px;'>MWh</span>")
            hover_texts.append(f"{v_round:+,.1f}")
        else:
            text_values.append(f"<b>{v_round:,.0f}</b><br><span style='font-size:9px;'>MWh</span>")
            hover_texts.append(f"{v_round:,.1f}")

    y_values = [round(float(v), 1) for v in y_values]

    _wf_hover = "<b>%{x}</b><br>Etki: <b>%{customdata} MWh</b><extra></extra>"
    _wf_custom = hover_texts
    try:
        from utils.role_manager import can_view_financial_ptf as _cv_wf

        if bool(_cv_wf()):
            from services.ptf_service import load_ptf_hourly as _lp_wf

            _dfp_wf = _lp_wf()
            if _dfp_wf is not None and not getattr(_dfp_wf, "empty", True):
                _avg_wf = float(_dfp_wf["price_usd"].mean())
                _wf_pairs = [[_ht, (f"${abs(float(_yv)) * _avg_wf:,.0f}" if abs(float(_yv)) > 0.05 else "—")] for _ht, _yv in zip(hover_texts, y_values)]
                _wf_custom = _wf_pairs
                _wf_hover = "<b>%{x}</b><br>Etki: <b>%{customdata[0]} MWh</b><br>PTF Karşılığı: <b>%{customdata[1]}</b><extra></extra>"
    except Exception:
        pass

    fig_wf = go.Figure(go.Waterfall(
        name="Enerji Ayrıştırması",
        orientation="v",
        measure=measures,
        x=x_labels,
        textposition="outside",
        text=text_values,
        y=y_values,
        customdata=_wf_custom,
        connector={"line": {"color": "#94a3b8", "width": 1.5, "dash": "dot"}},
        decreasing={"marker": {"color": "#ef4444"}},
        increasing={"marker": {"color": "#16a34a"}},
        totals={"marker": {"color": "#007BC0"}},
        hovertemplate=_wf_hover
    ))

    max_y = max(theo, gross_prod) * 1.15
    fig_wf.update_layout(
        title="<b>Santral Enerji Ayrıştırma ve Kayıp Köprüsü (Waterfall - MWh)</b>",
        yaxis_title="Enerji Seviyesi (MWh)",
        yaxis=dict(range=[0, max_y]),
        height=500,
        bargap=0.35,
        margin=dict(t=50, b=160, l=50, r=30),
        xaxis=dict(
            type="category",
            tickmode="array",
            tickvals=x_labels,
            ticktext=x_labels,
            tickson="labels",
            tickangle=-25,
            tickfont=dict(size=11, color="#1e293b"),
            automargin=True,
            ticklabeloverflow="allow"
        )
    )

    st.plotly_chart(fig_wf, width="stretch")
    st.caption("Yöntem: Dilim (SCADA) — her 10 dk dilimde Teorik − Fiili üretim kovalarla ayrıştırılır. Arıza sayfasındaki Olay Penceresi (Calculated) kaybından farklıdır.")


def render_monthly_table(df_daily_sub, df_scada, df_event, time_col, p_col, w_col, ev_time_col, dur_col, turbine_count, farm_rated_mw, availability_pct, fleet_monthly_df=None):
    """Aylık performans tablosunu ve saat hesaplamalarını vektörel hızla oluşturur."""
    render_section_header("📊 Santral Performans Özeti (Tablo)")

    run_col = resolve_run_counter_col(df_scada.columns) if (df_scada is not None and not df_scada.empty) else None

    missing_mask = pd.Series(dtype=bool)
    if fleet_monthly_df is not None and not fleet_monthly_df.empty:
        m_grp = fleet_monthly_df
        missing_mask = m_grp['Has_Missing_Data'].fillna(False).astype(bool) if 'Has_Missing_Data' in m_grp.columns else pd.Series(False, index=m_grp.index)
        ay_labels = _format_month_labels(m_grp['Month_Str'])
        ay_labels = [f"{lbl} *" if is_m else lbl for lbl, is_m in zip(ay_labels, missing_mask)]

        df_table = pd.DataFrame({
            'AY': ay_labels,
            'AKTİF SANTRAL': m_grp['Active_Plants'] if 'Active_Plants' in m_grp.columns else 0,
            'ÇALIŞMA SAATİ (h)': m_grp['Hours'],
            'AKTİF KAPASİTE (MW)': m_grp['Capacity_MW'],
            'Rüzgar Ortalaması (m/s)': m_grp['Wind_Mean'],
            'ÜRETİM (MWh)': m_grp['Prod_MWh'],
            'KAPASİTE FAKTÖRÜ (%)': m_grp['Capacity_Factor_Pct'],
            'Utility Availability (%)': m_grp['Availability_Pct']
        })
    elif not df_daily_sub.empty:
        from services.kpi_engine import compute_monthly_kpis
        _active_p = st.session_state.get('selected_plant', '')
        m_grp = compute_monthly_kpis(_active_p, df_daily_sub, capacity_mw=farm_rated_mw, df_scada=df_scada)
        missing_mask = m_grp['Has_Missing_Data'].fillna(False).astype(bool) if 'Has_Missing_Data' in m_grp.columns else pd.Series(False, index=m_grp.index)
        ay_labels = _format_month_labels(m_grp['Month_Str'])
        ay_labels = [f"{lbl} *" if is_m else lbl for lbl, is_m in zip(ay_labels, missing_mask)]

        df_table = pd.DataFrame({
            'AY': ay_labels,
            'ÇALIŞMA SAATİ (h)': m_grp['Hours'],
            'SANTRAL KAPASİTESİ (MW)': m_grp['Capacity_MW'],
            'Rüzgar Ortalaması (m/s)': m_grp['Wind_Mean'],
            'ÜRETİM (MWh)': m_grp['Prod_MWh'],
            'KAPASİTE FAKTÖRÜ (%)': m_grp['Capacity_Factor_Pct'],
            'Utility Availability (%)': m_grp['Availability_Pct']
        })
    elif not df_scada.empty and time_col in df_scada.columns:
        df_sc = df_scada.copy()
        df_sc['Month_Str'] = df_sc[time_col].dt.strftime('%Y-%m')

        df_sc[p_col] = pd.to_numeric(df_sc[p_col], errors='coerce').fillna(0.0).clip(lower=0.0)
        agg_dict = {p_col: 'sum'}
        if w_col and w_col in df_sc.columns:
            agg_dict[w_col] = 'mean'
        monthly_prod = df_sc.groupby('Month_Str').agg(agg_dict).reset_index()
        monthly_prod['Production (MWh)'] = (monthly_prod[p_col] * (10.0 / 60.0)) / 1000.0

        # Vektörel saat hesabı (N x M taraması yerine tek groupby aggregation)
        month_times = df_sc.groupby('Month_Str')[time_col].agg(['min', 'max']).reset_index()
        hours_arr = np.maximum(1.0, (month_times['max'] - month_times['min']).dt.total_seconds() / 3600.0 + (10.0 / 60.0))
        h_map = dict(zip(month_times['Month_Str'], hours_arr))

        monthly_prod['Hours'] = monthly_prod['Month_Str'].map(h_map).fillna(1.0)
        monthly_prod['Capacity Factor (%)'] = (monthly_prod['Production (MWh)'] / (farm_rated_mw * monthly_prod['Hours'])) * 100.0

        total_poss_farm_hrs = monthly_prod['Hours'] * turbine_count
        if run_col:
            m_run = df_sc.groupby('Month_Str')[run_col].sum() / 3600.0
            monthly_prod['Run_Hours'] = monthly_prod['Month_Str'].map(m_run).fillna(0.0)
            monthly_prod['Availability (%)'] = np.clip((monthly_prod['Run_Hours'] / total_poss_farm_hrs) * 100.0, 0, 100)
            df_monthly = monthly_prod
        elif not df_event.empty and ev_time_col and dur_col in df_event.columns:
            df_ev = df_event.copy()
            df_ev['Month_Str'] = df_ev[ev_time_col].dt.strftime('%Y-%m')
            dur_numeric = pd.to_numeric(df_ev[dur_col], errors='coerce').fillna(0)
            monthly_down = dur_numeric.groupby(df_ev['Month_Str']).sum().reset_index(name=dur_col)

            df_monthly = pd.merge(monthly_prod, monthly_down, on='Month_Str', how='left')
            df_monthly[dur_col] = df_monthly[dur_col].fillna(0)
            total_possible_mins = df_monthly['Hours'] * 60.0 * turbine_count
            df_monthly['Availability (%)'] = np.clip((1.0 - (df_monthly[dur_col] / total_possible_mins)) * 100.0, 0, 100)
        else:
            df_monthly = monthly_prod.copy()
            df_monthly['Availability (%)'] = availability_pct

        df_table = pd.DataFrame({
            'AY': _format_month_labels(df_monthly['Month_Str']),
            'ÇALIŞMA SAATİ (h)': df_monthly['Hours'],
            'SANTRAL KAPASİTESİ (MW)': farm_rated_mw,
            'Rüzgar Ortalaması (m/s)': df_monthly[w_col] if w_col and w_col in df_monthly.columns else float('nan'),
            'ÜRETİM (MWh)': df_monthly['Production (MWh)'],
            'KAPASİTE FAKTÖRÜ (%)': df_monthly['Capacity Factor (%)'],
            'Utility Availability (%)': df_monthly['Availability (%)']
        })
    else:
        df_table = pd.DataFrame()

    if not df_table.empty:
        has_any_missing = bool(missing_mask.any()) if not missing_mask.empty else False

        def _highlight_missing_rows(row):
            if has_any_missing and row.name < len(missing_mask) and bool(missing_mask.iloc[row.name]):
                return ['background-color: #fef3c7; color: #92400e; font-weight: 600;'] * len(row)
            return [''] * len(row)

        _tbl_fmt = {
            'ÇALIŞMA SAATİ (h)': "{:,.0f}",
            'SANTRAL KAPASİTESİ (MW)': "{:,.1f}",
            'AKTİF KAPASİTE (MW)': "{:,.1f}",
            'AKTİF SANTRAL': "{:,.0f}",
            'Rüzgar Ortalaması (m/s)': "{:,.2f}",
            'ÜRETİM (MWh)': "{:,.1f}",
            'KAPASİTE FAKTÖRÜ (%)': "%{:.2f}",
            'Utility Availability (%)': "%{:.2f}"
        }
        _tbl_fmt = {k: v for k, v in _tbl_fmt.items() if k in df_table.columns}
        styled_tbl = (
            df_table.style
            .format(_tbl_fmt)
            .apply(_highlight_missing_rows, axis=1)
            .set_properties(**{'border': '1px solid #e2e8f0'})
        )
        st.dataframe(styled_tbl, width="stretch", hide_index=True)
        if has_any_missing:
            st.caption("⚠️ * Sarı ile işaretlenen satırlarda eksik veri (SCADA / Aktif Güç) bulunduğu için eksik data kaynaklı hesaplamalar doğru sonuç vermeyebilir.")


def render_loss_breakdown(df_t_loss):
    """Türbin bazlı toplam kayıp ve underperformance loss grafiklerini ve detay tablolarını çizer."""
    render_section_header("⚡ Türbin Bazlı Toplam Kayıp Dağılımı (Total Loss - MWh)")

    total_farm_loss = df_t_loss['Total_Loss_MWh'].sum()
    df_t_loss['Total_Loss_Share_Pct'] = (df_t_loss['Total_Loss_MWh'] / total_farm_loss * 100.0) if total_farm_loss > 0 else 0.0
    df_t_total_loss = df_t_loss.sort_values(by='Total_Loss_MWh', ascending=False).reset_index(drop=True)

    col_tloss_g1, col_tloss_g2 = st.columns([1.6, 1.4])
    with col_tloss_g1:
        def _arr(col_name: str) -> np.ndarray:
            if col_name in df_t_total_loss.columns:
                return np.maximum(0.0, pd.to_numeric(df_t_total_loss[col_name], errors='coerce').fillna(0.0).to_numpy(dtype=float))
            return np.zeros(len(df_t_total_loss), dtype=float)

        curtail_vals = _arr('Curtail_Loss_MWh')
        derate_vals = _arr('Derate_Loss_MWh')
        ev_down_vals = _arr('Down_Loss_MWh')
        major_vals = _arr('Major_Loss_MWh')
        underperf_vals = _arr('Underperf_MWh')
        routine_down_vals = np.maximum(0.0, ev_down_vals - major_vals)
        total_vals = _arr('Total_Loss_MWh')
        stack_top_vals = np.maximum(
            total_vals,
            routine_down_vals + curtail_vals + derate_vals + underperf_vals + major_vals,
        )
        bar_texts = [f"<b>{m:,.0f}</b> MWh" for m in total_vals]
        has_major_loss = bool((major_vals > 0.05).any())

        _custom_stack = np.stack((
            total_vals,
            major_vals,
            routine_down_vals,
            curtail_vals,
            derate_vals,
            underperf_vals,
            df_t_total_loss['Total_Loss_Share_Pct'].to_numpy(dtype=float),
        ), axis=-1)
        _hover_tpl = (
            "<b>Türbin: %{x}</b><br>"
            "Toplam Kayıp: <b>%{customdata[0]:,.1f} MWh</b><br>"
            "Majör Komponent Hasarı: <b>%{customdata[1]:,.1f} MWh</b><br>"
            "Türbin Arızası (Majör Hariç): %{customdata[2]:,.1f} MWh<br>"
            "YAT / Curtailment Kaybı: %{customdata[3]:,.1f} MWh<br>"
            "Dahili Kısıntı (Derate): %{customdata[4]:,.1f} MWh<br>"
            "Performans Kaybı: %{customdata[5]:,.1f} MWh<br>"
            "Santral Kaybındaki Payı: <b>%%{customdata[6]:.1f}</b><extra></extra>"
        )
        try:
            from utils.role_manager import can_view_financial_ptf as _cv_tb

            if bool(_cv_tb()):
                from services.ptf_service import load_ptf_hourly as _lp_tb

                _dfp_tb = _lp_tb()
                if _dfp_tb is not None and not getattr(_dfp_tb, "empty", True):
                    _avg_tb = float(_dfp_tb["price_usd"].mean())
                    _usd_tb = total_vals * _avg_tb
                    _custom_stack = np.column_stack([_custom_stack, _usd_tb])
                    _hover_tpl = (
                        "<b>Türbin: %{x}</b><br>"
                        "Toplam Kayıp: <b>%{customdata[0]:,.1f} MWh</b><br>"
                        "Majör Komponent Hasarı: <b>%{customdata[1]:,.1f} MWh</b><br>"
                        "Türbin Arızası (Majör Hariç): %{customdata[2]:,.1f} MWh<br>"
                        "YAT / Curtailment Kaybı: %{customdata[3]:,.1f} MWh<br>"
                        "Dahili Kısıntı (Derate): %{customdata[4]:,.1f} MWh<br>"
                        "Performans Kaybı: %{customdata[5]:,.1f} MWh<br>"
                        "Santral Kaybındaki Payı: <b>%%{customdata[6]:.1f}</b><br>PTF Karşılığı: <b>$%{customdata[7]:,.0f}</b><extra></extra>"
                    )
        except Exception:
            pass

        # Kırmızı (#dc2626) ve mavi (#0284c7) arasında net görsel ayrım sağlanan yüksek kontrastlı palet
        loss_series_specs = [
            ("Türbin Arızası (Majör Hariç)", routine_down_vals, "#dc2626"),
            ("Performans Kaybı", underperf_vals, "#eab308"),
            ("YAT / Curtailment Kaybı", curtail_vals, "#0284c7"),
            ("Dahili Kısıntı (Derate)", derate_vals, "#0f172a"),
            ("Majör Komponent Hasarı", major_vals, "#7c3aed"),
        ]

        fig_tloss_bar = go.Figure()
        for series_name, series_vals, series_color in loss_series_specs:
            fig_tloss_bar.add_trace(go.Bar(
                x=df_t_total_loss['Turbine'],
                y=series_vals,
                name=series_name,
                marker_color=series_color,
                customdata=_custom_stack,
                hovertemplate=_hover_tpl,
            ))

        # Yığılmış barların tam üstünde tek toplam MWh etiketi
        fig_tloss_bar.add_trace(go.Scatter(
            x=df_t_total_loss['Turbine'],
            y=stack_top_vals,
            mode="text",
            text=bar_texts,
            textposition="top center",
            textfont=dict(size=9.5, color="#1e293b"),
            showlegend=False,
            hoverinfo="skip",
        ))

        max_tloss_val = float(stack_top_vals.max()) if len(stack_top_vals) else 1000.0
        fig_tloss_bar.update_layout(
            title="<b>Türbin Bazlı Toplam Güç Kaybı (MWh Sıralı)</b>",
            barmode="stack",
            xaxis_title="Türbin (En Yüksek Kayıptan Düşüğe)",
            yaxis_title="Toplam Kayıp (MWh)",
            yaxis=dict(range=[0, max_tloss_val * 1.35]),
            height=450,
            margin=dict(t=85, b=40, l=40, r=20),
            showlegend=True,
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        )
        st.plotly_chart(fig_tloss_bar, width="stretch")

    with col_tloss_g2:
        n_top = min(7, len(df_t_total_loss))
        top7_tloss = df_t_total_loss.iloc[:n_top].copy()
        other_tloss_mwh = float(total_vals[n_top:].sum()) if len(total_vals) > n_top else 0.0

        pie_labels = list(top7_tloss['Turbine'])
        pie_values = list(total_vals[:n_top])
        pie_custom = [
            [
                float(major_vals[i]),
                float(routine_down_vals[i]),
                float(curtail_vals[i]),
                float(derate_vals[i]),
                float(underperf_vals[i]),
            ]
            for i in range(n_top)
        ]
        if other_tloss_mwh > 0:
            pie_labels.append("Diğer Türbinler")
            pie_values.append(other_tloss_mwh)
            pie_custom.append([
                float(major_vals[n_top:].sum()),
                float(routine_down_vals[n_top:].sum()),
                float(curtail_vals[n_top:].sum()),
                float(derate_vals[n_top:].sum()),
                float(underperf_vals[n_top:].sum()),
            ])

        tot_pie_sum = max(1e-9, sum(pie_values))
        pie_hovertexts = []
        for lbl, val, row_c in zip(pie_labels, pie_values, pie_custom):
            share_pct = (val / tot_pie_sum) * 100.0
            pie_hovertexts.append(
                f"<b>{lbl}</b><br>"
                f"Toplam Kayıp: <b>{val:,.1f} MWh</b> (Pay: %{share_pct:.1f})<br>"
                f"Majör Komponent Hasarı: <b>{row_c[0]:,.1f} MWh</b><br>"
                f"Türbin Arızası (Majör Hariç): {row_c[1]:,.1f} MWh<br>"
                f"YAT / Curtailment Kaybı: {row_c[2]:,.1f} MWh<br>"
                f"Dahili Kısıntı (Derate): {row_c[3]:,.1f} MWh<br>"
                f"Performans Kaybı: {row_c[4]:,.1f} MWh"
            )

        fig_tpie = go.Figure(go.Pie(
            labels=pie_labels,
            values=pie_values,
            hovertext=pie_hovertexts,
            hole=0.45,
            textinfo='label+percent',
            insidetextorientation='radial',
            marker=dict(colors=['#dc2626', '#ea580c', '#d97706', '#ca8a04', '#65a30d', '#16a34a', '#0891b2', '#94a3b8']),
            hovertemplate="%{hovertext}<extra></extra>",
        ))
        fig_tpie.update_layout(
            title="<b>Santral Toplam Kaybının Türbinlere Oransal Dağılımı (Pay %)</b>",
            height=450,
            margin=dict(t=60, b=40, l=20, r=20),
            legend=dict(orientation="v", x=1.02, y=0.5)
        )
        st.plotly_chart(fig_tpie, width="stretch")

    with st.expander("📂 Türbin Bazlı Toplam Kayıp Detay Tablosu (MWh & %)", expanded=False):
        has_curtail_col = 'Curtail_Loss_MWh' in df_t_total_loss.columns
        has_derate_col = 'Derate_Loss_MWh' in df_t_total_loss.columns
        has_major_col = has_major_loss and 'Major_Loss_MWh' in df_t_total_loss.columns and 'Routine_Down_Loss_MWh' in df_t_total_loss.columns

        if has_major_col:
            cols_pick = ['Turbine', 'Model', 'PC_No', 'Prod_MWh', 'Major_Loss_MWh', 'Routine_Down_Loss_MWh']
            col_names = ['Türbin', 'Model', 'PC No', 'Brüt Üretim (MWh)', 'Majör Hasar Kaybı (MWh)', 'Türbin Arızası Kaybı (MWh)']
        else:
            cols_pick = ['Turbine', 'Model', 'PC_No', 'Prod_MWh', 'Down_Loss_MWh']
            col_names = ['Türbin', 'Model', 'PC No', 'Brüt Üretim (MWh)', 'Arıza Kaybı (MWh)']

        if has_curtail_col:
            cols_pick.append('Curtail_Loss_MWh')
            col_names.append('YAT / Curtailment Kaybı (MWh)')
        if has_derate_col:
            cols_pick.append('Derate_Loss_MWh')
            col_names.append('Dahili Derate Kaybı (MWh)')
        cols_pick.extend(['Underperf_MWh', 'Total_Loss_MWh', 'Total_Loss_Share_Pct'])
        col_names.extend(['Saf Performans Kaybı (MWh)', 'Toplam Kayıp (MWh)', 'Santral Toplam Kaybı Payı (%)'])

        df_t_tloss_disp = df_t_total_loss[cols_pick].copy()
        df_t_tloss_disp.columns = col_names

        fmt_dict = {
            'Brüt Üretim (MWh)': "{:,.1f}",
            'Saf Performans Kaybı (MWh)': "{:,.1f}",
            'Toplam Kayıp (MWh)': "{:,.1f}",
            'Santral Toplam Kaybı Payı (%)': "%{:.1f}"
        }
        if has_major_col:
            fmt_dict['Majör Hasar Kaybı (MWh)'] = "{:,.1f}"
            fmt_dict['Türbin Arızası Kaybı (MWh)'] = "{:,.1f}"
        else:
            fmt_dict['Arıza Kaybı (MWh)'] = "{:,.1f}"
        if has_curtail_col:
            fmt_dict['YAT / Curtailment Kaybı (MWh)'] = "{:,.1f}"
        if has_derate_col:
            fmt_dict['Dahili Derate Kaybı (MWh)'] = "{:,.1f}"

        st.dataframe(
            df_t_tloss_disp.style.format(fmt_dict).set_properties(**{'border': '1px solid #e2e8f0'}),
            width="stretch",
            hide_index=True
        )
        st.caption("Yöntem: Dilim (SCADA) — her 10 dk dilimde Teorik − Fiili üretim kovalarla ayrıştırılır.")

    # -----------------------------------------------------------------
    # Underperformance Loss Kısmı
    # -----------------------------------------------------------------
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("⚡ Türbin Bazlı Underperformance Loss Dağılımı (MWh)")

    total_farm_underperf = df_t_loss['Underperf_MWh'].sum()
    df_t_loss['Loss_Share_Pct'] = (df_t_loss['Underperf_MWh'] / total_farm_underperf * 100.0) if total_farm_underperf > 0 else 0.0
    df_t_loss_sorted = df_t_loss.sort_values(by='Underperf_MWh', ascending=False).reset_index(drop=True)

    col_loss_g1, col_loss_g2 = st.columns([1.6, 1.4])
    with col_loss_g1:
        bar_colors_u = [
            '#ef4444' if r >= 400.0 else ('#f59e0b' if r >= 250.0 else '#0284c7')
            for r in df_t_loss_sorted['Underperf_MWh']
        ]
        bar_texts_u = [f"<b>{m:,.0f}</b> MWh<br>(%{d:.1f})" for m, d in zip(df_t_loss_sorted['Underperf_MWh'], df_t_loss_sorted['Dev_Pct'])]

        _up_hover = "<b>Türbin: %{x}</b><br>Underperformance Loss: <b>%{y:,.1f} MWh</b><br>Performans Sapma Oranı: <b>%%{customdata[0]:.1f}</b><br>Santral Kaybındaki Payı: <b>%%{customdata[1]:.1f}</b><br>Fiili Üretim: %{customdata[2]:,.1f} MWh<extra></extra>"
        _up_custom = np.stack((df_t_loss_sorted['Dev_Pct'], df_t_loss_sorted['Loss_Share_Pct'], df_t_loss_sorted['Prod_MWh']), axis=-1)
        try:
            from utils.role_manager import can_view_financial_ptf as _cv_up

            if bool(_cv_up()):
                from services.ptf_service import load_ptf_hourly as _lp_up

                _dfp_up = _lp_up()
                if _dfp_up is not None and not getattr(_dfp_up, "empty", True):
                    _avg_up = float(_dfp_up["price_usd"].mean())
                    _usd_up = df_t_loss_sorted['Underperf_MWh'].to_numpy(dtype=float) * _avg_up
                    _up_custom = np.column_stack([_up_custom, _usd_up])
                    _up_hover = "<b>Türbin: %{x}</b><br>Underperformance Loss: <b>%{y:,.1f} MWh</b><br>Performans Sapma Oranı: <b>%%{customdata[0]:.1f}</b><br>Santral Kaybındaki Payı: <b>%%{customdata[1]:.1f}</b><br>Fiili Üretim: %{customdata[2]:,.1f} MWh<br>PTF Karşılığı: <b>$%{customdata[3]:,.0f}</b><extra></extra>"
        except Exception:
            pass
        fig_loss_bar = go.Figure(go.Bar(
            x=df_t_loss_sorted['Turbine'],
            y=df_t_loss_sorted['Underperf_MWh'],
            marker_color=bar_colors_u,
            text=bar_texts_u,
            textposition="outside",
            textfont=dict(size=9.5),
            customdata=_up_custom,
            hovertemplate=_up_hover
        ))
        max_loss_val = df_t_loss_sorted['Underperf_MWh'].max() if not df_t_loss_sorted.empty else 500
        fig_loss_bar.update_layout(
            title="<b>Türbin Bazlı Performans Kaybı (MWh Sıralı)</b>",
            xaxis_title="Türbin (En Yüksek Kayıptan Düşüğe)",
            yaxis_title="Performans Kaybı (MWh)",
            yaxis=dict(range=[0, max_loss_val * 1.35]),
            height=430,
            margin=dict(t=50, b=40, l=40, r=20)
        )
        st.plotly_chart(fig_loss_bar, width="stretch")

    with col_loss_g2:
        top7_loss = df_t_loss_sorted.head(7).copy()
        other_loss_mwh = df_t_loss_sorted.iloc[7:]['Underperf_MWh'].sum() if len(df_t_loss_sorted) > 7 else 0.0

        pie_labels_u = list(top7_loss['Turbine'])
        pie_values_u = list(top7_loss['Underperf_MWh'])
        if other_loss_mwh > 0:
            pie_labels_u.append("Diğer Türbinler")
            pie_values_u.append(other_loss_mwh)

        _pie_u_usd = None
        try:
            from utils.role_manager import can_view_financial_ptf as _cv_upp

            if bool(_cv_upp()):
                from services.ptf_service import load_ptf_hourly as _lp_upp

                _dfp_upp = _lp_upp()
                if _dfp_upp is not None and not getattr(_dfp_upp, "empty", True):
                    _avg_upp = float(_dfp_upp["price_usd"].mean())
                    _pie_u_usd = [float(v) * _avg_upp for v in pie_values_u]
        except Exception:
            _pie_u_usd = None
        from calculators.financial_loss import format_usd as _fu_upp

        _tot_u = float(sum(pie_values_u)) or 0.0
        _pie_u_hovertexts = []
        for _lb_u, _vl_u, _ix_u in zip(pie_labels_u, pie_values_u, range(len(pie_labels_u))):
            _sh_u = (float(_vl_u) / _tot_u * 100.0) if _tot_u > 0 else 0.0
            _t_u = f"<b>{_lb_u}</b><br>Performans Kaybı: {float(_vl_u):,.1f} MWh<br>Pay: %{_sh_u:.1f}"
            if _pie_u_usd is not None:
                _t_u += f"<br>PTF Karşılığı: <b>{_fu_upp(float(_pie_u_usd[_ix_u]))}</b>"
            _pie_u_hovertexts.append(_t_u)

        fig_pie = go.Figure(go.Pie(
            labels=pie_labels_u,
            values=pie_values_u,
            hole=0.45,
            textinfo='label+percent',
            insidetextorientation='radial',
            marker=dict(colors=['#dc2626', '#ea580c', '#d97706', '#ca8a04', '#65a30d', '#16a34a', '#0891b2', '#94a3b8']),
            hovertext=_pie_u_hovertexts,
            hovertemplate="%{hovertext}<extra></extra>"
        ))
        fig_pie.update_layout(
            title="<b>Santral Performans Kaybının Türbinlere Oransal Dağılımı (Pay %)</b>",
            height=430,
            margin=dict(t=50, b=40, l=20, r=20),
            legend=dict(orientation="v", x=1.02, y=0.5)
        )
        st.plotly_chart(fig_pie, width="stretch")

    with st.expander("📂 Türbin Bazlı Underperformance Loss Detay Tablosu (MWh & %)", expanded=False):
        df_t_loss_display = df_t_loss_sorted.copy()
        # Vektörel durum ataması (np.select)
        conds = [
            df_t_loss_display['Dev_Pct'] >= 10.0,
            df_t_loss_display['Dev_Pct'] >= 7.0
        ]
        choices = [
            "🚨 Kritik Kayıp (>%10)",
            "⚠️ Orta Kayıp (%7-%10)"
        ]
        df_t_loss_display['Status'] = np.select(conds, choices, default="✅ Normal (<%7)")

        df_disp = df_t_loss_display[[
            'Turbine', 'Model', 'PC_No', 'Prod_MWh', 'Down_Loss_MWh',
            'Underperf_MWh', 'Exp_MWh', 'Dev_Pct', 'Loss_Share_Pct', 'Status'
        ]].copy()
        df_disp.columns = [
            'Türbin', 'Model', 'PC No', 'Fiili Üretim (MWh)', 'Arıza Kaybı (MWh)',
            'Underperformance Loss (MWh)', 'Possible Power (Calculated) (MWh)', 'Saf Sapma (%)',
            'Santral Kaybı Payı (%)', 'Durum'
        ]
        st.dataframe(
            df_disp.style.format({
                'Fiili Üretim (MWh)': "{:,.1f}",
                'Arıza Kaybı (MWh)': "{:,.1f}",
                'Underperformance Loss (MWh)': "{:,.1f}",
                'Possible Power (Calculated) (MWh)': "{:,.1f}",
                'Saf Sapma (%)': "%{:.2f}",
                'Santral Kaybı Payı (%)': "%{:.1f}"
            }).set_properties(**{'border': '1px solid #e2e8f0'}),
            width="stretch",
            hide_index=True
        )
        st.caption("Yöntem: Dilim (SCADA) — her 10 dk dilimde Teorik − Fiili üretim kovalarla ayrıştırılır.")


def render_turbine_ranking(df_daily_sub, df_scada, df_event, p_col, dur_col, period_hours_single, fleet_turbine_df=None):
    """Türbin bazlı üretim sıralaması ve emre amadelik grafiğini çizer."""
    render_section_header("📊 Türbin Bazlı Üretim Sıralaması (Yüksekten Düşüğe)")

    run_col = resolve_run_counter_col(df_scada.columns) if (df_scada is not None and not df_scada.empty) else None

    if fleet_turbine_df is not None and not fleet_turbine_df.empty:
        turb_summary = pd.DataFrame({
            'Turbine': fleet_turbine_df['Turbine'],
            'Prod_MWh': fleet_turbine_df['Production_MWh'],
            'Down_Hours': fleet_turbine_df['Downtime_Hours'],
            'Fault_Count': fleet_turbine_df['Fault_Count'],
            'Availability (%)': fleet_turbine_df['Availability_Pct'].fillna(100.0),
            'Model': fleet_turbine_df['Model'] if 'Model' in fleet_turbine_df.columns else '',
        }).sort_values(by='Prod_MWh', ascending=False).reset_index(drop=True)
    elif not df_daily_sub.empty:
        _prod_col = 'Prod_Clip_MWh' if 'Prod_Clip_MWh' in df_daily_sub.columns else 'Prod_MWh'
        agg_map = {
            _prod_col: 'sum',
            'Down_Hours': 'sum',
            'Fault_Count': 'sum'
        }
        t_rank = df_daily_sub.groupby('Turbine').agg(agg_map).reset_index()
        if _prod_col != 'Prod_MWh':
            t_rank = t_rank.rename(columns={_prod_col: 'Prod_MWh'})
        t_avail_df, _ = compute_hybrid_turbine_availability(df_daily_sub, df_scada, period_hours_single, run_col=run_col)
        t_rank = pd.merge(t_rank, t_avail_df[['Turbine', 'Availability (%)'.replace(' (%)', '_Pct')]], on='Turbine', how='left')
        t_rank['Availability (%)'] = t_rank['Availability_Pct'].fillna(100.0)
        turb_summary = t_rank.sort_values(by='Prod_MWh', ascending=False).reset_index(drop=True)
    elif not df_scada.empty and 'Turbine' in df_scada.columns and p_col in df_scada.columns:
        df_t_prod = (df_scada[p_col].clip(lower=0.0).groupby(df_scada['Turbine']).sum() * (10.0 / 60.0) / 1000.0).reset_index(name='Prod_MWh')
        if not df_event.empty and dur_col in df_event.columns and 'Turbine' in df_event.columns:
            dur_numeric = pd.to_numeric(df_event[dur_col], errors='coerce').fillna(0)
            df_t_down = dur_numeric.groupby(df_event['Turbine']).sum().reset_index(name='Down_Min')
            df_t_count = df_event.groupby('Turbine').size().reset_index(name='Fault_Count')
        else:
            df_t_down = pd.DataFrame({'Turbine': df_t_prod['Turbine'], 'Down_Min': 0})
            df_t_count = pd.DataFrame({'Turbine': df_t_prod['Turbine'], 'Fault_Count': 0})

        turb_summary = pd.merge(df_t_prod, df_t_down, on='Turbine', how='left').fillna(0)
        turb_summary = pd.merge(turb_summary, df_t_count, on='Turbine', how='left').fillna(0)
        turb_summary['Down_Hours'] = turb_summary['Down_Min'] / 60.0
        if run_col and 'Turbine' in df_scada.columns:
            t_run = df_scada.groupby('Turbine')[run_col].sum() / 3600.0
            turb_summary['Run_Hours'] = turb_summary['Turbine'].map(t_run).fillna(0.0)
            turb_summary['Availability (%)'] = np.clip((turb_summary['Run_Hours'] / period_hours_single) * 100.0, 0, 100)
        else:
            turb_summary['Availability (%)'] = np.clip((1.0 - (turb_summary['Down_Hours'] / period_hours_single)) * 100.0, 0, 100)
        turb_summary = turb_summary.sort_values(by='Prod_MWh', ascending=False).reset_index(drop=True)
    else:
        turb_summary = pd.DataFrame()

    if turb_summary.empty:
        return

    # Model bazlı renklendirme (tüm santraller için güvenli metadata çözümü)
    _active_plant = st.session_state.get('selected_plant') or get_default_plant_id()
    _meta_all = st.session_state.get('turbine_metadata') or {}
    if not _meta_all or _active_plant not in _meta_all:
        try:
            from loaders.metadata_loader import load_turbine_metadata
            _meta_all = load_turbine_metadata() or {}
        except Exception:
            _meta_all = {}
    _plant_meta = _meta_all.get(_active_plant, {}) if isinstance(_meta_all, dict) else {}

    def _model_of(t):
        try:
            from loaders.metadata_loader import resolve_turbine_meta
            m = resolve_turbine_meta(_plant_meta, str(t)) or {}
            return str(m.get('model', '')).strip()
        except Exception:
            try:
                return str(_plant_meta.get(t, {}).get('model', '')).strip()
            except Exception:
                return ''

    if 'Model' not in turb_summary.columns:
        turb_summary['Model'] = turb_summary['Turbine'].map(_model_of)
    _unique_models = sorted([m for m in pd.unique(turb_summary['Model']) if str(m).strip()])
    _is_multi_model = len(_unique_models) > 1
    _MODEL_PALETTE = ["#38BDF8", "#FB9236", "#34D399", "#A78BFA", "#F472B6", "#94A3B8"]
    _model_color_map = {m: _MODEL_PALETTE[idx % len(_MODEL_PALETTE)] for idx, m in enumerate(_unique_models)}
    if _is_multi_model:
        _bar_colors = [_model_color_map.get(m, "#94A3B8") for m in turb_summary['Model']]
    else:
        _bar_colors = "#007BC0"

    # Vektörel bar etiketleri (iterrows yerine hızlı list comprehension)
    bar_annotations = [
        f"<b>{p:,.0f} MWh</b><br>%{a:.1f}<br>{d:,.0f}sa / {int(f)}a"
        for p, a, d, f in zip(turb_summary['Prod_MWh'], turb_summary['Availability (%)'], turb_summary['Down_Hours'], turb_summary['Fault_Count'])
    ]

    max_mwh = turb_summary['Prod_MWh'].max() if not turb_summary.empty else 1000
    if max_mwh <= 0:
        max_mwh = 1000

    fig_rank = make_subplots(specs=[[{"secondary_y": True}]])
    _single_bar_name = f"Toplam Üretim (MWh) — {_unique_models[0]}" if len(_unique_models) == 1 else "Toplam Üretim (MWh)"
    fig_rank.add_trace(
        go.Bar(
            x=turb_summary['Turbine'],
            y=turb_summary['Prod_MWh'],
            name=_single_bar_name,
            showlegend=not _is_multi_model,
            marker_color=_bar_colors,
            text=bar_annotations,
            textposition="outside",
            textfont=dict(size=10, color="#1e293b"),
            customdata=np.stack((turb_summary['Availability (%)'], turb_summary['Down_Hours'], turb_summary['Fault_Count'], turb_summary['Model'].values), axis=-1),
            hovertemplate="<b>Türbin: %{x}</b> (%{customdata[3]})<br>Toplam Üretim: %{y:,.1f} MWh<br>Utility Availability: %{customdata[0]:.2f}%<br>Toplam Duruş: %{customdata[1]:,.1f} saat<br>Arıza Sayısı: %{customdata[2]:,.0f} adet<extra></extra>"
        ),
        secondary_y=False
    )

    if _is_multi_model:
        for _name, _col in _model_color_map.items():
            fig_rank.add_trace(
                go.Scatter(
                    x=[None], y=[None],
                    mode="markers",
                    marker=dict(size=11, symbol="square", color=_col),
                    name=f"{_name} (Üretim MWh)",
                    hoverinfo="skip"
                ),
                secondary_y=False
            )

    fig_rank.add_trace(
        go.Scatter(
            x=turb_summary['Turbine'],
            y=turb_summary['Availability (%)'],
            name="Utility Availability (%)",
            mode="lines+markers",
            line=dict(color="#F47B20", width=3),
            marker=dict(size=8, color="#F47B20"),
            hovertemplate="<b>Türbin: %{x}</b><br>Utility Availability: %{y:.2f}%<extra></extra>"
        ),
        secondary_y=True
    )

    fig_rank.update_layout(
        title_text="Türbin Bazlı Üretim Sıralaması",
        legend=dict(orientation="h", yanchor="bottom", y=1.04, xanchor="right", x=1),
        margin=dict(t=80, b=50, l=50, r=50),
        height=600
    )
    fig_rank.update_xaxes(type='category', title_text="Türbin (Yüksek Üretimden Düşüğe)", tickangle=-45)
    fig_rank.update_yaxes(title_text="<b>Toplam Üretim</b> (MWh)", secondary_y=False, range=[0, max_mwh * 1.35])
    fig_rank.update_yaxes(title_text="<b>Utility Availability</b> (%)", secondary_y=True, range=[0, 115])

    st.plotly_chart(fig_rank, width="stretch")


def render_energy_balance_table(df_daily_sub, use_density):
    """Türbin bazlı underperformance vs overperformance enerji denge ve sapma tablosunu render eder."""
    if df_daily_sub.empty:
        return

    st.markdown("<div style='margin-top: 20px;'></div>", unsafe_allow_html=True)
    st.markdown("##### ⚖️ Türbin Bazlı Performans & Sapma Dengesi Tablosu (Underperformance vs. Overperformance)")

    up_col = 'Underperf_MWh_IEC' if use_density else 'Underperf_MWh'
    op_col = 'Overperf_MWh_IEC' if use_density else 'Overperf_MWh'
    dn_col = 'Down_Loss_MWh_IEC' if use_density else 'Down_Loss_MWh_Standart'
    if dn_col not in df_daily_sub.columns:
        dn_col = 'Down_Loss_MWh'
    curt_col = 'Curtail_Loss_MWh_IEC' if use_density else 'Curtail_Loss_MWh'
    if curt_col not in df_daily_sub.columns:
        curt_col = 'Curtail_Loss_MWh' if 'Curtail_Loss_MWh' in df_daily_sub.columns else None
    der_col = 'Derate_Loss_MWh_IEC' if use_density else 'Derate_Loss_MWh'
    if der_col not in df_daily_sub.columns:
        der_col = 'Derate_Loss_MWh' if 'Derate_Loss_MWh' in df_daily_sub.columns else None

    _bal_prod_col = 'Prod_Clip_MWh' if 'Prod_Clip_MWh' in df_daily_sub.columns else 'Prod_MWh'
    agg_spec = {
        _bal_prod_col: 'sum',
        dn_col: 'sum',
        up_col: 'sum'
    }
    if curt_col and curt_col in df_daily_sub.columns:
        agg_spec[curt_col] = 'sum'
    if der_col and der_col in df_daily_sub.columns:
        agg_spec[der_col] = 'sum'
    if op_col in df_daily_sub.columns:
        agg_spec[op_col] = 'sum'

    t_bal = df_daily_sub.groupby('Turbine').agg(agg_spec).reset_index()
    ren_map = {
        _bal_prod_col: 'Toplam Üretim (MWh)',
        dn_col: 'Arıza Kaybı (MWh)',
        up_col: 'Saf Underperformance (MWh)'
    }
    if curt_col and curt_col in t_bal.columns:
        ren_map[curt_col] = 'YAT/Curtailment Kaybı (MWh)'
    if der_col and der_col in t_bal.columns:
        ren_map[der_col] = 'Dahili Derate Kaybı (MWh)'
    if op_col in df_daily_sub.columns:
        ren_map[op_col] = 'Overperformance (MWh)'
    t_bal = t_bal.rename(columns=ren_map)

    if 'YAT/Curtailment Kaybı (MWh)' not in t_bal.columns:
        t_bal['YAT/Curtailment Kaybı (MWh)'] = 0.0
    if 'Dahili Derate Kaybı (MWh)' not in t_bal.columns:
        t_bal['Dahili Derate Kaybı (MWh)'] = 0.0
    if 'Overperformance (MWh)' not in t_bal.columns:
        t_bal['Overperformance (MWh)'] = 0.0

    t_bal['Net Çalışma Sapması (MWh)'] = t_bal['Saf Underperformance (MWh)'] - t_bal['Overperformance (MWh)']
    t_bal = t_bal.sort_values(by='Toplam Üretim (MWh)', ascending=False).reset_index(drop=True)

    fmt_bal = {
        'Toplam Üretim (MWh)': '{:,.1f}',
        'Arıza Kaybı (MWh)': '{:,.1f}',
        'YAT/Curtailment Kaybı (MWh)': '{:,.1f}',
        'Dahili Derate Kaybı (MWh)': '{:,.1f}',
        'Saf Underperformance (MWh)': '{:,.1f}',
        'Overperformance (MWh)': '{:,.1f}',
        'Net Çalışma Sapması (MWh)': '{:+,.1f}'
    }

    st.dataframe(
        t_bal.style.format(fmt_bal),
        width="stretch",
        hide_index=True
    )
    st.caption("Yöntem: Dilim (SCADA) — her 10 dk dilimde Teorik − Fiili üretim kovalarla ayrıştırılır.")


