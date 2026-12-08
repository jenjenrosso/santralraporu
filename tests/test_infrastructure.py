"""
Unit tests for infrastructure layer (database, parquet_store, query_engine, cache, memory)
"""

import os
import tempfile
import pandas as pd
import pytest
from infrastructure.database import get_sqlite_connection, db_transaction
from infrastructure.parquet_store import save_parquet_atomic, read_parquet_safe
from infrastructure.cache import safe_cache_data
from infrastructure.memory import release_dataframes, get_object_memory_mb

def test_sqlite_infrastructure():
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = os.path.join(tmp_dir, "test.db")
        with db_transaction(db_path) as conn:
            conn.execute("CREATE TABLE test (id INTEGER PRIMARY KEY, name TEXT);")
            conn.execute("INSERT INTO test (name) VALUES ('Alpha');")
        
        conn2 = get_sqlite_connection(db_path)
        row = conn2.execute("SELECT name FROM test WHERE id = 1;").fetchone()
        assert row["name"] == "Alpha"
        conn2.close()

def test_parquet_store_infrastructure():
    with tempfile.TemporaryDirectory() as tmp_dir:
        pq_path = os.path.join(tmp_dir, "test.parquet")
        df = pd.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]})
        save_parquet_atomic(df, pq_path)
        
        df_read = read_parquet_safe(pq_path)
        assert len(df_read) == 3
        assert list(df_read["a"]) == [1, 2, 3]

def test_cache_infrastructure():
    call_count = 0
    @safe_cache_data()
    def calculate(x):
        nonlocal call_count
        call_count += 1
        return x * 2

    assert calculate(5) == 10
    assert hasattr(calculate, "clear")
    calculate.clear()


def test_cache_wrapper_recomputes_after_clear():
    """safe_cache_data sarmalayıcısı .clear() sonrası yeniden hesaplamalı (passthrough sözleşmesi)."""
    calls = []
    @safe_cache_data(ttl=3600)
    def load(tag):
        calls.append(tag)
        return f"data-{tag}"

    assert load("a") == "data-a"
    load.clear()
    assert load("a") == "data-a"
    assert calls == ["a", "a"]


def test_read_parquet_safe_missing_file_fail_closed():
    """Var olmayan parquet sessizce boş DataFrame dönmeli (view katmanı guard'layacak)."""
    df = read_parquet_safe(os.path.join("yok", "boyle-bir-dosya.parquet"))
    assert df is not None
    assert df.empty


def test_save_parquet_atomic_overwrite_roundtrip():
    """Atomik yazım üzerine yazmada mtime'ı ilerletmeli (mtime-gated cache sözleşmesi)."""
    import time
    with tempfile.TemporaryDirectory() as tmp_dir:
        pq_path = os.path.join(tmp_dir, "rt.parquet")
        save_parquet_atomic(pd.DataFrame({"a": [1]}), pq_path)
        m1 = os.stat(pq_path).st_mtime_ns
        time.sleep(0.02)
        save_parquet_atomic(pd.DataFrame({"a": [1, 2]}), pq_path)
        m2 = os.stat(pq_path).st_mtime_ns
        assert m2 > m1
        assert len(read_parquet_safe(pq_path)) == 2

def test_memory_infrastructure():
    df = pd.DataFrame({"col": range(1000)})
    mem_mb = get_object_memory_mb(df)
    assert mem_mb > 0
    release_dataframes(df)


def test_query_engine_rejects_bad_inputs():
    """Allowlist kilidi: kötü memory_limit/kolon/data_dir ValueError vermeli."""
    import pytest
    from infrastructure.query_engine import QueryEngine

    with pytest.raises(ValueError):
        QueryEngine(memory_limit="2GB; DROP TABLE x;--")
    with pytest.raises(ValueError):
        QueryEngine(memory_limit="unlimited")
    with pytest.raises(ValueError):
        QueryEngine(data_dir="data'; DROP--")

    qe = QueryEngine()
    with pytest.raises(ValueError):
        qe.load_scada_data("P", columns=['x"; DROP TABLE y;--'])
    with pytest.raises(ValueError):
        qe.load_scada_data("P", columns=["  "])


def test_query_engine_hive_roundtrip_with_columns():
    """Meşru girdiler allowlist'ten geçer: hive parquet okuma + kolon pushdown."""
    from infrastructure.query_engine import QueryEngine

    with tempfile.TemporaryDirectory() as tmp_dir:
        part_dir = os.path.join(tmp_dir, "scada", "plant_id=PB", "year=2026", "month=1")
        os.makedirs(part_dir)
        ts = pd.date_range("2026-01-01", periods=6, freq="10min")
        df = pd.DataFrame({
            "PCTimeStamp": ts,
            "Turbine": ["T01"] * 6,
            "Active Power Avg.": [100.0, 200.0, 300.0, 400.0, 500.0, 600.0],
        })
        df.to_parquet(os.path.join(part_dir, "part.parquet"), index=False)

        qe = QueryEngine(data_dir=tmp_dir, memory_limit="512MB")
        try:
            out = qe.load_scada_data("PB", columns=["PCTimeStamp", "Active Power Avg."])
            assert len(out) == 6
            assert "plant_id" not in out.columns
            out_all = qe.load_scada_data("PB")
            assert len(out_all) == 6
        finally:
            qe.close()
        # close() idempotent olmalı
        qe.close()


def test_save_parquet_atomic_retries_transient_permission_error(tmp_path, monkeypatch):
    """Windows geçici dosya kilidi (WinError 5) sonrası yeniden deneme ile başarı sağlanmalı."""
    import infrastructure.parquet_store as ps

    pq_path = str(tmp_path / "locked_event.parquet")
    save_parquet_atomic(pd.DataFrame({"a": [1]}), pq_path)

    real_replace = os.replace
    attempts = {"n": 0}

    def flaky_replace(src, dst):
        attempts["n"] += 1
        if attempts["n"] <= 2:
            raise PermissionError(13, "Access is denied", src, 5, dst)
        return real_replace(src, dst)

    monkeypatch.setattr(ps.os, "replace", flaky_replace)
    monkeypatch.setattr(ps.time, "sleep", lambda _s: None)

    save_parquet_atomic(pd.DataFrame({"a": [1, 2, 3]}), pq_path)
    assert attempts["n"] == 3
    out = read_parquet_safe(pq_path)
    assert list(out["a"]) == [1, 2, 3]
    # Artık geçici dosya bırakmamalı
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp.parquet")]


def test_save_parquet_atomic_cleans_tmp_when_lock_persists(tmp_path, monkeypatch):
    """Kalıcı dosya kilidinde hata fırlatılmalı ve geçici .tmp.parquet temizlenmeli."""
    import infrastructure.parquet_store as ps

    pq_path = str(tmp_path / "always_locked.parquet")

    def always_fail(src, dst):
        raise PermissionError(13, "Access is denied", src, 5, dst)

    monkeypatch.setattr(ps.os, "replace", always_fail)
    monkeypatch.setattr(ps.time, "sleep", lambda _s: None)

    with pytest.raises(PermissionError):
        save_parquet_atomic(pd.DataFrame({"a": [1]}), pq_path)
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp.parquet")]
