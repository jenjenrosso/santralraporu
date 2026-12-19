# -*- coding: utf-8 -*-
"""
Günlük 09:30 GÖP (D+1) Tahmin Doğrulama UI
==========================================
- Günde 1 kez 09:30'da dondurulan ve değişmeyen D+1 (00:00–23:00) GÖP tahmininin
  ertesi gün gerçekleşen üretimle karşılaştırıldığı ana görünüm.
- Eski 6 slotlu (00:00–20:00) 4 saatlik arşiv kayıtları salt-okunur olarak
  ayrı bir expander içinde korunur; günlük 09:30 kayıtlarıyla karışmaz.
- Sayfa açılışı ve filtre değişimleri yalnızca SQLite okur; Open-Meteo'ya çıkmaz.
"""
from __future__ import annotations

import datetime
import streamlit as st
import pandas as pd

from services.forecast_snapshot_service import (
    SNAPSHOT_SLOT_HOUR,
    SNAPSHOT_SLOT_LABEL,
    SNAPSHOT_SLOT_MINUTE,
    capture_all_plants_snapshot,
    evaluate_6slot_snapshots,
    get_latest_snapshot_slot,
    get_next_snapshot_slot,
    is_snapshot_daemon_alive,
    read_snapshot_heartbeat,
)

_LEGACY_SLOTS = ("00:00", "04:00", "08:00", "12:00", "16:00", "20:00")
_LOCKED_MSG = "Bugünün 09:30 GÖP (D+1) tahmini zaten veritabanında kilitli (güncellenmez)."


def _fmt_opt(val, fmt: str = "{:.2f}", empty: str = "—") -> str:
    return fmt.format(val) if pd.notna(val) else empty


def _is_hybrid_run(sub: pd.DataFrame) -> bool:
    return (
        "pred_ges_export_mwh" in sub.columns
        and pd.to_numeric(sub["pred_ges_export_mwh"], errors="coerce").notna().any()
    )


