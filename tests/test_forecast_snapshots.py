# -*- coding: utf-8 -*-
"""Günlük 09:30 Sabit Tahmin Anlık Görüntü (Snapshot), D+1 GÖP ve 24s Kota Kilidi Testleri."""

import datetime
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from repositories.forecast_snapshot_repo import (
    has_snapshot_run,
    list_plant_snapshots,
    record_snapshot_run,
    save_plant_snapshot_rows,
)
from services.forecast_snapshot_service import (
    SNAPSHOT_SLOT_LABEL,
    get_latest_snapshot_slot,
    get_next_snapshot_slot,
)


# ---------------------------------------------------------------------------
# 1) Slot zamanlama — günde tek 09:30 slotu
# ---------------------------------------------------------------------------
def test_wall_clock_single_0930_slot_never_drifts():
    # 09:29 → en son dün 09:30, sıradaki bugün 09:30
    assert get_latest_snapshot_slot(datetime.datetime(2026, 12, 19, 9, 29))[:2] == ("2026-12-18", "09:30")
    assert get_next_snapshot_slot(datetime.datetime(2026, 12, 19, 9, 29))[:2] == ("2026-12-19", "09:30")

    # 09:30 → bugünün slotu yakalandı, sıradaki yarın 09:30
    latest = get_latest_snapshot_slot(datetime.datetime(2026, 12, 19, 9, 30))
    nxt = get_next_snapshot_slot(datetime.datetime(2026, 12, 19, 9, 30))
    assert latest[:2] == ("2026-12-19", "09:30")
    assert latest[2] == datetime.datetime(2026, 12, 19, 9, 30)
    assert nxt[:2] == ("2026-12-20", "09:30")

    # 21:15 → en son bugün 09:30, sıradaki yarın 09:30
    assert get_latest_snapshot_slot(datetime.datetime(2026, 12, 19, 21, 15))[:2] == ("2026-12-19", "09:30")
    assert get_next_snapshot_slot(datetime.datetime(2026, 12, 19, 21, 15))[:2] == ("2026-12-20", "09:30")
    assert SNAPSHOT_SLOT_LABEL == "09:30"


# ---------------------------------------------------------------------------
# 2) Repository — değişmezlik (immutable), OK/PARTIAL ve birikimli run kaydı
# ---------------------------------------------------------------------------
def _row(target_ts="2026-12-20 00:00:00", horizon=15, pred=42.5, **extra):
    base = {
        "target_ts": target_ts,
        "horizon_hours": horizon,
        "pred_v2_mwh": pred,
        "pred_v1_mwh": 45.0,
        "wind_speed_100m": 11.2,
        "calibrated_wind_ms": 11.5,
        "icing_risk_pct": 0.0,
        "wind_direction_100m": 215.0,
        "temp_c": 8.5,
    }
    base.update(extra)
    return base


def test_snapshot_repo_immutable_on_rewrite(tmp_path: Path):
    db = tmp_path / "test_snaps.db"
    assert has_snapshot_run("2026-12-19", "09:30", db_path=db) is False

    n1 = save_plant_snapshot_rows(
        "2026-12-19", "09:30", "2026-12-19 09:30:05", "2 - Bandirma WPP",
        [_row(pred=42.5)], db_path=db,
    )
    assert n1 == 1
    # Aynı anahtar farklı tahminle tekrar yazılmaya çalışılsa da satır DEĞİŞMEZ
    n2 = save_plant_snapshot_rows(
        "2026-12-19", "09:30", "2026-12-19 09:45:00", "2 - Bandirma WPP",
        [_row(pred=99.9, temp_c=-5.0, wind_direction_100m=10.0)], db_path=db,
    )
    assert n2 == 0  # yeni eklenen satır sayısı 0

    df = list_plant_snapshots("2 - Bandirma WPP", days_back=36500, db_path=db)
    assert len(df) == 1
    assert float(df["pred_v2_mwh"].iloc[0]) == 42.5
    assert str(df["run_ts"].iloc[0]).endswith("09:30:05")
    assert float(df["temp_c"].iloc[0]) == 8.5
    assert float(df["wind_direction_100m"].iloc[0]) == 215.0
    assert "wind_direction_100m" in df.columns


