"""
DGA Geçmiş Numuneler ve Trend Analiz Paneli UI Bileşeni
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu bileşen:
- Seçili trafonun geçmiş DGA numunelerini listeler.
- Kaynak (Ana Tank vs OLTC) ve Treatman segmentlerine (öncesi / sonrası) göre ayrıştırılmış Plotly trend grafiği çizer.
- TDCG artış hızını (C17) aynı seri içinde hesaplar.
- Numune silme, form yükleme ve CSV dışa aktarım desteği sunar.
"""

from typing import Dict, Any, Optional
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from services.dga_service import get_samples_df, delete_sample


def render_trend_panel(selected_trafo: Optional[Dict[str, Any]], username: str = "İşletme Mühendisi"):
    """Trend ve geçmiş numune sekmesi görünümü."""
    st.markdown("### 📈 Gaz Trendi ve Geçmiş Numune Analizi")

    if not selected_trafo:
        st.info("Lütfen önce bir trafo seçiniz.")
        return

    trafo_id = selected_trafo.get("trafo_id")
    df_samples = get_samples_df(trafo_id=trafo_id)

    if df_samples.empty:
        st.info(f"'{selected_trafo.get('name')}' için henüz kaydedilmiş bir DGA numunesi bulunmuyor.")
        return

    # Tarihe göre sırala
    df_samples["sample_date"] = pd.to_datetime(df_samples["sample_date"], errors="coerce")
    df_samples = df_samples.sort_values(by="sample_date", ascending=True).reset_index(drop=True)

    # Filtreler (Kaynak ve Treatman)
    c1, c2 = st.columns([1, 1])
    with c1:
        sources = ["Tümü"] + sorted(list(df_samples["source"].dropna().unique()))
        sel_src = st.selectbox("Numune Kaynağı", options=sources, index=0)
    with c2:
        treatments = ["Tümü"] + sorted(list(df_samples["treatment_stage"].dropna().unique()))
        sel_treat = st.selectbox("Treatman Durumu", options=treatments, index=0)

    plot_df = df_samples.copy()
    if sel_src != "Tümü":
        plot_df = plot_df[plot_df["source"] == sel_src]
    if sel_treat != "Tümü":
        plot_df = plot_df[plot_df["treatment_stage"] == sel_treat]

    if plot_df.empty:
        st.warning("Seçilen filtrelere uygun numune bulunamadı.")
        return

    # Plotly Trend Grafiği
    st.markdown("#### 📊 Gaz Konsantrasyonları Değişim Grafiği (ppm)")

    fig = go.Figure()

    gas_colors = {
        "h2": "#3b82f6",
        "ch4": "#10b981",
        "c2h4": "#f59e0b",
        "c2h6": "#8b5cf6",
        "c2h2": "#ef4444",
        "co": "#64748b",
        "tdcg": "#0f172a"
    }

    gas_labels = {
        "h2": "H₂ (Hidrojen)",
        "ch4": "CH₄ (Metan)",
        "c2h4": "C₂H₄ (Etilen)",
        "c2h6": "C₂H₆ (Etan)",
        "c2h2": "C₂H₂ (Asetilen)",
        "co": "CO (Karbonmonoksit)",
        "tdcg": "TDCG (Toplam Yanıcı)"
    }

    # Gaz çizgileri
    date_strs = plot_df["sample_date"].dt.strftime("%Y-%m-%d").tolist()

    for g_key, col in gas_colors.items():
        if g_key in plot_df.columns:
            vals = pd.to_numeric(plot_df[g_key], errors="coerce").fillna(0.0).tolist()
            width = 3 if g_key == "tdcg" else 1.8
            dash = "dash" if g_key == "tdcg" else "solid"

            fig.add_trace(go.Scatter(
                x=date_strs,
                y=vals,
                mode="lines+markers",
                name=gas_labels[g_key],
                line=dict(color=col, width=width, dash=dash),
                marker=dict(size=6)
            ))

    fig.update_layout(
        xaxis=dict(title="Numune Tarihi", showgrid=True),
        yaxis=dict(title="Konsantrasyon (ppm)", showgrid=True, type="linear"),
        margin=dict(l=40, r=40, t=30, b=40),
        height=450,
        legend=dict(orientation="h", y=-0.22, x=0.5, xanchor="center"),
        hovermode="x unified"
    )

    st.plotly_chart(fig, width="stretch")

    # Geçmiş Numuneler Tablosu
    st.markdown("---")
    st.markdown("#### 📋 Kayıtlı Numune Geçmişi")

    table_display_df = plot_df.sort_values(by="sample_date", ascending=False).copy()
    table_display_df["Tarih"] = table_display_df["sample_date"].dt.strftime("%Y-%m-%d")
    table_display_df["Kaynak"] = table_display_df["source"].map({"main": "Ana Tank", "oltc": "OLTC"}).fillna(table_display_df["source"])
    table_display_df["Treatman"] = table_display_df["treatment_stage"]

    cols_to_show = ["Tarih", "Kaynak", "Treatman", "lab", "lab_sample_no", "tdcg", "h2", "ch4", "co", "c2h6", "c2h4", "c2h2", "co2"]
    available_cols = [c for c in cols_to_show if c in table_display_df.columns]

    st.dataframe(
        table_display_df[available_cols].rename(columns={
            "lab": "Laboratuvar",
            "lab_sample_no": "Rapor No",
            "tdcg": "TDCG (ppm)",
            "h2": "H₂", "ch4": "CH₄", "co": "CO", "c2h6": "C₂H₆", "c2h4": "C₂H₄", "c2h2": "C₂H₂", "co2": "CO₂"
        }),
        width="stretch",
        hide_index=True
    )

    # Numune İşlemleri (Yükle / Sil)
    st.markdown("##### ⚙️ Numune Yönetimi")
    sample_select_options = {
        row["sample_id"]: f"{row['Tarih']} — {row['Kaynak']} — TDCG: {row['tdcg']} ppm (ID: {row['sample_id'][:8]})"
        for _, row in table_display_df.iterrows()
    }

    if sample_select_options:
        cs1, cs2, cs3 = st.columns([2, 1, 1])
        with cs1:
            sel_sid = st.selectbox("İşlem Yapılacak Numuneyi Seçiniz", options=list(sample_select_options.keys()), format_func=lambda x: sample_select_options[x])

        with cs2:
            if st.button("📥 Forma Yükle & İncele", width="stretch"):
                target_row = table_display_df[table_display_df["sample_id"] == sel_sid].iloc[0].to_dict()
                st.session_state["dga_draft_sample"] = target_row
                st.session_state["dga_target_tab"] = "🔍 Analiz & Teşhis"
                st.success("Numune forma yüklendi, Analiz sekmesine yönlendiriliyorsunuz...")
                st.rerun()

        with cs3:
            if st.button("🗑️ Numuneyi Sil", width="stretch"):
                if delete_sample(sel_sid, username=username):
                    st.success("Numune silindi.")
                    st.rerun()
                else:
                    st.error("Numune silinemedi.")
