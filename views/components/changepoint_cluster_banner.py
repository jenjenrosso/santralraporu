# -*- coding: utf-8 -*-
"""
Eşzamanlı Çoklu-Türbin Kırılma / OEM Yazılım Müdahalesi Uyarı Bileşeni.

`services.pc_changepoint_service.analyze_plant_synchronized_clusters` çıktısını
görselleştirir:
  - Yakın tarihlerde (varsayılan <=2 gün) >=2 türbinde eşzamanlı bozulma varsa
    belirgin OEM yazılım/parametre müdahalesi uyarı kartı + Event Log (±2 gün) kanıtları.
  - Eşzamanlı iyileşmeler için kompakt pozitif bilgi şeridi.
  - Her kümeden tek tıkla "Müdahale Öncesi / Sonrası" güç eğrisi kıyaslamasına geçiş.
"""
from __future__ import annotations

import html
from typing import Any, Dict, List

import pandas as pd
import streamlit as st


def _render_cluster_detail_body(cluster: Dict[str, Any], plant_key: str, idx: int) -> None:
    """Tek bir eşzamanlı kümenin türbin tablosunu, Event Log kanıtlarını ve atlama aksiyonunu çizer."""
    c_id = str(cluster.get("cluster_id", f"c_{idx}"))
    ev_rows = cluster.get("events", [])
    if ev_rows:
        df_ev = pd.DataFrame(ev_rows).drop(columns=["_sort_date"], errors="ignore")
        col_order = [
            c
            for c in ("Türbin", "OEM", "Model", "Tarih", "Öncesi (%)", "Sonrası (%)", "Değişim (Puan)", "Güven (t)")
            if c in df_ev.columns
        ]
        st.dataframe(df_ev[col_order], width="stretch", hide_index=True)

    ev_info = cluster.get("event_evidence")
    if isinstance(ev_info, dict):
        has_sw = bool(ev_info.get("has_software_keyword"))
        summary_txt = str(ev_info.get("summary_text") or "")
        if has_sw:
            st.warning(f"📋 **Event Log Çapraz Kontrolü (±2 gün):** {summary_txt}")
        elif ev_info.get("matched_events_count", 0) > 0:
            st.info(f"📋 **Event Log Çapraz Kontrolü (±2 gün):** {summary_txt}")
        else:
            st.caption(f"📋 Event Log Çapraz Kontrolü (±2 gün): {summary_txt}")

        top_events = ev_info.get("top_events") or []
        if top_events:
            df_log = pd.DataFrame(top_events).drop(columns=["_high_kw"], errors="ignore")
            st.dataframe(df_log, width="stretch", hide_index=True)

    turbs = cluster.get("turbines") or []
    if turbs:
        jc1, jc2 = st.columns([1.6, 1.4])
        with jc1:
            pick_t = st.selectbox(
                "Öncesi / Sonrası eğrisi incelenecek küme türbini:",
                options=turbs,
                key=f"cp_cluster_jump_turb_{plant_key}_{c_id}_{idx}",
            )
        with jc2:
            st.markdown("<div style='margin-top:26px;'></div>", unsafe_allow_html=True)
            if st.button(
                f"🔄 {pick_t} — {cluster['date_range_str']} Öncesi/Sonrası Aç →",
                key=f"cp_cluster_jump_btn_{plant_key}_{c_id}_{idx}",
                width="stretch",
            ):
                # Seçilen türbinin kendi kırılma tarihini (yoksa küme başlangıcını) kullan
                t_date = cluster["start_date"]
                for row in ev_rows:
                    if str(row.get("Türbin")) == str(pick_t) and row.get("_sort_date") is not None:
                        t_date = row["_sort_date"]
                        break
                st.session_state["_pending_ba_jump"] = {
                    "turbine": str(pick_t),
                    "date": t_date,
                    "note": (
                        f"{cluster['direction_label']} ({cluster['turbine_count']} türbin · "
                        f"{cluster['date_range_str']} · Ort. {cluster['mean_delta_pct']:+.1f}p)"
                    ),
                }
                st.session_state["_pending_unified_pc_view_sel"] = "🔄 Müdahale Öncesi / Sonrası Karşılaştırması"
                st.rerun()


