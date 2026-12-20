"""
Performans & Üretim Özeti ve Arıza & Duruş Analizi için hafif (SCADA'sız)
'Tüm Santraller (Filo)' veri birleştirici.

4 GB RAM sunucu güvenliği:
- Yalnızca küçük `daily_summary.parquet` ve `event.parquet` dosyalarını okur.
- Ağır 10 dakikalık `scada.parquet` dosyalarını kesinlikle belleğe almaz.
- `major_downtimes.db` override kurallarını santral bazında uygular.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
import streamlit as st

from config.data_paths import oku_event
from config.plant_registry import list_plants
# Tek kaynak: kurulu güç sözlüğü services.kpi_engine içinde tutulur.
from services.kpi_engine import KNOWN_CAPACITIES_MW  # noqa: E402,F401

logger = logging.getLogger(__name__)


def _short_plant(pid: str) -> str:
    s = re.sub(r"^\d+\s*-\s*", "", str(pid or "")).strip()
    return re.sub(r"\s*(WPP|RES)$", "", s, flags=re.IGNORECASE).strip() or pid


def _is_excluded_plant_dir(name: str) -> bool:
    nl = str(name or "").strip().lower()
    if not nl or nl.startswith(".") or nl.startswith("_"):
        return True
    if nl in ("tümü", "tumu", "all", "test", "test_plant") or nl.startswith("test_") or nl.startswith("__"):
        return True
    if "hpp" in nl or "hes" in nl:
        return True
    return False


def list_fleet_wind_plants(apply_auth: bool = False) -> List[str]:
    root = os.path.join("data", "santraller")
    if not os.path.isdir(root):
        return []
    try:
        reg_ids = {str(p.get("id") or "").strip() for p in list_plants() if p.get("id")}
    except Exception:
        reg_ids = set()

    out = []
    for name in sorted(os.listdir(root)):
        pdir = os.path.join(root, name)
        if not os.path.isdir(pdir) or _is_excluded_plant_dir(name):
            continue
        # Kayıtlı santraller önceliklidir; kayıt dışı klasörler yalnızca gerçek veri
        # dosyası taşıyorsa (scada/daily_summary/event) dahil edilir — boş/test klasörleri elenir.
        if reg_ids and name not in reg_ids:
            has_core_data = any(
                os.path.exists(os.path.join(pdir, fname))
                for fname in ("daily_summary.parquet", "scada.parquet", "event.parquet")
            )
            if not has_core_data:
                continue
        out.append(name)

    def _k(x: str):
        m = re.match(r"^(\d+)\s*-", x)
        return (0, int(m.group(1)), x) if m else (1, 999, x)

    out = sorted(out, key=_k)
    if apply_auth:
        try:
            from utils.role_manager import filter_authorized_plants
            out = filter_authorized_plants(out)
        except Exception as exc:
            # Fail-closed: yetki filtresi çalışamazsa tüm filoyu açma.
            logger.warning(
                "Filo modu yetkili santral filtresi uygulanamadı (%s); boş liste dönülüyor.",
                exc,
            )
            out = []
    return out


def get_fleet_total_capacity_mw(plants: List[str]) -> float:
    from services.kpi_engine import get_plant_capacity_mw
    total = 0.0
    for pid in plants:
        cap = get_plant_capacity_mw(pid)
        if cap <= 0:
            pl = pid.lower().replace("ı", "i")
            cap = next((v for k, v in KNOWN_CAPACITIES_MW.items() if k in pl), 50.0)
        total += cap
    return round(total, 2)


def _stat_mtime_ns(path: str) -> int:
    try:
        return int(os.stat(path).st_mtime_ns) if path and os.path.exists(path) else 0
    except OSError:
        return 0


def _fleet_daily_sig(plants: List[str]) -> Tuple:
    """Filo günlük özetleri için hafif dosya mtime imzası (ttl yerine gerçek değişiklik izleme)."""
    from config.data_paths import oku_daily, oku_event, oku_scada, oku_ortak
    parts = []
    for pid in plants:
        parts.append((
            pid,
            _stat_mtime_ns(str(oku_daily(pid))),
            _stat_mtime_ns(str(oku_scada(pid))),
            _stat_mtime_ns(str(oku_event(pid))),
        ))
    parts.append((
        "__shared__",
        _stat_mtime_ns(str(oku_ortak("curtailment_intervals.parquet"))),
        _stat_mtime_ns(str(oku_ortak("major_downtimes.db"))),
    ))
    return tuple(parts)


def _fleet_events_sig(plants: List[str]) -> Tuple:
    """Filo event çerçeveleri için hafif dosya mtime imzası."""
    from config.data_paths import oku_ortak
    parts = [(pid, _stat_mtime_ns(str(oku_event(pid)))) for pid in plants]
    parts.append(("__major__", _stat_mtime_ns(str(oku_ortak("major_downtimes.db")))))
    return tuple(parts)


@st.cache_data(show_spinner=False, max_entries=6)
def _load_fleet_daily_summary_by_plant_impl(
    start_iso: str,
    end_iso: str,
    plants_tuple: Tuple[str, ...],
    mtimes_sig: Tuple,
) -> Tuple[Dict[str, pd.DataFrame], List[str], List[str]]:
    del mtimes_sig  # cache invalidation key
    plants = list(plants_tuple)
    s_ts = pd.Timestamp(start_iso)
    e_ts = pd.Timestamp(end_iso)
    by_plant: Dict[str, pd.DataFrame] = {}
    covered: List[str] = []
    missing: List[str] = []

    from loaders.event_processor import get_or_load_daily_summary
    for pid in plants:
        try:
            df = get_or_load_daily_summary(pid)
            if df is None or df.empty or "Date" not in df.columns:
                missing.append(_short_plant(pid))
                continue
            df = df.copy()
            df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
            sub = df[(df["Date"] >= s_ts) & (df["Date"] <= e_ts)].copy()
            if sub.empty:
                missing.append(_short_plant(pid))
                continue
            by_plant[pid] = sub
            covered.append(pid)
        except Exception:
            missing.append(_short_plant(pid))

    return by_plant, covered, missing


def load_fleet_daily_summary_by_plant_cached(
    start_iso: str,
    end_iso: str,
    plants_tuple: Tuple[str, ...] = (),
) -> Tuple[Dict[str, pd.DataFrame], List[str], List[str]]:
    """Her RES santralinin `daily_summary.parquet` dilimini ayrı sözlük olarak döndürür (mtime önbellekli).

    Türbin kodları orijinal haliyle korunur (`WTG01` vb.) ki SSOT `compute_fleet_kpis()`,
    `compute_fleet_monthly_kpis()` ve `compute_fleet_turbine_kpis()` her santrali
    kendi metadatası, kendi majör duruşları ve kendi kapsanan günleriyle hesaplayabilsin.
    """
    plants = tuple(plants_tuple) if plants_tuple else tuple(list_fleet_wind_plants())
    return _load_fleet_daily_summary_by_plant_impl(
        start_iso, end_iso, plants, _fleet_daily_sig(list(plants))
    )


load_fleet_daily_summary_by_plant_cached.clear = _load_fleet_daily_summary_by_plant_impl.clear


@st.cache_data(show_spinner=False, max_entries=4)
def _load_fleet_daily_summary_impl(
    start_iso: str,
    end_iso: str,
    plants_tuple: Tuple[str, ...],
    mtimes_sig: Tuple,
) -> Tuple[pd.DataFrame, List[str], List[str]]:
    by_plant, covered, missing = _load_fleet_daily_summary_by_plant_impl(
        start_iso, end_iso, plants_tuple, mtimes_sig
    )
    if not by_plant:
        return pd.DataFrame(), covered, missing
    frames: List[pd.DataFrame] = []
    for pid, sub in by_plant.items():
        sp = _short_plant(pid)
        s2 = sub.copy()
        s2["Plant_ID"] = pid
        s2["Plant"] = sp
        s2["Turbine"] = sp + " - " + s2["Turbine"].astype(str)
        frames.append(s2)
    return pd.concat(frames, ignore_index=True), covered, missing


def load_fleet_daily_summary_cached(
    start_iso: str,
    end_iso: str,
    plants_tuple: Tuple[str, ...] = (),
) -> Tuple[pd.DataFrame, List[str], List[str]]:
    """Tüm RES santrallerinin `daily_summary.parquet` verilerini birleştirir (mtime önbellekli)."""
    plants = tuple(plants_tuple) if plants_tuple else tuple(list_fleet_wind_plants())
    return _load_fleet_daily_summary_impl(
        start_iso, end_iso, plants, _fleet_daily_sig(list(plants))
    )


load_fleet_daily_summary_cached.clear = _load_fleet_daily_summary_impl.clear


@st.cache_data(show_spinner=False, max_entries=4)
def _load_fleet_events_impl(
    start_iso: str,
    end_iso: str,
    use_density: bool,
    plants_tuple: Tuple[str, ...],
    mtimes_sig: Tuple,
) -> Tuple[pd.DataFrame, List[str], List[str]]:
    del mtimes_sig  # cache invalidation key
    from services.plant_data_service import apply_density_mode
    from services.major_downtime_service import apply_major_downtime_overrides

    plants = list(plants_tuple)
    s_ts = pd.Timestamp(start_iso)
    e_ts = pd.Timestamp(end_iso) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
    frames: List[pd.DataFrame] = []
    covered: List[str] = []
    missing: List[str] = []

    for pid in plants:
        fp = str(oku_event(pid))
        if not os.path.exists(fp):
            missing.append(_short_plant(pid))
            continue
        try:
            df = pd.read_parquet(fp)
            if df.empty:
                missing.append(_short_plant(pid))
                continue
            df = apply_density_mode(df, use_density=use_density)
            try:
                df = apply_major_downtime_overrides(df, pid)
            except Exception:
                pass
            t_from = pd.to_datetime(df.get("Time from"), errors="coerce")
            t_to = pd.to_datetime(df.get("Time to"), errors="coerce")
            sub = df[(t_to >= s_ts) & (t_from <= e_ts)].copy()
            if sub.empty:
                missing.append(_short_plant(pid))
                continue
            _tf_sub = pd.to_datetime(sub["Time from"], errors="coerce")
            _tt_sub = pd.to_datetime(sub["Time to"], errors="coerce")
            orig_min = ((_tt_sub - _tf_sub).dt.total_seconds() / 60.0).to_numpy(dtype=float)
            sub["Time from"] = _tf_sub.clip(lower=s_ts)
            sub["Time to"] = _tt_sub.clip(upper=e_ts)
            clipped_min = ((sub["Time to"] - sub["Time from"]).dt.total_seconds().clip(lower=0.0) / 60.0).to_numpy(dtype=float)
            sub["Duration (Min)"] = clipped_min.astype("float32")
            _safe_div = np.divide(clipped_min, orig_min, out=np.ones_like(clipped_min, dtype=float), where=(orig_min > 0))
            ratio = np.clip(_safe_div, 0.0, 1.0)
            for _lc in (
                "Calculated Lost kWh (IEC)",
                "Calculated Lost kWh (Standart)",
                "Calculated Lost kWh (Selected)",
                "Calculated Lost kWh",
            ):
                if _lc in sub.columns:
                    sub[_lc] = np.round(pd.to_numeric(sub[_lc], errors="coerce").fillna(0.0).to_numpy(dtype=float) * ratio, 1)
            sub = sub[sub["Duration (Min)"] > 0].copy()
            if sub.empty:
                missing.append(_short_plant(pid))
                continue
            sp = _short_plant(pid)
            sub["Plant_ID"] = pid
            sub["Plant"] = sp
            sub["Turbine"] = sp + " - " + sub["Turbine"].astype(str)
            frames.append(sub)
            covered.append(pid)
        except Exception:
            missing.append(_short_plant(pid))

    if not frames:
        return pd.DataFrame(), covered, missing
    return pd.concat(frames, ignore_index=True), covered, missing


def load_fleet_events_cached(
    start_iso: str,
    end_iso: str,
    use_density: bool = True,
    plants_tuple: Tuple[str, ...] = (),
) -> Tuple[pd.DataFrame, List[str], List[str]]:
    """Tüm RES santrallerinin `event.parquet` verilerini (majör duruş override dahil) birleştirir (mtime önbellekli)."""
    plants = tuple(plants_tuple) if plants_tuple else tuple(list_fleet_wind_plants())
    return _load_fleet_events_impl(
        start_iso, end_iso, use_density, plants, _fleet_events_sig(list(plants))
    )


load_fleet_events_cached.clear = _load_fleet_events_impl.clear
