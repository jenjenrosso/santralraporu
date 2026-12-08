"""
Filo Modu SSOT KPI, Sınır Kuyruğu (Boundary Tail) Koruması ve Saros Güç Limiti
Çift Sayım / Ölçek Regresyon Testleri.
"""
from __future__ import annotations

import datetime
import numpy as np
import pandas as pd
import pytest

from loaders.daily_summary_builder import build_daily_summary
from loaders.event_processor import process_scada_data
from services.ingestion_service import trim_scada_boundary_tails
from services.kpi_engine import (
    compute_fleet_kpis,
    compute_fleet_monthly_kpis,
    compute_fleet_turbine_kpis,
    compute_plant_kpis,
    strip_boundary_tail_days,
)
from services.portfolio_perf_service import load_portfolio_turbine_perf
from services.report_builder_service import discover_report_plants
from views.components.fleet_mode_loader import _is_excluded_plant_dir, list_fleet_wind_plants


def _make_daily_plant_df(
    dates: list[datetime.date],
    turbines: list[str],
    prod_per_turb_day: float,
    run_h_per_turb_day: float,
    down_h_per_turb_day: float,
    has_counter: bool,
    ext_grid_h_per_turb_day: float = 0.0,
    wind_mean: float = 8.0,
    scada_count: int = 144,
) -> pd.DataFrame:
    rows = []
    for d in dates:
        for t in turbines:
            rows.append({
                "Date": pd.Timestamp(d),
                "Turbine": t,
                "Prod_MWh": prod_per_turb_day,
                "Prod_Clip_MWh": prod_per_turb_day,
                "Internal_Cons_MWh": 0.0,
                "Scada_Count": scada_count,
                "Theo_MWh": prod_per_turb_day,
                "Theo_MWh_IEC": prod_per_turb_day,
                "Down_Hours": down_h_per_turb_day,
                "External_Grid_Hours": ext_grid_h_per_turb_day,
                "Run_Hours": run_h_per_turb_day,
                "Has_Run_Counter": has_counter,
                "Down_Loss_MWh_IEC": 0.0,
                "Down_Loss_MWh_Standart": 0.0,
                "Micro_Down_Loss_MWh_IEC": 0.0,
                "Curtail_Loss_MWh_IEC": 0.0,
                "Curtail_Down_Loss_MWh_IEC": 0.0,
                "Curtail_Derate_Loss_MWh_IEC": 0.0,
                "Derate_Loss_MWh_IEC": 0.0,
                "Underperf_MWh_IEC": 0.0,
                "Overperf_MWh_IEC": 0.0,
                "Wind_Mean": wind_mean,
                "Fault_Count": 1 if down_h_per_turb_day > 0 else 0,
            })
    return pd.DataFrame(rows)


