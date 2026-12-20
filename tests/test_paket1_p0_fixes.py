"""PAKET 1 (P0) regresyon kilitleri: veri zehirlenmesi, çökme ve sahte telemetri.

Her test izoledir: tmp_path / bellek-içi DataFrame veya monkeypatch kullanılır,
`data/` dizinine yazılmaz, paralel çalıştırma gerektirmez.
"""
import inspect
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest


# ---------------------------------------------------------------------------
# P0-01: YAT aralığı yanlış-santral fallback'i
# ---------------------------------------------------------------------------
def test_curtailment_no_match_returns_empty():
    from loaders.metadata_loader import load_curtailment_intervals
    assert load_curtailment_intervals("Olmayan Test Santrali XYZ") == []


def test_curtailment_known_plant_returns_intervals():
    from loaders.metadata_loader import load_curtailment_intervals
    res = load_curtailment_intervals("9 - Saros WPP")
    assert isinstance(res, list) and len(res) > 0
    assert all(isinstance(iv, (list, tuple)) and len(iv) == 2 for iv in res)


# ---------------------------------------------------------------------------
# P0-03 + P0-04: majör filtre kanaması + derate ayrımı (Is_Derate)
# ---------------------------------------------------------------------------
def _fake_major_summary():
    return pd.DataFrame([
        {"ID": 1, "Türbin": "WTG-A", "Tip": "🛑 Tam Duruş",
         "Dönem İçi Duruş (Saat)": 5.0, "Dönem İçi Kayıp (MWh)": 10.0,
         "Is_Derate": False},
        {"ID": 2, "Türbin": "WTG-B", "Tip": "⚡ Güç Kısıtı",
         "Dönem İçi Duruş (Saat)": 0.0, "Dönem İçi Kayıp (MWh)": 5.0,
         "Is_Derate": True},
        {"ID": 3, "Türbin": "WTG-Z", "Tip": "🛑 Tam Duruş",
         "Dönem İçi Duruş (Saat)": 9.0, "Dönem İçi Kayıp (MWh)": 99.0,
         "Is_Derate": False},
    ])


def test_major_filter_unconditional_no_bleed_source_contract():
    src = Path("services/kpi_engine.py").read_text(encoding="utf-8")
    assert "if not _m_flt.empty" not in src


def test_major_derate_excluded_from_routine_split(monkeypatch):
    import services.major_downtime_service as mds
    import services.kpi_engine as ke
    monkeypatch.setattr(mds, "get_major_downtimes_summary_for_period",
                        lambda *a, **k: _fake_major_summary())
    # kpi_engine fonksiyon içinde import ettiği için kaynak modül patch'i yeterli
    dates = [datetime(2026, 8, 2) + timedelta(days=i) for i in range(5)]
    rows = []
    for d in dates:
        rows.append({"Date": d.date(), "Turbine": "WTG-A",
                     "Down_Loss_MWh": 10.0, "Down_Hours": 1.0})
        rows.append({"Date": d.date(), "Turbine": "WTG-B",
                     "Down_Loss_MWh": 10.0, "Down_Hours": 1.0})
    df = pd.DataFrame(rows)
    k = ke.compute_plant_kpis("Test P0-04 Santrali", df,
                              strip_boundary_tails=False)
    # WTG-Z (99 MWh) sızmamalı, WTG-B derate (5 MWh) routine'den düşmemeli
    assert k["major_down_loss_mwh"] == pytest.approx(10.0)
    assert k["routine_down_loss_mwh"] == pytest.approx(90.0)
    assert k["major_down_count"] == 1


def test_major_summary_has_is_derate_column(monkeypatch):
    import services.major_downtime_service as mds
    captured = {}

    def _fake_list(plant_id=None, include_archived=False):
        captured["plant_id"] = plant_id
        return pd.DataFrame([
            {"id": 1, "plant_id": "X", "turbine": "WTG-A",
             "component": "K1", "damage_reason": "r",
             "start_ts": "2026-08-05 00:00:00", "end_ts": "2026-08-05 05:00:00",
             "is_ongoing": 0, "event_type": "Tam Duruş",
             "power_limit_kw": None, "manual_lost_kwh": 10.0,
             "computed_lost_kwh": 0.0, "loss_source": "Manuel",
             "status": "Aktif"},
            {"id": 2, "plant_id": "X", "turbine": "WTG-B",
             "component": "K2", "damage_reason": "r",
             "start_ts": "2026-08-06 00:00:00", "end_ts": "2026-08-06 02:00:00",
             "is_ongoing": 0, "event_type": "Güç Kısıtı (Derate)",
             "power_limit_kw": 1500.0, "manual_lost_kwh": 5.0,
             "computed_lost_kwh": 0.0, "loss_source": "Manuel",
             "status": "Aktif"},
        ])

    monkeypatch.setattr(mds, "list_major_downtimes", _fake_list)
    out = mds.get_major_downtimes_summary_for_period("X", "2026-08-01", "2026-08-31")
    assert "Is_Derate" in out.columns
    by_turb = {r["Türbin"]: bool(r["Is_Derate"]) for _, r in out.iterrows()}
    assert by_turb == {"WTG-A": False, "WTG-B": True}
    assert float(out.loc[out["Türbin"] == "WTG-B", "Dönem İçi Duruş (Saat)"].iloc[0]) == 0.0


