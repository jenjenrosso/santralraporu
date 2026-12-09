"""
Model Performance and Statistical Distribution Metrics
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

from typing import Dict, Any, Union
import numpy as np
import pandas as pd
from scipy import stats


def _to_numpy_1d(arr: Union[np.ndarray, pd.Series, list]) -> np.ndarray:
    """Safely converts input array-like to 1D float64 numpy array."""
    if isinstance(arr, pd.Series):
        arr = arr.values
    return np.asarray(arr, dtype=np.float64).ravel()


def _finite_pair_mask(yt: np.ndarray, yp: np.ndarray) -> np.ndarray:
    """NaN/Inf çiftlerini dışlayan maske (P3-K6: tek NaN tüm metriği zehirlemesin)."""
    try:
        return np.isfinite(yt) & np.isfinite(yp)
    except Exception:
        return np.zeros_like(yt, dtype=bool)


def mae(y_true: Union[np.ndarray, pd.Series], y_pred: Union[np.ndarray, pd.Series]) -> float:
    """Mean Absolute Error (NaN çiftleri dışlanır; geçerli nokta yoksa 0.0)."""
    yt = _to_numpy_1d(y_true)
    yp = _to_numpy_1d(y_pred)
    _m = _finite_pair_mask(yt, yp)
    yt, yp = yt[_m], yp[_m]
    if len(yt) == 0:
        return 0.0
    return float(np.mean(np.abs(yt - yp)))


def rmse(y_true: Union[np.ndarray, pd.Series], y_pred: Union[np.ndarray, pd.Series]) -> float:
    """Root Mean Squared Error (NaN çiftleri dışlanır; geçerli nokta yoksa 0.0)."""
    yt = _to_numpy_1d(y_true)
    yp = _to_numpy_1d(y_pred)
    _m = _finite_pair_mask(yt, yp)
    yt, yp = yt[_m], yp[_m]
    if len(yt) == 0:
        return 0.0
    return float(np.sqrt(np.mean((yt - yp) ** 2)))


def wape(y_true: Union[np.ndarray, pd.Series], y_pred: Union[np.ndarray, pd.Series]) -> float:
    """Weighted Absolute Percentage Error (WAPE) [%] (NaN çiftleri dışlanır)."""
    yt = _to_numpy_1d(y_true)
    yp = _to_numpy_1d(y_pred)
    _m = _finite_pair_mask(yt, yp)
    yt, yp = yt[_m], yp[_m]
    total_true = np.sum(np.abs(yt))
    if total_true == 0.0:
        return 0.0
    return float((np.sum(np.abs(yt - yp)) / total_true) * 100.0)


def mape(
    y_true: Union[np.ndarray, pd.Series],
    y_pred: Union[np.ndarray, pd.Series],
    epsilon: float = 1e-5
) -> float:
    """Mean Absolute Percentage Error (MAPE) [%] with epsilon protection (NaN çiftleri dışlanır)."""
    yt = _to_numpy_1d(y_true)
    yp = _to_numpy_1d(y_pred)
    _m = _finite_pair_mask(yt, yp)
    yt, yp = yt[_m], yp[_m]
    if len(yt) == 0:
        return 0.0
    denom = np.maximum(np.abs(yt), epsilon)
    return float(np.mean(np.abs((yt - yp) / denom)) * 100.0)


def nrmse(
    y_true: Union[np.ndarray, pd.Series],
    y_pred: Union[np.ndarray, pd.Series],
    normalization: str = "range"
) -> float:
    """Normalized Root Mean Squared Error ('range' or 'mean')."""
    yt = _to_numpy_1d(y_true)
    yp = _to_numpy_1d(y_pred)
    if len(yt) == 0:
        return 0.0

    val_rmse = rmse(yt, yp)
    if normalization == "range":
        denom = np.ptp(yt)
        return float(val_rmse / denom) if denom > 0 else 0.0
    elif normalization == "mean":
        denom = np.mean(yt)
        return float(val_rmse / denom) if denom != 0 else 0.0
    else:
        raise ValueError(f"Bilinmeyen normalizasyon tipi: '{normalization}'. 'range' veya 'mean' kullanın.")


def r2_score(y_true: Union[np.ndarray, pd.Series], y_pred: Union[np.ndarray, pd.Series]) -> float:
    """Coefficient of Determination (R^2)."""
    yt = _to_numpy_1d(y_true)
    yp = _to_numpy_1d(y_pred)
    if len(yt) == 0:
        return 0.0
    ss_res = np.sum((yt - yp) ** 2)
    ss_tot = np.sum((yt - np.mean(yt)) ** 2)
    if ss_tot == 0.0:
        return 1.0 if ss_res == 0.0 else 0.0
    return float(1.0 - (ss_res / ss_tot))


def quantile_loss(
    y_true: Union[np.ndarray, pd.Series],
    y_pred: Union[np.ndarray, pd.Series],
    q: float = 0.5
) -> float:
    """Quantile Loss (Pinball Loss) for quantile q in (0, 1)."""
    if not 0.0 < q < 1.0:
        raise ValueError("Quantile q must be strictly between 0 and 1.")
    yt = _to_numpy_1d(y_true)
    yp = _to_numpy_1d(y_pred)
    if len(yt) == 0:
        return 0.0
    diff = yt - yp
    loss = np.maximum(q * diff, (q - 1.0) * diff)
    return float(np.mean(loss))


def pinball_loss(
    y_true: Union[np.ndarray, pd.Series],
    y_pred: Union[np.ndarray, pd.Series],
    quantile: float = 0.5
) -> float:
    """Alias for quantile_loss."""
    return quantile_loss(y_true, y_pred, q=quantile)


def distribution_stats(data: Union[np.ndarray, pd.Series, list]) -> Dict[str, float]:
    """Computes statistical distribution descriptors."""
    d = _to_numpy_1d(data)
    d = d[~np.isnan(d)]
    if len(d) == 0:
        return {
            "mean": 0.0, "std": 0.0, "median": 0.0,
            "skewness": 0.0, "kurtosis": 0.0,
            "p10": 0.0, "p25": 0.0, "p75": 0.0, "p90": 0.0,
            "iqr": 0.0, "min": 0.0, "max": 0.0, "count": 0
        }

    p25, p50, p75 = np.percentile(d, [25, 50, 75])
    p10, p90 = np.percentile(d, [10, 90])

    return {
        "mean": float(np.mean(d)),
        "std": float(np.std(d, ddof=1)) if len(d) > 1 else 0.0,
        "median": float(p50),
        "skewness": float(stats.skew(d)) if len(d) > 2 else 0.0,
        "kurtosis": float(stats.kurtosis(d)) if len(d) > 3 else 0.0,
        "p10": float(p10),
        "p25": float(p25),
        "p75": float(p75),
        "p90": float(p90),
        "iqr": float(p75 - p25),
        "min": float(np.min(d)),
        "max": float(np.max(d)),
        "count": int(len(d))
    }


def error_distribution(
    y_true: Union[np.ndarray, pd.Series],
    y_pred: Union[np.ndarray, pd.Series],
    bins: int = 20
) -> Dict[str, Any]:
    """Computes residual/error analysis."""
    yt = _to_numpy_1d(y_true)
    yp = _to_numpy_1d(y_pred)
    errors = yt - yp

    d_stats = distribution_stats(errors)
    counts, bin_edges = np.histogram(errors, bins=bins, density=False)
    density, _ = np.histogram(errors, bins=bins, density=True)

    return {
        "errors": errors,
        "stats": d_stats,
        "hist_counts": counts.tolist(),
        "hist_density": density.tolist(),
        "bin_edges": bin_edges.tolist(),
        "mae": mae(yt, yp),
        "rmse": rmse(yt, yp),
        "wape": wape(yt, yp),
        "mape": mape(yt, yp),
        "r2": r2_score(yt, yp),
    }


__all__ = [
    "mae",
    "rmse",
    "wape",
    "mape",
    "nrmse",
    "r2_score",
    "quantile_loss",
    "pinball_loss",
    "distribution_stats",
    "error_distribution",
]