def test_fleet_kpis_unequal_plant_periods_weighted_cf_and_availability(monkeypatch):
    """Farklı gün kapsamlı santrallerde Filo CF (MW-saat) ve Avail (türbin-saat) ağırlıklı kapanır."""
    import services.kpi_engine as ke

    cap_map = {"PLANT_A": 100.0, "PLANT_B": 200.0, "PLANT_C": 50.0}
    monkeypatch.setattr(ke, "get_plant_capacity_mw", lambda pid, turbines=None, turbine_meta_all=None: cap_map.get(pid, 0.0))

    # Plant A: 100 gün (100 MW, 20 sayaçlı türbin), CF=%40, Avail=%95
    dates_a = [datetime.date(2026, 1, 1) + datetime.timedelta(days=i) for i in range(100)]
    df_a = _make_daily_plant_df(
        dates_a, [f"WTG{i:02d}" for i in range(1, 21)],
        prod_per_turb_day=48.0,  # 20 * 48 = 960 MWh/gün -> 960/(100*24)=40%
        run_h_per_turb_day=22.8,  # 22.8/24 = 95%
        down_h_per_turb_day=1.2,
        has_counter=True,
        wind_mean=9.0,
    )
    # Plant B: 10 gün (200 MW, 40 sayaçlı türbin), CF=%30, Avail=%90
    dates_b = [datetime.date(2026, 4, 1) + datetime.timedelta(days=i) for i in range(10)]
    df_b = _make_daily_plant_df(
        dates_b, [f"WTG{i:02d}" for i in range(1, 41)],
        prod_per_turb_day=36.0,  # 40 * 36 = 1440 MWh/gün -> 1440/(200*24)=30%
        run_h_per_turb_day=21.6,  # 21.6/24 = 90%
        down_h_per_turb_day=2.4,
        has_counter=True,
        wind_mean=7.0,
    )
    # Plant C: 10 gün (50 MW, 10 event-log türbin), CF=%20, Avail=%80
    df_c = _make_daily_plant_df(
        dates_b, [f"WTG{i:02d}" for i in range(1, 11)],
        prod_per_turb_day=24.0,  # 10 * 24 = 240 MWh/gün -> 240/(50*24)=20%
        run_h_per_turb_day=0.0,
        down_h_per_turb_day=4.8,  # 1 - 4.8/24 = 80%
        has_counter=False,
        wind_mean=6.0,
    )

    fk = compute_fleet_kpis({"PLANT_A": df_a, "PLANT_B": df_b, "PLANT_C": df_c}, requested_days=100)

    # Beklenen CF: (96000 + 14400 + 2400) / (100*2400 + 200*240 + 50*240) = 112800 / 300000 = 37.60%
    assert fk["cf_pct"] == pytest.approx(37.60, abs=0.02)
    # Beklenen Avail (türbin-saat): (20*2400*0.95 + 40*240*0.90 + 10*240*0.80) / (48000+9600+2400) = 56160 / 60000 = 93.60%
    assert fk["availability_pct"] == pytest.approx(93.60, abs=0.02)
    assert fk["availability_source"] == "hybrid_scada_event"
    assert fk["coverage_summary"]["has_unequal_coverage"] is True
    assert fk["coverage_summary"]["min_covered_days"] == 10
    assert fk["coverage_summary"]["max_covered_days"] == 100
    assert fk["coverage_summary"]["common_start_date"] == datetime.date(2026, 4, 1)
    assert fk["coverage_summary"]["common_end_date"] == datetime.date(2026, 4, 10)


def test_fleet_monthly_kpis_only_uses_active_plants_per_month(monkeypatch):
    """Aylık filo tablosu her ayda yalnızca o ayda verisi olan santrallerin kapasitesini kullanır."""
    import services.kpi_engine as ke

    cap_map = {"PLANT_A": 100.0, "PLANT_B": 200.0}
    monkeypatch.setattr(ke, "get_plant_capacity_mw", lambda pid, turbines=None, turbine_meta_all=None: cap_map.get(pid, 0.0))

    jan = [datetime.date(2026, 1, d) for d in range(1, 32)]
    feb = [datetime.date(2026, 2, d) for d in range(1, 29)]
    df_a = _make_daily_plant_df(jan + feb, ["WTG01", "WTG02"], prod_per_turb_day=480.0, run_h_per_turb_day=24.0, down_h_per_turb_day=0.0, has_counter=True)
    df_b = _make_daily_plant_df(feb, ["WTG01", "WTG02", "WTG03", "WTG04"], prod_per_turb_day=360.0, run_h_per_turb_day=21.6, down_h_per_turb_day=2.4, has_counter=True)

    fm = compute_fleet_monthly_kpis({"PLANT_A": df_a, "PLANT_B": df_b})
    assert len(fm) == 2

    m1 = fm[fm["Month_Str"] == "2026-01"].iloc[0]
    assert m1["Active_Plants"] == 1
    assert m1["Capacity_MW"] == pytest.approx(100.0, abs=0.01)
    assert m1["Capacity_Factor_Pct"] == pytest.approx(40.0, abs=0.02)
    assert m1["Availability_Pct"] == pytest.approx(100.0, abs=0.02)

    m2 = fm[fm["Month_Str"] == "2026-02"].iloc[0]
    assert m2["Active_Plants"] == 2
    assert m2["Capacity_MW"] == pytest.approx(300.0, abs=0.01)
    # 100MW*%40 + 200MW*%30 -> 100/300 = %33.33
    assert m2["Capacity_Factor_Pct"] == pytest.approx(33.33, abs=0.02)
    # 2 türbin*%100 + 4 türbin*%90 -> 560/6 = %93.33
    assert m2["Availability_Pct"] == pytest.approx(93.33, abs=0.02)


