# -*- coding: utf-8 -*-
"""
Tahmin Arşivi & Doğrulama — Hibrit (RES + GES) Doğrulama & Düşük-RES GES Kalibrasyonu
=====================================================================================
- Günlük 09:30 GÖP (D+1) kayıtlarında (ve eski 4 saatlik arşiv slotlarında) dondurulan
  RES (v2), GES (Saf / Verilebilir / Kırpılan) ve Hibrit Toplam tahminlerini EPİAŞ
  gerçekleşmeleriyle (`Wind_MWh`, `Solar_MWh`, `Generation_MWh`) ve resmi YAT
  aralıklarıyla eşleştirir.
- GES gerçekleşme oranı ve Solar MOS kalibrasyonunda YALNIZCA düşük rüzgârlı, RES
  kaynaklı lisans kırpılması riski taşımayan ve YAT dışı saatleri (`is_unclipped_ges`)
  kullanır; kırpılmalı saatleri grafikte ve tabloda ayrı etiketle şeffaf gösterir.
"""
from __future__ import annotations

import datetime
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

from services.forecast_snapshot_service import (
    SNAPSHOT_SLOT_HOUR,
    SNAPSHOT_SLOT_LABEL,
    SNAPSHOT_SLOT_MINUTE,
    capture_all_plants_snapshot,
    evaluate_6slot_snapshots,
)
from services.solar_forecast_service import (
    DEFAULT_TILT_DEG,
    SOLAR_MOS_MIN_SAMPLES,
    UNCLIPPED_MAX_RES_MW,
    UNCLIPPED_MAX_TOTAL_MW,
    _get_saros_solar_mos_cached,
    calibrate_saros_ges_pr_cached,
    fetch_saros_ges_forecast,
    get_saros_ges_pr_calibration,
    get_saros_solar_mos_calibration,
)
from theme import render_metric_card, render_section_header


