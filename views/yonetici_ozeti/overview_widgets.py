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
import textwrap

from theme import render_section_header, render_metric_card
from data_processor import format_duration_hms
import logging
logger = logging.getLogger(__name__)

MONTH_NAMES = {
    '01': 'OCAK', '02': 'ŞUBAT', '03': 'MART', '04': 'NİSAN', '05': 'MAYIS', '06': 'HAZİRAN',
    '07': 'TEMMUZ', '08': 'AĞUSTOS', '09': 'EYLÜL', '10': 'EKİM', '11': 'KASIM', '12': 'ARALIK'
}



from views.yonetici_ozeti.kpi_and_context import _natural_sort_key, _get_turbine_rated_mw

@st.dialog("Türbin Bazlı Performans Tablosu", width="large")
def show_turbine_cards_popup(df_daily_sub, df_scada, df_event, period_hours, pc_mapping, pc_curves, fleet_turbine_df=None):
    """Tüm türbinlerin performans kutucuklarını modal içinde vektörel hızla render eder."""
    st.markdown("<h4 style='margin-top:0px;'>Tüm Türbinlerin Performans Kutucukları</h4>", unsafe_allow_html=True)

    run_col = resolve_run_counter_col(df_scada.columns) if (df_scada is not None and not df_scada.empty) else None

    if fleet_turbine_df is not None and not fleet_turbine_df.empty:
        df_popup = fleet_turbine_df.sort_values(
            by=['Plant_Short', 'Raw_Turbine'] if 'Plant_Short' in fleet_turbine_df.columns and 'Raw_Turbine' in fleet_turbine_df.columns else ['Turbine']
        ).reset_index(drop=True)
    elif not df_daily_sub.empty:
        from services.kpi_engine import compute_turbine_kpis
        _active_p = st.session_state.get('selected_plant', '')
        t_grp = compute_turbine_kpis(
            _active_p, df_daily_sub, use_density=True, df_scada=df_scada,
            pc_mapping=pc_mapping, pc_curves=pc_curves,
        )
        sorted_indices = sorted(range(len(t_grp)), key=lambda i: _natural_sort_key(t_grp.loc[i, 'Turbine']))
        df_popup = t_grp.iloc[sorted_indices].reset_index(drop=True)
    else:
        turbines = sorted(df_scada['Turbine'].unique().tolist(), key=_natural_sort_key)
        t_records = []
        for t_code in turbines:
            df_t = df_scada[df_scada['Turbine'] == t_code]
            if df_t.empty:
                continue
            p_c = next((c for c in df_t.columns if any(k in c.lower() for k in ['power', 'güç', 'guc'])), df_t.columns[0])
            w_c = next((c for c in df_t.columns if any(k in c.lower() for k in ['wind', 'rüzgar', 'hız', 'hiz'])), df_t.columns[1])

            prod_mwh = (df_t[p_c].clip(lower=0).sum() * (10.0 / 60.0)) / 1000.0
            mean_wind = float(df_t[w_c].mean()) if w_c in df_t.columns else 0.0
            t_rated_mw = _get_turbine_rated_mw(t_code, pc_mapping, pc_curves)

            downtime_hours = 0.0
            if not df_event.empty and 'Turbine' in df_event.columns and 'Duration (Min)' in df_event.columns:
                df_ev_t = df_event[df_event['Turbine'] == t_code]
                downtime_hours = float(pd.to_numeric(df_ev_t['Duration (Min)'], errors='coerce').fillna(0).sum() / 60.0)

            if run_col and run_col in df_t.columns:
                t_run_hours = float(df_t[run_col].fillna(0).sum() / 3600.0)
                avail_pct = max(0.0, min(100.0, (t_run_hours / period_hours) * 100.0)) if period_hours > 0 else 100.0
            else:
                avail_pct = max(0.0, min(100.0, (1.0 - (downtime_hours / period_hours)) * 100.0)) if period_hours > 0 else 100.0

            cap_factor = max(0.0, min(100.0, (prod_mwh / (t_rated_mw * period_hours)) * 100.0)) if (t_rated_mw * period_hours) > 0 else 0.0

            t_records.append({
                "Turbine": t_code,
                "Availability_Pct": avail_pct,
                "Downtime_Hours": downtime_hours,
                "Capacity_Factor_Pct": cap_factor,
                "Production_MWh": prod_mwh,
                "Mean_Wind": mean_wind
            })
        df_popup = pd.DataFrame(t_records)

    cols_per_row = 4
    records = df_popup.to_dict('records')

    for i in range(0, len(records), cols_per_row):
        row_items = records[i:i+cols_per_row]
        cols = st.columns(cols_per_row)

        for idx, r in enumerate(row_items):
            with cols[idx]:
                av_val = r['Availability_Pct']
                if av_val >= 97.0:
                    card_bg, card_border, card_top, badge_bg, badge_fg, badge_border, status_icon = "linear-gradient(180deg, #f0fdf4 0%, #ffffff 55px)", "#86efac", "#16a34a", "#dcfce7", "#14532d", "#86efac", "🟢"
                elif av_val >= 95.0:
                    card_bg, card_border, card_top, badge_bg, badge_fg, badge_border, status_icon = "linear-gradient(180deg, #fffbeb 0%, #ffffff 55px)", "#fde68a", "#d97706", "#fef3c7", "#78350f", "#fde68a", "🟡"
                else:
                    card_bg, card_border, card_top, badge_bg, badge_fg, badge_border, status_icon = "linear-gradient(180deg, #fef2f2 0%, #ffffff 55px)", "#fca5a5", "#dc2626", "#fee2e2", "#991b1b", "#fca5a5", "🔴"

                if r['Downtime_Hours'] >= 50.0:
                    down_bg, down_border, down_border_left, down_lbl_col, down_val_col = "#fee2e2", "#fca5a5", "#dc2626", "#991b1b", "#b91c1c"
                else:
                    down_bg, down_border, down_border_left, down_lbl_col, down_val_col = "#f1f5f9", "#cbd5e1", "#64748b", "#475569", "#1e293b"

                card_html = textwrap.dedent(f"""
                <div style="background: {card_bg}; border: 1.5px solid {card_border}; border-top: 4.5px solid {card_top}; border-radius: 12px; padding: 14px 15px; margin-bottom: 16px; box-shadow: 0 4px 12px rgba(0,0,0,0.06);">
                    <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid rgba(0,0,0,0.06); padding-bottom: 8px; margin-bottom: 10px;">
                        <div style="display: flex; align-items: center; gap: 7px;">
                            <span style="font-size: 14px;">{status_icon}</span>
                            <span style="font-weight: 900; font-size: 17px; color: #0f172a; letter-spacing: -0.3px;">{r['Turbine']}</span>
                        </div>
                        <div style="background: {badge_bg}; border: 1.5px solid {badge_border}; padding: 3px 9px; border-radius: 7px; display: flex; align-items: center; gap: 5px; box-shadow: 0 1px 2px rgba(0,0,0,0.04);">
                            <span style="font-size: 9.5px; font-weight: 700; color: #475569; text-transform: uppercase;">Emr:</span>
                            <span style="color: {badge_fg}; font-weight: 900; font-size: 13.5px;">%{av_val:.1f}</span>
                        </div>
                    </div>
                    <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 8px; font-size: 12px;">
                        <div style="background: #eff6ff; border: 1px solid #bfdbfe; border-left: 3.5px solid #007BC0; padding: 7px 9px; border-radius: 8px;">
                            <div style="color: #1e40af; font-size: 10px; font-weight: 700; text-transform: uppercase;">Üretim</div>
                            <div style="font-weight: 900; color: #0284c7; font-size: 14.5px; margin-top: 2px;">{r['Production_MWh']:,.1f} <span style="font-size: 10px; font-weight: 600;">MWh</span></div>
                        </div>
                        <div style="background: #fff7ed; border: 1px solid #fed7aa; border-left: 3.5px solid #F47B20; padding: 7px 9px; border-radius: 8px;">
                            <div style="color: #9a3412; font-size: 10px; font-weight: 700; text-transform: uppercase;">Kapasite Fak.</div>
                            <div style="font-weight: 900; color: #ea580c; font-size: 14.5px; margin-top: 2px;">%{r['Capacity_Factor_Pct']:.1f}</div>
                        </div>
                        <div style="background: {down_bg}; border: 1px solid {down_border}; border-left: 3.5px solid {down_border_left}; padding: 7px 9px; border-radius: 8px;">
                            <div style="color: {down_lbl_col}; font-size: 10px; font-weight: 700; text-transform: uppercase;">Duruş Süresi</div>
                            <div style="font-weight: 900; color: {down_val_col}; font-size: 14.5px; margin-top: 2px;">{format_duration_hms(r['Downtime_Hours'])}</div>
                        </div>
                        <div style="background: #f0fdfa; border: 1px solid #99f6e4; border-left: 3.5px solid #0d9488; padding: 7px 9px; border-radius: 8px;">
                            <div style="color: #115e59; font-size: 10px; font-weight: 700; text-transform: uppercase;">Ort. Rüzgar</div>
                            <div style="font-weight: 900; color: #0f766e; font-size: 14.5px; margin-top: 2px;">{r['Mean_Wind']:.1f} <span style="font-size: 10px; font-weight: 600;">m/s</span></div>
                        </div>
                    </div>
                </div>
                """).strip()
                st.markdown(card_html, unsafe_allow_html=True)


