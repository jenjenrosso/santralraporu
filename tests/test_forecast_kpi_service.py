# -*- coding: utf-8 -*-
"""FAZ C — GÖP Tahmin Performans & KPI servis testleri.

Canlı `data/` klasörüne dokunmaz; snapshot SQLite `tmp_path` içinde kurulur,
EPİAŞ OSOS ve YAT bayrakları monkeypatch ile sentetik beslenir. Open-Meteo'ya
hiçbir ağ isteği atılmaz.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from repositories import forecast_snapshot_repo as repo
from services import forecast_kpi_service as kpi


DAY1_RUN = "2026-12-17"
DAY1_TARGET = "2026-12-18"
DAY2_RUN = "2026-12-18"
DAY2_TARGET = "2026-12-19"
PLANT = "Test WPP"


def _hour_series(base_date: str):
    return [pd.Timestamp(base_date) + pd.Timedelta(hours=h) for h in range(24)]


def _make_rows(
    run_date: str,
    target_date: str,
    run_slot: str = "09:30",
    *,
    base_pred: float = 10.0,
    base_osos: float = 9.0,
    zero_osos_hours=(),
    yat_hours=(),
    yat_osos: float = 10.0,
    speed_fn=None,
    dir_fn=None,
    temp_fn=None,
    hybrid: bool = False,
) -> tuple[list[dict], dict]:
    """24 saatlik sentetik snapshot satırı + aynı gün için OSOS sözlüğü üretir."""
    ts_list = _hour_series(target_date)
    rows = []
    osos = {}
    run_ts = f"{run_date} 09:30:00"
    for h, ts in enumerate(ts_list):
        pred = float(base_pred)
        if h in zero_osos_hours:
            a = 0.0
        elif h in yat_hours:
            a = float(yat_osos)
        else:
            a = float(base_osos)
        speed = float(speed_fn(h)) if speed_fn else 6.0
        wdir = float(dir_fn(h)) if dir_fn else 0.0
        temp = float(temp_fn(h)) if temp_fn else 20.0
        row = {
            "target_ts": ts.strftime("%Y-%m-%d %H:%M:%S"),
            "horizon_hours": 15 + h,
            "pred_v2_mwh": pred,
            "pred_v1_mwh": pred,
            "wind_speed_100m": speed,
            # 0.0 = kalibrasyon yok / yer tutucu → servis ham 100 m hızına düşer
            "calibrated_wind_ms": 0.0,
            "icing_risk_pct": 0.0,
            "temp_c": temp,
            "wind_direction_100m": wdir,
        }
        if hybrid:
            row["pred_ges_export_mwh"] = pred * 0.1
            row["pred_ges_pot_mwh"] = pred * 0.12
            row["pred_ges_clipped_mwh"] = pred * 0.02
            row["pred_hybrid_mwh"] = pred + pred * 0.1
        rows.append(row)
        osos[ts] = {
            "total": a,
            "wind": a,
            "solar": pred * 0.1 if hybrid else np.nan,
        }
    return rows, osos


def _write_plant(db_path, plant_id, run_date, rows, run_slot="09:30"):
    n = repo.save_plant_snapshot_rows(
        run_date=run_date,
        run_slot=run_slot,
        run_ts=f"{run_date} {run_slot}:00",
        plant_id=plant_id,
        rows=rows,
        db_path=db_path,
    )
    assert n == len(rows)


def _install_fake_actuals(monkeypatch, osos_map: dict, yat_set=None):
    """osos_map: {pd.Timestamp: {'total','wind','solar'}} — saat bazlı OSOS sözlüğü."""
    yat_set = set(yat_set or [])

    def _fake_epias(plant_id, min_dt, max_dt):
        out = []
        for ts, vals in osos_map.items():
            if pd.Timestamp(min_dt) <= ts <= pd.Timestamp(max_dt):
                out.append(
                    {
                        "Hourly_Time": ts,
                        "EPIAS_Total_MWh": vals.get("total", np.nan),
                        "EPIAS_Wind_MWh": vals.get("wind", np.nan),
                        "EPIAS_Solar_MWh": vals.get("solar", np.nan),
                    }
                )
        cols = ["Hourly_Time", "EPIAS_Total_MWh", "EPIAS_Wind_MWh", "EPIAS_Solar_MWh"]
        return pd.DataFrame(out, columns=cols) if out else pd.DataFrame(columns=cols)

    def _fake_yat(plant_id, timestamps):
        return np.array([pd.Timestamp(t) in yat_set for t in timestamps], dtype=bool)

    monkeypatch.setattr(kpi, "_load_epias_actuals", _fake_epias)
    monkeypatch.setattr(kpi, "_load_official_yat_mask", _fake_yat)


def _speed_day1(h: int) -> float:
    # 4 saatlik bloklar: 0–3, 3–5, 5–7, 7–9, 9–11, 11–13
    return [2.0, 4.0, 6.0, 8.0, 10.0, 12.0][h // 4]


def _speed_day2(h: int) -> float:
    return 14.0 if h < 12 else 6.0


def _dir_day1(h: int) -> float:
    # 0°→K, 90°→D, 225°→GB, 350°→K (345–360/0–22.5 K), 180°→G, 270°→B
    return [0.0, 90.0, 225.0, 350.0, 180.0, 270.0][h // 4]


def _dir_day2(h: int) -> float:
    return [0.0, 90.0, 225.0, 350.0, 180.0, 270.0][min(h // 4, 5)]


def _temp_day1(h: int) -> float:
    if h < 6:
        return 3.0
    if h < 12:
        return 10.0
    if h < 18:
        return 20.0
    return 28.0


@pytest.fixture()
def dataset(tmp_path, monkeypatch):
    db = tmp_path / "forecast_snapshots.db"
    rows1, osos1 = _make_rows(
        DAY1_RUN,
        DAY1_TARGET,
        base_pred=10.0,
        base_osos=9.0,
        zero_osos_hours={20, 21, 22, 23},
        speed_fn=_speed_day1,
        dir_fn=_dir_day1,
        temp_fn=_temp_day1,
    )
    rows2, osos2 = _make_rows(
        DAY2_RUN,
        DAY2_TARGET,
        base_pred=5.0,
        base_osos=5.0,
        yat_hours={23},
        yat_osos=10.0,
        speed_fn=_speed_day2,
        dir_fn=_dir_day2,
    )
    _write_plant(db, PLANT, DAY1_RUN, rows1)
    _write_plant(db, PLANT, DAY2_RUN, rows2)
    osos = {**osos1, **osos2}
    yat_ts = {pd.Timestamp(DAY2_TARGET) + pd.Timedelta(hours=23)}
    _install_fake_actuals(monkeypatch, osos, yat_ts)
    return db


# ---------------------------------------------------------------------------
# Matematik: WMAPE, Günlük Ort. MAPE, Gerçekleşme, Bias (0 MWh OSOS saatleri)
# ---------------------------------------------------------------------------
def test_summary_math_zero_osos_hours_do_not_blow_up(dataset):
    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=dataset)
    assert res["has_data"] is True
    s = res["summary"]

    # Gün 1: 20 saat (10 vs 9), 4 saat (10 vs 0) → Pred 240, OSOS 180, |Hata| 60
    # Gün 2: YAT saat 23 hariç → 23 saat (5 vs 5) → Pred 115, OSOS 115, |Hata| 0
    assert s["total_pred_mwh"] == pytest.approx(355.0)
    assert s["total_osos_mwh"] == pytest.approx(295.0)
    assert s["diff_mwh"] == pytest.approx(60.0)
    assert s["realization_pct"] == pytest.approx(295.0 / 355.0 * 100.0)
    # WMAPE = 60 / 295 * 100 (0 MWh OSOS saatleri paydada sorun çıkarmaz)
    assert s["wmape_pct"] == pytest.approx(60.0 / 295.0 * 100.0)
    # Günlük: gün1 = 60/180*100 = 33.333, gün2 = 0 → ortalama = 16.6667
    assert s["daily_mape_pct"] == pytest.approx((60.0 / 180.0 * 100.0 + 0.0) / 2.0)
    assert s["daily_mape_days"] == 2
    assert s["hourly_mae_mwh"] == pytest.approx(60.0 / 47.0)
    assert s["bias_mwh"] == pytest.approx(60.0 / 47.0)
    assert s["matched_days"] == 2
    assert s["matched_hours"] == 47
    assert s["excluded_yat_hours"] == 1
    assert s["has_wind_dir"] is True
    assert s["has_temp"] is True


def test_summary_bias_sign_cancellation_differs_from_mae(tmp_path, monkeypatch):
    """Karma işaretli sapmalarda bias_mwh saatlik MAE'den farklı olmalı (işaretli ort. vs mutlak ort.)."""
    db = tmp_path / "kpi_mixed_sign.db"
    rows, osos = _make_rows(DAY1_RUN, DAY1_TARGET, base_pred=10.0, base_osos=9.0)
    # 12 saat OSOS 12 (sapma -2), 12 saat OSOS 8 (sapma +2) → net bias 0, MAE 2.0
    for h, ts in enumerate(_hour_series(DAY1_TARGET)):
        a = 12.0 if h < 12 else 8.0
        osos[ts] = {"total": a, "wind": a, "solar": np.nan}
    _write_plant(db, PLANT, DAY1_RUN, rows)
    _install_fake_actuals(monkeypatch, osos)

    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=db)
    assert res["has_data"] is True
    s = res["summary"]
    assert s["total_pred_mwh"] == pytest.approx(240.0)
    assert s["total_osos_mwh"] == pytest.approx(240.0)
    assert s["diff_mwh"] == pytest.approx(0.0)
    assert s["bias_mwh"] == pytest.approx(0.0)
    assert s["hourly_mae_mwh"] == pytest.approx(2.0)
    assert s["bias_mwh"] != pytest.approx(s["hourly_mae_mwh"])
    assert s["wmape_pct"] == pytest.approx(48.0 / 240.0 * 100.0)


