"""
Günlük 09:30 Sabit Tahmin Anlık Görüntü (Snapshot) Servisi ve D+1 GÖP Doğrulama Motoru
=========================================================================================
- Günde 1 kez, İstanbul saati 09:30'da tek sabit slot: "09:30".
- 09:30 koşusu ERTESİ GÜN (D+1) 00:00:00–23:00:00 arası tam 24 saatlik GÖP tahminini
  (RES v2 + Saros Hibrit GES + rüzgâr hızı + rüzgâr yönü + sıcaklık) dondurur.
- Yazılan satırlar DEĞİŞMEZDİR (INSERT OR IGNORE); günün 09:30 kaydı OK ise bir daha
  Open-Meteo'ya çıkılmaz (24 saat kota kilidi).
- Eski 00:00..20:00 arşiv satırları silinmez, doğrulamada bozulmadan hesaplanır.
- Kullanım:
    python -m services.forecast_snapshot_service --daemon   # Sürekli arka plan zamanlayıcı
    python -m services.forecast_snapshot_service --once     # Bugünün 09:30 slotunu kontrol et ve çık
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
    count_plant_snapshot_rows,
    get_snapshot_run,
    has_snapshot_run,
    list_plant_snapshots,
    list_snapshot_runs,
    record_snapshot_run,
    save_plant_snapshot_rows,
)

logger = logging.getLogger("ForecastSnapshotService")

# Günlük tek slot (İstanbul saati 09:30) — D+1 00:00..23:00 GÖP penceresi
SNAPSHOT_SLOT_HOUR: int = 9
SNAPSHOT_SLOT_MINUTE: int = 30
SNAPSHOT_SLOT_LABEL: str = "09:30"
# Arşivdeki eski 6 slot (00..20) doğrulama karnesinde bozulmadan gösterilmeye devam eder
SNAPSHOT_SLOT_HOURS: Tuple[int, ...] = (0, 4, 8, 12, 16, 20)
SNAPSHOT_SLOT_LABELS: Tuple[str, ...] = (SNAPSHOT_SLOT_LABEL,) + tuple(f"{h:02d}:00" for h in SNAPSHOT_SLOT_HOURS)
LOCK_FILE = PROJECT_ROOT / "data" / "ortak" / ".forecast_snapshot.lock"
HEARTBEAT_FILE = PROJECT_ROOT / "data" / "ortak" / "forecast_snapshot_heartbeat.json"
SNAPSHOT_RETRY_STATE_FILE = PROJECT_ROOT / "data" / "ortak" / "forecast_snapshot_retry_state.json"
# Günlük slot başına ilk çekim + en fazla 3 PARTIAL/ERROR telafi denemesi.
# Telafi aralıkları: 10 dk -> 30 dk -> 60 dk; 3 telafiden sonra bir sonraki slota kadar durur.
SNAPSHOT_MAX_RETRIES_PER_DAY: int = 3
SNAPSHOT_RETRY_BACKOFF_MINUTES: Tuple[int, ...] = (10, 30, 60)
_SNAPSHOT_MIN_COMPLETE_ROWS: int = 24


def _snapshot_retry_state_path(db_path: Optional[Path] = None) -> Path:
    """Retry sayaç dosyası: DB yolu verilmişse (test/izole) onun yanında, yoksa canlı ortak dizinde."""
    if db_path is not None:
        p = Path(db_path)
        return p.with_name(f"{p.stem}_snapshot_retry_state.json")
    return SNAPSHOT_RETRY_STATE_FILE


def _snapshot_lock_path(db_path: Optional[Path] = None) -> Path:
    """Kilit dosyası: izole DB yolu verilmişse yanında, canlıda ortak dizindeki sabit kilit."""
    if db_path is not None:
        p = Path(db_path)
        return p.with_name(f".{p.stem}.forecast_snapshot.lock")
    return LOCK_FILE


def _load_snapshot_retry_state(db_path: Optional[Path] = None) -> Dict[str, Any]:
    try:
        p = _snapshot_retry_state_path(db_path)
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.debug("Snapshot retry durumu okunamadı: %s", exc)
    return {}


def _save_snapshot_retry_state(state: Dict[str, Any], db_path: Optional[Path] = None) -> None:
    try:
        p = _snapshot_retry_state_path(db_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)
    except Exception as exc:
        logger.debug("Snapshot retry durumu yazılamadı: %s", exc)


def _prune_snapshot_retry_state(state: Dict[str, Any], now_ts: float) -> Dict[str, Any]:
    cutoff = float(now_ts) - 7.0 * 86400.0
    out: Dict[str, Any] = {}
    for k, v in state.items():
        if not isinstance(v, dict):
            continue
        try:
            last = v.get("last_attempt_ts")
            if last is not None and float(last) < cutoff:
                continue
        except Exception:
            pass
        out[k] = v
    return out


def get_snapshot_capture_gate(
    run_date: str,
    run_slot: str,
    db_path: Optional[Path] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Günlük slot için çekim/telafi kapısı: backoff (10→30→60 dk) ve günlük retry limiti."""
    now_v = float(now_ts) if now_ts is not None else time.time()
    state = _prune_snapshot_retry_state(_load_snapshot_retry_state(db_path), now_v)
    key = f"{str(run_date)}|{str(run_slot)}"
    entry = state.get(key) or {}
    attempts = int(entry.get("attempts", 0) or 0)
    last_ts = entry.get("last_attempt_ts")
    next_allowed = None
    if attempts > 0 and last_ts is not None:
        idx = min(max(attempts - 1, 0), len(SNAPSHOT_RETRY_BACKOFF_MINUTES) - 1)
        backoff_sec = float(SNAPSHOT_RETRY_BACKOFF_MINUTES[idx] * 60)
        next_allowed = float(last_ts) + backoff_sec
    if attempts > SNAPSHOT_MAX_RETRIES_PER_DAY:
        return {
            "allowed": False,
            "reason": "retry_limit",
            "attempts": attempts,
            "max_retries": SNAPSHOT_MAX_RETRIES_PER_DAY,
            "retry_after_sec": 0.0,
            "last_attempt_ts": last_ts,
        }
    if next_allowed is not None and now_v < next_allowed:
        return {
            "allowed": False,
            "reason": "retry_backoff",
            "attempts": attempts,
            "max_retries": SNAPSHOT_MAX_RETRIES_PER_DAY,
            "retry_after_sec": round(max(0.0, next_allowed - now_v), 1),
            "last_attempt_ts": last_ts,
        }
    return {
        "allowed": True,
        "reason": None,
        "attempts": attempts,
        "max_retries": SNAPSHOT_MAX_RETRIES_PER_DAY,
        "retry_after_sec": 0.0,
        "last_attempt_ts": last_ts,
    }


def _mark_snapshot_attempt_start(
    run_date: str,
    run_slot: str,
    db_path: Optional[Path] = None,
    now_ts: Optional[float] = None,
) -> int:
    now_v = float(now_ts) if now_ts is not None else time.time()
    state = _prune_snapshot_retry_state(_load_snapshot_retry_state(db_path), now_v)
    key = f"{str(run_date)}|{str(run_slot)}"
    entry = dict(state.get(key) or {})
    attempts = int(entry.get("attempts", 0) or 0) + 1
    entry.update({"attempts": attempts, "last_attempt_ts": now_v, "status": "RUNNING"})
    state[key] = entry
    _save_snapshot_retry_state(state, db_path)
    return attempts


