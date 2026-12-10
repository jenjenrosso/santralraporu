"""Saf vektörel USD finansal kayıp hesaplayıcı (UI bağımlılığı yok).

Sıfır sabunlama kuralı: eksik PTF'de 0 uydurulmaz, NaN/None bırakılır.
"""
from __future__ import annotations

import html
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd


def _as_hour_floor(s: pd.Series) -> pd.Series:
    t = pd.to_datetime(s, errors="coerce")
    try:
        t = t.dt.tz_localize(None)
    except Exception:
        pass
    return t.dt.floor("h")


def _as_hour_ceil(s: pd.Series) -> pd.Series:
    t = pd.to_datetime(s, errors="coerce")
    try:
        t = t.dt.tz_localize(None)
    except Exception:
        pass
    return t.dt.ceil("h")


def compute_event_ptf_loss_usd(
    df_events: pd.DataFrame,
    df_ptf: pd.DataFrame,
    loss_mwh_col: str,
    start_col: str = "Time from",
    end_col: str = "Time to",
) -> pd.DataFrame:
    """Olay bazında saat-ağırlıklı PTF karşılığı (O(N log M) prefix-sum)."""
    out = df_events.copy() if df_events is not None else pd.DataFrame()
    out["PTF_USD_Per_MWh"] = np.nan
    out["PTF_Loss_USD"] = np.nan
    out["PTF_Coverage_Pct"] = 0.0
    if out.empty:
        return out
    if df_ptf is None or df_ptf.empty or "price_usd" not in getattr(df_ptf, "columns", []):
        return out
    if loss_mwh_col not in out.columns or start_col not in out.columns or end_col not in out.columns:
        return out

    ptf = df_ptf.copy()
    ptf["ts"] = pd.to_datetime(ptf["ts"], errors="coerce")
    try:
        ptf["ts"] = ptf["ts"].dt.tz_localize(None)
    except Exception:
        pass
    ptf = ptf.dropna(subset=["ts"]).sort_values("ts").drop_duplicates(subset=["ts"], keep="last")
    if ptf.empty:
        return out
    ptf["price_usd"] = pd.to_numeric(ptf["price_usd"], errors="coerce")
    ts_arr = ptf["ts"].to_numpy(dtype="datetime64[ns]")
    px_arr = ptf["price_usd"].to_numpy(dtype=float)
    valid = ~np.isnan(px_arr)
    csum = np.concatenate([[0.0], np.cumsum(np.where(valid, px_arr, 0.0))])
    ccnt = np.concatenate([[0], np.cumsum(valid.astype(np.int64))])

    starts = _as_hour_floor(out[start_col])
    ends = _as_hour_ceil(out[end_col])
    loss = pd.to_numeric(out[loss_mwh_col], errors="coerce").to_numpy(dtype=float)

    avgs = np.full(len(out), np.nan)
    covs = np.zeros(len(out))
    for i in range(len(out)):
        s = starts.iloc[i]
        e = ends.iloc[i]
        if pd.isna(s) or pd.isna(e):
            continue
        s64 = np.datetime64(s.tz_localize(None) if hasattr(s, "tz_localize") and getattr(s, "tzinfo", None) else s)
        e64 = np.datetime64(e.tz_localize(None) if hasattr(e, "tz_localize") and getattr(e, "tzinfo", None) else e)
        if e64 <= s64:
            continue
        total_hours = int((e64 - s64) / np.timedelta64(1, "h"))
        if total_hours <= 0:
            continue
        l = int(np.searchsorted(ts_arr, s64, side="left"))
        r = int(np.searchsorted(ts_arr, e64, side="left"))
        cnt = int(ccnt[r] - ccnt[l]) if 0 <= l <= r <= len(ts_arr) else 0
        covs[i] = (cnt / total_hours * 100.0) if total_hours > 0 else 0.0
        if cnt > 0:
            avgs[i] = (csum[r] - csum[l]) / cnt
    out["PTF_USD_Per_MWh"] = avgs
    out["PTF_Coverage_Pct"] = covs
    with np.errstate(all="ignore"):
        out["PTF_Loss_USD"] = loss * avgs
    return out


