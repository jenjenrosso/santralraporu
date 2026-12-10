"""
Majör Komponent Duruşları İş Mantığı, Kayıp Üretim Hesaplayıcı ve Event Log Ezme Motoru.
Borusan EnBW Enerji — Santral İşletme & Raporlama Platformu

Temel İlkeler:
1. Ham event.parquet dosyası ASLA değiştirilmez; ezme işlemi okuma/raporlama anında
   uygulanır (`apply_major_downtime_overrides`).
2. Devam eden (`is_ongoing=1`) majör duruşlar için bitiş zamanı otomatik olarak güncel
   saate (`now_dt`) kadar uzatılır.
3. Kayıp MWh hesabı öncelik sırası (sıfır uydurma) — 4 kademeli rüzgar kaskadı:
   - Kullanıcı manuel değer girdiyse -> `Manuel`
   - Kademe 1: hedef türbinin kendi 10-dk SCADA rüzgarı -> `SCADA + Güç Eğrisi`
   - Kademe 2: 3D en yakın komşu türbin(ler)in 10-dk SCADA rüzgarı -> `Komşu SCADA + Güç Eğrisi`
   - Kademe 3: yerel Open-Meteo ERA5 saatlik rüzgarı -> `Open-Meteo + Güç Eğrisi`
   - Ara kademeler birlikte kullanıldıysa `... (Hibrit)`; kapsam <%95 ise `(%XX kapsam)` eki.
   - Kademe 4 (`allow_remote_fetch=True` ile): arşivden uzaktan ERA5 tamamlama.
"""
from __future__ import annotations

import datetime
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from repositories.major_downtime_repo import list_major_downtimes

logger = logging.getLogger(__name__)

from utils.time_helpers import istanbul_now as _istanbul_now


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


_PC_MASTER_CACHE: Dict[tuple, tuple] = {}
_PC_MASTER_CACHE_MAX = 4


def _load_pc_master_cached(master_xlsx: str) -> tuple:
    """PowerCurveMaster.xlsx ayrıştırmasını (path, mtime) anahtarıyla önbellekler.

    compute_major_downtime_loss her kayıtta bu dosyayı openpyxl ile yeniden
    açıyordu (yüzlerce kayıtta on saniyeler). mtime değişince otomatik tazelenir.
    Dönen sözlükler salt-okunur kabul edilir (çağıranlar yalnızca okur).
    """
    try:
        from loaders.metadata_loader import load_power_curve_master
    except Exception:
        return {}, {}
    try:
        _mt = float(os.path.getmtime(master_xlsx)) if os.path.exists(master_xlsx) else -1.0
    except Exception:
        _mt = -1.0
    _key = (str(master_xlsx), _mt)
    _hit = _PC_MASTER_CACHE.get(_key)
    if _hit is not None:
        return _hit
    pc_map_all, pc_curves = load_power_curve_master(master_xlsx)
    try:
        if len(_PC_MASTER_CACHE) >= _PC_MASTER_CACHE_MAX:
            _PC_MASTER_CACHE.pop(next(iter(_PC_MASTER_CACHE)))
        _PC_MASTER_CACHE[_key] = (pc_map_all, pc_curves)
    except Exception:
        pass
    return pc_map_all, pc_curves


def _resolve_turbine_power_curve(
    plant_id: str,
    turbine: str,
) -> Tuple[Optional[np.ndarray], Optional[np.ndarray], float]:
    """Türbinin kendi güç eğrisini (wind_m/s, power_kw) ve anma gücünü döner."""
    try:
        from config.data_paths import oku_ortak
        from loaders.metadata_loader import load_turbine_metadata, resolve_turbine_meta

        master_xlsx = str(oku_ortak("PowerCurveMaster.xlsx"))
        if not os.path.exists(master_xlsx):
            master_xlsx = "data/PowerCurveMaster.xlsx"
        pc_map_all, pc_curves = _load_pc_master_cached(master_xlsx)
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
    """SCADA veya imputed parquet'ten YALNIZCA ilgili türbin ve zaman/rüzgar sütunlarını okur.

    Turbine filtresi parquet'e itilir (`turb_col == turbine`) ve `use_threads=False`
    ile düşük RAM'de okunur; üst sınır yarı-açıktır (`< end_ts`).
    """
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

            filters = [
                (t_col, ">=", start_ts.to_pydatetime()),
                (t_col, "<", end_ts.to_pydatetime()),
                (turb_col, "==", str(turbine).strip()),
            ]
            try:
                read_cols = [t_col, turb_col, w_col] + ([ta_col] if ta_col else [])
                df_w = pd.read_parquet(str(p), columns=read_cols, filters=filters, engine="pyarrow", use_threads=False)
            except Exception:
                df_w = pd.read_parquet(str(p), columns=read_cols, use_threads=False)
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


