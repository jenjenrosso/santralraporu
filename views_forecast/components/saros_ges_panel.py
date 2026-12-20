# -*- coding: utf-8 -*-
"""
Tahmin Modülü — Saros Hibrit GES (RES + GES) Tahmin Paneli
==========================================================
- Yalnızca Saros seçiliyse `1_Turbin_Mikro_Uretim_Tahmini.py` içinde 5. sekme olarak açılır.
- Saros_A_GES (74 MWp) + Saros_B_GES (20 MWp) = 94 MWp DC / 84.76 MW AC (Phono Solar PS555M8H-24/TH).
- RES öncelikli hibrit dağıtım: Normal operasyon tavanı Lisans Gücü (143.5 MW)'dir.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

from services.solar_forecast_service import (
    DEFAULT_TILT_DEG,
    PANEL_MODEL_NAME,
    SAROS_GES_AC_LIMIT_MW,
    SAROS_GES_SITES,
    SAROS_GES_TOTAL_DC_MWP,
    SAROS_HYBRID_LICENSE_MW,
    apply_hybrid_res_priority_dispatch,
    fetch_saros_ges_forecast,
)
from theme import render_metric_card, render_section_header


def render_saros_ges_forecast_tab(
    plant_id: str,
    df_fc: pd.DataFrame,
    res_hourly_mw: np.ndarray,
    forecast_days: int = 7,
) -> None:
    """Saros için saatlik GES + RES öncelikli hibrit tahmin sekmesini render eder."""
    render_section_header("☀️ Saros Hibrit GES Tahmini (RES Öncelikli · 143.5 MW Lisans Tavanı)")

    c_set1, c_set2, c_set3 = st.columns([2.4, 0.9, 1.0])
    with c_set1:
        st.caption(
            f"**Resmi DM/TM Envanteri:** `DM-1 (Tali TM · TM-1..4)`: **`20.50 MWp`** (`40.104°N, 26.659°E`) + "
            f"`DM-2..5 (Ana Trafo · TM-5..18)`: **`73.45 MWp`** (`40.063°N, 26.757°E`) = "
            f"**`{SAROS_GES_TOTAL_DC_MWP:.2f} MWp DC`** (`55.508×550W + 114.268×555W`) / "
            f"**`{SAROS_GES_AC_LIMIT_MW:.2f} MW AC`** inverter çıkışı · Panel: **`{PANEL_MODEL_NAME}`** (Güney yönelim)."
        )
    with c_set2:
        tilt_deg = float(
            st.slider(
                "Panel Eğimi (°)",
                min_value=25,
                max_value=35,
                value=int(DEFAULT_TILT_DEG),
                step=1,
                key="saros_ges_tilt_deg",
            )
        )
    _force_ges_refresh = False
    with c_set3:
        if st.button("🔄 Hava Durumunu Manuel Yenile", width="stretch", key="saros_ges_manual_refresh_btn"):
            _force_ges_refresh = True

    # Panel eğimi görsel/yerel seçimdir; canlı GTI çekimi yalnızca manuel buton veya
    # 09:30 snapshot ile yapılır. Slider değişimi Open-Meteo'ya ASLA canlı istek atmaz:
    # tahmin kanonik 30° disk önbelleğinden (taze veya 09:30 öncesi disk koruması) okunur.
    _canonical_tilt_deg = DEFAULT_TILT_DEG
    with st.spinner("Eğik yüzey ışınımı (GTI) ve Saros GES kalibrasyonu hazırlanıyor..."):
        df_ges, cal_info = fetch_saros_ges_forecast(
            days=int(forecast_days),
            tilt_deg=_canonical_tilt_deg,
            force_refresh=_force_ges_refresh,
        )

    if df_ges is None or df_ges.empty:
        st.warning(
            "⚠️ Open-Meteo güneş ışınımı verisi alınamadı ve diskte kayıtlı önbellek bulunamadı. "
            "İnternet bağlantısını kontrol edip tekrar deneyin."
        )
        return

    st.caption(
        f"📡 Meteoroloji verisi: {cal_info.get('cache_ts') or '—'} çekimi (Günde 1 kez 09:30 otomatik güncellenir)"
    )
    if abs(float(tilt_deg) - float(_canonical_tilt_deg)) >= 0.5:
        st.caption(
            f"ℹ️ Panel eğimi **{tilt_deg:.0f}°** görsel seçimdir; canlı çekim yapılmaz, meteorolojik GTI tahmini "
            f"kanonik **{_canonical_tilt_deg:.0f}°** disk önbelleğinden alınır (canlı güncelleme yalnızca "
            "**🔄 Hava Durumunu Manuel Yenile** veya 09:30 snapshot ile)."
        )
    if _force_ges_refresh:
        if cal_info.get("cache_fallback"):
            st.warning(
                "⚠️ Canlı güneş ışınımı servisi yanıt vermedi; diskteki son kayıt kullanılıyor. "
                "Kilitli 09:30 GÖP (D+1) kaydı değiştirilmedi."
            )
        else:
            st.success(
                "✅ Hava durumu (güneş ışınımı) önbelleği manuel yenilendi. "
                "Kilitli 09:30 GÖP (D+1) kaydı değiştirilmedi."
            )

    if cal_info.get("before_slot_protection"):
        _c_ts = cal_info.get("cache_ts") or "—"
        _c_age = cal_info.get("cache_age_min")
        _age_txt = f" (~{int(_c_age)} dk önce)" if _c_age is not None else ""
        st.info(
            f"ℹ️ Saat 09:30 öncesi olduğu ve disk önbelleği 24 saati aştığı için canlı Open-Meteo çekimi yapılmadı; "
            f"grafikler **diskteki son kayıtlı tahminden** gösterilmektedir (Son kayıt: **{_c_ts}**{_age_txt})."
        )
    elif cal_info.get("cache_fallback"):
        _c_ts = cal_info.get("cache_ts") or "—"
        _c_age = cal_info.get("cache_age_min")
        _age_txt = f" (~{int(_c_age)} dk önce)" if _c_age is not None else ""
        st.warning(
            f"⚠️ Canlı güneş ışınımı servisi geçici olarak yanıt vermedi; "
            f"grafikler **diskteki son kayıtlı tahminden** gösterilmektedir (Son kayıt: **{_c_ts}**{_age_txt})."
        )

    _mos_note = str(cal_info.get("mos_note") or "")
    _mos_part = f" · **Katman 2:** {_mos_note}." if _mos_note else ""
    st.info(
        f"🧠 **Fiziksel Model & 2 Katmanlı Kalibrasyon Notu:** {cal_info.get('note', '')}.{_mos_part} "
        f"GES potansiyeli **OSOS'tan değil**, doğrudan Open-Meteo eğik yüzey ışınımı (`GTI`) + panel fiziğinden üretilir; "
        f"kalibrasyonda ise yalnızca düşük rüzgârlı, RES kırpılmasız (`RES ≤ 55 MW` / `Toplam < 115 MW`) ve YAT dışı saatler kullanılır."
    )

    # RES tahmin serisi ile saatlik zaman eşleştirmesi
    df_res = pd.DataFrame(
        {
            "Timestamp": pd.to_datetime(df_fc["time"], errors="coerce"),
            "res_mw": np.asarray(res_hourly_mw, dtype=np.float64),
        }
    ).dropna(subset=["Timestamp"])
    if isinstance(df_res["Timestamp"].dtype, pd.DatetimeTZDtype):
        df_res["Timestamp"] = df_res["Timestamp"].dt.tz_localize(None)
    df_res["Timestamp"] = df_res["Timestamp"].dt.floor("h")

    merged = df_res.merge(df_ges, on="Timestamp", how="inner").sort_values("Timestamp").reset_index(drop=True)
    if merged.empty:
        st.warning("⚠️ Rüzgar ve güneş tahmin zaman damgaları eşleştirilemedi.")
        return

    disp = apply_hybrid_res_priority_dispatch(
        res_mw=merged["res_mw"].to_numpy(),
        ges_pot_mw=merged["ges_pot_mw"].to_numpy(),
        license_limit_mw=SAROS_HYBRID_LICENSE_MW,
    )
    merged["RES Tahmin (MW)"] = disp["res_mw"]
    merged["GES Potansiyel (MW)"] = disp["ges_pot_mw"]
    merged["GES Verilebilir (MW)"] = disp["ges_export_mw"]
    merged["GES Kırpılan (MW)"] = disp["ges_clipped_mw"]
    merged["Hibrit Toplam (MW)"] = disp["hybrid_total_mw"]

    tot_res = float(merged["RES Tahmin (MW)"].sum())
    tot_ges_pot = float(merged["GES Potansiyel (MW)"].sum())
    tot_ges_exp = float(merged["GES Verilebilir (MW)"].sum())
    tot_ges_clip = float(merged["GES Kırpılan (MW)"].sum())
    tot_hyb = float(merged["Hibrit Toplam (MW)"].sum())
    clip_hrs = int((merged["GES Kırpılan (MW)"] > 0.5).sum())

    k1, k2, k3, k4, k5 = st.columns(5)
    with k1:
        render_metric_card(
            "RES Tahmini",
            f"{tot_res:,.0f} MWh",
            f"{len(merged)} saat ({forecast_days} gün)",
            "blue",
            info_text="Kalibre edilmiş rüzgar türbini üretim tahmini (öncelikli üretim).",
        )
    with k2:
        render_metric_card(
            "GES Saf Potansiyel",
            f"{tot_ges_pot:,.0f} MWh",
            f"Tavan: {SAROS_GES_AC_LIMIT_MW:.2f} MW AC",
            "orange",
            info_text="Hiç lisans tavanı veya RES önceliği kırpılması olmasaydı Saros_A + Saros_B GES'in üretebileceği saf güneş enerjisidir.",
        )
    with k3:
        render_metric_card(
            "Şebekeye Verilebilir GES",
            f"{tot_ges_exp:,.0f} MWh",
            f"Lisans boşluğu içi",
            "green",
            info_text="RES öncelikli çalıştığı için 143.5 MW lisans tavanından kalan boşluğa sığan ve şebekeye verilebilecek GES üretimidir.",
        )
    with k4:
        render_metric_card(
            "Hibrit Kırpılan GES",
            f"{tot_ges_clip:,.0f} MWh",
            f"{clip_hrs} saat kırpılma",
            "red" if tot_ges_clip > 10 else "green",
            info_text="RES + GES toplamı 143.5 MW lisans gücünü aştığı için RES önceliği nedeniyle üretilemeyecek GES potansiyelidir.",
        )
    with k5:
        render_metric_card(
            "Hibrit Toplam (RES+GES)",
            f"{tot_hyb:,.0f} MWh",
            f"Maks: {float(merged['Hibrit Toplam (MW)'].max()):.1f} MW",
            "purple",
            info_text="143.5 MW lisans tavanı altında şebekeye verilecek toplam RES + GES üretim tahminidir.",
        )

    # ── GRAFİK 1: SAATLİK HİBRİT (RES + VERİLEBİLİR GES + KIRPILAN GES) & 143.5 MW LİSANS TAVANI ──
    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=merged["Timestamp"],
            y=merged["RES Tahmin (MW)"],
            name="RES Tahmin (MW)",
            marker_color="rgba(2, 132, 199, 0.80)",
        )
    )
    fig.add_trace(
        go.Bar(
            x=merged["Timestamp"],
            y=merged["GES Verilebilir (MW)"],
            name="GES Verilebilir (MW)",
            marker_color="rgba(245, 158, 11, 0.85)",
        )
    )
    if tot_ges_clip > 0.1:
        fig.add_trace(
            go.Bar(
                x=merged["Timestamp"],
                y=merged["GES Kırpılan (MW)"],
                name="Lisans Kırpılan GES (MW)",
                marker_color="rgba(239, 68, 68, 0.55)",
            )
        )
    fig.add_hline(
        y=SAROS_HYBRID_LICENSE_MW,
        line_dash="dash",
        line_color="#0f172a",
        line_width=2,
        annotation_text=f"Lisans Tavanı ({SAROS_HYBRID_LICENSE_MW:.1f} MW)",
        annotation_position="top right",
    )
    fig.update_layout(
        barmode="stack",
        title=f"{plant_id} — Saatlik Hibrit Üretim Tahmini (RES Öncelikli · {forecast_days} Gün)",
        height=420,
        hovermode="x unified",
        yaxis_title="Güç (MW)",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
        margin=dict(l=40, r=20, t=55, b=30),
    )
    st.plotly_chart(fig, width="stretch")

    # ── GRAFİK 2: DM-1 (TALİ TM) vs DM-2..5 (ANA TRAFO) + BULUTLULUK ──
    fig_ab = make_subplots(specs=[[{"secondary_y": True}]])
    fig_ab.add_trace(
        go.Scatter(
            x=merged["Timestamp"],
            y=merged["ges_ana_mw"],
            mode="lines",
            name="DM-2..5 Ana Trafo (73.45 MWp)",
            line=dict(color="#ea580c", width=2.2),
        ),
        secondary_y=False,
    )
    fig_ab.add_trace(
        go.Scatter(
            x=merged["Timestamp"],
            y=merged["ges_dm1_mw"],
            mode="lines",
            name="DM-1 Tali TM (20.50 MWp)",
            line=dict(color="#eab308", width=2.0, dash="dot"),
        ),
        secondary_y=False,
    )
    fig_ab.add_trace(
        go.Bar(
            x=merged["Timestamp"],
            y=merged["cloud_pct"],
            name="Bulutluluk (%)",
            marker_color="rgba(148, 163, 184, 0.28)",
        ),
        secondary_y=True,
    )
    fig_ab.update_layout(
        title="DM-2..5 (Ana Trafo · 73.45 MWp) vs. DM-1 (Tali TM · 20.50 MWp) Saf Potansiyel & Bulutluluk",
        height=310,
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
        margin=dict(l=40, r=40, t=50, b=30),
    )
    fig_ab.update_yaxes(title_text="GES Güç (MW)", secondary_y=False)
    fig_ab.update_yaxes(title_text="Bulutluluk (%)", range=[0, 100], secondary_y=True)
    st.plotly_chart(fig_ab, width="stretch")

    with st.expander("📋 Saatlik Hibrit Tahmin Tablosu (RES + GES)", expanded=False):
        show_cols = [
            "Timestamp",
            "RES Tahmin (MW)",
            "GES Potansiyel (MW)",
            "GES Verilebilir (MW)",
            "GES Kırpılan (MW)",
            "Hibrit Toplam (MW)",
            "ges_ana_mw",
            "ges_dm1_mw",
            "gti_wm2",
            "cloud_pct",
            "temp_c",
        ]
        disp_df = merged[show_cols].rename(
            columns={
                "Timestamp": "Tarih / Saat",
                "ges_ana_mw": "DM-2..5 Ana TM (MW)",
                "ges_dm1_mw": "DM-1 Tali TM (MW)",
                "gti_wm2": "Işınım GTI (W/m²)",
                "cloud_pct": "Bulut (%)",
                "temp_c": "Sıcaklık (°C)",
            }
        )
        st.dataframe(disp_df, width="stretch", hide_index=True)
