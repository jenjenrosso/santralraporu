# -*- coding: utf-8 -*-
"""
Saatlik Emre Amadelik — Dinamik Aylık KPI Özet Tablosu Bileşeni
================================================================
- Sayfanın en altında, yukarıdaki tarih filtresinden bağımsız olarak ilgili yıldaki
  tüm mevcut ayların 5 temel KPI metriğini tek bakışta sunar.
- Yeni veri (event.parquet, majör duruş veya GÖP Excel) eklendiğinde otomatik güncellenir;
  henüz verisi olmayan gelecek ayları uydurmaz.
"""
from __future__ import annotations

import datetime
from typing import Optional

import pandas as pd
import streamlit as st

from calculators.hourly_availability import (
    apply_low_wind_downtime_exemption,
    build_monthly_kpi_summary_table,
)
from services.hourly_availability_service import (
    build_hourly_availability_report,
    load_scada_hourly_wind_for_plant,
)
from ui.styles.theme import render_section_header


def resolve_dynamic_year_bounds(
    active_year: int,
    ev_min: Optional[datetime.date],
    ev_max: Optional[datetime.date],
    df_gop: Optional[pd.DataFrame],
) -> tuple[Optional[datetime.date], Optional[datetime.date]]:
    """Aktif yıl içinde gerçek verisi bulunan [ilk_gün, son_gün] aralığını döndürür."""
    y_start = datetime.date(active_year, 1, 1)
    y_end = datetime.date(active_year, 12, 31)

    cands_min: list[datetime.date] = []
    cands_max: list[datetime.date] = []

    if ev_min is not None and ev_max is not None:
        if ev_max >= y_start and ev_min <= y_end:
            cands_min.append(max(ev_min, y_start))
            cands_max.append(min(ev_max, y_end))

    if df_gop is not None and not df_gop.empty and "Timestamp" in df_gop.columns:
        g_ts = pd.to_datetime(df_gop["Timestamp"], errors="coerce").dropna()
        g_yr = g_ts[g_ts.dt.year == active_year]
        if not g_yr.empty:
            cands_min.append(g_yr.min().date())
            cands_max.append(g_yr.max().date())

    if not cands_min or not cands_max:
        return None, None
    s_d = min(cands_min)
    e_d = max(cands_max)
    if e_d < s_d:
        return None, None
    return s_d, e_d