def test_summary_wmape_nan_when_total_osos_zero(tmp_path, monkeypatch):
    """Toplam OSOS 0 iken özet WMAPE sıfıra bölünüp sonsuz üretmemeli; NaN/None dönmeli."""
    db = tmp_path / "kpi_zero_osos.db"
    rows, osos = _make_rows(DAY1_RUN, DAY1_TARGET, base_pred=10.0, base_osos=0.0)
    _write_plant(db, PLANT, DAY1_RUN, rows)
    _install_fake_actuals(monkeypatch, osos)

    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=db)
    assert res["has_data"] is True
    s = res["summary"]
    assert s["total_osos_mwh"] == pytest.approx(0.0)
    wmape = s["wmape_pct"]
    assert wmape is None or bool(np.isnan(wmape)), f"WMAPE NaN/None olmalı, mevcut: {wmape!r}"
    if wmape is not None:
        assert not np.isinf(wmape)


def test_daily_df_values(dataset):
    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=dataset)
    daily = res["daily_df"]
    assert list(daily["target_date"]) == [DAY1_TARGET, DAY2_TARGET]

    d1 = daily.iloc[0]
    assert d1["run_date"] == DAY1_RUN
    assert d1["Pred_MWh"] == pytest.approx(240.0)
    assert d1["OSOS_MWh"] == pytest.approx(180.0)
    assert d1["Diff_MWh"] == pytest.approx(60.0)
    assert d1["Abs_Err_MWh"] == pytest.approx(60.0)
    assert d1["Realization_Pct"] == pytest.approx(75.0)
    assert d1["Daily_MAPE_Pct"] == pytest.approx(33.3333, abs=1e-3)
    assert d1["WMAPE_Pct"] == pytest.approx(33.3333, abs=1e-3)
    assert d1["Matched_Hours"] == 24
    assert d1["YAT_Hours"] == 0
    assert d1["Avg_Temp_C"] == pytest.approx((6 * 3 + 6 * 10 + 6 * 20 + 6 * 28) / 24.0)

    d2 = daily.iloc[1]
    assert d2["Pred_MWh"] == pytest.approx(115.0)
    assert d2["OSOS_MWh"] == pytest.approx(115.0)
    assert d2["Diff_MWh"] == pytest.approx(0.0)
    assert d2["Realization_Pct"] == pytest.approx(100.0)
    assert d2["Daily_MAPE_Pct"] == pytest.approx(0.0)
    assert d2["Matched_Hours"] == 23
    assert d2["YAT_Hours"] == 1


