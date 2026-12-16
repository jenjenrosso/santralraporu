import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go
from theme import inject_corporate_css, render_section_header, render_metric_card, render_horizontal_tabs
from data_processor import filter_and_clip_event_data, format_duration_hms, get_or_load_daily_summary
import logging
from config.plant_registry import get_default_plant_id
from navigation.sidebar import render_page_header_with_plant
logger = logging.getLogger(__name__)


def _build_raw_event_excel_bytes(df_event: pd.DataFrame, max_rows: int = 1_048_575) -> bytes:
    """Ham Event Log tablosunu yalnızca kullanıcı isteğiyle Excel (.xlsx) baytlarına çevirir.

    Sayısal süre/kayıp sütunları metne çevrilmeden korunur (Excel'de toplanabilir);
    timezone içeren tarih sütunları openpyxl uyumluluğu için naive yapılır.
    """
    import io

    export_df = df_event.iloc[:max_rows].copy() if len(df_event) > max_rows else df_event.copy()
    for col in export_df.columns:
        if isinstance(export_df[col].dtype, pd.DatetimeTZDtype):
            export_df[col] = export_df[col].dt.tz_localize(None)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        export_df.to_excel(writer, index=False, sheet_name="Ham_Event_Log")
    return buf.getvalue()


def _format_minutes_tr(mins):
    """Dakikayi okunabilir sure metnine cevirir (or. 1338 -> '22 sa 18 dk').

    Yalnizca gorunum katmaninda kullanilir; veri degismez.
    """
    try:
        total = int(round(float(mins)))
    except (TypeError, ValueError):
        return "—"
    if total < 0:
        total = 0
    d, rem = divmod(total, 1440)
    h, m = divmod(rem, 60)
    parts = []
    if d:
        parts.append(f"{d} g")
    if h:
        parts.append(f"{h} sa")
    if m or not parts:
        parts.append(f"{m} dk")
    return " ".join(parts)


def resolve_date_range(df_event, _df_scada):
    """Kullanıcının seçtiği veya veriden türetilen analiz tarih aralığını döner."""
    import datetime
    today = datetime.date.today()
    if 'global_start_date' in st.session_state and 'global_end_date' in st.session_state:
        return st.session_state['global_start_date'], st.session_state['global_end_date']
    if 'global_date_picker' in st.session_state and isinstance(st.session_state['global_date_picker'], (tuple, list)) and len(st.session_state['global_date_picker']) == 2:
        return st.session_state['global_date_picker'][0], st.session_state['global_date_picker'][1]

    if _df_scada is not None and not _df_scada.empty:
        t_col = [c for c in _df_scada.columns if pd.api.types.is_datetime64_any_dtype(_df_scada[c])]
        t_c = t_col[0] if t_col else _df_scada.columns[0]
        try:
            return pd.to_datetime(_df_scada[t_c]).min().date(), pd.to_datetime(_df_scada[t_c]).max().date()
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] resolve_date_range: %s", e)
    elif not df_event.empty and 'Timestamp' in df_event.columns:
        try:
            return pd.to_datetime(df_event['Timestamp']).min().date(), pd.to_datetime(df_event['Timestamp']).max().date()
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] resolve_date_range: %s", e)

    return today - datetime.timedelta(days=30), today


def render_downtime_kpis(df_event, dur_col, loss_col, has_loss, turb_col, g_start, g_end, _df_scada,
                       daily_toplam_durus=None, daily_kayip_mwh=None, kayip_subtitle=None,
                       durus_subtitle=None, kayip_title="Arıza Kaybı",
                       total_possible_farm_hours_override=None):
    """Toplam duruş, kayıp MWh, olay sayısı ve MTBF/MTTR KPI kartlarını render eder."""
    if daily_toplam_durus is not None:
        # Yönetici Özeti mantığı: günlük özet tablosunun Down_Hours toplamı
        toplam_durus = float(daily_toplam_durus)
        _durus_sub = durus_subtitle or "Günlük özet bazlı"
    else:
        toplam_durus = df_event[dur_col].sum() / 60.0 if dur_col in df_event.columns else 0.0
        _durus_sub = durus_subtitle or "OEM olay logu bazlı (pencereye taşanlar dahil)"
    if daily_kayip_mwh is not None:
        toplam_kayip_mwh = float(daily_kayip_mwh)
        kayip_sub = kayip_subtitle or "Kaynak: SCADA (günlük özet)"
    else:
        toplam_kayip_mwh = (df_event[loss_col].sum() / 1000.0) if has_loss and loss_col in df_event.columns else 0.0
        kayip_sub = kayip_subtitle or "Olay süresi × teorik güç"
    n_events = len(df_event)

    try:
        total_days = max(1, (g_end - g_start).days + 1)
    except Exception:
        total_days = 1
    period_hours_single = float(total_days * 24.0)

    if total_possible_farm_hours_override is not None and float(total_possible_farm_hours_override) > 0:
        total_farm_possible_hours = float(total_possible_farm_hours_override)
    else:
        _p_meta_turbs = (st.session_state.get('turbine_metadata', {}) or {}).get(st.session_state.get('selected_plant', ''), {}).get('turbines', [])
        n_turbines_total = len(_p_meta_turbs) if _p_meta_turbs else (_df_scada['Turbine'].nunique() if (_df_scada is not None and not _df_scada.empty and 'Turbine' in _df_scada.columns) else (df_event[turb_col].nunique() if turb_col in df_event.columns else 1))
        total_farm_possible_hours = period_hours_single * max(1, n_turbines_total)
    total_running_hours = max(0.0, total_farm_possible_hours - toplam_durus)

    farm_mtbf = (total_running_hours / n_events) if n_events > 0 else 0.0
    farm_mttr = (toplam_durus / n_events) if n_events > 0 else 0.0

    col_d1, col_d2, col_d3, col_d4, col_d5, col_d6 = st.columns(6)
    with col_d1:
        render_metric_card("Toplam Duruş Süresi", format_duration_hms(toplam_durus), "", "red", subtitle=_durus_sub)
    with col_d2:
        render_metric_card(kayip_title, f"{toplam_kayip_mwh:,.1f}", "MWh", "purple", subtitle=kayip_sub)
    with col_d3:
        render_metric_card("Toplam Olay", f"{n_events:,}", "adet", "orange")
    with col_d4:
        turb_cnt = df_event[turb_col].nunique() if turb_col in df_event.columns else 0
        render_metric_card("Etkilenen Türbin", f"{turb_cnt}", "adet", "blue")
    with col_d5:
        render_metric_card("MTBF (Arızalar Arası Ortalama Süre)", f"{farm_mtbf:,.1f}", "saat", "green")
    with col_d6:
        render_metric_card("MTTR (Ortalama Onarım Süresi)", f"{farm_mttr:,.1f}", "saat", "orange")


