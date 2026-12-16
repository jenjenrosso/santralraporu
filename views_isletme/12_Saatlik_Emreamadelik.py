# -*- coding: utf-8 -*-
"""
Saatlik Emre Amadelik (GÖP vs. Gerçekleşen) [Demo]
==================================================
İşletme & Operasyon Modülü → Demo Çalışmalar

Event Log (+ Majör Duruş Override) verilerinden her 1 saatlik dilim için
saniye hassasiyetinde `Gerç. Emreamade Türbin Sayısı` ve `Gerç. EA (%)`
hesaplar; Power BI / Excel formatındaki (`PowerDate | PowerHour | GÖP Türbin Sayısı`)
GÖP planıyla saat bazında karşılaştırır.
"""
from __future__ import annotations

import datetime
import io
import logging
from typing import Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

from calculators.hourly_availability import parse_gop_excel_dataframe
from config.plant_registry import list_plants
from services.hourly_availability_service import (
    build_forecast_error_analysis,
    build_hourly_availability_excel_bytes,
    build_hourly_availability_report,
    get_plant_event_date_bounds,
    resolve_plant_turbine_count,
)
from theme import (
    inject_corporate_css,
    render_horizontal_tabs,
    render_metric_card,
    render_section_header,
)

logger = logging.getLogger(__name__)


def _get_authorized_wind_plants() -> list[str]:
    """Fail-closed yetkili rüzgâr santralleri listesini döndürür."""
    raw_plants = list_plants() or []
    all_plants = []
    for p in raw_plants:
        if isinstance(p, dict):
            pid = p.get("id")
            ptype = p.get("plant_type", "wind")
        else:
            pid = getattr(p, "id", None)
            ptype = getattr(p, "plant_type", "wind")
        if pid and ptype == "wind":
            all_plants.append(str(pid))

    def _plant_sort_key(name: str):
        head = name.split("-", 1)[0].strip()
        return (int(head) if head.isdigit() else 999, name)

    all_plants = sorted(all_plants, key=_plant_sort_key)
    try:
        from utils.role_manager import filter_authorized_plants

        user = st.session_state.get("user") or {}
        role = user.get("role", "")
        u_plant = user.get("plant", "")
        return filter_authorized_plants(all_plants, role, u_plant)
    except Exception as exc:
        logger.error("Saatlik EA yetki filtresi hatası (fail-closed): %s", exc)
        return []


def _parse_uploaded_gop(uploaded_file) -> tuple[Optional[pd.DataFrame], list[str]]:
    """Yüklenen .xlsx veya .csv GÖP dosyasını okur ve ayrıştırır."""
    if uploaded_file is None:
        return None, []
    try:
        raw_bytes = uploaded_file.getvalue()
        name_low = str(uploaded_file.name or "").lower()
        if name_low.endswith(".csv"):
            df_in = pd.read_csv(io.BytesIO(raw_bytes), sep=None, engine="python")
        else:
            df_in = pd.read_excel(io.BytesIO(raw_bytes))
        return parse_gop_excel_dataframe(df_in)
    except Exception as exc:
        return None, [f"GÖP dosyası okunamadı: {exc}"]


