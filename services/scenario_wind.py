"""
Ruzgar senaryosu cekirdegi (DENEYSEL).
Saf hesap katmani; Streamlit bagimliligi yok.

Yontem (egri-delta, olcum tabanli):
- v' = v * (1 + pct/100); uretken dilimlerde (P>0)
  P'(t) = kirp(P(t) + [egri(v') - egri(v)], 0, meta_tavan).
  Meta tavan kurucudaki F4 ile aynidir (capacity_kw; yoksa tavan yok).
- Uretken olmayan dilimler aynen korunur (ariza 0, tuketim negatif).
- Teorik guc dilim seviyesinde kurucuyla ayni kuraldir:
  eslesik turbinlerde egri(v'); eslesik olmayanda 0 + yedek-egri deltasi;
  egrisizde 0. IEC varyanti yogunluk duzeltmeli ruzgarda ayni egriden.
- Overperf'(gun) = dilimlerde max(0, tavanli_P' - Theo') toplami.
- Underperformance oranla olceklenir (k = senaryo/baz uretim);
  durus/kisinti kayiplari ve saatler degismez.
- %0 kaydirici tum ciktiyi baza esitler (degismezlik testle kilitli).

SILME NOTU: deneysel sayfa kaldirilirken bu dosya + testi silinir;
baska hicbir dosya bu modulu import etmez.
"""
import logging

import numpy as np
import pandas as pd

from calculators.atmospheric import normalize_wind_speed_iec
from domain.operational_limits import resolve_reference_density
from services.dashboard_agg import binned_median, expected_power

logger = logging.getLogger(__name__)

STEP_HOURS = 10.0 / 60.0


def _oem_curve_arrays(t_code, pc_mapping, pc_curves, min_points=1):
    """Turbinin OEM/master egrisi (sirali ruzgar, guc) veya None."""
    try:
        if pc_mapping and pc_curves:
            name = pc_mapping.get(t_code)
            if name and name in pc_curves:
                d = pc_curves[name]
                if d is not None and len(getattr(d, 'columns', [])) >= 2 and len(d):
                    w = pd.to_numeric(d[d.columns[0]], errors='coerce').to_numpy(dtype=float)
                    p = pd.to_numeric(d[d.columns[1]], errors='coerce').to_numpy(dtype=float)
                    ok = np.isfinite(w) & np.isfinite(p)
                    if int(ok.sum()) >= min_points:
                        s_idx = np.argsort(w[ok])  # kurucu gibi sirala (interp sarti)
                        return w[ok][s_idx], p[ok][s_idx]
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] scenario_wind._oem_curve_arrays: %s", e)
    return None


def _builder_mapped(t_code, pc_mapping, pc_curves):
    """Kurucu bu turbine teorik guc yazar mi (eslesme + egri anahtari)?"""
    try:
        return bool(pc_mapping and pc_curves and pc_mapping.get(t_code) in pc_curves)
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] scenario_wind._builder_mapped: %s", e)
        return False


def _fallback_curve_arrays(w_base, p_base):
    """Uretken dilimlerden kutulanmis medyan egrisi veya None."""
    try:
        centers, medians, counts = binned_median(w_base, p_base)
        ok = np.isfinite(medians) & (counts > 0)
        if int(ok.sum()) >= 2:
            med_filled = np.interp(centers, centers[ok], medians[ok],
                                   left=0.0, right=0.0)
            return np.asarray(centers, dtype=float), np.asarray(med_filled, dtype=float)
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] scenario_wind._fallback_curve_arrays: %s", e)
    return None


def _iec_wind(w_raw, temp_vals, hub_alt, rho_ref):
    """Yogunluk duzeltmeli ruzgar; girdiler bozuksa ham ruzgari dondurur."""
    try:
        return np.asarray(
            normalize_wind_speed_iec(np.asarray(w_raw, dtype=float),
                                     np.asarray(temp_vals, dtype=float),
                                     hub_altitude_m=float(hub_alt),
                                     rho_ref=float(rho_ref)),
            dtype=float)
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] scenario_wind._iec_wind: %s", e)
        return np.asarray(w_raw, dtype=float)


def _rated_cap_kw(t_code, turbine_meta):
    """Kurucu F4 tavani: meta capacity_kw (kW); yoksa tavan yok (inf)."""
    try:
        from loaders.metadata_loader import resolve_turbine_meta as _rtm_sw
        meta = turbine_meta if isinstance(turbine_meta, dict) else {}
        entry = (_rtm_sw(meta, t_code) or {}) or (meta.get(t_code) or {})
        if not entry:
            for k, v in meta.items():
                if isinstance(v, dict) and (v.get('designation') == t_code
                                            or v.get('turbine') == t_code
                                            or str(k) == str(t_code)):
                    entry = v
                    break
        v = float((entry or {}).get('capacity_kw', 0) or 0)
        return v if v > 0 else np.inf
    except (TypeError, ValueError):
        return np.inf


