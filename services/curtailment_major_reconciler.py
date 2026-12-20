"""
Majör Komponent Duruşları <-> YAT / Curtailment Çakışma ve Mükerrer Kayıp Önleme Motoru.
Borusan EnBW Enerji — Santral İşletme & Raporlama Platformu

Amaç:
- Operatör Possible Power değerini her zamanki gibi tam santral için (brüt) girer.
- Aynı zaman aralığında sahada aktif majör komponent duruşu / derate varsa,
  hem majör duruş hem de YAT/curtailment tarafında aynı kaybın çift sayılmasını (mükerrer kayıt) engeller.
- Ham brüt değerler ASLA ezilmez; her kayıt için şeffaf 3 sütun üretilir:
  1. Brüt Talimat Kaybı (`saatlik_kayip_mwh`)
  2. Majör Çakışma Düşümü (`major_cakisma_dusum_mwh`) + yöntem (`SCADA` / `MW Oranı`) + etkilenen türbinler
  3. Net Talimat Kaybı (`net_talimat_kayip_mwh`)

İki Kademeli (Hibrit) Hesap Önceliği:
1. Kademe — SCADA + Türbin Güç Eğrisi (`SCADA`):
   İlgili türbinin çakışan aralıktaki 10-dk SCADA rüzgar verisi mevcutsa,
   o türbinin kendi güç eğrisinden hesaplanan gerçek potansiyel kaybı (MWh) düşülür.
2. Kademe — Kurulu Güç Ağırlıklı Oran-Orantı (`MW Oranı`):
   SCADA henüz yüklenmemişse (örn. anlık/bugünkü giriş), basit türbin adedi yerine
   kurulu güç ağırlıklı oran (`türbin_MW / santral_MW`) uygulanır.
"""
from __future__ import annotations

import datetime
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from infrastructure.cache import safe_cache_data

logger = logging.getLogger(__name__)

# HES ve RES kesin kurulu güç yedek haritası SSOT'tan beslenir
# (services.kpi_engine.KNOWN_CAPACITIES_MW); plant_registry'de olmayan sahalar için.
# Yerel kopya tutulmaz; değerler parity testiyle kilitlidir.
def _ssot_fallback_capacities() -> Dict[str, float]:
    """Yedek kapasite haritası SSOT'tan (kpi_engine); yerel kopya tutulmaz."""
    from services.kpi_engine import KNOWN_CAPACITIES_MW
    return KNOWN_CAPACITIES_MW


def _ts_to_ns(ts: pd.Timestamp) -> int:
    """Herhangi bir pandas Timestamp'i (us/ms/ns/tz) güvenli biçimde UTC-naive nanosecond int64'e çevirir."""
    t = pd.Timestamp(ts)
    if t.tzinfo is not None:
        t = t.tz_localize(None)
    return int(t.as_unit("ns").value)


def _series_to_ns(series: pd.Series) -> np.ndarray:
    """Herhangi bir datetime Series'ini (us/ms/ns) güvenli biçimde nanosecond int64 dizisine çevirir."""
    dt_s = pd.to_datetime(series, errors="coerce")
    if getattr(dt_s.dt, "tz", None) is not None:
        dt_s = dt_s.dt.tz_localize(None)
    return dt_s.astype("datetime64[ns]").astype("int64").to_numpy()


def _ascii_fold(text: Any) -> str:
    """Türkçe karakterleri ASCII küçük harfe güvenli biçimde çevirir."""
    s = str(text or "")
    # Önce büyük Türkçe harfleri eşle (Python .lower() 'İ' -> 'i\u0307' yapar!)
    tr_map = str.maketrans({
        "İ": "i", "I": "i", "ı": "i",
        "Ğ": "g", "ğ": "g",
        "Ü": "u", "ü": "u",
        "Ş": "s", "ş": "s",
        "Ö": "o", "ö": "o",
        "Ç": "c", "ç": "c",
    })
    return s.translate(tr_map).lower().strip()


def resolve_plant_identity(sheet_or_plant: str) -> Tuple[Optional[str], float]:
    """
    Curtailment `sheet_name` (örn. 'Saros', 'Bandırma') veya `plant_id` metnini
    kanonik `(plant_id, capacity_mw)` ikilisine çözümler.
    """
    needle = _ascii_fold(sheet_or_plant)
    if not needle:
        return None, 0.0

    try:
        from config.plant_registry import list_plants
        for p in list_plants():
            pid = str(p.get("id", ""))
            dname = str(p.get("display_name", ""))
            pid_f = _ascii_fold(pid)
            dn_f = _ascii_fold(dname)
            if needle == pid_f or needle == dn_f or needle in pid_f or needle in dn_f:
                cap = float(p.get("capacity_mw") or 0.0)
                if cap <= 0:
                    for k, v in _ssot_fallback_capacities().items():
                        if k in needle or k in pid_f:
                            cap = v
                            break
                return pid, cap
    except Exception as exc:
        logger.debug("plant_registry okunamadı: %s", exc)

    for k, v in _ssot_fallback_capacities().items():
        if k in needle or needle in k:
            return None, v
    return None, 0.0


def _load_plant_scada_wind_batch(
    plant_id: str,
    turbines: List[str],
    min_ts: pd.Timestamp,
    max_ts: pd.Timestamp,
) -> Dict[str, Tuple[np.ndarray, np.ndarray]]:
    """
    Tek bir santral için YALNIZCA çakışan türbinlerin ve tarih aralığının
    10-dk SCADA rüzgar serisini (ts_ns, wind_ms) sözlüğü olarak tek seferde okur.
    4 GB RAM sunucu için ultra hafif kolon & satır budaması yapar.
    """
    result: Dict[str, Tuple[np.ndarray, np.ndarray]] = {}
    if not plant_id or not turbines or min_ts >= max_ts:
        return result

    try:
        import pyarrow.parquet as pq
        from config.data_paths import oku_imputed, oku_scada
    except Exception:
        return result

    turb_set = {str(t).strip() for t in turbines if str(t).strip()}
    # Küçük tampon: 10 dk öncesi/sonrası
    q_start = (min_ts - pd.Timedelta(minutes=15)).to_pydatetime()
    q_end = (max_ts + pd.Timedelta(minutes=15)).to_pydatetime()

    candidate_paths = [
        Path(str(oku_imputed(plant_id))),
        Path(str(oku_scada(plant_id))),
    ]

    for p in candidate_paths:
        if not p.exists():
            continue
        try:
            pf = pq.ParquetFile(str(p))
            cols = pf.schema.names
            t_col = next((c for c in cols if any(k in c.lower() for k in ("pctimestamp", "timestamp", "time", "date"))), None)
            turb_col = next((c for c in cols if c.lower() in ("turbine", "türbin", "turbin")), None)
            ta_col = next((c for c in cols if any(k in c.lower() for k in ("ambienttemp", "ambient temp", "sıcaklık", "sicaklik", "temperature")) and not any(ex in c.lower() for ex in ("phase", "bearing", "gear", "gen"))), None)
            w_col = next(
                (
                    c for c in cols
                    if any(k in c.lower() for k in ("wind speed", "windspeed", "wind_speed", "rüzgar hız", "ruzgar hiz", "ws"))
                    and not any(bad in c.lower() for bad in ("dir", "yön", "yon", "std", "min", "max"))
                ),
                None,
            )
            if not w_col:
                w_col = next(
                    (
                        c for c in cols
                        if any(k in c.lower() for k in ("wind", "rüzgar", "ruzgar"))
                        and not any(bad in c.lower() for bad in ("dir", "yön", "yon", "std", "min", "max"))
                    ),
                    None,
                )
            if not t_col or not turb_col or not w_col:
                continue

            read_cols = [t_col, turb_col, w_col] + ([ta_col] if ta_col else [])
            # 4 GB RAM sunucu koruması: use_threads=False (PyArrow çoklu thread swap'ını önler)
            # ve mümkünse türbin + tarih pushdown filtresiyle yalnızca çakışan türbinler okunur.
            filters_full = [(t_col, ">=", q_start), (t_col, "<=", q_end)]
            if turb_set:
                filters_full.append((turb_col, "in", sorted(turb_set)))
            try:
                df_w = pd.read_parquet(str(p), columns=read_cols, filters=filters_full, use_threads=False)
            except Exception:
                try:
                    df_w = pd.read_parquet(
                        str(p),
                        columns=read_cols,
                        filters=[(t_col, ">=", q_start), (t_col, "<=", q_end)],
                        use_threads=False,
                    )
                except Exception:
                    df_w = pd.read_parquet(str(p), columns=read_cols, use_threads=False)

            if df_w.empty:
                del df_w
                continue

            df_w[turb_col] = df_w[turb_col].astype(str).str.strip()
            df_w = df_w[df_w[turb_col].isin(turb_set)]
            if df_w.empty:
                del df_w
                continue

            ts_s = pd.to_datetime(df_w[t_col], errors="coerce")
            if getattr(ts_s.dt, "tz", None) is not None:
                ts_s = ts_s.dt.tz_localize(None)
            ws_s = pd.to_numeric(df_w[w_col], errors="coerce")
            valid = ts_s.notna() & ws_s.notna()
            if not valid.any():
                del df_w
                continue

            work = pd.DataFrame({
                "turb": df_w.loc[valid, turb_col].to_numpy(),
                "ts_ns": _series_to_ns(ts_s.loc[valid]),
                "ws": ws_s.loc[valid].to_numpy(dtype=np.float64),
                "ta": pd.to_numeric(df_w.loc[valid, ta_col], errors="coerce").to_numpy(dtype=np.float64) if ta_col else np.nan,
            })
            del df_w
            min_ns = _ts_to_ns(min_ts - pd.Timedelta(minutes=15))
            max_ns = _ts_to_ns(max_ts + pd.Timedelta(minutes=15))
            work = work[(work["ts_ns"] >= min_ns) & (work["ts_ns"] <= max_ns)]
            if work.empty:
                continue

            for t_name, grp in work.groupby("turb", sort=False):
                grp_s = grp.sort_values("ts_ns")
                result[str(t_name)] = (
                    grp_s["ts_ns"].to_numpy(dtype=np.int64),
                    grp_s["ws"].to_numpy(dtype=np.float64),
                    grp_s["ta"].to_numpy(dtype=np.float64),
                )
            if result:
                return result
        except Exception as exc:
            logger.debug("Batch SCADA rüzgar okuma atlandı (%s / %s): %s", plant_id, p.name, exc)

    return result


