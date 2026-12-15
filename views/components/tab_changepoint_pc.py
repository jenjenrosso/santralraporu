# -*- coding: utf-8 -*-
"""
Power Curve Rejim Değişimi (Bozulma & İyileşme Başlangıç Tarihi Tespiti) Sekmesi
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from services.pc_changepoint_service import (
    REGIME_CLASS_COLORS,
    analyze_plant_changepoints,
)


def _cp_direction_color(direction: str) -> str:
    """Kırılma sınıfı -> grafik rengi (bilinmeyen etikette eski kurala düşer)."""
    if direction in REGIME_CLASS_COLORS:
        return REGIME_CLASS_COLORS[direction]
    return "#dc2626" if "Bozulma" in str(direction) else "#16a34a"


def _cp_scan_signature(plant_id, baseline_mode, min_delta_pct, min_seg_days):
    """Aktif tarama imിന്ası: santral veya parametre değişince bayat sonuç gösterilmez."""
    return (
        str(plant_id),
        str(baseline_mode),
        float(min_delta_pct),
        int(min_seg_days),
    )


def _cp_cached_result(session_dict, sig):
    """İmza eşleşirse saklı tarama sonucu, yoksa None (saf fonksiyon, test edilebilir)."""
    try:
        if session_dict.get("cp_scan_sig") == sig and "cp_scan_res" in session_dict:
            return session_dict["cp_scan_res"]
    except Exception:
        return None
    return None


def render_changepoint_pc_tab(
    plant_id: str,
    turbines: list,
) -> None:
    st.markdown(
        """
        <div style="background: linear-gradient(135deg, rgba(15,45,89,0.06) 0%, rgba(2,132,199,0.08) 100%);
                    border-left: 4px solid #007BC0; padding: 11px 16px; border-radius: 8px; margin-bottom: 14px;">
            <span style="font-size: 14px; font-weight: 700; color: #0F2D59;">
                📉 Performans Bozulma &amp; İyileşme Başlangıç Tarihi Tespiti (Change-Point Analysis)
            </span><br>
            <span style="font-size: 12.5px; color: #475569;">
                Türbinin tüm geçmiş günlerini istatistiksel rejim ayrıştırmasıyla (Binary Segmentation + Welch t-testi) tarar;
                kalıcı performans düşüşlerinin (📉 Bozulma) ve bakım/kalibrasyon sonrası toparlanmaların (📈 İyileşme)
                başladığı kesin tarihleri tespit eder. Mutlak modda garanti eğrisinin üstüne taşan pozitif kaymalar
                ayrıca mor (⚠️ Anormal Pozitif Kayma — sensör/anemometre şüphesi), yukarıdan normale dönüşler ise
                mavi (🔄 Normalizasyon) ile işaretlenir.
            </span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if not plant_id or plant_id == "Tümü":
        st.info("Lütfen analiz için spesifik bir santral seçiniz.")
        return

    c1, c2, c3, c4 = st.columns([1.0, 1.3, 1.1, 1.0])
    with c1:
        sel_turb = st.selectbox("🔍 İncelenecek Türbin:", turbines, key="cp_turb_sel")
    with c2:
        _mode_opts = {
            "Mutlak Teorik PC Sapması (%)": "absolute",
            "Eş-Model Filo Medyanına Göre (Mevsim Etkisiz)": "peer_relative",
        }
        _mode_lbl = st.selectbox(
            "📐 Kıyaslama Referansı:",
            options=list(_mode_opts.keys()),
            index=0,
            key="cp_baseline_mode",
            help="Eş-Model Filo Medyanı seçeneği aynı güç eğrisine sahip kardeş türbinlerin günlük medyanını düşerek rüzgar/mevsim kaynaklı genel kaymaları eler.",
        )
        baseline_mode = _mode_opts[_mode_lbl]
    with c3:
        min_delta_pct = st.slider(
            "Min. Kalıcı Sapma Değişimi (Puan %)",
            min_value=1.0,
            max_value=6.0,
            value=1.5,
            step=0.5,
            key="cp_min_delta",
        )
    with c4:
        min_seg_days = st.selectbox(
            "Min. Rejim Süresi (Gün)",
            options=[15, 25, 45, 60],
            index=1,
            key="cp_min_days",
        )

    # P2-K10: ağır tam-geçmiş tarama yalnızca butonla çalışır (4 GB sunucu RAM koruması).
    # Sonuç aktif imza ile session'da tutulur; santral/parametre değişince bayat sonuç gizlenir.
    _cp_sig = _cp_scan_signature(plant_id, baseline_mode, min_delta_pct, min_seg_days)
    _scan_now = st.button(
        "🔍 Taramayı Başlat",
        key="cp_run_scan",
        type="primary",
        help="Tam-geçmiş changepoint taramasını başlatır. Tarama yalnızca bu butonla çalışır.",
    )
    if _scan_now:
        with st.spinner("⏳ Geçmiş taranıyor (veri boyutuna göre ilk çalıştırmada sürebilir)..."):
            _fresh = analyze_plant_changepoints(
                plant_id=plant_id,
                min_segment_days=int(min_seg_days),
                min_delta_pct=float(min_delta_pct),
                baseline_mode=baseline_mode,
            )
        st.session_state["cp_scan_sig"] = _cp_sig
        st.session_state["cp_scan_res"] = _fresh
        res_all = _fresh
    else:
        res_all = _cp_cached_result(st.session_state, _cp_sig)
        if res_all is None:
            if "cp_scan_res" in st.session_state:
                st.warning(
                    "⚠️ Santral veya parametreler değişti — bayat sonuç gizlendi. "
                    "Güncel tarama için **🔍 Taramayı Başlat** butonuna basın."
                )
                st.session_state.pop("cp_scan_res", None)
                st.session_state.pop("cp_scan_sig", None)
            else:
                st.info(
                    "ℹ️ Parametreleri seçip **🔍 Taramayı Başlat** butonuna basın. "
                    "Tarama yalnızca istek üzerine çalışır (RAM koruması)."
                )
            return

    by_turb = res_all.get("by_turbine", {})
    t_res = by_turb.get(str(sel_turb))

    if not t_res or t_res["daily_df"].empty:
        st.warning(f"**{sel_turb}** için günlük performans özet verisi bulunamadı.")
    else:
        ddf = t_res["daily_df"]
        cps = t_res["changepoints"]
        regimes = t_res["regimes"]

        fig = go.Figure()
        fig.add_trace(
            go.Scatter(
                x=ddf["Date"],
                y=ddf["Net_Dev_Pct"],
                mode="lines",
                name="Günlük Sapma (%)",
                line=dict(color="rgba(100,116,139,0.28)", width=1),
                hovertemplate="%{x|%d.%m.%Y}<br>Günlük Sapma: <b>%{y:+.1f}%</b><extra></extra>",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=ddf["Date"],
                y=ddf["Rolling_14d_Pct"],
                mode="lines",
                name="14 Günlük Kayan Ort. (%)",
                line=dict(color="#0284c7", width=2, dash="dot"),
                hovertemplate="%{x|%d.%m.%Y}<br>14g Ort.: <b>%{y:+.2f}%</b><extra></extra>",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=ddf["Date"],
                y=ddf["Regime_Mean_Pct"],
                mode="lines",
                name="Rejim Seviyesi (%)",
                line=dict(color="#F47B20", width=3),
                hovertemplate="%{x|%d.%m.%Y}<br>Rejim Ort.: <b>%{y:+.2f}%</b><extra></extra>",
            )
        )
        fig.add_hline(y=0.0, line_dash="dash", line_color="#64748b", opacity=0.5)

        for cp in cps:
            line_col = _cp_direction_color(cp["direction"])
            x_dt = pd.Timestamp(cp["date"])
            fig.add_vline(x=x_dt, line_dash="dash", line_color=line_col, line_width=2)
            fig.add_annotation(
                x=x_dt,
                y=1.02,
                yref="paper",
                text=f"<b>{cp['direction']}</b><br>{cp['date_str']} ({cp['delta_pct']:+.1f}p)",
                showarrow=False,
                font=dict(size=10.5, color=line_col),
                bgcolor="rgba(255,255,255,0.92)",
                bordercolor=line_col,
                borderwidth=1,
            )

        _y_title = (
            "Eş-Model Filo Medyanından Fark (Puan %)"
            if baseline_mode == "peer_relative"
            else "Temiz Çalışma Net Sapması (%) [(Fiili − Teorik) / Teorik]"
        )
        fig.update_layout(
            title=f"<b>{sel_turb} — Geçmiş Performans Rejimleri ve Kırılma Tarihleri</b>",
            xaxis_title="Tarih",
            yaxis_title=_y_title,
            height=420,
            margin=dict(t=75, b=40, l=45, r=25),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            hovermode="x unified",
        )
        st.plotly_chart(fig, width="stretch")

        if cps:
            st.markdown(f"#### 🎯 {sel_turb} İçin Tespit Edilen Kırılma Noktaları ({len(cps)} adet)")
            cp_rows = [
                {
                    "Kırılma Tarihi": cp["date_str"],
                    "Durum": cp["direction"],
                    "Öncesi Ort. Sapma (%)": f"{cp['before_pct']:+.2f}%",
                    "Sonrası Ort. Sapma (%)": f"{cp['after_pct']:+.2f}%",
                    "Kalıcı Fark (Puan)": f"{cp['delta_pct']:+.2f}",
                    "İstatistiksel Güven (|t|)": cp["t_stat"],
                }
                for cp in cps
            ]
            st.dataframe(pd.DataFrame(cp_rows), width="stretch", hide_index=True)

            j1, j2 = st.columns([2.2, 1.5])
            with j1:
                sel_cp_idx = st.selectbox(
                    "Müdahale / Power Curve Kıyaslamasına Aktarılacak Tarih:",
                    options=list(range(len(cps))),
                    format_func=lambda idx: (
                        f"{cps[idx]['date_str']} · {cps[idx]['direction']} "
                        f"({cps[idx]['before_pct']:+.1f}% → {cps[idx]['after_pct']:+.1f}%)"
                    ),
                    key="cp_jump_idx",
                )
            with j2:
                st.markdown("<div style='margin-top:26px;'></div>", unsafe_allow_html=True)
                if st.button("🔄 Bu Tarihle Öncesi / Sonrası Eğriyi Aç →", type="primary", width="stretch", key="cp_jump_btn"):
                    picked = cps[sel_cp_idx]
                    st.session_state["_pending_ba_jump"] = {
                        "turbine": str(sel_turb),
                        "date": picked["date"],
                        "note": f"{picked['direction']} Kırılma Tespiti ({picked['before_pct']:+.1f}% → {picked['after_pct']:+.1f}%)",
                    }
                    st.session_state["_pending_unified_pc_view_sel"] = "🔄 Müdahale Öncesi / Sonrası Karşılaştırması"
                    st.rerun()
        else:
            st.success(f"✅ **{sel_turb}** için seçili hassasiyette (±{min_delta_pct:.1f} puan) kalıcı rejim kırılması tespit edilmedi; türbin kararlı çalışmış.")

        if regimes:
            with st.expander("📋 Dönemsel Rejim Özeti", expanded=False):
                st.dataframe(pd.DataFrame(regimes), width="stretch", hide_index=True)

    # Tüm Santral Taraması
    st.markdown("---")
    summary_rows = res_all.get("summary_rows", [])
    with st.expander(f"🌐 Tüm Santral Türbinleri — Otomatik Bozulma / İyileşme Taraması ({len(summary_rows)} kırılma)", expanded=False):
        if not summary_rows:
            st.caption("Seçili kriterlerde hiçbir türbinde kalıcı kırılma saptanmadı.")
        else:
            df_sum = pd.DataFrame(summary_rows).drop(columns=["_sort_date"], errors="ignore")
            st.dataframe(df_sum, width="stretch", hide_index=True)
