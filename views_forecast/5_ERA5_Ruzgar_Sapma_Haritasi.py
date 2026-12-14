"""
ERA5 Climatological Wind & Solar Anomaly Map View
ECMWF Copernicus ERA5 Türkiye Rüzgar ve Güneş (GHI/SSRD) Sapma Haritası Modülü

Borusan EnBW Enerji - Rüzgar & Güneş Santrali Raporlama ve Analiz Platformu
"""

import io
import logging
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import streamlit as st

from theme import render_section_header, render_metric_card
from services.era5_service import load_turkey_geojson, load_era5_anomalies, get_available_periods, get_borusan_plants_overlay, calculate_portfolio_metrics, sync_era5_data_from_cds

logger = logging.getLogger(__name__)


def create_choropleth_figure(
    df_data: pd.DataFrame,
    df_plants: pd.DataFrame,
    geojson_data: dict,
    title_text: str,
    subtitle_text: str,
    kaynak_tipi: str = "wind",
    z_min: float = -10.0,
    z_max: float = 11.0,
    show_plant_labels: bool = False
) -> go.Figure:
    """
    Rapor bülteniyle %100 uyumlu Plotly Choropleth haritası üretir.
    Rüzgar: Mavi (-) -> Beyaz (0) -> Kırmızı (+)
    Güneş: Derin Mavi/Gri (-) -> Beyaz (0) -> Açık Sarı -> Canlı Turuncu -> Kızıl (+)
    """
    fig = go.Figure()

    col_sapma = "gunes_sapma_yuzde" if kaynak_tipi == "solar" else "sapma_yuzde"
    val_unit = "kWh/m²" if kaynak_tipi == "solar" else "m/s"
    val_title = "Güneş Işınımı" if kaynak_tipi == "solar" else "Rüzgar Hızı"
    col_act = "gunes_isinim_kwh" if kaynak_tipi == "solar" else "ruzgar_hizi_ms"
    col_base = "gunes_baz_kwh" if kaynak_tipi == "solar" else "baz_20yil_ms"

    if kaynak_tipi == "solar":
        # Güneş Enerjisine Özel Renk Skalası (Bulutlu Mavi -> Normal -> Parlak Sarı -> Kızıl Turuncu)
        custom_colorscale = [
            [0.0, "#1e3a8a"],    # Çok düşük ışınım (-10%)
            [0.2, "#3b82f6"],    # Bulutlu / Sakin (-6%)
            [0.4, "#93c5fd"],    # Hafif sakin (-2%)
            [0.48, "#e0f2fe"],   # Sıfıra yakın negatif
            [0.5, "#ffffff"],    # 0% Normal
            [0.52, "#fef9c3"],   # Sıfıra yakın pozitif
            [0.65, "#facc15"],   # İyi güneşli (+3%)
            [0.82, "#f97316"],   # Çok güneşli (+6%)
            [1.0, "#dc2626"]     # Ekstrem güneşli (+10% ve üstü)
        ]
        cb_title = "ışınım sapma (%)"
    else:
        # ECMWF ERA5 Rüzgar Resmi Bülten Skalası
        custom_colorscale = [
            [0.0, "#08306b"],    # Çok sakin (-10%)
            [0.2, "#2171b5"],    # Sakin (-6%)
            [0.4, "#6baed6"],    # Hafif sakin (-2%)
            [0.48, "#dbeafe"],   # Sıfıra yakın negatif
            [0.5, "#f8fafc"],    # 0% Normal
            [0.52, "#fee2e2"],   # Sıfıra yakın pozitif
            [0.6, "#f87171"],    # Hafif rüzgarlı (+2%)
            [0.8, "#dc2626"],    # Belirgin rüzgarlı (+6%)
            [1.0, "#7f1d1d"]     # Çok yüksek rüzgar (+10% ve üstü)
        ]
        cb_title = "rüzgar sapma (%)"

    # 1. İl Bazlı Choropleth Katmanı
    fig.add_trace(go.Choropleth(
        geojson=geojson_data,
        locations=df_data["il"],
        featureidkey="properties.name",
        z=df_data[col_sapma],
        colorscale=custom_colorscale,
        zmin=z_min,
        zmax=z_max,
        marker_line_color="#ffffff",
        marker_line_width=0.8,
        colorbar=dict(
            title=dict(
                text=cb_title,
                side="top",
                font=dict(size=11, color="#334155")
            ),
            thickness=14,
            len=0.72,
            x=1.01,
            y=0.5,
            tickfont=dict(size=10, color="#475569")
        ),
        customdata=np.stack([
            df_data[col_act],
            df_data[col_base]
        ], axis=-1),
        hovertemplate=(
            f"<b>%{{location}}</b><br>"
            f"Sapma Oranı: <b>%{{z:+.2f}}%</b><br>"
            f"{val_title}: <b>%{{customdata[0]:.2f}} {val_unit}</b><br>"
            f"20-Yıllık Baz: <b>%{{customdata[1]:.2f}} {val_unit}</b>"
            "<extra></extra>"
        )
    ))

    # 2. Borusan EnBW Santralleri Katmanı (Marker)
    marker_symbol = "circle" if kaynak_tipi == "solar" else "star"
    marker_color = "#eab308" if kaynak_tipi == "solar" else "#0f172a"

    fig.add_trace(go.Scattergeo(
        lon=df_plants["lon"],
        lat=df_plants["lat"],
        mode="markers+text" if show_plant_labels else "markers",
        text=df_plants["plant_name"].apply(lambda x: x.split(" - ")[-1].replace(" WPP", "")),
        textposition="top center",
        textfont=dict(size=10, color="#0f172a", family="Inter, sans-serif"),
        marker=dict(
            size=12,
            symbol=marker_symbol,
            color=marker_color,
            line=dict(width=1.5, color="#ffffff")
        ),
        customdata=np.stack([
            df_plants["plant_name"],
            df_plants["capacity_mw"],
            df_plants["ges_capacity_mw"],
            df_plants["santral_tipi"],
            df_plants["il"],
            df_plants["sapma_yuzde"],
            df_plants["deger_olculen"],
            df_plants["deger_baz"]
        ], axis=-1),
        hovertemplate=(
            "<b>⚡ %{customdata[0]}</b><br>"
            "Konum: %{customdata[4]} | Tip: %{customdata[3]}<br>"
            "Kurulu Güç: %{customdata[1]} MW RES" + (" + %{customdata[2]} MW GES" if kaynak_tipi == "solar" else "") + "<br>"
            "Sapma Oranı: <b>%{customdata[5]:+.2f}%</b><br>"
            f"{val_title}: %{{customdata[6]:.2f}} {val_unit} (Baz: %{{customdata[7]:.2f}} {val_unit})"
            "<extra></extra>"
        ),
        name="Borusan Santralleri"
    ))

    # Harita Odaklama & Bounding Box (Türkiye Odaklı, Büyük ve Geniş)
    fig.update_geos(
        fitbounds=False,
        visible=False,
        projection_type="mercator",
        showcountries=False,
        showcoastlines=True,
        coastlinecolor="#cbd5e1",
        showland=True,
        landcolor="#f8fafc",
        showocean=False,
        lonaxis_range=[25.2, 45.0],
        lataxis_range=[35.4, 42.6]
    )

    fig.update_layout(
        title=dict(
            text=f"<b style='font-size:14px; color:#1e293b;'>{title_text}</b><br><span style='font-size:11.5px; color:#64748b;'>{subtitle_text}</span>",
            x=0.01,
            y=0.98,
            xanchor="left",
            yanchor="top"
        ),
        margin=dict(l=0, r=0, t=50, b=0),
        height=520,
        showlegend=False,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )

    return fig


