# -*- coding: utf-8 -*-
"""
Etiketsiz YAT / Kısıntı Şüphesi Uyarı Servisi (İki Katmanlı + 4 GB RAM Dostu)
=============================================================================
Resmi `curtailment_intervals.parquet` dosyasında kaydı bulunmayan ancak SCADA
ve/veya Event Log üzerinde filo çapında kısıntı/YAT imzası gösteren aralıkları
tespit eder:

  - Katman A (SCADA PPC Tavanı — Vestas & GE):
    `calculators/unlabeled_curtailment.py::detect_unlabeled_fleet_curtailment_intervals`
    ile dar PyArrow sütun okuması üzerinden kısmi ve tam tavan kısıntılarını yakalar.
  - Katman B (Event Log Filo YAT — Tüm 10 Santral / 5 OEM, Nordex & Siemens & Gamesa dahil):
    `domain/enums.py::is_yat_dispatch_event_mask` ile eşleşen olayları tarar; aynı
    santralde `>= max(3, ceil(0.30 * N_filo))` türbinin eşzamanlı ve `>= 20 dk`
    süreyle duruşa geçtiği aralıkları yakalar (tek türbinlik gürültü elenir).

Otomatik Kapanma:
  - Resmi `curtailment_intervals.parquet` kayıtlarıyla kesişen adaylar kapanır.
  - Operatörce kapatılmış (`curtailment_alerts.db`) veya `±1 saat` toleransla
    örtüşen adaylar gizlenir; istenirse "Geri Al" ile yeniden açılabilir.

Performans:
  - `data/ortak/.curtailment_alert_cache/` altında santral bazlı `(mtime_ns, size)`
    imzalı JSON disk önbelleği + `mtime` bazlı `@safe_cache_data` (sabit `ttl` yok).
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from infrastructure.cache import safe_cache_data

logger = logging.getLogger(__name__)

_ALERT_COLS = [
    "alert_key",
    "plant_id",
    "start_dt",
    "end_dt",
    "duration_hours",
    "source_type",
    "affected_ratio",
    "note",
]

_DISK_CACHE_VER = 2

_TIME_CANDIDATES = ("PCTimeStamp", "Timestamp", "timestamp", "DateTime", "Date")
_POWER_CANDIDATES = ("ActivePower_kW", "ActivePower", "Active Power", "Aktif Güç")
_LIMIT_CANDIDATES = (
    "External Power Limit",
    "ActivePowerLimit_kW",
    "ActivePowerLimit",
    "Active Power Limit",
    "PowerLimit_kW",
)
_DSTATE_CANDIDATES = (
    "Grid Production Power InternalDerateState",
    "InternalDerateState",
    "DerateState",
)
_DTIME_CANDIDATES = (
    "Grid Production Power InternalDerateTime",
    "InternalDerateTime",
    "DerateTime",
)


def _empty_alerts() -> pd.DataFrame:
    return pd.DataFrame(columns=_ALERT_COLS)


def _norm_key(val: object) -> str:
    s = str(val or "").strip().lower()
    for a, b in (("ı", "i"), ("İ", "i"), ("ş", "s"), ("ğ", "g"), ("ü", "u"), ("ö", "o"), ("ç", "c")):
        s = s.replace(a, b)
    s = re.sub(r"^\d+\s*-\s*", "", s)
    s = re.sub(r"\b(wpp|hpp|hes|res)\b", "", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def _plant_matches_sheet(sheet_name: str, plant_id: str) -> bool:
    a = _norm_key(sheet_name)
    b = _norm_key(plant_id)
    if not a or not b:
        return False
    return (a == b) or (a in b) or (b in a)


def _pick_existing(cols: Sequence[str], candidates: Sequence[str]) -> Optional[str]:
    low = {str(c).lower(): c for c in cols}
    for cand in candidates:
        if cand in cols:
            return cand
        hit = low.get(cand.lower())
        if hit:
            return hit
    return None


def _file_sig(path: Optional[str]) -> Tuple[int, int]:
    if not path or not os.path.exists(str(path)):
        return (0, 0)
    try:
        st_f = os.stat(str(path))
        return (int(st_f.st_mtime_ns), int(st_f.st_size))
    except OSError:
        return (0, 0)


def _disk_cache_dir() -> str:
    try:
        from config.data_paths import oku_ortak

        return str(oku_ortak(".curtailment_alert_cache"))
    except Exception:
        return os.path.join("data", "ortak", ".curtailment_alert_cache")


def _disk_cache_path(plant_id: str, min_year: int, cache_dir: Optional[str] = None) -> str:
    base = cache_dir or _disk_cache_dir()
    slug = _norm_key(plant_id) or "unknown"
    return os.path.join(base, f"{slug}_y{int(min_year)}.json")


def _try_load_disk_cache(
    plant_id: str,
    min_year: int,
    scada_sig: Tuple[int, int],
    event_sig: Tuple[int, int],
    cache_dir: Optional[str] = None,
) -> Optional[pd.DataFrame]:
    cpath = _disk_cache_path(plant_id, min_year, cache_dir=cache_dir)
    if not os.path.exists(cpath):
        return None
    try:
        with open(cpath, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if (
            not isinstance(payload, dict)
            or payload.get("ver") != _DISK_CACHE_VER
            or payload.get("scada_sig") != list(scada_sig)
            or payload.get("event_sig") != list(event_sig)
        ):
            return None
        rows = payload.get("rows", [])
        if not rows:
            return _empty_alerts()
        df_out = pd.DataFrame(rows)
        for c in ("start_dt", "end_dt"):
            if c in df_out.columns:
                df_out[c] = pd.to_datetime(df_out[c], errors="coerce")
        for c in _ALERT_COLS:
            if c not in df_out.columns:
                df_out[c] = None
        return df_out[_ALERT_COLS]
    except Exception:
        return None


def _try_save_disk_cache(
    plant_id: str,
    min_year: int,
    scada_sig: Tuple[int, int],
    event_sig: Tuple[int, int],
    df_alerts: pd.DataFrame,
    cache_dir: Optional[str] = None,
) -> None:
    try:
        cpath = _disk_cache_path(plant_id, min_year, cache_dir=cache_dir)
        os.makedirs(os.path.dirname(cpath), exist_ok=True)
        rows = []
        if df_alerts is not None and not df_alerts.empty:
            for _, r in df_alerts.iterrows():
                rec: Dict[str, Any] = {}
                for c in _ALERT_COLS:
                    v = r.get(c)
                    if c in ("start_dt", "end_dt") and pd.notna(v):
                        rec[c] = pd.Timestamp(v).isoformat()
                    elif pd.isna(v):
                        rec[c] = None
                    elif hasattr(v, "item"):
                        rec[c] = v.item()
                    else:
                        rec[c] = v
                rows.append(rec)
        payload = {
            "ver": _DISK_CACHE_VER,
            "scada_sig": list(scada_sig),
            "event_sig": list(event_sig),
            "rows": rows,
        }
        tmp = f"{cpath}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, cpath)
    except Exception:
        pass


def detect_scada_curtailment_candidates_from_df(
    df_scada: pd.DataFrame,
    plant_id: str,
    plant_meta: Optional[Dict[str, Any]] = None,
    min_turbines: int = 4,
    min_fleet_ratio: float = 0.70,
    min_consecutive_slots: int = 2,
) -> List[Dict[str, Any]]:
    """Katman A: Dar SCADA dataframe üzerinden etiketsiz PPC kısıntı aralıklarını döndürür."""
    if df_scada is None or df_scada.empty or "Turbine" not in df_scada.columns:
        return []

    tcol = _pick_existing(df_scada.columns, _TIME_CANDIDATES)
    pcol = _pick_existing(df_scada.columns, _POWER_CANDIDATES)
    lcol = _pick_existing(df_scada.columns, _LIMIT_CANDIDATES)
    if not tcol or not pcol or not lcol:
        return []

    dscol = _pick_existing(df_scada.columns, _DSTATE_CANDIDATES)
    dtcol = _pick_existing(df_scada.columns, _DTIME_CANDIDATES)

    from calculators.unlabeled_curtailment import detect_unlabeled_fleet_curtailment_intervals
    from loaders.daily_summary_builder import _resolve_ppc_rated_map

    rated_map, plant_mw = _resolve_ppc_rated_map(plant_meta or {})
    if not rated_map:
        return []

    ivs = detect_unlabeled_fleet_curtailment_intervals(
        df_scada,
        time_col=tcol,
        p_col=pcol,
        lim_col=lcol,
        derate_state_col=dscol,
        derate_time_col=dtcol,
        rated_by_turbine=rated_map,
        plant_rated_mw=plant_mw,
        min_turbines=min_turbines,
        min_fleet_ratio=min_fleet_ratio,
        min_consecutive_slots=min_consecutive_slots,
    )
    out = []
    for s_ts, e_ts in ivs:
        dur_h = (pd.Timestamp(e_ts) - pd.Timestamp(s_ts)).total_seconds() / 3600.0
        out.append(
            {
                "plant_id": str(plant_id),
                "start_dt": pd.Timestamp(s_ts),
                "end_dt": pd.Timestamp(e_ts),
                "duration_hours": round(float(dur_h), 2),
                "source_type": "SCADA PPC Tavanı",
                "affected_ratio": round(float(min_fleet_ratio), 3),
                "note": f"SCADA PPC limiti etkin (filo >= %{int(min_fleet_ratio * 100)})",
            }
        )
    return out


def detect_ge_external_limit_candidates_from_df(
    df_scada: pd.DataFrame,
    plant_id: str,
    min_turbines: int = 4,
    min_fleet_ratio: float = 0.70,
    min_consecutive_slots: int = 2,
    gap_merge_min: int = 20,
) -> List[Dict[str, Any]]:
    """
    Katman A2 (GE Harici PPC Limiti — yalnızca uyarı bandı):
    GE WindSCADA'da `External Power Limit` normalde sabit tavan (~6.636 kW) değerindedir.
    Hafif YAT (100–120 MW) veya Enerji Ticaret Curtailment (örn. 138 MW) gibi
    durumlarda tekil türbinler üst sınıra yapışmasa bile park genelinde `External Power Limit`
    normal tavanın <%97'sine düşer. KPI motoruna dokunmadan bu aralıkları uyarı adayı üretir.
    """
    if df_scada is None or df_scada.empty or "Turbine" not in df_scada.columns:
        return []
    if "External Power Limit" not in df_scada.columns:
        return []

    tcol = _pick_existing(df_scada.columns, _TIME_CANDIDATES)
    pcol = _pick_existing(df_scada.columns, _POWER_CANDIDATES)
    if not tcol or not pcol:
        return []

    ts = pd.to_datetime(df_scada[tcol], errors="coerce")
    ext = pd.to_numeric(df_scada["External Power Limit"], errors="coerce")
    p_act = pd.to_numeric(df_scada[pcol], errors="coerce")

    valid_ext = ext.dropna()
    if len(valid_ext) < 10:
        return []
    baseline = float(valid_ext.quantile(0.95))
    if not np.isfinite(baseline) or baseline <= 100.0:
        return []

    w = pd.DataFrame(
        {
            "ts": ts,
            "low": ext.notna() & (ext < 0.97 * baseline),
            "run": p_act.notna() & (p_act > 50.0),
            "ext_kw": ext.where(ext.notna(), np.nan),
        }
    ).dropna(subset=["ts"])
    if w.empty:
        return []

    g = (
        w.groupby("ts", sort=True)
        .agg(
            n=("low", "count"),
            n_low=("low", "sum"),
            n_run=("run", "sum"),
            ext_sum_kw=("ext_kw", "sum"),
        )
        .reset_index()
    )
    active = g[
        (g["n"] >= int(min_turbines))
        & ((g["n_low"] / g["n"].clip(lower=1)) >= float(min_fleet_ratio))
        & (g["n_run"] >= int(min_turbines))
    ].sort_values("ts")
    if active.empty:
        return []

    # Ardışık dilimleri (<= gap_merge_min boşluk dahil) grupla
    gap_td = pd.Timedelta(minutes=max(10, int(gap_merge_min)))
    diffs = active["ts"].diff()
    grp_id = (diffs.isna() | (diffs > gap_td)).cumsum()

    out: List[Dict[str, Any]] = []
    for _, grp in active.groupby(grp_id, sort=True):
        if len(grp) < int(min_consecutive_slots):
            continue
        s_ts = pd.Timestamp(grp["ts"].iloc[0])
        e_ts = pd.Timestamp(grp["ts"].iloc[-1]) + pd.Timedelta(minutes=10)
        dur_h = (e_ts - s_ts).total_seconds() / 3600.0
        avg_lim_mw = float(grp["ext_sum_kw"].mean()) / 1000.0
        avg_ratio = float((grp["n_low"] / grp["n"].clip(lower=1)).mean())
        out.append(
            {
                "plant_id": str(plant_id),
                "start_dt": s_ts,
                "end_dt": e_ts,
                "duration_hours": round(float(dur_h), 2),
                "source_type": "GE Harici PPC Limiti",
                "affected_ratio": round(avg_ratio, 3),
                "note": f"External Power Limit düşük (ort. tavan: {avg_lim_mw:.1f} MW, filo >= %{int(min_fleet_ratio * 100)})",
            }
        )
    return out


def detect_event_curtailment_candidates_from_df(
    df_event: pd.DataFrame,
    plant_id: str,
    fleet_turbine_count: Optional[int] = None,
    min_year: int = 2026,
    min_turbines: int = 3,
    min_fleet_ratio: float = 0.30,
    min_duration_minutes: float = 20.0,
    gap_tolerance_minutes: float = 20.0,
) -> List[Dict[str, Any]]:
    """
    Katman B (Tüm 10 santral / 5 OEM, Nordex-Siemens-Gamesa dahil):
    Event Log'da kesin YAT (`is_yat_dispatch_event_mask`) ile eşleşen olaylardan
    filo çapında (`>= max(3, ceil(0.30 * N_filo))` türbin, `>= 20 dk`) eşzamanlı
    duruş aralıklarını tespit eder. Tek türbinlik gürültü ve 2–3 dk'lık geçişler elenir.
    """
    if df_event is None or df_event.empty:
        return []

    s_col = next((c for c in ("Time from", "Start_Time", "start_dt") if c in df_event.columns), None)
    e_col = next((c for c in ("Time to", "End_Time", "end_dt") if c in df_event.columns), None)
    t_col = next((c for c in ("Turbine", "turbine") if c in df_event.columns), None)
    if not s_col or not e_col or not t_col:
        return []

    from domain.enums import is_yat_dispatch_event_mask

    ym = is_yat_dispatch_event_mask(df_event)
    ev = df_event.loc[ym].copy()
    if ev.empty:
        return []

    ev["_s"] = pd.to_datetime(ev[s_col], errors="coerce")
    ev["_e"] = pd.to_datetime(ev[e_col], errors="coerce")
    ev = ev[ev["_s"].notna() & ev["_e"].notna() & (ev["_e"] > ev["_s"])]
    if min_year:
        ev = ev[ev["_e"] >= pd.Timestamp(year=int(min_year), month=1, day=1)]
    if ev.empty:
        return []

    n_fleet = int(fleet_turbine_count or 0)
    if n_fleet <= 0:
        n_fleet = int(df_event[t_col].dropna().astype(str).nunique())
    n_fleet = max(n_fleet, 1)

    req_turbs = max(int(min_turbines), int(math.ceil(float(min_fleet_ratio) * float(n_fleet))))
    req_turbs = min(req_turbs, n_fleet) if n_fleet >= int(min_turbines) else int(min_turbines)

    # 10 dakikalık slot bazında benzersiz türbin eşzamanlılığı
    floor_s = ev["_s"].dt.floor("10min")
    floor_e = (ev["_e"] - pd.Timedelta(seconds=1)).dt.floor("10min")
    slot_turbs: Dict[pd.Timestamp, set] = {}
    for turb, s0, e0 in zip(ev[t_col].astype(str), floor_s, floor_e):
        if pd.isna(s0) or pd.isna(e0) or e0 < s0:
            continue
        # Uzun eventler (örn. > 60 gün) belleği şişirmemesi için 2026+ penceresiyle sınırlı
        if min_year:
            min_ts = pd.Timestamp(year=int(min_year), month=1, day=1)
            if s0 < min_ts:
                s0 = min_ts
        for dt in pd.date_range(s0, e0, freq="10min"):
            slot_turbs.setdefault(dt, set()).add(turb)

    hit_slots = sorted(dt for dt, ts in slot_turbs.items() if len(ts) >= req_turbs)
    if not hit_slots:
        return []

    # Bitişik / küçük boşluklu slotları birleştir
    runs: List[Tuple[pd.Timestamp, pd.Timestamp, float, int]] = []
    rs = prev = hit_slots[0]
    counts = [len(slot_turbs[rs])]
    for dt in hit_slots[1:]:
        if (dt - prev).total_seconds() / 60.0 <= float(gap_tolerance_minutes) + 1e-6:
            prev = dt
            counts.append(len(slot_turbs[dt]))
        else:
            re_end = prev + pd.Timedelta(minutes=10)
            dur_min = (re_end - rs).total_seconds() / 60.0
            if dur_min >= float(min_duration_minutes) - 1e-6:
                runs.append((rs, re_end, float(np.mean(counts)), max(counts)))
            rs = prev = dt
            counts = [len(slot_turbs[dt])]
    re_end = prev + pd.Timedelta(minutes=10)
    if (re_end - rs).total_seconds() / 60.0 >= float(min_duration_minutes) - 1e-6:
        runs.append((rs, re_end, float(np.mean(counts)), max(counts)))

    out = []
    for s_ts, e_ts, avg_cnt, max_cnt in runs:
        dur_h = (e_ts - s_ts).total_seconds() / 3600.0
        ratio = min(1.0, avg_cnt / float(n_fleet))
        out.append(
            {
                "plant_id": str(plant_id),
                "start_dt": pd.Timestamp(s_ts),
                "end_dt": pd.Timestamp(e_ts),
                "duration_hours": round(float(dur_h), 2),
                "source_type": "Event Log (Filo YAT)",
                "affected_ratio": round(float(ratio), 3),
                "note": f"Event YAT: ort. {avg_cnt:.0f} (maks {max_cnt})/{n_fleet} türbin",
            }
        )
    return out


def merge_candidate_layers(
    scada_cands: List[Dict[str, Any]],
    event_cands: List[Dict[str, Any]],
    plant_id: str,
) -> pd.DataFrame:
    """Katman A (SCADA) ve Katman B (Event) adaylarını birleştirir; örtüşenleri 'SCADA + Event' yapar."""
    raw = list(scada_cands or []) + list(event_cands or [])
    if not raw:
        return _empty_alerts()

    raw.sort(key=lambda r: (pd.Timestamp(r["start_dt"]), pd.Timestamp(r["end_dt"])))
    merged: List[Dict[str, Any]] = []
    for item in raw:
        s_i = pd.Timestamp(item["start_dt"])
        e_i = pd.Timestamp(item["end_dt"])
        src_i = str(item.get("source_type") or "")
        ratio_i = float(item.get("affected_ratio") or 0.0)
        note_i = str(item.get("note") or "")
        if merged and s_i <= merged[-1]["end_dt"]:
            cur = merged[-1]
            if e_i > cur["end_dt"]:
                cur["end_dt"] = e_i
            cur["duration_hours"] = round((cur["end_dt"] - cur["start_dt"]).total_seconds() / 3600.0, 2)
            cur["affected_ratio"] = round(max(cur["affected_ratio"], ratio_i), 3)
            if src_i != cur["source_type"] and "SCADA + Event" not in cur["source_type"]:
                if ("Event" in src_i) or ("Event" in cur["source_type"]):
                    cur["source_type"] = "SCADA + Event"
                    cur["note"] = f"{cur['note']} + {note_i}".strip(" +")
                else:
                    cur["source_type"] = "SCADA PPC Tavanı"
                    if note_i and note_i not in cur["note"]:
                        cur["note"] = f"{cur['note']} | {note_i}".strip(" |")
        else:
            merged.append(
                {
                    "plant_id": str(plant_id),
                    "start_dt": s_i,
                    "end_dt": e_i,
                    "duration_hours": round((e_i - s_i).total_seconds() / 3600.0, 2),
                    "source_type": src_i,
                    "affected_ratio": round(ratio_i, 3),
                    "note": note_i,
                }
            )

    from repositories.curtailment_alert_repo import make_curtailment_alert_key

    df_out = pd.DataFrame(merged)
    df_out["alert_key"] = [
        make_curtailment_alert_key(r["plant_id"], r["start_dt"], r["end_dt"])
        for _, r in df_out.iterrows()
    ]
    return df_out[_ALERT_COLS]


def _read_narrow_scada_for_curtailment(scada_path: str, min_year: int) -> pd.DataFrame:
    if not scada_path or not os.path.exists(scada_path):
        return pd.DataFrame()
    import pyarrow as pa
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(scada_path)
    names = pf.schema_arrow.names
    tcol = _pick_existing(names, _TIME_CANDIDATES)
    pcol = _pick_existing(names, _POWER_CANDIDATES)
    lcol = _pick_existing(names, _LIMIT_CANDIDATES)
    if not tcol or not pcol or not lcol or "Turbine" not in names:
        return pd.DataFrame()

    cols = [tcol, "Turbine", pcol, lcol]
    for c_extra in (_pick_existing(names, _DSTATE_CANDIDATES), _pick_existing(names, _DTIME_CANDIDATES)):
        if c_extra and c_extra not in cols:
            cols.append(c_extra)

    filters = None
    try:
        t_field = pf.schema_arrow.field(tcol)
        if pa.types.is_timestamp(t_field.type) or pa.types.is_date(t_field.type):
            tz = getattr(t_field.type, "tz", None)
            filters = [(tcol, ">=", pd.Timestamp(year=int(min_year), month=1, day=1, tz=tz))]
    except Exception:
        filters = None

    try:
        df = pd.read_parquet(scada_path, columns=cols, filters=filters, use_threads=False)
    except Exception:
        df = pd.read_parquet(scada_path, columns=cols, use_threads=False)
    ts = pd.to_datetime(df[tcol], errors="coerce")
    return df.loc[ts.notna() & (ts.dt.year >= int(min_year))]


def _read_narrow_event_for_curtailment(event_path: str, min_year: int) -> pd.DataFrame:
    if not event_path or not os.path.exists(event_path):
        return pd.DataFrame()
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(event_path)
    names = pf.schema_arrow.names
    want = [c for c in ("Turbine", "Category", "Event", "Event text", "Time from", "Time to") if c in names]
    if "Turbine" not in want or "Time from" not in want or "Time to" not in want:
        return pd.DataFrame()
    df = pd.read_parquet(event_path, columns=want, use_threads=False)
    ts = pd.to_datetime(df["Time to"], errors="coerce")
    return df.loc[ts.notna() & (ts.dt.year >= int(min_year))]


@safe_cache_data(show_spinner=False, max_entries=24)
def _detect_plant_curtailment_candidates_cached(
    plant_id: str,
    scada_path: str,
    scada_sig: Tuple[int, int],
    event_path: str,
    event_sig: Tuple[int, int],
    min_year: int = 2026,
    cache_dir: Optional[str] = None,
) -> pd.DataFrame:
    """Santral bazlı mtime+disk önbellekli iki katmanlı aday taraması (sıcak açılış < 10 ms)."""
    cached = _try_load_disk_cache(plant_id, min_year, scada_sig, event_sig, cache_dir=cache_dir)
    if cached is not None:
        return cached

    try:
        from loaders.metadata_loader import load_turbine_metadata

        plant_meta = (load_turbine_metadata() or {}).get(plant_id, {}) or {}
    except Exception:
        plant_meta = {}

    scada_cands: List[Dict[str, Any]] = []
    if scada_sig != (0, 0):
        try:
            df_sc = _read_narrow_scada_for_curtailment(scada_path, min_year)
            scada_cands = detect_scada_curtailment_candidates_from_df(df_sc, plant_id, plant_meta=plant_meta)
            ge_ext_cands = detect_ge_external_limit_candidates_from_df(df_sc, plant_id)
            if ge_ext_cands:
                scada_cands = list(scada_cands) + ge_ext_cands
        except Exception as exc:
            logger.debug("SCADA YAT aday taraması atlandı (%s): %s", plant_id, exc)

    event_cands: List[Dict[str, Any]] = []
    if event_sig != (0, 0):
        try:
            df_ev = _read_narrow_event_for_curtailment(event_path, min_year)
            n_fleet = len(plant_meta) if isinstance(plant_meta, dict) and plant_meta else None
            event_cands = detect_event_curtailment_candidates_from_df(
                df_ev, plant_id, fleet_turbine_count=n_fleet, min_year=min_year
            )
        except Exception as exc:
            logger.debug("Event YAT aday taraması atlandı (%s): %s", plant_id, exc)

    df_out = merge_candidate_layers(scada_cands, event_cands, plant_id)
    _try_save_disk_cache(plant_id, min_year, scada_sig, event_sig, df_out, cache_dir=cache_dir)
    return df_out


def filter_candidates_against_official_and_dismissed(
    candidates_df: pd.DataFrame,
    official_df: Optional[pd.DataFrame],
    dismissed_df: Optional[pd.DataFrame],
) -> pd.DataFrame:
    """
    Aday aralıkları:
      1) Resmi `curtailment_intervals.parquet` kayıtlarıyla kesişiyorsa (`s < ie` ve `e > is`)
         otomatik kapalı sayar,
      2) Kapatılmış (`dismissed`) anahtarlarla veya aynı santralde `±1 saat` toleransla
         örtüşüyorsa listeden çıkarır.
    """
    if candidates_df is None or candidates_df.empty:
        return _empty_alerts()

    pending = candidates_df.copy()
    pending["start_dt"] = pd.to_datetime(pending["start_dt"], errors="coerce")
    pending["end_dt"] = pd.to_datetime(pending["end_dt"], errors="coerce")
    pending = pending[pending["start_dt"].notna() & pending["end_dt"].notna()].reset_index(drop=True)
    if pending.empty:
        return _empty_alerts()

    # 1) Resmi curtailment_intervals ile kesişim kontrolü
    if official_df is not None and not official_df.empty and {"sheet_name", "start_dt", "end_dt"}.issubset(official_df.columns):
        off = official_df.copy()
        off_s = pd.to_datetime(off["start_dt"], errors="coerce").to_numpy(dtype="datetime64[ns]").astype("int64")
        off_e = pd.to_datetime(off["end_dt"], errors="coerce").to_numpy(dtype="datetime64[ns]").astype("int64")
        off_sheets = off["sheet_name"].astype(str).tolist()
        valid_off = pd.to_datetime(off["start_dt"], errors="coerce").notna().to_numpy() & pd.to_datetime(off["end_dt"], errors="coerce").notna().to_numpy()

        p_s = pending["start_dt"].to_numpy(dtype="datetime64[ns]").astype("int64")
        p_e = pending["end_dt"].to_numpy(dtype="datetime64[ns]").astype("int64")
        p_plants = pending["plant_id"].astype(str).tolist()

        # Benzersiz sheet -> plant eşleşmesi önbellekle
        unique_sheets = sorted(set(off_sheets))
        keep_mask = np.ones(len(pending), dtype=bool)
        for pid in sorted(set(p_plants)):
            matched_sheets = {sh for sh in unique_sheets if _plant_matches_sheet(sh, pid)}
            if not matched_sheets:
                continue
            row_off_mask = valid_off & np.array([sh in matched_sheets for sh in off_sheets], dtype=bool)
            if not row_off_mask.any():
                continue
            os_sub = off_s[row_off_mask]
            oe_sub = off_e[row_off_mask]
            for i in range(len(pending)):
                if p_plants[i] != pid:
                    continue
                if bool(((os_sub < p_e[i]) & (oe_sub > p_s[i])).any()):
                    keep_mask[i] = False
        pending = pending.loc[keep_mask].reset_index(drop=True)

    if pending.empty:
        return _empty_alerts()

    # 2) Dismissed kontrolü (aynı alert_key veya aynı santral ±1 saat)
    if dismissed_df is not None and not dismissed_df.empty:
        d_keys = set(dismissed_df.get("alert_key", pd.Series(dtype=str)).astype(str).tolist())
        d_plants = dismissed_df.get("plant_id", pd.Series(dtype=str)).astype(str).to_numpy()
        d_s = pd.to_datetime(dismissed_df.get("start_ts"), errors="coerce").to_numpy(dtype="datetime64[ns]").astype("int64")
        d_e = pd.to_datetime(dismissed_df.get("end_ts"), errors="coerce").to_numpy(dtype="datetime64[ns]").astype("int64")

        p_keys = pending["alert_key"].astype(str).tolist()
        p_plants2 = pending["plant_id"].astype(str).to_numpy()
        p_s2 = pending["start_dt"].to_numpy(dtype="datetime64[ns]").astype("int64")
        p_e2 = pending["end_dt"].to_numpy(dtype="datetime64[ns]").astype("int64")
        tol1 = 3_600_000_000_000  # 1 saat (ns)

        drop2 = np.zeros(len(pending), dtype=bool)
        for j in range(len(pending)):
            if p_keys[j] in d_keys:
                drop2[j] = True
                continue
            sel = d_plants == p_plants2[j]
            if sel.any() and bool((((d_s[sel] - tol1) <= p_e2[j]) & ((d_e[sel] + tol1) >= p_s2[j])).any()):
                drop2[j] = True
        pending = pending.loc[~drop2].reset_index(drop=True)

    return pending[_ALERT_COLS] if not pending.empty else _empty_alerts()


def list_pending_curtailment_alerts(
    authorized_plants: Optional[Sequence[str]] = None,
    official_df: Optional[pd.DataFrame] = None,
    db_path: Optional[str] = None,
    min_year: int = 2026,
    cache_dir: Optional[str] = None,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Yetkili rüzgâr santralleri için `(pending_df, dismissed_df)` döndürür.
    """
    from repositories.curtailment_alert_repo import list_dismissed_curtailment_alerts

    try:
        dismissed_df = list_dismissed_curtailment_alerts(db_path=db_path)
    except Exception as exc:
        logger.debug("Kapatılan YAT uyarıları okunamadı: %s", exc)
        dismissed_df = pd.DataFrame(
            columns=["id", "alert_key", "plant_id", "start_ts", "end_ts", "source_type", "dismissed_by", "reason", "dismissed_at"]
        )

    if authorized_plants is not None:
        plants = [str(p) for p in authorized_plants]
    else:
        try:
            from config.plant_registry import list_plants

            plants = [
                str(p.get("id"))
                for p in (list_plants() or [])
                if p.get("id") and "hpp" not in str(p.get("id")).lower() and "hes" not in str(p.get("id")).lower()
            ]
        except Exception:
            plants = []

    if not plants:
        return _empty_alerts(), dismissed_df

    from config.data_paths import oku_event, oku_scada

    cands: List[pd.DataFrame] = []
    for pid in plants:
        if "hpp" in pid.lower() or "hes" in pid.lower():
            continue
        try:
            sp = str(oku_scada(pid))
            ep = str(oku_event(pid))
            df_c = _detect_plant_curtailment_candidates_cached(
                plant_id=pid,
                scada_path=sp,
                scada_sig=_file_sig(sp),
                event_path=ep,
                event_sig=_file_sig(ep),
                min_year=int(min_year),
                cache_dir=cache_dir,
            )
            if df_c is not None and not df_c.empty:
                cands.append(df_c)
        except Exception as exc:
            logger.debug("YAT aday taraması atlandı (%s): %s", pid, exc)

    all_cands = pd.concat(cands, ignore_index=True) if cands else _empty_alerts()

    if official_df is None:
        try:
            from services.curtailment_service import load_curtailment_dataframe

            official_df = load_curtailment_dataframe()
        except Exception:
            official_df = pd.DataFrame()

    pending = filter_candidates_against_official_and_dismissed(all_cands, official_df, dismissed_df)
    if not dismissed_df.empty and plants:
        try:
            dismissed_df = dismissed_df[dismissed_df["plant_id"].astype(str).isin(plants)].reset_index(drop=True)
        except Exception:
            pass
    return pending, dismissed_df
