"""
Tüm Saha Enerji Kesintisi Şüphesi — SCADA tabanlı uyarı servisi.

Borusan EnBW Enerji — Santral İşletme & Operasyon Modülü.

İmza: şebeke enerjisi varken duran türbinler iç tüketimden negatif güç
çeker (`-10..-25 kW`); tam `0.0` veya `NaN` (telemetriyle birlikte) tüm
saha enerji kesintisi şüphesidir. Kayıt girilince (`±2 sa` kesişim) veya
kullanıcı "Şalt Kesintisi Değil" deyince uyarı otomatik/kalıcı kapanır.

Tespit mantığı UI dışındadır; bu servis saf + vektöreldir (`groupby`
içinde Python `lambda` kullanılmaz).
"""
from __future__ import annotations

import calendar
import os
from typing import List, Optional, Tuple

import pandas as pd

from infrastructure.cache import safe_cache_data

_TIME_CANDIDATES = ("PCTimeStamp", "Timestamp", "TimeStamp", "Time", "time", "timestamp")
_POWER_CANDIDATES = ("ActivePower_kW", "Power_kW", "Power", "power_kw", "power")
_WIND_CANDIDATES = ("WindSpeed_ms", "WindSpeed", "windspeed_ms")
_GAP_CANDIDATES = ("Gap_Filled", "GapFilled", "gap_filled")

_ALERT_COLS = [
    "alert_key", "plant_id", "start_dt", "end_dt",
    "duration_hours", "affected_ratio", "note",
]


def _pick_existing(columns, candidates: Tuple[str, ...]) -> Optional[str]:
    cols = list(columns)
    lower = {str(c).lower(): c for c in cols}
    for cand in candidates:
        if cand in cols:
            return cand
        if cand.lower() in lower:
            return lower[cand.lower()]
    return None


def _empty_alerts() -> pd.DataFrame:
    return pd.DataFrame(columns=_ALERT_COLS)


