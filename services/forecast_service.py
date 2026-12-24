import os
import datetime
import logging
from typing import Optional
import requests
import numpy as np
import pandas as pd
from infrastructure.cache import safe_cache_data
from loaders.column_resolver import resolve_wind_speed_col
from services.forecast_realization import compute_icing_risk_pct

logger = logging.getLogger(__name__)


def _emit_ui_notice(level: str, message: str) -> None:
    """Loglar ve yalnızca aktif Streamlit runtime varsa UI uyarısı gösterir."""
    if level == "warning":
        logger.warning(message)
    else:
        logger.error(message)
    try:
        import sys
        if "streamlit" in sys.modules:
            import streamlit as st
            from streamlit.runtime import exists as runtime_exists
            if runtime_exists():
                getattr(st, level)(message)
    except Exception:
        pass

try:
    import truststore
    truststore.inject_into_ssl()
except Exception as e:
    logger.debug("sessiz gecildi [Exception/gec] <modul>: %s", e)

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
try:
    from config.data_paths import oku_ortak as _dp_ortak
    LOGS_FILE = str(_dp_ortak("forecast_logs.parquet"))
except Exception:
    LOGS_FILE = os.path.join(DATA_DIR, "forecast_logs.parquet")

_FORECAST_DISK_CACHE_TTL_SEC = 86400  # 24 saat kota kilidi (günde 1 kez 09:30 çekimi)
_FORECAST_SLOT_HOUR = 9
_FORECAST_SLOT_MINUTE = 30


def _slice_forecast_days(df: pd.DataFrame, days: int) -> pd.DataFrame:
    """7 günlük disk önbelleğinden istenen `days` kadar günü (ilk günden itibaren) dilimler."""
    if df is None or df.empty:
        return df
    try:
        req_days = int(days)
    except (TypeError, ValueError):
        req_days = 7
    if req_days <= 0 or req_days >= 7:
        return df
    if "time" in df.columns:
        t = pd.to_datetime(df["time"], errors="coerce")
        if t.notna().any():
            t0 = t.min().normalize()
            end_excl = t0 + pd.Timedelta(days=req_days)
            out = df.loc[t < end_excl].reset_index(drop=True)
            if not out.empty:
                return out
    return df.head(req_days * 24).reset_index(drop=True)


def get_forecast_cache_path(lat: float, lon: float) -> str:
    """Open-Meteo ileri hava tahmini disk önbellek dosyasının yolunu döner."""
    cache_file = os.path.join(DATA_DIR, f"advanced_forecast_cache_{float(lat):.2f}_{float(lon):.2f}.parquet")
    try:
        from config.data_paths import oku_ortak as _dp_ortak_fc

        cache_file = str(_dp_ortak_fc(f"advanced_forecast_cache_{float(lat):.2f}_{float(lon):.2f}.parquet"))
    except Exception:
        pass
    return cache_file


def get_weather_cache_fetch_time(lat: float, lon: float) -> Optional[datetime.datetime]:
    """Diskteki hava tahmini önbelleğinin son çekim zamanını döner; ağ isteği atmaz."""
    try:
        cache_file = get_forecast_cache_path(lat, lon)
        if os.path.exists(cache_file):
            return datetime.datetime.fromtimestamp(os.path.getmtime(cache_file))
    except Exception:
        pass
    return None


def format_weather_cache_time(lat: float, lon: float) -> Optional[str]:
    """Son hava tahmini çekim zamanını 'GG.AA.YYYY SS:DD' biçiminde döner (ağ isteği atmaz)."""
    dt = get_weather_cache_fetch_time(lat, lon)
    return dt.strftime("%d.%m.%Y %H:%M") if dt is not None else None


