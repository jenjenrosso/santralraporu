# -*- coding: utf-8 -*-
"""
Saatlik Emre Amadelik (GÖP vs. Gerçekleşen) Servis Katmanı
==========================================================
- Yalnızca hafif `event.parquet` + `major_downtimes.db` okur (`scada.parquet` yüklenmez).
- Dosya `mtime_ns` imzasıyla önbelleklidir (4 GB RAM dostu).
"""
from __future__ import annotations

import datetime
import io
import logging
import os
from typing import Optional, Tuple

import pandas as pd

from calculators.hourly_availability import (
    compute_hourly_availability,
    merge_hourly_with_gop,
)
from config.data_paths import oku_event, oku_ortak
from infrastructure.cache import safe_cache_data
from loaders.metadata_loader import load_turbine_metadata

logger = logging.getLogger(__name__)


def _file_mtime_ns(path: str) -> int:
    try:
        return int(os.stat(path).st_mtime_ns) if path and os.path.exists(path) else 0
    except OSError:
        return 0


def resolve_plant_turbine_count(plant_id: str, df_event: Optional[pd.DataFrame] = None) -> int:
    """Santralin toplam türbin sayısını öncelikle `turbine_metadata.json`'dan çözer."""
    try:
        meta_all = load_turbine_metadata() or {}
        p_meta = meta_all.get(plant_id, {})
        if isinstance(p_meta, dict) and len(p_meta) > 0:
            return int(len(p_meta))
    except Exception as exc:
        logger.debug("Türbin sayısı metadata okuması atlandı (%s): %s", plant_id, exc)

    try:
        from config.plant_registry import get_plant_config

        cfg = get_plant_config(plant_id) or {}
        n_cfg = int(cfg.get("turbine_count") or 0)
        if n_cfg > 0:
            return n_cfg
    except Exception:
        pass

    if df_event is not None and not df_event.empty and "Turbine" in df_event.columns:
        n_ev = int(df_event["Turbine"].dropna().astype(str).nunique())
        if n_ev > 0:
            return n_ev
    return 1


@safe_cache_data(max_entries=16, show_spinner=False)
def _load_plant_events_for_hourly_cached(
    plant_id: str,
    event_path: str,
    event_mtime_ns: int,
    major_db_mtime_ns: int,
    major_wal_mtime_ns: int,
) -> pd.DataFrame:
    """Yalnızca saatlik EA için gereken dar event sütunlarını okur ve majör ezmesini uygular."""
    _ = (event_mtime_ns, major_db_mtime_ns, major_wal_mtime_ns)
    if not event_path or not os.path.exists(event_path):
        df_ev = pd.DataFrame(columns=["Turbine", "Category", "Event", "Event text", "Time from", "Time to"])
    else:
        try:
            import pyarrow.parquet as pq

            avail = set(pq.ParquetFile(event_path).schema_arrow.names)
            want = [
                c
                for c in (
                    "Turbine",
                    "Category",
                    "Event",
                    "Event text",
                    "Time from",
                    "Time to",
                    "Is_Major_Override",
                )
                if c in avail
            ]
            df_ev = pd.read_parquet(event_path, columns=want or None, use_threads=False)
        except Exception as exc:
            logger.warning("Saatlik EA event okuması başarısız (%s): %s", plant_id, exc)
            df_ev = pd.DataFrame()

    try:
        from services.major_downtime_service import apply_major_downtime_overrides

        df_ev = apply_major_downtime_overrides(df_ev, plant_id)
    except Exception as exc:
        logger.debug("Saatlik EA majör override atlandı (%s): %s", plant_id, exc)

    return df_ev


def get_plant_event_date_bounds(plant_id: str) -> Tuple[Optional[datetime.date], Optional[datetime.date]]:
    """Santralin event arşivindeki min/max tarih sınırlarını döndürür."""
    ev_path = str(oku_event(plant_id))
    maj_db = str(oku_ortak("major_downtimes.db"))
    df_ev = _load_plant_events_for_hourly_cached(
        plant_id=plant_id,
        event_path=ev_path,
        event_mtime_ns=_file_mtime_ns(ev_path),
        major_db_mtime_ns=_file_mtime_ns(maj_db),
        major_wal_mtime_ns=_file_mtime_ns(maj_db + "-wal"),
    )
    if df_ev is None or df_ev.empty or "Time from" not in df_ev.columns:
        return None, None
    s = pd.to_datetime(df_ev["Time from"], errors="coerce").dropna()
    if s.empty:
        return None, None
    return s.min().date(), s.max().date()


def build_hourly_availability_report(
    plant_id: str,
    start_date: datetime.date,
    end_date: datetime.date,
    include_yat_as_downtime: bool = False,
    df_gop: Optional[pd.DataFrame] = None,
    fallback_gop_turbines: Optional[float] = None,
) -> Tuple[pd.DataFrame, int]:
    """
    Seçili santral için saatlik gerçekleşen EA + GÖP kıyaslama tablosunu döndürür.
    Döner: (df_hourly, total_turbines)
    """
    ev_path = str(oku_event(plant_id))
    maj_db = str(oku_ortak("major_downtimes.db"))
    df_ev = _load_plant_events_for_hourly_cached(
        plant_id=plant_id,
        event_path=ev_path,
        event_mtime_ns=_file_mtime_ns(ev_path),
        major_db_mtime_ns=_file_mtime_ns(maj_db),
        major_wal_mtime_ns=_file_mtime_ns(maj_db + "-wal"),
    )
    total_turbines = resolve_plant_turbine_count(plant_id, df_ev)
    df_act = compute_hourly_availability(
        df_event=df_ev,
        total_turbines=total_turbines,
        start_date=start_date,
        end_date=end_date,
        include_yat_as_downtime=include_yat_as_downtime,
    )
    df_merged = merge_hourly_with_gop(
        df_actual=df_act,
        df_gop=df_gop,
        total_turbines=total_turbines,
        fallback_gop_turbines=fallback_gop_turbines,
    )
    return df_merged, total_turbines


def build_hourly_availability_excel_bytes(df_hourly: pd.DataFrame) -> bytes:
    """Saatlik EA kıyaslama tablosunu yalnızca kullanıcı tıklayınca Excel (.xlsx) baytlarına çevirir."""
    export_df = df_hourly.copy()
    for col in export_df.columns:
        if isinstance(export_df[col].dtype, pd.DatetimeTZDtype):
            export_df[col] = export_df[col].dt.tz_localize(None)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        export_df.to_excel(writer, index=False, sheet_name="Saatlik_EA")
    return buf.getvalue()