def render_category_distribution(df_event, dur_col, loss_col, has_loss, df_scada=None,
                               precomputed_categories=None):
    """Kategorilere göre duruş süreleri ve pasta grafiğini oluşturur.

    `Utility` altındaki YAT/RCS talimatları ile gerçek şebeke/diğer `Utility` olayları
    pasta grafiğinde ayrı dilimler (`Utility` ve `YAT / RCS (Talimat)`) olarak gösterilir.
    Yarasa Koruması ve Kuş Göçü duruşları yalnızca kırılım görünürlüğü için
    ayrıştırılır (Utility Emre Amadelik / toplam duruş hesaplarına dahildir).
    `precomputed_categories` verilirse (aynı `df_event` için önden hesaplanmış
    `split_utility_and_yat_categories` sonucu) yeniden hesaplanmaz.
    """
    if 'Category' not in df_event.columns or dur_col not in df_event.columns:
        return
    render_section_header("📊 Kategorilere Göre Duruş Süreleri ve Üretim Kaybı")

    from domain.enums import split_utility_and_yat_categories
    _cat_series = precomputed_categories
    try:
        if _cat_series is None or len(_cat_series) != len(df_event):
            raise ValueError("precomputed yok ya da uzunluk uyumsuz")
        if not isinstance(_cat_series, pd.Series):
            _cat_series = pd.Series(np.asarray(_cat_series), index=df_event.index)
    except Exception:
        _cat_series = split_utility_and_yat_categories(df_event, df_scada=df_scada)
    _df_pie = pd.DataFrame({
        'PieCategory': _cat_series.values,
        dur_col: pd.to_numeric(df_event[dur_col], errors='coerce').fillna(0.0).values,
    })
    agg_rules = {dur_col: 'sum'}
    if has_loss and loss_col in df_event.columns:
        _df_pie[loss_col] = pd.to_numeric(df_event[loss_col], errors='coerce').fillna(0.0).values
        agg_rules[loss_col] = 'sum'

    cat_dur = _df_pie.groupby('PieCategory').agg(agg_rules).reset_index().rename(columns={'PieCategory': 'Category'})
    cat_dur['Duration (Hours)'] = cat_dur[dur_col] / 60.0

    if has_loss and loss_col in cat_dur.columns:
        cat_dur['Lost (MWh)'] = cat_dur[loss_col] / 1000.0
        _tot_dur = float(cat_dur['Duration (Hours)'].sum()) or 0.0
        _cat_usd_map = {}
        try:
            from utils.role_manager import can_view_financial_ptf as _cv_cat

            if bool(_cv_cat()):
                from services.ptf_service import load_ptf_hourly as _lp_cat
                from calculators.financial_loss import compute_event_ptf_loss_usd as _ce_cat

                _dfp_cat = _lp_cat()
                if _dfp_cat is not None and not getattr(_dfp_cat, "empty", True) and "Time from" in df_event.columns and "Time to" in df_event.columns:
                    _ev_cat = df_event.copy()
                    _ev_cat["_ptf_mwh_tmp"] = pd.to_numeric(_ev_cat[loss_col], errors="coerce").fillna(0.0) / 1000.0
                    _ev_cat = _ev_cat.assign(PieCategory=_cat_series.values)
                    _ev_usd = _ce_cat(_ev_cat, _dfp_cat, "_ptf_mwh_tmp", start_col="Time from", end_col="Time to")
                    _cat_usd_map = pd.to_numeric(_ev_usd.groupby("PieCategory")["PTF_Loss_USD"].sum(), errors="coerce").fillna(0.0).to_dict()
        except Exception:
            _cat_usd_map = {}
        from calculators.financial_loss import format_usd as _fu_cat

        _cat_hovertexts = []
        for _, _r in cat_dur.iterrows():
            _pct = (float(_r['Duration (Hours)']) / _tot_dur * 100.0) if _tot_dur > 0 else 0.0
            _t = (f"<b>{_r['Category']}</b><br>Duruş Süresi: {float(_r['Duration (Hours)']):.1f} saat (%{_pct:.1f})"
                  f"<br>Kayıp Üretim: {float(_r['Lost (MWh)']):,.1f} MWh")
            if _r['Category'] in _cat_usd_map:
                _t += f"<br>PTF Kaybı: <b>{_fu_cat(float(_cat_usd_map.get(_r['Category'], 0.0)))}</b>"
            _cat_hovertexts.append(_t)
        fig1 = px.pie(cat_dur, values='Duration (Hours)', names='Category', title="Duruş Nedenleri Dağılımı")
        fig1.update_traces(hovertext=_cat_hovertexts, hovertemplate="%{hovertext}<extra></extra>")
    else:
        fig1 = px.pie(cat_dur, values='Duration (Hours)', names='Category', title="Duruş Nedenleri Dağılımı")

    st.plotly_chart(fig1, width="stretch")
    st.caption("ℹ️ Kategori kırılımı olay penceresi (Calculated Lost kWh — olay süresi × güç eğrisi) dağılımını gösterir; üstteki KPI kartı Yönetici Özeti ile birebir aynı SCADA dilim bazlı net arıza kaybıdır.")
    st.caption("ℹ️ `Yarasa Koruması (Bat Shield)` ve `Kuş Göçü Duruşu` dilimleri Utility Emre Amadelik kapsamında toplam duruşlara dahildir; yalnızca kırılım görünürlüğü için ayrıştırılmıştır.")


def render_turbine_downtime_and_loss(df_event, turb_col, dur_col, loss_col, has_loss, g_start, g_end,
                                     turbine_period_hours_map=None, ssot_avail_map=None):
    """Türbin bazlı duruş ve üretim kaybı grafikleri ile güvenilirlik matrisini render eder."""
    if turb_col not in df_event.columns or dur_col not in df_event.columns:
        return
    render_section_header("🔧 Türbin Bazlı Duruş Süreleri ve Üretim Kaybı")

    agg_rules_t = {dur_col: 'sum'}
    if has_loss and loss_col in df_event.columns:
        agg_rules_t[loss_col] = 'sum'

    turb_dur = df_event.groupby(turb_col).agg(agg_rules_t).reset_index()
    turb_dur['Duration (Hours)'] = turb_dur[dur_col] / 60.0

    try:
        total_days = max(1, (g_end - g_start).days + 1)
    except Exception:
        total_days = 1
    period_hours_single = float(total_days * 24.0)

    if has_loss and loss_col in turb_dur.columns:
        turb_dur['Lost (MWh)'] = turb_dur[loss_col] / 1000.0
        total_farm_lost_mwh = turb_dur['Lost (MWh)'].sum()
        turb_dur['Loss_Share_Pct'] = (turb_dur['Lost (MWh)'] / total_farm_lost_mwh * 100.0) if total_farm_lost_mwh > 0 else 0.0
        _fig2_hover = "<b>Türbin: %{x}</b><br>Toplam Duruş Süresi: <b>%{y:,.1f} saat</b><br>Arıza Kaynaklı Kayıp: <b>%{customdata[0]:,.1f} MWh</b> (%{customdata[1]:.1f})<extra></extra>"
        _fig2_cd = ['Lost (MWh)', 'Loss_Share_Pct']
        try:
            from utils.role_manager import can_view_financial_ptf as _cv_t2

            if bool(_cv_t2()):
                from services.ptf_service import load_ptf_hourly as _lp_t2
                from calculators.financial_loss import compute_event_ptf_loss_usd as _ce_t2

                _dfp_t2 = _lp_t2()
                if _dfp_t2 is not None and not getattr(_dfp_t2, "empty", True) and "Time from" in df_event.columns and "Time to" in df_event.columns:
                    _ev_t2 = df_event.copy()
                    _ev_t2["_ptf_mwh_tmp"] = pd.to_numeric(_ev_t2[loss_col], errors="coerce").fillna(0.0) / 1000.0
                    _ev_usd2 = _ce_t2(_ev_t2, _dfp_t2, "_ptf_mwh_tmp", start_col="Time from", end_col="Time to")
                    _ev_usd2["PTF_Loss_USD"] = pd.to_numeric(_ev_usd2["PTF_Loss_USD"], errors="coerce").fillna(0.0)
                    _t_usd2 = _ev_usd2.groupby(turb_col)["PTF_Loss_USD"].sum()
                    turb_dur["PTF_USD"] = turb_dur[turb_col].map(_t_usd2).fillna(0.0)
                    _fig2_cd = ['Lost (MWh)', 'Loss_Share_Pct', 'PTF_USD']
                    _fig2_hover = "<b>Türbin: %{x}</b><br>Toplam Duruş Süresi: <b>%{y:,.1f} saat</b><br>Arıza Kaynaklı Kayıp: <b>%{customdata[0]:,.1f} MWh</b> (%{customdata[1]:.1f})<br>PTF Kaybı: <b>$%{customdata[2]:,.0f}</b><extra></extra>"
        except Exception:
            pass

        turb_dur['_dur_label'] = [f"{d:,.0f} sa" if d > 0 else "" for d in turb_dur['Duration (Hours)']]
        fig2 = px.bar(
            turb_dur, x=turb_col, y='Duration (Hours)',
            text='_dur_label',
            custom_data=_fig2_cd,
            title="<b>Türbinlere Göre Toplam Duruş Süresi (Saat)</b>",
            color=turb_col
        )
        fig2.update_traces(
            textposition="outside",
            hovertemplate=_fig2_hover
        )
        max_dur_val = turb_dur['Duration (Hours)'].max() if not turb_dur.empty else 100
        fig2.update_layout(
            yaxis_title="Duruş Süresi (Saat)",
            xaxis_title="Türbin",
            yaxis=dict(range=[0, max_dur_val * 1.25]),
            margin=dict(t=40, b=20, l=20, r=20),
            showlegend=False
        )
        st.plotly_chart(fig2, width="stretch")

        st.markdown("<br>", unsafe_allow_html=True)
        loss_bar_texts = [f"<b>{m:,.1f}</b> MWh<br>(%{p:.1f})" if m > 0 else "" for m, p in zip(turb_dur['Lost (MWh)'], turb_dur['Loss_Share_Pct'])]
        max_loss_val = turb_dur['Lost (MWh)'].max() if not turb_dur.empty else 100

        _loss_cd = np.stack((turb_dur['Duration (Hours)'], turb_dur['Loss_Share_Pct']), axis=-1)
        _loss_hover = "<b>Türbin: %{x}</b><br>Arıza Kaynaklı Üretim Kaybı: <b>%{y:,.1f} MWh</b><br>Santral Arıza Kaybındaki Payı: <b>%%%{customdata[1]:.1f}</b><br>Duruş Süresi: %{customdata[0]:,.1f} saat<extra>Arıza Kaybı</extra>"
        try:
            from utils.role_manager import can_view_financial_ptf as _cv_tl

            if bool(_cv_tl()) and "PTF_USD" in turb_dur.columns:
                _loss_cd = np.column_stack([_loss_cd, turb_dur["PTF_USD"].to_numpy(dtype=float)])
                _loss_hover = "<b>Türbin: %{x}</b><br>Arıza Kaynaklı Üretim Kaybı: <b>%{y:,.1f} MWh</b><br>Santral Arıza Kaybındaki Payı: <b>%%%{customdata[1]:.1f}</b><br>Duruş Süresi: %{customdata[0]:,.1f} saat<br>PTF Kaybı: <b>$%{customdata[2]:,.0f}</b><extra>Arıza Kaybı</extra>"
        except Exception:
            pass
        fig_loss = go.Figure(go.Bar(
            x=turb_dur[turb_col],
            y=turb_dur['Lost (MWh)'],
            marker_color='#dc2626',
            text=loss_bar_texts,
            textposition='outside',
            textfont=dict(size=9.5, color='#991b1b'),
            customdata=_loss_cd,
            hovertemplate=_loss_hover
        ))
        fig_loss.update_layout(
            title="<b>⚡ Türbin Bazlı Arıza Kaynaklı Üretim Kaybı (Downtime Loss - MWh)</b>",
            xaxis_title="Türbin",
            yaxis_title="Arıza / Duruş Kaybı (MWh)",
            yaxis=dict(range=[0, max_loss_val * 1.35]),
            height=450,
            margin=dict(t=50, b=30, l=40, r=20)
        )
        st.plotly_chart(fig_loss, width="stretch")
        st.caption("ℹ️ Türbin bazlı kırılım olay penceresi (Calculated Lost kWh — olay süresi × güç eğrisi) değerleridir; üstteki santral toplamı Yönetici Özeti ile birebir aynı SCADA dilim bazlı net kayıptır.")
    else:
        fig2 = px.bar(turb_dur, x=turb_col, y='Duration (Hours)', title="<b>Türbinlere Göre Toplam Duruş (Saat)</b>", color=turb_col)
        st.plotly_chart(fig2, width="stretch")

    # Vektörel MTBF / MTTR Tablosu
    with st.expander("📋 Türbin Bazlı Güvenilirlik Matrisi (MTBF & MTTR)", expanded=False):
        ev_counts = df_event.groupby(turb_col).size().to_dict()
        df_rel = turb_dur.copy()
        df_rel['Event_Count'] = df_rel[turb_col].map(ev_counts).fillna(0).astype(int)
        if turbine_period_hours_map:
            t_per_hrs = df_rel[turb_col].astype(str).map(turbine_period_hours_map).fillna(period_hours_single).to_numpy(dtype=float)
            t_per_hrs = np.maximum(1e-6, t_per_hrs)
        else:
            t_per_hrs = np.full(len(df_rel), max(1e-6, period_hours_single), dtype=float)
        df_rel['Running_Hours'] = np.maximum(0.0, t_per_hrs - df_rel['Duration (Hours)'].to_numpy(dtype=float))
        df_rel['MTBF_Hours'] = np.where(df_rel['Event_Count'] > 0, df_rel['Running_Hours'] / df_rel['Event_Count'], t_per_hrs)
        df_rel['MTTR_Hours'] = np.where(df_rel['Event_Count'] > 0, df_rel['Duration (Hours)'] / df_rel['Event_Count'], 0.0)
        # SSOT hibrit availability varsa onu kullan; yoksa olay-penceresi yedeği.
        _ev_avail = np.clip((1.0 - (df_rel['Duration (Hours)'].to_numpy(dtype=float) / t_per_hrs)) * 100.0, 0, 100)
        if ssot_avail_map:
            df_rel['Availability_Pct'] = df_rel[turb_col].astype(str).map(ssot_avail_map).astype(float).fillna(pd.Series(_ev_avail, index=df_rel.index)).to_numpy(dtype=float)
        else:
            df_rel['Availability_Pct'] = _ev_avail

        df_rel = df_rel.sort_values(by='Lost (MWh)' if (has_loss and 'Lost (MWh)' in df_rel.columns) else 'Duration (Hours)', ascending=False).reset_index(drop=True)

        cols_show = [turb_col, 'Event_Count', 'Duration (Hours)', 'Lost (MWh)', 'MTBF_Hours', 'MTTR_Hours', 'Availability_Pct'] if (has_loss and 'Lost (MWh)' in df_rel.columns) else [turb_col, 'Event_Count', 'Duration (Hours)', 'MTBF_Hours', 'MTTR_Hours', 'Availability_Pct']
        df_rel_disp = df_rel[cols_show].copy()
        df_rel_disp.columns = ['Türbin', 'Arıza Sayısı', 'Toplam Duruş (Saat)', 'Arıza Kaybı (MWh)', 'MTBF (Arızalar Arası Ortalama Süre)', 'MTTR (Ortalama Onarım Süresi)', 'Utility Availability (%)'] if (has_loss and 'Lost (MWh)' in df_rel.columns) else ['Türbin', 'Arıza Sayısı', 'Toplam Duruş (Saat)', 'MTBF (Arızalar Arası Ortalama Süre)', 'MTTR (Ortalama Onarım Süresi)', 'Utility Availability (%)']

        fmt_dict = {
            'Arıza Sayısı': '{:,} adet',
            'Toplam Duruş (Saat)': '{:,.1f} sa',
            'MTBF (Arızalar Arası Ortalama Süre)': '{:,.1f} sa',
            'MTTR (Ortalama Onarım Süresi)': '{:,.2f} sa',
            'Utility Availability (%)': '%{:.2f}'
        }
        if has_loss and 'Arıza Kaybı (MWh)' in df_rel_disp.columns:
            fmt_dict['Arıza Kaybı (MWh)'] = '{:,.1f} MWh'

        st.dataframe(df_rel_disp.style.format(fmt_dict).set_properties(**{'border': '1px solid #e2e8f0'}), width="stretch", hide_index=True)
        if has_loss and 'Arıza Kaybı (MWh)' in df_rel_disp.columns:
            st.caption("Arıza Kaybı sütunu — Yöntem: Olay Penceresi (Calculated).")


