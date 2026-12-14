"""
Santral İşletme & Operasyon — 9. Trafo Termal İzleme (Faz 2A)
13 Güç Trafosu × 9 Termal Kamera Ölçüm Noktası (15 dk çözünürlük, Parquet önbellekli).
"""
from __future__ import annotations

import os
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from theme import inject_corporate_css, render_page_header, render_section_header, render_metric_card
from repositories import master_asset_repo as asset_repo
from repositories import thermal_repo as repo
from services import thermal_service as svc
from services.master_asset_service import ensure_master_assets_seeded
from views.components.thermal.integrated_panel import render_integrated_thermal_tab
from audit_logger import log_activity


def render():
    inject_corporate_css()
    render_page_header(
        "Trafo Termal İzleme",
        "Güç trafoları termal kamera analizleri — 9 nokta (Bushing A/B/C, Radyatör 1/2, Üst/Alt Gövde, Tank, Bağlantı) faz dengesizliği ve sensör sağlığı",
        "🌡️",
    )

    ensure_master_assets_seeded()
    user = st.session_state.get("user", {}) or {}
    username = user.get("username", "sistem")

    from theme import render_horizontal_tabs as _thm_htabs
    _thm_tab_labels = [
        "🌡️ Filo Termal Sağlık Matrisi",
        "📈 Trafo Detay & Faz Farkı",
        "⚡ Üretim & Ortam Entegre Analizi",
        "🩺 Veri Kalitesi & Sensör Sağlığı",
        "📥 Termal CSV İçe Aktar / Yenile",
    ]
    _active_thm_tab = _thm_htabs(_thm_tab_labels, key="thermal_active_tab")
    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    has_data = repo.has_thermal_data()
    df_daily = svc.load_daily_cached() if has_data else pd.DataFrame()
    from utils.role_manager import has_all_plants_access as _t_haa, filter_df_by_authorized_plants as _t_fdf
    can_see_all = bool(_t_haa())
    allowed_tkeys = None
    if not can_see_all:
        _tdf_auth = _t_fdf(asset_repo.list_transformers(), "plant_id")
        allowed_tkeys = set(_tdf_auth["thermal_plant_key"].dropna().astype(str).tolist()) if (not _tdf_auth.empty and "thermal_plant_key" in _tdf_auth.columns) else set()
        if not df_daily.empty and "thermal_key" in df_daily.columns:
            df_daily = df_daily[df_daily["thermal_key"].astype(str).isin(allowed_tkeys)]

    # ==================================================================
    # TAB 5: VERİ YÜKLEME / YENİLEME (İlk açılışta veri yoksa yönlendirir)
    # ==================================================================
    if _active_thm_tab == _thm_tab_labels[4]:
        if not can_see_all:
            st.warning("⛔ Termal CSV içe aktarma yalnızca tüm sahaları görme yetkisi olan kullanıcılara açıktır. Bu dosya tüm filonun ortak parquet'ini günceller.")
            st.info("ℹ️ Kendi sahanıza ait termal görüntüleme sekmelerini kullanmaya devam edebilirsiniz.")
        else:
            render_section_header("📥 Termal Kamera CSV İçe Aktarım (Parquet Dönüştürücü)")
            st.caption("129 MB ham CSV bir kez yüksek sıkıştırmalı `thermal_15min.parquet` + `thermal_daily.parquet` formatına dönüştürülür; sonraki tüm açılışlar <100 ms sürer.")

            src_path = st.text_input("Sunucu / Yerel CSV Dosya Yolu", value=repo.DEFAULT_SOURCE_CSV, key="thm_csv_path")
            c_in1, c_in2 = st.columns([1.2, 1.8])
            with c_in1:
                if st.button("🚀 Belirtilen Yoldan İçe Aktar", type="primary", width="stretch", key="thm_ingest_path_btn"):
                    if not os.path.exists(src_path):
                        st.error(f"Dosya bulunamadı: `{src_path}`")
                    else:
                        with st.spinner("Termal CSV okunuyor ve Parquet özetleri oluşturuluyor..."):
                            stats = svc.ingest_thermal_csv(src_path)
                        log_activity("İşletme & Operasyon", "Trafo Termal İzleme", "CSV Aktarım", "📥 Termal CSV Aktarımı", f"{stats['rows_15m']} satır, {stats['transformers']} trafo")
                        st.success(f"✅ Aktarım tamamlandı: **{stats['rows_15m']:,}** 15 dk kayıt, **{stats['transformers']}** trafo, **%{stats['ok_pct']}** geçerli veri.")
                        st.rerun()
            with c_in2:
                up_csv = st.file_uploader("Veya Yeni Termal Ölçüm CSV Yükle (.csv)", type=["csv"], key="thm_up_csv")
                if up_csv is not None:
                    if st.button("💾 Yüklenen CSV'yi İşle", width="stretch", key="thm_ingest_up_btn"):
                        with st.spinner("Yüklenen CSV işleniyor..."):
                            stats = svc.ingest_thermal_csv(up_csv.getvalue())
                        log_activity("İşletme & Operasyon", "Trafo Termal İzleme", "CSV Yükleme", "📥 Termal CSV Yükleme", f"{stats['rows_15m']} satır")
                        st.success(f"✅ {stats['rows_15m']:,} satır işlendi.")
                        st.rerun()
        return

    if not has_data or df_daily.empty:
        st.info("ℹ️ Henüz işlenmiş termal veri yok. Yukarıdaki **📥 Termal CSV İçe Aktar / Yenile** sekmesinden tek tıkla veriyi içeri alabilirsiniz.")
        return

    min_d = str(df_daily["tarih"].min())
    max_d = str(df_daily["tarih"].max())
    default_start = "2026-08-01" if ("2026-08-01" >= min_d and "2026-08-01" <= max_d) else min_d

    # ==================================================================
    # TAB 1: FİLO TERMAL SAĞLIK MATRİSİ
    # ==================================================================
    if _active_thm_tab == _thm_tab_labels[0]:
        f1, f2 = st.columns(2)
        with f1:
            d_start = st.date_input(
                "Başlangıç Tarihi",
                value=pd.to_datetime(default_start).date(),
                min_value=pd.to_datetime(min_d).date(),
                max_value=pd.to_datetime(max_d).date(),
                key="thm_flt_start",
            )
        with f2:
            d_end = st.date_input(
                "Bitiş Tarihi",
                value=pd.to_datetime(max_d).date(),
                min_value=pd.to_datetime(min_d).date(),
                max_value=pd.to_datetime(max_d).date(),
                key="thm_flt_end",
            )
        st.caption("💡 *01.08.2026 sonrası tüm sahalarda kamera kalibrasyon/devreye alma sonrası temiz dönemi temsil eder; isterseniz Nisan 2026'ya kadar geriye çekebilirsiniz.*")

        df_sum, piv_p95 = svc.get_fleet_matrix_cached(d_start.isoformat(), d_end.isoformat())
        if not can_see_all and allowed_tkeys is not None:
            _sum_key_col = "Termal Anahtar" if "Termal Anahtar" in df_sum.columns else ("thermal_key" if "thermal_key" in df_sum.columns else None)
            if _sum_key_col and not df_sum.empty:
                df_sum = df_sum[df_sum[_sum_key_col].astype(str).isin(allowed_tkeys)]
            if not piv_p95.empty:
                _keep_idx = [ix for ix in piv_p95.index if str(ix) in allowed_tkeys]
                piv_p95 = piv_p95.loc[_keep_idx] if _keep_idx else piv_p95.iloc[0:0]
        if df_sum.empty:
            st.warning("Seçili tarih aralığında veri bulunamadı.")
        else:
            c1, c2, c3, c4 = st.columns(4)
            with c1:
                render_metric_card("İzlenen Trafo", f"{len(df_sum)}", "termal kanallı ünite", "blue")
            with c2:
                avg_ok = round(float(df_sum["Geçerli Veri (%)"].mean()), 1)
                render_metric_card("Ort. Geçerli Veri", f"%{avg_ok}", "sensör sağlığı", "green" if avg_ok >= 85 else "orange")
            with c3:
                watch_cnt = int((df_sum["Durum"].str.contains("İzle")).sum())
                render_metric_card("Bushing Faz Uyarısı", f"{watch_cnt}", "P95 fark >= 6°C", "orange" if watch_cnt > 0 else "green")
            with c4:
                low_cnt = int((df_sum["Durum"].str.contains("Düşük")).sum())
                render_metric_card("Düşük Kalite / Arızalı ROI", f"{low_cnt}", "geçerli veri < %50", "red" if low_cnt > 0 else "green")

            render_section_header("📋 Trafo Özeti & Master Etiket Eşleşmesi")
            st.dataframe(df_sum, width="stretch", hide_index=True)

            if not piv_p95.empty:
                render_section_header("🔥 13 Trafo × 9 Ölçüm Noktası — Dönem Maksimum P95 Sıcaklık Isı Haritası (°C)")
                st.caption("ℹ️ Değerler **ortalama değildir**; seçili tarih aralığında görülen **en yüksek günlük P95** (anlık sensör sıçramalarından arındırılmış %95'lik tepe) sıcaklık değerleridir. Hücre üzerine geldiğinizde maksimum sıcaklığın **tarih ve saati** görünür.")
                piv_ts, piv_max = svc.get_fleet_peak_timestamps_cached(d_start.isoformat(), d_end.isoformat())
                piv_ts_al = piv_ts.reindex(index=piv_p95.index, columns=piv_p95.columns).fillna("—") if not piv_ts.empty else pd.DataFrame("—", index=piv_p95.index, columns=piv_p95.columns)
                piv_max_al = piv_max.reindex(index=piv_p95.index, columns=piv_p95.columns).fillna("—") if not piv_max.empty else pd.DataFrame("—", index=piv_p95.index, columns=piv_p95.columns)
                custom_hm = np.dstack([piv_ts_al.to_numpy(dtype=object), piv_max_al.to_numpy(dtype=object)])

                fig_hm = px.imshow(
                    piv_p95,
                    text_auto=".1f",
                    aspect="auto",
                    color_continuous_scale="YlOrRd",
                    labels=dict(x="Ölçüm Noktası", y="Trafo", color="Maks. P95 (°C)"),
                )
                fig_hm.update_traces(
                    customdata=custom_hm,
                    hovertemplate=(
                        "<b>📅 Maks. Tarih & Saat: %{customdata[0]}</b><br>"
                        "Trafo: <b>%{y}</b><br>"
                        "Ölçüm Noktası: <b>%{x}</b><br>"
                        "Maks. P95: <b>%{z:.1f} °C</b><br>"
                        "Anlık Maks.: <b>%{customdata[1]}</b><extra></extra>"
                    ),
                )
                fig_hm.update_layout(height=430, margin=dict(l=20, r=20, t=30, b=20))
                st.plotly_chart(fig_hm, width="stretch")

    # ==================================================================
    # TAB 2: TRAFO DETAY & FAZ DENGESİZLİĞİ
    # ==================================================================
    elif _active_thm_tab == _thm_tab_labels[1]:
        keys = sorted(df_daily["thermal_key"].astype(str).unique().tolist())
        dc1, dc2, dc3 = st.columns([1.4, 1.0, 1.0])
        with dc1:
            sel_tk = st.selectbox("Trafo Seçin", keys, key="thm_det_tk")
        if not can_see_all and allowed_tkeys is not None and str(sel_tk) not in {str(x) for x in allowed_tkeys}:
            st.error("⛔ Bu trafo için görüntüleme yetkiniz yok.")
            st.stop()
        with dc2:
            dt_s = st.date_input("Başlangıç", value=pd.to_datetime(default_start).date(), min_value=pd.to_datetime(min_d).date(), max_value=pd.to_datetime(max_d).date(), key="thm_det_s")
        with dc3:
            dt_e = st.date_input("Bitiş", value=pd.to_datetime(max_d).date(), min_value=pd.to_datetime(min_d).date(), max_value=pd.to_datetime(max_d).date(), key="thm_det_e")

        # Master DB'den trafo kimlik kartı
        df_tr_m = _t_fdf(asset_repo.list_transformers(), "plant_id")
        m_row = df_tr_m[df_tr_m["thermal_plant_key"].astype(str) == sel_tk] if not df_tr_m.empty else pd.DataFrame()
        if not m_row.empty:
            mr = m_row.iloc[0]
            st.info(
                f"⚡ **{mr['plant_id']} — {mr['name']}** | Marka: **{mr.get('brand') or '-'}** | "
                f"Seri No: **{mr.get('serial_no') or '-'}** | Anma Gücü: **{mr.get('rated_mva') or '-'} MVA** | Gerilim: **{mr.get('voltage_kv') or '-'}**"
            )

        series_df, spread_df, qual_df = svc.get_transformer_detail_series(sel_tk, dt_s.isoformat(), dt_e.isoformat())
        if series_df.empty:
            st.warning("Bu trafo ve tarih aralığı için geçerli (`OK`) ölçüm bulunamadı.")
        else:
            render_section_header("📈 9 Ölçüm Noktası Sıcaklık Trendi (Alt-Örneklenmiş ≤ 1.800 nokta/kanal)")
            fig_ln = px.line(
                series_df,
                x="ts",
                y="sicaklik_c",
                color="nokta",
                labels={"ts": "Zaman", "sicaklik_c": "Sıcaklık (°C)", "nokta": "Nokta"},
            )
            fig_ln.update_layout(height=420, margin=dict(l=20, r=20, t=30, b=20), legend=dict(orientation="h", y=-0.2))
            st.plotly_chart(fig_ln, width="stretch")

            if not spread_df.empty and "bushing_spread_c" in spread_df.columns:
                render_section_header("⚖️ Bushing A/B/C Faz Farkı (Max − Min °C) & Radyatör Farkı")
                fig_sp = go.Figure()
                fig_sp.add_trace(go.Scatter(x=spread_df["ts"], y=spread_df["bushing_spread_c"], name="Bushing Faz Farkı (°C)", line=dict(color="#dc2626", width=2)))
                if "rad_diff_c" in spread_df.columns:
                    fig_sp.add_trace(go.Scatter(x=spread_df["ts"], y=spread_df["rad_diff_c"], name="|Radyatör 1 - 2| (°C)", line=dict(color="#2563eb", width=1.6)))
                fig_sp.add_hline(y=5.0, line_dash="dash", line_color="#f59e0b", annotation_text="5°C İzle")
                fig_sp.add_hline(y=15.0, line_dash="dot", line_color="#dc2626", annotation_text="15°C Acil")
                fig_sp.update_layout(height=340, margin=dict(l=20, r=20, t=30, b=20))
                st.plotly_chart(fig_sp, width="stretch")

    # ==================================================================
    # TAB 3: ÜRETİM & ORTAM SICAKLIĞI ENTEGRE ANALİZİ
    # ==================================================================
    elif _active_thm_tab == _thm_tab_labels[2]:
        render_integrated_thermal_tab(df_daily, min_d, max_d, default_start)

    # ==================================================================
    # TAB 4: VERİ KALİTESİ & SENSÖR SAĞLIĞI
    # ==================================================================
    elif _active_thm_tab == _thm_tab_labels[3]:
        render_section_header("🩺 Sensör & Kamera Kanal Kalite Dağılımı (01.08.2026 Sonrası Sağlıklı Dönem)")
        df_q_src = df_daily[df_daily["tarih"] >= default_start] if default_start else df_daily
        q_grp = df_q_src.groupby("thermal_key", observed=True).agg(
            toplam=("toplam_kayit", "sum"),
            gecerli=("gecerli_kayit", "sum"),
        ).reset_index()
        q_grp["Geçerli (%)"] = (q_grp["gecerli"] / q_grp["toplam"] * 100.0).round(1)
        q_grp["Geçersiz / Eksik (%)"] = (100.0 - q_grp["Geçerli (%)"]).round(1)
        q_grp.columns = ["Trafo (Termal Anahtar)", "Toplam Kayıt", "Geçerli Kayıt (OK)", "Geçerli (%)", "Geçersiz / Eksik (%)"]
        st.dataframe(q_grp.sort_values("Geçerli (%)"), width="stretch", hide_index=True)

        _q_keys = sorted(df_daily["thermal_key"].astype(str).unique().tolist())
        if _q_keys:
            _q_tk = st.selectbox("Kanal Bazlı Kalite Bayrakları — Trafo Seçin", _q_keys, key="thm_qual_tk")
            _, _, _q_df = svc.get_transformer_detail_series(_q_tk, default_start, max_d)
            if not _q_df.empty:
                st.markdown(f"**Seçili Trafo (`{_q_tk}`) Kanal Bazlı Kalite Bayrakları:**")
                st.dataframe(_q_df, width="stretch", hide_index=True)


if __name__ == "__main__":
    render()