def test_snapshot_run_partial_allows_retry_and_ok_not_downgraded(tmp_path: Path):
    db = tmp_path / "runs.db"
    record_snapshot_run("2026-12-19", "09:30", "2026-12-19 09:30:00", "PARTIAL", 8, 192, "2 eksik", db_path=db)
    # PARTIAL "alındı" sayılmaz → eksik santrallerin telafisine izin verilir
    assert has_snapshot_run("2026-12-19", "09:30", db_path=db) is False

    # Retry: kalan 2 santral tamamlandı, mevcut 8'in satırları INSERT OR IGNORE ile korundu
    record_snapshot_run("2026-12-19", "09:30", "2026-12-19 10:00:00", "OK", 10, 48, "", db_path=db)
    assert has_snapshot_run("2026-12-19", "09:30", db_path=db) is True

    with sqlite3.connect(str(db)) as conn:
        r = conn.execute(
            "SELECT status, plants_count, rows_count FROM snapshot_runs WHERE run_date='2026-12-19' AND run_slot='09:30'"
        ).fetchone()
    assert r == ("OK", 10, 240)  # 192 + 48 birikimli, plants_count 10

    # Sonradan gelen PARTIAL/ERROR çağrısı mevcut OK kaydını geriye düşürmez
    record_snapshot_run("2026-12-19", "09:30", "2026-12-19 11:00:00", "PARTIAL", 1, 0, "tekrar", db_path=db)
    assert has_snapshot_run("2026-12-19", "09:30", db_path=db) is True
    with sqlite3.connect(str(db)) as conn:
        r2 = conn.execute(
            "SELECT status, plants_count, rows_count FROM snapshot_runs WHERE run_date='2026-12-19' AND run_slot='09:30'"
        ).fetchone()
    assert r2 == ("OK", 10, 240)


def test_capture_skips_without_http_when_slot_already_ok(tmp_path: Path, monkeypatch):
    import services.forecast_snapshot_service as fss

    db = tmp_path / "skip.db"
    record_snapshot_run("2026-12-19", "09:30", "2026-12-19 09:30:00", "OK", 10, 240, db_path=db)

    def _boom(*a, **k):
        raise AssertionError("Open-Meteo/snapshot hesaplaması çağrılmamalı — 24 saat kota kilidi")

    monkeypatch.setattr(fss, "compute_plant_24h_snapshot", _boom)
    res = fss.capture_all_plants_snapshot(
        slot_date="2026-12-19",
        slot_label="09:30",
        slot_dt=datetime.datetime(2026, 12, 19, 9, 30),
        force=True,  # force bile üzerine yazmaz / dış istek atmaz
        db_path=db,
    )
    assert res["skipped"] is True
    assert res["reason"] == "already_captured"


# ---------------------------------------------------------------------------
# 3) compute_plant_24h_snapshot — D+1 00:00..23:00 tam 24 saat, rüzgâr yönü & sıcaklık
# ---------------------------------------------------------------------------
def _synthetic_7day_df():
    """2026-12-19 00:00'ten itibaren 7 gün (168 saat) sentetik Open-Meteo çerçevesi."""
    times = pd.date_range("2026-12-19 00:00:00", periods=168, freq="h")
    idx = np.arange(len(times), dtype=float)
    return pd.DataFrame(
        {
            "time": times,
            "wind_speed_100m": 6.0 + (idx % 5.0) * 0.5,
            "wind_direction_100m": (200.0 + (idx % 40.0)) % 360.0,
            "temperature_2m": 7.5 + (idx % 24.0) * 0.1,
            "surface_pressure": 1010.0,
            "relative_humidity_2m": 70.0,
            "dew_point_2m": 2.0,
        }
    )


