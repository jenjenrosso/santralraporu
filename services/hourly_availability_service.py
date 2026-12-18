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

import numpy as np
import pandas as pd

from calculators.hourly_availability import (
    compute_hourly_availability,
    decompose_gop_forecast_error,
    merge_hourly_with_gop,
)
from config.data_paths import oku_daily, oku_event, oku_ortak, oku_scada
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
    curt_intervals = []
    if not include_yat_as_downtime:
        try:
            from loaders.metadata_loader import load_curtailment_intervals

            curt_intervals = load_curtailment_intervals(plant_id)
        except Exception:
            curt_intervals = []
    df_act = compute_hourly_availability(
        df_event=df_ev,
        total_turbines=total_turbines,
        start_date=start_date,
        end_date=end_date,
        include_yat_as_downtime=include_yat_as_downtime,
        curt_intervals=curt_intervals,
    )
    df_merged = merge_hourly_with_gop(
        df_actual=df_act,
        df_gop=df_gop,
        total_turbines=total_turbines,
        fallback_gop_turbines=fallback_gop_turbines,
    )
    return df_merged, total_turbines


def load_curtailment_intervals_for_window(
    plant_id: str,
    start_date: datetime.date,
    end_date: datetime.date,
    merge_gap_seconds: int = 65,
) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """Seçili santral ve tarih penceresindeki resmi YAT/kısıntı aralıklarını döndürür.

    Bitişik veya `:59 -> :00` (<= 65 sn) ardışık saat dilimleri grafik performansı ve
    görsel temizlik için tek sürekli bant halinde birleştirilir.
    """
    try:
        from loaders.metadata_loader import load_curtailment_intervals

        raw_ivs = load_curtailment_intervals(plant_id) or []
    except Exception:
        return []

    t0 = pd.Timestamp(datetime.datetime.combine(start_date, datetime.time(0, 0, 0)))
    t1_excl = pd.Timestamp(datetime.datetime.combine(end_date, datetime.time(0, 0, 0))) + pd.Timedelta(days=1)

    clipped: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    for iv_s, iv_e in raw_ivs:
        try:
            ts_s = pd.Timestamp(iv_s)
            ts_e = pd.Timestamp(iv_e)
            if pd.isna(ts_s) or pd.isna(ts_e):
                continue
            if ts_s.tzinfo is not None:
                ts_s = ts_s.tz_localize(None)
            if ts_e.tzinfo is not None:
                ts_e = ts_e.tz_localize(None)
            # 13:00 -> 13:59 (59 dk) kayıtları görselde tam saati kaplasın
            if ts_s.minute == 0 and ts_e.minute == 59 and (ts_e - ts_s) == pd.Timedelta(minutes=59):
                ts_e = ts_e + pd.Timedelta(minutes=1)
            if ts_e <= t0 or ts_s >= t1_excl or ts_e <= ts_s:
                continue
            clipped.append((max(ts_s, t0), min(ts_e, t1_excl)))
        except Exception:
            continue

    if not clipped:
        return []

    clipped.sort(key=lambda pair: pair[0])
    gap_td = pd.Timedelta(seconds=max(0, int(merge_gap_seconds)))
    merged: list[tuple[pd.Timestamp, pd.Timestamp]] = [clipped[0]]
    for s_cur, e_cur in clipped[1:]:
        prev_s, prev_e = merged[-1]
        if s_cur <= prev_e + gap_td:
            merged[-1] = (prev_s, max(prev_e, e_cur))
        else:
            merged.append((s_cur, e_cur))
    return merged


