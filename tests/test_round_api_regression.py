"""
Regresyon kilitleri: üretimde patlayan API yanlış kullanımları.
- Series.round(float) TypeError vermeli -> 0.5'lik bin formülü kullanılmalı.
"""
import numpy as np
import pandas as pd
import pytest


def wind_bin_half(series: pd.Series) -> pd.Series:
    """all_reports_suite.render_power_curve_report ile aynı bin formülü."""
    return (series / 0.5).round(0) * 0.5


def test_series_round_rejects_float_decimals():
    """pandas round() tam sayı dışı ondalık kabul etmez (orijinal crash)."""
    with pytest.raises(TypeError):
        pd.Series([3.2]).round(0.5)


def test_half_ms_binning_golden():
    s = pd.Series([3.0, 3.24, 3.25, 3.74, 3.75, 24.9, 25.0])
    assert list(wind_bin_half(s)) == [3.0, 3.0, 3.0, 3.5, 4.0, 25.0, 25.0]


def test_no_float_round_in_production_code():
    """Üretim kodunda .round(<kesirli>) kalıbı yasak."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    bad = []
    rx = re.compile(r"\.round\(\s*[0-9]+\.[0-9]+")
    for p in root.rglob("*.py"):
        if "__pycache__" in p.parts or ".venv" in p.parts:
            continue
        if "tests" in p.parts or "scratch" in p.parts or "archive" in p.parts:
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if rx.search(line):
                bad.append(f"{p.name}:{i}")
    assert not bad, f"Kesirli .round() kullanımı: {bad}"
