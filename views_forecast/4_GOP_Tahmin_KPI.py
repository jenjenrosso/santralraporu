# -*- coding: utf-8 -*-
"""
📊 GÖP Tahmin Performans & KPI
==============================
Sabah 09:30'da dondurulan 1 gün öncesi (D+1 00:00–23:00) GÖP tahminlerinin,
ertesi gün gerçekleşen OSOS (EPİAŞ) üretimiyle günlük, rüzgâr yönü, rüzgâr hızı ve
sıcaklık kırılımlarında performansını gösterir.

- Tüm hesaplamalar `services/forecast_kpi_service.py` içindedir; bu sayfa yalnızca
  filtre, kart, grafik ve tablo gösterimi yapar.
- Sayfa açılışı ve filtre değişimleri ASLA Open-Meteo'ya çıkmaz; yalnızca
  `forecast_snapshots.db` (09:30 D+1 kayıtları) + OSOS (EPİAŞ) + resmi YAT kayıtları okunur.
- Ham SCADA/OEM kayıp değerleri kullanılmaz.
"""
from __future__ import annotations

import datetime

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from config.plant_registry import get_default_plant_id
from services.forecast_kpi_service import (
    LOW_SAMPLE_HOURS,
    SECTOR_LABELS,
    TEMP_BIN_LABELS,
    WIND_BIN_LABELS,
    build_gop_kpi_dataset,
)
from services.solar_forecast_service import is_saros_plant

_PERIOD_OPTIONS = ("Son 7 Gün", "Son 30 Gün", "Son 90 Gün", "Tümü", "Özel Tarih")
_PERIOD_DAYS = {"Son 7 Gün": 7, "Son 30 Gün": 30, "Son 90 Gün": 90}
_SERIES_LABEL_TO_MODE = {
    "RES": "res",
    "Hibrit (RES + GES)": "hybrid",
    "GES": "ges",
}


# ---------------------------------------------------------------------------
# Biçimlendirme yardımcıları (yalnızca görüntü)
# ---------------------------------------------------------------------------
def _fmt(val, fmt: str = "{:.2f}", empty: str = "—") -> str:
    try:
        if val is None or pd.isna(val):
            return empty
    except Exception:
        pass
    try:
        return fmt.format(val)
    except Exception:
        return str(val)


def _fmt_signed(val) -> str:
    try:
        if val is None or pd.isna(val):
            return "—"
    except Exception:
        pass
    return f"{float(val):+.2f}"


def _fmt_daily_table(daily_df: pd.DataFrame) -> pd.DataFrame:
    out = daily_df.copy()
    return pd.DataFrame(
        {
            "Hedef Gün (D+1)": out["target_date"],
            "Çekim Günü (D)": out["run_date"],
            "GÖP Tahmini (MWh)": out["Pred_MWh"].map(lambda v: _fmt(v, "{:.1f}")),
            "OSOS Gerçekleşen (MWh)": out["OSOS_MWh"].map(lambda v: _fmt(v, "{:.1f}")),
            "Fark (MWh)": out["Diff_MWh"].map(_fmt_signed),
            "Gerçekleşme (%)": out["Realization_Pct"].map(lambda v: _fmt(v, "{:.1f}")),
            "Günlük MAPE (%)": out["Daily_MAPE_Pct"].map(lambda v: _fmt(v, "{:.1f}")),
            "WMAPE (%)": out["WMAPE_Pct"].map(lambda v: _fmt(v, "{:.1f}")),
            "Eşleşen Saat": out["Matched_Hours"],
            "YAT Saati": out["YAT_Hours"],
            "Ort. Rüzgâr (m/s)": out["Avg_Wind_ms"].map(lambda v: _fmt(v, "{:.1f}")),
            "Ort. Sıcaklık (°C)": out["Avg_Temp_C"].map(lambda v: _fmt(v, "{:.1f}")),
        }
    )


