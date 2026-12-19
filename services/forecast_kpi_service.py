# -*- coding: utf-8 -*-
"""
GÖP (D+1 09:30) Tahmin Performansı & KPI Analiz Servisi (FAZ C)

Sabah 09:30'da `forecast_snapshots.db` içine dondurulan 1 gün öncesi (D+1 00:00–23:00)
GÖP tahminlerini, ertesi gün gerçekleşen **OSOS (EPİAŞ)** üretimiyle kıyaslar.

Kurallar:
- Bu modül ASLA Open-Meteo'ya ağ isteği atmaz. Yalnızca `forecast_snapshots.db` +
  `epias_realtime_generation.parquet` (OSOS) + resmi YAT/kısıntı kayıtlarını okur.
- Ham SCADA/OEM kayıp değerleri kullanılmaz.
- Varsayılan olarak yalnızca `run_slot == "09:30"` D+1 kayıtları alınır; eski 00:00–20:00
  arşivi yalnızca `include_legacy_slots=True` ile geriye dönük inceleme için eklenir.
- Seri seçimi (`series_mode`):
    * `res`    → Tahmin = `pred_v2_mwh`, OSOS = `EPIAS_Wind_MWh` (yoksa saf RES santralde `EPIAS_Total_MWh`)
    * `hybrid` → yalnızca Saros: Tahmin = `pred_hybrid_mwh`, OSOS = `EPIAS_Total_MWh`
    * `ges`    → yalnızca Saros: Tahmin = `pred_ges_export_mwh`, OSOS = `EPIAS_Solar_MWh`
- Resmi YAT/kısıntı saatleri (`Is_YAT`) `exclude_yat=True` iken KPI hesaplarından çıkarılır;
  kaç saat hariç tutulduğu `summary["excluded_yat_hours"]` ile dürüstçe raporlanır.
- Ana hata metriği **WMAPE** (`Σ|Tahmin − OSOS| / Σ OSOS × 100`) hesaplanır; böylece 0 üretimli
  saatler MAPE'yi sonsuza patlatmaz. Günlük Ort. MAPE yalnızca günlük OSOS ≥ 5,0 MWh ve en az
  18 eşleşen saati olan günler üzerinden alınır.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

SNAPSHOT_SLOT_D1: str = "09:30"
SERIES_MODES: Tuple[str, ...] = ("res", "hybrid", "ges")
SERIES_LABELS: Dict[str, str] = {
    "res": "RES (Rüzgâr)",
    "hybrid": "Hibrit (RES + GES)",
    "ges": "GES (Güneş)",
}

# 8 ana rüzgâr sektörü: 0°→K, 45°→KD, 90°→D, 135°→GD, 180°→G, 225°→GB, 270°→B, 315°→KB
SECTOR_SHORT: Tuple[str, ...] = ("K", "KD", "D", "GD", "G", "GB", "B", "KB")
SECTOR_DEG: Tuple[int, ...] = tuple(i * 45 for i in range(8))
SECTOR_LABELS: Tuple[str, ...] = tuple(f"{s} ({d}°)" for s, d in zip(SECTOR_SHORT, SECTOR_DEG))

# Sabit rüzgâr hızı bantları (m/s): [0,3), [3,5), [5,7), [7,9), [9,11), [11,13), [13, ∞)
WIND_BIN_LABELS: Tuple[str, ...] = ("0–3", "3–5", "5–7", "7–9", "9–11", "11–13", "13+")
_WIND_BIN_EDGES: List[float] = [0.0, 3.0, 5.0, 7.0, 9.0, 11.0, 13.0, np.inf]

# Sıcaklık bantları (°C): <5, [5,15), [15,25], >25
TEMP_BIN_LABELS: Tuple[str, ...] = ("<5°C", "5–15°C", "15–25°C", ">25°C")

LOW_SAMPLE_HOURS: int = 3
DAILY_MAPE_MIN_OSOS_MWH: float = 5.0
DAILY_MAPE_MIN_HOURS: int = 18

EMPTY_MESSAGE: str = (
    "Henüz 09:30 GÖP (D+1) tahmini ile eşleşen OSOS verisi bulunmuyor; "
    "sabah 09:30 çekimleri ve ertesi gün OSOS verileri geldikçe bu sayfa otomatik dolacaktır."
)

_HOURLY_COLUMNS: List[str] = [
    "target_dt", "target_date", "target_hour", "run_date", "run_slot",
    "Pred_MWh", "OSOS_MWh", "Diff_MWh", "Abs_Err_MWh", "Is_YAT", "Included",
    "Wind_ms", "Wind_Dir_deg", "Temp_C",
]
_DAILY_COLUMNS: List[str] = [
    "target_date", "run_date", "Pred_MWh", "OSOS_MWh", "Diff_MWh", "Abs_Err_MWh",
    "Realization_Pct", "Daily_MAPE_Pct", "WMAPE_Pct", "Matched_Hours", "YAT_Hours",
    "Avg_Wind_ms", "Avg_Temp_C",
]
_DIR_COLUMNS: List[str] = [
    "Sektör", "sector_deg", "Saat", "Ort_Tahmin_MWh", "Ort_OSOS_MWh", "Bias_MWh",
    "MAE_MWh", "WMAPE_Pct", "Realization_Pct", "Ort_Ruzgar_ms",
]
_WIND_BIN_COLUMNS: List[str] = [
    "Hiz_Bandi", "Saat", "Ort_Tahmin_MWh", "Ort_OSOS_MWh", "Bias_MWh", "MAE_MWh",
    "WMAPE_Pct", "Realization_Pct",
]
_TEMP_BIN_COLUMNS: List[str] = [
    "Sicaklik_Bandi", "Saat", "Ort_Tahmin_MWh", "Ort_OSOS_MWh", "Bias_MWh", "MAE_MWh",
    "WMAPE_Pct", "Realization_Pct",
]


# ---------------------------------------------------------------------------
# Küçük yardımcılar
# ---------------------------------------------------------------------------
def _nan() -> float:
    return float("nan")


def _to_ts(val: Any) -> Optional[pd.Timestamp]:
    if val is None or (isinstance(val, str) and not val.strip()):
        return None
    try:
        ts = pd.Timestamp(val)
    except Exception:
        return None
    if pd.isna(ts):
        return None
    if ts.tzinfo is not None:
        ts = ts.tz_localize(None)
    return ts.normalize()


def direction_to_sector_index(deg: float) -> int:
    """Rüzgâr yönünü (derece, 0–360) 8 ana sektörden birine eşler (K=0, KD=1 … KB=7)."""
    if deg is None or not np.isfinite(deg):
        return -1
    return int(np.floor(((float(deg) % 360.0) + 22.5) / 45.0)) % 8


def _sector_indices(deg: pd.Series) -> np.ndarray:
    vals = pd.to_numeric(deg, errors="coerce").to_numpy(dtype=float)
    out = np.full(len(vals), -1, dtype=int)
    valid = np.isfinite(vals)
    if valid.any():
        out[valid] = (np.floor(((np.mod(vals[valid], 360.0)) + 22.5) / 45.0).astype(int)) % 8
    return out


def _wind_bin_of(speed: float) -> Optional[str]:
    """Tek bir rüzgâr hızını sabit banda yerleştirir; negatif/NaN için None."""
    if speed is None or not np.isfinite(speed):
        return None
    v = max(0.0, float(speed))
    for i in range(len(WIND_BIN_LABELS)):
        lo, hi = _WIND_BIN_EDGES[i], _WIND_BIN_EDGES[i + 1]
        if lo <= v < hi:
            return WIND_BIN_LABELS[i]
    return WIND_BIN_LABELS[-1]


def _temp_bin_of(temp: Optional[float]) -> Optional[str]:
    if temp is None or not np.isfinite(temp):
        return None
    t = float(temp)
    if t < 5.0:
        return TEMP_BIN_LABELS[0]
    if t < 15.0:
        return TEMP_BIN_LABELS[1]
    if t <= 25.0:
        return TEMP_BIN_LABELS[2]
    return TEMP_BIN_LABELS[3]


def _series_float(df: pd.DataFrame, col: str) -> pd.Series:
    if col not in df.columns:
        return pd.Series(np.nan, index=df.index, dtype=float)
    return pd.to_numeric(df[col], errors="coerce")


def _agg_block(g: pd.DataFrame, temp: bool = False, wind: bool = False) -> Dict[str, Any]:
    """Bir grup için (sektör / hız bandı / sıcaklık bandı) sade performans metrikleri."""
    n = int(len(g))
    if n == 0:
        row: Dict[str, Any] = {
            "Saat": 0,
            "Ort_Tahmin_MWh": _nan(),
            "Ort_OSOS_MWh": _nan(),
            "Bias_MWh": _nan(),
            "MAE_MWh": _nan(),
            "WMAPE_Pct": _nan(),
            "Realization_Pct": _nan(),
        }
        if wind:
            row["Ort_Ruzgar_ms"] = _nan()
        return row
    p = g["_pred"].astype(float)
    a = g["_osos"].astype(float)
    d = p - a
    p_sum = float(p.sum())
    a_sum = float(a.sum())
    abs_sum = float(d.abs().sum())
    row = {
        "Saat": n,
        "Ort_Tahmin_MWh": float(p.mean()),
        "Ort_OSOS_MWh": float(a.mean()),
        "Bias_MWh": float(d.mean()),
        "MAE_MWh": float(d.abs().mean()),
        "WMAPE_Pct": (abs_sum / a_sum * 100.0) if a_sum > 0 else _nan(),
        "Realization_Pct": (a_sum / p_sum * 100.0) if p_sum > 0 else _nan(),
    }
    if wind:
        w = pd.to_numeric(g["Wind_ms"], errors="coerce")
        row["Ort_Ruzgar_ms"] = float(w.mean()) if w.notna().any() else _nan()
    if temp:
        t = pd.to_numeric(g["Temp_C"], errors="coerce")
        row["Ort_Temp_C"] = float(t.mean()) if t.notna().any() else _nan()
    return row


def _empty_matrix() -> Dict[str, Any]:
    sectors = list(SECTOR_LABELS)
    bins = list(WIND_BIN_LABELS)
    idx = pd.Index(sectors, name="Sektör")
    cols = pd.Index(bins, name="Hiz_Bandi")
    hours = pd.DataFrame(0, index=idx, columns=cols, dtype=int)
    bias = pd.DataFrame(np.nan, index=idx, columns=cols, dtype=float)
    wmape = pd.DataFrame(np.nan, index=idx, columns=cols, dtype=float)
    low = pd.DataFrame(True, index=idx, columns=cols, dtype=bool)
    return {
        "sectors": sectors,
        "wind_bins": bins,
        "Bias_MWh": bias,
        "WMAPE_Pct": wmape,
        "Saat": hours,
        "low_sample": low,
        "low_sample_threshold": LOW_SAMPLE_HOURS,
    }


def _empty_summary() -> Dict[str, Any]:
    return {
        "total_pred_mwh": _nan(),
        "total_osos_mwh": _nan(),
        "diff_mwh": _nan(),
        "realization_pct": _nan(),
        "wmape_pct": _nan(),
        "daily_mape_pct": _nan(),
        "hourly_mae_mwh": _nan(),
        "bias_mwh": _nan(),
        "matched_days": 0,
        "matched_hours": 0,
        "excluded_yat_hours": 0,
        "has_wind_dir": False,
        "has_temp": False,
        "daily_mape_days": 0,
    }


def _empty_result(
    plant_id: str,
    series_mode: str,
    exclude_yat: bool,
    include_legacy_slots: bool,
    is_hybrid: bool,
    reason: str,
    detail: str,
    legacy_rows_used: int = 0,
) -> Dict[str, Any]:
    return {
        "plant_id": str(plant_id),
        "series_mode": series_mode,
        "series_label": SERIES_LABELS.get(series_mode, series_mode),
        "exclude_yat": bool(exclude_yat),
        "include_legacy_slots": bool(include_legacy_slots),
        "is_hybrid_plant": bool(is_hybrid),
        "has_data": False,
        "no_data_reason": reason,
        "message": EMPTY_MESSAGE,
        "detail": detail,
        "legacy_rows_used": int(legacy_rows_used),
        "hourly_df": pd.DataFrame(columns=_HOURLY_COLUMNS),
        "summary": _empty_summary(),
        "daily_df": pd.DataFrame(columns=_DAILY_COLUMNS),
        "by_direction_df": pd.DataFrame(columns=_DIR_COLUMNS),
        "by_wind_bin_df": pd.DataFrame(columns=_WIND_BIN_COLUMNS),
        "dir_wind_matrix": _empty_matrix(),
        "by_temp_bin_df": pd.DataFrame(columns=_TEMP_BIN_COLUMNS),
    }


# ---------------------------------------------------------------------------
# Veri kaynakları (testlerde monkeypatch edilebilir; ağ isteği YOK)
# ---------------------------------------------------------------------------
def _load_epias_actuals(plant_id: str, min_dt: pd.Timestamp, max_dt: pd.Timestamp) -> pd.DataFrame:
    """OSOS gerçekleşen üretimi merkezi EPİAŞ parquet'inden okur (salt-okunur)."""
    from services.forecast_snapshot_service import _load_actual_hourly_epias

    df_ep, _ = _load_actual_hourly_epias(plant_id, min_dt, max_dt)
    if df_ep is None:
        return pd.DataFrame(columns=["Hourly_Time", "EPIAS_Total_MWh", "EPIAS_Wind_MWh", "EPIAS_Solar_MWh"])
    return df_ep