def _patch_forecast_env(monkeypatch, df_raw):
    import services.forecast_service as fs
    import services.forecast_snapshot_service as fss
    import services.solar_forecast_service as sfs
    from utils.config_manager import config as plant_cfg

    monkeypatch.setattr(plant_cfg, "get_center_turbine_coordinates", lambda pid: (40.0, 27.0, "T01", "T01"))
    monkeypatch.setattr(fss, "_resolve_plant_turbines", lambda *a, **k: ["T01"])

    seen = {"weather_calls": []}

    def _fake_weather(lat, lon, days=7, force_refresh=False):
        seen["weather_calls"].append({"days": days, "force_refresh": force_refresh})
        return df_raw.copy()

    monkeypatch.setattr(fs, "fetch_advanced_weather_forecast", _fake_weather)

    def _fake_bias(pid, df, df_scada=None):
        out = df.copy()
        out["calibrated_wind_speed"] = out["wind_speed_100m"] * 1.02
        return out

    monkeypatch.setattr(fs, "apply_adaptive_bias_correction", _fake_bias)
    monkeypatch.setattr(fs, "compute_spatial_directional_ratios", lambda *a, **k: pd.DataFrame())
    monkeypatch.setattr(fs, "get_active_major_downtime_constraints", lambda _p: {})
    monkeypatch.setattr(fs, "compute_empirical_realization_profile", lambda *a, **k: pd.DataFrame())
    monkeypatch.setattr(fs, "compute_icing_realization_matrix", lambda *a, **k: pd.DataFrame())

    def _fake_v2(df_fc=None, **kwargs):
        out = df_fc.copy()
        out["V2_Realistic_MWh"] = 10.0
        out["V1_Catalog_MWh"] = 11.0
        out["icing_risk_pct"] = 0.0
        return out, {}

    monkeypatch.setattr(fs, "apply_forecast_v2_realization", _fake_v2)

    ges_seen = {"calls": []}

    def _fake_ges(days=7, tilt_deg=30.0, apply_snapshot_mos=True, force_refresh=False):
        ges_seen["calls"].append({"days": days, "force_refresh": force_refresh})
        g_times = pd.date_range("2026-12-19 00:00:00", periods=168, freq="h")
        hours = g_times.hour.to_numpy(dtype=float)
        pot = np.where((hours >= 8) & (hours <= 17), 12.0, 0.0)
        df_ges = pd.DataFrame(
            {
                "Timestamp": g_times,
                "gti_wm2": np.where(pot > 0, 600.0, 0.0),
                "cloud_pct": 15.0,
                "temp_c": 20.0,  # GES varsayılanı; RES sıcaklığı (yaklaşık 7.5–9.8°C) korunmalı
                "ges_pot_mw": pot,
            }
        )
        return df_ges, {"pr": 0.84}

    monkeypatch.setattr(sfs, "fetch_saros_ges_forecast", _fake_ges)
    return seen, ges_seen


