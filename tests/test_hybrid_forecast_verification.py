# -*- coding: utf-8 -*-
"""
Hibrit (RES + GES) Snapshot Arşivi, Düşük-RES Kısıntısız GES Kalibrasyonu ve
Enerji-Ağırlıklı Doğrulama Birim & Sözleşme Testleri.
(Tamamı tmp_path izole SQLite DB ve sentetik verilerle çalışır; canlı data/'ya dokunulmaz.)
"""
from __future__ import annotations

import datetime
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from repositories.forecast_snapshot_repo import (
    init_snapshot_db,
    list_plant_snapshots,
    list_solar_calibration_snapshots,
    save_plant_snapshot_rows,
)
from services.solar_forecast_service import (
    SAROS_GES_AC_LIMIT_MW,
    apply_solar_mos_correction,
    classify_unclipped_ges_hours,
    compute_solar_snapshot_mos_matrix,
)


def test_snapshot_db_migrates_legacy_table_and_persists_hybrid_columns(tmp_path: Path):
    """Eski şemalı forecast_snapshots.db bozulmadan ALTER TABLE ile hibrit kolonları kazanmalı."""
    db = tmp_path / "legacy_snaps.db"
    # Eski (GES kolonsuz) tablo oluştur ve 1 eski kayıt ekle
    with sqlite3.connect(str(db)) as conn:
        conn.execute(
            """
            CREATE TABLE snapshot_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_date TEXT NOT NULL, run_slot TEXT NOT NULL, run_ts TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'OK', plants_count INTEGER NOT NULL DEFAULT 0,
                rows_count INTEGER NOT NULL DEFAULT 0, notes TEXT DEFAULT '',
                UNIQUE(run_date, run_slot)
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE forecast_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_date TEXT NOT NULL, run_slot TEXT NOT NULL, run_ts TEXT NOT NULL,
                plant_id TEXT NOT NULL, target_ts TEXT NOT NULL, horizon_hours INTEGER NOT NULL,
                pred_v2_mwh REAL NOT NULL, pred_v1_mwh REAL NOT NULL,
                wind_speed_100m REAL, calibrated_wind_ms REAL, icing_risk_pct REAL DEFAULT 0.0,
                UNIQUE(run_date, run_slot, plant_id, target_ts)
            );
            """
        )
        conn.execute(
            """
            INSERT INTO forecast_snapshots
            (run_date, run_slot, run_ts, plant_id, target_ts, horizon_hours, pred_v2_mwh, pred_v1_mwh)
            VALUES (?, '00:00', '2026-12-10 00:01:00', '9 - Saros WPP', '2026-12-11 00:00:00', 24, 60.0, 62.0)
            """,
            (datetime.date.today().strftime("%Y-%m-%d"),),
        )
        conn.commit()

    init_snapshot_db(db_path=db)
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    save_plant_snapshot_rows(
        run_date=today_str,
        run_slot="08:00",
        run_ts=f"{today_str} 08:01:00",
        plant_id="9 - Saros WPP",
        rows=[
            {
                "target_ts": f"{today_str} 12:00:00",
                "horizon_hours": 4,
                "pred_v2_mwh": 35.0,
                "pred_v1_mwh": 38.0,
                "wind_speed_100m": 6.5,
                "calibrated_wind_ms": 6.4,
                "icing_risk_pct": 0.0,
                "pred_ges_pot_mwh": 58.0,
                "pred_ges_export_mwh": 58.0,
                "pred_ges_clipped_mwh": 0.0,
                "pred_hybrid_mwh": 93.0,
                "gti_wm2": 720.0,
                "cloud_pct": 15.0,
                "temp_c": 14.0,
                "ges_pr_used": 0.84,
                "model_source": "open_meteo_default",
            }
        ],
        db_path=db,
    )

    df_all = list_plant_snapshots("9 - Saros WPP", days_back=30, db_path=db)
    assert len(df_all) == 2
    assert "pred_ges_pot_mwh" in df_all.columns
    assert "model_source" in df_all.columns
    assert "wind_direction_100m" in df_all.columns  # FAZ A: idempotent ALTER TABLE ile eklendi
    assert df_all["wind_direction_100m"].isna().all()  # eski kayıtta boş kalır, bozulmaz

    df_sol = list_solar_calibration_snapshots("9 - Saros WPP", days_back=30, db_path=db)
    assert len(df_sol) == 1
    assert float(df_sol["pred_ges_pot_mwh"].iloc[0]) == 58.0
    assert float(df_sol["gti_wm2"].iloc[0]) == 720.0


