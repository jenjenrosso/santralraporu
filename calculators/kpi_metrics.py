import numpy as np
import pandas as pd
from calculators.atmospheric import normalize_wind_speed_iec
from domain.operational_limits import resolve_reference_density
from loaders.metadata_loader import resolve_turbine_meta
from loaders.column_resolver import resolve_run_counter_col, is_run_counter_reliable

def format_duration_hms(hours_float):
    """
    Ondalıklı saat değerini standart 'Saat:Dakika:Saniye' (HH:MM:SS) formatına dönüştürür.
    Örnek: 6.3 saat -> 06:18:00
    """
    if pd.isna(hours_float) or hours_float <= 0:
        return "00:00:00"
    total_seconds = int(round(float(hours_float) * 3600))
    h = total_seconds // 3600
    m = (total_seconds % 3600) // 60
    s = total_seconds % 60
    return f"{h:02d}:{m:02d}:{s:02d}"



def normalize_run_counter_to_seconds(series, col_name=None):
    """Run sayacını saniyeye çeviren tek kural (saat/saniye 3600x koruması).

    'run_hours' adlı veya maksimumu 24.5'i aşmayan sütunlar SAAT kabul edilir
    (×3600); diğerleri zaten saniyedir. NaN korunur (çağıran doldurur).
    """
    vals = pd.to_numeric(series, errors="coerce")
    name = str(col_name or "").lower()
    try:
        vmax = float(vals.max())
    except (TypeError, ValueError):
        vmax = float("nan")
    is_hours = ("run_hours" in name) or (vmax == vmax and vmax <= 24.5)
    if is_hours:
        return (vals * 3600.0).to_numpy(dtype=float)
    return vals.to_numpy(dtype=float)