@pytest.mark.parametrize("plant_id", ["Test WPP", "9 - Saros WPP"])
def test_compute_snapshot_d1_24h_wind_direction_and_temp(tmp_path: Path, monkeypatch, plant_id):
    import services.forecast_snapshot_service as fss

    df_raw = _synthetic_7day_df()
    seen, ges_seen = _patch_forecast_env(monkeypatch, df_raw)

    rows = fss.compute_plant_24h_snapshot(
        plant_id=plant_id,
        slot_dt=datetime.datetime(2026, 12, 19, 9, 30),
        mapping_all={plant_id: {"T01": {}}},
        curves={},
    )
    # Open-Meteo tek çağrı: days=7, force_refresh=True (7 günlük UI önbelleği de tazelenir)
    assert seen["weather_calls"] == [{"days": 7, "force_refresh": True}]

    # D+1 tam GÖP günü: 2026-12-20 00:00 .. 23:00 → tam 24 satır
    assert len(rows) == 24
    assert rows[0]["target_ts"] == "2026-12-20 00:00:00"
    assert rows[-1]["target_ts"] == "2026-12-20 23:00:00"
    assert [r["target_ts"][11:16] for r in rows] == [f"{h:02d}:00" for h in range(24)]
    assert rows[0]["horizon_hours"] == 15
    assert rows[-1]["horizon_hours"] == 38
    assert all(15 <= r["horizon_hours"] <= 38 for r in rows)

    # Tüm 10 santral için rüzgâr yönü ve sıcaklık dolu olmalı (Saros'ta GES 20°C'si RES'i ezmez)
    assert all(r["wind_direction_100m"] is not None for r in rows)
    assert all(r["temp_c"] is not None for r in rows)
    assert all(7.0 <= r["temp_c"] <= 11.0 for r in rows)

    if "Saros" in plant_id:
        assert ges_seen["calls"] == [{"days": 7, "force_refresh": True}]
        assert all(r["pred_hybrid_mwh"] is not None for r in rows)
        assert all(r["pred_ges_pot_mwh"] is not None for r in rows)

    # DB'ye yazılan satırlarda wind_direction_100m ve temp_c dolu dönmeli
    db = tmp_path / "d1.db"
    n = save_plant_snapshot_rows(
        run_date="2026-12-19",
        run_slot="09:30",
        run_ts="2026-12-19 09:30:05",
        plant_id=plant_id,
        rows=rows,
        db_path=db,
    )
    assert n == 24
    df_db = list_plant_snapshots(plant_id, days_back=36500, db_path=db)
    assert len(df_db) == 24
    assert df_db["wind_direction_100m"].notna().all()
    assert df_db["temp_c"].notna().all()
    assert df_db["target_ts"].min() == "2026-12-20 00:00:00"
    assert df_db["target_ts"].max() == "2026-12-20 23:00:00"