def test_classify_unclipped_ges_hours_blocks_high_wind_and_yat():
    """RES önceliğiyle kırpılma riskli yüksek-RES saatleri ve YAT saatleri GES kalibrasyonundan dışlanmalı."""
    res = np.array([30.0, 105.0, 25.0, 20.0, 62.0])
    ges = np.array([50.0, 38.0, 15.0, 0.2, 42.0])
    tot = res + ges  # [80, 143, 40, 20.2, 104]
    pred = np.array([52.0, 65.0, 50.0, 50.0, 45.0])  # son saatte 62+45=107 < 130 & tot=104 < 115 -> temiz!
    yat = np.array([False, False, True, False, False])
    gti = np.array([650.0, 750.0, 600.0, 500.0, 550.0])

    out = classify_unclipped_ges_hours(res, ges, tot, pred, is_yat=yat, gti_wm2=gti)
    assert bool(out["is_unclipped_ges"][0]) is True
    assert bool(out["is_unclipped_ges"][1]) is False
    assert out["exclusion_reason"][1] == "RES Kırpılma Riski"
    assert bool(out["is_unclipped_ges"][2]) is False
    assert out["exclusion_reason"][2] == "Resmi YAT / Kısıntı"
    assert bool(out["is_unclipped_ges"][3]) is False
    assert bool(out["is_unclipped_ges"][4]) is True


def test_solar_snapshot_mos_cold_start_and_active_calibration():
    """<15 temiz saatte çarpan 1.0 kalmalı; >=15 temiz saatte yalnızca kısıntısız saatlerden öğrenmeli."""
    # 1) Cold-start (<15 saat)
    ts_small = pd.date_range("2026-11-01 12:00:00", periods=10, freq="D")
    df_small = pd.DataFrame(
        {
            "target_dt": ts_small,
            "cloud_pct": np.full(10, 45.0),
            "pred_ges_pot_mwh": np.full(10, 50.0),
            "actual_ges_mwh": np.full(10, 60.0),
            "is_unclipped_ges": np.ones(10, dtype=bool),
        }
    )
    mat_s, meta_s = compute_solar_snapshot_mos_matrix(df_small, min_samples_per_cell=15)
    assert meta_s["active_cells"] == 0
    assert (mat_s["factor"] == 1.0).all()

    # 2) 18 temiz saat (oran 1.12) + 20 RES-kırpılmalı saat (oran 0.25, is_unclipped_ges=False)
    ts_clean = pd.date_range("2026-10-01 12:00:00", periods=18, freq="D")
    ts_clip = pd.date_range("2026-10-20 12:00:00", periods=20, freq="D")
    df_mix = pd.DataFrame(
        {
            "target_dt": list(ts_clean) + list(ts_clip),
            "cloud_pct": [45.0] * 38,  # Parçalı (band=1), Öğle (period=1)
            "pred_ges_pot_mwh": [50.0] * 38,
            "actual_ges_mwh": [56.0] * 18 + [12.5] * 20,  # 56/50 = 1.12 vs kırpılmalı 0.25
            "is_unclipped_ges": [True] * 18 + [False] * 20,
        }
    )
    mat_m, meta_m = compute_solar_snapshot_mos_matrix(df_mix, min_samples_per_cell=15)
    assert meta_m["active_cells"] == 1
    assert meta_m["clean_hours"] == 18
    cell = mat_m[(mat_m["cloud_band"] == 1) & (mat_m["day_period"] == 1)].iloc[0]
    assert bool(cell["is_empirical"]) is True
    assert float(cell["factor"]) == pytest.approx(1.12, abs=1e-3)

    # Uygulama testi + AC tavan koruması
    df_fc = pd.DataFrame(
        {
            "Timestamp": [pd.Timestamp("2026-12-18 12:00:00"), pd.Timestamp("2026-12-18 13:00:00")],
            "cloud_pct": [45.0, 45.0],
            "ges_pot_mw": [50.0, 82.0],
            "ges_dm1_mw": [10.0, 17.0],
            "ges_ana_mw": [40.0, 65.0],
        }
    )
    adj = apply_solar_mos_correction(df_fc, mat_m)
    assert float(adj.loc[0, "ges_pot_mw"]) == pytest.approx(56.0, abs=0.05)
    assert float(adj.loc[1, "ges_pot_mw"]) <= SAROS_GES_AC_LIMIT_MW + 1e-6