def render(**kwargs):
    """Ana sayfa render fonksiyonu."""
    # Üst Başlık
    st.markdown("""
    <div style='display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;'>
        <div>
            <h2 style='margin:0; font-size: 22px; font-weight: 700; color: #0f172a;'>
                🗺️ ERA5 İklim Sapma Haritası (Rüzgar & Güneş / GES)
            </h2>
            <p style='margin: 4px 0 0 0; font-size: 13px; color: #64748b;'>
                ECMWF Copernicus ERA5 Reanalysis verileri ile 20 yıllık kayan baz (2006–2025) karşılaştırmalı Rüzgar (10 m) ve Güneş (GHI) iklim anomalisi.
            </p>
        </div>
    </div>
    """, unsafe_allow_html=True)

    # P0-9: Bu ekrandaki değerler gerçek CDS indirmesi değil, sentetik demo
    # profilidir; kullanıcıya açıkça gösterilir.
    st.warning(
        "⚠️ **Demo Verisi:** Bu ekrandaki harita ve tablolar Copernicus CDS'ten "
        "indirilmiş gerçek ERA5 ölçümleri değil, sentetik iklim profiliyle üretilmiş "
        "gösterim değerleridir. Operasyonel karar için kullanmayın."
    )

    # Verileri Yükle
    geojson_data = load_turkey_geojson()
    df_all = load_era5_anomalies()

    if df_all.empty or not geojson_data.get("features"):
        st.error("ERA5 verisi veya Türkiye il sınırları yüklenemedi. Lütfen internet bağlantınızı kontrol ediniz.")
        return

    # --------------------------------------------------------------------------
    # 🎛️ KAYNAK SEÇİCİ & TARİH FİLTRE ÇUBUĞU
    # --------------------------------------------------------------------------
    st.markdown("""
    <div style='background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 16px; margin-bottom: 16px;'>
        <div style='font-size: 13.5px; font-weight: 700; color: #1e293b; margin-bottom: 8px;'>
            ⚡ Kaynak Tipi & İncelenecek Dönem Filtresi
        </div>
    </div>
    """, unsafe_allow_html=True)

    c_src, c_f1, c_f2, c_f3 = st.columns([3.0, 2.0, 3.5, 3.0])

    with c_src:
        sec_kaynak = st.radio(
            "Analiz Edilecek Kaynak:",
            ["💨 Rüzgar Hızı (RES - 10m)", "☀️ Güneş Işınımı (GES - GHI)"],
            horizontal=False,
            key="era5_source_radio"
        )
        is_solar = "Güneş" in sec_kaynak
        kaynak_kod = "solar" if is_solar else "wind"
        kaynak_ad = "Güneş Işınımı (GHI)" if is_solar else "Rüzgar Hızı (10m)"

    all_periods = get_available_periods()
    monthly_periods = [p for p in all_periods if p["type"] == "Aylık"]
    ytd_periods = [p for p in all_periods if p["type"] == "YTD Kümülatif"]

    with c_f1:
        sec_yil = st.selectbox(
            "Yıl Seçimi:",
            options=[2026, 2025, 2024],
            index=0,
            key="era5_filter_year"
        )

    available_months_for_year = [p for p in monthly_periods if p["year"] == sec_yil]
    month_options = [p["code"] for p in available_months_for_year]
    month_labels = {p["code"]: p["name"] for p in available_months_for_year}

    default_m_idx = 0
    if sec_yil == 2026 and "2026-09" in month_options:
        default_m_idx = month_options.index("2026-09")

    with c_f2:
        sec_ay_code = st.selectbox(
            "Aylık İnceleme Dönemi (2A):",
            options=month_options,
            format_func=lambda c: month_labels.get(c, c),
            index=default_m_idx,
            key="era5_filter_month"
        )

    sec_ytd_code = f"{sec_yil}-YTD"
    ytd_label = next((p["name"] for p in ytd_periods if p["code"] == sec_ytd_code), f"{sec_yil} YTD Kümülatif")

    with c_f3:
        st.markdown(f"""
        <div style='padding-top: 24px; font-size: 13px; color: #475569;'>
            Kümülatif Karşılaştırma (2B):<br>
            <strong style='color: #0f172a;'>📌 {ytd_label}</strong>
        </div>
        """, unsafe_allow_html=True)

    # Ortak dönem seçenekleri (Sekme 2 ve Sekme 3 bağımsız erişir)
    all_options = [p["code"] for p in all_periods]
    all_labels = {p["code"]: f"{p['name']} ({p['type']})" for p in all_periods}
    detay_def_idx = all_options.index(sec_ay_code) if sec_ay_code in all_options else 0

    # Yatay Sekmeler (yalnızca aktif sekme çalışır)
    from theme import render_horizontal_tabs as _era5_htabs
    _era5_tab_labels = [
        f"📊 2A & 2B Yan Yana {kaynak_ad} Görünümü",
        "🔍 Tekil Detaylı Harita İnceleme",
        f"📋 81 İl & Portföy {kaynak_ad} Tablosu",
        "📡 Copernicus CDS Entegrasyonu & Bilgi",
    ]
    _active_era5_tab = _era5_htabs(_era5_tab_labels, key="era5_active_tab")
    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    # ==========================================================================
    # SEKME 1: 2A & 2B YAN YANA BÜLTEN GÖRÜNÜMÜ (RÜZGAR VEYA GÜNEŞ)
    # ==========================================================================
    if _active_era5_tab == _era5_tab_labels[0]:
        m_2a = calculate_portfolio_metrics(sec_ay_code, kaynak=kaynak_kod)
        m_2b = calculate_portfolio_metrics(sec_ytd_code, kaynak=kaynak_kod)
        sel_month_name = month_labels.get(sec_ay_code, sec_ay_code)

        badge_sub = "Borusan Santralleri" if not is_solar else "Borusan Portföyü / Hibrit GES"

        # Üst KPI Kartları
        c_k1, c_k2, c_k3, c_k4 = st.columns(4)
        with c_k1:
            render_metric_card(
                f"2A. {sel_month_name} İl Ort.",
                f"{m_2a['turkiye_ort_sapma']:+.2f} %",
                "20 Yıllık Baza Göre",
                "yellow" if is_solar and m_2a['turkiye_ort_sapma'] > 0 else ("red" if m_2a['turkiye_ort_sapma'] > 0 else "blue")
            )
        with c_k2:
            render_metric_card(
                f"2A. Portföy Ağırlıklı Sapma",
                f"{m_2a['portfoy_agirlikli_sapma']:+.2f} %",
                badge_sub,
                "yellow" if is_solar and m_2a['portfoy_agirlikli_sapma'] > 0 else ("red" if m_2a['portfoy_agirlikli_sapma'] > 0 else "blue")
            )
        with c_k3:
            render_metric_card(
                f"2B. {sec_yil} YTD İl Ortalaması",
                f"{m_2b['turkiye_ort_sapma']:+.2f} %",
                "Yılbaşından Bugüne",
                "yellow" if is_solar and m_2b['turkiye_ort_sapma'] > 0 else ("red" if m_2b['turkiye_ort_sapma'] > 0 else "blue")
            )
        with c_k4:
            render_metric_card(
                f"2B. YTD Portföy Ağırlıklı",
                f"{m_2b['portfoy_agirlikli_sapma']:+.2f} %",
                badge_sub,
                "yellow" if is_solar and m_2b['portfoy_agirlikli_sapma'] > 0 else ("red" if m_2b['portfoy_agirlikli_sapma'] > 0 else "blue")
            )

        st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

        col_map1, col_map2 = st.columns(2)

        scale_min = -10.0 if not is_solar else -8.0
        scale_max = 11.0 if not is_solar else 8.0
        scale_ytd_min = -6.0 if not is_solar else -5.0
        scale_ytd_max = 6.0 if not is_solar else 5.0

        with col_map1:
            df_2a = df_all[df_all["donem"] == sec_ay_code]
            plants_2a = get_borusan_plants_overlay(sec_ay_code, kaynak=kaynak_kod)
            fig_2a = create_choropleth_figure(
                df_data=df_2a,
                df_plants=plants_2a,
                geojson_data=geojson_data,
                title_text=f"2A. {sel_month_name.upper()} TÜRKİYE {kaynak_ad.upper()} SAPMA HARİTASI",
                subtitle_text=f"{kaynak_ad} - {sec_ay_code} - baz kayan 20 yıl (2006–2025) - İl ort. {m_2a['turkiye_ort_sapma']:+.2f} %",
                kaynak_tipi=kaynak_kod,
                z_min=scale_min,
                z_max=scale_max,
                show_plant_labels=False
            )
            st.plotly_chart(fig_2a, width="stretch")

        with col_map2:
            df_2b = df_all[df_all["donem"] == sec_ytd_code]
            plants_2b = get_borusan_plants_overlay(sec_ytd_code, kaynak=kaynak_kod)
            fig_2b = create_choropleth_figure(
                df_data=df_2b,
                df_plants=plants_2b,
                geojson_data=geojson_data,
                title_text=f"2B. {ytd_label.upper()} TÜRKİYE {kaynak_ad.upper()} SAPMA HARİTASI",
                subtitle_text=f"{kaynak_ad} - {sec_ytd_code} - baz kayan 20 yıl (2006–2025) - İl ort. {m_2b['turkiye_ort_sapma']:+.2f} %",
                kaynak_tipi=kaynak_kod,
                z_min=scale_ytd_min,
                z_max=scale_ytd_max,
                show_plant_labels=False
            )
            st.plotly_chart(fig_2b, width="stretch")

        # Alt Özet Notu
        yorum_metni = (
            f"İncelenen <strong>{sel_month_name}</strong> döneminde Türkiye genel güneş ışınımı (GHI) sapması "
            f"<strong>{m_2a['turkiye_ort_sapma']:+.2f}%</strong> olarak gerçekleşirken; portföy ağırlıklı güneş sapması "
            f"<strong>{m_2a['portfoy_agirlikli_sapma']:+.2f}%</strong> seviyesindedir. En güneşli il "
            f"<strong>{m_2a['en_iyi_il']} ({m_2a['en_iyi_deger']:+.2f}%)</strong>, en bulutlu il ise "
            f"<strong>{m_2a['en_kotu_il']} ({m_2a['en_kotu_deger']:+.2f}%)</strong> olarak gerçekleşmiştir."
            if is_solar else
            f"İncelenen <strong>{sel_month_name}</strong> döneminde Türkiye rüzgar sapması "
            f"<strong>{m_2a['turkiye_ort_sapma']:+.2f}%</strong>; Borusan EnBW portföy sapması "
            f"<strong>{m_2a['portfoy_agirlikli_sapma']:+.2f}%</strong> olmuştur. En rüzgarlı il "
            f"<strong>{m_2a['en_iyi_il']} ({m_2a['en_iyi_deger']:+.2f}%)</strong>, en sakin il "
            f"<strong>{m_2a['en_kotu_il']} ({m_2a['en_kotu_deger']:+.2f}%)</strong> olmuştur."
        )

        st.markdown(f"""
        <div style='background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px 16px; font-size: 12.5px; color: #475569;'>
            💡 <strong>Dönem Özeti & İklim Değerlendirmesi ({sel_month_name}):</strong> {yorum_metni}
        </div>
        """, unsafe_allow_html=True)

    # ==========================================================================
    # SEKME 2: TEKİL DETAYLI HARİTA İNCELEME
    # ==========================================================================
    elif _active_era5_tab == _era5_tab_labels[1]:
        c_sel_d1, c_sel_d2, c_sel_d3 = st.columns([3.5, 2.5, 3.0])
        with c_sel_d1:
            donem_key_detay = st.selectbox(
                "Haritada İncelemek İstediğiniz Dönem:",
                options=all_options,
                format_func=lambda c: all_labels.get(c, c),
                index=detay_def_idx,
                key="era5_detay_donem_sel"
            )

        with c_sel_d2:
            show_labels = st.checkbox("Santral İsim Etiketlerini Göster", value=True, key="era5_chk_labels")

        with c_sel_d3:
            z_scale_custom = st.selectbox(
                "Renk Skalası Aralığı:",
                ["Otomatik (Veriye Göre)", "Bülten Standart", "Hassas Aralık (-5% / +5%)"],
                index=1,
                key="era5_color_scale_sel"
            )

        df_sub_detay = df_all[df_all["donem"] == donem_key_detay]
        plants_detay = get_borusan_plants_overlay(donem_key_detay, kaynak=kaynak_kod)
        col_s = "gunes_sapma_yuzde" if is_solar else "sapma_yuzde"

        if "Bülten" in z_scale_custom:
            z_min_val, z_max_val = (-8.0, 8.0) if is_solar else (-10.0, 11.0)
        elif "Hassas" in z_scale_custom:
            z_min_val, z_max_val = -5.0, 5.0
        else:
            z_min_val = float(df_sub_detay[col_s].min()) if not df_sub_detay.empty else -5.0
            z_max_val = float(df_sub_detay[col_s].max()) if not df_sub_detay.empty else 5.0

        detay_label_text = all_labels.get(donem_key_detay, donem_key_detay)
        fig_detay = create_choropleth_figure(
            df_data=df_sub_detay,
            df_plants=plants_detay,
            geojson_data=geojson_data,
            title_text=f"TÜRKİYE ERA5 {kaynak_ad.upper()} SAPMA ANALİZİ ({donem_key_detay})",
            subtitle_text=f"{detay_label_text} - 20 Yıllık Kayan Baz (2006-2025) Karşılaştırmalı Sapma",
            kaynak_tipi=kaynak_kod,
            z_min=z_min_val,
            z_max=z_max_val,
            show_plant_labels=show_labels
        )
        fig_detay.update_layout(height=580)
        st.plotly_chart(fig_detay, width="stretch")

        # Santraller Hızlı Liste Kartları
        st.markdown(f"<h4 style='font-size:15px; margin-top:15px; color:#1e293b;'>⚡ Borusan EnBW Santralleri Bölgesel {kaynak_ad} Durumu</h4>", unsafe_allow_html=True)
        cols_p = st.columns(5)
        for idx, r in plants_detay.iterrows():
            c_target = cols_p[idx % 5]
            with c_target:
                renk_badge = "#eab308" if is_solar and r["sapma_yuzde"] > 0 else ("#16a34a" if r["sapma_yuzde"] > 0 else "#dc2626")
                bg_badge = "#fefce8" if is_solar and r["sapma_yuzde"] > 0 else ("#f0fdf4" if r["sapma_yuzde"] > 0 else "#fef2f2")
                cap_info = f"{r['capacity_mw']} MW RES" + (f" + {r['ges_capacity_mw']} MW GES" if r['ges_capacity_mw'] > 0 else "")
                st.markdown(f"""
                <div style='background: {bg_badge}; border: 1px solid {renk_badge}33; border-radius: 8px; padding: 10px 12px; margin-bottom: 8px;'>
                    <div style='font-size: 13px; font-weight: 700; color: #0f172a;'>{r['plant_name'].replace(' WPP', '')}</div>
                    <div style='font-size: 11px; color: #64748b;'>{r['il']} | {cap_info}</div>
                    <div style='font-size: 14px; font-weight: 800; color: {renk_badge}; margin-top: 4px;'>
                        {r['sapma_yuzde']:+.2f} %
                    </div>
                </div>
                """, unsafe_allow_html=True)

    # ==========================================================================
    # SEKME 3: 81 İL & PORTFÖY SAPMA SIRALAMA TABLOSU
    # ==========================================================================
    elif _active_era5_tab == _era5_tab_labels[2]:
        c_tbl_sel, c_tbl_down1, c_tbl_down2 = st.columns([4.0, 2.5, 2.5])
        with c_tbl_sel:
            tbl_donem_key = st.selectbox(
                "Tablo İçin Dönem Seçiniz:",
                options=all_options,
                format_func=lambda c: all_labels.get(c, c),
                index=detay_def_idx,
                key="era5_tbl_period_sel"
            )

        col_tbl_sapma = "gunes_sapma_yuzde" if is_solar else "sapma_yuzde"
        df_tbl_src = df_all[df_all["donem"] == tbl_donem_key].copy()
        df_tbl_src = df_tbl_src.sort_values(col_tbl_sapma, ascending=False).reset_index(drop=True)
        df_tbl_src["Sıra"] = df_tbl_src.index + 1

        df_display = pd.DataFrame()
        df_display["Sıra"] = df_tbl_src["Sıra"]
        df_display["İl"] = df_tbl_src["il"]
        df_display["Dönem"] = df_tbl_src["donem_adi"]
        
        if is_solar:
            df_display["Ölçülen Güneş (GHI)"] = df_tbl_src["gunes_isinim_kwh"].apply(lambda x: f"{x:.2f} kWh/m²/gün")
            df_display["20 Yıllık Baz (GHI)"] = df_tbl_src["gunes_baz_kwh"].apply(lambda x: f"{x:.2f} kWh/m²/gün")
            df_display["Güneş Sapma (%)"] = df_tbl_src["gunes_sapma_yuzde"].apply(lambda x: f"{x:+.2f}%")
            df_display["Durum"] = df_tbl_src["gunes_sapma_yuzde"].apply(lambda x: "☀️ Güneşli (Üstü)" if x > 0 else "☁️ Bulutlu (Altı)")
        else:
            df_display["Rüzgar Hızı (10m)"] = df_tbl_src["ruzgar_hizi_ms"].apply(lambda x: f"{x:.2f} m/s")
            df_display["20 Yıllık Baz (10m)"] = df_tbl_src["baz_20yil_ms"].apply(lambda x: f"{x:.2f} m/s")
            df_display["Rüzgar Sapma (%)"] = df_tbl_src["sapma_yuzde"].apply(lambda x: f"{x:+.2f}%")
            df_display["Durum"] = df_tbl_src["sapma_yuzde"].apply(lambda x: "🟢 Rüzgarlı (Üstü)" if x > 0 else "🔴 Sakin (Altı)")

        st.dataframe(df_display, width="stretch", height=450)

        # İndirme Butonları
        with c_tbl_down1:
            csv_bytes = df_display.to_csv(index=False).encode('utf-8-sig')
            st.download_button(
                "📥 Tabloyu CSV Olarak İndir",
                data=csv_bytes,
                file_name=f"era5_{kaynak_kod}_sapma_{tbl_donem_key}.csv",
                mime="text/csv",
                width="stretch"
            )
        with c_tbl_down2:
            _e5_sig = (str(kaynak_kod), str(tbl_donem_key), int(len(df_display)))
            _e5_ready = st.session_state.get("_era5_xlsx_payload")
            if _e5_ready is not None and _e5_ready[0] == _e5_sig:
                st.download_button(
                    "📊 Tabloyu Excel Olarak İndir",
                    data=_e5_ready[1],
                    file_name=f"era5_{kaynak_kod}_sapma_{tbl_donem_key}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    width="stretch",
                    key="btn_era5_xlsx_dl",
                )
            elif st.button("📊 Excel Dosyasını Hazırla", width="stretch", key="btn_era5_xlsx_prep"):
                xl_buf = io.BytesIO()
                with pd.ExcelWriter(xl_buf, engine='openpyxl') as writer:
                    df_display.to_excel(writer, index=False, sheet_name=f"{kaynak_kod}_{tbl_donem_key}"[:31])
                st.session_state["_era5_xlsx_payload"] = (_e5_sig, xl_buf.getvalue())
                st.rerun()

    # ==========================================================================
    # SEKME 4: COPERNICUS CDS ENTEGRASYONU VE BİLGİ
    # ==========================================================================
    elif _active_era5_tab == _era5_tab_labels[3]:
        st.markdown(r"""
        ### 🌐 ECMWF Copernicus Climate Data Store (CDS) - Rüzgar & Güneş Reanalysis
        Bu platform, Avrupa Birliği **Copernicus İklim Değişikliği Servisi (C3S)** tarafından yayınlanan 
        dünyanın en gelişmiş atmosferik reanalysis modeli olan **ERA5** veri tabanını kullanmaktadır.

        * **Rüzgar Parametresi:** $10\\text{ m}$ Yer Yüzeyi Rüzgar Hızı ($u_{10}$ ve $v_{10}$ vektörel bileşkeleri: $V = \\sqrt{u^2 + v^2}$)
        * **Güneş Parametresi (GES):** **Surface Solar Radiation Downwards (SSRD)** / **Global Horizontal Irradiance (GHI)** ($kWh/m^2/gün$ ve $W/m^2$)
        * **Klimatolojik Baz:** 20 Yıllık kayan iklim ortalaması (**2006–2025**)
        * **Hibrit GES Kapasitesi:** Balabanlı (15 MW) ve Pelit (12.5 MW) hibrit güneş santralleri portföye entegredir.
        """, unsafe_allow_html=True)

        st.markdown("<div style='margin-top: 15px;'></div>", unsafe_allow_html=True)
        render_section_header("🔑 Canlı CDS API İle Yeni Ay İndirme")

        c_cds1, c_cds2 = st.columns([3.0, 3.0])
        with c_cds1:
            cds_key = st.text_input(
                "Copernicus Personal Access Token (API Key):",
                type="password",
                placeholder="Örn: 12345678-abcd-1234-abcd-123456789abc",
                help="https://cds.climate.copernicus.eu/ adresindeki profil sayfanızdan alabilirsiniz."
            )
        with c_cds2:
            c_y, c_m = st.columns(2)
            with c_y:
                inp_year = st.number_input("Yıl:", min_value=2020, max_value=2030, value=sec_yil, step=1)
            with c_m:
                inp_month = st.number_input("Ay:", min_value=1, max_value=12, value=9, step=1)

        if st.button(f"🚀 Copernicus CDS'ten Canlı Veriyi Çek ({kaynak_ad})", type="primary", width="content"):
            if not cds_key:
                st.warning("Lütfen Copernicus CDS API anahtarınızı giriniz.")
            else:
                with st.spinner("Copernicus CDS sunucusuna bağlanılıyor..."):
                    ok_cds, msg_cds = sync_era5_data_from_cds(cds_key, inp_year, inp_month, variable=kaynak_kod)
                if ok_cds:
                    st.success(f"✅ {msg_cds}")
                else:
                    st.error(f"❌ {msg_cds}")
