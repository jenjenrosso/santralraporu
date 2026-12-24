# -*- coding: utf-8 -*-
"""
Saros Hibrit GES (Güneş Enerji Santrali) Fizik Tabanlı Tahmin & Potansiyel Servisi
===================================================================================
- Resmi DM / TM Envanteri (ITRF96 3° TM, CM=27°E → WGS84):
    * DM-1 (Tali TM — 2. Trafo, TM-1..4) : 40.104275°N, 26.659073°E | 20.50 MWp DC (36.936 × 555 Wp)
    * DM-2..5 (Ana Trafo, TM-5..18)      : 40.063192°N, 26.756710°E | 73.45 MWp DC (DM-2: 26.11, DM-3: 21.05, DM-4: 21.05, DM-5: 5.23)
    * Toplam DC : 93.94814 MWp (55.508 × 550 Wp + 114.268 × 555 Wp = 169.776 panel)
    * Toplam AC : 84.76 MW AC (18 TM inverter çıkışı toplamı)
- Panel Fizik Modeli (Phono Solar PS555M8H-24/TH — 550/555 W Monokristal PERC):
    * NOCT = 45 °C, gamma_Pmax = -0.35 %/°C, Yön: Güney (azimuth = 0°), Eğim: 30° (25–35°)
- Kırpılmamış (Unclipped) PR Kalibrasyonu:
    * OSOS tek başına GES potansiyelini göstermez (RES öncelikli hibrit kırpılması nedeniyle).
    * Model, üretimi OSOS'tan değil doğrudan Open-Meteo eğik ışınımı (GTI) + panel fiziğinden üretir.
    * EPİAŞ `Solar_MWh` yalnızca PR (kablo/kirlenme/trafo kayıp faktörü) kalibrasyonu için ve
      YALNIZCA 4 filtreden geçen kırpılmamış saatlerde kullanılır:
        1) Toplam Üretim (RES+GES) < 110 MW (143.5 MW tavanından uzak),
        2) Resmi YAT/Curtailment/SKA penceresi DIŞINDA,
        3) Güneşli & açık saatler (GTI >= 250 W/m², Bulut <= %30),
        4) Yansız medyan (Q50, fiziksel [0.70, 0.94] sınırında).
"""
from __future__ import annotations

import datetime
import logging
import os
import time as _time
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests

from infrastructure.cache import safe_cache_data

logger = logging.getLogger(__name__)

# Resmi Saros GES DM-TM envanteri (ITRF96 3° TM -> WGS84)
SAROS_GES_DM_TABLE: List[Dict[str, float | str | int]] = [
    {"dm": "DM-1", "trafo": "Tali TM (2. Trafo)", "tms": "TM-1..4", "p550": 0, "p555": 36936, "dc_mwp": 20.49948},
    {"dm": "DM-2", "trafo": "Ana Trafo", "tms": "TM-5..9", "p550": 0, "p555": 47088, "dc_mwp": 26.13384},
    {"dm": "DM-3", "trafo": "Ana Trafo", "tms": "TM-10..13", "p550": 9504, "p555": 28512, "dc_mwp": 21.05136},
    {"dm": "DM-4", "trafo": "Ana Trafo", "tms": "TM-14..17", "p550": 36500, "p555": 1732, "dc_mwp": 21.03626},
    {"dm": "DM-5", "trafo": "Ana Trafo", "tms": "TM-18", "p550": 9504, "p555": 0, "dc_mwp": 5.22720},
]

# İki ana coğrafi referans grubu (Tali TM DM-1 ve Ana Trafo DM-2..5)
SAROS_GES_SITES: List[Dict[str, float | str]] = [
    {
        "name": "DM-1 (Tali TM · TM-1..4)",
        "short": "DM-1",
        "lat": 40.104275,
        "lon": 26.659073,
        "utm_y": 470931.22874781,
        "utm_x": 4441162.9949162,
        "dc_mwp": 20.49948,
    },
    {
        "name": "DM-2..5 (Ana Trafo · TM-5..18)",
        "short": "DM-2..5",
        "lat": 40.063192,
        "lon": 26.756710,
        "utm_y": 479243.66231998,
        "utm_x": 4436573.92661493,
        "dc_mwp": 73.44866,
    },
]
SAROS_GES_TOTAL_DC_MWP: float = 93.94814
SAROS_GES_AC_LIMIT_MW: float = 84.76
SAROS_HYBRID_LICENSE_MW: float = 143.50

# Phono Solar PS555M8H-24/TH (550/555W) panel fizik sabitleri
PANEL_MODEL_NAME: str = "Phono Solar PS555M8H-24/TH (550/555W)"
PANEL_NOCT_C: float = 45.0
PANEL_TEMP_COEFF_PER_C: float = -0.0035  # -0.35 %/°C
DEFAULT_TILT_DEG: float = 30.0
DEFAULT_AZIMUTH_DEG: float = 0.0  # Open-Meteo: 0 = Güney
DEFAULT_PR: float = 0.84

# Kısıntısız düşük-RES GES kalibrasyon ve Solar MOS sabitleri (SSOT)
UNCLIPPED_MAX_RES_MW: float = 55.0        # 143.5 - 55 = 88.5 MW > 84.76 MW AC (lisans kırpılması fiziksel olarak imkânsız)
UNCLIPPED_MAX_TOTAL_MW: float = 115.0     # Lisans tavanından >= 28.5 MW güvenlik payı
UNCLIPPED_MAX_SUM_POT_MW: float = 130.0   # Gerçek RES + GES Potansiyel toplamı güvenli sınır
SOLAR_MOS_MIN_SAMPLES: int = 15           # Hücre başına asgari temiz saat (overfitting koruması)
SOLAR_MOS_FACTOR_BOUNDS: Tuple[float, float] = (0.70, 1.25)

CLOUD_BAND_LABELS: Tuple[str, str, str] = (
    "Açık (0–25%)",
    "Parçalı (25–65%)",
    "Kapalı (65–100%)",
)
DAY_PERIOD_LABELS: Tuple[str, str, str] = (
    "Sabah (<11)",
    "Öğle (11–14)",
    "Akşam (≥15)",
)


def _cloud_band_index(cloud_pct: np.ndarray) -> np.ndarray:
    c = np.where(np.isfinite(cloud_pct), cloud_pct, 50.0)
    return np.where(c <= 25.0, 0, np.where(c <= 65.0, 1, 2)).astype(int)


def _day_period_index(hours: np.ndarray) -> np.ndarray:
    h = np.asarray(hours, dtype=int)
    return np.where(h < 11, 0, np.where(h <= 14, 1, 2)).astype(int)


