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
from loaders.column_resolver import resolve_run_counter_col
from loaders.metadata_loader import resolve_turbine_meta

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────
# IEC Binning Engine  (tab_power_curve.py ile aynı mantık)
# ─────────────────────────────────────────────────────────────────────

def _apply_density_norm(df, w_col, temp_col, plant_meta, turbine, use_density):
    """Rüzgar hızına IEC 61400-12-1 yoğunluk düzeltmesi uygular.
    Döndürür: normalleştirilmiş rüzgar hızı dizisi (np.ndarray).
    """
    t_meta = resolve_turbine_meta(plant_meta, turbine)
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
    _run_col = resolve_run_counter_col(df_running.columns)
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


def _apply_quality_filters(df, p_col, plant_name=None):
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

    # Saf-normal filtresi (eksik/etiketlenmemiş aylarda tüm satırlar False kalmışsa anlık hesapla)
    if 'Is_Pure_Normal' in out.columns and not out.empty:
        _pn_mask = out['Is_Pure_Normal'] == True
        if not bool(_pn_mask.any()) and p_col in out.columns and bool((pd.to_numeric(out[p_col], errors='coerce') > 0).any()):
            try:
                from loaders.daily_summary_builder import compute_pure_normal_mask
                _pn_plant = plant_name or st.session_state.get('selected_plant') or get_default_plant_id()
                _recomp = compute_pure_normal_mask(out, _pn_plant)
                if len(_recomp) == len(out):
                    out = out[_recomp]
                else:
                    out = out[_pn_mask]
            except Exception:
                out = out[_pn_mask]
        else:
            out = out[_pn_mask]

    # YAT filtresi
    try:
        from data_processor import filter_curtailment_scada
        _yat_on = st.session_state.get('use_curtailment_filter', True)
        _yat_plant = plant_name or st.session_state.get('selected_plant') or get_default_plant_id()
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
    # Takvim sınırları sol menüdeki 'Son 1 Ay' filtresine takılmaması için doğrudan
    # diskteki tam scada.parquet tarih aralığından okunur (Parquet metadata ~5 ms).
    _active_plant_ba = ctx.get("active_plant") or st.session_state.get("selected_plant") or ""
    _ts = pd.to_datetime(df_raw[t_col], errors='coerce')
    _mem_min = _ts.min()
    _mem_max = _ts.max()
    _disk_min, _disk_max = None, None
    _scada_disk_path = ""
    if _active_plant_ba:
        try:
            from config.data_paths import oku_scada
            from loaders.parquet_loader import get_parquet_date_bounds
            _scada_disk_path = str(oku_scada(_active_plant_ba))
            if _scada_disk_path:
                _disk_min, _disk_max = get_parquet_date_bounds(_scada_disk_path)
        except Exception as _ex_b:
            logger.debug("Disk SCADA tarih sınırları alınamadı (%s): %s", _active_plant_ba, _ex_b)

    data_min = _disk_min if _disk_min is not None else _mem_min
    data_max = _disk_max if _disk_max is not None else _mem_max
    data_min_date = data_min.date() if hasattr(data_min, 'date') else (data_min if data_min is not None else datetime.date.today() - datetime.timedelta(days=365))
    data_max_date = data_max.date() if hasattr(data_max, 'date') else (data_max if data_max is not None else datetime.date.today())

    _ba_jump = st.session_state.pop("_pending_ba_jump", None)
    if isinstance(_ba_jump, dict):
        _j_turb = _ba_jump.get("turbine")
        if _j_turb in turbines:
            st.session_state["ba_turb_sel"] = _j_turb
            st.session_state[f"ba_op_log_sel_{_j_turb}"] = "— Manuel Tarih Girişi —"
        elif st.session_state.get("ba_turb_sel") in turbines:
            st.session_state[f"ba_op_log_sel_{st.session_state['ba_turb_sel']}"] = "— Manuel Tarih Girişi —"
        _j_date = _ba_jump.get("date")
        if _j_date is not None:
            try:
                if isinstance(_j_date, datetime.datetime):
                    _parsed_jd = _j_date.date()
                elif isinstance(_j_date, datetime.date):
                    _parsed_jd = _j_date
                elif hasattr(_j_date, "date"):
                    _parsed_jd = _j_date.date()
                else:
                    _parsed_jd = datetime.date.fromisoformat(str(_j_date)[:10])
                st.session_state["ba_intervention_date"] = max(
                    data_min_date, min(_parsed_jd, data_max_date)
                )
            except Exception as _jd_ex:
                logger.debug("Bozulma/iyileşme atlama tarihi çözümlenemedi: %s", _jd_ex)
        if _ba_jump.get("note"):
            st.session_state["ba_note"] = str(_ba_jump["note"])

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

    _window_opts = {
        "7 Gün": 7,
        "14 Gün": 14,
        "30 Gün": 30,
        "60 Gün": 60,
        "90 Gün": 90,
        "180 Gün": 180,
        "360 Gün": 360,
        "540 Gün": 540,
        "720 Gün": 720,
    }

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

    # Türbine göre filtrele — pencere bellekteki df_raw sınırlarını aşıyorsa
    # yalnızca [before_start, after_end] aralığını Parquet pushdown ile diskten oku (RAM dostu)
    _src_df = df_raw
    _need_disk_window = (
        bool(_scada_disk_path)
        and (
            pd.isna(_mem_min)
            or pd.isna(_mem_max)
            or before_start < pd.Timestamp(_mem_min)
            or after_end > pd.Timestamp(_mem_max)
        )
    )
    if _need_disk_window:
        try:
            from loaders.parquet_loader import load_parquet_cached
            _win_df = load_parquet_cached(
                _scada_disk_path,
                start_date=before_start.date().isoformat(),
                end_date=after_end.date().isoformat(),
                copy=False,
            )
            if _win_df is not None and not _win_df.empty and 'Turbine' in _win_df.columns:
                _src_df = _win_df
        except Exception as _ex_win:
            logger.debug("Pencere bazlı SCADA okuma atlandı (%s): %s", _active_plant_ba, _ex_win)

    turb_mask = _src_df['Turbine'] == selected_turbine
    df_turb = _src_df.loc[turb_mask].copy()
    if df_turb.empty:
        st.warning(f"⚠️ {selected_turbine} için veri bulunamadı.")
        return

    df_turb[t_col] = pd.to_datetime(df_turb[t_col], errors='coerce')

    # Kalite filtrelerini uygula (tab_power_curve ile aynı)
    df_turb = _apply_quality_filters(df_turb, p_col, plant_name=_active_plant_ba)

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

    # session_state + merkezi power_curves.parquet / pc_mapping.parquet fallback
    if not has_theo:
        from services.plant_data_service import ensure_plant_power_curve_state

        _ba_plant = _active_plant_ba or st.session_state.get('selected_plant', '')
        _ss_map, _ss_cur = ensure_plant_power_curve_state(_ba_plant, st.session_state)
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

    # ── IEC 61400-12-1 ENERJİ-AĞIRLIKLI & ORTAK-BİN SAPMA HESABI ──
    from calculators.power_curve_comparison import (
        compute_before_after_metrics,
        format_compact_coverage_label,
        format_coverage_notice,
    )

    ba_metrics = compute_before_after_metrics(curve_before, curve_after)
    dev_before = ba_metrics.dev_before
    dev_after = ba_metrics.dev_after
    improvement = ba_metrics.improvement_pp
    est_gain = ba_metrics.est_gain_mwh

    _bef_help = "Garanti eğrisine göre enerji-ağırlıklı sapma (IEC 61400-12-1, ortak rüzgâr binleri)"
    if ba_metrics.used_common_bins and ba_metrics.only_before_bins and pd.notna(ba_metrics.dev_before_all):
        _bef_help += f" · Tüm Öncesi binleri: {ba_metrics.dev_before_all:+.2f}%"
    _aft_help = "Garanti eğrisine göre enerji-ağırlıklı sapma (IEC 61400-12-1, ortak rüzgâr binleri)"
    if ba_metrics.used_common_bins and ba_metrics.only_after_bins and pd.notna(ba_metrics.dev_after_all):
        _aft_help += f" · Tüm Sonrası binleri: {ba_metrics.dev_after_all:+.2f}%"

    # ── KPI KARTLARI ──
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.metric(
            "🔵 Öncesi Sapma",
            f"{dev_before:+.2f} %" if pd.notna(dev_before) else "—",
            help=_bef_help,
        )
    with k2:
        st.metric(
            "🟠 Sonrası Sapma",
            f"{dev_after:+.2f} %" if pd.notna(dev_after) else "—",
            help=_aft_help,
        )
    with k3:
        _imp_str = f"{improvement:+.2f} puan" if pd.notna(improvement) else "—"
        _rel_delta = (
            f"{ba_metrics.relative_gain_pct:+.2f}% göreli"
            if pd.notna(ba_metrics.relative_gain_pct)
            else (_imp_str if pd.notna(improvement) else None)
        )
        st.metric(
            "📈 Net İyileşme",
            _imp_str,
            delta=_rel_delta,
            delta_color="normal",
            help=(
                "Ortak rüzgâr binlerinde ortak rüzgâr dağılımıyla (Sonrası − Öncesi) "
                "enerji-ağırlıklı sapma farkı (yüzde puan). Alt satır göreli üretim artışıdır."
            ),
        )
    with k4:
        st.metric(
            "⚡ Tahmini Aylık Kazanç",
            f"{est_gain:+.1f} MWh" if pd.notna(est_gain) else "—",
            help=(
                "Ortak rüzgâr binlerinde muhafazakâr aylık enerji kazancı tahmini "
                "(720 saat/ay; Sonrası'nda verisi olmayan binler ΔP = 0 kabul edilir)"
            ),
        )

    # Yoğunluk düzeltmesi & ortak-bin kapsamı bilgisi
    if use_density:
        t_meta = resolve_turbine_meta(plant_meta, selected_turbine)
        h_alt = float(t_meta.get('total_hub_altitude_m', 550.0))
        rho_ref_lbl = resolve_reference_density(t_meta)
        st.caption(
            f"⚡ **IEC 61400-12-1 Düzeltmesi Aktif** — `{selected_turbine}` "
            f"(Toplam Rakım: **{h_alt:.0f} m** · Referans Yoğunluk: **{rho_ref_lbl:.3f} kg/m³**)"
        )

    _cov_level, _cov_msg = format_coverage_notice(ba_metrics)
    if _cov_level == "warning":
        st.warning(f"⚠️ {_cov_msg}")
    elif _cov_level == "info":
        st.info(f"ℹ️ {_cov_msg}")
    elif _cov_level == "caption":
        st.caption(_cov_msg)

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
    # Sunucu tarafı stride alt-örnekleme: dönem başına en fazla 1500 nokta.
    show_scatter = st.session_state.get('show_scatter_plots', False)
    _SCAT_CAP = 1500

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
                idx = idx[:: max(1, len(idx) // _SCAT_CAP)]

            fig.add_trace(
                go.Scattergl(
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

    # ── TEAMS WEBHOOK İLE PAYLAŞ (MEVCUT FİLTRE & GRAFİK GÖRSELİ) ──
    with st.expander("📨 Teams Kanalına Gönder (Mevcut Filtre ile)", expanded=False):
        from teams_notifier import (
            get_webhook_for_plant,
            save_plant_webhook,
            send_teams_before_after_card,
        )
        _plant_lbl = _active_plant_ba or str(st.session_state.get('selected_plant', '') or 'Santral')
        _wh_url, _wh_src = get_webhook_for_plant(_plant_lbl)
        _src_badge = {
            "plant": f"🏭 Santrale Özel Webhook (`{_plant_lbl}`)",
            "global": "🌐 Genel Teams Webhook (santrale özel tanımlı değil)",
            "none": "⚠️ Kayıtlı Webhook yok — aşağıdan ekleyebilirsiniz",
        }.get(_wh_src, "")
        st.caption(f"**Aktif Hedef:** {_src_badge}")

        _tc1, _tc2 = st.columns([2, 1])
        with _tc1:
            _teams_note = st.text_input(
                "Ek Not / Mesaj (Opsiyonel):",
                value=intervention_note or "",
                placeholder="Örn: Pitch kalibrasyonu sonrası iyileşme doğrulandı",
                key=f"ba_teams_note_{_plant_lbl}_{selected_turbine}",
            )
        with _tc2:
            _wh_scope = st.radio(
                "Webhook Kayıt Kapsamı",
                ["Santrale Özel", "Genel"],
                horizontal=True,
                key=f"ba_wh_scope_{_plant_lbl}",
            )

        _wh_input = st.text_input(
            f"Teams Webhook URL ({_plant_lbl} / Genel):",
            value=_wh_url,
            type="password",
            placeholder="https://...powerplatform.com/... veya https://...office.com/webhook/...",
            key=f"ba_wh_url_{_plant_lbl}",
        )

        _pc_x_arr = d_pc[d_pc.columns[0]].to_numpy(dtype=float) if (has_theo and d_pc is not None) else None
        _pc_y_arr = d_pc[d_pc.columns[1]].to_numpy(dtype=float) if (has_theo and d_pc is not None) else None
        _bef_rng = f"{before_start.strftime('%d.%m.%Y')} → {int_dt.strftime('%d.%m.%Y')}"
        _aft_rng = f"{int_dt.strftime('%d.%m.%Y')} → {after_end.strftime('%d.%m.%Y')}"
        _db_str = f"{dev_before:+.2f}%" if pd.notna(dev_before) else "—"
        _da_str = f"{dev_after:+.2f}%" if pd.notna(dev_after) else "—"
        _imp_s = f"{improvement:+.2f} puan" if pd.notna(improvement) else "—"
        _eg_s = f"{est_gain:+.1f} MWh/ay" if pd.notna(est_gain) else "—"
        _cov_compact = format_compact_coverage_label(ba_metrics)

        _b1, _b2, _b3 = st.columns([1.2, 1.3, 1.5])
        with _b1:
            if st.button("💾 Webhook Kaydet", key=f"ba_wh_save_{_plant_lbl}", width="stretch"):
                save_plant_webhook(_plant_lbl, _wh_input, as_global=(_wh_scope == "Genel"))
                st.success("✅ Teams Webhook URL kaydedildi.")
        with _b2:
            _do_preview = st.button("👁️ Görsel Önizleme", key=f"ba_wh_prev_{_plant_lbl}_{selected_turbine}", width="stretch")
        with _b3:
            _do_send = st.button("📨 Teams'e Gönder", type="primary", key=f"ba_wh_send_{_plant_lbl}_{selected_turbine}", width="stretch")

        if _do_preview or _do_send:
            from services.before_after_card_renderer import render_before_after_snapshot
            with st.spinner("Grafik görseli hazırlanıyor..."):
                _img_bytes, _img_mime = render_before_after_snapshot(
                    curve_before=curve_before,
                    curve_after=curve_after,
                    plant_name=_plant_lbl,
                    turbine=selected_turbine,
                    intervention_date_str=intervention_date.strftime("%d.%m.%Y"),
                    before_days=int(before_days),
                    after_days=int(after_days),
                    dev_before=dev_before,
                    dev_after=dev_after,
                    improvement=improvement,
                    est_gain_mwh=est_gain,
                    pc_x=_pc_x_arr,
                    pc_y=_pc_y_arr,
                    use_density=bool(use_density),
                    note=_teams_note,
                    coverage_note=_cov_compact,
                    max_kb=20,
                )
            if _do_preview:
                st.image(_img_bytes, caption=f"Teams Kart Görseli Önizleme ({len(_img_bytes)/1024:.1f} KB · {_img_mime})", use_container_width=True)
            if _do_send:
                _u_obj = st.session_state.get("user") or {}
                _sender = _u_obj.get("name") or st.session_state.get("username") or ""
                ok_t, msg_t = send_teams_before_after_card(
                    plant_name=_plant_lbl,
                    turbine=selected_turbine,
                    intervention_date_str=intervention_date.strftime("%d.%m.%Y"),
                    before_range_str=_bef_rng,
                    after_range_str=_aft_rng,
                    dev_before_str=_db_str,
                    dev_after_str=_da_str,
                    improvement_str=_imp_s,
                    est_gain_str=_eg_s,
                    image_bytes=_img_bytes,
                    image_mime=_img_mime,
                    note=_teams_note,
                    sender_name=_sender,
                    webhook_url_override=_wh_input,
                )
                if ok_t:
                    st.success(f"✅ {msg_t}")
                else:
                    st.error(f"❌ {msg_t}")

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

            tbl['ΔP_kW'] = tbl['Power_kW_Sonrası'] - tbl['Power_kW_Öncesi']
            _in_bef = tbl['Power_kW_Öncesi'].notna()
            _in_aft = tbl['Power_kW_Sonrası'].notna()
            tbl['Kıyaslama'] = np.where(
                _in_bef & _in_aft,
                "✅ Ortak",
                np.where(_in_bef, "🔵 Sadece Öncesi", "🟠 Sadece Sonrası"),
            )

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
