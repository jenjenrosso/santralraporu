"""
Event Data Repository
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Olay (Event / Alarm) günlüklerinin okunması, atomik saklanması
ve filtrelenmesini yöneten repository katmanı.
"""

import os
import glob
import logging
from typing import Optional, List
import pandas as pd
from infrastructure.parquet_store import read_parquet_safe, save_parquet_atomic

logger = logging.getLogger(__name__)


class EventRepository:
    """Olay ve alarm kayıtları için dosya/veri tabanı deposu."""

    def __init__(self, data_dir: Optional[str] = None):
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")

    def resolve_event_path(self, plant_name: str) -> Optional[str]:
        """Santrale ait event parquet dosyasının yolunu bulur."""
        clean_name = plant_name.replace(" - ", "_").replace(" ", "_")
        candidates = []
        try:
            from config.data_paths import event_path as _dp_event
            if os.path.abspath(self.data_dir) == os.path.abspath(os.path.join(os.getcwd(), "data")):
                candidates.append(str(_dp_event(plant_name)))
        except Exception:
            pass
        candidates += [
            os.path.join(self.data_dir, f"events_{plant_name}.parquet"),
            os.path.join(self.data_dir, f"events_{clean_name}.parquet"),
            os.path.join(self.data_dir, f"event_{plant_name}.parquet"),
            os.path.join(self.data_dir, f"df_event_{plant_name}.parquet"),
            os.path.join(self.data_dir, f"{plant_name}_events.parquet"),
        ]
        for c in candidates:
            if os.path.exists(c):
                return c

        pattern = os.path.join(self.data_dir, f"*event*{plant_name.split()[-1]}*.parquet")
        matches = glob.glob(pattern)
        return matches[0] if matches else None

    def load_events(self, plant_name: str) -> Optional[pd.DataFrame]:
        """Santralin olay günlüğü verisini okur."""
        path = self.resolve_event_path(plant_name)
        if not path or not os.path.exists(path):
            logger.debug(f"Olay dosyası bulunamadı: {plant_name}")
            return None
        return read_parquet_safe(path)

    def save_events(self, df: pd.DataFrame, plant_name: str) -> bool:
        """Olay günlüğü verisini atomik olarak kaydeder."""
        try:
            from config.data_paths import event_path as _dp_event2, yazima_hazirla as _dp_hazir
            if os.path.abspath(self.data_dir) == os.path.abspath(os.path.join(os.getcwd(), "data")):
                target_path = str(_dp_hazir(_dp_event2(plant_name)))
            else:
                target_path = os.path.join(self.data_dir, f"events_{plant_name}.parquet")
        except Exception:
            target_path = os.path.join(self.data_dir, f"events_{plant_name}.parquet")
        save_parquet_atomic(df, target_path)
        return True


    def filter_events(
        self,
        df_events: pd.DataFrame,
        turbine_ids: Optional[List[str]] = None,
        categories: Optional[List[str]] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None
    ) -> pd.DataFrame:
        """Olay DataFrame'ini türbin, kategori ve tarih aralığına göre filtreler."""
        if df_events is None or df_events.empty:
            return pd.DataFrame()

        filtered = df_events.copy()

        # Türbin filtresi
        if turbine_ids:
            col = next((c for c in ['Turbine', 'Turbine_ID', 'Unit', 'TurbineID'] if c in filtered.columns), None)
            if col:
                filtered = filtered[filtered[col].astype(str).isin([str(t) for t in turbine_ids])]

        # Kategori filtresi
        if categories:
            col = next((c for c in ['Category', 'Kategori', 'Event_Type', 'EventType'] if c in filtered.columns), None)
            if col:
                filtered = filtered[filtered[col].astype(str).isin(categories)]

        # Tarih filtresi
        time_col = next((c for c in ['Start_Time', 'StartTime', 'Start Time', 'Timestamp'] if c in filtered.columns), None)
        if time_col and pd.api.types.is_datetime64_any_dtype(filtered[time_col]):
            if start_date:
                filtered = filtered[filtered[time_col] >= pd.to_datetime(start_date)]
            if end_date:
                filtered = filtered[filtered[time_col] <= pd.to_datetime(end_date)]

        return filtered


_event_repo_instance = None

def get_event_repository() -> EventRepository:
    global _event_repo_instance
    if _event_repo_instance is None:
        _event_repo_instance = EventRepository()
    return _event_repo_instance