def _calculate_plant_deviations_and_champions_impl(
    _df_scada_filtered,
    turbines,
    wind_col,
    power_col,
    temp_col,
    pc_mapping,
    pc_curves,
    plant_meta,
    use_density=False
):
    """
    Santral genelindeki tüm türbinlerin Power Curve sapma oranlarını ve model şampiyonlarını
    önbelleğe alarak (cache) son derece hızlı hesaplar.
    """
    turb_dev_map = {}
    turb_net_map = {}
    turb_knee_dev_map = {}
    if pc_mapping and pc_curves:
        for t_c in turbines:
            df_tc = _df_scada_filtered[_df_scada_filtered['Turbine'] == t_c]
            df_tc_run = df_tc[(df_tc[wind_col] >= 3.0) & (df_tc[wind_col] <= 25.0) & (df_tc[power_col] > 0.0)]
            # Birleşik şart: tam-çalışır dilim (saniye sayacında ≥ 599 sn, saat kolonunda ≥ 0.165 sa).
            # Kolon yoksa VEYA sayaç güvenilmezse (Gamesa all-zero / GE seyrek) filtresiz devam edilir;
            # güvenilirlik kapısı SSOT: loaders.column_resolver.is_run_counter_reliable.
            _run_col = resolve_run_counter_col(df_tc_run.columns)
            if _run_col is not None and is_run_counter_reliable(df_tc_run[_run_col]):
                _rv = pd.to_numeric(df_tc_run[_run_col], errors='coerce').fillna(0.0)
                _is_hours_col = ('run_hours' in str(_run_col).lower()) or (float(_rv.max()) <= 24.5 if len(_rv) else False)
                _min_run = 0.165 if _is_hours_col else 599.0
                df_tc_run = df_tc_run[_rv >= _min_run]
            m_pc_t = pc_mapping.get(t_c)
            if m_pc_t and m_pc_t in pc_curves and not df_tc_run.empty:
                d_p = pc_curves[m_pc_t]
                t_meta = resolve_turbine_meta(plant_meta, t_c)
                h_alt = float(t_meta.get('total_hub_altitude_m', 550.0))
                rho_ref = resolve_reference_density(t_meta)

                if use_density and temp_col and temp_col in df_tc_run.columns:
                    w_eval = normalize_wind_speed_iec(df_tc_run[wind_col].values, df_tc_run[temp_col].values, hub_altitude_m=h_alt, rho_ref=rho_ref)
                else:
                    w_eval = df_tc_run[wind_col].values

                _cw = pd.to_numeric(d_p[d_p.columns[0]], errors='coerce').to_numpy(dtype=float)
                _cp = pd.to_numeric(d_p[d_p.columns[1]], errors='coerce').to_numpy(dtype=float)
                _ok = np.isfinite(_cw) & np.isfinite(_cp)
                _cw, _cp = _cw[_ok], _cp[_ok]
                _ord = np.argsort(_cw)
                _cw, _cp = _cw[_ord], _cp[_ord]
                exp_p = np.where(np.isfinite(w_eval), np.interp(w_eval, _cw, _cp, left=0.0, right=0.0), 0.0) if len(_cw) else np.zeros(len(w_eval), dtype=float)
                exp_m = exp_p.sum()
                act_m = df_tc_run[power_col].sum()
                # Birleşik metrik: kırpılmış sapma (fazla üretim eksikten düşmez).
                under_m = np.maximum(0.0, exp_p - df_tc_run[power_col].values).sum()
                dev_p = ((under_m / exp_m) * 100.0) if exp_m > 0 else 0.0
                turb_dev_map[t_c] = dev_p
                # Net sapma (işaretli): fazla üretim eksikten düşer (muhasebe bakışı).
                net_p = ((exp_m - act_m) / exp_m * 100.0) if exp_m > 0 else 0.0
                turb_net_map[t_c] = net_p

                # Knee Bölgesi (8.0 - 11.0 m/s) Sapması
                knee_mask = (w_eval >= 8.0) & (w_eval <= 11.0)
                if knee_mask.any():
                    exp_k = exp_p[knee_mask].sum()
                    act_k = df_tc_run[power_col].values[knee_mask].sum()
                    turb_knee_dev_map[t_c] = ((exp_k - act_k) / exp_k * 100.0) if exp_k > 0 else 0.0
                else:
                    turb_knee_dev_map[t_c] = dev_p
            else:
                turb_dev_map[t_c] = 0.0
                turb_net_map[t_c] = 0.0
                turb_knee_dev_map[t_c] = 0.0

    model_champions = {}
    model_turb_map = {}
    if pc_mapping:
        for m_pc in set(pc_mapping.values()):
            m_turbs = [t for t, p in pc_mapping.items() if p == m_pc and t in turbines]
            if m_turbs:
                model_turb_map[m_pc] = m_turbs
                best_t = min(m_turbs, key=lambda t: turb_dev_map.get(t, 999.0))
                model_champions[m_pc] = best_t

    all_champions = set(model_champions.values())
    return turb_dev_map, turb_net_map, model_champions, model_turb_map, all_champions, turb_knee_dev_map


def _dev_sapma_sig(_df_scada_filtered, turbines, wind_col, power_col, temp_col,
                   pc_mapping, use_density):
    try:
        _dt = None
        for _c in _df_scada_filtered.columns:
            if pd.api.types.is_datetime64_any_dtype(_df_scada_filtered[_c]):
                _dt = pd.to_datetime(_df_scada_filtered[_c], errors='coerce')
                break
        return (tuple(turbines or []), str(wind_col), str(power_col), str(temp_col),
                bool(use_density), len(_df_scada_filtered),
                str(_dt.min()) if _dt is not None else '', str(_dt.max()) if _dt is not None else '',
                tuple(sorted((pc_mapping or {}).keys())))
    except Exception:
        return None


def _call_impl(_df_scada_filtered, turbines, wind_col, power_col, temp_col,
               pc_mapping, pc_curves, plant_meta, use_density):
    return _calculate_plant_deviations_and_champions_impl(
        _df_scada_filtered, turbines, wind_col, power_col, temp_col,
        pc_mapping, pc_curves, plant_meta, use_density)