def classify_unclipped_ges_hours(
    actual_res_mw: np.ndarray,
    actual_ges_mw: np.ndarray,
    actual_total_mw: np.ndarray,
    pred_ges_pot_mw: np.ndarray,
    is_yat: Optional[np.ndarray] = None,
    gti_wm2: Optional[np.ndarray] = None,
) -> Dict[str, np.ndarray]:
    """
    GES kalibrasyonu ve doğrulaması için tek kaynak (SSOT) kısıntısız düşük-RES filtresi.

    Bir saatin GES tahmin kalibrasyonuna girebilmesi için 4 şart birlikte sağlanmalıdır:
      1) RES kaynaklı lisans kırpılması riski YOK:
         `Actual_RES <= 55 MW` VEYA (`Actual_Total < 115 MW` VE `Actual_RES + Pred_GES_Pot < 130 MW`)
      2) Resmi YAT / Enerji Ticaret / SKA kısıntısı YOK (`~is_yat`),
      3) Anlamlı gündüz güneş üretimi (`Pred_GES_Pot >= 5 MW`, `Actual_GES >= 1 MW`, varsa `GTI >= 120`),
      4) Ölçüm/kesinti aykırılığı YOK (`0.35 <= Actual_GES / Pred_GES_Pot <= 1.45`).
    """
    res = np.asarray(actual_res_mw, dtype=np.float64)
    ges = np.asarray(actual_ges_mw, dtype=np.float64)
    tot = np.asarray(actual_total_mw, dtype=np.float64)
    pred = np.asarray(pred_ges_pot_mw, dtype=np.float64)
    n = len(pred)

    yat_arr = np.asarray(is_yat, dtype=bool) if is_yat is not None else np.zeros(n, dtype=bool)
    if gti_wm2 is not None:
        gti_arr = np.asarray(gti_wm2, dtype=np.float64)
        gti_ok = (~np.isfinite(gti_arr)) | (gti_arr >= 120.0)
    else:
        gti_ok = np.ones(n, dtype=bool)

    has_data = np.isfinite(res) & np.isfinite(ges) & np.isfinite(tot) & np.isfinite(pred)
    daylight_ok = has_data & (pred >= 5.0) & (ges >= 1.0) & gti_ok
    low_res_ok = (res <= UNCLIPPED_MAX_RES_MW) | (
        (tot < UNCLIPPED_MAX_TOTAL_MW) & ((res + pred) < UNCLIPPED_MAX_SUM_POT_MW)
    )
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(pred > 1e-6, ges / pred, np.nan)
    ratio_ok = np.isfinite(ratio) & (ratio >= 0.35) & (ratio <= 1.45)

    is_unclipped = daylight_ok & (~yat_arr) & low_res_ok & ratio_ok

    reason = np.full(n, "Temiz (Kalibrasyon)", dtype=object)
    reason[~ratio_ok] = "Anormal Oran / Kesinti"
    reason[~low_res_ok] = "RES Kırpılma Riski"
    reason[yat_arr] = "Resmi YAT / Kısıntı"
    reason[~daylight_ok] = "Düşük Işınım / Gece"
    reason[~has_data] = "Veri Eksik"

    return {
        "is_unclipped_ges": is_unclipped,
        "low_res_ok": low_res_ok & has_data,
        "ratio": ratio,
        "exclusion_reason": reason,
    }


def compute_solar_snapshot_mos_matrix(
    df_matched: pd.DataFrame,
    min_samples_per_cell: int = SOLAR_MOS_MIN_SAMPLES,
) -> Tuple[pd.DataFrame, Dict[str, object]]:
    """
    Biriken doğrulanmış snapshot'lardan yalnızca düşük-RES, kırpılmasız ve YAT dışı
    (`is_unclipped_ges == True`) saatlerle `[3 Bulut Bandı × 3 Gün Dilimi]` GES düzeltme
    matrisi (Solar MOS) hesaplar.

    Salınım (feedback oscillation) koruması: `phys_base_mw` kolonu varsa (GTI+PR Katman 1
    bazı) oran bunun üzerinden hesaplanır; yoksa `pred_ges_pot_mwh` kullanılır.
    """
    rows_grid = []
    for cb_i, cb_lbl in enumerate(CLOUD_BAND_LABELS):
        for dp_i, dp_lbl in enumerate(DAY_PERIOD_LABELS):
            rows_grid.append(
                {
                    "cloud_band": cb_i,
                    "cloud_label": cb_lbl,
                    "day_period": dp_i,
                    "period_label": dp_lbl,
                    "sample_count": 0,
                    "median_ratio": np.nan,
                    "factor": 1.0,
                    "is_empirical": False,
                }
            )
    empty_df = pd.DataFrame(rows_grid)
    empty_meta: Dict[str, object] = {
        "active_cells": 0,
        "total_cells": 9,
        "clean_hours": 0,
        "min_samples": int(min_samples_per_cell),
        "overall_realization_pct": np.nan,
        "mae_mw": np.nan,
        "note": f"Biriken temiz GES snapshot saati henüz yetersiz (hücre eşiği ≥ {int(min_samples_per_cell)} sa)",
    }
    if df_matched is None or df_matched.empty or "is_unclipped_ges" not in df_matched.columns:
        return empty_df, empty_meta

    clean = df_matched.loc[df_matched["is_unclipped_ges"].fillna(False).astype(bool)].copy()
    if clean.empty:
        return empty_df, empty_meta

    ts_col = "target_dt" if "target_dt" in clean.columns else ("Timestamp" if "Timestamp" in clean.columns else "target_ts")
    ts_s = pd.to_datetime(clean[ts_col], errors="coerce")
    clean = clean.loc[ts_s.notna()].copy()
    if clean.empty:
        return empty_df, empty_meta

    base_col = "phys_base_mw" if ("phys_base_mw" in clean.columns and clean["phys_base_mw"].notna().any()) else "pred_ges_pot_mwh"
    pred_base = pd.to_numeric(clean[base_col], errors="coerce").to_numpy(dtype=float)
    act_ges = pd.to_numeric(clean["actual_ges_mwh"], errors="coerce").to_numpy(dtype=float)
    cloud = pd.to_numeric(clean.get("cloud_pct", pd.Series(50.0, index=clean.index)), errors="coerce").to_numpy(dtype=float)
    hours = pd.to_datetime(clean[ts_col], errors="coerce").dt.hour.to_numpy(dtype=int)

    valid = np.isfinite(pred_base) & (pred_base >= 5.0) & np.isfinite(act_ges) & (act_ges >= 1.0)
    if not valid.any():
        return empty_df, empty_meta

    pred_base = pred_base[valid]
    act_ges = act_ges[valid]
    ratios = act_ges / pred_base
    cb_arr = _cloud_band_index(cloud[valid])
    dp_arr = _day_period_index(hours[valid])

    lo_b, hi_b = SOLAR_MOS_FACTOR_BOUNDS
    active_cells = 0
    out_rows = []
    for cb_i, cb_lbl in enumerate(CLOUD_BAND_LABELS):
        for dp_i, dp_lbl in enumerate(DAY_PERIOD_LABELS):
            m = (cb_arr == cb_i) & (dp_arr == dp_i)
            cnt = int(m.sum())
            if cnt >= int(min_samples_per_cell):
                med_r = float(np.median(ratios[m]))
                fac = round(float(np.clip(med_r, lo_b, hi_b)), 3)
                is_emp = True
                active_cells += 1
            else:
                med_r = round(float(np.median(ratios[m])), 3) if cnt > 0 else np.nan
                fac = 1.0
                is_emp = False
            out_rows.append(
                {
                    "cloud_band": cb_i,
                    "cloud_label": cb_lbl,
                    "day_period": dp_i,
                    "period_label": dp_lbl,
                    "sample_count": cnt,
                    "median_ratio": round(med_r, 3) if pd.notna(med_r) else np.nan,
                    "factor": fac,
                    "is_empirical": is_emp,
                }
            )

    # Enerji-ağırlıklı gerçekleşme oranı (Σ Gerçek / Σ Tahmin)
    sum_pred = float(np.sum(pred_base))
    sum_act = float(np.sum(act_ges))
    real_pct = round((sum_act / sum_pred) * 100.0, 1) if sum_pred > 1e-6 else np.nan
    mae_mw = round(float(np.mean(np.abs(pred_base - act_ges))), 2)

    meta: Dict[str, object] = {
        "active_cells": active_cells,
        "total_cells": 9,
        "clean_hours": int(len(pred_base)),
        "min_samples": int(min_samples_per_cell),
        "overall_realization_pct": real_pct,
        "mae_mw": mae_mw,
        "note": (
            f"Snapshot Solar MOS: {active_cells}/9 hücre aktif ({len(pred_base)} kısıntısız temiz saat · "
            f"enerji-ağırlıklı gerçekleşme %{real_pct:.1f})"
            if active_cells > 0
            else f"Snapshot Solar MOS birikiyor ({len(pred_base)} temiz saat · hücre eşiği ≥ {int(min_samples_per_cell)} sa)"
        ),
    }
    return pd.DataFrame(out_rows), meta


