"""
Plant Data Service
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Bu servis, santral bazlı SCADA ve Olay (Event) parquet verilerinin yüklenmesini,
son 30 günlük hızlı sorgu görünümünün (df_scada_recent) üretilmesini ve
hava yoğunluğu moduna göre kayıp enerjinin ayarlanmasını yönetir.
UI (Sidebar vb.) bileşenlerini veri yükleme ve dönüşüm yükünden arındırır.
"""

import os
import logging
from typing import Tuple, Optional, Dict, Any, List
import pandas as pd
from loaders.parquet_loader import load_parquet_cached
from loaders.metadata_loader import load_power_curve_master
from utils.config_manager import config as plant_config, sort_plant_names

try:
    from config.plant_registry import plant_filename_slug as _slug
except Exception:  # pragma: no cover
    def _slug(p) -> str:
        return str(p or "").replace("/", "_").replace("\\", "_").replace(":", "_").strip()

logger = logging.getLogger("PlantDataService")


def get_power_curve_metadata() -> Tuple[Dict[str, Any], Dict[str, Any], List[str]]:
    """
    PowerCurveMaster.xlsx dosyasını okuyarak santral eşleşmelerini ve güç eğrilerini döner.
    """
    pc_master_path = os.path.join(os.getcwd(), 'data', 'PowerCurveMaster.xlsx')
    try:
        from config.data_paths import oku_ortak as _dp_ortak
        pc_master_path = str(_dp_ortak('PowerCurveMaster.xlsx'))
    except Exception:
        pass
    mapping_dict_all, curves_dict = {}, {}
    site_list = plant_config.get_all_plants()

    if os.path.exists(pc_master_path):
        try:
            mapping_dict_all, curves_dict = load_power_curve_master(pc_master_path)
            for s in mapping_dict_all.keys():
                if s not in site_list:
                    site_list.append(s)
        except Exception as ex_pc:
            logger.debug(f"Power curve master okuma atlandı: {ex_pc}")

    return mapping_dict_all, curves_dict, sort_plant_names(site_list)