def render_executive_overview_widgets(metrics, df_daily_sub, df_scada, df_event, period_hours, pc_mapping, pc_curves, fleet_turbine_df=None):
    """
    Kullanıcının talep ettiği Seçenek 1 (Total Energy Losses by Categories) pasta grafiği
    ile Capacity Factor ve Availability yarı-dairesel gösterge kartlarını responsive olarak çizer.
    """
    c_btn1, c_btn2 = st.columns([3.8, 1.4])
    with c_btn1:
        st.markdown("<div style='padding-top: 6px;'><span style='font-size: 16px; font-weight: 800; color: #0f172a;'>⚡ Santral Performans, Kapasite ve Kayıp Özeti</span></div>", unsafe_allow_html=True)
    with c_btn2:
        if st.button("📊 Türbin Bazlı Performans Kartları (Aç)", width="stretch", type="primary"):
            show_turbine_cards_popup(
                df_daily_sub, df_scada, df_event, period_hours, pc_mapping, pc_curves,
                fleet_turbine_df=fleet_turbine_df,
            )

    st.markdown("<div style='margin-top: 4px; margin-bottom: 12px;'></div>", unsafe_allow_html=True)

    col_loss, col_cf, col_avail = st.columns([1.6, 1.0, 1.0])

    # 1. Total Energy Losses by Categories (Pasta / Donut Grafiği - Seçenek 1)
    with col_loss:
        with st.container(border=True):
            loss_data = []
            # Donut, KPI kartı ve Waterfall ile aynı Arıza Kaybı'nı çizer
            # (Down_Loss = Event + Micro toplamı; micro ayrıca eklenmez).
            down_tot = float(metrics.get('total_lost_mwh', 0.0))
            if down_tot > 0.05:
                loss_data.append(('Arıza Duruşları (Unavailability)', down_tot, '#e11d48'))

            under = float(metrics.get('total_underperf_mwh', 0.0))
            if under > 0.05:
                loss_data.append(('Performans Kaybı', under, '#eab308'))

            curt = float(metrics.get('total_curtail_mwh', 0.0))
            c_down = float(metrics.get('curtail_down_mwh', 0.0))
            c_der = float(metrics.get('curtail_derate_mwh', 0.0))
            yat_tot = (c_down + c_der) if (c_down + c_der) > 0.05 else curt
            if yat_tot > 0.05:
                loss_data.append(('YAT & Şebeke Kısıntısı', yat_tot, '#ea580c'))

            der = float(metrics.get('total_derate_mwh', 0.0))
            if der > 0.05:
                loss_data.append(('Dahili Derate', der, '#0f172a'))

            if loss_data:
                labels = [item[0] for item in loss_data]
                values = [item[1] for item in loss_data]
                colors = [item[2] for item in loss_data]
                tot_l = sum(values)
                _pie_usd = None
                try:
                    from utils.role_manager import can_view_financial_ptf as _cv_pie

                    if bool(_cv_pie()):
                        from services.ptf_service import load_ptf_hourly as _lp_pie

                        _dfp_pie = _lp_pie()
                        if _dfp_pie is not None and not getattr(_dfp_pie, "empty", True):
                            _avg_pie = float(_dfp_pie["price_usd"].mean())
                            _pie_usd = [float(v) * _avg_pie for v in values]
                except Exception:
                    _pie_usd = None
                from calculators.financial_loss import format_usd as _fu_pie

                _pie_hovertexts = []
                for _lb, _vl, _ix in zip(labels, values, range(len(labels))):
                    _sh = (float(_vl) / tot_l * 100.0) if tot_l > 0 else 0.0
                    _t = f"<b>{_lb}</b><br>Kayıp: {float(_vl):,.1f} MWh<br>Payı: %{_sh:.1f}"
                    if _pie_usd is not None:
                        _t += f"<br>PTF Karşılığı: <b>{_fu_pie(float(_pie_usd[_ix]))}</b>"
                    _pie_hovertexts.append(_t)

                fig_pie = go.Figure(go.Pie(
                    labels=labels,
                    values=values,
                    hole=0.35,
                    marker=dict(colors=colors, line=dict(color='#ffffff', width=2)),
                    textinfo='value',
                    texttemplate='%{value:,.0f} MWh',
                    hovertext=_pie_hovertexts,
                    hovertemplate="%{hovertext}<extra></extra>",
                    textposition='inside',
                    insidetextorientation='radial'
                ))
                fig_pie.update_layout(
                    title=dict(
                        text=f"<b>Total Energy Losses by Categories</b> <span style='font-size:11px; color:#64748b; font-weight:normal;'>(Toplam: {tot_l:,.0f} MWh)</span>",
                        font=dict(size=13.5, color='#1e293b'),
                        x=0.01,
                        y=0.97
                    ),
                    margin=dict(l=5, r=5, t=35, b=5),
                    height=240,
                    showlegend=True,
                    legend=dict(
                        orientation="v",
                        yanchor="middle",
                        y=0.5,
                        xanchor="left",
                        x=1.01,
                        font=dict(size=10.5, color='#475569')
                    ),
                    paper_bgcolor='rgba(0,0,0,0)',
                    plot_bgcolor='rgba(0,0,0,0)',
                    font=dict(family='Inter, sans-serif')
                )
                st.plotly_chart(fig_pie, width="stretch", config={'displayModeBar': True, 'modeBarButtonsToRemove': ['select2d', 'lasso2d']})
            else:
                st.info("Seçili dönemde kayıtlı enerji kaybı bulunmuyor.")

    # 2. Capacity Factor Gauge
    with col_cf:
        with st.container(border=True):
            cf_val = float(metrics.get('capacity_factor_pct', 0.0))
            cf_color = '#16a34a' if cf_val >= 40.0 else ('#d97706' if cf_val >= 25.0 else '#dc2626')

            fig_cf = go.Figure(go.Indicator(
                mode='gauge+number',
                value=cf_val,
                number={'suffix': '%', 'font': {'size': 26, 'color': cf_color, 'family': 'Inter, sans-serif'}},
                title={'text': "<b>Capacity Factor</b> <span style='font-size:12px; color:#0284c7;' title='Dönemsel üretim / kurulu güç'>ℹ️</span>", 'font': {'size': 13.5, 'color': '#1e293b'}},
                gauge={
                    'axis': {'range': [0, 100], 'visible': False},
                    'bar': {'color': cf_color, 'thickness': 0.65},
                    'bgcolor': '#f1f5f9',
                    'borderwidth': 0,
                    'steps': [
                        {'range': [0, 25], 'color': '#fee2e2'},
                        {'range': [25, 40], 'color': '#fef3c7'},
                        {'range': [40, 100], 'color': '#dcfce7'}
                    ]
                }
            ))
            fig_cf.update_layout(
                margin=dict(l=15, r=15, t=35, b=10),
                height=240,
                paper_bgcolor='rgba(0,0,0,0)',
                plot_bgcolor='rgba(0,0,0,0)',
                font=dict(family='Inter, sans-serif')
            )
            st.plotly_chart(fig_cf, width="stretch", config={'displayModeBar': False})

    # 3. Availability Gauge
    with col_avail:
        with st.container(border=True):
            avail_val = float(metrics.get('availability_pct', 0.0))
            avail_src = metrics.get('availability_source', 'scada_counter')
            avail_color = '#16a34a' if avail_val >= 96.0 else ('#d97706' if avail_val >= 92.0 else '#dc2626')
            if avail_src == 'event_log':
                avail_title = "<b>Availability *</b> <span style='font-size:12px; color:#0284c7;' title='Run Hours sayacı yok — Event Log duruşlarından hesaplandı'>ℹ️</span>"
            elif avail_src == 'hybrid_scada_event':
                avail_title = "<b>Availability *</b> <span style='font-size:12px; color:#0284c7;' title='Karma OEM: Sayaçlı türbinlerde SCADA Run Hours, diğerlerinde Event Log kullanıldı'>ℹ️</span>"
            elif avail_src == 'active_power_fallback':
                avail_title = "<b>Availability *</b> <span style='font-size:12px; color:#0284c7;' title='Sayaç ve Event Log yok — üretim saati oranı'>ℹ️</span>"
            else:
                avail_title = "<b>Availability</b> <span style='font-size:12px; color:#0284c7;' title='Zaman bazlı emre amadelik'>ℹ️</span>"

            fig_av = go.Figure(go.Indicator(
                mode='gauge+number',
                value=avail_val,
                number={'suffix': '%', 'font': {'size': 26, 'color': avail_color, 'family': 'Inter, sans-serif'}},
                title={'text': avail_title, 'font': {'size': 13.5, 'color': '#1e293b'}},
                gauge={
                    'axis': {'range': [0, 100], 'visible': False},
                    'bar': {'color': avail_color, 'thickness': 0.65},
                    'bgcolor': '#f1f5f9',
                    'borderwidth': 0,
                    'steps': [
                        {'range': [0, 92], 'color': '#fee2e2'},
                        {'range': [92, 96], 'color': '#fef3c7'},
                        {'range': [96, 100], 'color': '#dcfce7'}
                    ]
                }
            ))
            fig_av.update_layout(
                margin=dict(l=15, r=15, t=35, b=10),
                height=240 if avail_src == 'scada_counter' else 212,
                paper_bgcolor='rgba(0,0,0,0)',
                plot_bgcolor='rgba(0,0,0,0)',
                font=dict(family='Inter, sans-serif')
            )
            st.plotly_chart(fig_av, width="stretch", config={'displayModeBar': False})
            if avail_src == 'event_log':
                st.caption("* Run Hours sayacı olmadığından Event Loglardan hesaplanmıştır.")
            elif avail_src == 'hybrid_scada_event':
                st.caption("* Karma OEM: Sayaçlı türbinlerde SCADA, diğerlerinde Event Log kullanılmıştır.")
            elif avail_src == 'active_power_fallback':
                st.caption("* Sayaç ve Event Log olmadığından üretim saatinden tahmin edilmiştir.")

    st.markdown("<div style='margin-bottom: 14px;'></div>", unsafe_allow_html=True)