def apply_solar_mos_correction(
    df_ges: pd.DataFrame,
    mos_matrix_df: Optional[pd.DataFrame],
) -> pd.DataFrame:
    """Empirik Solar MOS matrisini (`is_empirical == True` hücreler) saatlik GES potansiyeline uygular."""
    if df_ges is None or df_ges.empty:
        return df_ges
    out = df_ges.copy()
    out["ges_pot_raw_mw"] = out["ges_pot_mw"].astype(float)
    out["mos_factor"] = 1.0
    if mos_matrix_df is None or mos_matrix_df.empty or not mos_matrix_df["is_empirical"].any():
        return out

    fac_map = {
        (int(r["cloud_band"]), int(r["day_period"])): float(r["factor"])
        for _, r in mos_matrix_df.iterrows()
        if bool(r.get("is_empirical"))
    }
    if not fac_map:
        return out

    ts_s = pd.to_datetime(out["Timestamp"], errors="coerce")
    hours = ts_s.dt.hour.fillna(12).to_numpy(dtype=int)
    clouds = pd.to_numeric(out.get("cloud_pct", pd.Series(50.0, index=out.index)), errors="coerce").to_numpy(dtype=float)
    cb = _cloud_band_index(clouds)
    dp = _day_period_index(hours)

    factors = np.array([fac_map.get((int(c), int(d)), 1.0) for c, d in zip(cb, dp)], dtype=float)
    out["mos_factor"] = np.round(factors, 3)
    out["ges_pot_mw"] = np.round(np.clip(out["ges_pot_raw_mw"].to_numpy(dtype=float) * factors, 0.0, SAROS_GES_AC_LIMIT_MW), 2)
    if "ges_dm1_mw" in out.columns and "ges_ana_mw" in out.columns:
        raw_sum = np.maximum(1e-6, out["ges_pot_raw_mw"].to_numpy(dtype=float))
        scale = np.where(out["ges_pot_raw_mw"].to_numpy(dtype=float) > 0.01, out["ges_pot_mw"].to_numpy(dtype=float) / raw_sum, 1.0)
        out["ges_dm1_mw"] = np.round(out["ges_dm1_mw"].to_numpy(dtype=float) * scale, 2)
        out["ges_ana_mw"] = np.round(out["ges_ana_mw"].to_numpy(dtype=float) * scale, 2)
    return out


def _file_sig_ns(path: str) -> Tuple[int, int]:
    try:
        st = os.stat(path) if path and os.path.exists(path) else None
        return (int(st.st_mtime_ns), int(st.st_size)) if st else (0, 0)
    except OSError:
        return (0, 0)


@safe_cache_data(max_entries=8, show_spinner=False)
def _get_saros_solar_mos_cached(
    db_path_str: str,
    db_sig: Tuple[int, int],
    wal_sig: Tuple[int, int],
    epias_sig: Tuple[int, int],
    curt_sig: Tuple[int, int],
    days_back: int = 120,
    min_samples_per_cell: int = SOLAR_MOS_MIN_SAMPLES,
) -> Tuple[pd.DataFrame, Dict[str, object]]:
    _ = (db_sig, wal_sig, epias_sig, curt_sig)
    from pathlib import Path
    from config.data_paths import oku_ortak
    from calculators.hourly_availability import _yat_hour_flags
    from loaders.metadata_loader import load_curtailment_intervals
    from repositories.forecast_snapshot_repo import list_solar_calibration_snapshots
    from services.hourly_availability_service import _load_epias_hourly_for_plant_cached

    db_arg = Path(db_path_str) if db_path_str else None
    df_snaps = list_solar_calibration_snapshots("9 - Saros WPP", days_back=days_back, db_path=db_arg)
    if df_snaps is None or df_snaps.empty:
        return compute_solar_snapshot_mos_matrix(pd.DataFrame(), min_samples_per_cell=min_samples_per_cell)

    ep_path = str(oku_ortak("epias_realtime_generation.parquet"))
    if not os.path.exists(ep_path):
        return compute_solar_snapshot_mos_matrix(pd.DataFrame(), min_samples_per_cell=min_samples_per_cell)
    st_ep = os.stat(ep_path)
    df_ep = _load_epias_hourly_for_plant_cached("9 - Saros WPP", ep_path, int(st_ep.st_mtime_ns), int(st_ep.st_size))
    if df_ep is None or df_ep.empty or "Gerç. Güneş (MWh)" not in df_ep.columns:
        return compute_solar_snapshot_mos_matrix(pd.DataFrame(), min_samples_per_cell=min_samples_per_cell)

    sn = df_snaps.copy()
    sn["target_dt"] = pd.to_datetime(sn["target_ts"], errors="coerce").dt.floor("h")
    sn = sn.dropna(subset=["target_dt"])
    # Aynı hedef saatin 6 kez sayılmaması için 24 saate en yakın (GÖP ufkuna uygun) tek snapshot tutulur
    sn["_h_dist"] = (pd.to_numeric(sn["horizon_hours"], errors="coerce").fillna(24) - 24).abs()
    sn = sn.sort_values(["target_dt", "_h_dist", "run_ts"]).drop_duplicates(subset=["target_dt"], keep="first")

    ep = df_ep.copy()
    ep["Timestamp"] = pd.to_datetime(ep["Timestamp"], errors="coerce").dt.floor("h")
    m = sn.merge(ep, left_on="target_dt", right_on="Timestamp", how="inner")
    if m.empty:
        return compute_solar_snapshot_mos_matrix(pd.DataFrame(), min_samples_per_cell=min_samples_per_cell)

    try:
        curt_ivs = load_curtailment_intervals("9 - Saros WPP")
        is_yat = _yat_hour_flags(m["target_dt"], curt_ivs) if curt_ivs else np.zeros(len(m), dtype=bool)
    except Exception:
        is_yat = np.zeros(len(m), dtype=bool)

    # Salınım koruması: GTI + sıcaklık + kaydedilen PR üzerinden Katman-1 fiziksel tabanı yeniden üret
    gti_v = pd.to_numeric(m["gti_wm2"], errors="coerce").to_numpy(dtype=float)
    tmp_v = pd.to_numeric(m["temp_c"], errors="coerce").fillna(20.0).to_numpy(dtype=float)
    pr_v = pd.to_numeric(m["ges_pr_used"], errors="coerce").fillna(DEFAULT_PR).to_numpy(dtype=float)
    pred_v = pd.to_numeric(m["pred_ges_pot_mwh"], errors="coerce").to_numpy(dtype=float)
    has_gti = np.isfinite(gti_v) & (gti_v >= 5.0)
    phys_base = np.where(
        has_gti,
        compute_pv_ac_power_mw(gti_v, tmp_v, dc_mwp=SAROS_GES_TOTAL_DC_MWP, ac_limit_mw=SAROS_GES_AC_LIMIT_MW, pr=1.0) * pr_v,
        pred_v,
    )
    phys_base = np.clip(phys_base, 0.0, SAROS_GES_AC_LIMIT_MW)
    m["phys_base_mw"] = phys_base
    m["actual_ges_mwh"] = pd.to_numeric(m["Gerç. Güneş (MWh)"], errors="coerce")

    cls = classify_unclipped_ges_hours(
        actual_res_mw=pd.to_numeric(m["Gerç. Rüzgâr (MWh)"], errors="coerce").to_numpy(dtype=float),
        actual_ges_mw=m["actual_ges_mwh"].to_numpy(dtype=float),
        actual_total_mw=pd.to_numeric(m["Gerç. Üretim (MWh)"], errors="coerce").to_numpy(dtype=float),
        pred_ges_pot_mw=phys_base,
        is_yat=is_yat,
        gti_wm2=gti_v,
    )
    m["is_unclipped_ges"] = cls["is_unclipped_ges"]
    return compute_solar_snapshot_mos_matrix(m, min_samples_per_cell=min_samples_per_cell)


