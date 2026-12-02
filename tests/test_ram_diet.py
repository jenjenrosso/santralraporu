"""
RAM diyeti sözleşme testleri: sayısal daraltma kayması < 1e-6, kategori yok.
"""
import numpy as np
import pandas as pd

from infrastructure.memory import optimize_dtypes


def _synthetic(n=20000):
    rng = np.random.default_rng(11)
    return pd.DataFrame({
        "Turbine": rng.choice([f"T{i:02d}" for i in range(1, 30)], n),
        "Power": rng.uniform(0, 3000, n) + 0.123456,
        "Wind": rng.uniform(0, 25, n) + 0.987654,
        "Stamp": pd.date_range("2026-01-01", periods=n, freq="10min"),
    })


def test_numeric_only_diet_bounds_shift():
    """float64->float32 toplam kayması göreli 1e-6 altında kilitlenir."""
    df = _synthetic()
    opt = optimize_dtypes(df, convert_categories=False)
    for col in ["Power", "Wind"]:
        s64 = float(df[col].sum())
        s32 = float(opt[col].sum())
        assert abs(s64 - s32) / s64 < 1e-6, (col, s64, s32)
    # groupby düzeni ve anahtarları aynı
    g64 = df.groupby("Turbine")["Power"].sum()
    g32 = opt.groupby("Turbine")["Power"].sum()
    assert list(g64.index) == list(g32.index)
    assert (g64 / g32.replace(0, np.nan) - 1).abs().max() < 1e-6


def test_no_categorical_and_shape_preserved():
    """Kategori dönüşümü yok; satır/sütun/null deseni aynı."""
    df = _synthetic()
    opt = optimize_dtypes(df, convert_categories=False)
    assert not any(str(t) == "category" for t in opt.dtypes)
    assert opt.shape == df.shape
    assert list(opt.columns) == list(df.columns)
    pd.testing.assert_series_equal(opt["Turbine"], df["Turbine"])
    assert str(opt["Power"].dtype) == "float32"


def test_plant_load_returns_dieted_frame():
    """load_scada_for_plant diyetli çerçeve döner (gerçek dosya)."""
    from services.plant_data_service import load_scada_for_plant

    df, recent = load_scada_for_plant("2 - Bandirma WPP")
    assert df is not None and not df.empty
    assert not any(str(t) == "category" for t in df.dtypes)
    assert recent is None or not recent.empty
