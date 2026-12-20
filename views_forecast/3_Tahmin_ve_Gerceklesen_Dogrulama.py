import os
import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import logging
from config.plant_registry import get_default_plant_id
from loaders.column_resolver import resolve_scada_columns
logger = logging.getLogger(__name__)

try:
    from config.data_paths import oku_ortak as _dp_ortak
    LOGS_FILE = str(_dp_ortak("forecast_logs.parquet"))
except Exception:
    LOGS_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "forecast_logs.parquet")

def render(**kwargs):
    _fh1, _fh2 = st.columns([7, 3])
    with _fh1:
        st.markdown("<h2 class='custom-header'>🎯 Tahmin Arşivi & Doğrulama (Forecast vs Actual)</h2>", unsafe_allow_html=True)
    with _fh2:
        from navigation.sidebar import render_header_plant_selector as _hdr_sel_f3
        _hdr_sel_f3()
    st.markdown("Open-Meteo'nun tüm irtifa tahminleri (10m, 80m, 100m, 120m, 180m) ile santraldeki **gerçekleşen SCADA verileri** karşılaştırılarak hangi irtifanın sahaya daha yakın olduğu analiz edilir.")
    
    plant_id = st.session_state.get('selected_plant') or get_default_plant_id()
    if plant_id == "Tümü":
        st.warning("Lütfen analiz için spesifik bir santral seçiniz.")
        return

    from theme import render_horizontal_tabs
    from services.solar_forecast_service import is_saros_plant

    val_tabs = [
        "📅 Günlük 09:30 GÖP (D+1) Tahmin vs. Gerçekleşen",
    ]
    if is_saros_plant(plant_id):
        val_tabs.append("☀️ Hibrit (RES + GES) Doğrulama & GES Kalibrasyonu")
    val_tabs.append("📈 Sürekli Log Doğrulama (İrtifa & Saatlik)")

    if st.session_state.get("fc_val_active_tab") not in val_tabs:
        st.session_state["fc_val_active_tab"] = val_tabs[0]
    active_val_tab = render_horizontal_tabs(val_tabs, key="fc_val_active_tab")
    if active_val_tab == "📅 Günlük 09:30 GÖP (D+1) Tahmin vs. Gerçekleşen":
        from views_forecast.components.tab_snapshot_verification import render_6slot_snapshot_verification_tab
        render_6slot_snapshot_verification_tab(plant_id=plant_id)
        return
    if active_val_tab == "☀️ Hibrit (RES + GES) Doğrulama & GES Kalibrasyonu":
        from views_forecast.components.tab_hybrid_verification import render_hybrid_verification_tab
        render_hybrid_verification_tab(plant_id=plant_id)
        return
        
    if not os.path.exists(LOGS_FILE):
        st.info("ℹ️ Henüz kaydedilmiş bir tahmin geçmişi bulunmuyor. Sistem '1. Türbin Mikro-Üretim Tahmini' sayfasına her girişinizde tüm irtifaları otomatik olarak arşivlemektedir.")
        return
        
    try:
        from loaders.parquet_loader import load_parquet_cached
        df_logs = load_parquet_cached(LOGS_FILE, copy=False)
    except Exception as e:
        st.error(f"Tahmin logları okunamadı: {e}")
        return

    if df_logs is None or getattr(df_logs, "empty", True):
        st.info("ℹ️ Henüz kaydedilmiş bir tahmin geçmişi bulunmuyor. Sistem '1. Türbin Mikro-Üretim Tahmini' sayfasına her girişinizde tüm irtifaları otomatik olarak arşivlemektedir.")
        return
    if "Plant" not in getattr(df_logs, "columns", []):
        st.info("ℹ️ Tahmin arşivinde 'Plant' kolonu bulunmuyor; santral bazlı doğrulama yapılamıyor.")
        return

    df_logs = df_logs[df_logs["Plant"] == plant_id]
    if df_logs.empty:
        st.info(f"ℹ️ '{plant_id}' santrali için henüz arşivlenmiş tahmin verisi bulunmamaktadır.")
        return
        
    # Plant total logs
    df_plant_logs = df_logs[df_logs["Turbine"] == "SANTRAL_TOPLAM"].copy()
    if df_plant_logs.empty:
        agg_dict = {
            "Forecast_Wind_10m": "mean",
            "Forecast_Wind_80m": "mean",
            "Forecast_Wind_100m": "mean",
            "Forecast_Wind_120m": "mean",
            "Forecast_Wind_180m": "mean",
            "Predicted_Power_kW": "sum"
        }
        avail_agg = {k: v for k, v in agg_dict.items() if k in df_logs.columns}
        df_plant_logs = df_logs.groupby(["Run_Time", "Target_Time", "Horizon_Hours"]).agg(avail_agg).reset_index()
        
    df_plant_logs["Target_Time"] = pd.to_datetime(df_plant_logs["Target_Time"])
    df_plant_logs["Run_Time"] = pd.to_datetime(df_plant_logs["Run_Time"])
    if "Predicted_Power_kW" in df_plant_logs.columns:
        df_plant_logs["Predicted_Power_MWh"] = df_plant_logs["Predicted_Power_kW"] / 1000.0

    # Doğrulama Modu ve Tekil Zaman Serisi Seçimi
    c_m1, c_m2 = st.columns([2.5, 2.5])
    with c_m1:
        view_mode = st.radio(
            "Doğrulama Görünümü:",
            ["🎯 En Güncel Tahmin (Saat Başına Tekil - Tavsiye Edilen)", "📅 Belirli Bir Tahmin Koşusu (Run Time)"],
            horizontal=True,
            key="fc_eval_view_mode_radio"
        )
    unique_runs = sorted(df_plant_logs["Run_Time"].dropna().unique(), reverse=True)
    if "Belirli Bir" in view_mode and len(unique_runs) > 0:
        with c_m2:
            sel_run = st.selectbox(
                "İncelenecek Tahmin Koşusu (Run Tarihi):",
                unique_runs,
                format_func=lambda x: str(pd.to_datetime(x).strftime("%d.%m.%Y %H:%M")),
                key="fc_eval_run_sel"
            )
            df_eval_logs = df_plant_logs[df_plant_logs["Run_Time"] == sel_run].copy()
    else:
        # En güncel tahmin: her saat (Target_Time) için en son yapılmış tahmin kaydını al
        df_eval_logs = df_plant_logs.sort_values("Run_Time").groupby("Target_Time").last().reset_index()

    # Load actual SCADA data (hafıza korumalı: yalnızca tahmin tarih aralığı ve 3 sütun oku)
    df_scada = st.session_state.get("df_scada")
    if df_scada is None or df_scada.empty:
        from config.data_paths import oku_scada as _dp_oku_scada3
        scada_path = str(_dp_oku_scada3(plant_id))
        if os.path.exists(scada_path):
            try:
                import pyarrow.parquet as pq
                scada_file = pq.ParquetFile(scada_path)
                schema_names = scada_file.schema.names
                schema = resolve_scada_columns(schema_names, plant_id=plant_id)
                tc = schema.time_col or schema_names[0]
                pc = schema.power_col
                wc = schema.wind_col
                read_cols = [tc]
                if pc and pc not in read_cols:
                    read_cols.append(pc)
                if wc and wc not in read_cols:
                    read_cols.append(wc)
                if "Gap_Filled" in schema_names and "Gap_Filled" not in read_cols:
                    read_cols.append("Gap_Filled")

                # Yalnızca doğrulanan tahminlerin tarih aralığını yükle (RAM tasarrufu)
                filters = None
                if not df_eval_logs.empty and "Target_Time" in df_eval_logs.columns:
                    min_dt = pd.to_datetime(df_eval_logs["Target_Time"].min()) - pd.Timedelta(hours=2)
                    max_dt = pd.to_datetime(df_eval_logs["Target_Time"].max()) + pd.Timedelta(hours=2)
                    filters = [(tc, '>=', min_dt), (tc, '<=', max_dt)]

                table = pq.read_table(scada_path, columns=read_cols, filters=filters)
                df_scada = table.to_pandas()
                del table
            except Exception as e:
                logger.debug("SCADA ince projeksiyon okunamadı: %s", e)

    has_scada_comparison = False
    df_merged = pd.DataFrame()

    if df_scada is not None and not df_scada.empty:
        df_schema = resolve_scada_columns(list(df_scada.columns), plant_id=plant_id)
        time_col = df_schema.time_col or df_scada.columns[0]
        p_col = df_schema.power_col
        w_col = df_schema.wind_col

        if p_col:
            df_src = df_scada
            if "Gap_Filled" in df_src.columns:
                df_src = df_src.loc[~df_src["Gap_Filled"].fillna(False).astype(bool)]
            needed_scada_cols = [time_col, p_col] + ([w_col] if w_col else [])
            df_scada_hourly = df_src[needed_scada_cols].copy()
            df_scada_hourly["Hourly_Time"] = pd.to_datetime(df_scada_hourly[time_col], errors="coerce").dt.floor("h")
            df_scada_hourly[p_col] = pd.to_numeric(df_scada_hourly[p_col], errors="coerce")
            if w_col:
                df_scada_hourly[w_col] = pd.to_numeric(df_scada_hourly[w_col], errors="coerce")

            scada_agg_dict = {p_col: "sum"}
            if w_col:
                scada_agg_dict[w_col] = "mean"

            df_actual_hourly = df_scada_hourly.groupby("Hourly_Time", as_index=False).agg(scada_agg_dict)
            df_actual_hourly[p_col] = df_actual_hourly[p_col] * (10.0 / 60.0) / 1000.0
            rename_map = {p_col: "Actual_Power_MWh"}
            if w_col:
                rename_map[w_col] = "Actual_Wind_Speed"
            df_actual_hourly.rename(columns=rename_map, inplace=True)

            df_merged = pd.merge(df_eval_logs, df_actual_hourly, left_on="Target_Time", right_on="Hourly_Time", how="inner")
            if not df_merged.empty:
                df_merged = df_merged.sort_values(by="Target_Time").reset_index(drop=True)
                has_scada_comparison = True
            del df_scada_hourly, df_actual_hourly

    if not has_scada_comparison:
        st.info("ℹ️ Arşivlenen tahminlerin hedef tarihleri ile SCADA veritabanınızdaki geçmiş tarihler henüz kesişmiyor (geleceğe yönelik tahminlerin gerçekleşen doğrulaması taze SCADA geldikçe otomatik yapılacaktır).")
        st.markdown("#### 📋 Son Arşivlenen Çok İrtifalı Tahmin Kayıtları")
        show_cols = [c for c in ["Run_Time", "Target_Time", "Horizon_Hours", "Forecast_Wind_10m", "Forecast_Wind_80m", "Forecast_Wind_100m", "Forecast_Wind_120m", "Forecast_Wind_180m", "Predicted_Power_MWh"] if c in df_eval_logs.columns]
        st.dataframe(df_eval_logs[show_cols].tail(20), width="stretch")
    else:
        # Multi-height correlation & MAE analysis
        st.markdown("### 📏 Hangi İrtifadaki Rüzgar Tahmini Sahaya Daha Yakın? (İrtifa Doğruluk Analizi)")
        height_cols = [c for c in ["Forecast_Wind_10m", "Forecast_Wind_80m", "Forecast_Wind_100m", "Forecast_Wind_120m", "Forecast_Wind_180m"] if c in df_merged.columns]
        
        if height_cols and "Actual_Wind_Speed" in df_merged.columns:
            h_metrics = []
            for hc in height_cols:
                diff = (df_merged[hc] - df_merged["Actual_Wind_Speed"]).abs()
                mae_w = diff.mean()
                corr = df_merged[hc].corr(df_merged["Actual_Wind_Speed"])
                h_name = hc.replace("Forecast_Wind_", "")
                h_metrics.append({
                    "İrtifa Seviyesi": h_name,
                    "Ortalama Mutlak Hata (MAE - m/s)": f"{mae_w:.2f} m/s",
                    "Korelasyon (r)": f"{corr:.3f}",
                    "Ortalama Tahmin Hızı": f"{df_merged[hc].mean():.2f} m/s"
                })
            st.dataframe(pd.DataFrame(h_metrics), width="stretch")
            
        st.markdown("---")
        
        # Power accuracy
        df_merged["Error_MWh"] = df_merged["Predicted_Power_MWh"] - df_merged["Actual_Power_MWh"]
        df_merged["Abs_Error_MWh"] = df_merged["Error_MWh"].abs()
        mae = df_merged["Abs_Error_MWh"].mean()
        rmse = np.sqrt((df_merged["Error_MWh"] ** 2).mean())
        total_act = df_merged["Actual_Power_MWh"].sum()
        if total_act > 0:
            mape = df_merged["Abs_Error_MWh"].sum() / total_act * 100.0
            accuracy_str = f"%{max(0.0, 100.0 - mape):.1f}"
        else:
            accuracy_str = "—"

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Tahmin Doğruluk Skoru (100 - MAPE)", accuracy_str)
        m2.metric("Ortalama Mutlak Hata (MAE)", f"{mae:.2f} MWh")
        m3.metric("Karekök Hata (RMSE)", f"{rmse:.2f} MWh")
        m4.metric("Doğrulanan Saat Sayısı", f"{len(df_merged)} Saat")
        
        fig = go.Figure()
        fig.add_trace(go.Scatter(
            x=df_merged["Target_Time"], y=df_merged["Predicted_Power_MWh"],
            mode="lines+markers", name="Tahmin Edilen Üretim (MWh)",
            line=dict(color="#F47B20", width=2.5)
        ))
        fig.add_trace(go.Scatter(
            x=df_merged["Target_Time"], y=df_merged["Actual_Power_MWh"],
            mode="lines+markers", name="Gerçekleşen SCADA Üretimi (MWh)",
            line=dict(color="#0284c7", width=2.5)
        ))
        fig.update_layout(
            title="Tahmin vs. Gerçekleşen Üretim Karşılaştırma Grafiği",
            xaxis_title="Tarih / Saat",
            yaxis_title="Üretim (MWh)",
            template="plotly_white",
            height=420,
            margin=dict(l=40, r=40, t=50, b=40),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5)
        )
        st.plotly_chart(fig, width="stretch")

    # Bellek optimizasyonu: geçici çerçeveleri serbest bırak ve OS RAM'ini geri ver
    import gc
    df_eval_logs = None
    df_plant_logs = None
    df_logs = None
    df_scada = None
    df_merged = None
    gc.collect()
    try:
        from utils.state_manager import release_os_memory
        release_os_memory()
    except Exception:
        pass