def render_synchronized_cluster_banners(
    cluster_res: Dict[str, Any],
    plant_id: str,
) -> None:
    """Eşzamanlı çoklu-türbin bozulma uyarı kartlarını ve iyileşme bilgi şeridini çizer."""
    if not isinstance(cluster_res, dict):
        return

    deg_clusters: List[Dict[str, Any]] = cluster_res.get("degradation_clusters") or []
    imp_clusters: List[Dict[str, Any]] = cluster_res.get("improvement_clusters") or []
    win_days = int(cluster_res.get("window_days", 2))
    min_turbs = int(cluster_res.get("min_turbines", 2))
    plant_key = "".join(ch if ch.isalnum() else "_" for ch in str(plant_id or "plant"))

    if deg_clusters:
        has_high = any(c.get("suspicion_level") == "high" for c in deg_clusters)
        border_col = "#dc2626" if has_high else "#ea580c"
        bg_grad = (
            "linear-gradient(135deg, rgba(220,38,38,0.08) 0%, rgba(234,88,12,0.06) 100%)"
            if has_high
            else "linear-gradient(135deg, rgba(234,88,12,0.08) 0%, rgba(245,158,11,0.06) 100%)"
        )
        title_col = "#991b1b" if has_high else "#9a3412"

        items_html = []
        for c in deg_clusters[:4]:
            d_range = html.escape(str(c["date_range_str"]))
            span_txt = "aynı gün" if c["span_days"] == 0 else f"{c['span_days']} gün içinde"
            turbs_str = html.escape(", ".join(c["turbines"][:10]) + ("…" if len(c["turbines"]) > 10 else ""))
            oem_txt = html.escape(str(c.get("oem_summary", "")))
            susp_txt = html.escape(str(c.get("suspicion_label", "")))
            ev_info = c.get("event_evidence") or {}
            ev_line = ""
            if isinstance(ev_info, dict) and ev_info.get("summary_text"):
                ev_esc = html.escape(str(ev_info["summary_text"]))
                ev_col = "#991b1b" if ev_info.get("has_software_keyword") else "#475569"
                ev_line = f"<div style='margin-top:4px; font-size:12px; color:{ev_col};'>📋 <b>Event Log:</b> {ev_esc}</div>"

            guard_badge = ""
            if c.get("source_mode") == "absolute_guard":
                guard_badge = (
                    "<span style='display:inline-block; margin-left:6px; background:#dbeafe; color:#1e40af; "
                    "border:1px solid #93c5fd; border-radius:999px; padding:1px 8px; font-size:11px; font-weight:600;'>"
                    "🛡️ Mutlak PC Referansından Yakalandı (Filo Geneli Kayma)</span>"
                )

            items_html.append(
                f"<div style='background:rgba(255,255,255,0.82); border:1px solid rgba(220,38,38,0.22); "
                f"border-radius:8px; padding:9px 12px; margin-top:8px;'>"
                f"<div style='display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:6px;'>"
                f"<div style='font-size:13px; color:#0f172a;'>"
                f"<b>📅 {d_range}</b> <span style='color:#64748b;'>({span_txt})</span> · "
                f"<b style='color:{border_col};'>{c['turbine_count']} türbinde eşzamanlı bozulma</b> · "
                f"Ort. <b style='color:{border_col};'>{c['mean_delta_pct']:+.2f} puan</b> "
                f"<span style='color:#64748b;'>(Medyan {c['median_delta_pct']:+.2f}p)</span>"
                f"{guard_badge}</div>"
                f"<span style='font-size:11.5px; font-weight:700; color:{title_col};'>{susp_txt}</span>"
                f"</div>"
                f"<div style='margin-top:4px; font-size:12.5px; color:#334155;'>"
                f"<b>Türbinler:</b> {turbs_str} &nbsp;·&nbsp; <b>Kapsam:</b> {oem_txt}</div>"
                f"{ev_line}</div>"
            )

        extra_note = (
            f"<div style='margin-top:6px; font-size:12px; color:#64748b;'>+ {len(deg_clusters) - 4} ek toplu bozulma kümesi aşağıdaki detay panelinde listeleniyor.</div>"
            if len(deg_clusters) > 4
            else ""
        )

        banner_html = (
            f"<div style='background:{bg_grad}; border-left:5px solid {border_col}; "
            f"border-radius:10px; padding:13px 16px; margin-bottom:10px;'>"
            f"<div style='font-size:14.5px; font-weight:800; color:{title_col};'>"
            f"🚨 Eşzamanlı Çoklu-Türbin Bozulma Uyarısı — Olası OEM Yazılım / Parametre Müdahalesi ({len(deg_clusters)} olay)"
            f"</div>"
            f"<div style='font-size:12.5px; color:#475569; margin-top:2px;'>"
            f"Aynı <b>{win_days} gün</b> penceresi içinde en az <b>{min_turbs} türbinde</b> aynı anda başlayan kalıcı güç eğrisi bozulmaları tespit edildi. "
            f"OEM yazılım/parametre güncellemesi, gürültü/yük modu veya toplu servis müdahalesi açısından incelenmesi önerilir."
            f"</div>"
            f"{''.join(items_html)}{extra_note}</div>"
        )
        st.markdown(banner_html, unsafe_allow_html=True)

        with st.expander(
            f"🔍 Toplu Bozulma Kümeleri — Türbin Detayları & Event Log Kanıtları ({len(deg_clusters)} olay)",
            expanded=False,
        ):
            for idx, c in enumerate(deg_clusters):
                if idx > 0:
                    st.markdown("---")
                st.markdown(
                    f"##### {idx + 1}. {c['date_range_str']} · **{c['turbine_count']} Türbin** "
                    f"(Ort. `{c['mean_delta_pct']:+.2f}` puan) — {c['suspicion_label']}"
                )
                st.caption(f"Kapsam: {c['oem_summary']} · Yayılım: {c['span_days']} gün")
                _render_cluster_detail_body(c, plant_key, idx)

    if imp_clusters:
        with st.expander(
            f"🟢 Eşzamanlı Toplu İyileşme Tespiti ({len(imp_clusters)} olay · ≤{win_days} gün içinde ≥{min_turbs} türbin)",
            expanded=False,
        ):
            st.caption(
                "Aynı tarih penceresinde birden fazla türbinde eşzamanlı kalıcı performans artışı tespit edildi "
                "(olası OEM yazılım/parametre iyileştirmesi veya toplu bakım/kalibrasyon)."
            )
            for idx, c in enumerate(imp_clusters):
                if idx > 0:
                    st.markdown("---")
                st.markdown(
                    f"##### {idx + 1}. {c['date_range_str']} · **{c['turbine_count']} Türbin** "
                    f"(Ort. `{c['mean_delta_pct']:+.2f}` puan) — {c['oem_summary']}"
                )
                _render_cluster_detail_body(c, f"{plant_key}_imp", idx)
