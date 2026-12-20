# -*- coding: utf-8 -*-
"""FAZ S-3 (Savant Tam Sistem Denetimi) regresyon testleri.

Kapsam:
1. Saros GES PR kalibrasyon disk önbelleği (24s TTL), 09:30 öncesi disk koruması,
   taze disk tahmininde 0 Archive/HTTP, slider/buton kota sözleşmeleri.
2. Snapshot PARTIAL telafisinde mevcut 24 satırlı santrali atlama, force_refresh=False
   disk önbelleği, 10→30→60 dk backoff + günlük retry limiti, auto_sync yedek kapısı.
3. Günlük GÖP D+1 sapma/doğruluğun eşleşen saat tahmini üzerinden hesaplanması.
4. Solar MOS kalibrasyon snapshot SQL ufuk filtresi (09:30: 15..38, arşiv: 1..24).
5. run_app snapshot daemon restart backoff + üst sınır.
6. _perf_snapshot_cache / _wind_prep_cache / load_curtailment_intervals imza tazeliği
   ve temizleyicilerin ilgili oturum önbelleklerini silmesi.
7. RAM bütçesinin demet/sözlük içi çerçeveler ve bayt yüklerini ölçüp tahliye etmesi;
   içerik imzaları ve Excel indirme içerik hash'leri.
8. EPİAŞ saatlik detay grafiği stride seyreltme + hafif özet bağlamında need_scada=False
   iken df_scada yazılmaması + veri düzenleyici kopya zincirinin azaltılması.

Tüm testler tmp_path / bellek içi veri kullanır; canlı data/ dosyalarına dokunmaz.
"""
from __future__ import annotations

import datetime
import json
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _ges_cache_df():
    ts = pd.date_range("2026-12-18 10:00:00", periods=4, freq="h")
    return pd.DataFrame(
        {
            "Timestamp": ts,
            "gti_wm2": [0.0, 500.0, 600.0, 400.0],
            "ghi_wm2": [0.0, 450.0, 550.0, 350.0],
            "temp_c": [15.0] * 4,
            "cloud_pct": [10.0] * 4,
            "ges_pot_mw": [0.0, 40.0, 48.0, 32.0],
        }
    )


# ---------------------------------------------------------------------------
# 1) Saros GES disk önbelleği, 09:30 kapısı, kalibrasyon disk TTL'i, UI sözleşmesi
# ---------------------------------------------------------------------------
def test_s3_solar_fresh_forecast_disk_cache_zero_calibration_and_zero_http(tmp_path, monkeypatch):
    import services.solar_forecast_service as sfs

    cache_p = tmp_path / "ges_forecast.parquet"
    _ges_cache_df().to_parquet(cache_p, index=False)
    cal_p = tmp_path / "cache" / "saros_ges_pr_cal_t30.json"
    cal_p.parent.mkdir(parents=True, exist_ok=True)
    cal_p.write_text(
        json.dumps({"pr": 0.87, "calibrated": True, "sample_hours": 25, "note": "disk kal"}),
        encoding="utf-8",
    )

    monkeypatch.setattr(sfs, "_saros_ges_cache_path", lambda d, t, m: str(cache_p))
    monkeypatch.setattr(sfs, "_saros_ges_pr_cal_cache_path", lambda tilt: str(cal_p))
    monkeypatch.setattr(
        sfs, "get_saros_solar_mos_calibration", lambda *a, **k: (pd.DataFrame(), {"active_cells": 0, "clean_hours": 0, "note": ""})
    )

    def _boom(*a, **k):
        raise AssertionError("Taze disk önbelleğinde Open-Meteo/Archive çağrılmamalı")

    monkeypatch.setattr(sfs, "_fetch_open_meteo_gti_single", _boom)
    monkeypatch.setattr(sfs, "calibrate_saros_ges_pr_cached", _boom)

    df_out, cal = sfs.fetch_saros_ges_forecast(days=7, tilt_deg=30.0, apply_snapshot_mos=True, force_refresh=False)
    assert len(df_out) == 4
    assert cal["from_cache"] is True
    assert cal["cache_fallback"] is False
    assert float(cal["pr"]) == pytest.approx(0.87)
    assert cal["note"] == "disk kal"


