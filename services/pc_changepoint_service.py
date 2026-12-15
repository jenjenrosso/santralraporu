# -*- coding: utf-8 -*-
"""
Power Curve Rejim Değişimi / Kırılma Noktası Tespit Servisi (Change-Point Detection)
====================================================================================
`scada.parquet` içindeki yalnızca saf temiz çalışma (`Is_Pure_Normal == True`) 10 dk'lık
verileri IEC hava yoğunluğu düzeltmeli teorik güç eğrisi ile kıyaslayarak günlük temiz
Net Sapma (%) serisini çıkarır; ardından Binary Segmentation + Welch t-testi ile
kalıcı performans bozulması (📉) ve iyileşme (📈) tarihlerini tespit eder.
"""
from __future__ import annotations

import datetime
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from infrastructure.cache import safe_cache_data


def _welch_t_stat(left: np.ndarray, right: np.ndarray) -> float:
    n1, n2 = len(left), len(right)
    if n1 < 5 or n2 < 5:
        return 0.0
    v1 = float(np.var(left, ddof=1))
    v2 = float(np.var(right, ddof=1))
    se = float(np.sqrt(v1 / n1 + v2 / n2))
    if se <= 1e-9:
        diff = float(abs(np.mean(right) - np.mean(left)))
        return 99.0 if diff > 0.1 else 0.0
    return float(abs(np.mean(right) - np.mean(left)) / se)


# ---------------------------------------------------------------------------
# Fiziksel Rejim Sınıflandırması (kural: Bölüm 4.1)
# ---------------------------------------------------------------------------
REGIME_IMPROVEMENT = "📈 İyileşme"
REGIME_DEGRADATION = "📉 Bozulma"
REGIME_ABNORMAL_SHIFT = "⚠️ Anormal Pozitif Kayma (Sensör / Anemometre Şüphesi)"
REGIME_NORMALIZATION = "🔄 Normalizasyon (Sensör Geri Dönüşü)"
REGIME_FLAT = "➖ Değişim Yok"

# Mutlak mod tavanları: garanti eğrisinin üstünde kalıcı +%6 üzeri pozitif
# sapma fiziksel üretim artışı değil, ölçüm kayması şüphesidir.
_ABNORMAL_POSITIVE_CAP = 6.0
_NORMAL_BAND = 2.0

#: Sınıf -> grafik rengi (sekme bu haritayı kullanır).
REGIME_CLASS_COLORS = {
    REGIME_IMPROVEMENT: "#16a34a",
    REGIME_DEGRADATION: "#dc2626",
    REGIME_ABNORMAL_SHIFT: "#9333ea",
    REGIME_NORMALIZATION: "#0284c7",
}


def classify_changepoint_regime(before_pct: Any, after_pct: Any,
                                reference_mode: str = "absolute") -> str:
    """Kırılma öncesi/sonrası rejim ortalamalarını fiziksel sınıfa çevirir (saf).

    Mutlak modda garanti eğrisine göre zaten yüksekte gezen türbinin daha da
    yukarı kayması "İyileşme" değil sensör/anemometre şüphesidir; yukarıdan
    aşağı inmesi de "Bozulma" değil normale dönüştür. Bağıl modda ±%6 tavanı
    uygulanmaz, işaret bazlı İyileşme/Bozulma ayrımı korunur.
    """
    try:
        b = round(float(before_pct), 2)
        a = round(float(after_pct), 2)
    except (TypeError, ValueError):
        return REGIME_FLAT
    if not (np.isfinite(b) and np.isfinite(a)):
        return REGIME_FLAT
    delta = a - b
    mode = str(reference_mode or "absolute").strip().lower()
    if mode not in ("absolute", "peer_relative"):
        mode = "absolute"
    if delta > 0:
        if mode == "peer_relative":
            return REGIME_IMPROVEMENT
        if b >= _NORMAL_BAND or a > _ABNORMAL_POSITIVE_CAP:
            return REGIME_ABNORMAL_SHIFT
        return REGIME_IMPROVEMENT
    if delta < 0:
        if mode == "peer_relative":
            return REGIME_DEGRADATION
        if b > _ABNORMAL_POSITIVE_CAP and a >= _NORMAL_BAND:
            return REGIME_NORMALIZATION
        return REGIME_DEGRADATION
    return REGIME_FLAT