def _scada_time_bounds(plant_id: str) -> Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]:
    """imputed/scada parquet'lerinin kapsadığı [min, max] zaman damgasını döner.

    Satır-grubu istatistikleri üzerinden okunur; dosya yoksa (None, None).
    """
    try:
        import pyarrow.parquet as pq
        from config.data_paths import oku_imputed, oku_scada
    except Exception:
        return None, None
    bounds_min: Optional[pd.Timestamp] = None
    bounds_max: Optional[pd.Timestamp] = None
    for getter in (oku_imputed, oku_scada):
        try:
            p = Path(str(getter(plant_id)))
        except Exception:
            continue
        if not p.exists():
            continue
        try:
            pf = pq.ParquetFile(str(p))
            cols = pf.schema.names
            t_col = next((c for c in cols if any(k in c.lower() for k in ("pctimestamp", "timestamp", "time", "date"))), None)
            if not t_col:
                continue
            t_idx = cols.index(t_col)
            for rg in range(pf.num_row_groups):
                try:
                    stats = pf.metadata.row_group(rg).column(t_idx).statistics
                    if stats is None or not stats.has_min_max:
                        continue
                    _mn = pd.to_datetime(stats.min, errors="coerce")
                    _mx = pd.to_datetime(stats.max, errors="coerce")
                except Exception:
                    continue
                if pd.isna(_mn) or pd.isna(_mx):
                    continue
                if bounds_min is None or _mn < bounds_min:
                    bounds_min = _mn
                if bounds_max is None or _mx > bounds_max:
                    bounds_max = _mx
        except Exception as exc:
            logger.debug("SCADA zaman sınırı okunamadı (%s): %s", plant_id, exc)
    return bounds_min, bounds_max


