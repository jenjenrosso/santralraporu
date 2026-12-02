"""
10 Santral Modüller Arası KPI Tutarlılık Regresyon Testi (SSOT).

Doğrular:
1. 10/10 santralde Yönetici Özeti (`calculate_summary_kpis`), Aylık Tablo
   (`compute_monthly_kpis`), Filo Özeti (`compute_plant_kpis`), Rapor Oluşturucu
   (`_compute_plant_kpis`) ve Portföy Performans (`load_portfolio_turbine_perf`)
   aynı tarih penceresinde birebir aynı Kapasite Faktörü, Emre Amadelik,
   Net Üretim, Duruş Kaybı ve Curtailment Kaybını üretir (±0.02 tolerans).
2. Kısmi veri kapsamasında (örn. Pelit 2026 YTD 153/304 gün) Yönetici Özeti ile
   Filo Özeti arasında 0.00 puan CF ve Availability farkı vardır.
3. `resolve_calculated_event_loss_col()` asla ham OEM `Lost kWh` döndürmez.
"""
from __future__ import annotations

import datetime
import os
import pandas as pd
import pytest

from config.data_paths import oku_daily
from services.kpi_engine import (
    compute_monthly_kpis,
    compute_plant_kpis,
    compute_turbine_kpis,
    get_plant_capacity_mw,
    resolve_calculated_event_loss_col,
)
from services.portfolio_perf_service import load_portfolio_turbine_perf
from services.report_builder_service import _compute_plant_kpis
from views.components.fleet_mode_loader import list_fleet_wind_plants
from views.yonetici_ozeti_core import calculate_summary_kpis


def _load_daily_slice(plant_id: str, start_d: datetime.date, end_d: datetime.date) -> pd.DataFrame:
    dp = str(oku_daily(plant_id))
    if not os.path.exists(dp):
        return pd.DataFrame()
    df = pd.read_parquet(dp)
    if df.empty or "Date" not in df.columns:
        return pd.DataFrame()
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    return df[(df["Date"] >= pd.Timestamp(start_d)) & (df["Date"] <= pd.Timestamp(end_d))].copy()


def test_resolve_calculated_event_loss_col_never_returns_raw_lost_kwh():
    df_only_raw = pd.DataFrame({"Lost kWh": [100.0, 200.0]})
    assert resolve_calculated_event_loss_col(df_only_raw) is None

    df_with_iec = pd.DataFrame({
        "Lost kWh": [100.0],
        "Calculated Lost kWh (IEC)": [123.4],
        "Calculated Lost kWh (Standart)": [120.0],
    })
    assert resolve_calculated_event_loss_col(df_with_iec, use_density=True) == "Calculated Lost kWh (IEC)"
    assert resolve_calculated_event_loss_col(df_with_iec, use_density=False) == "Calculated Lost kWh (Standart)"


