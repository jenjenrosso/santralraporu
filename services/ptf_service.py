"""EPİAŞ Saatlik PTF (USD) servisi — GÖB PTF artımsal önbellek.

Şema: ts (naive datetime64, Türkiye saati YYYY-MM-DD HH:00),
price_try / price_usd / price_eur (float64).
"""
from __future__ import annotations

import datetime as _dt
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

PTF_MCP_URL = "https://seffaflik.epias.com.tr/electricity-service/v1/markets/dam/data/mcp"
PTF_PARQUET_NAME = "epias_ptf_hourly.parquet"
PTF_COLUMNS = ["ts", "price_try", "price_usd", "price_eur"]

logger = logging.getLogger(__name__)


def _ptf_path() -> Path:
    from config.data_paths import oku_ortak

    try:
        return Path(str(oku_ortak(PTF_PARQUET_NAME)))
    except Exception:
        from config.data_paths import ortak

        return Path(str(ortak(PTF_PARQUET_NAME)))


def _empty_ptf_df() -> pd.DataFrame:
    df = pd.DataFrame({c: pd.Series(dtype="float64") for c in ["price_try", "price_usd", "price_eur"]})
    df.insert(0, "ts", pd.Series(dtype="datetime64[ns]"))
    return df[PTF_COLUMNS]


def _parse_hour_to_int(raw: Any) -> Optional[int]:
    if raw is None:
        return None
    try:
        s = str(raw).strip()
        if not s:
            return None
        if ":" in s:
            s = s.split(":")[0].strip()
        digits = "".join(ch for ch in s if ch.isdigit())
        if digits == "":
            return None
        return int(digits)
    except (TypeError, ValueError):
        return None


def _drop_tz_keep_wall(d: Any) -> Any:
    """tz-aware damgayı UTC'ye çevirmeden duvar saatine indirger."""
    try:
        if getattr(d, "tzinfo", None) is not None:
            try:
                return pd.Timestamp(d.to_pydatetime().replace(tzinfo=None))
            except Exception:
                pass
            try:
                return pd.Timestamp(d.replace(tzinfo=None))
            except Exception:
                pass
    except Exception:
        pass
    return d


def _wall_floor_hour(d: Any) -> Any:
    """Türkiye duvar saatini koruyarak saate yuvarlar (UTC'ye çevirme)."""
    try:
        t = pd.to_datetime(d, errors="coerce")
    except Exception:
        return pd.NaT
    if pd.isna(t):
        return pd.NaT
    t = _drop_tz_keep_wall(t)
    try:
        return t.floor("h")
    except Exception:
        return pd.NaT


