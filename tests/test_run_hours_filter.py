"""
Regresyon kilitleri: pitch anomalisi yalnızca tam-çalışır dilimlerde.
- Duruş dilimindeki tüylenmiş pitch (25°) ortalamayı kirletemez.
- run kolonu yoksa eski davranış (tüm dilimler) korunur.
"""
import numpy as np
import pandas as pd


def _apply_run_filter(df, run_col):
    """tab_pitch.py ile aynı kural (üretim kodunun aynası değil, sözleşmesi)."""
    if run_col is None:
        return df
    vals = pd.to_numeric(df[run_col], errors="coerce")
    return df[vals.fillna(0) >= 599.0].copy()


def test_stopped_slices_excluded():
    df = pd.DataFrame({
        "Turbine": ["T19"] * 10,
        "Pitch": [1.0] * 6 + [25.0] * 4,  # 6 çalışır + 4 tüylenmiş (duruş)
        "HourCounters Average Run Avg.": [600.0] * 6 + [0.0] * 4,
    })
    out = _apply_run_filter(df, "HourCounters Average Run Avg.")
    assert len(out) == 6
    assert abs(out["Pitch"].mean() - 1.0) < 1e-9
    # Filtresiz ortalama kirli olurdu (kanıt: 10.6) — filtre şart
    assert abs(df["Pitch"].mean() - 10.6) < 1e-9


def test_no_run_column_keeps_legacy_behavior():
    df = pd.DataFrame({"Turbine": ["T01"] * 3, "Pitch": [1.0, 2.0, 25.0]})
    out = _apply_run_filter(df, None)
    assert len(out) == 3


def test_partial_and_nan_run_excluded():
    df = pd.DataFrame({
        "Turbine": ["T01"] * 5,
        "Pitch": [1.0] * 5,
        "HourCounters Average Run Avg.": [600.0, 608.0, 300.0, float("nan"), 0.0],
    })
    out = _apply_run_filter(df, "HourCounters Average Run Avg.")
    assert len(out) == 2  # 600 + 608 (tam/uzun aralık); kısık/NaN/sıfır elenir


def test_run_filter_present_in_pitch_tab():
    """Üretim kodu kuralı içermeli (kaybolursa test kızarır)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent
           / "views" / "components" / "fault_notification" / "tab_pitch.py").read_text(encoding="utf-8")
    assert "599.0" in src
    # PAKET 6: literal tarama tekilleştirildi — merkezi yardımcı kabul edilir.
    assert ("hourcounters average run" in src.lower() or "resolve_run_counter_col" in src)


def test_run_filter_present_in_power_curve_tab():
    """Güç eğrisi anomalisi de tam-çalışır dilimlere bakmalı."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent
           / "views" / "components" / "fault_notification" / "tab_power_curve.py").read_text(encoding="utf-8")
    assert "599.0" in src
    # PAKET 6: literal tarama tekilleştirildi — merkezi yardımcı kabul edilir.
    assert ("hourcounters average run" in src.lower() or "resolve_run_counter_col" in src)
