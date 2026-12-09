import gc
import numpy as np
import pandas as pd
from calculators.atmospheric import normalize_wind_speed_iec
from domain.operational_limits import resolve_reference_density
from loaders.metadata_loader import resolve_turbine_meta
from loaders.column_resolver import resolve_wind_speed_col
from infrastructure.memory import optimize_dtypes

def get_turbine_neighbors(plant_name, target_turbine, turbine_meta):
    if not turbine_meta: return []
    
    # If turbine_meta has plant names as top keys (e.g. {'Plant A': {'WTG01': ...}})
    plant_data = turbine_meta
    if plant_name in turbine_meta:
        plant_data = turbine_meta[plant_name]
    elif any(isinstance(v, dict) and 'latitude' in v for v in turbine_meta.values()):
        # It's already flattened
        plant_data = turbine_meta
        
    t_meta = resolve_turbine_meta(plant_data, target_turbine)
    if not t_meta:
        return []
    t_lat = t_meta.get('latitude')
    t_lon = t_meta.get('longitude')
    t_alt = t_meta.get('altitude_m') or t_meta.get('total_hub_altitude_m', 0.0)
    
    if t_lat is None or t_lon is None:
        return []
        
    t_lat, t_lon, t_alt = float(t_lat), float(t_lon), float(t_alt)
    
    distances = []
    from loaders.metadata_loader import _norm_turb_alias
    for n_name, n_meta in plant_data.items():
        if not isinstance(n_meta, dict):
            continue
        n_key = n_meta.get('designation') or n_name
        n_norm = _norm_turb_alias(n_key) if not str(n_name).upper().startswith('WTG') else n_name
        if n_norm == target_turbine or n_name == target_turbine:
            continue
        n_lat = n_meta.get('latitude')
        n_lon = n_meta.get('longitude')
        if n_lat is None or n_lon is None: continue
        
        n_alt = n_meta.get('altitude_m') or n_meta.get('total_hub_altitude_m', 0.0)
        n_lat, n_lon, n_alt = float(n_lat), float(n_lon), float(n_alt)
        
        # Haversine
        R = 6371000.0
        phi1, phi2 = np.radians(t_lat), np.radians(n_lat)
        dphi = np.radians(n_lat - t_lat)
        dlam = np.radians(n_lon - t_lon)
        a = np.sin(dphi / 2.0)**2 + np.cos(phi1) * np.cos(phi2) * np.sin(dlam / 2.0)**2
        dist_2d = 2.0 * R * np.arctan2(np.sqrt(a), np.sqrt(1.0 - a))
        dist_3d = np.sqrt(dist_2d**2 + (n_alt - t_alt)**2)
        
        distances.append((n_norm, dist_3d))
        
    distances.sort(key=lambda x: x[1])
    return [x[0] for x in distances]


