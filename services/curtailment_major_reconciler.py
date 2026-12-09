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
            filters = [(t_col, ">=", q_start), (t_col, "<=", q_end)]
            try:
                df_w = pd.read_parquet(str(p), columns=read_cols, filters=filters)
            except Exception:
                df_w = pd.read_parquet(str(p), columns=read_cols)

            if df_w.empty:
                continue

            df_w[turb_col] = df_w[turb_col].astype(str).str.strip()
            df_w = df_w[df_w[turb_col].isin(turb_set)]
            if df_w.empty:
                continue

            ts_s = pd.to_datetime(df_w[t_col], errors="coerce")
            if getattr(ts_s.dt, "tz", None) is not None:
                ts_s = ts_s.dt.tz_localize(None)
            ws_s = pd.to_numeric(df_w[w_col], errors="coerce")
            valid = ts_s.notna() & ws_s.notna()
            if not valid.any():
                continue

            work = pd.DataFrame({
                "turb": df_w.loc[valid, turb_col].to_numpy(),
                "ts_ns": _series_to_ns(ts_s.loc[valid]),
                "ws": ws_s.loc[valid].to_numpy(dtype=np.float64),
                "ta": pd.to_numeric(df_w.loc[valid, ta_col], errors="coerce").to_numpy(dtype=np.float64) if ta_col else np.nan,
            })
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
        # Yalnızca aynı kısıt türü birleşir: Tam Duruş (None) Derate'i yutmaz;
        # 30 dk stop + 2 sa derate iki ayrı parça olarak korunur.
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
    return merged