def _mark_snapshot_attempt_result(
    run_date: str,
    run_slot: str,
    status: str,
    db_path: Optional[Path] = None,
    failed_plants: Optional[List[str]] = None,
) -> None:
    state = _load_snapshot_retry_state(db_path)
    key = f"{str(run_date)}|{str(run_slot)}"
    if str(status) == "OK":
        state.pop(key, None)
    else:
        entry = dict(state.get(key) or {})
        entry["status"] = str(status)
        if failed_plants is not None:
            entry["failed_plants"] = [str(p) for p in failed_plants[:20]]
        state[key] = entry
    _save_snapshot_retry_state(state, db_path)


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


def _today_snapshot_slot_dt(now: Optional[datetime.datetime] = None) -> datetime.datetime:
    """Verilen anın günündeki 09:30 slot zamanını döner."""
    now_dt = now or datetime.datetime.now()
    return now_dt.replace(
        hour=SNAPSHOT_SLOT_HOUR,
        minute=SNAPSHOT_SLOT_MINUTE,
        second=0,
        microsecond=0,
    )


def get_latest_snapshot_slot(
    now: Optional[datetime.datetime] = None,
) -> Tuple[str, str, datetime.datetime]:
    """İçinde bulunduğumuz en son 09:30 slotunu döndürür (run_date, '09:30', slot_dt).

    now >= bugün 09:30 → (bugün, '09:30', bugün 09:30)
    now <  bugün 09:30 → (dün,  '09:30', dün  09:30)
    """
    now_dt = now or datetime.datetime.now()
    today_slot = _today_snapshot_slot_dt(now_dt)
    if now_dt >= today_slot:
        slot_dt = today_slot
    else:
        slot_dt = today_slot - datetime.timedelta(days=1)
    return slot_dt.strftime("%Y-%m-%d"), SNAPSHOT_SLOT_LABEL, slot_dt


def get_next_snapshot_slot(
    now: Optional[datetime.datetime] = None,
) -> Tuple[str, str, datetime.datetime]:
    """Bir sonraki 09:30 slotunu döndürür (run_date, '09:30', slot_dt).

    now <  bugün 09:30 → (bugün, '09:30', bugün 09:30)
    aksi halde          → (yarın, '09:30', yarın 09:30)
    """
    now_dt = now or datetime.datetime.now()
    today_slot = _today_snapshot_slot_dt(now_dt)
    if now_dt < today_slot:
        next_dt = today_slot
    else:
        next_dt = today_slot + datetime.timedelta(days=1)
    return next_dt.strftime("%Y-%m-%d"), SNAPSHOT_SLOT_LABEL, next_dt