@safe_cache_data(ttl=21600, show_spinner=False)
def fetch_advanced_weather_forecast(
    lat: float,
    lon: float,
    days: int = 7,
    force_refresh: bool = False,
    allow_stale_fallback: bool = True,
) -> pd.DataFrame:
    """
    Fetches comprehensive multi-height hourly meteorological forecast from Open-Meteo API:
    10m, 80m, 100m, 120m, 180m wind speeds & directions, gusts, pressure, humidity, dew point and weather code.
    Includes connection retry logic, 24-hour disk cache (quota lock), and offline disk fallback.

    Kota kilidi (FAZ A):
    - `force_refresh=False` iken diskteki önbellek `< 24 saat` ise Open-Meteo'ya ASLA gidilmez;
      istenen `days` diskteki 7 günlük veriden dilimlenir.
    - Disk önbelleği `>= 24 saat` eskiyse ve saat henüz 09:30 olmamışsa yine diskteki veri döner.
    - `force_refresh=True` (günlük 09:30 snapshot çekimi) canlı API'yi zorlar ve 7 günlük
      disk önbelleğini tazeler.
    """
    from urllib3.util import Retry
    from requests.adapters import HTTPAdapter

    req_days = max(1, min(16, int(days or 7)))
    # Tek dosyalık 7 günlük disk önbelleği tüm days<=7 isteklerini karşılasın
    api_days = max(req_days, 7)

    hourly_vars = [
        "wind_speed_10m", "wind_speed_80m", "wind_speed_100m", "wind_speed_120m", "wind_speed_180m",
        "wind_direction_10m", "wind_direction_80m", "wind_direction_100m", "wind_direction_120m", "wind_direction_180m",
        "wind_gusts_10m", "temperature_2m", "surface_pressure",
        "relative_humidity_2m", "dew_point_2m",
        "precipitation", "weather_code"
    ]
    url = (
        f"https://api.open-meteo.com/v1/forecast?"
        f"latitude={lat}&longitude={lon}&hourly={','.join(hourly_vars)}"
        f"&wind_speed_unit=ms&timezone=auto&forecast_days={api_days}"
    )
    cache_file = get_forecast_cache_path(lat, lon)

    import time as _time

    def _read_disk_cache(warn_msg: str = None) -> pd.DataFrame:
        if os.path.exists(cache_file):
            try:
                df_cached = pd.read_parquet(cache_file)
                if not df_cached.empty:
                    if warn_msg:
                        _ts = pd.Timestamp.fromtimestamp(os.path.getmtime(cache_file)).strftime("%d.%m.%Y %H:%M")
                        _emit_ui_notice("warning", f"{warn_msg} (Son önbellek: **{_ts}**)")
                    return df_cached
            except Exception as ex_c:
                logger.debug("sessiz gecildi [Exception/gec] fetch_advanced_weather_forecast cache: %s", ex_c)
        return pd.DataFrame()

    # 1) Kota kilidi: force_refresh=False iken disk önbelleği 24 saatten tazeyse
    #    ya da henüz 09:30 olmadıysa (UI koruma modunda) Open-Meteo'ya hiç çıkma.
    if (not force_refresh) and os.path.exists(cache_file):
        try:
            _age_sec = _time.time() - os.path.getmtime(cache_file)
            _now_dt = datetime.datetime.now()
            _before_slot = _now_dt < _now_dt.replace(
                hour=_FORECAST_SLOT_HOUR, minute=_FORECAST_SLOT_MINUTE, second=0, microsecond=0
            )
            if (_age_sec < _FORECAST_DISK_CACHE_TTL_SEC) or (allow_stale_fallback and _before_slot):
                _fresh = _read_disk_cache()
                if not _fresh.empty:
                    return _slice_forecast_days(_fresh, req_days)
        except Exception:
            pass

    session = requests.Session()
    retries = Retry(
        total=1,
        backoff_factor=0.5,
        status_forcelist=[500, 502, 503, 504],
        respect_retry_after_header=False,
        raise_on_status=False
    )
    session.mount("https://", HTTPAdapter(max_retries=retries))

    try:
        from config.settings import settings
        ssl_verify = getattr(settings, "ssl_verify", True)
        ca_bundle = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("CURL_CA_BUNDLE")
        if ca_bundle and os.path.exists(ca_bundle):
            ssl_verify = ca_bundle
            
        resp = session.get(url, timeout=(4, 8), verify=ssl_verify)
        if resp.status_code == 200:
            data = resp.json()
            h = data.get("hourly", {})
            df = pd.DataFrame({
                "time": pd.to_datetime(h.get("time", [])),
                "wind_speed_10m": h.get("wind_speed_10m", []),
                "wind_speed_80m": h.get("wind_speed_80m", []),
                "wind_speed_100m": h.get("wind_speed_100m", []),
                "wind_speed_120m": h.get("wind_speed_120m", []),
                "wind_speed_180m": h.get("wind_speed_180m", []),
                "wind_direction_10m": h.get("wind_direction_10m", []),
                "wind_direction_80m": h.get("wind_direction_80m", []),
                "wind_direction_100m": h.get("wind_direction_100m", []),
                "wind_direction_120m": h.get("wind_direction_120m", []),
                "wind_direction_180m": h.get("wind_direction_180m", []),
                "wind_gusts_10m": h.get("wind_gusts_10m", []),
                "temperature_2m": h.get("temperature_2m", []),
                "surface_pressure": h.get("surface_pressure", []),
                "relative_humidity_2m": h.get("relative_humidity_2m", []),
                "dew_point_2m": h.get("dew_point_2m", []),
                "precipitation": h.get("precipitation", []),
                "weather_code": h.get("weather_code", [])
            })
            
            p_pa = df["surface_pressure"] * 100.0
            t_kelvin = df["temperature_2m"] + 273.15
            df["air_density"] = p_pa / (287.058 * t_kelvin)
            
            with np.errstate(divide='ignore', invalid='ignore'):
                ws_ratio = np.maximum(df["wind_speed_120m"], 0.1) / np.maximum(df["wind_speed_80m"], 0.1)
                df["wind_shear_alpha"] = np.clip(np.log(ws_ratio) / np.log(120.0 / 80.0), -0.5, 1.0).fillna(0.14)
                
            df["icing_risk_pct"] = compute_icing_risk_pct(
                df["temperature_2m"],
                df["relative_humidity_2m"],
                df["dew_point_2m"],
            )
            
            df["crane_safe"] = (df["wind_speed_100m"] <= 9.0) & (df["wind_gusts_10m"] <= 13.0) & (df["precipitation"] <= 0.1)
            
            try:
                df.to_parquet(cache_file, index=False)
            except Exception as e:
                logger.debug("sessiz gecildi [Exception/gec] fetch_advanced_weather_forecast: %s", e)

            return _slice_forecast_days(df, req_days)
        else:
            logger.warning("Open-Meteo HTTP %s yanıtı döndürdü", resp.status_code)
            _reason = "Open-Meteo günlük API istek limiti doldu" if resp.status_code == 429 else f"Open-Meteo HTTP {resp.status_code} yanıtı verdi"
            if not allow_stale_fallback:
                logger.warning("Bayat disk önbelleği yedeği devre dışı (allow_stale_fallback=False); boş dönülüyor: %s", _reason)
                return pd.DataFrame()
            _cached_df = _read_disk_cache(f"⚠️ {_reason}; veriler son kayıtlı disk önbelleğinden gösterilmektedir.")
            if not _cached_df.empty:
                return _slice_forecast_days(_cached_df, req_days)
            _emit_ui_notice("error", f"{_reason} ve diskte kayıtlı önbellek bulunamadı.")
    except Exception as e:
        logger.warning("Open-Meteo API çağrısı başarısız, önbellek deneniyor: %s", e)
        if not allow_stale_fallback:
            logger.warning("Bayat disk önbelleği yedeği devre dışı (allow_stale_fallback=False); boş dönülüyor.")
            return pd.DataFrame()
        _cached_df = _read_disk_cache("⚠️ Canlı meteoroloji servisi geçici olarak yanıt vermedi; veriler son başarılı önbellekten gösterilmektedir.")
        if not _cached_df.empty:
            return _slice_forecast_days(_cached_df, req_days)
        _emit_ui_notice("error", f"Open-Meteo API çağrısı başarısız: {e}")
    return pd.DataFrame()


