"""
DGA Faz 2 — Portföy Ön Sağlık Matrisi (CIGRE TB 761 Şeffaf Kapsam),
Gaz Üretim Hızı (Δppm/ay & Δppm/yıl) ve Koşullu %RS (Bağıl Nem Doygunluğu).
"""
from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from calculators.transformer_health import (
    build_portfolio_health_matrix,
    compute_gas_rates_for_transformer,
    compute_moisture_rs_pct,
)
from repositories import master_asset_repo as asset_repo
from repositories import thermal_repo
from services import thermal_service
from theme import render_metric_card, render_section_header


def render_health_and_rates_tab(df_samples: pd.DataFrame) -> None:
    from utils.role_manager import filter_df_by_authorized_plants as _f_hd
    df_master_tr = _f_hd(asset_repo.list_transformers(), "plant_id")
    if df_samples is not None and not df_samples.empty and "plant" in getattr(df_samples, "columns", []):
        df_samples = _f_hd(df_samples, "plant")
    df_thermal_sum = pd.DataFrame()
    if thermal_repo.has_thermal_data():
        df_daily = thermal_service.load_daily_cached()
        if not df_daily.empty:
            max_d = str(df_daily["tarih"].max())
            min_d = str(df_daily["tarih"].min())
            start_d = "2026-08-01" if ("2026-08-01" >= min_d and "2026-08-01" <= max_d) else min_d
            df_thermal_sum, _ = thermal_service.get_fleet_matrix_cached(start_d, max_d)

    df_hi = build_portfolio_health_matrix(df_master_tr, df_samples, df_thermal_sum)

    if df_hi.empty:
        st.warning("Henüz kayıtlı güç trafosu bulunamadı.")
        return

    valid_hi = df_hi["Ön Sağlık Endeksi"].dropna()
    avg_hi = round(float(valid_hi.mean()), 1) if not valid_hi.empty else None
    trend_ready = int((df_hi["DGA Numune"] >= 2).sum())
    risky_cnt = int(df_hi["Durum"].str.contains("Riskli|Kritik").sum())
    avg_cov = round(float(df_hi["Veri Kapsamı (%)"].mean()), 0)

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        render_metric_card("Portföy Ort. Ön Sağlık", f"{avg_hi if avg_hi is not None else '—'} / 100", f"Ort. veri kapsamı %{int(avg_cov)}", "blue")
    with c2:
        render_metric_card("Trend Hazır (≥2 Numune)", f"{trend_ready} / {len(df_hi)}", "Δppm/ay hesaplanabilir", "green")
    with c3:
        render_metric_card("Riskli / Kritik Trafo", f"{risky_cnt}", "Ön Sağlık < 70", "red" if risky_cnt > 0 else "green")
    with c4:
        render_metric_card("Termal + DGA Kapsamı", f"{int((df_hi['Veri Kapsamı (%)'] >= 70).sum())} / {len(df_hi)}", "DGA+Yağ+Termal tam", "purple")

    st.info(
        "ℹ️ **Mühendislik Şeffaflık Notu:** Bu matris eksik verileri `0` veya `100` kabul ederek skor şişirmez. "
        "Her trafonun Ön Sağlık Endeksi yalnızca gerçekten ölçülmüş bileşenlerin ağırlıkları üzerinden hesaplanır; "
        "`Bushing Tan δ (%15)` ve `OLTC/Mekanik (%15)` testleri girilmediği için maksimum kapsam şu an **%70** olarak gösterilir."
    )

    render_section_header("🩺 14 Güç Trafosu — Birleşik Ön Sağlık Matrisi (DGA + Yağ Kalitesi + Termal)")
    st.dataframe(df_hi, width="stretch", hide_index=True)

    st.markdown("<div style='margin-top: 16px;'></div>", unsafe_allow_html=True)
    render_section_header("📈 Trafo Bazlı Gaz Üretim Hızı (Δppm/ay & Δppm/yıl) ve Koşullu %RS")

    tr_labels = [f"{r['Santral']} — {r['Trafo']} ({r['DGA Numune']} numune)" for _, r in df_hi.iterrows()]
    sel_idx = st.selectbox("İncelenecek Trafo:", range(len(tr_labels)), format_func=lambda i: tr_labels[i], key="dga_hi_tr_sel")
    sel_row = df_hi.iloc[sel_idx]
    sel_plant = str(sel_row["Santral"])
    sel_tr = str(sel_row["Trafo"])

    sub_s = df_samples[
        (df_samples["plant"].astype(str) == sel_plant)
        & (df_samples["trafo_name"].astype(str) == sel_tr)
    ].copy() if not df_samples.empty else pd.DataFrame()

    rate_info = compute_gas_rates_for_transformer(sub_s)
    col_r1, col_r2 = st.columns([2.2, 1.0])

    with col_r1:
        if not rate_info["available"]:
            st.warning(f"⚠️ **{sel_plant} — {sel_tr}:** {rate_info['reason']}.")
        else:
            st.success(
                f"📅 **Karşılaştırılan Numuneler:** `{rate_info['prev_date']}` → `{rate_info['curr_date']}` "
                f"(**{rate_info['dt_days']} gün**) | Genel Hız Durumu: **{rate_info['overall_flag']}**"
            )
            df_rates = pd.DataFrame(rate_info["rates"])
            st.dataframe(df_rates, width="stretch", hide_index=True)

            fig_r = px.bar(
                df_rates,
                x="Gaz",
                y="Δppm / Ay",
                color="Durum",
                title=f"{sel_plant} — {sel_tr} Aylık Gaz Değişim Hızı (Δppm/ay)",
                color_discrete_map={
                    "🟢 Stabil": "#16a34a",
                    "🟢 Azalma": "#0ea5e9",
                    "🟠 Artış İzle": "#f59e0b",
                    "🔴 Hızlı Artış": "#dc2626",
                },
            )
            fig_r.update_layout(height=300, margin=dict(l=20, r=20, t=40, b=20))
            st.plotly_chart(fig_r, width="stretch")

    with col_r2:
        st.markdown("#### 💧 Koşullu Bağıl Nem (%RS)")
        if sub_s.empty:
            st.info("Bu trafo için DGA/Yağ numunesi bulunmuyor.")
        else:
            sub_s["_dt"] = pd.to_datetime(sub_s["sample_date"], errors="coerce")
            last_s = sub_s.sort_values("_dt").iloc[-1]
            h2o = float(pd.to_numeric(last_s.get("h2o"), errors="coerce") or 0.0)
            temp_c = float(pd.to_numeric(last_s.get("temp_c"), errors="coerce") or 0.0)
            rs = compute_moisture_rs_pct(h2o, temp_c)
            st.metric("Son Su / Nem (ppm)", f"{h2o:.1f} ppm" if h2o > 0 else "—")
            st.metric("Numune Yağ Sıcaklığı (°C)", f"{temp_c:.1f} °C" if temp_c > 0 else "Girilmedi")
            if rs is None:
                st.warning("⚠️ Numune sıcaklığı (`temp_c`) laboratuvar raporunda boş olduğu için `%RS` hesaplanmadı (sıcaklık varsayımı yapılmaz).")
            else:
                st.metric("Bağıl Nem Doygunluğu (%RS)", f"%{rs}")
                if rs >= 30.0:
                    st.error("🔴 %RS ≥ %30: Yüksek nem doygunluğu (serbest su riski).")
                elif rs >= 20.0:
                    st.warning("🟠 %RS %20–30: İzleme önerilir.")
                else:
                    st.success("🟢 %RS < %20: Yağ nemi normal aralıkta.")
