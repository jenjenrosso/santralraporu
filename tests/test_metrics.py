"""
Tests for Model Performance and Statistical Distribution Metrics
"""
import numpy as np
import pytest
from calculators.metrics import (
    mae,
    rmse,
    wape,
    mape,
    nrmse,
    r2_score,
    quantile_loss,
    pinball_loss,
    distribution_stats,
    error_distribution,
)


def test_error_metrics_basic():
    y_true = np.array([100.0, 200.0, 300.0, 400.0])
    y_pred = np.array([110.0, 190.0, 310.0, 390.0])

    # MAE should be 10.0
    assert np.isclose(mae(y_true, y_pred), 10.0)
    # RMSE should be 10.0
    assert np.isclose(rmse(y_true, y_pred), 10.0)
    # WAPE: sum(|err|) / sum(y_true) * 100 = 40 / 1000 * 100 = 4.0%
    assert np.isclose(wape(y_true, y_pred), 4.0)
    # NRMSE: range = 300, rmse = 10 -> 10/300 = 0.03333...
    assert np.isclose(nrmse(y_true, y_pred, normalization="range"), 10.0 / 300.0)
    # NRMSE: mean = 250, rmse = 10 -> 10/250 = 0.04
    assert np.isclose(nrmse(y_true, y_pred, normalization="mean"), 10.0 / 250.0)


def test_r2_score():
    y_true = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    # Perfect match -> R2 = 1.0
    assert np.isclose(r2_score(y_true, y_true), 1.0)
    # Inverted match
    y_pred = np.array([2.0, 2.0, 3.0, 4.0, 4.0])
    assert 0.0 < r2_score(y_true, y_pred) < 1.0


def test_quantile_loss():
    y_true = np.array([10.0, 20.0, 30.0])
    y_pred = np.array([12.0, 18.0, 35.0])

    # Median pinball loss (q=0.5) is half of MAE
    ql_50 = quantile_loss(y_true, y_pred, q=0.5)
    pl_50 = pinball_loss(y_true, y_pred, quantile=0.5)
    assert np.isclose(ql_50, pl_50)
    assert np.isclose(ql_50, 0.5 * mae(y_true, y_pred))

    # P90 penalizes underprediction more heavily
    ql_90 = quantile_loss(np.array([100.0]), np.array([80.0]), q=0.9)  # underpredict by 20 -> 0.9 * 20 = 18
    assert np.isclose(ql_90, 18.0)


def test_distribution_stats():
    # Normal distribution approx
    data = np.array([1, 2, 3, 4, 5, 6, 7, 8, 9])
    stats = distribution_stats(data)

    assert stats["count"] == 9
    assert np.isclose(stats["mean"], 5.0)
    assert np.isclose(stats["median"], 5.0)
    assert np.isclose(stats["skewness"], 0.0, atol=1e-2)
    assert stats["iqr"] == 4.0


def test_error_distribution():
    y_true = np.array([10.0, 20.0, 30.0, 40.0, 50.0])
    y_pred = np.array([11.0, 19.0, 32.0, 38.0, 51.0])

    res = error_distribution(y_true, y_pred, bins=5)
    assert "errors" in res
    assert "stats" in res
    assert "hist_counts" in res
    assert "hist_density" in res
    assert "bin_edges" in res
    assert len(res["hist_counts"]) == 5