def build_hourly_gantt_events_for_window(
    plant_id: str,
    start_date: datetime.date,
    end_date: datetime.date,
    include_yat_as_downtime: bool = False,
    min_duration_min: float = 15.0,
    max_events: int = 800,
    excl_ranges: Optional[list[tuple[str, str]]] = None,
) -> Tuple[pd.DataFrame, Dict[str, object]]:
    """Seçili santral ve pencere için türbin bazlı arıza/duruş Gantt verisini üretir.

    - Mevcut önbellekli `_load_plant_events_for_hourly_cached` çıktısını yeniden kullanır (sıfır ek disk I/O).
    - Saatlik EA grafiğiyle birebir aynı YAT koruması ve hariç tutma aralıklarını uygular.
    - Tarayıcı RAM koruması için `min_duration_min` (Majör hariç) ve `max_events` tavanı uygular.
    """
    empty_cols = [
        "Türbin",
        "Start_DT",
        "End_DT",
        "Süre (dk)",
        "Süre (sa)",
        "Grup",
        "Olay Kodu",
        "Açıklama",
    ]
    meta: Dict[str, object] = {
        "total_matched": 0,
        "shown": 0,
        "truncated": False,
        "t0": pd.Timestamp(datetime.datetime.combine(start_date, datetime.time(0, 0, 0))),
        "t1": pd.Timestamp(datetime.datetime.combine(end_date, datetime.time(0, 0, 0))) + pd.Timedelta(days=1),
    }

    ev_path = str(oku_event(plant_id))
    maj_db = str(oku_ortak("major_downtimes.db"))
    df_ev = _load_plant_events_for_hourly_cached(
        plant_id=plant_id,
        event_path=ev_path,
        event_mtime_ns=_file_mtime_ns(ev_path),
        major_db_mtime_ns=_file_mtime_ns(maj_db),
        major_wal_mtime_ns=_file_mtime_ns(maj_db + "-wal"),
    )
    if df_ev is None or df_ev.empty:
        return pd.DataFrame(columns=empty_cols), meta

    s_col = next((c for c in ("Time from", "Start_Time", "start_dt") if c in df_ev.columns), None)
    e_col = next((c for c in ("Time to", "End_Time", "end_dt") if c in df_ev.columns), None)
    t_col = next((c for c in ("Turbine", "turbine") if c in df_ev.columns), None)
    if not (s_col and e_col and t_col):
        return pd.DataFrame(columns=empty_cols), meta

    t0: pd.Timestamp = meta["t0"]  # type: ignore[assignment]
    t1: pd.Timestamp = meta["t1"]  # type: ignore[assignment]

    ev = df_ev.copy()
    s_dt = pd.to_datetime(ev[s_col], errors="coerce")
    e_dt = pd.to_datetime(ev[e_col], errors="coerce")
    valid = s_dt.notna() & e_dt.notna() & (e_dt > s_dt) & (s_dt < t1) & (e_dt > t0)
    ev = ev.loc[valid].copy()
    if ev.empty:
        return pd.DataFrame(columns=empty_cols), meta

    s_dt = pd.to_datetime(ev[s_col])
    e_dt = pd.to_datetime(ev[e_col])
    if s_dt.dt.tz is not None:
        s_dt = s_dt.dt.tz_localize(None)
    if e_dt.dt.tz is not None:
        e_dt = e_dt.dt.tz_localize(None)

    # Majör duruş maskesi
    if "Is_Major_Override" in ev.columns:
        is_maj = ev["Is_Major_Override"].fillna(False).astype(bool).to_numpy()
    elif "Category" in ev.columns:
        is_maj = ev["Category"].fillna("").astype(str).str.lower().str.contains("majör|major", regex=True).to_numpy()
    else:
        is_maj = np.zeros(len(ev), dtype=bool)

    # YAT maskesi (explicit + resmi YAT penceresi içi bağlamsal)
    try:
        from domain.enums import is_yat_dispatch_event_mask

        is_yat = is_yat_dispatch_event_mask(ev)
    except Exception:
        is_yat = np.zeros(len(ev), dtype=bool)

    if not include_yat_as_downtime:
        from calculators.hourly_availability import _is_contextual_yat_candidate_mask

        keep = ~is_yat
        curt_ivs = load_curtailment_intervals_for_window(plant_id, start_date, end_date)
        if curt_ivs and keep.any():
            ctx_cand = _is_contextual_yat_candidate_mask(ev) & (~is_maj) & keep
            if ctx_cand.any():
                s_np = s_dt.to_numpy()
                e_np = e_dt.to_numpy()
                in_curt = np.zeros(len(ev), dtype=bool)
                for cs, ce in curt_ivs:
                    in_curt |= (s_np < ce.to_datetime64()) & (e_np > cs.to_datetime64())
                keep &= ~(ctx_cand & in_curt)
        ev = ev.loc[keep].copy()
        s_dt = s_dt.loc[keep]
        e_dt = e_dt.loc[keep]
        is_maj = is_maj[keep]
        is_yat = is_yat[keep]

    if ev.empty:
        return pd.DataFrame(columns=empty_cols), meta

    # Pencere sınırlarına kırp
    s_clip = s_dt.clip(lower=t0)
    e_clip = e_dt.clip(upper=t1)
    ok_span = e_clip > s_clip
    if not ok_span.any():
        return pd.DataFrame(columns=empty_cols), meta

    ev = ev.loc[ok_span].copy()
    s_clip = s_clip.loc[ok_span]
    e_clip = e_clip.loc[ok_span]
    is_maj = is_maj[ok_span.to_numpy()]
    is_yat = is_yat[ok_span.to_numpy()]

    # Kullanıcının hariç tuttuğu aralıklara tamamen düşen olayları gizle
    if excl_ranges:
        s_np = s_clip.to_numpy()
        e_np = e_clip.to_numpy()
        drop_ex = np.zeros(len(ev), dtype=bool)
        for ex_s_iso, ex_e_iso in excl_ranges:
            ex_s = pd.to_datetime(ex_s_iso, errors="coerce")
            ex_e = pd.to_datetime(ex_e_iso, errors="coerce")
            if pd.notna(ex_s) and pd.notna(ex_e):
                drop_ex |= (s_np >= ex_s.to_datetime64()) & (e_np <= ex_e.to_datetime64()) & (~is_maj)
        if drop_ex.any():
            keep_ex = ~drop_ex
            ev = ev.loc[keep_ex].copy()
            s_clip = s_clip.loc[keep_ex]
            e_clip = e_clip.loc[keep_ex]
            is_maj = is_maj[keep_ex]
            is_yat = is_yat[keep_ex]

    if ev.empty:
        return pd.DataFrame(columns=empty_cols), meta

    dur_min = (e_clip - s_clip).dt.total_seconds().to_numpy(dtype=float) / 60.0
    min_thr = max(0.0, float(min_duration_min or 0.0))
    keep_dur = is_maj | (dur_min >= min_thr)
    if not keep_dur.any():
        return pd.DataFrame(columns=empty_cols), meta

    ev = ev.loc[keep_dur].copy()
    s_clip = s_clip.loc[keep_dur]
    e_clip = e_clip.loc[keep_dur]
    dur_min = dur_min[keep_dur]
    is_maj = is_maj[keep_dur]
    is_yat = is_yat[keep_dur]

    cat_low = (
        ev["Category"].fillna("").astype(str).str.lower()
        if "Category" in ev.columns
        else pd.Series("", index=ev.index)
    )
    txt_low = (
        ev["Event text"].fillna("").astype(str).str.lower()
        if "Event text" in ev.columns
        else pd.Series("", index=ev.index)
    )
    comb = (cat_low + " " + txt_low).to_numpy()

    is_env = pd.Series(comb).str.contains(
        r"çevresel|cevresel|environ|storm|fırtına|firtina|high wind|ice|icing|buz|bat shield|swds",
        regex=True,
        na=False,
    ).to_numpy()
    is_maint = pd.Series(comb).str.contains(
        r"bakım|bakim|maint|servis|service|information|bilgi|manuel|manual|operasyonel|repair|inspection",
        regex=True,
        na=False,
    ).to_numpy()

    grup = np.where(
        is_maj,
        "Majör Duruş",
        np.where(
            is_yat,
            "YAT / Kısıntı",
            np.where(
                is_env,
                "Çevresel / Hava",
                np.where(is_maint, "Bakım / Operasyonel", "Arıza (Fault)"),
            ),
        ),
    )

    ev_code = (
        ev["Event"].fillna("").astype(str).str.strip().to_numpy()
        if "Event" in ev.columns
        else np.full(len(ev), "", dtype=object)
    )
    ev_desc = (
        ev["Event text"].fillna("").astype(str).str.strip().to_numpy()
        if "Event text" in ev.columns
        else (
            ev["Category"].fillna("").astype(str).str.strip().to_numpy()
            if "Category" in ev.columns
            else np.full(len(ev), "", dtype=object)
        )
    )

    out = pd.DataFrame(
        {
            "Türbin": ev[t_col].astype(str).str.strip().to_numpy(),
            "Start_DT": s_clip.to_numpy(),
            "End_DT": e_clip.to_numpy(),
            "Süre (dk)": np.round(dur_min, 1),
            "Süre (sa)": np.round(dur_min / 60.0, 2),
            "Grup": grup,
            "Olay Kodu": ev_code,
            "Açıklama": ev_desc,
        }
    )

    total_matched = int(len(out))
    truncated = False
    cap = max(50, int(max_events))
    if total_matched > cap:
        maj_df = out.loc[out["Grup"] == "Majör Duruş"]
        rem_cap = max(0, cap - len(maj_df))
        oth_df = out.loc[out["Grup"] != "Majör Duruş"].nlargest(rem_cap, "Süre (dk)")
        out = pd.concat([maj_df, oth_df], ignore_index=True)
        truncated = True

    out = out.sort_values(["Türbin", "Start_DT"]).reset_index(drop=True)
    meta["total_matched"] = total_matched
    meta["shown"] = int(len(out))
    meta["truncated"] = truncated
    return out, meta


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