def _fmt_hourly_table(day_df: pd.DataFrame) -> pd.DataFrame:
    out = day_df.copy()
    saat = out["target_dt"].dt.strftime("%H:%M")
    yon = out["Wind_Dir_deg"].map(lambda v: _fmt(v, "{:.0f}°"))
    return pd.DataFrame(
        {
            "Saat": saat.values,
            "GÖP Tahmini (MWh)": out["Pred_MWh"].map(lambda v: _fmt(v, "{:.2f}")).values,
            "OSOS Gerçekleşen (MWh)": out["OSOS_MWh"].map(lambda v: _fmt(v, "{:.2f}")).values,
            "Fark (Tahmin − OSOS, MWh)": out["Diff_MWh"].map(_fmt_signed).values,
            "Rüzgâr Hızı (m/s)": out["Wind_ms"].map(lambda v: _fmt(v, "{:.1f}")).values,
            "Rüzgâr Yönü": yon.values,
            "Sıcaklık (°C)": out["Temp_C"].map(lambda v: _fmt(v, "{:.1f}")).values,
            "YAT / Kısıntı": np.where(out["Is_YAT"].astype(bool).values, "🛡️ Evet", "Hayır"),
            "KPI'ya Dahil": np.where(out["Included"].astype(bool).values, "✅", "— (hariç)"),
        }
    )


def _fmt_breakdown_table(df: pd.DataFrame, label_col: str, label_title: str, include_wind: bool = False) -> pd.DataFrame:
    out = df.copy()
    cols = {
        label_title: out[label_col],
        "Saat": out["Saat"],
        "Ort. Tahmin (MWh)": out["Ort_Tahmin_MWh"].map(lambda v: _fmt(v, "{:.2f}")),
        "Ort. OSOS (MWh)": out["Ort_OSOS_MWh"].map(lambda v: _fmt(v, "{:.2f}")),
        "Yönlü Sapma (Bias, MWh)": out["Bias_MWh"].map(_fmt_signed),
        "MAE (MWh)": out["MAE_MWh"].map(lambda v: _fmt(v, "{:.2f}")),
        "WMAPE (%)": out["WMAPE_Pct"].map(lambda v: _fmt(v, "{:.1f}")),
        "Gerçekleşme (%)": out["Realization_Pct"].map(lambda v: _fmt(v, "{:.1f}")),
    }
    if include_wind and "Ort_Ruzgar_ms" in out.columns:
        cols["Ort. Rüzgâr (m/s)"] = out["Ort_Ruzgar_ms"].map(lambda v: _fmt(v, "{:.1f}"))
    return pd.DataFrame(cols)


# ---------------------------------------------------------------------------
# Grafik yardımcıları (yalnızca çizim)
# ---------------------------------------------------------------------------
def _build_daily_combo_chart(daily_df: pd.DataFrame, line_mode_label: str) -> go.Figure:
    days = daily_df["target_date"].astype(str).tolist()
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(
        go.Bar(
            x=days,
            y=daily_df["Pred_MWh"],
            name="1 Gün Öncesi GÖP Tahmini (MWh)",
            marker_color="#2563eb",
            hovertemplate="%{x}<br>GÖP Tahmini: %{y:.1f} MWh<extra></extra>",
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Bar(
            x=days,
            y=daily_df["OSOS_MWh"],
            name="OSOS Gerçekleşen (MWh)",
            marker_color="#10b981",
            hovertemplate="%{x}<br>OSOS Gerçekleşen: %{y:.1f} MWh<extra></extra>",
        ),
        secondary_y=False,
    )
    if "MAPE" in line_mode_label:
        line_y = daily_df["Daily_MAPE_Pct"]
        line_color = "#dc2626"
    else:
        line_y = daily_df["Realization_Pct"]
        line_color = "#f59e0b"
    fig.add_trace(
        go.Scatter(
            x=days,
            y=line_y,
            mode="lines+markers",
            name=line_mode_label,
            line=dict(color=line_color, width=2.2),
            marker=dict(size=7, color=line_color),
            connectgaps=False,
            hovertemplate="%{x}<br>" + line_mode_label + ": %{y:.1f}%<extra></extra>",
        ),
        secondary_y=True,
    )
    if "MAPE" not in line_mode_label:
        fig.add_hline(
            y=100.0,
            line_dash="dot",
            line_color="#94a3b8",
            line_width=1.2,
            secondary_y=True,
        )
    fig.update_layout(
        barmode="group",
        hovermode="x unified",
        height=430,
        margin=dict(l=10, r=10, t=30, b=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        xaxis_title="Hedef Gün (D+1)",
        yaxis_title="Enerji (MWh)",
        yaxis2_title=line_mode_label,
        yaxis2_ticksuffix="%",
    )
    fig.update_yaxes(rangemode="tozero", secondary_y=False)
    return fig


def _build_hourly_chart(day_df: pd.DataFrame, selected_day: str) -> go.Figure:
    inc = day_df[day_df["Included"].astype(bool)].sort_values("target_dt")
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=inc["target_dt"].dt.strftime("%H:%M"),
            y=inc["Pred_MWh"],
            mode="lines+markers",
            name="GÖP Tahmini (MWh)",
            line=dict(color="#2563eb", width=2.2),
            marker=dict(size=6),
            hovertemplate="%{x}<br>GÖP Tahmini: %{y:.2f} MWh<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=inc["target_dt"].dt.strftime("%H:%M"),
            y=inc["OSOS_MWh"],
            mode="lines+markers",
            name="OSOS Gerçekleşen (MWh)",
            line=dict(color="#10b981", width=2.2),
            marker=dict(size=6),
            hovertemplate="%{x}<br>OSOS Gerçekleşen: %{y:.2f} MWh<extra></extra>",
        )
    )
    fig.update_layout(
        title=dict(text=f"{selected_day} — Saatlik Tahmin vs. OSOS", font=dict(size=15)),
        height=380,
        margin=dict(l=10, r=10, t=48, b=10),
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        xaxis_title="Saat",
        yaxis_title="Enerji (MWh)",
    )
    fig.update_yaxes(rangemode="tozero")
    return fig


