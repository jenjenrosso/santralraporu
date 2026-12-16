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
from typing import Dict, Optional, Tuple

import pandas as pd

from calculators.hourly_availability import (
    compute_hourly_availability,
    decompose_gop_forecast_error,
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


def resolve_plant_rated_mw(plant_id: str) -> Optional[float]:
    """Santralin kurulu gücünü (MW) yalnızca benzersiz türbin kayıtlarından veya registry'den çözer."""
    try:
        from config.plant_registry import get_plant_config

        cfg = get_plant_config(plant_id) or {}
        cap_mw = float(cfg.get("capacity_mw") or 0.0)
        if cap_mw > 0.0:
            return cap_mw
    except Exception:
        pass
    try:
        meta_all = load_turbine_metadata() or {}
        p_meta = meta_all.get(plant_id, {}) or {}
        tot_kw = sum(
            float(v.get("capacity_kw") or 0.0)
            for v in p_meta.values()
            if isinstance(v, dict)
        )
        if tot_kw > 0.0:
            return tot_kw / 1000.0
    except Exception:
        pass
    return None


def _epias_plant_keys_for_id(plant_id: str, avail_keys: list[str]) -> list[str]:
    """Kıyıköy çift parça ('Kirklareli' + 'Tekirdag') dahil eşleşen Plant_Key'leri döndürür."""
    pid_low = str(plant_id or "").strip().lower()
    if not pid_low:
        return []
    base = pid_low.split("(")[0].strip()
    exact = [k for k in avail_keys if str(k).strip().lower() == pid_low]
    if exact and "kiyikoy" not in pid_low and "kıyıköy" not in pid_low:
        return exact
    prefixed = [
        k
        for k in avail_keys
        if str(k).strip().lower().split("(")[0].strip() == base
    ]
    return prefixed or exact


@safe_cache_data(max_entries=16, show_spinner=False)
def _load_epias_hourly_for_plant_cached(
    plant_id: str,
    epias_path: str,
    epias_mtime_ns: int,
    epias_size: int,
) -> pd.DataFrame:
    """Merkezi EPİAŞ parquet'inden yalnızca ilgili santralin saatlik üretimini okur."""
    _ = (epias_mtime_ns, epias_size)
    if not epias_path or not os.path.exists(epias_path):
        return pd.DataFrame(columns=["Timestamp", "Gerç. Üretim (MWh)"])
    try:
        df_ep = pd.read_parquet(
            epias_path,
            columns=["Timestamp", "Plant_Key", "Generation_MWh", "Wind_MWh"],
            use_threads=False,
        )
    except Exception as exc:
        logger.debug("EPİAŞ central okuma hatası (%s): %s", plant_id, exc)
        return pd.DataFrame(columns=["Timestamp", "Gerç. Üretim (MWh)"])

    if df_ep.empty or "Plant_Key" not in df_ep.columns:
        return pd.DataFrame(columns=["Timestamp", "Gerç. Üretim (MWh)"])

    avail_keys = [str(k) for k in df_ep["Plant_Key"].dropna().unique().tolist()]
    matched_keys = _epias_plant_keys_for_id(plant_id, avail_keys)
    if not matched_keys:
        return pd.DataFrame(columns=["Timestamp", "Gerç. Üretim (MWh)"])

    sub = df_ep[df_ep["Plant_Key"].astype(str).isin(matched_keys)].copy()
    sub["Timestamp"] = pd.to_datetime(sub["Timestamp"], errors="coerce")
    if isinstance(sub["Timestamp"].dtype, pd.DatetimeTZDtype):
        sub["Timestamp"] = sub["Timestamp"].dt.tz_localize(None)
    gen = pd.to_numeric(sub["Wind_MWh"], errors="coerce")
    fallback_g = pd.to_numeric(sub["Generation_MWh"], errors="coerce")
    sub["Gerç. Üretim (MWh)"] = gen.where(gen.notna() & (gen > 0), fallback_g).fillna(0.0)
    return (
        sub.dropna(subset=["Timestamp"])
        .groupby("Timestamp", as_index=False)["Gerç. Üretim (MWh)"]
        .sum()
        .sort_values("Timestamp")
        .reset_index(drop=True)
    )


def build_forecast_error_analysis(
    plant_id: str,
    df_hourly: pd.DataFrame,
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, object], Optional[datetime.date]]:
    """
    Saatlik EA DataFrame'i üzerine gerçek EPİAŞ üretimi + resmi YAT aralıklarını
    ekleyip tahmin hatasını ayrıştırır.

    Döner: (saatlik_detay_df, aylik_ozet_df, genel_ozet_dict, epias_max_date)
    """
    epias_path = str(oku_ortak("epias_realtime_generation.parquet"))
    try:
        st_ep = os.stat(epias_path) if os.path.exists(epias_path) else None
        ep_m = int(st_ep.st_mtime_ns) if st_ep else 0
        ep_s = int(st_ep.st_size) if st_ep else 0
    except OSError:
        ep_m, ep_s = 0, 0

    df_epias = _load_epias_hourly_for_plant_cached(plant_id, epias_path, ep_m, ep_s)
    epias_max_date: Optional[datetime.date] = None
    if not df_epias.empty:
        epias_max_date = pd.to_datetime(df_epias["Timestamp"]).max().date()

    try:
        from loaders.metadata_loader import load_curtailment_intervals

        curt_intervals = load_curtailment_intervals(plant_id)
    except Exception:
        curt_intervals = []

    rated_mw = resolve_plant_rated_mw(plant_id)
    df_det, df_mon, summary = decompose_gop_forecast_error(
        df_hourly=df_hourly,
        df_epias=df_epias,
        curt_intervals=curt_intervals,
        rated_plant_mw=rated_mw,
    )
    summary["rated_mw"] = rated_mw
    return df_det, df_mon, summary, epias_max_date
