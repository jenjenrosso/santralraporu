"""
4 Saatlik Sabit Tahmin Anlık Görüntü (Snapshot) Servisi ve 24 Saat Sonrası Doğrulama Motoru
=========================================================================================
- Duvar saatine kilitli 6 sabit slot: 00:00, 04:00, 08:00, 12:00, 16:00, 20:00.
- Sunucu auto-restart alsa dahi sayaç kaymaz; bir sonraki sabit duvar saatini bekler
  ve aynı (run_date, run_slot) SQLite UNIQUE kısıtıyla mükerrer çekimi engeller.
- Her koşuda tüm santraller için Üretim Tahmini v2 (24 saatlik pencere: 0..24 sa) dondurulur.
- Kullanım:
    python -m services.forecast_snapshot_service --daemon   # Sürekli arka plan zamanlayıcı
    python -m services.forecast_snapshot_service --once     # Geçerli slotu kontrol et ve çık
"""
from __future__ import annotations

import argparse
import datetime
import json
import logging
import math
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from repositories.forecast_snapshot_repo import (
    has_snapshot_run,
    list_plant_snapshots,
    list_snapshot_runs,
    record_snapshot_run,
    save_plant_snapshot_rows,
)

logger = logging.getLogger("ForecastSnapshotService")

SNAPSHOT_SLOT_HOURS: Tuple[int, ...] = (0, 4, 8, 12, 16, 20)
LOCK_FILE = PROJECT_ROOT / "data" / "ortak" / ".forecast_snapshot.lock"
HEARTBEAT_FILE = PROJECT_ROOT / "data" / "ortak" / "forecast_snapshot_heartbeat.json"


