"""
Şalt Sahası & ENH Arıza / Bakım — Yönetici Analitik & 2×2 Grafik Panosu
"""
from __future__ import annotations

import datetime
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

MONTHS_TR = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]
DONUT_PALETTE = ["#dc2626", "#007BC0", "#0F2D59", "#F47B20", "#10b981", "#7c3aed", "#64748b"]


def enrich_substation_df(df_all: pd.DataFrame, now_dt: datetime.datetime) -> pd.DataFrame:
    if df_all.empty:
        return df_all.copy()
    df = df_all.copy()
    s_dt = pd.to_datetime(df["start_ts"], errors="coerce")
    e_dt = pd.to_datetime(df["end_ts"], errors="coerce")
    is_open = df["is_ongoing"].fillna(0).astype(int) == 1
    eff_end = e_dt.where(~is_open, pd.Timestamp(now_dt))
    dur_h = ((eff_end - s_dt).dt.total_seconds() / 3600.0).clip(lower=0.0)
    df["start_dt"] = s_dt
    df["eff_end_dt"] = eff_end
    df["eff_hours"] = dur_h.fillna(df["duration_hours"].fillna(0.0))
    df["year"] = s_dt.dt.year.fillna(0).astype(int)
    df["month"] = s_dt.dt.month.fillna(0).astype(int)
    return df