def render_kpi_cards(metrics, df_daily_sub=None, df_event=None, start_date=None, end_date=None, use_density=True):
    """Temel KPI gösterge kartlarını responsive ve net hiyerarşik düzende çizer."""
    render_section_header("📈 Temel Performans Göstergeleri (KPI)")

    # --- PTF (USD) finansal katman (fail-closed, yalnızca yetkili) ---
    _ptf_allowed = False
    _df_ptf = None
    try:
        from utils.role_manager import can_view_financial_ptf as _cv_ptf

        _ptf_allowed = bool(_cv_ptf())
    except Exception:
        _ptf_allowed = False
    if _ptf_allowed:
        try:
            from views.components.upload_overlay import render_pending_action_result_modal as _render_ptf_modal

            _render_ptf_modal("_ptf_fetch_modal_result", dialog_title="PTF & Döviz Kuru Veri Güncelleme", close_key="btn_close_ptf_fetch_modal")
        except Exception:
            pass
        try:
            from services.ptf_service import load_ptf_hourly as _load_ptf

            _df_ptf = _load_ptf()
        except Exception:
            _df_ptf = None
        try:
            import pandas as _pd

            _ptf_empty = _df_ptf is None or getattr(_df_ptf, "empty", True)
            _ptf_last = (str(_pd.to_datetime(_df_ptf["ts"]).max())[:10] if not _ptf_empty and "ts" in getattr(_df_ptf, "columns", []) else None)
        except Exception:
            _ptf_empty = True
            _ptf_last = None

        def _run_ptf_fetch_with_overlay():
            _ov = st.empty()
            try:
                from views.components.upload_overlay import render_upload_overlay as _ru_ptf, set_action_result_modal as _set_ptf
                from services.ptf_service import format_ptf_update_modal_payload as _fmt_ptf, update_ptf_incremental as _upd_ptf

                _ru_ptf(
                    _ov,
                    "⏳ PTF ve Döviz Kuru Verileri Çekiliyor...",
                    "EPİAŞ Şeffaflık Platformu üzerinden saatlik PTF (TL / USD / EUR) verileri çekiliyor ve veritabanına kaydediliyor...",
                )
                _res = _upd_ptf()
                _st, _tt, _dd = _fmt_ptf(_res)
                _set_ptf("_ptf_fetch_modal_result", _st, _tt, detail=_dd)
            except Exception as _ex:
                try:
                    from views.components.upload_overlay import set_action_result_modal as _set_ptf_err

                    _set_ptf_err(
                        "_ptf_fetch_modal_result",
                        "error",
                        "PTF ve Kur Verileri Çekilemedi",
                        detail=f"Beklenmeyen hata: `{_ex}`",
                    )
                except Exception:
                    pass
            finally:
                try:
                    _ov.empty()
                except Exception:
                    pass
            st.rerun()

        try:
            from utils.role_manager import can_update_financial_ptf as _cu_ptf

            _ptf_can_update = bool(_cu_ptf())
        except Exception:
            _ptf_can_update = False
        if _ptf_empty:
            if _ptf_can_update:
                try:
                    if st.button("💲 PTF ve Kur Verilerini Çek", type="primary", key="kpi_ptf_fetch_btn", help="EPİAŞ saatlik PTF verisini indirir"):
                        _run_ptf_fetch_with_overlay()
                except Exception:
                    pass
        else:
            if _ptf_can_update:
                try:
                    _tip = f"Son veri: {_ptf_last}" if _ptf_last else "EPİAŞ saatlik PTF verisini günceller"
                    _hc, _bc = st.columns([9, 1.6])
                    with _bc:
                        if st.button("🔄 PTF & Kur Güncelle", key="kpi_ptf_refresh_btn", help=_tip):
                            _run_ptf_fetch_with_overlay()
                except Exception:
                    pass

    def _badge(title, mwh_val, kind="loss"):
        if not _ptf_allowed or _df_ptf is None or getattr(_df_ptf, "empty", True):
            return ""
        try:
            from calculators.financial_loss import (
                build_ptf_card_badge_html as _bb,
                compute_daily_mwh_ptf_usd as _cd,
                compute_period_ptf_usd as _cp,
            )

            _is_gain = (kind == "over")
            _info = None
            if df_daily_sub is not None and not getattr(df_daily_sub, "empty", True):
                _col_map = {
                    "possible": ["Possible_MWh_IEC", "Possible_MWh", "Theo_MWh_IEC", "Theo_MWh"],
                    "gross": ["Production_MWh", "Prod_Clip_MWh", "Prod_MWh"],
                    "total": None,
                    "major": None,
                    "fault": ["Down_Loss_MWh_IEC", "Down_Loss_MWh", "Down_Loss_MWh_Standart"],
                    "curt": ["Curtail_Loss_MWh_IEC", "Curtail_Loss_MWh", "Curtail_Loss_MWh_Standart"],
                    "derate": ["Derate_Loss_MWh_IEC", "Derate_Loss_MWh", "Derate_Loss_MWh_Standart"],
                    "under": ["Underperf_MWh_IEC", "Underperf_MWh", "Underperf_MWh_Standart"],
                    "over": ["Overperf_MWh_IEC", "Overperf_MWh", "Overperf_MWh_Standart"],
                }
                _cands = _col_map.get(kind)
                _use_col = None
                if _cands:
                    try:
                        _dcols = list(df_daily_sub.columns)
                    except Exception:
                        _dcols = []
                    if use_density:
                        _ordered = []
                        for _c in _cands:
                            if _c not in _ordered:
                                _ordered.append(_c)
                    else:
                        _ordered = [_c for _c in _cands if not _c.endswith("_IEC")] + [_c for _c in _cands if _c.endswith("_IEC")]
                    for _cand in _ordered:
                        if _cand in _dcols:
                            _use_col = _cand
                            break
                if _use_col:
                    try:
                        _info = _cd(df_daily_sub, _df_ptf, _use_col, date_col="Date" if "Date" in getattr(df_daily_sub, "columns", []) else list(df_daily_sub.columns)[0])
                    except Exception:
                        _info = None
            if _info is None:
                try:
                    _info = _cp(float(mwh_val or 0.0), _df_ptf, start_date, end_date)
                except Exception:
                    _info = {"usd": None, "avg_ptf_usd": None, "coverage_pct": 0.0, "mwh_total": float(mwh_val or 0.0), "method": "Dönem Ort. EPİAŞ PTF (USD)"}
            # Tutarlılık: kart MWh × günlük ağırlıklı Ort. PTF = USD birebir tutsun.
            try:
                _mv = float(mwh_val or 0.0)
                _avg = (_info or {}).get("avg_ptf_usd", None)
                _mt = (_info or {}).get("mwh_total", None)
                _avg_f = float(_avg) if _avg is not None and not pd.isna(_avg) else None
                if _avg_f is not None and _mt is not None:
                    try:
                        _mt_f = float(_mt)
                    except (TypeError, ValueError):
                        _mt_f = None
                    if _mt_f is None or abs(_mt_f - _mv) > 1e-9:
                        _info = dict(_info or {})
                        _info["usd"] = float(_mv * _avg_f)
                        _info["mwh_total"] = float(_mv)
            except Exception:
                pass
            from calculators.financial_loss import build_ptf_card_badge_html as _bb2

            return _bb2(title, float(mwh_val or 0.0), _info or {}, is_gain=_is_gain)
        except Exception:
            return ""

    curt_mwh = metrics.get('total_curtail_mwh', 0.0)
    c_down = metrics.get('curtail_down_mwh', 0.0)
    c_der = metrics.get('curtail_derate_mwh', 0.0)
    der_mwh = metrics.get('total_derate_mwh', 0.0)
    ev_down = metrics.get('total_event_down_mwh', metrics['total_lost_mwh'])
    micro_down = metrics.get('total_micro_down_mwh', 0.0)
    maj_mwh = float(metrics.get('total_major_down_mwh', 0.0))
    maj_cnt = int(metrics.get('total_major_down_count', 0))
    maj_hrs = float(metrics.get('total_major_down_hours', 0.0))
    routine_down_mwh = max(0.0, float(metrics['total_lost_mwh']) - maj_mwh)
    tot_loss_mwh = float(metrics.get('total_all_loss_mwh', metrics['total_lost_mwh'] + curt_mwh + der_mwh + metrics['total_underperf_mwh']))
    net_loss_mwh = float(metrics.get('total_net_loss_mwh', max(0.0, tot_loss_mwh - metrics['total_overperf_mwh'])))

    val_poss = metrics['total_possible_mwh'] if metrics.get('total_possible_mwh', 0.0) > 0 else (
        metrics['total_production_mwh'] + metrics['total_lost_mwh'] +
        curt_mwh + der_mwh + metrics['total_underperf_mwh']
    )
    loss_pct = (tot_loss_mwh / val_poss * 100.0) if val_poss > 0 else 0.0

    # Fizik bekçisi: hesap "çalıştı ama saçma üretti" ise kartları basmadan önce uyar.
    # Değerler değiştirilmez; yalnızca mühendislik uyarısı gösterilir (no-fudging).
    for _issue in (metrics.get('sanity_issues') or []):
        if _issue.get('code') == 'THEO_OEM_DIVERGENCE':
            continue
        if _issue.get('severity') == 'critical':
            st.error(_issue.get('message', ''))
        else:
            st.warning(_issue.get('message', ''))

    is_open_meteo_loss = metrics.get('loss_source') == 'event_open_meteo'
    if is_open_meteo_loss:
        st.info(
            "ℹ️ **SCADA Verisi Yok:** Seçili dönemde 10 dakikalık SCADA verisi bulunmadığı için "
            "Arıza & Majör Hasar Kaybı **Event Log + Open-Meteo** üzerinden, Emre Amadelik ise "
            "**Event Log duruş sürelerinden** hesaplanmıştır."
        )

    # 1. Satır: Potansiyel, Net Üretim, Toplam Kayıp, Majör Hasar, Türbin Arızası ve YAT (6 kart)
    cols_row1 = st.columns(6)
    with cols_row1[0]:
        render_metric_card("Possible Power", f"{val_poss:,.1f}", "MWh", "purple", subtitle="Kayıpsız teorik brüt potansiyel", badge_html=_badge("Possible Power", val_poss, kind="possible"))
    with cols_row1[1]:
        gross_val = metrics.get('total_gross_prod_mwh', metrics['total_production_mwh'])
        render_metric_card("Toplam Üretim (Brüt)", f"{gross_val:,.1f}", "MWh", "blue", subtitle="Türbin toplam brüt üretimi", badge_html=_badge("Toplam Üretim (Brüt)", gross_val, kind="gross"))
    with cols_row1[2]:
        render_metric_card(
            "Toplam Kayıp",
            f"{tot_loss_mwh:,.1f}",
            "MWh",
            "red" if tot_loss_mwh > 0 else "green",
            subtitle=f"Potansiyelin %{loss_pct:.1f}'i · Net: {net_loss_mwh:,.0f} MWh (Arıza + YAT + Derate + Performans)",
            badge_html=_badge("Toplam Kayıp", tot_loss_mwh, kind="total")
        )
    with cols_row1[3]:
        sub_maj = f"{maj_cnt} adet · {maj_hrs:,.0f} sa · Majör Komponent" if maj_mwh > 0 else "Dönemde majör hasar kaydı yok"
        render_metric_card(
            "Majör Hasar Kaybı",
            f"{maj_mwh:,.1f}",
            "MWh",
            "red" if maj_mwh > 0 else "green",
            subtitle=sub_maj,
            badge_html=_badge("Majör Hasar Kaybı", maj_mwh, kind="major")
        )
    with cols_row1[4]:
        sub_down = (
            "Majör hariç türbin arıza duruşları · Event Log + Open-Meteo"
            if is_open_meteo_loss
            else "Majör hariç türbin arıza duruşları · Dilim (SCADA)"
        )
        render_metric_card(
            "Arıza Duruş Kaybı",
            f"{routine_down_mwh:,.1f}",
            "MWh",
            "red" if routine_down_mwh > 0 else "green",
            subtitle=sub_down,
            badge_html=_badge("Arıza Duruş Kaybı", routine_down_mwh, kind="fault")
        )
    with cols_row1[5]:
        sub_text = f"Duruş (RCS): {c_down/1000.0:.2f} GWh · Kısıntı: {c_der/1000.0:.2f} GWh" if curt_mwh > 0 else "Talimat/Şebeke kısıntısı yok"
        sub_text += " · Dilim (SCADA)"
        render_metric_card(
            "YAT / Curtailment Kaybı",
            f"{curt_mwh:,.1f}",
            "MWh",
            "orange",
            subtitle=sub_text,
            badge_html=_badge("YAT / Curtailment Kaybı", curt_mwh, kind="curt")
        )

    # 2. Satır: Derate, Performans, Overperf, Toplam Duruş, Availability, Kapasite Faktörü (6 kart)
    cols_row2 = st.columns(6)
    with cols_row2[0]:
        sub_der = f"{der_mwh/1000.0:.2f} GWh (Talimat harici)" if der_mwh > 0 else "Dahili kısıntı yok"
        sub_der += " · Dilim (SCADA)"
        render_metric_card(
            "Derate (Kısıntı) Kaybı",
            f"{der_mwh:,.1f}",
            "MWh",
            "orange",
            subtitle=sub_der,
            badge_html=_badge("Derate (Kısıntı) Kaybı", der_mwh, kind="derate")
        )
    with cols_row2[1]:
        render_metric_card(
            "Performans Kaybı",
            f"{metrics['total_underperf_mwh']:,.1f}",
            "MWh",
            "orange" if metrics['total_underperf_mwh'] > 0 else "green",
            subtitle="Temiz çalışma güç eğrisi sapması · Dilim (SCADA)",
            badge_html=_badge("Performans Kaybı", metrics['total_underperf_mwh'], kind="under")
        )
    with cols_row2[2]:
        render_metric_card("Overperformance Gain", f"{metrics['total_overperf_mwh']:,.1f}", "MWh", "green", subtitle="Referans eğri üzeri üretim kazancı", badge_html=_badge("Overperformance Gain", metrics['total_overperf_mwh'], kind="over"))
    with cols_row2[3]:
        _down_h = float(metrics.get('total_downtime_hours', 0.0) or 0.0)
        _ext_h = float(metrics.get('external_grid_hours', 0.0) or 0.0)
        _tot_all_down_h = _down_h + _ext_h
        _sub_dur = (
            f"Arıza/Bakım: {_down_h:,.0f} + YAT/RCS: {_ext_h:,.0f} sa"
            if _ext_h > 0.1
            else "Günlük özet (olay süreleri günlere bölünür)"
        )
        render_metric_card("Toplam Duruş", f"{_tot_all_down_h:,.0f} Saat", "", "orange", subtitle=_sub_dur)
    with cols_row2[4]:
        avail_src = metrics.get('availability_source', 'scada_counter')
        if avail_src == 'event_log':
            render_metric_card("Utility Availability *", f"% {metrics['availability_pct']:.2f}", "", "green", subtitle="* Event Loglardan hesaplanmıştır")
        elif avail_src == 'hybrid_scada_event':
            render_metric_card("Utility Availability *", f"% {metrics['availability_pct']:.2f}", "", "green", subtitle="* Karma OEM (SCADA + Event Log)")
        elif avail_src == 'active_power_fallback':
            render_metric_card("Utility Availability *", f"% {metrics['availability_pct']:.2f}", "", "orange", subtitle="* Sayaç/Event yok — üretim saati oranı")
        else:
            render_metric_card("Utility Availability", f"% {metrics['availability_pct']:.2f}", "", "green", subtitle="SCADA çalışma zamanı oranı")
    with cols_row2[5]:
        cf_pct = metrics.get('capacity_factor_pct')
        farm_mw = metrics.get('farm_rated_mw', 0.0)
        if cf_pct is None:
            p_hrs = metrics.get('period_hours_single', 24.0)
            t_cnt = metrics.get('turbine_count', 1)
            est_mw = farm_mw if farm_mw > 0 else (t_cnt * 3.45)
            tot_cap = est_mw * p_hrs
            cf_pct = (metrics.get('total_production_mwh', 0.0) / tot_cap * 100.0) if tot_cap > 0 else 0.0
        sub_cf = f"Kurulu Güç: {farm_mw:.1f} MW" if farm_mw > 0 else "Kapasite kullanım oranı"
        render_metric_card("Kapasite Faktörü", f"% {cf_pct:.2f}", "", "teal", subtitle=sub_cf)