# ---------------------------------------------------------------------------
# 4) evaluate_6slot_snapshots — 09:30 koşusunda 24 saatin tamamı (horizon 15..38)
# ---------------------------------------------------------------------------
def test_evaluate_09_30_run_collects_full_24h_gop_day(tmp_path: Path, monkeypatch):
    import services.forecast_snapshot_service as fss
    import services.hourly_availability_service as has

    db = tmp_path / "eval_d1.db"
    target_times = pd.date_range("2026-12-20 00:00:00", periods=24, freq="h")
    rows = []
    for i, ts in enumerate(target_times):
        rows.append(
            {
                "target_ts": ts.strftime("%Y-%m-%d %H:%M:%S"),
                "horizon_hours": int(round((ts - pd.Timestamp("2026-12-19 09:00:00")).total_seconds() / 3600.0)),
                "pred_v2_mwh": 10.0 + i * 0.5,
                "pred_v1_mwh": 11.0 + i * 0.5,
                "wind_speed_100m": 7.0,
                "calibrated_wind_ms": 7.2,
                "wind_direction_100m": 210.0 + i,
                "temp_c": 6.0 + i * 0.1,
                "icing_risk_pct": 0.0,
            }
        )
    save_plant_snapshot_rows(
        "2026-12-19", "09:30", "2026-12-19 09:30:05", "Test WPP", rows, db_path=db
    )
    record_snapshot_run("2026-12-19", "09:30", "2026-12-19 09:30:05", "OK", 1, 24, db_path=db)

    df_scada_fake = pd.DataFrame(
        {
            "Hourly_Time": target_times,
            "Actual_MWh": 9.0 + np.arange(24) * 0.4,
            "Actual_Wind_ms": 6.8,
        }
    )
    df_epias_fake = pd.DataFrame(
        {
            "Hourly_Time": target_times,
            "EPIAS_Wind_MWh": 9.0 + np.arange(24) * 0.4,
            "EPIAS_Solar_MWh": 0.0,
            "EPIAS_Total_MWh": 9.0 + np.arange(24) * 0.4,
        }
    )
    monkeypatch.setattr(fss, "_load_actual_hourly_scada", lambda *a, **k: df_scada_fake)
    monkeypatch.setattr(fss, "_load_actual_hourly_epias", lambda *a, **k: (df_epias_fake, datetime.date(2026, 12, 20)))
    monkeypatch.setattr(has, "resolve_plant_rated_mw", lambda _p: 50.0)
    monkeypatch.setattr("loaders.metadata_loader.load_curtailment_intervals", lambda _p: [])

    res = fss.evaluate_6slot_snapshots("Test WPP", days_back=36500, db_path=db)
    hourly = res["hourly_all"]
    run_rows = hourly[(hourly["run_slot"] == "09:30") & (hourly["run_date"] == "2026-12-19")]
    # horizon 15..38 (<=24 filtresi uygulanmaz) → 24 saatin tamamı
    assert len(run_rows) == 24
    assert run_rows["horizon_hours"].min() == 15
    assert run_rows["horizon_hours"].max() == 38
    assert sorted(run_rows["target_date"].unique().tolist()) == ["2026-12-20"]
    assert sorted(run_rows["target_hour"].unique().tolist()) == list(range(24))

    for col in (
        "target_date", "target_hour", "pred_v2_mwh", "Actual_MWh", "EPIAS_Wind_MWh",
        "EPIAS_Solar_MWh", "EPIAS_Total_MWh", "wind_speed_100m", "calibrated_wind_ms",
        "wind_direction_100m", "temp_c", "Actual_Wind_ms", "Is_YAT",
        "Diff_RES_MWh", "Abs_Err_RES_MWh",
    ):
        assert col in hourly.columns, f"hourly_all eksik sütun: {col}"
    assert run_rows["wind_direction_100m"].notna().all()
    assert run_rows["temp_c"].notna().all()
    assert run_rows["Actual_MWh"].notna().all()

    # window_24h: 09:30 koşusu tek GÖP günü olarak gruplanır, 24 saat eşleşir
    w = res["window_24h"]
    w930 = w[(w["run_slot"] == "09:30") & (w["run_date"] == "2026-12-19")]
    assert len(w930) == 1
    assert w930["Matched_Hours"].iloc[0] == 24
    assert w930["target_date"].iloc[0] == "2026-12-20"
    assert float(w930["Actual_24h_MWh"].iloc[0]) == pytest.approx(float((9.0 + np.arange(24) * 0.4).sum()), abs=0.01)

    # gop_d1_daily: yalnızca 09:30 koşuları için gün bazlı özet
    d1 = res["gop_d1_daily"]
    assert len(d1) == 1
    assert d1["run_slot"].iloc[0] == "09:30"
    assert d1["target_date"].iloc[0] == "2026-12-20"
    assert int(d1["Total_Hours"].iloc[0]) == 24
    assert int(d1["Matched_Hours"].iloc[0]) == 24
    assert float(d1["Pred_D1_MWh"].iloc[0]) == pytest.approx(float(sum(10.0 + i * 0.5 for i in range(24))), abs=0.01)
    # FAZ B: günlük özet MAE (eşleşen saatlerin |tahmin - gerçek| ortalaması)
    assert "MAE_D1_MWh" in d1.columns
    assert float(d1["MAE_D1_MWh"].iloc[0]) == pytest.approx(2.15, abs=0.01)

    # 09:30 slotu karnede yer alır
    score = res["slot_scorecard"]
    assert "09:30" in score["Koşu Saati"].tolist()
    assert int(score.loc[score["Koşu Saati"] == "09:30", "Kayıtlı Gün"].iloc[0]) == 1


