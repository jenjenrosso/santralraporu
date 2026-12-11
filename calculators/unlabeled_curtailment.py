# -*- coding: utf-8 -*-
"""Etiketsiz filo çapında PPC (santral tavan) kısıntı dedektörü.

Talimat Excel'inde kaydı olmayan ancak tüm sahanın aynı anda aynı dış limite
dayandığı 10 dakikalık dilimleri, YAT/RCS aralığı gibi işlemek için saf,
vektörel ve RAM-dostu aralık tespiti yapar.

Kullanım sözleşmesi:
- Girdi yalnızca dar sütunlardır (time, Turbine, p_act, p_lim, derate state/time);
  tüm saha tek DataFrame olarak verilir (parçalı yolda çağıran taraf dar okuma yapar).
- Çıktı, timestamp bazında birleştirilmiş `(start_ts, end_ts)` aralık listesidir;
  her slot `[ts, ts + 10 min)` aralığını kapsar.
- UI/Streamlit bağımlılığı yoktur; data/'ya yazmaz.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


def _to_tr_lower(s: Any) -> str:
    try:
        t = str(s).strip().lower()
    except Exception:
        return ""
    for _a, _b in (("ı", "i"), ("ş", "s"), ("ğ", "g"), ("ü", "u"), ("ö", "o"), ("ç", "c")):
        t = t.replace(_a, _b)
    return t


def detect_unlabeled_fleet_curtailment_intervals(
    df_narrow: pd.DataFrame,
    time_col: str,
    p_col: str,
    lim_col: Optional[str] = None,
    derate_state_col: Optional[str] = None,
    derate_time_col: Optional[str] = None,
    rated_by_turbine: Optional[Dict[Any, float]] = None,
    plant_rated_mw: Optional[float] = None,
    min_turbines: int = 4,
    min_fleet_ratio: float = 0.70,
    min_consecutive_slots: int = 2,
) -> List[Tuple[pd.Timestamp, pd.Timestamp]]:
    """Saha-geneli etiketsiz PPC kısıntı aralıklarını tespit eder (saf, vektörel).

    4 fiziksel şartın tamamı sağlandığında dilimler yakalanır:
    1. Gerçekten limite dayanma (Active Cap Binding),
    2. Saha geneli eş zamanlılık (>= min_fleet_ratio, payda = limit etiketli çalışanlar),
    3. PPC tavan imzası (dar IQR bandı VEYA düşük toplam taban VEYA d_state==18 çoğunluğu),
    4. Süreklilik (>= min_consecutive_slots ardışık 10 dk dilim).
    """
    empty: List[Tuple[pd.Timestamp, pd.Timestamp]] = []
    try:
        if df_narrow is None or getattr(df_narrow, "empty", True):
            return empty
        if not time_col or time_col not in df_narrow.columns:
            return empty
        if "Turbine" not in df_narrow.columns:
            return empty
        if not p_col or p_col not in df_narrow.columns:
            return empty
        if not lim_col or lim_col not in df_narrow.columns:
            return empty
    except Exception:
        return empty

    try:
        ts = pd.to_datetime(df_narrow[time_col], errors="coerce")
        if ts.isna().all():
            return empty
        p_act = pd.to_numeric(df_narrow[p_col], errors="coerce").to_numpy(dtype=float)
        p_lim = pd.to_numeric(df_narrow[lim_col], errors="coerce").to_numpy(dtype=float)
        turbs = df_narrow["Turbine"].astype(str).to_numpy()

        if derate_state_col and derate_state_col in df_narrow.columns:
            d_state = pd.to_numeric(df_narrow[derate_state_col], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        else:
            d_state = np.zeros(len(df_narrow), dtype=float)
        if derate_time_col and derate_time_col in df_narrow.columns:
            d_time = pd.to_numeric(df_narrow[derate_time_col], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        else:
            d_time = np.zeros(len(df_narrow), dtype=float)

        rated = np.full(len(df_narrow), np.nan, dtype=float)
        if rated_by_turbine:
            try:
                for _i, _t in enumerate(turbs):
                    try:
                        _v = float(rated_by_turbine.get(_t, float("nan")))
                    except (TypeError, ValueError):
                        _v = float("nan")
                    rated[_i] = _v
            except Exception:
                pass

        running = np.isfinite(p_act) & (p_act > 0.0)
        lim_finite = np.isfinite(p_lim)
        eligible = running & lim_finite

        int_der = (d_time > 10.0) & (~np.isin(d_state, [0.0, 18.0]))
        with np.errstate(invalid="ignore", divide="ignore"):
            cap = np.maximum(35.0, 0.05 * p_lim)
        bind = (
            eligible
            & np.isfinite(rated)
            & (p_lim > 50.0)
            & (p_lim < 0.90 * rated)
            & (~int_der)
            & (np.abs(p_act - p_lim) <= cap)
        )

        w = pd.DataFrame({
            "ts": pd.to_datetime(ts.values),
            "bind": bind,
            "elig": eligible,
            "plim": np.where(lim_finite, p_lim, np.nan),
            "d18": (d_state == 18.0),
        }).dropna(subset=["ts"])
        if w.empty:
            return empty
        g = w.groupby("ts", sort=True)
        n_elig = g["elig"].sum()
        n_bind = g["bind"].sum()
        ok_ratio = (n_bind >= int(min_turbines)) & (n_elig >= int(min_turbines)) & (
            (n_bind / n_elig.replace(0, np.nan)) >= float(min_fleet_ratio)
        )
        cand_ts = ok_ratio[ok_ratio.fillna(False)].index
        if len(cand_ts) == 0:
            return empty
        cand_set = set(cand_ts)

        keep_ts = []
        for _t in cand_ts:
            try:
                sub = w[(w["ts"] == _t) & (w["bind"])]
            except Exception:
                continue
            if sub.empty:
                continue
            vals = pd.to_numeric(sub["plim"], errors="coerce").dropna().to_numpy(dtype=float)
            if vals.size == 0:
                continue
            _med = float(np.median(vals))
            _hit = False
            if _med > 0:
                _q75, _q25 = float(np.percentile(vals, 75)), float(np.percentile(vals, 25))
                if ((_q75 - _q25) / _med) <= 0.15:
                    _hit = True
            if not _hit and plant_rated_mw is not None:
                try:
                    _prm = float(plant_rated_mw)
                except (TypeError, ValueError):
                    _prm = None
                if _prm is not None and _prm > 0:
                    if float(np.sum(vals)) / 1000.0 <= max(12.0, 0.35 * _prm):
                        _hit = True
            if not _hit:
                try:
                    _d18r = float(sub["d18"].mean())
                except Exception:
                    _d18r = 0.0
                if _d18r >= 0.70:
                    _hit = True
            if _hit:
                keep_ts.append(_t)
        if not keep_ts:
            return empty

        keep_ts = sorted(set(keep_ts))
        try:
            keep_arr = pd.to_datetime(pd.Series(keep_ts)).to_numpy(dtype="datetime64[ns]")
        except Exception:
            return empty
        intervals: List[Tuple[pd.Timestamp, pd.Timestamp]] = []
        _run_start = keep_arr[0]
        _prev = keep_arr[0]
        _run_len = 1
        for _cur in keep_arr[1:]:
            try:
                _gap_min = (pd.Timestamp(_cur) - pd.Timestamp(_prev)).total_seconds() / 60.0
            except Exception:
                _gap_min = float("inf")
            if abs(_gap_min - 10.0) <= 1e-6:
                _prev = _cur
                _run_len += 1
            else:
                if _run_len >= int(min_consecutive_slots):
                    intervals.append((pd.Timestamp(_run_start), pd.Timestamp(_prev) + pd.Timedelta(minutes=10)))
                _run_start = _cur
                _prev = _cur
                _run_len = 1
        if _run_len >= int(min_consecutive_slots):
            intervals.append((pd.Timestamp(_run_start), pd.Timestamp(_prev) + pd.Timedelta(minutes=10)))
        return intervals
    except Exception:
        return empty


def intervals_to_bool_mask(
    ts_vals: Any,
    intervals: Optional[List[Tuple[Any, Any]]],
) -> np.ndarray:
    """Zaman damgalarını aralık listesiyle vektörel eşler (O(N log M))."""
    try:
        import pandas as _pd
        import numpy as _np

        ts_arr = _pd.to_datetime(pd.Series(list(ts_vals)) if not isinstance(ts_vals, _pd.Series) else ts_vals, errors="coerce").to_numpy(dtype="datetime64[ns]")
    except Exception:
        try:
            return np.zeros(len(ts_vals), dtype=bool)
        except Exception:
            return np.array([], dtype=bool)
    n = len(ts_arr)
    if not intervals:
        return np.zeros(n, dtype=bool)
    try:
        s_list = []
        e_list = []
        for _s, _e in intervals:
            try:
                s_list.append(pd.Timestamp(_s).to_datetime64())
                e_list.append(pd.Timestamp(_e).to_datetime64())
            except Exception:
                continue
        if not s_list:
            return np.zeros(n, dtype=bool)
        order = np.argsort(np.array(s_list))
        s_sorted = np.array(s_list)[order]
        e_sorted = np.array(e_list)[order]
        ms = [s_sorted[0]]
        me = [e_sorted[0]]
        for _s, _e in zip(s_sorted[1:], e_sorted[1:]):
            if _s <= me[-1]:
                if _e > me[-1]:
                    me[-1] = _e
            else:
                ms.append(_s)
                me.append(_e)
        arr_s = np.array(ms)
        arr_e = np.array(me)
        pos = np.searchsorted(arr_s, ts_arr, side="right") - 1
        return (pos >= 0) & (ts_arr < arr_e[np.clip(pos, 0, len(arr_e) - 1)])
    except Exception:
        return np.zeros(n, dtype=bool)