def _read_neighbor_scada_wind_series(
    plant_id: str,
    turbine: str,
    gap_start: pd.Timestamp,
    gap_end: pd.Timestamp,
    neighbors: List[str],
    scada_bounds: Optional[Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]] = None,
) -> pd.DataFrame:
    """Boşluk aralığında 3D en yakın komşu türbinlerin 10-dk SCADA rüzgarını okur.

    Her zaman damgasında geçerli (`finite`) rüzgarı olan en yakın komşu seçilir;
    sıcaklık varsa taşınır, yoksa çağrı tarafı `fill_missing_temp_from_local_cache`
    uygular. Dönen çerçeve `ts/ws/ta/neighbor` sütunlarını taşır.
    """
    if not neighbors or gap_end <= gap_start:
        return pd.DataFrame()
    try:
        import pyarrow.parquet as pq
        from config.data_paths import oku_imputed, oku_scada
    except Exception:
        return pd.DataFrame()

    if scada_bounds is None:
        scada_bounds = _scada_time_bounds(plant_id)
    b_min, b_max = scada_bounds
    # Boşluk SCADA zaman aralığıyla hiç kesişmiyorsa dosyayı bile açma.
    if b_min is not None and b_max is not None:
        if gap_end <= b_min or gap_start >= b_max:
            return pd.DataFrame()

    _ord = {str(n).strip(): i for i, n in enumerate(neighbors)}
    frames: List[pd.DataFrame] = []
    for fname, getter in (("imputed.parquet", oku_imputed), ("scada.parquet", oku_scada)):
        try:
            p = Path(str(getter(plant_id)))
        except Exception:
            continue
        if not p.exists():
            continue
        try:
            pf = pq.ParquetFile(str(p))
            cols = pf.schema.names
            t_col = next((c for c in cols if any(k in c.lower() for k in ("pctimestamp", "timestamp", "time", "date"))), None)
            turb_col = next((c for c in cols if c.lower() in ("turbine", "türbin", "turbin")), None)
            ta_col = next((c for c in cols if any(k in c.lower() for k in ("ambienttemp", "ambient temp", "dış ortam", "sicaklik", "temperature")) and not any(ex in c.lower() for ex in ("phase", "bearing", "gear", "gen"))), None)
            w_col = next(
                (c for c in cols
                 if any(k in c.lower() for k in ("wind speed", "windspeed", "wind_speed", "rüzgar hız", "ruzgar hiz", "ws"))
                 and not any(bad in c.lower() for bad in ("dir", "yön", "yon", "std", "min", "max"))),
                None,
            )
            if not w_col:
                w_col = next(
                    (c for c in cols
                     if any(k in c.lower() for k in ("wind", "rüzgar", "ruzgar"))
                     and not any(bad in c.lower() for bad in ("dir", "yön", "yon", "std", "min", "max"))),
                    None,
                )
            if not t_col or not turb_col or not w_col:
                continue
            read_cols = [t_col, turb_col, w_col] + ([ta_col] if ta_col else [])
            # 45 günlük bloklar: eski yılların aylık boşluklarında RAM'i sınırlar.
            blk_s = gap_start
            while blk_s < gap_end:
                blk_e = min(blk_s + pd.Timedelta(days=45), gap_end)
                try:
                    df_b = pd.read_parquet(
                        str(p), columns=read_cols,
                        filters=[(t_col, ">=", blk_s.to_pydatetime()), (t_col, "<", blk_e.to_pydatetime())],
                        engine="pyarrow",
                        use_threads=False,
                    )
                except Exception:
                    blk_s = blk_e
                    continue
                if not df_b.empty:
                    frames.append(df_b.rename(columns={t_col: "_t", turb_col: "_tb", w_col: "_w", **(({ta_col: "_a"}) if ta_col else {})}))
                    if ta_col is None:
                        frames[-1]["_a"] = np.nan
                blk_s = blk_e
                del df_b
        except Exception as exc:
            logger.debug("Komşu SCADA rüzgar okuma atlandı (%s/%s): %s", plant_id, fname, exc)
        if frames:
            break  # imputed varsa scada'ya inme
    if not frames:
        return pd.DataFrame()
    df_n = pd.concat(frames, ignore_index=True)
    del frames
    df_n["_t"] = pd.to_datetime(df_n["_t"], errors="coerce")
    df_n["_w"] = pd.to_numeric(df_n["_w"], errors="coerce")
    df_n["_a"] = pd.to_numeric(df_n["_a"], errors="coerce")
    df_n["_tb"] = df_n["_tb"].astype(str).str.strip()
    df_n = df_n.dropna(subset=["_t", "_w"])
    df_n = df_n[(df_n["_t"] >= gap_start) & (df_n["_t"] < gap_end)]
    df_n = df_n[df_n["_tb"].isin(set(_ord))]
    if df_n.empty:
        return pd.DataFrame()
    df_n["_rank"] = df_n["_tb"].map(_ord).fillna(10 ** 6).astype(int)
    df_n = df_n.sort_values(["_t", "_rank"]).drop_duplicates(subset=["_t"], keep="first").sort_values("_t")
    out = df_n.rename(columns={"_t": "ts", "_w": "ws", "_a": "ta", "_tb": "neighbor"})[["ts", "ws", "ta", "neighbor"]]
    return out.reset_index(drop=True)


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
        df_om = pd.read_parquet(
            str(om_path),
            columns=["Plant", "PCTimeStamp", "WindSpeed"],
            filters=[("Plant", "==", str(plant_id))],
            engine="pyarrow",
            use_threads=False,
        )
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


