"""
Trafo Termal İzleme — Üretim (EPİAŞ MW / Yük %) & Ortam Sıcaklığı (SCADA ΔT_ortam) Entegre Analiz Paneli
Özellikler:
- Gece (21:00–05:00) / Gündüz / Tümü güneş yansıması filtresi
- Çift eksenli Zaman Serisi (Sıcaklık / ΔT_ortam + Ortam Sıcaklığı + Üretim MW)
- Yük vs Isınma dilimli eğrisi + Anormal Isınma Tespiti (beklenenden > +Δ°C)
- Çift trafolu sahalar (Kıyıköy, Saros) için dürüst toplam santral yükü etiketi
- Tarayıcı RAM koruması: scatter ≤ 1.500 nokta, zaman serisi ≤ 1.800 nokta
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

from calculators.thermal_metrics import (
    ALL_THERMAL_POINTS,
    compute_load_thermal_analysis,
    stride_downsample,
)
from repositories import master_asset_repo as asset_repo
from services import thermal_service as svc
from theme import render_metric_card, render_section_header


def render_integrated_thermal_tab(df_daily: pd.DataFrame, min_d: str, max_d: str, default_start: str) -> None:
    # df_daily çağrı noktasında zaten yetkili sahalara süzülmüş gelir.
    keys = sorted(df_daily["thermal_key"].astype(str).unique().tolist()) if not df_daily.empty else []
    df_tr_m = asset_repo.list_transformers()
    from utils.role_manager import filter_df_by_authorized_plants as _fdf_int2
    df_tr_m = _fdf_int2(df_tr_m, "plant_id")
    if not keys:
        st.info("Seçili kapsamda termal trafo bulunamadı.")
        return

    # Trafo -> (plant_id, name, rated_mva, plant_trafo_count) eşleşmesi
    plant_trafo_counts = (
        df_tr_m.groupby("plant_id").size().to_dict() if not df_tr_m.empty else {}
    )
    tk_to_master = {}
    if not df_tr_m.empty:
        for _, r in df_tr_m.iterrows():
            tk = str(r.get("thermal_plant_key") or "").strip()
            if tk:
                tk_to_master[tk] = r.to_dict()

    c1, c2, c3, c4 = st.columns([1.4, 1.2, 1.0, 1.0])
    with c1:
        sel_tk = st.selectbox("Trafo Seçin", keys, key="thm_int_tk")
    if str(sel_tk) not in {str(k) for k in keys}:
        st.error("⛔ Bu trafo için görüntüleme yetkiniz yok.")
        st.stop()
    with c2:
        sel_pt = st.selectbox(
            "Ölçüm Noktası",
            list(ALL_THERMAL_POINTS),
            index=list(ALL_THERMAL_POINTS).index("Ust Govde") if "Ust Govde" in ALL_THERMAL_POINTS else 0,
            key="thm_int_pt",
        )
    with c3:
        dt_s = st.date_input(
            "Başlangıç",
            value=pd.to_datetime(default_start).date(),
            min_value=pd.to_datetime(min_d).date(),
            max_value=pd.to_datetime(max_d).date(),
            key="thm_int_s",
        )
    with c4:
        dt_e = st.date_input(
            "Bitiş",
            value=pd.to_datetime(max_d).date(),
            min_value=pd.to_datetime(min_d).date(),
            max_value=pd.to_datetime(max_d).date(),
            key="thm_int_e",
        )

    m_info = tk_to_master.get(sel_tk, {})
    plant_id = str(m_info.get("plant_id") or "")
    rated_mva = float(m_info["rated_mva"]) if m_info.get("rated_mva") is not None and pd.notna(m_info.get("rated_mva")) else None
    is_dual = int(plant_trafo_counts.get(plant_id, 1)) >= 2

    df_hourly, meta = svc.get_integrated_thermal_hourly(
        thermal_key=sel_tk,
        plant_id=plant_id,
        start_date=dt_s.isoformat(),
        end_date=dt_e.isoformat(),
        rated_mva=rated_mva,
        is_dual_trafo=is_dual,
    )

    if df_hourly.empty:
        st.warning("Bu trafo ve tarih aralığında geçerli (`OK`) termal ölçüm bulunamadı.")
        return

    # İkinci kontrol satırı: Gece/Gündüz, Sıcaklık Modu (Ham / ΔT_ortam), Anomali Eşiği
    fc1, fc2, fc3 = st.columns([1.4, 1.5, 1.0])
    with fc1:
        day_filter = st.radio(
            "Güneş Etkisi Filtresi",
            ["Tümü (24 Saat)", "🌙 Sadece Gece (21:00–05:00)", "☀️ Gündüz (06:00–20:00)"],
            horizontal=True,
            key="thm_int_day_flt",
        )
    with fc2:
        mode_opts = ["Ham Yüzey Sıcaklığı (°C)"]
        if meta["has_ambient"]:
            mode_opts.insert(0, "Ortamdan Arındırılmış Isınma (ΔT_ortam °C)")
        sel_mode = st.radio("Sıcaklık Metriği", mode_opts, horizontal=True, key="thm_int_mode")
    with fc3:
        anom_thr = st.number_input("Anormal Sapma Eşiği (+°C)", min_value=3.0, max_value=25.0, value=8.0, step=1.0, key="thm_int_anom_thr")

    # Şeffaflık / Veri kaynağı bilgilendirme bantları
    info_msgs = []
    if is_dual:
        info_msgs.append(f"⚖️ **Çift Trafolu Saha (`{plant_id}`):** EPİAŞ santral toplam çıkışını (MW) gösterir; tek trafo için tahmini yük % bölünmesi yapılmamıştır.")
    elif rated_mva:
        info_msgs.append(f"⚡ **Tek Trafolu Saha (`{plant_id}`):** Anma Gücü **{rated_mva:g} MVA** üzerinden saatlik `Yük (%) = Üretim (MW) / MVA × 100` hesaplanmıştır.")
    if meta["has_ambient"]:
        src_desc = meta.get("ambient_source", "SCADA")
        dates_note = []
        if meta.get("scada_max_date"):
            dates_note.append(f"SCADA son: `{meta['scada_max_date']}`")
        if meta.get("open_meteo_max_date"):
            dates_note.append(f"Open-Meteo son: `{meta['open_meteo_max_date']}`")
        info_msgs.append(f"🌡️ **Ortam Sıcaklığı Aktif:** `{src_desc}`" + (f" ({', '.join(dates_note)})" if dates_note else ""))
    else:
        info_msgs.append("ℹ️ **Ortam Sıcaklığı Yok:** Bu sahada SCADA ortam sensörü ve Open-Meteo önbellek kaydı henüz yok; ham yüzey sıcaklığı + EPİAŞ Üretim (MW) gösteriliyor.")
    st.info("  \n".join(info_msgs))

    sub_pt = df_hourly[df_hourly["nokta"].astype(str) == sel_pt].copy()
    if day_filter.startswith("🌙"):
        sub_pt = sub_pt[sub_pt["is_night"]]
    elif day_filter.startswith("☀️"):
        sub_pt = sub_pt[~sub_pt["is_night"]]

    if sub_pt.empty:
        st.warning(f"`{sel_pt}` noktası için seçili filtrede veri bulunamadı.")
        return

    use_delta = sel_mode.startswith("Ortamdan") and meta["has_ambient"]
    y_col = "delta_t_amb" if use_delta else "sicaklik_c"
    y_label = f"{sel_pt} ΔT_ortam (°C)" if use_delta else f"{sel_pt} Sıcaklığı (°C)"
    use_load_pct = (not is_dual) and ("load_pct" in sub_pt.columns) and sub_pt["load_pct"].notna().any()
    x_col = "load_pct" if use_load_pct else "generation_mw"
    x_label = "Trafo Yük Oranı (%)" if use_load_pct else "Santral Toplam Üretimi (MW)"

    analysis = compute_load_thermal_analysis(sub_pt, y_col=y_col, x_col=x_col, anomaly_delta_c=float(anom_thr))

    # 4 KPI Kartı
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        r_load = analysis["corr_load_dt"] if use_delta else analysis["corr_load_temp"]
        render_metric_card(
            "Korelasyon (Yük ↔ Isınma)" if use_delta else "Korelasyon (Yük ↔ Sıcaklık)",
            f"{r_load:+.2f}" if r_load is not None else "—",
            "Pearson r",
            "blue",
        )
    with k2:
        r_amb = analysis["corr_amb_temp"]
        render_metric_card(
            "Korelasyon (Ortam ↔ Yüzey)",
            f"{r_amb:+.2f}" if r_amb is not None else "Ortam Yok",
            "güneş/hava duyarlılığı",
            "purple",
        )
    with k3:
        m_dt = analysis["mean_dt_amb"]
        render_metric_card(
            "Ort. ΔT_ortam (T − T_ortam)",
            f"+{m_dt:.1f} °C" if m_dt is not None else "Ortam Yok",
            "ortam üstü ısınma",
            "green" if (m_dt is None or m_dt < 30) else "orange",
        )
    with k4:
        anom_cnt = len(analysis["anomalies"])
        render_metric_card(
            f"Anormal Isınma (> +{anom_thr:.0f}°C)",
            f"{anom_cnt} saat",
            f"toplam {len(analysis['points'])} eşleşen saat",
            "red" if anom_cnt >= 10 else ("orange" if anom_cnt > 0 else "green"),
        )

    # ------------------------------------------------------------------
    # GRAFİK 1: ÇİFT EKSENLİ ZAMAN SERİSİ (SICAKLIK / ΔT + ÜRETİM MW)
    # ------------------------------------------------------------------
    render_section_header("📈 Çift Eksenli Zaman Serisi — Termal Sıcaklık & Santral Üretimi")
    ts_plot = stride_downsample(sub_pt.sort_values("ts_hour"), max_points=1800)
    fig_ts = make_subplots(specs=[[{"secondary_y": True}]])
    fig_ts.add_trace(
        go.Scatter(
            x=ts_plot["ts_hour"],
            y=ts_plot[y_col],
            name=y_label,
            line=dict(color="#dc2626", width=2),
        ),
        secondary_y=False,
    )
    if meta["has_ambient"] and not use_delta:
        fig_ts.add_trace(
            go.Scatter(
                x=ts_plot["ts_hour"],
                y=ts_plot["ambient_c"],
                name=f"Ortam Sıcaklığı (°C — {meta.get('ambient_source', 'SCADA')})",
                line=dict(color="#0284c7", width=1.4, dash="dot"),
            ),
            secondary_y=False,
        )
    if meta["has_epias"]:
        fig_ts.add_trace(
            go.Scatter(
                x=ts_plot["ts_hour"],
                y=ts_plot[x_col],
                name=x_label,
                fill="tozeroy",
                fillcolor="rgba(22, 163, 74, 0.14)",
                line=dict(color="#16a34a", width=1.3),
            ),
            secondary_y=True,
        )
    fig_ts.update_yaxes(title_text=y_label, secondary_y=False)
    fig_ts.update_yaxes(title_text=x_label, secondary_y=True)
    fig_ts.update_layout(
        height=390,
        margin=dict(l=20, r=20, t=30, b=20),
        legend=dict(orientation="h", y=1.12),
    )
    st.plotly_chart(fig_ts, width="stretch")

    # ------------------------------------------------------------------
    # GRAFİK 2: YÜK VS ISINMA EĞRİSİ & ANOMALİ TESPİTİ
    # ------------------------------------------------------------------
    pts = analysis["points"]
    binned = analysis["binned"]
    anoms = analysis["anomalies"]

    if not pts.empty and not binned.empty:
        render_section_header("📊 Yük vs Isınma Profili & Düşük Yükte Anormal Isınma Tespiti")
        normal_pts = stride_downsample(pts[~pts["is_anomaly"]], max_points=1500)
        anom_pts = stride_downsample(anoms, max_points=400)

        fig_sc = go.Figure()
        norm_ts_txt = pd.to_datetime(normal_pts["ts_hour"]).dt.strftime("%d.%m.%Y %H:%M")
        norm_mw = normal_pts["generation_mw"].fillna(0.0)
        norm_amb = normal_pts["ambient_c"].map(lambda v: f"{v:.1f} °C" if pd.notna(v) else "—")
        fig_sc.add_trace(
            go.Scattergl(
                x=normal_pts[x_col],
                y=normal_pts[y_col],
                mode="markers",
                name="Normal Saatler",
                marker=dict(color="rgba(100, 116, 139, 0.40)", size=5),
                text=norm_ts_txt,
                customdata=list(zip(norm_mw, norm_amb, normal_pts["residual_c"].fillna(0.0))),
                hovertemplate=(
                    "<b>📅 %{text}</b><br>"
                    + x_label + ": %{x:.1f}<br>"
                    "Üretim: %{customdata[0]:.2f} MW<br>"
                    + y_label + ": %{y:.1f} °C<br>"
                    "Ortam: %{customdata[1]} | Sapma: %{customdata[2]:+.1f} °C"
                    "<extra>Normal Saat</extra>"
                ),
            )
        )
        if not anom_pts.empty:
            anom_ts_txt = pd.to_datetime(anom_pts["ts_hour"]).dt.strftime("%d.%m.%Y %H:%M")
            anom_mw = anom_pts["generation_mw"].fillna(0.0)
            anom_amb = anom_pts["ambient_c"].map(lambda v: f"{v:.1f} °C" if pd.notna(v) else "—")
            fig_sc.add_trace(
                go.Scatter(
                    x=anom_pts[x_col],
                    y=anom_pts[y_col],
                    mode="markers",
                    name=f"Anormal Isınma (> +{anom_thr:.0f}°C)",
                    marker=dict(color="#dc2626", size=7, symbol="diamond"),
                    text=anom_ts_txt,
                    customdata=list(zip(anom_mw, anom_amb, anom_pts["residual_c"].fillna(0.0))),
                    hovertemplate=(
                        "<b>🚨 %{text}</b><br>"
                        + x_label + ": %{x:.1f}<br>"
                        "Üretim: %{customdata[0]:.2f} MW<br>"
                        + y_label + ": %{y:.1f} °C<br>"
                        "Ortam: %{customdata[1]} | Sapma: %{customdata[2]:+.1f} °C"
                        "<extra>Anormal Isınma</extra>"
                    ),
                )
            )
        fig_sc.add_trace(
            go.Scatter(
                x=binned["x_mid"],
                y=binned["y_mean"],
                mode="lines+markers",
                name="Beklenen Ortalama Eğri",
                line=dict(color="#0f172a", width=3),
            )
        )
        fig_sc.add_trace(
            go.Scatter(
                x=binned["x_mid"],
                y=binned["y_mean"] + float(anom_thr),
                mode="lines",
                name=f"Anomali Eşiği (Ortalama + {anom_thr:.0f}°C)",
                line=dict(color="#dc2626", width=1.6, dash="dash"),
            )
        )
        fig_sc.update_layout(
            xaxis_title=x_label,
            yaxis_title=y_label,
            height=380,
            margin=dict(l=20, r=20, t=30, b=20),
            legend=dict(orientation="h", y=1.12),
        )
        st.plotly_chart(fig_sc, width="stretch")

        if not anoms.empty:
            with st.expander(f"🚨 Beklenenden Fazla Isınan İlk {min(15, len(anoms))} Saat (Toplam {len(anoms)})", expanded=False):
                disp_cols = [c for c in ["ts_hour", "generation_mw", "load_pct", "ambient_c", "sicaklik_c", "delta_t_amb", "expected_y", "residual_c"] if c in anoms.columns]
                rename_m = {
                    "ts_hour": "Tarih / Saat",
                    "generation_mw": "Üretim (MW)",
                    "load_pct": "Yük (%)",
                    "ambient_c": "Ortam (°C)",
                    "sicaklik_c": "Yüzey (°C)",
                    "delta_t_amb": "ΔT_ortam (°C)",
                    "expected_y": "Beklenen (°C)",
                    "residual_c": "Sapma (+°C)",
                }
                st.dataframe(anoms[disp_cols].head(15).rename(columns=rename_m), width="stretch", hide_index=True)
