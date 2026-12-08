# -*- coding: utf-8 -*-
"""
Üretim Tahmini v2 Sekmesi (Saha Gerçekleşme & Yüksek Rüzgâr Duruş Kalibreli)
============================================================================
Mevcut MOS rüzgâr tahminini, santralin kendi geçmiş SCADA verisinden çıkarılan
1 m/s hız dilimi bazlı realizasyon çarpanıyla (yüksek rüzgâr duruşları ve
storm control kısıntıları dahil, YAT ve majör hasar hariç) birleştirir.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

from services.forecast_service import (
    ICING_BAND_LABELS,
    apply_forecast_v2_realization,
    compute_empirical_realization_profile,
    compute_icing_realization_matrix,
)


def render_forecast_v2_tab(
    plant_id: str,
    df_fc: pd.DataFrame,
    turbines: list,
    turb_wind_dict: dict,
    mapping: dict,
    curves: dict,
    major_constraints: dict,
    profile_df: pd.DataFrame | None = None,
    icing_matrix_df: pd.DataFrame | None = None,
    df_v2: pd.DataFrame | None = None,
) -> None:
    st.markdown(
        """
        <div style="background: rgba(244, 123, 32, 0.08); border-left: 4px solid #F47B20; padding: 11px 15px; border-radius: 6px; margin-bottom: 14px;">
            <span style="color: #9a3412; font-weight: 700; font-size: 13.5px;">⚡ Üretim Tahmini v2 — Saha Gerçekleşme &amp; Yüksek Rüzgâr Duruş Modeli</span><br>
            <span style="color: #475569; font-size: 12.5px;">
                Katalog güç eğrisi yerine sahanın kendi geçmiş SCADA verisinden (YAT, aktif güç kısıtları, majör hasar ve fırtına/SWDS dışı arıza-bakımlar hariç) 1 m/s dilimlerde hesaplanan
                <b>fiili realizasyon çarpanını</b> uygular; özellikle <b>17–24 m/s</b> yüksek rüzgâr bandındaki fırtına/türbülans cut-out duruşlarını ve
                cut-out üstü sıfırlamayı tahmine yansıtır.
            </span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    min_apply_wind = 0.0
    use_icing_cal = True
    min_samples = 36

    if profile_df is None or icing_matrix_df is None:
        with st.spinner("Geçmiş SCADA verisinden saha realizasyon profili ve buzlanma matrisi hesaplanıyor..."):
            if profile_df is None:
                profile_df = compute_empirical_realization_profile(
                    plant_id=plant_id,
                    min_samples_per_bin=min_samples,
                )
            if icing_matrix_df is None:
                icing_matrix_df = compute_icing_realization_matrix(
                    plant_id=plant_id,
                    min_samples_per_cell=min_samples,
                )

    if profile_df.empty:
        st.warning(
            f"⚠️ **{plant_id}** için geçmiş SCADA realizasyon profili oluşturulamadı "
            "(SCADA verisi veya güç eğrisi eşleşmesi eksik). Katalog eğrisi (cut-out korumalı) kullanılıyor."
        )
    else:
        # Proaktif veri eksikliği uyarısı: yüksek rüzgâr (17-24 m/s) dilimlerinde yetersiz gözlem varsa bildir
        hw_bins = profile_df[(profile_df["Wind_Bin"] >= 17) & (profile_df["Wind_Bin"] <= 24)]
        hw_emp_cnt = int(hw_bins["Is_Empirical"].sum()) if not hw_bins.empty else 0
        if hw_emp_cnt == 0:
            st.warning(
                "ℹ️ **Yüksek Rüzgâr Gözlem Uyarısı:** 17–24 m/s bandında yeterli geçmiş SCADA gözlemi "
                f"(`≥ {int(min_samples)}` satır) bulunamadığı için bu hızlarda katalog eğrisi baz alınmıştır."
            )

    if df_v2 is None:
        df_v2, _ = apply_forecast_v2_realization(
            df_fc=df_fc,
            turbines=turbines,
            turb_wind_dict=turb_wind_dict,
            mapping=mapping,
            curves=curves,
            major_constraints=major_constraints,
            profile_df=profile_df,
            min_apply_wind=min_apply_wind,
            icing_matrix_df=icing_matrix_df,
            use_icing_calibration=bool(use_icing_cal),
        )

    if use_icing_cal:
        fc_ice_hours = int((df_v2["icing_band"] > 0).sum()) if "icing_band" in df_v2.columns else 0
        cal_ice_hours = int(df_v2["icing_calibrated"].sum()) if "icing_calibrated" in df_v2.columns else 0
        if icing_matrix_df.empty:
            st.info(
                "ℹ️ **Buzlanma Arşivi:** Geçmiş nem/çiy noktası arşivi henüz oluşmadığı veya eşleşmediği için "
                "normal hız realizasyon profili kullanıldı."
            )
        elif fc_ice_hours > 0:
            st.info(
                f"❄️ **Buzlanma Kalibrasyonu:** Tahmin penceresinde **{fc_ice_hours} saat** Orta/Yüksek buzlanma riski tespit edildi; "
                f"bunların **{cal_ice_hours} saatinde** sahanın geçmiş buzlanma gerçekleşmesi doğrudan uygulandı."
            )

    v2_tot = float(df_v2["V2_Realistic_MWh"].sum())
    v1_tot = float(df_v2["V1_Catalog_MWh"].sum())
    diff_mwh = v2_tot - v1_tot
    diff_pct = (diff_mwh / v1_tot * 100.0) if v1_tot > 0 else 0.0

    hw_stop_str = "—"
    if not profile_df.empty:
        hw_emp = profile_df[(profile_df["Wind_Bin"] >= 16) & (profile_df["Is_Empirical"])]
        if not hw_emp.empty:
            hw_stop_str = f"%{hw_emp['Stop_Rate_Pct'].mean():.1f}"

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(
        "⚡ v2 Gerçekçi Üretim Tahmini",
        f"{v2_tot:,.1f} MWh",
        delta=f"{diff_mwh:+,.1f} MWh ({diff_pct:+.1f}% v1'e göre)",
    )
    m2.metric("📘 v1 Katalog Tahmini (Cut-Out Korumalı)", f"{v1_tot:,.1f} MWh")
    m3.metric(
        "📉 Realizasyon / Duruş Farkı",
        f"{diff_mwh:+,.1f} MWh",
        delta=f"Ort. Realizasyon: %{(v2_tot / v1_tot * 100.0) if v1_tot > 0 else 0.0:.1f}",
        delta_color="off",
    )
    m4.metric(
        "🌪️ ≥16 m/s Geçmiş Duruş Oranı",
        hw_stop_str,
        help="YAT ve majör hasar hariç 16 m/s ve üzeri hızlarda türbinlerin fiilen 0 kW (duruşta) kalma oranı",
    )

    # Karşılaştırmalı Saatlik Grafik (v2 vs v1 + Rüzgâr)
    fig_v2 = make_subplots(specs=[[{"secondary_y": True}]])
    fig_v2.add_trace(
        go.Scatter(
            x=df_v2["time"],
            y=df_v2["V2_Realistic_MWh"],
            mode="lines+markers",
            name="⚡ v2 Gerçekçi Tahmin (MWh)",
            line=dict(color="#F47B20", width=3),
            marker=dict(size=5, color="#F47B20"),
            hovertemplate="Tarih: %{x}<br>v2 Gerçekçi: <b>%{y:,.1f} MWh</b><extra></extra>",
        ),
        secondary_y=False,
    )
    fig_v2.add_trace(
        go.Scatter(
            x=df_v2["time"],
            y=df_v2["V1_Catalog_MWh"],
            mode="lines",
            name="📘 v1 Katalog Tahmini (MWh)",
            line=dict(color="#94a3b8", width=2, dash="dash"),
            hovertemplate="v1 Katalog: <b>%{y:,.1f} MWh</b><extra></extra>",
        ),
        secondary_y=False,
    )
    fig_v2.add_trace(
        go.Scatter(
            x=df_v2["time"],
            y=df_v2["calibrated_wind_speed"],
            mode="lines",
            name="Kalibre Rüzgâr (m/s)",
            line=dict(color="#38bdf8", width=1.8, dash="dot"),
            hovertemplate="Kalibre Rüzgâr: <b>%{y:.2f} m/s</b><extra></extra>",
        ),
        secondary_y=True,
    )
    fig_v2.update_layout(
        title="Üretim Tahmini v2 (Saha Gerçekleşme Kalibreli) vs. v1 (Katalog Power Curve)",
        xaxis_title="Tarih / Saat",
        hovermode="x unified",
        template="plotly_dark",
        height=420,
        margin=dict(l=40, r=40, t=50, b=40),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    fig_v2.update_yaxes(title_text="<b>Santral Üretim (MWh)</b>", secondary_y=False)
    fig_v2.update_yaxes(title_text="<b>Rüzgâr Hızı (m/s)</b>", secondary_y=True, showgrid=False)
    st.plotly_chart(fig_v2, width="stretch")

    # Hız Dilimi Bazlı Realizasyon & Yüksek Rüzgâr Duruş Profili
    if not profile_df.empty:
        disp_prof = profile_df[(profile_df["Wind_Bin"] >= 3) & (profile_df["Wind_Bin"] <= 28)].copy()
        if not disp_prof.empty:
            st.markdown("#### 📊 Hız Dilimi Bazlı Saha Realizasyon & Yüksek Rüzgâr Duruş Profili")
            fig_prof = make_subplots(specs=[[{"secondary_y": True}]])
            fig_prof.add_trace(
                go.Bar(
                    x=disp_prof["Wind_Bin"],
                    y=disp_prof["Realization_Factor"] * 100.0,
                    name="Realizasyon Oranı (%)",
                    marker_color=[
                        "#16a34a" if (emp and rf >= 0.90) else ("#f59e0b" if (emp and rf >= 0.70) else ("#dc2626" if emp else "#cbd5e1"))
                        for emp, rf in zip(disp_prof["Is_Empirical"], disp_prof["Realization_Factor"])
                    ],
                    hovertemplate="%{x} m/s · Realizasyon: <b>%{y:.1f}%</b><extra></extra>",
                ),
                secondary_y=False,
            )
            fig_prof.add_trace(
                go.Scatter(
                    x=disp_prof["Wind_Bin"],
                    y=disp_prof["Stop_Rate_Pct"],
                    mode="lines+markers",
                    name="Geçmiş Duruş Oranı (%)",
                    line=dict(color="#ef4444", width=2.2),
                    marker=dict(size=6),
                    hovertemplate="%{x} m/s · Duruş Oranı: <b>%{y:.1f}%</b><extra></extra>",
                ),
                secondary_y=True,
            )
            fig_prof.add_hline(y=100.0, line_dash="dot", line_color="#64748b", secondary_y=False)
            fig_prof.update_layout(
                xaxis_title="Rüzgâr Hızı Dilimi (m/s)",
                hovermode="x unified",
                template="plotly_white",
                height=320,
                margin=dict(l=35, r=35, t=30, b=35),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            )
            fig_prof.update_yaxes(title_text="<b>Realizasyon (%)</b>", range=[0, 115], secondary_y=False)
            fig_prof.update_yaxes(title_text="<b>Duruş Oranı (%)</b>", range=[0, 100], secondary_y=True, showgrid=False)
            st.plotly_chart(fig_prof, width="stretch")

            with st.expander("📋 Hız Dilimi Realizasyon Detay Tablosu", expanded=False):
                tbl = pd.DataFrame(
                    {
                        "Rüzgâr Dilimi (m/s)": disp_prof["Wind_Bin"],
                        "Gözlem (10 dk satır)": disp_prof["Sample_Count"],
                        "Ort. Fiili (kW)": disp_prof["Mean_Actual_kW"].round(1),
                        "Ort. Katalog (kW)": disp_prof["Mean_Theo_kW"].round(1),
                        "Realizasyon (%)": (disp_prof["Realization_Factor"] * 100.0).round(1),
                        "Duruş Oranı (%)": disp_prof["Stop_Rate_Pct"].round(1),
                        "Kaynak": np.where(disp_prof["Is_Empirical"], "Empirik (SCADA)", "Katalog (Yetersiz Gözlem)"),
                    }
                )
                st.dataframe(tbl, width="stretch", hide_index=True)

    if use_icing_cal and not icing_matrix_df.empty:
        ice_disp = icing_matrix_df[
            (icing_matrix_df["Wind_Bin"] >= 3)
            & (icing_matrix_df["Wind_Bin"] <= 25)
            & (icing_matrix_df["Is_Empirical"])
        ].copy()
        if not ice_disp.empty and (ice_disp["Icing_Band"] > 0).any():
            with st.expander("❄️ Buzlanma Rejimi Karşılaştırma Tablosu (Normal vs. Orta vs. Yüksek)", expanded=False):
                piv = ice_disp.pivot_table(
                    index="Wind_Bin",
                    columns="Icing_Band",
                    values="Realization_Factor",
                    aggfunc="first",
                )
                piv = (piv * 100.0).round(1)
                piv.columns = [ICING_BAND_LABELS.get(int(c), str(c)) for c in piv.columns]
                piv.index.name = "Rüzgâr (m/s)"
                st.dataframe(piv.reset_index(), width="stretch", hide_index=True)