def _resolve_plant_turbines(plant_id: str, mapping: dict, df_ratios: pd.DataFrame) -> List[str]:
    try:
        from config.plant_registry import get_turbines as _get_reg_turbines
        from loaders.metadata_loader import canonical_turbine_code, load_turbine_metadata
        p_meta = (load_turbine_metadata() or {}).get(plant_id, {}) or {}
        reg_ts = _get_reg_turbines(plant_id) or []
        reg_codes = [
            canonical_turbine_code(p_meta, str(t.get("id") or t.get("designation") or t.get("name") or "").strip())
            for t in reg_ts
            if isinstance(t, dict) and (t.get("id") or t.get("designation") or t.get("name"))
        ]
        reg_codes = [c for c in reg_codes if c]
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
    force_refresh: bool = True,
) -> List[Dict[str, Any]]:
    """
    Tek bir santral için `slot_dt` gününden sonraki GÖP günü (D+1 00:00..23:00, tam 24 saat)
    Üretim Tahmini v2 + rüzgâr yönü + sıcaklık (+ Saros'ta hibrit GES) tahminlerini headless hesaplar.

    09:30 slotu için horizon 15..38 saat aralığındadır (D+1 00:00 → 15s, D+1 23:00 → 38s).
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

    # Tek çağrı: 7 günlük önbellek D+1 GÖP tahminini de 7 günlük UI disk önbelleğini de tazeler.
    # PARTIAL/ERROR telafilerinde force_refresh=False ile yalnızca TAZE disk önbelleğinden beslenir;
    # bayat disk önbelleği (ör. 429 sonrası günlerce eski dosya) asla yeni günün OK tahmini olarak kaydedilmez.
    try:
        df_raw = fetch_advanced_weather_forecast(
            float(lat),
            float(lon),
            days=7,
            force_refresh=bool(force_refresh),
            allow_stale_fallback=False,
        )
    except TypeError:
        try:
            df_raw = fetch_advanced_weather_forecast(
                float(lat), float(lon), days=7, force_refresh=bool(force_refresh)
            )
        except TypeError:
            # Geriye dönük uyumluluk (force_refresh parametresi olmayan test/çağrı sarmalayıcıları)
            df_raw = fetch_advanced_weather_forecast(float(lat), float(lon), days=7)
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
    # D+1 tam GÖP günü: ertesi gün 00:00:00 – 23:00:00 (24 saat)
    target_day = pd.Timestamp(slot_dt).normalize() + pd.Timedelta(days=1)
    win_start = target_day
    win_end = target_day + pd.Timedelta(hours=23)

    df_v2 = df_v2.copy()
    df_v2["time"] = pd.to_datetime(df_v2["time"], errors="coerce").dt.floor("h")
    if len(df_fc) == len(df_v2):
        df_v2["wind_speed_100m"] = pd.to_numeric(df_fc["wind_speed_100m"], errors="coerce").fillna(0.0).values
        if "wind_direction_100m" in df_fc.columns:
            df_v2["wind_direction_100m"] = pd.to_numeric(df_fc["wind_direction_100m"], errors="coerce").values
        else:
            df_v2["wind_direction_100m"] = np.nan
        if "temperature_2m" in df_fc.columns:
            df_v2["temp_c"] = pd.to_numeric(df_fc["temperature_2m"], errors="coerce").values
        elif "temp_c" in df_fc.columns:
            df_v2["temp_c"] = pd.to_numeric(df_fc["temp_c"], errors="coerce").values
        else:
            df_v2["temp_c"] = np.nan
    else:
        df_v2["wind_speed_100m"] = pd.to_numeric(df_fc["wind_speed_100m"], errors="coerce").fillna(0.0).values
        if "wind_direction_100m" not in df_v2.columns:
            df_v2["wind_direction_100m"] = np.nan
        if "temp_c" not in df_v2.columns:
            df_v2["temp_c"] = np.nan
    df_win = df_v2[(df_v2["time"] >= win_start) & (df_v2["time"] <= win_end)].dropna(subset=["time"]).copy()
    if df_win.empty:
        return []

    # Saros gibi hibrit santrallerde RES (v2) ile birlikte GES (Saf + Verilebilir + Kırpılan)
    # ve Hibrit Toplam tahminini de aynı D+1 00:00..23:00 penceresinde dondur (diğer 9 santrale 0 ek yük).
    ges_by_ts: Dict[pd.Timestamp, Dict[str, Any]] = {}
    ges_pr_used: Optional[float] = None
    try:
        from services.solar_forecast_service import (
            DEFAULT_TILT_DEG,
            SAROS_HYBRID_LICENSE_MW,
            apply_hybrid_res_priority_dispatch,
            fetch_saros_ges_forecast,
            is_saros_plant,
        )

        if is_saros_plant(plant_id):
            try:
                df_ges, cal_ges = fetch_saros_ges_forecast(
                    days=7,
                    tilt_deg=DEFAULT_TILT_DEG,
                    apply_snapshot_mos=True,
                    force_refresh=bool(force_refresh),
                    allow_stale_fallback=False,
                )
            except TypeError:
                try:
                    df_ges, cal_ges = fetch_saros_ges_forecast(
                        days=7, tilt_deg=DEFAULT_TILT_DEG, apply_snapshot_mos=True, force_refresh=bool(force_refresh)
                    )
                except TypeError:
                    df_ges, cal_ges = fetch_saros_ges_forecast(days=7, tilt_deg=DEFAULT_TILT_DEG, apply_snapshot_mos=True)
            ges_pr_used = float(cal_ges.get("pr")) if isinstance(cal_ges, dict) and cal_ges.get("pr") is not None else None
            if df_ges is not None and not df_ges.empty:
                dg = df_ges.copy()
                dg["Timestamp"] = pd.to_datetime(dg["Timestamp"], errors="coerce")
                if isinstance(dg["Timestamp"].dtype, pd.DatetimeTZDtype):
                    dg["Timestamp"] = dg["Timestamp"].dt.tz_localize(None)
                dg["Timestamp"] = dg["Timestamp"].dt.floor("h")
                dg = dg.drop_duplicates(subset=["Timestamp"], keep="last").set_index("Timestamp")

                matched_pot = np.array(
                    [float(dg.loc[t, "ges_pot_mw"]) if t in dg.index else np.nan for t in df_win["time"]],
                    dtype=float,
                )
                valid_pot = np.where(np.isfinite(matched_pot), matched_pot, 0.0)
                disp = apply_hybrid_res_priority_dispatch(
                    res_mw=df_win["V2_Realistic_MWh"].to_numpy(dtype=float),
                    ges_pot_mw=valid_pot,
                    license_limit_mw=SAROS_HYBRID_LICENSE_MW,
                )
                for i_row, t_key in enumerate(df_win["time"].tolist()):
                    if t_key in dg.index:
                        r_g = dg.loc[t_key]
                        ges_by_ts[pd.Timestamp(t_key)] = {
                            "pred_ges_pot_mwh": float(disp["ges_pot_mw"][i_row]),
                            "pred_ges_export_mwh": float(disp["ges_export_mw"][i_row]),
                            "pred_ges_clipped_mwh": float(disp["ges_clipped_mw"][i_row]),
                            "pred_hybrid_mwh": float(disp["hybrid_total_mw"][i_row]),
                            "gti_wm2": float(r_g.get("gti_wm2", 0.0)),
                            "cloud_pct": float(r_g.get("cloud_pct", 0.0)),
                            "temp_c": float(r_g.get("temp_c", 20.0)),
                            "ges_pr_used": ges_pr_used,
                        }
    except Exception as ex_ges:
        logger.debug("Snapshot hibrit GES adımı atlandı (%s): %s", plant_id, ex_ges)

    rows: List[Dict[str, Any]] = []
    for _, r in df_win.iterrows():
        t_ts = pd.Timestamp(r["time"])
        h_diff = int(round((t_ts - slot_ts).total_seconds() / 3600.0))
        wd_val = r.get("wind_direction_100m", np.nan)
        temp_val = r.get("temp_c", np.nan)
        rec: Dict[str, Any] = {
            "target_ts": t_ts.strftime("%Y-%m-%d %H:00:00"),
            "horizon_hours": h_diff,
            "pred_v2_mwh": float(r["V2_Realistic_MWh"]),
            "pred_v1_mwh": float(r["V1_Catalog_MWh"]),
            "wind_speed_100m": float(r["wind_speed_100m"]),
            "wind_direction_100m": float(wd_val) if pd.notna(wd_val) else None,
            "calibrated_wind_ms": float(r.get("calibrated_wind_speed", 0.0)),
            "icing_risk_pct": float(r.get("icing_risk_pct", 0.0)),
            "temp_c": float(temp_val) if pd.notna(temp_val) else None,
            "model_source": "open_meteo_default",
        }
        g_info = ges_by_ts.get(t_ts)
        if g_info:
            g_extra = dict(g_info)
            g_temp = g_extra.pop("temp_c", None)
            rec.update(g_extra)
            # GES satırı temp_c'yi yalnızca RES sıcaklığı boşsa doldurur
            if (rec.get("temp_c") is None) and g_temp is not None and pd.notna(g_temp):
                rec["temp_c"] = float(g_temp)
        rows.append(rec)
    return rows


def capture_all_plants_snapshot(
    slot_date: Optional[str] = None,
    slot_label: Optional[str] = None,
    slot_dt: Optional[datetime.datetime] = None,
    force: bool = False,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Belirtilen 09:30 slotu (varsayılan: en son 09:30) için tüm santrallerin D+1 GÖP
    tahmin anlık görüntüsünü SQLite'a kaydeder.

    `force` geriye dönük uyumluluk için korunur; ancak INSERT OR IGNORE kilidi nedeniyle
    mevcut tahmin satırlarının üzerine asla yazılmaz. Slot zaten OK ise Open-Meteo'ya
    hiç istek atılmadan `skipped=True, reason="already_captured"` döner.
    PARTIAL/ERROR telafisi:
    - İlgili `(run_date, run_slot, plant_id)` için 24 satırı zaten yazılmış santraller
      atlanır; yalnızca eksik santraller hesaplanır.
    - İlk çekim canlı tazeler (`force_refresh=True`); telafi denemeleri taze disk
      önbelleğini kullanır (`force_refresh=False`).
    - Günlük en fazla 3 telafi denemesi (10→30→60 dk backoff) yapılır; limit dolunca
      bir sonraki slota kadar `skipped=True, reason="retry_limit"` döner.
    """
    if slot_date is None or slot_label is None or slot_dt is None:
        slot_date, slot_label, slot_dt = get_latest_snapshot_slot()

    # OK olan slot için (force dahil) tekrar dış istek atılmaz — 24 saat kota kilidi
    if has_snapshot_run(slot_date, slot_label, db_path=db_path):
        return {
            "skipped": True,
            "reason": "already_captured",
            "run_date": slot_date,
            "run_slot": slot_label,
        }

    gate = get_snapshot_capture_gate(slot_date, slot_label, db_path=db_path)
    if not gate.get("allowed"):
        return {
            "skipped": True,
            "reason": gate.get("reason"),
            "run_date": slot_date,
            "run_slot": slot_label,
            "attempts": int(gate.get("attempts") or 0),
            "retry_after_sec": float(gate.get("retry_after_sec") or 0.0),
        }

    _lock_path = _snapshot_lock_path(db_path)
    try:
        _lock_path.parent.mkdir(parents=True, exist_ok=True)
        if _lock_path.exists():
            age = time.time() - _lock_path.stat().st_mtime
            if 0 <= age < 600:
                return {"skipped": True, "reason": "lock_active", "run_date": slot_date, "run_slot": slot_label}
        _lock_path.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:
        pass

    try:
        from config.plant_registry import list_plants
        from loaders.metadata_loader import load_power_curve_master

        plants = [str(p.get("id")) for p in list_plants() if p.get("id") and p.get("id") != "Tümü"]
        mapping_all, curves = load_power_curve_master()
        run_ts_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        prev_run = get_snapshot_run(slot_date, slot_label, db_path=db_path)
        is_retry = str((prev_run or {}).get("status") or "").upper() in ("PARTIAL", "ERROR", "RUNNING")
        existing_counts: Dict[str, int] = {}
        for pid in plants:
            try:
                existing_counts[pid] = count_plant_snapshot_rows(slot_date, slot_label, pid, db_path=db_path)
            except Exception:
                existing_counts[pid] = 0
        if (not is_retry) and any(c > 0 for c in existing_counts.values()):
            is_retry = True
        # İlk çekim 7 günlük disk önbelleğini tazeler; telafiler taze diskten (force_refresh=False) beslenir
        use_force_refresh = not is_retry
        attempts = _mark_snapshot_attempt_start(slot_date, slot_label, db_path=db_path)

        ok_plants = 0
        skipped_existing_plants: List[str] = []
        failed_plants: List[str] = []
        total_rows = 0
        errors: List[str] = []

        for pid in plants:
            if int(existing_counts.get(pid, 0) or 0) >= _SNAPSHOT_MIN_COMPLETE_ROWS:
                skipped_existing_plants.append(pid)
                continue
            try:
                try:
                    rows = compute_plant_24h_snapshot(
                        plant_id=pid,
                        slot_dt=slot_dt,
                        mapping_all=mapping_all,
                        curves=curves,
                        force_refresh=use_force_refresh,
                    )
                except TypeError:
                    # Geriye dönük uyumluluk: force_refresh parametresi olmayan test/çağrı sarmalayıcıları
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
                else:
                    failed_plants.append(pid)
                    errors.append(f"{pid}: boş snapshot")
            except Exception as ex_p:
                failed_plants.append(pid)
                errors.append(f"{pid}: {ex_p}")
                logger.warning("Snapshot hatası (%s, slot=%s %s): %s", pid, slot_date, slot_label, ex_p)

        completed_plants = len(skipped_existing_plants) + ok_plants
        status = "OK" if completed_plants == len(plants) else ("PARTIAL" if completed_plants > 0 else "ERROR")
        record_snapshot_run(
            run_date=slot_date,
            run_slot=slot_label,
            run_ts=run_ts_str,
            status=status,
            plants_count=completed_plants,
            rows_count=total_rows,
            notes="; ".join(errors[:5]),
            db_path=db_path,
        )
        _mark_snapshot_attempt_result(
            slot_date, slot_label, status, db_path=db_path, failed_plants=failed_plants
        )
        return {
            "skipped": False,
            "run_date": slot_date,
            "run_slot": slot_label,
            "status": status,
            "plants_count": completed_plants,
            "rows_count": total_rows,
            "errors": errors,
            "skipped_existing_plants": len(skipped_existing_plants),
            "attempts": attempts,
            "force_refresh_used": bool(use_force_refresh),
        }
    finally:
        try:
            if _lock_path.exists():
                _lock_path.unlink()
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


