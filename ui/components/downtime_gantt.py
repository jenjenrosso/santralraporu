"""
Downtime Gantt Timeline UI Component
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu

Olay kütüğü (Event Log) duruşlarını türbin bazında yatay zaman çizelgesinde
(px.timeline) OEM, Yardımcı sistem ve Şebeke renk kodlamasıyla görselleştirir.
"""

from typing import Optional
import re
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st


def natural_sort_key(s: str):
    """Türbin kodlarını doğal sayısal sıraya göre dizer (WTG01, WTG02 ... WTG10)."""
    return [int(text) if text.isdigit() else text.lower() for text in re.split(r'(\d+)', str(s))]


def categorize_event_origin(row: pd.Series) -> str:
    """Olayın kaynağını renk grubu için etiketler (OEM, Şebeke, Yardımcı/Planlı, Diğer)."""
    cat = str(row.get('Category', '') or row.get('Kategori', '')).lower()
    info = str(row.get('Information', '') or row.get('Açıklama', '')).lower()
    comb = f"{cat} {info}"

    if any(k in comb for k in ['şebeke', 'teiaş', 'grid', 'trafo', 'kısıntı', 'curtailment', 'yat']):
        return "Şebeke / Kısıntı"
    elif any(k in comb for k in ['oem', 'vestas', 'nordex', 'ge', 'siemens', 'gamesa', 'jeneratör', 'dişli', 'kanat', 'pitch']):
        return "OEM / Mekanik-Elektrik"
    elif any(k in comb for k in ['bakım', 'planlı', 'yardımcı', 'servis', 'yağlama', 'periyodik']):
        return "Yardımcı Sistem / Bakım"
    else:
        return "Diğer Duruşlar"


def create_downtime_gantt_figure(
    df_events: pd.DataFrame,
    max_turbines: int = 30
) -> Optional[go.Figure]:
    """
    Olay kütüğü için Plotly Express timeline (Gantt) figürü oluşturur.
    """
    if df_events is None or df_events.empty:
        return None

    # Gerekli sütunları tespit et
    start_col = next((c for c in ['Start_Time', 'Time from', 'StartTime', 'Start Time'] if c in df_events.columns), None)
    end_col = next((c for c in ['End_Time', 'Time to', 'EndTime', 'End Time'] if c in df_events.columns), None)
    turb_col = next((c for c in ['Turbine', 'Turbine_ID', 'Unit', 'TurbineID'] if c in df_events.columns), None)

    if not start_col or not turb_col:
        return None

    df_plot = df_events.copy()
    df_plot['Start_DT'] = pd.to_datetime(df_plot[start_col], errors='coerce')

    if end_col and end_col in df_plot.columns:
        df_plot['End_DT'] = pd.to_datetime(df_plot[end_col], errors='coerce')
    else:
        # Bitiş sütunu yoksa süreye göre oluştur
        dur_col = next((c for c in ['Duration_Hours', 'Duration [hours]', 'Duration_Minutes'] if c in df_plot.columns), None)
        if dur_col and 'Minute' in dur_col:
            df_plot['End_DT'] = df_plot['Start_DT'] + pd.to_timedelta(df_plot[dur_col].fillna(10), unit='m')
        else:
            df_plot['End_DT'] = df_plot['Start_DT'] + pd.to_timedelta(10, unit='m')

    # NaT kayıtları temizle
    df_plot = df_plot.dropna(subset=['Start_DT', 'End_DT'])
    if df_plot.empty:
        return None

    # Bitiş tarihi başlangıçtan küçük veya eşitse en az 10 dk ekle
    invalid_mask = df_plot['End_DT'] <= df_plot['Start_DT']
    if invalid_mask.any():
        df_plot.loc[invalid_mask, 'End_DT'] = df_plot.loc[invalid_mask, 'Start_DT'] + pd.to_timedelta(10, unit='m')

    # Kategori grubu ve Açıklama
    df_plot['Kategori Grubu'] = df_plot.apply(categorize_event_origin, axis=1)
    df_plot['Türbin'] = df_plot[turb_col].astype(str)

    # Doğal sıralama
    unique_turbines = sorted(df_plot['Türbin'].unique(), key=natural_sort_key)
    if len(unique_turbines) > max_turbines:
        unique_turbines = unique_turbines[:max_turbines]
        df_plot = df_plot[df_plot['Türbin'].isin(unique_turbines)]

    color_discrete_map = {
        "OEM / Mekanik-Elektrik": "#dc2626",   # Kırmızı
        "Yardımcı Sistem / Bakım": "#f59e0b",  # Turuncu
        "Şebeke / Kısıntı": "#007BC0",         # Borusan Mavi
        "Diğer Duruşlar": "#64748b"            # Slate Gri
    }

    fig = px.timeline(
        df_plot,
        x_start="Start_DT",
        x_end="End_DT",
        y="Türbin",
        color="Kategori Grubu",
        color_discrete_map=color_discrete_map,
        category_orders={"Türbin": unique_turbines[::-1]},  # Yukarıdan aşağıya doğru sırala
        hover_data={"Start_DT": "|%d.%m.%Y %H:%M", "End_DT": "|%d.%m.%Y %H:%M", "Kategori Grubu": True}
    )

    fig.update_layout(
        title="<b>Türbin Duruş ve Arıza Zaman Çizelgesi (Gantt Çizelgesi)</b>",
        font=dict(family="Segoe UI, sans-serif", size=12),
        margin=dict(l=40, r=20, t=50, b=40),
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)",
        xaxis=dict(title="Zaman", showgrid=True, gridcolor="#f1f5f9"),
        yaxis=dict(title="Türbin", showgrid=True, gridcolor="#f1f5f9"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
    )
    return fig


def render_downtime_gantt(df_events: pd.DataFrame) -> None:
    """Downtime Gantt grafiğini sayfada gösterir."""
    fig = create_downtime_gantt_figure(df_events)
    if fig:
        st.plotly_chart(fig, width="stretch")
    else:
        st.info("ℹ️ Seçili aralıkta görselleştirilecek duruş veya arıza olayı bulunmamaktadır.")