def test_exclude_yat_false_includes_yat_hours(dataset):
    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=False, db_path=dataset)
    s = res["summary"]
    # Gün 2 son saat dahil: Pred 120, OSOS 125, |Hata| 5
    assert s["total_pred_mwh"] == pytest.approx(360.0)
    assert s["total_osos_mwh"] == pytest.approx(305.0)
    assert s["diff_mwh"] == pytest.approx(55.0)
    assert s["wmape_pct"] == pytest.approx(65.0 / 305.0 * 100.0)
    assert s["daily_mape_pct"] == pytest.approx((60.0 / 180.0 * 100.0 + 5.0 / 125.0 * 100.0) / 2.0)
    assert s["bias_mwh"] == pytest.approx(55.0 / 48.0)
    assert s["hourly_mae_mwh"] == pytest.approx(65.0 / 48.0)
    assert s["matched_hours"] == 48
    assert s["excluded_yat_hours"] == 0
    daily = res["daily_df"].set_index("target_date")
    assert daily.loc[DAY2_TARGET, "YAT_Hours"] == 1
    assert daily.loc[DAY2_TARGET, "Pred_MWh"] == pytest.approx(120.0)


def test_daily_mape_ignores_low_osos_and_short_days(tmp_path, monkeypatch):
    db = tmp_path / "kpi_short.db"
    # Day1: sadece 10 eşleşen saat (>=18 şartı yok) → Günlük Ort. MAPE'ye girmez
    rows1, osos1 = _make_rows(DAY1_RUN, DAY1_TARGET, base_pred=10.0, base_osos=5.0)
    rows1 = rows1[:10]
    # Day2: 24 saat ama toplam OSOS 4.0 MWh (<5 MWh eşiği) → girmez
    rows2 = []
    osos2 = {}
    for h, ts in enumerate(_hour_series(DAY2_TARGET)):
        rows2.append(
            {
                "target_ts": ts.strftime("%Y-%m-%d %H:%M:%S"),
                "horizon_hours": 15 + h,
                "pred_v2_mwh": 1.0,
                "pred_v1_mwh": 1.0,
                "wind_speed_100m": 5.0,
                "calibrated_wind_ms": 0.0,
                "temp_c": 10.0,
                "wind_direction_100m": 45.0,
            }
        )
        osos2[ts] = {"total": 4.0 / 24.0, "wind": 4.0 / 24.0, "solar": np.nan}
    _write_plant(db, PLANT, DAY1_RUN, rows1)
    _write_plant(db, PLANT, DAY2_RUN, rows2)
    _install_fake_actuals(monkeypatch, {**osos1, **osos2})

    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=db)
    assert res["has_data"] is True
    assert res["summary"]["daily_mape_days"] == 0
    assert np.isnan(res["summary"]["daily_mape_pct"])
    assert res["summary"]["matched_days"] == 2
    assert res["summary"]["matched_hours"] == 34


# ---------------------------------------------------------------------------
# Yön / hız / sıcaklık kırılımları
# ---------------------------------------------------------------------------
def test_direction_sector_mapping_edges():
    assert kpi.direction_to_sector_index(0.0) == 0      # K
    assert kpi.direction_to_sector_index(90.0) == 2     # D
    assert kpi.direction_to_sector_index(225.0) == 5    # GB
    assert kpi.direction_to_sector_index(350.0) == 0    # K
    assert kpi.direction_to_sector_index(359.9) == 0    # K
    assert kpi.direction_to_sector_index(45.0) == 1     # KD
    assert kpi.direction_to_sector_index(315.0) == 7    # KB
    assert kpi.direction_to_sector_index(22.4) == 0     # K sınırı
    assert kpi.direction_to_sector_index(22.5) == 1     # KD başlangıcı
    assert kpi.direction_to_sector_index(float("nan")) == -1
    assert kpi.SECTOR_LABELS[0] == "K (0°)"
    assert kpi.SECTOR_LABELS[2] == "D (90°)"
    assert kpi.SECTOR_LABELS[5] == "GB (225°)"


