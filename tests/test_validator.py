"""
Tests for DataValidator
"""
import pandas as pd
import numpy as np
import pytest
from src.data.data_validator import DataValidator, ValidationReport


def test_validator_with_valid_data():
    df = pd.DataFrame({
        "Timestamp": pd.date_range("2026-01-01", periods=10, freq="10min"),
        "WindSpeed": np.array([4.0, 5.5, 6.0, 7.2, 8.0, 9.5, 10.0, 11.0, 12.0, 10.5]),
        "ActivePower": np.array([100.0, 300.0, 500.0, 800.0, 1200.0, 1800.0, 2200.0, 2800.0, 3300.0, 2500.0]),
        "PitchAngle": np.zeros(10),
        "Turbine": ["T01"] * 10
    })

    validator = DataValidator()
    report = validator.validate_scada(df)

    assert isinstance(report, ValidationReport)
    assert report.is_valid is True
    assert report.total_rows == 10
    assert len(report.missing_critical_columns) == 0


def test_validator_with_missing_columns():
    df = pd.DataFrame({
        "SomeColumn": [1, 2, 3]
    })
    validator = DataValidator()
    report = validator.validate_scada(df)

    assert report.is_valid is False
    assert len(report.missing_critical_columns) > 0


def test_validator_out_of_range_and_outliers():
    df = pd.DataFrame({
        "Timestamp": pd.date_range("2026-01-01", periods=20, freq="10min"),
        "WindSpeed": [7.0] * 19 + [99.0],  # Out of range (>45) and outlier
        "ActivePower": [1000.0] * 19 + [-200.0],  # Out of range (< -50)
        "Turbine": ["T01"] * 20
    })

    validator = DataValidator()
    report = validator.validate_scada(df)

    assert report.is_valid is False
    anom_types = [a.anomaly_type for a in report.anomalies]
    assert "range" in anom_types
    assert "outlier_iqr" in anom_types