def render_gantt_chart(df_event, all_turbines, df_scada=None, precomputed_categories=None):
    """Türbin bazlı çalışma ve arıza olayları Gantt zaman çizelgesini çizer.

    `precomputed_categories` aynı `df_event` için önden hesaplanmış
    `split_utility_and_yat_categories` sonucuysa (girdi `df_event` indeksine
    hizalanabilirse) yeniden hesaplanmaz; aksi halde eski fallback çalışır.
    """
    render_section_header("📅 Türbin Bazlı Arıza ve Duruş Zaman Çizelgesi (Gantt Chart)")
    st.caption("Türbinlerin seçili tarih aralığındaki çalışma ve arıza durumları. **Beyaz çubuklar normal çalışmayı**, **renkli bloklar arıza/duruş olaylarını** gösterir.")

    if not all_turbines:
        return

    if 'global_start_date' in st.session_state and 'global_end_date' in st.session_state:
        chart_start = pd.to_datetime(st.session_state['global_start_date'])
        chart_end = pd.to_datetime(st.session_state['global_end_date']) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
    else:
        chart_start = df_event['Time from'].min() if 'Time from' in df_event.columns and not df_event.empty else pd.Timestamp.now()
        chart_end = df_event['Time to'].max() if 'Time to' in df_event.columns and not df_event.empty else pd.Timestamp.now()

    df_bg = pd.DataFrame({
        'Turbine': all_turbines,
        'Start': chart_start,
        'Finish': chart_end,
        'Category': 'Normal Çalışma',
        'Event': '',
        'Event text': 'Arıza Yok (Üretimde)',
        'Duration': '—',
        'Lost kWh': 0,
        'Time from': chart_start,
        'Time to': chart_end
    })

    df_ev_gantt = df_event.copy()
    _gantt_ptf_ok = False
    if 'Time from' in df_ev_gantt.columns and 'Time to' in df_ev_gantt.columns:
        df_ev_gantt['Time from'] = pd.to_datetime(df_ev_gantt['Time from'], errors='coerce')
        df_ev_gantt['Time to'] = pd.to_datetime(df_ev_gantt['Time to'], errors='coerce')
        df_ev_gantt = df_ev_gantt.dropna(subset=['Time from', 'Time to'])
        df_ev_gantt = df_ev_gantt[(df_ev_gantt['Time to'] >= chart_start) & (df_ev_gantt['Time from'] <= chart_end)].copy()

        df_ev_gantt['Start'] = df_ev_gantt['Time from'].clip(lower=chart_start)
        df_ev_gantt['Finish'] = df_ev_gantt['Time to'].clip(upper=chart_end)
        df_ev_gantt = df_ev_gantt[df_ev_gantt['Finish'] > df_ev_gantt['Start']]

        for c in ['Event', 'Event text', 'Duration']:
            if c not in df_ev_gantt.columns:
                df_ev_gantt[c] = ''
        from services.kpi_engine import resolve_calculated_event_loss_col
        _gantt_lcol = resolve_calculated_event_loss_col(df_ev_gantt)
        if _gantt_lcol:
            df_ev_gantt['Lost kWh'] = pd.to_numeric(df_ev_gantt[_gantt_lcol], errors='coerce').fillna(0.0)
        else:
            df_ev_gantt['Lost kWh'] = 0.0

        # YAT/RCS + çevresel kırılım (Majör Komponent Hasarı satırları ham adını korur)
        # Varsa çağrıcının tek seferde hesapladığı kırılım kullanılır (indekse hizalanır).
        try:
            _g_split = None
            if precomputed_categories is not None:
                try:
                    _pc = precomputed_categories
                    if not isinstance(_pc, pd.Series):
                        _pc = pd.Series(np.asarray(_pc), index=df_event.index)
                    if len(_pc) == len(df_event):
                        _rs = _pc.reindex(df_ev_gantt.index)
                        if len(_rs) == len(df_ev_gantt) and not bool(_rs.isna().any()):
                            _g_split = _rs
                except Exception:
                    _g_split = None
            if _g_split is None:
                from domain.enums import split_utility_and_yat_categories as _split_gantt
                _g_split = _split_gantt(df_ev_gantt, df_scada=df_scada)
            if len(_g_split) == len(df_ev_gantt) and "Category" in df_ev_gantt.columns:
                _is_major_g = df_ev_gantt["Category"].astype(str).to_numpy(dtype=str) == "Majör Komponent Hasarı"
                df_ev_gantt.loc[~_is_major_g, "Category"] = _g_split.to_numpy(dtype=object)[~_is_major_g]
        except Exception:
            pass

        df_combo = pd.concat([df_bg, df_ev_gantt[['Turbine', 'Start', 'Finish', 'Category', 'Event', 'Event text', 'Duration', 'Lost kWh', 'Time from', 'Time to']]], ignore_index=True)
        _gantt_ptf_ok = False
        try:
            from utils.role_manager import can_view_financial_ptf as _cv_g

            _gantt_ptf_ok = bool(_cv_g())
        except Exception:
            _gantt_ptf_ok = False
        if _gantt_ptf_ok:
            try:
                from services.ptf_service import load_ptf_hourly as _lp_g
                from calculators.financial_loss import compute_event_ptf_loss_usd as _ce_g

                _dfp_g = _lp_g()
                if _dfp_g is not None and not getattr(_dfp_g, "empty", True):
                    _ev_g = df_ev_gantt.copy()
                    _ev_g["_ptf_mwh_g"] = pd.to_numeric(_ev_g["Lost kWh"], errors="coerce").fillna(0.0) / 1000.0
                    _ev_g = _ce_g(_ev_g, _dfp_g, "_ptf_mwh_g", start_col="Time from", end_col="Time to")
                    _usd_map = dict(zip(_ev_g.index.astype(str), pd.to_numeric(_ev_g["PTF_Loss_USD"], errors="coerce").fillna(0.0)))
                    # df_combo içindeki event satırlarını Time from/to eşleşmesiyle USD ile zenginleştir
                    _usd_list = []
                    for _, _r in df_combo.iterrows():
                        if str(_r.get("Category", "")) == "Normal Çalışma":
                            _usd_list.append(0.0)
                        else:
                            try:
                                _m = (_ev_g["Time from"] == _r.get("Time from")) & (_ev_g["Time to"] == _r.get("Time to")) & (_ev_g["Turbine"].astype(str) == str(_r.get("Turbine", "")))
                                _hit = _ev_g.loc[_m, "PTF_Loss_USD"]
                                _usd_list.append(float(pd.to_numeric(_hit, errors="coerce").fillna(0.0).iloc[0]) if not _hit.empty else 0.0)
                            except Exception:
                                _usd_list.append(0.0)
                    df_combo["PTF_USD"] = _usd_list
            except Exception:
                _gantt_ptf_ok = False
    else:
        df_combo = df_bg

    color_map = {
        'Normal Çalışma': '#ffffff',
        'Majör Komponent Hasarı': '#7F1D1D',
        'Manufacturer': '#dc2626',
        'Unscheduled maintenance': '#F47B20',
        'Utility': '#007BC0',
        'Owner': '#8b5cf6',
        'Scheduled maintenance': '#10b981',
        'Grid': '#0284c7',
        'YAT / RCS (Talimat)': '#0284c7',
        'Yarasa Koruması (Bat Shield)': '#0d9488',
        'Kuş Göçü Duruşu': '#eab308',
    }

    _gantt_custom = ['Category', 'Event', 'Event text', 'Duration', 'Lost kWh', 'Time from', 'Time to']
    try:
        if _gantt_ptf_ok and "PTF_USD" in df_combo.columns:
            _gantt_custom = ['Category', 'Event', 'Event text', 'Duration', 'Lost kWh', 'Time from', 'Time to', 'PTF_USD']
    except Exception:
        pass
    fig_gantt = px.timeline(
        df_combo,
        x_start='Start',
        x_end='Finish',
        y='Turbine',
        color='Category',
        color_discrete_map=color_map,
        category_orders={'Turbine': all_turbines[::-1]},
        custom_data=_gantt_custom
    )

    for trace in fig_gantt.data:
        trace.marker.line.color = '#cbd5e1'
        trace.marker.line.width = 0.5
        if trace.name == 'Normal Çalışma':
            trace.hoverinfo = 'skip'
            trace.hovertemplate = None
        else:
            try:
                _has_ptf_g = ("PTF_USD" in df_combo.columns)
                from utils.role_manager import can_view_financial_ptf as _cv_g2

                _has_ptf_g = bool(_has_ptf_g and _cv_g2())
            except Exception:
                _has_ptf_g = False
            if _has_ptf_g:
                trace.hovertemplate = (
                    '<b>Türbin: %{y}</b><br>'
                    '<b>Kategori:</b> %{customdata[0]}<br>'
                    '<b>Arıza:</b> %{customdata[1]} — %{customdata[2]}<br>'
                    '<b>Başlangıç:</b> %{customdata[5]|%d.%m.%Y %H:%M}<br>'
                    '<b>Bitiş:</b> %{customdata[6]|%d.%m.%Y %H:%M}<br>'
                    '<b>Süre:</b> %{customdata[3]}<br>'
                    '<b>Kayıp Üretim:</b> %{customdata[4]:,.0f} kWh<br>'
                    '<b>PTF Kaybı:</b> $%{customdata[7]:,.0f}'
                    '<extra></extra>'
                )
            else:
                trace.hovertemplate = (
                    '<b>Türbin: %{y}</b><br>'
                    '<b>Kategori:</b> %{customdata[0]}<br>'
                    '<b>Arıza:</b> %{customdata[1]} — %{customdata[2]}<br>'
                    '<b>Başlangıç:</b> %{customdata[5]|%d.%m.%Y %H:%M}<br>'
                    '<b>Bitiş:</b> %{customdata[6]|%d.%m.%Y %H:%M}<br>'
                    '<b>Süre:</b> %{customdata[3]}<br>'
                    '<b>Kayıp Üretim:</b> %{customdata[4]:,.0f} kWh'
                    '<extra></extra>'
                )

    fig_gantt.update_layout(
        barmode='overlay',
        hovermode='closest',
        bargap=0.15,
        height=max(550, len(all_turbines) * 22),
        xaxis=dict(title='Tarih / Saat', range=[chart_start, chart_end], gridcolor='#f1f5f9'),
        yaxis=dict(title='', gridcolor='#f8fafc', dtick=1),
        legend=dict(orientation='h', yanchor='bottom', y=1.02, xanchor='right', x=1, title=dict(text='')),
        plot_bgcolor='#ffffff',
        paper_bgcolor='#ffffff',
        margin=dict(l=60, r=20, t=30, b=40)
    )
    st.plotly_chart(fig_gantt, width="stretch")