def main() -> None:
    inject_corporate_css()

    st.markdown(
        """
        <div style="background: linear-gradient(135deg, #0f172a 0%, #1e3a5f 60%, #0369a1 100%);
                    padding: 18px 24px; border-radius: 12px; margin-bottom: 14px;
                    border-left: 5px solid #F47B20; display: flex; justify-content: space-between; align-items: center;">
            <div>
                <h2 style="margin: 0; color: #ffffff; font-size: 21px; font-weight: 800;">
                    ⏱️ Saatlik Emre Amadelik (GÖP vs. Gerçekleşen)
                </h2>
                <p style="margin: 4px 0 0 0; color: #cbd5e1; font-size: 13px;">
                    Event Log + Majör Duruş bazlı saatlik emreamade türbin sayısı ve GÖP planı karşılaştırması
                </p>
            </div>
            <span style="background: rgba(244,123,32,0.22); color: #fed7aa; border: 1px solid rgba(244,123,32,0.55);
                         padding: 5px 14px; border-radius: 20px; font-size: 12px; font-weight: 700;">
                🧪 Demo · Hafif Event Motoru
            </span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    auth_plants = _get_authorized_wind_plants()
    if not auth_plants:
        st.warning("⛔ Bu kullanıcı için yetkili rüzgâr santrali bulunamadı.")
        return

    # ── 1. SANTRAL & GÖP EXCEL YÜKLEME ──
    c_top1, c_top2, c_top3 = st.columns([1.3, 1.1, 1.6])
    with c_top1:
        if len(auth_plants) == 1:
            sel_plant = auth_plants[0]
            st.selectbox("🏭 Santral:", options=auth_plants, index=0, disabled=True, key="hea_plant_locked")
        else:
            sel_plant = st.selectbox("🏭 Santral:", options=auth_plants, index=0, key="hea_plant_sel")

    total_turbs = resolve_plant_turbine_count(sel_plant)
    ev_min, ev_max = get_plant_event_date_bounds(sel_plant)

    with c_top2:
        ea_mode = st.selectbox(
            "📐 Hesap Modu:",
            ["Utility EA (YAT Hariç)", "Tüm Duruşlar (YAT Dahil)"],
            index=0,
            key="hea_mode_sel",
            help="Utility EA yalnızca gerçek arıza/bakım/majör/çevresel duruşları düşer; harici YAT/TEİAŞ talimatlarını düşmez.",
        )
        include_yat = ea_mode == "Tüm Duruşlar (YAT Dahil)"

    with c_top3:
        gop_file = st.file_uploader(
            "📤 GÖP Excel / CSV Yükle (`PowerDate | PowerHour | GÖP Türbin Sayısı | [GÖP Tahmin (MWh)]`)",
            type=["xlsx", "xls", "csv"],
            key=f"hea_gop_up_{sel_plant}",
            help="Power BI çıktısı birebir desteklenir (örn. '16 Aralık 2026 Çarşamba' | '00:00:00' | 23 | 120,69).",
        )

    df_gop, gop_warns = _parse_uploaded_gop(gop_file)
    for _w in gop_warns:
        st.warning(f"⚠️ {_w}")

    # ── 2. TARİH ARALIĞI & VARSAYILAN GÖP HEDEFİ ──
    today_d = datetime.date.today()
    if df_gop is not None and not df_gop.empty:
        def_start = df_gop["Timestamp"].min().date()
        def_end = df_gop["Timestamp"].max().date()
        st.success(
            f"✅ GÖP dosyası yüklendi: **{len(df_gop):,} saatlik satır** "
            f"(`{def_start.strftime('%d.%m.%Y')}` → `{def_end.strftime('%d.%m.%Y')}` · "
            f"ort. GÖP: **{df_gop['GÖP Türbin Sayısı'].mean():.2f}** türbin)."
        )
    elif ev_max is not None:
        def_end = ev_max
        def_start = max(ev_min or ev_max, ev_max - datetime.timedelta(days=6))
    else:
        def_end = today_d
        def_start = today_d - datetime.timedelta(days=6)

    c_flt1, c_flt2, c_flt3 = st.columns([1.1, 1.1, 1.4])
    _sig_date_key = f"{sel_plant}_{getattr(gop_file, 'name', 'none')}_{len(df_gop) if df_gop is not None else 0}"
    with c_flt1:
        start_d = st.date_input("📅 Başlangıç Tarihi", value=def_start, key=f"hea_s_{_sig_date_key}")
    with c_flt2:
        end_d = st.date_input("📅 Bitiş Tarihi", value=def_end, key=f"hea_e_{_sig_date_key}")
    with c_flt3:
        use_fallback_gop = st.checkbox(
            "Boş saatlerde sabit GÖP Türbin Sayısı kullan",
            value=(df_gop is None or df_gop.empty),
            key=f"hea_use_fb_{sel_plant}",
        )
        fallback_gop: Optional[float] = None
        if use_fallback_gop:
            fallback_gop = float(
                st.number_input(
                    f"🎯 Varsayılan GÖP Türbin Sayısı (Toplam: {total_turbs})",
                    min_value=0.0,
                    max_value=float(total_turbs),
                    value=float(total_turbs),
                    step=1.0,
                    key=f"hea_fb_val_{sel_plant}",
                )
            )

    if end_d < start_d:
        st.error("❌ Bitiş tarihi başlangıç tarihinden önce olamaz.")
        return

    if (end_d - start_d).days > 180:
        st.info("ℹ️ Çok geniş bir tarih aralığı seçtiniz (>180 gün). Grafik daha okunaklı olsun diye kısa aralık (7–31 gün) önerilir.")

    # Veri kapsamı uyarısı (Proactive Data Loss Warning)
    if ev_max is not None and end_d > ev_max:
        st.warning(
            f"⚠️ `{sel_plant}` için `event.parquet` arşivi **{ev_max.strftime('%d.%m.%Y')}** tarihinde bitiyor. "
            f"Bu tarihten sonraki saatlerde yalnızca devam eden **Majör Duruşlar** hesaba yansır; normal SCADA arızaları henüz yüklenmemiştir."
        )

    # ── 3. HESAPLAMA ──
    df_hourly, n_tot = build_hourly_availability_report(
        plant_id=sel_plant,
        start_date=start_d,
        end_date=end_d,
        include_yat_as_downtime=include_yat,
        df_gop=df_gop,
        fallback_gop_turbines=fallback_gop,
    )
    if df_hourly.empty:
        st.info("Seçili tarih aralığında saatlik veri üretilemedi.")
        return

    # ── 4. KPI KARTLARI ──
    avg_act_t = float(df_hourly["Gerç. Emreamade Türbin"].mean())
    avg_act_ea = float(df_hourly["Gerç. EA (%)"].mean())
    has_gop = df_hourly["GÖP Türbin Sayısı"].notna().any()
    avg_gop_t = float(df_hourly["GÖP Türbin Sayısı"].mean()) if has_gop else np.nan
    avg_gop_ea = float(df_hourly["GÖP EA (%)"].mean()) if has_gop else np.nan
    avg_diff_t = float(df_hourly["Fark (Gerç. − GÖP Türbin)"].mean()) if has_gop else np.nan
    avg_diff_ea = float(df_hourly["Fark (EA Puan %)"].mean()) if has_gop else np.nan
    below_gop_hrs = int((df_hourly["Fark (Gerç. − GÖP Türbin)"] < -0.05).sum()) if has_gop else 0
    total_hrs = len(df_hourly)

    k1, k2, k3, k4, k5 = st.columns(5)
    with k1:
        render_metric_card("Gerç. Emreamade Türbin", f"{avg_act_t:.2f}", f"/ {n_tot} türbin ort.", "blue")
    with k2:
        render_metric_card("Gerç. Saatlik EA", f"%{avg_act_ea:.2f}", f"{total_hrs:,} saat ort.", "green" if avg_act_ea >= 95 else "orange")
    with k3:
        render_metric_card(
            "GÖP Planı (Ort.)",
            f"{avg_gop_t:.2f}" if pd.notna(avg_gop_t) else "—",
            f"%{avg_gop_ea:.2f} EA" if pd.notna(avg_gop_ea) else "GÖP girilmedi",
            "purple",
        )
    with k4:
        render_metric_card(
            "Sapma (Gerç. − GÖP)",
            f"{avg_diff_t:+.2f}" if pd.notna(avg_diff_t) else "—",
            f"{avg_diff_ea:+.2f} puan" if pd.notna(avg_diff_ea) else "—",
            "green" if (pd.notna(avg_diff_t) and avg_diff_t >= 0) else "red",
        )
    with k5:
        render_metric_card(
            "GÖP Altı Saat",
            f"{below_gop_hrs:,}" if has_gop else "—",
            f"/ {total_hrs:,} saat" if has_gop else "—",
            "red" if below_gop_hrs > 0 else "green",
        )

    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    _hea_tabs = [
        "⏱️ Saatlik Emre Amadelik (GÖP vs. Gerç.)",
        "🔍 Tahmin Hatası Ayrıştırma (EA vs. Model)",
    ]
    _active_hea_tab = render_horizontal_tabs(_hea_tabs, key="hea_active_tab")
    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    if _active_hea_tab == _hea_tabs[0]:
        # ── 5. SAATLİK GRAFİK (GÖP vs GERÇEKLEŞEN + DURUŞ KIRILIMI) ──
        render_section_header("📈 Saatlik GÖP vs. Gerçekleşen Emreamade Türbin Sayısı")
        fig = make_subplots(
            rows=2,
            cols=1,
            shared_xaxes=True,
            vertical_spacing=0.07,
            row_heights=[0.66, 0.34],
            subplot_titles=(
                f"{sel_plant} — Saatlik Emreamade Türbin Sayısı (Toplam: {n_tot})",
                "Saatlik Duruşta Türbin Eşdeğeri (Majör vs. Arıza/Bakım)",
            ),
        )

        if has_gop:
            fig.add_trace(
                go.Scatter(
                    x=df_hourly["Timestamp"],
                    y=df_hourly["GÖP Türbin Sayısı"],
                    mode="lines",
                    line=dict(color="#0284c7", width=2.5, dash="dash", shape="hv"),
                    name="GÖP Türbin Sayısı",
                    hovertemplate="<b>GÖP:</b> %{y:.2f} türbin<extra></extra>",
                ),
                row=1,
                col=1,
            )

        fig.add_trace(
            go.Scatter(
                x=df_hourly["Timestamp"],
                y=df_hourly["Gerç. Emreamade Türbin"],
                mode="lines",
                line=dict(color="#F47B20", width=2.8, shape="hv"),
                name="Gerç. Emreamade Türbin (Event+Majör)",
                hovertemplate="<b>Gerç.:</b> %{y:.2f} türbin<extra></extra>",
            ),
            row=1,
            col=1,
        )

        if "Power BI Gerç. Türbin" in df_hourly.columns and df_hourly["Power BI Gerç. Türbin"].notna().any():
            fig.add_trace(
                go.Scatter(
                    x=df_hourly["Timestamp"],
                    y=df_hourly["Power BI Gerç. Türbin"],
                    mode="lines",
                    line=dict(color="#16a34a", width=2.0, dash="dot", shape="hv"),
                    name="Power BI Gerç. (Excel)",
                    hovertemplate="<b>Power BI Gerç.:</b> %{y:.2f} türbin<extra></extra>",
                ),
                row=1,
                col=1,
            )

        fig.add_trace(
            go.Bar(
                x=df_hourly["Timestamp"],
                y=df_hourly["Majör Duruş Eşdeğeri"],
                name="Majör Duruş",
                marker_color="#991b1b",
                hovertemplate="<b>Majör:</b> %{y:.2f} türbin-saat<extra></extra>",
            ),
            row=2,
            col=1,
        )
        fig.add_trace(
            go.Bar(
                x=df_hourly["Timestamp"],
                y=df_hourly["Diğer Arıza/Bakım Eşdeğeri"],
                name="Arıza / Bakım / Diğer",
                marker_color="#f59e0b",
                hovertemplate="<b>Arıza/Bakım:</b> %{y:.2f} türbin-saat<extra></extra>",
            ),
            row=2,
            col=1,
        )

        fig.update_layout(
            height=580,
            barmode="stack",
            hovermode="x unified",
            legend=dict(orientation="h", yanchor="bottom", y=1.03, xanchor="center", x=0.5),
            margin=dict(l=40, r=20, t=55, b=35),
        )
        fig.update_yaxes(title_text="Türbin Sayısı", range=[0, n_tot * 1.08], row=1, col=1)
        fig.update_yaxes(title_text="Duruş (Türbin)", row=2, col=1)
        st.plotly_chart(fig, width="stretch")

        # ── 6. SAATLİK TABLO & LAZY EXCEL İNDİRME ──
        render_section_header("📋 Saatlik Emre Amadelik Tablosu")
        disp_cols = [
            "PowerDate",
            "PowerHour",
            "Toplam Türbin",
            "GÖP Türbin Sayısı",
            "GÖP EA (%)",
            "Gerç. Emreamade Türbin",
            "Gerç. EA (%)",
            "Fark (Gerç. − GÖP Türbin)",
            "Fark (EA Puan %)",
            "Majör Duruş Eşdeğeri",
            "Diğer Arıza/Bakım Eşdeğeri",
        ]
        if "GÖP Tahmin (MWh)" in df_hourly.columns:
            disp_cols.insert(5, "GÖP Tahmin (MWh)")
        if "Power BI Gerç. Türbin" in df_hourly.columns:
            disp_cols.append("Power BI Gerç. Türbin")
        disp_cols = [c for c in disp_cols if c in df_hourly.columns]
        st.dataframe(df_hourly[disp_cols], width="stretch", hide_index=True)

        _xl_sig = (
            sel_plant,
            str(start_d),
            str(end_d),
            bool(include_yat),
            len(df_hourly),
            round(avg_act_t, 4),
            round(avg_gop_t, 4) if pd.notna(avg_gop_t) else None,
        )
        _xl_ready = st.session_state.get("_hourly_ea_xlsx_payload")
        _safe_p = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in sel_plant).strip("_")
        _xl_fname = f"Saatlik_EA_GOP_vs_Gerc_{_safe_p}_{start_d}_{end_d}.xlsx"

        c_ex1, c_ex2 = st.columns([1.4, 2.6])
        with c_ex1:
            if isinstance(_xl_ready, tuple) and len(_xl_ready) == 2 and _xl_ready[0] == _xl_sig:
                st.download_button(
                    label="📥 Saatlik EA Excel İndir (.xlsx)",
                    data=_xl_ready[1],
                    file_name=_xl_fname,
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    type="primary",
                    width="stretch",
                    key=f"hea_dl_{_safe_p}",
                )
            else:
                if st.button("📊 Saatlik EA Excel'ini Hazırla", width="stretch", key=f"hea_prep_{_safe_p}"):
                    with st.spinner("Excel hazırlanıyor..."):
                        _raw_xl = build_hourly_availability_excel_bytes(df_hourly[disp_cols])
                    st.session_state["_hourly_ea_xlsx_payload"] = (_xl_sig, _raw_xl)
                    st.rerun()
        with c_ex2:
            st.caption(
                f"ℹ️ **{len(df_hourly):,} saat** · Excel yalnızca tıklayınca üretilir. "
                f"Aynı türbinde çakışan olaylar tekilleştirilir (türbin başı maks. 1,00 saat duruş)."
            )

    else:
        _render_error_decomposition_tab(
            sel_plant=sel_plant,
            df_hourly=df_hourly,
            start_d=start_d,
            end_d=end_d,
            ev_max=ev_max,
        )


def _render_error_decomposition_tab(
    sel_plant: str,
    df_hourly: pd.DataFrame,
    start_d: datetime.date,
    end_d: datetime.date,
    ev_max: Optional[datetime.date],
) -> None:
    """GÖP Tahmin Hatası Ayrıştırma (EA vs. Model/Meteoroloji & YAT) sekmesini render eder."""
    render_section_header("🔍 GÖP Tahmin Hatası Ayrıştırma (EA vs. Model / Meteoroloji)")
    if "GÖP Tahmin (MWh)" not in df_hourly.columns or not df_hourly["GÖP Tahmin (MWh)"].notna().any():
        st.info(
            "📤 Bu analizi çalıştırmak için yukarıdan içinde **`GÖP Tahmin (MWh)`** sütunu da bulunan "
            "Excel/CSV dosyasını yükleyin (`PowerDate | PowerHour | GÖP Türbin Sayısı | GÖP Tahmin (MWh)`)."
        )
        return

    df_det, df_mon, summary, epias_max = build_forecast_error_analysis(sel_plant, df_hourly)
    if epias_max is not None and end_d > epias_max:
        st.warning(
            f"⚠️ `{sel_plant}` için EPİAŞ gerçekleşen üretim verisi **{epias_max.strftime('%d.%m.%Y')}** tarihinde bitiyor; "
            f"sonraki saatler kıyaslamaya katılmaz (yalnızca ortak eşleşen saatler değerlendirilir)."
        )

    valid_hrs = int(summary.get("valid_hours") or 0)
    if valid_hrs == 0:
        st.warning(
            "⚠️ Yüklenen GÖP saatleriyle eşleşen EPİAŞ gerçekleşen üretim verisi bulunamadı. "
            "Tarih aralığının EPİAŞ verisinin mevcut olduğu tarihlerle kesiştiğinden emin olun."
        )
        return

    # ── ÖZET KPI KARTLARI ──
    raw_nmae = summary.get("raw_nmae_pct")
    adj_nmae = summary.get("adj_nmae_pct")
    mod_nmae = summary.get("model_only_nmae_pct")
    raw_mae = float(summary.get("raw_mae_mwh") or 0.0)
    adj_mae = float(summary.get("adj_mae_mwh") or 0.0)
    mod_mae = float(summary.get("model_only_mae_mwh") or 0.0)
    red_pct = float(summary.get("ea_error_reduction_pct") or 0.0)
    ea_gap = float(summary.get("ea_gap_pp") or 0.0)
    maj_pct = float(summary.get("major_downtime_share_pct") or 0.0)
    yat_hrs = int(summary.get("yat_hours") or 0)

    e1, e2, e3, e4, e5 = st.columns(5)
    with e1:
        render_metric_card(
            "Ham GÖP Hatası (NMAE)",
            f"%{raw_nmae:.2f}" if pd.notna(raw_nmae) else f"{raw_mae:.2f} MWh",
            f"MAE: {raw_mae:.2f} MWh ({valid_hrs:,} sa)",
            "red",
        )
    with e2:
        render_metric_card(
            "EA-Düzeltilmiş Hata",
            f"%{adj_nmae:.2f}" if pd.notna(adj_nmae) else f"{adj_mae:.2f} MWh",
            f"MAE: {adj_mae:.2f} MWh (Gerç. EA ile)",
            "blue",
        )
    with e3:
        render_metric_card(
            "Saf Model (YAT Hariç)",
            f"%{mod_nmae:.2f}" if pd.notna(mod_nmae) else f"{mod_mae:.2f} MWh",
            f"MAE: {mod_mae:.2f} MWh · {yat_hrs} YAT sa hariç",
            "purple",
        )
    with e4:
        render_metric_card(
            "EA Kaynaklı Hata Payı",
            f"%{red_pct:+.1f}",
            "YAT dışı hata azalımı" if red_pct >= 0 else "EA düzeltmesi hatayı büyüttü",
            "green" if red_pct >= 20 else ("orange" if red_pct > 0 else "red"),
        )
    with e5:
        render_metric_card(
            "EA Farkı (Gerç. − GÖP)",
            f"{ea_gap:+.2f} puan",
            f"Duruşun %{maj_pct:.0f}'i Majör",
            "orange" if ea_gap < -1.0 else "green",
        )

    # ── OBJEKTİF MÜHENDİSLİK HÜKMÜ ──
    if red_pct >= 35.0:
        st.success(
            f"✅ **İddia Büyük Ölçüde Doğrulandı:** YAT dışı saatlerde gerçek Emre Amadelik düzeltmesi toplam hatayı "
            f"**%{red_pct:.1f}** azaltıyor (`{raw_mae:.2f} → {mod_mae:.2f} MWh/sa`). Bu açığın **%{maj_pct:.0f}** kadarı uzun süreli **Majör Duruşlar**dan kaynaklı."
        )
    elif red_pct >= 10.0:
        st.info(
            f"ℹ️ **Kısmen Doğru (Karma Etki):** Gerçek EA düzeltmesi hatanın **%{red_pct:.1f}**'ini açıklıyor "
            f"(`{raw_mae:.2f} → {mod_mae:.2f} MWh/sa`), ancak hatanın **%{100.0 - red_pct:.1f}** kısmı YAT dışı model/meteorolojide kalıyor."
        )
    else:
        st.warning(
            f"⚠️ **Ana Sürücü EA Değil:** Gerçek EA düzeltmesi toplam hatayı yalnızca **%{red_pct:.1f}** değiştiriyor "
            f"(`{raw_mae:.2f} → {mod_mae:.2f} MWh/sa`). Sapmanın baskın kısmı meteoroloji/güç eğrisi modelinden veya YAT ({yat_hrs} saat) kaynaklı."
        )

    # ── GRAFİK: DÖNEM BAZLI EA & HATA KARŞILAŞTIRMASI ──
    daily_df = summary.get("daily_df")
    use_monthly = df_mon is not None and len(df_mon) >= 2
    plot_df = df_mon if use_monthly else daily_df
    x_col = "Ay" if use_monthly else "Gün"

    if plot_df is not None and not plot_df.empty:
        fig_e = make_subplots(
            rows=2,
            cols=1,
            shared_xaxes=True,
            vertical_spacing=0.09,
            row_heights=[0.48, 0.52],
            subplot_titles=(
                f"{sel_plant} — GÖP Planlanan EA (%) vs. Gerçekleşen EA (%)",
                "Ham GÖP Hatası vs. EA-Düzeltilmiş Hata vs. Saf Model Hatası (YAT Hariç)",
            ),
        )
        fig_e.add_trace(
            go.Scatter(
                x=plot_df[x_col],
                y=plot_df["Ort. GÖP EA (%)"],
                mode="lines+markers",
                line=dict(color="#64748b", width=2, dash="dash"),
                name="GÖP EA (%)",
            ),
            row=1,
            col=1,
        )
        fig_e.add_trace(
            go.Scatter(
                x=plot_df[x_col],
                y=plot_df["Ort. Gerç. EA (%)"],
                mode="lines+markers",
                line=dict(color="#dc2626", width=2.5),
                fill="tonexty",
                fillcolor="rgba(249, 115, 22, 0.14)",
                name="Gerç. EA (%)",
            ),
            row=1,
            col=1,
        )

        use_nmae = "Ham NMAE (%)" in plot_df.columns and plot_df["Ham NMAE (%)"].notna().all()
        metric_suffix = "%" if use_nmae else "MWh"
        c_raw = "Ham NMAE (%)" if use_nmae else "Ham MAE (MWh)"
        c_adj = "EA-Düz. NMAE (%)" if use_nmae else "EA-Düz. MAE (MWh)"
        c_mod = "Saf Model NMAE (%)" if use_nmae else "Saf Model MAE (YAT Hariç, MWh)"

        fig_e.add_trace(
            go.Scatter(
                x=plot_df[x_col],
                y=plot_df[c_raw],
                mode="lines+markers",
                line=dict(color="#ef4444", width=2.4, dash="dash"),
                name=f"Ham GÖP ({metric_suffix})",
            ),
            row=2,
            col=1,
        )
        fig_e.add_trace(
            go.Scatter(
                x=plot_df[x_col],
                y=plot_df[c_adj],
                mode="lines+markers",
                line=dict(color="#0284c7", width=2.4),
                name=f"EA-Düzeltilmiş ({metric_suffix})",
            ),
            row=2,
            col=1,
        )
        fig_e.add_trace(
            go.Scatter(
                x=plot_df[x_col],
                y=plot_df[c_mod],
                mode="lines+markers",
                line=dict(color="#16a34a", width=2.8),
                name=f"Saf Model YAT Hariç ({metric_suffix})",
            ),
            row=2,
            col=1,
        )

        fig_e.update_layout(
            height=600,
            hovermode="x unified",
            legend=dict(orientation="h", yanchor="bottom", y=1.03, xanchor="center", x=0.5),
            margin=dict(l=40, r=20, t=55, b=35),
        )
        fig_e.update_yaxes(title_text="EA (%)", row=1, col=1)
        fig_e.update_yaxes(title_text=f"NMAE ({metric_suffix})" if use_nmae else "MAE (MWh)", row=2, col=1)
        st.plotly_chart(fig_e, width="stretch")

        render_section_header(f"📊 {'Aylık' if use_monthly else 'Günlük'} Hata Ayrıştırma Tablosu")
        st.dataframe(plot_df, width="stretch", hide_index=True)

    with st.expander("📋 Saatlik Hata Ayrıştırma Detayı & Lazy Excel", expanded=False):
        det_cols = [
            "PowerDate",
            "PowerHour",
            "GÖP Türbin Sayısı",
            "Gerç. Emreamade Türbin",
            "GÖP Tahmin (MWh)",
            "EA-Düzeltilmiş Tahmin (MWh)",
            "Gerç. Üretim (MWh)",
            "YAT Saati",
            "Ham Hata (GÖP − OSOS, MWh)",
            "EA-Düz. Hata (MWh)",
            "EA Etki Farkı (MWh)",
            "EA Hata Kazancı (MWh)",
        ]
        det_cols = [c for c in det_cols if c in df_det.columns]
        st.dataframe(df_det[det_cols], width="stretch", hide_index=True)

        _dxl_sig = (sel_plant, str(start_d), str(end_d), valid_hrs, round(raw_mae, 4), round(adj_mae, 4))
        _dxl_ready = st.session_state.get("_hourly_err_xlsx_payload")
        _safe_p2 = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in sel_plant).strip("_")
        _dxl_fname = f"Tahmin_Hatasi_Ayristirma_{_safe_p2}_{start_d}_{end_d}.xlsx"
        if isinstance(_dxl_ready, tuple) and len(_dxl_ready) == 2 and _dxl_ready[0] == _dxl_sig:
            st.download_button(
                label="📥 Hata Ayrıştırma Excel İndir (.xlsx)",
                data=_dxl_ready[1],
                file_name=_dxl_fname,
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
                key=f"herr_dl_{_safe_p2}",
            )
        else:
            if st.button("📊 Hata Ayrıştırma Excel'ini Hazırla", key=f"herr_prep_{_safe_p2}"):
                with st.spinner("Excel hazırlanıyor..."):
                    _raw_dxl = build_hourly_availability_excel_bytes(df_det[det_cols])
                st.session_state["_hourly_err_xlsx_payload"] = (_dxl_sig, _raw_dxl)
                st.rerun()


if __name__ == "__main__" or True:
    main()