def test_wind_bin_edges():
    assert kpi._wind_bin_of(0.0) == "0–3"
    assert kpi._wind_bin_of(2.99) == "0–3"
    assert kpi._wind_bin_of(3.0) == "3–5"
    assert kpi._wind_bin_of(5.0) == "5–7"
    assert kpi._wind_bin_of(7.0) == "7–9"
    assert kpi._wind_bin_of(9.0) == "9–11"
    assert kpi._wind_bin_of(11.0) == "11–13"
    assert kpi._wind_bin_of(13.0) == "13+"
    assert kpi._wind_bin_of(25.0) == "13+"
    assert kpi._wind_bin_of(float("nan")) is None


def test_by_direction_df(dataset):
    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=dataset)
    d = res["by_direction_df"]
    assert list(d["sector_deg"]) == [0, 90, 180, 225, 270]
    assert list(d["Sektör"]) == ["K (0°)", "D (90°)", "G (180°)", "GB (225°)", "B (270°)"]
    assert int(d["Saat"].sum()) == 47

    # K: gün1 0° (h0–3) + 350° (h12–15) ve gün2 0° (h0–3) + 350° (h12–15) → 16 saat
    k = d.set_index("Sektör").loc["K (0°)"]
    assert k["Saat"] == 16
    assert k["Ort_Tahmin_MWh"] == pytest.approx(120.0 / 16.0)
    assert k["Ort_OSOS_MWh"] == pytest.approx(112.0 / 16.0)
    assert k["Bias_MWh"] == pytest.approx(8.0 / 16.0)
    assert k["MAE_MWh"] == pytest.approx(8.0 / 16.0)
    assert k["WMAPE_Pct"] == pytest.approx(8.0 / 112.0 * 100.0)
    assert k["Realization_Pct"] == pytest.approx(112.0 / 120.0 * 100.0)
    assert k["Ort_Ruzgar_ms"] == pytest.approx((4 * 2.0 + 4 * 8.0 + 4 * 14.0 + 4 * 6.0) / 16.0)

    b = d.set_index("Sektör").loc["B (270°)"]
    assert b["Saat"] == 7
    assert b["Bias_MWh"] == pytest.approx(40.0 / 7.0)
    assert b["WMAPE_Pct"] == pytest.approx(40.0 / 15.0 * 100.0)
    assert b["Ort_OSOS_MWh"] == pytest.approx(15.0 / 7.0)


def test_by_wind_bin_df(dataset):
    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=dataset)
    w = res["by_wind_bin_df"].set_index("Hiz_Bandi")
    assert list(w.index) == ["0–3", "3–5", "5–7", "7–9", "9–11", "11–13", "13+"]

    assert w.loc["0–3", "Saat"] == 4
    assert w.loc["0–3", "Bias_MWh"] == pytest.approx(1.0)
    assert w.loc["0–3", "WMAPE_Pct"] == pytest.approx(4.0 / 36.0 * 100.0)
    assert w.loc["0–3", "Realization_Pct"] == pytest.approx(90.0)

    assert w.loc["5–7", "Saat"] == 15
    assert w.loc["5–7", "Bias_MWh"] == pytest.approx(4.0 / 15.0)
    assert w.loc["5–7", "WMAPE_Pct"] == pytest.approx(4.0 / 91.0 * 100.0)
    assert w.loc["5–7", "Ort_Tahmin_MWh"] == pytest.approx(95.0 / 15.0)
    assert w.loc["5–7", "Ort_OSOS_MWh"] == pytest.approx(91.0 / 15.0)

    assert w.loc["11–13", "Saat"] == 4
    assert w.loc["11–13", "Bias_MWh"] == pytest.approx(10.0)
    # Bu bantta gerçekleşen toplamı 0 → WMAPE tanımsız (NaN) ama patlamıyor; gerçekleşme %0
    assert np.isnan(w.loc["11–13", "WMAPE_Pct"])
    assert w.loc["11–13", "Realization_Pct"] == pytest.approx(0.0)

    assert w.loc["13+", "Saat"] == 12
    assert w.loc["13+", "Bias_MWh"] == pytest.approx(0.0)
    assert w.loc["13+", "WMAPE_Pct"] == pytest.approx(0.0)
    assert int(w["Saat"].sum()) == 47


def test_calibrated_wind_used_when_positive(tmp_path, monkeypatch):
    db = tmp_path / "kpi_calwind.db"
    rows, osos = _make_rows(DAY1_RUN, DAY1_TARGET, base_pred=10.0, base_osos=9.0, speed_fn=lambda h: 2.0)
    for r in rows:
        # Ham hız 2 m/s (0–3 bandı) ama kalibre hız 14 m/s (13+ bandı) → kalibre kullanılmalı
        r["calibrated_wind_ms"] = 14.0
    _write_plant(db, PLANT, DAY1_RUN, rows)
    _install_fake_actuals(monkeypatch, osos)

    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=db)
    w = res["by_wind_bin_df"].set_index("Hiz_Bandi")
    assert list(w.index) == ["13+"]
    assert w.loc["13+", "Saat"] == 24
    d = res["by_direction_df"]
    assert pytest.approx(d["Ort_Ruzgar_ms"].iloc[0]) == 14.0