def _parse_items_to_df(items: List[Dict[str, Any]]) -> pd.DataFrame:
    rows: List[Dict[str, Any]] = []
    seq = [it for it in (items or []) if isinstance(it, dict)]
    # Kural (c) için batch bağlamı: ":" içermeyen ham saatlerin tam sayı kümesi.
    _int_hours: List[int] = []
    for _it in seq:
        _hr = _it.get("hour", _it.get("Hour", _it.get("saat", _it.get("Saat", _it.get("hourly", None)))))
        if _hr is None:
            continue
        _s = str(_hr).strip()
        if not _s or ":" in _s:
            continue
        try:
            _h = _parse_hour_to_int(_hr)
        except Exception:
            continue
        if _h is not None:
            _int_hours.append(_h)
    _use_minus_one = bool(_int_hours) and (0 not in _int_hours) and (max(_int_hours) == 24)
    for it in seq:
        date_raw = it.get("date", it.get("tarih", it.get("Date", it.get("Tarih", ""))))
        hour_raw = it.get("hour", it.get("Hour", it.get("saat", it.get("Saat", it.get("hourly", None)))))
        # Kural (b): hour yok/boş ama date ISO saat içeriyorsa duvar saati kullan.
        _hr_empty = hour_raw is None or (isinstance(hour_raw, str) and not hour_raw.strip())
        if _hr_empty:
            _ds = str(date_raw or "")
            if "T" in _ds or ":" in _ds:
                ts = _wall_floor_hour(date_raw)
                if pd.isna(ts):
                    continue
                try:
                    ts = pd.to_datetime(ts)
                    try:
                        ts = ts.tz_localize(None)
                    except Exception:
                        pass
                except Exception:
                    continue
            else:
                continue
        else:
            try:
                d = pd.to_datetime(str(date_raw), errors="coerce")
            except Exception:
                d = pd.NaT
            if pd.isna(d):
                continue
            d = _drop_tz_keep_wall(d)
            # Kural (a): ":" varsa 0-bazlı saat, ASLA h-1 yapma.
            _hs = str(hour_raw).strip()
            if ":" in _hs:
                try:
                    h0 = int(_hs.split(":")[0].strip())
                except (TypeError, ValueError):
                    continue
                if not (0 <= h0 <= 23):
                    continue
            else:
                h = _parse_hour_to_int(hour_raw)
                if h is None:
                    continue
                # Kural (c): yalnızca ":" yoksa ve batch 1..24 ise h-1.
                if _use_minus_one and 1 <= h <= 24:
                    h0 = h - 1
                elif 0 <= h <= 23:
                    h0 = h
                else:
                    continue
            try:
                _day = pd.to_datetime(d.date())
            except Exception:
                continue
            ts = pd.to_datetime(f"{_day.date()} {h0:02d}:00:00")
        try:
            p_try = float(it.get("price", it.get("priceTry", it.get("mcp", it.get("Price", float("nan"))))))
        except (TypeError, ValueError):
            p_try = float("nan")
        try:
            p_usd = float(it.get("priceUsd", it.get("priceUSD", it.get("usd", it.get("PriceUsd", float("nan"))))))
        except (TypeError, ValueError):
            p_usd = float("nan")
        try:
            p_eur = float(it.get("priceEur", it.get("priceEUR", it.get("eur", it.get("PriceEur", float("nan"))))))
        except (TypeError, ValueError):
            p_eur = float("nan")
        rows.append({"ts": ts, "price_try": p_try, "price_usd": p_usd, "price_eur": p_eur})
    if not rows:
        return _empty_ptf_df()
    df = pd.DataFrame(rows)
    df["ts"] = pd.to_datetime(df["ts"], errors="coerce").dt.tz_localize(None) if str(getattr(df["ts"].dtype, "tz", "")) else pd.to_datetime(df["ts"], errors="coerce")
    try:
        df["ts"] = df["ts"].dt.tz_localize(None)
    except Exception:
        pass
    for c in ["price_try", "price_usd", "price_eur"]:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
    df = df.dropna(subset=["ts"]).sort_values("ts").drop_duplicates(subset=["ts"], keep="last").reset_index(drop=True)
    return df[PTF_COLUMNS]


def fetch_ptf_chunk(client: Any, start_date: _dt.date, end_date: _dt.date) -> pd.DataFrame:
    """3 aylık tek blok PTF çeker; 400/format ve 401/TGT durumlarını güvenli karşılar."""
    tgt = ""
    try:
        tgt = client.get_tgt()
    except Exception as exc:
        logger.warning("PTF TGT alınamadı: %s", exc)
        return _empty_ptf_df()

    def _body(sfmt: str, efmt: str) -> Dict[str, str]:
        return {"startDate": sfmt, "endDate": efmt}

    full_start = start_date.strftime("%Y-%m-%dT00:00:00+03:00")
    full_end = end_date.strftime("%Y-%m-%dT23:59:59+03:00")
    plain_start = start_date.strftime("%Y-%m-%d")
    plain_end = end_date.strftime("%Y-%m-%d")

    headers = {"TGT": tgt, "Accept": "application/json", "Content-Type": "application/json"}
    session = getattr(client, "session", None)

    def _post(payload: Dict[str, str], token: str):
        hdrs = dict(headers)
        hdrs["TGT"] = token
        if session is not None and hasattr(session, "post"):
            return session.post(PTF_MCP_URL, headers=hdrs, json=payload, timeout=30)
        import requests as _rq

        return _rq.post(PTF_MCP_URL, headers=hdrs, json=payload, timeout=30)

    for attempt, payload in enumerate([_body(full_start, full_end), _body(plain_start, plain_end)]):
        try:
            resp = _post(payload, tgt)
        except Exception as exc:
            logger.warning("PTF istek hatası (deneme %d): %s", attempt + 1, exc)
            continue
        try:
            status = int(getattr(resp, "status_code", 0) or 0)
        except Exception:
            status = 0
        if status in (401, 403):
            try:
                tgt = client.get_tgt(force_refresh=True)
            except Exception as exc:
                logger.warning("PTF TGT yenileme hatası: %s", exc)
                return _empty_ptf_df()
            try:
                resp = _post(payload, tgt)
                status = int(getattr(resp, "status_code", 0) or 0)
            except Exception as exc:
                logger.warning("PTF retry hatası: %s", exc)
                continue
        if status == 400 and attempt == 0:
            continue
        if status != 200:
            try:
                logger.warning("PTF API yanıtı: %d - %s", status, str(getattr(resp, "text", ""))[:120])
            except Exception:
                pass
            if attempt == 0:
                continue
            return _empty_ptf_df()
        try:
            data = resp.json() if hasattr(resp, "json") else {}
        except Exception:
            data = {}
        items = []
        if isinstance(data, dict):
            items = data.get("items", [])
            if not items and isinstance(data.get("body"), dict):
                items = data["body"].get("items", [])
            if not items and isinstance(data.get("body"), list):
                items = data["body"]
        elif isinstance(data, list):
            items = data
        return _parse_items_to_df(items if isinstance(items, list) else [])
    return _empty_ptf_df()


