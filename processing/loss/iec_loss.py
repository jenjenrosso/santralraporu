"""
Ortak IEC 61400-12 Hava Yoğunluğu Düzeltmeli Üretim Kaybı (Lost kWh) Hesaplama Modülü.
Ana uygulamadaki turbine_metadata.json, power_curves.parquet ve pc_mapping.parquet verilerinden beslenir;
sabit saha/eğri tablosu içermez. Eğrisi veya metadatası eksik türbinler için sessiz 0 yazmaz,
açık uyarı üretir.
"""

from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from loaders.event_processor import normalize_turbine_code
from loaders.metadata_loader import load_power_curve_master, load_turbine_metadata, resolve_turbine_meta
from calculators.atmospheric import (
    calculate_air_density as _calc_air_density,
    normalize_wind_speed_to_density as _norm_ws_density,
    sanitize_ambient_temp_c,
)


def _prepare_curve_arrays(df_curve: pd.DataFrame) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    """Güç eğrisi DataFrame'inden cut-in/cut-out korumalı (wind, power) NumPy dizileri üretir."""
    if df_curve is None or df_curve.empty or df_curve.shape[1] < 2:
        return None
    ws = pd.to_numeric(df_curve.iloc[:, 0], errors="coerce").values
    pw = pd.to_numeric(df_curve.iloc[:, 1], errors="coerce").values
    mask = ~(np.isnan(ws) | np.isnan(pw))
    ws, pw = ws[mask], pw[mask]
    if len(ws) == 0:
        return None

    order = np.argsort(ws)
    ws, pw = ws[order], pw[order]

    cut_in = float(ws[0])
    cut_out = float(ws[-1])

    ws_ext = np.concatenate(([0.0, max(0.0, cut_in - 0.01)], ws, [cut_out + 0.01]))
    pw_ext = np.concatenate(([0.0, 0.0], pw, [0.0]))
    return ws_ext, pw_ext


def interpolate_power_from_df(wind_speed: float, curve_arrays: Tuple[np.ndarray, np.ndarray]) -> float:
    """Verilen rüzgar hızına (m/s) karşılık gelen güç değerini (kW) lineer interpolasyonla hesaplar."""
    if wind_speed is None or np.isnan(wind_speed) or wind_speed < 0:
        return 0.0
    ws_arr, pw_arr = curve_arrays
    if wind_speed > ws_arr[-1]:
        return 0.0
    return float(np.interp(wind_speed, ws_arr, pw_arr))


def compute_air_density(total_hub_elev_m: float, temp_celsius: float) -> float:
    """
    IEC 61400-12-1 standart atmosfer kot bazlı barometrik basınç ve ideal gaz yasası ile hava yoğunluğu (kg/m^3).
    Sensör koruma bandı (-35..+55 °C) üzerinden calculators.atmospheric modülüne delege eder.
    """
    if temp_celsius is None or pd.isna(temp_celsius):
        return float(_calc_air_density(15.0, hub_altitude_m=total_hub_elev_m))
    return float(_calc_air_density(float(temp_celsius), hub_altitude_m=total_hub_elev_m))


def normalize_wind_speed_iec(v_measured: float, rho: float, rho_0: float = 1.225) -> float:
    """IEC 61400-12-1 güç eğrisi hava yoğunluğu hız normalizasyonu: V_norm = V * (rho / rho_0)^(1/3)."""
    if v_measured is None or v_measured <= 0 or np.isnan(v_measured):
        return 0.0
    return float(_norm_ws_density(float(v_measured), float(rho), rho_ref=float(rho_0)))