# ---------------------------------------------------------------------------
# 5) 24 saat kota kilidi — forecast_service.fetch_advanced_weather_forecast
# ---------------------------------------------------------------------------
def test_fetch_advanced_weather_forecast_24h_cache_zero_http(tmp_path: Path, monkeypatch):
    import services.forecast_service as fs
    import config.data_paths as dp

    monkeypatch.setattr(dp, "oku_ortak", lambda fname: str(tmp_path / fname))

    times = pd.date_range("2026-12-19 00:00:00", periods=168, freq="h")
    n = len(times)
    hourly = {
        "time": [t.strftime("%Y-%m-%dT%H:%M") for t in times],
        "wind_speed_10m": [3.0] * n,
        "wind_speed_80m": [6.0] * n,
        "wind_speed_100m": [7.0] * n,
        "wind_speed_120m": [7.5] * n,
        "wind_speed_180m": [8.0] * n,
        "wind_direction_10m": [180.0] * n,
        "wind_direction_80m": [190.0] * n,
        "wind_direction_100m": [200.0] * n,
        "wind_direction_120m": [200.0] * n,
        "wind_direction_180m": [200.0] * n,
        "wind_gusts_10m": [10.0] * n,
        "temperature_2m": [8.0] * n,
        "surface_pressure": [1015.0] * n,
        "relative_humidity_2m": [70.0] * n,
        "dew_point_2m": [2.0] * n,
        "precipitation": [0.0] * n,
        "weather_code": [1] * n,
    }
    calls = {"n": 0, "urls": []}

    class _FakeResp:
        status_code = 200

        def json(self):
            return {"hourly": hourly}

    class _FakeSession:
        def mount(self, *a, **k):
            pass

        def get(self, url, **kwargs):
            calls["n"] += 1
            calls["urls"].append(url)
            return _FakeResp()

    monkeypatch.setattr(fs.requests, "Session", _FakeSession)

    df1 = fs.fetch_advanced_weather_forecast(40.0, 27.0, days=7)
    assert calls["n"] == 1
    assert len(df1) == 168
    assert "wind_direction_100m" in df1.columns

    # İkinci çağrı (farklı gün sayısı dahil) 24 saat içinde 0 HTTP isteği; diskten dilimlenir
    df2 = fs.fetch_advanced_weather_forecast(40.0, 27.0, days=7)
    assert calls["n"] == 1 and len(df2) == 168
    df3 = fs.fetch_advanced_weather_forecast(40.0, 27.0, days=3)
    assert calls["n"] == 1 and len(df3) == 72

    # force_refresh=True (günlük 09:30 snapshot) canlı çekimi zorlar
    df4 = fs.fetch_advanced_weather_forecast(40.0, 27.0, days=7, force_refresh=True)
    assert calls["n"] == 2 and len(df4) == 168


def test_auto_sync_meteo_interval_defaults_to_24h(monkeypatch):
    import services.auto_sync_scheduler as ass

    monkeypatch.delenv("AUTO_SYNC_METEO_INTERVAL_HOURS", raising=False)
    monkeypatch.delenv("AUTO_SYNC_INTERVAL_HOURS", raising=False)
    assert ass.get_meteo_interval_seconds() == 86400.0


def test_weather_cache_time_helper_reads_disk_without_http(tmp_path: Path, monkeypatch):
    """FAZ B: bilgi satırı için önbellek zamanı yalnızca dosya zamanından okunur, ağ isteği atmaz."""
    import os
    import services.forecast_service as fs
    import config.data_paths as dp

    monkeypatch.setattr(dp, "oku_ortak", lambda fname: str(tmp_path / fname))

    def _boom(*a, **k):
        raise AssertionError("format_weather_cache_time ağ isteği atmamalı")

    monkeypatch.setattr(fs.requests, "Session", _boom)
    # Önbellek yokken None / None güvenli döner
    assert fs.get_weather_cache_fetch_time(40.0, 27.0) is None
    assert fs.format_weather_cache_time(40.0, 27.0) is None

    cache_path = Path(fs.get_forecast_cache_path(40.0, 27.0))
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_bytes(b"placeholder")
    os.utime(cache_path, (1797659400.0, 1797659400.0))
    expected = datetime.datetime.fromtimestamp(1797659400.0).strftime("%d.%m.%Y %H:%M")
    assert fs.format_weather_cache_time(40.0, 27.0) == expected


