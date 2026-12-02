import pandas as pd
from utils.config_manager import config

def resolve_columns(df: pd.DataFrame, plant_id: str = None) -> dict:
    """
    Centralized column resolution utility.
    If plant_id is provided and found in config, it uses the exact names from YAML.
    Otherwise, it falls back to comprehensive heuristics matching all views.
    
    Returns a dictionary with standard keys:
    'wind', 'power', 'dir', 'temp', 'pitch', 'rpm', 'time'
    """
    if df is None or df.empty:
        return {'wind': [], 'power': [], 'dir': [], 'temp': [], 'pitch': [], 'rpm': [], 'time': []}

    cols = df.columns
    res = {'wind': [], 'power': [], 'dir': [], 'temp': [], 'pitch': [], 'rpm': [], 'time': []}
    
    # 1. Config bazlı çözümleme
    if plant_id:
        cfg = config.get_plant_config(plant_id)
        if cfg and 'scada_format' in cfg:
            sf = cfg['scada_format']
            if sf.get('wind_speed_col') in cols: res['wind'] = [sf.get('wind_speed_col')]
            if sf.get('active_power_col') in cols: res['power'] = [sf.get('active_power_col')]
            if sf.get('pitch_angle_col') in cols: res['pitch'] = [sf.get('pitch_angle_col')]
            if sf.get('rpm_col') in cols: res['rpm'] = [sf.get('rpm_col')]
            
    # 2. Akıllı Heuristics Fallback'leri (önce kanonik isimler)
    if not res['wind']:
        if 'WindSpeed_ms' in cols:
            res['wind'] = ['WindSpeed_ms']
        else:
            res['wind'] = [c for c in cols if any(k in c.lower() for k in ['windspeed', 'wind speed', 'rüzgar hızı', 'ruzgar hizi', 'wind_speed']) and not any(ex in c.lower() for ex in ['dir', 'yön', 'yon', 'stddev', 'std_dev', 'std'])]
            if not res['wind']:
                res['wind'] = [c for c in cols if any(k in c.lower() for k in ['wind', 'rüzgar', 'ruzgar']) and not any(ex in c.lower() for ex in ['dir', 'yön', 'yon'])]
            
    if not res['power']:
        if 'ActivePower_kW' in cols:
            res['power'] = ['ActivePower_kW']
        else:
            res['power'] = [c for c in cols if any(k in c.lower() for k in ['active power', 'aktif güç', 'active_power', 'activepower', 'total active power', 'grid production power']) and not any(ex in c.lower() for ex in ['possible', 'reactive', 'reaktif', 'limit', 'setpoint', 'derate'])]
            if not res['power']:
                res['power'] = [c for c in cols if any(k in c.lower() for k in ['power', 'güç', 'guc']) and not any(ex in c.lower() for ex in ['possible', 'reactive', 'reaktif', 'limit', 'setpoint', 'derate'])]
            
    if not res['dir']:
        if 'WindDir_deg' in cols:
            res['dir'] = ['WindDir_deg']
        else:
            res['dir'] = [
                c for c in cols
                if any(k in c.lower() for k in ['winddir absolute', 'direction', 'yön', 'yon', 'nacelle', 'yaw', 'dir', 'vane'])
                and not any(ex in c.lower() for ex in ['pitch', 'relative'])
            ]
        
    if not res['temp']:
        if 'AmbientTemp_C' in cols:
            res['temp'] = ['AmbientTemp_C']
        else:
            res['temp'] = [
                c for c in cols
                if any(k in c.lower() for k in ['temp', 'sıcaklık', 'sicaklik'])
                and not any(ex in c.lower() for ex in ['phase', 'bearing', 'gear', 'gen', 'oil', 'inverter', 'wind', 'dir', 'power'])
            ]

    if not res['time']:
        dt_cols = [c for c in cols if pd.api.types.is_datetime64_any_dtype(df[c])]
        if dt_cols:
            res['time'] = dt_cols
        else:
            time_candidates = [c for c in cols if any(k in c.lower() for k in ['timestamp', 'pctimestamp', 'time', 'tarih', 'zaman'])]
            res['time'] = time_candidates if time_candidates else [cols[0]]
        
    return res

def get_primary_column(df: pd.DataFrame, col_type: str, plant_id: str = None, default=None):
    """Returns the single most appropriate column name for the requested type (wind, power, dir, temp, time)."""
    resolved = resolve_columns(df, plant_id)
    matches = resolved.get(col_type, [])
    return matches[0] if matches else default