def render_substation_analytics(df_view: pd.DataFrame) -> None:
    if df_view.empty:
        return

    with st.expander("📊 Şalt & ENH Analitik Panosu — Yıllık Trend, Kategori, Mevsimsellik & En Uzun Kesintiler", expanded=True):
        metric_lbl = st.radio(
            "Grafik Ölçütü:",
            ["Adet (Kesinti Sayısı)", "Toplam Süre (Saat)"],
            horizontal=True,
            key="sub_an_metric_radio",
        )
        is_hours = (metric_lbl == "Toplam Süre (Saat)")
        m_unit = "sa" if is_hours else "adet"
        m_fmt = ",.1f" if is_hours else ",.0f"

        def _agg_planned(df_in: pd.DataFrame, group_col: str) -> pd.DataFrame:
            if is_hours:
                piv = df_in.pivot_table(index=group_col, columns="planned_type", values="eff_hours", aggfunc="sum", fill_value=0.0)
            else:
                piv = df_in.pivot_table(index=group_col, columns="planned_type", values="id", aggfunc="count", fill_value=0.0)
            for col in ("Plansız Arıza / Açma", "Planlı Bakım / Çalışma"):
                if col not in piv.columns:
                    piv[col] = 0.0
            piv["_total"] = piv["Plansız Arıza / Açma"] + piv["Planlı Bakım / Çalışma"]
            return piv

        r1c1, r1c2 = st.columns(2)

        # 1. Yıllık Kesinti Trendi (Stacked: Plansız vs Planlı)
        with r1c1:
            df_yr = df_view[df_view["year"] > 0]
            piv_yr = _agg_planned(df_yr, "year").sort_index(ascending=True)
            yr_lbls = [str(int(y)) for y in piv_yr.index]
            fig_yr = go.Figure()
            fig_yr.add_trace(go.Bar(
                x=yr_lbls,
                y=piv_yr["Plansız Arıza / Açma"].tolist(),
                name="Plansız Arıza / Açma",
                marker_color="#dc2626",
                hovertemplate=f"<b>%{{x}}</b><br>Plansız Arıza: <b>%{{y:{m_fmt}}} {m_unit}</b><extra></extra>",
            ))
            fig_yr.add_trace(go.Bar(
                x=yr_lbls,
                y=piv_yr["Planlı Bakım / Çalışma"].tolist(),
                name="Planlı Bakım / Çalışma",
                marker_color="#007BC0",
                hovertemplate=f"<b>%{{x}}</b><br>Planlı Bakım: <b>%{{y:{m_fmt}}} {m_unit}</b><extra></extra>",
            ))
            fig_yr.update_layout(
                title=dict(text=f"<b>📈 Yıllık Şalt & ENH Kesinti Trendi ({m_unit})</b>", font=dict(size=14, color="#0f172a")),
                barmode="stack",
                height=300,
                margin=dict(l=10, r=15, t=42, b=30),
                xaxis=dict(title="Yıl", type="category"),
                yaxis=dict(title=m_unit, gridcolor="#e2e8f0"),
                legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1, font=dict(size=11)),
                plot_bgcolor="#ffffff",
                paper_bgcolor="#ffffff",
            )
            st.plotly_chart(fig_yr, width="stretch", key="sub_chart_yearly")

        # 2. Kategori Dağılımı (Donut)
        with r1c2:
            if is_hours:
                s_cat = df_view.groupby("event_category")["eff_hours"].sum().sort_values(ascending=False)
            else:
                s_cat = df_view.groupby("event_category").size().astype(float).sort_values(ascending=False)
            tot_val = float(s_cat.sum())
            fig_cat = go.Figure(go.Pie(
                labels=s_cat.index.tolist(),
                values=[float(v) for v in s_cat.values],
                hole=0.52,
                marker=dict(colors=DONUT_PALETTE[: len(s_cat)]),
                textinfo="percent",
                textposition="inside",
                insidetextorientation="horizontal",
                textfont=dict(size=11, color="#ffffff"),
                hovertemplate=f"<b>%{{label}}</b><br>{metric_lbl}: <b>%{{value:{m_fmt}}} {m_unit}</b><br>Pay: <b>%{{percent}}</b><extra></extra>",
            ))
            fig_cat.update_layout(
                title=dict(text=f"<b>🏷️ Kesinti Kategorisi Dağılımı ({m_unit})</b>", font=dict(size=14, color="#0f172a")),
                annotations=[dict(
                    text=f"<b>{tot_val:{m_fmt}}</b><br><span style='font-size:10px;color:#64748b;'>{m_unit}</span>",
                    x=0.5, y=0.5, showarrow=False, font=dict(size=13, color="#0f172a"),
                )],
                height=300,
                margin=dict(l=10, r=10, t=42, b=20),
                legend=dict(orientation="v", yanchor="middle", y=0.5, xanchor="left", x=1.02, font=dict(size=10.5)),
                paper_bgcolor="#ffffff",
            )
            st.plotly_chart(fig_cat, width="stretch", key="sub_chart_category")

        r2c1, r2c2 = st.columns(2)

        # 3. Aylık Mevsimsellik Dağılımı (Ocak - Aralık)
        with r2c1:
            df_m = df_view[df_view["month"].between(1, 12)]
            piv_m = _agg_planned(df_m, "month").reindex(range(1, 13), fill_value=0.0)
            fig_m = go.Figure()
            fig_m.add_trace(go.Bar(
                x=MONTHS_TR,
                y=piv_m["Plansız Arıza / Açma"].tolist(),
                name="Plansız Arıza / Açma",
                marker_color="#dc2626",
                hovertemplate=f"<b>%{{x}}</b><br>Plansız Arıza: <b>%{{y:{m_fmt}}} {m_unit}</b><extra></extra>",
            ))
            fig_m.add_trace(go.Bar(
                x=MONTHS_TR,
                y=piv_m["Planlı Bakım / Çalışma"].tolist(),
                name="Planlı Bakım / Çalışma",
                marker_color="#007BC0",
                hovertemplate=f"<b>%{{x}}</b><br>Planlı Bakım: <b>%{{y:{m_fmt}}} {m_unit}</b><extra></extra>",
            ))
            fig_m.update_layout(
                title=dict(text=f"<b>📅 Aylık Mevsimsellik Dağılımı ({m_unit})</b>", font=dict(size=14, color="#0f172a")),
                barmode="stack",
                height=300,
                margin=dict(l=10, r=15, t=42, b=30),
                xaxis=dict(title="Ay"),
                yaxis=dict(title=m_unit, gridcolor="#e2e8f0"),
                legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1, font=dict(size=11)),
                plot_bgcolor="#ffffff",
                paper_bgcolor="#ffffff",
            )
            st.plotly_chart(fig_m, width="stretch", key="sub_chart_monthly")

        # 4. En Uzun Süren İlk 10 Kesinti (Top 10)
        with r2c2:
            top10 = df_view.sort_values("eff_hours", ascending=False).head(10).sort_values("eff_hours", ascending=True)
            y_lbls = [
                f"{r['start_dt'].strftime('%d.%m.%Y')} · {str(r['description'])[:28]}{'…' if len(str(r['description'])) > 28 else ''}"
                if pd.notna(r["start_dt"])
                else str(r["description"])[:32]
                for _, r in top10.iterrows()
            ]
            bar_cols = ["#dc2626" if str(r["planned_type"]).startswith("Plansız") else "#007BC0" for _, r in top10.iterrows()]
            fig_top = go.Figure(go.Bar(
                y=y_lbls,
                x=top10["eff_hours"].tolist(),
                orientation="h",
                marker_color=bar_cols,
                text=[f" {v:,.1f} sa" for v in top10["eff_hours"]],
                textposition="outside",
                textfont=dict(size=10, color="#334155"),
                customdata=top10[["plant_id", "event_category", "description"]].values,
                hovertemplate=(
                    "<b>%{customdata[0]}</b><br>"
                    "Kategori: %{customdata[1]}<br>"
                    "Süre: <b>%{x:,.1f} saat</b><br>"
                    "Açıklama: %{customdata[2]}<extra></extra>"
                ),
            ))
            max_h = float(top10["eff_hours"].max()) if not top10.empty else 1.0
            fig_top.update_layout(
                title=dict(text="<b>⏱️ En Uzun Süren İlk 10 Kesinti (Saat)</b>", font=dict(size=14, color="#0f172a")),
                height=300,
                margin=dict(l=10, r=25, t=42, b=30),
                xaxis=dict(title="Saat", range=[0, max_h * 1.25 if max_h > 0 else 1.0], gridcolor="#e2e8f0"),
                yaxis=dict(automargin=True, tickfont=dict(size=10)),
                showlegend=False,
                plot_bgcolor="#ffffff",
                paper_bgcolor="#ffffff",
            )
            st.plotly_chart(fig_top, width="stretch", key="sub_chart_top10")
