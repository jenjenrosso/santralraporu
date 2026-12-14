import os
import threading
import time
from collections import OrderedDict

import pyarrow.parquet as pq
import pandas as pd

from infrastructure.memory import optimize_dtypes

_DATE_BOUNDS_CACHE: "OrderedDict[tuple, tuple]" = OrderedDict()
_DATE_BOUNDS_MAX = 128


def get_parquet_date_bounds(path: str):
    """Parquet dosyasının tamamını RAM'e açmadan sadece zaman sütununu okuyarak min ve max tarihi döndürür."""
    if not os.path.exists(path):
        return None, None
    try:
        mtime_ns = os.stat(path).st_mtime_ns
    except OSError:
        return None, None

    cache_key = (path, mtime_ns)
    with _PQ_LOCK:
        cached = _DATE_BOUNDS_CACHE.get(cache_key)
        if cached is not None:
            _DATE_BOUNDS_CACHE.move_to_end(cache_key)
            return cached

    try:
        import pyarrow as pa
        meta = pq.read_metadata(path)
        schema = pq.read_schema(path)
        names = list(meta.schema.names)
        time_col = None
        end_col = None
        for name in names:
            l = name.lower().strip()
            if 'pctimestamp' in l or 'timestamp' in l or l in ('time', 'time from', 'start time', 'start', 'date', 'tarih') or 'tarih' in l:
                time_col = name
                break
        if not time_col:
            for field in schema:
                if pa.types.is_timestamp(field.type) or pa.types.is_date(field.type):
                    time_col = field.name
                    break
        if not time_col:
            time_col = names[0]

        for name in names:
            l = name.lower().strip()
            if l in ('time to', 'end time', 'end'):
                end_col = name
                break

        read_cols = [time_col] + ([end_col] if end_col and end_col != time_col else [])
        t = pq.read_table(path, columns=read_cols)
        s = pd.to_datetime(t[time_col].to_pandas(), errors='coerce').dropna()
        if s.empty:
            return None, None
        min_ts = s.min()
        max_ts = s.max()
        if end_col and end_col in read_cols:
            s_end = pd.to_datetime(t[end_col].to_pandas(), errors='coerce').dropna()
            if not s_end.empty and s_end.max() > max_ts:
                max_ts = s_end.max()
        bounds = (min_ts.date(), max_ts.date())
        with _PQ_LOCK:
            _DATE_BOUNDS_CACHE[cache_key] = bounds
            _DATE_BOUNDS_CACHE.move_to_end(cache_key)
            while len(_DATE_BOUNDS_CACHE) > _DATE_BOUNDS_MAX:
                _DATE_BOUNDS_CACHE.popitem(last=False)
        return bounds
    except Exception:
        return None, None

def load_parquet_cached(path: str, start_date=None, end_date=None, columns=None, copy: bool = True, column_profile: str = "full") -> pd.DataFrame:
    """Önbellekli parquet okuma: anahtar = yol + dosya-mtime + filtreler + sutunlar.

    Faz 3: dosya değişince mtime anahtarı ıskalar (bayat okuma yok);
    varsayılan olarak `.copy()` ile izole edilir (çağıran mutasyonu
    önbelleği kirletemez). Salt-okunur hızlı yol için `copy=False` verilebilir.

    M2 dar sütun: `columns` açık verilirse aynen o kullanılır (eski davranış).
    Verilmezse ve `column_profile != "full"` ise şema okunup profile göre
    çözümlenmiş sütunlar diskten okunur; önbellek anahtarı çözümlenmiş
    sütun demetini içerdiği için dar profil ile "full" profil birbirini
    ASLA ezmez.
    """
    try:
        mtime_ns = os.stat(path).st_mtime_ns
    except OSError:
        return pd.DataFrame()
    cols = tuple(columns) if columns is not None else None
    if cols is None:
        from config.scada_column_profiles import normalize_profile_name as _np, resolve_columns_for_profile as _rp
        _names = column_profile if isinstance(column_profile, (list, tuple, set, frozenset)) else [column_profile]
        _names = [_np(n) for n in _names]
        if "full" not in _names:
            try:
                import pyarrow.parquet as _pq
                _snames = list(_pq.ParquetFile(path).schema_arrow.names)
            except Exception:
                _snames = []
            if _snames:
                _res = _rp(_snames, list(column_profile) if isinstance(column_profile, (list, tuple, set, frozenset)) else column_profile)
                # Bos cozumleme = guvensiz daraltma yapma, tam okumaya dus.
                cols = tuple(_res) if _res else None
    df = _cached_parquet_read(
        path,
        mtime_ns,
        "" if start_date is None else str(start_date),
        "" if end_date is None else str(end_date),
        cols,
    )
    return df.copy() if copy else df


