# -*- coding: utf-8 -*-
"""
Çoklu Dönem Power Curve Karşılaştırması (2 – 6 Bağımsız / Örtüşebilen Dönem)
=============================================================================
Örnek kullanımlar:
  - 5 Yıllık Tüm Geçmiş (Dönem 1 — Baz) vs 2023 vs 2024 vs 2025 vs Son 5 Ay
  - ➕ Dönem Ekle butonu ile 3., 4., 5., 6. dönem eğrileri üst üste çizilebilir.
  - İsteğe bağlı Referans OEM Power Curve eğrisi açılıp kapatılabilir.

Mimari Güvenceler (4 GB RAM / Windows Server 2016):
  - Sol menü tarih filtresinden bağımsız olarak diskteki `scada.parquet` dosyasından
    yalnızca seçili türbin ve gereken 5-6 sütun (PyArrow column pruning + filters) okunur.
  - Ham scatter yerine IEC 61400-12-1 `0.5 m/s` binned eğrileri çizilir (ultra hafif).
  - Her ek dönem için Baz Döneme (Dönem 1) göre Y-ekseni farkı (ΔP kW / %) ve
    X-ekseni rüzgar kayması (Δv m/s) hesaplanır.
"""
from __future__ import annotations

import datetime
import os
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

from config.data_paths import oku_scada
from config.plant_registry import get_default_plant_id
from theme import render_metric_card, render_section_header
from views.components.tab_before_after_pc import _iec_bin_curve

_MAX_PERIODS = 6
_PERIOD_PALETTE = [
    ("#1d4ed8", "circle", "🔵"),    # Dönem 1 (Baz)
    ("#f97316", "diamond", "🟠"),   # Dönem 2
    ("#16a34a", "square", "🟢"),    # Dönem 3
    ("#9333ea", "triangle-up", "🟣"),  # Dönem 4
    ("#dc2626", "cross", "🔴"),     # Dönem 5
    ("#0d9488", "star", "🩵"),      # Dönem 6
]


@st.cache_data(ttl=1800, show_spinner=False)
def _get_plant_scada_date_bounds(
    scada_path: str, file_mtime: float
) -> Tuple[Optional[datetime.date], Optional[datetime.date], Optional[str]]:
    """Diskteki tam scada.parquet dosyasının min/max tarihini Parquet metadata üzerinden (0 RAM) okur."""
    _ = file_mtime
    if not scada_path or not os.path.exists(scada_path):
        return None, None, None
    try:
        import pyarrow.parquet as pq
        from loaders.parquet_loader import get_parquet_date_bounds

        cols = pq.ParquetFile(scada_path).schema_arrow.names
        t_col = next(
            (c for c in cols if any(k in c.lower() for k in ("pctimestamp", "timestamp", "datetime", "date", "time"))),
            cols[0],
        )
        min_d, max_d = get_parquet_date_bounds(scada_path)
        if min_d is not None and max_d is not None:
            return min_d, max_d, t_col
        return None, None, t_col
    except Exception:
        return None, None, None