def _load_actual_hourly_epias(
    plant_id: str,
    min_dt: pd.Timestamp,
    max_dt: pd.Timestamp,
) -> Tuple[pd.DataFrame, Optional[datetime.date]]:
    """Merkezi EPİAŞ parquet'inden hedef aralık için saatlik Toplam, Rüzgâr ve Güneş üretimini okur."""
    empty_cols = ["Hourly_Time", "EPIAS_Total_MWh", "EPIAS_Wind_MWh", "EPIAS_Solar_MWh"]
    try:
        from config.data_paths import oku_ortak
        from services.hourly_availability_service import _load_epias_hourly_for_plant_cached

        ep_path = str(oku_ortak("epias_realtime_generation.parquet"))
        if not os.path.exists(ep_path):
            return pd.DataFrame(columns=empty_cols), None
        st_ep = os.stat(ep_path)
        df_ep = _load_epias_hourly_for_plant_cached(plant_id, ep_path, int(st_ep.st_mtime_ns), int(st_ep.st_size))
        if df_ep is None or df_ep.empty:
            return pd.DataFrame(columns=empty_cols), None

        ts = pd.to_datetime(df_ep["Timestamp"], errors="coerce").dt.floor("h")
        ep_max = ts.max().date() if pd.notna(ts.max()) else None
        out = pd.DataFrame(
            {
                "Hourly_Time": ts,
                "EPIAS_Total_MWh": pd.to_numeric(df_ep["Gerç. Üretim (MWh)"], errors="coerce"),
                "EPIAS_Wind_MWh": pd.to_numeric(df_ep["Gerç. Rüzgâr (MWh)"], errors="coerce"),
                "EPIAS_Solar_MWh": pd.to_numeric(df_ep["Gerç. Güneş (MWh)"], errors="coerce"),
            }
        ).dropna(subset=["Hourly_Time"])
        out = out[(out["Hourly_Time"] >= min_dt - pd.Timedelta(hours=1)) & (out["Hourly_Time"] <= max_dt + pd.Timedelta(hours=1))]
        return out.reset_index(drop=True), ep_max
    except Exception as exc:
        logger.debug("Snapshot doğrulama EPİAŞ okunamadı (%s): %s", plant_id, exc)
        return pd.DataFrame(columns=empty_cols), None


def _energy_weighted_realization_pct(actual_s: pd.Series, pred_s: pd.Series) -> float:
    """Küçük tahminli saatlerin aritmetik ortalamayı patlatmaması için enerji-ağırlıklı gerçekleşme (%)."""
    m = actual_s.notna() & pred_s.notna()
    if not m.any():
        return float("nan")
    p_sum = float(pred_s.loc[m].sum())
    if p_sum <= 1.0:
        return float("nan")
    return (float(actual_s.loc[m].sum()) / p_sum) * 100.0