def _prepare_major_index(
    df_major: pd.DataFrame,
    now_dt: Optional[datetime.datetime] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Majör duruşları `plant_id` anahtarlı hızlı arama listesine dönüştürür."""
    from services.major_downtime_service import resolve_effective_end

    by_plant: Dict[str, List[Dict[str, Any]]] = {}
    if df_major is None or df_major.empty:
        return by_plant

    cur_now = now_dt or datetime.datetime.now()
    for _, row in df_major.iterrows():
        rec = row.to_dict()
        pid = str(rec.get("plant_id") or "").strip()
        turb = str(rec.get("turbine") or "").strip()
        if not pid or not turb:
            continue
        s_ts = pd.to_datetime(rec.get("start_ts"), errors="coerce")
        if pd.isna(s_ts):
            continue
        e_ts = resolve_effective_end(rec, now_dt=cur_now)
        if pd.isna(e_ts) or e_ts <= s_ts:
            continue

        ev_type = str(rec.get("event_type") or "Tam Duruş").strip()
        is_derate = ev_type != "Tam Duruş"
        raw_lim = rec.get("power_limit_kw")
        lim_kw = float(raw_lim) if (is_derate and raw_lim is not None and pd.notna(raw_lim)) else None

        by_plant.setdefault(pid, []).append({
            "turbine": turb,
            "start_ns": _ts_to_ns(s_ts),
            "end_ns": _ts_to_ns(e_ts),
            "start_ts": s_ts,
            "end_ts": e_ts,
            "power_limit_kw": lim_kw,
            "component": str(rec.get("component") or "").strip(),
        })
    return by_plant


def reconcile_curtailment_with_major_downtimes(
    df_curtailment: pd.DataFrame,
    df_major: Optional[pd.DataFrame] = None,
    now_dt: Optional[datetime.datetime] = None,
    use_scada: bool = True,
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

    if df_major is None:
        try:
            from repositories.major_downtime_repo import list_major_downtimes
            df_major = list_major_downtimes(include_archived=False)
        except Exception as exc:
            logger.warning("Majör duruşlar okunamadı; brüt değerler korunuyor: %s", exc)
            df_major = pd.DataFrame()

    major_by_plant = _prepare_major_index(df_major, now_dt=now_dt)
    if not major_by_plant:
        out["major_aktif_turbin_sayisi"] = aktif_sayisi
        out["major_aktif_turbinler"] = aktif_turbinler
        out["major_potansiyel_mwh"] = major_pot_mwh_arr
        out["emre_amade_possible_mw"] = np.round(emre_amade_pos_arr, 2)
        out["major_cakisma_dusum_mwh"] = dusum_mwh_arr
        out["net_talimat_kayip_mwh"] = np.round(net_loss_arr, 2)
        out["major_hesap_yontemi"] = yontem_arr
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
    scada_requests: Dict[str, Tuple[set, int, int]] = {}

    for i in range(n_rows):
        if not valid_dt_mask[i]:
            continue
        s_ns = int(s_ns_arr[i])
        e_ns = int(e_ns_arr[i])
        if e_ns <= s_ns:
            continue
        pid, plant_cap_mw = sheet_map.get(sheet_names[i], (None, 0.0))
        if not pid or pid not in major_by_plant:
            continue

        by_turb: Dict[str, List[Tuple[int, int, Optional[float]]]] = {}
        for m in major_by_plant[pid]:
            if m["start_ns"] < e_ns and m["end_ns"] > s_ns:
                ov_s = max(s_ns, m["start_ns"])
                ov_e = min(e_ns, m["end_ns"])
                if ov_e > ov_s:
                    by_turb.setdefault(m["turbine"], []).append((ov_s, ov_e, m["power_limit_kw"]))

        if by_turb:
            row_overlaps[i] = (pid, plant_cap_mw, by_turb)
            if use_scada:
                if pid not in scada_requests:
                    scada_requests[pid] = (set(by_turb.keys()), s_ns, e_ns)
                else:
                    t_set, cur_min, cur_max = scada_requests[pid]
                    t_set.update(by_turb.keys())
                    scada_requests[pid] = (t_set, min(cur_min, s_ns), max(cur_max, e_ns))

    if not row_overlaps:
        out["major_aktif_turbin_sayisi"] = aktif_sayisi
        out["major_aktif_turbinler"] = aktif_turbinler
        out["major_potansiyel_mwh"] = major_pot_mwh_arr
        out["emre_amade_possible_mw"] = np.round(emre_amade_pos_arr, 2)
        out["major_cakisma_dusum_mwh"] = dusum_mwh_arr
        out["net_talimat_kayip_mwh"] = np.round(net_loss_arr, 2)
        out["major_hesap_yontemi"] = yontem_arr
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
        for _, (pid, _, by_turb) in row_overlaps.items():
            for turb in by_turb:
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

    out["major_aktif_turbin_sayisi"] = aktif_sayisi
    out["major_aktif_turbinler"] = aktif_turbinler
    out["major_potansiyel_mwh"] = major_pot_mwh_arr
    out["emre_amade_possible_mw"] = np.round(emre_amade_pos_arr, 2)
    out["major_cakisma_dusum_mwh"] = dusum_mwh_arr
    out["net_talimat_kayip_mwh"] = np.round(net_loss_arr, 2)
    out["major_hesap_yontemi"] = yontem_arr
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


@safe_cache_data(show_spinner=False, ttl=300, max_entries=4)
def load_reconciled_curtailment_cached(
    curtailment_path: str,
    curtailment_mtime: float,
    major_db_path: str,
    major_db_mtime: float,
) -> pd.DataFrame:
    """
    `curtailment_intervals.parquet` ve `major_downtimes.db` dosya zaman damgalarıyla
    önbelleklenmiş 2 kademeli çakışma uzlaştırması (~0 ms cache hit).
    Herhangi bir dosyaya yeni kayıt girildiğinde önbellek otomatik yenilenir.
    """
    del curtailment_mtime, major_db_mtime  # cache invalidation keys
    if not os.path.exists(curtailment_path):
        return pd.DataFrame()
    df_c = pd.read_parquet(curtailment_path)
    df_c["start_dt"] = pd.to_datetime(df_c["start_dt"], errors="coerce")
    df_c["end_dt"] = pd.to_datetime(df_c["end_dt"], errors="coerce")
    return reconcile_curtailment_with_major_downtimes(df_c, use_scada=True)
