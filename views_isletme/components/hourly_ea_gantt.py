# -*- coding: utf-8 -*-
"""
Saatlik Emre Amadelik — Türbin Bazlı Arıza / Duruş Gantt Bileşeni
=================================================================
- Modüler UI bileşeni: Veri hazırlığı `services/hourly_availability_service.py`
  içindeki `build_hourly_gantt_events_for_window` tarafından yapılır.
- Üstteki saatlik EA grafiğiyle aynı zaman penceresi, YAT koruması, hariç tutulan
  aralıklar ve renk dilini paylaşır.
- Varsayılan fare modu `dragmode="zoom"` olarak ayarlanır.
"""
from __future__ import annotations

import datetime
import re
from typing import Optional

import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

from services.hourly_availability_service import build_hourly_gantt_events_for_window
from ui.styles.theme import render_section_header

GANTT_GROUP_COLORS = {
    "Majör Duruş": "#991b1b",
    "Arıza (Fault)": "#dc2626",
    "Bakım / Operasyonel": "#f59e0b",
    "Çevresel / Hava": "#0284c7",
    "YAT / Kısıntı": "#7c3aed",
}


def extract_box_selection_range(ev_obj) -> tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]:
    """Plotly `on_select` çıktısından önce `selection['box']`, yoksa `selection['points']` X aralığını okur.

    `mode='lines'` serilerinde Plotly `points` listesini boş döndürebildiği için `box` koordinatlarını
    önceliklendirir; kategorik aylık eksendeki sayısal kutu indekslerini 1970 tarihine çevirmez.
    """
    if not ev_obj:
        return None, None
    sel = ev_obj.get("selection") if isinstance(ev_obj, dict) else getattr(ev_obj, "selection", None)
    if not sel:
        return None, None
    boxes = sel.get("box") if isinstance(sel, dict) else getattr(sel, "box", None)
    if boxes:
        xs_box: list = []
        for b in boxes:
            bx = b.get("x") if isinstance(b, dict) else getattr(b, "x", None)
            if bx:
                xs_box.extend(bx)
        if xs_box:
            dt_vals = [v for v in xs_box if not isinstance(v, (int, float, np.number))]
            if len(dt_vals) >= 2:
                parsed_b = pd.to_datetime(dt_vals, errors="coerce").dropna()
                if len(parsed_b) >= 2:
                    return parsed_b.min(), parsed_b.max()
    pts = sel.get("points") if isinstance(sel, dict) else getattr(sel, "points", None)
    if pts:
        xs_p = [p.get("x") for p in pts if isinstance(p, dict) and p.get("x") is not None]
        if xs_p:
            parsed_p = pd.to_datetime(xs_p, errors="coerce").dropna()
            if not parsed_p.empty:
                return parsed_p.min(), parsed_p.max()
    return None, None


def _natural_turbine_key(label: str) -> list:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", str(label))]


def build_daily_cutoff_timestamps(
    start_date: datetime.date,
    end_date: datetime.date,
    hour: int = 10,
    minute: int = 30,
    max_days: int = 62,
) -> tuple[list[pd.Timestamp], bool]:
    """Seçili tarih aralığındaki her gün için `HH:MM` (varsayılan 10:30 GÖP giriş saati) listesi üretir.

    Tarayıcı performansı ve grafik okunabilirliği için `max_days` (62 gün) üzerindeki aralıklarda
    çizgi üretmez ve `( [], True )` döner.
    """
    if end_date < start_date:
        return [], False
    span_days = (end_date - start_date).days + 1
    if span_days > int(max_days):
        return [], True
    days = pd.date_range(start=start_date, end=end_date, freq="D")
    ts_list = [
        pd.Timestamp(datetime.datetime.combine(d.date(), datetime.time(hour, minute, 0)))
        for d in days
    ]
    return ts_list, False


