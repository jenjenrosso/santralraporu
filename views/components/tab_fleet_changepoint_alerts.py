# -*- coding: utf-8 -*-
"""
Toplu Bozulma & Olası OEM Yazılım Müdahalesi Tespiti Sekmesi (Yalnızca mskaraoglu).

Santraldeki tüm türbinlerin kırılma tarihlerini eşzamanlılık penceresinde (varsayılan <=2 gün,
>=2 türbin) tarayarak bireysel arızalardan ayrı olarak filo/model bazlı toplu bozulma ve
iyileşmeleri, Event Log (±2 gün) kanıtları ve zaman çizelgesiyle birlikte sunar.
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from services.pc_changepoint_service import (
    analyze_plant_changepoints,
    analyze_plant_synchronized_clusters,
)
from views.components.changepoint_cluster_banner import render_synchronized_cluster_banners


def _render_fleet_timeline_chart(
    summary_rows: list,
    deg_clusters: list,
    imp_clusters: list,
    turb_date_map: dict,
) -> None:
    """Tüm türbinlerin kırılma tarihlerini ve eşzamanlı toplu olay bantlarını hafif scatter grafikte çizer."""
    if not summary_rows:
        return

    df_pts = pd.DataFrame(summary_rows)
    if df_pts.empty or "_sort_date" not in df_pts.columns:
        return

    df_pts["dt"] = pd.to_datetime(df_pts["_sort_date"])
    df_pts["is_deg"] = df_pts["Değişim (Puan)"] < 0
    df_pts["is_cluster"] = [
        (str(t), d) in turb_date_map
        for t, d in zip(df_pts["Türbin"], df_pts["_sort_date"])
    ]

    fig = go.Figure()

    # Toplu bozulma / iyileşme tarih bantlarını arka planda vurgula
    for c in deg_clusters:
        x0 = pd.Timestamp(c["start_date"]) - pd.Timedelta(hours=12)
        x1 = pd.Timestamp(c["end_date"]) + pd.Timedelta(hours=12)
        fig.add_vrect(
            x0=x0,
            x1=x1,
            fillcolor="rgba(220, 38, 38, 0.14)",
            line_width=1,
            line_color="rgba(220, 38, 38, 0.45)",
            annotation_text=f"⚠️ {c['turbine_count']}t",
            annotation_position="top left",
            annotation_font=dict(size=10, color="#991b1b"),
        )
    for c in imp_clusters:
        x0 = pd.Timestamp(c["start_date"]) - pd.Timedelta(hours=12)
        x1 = pd.Timestamp(c["end_date"]) + pd.Timedelta(hours=12)
        fig.add_vrect(
            x0=x0,
            x1=x1,
            fillcolor="rgba(22, 163, 74, 0.10)",
            line_width=1,
            line_dash="dot",
            line_color="rgba(22, 163, 74, 0.4)",
        )

    traces = [
        ("Toplu Bozulma", df_pts[df_pts["is_deg"] & df_pts["is_cluster"]], "#dc2626", "triangle-down", 13),
        ("Bireysel Bozulma", df_pts[df_pts["is_deg"] & ~df_pts["is_cluster"]], "rgba(220,38,38,0.45)", "circle", 8),
        ("Toplu İyileşme", df_pts[~df_pts["is_deg"] & df_pts["is_cluster"]], "#16a34a", "triangle-up", 13),
        ("Bireysel İyileşme", df_pts[~df_pts["is_deg"] & ~df_pts["is_cluster"]], "rgba(22,163,74,0.45)", "circle", 8),
    ]
    for name, sub, color, sym, sz in traces:
        if sub.empty:
            continue
        fig.add_trace(
            go.Scatter(
                x=sub["dt"],
                y=sub["Türbin"],
                mode="markers",
                name=name,
                marker=dict(color=color, symbol=sym, size=sz, line=dict(width=1, color="#ffffff")),
                customdata=sub[["Tarih", "Öncesi (%)", "Sonrası (%)", "Değişim (Puan)", "Güven (t)"]].to_numpy(),
                hovertemplate=(
                    "<b>%{y}</b> · %{customdata[0]}<br>"
                    "Öncesi → Sonrası: <b>%{customdata[1]:+.2f}% → %{customdata[2]:+.2f}%</b><br>"
                    "Kalıcı Fark: <b>%{customdata[3]:+.2f} puan</b> (|t|=%{customdata[4]:.1f})"
                    "<extra>" + name + "</extra>"
                ),
            )
        )

    n_turbs = max(6, df_pts["Türbin"].nunique())
    fig.update_layout(
        title="<b>Santral Geneli Kırılma Zaman Çizelgesi (Eşzamanlı Toplu Olaylar Vurgulu)</b>",
        xaxis_title="Tarih",
        yaxis_title="Türbin",
        yaxis=dict(categoryorder="category descending"),
        height=min(620, max(320, 26 * n_turbs + 120)),
        margin=dict(t=65, b=40, l=65, r=25),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        hovermode="closest",
    )
    st.plotly_chart(fig, width="stretch")


def _cp_fleet_signature(
    plant_id, baseline_mode, min_delta_pct, min_seg_days,
    window_days, min_turbines, event_check,
):
    """Filo tarama imzası: herhangi bir parametre değişince bayat sonuç gösterilmez."""
    return (
        str(plant_id),
        str(baseline_mode),
        float(min_delta_pct),
        int(min_seg_days),
        int(window_days),
        int(min_turbines),
        bool(event_check),
    )


def _cp_fleet_cached_result(session_dict, sig):
    """İmza eşleşirse saklı filo tarama sonucu sözlüğü, yoksa None (saf fonksiyon)."""
    try:
        if session_dict.get("cp_fleet_scan_sig") == sig and "cp_fleet_scan_res" in session_dict:
            _cached = session_dict["cp_fleet_scan_res"]
            if isinstance(_cached, dict):
                return _cached
    except Exception:
        return None
    return None


def render_fleet_changepoint_alerts_tab(
    plant_id: str,
    turbines: list,
) -> None:
    del turbines
    st.markdown(
        """
        <div style="background: linear-gradient(135deg, rgba(153,27,27,0.07) 0%, rgba(234,88,12,0.08) 100%);
                    border-left: 4px solid #dc2626; padding: 11px 16px; border-radius: 8px; margin-bottom: 14px;">
            <span style="font-size: 14px; font-weight: 700; color: #7f1d1d;">
                🚨 Toplu Bozulma &amp; Olası OEM Yazılım / Parametre Müdahalesi Tespiti
            </span><br>
            <span style="font-size: 12.5px; color: #475569;">
                Santraldeki tüm türbinlerin kalıcı performans kırılmalarını eşzamanlılık penceresinde (varsayılan ≤2 gün, ≥2 türbin) tarar;
                aynı dönemde birden fazla türbinde başlayan bozulma/iyileşmeleri ve Event Log (±2 gün) servis/yazılım kanıtlarını tek ekranda toplar.
            </span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if not plant_id or plant_id == "Tümü":
        st.info("Lütfen analiz için spesifik bir santral seçiniz.")
        return

    c1, c2, c3, c4, c5 = st.columns([1.35, 1.0, 0.85, 0.95, 0.85])
    with c1:
        _mode_opts = {
            "Mutlak Teorik PC Sapması (%)": "absolute",
            "Eş-Model Filo Medyanına Göre (Mevsim Etkisiz)": "peer_relative",
        }
        _mode_lbl = st.selectbox(
            "📐 Kıyaslama Referansı:",
            options=list(_mode_opts.keys()),
            index=0,
            key="cp_fleet_baseline_mode",
            help="Eş-Model Filo Medyanı seçilse bile tüm filonun birlikte kaydığı olaylar Mutlak PC korumasıyla ayrıca yakalanır.",
        )
        baseline_mode = _mode_opts[_mode_lbl]
    with c2:
        min_delta_pct = st.slider(
            "Min. Kalıcı Sapma (Puan %)",
            min_value=1.0,
            max_value=6.0,
            value=1.5,
            step=0.5,
            key="cp_fleet_min_delta",
        )
    with c3:
        min_seg_days = st.selectbox(
            "Min. Rejim (Gün)",
            options=[15, 25, 45, 60],
            index=1,
            key="cp_fleet_min_days",
        )
    with c4:
        cluster_window_days = st.slider(
            "Maks. Tarih Yakınlığı (Gün)",
            min_value=1,
            max_value=5,
            value=2,
            step=1,
            key="cp_fleet_window_days",
        )
    with c5:
        cluster_min_turbines = st.slider(
            "Min. Türbin",
            min_value=2,
            max_value=5,
            value=2,
            step=1,
            key="cp_fleet_min_turbines",
        )

    cluster_event_check = st.toggle(
        "📋 Event Log (±2 gün) Yazılım / Servis Çapraz Kontrolü",
        value=True,
        key="cp_fleet_event_check",
    )

    # P2-K10: çift ağır tarama (bitişik rejim + event çapraz kontrol) yalnızca butonla çalışır.
    _fleet_sig = _cp_fleet_signature(
        plant_id, baseline_mode, min_delta_pct, min_seg_days,
        cluster_window_days, cluster_min_turbines, cluster_event_check,
    )
    _fleet_scan_now = st.button(
        "🔍 Taramayı Başlat",
        key="cp_fleet_run_scan",
        type="primary",
        help="Tam-geçmiş filo taramasını başlatır (ağır hesap yalnızca bu butonla çalışır).",
    )
    if _fleet_scan_now:
        with st.spinner("⏳ Filo geçmişi taranıyor (veri boyutuna göre ilk çalıştırmada sürebilir)..."):
            _fresh_all = analyze_plant_changepoints(
                plant_id=plant_id,
                min_segment_days=int(min_seg_days),
                min_delta_pct=float(min_delta_pct),
                baseline_mode=baseline_mode,
            )
            _fresh_clusters = analyze_plant_synchronized_clusters(
                plant_id=plant_id,
                min_segment_days=int(min_seg_days),
                min_delta_pct=float(min_delta_pct),
                baseline_mode=baseline_mode,
                window_days=int(cluster_window_days),
                min_turbines=int(cluster_min_turbines),
                include_event_evidence=bool(cluster_event_check),
                res_active=_fresh_all,
            )
        st.session_state["cp_fleet_scan_sig"] = _fleet_sig
        st.session_state["cp_fleet_scan_res"] = {
            "res_all": _fresh_all,
            "cluster_res": _fresh_clusters,
        }
        res_all = _fresh_all
        cluster_res = _fresh_clusters
    else:
        _fleet_cached = _cp_fleet_cached_result(st.session_state, _fleet_sig)
        if _fleet_cached is None:
            if "cp_fleet_scan_res" in st.session_state:
                st.warning(
                    "⚠️ Santral veya parametreler değişti — bayat sonuç gizlendi. "
                    "Güncel tarama için **🔍 Taramayı Başlat** butonuna basın."
                )
                st.session_state.pop("cp_fleet_scan_res", None)
                st.session_state.pop("cp_fleet_scan_sig", None)
            else:
                st.info(
                    "ℹ️ Parametreleri seçip **🔍 Taramayı Başlat** butonuna basın. "
                    "Tarama yalnızca istek üzerine çalışır (RAM koruması)."
                )
            return
        res_all = _fleet_cached["res_all"]
        cluster_res = _fleet_cached["cluster_res"]

    deg_clusters = cluster_res.get("degradation_clusters") or []
    imp_clusters = cluster_res.get("improvement_clusters") or []
    turb_date_map = cluster_res.get("turbine_date_map") or {}
    summary_rows = res_all.get("summary_rows") or []
    high_susp_count = sum(1 for c in deg_clusters if c.get("suspicion_level") == "high")

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("🚨 Toplu Bozulma Olayı", f"{len(deg_clusters)}")
    k2.metric("🔴 Yüksek OEM Şüphesi", f"{high_susp_count}")
    k3.metric("🟢 Toplu İyileşme Olayı", f"{len(imp_clusters)}")
    k4.metric("🌐 Toplam Filo Kırılması", f"{len(summary_rows)}")

    if not deg_clusters and not imp_clusters:
        st.success(
            f"✅ Seçili kriterlerde (≤{cluster_window_days} gün içinde ≥{cluster_min_turbines} türbin, "
            f"±{min_delta_pct:.1f} puan) eşzamanlı toplu bozulma veya iyileşme tespit edilmedi."
        )
    else:
        render_synchronized_cluster_banners(cluster_res, plant_id=plant_id)

    if summary_rows:
        _render_fleet_timeline_chart(summary_rows, deg_clusters, imp_clusters, turb_date_map)

        with st.expander(f"📋 Tüm Santral Kırılma Listesi — Toplu vs Bireysel ({len(summary_rows)} kırılma)", expanded=False):
            enriched_rows = []
            for r in summary_rows:
                row_copy = {k: v for k, v in r.items() if k != "_sort_date"}
                cl_hit = turb_date_map.get((str(r.get("Türbin", "")), r.get("_sort_date")))
                if cl_hit:
                    row_copy["Kapsam"] = (
                        f"⚠️ Toplu ({cl_hit['turbine_count']} türbin)"
                        if cl_hit.get("kind") == "degradation"
                        else f"🟢 Toplu ({cl_hit['turbine_count']} türbin)"
                    )
                else:
                    row_copy["Kapsam"] = "Bireysel"
                enriched_rows.append(row_copy)
            st.dataframe(pd.DataFrame(enriched_rows), width="stretch", hide_index=True)