def detect_regime_changepoints(
    daily_df: pd.DataFrame,
    min_segment_days: int = 25,
    min_delta_pct: float = 1.5,
    min_t_stat: float = 3.0,
    max_changepoints: int = 4,
    reference_mode: str = "absolute",
) -> Dict[str, Any]:
    """
    Günlük `(Date, Net_Dev_Pct, Prod_MWh)` DataFrame'i üzerinde Binary Segmentation ile
    istatistiksel olarak anlamlı rejim kırılmalarını tespit eder.
    `direction`, `classify_changepoint_regime` ile fiziksel sınıfa çevrilir.
    """
    if daily_df is None or daily_df.empty or len(daily_df) < (2 * int(min_segment_days)):
        empty_series = daily_df.copy() if daily_df is not None else pd.DataFrame()
        if not empty_series.empty:
            empty_series["Rolling_14d_Pct"] = empty_series["Net_Dev_Pct"].rolling(14, min_periods=3).mean()
            empty_series["Regime_Id"] = 1
            empty_series["Regime_Mean_Pct"] = float(empty_series["Net_Dev_Pct"].mean())
        return {"daily_df": empty_series, "changepoints": [], "regimes": []}

    df = daily_df.sort_values("Date").reset_index(drop=True).copy()
    vals = pd.to_numeric(df["Net_Dev_Pct"], errors="coerce").to_numpy(dtype=float)
    valid = np.isfinite(vals)
    df = df.loc[valid].reset_index(drop=True)
    vals = vals[valid]

    n = len(vals)
    min_seg = max(10, int(min_segment_days))
    if n < 2 * min_seg:
        df["Rolling_14d_Pct"] = df["Net_Dev_Pct"].rolling(14, min_periods=3).mean()
        df["Regime_Id"] = 1
        df["Regime_Mean_Pct"] = float(np.mean(vals)) if n else 0.0
        return {"daily_df": df, "changepoints": [], "regimes": []}

    split_indices: List[int] = []

    def _best_split_in_range(start_idx: int, end_idx: int) -> Optional[Dict[str, Any]]:
        seg = vals[start_idx:end_idx]
        m = len(seg)
        if m < 2 * min_seg:
            return None
        # Kümülatif toplamlarla O(M) hızlı SSE taraması
        csum = np.cumsum(seg)
        tot_sum = float(csum[-1])
        total_mean = tot_sum / m
        total_sse = float(np.sum((seg - total_mean) ** 2))

        best_gain = 0.0
        best_rel = None
        for k in range(min_seg, m - min_seg + 1):
            l_sum = float(csum[k - 1])
            r_sum = tot_sum - l_sum
            l_mean = l_sum / k
            r_mean = r_sum / (m - k)
            gain = k * ((l_mean - total_mean) ** 2) + (m - k) * ((r_mean - total_mean) ** 2)
            if gain > best_gain:
                best_gain = gain
                best_rel = k

        if best_rel is None or total_sse <= 1e-12:
            return None

        l_arr = seg[:best_rel]
        r_arr = seg[best_rel:]
        l_m = float(np.mean(l_arr))
        r_m = float(np.mean(r_arr))
        delta = r_m - l_m
        t_val = _welch_t_stat(l_arr, r_arr)
        if abs(delta) < float(min_delta_pct) or t_val < float(min_t_stat):
            return None

        return {
            "abs_idx": start_idx + best_rel,
            "gain": best_gain,
            "t_stat": t_val,
            "delta": delta,
        }

    # Greedy Binary Segmentation
    for _ in range(int(max_changepoints)):
        bounds = [0] + sorted(split_indices) + [n]
        best_candidate = None
        for b0, b1 in zip(bounds[:-1], bounds[1:]):
            cand = _best_split_in_range(b0, b1)
            if cand is not None:
                if best_candidate is None or cand["gain"] > best_candidate["gain"]:
                    best_candidate = cand
        if best_candidate is None:
            break
        split_indices.append(best_candidate["abs_idx"])

    split_indices = sorted(split_indices)
    bounds = [0] + split_indices + [n]

    regime_ids = np.ones(n, dtype=int)
    regime_means = np.zeros(n, dtype=float)
    regimes: List[Dict[str, Any]] = []
    dates_ts = pd.to_datetime(df["Date"])
    prod_arr = (
        pd.to_numeric(df["Prod_MWh"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        if "Prod_MWh" in df.columns
        else np.zeros(n)
    )

    for rid, (b0, b1) in enumerate(zip(bounds[:-1], bounds[1:]), start=1):
        seg = vals[b0:b1]
        m_val = float(np.mean(seg))
        regime_ids[b0:b1] = rid
        regime_means[b0:b1] = m_val
        d0 = pd.Timestamp(dates_ts.iloc[b0]).strftime("%d.%m.%Y")
        d1 = pd.Timestamp(dates_ts.iloc[b1 - 1]).strftime("%d.%m.%Y")
        regimes.append(
            {
                "Rejim": rid,
                "Başlangıç": d0,
                "Bitiş": d1,
                "Gün": int(b1 - b0),
                "Ort. Sapma (%)": round(m_val, 2),
                "Toplam Üretim (MWh)": round(float(np.sum(prod_arr[b0:b1])), 1),
            }
        )

    changepoints: List[Dict[str, Any]] = []
    for k_i, idx in enumerate(split_indices):
        b_prev = bounds[k_i]
        b_curr = idx
        b_next = bounds[k_i + 2]
        l_seg = vals[b_prev:b_curr]
        r_seg = vals[b_curr:b_next]
        l_m = float(np.mean(l_seg))
        r_m = float(np.mean(r_seg))
        delta = r_m - l_m
        t_val = _welch_t_stat(l_seg, r_seg)
        cp_dt = pd.Timestamp(dates_ts.iloc[idx])
        changepoints.append(
            {
                "date": cp_dt.date(),
                "date_str": cp_dt.strftime("%d.%m.%Y"),
                "direction": classify_changepoint_regime(
                    round(l_m, 2), round(r_m, 2), reference_mode),
                "before_pct": round(l_m, 2),
                "after_pct": round(r_m, 2),
                "delta_pct": round(delta, 2),
                "t_stat": round(t_val, 2),
                "days_before": int(len(l_seg)),
                "days_after": int(len(r_seg)),
            }
        )

    df["Rolling_14d_Pct"] = df["Net_Dev_Pct"].rolling(14, min_periods=3).mean()
    df["Regime_Id"] = regime_ids
    df["Regime_Mean_Pct"] = regime_means

    return {"daily_df": df, "changepoints": changepoints, "regimes": regimes}


def _load_clean_daily_from_scada(plant_id: str, min_daily_theo_mwh: float = 5.0) -> pd.DataFrame:
    """
    `scada.parquet` üzerindeki yalnızca `Is_Pure_Normal == True` satırlarını PyArrow filtreli
    olarak okuyup IEC teorik güç eğrisi ile kıyaslar. Duruş/kısıt/eksik gün karışımını engeller.
    """
    import pyarrow.parquet as pq
    from calculators.atmospheric import normalize_wind_speed_iec
    from config.data_paths import oku_scada
    from domain.operational_limits import resolve_reference_density
    from loaders.metadata_loader import (
        load_power_curve_master,
        load_turbine_metadata,
        resolve_turbine_meta,
    )

    scada_path = str(oku_scada(plant_id))
    if not os.path.exists(scada_path):
        return pd.DataFrame()

    avail = set(pq.read_schema(scada_path).names)
    req = {"PCTimeStamp", "Turbine", "ActivePower_kW", "WindSpeed_ms", "Is_Pure_Normal"}
    if not req.issubset(avail):
        return pd.DataFrame()

    read_cols = ["PCTimeStamp", "Turbine", "ActivePower_kW", "WindSpeed_ms"]
    has_temp = "AmbientTemp_C" in avail
    if has_temp:
        read_cols.append("AmbientTemp_C")

    # 60 günlük bloklar halinde oku: tek parça 4M+ satır 4 GB kutuda patlıyor.
    # Blok sınırları grup toplamayı bozmaz (günlük kısmi toplamlar toplanır).
    # Tek fark: tamamı-NaN sıcaklık dilimlerinde medyan blok-içidir (nadir).
    try:
        pf = pq.ParquetFile(str(scada_path))
        _tcols = pf.schema.names
        _tci = _tcols.index("PCTimeStamp") if "PCTimeStamp" in _tcols else None
        _bmin, _bmax = None, None
        if _tci is not None:
            for _rg in range(pf.num_row_groups):
                try:
                    _st = pf.metadata.row_group(_rg).column(_tci).statistics
                    if _st is None or not _st.has_min_max:
                        continue
                    _mn = pd.to_datetime(_st.min, errors="coerce")
                    _mx = pd.to_datetime(_st.max, errors="coerce")
                    if pd.isna(_mn) or pd.isna(_mx):
                        continue
                    if _bmin is None or _mn < _bmin:
                        _bmin = _mn
                    if _bmax is None or _mx > _bmax:
                        _bmax = _mx
                except Exception:
                    continue
    except Exception:
        _bmin, _bmax = None, None
    if _bmin is None or _bmax is None or pd.isna(_bmin) or pd.isna(_bmax):
        return pd.DataFrame()

    mapping_all, curves = load_power_curve_master()
    mapping = mapping_all.get(plant_id, {}) or {}
    plant_meta = load_turbine_metadata().get(plant_id, {}) or {}

    _acc = {}
    _blk = pd.Timestamp(_bmin).floor("D")
    _bend = pd.Timestamp(_bmax).ceil("D") + pd.Timedelta(days=1)
    while _blk < _bend:
        _be = min(_blk + pd.Timedelta(days=60), _bend)
        try:
            sc = pd.read_parquet(
                scada_path,
                columns=read_cols,
                filters=[
                    ("PCTimeStamp", ">=", _blk.to_pydatetime()),
                    ("PCTimeStamp", "<", _be.to_pydatetime()),
                    ("Is_Pure_Normal", "==", True),
                ],
                engine="pyarrow",
                use_threads=False,
            )
        except Exception:
            sc = pd.DataFrame()
        _blk = _be
        if sc is None or sc.empty:
            continue
        sc = sc[(sc["WindSpeed_ms"] >= 3.0) & (sc["WindSpeed_ms"] <= 25.0) & sc["ActivePower_kW"].notna()]
        if sc.empty:
            del sc
            continue
        sc["Exp_kW"] = np.nan
        for turb, idx in sc.groupby("Turbine", sort=False).groups.items():
            pc_name = mapping.get(turb)
            if not pc_name:
                t_digits = "".join(ch for ch in str(turb) if ch.isdigit())
                for k, v in mapping.items():
                    if t_digits and "".join(ch for ch in str(k) if ch.isdigit()) == t_digits:
                        pc_name = v
                        break
            if not pc_name or pc_name not in curves:
                continue
            d_p = curves[pc_name]
            cw = pd.to_numeric(d_p[d_p.columns[0]], errors="coerce").to_numpy(dtype=float)
            cp = pd.to_numeric(d_p[d_p.columns[1]], errors="coerce").to_numpy(dtype=float)
            ok = np.isfinite(cw) & np.isfinite(cp)
            cw, cp = cw[ok], cp[ok]
            if len(cw) == 0:
                continue
            ord_i = np.argsort(cw)
            cw, cp = cw[ord_i], cp[ord_i]
            ws_arr = pd.to_numeric(sc.loc[idx, "WindSpeed_ms"], errors="coerce").to_numpy(dtype=float)
            if has_temp:
                tv = pd.to_numeric(sc.loc[idx, "AmbientTemp_C"], errors="coerce")
                if tv.notna().any():
                    tm = resolve_turbine_meta(plant_meta, turb)
                    w_eval = normalize_wind_speed_iec(
                        ws_arr,
                        tv.fillna(tv.median()).to_numpy(dtype=float),
                        hub_altitude_m=float(tm.get("total_hub_altitude_m", 550.0)),
                        rho_ref=resolve_reference_density(tm),
                    )
                else:
                    w_eval = ws_arr
            else:
                w_eval = ws_arr
            sc.loc[idx, "Exp_kW"] = np.where(
                np.isfinite(w_eval), np.interp(w_eval, cw, cp, left=0.0, right=0.0), np.nan
            )
        sc = sc[sc["Exp_kW"].notna()]
        if sc.empty:
            del sc
            continue
        sc["Date"] = pd.to_datetime(sc["PCTimeStamp"]).dt.normalize()
        _g = sc.groupby(["Turbine", "Date"], as_index=False).agg(
            Act_kW=("ActivePower_kW", "sum"),
            Exp_kW=("Exp_kW", "sum"),
            Cnt=("ActivePower_kW", "count"),
        )
        for _t, _d, _a, _ex, _n in zip(_g["Turbine"], _g["Date"], _g["Act_kW"], _g["Exp_kW"], _g["Cnt"]):
            _k = (str(_t), pd.Timestamp(_d).date().isoformat())
            _prev = _acc.get(_k)
            if _prev is None:
                _acc[_k] = [float(_a), float(_ex), int(_n)]
            else:
                _prev[0] += float(_a)
                _prev[1] += float(_ex)
                _prev[2] += int(_n)
        del sc, _g
    if not _acc:
        return pd.DataFrame()
    daily = pd.DataFrame(
        [
            {"Turbine": k[0], "Date": pd.Timestamp(k[1]), "Act_kW": a, "Exp_kW": e, "N": n}
            for k, (a, e, n) in _acc.items()
        ]
    )
    daily["Prod_MWh"] = daily["Act_kW"] / 6000.0
    daily["Theo_MWh"] = daily["Exp_kW"] / 6000.0
    valid = (daily["N"] >= 12) & (daily["Theo_MWh"] >= float(min_daily_theo_mwh)) & (daily["Exp_kW"] > 0)
    daily = daily.loc[valid].copy()
    if daily.empty:
        return pd.DataFrame()

    daily["Net_Dev_Pct"] = np.clip(
        ((daily["Act_kW"] - daily["Exp_kW"]) / daily["Exp_kW"]) * 100.0,
        -40.0,
        40.0,
    )
    daily["PC_Model"] = daily["Turbine"].map(mapping).fillna("ALL")
    return daily[["Date", "Turbine", "PC_Model", "Prod_MWh", "Theo_MWh", "Net_Dev_Pct"]]


def _load_clean_daily_from_summary(plant_id: str, min_daily_theo_mwh: float = 5.0) -> pd.DataFrame:
    import pyarrow.parquet as pq
    from config.data_paths import oku_daily

    daily_path = str(oku_daily(plant_id))
    if not os.path.exists(daily_path):
        return pd.DataFrame()
    cols = [
        "Date",
        "Turbine",
        "Prod_Clip_MWh",
        "Prod_MWh",
        "Theo_MWh_IEC",
        "Theo_MWh",
        "Underperf_MWh_IEC",
        "Underperf_MWh",
        "Overperf_MWh_IEC",
        "Overperf_MWh",
    ]
    avail = set(pq.read_schema(daily_path).names)
    read_cols = [c for c in cols if c in avail]
    df = pd.read_parquet(daily_path, columns=read_cols)
    if df is None or df.empty:
        return pd.DataFrame()

    df = df.copy()
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df = df.dropna(subset=["Date", "Turbine"])
    theo_col = "Theo_MWh_IEC" if "Theo_MWh_IEC" in df.columns else "Theo_MWh"
    under_col = "Underperf_MWh_IEC" if "Underperf_MWh_IEC" in df.columns else "Underperf_MWh"
    over_col = "Overperf_MWh_IEC" if "Overperf_MWh_IEC" in df.columns else "Overperf_MWh"
    prod_col = "Prod_Clip_MWh" if "Prod_Clip_MWh" in df.columns else "Prod_MWh"

    theo = pd.to_numeric(df[theo_col], errors="coerce").fillna(0.0)
    over = pd.to_numeric(df[over_col], errors="coerce").fillna(0.0)
    under = pd.to_numeric(df[under_col], errors="coerce").fillna(0.0)
    prod = pd.to_numeric(df[prod_col], errors="coerce").fillna(0.0)

    df["Theo_MWh"] = theo
    df["Prod_MWh"] = prod
    valid = (theo >= float(min_daily_theo_mwh)) & (prod > 0.1)
    df = df.loc[valid].copy()
    if df.empty:
        return pd.DataFrame()
    df["Net_Dev_Pct"] = np.clip(((over.loc[valid] - under.loc[valid]) / theo.loc[valid]) * 100.0, -40.0, 40.0)
    # Sapma paydası: duruşlu toplam Theo değil, beklenen underperformans tabanı.
    _exp_col = "Underperf_Exp_MWh_IEC" if "Underperf_Exp_MWh_IEC" in df.columns else ("Underperf_Exp_MWh" if "Underperf_Exp_MWh" in df.columns else None)
    if _exp_col is not None:
        _exp = pd.to_numeric(df.loc[valid, _exp_col], errors="coerce").fillna(0.0)
        _use_exp = _exp > 0
        df.loc[valid, "Net_Dev_Pct"] = np.where(
            _use_exp,
            np.clip(((over.loc[valid] - under.loc[valid]) / _exp.where(_use_exp, 1.0)) * 100.0, -40.0, 40.0).to_numpy(),
            df.loc[valid, "Net_Dev_Pct"].to_numpy(),
        )
    df["PC_Model"] = "ALL"
    return df[["Date", "Turbine", "PC_Model", "Prod_MWh", "Theo_MWh", "Net_Dev_Pct"]]


@safe_cache_data(ttl=1800, max_entries=16, show_spinner=False)
def _load_daily_clean_perf_cached(plant_id: str, source_mtime: float, min_daily_theo_mwh: float = 5.0) -> pd.DataFrame:
    del source_mtime
    df = _load_clean_daily_from_scada(plant_id, min_daily_theo_mwh=min_daily_theo_mwh)
    if df.empty:
        df = _load_clean_daily_from_summary(plant_id, min_daily_theo_mwh=min_daily_theo_mwh)
    return df


@safe_cache_data(ttl=1800, max_entries=16, show_spinner=False)
def _scan_plant_changepoints_cached(
    plant_id: str,
    source_mtime: float,
    min_segment_days: int = 25,
    min_delta_pct: float = 1.5,
    baseline_mode: str = "absolute",
) -> Dict[str, Any]:
    df_all = _load_daily_clean_perf_cached(plant_id, source_mtime=source_mtime)
    if df_all.empty:
        return {"by_turbine": {}, "summary_rows": []}

    work = df_all.copy()
    if baseline_mode == "peer_relative":
        pc_cnt = work.groupby(["PC_Model", "Date"])["Net_Dev_Pct"].transform("count")
        pc_med = work.groupby(["PC_Model", "Date"])["Net_Dev_Pct"].transform("median")
        plant_med = work.groupby("Date")["Net_Dev_Pct"].transform("median")
        peer_base = np.where(pc_cnt >= 3, pc_med, plant_med)
        work["Net_Dev_Pct"] = np.clip(work["Net_Dev_Pct"] - peer_base, -40.0, 40.0)

    by_turbine: Dict[str, Any] = {}
    summary_rows: List[Dict[str, Any]] = []
    for turb, grp in work.groupby("Turbine", sort=True):
        res = detect_regime_changepoints(
            grp,
            min_segment_days=min_segment_days,
            min_delta_pct=min_delta_pct,
            reference_mode=baseline_mode,
        )
        by_turbine[str(turb)] = res
        for cp in res["changepoints"]:
            summary_rows.append(
                {
                    "Türbin": str(turb),
                    "Tarih": cp["date_str"],
                    "_sort_date": cp["date"],
                    "Yön": cp["direction"],
                    "Öncesi (%)": cp["before_pct"],
                    "Sonrası (%)": cp["after_pct"],
                    "Değişim (Puan)": cp["delta_pct"],
                    "Güven (t)": cp["t_stat"],
                }
            )
    summary_rows.sort(key=lambda r: abs(r["Değişim (Puan)"]), reverse=True)
    return {"by_turbine": by_turbine, "summary_rows": summary_rows}


def analyze_plant_changepoints(
    plant_id: str,
    min_segment_days: int = 25,
    min_delta_pct: float = 1.5,
    baseline_mode: str = "absolute",
) -> Dict[str, Any]:
    """Santraldeki tüm türbinler için önbellekli kırılma noktası analizini döndürür."""
    from config.data_paths import oku_daily, oku_scada

    p_scada = str(oku_scada(plant_id))
    p_daily = str(oku_daily(plant_id))
    mt_scada = os.path.getmtime(p_scada) if os.path.exists(p_scada) else 0.0
    mt_daily = os.path.getmtime(p_daily) if os.path.exists(p_daily) else 0.0
    return _scan_plant_changepoints_cached(
        plant_id=plant_id,
        source_mtime=max(mt_scada, mt_daily),
        min_segment_days=int(min_segment_days),
        min_delta_pct=float(min_delta_pct),
        baseline_mode=str(baseline_mode),
    )


# ---------------------------------------------------------------------------
# Eşzamanlı Çoklu-Türbin Kırılma / OEM Yazılım Müdahalesi Şüphesi Motoru
# ---------------------------------------------------------------------------

_SOFTWARE_SERVICE_EVENT_RE = re.compile(
    r"(?:software|firmware|fw\b|param(?:eter)?|update|version|patch|service|maint(?:enance)?|"
    r"bak[ıi]m|yaz[ıi]l[ıi]m|noise|sound|curtail|derat|power\s*limit|active\s*power\s*limit|"
    r"setpoint|mode\b|pitch|yaw|calibrat|kalibr|pause|remote|scada|reset|reboot|boot|"
    r"grid\s*code|load\s*mitig|shadow|bat\b|sector\s*manag|controller|plc\b)",
    re.IGNORECASE,
)

_HIGH_SIGNAL_SOFTWARE_RE = re.compile(
    r"(?:software|firmware|fw\b|param(?:eter)?|update|version|patch|yaz[ıi]l[ıi]m|"
    r"noise|sound|curtail|derat|power\s*limit|setpoint|mode\b|grid\s*code|"
    r"sector\s*manag|load\s*mitig|calibrat|kalibr)",
    re.IGNORECASE,
)

_SERVICE_CATEGORIES = frozenset({
    "scheduled maintenance",
    "unscheduled maintenance",
    "manufacturer",
    "owner",
})


def _to_date_obj(val: Any) -> Optional[datetime.date]:
    if isinstance(val, datetime.datetime):
        return val.date()
    if isinstance(val, datetime.date):
        return val
    try:
        ts = pd.to_datetime(val, dayfirst=True, errors="coerce")
        if pd.notna(ts):
            return ts.date()
    except Exception:
        pass
    return None


def detect_synchronized_changepoint_clusters(
    summary_rows: List[Dict[str, Any]],
    *,
    window_days: int = 2,
    min_turbines: int = 2,
    plant_meta: Optional[Dict[str, Any]] = None,
    source_mode: str = "active",
) -> Dict[str, Any]:
    """
    Aynı yönde (bozulma veya iyileşme) ve en fazla `window_days` toplam açıklık içinde
    `min_turbines` veya daha fazla farklı türbinde gerçekleşen eşzamanlı kırılmaları kümeler.

    Tek-bağlantılı (single-linkage) zincirleme hatasını önlemek için açgözlü yoğun pencere
    (complete-linkage max-span <= window_days) yöntemi kullanır.
    """
    win = max(0, int(window_days))
    min_t = max(2, int(min_turbines))
    meta = plant_meta if isinstance(plant_meta, dict) else {}

    # Model/OEM bazlı toplam türbin sayıları (etkilenen filo oranı için)
    total_by_oem: Dict[str, int] = {}
    total_by_model: Dict[str, int] = {}
    for t_key, info in meta.items():
        if not isinstance(info, dict):
            continue
        oem_v = str(info.get("manufacturer") or info.get("oem") or "").strip()
        mdl_v = str(info.get("model") or "").strip()
        if oem_v:
            total_by_oem[oem_v] = total_by_oem.get(oem_v, 0) + 1
        if oem_v or mdl_v:
            mk = f"{oem_v} {mdl_v}".strip()
            total_by_model[mk] = total_by_model.get(mk, 0) + 1

    # Girdi satırlarını normalize et ve yöne göre ayır
    pools: Dict[str, List[Dict[str, Any]]] = {"degradation": [], "improvement": []}
    for idx, row in enumerate(summary_rows or []):
        turb = str(row.get("Türbin") or row.get("turbine") or "").strip()
        dt = _to_date_obj(row.get("_sort_date") or row.get("date") or row.get("Tarih"))
        try:
            delta = float(row.get("Değişim (Puan)", row.get("delta_pct", 0.0)))
        except (TypeError, ValueError):
            continue
        if not turb or dt is None or not np.isfinite(delta) or delta == 0.0:
            continue

        t_info = meta.get(turb, {}) if isinstance(meta.get(turb), dict) else {}
        oem_name = str(t_info.get("manufacturer") or t_info.get("oem") or "").strip()
        mdl_name = str(t_info.get("model") or "").strip()

        item = {
            "_row_id": idx,
            "Türbin": turb,
            "Tarih": dt.strftime("%d.%m.%Y"),
            "_sort_date": dt,
            "Öncesi (%)": round(float(row.get("Öncesi (%)", row.get("before_pct", 0.0))), 2),
            "Sonrası (%)": round(float(row.get("Sonrası (%)", row.get("after_pct", 0.0))), 2),
            "Değişim (Puan)": round(delta, 2),
            "Güven (t)": round(float(row.get("Güven (t)", row.get("t_stat", 0.0))), 2),
            "OEM": oem_name or "—",
            "Model": mdl_name or "—",
        }
        kind = "degradation" if delta < 0 else "improvement"
        pools[kind].append(item)

    degradation_clusters: List[Dict[str, Any]] = []
    improvement_clusters: List[Dict[str, Any]] = []
    turbine_date_map: Dict[Tuple[str, datetime.date], Dict[str, Any]] = {}

    for kind in ("degradation", "improvement"):
        pool = sorted(pools[kind], key=lambda x: (x["_sort_date"], x["Türbin"]))
        used_ids = set()
        clusters_out: List[Dict[str, Any]] = []

        while True:
            rem = [x for x in pool if x["_row_id"] not in used_ids]
            if len(rem) < min_t:
                break

            unique_dates = sorted({x["_sort_date"] for x in rem})
            best_pick: Optional[List[Dict[str, Any]]] = None
            best_score: Optional[Tuple[int, float, int]] = None

            for d0 in unique_dates:
                d_end = d0 + datetime.timedelta(days=win)
                in_win = [x for x in rem if d0 <= x["_sort_date"] <= d_end]
                if len(in_win) < min_t:
                    continue
                # Her türbinden penceredeki en güçlü kırılmayı al (aynı türbin iki kez sayılmasın)
                per_turb: Dict[str, Dict[str, Any]] = {}
                for ev in in_win:
                    t = ev["Türbin"]
                    if t not in per_turb or abs(ev["Değişim (Puan)"]) > abs(per_turb[t]["Değişim (Puan)"]):
                        per_turb[t] = ev
                if len(per_turb) < min_t:
                    continue
                chosen = sorted(per_turb.values(), key=lambda x: (x["_sort_date"], x["Türbin"]))
                span = (chosen[-1]["_sort_date"] - chosen[0]["_sort_date"]).days
                tot_abs = sum(abs(x["Değişim (Puan)"]) for x in chosen)
                score = (len(chosen), round(tot_abs, 4), -span)
                if best_score is None or score > best_score:
                    best_score = score
                    best_pick = chosen

            if best_pick is None:
                break

            for ev in best_pick:
                used_ids.add(ev["_row_id"])

            start_dt = best_pick[0]["_sort_date"]
            end_dt = best_pick[-1]["_sort_date"]
            span_days = int((end_dt - start_dt).days)
            date_range_str = (
                start_dt.strftime("%d.%m.%Y")
                if start_dt == end_dt
                else f"{start_dt.strftime('%d.%m.%Y')} – {end_dt.strftime('%d.%m.%Y')}"
            )
            turbs_sorted = sorted(ev["Türbin"] for ev in best_pick)
            deltas = np.array([ev["Değişim (Puan)"] for ev in best_pick], dtype=float)
            mean_d = float(np.mean(deltas))
            med_d = float(np.median(deltas))
            std_d = float(np.std(deltas, ddof=0))

            oems_present = sorted({ev["OEM"] for ev in best_pick if ev["OEM"] != "—"})
            models_present = sorted({
                f"{ev['OEM']} {ev['Model']}".strip()
                for ev in best_pick
                if ev["OEM"] != "—" or ev["Model"] != "—"
            })
            same_oem = len(oems_present) == 1
            same_model = len(models_present) == 1

            share_pct: Optional[float] = None
            if same_model and models_present[0] in total_by_model and total_by_model[models_present[0]] > 0:
                share_pct = round((len(best_pick) / total_by_model[models_present[0]]) * 100.0, 1)
                oem_summary = f"Tamamı {models_present[0]} ({len(best_pick)}/{total_by_model[models_present[0]]} türbin)"
            elif same_oem and oems_present[0] in total_by_oem and total_by_oem[oems_present[0]] > 0:
                share_pct = round((len(best_pick) / total_by_oem[oems_present[0]]) * 100.0, 1)
                oem_summary = f"Tamamı {oems_present[0]} ({len(best_pick)}/{total_by_oem[oems_present[0]]} türbin)"
            elif oems_present:
                oem_summary = f"Karma OEM: {', '.join(oems_present)}"
            else:
                oem_summary = "OEM meta bilgisi yok"

            if kind == "degradation":
                is_high = (same_oem or not oems_present) and (
                    len(best_pick) >= 3 or (share_pct is not None and share_pct >= 25.0)
                )
                suspicion_level = "high" if is_high else "medium"
                suspicion_label = (
                    "🔴 Yüksek OEM Yazılım / Parametre Şüphesi"
                    if is_high
                    else "🟠 Orta Düzey Eşzamanlı Bozulma Uyarısı"
                )
            else:
                suspicion_level = "info"
                suspicion_label = "🟢 Eşzamanlı Filo İyileşmesi / Güncellemesi"

            c_id = f"{'deg' if kind == 'degradation' else 'imp'}_{len(clusters_out) + 1}_{source_mode}"
            cluster_obj = {
                "cluster_id": c_id,
                "kind": kind,
                "direction_label": "📉 Toplu Bozulma" if kind == "degradation" else "📈 Toplu İyileşme",
                "start_date": start_dt,
                "end_date": end_dt,
                "date_range_str": date_range_str,
                "span_days": span_days,
                "turbines": turbs_sorted,
                "turbine_count": len(turbs_sorted),
                "mean_delta_pct": round(mean_d, 2),
                "median_delta_pct": round(med_d, 2),
                "min_delta_pct": round(float(np.min(deltas)), 2),
                "max_delta_pct": round(float(np.max(deltas)), 2),
                "delta_std_pct": round(std_d, 2),
                "same_oem": same_oem,
                "same_model": same_model,
                "affected_model_share_pct": share_pct,
                "oem_summary": oem_summary,
                "suspicion_level": suspicion_level,
                "suspicion_label": suspicion_label,
                "source_mode": source_mode,
                "events": [
                    {k: v for k, v in ev.items() if k != "_row_id"}
                    for ev in best_pick
                ],
                "event_evidence": None,
            }
            clusters_out.append(cluster_obj)

        # En yeni ve en çok türbin etkileyen kümeler üstte
        clusters_out.sort(key=lambda c: (c["start_date"], c["turbine_count"]), reverse=True)
        for c_obj in clusters_out:
            for ev in c_obj["events"]:
                key = (ev["Türbin"], ev["_sort_date"])
                if key not in turbine_date_map:
                    turbine_date_map[key] = {
                        "cluster_id": c_obj["cluster_id"],
                        "kind": c_obj["kind"],
                        "turbine_count": c_obj["turbine_count"],
                        "date_range_str": c_obj["date_range_str"],
                        "suspicion_level": c_obj["suspicion_level"],
                        "source_mode": c_obj["source_mode"],
                    }

        if kind == "degradation":
            degradation_clusters = clusters_out
        else:
            improvement_clusters = clusters_out

    return {
        "degradation_clusters": degradation_clusters,
        "improvement_clusters": improvement_clusters,
        "turbine_date_map": turbine_date_map,
        "window_days": win,
        "min_turbines": min_t,
    }


@safe_cache_data(ttl=1800, max_entries=32, show_spinner=False)
def _find_event_log_evidence_cached(
    plant_id: str,
    event_path: str,
    event_mtime: float,
    cluster_specs: Tuple[Tuple[str, datetime.date, datetime.date, Tuple[str, ...]], ...],
    pad_days: int = 2,
) -> Dict[str, Dict[str, Any]]:
    """
    Tespit edilen toplu kırılma kümelerinin ±`pad_days` gün penceresinde `event.parquet`
    içindeki yazılım/parametre/servis/kısıt/bakım kayıtlarını hızlı ve düşük RAM ile tarar.
    """
    del plant_id
    if not cluster_specs or event_mtime <= 0 or not event_path or not os.path.exists(event_path):
        return {}

    import pyarrow.parquet as pq
    from loaders.event_processor import normalize_turbine_code

    try:
        avail = set(pq.read_schema(event_path).names)
    except Exception:
        return {}

    t_from_col = next((c for c in ("Time from", "Start Date", "Timestamp") if c in avail), None)
    t_to_col = next((c for c in ("Time to", "End Date") if c in avail), None)
    if "Turbine" not in avail or t_from_col is None:
        return {}

    wanted_cols = ["Turbine", t_from_col]
    for opt in (t_to_col, "Category", "Event", "Event text", "Comment"):
        if opt and opt in avail and opt not in wanted_cols:
            wanted_cols.append(opt)

    try:
        ev_df = pd.read_parquet(event_path, columns=wanted_cols)
    except Exception:
        return {}

    if ev_df is None or ev_df.empty:
        return {}

    uniq_t = {v: normalize_turbine_code(v) for v in ev_df["Turbine"].dropna().unique()}
    ev_df["_nt"] = ev_df["Turbine"].map(uniq_t).fillna("")
    ev_df["_tf"] = pd.to_datetime(ev_df[t_from_col], errors="coerce")
    if t_to_col and t_to_col in ev_df.columns:
        ev_df["_tt"] = pd.to_datetime(ev_df[t_to_col], errors="coerce").combine_first(ev_df["_tf"])
    else:
        ev_df["_tt"] = ev_df["_tf"]
    ev_df = ev_df.dropna(subset=["_tf"])
    if ev_df.empty:
        return {}

    txt_col = ev_df["Event text"].fillna("").astype(str) if "Event text" in ev_df.columns else pd.Series("", index=ev_df.index)
    cmt_col = ev_df["Comment"].fillna("").astype(str) if "Comment" in ev_df.columns else pd.Series("", index=ev_df.index)
    cat_col = ev_df["Category"].fillna("").astype(str) if "Category" in ev_df.columns else pd.Series("", index=ev_df.index)
    ev_df["_text_blob"] = (txt_col + " " + cmt_col).str.strip()
    ev_df["_cat_low"] = cat_col.str.strip().str.lower()
    ev_df["_kw_match"] = ev_df["_text_blob"].str.contains(_SOFTWARE_SERVICE_EVENT_RE, na=False)
    ev_df["_high_kw"] = ev_df["_text_blob"].str.contains(_HIGH_SIGNAL_SOFTWARE_RE, na=False)
    ev_df["_svc_cat"] = ev_df["_cat_low"].isin(_SERVICE_CATEGORIES)
    ev_df["_disp_text"] = txt_col.str.strip().where(txt_col.str.strip() != "", cmt_col.str.strip())
    ev_df["_disp_cat"] = cat_col.str.strip()

    out: Dict[str, Dict[str, Any]] = {}
    pad = datetime.timedelta(days=max(1, int(pad_days)))

    for c_id, start_dt, end_dt, turbs in cluster_specs:
        turb_set = set(turbs)
        win_start = pd.Timestamp(start_dt - pad)
        win_end = pd.Timestamp(end_dt + pad) + pd.Timedelta(hours=23, minutes=59, seconds=59)

        sub = ev_df[
            ev_df["_nt"].isin(turb_set)
            & (ev_df["_tf"] <= win_end)
            & (ev_df["_tt"] >= win_start)
        ]
        if sub.empty:
            out[c_id] = {
                "matched_turbines": [],
                "total_events_in_window": 0,
                "matched_events_count": 0,
                "has_software_keyword": False,
                "top_events": [],
                "summary_text": f"±{pad_days} gün içinde etkilenen türbinlerde Event Log kaydı bulunmadı.",
            }
            continue

        # Yazılım/servis/parametre anahtar kelimesi VEYA bakım/üretici kategorisinde kayıtlar
        rel = sub[sub["_kw_match"] | sub["_svc_cat"]]
        if rel.empty:
            out[c_id] = {
                "matched_turbines": [],
                "total_events_in_window": int(len(sub)),
                "matched_events_count": 0,
                "has_software_keyword": False,
                "top_events": [],
                "summary_text": f"±{pad_days} günde {len(sub)} genel olay var ancak yazılım/servis/parametre eşleşmesi görülmedi.",
            }
            continue

        matched_turbs = sorted(rel["_nt"].unique().tolist())
        has_sw_kw = bool(rel["_high_kw"].any())

        # Aynı olay metni kaç farklı küme türbininde tekrarlanmış? (Farklı kategoride etiketlense bile tek olay say)
        grp = (
            rel.groupby(["_disp_text"], sort=False)
            .agg(
                categories=("_disp_cat", lambda s: sorted({str(x).strip() for x in s if str(x).strip()})),
                turbines=("_nt", lambda s: sorted(set(s))),
                count=("_nt", "size"),
                first_dt=("_tf", "min"),
                last_dt=("_tf", "max"),
                high_kw=("_high_kw", "any"),
            )
            .reset_index()
        )
        grp["n_turbs"] = grp["turbines"].apply(len)
        grp = grp.sort_values(["high_kw", "n_turbs", "count"], ascending=[False, False, False])

        top_events: List[Dict[str, Any]] = []
        for _, r in grp.head(6).iterrows():
            d_txt = str(r["_disp_text"] or "").strip() or "(Açıklamasız olay)"
            cats = list(r["categories"])
            d_cat = ", ".join(cats) if cats else "—"
            t_list = list(r["turbines"])
            t_range = (
                pd.Timestamp(r["first_dt"]).strftime("%d.%m.%Y")
                if pd.Timestamp(r["first_dt"]).date() == pd.Timestamp(r["last_dt"]).date()
                else f"{pd.Timestamp(r['first_dt']).strftime('%d.%m')}–{pd.Timestamp(r['last_dt']).strftime('%d.%m.%Y')}"
            )
            top_events.append(
                {
                    "Olay / Mesaj": d_txt[:90],
                    "Kategori": d_cat,
                    "Etkilenen Türbinler": ", ".join(t_list),
                    "Türbin Adedi": int(r["n_turbs"]),
                    "Kayıt Sayısı": int(r["count"]),
                    "Tarih": t_range,
                    "_high_kw": bool(r["high_kw"]),
                }
            )

        sample_names = [e["Olay / Mesaj"] for e in top_events[:2]]
        sample_str = "; ".join(f"'{s}'" for s in sample_names) if sample_names else ""
        kw_prefix = "Yazılım/parametre/kısıt sinyalli" if has_sw_kw else "Servis/bakım kaynaklı"
        summary_text = (
            f"±{pad_days} günde {len(matched_turbs)}/{len(turbs)} türbinde {kw_prefix.lower()} "
            f"{len(rel)} eşleşen kayıt bulundu"
            + (f" (örn. {sample_str})." if sample_str else ".")
        )
        out[c_id] = {
            "matched_turbines": matched_turbs,
            "total_events_in_window": int(len(sub)),
            "matched_events_count": int(len(rel)),
            "has_software_keyword": has_sw_kw,
            "top_events": top_events,
            "summary_text": summary_text,
        }
    return out


def analyze_plant_synchronized_clusters(
    plant_id: str,
    *,
    min_segment_days: int = 25,
    min_delta_pct: float = 1.5,
    baseline_mode: str = "absolute",
    window_days: int = 2,
    min_turbines: int = 2,
    include_event_evidence: bool = True,
    event_pad_days: int = 2,
    res_active: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Santraldeki eşzamanlı çoklu-türbin kırılmalarını tespit eder:
      1. Seçili `baseline_mode` üzerinden kümeleri çıkarır.
      2. `baseline_mode == 'peer_relative'` ise, tüm filonun birlikte kayması sonucu
         medyan farkında gizlenen toplu OEM müdahalelerini yakalamak için `absolute`
         modu da çapraz tarar ve yalnızca orada görünen toplu kümeleri işaretler.
      3. `include_event_evidence=True` ise `event.parquet` üzerinden ±`event_pad_days`
         gün penceresindeki yazılım/servis/parametre kayıtlarını ekler.
    """
    from config.data_paths import oku_event
    from loaders.metadata_loader import load_turbine_metadata

    plant_meta = load_turbine_metadata().get(plant_id, {}) or {}
    active_scan = (
        res_active
        if res_active is not None
        else analyze_plant_changepoints(
            plant_id=plant_id,
            min_segment_days=int(min_segment_days),
            min_delta_pct=float(min_delta_pct),
            baseline_mode=str(baseline_mode),
        )
    )

    base_res = detect_synchronized_changepoint_clusters(
        active_scan.get("summary_rows", []),
        window_days=int(window_days),
        min_turbines=int(min_turbines),
        plant_meta=plant_meta,
        source_mode=str(baseline_mode),
    )

    deg_clusters = list(base_res["degradation_clusters"])
    imp_clusters = list(base_res["improvement_clusters"])
    turb_date_map = dict(base_res["turbine_date_map"])
    hidden_fleet_guard_count = 0

    # Kör nokta koruması: peer_relative modda tüm filo birlikte düştüyse mutlak modda yakala
    if str(baseline_mode) == "peer_relative":
        abs_scan = analyze_plant_changepoints(
            plant_id=plant_id,
            min_segment_days=int(min_segment_days),
            min_delta_pct=float(min_delta_pct),
            baseline_mode="absolute",
        )
        abs_res = detect_synchronized_changepoint_clusters(
            abs_scan.get("summary_rows", []),
            window_days=int(window_days),
            min_turbines=int(min_turbines),
            plant_meta=plant_meta,
            source_mode="absolute_guard",
        )

        def _overlaps_existing(cand: Dict[str, Any], existing_list: List[Dict[str, Any]]) -> bool:
            c_turbs = set(cand["turbines"])
            for ex in existing_list:
                day_gap = max(
                    0,
                    (cand["start_date"] - ex["end_date"]).days,
                    (ex["start_date"] - cand["end_date"]).days,
                )
                if day_gap <= max(2, int(window_days)) and (c_turbs & set(ex["turbines"])):
                    return True
            return False

        for cand in abs_res["degradation_clusters"]:
            if not _overlaps_existing(cand, deg_clusters):
                deg_clusters.append(cand)
                hidden_fleet_guard_count += 1
        for cand in abs_res["improvement_clusters"]:
            if not _overlaps_existing(cand, imp_clusters):
                imp_clusters.append(cand)

        deg_clusters.sort(key=lambda c: (c["start_date"], c["turbine_count"]), reverse=True)
        imp_clusters.sort(key=lambda c: (c["start_date"], c["turbine_count"]), reverse=True)

    # Event Log ±2 gün çapraz doğrulaması
    all_clusters = deg_clusters + imp_clusters
    if include_event_evidence and all_clusters:
        ev_path = str(oku_event(plant_id))
        ev_mtime = os.path.getmtime(ev_path) if os.path.exists(ev_path) else 0.0
        specs = tuple(
            (c["cluster_id"], c["start_date"], c["end_date"], tuple(c["turbines"]))
            for c in all_clusters
        )
        ev_map = _find_event_log_evidence_cached(
            plant_id=plant_id,
            event_path=ev_path,
            event_mtime=float(ev_mtime),
            cluster_specs=specs,
            pad_days=int(event_pad_days),
        )
        for c in all_clusters:
            c["event_evidence"] = ev_map.get(c["cluster_id"])

    return {
        "degradation_clusters": deg_clusters,
        "improvement_clusters": imp_clusters,
        "turbine_date_map": turb_date_map,
        "hidden_fleet_guard_count": hidden_fleet_guard_count,
        "window_days": int(window_days),
        "min_turbines": int(min_turbines),
    }