def _merge_intervals_ns(intervals: List[Tuple[int, int, Optional[float]]]) -> List[Tuple[int, int, Optional[float]]]:
    """
    Aynı türbin için üst üste binen birden fazla majör kaydı birleştirir;
    böylece aynı türbin aynı dakika içinde asla 2 kez düşülmez.
    Tam Duruş (`limit_kw=None`) her zaman Derate'e baskındır (daha kısıtlayıcı).
    """
    if len(intervals) <= 1:
        return intervals
    sorted_iv = sorted(intervals, key=lambda x: (x[0], x[1]))
    merged: List[Tuple[int, int, Optional[float]]] = [sorted_iv[0]]
    for s, e, lim in sorted_iv[1:]:
        ps, pe, plim = merged[-1]
        # Aynı kısıt türü üst üste binen aralıklar tek parçada birleşir.
        # Farklı türler (Tam Duruş / Derate) aşağıda ayrıca ele alınır.
        same_kind = (plim is None) == (lim is None)
        if s <= pe and same_kind:
            new_e = max(pe, e)
            if plim is None or lim is None:
                new_lim = None
            else:
                new_lim = min(plim, lim)
            merged[-1] = (ps, new_e, new_lim)
        else:
            merged.append((s, e, lim))

    # Farklı türden çakışma: Tam Duruş (lim=None) Derate'e baskındır.
    # Çakışan dilim Derate aralığından çıkarılır; ayrık parçalar korunur,
    # böylece aynı türbin/pencere için saat ve enerji çift sayılmaz.
    stop_ivs = [(s, e) for s, e, lim in merged if lim is None]
    derate_ivs = [(s, e, lim) for s, e, lim in merged if lim is not None]
    if not stop_ivs or not derate_ivs:
        return merged
    out: List[Tuple[int, int, Optional[float]]] = [(s, e, None) for s, e in stop_ivs]
    for ds, de, dlim in derate_ivs:
        for fs, fe in _subtract_intervals_ns([(ds, de)], stop_ivs):
            out.append((fs, fe, dlim))
    out.sort(key=lambda x: (x[0], x[1]))
    return out


def _subtract_intervals_ns(
    base_ivs: List[Tuple[int, int]],
    subtract_ivs: List[Tuple[int, int]],
) -> List[Tuple[int, int]]:
    """Birleşmiş `base_ivs` nanosecond aralık listesinden çakışan `subtract_ivs`
    aralıklarını matematiksel olarak çıkarır (tam kapsam, kısmi kırpma, ortadan
    bölme, ayrık aralıklar). Sonuç sıralı ve çakışmasızdır."""
    base = sorted([(int(s), int(e)) for s, e, *_r in (base_ivs or []) if int(e) > int(s)])
    subs = sorted([(int(s), int(e)) for s, e, *_r in (subtract_ivs or []) if int(e) > int(s)])
    if not base:
        return []
    if not subs:
        return base
    merged_subs: List[Tuple[int, int]] = []
    for s, e in subs:
        if merged_subs and s <= merged_subs[-1][1]:
            merged_subs[-1] = (merged_subs[-1][0], max(merged_subs[-1][1], e))
        else:
            merged_subs.append((s, e))
    out: List[Tuple[int, int]] = []
    for bs, be in base:
        cur = bs
        for ss, se in merged_subs:
            if se <= cur:
                continue
            if ss >= be:
                break
            if ss > cur:
                out.append((cur, min(ss, be)))
            cur = max(cur, se)
            if cur >= be:
                break
        if cur < be:
            out.append((cur, be))
    return out


# Normal arıza/bakım düşümünden HARİÇ tutulacak belirsiz uzaktan/operatör
# durdurma metinleri (case-insensitive alt-string; YAT kendini-silme koruması).
_ROUTINE_EXCLUDE_TEXTS = (
    "pause over rcs",
    "stop by opc",
    "stop by operator",
    "hmi wtg manual stop",
    "hmi wtg customer stop",
    "remote stop - owner",
    "windturbine stop",
    "windturbine pause",
    "remote pow=0",
    "demand to stop by an external device",
    "bat shield",
)


def _is_deductible_routine_event_mask(df_ev: pd.DataFrame) -> np.ndarray:
    """Gerçek elektriksel/mekanik arıza, şebeke gerilim/frekans arızası ve
    planlı/plansız bakımları True işaretler; YAT/RCS/mikro/belirsiz durdurmaları hariç tutar."""
    import numpy as _np

    if df_ev is None or getattr(df_ev, "empty", True):
        return _np.zeros(0, dtype=bool)
    n = len(df_ev)
    if "Category" not in df_ev.columns:
        return _np.zeros(n, dtype=bool)

    txt_col = "Event text" if "Event text" in df_ev.columns else ("Event" if "Event" in df_ev.columns else None)
    if txt_col is None:
        txt = pd.Series("", index=df_ev.index, dtype=object)
    else:
        txt = df_ev[txt_col].fillna("").astype(str)
    tlow = txt.str.lower()
    excl_text = _np.zeros(n, dtype=bool)
    for _pat in _ROUTINE_EXCLUDE_TEXTS:
        try:
            excl_text |= tlow.str.contains(_pat, na=False).to_numpy(dtype=bool)
        except Exception:
            continue
    try:
        excl_text |= (tlow.str.strip() == "pause").to_numpy(dtype=bool)
        excl_text |= (tlow.str.strip() == "manual stop").to_numpy(dtype=bool)
    except Exception:
        pass

    # Süresi 60 sn'nin altındaki mikro olaylar hariç. `Duration` kolonu yoksa
    # (dar parquet okumada gelmez!) başlangıç-bitiş zamanlarından türet.
    micro = _np.zeros(n, dtype=bool)
    try:
        _dur_col = next((c for c in df_ev.columns if "duration" in str(c).lower()), None)
        if _dur_col is not None:
            _lc = str(_dur_col).lower()
            if "min" in _lc:
                _dur_s = pd.to_numeric(df_ev[_dur_col], errors="coerce").to_numpy(dtype=float) * 60.0
            elif "hour" in _lc or "saat" in _lc:
                _dur_s = pd.to_numeric(df_ev[_dur_col], errors="coerce").to_numpy(dtype=float) * 3600.0
            else:
                _dur_s = pd.to_numeric(
                    pd.to_timedelta(df_ev[_dur_col].astype(str), errors="coerce").dt.total_seconds(),
                    errors="coerce",
                ).to_numpy(dtype=float)
        else:
            _tcol, _fcol, _ecol, _ccol, _xcol = _routine_event_time_cols(df_ev.columns)
            if _fcol is not None and _ecol is not None:
                _ss = pd.to_datetime(df_ev[_fcol], errors="coerce")
                _ee = pd.to_datetime(df_ev[_ecol], errors="coerce")
                _dur_s = (_ee - _ss).dt.total_seconds().to_numpy(dtype=float)
            else:
                _dur_s = np.full(n, np.inf)
        micro = np.isfinite(_dur_s) & (_dur_s < 60.0)
    except Exception:
        pass

    # YAT / RCS / TEİAŞ talimatı olan TÜM olaylar hariç (kendini-silme koruması)
    try:
        from domain.enums import is_yat_dispatch_event_mask
        _is_yat = np.asarray(is_yat_dispatch_event_mask(df_ev), dtype=bool)
        if len(_is_yat) != n:
            _is_yat = _np.zeros(n, dtype=bool)
    except Exception:
        _is_yat = _np.zeros(n, dtype=bool)

    return ~(excl_text | micro | _is_yat)


