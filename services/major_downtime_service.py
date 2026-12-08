"""
Majör Komponent Duruşları İş Mantığı, Kayıp Üretim Hesaplayıcı ve Event Log Ezme Motoru.
Borusan EnBW Enerji — Santral İşletme & Raporlama Platformu

Temel İlkeler:
1. Ham event.parquet dosyası ASLA değiştirilmez; ezme işlemi okuma/raporlama anında
   uygulanır (`apply_major_downtime_overrides`).
2. Devam eden (`is_ongoing=1`) majör duruşlar için bitiş zamanı otomatik olarak güncel
   saate (`now_dt`) kadar uzatılır.
3. Kayıp MWh hesabı öncelik sırası (sıfır uydurma):
   - Kullanıcı manuel değer girdiyse -> `Manuel`
   - Seçilen aralıkta 10-dk SCADA rüzgarı + türbin güç eğrisi -> `SCADA + Güç Eğrisi`
   - SCADA henüz yüklenmemiş güncel günler için Open-Meteo ERA5 + güç eğrisi -> `Open-Meteo + Güç Eğrisi`
"""
from __future__ import annotations

import datetime
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from repositories.major_downtime_repo import list_major_downtimes

logger = logging.getLogger(__name__)

def _istanbul_now() -> datetime.datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("Europe/Istanbul")).replace(tzinfo=None)
    except Exception:
        return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=3))).replace(tzinfo=None)


MAJOR_COMPONENTS: List[str] = [
    "Gearbox (Dişli Kutusu)",
    "Main Bearing (Ana Rulman)",
    "Generator (Jeneratör)",
    "Blade (Kanat)",
    "Main Frame / Nacelle / Çatı",
    "Transformer (Güç Trafosu / Köşk)",
    "Converter / Inverter",
    "Yaw / Pitch Sistemi",
    "Kule / Temel / Yapısal",
    "Şalt / OG Kablo / Şebeke",
    "Diğer Majör Komponent",
]

MAJOR_EVENT_TYPES: List[str] = [
    "Tam Duruş",
    "Güç Kısıtı (Derate)",
]

MAJOR_ACTION_TYPES: List[str] = [
    "Komponent Değişimi",
    "Tamir / Onarım",
    "Rulman Değişimi",
    "Kısıtlı İşletme (Derate)",
]

MAJOR_CATEGORIES: List[str] = [
    "Majör Komponent Hasarı",
]