def get_saros_solar_mos_calibration(
    days_back: int = 120,
    db_path=None,
    min_samples_per_cell: int = SOLAR_MOS_MIN_SAMPLES,
) -> Tuple[pd.DataFrame, Dict[str, object]]:
    """Biriken snapshot verisinden düşük-RES kısıntısız GES Solar MOS matrisini (mtime önbellekli) döner."""
    try:
        from config.data_paths import oku_ortak
        from repositories.forecast_snapshot_repo import SNAPSHOT_DB_PATH

        target_db = str(db_path) if db_path is not None else str(SNAPSHOT_DB_PATH)
        ep_path = str(oku_ortak("epias_realtime_generation.parquet"))
        curt_path = str(oku_ortak("curtailment_intervals.parquet"))
        return _get_saros_solar_mos_cached(
            db_path_str=target_db,
            db_sig=_file_sig_ns(target_db),
            wal_sig=_file_sig_ns(target_db + "-wal"),
            epias_sig=_file_sig_ns(ep_path),
            curt_sig=_file_sig_ns(curt_path),
            days_back=int(days_back),
            min_samples_per_cell=int(min_samples_per_cell),
        )
    except Exception as exc:
        logger.debug("Saros Snapshot Solar MOS kalibrasyonu atlandı: %s", exc)
        return compute_solar_snapshot_mos_matrix(pd.DataFrame(), min_samples_per_cell=min_samples_per_cell)


def is_saros_plant(plant_id: str) -> bool:
    """Seçili santralin Saros hibrit santrali olup olmadığını döner."""
    return "saros" in str(plant_id or "").lower()


def _resolve_ssl_verify():
    """Projenin merkezi SSL yapılandırmasını (`config.settings` + `REQUESTS_CA_BUNDLE`) döner."""
    try:
        from config.settings import settings

        ssl_verify = getattr(settings, "ssl_verify", True)
    except Exception:
        ssl_verify = True
    ca_bundle = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("CURL_CA_BUNDLE")
    if ca_bundle and os.path.exists(ca_bundle):
        return ca_bundle
    return ssl_verify


def compute_pv_ac_power_mw(
    gti_wm2: np.ndarray,
    temp_amb_c: np.ndarray,
    dc_mwp: float = SAROS_GES_TOTAL_DC_MWP,
    ac_limit_mw: float = SAROS_GES_AC_LIMIT_MW,
    pr: float = DEFAULT_PR,
    noct_c: float = PANEL_NOCT_C,
    temp_coeff: float = PANEL_TEMP_COEFF_PER_C,
) -> np.ndarray:
    """
    Eğik yüzey ışınımı (GTI, W/m²) ve ortam sıcaklığından (`temp_amb_c`)
    Phono Solar PS555M8H-24/TH termal modeliyle saatlik inverter çıkışı AC gücünü (MW) hesaplar.
    """
    g = np.clip(np.asarray(gti_wm2, dtype=np.float64), 0.0, 1400.0)
    t_amb = np.where(np.isfinite(temp_amb_c), np.asarray(temp_amb_c, dtype=np.float64), 20.0)
    # Hücre sıcaklığı: T_cell = T_amb + ((NOCT - 20) / 800) * G_poa
    t_cell = t_amb + ((float(noct_c) - 20.0) / 800.0) * g
    temp_factor = np.clip(1.0 + float(temp_coeff) * (t_cell - 25.0), 0.70, 1.12)
    p_dc = float(dc_mwp) * (g / 1000.0) * temp_factor * float(pr)
    p_ac = np.clip(p_dc, 0.0, float(ac_limit_mw))
    # Gece / çok düşük ışınım eşiği (< 5 W/m² -> 0 MW inverter başlangıç eşiği)
    return np.where(g < 5.0, 0.0, p_ac)


def apply_hybrid_res_priority_dispatch(
    res_mw: np.ndarray,
    ges_pot_mw: np.ndarray,
    license_limit_mw: float = SAROS_HYBRID_LICENSE_MW,
) -> Dict[str, np.ndarray]:
    """
    RES öncelikli hibrit santral lisans tavanı (143.5 MW) dağıtımı:
      - RES üretimi öncelikli olarak şebekeye verilir.
      - Kalan boşluk kadar GES şebekeye verilebilir (`ges_export_mw`).
      - Boşluk yetmezse fazla GES potansiyeli lisans kırpılmasına (`ges_clipped_mw`) gider.
    """
    r = np.clip(np.asarray(res_mw, dtype=np.float64), 0.0, None)
    g = np.clip(np.asarray(ges_pot_mw, dtype=np.float64), 0.0, None)
    cap = float(license_limit_mw)
    headroom = np.maximum(0.0, cap - r)
    ges_export = np.minimum(g, headroom)
    ges_clipped = np.maximum(0.0, g - ges_export)
    hybrid_total = np.minimum(cap, r + ges_export)
    return {
        "res_mw": np.round(r, 2),
        "ges_pot_mw": np.round(g, 2),
        "ges_export_mw": np.round(ges_export, 2),
        "ges_clipped_mw": np.round(ges_clipped, 2),
        "hybrid_total_mw": np.round(hybrid_total, 2),
    }


