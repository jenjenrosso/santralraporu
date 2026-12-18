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
    df_p24 = res_eval["point_24h"]
    df_w24 = res_eval["window_24h"]
    df_runs = res_eval["runs"]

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

    sub_tab_pt, sub_tab_win, sub_tab_runs = st.tabs([
        "🎯 24 Saat Öncesi Birebir Kıyaslama (t vs t+24s)",
        "📦 24 Saatlik Pencere Özeti (Koşu Bazlı Toplam MWh)",
        "🕒 Arşivlenen Koşu Geçmişi",
    ])

    with sub_tab_pt:
        if df_p24.empty:
            st.caption("24 saat öncesi hedef noktası kaydı henüz oluşmadı.")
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
                "24s Önce Tahmin (MWh)",
                "Gerçekleşen SCADA (MWh)",
                "Sapma (MWh)",
                "Gerçekleşme (%)",
            ]
            st.dataframe(
                disp_24.style.format(
                    {
                        "24s Önce Tahmin (MWh)": "{:.2f}",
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
                "24s Tahmin Toplam (MWh)",
                "24s Gerçek Toplam (MWh)",
                "Fark (MWh)",
                "24s Doğruluk (%)",
            ]
            st.dataframe(
                disp_w.style.format(
                    {
                        "24s Tahmin Toplam (MWh)": "{:,.1f}",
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