# ---------------------------------------------------------------------------
# P1-01: sanity iç-tüketim çift sayımı
# ---------------------------------------------------------------------------
def test_sanity_no_double_count_internal_cons():
    from services.kpi_engine import evaluate_kpi_sanity
    k = {"prod_mwh": 1000.0, "theo_mwh": 1080.0, "total_loss_mwh": 100.0,
         "overperf_mwh": 20.0, "internal_cons_mwh": 30.0, "oem_poss_mwh": 0.0}
    codes = [i["code"] for i in evaluate_kpi_sanity(k)]
    assert "ENERGY_BALANCE_OPEN" not in codes


# ---------------------------------------------------------------------------
# P0-10: load_turbine_metadata parametresiz çağrı
# ---------------------------------------------------------------------------
def test_load_turbine_metadata_takes_no_args():
    from loaders.metadata_loader import load_turbine_metadata
    assert len(inspect.signature(load_turbine_metadata).parameters) == 0


def test_no_positional_metadata_call_and_no_3450_fallback():
    src_m = Path("services/major_downtime_service.py").read_text(encoding="utf-8")
    src_p = Path("services/portfolio_perf_service.py").read_text(encoding="utf-8")
    assert "load_turbine_metadata(master_xlsx)" not in src_m
    assert "load_turbine_metadata(mx)" not in src_p
    assert "or 3450.0" not in src_m
    assert "None, None, 3450.0" not in src_m


# ---------------------------------------------------------------------------
# P0-11: derate tahmini event_type'tan türetilir
# ---------------------------------------------------------------------------
def test_forecast_derate_derived_from_event_type(monkeypatch):
    import repositories.major_downtime_repo as repo
    import services.forecast_service as fs

    def _fake_list(plant_id=None, include_archived=False):
        now = datetime.now()
        return pd.DataFrame([
            {"turbine": "WTG01", "is_ongoing": 1,
             "start_ts": now - timedelta(hours=1), "end_ts": None,
             "event_type": "Güç Kısıtı (Derate)", "power_limit_kw": 1500.0},
            {"turbine": "WTG02", "is_ongoing": 1,
             "start_ts": now - timedelta(hours=1), "end_ts": None,
             "event_type": "Tam Duruş", "power_limit_kw": None},
        ])

    monkeypatch.setattr(repo, "list_major_downtimes", _fake_list)
    c = fs.get_active_major_downtime_constraints("Test P0-11")
    assert c["WTG01"]["mode"] == "derate"
    assert c["WTG01"]["limit_kw"] == pytest.approx(1500.0)
    assert c["WTG02"]["mode"] == "stop"
    assert c["WTG02"]["limit_kw"] == 0.0


# ---------------------------------------------------------------------------
# P0-09: yaw anahtarları + availability SSOT + termal anomali şeması
# ---------------------------------------------------------------------------
def _yaw_producer_frame():
    return pd.DataFrame([
        {"Turbine": "T01", "Abs_Yaw_Bias": 6.0, "Power_Loss_Pct": 2.0,
         "Lost_MWh": 3.5, "Rec_PLC_Offset": -6.0, "Status": "Kalıcı sapma",
         "Signal_Flag": "ok"},
        {"Turbine": "T02", "Abs_Yaw_Bias": 20.0, "Power_Loss_Pct": 9.0,
         "Lost_MWh": 40.0, "Rec_PLC_Offset": -20.0, "Status": "ölçüm gürültüsü",
         "Signal_Flag": "sinyal-kalite"},
    ])


def _mini_scada():
    base = datetime(2026, 1, 5)
    rows = []
    for i in range(30):
        rows.append({"PCTimeStamp": base + timedelta(minutes=10 * i),
                     "Turbine": "T01",
                     "Nacelle Direction": 200.0,
                     "WindSpeed_ms": 8.0, "ActivePower_kW": 1500.0})
    return pd.DataFrame(rows)


def test_yaw_keys_match_producer_and_flag_filters(monkeypatch):
    import data_processor
    import services.anomaly_detection_service as ads
    monkeypatch.setattr(data_processor, "calculate_fleet_spatial_yaw_misalignment",
                        lambda **k: (_yaw_producer_frame(), {}))
    res = ads._evaluate_consolidated_anomalies_impl(
        df_scada=_mini_scada(), time_col="PCTimeStamp",
        wind_col="WindSpeed_ms", power_col="ActivePower_kW",
        active_plant="Olmayan Test Santrali", all_turbines=["T01", "T02"])
    yaw = [r for r in res if str(r.get("id", "")).startswith("YAW_")]
    assert [r["turbine"] for r in yaw] == ["T01"]
    assert yaw[0]["impact_mwh"] == pytest.approx(3.5)
    assert "PLC" in yaw[0]["action"]