def _routine_event_time_cols(columns) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Event tablosundan (turbin, baslangic, bitis, kategori, metin) kolon adlarını çözer."""
    cols = list(columns)
    turb_col = next((c for c in cols if str(c).lower() in ("turbine", "türbin", "turbin")), None)
    tf = next((c for c in cols if "time from" in str(c).lower() or str(c).lower().strip() in ("start", "baslangic")), None)
    if tf is None:
        tf = next((c for c in cols if "start" in str(c).lower() and "dt" not in str(c).lower()), None)
    tt = next((c for c in cols if "time to" in str(c).lower() or str(c).lower().strip() in ("end", "bitis")), None)
    if tt is None:
        tt = next((c for c in cols if "end" in str(c).lower() and "dt" not in str(c).lower()), None)
    cat_col = next((c for c in cols if str(c).lower() == "category" or "kategori" in str(c).lower()), None)
    txt_col = next((c for c in cols if str(c) == "Event text"), None)
    if txt_col is None:
        txt_col = next((c for c in cols if str(c).lower() == "event"), None)
    return turb_col, tf, tt, cat_col, txt_col


def _build_routine_recs(df_ev: pd.DataFrame) -> List[Dict[str, Any]]:
    """Düşülebilir normal arıza/bakım olaylarından plant-içi rec listesi üretir."""
    recs: List[Dict[str, Any]] = []
    if df_ev is None or getattr(df_ev, "empty", True):
        return recs
    turb_col, tf, tt, _cat, _txt = _routine_event_time_cols(df_ev.columns)
    if not turb_col or not tf or not tt:
        return recs
    try:
        keep = np.asarray(_is_deductible_routine_event_mask(df_ev), dtype=bool)
        if len(keep) != len(df_ev):
            return recs
        sub = df_ev.iloc[keep]
        if sub.empty:
            return recs
        s_s = pd.to_datetime(sub[tf], errors="coerce")
        e_s = pd.to_datetime(sub[tt], errors="coerce")
        ok = s_s.notna() & e_s.notna() & (e_s > s_s)
        s_ns_all = _series_to_ns(s_s.loc[ok])
        e_ns_all = _series_to_ns(e_s.loc[ok])
        turbs_all = sub.loc[ok, turb_col].astype(str).str.strip().to_numpy()
        for t, sv, ev_ in zip(turbs_all, s_ns_all, e_ns_all):
            if not t:
                continue
            if (int(ev_) - int(sv)) < 60_000_000_000:
                continue
            recs.append({"turbine": t, "start_ns": int(sv), "end_ns": int(ev_)})
    except Exception as exc:
        logger.debug("Rutin arıza rec listesi atlandı: %s", exc)
    return recs


def _load_routine_fault_index(
    plant_ids: List[str],
    min_ts: pd.Timestamp,
    max_ts: pd.Timestamp,
) -> Dict[str, List[Dict[str, Any]]]:
    """Yalnızca çakışan rüzgâr santrallerinin `event.parquet` dosyalarından dar
    sütunları okuyup düşülebilir normal arıza/bakım rec listesi döner.
    Dosya yoksa veya o tarihte event yoksa sessizce boş döner (uydurma yok)."""
    index: Dict[str, List[Dict[str, Any]]] = {}
    try:
        lo = pd.Timestamp(min_ts) - pd.Timedelta(days=1)
        hi = pd.Timestamp(max_ts) + pd.Timedelta(days=1)
    except Exception:
        return index
    if pd.isna(lo) or pd.isna(hi) or hi <= lo:
        return index
    try:
        import pyarrow.parquet as pq
        from config.data_paths import oku_event
    except Exception:
        return index
    for pid in dict.fromkeys([str(p) for p in (plant_ids or []) if str(p).strip()]):
        try:
            epath = str(oku_event(pid))
        except Exception:
            continue
        if not os.path.exists(epath):
            continue
        try:
            pf = pq.ParquetFile(epath)
            cols = pf.schema.names
            turb_col, tf, tt, _cat, _txt = _routine_event_time_cols(cols)
            if not turb_col or not tf or not tt:
                continue
            need = [c for c in [turb_col, tf, tt, _cat, _txt] if c]
            df = pd.read_parquet(epath, columns=need, use_threads=False)
            if df.empty:
                continue
            s_s = pd.to_datetime(df[tf], errors="coerce")
            e_s = pd.to_datetime(df[tt], errors="coerce")
            # Doğru aralık kesişimi: pencere öncesi başlayıp YAT saatine sarkan
            # uzun arızalar kesilmesin; tamamen dışarıdakiler elensin.
            df = df[s_s.notna() & e_s.notna() & (s_s < hi) & (e_s > lo) & (e_s > s_s)]
            if df.empty:
                continue
            recs = _build_routine_recs(df)
            if recs:
                index[pid] = recs
        except Exception as exc:
            logger.debug("Rutin arıza event okuma atlandı (%s): %s", pid, exc)
    return index


def _prepare_major_index(
    df_major: pd.DataFrame,
    now_dt: Optional[datetime.datetime] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Majör duruşları `plant_id` anahtarlı hızlı arama listesine dönüştürür (vektörel tarih ayrıştırma)."""
    by_plant: Dict[str, List[Dict[str, Any]]] = {}
    if df_major is None or df_major.empty:
        return by_plant

    cur_ts = pd.Timestamp(now_dt or datetime.datetime.now()).floor("min")
    n = len(df_major)

    pids = df_major["plant_id"].fillna("").astype(str).str.strip().to_numpy() if "plant_id" in df_major.columns else np.full(n, "", dtype=object)
    turbs = df_major["turbine"].fillna("").astype(str).str.strip().to_numpy() if "turbine" in df_major.columns else np.full(n, "", dtype=object)
    s_series = pd.to_datetime(df_major["start_ts"], errors="coerce") if "start_ts" in df_major.columns else pd.Series(pd.NaT, index=df_major.index)
    e_raw = pd.to_datetime(df_major["end_ts"], errors="coerce") if "end_ts" in df_major.columns else pd.Series(pd.NaT, index=df_major.index)
    if "is_ongoing" in df_major.columns:
        ong = pd.to_numeric(df_major["is_ongoing"], errors="coerce").fillna(0).to_numpy(dtype=np.int64) != 0
    else:
        ong = np.zeros(n, dtype=bool)
    e_series = e_raw.mask(ong | e_raw.isna(), cur_ts)

    ev_types = df_major["event_type"].fillna("Tam Duruş").astype(str).str.strip().to_numpy() if "event_type" in df_major.columns else np.full(n, "Tam Duruş", dtype=object)
    lim_vals = pd.to_numeric(df_major["power_limit_kw"], errors="coerce").to_numpy(dtype=np.float64) if "power_limit_kw" in df_major.columns else np.full(n, np.nan, dtype=np.float64)
    comps = df_major["component"].fillna("").astype(str).str.strip().to_numpy() if "component" in df_major.columns else np.full(n, "", dtype=object)

    s_ok = s_series.notna().to_numpy(dtype=bool)
    e_ok = e_series.notna().to_numpy(dtype=bool)
    s_ns_arr = _series_to_ns(s_series)
    e_ns_arr = _series_to_ns(e_series)
    valid = s_ok & e_ok & (e_ns_arr > s_ns_arr)

    for i in np.flatnonzero(valid):
        pid = str(pids[i])
        turb = str(turbs[i])
        if not pid or not turb:
            continue
        is_derate = str(ev_types[i]) != "Tam Duruş"
        lv = lim_vals[i]
        lim_kw = float(lv) if (is_derate and np.isfinite(lv)) else None
        by_plant.setdefault(pid, []).append({
            "turbine": turb,
            "start_ns": int(s_ns_arr[i]),
            "end_ns": int(e_ns_arr[i]),
            "start_ts": s_series.iloc[i],
            "end_ts": e_series.iloc[i],
            "power_limit_kw": lim_kw,
            "component": str(comps[i]),
        })
    return by_plant