def render_top5_analysis(df_event, turb_col, dur_col, fault_col, has_loss):
    """En sorunlu ilk 5 türbin ve ilk 5 arıza kodunun detaylı grafiklerini sunar."""
    render_section_header("🏆 En Sorunlu İlk 5 Türbin")
    col_t1, col_t2 = st.columns(2)

    if turb_col in df_event.columns:
        with col_t1:
            st.markdown("#### 🔢 Sayı Bazlı (En Çok Arıza Verenler)")
            turb_count = df_event[turb_col].value_counts().reset_index()
            turb_count.columns = [turb_col, 'Arıza Sayısı']
            top5_t_count = turb_count.head(5)
            fig_t1 = px.bar(top5_t_count, x=turb_col, y='Arıza Sayısı', text='Arıza Sayısı', color=turb_col)
            fig_t1.update_layout(margin=dict(t=20, b=20, l=20, r=20))
            st.plotly_chart(fig_t1, width="stretch")

        with col_t2:
            st.markdown("#### ⏱️ Süre Bazlı (En Çok Duranlar)")
            if dur_col in df_event.columns:
                turb_dur = df_event.groupby(turb_col)[dur_col].sum().reset_index()
                turb_dur['Duration (Hours)'] = turb_dur[dur_col] / 60.0
                turb_dur = turb_dur.sort_values(by='Duration (Hours)', ascending=False)
                top5_t_dur = turb_dur.head(5)
                dur_texts = [f"{x:.1f} sa" for x in top5_t_dur['Duration (Hours)']]
                fig_t2 = px.bar(top5_t_dur, x=turb_col, y='Duration (Hours)', text=dur_texts, color=turb_col)
                fig_t2.update_layout(margin=dict(t=20, b=20, l=20, r=20))
                st.plotly_chart(fig_t2, width="stretch")

    render_section_header("🛠️ En Kritik İlk 5 Arıza / Duruş Kodu")
    col_f1, col_f2 = st.columns(2)

    if not fault_col:
        st.info("ℹ️ Arıza kodu sütunu (Event text/Category) bulunamadı; Top-5 arıza kırılımı atlandı.")
    if fault_col:
        with col_f1:
            st.markdown("#### 🔢 Sayı Bazlı (En Sık Yaşanan Arızalar)")
            fault_count = df_event[fault_col].value_counts().reset_index()
            fault_count.columns = [fault_col, 'Tekrar Sayısı']
            top5_f_count = fault_count.head(5)

            fig_f1 = px.bar(top5_f_count, x='Tekrar Sayısı', y=fault_col, orientation='h', text='Tekrar Sayısı', color=fault_col)
            fig_f1.update_layout(yaxis={'categoryorder': 'total ascending'}, margin=dict(t=20, b=20, l=20, r=20))
            st.plotly_chart(fig_f1, width="stretch")

            st.markdown("##### 📌 Seçili Arızanın Türbin Dağılımı")
            sel_f1 = st.selectbox("Detayını Görmek İstediğiniz Arıza (Sayı Bazlı):", top5_f_count[fault_col].tolist(), key="sel_count")
            df_p1 = df_event[df_event[fault_col] == sel_f1]
            pie_data1 = df_p1.groupby(turb_col).size().reset_index(name='Sayı').sort_values(by='Sayı', ascending=False)

            if len(pie_data1) > 5:
                top5_p1 = pie_data1.head(5)
                others_cnt = pie_data1.iloc[5:]['Sayı'].sum()
                if others_cnt > 0:
                    others_df1 = pd.DataFrame([{turb_col: 'Diğer Türbinler', 'Sayı': others_cnt}])
                    pie_data1 = pd.concat([top5_p1, others_df1], ignore_index=True)

            fig_p1 = px.pie(pie_data1, values='Sayı', names=turb_col, hole=0.3)
            fig_p1.update_traces(texttemplate="%{label}<br>%{value} adet<br>%{percent}", textposition='auto')
            fig_p1.update_layout(margin=dict(t=20, b=20, l=20, r=20))
            st.plotly_chart(fig_p1, width="stretch")

        with col_f2:
            st.markdown("#### ⏱️ Süre Bazlı (En Çok Vakit Kaybettiren Arızalar)")
            if dur_col in df_event.columns:
                fault_dur = df_event.groupby(fault_col)[dur_col].sum().reset_index()
                fault_dur['Duration (Hours)'] = fault_dur[dur_col] / 60.0
                fault_dur = fault_dur.sort_values(by='Duration (Hours)', ascending=False)
                top5_f_dur = fault_dur.head(5)

                dur_texts_f = [f"{x:.1f} sa" for x in top5_f_dur['Duration (Hours)']]
                fig_f2 = px.bar(top5_f_dur, x='Duration (Hours)', y=fault_col, orientation='h', text=dur_texts_f, color=fault_col)
                fig_f2.update_layout(yaxis={'categoryorder': 'total ascending'}, margin=dict(t=20, b=20, l=20, r=20))
                st.plotly_chart(fig_f2, width="stretch")

                st.markdown("##### 📌 Seçili Arızanın Türbin Dağılımı")
                sel_f2 = st.selectbox("Detayını Görmek İstediğiniz Arıza (Süre Bazlı):", top5_f_dur[fault_col].tolist(), key="sel_dur")
                df_p2 = df_event[df_event[fault_col] == sel_f2]

                from services.kpi_engine import resolve_calculated_event_loss_col
                _pie2_lcol = resolve_calculated_event_loss_col(df_p2)
                if has_loss and _pie2_lcol:
                    pie_data2 = df_p2.groupby(turb_col).agg({dur_col: 'sum', _pie2_lcol: 'sum'}).reset_index()
                    pie_data2['Saat'] = pie_data2[dur_col] / 60.0
                    pie_data2['Lost (MWh)'] = pie_data2[_pie2_lcol] / 1000.0
                    pie_data2 = pie_data2.sort_values(by='Saat', ascending=False)

                    if len(pie_data2) > 5:
                        top5_p2 = pie_data2.head(5)
                        others_hrs = pie_data2.iloc[5:]['Saat'].sum()
                        others_loss = pie_data2.iloc[5:]['Lost (MWh)'].sum()
                        if others_hrs > 0:
                            others_df2 = pd.DataFrame([{turb_col: 'Diğer Türbinler', 'Saat': others_hrs, 'Lost (MWh)': others_loss}])
                            pie_data2 = pd.concat([top5_p2, others_df2], ignore_index=True)

                    fig_p2 = px.pie(pie_data2, values='Saat', names=turb_col, hole=0.3)
                    _p2_usd_map = {}
                    try:
                        from utils.role_manager import can_view_financial_ptf as _cv_p2

                        if bool(_cv_p2()):
                            from services.ptf_service import load_ptf_hourly as _lp_p2
                            from calculators.financial_loss import compute_event_ptf_loss_usd as _ce_p2

                            _dfp_p2 = _lp_p2()
                            if _dfp_p2 is not None and not getattr(_dfp_p2, "empty", True) and "Time from" in df_p2.columns and "Time to" in df_p2.columns:
                                _ev_p2 = df_p2.copy()
                                _ev_p2["_ptf_mwh_p2"] = pd.to_numeric(_ev_p2[_pie2_lcol], errors="coerce").fillna(0.0) / 1000.0
                                _ev_p2 = _ce_p2(_ev_p2, _dfp_p2, "_ptf_mwh_p2", start_col="Time from", end_col="Time to")
                                _ev_p2["PTF_Loss_USD"] = pd.to_numeric(_ev_p2["PTF_Loss_USD"], errors="coerce").fillna(0.0)
                                _tmap_p2 = _ev_p2.groupby(turb_col)["PTF_Loss_USD"].sum()
                                _p2_usd_map = pd.to_numeric(pie_data2[turb_col].map(_tmap_p2), errors="coerce").fillna(0.0).to_dict()
                                # "Diğer Türbinler" satırı için grup dışı kalanların toplamı
                                try:
                                    _known_t = set(pie_data2[turb_col].tolist()) - {"Diğer Türbinler"}
                                    _other_usd = float(_ev_p2.loc[~_ev_p2[turb_col].isin(list(_known_t)), "PTF_Loss_USD"].sum())
                                    if "Diğer Türbinler" in pie_data2[turb_col].tolist():
                                        _p2_usd_map["Diğer Türbinler"] = float(_p2_usd_map.get("Diğer Türbinler", 0.0)) + _other_usd
                                except Exception:
                                    pass
                    except Exception:
                        _p2_usd_map = {}
                    from calculators.financial_loss import format_usd as _fu_p2

                    _tot_p2 = float(pie_data2['Saat'].sum()) or 0.0
                    _p2_hovertexts = []
                    for _, _r2 in pie_data2.iterrows():
                        _pct2 = (float(_r2['Saat']) / _tot_p2 * 100.0) if _tot_p2 > 0 else 0.0
                        _t2 = (f"<b>Türbin: {_r2[turb_col]}</b><br>Duruş Süresi: {float(_r2['Saat']):.1f} saat (%{_pct2:.1f})"
                               f"<br>Kayıp Üretim: {float(_r2['Lost (MWh)']):,.1f} MWh")
                        if _r2[turb_col] in _p2_usd_map:
                            _t2 += f"<br>PTF Kaybı: <b>{_fu_p2(float(_p2_usd_map.get(_r2[turb_col], 0.0)))}</b>"
                        _p2_hovertexts.append(_t2)
                    fig_p2.update_traces(
                        texttemplate="%{label}<br>%{value:.1f} sa<br>%{percent}",
                        textposition='auto',
                        hovertext=_p2_hovertexts,
                        hovertemplate="%{hovertext}<extra></extra>"
                    )
                else:
                    pie_data2 = df_p2.groupby(turb_col)[dur_col].sum().reset_index()
                    pie_data2['Saat'] = pie_data2[dur_col] / 60.0
                    pie_data2 = pie_data2.sort_values(by='Saat', ascending=False)

                    if len(pie_data2) > 5:
                        top5_p2 = pie_data2.head(5)
                        others_hrs = pie_data2.iloc[5:]['Saat'].sum()
                        if others_hrs > 0:
                            others_df2 = pd.DataFrame([{turb_col: 'Diğer Türbinler', 'Saat': others_hrs}])
                            pie_data2 = pd.concat([top5_p2, others_df2], ignore_index=True)

                    fig_p2 = px.pie(pie_data2, values='Saat', names=turb_col, hole=0.3)
                    fig_p2.update_traces(texttemplate="%{label}<br>%{value:.1f} sa<br>%{percent}", textposition='auto')

                fig_p2.update_layout(margin=dict(t=20, b=20, l=20, r=20))
                st.plotly_chart(fig_p2, width="stretch")