def evaluate_6slot_snapshots(
    plant_id: str,
    days_back: int = 30,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Dondurulmuş 4 saatlik tahminleri (00, 04, 08, 12, 16, 20) gerçek SCADA ve EPİAŞ
    üretimiyle eşleştirir:
      1) `point_24h`: Tam 24 saat önce alınan tahmin (horizon_hours == 24) vs hedef saat üretimi
      2) `window_24h`: Her koşunun 1..24 saatlik toplam tahmini vs o 24 saatin gerçek üretimi
      3) `slot_scorecard`: 6 sabit saat diliminin enerji-ağırlıklı doğruluk / YAT hariç MAE karnesi
      4) Hibrit santrallerde (`Saros`): `hybrid_summary`, `hybrid_scorecard`, `hybrid_hourly`
         (RES + Kısıntısız Düşük-RES GES + Hibrit Toplam ayrıştırması)
    """
    from services.solar_forecast_service import classify_unclipped_ges_hours, is_saros_plant
    from services.hourly_availability_service import resolve_plant_rated_mw

    df_snaps = list_plant_snapshots(plant_id=plant_id, days_back=days_back, db_path=db_path)
    df_runs = list_snapshot_runs(limit=90, db_path=db_path)
    is_hybrid = is_saros_plant(plant_id) or (
        not df_snaps.empty and "pred_ges_pot_mwh" in df_snaps.columns and df_snaps["pred_ges_pot_mwh"].notna().any()
    )
    empty_res: Dict[str, Any] = {
        "snapshots": df_snaps,
        "hourly_all": pd.DataFrame(),
        "runs": df_runs,
        "point_24h": pd.DataFrame(),
        "window_24h": pd.DataFrame(),
        "slot_scorecard": pd.DataFrame(),
        "gop_d1_daily": pd.DataFrame(),
        "is_hybrid_plant": is_hybrid,
        "hybrid_summary": {"has_hybrid_snapshots": False},
        "hybrid_scorecard": pd.DataFrame(),
        "hybrid_hourly": pd.DataFrame(),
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
    df_ep, epias_max_date = _load_actual_hourly_epias(plant_id, min_dt, max_dt)
    rated_mw = resolve_plant_rated_mw(plant_id)

    try:
        from calculators.hourly_availability import _yat_hour_flags
        from loaders.metadata_loader import load_curtailment_intervals

        curt_ivs = load_curtailment_intervals(plant_id)
        df_snaps["YAT_Saati"] = _yat_hour_flags(df_snaps["target_dt"], curt_ivs) if curt_ivs else False
    except Exception:
        df_snaps["YAT_Saati"] = False

    # 0) Tüm saatlik ufuk detayı (koşu bazlı saat saat inceleme için)
    for _col in ("wind_direction_100m", "temp_c", "wind_speed_100m", "calibrated_wind_ms"):
        if _col not in df_snaps.columns:
            df_snaps[_col] = np.nan
    df_all = df_snaps.copy()
    df_all["target_date"] = df_all["target_dt"].dt.strftime("%Y-%m-%d")
    df_all["target_hour"] = df_all["target_dt"].dt.hour
    df_all["Is_YAT"] = df_all["YAT_Saati"].astype(bool)
    if not df_act.empty and not df_all.empty:
        df_all = pd.merge(df_all, df_act, left_on="target_dt", right_on="Hourly_Time", how="left")
    else:
        df_all["Actual_MWh"] = np.nan
        df_all["Actual_Wind_ms"] = np.nan

    if not df_ep.empty and not df_all.empty:
        df_all = pd.merge(
            df_all,
            df_ep[["Hourly_Time", "EPIAS_Wind_MWh", "EPIAS_Solar_MWh", "EPIAS_Total_MWh"]],
            left_on="target_dt",
            right_on="Hourly_Time",
            how="left",
            suffixes=("", "_ep"),
        )
        df_all["Actual_MWh"] = df_all["Actual_MWh"].where(df_all["Actual_MWh"].notna(), df_all["EPIAS_Wind_MWh"])
    elif not df_all.empty:
        df_all["EPIAS_Wind_MWh"] = np.nan
        df_all["EPIAS_Solar_MWh"] = np.nan
        df_all["EPIAS_Total_MWh"] = np.nan

    if not df_all.empty:
        df_all["Diff_RES_MWh"] = df_all["pred_v2_mwh"] - df_all["Actual_MWh"]
        df_all["Abs_Err_RES_MWh"] = df_all["Diff_RES_MWh"].abs()
        if "pred_hybrid_mwh" in df_all.columns:
            df_all["Diff_Hybrid_MWh"] = pd.to_numeric(df_all["pred_hybrid_mwh"], errors="coerce") - df_all["EPIAS_Total_MWh"]
        else:
            df_all["Diff_Hybrid_MWh"] = np.nan
        df_all = df_all.sort_values(["run_date", "run_slot", "horizon_hours"], ascending=[False, False, True]).reset_index(drop=True)

    # 1) Tam 24 saat öncesi nokta doğrulaması (horizon_hours == 24)
    df_24 = df_snaps[df_snaps["horizon_hours"] == 24].copy()
    if not df_act.empty and not df_24.empty:
        df_24 = pd.merge(df_24, df_act, left_on="target_dt", right_on="Hourly_Time", how="left")
    else:
        df_24["Actual_MWh"] = np.nan
        df_24["Actual_Wind_ms"] = np.nan

    if not df_ep.empty and not df_24.empty:
        df_24 = pd.merge(
            df_24,
            df_ep[["Hourly_Time", "EPIAS_Wind_MWh", "EPIAS_Solar_MWh", "EPIAS_Total_MWh"]],
            left_on="target_dt",
            right_on="Hourly_Time",
            how="left",
            suffixes=("", "_ep"),
        )
        # SCADA henüz yüklenmemiş taze günlerde EPİAŞ Wind_MWh yedek gerçekleşme olarak kullanılır
        df_24["Actual_MWh"] = df_24["Actual_MWh"].where(df_24["Actual_MWh"].notna(), df_24["EPIAS_Wind_MWh"])
    elif not df_24.empty:
        df_24["EPIAS_Wind_MWh"] = np.nan
        df_24["EPIAS_Solar_MWh"] = np.nan
        df_24["EPIAS_Total_MWh"] = np.nan

    if not df_24.empty:
        df_24["Diff_MWh"] = df_24["pred_v2_mwh"] - df_24["Actual_MWh"]
        df_24["Abs_Err_MWh"] = df_24["Diff_MWh"].abs()
        df_24["Realization_Pct"] = np.where(
            df_24["pred_v2_mwh"] > 0.5,
            (df_24["Actual_MWh"] / df_24["pred_v2_mwh"]) * 100.0,
            np.nan,
        )

    # 2) 24 saatlik pencere doğrulaması
    #    - 09:30 günlük koşusu: D+1 00:00..23:00 tam GÖP günü (horizon 15..38, <=24 filtresi YOK)
    #    - Eski 00:00..20:00 arşiv slotları: horizon 1..24 filtresi aynen korunur
    _is_d1_run = df_snaps["run_slot"].astype(str) == SNAPSHOT_SLOT_LABEL
    _w_mask = _is_d1_run | (
        (df_snaps["horizon_hours"] >= 1) & (df_snaps["horizon_hours"] <= 24)
    )
    df_w = df_snaps[_w_mask].copy()
    if not df_w.empty:
        df_w["target_date"] = df_w["target_dt"].dt.strftime("%Y-%m-%d")
    if not df_act.empty and not df_w.empty:
        df_w = pd.merge(df_w, df_act, left_on="target_dt", right_on="Hourly_Time", how="left")
    else:
        df_w["Actual_MWh"] = np.nan

    if not df_ep.empty and not df_w.empty:
        df_w = pd.merge(
            df_w,
            df_ep[["Hourly_Time", "EPIAS_Wind_MWh", "EPIAS_Solar_MWh", "EPIAS_Total_MWh"]],
            left_on="target_dt",
            right_on="Hourly_Time",
            how="left",
            suffixes=("", "_ep"),
        )
        df_w["Actual_MWh"] = df_w["Actual_MWh"].where(df_w["Actual_MWh"].notna(), df_w["EPIAS_Wind_MWh"])
    elif not df_w.empty:
        df_w["EPIAS_Wind_MWh"] = np.nan
        df_w["EPIAS_Solar_MWh"] = np.nan
        df_w["EPIAS_Total_MWh"] = np.nan

    if not df_w.empty:
        _dfw = df_w.copy()
        _dfw["_pred_m"] = _dfw["pred_v2_mwh"].where(_dfw["Actual_MWh"].notna(), 0.0)
        _has_ges_w = "pred_ges_export_mwh" in _dfw.columns and _dfw["pred_ges_export_mwh"].notna().any()
        if _has_ges_w:
            _dfw["_pred_ges_exp"] = pd.to_numeric(_dfw["pred_ges_export_mwh"], errors="coerce")
            _dfw["_pred_ges_pot"] = pd.to_numeric(_dfw.get("pred_ges_pot_mwh"), errors="coerce")
            _dfw["_pred_hyb"] = pd.to_numeric(_dfw.get("pred_hybrid_mwh"), errors="coerce")
            win_summary = (
                _dfw.groupby(["run_date", "run_slot", "run_ts"], as_index=False)
                .agg(
                    target_date=("target_date", "min"),
                    Pred_24h_MWh=("_pred_m", "sum"),
                    Pred_24h_RES_All_MWh=("pred_v2_mwh", "sum"),
                    Pred_24h_GES_Exp_MWh=("_pred_ges_exp", lambda s: float(s.sum()) if s.notna().any() else np.nan),
                    Pred_24h_GES_Pot_MWh=("_pred_ges_pot", lambda s: float(s.sum()) if s.notna().any() else np.nan),
                    Pred_24h_Hybrid_MWh=("_pred_hyb", lambda s: float(s.sum()) if s.notna().any() else np.nan),
                    Actual_24h_MWh=("Actual_MWh", lambda s: float(s.sum()) if s.notna().sum() >= 12 else np.nan),
                    Actual_24h_GES_MWh=("EPIAS_Solar_MWh", lambda s: float(s.sum()) if s.notna().sum() >= 12 else np.nan),
                    Actual_24h_Total_MWh=("EPIAS_Total_MWh", lambda s: float(s.sum()) if s.notna().sum() >= 12 else np.nan),
                    Matched_Hours=("Actual_MWh", lambda s: int(s.notna().sum())),
                )
                .sort_values(["run_date", "run_slot"], ascending=[False, False])
            )
        else:
            win_summary = (
                _dfw.groupby(["run_date", "run_slot", "run_ts"], as_index=False)
                .agg(
                    target_date=("target_date", "min"),
                    Pred_24h_MWh=("_pred_m", "sum"),
                    Pred_24h_RES_All_MWh=("pred_v2_mwh", "sum"),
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

    # 3) Slot Doğruluk Karnesi (09:30 günlük + arşivdeki eski 00..20 slotları)
    score_rows: List[Dict[str, Any]] = []
    for sl in SNAPSHOT_SLOT_LABELS:
        sub_p = df_24[(df_24["run_slot"] == sl) & df_24["Actual_MWh"].notna()] if not df_24.empty else pd.DataFrame()
        sub_p_ny = sub_p.loc[~sub_p["YAT_Saati"]] if not sub_p.empty else pd.DataFrame()
        sub_w = win_summary[(win_summary["run_slot"] == sl) & win_summary["Actual_24h_MWh"].notna()] if not win_summary.empty else pd.DataFrame()

        mae_pt = float(sub_p["Abs_Err_MWh"].mean()) if not sub_p.empty else np.nan
        mae_ny = float(sub_p_ny["Abs_Err_MWh"].mean()) if not sub_p_ny.empty else np.nan
        nmae_ny = (mae_ny / float(rated_mw)) * 100.0 if (rated_mw and rated_mw > 0 and pd.notna(mae_ny)) else np.nan
        real_pt = _energy_weighted_realization_pct(sub_p_ny["Actual_MWh"], sub_p_ny["pred_v2_mwh"]) if not sub_p_ny.empty else np.nan
        acc_w = float(sub_w["Accuracy_24h_Pct"].mean()) if not sub_w.empty and sub_w["Accuracy_24h_Pct"].notna().any() else np.nan

        score_rows.append(
            {
                "Koşu Saati": sl,
                "Kayıtlı Gün": int(df_snaps[df_snaps["run_slot"] == sl]["run_date"].nunique()),
                "24s Nokta Doğrulanan": int(len(sub_p)),
                "24s Nokta MAE (MWh)": mae_pt,
                "YAT Hariç MAE (MWh)": mae_ny,
                "YAT Hariç NMAE (%)": nmae_ny,
                "24s Nokta Gerçekleşme (%)": real_pt,
                "24s Toplam Doğruluk (%)": acc_w,
            }
        )

    # 4) Hibrit (RES + GES) Doğrulama ve Düşük-RES Kısıntısız GES Karnesi
    hybrid_summary: Dict[str, Any] = {
        "has_hybrid_snapshots": False,
        "epias_max_date": epias_max_date,
        "rated_mw": rated_mw,
    }
    hybrid_scorecard = pd.DataFrame()
    hybrid_hourly = pd.DataFrame()

    if is_hybrid and not df_w.empty and "pred_ges_pot_mwh" in df_w.columns:
        hyb_all = df_w.loc[df_w["pred_ges_pot_mwh"].notna()].copy()
        if not hyb_all.empty:
            hyb_all["Actual_RES_MWh"] = hyb_all["EPIAS_Wind_MWh"].where(hyb_all["EPIAS_Wind_MWh"].notna(), hyb_all["Actual_MWh"])
            hyb_all["Actual_GES_MWh"] = hyb_all["EPIAS_Solar_MWh"]
            hyb_all["Actual_Hybrid_MWh"] = hyb_all["EPIAS_Total_MWh"]
            cls = classify_unclipped_ges_hours(
                actual_res_mw=hyb_all["Actual_RES_MWh"].to_numpy(dtype=float),
                actual_ges_mw=hyb_all["Actual_GES_MWh"].to_numpy(dtype=float),
                actual_total_mw=hyb_all["Actual_Hybrid_MWh"].to_numpy(dtype=float),
                pred_ges_pot_mw=hyb_all["pred_ges_pot_mwh"].to_numpy(dtype=float),
                is_yat=hyb_all["YAT_Saati"].to_numpy(dtype=bool),
                gti_wm2=pd.to_numeric(hyb_all.get("gti_wm2"), errors="coerce").to_numpy(dtype=float)
                if "gti_wm2" in hyb_all.columns
                else None,
            )
            hyb_all["is_unclipped_ges"] = cls["is_unclipped_ges"]
            hyb_all["ges_exclusion_reason"] = cls["exclusion_reason"]
            hyb_all["ges_realization_pct"] = np.where(
                np.isfinite(cls["ratio"]),
                np.round(cls["ratio"] * 100.0, 1),
                np.nan,
            )
            hyb_all["res_abs_err"] = (hyb_all["pred_v2_mwh"] - hyb_all["Actual_RES_MWh"]).abs()
            hyb_all["ges_pot_abs_err"] = (hyb_all["pred_ges_pot_mwh"] - hyb_all["Actual_GES_MWh"]).abs()
            hyb_all["ges_exp_abs_err"] = (hyb_all["pred_ges_export_mwh"] - hyb_all["Actual_GES_MWh"]).abs()
            hyb_all["hybrid_abs_err"] = (hyb_all["pred_hybrid_mwh"] - hyb_all["Actual_Hybrid_MWh"]).abs()

            # Hedef saat bazında 24 saate en yakın tekil görünüm (grafik + genel özet için)
            hyb_dedup = hyb_all.copy()
            hyb_dedup["_h_dist"] = (hyb_dedup["horizon_hours"] - 24).abs()
            hybrid_hourly = (
                hyb_dedup.sort_values(["target_dt", "_h_dist", "run_ts"])
                .drop_duplicates(subset=["target_dt"], keep="first")
                .sort_values("target_dt")
                .reset_index(drop=True)
            )

            matched = hybrid_hourly.loc[hybrid_hourly["Actual_Hybrid_MWh"].notna()]
            matched_ny = matched.loc[~matched["YAT_Saati"]]
            clean_ges = matched.loc[matched["is_unclipped_ges"]]
            clipped_ges = matched.loc[
                (matched["pred_ges_pot_mwh"] >= 5.0)
                & (~matched["is_unclipped_ges"])
                & (matched["ges_exclusion_reason"] == "RES Kırpılma Riski")
            ]

            res_mae_ny = float(matched_ny["res_abs_err"].mean()) if not matched_ny.empty else np.nan
            hyb_mae_ny = float(matched_ny["hybrid_abs_err"].mean()) if not matched_ny.empty else np.nan
            ges_mae_clean = float(clean_ges["ges_pot_abs_err"].mean()) if not clean_ges.empty else np.nan
            ges_real_clean = (
                _energy_weighted_realization_pct(clean_ges["Actual_GES_MWh"], clean_ges["pred_ges_pot_mwh"])
                if not clean_ges.empty
                else np.nan
            )
            ges_exp_mae = float(matched_ny.loc[matched_ny["pred_ges_pot_mwh"] >= 5.0, "ges_exp_abs_err"].mean()) if not matched_ny.empty else np.nan

            from services.solar_forecast_service import SAROS_HYBRID_LICENSE_MW

            hybrid_summary = {
                "has_hybrid_snapshots": True,
                "epias_max_date": epias_max_date,
                "rated_mw": rated_mw,
                "total_snapshot_hours": int(len(hybrid_hourly)),
                "total_matched_hours": int(len(matched)),
                "yat_hours": int(matched["YAT_Saati"].sum()) if not matched.empty else 0,
                "clean_ges_hours": int(len(clean_ges)),
                "clipped_ges_hours": int(len(clipped_ges)),
                "res_mae_noyat_mwh": round(res_mae_ny, 2) if pd.notna(res_mae_ny) else np.nan,
                "res_nmae_noyat_pct": round((res_mae_ny / float(rated_mw)) * 100.0, 2) if (rated_mw and pd.notna(res_mae_ny)) else np.nan,
                "ges_realization_unclipped_pct": round(ges_real_clean, 1) if pd.notna(ges_real_clean) else np.nan,
                "ges_mae_unclipped_mwh": round(ges_mae_clean, 2) if pd.notna(ges_mae_clean) else np.nan,
                "ges_export_mae_all_mwh": round(ges_exp_mae, 2) if pd.notna(ges_exp_mae) else np.nan,
                "hybrid_mae_noyat_mwh": round(hyb_mae_ny, 2) if pd.notna(hyb_mae_ny) else np.nan,
                "hybrid_nmae_noyat_pct": round((hyb_mae_ny / SAROS_HYBRID_LICENSE_MW) * 100.0, 2) if pd.notna(hyb_mae_ny) else np.nan,
            }

            # Slot bazlı Hibrit karne (09:30 günlük + eski 00..20 arşivi)
            h_slot_rows = []
            for sl in SNAPSHOT_SLOT_LABELS:
                s_all = hyb_all[(hyb_all["run_slot"] == sl) & hyb_all["Actual_Hybrid_MWh"].notna()]
                s_ny = s_all.loc[~s_all["YAT_Saati"]]
                s_cg = s_all.loc[s_all["is_unclipped_ges"]]
                h_acc = np.nan
                if not s_ny.empty and float(s_ny["Actual_Hybrid_MWh"].sum()) > 1.0:
                    h_mape = float(s_ny["hybrid_abs_err"].sum()) / float(s_ny["Actual_Hybrid_MWh"].sum()) * 100.0
                    h_acc = max(0.0, 100.0 - h_mape)
                h_slot_rows.append(
                    {
                        "Koşu Saati": sl,
                        "Eşleşen Saat": int(len(s_all)),
                        "RES MAE (YAT Hariç, MWh)": round(float(s_ny["res_abs_err"].mean()), 2) if not s_ny.empty else np.nan,
                        "Temiz GES Saati": int(len(s_cg)),
                        "GES MAE (Kısıntısız, MWh)": round(float(s_cg["ges_pot_abs_err"].mean()), 2) if not s_cg.empty else np.nan,
                        "GES Gerçekleşme (Kısıntısız, %)": round(_energy_weighted_realization_pct(s_cg["Actual_GES_MWh"], s_cg["pred_ges_pot_mwh"]), 1)
                        if not s_cg.empty
                        else np.nan,
                        "Hibrit MAE (YAT Hariç, MWh)": round(float(s_ny["hybrid_abs_err"].mean()), 2) if not s_ny.empty else np.nan,
                        "Hibrit Doğruluk (%)": round(h_acc, 1) if pd.notna(h_acc) else np.nan,
                    }
                )
            hybrid_scorecard = pd.DataFrame(h_slot_rows)

    # 5) GÖP D+1 Günlük Özet — yalnızca günlük 09:30 koşuları (D+1 00:00..23:00 tam gün)
    gop_d1_daily = pd.DataFrame()
    _d1_all = (
        df_all[df_all["run_slot"].astype(str) == SNAPSHOT_SLOT_LABEL].copy()
        if not df_all.empty
        else pd.DataFrame()
    )
    if not _d1_all.empty:
        _d1_all["_pred_w"] = _d1_all["pred_v2_mwh"].where(_d1_all["Actual_MWh"].notna(), 0.0)
        _d1_agg: Dict[str, Any] = {
            "Pred_D1_MWh": ("pred_v2_mwh", "sum"),
            "Pred_D1_Matched_MWh": ("_pred_w", "sum"),
            "Actual_D1_MWh": ("Actual_MWh", lambda s: float(s.sum()) if s.notna().sum() >= 12 else np.nan),
            "EPIAS_Wind_D1_MWh": ("EPIAS_Wind_MWh", lambda s: float(s.sum()) if s.notna().sum() >= 12 else np.nan),
            "EPIAS_Solar_D1_MWh": ("EPIAS_Solar_MWh", lambda s: float(s.sum()) if s.notna().sum() >= 12 else np.nan),
            "EPIAS_Total_D1_MWh": ("EPIAS_Total_MWh", lambda s: float(s.sum()) if s.notna().sum() >= 12 else np.nan),
            "Matched_Hours": ("Actual_MWh", lambda s: int(s.notna().sum())),
            "Total_Hours": ("pred_v2_mwh", "count"),
            "MAE_D1_MWh": ("Abs_Err_RES_MWh", "mean"),
        }
        if "pred_hybrid_mwh" in _d1_all.columns and _d1_all["pred_hybrid_mwh"].notna().any():
            _d1_all["_pred_hyb"] = pd.to_numeric(_d1_all["pred_hybrid_mwh"], errors="coerce")
            _d1_all["_pred_ges"] = pd.to_numeric(_d1_all.get("pred_ges_export_mwh"), errors="coerce")
            _d1_all["_hyb_abs_err"] = (
                _d1_all["_pred_hyb"] - pd.to_numeric(_d1_all.get("EPIAS_Total_MWh"), errors="coerce")
            ).abs()
            _d1_agg["Pred_D1_Hybrid_MWh"] = ("_pred_hyb", "sum")
            _d1_agg["Pred_D1_GES_Exp_MWh"] = ("_pred_ges", lambda s: float(s.sum()) if s.notna().any() else np.nan)
            _d1_agg["MAE_Hybrid_D1_MWh"] = ("_hyb_abs_err", "mean")
        gop_d1_daily = (
            _d1_all.groupby(["run_date", "run_slot", "target_date"], as_index=False)
            .agg(**_d1_agg)
            .sort_values(["target_date", "run_date"], ascending=[False, False])
        )
        # Sapma/Doğruluk yalnızca gerçekleşen üretimi eşleşen saatlerin tahmini üzerinden
        # hesaplanır (Pred_D1_MWh tam 24 saatin tahmin toplamı olarak korunur).
        gop_d1_daily["Diff_D1_MWh"] = gop_d1_daily["Pred_D1_Matched_MWh"] - gop_d1_daily["Actual_D1_MWh"]
        gop_d1_daily["Accuracy_D1_Pct"] = np.where(
            gop_d1_daily["Actual_D1_MWh"] > 0.1,
            np.maximum(
                0.0,
                100.0 - (gop_d1_daily["Diff_D1_MWh"].abs() / gop_d1_daily["Actual_D1_MWh"] * 100.0),
            ),
            np.nan,
        )
        if "Pred_D1_Hybrid_MWh" in gop_d1_daily.columns:
            gop_d1_daily["Diff_Hybrid_D1_MWh"] = (
                pd.to_numeric(gop_d1_daily["Pred_D1_Hybrid_MWh"], errors="coerce")
                - pd.to_numeric(gop_d1_daily["EPIAS_Total_D1_MWh"], errors="coerce")
            )
            gop_d1_daily["Accuracy_Hybrid_D1_Pct"] = np.where(
                pd.to_numeric(gop_d1_daily["EPIAS_Total_D1_MWh"], errors="coerce") > 0.1,
                np.maximum(
                    0.0,
                    100.0
                    - (
                        gop_d1_daily["Diff_Hybrid_D1_MWh"].abs()
                        / pd.to_numeric(gop_d1_daily["EPIAS_Total_D1_MWh"], errors="coerce")
                        * 100.0
                    ),
                ),
                np.nan,
            )

    return {
        "snapshots": df_snaps,
        "hourly_all": df_all,
        "runs": df_runs,
        "point_24h": df_24.sort_values(["run_date", "run_slot"], ascending=[False, False]) if not df_24.empty else df_24,
        "window_24h": win_summary,
        "slot_scorecard": pd.DataFrame(score_rows),
        "gop_d1_daily": gop_d1_daily,
        "is_hybrid_plant": is_hybrid,
        "hybrid_summary": hybrid_summary,
        "hybrid_scorecard": hybrid_scorecard,
        "hybrid_hourly": hybrid_hourly,
    }


DAEMON_PID_FILE = HEARTBEAT_FILE.parent / "forecast_snapshot_daemon.pid"


def _is_pid_running(pid: int) -> bool:
    """Verilen PID'in işletim sisteminde hâlâ aktif olup olmadığını kontrol eder."""
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_int <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid_int)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return int(exit_code.value) == STILL_ACTIVE
                return True
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid_int, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _read_daemon_pid(pid_file: Path) -> Optional[int]:
    if not pid_file.exists():
        return None
    try:
        raw = pid_file.read_text(encoding="utf-8").strip()
        if not raw:
            return None
        if raw.startswith("{"):
            data = json.loads(raw)
            return int(data.get("pid")) if data.get("pid") is not None else None
        return int(raw)
    except Exception:
        return None


