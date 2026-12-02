import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from utils.config_manager import config
from views_forecast.forecast_service import fetch_advanced_weather_forecast
from config.plant_registry import get_default_plant_id

def render(**kwargs):
    _fh1, _fh2 = st.columns([7, 3])
    with _fh1:
        st.markdown("<h2 class='custom-header'>❄️ Kanat Buzlanma Riski & İSG Vinç/Bakım Emniyeti <span style='font-size: 15px; color: #f59e0b; background: rgba(245,158,11,0.15); padding: 4px 10px; border-radius: 6px; font-weight: 700;'>[Deneysel Risk Modeli]</span></h2>", unsafe_allow_html=True)
    with _fh2:
        from navigation.sidebar import render_header_plant_selector as _hdr_sel_f2
        _hdr_sel_f2()
    st.markdown("Aşırı soğuk ($T \\le 2^\\circ\\text{C}$), yüksek nem ($\\text{RH} \\ge 85\\%$) ve rüzgar hızı **deneysel meteorolojik risk modellemesiyle** taranarak kanat buzlanması ve vinçle çalışma emniyet pencereleri hesaplanır.")
    
    plant_id = st.session_state.get('selected_plant') or get_default_plant_id()
    if plant_id == "Tümü":
        st.warning("Lütfen analiz için sol menüden spesifik bir santral seçiniz.")
        return
        
    lat, lon, center_turb_name, _ = config.get_center_turbine_coordinates(plant_id)
    
    with st.spinner("Meteorolojik Emniyet Parametreleri İndiriliyor..."):
        df_fc = fetch_advanced_weather_forecast(lat, lon, days=7)
        
    if df_fc.empty:
        st.error("Veri alınamadı.")
        return
        
    high_icing = df_fc[df_fc["icing_risk_pct"] >= 60.0]
    safe_crane = df_fc[df_fc["crane_safe"] == True]
    
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Maksimum Buzlanma Riski", f"%{df_fc['icing_risk_pct'].max():.1f}", 
              delta="Yüksek Risk!" if df_fc['icing_risk_pct'].max() >= 60 else "Güvenli Seviye",
              delta_color="inverse" if df_fc['icing_risk_pct'].max() >= 60 else "normal")
    m2.metric("En Düşük Sıcaklık", f"{df_fc['temperature_2m'].min():.1f} °C")
    m3.metric("Maksimum Bağıl Nem", f"%{df_fc['relative_humidity_2m'].max():.0f}")
    m4.metric("Vinç Çalışmasına Uygun", f"{len(safe_crane)} Saat / 168 Saat")
    
    st.markdown("---")
    
    # 1. Kanat Buzlanma Analizi Grafiği
    st.markdown("### 1. ❄️ Kanat Buzlanma İndeksi & Çiy Noktası Analitiği")
    st.caption("Nem > %80 ve Ortam Sıcaklığı < 2°C olduğunda hava doyuma ulaşarak kanat hücum kenarlarında buz kristalleşmesi riski doğurur.")
    
    fig_ice = make_subplots(specs=[[{"secondary_y": True}]])
    fig_ice.add_trace(
        go.Bar(
            x=df_fc["time"], y=df_fc["icing_risk_pct"],
            name="❄️ Buzlanma Riski (%)",
            marker=dict(
                color=df_fc["icing_risk_pct"],
                colorscale=[[0, "#22c55e"], [0.4, "#eab308"], [0.7, "#ef4444"]],
                showscale=True
            ),
            customdata=df_fc["relative_humidity_2m"],
            hovertemplate="Buzlanma Riski: <b>%%{y:.1f}</b> (Nem: <b>%%{customdata:.0f}</b>)<extra></extra>"
        ),
        secondary_y=False
    )
    fig_ice.add_trace(
        go.Scatter(
            x=df_fc["time"], y=df_fc["temperature_2m"],
            name="🌡️ Hava Sıcaklığı (°C)",
            line=dict(color="#38bdf8", width=2),
            hovertemplate="Hava Sıcaklığı: <b>%{y:.1f} °C</b><extra></extra>"
        ),
        secondary_y=True
    )
    fig_ice.add_trace(
        go.Scatter(
            x=df_fc["time"], y=df_fc["dew_point_2m"],
            name="💧 Çiy Noktası (°C)",
            line=dict(color="#a855f7", width=1.5, dash="dot"),
            hovertemplate="Çiy Noktası: <b>%{y:.1f} °C</b><extra></extra>"
        ),
        secondary_y=True
    )
    fig_ice.update_layout(
        title="7 Günlük Kanat Buzlanma İhtimali ve Sıcaklık / Çiy Noktası Seyri",
        hovermode="x unified",
        template="plotly_dark",
        margin=dict(l=40, r=40, t=50, b=40),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
    )
    fig_ice.update_xaxes(
        title_text="Tarih / Saat",
        hoverformat="%d.%m.%Y %H:%M"
    )
    fig_ice.update_yaxes(title_text="<b>Buzlanma Riski (%)</b>", secondary_y=False, range=[0, 100])
    fig_ice.update_yaxes(title_text="<b>Sıcaklık (°C)</b>", secondary_y=True, showgrid=False)
    st.plotly_chart(fig_ice, width="stretch")
    
    st.markdown("---")
    
    # 2. İSG Vinç ve Ağır Bakım Pencereleri
    st.markdown("### 2. 🏗️ İSG Vinç & Ağır Bakım İzin Takvimi")
    st.caption("Vinç ile kanat veya şanzıman kaldırma operasyonlarında kural: 100m Rüzgar ≤ 9 m/s, Anlık Hamle ≤ 13 m/s ve Yağış = 0 olmalıdır.")
    
    fig_crane = go.Figure()
    fig_crane.add_trace(go.Scatter(
        x=df_fc["time"], y=df_fc["wind_speed_100m"],
        name="💨 100m Rüzgar Hızı",
        line=dict(color="#38bdf8", width=2),
        hovertemplate="100m Rüzgar: <b>%{y:.1f} m/s</b><extra></extra>"
    ))
    fig_crane.add_trace(go.Scatter(
        x=df_fc["time"], y=df_fc["wind_gusts_10m"],
        name="🌪️ Hamle Hızı (Gust)",
        line=dict(color="#f97316", width=2),
        hovertemplate="Hamle Hızı: <b>%{y:.1f} m/s</b><extra></extra>"
    ))
    fig_crane.add_hline(y=9.0, line_dash="dash", line_color="#ef4444", annotation_text="Azami Vinç Çalışma Sınırı (9 m/s)")
    fig_crane.add_hline(y=13.0, line_dash="dot", line_color="#dc2626", annotation_text="Azami Hamle Emniyet Sınırı (13 m/s)")
    
    fig_crane.update_layout(
        title="Vinç Operasyonları Rüzgar ve Hamle Emniyet Eğrisi",
        hovermode="x unified",
        template="plotly_dark",
        yaxis_title="Rüzgar Hızı (m/s)",
        margin=dict(l=40, r=40, t=50, b=40),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
    )
    fig_crane.update_xaxes(
        title_text="Tarih / Saat",
        hoverformat="%d.%m.%Y %H:%M"
    )
    st.plotly_chart(fig_crane, width="stretch")
    
    # 3. Wind Shear (Kanat Kayması)
    st.markdown("### 3. 🌀 Dikey Rüzgar Kayması (Wind Shear Exponent $\\alpha$)")
    st.caption("80m ile 120m irtifaları arasındaki rüzgar hız farkıdır. $\\alpha > 0.20$ olduğunda kanat ucu ile kanat kökü arasında aşırı gerilim oluşur.")
    
    fig_shear = go.Figure()
    fig_shear.add_trace(go.Scatter(
        x=df_fc["time"], y=df_fc["wind_shear_alpha"],
        name="Wind Shear (α)",
        line=dict(color="#eab308", width=2),
        hovertemplate="α Değeri: <b>%{y:.3f}</b><extra></extra>"
    ))
    fig_shear.add_hline(y=0.20, line_dash="dash", line_color="#f97316", annotation_text="Standart Sınır (α = 0.20)")
    fig_shear.update_layout(
        title="Dikey Rüzgar Kayması Değişimi",
        hovermode="x unified",
        template="plotly_dark",
        yaxis_title="Shear Exponent (α)",
        margin=dict(l=40, r=40, t=50, b=40)
    )
    fig_shear.update_xaxes(
        title_text="Tarih / Saat",
        hoverformat="%d.%m.%Y %H:%M"
    )
    st.plotly_chart(fig_shear, width="stretch")