@st.cache_data(ttl=900, show_spinner=False)
def _load_period_slice_from_disk(
    scada_path: str,
    file_mtime: float,
    turbine: str,
    start_d: datetime.date,
    end_d: datetime.date,
    time_col: str,
    w_col: str,
    p_col: str,
    temp_col: Optional[str],
    plant_name: str = "",
    apply_yat: bool = True,
) -> pd.DataFrame:
    """4 GB RAM dostu: scada.parquet'ten yalnızca ilgili türbin, tarih penceresi ve 6-7 sütunu çeker;
    saf-normal, Gap_Filled, Data_Source ve YAT/Curtailment filtrelerini diğer Power Curve modlarıyla birebir uygular."""
    _ = file_mtime
    if not scada_path or not os.path.exists(scada_path):
        return pd.DataFrame()
    try:
        import pyarrow.parquet as pq
        avail_cols = set(pq.ParquetFile(scada_path).schema_arrow.names)
        want_cols = list(dict.fromkeys(
            c for c in (time_col, "Turbine", w_col, p_col, temp_col, "Is_Pure_Normal", "Gap_Filled", "Data_Source")
            if c and c in avail_cols
        ))
        run_c = next(
            (c for c in avail_cols if any(k in c.lower() for k in ("hourcounters average run", "run avg", "run_hours"))),
            None,
        )
        if run_c and run_c not in want_cols:
            want_cols.append(run_c)

        t_start = datetime.datetime.combine(start_d, datetime.time.min)
        t_end = datetime.datetime.combine(end_d, datetime.time.max)
        filters = [(time_col, ">=", t_start), (time_col, "<=", t_end)]
        if turbine != "Tüm Santral (Ortalama)" and "Turbine" in avail_cols:
            filters.append(("Turbine", "==", turbine))

        df = pd.read_parquet(scada_path, columns=want_cols, filters=filters)
        if df.empty:
            return df
        df[time_col] = pd.to_datetime(df[time_col], errors="coerce")
        df = df[(df[time_col].dt.date >= start_d) & (df[time_col].dt.date <= end_d)]
        if df.empty:
            return df
        if "Data_Source" in df.columns:
            df = df[df["Data_Source"] == "Orijinal"]
        if "Gap_Filled" in df.columns:
            df = df[~df["Gap_Filled"].fillna(False).astype(bool)]
        if "Is_Pure_Normal" in df.columns and not df.empty:
            _pn_m = df["Is_Pure_Normal"] == True  # noqa: E712
            if not bool(_pn_m.any()) and p_col in df.columns and bool((pd.to_numeric(df[p_col], errors="coerce") > 0).any()):
                try:
                    from loaders.daily_summary_builder import compute_pure_normal_mask
                    _rec = compute_pure_normal_mask(df, plant_name or get_default_plant_id())
                    df = df[_rec] if len(_rec) == len(df) else df[_pn_m]
                except Exception:
                    df = df[_pn_m]
            else:
                df = df[_pn_m]
        if apply_yat and not df.empty and plant_name:
            try:
                from data_processor import filter_curtailment_scada
                df = filter_curtailment_scada(df, time_col=time_col, plant_name=plant_name)
            except Exception:
                pass
        return df.reset_index(drop=True)
    except Exception:
        return pd.DataFrame()