def _iter_quarters(start: _dt.date, end: _dt.date):
    cur = start
    while cur <= end:
        nxt = min(end, cur + _dt.timedelta(days=92))
        yield cur, nxt
        cur = nxt + _dt.timedelta(days=1)


@st.cache_data(show_spinner=False, max_entries=4)
def _load_ptf_hourly_cached(mtime: float) -> pd.DataFrame:
    _ = mtime
    path = _ptf_path()
    if not path.exists():
        return _empty_ptf_df()
    try:
        df = pd.read_parquet(str(path), use_threads=False)
    except Exception as exc:
        logger.warning("PTF parquet okunamadı: %s", exc)
        return _empty_ptf_df()
    if df.empty:
        return _empty_ptf_df()
    cols = [c for c in PTF_COLUMNS if c in df.columns]
    df = df[cols].copy() if cols else _empty_ptf_df()
    try:
        df["ts"] = pd.to_datetime(df["ts"], errors="coerce")
        try:
            df["ts"] = df["ts"].dt.tz_localize(None)
        except Exception:
            pass
    except Exception:
        return _empty_ptf_df()
    for c in ["price_try", "price_usd", "price_eur"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
    df = df.dropna(subset=["ts"]).sort_values("ts").drop_duplicates(subset=["ts"], keep="last").reset_index(drop=True)
    return df[PTF_COLUMNS]


def load_ptf_hourly() -> pd.DataFrame:
    path = _ptf_path()
    try:
        mtime = float(path.stat().st_mtime) if path.exists() else -1.0
    except Exception:
        mtime = -1.0
    try:
        return _load_ptf_hourly_cached(mtime)
    except Exception:
        return _empty_ptf_df()


def _fmt_d(val: Any) -> str:
    try:
        t = pd.to_datetime(val, errors="coerce")
        if pd.isna(t):
            return "—"
        return t.strftime("%d.%m.%Y")
    except Exception:
        return "—"


def format_ptf_update_modal_payload(res: Dict[str, Any]) -> "tuple[str, str, str]":
    """update_ptf_incremental çıktısını kalıcı modal (state, title, detail) üçlüsüne çevirir (saf)."""
    ok = bool((res or {}).get("ok"))
    total = (res or {}).get("total_rows", 0)
    try:
        total_n = int(total or 0)
    except (TypeError, ValueError):
        total_n = 0
    try:
        added_n = int((res or {}).get("rows_added", 0) or 0)
    except (TypeError, ValueError):
        added_n = 0
    msg = str((res or {}).get("message", "") or "")
    f_from = (res or {}).get("fetched_from")
    f_to = (res or {}).get("fetched_to")
    m_min = (res or {}).get("min_ts")
    m_max = (res or {}).get("max_ts")
    lo = _fmt_d(f_from if f_from else m_min)
    hi = _fmt_d(f_to if f_to else m_max)
    if ok:
        title = "PTF ve Kur Verileri Kaydedildi" if added_n > 0 else "PTF ve Kur Verileri Güncel"
        detail = (
            f"**{lo} – {hi}** tarihleri arası saatlik PTF ve döviz kuru (TL / USD / EUR) "
            f"verileri veritabanına kaydedilmiştir.\n\n**Toplam Kayıt:** {total_n:,} saat · **Yeni Eklenen:** +{added_n:,} saat"
        )
        return ("success", title, detail)
    detail = f"Veri çekme/kaydetme işlemi başarısız oldu.\n\n**Detay:** `{msg}`"
    return ("error", "PTF ve Kur Verileri Çekilemedi", detail)


def update_ptf_incremental(default_start_year: int = 2020) -> Dict[str, Any]:
    """Mevcut parquet'i bugüne kadar 3 aylık bloklarla artımsal günceller."""
    from config.data_paths import yazima_hazirla

    path = _ptf_path()
    today = _dt.date.today()
    existing = _empty_ptf_df()
    if path.exists():
        try:
            existing = _load_ptf_hourly_cached(float(path.stat().st_mtime))
        except Exception:
            existing = _empty_ptf_df()
    if not existing.empty:
        try:
            last_ts = pd.to_datetime(existing["ts"]).max()
            fetch_from = (last_ts.date() - _dt.timedelta(days=2)) if pd.notna(last_ts) else _dt.date(default_start_year, 1, 1)
        except Exception:
            fetch_from = _dt.date(default_start_year, 1, 1)
    else:
        fetch_from = _dt.date(default_start_year, 1, 1)
    fetch_from = max(fetch_from, _dt.date(default_start_year, 1, 1))
    _fr = fetch_from.isoformat()
    _to = today.isoformat()
    if fetch_from > today:
        _ok_already = int(len(existing)) > 0
        return {"updated": False, "ok": bool(_ok_already), "rows_added": 0, "total_rows": int(len(existing)), "min_ts": (str(existing["ts"].min()) if not existing.empty else None), "max_ts": (str(existing["ts"].max()) if not existing.empty else None), "fetched_from": _fr, "fetched_to": _to, "message": "PTF zaten güncel."}

    try:
        from services.epias_service import EpiasClient

        client = EpiasClient()
    except Exception as exc:
        return {"updated": False, "ok": False, "rows_added": 0, "total_rows": int(len(existing)), "min_ts": (str(existing["ts"].min()) if not existing.empty else None), "max_ts": (str(existing["ts"].max()) if not existing.empty else None), "fetched_from": _fr, "fetched_to": _to, "message": f"EPİAŞ istemcisi kurulamadı: {exc}"}

    chunks: List[pd.DataFrame] = []
    for qs, qe in _iter_quarters(fetch_from, today):
        try:
            df_c = fetch_ptf_chunk(client, qs, qe)
        except Exception as exc:
            logger.warning("PTF blok hatası %s-%s: %s", qs, qe, exc)
            continue
        if df_c is not None and not df_c.empty:
            chunks.append(df_c)
    new_rows = pd.concat(chunks, ignore_index=True) if chunks else _empty_ptf_df()
    before = int(len(existing))
    if new_rows.empty:
        _ok_empty = before > 0
        return {"updated": False, "ok": bool(_ok_empty), "rows_added": 0, "total_rows": before, "min_ts": (str(existing["ts"].min()) if not existing.empty else None), "max_ts": (str(existing["ts"].max()) if not existing.empty else None), "fetched_from": _fr, "fetched_to": _to, "message": "Yeni PTF satırı alınamadı."}
    merged = pd.concat([existing, new_rows], ignore_index=True)
    merged["ts"] = pd.to_datetime(merged["ts"], errors="coerce")
    try:
        merged["ts"] = merged["ts"].dt.tz_localize(None)
    except Exception:
        pass
    merged = merged.dropna(subset=["ts"]).sort_values("ts").drop_duplicates(subset=["ts"], keep="last").reset_index(drop=True)
    merged = merged[PTF_COLUMNS]
    try:
        yazima_hazirla(path)
        from infrastructure.parquet_store import save_parquet_atomic

        save_parquet_atomic(merged, str(path))
    except Exception:
        try:
            merged.to_parquet(str(path), index=False)
        except Exception as exc:
            return {"updated": False, "ok": False, "rows_added": 0, "total_rows": before, "min_ts": None, "max_ts": None, "fetched_from": _fr, "fetched_to": _to, "message": f"PTF yazılamadı: {exc}"}
    try:
        _load_ptf_hourly_cached.clear()
    except Exception:
        pass
    added = int(len(merged) - before) if len(merged) >= before else int(len(merged))
    _ok_done = int(len(merged)) > 0
    return {"updated": added > 0, "ok": bool(_ok_done), "rows_added": max(added, 0), "total_rows": int(len(merged)), "min_ts": str(merged["ts"].min()), "max_ts": str(merged["ts"].max()), "fetched_from": _fr, "fetched_to": _to, "message": f"PTF güncellendi: +{max(added, 0)} satır."}