def test_strip_boundary_tail_days_drops_1h_spillover_keeps_full_day():
    """Sınır kuyruğu: ≤6 dilim (≤1 sa) izole uç gün elenir; 144 dilim tam gün ve tek-gün sorgu korunur."""
    jan = [datetime.date(2026, 1, d) for d in range(1, 32)]
    df_main = _make_daily_plant_df(jan, ["WTG01", "WTG02"], 10.0, 24.0, 0.0, True, scada_count=144)
    df_start_tail = _make_daily_plant_df([datetime.date(2025, 12, 31)], ["WTG01", "WTG02"], 0.1, 1.0, 0.0, True, scada_count=6)
    df_end_tail = _make_daily_plant_df([datetime.date(2026, 2, 1)], ["WTG01", "WTG02"], 0.05, 0.17, 0.0, True, scada_count=1)
    df_with_tails = pd.concat([df_start_tail, df_main, df_end_tail], ignore_index=True)

    cleaned, dropped = strip_boundary_tail_days(df_with_tails)
    assert len(dropped) == 2
    assert {x["date"] for x in dropped} == {"2025-12-31", "2026-02-01"}
    assert cleaned["Date"].dt.date.min() == datetime.date(2026, 1, 1)
    assert cleaned["Date"].dt.date.max() == datetime.date(2026, 1, 31)

    # Tam gün (144 dilim — Pelit 01.11.2026 vakası) KESİNLİKLE korunmalı!
    df_full_feb1 = _make_daily_plant_df([datetime.date(2026, 2, 1)], ["WTG01", "WTG02"], 10.0, 24.0, 0.0, True, scada_count=144)
    cleaned_full, dropped_full = strip_boundary_tail_days(pd.concat([df_main, df_full_feb1], ignore_index=True))
    assert dropped_full == []
    assert cleaned_full["Date"].dt.date.max() == datetime.date(2026, 2, 1)

    # Tek günlük sorgu (Son 24 Saat / tek gün seçimi) KESİNLİKLE korunmalı!
    cleaned_one, dropped_one = strip_boundary_tail_days(df_end_tail)
    assert dropped_one == []
    assert len(cleaned_one) == len(df_end_tail)


def test_trim_scada_boundary_tails_ingestion_guard():
    """Ingestion sınır kırpıcı: 00:00 ve 23:00-23:50 sızıntılarını temizler, 144 dilim tam güne dokunmaz."""
    ts_main = pd.date_range("2026-11-01 00:00", "2026-11-05 23:50", freq="10min")
    ts_start_tail = pd.date_range("2026-10-31 23:00", "2026-10-31 23:50", freq="10min")  # 6 dilim
    ts_end_tail = pd.DatetimeIndex([pd.Timestamp("2026-12-01 00:00")])  # 1 dilim
    ts_all = ts_start_tail.append(ts_main).append(ts_end_tail)
    df_sc = pd.DataFrame({
        "PCTimeStamp": list(ts_all) * 2,
        "Turbine": ["WTG01"] * len(ts_all) + ["WTG02"] * len(ts_all),
        "ActivePower_kW": 1500.0,
    })

    out, info = trim_scada_boundary_tails(df_sc, time_col="PCTimeStamp")
    assert {x["date"] for x in info} == {"2026-10-31", "2026-12-01"}
    assert pd.to_datetime(out["PCTimeStamp"]).min() == pd.Timestamp("2026-11-01 00:00")
    assert pd.to_datetime(out["PCTimeStamp"]).max() == pd.Timestamp("2026-11-05 23:50")

    # Tam gün 01.12 (144 dilim) varsa ASLA kırpılmaz
    ts_full_dec1 = pd.date_range("2026-12-01 00:00", "2026-12-01 23:50", freq="10min")
    ts_ok = ts_main.append(ts_full_dec1)
    df_ok = pd.DataFrame({"PCTimeStamp": ts_ok, "Turbine": "WTG01", "ActivePower_kW": 1500.0})
    out_ok, info_ok = trim_scada_boundary_tails(df_ok, time_col="PCTimeStamp")
    assert info_ok == []
    assert len(out_ok) == len(df_ok)