def _compute_x_shift_metrics(b1: pd.DataFrame, b2: pd.DataFrame, rated_kw: float) -> Dict[str, Any]:
    """
    İki binned güç eğrisi (b1 = Baz, b2 = Karşılaştırılan) arasında:
    - Y-ekseni farkı: ortak rüzgar dilimlerinde ΔP (kW) ve ağırlıklı ΔP (%)
    - X-ekseni kayması: aynı güç seviyelerinde (0.15*P_rated .. 0.85*P_rated) Δv = v(Dönem 2) - v(Dönem 1) (m/s)
      * Δv > 0: sağa kaymış (aynı güç için daha çok rüzgar gerekiyor -> kötüleşme / anemometre sapması)
      * Δv < 0: sola kaymış (aynı güç için daha az rüzgar yeterli -> iyileşme)
    """
    common = pd.merge(
        b1[["ws_bin", "power_mean", "n"]],
        b2[["ws_bin", "power_mean", "n"]],
        on="ws_bin",
        suffixes=("_1", "_2"),
    )
    if common.empty:
        return {
            "common": common,
            "mean_dp_kw": None,
            "weighted_dp_pct": None,
            "mean_dv_ms": None,
            "verdict": "Yetersiz Ortak Dilim",
        }

    common["delta_kw"] = common["power_mean_2"] - common["power_mean_1"]
    common["delta_pct"] = np.where(
        common["power_mean_1"] > 50.0,
        (common["delta_kw"] / common["power_mean_1"]) * 100.0,
        np.nan,
    )

    active = common[common["power_mean_1"] >= max(50.0, 0.05 * rated_kw)]
    if not active.empty:
        w = np.minimum(active["n_1"].to_numpy(dtype=float), active["n_2"].to_numpy(dtype=float))
        tot_p1 = float(np.sum(active["power_mean_1"].to_numpy(dtype=float) * w))
        tot_dp = float(np.sum(active["delta_kw"].to_numpy(dtype=float) * w))
        weighted_dp_pct = (tot_dp / tot_p1 * 100.0) if tot_p1 > 0 else None
        mean_dp_kw = float(np.average(active["delta_kw"].to_numpy(dtype=float), weights=w)) if np.sum(w) > 0 else None
    else:
        weighted_dp_pct = None
        mean_dp_kw = None

    p_lo = max(100.0, 0.15 * rated_kw)
    p_hi = 0.85 * rated_kw
    mean_dv_ms = None
    try:
        def _monotonic_xy(bdf: pd.DataFrame):
            s = bdf.sort_values("ws_bin")
            p_arr = s["power_mean"].to_numpy(dtype=float)
            w_arr = s["ws_bin"].to_numpy(dtype=float)
            peak_idx = int(np.argmax(p_arr))
            p_sub = p_arr[: peak_idx + 1]
            w_sub = w_arr[: peak_idx + 1]
            keep = np.concatenate([[True], np.diff(p_sub) > 1.0])
            return p_sub[keep], w_sub[keep]

        p1_m, w1_m = _monotonic_xy(b1)
        p2_m, w2_m = _monotonic_xy(b2)
        if len(p1_m) >= 3 and len(p2_m) >= 3:
            lo = max(p_lo, float(p1_m.min()), float(p2_m.min()))
            hi = min(p_hi, float(p1_m.max()), float(p2_m.max()))
            if hi > lo + 100.0:
                p_grid = np.linspace(lo, hi, 20)
                v1_at_p = np.interp(p_grid, p1_m, w1_m)
                v2_at_p = np.interp(p_grid, p2_m, w2_m)
                mean_dv_ms = float(np.mean(v2_at_p - v1_at_p))
    except Exception:
        mean_dv_ms = None

    if weighted_dp_pct is None:
        verdict = "Veri Yetersiz"
    elif weighted_dp_pct >= 1.5:
        verdict = "🟢 İyileşme"
    elif weighted_dp_pct <= -1.5:
        verdict = "🔴 Kötüleşme"
    else:
        verdict = "⚪ Kararlı (±%1.5)"

    return {
        "common": common,
        "mean_dp_kw": mean_dp_kw,
        "weighted_dp_pct": weighted_dp_pct,
        "mean_dv_ms": mean_dv_ms,
        "verdict": verdict,
    }


def _preset_range(preset: str, min_d: datetime.date, max_d: datetime.date) -> Tuple[datetime.date, datetime.date]:
    if preset == "Tüm Geçmiş (Arşiv)":
        return min_d, max_d
    if preset == "Son 1 Yıl":
        return max(min_d, max_d - datetime.timedelta(days=365)), max_d
    if preset == "Son 5 Ay":
        return max(min_d, max_d - datetime.timedelta(days=150)), max_d
    if preset == "Son 3 Ay":
        return max(min_d, max_d - datetime.timedelta(days=90)), max_d
    if preset == "Son 30 Gün":
        return max(min_d, max_d - datetime.timedelta(days=30)), max_d
    return min_d, max_d