def _fetch_open_meteo_gti_single(
    lat: float,
    lon: float,
    tilt_deg: float,
    azimuth_deg: float,
    forecast_days: Optional[int] = None,
    past_days: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> pd.DataFrame:
    """Open-Meteo Forecast veya Archive API'den saatlik GTI, GHI, bulutluluk ve sıcaklık çeker."""
    if start_date and end_date:
        url = "https://archive-api.open-meteo.com/v1/archive"
        params = {
            "latitude": lat,
            "longitude": lon,
            "start_date": start_date,
            "end_date": end_date,
            "hourly": "global_tilted_irradiance,shortwave_radiation,temperature_2m,cloud_cover",
            "tilt": tilt_deg,
            "azimuth": azimuth_deg,
            "timezone": "Europe/Istanbul",
        }
    else:
        url = "https://api.open-meteo.com/v1/forecast"
        params = {
            "latitude": lat,
            "longitude": lon,
            "forecast_days": int(max(1, min(16, forecast_days or 7))),
            "hourly": "global_tilted_irradiance,shortwave_radiation,temperature_2m,cloud_cover",
            "tilt": tilt_deg,
            "azimuth": azimuth_deg,
            "timezone": "Europe/Istanbul",
        }
        if past_days is not None and int(past_days) > 0:
            params["past_days"] = int(min(92, int(past_days)))

    resp = requests.get(url, params=params, timeout=(6, 15), verify=_resolve_ssl_verify())
    resp.raise_for_status()
    payload = resp.json() or {}
    hr = payload.get("hourly") or {}
    times = hr.get("time") or []
    if not times:
        return pd.DataFrame()
    return pd.DataFrame(
        {
            "Timestamp": pd.to_datetime(pd.Series(times), errors="coerce"),
            "gti_wm2": pd.to_numeric(pd.Series(hr.get("global_tilted_irradiance", [])), errors="coerce").fillna(0.0),
            "ghi_wm2": pd.to_numeric(pd.Series(hr.get("shortwave_radiation", [])), errors="coerce").fillna(0.0),
            "temp_c": pd.to_numeric(pd.Series(hr.get("temperature_2m", [])), errors="coerce").fillna(20.0),
            "cloud_pct": pd.to_numeric(pd.Series(hr.get("cloud_cover", [])), errors="coerce").fillna(0.0),
        }
    ).dropna(subset=["Timestamp"])


def _combine_saros_dm_gti(
    df_dm1: pd.DataFrame,
    df_ana: pd.DataFrame,
    pr: float = DEFAULT_PR,
) -> pd.DataFrame:
    """
    DM-1 (Tali TM, 20.50 MWp) ve DM-2..5 (Ana Trafo, 73.45 MWp) ışınımlarını
    ayrı ayrı hesaplayıp 84.76 MW AC inverter tavanında toplar.
    """
    dc_1 = float(SAROS_GES_SITES[0]["dc_mwp"])
    dc_2 = float(SAROS_GES_SITES[1]["dc_mwp"])
    dc_tot = dc_1 + dc_2
    w1, w2 = dc_1 / dc_tot, dc_2 / dc_tot
    ac_1 = SAROS_GES_AC_LIMIT_MW * w1
    ac_2 = SAROS_GES_AC_LIMIT_MW * w2

    if df_dm1.empty and df_ana.empty:
        return pd.DataFrame()
    if df_ana.empty:
        base = df_dm1.copy()
        p_tot = compute_pv_ac_power_mw(
            base["gti_wm2"].to_numpy(), base["temp_c"].to_numpy(),
            dc_mwp=dc_tot, ac_limit_mw=SAROS_GES_AC_LIMIT_MW, pr=pr,
        )
        base["ges_dm1_mw"] = np.round(p_tot * w1, 2)
        base["ges_ana_mw"] = np.round(p_tot * w2, 2)
        base["ges_pot_mw"] = np.round(p_tot, 2)
        return base

    m = df_dm1.merge(df_ana, on="Timestamp", how="inner", suffixes=("_1", "_2"))
    if m.empty:
        return pd.DataFrame()

    p_1 = compute_pv_ac_power_mw(m["gti_wm2_1"].to_numpy(), m["temp_c_1"].to_numpy(), dc_mwp=dc_1, ac_limit_mw=ac_1, pr=pr)
    p_2 = compute_pv_ac_power_mw(m["gti_wm2_2"].to_numpy(), m["temp_c_2"].to_numpy(), dc_mwp=dc_2, ac_limit_mw=ac_2, pr=pr)
    p_tot = np.clip(p_1 + p_2, 0.0, SAROS_GES_AC_LIMIT_MW)

    return pd.DataFrame(
        {
            "Timestamp": m["Timestamp"],
            "gti_wm2": np.round(m["gti_wm2_1"] * w1 + m["gti_wm2_2"] * w2, 1),
            "ghi_wm2": np.round(m["ghi_wm2_1"] * w1 + m["ghi_wm2_2"] * w2, 1),
            "temp_c": np.round(m["temp_c_1"] * w1 + m["temp_c_2"] * w2, 1),
            "cloud_pct": np.round(m["cloud_pct_1"] * w1 + m["cloud_pct_2"] * w2, 1),
            "ges_dm1_mw": np.round(p_1, 2),
            "ges_ana_mw": np.round(p_2, 2),
            "ges_pot_mw": np.round(p_tot, 2),
        }
    )


# Geriye dönük takma ad
_combine_saros_ab_gti = _combine_saros_dm_gti


_SAROS_GES_PR_CAL_DISK_TTL_SEC = 86400  # 24 saat kalibrasyon disk kilidi
_SAROS_GES_SLOT_HOUR = 9
_SAROS_GES_SLOT_MINUTE = 30


def _saros_ges_pr_cal_cache_path(tilt_deg: float) -> str:
    """Saros GES PR kalibrasyon disk dosyasının yolunu döner."""
    fname = f"saros_ges_pr_cal_t{int(round(float(tilt_deg)))}.json"
    rel = os.path.join("cache", fname)
    try:
        from config.data_paths import oku_ortak

        return str(oku_ortak(rel))
    except Exception:
        return os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "ortak", "cache", fname)


def _is_before_ges_slot(now: Optional[datetime.datetime] = None) -> bool:
    """Saat bugün 09:30 öncesi mi? (09:30 öncesi disk koruma kapısı)"""
    now_dt = now or datetime.datetime.now()
    return now_dt < now_dt.replace(
        hour=_SAROS_GES_SLOT_HOUR, minute=_SAROS_GES_SLOT_MINUTE, second=0, microsecond=0
    )


def _saros_ges_pr_fallback(note: Optional[str] = None) -> Dict[str, object]:
    return {
        "pr": DEFAULT_PR,
        "calibrated": False,
        "sample_hours": 0,
        "mae_mw": None,
        "note": note or f"Fiziksel standart PR ({DEFAULT_PR:.2f}) kullanıldı (doğrudan GTI + panel fiziği)",
    }


def _read_saros_ges_pr_cal_disk(tilt_deg: float) -> Tuple[Optional[Dict[str, object]], Optional[float]]:
    """Kalibrasyon disk önbelleğini okur; (kalibrasyon, yaş_sn) döner; ağ çağrısı yapmaz."""
    path = _saros_ges_pr_cal_cache_path(tilt_deg)
    if not path or not os.path.exists(path):
        return None, None
    try:
        import json

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or data.get("pr") is None:
            return None, None
        age_sec = max(0.0, _time.time() - os.path.getmtime(path))
        return data, age_sec
    except Exception as exc:
        logger.debug("Saros GES PR kalibrasyon disk önbelleği okunamadı (%s): %s", path, exc)
        return None, None


def _write_saros_ges_pr_cal_disk(tilt_deg: float, cal: Dict[str, object]) -> None:
    """Kalibrasyon sonucunu 24 sa TTL'li disk önbelleğine atomik yazar."""
    if not isinstance(cal, dict) or cal.get("pr") is None:
        return
    path = _saros_ges_pr_cal_cache_path(tilt_deg)
    try:
        import json

        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp_path = f"{path}.tmp.{os.getpid()}"
        payload = dict(cal)
        payload["tilt_deg"] = float(tilt_deg)
        payload["saved_at"] = datetime.datetime.now().isoformat(timespec="seconds")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception as exc:
        logger.debug("Saros GES PR kalibrasyon disk önbelleği yazılamadı (%s): %s", path, exc)


def _invalidate_saros_ges_pr_cal_disk(tilt_deg: float) -> None:
    """Manuel/09:30 zorunlu yenilemede kalibrasyon disk önbelleğini geçersiz kılar."""
    try:
        path = _saros_ges_pr_cal_cache_path(tilt_deg)
        if path and os.path.exists(path):
            os.remove(path)
    except Exception as exc:
        logger.debug("Saros GES PR kalibrasyon disk önbelleği silinemedi: %s", exc)


def _load_saros_ges_pr_cal_for_cache(tilt_deg: float) -> Dict[str, object]:
    """Tahmin disk önbelleği dönüşünde ağ çağrısı yapmadan kalibrasyon bilgisini hazırlar."""
    disk_cal, disk_age = _read_saros_ges_pr_cal_disk(tilt_deg)
    if disk_cal is not None:
        out = dict(disk_cal)
        out["from_disk_cache"] = True
        if disk_age is not None:
            out["cache_age_min"] = round(disk_age / 60.0, 0)
        return out
    out = _saros_ges_pr_fallback()
    out["from_disk_cache"] = False
    return out