def test_dir_wind_matrix(dataset):
    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=dataset)
    m = res["dir_wind_matrix"]
    sectors = m["sectors"]
    bins = m["wind_bins"]
    assert sectors == list(kpi.SECTOR_LABELS)
    assert bins == list(kpi.WIND_BIN_LABELS)
    saat = m["Saat"]
    bias = m["Bias_MWh"]
    wmape = m["WMAPE_Pct"]
    low = m["low_sample"]

    assert int(saat.to_numpy().sum()) == 47
    assert saat.loc["K (0°)", "0–3"] == 4
    assert bias.loc["K (0°)", "0–3"] == pytest.approx(1.0)
    assert wmape.loc["K (0°)", "0–3"] == pytest.approx(4.0 / 36.0 * 100.0)
    assert saat.loc["K (0°)", "7–9"] == 4
    assert bias.loc["K (0°)", "7–9"] == pytest.approx(1.0)
    assert saat.loc["K (0°)", "5–7"] == 4
    assert bias.loc["K (0°)", "5–7"] == pytest.approx(0.0)
    assert saat.loc["K (0°)", "13+"] == 4
    assert bias.loc["K (0°)", "13+"] == pytest.approx(0.0)
    # 350° (K) yönü ile 7–9 bandı: gün1 h12–15
    assert saat.loc["K (0°)", "7–9"] == 4
    assert bias.loc["K (0°)", "7–9"] == pytest.approx(1.0)
    assert saat.loc["B (270°)", "11–13"] == 4
    assert bias.loc["B (270°)", "11–13"] == pytest.approx(10.0)
    assert saat.loc["B (270°)", "5–7"] == 3
    assert bias.loc["B (270°)", "5–7"] == pytest.approx(0.0)
    assert saat.loc["GB (225°)", "13+"] == 4
    assert bias.loc["GB (225°)", "13+"] == pytest.approx(0.0)
    # Boş hücreler NaN + 0 saat + düşük örnek
    assert saat.loc["KD (45°)", "0–3"] == 0
    assert np.isnan(bias.loc["KD (45°)", "0–3"])
    assert bool(low.loc["KD (45°)", "0–3"]) is True
    # 3 saatlik hücre düşük örnek DEĞİL (eşik < 3)
    assert bool(low.loc["B (270°)", "5–7"]) is False
    assert m["low_sample_threshold"] == 3


def test_dir_wind_matrix_low_sample_flag(tmp_path, monkeypatch):
    db = tmp_path / "kpi_low.db"
    rows, osos = _make_rows(
        DAY1_RUN,
        DAY1_TARGET,
        base_pred=10.0,
        base_osos=9.0,
        yat_hours=set(range(2, 24)),  # sadece 2 saat kalsın
        dir_fn=lambda h: 45.0,       # KD
        speed_fn=lambda h: 14.0,     # 13+
    )
    _write_plant(db, PLANT, DAY1_RUN, rows)
    yat_ts = {pd.Timestamp(DAY1_TARGET) + pd.Timedelta(hours=h) for h in range(2, 24)}
    _install_fake_actuals(monkeypatch, osos, yat_ts)

    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=db)
    m = res["dir_wind_matrix"]
    assert m["Saat"].loc["KD (45°)", "13+"] == 2
    assert bool(m["low_sample"].loc["KD (45°)", "13+"]) is True
    d = res["by_direction_df"].set_index("Sektör")
    assert d.loc["KD (45°)", "Saat"] == 2
    assert d.loc["KD (45°)", "Bias_MWh"] == pytest.approx(1.0)


def test_by_temp_bin_df(dataset):
    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=dataset)
    t = res["by_temp_bin_df"].set_index("Sicaklik_Bandi")
    assert list(t.index) == ["<5°C", "5–15°C", "15–25°C", ">25°C"]
    assert t.loc["<5°C", "Saat"] == 6
    assert t.loc["<5°C", "Bias_MWh"] == pytest.approx(1.0)
    assert t.loc["5–15°C", "Saat"] == 6
    assert t.loc["15–25°C", "Saat"] == 6 + 23  # gün1 6 saat + gün2 23 saat (YAT hariç)
    assert t.loc["15–25°C", "Bias_MWh"] == pytest.approx(6.0 / 29.0)
    assert t.loc[">25°C", "Saat"] == 6
    assert t.loc[">25°C", "Bias_MWh"] == pytest.approx(42.0 / 6.0)
    assert int(t["Saat"].sum()) == 47


def test_temp_bin_edges():
    assert kpi._temp_bin_of(4.9) == "<5°C"
    assert kpi._temp_bin_of(5.0) == "5–15°C"
    assert kpi._temp_bin_of(15.0) == "15–25°C"
    assert kpi._temp_bin_of(25.0) == "15–25°C"
    assert kpi._temp_bin_of(25.1) == ">25°C"
    assert kpi._temp_bin_of(float("nan")) is None