def _build_direction_chart(dir_df: pd.DataFrame) -> go.Figure:
    df = dir_df.set_index("Sektör").reindex(list(SECTOR_LABELS)).reset_index()
    x = df["Sektör"].tolist()
    bias = df["Bias_MWh"].to_numpy(dtype=float)
    colors = [
        "#dc2626" if (np.isfinite(v) and v > 0) else ("#2563eb" if (np.isfinite(v) and v < 0) else "#cbd5e1")
        for v in bias
    ]
    custom = np.column_stack(
        [
            df["Saat"].fillna(0).to_numpy(dtype=float),
            df["Ort_Tahmin_MWh"].to_numpy(dtype=float),
            df["Ort_OSOS_MWh"].to_numpy(dtype=float),
        ]
    )
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(
        go.Bar(
            x=x,
            y=bias,
            name="Yönlü Sapma (Bias MWh)",
            marker_color=colors,
            customdata=custom,
            hovertemplate=(
                "Yön: %{x}<br>Saat: %{customdata[0]:.0f}"
                "<br>Ort. Tahmin: %{customdata[1]:.2f} MWh"
                "<br>Ort. OSOS: %{customdata[2]:.2f} MWh"
                "<br>Yönlü Sapma: %{y:+.2f} MWh<extra></extra>"
            ),
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=x,
            y=df["WMAPE_Pct"],
            mode="lines+markers",
            name="WMAPE (%)",
            line=dict(color="#f59e0b", width=2.2),
            marker=dict(size=7, color="#f59e0b"),
            connectgaps=False,
            customdata=custom,
            hovertemplate=(
                "Yön: %{x}<br>Saat: %{customdata[0]:.0f}"
                "<br>WMAPE: %{y:.1f}%<br>Ort. Tahmin: %{customdata[1]:.2f} MWh"
                "<br>Ort. OSOS: %{customdata[2]:.2f} MWh<extra></extra>"
            ),
        ),
        secondary_y=True,
    )
    fig.add_hline(y=0.0, line_color="#64748b", line_width=1, secondary_y=False)
    fig.update_layout(
        title=dict(text="Rüzgâr Yönüne Göre Sapma ve Hata", font=dict(size=15)),
        height=430,
        margin=dict(l=10, r=10, t=48, b=10),
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        xaxis_title="Rüzgâr Yönü (geldiği yön)",
        yaxis_title="Yönlü Sapma (MWh) — kırmızı: fazla, mavi: eksik",
        yaxis2_title="WMAPE (%)",
        yaxis2_ticksuffix="%",
        bargap=0.35,
    )
    fig.update_yaxes(secondary_y=True, rangemode="tozero")
    return fig


