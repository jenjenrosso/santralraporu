"""
Query Engine Module (DuckDB)
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu
"""

import os
import logging
import re
from typing import Optional

logger = logging.getLogger(__name__)

# Güvenlik sınırları (Faz 1 kilidi): SQL'e gömülen girdiler allowlist'ten geçer.
# Mevcut çağrıcı yoktur (kullanılmayan altyapı); doğrulama meşru girdileri
# etkilemez, yalnızca enjeksiyon desenlerini ValueError ile reddeder.
_MEMORY_LIMIT_RE = re.compile(r"^\d+(MB|GB)$")
_COLUMN_RE = re.compile(r"^[^\x00-\x1f\"';\\]+$")


def _validate_memory_limit(value: str) -> str:
    if not isinstance(value, str) or not _MEMORY_LIMIT_RE.match(value):
        raise ValueError(f"Geçersiz memory_limit (örn. '2GB', '512MB'): {value!r}")
    return value


def _validate_column(col: str) -> str:
    if not isinstance(col, str) or not col.strip() or not _COLUMN_RE.match(col):
        raise ValueError(f"Geçersiz kolon adı: {col!r}")
    if "--" in col or "/*" in col or "*/" in col:
        raise ValueError(f"Geçersiz kolon adı: {col!r}")
    return col


def _validate_data_dir(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Geçersiz data_dir: {value!r}")
    if any(c in value for c in ("'", '"', ";")):
        raise ValueError(f"Geçersiz data_dir: {value!r}")
    return value

class QueryEngine:
    """Hive-partitioned veya bellek içi SQL analizleri için DuckDB motoru."""
    def __init__(self, data_dir: str = "data", memory_limit: str = "2GB"):
        self.data_dir = _validate_data_dir(data_dir)
        self.memory_limit = _validate_memory_limit(memory_limit)
        self._conn = None

    @property
    def conn(self):
        if self._conn is None:
            import duckdb
            self._conn = duckdb.connect(':memory:')
            self._conn.execute(f"PRAGMA memory_limit='{self.memory_limit}';")
            self._conn.execute("PRAGMA threads=4;")
        return self._conn
        
    def get_scada_path(self) -> str:
        import glob as _glob
        for kok in (os.path.join(self.data_dir, "ortak", "scada_bolumlu"),
                    os.path.join(self.data_dir, "scada")):
            if _glob.glob(os.path.join(kok, "**", "*.parquet"), recursive=True):
                return os.path.join(kok, "**", "*.parquet")
        return os.path.join(self.data_dir, "ortak", "scada_bolumlu", "**", "*.parquet")
        
    def load_scada_data(self, plant_name: str, start_date=None, end_date=None, columns=None):
        import pandas as pd
        select_clause = "*"
        if columns:
            select_clause = ", ".join([f'"{_validate_column(col)}"' for col in columns])
            
        path = self.get_scada_path().replace('\\', '/')
        query = f"SELECT {select_clause} FROM read_parquet('{path}', hive_partitioning=1) WHERE plant_id = ?"
        params = [plant_name]
        
        if start_date:
            start_str = start_date.strftime('%Y-%m-%d %H:%M:%S') if hasattr(start_date, 'strftime') else str(start_date)
            query += " AND PCTimeStamp >= ?::TIMESTAMP"
            params.append(start_str)
            
        if end_date:
            end_str = end_date.strftime('%Y-%m-%d %H:%M:%S') if hasattr(end_date, 'strftime') else str(end_date)
            query += " AND PCTimeStamp <= ?::TIMESTAMP"
            params.append(end_str)
            
        df = self.conn.execute(query, params).df()
        
        for col in ['plant_id', 'year', 'month']:
            if (not columns or col not in columns) and col in df.columns:
                df = df.drop(columns=[col])
                
        return df

    def close(self):
        if self._conn is not None:
            self._conn.close()
            self._conn = None

engine: Optional[QueryEngine] = None