def build_forecast_error_excel_bytes(
    df_monthly: Optional[pd.DataFrame],
    df_daily: Optional[pd.DataFrame],
    df_detail: pd.DataFrame,
) -> bytes:
    """Tahmin hatası ayrıştırma raporunu çok sekmeli (Aylık/Günlük/Saatlik) Excel baytlarına çevirir."""
    def _clean(d: pd.DataFrame) -> pd.DataFrame:
        out = d.copy()
        for c in out.columns:
            if isinstance(out[c].dtype, pd.DatetimeTZDtype):
                out[c] = out[c].dt.tz_localize(None)
        return out

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        if df_monthly is not None and not df_monthly.empty:
            _clean(df_monthly).to_excel(writer, index=False, sheet_name="Aylik_Ozet")
        if df_daily is not None and not df_daily.empty:
            _clean(df_daily).to_excel(writer, index=False, sheet_name="Gunluk_Ozet")
        _clean(df_detail).to_excel(writer, index=False, sheet_name="Saatlik_Detay")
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
    """Merkezi EPİAŞ parquet'inden yalnızca ilgili santralin saatlik toplam, rüzgâr ve güneş üretimini okur."""
    _ = (epias_mtime_ns, epias_size)
    empty_cols = ["Timestamp", "Gerç. Üretim (MWh)", "Gerç. Rüzgâr (MWh)", "Gerç. Güneş (MWh)"]
    if not epias_path or not os.path.exists(epias_path):
        return pd.DataFrame(columns=empty_cols)
    try:
        import pyarrow.parquet as pq

        avail_schema = set(pq.ParquetFile(epias_path).schema.names)
        read_cols = [c for c in ("Timestamp", "Plant_Key", "Generation_MWh", "Wind_MWh", "Solar_MWh") if c in avail_schema]
        df_ep = pd.read_parquet(epias_path, columns=read_cols, use_threads=False)
    except Exception as exc:
        logger.debug("EPİAŞ central okuma hatası (%s): %s", plant_id, exc)
        return pd.DataFrame(columns=empty_cols)

    if df_ep.empty or "Plant_Key" not in df_ep.columns:
        return pd.DataFrame(columns=empty_cols)

    avail_keys = [str(k) for k in df_ep["Plant_Key"].dropna().unique().tolist()]
    matched_keys = _epias_plant_keys_for_id(plant_id, avail_keys)
    if not matched_keys:
        return pd.DataFrame(columns=empty_cols)

    sub = df_ep[df_ep["Plant_Key"].astype(str).isin(matched_keys)].copy()
    sub["Timestamp"] = pd.to_datetime(sub["Timestamp"], errors="coerce")
    if isinstance(sub["Timestamp"].dtype, pd.DatetimeTZDtype):
        sub["Timestamp"] = sub["Timestamp"].dt.tz_localize(None)

    gen_tot = pd.to_numeric(sub["Generation_MWh"], errors="coerce") if "Generation_MWh" in sub.columns else pd.Series(dtype="float64")
    gen_wind = pd.to_numeric(sub["Wind_MWh"], errors="coerce") if "Wind_MWh" in sub.columns else pd.Series(dtype="float64")
    gen_sol = pd.to_numeric(sub["Solar_MWh"], errors="coerce") if "Solar_MWh" in sub.columns else pd.Series(0.0, index=sub.index)

    # Tutarlı toplam üretim: hibrit santrallerde (örn. Saros RES+GES) her saatte Generation_MWh kullanılır;
    # saf rüzgâr santrallerinde Generation_MWh == Wind_MWh'dir.
    if not gen_tot.empty:
        sub["Gerç. Üretim (MWh)"] = gen_tot.where(gen_tot.notna(), gen_wind).fillna(0.0)
    else:
        sub["Gerç. Üretim (MWh)"] = gen_wind.fillna(0.0)
    sub["Gerç. Rüzgâr (MWh)"] = gen_wind.fillna(0.0) if not gen_wind.empty else sub["Gerç. Üretim (MWh)"]
    sub["Gerç. Güneş (MWh)"] = gen_sol.fillna(0.0)

    return (
        sub.dropna(subset=["Timestamp"])
        .groupby("Timestamp", as_index=False)[["Gerç. Üretim (MWh)", "Gerç. Rüzgâr (MWh)", "Gerç. Güneş (MWh)"]]
        .sum()
        .sort_values("Timestamp")
        .reset_index(drop=True)
    )


