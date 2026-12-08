"""
Santral Yüklü Veri Özeti & Çoklu-OEM Quick View Kartları.

Kıyıköy (Gamesa + Vestas), Balabanlı (Siemens + Nordex) veya Bandırma (V90 + V112)
gibi çoklu üretici / alt-filo sahalarında üstte kompakt karşılaştırma şeridi ve
segmented control (Tümü | Üretici 1 | Üretici 2 ...) sunar; tek üreticili sahalarda
sade standart görünümü korur.
"""

from __future__ import annotations

import html
import re
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

from processing.downtime.health_matrix import get_plant_data_summary_by_group


def _fmt_dt(val: Any, with_time: bool = True) -> str:
    if val is None or pd.isna(val):
        return "—"
    try:
        ts = pd.Timestamp(val)
        return ts.strftime("%d.%m.%Y %H:%M") if with_time else ts.strftime("%d.%m.%Y")
    except Exception:
        return "—"


def _normalize_wtg(code: str) -> str:
    s = str(code).upper().replace(" ", "")
    if re.match(r"^(WTG|T)\s*\d+$", s):
        return re.sub(r"^(WTG|T)\s*(\d+)$", r"WTG\2", s)
    return s


def _render_quick_view_strip(groups: List[Dict[str, Any]], overall: Dict[str, Any]) -> None:
    """Çoklu-OEM sahalarda tüm grupların SCADA & Event güncelliğini yan yana özetler."""
    all_s_max = overall.get("scada", {}).get("max_date")
    all_e_max = overall.get("event", {}).get("max_date")
    lag_threshold = pd.Timedelta(days=2)

    cols = st.columns(len(groups))
    for col, grp in zip(cols, groups):
        s_info = grp.get("scada", {})
        e_info = grp.get("event", {})
        s_rows = int(s_info.get("rows", 0))
        e_rows = int(e_info.get("rows", 0))
        s_max = s_info.get("max_date")
        e_max = e_info.get("max_date")

        s_lag = (
            all_s_max is not None
            and s_max is not None
            and pd.notna(all_s_max)
            and pd.notna(s_max)
            and (pd.Timestamp(all_s_max) - pd.Timestamp(s_max)) > lag_threshold
        )
        e_lag = (
            all_e_max is not None
            and e_max is not None
            and pd.notna(all_e_max)
            and pd.notna(e_max)
            and (pd.Timestamp(all_e_max) - pd.Timestamp(e_max)) > lag_threshold
        )

        if s_rows == 0 and e_rows == 0:
            badge_bg, badge_fg, badge_txt = "rgba(148,163,184,0.18)", "#cbd5e1", "⚪ Veri Yok"
            border_c = "#475569"
        elif s_rows == 0 or e_rows == 0:
            missing_lbl = "SCADA Yok" if s_rows == 0 else "Event Yok"
            badge_bg, badge_fg, badge_txt = "rgba(239,68,68,0.18)", "#fca5a5", f"⚠️ {missing_lbl}"
            border_c = "#ef4444"
        elif s_lag and e_lag:
            badge_bg, badge_fg, badge_txt = "rgba(245,158,11,0.22)", "#fcd34d", "⚠️ SCADA & Event Geride"
            border_c = "#f59e0b"
        elif s_lag:
            badge_bg, badge_fg, badge_txt = "rgba(245,158,11,0.22)", "#fcd34d", "⚠️ SCADA Geride"
            border_c = "#f59e0b"
        elif e_lag:
            badge_bg, badge_fg, badge_txt = "rgba(245,158,11,0.22)", "#fcd34d", "⚠️ Event Geride"
            border_c = "#f59e0b"
        else:
            badge_bg, badge_fg, badge_txt = "rgba(34,197,94,0.18)", "#86efac", "✅ Güncel"
            border_c = "#22c55e"

        s_range = (
            f"{_fmt_dt(s_info.get('min_date'), False)} – {_fmt_dt(s_max, False)}"
            if s_rows > 0
            else "Yüklü değil"
        )
        e_range = (
            f"{_fmt_dt(e_info.get('min_date'), False)} – {_fmt_dt(e_max, False)}"
            if e_rows > 0
            else "Yüklü değil"
        )
        s_meta = f"{s_rows:,} satır · {len(s_info.get('tags', []))} tag" if s_rows > 0 else "—"
        e_meta = f"{e_rows:,} kayıt" if e_rows > 0 else "—"

        title_esc = html.escape(str(grp.get("short_label", grp.get("group_key", ""))))
        range_esc = html.escape(str(grp.get("turbine_range", "")))
        n_exp = len(grp.get("expected_turbines", []))

        with col:
            st.markdown(
                f"""
                <div style='background: linear-gradient(135deg, #0f172a, #1e293b);
                            border: 1px solid rgba(148,163,184,0.22);
                            border-left: 4px solid {border_c};
                            border-radius: 10px; padding: 12px 14px; margin-bottom: 10px;'>
                    <div style='display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:8px;'>
                        <div style='color:#f8fafc; font-weight:700; font-size:14px;'>
                            {title_esc}
                            <span style='color:#94a3b8; font-weight:500; font-size:12px;'>({n_exp} türbin · {range_esc})</span>
                        </div>
                        <span style='background:{badge_bg}; color:{badge_fg}; border-radius:999px;
                                     padding:2px 9px; font-size:11px; font-weight:600; white-space:nowrap;'>
                            {badge_txt}
                        </span>
                    </div>
                    <div style='display:flex; justify-content:space-between; font-size:12px; color:#cbd5e1; margin-bottom:3px;'>
                        <span>📊 <b>SCADA:</b> {s_range}</span>
                        <span style='color:#94a3b8;'>{s_meta}</span>
                    </div>
                    <div style='display:flex; justify-content:space-between; font-size:12px; color:#cbd5e1;'>
                        <span>📋 <b>Event:</b> {e_range}</span>
                        <span style='color:#94a3b8;'>{e_meta}</span>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )


def _select_fleet_scope(
    safe_plant: str,
    groups: List[Dict[str, Any]],
    overall: Dict[str, Any],
) -> str:
    """Çoklu-OEM sahalarda segmented_control (veya yatay radio fallback) çizer."""
    total_exp = len(overall.get("expected_turbines", [])) or len(overall.get("scada", {}).get("turbines", []))
    options = ["ALL"] + [g["group_key"] for g in groups]
    label_map = {"ALL": f"🌐 Tümü ({total_exp})"}
    for g in groups:
        n_t = len(g.get("expected_turbines", []))
        label_map[g["group_key"]] = f"{g.get('short_label', g['group_key'])} ({n_t})"

    widget_key = f"plant_data_summary_scope_{safe_plant}"
    if hasattr(st, "segmented_control"):
        chosen = st.segmented_control(
            "Üretici / Alt-Filo Görünümü",
            options=options,
            default="ALL",
            format_func=lambda k: label_map.get(k, str(k)),
            key=widget_key,
            label_visibility="collapsed",
        )
    else:
        chosen = st.radio(
            "Üretici / Alt-Filo Görünümü",
            options=options,
            index=0,
            format_func=lambda k: label_map.get(k, str(k)),
            horizontal=True,
            key=widget_key,
            label_visibility="collapsed",
        )
    return chosen if chosen in label_map else "ALL"


def render_plant_data_summary_section(
    active_plant: str,
    safe_plant: str,
    scada_fp: str,
    event_fp: str,
    has_scada: bool,
    has_event: bool,
) -> None:
    """
    'Yüklü Verilerin Tarih Aralığı ve Detayları' bölümünü render eder.
    Çoklu-OEM/alt-filo sahalarda Quick View karşılaştırma şeridi + Segmented Bar ekler.
    """
    if not has_scada and not has_event:
        st.info(
            f"ℹ️ **'{active_plant}'** sahası için kayıtlı SCADA veya Event Log verisi bulunmuyor. "
            "Yukarıdaki Veri Yükleme Merkezinden 10 dk SCADA dosyasını ve ham OEM arıza logunu yükleyebilirsiniz."
        )
        return

    summary = get_plant_data_summary_by_group(active_plant, scada_fp, event_fp)
    groups: List[Dict[str, Any]] = summary.get("groups", [])
    overall: Dict[str, Any] = summary.get("all", {})

    selected_key = "ALL"
    if len(groups) > 1:
        _render_quick_view_strip(groups, overall)
        selected_key = _select_fleet_scope(safe_plant, groups, overall)
        st.markdown("<div style='margin-bottom: 8px;'></div>", unsafe_allow_html=True)

    active_entry = overall if selected_key == "ALL" else summary.get("by_key", {}).get(selected_key, overall)
    scope_badge_html = ""
    if selected_key != "ALL":
        b_lbl = html.escape(str(active_entry.get("short_label", selected_key)))
        scope_badge_html = (
            f"<span style='display:inline-block; margin-left:8px; background:rgba(255,255,255,0.14); "
            f"border:1px solid rgba(255,255,255,0.25); border-radius:999px; padding:2px 10px; "
            f"font-size:11px; font-weight:600; vertical-align:middle; color:#f8fafc;'>{b_lbl}</span>"
        )

    scada_info = active_entry.get("scada", {})
    event_info = active_entry.get("event", {})
    expected_turbs = active_entry.get("expected_turbines", [])

    col_d1, col_d2 = st.columns(2)

    with col_d1:
        s_rows = int(scada_info.get("rows", 0))
        if s_rows > 0:
            turbine_list = scada_info.get("turbines") or expected_turbs
            turbine_count = len(turbine_list) if turbine_list else "?"
            tag_list = scada_info.get("tags") or []
            tag_count = len(tag_list)
            tag_html = "".join(
                f"<span style='display:inline-block;background:rgba(0,123,192,0.2);"
                f"border:1px solid rgba(0,195,255,0.3);border-radius:6px;padding:3px 8px;"
                f"margin:2px 3px;font-size:11px;color:#00c3ff;'>{i + 1}. {html.escape(str(tag))}</span>"
                for i, tag in enumerate(tag_list)
            )
            tag_caption = (
                "📡 Bu Üreticide Dolu Tag Listesi:"
                if selected_key != "ALL"
                else "📡 Çekilen Tag Listesi:"
            )

            st.markdown(
                f"""
        <div style='background: linear-gradient(135deg, #0c1e3c, #163a6a); border-radius: 12px; padding: 20px; border-left: 4px solid #007BC0;'>
        <h4 style='color: #ffffff; margin: 0 0 12px 0;'>📊 10 Dakikalık SCADA Verileri{scope_badge_html}</h4>
        <table style='width: 100%; color: #e2e8f0; font-size: 14px;'>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Başlangıç Tarihi:</td><td style='text-align: right; font-weight: 600;'>{_fmt_dt(scada_info.get('min_date'))}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Bitiş Tarihi:</td><td style='text-align: right; font-weight: 600;'>{_fmt_dt(scada_info.get('max_date'))}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Toplam Satır:</td><td style='text-align: right; font-weight: 600;'>{s_rows:,}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Türbin Sayısı:</td><td style='text-align: right; font-weight: 600;'>{turbine_count}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Türbinler:</td><td style='text-align: right; font-weight: 600; font-size: 12px;'>{', '.join(turbine_list)}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Çekilen Tag Sayısı:</td><td style='text-align: right; font-weight: 600;'>{tag_count}</td></tr>
        </table>
        <div style='margin-top: 10px; padding-top: 10px; border-top: 1px solid rgba(0,195,255,0.15);'>
        <p style='color: #94a3b8; font-size: 12px; margin-bottom: 6px;'>{tag_caption}</p>
        {tag_html}
        </div>
        </div>
        """,
                unsafe_allow_html=True,
            )
        else:
            scope_lbl = active_entry.get("short_label", active_plant) if selected_key != "ALL" else active_plant
            st.info(f"'{scope_lbl}' için SCADA verisi henüz yüklenmedi.")

    with col_d2:
        e_rows = int(event_info.get("rows", 0))
        if e_rows > 0:
            ev_turbine_list = event_info.get("turbines") or []
            ev_turbine_count = len(ev_turbine_list) if ev_turbine_list else "?"

            st.markdown(
                f"""
        <div style='background: linear-gradient(135deg, #2d1a08, #5c3a11); border-radius: 12px; padding: 20px; border-left: 4px solid #F47B20;'>
        <h4 style='color: #ffffff; margin: 0 0 12px 0;'>📋 Event Log (Olay Kayıtları){scope_badge_html}</h4>
        <table style='width: 100%; color: #e2e8f0; font-size: 14px;'>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Başlangıç Tarihi:</td><td style='text-align: right; font-weight: 600;'>{_fmt_dt(event_info.get('min_date'))}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Bitiş Tarihi:</td><td style='text-align: right; font-weight: 600;'>{_fmt_dt(event_info.get('max_date'))}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Toplam Kayıt:</td><td style='text-align: right; font-weight: 600;'>{e_rows:,}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Türbin Sayısı:</td><td style='text-align: right; font-weight: 600;'>{ev_turbine_count}</td></tr>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Türbinler:</td><td style='text-align: right; font-weight: 600; font-size: 12px;'>{', '.join(ev_turbine_list)}</td></tr>
        </table>
        </div>
        """,
                unsafe_allow_html=True,
            )
        else:
            scope_lbl = active_entry.get("short_label", active_plant) if selected_key != "ALL" else active_plant
            st.info(f"'{scope_lbl}' için Event Log verisi henüz yüklenmedi.")

        # ---------- POWER CURVE EŞLEŞME DURUMU ----------
        st.markdown("<br>", unsafe_allow_html=True)
        try:
            _pc_all = st.session_state.get("pc_mapping_all") or {}
            _pc_curves = st.session_state.get("pc_curves") or {}
            _pc_map = _pc_all.get(active_plant, {}) if isinstance(_pc_all, dict) else {}
            if not _pc_map:
                from loaders.metadata_loader import load_power_curve_master as _lpcm

                _m_all, _c_all = _lpcm()
                _pc_map = _m_all.get(active_plant, {})
                if not _pc_curves:
                    _pc_curves = _c_all or {}

            _norm_map = {_normalize_wtg(k): v for k, v in (_pc_map or {}).items()}
            if selected_key != "ALL":
                _scope = list(expected_turbs) or list(scada_info.get("turbines") or [])
            else:
                _scope = list(scada_info.get("turbines") or []) or list(expected_turbs) or sorted((_pc_map or {}).keys())

            _ok_n = 0
            _pc_html = ""
            for _t in _scope:
                _tn = _normalize_wtg(_t)
                _pc = _norm_map.get(_tn)
                if _pc:
                    _ok_n += 1
                    _curve_ok = (not _pc_curves) or (str(_pc) in _pc_curves)
                    _icon = "✅" if _curve_ok else "⚠️"
                    _pc_html += (
                        f"<span style='display:inline-block;background:rgba(34,197,94,0.15);"
                        f"border:1px solid rgba(34,197,94,0.4);border-radius:6px;padding:3px 8px;"
                        f"margin:2px 3px;font-size:11px;color:#4ade80;'>{_icon} {html.escape(str(_t))} → {html.escape(str(_pc))}</span>"
                    )
                else:
                    _pc_html += (
                        f"<span style='display:inline-block;background:rgba(239,68,68,0.15);"
                        f"border:1px solid rgba(239,68,68,0.4);border-radius:6px;padding:3px 8px;"
                        f"margin:2px 3px;font-size:11px;color:#f87171;'>❌ {html.escape(str(_t))} → eşleşme yok</span>"
                    )
            if not _scope:
                _pc_html = "<p style='color: #94a3b8; font-size: 12px;'>Bu kapsam için türbin bulunamadı.</p>"

            st.markdown(
                f"""
        <div style='background: linear-gradient(135deg, #052e1b, #0b5c36); border-radius: 12px; padding: 20px; border-left: 4px solid #22C55E;'>
        <h4 style='color: #ffffff; margin: 0 0 12px 0;'>📈 Power Curve Eşleşmesi{scope_badge_html}</h4>
        <table style='width: 100%; color: #e2e8f0; font-size: 14px;'>
        <tr><td style='padding: 5px 0; color: #94a3b8;'>Eşleşen Türbin:</td><td style='text-align: right; font-weight: 600;'>{_ok_n}/{len(_scope)}</td></tr>
        </table>
        <div style='margin-top: 10px; padding-top: 10px; border-top: 1px solid rgba(34,197,94,0.2);'>
        {_pc_html}
        </div>
        </div>
        """,
                unsafe_allow_html=True,
            )
        except Exception as _ex_pc:
            st.warning(f"Power Curve eşleşmesi okunamadı: {_ex_pc}")