def render_methodology_guide():
    """Metodoloji, veri kaynakları ve matematiksel ilkeler kılavuzunu render eder."""
    st.markdown("<br><hr style='border: 1px solid #e2e8f0;'>", unsafe_allow_html=True)
    with st.expander("📖 Metodoloji, Veri Kaynakları & Matematiksel Hesaplama Kılavuzu (Arıza ve Duruş Analizi)", expanded=False):
        st.markdown(r"""
### 1. 📊 Veri Kaynakları ve Sütun Eşleşmeleri
Bu sayfadaki arıza analizi, Pareto grafikleri ve güvenilirlik metrikleri aşağıdaki veri kaynaklarından türetilmektedir:
* **Olay ve Alarm Kayıtları (`df_event`):**
  * `Time from`: Arızanın veya duruşun başladığı an (Başlangıç Zamanı).
  * `Time to`: Türbinin tekrar şebekeye bağlanıp döndüğü an (Bitiş Zamanı).
  * `Duration (Min)` / `Duration`: Toplam duruş süresi ($t_{\text{to}} - t_{\text{from}}$).
  * `Event text` / `Event`: OEM arıza kodu ve açıklama metni.
  * `Category`: Arıza ana kategorisi.
  * `Calculated Lost kWh` / `Lost kWh`: Arıza anında kaçan fiziksel enerji.
* **SCADA 10-Dakikalık Doğrulama (`df_scada`):** Arıza penceresi boyunca esen anlık rüzgar hızları ve sıcaklık verisi.

---

### 2. 🧮 Güvenilirlik ve Kayıp Analizi Matematiksel İlkeleri
* **Olay Birleştirme:** Ardışık aralık $\le 10\text{ dk} \implies$ Tek Birleşik Olay
* **Kayıp Enerji:** $E_{\text{kayıp}} = \sum \text{PowerCurve}(v_{\text{norm}}(t)) \times \left(\frac{10}{60 \times 1000}\right) \quad [\text{MWh}]$
* **MTBF:** $\frac{\sum T_{\text{çalışma}}}{N_{\text{arıza}}} \quad [\text{Saat / Arıza}]$
* **MTTR:** $\frac{\sum T_{\text{duruş}}}{N_{\text{arıza}}} \quad [\text{Saat / Arıza}]$
* **Üstteki KPI kartları (Yönetici Özeti ile Birebir Tutarlılık):**
  * Varsayılan görünümde *YAT / RCS (Talimat) Duruşlarını Dahil Et* anahtarı **açıktır**: **Toplam Duruş Süresi** günlük özetin `Down_Hours + External_Grid_Hours`, **Arıza Kaybı** ise `Down_Loss_MWh + Curtail_Down_Loss_MWh` toplamıdır (YAT/RCS talimat duruşları pasta grafikte `Utility`'den ayrı dilim olarak gösterilir).
  * Anahtar **kapatıldığında** YAT / RCS talimat duruşları hariç tutulur ve kartlar Yönetici Özeti'ndeki *Arıza Kaybı* (`Down_Hours`, `Down_Loss_MWh (Majör Hasar + Türbin Arızası)`) ile birebir eşitlenir (bunlar Yönetici Özeti'ndeki *YAT / Curtailment Kaybı* kartında izlenir).
  * *YAT / Şebeke Duruşlarını Dahil Et* anahtarı açıldığında harici şebeke olayları (`External_Grid_Hours` ve `Curtail_Down_Loss_MWh`) toplamlara ve kırılım grafiklerine eklenir.
  * Alt grafiklerdeki kategori/türbin bazlı MWh dağılımı olay penceresi (`Calculated Lost kWh`) kırılımını gösterir (SCADA dilim içi kısmi üretim ve çakışan olay farkları nedeniyle ham olay toplamı dilim bazlı net toplamdan bir miktar farklı olabilir).
""")