def detect_plant_outage_candidates_from_df(
    df_scada, plant_id: str, min_duration_min: float = 30.0
) -> pd.DataFrame:
    """SCADA dilimlerinden tüm saha kesinti adayı aralıkları üretir.

    10 dk dilimde: ölü+eksik oranı `>= 0.85` VE `|toplam güç| <= 5 kW` VE
    telemetri-ölü+eksik oranı `>= 0.50` ise dilim şüphelidir. Bitişik dilimler
    (boşluk `<= 20 dk`) birleştirilir; `>= min_duration_min` ve en az 3 dilim
    sürenler + ay-sonu export boşluğu filtresi sonrası döndürülür.
    """
    import numpy as _np

    if df_scada is None or getattr(df_scada, "empty", True):
        return _empty_alerts()
    tcol = _pick_existing(df_scada.columns, _TIME_CANDIDATES)
    pcol = _pick_existing(df_scada.columns, _POWER_CANDIDATES)
    if tcol is None or pcol is None or "Turbine" not in df_scada.columns:
        return _empty_alerts()
    try:
        n_fleet = int(df_scada["Turbine"].nunique())
    except Exception:
        return _empty_alerts()
    if n_fleet < 2:
        return _empty_alerts()

    try:
        ts = pd.to_datetime(df_scada[tcol], errors="coerce")
        pv = pd.to_numeric(df_scada[pcol], errors="coerce")
        wcol = _pick_existing(df_scada.columns, _WIND_CANDIDATES)
        wv = pd.to_numeric(df_scada[wcol], errors="coerce") if wcol else None
        gcol = _pick_existing(df_scada.columns, _GAP_CANDIDATES)
        if gcol is not None:
            g = df_scada[gcol]
            try:
                if str(g.dtype) == "bool":
                    gap_filled = g.fillna(False).to_numpy(dtype=bool)
                else:
                    gap_filled = (
                        g.astype(str).str.strip().str.lower()
                        .isin(["true", "1", "1.0", "t", "yes", "y"])
                        .to_numpy(dtype=bool)
                    )
            except Exception:
                gap_filled = _np.zeros(len(df_scada), dtype=bool)
        else:
            gap_filled = _np.zeros(len(df_scada), dtype=bool)

        work = pd.DataFrame({
            "_bin": ts.dt.floor("10min"),
            "_dead": (pv.isna() | (pv == 0.0)).to_numpy(dtype=bool),
            "_pv": pv.to_numpy(dtype=float),
        })
        if wv is not None:
            _telem = (pv.isna() | wv.isna()).to_numpy(dtype=bool) | gap_filled
        else:
            _telem = (pv.isna()).to_numpy(dtype=bool) | gap_filled
        work["_telem_dead"] = _telem
        work = work[work["_bin"].notna()]
        if work.empty:
            return _empty_alerts()

        grp = work.groupby("_bin", observed=True)
        bin_n = grp.size()
        bin_dead = grp["_dead"].sum()
        bin_telem = grp["_telem_dead"].sum()
        bin_psum = grp["_pv"].sum()
        bins = pd.DataFrame({
            "ts": bin_n.index,
            "n": bin_n.to_numpy(dtype=float),
            "n_dead": bin_dead.to_numpy(dtype=float),
            "n_telem": bin_telem.to_numpy(dtype=float),
            "p_sum": bin_psum.to_numpy(dtype=float),
        }).sort_values("ts").reset_index(drop=True)
        bins["missing"] = (_np.clip(n_fleet - bins["n"].to_numpy(dtype=float), 0, None))
        dead_ratio = (bins["n_dead"] + bins["missing"]) / float(n_fleet)
        telem_ratio = (bins["n_telem"] + bins["missing"]) / float(n_fleet)
        bins["hit"] = (
            (dead_ratio >= 0.85)
            & (bins["p_sum"].abs() <= 5.0)
            & (telem_ratio >= 0.50)
        )
        hit = bins[bins["hit"]].reset_index(drop=True)
        if hit.empty:
            return _empty_alerts()

        diff_min = hit["ts"].diff().dt.total_seconds().div(60.0)
        hit["grp"] = (diff_min.gt(20.0)).cumsum()
        recs = []
        for _, _g in hit.groupby("grp", observed=True):
            n_bins = len(_g)
            if n_bins < 3:
                continue
            s_dt = pd.Timestamp(_g["ts"].iloc[0])
            e_dt = pd.Timestamp(_g["ts"].iloc[-1]) + pd.Timedelta(minutes=10)
            dur_h = (e_dt - s_dt).total_seconds() / 3600.0
            if dur_h * 60.0 < float(min_duration_min):
                continue
            # Ay-sonu export boşluğu filtresi (Saros vakası)
            try:
                last_day = calendar.monthrange(s_dt.year, s_dt.month)[1]
                is_month_end_start = (
                    s_dt.day == last_day
                    and (s_dt.hour, s_dt.minute) in ((0, 0), (0, 10))
                )
                nxt_m = s_dt.month % 12 + 1
                nxt_y = s_dt.year + (1 if s_dt.month == 12 else 0)
                is_next_month_start = (
                    e_dt.year == nxt_y and e_dt.month == nxt_m
                    and e_dt.day == 1 and e_dt.hour == 0 and e_dt.minute == 0
                )
                if is_month_end_start and is_next_month_start and 23.5 <= dur_h <= 24.5:
                    continue
            except Exception:
                pass
            ratio = float((( _g["n_dead"] + _g["missing"]) / float(n_fleet)).mean())
            recs.append({
                "plant_id": str(plant_id),
                "start_dt": s_dt,
                "end_dt": e_dt,
                "duration_hours": round(float(dur_h), 2),
                "affected_ratio": round(float(ratio), 3),
                "note": f"{n_bins} dilim · ort. etkilenme %{ratio * 100.0:.0f}",
            })
        if not recs:
            return _empty_alerts()
        out = pd.DataFrame(recs)
        try:
            from repositories.substation_outage_repo import make_substation_alert_key
            out["alert_key"] = [
                make_substation_alert_key(r["plant_id"], r["start_dt"], r["end_dt"])
                for _, r in out.iterrows()
            ]
        except Exception:
            out["alert_key"] = ""
        return out[_ALERT_COLS]
    except Exception:
        return _empty_alerts()


_SUB_DISK_CACHE_VER = 1


def _substation_disk_cache_path(scada_path: str, min_year: int) -> str:
    return os.path.join(
        os.path.dirname(os.path.abspath(str(scada_path))),
        f".substation_alerts_y{int(min_year)}.json",
    )