def render_methodology_guide(active_plant, date_str, metrics):
    """Metodoloji ve matematiksel hesaplama ilkeleri dokümantasyonunu çizer."""
    with st.expander("📚 Metodoloji & Matematiksel Hesaplama Detayları (Borusan EnBW Standartları)", expanded=False):
        st.markdown(r"""
### 1. ⚙️ Enerji & Duruş Bütünlüğü Prensibi (IEC 61400-26)
$$E_{\text{olası}} = E_{\text{brüt üretim}} + E_{\text{arıza/duruş}} + E_{\text{YAT/kısıntı}} + E_{\text{dahili derate}} + E_{\text{saf performans}} - E_{\text{overperf}}$$

---

### 2. 📐 Detaylı Metrik Formülleri
* **Brüt Üretim:** $E_{\text{brüt}} = \sum \max\left(0, P_{\text{aktif}}(t)\right) \times \left(\frac{10}{60 \times 1000}\right) \quad [\text{MWh}]$
* **IEC 61400-12-1 Hava Yoğunluğu Düzeltmesi:** $v_{\text{norm}} = v_{\text{scada}} \times \left(\frac{\rho}{1.225}\right)^{1/3}$
* **Possible Power (Calculated):** $E_{\text{olası}} = \sum \text{PowerCurve}(v_{\text{norm}}(t)) \times \left(\frac{10}{60 \times 1000}\right)$
* **Arıza / Duruş Kaybı:** Şebeke/talimat duruşları hariç, türbin arıza ve bakım anlarındaki üretim kaybı (*Majör Hasar + Rutin Arıza* olarak ayrıştırılır).
* **YAT / Curtailment Kaybı:** TEİAŞ/YAT talimat aralıklarındaki RCS durdurmaları ve harici aktif güç kısıntıları.
* **Derate (Kısıntı) Kaybı:** Talimat harici dahili/operasyonel sıcaklık, kablo ve türbin koruma kısıntıları.
* **Saf Performans Kaybı (Underperformance):** $E_{\text{saf}} = \sum_{t \in \text{Temiz Çalışma}} \max\left(0, P_{\text{Teorik}} - P_{\text{Fiili}}\right) \times \left(\frac{10}{60 \times 1000}\right)$
* **Overperformance Gain:** $E_{\text{overperf}} = \sum \max\left(0, P_{\text{Fiili}} - P_{\text{Teorik}}\right) \times \left(\frac{10}{60 \times 1000}\right)$
* **Utility Availability (Hibrit Motor):**
  - *Sayaçlı Türbinler (Vestas):* $A = \left(\frac{\sum (\text{Run Saati} + \text{YAT/RCS Saati})}{\text{Dönem Saati} \times N_{\text{türbin}}}\right) \times 100 \quad [\%]$
  - *Sayaçsız Türbinler (Gamesa, Siemens, Nordex, GE, vb.):* $A = \left(1 - \frac{\sum \text{Arıza/Bakım Duruş Saati}}{\text{Dönem Saati} \times N_{\text{türbin}}}\right) \times 100 \quad [\%]$
* **Kapasite Faktörü & Filo Ağırlıklandırması:**
  - *Tekil Santral:* $\text{CF} = \frac{E_{\text{brüt}}}{P_{\text{kurulu}} \times \text{Kapsanan Gün} \times 24} \times 100 \quad [\%]$
  - *Filo Modu:* $\text{CF}_{\text{filo}} = \frac{\sum_p E_{\text{brüt},p}}{\sum_p (P_{\text{kurulu},p} \times \text{Gün}_p \times 24)} \times 100$, $\quad A_{\text{filo}} = \frac{\sum_p H_{\text{emre amade},p}}{\sum_p (N_p \times \text{Gün}_p \times 24)} \times 100$
""")

        curt_disp = metrics.get('total_curtail_mwh', 0.0)
        c_down_disp = metrics.get('curtail_down_mwh', 0.0)
        c_der_disp = metrics.get('curtail_derate_mwh', 0.0)
        der_disp = metrics.get('total_derate_mwh', 0.0)
        maj_disp = float(metrics.get('total_major_down_mwh', 0.0) or 0.0)
        over_disp = float(metrics.get('total_overperf_mwh', 0.0) or 0.0)
        cf_disp = float(metrics.get('capacity_factor_pct', 0.0) or 0.0)

        st.markdown(f"""
---
### 3. 🎯 {active_plant} Saha Sayısal Doğrulama Özeti ({date_str})
* **Possible Power (Calculated):** `{metrics['total_possible_mwh']:,.1f} MWh`
* **Toplam Üretim (Brüt):** `{metrics['total_production_mwh']:,.1f} MWh` *(Kapasite Faktörü: `%{cf_disp:.2f}`)*
* **Arıza Duruş Kaybı (Toplam):** `{metrics['total_lost_mwh']:,.1f} MWh` *(Majör Hasar: `{maj_disp:,.1f} MWh` · {metrics['total_downtime_hours']:,.0f} saat duruş)*
* **YAT / Curtailment Kaybı:** `{curt_disp:,.1f} MWh` *({curt_disp/1000.0:.2f} GWh — Duruş: {c_down_disp/1000.0:.2f} GWh, Kısıntı: {c_der_disp/1000.0:.2f} GWh)*
* **Derate (Kısıntı) Kaybı (Talimat Harici):** `{der_disp:,.1f} MWh` *({der_disp/1000.0:.2f} GWh)*
* **Saf Performans Kaybı (Underperformance):** `{metrics['total_underperf_mwh']:,.1f} MWh`
* **Overperformance Gain:** `+{over_disp:,.1f} MWh`
* **Utility Availability:** `%{metrics['availability_pct']:.2f}`
""")