def _ensure_open_meteo_cache_for_gaps(
    plant_id: str,
    gaps: List[Tuple[int, int]],
) -> int:
    """Boşlukların takvim yılı bloklarını Open-Meteo ERA5 arşivinden indirip önbelleğe yazar.

    Yalnızca `allow_remote_fetch=True` yolundan çağrılır. Ağ/SSL hatasında çökmez;
    indirilen saat sayısını döner.
    """
    if not gaps:
        return 0
    try:
        from loaders.metadata_loader import load_turbine_metadata
        from loaders.meteo_service import get_open_meteo_data
    except Exception as exc:
        logger.warning("Open-Meteo tamamlayıcı yüklenemedi (%s): %s", plant_id, exc)
        return 0
    try:
        meta_all = load_turbine_metadata() or {}
        pmeta = meta_all.get(plant_id, {}) if isinstance(meta_all, dict) else {}
        lats, lons = [], []
        if isinstance(pmeta, dict):
            for _tm in pmeta.values():
                if isinstance(_tm, dict) and _tm.get("latitude") is not None and _tm.get("longitude") is not None:
                    try:
                        lats.append(float(_tm.get("latitude")))
                        lons.append(float(_tm.get("longitude")))
                    except Exception:
                        continue
        if not lats or not lons:
            logger.warning("Koordinat yok, Open-Meteo tamamlanamadı (%s).", plant_id)
            return 0
        lat = float(sum(lats) / len(lats))
        lon = float(sum(lons) / len(lons))
    except Exception as exc:
        logger.warning("Koordinat çözülemedi (%s): %s", plant_id, exc)
        return 0
    # Boşlukları yıla göre blokla; gelecek tarihler hariç tutulur.
    today = pd.Timestamp(_istanbul_now().date()) + pd.Timedelta(days=1)
    years: Dict[int, List[Tuple[pd.Timestamp, pd.Timestamp]]] = {}
    for _gs, _ge in gaps:
        try:
            s_ts = pd.Timestamp(_gs, unit="s")
            e_ts = pd.Timestamp(_ge, unit="s")
        except Exception:
            continue
        if e_ts <= s_ts:
            continue
        if s_ts >= today:
            continue
        e_ts = min(e_ts, today)
        for _yr in range(s_ts.year, e_ts.year + 1):
            blk_s = max(s_ts, pd.Timestamp(f"{_yr}-01-01"))
            blk_e = min(e_ts, pd.Timestamp(f"{_yr + 1}-01-01"))
            if blk_e > blk_s:
                years.setdefault(_yr, []).append((blk_s, blk_e))
    fetched = 0
    for _yr in sorted(years):
        blk_s = min(s for s, _ in years[_yr])
        blk_e = max(e for _, e in years[_yr])
        try:
            _df = get_open_meteo_data(plant_id, lat, lon, blk_s, blk_e)
            if _df is not None and not _df.empty:
                fetched += int(len(_df))
        except Exception as exc:
            logger.warning("Open-Meteo ERA5 indirme hatası (%s %s): %s", plant_id, _yr, exc)
            continue
    return fetched


