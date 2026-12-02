import os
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

def get_open_meteo_data(plant_name, lat, lon, start_time, end_time):
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        from config.data_paths import oku_ortak as _dp_ortak
        cache_path = str(_dp_ortak("open_meteo_cache.parquet"))
    except Exception:
        cache_path = os.path.join(base_dir, "data", "open_meteo_cache.parquet")
    
    try:
        if os.path.exists(cache_path):
            df_cache = pd.read_parquet(cache_path)
            if not pd.api.types.is_datetime64_any_dtype(df_cache['PCTimeStamp']):
                df_cache['PCTimeStamp'] = pd.to_datetime(df_cache['PCTimeStamp'])
        else:
            df_cache = pd.DataFrame(columns=['Plant', 'PCTimeStamp', 'WindSpeed', 'Temperature', 'WindDirection'])
            df_cache['PCTimeStamp'] = pd.to_datetime(df_cache['PCTimeStamp'])
    except Exception:
        df_cache = pd.DataFrame(columns=['Plant', 'PCTimeStamp', 'WindSpeed', 'Temperature', 'WindDirection'])
        df_cache['PCTimeStamp'] = pd.to_datetime(df_cache['PCTimeStamp'])

    if 'WindDirection' not in df_cache.columns:
        df_cache['WindDirection'] = np.nan

    # Determine hourly range needed
    start_hour = pd.to_datetime(start_time).floor('h')
    end_hour = pd.to_datetime(end_time).ceil('h')
    expected_hours = pd.date_range(start_hour, end_hour, freq='h')
    
    plant_cache = df_cache[df_cache['Plant'] == plant_name]
    if not plant_cache.empty:
        cached_hours = set(plant_cache['PCTimeStamp'].dt.floor('h'))
    else:
        cached_hours = set()
        
    missing_hours = [h for h in expected_hours if h not in cached_hours]
    
    if missing_hours:
        min_date = min(missing_hours).strftime('%Y-%m-%d')
        # We add 1 day to max_date because API might miss the very last hour of the day otherwise
        max_date = (max(missing_hours) + pd.Timedelta(days=1)).strftime('%Y-%m-%d')
        
        url = f"https://archive-api.open-meteo.com/v1/archive?latitude={lat}&longitude={lon}&start_date={min_date}&end_date={max_date}&hourly=wind_speed_100m,temperature_2m,wind_direction_100m&wind_speed_unit=ms&timezone=auto"
        try:
            from config.settings import settings
            ssl_verify = getattr(settings, "ssl_verify", True)
            ca_bundle = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("CURL_CA_BUNDLE")
            if ca_bundle and os.path.exists(ca_bundle):
                ssl_verify = ca_bundle
            resp = requests.get(url, timeout=25, verify=ssl_verify)
            if resp.status_code == 200:
                data = resp.json()
                times = pd.to_datetime(data['hourly']['time'])
                ws = data['hourly'].get('wind_speed_100m', [])
                temp = data['hourly'].get('temperature_2m', [])
                wdir = data['hourly'].get('wind_direction_100m', [])
                
                new_df = pd.DataFrame({
                    'Plant': plant_name,
                    'PCTimeStamp': times,
                    'WindSpeed': ws,
                    'Temperature': temp,
                    'WindDirection': wdir
                })
                df_cache = pd.concat([df_cache, new_df]).drop_duplicates(subset=['Plant', 'PCTimeStamp'], keep='last').reset_index(drop=True)
                os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                tmp_path = f"{cache_path}.{os.getpid()}.tmp"
                df_cache.to_parquet(tmp_path, index=False)
                os.replace(tmp_path, cache_path)
        except Exception as e:
            print("OpenMeteo fetch error:", e)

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
    if 'WindDirection' in res.columns:
        w_dir_series = pd.to_numeric(res['WindDirection'], errors='coerce')
        rad = np.radians(w_dir_series)
        sin_i = np.sin(rad).interpolate(method='linear')
        cos_i = np.cos(rad).interpolate(method='linear')
        res['WindDirection'] = (np.degrees(np.arctan2(sin_i, cos_i)) + 360) % 360
    res = res.reindex(target_idx).reset_index().rename(columns={'index': 'PCTimeStamp'})
    
    return res

