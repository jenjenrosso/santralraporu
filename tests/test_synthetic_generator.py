"""
Tests for SyntheticSCADAGenerator
"""
import datetime
import pytest
from src.data.synthetic_generator import SyntheticSCADAGenerator


def test_synthetic_generator_output():
    generator = SyntheticSCADAGenerator(turbines=["T01", "T02"], rated_power_kw=3000.0)
    start = datetime.datetime(2026, 1, 1, 0, 0)
    df = generator.generate(start_date=start, days=2, freq_minutes=10)

    assert not df.empty
    # 2 days * 24 hours * 6 steps/hr * 2 turbines = 576 rows
    assert len(df) == 2 * 24 * 6 * 2
    assert "Date_Time" in df.columns
    assert "Turbine" in df.columns
    assert "WindSpeed" in df.columns
    assert "ActivePower" in df.columns
    assert "PitchAngle" in df.columns

    # Verify physical limits
    assert (df["ActivePower"] >= 0.0).all()
    assert (df["ActivePower"] <= 3000.0).all()
    assert (df["WindSpeed"] >= 0.0).all()