def _compute_saros_ges_pr_live(tilt_deg: float) -> Dict[str, object]:
    """PR kalibrasyonunu Open-Meteo Archive + EPİAŞ verisinden canlı hesaplar."""
    fallback = _saros_ges_pr_fallback()
    try:
        from config.data_paths import oku_ortak
        from loaders.metadata_loader import load_curtailment_intervals
        from calculators.hourly_availability import _yat_hour_flags
        from services.hourly_availability_service import _load_epias_hourly_for_plant_cached

        ep_path = str(oku_ortak("epias_realtime_generation.parquet"))
        if not os.path.exists(ep_path):
            return fallback
        st_ep = os.stat(ep_path)
        df_ep = _load_epias_hourly_for_plant_cached("9 - Saros WPP", ep_path, int(st_ep.st_mtime_ns), int(st_ep.st_size))
        if df_ep is None or df_ep.empty or "Gerç. Güneş (MWh)" not in df_ep.columns:
            return fallback

        df_ep["Timestamp"] = pd.to_datetime(df_ep["Timestamp"], errors="coerce")
        max_dt = df_ep["Timestamp"].max()
        if pd.isna(max_dt):
            return fallback
        end_d = (max_dt - pd.Timedelta(days=5)).date()
        start_d = (max_dt - pd.Timedelta(days=50)).date()

        sub = df_ep.loc[
            (df_ep["Timestamp"].dt.date >= start_d)
            & (df_ep["Timestamp"].dt.date <= end_d)
            & (df_ep["Gerç. Güneş (MWh)"] >= 5.0)
            & (
                (df_ep["Gerç. Rüzgâr (MWh)"] <= UNCLIPPED_MAX_RES_MW)
                | (df_ep["Gerç. Üretim (MWh)"] < UNCLIPPED_MAX_TOTAL_MW)
            )
        ].copy()
        if len(sub) < 15:
            return fallback

        # Resmi YAT / Enerji Ticaret / SKA kısıntı saatlerini de dışla
        try:
            curt_ivs = load_curtailment_intervals("9 - Saros WPP")
            if curt_ivs:
                is_curt = _yat_hour_flags(sub["Timestamp"], curt_ivs)
                sub = sub.loc[~is_curt].copy()
        except Exception:
            pass
        if len(sub) < 12:
            return fallback

        s_str, e_str = start_d.strftime("%Y-%m-%d"), end_d.strftime("%Y-%m-%d")
        df_1 = _fetch_open_meteo_gti_single(
            float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
            tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=s_str, end_date=e_str,
        )
        df_2 = _fetch_open_meteo_gti_single(
            float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
            tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=s_str, end_date=e_str,
        )
        df_base = _combine_saros_dm_gti(df_1, df_2, pr=1.0)
        if df_base.empty:
            return fallback

        m = sub.merge(df_base, on="Timestamp", how="inner")
        # Sıkı düşük-RES kısıntısız kontrolü: RES <= 55 MW veya (Toplam < 115 MW & RES + teorik GES < 130 MW)
        low_res_clean = (m["Gerç. Rüzgâr (MWh)"] <= UNCLIPPED_MAX_RES_MW) | (
            (m["Gerç. Üretim (MWh)"] < UNCLIPPED_MAX_TOTAL_MW)
            & ((m["Gerç. Rüzgâr (MWh)"] + m["ges_pot_mw"] * DEFAULT_PR) < UNCLIPPED_MAX_SUM_POT_MW)
        )
        m_clean = m.loc[low_res_clean & (m["gti_wm2"] >= 250.0) & (m["cloud_pct"] <= 30.0) & (m["ges_pot_mw"] > 8.0)]
        if len(m_clean) < 10:
            m_clean = m.loc[low_res_clean & (m["gti_wm2"] >= 180.0) & (m["ges_pot_mw"] > 8.0)]
        if len(m_clean) < 10:
            return fallback

        # Kısıntısız düşük-RES saatler sıkı temizlendiği için yansız medyan (Q50) kullanılır
        ratios = m_clean["Gerç. Güneş (MWh)"].to_numpy(dtype=float) / m_clean["ges_pot_mw"].to_numpy(dtype=float)
        ratios = ratios[np.isfinite(ratios) & (ratios >= 0.40) & (ratios <= 1.20)]
        if len(ratios) < 8:
            return fallback
        pr_est = float(np.clip(np.percentile(ratios, 50), 0.70, 0.94))
        pred = np.clip(m_clean["ges_pot_mw"].to_numpy(dtype=float) * pr_est, 0.0, SAROS_GES_AC_LIMIT_MW)
        mae = float(np.mean(np.abs(pred - m_clean["Gerç. Güneş (MWh)"].to_numpy(dtype=float))))
        return {
            "pr": round(pr_est, 3),
            "calibrated": True,
            "sample_hours": int(len(m_clean)),
            "mae_mw": round(mae, 2),
            "note": (
                f"Katman 1 (Fiziksel PR): Son 45 günün düşük-RES kısıntısız {len(m_clean)} açık saatinden "
                f"(RES ≤ 55 MW / Toplam < 115 MW, YAT dışı, Q50 medyan) kalibre edildi (PR={pr_est:.2f}, MAE={mae:.1f} MW)"
            ),
        }
    except Exception as exc:
        logger.debug("Saros GES PR kalibrasyonu atlandı, fiziksel PR kullanılıyor: %s", exc)
        return fallback


@safe_cache_data(ttl=21600, max_entries=4, show_spinner=False)
def calibrate_saros_ges_pr_cached(
    tilt_deg: float = DEFAULT_TILT_DEG,
    force_refresh: bool = False,
) -> Dict[str, object]:
    """
    Son 45 günün KESİNLİKLE kırpılmamış (`Toplam < 110 MW`, resmi YAT/Curtailment dışı,
    açık gökyüzü `Bulut <= %30`, `GTI >= 250 W/m²`) EPİAŞ saatlerinden yalnızca saha kayıp
    katsayısını (`PR`) kalibre eder.
    RES önceliğiyle kırpılmış veya kısıntılı saatler eğitime asla alınmaz.
    Ağ/API erişilemezse güvenli fiziksel standart `DEFAULT_PR = 0.84` döner.

    Kota kilidi: Sonuç 24 saatlik disk dosyasında (`cache/saros_ges_pr_cal_t{tilt}.json`)
    tutulur; taze disk kalibrasyonu varsa veya saat 09:30 öncesiyse Open-Meteo Archive'a
    hiç istek atılmaz. `force_refresh=True` yalnızca manuel/09:30 yenilemesinde canlı çalışır.
    """
    tilt_val = float(tilt_deg)
    if force_refresh:
        _invalidate_saros_ges_pr_cal_disk(tilt_val)
    else:
        disk_cal, disk_age = _read_saros_ges_pr_cal_disk(tilt_val)
        if disk_cal is not None and disk_age is not None:
            if disk_age < _SAROS_GES_PR_CAL_DISK_TTL_SEC or _is_before_ges_slot():
                out = dict(disk_cal)
                out["from_disk_cache"] = True
                out["cache_age_min"] = round(disk_age / 60.0, 0)
                return out
        if disk_cal is None and _is_before_ges_slot():
            # 09:30 öncesi disk kalibrasyonu yoksa Archive kotasını harcama; fiziksel PR ile devam et
            out = _saros_ges_pr_fallback(
                "09:30 öncesi disk GES PR kalibrasyonu bulunamadı; Open-Meteo Archive kotası korundu."
            )
            out["from_disk_cache"] = False
            out["before_slot_fallback"] = True
            return out

    result = _compute_saros_ges_pr_live(tilt_val)
    _write_saros_ges_pr_cal_disk(tilt_val, result)
    out = dict(result)
    out["from_disk_cache"] = False
    return out


def get_saros_ges_pr_calibration(
    tilt_deg: float = DEFAULT_TILT_DEG,
    allow_live: bool = True,
    force_refresh: bool = False,
) -> Dict[str, object]:
    """GES PR kalibrasyonunu döner.

    - `allow_live=False`: yalnızca disk önbelleğini okur; asla Archive API'ye çıkmaz (UI render).
    - `allow_live=True`: disk 24 sa kilidi + 09:30 öncesi kapısıyla `calibrate_saros_ges_pr_cached`.
    - `force_refresh=True` + `allow_live=True`: disk önbelleğini silip canlı kalibrasyonu zorlar
      (yalnızca açık kullanıcı butonu / 09:30 snapshot).
    """
    tilt_val = float(tilt_deg)
    if allow_live:
        if force_refresh:
            _invalidate_saros_ges_pr_cal_disk(tilt_val)
            try:
                if hasattr(calibrate_saros_ges_pr_cached, "clear"):
                    calibrate_saros_ges_pr_cached.clear()
            except Exception:
                pass
        try:
            return dict(
                calibrate_saros_ges_pr_cached(tilt_deg=tilt_val, force_refresh=bool(force_refresh))
            )
        except TypeError:
            return dict(calibrate_saros_ges_pr_cached(tilt_deg=tilt_val))
    disk_cal, disk_age = _read_saros_ges_pr_cal_disk(tilt_val)
    if disk_cal is not None:
        out = dict(disk_cal)
        out["from_disk_cache"] = True
        if disk_age is not None:
            out["cache_age_min"] = round(disk_age / 60.0, 0)
            if disk_age >= _SAROS_GES_PR_CAL_DISK_TTL_SEC and not _is_before_ges_slot():
                out["stale_disk_cache"] = True
        return out
    out = _saros_ges_pr_fallback(
        "GES PR kalibrasyonu henüz üretilmedi (canlı Open-Meteo Archive çağrısı için ♻️ GES Kalibrasyonunu Yenile butonuna basın)."
    )
    out["from_disk_cache"] = False
    return out


