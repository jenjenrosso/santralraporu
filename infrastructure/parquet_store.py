"""
Parquet Store Infrastructure Module
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

import os
import tempfile
import logging
from typing import Optional, List
import pandas as pd
from config.settings import settings

logger = logging.getLogger("ParquetStore")

def save_parquet_atomic(df: pd.DataFrame, target_path: str, compression: str = None, row_group_size: int = 50_000) -> None:
    """
    DataFrame'i diske atomik olarak yazar (önce geçici dosyaya yazar, ardından os.replace ile taşır).
    Bu sayede işlem anında elektrik kesilse veya UI kapansa dahi dosya bozulması (corruption) önlenir.
    PyArrow tarih pushdown verimliliği için varsayılan row_group_size=50_000 uygulanır.
    """
    target_dir = os.path.dirname(os.path.abspath(target_path))
    os.makedirs(target_dir, exist_ok=True)

    tmp_file = tempfile.NamedTemporaryFile(dir=target_dir, delete=False, suffix=".tmp.parquet")
    tmp_path = tmp_file.name
    tmp_file.close()

    comp = compression or settings.parquet_compression
    try:
        try:
            df.to_parquet(tmp_path, index=False, compression=comp, row_group_size=row_group_size)
        except TypeError:
            df.to_parquet(tmp_path, index=False, compression=comp)
        os.replace(tmp_path, target_path)
    except Exception as ex:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise ex

def read_parquet_safe(target_path: str, columns: Optional[List[str]] = None) -> pd.DataFrame:
    """Parquet dosyasını güvenli bir şekilde okur."""
    if not os.path.exists(target_path):
        return pd.DataFrame()
    try:
        return pd.read_parquet(target_path, columns=columns)
    except Exception as ex:
        logger.error(f"Parquet okuma hatası ({target_path}): {ex}")
        return pd.DataFrame()