def compute_major_downtime_loss(
    plant_id: str,
    turbine: str,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
    power_limit_kw: Optional[float] = None,
    allow_remote_fetch: bool = False,
) -> Dict[str, Any]:
    """
    [start_ts, end_ts] aralığı için 4 kademeli rüzgar kaskadı + türbin güç eğrisi
    üzerinden fiziksel kayıp üretimi (kWh) hesaplar. Hedef türbinin KENDİ güç
    eğrisi + KENDİ `h_alt`/`rho_ref` değerleriyle Standart + IEC ayrı hesaplanır:
    - Kademe 1: hedefin kendi 10-dk SCADA rüzgarı
    - Kademe 2: 3D en yakın komşu türbin(ler)in 10-dk SCADA rüzgarı
    - Kademe 3: yerel Open-Meteo ERA5 saatlik rüzgarı
    - Kademe 4 (`allow_remote_fetch=True` iken): Open-Meteo ERA5 arşivinden
      uzaktan tamamlama + önbelleğe kalıcı yazma
    - Tam Duruş (`power_limit_kw is None`): kayıp = P_eğri(v)
    - Güç Kısıtı (`power_limit_kw >= 0`): kayıp = max(0, P_eğri(v) - power_limit_kw)
    Not: normal sayfa/rapor render'ları `allow_remote_fetch=False` ile ağa çıkmaz.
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

    def _integrate(df_w: pd.DataFrame, s0: int, s1: int, frac_mode: str) -> Tuple[float, float, float, List[Tuple[int, int]]]:
        """10-dk/dk ya da saatlik rüzgar çerçevesini slot-çakışmasıyla entegre eder.

        Dönüş: (kwh_std, kwh_iec, hours, covered_intervals). Sıcaklık yoksa
        `fill_missing_temp_from_local_cache` + 15.0 °C yedeği kullanılır.
        """
        if df_w is None or df_w.empty:
            return 0.0, 0.0, 0.0, []
        # Rüzgarı NaN olan dilimler veri boşluğudur: kapsam dışı bırakılır ve
        # üst kademelerce (komşu/Open-Meteo) doldurulur (eski davranış korunur).
        _df = df_w.dropna(subset=["ts"]).copy()
        _df["ws"] = pd.to_numeric(_df["ws"], errors="coerce")
        _df = _df.dropna(subset=["ws"])
        if _df.empty:
            return 0.0, 0.0, 0.0, []
        _ts = pd.to_datetime(_df["ts"]).values.astype('datetime64[s]').astype('int64')
        _ws = _df["ws"].to_numpy(dtype=float)
        if "ta" in _df.columns:
            _ta = pd.to_numeric(_df["ta"], errors='coerce').to_numpy(dtype=float)
        else:
            _ta = np.full(len(_df), np.nan)
        try:
            from loaders.meteo_service import fill_missing_temp_from_local_cache
            _ta = np.asarray(fill_missing_temp_from_local_cache(_df["ts"].values, _ta, plant_name=plant_id, fallback_c=15.0), dtype=float)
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
        _step = float(np.median(_pos)) if len(_pos) else (3600.0 if frac_mode == "hourly" else 600.0)
        _ends = np.minimum(np.append(_ts[1:], _ts[-1] + _step), _ts + 3600.0)
        _ov = np.maximum(0.0, (np.minimum(s1, _ends) - np.maximum(s0, _ts))) / 3600.0
        _lost = np.clip(_pw - lim_kw, 0.0, None) if lim_kw is not None else np.clip(_pw, 0.0, None)
        _lost_iec = np.clip(_pw_iec - lim_kw, 0.0, None) if lim_kw is not None else np.clip(_pw_iec, 0.0, None)
        _cov: List[Tuple[int, int]] = []
        for a, b in zip(np.maximum(s0, _ts), np.minimum(s1, _ends)):
            if b > a:
                _cov.append((int(a), int(b)))
        return float(np.sum(_lost * _ov)), float(np.sum(_lost_iec * _ov)), float(np.sum(_ov)), _cov

    def _gaps_from(covered: List[Tuple[int, int]], s0i: int, s1i: int) -> List[Tuple[int, int]]:
        _gaps: List[Tuple[int, int]] = []
        try:
            _cur = s0i
            for a, b in sorted(covered):
                if a > _cur:
                    _gaps.append((_cur, min(a, s1i)))
                _cur = max(_cur, b)
                if _cur >= s1i:
                    break
            if _cur < s1i:
                _gaps.append((_cur, s1i))
        except Exception:
            _gaps = []
        return _gaps

    _s0 = int(start_ts.to_datetime64().astype('datetime64[s]').astype('int64'))
    _s1 = int(end_ts.to_datetime64().astype('datetime64[s]').astype('int64'))

    # ---- Kademe 1: hedefin kendi SCADA rüzgarı ----
    df_sc = _read_scada_wind_series(plant_id, turbine, start_ts, end_ts)
    scada_kwh, scada_kwh_iec, scada_hours, _covered = _integrate(df_sc, _s0, _s1, "slot")
    _gaps = _gaps_from(_covered, _s0, _s1)

    # ---- Kademe 2: 3D en yakın komşu SCADA rüzgarı ----
    neighbor_kwh, neighbor_kwh_iec, neighbor_hours = 0.0, 0.0, 0.0
    if _gaps and (total_hours - scada_hours) > 0.25:
        try:
            from calculators.imputation import get_turbine_neighbors
            from loaders.metadata_loader import load_turbine_metadata
            _pmeta = (load_turbine_metadata().get(plant_id, {}) or {})
            _neighbors = get_turbine_neighbors(plant_id, turbine, _pmeta) or []
        except Exception:
            _neighbors = []
        if _neighbors:
            _sb = _scada_time_bounds(plant_id)
            for _gs, _ge in _gaps:
                if _ge <= _gs:
                    continue
                df_nb = _read_neighbor_scada_wind_series(
                    plant_id, turbine, pd.Timestamp(_gs, unit="s"), pd.Timestamp(_ge, unit="s"),
                    _neighbors, scada_bounds=_sb,
                )
                if df_nb.empty:
                    continue
                _k, _ki, _h, _c = _integrate(df_nb, _gs, _ge, "slot")
                neighbor_kwh += _k
                neighbor_kwh_iec += _ki
                neighbor_hours += _h
                _covered.extend(_c)
            _gaps = _gaps_from(_covered, _s0, _s1)

    # ---- Kademe 4 hazırlığı: uzaktan Open-Meteo tamamlama (yalnızca izinliyken) ----
    if allow_remote_fetch and _gaps and (total_hours - scada_hours - neighbor_hours) > 0.25:
        try:
            _ensure_open_meteo_cache_for_gaps(plant_id, _gaps)
        except Exception as exc:
            logger.warning("Open-Meteo önbellek tamamlama atlandı (%s): %s", plant_id, exc)

    # ---- Kademe 3: yerel Open-Meteo ERA5 ----
    meteo_kwh, meteo_kwh_iec, meteo_hours = 0.0, 0.0, 0.0
    if _gaps and (total_hours - scada_hours - neighbor_hours) > 0.25:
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

    total_kwh = round(scada_kwh + neighbor_kwh + meteo_kwh, 2)
    total_kwh_iec = round(scada_kwh_iec + neighbor_kwh_iec + meteo_kwh_iec, 2)
    cov_pct = min(100.0, ((scada_hours + neighbor_hours + meteo_hours) / total_hours) * 100.0)

    suffix = f" [Derate {lim_kw:g} kW]" if lim_kw is not None else ""
    has_scada = scada_hours > 0
    has_nb = neighbor_hours > 0
    has_om = meteo_hours > 0.25
    if has_scada and (has_nb or has_om):
        if has_nb and has_om:
            base = "SCADA + Komşu + Open-Meteo (Hibrit)"
        elif has_nb:
            base = "SCADA + Komşu (Hibrit)"
        else:
            base = "SCADA + Open-Meteo (Hibrit)"
        src = f"{base}{suffix}"
    elif has_nb and has_om:
        base = "Komşu + Open-Meteo (Hibrit)"
        src = f"{base}{suffix}"
    elif has_scada:
        src = f"SCADA + Güç Eğrisi{suffix}"
    elif has_nb:
        src = f"Komşu SCADA + Güç Eğrisi{suffix}"
    elif meteo_hours > 0:
        src = f"Open-Meteo + Güç Eğrisi{suffix}"
    else:
        src = "Rüzgar Verisi Yok"
    if 0.0 < cov_pct < 95.0 and src != "Rüzgar Verisi Yok":
        src = f"{src} (%{int(cov_pct)} kapsam)"

    return {"lost_kwh": total_kwh, "lost_kwh_iec": total_kwh_iec, "source": src, "coverage_pct": round(cov_pct, 1)}



def refresh_major_downtimes_for_plant(plant_id: Optional[str] = None, force_all: bool = False, allow_remote_fetch: bool = False) -> Dict[str, int]:
    """
    Belirtilen santral (veya plant_id=None ise tüm portföy) için:
    - Manuel giriş yapılmamış (`manual_lost_kwh IS NULL`) ve
    - Henüz tam SCADA ile hesaplanmamış (`Open-Meteo`, `Komşu`, `Hibrit`, `Rüzgar Verisi Yok`,
      `%.. kapsam` etiketli) veya devam eden (`is_ongoing=1`)
    majör duruş / kısıtlama kayıtlarını 4 kademeli motorla yeniden hesaplar.
    `force_all=True` ise manuel olmayan tüm kayıtlar taranır.
    `allow_remote_fetch=True` iken kayıt döngüsünden ÖNCE eksik tarih aralıkları
    Open-Meteo ERA5 arşivinden topluca önbelleğe alınır; döngüde yalnızca yerel
    bellekten hesap yapılır. Yalnızca değer veya kaynak değiştiğinde veritabanına yazar.
    """
    from repositories.major_downtime_repo import upsert_major_downtime

    df = list_major_downtimes(plant_id=plant_id, include_archived=False)
    if df.empty:
        return {"checked": 0, "updated": 0, "upgraded_to_scada": 0, "filled_from_neighbor": 0, "filled_from_meteo": 0}

    now_dt = _istanbul_now()
    checked = 0
    updated = 0
    upgraded_to_scada = 0
    filled_from_neighbor = 0
    filled_from_meteo = 0

    # Toplu Open-Meteo ön-ısıtma: taranacak kayıtların SCADA-dışı tarih aralıklarını
    # santral bazında birleştirip yıllık bloklarla tek seferde önbelleğe al.
    if allow_remote_fetch:
        try:
            _pre_gaps: Dict[str, List[Tuple[int, int]]] = {}
            for _r in df.to_dict("records"):
                if _r.get("manual_lost_kwh") is not None and pd.notna(_r.get("manual_lost_kwh")):
                    continue
                _s = pd.to_datetime(_r.get("start_ts"), errors="coerce")
                if pd.isna(_s):
                    continue
                _e = resolve_effective_end(_r, now_dt=now_dt)
                if _e <= _s:
                    continue
                _s0i = int(_s.to_datetime64().astype('datetime64[s]').astype('int64'))
                _s1i = int(_e.to_datetime64().astype('datetime64[s]').astype('int64'))
                _pre_gaps.setdefault(str(_r.get("plant_id")), []).append((_s0i, _s1i))
            for _pid, _gl in _pre_gaps.items():
                try:
                    _ensure_open_meteo_cache_for_gaps(_pid, _gl)
                except Exception as exc:
                    logger.warning("Toplu Open-Meteo ön-ısıtma atlandı (%s): %s", _pid, exc)
        except Exception as exc:
            logger.warning("Toplu ön-ısıtma hazırlığı atlandı: %s", exc)

    for _, r in df.iterrows():
        rec = r.to_dict()
        # Manuel girilen kayıtlara asla dokunma
        if rec.get("manual_lost_kwh") is not None and pd.notna(rec.get("manual_lost_kwh")):
            continue

        prev_src = str(rec.get("loss_source") or "").strip()
        is_open = bool(int(rec.get("is_ongoing") or 0))
        if not force_all and not is_open and prev_src.startswith("SCADA + Güç Eğrisi") and ("kapsam)" not in prev_src):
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
            allow_remote_fetch=False,
        )
        new_kwh = float(calc["lost_kwh"])
        new_src = str(calc["source"])
        prev_kwh = float(rec.get("computed_lost_kwh") or 0.0)

        if abs(new_kwh - prev_kwh) >= 0.5 or new_src != prev_src:
            rec["computed_lost_kwh"] = new_kwh
            rec["loss_source"] = new_src
            # Sistem arka plan yenilemesi: insan duzenleme izini (updated_at/by) ezme.
            upsert_major_downtime(rec, preserve_audit=True)
            updated += 1
            if ("SCADA" in new_src) and ("SCADA" not in prev_src):
                upgraded_to_scada += 1
            if "Komşu" in new_src:
                filled_from_neighbor += 1
            if "Open-Meteo" in new_src:
                filled_from_meteo += 1

    return {"checked": checked, "updated": updated, "upgraded_to_scada": upgraded_to_scada, "filled_from_neighbor": filled_from_neighbor, "filled_from_meteo": filled_from_meteo}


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
    elif bool(int(row.get("is_ongoing") or 0)):
        # Devam eden kayıtlar: 5-dk TTL önbellek (ucu `now` ile uzar; sayfa
        # yenilemelerinde parquet tekrar okunmaz).
        _ock = (str(row.get("plant_id")), str(row.get("turbine")),
                str(row.get("start_ts")), str(row.get("event_type")),
                str(power_limit_kw))
        _now_m = time.monotonic()
        _ohit = _ONGOING_LOSS_CACHE.get(_ock)
        if _ohit is not None and _now_m < float(_ohit[0]):
            lost_kwh, lost_kwh_iec, loss_source = _ohit[1]
        else:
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
            try:
                if len(_ONGOING_LOSS_CACHE) >= 512:
                    _ONGOING_LOSS_CACHE.pop(next(iter(_ONGOING_LOSS_CACHE)))
                _ONGOING_LOSS_CACHE[_ock] = (_now_m + 300.0, (lost_kwh, lost_kwh_iec, loss_source))
            except Exception:
                pass
    elif not row.get("loss_source"):
        # Kaynağı hesaplanmamış kapalı kayıt: tek seferlik dinamik hesapla.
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

    # Hızlı yol: taban event aralığıyla kesişmeyen majör kayıtları döngüye sokma
    # (Bandırma'nın 163 eski kaydı için 163× kopya/hesap kalkar). Ucu açık
    # (ongoing/end_ts yok) kayıtlar her zaman adaydır; taban boşsa eleme yok.
    if not base_df.empty and "Time from" in base_df.columns and "Time to" in base_df.columns:
        try:
            _ov_min = base_df["Time from"].min()
            _ov_max = base_df["Time to"].max()
        except Exception:
            _ov_min, _ov_max = None, None
        if _ov_min is not None and _ov_max is not None and pd.notna(_ov_min) and pd.notna(_ov_max):
            def _m_overlaps(_r) -> bool:
                try:
                    _s = pd.to_datetime(_r.get("start_ts"), errors="coerce")
                    if pd.isna(_s):
                        return True
                    if bool(int(_r.get("is_ongoing") or 0)) or not str(_r.get("end_ts") or "").strip():
                        return True
                    _e = pd.to_datetime(_r.get("end_ts"), errors="coerce")
                    if pd.isna(_e):
                        return True
                    return not (_e <= _ov_min or _s >= _ov_max)
                except Exception:
                    return True
            try:
                df_major = df_major[df_major.apply(_m_overlaps, axis=1)]
            except Exception:
                pass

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
    use_cache: bool = True,
) -> pd.DataFrame:
    """
    Yönetici Özeti için ağır SCADA/Event Parquet yüklemeden doğrudan major_downtimes.db'den
    seçili dönemle kesişen majör duruş özet tablosunu (dönem içi kırpılmış saat & kayıp) üretir.

    Hızlı yol: dönemle kesişmeyen kayıtlar 0 ms'de elenir; dönemin tamamen içinde
    kalan kapalı kayıtlar için DB'deki hazır kayıp doğrudan kullanılır (compute
    çalışmaz). Yalnızca dönem sınırını kesen veya devam eden kayıtlarda kesit
    hesabı yapılır. Sonuçlar
    (plant, start, end, major_db_mtime, scada_mtime, om_mtime) anahtarıyla
    TTL önbelleğinde tutulur.
    """
    p_start = pd.Timestamp(start_date)
    p_end = pd.Timestamp(end_date) + pd.Timedelta(days=1)

    def _mtime_of(getter, *args) -> float:
        try:
            return float(os.path.getmtime(str(getter(*args))))
        except Exception:
            return 0.0

    _cache_key = None
    if use_cache:
        try:
            from repositories.major_downtime_repo import _db_path as _mdb_path_fn  # type: ignore
            _mdb = str(_mdb_path_fn())
        except Exception:
            try:
                from config.data_paths import oku_ortak as _oo
                _mdb = str(_oo("major_downtimes.db"))
            except Exception:
                _mdb = ""
        try:
            from config.data_paths import oku_scada as _os, oku_ortak as _oo2
            _sm = _mtime_of(_os, plant_name)
            _om = _mtime_of(_oo2, "open_meteo_cache.parquet")
        except Exception:
            _sm, _om = 0.0, 0.0
        try:
            _mm = float(os.path.getmtime(_mdb)) if _mdb and os.path.exists(_mdb) else 0.0
        except Exception:
            _mm = 0.0
        _cache_key = (str(plant_name), p_start.isoformat(), p_end.isoformat(), _mm, _sm, _om)
        _hit = _SUMMARY_CACHE.get(_cache_key)
        if _hit is not None:
            try:
                _exp, _dfc = _hit
                if time.monotonic() < float(_exp) and _dfc is not None:
                    return _dfc.copy()
            except Exception:
                pass

    df_m = list_major_downtimes(plant_id=plant_name, include_archived=False)
    if df_m.empty:
        return pd.DataFrame()

    cur_now = now_dt or _istanbul_now()

    rows: List[Dict[str, Any]] = []
    for rd in df_m.to_dict("records"):
        # Hızlı yol: kesişme kontrolü önce (eski yıllar 0 ms'de elenir, hesap yok).
        try:
            _ms0 = pd.to_datetime(rd.get("start_ts"), errors="coerce")
        except Exception:
            continue
        if pd.isna(_ms0):
            continue
        _me0 = resolve_effective_end(rd, now_dt=cur_now)
        if _me0 <= p_start or _ms0 >= p_end:
            continue

        clip_s = max(_ms0, p_start)
        clip_e = min(_me0, p_end)
        clip_hours = max(0.0, (clip_e - clip_s).total_seconds() / 3600.0)

        is_open = bool(int(rd.get("is_ongoing") or 0))
        _has_src = bool(str(rd.get("loss_source") or "").strip())
        if not is_open and _has_src and clip_s == _ms0 and clip_e == _me0:
            # Dönemin tamamen içinde kalan kapalı kayıt: DB'deki hazır değer.
            eff = _compute_effective_record_values(rd, now_dt=cur_now)
            m_s, m_e = eff["start_ts"], eff["end_ts"]
            tot_hours = max(1e-6, eff["duration_min"] / 60.0)
            clip_mwh = float(eff["lost_kwh"]) / 1000.0
        else:
            eff = _compute_effective_record_values(rd, now_dt=cur_now)
            m_s, m_e = eff["start_ts"], eff["end_ts"]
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
    _out_df = pd.DataFrame(rows)
    if _cache_key is not None:
        _summary_cache_store(_cache_key, _out_df)
    return _out_df


_SUMMARY_CACHE: Dict[tuple, tuple] = {}
_SUMMARY_TTL_SEC = 120.0
_SUMMARY_CACHE_MAX = 64


_ONGOING_LOSS_CACHE: Dict[tuple, tuple] = {}


def _summary_cache_store(key: tuple, df: "pd.DataFrame") -> None:
    try:
        if len(_SUMMARY_CACHE) >= _SUMMARY_CACHE_MAX:
            _SUMMARY_CACHE.pop(next(iter(_SUMMARY_CACHE)))
        _SUMMARY_CACHE[key] = (time.monotonic() + _SUMMARY_TTL_SEC, df.copy())
    except Exception:
        pass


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