def _build_wind_bin_chart(bin_df: pd.DataFrame) -> go.Figure:
    df = bin_df.set_index("Hiz_Bandi").reindex(list(WIND_BIN_LABELS)).reset_index()
    x = df["Hiz_Bandi"].tolist()
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(
        go.Bar(
            x=x,
            y=df["Ort_Tahmin_MWh"],
            name="Ort. GÖP Tahmini (MWh)",
            marker_color="#2563eb",
            customdata=np.column_stack([df["Saat"].fillna(0).to_numpy(dtype=float)]),
            hovertemplate="%{x} m/s<br>Saat: %{customdata[0]:.0f}<br>Ort. Tahmin: %{y:.2f} MWh<extra></extra>",
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Bar(
            x=x,
            y=df["Ort_OSOS_MWh"],
            name="Ort. OSOS Gerçekleşen (MWh)",
            marker_color="#10b981",
            customdata=np.column_stack([df["Saat"].fillna(0).to_numpy(dtype=float)]),
            hovertemplate="%{x} m/s<br>Saat: %{customdata[0]:.0f}<br>Ort. OSOS: %{y:.2f} MWh<extra></extra>",
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=x,
            y=df["WMAPE_Pct"],
            mode="lines+markers",
            name="WMAPE (%)",
            line=dict(color="#f59e0b", width=2.2),
            marker=dict(size=7, color="#f59e0b"),
            connectgaps=False,
            hovertemplate="%{x} m/s<br>WMAPE: %{y:.1f}%<extra></extra>",
        ),
        secondary_y=True,
    )
    fig.update_layout(
        title=dict(text="Rüzgâr Hızı Bandına Göre Tahmin, Gerçekleşen ve Hata", font=dict(size=15)),
        barmode="group",
        height=430,
        margin=dict(l=10, r=10, t=48, b=10),
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        xaxis_title="Rüzgâr Hızı Bandı (m/s)",
        yaxis_title="Ortalama Enerji (MWh)",
        yaxis2_title="WMAPE (%)",
        yaxis2_ticksuffix="%",
        bargap=0.28,
    )
    fig.update_yaxes(rangemode="tozero", secondary_y=False)
    fig.update_yaxes(rangemode="tozero", secondary_y=True)
    return fig


def _build_dir_wind_heatmap(matrix: dict) -> go.Figure:
    sectors = list(matrix["sectors"])
    bins = list(matrix["wind_bins"])
    bias_df = matrix["Bias_MWh"]
    saat_df = matrix["Saat"]
    low_df = matrix["low_sample"]

    z = bias_df.to_numpy(dtype=float)
    saat = saat_df.to_numpy()
    low = low_df.to_numpy(dtype=bool)
    text = []
    hover = []
    for i, sec in enumerate(sectors):
        t_row, h_row = [], []
        for j, b in enumerate(bins):
            v = z[i, j]
            n = int(saat[i, j])
            if not np.isfinite(v) or n == 0:
                t_row.append("—")
                h_row.append(f"{sec} · {b} m/s<br>Veri yok")
                continue
            flag = " ⚠ az örnek" if bool(low[i, j]) else ""
            t_row.append(f"{v:+.2f} MWh\n({n} saat){flag}")
            h_row.append(f"{sec} · {b} m/s<br>Ortalama Sapma: {v:+.2f} MWh<br>Saat: {n}{flag}")
        text.append(t_row)
        hover.append(h_row)

    finite = z[np.isfinite(z)]
    zmax = float(np.nanmax(np.abs(finite))) if finite.size else 1.0
    if not np.isfinite(zmax) or zmax <= 0:
        zmax = 1.0

    fig = go.Figure(
        data=go.Heatmap(
            z=z,
            x=bins,
            y=sectors,
            text=text,
            texttemplate="%{text}",
            textfont=dict(size=11),
            hovertext=hover,
            hoverinfo="text",
            colorscale="RdBu_r",
            zmid=0.0,
            zmin=-zmax,
            zmax=zmax,
            colorbar=dict(title=dict(text="Ort. Sapma<br>(MWh)"), ticksuffix=" MWh"),
            xgap=3,
            ygap=3,
        )
    )
    fig.update_layout(
        title=dict(text="Hangi Yönden Kaç m/s Eserken Model Ne Kadar Şaşıyor? (Ortalama Sapma, MWh)", font=dict(size=15)),
        height=480,
        margin=dict(l=10, r=10, t=48, b=10),
        xaxis_title="Rüzgâr Hızı Bandı (m/s)",
        yaxis_title="Rüzgâr Yönü",
    )
    fig.update_yaxes(autorange="reversed")
    return fig


# ---------------------------------------------------------------------------
# Kart yardımcısı
# ---------------------------------------------------------------------------
def _render_kpi_cards(summary: dict, daily_df: pd.DataFrame) -> None:
    c1, c2, c3, c4, c5, c6 = st.columns(6)

    total_pred = summary.get("total_pred_mwh", np.nan)
    total_osos = summary.get("total_osos_mwh", np.nan)
    diff = summary.get("diff_mwh", np.nan)
    real = summary.get("realization_pct", np.nan)
    wmape = summary.get("wmape_pct", np.nan)
    dmape = summary.get("daily_mape_pct", np.nan)
    bias = summary.get("bias_mwh", np.nan)
    mae = summary.get("hourly_mae_mwh", np.nan)
    dmape_days = int(summary.get("daily_mape_days", 0) or 0)

    with c1:
        st.metric(
            "GÖP Tahmini (Toplam)",
            f"{_fmt(total_pred, '{:,.1f}')} MWh",
            help=(
                "Seçilen dönemde sabah 09:30'da dondurulan 1 gün öncesi (D+1) GÖP tahminlerinin "
                "toplamı. Resmi YAT/kısıntı saatleri hariç tutulduysa onlar bu toplama girmez."
            ),
        )
    with c2:
        st.metric(
            "OSOS Gerçekleşen (Toplam)",
            f"{_fmt(total_osos, '{:,.1f}')} MWh",
            help=(
                "Aynı saatler için EPİAŞ OSOS (gerçekleşen üretim) verilerinin toplamı. "
                "Tahminle eşleşen saatler üzerinden hesaplanır."
            ),
        )
    with c3:
        delta_txt = None
        if pd.notna(real):
            delta_txt = f"{real - 100.0:+.1f} puan (%100 hedefe göre)"
        st.metric(
            "Tahmin Gerçekleşme Oranı",
            f"{_fmt(real, '{:.1f}')}%",
            delta=delta_txt,
            delta_color="off",
            help=(
                "Toplam OSOS gerçekleşen üretimin toplam GÖP tahminine oranı (%100 hedef). "
                "%100'ün altı modelin gerçekleşenden fazla (yüksek) tahmin ettiğini, "
                "%100'ün üstü gerçekleşmenin tahmini aştığını (modelin eksik tahmin ettiğini) gösterir."
            ),
        )
    with c4:
        st.metric(
            "Ağırlıklı MAPE (WMAPE)",
            f"{_fmt(wmape, '{:.1f}')}%",
            help=(
                "Ana hata metriği: toplam mutlak hatanın (|Tahmin − OSOS|) toplam gerçekleşen üretime "
                "oranı. Düşük veya sıfır üretimli saatlerde klasik MAPE'nin patlamasını önler. "
                "%0'a yakın olması iyidir."
            ),
        )
    with c5:
        st.metric(
            "Günlük Ort. MAPE",
            f"{_fmt(dmape, '{:.1f}')}%",
            help=(
                "Her gün için günlük toplam tahmin ile günlük toplam gerçekleşen arasındaki yüzde hatanın "
                "ortalaması. Yalnızca günlük gerçekleşen üretimi en az 5 MWh ve en az 18 eşleşen saati olan "
                f"günler hesaba katılır (bu dönemde {dmape_days} gün)."
            ),
        )
    with c6:
        bias_dir = "—"
        if pd.notna(bias):
            if bias > 0:
                bias_dir = f"Model ortalama {abs(bias):.2f} MWh fazla tahmin ediyor"
            elif bias < 0:
                bias_dir = f"Model ortalama {abs(bias):.2f} MWh eksik tahmin ediyor"
            else:
                bias_dir = "Model ortalama sapmasız tahmin ediyor"
        st.metric(
            "Ort. Saatlik Sapma (Bias / MAE)",
            f"{_fmt_signed(bias)} MWh",
            delta=f"MAE: {_fmt(mae, '{:.2f}')} MWh",
            delta_color="off",
            help=(
                "Bias: ortalama (Tahmin − OSOS). Pozitif değer modelin ortalama fazla, negatif değer "
                "eksik tahmin ettiğini gösterir. MAE: ortalama mutlak hata büyüklüğü (yönüne bakmaz). "
                f"Özet: {bias_dir}."
            ),
        )
    st.caption(f"ℹ️ {bias_dir}.")


# ---------------------------------------------------------------------------
# Ana render
# ---------------------------------------------------------------------------
def render(**kwargs) -> None:
    _fh1, _fh2 = st.columns([7, 3])
    with _fh1:
        st.markdown(
            "<h2 class='custom-header'>📊 GÖP Tahmin Performans & KPI</h2>",
            unsafe_allow_html=True,
        )
    with _fh2:
        from navigation.sidebar import render_header_plant_selector as _hdr_sel_kpi

        _hdr_sel_kpi()

    st.markdown(
        "Sabah **09:30**'da dondurulan 1 gün öncesi (D+1 00:00–23:00) GÖP tahminleri, ertesi gün "
        "gerçekleşen **OSOS (EPİAŞ)** üretimiyle karşılaştırılır. Sayfa yalnızca kayıtlı veriyi okur; "
        "canlı meteoroloji servisine istek atmaz."
    )

    plant_id = st.session_state.get("selected_plant") or get_default_plant_id()
    if not plant_id or plant_id == "Tümü":
        st.warning("Lütfen KPI analizi için sol menüden tek bir santral seçiniz.")
        return

    is_hybrid = bool(is_saros_plant(plant_id))
    today = datetime.date.today()

    # ---------------- Filtre çubuğu ----------------
    with st.container(border=True):
        f1, f2, f3, f4 = st.columns([3.6, 2.4, 1.8, 2.0])
        with f1:
            period = st.radio(
                "Dönem",
                _PERIOD_OPTIONS,
                index=1,
                horizontal=True,
                key="gop_kpi_period",
            )
        with f2:
            if period == "Özel Tarih":
                default_start = today - datetime.timedelta(days=29)
                date_range = st.date_input(
                    "Özel tarih aralığı (hedef gün D+1)",
                    value=(default_start, today),
                    max_value=today + datetime.timedelta(days=1),
                    key="gop_kpi_custom_range",
                )
                if isinstance(date_range, (tuple, list)) and len(date_range) == 2:
                    start_date, end_date = date_range[0], date_range[1]
                elif isinstance(date_range, (tuple, list)) and len(date_range) == 1:
                    start_date, end_date = date_range[0], date_range[0]
                else:
                    start_date, end_date = date_range, date_range
            else:
                if period == "Tümü":
                    start_date, end_date = None, None
                else:
                    days_n = _PERIOD_DAYS.get(period, 30)
                    start_date = today - datetime.timedelta(days=days_n - 1)
                    end_date = today
                st.caption(
                    "Hedef gün aralığı: "
                    + (
                        "tüm kayıtlar"
                        if start_date is None or end_date is None
                        else f"{start_date.strftime('%d.%m.%Y')} – {end_date.strftime('%d.%m.%Y')}"
                    )
                )
        with f3:
            exclude_yat = st.checkbox(
                "🛡️ YAT / Kısıntı saatlerini hariç tut",
                value=True,
                key="gop_kpi_exclude_yat",
                help=(
                    "Resmi YAT/kısıntı kayıtlarıyla kesişen saatler KPI hesaplarından çıkarılır. "
                    "Kaç saatin hariç tutulduğu ekranda ayrıca belirtilir."
                ),
            )
        with f4:
            if is_hybrid:
                series_label = st.radio(
                    "Seri",
                    list(_SERIES_LABEL_TO_MODE.keys()),
                    index=0,
                    horizontal=True,
                    key="gop_kpi_series_mode",
                )
                series_mode = _SERIES_LABEL_TO_MODE[series_label]
            else:
                series_mode = "res"
                st.caption(f"Seri: **{plant_id}** · RES (Rüzgâr)")

        with st.expander("📦 Eski 4 Saatlik Arşiv Kayıtlarını Dahil Et (Geriye Dönük İnceleme)", expanded=False):
            include_legacy = st.checkbox(
                "09:30 D+1 kaydı olmayan günler için eski 00:00–20:00 arşiv slotlarını dahil et",
                value=False,
                key="gop_kpi_include_legacy",
                help=(
                    "Varsayılan kapalıdır: KPI yalnızca sabah 09:30'da dondurulan D+1 tahminleriyle hesaplanır. "
                    "Açılırsa 09:30 kaydı bulunmayan günlerde eski 4 saatlik arşiv slotları (hedefe en yakın "
                    "24 saatlik ufuk) geriye dönük inceleme için eklenir; 09:30 kaydı olan günlerde yine "
                    "yalnızca 09:30 kullanılır."
                ),
            )

    # ---------------- Veri (yalnızca servis; ağ isteği yok) ----------------
    res = build_gop_kpi_dataset(
        plant_id=plant_id,
        start_date=start_date,
        end_date=end_date,
        exclude_yat=bool(exclude_yat),
        series_mode=series_mode,
        include_legacy_slots=bool(include_legacy),
    )

    if not res.get("has_data"):
        st.info(res.get("message") or "Henüz gösterilecek veri yok.")
        if res.get("detail"):
            st.caption(f"ℹ️ {res['detail']}")
        return

    summary = res["summary"]
    daily_df = res["daily_df"]
    hourly_df = res["hourly_df"]
    dir_df = res["by_direction_df"]
    bin_df = res["by_wind_bin_df"]
    temp_df = res["by_temp_bin_df"]
    matrix = res["dir_wind_matrix"]

    if int(res.get("legacy_rows_used", 0) or 0) > 0:
        st.warning(
            f"📦 Bu görünümde {res['legacy_rows_used']} saat eski 4 saatlik arşiv slotlarından (09:30 dışı) "
            "geriye dönük inceleme amacıyla dahil edilmiştir. Ana KPI yalnızca 09:30 GÖP (D+1) kayıtlarıyla "
            "hesaplanır; karşılaştırma için bu seçeneği kapatabilirsiniz."
        )

    st.caption(
        f"📅 Eşleşen {summary['matched_days']} gün / {summary['matched_hours']} saat · "
        f"Seri: **{res.get('series_label', series_mode)}** · "
        f"YAT/kısıntı hariç tutma: **{'Açık' if exclude_yat else 'Kapalı'}**"
        + (
            f" · 🛡️ {summary['excluded_yat_hours']} saat resmi YAT/kısıntı olduğu için KPI dışı bırakıldı"
            if int(summary.get("excluded_yat_hours", 0) or 0) > 0
            else ""
        )
    )

    # ---------------- Bölüm 1: KPI kartları ----------------
    st.markdown("### 🎯 Özet Performans")
    _render_kpi_cards(summary, daily_df)

    # ---------------- Bölüm 2: Günlük karşılaştırma ----------------
    st.markdown("### 📅 Günlük Tahmin vs. Gerçekleşen")
    line_mode_label = st.radio(
        "İkincil eksen (çizgi)",
        ["Günlük Gerçekleşme Oranı (%)", "Günlük MAPE (%)"],
        index=0,
        horizontal=True,
        key="gop_kpi_daily_line_mode",
    )
    st.plotly_chart(_build_daily_combo_chart(daily_df, line_mode_label), width="stretch")

    st.markdown("#### Günlük Özet Tablosu")
    st.dataframe(_fmt_daily_table(daily_df), width="stretch", hide_index=True)

    st.markdown("#### Seçilen Günün Saatlik Detayı (00:00–23:00)")
    day_options = daily_df["target_date"].astype(str).tolist()
    selected_day = st.selectbox(
        "Günlük detay için hedef gün (D+1) seçin",
        day_options,
        index=len(day_options) - 1,
        key="gop_kpi_selected_day",
    )
    day_df = hourly_df[hourly_df["target_date"].astype(str) == str(selected_day)].copy()
    if day_df.empty:
        st.info("Seçilen gün için saatlik eşleşen kayıt bulunmuyor.")
    else:
        day_yat_excluded = int((~day_df["Included"].astype(bool)).sum())
        if day_yat_excluded > 0:
            st.caption(
                f"🛡️ Bu günde {day_yat_excluded} saat resmi YAT/kısıntı olduğu için grafik ve KPI dışında "
                "bırakıldı; ilgili saatler aşağıdaki tabloda görünür."
            )
        st.plotly_chart(_build_hourly_chart(day_df, str(selected_day)), width="stretch")
        st.dataframe(_fmt_hourly_table(day_df), width="stretch", hide_index=True)

    # ---------------- Bölüm 3: Yön ve hız kırılımları ----------------
    st.markdown("### 🧭 Rüzgâr Yönü ve Hızına Göre Model Nerede Şaşıyor?")

    has_dir = bool(summary.get("has_wind_dir")) and not dir_df.empty
    has_bin = not bin_df.empty

    left, right = st.columns(2)
    with left:
        if has_dir:
            st.plotly_chart(_build_direction_chart(dir_df), width="stretch")
        else:
            st.info(
                "ℹ️ Bu dönemdeki 09:30 GÖP kayıtlarında rüzgâr yönü bilgisi olmadığı için yön kırılımı "
                "hazırlanamadı. Yeni 09:30 çekimleri rüzgâr yönüyle birlikte kaydedildikçe bu grafik dolacaktır."
            )
    with right:
        if has_bin:
            st.plotly_chart(_build_wind_bin_chart(bin_df), width="stretch")
        else:
            st.info(
                "ℹ️ Bu dönemde rüzgâr hızı bilgisi olan eşleşmiş saat bulunmadığı için hız bandı kırılımı "
                "hazırlanamadı."
            )

    st.markdown("#### Yön × Hız Matrisi — Ortalama Sapma (Tahmin − OSOS, MWh)")
    if has_dir:
        st.plotly_chart(_build_dir_wind_heatmap(matrix), width="stretch")
        st.caption(
            "Hücredeki ilk değer ortalama sapmayı (Tahmin − OSOS, MWh) gösterir: **kırmızı** modelin fazla "
            "tahmin ettiği, **mavi** eksik tahmin ettiği hücrelerdir. Parantez içi saat sayısıdır; "
            f"{LOW_SAMPLE_HOURS} saatten az veri içeren hücreler '⚠ az örnek' olarak işaretlenir."
        )
    else:
        st.info("ℹ️ Yön ve hız bilgisi içeren yeterli saat olmadığı için yön × hız matrisi çizilemiyor.")

    st.markdown("#### Kırılım Özet Tabloları")
    t_dir, t_bin = st.columns(2)
    with t_dir:
        st.markdown("**Rüzgâr Yönüne Göre**")
        if has_dir:
            st.dataframe(
                _fmt_breakdown_table(dir_df, "Sektör", "Rüzgâr Yönü", include_wind=True),
                width="stretch",
                hide_index=True,
            )
        else:
            st.caption("Rüzgâr yönü verisi bulunmuyor.")
    with t_bin:
        st.markdown("**Rüzgâr Hızı Bandına Göre**")
        if has_bin:
            st.dataframe(
                _fmt_breakdown_table(bin_df, "Hiz_Bandi", "Rüzgâr Hızı Bandı (m/s)"),
                width="stretch",
                hide_index=True,
            )
        else:
            st.caption("Rüzgâr hızı verisi bulunmuyor.")

    if bool(summary.get("has_temp")) and temp_df is not None and not temp_df.empty:
        st.markdown("**Sıcaklık Bandına Göre**")
        st.dataframe(
            _fmt_breakdown_table(temp_df, "Sicaklik_Bandi", "Sıcaklık Bandı"),
            width="stretch",
            hide_index=True,
        )
    else:
        st.caption("ℹ️ Sıcaklık bilgisi olan eşleşmiş saat bulunmadığı için sıcaklık bandı tablosu gösterilmiyor.")