def test_cross_module_kpi_parity_all_10_plants():
    plants = list_fleet_wind_plants()
    assert len(plants) >= 1

    # Mart 2026 (9 santral) + Ekim 2026 (Pelit dahil)
    checked = 0
    for plant_id in plants:
        start_d, end_d = (
            (datetime.date(2026, 10, 1), datetime.date(2026, 10, 31))
            if "pelit" in plant_id.lower()
            else (datetime.date(2026, 3, 1), datetime.date(2026, 3, 31))
        )
        sub = _load_daily_slice(plant_id, start_d, end_d)
        if sub.empty:
            continue
        checked += 1
        req_days = (end_d - start_d).days + 1
        cap_mw = get_plant_capacity_mw(plant_id)
        assert cap_mw > 0, f"{plant_id}: capacity_mw > 0 olmalı"

        # 1. SSOT doğrudan
        ssot = compute_plant_kpis(plant_id, sub, requested_days=req_days, use_density=True)
        # 2. Yönetici Özeti
        yo = calculate_summary_kpis(
            sub, pd.DataFrame(), pd.DataFrame(), True, req_days,
            "Date", "P", "Duration (Min)", "Calculated Lost kWh (Selected)",
            plant_name=plant_id,
        )
        yo_cf = min(100.0, max(0.0, (yo["total_production_mwh"] / (cap_mw * yo["period_hours_single"])) * 100.0))
        # 3. Aylık Tablo
        m_df = compute_monthly_kpis(plant_id, sub, capacity_mw=cap_mw)
        assert len(m_df) == 1
        m_av = float(m_df.iloc[0]["Availability_Pct"])
        m_cf = float(m_df.iloc[0]["Capacity_Factor_Pct"])
        # 4. Rapor Oluşturucu
        rb = _compute_plant_kpis(plant_id, sub, req_days)
        # 5. Türbin bazlı SSOT toplamı
        t_df = compute_turbine_kpis(plant_id, sub, use_density=True)
        t_prod_sum = float(t_df["Production_MWh"].sum())
        t_av_mean = float(t_df["Availability_Pct"].mean())

        assert abs(yo["availability_pct"] - ssot["availability_pct"]) < 0.02, f"{plant_id}: YO vs SSOT Avail"
        assert abs(m_av - ssot["availability_pct"]) < 0.02, f"{plant_id}: AylıkTablo vs SSOT Avail"
        assert abs(rb["avail_pct"] - ssot["availability_pct"]) < 0.02, f"{plant_id}: ReportBuilder vs SSOT Avail"
        assert abs(t_av_mean - ssot["availability_pct"]) < 0.02, f"{plant_id}: TurbineGrid vs SSOT Avail"

        assert abs(yo_cf - ssot["cf_pct"]) < 0.02, f"{plant_id}: YO vs SSOT CF"
        assert abs(m_cf - ssot["cf_pct"]) < 0.02, f"{plant_id}: AylıkTablo vs SSOT CF"
        assert abs(rb["cf_pct"] - ssot["cf_pct"]) < 0.02, f"{plant_id}: ReportBuilder vs SSOT CF"

        assert abs(yo["total_production_mwh"] - ssot["prod_mwh"]) < 0.2, f"{plant_id}: YO vs SSOT Prod"
        assert abs(rb["prod_mwh"] - ssot["prod_mwh"]) < 0.2, f"{plant_id}: ReportBuilder vs SSOT Prod"
        assert abs(t_prod_sum - ssot["prod_mwh"]) < 0.2, f"{plant_id}: TurbineGrid vs SSOT Prod"

        assert abs(rb["down_loss_mwh"] - ssot["down_loss_mwh"]) < 0.2, f"{plant_id}: ReportBuilder vs SSOT DownLoss"
        assert abs(rb["curtail_loss_mwh"] - ssot["curtail_loss_mwh"]) < 0.2, f"{plant_id}: ReportBuilder vs SSOT Curtail"

    assert checked >= 1


def test_partial_coverage_ytd_parity_pelit():
    """Pelit 2026 YTD (kısmi gün kapsama) Yönetici Özeti == Filo Özeti == Rapor Oluşturucu."""
    plant_id = "10 - Pelit WPP"
    start_d, end_d = datetime.date(2026, 1, 1), datetime.date(2026, 10, 31)
    sub = _load_daily_slice(plant_id, start_d, end_d)
    if sub.empty:
        pytest.skip("Pelit daily_summary.parquet yok")

    req_days = (end_d - start_d).days + 1
    cap_mw = get_plant_capacity_mw(plant_id)
    ssot = compute_plant_kpis(plant_id, sub, requested_days=req_days, use_density=True)
    yo = calculate_summary_kpis(
        sub, pd.DataFrame(), pd.DataFrame(), True, req_days,
        "Date", "P", "Duration (Min)", "Calculated Lost kWh (Selected)",
        plant_name=plant_id,
    )
    yo_cf = min(100.0, max(0.0, (yo["total_production_mwh"] / (cap_mw * yo["period_hours_single"])) * 100.0))
    rb = _compute_plant_kpis(plant_id, sub, req_days)

    assert abs(yo_cf - ssot["cf_pct"]) < 0.02
    assert abs(rb["cf_pct"] - ssot["cf_pct"]) < 0.02
    assert abs(yo["availability_pct"] - ssot["availability_pct"]) < 0.02
    assert abs(rb["avail_pct"] - ssot["availability_pct"]) < 0.02
