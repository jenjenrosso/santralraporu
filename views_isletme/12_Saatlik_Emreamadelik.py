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

import calendar
import datetime
import io
import logging
from typing import Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

from calculators.hourly_availability import (
    apply_low_wind_downtime_exemption,
    parse_gop_excel_dataframe,
)
from config.plant_registry import list_plants
from services.hourly_availability_service import (
    build_forecast_error_analysis,
    build_forecast_error_excel_bytes,
    build_hourly_availability_excel_bytes,
    build_hourly_availability_report,
    get_plant_event_date_bounds,
    load_curtailment_intervals_for_window,
    load_scada_hourly_wind_for_plant,
    resolve_plant_turbine_count,
)
from theme import (
    inject_corporate_css,
    render_horizontal_tabs,
    render_metric_card,
    render_section_header,
)

from views_isletme.components.hourly_ea_gantt import (
    build_daily_cutoff_timestamps,
    extract_box_selection_range as _extract_box_selection_range,
    render_turbine_downtime_gantt,
)
from views_isletme.components.hourly_ea_monthly_table import render_monthly_kpi_summary_section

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

    # ── 1. SANTRAL, TARİH & GÖP EXCEL YÜKLEME (KOMPAKT 2-SÜTUN DÜZEN) ──
    col_left, col_right = st.columns([1.85, 1.35])
    with col_left:
        r1_c1, r1_c2 = st.columns([1.15, 1.0])
        with r1_c1:
            if len(auth_plants) == 1:
                sel_plant = auth_plants[0]
                st.selectbox("🏭 Santral:", options=auth_plants, index=0, disabled=True, key="hea_plant_locked")
            else:
                sel_plant = st.selectbox("🏭 Santral:", options=auth_plants, index=0, key="hea_plant_sel")
        with r1_c2:
            if "hea_mode_sel" not in st.session_state:
                st.session_state["hea_mode_sel"] = "Utility EA (YAT Hariç)"
            if "hea_excl_yat_cb" not in st.session_state:
                st.session_state["hea_excl_yat_cb"] = st.session_state["hea_mode_sel"] == "Utility EA (YAT Hariç)"

            def _sync_mode_to_cb() -> None:
                st.session_state["hea_excl_yat_cb"] = st.session_state.get("hea_mode_sel") == "Utility EA (YAT Hariç)"

            ea_mode = st.selectbox(
                "📐 Hesap Modu:",
                ["Utility EA (YAT Hariç)", "Tüm Duruşlar (YAT Dahil)"],
                key="hea_mode_sel",
                on_change=_sync_mode_to_cb,
                help="Utility EA yalnızca gerçek arıza/bakım/majör/çevresel duruşları düşer; harici YAT/TEİAŞ talimatlarını düşmez.",
            )
            include_yat = ea_mode == "Tüm Duruşlar (YAT Dahil)"

    total_turbs = resolve_plant_turbine_count(sel_plant)
    ev_min, ev_max = get_plant_event_date_bounds(sel_plant)
    fallback_gop: Optional[float] = float(total_turbs)

    with col_right:
        gop_file = st.file_uploader(
            "📤 GÖP Excel / CSV Yükle (`[PowerDate] | PowerHour | GÖP Türbin | [Tahmin] | [WindSpeed]`)",
            type=["xlsx", "xls", "csv"],
            key=f"hea_gop_up_{sel_plant}",
            help=(
                "Power BI çıktısı birebir desteklenir (A1 hücresi boş olsa da tarih tanınır). "
                "Örn: '1 Ocak 2026 Perşembe' | '00:00:00' | 25 | 9,637 | 5,17."
            ),
        )

    df_gop, gop_warns = _parse_uploaded_gop(gop_file)

    # ── 2. TARİH ARALIĞI (SOL SÜTUNUN 2. SATIRI — BOŞLUKSUZ) ──
    today_d = datetime.date.today()
    if df_gop is not None and not df_gop.empty:
        def_start = df_gop["Timestamp"].min().date()
        def_end = df_gop["Timestamp"].max().date()
    elif ev_max is not None:
        def_end = ev_max
        def_start = max(ev_min or ev_max, ev_max - datetime.timedelta(days=6))
    else:
        def_end = today_d
        def_start = today_d - datetime.timedelta(days=6)

    _sig_date_key = f"{sel_plant}_{getattr(gop_file, 'name', 'none')}_{len(df_gop) if df_gop is not None else 0}"
    _s_date_key = f"hea_s_{_sig_date_key}"
    _e_date_key = f"hea_e_{_sig_date_key}"
    _pills_key = f"hea_mpills_{_sig_date_key}"

    def _on_manual_date_change(pk: str) -> None:
        st.session_state[pk] = []

    with col_left:
        r2_c1, r2_c2 = st.columns(2)
        with r2_c1:
            start_d = st.date_input(
                "📅 Başlangıç Tarihi",
                value=def_start,
                key=_s_date_key,
                on_change=_on_manual_date_change,
                args=(_pills_key,),
            )
        with r2_c2:
            end_d = st.date_input(
                "📅 Bitiş Tarihi",
                value=def_end,
                key=_e_date_key,
                on_change=_on_manual_date_change,
                args=(_pills_key,),
            )

    for _w in gop_warns:
        st.warning(f"⚠️ {_w}")

    if df_gop is not None and not df_gop.empty:
        _extra_tags = []
        if "GÖP Tahmin (MWh)" in df_gop.columns and df_gop["GÖP Tahmin (MWh)"].notna().any():
            _extra_tags.append("GÖP Tahmin (MWh)")
        if "GÖP Rüzgâr (m/s)" in df_gop.columns and df_gop["GÖP Rüzgâr (m/s)"].notna().any():
            _extra_tags.append("GÖP WindSpeed (Hub m/s)")
        _extra_txt = f" · Algılanan ek sütunlar: **{', '.join(_extra_tags)}**" if _extra_tags else ""
        st.success(
            f"✅ GÖP dosyası yüklendi: **{len(df_gop):,} saatlik satır** "
            f"(`{def_start.strftime('%d.%m.%Y')}` → `{def_end.strftime('%d.%m.%Y')}` · "
            f"ort. GÖP: **{df_gop['GÖP Türbin Sayısı'].mean():.2f}** türbin){_extra_txt}."
        )
        _over_cap = pd.to_numeric(df_gop["GÖP Türbin Sayısı"], errors="coerce") > (float(total_turbs) * 1.005)
        if _over_cap.any():
            _mx_g = float(pd.to_numeric(df_gop.loc[_over_cap, "GÖP Türbin Sayısı"], errors="coerce").max())
            st.warning(
                f"⚠️ **GÖP Dosyasında Uç Değer Tespiti:** Yüklenen dosyada toplam türbin sayısından ({total_turbs}) "
                f"büyük **{int(_over_cap.sum()):,} saat** var (maks. `{_mx_g:.2f}` türbin). Bu bozuk satırlar "
                f"2. ve 3. sekmedeki EA ölçeklemesini bozmasın diye otomatik dışlanır."
            )

    # ── 2B. OCAK–ARALIK ÇOKLU SEÇİM AY FİLTRESİ (st.pills multi) ──
    _active_year = start_d.year

    def _reset_all_months(pk: str, sk: str, ek: str, ds: datetime.date, de: datetime.date) -> None:
        st.session_state[pk] = []
        st.session_state[sk] = ds
        st.session_state[ek] = de

    def _on_months_pill_change(
        pk: str, sk: str, ek: str, yr: int, ds_def: datetime.date, de_def: datetime.date
    ) -> None:
        chosen = sorted(int(m) for m in (st.session_state.get(pk) or []))
        if not chosen:
            st.session_state[sk] = ds_def
            st.session_state[ek] = de_def
        else:
            m_first, m_last = chosen[0], chosen[-1]
            st.session_state[sk] = datetime.date(yr, m_first, 1)
            st.session_state[ek] = datetime.date(yr, m_last, calendar.monthrange(yr, m_last)[1])

    _m_short = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]
    _mc_all, _mc_pills = st.columns([1.0, 11.5])
    with _mc_all:
        _cur_pills = list(st.session_state.get(_pills_key) or [])
        _is_all = (not _cur_pills) and (start_d == def_start) and (end_d == def_end)
        st.button(
            "Tümü",
            key=f"hea_mbtn_all_{_sig_date_key}",
            type="primary" if _is_all else "secondary",
            width="stretch",
            on_click=_reset_all_months,
            args=(_pills_key, _s_date_key, _e_date_key, def_start, def_end),
        )
    with _mc_pills:
        _sel_months_raw = st.pills(
            "Aylar",
            options=list(range(1, 13)),
            selection_mode="multi",
            format_func=lambda m: _m_short[m - 1],
            key=_pills_key,
            label_visibility="collapsed",
            on_change=_on_months_pill_change,
            args=(_pills_key, _s_date_key, _e_date_key, _active_year, def_start, def_end),
        )
    sel_months: list[int] = sorted(int(m) for m in (_sel_months_raw or []))

    _safe_p = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in sel_plant).strip("_")
    _lw5_persist_key = f"_persist_lw5_{_safe_p}"
    _lw5_widget_key = f"hea_excl_lw5_{_safe_p}"
    exclude_low_wind_lt5 = bool(st.session_state.get(_lw5_persist_key, False))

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

    # Çoklu ay seçiminde (bitişik olmayan aylar dahil, örn. Oca + Kas) yalnızca seçili ayları tut
    if sel_months and "Timestamp" in df_hourly.columns:
        _ts_mon = pd.to_datetime(df_hourly["Timestamp"], errors="coerce")
        df_hourly = df_hourly.loc[_ts_mon.dt.month.isin(sel_months)].copy()
        if df_hourly.empty:
            st.info("Seçili aylarda saatlik veri bulunamadı.")
            return

    if exclude_low_wind_lt5:
        _df_sc_wind = load_scada_hourly_wind_for_plant(sel_plant)
        df_hourly, _lw_stats = apply_low_wind_downtime_exemption(
            df_hourly=df_hourly,
            df_scada_wind=_df_sc_wind,
            total_turbines=n_tot,
            wind_threshold_ms=5.0,
        )
        st.info(
            f"🌬️ **5 m/s Altı Rüzgar Koruması Aktif:** Seçili aralıkta **{_lw_stats['low_wind_hours']:,} saat** "
            f"`< 5.0 m/s` tespit edildi (**{_lw_stats['affected_hours']:,} saatte** rutin/bakım duruşu muaf tutuldu; "
            f"önceden bilinen Majör Duruşlar korundu · Kaynak: SCADA `{_lw_stats['scada_wind_hours']:,}` sa"
            + (f", GÖP yedek `{_lw_stats['gop_fallback_hours']:,}` sa" if _lw_stats["gop_fallback_hours"] > 0 else "")
            + ")."
        )
        if _lw_stats["missing_wind_hours"] > 0:
            st.warning(
                f"⚠️ **Veri Kapsamı Uyarısı:** {_lw_stats['missing_wind_hours']:,} saatte hem SCADA hem GÖP "
                f"rüzgar hızı verisi bulunamadığı için o saatlerdeki duruşlar muhafazakâr biçimde korundu."
            )

    _excl_key = f"herr_excl_ranges_{_safe_p}"
    if _excl_key not in st.session_state:
        st.session_state[_excl_key] = []
    _excl_ranges = list(st.session_state[_excl_key])
    if _excl_ranges and "Timestamp" in df_hourly.columns:
        _ts_m = pd.to_datetime(df_hourly["Timestamp"], errors="coerce")
        _keep_m = pd.Series(True, index=df_hourly.index)
        for _s_iso, _e_iso in _excl_ranges:
            _s_dt = pd.to_datetime(_s_iso, errors="coerce")
            _e_dt = pd.to_datetime(_e_iso, errors="coerce")
            if pd.notna(_s_dt) and pd.notna(_e_dt):
                _keep_m &= ~((_ts_m >= _s_dt) & (_ts_m <= _e_dt))
        df_hourly = df_hourly.loc[_keep_m].copy()

    if _excl_ranges:
        st.caption("🚫 **Hariç Tutulan Zaman Aralıkları (Tüm Sekmeler & KPI Kartları):**")
        _chip_cols = st.columns(min(len(_excl_ranges) + 1, 6))
        for _idx, (_s_iso, _e_iso) in enumerate(_excl_ranges):
            _s_p = pd.to_datetime(_s_iso)
            _e_p = pd.to_datetime(_e_iso)
            _lbl = (
                f"❌ {_s_p.strftime('%d.%m %H:%M')}–{_e_p.strftime('%d.%m %H:%M')}"
                if (_s_p.hour != 0 or _e_p.hour not in (0, 23))
                else f"❌ {_s_p.strftime('%d.%m')}–{_e_p.strftime('%d.%m')}"
            )
            with _chip_cols[_idx % len(_chip_cols)]:
                if st.button(_lbl, key=f"hea_del_excl_{_safe_p}_{_idx}"):
                    st.session_state[_excl_key].pop(_idx)
                    st.rerun()
        with _chip_cols[min(len(_excl_ranges), len(_chip_cols) - 1)]:
            if st.button("🗑️ Tümünü Temizle", key=f"hea_clr_excl_{_safe_p}"):
                st.session_state[_excl_key] = []
                st.rerun()

    if df_hourly.empty:
        st.warning("⚠️ Seçili aralıkların tümü hariç tutulduğu için görüntülenecek saat kalmadı.")
        return

    # ── 4. KPI KARTLARI ──
    avg_act_t = float(df_hourly["Gerç. Emreamade Türbin"].mean())
    avg_act_ea = float(df_hourly["Gerç. EA (%)"].mean())
    has_gop = df_hourly["GÖP Türbin Sayısı"].notna().any()
    avg_gop_t = float(df_hourly["GÖP Türbin Sayısı"].mean()) if has_gop else np.nan
    avg_gop_ea = float(df_hourly["GÖP EA (%)"].mean()) if has_gop else np.nan
    avg_diff_t = float(df_hourly["Fark (Gerç. − GÖP Türbin)"].mean()) if has_gop else np.nan
    avg_diff_ea = float(df_hourly["Fark (EA Puan %)"].mean()) if has_gop else np.nan
    abs_diff_t = float(df_hourly["Fark (Gerç. − GÖP Türbin)"].abs().mean()) if has_gop else np.nan
    abs_diff_ea = float(df_hourly["Fark (EA Puan %)"].abs().mean()) if has_gop else np.nan
    below_gop_hrs = int((df_hourly["Fark (Gerç. − GÖP Türbin)"] < -0.05).sum()) if has_gop else 0
    total_hrs = len(df_hourly)

    k1, k2, k3, k4, k5 = st.columns(5)
    with k1:
        render_metric_card("Gerç. Emreamade Türbin", f"{avg_act_t:.2f}", f"%{avg_act_ea:.2f} EA", "blue")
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
            "Mutlak Türbin Sapması",
            f"±{abs_diff_t:.2f}" if pd.notna(abs_diff_t) else "—",
            f"%{abs_diff_ea:.2f} EA" if pd.notna(abs_diff_ea) else "—",
            "green" if (pd.notna(abs_diff_t) and abs_diff_t <= 0.5) else ("orange" if (pd.notna(abs_diff_t) and abs_diff_t <= 1.5) else "red"),
            subtitle=(
                f"Net yön (Gerç.−GÖP): {avg_diff_t:+.2f} türbin (%{avg_diff_ea:+.2f})"
                if pd.notna(avg_diff_t)
                else None
            ),
            info_text=(
                "Üstteki büyük sayı mutlak sapmadır (|Gerç. − GÖP| ort.): artı (+ fazla çalışan) ve "
                "eksi (− eksik çalışan) saatler birbirini götürmez; her saat ortalama kaç türbin yanıldığınızı gösterir. "
                "Alttaki 'Net yön' ise genel olarak GÖP'ü iyimser (−) mi yoksa kötümser (+) mı girdiğinizi gösterir."
            ),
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
        "🎯 EA Strateji & Enerji Bilançosu",
    ]
    _active_hea_tab = render_horizontal_tabs(_hea_tabs, key="hea_active_tab")
    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    if _active_hea_tab == _hea_tabs[0]:
        # ── 5. SAATLİK GRAFİK (GÖP vs GERÇEKLEŞEN + DURUŞ KIRILIMI) ──
        render_section_header("📈 Saatlik GÖP vs. Gerçekleşen Emreamade Türbin Sayısı")

        def _sync_cb_to_mode() -> None:
            st.session_state["hea_mode_sel"] = (
                "Utility EA (YAT Hariç)" if st.session_state.get("hea_excl_yat_cb", True) else "Tüm Duruşlar (YAT Dahil)"
            )

        def _sync_lw5() -> None:
            st.session_state[_lw5_persist_key] = bool(st.session_state.get(_lw5_widget_key, False))

        c_yat1, c_yat2, c_yat3, c_yat4 = st.columns([0.92, 1.02, 1.05, 1.32])
        with c_yat1:
            show_yat_bands = st.checkbox(
                "🟣 YAT / Kısıntı bantlarını göster",
                value=True,
                key=f"hea_show_yat_bands_{_safe_p}",
                help="Resmi talimat kayıtlarındaki YAT/kısıntı aralıklarını grafikte mor dikey şerit olarak işaretler.",
            )
        with c_yat2:
            show_gop_cutoff = st.checkbox(
                "🕙 Her gün 10:30 GÖP giriş çizgisini göster",
                value=True,
                key=f"hea_show_cutoff1030_{_safe_p}",
                help=(
                    "Ertesi günün GÖP emreamadelik girişlerinin yapıldığı her gün saat 10:30'a "
                    "dikey kesikli çizgi koyar (hem üst grafikte hem alttaki Gantt grafiğinde; ≤ 62 günlük aralıklarda)."
                ),
            )
        with c_yat3:
            if "hea_excl_yat_cb" not in st.session_state:
                st.session_state["hea_excl_yat_cb"] = not include_yat
            st.checkbox(
                "🛡️ YAT kaynaklı türbin duruşlarını EA'dan düşme",
                key="hea_excl_yat_cb",
                on_change=_sync_cb_to_mode,
                help=(
                    "İşaretliyken TEİAŞ/YAT talimatı nedeniyle duran türbinler arıza sayılmaz ve "
                    "Gerçekleşen Emreamadelikten düşülmez (yukarıdaki 'Utility EA (YAT Hariç)' moduyla senkron çalışır)."
                ),
            )
        with c_yat4:
            st.checkbox(
                "🌬️ 5 m/s altı rüzgarda rutin/bakım duruşlarını hesaba katma",
                value=exclude_low_wind_lt5,
                key=_lw5_widget_key,
                on_change=_sync_lw5,
                help=(
                    "Saatlik rüzgar hızı 5.0 m/s altındayken verilen gün içi çalışma/bakım izinlerini ve rutin duruşları "
                    "emreamadelikten düşmez (önceden bilinen Majör Duruşlar GÖP tutarlılığı için korunur). "
                    "Öncelikle gerçek SCADA hub rüzgarı, eksik saatlerde GÖP WindSpeed kullanılır."
                ),
            )

        yat_bands = load_curtailment_intervals_for_window(sel_plant, start_d, end_d) if show_yat_bands else []
        cutoff_lines, cutoff_skipped = (
            build_daily_cutoff_timestamps(start_d, end_d, hour=10, minute=30, max_days=62)
            if show_gop_cutoff
            else ([], False)
        )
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
                    line=dict(color="#0284c7", width=2.5, shape="hv"),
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
                mode="lines+markers",
                line=dict(color="#F47B20", width=2.8, shape="hv"),
                marker=dict(size=3, color="#F47B20", opacity=0.01),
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

        yat_shapes = []
        if show_yat_bands and yat_bands:
            for _ys, _ye in yat_bands:
                for _xref, _yref in (("x", "y domain"), ("x2", "y2 domain")):
                    yat_shapes.append(
                        dict(
                            type="rect",
                            xref=_xref,
                            yref=_yref,
                            x0=_ys,
                            x1=_ye,
                            y0=0.0,
                            y1=1.0,
                            fillcolor="rgba(124, 58, 237, 0.16)",
                            line=dict(color="rgba(124, 58, 237, 0.45)", width=1),
                            layer="below",
                        )
                    )
            fig.add_trace(
                go.Scatter(
                    x=[None],
                    y=[None],
                    mode="markers",
                    marker=dict(
                        symbol="square",
                        size=11,
                        color="rgba(124, 58, 237, 0.30)",
                        line=dict(color="#7c3aed", width=1.2),
                    ),
                    name="Resmi YAT / Kısıntı",
                    hoverinfo="skip",
                ),
                row=1,
                col=1,
            )

        if cutoff_lines:
            for _ct in cutoff_lines:
                for _xref, _yref in (("x", "y domain"), ("x2", "y2 domain")):
                    yat_shapes.append(
                        dict(
                            type="line",
                            xref=_xref,
                            yref=_yref,
                            x0=_ct,
                            x1=_ct,
                            y0=0.0,
                            y1=1.0,
                            line=dict(color="rgba(15, 118, 110, 0.58)", width=1.3, dash="dot"),
                            layer="below",
                        )
                    )
            fig.add_trace(
                go.Scatter(
                    x=[None],
                    y=[None],
                    mode="lines",
                    line=dict(color="#0f766e", width=1.6, dash="dot"),
                    name="10:30 GÖP Giriş Saati",
                    hoverinfo="skip",
                ),
                row=1,
                col=1,
            )

        fig.update_layout(
            height=580,
            barmode="stack",
            dragmode="zoom",
            hovermode="x unified",
            legend=dict(orientation="h", yanchor="bottom", y=1.03, xanchor="center", x=0.5),
            margin=dict(l=40, r=20, t=55, b=35),
            shapes=yat_shapes,
        )
        fig.update_yaxes(title_text="Türbin Sayısı", range=[0, n_tot * 1.08], row=1, col=1)
        fig.update_yaxes(title_text="Duruş (Türbin)", row=2, col=1)
        _cap_parts = []
        if show_yat_bands:
            if yat_bands:
                _yat_tot_h = sum((e - s).total_seconds() / 3600.0 for s, e in yat_bands)
                _cap_parts.append(f"🟣 **{len(yat_bands)} YAT/kısıntı bloğu (~{_yat_tot_h:.1f} sa)**")
            else:
                _cap_parts.append("🟣 Resmi YAT/kısıntı kaydı yok")
        if show_gop_cutoff:
            if cutoff_skipped:
                _cap_parts.append("🕙 10:30 çizgisi okunabilirlik için ≤ 62 günlük aralıklarda çizilir (tek ay seçin)")
            elif cutoff_lines:
                _cap_parts.append(f"🕙 **{len(cutoff_lines)} gün** için 10:30 GÖP giriş çizgisi aktif")
        _cap_parts.append(
            "💡 Varsayılan fare aracı **Zoom**'dur; hariç tutmak için sağ üstten **Box Select (kesikli kare)** seçip kutu çizin."
        )
        st.caption(" · ".join(_cap_parts))
        _ev_main = st.plotly_chart(
            fig,
            width="stretch",
            on_select="rerun",
            selection_mode=("box",),
            key=f"hea_fig_main_{_safe_p}",
        )
        _s_raw_m, _e_raw_m = _extract_box_selection_range(_ev_main)
        if _s_raw_m is not None and _e_raw_m is not None:
            _s_dt_m = _s_raw_m.floor("h")
            _e_dt_m = _e_raw_m.floor("h")
            if st.button(
                f"➕ Seçili Aralığı Hariç Tut ({_s_dt_m.strftime('%d.%m.%Y %H:%M')} – {_e_dt_m.strftime('%d.%m.%Y %H:%M')})",
                key=f"hea_add_excl_main_{_safe_p}",
                type="primary",
            ):
                _pair_m = (_s_dt_m.isoformat(), _e_dt_m.isoformat())
                if _pair_m not in st.session_state[_excl_key]:
                    st.session_state[_excl_key].append(_pair_m)
                st.rerun()

        # ── 5B. TÜRBİN BAZLI ARIZA / DURUŞ GANTT ÇİZELGESİ (MODÜLER BİLEŞEN) ──
        from views_isletme.components.hourly_ea_gantt import render_turbine_downtime_gantt

        render_turbine_downtime_gantt(
            sel_plant=sel_plant,
            start_d=start_d,
            end_d=end_d,
            include_yat=include_yat,
            yat_bands=yat_bands,
            show_yat_bands=show_yat_bands,
            cutoff_lines=cutoff_lines,
            selected_months=sel_months or None,
            excl_ranges=_excl_ranges,
            safe_key=_safe_p,
        )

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
            bool(exclude_low_wind_lt5),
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

    elif _active_hea_tab == _hea_tabs[1]:
        _render_error_decomposition_tab(
            sel_plant=sel_plant,
            df_hourly=df_hourly,
            start_d=start_d,
            end_d=end_d,
            ev_max=ev_max,
        )
    else:
        from views_isletme.components.hourly_ea_strategy_tab import render_strategy_and_balance_tab

        render_strategy_and_balance_tab(
            sel_plant=sel_plant,
            df_hourly=df_hourly,
            end_d=end_d,
        )

    # ── 7. SAYFA ALTI: DİNAMİK AYLIK KPI ÖZET TABLOSU (TÜM MEVCUT AYLAR) ──
    render_monthly_kpi_summary_section(
        sel_plant=sel_plant,
        active_year=_active_year,
        ev_min=ev_min,
        ev_max=ev_max,
        include_yat=include_yat,
        df_gop=df_gop,
        fallback_gop=fallback_gop,
        exclude_low_wind_lt5=exclude_low_wind_lt5,
        excl_ranges=_excl_ranges,
        safe_key=_safe_p,
    )