def calculate_event_production_losses(
    df_events: pd.DataFrame,
    wind_bundle: Dict[str, Any],
    plant_name: str = "6 - Kiyikoy WPP",
    turbine_meta: Optional[Dict[str, Any]] = None,
    power_curves: Optional[Dict[str, pd.DataFrame]] = None,
) -> pd.DataFrame:
    """
    Her duruş olayının [Time from, Time to] aralığındaki 10 dakikalık rüzgar/sıcaklık dilimleriyle
    kesişen süreleri baz alarak Lost kWh (Düzeltmesiz ve Hava Yoğunluğu Düzeltmeli) hesaplar.
    Eğrisi veya metadatası eksik türbinler için sessiz 0 yazmaz; None bırakır ve uyarı ekler.
    """
    if df_events is None or df_events.empty:
        return df_events

    df_wind = wind_bundle.get("df_wind")
    df_temp = wind_bundle.get("df_temp")
    has_temp = wind_bundle.get("has_temperature", False)

    if df_wind is None or df_wind.empty:
        return df_events

    all_meta = turbine_meta if turbine_meta is not None else load_turbine_metadata()
    plant_meta_raw = all_meta.get(plant_name, {}) if isinstance(all_meta, dict) else {}
    plant_meta: Dict[str, Any] = dict(plant_meta_raw)
    for _tk, _tv in plant_meta_raw.items():
        if isinstance(_tv, dict) and _tv.get("designation"):
            plant_meta.setdefault(normalize_turbine_code(_tv["designation"]), _tv)

    if power_curves is None:
        _loaded = load_power_curve_master()
        curves_dict = _loaded[1] if isinstance(_loaded, tuple) else _loaded
    else:
        curves_dict = power_curves

    prepared_curves: Dict[str, Optional[Tuple[np.ndarray, np.ndarray]]] = {}
    for pc_name, pc_df in (curves_dict or {}).items():
        prepared_curves[pc_name] = _prepare_curve_arrays(pc_df)

    df_res = df_events.copy()
    df_res["Time from"] = pd.to_datetime(df_res["Time from"])
    df_res["Time to"] = pd.to_datetime(df_res["Time to"])

    wind_dates = df_wind.index
    wind_dt_values = wind_dates.values
    step_ns = np.timedelta64(10, "m")
    n_wind = len(wind_dt_values)

    losses_uncorr: List[Optional[float]] = []
    losses_corr: List[Optional[float]] = []
    altitudes: List[Optional[float]] = []
    hub_heights: List[Optional[float]] = []
    total_hub_elevs: List[Optional[float]] = []
    power_curve_names: List[str] = []
    missing_curve_turbines: set = set()

    for _, row in df_res.iterrows():
        turb = normalize_turbine_code(row.get("Turbine", ""))
        t_start = row["Time from"]
        t_end = row["Time to"]

        meta = resolve_turbine_meta(plant_meta, turb)
        if not meta:
            missing_curve_turbines.add(turb)
            altitudes.append(None)
            hub_heights.append(None)
            total_hub_elevs.append(None)
            power_curve_names.append("EKSİK")
            losses_uncorr.append(None)
            losses_corr.append(None)
            continue

        alt = float(meta.get("altitude_m", 0.0))
        hub = float(meta.get("hub_height_m", 0.0))
        total_hub = float(meta.get("total_hub_altitude_m", alt + hub))
        p_curve_name = str(meta.get("power_curve", "")).strip()
        ref_rho = float(meta.get("reference_air_density_kg_m3", 1.225))
        curve_arr = prepared_curves.get(p_curve_name)

        altitudes.append(alt)
        hub_heights.append(hub)
        total_hub_elevs.append(total_hub)
        power_curve_names.append(p_curve_name or "EKSİK")

        if curve_arr is None:
            missing_curve_turbines.add(turb)
            losses_uncorr.append(None)
            losses_corr.append(None)
            continue

        if pd.isna(t_start) or pd.isna(t_end) or t_end <= t_start:
            losses_corr.append(0.0 if has_temp else None)
            losses_uncorr.append(0.0)
            continue

        start_np = np.datetime64(t_start)
        end_np = np.datetime64(t_end)

        idx_start = max(0, int(np.searchsorted(wind_dt_values, start_np - step_ns, side="right")) - 1)
        idx_end = min(n_wind, int(np.searchsorted(wind_dt_values, end_np, side="left")) + 1)

        sub_dates = wind_dates[idx_start:idx_end]
        if len(sub_dates) == 0:
            losses_corr.append(0.0 if has_temp else None)
            losses_uncorr.append(0.0)
            continue

        turb_wind_series = df_wind[turb] if turb in df_wind.columns else df_wind.mean(axis=1)
        turb_temp_series = (
            df_temp[turb]
            if (has_temp and df_temp is not None and turb in df_temp.columns)
            else (df_temp.mean(axis=1) if (has_temp and df_temp is not None) else None)
        )

        event_loss_uncorr = 0.0
        event_loss_corr = 0.0
        can_calc_corr = has_temp

        for dt in sub_dates:
            dt_end = dt + pd.Timedelta(minutes=10)
            overlap_sec = (min(t_end, dt_end) - max(t_start, dt)).total_seconds()
            if overlap_sec <= 0:
                continue

            dt_hours = overlap_sec / 3600.0
            v = float(turb_wind_series.get(dt, np.nan))
            if np.isnan(v):
                continue

            p_uncorr = interpolate_power_from_df(v, curve_arr)
            event_loss_uncorr += p_uncorr * dt_hours

            if can_calc_corr and turb_temp_series is not None:
                t_raw = turb_temp_series.get(dt, np.nan)
                t_amb = float(sanitize_ambient_temp_c(t_raw))
                rho = compute_air_density(total_hub, t_amb)
                v_norm = normalize_wind_speed_iec(v, rho, rho_0=ref_rho)
                p_corr = interpolate_power_from_df(v_norm, curve_arr)
                event_loss_corr += p_corr * dt_hours

        losses_uncorr.append(round(event_loss_uncorr, 2))
        losses_corr.append(round(event_loss_corr, 2) if can_calc_corr else None)

    df_res["Rakim_m"] = altitudes
    df_res["Hub_Yuksekligi_m"] = hub_heights
    df_res["Toplam_Hub_Kot_m"] = total_hub_elevs
    df_res["Guc_Egrisi"] = power_curve_names
    df_res["Lost kWh (Düzeltmesiz)"] = losses_uncorr
    df_res["Lost kWh (Hava Yoğunluğu Düzeltmeli)"] = losses_corr

    # Kanonik Lost kWh kolonunu da güncelle (eğri eksikse None kalır)
    df_res["Lost kWh"] = df_res["Lost kWh (Hava Yoğunluğu Düzeltmeli)"].where(
        df_res["Lost kWh (Hava Yoğunluğu Düzeltmeli)"].notna(),
        df_res["Lost kWh (Düzeltmesiz)"],
    )

    df_res.attrs["missing_curve_turbines"] = sorted(missing_curve_turbines)
    return df_res