def test_s3_calibration_disk_cache_24h_before_slot_and_force_refresh(tmp_path, monkeypatch):
    import services.solar_forecast_service as sfs

    cal_p = tmp_path / "cache" / "saros_ges_pr_cal_t30.json"
    cal_p.parent.mkdir(parents=True, exist_ok=True)
    cal_p.write_text(
        json.dumps({"pr": 0.86, "calibrated": True, "sample_hours": 30, "mae_mw": 1.2, "note": "disk"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(sfs, "_saros_ges_pr_cal_cache_path", lambda tilt: str(cal_p))

    live_calls = {"n": 0}

    def _fake_live(tilt_deg):
        live_calls["n"] += 1
        return {"pr": 0.91, "calibrated": True, "sample_hours": 22, "mae_mw": 0.8, "note": "live"}

    monkeypatch.setattr(sfs, "_compute_saros_ges_pr_live", _fake_live)
    monkeypatch.setattr(sfs, "_is_before_ges_slot", lambda now=None: False)

    # Taze disk (<24s): 0 canlı hesap
    out1 = sfs.calibrate_saros_ges_pr_cached(tilt_deg=30.0, force_refresh=False)
    assert float(out1["pr"]) == pytest.approx(0.86)
    assert out1["from_disk_cache"] is True and live_calls["n"] == 0

    # Disk 24 saati aştı ve saat < 09:30: yine 0 canlı hesap (disk koruması)
    old_t = time.time() - 90000
    os.utime(cal_p, (old_t, old_t))
    monkeypatch.setattr(sfs, "_is_before_ges_slot", lambda now=None: True)
    out2 = sfs.calibrate_saros_ges_pr_cached(tilt_deg=30.0, force_refresh=False)
    assert float(out2["pr"]) == pytest.approx(0.86)
    assert out2["from_disk_cache"] is True and live_calls["n"] == 0

    # Disk eski + 09:30 sonrası: canlı hesap 1 kez, sonucu diske yazar
    monkeypatch.setattr(sfs, "_is_before_ges_slot", lambda now=None: False)
    out3 = sfs.calibrate_saros_ges_pr_cached(tilt_deg=30.0, force_refresh=False)
    assert float(out3["pr"]) == pytest.approx(0.91)
    assert out3["from_disk_cache"] is False and live_calls["n"] == 1
    # Yeni disk taze: sonraki çağrı canlıya gitmez
    out4 = sfs.calibrate_saros_ges_pr_cached(tilt_deg=30.0, force_refresh=False)
    assert float(out4["pr"]) == pytest.approx(0.91)
    assert out4["from_disk_cache"] is True and live_calls["n"] == 1

    # force_refresh=True disk önbelleğini yok sayıp canlı hesaplar
    out5 = sfs.calibrate_saros_ges_pr_cached(tilt_deg=30.0, force_refresh=True)
    assert out5["from_disk_cache"] is False and live_calls["n"] == 2

    # allow_live=False (UI render) disk yoksa canlıya gitmez
    cal_p.unlink()
    out6 = sfs.get_saros_ges_pr_calibration(tilt_deg=30.0, allow_live=False)
    assert out6["calibrated"] is False and live_calls["n"] == 2
    assert "butonuna basın" in str(out6.get("note"))


def test_s3_fetch_before_0930_old_forecast_cache_and_fresh_cal_disk_zero_http(tmp_path, monkeypatch):
    import services.solar_forecast_service as sfs

    cache_p = tmp_path / "ges_forecast.parquet"
    _ges_cache_df().to_parquet(cache_p, index=False)
    old_t = time.time() - 90000
    os.utime(cache_p, (old_t, old_t))
    cal_p = tmp_path / "cache" / "saros_ges_pr_cal_t30.json"
    cal_p.parent.mkdir(parents=True, exist_ok=True)
    cal_p.write_text(
        json.dumps({"pr": 0.85, "calibrated": True, "sample_hours": 20, "note": "disk"}),
        encoding="utf-8",
    )

    monkeypatch.setattr(sfs, "_saros_ges_cache_path", lambda d, t, m: str(cache_p))
    monkeypatch.setattr(sfs, "_saros_ges_pr_cal_cache_path", lambda tilt: str(cal_p))
    monkeypatch.setattr(
        sfs, "get_saros_solar_mos_calibration", lambda *a, **k: (pd.DataFrame(), {"active_cells": 0, "clean_hours": 0, "note": ""})
    )
    monkeypatch.setattr(sfs, "_is_before_ges_slot", lambda now=None: True)

    def _boom(*a, **k):
        raise AssertionError("09:30 öncesi eski GES disk önbelleği varken Open-Meteo çağrılmamalı")

    monkeypatch.setattr(sfs, "_fetch_open_meteo_gti_single", _boom)
    monkeypatch.setattr(sfs, "calibrate_saros_ges_pr_cached", _boom)

    df_out, cal = sfs.fetch_saros_ges_forecast(days=7, tilt_deg=30.0, apply_snapshot_mos=True, force_refresh=False)
    assert len(df_out) == 4
    assert cal["from_cache"] is True
    assert cal["before_slot_protection"] is True
    # Mevcut sözleşme: bayat disk kurtarması cache_fallback=True döner
    assert cal["cache_fallback"] is True
    assert float(cal["pr"]) == pytest.approx(0.85)


def test_s3_fetch_without_forecast_cache_uses_fresh_cal_disk_no_archive(tmp_path, monkeypatch):
    import services.solar_forecast_service as sfs

    cache_p = tmp_path / "ges_forecast.parquet"
    cal_p = tmp_path / "cache" / "saros_ges_pr_cal_t30.json"
    cal_p.parent.mkdir(parents=True, exist_ok=True)
    cal_p.write_text(
        json.dumps({"pr": 0.88, "calibrated": True, "sample_hours": 18, "note": "disk"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(sfs, "_saros_ges_cache_path", lambda d, t, m: str(cache_p))
    monkeypatch.setattr(sfs, "_saros_ges_pr_cal_cache_path", lambda tilt: str(cal_p))
    monkeypatch.setattr(
        sfs, "get_saros_solar_mos_calibration", lambda *a, **k: (pd.DataFrame(), {"active_cells": 0, "clean_hours": 0, "note": ""})
    )
    monkeypatch.setattr(sfs, "_is_before_ges_slot", lambda now=None: False)

    def _no_archive(*a, **k):
        raise AssertionError("PR kalibrasyonu taze disk varken Archive'a çıkmamalı")

    monkeypatch.setattr(sfs, "_compute_saros_ges_pr_live", _no_archive)

    forecast_calls = {"n": 0}

    def _mock_gti(lat, lon, tilt_deg, azimuth_deg, forecast_days=None, **kw):
        assert kw.get("start_date") is None, "Archive çağrısı yapılmamalı"
        forecast_calls["n"] += 1
        return _ges_cache_df().drop(columns=["ges_pot_mw"])

    monkeypatch.setattr(sfs, "_fetch_open_meteo_gti_single", _mock_gti)
    df_out, cal = sfs.fetch_saros_ges_forecast(days=7, tilt_deg=30.0, apply_snapshot_mos=True, force_refresh=False)
    assert len(df_out) == 4
    assert forecast_calls["n"] == 2
    assert cal["from_cache"] is False
    assert float(cal["pr"]) == pytest.approx(0.88)


def test_s3_saros_panel_and_hybrid_verification_quota_source_contracts():
    panel_src = (REPO_ROOT / "views_forecast" / "components" / "saros_ges_panel.py").read_text(encoding="utf-8")
    assert "_canonical_tilt_deg = DEFAULT_TILT_DEG" in panel_src
    assert "tilt_deg=_canonical_tilt_deg" in panel_src
    assert "tilt_deg=tilt_deg" not in panel_src
    assert "force_refresh=_force_ges_refresh" in panel_src
    assert "Hava Durumunu Manuel Yenile" in panel_src
    assert "Meteoroloji verisi:" in panel_src

    hyb_src = (REPO_ROOT / "views_forecast" / "components" / "tab_hybrid_verification.py").read_text(encoding="utf-8")
    assert "get_saros_ges_pr_calibration(tilt_deg=DEFAULT_TILT_DEG, allow_live=False)" in hyb_src
    assert "calibrate_saros_ges_pr_cached(tilt_deg=" not in hyb_src
    assert "force_refresh=True" in hyb_src
    assert 'if st.button("♻️ GES Kalibrasyonunu Yenile"' in hyb_src


# ---------------------------------------------------------------------------
# 2) Snapshot PARTIAL telafisi, disk-first, retry backoff/limit, auto_sync kapısı
# ---------------------------------------------------------------------------
def _snapshot_rows_for_day(pred=10.0):
    rows = []
    for h in range(24):
        rows.append(
            {
                "target_ts": f"2026-12-20 {h:02d}:00:00",
                "horizon_hours": 15 + h,
                "pred_v2_mwh": pred,
                "pred_v1_mwh": pred + 1.0,
                "wind_speed_100m": 7.0,
                "calibrated_wind_ms": 7.1,
                "icing_risk_pct": 0.0,
                "wind_direction_100m": 200.0,
                "temp_c": 8.0,
            }
        )
    return rows


def test_s3_capture_partial_skips_existing_plants_and_uses_disk_cache(tmp_path, monkeypatch):
    import config.plant_registry as pr
    import loaders.metadata_loader as ml
    import services.forecast_snapshot_service as fss
    from repositories.forecast_snapshot_repo import (
        count_plant_snapshot_rows,
        has_snapshot_run,
        list_plant_snapshots,
        record_snapshot_run,
        save_plant_snapshot_rows,
    )

    db = tmp_path / "partial.db"
    monkeypatch.setattr(pr, "list_plants", lambda: [{"id": "A"}, {"id": "B"}])
    monkeypatch.setattr(ml, "load_power_curve_master", lambda: ({}, {}))

    # A santrali 24 satırla zaten yazılmış, koşu PARTIAL kalmış
    save_plant_snapshot_rows("2026-12-19", "09:30", "2026-12-19 09:30:05", "A", _snapshot_rows_for_day(11.0), db_path=db)
    record_snapshot_run("2026-12-19", "09:30", "2026-12-19 09:30:05", "PARTIAL", 1, 24, "B eksik", db_path=db)

    calls = []

    def _fake_compute(plant_id, slot_dt, mapping_all=None, curves=None, force_refresh=True):
        calls.append({"plant_id": plant_id, "force_refresh": force_refresh})
        return _snapshot_rows_for_day(12.0)

    monkeypatch.setattr(fss, "compute_plant_24h_snapshot", _fake_compute)

    res = fss.capture_all_plants_snapshot(
        slot_date="2026-12-19",
        slot_label="09:30",
        slot_dt=datetime.datetime(2026, 12, 19, 9, 30),
        force=False,
        db_path=db,
    )
    assert res["skipped"] is False
    assert res["status"] == "OK"
    assert res["plants_count"] == 2
    assert res["skipped_existing_plants"] == 1
    assert res["force_refresh_used"] is False
    # Yalnızca eksik B hesaplandı ve telafide force_refresh=False (taze disk) kullanıldı
    assert calls == [{"plant_id": "B", "force_refresh": False}]
    assert count_plant_snapshot_rows("2026-12-19", "09:30", "A", db_path=db) == 24
    assert count_plant_snapshot_rows("2026-12-19", "09:30", "B", db_path=db) == 24
    assert has_snapshot_run("2026-12-19", "09:30", db_path=db) is True
    # A'nın kilitli tahmini değişmedi
    df_a = list_plant_snapshots("A", days_back=36500, db_path=db)
    assert float(df_a["pred_v2_mwh"].iloc[0]) == pytest.approx(11.0)


def test_s3_capture_first_run_uses_live_refresh(tmp_path, monkeypatch):
    import config.plant_registry as pr
    import loaders.metadata_loader as ml
    import services.forecast_snapshot_service as fss

    db = tmp_path / "first.db"
    monkeypatch.setattr(pr, "list_plants", lambda: [{"id": "A"}])
    monkeypatch.setattr(ml, "load_power_curve_master", lambda: ({}, {}))
    calls = []

    def _fake_compute(plant_id, slot_dt, mapping_all=None, curves=None, force_refresh=True):
        calls.append(force_refresh)
        return _snapshot_rows_for_day()

    monkeypatch.setattr(fss, "compute_plant_24h_snapshot", _fake_compute)
    res = fss.capture_all_plants_snapshot(
        slot_date="2026-12-19",
        slot_label="09:30",
        slot_dt=datetime.datetime(2026, 12, 19, 9, 30),
        db_path=db,
    )
    assert res["status"] == "OK"
    assert calls == [True]
    assert res["force_refresh_used"] is True


def test_s3_snapshot_retry_backoff_and_daily_limit(tmp_path, monkeypatch):
    import config.plant_registry as pr
    import loaders.metadata_loader as ml
    import services.forecast_snapshot_service as fss

    db = tmp_path / "retry.db"
    monkeypatch.setattr(pr, "list_plants", lambda: [{"id": "A"}])
    monkeypatch.setattr(ml, "load_power_curve_master", lambda: ({}, {}))
    calls = {"n": 0}

    def _fail_compute(*a, **k):
        calls["n"] += 1
        raise RuntimeError("kalıcı hata")

    monkeypatch.setattr(fss, "compute_plant_24h_snapshot", _fail_compute)
    kwargs = dict(
        slot_date="2026-12-19",
        slot_label="09:30",
        slot_dt=datetime.datetime(2026, 12, 19, 9, 30),
        db_path=db,
    )

    r1 = fss.capture_all_plants_snapshot(**kwargs)
    assert r1["status"] == "ERROR" and calls["n"] == 1 and r1["attempts"] == 1

    state_p = fss._snapshot_retry_state_path(db)
    state = json.loads(state_p.read_text(encoding="utf-8"))
    key = "2026-12-19|09:30"
    first_ts = state[key]["last_attempt_ts"]

    # 1. telafi bekleme süresi 10 dk: 9 dk sonra engelli, 10 dk sonra serbest
    g_blocked = fss.get_snapshot_capture_gate("2026-12-19", "09:30", db_path=db, now_ts=first_ts + 9 * 60)
    assert g_blocked["allowed"] is False and g_blocked["reason"] == "retry_backoff"
    assert g_blocked["retry_after_sec"] > 0
    g_allowed = fss.get_snapshot_capture_gate("2026-12-19", "09:30", db_path=db, now_ts=first_ts + 10 * 60 + 1)
    assert g_allowed["allowed"] is True

    # Hemen ikinci çağrı hesaplama yapmadan backoff ile atlanır
    r_block = fss.capture_all_plants_snapshot(**kwargs)
    assert r_block["skipped"] is True and r_block["reason"] == "retry_backoff"
    assert calls["n"] == 1

    # 2. deneme (30 dk backoff)
    state[key]["last_attempt_ts"] = time.time() - 11 * 60
    state_p.write_text(json.dumps(state), encoding="utf-8")
    r2 = fss.capture_all_plants_snapshot(**kwargs)
    assert r2["attempts"] == 2 and calls["n"] == 2
    state = json.loads(state_p.read_text(encoding="utf-8"))
    g2 = fss.get_snapshot_capture_gate("2026-12-19", "09:30", db_path=db, now_ts=state[key]["last_attempt_ts"] + 29 * 60)
    assert g2["allowed"] is False and g2["reason"] == "retry_backoff"

    # 3. deneme (60 dk backoff)
    state[key]["last_attempt_ts"] = time.time() - 31 * 60
    state_p.write_text(json.dumps(state), encoding="utf-8")
    r3 = fss.capture_all_plants_snapshot(**kwargs)
    assert r3["attempts"] == 3 and calls["n"] == 3
    state = json.loads(state_p.read_text(encoding="utf-8"))
    g3 = fss.get_snapshot_capture_gate("2026-12-19", "09:30", db_path=db, now_ts=state[key]["last_attempt_ts"] + 59 * 60)
    assert g3["allowed"] is False and g3["reason"] == "retry_backoff"

    # 4. (son) deneme
    state[key]["last_attempt_ts"] = time.time() - 61 * 60
    state_p.write_text(json.dumps(state), encoding="utf-8")
    r4 = fss.capture_all_plants_snapshot(**kwargs)
    assert r4["attempts"] == 4 and calls["n"] == 4

    # Günlük limit doldu: bir sonraki çağrı hiç hesaplamadan retry_limit döner
    state = json.loads(state_p.read_text(encoding="utf-8"))
    state[key]["last_attempt_ts"] = time.time() - 3600
    state_p.write_text(json.dumps(state), encoding="utf-8")
    r5 = fss.capture_all_plants_snapshot(**kwargs)
    assert r5["skipped"] is True and r5["reason"] == "retry_limit"
    assert calls["n"] == 4


def test_s3_auto_sync_backup_snapshot_respects_gate_and_slot(monkeypatch):
    import services.auto_sync_scheduler as ass
    import services.forecast_snapshot_service as fss
    import repositories.forecast_snapshot_repo as fsr

    monkeypatch.setattr(fss, "is_snapshot_daemon_alive", lambda max_age_seconds=240: False)
    monkeypatch.setattr(fsr, "has_snapshot_run", lambda *a, **k: False)
    gate = {"allowed": False, "reason": "retry_limit", "attempts": 4, "retry_after_sec": 0.0}
    monkeypatch.setattr(fss, "get_snapshot_capture_gate", lambda *a, **k: dict(gate))
    captured = []

    def _fake_capture(**kwargs):
        captured.append(kwargs)
        return {"status": "OK"}

    monkeypatch.setattr(fss, "capture_all_plants_snapshot", _fake_capture)

    # 09:30 öncesi: hiç çekim yok
    assert ass._maybe_capture_backup_snapshot(datetime.datetime(2026, 12, 19, 9, 15)) is None
    assert captured == []

    # Gate reddediyor (retry_limit): capture çağrılmaz
    blocked = ass._maybe_capture_backup_snapshot(datetime.datetime(2026, 12, 19, 10, 0))
    assert blocked["skipped"] is True and blocked["reason"] == "retry_limit"
    assert captured == []

    # Gate izin veriyor: 09:30 yedek çekimi tetiklenir
    gate["allowed"] = True
    gate["reason"] = None
    ok = ass._maybe_capture_backup_snapshot(datetime.datetime(2026, 12, 19, 10, 0))
    assert ok["status"] == "OK"
    assert len(captured) == 1 and captured[0]["slot_date"] == "2026-12-19"

    # Daemon canlıysa yedek çekim devreye girmez
    monkeypatch.setattr(fss, "is_snapshot_daemon_alive", lambda max_age_seconds=240: True)
    assert ass._maybe_capture_backup_snapshot(datetime.datetime(2026, 12, 19, 10, 0)) is None
    assert len(captured) == 1


# ---------------------------------------------------------------------------
# 3) Günlük GÖP D+1 sapma/doğruluk eşleşen saat tahmini üzerinden
# ---------------------------------------------------------------------------
def test_s3_evaluate_d1_uses_matched_prediction_for_diff_and_accuracy(tmp_path, monkeypatch):
    import services.forecast_snapshot_service as fss
    import services.hourly_availability_service as has
    from repositories.forecast_snapshot_repo import record_snapshot_run, save_plant_snapshot_rows

    db = tmp_path / "eval_matched.db"
    target_times = pd.date_range("2026-12-20 00:00:00", periods=24, freq="h")
    rows = []
    for h, ts in enumerate(target_times):
        # İlk 12 saat tahmin=5 (gerçek de 5), kalan 12 saat tahmin=15 (gerçek yok)
        pred = 5.0 if h < 12 else 15.0
        rows.append(
            {
                "target_ts": ts.strftime("%Y-%m-%d %H:%M:%S"),
                "horizon_hours": 15 + h,
                "pred_v2_mwh": pred,
                "pred_v1_mwh": pred + 1.0,
                "wind_speed_100m": 7.0,
                "calibrated_wind_ms": 7.1,
                "wind_direction_100m": 200.0,
                "temp_c": 6.0,
                "icing_risk_pct": 0.0,
            }
        )
    save_plant_snapshot_rows("2026-12-19", "09:30", "2026-12-19 09:30:05", "Test WPP", rows, db_path=db)
    record_snapshot_run("2026-12-19", "09:30", "2026-12-19 09:30:05", "OK", 1, 24, db_path=db)

    matched_times = target_times[:12]
    df_scada_fake = pd.DataFrame(
        {"Hourly_Time": matched_times, "Actual_MWh": np.full(12, 5.0), "Actual_Wind_ms": 7.0}
    )
    df_epias_fake = pd.DataFrame(
        {
            "Hourly_Time": matched_times,
            "EPIAS_Wind_MWh": np.full(12, 5.0),
            "EPIAS_Solar_MWh": np.zeros(12),
            "EPIAS_Total_MWh": np.full(12, 5.0),
        }
    )
    monkeypatch.setattr(fss, "_load_actual_hourly_scada", lambda *a, **k: df_scada_fake)
    monkeypatch.setattr(fss, "_load_actual_hourly_epias", lambda *a, **k: (df_epias_fake, datetime.date(2026, 12, 20)))
    monkeypatch.setattr(has, "resolve_plant_rated_mw", lambda _p: 50.0)
    monkeypatch.setattr("loaders.metadata_loader.load_curtailment_intervals", lambda _p: [])

    res = fss.evaluate_6slot_snapshots("Test WPP", days_back=36500, db_path=db)
    d1 = res["gop_d1_daily"]
    assert len(d1) == 1
    row = d1.iloc[0]
    assert int(row["Matched_Hours"]) == 12
    assert int(row["Total_Hours"]) == 24
    # Tam 24 saatlik tahmin toplamı korunur; sapma/doğruluk eşleşen 12 saatlik tahminle hesaplanır
    assert float(row["Pred_D1_MWh"]) == pytest.approx(5.0 * 12 + 15.0 * 12)
    assert float(row["Pred_D1_Matched_MWh"]) == pytest.approx(60.0)
    assert float(row["Actual_D1_MWh"]) == pytest.approx(60.0)
    assert float(row["Diff_D1_MWh"]) == pytest.approx(0.0)
    assert float(row["Accuracy_D1_Pct"]) == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# 4) Solar MOS kalibrasyon snapshot SQL ufuk filtresi
# ---------------------------------------------------------------------------
def test_s3_repo_solar_calibration_horizon_filter_by_slot(tmp_path):
    from repositories.forecast_snapshot_repo import (
        init_snapshot_db,
        list_solar_calibration_snapshots,
        save_plant_snapshot_rows,
    )

    db = tmp_path / "solar_filter.db"
    init_snapshot_db(db)
    today = datetime.date.today().strftime("%Y-%m-%d")

    def _rows(run_slot, horizons):
        out = []
        for i, h in enumerate(horizons):
            out.append(
                {
                    "target_ts": f"{today} {i % 24:02d}:{i % 60:02d}:00",
                    "horizon_hours": int(h),
                    "pred_v2_mwh": 10.0,
                    "pred_v1_mwh": 11.0,
                    "pred_ges_pot_mwh": 20.0,
                    "pred_ges_export_mwh": 20.0,
                }
            )
        return out

    save_plant_snapshot_rows(today, "09:30", f"{today} 09:30:05", "P", _rows("09:30", [14, 15, 25, 38, 39]), db_path=db)
    save_plant_snapshot_rows(today, "08:00", f"{today} 08:00:05", "P", _rows("08:00", [0, 1, 24, 25]), db_path=db)

    df_sol = list_solar_calibration_snapshots("P", days_back=30, db_path=db)
    got = sorted((str(r["run_slot"]), int(r["horizon_hours"])) for _, r in df_sol.iterrows())
    assert got == sorted(
        [
            ("09:30", 15),
            ("09:30", 25),
            ("09:30", 38),
            ("08:00", 1),
            ("08:00", 24),
        ]
    )


# ---------------------------------------------------------------------------
# 5) run_app snapshot daemon restart backoff + üst sınır
# ---------------------------------------------------------------------------
def test_s3_run_app_snapshot_restart_backoff_and_upper_bound():
    import run_app

    ts = []
    ok, delay, recent = run_app._plan_snapshot_restart(ts, now=10.0)
    assert ok is True and delay == run_app._RESTART_BACKOFF_NORMAL_SEC and recent == 0

    ts = [100.0, 110.0, 120.0, 130.0, 140.0]
    ok, delay, recent = run_app._plan_snapshot_restart(ts, now=150.0)
    assert ok is True and delay == run_app._RESTART_BACKOFF_RAPID_SEC and recent == 5

    # 5 dk içinde 10 hızlı çökmede yeniden başlatma durdurulur (üst sınır)
    ts = [100.0 + i for i in range(run_app._SNAPSHOT_MAX_RAPID_RESTARTS)]
    ok, delay, recent = run_app._plan_snapshot_restart(ts, now=200.0)
    assert ok is False and delay == 0.0 and recent == run_app._SNAPSHOT_MAX_RAPID_RESTARTS

    # Eski zaman damgaları pencereden düşer
    ts = [1.0, 2.0, 3.0, 4.0, 5.0]
    ok, delay, recent = run_app._plan_snapshot_restart(ts, now=1000.0)
    assert ok is True and delay == run_app._RESTART_BACKOFF_NORMAL_SEC and recent == 0 and ts == []

    src = (REPO_ROOT / "run_app.py").read_text(encoding="utf-8")
    assert "snap_restart_times" in src
    assert "snap_rc" in src and "rc={snap_rc}" in src
    assert "_plan_snapshot_restart(" in src
    assert "otomatik yeniden başlatma durduruldu" in src


# ---------------------------------------------------------------------------
# 6) Önbellek imzaları ve hedefli temizlik
# ---------------------------------------------------------------------------
def test_s3_perf_snapshot_and_wind_prep_cache_keys_and_clearing(tmp_path, monkeypatch):
    import streamlit as st
    import config.data_paths as dp
    import services.performance_pipeline as pp
    import services.wind_prep_service as wps
    import services.curtailment_service as cs
    import utils.state_manager as sm

    # --- _perf_snapshot_cache anahtar bileşenleri ---
    curt_p = tmp_path / "curtailment_intervals.parquet"
    pd.DataFrame({"sheet_name": ["P"], "start_dt": [pd.Timestamp("2026-01-01")], "end_dt": [pd.Timestamp("2026-01-01 01:00")]}).to_parquet(curt_p, index=False)
    monkeypatch.setattr(dp, "oku_ortak", lambda ad: curt_p if ad == "curtailment_intervals.parquet" else tmp_path / ad)
    sig1 = pp._perf_curtailment_sig()
    assert sig1[0] > 0 and sig1[1] > 0
    os.utime(curt_p, (time.time() + 5, time.time() + 5))
    sig2 = pp._perf_curtailment_sig()
    assert sig2 != sig1

    pc1 = pd.DataFrame({"WindSpeed": [0.0, 10.0], "Power": [0.0, 3000.0]})
    pc2 = pd.DataFrame({"WindSpeed": [0.0, 10.0], "Power": [0.0, 3100.0]})
    assert pp._perf_pc_mapping_sig({"WTG01": "PC1"}) != pp._perf_pc_mapping_sig({"WTG01": "PC2"})
    assert pp._perf_pc_curves_sig({"PC1": pc1}) != pp._perf_pc_curves_sig({"PC1": pc2})
    assert pp._perf_plant_meta_sig({"WTG01": {"rated_kw": 3000}}) != pp._perf_plant_meta_sig({"WTG01": {"rated_kw": 3100}})

    monkeypatch.setattr(pp, "calculate_plant_deviations_and_champions", lambda **k: ({}, {}, {}, set(), {}))
    monkeypatch.setattr(pp, "calculate_net_deviations", lambda **k: {})
    df_perf = pd.DataFrame(
        {
            "Timestamp": pd.date_range("2026-01-01", periods=2, freq="10min"),
            "Turbine": ["WTG01", "WTG01"],
            "WindSpeed": [5.0, 6.0],
            "ActivePower": [1000.0, 1500.0],
            "Temp": [10.0, 10.5],
        }
    )
    try:
        st.session_state.pop("_perf_snapshot_cache", None)
        snap_a = pp.build_fleet_performance_snapshot(
            df_perf, "P", ["WTG01"], "WindSpeed", "ActivePower", temp_col="Temp",
            time_col="Timestamp", pc_mapping={"WTG01": "PC1"}, pc_curves={"PC1": pc1},
            plant_meta={"WTG01": {"rated_kw": 3000}}, use_density=False, use_curtailment=False, use_pure_normal=False,
        )
        snap_b = pp.build_fleet_performance_snapshot(
            df_perf, "P", ["WTG01"], "WindSpeed", "ActivePower", temp_col="Temp",
            time_col="Timestamp", pc_mapping={"WTG01": "PC1"}, pc_curves={"PC1": pc1},
            plant_meta={"WTG01": {"rated_kw": 3000}}, use_density=False, use_curtailment=False, use_pure_normal=False,
        )
        assert snap_a is snap_b  # aynı içerik + aynı imzalar → önbellek isabeti
        # Güç eğrisi içeriği değişince yeni snapshot hesaplanır
        snap_c = pp.build_fleet_performance_snapshot(
            df_perf, "P", ["WTG01"], "WindSpeed", "ActivePower", temp_col="Temp",
            time_col="Timestamp", pc_mapping={"WTG01": "PC1"}, pc_curves={"PC1": pc2},
            plant_meta={"WTG01": {"rated_kw": 3000}}, use_density=False, use_curtailment=False, use_pure_normal=False,
        )
        assert snap_c is not snap_b
        # YAT dosya imzası değişince de yeni snapshot hesaplanır
        os.utime(curt_p, (time.time() + 60, time.time() + 60))
        snap_d = pp.build_fleet_performance_snapshot(
            df_perf, "P", ["WTG01"], "WindSpeed", "ActivePower", temp_col="Temp",
            time_col="Timestamp", pc_mapping={"WTG01": "PC1"}, pc_curves={"PC1": pc2},
            plant_meta={"WTG01": {"rated_kw": 3000}}, use_density=False, use_curtailment=False, use_pure_normal=False,
        )
        assert snap_d is not snap_c
    finally:
        st.session_state.pop("_perf_snapshot_cache", None)

    # --- _wind_prep_cache anahtarı: density + curtailment/open-meteo mtime ---
    meteo_p = tmp_path / "open_meteo_cache.parquet"
    meteo_p.write_bytes(b"x")

    def _ortak_map(ad):
        if ad == "curtailment_intervals.parquet":
            return curt_p
        if ad == "open_meteo_cache.parquet":
            return meteo_p
        return tmp_path / ad

    monkeypatch.setattr(dp, "oku_ortak", _ortak_map)
    dates = pd.date_range("2026-01-01 00:00", periods=6, freq="10min")
    df_w = pd.DataFrame(
        {
            "PCTimeStamp": dates,
            "Turbine": ["T01"] * 6,
            "Active Power": [100.0, 200.0, 300.0, 400.0, 500.0, 600.0],
            "WindSpeed": [5.0, 6.0, 7.0, 8.0, 9.0, 10.0],
            "WindDir Absolute": [0, 45, 90, 180, 270, 350],
            "Ambient Temp": [12.0, 12.5, 13.0, 13.5, 14.0, 14.5],
        }
    )
    try:
        st.session_state.pop("_wind_prep_cache", None)
        st.session_state["use_air_density_correction"] = True
        wps.prepare_wind_scada_data(df_w, "TestPlant", use_curt=False)
        key_a = st.session_state["_wind_prep_cache"][0]
        st.session_state["use_air_density_correction"] = False
        wps.prepare_wind_scada_data(df_w, "TestPlant", use_curt=False)
        key_b = st.session_state["_wind_prep_cache"][0]
        assert key_b != key_a
        os.utime(curt_p, (time.time() + 120, time.time() + 120))
        wps.prepare_wind_scada_data(df_w, "TestPlant", use_curt=False)
        key_c = st.session_state["_wind_prep_cache"][0]
        assert key_c != key_b
        os.utime(meteo_p, (time.time() + 120, time.time() + 120))
        wps.prepare_wind_scada_data(df_w, "TestPlant", use_curt=False)
        key_d = st.session_state["_wind_prep_cache"][0]
        assert key_d != key_c
    finally:
        st.session_state.pop("_wind_prep_cache", None)
        st.session_state.pop("use_air_density_correction", None)

    # --- Temizleyiciler ilgili oturum önbelleklerini siler ---
    try:
        st.session_state["_perf_snapshot_cache"] = {"k": 1}
        st.session_state["_wind_prep_cache"] = {"k": 2}
        cs.clear_curtailment_caches()
        assert "_perf_snapshot_cache" not in st.session_state
        assert "_wind_prep_cache" not in st.session_state

        monkeypatch.setattr(sm, "release_os_memory", lambda: None)
        st.session_state["_perf_snapshot_cache"] = {"k": 1}
        st.session_state["_wind_prep_cache"] = {"k": 2}
        st.session_state["_editor_export_payload"] = ("sig", "xlsx", b"x")
        st.session_state["_talimat_xl_cache"] = ("sig", b"x")
        sm.clear_all_caches()
        for k in ("_perf_snapshot_cache", "_wind_prep_cache", "_editor_export_payload", "_talimat_xl_cache"):
            assert k not in st.session_state
    finally:
        for k in ("_perf_snapshot_cache", "_wind_prep_cache", "_editor_export_payload", "_talimat_xl_cache"):
            st.session_state.pop(k, None)


def test_s3_load_curtailment_intervals_cache_key_has_mtime_and_size(tmp_path, monkeypatch):
    import config.data_paths as dp
    import loaders.metadata_loader as ml

    pq = tmp_path / "curtailment_intervals.parquet"
    pd.DataFrame(
        [
            {
                "sheet_name": "Test Plant",
                "start_dt": pd.Timestamp("2026-03-20 10:00"),
                "end_dt": pd.Timestamp("2026-03-20 11:00"),
                "talimat_turu": "YAT Talimatı",
            }
        ]
    ).to_parquet(pq, index=False)
    monkeypatch.setattr(dp, "oku_ortak", lambda ad: pq if ad == "curtailment_intervals.parquet" else tmp_path / ad)
    assert hasattr(ml.load_curtailment_intervals, "clear")

    seen = []

    def _fake_cached(plant_name, parquet_path, mtime_ns, size):
        seen.append((plant_name, parquet_path, mtime_ns, size))
        return [("iv",)]

    monkeypatch.setattr(ml, "_load_curtailment_intervals_cached", _fake_cached)
    res1 = ml.load_curtailment_intervals("Test Plant")
    st1 = os.stat(pq)
    assert res1 == [("iv",)]
    assert seen[-1][1] == str(pq)
    assert seen[-1][2] == int(st1.st_mtime_ns) and seen[-1][3] == int(st1.st_size)

    # Dosya içeriği + mtime/size değişince cache anahtarı argümanları değişir
    with open(pq, "ab") as f:
        f.write(b"extra-bytes")
    os.utime(pq, (time.time() + 30, time.time() + 30))
    ml.load_curtailment_intervals("Test Plant")
    assert seen[-1][2:] != seen[0][2:]


# ---------------------------------------------------------------------------
# 7) RAM bütçesi (demet/sözlük içi DataFrame + bytes) ve içerik imzaları
# ---------------------------------------------------------------------------
def test_s3_memory_budget_counts_wrapped_frames_and_bytes_and_evicts(monkeypatch):
    import streamlit as st
    from types import SimpleNamespace
    import utils.state_manager as sm

    monkeypatch.setattr(sm, "release_os_memory", lambda: None)
    n = 40_000
    big1 = pd.DataFrame({f"c{i}": np.arange(n, dtype=float) for i in range(6)})  # ~1.9 MB
    big2 = pd.DataFrame({f"d{i}": np.arange(n, dtype=float) for i in range(6)})
    base_scada = pd.DataFrame({"t": np.arange(100, dtype=float), "p": np.arange(100, dtype=float)})
    base_event = pd.DataFrame({"t": np.arange(10, dtype=float)})
    payload = b"9" * 1_200_000

    keys = [
        "df_scada",
        "df_event",
        "_perf_snapshot_cache",
        "_wind_prep_cache",
        "_editor_export_payload",
        "_cache_perf_grid_summary",
    ]
    saved = {k: st.session_state.get(k) for k in keys}
    try:
        st.session_state["df_scada"] = base_scada
        st.session_state["df_event"] = base_event
        st.session_state["_perf_snapshot_cache"] = (("sig",), SimpleNamespace(df_clean=big1, df_before=big1))
        st.session_state["_wind_prep_cache"] = (("sig2",), (big2, "meta"))
        st.session_state["_editor_export_payload"] = (("sig3",), "xlsx", payload)
        st.session_state["_cache_perf_grid_summary"] = {"sig": 1, "df": big2}

        sizes = sm.session_dataframes_mb()
        for k in ("_perf_snapshot_cache", "_wind_prep_cache", "_editor_export_payload", "_cache_perf_grid_summary"):
            assert sizes.get(k, 0.0) > 0.5, f"{k} sarmalanmış/bayt boyutu ölçülmedi: {sizes.get(k)}"

        res = sm.enforce_memory_budget_bytes(max_mb=0.5)
        for k in ("_perf_snapshot_cache", "_wind_prep_cache", "_editor_export_payload", "_cache_perf_grid_summary"):
            assert k in res["silinen"]
            assert k not in st.session_state
        # Aktif taban çerçeveler korunur
        assert "df_scada" in st.session_state and "df_event" in st.session_state
        assert res["toplam_mb"] < 0.5
    finally:
        for k, v in saved.items():
            if v is None:
                st.session_state.pop(k, None)
            else:
                st.session_state[k] = v


def test_s3_content_signatures_and_excel_hash_contracts():
    from views.components import tab_perf_grid as tpg
    from utils.state_manager import dataframe_content_hash

    df1 = pd.DataFrame({"Turbine": ["WTG01", "WTG02"], "Date": pd.to_datetime(["2026-03-20", "2026-03-21"]), "Prod_MWh": [10.0, 20.0]})
    df2 = df1.copy(deep=True)
    df3 = df1.copy(deep=True)
    df3.loc[0, "Prod_MWh"] = 99.0

    assert tpg._df_columns_sig(df1) == ("Turbine", "Date", "Prod_MWh")
    assert tpg._df_columns_sig(df1) != tpg._df_columns_sig(df1[["Turbine", "Date"]])
    assert tpg._pc_mapping_sig({"WTG01": "PC1"}) != tpg._pc_mapping_sig({"WTG01": "PC2"})
    pc1 = pd.DataFrame({"WindSpeed": [0.0, 10.0], "Power": [0.0, 3000.0]})
    pc2 = pd.DataFrame({"WindSpeed": [0.0, 10.0], "Power": [0.0, 3100.0]})
    assert tpg._pc_curves_sig({"PC1": pc1}) != tpg._pc_curves_sig({"PC1": pc2})
    assert tpg._plant_meta_sig({"WTG01": {"rated_kw": 3000}}) != tpg._plant_meta_sig({"WTG01": {"rated_kw": 3100}})

    h1 = dataframe_content_hash(df1)
    h2 = dataframe_content_hash(df2)
    h3 = dataframe_content_hash(df3)
    assert h1 == h2 and h1 != h3
    assert dataframe_content_hash(pd.DataFrame()) == "empty"

    tpg_src = (REPO_ROOT / "views" / "components" / "tab_perf_grid.py").read_text(encoding="utf-8")
    assert "_pc_mapping_sig(pc_mapping)" in tpg_src
    assert "_pc_curves_sig(pc_curves)" in tpg_src
    assert "_df_columns_sig(df_scada_filtered)" in tpg_src
    assert "id(df_" not in tpg_src

    ev_src = (REPO_ROOT / "views_analysis" / "1_Performans_ve_Guc_Egrisi.py").read_text(encoding="utf-8")
    assert "id(df_event_raw)" not in ev_src
    assert "_ev_content_sig(df_event_raw, time_col='Time from')" in ev_src
    assert "_ev_cols_sig(df_event_raw)" in ev_src
    assert "_ev_pc_mapping_sig(_mapping)" in ev_src
    assert "_ev_pc_curves_sig(_curves)" in ev_src

    # Excel/CSV indirme önbellek imzaları içerik hash'i içerir
    tal_src = (REPO_ROOT / "views_isletme" / "7_Talimat_Girisleri.py").read_text(encoding="utf-8")
    assert "dataframe_content_hash(df_export)" in tal_src
    ap_src = (REPO_ROOT / "views" / "components" / "action_performance_tab.py").read_text(encoding="utf-8")
    assert "dataframe_content_hash(pd.DataFrame(c_table_rows))" in ap_src
    assert "dataframe_content_hash(pd.DataFrame(p_table_rows))" in ap_src
    assert "dataframe_content_hash(pd.DataFrame(bn_rows))" in ap_src
    de_src = (REPO_ROOT / "views" / "components" / "tab_data_editor.py").read_text(encoding="utf-8")
    assert "dataframe_content_hash(df_subset, columns=_ed_export_cols)" in de_src
    lkp_src = (REPO_ROOT / "views_assets" / "7_Parametre_Sozlugu.py").read_text(encoding="utf-8")
    assert "dataframe_content_hash(df_matrix)" in lkp_src


# ---------------------------------------------------------------------------
# 8) EPİAŞ grafik seyreltme, hafif özet bağlamı, veri düzenleyici kopya zinciri
# ---------------------------------------------------------------------------
def test_s3_epias_hourly_plot_downsample_source_contract():
    src = (REPO_ROOT / "views_isletme" / "6_Epias_Gerceklesen_Uretim.py").read_text(encoding="utf-8")
    assert "math.ceil(_detail_n / 5000.0)" in src
    assert "df_filtered.iloc[::_detail_step].copy()" in src
    assert "_plot_downsample_note" in src and "st.info(_plot_downsample_note)" in src
    assert "veri tablosu ve Excel/CSV indirmeleri tam veriyi içerir" in src
    # Tablo/Excel tam df_filtered üzerinden devam eder
    assert "df_table = df_filtered[[" in src


def test_s3_summary_context_need_scada_false_does_not_write_df_scada(tmp_path, monkeypatch):
    import streamlit as st
    import config.data_paths as dp
    import loaders.parquet_loader as pl
    import views.yonetici_ozeti.kpi_and_context as kc

    scada_p = tmp_path / "scada.parquet"
    scada_p.write_bytes(b"dummy")
    event_p = tmp_path / "event_missing.parquet"
    monkeypatch.setattr(dp, "oku_scada", lambda plant: scada_p)
    monkeypatch.setattr(dp, "oku_event", lambda plant: event_p)
    monkeypatch.setattr(dp, "oku_ortak", lambda ad: tmp_path / ad)
    monkeypatch.setattr(dp, "oku_daily", lambda plant, suffix="": tmp_path / "daily_missing.parquet")
    monkeypatch.setattr(dp, "oku_provenance", lambda plant, suffix="": tmp_path / "prov_missing.json")

    calls = {"daily": 0}

    def _fake_daily(*a, **k):
        calls["daily"] += 1
        if calls["daily"] == 1:
            return pd.DataFrame()
        return pd.DataFrame({"Date": pd.Series([datetime.date(2026, 12, 19)], dtype=object), "Prod_MWh": [10.0]})

    monkeypatch.setattr(kc, "get_or_load_daily_summary", _fake_daily)
    monkeypatch.setattr(kc, "get_imputed_scada_for_plant", lambda *a, **k: pd.DataFrame({"PCTimeStamp": pd.to_datetime(["2026-12-19"]), "ActivePower": [100.0]}))
    loaded_paths = []

    def _fake_load_parquet(path, *a, **k):
        loaded_paths.append(str(path))
        return pd.DataFrame()

    monkeypatch.setattr(pl, "load_parquet_cached", _fake_load_parquet)

    keys = ["selected_plant", "use_air_density_correction", "df_scada", "_loaded_plant", "df_event", "global_start_date", "global_end_date", "turbine_metadata", "pc_mapping", "pc_curves"]
    saved = {k: st.session_state.get(k) for k in keys}
    try:
        for k in keys:
            st.session_state.pop(k, None)
        st.session_state["selected_plant"] = "Test WPP"
        st.session_state["use_air_density_correction"] = True
        ctx = kc.load_summary_context(need_scada=False)
        assert "df_scada" not in st.session_state
        assert ctx["df_scada"].empty
        # need_scada=False iken SCADA parquet oturuma yüklenmez
        assert loaded_paths == []
    finally:
        for k, v in saved.items():
            if v is None:
                st.session_state.pop(k, None)
            else:
                st.session_state[k] = v


def test_s3_data_editor_reduces_copy_chain_source_contract():
    src = (REPO_ROOT / "views" / "components" / "tab_data_editor.py").read_text(encoding="utf-8")
    assert "df_master = st.session_state['df_scada'].copy()" not in src
    assert "df_master = st.session_state['df_event'].copy()" not in src
    assert "df_master = df_master[cols_order]" not in src
    assert "df_subset = df_master[mask].copy()" not in src
    # Görüntü sırası yalnızca <=5000 satırlık dilimde uygulanır
    assert "df_display = df_display[_cols_order]" in src
    assert "export_df = df_subset.copy()" not in src
    # Kayıt yolu tek kalıcı kopya ve mevcut Selected drop sözleşmesini korur
    assert src.count("updated_master = df_master.copy()") >= 2
    drop_stmt = "updated_master = updated_master.drop(columns=['Calculated Lost kWh (Selected)'], errors='ignore')"
    assert src.count(drop_stmt) >= 2
