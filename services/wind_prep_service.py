"""
Wind Analysis Data Preparation Service
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu
"""

import os
import pandas as pd
import numpy as np
from typing import Tuple, List, Optional, Any


def _ortak_file_sig(fname: str) -> Tuple[int, int]:
    """Ortak veri dosyasının (mtime_ns, size) imzası; yoksa (0, 0)."""
    try:
        from config.data_paths import oku_ortak

        p = str(oku_ortak(fname))
        if p and os.path.exists(p):
            stt = os.stat(p)
            return int(stt.st_mtime_ns), int(stt.st_size)
    except Exception:
        pass
    return (0, 0)


def get_sector_angle(deg: float, sector_angles: np.ndarray) -> float:
    """Açı değerini (0-360) 16 yön sektörünün merkez açısına yuvarlar.

    NaN korunur (kuzey/0° uydurulmaz); sektör agregasyonları NaN'i hariç tutar.
    """
    if pd.isna(deg):
        return float("nan")
    deg = deg % 360
    idx = int(np.floor((deg + 11.25) / 22.5)) % 16
    return float(sector_angles[idx])


def vector_sector_angles(deg_series: pd.Series, sector_angles: np.ndarray) -> pd.Series:
    """get_sector_angle'ın vektör eşdeğeri (NaN korunur, agregasyondan hariç tutulur)."""
    out = pd.Series(np.full(len(deg_series), np.nan), index=deg_series.index, dtype=float)
    mask = deg_series.notna()
    if mask.any():
        d = deg_series[mask].astype(float) % 360
        idx = (np.floor((d + 11.25) / 22.5) % 16).astype(int).to_numpy()
        out[mask] = np.asarray(sector_angles, dtype=float)[idx]
    return out


