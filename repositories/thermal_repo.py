"""
Trafo Termal Kamera Veri Deposu (Parquet — Atomik Okuma/Yazma)
Borusan EnBW Enerji — Santral İşletme Platformu
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Optional

import pandas as pd

try:
    from config.data_paths import oku_ortak as _dp_ortak
    THERMAL_DIR = Path(str(_dp_ortak("termal")))
except Exception:
    THERMAL_DIR = Path("data") / "ortak" / "termal"

THERMAL_15M_FILE = THERMAL_DIR / "thermal_15min.parquet"
THERMAL_DAILY_FILE = THERMAL_DIR / "thermal_daily.parquet"

DEFAULT_SOURCE_CSV = os.environ.get("THERMAL_SOURCE_CSV", "")


def _atomic_write_parquet(df: pd.DataFrame, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.stem}_{uuid.uuid4().hex[:8]}.tmp.parquet")
    try:
        df.to_parquet(tmp, index=False, engine="pyarrow")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def has_thermal_data() -> bool:
    return THERMAL_DAILY_FILE.exists() and THERMAL_15M_FILE.exists()


def read_thermal_daily() -> pd.DataFrame:
    if not THERMAL_DAILY_FILE.exists():
        return pd.DataFrame()
    return pd.read_parquet(THERMAL_DAILY_FILE)


def read_thermal_15min(
    thermal_key: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> pd.DataFrame:
    if not THERMAL_15M_FILE.exists():
        return pd.DataFrame()
    filters = []
    if thermal_key:
        filters.append(("thermal_key", "==", thermal_key))
    if start_date:
        filters.append(("ts", ">=", pd.Timestamp(start_date)))
    if end_date:
        filters.append(("ts", "<=", pd.Timestamp(end_date) + pd.Timedelta(days=1)))
    return pd.read_parquet(THERMAL_15M_FILE, filters=filters if filters else None)


def write_thermal_datasets(df_15m: pd.DataFrame, df_daily: pd.DataFrame) -> None:
    _atomic_write_parquet(df_15m, THERMAL_15M_FILE)
    _atomic_write_parquet(df_daily, THERMAL_DAILY_FILE)


class ThermalRepository:
    """Termal kamera ölçümleri için santral bazlı Parquet deposu."""

    def __init__(self, data_dir: Optional[str] = None) -> None:
        self.data_dir = Path(data_dir) if data_dir else THERMAL_DIR

    def resolve_path(self, plant_id: str) -> str:
        safe = "".join(c if c.isalnum() or c in (" ", "-", "_") else "_" for c in str(plant_id)).strip()
        return str(self.data_dir / f"thermal_cam_{safe}.parquet")

    def load(self, plant_id: str) -> pd.DataFrame:
        fp = Path(self.resolve_path(plant_id))
        if not fp.exists():
            return pd.DataFrame()
        try:
            return pd.read_parquet(fp)
        except Exception:
            return pd.DataFrame()

    def append(self, df: pd.DataFrame, plant_id: str) -> bool:
        if df is None or df.empty:
            return False
        fp = Path(self.resolve_path(plant_id))
        old = self.load(plant_id)
        comb = pd.concat([old, df], ignore_index=True) if not old.empty else df.copy()
        dedup_cols = [c for c in ("timestamp", "plant_id", "camera_id", "target") if c in comb.columns]
        if dedup_cols:
            comb = comb.drop_duplicates(subset=dedup_cols, keep="last").reset_index(drop=True)
        _atomic_write_parquet(comb, fp)
        return True
