import os
import time
import logging
import requests
import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)

try:
    import truststore
    truststore.inject_into_ssl()
except Exception as e_trust:
    logger.warning("truststore SSL enjeksiyonu atlandı: %s", e_trust)

# Dosya (yol, mtime_ns, size) imzalı RAM önbelleği — her çağrıda disk okuması önlenir.
_METEO_PARQUET_CACHE: dict = {}
# Başarısız veya arşivde henüz yayınlanmamış tarih aralıkları için 10 dk bekleme kilidi
# (her tıklamada 25 sn senkron HTTP tekrarını engeller).
_METEO_FETCH_COOLDOWN: dict = {}
_METEO_COOLDOWN_SEC = 600.0
_METEO_HTTP_TIMEOUT = (3, 6)  # (connect_s, read_s)


def _load_meteo_cache_df(cache_path: str) -> pd.DataFrame:
    """open_meteo_cache.parquet dosyasını mtime imzalı bellek önbelleğinden okur."""
    empty_cols = [
        'Plant', 'PCTimeStamp', 'WindSpeed', 'Temperature', 'WindDirection',
        'ShortwaveRadiation', 'CloudCover', 'RelativeHumidity',
    ]
    if not cache_path or not os.path.exists(cache_path):
        df_e = pd.DataFrame(columns=empty_cols)
        df_e['PCTimeStamp'] = pd.to_datetime(df_e['PCTimeStamp'])
        return df_e
    try:
        st_r = os.stat(cache_path)
        abs_p = os.path.abspath(cache_path)
        sig = (abs_p, int(st_r.st_mtime_ns), int(st_r.st_size))
    except OSError:
        abs_p, sig = str(cache_path), None
    ent = _METEO_PARQUET_CACHE.get(abs_p)
    if sig is not None and ent is not None and ent[0] == sig:
        return ent[1]
    try:
        df_cache = pd.read_parquet(cache_path, use_threads=False)
        if not pd.api.types.is_datetime64_any_dtype(df_cache['PCTimeStamp']):
            df_cache['PCTimeStamp'] = pd.to_datetime(df_cache['PCTimeStamp'])
        for opt_col in ('WindDirection', 'ShortwaveRadiation', 'CloudCover', 'RelativeHumidity'):
            if opt_col not in df_cache.columns:
                df_cache[opt_col] = np.nan
        if sig is not None:
            _METEO_PARQUET_CACHE[abs_p] = (sig, df_cache)
        return df_cache
    except Exception:
        df_e = pd.DataFrame(columns=empty_cols)
        df_e['PCTimeStamp'] = pd.to_datetime(df_e['PCTimeStamp'])
        return df_e


def get_open_meteo_data(plant_name, lat, lon, start_time, end_time, allow_network: bool = True):
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        from config.data_paths import oku_ortak as _dp_ortak
        cache_path = str(_dp_ortak("open_meteo_cache.parquet"))
    except Exception:
        cache_path = os.path.join(base_dir, "data", "open_meteo_cache.parquet")

    df_cache = _load_meteo_cache_df(cache_path)

    # Determine hourly range needed
    start_hour = pd.to_datetime(start_time).floor('h')
    end_hour = pd.to_datetime(end_time).ceil('h')
    expected_hours = pd.date_range(start_hour, end_hour, freq='h')

    plant_cache = df_cache[df_cache['Plant'] == plant_name]
    _extra_cols = ('ShortwaveRadiation', 'CloudCover', 'RelativeHumidity')
    if not plant_cache.empty:
        _has_all_extra = all(c in plant_cache.columns for c in _extra_cols)
        if _has_all_extra:
            _valid_extra = plant_cache[list(_extra_cols)].notna().all(axis=1)
            cached_hours = set(plant_cache.loc[_valid_extra, 'PCTimeStamp'].dt.floor('h'))
        else:
            cached_hours = set()
    else:
        cached_hours = set()

    missing_hours = [h for h in expected_hours if h not in cached_hours]

    if missing_hours and allow_network:
        min_date = min(missing_hours).strftime('%Y-%m-%d')
        # We add 1 day to max_date because API might miss the very last hour of the day otherwise
        max_date = (max(missing_hours) + pd.Timedelta(days=1)).strftime('%Y-%m-%d')
        cool_key = (str(plant_name), min_date, max_date)
        now_mono = time.monotonic()
        last_try = _METEO_FETCH_COOLDOWN.get(cool_key, 0.0)
        if (now_mono - last_try) >= _METEO_COOLDOWN_SEC:
            _METEO_FETCH_COOLDOWN[cool_key] = now_mono
            url = (
                f"https://archive-api.open-meteo.com/v1/archive?latitude={lat}&longitude={lon}"
                f"&start_date={min_date}&end_date={max_date}"
                f"&hourly=wind_speed_100m,temperature_2m,wind_direction_100m,"
                f"shortwave_radiation,cloud_cover,relative_humidity_2m"
                f"&wind_speed_unit=ms&timezone=auto"
            )
            try:
                from config.settings import settings
                ssl_verify = getattr(settings, "ssl_verify", True)
                ca_bundle = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("CURL_CA_BUNDLE")
                if ca_bundle and os.path.exists(ca_bundle):
                    ssl_verify = ca_bundle
                resp = requests.get(url, timeout=_METEO_HTTP_TIMEOUT, verify=ssl_verify)
                if resp.status_code == 200:
                    data = resp.json()
                    hourly = data.get('hourly') or {}
                    times = pd.to_datetime(hourly.get('time', []))
                    n_t = len(times)
                    def _hcol(key):
                        vals = hourly.get(key)
                        return vals if vals is not None and len(vals) == n_t else [np.nan] * n_t

                    new_df = pd.DataFrame({
                        'Plant': plant_name,
                        'PCTimeStamp': times,
                        'WindSpeed': _hcol('wind_speed_100m'),
                        'Temperature': _hcol('temperature_2m'),
                        'WindDirection': _hcol('wind_direction_100m'),
                        'ShortwaveRadiation': _hcol('shortwave_radiation'),
                        'CloudCover': _hcol('cloud_cover'),
                        'RelativeHumidity': _hcol('relative_humidity_2m'),
                    })
                    df_cache = pd.concat([df_cache, new_df]).drop_duplicates(subset=['Plant', 'PCTimeStamp'], keep='last').reset_index(drop=True)
                    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                    tmp_path = f"{cache_path}.{os.getpid()}.tmp"
                    df_cache.to_parquet(tmp_path, index=False)
                    os.replace(tmp_path, cache_path)
                    _METEO_PARQUET_CACHE.pop(os.path.abspath(cache_path), None)
            except Exception as e:
                logger.warning("OpenMeteo fetch error (%s %s..%s): %s", plant_name, min_date, max_date, e)

    # Get requested range from cache
    mask = (df_cache['Plant'] == plant_name) & (df_cache['PCTimeStamp'] >= start_hour) & (df_cache['PCTimeStamp'] <= end_hour)
    res = df_cache[mask].copy()

    if res.empty:
        return res

    res = res.set_index('PCTimeStamp')
    # Interpolate to 10-min
    target_idx = pd.date_range(pd.to_datetime(start_time).floor('10min'), pd.to_datetime(end_time).ceil('10min'), freq='10min')

    combined_idx = res.index.union(target_idx).sort_values().drop_duplicates()
    res = res.reindex(combined_idx)
    res['WindSpeed'] = pd.to_numeric(res['WindSpeed'], errors='coerce').interpolate(method='linear')
    res['Temperature'] = pd.to_numeric(res['Temperature'], errors='coerce').interpolate(method='linear')
    for _ext_col in ('ShortwaveRadiation', 'CloudCover', 'RelativeHumidity'):
        if _ext_col in res.columns:
            res[_ext_col] = pd.to_numeric(res[_ext_col], errors='coerce').interpolate(method='linear')
    if 'WindDirection' in res.columns:
        w_dir_series = pd.to_numeric(res['WindDirection'], errors='coerce')
        rad = np.radians(w_dir_series)
        sin_i = np.sin(rad).interpolate(method='linear')
        cos_i = np.cos(rad).interpolate(method='linear')
        res['WindDirection'] = (np.degrees(np.arctan2(sin_i, cos_i)) + 360) % 360
    res = res.reindex(target_idx).reset_index().rename(columns={'index': 'PCTimeStamp'})

    return res