def scenario_power(df_scada, w_col, p_col, pct, pc_mapping=None, pc_curves=None,
                   turbine_col='Turbine', temp_col=None, turbine_meta=None):
    """Senaryo serileri (kW).

    Dondurur: dict(power, theo_std, theo_iec, over_std, over_iec,
    wind_factor, unmapped). Tum seriler dilim seviyesindedir.
    pct == 0 iken cikti bazla birebir aynidir (degismezlik).
    """
    pct_f = float(pct)
    factor = 1.0 + pct_f / 100.0
    n = len(df_scada)
    w = pd.to_numeric(df_scada[w_col], errors='coerce')
    p = pd.to_numeric(df_scada[p_col], errors='coerce').fillna(0.0)
    w_f = w.fillna(0.0).to_numpy(dtype=float)
    w_s = w.fillna(0.0) * factor
    w_sv = w_s.to_numpy(dtype=float)
    p_v = p.to_numpy(dtype=float)
    t_vals = (pd.to_numeric(df_scada[temp_col], errors='coerce').fillna(15.0)
              if temp_col and temp_col in df_scada.columns else None)
    out_p = p_v.copy()
    out_ts = np.zeros(n, dtype=float)
    out_ti = np.zeros(n, dtype=float)
    unmapped = []
    if turbine_col in df_scada.columns:
        turbs = df_scada[turbine_col].dropna().unique().tolist()
    else:
        turbs = ['__all__']
    for t in turbs:
        m = ((df_scada[turbine_col] == t).to_numpy(dtype=bool)
             if turbine_col in df_scada.columns else slice(None))
        mapped = _builder_mapped(t, pc_mapping, pc_curves)
        arr = _oem_curve_arrays(t, pc_mapping, pc_curves) if mapped else None
        prod_m = m & (p_v > 0) & np.isfinite(w_f)
        if arr is None:
            arr = (_fallback_curve_arrays(w_f[prod_m], p_v[prod_m])
                   if prod_m.any() else None)
            oem = False
        else:
            oem = True
        if arr is None:
            unmapped.append(t)
            continue  # guc aynen; Theo 0 (kurucuyla ayni)
        cw, cp = arr
        curve_base = expected_power(w_f[m], cw, cp)
        curve_scen = expected_power(w_sv[m], cw, cp)
        if oem:
            out_ts[m] = curve_scen
        else:
            out_ts[m] = curve_scen - curve_base  # kurucu bazda 0 verdigi icin
        if t_vals is not None:
            try:
                meta_t = (turbine_meta or {}).get(t, {}) if isinstance(turbine_meta, dict) else {}
                h_alt = float(meta_t.get('total_hub_altitude_m', 550.0) or 550.0)
                rho_ref = float(resolve_reference_density(meta_t))
                w_iec_b = _iec_wind(w_f[m], t_vals[m], h_alt, rho_ref)
                w_iec_s = _iec_wind(w_sv[m], t_vals[m], h_alt, rho_ref)
                c_iec_b = expected_power(w_iec_b, cw, cp)
                c_iec_s = expected_power(w_iec_s, cw, cp)
            except Exception as e:
                logger.debug("sessiz gecildi [Exception/gec] scenario_wind/IEC-meta: %s", e)
                c_iec_b = curve_base
                c_iec_s = curve_scen
            out_ti[m] = c_iec_s if oem else (c_iec_s - c_iec_b)
        else:
            out_ti[m] = curve_scen if oem else (curve_scen - curve_base)
        if pct_f != 0.0:
            cap = _rated_cap_kw(t, turbine_meta)
            delta = curve_scen - curve_base
            raw = p_v[m] + np.where(p_v[m] > 0, delta, 0.0)
            out_p[m] = np.where(p_v[m] > 0,
                                np.clip(raw, 0.0, cap),
                                p_v[m])
    if turbine_col in df_scada.columns:
        cap_by_t = {t: _rated_cap_kw(t, turbine_meta) for t in turbs}
        cap_arr = (df_scada[turbine_col].map(cap_by_t)
                   .fillna(np.inf).to_numpy(dtype=float))
    else:
        cap_arr = np.full(n, np.inf)
    p_capped = np.minimum(np.maximum(0.0, out_p), cap_arr)
    over_std = np.maximum(0.0, p_capped - out_ts)
    over_iec = np.maximum(0.0, p_capped - out_ti)
    idx = df_scada.index
    return {'power': pd.Series(out_p, index=idx),
            'theo_std': pd.Series(out_ts, index=idx),
            'theo_iec': pd.Series(out_ti, index=idx),
            'over_std': pd.Series(over_std, index=idx),
            'over_iec': pd.Series(over_iec, index=idx),
            'wind_factor': factor, 'unmapped': unmapped}


def _daily_sum_map(d, time_col, turbine_col, col, step_hours):
    d2 = d.copy()
    d2['_d'] = pd.to_datetime(d2[time_col], errors='coerce').dt.date
    grp = d2.groupby(['_d', turbine_col])[col].sum(min_count=1)
    scale = float(step_hours) / 1000.0
    return {'%s|%s' % k: v * scale for k, v in grp.to_dict().items()}