def _saros_ges_cache_path(
    days: int,
    tilt_deg: float,
    apply_snapshot_mos: bool,
) -> str:
    """Saros GES saatlik tahmininin kalıcı disk önbellek yolunu döner."""
    fname = f"saros_ges_forecast_cache_d{int(days)}_t{int(round(float(tilt_deg)))}_mos{int(bool(apply_snapshot_mos))}.parquet"
    try:
        from config.data_paths import oku_ortak

        return str(oku_ortak(fname))
    except Exception:
        return os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "ortak", fname)


def _read_ges_disk_cache(
    days: int,
    tilt_deg: float,
    apply_snapshot_mos: bool,
) -> Tuple[pd.DataFrame, Optional[str], Optional[float]]:
    """Diskteki kayıtlı Saros GES önbelleğini okur; (df, 'GG.AA.YYYY SS:DD', yas_dk) döner."""
    cand_paths = [_saros_ges_cache_path(days, tilt_deg, apply_snapshot_mos)]
    if int(days) < 7:
        cand_paths.append(_saros_ges_cache_path(7, tilt_deg, apply_snapshot_mos))
    for path in cand_paths:
        if not path or not os.path.exists(path):
            continue
        try:
            df_c = pd.read_parquet(path)
            if df_c is not None and not df_c.empty and "Timestamp" in df_c.columns:
                df_c["Timestamp"] = pd.to_datetime(df_c["Timestamp"], errors="coerce")
                mtime = os.path.getmtime(path)
                ts_str = pd.Timestamp.fromtimestamp(mtime).strftime("%d.%m.%Y %H:%M")
                age_min = max(0.0, (_time.time() - mtime) / 60.0)
                return df_c, ts_str, round(age_min, 0)
        except Exception as ex_c:
            logger.debug("Saros GES disk önbelleği okunamadı (%s): %s", path, ex_c)
    return pd.DataFrame(), None, None


def _write_ges_disk_cache(df_out: pd.DataFrame, path: str) -> None:
    """Geçerli Saros GES tahminini atomik olarak diske kaydeder."""
    if df_out is None or df_out.empty or not path:
        return
    try:
        from infrastructure.parquet_store import save_parquet_atomic

        save_parquet_atomic(df_out, path)
    except Exception as ex_w:
        logger.debug("Saros GES disk önbelleği yazılamadı (%s): %s", path, ex_w)


_SAROS_GES_DISK_CACHE_TTL_SEC = 86400  # 24 saat kota kilidi (günde 1 kez 09:30 çekimi)


def _slice_ges_days(df: pd.DataFrame, days: int) -> pd.DataFrame:
    """7 günlük GES disk önbelleğinden istenen `days` kadar günü (ilk günden itibaren) dilimler."""
    if df is None or df.empty:
        return df
    try:
        req_days = int(days)
    except (TypeError, ValueError):
        req_days = 7
    if req_days <= 0 or req_days >= 7:
        return df
    if "Timestamp" in df.columns:
        t = pd.to_datetime(df["Timestamp"], errors="coerce")
        if t.notna().any():
            end_excl = t.min().normalize() + pd.Timedelta(days=req_days)
            out = df.loc[t < end_excl].reset_index(drop=True)
            if not out.empty:
                return out
    return df.head(req_days * 24).reset_index(drop=True)