def test_faz_b_ui_daily_gop_language_and_manual_refresh_guards():
    """FAZ B UI sözleşmesi: günlük 09:30 dili, force=False kilit koruması, manuel hava yenileme."""
    root = Path(__file__).resolve().parents[1]
    snap_src = (root / "views_forecast" / "components" / "tab_snapshot_verification.py").read_text(encoding="utf-8")
    assert "Bugünün 09:30 GÖP Tahminini Kaydet" in snap_src
    assert "Bugünün 09:30 GÖP (D+1) tahmini zaten veritabanında kilitli (güncellenmez)." in snap_src
    assert "force=True" not in snap_src
    assert "Günlük 09:30 GÖP (D+1) Tahmin vs. Gerçekleşen" in snap_src
    assert "Eski 4 Saatlik Arşiv Kayıtları (00:00 – 20:00)" in snap_src
    for col in ("Hedef Gün (D+1)", "Çekim (D 09:30)", "MAE (MWh)", "Doğrulanan Saat"):
        assert col in snap_src
    assert "Rüzgâr Yönü (°)" in snap_src and "Sıcaklık (°C)" in snap_src

    hyb_src = (root / "views_forecast" / "components" / "tab_hybrid_verification.py").read_text(encoding="utf-8")
    assert "4 saatlik snapshot" not in hyb_src
    assert "Günlük 09:30 GÖP (D+1) kaydı" in hyb_src
    assert "force=True" not in hyb_src
    assert "Hibrit Slotu Şimdi Kaydet" in hyb_src

    fc_src = (root / "views_forecast" / "1_Turbin_Mikro_Uretim_Tahmini.py").read_text(encoding="utf-8")
    assert "force_refresh=False" in fc_src
    assert "force_refresh=True" in fc_src
    assert "Hava Durumunu Manuel Yenile" in fc_src
    assert "Meteoroloji verisi:" in fc_src

    saros_src = (root / "views_forecast" / "components" / "saros_ges_panel.py").read_text(encoding="utf-8")
    assert "force_refresh=_force_ges_refresh" in saros_src
    assert "Hava Durumunu Manuel Yenile" in saros_src
    assert "Meteoroloji verisi:" in saros_src


def test_manual_refresh_button_uses_days_7_and_clears_cache_before_fetch():
    """Manuel hava yenileme bloğu: slider'dan önce çalıştığı için forecast_days kullanmamalı,
    7 günlük kanonik çekim yapmalı ve Streamlit önbelleği çekimden ÖNCE temizlemeli."""
    root = Path(__file__).resolve().parents[1]
    fc_src = (root / "views_forecast" / "1_Turbin_Mikro_Uretim_Tahmini.py").read_text(encoding="utf-8")
    start = fc_src.index('if st.button("🔄 Hava Durumunu Manuel Yenile"')
    end = fc_src.index("c_info1, c_info2 = st.columns", start)
    block = fc_src[start:end]
    # Yorumları çıkar; çalıştırılabilir kodda slider değişkeni kullanılmamalı.
    code_only = "\n".join(line.split("#", 1)[0] for line in block.splitlines())
    assert "forecast_days" not in code_only, "Manuel buton slider tanımından önce çalışır; forecast_days UnboundLocalError üretir"
    assert "days=7" in block
    assert "force_refresh=True" in block
    assert block.index("fetch_advanced_weather_forecast.clear()") < block.index("force_refresh=True"), (
        "Önbellek temizliği çekimden önce yapılmalı"
    )


def test_daemon_singleton_lock_blocks_duplicate_and_reclaims_dead_pid(tmp_path, monkeypatch):
    import json
    import os
    from services import forecast_snapshot_service as fss

    pid_file = tmp_path / "forecast_snapshot_daemon.pid"

    # 1) Ölü PID varsa otomatik devralmalı
    pid_file.write_text(json.dumps({"pid": 999999, "started_at": "2026-12-24T09:00:00"}), encoding="utf-8")
    monkeypatch.setattr(fss, "_is_pid_running", lambda p: False)
    acquired, active = fss._acquire_daemon_singleton_lock(pid_file)
    assert acquired is True
    assert active is None
    assert fss._read_daemon_pid(pid_file) == os.getpid()

    # 2) Başka bir canlı PID sahibi varsa ikinci örnek reddedilmeli
    pid_file.write_text(json.dumps({"pid": 424242, "started_at": "2026-12-24T09:00:00"}), encoding="utf-8")
    monkeypatch.setattr(fss, "_is_pid_running", lambda p: int(p) == 424242)
    acquired2, active2 = fss._acquire_daemon_singleton_lock(pid_file)
    assert acquired2 is False
    assert active2 == 424242

    # 3) Kendi PID'imiz temizlenebilmeli (başkasınınkini silmemeli)
    fss._release_daemon_singleton_lock(pid_file)
    assert pid_file.exists()  # 424242'ye ait olduğu için silinmemeli
    pid_file.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    fss._release_daemon_singleton_lock(pid_file)
    assert not pid_file.exists()