def _write_heartbeat(next_slot_dt: datetime.datetime, extra: Optional[Dict[str, Any]] = None) -> None:
    payload = {
        "pid": os.getpid(),
        "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "next_slot": next_slot_dt.isoformat(timespec="minutes"),
    }
    if extra:
        payload.update(extra)
    try:
        HEARTBEAT_FILE.parent.mkdir(parents=True, exist_ok=True)
        HEARTBEAT_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def read_snapshot_heartbeat() -> Dict[str, Any]:
    if not HEARTBEAT_FILE.exists():
        return {}
    try:
        data = json.loads(HEARTBEAT_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def is_snapshot_daemon_alive(max_age_seconds: int = 180) -> bool:
    hb = read_snapshot_heartbeat()
    ts_raw = hb.get("updated_at")
    if not ts_raw:
        return False
    try:
        dt = datetime.datetime.fromisoformat(str(ts_raw))
        return (datetime.datetime.now() - dt).total_seconds() <= float(max_age_seconds)
    except Exception:
        return False


def get_latest_snapshot_slot(
    now: Optional[datetime.datetime] = None,
) -> Tuple[str, str, datetime.datetime]:
    """İçinde bulunduğumuz en son geçmiş 4 saatlik sabit slotu döndürür (run_date, 'HH:MM', slot_dt)."""
    now_dt = (now or datetime.datetime.now()).replace(second=0, microsecond=0)
    slot_hour = (now_dt.hour // 4) * 4
    slot_dt = now_dt.replace(hour=slot_hour, minute=0, second=0, microsecond=0)
    return slot_dt.strftime("%Y-%m-%d"), f"{slot_hour:02d}:00", slot_dt


def get_next_snapshot_slot(
    now: Optional[datetime.datetime] = None,
) -> Tuple[str, str, datetime.datetime]:
    """Bir sonraki 4 saatlik sabit slotu döndürür (run_date, 'HH:MM', slot_dt)."""
    _, _, cur_slot_dt = get_latest_snapshot_slot(now)
    next_dt = cur_slot_dt + datetime.timedelta(hours=4)
    return next_dt.strftime("%Y-%m-%d"), next_dt.strftime("%H:%M"), next_dt


def _resolve_plant_turbines(plant_id: str, mapping: dict, df_ratios: pd.DataFrame) -> List[str]:
    try:
        from config.plant_registry import get_turbines as _get_reg_turbines
        reg_ts = _get_reg_turbines(plant_id) or []
        reg_codes = [
            str(t.get("id") or t.get("designation") or t.get("name") or "").strip()
            for t in reg_ts
            if isinstance(t, dict) and (t.get("id") or t.get("designation") or t.get("name"))
        ]
        if reg_codes:
            return sorted(dict.fromkeys(reg_codes))
    except Exception:
        pass
    if df_ratios is not None and not df_ratios.empty and "Turbine" in df_ratios.columns:
        return sorted(df_ratios["Turbine"].unique().tolist())
    if mapping:
        wtg_only = [k for k in mapping.keys() if not str(k).strip().isdigit()]
        return sorted(wtg_only) if wtg_only else sorted(mapping.keys())
    return []


def compute_plant_24h_snapshot(
    plant_id: str,
    slot_dt: datetime.datetime,
    mapping_all: Optional[dict] = None,
    curves: Optional[dict] = None,
) -> List[Dict[str, Any]]:
    """
    Tek bir santral için `slot_dt` anından itibaren [0..24] saatlik (25 nokta: t+0 .. t+24)
    Üretim Tahmini v2 tahminlerini headless hesaplar.
    """
    from utils.config_manager import config as plant_cfg
    from loaders.metadata_loader import load_power_curve_master
    from services.forecast_service import (
        fetch_advanced_weather_forecast,
        apply_adaptive_bias_correction,
        compute_spatial_directional_ratios,
        get_active_major_downtime_constraints,
        compute_empirical_realization_profile,
        compute_icing_realization_matrix,
        apply_forecast_v2_realization,
    )

    lat, lon, center_turb_name, _ = plant_cfg.get_center_turbine_coordinates(plant_id)
    if lat is None or lon is None or not (math.isfinite(float(lat)) and math.isfinite(float(lon))):
        return []

    df_raw = fetch_advanced_weather_forecast(float(lat), float(lon), days=3)
    if df_raw is None or df_raw.empty:
        return []

    df_fc = apply_adaptive_bias_correction(plant_id, df_raw, df_scada=None)
    df_ratios = compute_spatial_directional_ratios(None, plant_id, center_turbine=center_turb_name)

    if mapping_all is None or curves is None:
        mapping_all, curves = load_power_curve_master()
    mapping = (mapping_all or {}).get(plant_id, {}) or {}
    turbines = _resolve_plant_turbines(plant_id, mapping, df_ratios)
    if not turbines:
        return []

    sector_bins = np.arange(0, 361, 22.5)
    sector_indices = np.digitize((df_fc["wind_direction_100m"] + 11.25) % 360, sector_bins) - 1
    sector_indices = np.clip(sector_indices, 0, 15)

    base_calibrated_wind = df_fc["calibrated_wind_speed"].to_numpy(dtype=float)
    turb_wind_dict: Dict[str, np.ndarray] = {}
    for t in turbines:
        if df_ratios is not None and not df_ratios.empty and t in df_ratios["Turbine"].values:
            sub_r = df_ratios[df_ratios["Turbine"] == t].sort_values("Sector_Idx")
            ratio_map = dict(zip(sub_r["Sector_Idx"], sub_r["Ratio"]))
            t_ratios = np.array([ratio_map.get(int(s_idx), 1.0) for s_idx in sector_indices], dtype=float)
        else:
            t_ratios = np.ones(len(df_fc), dtype=float)
        turb_wind_dict[t] = base_calibrated_wind * t_ratios

    major_constraints = get_active_major_downtime_constraints(plant_id)
    profile_df = compute_empirical_realization_profile(plant_id=plant_id, min_samples_per_bin=36)
    icing_matrix_df = compute_icing_realization_matrix(plant_id=plant_id, min_samples_per_cell=36)

    df_v2, _ = apply_forecast_v2_realization(
        df_fc=df_fc,
        turbines=turbines,
        turb_wind_dict=turb_wind_dict,
        mapping=mapping,
        curves=curves or {},
        major_constraints=major_constraints,
        profile_df=profile_df,
        min_apply_wind=0.0,
        icing_matrix_df=icing_matrix_df,
        use_icing_calibration=True,
    )

    slot_ts = pd.Timestamp(slot_dt).floor("h")
    end_ts = slot_ts + pd.Timedelta(hours=24)

    df_v2 = df_v2.copy()
    df_v2["time"] = pd.to_datetime(df_v2["time"], errors="coerce").dt.floor("h")
    df_v2["wind_speed_100m"] = pd.to_numeric(df_fc["wind_speed_100m"], errors="coerce").fillna(0.0).values
    df_win = df_v2[(df_v2["time"] >= slot_ts) & (df_v2["time"] <= end_ts)].dropna(subset=["time"])
    if df_win.empty:
        return []

    rows: List[Dict[str, Any]] = []
    for _, r in df_win.iterrows():
        t_ts = pd.Timestamp(r["time"])
        h_diff = int(round((t_ts - slot_ts).total_seconds() / 3600.0))
        rows.append(
            {
                "target_ts": t_ts.strftime("%Y-%m-%d %H:00:00"),
                "horizon_hours": h_diff,
                "pred_v2_mwh": float(r["V2_Realistic_MWh"]),
                "pred_v1_mwh": float(r["V1_Catalog_MWh"]),
                "wind_speed_100m": float(r["wind_speed_100m"]),
                "calibrated_wind_ms": float(r.get("calibrated_wind_speed", 0.0)),
                "icing_risk_pct": float(r.get("icing_risk_pct", 0.0)),
            }
        )
    return rows


def capture_all_plants_snapshot(
    slot_date: Optional[str] = None,
    slot_label: Optional[str] = None,
    slot_dt: Optional[datetime.datetime] = None,
    force: bool = False,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Belirtilen sabit 4 saatlik slot için (varsayılan: en son geçmiş slot) tüm santrallerin
    24 saatlik tahmin anlık görüntüsünü SQLite'a kaydeder.
    """
    if slot_date is None or slot_label is None or slot_dt is None:
        slot_date, slot_label, slot_dt = get_latest_snapshot_slot()

    if not force and has_snapshot_run(slot_date, slot_label, db_path=db_path):
        return {
            "skipped": True,
            "reason": "already_captured",
            "run_date": slot_date,
            "run_slot": slot_label,
        }

    try:
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        if LOCK_FILE.exists():
            age = time.time() - LOCK_FILE.stat().st_mtime
            if 0 <= age < 600:
                return {"skipped": True, "reason": "lock_active", "run_date": slot_date, "run_slot": slot_label}
        LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:
        pass

    try:
        from config.plant_registry import list_plants
        from loaders.metadata_loader import load_power_curve_master

        plants = [str(p.get("id")) for p in list_plants() if p.get("id") and p.get("id") != "Tümü"]
        mapping_all, curves = load_power_curve_master()
        run_ts_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        ok_plants = 0
        total_rows = 0
        errors: List[str] = []

        for pid in plants:
            try:
                rows = compute_plant_24h_snapshot(
                    plant_id=pid,
                    slot_dt=slot_dt,
                    mapping_all=mapping_all,
                    curves=curves,
                )
                if rows:
                    total_rows += save_plant_snapshot_rows(
                        run_date=slot_date,
                        run_slot=slot_label,
                        run_ts=run_ts_str,
                        plant_id=pid,
                        rows=rows,
                        db_path=db_path,
                    )
                    ok_plants += 1
            except Exception as ex_p:
                errors.append(f"{pid}: {ex_p}")
                logger.warning("Snapshot hatası (%s, slot=%s %s): %s", pid, slot_date, slot_label, ex_p)

        status = "OK" if ok_plants == len(plants) else ("PARTIAL" if ok_plants > 0 else "ERROR")
        record_snapshot_run(
            run_date=slot_date,
            run_slot=slot_label,
            run_ts=run_ts_str,
            status=status,
            plants_count=ok_plants,
            rows_count=total_rows,
            notes="; ".join(errors[:5]),
            db_path=db_path,
        )
        return {
            "skipped": False,
            "run_date": slot_date,
            "run_slot": slot_label,
            "status": status,
            "plants_count": ok_plants,
            "rows_count": total_rows,
            "errors": errors,
        }
    finally:
        try:
            if LOCK_FILE.exists():
                LOCK_FILE.unlink()
        except Exception:
            pass


def _load_actual_hourly_scada(plant_id: str, min_dt: pd.Timestamp, max_dt: pd.Timestamp) -> pd.DataFrame:
    """SCADA parquet'ten hedef aralık için gerçek saatlik üretimi (MWh) ve ortalama rüzgarı okur."""
    try:
        import pyarrow.parquet as pq
        from config.data_paths import oku_scada
        from loaders.column_resolver import resolve_scada_columns

        scada_path = str(oku_scada(plant_id))
        if not os.path.exists(scada_path):
            return pd.DataFrame()
        sf = pq.ParquetFile(scada_path)
        names = sf.schema.names
        schema = resolve_scada_columns(names, plant_id=plant_id)
        tc = schema.time_col or names[0]
        pc = schema.power_col
        wc = schema.wind_col
        if not pc:
            return pd.DataFrame()

        cols = [tc, pc]
        if wc and wc not in cols:
            cols.append(wc)
        if "Gap_Filled" in names and "Gap_Filled" not in cols:
            cols.append("Gap_Filled")

        filters = [(tc, ">=", min_dt - pd.Timedelta(hours=1)), (tc, "<=", max_dt + pd.Timedelta(hours=1))]
        df_sc = pq.read_table(scada_path, columns=cols, filters=filters).to_pandas()
        if df_sc is None or df_sc.empty:
            return pd.DataFrame()
        if "Gap_Filled" in df_sc.columns:
            df_sc = df_sc.loc[~df_sc["Gap_Filled"].fillna(False).astype(bool)]
        if df_sc.empty:
            return pd.DataFrame()

        df_sc = df_sc.copy()
        df_sc["Hourly_Time"] = pd.to_datetime(df_sc[tc], errors="coerce").dt.floor("h")
        # Brüt kıyas: negatif iç tüketim dilimleri 0'a kırpılır.
        df_sc[pc] = pd.to_numeric(df_sc[pc], errors="coerce").clip(lower=0.0)
        agg = {pc: "sum"}
        if wc and wc in df_sc.columns:
            df_sc[wc] = pd.to_numeric(df_sc[wc], errors="coerce")
            agg[wc] = "mean"

        df_h = df_sc.groupby("Hourly_Time", as_index=False).agg(agg)
        df_h["Actual_MWh"] = df_h[pc] * (10.0 / 60.0) / 1000.0
        df_h["Actual_Wind_ms"] = df_h[wc] if (wc and wc in df_h.columns) else np.nan
        return df_h[["Hourly_Time", "Actual_MWh", "Actual_Wind_ms"]]
    except Exception as ex:
        logger.debug("Snapshot doğrulama SCADA okunamadı (%s): %s", plant_id, ex)
        return pd.DataFrame()


def evaluate_6slot_snapshots(
    plant_id: str,
    days_back: int = 30,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Dondurulmuş 4 saatlik tahminleri (00, 04, 08, 12, 16, 20) gerçek SCADA üretimiyle
    iki eksende eşleştirir:
      1) `point_24h`: Tam 24 saat önce alınan tahmin (horizon_hours == 24) vs hedef saat üretimi
      2) `window_24h`: Her koşunun 1..24 saatlik toplam tahmini vs o 24 saatin gerçek üretimi
      3) `slot_scorecard`: 6 sabit saat diliminin ortalama doğruluk / MAE karnesi
    """
    df_snaps = list_plant_snapshots(plant_id=plant_id, days_back=days_back, db_path=db_path)
    df_runs = list_snapshot_runs(limit=90, db_path=db_path)
    empty_res = {
        "snapshots": df_snaps,
        "runs": df_runs,
        "point_24h": pd.DataFrame(),
        "window_24h": pd.DataFrame(),
        "slot_scorecard": pd.DataFrame(),
    }
    if df_snaps.empty:
        return empty_res

    df_snaps = df_snaps.copy()
    df_snaps["target_dt"] = pd.to_datetime(df_snaps["target_ts"], errors="coerce").dt.floor("h")
    min_dt = df_snaps["target_dt"].min()
    max_dt = df_snaps["target_dt"].max()
    if pd.isna(min_dt) or pd.isna(max_dt):
        return empty_res

    df_act = _load_actual_hourly_scada(plant_id, min_dt, max_dt)

    # 1) Tam 24 saat öncesi nokta doğrulaması (horizon_hours == 24)
    df_24 = df_snaps[df_snaps["horizon_hours"] == 24].copy()
    if not df_act.empty and not df_24.empty:
        df_24 = pd.merge(df_24, df_act, left_on="target_dt", right_on="Hourly_Time", how="left")
    else:
        df_24["Actual_MWh"] = np.nan
        df_24["Actual_Wind_ms"] = np.nan

    if not df_24.empty:
        df_24["Diff_MWh"] = df_24["pred_v2_mwh"] - df_24["Actual_MWh"]
        df_24["Abs_Err_MWh"] = df_24["Diff_MWh"].abs()
        df_24["Realization_Pct"] = np.where(
            df_24["pred_v2_mwh"] > 0.05,
            (df_24["Actual_MWh"] / df_24["pred_v2_mwh"]) * 100.0,
            np.nan,
        )

    # 2) 24 saatlik pencere doğrulaması (horizon 1..24 toplam MWh)
    df_w = df_snaps[(df_snaps["horizon_hours"] >= 1) & (df_snaps["horizon_hours"] <= 24)].copy()
    if not df_act.empty and not df_w.empty:
        df_w = pd.merge(df_w, df_act, left_on="target_dt", right_on="Hourly_Time", how="left")
    else:
        df_w["Actual_MWh"] = np.nan

    if not df_w.empty:
        # Tahmin yalnızca gerçekleşmesi gözlenen saatler üzerinden toplanır;
        # gerçekleşmemiş 12-23 saatlik dilim yapay hata üretmez.
        _dfw = df_w.copy()
        _dfw["_pred_m"] = _dfw["pred_v2_mwh"].where(_dfw["Actual_MWh"].notna(), 0.0)
        win_summary = (
            _dfw.groupby(["run_date", "run_slot", "run_ts"], as_index=False)
            .agg(
                Pred_24h_MWh=("_pred_m", "sum"),
                Actual_24h_MWh=("Actual_MWh", lambda s: float(s.sum()) if s.notna().sum() >= 12 else np.nan),
                Matched_Hours=("Actual_MWh", lambda s: int(s.notna().sum())),
            )
            .sort_values(["run_date", "run_slot"], ascending=[False, False])
        )
        win_summary["Diff_24h_MWh"] = win_summary["Pred_24h_MWh"] - win_summary["Actual_24h_MWh"]
        win_summary["Accuracy_24h_Pct"] = np.where(
            win_summary["Actual_24h_MWh"] > 0.1,
            np.maximum(0.0, 100.0 - (win_summary["Diff_24h_MWh"].abs() / win_summary["Actual_24h_MWh"] * 100.0)),
            np.nan,
        )
    else:
        win_summary = pd.DataFrame()

    # 3) 6 Slot Doğruluk Karnesi
    score_rows: List[Dict[str, Any]] = []
    for h in SNAPSHOT_SLOT_HOURS:
        sl = f"{h:02d}:00"
        sub_p = df_24[(df_24["run_slot"] == sl) & df_24["Actual_MWh"].notna()] if not df_24.empty else pd.DataFrame()
        sub_w = win_summary[(win_summary["run_slot"] == sl) & win_summary["Actual_24h_MWh"].notna()] if not win_summary.empty else pd.DataFrame()
        mae_pt = float(sub_p["Abs_Err_MWh"].mean()) if not sub_p.empty else np.nan
        real_pt = float(sub_p["Realization_Pct"].mean()) if not sub_p.empty and sub_p["Realization_Pct"].notna().any() else np.nan
        acc_w = float(sub_w["Accuracy_24h_Pct"].mean()) if not sub_w.empty and sub_w["Accuracy_24h_Pct"].notna().any() else np.nan
        score_rows.append(
            {
                "Koşu Saati": sl,
                "Kayıtlı Gün": int(df_snaps[df_snaps["run_slot"] == sl]["run_date"].nunique()),
                "24s Nokta Doğrulanan": int(len(sub_p)),
                "24s Nokta MAE (MWh)": mae_pt,
                "24s Nokta Gerçekleşme (%)": real_pt,
                "24s Toplam Doğruluk (%)": acc_w,
            }
        )

    return {
        "snapshots": df_snaps,
        "runs": df_runs,
        "point_24h": df_24.sort_values(["run_date", "run_slot"], ascending=[False, False]) if not df_24.empty else df_24,
        "window_24h": win_summary,
        "slot_scorecard": pd.DataFrame(score_rows),
    }


def run_snapshot_daemon() -> None:
    """
    Duvar saatine kilitli (00:00, 04:00, 08:00, 12:00, 16:00, 20:00) arka plan döngüsü.
    Auto-restart sonrası mevcut slot kaydedilmemişse hemen tamamlar ve sonraki sabit slota uyur.
    """
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            handlers=[
                logging.FileHandler(log_dir / "forecast_snapshots.log", encoding="utf-8"),
                logging.StreamHandler(sys.stdout),
            ],
        )

    logger.info("Forecast Snapshot Daemon başlatıldı (Slotlar: 00:00, 04:00, 08:00, 12:00, 16:00, 20:00).")
    last_attempt_slot: Optional[str] = None
    last_attempt_mono: float = 0.0

    while True:
        try:
            now_dt = datetime.datetime.now()
            cur_date, cur_slot, cur_slot_dt = get_latest_snapshot_slot(now_dt)
            _, _, next_slot_dt = get_next_snapshot_slot(now_dt)
            slot_key = f"{cur_date}_{cur_slot}"

            already_ok = has_snapshot_run(cur_date, cur_slot)
            cooldown_ok = (last_attempt_slot != slot_key) or ((time.monotonic() - last_attempt_mono) >= 600.0)

            if not already_ok and cooldown_ok:
                logger.info("Sabit slot yakalandı/telafi ediliyor: %s %s", cur_date, cur_slot)
                last_attempt_slot = slot_key
                last_attempt_mono = time.monotonic()
                res = capture_all_plants_snapshot(
                    slot_date=cur_date,
                    slot_label=cur_slot,
                    slot_dt=cur_slot_dt,
                    force=False,
                )
                logger.info("Slot sonucu: %s", res)

            _, _, next_slot_dt = get_next_snapshot_slot()
            _write_heartbeat(next_slot_dt, {"last_slot": f"{cur_date} {cur_slot}"})
            rem_sec = max(1.0, (next_slot_dt - datetime.datetime.now()).total_seconds())
            # En fazla 60 sn uyuyarak saat kaymasını (sleep drift) sıfırlar
            time.sleep(min(rem_sec, 60.0))
        except KeyboardInterrupt:
            logger.info("Forecast Snapshot Daemon kapatıldı.")
            break
        except Exception as exc:
            logger.exception("Snapshot daemon döngü hatası: %s", exc)
            time.sleep(60.0)


def main() -> None:
    parser = argparse.ArgumentParser(description="4 Saatlik Sabit Tahmin Snapshot Zamanlayıcısı")
    parser.add_argument("--daemon", action="store_true", help="Sürekli duvar saati döngüsünü çalıştır")
    parser.add_argument("--once", action="store_true", help="Geçerli 4 saatlik slotu tek sefer kontrol et ve çık")
    parser.add_argument("--force", action="store_true", help="Slot zaten kayıtlı olsa da yeniden çek")
    args = parser.parse_args()

    if args.daemon:
        run_snapshot_daemon()
    else:
        res = capture_all_plants_snapshot(force=bool(args.force))
        print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