def _format_hms(minutes_val: float) -> str:
    total_sec = max(0, int(round(minutes_val * 60.0)))
    h, rem = divmod(total_sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def resolve_effective_end(row: Dict[str, Any], now_dt: Optional[datetime.datetime] = None) -> pd.Timestamp:
    """Devam eden duruşlarda bitişi otomatik olarak güncel zamana uzatır."""
    cur = pd.Timestamp(now_dt or _istanbul_now()).floor("min")
    is_ong = bool(int(row.get("is_ongoing") or 0))
    raw_end = row.get("end_ts")
    if is_ong or raw_end is None or str(raw_end).strip() == "":
        return cur
    parsed = pd.to_datetime(raw_end, errors="coerce")
    if pd.isna(parsed):
        return cur
    return parsed


def _resolve_turbine_power_curve(
    plant_id: str,
    turbine: str,
) -> Tuple[Optional[np.ndarray], Optional[np.ndarray], float]:
    """Türbinin kendi güç eğrisini (wind_m/s, power_kw) ve anma gücünü döner."""
    try:
        from config.data_paths import oku_ortak
        from loaders.metadata_loader import load_power_curve_master, load_turbine_metadata, resolve_turbine_meta

        master_xlsx = str(oku_ortak("PowerCurveMaster.xlsx"))
        if not os.path.exists(master_xlsx):
            master_xlsx = "data/PowerCurveMaster.xlsx"
        pc_map_all, pc_curves = load_power_curve_master(master_xlsx)
        plant_map = pc_map_all.get(plant_id, {}) or {}
        curve_name = plant_map.get(turbine)
        if not curve_name:
            # Sadece sayısal türbin eşleşmesi fallback (örn. WTG01 <-> T01)
            t_digits = "".join(ch for ch in str(turbine) if ch.isdigit())
            for k, v in plant_map.items():
                if t_digits and "".join(ch for ch in str(k) if ch.isdigit()) == t_digits:
                    curve_name = v
                    break

        if curve_name and curve_name in pc_curves:
            df_c = pc_curves[curve_name]
            ws = pd.to_numeric(df_c[df_c.columns[0]], errors="coerce").to_numpy(dtype=float)
            pw = pd.to_numeric(df_c[df_c.columns[1]], errors="coerce").to_numpy(dtype=float)
            mask = np.isfinite(ws) & np.isfinite(pw)
            ws, pw = ws[mask], pw[mask]
            order = np.argsort(ws)
            ws, pw = ws[order], pw[order]
            rated_kw = float(np.max(pw)) if len(pw) else 3450.0
            return ws, pw, rated_kw

        meta_all = load_turbine_metadata()
        t_meta = resolve_turbine_meta(meta_all.get(plant_id, {}), turbine) or {}
        rated_kw = float(t_meta.get("capacity_kw") or 0.0)
        if rated_kw <= 0.0:
            logger.warning(
                "Anma gücü çözülemedi (%s / %s); 0.0 kW dönüldü.", plant_id, turbine
            )
        return None, None, rated_kw
    except Exception as exc:
        logger.debug("Güç eğrisi yüklenemedi (%s / %s): %s", plant_id, turbine, exc)
        logger.warning(
            "Güç eğrisi/metadata okunamadı (%s / %s); 0.0 kW dönüldü.", plant_id, turbine
        )
        return None, None, 0.0


def _read_scada_wind_series(
    plant_id: str,
    turbine: str,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
) -> pd.DataFrame:
    """SCADA veya imputed parquet'ten YALNIZCA ilgili türbin ve zaman/rüzgar sütunlarını okur."""
    try:
        import pyarrow.parquet as pq
        from config.data_paths import oku_imputed, oku_scada
    except Exception:
        return pd.DataFrame()

    candidate_paths = [
        ("imputed.parquet", Path(str(oku_imputed(plant_id)))),
        ("scada.parquet", Path(str(oku_scada(plant_id)))),
    ]
    for fname, p in candidate_paths:
        if not p.exists():
            continue
        try:
            pf = pq.ParquetFile(str(p))
            cols = pf.schema.names
            t_col = next((c for c in cols if any(k in c.lower() for k in ("pctimestamp", "timestamp", "time", "date"))), None)
            turb_col = next((c for c in cols if c.lower() in ("turbine", "türbin", "turbin")), None)
            ta_col = next((c for c in cols if any(k in c.lower() for k in ("ambienttemp", "ambient temp", "dış ortam", "sicaklik", "temperature")) and not any(ex in c.lower() for ex in ("phase", "bearing", "gear", "gen"))), None)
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

            filters = [(t_col, ">=", start_ts.to_pydatetime()), (t_col, "<=", end_ts.to_pydatetime())]
            try:
                read_cols = [t_col, turb_col, w_col] + ([ta_col] if ta_col else [])
                df_w = pd.read_parquet(str(p), columns=read_cols, filters=filters)
            except Exception:
                df_w = pd.read_parquet(str(p), columns=read_cols)
            if df_w.empty:
                continue
            df_w = df_w[df_w[turb_col].astype(str).str.strip() == str(turbine).strip()].copy()
            if df_w.empty:
                continue
            df_w["ts"] = pd.to_datetime(df_w[t_col], errors="coerce")
            df_w["ws"] = pd.to_numeric(df_w[w_col], errors="coerce")
            df_w["ta"] = pd.to_numeric(df_w[ta_col], errors="coerce") if ta_col else np.nan
            df_w = df_w.dropna(subset=["ts", "ws"]).sort_values("ts")
            df_w = df_w[(df_w["ts"] >= start_ts) & (df_w["ts"] < end_ts)]
            if not df_w.empty:
                return df_w[["ts", "ws", "ta"]].reset_index(drop=True)
        except Exception as exc:
            logger.debug("SCADA rüzgar okuma atlandı (%s/%s): %s", plant_id, fname, exc)
    return pd.DataFrame()


def _read_open_meteo_wind_series(
    plant_id: str,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
) -> pd.DataFrame:
    """Open-Meteo önbelleğinden ilgili santralin saatlik rüzgarını okur."""
    try:
        from config.data_paths import oku_ortak
        om_path = Path(str(oku_ortak("open_meteo_cache.parquet")))
    except Exception:
        om_path = Path(__file__).resolve().parent.parent / "data" / "ortak" / "open_meteo_cache.parquet"

    if not om_path.exists():
        return pd.DataFrame()
    try:
        df_om = pd.read_parquet(str(om_path), columns=["Plant", "PCTimeStamp", "WindSpeed"])
        df_om = df_om[df_om["Plant"].astype(str).str.strip() == str(plant_id).strip()].copy()
        if df_om.empty:
            return pd.DataFrame()
        df_om["ts"] = pd.to_datetime(df_om["PCTimeStamp"], errors="coerce")
        df_om["ws"] = pd.to_numeric(df_om["WindSpeed"], errors="coerce")
        df_om = df_om.dropna(subset=["ts", "ws"]).sort_values("ts")
        # Saatlik aralıkla kesişen noktaları al
        s_floor = start_ts.floor("h")
        e_ceil = end_ts.ceil("h")
        df_om = df_om[(df_om["ts"] >= s_floor) & (df_om["ts"] <= e_ceil)]
        return df_om[["ts", "ws"]].reset_index(drop=True)
    except Exception as exc:
        logger.debug("Open-Meteo rüzgar okuma hatası (%s): %s", plant_id, exc)
        return pd.DataFrame()


def compute_major_downtime_loss(
    plant_id: str,
    turbine: str,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
    power_limit_kw: Optional[float] = None,
) -> Dict[str, Any]:
    """
    [start_ts, end_ts] aralığı için rüzgar hızı + türbin güç eğrisi üzerinden
    fiziksel kayıp üretimi (kWh) hesaplar.
    - Tam Duruş (`power_limit_kw is None`): kayıp = P_eğri(v)
    - Güç Kısıtı (`power_limit_kw >= 0`): kayıp = max(0, P_eğri(v) - power_limit_kw)
    1. öncelik: 10-dk SCADA rüzgarı
    2. öncelik (SCADA kapsamı dışındaki günler için): Open-Meteo ERA5 saatlik rüzgarı
    """
    if end_ts <= start_ts:
        return {"lost_kwh": 0.0, "source": "Geçersiz Aralık", "coverage_pct": 0.0}

    ws_curve, pw_curve, _ = _resolve_turbine_power_curve(plant_id, turbine)
    if ws_curve is None or pw_curve is None or len(ws_curve) < 2:
        return {"lost_kwh": 0.0, "source": "Güç Eğrisi Tanımsız", "coverage_pct": 0.0}

    lim_kw = float(power_limit_kw) if (power_limit_kw is not None and pd.notna(power_limit_kw) and float(power_limit_kw) >= 0) else None
    total_hours = max(1e-6, (end_ts - start_ts).total_seconds() / 3600.0)

    # IEC yoğunluk düzeltmesi için türbin rakımı + referans yoğunluk (M1).
    try:
        from loaders.metadata_loader import load_turbine_metadata, resolve_turbine_meta
        from domain.operational_limits import resolve_reference_density
        _tmeta = resolve_turbine_meta((load_turbine_metadata().get(plant_id, {}) or {}), turbine) or {}
        h_alt = float(_tmeta.get('total_hub_altitude_m', 550.0) or 550.0)
        rho_ref = resolve_reference_density(_tmeta)
    except Exception:
        h_alt, rho_ref = 550.0, 1.225
    try:
        from calculators.atmospheric import normalize_wind_speed_iec
    except Exception:
        normalize_wind_speed_iec = None

    df_sc = _read_scada_wind_series(plant_id, turbine, start_ts, end_ts)

    scada_kwh = 0.0
    scada_kwh_iec = 0.0
    scada_hours = 0.0
    _covered = []

    if not df_sc.empty:
        _ts = pd.to_datetime(df_sc["ts"]).values.astype('datetime64[s]').astype('int64')
        _ws = pd.to_numeric(df_sc["ws"], errors='coerce').to_numpy(dtype=float)
        _ta = pd.to_numeric(df_sc["ta"], errors='coerce').to_numpy(dtype=float) if "ta" in df_sc.columns else np.full(len(df_sc), np.nan)
        try:
            from loaders.meteo_service import fill_missing_temp_from_local_cache
            _ta = np.asarray(fill_missing_temp_from_local_cache(df_sc["ts"].values, _ta, plant_name=plant_id, fallback_c=15.0), dtype=float)
        except Exception:
            _ta = np.where(np.isfinite(_ta), _ta, 15.0)
        if normalize_wind_speed_iec is not None:
            _w_iec = np.asarray(normalize_wind_speed_iec(_ws, _ta, hub_altitude_m=h_alt, rho_ref=rho_ref), dtype=float)
        else:
            _w_iec = _ws
        _pw = np.interp(np.nan_to_num(_ws, nan=0.0), ws_curve, pw_curve, left=0.0, right=0.0)
        _pw_iec = np.interp(np.nan_to_num(_w_iec, nan=0.0), ws_curve, pw_curve, left=0.0, right=0.0)
        _d = np.diff(_ts)
        _pos = _d[_d > 0]
        _step = float(np.median(_pos)) if len(_pos) else 600.0
        _ends = np.minimum(np.append(_ts[1:], _ts[-1] + _step), _ts + 3600.0)
        _s0 = int(start_ts.to_datetime64().astype('datetime64[s]').astype('int64'))
        _s1 = int(end_ts.to_datetime64().astype('datetime64[s]').astype('int64'))
        _ov = np.maximum(0.0, (np.minimum(_s1, _ends) - np.maximum(_s0, _ts))) / 3600.0
        _lost = np.clip(_pw - lim_kw, 0.0, None) if lim_kw is not None else np.clip(_pw, 0.0, None)
        _lost_iec = np.clip(_pw_iec - lim_kw, 0.0, None) if lim_kw is not None else np.clip(_pw_iec, 0.0, None)
        scada_kwh = float(np.sum(_lost * _ov))
        scada_kwh_iec = float(np.sum(_lost_iec * _ov))
        scada_hours = float(np.sum(_ov))
        for a, b in zip(np.maximum(_s0, _ts), np.minimum(_s1, _ends)):
            if b > a:
                _covered.append((int(a), int(b)))

    # SCADA'nın kapsamadığı TÜM alt aralıklar (baş/orta/son) Open-Meteo ile tamamlanır.
    meteo_kwh = 0.0
    meteo_kwh_iec = 0.0
    meteo_hours = 0.0
    _gaps = []
    try:
        _s0i = int(start_ts.to_datetime64().astype('datetime64[s]').astype('int64'))
        _s1i = int(end_ts.to_datetime64().astype('datetime64[s]').astype('int64'))
        _cur = _s0i
        for a, b in sorted(_covered):
            if a > _cur:
                _gaps.append((_cur, min(a, _s1i)))
            _cur = max(_cur, b)
            if _cur >= _s1i:
                break
        if _cur < _s1i:
            _gaps.append((_cur, _s1i))
    except Exception:
        _gaps = []

    if _gaps and (total_hours - scada_hours) > 0.25:
        for _gs, _ge in _gaps:
            if _ge <= _gs:
                continue
            _g_s = pd.Timestamp(_gs, unit='s')
            _g_e = pd.Timestamp(_ge, unit='s')
            df_om = _read_open_meteo_wind_series(plant_id, _g_s, _g_e)
            if df_om.empty:
                continue
            # Her saatlik dilimi gerçek aralıkla kesiştir
            for _, r in df_om.iterrows():
                h_start = r["ts"]
                h_end = h_start + pd.Timedelta(hours=1)
                ov_start = max(h_start, _g_s)
                ov_end = min(h_end, _g_e)
                if ov_end > ov_start:
                    frac_h = (ov_end - ov_start).total_seconds() / 3600.0
                    kw = float(np.interp(float(r["ws"]), ws_curve, pw_curve, left=0.0, right=0.0))
                    if normalize_wind_speed_iec is not None:
                        try:
                            _w1 = float(normalize_wind_speed_iec(np.array([float(r["ws"])]), np.array([15.0]), hub_altitude_m=h_alt, rho_ref=rho_ref)[0])
                        except Exception:
                            _w1 = float(r["ws"])
                    else:
                        _w1 = float(r["ws"])
                    kw_iec = float(np.interp(_w1, ws_curve, pw_curve, left=0.0, right=0.0))
                    lost_kw = max(0.0, kw - lim_kw) if lim_kw is not None else max(0.0, kw)
                    lost_kw_iec = max(0.0, kw_iec - lim_kw) if lim_kw is not None else max(0.0, kw_iec)
                    meteo_kwh += lost_kw * frac_h
                    meteo_kwh_iec += lost_kw_iec * frac_h
                    meteo_hours += frac_h

    total_kwh = round(scada_kwh + meteo_kwh, 2)
    total_kwh_iec = round(scada_kwh_iec + meteo_kwh_iec, 2)
    cov_pct = min(100.0, ((scada_hours + meteo_hours) / total_hours) * 100.0)

    suffix = f" [Derate {lim_kw:g} kW]" if lim_kw is not None else ""
    if scada_hours > 0 and meteo_hours > 0.25:
        src = f"SCADA + Open-Meteo (Hibrit){suffix}"
    elif scada_hours > 0:
        src = f"SCADA + Güç Eğrisi{suffix}"
    elif meteo_hours > 0:
        src = f"Open-Meteo + Güç Eğrisi{suffix}"
    else:
        src = "Rüzgar Verisi Yok"

    return {"lost_kwh": total_kwh, "lost_kwh_iec": total_kwh_iec, "source": src, "coverage_pct": round(cov_pct, 1)}


def refresh_major_downtimes_for_plant(plant_id: Optional[str] = None) -> Dict[str, int]:
    """
    Belirtilen santral (veya plant_id=None ise tüm portföy) için:
    - Manuel giriş yapılmamış (`manual_lost_kwh IS NULL`) ve
    - Henüz tam SCADA ile hesaplanmamış (`Open-Meteo`, `Hibrit`, `Rüzgar Verisi Yok`) veya devam eden (`is_ongoing=1`)
    majör duruş / kısıtlama kayıtlarını güncel SCADA/Open-Meteo verisiyle yeniden hesaplar.
    Yalnızca değer veya kaynak değiştiğinde veritabanına yazar.
    """
    from repositories.major_downtime_repo import upsert_major_downtime

    df = list_major_downtimes(plant_id=plant_id, include_archived=False)
    if df.empty:
        return {"checked": 0, "updated": 0, "upgraded_to_scada": 0}

    now_dt = _istanbul_now()
    checked = 0
    updated = 0
    upgraded_to_scada = 0

    for _, r in df.iterrows():
        rec = r.to_dict()
        # Manuel girilen kayıtlara asla dokunma
        if rec.get("manual_lost_kwh") is not None and pd.notna(rec.get("manual_lost_kwh")):
            continue

        prev_src = str(rec.get("loss_source") or "").strip()
        is_open = bool(int(rec.get("is_ongoing") or 0))
        if (not is_open) and prev_src.startswith("SCADA + Güç Eğrisi"):
            continue

        checked += 1
        s_ts = pd.to_datetime(rec["start_ts"], errors="coerce")
        if pd.isna(s_ts):
            continue
        e_ts = resolve_effective_end(rec, now_dt=now_dt)
        if e_ts <= s_ts:
            continue

        is_der = str(rec.get("event_type") or "Tam Duruş").strip() != "Tam Duruş"
        p_lim = rec.get("power_limit_kw")
        lim_val = float(p_lim) if (is_der and p_lim is not None and pd.notna(p_lim)) else None

        calc = compute_major_downtime_loss(
            str(rec["plant_id"]),
            str(rec["turbine"]),
            s_ts,
            e_ts,
            power_limit_kw=lim_val,
        )
        new_kwh = float(calc["lost_kwh"])
        new_src = str(calc["source"])
        prev_kwh = float(rec.get("computed_lost_kwh") or 0.0)

        if abs(new_kwh - prev_kwh) >= 0.5 or new_src != prev_src:
            rec["computed_lost_kwh"] = new_kwh
            rec["loss_source"] = new_src
            upsert_major_downtime(rec)
            updated += 1
            if ("SCADA" in new_src) and ("SCADA" not in prev_src):
                upgraded_to_scada += 1

    return {"checked": checked, "updated": updated, "upgraded_to_scada": upgraded_to_scada}


def _compute_effective_record_values(
    row: Dict[str, Any],
    now_dt: Optional[datetime.datetime] = None,
) -> Dict[str, Any]:
    start_ts = pd.to_datetime(row["start_ts"])
    end_ts = resolve_effective_end(row, now_dt=now_dt)
    if end_ts < start_ts:
        end_ts = start_ts

    dur_min = max(0.0, (end_ts - start_ts).total_seconds() / 60.0)
    event_type = str(row.get("event_type") or "Tam Duruş").strip()
    is_derate = event_type != "Tam Duruş"
    raw_lim = row.get("power_limit_kw")
    power_limit_kw = float(raw_lim) if (is_derate and raw_lim is not None and pd.notna(raw_lim)) else None
    manual_val = row.get("manual_lost_kwh")

    if manual_val is not None and pd.notna(manual_val):
        lost_kwh = float(manual_val)
        lost_kwh_iec = float(manual_val)
        loss_source = "Manuel Giriş"
    elif bool(int(row.get("is_ongoing") or 0)) or not row.get("loss_source"):
        # Devam eden kayıtlarda güncel saate kadar dinamik hesapla
        calc = compute_major_downtime_loss(
            str(row["plant_id"]),
            str(row["turbine"]),
            start_ts,
            end_ts,
            power_limit_kw=power_limit_kw,
        )
        lost_kwh = float(calc["lost_kwh"])
        lost_kwh_iec = float(calc.get("lost_kwh_iec", lost_kwh))
        loss_source = str(calc["source"])
    else:
        lost_kwh = float(row.get("computed_lost_kwh") or 0.0)
        lost_kwh_iec = float(row.get("computed_lost_kwh_iec", row.get("computed_lost_kwh") or 0.0))
        loss_source = str(row.get("loss_source") or "SCADA + Güç Eğrisi")

    return {
        "start_ts": start_ts,
        "end_ts": end_ts,
        "duration_min": dur_min,
        "lost_kwh": lost_kwh,
        "lost_kwh_iec": lost_kwh_iec,
        "loss_source": loss_source,
        "event_type": event_type,
        "is_derate": is_derate,
        "power_limit_kw": power_limit_kw,
    }


def apply_major_downtime_overrides(
    df_event: Optional[pd.DataFrame],
    plant_name: str,
    now_dt: Optional[datetime.datetime] = None,
) -> pd.DataFrame:
    """
    Ham event logları (df_event) ile Majör Duruş Listesi'ni birleştirir:
    - Majör duruş aralığının tamamen içinde kalan ham event kayıtları ezilir (çıkarılır).
    - Aralığa kısmen taşan event kayıtları sınırda kırpılır ve süre/kayıpları orantılanır.
    - Yerine Majör Duruş Listesi'ndeki tekil kayıt eklenir.
    """
    base_df = df_event.copy() if df_event is not None else pd.DataFrame()
    df_major = list_major_downtimes(plant_id=plant_name, include_archived=False)
    if df_major.empty:
        # Kayıt yok = uygulanacak override yok; tekrar tekrar denemeyi önler.
        base_df.attrs["major_overrides_applied"] = True
        return base_df

    # Zaman sütunlarını normalize et
    if not base_df.empty:
        if "Time from" not in base_df.columns:
            t_cand = next((c for c in base_df.columns if any(k in c.lower() for k in ("time from", "start", "timestamp"))), None)
            if t_cand:
                base_df["Time from"] = pd.to_datetime(base_df[t_cand], errors="coerce")
        else:
            base_df["Time from"] = pd.to_datetime(base_df["Time from"], errors="coerce")

        if "Time to" not in base_df.columns:
            if "Duration (Min)" in base_df.columns and "Time from" in base_df.columns:
                base_df["Time to"] = base_df["Time from"] + pd.to_timedelta(
                    pd.to_numeric(base_df["Duration (Min)"], errors="coerce").fillna(0.0), unit="m"
                )
            else:
                base_df["Time to"] = base_df["Time from"]
        else:
            base_df["Time to"] = pd.to_datetime(base_df["Time to"], errors="coerce")
            na_to = base_df["Time to"].isna()
            if na_to.any() and "Duration (Min)" in base_df.columns:
                base_df.loc[na_to, "Time to"] = base_df.loc[na_to, "Time from"] + pd.to_timedelta(
                    pd.to_numeric(base_df.loc[na_to, "Duration (Min)"], errors="coerce").fillna(0.0), unit="m"
                )

    loss_cols = [
        c for c in (
            "Lost kWh",
            "Calculated Lost kWh",
            "Calculated Lost kWh (IEC)",
            "Calculated Lost kWh (Standart)",
            "Calculated Lost kWh (Selected)",
        )
        if not base_df.empty and c in base_df.columns
    ]

    synthetic_rows: List[Dict[str, Any]] = []
    cur_now = now_dt or _istanbul_now()

    for _, m_row in df_major.iterrows():
        m_dict = m_row.to_dict()
        eff = _compute_effective_record_values(m_dict, now_dt=cur_now)
        # Güç Kısıtı (Derate) kayıtları türbin duruşu olmadığı için ham stop event loglarını EZMEZ
        if eff.get("is_derate"):
            continue
        m_start: pd.Timestamp = eff["start_ts"]
        m_end: pd.Timestamp = eff["end_ts"]
        turb = str(m_dict["turbine"]).strip()

        if m_end <= m_start:
            continue

        # 1. Çakışan ham eventleri ez / sınırda kırp
        if not base_df.empty and "Turbine" in base_df.columns and "Time from" in base_df.columns:
            turb_mask = base_df["Turbine"].astype(str).str.strip() == turb
            overlap_mask = (
                turb_mask
                & base_df["Time from"].notna()
                & base_df["Time to"].notna()
                & (base_df["Time to"] > m_start)
                & (base_df["Time from"] < m_end)
            )
            if overlap_mask.any():
                df_ov = base_df[overlap_mask].copy()
                base_df = base_df[~overlap_mask].copy()

                split_rows: List[pd.Series] = []
                for _, erow in df_ov.iterrows():
                    e_s = erow["Time from"]
                    e_e = erow["Time to"]
                    orig_min = max(1e-6, (e_e - e_s).total_seconds() / 60.0)

                    # Sol parça [e_s, m_start]
                    if e_s < m_start:
                        left = erow.copy()
                        left["Time to"] = m_start
                        kept_min = max(0.0, (m_start - e_s).total_seconds() / 60.0)
                        ratio = min(1.0, kept_min / orig_min)
                        if "Duration (Min)" in left.index:
                            left["Duration (Min)"] = kept_min
                        if "Duration" in left.index:
                            left["Duration"] = _format_hms(kept_min)
                        for lc in loss_cols:
                            if pd.notna(left[lc]):
                                left[lc] = float(left[lc]) * ratio
                        if kept_min > 0.01:
                            split_rows.append(left)

                    # Sağ parça [m_end, e_e]
                    if e_e > m_end:
                        right = erow.copy()
                        right["Time from"] = m_end
                        kept_min = max(0.0, (e_e - m_end).total_seconds() / 60.0)
                        ratio = min(1.0, kept_min / orig_min)
                        if "Duration (Min)" in right.index:
                            right["Duration (Min)"] = kept_min
                        if "Duration" in right.index:
                            right["Duration"] = _format_hms(kept_min)
                        for lc in loss_cols:
                            if pd.notna(right[lc]):
                                right[lc] = float(right[lc]) * ratio
                        if kept_min > 0.01:
                            split_rows.append(right)

                if split_rows:
                    base_df = pd.concat([base_df, pd.DataFrame(split_rows)], ignore_index=True)

        # 2. Majör duruş kaydını event log formatında ekle
        tag = "DEVAM EDİYOR" if int(m_dict.get("is_ongoing") or 0) else "TAMAMLANDI"
        comp = str(m_dict.get("component") or "Majör Komponent")
        reason = str(m_dict.get("damage_reason") or comp)
        synthetic_rows.append(
            {
                "Turbine": turb,
                "Category": str(m_dict.get("category") or "Majör Komponent Hasarı"),
                "Duration": _format_hms(eff["duration_min"]),
                "Event": f"MAJÖR-{m_dict['id']}",
                "Event text": f"[MAJÖR DURUŞ - {comp}] {reason} ({tag})",
                "Lost kWh": eff["lost_kwh"],
                "Comment": str(m_dict.get("notes") or ""),
                "Time from": m_start,
                "Time to": m_end,
                "Duration (Min)": eff["duration_min"],
                "Calculated Lost kWh (IEC)": eff["lost_kwh_iec"],
                "Calculated Lost kWh (Standart)": eff["lost_kwh"],
                "Calculated Lost kWh": eff["lost_kwh"],
                "Calculated Lost kWh (Selected)": eff["lost_kwh"],
                "Veri Durumu": f"Majör Duruş ({eff['loss_source']})",
                "Is_Major_Downtime": True,
                "Major_Component": comp,
            }
        )

    if synthetic_rows:
        df_syn = pd.DataFrame(synthetic_rows)
        if base_df.empty:
            out_df = df_syn
        else:
            out_df = pd.concat([base_df, df_syn], ignore_index=True)
        if "Time from" in out_df.columns:
            out_df = out_df.sort_values("Time from").reset_index(drop=True)
        out_df.attrs["major_overrides_applied"] = True
        return out_df

    base_df.attrs["major_overrides_applied"] = True
    return base_df


def preview_overridden_events(
    plant_name: str,
    turbine: str,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
) -> pd.DataFrame:
    """Kullanıcı formda tarih aralığını seçerken ezilecek ham event loglarını önizler."""
    try:
        from config.data_paths import oku_event
        ev_path = Path(str(oku_event(plant_name)))
        if not ev_path.exists():
            return pd.DataFrame()
        df_ev = pd.read_parquet(str(ev_path))
        if df_ev.empty or "Turbine" not in df_ev.columns or "Time from" not in df_ev.columns:
            return pd.DataFrame()
        df_ev = df_ev[df_ev["Turbine"].astype(str).str.strip() == str(turbine).strip()].copy()
        df_ev["Time from"] = pd.to_datetime(df_ev["Time from"], errors="coerce")
        if "Time to" in df_ev.columns:
            df_ev["Time to"] = pd.to_datetime(df_ev["Time to"], errors="coerce").fillna(df_ev["Time from"])
        else:
            df_ev["Time to"] = df_ev["Time from"]
        mask = (df_ev["Time to"] > start_ts) & (df_ev["Time from"] < end_ts)
        return df_ev[mask].sort_values("Time from").reset_index(drop=True)
    except Exception:
        return pd.DataFrame()


def get_major_downtimes_summary_for_period(
    plant_name: str,
    start_date: Any,
    end_date: Any,
    now_dt: Optional[datetime.datetime] = None,
) -> pd.DataFrame:
    """
    Yönetici Özeti için ağır SCADA/Event Parquet yüklemeden doğrudan major_downtimes.db'den
    seçili dönemle kesişen majör duruş özet tablosunu (dönem içi kırpılmış saat & kayıp) üretir.
    """
    df_m = list_major_downtimes(plant_id=plant_name, include_archived=False)
    if df_m.empty:
        return pd.DataFrame()

    p_start = pd.Timestamp(start_date)
    p_end = pd.Timestamp(end_date) + pd.Timedelta(days=1)
    cur_now = now_dt or _istanbul_now()

    rows: List[Dict[str, Any]] = []
    for rd in df_m.to_dict("records"):
        eff = _compute_effective_record_values(rd, now_dt=cur_now)
        m_s, m_e = eff["start_ts"], eff["end_ts"]
        if m_e <= p_start or m_s >= p_end:
            continue

        clip_s = max(m_s, p_start)
        clip_e = min(m_e, p_end)
        clip_hours = max(0.0, (clip_e - clip_s).total_seconds() / 3600.0)
        tot_hours = max(1e-6, eff["duration_min"] / 60.0)
        # Dönem kesiti gerçek kayıpla hesaplanır (doğrusal saat oranı yalnızca yedek).
        try:
            _clip_calc = compute_major_downtime_loss(
                str(rd["plant_id"]), str(rd["turbine"]),
                clip_s, clip_e, power_limit_kw=eff.get("power_limit_kw"),
            )
            clip_mwh = float(_clip_calc["lost_kwh"]) / 1000.0
        except Exception:
            clip_mwh = (eff["lost_kwh"] / 1000.0) * min(1.0, clip_hours / tot_hours)

        is_der = bool(eff.get("is_derate"))
        lim_kw = eff.get("power_limit_kw")
        tip_lbl = f"⚡ Güç Kısıtı ({lim_kw:g} kW)" if (is_der and lim_kw is not None) else ("⚡ Güç Kısıtı" if is_der else "🛑 Tam Duruş")
        rows.append(
            {
                "ID": rd["id"],
                "Türbin": rd["turbine"],
                "Tip": tip_lbl,
                "Is_Derate": bool(is_der),
                "Komponent": rd["component"],
                "Hasar / Duruş Nedeni": rd["damage_reason"],
                "Başlangıç": m_s.strftime("%d.%m.%Y %H:%M"),
                "Bitiş": "Devam Ediyor (Güncel)" if int(rd.get("is_ongoing") or 0) else m_e.strftime("%d.%m.%Y %H:%M"),
                "Durum": "🔴 Devam Ediyor" if int(rd.get("is_ongoing") or 0) else "✅ Tamamlandı",
                "Dönem İçi Duruş (Saat)": 0.0 if is_der else round(clip_hours, 1),
                "Dönem İçi Kısıt (Saat)": round(clip_hours, 1) if is_der else 0.0,
                "Toplam Süre (Gün)": round(tot_hours / 24.0, 1),
                "Dönem İçi Kayıp (MWh)": round(clip_mwh, 1),
                "Hesap Kaynağı": eff["loss_source"],
            }
        )
    return pd.DataFrame(rows)


def parse_major_downtimes_excel(file_obj: Any) -> Tuple[pd.DataFrame, List[str]]:
    """
    Standart 'Majör Duruş Listesi' Excel şablonunu okur, normalize eder ve
    önizleme/import için hazır DataFrame + uyarı listesi döner.
    """
    warnings: List[str] = []
    xls = pd.ExcelFile(file_obj)
    target_sheet = "Majör Duruş Listesi" if "Majör Duruş Listesi" in xls.sheet_names else xls.sheet_names[0]
    df_raw = pd.read_excel(xls, sheet_name=target_sheet)
    if df_raw.empty:
        return pd.DataFrame(), ["Seçilen Excel sayfası boş."]

    # Esnek sütun eşleştirme
    col_map: Dict[str, str] = {}
    for c in df_raw.columns:
        cl = str(c).strip().lower()
        if cl in ("santral", "plant", "plant_id"):
            col_map["plant_id"] = c
        elif cl in ("türbin", "turbin", "turbine", "türbin no"):
            col_map["turbine"] = c
        elif "komponent" in cl or cl == "component":
            col_map["component"] = c
        elif "kategori" in cl or cl == "category":
            col_map["category"] = c
        elif "devam ediyor" in cl or cl == "is_ongoing":
            col_map["is_ongoing"] = c
        elif cl == "durum" or cl == "status":
            col_map["status"] = c
        elif "başlangıç" in cl or "baslangic" in cl or "stop tarihi" in cl or cl == "start_ts":
            col_map["start_ts"] = c
        elif "bitiş" in cl or "bitis" in cl or "tam yüke geçiş" in cl or cl == "end_ts":
            col_map["end_ts"] = c
        elif "hasar" in cl or "neden" in cl or "açıklama" in cl or cl == "damage_reason":
            col_map["damage_reason"] = c
        elif "not" in cl or cl == "notes":
            col_map["notes"] = c
        elif "manuel" in cl and "mwh" in cl:
            col_map["manual_mwh"] = c

    req_missing = [k for k in ("plant_id", "turbine", "start_ts") if k not in col_map]
    if req_missing:
        return pd.DataFrame(), [f"Gerekli sütunlar bulunamadı: {', '.join(req_missing)}"]

    norm_rows: List[Dict[str, Any]] = []
    for idx, r in df_raw.iterrows():
        s_dt = pd.to_datetime(r[col_map["start_ts"]], errors="coerce")
        if pd.isna(s_dt):
            warnings.append(f"Satır {idx + 2}: geçersiz başlangıç tarihi atlandı.")
            continue

        e_dt = pd.to_datetime(r[col_map["end_ts"]], errors="coerce") if "end_ts" in col_map else pd.NaT
        ong_raw = str(r[col_map["is_ongoing"]]).strip().lower() if "is_ongoing" in col_map else ""
        st_raw = str(r[col_map["status"]]).strip().lower() if "status" in col_map else ""
        is_ongoing = (
            pd.isna(e_dt)
            or ong_raw in ("evet", "true", "1", "yes")
            or "devam" in st_raw
        )

        turb_raw = str(r[col_map["turbine"]]).strip()
        if turb_raw.isdigit():
            turb_raw = f"WTG{int(turb_raw):02d}"

        man_kwh = None
        if "manual_mwh" in col_map and pd.notna(r[col_map["manual_mwh"]]):
            try:
                man_kwh = float(str(r[col_map["manual_mwh"]]).replace(",", ".")) * 1000.0
            except ValueError:
                man_kwh = None

        reason_val = str(r[col_map["damage_reason"]]).strip() if "damage_reason" in col_map and pd.notna(r[col_map["damage_reason"]]) else ""
        comp_val = str(r[col_map["component"]]).strip() if "component" in col_map and pd.notna(r[col_map["component"]]) else "Diğer Majör Komponent"
        cat_val = str(r[col_map["category"]]).strip() if "category" in col_map and pd.notna(r[col_map["category"]]) else "Majör Komponent Hasarı"
        notes_val = str(r[col_map["notes"]]).strip() if "notes" in col_map and pd.notna(r[col_map["notes"]]) else ""

        norm_rows.append(
            {
                "plant_id": str(r[col_map["plant_id"]]).strip(),
                "turbine": turb_raw,
                "component": comp_val,
                "category": cat_val,
                "damage_reason": reason_val or comp_val,
                "start_ts": s_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "end_ts": None if is_ongoing else e_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "is_ongoing": 1 if is_ongoing else 0,
                "manual_lost_kwh": man_kwh,
                "notes": notes_val,
                "status": "Aktif" if is_ongoing else "Tamamlandı",
            }
        )

    return pd.DataFrame(norm_rows), warnings


def import_major_downtimes_from_excel(
    file_obj: Any,
    created_by: str = "",
    compute_losses: bool = True,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Temiz Excel şablonundaki kayıtları (plant_id, turbine, start_ts) anahtarıyla
    duplike oluşturmadan major_downtimes.db içine aktarır / günceller.
    """
    from repositories.major_downtime_repo import upsert_major_downtime

    df_norm, warnings = parse_major_downtimes_excel(file_obj)
    if df_norm.empty:
        return {"inserted": 0, "updated": 0, "warnings": warnings}

    df_existing = list_major_downtimes(plant_id=None, include_archived=True, db_path=db_path)
    existing_map: Dict[Tuple[str, str, str], int] = {}
    if not df_existing.empty:
        for _, er in df_existing.iterrows():
            key = (str(er["plant_id"]).strip(), str(er["turbine"]).strip(), str(er["start_ts"]).strip())
            existing_map[key] = int(er["id"])

    now_dt = _istanbul_now().replace(second=0, microsecond=0)
    inserted = 0
    updated = 0

    for _, row in df_norm.iterrows():
        rd = row.to_dict()
        key = (rd["plant_id"], rd["turbine"], rd["start_ts"])
        existing_id = existing_map.get(key)

        if rd.get("manual_lost_kwh") is not None:
            rd["computed_lost_kwh"] = float(rd["manual_lost_kwh"])
            rd["loss_source"] = "Manuel Giriş"
        elif compute_losses:
            s_ts = pd.to_datetime(rd["start_ts"])
            e_ts = pd.Timestamp(now_dt) if rd["is_ongoing"] else pd.to_datetime(rd["end_ts"])
            calc = compute_major_downtime_loss(rd["plant_id"], rd["turbine"], s_ts, e_ts)
            rd["computed_lost_kwh"] = calc["lost_kwh"]
            rd["loss_source"] = calc["source"]
        else:
            rd["computed_lost_kwh"] = 0.0
            rd["loss_source"] = "Bekliyor"

        rd["created_by"] = created_by
        if existing_id:
            rd["id"] = existing_id
            upsert_major_downtime(rd, db_path=db_path)
            updated += 1
        else:
            upsert_major_downtime(rd, db_path=db_path)
            inserted += 1

    return {"inserted": inserted, "updated": updated, "warnings": warnings}