def calculate_plant_deviations_and_champions(
    _df_scada_filtered,
    turbines,
    wind_col,
    power_col,
    temp_col,
    pc_mapping,
    pc_curves,
    plant_meta,
    use_density=False
):
    """Türbin sapma haritaları (yönetici hızlandırma önbelleği destekli). Kırpılmış sapma döndürür."""
    _sig = _dev_sapma_sig(_df_scada_filtered, turbines, wind_col, power_col,
                          temp_col, pc_mapping, use_density)
    if _sig is None:
        res = _call_impl(_df_scada_filtered, turbines, wind_col, power_col, temp_col,
                         pc_mapping, pc_curves, plant_meta, use_density)
        return (res[0], res[2], res[3], res[4], res[5])
    from utils.perf_cache import memo_compute
    res = memo_compute(
        'sapma', _sig,
        lambda: _call_impl(_df_scada_filtered, turbines, wind_col, power_col, temp_col,
                           pc_mapping, pc_curves, plant_meta, use_density))
    return (res[0], res[2], res[3], res[4], res[5])


def calculate_net_deviations(
    _df_scada_filtered,
    turbines,
    wind_col,
    power_col,
    temp_col,
    pc_mapping,
    pc_curves,
    plant_meta,
    use_density=False
):
    """İşaretli net sapma haritası (fazla üretim eksikten düşer)."""
    _sig = _dev_sapma_sig(_df_scada_filtered, turbines, wind_col, power_col,
                          temp_col, pc_mapping, use_density)
    if _sig is None:
        res = _call_impl(_df_scada_filtered, turbines, wind_col, power_col, temp_col,
                         pc_mapping, pc_curves, plant_meta, use_density)
        return res[1]
    from utils.perf_cache import memo_compute
    res = memo_compute(
        'sapma-net', _sig,
        lambda: _call_impl(_df_scada_filtered, turbines, wind_col, power_col, temp_col,
                           pc_mapping, pc_curves, plant_meta, use_density))
    return res[1]


def calculate_time_based_availability(run_hours: float, period_hours: float) -> float:
    """Zamana bağlı teknik emre amadelik oranını (%) hesaplar.

    Dönem saati <= 0 (veya geçersiz) ise oran tanımsızdır; sessizce %100
    dönmek yerine NaN döner (FAZ 3 kpi_engine Availability_Pct = NaN kuralı).
    """
    try:
        period = float(period_hours)
    except (TypeError, ValueError):
        return float("nan")
    if not np.isfinite(period) or period <= 0:
        return float("nan")
    return float(np.clip((run_hours / period) * 100.0, 0.0, 100.0))


def calculate_energy_based_availability(actual_mwh: float, possible_mwh: float) -> float:
    """Enerjiye bağlı emre amadelik oranını (%) hesaplar.

    Olası (teorik) enerji <= 0 (veya geçersiz) ise oran tanımsızdır; NaN döner.
    """
    try:
        possible = float(possible_mwh)
    except (TypeError, ValueError):
        return float("nan")
    if not np.isfinite(possible) or possible <= 0:
        return float("nan")
    return float(np.clip((actual_mwh / possible) * 100.0, 0.0, 100.0))


def calculate_capacity_factor(actual_energy_mwh: float, rated_capacity_mw: float, hours: float) -> float:
    """Kapasite faktörünü (%) hesaplar."""
    theoretical = rated_capacity_mw * hours
    if theoretical <= 0:
        return 0.0
    return float(np.clip((actual_energy_mwh / theoretical) * 100.0, 0.0, 100.0))


def calculate_mtbf(total_operating_hours: float, failure_count: int) -> float:
    """Mean Time Between Failures (saat)."""
    if failure_count <= 0:
        return float(total_operating_hours)
    return float(total_operating_hours / failure_count)


def calculate_mttr(total_downtime_hours: float, failure_count: int) -> float:
    """Mean Time To Repair (saat)."""
    if failure_count <= 0:
        return 0.0
    return float(total_downtime_hours / failure_count)