def _render_open_meteo_notice(placeholder, df_event, dur_col="Duration (Min)"):
    """Rüzgar verisi eksik olduğu için Open-Meteo ile tamamlanan olayları sağ üst boşlukta vurgular."""
    if df_event is None or getattr(df_event, "empty", True) or "Veri Durumu" not in df_event.columns:
        return
    om_mask = df_event["Veri Durumu"].fillna("").astype(str).str.contains("Open-Meteo", case=False, na=False)
    n_om = int(om_mask.sum())
    if n_om <= 0:
        return
    h_om = (
        float(pd.to_numeric(df_event.loc[om_mask, dur_col], errors="coerce").fillna(0.0).sum() / 60.0)
        if dur_col in df_event.columns else 0.0
    )
    placeholder.markdown(
        f"<div style='background:#fffbeb; border:1px solid #fde68a; border-left:4px solid #f59e0b; "
        f"border-radius:8px; padding:6px 12px; color:#92400e; font-size:12.5px; line-height:1.35;'>"
        f"🌦️ <b>Rüzgar verisi eksik olduğu için</b> <b>{n_om:,} olay</b> (<b>{h_om:,.1f} saatlik dilim</b>) "
        f"Open-Meteo uydu verisiyle tamamlanmıştır."
        f"</div>",
        unsafe_allow_html=True,
    )


