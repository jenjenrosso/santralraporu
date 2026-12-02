"""
SCADA Service
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

SCADA veri yükleme, şema çözümleme, son 30 günlük hızlı görünüm,
zaman aralığı filtreleme ve resampling işlemlerini koordine eden servis katmanı.
"""

import logging
from typing import Optional, Tuple, Dict, Any, List
import pandas as pd
from repositories.scada_repo import get_scada_repository
from services.plant_data_service import compute_recent_scada
from infrastructure.memory import optimize_dtypes

logger = logging.getLogger(__name__)


class ScadaService:
    """SCADA verisi için yüksek seviyeli veri hazırlama ve sorgu servisi."""

    def __init__(self):
        self.repo = get_scada_repository()

    def get_plant_scada(
        self,
        plant_name: str,
        columns: Optional[List[str]] = None,
        optimize_memory: bool = True
    ) -> Tuple[Optional[pd.DataFrame], Optional[pd.DataFrame]]:
        """
        Santralin tam SCADA verisini ve son 30 günlük hızlı sorgu görünümünü döner.
        Returns: (df_scada, df_scada_recent)
        """
        df_scada = self.repo.load_scada(plant_name, columns=columns)
        if df_scada is None or df_scada.empty:
            return None, None

        if optimize_memory:
            df_scada = optimize_dtypes(df_scada)

        df_recent = compute_recent_scada(df_scada, days=30)
        return df_scada, df_recent


    def get_daily_summary(self, plant_name: str) -> Optional[pd.DataFrame]:
        """Santralin günlük özet verisini döner."""
        return self.repo.load_daily_summary(plant_name)

    def filter_by_date_range(
        self,
        df: pd.DataFrame,
        start_date: Any,
        end_date: Any
    ) -> pd.DataFrame:
        """DataFrame'i belirtilen tarih aralığına göre filtreler."""
        if df is None or df.empty:
            return pd.DataFrame()

        time_col = None
        for col in df.columns:
            if pd.api.types.is_datetime64_any_dtype(df[col]):
                time_col = col
                break

        if not time_col:
            time_col = df.columns[0]
            if not pd.api.types.is_datetime64_any_dtype(df[time_col]):
                df = df.copy()
                df[time_col] = pd.to_datetime(df[time_col], errors='coerce')

        start_dt = pd.to_datetime(start_date)
        end_dt = pd.to_datetime(end_date)
        mask = (df[time_col] >= start_dt) & (df[time_col] <= end_dt)
        return df.loc[mask]

    def resample_scada(
        self,
        df: pd.DataFrame,
        freq: str = '1H',
        agg_map: Optional[Dict[str, str]] = None
    ) -> pd.DataFrame:
        """SCADA verisini belirtilen frekansta (1H, 1D vb.) yeniden örnekler."""
        if df is None or df.empty:
            return pd.DataFrame()

        df_copy = df.copy()
        time_col = None
        for col in df_copy.columns:
            if pd.api.types.is_datetime64_any_dtype(df_copy[col]):
                time_col = col
                break

        if not time_col:
            return df_copy

        df_copy = df_copy.set_index(time_col)
        if agg_map:
            resampled = df_copy.resample(freq).agg(agg_map)
        else:
            resampled = df_copy.resample(freq).mean(numeric_only=True)

        return resampled.reset_index()


_scada_service_instance = None

def get_scada_service() -> ScadaService:
    global _scada_service_instance
    if _scada_service_instance is None:
        _scada_service_instance = ScadaService()
    return _scada_service_instance
