"""
Parquet Store Infrastructure Module
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

import gc
import os
import time
import tempfile
import logging
from typing import Optional, List
import pandas as pd
from config.settings import settings

logger = logging.getLogger("ParquetStore")

_TRANSIENT_WINERRORS = {5, 32, 33}


def _replace_with_retry(
    src: str,
    dst: str,
    retry_delays: tuple = (0.15, 0.25, 0.4, 0.6, 0.8, 1.0),
) -> None:
    """
    Windows'ta PyArrow dosya tutamacı, Windows Defender taraması veya eşzamanlı
    arka plan okuması kaynaklı anlık WinError 5 / 32 kilitlerine karşı artan
    beklemeli atomik `os.replace` yürütür.
    """
    last_err = None
    total_attempts = len(retry_delays) + 1
    for attempt in range(total_attempts):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            is_transient = isinstance(exc, PermissionError) or (
                getattr(exc, "winerror", None) in _TRANSIENT_WINERRORS
            )
            if not is_transient or attempt >= len(retry_delays):
                raise
            last_err = exc
            delay = retry_delays[attempt]
            logger.warning(
                "Atomik Parquet taşıma geçici kilit nedeniyle bekletiliyor "
                "(deneme %d/%d, %.2fs): %s -> %s (%s)",
                attempt + 1,
                total_attempts,
                delay,
                src,
                dst,
                exc,
            )
            gc.collect()
            if os.path.exists(dst):
                try:
                    os.chmod(dst, 0o666)
                except OSError:
                    pass
            time.sleep(delay)
    if last_err is not None:
        raise last_err


def save_parquet_atomic(df: pd.DataFrame, target_path: str, compression: str = None, row_group_size: int = 50_000) -> None:
    """
    DataFrame'i diske atomik olarak yazar (önce geçici dosyaya yazar, ardından yeniden
    denemeli os.replace ile taşır). Bu sayede işlem anında elektrik kesilse veya UI
    kapansa dahi dosya bozulması (corruption) önlenir; Windows anlık dosya kilitleri
    (WinError 5 / 32) güvenle aşılır.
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
        _replace_with_retry(tmp_path, target_path)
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