def fill_missing_temp_from_local_cache(
    timestamps,
    temp_values,
    plant_name: str,
    fallback_c: float = 15.0,
    cache_path: str | None = None,
) -> np.ndarray:
    """SCADA sıcaklık serisindeki eksik (NaN) değerleri ağa çıkmadan yalnızca yereldeki
    open_meteo_cache.parquet üzerinden (saatlik Temperature eşlemesiyle) tamamlar;
    kalan boşluklar için fallback_c (15.0 °C) uygular.
    """
    n_rows = len(timestamps) if timestamps is not None else 0
    if n_rows == 0:
        return np.array([], dtype=float)

    if temp_values is None:
        t_arr = np.full(n_rows, np.nan, dtype=float)
    else:
        t_arr = pd.to_numeric(pd.Series(temp_values), errors="coerce").to_numpy(dtype=float, copy=True)

    na_mask = ~np.isfinite(t_arr)
    if not na_mask.any():
        return t_arr

    if cache_path is None:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try:
            from config.data_paths import oku_ortak as _dp_ortak
            cache_path = str(_dp_ortak("open_meteo_cache.parquet"))
        except Exception:
            cache_path = os.path.join(base_dir, "data", "open_meteo_cache.parquet")

    if plant_name and cache_path and os.path.exists(cache_path):
        try:
            df_all = _load_meteo_cache_df(cache_path)
            if not df_all.empty and "Plant" in df_all.columns and "Temperature" in df_all.columns:
                om = df_all.loc[df_all["Plant"] == plant_name, ["PCTimeStamp", "Temperature"]]
            else:
                om = pd.DataFrame()

            if not om.empty:
                om = om.copy()
                om["_hr"] = pd.to_datetime(om["PCTimeStamp"], errors="coerce").dt.floor("h")
                om["Temperature"] = pd.to_numeric(om["Temperature"], errors="coerce")
                om = om.dropna(subset=["_hr", "Temperature"]).drop_duplicates(subset=["_hr"], keep="last")
                if not om.empty:
                    hr_map = om.set_index("_hr")["Temperature"]
                    req_hrs = pd.to_datetime(pd.Series(timestamps), errors="coerce").dt.floor("h")
                    mapped = req_hrs[na_mask].map(hr_map).to_numpy(dtype=float)
                    valid_om = np.isfinite(mapped)
                    if valid_om.any():
                        na_idx = np.flatnonzero(na_mask)
                        t_arr[na_idx[valid_om]] = mapped[valid_om]
        except Exception as exc:
            logger.debug("Yerel Open-Meteo sıcaklık tamamlama atlandı (%s): %s", plant_name, exc)

    still_na = ~np.isfinite(t_arr)
    if still_na.any():
        t_arr[still_na] = float(fallback_c)
    return t_arr