def render(**ctx) -> None:
    active_plant = ctx.get("active_plant") or st.session_state.get("selected_plant") or get_default_plant_id()
    turbines = ctx.get("turbines") or []
    w_col = ctx.get("w_col")
    p_col = ctx.get("p_col")
    temp_col_raw = ctx.get("temp_col")
    temp_col = temp_col_raw[0] if isinstance(temp_col_raw, (list, tuple)) and temp_col_raw else temp_col_raw
    pc_mapping = ctx.get("_mapping") or st.session_state.get("pc_mapping") or {}
    pc_curves = ctx.get("_curves") or st.session_state.get("pc_curves") or {}
    plant_meta = ctx.get("plant_meta") or {}
    use_density = bool(ctx.get("use_density", True))

    scada_path = str(oku_scada(active_plant))
    if not os.path.exists(scada_path):
        st.warning(f"'{active_plant}' için diskte `scada.parquet` bulunamadı.")
        return

    file_mtime = os.path.getmtime(scada_path)
    min_d, max_d, disk_time_col = _get_plant_scada_date_bounds(scada_path, file_mtime)
    if min_d is None or max_d is None:
        st.warning("SCADA arşiv tarih sınırları okunamadı.")
        return

    if "pc_cmp_period_count" not in st.session_state:
        st.session_state["pc_cmp_period_count"] = 2

    render_section_header("📅 Çoklu Dönem Power Curve Karşılaştırması")
    st.caption(
        f"📁 `{active_plant}` diskteki tam SCADA arşivi: **{min_d.strftime('%d.%m.%Y')} – {max_d.strftime('%d.%m.%Y')}** "
        f"*(Sol menü tarih filtresinden bağımsız olarak **2 ila {_MAX_PERIODS} farklı/örtüşen dönem** ekleyip üst üste kıyaslayabilirsiniz.)*"
    )

    turb_opts = list(turbines) if turbines else ["WTG01"]
    if st.session_state.get("pc_cmp_turb") not in turb_opts:
        st.session_state["pc_cmp_turb"] = turb_opts[0]
    c_top1, c_top2, c_top3, c_top4 = st.columns([1.5, 1.5, 0.9, 0.9])
    with c_top1:
        sel_turb = st.selectbox("🎯 Türbin Seçin:", turb_opts, index=0, key="pc_cmp_turb")
    with c_top2:
        show_ref = st.checkbox("📐 Referans OEM Power Curve Ekle", value=True, key="pc_cmp_show_ref")
    with c_top3:
        st.markdown("<div style='margin-top: 22px;'></div>", unsafe_allow_html=True)
        if st.button(
            "➕ Dönem Ekle",
            width="stretch",
            disabled=st.session_state["pc_cmp_period_count"] >= _MAX_PERIODS,
            key="pc_cmp_add_btn",
        ):
            st.session_state["pc_cmp_period_count"] = min(_MAX_PERIODS, st.session_state["pc_cmp_period_count"] + 1)
            st.rerun()
    with c_top4:
        st.markdown("<div style='margin-top: 22px;'></div>", unsafe_allow_html=True)
        if st.button(
            "➖ Dönem Sil",
            width="stretch",
            disabled=st.session_state["pc_cmp_period_count"] <= 2,
            key="pc_cmp_rem_btn",
        ):
            st.session_state["pc_cmp_period_count"] = max(2, st.session_state["pc_cmp_period_count"] - 1)
            st.rerun()

    n_periods = int(st.session_state["pc_cmp_period_count"])
    presets = ["Özel Tarih Aralığı", "Tüm Geçmiş (Arşiv)", "Son 1 Yıl", "Son 5 Ay", "Son 3 Ay", "Son 30 Gün"]
    default_preset_idx = [1, 3, 4, 5, 2, 0]

    period_specs: List[Dict[str, Any]] = []
    # 2'li satırlar halinde temiz dönem kartları
    for row_start in range(0, n_periods, 2):
        row_cols = st.columns(2)
        for offset in range(2):
            idx = row_start + offset
            if idx >= n_periods:
                break
            color_hex, marker_sym, icon = _PERIOD_PALETTE[idx % len(_PERIOD_PALETTE)]
            role_txt = " (Baz / Referans)" if idx == 0 else ""
            with row_cols[offset]:
                st.markdown(f"**{icon} Dönem {idx + 1}{role_txt}**")
                p_pre = st.selectbox(
                    f"Hızlı Seçim (Dönem {idx + 1}):",
                    presets,
                    index=default_preset_idx[idx % len(default_preset_idx)],
                    key=f"pc_cmp_p{idx}_pre",
                )
                ds_def, de_def = _preset_range(p_pre, min_d, max_d)
                _sk = f"pc_cmp_p{idx}_s_{p_pre}"
                _ek = f"pc_cmp_p{idx}_e_{p_pre}"
                if _sk in st.session_state and (st.session_state[_sk] < min_d or st.session_state[_sk] > max_d):
                    st.session_state[_sk] = ds_def
                if _ek in st.session_state and (st.session_state[_ek] < min_d or st.session_state[_ek] > max_d):
                    st.session_state[_ek] = de_def
                ca, cb = st.columns(2)
                with ca:
                    p_s = st.date_input(
                        f"Başlangıç (D{idx + 1})",
                        value=ds_def,
                        min_value=min_d,
                        max_value=max_d,
                        key=_sk,
                    )
                with cb:
                    p_e = st.date_input(
                        f"Bitiş (D{idx + 1})",
                        value=de_def,
                        min_value=min_d,
                        max_value=max_d,
                        key=_ek,
                    )
                period_specs.append(
                    {
                        "idx": idx + 1,
                        "start": p_s,
                        "end": p_e,
                        "color": color_hex,
                        "symbol": marker_sym,
                        "icon": icon,
                        "label": f"Dönem {idx + 1} ({p_s.strftime('%d.%m.%Y')}–{p_e.strftime('%d.%m.%Y')})",
                    }
                )

    for sp in period_specs:
        if sp["end"] < sp["start"]:
            st.error(f"Dönem {sp['idx']} için bitiş tarihi başlangıç tarihinden küçük olamaz.")
            return

    # Referans OEM güç eğrisi
    ref_df = None
    mapped_pc = pc_mapping.get(sel_turb)
    rated_kw = 3000.0
    if mapped_pc and mapped_pc in pc_curves:
        ref_df = pc_curves[mapped_pc]
        try:
            rated_kw = float(ref_df[ref_df.columns[1]].max())
        except Exception:
            pass

    _apply_yat_cmp = bool(st.session_state.get("use_curtailment_filter", True))
    loaded_periods: List[Dict[str, Any]] = []
    with st.spinner(f"{n_periods} dönem için IEC 0.5 m/s güç eğrileri hesaplanıyor..."):
        for sp in period_specs:
            df_p = _load_period_slice_from_disk(
                scada_path,
                file_mtime,
                sel_turb,
                sp["start"],
                sp["end"],
                disk_time_col,
                w_col,
                p_col,
                temp_col,
                plant_name=active_plant,
                apply_yat=_apply_yat_cmp,
            )
            b_p = (
                _iec_bin_curve(df_p, w_col, p_col, temp_col, plant_meta, sel_turb, use_density)
                .rename(columns={"Wind_Bin": "ws_bin", "Power_kW": "power_mean", "count": "n"})
                if not df_p.empty
                else pd.DataFrame()
            )
            loaded_periods.append({**sp, "df": df_p, "binned": b_p, "rows": len(df_p)})

    valid_periods = [p for p in loaded_periods if not p["binned"].empty]
    if not valid_periods:
        st.warning(f"Seçilen dönemlerde `{sel_turb}` için IEC 0.5 m/s dilimleme yapılacak yeterli temiz veri bulunamadı.")
        return

    empty_labels = [f"Dönem {p['idx']}" for p in loaded_periods if p["binned"].empty]
    if empty_labels:
        st.warning(f"⚠️ Yeterli temiz veri bulunamayan dönem(ler) grafiğe çizilmedi: {', '.join(empty_labels)}")

    base_p = valid_periods[0]
    if ref_df is None:
        rated_kw = float(max(p["binned"]["power_mean"].max() for p in valid_periods))

    # Her ek dönem için Baz Döneme (valid_periods[0]) göre fark metrikleri
    comparisons: List[Dict[str, Any]] = []
    for p in valid_periods[1:]:
        m = _compute_x_shift_metrics(base_p["binned"], p["binned"], rated_kw)
        comparisons.append({"period": p, "metrics": m})

    # 2 dönem varsa üstte klasik 4 KPI kartı; 3+ dönem varsa özet karşılaştırma tablosu
    if len(comparisons) == 1:
        m = comparisons[0]["metrics"]
        p2 = comparisons[0]["period"]
        k1, k2, k3, k4 = st.columns(4)
        with k1:
            dp_pct = m["weighted_dp_pct"]
            render_metric_card(
                f"Ağırlıklı Güç Farkı (D{p2['idx']} − D{base_p['idx']})",
                f"{dp_pct:+.2f}%" if dp_pct is not None else "—",
                "Y-ekseni net değişim",
                "green" if (dp_pct or 0) >= 1.0 else ("red" if (dp_pct or 0) <= -1.0 else "blue"),
            )
        with k2:
            dp_kw = m["mean_dp_kw"]
            render_metric_card(
                "Ort. Güç Farkı (ΔP)",
                f"{dp_kw:+.1f} kW" if dp_kw is not None else "—",
                "ortak rüzgar dilimlerinde",
                "green" if (dp_kw or 0) >= 20 else ("red" if (dp_kw or 0) <= -20 else "blue"),
            )
        with k3:
            dv = m["mean_dv_ms"]
            render_metric_card(
                "X-Ekseni Kayması (Δv)",
                f"{dv:+.3f} m/s" if dv is not None else "—",
                "sola = iyileşme · sağa = kötüleşme",
                "green" if (dv is not None and dv <= -0.1) else ("red" if (dv is not None and dv >= 0.1) else "purple"),
            )
        with k4:
            render_metric_card(
                "Genel Değerlendirme",
                m["verdict"],
                f"D{base_p['idx']}: {base_p['rows']:,} · D{p2['idx']}: {p2['rows']:,}",
                "green" if "İyileşme" in m["verdict"] else ("red" if "Kötüleşme" in m["verdict"] else "blue"),
            )
    elif len(comparisons) > 1:
        sum_rows = []
        for c_item in comparisons:
            p = c_item["period"]
            m = c_item["metrics"]
            sum_rows.append(
                {
                    "Karşılaştırılan Dönem": f"{p['icon']} {p['label']}",
                    "Temiz Dilim (10-dk)": f"{p['rows']:,}",
                    f"Ağırlıklı Fark vs D{base_p['idx']} (%)": round(m["weighted_dp_pct"], 2) if m["weighted_dp_pct"] is not None else None,
                    "Ort. Güç Farkı ΔP (kW)": round(m["mean_dp_kw"], 1) if m["mean_dp_kw"] is not None else None,
                    "X-Ekseni Kayması Δv (m/s)": round(m["mean_dv_ms"], 3) if m["mean_dv_ms"] is not None else None,
                    "Durum": m["verdict"],
                }
            )
        st.markdown(f"**📊 Baz Döneme (`Dönem {base_p['idx']}`) Göre Çoklu Dönem Özet Tablosu:**")
        st.dataframe(pd.DataFrame(sum_rows), width="stretch", hide_index=True)

    # Ana Grafik: Üstte Tüm Dönem Eğrileri + Opsiyonel OEM Referans; Altta Baz Döneme Göre ΔP (kW)
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.09,
        row_heights=[0.70, 0.30],
        subplot_titles=(
            f"{sel_turb} — Çoklu Dönem Power Curve Karşılaştırması ({'IEC Yoğunluk Düzeltmeli' if use_density else 'Standart'})",
            f"Rüzgar Dilimine Göre Güç Farkı: ΔP = Dönem N − Dönem {base_p['idx']} (kW)",
        ),
    )

    if show_ref and ref_df is not None and len(ref_df.columns) >= 2:
        fig.add_trace(
            go.Scatter(
                x=ref_df[ref_df.columns[0]],
                y=ref_df[ref_df.columns[1]],
                mode="lines",
                name=f"📐 OEM Referans ({mapped_pc})",
                line=dict(color="#334155", width=2.0, dash="dash"),
            ),
            row=1,
            col=1,
        )

    for p in valid_periods:
        bp = p["binned"]
        fig.add_trace(
            go.Scatter(
                x=bp["ws_bin"],
                y=bp["power_mean"],
                mode="lines+markers",
                name=f"{p['icon']} {p['label']}",
                line=dict(color=p["color"], width=2.8 if p["idx"] == base_p["idx"] else 2.4),
                marker=dict(size=6, symbol=p["symbol"]),
                customdata=bp["n"],
                hovertemplate=f"Rüzgar: %{{x:.1f}} m/s<br>Dönem {p['idx']}: %{{y:,.1f}} kW (n=%{{customdata}})<extra></extra>",
            ),
            row=1,
            col=1,
        )

    for c_item in comparisons:
        p = c_item["period"]
        comm = c_item["metrics"]["common"]
        if not comm.empty:
            if len(comparisons) == 1:
                bar_colors = ["#16a34a" if v >= 0 else "#dc2626" for v in comm["delta_kw"]]
                fig.add_trace(
                    go.Bar(
                        x=comm["ws_bin"],
                        y=comm["delta_kw"],
                        name=f"ΔP (D{p['idx']} − D{base_p['idx']})",
                        marker_color=bar_colors,
                        hovertemplate="Rüzgar: %{x:.1f} m/s<br>ΔP: %{y:+,.1f} kW<extra></extra>",
                    ),
                    row=2,
                    col=1,
                )
            else:
                fig.add_trace(
                    go.Scatter(
                        x=comm["ws_bin"],
                        y=comm["delta_kw"],
                        mode="lines+markers",
                        name=f"ΔP (D{p['idx']} − D{base_p['idx']})",
                        line=dict(color=p["color"], width=2.0),
                        marker=dict(size=5, symbol=p["symbol"]),
                        hovertemplate=f"Rüzgar: %{{x:.1f}} m/s<br>ΔP (D{p['idx']}−D{base_p['idx']}): %{{y:+,.1f}} kW<extra></extra>",
                    ),
                    row=2,
                    col=1,
                )

    fig.add_hline(y=0, line_color="#475569", line_width=1, row=2, col=1)
    fig.update_yaxes(title_text="Aktif Güç (kW)", row=1, col=1)
    fig.update_yaxes(title_text="ΔP (kW)", row=2, col=1)
    fig.update_xaxes(title_text="Rüzgar Hızı (m/s)", row=2, col=1)
    fig.update_layout(
        height=580,
        margin=dict(l=20, r=20, t=45, b=20),
        legend=dict(orientation="h", y=1.12, x=0),
        hovermode="x unified",
    )
    st.plotly_chart(fig, width="stretch")

    # Birleşik 0.5 m/s sayısal tablo (tüm dönemler yan yana)
    merged_tbl = valid_periods[0]["binned"][["ws_bin", "power_mean"]].rename(
        columns={"ws_bin": "Rüzgar (m/s)", "power_mean": f"Dönem {valid_periods[0]['idx']} (kW)"}
    )
    for p in valid_periods[1:]:
        sub_t = p["binned"][["ws_bin", "power_mean"]].rename(
            columns={"ws_bin": "Rüzgar (m/s)", "power_mean": f"Dönem {p['idx']} (kW)"}
        )
        merged_tbl = pd.merge(merged_tbl, sub_t, on="Rüzgar (m/s)", how="outer")
    merged_tbl = merged_tbl.sort_values("Rüzgar (m/s)").reset_index(drop=True)
    with st.expander("📋 0.5 m/s Rüzgar Dilimi Bazında Tüm Dönemler Sayısal Tablosu", expanded=False):
        st.dataframe(merged_tbl.round(1), width="stretch", hide_index=True)