def compute_daily_mwh_ptf_usd(
    df_daily: pd.DataFrame,
    df_ptf: pd.DataFrame,
    mwh_col: str,
    date_col: str = "Date",
) -> Dict[str, Any]:
    """Günlük MWh × günlük PTF ortalaması (gün-ağırlıklı, MWh-ağırlıklı toplam)."""
    method = "Günlük EPİAŞ PTF (USD)"
    if df_daily is None or df_daily.empty or mwh_col not in getattr(df_daily, "columns", []):
        return {"usd": None, "avg_ptf_usd": None, "coverage_pct": 0.0, "mwh_total": 0.0, "method": method}
    d = df_daily.copy()
    d["_mwh"] = pd.to_numeric(d[mwh_col], errors="coerce").fillna(0.0)
    try:
        d["_day"] = pd.to_datetime(d[date_col], errors="coerce").dt.date
    except Exception:
        return {"usd": None, "avg_ptf_usd": None, "coverage_pct": 0.0, "mwh_total": float(d["_mwh"].sum()), "method": method}
    mwh_total = float(d["_mwh"].sum())
    if df_ptf is None or df_ptf.empty or "price_usd" not in getattr(df_ptf, "columns", []):
        return {"usd": None, "avg_ptf_usd": None, "coverage_pct": 0.0, "mwh_total": mwh_total, "method": method}
    p = df_ptf.copy()
    p["ts"] = pd.to_datetime(p["ts"], errors="coerce")
    try:
        p["ts"] = p["ts"].dt.tz_localize(None)
    except Exception:
        pass
    p = p.dropna(subset=["ts"])
    if p.empty:
        return {"usd": None, "avg_ptf_usd": None, "coverage_pct": 0.0, "mwh_total": mwh_total, "method": method}
    p["price_usd"] = pd.to_numeric(p["price_usd"], errors="coerce")
    day_avg = p.groupby(p["ts"].dt.date)["price_usd"].mean().dropna()
    if day_avg.empty:
        return {"usd": None, "avg_ptf_usd": None, "coverage_pct": 0.0, "mwh_total": mwh_total, "method": method}
    d["_ptf"] = d["_day"].map(day_avg)
    # 0.0 MWh dürüstlüğü: PTF kapsamı varken usd=0.0 + ort + kapsam>0 (asla "henüz yüklenmedi" deme).
    if mwh_total <= 0:
        _days = d["_day"].dropna().unique().tolist()
        _n_valid_days = int(sum(1 for _dd in _days if _dd in day_avg.index)) if _days else 0
        _cov = (float(_n_valid_days) / float(len(_days)) * 100.0) if _days else 0.0
        if _n_valid_days <= 0:
            return {"usd": None, "avg_ptf_usd": None, "coverage_pct": 0.0, "mwh_total": mwh_total, "method": method}
        _avg_all = float(day_avg.mean())
        return {"usd": 0.0, "avg_ptf_usd": _avg_all, "coverage_pct": float(_cov), "mwh_total": mwh_total, "method": method}
    valid_mwh = float(d.loc[d["_ptf"].notna(), "_mwh"].sum())
    coverage = (valid_mwh / mwh_total * 100.0) if mwh_total > 0 else 0.0
    if valid_mwh <= 0:
        return {"usd": None, "avg_ptf_usd": None, "coverage_pct": 0.0, "mwh_total": mwh_total, "method": method}
    usd = float((d["_mwh"] * d["_ptf"]).sum(skipna=True))
    avg_ptf = float((d.loc[d["_ptf"].notna(), "_mwh"] * d.loc[d["_ptf"].notna(), "_ptf"]).sum() / valid_mwh) if valid_mwh > 0 else None
    return {"usd": usd, "avg_ptf_usd": avg_ptf, "coverage_pct": float(coverage), "mwh_total": mwh_total, "method": method}


def compute_period_ptf_usd(
    mwh_val: float,
    df_ptf: pd.DataFrame,
    start_date: Any,
    end_date: Any,
) -> Dict[str, Any]:
    """Dönemsel özet için [start_date, end_date] gerçek saatlik PTF ortalaması."""
    method = "Dönem Ort. EPİAŞ PTF (USD)"
    try:
        mwh = float(mwh_val or 0.0)
    except (TypeError, ValueError):
        mwh = 0.0
    if df_ptf is None or df_ptf.empty or "price_usd" not in getattr(df_ptf, "columns", []):
        return {"usd": None, "avg_ptf_usd": None, "coverage_pct": 0.0, "mwh_total": mwh, "method": method}
    try:
        s = pd.to_datetime(start_date, errors="coerce")
        e = pd.to_datetime(end_date, errors="coerce")
        try:
            s = s.tz_localize(None) if hasattr(s, "tz_localize") else s
        except Exception:
            pass
        try:
            e = e.tz_localize(None) if hasattr(e, "tz_localize") else e
        except Exception:
            pass
    except Exception:
        return {"usd": None, "avg_ptf_usd": None, "coverage_pct": 0.0, "mwh_total": mwh, "method": method}
    if pd.isna(s) or pd.isna(e):
        return {"usd": None, "avg_ptf_usd": None, "coverage_pct": 0.0, "mwh_total": mwh, "method": method}
    p = df_ptf.copy()
    p["ts"] = pd.to_datetime(p["ts"], errors="coerce")
    try:
        p["ts"] = p["ts"].dt.tz_localize(None)
    except Exception:
        pass
    s_day = pd.to_datetime(s.date())
    e_day = pd.to_datetime(e.date()) + pd.to_timedelta(1, unit="D") - pd.to_timedelta(1, unit="s")
    m = (p["ts"] >= s_day) & (p["ts"] <= e_day)
    sub = p.loc[m, "price_usd"]
    sub = pd.to_numeric(sub, errors="coerce").dropna()
    total_hours = int(max(1, ((pd.to_datetime(e.date()) - pd.to_datetime(s.date())).days + 1) * 24))
    coverage = (len(sub) / total_hours * 100.0) if total_hours > 0 else 0.0
    if sub.empty:
        return {"usd": None, "avg_ptf_usd": None, "coverage_pct": 0.0, "mwh_total": mwh, "method": method}
    avg_ptf = float(sub.mean())
    # 0.0 MWh dürüstlüğü: kapsam varken $0 göster, "henüz yüklenmedi" deme.
    if mwh <= 0:
        return {"usd": 0.0, "avg_ptf_usd": avg_ptf, "coverage_pct": float(min(coverage, 100.0)), "mwh_total": mwh, "method": method}
    return {"usd": float(mwh * avg_ptf), "avg_ptf_usd": avg_ptf, "coverage_pct": float(min(coverage, 100.0)), "mwh_total": mwh, "method": method}