# İki kademeli el önbelleği: büyük SCADA çerçeveleri (1 yuva) ile küçük/orta
# dosyalar (event, daily_summary vb., <50 MB, 8 yuva) birbirini ezmez.
_PQ_SMALL_CACHE: "OrderedDict[tuple, tuple]" = OrderedDict()
_PQ_LARGE_CACHE: "OrderedDict[tuple, tuple]" = OrderedDict()
_PQ_LOCK = threading.Lock()
_PQ_TTL_SEC = 3600
_PQ_SMALL_MAX_ENTRIES = 8
_PQ_LARGE_MAX_ENTRIES = 1
_PQ_LARGE_THRESHOLD_BYTES = 50 * 1024 * 1024


def _df_mem_bytes(df: pd.DataFrame) -> int:
    try:
        return int(df.memory_usage(index=True, deep=False).sum())
    except Exception:
        return 0


def _cached_parquet_read(path: str, mtime_ns: int, start_iso: str, end_iso: str, columns) -> pd.DataFrame:
    # Önbellek daraltılmış RAM diyetiyle tutulur (float64->float32):
    # her kayıt ~yarı yer kaplar; kategori dönüşümü kapalı (sıralama/
    # groupby düzenini bozmaması için). Ölçülen: Bandırma SCADA ~1655->~830 MB.
    key = (path, mtime_ns, start_iso, end_iso, columns)
    now = time.monotonic()
    with _PQ_LOCK:
        for cache in (_PQ_LARGE_CACHE, _PQ_SMALL_CACHE):
            hit = cache.get(key)
            if hit is not None:
                ts, df = hit
                if now - ts < _PQ_TTL_SEC:
                    cache.move_to_end(key)
                    return df
                cache.pop(key, None)
    df = optimize_dtypes(
        _load_parquet_uncached(
            path,
            start_date=start_iso or None,
            end_date=end_iso or None,
            columns=list(columns) if columns is not None else None,
        ),
        convert_categories=False,
        inplace=True,
    )
    is_large = _df_mem_bytes(df) >= _PQ_LARGE_THRESHOLD_BYTES
    with _PQ_LOCK:
        if is_large:
            _PQ_LARGE_CACHE[key] = (now, df)
            _PQ_LARGE_CACHE.move_to_end(key)
            while len(_PQ_LARGE_CACHE) > _PQ_LARGE_MAX_ENTRIES:
                _PQ_LARGE_CACHE.popitem(last=False)
        else:
            _PQ_SMALL_CACHE[key] = (now, df)
            _PQ_SMALL_CACHE.move_to_end(key)
            while len(_PQ_SMALL_CACHE) > _PQ_SMALL_MAX_ENTRIES:
                _PQ_SMALL_CACHE.popitem(last=False)
    return df


def _clear_pq_cache() -> None:
    with _PQ_LOCK:
        _PQ_SMALL_CACHE.clear()
        _PQ_LARGE_CACHE.clear()


_cached_parquet_read.clear = _clear_pq_cache  # type: ignore[attr-defined]
load_parquet_cached.clear = _clear_pq_cache  # type: ignore[attr-defined]


def _load_parquet_uncached(path: str, start_date=None, end_date=None, columns=None) -> pd.DataFrame:
    """Reads Parquet file using DuckDB for Hive-partitioned raw SCADA files, or PyArrow for legacy/imputed files."""
    if not os.path.exists(path):
        return pd.DataFrame()

    from infrastructure.memory import DEAD_SCADA_COLS

    try:
        import pyarrow.parquet as pq
        meta = pq.read_metadata(path)
        schema_names = meta.schema.names
        time_col = None
        for name in schema_names:
            l = name.lower()
            if 'pctimestamp' in l or 'timestamp' in l or l == 'time' or 'tarih' in l:
                time_col = name
                break
        if not time_col:
            time_col = schema_names[0]

        eff_columns = list(columns) if columns is not None else [c for c in schema_names if c not in DEAD_SCADA_COLS]

        filters = []
        if start_date:
            start_ts = pd.to_datetime(start_date)
            filters.append((time_col, '>=', start_ts))
        if end_date:
            end_ts = pd.to_datetime(end_date) + pd.Timedelta(days=1) - pd.Timedelta(nanoseconds=1)
            filters.append((time_col, '<=', end_ts))

        return pd.read_parquet(path, columns=eff_columns, filters=filters if filters else None)
    except Exception:
        # Fallback
        eff_columns = list(columns) if columns is not None else None
        df = pd.read_parquet(path, columns=eff_columns)
        if start_date or end_date:
            tc = None
            for c in df.columns:
                if pd.api.types.is_datetime64_any_dtype(df[c]):
                    tc = c
                    break
            if tc:
                if start_date:
                    df = df[df[tc].dt.date >= pd.to_datetime(start_date).date()]
                if end_date:
                    df = df[df[tc].dt.date <= pd.to_datetime(end_date).date()]
        return df