def _acquire_daemon_singleton_lock(pid_file: Optional[Path] = None) -> Tuple[bool, Optional[int]]:
    """Tek-örnek (singleton) daemon kilidi alır.

    Dönüş: (alindi_mi, mevcut_canli_pid)
    Başka bir canlı daemon zaten çalışıyorsa (False, mevcut_pid) döner;
    kilit dosyası ölü bir PID içeriyorsa otomatik devralır ve (True, None) döner.
    """
    lock_path = Path(pid_file) if pid_file is not None else DAEMON_PID_FILE
    existing_pid = _read_daemon_pid(lock_path)
    cur_pid = os.getpid()
    if existing_pid is not None and existing_pid != cur_pid and _is_pid_running(existing_pid):
        return False, existing_pid
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pid": cur_pid,
            "started_at": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        tmp_path = lock_path.with_name(f"{lock_path.name}.{cur_pid}.tmp")
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, lock_path)
    except Exception as exc:
        logger.warning("Snapshot daemon PID kilidi yazılamadı (%s): %s", lock_path, exc)
    return True, None


def _release_daemon_singleton_lock(pid_file: Optional[Path] = None) -> None:
    """Yalnızca kendi PID'imize aitse daemon kilit dosyasını temizler."""
    lock_path = Path(pid_file) if pid_file is not None else DAEMON_PID_FILE
    try:
        owner = _read_daemon_pid(lock_path)
        if owner == os.getpid() and lock_path.exists():
            lock_path.unlink()
    except Exception:
        pass