@safe_cache_data(max_entries=16, show_spinner=False)
def _load_scada_hourly_wind_cached(
    plant_id: str,
    scada_path: str,
    scada_mtime_ns: int,
    scada_size: int,
) -> pd.DataFrame:
    """
    Santralin `scada.parquet` dosyasından yalnızca zaman + rüzgâr hızı (+ varsa Gap_Filled)
    sütunlarını dar okuyup saatlik saha ortalama hub rüzgâr hızını (m/s) döner (4 GB RAM dostu).
    """
    _ = (scada_mtime_ns, scada_size)
    empty_df = pd.DataFrame(columns=["Timestamp", "SCADA Ort. Rüzgâr (m/s)"])
    if not scada_path or not os.path.exists(scada_path):
        return empty_df
    try:
        import pyarrow.parquet as pq
        from loaders.column_resolver import resolve_scada_columns

        schema_names = list(pq.ParquetFile(scada_path).schema.names)
        resolved = resolve_scada_columns(schema_names, plant_id=plant_id)
        time_col = getattr(resolved, "time_col", None) or next(
            (c for c in ("PCTimeStamp", "Timestamp", "Time") if c in schema_names), None
        )
        wind_col = getattr(resolved, "wind_col", None) or next(
            (c for c in ("WindSpeed_ms", "WindSpeed") if c in schema_names), None
        )
        if not time_col or not wind_col:
            return empty_df
        read_cols = [time_col, wind_col]
        has_gap = "Gap_Filled" in schema_names
        if has_gap:
            read_cols.append("Gap_Filled")

        df_w = pd.read_parquet(scada_path, columns=read_cols, use_threads=False)
    except Exception as exc:
        logger.debug("Dar SCADA rüzgâr okuması başarısız (%s): %s", plant_id, exc)
        return empty_df

    if df_w.empty:
        return empty_df

    if has_gap:
        gap_m = df_w["Gap_Filled"].fillna(False).astype(bool)
        df_w = df_w.loc[~gap_m]
        if df_w.empty:
            return empty_df

    ts = pd.to_datetime(df_w[time_col], errors="coerce")
    if isinstance(ts.dtype, pd.DatetimeTZDtype):
        ts = ts.dt.tz_localize(None)
    ws = pd.to_numeric(df_w[wind_col], errors="coerce")
    valid = ts.notna() & ws.notna() & (ws >= 0.0) & (ws <= 50.0)
    if not valid.any():
        return empty_df

    agg = pd.DataFrame({"Timestamp": ts.loc[valid].dt.floor("h"), "SCADA Ort. Rüzgâr (m/s)": ws.loc[valid]})
    out = (
        agg.groupby("Timestamp", as_index=False)["SCADA Ort. Rüzgâr (m/s)"]
        .mean()
        .sort_values("Timestamp")
        .reset_index(drop=True)
    )
    out["SCADA Ort. Rüzgâr (m/s)"] = out["SCADA Ort. Rüzgâr (m/s)"].round(3)
    return out