def test_event_processor_never_corrupts_5mw_active_power_limit():
    """5.5+ MW türbinlerde Active Power Limit (5530 kW) ve Active Power (5200 kW) 0.006 ile çarpılmaz."""
    ts = pd.date_range("2026-11-01 00:00", periods=6, freq="10min")
    df_raw = pd.DataFrame({
        "PCTimeStamp": ts,
        "Turbine": ["WTG01"] * 6,
        "Active Power": [5200.0] * 6,
        "Active Power Limit": [5530.0] * 6,
        "Internal Power Limit": [5530.0] * 6,
        "Wind Speed": [13.5] * 6,
    })
    out = process_scada_data(df_raw, version=2)
    assert float(out["Active Power Limit"].mean()) == pytest.approx(5530.0, abs=0.1)
    assert float(out["Active Power"].mean()) == pytest.approx(5200.0, abs=0.1)


def test_split_limit_daily_summary_never_double_counts_even_with_low_generic_limit():
    """Ayrışık External/Internal limit varsa bozuk düşük ActivePowerLimit_kW olsa bile çift sayım olmaz."""
    ts = pd.date_range("2026-10-03 00:00", periods=12, freq="10min")
    df_sc = pd.DataFrame({
        "PCTimeStamp": ts,
        "Turbine": ["WTG23"] * 12,
        "ActivePower_kW": [3000.0] * 6 + [4000.0] * 6,
        "WindSpeed_ms": [14.0] * 12,
        "AmbientTemp_C": [15.0] * 12,
        "Internal Power Limit": [4000.0] * 12,
        "External Power Limit": [3000.0] * 6 + [6636.0] * 6,
        # Eski bozulmuş ölçekli genel limit (33.18 < 50) mevcut olsa bile:
        "ActivePowerLimit_kW": [33.18] * 12,
    })
    pc_curve = pd.DataFrame({"Wind": [0.0, 3.0, 10.0, 14.0, 25.0], "Power": [0.0, 0.0, 4500.0, 5530.0, 5530.0]})
    ds = build_daily_summary(
        "SYNTH_GE",
        df_sc,
        df_event=pd.DataFrame(),
        mapping={"WTG23": "GE55"},
        curves={"GE55": pc_curve},
        turbine_meta={"WTG23": {"oem": "GE", "capacity_kw": 5530.0}},
    )
    assert len(ds) == 1
    r = ds.iloc[0]
    total_loss = (
        float(r["Down_Loss_MWh_IEC"])
        + float(r["Curtail_Loss_MWh_IEC"])
        + float(r["Derate_Loss_MWh_IEC"])
        + float(r["Underperf_MWh_IEC"])
    )
    balance_gap = (float(r["Prod_Clip_MWh"]) + total_loss - float(r["Overperf_MWh_IEC"])) - float(r["Theo_MWh_IEC"])
    assert abs(balance_gap) < 0.05
    assert float(r["Curtail_Derate_Loss_MWh_IEC"]) > 0.0
    assert float(r["Derate_Loss_MWh_IEC"]) > 0.0
    assert float(r["Underperf_MWh_IEC"]) < 0.05


def test_list_fleet_wind_plants_excludes_test_folders():
    assert _is_excluded_plant_dir("TEST_PLANT") is True
    assert _is_excluded_plant_dir("test_foo") is True
    assert _is_excluded_plant_dir("Tümü") is True
    assert _is_excluded_plant_dir("Aksu HPP") is True
    assert _is_excluded_plant_dir("9 - Saros WPP") is False

    fleet = list_fleet_wind_plants()
    report_plants = discover_report_plants()
    assert all("test" not in p.lower() for p in fleet)
    assert all("test" not in p.lower() for p in report_plants)