def render_6slot_snapshot_verification_tab(plant_id: str) -> None:
    hb = read_snapshot_heartbeat()
    daemon_alive = is_snapshot_daemon_alive(max_age_seconds=180)
    now_dt = datetime.datetime.now()
    cur_date, cur_slot, cur_dt = get_latest_snapshot_slot(now_dt)
    _, next_slot, next_dt = get_next_snapshot_slot(now_dt)
    rem_min = max(1, int((next_dt - now_dt).total_seconds() // 60))
    today_slot_dt = now_dt.replace(
        hour=SNAPSHOT_SLOT_HOUR,
        minute=SNAPSHOT_SLOT_MINUTE,
        second=0,
        microsecond=0,
    )
    today_str = today_slot_dt.strftime("%Y-%m-%d")

    res_eval = evaluate_6slot_snapshots(plant_id=plant_id, days_back=30)
    df_runs = res_eval.get("runs", pd.DataFrame())
    last_saved_day = "—"
    if df_runs is not None and not df_runs.empty and "run_slot" in df_runs.columns:
        _status_col = (
            df_runs["status"].astype(str)
            if "status" in df_runs.columns
            else pd.Series("", index=df_runs.index)
        )
        _d1_runs = df_runs[
            (df_runs["run_slot"].astype(str) == SNAPSHOT_SLOT_LABEL)
            & _status_col.isin(["OK", "PARTIAL"])
        ]
        if not _d1_runs.empty:
            last_saved_day = str(_d1_runs["run_date"].astype(str).max())

    c_st1, c_st2 = st.columns([3.2, 1.3])
    with c_st1:
        if daemon_alive:
            st.success(
                f"🟢 **Günlük 09:30 GÖP (D+1) Tahmin Servisi Aktif** (PID: `{hb.get('pid', '—')}`) · "
                f"Tek Sabit Slot: `09:30 GÖP (D+1)` · Son Kaydedilen Gün: **{last_saved_day}** · "
                f"Sıradaki Çekim: **{next_dt.strftime('%d.%m.%Y')} {next_slot}** (~{rem_min} dk)"
            )
        else:
            st.info(
                f"🕒 **Günlük Tek Sabit Slot:** `09:30 GÖP (D+1)` · Son Kaydedilen Gün: **{last_saved_day}** · "
                f"Sıradaki Çekim: **{next_dt.strftime('%d.%m.%Y')} {next_slot}** (~{rem_min} dk). "
                "Tarayıcıdan bağımsız günlük çekimler için sunucuyu `python run_app.py` ile başlatabilirsiniz."
            )
    with c_st2:
        if st.button("🔄 Bugünün 09:30 GÖP Tahminini Kaydet", width="stretch", key="snap_manual_trigger_btn"):
            if now_dt < today_slot_dt:
                st.warning(
                    f"⏳ Bugünün 09:30 GÖP (D+1) çekimi henüz zamanı gelmedi "
                    f"(**{today_slot_dt.strftime('%d.%m.%Y')} 09:30**). "
                    "D+1 tahmini 09:30'da otomatik olarak kaydedilir."
                )
            else:
                with st.spinner(
                    f"Bugünün {today_str} 09:30 GÖP (D+1) tahmini tüm santraller için kaydediliyor..."
                ):
                    res = capture_all_plants_snapshot(
                        slot_date=today_str,
                        slot_label=SNAPSHOT_SLOT_LABEL,
                        slot_dt=today_slot_dt,
                        force=False,
                    )
                if res.get("skipped"):
                    if res.get("reason") == "already_captured":
                        st.info(_LOCKED_MSG)
                    elif res.get("reason") == "lock_active":
                        st.warning(
                            "⏳ Başka bir 09:30 GÖP kaydı şu anda çalışıyor; lütfen birkaç dakika sonra tekrar deneyin."
                        )
                    else:
                        st.info(f"Kayıt atlandı: {res}")
                elif res.get("status") == "OK":
                    st.success(
                        f"✅ {res['run_date']} {res['run_slot']} GÖP (D+1) tahmini kaydedildi "
                        f"({res['plants_count']} santral)."
                    )
                    st.rerun()
                elif res.get("status") == "PARTIAL":
                    st.warning(
                        f"⚠️ {res['run_date']} {res['run_slot']} kaydı kısmi tamamlandı "
                        f"({res['plants_count']} santral). Eksik santraller için butona tekrar basabilirsiniz; "
                        "mevcut kilitli kayıtlar değiştirilmez."
                    )
                else:
                    st.warning(f"Kayıt uyarısı: {res}")

    df_score = res_eval["slot_scorecard"]
    df_all = res_eval.get("hourly_all", pd.DataFrame())
    df_p24 = res_eval["point_24h"]
    df_w24 = res_eval["window_24h"]
    df_gop = res_eval.get("gop_d1_daily", pd.DataFrame())
    is_hybrid = bool(res_eval.get("is_hybrid_plant"))

    if res_eval["snapshots"].empty:
        st.info(
            f"ℹ️ **{plant_id}** için henüz dondurulmuş 09:30 GÖP (D+1) tahmin kaydı yok. "
            "İlk kaydı oluşturmak için sağ üstteki **🔄 Bugünün 09:30 GÖP Tahminini Kaydet** butonuna basabilir veya "
            f"sıradaki **{next_dt.strftime('%d.%m.%Y')} 09:30** çekimini bekleyebilirsiniz."
        )
        return

    _safe_k = "".join(ch if ch.isalnum() else "_" for ch in str(plant_id))

    # ── ANA GÖRÜNÜM: Günlük 09:30 GÖP (D+1) Tahmin vs. Gerçekleşen ──
    st.markdown("## 📅 Günlük 09:30 GÖP (D+1) Tahmin vs. Gerçekleşen")
    st.caption(
        "Her sabah 09:30'da dondurulan tek günlük GÖP tahmini, ertesi günün (D+1 00:00–23:00) tam 24 saati için "
        "gerçekleşen üretimle karşılaştırılır. Kayıtlar değişmezdir; gün içinde yeniden yazılmaz ve sayfa açılışı "
        "Open-Meteo'ya istek atmaz."
    )

    if df_gop is None or df_gop.empty:
        st.info(
            f"ℹ️ **{plant_id}** için henüz 09:30 GÖP (D+1) günlük özeti oluşmadı. "
            "İlk 09:30 kaydı geldikten sonra hedef gün D+1 gerçekleşmeleriyle otomatik doğrulanır."
        )
    else:
        st.markdown("### 📊 Günlük 09:30 GÖP (D+1) Özet Tablosu")
        _sum_data = {
            "Hedef Gün (D+1)": df_gop["target_date"].astype(str),
            "Çekim (D 09:30)": df_gop["run_date"].astype(str) + " " + df_gop["run_slot"].astype(str),
            "24s RES Tahmini (MWh)": pd.to_numeric(df_gop["Pred_D1_MWh"], errors="coerce"),
            "24s Gerçekleşen (MWh)": pd.to_numeric(df_gop["Actual_D1_MWh"], errors="coerce"),
            "Sapma (MWh)": pd.to_numeric(df_gop["Diff_D1_MWh"], errors="coerce"),
            "MAE (MWh)": pd.to_numeric(df_gop["MAE_D1_MWh"], errors="coerce")
            if "MAE_D1_MWh" in df_gop.columns
            else pd.Series(float("nan"), index=df_gop.index),
            "Doğruluk (%)": pd.to_numeric(df_gop["Accuracy_D1_Pct"], errors="coerce"),
            "Doğrulanan Saat": df_gop["Matched_Hours"].astype(int).astype(str)
            + "/"
            + df_gop["Total_Hours"].astype(int).astype(str),
        }
        _sum_fmt = {
            "24s RES Tahmini (MWh)": lambda x: _fmt_opt(x, "{:,.1f}"),
            "24s Gerçekleşen (MWh)": lambda x: _fmt_opt(x, "{:,.1f}", "⏳ Bekleniyor"),
            "Sapma (MWh)": lambda x: _fmt_opt(x, "{:+,.1f}"),
            "MAE (MWh)": lambda x: _fmt_opt(x, "{:,.2f}"),
            "Doğruluk (%)": lambda x: _fmt_opt(x, "%{:.1f}"),
        }
        if is_hybrid:
            if "Pred_D1_GES_Exp_MWh" in df_gop.columns:
                _sum_data["GES Tahmini (Verilebilir, MWh)"] = pd.to_numeric(
                    df_gop["Pred_D1_GES_Exp_MWh"], errors="coerce"
                )
                _sum_fmt["GES Tahmini (Verilebilir, MWh)"] = lambda x: _fmt_opt(x, "{:,.1f}")
            if "EPIAS_Solar_D1_MWh" in df_gop.columns:
                _sum_data["GES Gerçekleşen (MWh)"] = pd.to_numeric(df_gop["EPIAS_Solar_D1_MWh"], errors="coerce")
                _sum_fmt["GES Gerçekleşen (MWh)"] = lambda x: _fmt_opt(x, "{:,.1f}")
            if "Pred_D1_Hybrid_MWh" in df_gop.columns:
                _sum_data["Hibrit Tahmin (MWh)"] = pd.to_numeric(df_gop["Pred_D1_Hybrid_MWh"], errors="coerce")
                _sum_fmt["Hibrit Tahmin (MWh)"] = lambda x: _fmt_opt(x, "{:,.1f}")
            if "EPIAS_Total_D1_MWh" in df_gop.columns:
                _sum_data["Hibrit Gerçekleşen (MWh)"] = pd.to_numeric(
                    df_gop["EPIAS_Total_D1_MWh"], errors="coerce"
                )
                _sum_fmt["Hibrit Gerçekleşen (MWh)"] = lambda x: _fmt_opt(x, "{:,.1f}")
            if "Diff_Hybrid_D1_MWh" in df_gop.columns:
                _sum_data["Hibrit Sapma (MWh)"] = pd.to_numeric(df_gop["Diff_Hybrid_D1_MWh"], errors="coerce")
                _sum_fmt["Hibrit Sapma (MWh)"] = lambda x: _fmt_opt(x, "{:+,.1f}")
            if "Accuracy_Hybrid_D1_Pct" in df_gop.columns:
                _sum_data["Hibrit Doğruluk (%)"] = pd.to_numeric(
                    df_gop["Accuracy_Hybrid_D1_Pct"], errors="coerce"
                )
                _sum_fmt["Hibrit Doğruluk (%)"] = lambda x: _fmt_opt(x, "%{:.1f}")
            if "MAE_Hybrid_D1_MWh" in df_gop.columns:
                _sum_data["Hibrit MAE (MWh)"] = pd.to_numeric(df_gop["MAE_Hybrid_D1_MWh"], errors="coerce")
                _sum_fmt["Hibrit MAE (MWh)"] = lambda x: _fmt_opt(x, "{:,.2f}")

        disp_sum = pd.DataFrame(_sum_data)
        st.dataframe(
            disp_sum.style.format(_sum_fmt),
            width="stretch",
            hide_index=True,
        )

        st.markdown("### 🕒 Saatlik Detay (00:00 – 23:00)")
        _gop_opts = [
            f"{str(r['target_date'])} · Çekim {str(r['run_date'])} {str(r['run_slot'])}"
            for _, r in df_gop.iterrows()
        ]
        sel_gop_label = st.selectbox(
            "📅 İncelenecek GÖP Günü:",
            options=_gop_opts,
            index=0,
            key=f"snap_d1_day_sel_{_safe_k}",
        )
        _sel_row = df_gop.iloc[_gop_opts.index(sel_gop_label)]
        sel_run_date = str(_sel_row["run_date"])
        sel_target_date = str(_sel_row["target_date"])

        if df_all is None or df_all.empty:
            st.caption("Saatlik 09:30 detayı henüz oluşmadı.")
        else:
            sub_run = df_all[
                (df_all["run_date"].astype(str) == sel_run_date)
                & (df_all["run_slot"].astype(str) == SNAPSHOT_SLOT_LABEL)
                & (df_all["target_date"].astype(str) == sel_target_date)
            ].copy()
            if sub_run.empty:
                st.info("Seçili GÖP günü için saatlik 09:30 kaydı bulunamadı.")
            else:
                if "target_hour" in sub_run.columns:
                    sub_run["_target_hour"] = pd.to_numeric(sub_run["target_hour"], errors="coerce")
                else:
                    sub_run["_target_hour"] = pd.to_datetime(sub_run["target_dt"], errors="coerce").dt.hour
                sub_run = sub_run.sort_values("_target_hour", ascending=True).reset_index(drop=True)

                _has_ges_run = is_hybrid and _is_hybrid_run(sub_run)
                _res_pred_sum = float(pd.to_numeric(sub_run["pred_v2_mwh"], errors="coerce").sum())
                _act_sum = pd.to_numeric(sub_run.get("Actual_MWh"), errors="coerce").sum(min_count=1)
                _diff_sum = pd.to_numeric(sub_run.get("Diff_RES_MWh"), errors="coerce").sum(min_count=1)
                _mae_val = pd.to_numeric(sub_run.get("Abs_Err_RES_MWh"), errors="coerce").mean()

                m1, m2, m3, m4 = st.columns(4)
                m1.metric("24s RES Tahmini", f"{_res_pred_sum:,.1f} MWh")
                m2.metric("24s Gerçekleşen", f"{float(_act_sum):,.1f} MWh" if pd.notna(_act_sum) else "⏳ Bekleniyor")
                m3.metric("Sapma", f"{float(_diff_sum):+,.1f} MWh" if pd.notna(_diff_sum) else "—")
                m4.metric("MAE", f"{float(_mae_val):,.2f} MWh" if pd.notna(_mae_val) else "—")

                _hr_base = {
                    "Saat": sub_run["_target_hour"].map(
                        lambda h: f"{int(h):02d}:00" if pd.notna(h) else "—"
                    ),
                    "RES Tahmini (MWh)": pd.to_numeric(sub_run["pred_v2_mwh"], errors="coerce"),
                    "Gerç. RES (MWh)": pd.to_numeric(sub_run.get("Actual_MWh"), errors="coerce"),
                    "Fark (MWh)": pd.to_numeric(sub_run.get("Diff_RES_MWh"), errors="coerce"),
                }
                _hr_fmt = {
                    "RES Tahmini (MWh)": lambda x: _fmt_opt(x, "{:.2f}"),
                    "Gerç. RES (MWh)": lambda x: _fmt_opt(x, "{:.2f}", "⏳ Bekleniyor"),
                    "Fark (MWh)": lambda x: _fmt_opt(x, "{:+.2f}"),
                }
                if _has_ges_run:
                    _hr_base["GES Tahmini (MWh)"] = pd.to_numeric(
                        sub_run.get("pred_ges_export_mwh"), errors="coerce"
                    )
                    _hr_base["GES Gerç. (MWh)"] = pd.to_numeric(
                        sub_run.get("EPIAS_Solar_MWh"), errors="coerce"
                    )
                    _hr_base["Hibrit Tahmin (MWh)"] = pd.to_numeric(
                        sub_run.get("pred_hybrid_mwh"), errors="coerce"
                    )
                    _hr_base["Hibrit Gerç. (MWh)"] = pd.to_numeric(
                        sub_run.get("EPIAS_Total_MWh"), errors="coerce"
                    )
                    _hr_base["Hibrit Fark (MWh)"] = pd.to_numeric(
                        sub_run.get("Diff_Hybrid_MWh"), errors="coerce"
                    )
                    _hr_fmt.update(
                        {
                            "GES Tahmini (MWh)": lambda x: _fmt_opt(x, "{:.2f}"),
                            "GES Gerç. (MWh)": lambda x: _fmt_opt(x, "{:.2f}", "—"),
                            "Hibrit Tahmin (MWh)": lambda x: _fmt_opt(x, "{:.2f}"),
                            "Hibrit Gerç. (MWh)": lambda x: _fmt_opt(x, "{:.2f}", "—"),
                            "Hibrit Fark (MWh)": lambda x: _fmt_opt(x, "{:+.2f}"),
                        }
                    )
                _yat_series = (
                    sub_run["Is_YAT"]
                    if "Is_YAT" in sub_run.columns
                    else sub_run.get("YAT_Saati", pd.Series(False, index=sub_run.index))
                )
                _hr_base["Tahmin Rüzgâr (m/s)"] = pd.to_numeric(
                    sub_run.get("wind_speed_100m"), errors="coerce"
                )
                _hr_base["Rüzgâr Yönü (°)"] = pd.to_numeric(
                    sub_run.get("wind_direction_100m"), errors="coerce"
                )
                _hr_base["Sıcaklık (°C)"] = pd.to_numeric(sub_run.get("temp_c"), errors="coerce")
                _hr_base["Gerç. Rüzgâr (m/s)"] = pd.to_numeric(
                    sub_run.get("Actual_Wind_ms"), errors="coerce"
                )
                _hr_base["YAT"] = _yat_series.map(
                    lambda v: "Evet" if (pd.notna(v) and bool(v)) else "Hayır"
                )
                _hr_fmt.update(
                    {
                        "Tahmin Rüzgâr (m/s)": lambda x: _fmt_opt(x, "{:.1f}"),
                        "Rüzgâr Yönü (°)": lambda x: _fmt_opt(x, "{:.0f}"),
                        "Sıcaklık (°C)": lambda x: _fmt_opt(x, "{:.1f}"),
                        "Gerç. Rüzgâr (m/s)": lambda x: _fmt_opt(x, "{:.1f}"),
                    }
                )
                disp_hr_d1 = pd.DataFrame(_hr_base)
                st.dataframe(
                    disp_hr_d1.style.format(_hr_fmt),
                    width="stretch",
                    hide_index=True,
                    height=560,
                )
                st.download_button(
                    label=f"📥 {sel_target_date} 09:30 GÖP (D+1) Saatlik Detayını İndir (CSV)",
                    data=disp_hr_d1.to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"GOP_D1_{_safe_k}_{sel_run_date}_0930_{sel_target_date}.csv",
                    mime="text/csv",
                    key=f"snap_d1_csv_{_safe_k}_{sel_run_date}_{sel_target_date}",
                )
                if is_hybrid and not _has_ges_run:
                    st.caption(
                        "ℹ️ Bu 09:30 koşusunda hibrit GES sütunları henüz arşivlenmemişti; "
                        "yeni 09:30 çekimlerinde RES + GES + Hibrit ayrı görünür."
                    )

    # ── ESKİ 4 SAATLİK ARŞİV (SALT-OKUNUR) ──
    with st.expander("📦 Eski 4 Saatlik Arşiv Kayıtları (00:00 – 20:00)", expanded=False):
        st.caption(
            "Eski 6 sabit slotlu (00:00–20:00) 4 saatlik arşiv kayıtları salt-okunur olarak korunur; "
            "günlük 09:30 GÖP (D+1) kayıtlarından ayrı hesaplanır ve yeni çekimlerle değiştirilmez."
        )
        df_score_legacy = (
            df_score[df_score["Koşu Saati"].astype(str).isin(_LEGACY_SLOTS)].copy()
            if df_score is not None and not df_score.empty
            else pd.DataFrame()
        )
        df_all_legacy = (
            df_all[df_all["run_slot"].astype(str).isin(_LEGACY_SLOTS)].copy()
            if df_all is not None and not df_all.empty
            else pd.DataFrame()
        )
        df_p24_legacy = (
            df_p24[df_p24["run_slot"].astype(str).isin(_LEGACY_SLOTS)].copy()
            if df_p24 is not None and not df_p24.empty
            else pd.DataFrame()
        )
        df_w24_legacy = (
            df_w24[df_w24["run_slot"].astype(str).isin(_LEGACY_SLOTS)].copy()
            if df_w24 is not None and not df_w24.empty
            else pd.DataFrame()
        )
        df_runs_legacy = (
            df_runs[df_runs["run_slot"].astype(str).isin(_LEGACY_SLOTS)].copy()
            if df_runs is not None and not df_runs.empty and "run_slot" in df_runs.columns
            else pd.DataFrame()
        )

        if df_score_legacy.empty and df_all_legacy.empty and df_p24_legacy.empty and df_w24_legacy.empty:
            st.caption("Eski 4 saatlik arşiv kaydı bulunmuyor.")

        st.markdown("##### 📊 6 Sabit Saat Dilimi Arşiv Başarı Karnesi (00:00 – 20:00)")
        if not df_score_legacy.empty:
            st.dataframe(
                df_score_legacy.style.format(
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

        sub_tab_hr, sub_tab_pt, sub_tab_win, sub_tab_runs = st.tabs(
            [
                "🕒 Koşu Bazlı 24 Saatlik Detay (Saat Saat)",
                "🎯 24 Saat Öncesi Birebir Kıyaslama (t vs t+24s)",
                "📦 24 Saatlik Pencere Özeti (Koşu Bazlı Toplam MWh)",
                "📋 Arşivlenen Koşu Geçmişi",
            ]
        )

        with sub_tab_hr:
            if df_all_legacy is None or df_all_legacy.empty:
                st.caption("Eski 4 saatlik saatlik koşu detayı bulunmuyor.")
            else:
                avail_dates = sorted(
                    df_all_legacy["run_date"].dropna().astype(str).unique().tolist(), reverse=True
                )
                f_c1, f_c2 = st.columns([1.2, 1.2])
                with f_c1:
                    sel_rdate = st.selectbox(
                        "📅 Tahmin Tarihi:",
                        options=avail_dates,
                        index=0,
                        key=f"snap_hr_date_{_safe_k}",
                    )
                avail_slots = sorted(
                    df_all_legacy.loc[
                        df_all_legacy["run_date"].astype(str) == sel_rdate, "run_slot"
                    ]
                    .dropna()
                    .astype(str)
                    .unique()
                    .tolist()
                )
                with f_c2:
                    sel_rslot = st.selectbox(
                        "🕙 Koşu Saati:",
                        options=avail_slots,
                        index=0,
                        key=f"snap_hr_slot_{_safe_k}",
                    )

                sub_run_l = df_all_legacy[
                    (df_all_legacy["run_date"].astype(str) == sel_rdate)
                    & (df_all_legacy["run_slot"].astype(str) == sel_rslot)
                ].sort_values("horizon_hours", ascending=True).copy()

                if sub_run_l.empty:
                    st.info("Seçili tarih ve koşu saati için saatlik kayıt bulunamadı.")
                else:
                    has_ges_run_l = is_hybrid and _is_hybrid_run(sub_run_l)
                    _w1_24 = sub_run_l[(sub_run_l["horizon_hours"] >= 1) & (sub_run_l["horizon_hours"] <= 24)]
                    _res_sum = float(pd.to_numeric(_w1_24["pred_v2_mwh"], errors="coerce").sum())
                    if is_hybrid:
                        _ges_exp_sum = (
                            float(pd.to_numeric(_w1_24["pred_ges_export_mwh"], errors="coerce").sum())
                            if has_ges_run_l
                            else None
                        )
                        _ges_pot_sum = (
                            float(pd.to_numeric(_w1_24["pred_ges_pot_mwh"], errors="coerce").sum())
                            if has_ges_run_l and "pred_ges_pot_mwh" in _w1_24.columns
                            else None
                        )
                        _hyb_sum = (
                            float(pd.to_numeric(_w1_24["pred_hybrid_mwh"], errors="coerce").sum())
                            if has_ges_run_l and "pred_hybrid_mwh" in _w1_24.columns
                            else None
                        )
                        m1, m2, m3, m4 = st.columns(4)
                        m1.metric("RES 24s Tahmin (+1..24s)", f"{_res_sum:,.1f} MWh")
                        m2.metric(
                            "GES 24s Verilebilir",
                            f"{_ges_exp_sum:,.1f} MWh" if _ges_exp_sum is not None else "—",
                        )
                        m3.metric(
                            "GES 24s Potansiyel",
                            f"{_ges_pot_sum:,.1f} MWh" if _ges_pot_sum is not None else "—",
                        )
                        m4.metric(
                            "Hibrit Toplam 24s",
                            f"{_hyb_sum:,.1f} MWh" if _hyb_sum is not None else "—",
                        )
                        if not has_ges_run_l:
                            st.caption(
                                "ℹ️ Bu eski koşuda hibrit GES sütunları henüz arşivlenmemişti; "
                                "yeni çekimlerde RES + GES ayrı görünür."
                            )
                    else:
                        st.caption(
                            f"📊 **{sel_rdate} {sel_rslot}** koşusu · 24 saatlik (+1..24s) toplam RES tahmini: "
                            f"**`{_res_sum:,.1f} MWh`**"
                        )

                    if is_hybrid:
                        disp_hr = pd.DataFrame(
                            {
                                "Ufuk (+sa)": sub_run_l["horizon_hours"].map(lambda h: f"+{int(h)}s"),
                                "Hedef Saat": sub_run_l["target_ts"],
                                "RES Tahmini (MWh)": pd.to_numeric(sub_run_l["pred_v2_mwh"], errors="coerce"),
                                "GES Verilebilir (MWh)": pd.to_numeric(
                                    sub_run_l.get("pred_ges_export_mwh"), errors="coerce"
                                )
                                if "pred_ges_export_mwh" in sub_run_l.columns
                                else pd.NA,
                                "GES Potansiyel (MWh)": pd.to_numeric(
                                    sub_run_l.get("pred_ges_pot_mwh"), errors="coerce"
                                )
                                if "pred_ges_pot_mwh" in sub_run_l.columns
                                else pd.NA,
                                "Hibrit Toplam (MWh)": pd.to_numeric(
                                    sub_run_l.get("pred_hybrid_mwh"), errors="coerce"
                                )
                                if "pred_hybrid_mwh" in sub_run_l.columns
                                else pd.NA,
                                "Gerç. RES (MWh)": pd.to_numeric(sub_run_l.get("Actual_MWh"), errors="coerce"),
                                "Gerç. GES (MWh)": pd.to_numeric(
                                    sub_run_l.get("EPIAS_Solar_MWh"), errors="coerce"
                                ),
                                "Gerç. Toplam (MWh)": pd.to_numeric(
                                    sub_run_l.get("EPIAS_Total_MWh"), errors="coerce"
                                ),
                                "RES Sapma (MWh)": pd.to_numeric(
                                    sub_run_l.get("Diff_RES_MWh"), errors="coerce"
                                ),
                                "Rüzgâr 100m (m/s)": pd.to_numeric(
                                    sub_run_l.get("wind_speed_100m"), errors="coerce"
                                ),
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
                                "Ufuk (+sa)": sub_run_l["horizon_hours"].map(lambda h: f"+{int(h)}s"),
                                "Hedef Saat": sub_run_l["target_ts"],
                                "RES Tahmini (MWh)": pd.to_numeric(sub_run_l["pred_v2_mwh"], errors="coerce"),
                                "Gerçekleşen (MWh)": pd.to_numeric(sub_run_l.get("Actual_MWh"), errors="coerce"),
                                "Sapma (MWh)": pd.to_numeric(sub_run_l.get("Diff_RES_MWh"), errors="coerce"),
                                "Rüzgâr 100m (m/s)": pd.to_numeric(
                                    sub_run_l.get("wind_speed_100m"), errors="coerce"
                                ),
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
            if df_p24_legacy.empty:
                st.caption("Eski 4 saatlik 24 saat öncesi hedef noktası kaydı bulunmuyor.")
            else:
                if is_hybrid:
                    disp_24 = pd.DataFrame(
                        {
                            "Tahmin Tarihi": df_p24_legacy["run_date"],
                            "Koşu Saati": df_p24_legacy["run_slot"],
                            "Hedef Saat (+24s)": df_p24_legacy["target_ts"],
                            "RES Tahmini (MWh)": pd.to_numeric(df_p24_legacy["pred_v2_mwh"], errors="coerce"),
                            "GES Verilebilir (MWh)": pd.to_numeric(
                                df_p24_legacy["pred_ges_export_mwh"], errors="coerce"
                            )
                            if "pred_ges_export_mwh" in df_p24_legacy.columns
                            else pd.NA,
                            "Hibrit Toplam (MWh)": pd.to_numeric(
                                df_p24_legacy["pred_hybrid_mwh"], errors="coerce"
                            )
                            if "pred_hybrid_mwh" in df_p24_legacy.columns
                            else pd.NA,
                            "Gerç. RES (MWh)": pd.to_numeric(df_p24_legacy["Actual_MWh"], errors="coerce"),
                            "Gerç. GES (MWh)": pd.to_numeric(
                                df_p24_legacy["EPIAS_Solar_MWh"], errors="coerce"
                            )
                            if "EPIAS_Solar_MWh" in df_p24_legacy.columns
                            else pd.NA,
                            "RES Sapma (MWh)": pd.to_numeric(df_p24_legacy["Diff_MWh"], errors="coerce"),
                            "RES Gerçekleşme (%)": pd.to_numeric(
                                df_p24_legacy["Realization_Pct"], errors="coerce"
                            ),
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
                    disp_24 = df_p24_legacy[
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
                                "Gerçekleşen SCADA (MWh)": lambda x: f"{x:.2f}"
                                if pd.notna(x)
                                else "⏳ Bekleniyor",
                                "Sapma (MWh)": lambda x: f"{x:+.2f}" if pd.notna(x) else "—",
                                "Gerçekleşme (%)": lambda x: f"%{x:.1f}" if pd.notna(x) else "—",
                            }
                        ),
                        width="stretch",
                        hide_index=True,
                    )

        with sub_tab_win:
            if df_w24_legacy.empty:
                st.caption("Eski 4 saatlik 24 saatlik pencere özeti bulunmuyor.")
            else:
                if is_hybrid and "Pred_24h_GES_Exp_MWh" in df_w24_legacy.columns:
                    disp_w = pd.DataFrame(
                        {
                            "Koşu Tarihi": df_w24_legacy["run_date"],
                            "Koşu Saati": df_w24_legacy["run_slot"],
                            "Eşleşen Saat": df_w24_legacy["Matched_Hours"],
                            "RES 24s Tahmin (MWh)": pd.to_numeric(
                                df_w24_legacy["Pred_24h_RES_All_MWh"], errors="coerce"
                            ),
                            "GES 24s Verilebilir (MWh)": pd.to_numeric(
                                df_w24_legacy["Pred_24h_GES_Exp_MWh"], errors="coerce"
                            ),
                            "Hibrit 24s Toplam (MWh)": pd.to_numeric(
                                df_w24_legacy["Pred_24h_Hybrid_MWh"], errors="coerce"
                            ),
                            "Gerç. RES 24s (MWh)": pd.to_numeric(
                                df_w24_legacy["Actual_24h_MWh"], errors="coerce"
                            ),
                            "Gerç. GES 24s (MWh)": pd.to_numeric(
                                df_w24_legacy["Actual_24h_GES_MWh"], errors="coerce"
                            ),
                            "RES Doğruluk (%)": pd.to_numeric(
                                df_w24_legacy["Accuracy_24h_Pct"], errors="coerce"
                            ),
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
                    disp_w = df_w24_legacy[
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
                                "24s Gerçek Toplam (MWh)": lambda x: f"{x:,.1f}"
                                if pd.notna(x)
                                else "⏳ Veri Bekleniyor",
                                "Fark (MWh)": lambda x: f"{x:+,.1f}" if pd.notna(x) else "—",
                                "24s Doğruluk (%)": lambda x: f"%{x:.1f}" if pd.notna(x) else "—",
                            }
                        ),
                        width="stretch",
                        hide_index=True,
                    )

        with sub_tab_runs:
            if df_runs_legacy.empty:
                st.caption("Eski 4 saatlik koşu geçmişi bulunamadı.")
            else:
                st.dataframe(df_runs_legacy, width="stretch", hide_index=True)