def prepare_wind_scada_data(
    df_scada_input: pd.DataFrame,
    active_plant: str,
    use_curt: bool = True
) -> Tuple[pd.DataFrame, str, List[str], List[str], str, str, Any, Any, float, float, Optional[str], Optional[str]]:
    """
    Rüzgar analizi ekranı için SCADA verilerini hazırlar:
    - Zaman, güç, rüzgar hızı, rüzgar yönü ve ortam sıcaklığı kolonlarını çözer.
    - Kısıntı (curtailment) filtrelemesini uygular.
    - Komşu türbinler ve Open-Meteo üzerinden yön ve sıcaklık verilerini tamamlar.
    - 16 yön sektörünü hesaplar.
    """
    _wp_key = None
    try:
        import streamlit as _st
        _t_c0 = next((c for c in df_scada_input.columns if pd.api.types.is_datetime64_any_dtype(df_scada_input[c])), df_scada_input.columns[0] if len(df_scada_input.columns) else None)
        _t_first = df_scada_input[_t_c0].iloc[0] if (_t_c0 is not None and not df_scada_input.empty) else None
        _t_last = df_scada_input[_t_c0].iloc[-1] if (_t_c0 is not None and not df_scada_input.empty) else None
        _use_density = bool(_st.session_state.get("use_air_density_correction", True))
        _wp_key = (
            str(active_plant),
            bool(use_curt),
            bool(_use_density),
            int(len(df_scada_input)),
            str(_t_first),
            str(_t_last),
            tuple(str(c) for c in df_scada_input.columns),
            _ortak_file_sig("curtailment_intervals.parquet"),
            _ortak_file_sig("open_meteo_cache.parquet"),
        )
        _wp_cached = _st.session_state.get("_wind_prep_cache")
        if _wp_cached is not None and _wp_cached[0] == _wp_key:
            return _wp_cached[1]
    except Exception:
        _wp_key = None

    df_scada = df_scada_input.copy()

    time_col = None
    for col in df_scada.columns:
        if pd.api.types.is_datetime64_any_dtype(df_scada[col]):
            time_col = col
            break

    if not time_col:
        time_col = df_scada.columns[0]

    df_scada[time_col] = pd.to_datetime(df_scada[time_col])

    if use_curt:
        from data_processor import filter_curtailment_scada
        df_scada = filter_curtailment_scada(df_scada, time_col=time_col, plant_name=active_plant)

    min_date = df_scada[time_col].min().date()
    max_date = df_scada[time_col].max().date()

    from utils.column_resolver import resolve_columns
    _resolved_cols = resolve_columns(df_scada, active_plant)
    power_col = _resolved_cols['power']
    wind_speed_col = _resolved_cols['wind']
    dir_col = _resolved_cols['dir'][0] if _resolved_cols['dir'] else None

    # İki Kademeli Fiziksel Yön Tamamlama Hiyerarşisi:
    imputed_dir_source = None
    dir_missing_before = 0
    if dir_col and dir_col in df_scada.columns:
        dir_missing_before = df_scada[dir_col].isna().sum()
    else:
        dir_missing_before = len(df_scada)

    if not dir_col or df_scada[dir_col].isna().any():
        if not dir_col:
            dir_col = 'WindDir_deg'
            df_scada[dir_col] = np.nan

        from data_processor import get_open_meteo_data, get_turbine_neighbors, load_turbine_metadata
        
        # 1. Aşama: Komşu türbinlerden doldurma
        if 'Turbine' in df_scada.columns and df_scada['Turbine'].nunique() > 1 and df_scada[dir_col].notna().any():
            all_meta = load_turbine_metadata()
            plant_meta = all_meta.get(active_plant, {}) if isinstance(all_meta, dict) else all_meta
            turbines_list = sorted(df_scada['Turbine'].dropna().unique().tolist())
            piv_dir = df_scada.pivot(index=time_col, columns='Turbine', values=dir_col)
            neighbors_map = {t: get_turbine_neighbors(active_plant, t, plant_meta) for t in turbines_list}
            
            neighbor_filled = False
            for t in turbines_list:
                m_t = piv_dir[t].isna()
                if not m_t.any():
                    continue
                for n in neighbors_map.get(t, []):
                    if n in piv_dir.columns:
                        fill_c = m_t & piv_dir[n].notna()
                        if fill_c.any():
                            piv_dir.loc[fill_c, t] = piv_dir.loc[fill_c, n]
                            m_t = piv_dir[t].isna()
                            neighbor_filled = True
                            if not m_t.any():
                                break
            if neighbor_filled:
                df_unpiv = piv_dir.melt(ignore_index=False, var_name='Turbine', value_name='_ImpDir').reset_index()
                df_scada = pd.merge(df_scada, df_unpiv, on=[time_col, 'Turbine'], how='left')
                df_scada[dir_col] = df_scada[dir_col].fillna(df_scada['_ImpDir'])
                df_scada.drop(columns=['_ImpDir'], inplace=True, errors='ignore')
                imputed_dir_source = "En Yakın Komşu Türbinler"

        # 2. Aşama: Open-Meteo
        if df_scada[dir_col].isna().any():
            all_meta = load_turbine_metadata()
            plant_meta = all_meta.get(active_plant, {}) if isinstance(all_meta, dict) else all_meta
            lat, lon = 40.36, 28.16
            if plant_meta:
                coords = [(t_id, float(t['latitude']), float(t['longitude'])) for t_id, t in plant_meta.items() if isinstance(t, dict) and 'latitude' in t and 'longitude' in t]
                if coords:
                    lat = float(np.mean([c[1] for c in coords]))
                    lon = float(np.mean([c[2] for c in coords]))
            
            df_api = get_open_meteo_data(active_plant, lat, lon, df_scada[time_col].min(), df_scada[time_col].max())
            if not df_api.empty and 'WindDirection' in df_api.columns:
                api_map = df_api.drop_duplicates(subset=['PCTimeStamp']).set_index('PCTimeStamp')['WindDirection'].to_dict()
                mapped_dir = df_scada[time_col].dt.floor('10min').map(api_map)
                df_scada[dir_col] = df_scada[dir_col].fillna(mapped_dir)
                imputed_dir_source = f"{imputed_dir_source} + Open-Meteo Arşivi" if imputed_dir_source else "Open-Meteo Arşivi (100m Yön)"

        if imputed_dir_source:
            dir_missing_after = df_scada[dir_col].isna().sum()
            filled = dir_missing_before - dir_missing_after
            pct = (filled / len(df_scada)) * 100
            imputed_dir_source += f" | Tamamlanan: %{pct:.1f} ({filled:,} satır)"

    # Sıcaklık Sütunu Kontrolü ve Hiyerarşik Tamamlama
    temp_col = _resolved_cols['temp'][0] if _resolved_cols['temp'] else None
    
    imputed_temp_source = None
    temp_missing_before = 0
    if temp_col and temp_col in df_scada.columns:
        temp_missing_before = df_scada[temp_col].isna().sum()
    else:
        temp_missing_before = len(df_scada)

    if not temp_col or df_scada[temp_col].isna().any():
        if not temp_col:
            temp_col = 'Ortam Sıcaklığı (°C)'
            df_scada[temp_col] = np.nan

        from data_processor import get_open_meteo_data, get_turbine_neighbors, load_turbine_metadata
        all_meta = load_turbine_metadata()
        plant_meta = all_meta.get(active_plant, {}) if isinstance(all_meta, dict) else all_meta

        if 'Turbine' in df_scada.columns and df_scada['Turbine'].nunique() > 1 and df_scada[temp_col].notna().any():
            turbines_list = sorted(df_scada['Turbine'].dropna().unique().tolist())
            piv_temp = df_scada.pivot(index=time_col, columns='Turbine', values=temp_col)
            neighbors_map = {t: get_turbine_neighbors(active_plant, t, plant_meta) for t in turbines_list}
            
            temp_neighbor_filled = False
            for t in turbines_list:
                m_t = piv_temp[t].isna()
                if not m_t.any():
                    continue
                for n in neighbors_map.get(t, []):
                    if n in piv_temp.columns:
                        fill_c = m_t & piv_temp[n].notna()
                        if fill_c.any():
                            piv_temp.loc[fill_c, t] = piv_temp.loc[fill_c, n]
                            m_t = piv_temp[t].isna()
                            temp_neighbor_filled = True
                            if not m_t.any():
                                break
            if temp_neighbor_filled:
                df_unpiv_t = piv_temp.melt(ignore_index=False, var_name='Turbine', value_name='_ImpTemp').reset_index()
                df_scada = pd.merge(df_scada, df_unpiv_t, on=[time_col, 'Turbine'], how='left')
                df_scada[temp_col] = df_scada[temp_col].fillna(df_scada['_ImpTemp'])
                df_scada.drop(columns=['_ImpTemp'], inplace=True, errors='ignore')
                imputed_temp_source = "En Yakın Komşu Türbinler"

        if df_scada[temp_col].isna().any():
            lat, lon = 40.36, 28.16
            if plant_meta:
                coords = [(t_id, float(t['latitude']), float(t['longitude'])) for t_id, t in plant_meta.items() if isinstance(t, dict) and 'latitude' in t and 'longitude' in t]
                if coords:
                    lat = float(np.mean([c[1] for c in coords]))
                    lon = float(np.mean([c[2] for c in coords]))
            
            df_api = get_open_meteo_data(active_plant, lat, lon, df_scada[time_col].min(), df_scada[time_col].max())
            if not df_api.empty and 'Temperature' in df_api.columns:
                api_temp_map = df_api.drop_duplicates(subset=['PCTimeStamp']).set_index('PCTimeStamp')['Temperature'].to_dict()
                mapped_temp = df_scada[time_col].dt.floor('10min').map(api_temp_map)
                df_scada[temp_col] = df_scada[temp_col].fillna(mapped_temp)
                imputed_temp_source = f"{imputed_temp_source} + Open-Meteo Arşivi" if imputed_temp_source else "Open-Meteo Arşivi (2m Sıcaklık)"

        if imputed_temp_source:
            temp_missing_after = df_scada[temp_col].isna().sum()
            filled_t = temp_missing_before - temp_missing_after
            pct_t = (filled_t / len(df_scada)) * 100
            imputed_temp_source += f" | Tamamlanan: %{pct_t:.1f} ({filled_t:,} satır)"

        if df_scada[temp_col].isna().any():
            df_scada[temp_col] = df_scada[temp_col].fillna(15.0)
            imputed_temp_source = f"{imputed_temp_source} + ISO Standard Atmosfer (15.0°C)" if imputed_temp_source else "ISO Standard Atmosfer (15.0°C)"

    sector_angles = np.linspace(0, 337.5, 16)
    df_scada['Sector_Angle'] = vector_sector_angles(pd.to_numeric(df_scada[dir_col], errors='coerce'), sector_angles)

    min_t = float(np.floor(df_scada[temp_col].min()))
    max_t = float(np.ceil(df_scada[temp_col].max()))
    if min_t == max_t:
        min_t -= 5.0
        max_t += 5.0

    _result = (
        df_scada, time_col, power_col, wind_speed_col, dir_col, temp_col,
        min_date, max_date, min_t, max_t, imputed_dir_source, imputed_temp_source
    )
    if _wp_key is not None:
        try:
            import streamlit as _st
            _st.session_state["_wind_prep_cache"] = (_wp_key, _result)
        except Exception:
            pass
    return _result