def _load_official_yat_mask(plant_id: str, timestamps: pd.Series) -> np.ndarray:
    """Resmi YAT/kısıntı kayıtlarına göre her saatlik pencerenin YAT bayrağını döner."""
    n = len(timestamps)
    if n == 0:
        return np.zeros(0, dtype=bool)
    try:
        from calculators.hourly_availability import _yat_hour_flags
        from loaders.metadata_loader import load_curtailment_intervals

        curt_ivs = load_curtailment_intervals(plant_id)
        if curt_ivs:
            return np.asarray(_yat_hour_flags(pd.Series(timestamps), curt_ivs), dtype=bool)
    except Exception as exc:  # pragma: no cover - savunmacı
        logger.debug("KPI YAT bayrakları okunamadı (%s): %s", plant_id, exc)
    return np.zeros(n, dtype=bool)


# ---------------------------------------------------------------------------
# Ana hesaplama
# ---------------------------------------------------------------------------
def build_gop_kpi_dataset(
    plant_id: str,
    start_date: Any = None,
    end_date: Any = None,
    exclude_yat: bool = True,
    series_mode: str = "res",
    include_legacy_slots: bool = False,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Seçili santral için 09:30 GÖP (D+1) tahminlerini OSOS gerçekleşenleriyle kıyaslayan
    KPI veri kümesini üretir. Dönüş sözlüğü `summary`, `daily_df`, `by_direction_df`,
    `by_wind_bin_df`, `dir_wind_matrix`, `by_temp_bin_df`, `hourly_df` ve meta alanlarını içerir.
    """
    mode = str(series_mode or "res").strip().lower()
    if mode not in SERIES_MODES:
        raise ValueError(f"Geçersiz series_mode: {series_mode!r} (geçerli: {SERIES_MODES})")

    try:
        from services.solar_forecast_service import is_saros_plant

        is_hybrid = bool(is_saros_plant(plant_id))
    except Exception:
        is_hybrid = "saros" in str(plant_id or "").lower()

    if mode in ("hybrid", "ges") and not is_hybrid:
        return _empty_result(
            plant_id, mode, exclude_yat, include_legacy_slots, is_hybrid,
            reason="series_not_available",
            detail="Hibrit (RES + GES) ve GES serileri yalnızca Saros Hibrit GES santralinde kullanılabilir.",
        )

    start_ts = _to_ts(start_date)
    end_ts = _to_ts(end_date)
    if start_ts is not None and end_ts is not None and start_ts > end_ts:
        start_ts, end_ts = end_ts, start_ts

    try:
        from repositories.forecast_snapshot_repo import list_plant_snapshots
        from services.forecast_snapshot_service import SNAPSHOT_SLOT_LABEL

        days_back = 3650
        if start_ts is not None:
            days_back = max(30, int((pd.Timestamp.today().normalize() - start_ts).days) + 10)
        df_raw = list_plant_snapshots(plant_id=plant_id, days_back=days_back, db_path=db_path)
    except Exception as exc:
        logger.debug("KPI snapshot okunamadı (%s): %s", plant_id, exc)
        return _empty_result(
            plant_id, mode, exclude_yat, include_legacy_slots, is_hybrid,
            reason="read_error", detail=f"09:30 GÖP kayıtları okunamadı: {exc}",
        )

    if df_raw is None or df_raw.empty:
        return _empty_result(
            plant_id, mode, exclude_yat, include_legacy_slots, is_hybrid,
            reason="no_snapshots", detail="Bu santral için henüz dondurulmuş GÖP snapshot kaydı yok.",
        )

    df_raw = df_raw.copy()
    df_raw["target_dt"] = pd.to_datetime(df_raw["target_ts"], errors="coerce").dt.floor("h")
    df_raw = df_raw[df_raw["target_dt"].notna()].copy()
    df_raw["run_slot"] = df_raw["run_slot"].astype(str)
    df_raw["run_date"] = df_raw["run_date"].astype(str)

    # Hibrit kolonları doluysa santral hibrit sayılır (Saros dışı istisnalar için)
    if not is_hybrid and "pred_ges_pot_mwh" in df_raw.columns and df_raw["pred_ges_pot_mwh"].notna().any():
        is_hybrid = True
        if mode in ("hybrid", "ges"):
            pass
    if mode in ("hybrid", "ges") and not is_hybrid:
        return _empty_result(
            plant_id, mode, exclude_yat, include_legacy_slots, is_hybrid,
            reason="series_not_available",
            detail="Hibrit (RES + GES) ve GES serileri yalnızca hibrit santralde kullanılabilir.",
        )

    d1 = df_raw[df_raw["run_slot"] == str(SNAPSHOT_SLOT_LABEL)].copy()
    n_d1 = len(d1)
    legacy_used = 0
    if include_legacy_slots:
        leg = df_raw[df_raw["run_slot"] != str(SNAPSHOT_SLOT_LABEL)].copy()
        if not leg.empty:
            leg["_h_dist"] = (pd.to_numeric(leg["horizon_hours"], errors="coerce") - 24.0).abs()
            leg = (
                leg.sort_values(["target_dt", "_h_dist", "run_ts"])
                .drop_duplicates(subset=["target_dt"], keep="first")
                .copy()
            )
            if not d1.empty:
                leg = leg[~leg["target_dt"].isin(set(d1["target_dt"]))].copy()
            leg["_is_legacy"] = True
            legacy_used = int(len(leg))
            d1 = pd.concat([d1, leg], ignore_index=True)

    if d1.empty:
        if n_d1 == 0 and include_legacy_slots:
            reason = "no_snapshots"
            detail = "Seçilen santral için ne 09:30 D+1 ne de eski arşiv snapshot kaydı bulunuyor."
        elif n_d1 == 0:
            reason = "no_0930_snapshots"
            detail = (
                "Bu santral için henüz 09:30 GÖP (D+1) kaydı yok. Eski 4 saatlik arşiv kayıtlarını "
                "geriye dönük incelemek için 'Eski arşiv slotlarını dahil et' seçeneğini açabilirsiniz."
            )
        else:
            reason = "no_rows_in_range"
            detail = "Seçilen tarih aralığında 09:30 GÖP (D+1) kaydı bulunmuyor."
        return _empty_result(
            plant_id, mode, exclude_yat, include_legacy_slots, is_hybrid,
            reason=reason, detail=detail, legacy_rows_used=legacy_used,
        )

    # Tarih filtresi (hedef gün = D+1)
    tday = d1["target_dt"].dt.normalize()
    if start_ts is not None:
        d1 = d1[tday >= start_ts].copy()
        tday = d1["target_dt"].dt.normalize()
    if end_ts is not None:
        d1 = d1[tday <= end_ts].copy()
    if d1.empty:
        return _empty_result(
            plant_id, mode, exclude_yat, include_legacy_slots, is_hybrid,
            reason="no_rows_in_range",
            detail="Seçilen tarih aralığında 09:30 GÖP (D+1) kaydı bulunmuyor.",
            legacy_rows_used=0,
        )

    d1 = d1.sort_values(["target_dt", "run_ts"]).reset_index(drop=True)
    d1["target_date"] = d1["target_dt"].dt.strftime("%Y-%m-%d")
    d1["target_hour"] = d1["target_dt"].dt.hour.astype(int)

    # OSOS (EPİAŞ) gerçekleşenleri
    try:
        df_ep = _load_epias_actuals(plant_id, d1["target_dt"].min(), d1["target_dt"].max())
    except Exception as exc:
        logger.debug("KPI EPİAŞ okunamadı (%s): %s", plant_id, exc)
        df_ep = pd.DataFrame(columns=["Hourly_Time", "EPIAS_Total_MWh", "EPIAS_Wind_MWh", "EPIAS_Solar_MWh"])
    if df_ep is None:
        df_ep = pd.DataFrame(columns=["Hourly_Time", "EPIAS_Total_MWh", "EPIAS_Wind_MWh", "EPIAS_Solar_MWh"])
    if not df_ep.empty and "Hourly_Time" in df_ep.columns:
        df_ep = df_ep.copy()
        df_ep["Hourly_Time"] = pd.to_datetime(df_ep["Hourly_Time"], errors="coerce").dt.floor("h")
        df_ep = df_ep.dropna(subset=["Hourly_Time"]).drop_duplicates(subset=["Hourly_Time"], keep="last")
        d1 = d1.merge(
            df_ep[["Hourly_Time", "EPIAS_Total_MWh", "EPIAS_Wind_MWh", "EPIAS_Solar_MWh"]],
            left_on="target_dt",
            right_on="Hourly_Time",
            how="left",
        )
    else:
        d1["EPIAS_Total_MWh"] = np.nan
        d1["EPIAS_Wind_MWh"] = np.nan
        d1["EPIAS_Solar_MWh"] = np.nan

    ep_wind = _series_float(d1, "EPIAS_Wind_MWh")
    ep_solar = _series_float(d1, "EPIAS_Solar_MWh")
    ep_total = _series_float(d1, "EPIAS_Total_MWh")

    if mode == "res":
        pred = _series_float(d1, "pred_v2_mwh")
        if is_hybrid:
            # Hibrit santralde Toplam (RES+GES) rüzgâr serisine karıştırılmaz.
            osos = ep_wind
        else:
            osos = ep_wind.where(ep_wind.notna(), ep_total)
    elif mode == "hybrid":
        pred = _series_float(d1, "pred_hybrid_mwh")
        osos = ep_total
    else:  # ges
        pred = _series_float(d1, "pred_ges_export_mwh")
        osos = ep_solar

    # Rüzgâr/sıcaklık kolonları
    wind_cal = _series_float(d1, "calibrated_wind_ms")
    wind_raw = _series_float(d1, "wind_speed_100m")
    # Kalibre rüzgâr hızı dolu ve pozitifse o; aksi halde (eksik/0 yer tutucu) ham 100 m hızı kullanılır.
    wind_ms = wind_cal.where(wind_cal > 0, wind_raw)
    wind_dir = _series_float(d1, "wind_direction_100m")
    temp_c = _series_float(d1, "temp_c")

    # Resmi YAT/kısıntı bayrağı
    try:
        yat_mask = _load_official_yat_mask(plant_id, d1["target_dt"])
        yat_mask = np.asarray(yat_mask, dtype=bool)
        if len(yat_mask) != len(d1):
            yat_mask = np.zeros(len(d1), dtype=bool)
    except Exception:
        yat_mask = np.zeros(len(d1), dtype=bool)

    d1["Is_YAT"] = yat_mask
    d1["_pred"] = pred.to_numpy(dtype=float)
    d1["_osos"] = osos.to_numpy(dtype=float)
    d1["Wind_ms"] = wind_ms.to_numpy(dtype=float)
    d1["Wind_Dir_deg"] = wind_dir.to_numpy(dtype=float)
    d1["Temp_C"] = temp_c.to_numpy(dtype=float)

    matched_mask = np.isfinite(d1["_pred"].to_numpy(dtype=float)) & np.isfinite(d1["_osos"].to_numpy(dtype=float))
    matched = d1[matched_mask].copy()
    excluded_yat_hours = int(matched["Is_YAT"].sum()) if exclude_yat else 0
    if exclude_yat and not matched.empty:
        matched["Included"] = ~matched["Is_YAT"].astype(bool)
    else:
        matched["Included"] = True
    inc = matched[matched["Included"]].copy()

    if matched.empty:
        return _empty_result(
            plant_id, mode, exclude_yat, include_legacy_slots, is_hybrid,
            reason="no_osos_match",
            detail=(
                "09:30 GÖP kayıtları var ancak seçilen seri için eşleşen OSOS (EPİAŞ) verisi yok. "
                "OSOS verileri ertesi gün geldikçe karşılaştırma otomatik oluşur."
            ),
            legacy_rows_used=legacy_used,
        )
    if inc.empty:
        return _empty_result(
            plant_id, mode, exclude_yat, include_legacy_slots, is_hybrid,
            reason="all_yat_excluded",
            detail=(
                "Seçilen dönemde eşleşen tüm saatler resmi YAT/kısıntı nedeniyle hariç tutuldu. "
                "Saatleri görmek için 'YAT / Kısıntı saatlerini hariç tut' seçeneğini kapatabilirsiniz."
            ),
            legacy_rows_used=legacy_used,
        )

    inc["_diff"] = inc["_pred"] - inc["_osos"]
    inc["Diff_MWh"] = inc["_diff"]
    inc["Abs_Err_MWh"] = inc["_diff"].abs()

    # Saatlik detay (tüm eşleşen satırlar; hariç tutulan YAT saatleri Included=False)
    matched["Diff_MWh"] = matched["_pred"] - matched["_osos"]
    matched["Abs_Err_MWh"] = matched["Diff_MWh"].abs()
    hourly_df = matched.rename(columns={"_pred": "Pred_MWh", "_osos": "OSOS_MWh"}).copy()
    hourly_df["Is_YAT"] = hourly_df["Is_YAT"].astype(bool)
    hourly_df["Included"] = hourly_df["Included"].astype(bool)
    hourly_df = hourly_df[_HOURLY_COLUMNS].sort_values("target_dt").reset_index(drop=True)

    # ---------------- Summary ----------------
    p_sum = float(inc["_pred"].sum())
    a_sum = float(inc["_osos"].sum())
    d_sum = p_sum - a_sum
    abs_sum = float(inc["Abs_Err_MWh"].sum())
    n_inc = int(len(inc))

    # ---------------- Gün Gün Tablo ----------------
    day_rows: List[Dict[str, Any]] = []
    for tdate, g in inc.groupby("target_date", sort=True):
        p_g = float(g["_pred"].sum())
        a_g = float(g["_osos"].sum())
        d_g = p_g - a_g
        abs_g = float(g["Abs_Err_MWh"].sum())
        day_matched = matched[matched["target_date"] == tdate]
        w_g = pd.to_numeric(g["Wind_ms"], errors="coerce")
        t_g = pd.to_numeric(g["Temp_C"], errors="coerce")
        day_rows.append(
            {
                "target_date": str(tdate),
                "run_date": str(g["run_date"].min()),
                "Pred_MWh": p_g,
                "OSOS_MWh": a_g,
                "Diff_MWh": d_g,
                "Abs_Err_MWh": abs_g,
                "Realization_Pct": (a_g / p_g * 100.0) if p_g > 0 else _nan(),
                "Daily_MAPE_Pct": (abs_g / a_g * 100.0) if a_g > 0 else _nan(),
                "WMAPE_Pct": (abs_g / a_g * 100.0) if a_g > 0 else _nan(),
                "Matched_Hours": int(len(g)),
                "YAT_Hours": int(day_matched["Is_YAT"].sum()) if not day_matched.empty else 0,
                "Avg_Wind_ms": float(w_g.mean()) if w_g.notna().any() else _nan(),
                "Avg_Temp_C": float(t_g.mean()) if t_g.notna().any() else _nan(),
            }
        )
    daily_df = pd.DataFrame(day_rows, columns=_DAILY_COLUMNS)
    valid_days = daily_df[
        (daily_df["Matched_Hours"] >= DAILY_MAPE_MIN_HOURS)
        & (daily_df["OSOS_MWh"] >= DAILY_MAPE_MIN_OSOS_MWH)
        & daily_df["Daily_MAPE_Pct"].notna()
    ]
    daily_mape_pct = float(valid_days["Daily_MAPE_Pct"].mean()) if not valid_days.empty else _nan()

    summary: Dict[str, Any] = {
        "total_pred_mwh": p_sum,
        "total_osos_mwh": a_sum,
        "diff_mwh": d_sum,
        "realization_pct": (a_sum / p_sum * 100.0) if p_sum > 0 else _nan(),
        "wmape_pct": (abs_sum / a_sum * 100.0) if a_sum > 0 else _nan(),
        "daily_mape_pct": daily_mape_pct,
        "hourly_mae_mwh": float(inc["Abs_Err_MWh"].mean()) if n_inc else _nan(),
        "bias_mwh": float(inc["_diff"].mean()) if n_inc else _nan(),
        "matched_days": int(inc["target_date"].nunique()),
        "matched_hours": n_inc,
        "excluded_yat_hours": excluded_yat_hours,
        "has_wind_dir": bool(inc["Wind_Dir_deg"].notna().any()),
        "has_temp": bool(inc["Temp_C"].notna().any()),
        "daily_mape_days": int(len(valid_days)),
    }

    # ---------------- Rüzgâr Yönü Bazlı Kırılım ----------------
    inc["_sector_idx"] = _sector_indices(inc["Wind_Dir_deg"])
    dir_rows: List[Dict[str, Any]] = []
    dir_inc = inc[inc["_sector_idx"] >= 0]
    for sidx in sorted(dir_inc["_sector_idx"].unique().tolist()):
        sidx = int(sidx)
        g = dir_inc[dir_inc["_sector_idx"] == sidx]
        row = _agg_block(g, wind=True)
        row["Sektör"] = SECTOR_LABELS[sidx]
        row["sector_deg"] = int(SECTOR_DEG[sidx])
        dir_rows.append(row)
    by_direction_df = pd.DataFrame(dir_rows, columns=_DIR_COLUMNS).sort_values("sector_deg").reset_index(drop=True) if dir_rows else pd.DataFrame(columns=_DIR_COLUMNS)

    # ---------------- Rüzgâr Hız Bandı Bazlı Kırılım ----------------
    inc["_wind_bin"] = [_wind_bin_of(v) for v in inc["Wind_ms"].to_numpy(dtype=float)]
    bin_rows: List[Dict[str, Any]] = []
    for label in WIND_BIN_LABELS:
        g = inc[inc["_wind_bin"] == label]
        if g.empty:
            continue
        row = _agg_block(g)
        row["Hiz_Bandi"] = label
        bin_rows.append(row)
    by_wind_bin_df = pd.DataFrame(bin_rows, columns=_WIND_BIN_COLUMNS) if bin_rows else pd.DataFrame(columns=_WIND_BIN_COLUMNS)

    # ---------------- Yön × Hız Sapma Matrisi (8 × 7) ----------------
    matrix = _empty_matrix()
    bias_mat = matrix["Bias_MWh"]
    wmape_mat = matrix["WMAPE_Pct"]
    saat_mat = matrix["Saat"]
    low_mat = matrix["low_sample"]
    has_bin = inc["_wind_bin"].notna()
    cell_base = inc[has_bin]
    for sidx in range(len(SECTOR_LABELS)):
        for label in WIND_BIN_LABELS:
            g = cell_base[(cell_base["_sector_idx"] == sidx) & (cell_base["_wind_bin"] == label)]
            n_cell = int(len(g))
            saat_mat.iat[sidx, WIND_BIN_LABELS.index(label)] = n_cell
            low_mat.iat[sidx, WIND_BIN_LABELS.index(label)] = bool(n_cell < LOW_SAMPLE_HOURS)
            if n_cell == 0:
                continue
            blk = _agg_block(g)
            bias_mat.iat[sidx, WIND_BIN_LABELS.index(label)] = blk["Bias_MWh"]
            wmape_mat.iat[sidx, WIND_BIN_LABELS.index(label)] = blk["WMAPE_Pct"]

    # ---------------- Sıcaklık Bandı Bazlı Kırılım ----------------
    inc["_temp_bin"] = [_temp_bin_of(v) for v in inc["Temp_C"].to_numpy(dtype=float)]
    temp_rows: List[Dict[str, Any]] = []
    for label in TEMP_BIN_LABELS:
        g = inc[inc["_temp_bin"] == label]
        if g.empty:
            continue
        row = _agg_block(g)
        row["Sicaklik_Bandi"] = label
        temp_rows.append(row)
    by_temp_bin_df = pd.DataFrame(temp_rows, columns=_TEMP_BIN_COLUMNS) if temp_rows else pd.DataFrame(columns=_TEMP_BIN_COLUMNS)

    return {
        "plant_id": str(plant_id),
        "series_mode": mode,
        "series_label": SERIES_LABELS.get(mode, mode),
        "exclude_yat": bool(exclude_yat),
        "include_legacy_slots": bool(include_legacy_slots),
        "is_hybrid_plant": bool(is_hybrid),
        "has_data": True,
        "no_data_reason": "",
        "message": "",
        "detail": "",
        "legacy_rows_used": int(legacy_used),
        "hourly_df": hourly_df,
        "summary": summary,
        "daily_df": daily_df,
        "by_direction_df": by_direction_df,
        "by_wind_bin_df": by_wind_bin_df,
        "dir_wind_matrix": matrix,
        "by_temp_bin_df": by_temp_bin_df,
    }