# ---------------------------------------------------------------------------
# Saros hibrit / GES serileri
# ---------------------------------------------------------------------------
def test_saros_series_modes(tmp_path, monkeypatch):
    db = tmp_path / "kpi_saros.db"
    rows, osos = _make_rows(
        DAY1_RUN,
        DAY1_TARGET,
        base_pred=10.0,
        base_osos=9.0,
        hybrid=True,
        dir_fn=lambda h: 270.0,
        speed_fn=lambda h: 8.0,
    )
    # Gerçekleşen farklılaşsın: rüzgâr 9, güneş 1, toplam 10
    for ts in osos:
        osos[ts]["wind"] = 9.0
        osos[ts]["solar"] = 1.0
        osos[ts]["total"] = 10.0
    _write_plant(db, "9 - Saros WPP", DAY1_RUN, rows)
    _install_fake_actuals(monkeypatch, osos)

    res_res = kpi.build_gop_kpi_dataset("9 - Saros WPP", exclude_yat=True, series_mode="res", db_path=db)
    assert res_res["has_data"] is True
    assert res_res["is_hybrid_plant"] is True
    # Saros RES: EPIAS_Wind_MWh (toplam değil)
    assert res_res["summary"]["total_pred_mwh"] == pytest.approx(240.0)
    assert res_res["summary"]["total_osos_mwh"] == pytest.approx(216.0)
    assert res_res["summary"]["diff_mwh"] == pytest.approx(24.0)

    res_hyb = kpi.build_gop_kpi_dataset("9 - Saros WPP", exclude_yat=True, series_mode="hybrid", db_path=db)
    assert res_hyb["has_data"] is True
    # Hibrit tahmin = pred_hybrid_mwh = 11, OSOS = EPIAS_Total = 10
    assert res_hyb["summary"]["total_pred_mwh"] == pytest.approx(264.0)
    assert res_hyb["summary"]["total_osos_mwh"] == pytest.approx(240.0)
    assert res_hyb["summary"]["diff_mwh"] == pytest.approx(24.0)
    assert res_hyb["summary"]["realization_pct"] == pytest.approx(240.0 / 264.0 * 100.0)

    res_ges = kpi.build_gop_kpi_dataset("9 - Saros WPP", exclude_yat=True, series_mode="ges", db_path=db)
    assert res_ges["has_data"] is True
    # GES tahmin = pred_ges_export_mwh = 1.0, OSOS = EPIAS_Solar = 1.0
    assert res_ges["summary"]["total_pred_mwh"] == pytest.approx(24.0)
    assert res_ges["summary"]["total_osos_mwh"] == pytest.approx(24.0)
    assert res_ges["summary"]["diff_mwh"] == pytest.approx(0.0)
    assert res_ges["summary"]["wmape_pct"] == pytest.approx(0.0)


def test_hybrid_mode_rejected_for_non_saros(dataset):
    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, series_mode="hybrid", db_path=dataset)
    assert res["has_data"] is False
    assert res["no_data_reason"] == "series_not_available"
    assert res["message"] == kpi.EMPTY_MESSAGE
    res2 = kpi.build_gop_kpi_dataset(PLANT, series_mode="ges", db_path=dataset)
    assert res2["has_data"] is False
    with pytest.raises(ValueError):
        kpi.build_gop_kpi_dataset(PLANT, series_mode="gecersiz", db_path=dataset)


def test_non_saros_res_falls_back_to_total_when_wind_missing(tmp_path, monkeypatch):
    db = tmp_path / "kpi_fallback.db"
    rows, osos = _make_rows(DAY1_RUN, DAY1_TARGET, base_pred=10.0, base_osos=9.0)
    for ts in osos:
        osos[ts]["wind"] = np.nan  # yalnızca toplam var
        osos[ts]["total"] = 9.0
    _write_plant(db, PLANT, DAY1_RUN, rows)
    _install_fake_actuals(monkeypatch, osos)

    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=db)
    assert res["has_data"] is True
    assert res["summary"]["total_osos_mwh"] == pytest.approx(216.0)


# ---------------------------------------------------------------------------
# Dürüst boş durum, 09:30 zorunluluğu ve eski arşiv slotları
# ---------------------------------------------------------------------------
def test_empty_when_no_snapshots(tmp_path, monkeypatch):
    db = tmp_path / "kpi_empty.db"
    _install_fake_actuals(monkeypatch, {})
    res = kpi.build_gop_kpi_dataset(PLANT, db_path=db)
    assert res["has_data"] is False
    assert res["no_data_reason"] == "no_snapshots"
    assert res["message"] == kpi.EMPTY_MESSAGE
    assert res["message"] == (
        "Henüz 09:30 GÖP (D+1) tahmini ile eşleşen OSOS verisi bulunmuyor; "
        "sabah 09:30 çekimleri ve ertesi gün OSOS verileri geldikçe bu sayfa otomatik dolacaktır."
    )
    assert res["daily_df"].empty and res["hourly_df"].empty
    assert res["summary"]["matched_hours"] == 0
    assert res["dir_wind_matrix"]["Saat"].to_numpy().sum() == 0


