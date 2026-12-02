"""
Memory Management Infrastructure Module
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

import gc
import sys
import logging
from typing import Any
import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)


def release_dataframes(*dfs: Any) -> None:
    """Bellekteki büyük DataFrame ve numpy dizilerini temizler ve çöp toplayıcıyı tetikler."""
    for df in dfs:
        if df is not None:
            del df
    gc.collect()


def get_object_memory_mb(obj: Any) -> float:
    """Verilen nesnenin yaklaşık bellek tüketimini megabayt (MB) cinsinden döndürür."""
    if hasattr(obj, 'memory_usage'):
        try:
            return float(obj.memory_usage(deep=True).sum()) / (1024 * 1024)
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] get_object_memory_mb: %s", e)
    return float(sys.getsizeof(obj)) / (1024 * 1024)


def optimize_dtypes(df: pd.DataFrame, convert_categories: bool = True, inplace: bool = False) -> pd.DataFrame:
    """
    DataFrame'in bellek tüketimini (RAM) veri hassasiyetini bozmadan optimize eder:
    - float64 -> float32
    - int64 -> int16 veya int32
    - Düşük kardinaliteli object/string -> category
    Zaman damgası (datetime64) sütunları korunur.
    """
    if df is None or df.empty:
        return df

    initial_mem = get_object_memory_mb(df)
    optimized_df = df if inplace else df.copy()

    for col in optimized_df.columns:
        col_type = optimized_df[col].dtype

        # 1. Float downcasting (float64 -> float32)
        if col_type == 'float64':
            optimized_df[col] = optimized_df[col].astype(np.float32)

        # 2. Integer downcasting (int64 -> int16 or int32)
        elif col_type == 'int64':
            c_min = optimized_df[col].min()
            c_max = optimized_df[col].max()
            if c_min >= np.iinfo(np.int16).min and c_max <= np.iinfo(np.int16).max:
                optimized_df[col] = optimized_df[col].astype(np.int16)
            elif c_min >= np.iinfo(np.int32).min and c_max <= np.iinfo(np.int32).max:
                optimized_df[col] = optimized_df[col].astype(np.int32)

        # 3. Categorical conversion for string/object
        elif convert_categories and (pd.api.types.is_string_dtype(optimized_df[col]) or col_type == 'object'):
            # Datetime ise çevirme
            if pd.api.types.is_datetime64_any_dtype(optimized_df[col]):
                continue
            num_unique = optimized_df[col].nunique(dropna=False)
            num_total = len(optimized_df[col])
            # Tekil eleman sayısı toplamın %20'sinden azsa ve <1000 ise category yap
            if num_total > 0 and (num_unique / num_total < 0.20) and num_unique < 1000:
                optimized_df[col] = optimized_df[col].astype('category')


    # Gap_Filled bayrağı: object (Python bool + NaN, ~35 MB) yerine
    # nullable boolean (~1 MB). Değerler ve NaN korunur; okuyucular
    # (.fillna(False), == True) aynen çalışır.
    try:
        if 'Gap_Filled' in optimized_df.columns and str(optimized_df['Gap_Filled'].dtype) != 'boolean':
            optimized_df['Gap_Filled'] = optimized_df['Gap_Filled'].astype('boolean')
    except Exception as ex_gap:
        logger.debug("Gap_Filled dönüşümü atlandı: %s", ex_gap)

    final_mem = get_object_memory_mb(optimized_df)
    savings = (1 - final_mem / initial_mem) * 100 if initial_mem > 0 else 0
    logger.debug(f"DataFrame optimize edildi: {initial_mem:.1f} MB -> {final_mem:.1f} MB (%{savings:.1f} tasarruf)")
    return optimized_df


# Hiçbir kodun değerini okumadığı ölü SCADA kolonları (ölçüldü).
# Dosyada durur; yalnızca RAM'e alınırken budanır.
DEAD_SCADA_COLS = frozenset({
    'Blades BladeA Load',
    'Blades BladeB Load',
    'Blades BladeC Load',
    'Blades BladeA StdLoad',
    'Blades BladeB StdLoad',
    'Blades BladeC StdLoad',
    'Ambient WindDir Relative Avg.',
    'Ambient WindSpeed StdDev',
    'Blades PitchAngle StdDev',
    'Production LatestAverage Total Reactive Power Avg.',
    'Generator Phase1 Temp. Avg.',
    'Generator Phase2 Temp. Avg.',
    'Generator Phase3 Temp. Avg.',
})


def prune_dead_scada_cols(df: pd.DataFrame) -> pd.DataFrame:
    """Oturuma/analize girmeden ölü kolonları düşürür (dosyaya dokunmaz)."""
    if df is None or getattr(df, 'empty', True):
        return df
    drop = [c for c in DEAD_SCADA_COLS if c in df.columns]
    if not drop:
        return df
    logger.debug(f"Ölü kolon budandı ({len(drop)}): {sorted(drop)}")
    return df.drop(columns=drop)
