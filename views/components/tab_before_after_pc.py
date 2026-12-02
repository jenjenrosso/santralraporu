# -*- coding: utf-8 -*-
"""
Müdahale Öncesi / Sonrası Power Curve Karşılaştırması
=====================================================
Bakım, kalibrasyon veya yazılım güncellemesinin güç eğrisine etkisini
IEC 61400-12-1 standardında karşılaştırır.

Binning kuralları tab_power_curve.py ile birebir aynıdır:
  - 0.5 m/s bin genişliği  (np.round(w * 2) / 2)
  - P > 0 kW  +  run ≥ 599 sn  filtreleri
  - Bin başına minimum 10 nokta
  - IEC hava-yoğunluğu düzeltmesi (opsiyonel)
"""

import datetime
import logging

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from config.plant_registry import get_default_plant_id
from plotly.subplots import make_subplots
import streamlit as st

from data_processor import normalize_wind_speed_iec
from services.performance_pipeline import filter_full_operation_slices
from domain.operational_limits import resolve_reference_density

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────
# IEC Binning Engine  (tab_power_curve.py ile aynı mantık)
# ─────────────────────────────────────────────────────────────────────

def _apply_density_norm(df, w_col, temp_col, plant_meta, turbine, use_density):
    """Rüzgar hızına IEC 61400-12-1 yoğunluk düzeltmesi uygular.
    Döndürür: normalleştirilmiş rüzgar hızı dizisi (np.ndarray).
    """
    t_meta = plant_meta.get(turbine, {})
    h_alt = float(t_meta.get('total_hub_altitude_m', 550.0))
    rho_ref = resolve_reference_density(t_meta)

    _tc = temp_col[0] if isinstance(temp_col, (list, tuple)) and temp_col else temp_col
    if _tc and _tc in df.columns:
        _raw_t = df[_tc]
        if isinstance(_raw_t, pd.DataFrame):
            _raw_t = _raw_t.iloc[:, 0]
        _temp_vals = pd.to_numeric(_raw_t, errors='coerce')
    else:
        _temp_vals = pd.Series(dtype=float)

    _raw_w = df[w_col].iloc[:, 0] if isinstance(df[w_col], pd.DataFrame) else df[w_col]
    if use_density and len(_temp_vals) and _temp_vals.notna().any():
        return normalize_wind_speed_iec(
            _raw_w.values,
            _temp_vals.fillna(_temp_vals.median()).values,
            hub_altitude_m=h_alt,
            rho_ref=rho_ref,
        )
    return _raw_w.values


def _iec_bin_curve(df, w_col, p_col, temp_col, plant_meta, turbine, use_density):
    """tab_power_curve.py ile birebir aynı IEC binned eğri oluşturur.

    Döndürür
    --------
    pd.DataFrame  — sütunlar: Wind_Bin | Power_kW | count
    """
    if df is None or df.empty or w_col not in df.columns or p_col not in df.columns:
        return pd.DataFrame(columns=['Wind_Bin', 'Power_kW', 'count'])

    df_calc = df.copy()

    # ── Yoğunluk düzeltmesi ──
    w_arr = _apply_density_norm(df_calc, w_col, temp_col, plant_meta, turbine, use_density)
    df_calc['Wind_Plot'] = w_arr
    df_calc['Wind_Bin'] = np.round(df_calc['Wind_Plot'] * 2) / 2  # 0.5 m/s bin

    # ── P > 0 filtresi ──
    df_running = df_calc[df_calc[p_col] > 0.0].copy()

    # ── run ≥ 599 sn filtresi ──
    _run_col = next(
        (c for c in df_running.columns
         if any(k in str(c).lower() for k in ['hourcounters average run', 'run avg', 'run_hours'])),
        None,
    )
    if _run_col is not None and not df_running.empty:
        df_running = filter_full_operation_slices(df_running, _run_col, min_run_seconds=599.0)

    if df_running.empty:
        return pd.DataFrame(columns=['Wind_Bin', 'Power_kW', 'count'])

    _grp = df_running.groupby('Wind_Bin')[p_col].agg(['mean', 'count']).reset_index()
    if 'mean' not in _grp.columns:
        return pd.DataFrame(columns=['Wind_Bin', 'Power_kW', 'count'])

    # Bin başına min 10 nokta (tab_power_curve.py ile aynı eşik)
    result = (
        _grp[_grp['count'] >= 10]
        .rename(columns={'mean': 'Power_kW'})
        .sort_values('Wind_Bin')
        .reset_index(drop=True)
    )
    return result


