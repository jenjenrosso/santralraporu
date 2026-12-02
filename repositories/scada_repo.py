"""
SCADA Data Repository
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Bu repository, SCADA 10-dakikalık ve günlük özet parquet dosyalarının
PyArrow ve atomik yazma/okuma altyapısıyla güvenli şekilde yönetilmesini sağlar.
"""

import os
import glob
import logging
from typing import Optional, List
import pandas as pd
from infrastructure.parquet_store import read_parquet_safe, save_parquet_atomic

logger = logging.getLogger(__name__)


class ScadaRepository:
    """SCADA veri dosyaları için soyutlanmış I/O deposu."""

    def __init__(self, data_dir: Optional[str] = None):
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")

    def resolve_scada_path(self, plant_name: str) -> Optional[str]:
        """Santral adına göre 10-dakikalık SCADA parquet dosyasının yolunu bulur."""
        clean_name = plant_name.replace(" - ", "_").replace(" ", "_")
        candidates = []
        try:
            from config.data_paths import scada_path as _dp_scada
            if os.path.abspath(self.data_dir) == os.path.abspath(os.path.join(os.getcwd(), "data")):
                candidates.append(str(_dp_scada(plant_name)))
        except Exception:
            pass
        candidates += [
            os.path.join(self.data_dir, f"{plant_name}.parquet"),
            os.path.join(self.data_dir, f"{clean_name}.parquet"),
            os.path.join(self.data_dir, f"scada_{plant_name}.parquet"),
            os.path.join(self.data_dir, f"scada_{clean_name}.parquet"),
        ]
        for c in candidates:
            if os.path.exists(c):
                return c

        # Glob araması (ör. Bandirma içeren parquet dosyaları)
        pattern = os.path.join(self.data_dir, f"*{plant_name.split()[-1]}*.parquet")
        matches = [m for m in glob.glob(pattern) if "daily_summary" not in m and "event" not in m.lower()]
        return matches[0] if matches else None

    def resolve_daily_summary_path(self, plant_name: str) -> Optional[str]:
        """Santral adına göre daily_summary parquet dosyasının yolunu bulur."""
        candidates = []
        try:
            from config.data_paths import daily_path as _dp_gunluk
            if os.path.abspath(self.data_dir) == os.path.abspath(os.path.join(os.getcwd(), "data")):
                candidates.append(str(_dp_gunluk(plant_name)))
        except Exception:
            pass
        candidates += [
            os.path.join(self.data_dir, f"daily_summary_{plant_name}.parquet"),
            os.path.join(self.data_dir, f"daily_summary_{plant_name.replace(' - ', '_')}.parquet"),
            os.path.join(self.data_dir, f"daily_summary_{plant_name.replace(' ', '_')}.parquet"),
        ]
        for c in candidates:
            if os.path.exists(c):
                return c

        pattern = os.path.join(self.data_dir, f"daily_summary*{plant_name.split()[-1]}*.parquet")
        matches = glob.glob(pattern)
        return matches[0] if matches else None

    def load_scada(self, plant_name: str, columns: Optional[List[str]] = None) -> Optional[pd.DataFrame]:
        """Santralin 10-dakikalık SCADA parquet verisini okur."""
        path = self.resolve_scada_path(plant_name)
        if not path or not os.path.exists(path):
            logger.warning(f"SCADA dosyası bulunamadı: {plant_name}")
            return None
        return read_parquet_safe(path, columns=columns)

    def load_daily_summary(self, plant_name: str) -> Optional[pd.DataFrame]:
        """Santralin günlük özet verisini okur."""
        path = self.resolve_daily_summary_path(plant_name)
        if not path or not os.path.exists(path):
            logger.debug(f"Günlük özet dosyası bulunamadı: {plant_name}")
            return None
        return read_parquet_safe(path)

    def save_scada(self, df: pd.DataFrame, plant_name: str) -> bool:
        """SCADA verisini atomik olarak diske yazar."""
        try:
            from config.data_paths import scada_path as _dp_scada2, yazima_hazirla as _dp_hazir
            if os.path.abspath(self.data_dir) == os.path.abspath(os.path.join(os.getcwd(), "data")):
                target_path = str(_dp_hazir(_dp_scada2(plant_name)))
            else:
                target_path = os.path.join(self.data_dir, f"{plant_name}.parquet")
        except Exception:
            target_path = os.path.join(self.data_dir, f"{plant_name}.parquet")
        save_parquet_atomic(df, target_path)
        return True

    def save_daily_summary(self, df: pd.DataFrame, plant_name: str) -> bool:
        """Günlük özet verisini atomik olarak kaydeder."""
        try:
            from config.data_paths import daily_path as _dp_gunluk2, yazima_hazirla as _dp_hazir2
            if os.path.abspath(self.data_dir) == os.path.abspath(os.path.join(os.getcwd(), "data")):
                target_path = str(_dp_hazir2(_dp_gunluk2(plant_name)))
            else:
                target_path = os.path.join(self.data_dir, f"daily_summary_{plant_name}.parquet")
        except Exception:
            target_path = os.path.join(self.data_dir, f"daily_summary_{plant_name}.parquet")
        save_parquet_atomic(df, target_path)
        return True



_scada_repo_instance = None

def get_scada_repository() -> ScadaRepository:
    global _scada_repo_instance
    if _scada_repo_instance is None:
        _scada_repo_instance = ScadaRepository()
    return _scada_repo_instance