def reconcile_curtailment_with_major_downtimes(
    df_curtailment: pd.DataFrame,
    df_major: Optional[pd.DataFrame] = None,
    now_dt: Optional[datetime.datetime] = None,
    use_scada: bool = True,
    include_routine_faults: bool = False,
    routine_events_by_plant: Optional[Dict[str, pd.DataFrame]] = None,
) -> pd.DataFrame:
    """
    Verilen talimat DataFrame'ine (ham sütunları ASLA bozmadan) aşağıdaki sütunları ekler:
    - `major_aktif_turbin_sayisi` (int): Çakışan aktif majör türbin sayısı
    - `major_aktif_turbinler` (str): Çakışan türbin kodları (örn. "WTG06, WTG10, WTG12")
    - `major_potansiyel_mwh` (float): Çakışan majör türbinlerin o aralıktaki tahmini/SCADA üretim potansiyeli (MWh)
    - `emre_amade_possible_mw` (float): Brüt Possible Power'dan majör potansiyel düşülmüş emre amade tavan (MW)
    - `major_cakisma_dusum_mwh` (float): Çift sayımı önlemek için brüt talimat kaybından düşülen pay (MWh)
    - `net_talimat_kayip_mwh` (float): Mükerrerlikten arındırılmış net talimat kaybı (MWh)
    - `major_hesap_yontemi` (str): "Çakışma Yok" | "SCADA" | "MW Oranı" | "SCADA + MW Oranı"
    - `ariza_aktif_turbin_sayisi` (int) / `ariza_aktif_turbinler` (str):
      Normal arıza/bakım çakışma türbinleri (majör kapsamı `_subtract_intervals_ns`
      ile çıkarılır — aynı türbin/saat ASLA iki kez düşülmez)
    - `ariza_cakisma_dusum_mwh` (float): `min(kalan_brüt, rutin_potansiyel)` normal arıza düşümü
    - `toplam_cakisma_dusum_mwh` (float): `major + ariza` toplam düşüm
    - `net_tam_talimat_kayip_mwh` (float): `max(0, brüt - major - ariza)` tam net kayıp
    - `ariza_hesap_yontemi` (str): "Çakışma Yok" | "SCADA" | "MW Oranı" | "SCADA + MW Oranı"

    `include_routine_faults=False` ve `routine_events_by_plant=None` iken eski
    7 sütun BİREBİR korunur; yeni sütunlar 0 / `"Çakışma Yok"` /
    `net_tam = net` olarak üretilir.
    """
    if df_curtailment is None or df_curtailment.empty:
        return df_curtailment

    out = df_curtailment.copy()
    n_rows = len(out)

    # Varsayılan kolon dizileri
    brut_loss = pd.to_numeric(
        out["saatlik_kayip_mwh"] if "saatlik_kayip_mwh" in out.columns else pd.Series(0.0, index=out.index),
        errors="coerce",
    ).fillna(0.0).clip(lower=0.0).to_numpy(dtype=np.float64)

    gross_possible_mw = pd.to_numeric(
        out["possible_power_mwh"] if "possible_power_mwh" in out.columns else pd.Series(np.nan, index=out.index),
        errors="coerce",
    ).to_numpy(dtype=np.float64)

    sure_arr = pd.to_numeric(
        out["talimat_suresi_saat"] if "talimat_suresi_saat" in out.columns else pd.Series(1.0, index=out.index),
        errors="coerce",
    ).to_numpy(dtype=np.float64)

    s_dt_s = pd.to_datetime(out["start_dt"], errors="coerce")
    e_dt_s = pd.to_datetime(out["end_dt"], errors="coerce")
    # Eksik süreleri start/end farkından tamamla
    calc_sure = (e_dt_s - s_dt_s).dt.total_seconds().to_numpy(dtype=np.float64) / 3600.0
    sure_arr = np.where(np.isfinite(sure_arr) & (sure_arr > 0), sure_arr, np.where(np.isfinite(calc_sure) & (calc_sure > 0), calc_sure, 1.0))

    aktif_sayisi = np.zeros(n_rows, dtype=np.int32)
    aktif_turbinler = [""] * n_rows
    major_pot_mwh_arr = np.zeros(n_rows, dtype=np.float64)
    emre_amade_pos_arr = np.where(np.isfinite(gross_possible_mw), gross_possible_mw, np.nan)
    dusum_mwh_arr = np.zeros(n_rows, dtype=np.float64)
    net_loss_arr = brut_loss.copy()
    yontem_arr = ["Çakışma Yok"] * n_rows
    # Normal arıza/bakım düşümü dizileri (rutin kapalıysa varsayılanlarda kalır)
    ariza_sayisi = np.zeros(n_rows, dtype=np.int32)
    ariza_turbinler = [""] * n_rows
    ariza_dusum_arr = np.zeros(n_rows, dtype=np.float64)
    toplam_dusum_arr = np.zeros(n_rows, dtype=np.float64)
    net_tam_arr = brut_loss.copy()
    ariza_yontem_arr = ["Çakışma Yok"] * n_rows
    rutin_dokundu = np.zeros(n_rows, dtype=bool)

    if df_major is None:
        try:
            from repositories.major_downtime_repo import list_major_downtimes
            df_major = list_major_downtimes(include_archived=False)
        except Exception as exc:
            logger.warning("Majör duruşlar okunamadı; brüt değerler korunuyor: %s", exc)
            df_major = pd.DataFrame()

    major_by_plant = _prepare_major_index(df_major, now_dt=now_dt)
    # Rutin modu kapalıysa ve majör kayıt yoksa varsayılanlarla dön.
    # Rutin mod açıksa majör kaydı olmasa da rutin çakışmalar işlenir.
    routine_mode = bool(include_routine_faults) or (routine_events_by_plant is not None)
    if not major_by_plant and not routine_mode:
        out["major_aktif_turbin_sayisi"] = aktif_sayisi
        out["major_aktif_turbinler"] = aktif_turbinler
        out["major_potansiyel_mwh"] = major_pot_mwh_arr
        out["emre_amade_possible_mw"] = np.round(emre_amade_pos_arr, 2)
        out["major_cakisma_dusum_mwh"] = dusum_mwh_arr
        out["net_talimat_kayip_mwh"] = np.round(net_loss_arr, 2)
        out["major_hesap_yontemi"] = yontem_arr
        out["ariza_aktif_turbin_sayisi"] = ariza_sayisi
        out["ariza_aktif_turbinler"] = ariza_turbinler
        out["ariza_cakisma_dusum_mwh"] = ariza_dusum_arr
        out["toplam_cakisma_dusum_mwh"] = toplam_dusum_arr
        out["net_tam_talimat_kayip_mwh"] = np.round(net_loss_arr, 2)
        out["ariza_hesap_yontemi"] = ariza_yontem_arr
        return out

    # Sheet -> (plant_id, plant_capacity_mw) önbelleği
    sheet_names = out["sheet_name"].astype(str).to_numpy()
    sheet_map: Dict[str, Tuple[Optional[str], float]] = {}
    for sn in pd.unique(sheet_names):
        sheet_map[sn] = resolve_plant_identity(sn)

    # 1. Geçiş: Hangi satırların hangi majör kayıtlarla çakıştığını belirle ve
    # SCADA'dan okunacak minimum (plant_id -> turbines, min_ts, max_ts) kapsamını çıkar
    s_ns_arr = _series_to_ns(s_dt_s)
    e_ns_arr = _series_to_ns(e_dt_s)
    valid_dt_mask = s_dt_s.notna().to_numpy() & e_dt_s.notna().to_numpy()

    row_overlaps: Dict[int, Tuple[str, float, Dict[str, List[Tuple[int, int, Optional[float]]]]]] = {}
    routine_overlaps: Dict[int, Tuple[str, float, Dict[str, List[Tuple[int, int]]]]] = {}
    scada_requests: Dict[str, Tuple[set, int, int]] = {}

    # Normal arıza/bakım indeksi (rutin mod açıksa): verilen sözlükten ya da
    # ilgili santrallerin event.parquet dosyalarından tek seferde kurulur.
    routine_index: Dict[str, List[Dict[str, Any]]] = {}
    if routine_mode:
        if routine_events_by_plant is not None:
            try:
                for _rpid, _rdf in (routine_events_by_plant or {}).items():
                    _recs = _build_routine_recs(_rdf)
                    if _recs:
                        routine_index[str(_rpid)] = _recs
            except Exception as exc:
                logger.debug("Rutin event sözlüğü atlandı: %s", exc)
        else:
            try:
                _pids = sorted({pid for pid, _cap in sheet_map.values() if pid})
                if _pids and bool(valid_dt_mask.any()):
                    _gmin = pd.Timestamp(int(np.min(s_ns_arr[valid_dt_mask])))
                    _gmax = pd.Timestamp(int(np.max(e_ns_arr[valid_dt_mask])))
                    routine_index = _load_routine_fault_index(_pids, _gmin, _gmax)
            except Exception as exc:
                logger.debug("Rutin arıza indeksi atlandı: %s", exc)

    # Rutin kayıtları santral başına NumPy dizilerine çevir (vektörel eşleşme)
    routine_np: Dict[str, Tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    if routine_mode and routine_index:
        for _pid, _recs in routine_index.items():
            try:
                routine_np[str(_pid)] = (
                    np.array([int(r["start_ns"]) for r in _recs], dtype=np.int64),
                    np.array([int(r["end_ns"]) for r in _recs], dtype=np.int64),
                    np.array([str(r["turbine"]) for r in _recs], dtype=object),
                )
            except Exception:
                continue

    for i in range(n_rows):
        if not valid_dt_mask[i]:
            continue
        s_ns = int(s_ns_arr[i])
        e_ns = int(e_ns_arr[i])
        if e_ns <= s_ns:
            continue
        pid, plant_cap_mw = sheet_map.get(sheet_names[i], (None, 0.0))
        if not pid:
            continue
        # Bozuk end_dt koruması (parquet'teki 1900-kaymalı satırlar): geçerli
        # `talimat_suresi_saat` (0, 1.5] aralığındayken ve ham pencere
        # (sure_h + 0.25 sa) aşıyorsa çakışma penceresi gerçek dilime kırpılır.
        eff_e_ns = e_ns
        try:
            _sh = float(sure_arr[i])
        except (TypeError, ValueError):
            _sh = 0.0
        if np.isfinite(_sh) and 0.0 < _sh <= 1.5 and (e_ns - s_ns) > int((_sh + 0.25) * 3.6e12):
            eff_e_ns = s_ns + int(_sh * 3.6e12)

        by_turb: Dict[str, List[Tuple[int, int, Optional[float]]]] = {}
        for m in major_by_plant.get(pid, []):
            if m["start_ns"] < eff_e_ns and m["end_ns"] > s_ns:
                ov_s = max(s_ns, m["start_ns"])
                ov_e = min(eff_e_ns, m["end_ns"])
                if ov_e > ov_s:
                    by_turb.setdefault(m["turbine"], []).append((ov_s, ov_e, m["power_limit_kw"]))

        if by_turb:
            row_overlaps[i] = (pid, plant_cap_mw, by_turb)
            if use_scada:
                if pid not in scada_requests:
                    scada_requests[pid] = (set(by_turb.keys()), s_ns, eff_e_ns)
                else:
                    t_set, cur_min, cur_max = scada_requests[pid]
                    t_set.update(by_turb.keys())
                    scada_requests[pid] = (t_set, min(cur_min, s_ns), max(cur_max, eff_e_ns))

        # Normal arıza/bakım çakışması (majörden bağımsız; majör kapsamı 3. geçişte çıkarılır)
        # Vektörel ön eleme: santral kayıtları NumPy dizisindedir, yalnızca eşleşenler gezilir.
        if routine_mode and pid in routine_np:
            _rs, _re, _rt = routine_np[pid]
            try:
                idx_hit = np.flatnonzero((_rs < eff_e_ns) & (_re > s_ns))
            except Exception:
                idx_hit = np.array([], dtype=np.int64)
            if len(idx_hit):
                r_by_turb: Dict[str, List[Tuple[int, int]]] = {}
                for _j in idx_hit:
                    _rsj = int(_rs[_j])
                    _rej = int(_re[_j])
                    ov_s = s_ns if s_ns > _rsj else _rsj
                    ov_e = eff_e_ns if eff_e_ns < _rej else _rej
                    if ov_e > ov_s:
                        r_by_turb.setdefault(str(_rt[_j]), []).append((ov_s, ov_e))
                if r_by_turb:
                    routine_overlaps[i] = (pid, plant_cap_mw, r_by_turb)
                    if use_scada:
                        if pid not in scada_requests:
                            scada_requests[pid] = (set(r_by_turb.keys()), s_ns, eff_e_ns)
                        else:
                            t_set, cur_min, cur_max = scada_requests[pid]
                            t_set.update(r_by_turb.keys())
                            scada_requests[pid] = (t_set, min(cur_min, s_ns), max(cur_max, eff_e_ns))

    if not row_overlaps and not routine_overlaps:
        out["major_aktif_turbin_sayisi"] = aktif_sayisi
        out["major_aktif_turbinler"] = aktif_turbinler
        out["major_potansiyel_mwh"] = major_pot_mwh_arr
        out["emre_amade_possible_mw"] = np.round(emre_amade_pos_arr, 2)
        out["major_cakisma_dusum_mwh"] = dusum_mwh_arr
        out["net_talimat_kayip_mwh"] = np.round(net_loss_arr, 2)
        out["major_hesap_yontemi"] = yontem_arr
        out["ariza_aktif_turbin_sayisi"] = ariza_sayisi
        out["ariza_aktif_turbinler"] = ariza_turbinler
        out["ariza_cakisma_dusum_mwh"] = ariza_dusum_arr
        out["toplam_cakisma_dusum_mwh"] = toplam_dusum_arr
        out["net_tam_talimat_kayip_mwh"] = np.round(net_loss_arr, 2)
        out["ariza_hesap_yontemi"] = ariza_yontem_arr
        return out

    # 2. Geçiş: Çakışan türbinler için güç eğrilerini ve SCADA potansiyel güç serilerini tek seferde hazırla
    from services.major_downtime_service import _resolve_turbine_power_curve

    pc_cache: Dict[Tuple[str, str], Tuple[Optional[np.ndarray], Optional[np.ndarray], float]] = {}
    scada_pot_cache: Dict[Tuple[str, str], Tuple[np.ndarray, np.ndarray]] = {}
    _meta_by_plant: Dict[str, dict] = {}
    try:
        from loaders.metadata_loader import load_turbine_metadata as _lm, resolve_turbine_meta as _rtm
        from domain.operational_limits import resolve_reference_density as _rrd
        from calculators.atmospheric import normalize_wind_speed_iec as _nrm
    except Exception:
        _lm = _rtm = _rrd = _nrm = None

    def _turb_h_rho(_pid, _turb):
        try:
            if _pid not in _meta_by_plant:
                _meta_by_plant[_pid] = (_lm().get(_pid, {}) or {}) if _lm else {}
            _tm = (_rtm(_meta_by_plant[_pid], _turb) or {}) if _rtm else {}
            _h = float(_tm.get('total_hub_altitude_m', 550.0) or 550.0)
            _r = float((_rrd(_tm) or 1.225)) if _rrd else 1.225
            return _h, _r, _tm
        except Exception:
            return 550.0, 1.225, {}

    if use_scada:
        for pid, (t_set, min_ns, max_ns) in scada_requests.items():
            wind_map = _load_plant_scada_wind_batch(
                pid,
                sorted(t_set),
                pd.Timestamp(min_ns),
                pd.Timestamp(max_ns),
            )
            for turb in t_set:
                ws_c, pw_c, rated_kw = _resolve_turbine_power_curve(pid, turb)
                if not (rated_kw and rated_kw > 0):
                    # Eğri yoksa metadata anma gücü (uydurma 3450 yerine).
                    _, _, _tm0 = _turb_h_rho(pid, turb)
                    try:
                        rated_kw = float((_tm0 or {}).get('capacity_kw', 0) or 0)
                    except (TypeError, ValueError):
                        rated_kw = 0.0
                pc_cache[(pid, turb)] = (ws_c, pw_c, rated_kw)
                if turb in wind_map and ws_c is not None and pw_c is not None and len(ws_c) >= 2:
                    ts_arr = wind_map[turb][0]
                    ws_arr = wind_map[turb][1]
                    ta_arr = wind_map[turb][2] if len(wind_map[turb]) > 2 else np.full_like(ws_arr, np.nan, dtype=float)
                    _h, _r, _ = _turb_h_rho(pid, turb)
                    if _nrm is not None:
                        try:
                            _t_fill = np.where(np.isfinite(ta_arr), ta_arr, 15.0)
                            _w_eff = np.asarray(_nrm(ws_arr, _t_fill, hub_altitude_m=_h, rho_ref=_r), dtype=float)
                        except Exception:
                            _w_eff = ws_arr
                    else:
                        _w_eff = ws_arr
                    # Vektörel güç eğrisi interpolasyonu (kW, IEC-normal rüzgarla) — tek seferde!
                    pot_kw_arr = np.interp(np.nan_to_num(_w_eff, nan=0.0), ws_c, pw_c, left=0.0, right=0.0)
                    scada_pot_cache[(pid, turb)] = (ts_arr, pot_kw_arr)
    else:
        _need_pc = set()
        for _, (pid, _, by_turb) in row_overlaps.items():
            for turb in by_turb:
                _need_pc.add((pid, turb))
        for _, (pid, _, r_by_turb) in routine_overlaps.items():
            for turb in r_by_turb:
                _need_pc.add((pid, turb))
        for pid, turb in _need_pc:
            if (pid, turb) not in pc_cache:
                pc_cache[(pid, turb)] = _resolve_turbine_power_curve(pid, turb)

    # 3. Geçiş: Her çakışan satır için 2 kademeli düşümü hesapla
    for i, (pid, plant_cap_mw, by_turb) in row_overlaps.items():
        sure_h = float(sure_arr[i])
        g_pos_mw = float(gross_possible_mw[i]) if np.isfinite(gross_possible_mw[i]) and gross_possible_mw[i] > 0 else 0.0
        g_loss_mwh = float(brut_loss[i])
        # Eğer possible_power_mwh boşsa muhafazakar baz = g_loss_mwh / sure_h
        fallback_base_mw = g_pos_mw if g_pos_mw > 0 else (g_loss_mwh / max(sure_h, 1e-6))

        used_scada = False
        used_ratio = False
        row_major_pot_mwh = 0.0
        turbs_sorted = sorted(by_turb.keys())

        for turb in turbs_sorted:
            merged_ivs = _merge_intervals_ns(by_turb[turb])
            _, _, rated_kw = pc_cache.get((pid, turb), (None, None, 0.0))
            turb_mw = max(0.1, rated_kw / 1000.0)
            cap_share = min(1.0, turb_mw / plant_cap_mw) if plant_cap_mw > 0 else 0.0

            sc_pair = scada_pot_cache.get((pid, turb))

            for ov_s, ov_e, lim_kw in merged_ivs:
                ov_h = (ov_e - ov_s) / 3.6e12  # nanosecond -> hour
                if ov_h <= 0:
                    continue
                ov_frac = min(1.0, ov_h / max(sure_h, 1e-6))

                # Kademe 1: SCADA + Güç Eğrisi
                got_scada = False
                if sc_pair is not None:
                    ts_arr, pot_kw_arr = sc_pair
                    idx_l = int(np.searchsorted(ts_arr, ov_s, side="left"))
                    idx_r = int(np.searchsorted(ts_arr, ov_e, side="left"))
                    if idx_r > idx_l:
                        slice_kw = pot_kw_arr[idx_l:idx_r]
                        if lim_kw is not None:
                            lost_kw = np.clip(slice_kw - lim_kw, 0.0, None)
                        else:
                            lost_kw = np.clip(slice_kw, 0.0, None)
                        mean_lost_mw = float(np.mean(lost_kw)) / 1000.0
                        row_major_pot_mwh += mean_lost_mw * ov_h
                        used_scada = True
                        got_scada = True

                # Kademe 2: Kurulu Güç (MW) Ağırlıklı Oran-Orantı
                if not got_scada:
                    if lim_kw is not None:
                        derate_frac = max(0.0, 1.0 - (lim_kw / 1000.0) / turb_mw)
                    else:
                        derate_frac = 1.0
                    row_major_pot_mwh += (fallback_base_mw * cap_share * derate_frac) * (sure_h * ov_frac)
                    used_ratio = True

        # Fiziksel tavan: majör türbin potansiyeli santral brüt potansiyelini aşamaz
        if g_pos_mw > 0:
            max_possible_energy = g_pos_mw * sure_h
            row_major_pot_mwh = min(row_major_pot_mwh, max_possible_energy)
            major_avg_mw = row_major_pot_mwh / max(sure_h, 1e-6)
            emre_amade_pos_arr[i] = max(0.0, g_pos_mw - major_avg_mw)

        aktif_sayisi[i] = len(turbs_sorted)
        aktif_turbinler[i] = ", ".join(turbs_sorted)
        major_pot_mwh_arr[i] = round(row_major_pot_mwh, 2)

        if g_loss_mwh > 0:
            dusum = min(g_loss_mwh, row_major_pot_mwh)
            dusum_mwh_arr[i] = round(dusum, 2)
            net_loss_arr[i] = round(max(0.0, g_loss_mwh - dusum), 2)
        else:
            dusum_mwh_arr[i] = 0.0
            net_loss_arr[i] = 0.0

        if used_scada and used_ratio:
            yontem_arr[i] = "SCADA + MW Oranı"
        elif used_scada:
            yontem_arr[i] = "SCADA"
        elif used_ratio:
            yontem_arr[i] = "MW Oranı"

    # 3b. Geçiş: Normal arıza/bakım düşümü (majör kapsamı çıkarılmış, çift-düşümsüz)
    for i, (pid, plant_cap_mw, r_by_turb) in routine_overlaps.items():
        sure_h = float(sure_arr[i])
        g_pos_mw = float(gross_possible_mw[i]) if np.isfinite(gross_possible_mw[i]) and gross_possible_mw[i] > 0 else 0.0
        g_loss_mwh = float(brut_loss[i])
        fallback_base_mw = g_pos_mw if g_pos_mw > 0 else (g_loss_mwh / max(sure_h, 1e-6))
        _base_major = row_overlaps.get(i)
        _major_bt = _base_major[2] if _base_major else {}
        dusum_major = float(dusum_mwh_arr[i])

        r_used_scada = False
        r_used_ratio = False
        row_routine_pot_mwh = 0.0
        r_turbs = []
        for turb in sorted(r_by_turb.keys()):
            merged_r = _merge_intervals_ns([(s, e, None) for s, e in r_by_turb[turb]])
            m_merged = _merge_intervals_ns(_major_bt.get(turb, []))
            free = _subtract_intervals_ns(
                [(s, e) for s, e, _ in merged_r],
                [(s, e) for s, e, _ in m_merged],
            )
            if not free:
                continue
            _, _, rated_kw = pc_cache.get((pid, turb), (None, None, 0.0))
            turb_mw = max(0.1, rated_kw / 1000.0)
            cap_share = min(1.0, turb_mw / plant_cap_mw) if plant_cap_mw > 0 else 0.0
            sc_pair = scada_pot_cache.get((pid, turb))
            for ov_s, ov_e in free:
                ov_h = (ov_e - ov_s) / 3.6e12  # nanosecond -> hour
                if ov_h <= 0:
                    continue
                ov_frac = min(1.0, ov_h / max(sure_h, 1e-6))
                got_scada = False
                if sc_pair is not None:
                    ts_arr, pot_kw_arr = sc_pair
                    idx_l = int(np.searchsorted(ts_arr, ov_s, side="left"))
                    idx_r = int(np.searchsorted(ts_arr, ov_e, side="left"))
                    if idx_r > idx_l:
                        slice_kw = pot_kw_arr[idx_l:idx_r]
                        mean_lost_mw = float(np.mean(np.clip(slice_kw, 0.0, None))) / 1000.0
                        row_routine_pot_mwh += mean_lost_mw * ov_h
                        r_used_scada = True
                        got_scada = True
                if not got_scada:
                    row_routine_pot_mwh += (fallback_base_mw * cap_share * 1.0) * (sure_h * ov_frac)
                    r_used_ratio = True
            r_turbs.append(turb)

        kalan = max(0.0, g_loss_mwh - dusum_major)
        ariza_raw = min(kalan, row_routine_pot_mwh)
        ariza_sayisi[i] = len(r_turbs)
        ariza_turbinler[i] = ", ".join(sorted(r_turbs))
        ariza_dusum_arr[i] = round(ariza_raw, 2)
        rutin_dokundu[i] = True
        if r_used_scada and r_used_ratio:
            ariza_yontem_arr[i] = "SCADA + MW Oranı"
        elif r_used_scada:
            ariza_yontem_arr[i] = "SCADA"
        elif r_used_ratio:
            ariza_yontem_arr[i] = "MW Oranı"
        net_tam_arr[i] = round(max(0.0, g_loss_mwh - dusum_major - ariza_raw), 2)

    toplam_dusum_arr = np.round(dusum_mwh_arr + ariza_dusum_arr, 2)
    net_tam_arr = np.where(rutin_dokundu, np.round(net_tam_arr, 2), np.round(net_loss_arr, 2))

    out["major_aktif_turbin_sayisi"] = aktif_sayisi
    out["major_aktif_turbinler"] = aktif_turbinler
    out["major_potansiyel_mwh"] = major_pot_mwh_arr
    out["emre_amade_possible_mw"] = np.round(emre_amade_pos_arr, 2)
    out["major_cakisma_dusum_mwh"] = dusum_mwh_arr
    out["net_talimat_kayip_mwh"] = np.round(net_loss_arr, 2)
    out["major_hesap_yontemi"] = yontem_arr
    out["ariza_aktif_turbin_sayisi"] = ariza_sayisi
    out["ariza_aktif_turbinler"] = ariza_turbinler
    out["ariza_cakisma_dusum_mwh"] = ariza_dusum_arr
    out["toplam_cakisma_dusum_mwh"] = toplam_dusum_arr
    out["net_tam_talimat_kayip_mwh"] = net_tam_arr
    out["ariza_hesap_yontemi"] = ariza_yontem_arr
    return out


def preview_single_interval_major_overlap(
    santral_adi: str,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
    talimat_turu: str,
    possible_mwh: float,
    kgup_mwh: float,
    talimat_mwh: float,
    osos_mwh: float,
    sure_saat: float,
    brut_kayip_mwh: float,
) -> Dict[str, Any]:
    """
    `7_Talimat_Girisleri.py` formundaki tek bir canlı kayıt için aktif majör çakışma önizlemesi döner.
    Not: parametre adları `add_curtailment_entry` ile birebir `_mwh` sözlüşmesindedir;
    1 saatlik dilimde MW seviyesi sayısal olarak dilim enerjisine eşittir, o yüzden
    önizleme ve kayıt aynı sayıyı saklar (sayısal davranış değişmez).
    """
    sample = pd.DataFrame([{
        "sheet_name": str(santral_adi).strip(),
        "start_dt": pd.to_datetime(start_dt),
        "end_dt": pd.to_datetime(end_dt),
        "talimat_turu": str(talimat_turu),
        "possible_power_mwh": float(possible_mwh),
        "kgup_mwh": float(kgup_mwh),
        "yat_talimati_mwh": float(talimat_mwh),
        "osos_uretim_mwh": float(osos_mwh),
        "talimat_suresi_saat": float(sure_saat),
        "saatlik_kayip_mwh": float(brut_kayip_mwh),
    }])
    rec = reconcile_curtailment_with_major_downtimes(sample, use_scada=True).iloc[0]
    return {
        "aktif_turbin_sayisi": int(rec["major_aktif_turbin_sayisi"]),
        "aktif_turbinler": str(rec["major_aktif_turbinler"]),
        "major_potansiyel_mwh": float(rec["major_potansiyel_mwh"]),
        "emre_amade_possible_mw": float(rec["emre_amade_possible_mw"]) if pd.notna(rec["emre_amade_possible_mw"]) else float(possible_mwh),
        "major_cakisma_dusum_mwh": float(rec["major_cakisma_dusum_mwh"]),
        "net_talimat_kayip_mwh": float(rec["net_talimat_kayip_mwh"]),
        "yontem": str(rec["major_hesap_yontemi"]),
    }


def _is_hydro_sheet(sheet_name: Any, plant_id: Optional[str]) -> bool:
    """HES/Aksu/YAHES eleme (anomali dedektörü yalnızca rüzgâr santrallerine bakar)."""
    _s = _ascii_fold(sheet_name)
    _p = _ascii_fold(plant_id)
    return any(k in _s or k in _p for k in ("hes", "hpp", "hidro"))


def detect_curtailment_capacity_anomalies(df_curt: pd.DataFrame) -> pd.DataFrame:
    """Kurulu gücü aşan şüpheli talimat satırlarını özetler (veri değiştirilmez).

    Kurulu gücü bilinen rüzgâr santrallerinde
    `saatlik_kayip_mwh > cap_mw * max(sure_saat, 1.0) * 1.15` koşulunu aşan
    satırlar (örn. kWh->MWh birim hatası) uyarı için döndürülür.
    Tamamen vektörel: kimlik/cap çözümü benzersiz `sheet_name` başına 1 kez.
    """
    cols = ["sheet_name", "plant_id", "start_dt", "saatlik_kayip_mwh",
            "talimat_suresi_saat", "cap_mw", "esik_mwh"]
    if df_curt is None or getattr(df_curt, "empty", True):
        return pd.DataFrame(columns=cols)
    try:
        n = len(df_curt)
        if "saatlik_kayip_mwh" in df_curt.columns:
            loss = pd.to_numeric(df_curt["saatlik_kayip_mwh"], errors="coerce").to_numpy(dtype=float)
        else:
            loss = np.zeros(n, dtype=float)

        if "sheet_name" in df_curt.columns:
            _raw_sh = df_curt["sheet_name"]
        else:
            _raw_sh = pd.Series([""] * n, index=df_curt.index)

        def _canon_sheet(v):
            try:
                return str(v or "")
            except Exception:
                return ""

        sheets = np.array([_canon_sheet(v) for v in _raw_sh.to_numpy()], dtype=object)
        cap_map: Dict[str, float] = {}
        pid_map: Dict[str, Optional[str]] = {}
        hyd_map: Dict[str, bool] = {}
        for _s in pd.unique(sheets):
            try:
                _pid, _cap = resolve_plant_identity(_s)
            except Exception:
                _pid, _cap = None, 0.0
            try:
                _cap = float(_cap or 0)
            except (TypeError, ValueError):
                _cap = 0.0
            cap_map[_s] = _cap
            pid_map[_s] = _pid
            try:
                hyd_map[_s] = bool(_is_hydro_sheet(_s, _pid))
            except Exception:
                hyd_map[_s] = False
        caps = np.array([cap_map[_s] for _s in sheets], dtype=float)
        has_pid = np.array([pid_map[_s] is not None for _s in sheets], dtype=bool)
        is_hyd = np.array([hyd_map[_s] for _s in sheets], dtype=bool)

        if "talimat_suresi_saat" in df_curt.columns:
            sure = pd.to_numeric(df_curt["talimat_suresi_saat"], errors="coerce").to_numpy(dtype=float)
        else:
            sure = np.zeros(n, dtype=float)
        _bad = (~np.isfinite(sure)) | (sure <= 0)
        if bool(_bad.any()):
            if "start_dt" in df_curt.columns and "end_dt" in df_curt.columns:
                _s_dt = pd.to_datetime(df_curt["start_dt"], errors="coerce")
                _e_dt = pd.to_datetime(df_curt["end_dt"], errors="coerce")
                try:
                    _calc = ((_e_dt - _s_dt).dt.total_seconds().to_numpy(dtype=float)) / 3600.0
                except Exception:
                    _calc = np.full(n, np.nan)
                _good_calc = np.isfinite(_calc) & (_calc > 0)
                _use = _bad & _good_calc
                if bool(_use.any()):
                    sure = sure.copy()
                    sure[_use] = _calc[_use]
            sure = np.where(np.isfinite(sure) & (sure > 0), sure, 1.0)

        esik = caps * np.maximum(sure, 1.0) * 1.15
        hit = (
            np.isfinite(loss) & (loss > 0)
            & has_pid & np.isfinite(caps) & (caps > 0) & (~is_hyd)
            & (loss > esik)
        )
        if "start_dt" in df_curt.columns:
            _start_all = pd.to_datetime(df_curt["start_dt"], errors="coerce")
        else:
            _start_all = pd.Series(pd.NaT, index=df_curt.index)

        rows = []
        for _i in np.flatnonzero(hit):
            _s = sheets[_i]
            rows.append({
                "sheet_name": _s,
                "plant_id": pid_map[_s],
                "start_dt": _start_all.iloc[_i],
                "saatlik_kayip_mwh": float(loss[_i]),
                "talimat_suresi_saat": round(float(sure[_i]), 2),
                "cap_mw": round(float(caps[_i]), 2),
                "esik_mwh": round(float(esik[_i]), 2),
            })
        return pd.DataFrame(rows, columns=cols)
    except Exception as exc:
        logger.debug("Anomali taramasi atlandi: %s", exc)
        return pd.DataFrame(columns=cols)


# Santral-bazlı artımlı uzlaştırma önbelleği (RAM + opsiyonel disk Parquet):
# - Sunucu restartında diskten ~55 ms'de yüklenir (10 santral SCADA taraması sıfır).
# - 1 santrale yeni YAT/Majör kaydı girildiğinde yalnızca değişen santral yeniden
#   hesaplanır; kalan 10 santral RAM/diskten anında döner.
_PER_PLANT_RECONCILED_CACHE: Dict[str, Tuple[tuple, pd.DataFrame]] = {}
_YAT_DISK_CACHE_VER = 1


def clear_reconciler_plant_cache() -> None:
    _PER_PLANT_RECONCILED_CACHE.clear()


def _reconciler_stat_sig(path: Optional[str]) -> Tuple[int, int]:
    if not path or not os.path.exists(path):
        return (0, 0)
    try:
        st_r = os.stat(path)
        return (int(st_r.st_mtime_ns), int(st_r.st_size))
    except OSError:
        return (0, 0)


def _reconciler_shared_pc_sig() -> Tuple:
    try:
        from config.data_paths import oku_ortak as _dp_o
        return tuple(
            _reconciler_stat_sig(str(_dp_o(fname)))
            for fname in ("power_curves.parquet", "pc_mapping.parquet", "turbine_metadata.json")
        )
    except Exception:
        return ()


def _major_sig_from_df(df_major_sub: Optional[pd.DataFrame]) -> str:
    """Tek santralin majör duruş satırlarından hızlı içerik imzası (daily_summary_builder import'u yok)."""
    import hashlib
    if df_major_sub is None or df_major_sub.empty:
        return "empty"
    cols = [
        c for c in (
            "id", "plant_id", "turbine", "start_ts", "end_ts", "is_ongoing",
            "event_type", "power_limit_kw", "manual_lost_kwh", "computed_lost_kwh",
            "status", "updated_at",
        )
        if c in df_major_sub.columns
    ]
    h = hashlib.sha1()
    has_ongoing = False
    if "is_ongoing" in df_major_sub.columns:
        try:
            has_ongoing = bool((pd.to_numeric(df_major_sub["is_ongoing"], errors="coerce").fillna(0) == 1).any())
        except Exception:
            has_ongoing = False
    for row in df_major_sub[cols].itertuples(index=False, name=None):
        h.update(repr(row).encode("utf-8"))
    if has_ongoing:
        h.update(datetime.date.today().isoformat().encode("utf-8"))
    return h.hexdigest()[:12]


def _reconciler_plant_input_sig(
    sheet_name: str,
    grp: pd.DataFrame,
    major_db_path: str,
    pc_sig: Tuple,
    df_major_plant: Optional[pd.DataFrame] = None,
) -> tuple:
    import hashlib
    pid, cap = resolve_plant_identity(sheet_name)
    # 1. Bu santralin talimat satırlarının kararlı içerik hash'i
    h = hashlib.sha1()
    sig_cols = [
        c for c in (
            "sheet_name", "start_dt", "end_dt", "talimat_turu",
            "possible_power_mwh", "possıble_power_mwh", "kgup_mwh",
            "yat_talimati_mwh", "enerji_ticaret_curtailment_mwh",
            "osos_uretim_mwh", "talimat_suresi_saat", "saatlik_kayip_mwh",
        )
        if c in grp.columns
    ]
    for row in grp[sig_cols].itertuples(index=False, name=None):
        h.update(repr(row).encode("utf-8"))
    rows_hash = h.hexdigest()[:16]

    # 2. Yalnızca bu santralin majör duruş imzası (önden tek sefer okunmuş df_major'dan)
    if df_major_plant is not None:
        maj_sig = _major_sig_from_df(df_major_plant)
    else:
        maj_sig = (_reconciler_stat_sig(major_db_path), _reconciler_stat_sig(major_db_path + "-wal"))

    # 3. Yalnızca bu santralin event & SCADA mtime imzaları
    ev_sig = (0, 0)
    sc_sig = (0, 0)
    imp_sig = (0, 0)
    if pid:
        try:
            from config.data_paths import oku_event, oku_scada, oku_imputed
            ev_sig = _reconciler_stat_sig(str(oku_event(pid)))
            sc_sig = _reconciler_stat_sig(str(oku_scada(pid)))
            imp_sig = _reconciler_stat_sig(str(oku_imputed(pid)))
        except Exception:
            pass
    return (
        _YAT_DISK_CACHE_VER,
        _ascii_fold(sheet_name),
        pid,
        round(float(cap or 0.0), 2),
        rows_hash,
        maj_sig,
        ev_sig,
        sc_sig,
        imp_sig,
        pc_sig,
    )


def _disk_cache_slug(key_id: str) -> str:
    import hashlib
    safe = "".join(ch if ch.isalnum() else "_" for ch in key_id).strip("_")[:40]
    digest = hashlib.sha1(key_id.encode("utf-8")).hexdigest()[:8]
    return f"{safe}_{digest}"


def _try_load_plant_reconciled_disk(cache_dir: str, key_id: str, sig: tuple, expected_len: int) -> Optional[pd.DataFrame]:
    import json
    try:
        slug = _disk_cache_slug(key_id)
        meta_p = os.path.join(cache_dir, f"{slug}.meta.json")
        pq_p = os.path.join(cache_dir, f"{slug}.parquet")
        if not (os.path.exists(meta_p) and os.path.exists(pq_p)):
            return None
        with open(meta_p, "r", encoding="utf-8") as f:
            meta = json.load(f)
        if meta.get("sig") != json.loads(json.dumps(sig, default=str)) or int(meta.get("rows", -1)) != expected_len:
            return None
        df_d = pd.read_parquet(pq_p, use_threads=False)
        if len(df_d) != expected_len:
            return None
        for c in ("start_dt", "end_dt"):
            if c in df_d.columns:
                df_d[c] = pd.to_datetime(df_d[c], errors="coerce")
        return df_d
    except Exception:
        return None


def _try_save_plant_reconciled_disk(cache_dir: str, key_id: str, sig: tuple, df_part: pd.DataFrame) -> None:
    import json
    try:
        os.makedirs(cache_dir, exist_ok=True)
        slug = _disk_cache_slug(key_id)
        meta_p = os.path.join(cache_dir, f"{slug}.meta.json")
        pq_p = os.path.join(cache_dir, f"{slug}.parquet")
        tmp_pq = f"{pq_p}.{os.getpid()}.tmp"
        tmp_meta = f"{meta_p}.{os.getpid()}.tmp"
        df_part.to_parquet(tmp_pq, index=False)
        os.replace(tmp_pq, pq_p)
        payload = {"ver": _YAT_DISK_CACHE_VER, "rows": int(len(df_part)), "sig": json.loads(json.dumps(sig, default=str))}
        with open(tmp_meta, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp_meta, meta_p)
    except Exception:
        pass


def reconcile_curtailment_incremental(
    df_c: pd.DataFrame,
    major_db_path: str = "",
    use_scada: bool = True,
    include_routine_faults: bool = True,
    disk_cache_dir: Optional[str] = None,
) -> pd.DataFrame:
    """Santral-bazlı RAM + disk önbellekli uzlaştırma: satır sırası ve sayılar tam uzlaştırma ile birebir aynıdır."""
    if df_c is None or df_c.empty or "sheet_name" not in df_c.columns:
        return reconcile_curtailment_with_major_downtimes(
            df_c, use_scada=use_scada, include_routine_faults=include_routine_faults
        )
    if not major_db_path:
        try:
            from config.data_paths import oku_ortak as _dp_o
            major_db_path = str(_dp_o("major_downtimes.db"))
        except Exception:
            major_db_path = ""

    # Majör duruşları 11 kez yerine TEK SEFERDE oku ve santral bazında ayır
    df_major_all = pd.DataFrame()
    major_by_pid_df: Dict[str, pd.DataFrame] = {}
    try:
        from repositories.major_downtime_repo import list_major_downtimes
        df_major_all = list_major_downtimes(include_archived=False)
        if df_major_all is not None and not df_major_all.empty and "plant_id" in df_major_all.columns:
            for _mpid, _mgrp in df_major_all.groupby(df_major_all["plant_id"].astype(str).str.strip(), sort=False):
                major_by_pid_df[str(_mpid)] = _mgrp
    except Exception as exc:
        logger.debug("Artımlı uzlaştırmada majör toplu okuma atlandı: %s", exc)
        df_major_all = pd.DataFrame()

    pc_sig = _reconciler_shared_pc_sig()
    df_work = df_c.reset_index(drop=True)
    parts: List[pd.DataFrame] = []
    for sh_val, grp in df_work.groupby("sheet_name", sort=False, dropna=False):
        sh_str = str(sh_val or "")
        pid, _ = resolve_plant_identity(sh_str)
        df_maj_p = major_by_pid_df.get(str(pid), pd.DataFrame()) if pid else pd.DataFrame()
        key_id = f"{_ascii_fold(sh_str)}|{int(bool(use_scada))}|{int(bool(include_routine_faults))}"
        sig = _reconciler_plant_input_sig(sh_str, grp, major_db_path, pc_sig, df_major_plant=df_maj_p)

        ent = _PER_PLANT_RECONCILED_CACHE.get(key_id)
        if ent is not None and ent[0] == sig and len(ent[1]) == len(grp):
            rec_part = ent[1].copy()
        else:
            disk_hit = (
                _try_load_plant_reconciled_disk(disk_cache_dir, key_id, sig, len(grp))
                if disk_cache_dir else None
            )
            if disk_hit is not None:
                _PER_PLANT_RECONCILED_CACHE[key_id] = (sig, disk_hit)
                rec_part = disk_hit.copy()
            else:
                rec_part = reconcile_curtailment_with_major_downtimes(
                    grp,
                    df_major=df_maj_p,
                    use_scada=use_scada,
                    include_routine_faults=include_routine_faults,
                )
                _PER_PLANT_RECONCILED_CACHE[key_id] = (sig, rec_part)
                if disk_cache_dir:
                    _try_save_plant_reconciled_disk(disk_cache_dir, key_id, sig, rec_part)
                rec_part = rec_part.copy()
        rec_part.index = grp.index
        parts.append(rec_part)

    if not parts:
        return reconcile_curtailment_with_major_downtimes(
            df_c, df_major=df_major_all, use_scada=use_scada, include_routine_faults=include_routine_faults
        )
    return pd.concat(parts, axis=0).sort_index().reset_index(drop=True)


@safe_cache_data(show_spinner=False, max_entries=4)
def load_reconciled_curtailment_cached(
    curtailment_path: str,
    curtailment_mtime: float,
    major_db_path: str,
    major_db_mtime: float,
    event_mtimes_sig: str = "",
) -> pd.DataFrame:
    """
    `curtailment_intervals.parquet`, `major_downtimes.db` ve ilgili rüzgâr
    santrallerinin `event.parquet` dosya zaman damgalarıyla önbelleklenmiş
    2 kademeli çakışma uzlaştırması (~0 ms RAM hit / ~55 ms disk hit).
    Sunucu yeniden başlasa bile disk önbelleğinden milisaniyede yüklenir;
    tek santral değiştiğinde yalnızca o santral yeniden hesaplanır.
    """
    del curtailment_mtime, major_db_mtime, event_mtimes_sig  # cache invalidation keys
    if not os.path.exists(curtailment_path):
        return pd.DataFrame()
    df_c = pd.read_parquet(curtailment_path, use_threads=False)
    df_c["start_dt"] = pd.to_datetime(df_c["start_dt"], errors="coerce")
    df_c["end_dt"] = pd.to_datetime(df_c["end_dt"], errors="coerce")
    disk_dir = os.path.join(os.path.dirname(os.path.abspath(curtailment_path)), ".yat_reconciled_cache")
    return reconcile_curtailment_incremental(
        df_c,
        major_db_path=major_db_path,
        use_scada=True,
        include_routine_faults=True,
        disk_cache_dir=disk_dir,
    )