def _daily_mean_map(d, time_col, turbine_col, col):
    d2 = d.copy()
    d2['_d'] = pd.to_datetime(d2[time_col], errors='coerce').dt.date
    grp = d2.groupby(['_d', turbine_col])[col].mean()
    return {'%s|%s' % k: v for k, v in grp.to_dict().items()}


def rebuild_scenario_daily(df_daily_base, df_scen, time_col,
                           scen_w_col='_scen_w', scen_p_col='_scen_p',
                           scen_theo_col='_scen_theo', scen_theo_iec_col='_scen_theo_iec',
                           scen_over_col='_scen_over', scen_over_iec_col='_scen_over_iec',
                           step_hours=STEP_HOURS, turbine_col='Turbine'):
    """Baz gunluk cercevenin senaryo kopyasi (ayni sutunlar).

    Uretim + ruzgar + Theo + Overperf dilim toplamlarindan; Underperformance
    oranla olceklenir; kayip kalemleri ve saatler korunur. Egrisiz turbinlerin
    (unmapped) gunlerinde baz Theo/Overperf degerleri korunur.
    """
    out = df_daily_base.copy()
    if out.empty:
        return out
    try:
        prod_map = _daily_sum_map(df_scen, time_col, turbine_col, scen_p_col, step_hours)
        wind_map = _daily_mean_map(df_scen, time_col, turbine_col, scen_w_col)
        has_theo = scen_theo_col in df_scen.columns
        has_over = scen_over_col in df_scen.columns
        theo_map = _daily_sum_map(df_scen, time_col, turbine_col, scen_theo_col, step_hours) if has_theo else {}
        theo_iec_map = (_daily_sum_map(df_scen, time_col, turbine_col, scen_theo_iec_col, step_hours)
                        if scen_theo_iec_col in df_scen.columns else {})
        over_map = _daily_sum_map(df_scen, time_col, turbine_col, scen_over_col, step_hours) if has_over else {}
        over_iec_map = (_daily_sum_map(df_scen, time_col, turbine_col, scen_over_iec_col, step_hours)
                        if scen_over_iec_col in df_scen.columns else {})
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] scenario_wind.rebuild_scenario_daily: %s", e)
        return out
    keys = (pd.to_datetime(out['Date'], errors='coerce').dt.date.astype(str)
            + '|' + out[turbine_col].astype(str))
    clip_col = 'Prod_Clip_MWh' if 'Prod_Clip_MWh' in out.columns else 'Prod_MWh'
    base_prod = pd.to_numeric(out[clip_col], errors='coerce')
    scen_prod = keys.map(prod_map).fillna(base_prod)
    k = np.where((base_prod > 0) & np.isfinite(scen_prod),
                 scen_prod / base_prod, 1.0)
    out[clip_col] = scen_prod
    if 'Wind_Mean' in out.columns:
        out['Wind_Mean'] = keys.map(wind_map).fillna(out['Wind_Mean'])
    cons_col = 'Internal_Cons_MWh' if 'Internal_Cons_MWh' in out.columns else None
    if cons_col and 'Prod_MWh' in out.columns:
        cons = pd.to_numeric(out[cons_col], errors='coerce').fillna(0.0)
        out['Prod_MWh'] = (scen_prod - cons).clip(lower=0.0)
    if 'Theo_MWh' in out.columns:
        if has_theo:
            out['Theo_MWh'] = keys.map(theo_map).fillna(pd.to_numeric(out['Theo_MWh'], errors='coerce'))
        else:
            out['Theo_MWh'] = pd.to_numeric(out['Theo_MWh'], errors='coerce') * k
    if 'Theo_MWh_IEC' in out.columns:
        if theo_iec_map:
            out['Theo_MWh_IEC'] = keys.map(theo_iec_map).fillna(pd.to_numeric(out['Theo_MWh_IEC'], errors='coerce'))
        elif has_theo:
            out['Theo_MWh_IEC'] = keys.map(theo_map).fillna(pd.to_numeric(out['Theo_MWh_IEC'], errors='coerce'))
        else:
            out['Theo_MWh_IEC'] = pd.to_numeric(out['Theo_MWh_IEC'], errors='coerce') * k
    if 'Overperf_MWh' in out.columns:
        if has_over:
            out['Overperf_MWh'] = keys.map(over_map).fillna(pd.to_numeric(out['Overperf_MWh'], errors='coerce'))
    if 'Overperf_MWh_IEC' in out.columns:
        if over_iec_map:
            out['Overperf_MWh_IEC'] = keys.map(over_iec_map).fillna(pd.to_numeric(out['Overperf_MWh_IEC'], errors='coerce'))
        elif has_over:
            out['Overperf_MWh_IEC'] = keys.map(over_map).fillna(pd.to_numeric(out['Overperf_MWh_IEC'], errors='coerce'))
    for suffix in ('_IEC', '_Standart', ''):
        und_c = f'Underperf_MWh{suffix}'
        if und_c in out.columns:
            out[und_c] = pd.to_numeric(out[und_c], errors='coerce') * k
    return out
