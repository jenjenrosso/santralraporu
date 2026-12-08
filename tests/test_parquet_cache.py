"""
Faz 3 kilit testleri: parquet önbellek sözleşmesi.
- mtime değişince ıska (bayat okuma yok)
- çağıran mutasyonu önbelleği kirletemez
- aynı dosya tekrarında disk okuması atlanır (önbellek çalışır)
"""
import os
import time
import pandas as pd

from loaders import parquet_loader as pl


def _make_parquet(tmp_path, values):
    p = tmp_path / "s.parquet"
    ts = pd.date_range("2026-01-01", periods=len(values), freq="10min")
    pd.DataFrame({"PCTimeStamp": ts, "Power": values}).to_parquet(p, index=False)
    return str(p)


def test_cache_hit_returns_equal_data(tmp_path):
    path = _make_parquet(tmp_path, [1.0, 2.0, 3.0])
    a = pl.load_parquet_cached(path)
    b = pl.load_parquet_cached(path)
    pd.testing.assert_frame_equal(a, b)
    assert len(a) == 3


def test_caller_mutation_does_not_pollute_cache(tmp_path):
    path = _make_parquet(tmp_path, [1.0, 2.0, 3.0])
    a = pl.load_parquet_cached(path)
    a["Power"] = -999.0
    a.loc[0, "Power"] = -999.0
    b = pl.load_parquet_cached(path)
    assert (b["Power"] == [1.0, 2.0, 3.0]).all()


def test_mtime_change_invalidates(tmp_path):
    path = _make_parquet(tmp_path, [1.0, 2.0, 3.0])
    assert len(pl.load_parquet_cached(path)) == 3
    time.sleep(0.02)
    ts = pd.date_range("2026-01-01", periods=5, freq="10min")
    pd.DataFrame({"PCTimeStamp": ts, "Power": [1.0] * 5}).to_parquet(path, index=False)
    out = pl.load_parquet_cached(path)
    assert len(out) == 5


def test_date_filter_and_columns_passthrough(tmp_path):
    path = _make_parquet(tmp_path, [10.0, 20.0, 30.0, 40.0])
    import datetime
    out = pl.load_parquet_cached(
        path,
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 1, 1),
        columns=["Power"],
    )
    assert list(out.columns) == ["Power"]
    assert len(out) == 4
    assert pl.load_parquet_cached("/yok/boyle-bir-dosya.parquet").empty


def test_get_parquet_date_bounds_event_schema(tmp_path):
    """İlk sütunu Turbine olan event.parquet (Time from / Time to) tarih sınırları doğru dönmeli."""
    import datetime

    ev_path = tmp_path / "event.parquet"
    df_ev = pd.DataFrame(
        {
            "Turbine": ["WTG01", "WTG02"],
            "Category": ["Manufacturer", "Utility"],
            "Time from": pd.to_datetime(["2026-01-01 00:10:00", "2026-11-30 23:20:00"]),
            "Time to": pd.to_datetime(["2026-01-01 01:00:00", "2026-12-01 00:00:00"]),
        }
    )
    df_ev.to_parquet(ev_path, index=False)

    d_min, d_max = pl.get_parquet_date_bounds(str(ev_path))
    assert d_min == datetime.date(2026, 1, 1)
    assert d_max == datetime.date(2026, 12, 1)