def main():
    inject_corporate_css()
    render_page_header_with_plant("Arıza ve Duruş Analizi", "Duruş süreleri, arıza kodları ve kök neden analizi", "🔧")

    from utils.role_manager import has_all_plants_access
    _uobj_dt = st.session_state.get("user") or {}
    _can_fleet_dt = has_all_plants_access(_uobj_dt.get("role", ""), _uobj_dt.get("plant", "Tümü"))

    _tcol1, _tcol2, _tcol3 = st.columns([0.95, 1.35, 2.2])
    with _tcol1:
        if _can_fleet_dt:
            is_fleet_mode = st.toggle(
                "🌐 Tüm Santraller (Filo Modu)",
                value=st.session_state.get("downtime_fleet_mode", False),
                key="downtime_fleet_mode",
                help="Tüm RES santrallerinin arıza ve majör duruş kayıtlarını tek ekranda birleştirir (4 GB RAM dostu).",
            )
        else:
            is_fleet_mode = False
    with _tcol2:
        include_external_grid = st.toggle(
            "⚡ YAT / RCS (Talimat) Duruşlarını Dahil Et",
            value=st.session_state.get("downtime_include_external_grid_v2", True),
            key="downtime_include_external_grid_v2",
            help=(
                "Varsayılan olarak açık: YAT / RCS talimat duruşları dahildir ve pasta grafiğinde "
                "Utility'den ayrı dilim olarak gösterilir. Kapatıldığında YAT / RCS talimat duruşları "
                "hariç tutulur; YAT dışı şebeke/diğer Utility duruşları ise dahildir."
            ),
        )
    om_notice_slot = _tcol3.empty()

    from services.kpi_engine import (
        compute_fleet_kpis,
        compute_fleet_turbine_kpis,
        compute_plant_kpis,
        filter_external_grid_events,
        resolve_calculated_event_loss_col,
    )

    if is_fleet_mode:
        from views.components.fleet_mode_loader import (
            list_fleet_wind_plants,
            load_fleet_events_cached,
            load_fleet_daily_summary_by_plant_cached,
        )
        g_start, g_end = resolve_date_range(pd.DataFrame(), st.session_state.get('df_scada'))
        use_density = st.session_state.get('use_air_density_correction', True)
        s_iso = g_start.isoformat() if hasattr(g_start, "isoformat") else str(g_start)[:10]
        e_iso = g_end.isoformat() if hasattr(g_end, "isoformat") else str(g_end)[:10]
        auth_plants = tuple(list_fleet_wind_plants(apply_auth=True))
        df_event, covered_plants, missing_plants = load_fleet_events_cached(
            s_iso, e_iso, use_density=use_density, plants_tuple=auth_plants
        )
        plant_daily_map, _, _ = load_fleet_daily_summary_by_plant_cached(
            s_iso, e_iso, plants_tuple=auth_plants
        )

        st.info(f"🌐 **Filo Arıza & Duruş Modu Aktif** · Kapsam: **{len(covered_plants)} Santral** · Dönem: **{pd.to_datetime(s_iso):%d.%m.%Y} – {pd.to_datetime(e_iso):%d.%m.%Y}**")
        if missing_plants:
            st.caption(f"ℹ️ Seçili dönemde event verisi bulunmayan santraller: {', '.join(missing_plants)}")
        if df_event.empty:
            st.warning("Seçili tarih aralığında filo düzeyinde arıza veya duruş kaydı bulunamadı.")
            return

        dur_col = 'Duration (Min)'
        turb_col = 'Turbine'
        fault_col = 'Event text' if 'Event text' in df_event.columns else 'Category'
        loss_col = resolve_calculated_event_loss_col(df_event, use_density=use_density)
        has_loss = loss_col is not None

        df_event, grid_stats = filter_external_grid_events(
            df_event,
            include_external_grid=include_external_grid,
            loss_col=loss_col,
            dur_col=dur_col,
        )
        _render_open_meteo_notice(om_notice_slot, df_event, dur_col=dur_col)
        if not include_external_grid and grid_stats["grid_count"] > 0:
            st.caption(
                f"ℹ️ YAT / RCS (Talimat) hariç: **{grid_stats['grid_count']:,}** olay "
                f"(**{grid_stats['grid_hours']:,.1f} saat**) *YAT / Curtailment Kaybı* kapsamında ayrıştırıldı; "
                "YAT dışı şebeke/diğer `Utility` duruşları Toplam Duruş ve grafiklere dahildir."
            )

        daily_dur = None
        daily_kayip_mwh = None
        durus_sub = None
        kayip_sub = None
        kayip_title = "Arıza Kaybı"
        fleet_poss_hours = None
        turb_period_map = None
        if plant_daily_map:
            fleet_k = compute_fleet_kpis(plant_daily_map, use_density=use_density)
            fleet_poss_hours = float(fleet_k.get("total_possible_farm_hours") or 0.0) or None
            _ft_df = compute_fleet_turbine_kpis(plant_daily_map, use_density=use_density)
            if not _ft_df.empty and "Period_Hours" in _ft_df.columns:
                turb_period_map = dict(zip(_ft_df["Turbine"].astype(str), _ft_df["Period_Hours"].astype(float)))
            _cov = fleet_k.get("coverage_summary") or {}
            if _cov.get("has_unequal_coverage"):
                st.caption(
                    f"ℹ️ **Filo Veri Kapsamı Notu:** Santrallerin kapsanan gün sayıları "
                    f"**{_cov.get('min_covered_days')} – {_cov.get('max_covered_days')} gün** arasında değişmektedir; "
                    f"MTBF ve türbin güvenilirlik matrisi her santralin kendi gerçek çalışma saatine göre hesaplanmıştır."
                )

            _down_h = float(fleet_k.get("down_hours") or 0.0)
            _ext_h = float(fleet_k.get("external_grid_hours") or 0.0)
            _down_mwh = float(fleet_k.get("down_loss_mwh") or 0.0)
            _curt_down_mwh = float(fleet_k.get("curtail_down_loss_mwh") or 0.0)

            if include_external_grid:
                daily_dur = _down_h + _ext_h
                durus_sub = f"Arıza: {_down_h:,.1f} + YAT/RCS: {_ext_h:,.1f} sa (Günlük Özet)"
                daily_kayip_mwh = _down_mwh + _curt_down_mwh
                kayip_title = "Toplam Duruş Kaybı (Arıza + YAT/RCS)"
                kayip_sub = f"Arıza: {_down_mwh:,.1f} + YAT/RCS Duruş: {_curt_down_mwh:,.1f} MWh (Tüm Filo)"
            else:
                daily_dur = _down_h
                durus_sub = "YAT/RCS hariç"
                daily_kayip_mwh = _down_mwh
                _maj_mwh_f = float(fleet_k.get("major_down_loss_mwh") or 0.0)
                _rut_mwh_f = float(fleet_k.get("routine_down_loss_mwh") or 0.0)
                if _maj_mwh_f > 0:
                    kayip_sub = f"Majör: {_maj_mwh_f:,.1f} + Türbin Arızası: {_rut_mwh_f:,.1f} MWh (Tüm Filo)"
                else:
                    kayip_sub = "Tüm Filo Majör + Türbin Arızası"
        elif has_loss:
            daily_kayip_mwh = float(pd.to_numeric(df_event[loss_col], errors='coerce').fillna(0).sum() / 1000.0)
            kayip_sub = "Kaynak: Tüm Filo Olay + Majör Duruş Kayıtları"

        tab_options = ["📊 Filo Genel Bakış", "🏆 Detaylı Arıza Analizi (Top 5)"]
        active_fleet_tab = render_horizontal_tabs(tab_options, key="ariza_fleet_active_tab")
        st.markdown("<div style='margin-bottom: 12px;'></div>", unsafe_allow_html=True)

        if active_fleet_tab == tab_options[0]:
            render_downtime_kpis(
                df_event, dur_col, loss_col, has_loss, turb_col,
                pd.to_datetime(s_iso).date(), pd.to_datetime(e_iso).date(), None,
                daily_toplam_durus=daily_dur, daily_kayip_mwh=daily_kayip_mwh,
                kayip_subtitle=kayip_sub, durus_subtitle=durus_sub, kayip_title=kayip_title,
                total_possible_farm_hours_override=fleet_poss_hours,
            )
            render_category_distribution(df_event, dur_col, loss_col, has_loss)

            # Santral Bazlı Duruş & Kayıp Karşılaştırması (212 türbin Gantt yerine hafif özet)
            if 'Plant' in df_event.columns:
                render_section_header("🏭 Santral Bazlı Duruş Süresi ve Kayıp Enerji")
                p_agg = df_event.groupby('Plant', as_index=False).agg(
                    Olay=('Turbine', 'count'),
                    Sure_Saat=(dur_col, lambda s: round(float(pd.to_numeric(s, errors='coerce').fillna(0).sum()) / 60.0, 1)),
                    Kayip_MWh=(loss_col, lambda s: round(float(pd.to_numeric(s, errors='coerce').fillna(0).sum()) / 1000.0, 1)) if has_loss else (dur_col, lambda s: 0.0),
                ).sort_values('Sure_Saat', ascending=False)
                fig_p = px.bar(
                    p_agg, x='Plant', y='Sure_Saat', text='Sure_Saat',
                    color='Kayip_MWh', color_continuous_scale='OrRd',
                    labels={'Plant': 'Santral', 'Sure_Saat': 'Duruş (Saat)', 'Kayip_MWh': 'Kayıp (MWh)'},
                    title='Santrallere Göre Toplam Duruş Saati ve Kayıp Üretim',
                )
                fig_p.update_layout(height=360, template='plotly_white', margin=dict(l=20, r=20, t=45, b=20))
                st.plotly_chart(fig_p, width="stretch")

            # İlk 25 Türbin (okunaklılık ve tarayıcı RAM koruması)
            top25_turbs = df_event.groupby(turb_col)[dur_col].sum().nlargest(25).index.tolist()
            render_turbine_downtime_and_loss(
                df_event[df_event[turb_col].isin(top25_turbs)], turb_col, dur_col, loss_col, has_loss, g_start, g_end,
                turbine_period_hours_map=turb_period_map,
            )

            render_section_header("📋 Filo Olay Kayıtları (En Uzun İlk 500 Kayıt)")
            _df_ev_disp = df_event.sort_values(dur_col, ascending=False).head(500).copy()
            _df_ev_disp[dur_col] = [_format_minutes_tr(v) for v in pd.to_numeric(_df_ev_disp[dur_col], errors='coerce')]
            _df_ev_disp = _df_ev_disp.rename(columns={dur_col: 'Süre'})
            st.dataframe(_df_ev_disp, width="stretch")
        else:
            render_top5_analysis(df_event, turb_col, dur_col, fault_col, has_loss)

        render_methodology_guide()
        return

    active_plant = st.session_state.get('selected_plant') or get_default_plant_id()
    if 'df_event' not in st.session_state or st.session_state['df_event'] is None:
        from services.plant_data_service import load_event_for_plant
        _ev_loaded = load_event_for_plant(active_plant)
        if _ev_loaded is not None:
            st.session_state['df_event'] = _ev_loaded

    if 'df_event' not in st.session_state or st.session_state['df_event'] is None:
        st.warning("Lütfen veri yükleme sayfasından Event Log verisini yükleyin.")
        st.stop()

    df_event = st.session_state['df_event'].copy()
    _df_scada = st.session_state.get('df_scada')
    _pc_mapping = st.session_state.get('pc_mapping', {})
    _pc_curves = st.session_state.get('pc_curves', {})
    use_density = st.session_state.get('use_air_density_correction', True)

    g_start, g_end = resolve_date_range(df_event, _df_scada)
    df_event_raw = st.session_state['df_event'].copy()

    # df_event üzerindeki ön-hesaplı fiziksel kayıpları kullan (1+ GB SCADA yeniden hesaplamasını önler)
    from services.plant_data_service import apply_density_mode
    df_event = apply_density_mode(df_event, use_density=use_density)
    try:
        from services.major_downtime_service import apply_major_downtime_overrides
        df_event = apply_major_downtime_overrides(df_event, active_plant)
    except Exception as _ex_maj:
        logger.debug("Majör duruş override atlandı: %s", _ex_maj)
    df_event = filter_and_clip_event_data(df_event, g_start, g_end, df_scada=None, mapping=_pc_mapping, curves=_pc_curves, use_density=use_density)

    ev_loss_col = resolve_calculated_event_loss_col(df_event, use_density=use_density)
    df_event, grid_stats = filter_external_grid_events(
        df_event,
        include_external_grid=include_external_grid,
        loss_col=ev_loss_col,
        dur_col='Duration (Min)',
    )
    _render_open_meteo_notice(om_notice_slot, df_event, dur_col='Duration (Min)')
    if not include_external_grid and grid_stats["grid_count"] > 0:
        st.caption(
            f"ℹ️ YAT / RCS (Talimat) hariç: **{grid_stats['grid_count']:,}** olay "
            f"(**{grid_stats['grid_hours']:,.1f} saat**) *YAT / Curtailment Kaybı* kapsamında ayrıştırıldı; "
            "YAT dışı şebeke/diğer `Utility` duruşları Toplam Duruş ve grafiklere dahildir."
        )

    # Yönetici Özeti ile birebir aynı SSOT motoru (`compute_plant_kpis`):
    # - Varsayılan (YAT/RCS dahil, anahtar açık): Down_Hours + External_Grid_Hours ve Down_Loss_MWh + Curtail_Down_Loss_MWh.
    # - Anahtar kapatıldığında (YAT/RCS hariç): Down_Hours ve Down_Loss_MWh (Majör Hasar + Rutin Arıza Duruş Kaybı).
    meta_all = st.session_state.get('turbine_metadata', {})
    plant_meta = meta_all.get(active_plant, {})
    daily_toplam_durus, daily_kayip_mwh = None, None
    durus_sub, kayip_sub = None, None
    single_poss_hours = None
    kayip_title = "Arıza Kaybı"
    try:
        df_daily_all = get_or_load_daily_summary(
            active_plant,
            _df_scada=_df_scada,
            _df_event=df_event_raw,
            _pc_mapping=_pc_mapping,
            _pc_curves=_pc_curves,
            _turbine_meta=plant_meta,
            use_curtailment=False
        )
        if df_daily_all is not None and not df_daily_all.empty and 'Date' in df_daily_all.columns:
            _d_dates = pd.to_datetime(df_daily_all['Date'], errors='coerce').dt.date
            df_daily_sub = df_daily_all[(_d_dates >= g_start) & (_d_dates <= g_end)].copy()
            if not df_daily_sub.empty:
                kpi_ssot = compute_plant_kpis(active_plant, df_daily_sub, use_density=use_density)
                single_poss_hours = float(kpi_ssot.get("total_possible_farm_hours") or 0.0) or None
                if include_external_grid:
                    _ext_h = kpi_ssot.get("external_grid_hours", 0.0)
                    daily_toplam_durus = kpi_ssot["down_hours"] + _ext_h
                    durus_sub = f"Arıza: {kpi_ssot['down_hours']:,.1f} + YAT/RCS: {_ext_h:,.1f} sa (Günlük Özet)"
                    daily_kayip_mwh = kpi_ssot["down_loss_mwh"] + kpi_ssot["curtail_down_loss_mwh"]
                    kayip_title = "Toplam Duruş Kaybı (Arıza + YAT/RCS)"
                    kayip_sub = (
                        f"Arıza: {kpi_ssot['down_loss_mwh']:,.1f} + "
                        f"YAT/RCS Duruş: {kpi_ssot['curtail_down_loss_mwh']:,.1f} MWh (SCADA)"
                    )
                else:
                    daily_toplam_durus = kpi_ssot["down_hours"]
                    durus_sub = "YAT/RCS hariç"
                    daily_kayip_mwh = kpi_ssot["down_loss_mwh"]
                    if kpi_ssot.get("major_down_loss_mwh", 0.0) > 0:
                        kayip_sub = (
                            f"Majör: {kpi_ssot['major_down_loss_mwh']:,.1f} + "
                            f"Türbin Arızası: {kpi_ssot['routine_down_loss_mwh']:,.1f} MWh"
                        )
                    else:
                        kayip_sub = "YAT/RCS hariç"
    except Exception as _ex_kpi:
        logger.debug("Günlük özet KPI hesabı atlandı: %s", _ex_kpi)
        daily_toplam_durus, daily_kayip_mwh = None, None

    # Günlük özet bulunamazsa veya SCADA rüzgarı eksik olduğu için daily_summary=0 dönmüşse
    # olay bazlı fiziksel hesaba (Open-Meteo × Güç Eğrisi) düş (ham Lost kWh asla kullanılmaz).
    if (daily_kayip_mwh is None or daily_kayip_mwh <= 0.05) and ev_loss_col is not None and not df_event.empty:
        _ev_fb_mwh = float(pd.to_numeric(df_event[ev_loss_col], errors='coerce').fillna(0).sum() / 1000.0)
        if _ev_fb_mwh > 0.05:
            daily_kayip_mwh = _ev_fb_mwh
            _has_om = (
                "Veri Durumu" in df_event.columns
                and df_event["Veri Durumu"].fillna("").astype(str).str.contains("Open-Meteo", case=False, na=False).any()
            )
            kayip_sub = "Olay Bazlı (Open-Meteo × Güç Eğrisi)" if _has_om else "Yöntem: Olay Penceresi (Calculated)"

    if df_event.empty:
        if st.session_state.get('active_filter_mode') == '24h':
            st.info("ℹ️ **Son 24 saat** içinde santralde herhangi bir arıza / duruş olayı yaşanmamıştır (Tüm türbinler devrede).")
        else:
            st.info("ℹ️ Seçili tarih aralığında arıza veya duruş kaydı bulunamadı.")

    fault_col = 'Event text' if 'Event text' in df_event.columns else ('Category' if 'Category' in df_event.columns else None)
    dur_col = 'Duration (Min)'
    turb_col = 'Turbine'
    loss_col = ev_loss_col
    has_loss = loss_col is not None

    tab_options = ["📊 Genel Bakış", "🏆 Detaylı Arıza Analizi (Top 5)"]
    active_ariza_tab = render_horizontal_tabs(
        tab_options,
        key="ariza_durus_active_tab"
    )

    st.markdown("<div style='margin-bottom: 12px;'></div>", unsafe_allow_html=True)

    # Tek-santral modu: türbin dönem saatleri + SSOT hibrit availability
    # güvenilirlik matrisine taşınır (kapsama farkı ve sayaç kuralı kapanır).
    turb_period_map_single = None
    ssot_avail_map_single = None
    try:
        if df_daily_sub is not None and not df_daily_sub.empty and "Turbine" in df_daily_sub.columns:
            _cov = df_daily_sub.groupby("Turbine")["Date"].nunique() * 24.0
            turb_period_map_single = {str(k): float(v) for k, v in _cov.items()}
            from services.kpi_engine import compute_hybrid_turbine_availability
            try:
                _per_single = max(1, (g_end - g_start).days + 1) * 24.0
            except Exception:
                _per_single = 0.0
            if _per_single > 0:
                # YAT toggle senkronu: açıkken Utility (varsayılan), kapalıyken YAT-hariç.
                _tav, _ = compute_hybrid_turbine_availability(
                    df_daily_sub,
                    _df_scada if (_df_scada is not None and not _df_scada.empty) else pd.DataFrame(),
                    float(_per_single), plant_name=active_plant,
                    include_yat_as_downtime=bool(include_external_grid))
                if _tav is not None and not _tav.empty:
                    ssot_avail_map_single = {str(r["Turbine"]): float(r["Availability_Pct"])
                                             for _, r in _tav.iterrows()}
    except Exception:
        turb_period_map_single, ssot_avail_map_single = None, None

    if active_ariza_tab == tab_options[0]:
        if dur_col in df_event.columns:
            render_downtime_kpis(
                df_event, dur_col, loss_col, has_loss, turb_col, g_start, g_end, _df_scada,
                daily_toplam_durus=daily_toplam_durus, daily_kayip_mwh=daily_kayip_mwh,
                kayip_subtitle=kayip_sub, durus_subtitle=durus_sub, kayip_title=kayip_title,
                total_possible_farm_hours_override=single_poss_hours,
            )
        # Kategori kırılımı pasta + Gantt için tek sefer hesaplanır (çift SCADA vetosu yok).
        try:
            from domain.enums import split_utility_and_yat_categories as _split_once
            _shared_cats = _split_once(df_event, df_scada=_df_scada)
        except Exception:
            _shared_cats = None
        render_category_distribution(df_event, dur_col, loss_col, has_loss, df_scada=_df_scada,
                                     precomputed_categories=_shared_cats)
        render_turbine_downtime_and_loss(df_event, turb_col, dur_col, loss_col, has_loss, g_start, g_end,
                                         turbine_period_hours_map=turb_period_map_single,
                                         ssot_avail_map=ssot_avail_map_single)

        from services.plant_data_service import session_plant_desc
        _p_desc = session_plant_desc()
        all_turbines = _p_desc.get('turbines') or plant_meta.get('turbines') or (sorted(_df_scada['Turbine'].unique().tolist()) if (_df_scada is not None and not _df_scada.empty and 'Turbine' in _df_scada.columns) else (sorted(df_event['Turbine'].unique().tolist()) if 'Turbine' in df_event.columns else []))
        render_gantt_chart(df_event, all_turbines, df_scada=_df_scada,
                           precomputed_categories=_shared_cats)

        render_section_header("📋 Ham Event Log Verisi")
        _df_ev_disp = df_event.copy()
        if dur_col in _df_ev_disp.columns:
            _dur_min = pd.to_numeric(_df_ev_disp[dur_col], errors='coerce')
            _df_ev_disp[dur_col] = [_format_minutes_tr(v) for v in _dur_min]
            _df_ev_disp = _df_ev_disp.rename(columns={dur_col: 'Süre'})
        st.dataframe(_df_ev_disp, width="stretch")

        if not df_event.empty:
            _ev_xlsx_sig = (
                str(active_plant),
                str(g_start),
                str(g_end),
                int(len(df_event)),
                bool(include_external_grid),
                tuple(str(c) for c in df_event.columns[:6]),
            )
            _ev_ready = st.session_state.get("_raw_event_xlsx_payload")
            _safe_plant = "".join(
                ch if (ch.isalnum() or ch in ("-", "_")) else "_"
                for ch in str(active_plant or "Santral")
            ).strip("_")
            _ev_fname = f"Ham_Event_Log_{_safe_plant}_{g_start}_{g_end}.xlsx"
            _c_xl1, _c_xl2 = st.columns([1.4, 2.6])
            with _c_xl1:
                if isinstance(_ev_ready, tuple) and len(_ev_ready) == 2 and _ev_ready[0] == _ev_xlsx_sig:
                    st.download_button(
                        label="📥 Ham Event Log İndir (.xlsx)",
                        data=_ev_ready[1],
                        file_name=_ev_fname,
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        type="primary",
                        width="stretch",
                        key=f"btn_dl_raw_ev_xlsx_{_safe_plant}",
                    )
                else:
                    if st.button(
                        "📊 Ham Event Log Excel'ini Hazırla",
                        width="stretch",
                        key=f"btn_prep_raw_ev_xlsx_{_safe_plant}",
                    ):
                        with st.spinner("Excel dosyası hazırlanıyor..."):
                            _xlsx_bytes = _build_raw_event_excel_bytes(df_event)
                        st.session_state["_raw_event_xlsx_payload"] = (_ev_xlsx_sig, _xlsx_bytes)
                        st.rerun()
            with _c_xl2:
                st.caption(
                    f"ℹ️ Toplam **{len(df_event):,}** satır · Excel dosyası yalnızca butona tıklandığında oluşturulur "
                    f"(sayfa hızını etkilemez; sayısal süre/kayıp sütunları korunur)."
                )

    elif active_ariza_tab == tab_options[1]:
        render_top5_analysis(df_event, turb_col, dur_col, fault_col, has_loss)

    render_methodology_guide()


if __name__ == '__main__' or True:
    main()
