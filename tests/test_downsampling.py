"""
LTTB downsampling kilit testleri (Faz 3).
- Çekirdek özellikler (uç nokta, uzunluk, determinizm, NaN).
- downsample_lttb DataFrame sarmalayıcı (indeks koruma).
- Kırık import regresyonu: 3 sekme modülü temiz import edilebilmeli.
"""
import numpy as np
import pandas as pd

from calculators.downsampling import lttb_downsample, downsample_lttb, _lttb_indices


def test_small_golden_indices():
    """El hesabı golden: x=[0..4], y=[0,1,0,1,0], threshold=3 -> [0,1,4]."""
    x = np.array([0.0, 1.0, 2.0, 3.0, 4.0])
    y = np.array([0.0, 1.0, 0.0, 1.0, 0.0])
    idx = _lttb_indices(x, y, 3)
    assert list(idx) == [0, 1, 4]
    xs, ys = lttb_downsample(x, y, 3)
    assert list(xs) == [0.0, 1.0, 4.0]
    assert list(ys) == [0.0, 1.0, 0.0]


def test_endpoints_length_sorted_unique():
    rng = np.random.default_rng(7)
    x = np.sort(rng.uniform(0, 30, 20000))
    y = rng.normal(1500, 300, 20000)
    idx = _lttb_indices(x, y, 3000)
    assert len(idx) == 3000
    assert idx[0] == 0 and idx[-1] == 19999
    assert (np.diff(idx) > 0).all()
    assert len(np.unique(idx)) == 3000
    xs, ys = lttb_downsample(x, y, 3000)
    assert xs[0] == x[0] and ys[-1] == y[-1]
    # Determinizm: iki çağrı aynı sonucu verir
    assert (_lttb_indices(x, y, 3000) == idx).all()


def test_threshold_passthrough_and_nan():
    x = np.array([1.0, 2.0, 3.0])
    y = np.array([1.0, 2.0, 3.0])
    xs, ys = lttb_downsample(x, y, 3000)
    assert list(xs) == [1.0, 2.0, 3.0]
    xs2, ys2 = lttb_downsample(x, y, 2)  # threshold<3 -> passthrough
    assert list(xs2) == [1.0, 2.0, 3.0]

    xn = np.array([0.0, 1.0, float("nan"), 3.0, 4.0, 5.0, 6.0])
    yn = np.array([0.0, 1.0, 0.0, 1.0, 0.0, 1.0, 0.0])
    idx = _lttb_indices(xn, yn, 3)
    assert 2 not in list(idx)  # NaN satır seçilemez
    assert len(idx) == 3


def test_downsample_lttb_dataframe_contract():
    n = 5000
    df = pd.DataFrame({
        "Wind_Plot": np.linspace(3, 25, n),
        "Power": np.linspace(0, 3000, n) + np.sin(np.linspace(0, 50, n)) * 50,
    }, index=np.arange(100, 100 + n))
    out = downsample_lttb(df, "Wind_Plot", "Power", threshold=3000)
    assert len(out) == 3000
    # Orijinal indeks korunur (customdata/hover + nokta-silme için şart)
    assert out.index[0] == 100
    assert set(out.index).issubset(set(df.index))
    assert list(out.columns) == ["Wind_Plot", "Power"]


def test_downsample_lttb_fail_open():
    df = pd.DataFrame({"a": [1.0, 2.0]})
    assert downsample_lttb(df, "yok", "Power") is df
    assert downsample_lttb(pd.DataFrame(), "a", "b").empty
    assert downsample_lttb(None, "a", "b") is None


def test_broken_tab_imports_fixed():
    """Kırık import regresyonu: sekme modülü temiz import edilebilmeli."""
    import views.components.tab_power_curve as tpc
    from utils.lttb_downsampler import downsample_lttb as shim_fn
    from calculators.downsampling import downsample_lttb as canon_fn
    assert shim_fn is canon_fn
    assert callable(getattr(tpc, "render", None))