def ensure_plant_power_curve_state(
    plant_id: str,
    session_state: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Seçili santral için garanti güç eğrisi eşlemesi (`pc_mapping`) ve eğrileri (`pc_curves`)
    garanti altına alır. Oturumda varsa sıfır disk I/O ile döner; boş veya başka santrale aitse
    `get_power_curve_metadata()` üzerinden yükleyip `session_state` içine yazar.
    """
    ss = session_state if session_state is not None else {}
    mapping_all = ss.get("pc_mapping_all")
    curves = ss.get("pc_curves")
    cur_map = ss.get("pc_mapping")

    if isinstance(mapping_all, dict) and plant_id in mapping_all and isinstance(curves, dict) and curves:
        plant_map = mapping_all[plant_id] or {}
        if cur_map is not plant_map:
            ss["pc_mapping"] = plant_map
        return plant_map, curves

    if isinstance(cur_map, dict) and cur_map and isinstance(curves, dict) and curves and not isinstance(mapping_all, dict):
        return cur_map, curves

    mapping_all, curves, site_list = get_power_curve_metadata()
    if mapping_all:
        ss["pc_mapping_all"] = mapping_all
    if curves:
        ss["pc_curves"] = curves
    if site_list:
        ss["pc_site_list"] = site_list
    plant_map = (mapping_all or {}).get(plant_id, {}) if isinstance(mapping_all, dict) else {}
    ss["pc_mapping"] = plant_map
    return plant_map, (curves or {})


def compute_recent_scada(df_scada: pd.DataFrame, days: int = 30) -> Optional[pd.DataFrame]:
    """
    SCADA verisinden son `days` güne ait hızlı bellek görünümünü üretir.
    """
    if df_scada is None or df_scada.empty:
        return None

    time_col = None
    for c in df_scada.columns:
        if pd.api.types.is_datetime64_any_dtype(df_scada[c]):
            time_col = c
            break

    if not time_col:
        time_col = df_scada.columns[0]
        if not pd.api.types.is_datetime64_any_dtype(df_scada[time_col]):
            # P2-Y8: önbellekli çerçeveye yerinde yazma YOK — dönüşüm kopya üzerinde yapılır
            # (copy=False ile paylaşılan önbellek kirlenmesin).
            df_scada = df_scada.copy()
            df_scada[time_col] = pd.to_datetime(df_scada[time_col], errors='coerce')

    max_t = df_scada[time_col].max()
    if pd.notna(max_t):
        cutoff = max_t - pd.Timedelta(days=days)
        return df_scada[df_scada[time_col] >= cutoff].copy()

    return None


def ytd_start_for_path(path: str) -> Optional[str]:
    """
    Varsayılan önbellek penceresi: veri-maks yılının 1 Ocak'ı (ISO 'YYYY-MM-DD').
    Sınırlar okunamazsa None döner (tam yük geri dönüşü).
    """
    try:
        from loaders.parquet_loader import get_parquet_date_bounds
        _min_d, _max_d = get_parquet_date_bounds(path)
        if _max_d is None:
            return None
        import datetime as _dt
        return _dt.date(_max_d.year, 1, 1).isoformat()
    except Exception:
        return None


def default_start_for_plant(plant_name: str) -> Optional[str]:
    """Seçili santralin varsayılan (YTD) yükleme başlangıcı."""
    try:
        from config.data_paths import oku_scada as _dp_oku_scada
        return ytd_start_for_path(str(_dp_oku_scada(plant_name)))
    except Exception:
        return None


def load_scada_for_plant(plant_name: str, start_date: str = None,
                         end_date: str = None,
                         include_recent: bool = False,
                         column_profile: str = "full"
                         ) -> Tuple[Optional[pd.DataFrame], Optional[pd.DataFrame]]:
    """
    SADECE seçili santral için SCADA verisini döner.
    Varsayılan pencere: yılbaşı (YTD) -> veri sonu. start_date/end_date
    verilirse (ISO) o aralık yüklenir (parquet pushdown).
    4 GB RAM koruması: 30 günlük ikinci kopya (`df_scada_recent`) varsayılan
    olarak üretilmez (yalnızca `include_recent=True` iken hesaplanır).
    `column_profile="full"` varsayılanı eski davranışı %100 korur; dar profil
    verilirse yalnızca o profilin sütunları diskten okunur.
    Döner: (df_scada, df_scada_recent_or_None)
    """
    from config.data_paths import oku_scada as _dp_oku_scada
    scada_path = str(_dp_oku_scada(plant_name))

    if not os.path.exists(scada_path):
        return None, None

    if start_date is None:
        start_date = ytd_start_for_path(scada_path)

    try:
        # RAM diyeti: _cached_parquet_read zaten DEAD_SCADA_COLS dışlar ve
        # optimize_dtypes(..., inplace=True) uygular. Salt-okunur hızlı yol
        # için copy=False kullanılır; fazladan 30 günlük kopya RAM'de tutulmaz.
        df_scada = load_parquet_cached(scada_path, start_date=start_date, end_date=end_date, copy=False,
                                       column_profile=column_profile)

        df_recent = compute_recent_scada(df_scada, days=30) if include_recent else None
        return df_scada, df_recent
    except Exception as ex_scada:
        logger.warning(f"SCADA parquet yüklenemedi ({plant_name}): {ex_scada}")
        return None, None


def load_event_for_plant(plant_name: str, start_date: str = None,
                         end_date: str = None, apply_overrides: bool = True) -> Optional[pd.DataFrame]:
    """
    SADECE seçili santral için Olay (Event) parquet verisini döner.
    Varsayılan pencere SCADA ile aynıdır (YTD).
    `apply_overrides=False` iken majör duruş ezmesi atlanır (ham okuma);
    çağıran, gerçekten event kullanan sekmede override uygular.
    """
    from config.data_paths import oku_event as _dp_oku_event
    event_path = str(_dp_oku_event(plant_name))

    if not os.path.exists(event_path):
        return None

    if start_date is None:
        start_date = ytd_start_for_path(event_path)

    try:
        df_ev = load_parquet_cached(event_path, start_date=start_date, end_date=end_date, copy=True)
        if apply_overrides:
            try:
                from services.major_downtime_service import apply_major_downtime_overrides
                df_ev = apply_major_downtime_overrides(df_ev, plant_name)
            except Exception as ex_maj:
                logger.debug("Majör duruş ezme adımı atlandı (%s): %s", plant_name, ex_maj)
        return df_ev

    except Exception as ex_event:
        logger.warning(f"Event parquet yüklenemedi ({plant_name}): {ex_event}")
        return None


def get_scada_window(plant_name: str, start_iso: str, end_iso: str) -> Optional[pd.DataFrame]:
    """Pencere-bazlı SCADA okuma (oturuma yazmaz; analiz sayfaları için)."""
    df, _ = load_scada_for_plant(plant_name, start_date=start_iso, end_date=end_iso)
    return df


def get_event_window(plant_name: str, start_iso: str, end_iso: str) -> Optional[pd.DataFrame]:
    """Pencere-bazlı Event okuma (oturuma yazmaz)."""
    return load_event_for_plant(plant_name, start_date=start_iso, end_date=end_iso)


def session_plant_desc() -> Dict[str, Any]:
    """Oturumdaki mevcut santral tanımlayıcıları (türbin listesi, sınırlar,
    sıcaklık kantilleri). Santral uyuşmazsa boş döner; çağıran df'ye düşer."""
    try:
        import streamlit as _st
        d = _st.session_state.get('_plant_desc') or {}
        if d.get('plant') == _st.session_state.get('selected_plant'):
            return d
    except Exception:
        pass
    return {}


_PLANT_DESC_CACHE: Dict[tuple, Dict[str, Any]] = {}


def describe_plant(plant_name: str) -> Dict[str, Any]:
    """
    Tam dosyayı RAM'e açmadan santral tanımlayıcıları: türbin listesi,
    veri min/maks tarihi, ortam sıcaklığı kantilleri. Seçiciler ve kaydırıcı
    sınırları buradan beslenir (pencere-yüklemede tam çerçeve gerekmez).
    (scada_path, mtime_ns) anahtarıyla hafif önbellekte tutulur.
    """
    out: Dict[str, Any] = {"turbines": [], "min_date": None, "max_date": None,
                           "temp_q_low": None, "temp_q_high": None,
                           "time_col": None}
    try:
        from config.data_paths import oku_scada as _dp_oku_scada
        scada_path = str(_dp_oku_scada(plant_name))
        if not os.path.exists(scada_path):
            return out
        try:
            mtime_ns = os.stat(scada_path).st_mtime_ns
        except OSError:
            mtime_ns = 0
        cache_key = (scada_path, mtime_ns)
        cached = _PLANT_DESC_CACHE.get(cache_key)
        if cached is not None:
            return {**cached, "turbines": list(cached.get("turbines", []))}

        from loaders.parquet_loader import get_parquet_date_bounds
        _min_d, _max_d = get_parquet_date_bounds(scada_path)
        out["min_date"], out["max_date"] = _min_d, _max_d
        import duckdb
        import pyarrow.parquet as _pq
        names = _pq.read_schema(scada_path).names
        try:
            _schema = _pq.read_schema(scada_path)
            out["time_col"] = next(
                (f.name for f in _schema
                 if str(f.type).startswith(('timestamp', 'date'))),
                None)
        except Exception:
            out["time_col"] = None
        if not out["time_col"]:
            out["time_col"] = next(
                (c for c in names
                 if any(k in c.lower() for k in ('pctimestamp', 'timestamp', 'tarih'))
                 or c.lower() == 'time'),
                names[0] if names else None)
        tcol = next((c for c in names if c == "Turbine"), None)
        if tcol:
            try:
                rows = duckdb.query(
                    f'SELECT DISTINCT "{tcol}" FROM read_parquet(\'{scada_path}\')'
                ).fetchall()
                out["turbines"] = sorted(str(r[0]) for r in rows if r[0] is not None)
            except Exception as ex_t:
                logger.debug("türbin listesi okunamadı: %s", ex_t)
        tmpc = next((c for c in names
                     if any(k in c.lower() for k in ['ambient temp', 'dış ortam', 'sicaklik', 'temperature'])
                     and not any(ex in c.lower() for ex in ['phase', 'bearing', 'gear', 'gen'])), None)
        if tmpc:
            try:
                q = duckdb.query(
                    f'SELECT quantile_cont("{tmpc}", 0.0005), quantile_cont("{tmpc}", 0.9995) '
                    f'FROM read_parquet(\'{scada_path}\')').fetchone()
                if q and q[0] is not None and q[1] is not None:
                    out["temp_q_low"] = float(max(-25.0, float(q[0])))
                    out["temp_q_high"] = float(min(55.0, float(q[1])))
            except Exception as ex_q:
                logger.debug("sıcaklık kantili okunamadı: %s", ex_q)
        if len(_PLANT_DESC_CACHE) >= 32:
            _PLANT_DESC_CACHE.clear()
        _PLANT_DESC_CACHE[cache_key] = {**out, "turbines": list(out["turbines"])}
    except Exception as ex:
        logger.debug("describe_plant atlandı (%s): %s", plant_name, ex)
    return out


def apply_density_mode(df_event: Optional[pd.DataFrame], use_density: bool = True) -> Optional[pd.DataFrame]:
    """
    IEC hava yoğunluğu düzeltmesi bayrağına göre df_event üzerindeki
    'Calculated Lost kWh (Selected)' sütununu günceller.
    Yalnızca fiziksel hesaplanan IEC/Standart sütunları kullanılır; ham OEM 'Lost kWh' kullanılmaz.
    """
    if df_event is None or df_event.empty:
        return df_event

    target_col = 'Calculated Lost kWh (IEC)' if use_density else 'Calculated Lost kWh (Standart)'
    if target_col in df_event.columns:
        df_event['Calculated Lost kWh (Selected)'] = pd.to_numeric(df_event[target_col], errors='coerce').fillna(0.0)

    return df_event