def _try_load_substation_disk_cache(scada_path: str, min_year: int):
    """scada.parquet (mtime_ns, size) eşleşiyorsa ~2 KB disk önbelleğini milisaniyede okur."""
    import json
    try:
        st_sc = os.stat(str(scada_path))
        cpath = _substation_disk_cache_path(scada_path, min_year)
        if not os.path.exists(cpath):
            return None
        with open(cpath, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if (
            not isinstance(payload, dict)
            or payload.get("ver") != _SUB_DISK_CACHE_VER
            or payload.get("mtime_ns") != int(st_sc.st_mtime_ns)
            or payload.get("size") != int(st_sc.st_size)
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


def _try_save_substation_disk_cache(scada_path: str, min_year: int, df_alerts: pd.DataFrame) -> None:
    """Küçük şalt uyarı özetini atomik JSON olarak diske yazar (sunucu restartında 0 tarama)."""
    import json
    try:
        st_sc = os.stat(str(scada_path))
        cpath = _substation_disk_cache_path(scada_path, min_year)
        rows = []
        if df_alerts is not None and not df_alerts.empty:
            for _, r in df_alerts.iterrows():
                rec = {}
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
            "ver": _SUB_DISK_CACHE_VER,
            "mtime_ns": int(st_sc.st_mtime_ns),
            "size": int(st_sc.st_size),
            "rows": rows,
        }
        tmp = f"{cpath}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, cpath)
    except Exception:
        pass


@safe_cache_data(show_spinner=False, max_entries=24)
def detect_plant_outage_candidates_cached(
    plant_id: str, scada_path: str, scada_mtime: float, min_year: int = 2026
) -> pd.DataFrame:
    """Parquet'ten yalnızca dar sütunları ve `>= min_year` satır gruplarını okuyup
    adayları döndürür (RAM + disk mtime önbellekli)."""
    del scada_mtime  # cache invalidation key
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except Exception:
        return _empty_alerts()
    try:
        if not scada_path or not os.path.exists(str(scada_path)):
            return _empty_alerts()
        cached_disk = _try_load_substation_disk_cache(scada_path, min_year)
        if cached_disk is not None:
            return cached_disk

        pf = pq.ParquetFile(str(scada_path))
        schema_names = pf.schema.names
        tcol = _pick_existing(schema_names, _TIME_CANDIDATES)
        pcol = _pick_existing(schema_names, _POWER_CANDIDATES)
        cols = [c for c in [tcol, "Turbine" if "Turbine" in schema_names else None, pcol] if c]
        wcol = _pick_existing(schema_names, _WIND_CANDIDATES)
        if wcol:
            cols.append(wcol)
        gcol = _pick_existing(schema_names, _GAP_CANDIDATES)
        if gcol:
            cols.append(gcol)
        cols = list(dict.fromkeys(cols))
        if not tcol or not pcol or "Turbine" not in cols:
            return _empty_alerts()

        # PyArrow satır-grubu budaması: 2023-2025 verisini hiç RAM'e almadan atla
        filters = None
        try:
            t_field = pf.schema_arrow.field(tcol)
            if pa.types.is_timestamp(t_field.type) or pa.types.is_date(t_field.type):
                _tz = getattr(t_field.type, "tz", None)
                filters = [(tcol, ">=", pd.Timestamp(year=int(min_year), month=1, day=1, tz=_tz))]
        except Exception:
            filters = None

        try:
            df = pd.read_parquet(str(scada_path), columns=cols, filters=filters, use_threads=False)
        except Exception:
            df = pd.read_parquet(str(scada_path), columns=cols, use_threads=False)

        ts = pd.to_datetime(df[tcol], errors="coerce")
        valid_mask = ts.notna() & (ts.dt.year >= int(min_year))
        df = df[valid_mask]
        if df.empty:
            out = _empty_alerts()
        else:
            out = detect_plant_outage_candidates_from_df(df, plant_id)
        _try_save_substation_disk_cache(scada_path, min_year, out)
        return out
    except Exception:
        return _empty_alerts()


def _candidates_for_plant(plant_id: str, min_year: int = 2026) -> pd.DataFrame:
    """Tek santral için dosya çözümleme + mtime önbellekli aday taraması."""
    try:
        from config.data_paths import oku_scada_10min as _dp10, oku_scada as _dps
    except Exception:
        return _empty_alerts()
    cand_path = None
    try:
        _p10 = str(_dp10(plant_id))
        if _p10 and os.path.exists(_p10):
            cand_path = _p10
    except Exception:
        pass
    if cand_path is None:
        try:
            _ps = str(_dps(plant_id))
            if _ps and os.path.exists(_ps):
                cand_path = _ps
        except Exception:
            pass
    if not cand_path:
        return _empty_alerts()
    try:
        mtime = float(os.path.getmtime(cand_path))
    except Exception:
        return _empty_alerts()
    try:
        return detect_plant_outage_candidates_cached(plant_id, cand_path, mtime, int(min_year))
    except Exception:
        return _empty_alerts()


def _plant_matches_sheet(sheet_name: str, plant_id: str) -> bool:
    a = str(sheet_name or "").strip().lower()
    b = str(plant_id or "").strip().lower()
    if not a or not b:
        return False
    return (a in b) or (b in a)


def list_pending_substation_alerts(
    authorized_plants=None, db_path=None, min_year: int = 2026
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """(pending_df, dismissed_df) döndürür; kayıt/dismiss ile otomatik kapanır."""
    import numpy as _np

    # --- Dismissed (her durumda) ---
    try:
        from repositories.substation_outage_repo import list_dismissed_substation_alerts
        dismissed_df = list_dismissed_substation_alerts(db_path=db_path)
    except Exception:
        dismissed_df = pd.DataFrame(
            columns=["id", "alert_key", "plant_id", "start_ts", "end_ts",
                     "dismissed_by", "reason", "dismissed_at"]
        )

    # --- Taranacak santraller ---
    if authorized_plants is not None:
        plants: List[str] = [str(p) for p in list(authorized_plants)]
    else:
        try:
            from config.plant_registry import list_plants as _lp
            plants = [str(p.get("id")) for p in _lp() if p.get("id")]
            plants = [p for p in plants if "hpp" not in p.lower() and "hes" not in p.lower()]
            try:
                from utils.role_manager import filter_authorized_plants as _faf
                plants = list(_faf(plants))
            except Exception:
                pass
        except Exception:
            plants = []
    cands: List[pd.DataFrame] = []
    for pid in plants:
        try:
            df_c = _candidates_for_plant(pid, int(min_year))
            if df_c is not None and not getattr(df_c, "empty", True):
                cands.append(df_c)
        except Exception:
            continue
    pending = pd.concat(cands, ignore_index=True) if cands else _empty_alerts()
    if pending.empty:
        if not dismissed_df.empty and plants:
            try:
                dismissed_df = dismissed_df[dismissed_df["plant_id"].astype(str).isin(plants)]
            except Exception:
                pass
        return pending, dismissed_df

    pending["start_dt"] = pd.to_datetime(pending["start_dt"], errors="coerce")
    pending["end_dt"] = pd.to_datetime(pending["end_dt"], errors="coerce")
    pending = pending[pending["start_dt"].notna() & pending["end_dt"].notna()]
    if pending.empty:
        return pending, dismissed_df

    # --- Otomatik kapanma #1: kayıtlı şalt kesintisi (±2 sa) ---
    try:
        from repositories.substation_outage_repo import list_substation_outages
        outages = list_substation_outages(db_path=db_path)
    except Exception:
        outages = pd.DataFrame()
    if outages is not None and not getattr(outages, "empty", True) and "plant_id" in outages.columns:
        try:
            o_start = pd.to_datetime(outages.get("start_ts"), errors="coerce")
            o_end = pd.to_datetime(outages.get("end_ts"), errors="coerce")
            o_ong = None
            if "is_ongoing" in outages.columns:
                try:
                    o_ong = pd.to_numeric(outages["is_ongoing"], errors="coerce").fillna(0).to_numpy(dtype=float) == 1
                except Exception:
                    o_ong = None
            now_ts = pd.Timestamp.now()
            o_end_f = o_end.copy()
            try:
                if o_ong is not None:
                    o_end_f = o_end_f.where(~pd.Series(o_ong, index=o_end_f.index), now_ts)
            except Exception:
                pass
            o_end_f = o_end_f.fillna(o_start)
            o_plants = outages["plant_id"].astype(str).to_numpy()
            keep_mask = _np.ones(len(pending), dtype=bool)
            p_plants = pending["plant_id"].astype(str).to_numpy()
            p_s = pending["start_dt"].to_numpy(dtype="datetime64[ns]").astype("int64")
            p_e = pending["end_dt"].to_numpy(dtype="datetime64[ns]").astype("int64")
            o_s = o_start.to_numpy(dtype="datetime64[ns]").astype("int64")
            o_e = o_end_f.to_numpy(dtype="datetime64[ns]").astype("int64")
            tol = 2 * 3_600_000_000_000
            for i in range(len(pending)):
                try:
                    sel = o_plants == p_plants[i]
                    if not bool(sel.any()):
                        continue
                    if bool((((o_s[sel] - tol) <= p_e[i]) & ((o_e[sel] + tol) >= p_s[i])).any()):
                        keep_mask[i] = False
                except Exception:
                    continue
            pending = pending.loc[keep_mask].reset_index(drop=True)
        except Exception:
            pass
    if pending.empty:
        return pending, dismissed_df

    # --- Otomatik kapanma #2: kapatılmış uyarı (aynı key veya aynı santral ±1 sa) ---
    if dismissed_df is not None and not getattr(dismissed_df, "empty", True):
        try:
            d_keys = set(dismissed_df.get("alert_key", pd.Series(dtype=str)).astype(str).tolist())
            d_plants = dismissed_df.get("plant_id", pd.Series(dtype=str)).astype(str).to_numpy()
            d_s = pd.to_datetime(dismissed_df.get("start_ts"), errors="coerce").to_numpy(dtype="datetime64[ns]").astype("int64")
            d_e = pd.to_datetime(dismissed_df.get("end_ts"), errors="coerce").to_numpy(dtype="datetime64[ns]").astype("int64")
            p_keys = pending.get("alert_key", pd.Series(dtype=str)).astype(str).to_numpy()
            p_plants2 = pending["plant_id"].astype(str).to_numpy()
            p_s2 = pending["start_dt"].to_numpy(dtype="datetime64[ns]").astype("int64")
            p_e2 = pending["end_dt"].to_numpy(dtype="datetime64[ns]").astype("int64")
            tol1 = 3_600_000_000_000
            drop2 = _np.zeros(len(pending), dtype=bool)
            for j in range(len(pending)):
                if p_keys[j] in d_keys:
                    drop2[j] = True
                    continue
                try:
                    sel = d_plants == p_plants2[j]
                    if bool(sel.any()) and bool(
                        (((d_s[sel] - tol1) <= p_e2[j]) & ((d_e[sel] + tol1) >= p_s2[j])).any()
                    ):
                        drop2[j] = True
                except Exception:
                    continue
            pending = pending.loc[~drop2].reset_index(drop=True)
        except Exception:
            pass
    if pending.empty:
        return pending, dismissed_df

    # --- Bilgi notu: aynı saatte YAT/Kısıntı kaydı (gizlemez, operatöre bilgi) ---
    try:
        from config.data_paths import oku_ortak as _dp_ortak2
        _cp2 = str(_dp_ortak2("curtailment_intervals.parquet"))
        _curt_df = None
        if _cp2 and os.path.exists(_cp2):
            try:
                import pyarrow.parquet as _pq
                _have = [c for c in ["sheet_name", "start_dt", "end_dt"] if c in _pq.ParquetFile(_cp2).schema.names]
                if set(["sheet_name", "start_dt", "end_dt"]).issubset(set(_have)):
                    _curt_df = pd.read_parquet(_cp2, columns=["sheet_name", "start_dt", "end_dt"])
            except Exception:
                _curt_df = None
        if _curt_df is not None and not _curt_df.empty:
            _cs = pd.to_datetime(_curt_df["start_dt"], errors="coerce").to_numpy(dtype="datetime64[ns]").astype("int64")
            _ce = pd.to_datetime(_curt_df["end_dt"], errors="coerce").to_numpy(dtype="datetime64[ns]").astype("int64")
            _sh = _curt_df["sheet_name"].astype(str).to_numpy()
            _notes = pending["note"].astype(str).tolist()
            _ps = pending["start_dt"].to_numpy(dtype="datetime64[ns]").astype("int64")
            _pe = pending["end_dt"].to_numpy(dtype="datetime64[ns]").astype("int64")
            _pp = pending["plant_id"].astype(str).to_numpy()
            for k in range(len(pending)):
                try:
                    _sel = _np.array([_plant_matches_sheet(_sh[m], _pp[k]) for m in range(len(_sh))], dtype=bool)
                    if bool(_sel.any()) and bool((((_cs[_sel]) <= _pe[k]) & ((_ce[_sel]) >= _ps[k])).any()):
                        if "YAT/Kısıntı" not in _notes[k]:
                            _notes[k] = (_notes[k] + " · Aynı saatte YAT/Kısıntı kaydı mevcut").strip(" ·")
                except Exception:
                    continue
            pending["note"] = _notes
    except Exception:
        pass

    try:
        pending = pending.sort_values(["plant_id", "start_dt"]).reset_index(drop=True)
    except Exception:
        pass
    try:
        if dismissed_df is not None and not dismissed_df.empty and "plant_id" in dismissed_df.columns:
            _pls = set(pending["plant_id"].astype(str).tolist()) | set(plants)
            dismissed_df = dismissed_df[dismissed_df["plant_id"].astype(str).isin(_pls)].reset_index(drop=True)
    except Exception:
        pass
    return pending, dismissed_df