def render_major_downtimes_section(active_plant, start_date, end_date):
    """Yönetici Özeti ekranında ağır event.parquet yüklemeden doğrudan
    major_downtimes.db üzerinden seçili dönemdeki majör komponent duruşlarını gösterir."""
    try:
        from services.major_downtime_service import get_major_downtimes_summary_for_period
        df_maj = get_major_downtimes_summary_for_period(active_plant, start_date, end_date)
    except Exception as exc:
        logger.debug("Majör duruş özet bölümü atlandı: %s", exc)
        return

    if df_maj.empty:
        return

    st.markdown(
        "<div style='background: #fef2f2; border-left: 4px solid #dc2626; padding: 12px 16px; "
        "border-radius: 8px; margin: 14px 0 10px 0;'>"
        "<strong style='color: #991b1b; font-size: 14px;'>🛑 Majör Komponent Duruşları (Event Log Override Aktif)</strong>"
        "<div style='color: #7f1d1d; font-size: 12px; margin-top: 2px;'>"
        "Aşağıdaki arızalar İşletme Modülü Majör Duruş Listesi'nden doğrudan çekilmiştir ve "
        "ilgili tarih aralıklarındaki ham türbin event loglarını ezmektedir."
        "</div></div>",
        unsafe_allow_html=True,
    )
    c1, c2, c3 = st.columns(3)
    c1.metric("Dönemdeki Majör Duruş", f"{len(df_maj)} adet")
    c2.metric("Majör Duruş Süresi (Dönem İçi)", f"{df_maj['Dönem İçi Duruş (Saat)'].sum():,.1f} sa")
    c3.metric("Majör Kayıp Üretim (Dönem İçi)", f"{df_maj['Dönem İçi Kayıp (MWh)'].sum():,.1f} MWh")
    st.dataframe(df_maj, width="stretch", hide_index=True)