def get_or_create_bias_matrix(plant_name: str, df_scada: pd.DataFrame = None, force_recalc: bool = False) -> np.ndarray:
    """
    Loads or generates a 2D statistical bias correction matrix: [16 Sectors x 25 Speed Bins].
    Each cell represents: (Actual Realized Speed / Forecast Speed).
    If historical forecast logs exist with SCADA actuals, it dynamically calculates empirical ratios.
    Otherwise, it generates a physically sound topographic speed-up baseline matrix (e.g. Bandirma ridge speed-up).
    """
    safe_name = str(plant_name).replace("/", "_").replace("\\", "_").replace(":", "_")
    from config.data_paths import santral_dir as _dp_sdir, oku_scada as _dp_oku_scadaF
    try:
        _dp_sdir(plant_name, mkdir=True)
        bias_file = str(_dp_sdir(plant_name) / "bias_matrix.parquet")
        _eski_bias = os.path.join(DATA_DIR, f"bias_matrix_{safe_name}.parquet")
        if not os.path.exists(bias_file) and os.path.exists(_eski_bias):
            bias_file = _eski_bias
    except Exception:
        bias_file = os.path.join(DATA_DIR, f"bias_matrix_{safe_name}.parquet")
    scada_file = str(_dp_oku_scadaF(plant_name))
    
    # Otomatik algılama: SCADA veya tahmin logları bias dosyasından daha yeniyse otomatik yeniden eğit
    is_outdated = False
    if os.path.exists(bias_file):
        bias_mtime = os.path.getmtime(bias_file)
        if os.path.exists(scada_file) and os.path.getmtime(scada_file) > bias_mtime:
            is_outdated = True
        elif os.path.exists(LOGS_FILE) and os.path.getmtime(LOGS_FILE) > bias_mtime:
            is_outdated = True

    # Check if an existing empirical bias matrix exists.
    # NOT: is_outdated burada ZORUNLU. Aksi halde bayatlık yalnızca hesaplanıp
    # hiç kullanılmaz ve eski (yanlış rüzgar kolonuyla eğitilmiş) matris
    # sonsuza kadar servis edilir.
    if not force_recalc and not is_outdated and os.path.exists(bias_file):
        try:
            df_m = pd.read_parquet(bias_file)
            if df_m.shape == (16, 25):
                return df_m.values
        except (OSError, ValueError, ImportError) as e:
            # Bozuk bias dosyası: baz matrise düş (davranış aynı, iz bırak)
            logger.warning("Bias matrisi okunamadı (%s), baz matris kullanılacak: %s", bias_file, e)

    # Otomatik güncelleme: df_scada verilmemişse diskteki scada dosyasından yalnızca gerekli sütunları yükle
    if (df_scada is None or df_scada.empty) and os.path.exists(scada_file):
        try:
            import pyarrow.parquet as pq
            scada_pf = pq.ParquetFile(scada_file)
            tc = scada_pf.schema.names[0]
            wc = resolve_wind_speed_col(scada_pf.schema.names)
            cols = [tc] + ([wc] if wc else [])
            df_scada = pd.read_parquet(scada_file, columns=cols)
        except Exception as e_scada:
            logger.warning("Otomatik bias matrisi güncellemesi için SCADA yüklenemedi: %s", e_scada)

    # Eğer önceden öğrenilmiş geçerli bir matris varsa sıfırdan başlamak yerine mevcut matris üzerine öğren
    existing_loaded = False
    if os.path.exists(bias_file):
        try:
            df_m = pd.read_parquet(bias_file)
            if df_m.shape == (16, 25):
                matrix = df_m.values.copy().astype(float)
                existing_loaded = True
        except Exception:
            existing_loaded = False

    if not existing_loaded:
        # Baz matris: yalnızca Bandırma'ya Poyraz/Lodos yöresel ön-bilgisi;
        # diğer sahalar nötr 1.0'dan başlar (amprik loglarla eğitilir).
        matrix = np.ones((16, 25), dtype=float)
        _is_bandirma = "bandirma" in str(plant_name or "").lower()
        for s in range(16):
            # Directional multiplier based on local prevailing winds
            if _is_bandirma and s in [1, 2, 3]: # NE / Poyraz sectors
                dir_factor = 1.20 # Ridge acceleration: +20%
            elif _is_bandirma and s in [9, 10, 11]: # SW / Lodos sectors
                dir_factor = 1.10 # +10%
            elif _is_bandirma and s in [0, 15]: # North
                dir_factor = 1.12
            elif not _is_bandirma:
                dir_factor = 1.0 # nötr başlangıç
            else: # East/West cross-winds
                dir_factor = 0.95
                
            for b in range(25):
                speed_val = b + 0.5 # midpoint of speed bin
                if not _is_bandirma:
                    speed_scale = 1.0 # nötr başlangıç
                elif speed_val <= 3.0:
                    speed_scale = 1.05 # Low winds
                elif 3.0 < speed_val <= 11.0:
                    speed_scale = 1.0 # Linear peak zone
                elif 11.0 < speed_val <= 16.0:
                    speed_scale = 0.92 # Moderate taper (-8%)
                else:
                    speed_scale = 0.85 # Extreme winds (-15% as mentioned by user!)
                    
                matrix[s, b] = float(np.clip(dir_factor * speed_scale, 0.70, 1.45))
            
    # If historical forecast logs exist, update with real empirical matching
    if os.path.exists(LOGS_FILE) and df_scada is not None and not df_scada.empty:
        try:
            df_logs = pd.read_parquet(LOGS_FILE)
            df_logs = df_logs[df_logs["Plant"] == plant_name]
            if not df_logs.empty and "Forecast_Wind_100m" in df_logs.columns:
                time_col = df_scada.columns[0]
                w_col = resolve_wind_speed_col(df_scada.columns)
                if w_col:
                    scada_h_time = pd.to_datetime(df_scada[time_col]).dt.floor("h")
                    scada_mean = df_scada.groupby(scada_h_time)[w_col].mean().reset_index()
                    scada_mean.columns = ["H_Time", "SCADA_Wind"]
                    del scada_h_time
                    
                    df_logs["H_Time"] = pd.to_datetime(df_logs["Target_Time"]).dt.floor("h")
                    merged = pd.merge(df_logs, scada_mean, on="H_Time", how="inner")
                    # Watermark: yalnızca daha önce eğitilmemiş log satırları işlenir;
                    # aynı geçmiş tekrar tekrar EMA'dan geçirilmez.
                    _wm_file = bias_file + ".watermark.json"
                    _wm_last = None
                    try:
                        import json as _json_wm
                        if os.path.exists(_wm_file):
                            with open(_wm_file, "r", encoding="utf-8") as _wf:
                                _wm_last = pd.to_datetime((_json_wm.load(_wf) or {}).get("last_h_time"), errors="coerce")
                    except Exception:
                        _wm_last = None
                    if _wm_last is not None and pd.notna(_wm_last):
                        merged = merged[pd.to_datetime(merged["H_Time"], errors="coerce") > _wm_last]
                    if len(merged) >= 20:
                        for _, row in merged.iterrows():
                            fc_w = float(row["Forecast_Wind_100m"])
                            fc_d = float(row.get("Forecast_Wind_Dir", 0.0))
                            act_w = float(row["SCADA_Wind"])
                            if not (np.isfinite(fc_w) and np.isfinite(fc_d) and np.isfinite(act_w)):
                                continue
                            
                            s_idx = int(((fc_d + 11.25) % 360) // 22.5) % 16
                            b_idx = int(np.clip(fc_w, 0, 24))
                            
                            if fc_w > 0.5 and act_w > 0.5:
                                ratio = act_w / fc_w
                                # Exponential moving average update (90% prior, 10% new sample)
                                matrix[s_idx, b_idx] = 0.90 * matrix[s_idx, b_idx] + 0.10 * np.clip(ratio, 0.6, 1.5)
                    try:
                        import json as _json_wm2
                        with open(_wm_file, "w", encoding="utf-8") as _wf2:
                            _json_wm2.dump({"last_h_time": str(pd.to_datetime(merged["H_Time"]).max())}, _wf2)
                    except Exception:
                        pass
                    del merged, scada_mean, df_logs
        except (TypeError, ValueError, KeyError, IndexError) as e:
            logger.warning("Deneysel oran güncellemesi atlandı, mevcut matris korunuyor: %s", e)

    try:
        pd.DataFrame(matrix).to_parquet(bias_file, index=False)
    except (OSError, ValueError) as e:
        logger.warning("Bias matrisi yazılamadı (%s): %s", bias_file, e)
        
    return matrix


def apply_adaptive_bias_correction(plant_name: str, df_forecast: pd.DataFrame, df_scada: pd.DataFrame = None) -> pd.DataFrame:
    """
    Automatically applies 2D (Sector x Speed Bin) statistical bias correction to the raw Open-Meteo forecast.
    The user never needs to manually choose height or sector; the engine calculates:
      v_calibrated = v_raw * Bias_Multiplier(Sector, Speed_Bin)
    and computes the exact adjustment percentage.
    """
    if df_forecast.empty:
        return df_forecast
        
    df_out = df_forecast.copy()
    matrix = get_or_create_bias_matrix(plant_name, df_scada=df_scada)

    # Vektörize sapma düzeltmesi (satır döngüsü yok): sektör/bin indisleri ve
    # çarpan tüm satırlar için tek seferde hesaplanır. Orijinal sözleşme korunur:
    # sayısal olmayan/eksik satırda orijinal float()/int() patlardı, burada da
    # açık ValueError yükselir (sessiz yutma yok).
    v_arr = pd.to_numeric(df_out["wind_speed_100m"], errors="coerce").to_numpy(dtype=float)
    d_arr = pd.to_numeric(df_out["wind_direction_100m"], errors="coerce").to_numpy(dtype=float)
    if np.isnan(v_arr).any() or np.isnan(d_arr).any():
        raise ValueError("Tahmin rüzgar verisinde sayısal olmayan/eksik satır var")

    # 16 pusula sektörü (22.5 derece) ve hız bini [0 - 24]
    s_idx = ((((d_arr + 11.25) % 360) // 22.5).astype(int)) % 16
    b_idx = np.clip(v_arr, 0, 24).astype(int)

    factors = np.asarray(matrix[s_idx, b_idx], dtype=float)
    df_out["calibrated_wind_speed"] = v_arr * factors
    df_out["bias_factor"] = factors
    df_out["correction_pct"] = (factors - 1.0) * 100.0

    return df_out


def compute_spatial_directional_ratios(df_scada: pd.DataFrame, plant_name: str, center_turbine: str = "T10") -> pd.DataFrame:
    """
    Computes directional speed ratio matrix R_i(sector) for all turbines
    using historical SCADA data, partitioned into 16 compass sectors (22.5 deg each).
    """
    safe_name = str(plant_name).replace("/", "_").replace("\\", "_").replace(":", "_")
    try:
        from config.data_paths import oku_spatial as _dp_spatial, spatial_path as _dp_spatial_yeni, yazima_hazirla as _dp_hazir
        ratio_file = str(_dp_spatial(plant_name))
        _dp_hazir(_dp_spatial_yeni(plant_name))
    except Exception:
        ratio_file = os.path.join(DATA_DIR, f"spatial_ratios_{safe_name}.parquet")
    
    if os.path.exists(ratio_file):
        try:
            return pd.read_parquet(ratio_file)
        except (OSError, ValueError, ImportError) as e:
            logger.warning("Spatial oran dosyası okunamadı (%s), yeniden hesaplanacak: %s", ratio_file, e)
            
    if df_scada is None or df_scada.empty:
        return pd.DataFrame()
        
    w_col = resolve_wind_speed_col(df_scada.columns)
    d_col = next((c for c in df_scada.columns if 'dir' in c.lower() or 'yön' in c.lower()), None)
    t_col = 'Turbine'
    
    if not (w_col and t_col and t_col in df_scada.columns):
        return pd.DataFrame()
        
    turbines = sorted(df_scada[t_col].dropna().unique())
    if not turbines:
        return pd.DataFrame()
        
    piv_w = df_scada.pivot_table(index=df_scada.columns[0], columns=t_col, values=w_col, aggfunc='mean')
    c_col = center_turbine if center_turbine in piv_w.columns else (turbines[len(turbines)//2])
    
    if d_col and d_col in df_scada.columns:
        piv_d = df_scada.pivot_table(index=df_scada.columns[0], columns=t_col, values=d_col, aggfunc='mean')
        c_dir = piv_d[c_col] if c_col in piv_d.columns else piv_d.iloc[:, 0]
    else:
        c_dir = pd.Series(0.0, index=piv_w.index)
        
    sector_bins = np.arange(0, 361, 22.5)
    sector_labels = [
        "K (N)", "K-KD (NNE)", "KD (NE)", "D-KD (ENE)",
        "D (E)", "D-GD (ESE)", "GD (SE)", "G-GD (SSE)",
        "G (S)", "G-GB (SSW)", "GB (SW)", "B-GB (WSW)",
        "B (W)", "B-KB (WNW)", "KB (NW)", "K-KB (NNW)"
    ]
    
    c_dir_num = pd.to_numeric(c_dir, errors='coerce')
    sector_indices = pd.Series(-1, index=c_dir.index)
    _fin_d = c_dir_num.notna()
    if _fin_d.any():
        sector_indices[_fin_d] = np.clip(
            np.digitize(((c_dir_num[_fin_d] + 11.25) % 360).to_numpy(), sector_bins) - 1, 0, 15)
    
    ratio_records = []
    for sec_idx, sec_name in enumerate(sector_labels):
        mask = (sector_indices == sec_idx)
        if not mask.any():
            for t in turbines:
                ratio_records.append({"Sector": sec_name, "Sector_Idx": sec_idx, "Turbine": t, "Ratio": 1.0})
            continue
            
        c_speed = piv_w.loc[mask, c_col].replace(0, np.nan)
        for t in turbines:
            t_speed = piv_w.loc[mask, t]
            ratio = (t_speed / c_speed).median()
            ratio = 1.0 if (pd.isna(ratio) or ratio < 0.3 or ratio > 2.0) else float(ratio)
            ratio_records.append({"Sector": sec_name, "Sector_Idx": sec_idx, "Turbine": t, "Ratio": ratio})
            
    df_ratios = pd.DataFrame(ratio_records)
    try:
        df_ratios.to_parquet(ratio_file, index=False)
    except (OSError, ValueError) as e:
        logger.warning("Spatial oran dosyası yazılamadı (%s): %s", ratio_file, e)
        
    return df_ratios


def log_forecast_prediction(plant_name: str, df_forecast: pd.DataFrame, turbine_power_dict: dict):
    """
    Appends the latest forecast run to data/forecast_logs.parquet with all height levels and calibrated outputs.

    Kayıt yalnızca bilgilendirme amaçlıdır; yazma sırasında en küçük bellek
    sorunu bile sayfanın çökmesine neden olmamalıdır (fail-safe: sessizce atlanır).
    """
    if df_forecast is None or getattr(df_forecast, "empty", True):
        return

    run_time = pd.Timestamp.now()
    # Sütun bazında liste biriktir: 4872 satırlık sözlük-matrisinin
    # (`dicts_to_array` yolundaki) tek parça object-dizisi şişmesini önler (4 GB sunucu OOM koruması).
    def _num(x: object) -> float:
        try:
            v = float(x if x is not None else 0.0)
        except (TypeError, ValueError):
            return 0.0
        try:
            return 0.0 if pd.isna(v) else v
        except Exception:
            return 0.0

    cols: dict = {
        "Run_Time": [], "Target_Time": [], "Horizon_Hours": [], "Plant": [],
        "Forecast_Wind_10m": [], "Forecast_Wind_80m": [], "Forecast_Wind_100m": [],
        "Forecast_Wind_120m": [], "Forecast_Wind_180m": [], "Calibrated_Wind_Speed": [],
        "Bias_Correction_Pct": [], "Forecast_Wind_Dir": [], "Forecast_Gust": [],
        "Forecast_Temp": [], "Forecast_Pressure": [], "Icing_Risk_Pct": [],
        "Crane_Safe": [], "Turbine": [], "Predicted_Power_kW": [],
    }
    try:
        for _, r in df_forecast.iterrows():
            try:
                t_time = pd.Timestamp(r["time"])
            except Exception:
                continue
            try:
                horizon_h = max(0, int((t_time - run_time).total_seconds() / 3600.0))
            except Exception:
                horizon_h = 0
            base = (
                run_time, t_time, horizon_h, plant_name,
                _num(r.get("wind_speed_10m")),
                _num(r.get("wind_speed_80m")),
                _num(r.get("wind_speed_100m")),
                _num(r.get("wind_speed_120m")),
                _num(r.get("wind_speed_180m")),
                _num(r.get("calibrated_wind_speed", r.get("wind_speed_100m"))),
                _num(r.get("correction_pct")),
                _num(r.get("wind_direction_100m")),
                _num(r.get("wind_gusts_10m")),
                _num(r.get("temperature_2m")),
                _num(r.get("surface_pressure")),
                _num(r.get("icing_risk_pct")),
                bool(r.get("crane_safe", True)),
            )
            t_powers = (turbine_power_dict or {}).get(t_time) if turbine_power_dict else None
            if t_powers:
                for t_id, p_kw in t_powers.items():
                    p_val = _num(p_kw)
                    for _c, _v in zip(cols, base):
                        cols[_c].append(_v)
                    cols["Turbine"].append(t_id)
                    cols["Predicted_Power_kW"].append(p_val)
            else:
                for _c, _v in zip(cols, base):
                    cols[_c].append(_v)
                cols["Turbine"].append("SANTRAL_TOPLAM")
                cols["Predicted_Power_kW"].append(_num(r.get("Plant_Power_kW")))
        if not cols["Target_Time"]:
            return
        df_new = pd.DataFrame(cols)
    except MemoryError as e:
        logger.warning("Forecast log atlandı (bellek yetersiz): %s", e)
        return
    except Exception as e:
        logger.warning("Forecast log hazırlanırken hata, atlanıyor: %s", e)
        return
    try:
        if os.path.exists(LOGS_FILE):
            df_old = pd.read_parquet(LOGS_FILE)
            df_combined = pd.concat([df_old, df_new], ignore_index=True)
            if len(df_combined) > 100000:
                df_combined = df_combined.iloc[-100000:]
            df_combined.to_parquet(LOGS_FILE, index=False)
        else:
            df_new.to_parquet(LOGS_FILE, index=False)
    except Exception as e:
        logger.warning("Forecast log yazılamadı (%s): %s", LOGS_FILE, e)


def get_active_major_downtime_constraints(plant_id: str) -> dict:
    """
    Üretim tahmini için major_downtimes.db üzerinden devam eden (is_ongoing=1) veya aktif
    majör duruş / güç kısıtı kayıtlarını türbin bazında döndürür.
    Dönüş: { 'WTG01': {'mode': 'stop' | 'derate', 'limit_kw': float | None, 'end_ts': Timestamp | None}, ... }
    """
    constraints: dict = {}
    try:
        from repositories.major_downtime_repo import list_major_downtimes
        df_m = list_major_downtimes(plant_id=plant_id, include_archived=False)
        if df_m is None or df_m.empty:
            return constraints
        now_ts = pd.Timestamp.now().floor("min")
        for _, r in df_m.iterrows():
            turb = str(r.get("turbine") or "").strip()
            if not turb:
                continue
            is_ongoing = bool(int(r.get("is_ongoing") or 0))
            s_ts = pd.to_datetime(r.get("start_ts"), errors="coerce")
            e_ts = pd.to_datetime(r.get("end_ts"), errors="coerce")
            if not is_ongoing and (pd.isna(e_ts) or e_ts <= now_ts):
                continue
            if pd.notna(s_ts) and s_ts > now_ts + pd.Timedelta(days=14):
                continue
            _raw_der = r.get("is_derate", None)
            if _raw_der is None:
                is_derate = str(r.get("event_type") or "Tam Duruş").strip() != "Tam Duruş"
            else:
                try:
                    is_derate = bool(int(_raw_der))
                except (TypeError, ValueError):
                    is_derate = bool(_raw_der)
            lim_kw_raw = r.get("power_limit_kw")
            lim_kw = float(lim_kw_raw) if (lim_kw_raw is not None and pd.notna(lim_kw_raw)) else None
            mode = "derate" if is_derate else "stop"
            prev = constraints.get(turb)
            # Tam duruş her zaman kısıttan önceliklidir
            if prev is None or (mode == "stop" and prev.get("mode") != "stop"):
                constraints[turb] = {
                    "mode": mode,
                    "limit_kw": lim_kw if mode == "derate" else 0.0,
                    "start_ts": s_ts if pd.notna(s_ts) else None,
                    "end_ts": None if is_ongoing else e_ts,
                    "is_ongoing": is_ongoing,
                }
    except Exception as ex_mc:
        logger.debug("Tahmin majör duruş kısıtı okunamadı (%s): %s", plant_id, ex_mc)
    return constraints



# Geriye dönük uyumluluk re-export'ları (Üretim Tahmini v2 & Buzlanma motoru)
from services.forecast_realization import (  # noqa: E402, F401
    ICING_BAND_LABELS,
    _load_realization_profile_cached_impl,
    _load_icing_realization_matrix_impl,
    compute_empirical_realization_profile,
    compute_icing_risk_pct,
    icing_band_from_pct,
    fetch_or_load_icing_archive,
    compute_icing_realization_matrix,
    apply_forecast_v2_realization,
)