def format_usd(val: Optional[float]) -> str:
    if val is None:
        return "—"
    try:
        v = float(val)
    except (TypeError, ValueError):
        return "—"
    if pd.isna(v):
        return "—"
    if v == 0:
        return "$0"
    if abs(v) >= 1000:
        return f"${v:,.0f}"
    return f"${v:,.1f}"


def build_ptf_card_badge_html(title: str, mwh_val: float, ptf_info: Dict[str, Any], is_gain: bool = False) -> str:
    """Kart sağ-üst `$` rozeti (sıfır rerun `<details>` popover)."""
    t = html.escape(str(title or ""))
    try:
        mwh = float(mwh_val or 0.0)
    except (TypeError, ValueError):
        mwh = 0.0
    mwh_txt = html.escape(f"{mwh:,.1f}")
    info = ptf_info or {}
    usd = info.get("usd", None)
    avg_v = info.get("avg_ptf_usd", None)
    cov = info.get("coverage_pct", 0.0)
    method = html.escape(str(info.get("method", "EPİAŞ PTF (USD)") or "EPİAŞ PTF (USD)"))
    try:
        cov_f = float(cov or 0.0)
    except (TypeError, ValueError):
        cov_f = 0.0
    cov_txt = html.escape(f"%{cov_f:.0f}")

    def _has_usd(v: Any) -> bool:
        if v is None:
            return False
        try:
            return not pd.isna(float(v))
        except (TypeError, ValueError):
            return False

    if _has_usd(usd) and _has_usd(avg_v):
        try:
            avg_f = float(avg_v)
        except (TypeError, ValueError):
            avg_f = 0.0
        usd_txt = html.escape(format_usd(usd))
        avg_txt = html.escape(f"${avg_f:.2f}")
        if "Kazanç" in t or "Gain" in t or is_gain:
            head = html.escape("PTF Kazancı (USD)")
        elif "Değer" in t or "Possible" in t or "Üretim" in t:
            head = html.escape("PTF Değeri (USD)")
        else:
            head = html.escape("PTF Kaybı (USD)")
        body = (
            f"<div style='font-size:10px; opacity:0.75;'>{t}</div>"
            f"<div style='font-size:13px; font-weight:800; margin:2px 0;'>{head}</div>"
            f"<div style='font-size:17px; font-weight:900;'>{usd_txt}</div>"
            f"<div style='font-size:11px; margin-top:4px;'>{mwh_txt} MWh · Ort. {avg_txt}/MWh</div>"
            f"<div style='font-size:10px; opacity:0.7; margin-top:3px;'>{method} · Kapsam {cov_txt}</div>"
        )
    else:
        body = (
            f"<div style='font-size:10px; opacity:0.75;'>{t}</div>"
            f"<div style='font-size:12px; font-weight:800; margin:2px 0;'>PTF verisi henüz yüklenmedi</div>"
            f"<div style='font-size:10.5px; opacity:0.85;'>EPİAŞ veya üstteki PTF Güncelle butonundan çekebilirsiniz</div>"
            f"<div style='font-size:10px; opacity:0.7; margin-top:3px;'>{method} · Kapsam {cov_txt}</div>"
        )
    return (
        "<details class='ptf-badge'>"
        "<summary class='ptf-badge-btn' title='PTF (USD) karşılığını göster'>$</summary>"
        f"<div class='ptf-badge-pop'>{body}</div>"
        "</details>"
    )