def test_availability_no_fabrication_without_daily_summary():
    import services.anomaly_detection_service as ads
    res = ads._evaluate_consolidated_anomalies_impl(
        df_scada=_mini_scada(), time_col="PCTimeStamp",
        wind_col="WindSpeed_ms", power_col="ActivePower_kW",
        active_plant="Olmayan Test Santrali", all_turbines=["T01"])
    assert [r for r in res if str(r.get("id", "")).startswith("AVAIL_")] == []


def test_availability_zero_when_low_but_honest(monkeypatch):
    """SSOT yolu çalışırsa kayıp Down_Loss'tan gelir, 850 kW çarpanından değil."""
    import services.anomaly_detection_service as ads
    import services.kpi_engine as ke
    fake = pd.DataFrame([{"Turbine": "T01", "Availability_Pct": 80.0,
                          "Downtime_Hours": 4.0, "Down_Loss_MWh": 12.5}])
    monkeypatch.setattr(ke, "compute_turbine_kpis", lambda *a, **k: fake)
    # get_or_load_daily_summary fonksiyon-içi importludur; kaynak modül yamalanır:
    import loaders.event_processor as ep
    monkeypatch.setattr(ep, "get_or_load_daily_summary",
                        lambda *a, **k: pd.DataFrame([{"Date": "2026-01-05",
                                                       "Turbine": "T01"}]))
    from datetime import date
    res = ads._evaluate_consolidated_anomalies_impl(
        df_scada=_mini_scada(), time_col="PCTimeStamp",
        wind_col="WindSpeed_ms", power_col="ActivePower_kW",
        active_plant="Olmayan Test Santrali", all_turbines=["T01"],
        start_date=date(2026, 1, 1), end_date=date(2026, 1, 31))
    av = [r for r in res if str(r.get("id", "")).startswith("AVAIL_")]
    assert len(av) == 1 and av[0]["impact_mwh"] == pytest.approx(12.5)


def test_thermal_keys_match_consolidated_schema(monkeypatch):
    """Termal anomali ACT-34: get_fleet_matrix_cached(start, end) gerçek çağrı + summary_df'ten anomali."""
    import datetime as _dt
    import services.anomaly_detection_service as ads
    import services.thermal_service as ts

    calls = {}

    def _fake_fleet_matrix(start_date, end_date):
        calls["args"] = (start_date, end_date)
        summary_df = pd.DataFrame([
            {
                "Termal Anahtar": "TEST_T1",
                "Santral": "Olmayan Test Santrali",
                "Trafo": "T1",
                "Marka / MVA": "Test / 50 MVA",
                "Geçerli Veri (%)": 100.0,
                "Maks Sıcaklık (°C)": 95.5,
                "Bushing P95 Farkı (°C)": 7.2,
                "Durum": "🟠 Bushing İzle",
            },
            {
                "Termal Anahtar": "TEST_T2",
                "Santral": "Başka Test Santrali",
                "Trafo": "T2",
                "Marka / MVA": "Test / 50 MVA",
                "Geçerli Veri (%)": 100.0,
                "Maks Sıcaklık (°C)": 70.0,
                "Bushing P95 Farkı (°C)": 1.0,
                "Durum": "🟢 Normal",
            },
        ])
        return summary_df, pd.DataFrame()

    monkeypatch.setattr(ts, "get_fleet_matrix_cached", _fake_fleet_matrix)
    out = ads.evaluate_thermal_anomalies("Olmayan Test Santrali")

    # Fonksiyon iki tarih argümanıyla çağrılmalı (varsayılan son 30 gün, ISO string)
    start_s, end_s = calls["args"]
    assert _dt.date.fromisoformat(start_s) <= _dt.date.fromisoformat(end_s)
    assert ( _dt.date.fromisoformat(end_s) - _dt.date.fromisoformat(start_s) ).days == 30

    # Yalnız aktif santralin alarmlı satırı anomali üretmeli
    assert len(out) == 1
    need = {"detection_timestamp", "detection_type", "detection_method",
            "turbine", "category", "severity", "impact_mwh",
            "deviation_desc", "diagnosis", "action", "action_status"}
    for item in out:
        assert need.issubset(set(item.keys())), f"eksik anahtar: {item.keys()}"
    assert out[0]["turbine"] == "T1"
    assert out[0]["category"] == "Trafo Termal Anomali"
    assert out[0]["severity"] == "🟠 Yüksek"
    assert "Termal" in out[0]["deviation_desc"]


# ---------------------------------------------------------------------------
# P0-12: kaldırılan real-time sayfası & bax_realtime_service temizlik kilidi
# ---------------------------------------------------------------------------
def test_realtime_and_bax_service_removed():
    assert not Path("views/10_Real_Time.py").exists()
    assert not Path("services/bax_realtime_service.py").exists()