def _render_error_decomposition_tab(
    sel_plant: str,
    df_hourly: pd.DataFrame,
    start_d: datetime.date,
    end_d: datetime.date,
    ev_max: Optional[datetime.date],
) -> None:
    """GÖP Tahmin Hatası Ayrıştırma (EA vs. Meteoroloji/Rüzgâr vs. Güç Dönüşümü & YAT) sekmesini render eder."""
    render_section_header("🔍 GÖP Tahmin Hatası Ayrıştırma (EA vs. Meteoroloji / Model & YAT)")
    if "GÖP Tahmin (MWh)" not in df_hourly.columns or not df_hourly["GÖP Tahmin (MWh)"].notna().any():
        st.info(
            "📤 Bu analizi çalıştırmak için yukarıdan içinde **`GÖP Tahmin (MWh)`** (ve isteğe bağlı **`GÖP WindSpeed`**) "
            "sütunları bulunan Excel/CSV dosyasını yükleyin (`[PowerDate] | PowerHour | GÖP Türbin Sayısı | GÖP Tahmin (MWh) | [GÖP WindSpeed]`)."
        )
        return

    _safe_p2 = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in sel_plant).strip("_")
    _excl_key = f"herr_excl_ranges_{_safe_p2}"
    if _excl_key not in st.session_state:
        st.session_state[_excl_key] = []
    df_hourly_work = df_hourly

    # ── Rüzgâr Sapma Filtresi UI ──
    fc1, fc2 = st.columns([1.6, 1.0])
    with fc1:
        _wind_mode = st.radio(
            "🌬️ Rüzgar Tahmin İsabeti Filtresi",
            ["Tümü", "Rüzgar İsabetli (Fark ≤ Eşik)", "Rüzgar Sapmalı (Fark > Eşik)"],
            horizontal=True,
            key=f"herr_wmode_{_safe_p2}",
        )
    with fc2:
        _wind_thr = st.number_input(
            "Rüzgar Sapma Eşiği (m/s)",
            min_value=0.1,
            max_value=10.0,
            value=1.0,
            step=0.5,
            key=f"herr_wthr_{_safe_p2}",
            help="Rüzgar isabetli/sapmalı ayrımı ve alttaki rüzgar kartındaki eşik için kullanılır.",
        )

    df_det, df_mon, summary, epias_max = build_forecast_error_analysis(
        sel_plant,
        df_hourly_work,
        pure_wind_hours_only=False,
        wind_threshold_ms=float(_wind_thr),
    )

    if _wind_mode != "Tümü" and not df_det.empty and "Rüzgâr Hatası (GÖP − SCADA, m/s)" in df_det.columns:
        _w_err = pd.to_numeric(df_det["Rüzgâr Hatası (GÖP − SCADA, m/s)"], errors="coerce").abs()
        if _wind_mode.startswith("Rüzgar İsabetli"):
            _w_ts = set(pd.to_datetime(df_det.loc[_w_err <= float(_wind_thr), "Timestamp"], errors="coerce").dropna())
        else:
            _w_ts = set(pd.to_datetime(df_det.loc[_w_err > float(_wind_thr), "Timestamp"], errors="coerce").dropna())
        _hw_ts = pd.to_datetime(df_hourly_work["Timestamp"], errors="coerce")
        df_hourly_work = df_hourly_work.loc[_hw_ts.isin(_w_ts)].copy()
        df_det, df_mon, summary, epias_max = build_forecast_error_analysis(
            sel_plant,
            df_hourly_work,
            pure_wind_hours_only=False,
            wind_threshold_ms=float(_wind_thr),
        )

    if epias_max is not None and end_d > epias_max:
        st.warning(
            f"⚠️ `{sel_plant}` için EPİAŞ gerçekleşen üretim verisi **{epias_max.strftime('%d.%m.%Y')}** tarihinde bitiyor; "
            f"sonraki saatler kıyaslamaya katılmaz (yalnızca ortak eşleşen saatler değerlendirilir)."
        )

    is_hybrid = bool(summary.get("is_hybrid_plant"))
    solar_hrs = int(summary.get("solar_active_hours") or 0)
    rated_mw = summary.get("rated_mw")
    pure_wind_only = False
    if is_hybrid:
        _cap_note = f"; hata yüzdesi **{rated_mw:.1f} MW** rüzgar kurulu gücüne göre hesaplandı" if rated_mw else ""
        st.info(
            f"☀️ **Hibrit Santral (Rüzgar + Güneş):** Seçili aralıkta **{solar_hrs:,} saat** güneş santrali de üretim yapmış. "
            f"Karşılaştırma **toplam üretim (Rüzgar + Güneş)** üzerinden yapıldı; türbin duruş düzeltmesi yalnızca rüzgar kısmına "
            f"uygulandı (güneş üretimi korundu{_cap_note})."
        )
        pure_wind_only = st.checkbox(
            "🌬️ Sadece Rüzgar Saatlerine Bak (Güneşsiz saatler — bulutlanma etkisini ayır)",
            value=False,
            key=f"herr_pw_{_safe_p2}",
        )
        if pure_wind_only:
            df_det, df_mon, summary, epias_max = build_forecast_error_analysis(
                sel_plant,
                df_hourly_work,
                pure_wind_hours_only=True,
                wind_threshold_ms=float(_wind_thr),
            )

    anom_ea_hrs = int(summary.get("anomalous_gop_ea_hours") or 0)
    if anom_ea_hrs > 0:
        st.warning(
            f"⚠️ **Bozuk GÖP EA Koruması:** `GÖP EA > %100` olan **{anom_ea_hrs:,} saat** EA ölçeklemesini "
            f"ve istatistikleri bozmaması için bu analizden dışlandı."
        )

    valid_hrs = int(summary.get("valid_hours") or 0)
    if valid_hrs == 0:
        st.warning(
            "⚠️ Yüklenen GÖP saatleriyle eşleşen EPİAŞ gerçekleşen üretim verisi bulunamadı. "
            "Tarih aralığının EPİAŞ verisinin mevcut olduğu tarihlerle kesiştiğinden emin olun."
        )
        return

    # ── 1. SATIR ÖZET KPI KARTLARI (EA & ÜRETİM HATASI) ──
    raw_nmae = summary.get("raw_nmae_pct")
    adj_nmae = summary.get("adj_nmae_pct")
    mod_nmae = summary.get("model_only_nmae_pct")
    raw_mae = float(summary.get("raw_mae_mwh") or 0.0)
    raw_mae_ny = float(summary.get("raw_mae_noyat_mwh") or raw_mae)
    adj_mae = float(summary.get("adj_mae_mwh") or 0.0)
    mod_mae = float(summary.get("model_only_mae_mwh") or 0.0)
    red_pct = float(summary.get("ea_error_reduction_pct") or 0.0)
    ea_dir_mwh = float(summary.get("ea_direct_impact_mwh") or 0.0)
    ea_dir_nmae = summary.get("ea_direct_impact_nmae_pct")
    ea_gap = float(summary.get("ea_gap_pp") or 0.0)
    ea_abs_gap = float(summary.get("ea_abs_gap_pp") if summary.get("ea_abs_gap_pp") is not None else abs(ea_gap))
    maj_pct = float(summary.get("major_downtime_share_pct") or 0.0)
    yat_hrs = int(summary.get("yat_hours") or 0)

    e1, e2, e3, e4, e5 = st.columns(5)
    with e1:
        render_metric_card(
            "Toplam Tahmin Hatası",
            f"%{raw_nmae:.2f}" if pd.notna(raw_nmae) else f"{raw_mae:.2f} MWh",
            f"Saatlik ort. sapma: {raw_mae:.2f} MWh ({valid_hrs:,} saat)",
            "red",
            info_text=(
                "Dün elektrik piyasasına 'yarın şu kadar elektrik üreteceğiz' diye verdiğimiz tahmin ile "
                "gün sonunda gerçekten ürettiğimiz elektrik arasındaki toplam farktır. Ne kadar düşükse o kadar iyidir."
            ),
        )
    with e2:
        render_metric_card(
            "Duruşlar Bilinseydi Hata",
            f"%{adj_nmae:.2f}" if pd.notna(adj_nmae) else f"{adj_mae:.2f} MWh",
            f"Saatlik ort. sapma: {adj_mae:.2f} MWh (gerçek duruşlarla)",
            "blue",
            info_text=(
                "Eğer yarın hangi türbinlerin arızalanacağını veya bakıma gireceğini önceden bilip "
                "tahminimizi ona göre düzeltseydik, hatamız kaç çıkardı? Bunu gösterir."
            ),
        )
    with e3:
        render_metric_card(
            "Sadece Hava/Model Hatası",
            f"%{mod_nmae:.2f}" if pd.notna(mod_nmae) else f"{mod_mae:.2f} MWh",
            f"Ort. {mod_mae:.2f} MWh · {yat_hrs} YAT saati hariç",
            "purple",
            info_text=(
                "Hem türbin arızalarını önceden bilseydik hem de şebekenin (TEİAŞ) üretimi kıstığı saatleri "
                "dışarıda bıraksaydık, geriye sadece rüzgar ve hava tahmininden kaynaklanan saf hata ne kalırdı? Onu gösterir."
            ),
        )
    with e4:
        render_metric_card(
            "Arıza/Duruşun Hataya Payı",
            f"%{red_pct:+.1f}",
            "Duruşlar bilinseydi hata bu kadar azalırdı" if red_pct >= 0 else "Duruş düzeltmesi hatayı artırdı",
            "green" if red_pct >= 20 else ("orange" if red_pct > 0 else "red"),
            info_text=(
                "Toplam tahmin hatamızın yüzde kaçı beklenmedik türbin arıza ve duruşlarından kaynaklandı? "
                "Değer pozitif ve büyükse sorun türbin duruşlarındadır. Negatifse duruşları bilmek bile hatayı artırmış demektir."
            ),
        )
    with e5:
        render_metric_card(
            "Mutlak Çalışırlık Sapması",
            f"±{ea_abs_gap:.2f} puan",
            f"Net yön: {ea_gap:+.2f} puan",
            "green" if ea_abs_gap <= 2.0 else ("orange" if ea_abs_gap <= 5.0 else "red"),
            subtitle=f"Duruşların %{maj_pct:.0f}'i majör arıza",
            info_text=(
                "Üstteki sayı mutlak çalışırlık sapmasıdır (|Gerçek EA − Plan EA| ort.): artı ve eksi saatler "
                "birbirini götürmez. Yanındaki 'Net yön' ise sahada planlanandan genel olarak daha mı az (−) "
                "yoksa daha mı fazla (+) türbinin çalıştığını gösterir."
            ),
        )

    has_wind = bool(summary.get("has_wind_comparison"))

    # ── SADE ÖZET DEĞERLENDİRME ──
    _w_thr_v = float(summary.get("wind_threshold_ms") or _wind_thr or 1.0)
    _thr_v_s = f"{_w_thr_v:g}"
    _ea_dir_pct_s = f" (`%{ea_dir_nmae:.2f}`)" if pd.notna(ea_dir_nmae) else ""
    _ea_direct_note = (
        f" **EA Girişinin Doğrudan Etkisi:** Hava hatasından bağımsız olarak, sadece EA farkı tahmin motorunun "
        f"çıktısını saatte ortalama **`{ea_dir_mwh:.2f} MWh`**{_ea_dir_pct_s} oynatmış."
    )
    _wind_verdict_part = ""
    if has_wind:
        _acc_txt = f"`{summary['wind_acc_adj_mae_mwh']:.2f} MWh`" if pd.notna(summary.get("wind_acc_adj_mae_mwh")) else "—"
        _miss_txt = f"`{summary['wind_miss_adj_mae_mwh']:.2f} MWh`" if pd.notna(summary.get("wind_miss_adj_mae_mwh")) else "—"
        _wind_verdict_part = (
            f" **Rüzgar Tahmini Nasıl?** Tahmin ile gerçek rüzgar hızı arasında ortalama `{summary['wind_mae_ms']:.2f} m/s` fark var. "
            f"Rüzgarı doğru bildiğimiz saatlerde (`≤ {_thr_v_s} m/s`, {summary['wind_acc_hours']:,} saat) üretim sapması ort. {_acc_txt} iken, "
            f"rüzgarın `{_thr_v_s} m/s`'den fazla şaştığı saatlerde ({summary['wind_miss_hours']:,} saat) sapma {_miss_txt}'e çıkıyor "
            f"(yani kalan hatanın **%{summary['wind_miss_error_share_pct']:.0f}**'i rüzgarı tutturamadığımız saatlerden geliyor)."
        )
    _hybrid_pw_note = ""
    if is_hybrid and not pure_wind_only and pd.notna(summary.get("pure_wind_ea_reduction_pct")):
        _hybrid_pw_note = (
            f" *(Sadece güneşsiz saatlerde `{int(summary.get('pure_wind_hours') or 0):,} saat`: "
            f"duruşları bilseydik hata `{summary['pure_wind_raw_mae_mwh']:.2f}`'ten `{summary['pure_wind_adj_mae_mwh']:.2f} MWh`'e düşerdi, "
            f"yani **%{summary['pure_wind_ea_reduction_pct']:+.1f}** değişim.)*"
        )

    _yat_scope_tag = ", YAT hariç" if yat_hrs > 0 else ""
    if red_pct >= 35.0:
        st.success(
            f"✅ **Asıl Sebep Türbin Duruşları:** Hangi türbinin duracağını önceden bilseydik hata **%{red_pct:.1f}** azalacaktı "
            f"(saatlik ortalama sapma `{raw_mae_ny:.2f}`'ten `{mod_mae:.2f} MWh`'e düşerdi{_yat_scope_tag}). "
            f"Bu duruşların **%{maj_pct:.0f}**'i **büyük (majör) arızalardan** kaynaklanıyor.{_ea_direct_note}{_wind_verdict_part}{_hybrid_pw_note}"
        )
    elif red_pct >= 10.0:
        st.info(
            f"ℹ️ **Hem Duruşlar Hem Hava Tahmini Etkili:** Türbin duruşlarını önceden bilseydik hatanın **%{red_pct:.1f}**'i düzelirdi "
            f"(saatlik sapma `{raw_mae_ny:.2f}`'ten `{mod_mae:.2f} MWh`'e inerdi{_yat_scope_tag}). Geri kalan **%{100.0 - red_pct:.1f}**'lik kısım ise "
            f"türbin arızalarından değil, **rüzgarı/havayı yanlış tahmin etmekten** kaynaklanıyor.{_ea_direct_note}{_wind_verdict_part}{_hybrid_pw_note}"
        )
    else:
        st.warning(
            f"⚠️ **Asıl Sebep Duruşlar Değil, Hava Tahmini:** Türbin duruşlarını önceden bilsek bile hata yalnızca **%{red_pct:.1f}** değişiyor "
            f"(`{raw_mae_ny:.2f}` → `{mod_mae:.2f} MWh`{_yat_scope_tag}). Yani sapmanın asıl nedeni EA girişi değil; rüzgarı/havayı yanlış tahmin etmek "
            f"(veya varsa şebeke kısıntıları: {yat_hrs} saat).{_ea_direct_note}{_wind_verdict_part}{_hybrid_pw_note}"
        )

    top_ea_days_df = summary.get("top_ea_impact_days_df")
    if top_ea_days_df is not None and not top_ea_days_df.empty:
        with st.expander("🎯 EA Giriş Farkının Tahmini En Çok Bozduğu İlk 10 Gün (YAT Hariç)", expanded=False):
            st.caption(
                "Hangi günlerde GÖP EA girişi ile gerçekleşen duruş arasındaki fark üretim tahminini en fazla büyüttü? "
                "`EA Doğrudan Etki` hava hatasından bağımsız olarak sadece EA farkının oynattığı MWh'i, "
                "`Kazanç` ise o gün EA kusursuz girilseydi toplam hatanın kaç MWh/sa düşeceğini gösterir."
            )
            st.dataframe(top_ea_days_df, width="stretch", hide_index=True)

    # ── GRAFİK 1: DÖNEM BAZLI EA & HATA KARŞILAŞTIRMASI ──
    daily_df = summary.get("daily_df")
    has_multi_month = df_mon is not None and len(df_mon) >= 2
    c_gran, c_ea_unit = st.columns([1.1, 1.4])
    with c_gran:
        if has_multi_month:
            gran = st.radio(
                "📅 Grafik & Özet Tablo Çözünürlüğü:",
                ["Aylık", "Günlük"],
                index=0,
                horizontal=True,
                key=f"herr_gran_{_safe_p2}",
            )
            use_monthly = gran == "Aylık"
        else:
            use_monthly = False
    plot_df = df_mon if use_monthly else daily_df
    x_col = "Ay" if use_monthly else "Gün"

    has_down_cols = (
        plot_df is not None
        and not plot_df.empty
        and "Ort. GÖP Duran Türbin" in plot_df.columns
        and "Ort. Gerç. Duran Türbin" in plot_df.columns
    )
    with c_ea_unit:
        show_down_turbines = st.toggle(
            "🔧 Duran Türbin Sayısı (Adet) Bazında Göster",
            value=False,
            disabled=not has_down_cols,
            help="Kapalıyken EA (%) oranını gösterir; açıldığında üst grafikte duran türbin sayısını (adet) gösterir.",
            key=f"herr_ea_cnt_{_safe_p2}",
        )
    use_down_count = bool(show_down_turbines and has_down_cols)

    if plot_df is not None and not plot_df.empty:
        top_title = (
            f"{sel_plant} — GÖP Planlanan Duran Türbin vs. Gerçekleşen Duran Türbin (Adet)"
            if use_down_count
            else f"{sel_plant} — GÖP Planlanan EA (%) vs. Gerçekleşen EA (%)"
        )
        fig_e = make_subplots(
            rows=2,
            cols=1,
            shared_xaxes=True,
            vertical_spacing=0.09,
            row_heights=[0.48, 0.52],
            subplot_titles=(
                top_title,
                "Ham GÖP Hatası vs. EA-Düzeltilmiş Hata vs. Saf Model Hatası (YAT Hariç)",
            ),
        )
        y_gop_col = "Ort. GÖP Duran Türbin" if use_down_count else "Ort. GÖP EA (%)"
        y_gerc_col = "Ort. Gerç. Duran Türbin" if use_down_count else "Ort. Gerç. EA (%)"
        gop_trace_name = "GÖP Duran Türbin (Adet)" if use_down_count else "GÖP EA (%)"
        gerc_trace_name = "Gerç. Duran Türbin (Adet)" if use_down_count else "Gerç. EA (%)"

        fig_e.add_trace(
            go.Scatter(
                x=plot_df[x_col],
                y=plot_df[y_gop_col],
                mode="lines+markers",
                line=dict(color="#64748b", width=2, dash="dash"),
                name=gop_trace_name,
            ),
            row=1,
            col=1,
        )
        fig_e.add_trace(
            go.Scatter(
                x=plot_df[x_col],
                y=plot_df[y_gerc_col],
                mode="lines+markers",
                line=dict(color="#dc2626", width=2.5),
                fill="tonexty",
                fillcolor="rgba(249, 115, 22, 0.14)",
                name=gerc_trace_name,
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
            height=580,
            dragmode="zoom",
            hovermode="x unified",
            legend=dict(orientation="h", yanchor="bottom", y=1.03, xanchor="center", x=0.5),
            margin=dict(l=40, r=20, t=55, b=35),
        )
        fig_e.update_yaxes(
            title_text="Duran Türbin (Adet)" if use_down_count else "EA (%)",
            row=1,
            col=1,
        )
        fig_e.update_yaxes(title_text=f"NMAE ({metric_suffix})" if use_nmae else "MAE (MWh)", row=2, col=1)
        _ev = st.plotly_chart(
            fig_e,
            width="stretch",
            on_select="rerun",
            selection_mode=("box",),
            key=f"herr_fig_e_{_safe_p2}",
        )
        _s_raw_e, _e_raw_e = _extract_box_selection_range(_ev)
        if _s_raw_e is not None and _e_raw_e is not None:
            _s_dt = _s_raw_e.normalize()
            _e_dt = (
                (_e_raw_e + pd.offsets.MonthEnd(0)).normalize() + pd.Timedelta(hours=23, minutes=59, seconds=59)
                if use_monthly
                else _e_raw_e.normalize() + pd.Timedelta(hours=23, minutes=59, seconds=59)
            )
            if st.button(
                f"➕ Seçili Aralığı Hariç Tut ({_s_dt.strftime('%d.%m.%Y')} – {_e_dt.strftime('%d.%m.%Y')})",
                key=f"herr_add_excl_{_safe_p2}",
                type="primary",
            ):
                _pair = (_s_dt.isoformat(), _e_dt.isoformat())
                if _pair not in st.session_state[_excl_key]:
                    st.session_state[_excl_key].append(_pair)
                st.rerun()

        # ── GRAFİK 2: HUB-HEIGHT RÜZGÂR FORENSİKS (ZAMAN SERİSİ + R² SCATTER) ──
        if has_wind and "Ort. GÖP Rüzgâr (m/s)" in plot_df.columns:
            render_section_header("🌬️ Hub-Height Rüzgâr Tahmini vs. SCADA & Kök Neden Korelasyonu")
            cw1, cw2 = st.columns([1.15, 1.0])
            with cw1:
                fig_w = make_subplots(specs=[[{"secondary_y": True}]])
                fig_w.add_trace(
                    go.Bar(
                        x=plot_df[x_col],
                        y=plot_df["Rüzgâr MAE (m/s)"],
                        name="Rüzgâr MAE (m/s)",
                        marker_color="rgba(249, 115, 22, 0.35)",
                    ),
                    secondary_y=True,
                )
                fig_w.add_trace(
                    go.Scatter(
                        x=plot_df[x_col],
                        y=plot_df["Ort. GÖP Rüzgâr (m/s)"],
                        mode="lines+markers",
                        line=dict(color="#0284c7", width=2.2, dash="dash"),
                        name="GÖP Hub Rüzgâr (m/s)",
                    ),
                    secondary_y=False,
                )
                fig_w.add_trace(
                    go.Scatter(
                        x=plot_df[x_col],
                        y=plot_df["Ort. SCADA Rüzgâr (m/s)"],
                        mode="lines+markers",
                        line=dict(color="#0f172a", width=2.5),
                        name="SCADA Ort. Rüzgâr (m/s)",
                    ),
                    secondary_y=False,
                )
                fig_w.update_layout(
                    title=f"{'Aylık' if use_monthly else 'Günlük'} Hub Rüzgâr Hızı & MAE",
                    height=410,
                    hovermode="x unified",
                    legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
                    margin=dict(l=40, r=40, t=55, b=35),
                )
                fig_w.update_yaxes(title_text="Rüzgâr Hızı (m/s)", secondary_y=False)
                fig_w.update_yaxes(title_text="Rüzgâr MAE (m/s)", secondary_y=True)
                st.plotly_chart(fig_w, width="stretch")

            with cw2:
                # YAT & GES hariç saf rüzgâr saatlerinde scatter (maks. 1.500 nokta stride sampling — RAM koruması)
                sc_mask = (
                    df_det["Rüzgâr Hatası (GÖP − SCADA, m/s)"].notna()
                    & df_det["EA-Düz. Hata (MWh)"].notna()
                    & (~df_det["YAT Saati"])
                )
                if is_hybrid and int((sc_mask & (~df_det["GES Aktif Saat"])).sum()) >= 10:
                    sc_mask &= ~df_det["GES Aktif Saat"]
                sc_df = df_det.loc[sc_mask, ["Timestamp", "Rüzgâr Hatası (GÖP − SCADA, m/s)", "EA-Düz. Hata (MWh)"]]
                n_raw_pts = len(sc_df)
                if n_raw_pts > 1500:
                    step = max(1, n_raw_pts // 1500)
                    sc_plot = sc_df.iloc[::step]
                else:
                    sc_plot = sc_df

                fig_sc = go.Figure()
                fig_sc.add_vrect(
                    x0=-_w_thr_v,
                    x1=_w_thr_v,
                    fillcolor="rgba(22, 163, 74, 0.08)",
                    line_width=0,
                    annotation_text=f"±{_thr_v_s} m/s isabet bandı",
                    annotation_position="top left",
                )
                fig_sc.add_trace(
                    go.Scattergl(
                        x=sc_plot["Rüzgâr Hatası (GÖP − SCADA, m/s)"],
                        y=sc_plot["EA-Düz. Hata (MWh)"],
                        mode="markers",
                        marker=dict(size=5, color="rgba(2, 132, 199, 0.45)"),
                        name=f"Saatlik Nokta ({len(sc_plot):,}/{n_raw_pts:,})",
                    )
                )
                slope = summary.get("wind_slope_mwh_per_ms")
                intercept = summary.get("wind_intercept_mwh")
                if pd.notna(slope) and pd.notna(intercept) and not sc_df.empty:
                    x_min = float(sc_df["Rüzgâr Hatası (GÖP − SCADA, m/s)"].quantile(0.01))
                    x_max = float(sc_df["Rüzgâr Hatası (GÖP − SCADA, m/s)"].quantile(0.99))
                    if x_max > x_min:
                        x_line = np.array([x_min, x_max])
                        y_line = float(slope) * x_line + float(intercept)
                        fig_sc.add_trace(
                            go.Scatter(
                                x=x_line,
                                y=y_line,
                                mode="lines",
                                line=dict(color="#dc2626", width=2.5),
                                name=f"Eğim: {slope:+.1f} MWh/(m/s) · R²=%{summary.get('wind_err_r2_pct', 0):.1f}",
                            )
                        )
                fig_sc.add_hline(y=0, line_dash="dot", line_color="#94a3b8", line_width=1)
                fig_sc.add_vline(x=0, line_dash="dot", line_color="#94a3b8", line_width=1)
                fig_sc.update_layout(
                    title=f"ΔRüzgâr vs. EA-Düz. Üretim Hatası ({summary.get('wind_r2_scope')})",
                    xaxis_title="Rüzgâr Hatası: GÖP − SCADA (m/s)",
                    yaxis_title="EA-Düzeltilmiş Üretim Hatası (MWh)",
                    height=410,
                    legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
                    margin=dict(l=45, r=20, t=55, b=40),
                )
                st.plotly_chart(fig_sc, width="stretch")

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
            "Gerç. Rüzgâr (MWh)",
            "Gerç. Güneş (MWh)",
            "GES Aktif Saat",
            "YAT Saati",
            "Ham Hata (GÖP − OSOS, MWh)",
            "EA-Düz. Hata (MWh)",
            "EA Etki Farkı (MWh)",
            "EA Hata Kazancı (MWh)",
            "GÖP Rüzgâr (m/s)",
            "SCADA Ort. Rüzgâr (m/s)",
            "Rüzgâr Hatası (GÖP − SCADA, m/s)",
        ]
        if not is_hybrid:
            det_cols = [c for c in det_cols if c not in ("Gerç. Rüzgâr (MWh)", "Gerç. Güneş (MWh)", "GES Aktif Saat")]
        det_cols = [c for c in det_cols if c in df_det.columns]
        st.dataframe(df_det[det_cols], width="stretch", hide_index=True)

        _dxl_sig = (
            sel_plant,
            str(start_d),
            str(end_d),
            valid_hrs,
            bool(pure_wind_only),
            round(raw_mae, 4),
            round(adj_mae, 4),
            bool(has_wind),
        )
        _dxl_ready = st.session_state.get("_hourly_err_xlsx_payload")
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
                with st.spinner("Çok sekmeli Excel hazırlanıyor..."):
                    _raw_dxl = build_forecast_error_excel_bytes(df_mon, daily_df, df_det[det_cols])
                st.session_state["_hourly_err_xlsx_payload"] = (_dxl_sig, _raw_dxl)
                st.rerun()


if __name__ == "__main__" or True:
    main()
