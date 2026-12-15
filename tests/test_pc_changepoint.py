# -*- coding: utf-8 -*-
import datetime
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from services.pc_changepoint_service import (  # noqa: E402
    _find_event_log_evidence_cached,
    analyze_plant_changepoints,
    analyze_plant_synchronized_clusters,
    detect_regime_changepoints,
    detect_synchronized_changepoint_clusters,
)


def _make_daily_series(segment_specs, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = []
    vals = []
    cur = pd.Timestamp("2023-01-01")
    for days, mean_pct, std_pct in segment_specs:
        noise = rng.normal(loc=mean_pct, scale=std_pct, size=days)
        for v in noise:
            dates.append(cur)
            vals.append(float(v))
            cur += pd.Timedelta(days=1)
    return pd.DataFrame(
        {
            "Date": dates,
            "Net_Dev_Pct": vals,
            "Prod_MWh": [24.0] * len(dates),
        }
    )


def test_detect_degradation_step_down():
    df = _make_daily_series([(60, 3.0, 0.4), (60, -3.5, 0.4)], seed=101)
    res = detect_regime_changepoints(
        df, min_segment_days=25, min_delta_pct=1.5, min_t_stat=3.0
    )

    cps = res["changepoints"]
    assert len(cps) == 1
    cp = cps[0]
    expected_date = datetime.date(2023, 1, 1) + datetime.timedelta(days=60)
    assert cp["direction"] == "📉 Bozulma"
    assert abs((cp["date"] - expected_date).days) <= 2
    assert cp["before_pct"] > 2.0
    assert cp["after_pct"] < -2.5
    assert cp["delta_pct"] < -4.0
    assert cp["t_stat"] > 10.0
    assert len(res["regimes"]) == 2


def test_detect_recovery_after_degradation():
    df = _make_daily_series(
        [(60, 4.0, 0.5), (60, -3.0, 0.5), (60, 5.0, 0.5)], seed=202
    )
    res = detect_regime_changepoints(
        df, min_segment_days=25, min_delta_pct=1.5, min_t_stat=3.0
    )

    cps = res["changepoints"]
    assert len(cps) == 2
    assert cps[0]["direction"] == "📉 Bozulma"
    assert cps[1]["direction"] == "📈 İyileşme"
    assert cps[0]["date"] < cps[1]["date"]

    exp_d0 = datetime.date(2023, 1, 1) + datetime.timedelta(days=60)
    exp_d1 = datetime.date(2023, 1, 1) + datetime.timedelta(days=120)
    assert abs((cps[0]["date"] - exp_d0).days) <= 3
    assert abs((cps[1]["date"] - exp_d1).days) <= 3
    assert len(res["regimes"]) == 3


def test_stationary_series_no_false_changepoint():
    df = _make_daily_series([(150, 1.0, 0.8)], seed=303)
    res = detect_regime_changepoints(
        df, min_segment_days=25, min_delta_pct=1.5, min_t_stat=3.0
    )

    assert res["changepoints"] == []
    assert len(res["regimes"]) == 1
    assert set(["Rolling_14d_Pct", "Regime_Id", "Regime_Mean_Pct"]).issubset(
        res["daily_df"].columns
    )


def test_short_series_returns_empty_changepoints():
    df = _make_daily_series([(30, 0.5, 0.3)], seed=404)
    res = detect_regime_changepoints(df, min_segment_days=25)

    assert res["changepoints"] == []
    assert res["regimes"] == []
    assert "Regime_Mean_Pct" in res["daily_df"].columns


def test_bandirma_wtg14_and_wtg29_real_data():
    from config.data_paths import oku_scada

    scada_path = str(oku_scada("2 - Bandirma WPP"))
    if not os.path.exists(scada_path):
        pytest.skip("Bandirma scada.parquet bulunamadı.")

    res_abs = analyze_plant_changepoints(
        "2 - Bandirma WPP",
        min_segment_days=25,
        min_delta_pct=1.5,
        baseline_mode="absolute",
    )
    by_turb_abs = res_abs["by_turbine"]
    assert "WTG14" in by_turb_abs
    assert "WTG29" in by_turb_abs

    wtg14_cps = by_turb_abs["WTG14"]["changepoints"]
    wtg29_cps = by_turb_abs["WTG29"]["changepoints"]

    assert any(
        cp["direction"] == "📉 Bozulma"
        and cp["date"].year == 2023
        and cp["delta_pct"] <= -3.0
        for cp in wtg14_cps
    )
    # WTG29'un 2025/26 yukarı kırılmaları garanti eğrisinin çok üstünde
    # gerçekleştiği için dürüst sınıfla "Anormal Pozitif Kayma"dır (eski
    # "📈 İyileşme" etiketi mühendislik açısından yanıltıcıydı — Bölüm 4.1b);
    # yukarıdan sert dönüşler ise "Normalizasyon"dur.
    assert any(
        cp["direction"] == "⚠️ Anormal Pozitif Kayma (Sensör / Anemometre Şüphesi)"
        and cp["date"].year in (2025, 2026)
        and cp["delta_pct"] >= 2.0
        for cp in wtg29_cps
    )
    assert any(
        cp["direction"] == "🔄 Normalizasyon (Sensör Geri Dönüşü)"
        and cp["date"].year in (2025, 2026)
        and cp["delta_pct"] < 0
        for cp in wtg29_cps
    )

    res_rel = analyze_plant_changepoints(
        "2 - Bandirma WPP",
        min_segment_days=25,
        min_delta_pct=2.0,
        baseline_mode="peer_relative",
    )
    assert any(
        cp["direction"] == "📉 Bozulma" and cp["date"].year == 2023
        for cp in res_rel["by_turbine"]["WTG14"]["changepoints"]
    )
    assert any(
        cp["direction"] == "📈 İyileşme" and cp["date"].year in (2025, 2026)
        for cp in res_rel["by_turbine"]["WTG29"]["changepoints"]
    )


def test_stuck_alarm_counter_and_zero_oem_possible_guard():
    from loaders.daily_summary_builder import compute_pure_normal_mask

    ts = pd.date_range("2025-06-01 00:00", periods=4, freq="10min")
    df_scada = pd.DataFrame(
        {
            "PCTimeStamp": ts,
            "Turbine": ["WTG01"] * 4,
            "ActivePower_kW": [1500.0, 1500.0, 800.0, 0.0],
            "WindSpeed_ms": [9.0, 9.0, 9.0, 9.0],
            "HourCounters Average Run Avg.": [600.0, 600.0, 300.0, 0.0],
            # İlk 2 satırda takılı AlarmActive=600 (Run=600 ve P>0 iken!)
            # 3. satırda gerçek kısmi arıza (Run=300, Alarm=300)
            "HourCounters Average AlarmActive Avg.": [600.0, 600.0, 300.0, 600.0],
            # OEM PossiblePower 0.0 gelmiş -> Theo_kW'ye (1800 kW) düşmeli!
            # 1. satır limit=2000 (>1800 -> kısıt yok -> Pure=True)
            # 2. satır limit=1000 (<1800-20 -> gerçek kısıt -> Pure=False)
            "Grid Production PossiblePower Avg.": [0.0, 0.0, 0.0, 0.0],
            "ActivePowerLimit_kW": [2000.0, 1000.0, 2000.0, 2000.0],
        }
    )
    curves = {
        "PC_TEST": pd.DataFrame({"Wind": [0.0, 5.0, 9.0, 15.0], "Power": [0.0, 300.0, 1800.0, 3000.0]})
    }
    mask = compute_pure_normal_mask(
        df_scada,
        plant_name="TEST_PLANT",
        mapping={"WTG01": "PC_TEST"},
        curves=curves,
        turbine_meta={"WTG01": {"oem": "Vestas", "capacity_kw": 3000.0}},
    )
    assert list(mask) == [True, False, False, False]


def test_ingest_scada_drops_old_gap_filled_synthetic_values(tmp_path, monkeypatch):
    import config.data_paths as dp
    from services.ingestion_service import ingest_scada_dataframe

    scada_file = tmp_path / "scada.parquet"
    ts = pd.date_range("2025-05-01 00:00", periods=2, freq="10min")

    # Eski dosyada 1. satır sentetik Gap_Filled=True (AlarmActive=600, PossiblePower=0),
    # 2. satır ise gerçek ölçüm (Gap_Filled=False, WindDir_deg=180.0)
    df_old = pd.DataFrame(
        {
            "PCTimeStamp": ts,
            "Turbine": ["WTG01", "WTG01"],
            "ActivePower_kW": [0.0, 1200.0],
            "WindSpeed_ms": [8.0, 8.5],
            "WindDir_deg": [90.0, 180.0],
            "HourCounters Average AlarmActive Avg.": [600.0, 0.0],
            "Grid Production PossiblePower Avg.": [0.0, 1250.0],
            "Gap_Filled": [True, False],
        }
    )
    df_old.to_parquet(scada_file, index=False)

    monkeypatch.setattr(dp, "scada_path", lambda _p, mkdir=False: scada_file)
    monkeypatch.setattr(dp, "oku_scada", lambda _p: scada_file)
    monkeypatch.setattr(dp, "backups_dir", lambda _p, mkdir=False: tmp_path)
    import services.forecast_service as _fs
    monkeypatch.setattr(_fs, "get_or_create_bias_matrix", lambda *a, **kw: pd.DataFrame())

    # Yeni dosya sadece ActivePower_kW + WindSpeed_ms içeriyor (AlarmActive ve PossiblePower yok)
    df_new = pd.DataFrame(
        {
            "PCTimeStamp": ts,
            "Turbine": ["WTG01", "WTG01"],
            "ActivePower_kW": [1500.0, 1210.0],
            "WindSpeed_ms": [9.0, 8.5],
        }
    )

    out = ingest_scada_dataframe(df_new, "TEST_PLANT", auto_fill_gaps=False)
    out = out.sort_values("PCTimeStamp").reset_index(drop=True)

    # 1. satır (eski Gap_Filled=True idi): sentetik değerler sızmamış ve
    # ham OEM PossiblePower / AlarmActive kolonları tamamen düşürülmüş olmalı!
    assert bool(out.loc[0, "Gap_Filled"]) is False
    assert "HourCounters Average AlarmActive Avg." not in out.columns
    assert "Grid Production PossiblePower Avg." not in out.columns
    assert out.loc[0, "ActivePower_kW"] == 1500.0
    assert pd.isna(out.loc[0, "WindDir_deg"])

    # 2. satır (eski gerçek veriydi): eski gerçek WindDir_deg=180 korunmuş olmalı!
    assert bool(out.loc[1, "Gap_Filled"]) is False
    assert out.loc[1, "WindDir_deg"] == 180.0


def test_synchronized_cluster_detects_degradation_and_separates_directions():
    rows = [
        {"Türbin": "WTG01", "_sort_date": datetime.date(2026, 5, 14), "Tarih": "14.05.2026", "Öncesi (%)": 0.5, "Sonrası (%)": -2.5, "Değişim (Puan)": -3.0, "Güven (t)": 8.5},
        {"Türbin": "WTG02", "_sort_date": datetime.date(2026, 5, 15), "Tarih": "15.05.2026", "Öncesi (%)": 0.2, "Sonrası (%)": -2.6, "Değişim (Puan)": -2.8, "Güven (t)": 7.9},
        {"Türbin": "WTG03", "_sort_date": datetime.date(2026, 5, 16), "Tarih": "16.05.2026", "Öncesi (%)": 0.0, "Sonrası (%)": -2.4, "Değişim (Puan)": -2.4, "Güven (t)": 6.2},
        # Aynı gün ters yönde iyileşme: bozulma kümesine karışmamalı
        {"Türbin": "WTG04", "_sort_date": datetime.date(2026, 5, 15), "Tarih": "15.05.2026", "Öncesi (%)": -3.0, "Sonrası (%)": 0.5, "Değişim (Puan)": 3.5, "Güven (t)": 9.1},
        # Uzak tarihteki bireysel bozulma: kümeye girmemeli
        {"Türbin": "WTG05", "_sort_date": datetime.date(2026, 7, 10), "Tarih": "10.07.2026", "Öncesi (%)": 0.1, "Sonrası (%)": -3.2, "Değişim (Puan)": -3.3, "Güven (t)": 7.0},
    ]
    meta = {
        f"WTG0{i}": {"manufacturer": "Vestas", "model": "V112"}
        for i in range(1, 6)
    }

    res = detect_synchronized_changepoint_clusters(
        rows, window_days=2, min_turbines=2, plant_meta=meta
    )
    deg = res["degradation_clusters"]
    imp = res["improvement_clusters"]

    assert len(deg) == 1
    assert len(imp) == 0
    c = deg[0]
    assert c["turbines"] == ["WTG01", "WTG02", "WTG03"]
    assert c["span_days"] == 2
    assert c["same_oem"] is True
    assert c["same_model"] is True
    assert c["suspicion_level"] == "high"
    assert ("WTG02", datetime.date(2026, 5, 15)) in res["turbine_date_map"]
    assert ("WTG05", datetime.date(2026, 7, 10)) not in res["turbine_date_map"]


def test_synchronized_cluster_prevents_single_linkage_chaining():
    """1, 3, 5, 7 Mayıs kırılmaları window_days=2 ile 6 günlük tek kümeye zincirlenmemeli."""
    rows = [
        {"Türbin": "WTG01", "_sort_date": datetime.date(2026, 5, 1), "Tarih": "01.05.2026", "Değişim (Puan)": -2.5},
        {"Türbin": "WTG02", "_sort_date": datetime.date(2026, 5, 3), "Tarih": "03.05.2026", "Değişim (Puan)": -2.5},
        {"Türbin": "WTG03", "_sort_date": datetime.date(2026, 5, 5), "Tarih": "05.05.2026", "Değişim (Puan)": -2.5},
        {"Türbin": "WTG04", "_sort_date": datetime.date(2026, 5, 7), "Tarih": "07.05.2026", "Değişim (Puan)": -2.5},
    ]
    res = detect_synchronized_changepoint_clusters(rows, window_days=2, min_turbines=2)
    deg = res["degradation_clusters"]
    assert len(deg) == 2
    for c in deg:
        assert c["span_days"] <= 2
        assert c["turbine_count"] == 2


def test_synchronized_cluster_configurable_window_and_min_turbines():
    rows = [
        {"Türbin": "WTG01", "_sort_date": datetime.date(2026, 5, 10), "Tarih": "10.05.2026", "Değişim (Puan)": -2.2},
        {"Türbin": "WTG02", "_sort_date": datetime.date(2026, 5, 13), "Tarih": "13.05.2026", "Değişim (Puan)": -2.4},
    ]
    assert len(detect_synchronized_changepoint_clusters(rows, window_days=2, min_turbines=2)["degradation_clusters"]) == 0
    assert len(detect_synchronized_changepoint_clusters(rows, window_days=3, min_turbines=2)["degradation_clusters"]) == 1
    assert len(detect_synchronized_changepoint_clusters(rows, window_days=3, min_turbines=3)["degradation_clusters"]) == 0


def test_event_log_evidence_cross_check_matches_software_and_service(tmp_path):
    ev_fp = tmp_path / "event.parquet"
    df_ev = pd.DataFrame(
        {
            "Turbine": ["WTG01", "WTG02", "WTG01", "WTG09"],
            "Time from": pd.to_datetime([
                "2026-05-14 09:00",
                "2026-05-15 10:30",
                "2026-06-20 12:00",  # Pencere dışı
                "2026-05-14 11:00",  # Küme dışı türbin
            ]),
            "Time to": pd.to_datetime([
                "2026-05-14 09:45",
                "2026-05-15 11:00",
                "2026-06-20 13:00",
                "2026-05-14 12:00",
            ]),
            "Category": ["Manufacturer", "Scheduled maintenance", "Manufacturer", "Manufacturer"],
            "Event text": [
                "Software parameter update",
                "Software parameter update",
                "Software parameter update",
                "Software parameter update",
            ],
            "Comment": ["Noise mode changed", "Noise mode changed", "", ""],
        }
    )
    df_ev.to_parquet(ev_fp, index=False)

    specs = (
        ("deg_1_absolute", datetime.date(2026, 5, 14), datetime.date(2026, 5, 15), ("WTG01", "WTG02")),
    )
    ev_map = _find_event_log_evidence_cached(
        plant_id="TEST_EV_PLANT",
        event_path=str(ev_fp),
        event_mtime=os.path.getmtime(ev_fp),
        cluster_specs=specs,
        pad_days=2,
    )
    info = ev_map["deg_1_absolute"]
    assert info["matched_turbines"] == ["WTG01", "WTG02"]
    assert info["matched_events_count"] == 2
    assert info["has_software_keyword"] is True
    assert info["top_events"][0]["Türbin Adedi"] == 2


def test_real_bandirma_synchronized_clusters_runs_cleanly():
    from config.data_paths import oku_scada

    if not os.path.exists(str(oku_scada("2 - Bandirma WPP"))):
        pytest.skip("Bandirma scada.parquet bulunamadı.")
    res = analyze_plant_synchronized_clusters(
        "2 - Bandirma WPP",
        min_segment_days=25,
        min_delta_pct=1.5,
        baseline_mode="absolute",
        window_days=2,
        min_turbines=2,
        include_event_evidence=True,
    )
    assert isinstance(res["degradation_clusters"], list)
    assert isinstance(res["improvement_clusters"], list)
    assert isinstance(res["turbine_date_map"], dict)


def test_cluster_alerts_restricted_to_owner_user():
    from utils.role_manager import is_owner_user

    assert is_owner_user("mskaraoglu") is True
    assert is_owner_user("MSKaraoglu ") is True
    assert is_owner_user("admin") is False
    assert is_owner_user("zozmen") is False
    assert is_owner_user("") is False