def get_imputed_scada_with_possible_power(
    df_scada,
    plant_name,
    use_density=True,
    turbine_meta=None,
    mapping=None,
    curves=None,
    curve_loader_fn=None,
    metadata_loader_fn=None,
    meteo_fetcher_fn=None,
):
    """
    Tüm SCADA veri seti için 10 dakikalık zaman ızgarasını (grid) oluşturur.
    Zaman boşlukları olan satırlar için:
      - SADECE 'Ambient WindSpeed Avg.' ve 'Ambient Temp. Avg.' sütunları
        3D Haversine en yakın komşu veya kalıcı Open-Meteo DB (open_meteo_cache.parquet)
        kaskadıyla doldurulur.
      - 'Active Power' (ve tüm diğer türbin sensör sütunları) ASLA doldurulmaz (NaN kalır).
      - 'Data_Source' sütunu atanır ('Orijinal', 'Komşu: WTGxx', 'Open-Meteo', 'Eksik').
      - Kesintisiz rüzgar ve hava yoğunluğu düzeltmesi üzerinden 'Calculated_Possible_Power_kW'
        baştan sona tüm zaman serisi için hesaplanır.
    """
    if df_scada is None or df_scada.empty:
        return df_scada

    if 'Data_Source' in df_scada.columns and 'Calculated_Possible_Power_kW' in df_scada.columns:
        return df_scada

    time_col = None
    for c in df_scada.columns:
        if c.lower() in ['pctimestamp', 'timestamp', 'time', 'tarih']:
            time_col = c
            break
    if not time_col:
        time_col = df_scada.columns[0]

    # Kanonik öncelikli seçim: ham 'Ambient WindSpeed Avg.' kolonu kaldırılmış
    # veri setlerinde 'Ambient WindSpeed StdDev' (rüzgar hızı STANDART SAPMASI)
    # seçilerek teorik gücün ~0 çıkmasına yol açıyordu.
    w_col = resolve_wind_speed_col(df_scada.columns)

    temp_col = next((c for c in df_scada.columns if any(k in c.lower() for k in ['ambienttemp', 'ambient temp', 'dış ortam', 'sicaklik', 'temperature']) and not any(ex in c.lower() for ex in ['phase', 'bearing', 'gear', 'gen'])), None)

    if mapping is None or curves is None:
        if curve_loader_fn is None:
            from loaders.metadata_loader import load_power_curve_master as curve_loader_fn
        try:
            from config.data_paths import oku_ortak as _dp_ortak
            m_all, curves = curve_loader_fn(str(_dp_ortak("PowerCurveMaster.xlsx")))
        except Exception:
            m_all, curves = curve_loader_fn("data/PowerCurveMaster.xlsx")
        mapping = m_all.get(plant_name, {}) if isinstance(m_all, dict) else {}
    elif isinstance(mapping, dict) and any(isinstance(v, dict) for v in mapping.values()):
        mapping = mapping.get(plant_name, {})

    if turbine_meta is None:
        if metadata_loader_fn is None:
            from loaders.metadata_loader import load_turbine_metadata as metadata_loader_fn
        all_meta = metadata_loader_fn()
        plant_meta = all_meta.get(plant_name, {}) if isinstance(all_meta, dict) else {}
    else:
        plant_meta = turbine_meta.get(plant_name, turbine_meta) if isinstance(turbine_meta, dict) else {}

    _need_cols = []
    for _c in (time_col, 'Turbine', w_col, temp_col):
        if _c and _c in df_scada.columns and _c not in _need_cols:
            _need_cols.append(_c)
    df = df_scada[_need_cols].copy()
    if not pd.api.types.is_datetime64_any_dtype(df[time_col]):
        df[time_col] = pd.to_datetime(df[time_col], errors='coerce')

    turbines = sorted(df['Turbine'].dropna().unique().tolist()) if 'Turbine' in df.columns else []
    if not turbines:
        return df
    if 'Turbine' in df.columns:
        from loaders.metadata_loader import log_unknown_turbines
        log_unknown_turbines(df['Turbine'], plant_meta, f"imputation:{plant_name}")

    min_t = df[time_col].min()
    max_t = df[time_col].max()
    full_idx = pd.date_range(min_t, max_t, freq='10min')

    # 1. Pivot Rüzgar ve Sıcaklık (çift zaman damgası çökme korumalı)
    if df.duplicated(subset=[time_col, 'Turbine']).any():
        df = df.drop_duplicates(subset=[time_col, 'Turbine'], keep='last')
    piv_wind = df.pivot(index=time_col, columns='Turbine', values=w_col).reindex(full_idx)
    piv_temp = df.pivot(index=time_col, columns='Turbine', values=temp_col).reindex(full_idx) if temp_col else pd.DataFrame(index=full_idx, columns=turbines, data=15.0)

    # Veri Kaynağı Matrisi
    piv_source = pd.DataFrame(index=full_idx, columns=turbines, data='Eksik')
    for t in turbines:
        piv_source.loc[piv_wind[t].notna(), t] = 'Orijinal'

    # Önceden 3D komşuları hesapla
    neighbors_map = {t: get_turbine_neighbors(plant_name, t, plant_meta) for t in turbines}

    # 2. Komşulardan Doldurma (Rüzgar Hızı ve Sıcaklık Bağımsız Taranır)
    for t in turbines:
        missing_mask = piv_wind[t].isna()
        if missing_mask.any():
            for n in neighbors_map[t]:
                if n not in piv_wind.columns:
                    continue
                fill_candidate = missing_mask & piv_wind[n].notna()
                if fill_candidate.any():
                    piv_wind.loc[fill_candidate, t] = piv_wind.loc[fill_candidate, n]
                    piv_source.loc[fill_candidate, t] = f"Komşu: {n}"
                    missing_mask = piv_wind[t].isna()
                    if not missing_mask.any():
                        break

        # Sıcaklık için en yakından uzağa sırayla tüm komşu türbinleri tara
        if temp_col:
            missing_temp_mask = piv_temp[t].isna()
            if missing_temp_mask.any():
                for n in neighbors_map[t]:
                    if n not in piv_temp.columns:
                        continue
                    fill_temp_cand = missing_temp_mask & piv_temp[n].notna()
                    if fill_temp_cand.any():
                        piv_temp.loc[fill_temp_cand, t] = piv_temp.loc[fill_temp_cand, n]
                        missing_temp_mask = piv_temp[t].isna()
                        if not missing_temp_mask.any():
                            break

    # 3. Kalan Eksiklikleri Open-Meteo'dan Doldurma (Şalt Kesintisi veya Genel Sensör Yokluğu)
    all_still_missing = piv_wind.isna().any(axis=1) | (piv_temp.isna().any(axis=1) if temp_col else False)
    if all_still_missing.any():
        missing_dates = piv_wind.index[all_still_missing]
        start_gap = missing_dates.min()
        end_gap = missing_dates.max()
        lat, lon = 40.36, 28.16
        if plant_meta:
            coords = [(t_id, float(t['latitude']), float(t['longitude'])) for t_id, t in plant_meta.items() if isinstance(t, dict) and 'latitude' in t and 'longitude' in t]
            if coords:
                c_lat = float(np.mean([c[1] for c in coords]))
                c_lon = float(np.mean([c[2] for c in coords]))
                dists = sorted([(np.hypot(c[1] - c_lat, c[2] - c_lon), c[1], c[2]) for c in coords])
                lat, lon = float(dists[0][1]), float(dists[0][2])
        if meteo_fetcher_fn is None:
            from loaders.meteo_service import get_open_meteo_data as meteo_fetcher_fn
        df_api = meteo_fetcher_fn(plant_name, lat, lon, start_gap, end_gap)
        if not df_api.empty:
            df_api = df_api.drop_duplicates(subset=['PCTimeStamp']).set_index('PCTimeStamp')
            api_wind = df_api['WindSpeed'].reindex(full_idx)
            api_temp = df_api['Temperature'].reindex(full_idx) if 'Temperature' in df_api.columns else None

            for t in turbines:
                m_api = piv_wind[t].isna() & api_wind.notna()
                if m_api.any():
                    piv_wind.loc[m_api, t] = api_wind.loc[m_api].astype(piv_wind[t].dtype)
                    piv_source.loc[m_api, t] = 'Open-Meteo'
                if temp_col and api_temp is not None:
                    m_api_temp = piv_temp[t].isna() & api_temp.notna()
                    if m_api_temp.any():
                        piv_temp.loc[m_api_temp, t] = api_temp.loc[m_api_temp].astype(piv_temp[t].dtype)

    # 4. Kesintisiz Possible Power Matrisi Hesaplama
    piv_possible_kw = pd.DataFrame(index=full_idx, columns=turbines, data=0.0)
    for t in turbines:
        pc_name = mapping.get(t) if mapping else None
        if pc_name and curves and pc_name in curves:
            c = curves[pc_name]
            w_vals = piv_wind[t].values
            # Sıcaklık sütunu yoksa piv_temp zaten 15.0 yedeğiyle doludur (M1);
            # rakım düzeltmesi temp yokluğunda da kapanmaz.
            t_vals = piv_temp[t].values
            t_meta_entry = resolve_turbine_meta(plant_meta, t) if plant_meta else {}
            _raw_tot_alt = t_meta_entry.get('total_hub_altitude_m')
            if _raw_tot_alt is not None:
                h_alt = float(_raw_tot_alt)
            elif t_meta_entry.get('altitude_m') is not None or t_meta_entry.get('hub_height_m') is not None:
                h_alt = float(t_meta_entry.get('altitude_m') or 0.0) + float(t_meta_entry.get('hub_height_m') or 0.0)
            else:
                h_alt = 550.0
            rho_ref = resolve_reference_density(t_meta_entry)

            if use_density:
                w_calc = normalize_wind_speed_iec(w_vals, t_vals, hub_altitude_m=h_alt, rho_ref=rho_ref)
            else:
                w_calc = w_vals

            piv_possible_kw[t] = np.interp(
                w_calc,
                c[c.columns[0]].values,
                c[c.columns[1]].values,
                left=0.0, right=0.0
            )

    # 5. Tabloyu Birleştirme (Grid + Orijinal SCADA)
    df_grid = piv_source.melt(ignore_index=False, var_name='Turbine', value_name='Data_Source').reset_index().rename(columns={'index': time_col})
    df_grid['Calculated_Possible_Power_kW'] = piv_possible_kw.melt(ignore_index=False, var_name='Turbine', value_name='val')['val'].values
    df_grid['Imp_Wind'] = piv_wind.melt(ignore_index=False, var_name='Turbine', value_name='val')['val'].values
    if temp_col:
        df_grid['Imp_Temp'] = piv_temp.melt(ignore_index=False, var_name='Turbine', value_name='val')['val'].values

    df_merged = pd.merge(df_grid, df, on=[time_col, 'Turbine'], how='left')
    df_merged[w_col] = df_merged[w_col].fillna(df_merged['Imp_Wind'])
    if temp_col:
        df_merged[temp_col] = df_merged[temp_col].fillna(df_merged['Imp_Temp'])

    cols_to_drop = [c for c in ['Imp_Wind', 'Imp_Temp'] if c in df_merged.columns]
    df_merged.drop(columns=cols_to_drop, inplace=True)
    df_merged = df_merged.sort_values([time_col, 'Turbine']).reset_index(drop=True)

    del piv_wind, piv_temp, piv_source, piv_possible_kw, df_grid
    gc.collect()
    df_merged = optimize_dtypes(df_merged)
    return df_merged