def test_legacy_only_is_not_reported_as_0930_dataset(tmp_path, monkeypatch):
    db = tmp_path / "kpi_legacy.db"
    rows, osos = _make_rows(DAY1_RUN, DAY1_TARGET, base_pred=10.0, base_osos=9.0)
    # Eski 6 slotlu arşiv: yalnızca 12:00 slotu, 09:30 satırı yok
    _write_plant(db, PLANT, DAY1_RUN, rows, run_slot="12:00")
    _install_fake_actuals(monkeypatch, osos)

    res_default = kpi.build_gop_kpi_dataset(PLANT, db_path=db)
    assert res_default["has_data"] is False
    assert res_default["no_data_reason"] == "no_0930_snapshots"
    assert res_default["message"] == kpi.EMPTY_MESSAGE

    res_legacy = kpi.build_gop_kpi_dataset(PLANT, include_legacy_slots=True, db_path=db)
    assert res_legacy["has_data"] is True
    assert res_legacy["include_legacy_slots"] is True
    assert res_legacy["legacy_rows_used"] == 24
    assert res_legacy["summary"]["matched_hours"] == 24
    assert res_legacy["summary"]["total_pred_mwh"] == pytest.approx(240.0)


def test_0930_rows_take_priority_over_legacy(tmp_path, monkeypatch):
    db = tmp_path / "kpi_mix.db"
    rows_d1, osos = _make_rows(DAY1_RUN, DAY1_TARGET, base_pred=10.0, base_osos=9.0)
    rows_leg = [dict(r) for r in rows_d1]
    for r in rows_leg:
        r["pred_v2_mwh"] = 99.0  # eski slot farklı tahmin; 09:30 varken kullanılmamalı
        r["horizon_hours"] = 24
    _write_plant(db, PLANT, DAY1_RUN, rows_d1, run_slot="09:30")
    _write_plant(db, PLANT, DAY1_RUN, rows_leg, run_slot="12:00")
    # İkinci gün sadece eski slot var → include_legacy_slots ile eklenmeli
    rows_d2, osos2 = _make_rows(DAY2_RUN, DAY2_TARGET, base_pred=5.0, base_osos=5.0)
    rows_d2_leg = [dict(r) for r in rows_d2]
    for r in rows_d2_leg:
        r["horizon_hours"] = 24
    _write_plant(db, PLANT, DAY2_RUN, rows_d2_leg, run_slot="12:00")
    _install_fake_actuals(monkeypatch, {**osos, **osos2})

    res = kpi.build_gop_kpi_dataset(PLANT, include_legacy_slots=True, db_path=db)
    assert res["has_data"] is True
    assert res["legacy_rows_used"] == 24
    daily = res["daily_df"].set_index("target_date")
    # Gün 1: 09:30 kaydı korunur (99 değil 10)
    assert daily.loc[DAY1_TARGET, "Pred_MWh"] == pytest.approx(240.0)
    # Gün 2: eski arşiv slotundan gelir
    assert daily.loc[DAY2_TARGET, "Pred_MWh"] == pytest.approx(120.0)


def test_date_filter_and_empty_range(dataset):
    res = kpi.build_gop_kpi_dataset(PLANT, start_date=DAY2_TARGET, end_date=DAY2_TARGET, db_path=dataset)
    assert res["has_data"] is True
    assert res["summary"]["matched_days"] == 1
    assert list(res["daily_df"]["target_date"]) == [DAY2_TARGET]
    assert res["summary"]["excluded_yat_hours"] == 1

    # Ters verilen aralık düzeltilir
    res_rev = kpi.build_gop_kpi_dataset(PLANT, start_date=DAY2_TARGET, end_date=DAY1_TARGET, db_path=dataset)
    assert res_rev["summary"]["matched_days"] == 2

    res_none = kpi.build_gop_kpi_dataset(PLANT, start_date="2026-11-01", end_date="2026-11-05", db_path=dataset)
    assert res_none["has_data"] is False
    assert res_none["no_data_reason"] == "no_rows_in_range"
    assert res_none["message"] == kpi.EMPTY_MESSAGE


def test_all_hours_yat_excluded_is_reported(tmp_path, monkeypatch):
    db = tmp_path / "kpi_allyat.db"
    rows, osos = _make_rows(DAY1_RUN, DAY1_TARGET, base_pred=10.0, base_osos=9.0)
    _write_plant(db, PLANT, DAY1_RUN, rows)
    yat_ts = {pd.Timestamp(DAY1_TARGET) + pd.Timedelta(hours=h) for h in range(24)}
    _install_fake_actuals(monkeypatch, osos, yat_ts)

    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=db)
    assert res["has_data"] is False
    assert res["no_data_reason"] == "all_yat_excluded"

    res_all = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=False, db_path=db)
    assert res_all["has_data"] is True
    assert res_all["summary"]["matched_hours"] == 24


def test_no_osos_match_reports_honest_empty(tmp_path, monkeypatch):
    db = tmp_path / "kpi_noosos.db"
    rows, _ = _make_rows(DAY1_RUN, DAY1_TARGET, base_pred=10.0, base_osos=9.0)
    _write_plant(db, PLANT, DAY1_RUN, rows)
    _install_fake_actuals(monkeypatch, {})
    res = kpi.build_gop_kpi_dataset(PLANT, db_path=db)
    assert res["has_data"] is False
    assert res["no_data_reason"] == "no_osos_match"
    assert res["message"] == kpi.EMPTY_MESSAGE


