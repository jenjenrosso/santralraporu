# -*- coding: utf-8 -*-
"""
4 Saatlik Sabit Tahmin Karnesi (00 / 04 / 08 / 12 / 16 / 20 · 24 Saat Öncesi Doğrulama) UI
"""
from __future__ import annotations

import datetime
import streamlit as st
import pandas as pd

from services.forecast_snapshot_service import (
    capture_all_plants_snapshot,
    evaluate_6slot_snapshots,
    get_latest_snapshot_slot,
    get_next_snapshot_slot,
    is_snapshot_daemon_alive,
    read_snapshot_heartbeat,
)


def render_6slot_snapshot_verification_tab(plant_id: str) -> None:
    hb = read_snapshot_heartbeat()
    daemon_alive = is_snapshot_daemon_alive(max_age_seconds=180)
    cur_date, cur_slot, cur_dt = get_latest_snapshot_slot()
    _, next_slot, next_dt = get_next_snapshot_slot()
    rem_min = max(1, int((next_dt - datetime.datetime.now()).total_seconds() // 60))

    c_st1, c_st2 = st.columns([3.2, 1.3])
    with c_st1:
        if daemon_alive:
            st.success(
                f"🟢 **Arka Plan Snapshot Servisi Aktif** (PID: `{hb.get('pid', '—')}`) · "
                f"Sabit Slotlar: `00:00 · 04:00 · 08:00 · 12:00 · 16:00 · 20:00` · "
                f"Sıradaki Çekim: **{next_slot}** (~{rem_min} dk)"
            )
        else:
            st.info(
                f"🕒 **Sabit Duvar Saati Planı:** `00:00 · 04:00 · 08:00 · 12:00 · 16:00 · 20:00` · "
                f"Geçerli Slot: **{cur_date} {cur_slot}** · Sıradaki: **{next_slot}** (~{rem_min} dk). "
                "Tarayıcıdan bağımsız gece çekimleri için sunucuyu `python run_app.py` ile başlatabilirsiniz."
            )
    with c_st2:
        if st.button("🔄 Geçerli Slotu Şimdi Kaydet", width="stretch", key="snap_manual_trigger_btn"):
            with st.spinner(f"Tüm santraller için {cur_date} {cur_slot} (24 saatlik) tahmin anlık görüntüsü alınıyor..."):
                res = capture_all_plants_snapshot(slot_date=cur_date, slot_label=cur_slot, slot_dt=cur_dt, force=True)
            if res.get("status") in ("OK", "PARTIAL"):
                st.success(f"✅ {res['run_date']} {res['run_slot']} kaydedildi ({res['plants_count']} santral).")
                st.rerun()
            else:
                st.warning(f"Kayıt uyarısı: {res}")

    res_eval = evaluate_6slot_snapshots(plant_id=plant_id, days_back=30)
    df_score = res_eval["slot_scorecard"]
    df_all = res_eval.get("hourly_all", pd.DataFrame())
    df_p24 = res_eval["point_24h"]
    df_w24 = res_eval["window_24h"]
    df_runs = res_eval["runs"]
    is_hybrid = bool(res_eval.get("is_hybrid_plant"))

    if res_eval["snapshots"].empty:
        st.info(
            f"ℹ️ **{plant_id}** için henüz dondurulmuş 4 saatlik tahmin kaydı yok. "
            "İlk kaydı hemen oluşturmak için sağ üstteki **🔄 Geçerli Slotu Şimdi Kaydet** butonuna basabilir veya "
            "sıradaki sabit slotu (**" + next_slot + "**) bekleyebilirsiniz."
        )
        return

    st.markdown("### 📊 6 Sabit Saat Dilimi Başarı Karnesi (00:00 – 20:00)")
    st.caption(
        "Hangi saat diliminde alınan tahminin 24 saat sonrası için daha tutarlı olduğunu gösterir "
        "(GÖP / GİP karar desteği). **24s Nokta Gerçekleşme (%)** enerji-ağırlıklı (`Σ Gerçek / Σ Tahmin`) "
        "ve YAT saatleri hariç hesaplanır; küçük üretimli saatlerin ortalamayı patlatması engellenir."
    )
    if not df_score.empty:
        st.dataframe(
            df_score.style.format(
                {
                    "24s Nokta MAE (MWh)": lambda x: f"{x:.2f}" if pd.notna(x) else "—",
                    "YAT Hariç MAE (MWh)": lambda x: f"{x:.2f}" if pd.notna(x) else "—",
                    "YAT Hariç NMAE (%)": lambda x: f"%{x:.2f}" if pd.notna(x) else "—",
                    "24s Nokta Gerçekleşme (%)": lambda x: f"%{x:.1f}" if pd.notna(x) else "—",
                    "24s Toplam Doğruluk (%)": lambda x: f"%{x:.1f}" if pd.notna(x) else "—",
                }
            ),
            width="stretch",
            hide_index=True,
        )

    sub_tab_hr, sub_tab_pt, sub_tab_win, sub_tab_runs = st.tabs([
        "🕒 Koşu Bazlı 24 Saatlik Detay (Saat Saat)",
        "🎯 24 Saat Öncesi Birebir Kıyaslama (t vs t+24s)",
        "📦 24 Saatlik Pencere Özeti (Koşu Bazlı Toplam MWh)",
        "📋 Arşivlenen Koşu Geçmişi",
    ])

    def _fmt_opt(val, fmt: str = "{:.2f}", empty: str = "—") -> str:
        return fmt.format(val) if pd.notna(val) else empty

    with sub_tab_hr:
        if df_all is None or df_all.empty:
            st.caption("Saatlik koşu detayı henüz oluşmadı.")
        else:
            _safe_k = "".join(ch if ch.isalnum() else "_" for ch in str(plant_id))
            avail_dates = sorted(df_all["run_date"].dropna().astype(str).unique().tolist(), reverse=True)
            f_c1, f_c2 = st.columns([1.2, 1.2])
            with f_c1:
                sel_rdate = st.selectbox("📅 Tahmin Tarihi:", options=avail_dates, index=0, key=f"snap_hr_date_{_safe_k}")
            avail_slots = sorted(
                df_all.loc[df_all["run_date"].astype(str) == sel_rdate, "run_slot"].dropna().astype(str).unique().tolist()
            )
            with f_c2:
                sel_rslot = st.selectbox("🕙 Koşu Saati:", options=avail_slots, index=0, key=f"snap_hr_slot_{_safe_k}")

            sub_run = df_all[
                (df_all["run_date"].astype(str) == sel_rdate) & (df_all["run_slot"].astype(str) == sel_rslot)
            ].sort_values("horizon_hours", ascending=True).copy()

            if sub_run.empty:
                st.info("Seçili tarih ve koşu saati için saatlik kayıt bulunamadı.")
            else:
                has_ges_run = (
                    is_hybrid
                    and "pred_ges_export_mwh" in sub_run.columns
                    and pd.to_numeric(sub_run["pred_ges_export_mwh"], errors="coerce").notna().any()
                )
                # Seçili koşu için hızlı 24s özet şeridi
                _w1_24 = sub_run[(sub_run["horizon_hours"] >= 1) & (sub_run["horizon_hours"] <= 24)]
                _res_sum = float(pd.to_numeric(_w1_24["pred_v2_mwh"], errors="coerce").sum())
                if is_hybrid:
                    _ges_exp_sum = (
                        float(pd.to_numeric(_w1_24["pred_ges_export_mwh"], errors="coerce").sum())
                        if has_ges_run
                        else None
                    )
                    _ges_pot_sum = (
                        float(pd.to_numeric(_w1_24["pred_ges_pot_mwh"], errors="coerce").sum())
                        if has_ges_run and "pred_ges_pot_mwh" in _w1_24.columns
                        else None
                    )
                    _hyb_sum = (
                        float(pd.to_numeric(_w1_24["pred_hybrid_mwh"], errors="coerce").sum())
                        if has_ges_run and "pred_hybrid_mwh" in _w1_24.columns
                        else None
                    )
                    m1, m2, m3, m4 = st.columns(4)
                    m1.metric("RES 24s Tahmin (+1..24s)", f"{_res_sum:,.1f} MWh")
                    m2.metric("GES 24s Verilebilir", f"{_ges_exp_sum:,.1f} MWh" if _ges_exp_sum is not None else "—")
                    m3.metric("GES 24s Potansiyel", f"{_ges_pot_sum:,.1f} MWh" if _ges_pot_sum is not None else "—")
                    m4.metric("Hibrit Toplam 24s", f"{_hyb_sum:,.1f} MWh" if _hyb_sum is not None else "—")
                    if not has_ges_run:
                        st.caption("ℹ️ Bu eski koşuda hibrit GES sütunları henüz arşivlenmemişti; yeni çekimlerde RES + GES ayrı görünür.")
                else:
                    st.caption(f"📊 **{sel_rdate} {sel_rslot}** koşusu · 24 saatlik (+1..24s) toplam RES tahmini: **`{_res_sum:,.1f} MWh`**")

                if is_hybrid:
                    disp_hr = pd.DataFrame(
                        {
                            "Ufuk (+sa)": sub_run["horizon_hours"].map(lambda h: f"+{int(h)}s"),
                            "Hedef Saat": sub_run["target_ts"],
                            "RES Tahmini (MWh)": pd.to_numeric(sub_run["pred_v2_mwh"], errors="coerce"),
                            "GES Verilebilir (MWh)": pd.to_numeric(sub_run.get("pred_ges_export_mwh"), errors="coerce") if "pred_ges_export_mwh" in sub_run.columns else pd.NA,
                            "GES Potansiyel (MWh)": pd.to_numeric(sub_run.get("pred_ges_pot_mwh"), errors="coerce") if "pred_ges_pot_mwh" in sub_run.columns else pd.NA,
                            "Hibrit Toplam (MWh)": pd.to_numeric(sub_run.get("pred_hybrid_mwh"), errors="coerce") if "pred_hybrid_mwh" in sub_run.columns else pd.NA,
                            "Gerç. RES (MWh)": pd.to_numeric(sub_run.get("Actual_MWh"), errors="coerce"),
                            "Gerç. GES (MWh)": pd.to_numeric(sub_run.get("EPIAS_Solar_MWh"), errors="coerce"),
                            "Gerç. Toplam (MWh)": pd.to_numeric(sub_run.get("EPIAS_Total_MWh"), errors="coerce"),
                            "RES Sapma (MWh)": pd.to_numeric(sub_run.get("Diff_RES_MWh"), errors="coerce"),
                            "Rüzgâr 100m (m/s)": pd.to_numeric(sub_run.get("wind_speed_100m"), errors="coerce"),
                        }
                    )
                    st.dataframe(
                        disp_hr.style.format(
                            {
                                "RES Tahmini (MWh)": lambda x: _fmt_opt(x),
                                "GES Verilebilir (MWh)": lambda x: _fmt_opt(x),
                                "GES Potansiyel (MWh)": lambda x: _fmt_opt(x),
                                "Hibrit Toplam (MWh)": lambda x: _fmt_opt(x),
                                "Gerç. RES (MWh)": lambda x: _fmt_opt(x, empty="⏳ Bekleniyor"),
                                "Gerç. GES (MWh)": lambda x: _fmt_opt(x, empty="—"),
                                "Gerç. Toplam (MWh)": lambda x: _fmt_opt(x, empty="—"),
                                "RES Sapma (MWh)": lambda x: _fmt_opt(x, "{:+.2f}"),
                                "Rüzgâr 100m (m/s)": lambda x: _fmt_opt(x, "{:.1f}"),
                            }
                        ),
                        width="stretch",
                        hide_index=True,
                        height=460,
                    )
                else:
                    disp_hr = pd.DataFrame(
                        {
                            "Ufuk (+sa)": sub_run["horizon_hours"].map(lambda h: f"+{int(h)}s"),
                            "Hedef Saat": sub_run["target_ts"],
                            "RES Tahmini (MWh)": pd.to_numeric(sub_run["pred_v2_mwh"], errors="coerce"),
                            "Gerçekleşen (MWh)": pd.to_numeric(sub_run.get("Actual_MWh"), errors="coerce"),
                            "Sapma (MWh)": pd.to_numeric(sub_run.get("Diff_RES_MWh"), errors="coerce"),
                            "Rüzgâr 100m (m/s)": pd.to_numeric(sub_run.get("wind_speed_100m"), errors="coerce"),
                        }
                    )
                    st.dataframe(
                        disp_hr.style.format(
                            {
                                "RES Tahmini (MWh)": lambda x: _fmt_opt(x),
                                "Gerçekleşen (MWh)": lambda x: _fmt_opt(x, empty="⏳ Bekleniyor"),
                                "Sapma (MWh)": lambda x: _fmt_opt(x, "{:+.2f}"),
                                "Rüzgâr 100m (m/s)": lambda x: _fmt_opt(x, "{:.1f}"),
                            }
                        ),
                        width="stretch",
                        hide_index=True,
                        height=460,
                    )

                st.download_button(
                    label=f"📥 {sel_rdate} {sel_rslot} Saatlik Detayını İndir (CSV)",
                    data=disp_hr.to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"Snapshot_{_safe_k}_{sel_rdate}_{sel_rslot.replace(':', '')}.csv",
                    mime="text/csv",
                    key=f"snap_hr_csv_{_safe_k}_{sel_rdate}_{sel_rslot}",
                )

    with sub_tab_pt:
        if df_p24.empty:
            st.caption("24 saat öncesi hedef noktası kaydı henüz oluşmadı.")
        else:
            if is_hybrid:
                disp_24 = pd.DataFrame(
                    {
                        "Tahmin Tarihi": df_p24["run_date"],
                        "Koşu Saati": df_p24["run_slot"],
                        "Hedef Saat (+24s)": df_p24["target_ts"],
                        "RES Tahmini (MWh)": pd.to_numeric(df_p24["pred_v2_mwh"], errors="coerce"),
                        "GES Verilebilir (MWh)": pd.to_numeric(df_p24["pred_ges_export_mwh"], errors="coerce") if "pred_ges_export_mwh" in df_p24.columns else pd.NA,
                        "Hibrit Toplam (MWh)": pd.to_numeric(df_p24["pred_hybrid_mwh"], errors="coerce") if "pred_hybrid_mwh" in df_p24.columns else pd.NA,
                        "Gerç. RES (MWh)": pd.to_numeric(df_p24["Actual_MWh"], errors="coerce"),
                        "Gerç. GES (MWh)": pd.to_numeric(df_p24["EPIAS_Solar_MWh"], errors="coerce") if "EPIAS_Solar_MWh" in df_p24.columns else pd.NA,
                        "RES Sapma (MWh)": pd.to_numeric(df_p24["Diff_MWh"], errors="coerce"),
                        "RES Gerçekleşme (%)": pd.to_numeric(df_p24["Realization_Pct"], errors="coerce"),
                    }
                )
                st.dataframe(
                    disp_24.style.format(
                        {
                            "RES Tahmini (MWh)": lambda x: _fmt_opt(x),
                            "GES Verilebilir (MWh)": lambda x: _fmt_opt(x),
                            "Hibrit Toplam (MWh)": lambda x: _fmt_opt(x),
                            "Gerç. RES (MWh)": lambda x: _fmt_opt(x, empty="⏳ Bekleniyor"),
                            "Gerç. GES (MWh)": lambda x: _fmt_opt(x),
                            "RES Sapma (MWh)": lambda x: _fmt_opt(x, "{:+.2f}"),
                            "RES Gerçekleşme (%)": lambda x: _fmt_opt(x, "%{:.1f}"),
                        }
                    ),
                    width="stretch",
                    hide_index=True,
                )
            else:
                disp_24 = df_p24[
                    [
                        "run_date",
                        "run_slot",
                        "target_ts",
                        "pred_v2_mwh",
                        "Actual_MWh",
                        "Diff_MWh",
                        "Realization_Pct",
                    ]
                ].copy()
                disp_24.columns = [
                    "Tahmin Tarihi",
                    "Koşu Saati",
                    "Hedef Saat (+24s)",
                    "24s Önce RES Tahmini (MWh)",
                    "Gerçekleşen SCADA (MWh)",
                    "Sapma (MWh)",
                    "Gerçekleşme (%)",
                ]
                st.dataframe(
                    disp_24.style.format(
                        {
                            "24s Önce RES Tahmini (MWh)": "{:.2f}",
                            "Gerçekleşen SCADA (MWh)": lambda x: f"{x:.2f}" if pd.notna(x) else "⏳ Bekleniyor",
                            "Sapma (MWh)": lambda x: f"{x:+.2f}" if pd.notna(x) else "—",
                            "Gerçekleşme (%)": lambda x: f"%{x:.1f}" if pd.notna(x) else "—",
                        }
                    ),
                    width="stretch",
                    hide_index=True,
                )

    with sub_tab_win:
        if df_w24.empty:
            st.caption("Henüz 24 saatlik pencere özeti oluşmadı.")
        else:
            if is_hybrid and "Pred_24h_GES_Exp_MWh" in df_w24.columns:
                disp_w = pd.DataFrame(
                    {
                        "Koşu Tarihi": df_w24["run_date"],
                        "Koşu Saati": df_w24["run_slot"],
                        "Eşleşen Saat": df_w24["Matched_Hours"],
                        "RES 24s Tahmin (MWh)": pd.to_numeric(df_w24["Pred_24h_RES_All_MWh"], errors="coerce"),
                        "GES 24s Verilebilir (MWh)": pd.to_numeric(df_w24["Pred_24h_GES_Exp_MWh"], errors="coerce"),
                        "Hibrit 24s Toplam (MWh)": pd.to_numeric(df_w24["Pred_24h_Hybrid_MWh"], errors="coerce"),
                        "Gerç. RES 24s (MWh)": pd.to_numeric(df_w24["Actual_24h_MWh"], errors="coerce"),
                        "Gerç. GES 24s (MWh)": pd.to_numeric(df_w24["Actual_24h_GES_MWh"], errors="coerce"),
                        "RES Doğruluk (%)": pd.to_numeric(df_w24["Accuracy_24h_Pct"], errors="coerce"),
                    }
                )
                st.dataframe(
                    disp_w.style.format(
                        {
                            "RES 24s Tahmin (MWh)": lambda x: _fmt_opt(x, "{:,.1f}"),
                            "GES 24s Verilebilir (MWh)": lambda x: _fmt_opt(x, "{:,.1f}"),
                            "Hibrit 24s Toplam (MWh)": lambda x: _fmt_opt(x, "{:,.1f}"),
                            "Gerç. RES 24s (MWh)": lambda x: _fmt_opt(x, "{:,.1f}", "⏳ Veri Bekleniyor"),
                            "Gerç. GES 24s (MWh)": lambda x: _fmt_opt(x, "{:,.1f}"),
                            "RES Doğruluk (%)": lambda x: _fmt_opt(x, "%{:.1f}"),
                        }
                    ),
                    width="stretch",
                    hide_index=True,
                )
            else:
                disp_w = df_w24[
                    [
                        "run_date",
                        "run_slot",
                        "Matched_Hours",
                        "Pred_24h_MWh",
                        "Actual_24h_MWh",
                        "Diff_24h_MWh",
                        "Accuracy_24h_Pct",
                    ]
                ].copy()
                disp_w.columns = [
                    "Koşu Tarihi",
                    "Koşu Saati",
                    "Eşleşen Saat",
                    "24s RES Tahmin Toplam (MWh)",
                    "24s Gerçek Toplam (MWh)",
                    "Fark (MWh)",
                    "24s Doğruluk (%)",
                ]
                st.dataframe(
                    disp_w.style.format(
                        {
                            "24s RES Tahmin Toplam (MWh)": "{:,.1f}",
                            "24s Gerçek Toplam (MWh)": lambda x: f"{x:,.1f}" if pd.notna(x) else "⏳ Veri Bekleniyor",
                            "Fark (MWh)": lambda x: f"{x:+,.1f}" if pd.notna(x) else "—",
                            "24s Doğruluk (%)": lambda x: f"%{x:.1f}" if pd.notna(x) else "—",
                        }
                    ),
                    width="stretch",
                    hide_index=True,
                )

    with sub_tab_runs:
        if df_runs.empty:
            st.caption("Koşu geçmişi bulunamadı.")
        else:
            st.dataframe(df_runs, width="stretch", hide_index=True)