def run_snapshot_daemon() -> None:
    """
    Günde 1 kez 09:30 (bugün) slotuna kilitli arka plan döngüsü.
    Yalnızca now >= bugün 09:30 olduğunda ve bugünün 09:30 kaydı OK değilse çeker;
    09:30 öncesi geçmiş güne sahte çekim yapmaz. Auto-restart sonrası bugünün slotu
    kaydedilmemişse tamamlar ve sonraki 09:30 slotuna uyur.
    Tek-örnek PID kilidi ile birden fazla daemon'ın aynı anda çalışmasını engeller.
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

    acquired, active_pid = _acquire_daemon_singleton_lock()
    if not acquired:
        logger.warning(
            "Forecast Snapshot Daemon zaten çalışıyor (PID=%s); ikinci örnek (PID=%s) başlatılmadan kapatıldı.",
            active_pid,
            os.getpid(),
        )
        return

    import atexit
    atexit.register(_release_daemon_singleton_lock)

    logger.info("Forecast Snapshot Daemon başlatıldı (PID=%s · Günlük slot: 09:30 — D+1 GÖP 00:00..23:00).", os.getpid())
    last_attempt_slot: Optional[str] = None
    last_attempt_mono: float = 0.0

    try:
        while True:
            try:
                now_dt = datetime.datetime.now()
                today_slot_dt = _today_snapshot_slot_dt(now_dt)
                today_date = now_dt.strftime("%Y-%m-%d")
                next_slot_dt = get_next_snapshot_slot(now_dt)[2]
                last_slot_label = f"{today_date} {SNAPSHOT_SLOT_LABEL}"

                # 09:30 öncesi: bugünün slotu henüz gelmedi → dünün slotunu sahte çekme
                if now_dt >= today_slot_dt:
                    slot_key = f"{today_date}_{SNAPSHOT_SLOT_LABEL}"
                    already_ok = has_snapshot_run(today_date, SNAPSHOT_SLOT_LABEL)
                    gate = get_snapshot_capture_gate(today_date, SNAPSHOT_SLOT_LABEL)
                    cooldown_ok = (last_attempt_slot != slot_key) or ((time.monotonic() - last_attempt_mono) >= 600.0)

                    if not already_ok and gate.get("allowed") and cooldown_ok:
                        logger.info("Günlük 09:30 slotu yakalandı/telafi ediliyor: %s %s", today_date, SNAPSHOT_SLOT_LABEL)
                        last_attempt_slot = slot_key
                        last_attempt_mono = time.monotonic()
                        res = capture_all_plants_snapshot(
                            slot_date=today_date,
                            slot_label=SNAPSHOT_SLOT_LABEL,
                            slot_dt=today_slot_dt,
                            force=False,
                        )
                        logger.info("Slot sonucu: %s", res)
                    elif not already_ok and not gate.get("allowed"):
                        logger.debug(
                            "Snapshot slotu ertelendi (%s %s): reason=%s attempts=%s retry_after=%.0fs",
                            today_date,
                            SNAPSHOT_SLOT_LABEL,
                            gate.get("reason"),
                            gate.get("attempts"),
                            float(gate.get("retry_after_sec") or 0.0),
                        )

                _write_heartbeat(next_slot_dt, {"last_slot": last_slot_label})
                rem_sec = max(1.0, (next_slot_dt - datetime.datetime.now()).total_seconds())
                # En fazla 60 sn uyuyarak saat kaymasını (sleep drift) sıfırlar
                time.sleep(min(rem_sec, 60.0))
            except KeyboardInterrupt:
                logger.info("Forecast Snapshot Daemon kapatıldı.")
                break
            except Exception as exc:
                logger.exception("Snapshot daemon döngü hatası: %s", exc)
                time.sleep(60.0)
    finally:
        _release_daemon_singleton_lock()


def main() -> None:
    parser = argparse.ArgumentParser(description="Günlük 09:30 Sabit Tahmin Snapshot Zamanlayıcısı (D+1 GÖP)")
    parser.add_argument("--daemon", action="store_true", help="Sürekli duvar saati döngüsünü çalıştır")
    parser.add_argument("--once", action="store_true", help="Bugünün 09:30 slotunu tek sefer kontrol et ve çık")
    parser.add_argument("--force", action="store_true", help="Geriye dönük uyumluluk (mevcut satırlar yine de değişmez)")
    args = parser.parse_args()

    if args.daemon:
        run_snapshot_daemon()
    else:
        now_dt = datetime.datetime.now()
        today_slot_dt = _today_snapshot_slot_dt(now_dt)
        if now_dt < today_slot_dt:
            res = {
                "skipped": True,
                "reason": "before_slot",
                "next_slot": today_slot_dt.strftime("%Y-%m-%d %H:%M"),
            }
        else:
            res = capture_all_plants_snapshot(
                slot_date=now_dt.strftime("%Y-%m-%d"),
                slot_label=SNAPSHOT_SLOT_LABEL,
                slot_dt=today_slot_dt,
                force=bool(args.force),
            )
        print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