def render_hybrid_verification_tab(plant_id: str, days_back: int = 30) -> None:
    """Saros hibrit RES+GES doğrulama ve düşük-RES kısıntısız GES kalibrasyon sekmesini çizer."""
    render_section_header("☀️ Hibrit (RES + GES) Tahmin Doğrulama & Düşük-RES GES Kalibrasyonu")

    c_top1, c_top2, c_top3 = st.columns([2.4, 1.0, 1.2])
    with c_top1:
        st.caption(
            f"GES gerçekleşme ve iyileştirme kalibrasyonu yalnızca **RES kaynaklı lisans kırpılması riski olmayan** "
            f"(`Gerç. RES ≤ {UNCLIPPED_MAX_RES_MW:.0f} MW` veya `Toplam < {UNCLIPPED_MAX_TOTAL_MW:.0f} MW` ve `YAT dışı`) "
            f"gündüz saatleriyle yapılır; RES önceliği nedeniyle GES'in kısıtlandığı saatler dışlanır."
        )
    with c_top2:
        sel_days = st.selectbox(
            "Doğrulama Penceresi:",
            options=[14, 30, 60, 90],
            index=1 if days_back == 30 else 0,
            format_func=lambda d: f"Son {d} Gün",
            key="hyb_ver_days_sel",
        )
    with c_top3:
        _hyb_now = datetime.datetime.now()
        _hyb_today_slot = _hyb_now.replace(
            hour=SNAPSHOT_SLOT_HOUR,
            minute=SNAPSHOT_SLOT_MINUTE,
            second=0,
            microsecond=0,
        )
        _hyb_today_str = _hyb_today_slot.strftime("%Y-%m-%d")
        if st.button("🔄 Hibrit Slotu Şimdi Kaydet", width="stretch", key="hyb_ver_snap_now"):
            if _hyb_now < _hyb_today_slot:
                st.info(
                    f"⏳ Bugünün 09:30 GÖP (D+1) kaydı henüz zamanı gelmedi "
                    f"(**{_hyb_today_slot.strftime('%d.%m.%Y')} 09:30**)."
                )
            else:
                with st.spinner(
                    f"{_hyb_today_str} 09:30 Günlük GÖP (D+1) hibrit RES+GES kaydı alınıyor..."
                ):
                    res_cap = capture_all_plants_snapshot(
                        slot_date=_hyb_today_str,
                        slot_label=SNAPSHOT_SLOT_LABEL,
                        slot_dt=_hyb_today_slot,
                        force=False,
                    )
                if res_cap.get("skipped"):
                    if res_cap.get("reason") == "already_captured":
                        st.info(
                            "Bugünün 09:30 GÖP (D+1) tahmini zaten veritabanında kilitli (güncellenmez)."
                        )
                    elif res_cap.get("reason") == "lock_active":
                        st.warning(
                            "⏳ Başka bir 09:30 GÖP kaydı şu anda çalışıyor; lütfen birkaç dakika sonra tekrar deneyin."
                        )
                    else:
                        st.info(f"Kayıt atlandı: {res_cap}")
                elif res_cap.get("status") == "OK":
                    st.success(
                        f"✅ {res_cap['run_date']} {res_cap['run_slot']} Günlük GÖP (D+1) kaydı kaydedildi "
                        f"({res_cap['plants_count']} santral)."
                    )
                    st.rerun()
                elif res_cap.get("status") == "PARTIAL":
                    st.warning(
                        f"⚠️ {res_cap['run_date']} {res_cap['run_slot']} kaydı kısmi tamamlandı "
                        f"({res_cap['plants_count']} santral). Eksik santraller için butona tekrar basabilirsiniz; "
                        "mevcut kilitli kayıtlar değiştirilmez."
                    )
                else:
                    st.warning(f"Kayıt uyarısı: {res_cap}")

    res_eval = evaluate_6slot_snapshots(plant_id=plant_id, days_back=int(sel_days))
    hyb_sum = res_eval.get("hybrid_summary") or {}
    hyb_score = res_eval.get("hybrid_scorecard")
    hyb_hr = res_eval.get("hybrid_hourly")

    # 2 Katmanlı GES Kalibrasyon Durumu (her zaman görünür; render'da yalnız disk okunur,
    # Open-Meteo Archive canlı çağrısı yalnızca "GES Kalibrasyonunu Yenile" butonuna bağlıdır)
    cal_l1 = get_saros_ges_pr_calibration(tilt_deg=DEFAULT_TILT_DEG, allow_live=False)
    mos_df, mos_meta = get_saros_solar_mos_calibration(days_back=max(90, int(sel_days)))

    ep_max = hyb_sum.get("epias_max_date")
    if ep_max is not None and ep_max < datetime.date.today():
        st.caption(
            f"ℹ️ EPİAŞ gerçekleşen güneş/rüzgâr verisi en son **{ep_max.strftime('%d.%m.%Y')}** tarihine kadar mevcuttur; "
            "sonraki saatler EPİAŞ senkronu tamamlandıkça otomatik doğrulanır."
        )

    if not hyb_sum.get("has_hybrid_snapshots"):
        st.info(
            "ℹ️ **Henüz hibrit GES kolonlu Günlük 09:30 GÖP (D+1) kaydı birikmedi.** "
            "Yeni şema artık aktif — ilk hibrit kaydı hemen oluşturmak için sağ üstteki "
            "**🔄 Hibrit Slotu Şimdi Kaydet** butonuna basabilir veya sıradaki **09:30 GÖP (D+1)** çekimini bekleyebilirsiniz. "
            "Veriler biriktikçe aşağıdaki 2. katman Snapshot Solar MOS matrisi otomatik olarak devreye girecektir."
        )
    else:
        # ── ÖZET KPI KARTLARI ──
        res_nmae = hyb_sum.get("res_nmae_noyat_pct")
        res_mae = hyb_sum.get("res_mae_noyat_mwh")
        ges_real = hyb_sum.get("ges_realization_unclipped_pct")
        ges_mae = hyb_sum.get("ges_mae_unclipped_mwh")
        hyb_nmae = hyb_sum.get("hybrid_nmae_noyat_pct")
        hyb_mae = hyb_sum.get("hybrid_mae_noyat_mwh")
        clean_h = int(hyb_sum.get("clean_ges_hours") or 0)
        clip_h = int(hyb_sum.get("clipped_ges_hours") or 0)
        tot_m = int(hyb_sum.get("total_matched_hours") or 0)

        k1, k2, k3, k4 = st.columns(4)
        with k1:
            render_metric_card(
                "RES NMAE (YAT Hariç)",
                f"%{res_nmae:.2f}" if pd.notna(res_nmae) else "⏳ Bekleniyor",
                f"MAE: {res_mae:.2f} MWh ({tot_m} sa)" if pd.notna(res_mae) else "EPİAŞ/SCADA eşleşmesi bekleniyor",
                "blue",
            )
        with k2:
            render_metric_card(
                "GES Gerçekleşme (Kısıntısız)",
                f"%{ges_real:.1f}" if pd.notna(ges_real) else "⏳ Bekleniyor",
                f"MAE: {ges_mae:.2f} MWh · {clean_h} temiz sa" if pd.notna(ges_mae) else f"{clean_h} temiz / {clip_h} kırpılmalı sa",
                "green" if (pd.notna(ges_real) and 90.0 <= float(ges_real) <= 110.0) else "orange",
                info_text="Enerji-ağırlıklı gerçekleşme (Σ Gerç. GES / Σ Tahmin GES Potansiyeli) — yalnızca düşük-RES, kırpılmasız ve YAT dışı saatler.",
            )
        with k3:
            render_metric_card(
                "Hibrit Toplam NMAE (143.5 MW)",
                f"%{hyb_nmae:.2f}" if pd.notna(hyb_nmae) else "⏳ Bekleniyor",
                f"MAE: {hyb_mae:.2f} MWh (YAT hariç)" if pd.notna(hyb_mae) else "EPİAŞ eşleşmesi bekleniyor",
                "purple",
            )
        with k4:
            act_cells = int(mos_meta.get("active_cells") or 0)
            mos_clean = int(mos_meta.get("clean_hours") or 0)
            render_metric_card(
                "GES Solar MOS Kalibrasyon",
                f"{act_cells} / 9 Hücre Aktif",
                f"{mos_clean} temiz saat (eşik ≥{SOLAR_MOS_MIN_SAMPLES}/hücre)",
                "green" if act_cells > 0 else "blue",
            )

        # ── GRAFİK: GES TAHMİN VS EPİAŞ SOLAR (KISINTISIZ vs RES-KIRPILMALI AYRIŞIMI) ──
        if hyb_hr is not None and not hyb_hr.empty:
            plot_df = hyb_hr.loc[hyb_hr["Actual_Hybrid_MWh"].notna()].copy()
            if not plot_df.empty:
                fig = make_subplots(
                    rows=2,
                    cols=1,
                    shared_xaxes=True,
                    vertical_spacing=0.10,
                    row_heights=[0.52, 0.48],
                    subplot_titles=(
                        "GES Tahmini (Saf Potansiyel vs. Verilebilir) vs. EPİAŞ Gerçekleşen Güneş — Kısıntısız Saat Ayrımı",
                        "Hibrit Toplam (RES + GES) Tahmini vs. EPİAŞ Gerçekleşen Toplam (MWh)",
                    ),
                )
                fig.add_trace(
                    go.Scatter(
                        x=plot_df["target_dt"],
                        y=plot_df["pred_ges_pot_mwh"],
                        mode="lines",
                        name="GES Saf Potansiyel Tahmini (MW)",
                        line=dict(color="#f59e0b", width=2, dash="dash"),
                    ),
                    row=1,
                    col=1,
                )
                fig.add_trace(
                    go.Scatter(
                        x=plot_df["target_dt"],
                        y=plot_df["pred_ges_export_mwh"],
                        mode="lines",
                        name="GES Verilebilir Tahmini (MW)",
                        line=dict(color="#ea580c", width=2),
                    ),
                    row=1,
                    col=1,
                )
                fig.add_trace(
                    go.Scatter(
                        x=plot_df["target_dt"],
                        y=plot_df["Actual_GES_MWh"],
                        mode="lines",
                        name="EPİAŞ Gerçekleşen GES (MW)",
                        line=dict(color="#0f172a", width=2.2),
                    ),
                    row=1,
                    col=1,
                )
                clean_pts = plot_df.loc[plot_df["is_unclipped_ges"]]
                if not clean_pts.empty:
                    fig.add_trace(
                        go.Scatter(
                            x=clean_pts["target_dt"],
                            y=clean_pts["Actual_GES_MWh"],
                            mode="markers",
                            name="Temiz (Kalibrasyona Giren)",
                            marker=dict(color="#16a34a", size=7, symbol="circle"),
                        ),
                        row=1,
                        col=1,
                    )
                clip_pts = plot_df.loc[
                    (plot_df["pred_ges_pot_mwh"] >= 5.0)
                    & (~plot_df["is_unclipped_ges"])
                    & (plot_df["ges_exclusion_reason"].isin(["RES Kırpılma Riski", "Resmi YAT / Kısıntı"]))
                ]
                if not clip_pts.empty:
                    fig.add_trace(
                        go.Scatter(
                            x=clip_pts["target_dt"],
                            y=clip_pts["Actual_GES_MWh"],
                            mode="markers",
                            name="Kırpılmalı / YAT (Kalibrasyon Dışı)",
                            marker=dict(color="#dc2626", size=7, symbol="x"),
                        ),
                        row=1,
                        col=1,
                    )

                fig.add_trace(
                    go.Scatter(
                        x=plot_df["target_dt"],
                        y=plot_df["pred_hybrid_mwh"],
                        mode="lines",
                        name="Hibrit Toplam Tahmin (MWh)",
                        line=dict(color="#7c3aed", width=2.2, dash="dash"),
                    ),
                    row=2,
                    col=1,
                )
                fig.add_trace(
                    go.Scatter(
                        x=plot_df["target_dt"],
                        y=plot_df["Actual_Hybrid_MWh"],
                        mode="lines",
                        name="EPİAŞ Gerçekleşen Toplam (MWh)",
                        line=dict(color="#0284c7", width=2.4),
                    ),
                    row=2,
                    col=1,
                )
                fig.update_layout(
                    height=540,
                    hovermode="x unified",
                    legend=dict(orientation="h", yanchor="bottom", y=1.03, xanchor="center", x=0.5),
                    margin=dict(l=40, r=20, t=60, b=35),
                )
                fig.update_yaxes(title_text="GES (MW)", row=1, col=1)
                fig.update_yaxes(title_text="Toplam (MWh)", row=2, col=1)
                st.plotly_chart(fig, width="stretch")

        # ── HİBRİT KARNE (Günlük 09:30 GÖP D+1 + Eski 4 Saatlik Arşiv Slotları) ──
        if hyb_score is not None and not hyb_score.empty:
            st.markdown(
                "#### 📊 Hibrit Başarı Karnesi — Günlük 09:30 GÖP (D+1) & Eski 4 Saatlik Arşiv "
                "(RES + Kısıntısız GES + Hibrit Toplam)"
            )
            st.dataframe(
                hyb_score.style.format(
                    {
                        "RES MAE (YAT Hariç, MWh)": lambda x: f"{x:.2f}" if pd.notna(x) else "—",
                        "GES MAE (Kısıntısız, MWh)": lambda x: f"{x:.2f}" if pd.notna(x) else "—",
                        "GES Gerçekleşme (Kısıntısız, %)": lambda x: f"%{x:.1f}" if pd.notna(x) else "—",
                        "Hibrit MAE (YAT Hariç, MWh)": lambda x: f"{x:.2f}" if pd.notna(x) else "—",
                        "Hibrit Doğruluk (%)": lambda x: f"%{x:.1f}" if pd.notna(x) else "—",
                    }
                ),
                width="stretch",
                hide_index=True,
            )

        # ── SAATLİK DETAY TABLOSU ──
        if hyb_hr is not None and not hyb_hr.empty:
            with st.expander("📋 Saatlik Hibrit (RES + GES) Doğrulama Detayı", expanded=False):
                cols_show = [
                    "target_dt",
                    "run_slot",
                    "pred_v2_mwh",
                    "Actual_RES_MWh",
                    "pred_ges_pot_mwh",
                    "pred_ges_export_mwh",
                    "Actual_GES_MWh",
                    "ges_realization_pct",
                    "pred_hybrid_mwh",
                    "Actual_Hybrid_MWh",
                    "ges_exclusion_reason",
                    "YAT_Saati",
                ]
                cols_show = [c for c in cols_show if c in hyb_hr.columns]
                disp_hr = hyb_hr[cols_show].sort_values("target_dt", ascending=False).rename(
                    columns={
                        "target_dt": "Hedef Saat",
                        "run_slot": "Slot",
                        "pred_v2_mwh": "RES Tahmin (MW)",
                        "Actual_RES_MWh": "RES Gerç. (MW)",
                        "pred_ges_pot_mwh": "GES Potansiyel (MW)",
                        "pred_ges_export_mwh": "GES Verilebilir (MW)",
                        "Actual_GES_MWh": "GES Gerç. EPİAŞ (MW)",
                        "ges_realization_pct": "GES Gerçekleşme (%)",
                        "pred_hybrid_mwh": "Hibrit Tahmin (MWh)",
                        "Actual_Hybrid_MWh": "Hibrit Gerç. (MWh)",
                        "ges_exclusion_reason": "GES Kalibrasyon Filtresi",
                        "YAT_Saati": "YAT Saati",
                    }
                )
                st.dataframe(disp_hr, width="stretch", hide_index=True)

    # ── 2 KATMANLI GES KALİBRASYON PANELİ ──
    st.markdown("---")
    c_cal1, c_cal2 = st.columns([3.2, 1.1])
    with c_cal1:
        st.markdown("#### 🧠 İki Katmanlı GES Kalibrasyon Durumu (Yalnızca Düşük-RES Kısıntısız Saatler)")
    with c_cal2:
        if st.button("♻️ GES Kalibrasyonunu Yenile", width="stretch", key="hyb_ver_recal_btn"):
            try:
                calibrate_saros_ges_pr_cached.clear()
                _get_saros_solar_mos_cached.clear()
                fetch_saros_ges_forecast.clear()
                # Açık kullanıcı aksiyonu: PR kalibrasyon disk önbelleğini tazeleyip canlı hesapla
                get_saros_ges_pr_calibration(
                    tilt_deg=DEFAULT_TILT_DEG, allow_live=True, force_refresh=True
                )
            except Exception:
                pass
            st.success("✅ GES PR + Snapshot Solar MOS önbelleği temizlendi.")
            st.rerun()

    st.info(
        f"**1. Katman (Fiziksel Saha PR):** {cal_l1.get('note', '—')}\n\n"
        f"**2. Katman (Biriken Snapshot Solar MOS):** {mos_meta.get('note', '—')}"
    )

    if mos_df is not None and not mos_df.empty:
        disp_mos = pd.DataFrame(
            {
                "Bulutluluk Bandı": mos_df["cloud_label"],
                "Gün Dilimi": mos_df["period_label"],
                "Temiz Saat (Düşük-RES)": mos_df["sample_count"],
                "Medyan Gerçekleşme Oranı": mos_df["median_ratio"].map(lambda v: f"%{v*100:.1f}" if pd.notna(v) else "—"),
                "Uygulanan Çarpan": mos_df["factor"].map(lambda v: f"{v:.3f}×"),
                "Durum": [
                    "🟢 Aktif (Empirik)" if bool(emp) else f"⏳ Birikiyor ({int(cnt)}/{SOLAR_MOS_MIN_SAMPLES})"
                    for emp, cnt in zip(mos_df["is_empirical"], mos_df["sample_count"])
                ],
            }
        )
        st.dataframe(disp_mos, width="stretch", hide_index=True)