def load_scada_hourly_wind_for_plant(plant_id: str) -> pd.DataFrame:
    """Seçili santralin önbellekli saatlik SCADA ortalama hub rüzgâr hızını (m/s) döner."""
    sc_path = str(oku_scada(plant_id))
    try:
        st_sc = os.stat(sc_path) if os.path.exists(sc_path) else None
        sc_m = int(st_sc.st_mtime_ns) if st_sc else 0
        sc_s = int(st_sc.st_size) if st_sc else 0
    except OSError:
        sc_m, sc_s = 0, 0
    return _load_scada_hourly_wind_cached(plant_id, sc_path, sc_m, sc_s)


def build_forecast_error_analysis(
    plant_id: str,
    df_hourly: pd.DataFrame,
    pure_wind_hours_only: bool = False,
    wind_threshold_ms: float = 1.0,
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, object], Optional[datetime.date]]:
    """
    Saatlik EA DataFrame'i üzerine gerçek EPİAŞ üretimi + resmi YAT aralıkları +
    (dosyada `GÖP Rüzgâr (m/s)` varsa) dar SCADA saatlik hub rüzgârını ekleyip
    tahmin hatasını ayrıştırır.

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

    # Yalnızca yüklenen GÖP dosyasında rüzgâr hızı varsa dar SCADA rüzgârı oku (sıfır gereksiz yük)
    df_scada_wind: Optional[pd.DataFrame] = None
    if (
        df_hourly is not None
        and not df_hourly.empty
        and "GÖP Rüzgâr (m/s)" in df_hourly.columns
        and pd.to_numeric(df_hourly["GÖP Rüzgâr (m/s)"], errors="coerce").notna().any()
    ):
        sc_path = str(oku_scada(plant_id))
        try:
            st_sc = os.stat(sc_path) if os.path.exists(sc_path) else None
            sc_m = int(st_sc.st_mtime_ns) if st_sc else 0
            sc_s = int(st_sc.st_size) if st_sc else 0
        except OSError:
            sc_m, sc_s = 0, 0
        df_scada_wind = _load_scada_hourly_wind_cached(plant_id, sc_path, sc_m, sc_s)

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
        df_scada_wind=df_scada_wind,
        pure_wind_hours_only=pure_wind_hours_only,
        wind_threshold_ms=wind_threshold_ms,
    )
    summary["rated_mw"] = rated_mw
    return df_det, df_mon, summary, epias_max_date


@safe_cache_data(max_entries=16, show_spinner=False)
def _load_daily_losses_cached(
    plant_id: str,
    daily_path: str,
    daily_mtime_ns: int,
    daily_size: int,
) -> pd.DataFrame:
    """
    Santralin `daily_summary.parquet` dosyasından yalnızca fizik tabanlı günlük kayıp
    sütunlarını (`Date`, `Down_Loss_MWh_IEC`, `Down_Loss_MWh_Standart`, `Curtail_Loss_MWh_IEC`)
    dar okur ve gün bazında toplar (ham OEM `Lost kWh` asla kullanılmaz).
    """
    _ = (plant_id, daily_mtime_ns, daily_size)
    empty_cols = ["Date", "Down_Loss_MWh_IEC", "Down_Loss_MWh_Standart", "Curtail_Loss_MWh_IEC"]
    if not daily_path or not os.path.exists(daily_path):
        return pd.DataFrame(columns=empty_cols)
    try:
        import pyarrow.parquet as pq

        schema_names = set(pq.ParquetFile(daily_path).schema_arrow.names)
        want = [
            c
            for c in ("Date", "Down_Loss_MWh_IEC", "Down_Loss_MWh_Standart", "Curtail_Loss_MWh_IEC")
            if c in schema_names
        ]
        if "Date" not in want:
            return pd.DataFrame(columns=empty_cols)
        df_d = pd.read_parquet(daily_path, columns=want, use_threads=False)
    except Exception as exc:
        logger.debug("Günlük kayıp özeti okunamadı (%s): %s", plant_id, exc)
        return pd.DataFrame(columns=empty_cols)

    if df_d.empty:
        return pd.DataFrame(columns=empty_cols)

    df_d["Date"] = pd.to_datetime(df_d["Date"], errors="coerce")
    df_d = df_d.dropna(subset=["Date"])
    if df_d.empty:
        return pd.DataFrame(columns=empty_cols)

    for col in ("Down_Loss_MWh_IEC", "Down_Loss_MWh_Standart", "Curtail_Loss_MWh_IEC"):
        if col in df_d.columns:
            df_d[col] = pd.to_numeric(df_d[col], errors="coerce").fillna(0.0)
        else:
            df_d[col] = 0.0

    out = (
        df_d.groupby(df_d["Date"].dt.date, as_index=False)[
            ["Down_Loss_MWh_IEC", "Down_Loss_MWh_Standart", "Curtail_Loss_MWh_IEC"]
        ]
        .sum()
        .rename(columns={"Date": "Date"})
        .sort_values("Date")
        .reset_index(drop=True)
    )
    return out


def load_daily_losses_for_plant(plant_id: str) -> Tuple[pd.DataFrame, Optional[datetime.date]]:
    """Seçili santralin günlük fizik tabanlı arıza ve YAT kayıplarını (MWh) döndürür."""
    dp = str(oku_daily(plant_id))
    try:
        st_d = os.stat(dp) if os.path.exists(dp) else None
        dm = int(st_d.st_mtime_ns) if st_d else 0
        ds = int(st_d.st_size) if st_d else 0
    except OSError:
        dm, ds = 0, 0
    df_loss = _load_daily_losses_cached(plant_id, dp, dm, ds)
    max_d = pd.to_datetime(df_loss["Date"]).max().date() if (df_loss is not None and not df_loss.empty) else None
    return df_loss, max_d