def test_missing_wind_dir_and_temp_columns_are_graceful(tmp_path, monkeypatch):
    db = tmp_path / "kpi_nomet.db"
    rows, osos = _make_rows(DAY1_RUN, DAY1_TARGET, base_pred=10.0, base_osos=9.0)
    for r in rows:
        r["wind_direction_100m"] = None
        r["temp_c"] = None
        r["wind_speed_100m"] = 0.0
    _write_plant(db, PLANT, DAY1_RUN, rows)
    _install_fake_actuals(monkeypatch, osos)

    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=db)
    assert res["has_data"] is True
    assert res["summary"]["has_wind_dir"] is False
    assert res["summary"]["has_temp"] is False
    assert res["by_direction_df"].empty
    assert res["by_temp_bin_df"].empty
    assert res["dir_wind_matrix"]["Saat"].to_numpy().sum() == 0
    # Rüzgâr hızı 0.0 → 0–3 bandı (0 gerçek sakin rüzgâr)
    assert list(res["by_wind_bin_df"]["Hiz_Bandi"]) == ["0–3"]


def test_no_network_calls_during_kpi_build(dataset, monkeypatch):
    """KPI servisi snapshot + OSOS dışında hiçbir ağ kaynağına (requests/urllib) çıkmamalı."""
    import requests
    import urllib.request

    def _boom(*args, **kwargs):
        raise AssertionError("KPI servisi ağ isteği atmamalı!")

    monkeypatch.setattr(requests.Session, "request", _boom)
    monkeypatch.setattr(urllib.request, "urlopen", _boom)

    res = kpi.build_gop_kpi_dataset(PLANT, exclude_yat=True, db_path=dataset)
    assert res["has_data"] is True


def test_page_source_contracts():
    """UI sayfası: canlı Open-Meteo çağrısı yok, ham Lost kWh yok, dürüst boş mesaj ve gerekli başlıklar var."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    src = (root / "views_forecast" / "4_GOP_Tahmin_KPI.py").read_text(encoding="utf-8")
    svc = (root / "services" / "forecast_kpi_service.py").read_text(encoding="utf-8")

    assert "build_gop_kpi_dataset" in src
    assert "open_meteo" not in src.lower()
    assert "fetch_advanced_weather_forecast" not in src
    assert "fetch_saros_ges_forecast" not in src
    assert "Lost kWh" not in src and "Lost_MWh" not in src
    assert "Lost kWh" not in svc and "Lost_MWh" not in svc
    for label in (
        "GÖP Tahmini (Toplam)",
        "OSOS Gerçekleşen (Toplam)",
        "Tahmin Gerçekleşme Oranı",
        "Ağırlıklı MAPE (WMAPE)",
        "Günlük Ort. MAPE",
        "Ort. Saatlik Sapma (Bias / MAE)",
        "1 Gün Öncesi GÖP Tahmini (MWh)",
        "OSOS Gerçekleşen (MWh)",
        "Günlük Gerçekleşme Oranı (%)",
        "Günlük MAPE (%)",
        "YAT / Kısıntı saatlerini hariç tut",
        "Son 7 Gün",
        "Son 30 Gün",
        "Son 90 Gün",
        "Tümü",
        "Hibrit (RES + GES)",
    ):
        assert label in src or label in svc, f"Eksik etiket: {label}"
    assert "Henüz 09:30 GÖP (D+1) tahmini ile eşleşen OSOS verisi bulunmuyor" in svc

    # Servis varsayılan olarak yalnızca 09:30 okur
    assert 'SNAPSHOT_SLOT_D1: str = "09:30"' in svc
    assert "include_legacy_slots: bool = False" in svc


def test_navigation_permission_wiring():
    from navigation.route_targets import FORECAST_VIEW_MAP, resolve_view
    from utils import role_manager as rm

    page = "📊 GÖP Tahmin Performans & KPI"
    assert FORECAST_VIEW_MAP[page] == "views_forecast/4_GOP_Tahmin_KPI.py"
    assert resolve_view(FORECAST_VIEW_MAP, page) == "views_forecast/4_GOP_Tahmin_KPI.py"
    assert page in rm.ALL_MODULES["forecast"]["pages"]

    defaults = rm.get_default_permissions()
    for role, cfg in defaults.items():
        if role == "Sistem Yöneticisi":
            continue
        fc_pages = cfg.get("pages", {}).get("forecast", [])
        if "🎯 Tahmin vs. Gerçekleşen Doğrulama" in fc_pages:
            assert page in fc_pages, f"{role} için KPI sayfası yetkisi eksik"

    # Eski kayıtlı yetki sözlüğü doğrulama sayfası olan rollere KPI sayfasını ekler
    legacy = {
        "Operatör": {
            "modules": ["forecast"],
            "pages": {"forecast": ["🎯 Tahmin vs. Gerçekleşen Doğrulama"]},
        },
        "_user_overrides": {
            "kullanici1": {
                "modules": ["forecast"],
                "pages": {"forecast": ["🎯 Tahmin vs. Gerçekleşen Doğrulama"]},
            }
        },
    }
    out = rm._normalize_legacy_forecast_pages(legacy)
    assert page in out["Operatör"]["pages"]["forecast"]
    assert page in out["_user_overrides"]["kullanici1"]["pages"]["forecast"]

    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    sb = (root / "navigation" / "sidebar.py").read_text(encoding="utf-8")
    assert sb.count(page) >= 2
    filters = (root / "navigation" / "sidebar_data_and_filters.py").read_text(encoding="utf-8")
    assert f'"{page}"' in filters and '"GÖP Tahmin Performans & KPI"' in filters