def _apply_quality_filters(df, p_col):
    """Saf-normal, Data_Source, deleted_points filtrelerini uygular."""
    if df is None or df.empty:
        return df
    out = df.copy()

    # Deleted points
    if 'deleted_points' in st.session_state and st.session_state['deleted_points']:
        out = out[~out.index.isin(st.session_state['deleted_points'])]

    # Data_Source: sadece 'Orijinal'
    if 'Data_Source' in out.columns:
        out = out[out['Data_Source'] == 'Orijinal']

    # Saf-normal filtresi
    if 'Is_Pure_Normal' in out.columns:
        out = out[out['Is_Pure_Normal'] == True]

    # YAT filtresi
    try:
        from data_processor import filter_curtailment_scada
        _yat_on = st.session_state.get('use_curtailment_filter', True)
        _yat_plant = st.session_state.get('selected_plant') or get_default_plant_id()
        if _yat_on and not out.empty:
            out = filter_curtailment_scada(out, plant_name=_yat_plant)
    except Exception:
        pass

    return out


# ─────────────────────────────────────────────────────────────────────
# RENDER
# ─────────────────────────────────────────────────────────────────────

def render(**ctx):
    """Before / After Power Curve karşılaştırma sekmesi."""

    # ── Veri ve parametreleri çöz ──
    df_raw = ctx.get('df_scada_raw')
    if df_raw is None or df_raw.empty:
        st.warning("⚠️ SCADA verisi yüklenmemiş.")
        return

    turbines    = ctx.get('turbines', [])
    wind_col    = ctx.get('wind_col', [])
    power_col   = ctx.get('power_col', [])
    temp_col    = ctx.get('temp_col', [])
    time_col    = ctx.get('time_col')
    plant_meta  = ctx.get('plant_meta', {})
    use_density = ctx.get('use_density', False)
    _mapping    = ctx.get('_mapping', {})
    _curves     = ctx.get('_curves', {})

    w_col = wind_col[0] if isinstance(wind_col, (list, tuple)) and wind_col else wind_col
    p_col = power_col[0] if isinstance(power_col, (list, tuple)) and power_col else power_col
    t_col = time_col[0] if isinstance(time_col, (list, tuple)) else time_col

    if not w_col or not p_col or not t_col:
        st.error("❌ Rüzgar, güç veya zaman sütunu bulunamadı.")
        return

    if not turbines:
        st.warning("⚠️ Türbin listesi boş.")
        return

    # ── BAŞLIK ──
    st.markdown(
        """<div style='background: linear-gradient(135deg, #0F2D59 0%, #007BC0 100%);
             padding: 12px 20px; border-radius: 8px; margin-bottom: 16px;'>
            <span style='color: white; font-weight: 700; font-size: 15px;'>
            🔄 Müdahale Öncesi / Sonrası Power Curve Karşılaştırması</span>
            <br><span style='color: rgba(255,255,255,0.7); font-size: 12px;'>
            Bakım, kalibrasyon veya yazılım güncellemesinin güç eğrisine etkisini
            IEC 61400-12-1 standardında karşılaştırın</span>
        </div>""",
        unsafe_allow_html=True,
    )

    # ── KONTROL PANELİ ──
    # Zaman sütununu datetime'a çevir (kopya üzerinde)
    _ts = pd.to_datetime(df_raw[t_col], errors='coerce')
    data_min = _ts.min()
    data_max = _ts.max()
    data_min_date = data_min.date() if pd.notna(data_min) else datetime.date.today() - datetime.timedelta(days=365)
    data_max_date = data_max.date() if pd.notna(data_max) else datetime.date.today()

    col1, col2, col3, col4 = st.columns([2, 2, 1.5, 1.5])

    with col1:
        selected_turbine = st.selectbox(
            "🔧 Türbin Seçimi",
            turbines,
            key="ba_turb_sel",
        )

    # İşlem Kaydı (3_Islem_Kaydi.py) müdahale tarihlerini servis üzerinden çek
    _op_interventions = []
    try:
        from services.operation_log_service import get_turbine_interventions
        _active_plant_ba = ctx.get("active_plant") or st.session_state.get("selected_plant") or ""
        if _active_plant_ba:
            _op_interventions = get_turbine_interventions(_active_plant_ba, turbine=selected_turbine)
    except Exception as _op_ex:
        logger.debug("İşlem kaydı müdahale listesi alınamadı: %s", _op_ex)

    _picked_op = None
    if _op_interventions:
        _op_labels = ["— Manuel Tarih Girişi —"] + [item["label"] for item in _op_interventions]
        _sel_op_lbl = st.selectbox(
            "📋 Saha İşlem Kaydından Müdahale Seç (opsiyonel)",
            _op_labels,
            index=0,
            key=f"ba_op_log_sel_{selected_turbine}",
            help="Santral İşletme > İşlem Kaydı ekranındaki müdahale/kapanış tarihini doğrudan uygular.",
        )
        if _sel_op_lbl != "— Manuel Tarih Girişi —":
            _picked_op = next((item for item in _op_interventions if item["label"] == _sel_op_lbl), None)

    with col2:
        if _picked_op is not None:
            _op_d = _picked_op["date"]
            default_date = max(data_min_date, min(_op_d, data_max_date))
            _date_key = f"ba_intervention_date_op_{_picked_op['id']}"
        else:
            default_date = max(
                data_min_date,
                min(data_max_date - datetime.timedelta(days=30), data_max_date),
            )
            _date_key = "ba_intervention_date"
        intervention_date = st.date_input(
            "📅 Müdahale Tarihi",
            value=default_date,
            min_value=data_min_date,
            max_value=data_max_date,
            key=_date_key,
        )

    _window_opts = {"7 Gün": 7, "14 Gün": 14, "30 Gün": 30, "60 Gün": 60, "90 Gün": 90}

    with col3:
        before_label = st.selectbox(
            "⏮️ Öncesi Pencere", list(_window_opts.keys()), index=2, key="ba_before_win"
        )

    with col4:
        after_label = st.selectbox(
            "⏭️ Sonrası Pencere", list(_window_opts.keys()), index=2, key="ba_after_win"
        )

    intervention_note = st.text_input(
        "📝 Müdahale Notu (opsiyonel)",
        value=_picked_op["note"] if _picked_op is not None else "",
        placeholder="Örn: FT Sensör Kalibrasyonu, Pitch Zero-Pin Ayarı, VG Montajı…",
        key=f"ba_note_op_{_picked_op['id']}" if _picked_op is not None else "ba_note",
    )

    st.markdown("---")

    # ── VERİ BÖLME ──
    before_days = _window_opts[before_label]
    after_days  = _window_opts[after_label]

    int_dt       = pd.Timestamp(intervention_date)
    before_start = int_dt - pd.Timedelta(days=before_days)
    after_end    = int_dt + pd.Timedelta(days=after_days)

    # Türbine göre filtrele
    turb_mask = df_raw['Turbine'] == selected_turbine
    df_turb = df_raw.loc[turb_mask].copy()
    if df_turb.empty:
        st.warning(f"⚠️ {selected_turbine} için veri bulunamadı.")
        return

    df_turb[t_col] = pd.to_datetime(df_turb[t_col], errors='coerce')

    # Kalite filtrelerini uygula (tab_power_curve ile aynı)
    df_turb = _apply_quality_filters(df_turb, p_col)

    df_before = df_turb[(df_turb[t_col] >= before_start) & (df_turb[t_col] < int_dt)]
    df_after  = df_turb[(df_turb[t_col] >= int_dt) & (df_turb[t_col] <= after_end)]

    # Bilgi satırı
    c_i1, c_i2 = st.columns(2)
    with c_i1:
        st.caption(
            f"🔵 **Öncesi:** {len(df_before):,} kayıt  ┃  "
            f"{before_start.strftime('%d.%m.%Y')} → {int_dt.strftime('%d.%m.%Y')}"
        )
    with c_i2:
        st.caption(
            f"🟠 **Sonrası:** {len(df_after):,} kayıt  ┃  "
            f"{int_dt.strftime('%d.%m.%Y')} → {after_end.strftime('%d.%m.%Y')}"
        )

    if df_before.empty and df_after.empty:
        st.error(
            "❌ Seçilen tarih aralığında veri bulunamadı. "
            "Müdahale tarihini veya pencere süresini kontrol edin."
        )
        return

    # ── IEC BINNING ──
    curve_before = _iec_bin_curve(df_before, w_col, p_col, temp_col, plant_meta, selected_turbine, use_density)
    curve_after  = _iec_bin_curve(df_after,  w_col, p_col, temp_col, plant_meta, selected_turbine, use_density)

    # ── TEORİK EĞRİ ──
    has_theo = False
    m_pc = 'Teorik'
    d_pc = None

    # ctx'den al
    if _mapping and _curves:
        m_pc = _mapping.get(selected_turbine, 'Teorik')
        if m_pc and m_pc in _curves:
            d_pc = _curves[m_pc].copy()
            has_theo = True

    # session_state fallback
    if not has_theo:
        _ss_map = st.session_state.get('pc_mapping', {})
        _ss_cur = st.session_state.get('pc_curves', {})
        m_pc = _ss_map.get(selected_turbine, 'Teorik') if isinstance(_ss_map, dict) else 'Teorik'
        if m_pc and isinstance(_ss_cur, dict) and m_pc in _ss_cur:
            d_pc = _ss_cur[m_pc].copy()
            has_theo = True

    # Teorik güç interpolasyonu (binned eğriye)
    if has_theo and d_pc is not None:
        theo_w = d_pc[d_pc.columns[0]].values
        theo_p = d_pc[d_pc.columns[1]].values
        if not curve_before.empty:
            curve_before['Theo_Power'] = np.interp(
                curve_before['Wind_Bin'], theo_w, theo_p, left=0, right=0
            )
        if not curve_after.empty:
            curve_after['Theo_Power'] = np.interp(
                curve_after['Wind_Bin'], theo_w, theo_p, left=0, right=0
            )

    # ── SAPMA HESABI ──
    def _weighted_dev(curve):
        """Bin bazında count-ağırlıklı ortalama sapma (%)."""
        if curve.empty or 'Theo_Power' not in curve.columns:
            return np.nan
        v = curve[(curve['Theo_Power'] > 0) & (curve['Power_kW'] > 0)]
        if v.empty:
            return np.nan
        w_dev = ((v['Power_kW'] - v['Theo_Power']) / v['Theo_Power'] * v['count']).sum()
        total = v['count'].sum()
        return (w_dev / total) * 100 if total > 0 else np.nan

    dev_before   = _weighted_dev(curve_before)
    dev_after    = _weighted_dev(curve_after)
    improvement  = (dev_after - dev_before) if pd.notna(dev_before) and pd.notna(dev_after) else np.nan

    # Tahmini aylık MWh kazancı
    est_gain = np.nan
    if not curve_before.empty and not curve_after.empty:
        merged_e = curve_before[['Wind_Bin', 'Power_kW', 'count']].merge(
            curve_after[['Wind_Bin', 'Power_kW']],
            on='Wind_Bin', how='inner', suffixes=('_bef', '_aft'),
        )
        if not merged_e.empty:
            total_rec = merged_e['count'].sum()
            if total_rec > 0:
                freq = merged_e['count'] / total_rec
                delta_p = merged_e['Power_kW_aft'] - merged_e['Power_kW_bef']
                est_gain = (delta_p * freq * 720).sum() / 1000  # MWh/ay

    # ── KPI KARTLARI ──
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.metric(
            "🔵 Öncesi Sapma",
            f"{dev_before:+.2f} %" if pd.notna(dev_before) else "—",
            help="Garanti eğrisine göre ağırlıklı ortalama sapma (müdahale öncesi)",
        )
    with k2:
        st.metric(
            "🟠 Sonrası Sapma",
            f"{dev_after:+.2f} %" if pd.notna(dev_after) else "—",
            help="Garanti eğrisine göre ağırlıklı ortalama sapma (müdahale sonrası)",
        )
    with k3:
        _imp_str = f"{improvement:+.2f} %" if pd.notna(improvement) else "—"
        st.metric(
            "📈 Net İyileşme",
            _imp_str,
            delta=_imp_str if pd.notna(improvement) else None,
            delta_color="normal" if pd.notna(improvement) and improvement > 0 else "inverse",
        )
    with k4:
        st.metric(
            "⚡ Tahmini Aylık Kazanç",
            f"{est_gain:+.1f} MWh" if pd.notna(est_gain) else "—",
            help="Bin bazında frekans ağırlıklı enerji kazancı tahmini (720 saat/ay)",
        )

    # Yoğunluk düzeltmesi bilgisi
    if use_density:
        t_meta = plant_meta.get(selected_turbine, {})
        h_alt = float(t_meta.get('total_hub_altitude_m', 550.0))
        st.caption(f"⚡ **IEC 61400-12-1 Düzeltmesi Aktif** — `{selected_turbine}` (Toplam Rakım: **{h_alt:.0f} m**)")

    # ── ANA GRAFİK ──
    fig = make_subplots(
        rows=2, cols=1,
        row_heights=[0.72, 0.28],
        shared_xaxes=True,
        vertical_spacing=0.06,
        subplot_titles=(
            f'{selected_turbine} — Müdahale Öncesi / Sonrası Power Curve',
            'ΔP Farkı (kW) — Bin Bazında İyileşme',
        ),
    )

    # ── SCATTER (Opsiyonel: Sol menüden scatter açıksa) ──
    show_scatter = st.session_state.get('show_scatter_plots', False)
    _SCAT_CAP = 8000

    if show_scatter:
        for label, df_period, color in [
            ('Öncesi (Ham)', df_before, 'rgba(135, 206, 250, 0.30)'),
            ('Sonrası (Ham)', df_after,  'rgba(255, 179, 102, 0.30)'),
        ]:
            if df_period is None or df_period.empty:
                continue
            df_s = df_period[df_period[p_col] > 0].copy()
            if df_s.empty:
                continue

            w_arr_s = _apply_density_norm(df_s, w_col, temp_col, plant_meta, selected_turbine, use_density)
            idx = np.arange(len(df_s))
            if len(idx) > _SCAT_CAP:
                rng = np.random.default_rng(42)
                idx = np.sort(rng.choice(idx, size=_SCAT_CAP, replace=False))

            fig.add_trace(
                go.Scatter(
                    x=w_arr_s[idx],
                    y=df_s[p_col].values[idx],
                    mode='markers',
                    name=label,
                    marker=dict(color=color, size=3),
                    hovertemplate="Rüzgar: %{x:.1f} m/s<br>Güç: %{y:,.0f} kW<extra></extra>",
                ),
                row=1, col=1,
            )

    # ── BİNNED CURVES ──
    # Öncesi eğrisi (mavi)
    if not curve_before.empty:
        _cd_before = (
            np.stack((curve_before['Theo_Power'], curve_before['Power_kW'] - curve_before['Theo_Power']), axis=-1)
            if 'Theo_Power' in curve_before.columns
            else None
        )
        fig.add_trace(
            go.Scatter(
                x=curve_before['Wind_Bin'],
                y=curve_before['Power_kW'],
                mode='lines+markers',
                name=f'Öncesi ({before_label})',
                line=dict(color='#0284c7', width=3),
                marker=dict(color='#0284c7', size=6),
                customdata=_cd_before,
                hovertemplate=(
                    "Rüzgar: %{x:.1f} m/s<br>Güç: %{y:,.1f} kW"
                    "<br>Sapma: %{customdata[1]:+,.1f} kW<extra>Öncesi</extra>"
                    if _cd_before is not None
                    else "Rüzgar: %{x:.1f} m/s<br>Güç: %{y:,.1f} kW<extra>Öncesi</extra>"
                ),
            ),
            row=1, col=1,
        )

    # Sonrası eğrisi (turuncu)
    if not curve_after.empty:
        _cd_after = (
            np.stack((curve_after['Theo_Power'], curve_after['Power_kW'] - curve_after['Theo_Power']), axis=-1)
            if 'Theo_Power' in curve_after.columns
            else None
        )
        fig.add_trace(
            go.Scatter(
                x=curve_after['Wind_Bin'],
                y=curve_after['Power_kW'],
                mode='lines+markers',
                name=f'Sonrası ({after_label})',
                line=dict(color='#F47B20', width=3),
                marker=dict(color='#F47B20', size=6),
                customdata=_cd_after,
                hovertemplate=(
                    "Rüzgar: %{x:.1f} m/s<br>Güç: %{y:,.1f} kW"
                    "<br>Sapma: %{customdata[1]:+,.1f} kW<extra>Sonrası</extra>"
                    if _cd_after is not None
                    else "Rüzgar: %{x:.1f} m/s<br>Güç: %{y:,.1f} kW<extra>Sonrası</extra>"
                ),
            ),
            row=1, col=1,
        )

    # Garanti eğrisi (kırmızı kesikli)
    if has_theo and d_pc is not None:
        fig.add_trace(
            go.Scatter(
                x=d_pc[d_pc.columns[0]],
                y=d_pc[d_pc.columns[1]],
                mode='lines',
                name=f'Garanti ({m_pc})',
                line=dict(color='#e11d48', width=2.5, dash='dash'),
                hovertemplate="Rüzgar: %{x:.1f} m/s<br>Garanti: %{y:,.1f} kW<extra>Garanti</extra>",
            ),
            row=1, col=1,
        )

    # ── DELTA P BAR CHART ──
    if not curve_before.empty and not curve_after.empty:
        merged = curve_before[['Wind_Bin', 'Power_kW']].merge(
            curve_after[['Wind_Bin', 'Power_kW']],
            on='Wind_Bin', how='inner', suffixes=('_bef', '_aft'),
        )
        if not merged.empty:
            merged['Delta_P'] = merged['Power_kW_aft'] - merged['Power_kW_bef']
            colors = ['#059669' if d >= 0 else '#dc2626' for d in merged['Delta_P']]

            fig.add_trace(
                go.Bar(
                    x=merged['Wind_Bin'],
                    y=merged['Delta_P'],
                    name='ΔP (Sonrası − Öncesi)',
                    marker_color=colors,
                    hovertemplate="Rüzgar: %{x:.1f} m/s<br>ΔP: %{y:+,.1f} kW<extra></extra>",
                ),
                row=2, col=1,
            )
            fig.add_hline(y=0, line_width=1, line_dash="dot", line_color="gray", row=2, col=1)

    # ── LAYOUT ──
    note_txt = f"  ┃  {intervention_note}" if intervention_note else ""
    fig.update_layout(
        height=700,
        showlegend=True,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
        hovermode='x unified',
        title=dict(
            text=(
                f"<b>{selected_turbine}</b> — Müdahale: "
                f"{intervention_date.strftime('%d.%m.%Y')}{note_txt}"
            ),
            font=dict(size=14),
        ),
    )
    fig.update_xaxes(title_text="Rüzgar Hızı (m/s)", row=2, col=1)
    fig.update_yaxes(title_text="Aktif Güç (kW)", row=1, col=1)
    fig.update_yaxes(title_text="ΔP (kW)", row=2, col=1)

    st.plotly_chart(fig, width="stretch")

    # ── DETAYLI TABLO ──
    with st.expander("📋 Bin Bazında Detaylı Karşılaştırma Tablosu", expanded=False):
        if not curve_before.empty and not curve_after.empty:
            tbl = curve_before[['Wind_Bin', 'Power_kW', 'count']].merge(
                curve_after[['Wind_Bin', 'Power_kW', 'count']],
                on='Wind_Bin', how='outer', suffixes=('_Öncesi', '_Sonrası'),
            ).sort_values('Wind_Bin')

            if has_theo and d_pc is not None:
                tbl['Garanti_kW'] = np.interp(
                    tbl['Wind_Bin'], d_pc[d_pc.columns[0]], d_pc[d_pc.columns[1]], left=0, right=0,
                )

            tbl['ΔP_kW'] = tbl.get('Power_kW_Sonrası', 0) - tbl.get('Power_kW_Öncesi', 0)

            # Sütun yeniden adlandırma (kullanıcı dostu)
            rename_map = {
                'Wind_Bin': 'Rüzgar Bin (m/s)',
                'Power_kW_Öncesi': 'Öncesi (kW)',
                'count_Öncesi': 'N Öncesi',
                'Power_kW_Sonrası': 'Sonrası (kW)',
                'count_Sonrası': 'N Sonrası',
                'Garanti_kW': 'Garanti (kW)',
                'ΔP_kW': 'ΔP (kW)',
            }
            tbl_display = tbl.rename(columns={k: v for k, v in rename_map.items() if k in tbl.columns})

            st.dataframe(tbl_display, width="stretch", hide_index=True)

        elif not curve_before.empty:
            st.info("ℹ️ Sonrası dönemi için yeterli veri yok — sadece öncesi gösteriliyor.")
            st.dataframe(curve_before, width="stretch", hide_index=True)
        elif not curve_after.empty:
            st.info("ℹ️ Öncesi dönemi için yeterli veri yok — sadece sonrası gösteriliyor.")
            st.dataframe(curve_after, width="stretch", hide_index=True)
        else:
            st.warning("⚠️ Her iki dönem için de yeterli veri bulunamadı.")