def test_forecast_service_429_blocks_stale_fallback_for_snapshot(tmp_path, monkeypatch):
    import os
    import time as _time
    import pandas as pd
    from services import forecast_service as fs

    cache_path = tmp_path / "advanced_forecast_cache_40.06_26.77.parquet"
    df_stale = pd.DataFrame({
        "time": pd.date_range("2026-12-20 00:00", periods=168, freq="h"),
        "wind_speed_100m": [7.5] * 168,
        "wind_direction_100m": [180.0] * 168,
        "temperature_2m": [10.0] * 168,
        "surface_pressure": [1013.0] * 168,
        "air_density": [1.225] * 168,
    })
    df_stale.to_parquet(cache_path, index=False)
    old_ts = _time.time() - (4 * 86400)  # 4 gün önce (bayat)
    os.utime(cache_path, (old_ts, old_ts))

    monkeypatch.setattr(fs, "get_forecast_cache_path", lambda lat, lon: str(cache_path))

    class _Resp429:
        status_code = 429

    monkeypatch.setattr(fs.requests.Session, "get", lambda self, *a, **kw: _Resp429())

    # Snapshot yolu (allow_stale_fallback=False): 429 sonrası bayat diski OK gibi döndürmemeli!
    df_snap = fs.fetch_advanced_weather_forecast(40.06, 26.77, days=7, force_refresh=True, allow_stale_fallback=False)
    assert df_snap.empty

    # UI yolu (varsayılan allow_stale_fallback=True): kullanıcıya bayat diski uyarı ile gösterebilmeli
    df_ui = fs.fetch_advanced_weather_forecast(40.06, 26.77, days=7, force_refresh=True, allow_stale_fallback=True)
    assert not df_ui.empty


def test_solar_forecast_429_blocks_stale_fallback_for_snapshot(tmp_path, monkeypatch):
    import os
    import time as _time
    import pandas as pd
    from services import solar_forecast_service as sfs

    cache_path = tmp_path / "saros_ges_forecast_cache_d7_t30_mos1.parquet"
    df_stale = pd.DataFrame({
        "Timestamp": pd.date_range("2026-12-20 00:00", periods=168, freq="h"),
        "gti_wm2": [300.0] * 168,
        "ghi_wm2": [250.0] * 168,
        "cloud_pct": [10.0] * 168,
        "temp_c": [12.0] * 168,
        "ges_pot_mw": [40.0] * 168,
    })
    df_stale.to_parquet(cache_path, index=False)
    old_ts = _time.time() - (4 * 86400)
    os.utime(cache_path, (old_ts, old_ts))

    monkeypatch.setattr(sfs, "_saros_ges_cache_path", lambda days, tilt, mos: str(cache_path))
    monkeypatch.setattr(sfs, "calibrate_saros_ges_pr_cached", lambda **kw: {"pr": 0.84, "calibrated": False, "sample_hours": 0, "mae_mw": None, "note": "test"})
    monkeypatch.setattr(sfs, "_fetch_open_meteo_gti_single", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("HTTP 429")))

    # Snapshot yolu (allow_stale_fallback=False): 429'da bayat GES önbelleğini döndürmemeli
    df_snap, cal_snap = sfs.fetch_saros_ges_forecast(days=7, tilt_deg=30.0, apply_snapshot_mos=True, force_refresh=True, allow_stale_fallback=False)
    assert df_snap.empty
    assert cal_snap.get("error_reason")

    # UI yolu (allow_stale_fallback=True): bayat diski fallback olarak döndürebilmeli
    df_ui, cal_ui = sfs.fetch_saros_ges_forecast(days=7, tilt_deg=30.0, apply_snapshot_mos=True, force_refresh=True, allow_stale_fallback=True)
    assert not df_ui.empty
    assert cal_ui.get("cache_fallback") is True