def test_evaluate_6slot_snapshots_energy_weighted_and_hybrid_summary(tmp_path: Path, monkeypatch):
    """Enerji-ağırlıklı gerçekleşme küçük saatte patlamamalı ve hibrit karne temiz/kırpılmalı GES'i ayırmalı."""
    import services.forecast_snapshot_service as fss

    db = tmp_path / "eval_hyb.db"
    today = datetime.date.today()
    d0 = (today - datetime.timedelta(days=2)).strftime("%Y-%m-%d")
    d1 = (today - datetime.timedelta(days=1)).strftime("%Y-%m-%d")

    # 2 ayrı 24s hedef noktası: biri küçük tahmin (1->10 MWh), biri büyük (50->50 MWh) + 2 gündüz hibrit saat
    save_plant_snapshot_rows(
        run_date=d0,
        run_slot="08:00",
        run_ts=f"{d0} 08:01:00",
        plant_id="9 - Saros WPP",
        rows=[
            {
                "target_ts": f"{d1} 08:00:00",
                "horizon_hours": 24,
                "pred_v2_mwh": 1.0,
                "pred_v1_mwh": 1.0,
                "pred_ges_pot_mwh": 0.0,
                "pred_ges_export_mwh": 0.0,
                "pred_ges_clipped_mwh": 0.0,
                "pred_hybrid_mwh": 1.0,
            },
            {
                "target_ts": f"{d0} 12:00:00",
                "horizon_hours": 4,
                "pred_v2_mwh": 30.0,
                "pred_v1_mwh": 32.0,
                "pred_ges_pot_mwh": 50.0,
                "pred_ges_export_mwh": 50.0,
                "pred_ges_clipped_mwh": 0.0,
                "pred_hybrid_mwh": 80.0,
                "gti_wm2": 650.0,
                "cloud_pct": 15.0,
                "temp_c": 16.0,
            },
            {
                "target_ts": f"{d0} 13:00:00",
                "horizon_hours": 5,
                "pred_v2_mwh": 120.0,
                "pred_v1_mwh": 122.0,
                "pred_ges_pot_mwh": 60.0,
                "pred_ges_export_mwh": 23.5,
                "pred_ges_clipped_mwh": 36.5,
                "pred_hybrid_mwh": 143.5,
                "gti_wm2": 750.0,
                "cloud_pct": 10.0,
                "temp_c": 17.0,
            },
        ],
        db_path=db,
    )
    save_plant_snapshot_rows(
        run_date=d1,
        run_slot="08:00",
        run_ts=f"{d1} 08:01:00",
        plant_id="9 - Saros WPP",
        rows=[
            {
                "target_ts": f"{today.strftime('%Y-%m-%d')} 08:00:00",
                "horizon_hours": 24,
                "pred_v2_mwh": 50.0,
                "pred_v1_mwh": 50.0,
            }
        ],
        db_path=db,
    )

    df_scada_fake = pd.DataFrame(
        {
            "Hourly_Time": [
                pd.Timestamp(f"{d1} 08:00:00"),
                pd.Timestamp(f"{today.strftime('%Y-%m-%d')} 08:00:00"),
                pd.Timestamp(f"{d0} 12:00:00"),
                pd.Timestamp(f"{d0} 13:00:00"),
            ],
            "Actual_MWh": [10.0, 50.0, 30.0, 120.0],
            "Actual_Wind_ms": [3.0, 8.0, 6.0, 13.0],
        }
    )
    df_epias_fake = pd.DataFrame(
        {
            "Hourly_Time": [
                pd.Timestamp(f"{d0} 12:00:00"),
                pd.Timestamp(f"{d0} 13:00:00"),
            ],
            "EPIAS_Wind_MWh": [30.0, 120.0],
            "EPIAS_Solar_MWh": [45.0, 23.5],  # 12:00 temiz (45/50=90%), 13:00 RES-kırpılmalı (dışlanmalı!)
            "EPIAS_Total_MWh": [75.0, 143.5],
        }
    )

    monkeypatch.setattr(fss, "_load_actual_hourly_scada", lambda *a, **k: df_scada_fake)
    monkeypatch.setattr(fss, "_load_actual_hourly_epias", lambda *a, **k: (df_epias_fake, today))
    monkeypatch.setattr("loaders.metadata_loader.load_curtailment_intervals", lambda _p: [])

    res = fss.evaluate_6slot_snapshots("9 - Saros WPP", days_back=10, db_path=db)
    slot08 = res["slot_scorecard"][res["slot_scorecard"]["Koşu Saati"] == "08:00"].iloc[0]
    # Enerji-ağırlıklı: (10 + 50) / (1 + 50) * 100 = 117.65% (aritmetik 550% DEĞİL!)
    assert float(slot08["24s Nokta Gerçekleşme (%)"]) == pytest.approx(60.0 / 51.0 * 100.0, abs=0.2)

    hs = res["hybrid_summary"]
    assert hs["has_hybrid_snapshots"] is True
    assert hs["clean_ges_hours"] == 1
    assert hs["clipped_ges_hours"] == 1
    assert hs["ges_realization_unclipped_pct"] == pytest.approx(90.0, abs=0.2)
    assert hs["ges_mae_unclipped_mwh"] == pytest.approx(5.0, abs=0.1)


def test_ui_wiring_for_hybrid_verification_and_saros_default_tab():
    """Arşiv sayfası Saros hibrit sekmesini bağlamalı ve 1_Turbin_Mikro_Uretim_Tahmini v2 motorunu koruyarak Saros'ta hibriti öne almalı."""
    root = Path(__file__).resolve().parents[1]
    val_src = (root / "views_forecast" / "3_Tahmin_ve_Gerceklesen_Dogrulama.py").read_text(encoding="utf-8")
    assert "render_hybrid_verification_tab" in val_src
    assert "Hibrit (RES + GES) Doğrulama" in val_src

    fc_src = (root / "views_forecast" / "1_Turbin_Mikro_Uretim_Tahmini.py").read_text(encoding="utf-8")
    assert "apply_forecast_v2_realization" in fc_src
    assert "🔬 RES v2 Duruş & Buzlanma Profili" in fc_src
    assert "RES Üretim Tahmini (v2)" in fc_src