def render_monthly_kpi_summary_section(
    sel_plant: str,
    active_year: int,
    ev_min: Optional[datetime.date],
    ev_max: Optional[datetime.date],
    include_yat: bool,
    df_gop: Optional[pd.DataFrame],
    fallback_gop: Optional[float],
    exclude_low_wind_lt5: bool,
    excl_ranges: Optional[list[tuple[str, str]]] = None,
    safe_key: str = "plant",
) -> None:
    """Sayfanın en altında dinamik Aylık KPI Özet Tablosunu çizer."""
    st.markdown("<div style='margin-top: 22px;'></div>", unsafe_allow_html=True)
    render_section_header(f"📊 Aylık KPI Özeti ({active_year} — Tüm Mevcut Aylar, Dinamik)")

    y_s, y_e = resolve_dynamic_year_bounds(active_year, ev_min, ev_max, df_gop)
    if y_s is None or y_e is None:
        st.info(f"ℹ️ {active_year} yılı için aylık özet oluşturulacak veri bulunamadı.")
        return

    df_year, n_tot = build_hourly_availability_report(
        plant_id=sel_plant,
        start_date=y_s,
        end_date=y_e,
        include_yat_as_downtime=include_yat,
        df_gop=df_gop,
        fallback_gop_turbines=fallback_gop,
    )
    if df_year.empty:
        st.info(f"ℹ️ {active_year} yılı için aylık saatlik özet üretilemedi.")
        return

    # Hariç tutulan aralıkları (Box Select) uygula
    if excl_ranges and "Timestamp" in df_year.columns:
        _ts_y = pd.to_datetime(df_year["Timestamp"], errors="coerce")
        _keep_y = pd.Series(True, index=df_year.index)
        for _s_iso, _e_iso in excl_ranges:
            _s_dt = pd.to_datetime(_s_iso, errors="coerce")
            _e_dt = pd.to_datetime(_e_iso, errors="coerce")
            if pd.notna(_s_dt) and pd.notna(_e_dt):
                _keep_y &= ~((_ts_y >= _s_dt) & (_ts_y <= _e_dt))
        df_year = df_year.loc[_keep_y].copy()

    # 5 m/s altı düşük rüzgâr muafiyetini uygula
    if exclude_low_wind_lt5 and not df_year.empty:
        df_sw = load_scada_hourly_wind_for_plant(sel_plant)
        df_year, _ = apply_low_wind_downtime_exemption(
            df_hourly=df_year,
            df_scada_wind=df_sw,
            total_turbines=n_tot,
            wind_threshold_ms=5.0,
        )

    df_mon_kpi = build_monthly_kpi_summary_table(df_year)
    if df_mon_kpi.empty:
        st.info("ℹ️ Aylık KPI tablosu için geçerli satır oluşmadı.")
        return

    _tags = [
        f"Kapsam: **`{y_s.strftime('%d.%m.%Y')}` → `{y_e.strftime('%d.%m.%Y')}`**",
        "YAT duruşları hariç" if not include_yat else "YAT duruşları dahil",
    ]
    if exclude_low_wind_lt5:
        _tags.append("🌬️ <5 m/s rutin/bakım duruşları hariç")
    if excl_ranges:
        _tags.append(f"🚫 {len(excl_ranges)} hariç tutulan aralık uygulandı")
    st.caption(
        "🔄 Yukarıdaki tarih filtresinden bağımsız olarak bu yıldaki tüm ayları otomatik hesaplar; "
        "yeni veri veya GÖP dosyası yüklendiğinde anında güncellenir · " + " · ".join(_tags)
    )

    if ev_max is not None and y_e > ev_max:
        st.caption(
            f"⚠️ Not: `event.parquet` arşivi **{ev_max.strftime('%d.%m.%Y')}** tarihinde bittiği için "
            f"sonraki günlerde yalnızca aktif Majör Duruşlar yansır."
        )

    _col_cfg = {
        "Ay": st.column_config.TextColumn("Ay"),
        "Saat": st.column_config.NumberColumn("Saat", format="%d"),
        "Gerç. Emreamade Türbin": st.column_config.NumberColumn("Gerç. Emreamade Türbin", format="%.2f"),
        "Gerç. Saatlik EA (%)": st.column_config.NumberColumn("Gerç. Saatlik EA (%)", format="%.2f%%"),
        "GÖP Planı (Türbin)": st.column_config.NumberColumn("GÖP Planı (Türbin)", format="%.2f"),
        "GÖP EA (%)": st.column_config.NumberColumn("GÖP EA (%)", format="%.2f%%"),
        "Mutlak Türbin Sapması (±)": st.column_config.NumberColumn(
            "Mutlak Türbin Sapması (±)",
            format="±%.2f",
            help="Artı ve eksi saatlerin birbirini götürmediği |Gerç. − GÖP| aylık ortalaması.",
        ),
        "Mutlak EA Sapması (%)": st.column_config.NumberColumn("Mutlak EA Sapması (%)", format="%.2f%%"),
        "Net Yön (Gerç.−GÖP)": st.column_config.NumberColumn(
            "Net Yön (Gerç.−GÖP)",
            format="%+.2f",
            help="Yönlü ortalama: eksi değer GÖP'ün gerçekleşene göre iyimser girildiğini gösterir.",
        ),
        "GÖP Altı Saat": st.column_config.NumberColumn("GÖP Altı Saat", format="%d"),
        "GÖP Altı Oranı (%)": st.column_config.NumberColumn("GÖP Altı Oranı (%)", format="%.1f%%"),
    }

    st.dataframe(
        df_mon_kpi,
        width="stretch",
        hide_index=True,
        column_config=_col_cfg,
    )

    csv_bytes = df_mon_kpi.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label=f"📥 {active_year} Aylık KPI Tablosunu İndir (CSV)",
        data=csv_bytes,
        file_name=f"Aylik_EA_KPI_{safe_key}_{active_year}.csv",
        mime="text/csv",
        key=f"hea_mon_kpi_csv_{safe_key}_{active_year}",
    )