def render_turbine_downtime_gantt(
    sel_plant: str,
    start_d: datetime.date,
    end_d: datetime.date,
    include_yat: bool,
    yat_bands: Optional[list[tuple[pd.Timestamp, pd.Timestamp]]] = None,
    show_yat_bands: bool = True,
    cutoff_lines: Optional[list[pd.Timestamp]] = None,
    selected_months: Optional[list[int]] = None,
    excl_ranges: Optional[list[tuple[str, str]]] = None,
    safe_key: str = "plant",
) -> None:
    """Saatlik EA grafiğinin altında türbin bazlı arıza/duruş Gantt zaman çizelgesini çizer."""
    render_section_header("🔧 Türbin Bazlı Arıza & Duruş Zaman Çizelgesi (Gantt)")

    g_c1, g_c2, g_c3 = st.columns([0.9, 1.4, 1.4])
    with g_c1:
        min_dur = st.selectbox(
            "⏱️ Min. Duruş Süresi",
            options=[5, 15, 30, 60],
            index=1,
            format_func=lambda m: f"≥ {m} dk",
            key=f"hea_gantt_mindur_{safe_key}",
            help="Kısa anlık duruş gürültüsünü filtreler; Majör Duruşlar süreye bakılmaksızın her zaman gösterilir.",
        )

    df_gantt, meta = build_hourly_gantt_events_for_window(
        plant_id=sel_plant,
        start_date=start_d,
        end_date=end_d,
        include_yat_as_downtime=include_yat,
        min_duration_min=float(min_dur),
        max_events=800,
        excl_ranges=excl_ranges,
    )

    if df_gantt.empty:
        st.info(
            f"ℹ️ Seçili tarih aralığında (≥ {min_dur} dk) görüntülenecek türbin arıza veya duruş kaydı bulunmuyor."
        )
        return

    if selected_months:
        _gm_s = pd.to_datetime(df_gantt["Start_DT"], errors="coerce").dt.month
        _gm_e = pd.to_datetime(df_gantt["End_DT"], errors="coerce").dt.month
        df_gantt = df_gantt.loc[_gm_s.isin(selected_months) | _gm_e.isin(selected_months)].copy()
        if df_gantt.empty:
            st.info("ℹ️ Seçili aylarda görüntülenecek türbin arıza veya duruş kaydı bulunmuyor.")
            return

    all_turbs = sorted(df_gantt["Türbin"].unique().tolist(), key=_natural_turbine_key)
    all_groups = [g for g in GANTT_GROUP_COLORS if g in set(df_gantt["Grup"].unique())]

    with g_c2:
        sel_groups = st.multiselect(
            "🏷️ Duruş Grubu Filtresi",
            options=all_groups,
            default=all_groups,
            key=f"hea_gantt_grp_{safe_key}",
        )
    with g_c3:
        sel_turbs = st.multiselect(
            "🌀 Türbin Filtresi (Boş = Tümü)",
            options=all_turbs,
            default=[],
            key=f"hea_gantt_turb_{safe_key}",
        )

    df_plot = df_gantt
    if sel_groups:
        df_plot = df_plot.loc[df_plot["Grup"].isin(sel_groups)]
    if sel_turbs:
        df_plot = df_plot.loc[df_plot["Türbin"].isin(sel_turbs)]

    if df_plot.empty:
        st.info("ℹ️ Seçili grup/türbin filtresine uyan duruş kaydı yok.")
        return

    ordered_turbs = sorted(df_plot["Türbin"].unique().tolist(), key=_natural_turbine_key)

    fig_g = px.timeline(
        df_plot,
        x_start="Start_DT",
        x_end="End_DT",
        y="Türbin",
        color="Grup",
        color_discrete_map=GANTT_GROUP_COLORS,
        category_orders={"Türbin": ordered_turbs},
        custom_data=["Olay Kodu", "Açıklama", "Süre (sa)", "Süre (dk)"],
    )
    fig_g.update_traces(
        hovertemplate=(
            "<b>%{y}</b> · %{fullData.name}<br>"
            "<b>Başlangıç:</b> %{base|%d.%m.%Y %H:%M}<br>"
            "<b>Bitiş:</b> %{x|%d.%m.%Y %H:%M}<br>"
            "<b>Süre:</b> %{customdata[2]:.2f} sa (%{customdata[3]:.0f} dk)<br>"
            "<b>Kod:</b> %{customdata[0]}<br>"
            "<b>Açıklama:</b> %{customdata[1]}<extra></extra>"
        )
    )

    yat_shapes = []
    if show_yat_bands and yat_bands:
        for _ys, _ye in yat_bands:
            yat_shapes.append(
                dict(
                    type="rect",
                    xref="x",
                    yref="y domain",
                    x0=_ys,
                    x1=_ye,
                    y0=0.0,
                    y1=1.0,
                    fillcolor="rgba(124, 58, 237, 0.14)",
                    line=dict(color="rgba(124, 58, 237, 0.40)", width=1),
                    layer="below",
                )
            )

    if cutoff_lines:
        for _ct in cutoff_lines:
            yat_shapes.append(
                dict(
                    type="line",
                    xref="x",
                    yref="y domain",
                    x0=_ct,
                    x1=_ct,
                    y0=0.0,
                    y1=1.0,
                    line=dict(color="rgba(15, 118, 110, 0.55)", width=1.2, dash="dot"),
                    layer="below",
                )
            )

    chart_h = max(340, min(760, 26 * len(ordered_turbs) + 125))
    t0 = meta.get("t0")
    t1 = meta.get("t1")

    fig_g.update_layout(
        height=chart_h,
        dragmode="zoom",
        margin=dict(l=40, r=20, t=42, b=35),
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)",
        xaxis=dict(
            title="",
            range=[t0, t1] if (t0 is not None and t1 is not None) else None,
            showgrid=True,
            gridcolor="#f1f5f9",
        ),
        yaxis=dict(
            title="Türbin",
            autorange="reversed",
            showgrid=True,
            gridcolor="#f1f5f9",
        ),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5, title=""),
        shapes=yat_shapes,
    )

    st.plotly_chart(fig_g, width="stretch", key=f"hea_gantt_fig_{safe_key}")

    _note_parts = [
        f"📊 **{len(df_plot):,} duruş bloğu** · **{len(ordered_turbs)} türbin** (≥ {min_dur} dk; Majör duruşlar daima dahil)"
    ]
    if meta.get("truncated"):
        _note_parts.append(
            f"⚠️ Tarayıcı hızı için toplam {int(meta.get('total_matched') or 0):,} kaydın en uzun "
            f"{int(meta.get('shown') or 0):,} adedi gösteriliyor (daha net görünüm için süreyi veya tarih aralığını daraltın)"
        )
    st.caption(" · ".join(_note_parts))