def fetch_saros_ges_forecast(
    days: int = 7,
    tilt_deg: float = DEFAULT_TILT_DEG,
    apply_snapshot_mos: bool = True,
    force_refresh: bool = False,
    allow_stale_fallback: bool = True,
) -> Tuple[pd.DataFrame, Dict[str, object]]:
    """DM-1 (Tali TM) + DM-2..5 (Ana Trafo) için 1–7 günlük saatlik GES potansiyel tahminini döner.

    RES tahminiyle aynı kalıcı mimari + 24 saat kota kilidi:
    - `force_refresh=False` iken 24 saatten taze disk önbelleği varsa Open-Meteo'ya ASLA gitmez;
      istenen `days` (1..7) 7 günlük tek disk dosyasından dilimlenir.
    - Canlı çekim 7 günlük yapılır, tek (`d7`) disk dosyasına atomik kaydedilir ve istenen
      gün sayısı kadar dilimlenmiş veri döner.
    - `force_refresh=True` (günlük 09:30 snapshot) canlı API'yi zorlar ve disk önbelleğini tazeler.
    - Open-Meteo geçici hata/kota verirse boş dönmek yerine diskteki son kayıtlı tahmini döner.
    - Boş/hatalı yanıtları önbelleğe kilitlemez.
    """
    req_days = max(1, min(7, int(days or 7)))
    api_days = 7
    tilt_val = float(tilt_deg)
    # Tek kanonik 7 günlük disk dosyası tüm days<=7 isteklerini karşılar
    cache_path = _saros_ges_cache_path(api_days, tilt_val, apply_snapshot_mos)

    def _finalize_cal(cal_obj: Dict[str, object]) -> Tuple[Dict[str, object], pd.DataFrame]:
        out = dict(cal_obj or {})
        base_fb = _saros_ges_pr_fallback()
        out.setdefault("pr", base_fb["pr"])
        out.setdefault("calibrated", base_fb["calibrated"])
        out.setdefault("sample_hours", base_fb["sample_hours"])
        out.setdefault("mae_mw", base_fb["mae_mw"])
        out.setdefault("note", base_fb["note"])
        mos_local_df = pd.DataFrame()
        mos_meta_local: Dict[str, object] = {"active_cells": 0, "clean_hours": 0, "total_cells": 9}
        if apply_snapshot_mos:
            try:
                mos_local_df, mos_meta_local = get_saros_solar_mos_calibration()
            except Exception as exc_mos:
                logger.debug("Saros Solar MOS kalibrasyonu okunamadı: %s", exc_mos)
        out["mos_active_cells"] = int(mos_meta_local.get("active_cells") or 0)
        out["mos_clean_hours"] = int(mos_meta_local.get("clean_hours") or 0)
        out["mos_note"] = str(mos_meta_local.get("note") or "")
        out.setdefault("from_cache", False)
        out.setdefault("cache_fallback", False)
        out.setdefault("cache_ts", None)
        out.setdefault("cache_age_min", None)
        out.setdefault("error_reason", None)
        return out, mos_local_df

    # 1) 24 saat kota kilidi + 09:30 öncesi disk koruma kapısı:
    #    force_refresh=False iken taze disk önbelleği varsa VEYA saat 09:30 öncesiyse
    #    kalibrasyon/GTI için Open-Meteo'ya ASLA çıkma (RES yoluyla aynı kapı).
    if not force_refresh:
        cand_paths = [_saros_ges_cache_path(req_days, tilt_val, apply_snapshot_mos)]
        if req_days < api_days:
            cand_paths.append(cache_path)
        _seen_paths: List[str] = []
        for _cp in cand_paths:
            if not _cp or _cp in _seen_paths:
                continue
            _seen_paths.append(_cp)
            if not os.path.exists(_cp):
                continue
            try:
                age_sec = max(0.0, _time.time() - os.path.getmtime(_cp))
                fresh = age_sec < _SAROS_GES_DISK_CACHE_TTL_SEC
                before_slot = _is_before_ges_slot()
                if (not fresh) and (not (allow_stale_fallback and before_slot)):
                    continue
                df_fresh = pd.read_parquet(_cp)
                if df_fresh is None or df_fresh.empty or "Timestamp" not in df_fresh.columns:
                    continue
                df_fresh["Timestamp"] = pd.to_datetime(df_fresh["Timestamp"], errors="coerce")
                ts_str = pd.Timestamp.fromtimestamp(os.path.getmtime(_cp)).strftime("%d.%m.%Y %H:%M")
                cal, _ = _finalize_cal(_load_saros_ges_pr_cal_for_cache(tilt_val))
                cal["from_cache"] = True
                cal["cache_fallback"] = bool(not fresh)
                cal["before_slot_protection"] = bool((not fresh) and before_slot)
                cal["cache_ts"] = ts_str
                cal["cache_age_min"] = round(age_sec / 60.0, 0)
                cal["error_reason"] = "before_0930_disk_protection" if ((not fresh) and before_slot) else None
                return _slice_ges_days(df_fresh, req_days), cal
            except Exception:
                continue

    # 2) Canlı çekim öncesi kalibrasyon (disk 24 sa kilidi geçerli; force_refresh tazeler)
    if force_refresh:
        _invalidate_saros_ges_pr_cal_disk(tilt_val)
        try:
            if hasattr(calibrate_saros_ges_pr_cached, "clear"):
                calibrate_saros_ges_pr_cached.clear()
        except Exception:
            pass
    try:
        try:
            cal_live = dict(calibrate_saros_ges_pr_cached(tilt_deg=tilt_val, force_refresh=bool(force_refresh)))
        except TypeError:
            cal_live = dict(calibrate_saros_ges_pr_cached(tilt_deg=tilt_val))
    except Exception as exc_cal:
        logger.debug("Saros GES PR kalibrasyonu alınamadı, fiziksel PR kullanılıyor: %s", exc_cal)
        cal_live = _saros_ges_pr_fallback()
    cal, mos_df = _finalize_cal(cal_live)
    cal["from_cache"] = False
    cal["cache_fallback"] = False
    cal["cache_ts"] = None
    cal["cache_age_min"] = None
    cal["error_reason"] = None
    pr = float(cal.get("pr") or DEFAULT_PR)

    # 3) Canlı Open-Meteo çekimi (her zaman 7 günlük, tek disk dosyasına yazılır)
    err_reason: Optional[str] = None
    try:
        df_1 = _fetch_open_meteo_gti_single(
            float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
            tilt_deg=tilt_val, azimuth_deg=DEFAULT_AZIMUTH_DEG, forecast_days=api_days,
        )
        df_2 = _fetch_open_meteo_gti_single(
            float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
            tilt_deg=tilt_val, azimuth_deg=DEFAULT_AZIMUTH_DEG, forecast_days=api_days,
        )
        df_out = _combine_saros_dm_gti(df_1, df_2, pr=pr)
        if apply_snapshot_mos and not df_out.empty:
            df_out = apply_solar_mos_correction(df_out, mos_df)
        if df_out is not None and not df_out.empty:
            _write_ges_disk_cache(df_out, cache_path)
            cal["cache_ts"] = datetime.datetime.now().strftime("%d.%m.%Y %H:%M")
            cal["cache_age_min"] = 0.0
            return _slice_ges_days(df_out, req_days), cal
        err_reason = "Open-Meteo boş saatlik ışınım yanıtı döndürdü"
    except Exception as exc:
        err_reason = str(exc)
        logger.warning("Saros GES Open-Meteo tahmini çekilemedi, disk önbelleği deneniyor: %s", exc)

    # 4) Canlı çekim başarısızsa kalıcı disk önbelleğinden kurtar (yalnızca izinliyse)
    cal["error_reason"] = err_reason
    if not allow_stale_fallback:
        logger.warning("Saros GES bayat disk önbelleği yedeği devre dışı (allow_stale_fallback=False); boş dönülüyor: %s", err_reason)
        return pd.DataFrame(), cal
    df_fb, ts_str, age_min = _read_ges_disk_cache(req_days, tilt_val, apply_snapshot_mos)
    if not df_fb.empty:
        cal["from_cache"] = True
        cal["cache_fallback"] = True
        cal["cache_ts"] = ts_str
        cal["cache_age_min"] = age_min
        return _slice_ges_days(df_fb, req_days), cal

    return pd.DataFrame(), cal


@safe_cache_data(ttl=3600, max_entries=32, show_spinner=False)
def estimate_saros_ges_potential_for_hour(
    target_dt: datetime.datetime,
    tilt_deg: float = DEFAULT_TILT_DEG,
) -> Dict[str, object]:
    """
    Talimat ekranındaki 'Otomatik Getir' butonu için tek bir saatlik pencerede
    Saros GES potansiyelini (MW) Open-Meteo Archive/Forecast GTI üzerinden öneri olarak döner.
    """
    t_ts = pd.Timestamp(target_dt).floor("h")
    today = datetime.date.today()
    d_str = t_ts.strftime("%Y-%m-%d")
    cal = calibrate_saros_ges_pr_cached(tilt_deg=tilt_deg)
    pr = float(cal.get("pr") or DEFAULT_PR)
    try:
        if t_ts.date() >= today - datetime.timedelta(days=10):
            # Son 10 gün + ileri tarihler için forecast endpoint'i `past_days=10` ile doğrudan döner
            df_1 = _fetch_open_meteo_gti_single(
                float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
                tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, forecast_days=3, past_days=10,
            )
            df_2 = _fetch_open_meteo_gti_single(
                float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
                tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, forecast_days=3, past_days=10,
            )
            df_c = _combine_saros_dm_gti(df_1, df_2, pr=pr)
            hit = df_c.loc[df_c["Timestamp"] == t_ts] if not df_c.empty else pd.DataFrame()
            if hit.empty:
                df_1 = _fetch_open_meteo_gti_single(
                    float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
                    tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=d_str, end_date=d_str,
                )
                df_2 = _fetch_open_meteo_gti_single(
                    float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
                    tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=d_str, end_date=d_str,
                )
                df_c = _combine_saros_dm_gti(df_1, df_2, pr=pr)
                hit = df_c.loc[df_c["Timestamp"] == t_ts] if not df_c.empty else pd.DataFrame()
        else:
            df_1 = _fetch_open_meteo_gti_single(
                float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
                tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=d_str, end_date=d_str,
            )
            df_2 = _fetch_open_meteo_gti_single(
                float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
                tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=d_str, end_date=d_str,
            )
            df_c = _combine_saros_dm_gti(df_1, df_2, pr=pr)
            hit = df_c.loc[df_c["Timestamp"] == t_ts] if not df_c.empty else pd.DataFrame()

        if not hit.empty:
            r = hit.iloc[0]
            return {
                "found": True,
                "ges_pot_mw": round(float(r["ges_pot_mw"]), 2),
                "gti_wm2": round(float(r["gti_wm2"]), 1),
                "cloud_pct": round(float(r["cloud_pct"]), 0),
                "pr": pr,
                "note": (
                    f"Open-Meteo GTI Tahmini GES Potansiyeli: {float(r['ges_pot_mw']):.1f} MW "
                    f"(DM-1: {float(r['ges_dm1_mw']):.1f} + Ana TM: {float(r['ges_ana_mw']):.1f} MW · "
                    f"GTI={float(r['gti_wm2']):.0f} W/m², Bulut=%{float(r['cloud_pct']):.0f})"
                ),
            }
    except Exception as exc:
        logger.debug("Tek saatlik Saros GES tahmini alınamadı: %s", exc)
    return {"found": False, "ges_pot_mw": None, "note": ""}