def test_cross_module_fleet_parity_real_disk_data():
    """Gerçek disk verisinde (2023-2026) Filo Motoru == Portföy Servisi ve Saros bilançosu kapalı."""
    from loaders.event_processor import get_or_load_daily_summary

    s_d, e_d = datetime.date(2023, 1, 1), datetime.date(2026, 11, 30)
    s_ts, e_ts = pd.Timestamp(s_d), pd.Timestamp(e_d)
    plants = list_fleet_wind_plants()
    if len(plants) < 5:
        pytest.skip("Gerçek filo disk verisi tam değil")

    by_plant = {}
    for pid in plants:
        df = get_or_load_daily_summary(pid)
        if df is None or df.empty:
            continue
        df = df.copy()
        df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
        sub = df[(df["Date"] >= s_ts) & (df["Date"] <= e_ts)].copy()
        if not sub.empty:
            by_plant[pid] = sub

    fk = compute_fleet_kpis(by_plant, requested_days=(e_d - s_d).days + 1, use_density=True)
    # Eski hatalı değerler (%10.36 CF, %62.82 Avail, 15.228 MWh Majör) asla geri dönemez
    assert fk["cf_pct"] > 30.0
    assert fk["availability_pct"] > 90.0
    assert fk["major_down_loss_mwh"] > 80000.0
    assert fk["major_down_count"] >= 70

    # Portföy servisi ağırlıklı CF & Availability == Filo SSOT (±0.05 puan)
    df_port, _ = load_portfolio_turbine_perf(s_d, e_d)
    p_cf = float(df_port["Production_MWh"].sum()) / float((df_port["Rated_MW"] * df_port["Period_Hours"]).sum()) * 100.0
    p_av = float(df_port["Effective_Avail_Hours"].sum()) / float(df_port["Period_Hours"].sum()) * 100.0
    assert abs(p_cf - fk["cf_pct"]) < 0.05
    assert abs(p_av - fk["availability_pct"]) < 0.05

    # Aylık filo tablosu: Ocak 2023 sadece Bandırma (91.05 MW, CF > %35)
    fm = compute_fleet_monthly_kpis(by_plant)
    m_jan23 = fm[fm["Month_Str"] == "2023-01"].iloc[0]
    assert m_jan23["Active_Plants"] == 1
    assert m_jan23["Capacity_MW"] == pytest.approx(91.05, abs=0.1)
    assert m_jan23["Capacity_Factor_Pct"] > 35.0

    # Türbin bazlı filo tablosu: hiçbir türbinde Rated_MW = 0 kalmamış olmalı
    ft = compute_fleet_turbine_kpis(by_plant, use_density=True)
    assert len(ft) == fk["turbine_count"]
    assert int((ft["Rated_MW"] <= 0).sum()) == 0
    assert int((ft["Capacity_Factor_Pct"] <= 0).sum()) == 0

    # Saros bilançosu tam kapalı olmalı
    if "9 - Saros WPP" in by_plant:
        ks = compute_plant_kpis("9 - Saros WPP", by_plant["9 - Saros WPP"], use_density=True)
        gap_s = (ks["prod_mwh"] + ks["total_loss_mwh"] - ks["overperf_mwh"]) - ks["theo_mwh"]
        assert abs(gap_s) < 5.0
        assert not any(i["code"] == "ENERGY_BALANCE_OPEN" for i in ks["sanity_issues"])

    # Rapor Oluşturucu (report_builder_service) çoklu-santral özeti SSOT ile birebir örtüşmeli
    from services.report_builder_service import build_report_bundle
    bundle = build_report_bundle(
        plants=list(by_plant.keys()),
        start_date=s_d,
        end_date=e_d,
        selected_blocks=["perf_kpi_summary"],
    )
    sec = next(s for s in bundle["sections"] if s["id"] == "perf_kpi_summary")
    kpi_dict = dict(sec["kpis"])
    rb_cf = float(kpi_dict["Kapasite Faktörü"].replace("%", "").strip())
    rb_av = float(kpi_dict["Emre Amadelik"].replace("%", "").strip())
    assert abs(rb_cf - fk["cf_pct"]) < 0.15
    assert abs(rb_av - fk["availability_pct"]) < 0.05
