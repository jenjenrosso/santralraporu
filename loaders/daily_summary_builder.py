# -*- coding: utf-8 -*-
"""Günlük Özet (daily_summary) ve Saf-Normal Maske Üreticisi."""
import re
import os
import logging
import numpy as np
import pandas as pd
from infrastructure.cache import safe_cache_data
from loaders.column_resolver import resolve_wind_speed_col, resolve_run_counter_col
from loaders.metadata_loader import load_power_curve_master, load_turbine_metadata, load_curtailment_intervals, filter_curtailment_scada, resolve_turbine_meta, _norm_turb_alias


def _resolve_ppc_rated_map(turbine_meta):
    """PPC dedektörü için SCADA-türbin-adı -> anma gücü (kW) haritası + saha MW.

    Seri-no anahtarlı metaları (Saros/Pelit) da kapsar: her kaydın anahtar,
    `turbine` ve `designation` yazımları ham + büyük harf + `_norm_turb_alias`
    (T01->WTG01) normalized halleriyle haritaya eklenir. Saha MW, benzersiz
    kayıtlar üzerinden bir kez toplanır (takma adlar iki kez sayılmaz).
    """
    rated = {}
    seen_caps = {}
    try:
        items = list((turbine_meta or {}).items())
    except Exception:
        return {}, None
    for _k, _e in items:
        if not isinstance(_e, dict):
            continue
        _c = None
        for _rk in ("rated_kw", "rated_power_kw", "capacity_kw"):
            try:
                _v = float(_e.get(_rk, 0) or 0)
            except (TypeError, ValueError):
                continue
            if np.isfinite(_v) and _v > 0:
                _c = _v
                break
        if _c is None:
            continue
        seen_caps[id(_e)] = _c
        for _a in (_k, _e.get("turbine"), _e.get("designation")):
            if _a is None:
                continue
            try:
                if isinstance(_a, float) and np.isnan(_a):
                    continue
            except (TypeError, ValueError):
                pass
            _s = str(_a).strip()
            if not _s:
                continue
            rated.setdefault(_s, _c)
            rated.setdefault(_s.upper(), _c)
            try:
                rated.setdefault(_norm_turb_alias(_s), _c)
            except Exception:
                pass
    plant_mw = (float(sum(seen_caps.values())) / 1000.0) if seen_caps else None
    return rated, plant_mw


def _rated_kw_from_meta(turbine_meta, turbine_id):
    """Türbin meta kaydından anma gücünü (kW) `resolve_turbine_meta` ile çözer.

    Seri-no anahtarlı Saros/Pelit metadata'sı WTGxx sorgusunda bulunur;
    `rated_kw` / `rated_power_kw` önceliklidir, yoksa `capacity_kw` kullanılır.
    """
    try:
        entry = resolve_turbine_meta(turbine_meta, turbine_id)
    except Exception:
        entry = None
    if not isinstance(entry, dict) or not entry:
        return None
    for key in ("rated_kw", "rated_power_kw", "capacity_kw"):
        if key not in entry:
            continue
        try:
            val = float(entry.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if np.isfinite(val) and val > 0:
            return val
    return None


def _rated_map_for_turbines(turbine_meta, unique_turbines, fallback):
    """Benzersiz türbin listesi için tek seferlik {turbin: anma_kW} sözlüğü üretir."""
    out = {}
    for t in (unique_turbines if unique_turbines is not None else []):
        try:
            if t is None or (isinstance(t, float) and np.isnan(t)):
                continue
            if t in out:
                continue
        except TypeError:
            continue
        val = _rated_kw_from_meta(turbine_meta, t)
        out[t] = float(val) if val is not None else float(fallback)
    return out


from loaders.metadata_loader import log_unknown_turbines
from calculators.atmospheric import normalize_wind_speed_iec
from domain.operational_limits import resolve_reference_density

logger = logging.getLogger(__name__)




# =========================================================================
# GÜNLÜK ÖZET ÖNBELLEKLEME (AGGREGATION PRE-CACHING)
# =========================================================================

def _compute_event_coverage_masks(ts_vals, turb_vals, df_event):
    """
    Her 10 dakikalık SCADA dilimi [ts, ts+10dk) için Event Log ile >=60 sn kesişim
    maskelerini (event_covered, event_is_grid) vektörel ve O((N+E) log N) bellek-dostu
    biçimde hesaplar (2B matris tahsisi yok).
    """
    n = len(ts_vals)
    event_covered = np.zeros(n, dtype=bool)
    event_is_grid = np.zeros(n, dtype=bool)
    if n == 0 or df_event is None or getattr(df_event, "empty", True) or "Turbine" not in df_event.columns:
        return event_covered, event_is_grid

    ev_copy = df_event.copy()
    tf_col = next((c for c in ev_copy.columns if 'time from' in c.lower() or 'start' in c.lower()), 'Time from')
    tt_col = next((c for c in ev_copy.columns if 'time to' in c.lower() or 'bitiş' in c.lower() or 'end' in c.lower()), 'Time to')
    ev_copy[tf_col] = pd.to_datetime(ev_copy[tf_col], errors='coerce')
    ev_copy[tt_col] = pd.to_datetime(ev_copy[tt_col], errors='coerce')
    ev_copy = ev_copy.dropna(subset=[tf_col, tt_col])
    if ev_copy.empty:
        return event_covered, event_is_grid

    # Milisaniye int64 dönüşümü: [t, t+600_000) ile [es, ee) kesişimi >= 60_000 ms
    # (ee - es >= 60_000 iken) tam olarak es - 540_000 <= t <= ee - 60_000 koşuluna denktir.
    ts_dt = pd.to_datetime(ts_vals, errors='coerce')
    valid_ts = ~pd.isna(ts_dt)
    if not np.any(valid_ts):
        return event_covered, event_is_grid
    ts_ms = ts_dt.values.astype('datetime64[ms]').astype('int64')

    from domain.enums import is_yat_dispatch_event_mask
    for turb, grp in ev_copy.groupby('Turbine', sort=False):
        idx = np.flatnonzero((turb_vals == turb) & valid_ts)
        if len(idx) == 0:
            continue
        t_s = ts_ms[idx]
        if len(t_s) > 1 and np.any(t_s[1:] < t_s[:-1]):
            order = np.argsort(t_s, kind='mergesort')
            t_s_ord = t_s[order]
        else:
            order = None
            t_s_ord = t_s

        ev_s_ms = grp[tf_col].values.astype('datetime64[ms]').astype('int64')
        ev_e_ms = grp[tt_col].values.astype('datetime64[ms]').astype('int64')
        is_grid_arr = np.asarray(is_yat_dispatch_event_mask(grp), dtype=bool)

        cov = np.zeros(len(t_s_ord), dtype=bool)
        grid_cov = np.zeros(len(t_s_ord), dtype=bool)
        for es, ee, is_g in zip(ev_s_ms, ev_e_ms, is_grid_arr):
            if ee - es < 60_000:
                continue
            i0 = int(np.searchsorted(t_s_ord, es - 540_000, side='left'))
            i1 = int(np.searchsorted(t_s_ord, ee - 60_000, side='right'))
            if i1 > i0:
                cov[i0:i1] = True
                if is_g:
                    grid_cov[i0:i1] = True

        if order is not None:
            target_idx = idx[order]
            event_covered[target_idx] = cov
            event_is_grid[target_idx] = grid_cov
        else:
            event_covered[idx] = cov
            event_is_grid[idx] = grid_cov

    return event_covered, event_is_grid


def _resolve_power_limit_cols(columns):
    """SCADA kolon adlarından (genel, harici, dahili) limit sütunlarını çözer."""
    """
    Güç limiti kolonlarını ayrıştırır:
      - ext_limit_col: Dış kaynaklı YAT / Curtailment limiti (GE 'External Power Limit')
      - int_limit_col: Türbin dahili kısması (GE 'Internal Power Limit')
      - eff_limit_col: Etkin toplam güç limiti ('ActivePowerLimit_kW' / 'Active power limit')
    Öncelik sırası: 'Internal Power Limit' kolonunun 'ActivePowerLimit_kW' kolonunu
    gölgelemesini önler.
    """
    cols = list(columns)
    ext_col = next(
        (c for c in cols if "external" in str(c).lower() and "limit" in str(c).lower()),
        None,
    )
    int_col = next(
        (c for c in cols if "internal" in str(c).lower() and "limit" in str(c).lower()),
        None,
    )
    eff_col = next(
        (c for c in cols if any(k in str(c).lower() for k in ("activepowerlimit", "active power limit"))),
        None,
    )
    if eff_col is None and ext_col is None and int_col is None:
        eff_col = next(
            (c for c in cols if any(k in str(c).lower() for k in ("power limit", "power_limit"))),
            None,
        )
    return eff_col, ext_col, int_col


def _resolve_effective_power_limit(df_s, limit_col, ext_limit_col, int_limit_col, default_arr):
    """Etkin güç limitini (kW) tek kuraldan üretir: mevcut limit sütunlarının
    satır-bazlı minimumu; NaN hücreler türbin anma gücüne (default_arr) düşer.
    Limit sütunu yoksa (inf, False) döner. compute_pure_normal_mask ve
    build_daily_summary birebir aynı yardımcıyı kullanır."""
    import numpy as _np
    import pandas as _pd
    n = len(df_s)
    cols = [c for c in (limit_col, ext_limit_col, int_limit_col) if c]
    if not cols:
        return _np.full(n, _np.inf), False
    p_lim = _np.full(n, _np.inf)
    for _lc in cols:
        _arr = _pd.to_numeric(df_s[_lc], errors="coerce").fillna(_pd.Series(default_arr, index=df_s.index)).values
        p_lim = _np.minimum(p_lim, _arr)
    return p_lim, True


def compute_pure_normal_mask(
    df_scada,
    plant_name,
    mapping=None,
    curves=None,
    turbine_meta=None,
    time_col=None,
    p_col=None,
    w_col=None,
    temp_col=None,
    poss_col=None,
    df_event=None,
    inferred_curt_intervals=None,
):
    """
    10-dk SCADA satırları için Saf-Normal (Is_Pure_Normal) boolean maskesi.
    Mantık build_daily_summary ile birebir aynıdır (yan etkisiz salt okuma):
    alarm/run/kısıntı içermeyen dilimler True. Çağıran, maskeyi NaN slotlara
    yazar; mevcut True/False değerlere dokunulmaz.
    """
    import numpy as _np
    import pandas as _pd
    if df_scada is None or getattr(df_scada, "empty", True):
        return _np.array([], dtype=bool)
    df_s = df_scada
    n = len(df_s)
    if time_col is None or time_col not in df_s.columns:
        time_col = next((c for c in df_s.columns if _pd.api.types.is_datetime64_any_dtype(df_s[c])), None)
    if p_col is None or p_col not in df_s.columns:
        _pwr_ex = ['possible', 'reactive', 'reaktif', 'limit', 'derate', 'state', 'time', 'setpoint', 'curtail']
        p_col = next((c for c in df_s.columns if any(k in c.lower() for k in ['activepower_kw', 'activepower', 'active power', 'aktif güç', 'active_power', 'total active power', 'grid production power', 'power avg']) and not any(ex in c.lower() for ex in _pwr_ex)), None)
        if not p_col:
            p_col = next((c for c in df_s.columns if any(k in c.lower() for k in ['power', 'güç']) and not any(ex in c.lower() for ex in _pwr_ex)), None)
    if w_col is None or w_col not in df_s.columns:
        w_col = resolve_wind_speed_col(df_s.columns)
    if temp_col is None or temp_col not in df_s.columns:
        temp_col = next((c for c in df_s.columns if any(k in c.lower() for k in ['ambienttemp', 'ambient temp', 'dış ortam', 'sicaklik', 'temperature']) and not any(ex in c.lower() for ex in ['phase', 'bearing', 'gear', 'gen'])), None)
    if poss_col is None or poss_col not in df_s.columns:
        poss_col = next((c for c in df_s.columns if 'possible' in c.lower() and 'calculated' not in c.lower() and ('power' in c.lower() or 'güç' in c.lower())), None)
    if mapping is None or curves is None:
        try:
            m_all, c_all = load_power_curve_master()
            if mapping is None:
                mapping = m_all.get(plant_name, {})
            if curves is None:
                curves = c_all
        except Exception:
            mapping = mapping or {}
            curves = curves or {}
    if turbine_meta is None:
        try:
            turbine_meta = load_turbine_metadata().get(plant_name, {})
        except Exception:
            turbine_meta = {}
    elif isinstance(turbine_meta, dict) and plant_name in turbine_meta:
        turbine_meta = turbine_meta[plant_name]

    theo_kw = _np.zeros(n)
    if curves and w_col and w_col in df_s.columns and 'Turbine' in df_s.columns:
        try:
            mapping = mapping or {}
            norm_map = {}
            for mk, mv in mapping.items():
                nk = _norm_turb_alias(mk)
                if nk:
                    norm_map.setdefault(nk, mv)
            for turb in _pd.unique(df_s['Turbine'].dropna()):
                pc = mapping.get(turb)
                if pc not in curves:
                    pc = norm_map.get(_norm_turb_alias(turb))
                if pc not in curves:
                    pc = (resolve_turbine_meta(turbine_meta, turb) or {}).get('power_curve')
                if pc in curves:
                    c = curves[pc]
                    t_mask = (df_s['Turbine'] == turb).values
                    c_w = c.iloc[:, 0].values
                    c_p = c.iloc[:, 1].values
                    s_idx = _np.argsort(c_w)
                    w_raw = _np.nan_to_num(_pd.to_numeric(df_s.loc[t_mask, w_col].values, errors='coerce'), nan=0.0)
                    theo_kw[t_mask] = _np.interp(w_raw, c_w[s_idx], c_p[s_idx], left=0.0, right=0.0)
        except Exception as ex_theo:
            logger.debug("saf-normal Theo hesabı atlandı: %s", ex_theo)

    p_act = df_s[p_col].values if p_col in df_s.columns else _np.zeros(n)
    run_mask = p_act > 0.0
    limit_col, ext_limit_col, int_limit_col = _resolve_power_limit_cols(df_s.columns)
    run_hours_col = resolve_run_counter_col(df_s.columns)
    derate_state_col = next((c for c in df_s.columns if any(k in c.lower() for k in ['internalderatestate', 'deratestate', 'derate_state'])), None)
    derate_time_col = next((c for c in df_s.columns if any(k in c.lower() for k in ['internalderatetime', 'deratetime', 'derate_time'])), None)
    run_sec = df_s[run_hours_col].fillna(_pd.Series(_np.where(run_mask, 600.0, 0.0), index=df_s.index)).values if run_hours_col else _np.where(run_mask, 600.0, 0.0)
    if run_hours_col:
        from calculators.kpi_metrics import normalize_run_counter_to_seconds
        run_sec = normalize_run_counter_to_seconds(df_s[run_hours_col], run_hours_col)
        run_sec = _np.where(_np.isnan(run_sec), _np.where(run_mask, 600.0, 0.0), run_sec)
    if 'Turbine' in df_s.columns:
        _u_mask_turbs = _pd.unique(df_s['Turbine'].dropna())
        _rated_mask_map = _rated_map_for_turbines(turbine_meta, _u_mask_turbs, 3000.0)
        _def_lim_m = _pd.Series(df_s['Turbine'].values).map(_rated_mask_map).fillna(3000.0).to_numpy(dtype=float)
    else:
        _def_lim_m = _np.full(n, 3000.0, dtype=float)
    p_lim, has_any_limit = _resolve_effective_power_limit(df_s, limit_col, ext_limit_col, int_limit_col, _def_lim_m)
    d_state = df_s[derate_state_col].fillna(0.0).values if derate_state_col else _np.zeros(n)
    d_time = df_s[derate_time_col].fillna(0.0).values if derate_time_col else _np.zeros(n)
    # Her zaman kendi hesapladığımız teorik güç (Possible Power) kullanılır; ham OEM PossiblePower yok sayılır.
    oem_poss = theo_kw

    intervals = load_curtailment_intervals(plant_name)
    in_curt = _np.zeros(n, dtype=bool)
    merged_s = _np.array([])
    merged_e = _np.array([])
    if intervals:
        try:
            s_list = [s.to_datetime64() for s, e in intervals]
            e_list = [e.to_datetime64() for s, e in intervals]
            order = _np.argsort(s_list)
            s_sorted = _np.array(s_list)[order]
            e_sorted = _np.array(e_list)[order]
            ms = [s_sorted[0]]
            me = [e_sorted[0]]
            for s_val, e_val in zip(s_sorted[1:], e_sorted[1:]):
                if s_val <= me[-1]:
                    if e_val > me[-1]:
                        me[-1] = e_val
                else:
                    ms.append(s_val)
                    me.append(e_val)
            merged_s = _np.array(ms)
            merged_e = _np.array(me)
            ts_vals = _pd.to_datetime(df_s[time_col]).values if time_col else None
            if ts_vals is not None:
                pos = _np.searchsorted(merged_s, ts_vals, side='right') - 1
                in_curt = (pos >= 0) & (ts_vals < merged_e[_np.clip(pos, 0, len(merged_e) - 1)])
        except (TypeError, ValueError, IndexError, KeyError) as e:
            logger.warning("Curtailment aralığı birleştirme atlandı (%s aralık): %s", len(intervals), e)

    is_down_or_micro = (run_sec < 595.0) | (~run_mask)
    ext_curtail = (~is_down_or_micro) & (p_lim < (oem_poss - 20.0)) & (p_lim > 50.0)
    int_derate = (~is_down_or_micro) & (d_time > 10.0) & (~_np.isin(d_state, [0.0, 18.0]))
    yat_no_tag_curtail = ((~is_down_or_micro) & in_curt) if (not has_any_limit and not derate_state_col) else _np.zeros(n, dtype=bool)
    if inferred_curt_intervals:
        try:
            from calculators.unlabeled_curtailment import intervals_to_bool_mask as _pure_ppc_mask

            _pure_ts = _pd.to_datetime(df_s[time_col]).values if time_col else None
            _pure_inferred = _pure_ppc_mask(_pure_ts, inferred_curt_intervals) if _pure_ts is not None else _np.zeros(n, dtype=bool)
            yat_no_tag_curtail = yat_no_tag_curtail | ((~is_down_or_micro) & _pure_inferred)
        except Exception as e:
            logger.debug("Saf-normal PPC maskesi uygulanamadı (%s): %s", plant_name, e)
    is_curtailed = ext_curtail | int_derate | yat_no_tag_curtail
    gap_arr = df_s['Gap_Filled'].fillna(False).astype(bool).to_numpy() if 'Gap_Filled' in df_s.columns else _np.zeros(n, dtype=bool)
    pure_mask = _np.asarray((~is_down_or_micro) & (~is_curtailed) & (~gap_arr), dtype=bool)

    # Vestas harici türbinlerde (Run Hours sayacı olmayanlar) Event Log ile >=60 sn
    # kesişen 10 dk dilimler kısmi duruş olsa dahi Is_Pure_Normal=False işaretlenir.
    if isinstance(turbine_meta, dict) and turbine_meta and time_col and 'Turbine' in df_s.columns:
        is_vestas = _np.array([
            str((resolve_turbine_meta(turbine_meta, t) or {}).get('oem') or (resolve_turbine_meta(turbine_meta, t) or {}).get('manufacturer') or '').strip().lower() == 'vestas'
            for t in df_s['Turbine'].values
        ], dtype=bool)
        if (~is_vestas).any():
            ev_df = df_event
            if ev_df is None and plant_name:
                try:
                    from config.data_paths import oku_event
                    ep = str(oku_event(plant_name))
                    if os.path.exists(ep):
                        ev_df = _pd.read_parquet(ep)
                except Exception:
                    ev_df = None
            if ev_df is not None and not getattr(ev_df, 'empty', True):
                ev_cov, _ = _compute_event_coverage_masks(
                    _pd.to_datetime(df_s[time_col]).values,
                    df_s['Turbine'].values,
                    ev_df,
                )
                pure_mask = pure_mask & (~((~is_vestas) & ev_cov))
    return pure_mask


def build_daily_summary(
    plant_name,
    df_scada,
    df_event=None,
    mapping=None,
    curves=None,
    turbine_meta=None,
    time_col=None,
    p_col=None,
    w_col=None,
    temp_col=None,
    inferred_curt_intervals=None,
):
    """
    10 dakikalık SCADA ve Event Log verilerini gün ve türbin bazında
    önceden hesaplayıp atomik özet DataFrame'e dönüştürür.
    Tüm duruş ve güç kayıpları gün sınırlarına (00:00:00 - 23:59:59) göre kırpılır.
    """
    if df_scada is None or df_scada.empty:
        return pd.DataFrame()

    df_s = df_scada.copy()

    # Sütun tespiti
    if time_col is None or time_col not in df_s.columns:
        time_col = next((c for c in df_s.columns if pd.api.types.is_datetime64_any_dtype(df_s[c])), None)
        if not time_col:
            time_col = df_s.columns[0]
            df_s[time_col] = pd.to_datetime(df_s[time_col], errors='coerce')
    else:
        if not pd.api.types.is_datetime64_any_dtype(df_s[time_col]):
            df_s[time_col] = pd.to_datetime(df_s[time_col], errors='coerce')

    # F2 guard: yinelenen (Zaman, Türbin) satırı groupby.sum'da iki kez sayılır.
    if 'Turbine' in df_s.columns:
        _dup = int(df_s.duplicated(subset=[time_col, 'Turbine']).sum())
        if _dup:
            logger.warning("Yinelenen %d SCADA satırı düşürüldü (çift sayıma karşı).", _dup)
            df_s = df_s.drop_duplicates(subset=[time_col, 'Turbine'], keep='last')

    df_s['Date'] = df_s[time_col].dt.date

    if p_col is None or p_col not in df_s.columns:
        _pwr_ex = ['possible', 'reactive', 'reaktif', 'limit', 'derate', 'state', 'time', 'setpoint', 'curtail']
        p_col = next((c for c in df_s.columns if any(k in c.lower() for k in ['activepower_kw', 'activepower', 'active power', 'aktif güç', 'active_power', 'total active power', 'grid production power', 'power avg']) and not any(ex in c.lower() for ex in _pwr_ex)), None)
        if not p_col:
            p_col = next((c for c in df_s.columns if any(k in c.lower() for k in ['power', 'güç']) and not any(ex in c.lower() for ex in _pwr_ex)), None)

    if w_col is None or w_col not in df_s.columns:
        w_col = resolve_wind_speed_col(df_s.columns)

    if temp_col is None or temp_col not in df_s.columns:
        temp_col = next((c for c in df_s.columns if any(k in c.lower() for k in ['ambienttemp', 'ambient temp', 'dış ortam', 'sicaklik', 'temperature']) and not any(ex in c.lower() for ex in ['phase', 'bearing', 'gear', 'gen'])), None)

    poss_col = next((c for c in df_s.columns if 'possible' in c.lower() and 'calculated' not in c.lower() and ('power' in c.lower() or 'güç' in c.lower())), None)

    # Power Curve ve Metadata yükleme (verilmemişse)
    if mapping is None or curves is None:
        try:
            m_all, c_all = load_power_curve_master()
            if mapping is None:
                mapping = m_all.get(plant_name, {})
            if curves is None:
                curves = c_all
        except Exception:
            mapping = {}
            curves = {}

    if turbine_meta is None:
        try:
            turbine_meta = load_turbine_metadata().get(plant_name, {})
        except Exception:
            turbine_meta = {}
    elif isinstance(turbine_meta, dict) and plant_name in turbine_meta:
        turbine_meta = turbine_meta[plant_name]

    if 'Turbine' in df_s.columns:
        log_unknown_turbines(df_s['Turbine'], turbine_meta, f"ozet:{plant_name}")

    # Teorik güç ve IEC yoğunluk düzeltmeli güç hesapları
    df_s['Theo_kW'] = 0.0
    df_s['Theo_kW_IEC'] = 0.0

    if curves and w_col and w_col in df_s.columns and 'Turbine' in df_s.columns:
        from loaders.meteo_service import fill_missing_temp_from_local_cache
        has_any_temp_col = bool(temp_col and temp_col in df_s.columns)
        mapping = mapping or {}
        norm_map = {}
        for mk, mv in mapping.items():
            nk = _norm_turb_alias(mk)
            if nk:
                norm_map.setdefault(nk, mv)
        for turb in pd.unique(df_s['Turbine'].dropna()):
            pc = mapping.get(turb)
            if pc not in curves:
                pc = norm_map.get(_norm_turb_alias(turb))
            if pc not in curves:
                pc = (resolve_turbine_meta(turbine_meta, turb) or {}).get('power_curve')
            if pc in curves:
                c = curves[pc]
                t_mask = df_s['Turbine'] == turb
                c_w = c.iloc[:, 0].values
                c_p = c.iloc[:, 1].values
                s_idx = np.argsort(c_w)

                w_raw = df_s.loc[t_mask, w_col].values
                # Eksik rüzgar (örn. doldurulmuş iletişim-kesinti satırları) teoriyi zehirlemesin.
                w_raw = np.nan_to_num(pd.to_numeric(w_raw, errors='coerce'), nan=0.0)
                df_s.loc[t_mask, 'Theo_kW'] = np.interp(w_raw, c_w[s_idx], c_p[s_idx], left=0.0, right=0.0)

                if has_any_temp_col:
                    t_entry = resolve_turbine_meta(turbine_meta, turb)
                    h_alt = float(t_entry.get('total_hub_altitude_m', 550.0))
                    rho_ref = resolve_reference_density(t_entry)
                    t_vals = fill_missing_temp_from_local_cache(
                        df_s.loc[t_mask, time_col].values,
                        df_s.loc[t_mask, temp_col].values,
                        plant_name=plant_name,
                        fallback_c=15.0,
                    )
                    w_iec = normalize_wind_speed_iec(w_raw, t_vals, hub_altitude_m=h_alt, rho_ref=rho_ref)
                    df_s.loc[t_mask, 'Theo_kW_IEC'] = np.interp(w_iec, c_w[s_idx], c_p[s_idx], left=0.0, right=0.0)
                else:
                    # Sıcaklık sütunu yoksa bile rakım düzeltmesi kapanmaz: 15°C
                    # varsayılanıyla IEC normalizasyonu uygulanır (M1).
                    t_entry = resolve_turbine_meta(turbine_meta, turb)
                    h_alt = float(t_entry.get('total_hub_altitude_m', 550.0))
                    rho_ref = resolve_reference_density(t_entry)
                    t_vals = fill_missing_temp_from_local_cache(
                        df_s.loc[t_mask, time_col].values,
                        np.full(int(t_mask.sum()), np.nan),
                        plant_name=plant_name,
                        fallback_c=15.0,
                    )
                    w_iec = normalize_wind_speed_iec(w_raw, t_vals, hub_altitude_m=h_alt, rho_ref=rho_ref)
                    df_s.loc[t_mask, 'Theo_kW_IEC'] = np.interp(w_iec, c_w[s_idx], c_p[s_idx], left=0.0, right=0.0)

    if p_col in df_s.columns:
        p_raw = pd.to_numeric(df_s[p_col], errors='coerce').to_numpy(dtype=float)
        p_is_nan = np.isnan(p_raw)
        p_act = np.nan_to_num(p_raw, nan=0.0)
    else:
        p_is_nan = np.zeros(len(df_s), dtype=bool)
        p_act = np.zeros(len(df_s), dtype=float)
    gap_filled_arr = (
        df_s['Gap_Filled'].fillna(False).astype(bool).to_numpy()
        if 'Gap_Filled' in df_s.columns else np.zeros(len(df_s), dtype=bool)
    )
    run_mask = p_act > 0.0

    # 5 Yeni SCADA Etiketi Tespiti (IEC 61400-12 & IEC 61400-26)
    limit_col, ext_limit_col, int_limit_col = _resolve_power_limit_cols(df_s.columns)
    has_split_limits = bool(ext_limit_col or int_limit_col)
    has_any_limit_b = bool(limit_col or has_split_limits)
    run_hours_col = resolve_run_counter_col(df_s.columns)
    derate_state_col = next((c for c in df_s.columns if any(k in c.lower() for k in ['internalderatestate', 'deratestate', 'derate_state'])), None)
    derate_time_col = next((c for c in df_s.columns if any(k in c.lower() for k in ['internalderatetime', 'deratetime', 'derate_time'])), None)

    run_sec = df_s[run_hours_col].fillna(pd.Series(np.where(run_mask, 600.0, 0.0), index=df_s.index)).values if run_hours_col else np.where(run_mask, 600.0, 0.0)
    if run_hours_col:
        from calculators.kpi_metrics import normalize_run_counter_to_seconds
        run_sec = normalize_run_counter_to_seconds(df_s[run_hours_col], run_hours_col)
        run_sec = np.where(np.isnan(run_sec), np.where(run_mask, 600.0, 0.0), run_sec)
    df_s['Run_Hours'] = run_sec / 3600.0
    # Ham OEM AlarmActive kullanılmaz; tüm santrallerde standart olarak 0.0 tutulur.
    df_s['Alarm_Hours'] = 0.0
    # F4: türbin nominal güç tavanı — sensör sıçraması kayıp/overperf şişirmesin.
    # Meta yoksa tavan uygulanmaz (eski davranış). Üretim toplamları ham kalır.
    _t_codes, _u_turbs = pd.factorize(df_s['Turbine'], sort=False)
    _rated_lookup = _rated_map_for_turbines(turbine_meta, _u_turbs, np.inf) if len(_u_turbs) > 0 else {}
    if len(_u_turbs) > 0:
        _u_rated = np.array([_rated_lookup.get(t, np.inf) for t in _u_turbs], dtype=float)
    else:
        _u_rated = np.array([], dtype=float)
    if len(_u_turbs) == 1 and bool((_t_codes == 0).all()):
        rated_arr = np.full(len(df_s), _u_rated[0], dtype=float)
    elif len(_u_turbs) > 0:
        rated_arr = np.where(_t_codes >= 0, _u_rated[np.maximum(_t_codes, 0)], np.inf)
    else:
        rated_arr = np.empty(len(df_s), dtype=float)
    # Fiziksel spike koruması: sensör sıçraması 1.15×anma gücünü aşamaz.
    # Aynı tavan hem Overperf hem Prod_Clip için kullanılır (enerji dengesi kapanır).
    _cap_arr = np.where(np.isfinite(rated_arr), rated_arr * 1.15, np.inf)
    p_act_capped = np.minimum(np.maximum(0.0, p_act), _cap_arr)
    df_s['_P_CapClip_kW'] = p_act_capped
    _def_lim = np.where(np.isfinite(rated_arr), rated_arr, 3000.0)
    _has_ext_row = pd.to_numeric(df_s[ext_limit_col], errors='coerce').notna().values if ext_limit_col else np.zeros(len(df_s), dtype=bool)
    _has_int_row = pd.to_numeric(df_s[int_limit_col], errors='coerce').notna().values if int_limit_col else np.zeros(len(df_s), dtype=bool)
    p_ext_lim = (
        pd.to_numeric(df_s[ext_limit_col], errors='coerce').fillna(pd.Series(_def_lim, index=df_s.index)).values
        if ext_limit_col
        else np.full(len(df_s), np.inf)
    )
    p_int_lim = (
        pd.to_numeric(df_s[int_limit_col], errors='coerce').fillna(pd.Series(_def_lim, index=df_s.index)).values
        if int_limit_col
        else np.full(len(df_s), np.inf)
    )
    if has_any_limit_b:
        p_lim, _ = _resolve_effective_power_limit(df_s, limit_col, ext_limit_col, int_limit_col, _def_lim)
    else:
        p_lim = np.full(len(df_s), np.inf)
    d_state = df_s[derate_state_col].fillna(0.0).values if derate_state_col else np.zeros(len(df_s))
    d_time = df_s[derate_time_col].fillna(0.0).values if derate_time_col else np.zeros(len(df_s))

    # Her zaman kendi hesapladığımız teorik güç (Possible Power) kullanılır; ham OEM PossiblePower yok sayılır.
    oem_poss = df_s['Theo_kW'].values

    # Kısıntı (YAT / Curtailment) Zaman Aralıklarının Tespiti
    intervals = load_curtailment_intervals(plant_name)
    in_curt = np.zeros(len(df_s), dtype=bool)
    merged_s = np.array([])
    merged_e = np.array([])
    if intervals:
        try:
            s_list = [s.to_datetime64() for s, e in intervals]
            e_list = [e.to_datetime64() for s, e in intervals]
            order = np.argsort(s_list)
            s_sorted = np.array(s_list)[order]
            e_sorted = np.array(e_list)[order]
            ms = [s_sorted[0]]
            me = [e_sorted[0]]
            for s_val, e_val in zip(s_sorted[1:], e_sorted[1:]):
                if s_val <= me[-1]:
                    if e_val > me[-1]:
                        me[-1] = e_val
                else:
                    ms.append(s_val)
                    me.append(e_val)
            merged_s = np.array(ms)
            merged_e = np.array(me)
            ts_vals = pd.to_datetime(df_s[time_col]).values
            pos = np.searchsorted(merged_s, ts_vals, side='right') - 1
            in_curt = (pos >= 0) & (ts_vals < merged_e[np.clip(pos, 0, len(merged_e) - 1)])
        except (TypeError, ValueError, IndexError, KeyError) as e:
            # Kısıntı aralıkları çözümlenemezse in_curt False kalır (kısıntı
            # normal üretime yazılır); sessiz geçmek yerine iz bırak.
            logger.warning("Curtailment aralığı birleştirme atlandı (%s aralık): %s", len(intervals), e)

    # Otomatik PPC kısıntı tespiti (etiketsiz filo cap'i): Excel in_curt'u
    # değiştirmeksizin yalnızca ek kapsama alanı oluşturur.
    inferred_curt = np.zeros(len(df_s), dtype=bool)
    if inferred_curt_intervals is None:
        try:
            from calculators.unlabeled_curtailment import (
                detect_unlabeled_fleet_curtailment_intervals as _detect_ppc,
                intervals_to_bool_mask as _ppc_mask,
            )
            _lim_for_det = limit_col or ext_limit_col
            _rated_map_det, _plant_mw_det = _resolve_ppc_rated_map(turbine_meta)
            _auto_ivs = _detect_ppc(
                df_s, time_col, p_col, _lim_for_det,
                derate_state_col, derate_time_col,
                rated_by_turbine=_rated_map_det or None,
                plant_rated_mw=_plant_mw_det,
            )
            if _auto_ivs:
                _ts_all = pd.to_datetime(df_s[time_col]).values
                inferred_curt = _ppc_mask(_ts_all, _auto_ivs)
        except Exception as e:
            logger.debug("Otomatik PPC tespiti atlandı (%s): %s", plant_name, e)
            inferred_curt = np.zeros(len(df_s), dtype=bool)
    else:
        try:
            from calculators.unlabeled_curtailment import intervals_to_bool_mask as _ppc_mask2

            _ts_all2 = pd.to_datetime(df_s[time_col]).values
            inferred_curt = _ppc_mask2(_ts_all2, inferred_curt_intervals)
        except Exception as e:
            logger.debug("Otomatik PPC maskesi uygulanamadı (%s): %s", plant_name, e)
            inferred_curt = np.zeros(len(df_s), dtype=bool)
    inferred_curt = np.asarray(inferred_curt, dtype=bool)
    if len(inferred_curt) != len(df_s):
        inferred_curt = np.zeros(len(df_s), dtype=bool)
    in_curt_eff = in_curt | inferred_curt

    # 1. Base arrays and conditions
    is_down_or_micro = (run_sec < 595.0) | (~run_mask)
    
    # 2. YAT / Curtailment (Derate)
    ext_curtail = (~is_down_or_micro) & (p_lim < (oem_poss - 20.0)) & (p_lim > 50.0)
    int_derate = (~is_down_or_micro) & (d_time > 10.0) & (~np.isin(d_state, [0.0, 18.0]))
    yat_no_tag_curtail = ((~is_down_or_micro) & in_curt) if (not has_any_limit_b and not derate_state_col) else np.zeros(len(df_s), dtype=bool)
    is_curtailed = ext_curtail | int_derate | yat_no_tag_curtail
    
    # 3. Pure Normal
    is_pure_normal = (~is_down_or_micro) & (~is_curtailed)
    df_s['Is_Pure_Normal'] = is_pure_normal

    # --- YENİ MİMARİ: TEK KAYNAK SCADA (Mutually Exclusive Buckets) ---
    # Kayıplar tüm satırlar için (p_act <= 0 dahil) SCADA'dan hesaplanır:
    tot_loss_kw = np.maximum(0.0, df_s['Theo_kW'].values - p_act_capped)
    tot_loss_kw_iec = np.maximum(0.0, df_s['Theo_kW_IEC'].values - p_act_capped)
    
    curtail_kw = np.minimum(tot_loss_kw, np.maximum(0.0, df_s['Theo_kW'].values - p_lim))
    curtail_kw_iec = np.minimum(tot_loss_kw_iec, np.maximum(0.0, df_s['Theo_kW_IEC'].values - p_lim))

    # Event Log Coverage (etiketleme + Vestas harici kısmi duruş ayrımı)
    if df_event is not None and not df_event.empty and 'Turbine' in df_event.columns:
        event_covered, event_is_grid = _compute_event_coverage_masks(
            pd.to_datetime(df_s[time_col]).values,
            df_s['Turbine'].values,
            df_event,
        )
    else:
        event_covered = np.zeros(len(df_s), dtype=bool)
        event_is_grid = np.zeros(len(df_s), dtype=bool)

    # BUCKET ATAMALARI (Tüm markalarda standart kayıp ayrıştırması)
    # Run Hours / Alarm Hours yalnızca Availability ve Is_Pure_Normal (güç eğrisi temizliği)
    # için kullanılır; kayıp kovalarında tüm üreticiler (Vestas, GE, Gamesa vb.) aynı
    # duruş kuralıyla ((~run_mask) | event_covered) hesaplanır, b_micro=0 tutulur.
    def _is_vestas_turbine(t):
        if not isinstance(turbine_meta, dict) or not turbine_meta:
            return True
        entry = resolve_turbine_meta(turbine_meta, t)
        if not isinstance(entry, dict):
            return False
        oem_val = str(entry.get('oem') or entry.get('manufacturer') or '').strip().lower()
        return oem_val == 'vestas'

    vestas_turbs = [t for t in pd.unique(df_s['Turbine'].values) if _is_vestas_turbine(t)]
    allow_micro = (
        df_s['Turbine'].isin(vestas_turbs).to_numpy(dtype=bool)
        if vestas_turbs
        else np.zeros(len(df_s), dtype=bool)
    )
    # Vestas harici türbinlerde Event Log ile >=60 sn kesişen dilimler kısmi duruş olsa bile
    # Is_Pure_Normal=False yapılır.
    non_vestas_ev = (~allow_micro) & event_covered
    if non_vestas_ev.any():
        is_down_or_micro = is_down_or_micro | non_vestas_ev
        is_curtailed = is_curtailed & (~non_vestas_ev)
        is_pure_normal = (~is_down_or_micro) & (~is_curtailed)
        df_s['Is_Pure_Normal'] = is_pure_normal

    is_down_loss = (~run_mask) | event_covered
    ext_curtail_loss = (~is_down_loss) & (p_lim < (oem_poss - 20.0)) & (p_lim > 50.0)
    int_derate_loss = (~is_down_loss) & (d_time > 10.0) & (~np.isin(d_state, [0.0, 18.0]))
    yat_no_tag_loss = ((~is_down_loss) & in_curt) if (not has_any_limit_b and not derate_state_col) else np.zeros(len(df_s), dtype=bool)
    is_curt_loss = ext_curtail_loss | int_derate_loss | yat_no_tag_loss
    is_pure_loss = (~is_down_loss) & (~is_curt_loss)

    # Eksik Aktif Güç / Gap_Filled telemetri koruması:
    # Aktif gücü ham NaN olan veya Gap_Filled=True ile sentetik oluşturulmuş, ancak
    # Event Log / YAT kapsamında da bulunmayan dilimler "türbin performans kaybı"
    # sayılmaz; teorik güç ve tüm kayıp kovaları sıfırlanarak enerji bilançosu
    # (Possible Power = Üretim + Kayıp - Overperf) sahte kayıplardan korunur.
    # Etkin kısıntı maskesi (resmi YAT + otomatik PPC) kullanılır: otomatik PPC ile
    # açıklanan dilim telemetri kopuğu sayılmaz, kısıntı kovasında kalır.
    missing_power_mask = (p_is_nan | gap_filled_arr) & (~event_covered) & (~event_is_grid) & (~in_curt_eff)
    if missing_power_mask.any():
        df_s.loc[missing_power_mask, 'Theo_kW'] = 0.0
        df_s.loc[missing_power_mask, 'Theo_kW_IEC'] = 0.0
        df_s.loc[missing_power_mask, 'Is_Pure_Normal'] = False
        tot_loss_kw = np.where(missing_power_mask, 0.0, tot_loss_kw)
        tot_loss_kw_iec = np.where(missing_power_mask, 0.0, tot_loss_kw_iec)
        curtail_kw = np.where(missing_power_mask, 0.0, curtail_kw)
        curtail_kw_iec = np.where(missing_power_mask, 0.0, curtail_kw_iec)
    df_s['Missing_Power_Flag'] = missing_power_mask.astype(np.int32)

    # IEC kısıt bayrakları Theo_kW_IEC üzerinden değerlendirilir: sıcak/yüksek
    # rakımda Standart kısıt gösterip IEC göstermeyen dilim YAT/Derate'e yazılmaz.
    oem_iec = df_s['Theo_kW_IEC'].values
    _iec_cap = (p_lim < (oem_iec - 20.0)) & (p_lim > 50.0)
    _iec_ext_act = (~is_down_loss) & (~missing_power_mask) & (p_ext_lim < (oem_iec - 20.0)) & (p_ext_lim > 50.0)
    _iec_int_act = (~is_down_loss) & (~missing_power_mask) & (p_int_lim < (oem_iec - 20.0)) & (p_int_lim > 50.0)
    _der_state = (~is_down_loss) & (d_time > 10.0) & (~np.isin(d_state, [0.0, 18.0]))

    # Öncelik kuralı: Türbinin kendi arızası / bakımı / majör duruşu (event_covered & ~event_is_grid)
    # varsa, santralde aynı anda YAT olsa bile o türbin zaten üretemeyeceği için kayıp
    # Arıza (b_down) kovasına yazılır; yalnızca YAT/RCS kaynaklı veya arızasız YAT duruşları
    # YAT (b_curt_down) kovasına girer.
    b_down = is_down_loss & event_covered & (~event_is_grid)
    b_curt_down = is_down_loss & (~b_down) & (event_is_grid | in_curt)
    b_micro = np.zeros(len(df_s), dtype=bool)
    b_under = (is_pure_loss | (is_down_loss & (~b_curt_down) & (~b_down))) & (~missing_power_mask)

    # Kayıpları kolonlara yaz (Kusursuz Matematiksel Kapanma)
    df_s['Event_Down_Loss_kW'] = np.where(b_down, tot_loss_kw, 0.0)
    df_s['Event_Down_Loss_kW_IEC'] = np.where(b_down, tot_loss_kw_iec, 0.0)
    
    df_s['Micro_Down_Loss_kW'] = np.where(b_micro, tot_loss_kw, 0.0)
    df_s['Micro_Down_Loss_kW_IEC'] = np.where(b_micro, tot_loss_kw_iec, 0.0)
    
    df_s['Event_Curtail_Loss_kW'] = np.where(b_curt_down, tot_loss_kw, 0.0)
    df_s['Event_Curtail_Loss_kW_IEC'] = np.where(b_curt_down, tot_loss_kw_iec, 0.0)

    if has_split_limits:
        # GE ayrışık güç limitleri:
        # - External Power Limit -> dış kaynaklı YAT / Curtailment (Curtail_Derate_Loss)
        # - Internal Power Limit -> türbinin kendi kısması (Derate_Loss)
        # İkisi aynı anda aktifse dahili limit üst tavanı Derate_Loss'a, dış limitin
        # bunun altına kestiği ek kısım Curtail_Derate_Loss'a yazılır (çift sayım yok).
        _ext_act = (~is_down_loss) & (~missing_power_mask) & (p_ext_lim < (oem_poss - 20.0)) & (p_ext_lim > 50.0)
        _int_act = (~is_down_loss) & (~missing_power_mask) & (p_int_lim < (oem_poss - 20.0)) & (p_int_lim > 50.0)
        _either_lim = _ext_act | _int_act

        _int_loss = np.where(_int_act, np.minimum(curtail_kw, np.maximum(0.0, df_s['Theo_kW'].values - p_int_lim)), 0.0)
        _int_loss_iec = np.where(_iec_int_act, np.minimum(curtail_kw_iec, np.maximum(0.0, df_s['Theo_kW_IEC'].values - p_int_lim)), 0.0)

        _ext_loss = np.where(_ext_act, np.maximum(0.0, curtail_kw - _int_loss), 0.0)
        _ext_loss_iec = np.where(_iec_ext_act, np.maximum(0.0, curtail_kw_iec - _int_loss_iec), 0.0)

        # Ayrışık kolonlardan biri NaN olup sadece generic limit / int_derate_loss / in_curt tetiklendiyse koru
        _fallback_curt = is_curt_loss & (~_either_lim) & (~missing_power_mask)
        _fb_curt_der = _fallback_curt & in_curt_eff
        _fb_der = _fallback_curt & (~in_curt_eff)
        # Ayrışık yolda da kısıntı/derate kovası maskesi tanımlıdır: dış limit veya
        # YAT/PPC yedek kısıntısı (Inferred_Curtail şeffaflık hesabı bunu kullanır).
        b_curt_der = _ext_act | _fb_curt_der

        curt_der_loss = _ext_loss + np.where(_fb_curt_der, np.where(curtail_kw > 0, curtail_kw, tot_loss_kw), 0.0)
        # Mükerrer sayım koruması: parça + yedek toplamı dilim kaybını aşamaz.
        _cap_iec = _ext_loss_iec + _int_loss_iec
        curt_der_loss_iec = _ext_loss_iec + np.where(_fb_curt_der, np.maximum(0.0, tot_loss_kw_iec - _cap_iec), 0.0)

        der_loss = _int_loss + np.where(_fb_der, np.where(curtail_kw > 0, curtail_kw, tot_loss_kw), 0.0)
        der_loss_iec = _int_loss_iec + np.where(_fb_der & (_der_state | _iec_cap), np.maximum(0.0, tot_loss_kw_iec - _cap_iec), 0.0)

        _active_lim_mask = (_either_lim | _fallback_curt)
        # IEC kapısı bağımsızlaştığı için IEC'de kayıp yazılan dilimler ayrıca
        # IEC maskesine girer; aksi halde hem b_under (tam tot) hem derate/derate
        # kovası dolar (çift sayım) ya da kalan havada kalır (denklem açığı).
        _active_iec_mask = (_active_lim_mask | (curt_der_loss_iec > 0) | (der_loss_iec > 0))
        b_under_iec = b_under & (~_active_iec_mask)
        der_under_loss = np.where(_active_lim_mask, np.maximum(0.0, tot_loss_kw - curt_der_loss - der_loss), 0.0)
        der_under_loss_iec = np.where(_active_iec_mask, np.maximum(0.0, tot_loss_kw_iec - curt_der_loss_iec - der_loss_iec), 0.0)
        # Mükerrer sayım koruması: ayrışık kısıntı/derate kovasına giren dilim asla
        # saf performans (b_under) kovasına ikinci kez yazılamaz (kesin matematiksel ayrım).
        b_under = b_under & (~_active_lim_mask)
    else:
        b_curt_der = is_curt_loss & in_curt_eff & (~missing_power_mask)
        b_der = is_curt_loss & (~in_curt_eff) & (~missing_power_mask)

        curt_der_loss = np.where(b_curt_der, np.where(curtail_kw > 0, curtail_kw, tot_loss_kw), 0.0)
        curt_der_loss_iec = np.where(b_curt_der, np.where(in_curt, tot_loss_kw_iec, np.where(_iec_cap, curtail_kw_iec, 0.0)), 0.0)

        der_loss = np.where(b_der, np.where(curtail_kw > 0, curtail_kw, tot_loss_kw), 0.0)
        der_loss_iec = np.where(b_der, np.where(_der_state | _iec_cap, np.maximum(curtail_kw_iec, np.where(_der_state, tot_loss_kw_iec, 0.0)), 0.0), 0.0)

        # Kısıntı esnasında hedefe ulaşamama kaynaklı kalan performans kaybı:
        der_under_loss = np.where(b_curt_der, tot_loss_kw - curt_der_loss, np.where(b_der, tot_loss_kw - der_loss, 0.0))
        der_under_loss_iec = np.where(b_curt_der, tot_loss_kw_iec - curt_der_loss_iec, np.where(b_der, tot_loss_kw_iec - der_loss_iec, 0.0))
        # Ayrışıksız yolda IEC bağımsız kayıp yazılamaz; ortak maske yeterlidir.
        b_under_iec = b_under
    
    df_s['Curtail_Derate_Loss_kW'] = curt_der_loss
    df_s['Curtail_Derate_Loss_kW_IEC'] = curt_der_loss_iec
    
    df_s['Derate_Loss_kW'] = der_loss
    df_s['Derate_Loss_kW_IEC'] = der_loss_iec
    
    df_s['Pure_Underperf_kW'] = np.where(b_under, tot_loss_kw, 0.0) + der_under_loss
    df_s['Pure_Underperf_kW_IEC'] = np.where(b_under_iec, tot_loss_kw_iec, 0.0) + der_under_loss_iec

    # Şeffaflık: SADECE Excel'de kaydı olmayan, otomatik PPC tespitinden gelen
    # kısıntının kW karşılığı (b_curt_der her iki limit dalında da tanımlıdır).
    # Excel-YAT dilimleri dahil değildir.
    _bcd_m = np.asarray(b_curt_der, dtype=bool) & inferred_curt & (~np.asarray(in_curt, dtype=bool))
    df_s['Inferred_Curtail_Loss_kW'] = np.where(_bcd_m, curt_der_loss, 0.0)
    df_s['Inferred_Curtail_Loss_kW_IEC'] = np.where(_bcd_m, curt_der_loss_iec, 0.0)
    
    df_s['Loss_kW'] = df_s['Pure_Underperf_kW']
    df_s['Loss_kW_IEC'] = df_s['Pure_Underperf_kW_IEC']
    
    # Brüt bazlı Aşırı Üretim ve İç Tüketim tanımları
    p_clip = p_act_capped
    df_s['Overperf_kW'] = np.maximum(0.0, p_clip - df_s['Theo_kW'].values)
    df_s['Overperf_kW_IEC'] = np.maximum(0.0, p_clip - df_s['Theo_kW_IEC'].values)
    df_s['Internal_Cons_kW'] = np.maximum(0.0, -p_act)
    
    df_s['Theo_Run_kW'] = np.where(run_mask & b_under, df_s['Theo_kW'].values, 0.0)
    df_s['Theo_Run_kW_IEC'] = np.where(run_mask & b_under, df_s['Theo_kW_IEC'].values, 0.0)
    
    df_s['OEM_Poss_kW'] = 0.0

    # Güç ve rüzgar sütunlarını groupby öncesi güvenli sayısal tipe çevir (string*float TypeError koruması)
    if p_col and p_col in df_s.columns:
        df_s[p_col] = pd.to_numeric(df_s[p_col], errors='coerce').astype('float64')
        df_s['_Scada_Zero_Flag'] = ((~df_s[p_col].isna()) & (df_s[p_col] <= 0.0)).astype(np.int64)
    else:
        p_col = '_Zero_Power_Fallback'
        df_s[p_col] = 0.0
        df_s['_Scada_Zero_Flag'] = np.int64(1)
    if w_col and w_col in df_s.columns:
        df_s[w_col] = pd.to_numeric(df_s[w_col], errors='coerce').astype('float64')

    _KW_TO_MWH_10MIN = (10.0 / 60.0) / 1000.0
    _mwh_sum_targets = [
        ('Prod_MWh', p_col),
        ('Prod_Clip_MWh', '_P_CapClip_kW'),
        ('Internal_Cons_MWh', 'Internal_Cons_kW'),
        ('Theo_MWh', 'Theo_kW'),
        ('Theo_MWh_IEC', 'Theo_kW_IEC'),
        ('Underperf_MWh', 'Pure_Underperf_kW'),
        ('Underperf_MWh_IEC', 'Pure_Underperf_kW_IEC'),
        ('Curtail_Derate_Loss_MWh', 'Curtail_Derate_Loss_kW'),
        ('Curtail_Derate_Loss_MWh_IEC', 'Curtail_Derate_Loss_kW_IEC'),
        ('Inferred_Curtail_MWh_Standart', 'Inferred_Curtail_Loss_kW'),
        ('Inferred_Curtail_MWh_IEC', 'Inferred_Curtail_Loss_kW_IEC'),
        ('Event_Curtail_Loss_MWh', 'Event_Curtail_Loss_kW'),
        ('Event_Curtail_Loss_MWh_IEC', 'Event_Curtail_Loss_kW_IEC'),
        ('Derate_Loss_MWh', 'Derate_Loss_kW'),
        ('Derate_Loss_MWh_IEC', 'Derate_Loss_kW_IEC'),
        ('Micro_Down_Loss_MWh', 'Micro_Down_Loss_kW'),
        ('Micro_Down_Loss_MWh_IEC', 'Micro_Down_Loss_kW_IEC'),
        ('Event_Down_Loss_MWh', 'Event_Down_Loss_kW'),
        ('Event_Down_Loss_MWh_IEC', 'Event_Down_Loss_kW_IEC'),
        ('Overperf_MWh', 'Overperf_kW'),
        ('Overperf_MWh_IEC', 'Overperf_kW_IEC'),
        ('Underperf_Exp_MWh', 'Theo_Run_kW'),
        ('Underperf_Exp_MWh_IEC', 'Theo_Run_kW_IEC'),
        ('OEM_Poss_MWh', 'OEM_Poss_kW'),
    ]

    agg_dict = {
        'Prod_MWh': (p_col, 'sum'),
        'Prod_Clip_MWh': ('_P_CapClip_kW', 'sum'),
        'Internal_Cons_MWh': ('Internal_Cons_kW', 'sum'),
        'Scada_Count': (p_col, 'count'),
        'Scada_Zero_Count': ('_Scada_Zero_Flag', 'sum'),
        'Missing_Power_Count': ('Missing_Power_Flag', 'sum'),
        'Theo_MWh': ('Theo_kW', 'sum'),
        'Theo_MWh_IEC': ('Theo_kW_IEC', 'sum'),
        'Underperf_MWh': ('Pure_Underperf_kW', 'sum'),
        'Underperf_MWh_IEC': ('Pure_Underperf_kW_IEC', 'sum'),
        'Curtail_Derate_Loss_MWh': ('Curtail_Derate_Loss_kW', 'sum'),
        'Curtail_Derate_Loss_MWh_IEC': ('Curtail_Derate_Loss_kW_IEC', 'sum'),
        'Inferred_Curtail_MWh_Standart': ('Inferred_Curtail_Loss_kW', 'sum'),
        'Inferred_Curtail_MWh_IEC': ('Inferred_Curtail_Loss_kW_IEC', 'sum'),
        'Event_Curtail_Loss_MWh': ('Event_Curtail_Loss_kW', 'sum'),
        'Event_Curtail_Loss_MWh_IEC': ('Event_Curtail_Loss_kW_IEC', 'sum'),
        'Derate_Loss_MWh': ('Derate_Loss_kW', 'sum'),
        'Derate_Loss_MWh_IEC': ('Derate_Loss_kW_IEC', 'sum'),
        'Micro_Down_Loss_MWh': ('Micro_Down_Loss_kW', 'sum'),
        'Micro_Down_Loss_MWh_IEC': ('Micro_Down_Loss_kW_IEC', 'sum'),
        'Event_Down_Loss_MWh': ('Event_Down_Loss_kW', 'sum'),
        'Event_Down_Loss_MWh_IEC': ('Event_Down_Loss_kW_IEC', 'sum'),
        'Overperf_MWh': ('Overperf_kW', 'sum'),
        'Overperf_MWh_IEC': ('Overperf_kW_IEC', 'sum'),
        'Underperf_Exp_MWh': ('Theo_Run_kW', 'sum'),
        'Underperf_Exp_MWh_IEC': ('Theo_Run_kW_IEC', 'sum'),
        'OEM_Poss_MWh': ('OEM_Poss_kW', 'sum'),
        'Run_Hours': ('Run_Hours', 'sum'),
        'Alarm_Hours': ('Alarm_Hours', 'sum')
    }
    if w_col and w_col in df_s.columns:
        agg_dict['Wind_Mean'] = (w_col, 'mean')

    daily_full = df_s.groupby(['Date', 'Turbine']).agg(**agg_dict).reset_index()
    for _mwh_col, _ in _mwh_sum_targets:
        daily_full[_mwh_col] = daily_full[_mwh_col].astype('float64') * _KW_TO_MWH_10MIN
    if 'Wind_Mean' not in daily_full.columns:
        daily_full['Wind_Mean'] = 0.0
    if run_hours_col and isinstance(turbine_meta, dict) and turbine_meta:
        daily_full['Has_Run_Counter'] = [bool(_is_vestas_turbine(t)) for t in daily_full['Turbine'].values]
    else:
        daily_full['Has_Run_Counter'] = bool(run_hours_col)

    # Tam gün×türbin ızgarası: SCADA satırı hiç gelmemiş günlerde (tam gün iletişim
    # kesintisi) satır oluşmazdı; o günün olay saatleri havada kalırdı. Izgara
    # tamamlanır (üretim/kayıp 0, rüzgar ortalaması NaN ki günlük ortalamayı bozmasın).
    _all_dates = sorted(daily_full['Date'].dropna().unique().tolist())
    _all_turbs = sorted(df_s['Turbine'].dropna().unique().tolist())
    # Izgara tamamlama turbin-aralik sinirlidir (_complete_day_turbine_grid):
    # verisi olmayan doneme sahte sifir uretim yazilmaz.
    if _all_dates and _all_turbs:
        daily_full = _complete_day_turbine_grid(daily_full)

    def _split_event_hours_by_day(ev_df, tf_c, tt_c):
        from collections import defaultdict
        split_map = {}
        if ev_df is None or ev_df.empty:
            return split_map
        # Aynı (gün, türbin) üzerindeki örtüşen aralıklar birleştirilir;
        # örtüşme iki kez sayılmaz (Down_Hours > 24 sa/gün olamaz).
        per_key = defaultdict(list)
        for turb, s, e in zip(ev_df['Turbine'], ev_df[tf_c], ev_df[tt_c]):
            if pd.isna(turb) or pd.isna(s) or pd.isna(e):
                continue
            s, e = pd.Timestamp(s), pd.Timestamp(e)
            if e <= s:
                continue
            day = s.normalize()
            while day < e:
                nxt = day + pd.Timedelta(days=1)
                a, b = max(day, s), min(nxt, e)
                if b > a:
                    per_key[(day.date(), turb)].append((a, b))
                day = nxt
        for key, ivs in per_key.items():
            ivs.sort()
            tot = 0.0
            cs, ce = ivs[0]
            for a, b in ivs[1:]:
                if a <= ce:
                    ce = max(ce, b)
                else:
                    tot += (ce - cs).total_seconds() / 3600.0
                    cs, ce = a, b
            tot += (ce - cs).total_seconds() / 3600.0
            split_map[key] = round(tot, 3)
        return split_map

    if df_event is not None and not df_event.empty and 'Turbine' in df_event.columns:
        ev_tmp = df_event.copy()
        tf = next((c for c in ev_tmp.columns if 'time from' in c.lower() or 'start' in c.lower()), 'Time from')
        tt = next((c for c in ev_tmp.columns if 'time to' in c.lower() or c.lower().strip() == 'end' or 'end' in c.lower()), tf)
        if tf in ev_tmp.columns and tt in ev_tmp.columns:
            ev_tmp[tf] = pd.to_datetime(ev_tmp[tf], errors='coerce')
            ev_tmp[tt] = pd.to_datetime(ev_tmp[tt], errors='coerce')
            ev_tmp = ev_tmp.dropna(subset=[tf, tt])
            ev_tmp = ev_tmp[ev_tmp[tt] > ev_tmp[tf]]
            # Yalnızca gerçek YAT / RCS / TEİAŞ talimatları External_Grid_Hours'a ayrılır;
            # Utility altındaki gerçek şebeke gerilim/frekans/arıza olayları Toplam Duruş (Down_Hours) içinde kalır.
            if 'Category' in ev_tmp.columns:
                from domain.enums import is_yat_dispatch_event_mask
                is_ext_grid = is_yat_dispatch_event_mask(ev_tmp)
                ev_fault = ev_tmp[~is_ext_grid]
                ev_grid = ev_tmp[is_ext_grid]
            else:
                ev_fault = ev_tmp
                ev_grid = ev_tmp.iloc[0:0]
            # Olay süresi günlere bölünerek dağıtılır: aya/güne sarkan olayın her takvim
            # gününe düşen payı o güne yazılır (kırpma değil, gerçek çakışma süresi).
            fault_map = _split_event_hours_by_day(ev_fault, tf, tt)
            grid_map = _split_event_hours_by_day(ev_grid, tf, tt)
            daily_full['Down_Hours'] = [
                round(float(fault_map.get((d, t), 0.0)), 3) for d, t in zip(daily_full['Date'], daily_full['Turbine'])
            ]
            daily_full['External_Grid_Hours'] = [
                round(float(grid_map.get((d, t), 0.0)), 3) for d, t in zip(daily_full['Date'], daily_full['Turbine'])
            ]
        else:
            daily_full['Down_Hours'] = daily_full['Scada_Zero_Count'] * (10.0 / 60.0)
            daily_full['External_Grid_Hours'] = 0.0
    else:
        daily_full['Down_Hours'] = daily_full['Scada_Zero_Count'] * (10.0 / 60.0)
        daily_full['External_Grid_Hours'] = 0.0

    # Alias'ları eski düzene uydurma (Geriye dönük uyumluluk)
    daily_full['Down_Loss_MWh'] = daily_full['Event_Down_Loss_MWh'] + daily_full['Micro_Down_Loss_MWh']
    daily_full['Down_Loss_MWh_IEC'] = daily_full['Event_Down_Loss_MWh_IEC'] + daily_full['Micro_Down_Loss_MWh_IEC']
    daily_full['Down_Loss_MWh_Standart'] = daily_full['Down_Loss_MWh']
    
    daily_full['Curtail_Event_Loss_MWh'] = daily_full['Event_Curtail_Loss_MWh']
    daily_full['Curtail_Event_Loss_MWh_IEC'] = daily_full['Event_Curtail_Loss_MWh_IEC']
    
    daily_full['Curtail_Micro_Down_MWh'] = 0.0  # Artık hepsi Event_Curtail içinde
    daily_full['Curtail_Micro_Down_MWh_IEC'] = 0.0
    
    daily_full['Curtail_Down_Loss_MWh'] = daily_full['Event_Curtail_Loss_MWh']
    daily_full['Curtail_Down_Loss_MWh_IEC'] = daily_full['Event_Curtail_Loss_MWh_IEC']
    
    daily_full['Curtail_Loss_MWh'] = daily_full['Curtail_Down_Loss_MWh'] + daily_full['Curtail_Derate_Loss_MWh']
    daily_full['Curtail_Loss_MWh_IEC'] = daily_full['Curtail_Down_Loss_MWh_IEC'] + daily_full['Curtail_Derate_Loss_MWh_IEC']

    # Fault_Count hesaplama (Sadece Event Log varsa)
    fault_counts = []
    if df_event is not None and not df_event.empty and 'Turbine' in df_event.columns:
        ev_copy = df_event.copy()
        tf_col = next((c for c in ev_copy.columns if 'time from' in c.lower() or 'start' in c.lower()), 'Time from')
        ev_copy[tf_col] = pd.to_datetime(ev_copy[tf_col], errors='coerce')
        ev_copy = ev_copy.dropna(subset=[tf_col])
        if 'Category' in ev_copy.columns:
            from domain.enums import is_yat_dispatch_event_mask
            ev_copy = ev_copy[~is_yat_dispatch_event_mask(ev_copy)]
        ev_copy['Date'] = ev_copy[tf_col].dt.date
        fault_counts = ev_copy.groupby(['Date', 'Turbine']).size().reset_index(name='Fault_Count')
        daily_full = pd.merge(daily_full, fault_counts, on=['Date', 'Turbine'], how='left')
    
    daily_full['Fault_Count'] = daily_full.get('Fault_Count', pd.Series(0)).fillna(0).astype(int)
    daily_full['Lost_MWh'] = 0.0

    num_cols = ['Prod_MWh', 'Prod_Clip_MWh', 'Scada_Count', 'Scada_Zero_Count', 'Missing_Power_Count',
                'Theo_MWh', 'Theo_MWh_IEC', 'Underperf_MWh', 'Underperf_MWh_IEC',
                'Curtail_Loss_MWh', 'Curtail_Loss_MWh_IEC', 'Curtail_Down_Loss_MWh', 'Curtail_Down_Loss_MWh_IEC',
                'Curtail_Derate_Loss_MWh', 'Curtail_Derate_Loss_MWh_IEC',
                'Inferred_Curtail_MWh_Standart', 'Inferred_Curtail_MWh_IEC',
                'Derate_Loss_MWh', 'Derate_Loss_MWh_IEC', 'Micro_Down_Loss_MWh', 'Micro_Down_Loss_MWh_IEC',
                'Event_Down_Loss_MWh', 'Event_Down_Loss_MWh_IEC',
                'Underperf_Exp_MWh', 'Underperf_Exp_MWh_IEC', 'OEM_Poss_MWh',
                'Down_Hours', 'External_Grid_Hours', 'Down_Loss_MWh', 'Lost_MWh', 'Internal_Cons_MWh', 'Run_Hours', 'Alarm_Hours']
    for nc in num_cols:
        if nc in daily_full.columns:
            daily_full[nc] = daily_full[nc].fillna(0.0)

    return daily_full


def _ppc_provenance_deps():
    """Provenance deps_hash'e giren hesap-kodu nesneleri (tembel import, dongusuz)."""
    deps = [
        resolve_wind_speed_col,
        _resolve_power_limit_cols,
        compute_pure_normal_mask,
        _compute_event_coverage_masks,
        _complete_day_turbine_grid,
    ]
    try:
        from calculators.unlabeled_curtailment import (
            detect_unlabeled_fleet_curtailment_intervals as _dep_ppc,
        )
        deps.append(_dep_ppc)
    except Exception:
        pass
    try:
        from loaders.metadata_loader import is_active_curtailment_row_mask as _dep_msk
        deps.append(_dep_msk)
    except Exception:
        pass
    try:
        from domain.enums import is_yat_dispatch_event_mask as _dep_yat
        deps.append(_dep_yat)
    except Exception:
        pass
    try:
        from loaders.metadata_loader import (
            load_power_curve_master as _dep_pc_load,
            _enrich_mapping_with_aliases as _dep_pc_alias,
        )
        deps.extend([_dep_pc_load, _dep_pc_alias])
    except Exception:
        pass
    return deps


def _source_fingerprint(objects) -> str:
    """Bagimli fonksiyonlarin kaynak kodu parmak izi.

    Ana fonksiyon degismese bile cagirdigi yardimci modul degisirse
    (orn. ruzgar kolonu cozumleyicisi) onbellek bayatlamalidir.
    """
    import hashlib
    import inspect
    h = hashlib.sha1()
    for obj in objects:
        try:
            h.update(inspect.getsource(obj).encode("utf-8"))
        except Exception:
            h.update(str(obj).encode("utf-8"))
    return h.hexdigest()[:12]


_SCHEMA_SIG_CACHE: dict = {}
_STATIC_PROV_HASHES: dict = {}
_PLANT_CURT_SIG_CACHE: dict = {"sig": None, "map": {}}
_PLANT_MAJOR_SIG_CACHE: dict = {"sig": None, "map": {}}


def _stat_sig(path: str):
    try:
        st_res = os.stat(path)
        return (os.path.abspath(path), st_res.st_mtime_ns, st_res.st_size)
    except OSError:
        return (str(path), None, None)


def _norm_plant_sig_key(name) -> str:
    s = str(name or "").strip()
    if not s:
        return ""
    tr = str.maketrans({
        "İ": "i", "I": "i", "ı": "i",
        "Ğ": "g", "ğ": "g",
        "Ü": "u", "ü": "u",
        "Ş": "s", "ş": "s",
        "Ö": "o", "ö": "o",
        "Ç": "c", "ç": "c",
    })
    return s.translate(tr).lower().replace("\u0307", "").strip()


def _plant_curtailment_signature(plant_name: str, curt_path: str) -> str:
    """Ortak `curtailment_intervals.parquet` içinden YALNIZCA ilgili santralin
    satırlarına ait kararlı içerik imzasını döndürür (dosya mtime önbellekli).

    Böylece A santraline yeni talimat eklendiğinde B santralinin günlük özeti
    bayatlamaz; yalnızca A santralinin imzası değişir.
    """
    import hashlib
    if not curt_path or not os.path.exists(curt_path):
        return "empty"
    sig = _stat_sig(curt_path)
    if _PLANT_CURT_SIG_CACHE["sig"] != sig:
        sheet_map: dict = {}
        try:
            import pyarrow.parquet as pq
            avail = set(pq.ParquetFile(curt_path).schema.names)
            want = [
                c for c in (
                    "sheet_name", "start_dt", "end_dt", "talimat_turu",
                    "saatlik_kayip_mwh", "kgup_mwh", "yat_talimati_mwh",
                    "enerji_ticaret_curtailment_mwh",
                )
                if c in avail
            ]
            if "sheet_name" in want:
                df_c = pd.read_parquet(curt_path, columns=want, use_threads=False)
                if not df_c.empty:
                    df_c["_sk"] = df_c["sheet_name"].map(_norm_plant_sig_key)
                    val_cols = [c for c in want if c != "sheet_name"]
                    for sk, grp in df_c.groupby("_sk", sort=False):
                        if not sk:
                            continue
                        g_sort = grp.sort_values(val_cols[:2] if len(val_cols) >= 2 else val_cols, kind="mergesort")
                        h = hashlib.sha1()
                        for row in g_sort[val_cols].itertuples(index=False, name=None):
                            h.update(repr(row).encode("utf-8"))
                        sheet_map[sk] = h.hexdigest()[:12]
        except Exception as exc:
            logger.debug("Santral curtailment imzasi hesaplanamadi: %s", exc)
            return f"err:{sig[1]}"
        _PLANT_CURT_SIG_CACHE["sig"] = sig
        _PLANT_CURT_SIG_CACHE["map"] = sheet_map

    p_norm = _norm_plant_sig_key(plant_name)
    if not p_norm:
        return "empty"
    smap = _PLANT_CURT_SIG_CACHE["map"]
    hits = [smap[sk] for sk in sorted(smap) if sk and (sk in p_norm or p_norm in sk)]
    if not hits:
        return "empty"
    if len(hits) == 1:
        return hits[0]
    return hashlib.sha1("|".join(hits).encode("utf-8")).hexdigest()[:12]


def _plant_major_signature(plant_name: str, db_path: str) -> str:
    """Ortak `major_downtimes.db` (WAL dahil) içinden YALNIZCA ilgili santralin
    kayıtlarına ait kararlı içerik imzasını döndürür (dosya+WAL mtime önbellekli).
    """
    import hashlib
    if not db_path or not os.path.exists(db_path):
        return "empty"
    sig = (_stat_sig(db_path), _stat_sig(db_path + "-wal"))
    if _PLANT_MAJOR_SIG_CACHE["sig"] != sig:
        pmap: dict = {}
        try:
            import sqlite3
            conn = sqlite3.connect(str(db_path), timeout=5.0)
            try:
                cur = conn.execute(
                    "SELECT plant_id, turbine, start_ts, end_ts, is_ongoing, "
                    "event_type, power_limit_kw, manual_lost_kwh, computed_lost_kwh, "
                    "status, updated_at FROM major_downtimes ORDER BY id"
                )
                rows_by_p: dict = {}
                for r in cur.fetchall():
                    pk = _norm_plant_sig_key(r[0])
                    if not pk:
                        continue
                    rows_by_p.setdefault(pk, []).append(r[1:])
                for pk, rlist in rows_by_p.items():
                    h = hashlib.sha1()
                    for row in rlist:
                        h.update(repr(row).encode("utf-8"))
                    pmap[pk] = h.hexdigest()[:12]
            finally:
                conn.close()
        except Exception as exc:
            logger.debug("Santral major imzasi hesaplanamadi: %s", exc)
            return f"err:{sig[0][1]}:{sig[1][1]}"
        _PLANT_MAJOR_SIG_CACHE["sig"] = sig
        _PLANT_MAJOR_SIG_CACHE["map"] = pmap

    p_norm = _norm_plant_sig_key(plant_name)
    if not p_norm:
        return "empty"
    pmap = _PLANT_MAJOR_SIG_CACHE["map"]
    if p_norm in pmap:
        return pmap[p_norm]
    hits = [pmap[pk] for pk in sorted(pmap) if pk and (pk in p_norm or p_norm in pk)]
    if not hits:
        return "empty"
    if len(hits) == 1:
        return hits[0]
    return hashlib.sha1("|".join(hits).encode("utf-8")).hexdigest()[:12]


def scada_schema_signature(scada_path: str) -> str:
    """SCADA kolon listesinin parmak izi (dosya mtime önbellekli).

    wideclean gibi kolon kaldirma/yeniden adlandirma islemleri, veri dosyasinin
    mtime'i disinda HESAP SEMANTIGINI de degistirir; bu imza onu yakalar.
    """
    import hashlib
    if not scada_path:
        return "unknown"
    sig = _stat_sig(scada_path)
    ent = _SCHEMA_SIG_CACHE.get(sig[0])
    if ent is not None and ent[0] == sig:
        return ent[1]
    try:
        import pyarrow.parquet as pq
        names = list(pq.ParquetFile(scada_path).schema.names)
    except Exception:
        return "unknown"
    val = hashlib.sha1("|".join(names).encode("utf-8")).hexdigest()[:12]
    _SCHEMA_SIG_CACHE[sig[0]] = (sig, val)
    return val


# Okuma sirasinda karsilastirilan damgalar. pc_map/curves/meta hash'leri bilincli
# olarak YOK: onlar cagri argumanlarina bagli ve zaten dep_mtime ile korunuyor;
# karsilastirmaya katilirlarsa onbellek her cagrida gereksiz yeniden uretilir.
PROVENANCE_COMPARE_KEYS = ("code_hash", "deps_hash", "schema_hash")
PROVENANCE_SHARED_PLANT_KEYS = ("plant_curt_hash", "plant_major_hash")


def provenance_mismatch(cached_prov, current_prov) -> list:
    """Iki damga arasindaki farklari dondurur. Bos liste = onbellek gecerli."""
    if not cached_prov:
        return ["provenance_yok"]
    reasons = []
    for key in PROVENANCE_COMPARE_KEYS:
        old = cached_prov.get(key)
        new = (current_prov or {}).get(key)
        if old is None or new is None:
            reasons.append(key + "_eksik")
        elif old != new:
            reasons.append(key)
    for key in PROVENANCE_SHARED_PLANT_KEYS:
        old = cached_prov.get(key)
        new = (current_prov or {}).get(key)
        if old is not None and new is not None and old != new:
            reasons.append(key)
    return reasons


def _get_static_code_deps_hashes():
    """Süreç boyunca sabit kalan build_daily_summary + bağımlılık kod hash'lerini 1 kez hesaplar."""
    if "code_hash" not in _STATIC_PROV_HASHES:
        import hashlib
        import inspect
        try:
            code_str = inspect.getsource(build_daily_summary)
        except Exception:
            code_str = "unknown"
        _STATIC_PROV_HASHES["code_hash"] = hashlib.sha1(str(code_str).encode("utf-8")).hexdigest()[:12]
        _STATIC_PROV_HASHES["deps_hash"] = _source_fingerprint(_ppc_provenance_deps())
    return _STATIC_PROV_HASHES["code_hash"], _STATIC_PROV_HASHES["deps_hash"]


def daily_build_provenance(plant_name, mapping=None, curves=None, turbine_meta=None):
    """
    Günlük özetin HANGİ girdilerle kurulduğunun parmak izi: eğri eşleşmesi,
    meta, builder kodu ve santral-bazlı YAT/Majör içerik imzası.
    """
    import hashlib
    import json
    try:
        plant_map = (mapping or {}).get(plant_name, mapping or {})
        map_str = json.dumps(plant_map, sort_keys=True, default=str)
    except Exception:
        map_str = str(len(mapping or {}))
    try:
        curve_sig = []
        for k in sorted((curves or {}).keys()):
            dfc = curves[k]
            curve_sig.append(f"{k}:{dfc.shape}:{float(pd.util.hash_pandas_object(dfc).sum())}")
        curve_str = "|".join(curve_sig)
    except Exception:
        curve_str = str(len(curves or {}))
    try:
        meta_str = json.dumps((turbine_meta or {}).get(plant_name, turbine_meta or {}),
                              sort_keys=True, default=str)
    except Exception:
        meta_str = str(len(turbine_meta or {}))
    h = lambda s: hashlib.sha1(str(s).encode('utf-8')).hexdigest()[:12]
    import datetime as _dt
    _code_hash, _deps_hash = _get_static_code_deps_hashes()
    try:
        from config.data_paths import oku_scada as _dp_scada_prov, oku_ortak as _dp_ortak_prov
        _schema_hash = scada_schema_signature(str(_dp_scada_prov(plant_name)))
        _plant_curt_hash = _plant_curtailment_signature(plant_name, str(_dp_ortak_prov("curtailment_intervals.parquet")))
        _plant_major_hash = _plant_major_signature(plant_name, str(_dp_ortak_prov("major_downtimes.db")))
    except Exception:
        _schema_hash = "unknown"
        _plant_curt_hash = "unknown"
        _plant_major_hash = "unknown"
    return {
        'plant': str(plant_name),
        'built_at': _dt.datetime.now().strftime('%d.%m.%Y %H:%M:%S'),
        'pc_map_hash': h(map_str),
        'curves_hash': h(curve_str),
        'meta_hash': h(meta_str),
        'code_hash': _code_hash,
        # Yardimci modullerin kodu + girdi semasi: sessiz bayatliga karsi koruma.
        # Esik/kural degisikliginde eski onbellekler otomatik bayatlasin diye
        # PPC dedektoru ve KGUP satir filtresi de parmak izine dahildir.
        'deps_hash': _deps_hash,
        'schema_hash': _schema_hash,
        'plant_curt_hash': _plant_curt_hash,
        'plant_major_hash': _plant_major_hash,
    }


def _complete_day_turbine_grid(daily_full):
    """Gun x turbin izgarasini filodaki tum kurulu turbinler x tum gozlenen gunler icin tamamlar.

    Ay basinda/sonunda enerjisiz veya haberlesmesiz kalan kurulu bir turbinin
    SCADA satiri olmasa bile (orn. tam ay durus), o gunler uretim/kayip=0 ve
    ruzgar ortalamasi=NaN olacak sekilde acilir ki event.parquet'teki durus
    saatleri (Down_Hours) sessizce dusmesin.
    """
    if daily_full is None or daily_full.empty:
        return daily_full
    _all_dates = sorted(daily_full['Date'].dropna().unique().tolist())
    _all_turbines = sorted(daily_full['Turbine'].dropna().unique().tolist())
    if not _all_dates or not _all_turbines:
        return daily_full
    _full_idx = pd.MultiIndex.from_product([_all_dates, _all_turbines], names=['Date', 'Turbine'])
    out = daily_full.set_index(['Date', 'Turbine']).reindex(_full_idx).reset_index()
    for _nc in out.columns:
        if _nc in ('Date', 'Turbine', 'Wind_Mean'):
            continue
        out[_nc] = out[_nc].fillna(0.0)
    return out


_DAILY_POISON_MIN_PROD_MWH = 10.0
_DAILY_POISON_MAX_THEO_MWH = 0.01


def _daily_summary_totals_poisoned(prod_mwh, theo_mwh, theo_iec_mwh):
    """Prod > 10 MWh iken Theo_MWh veya Theo_MWh_IEC <= 0.01 MWh ise zehirli/bozuk."""
    try:
        if prod_mwh is None or not np.isfinite(prod_mwh) or float(prod_mwh) <= _DAILY_POISON_MIN_PROD_MWH:
            return False
    except Exception:
        return False
    for val in (theo_mwh, theo_iec_mwh):
        if val is None:
            continue
        try:
            if float(val) <= _DAILY_POISON_MAX_THEO_MWH:
                return True
        except Exception:
            pass
    return False


def _daily_summary_df_is_poisoned(df_daily):
    """Bellekteki günlük özetin zehirli (Theo=0 ama Prod>0) olup olmadığını döner."""
    if df_daily is None or getattr(df_daily, "empty", True):
        return False
    try:
        prod_col = None
        for c in ('Prod_Clip_MWh', 'Prod_MWh'):
            if c in df_daily.columns:
                prod_col = c
                break
        if prod_col is None:
            return False
        prod_total = float(pd.to_numeric(df_daily[prod_col], errors='coerce').fillna(0.0).sum())
        theo_total = (
            float(pd.to_numeric(df_daily['Theo_MWh'], errors='coerce').fillna(0.0).sum())
            if 'Theo_MWh' in df_daily.columns else None
        )
        theo_iec_total = (
            float(pd.to_numeric(df_daily['Theo_MWh_IEC'], errors='coerce').fillna(0.0).sum())
            if 'Theo_MWh_IEC' in df_daily.columns else None
        )
        return _daily_summary_totals_poisoned(prod_total, theo_total, theo_iec_total)
    except Exception:
        return False


def _daily_summary_cache_is_poisoned(cache_path):
    """Diskteki daily_summary.parquet'i yalnızca gerekli sütunlarla okuyup zehir kontrolü yapar."""
    try:
        import pyarrow.parquet as _pq
        names = set(_pq.ParquetFile(cache_path).schema_arrow.names)
        need = [c for c in ('Prod_Clip_MWh', 'Prod_MWh', 'Theo_MWh', 'Theo_MWh_IEC') if c in names]
        if not any(c in need for c in ('Prod_Clip_MWh', 'Prod_MWh')):
            return False
        if not any(c in need for c in ('Theo_MWh', 'Theo_MWh_IEC')):
            return False
        df_chk = pd.read_parquet(cache_path, columns=need, use_threads=False)
        return _daily_summary_df_is_poisoned(df_chk)
    except Exception:
        return False


def _log_poisoned_daily_cache(plant_name):
    logger.warning(
        "Gunluk ozet onbellegi bozuk/zehirlenmis (%s): Prod > %.1f MWh iken "
        "Theo_MWh veya Theo_MWh_IEC <= %.2f MWh; yeniden uretilecek.",
        plant_name, _DAILY_POISON_MIN_PROD_MWH, _DAILY_POISON_MAX_THEO_MWH,
    )


def is_daily_summary_cache_fresh(
    plant_name,
    use_curtailment: bool = False,
    range_key=None,
    _pc_mapping=None,
    _pc_curves=None,
    _turbine_meta=None,
) -> bool:
    """Diskteki daily_summary.parquet dosyasının mtime + provenance açısından taze olup olmadığını döner."""
    from config.data_paths import oku_daily, oku_scada, oku_event, oku_provenance, oku_ortak
    suffix = "_curtailed" if use_curtailment else ""
    if range_key:
        suffix = "%s_rng%s" % (suffix, re.sub(r"[^0-9A-Za-z-]", "", str(range_key)))
    cache_path = str(oku_daily(plant_name, suffix))
    if not os.path.exists(cache_path):
        return False

    dep_paths = [
        str(oku_scada(plant_name)),
        str(oku_event(plant_name)),
        str(oku_ortak("power_curves.parquet")),
        str(oku_ortak("pc_mapping.parquet")),
        str(oku_ortak("turbine_metadata.json")),
    ]
    shared_dep_paths = [
        str(oku_ortak("curtailment_intervals.parquet")),
        str(oku_ortak("major_downtimes.db")),
        str(oku_ortak("major_downtimes.db")) + "-wal",
    ]
    cache_mtime = os.path.getmtime(cache_path)
    dep_mtime = max([os.path.getmtime(p) for p in dep_paths if os.path.exists(p)] or [0])
    if cache_mtime < dep_mtime:
        return False

    prov_path = str(oku_provenance(plant_name, suffix))
    try:
        import json as _json
        _cached_prov = None
        if os.path.exists(prov_path):
            with open(prov_path, 'r', encoding='utf-8') as _pf:
                _cached_prov = _json.load(_pf)
        _current_prov = daily_build_provenance(plant_name, _pc_mapping, _pc_curves, _turbine_meta)
        _reasons = provenance_mismatch(_cached_prov, _current_prov)
        # Eski provenance dosyalarında santral-bazlı YAT/Majör imzası yoksa
        # güvenli geriye uyumluluk için ortak dosya mtime kontrolüne düşülür.
        _has_plant_shared_sigs = bool(
            _cached_prov
            and _cached_prov.get("plant_curt_hash") is not None
            and _cached_prov.get("plant_major_hash") is not None
        )
        if not _has_plant_shared_sigs:
            shared_mtime = max([os.path.getmtime(p) for p in shared_dep_paths if os.path.exists(p)] or [0])
            if cache_mtime < shared_mtime:
                _reasons.append("shared_dep_mtime_legacy")
        if (_cached_prov or {}).get("major_override") == "hata":
            _reasons.append("major_override_hata")
        if _reasons:
            logger.info("Gunluk ozet bayat (%s): %s", plant_name, ", ".join(_reasons))
            return False
    except Exception as _ex_prov:
        logger.debug("Provenance dogrulamasi atlandi (%s): %s", plant_name, _ex_prov)
    if _daily_summary_cache_is_poisoned(cache_path):
        _log_poisoned_daily_cache(plant_name)
        return False
    return True


def _select_daily_summary_scada_cols(arrow_schema):
    """Parquet şemasından yalnızca build_daily_summary için gerekli sütunları seçer.

    Tüm 24-40 sensör sütunu yerine yalnızca ~6-10 sütun okunur (~%70+ RAM tasarrufu).
    Dönüş: (selected_cols, time_col, has_turbine_col)
    """
    import pyarrow as pa

    cols = list(arrow_schema.names)
    if not cols:
        return [], None, False

    time_col = next(
        (f.name for f in arrow_schema if pa.types.is_timestamp(f.type) or pa.types.is_date(f.type)),
        None,
    )
    if not time_col:
        time_col = cols[0]

    _pwr_ex = ['possible', 'reactive', 'reaktif', 'limit', 'derate', 'state', 'time', 'setpoint', 'curtail']
    p_col = next(
        (
            c for c in cols
            if any(k in c.lower() for k in [
                'activepower_kw', 'activepower', 'active power', 'aktif güç',
                'active_power', 'total active power', 'grid production power', 'power avg',
            ])
            and not any(ex in c.lower() for ex in _pwr_ex)
        ),
        None,
    )
    if not p_col:
        p_col = next(
            (c for c in cols if any(k in c.lower() for k in ['power', 'güç']) and not any(ex in c.lower() for ex in _pwr_ex)),
            None,
        )

    w_col = resolve_wind_speed_col(cols)
    temp_col = next(
        (
            c for c in cols
            if any(k in c.lower() for k in ['ambienttemp', 'ambient temp', 'dış ortam', 'sicaklik', 'temperature'])
            and not any(ex in c.lower() for ex in ['phase', 'bearing', 'gear', 'gen'])
        ),
        None,
    )
    lim_cols = [c for c in _resolve_power_limit_cols(cols) if c]
    run_hours_col = resolve_run_counter_col(cols)
    derate_state_col = next(
        (c for c in cols if any(k in c.lower() for k in ['internalderatestate', 'deratestate', 'derate_state'])),
        None,
    )
    derate_time_col = next(
        (c for c in cols if any(k in c.lower() for k in ['internalderatetime', 'deratetime', 'derate_time'])),
        None,
    )
    has_turbine = 'Turbine' in cols
    gap_col = 'Gap_Filled' if 'Gap_Filled' in cols else None

    keep = []
    for c in [time_col, 'Turbine' if has_turbine else None, p_col, w_col, temp_col, gap_col, run_hours_col, derate_state_col, derate_time_col] + lim_cols:
        if c and c in cols and c not in keep:
            keep.append(c)
    return keep, time_col, has_turbine


def _recompute_daily_event_totals(daily_full, df_event):
    """Parçalı üretim sonrası tamamlanan gün×türbin ızgarasında Down_Hours, External_Grid_Hours
    ve Fault_Count değerlerini tam event setiyle birebir günceller."""
    from collections import defaultdict

    if daily_full is None or daily_full.empty:
        return daily_full

    if df_event is not None and not df_event.empty and 'Turbine' in df_event.columns:
        ev_tmp = df_event.copy()
        tf = next((c for c in ev_tmp.columns if 'time from' in c.lower() or 'start' in c.lower()), 'Time from')
        tt = next((c for c in ev_tmp.columns if 'time to' in c.lower() or c.lower().strip() == 'end' or 'end' in c.lower()), tf)
        if tf in ev_tmp.columns and tt in ev_tmp.columns:
            ev_tmp[tf] = pd.to_datetime(ev_tmp[tf], errors='coerce')
            ev_tmp[tt] = pd.to_datetime(ev_tmp[tt], errors='coerce')
            ev_valid = ev_tmp.dropna(subset=[tf, tt])
            ev_valid = ev_valid[ev_valid[tt] > ev_valid[tf]]

            if 'Category' in ev_valid.columns:
                from domain.enums import is_yat_dispatch_event_mask
                is_ext_grid = is_yat_dispatch_event_mask(ev_valid)
                ev_fault = ev_valid[~is_ext_grid]
                ev_grid = ev_valid[is_ext_grid]
            else:
                ev_fault = ev_valid
                ev_grid = ev_valid.iloc[0:0]

            def _split_day_hours(ev_df):
                split_map = {}
                if ev_df is None or ev_df.empty:
                    return split_map
                per_key = defaultdict(list)
                for turb, s, e in zip(ev_df['Turbine'], ev_df[tf], ev_df[tt]):
                    if pd.isna(turb) or pd.isna(s) or pd.isna(e):
                        continue
                    s, e = pd.Timestamp(s), pd.Timestamp(e)
                    if e <= s:
                        continue
                    day = s.normalize()
                    while day < e:
                        nxt = day + pd.Timedelta(days=1)
                        a, b = max(day, s), min(nxt, e)
                        if b > a:
                            per_key[(day.date(), turb)].append((a, b))
                        day = nxt
                for key, ivs in per_key.items():
                    ivs.sort()
                    tot = 0.0
                    cs, ce = ivs[0]
                    for a, b in ivs[1:]:
                        if a <= ce:
                            ce = max(ce, b)
                        else:
                            tot += (ce - cs).total_seconds() / 3600.0
                            cs, ce = a, b
                    tot += (ce - cs).total_seconds() / 3600.0
                    split_map[key] = round(tot, 3)
                return split_map

            fault_map = _split_day_hours(ev_fault)
            grid_map = _split_day_hours(ev_grid)
            daily_full['Down_Hours'] = [
                round(float(fault_map.get((d, t), 0.0)), 3) for d, t in zip(daily_full['Date'], daily_full['Turbine'])
            ]
            daily_full['External_Grid_Hours'] = [
                round(float(grid_map.get((d, t), 0.0)), 3) for d, t in zip(daily_full['Date'], daily_full['Turbine'])
            ]
        else:
            daily_full['Down_Hours'] = daily_full['Scada_Zero_Count'] * (10.0 / 60.0)
            daily_full['External_Grid_Hours'] = 0.0

        ev_fc = df_event.copy()
        tf_col = next((c for c in ev_fc.columns if 'time from' in c.lower() or 'start' in c.lower()), 'Time from')
        ev_fc[tf_col] = pd.to_datetime(ev_fc[tf_col], errors='coerce')
        ev_fc = ev_fc.dropna(subset=[tf_col])
        if 'Category' in ev_fc.columns:
            from domain.enums import is_yat_dispatch_event_mask
            ev_fc = ev_fc[~is_yat_dispatch_event_mask(ev_fc)]
        ev_fc['Date'] = ev_fc[tf_col].dt.date
        fc_map = ev_fc.groupby(['Date', 'Turbine']).size().to_dict()
        daily_full['Fault_Count'] = [
            int(fc_map.get((d, t), 0)) for d, t in zip(daily_full['Date'], daily_full['Turbine'])
        ]
    else:
        daily_full['Down_Hours'] = daily_full['Scada_Zero_Count'] * (10.0 / 60.0)
        daily_full['External_Grid_Hours'] = 0.0
        daily_full['Fault_Count'] = 0

    return daily_full


def _build_daily_summary_from_parquet_low_mem(
    plant_name,
    scada_path,
    df_event=None,
    mapping=None,
    curves=None,
    turbine_meta=None,
    use_curtailment=False,
    chunk_row_threshold=300_000,
):
    """Büyük SCADA Parquet dosyalarını düşük RAM ile (sütun projeksiyonu + türbin/yıl parçalaması)
    günlük özete dönüştürür.

    Tüm santrallerin scada.parquet dosyaları (Turbine, PCTimeStamp) sıralı olduğu için
    türbin bazlı predicate pushdown her satır grubunu yalnızca bir kez okur ve anlık
    RAM zirvesini ~2 GB'tan ~60-150 MB'a indirir (tek parça üretimle birebir aynı sonuç).
    """
    import gc
    import pyarrow as pa
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(scada_path)
    total_rows = pf.metadata.num_rows if pf.metadata is not None else 0
    if total_rows == 0:
        return pd.DataFrame()

    needed_cols, time_col, has_turbine = _select_daily_summary_scada_cols(pf.schema_arrow)
    if not needed_cols:
        return pd.DataFrame()

    # Küçük dosyalar: yalnızca sütun projeksiyonu + tek thread yeterli
    if total_rows <= chunk_row_threshold:
        df_sc = pd.read_parquet(scada_path, columns=needed_cols, use_threads=False)
        if use_curtailment and not df_sc.empty:
            df_sc = filter_curtailment_scada(df_sc, time_col=time_col, plant_name=plant_name)
        res = build_daily_summary(
            plant_name,
            df_sc,
            df_event=df_event,
            mapping=mapping,
            curves=curves,
            turbine_meta=turbine_meta,
            time_col=time_col,
        )
        del df_sc
        gc.collect()
        return res

    # Kısıntı aralıklarını ve güç eğrisi / meta verisini döngü dışında tek seferde hazırla
    _curt_intervals = load_curtailment_intervals(plant_name) if use_curtailment else None
    if not mapping or not curves:
        try:
            m_all, c_all = load_power_curve_master()
            if not mapping:
                mapping = m_all.get(plant_name, {})
            if not curves:
                curves = c_all
        except Exception:
            mapping = mapping or {}
            curves = curves or {}

    if not turbine_meta:
        try:
            turbine_meta = load_turbine_metadata().get(plant_name, {})
        except Exception:
            turbine_meta = {}
    elif isinstance(turbine_meta, dict) and plant_name in turbine_meta:
        turbine_meta = turbine_meta[plant_name]

    # Otomatik PPC kısıntı tespiti (etiketsiz filo cap'i): yıl/saha başında
    # yalnızca dar sütunlarla tek geçişte hesaplanır, parçalara geçirilir.
    plant_inferred_intervals = []
    try:
        from calculators.unlabeled_curtailment import detect_unlabeled_fleet_curtailment_intervals as _detect_ppc_all

        _pwr_ex = ['possible', 'reactive', 'reaktif', 'limit', 'derate', 'state', 'time', 'setpoint', 'curtail']
        _ppc_p = next((c for c in needed_cols if any(k in c.lower() for k in ['activepower_kw', 'activepower', 'active power', 'aktif güç', 'active_power', 'total active power', 'grid production power', 'power avg']) and not any(ex in c.lower() for ex in _pwr_ex)), None)
        if not _ppc_p:
            _ppc_p = next((c for c in needed_cols if any(k in c.lower() for k in ['power', 'güç']) and not any(ex in c.lower() for ex in _pwr_ex)), None)
        _ppc_lim_all = _resolve_power_limit_cols(needed_cols)
        _ppc_lim = _ppc_lim_all[0] or _ppc_lim_all[1]
        _ppc_ds = next((c for c in needed_cols if any(k in c.lower() for k in ['internalderatestate', 'deratestate', 'derate_state'])), None)
        _ppc_dt = next((c for c in needed_cols if any(k in c.lower() for k in ['internalderatetime', 'deratetime', 'derate_time'])), None)
        _ppc_rated, _ppc_prm = _resolve_ppc_rated_map(turbine_meta)
        _ppc_cols = [c for c in [time_col, 'Turbine' if has_turbine else None, _ppc_p, _ppc_lim, _ppc_ds, _ppc_dt] if c]
        if _ppc_p and time_col:
            _df_narrow = pd.read_parquet(scada_path, columns=_ppc_cols, use_threads=False)
            if _df_narrow is not None and not _df_narrow.empty:
                plant_inferred_intervals = _detect_ppc_all(
                    _df_narrow, time_col, _ppc_p, _ppc_lim, _ppc_ds, _ppc_dt,
                    rated_by_turbine=_ppc_rated or None,
                    plant_rated_mw=_ppc_prm,
                ) or []
            del _df_narrow
    except Exception as e:
        logger.debug("Otomatik PPC tespiti atlandı (%s): %s", plant_name, e)
        plant_inferred_intervals = []

    # Türbin listesini minimum RAM ile (<1 MB) satır grubu bazında topla
    turbines = []
    if has_turbine:
        _tset = set()
        for _rg_i in range(pf.num_row_groups):
            _col_arr = pf.read_row_group(_rg_i, columns=['Turbine']).column(0)
            for _val in _col_arr.unique().to_pylist():
                if _val is not None:
                    _tset.add(_val)
            del _col_arr
        turbines = sorted(_tset, key=lambda x: str(x))

    # Event tablosunu türbine göre ön-indeksle (döngüde tekrar tarama yok)
    ev_by_turb = {}
    has_ev_turb = df_event is not None and not df_event.empty and 'Turbine' in df_event.columns
    if has_ev_turb:
        for _tk, _tg in df_event.groupby('Turbine', sort=False):
            ev_by_turb[_tk] = _tg

    parts = []
    # Yol 1: Çok türbinli büyük dosyalar -> türbin bazlı parçalı üretim
    if has_turbine and len(turbines) > 1:
        for _turb in turbines:
            try:
                _df_chunk = pd.read_parquet(
                    scada_path,
                    columns=needed_cols,
                    filters=[('Turbine', '==', _turb)],
                    use_threads=False,
                )
            except Exception as _ex_f:
                logger.debug("Türbin filtresi okunamadı (%s/%s): %s", plant_name, _turb, _ex_f)
                parts = []
                break

            if _df_chunk.empty:
                del _df_chunk
                continue
            if use_curtailment and _curt_intervals:
                _df_chunk = filter_curtailment_scada(
                    _df_chunk, time_col=time_col, plant_name=plant_name, intervals=_curt_intervals
                )
                if _df_chunk.empty:
                    del _df_chunk
                    continue

            _ev_sub = ev_by_turb.get(_turb) if has_ev_turb else df_event
            _part = build_daily_summary(
                plant_name,
                _df_chunk,
                df_event=_ev_sub,
                mapping=mapping,
                curves=curves,
                turbine_meta=turbine_meta,
                time_col=time_col,
                inferred_curt_intervals=plant_inferred_intervals,
            )
            del _df_chunk
            if _part is not None and not _part.empty:
                parts.append(_part)

    # Yol 2: Tek türbinli büyük dosya veya türbin filtresi başarısızsa -> yıl bazlı parçalı üretim
    if not parts:
        _t_field = pf.schema_arrow.field(time_col) if time_col in pf.schema_arrow.names else None
        _is_ts = _t_field is not None and (pa.types.is_timestamp(_t_field.type) or pa.types.is_date(_t_field.type))
        _used_year_chunks = False
        if _is_ts:
            _min_ts, _max_ts = None, None
            _t_idx = pf.schema_arrow.names.index(time_col)
            for _rg_i in range(pf.num_row_groups):
                _st = pf.metadata.row_group(_rg_i).column(_t_idx).statistics
                if _st is not None and _st.has_min_max:
                    _lo = pd.Timestamp(_st.min)
                    _hi = pd.Timestamp(_st.max)
                    _min_ts = _lo if (_min_ts is None or _lo < _min_ts) else _min_ts
                    _max_ts = _hi if (_max_ts is None or _hi > _max_ts) else _max_ts
            if _min_ts is not None and _max_ts is not None and _max_ts.year > _min_ts.year:
                _tz = getattr(_t_field.type, 'tz', None)
                _used_year_chunks = True
                for _yr in range(_min_ts.year, _max_ts.year + 1):
                    _y0 = pd.Timestamp(year=_yr, month=1, day=1, tz=_tz)
                    _y1 = pd.Timestamp(year=_yr + 1, month=1, day=1, tz=_tz)
                    try:
                        _df_chunk = pd.read_parquet(
                            scada_path,
                            columns=needed_cols,
                            filters=[(time_col, '>=', _y0), (time_col, '<', _y1)],
                            use_threads=False,
                        )
                    except Exception:
                        _used_year_chunks = False
                        parts = []
                        break
                    if _df_chunk.empty:
                        del _df_chunk
                        continue
                    if use_curtailment and _curt_intervals:
                        _df_chunk = filter_curtailment_scada(
                            _df_chunk, time_col=time_col, plant_name=plant_name, intervals=_curt_intervals
                        )
                        if _df_chunk.empty:
                            del _df_chunk
                            continue
                    _part = build_daily_summary(
                        plant_name,
                        _df_chunk,
                        df_event=df_event,
                        mapping=mapping,
                        curves=curves,
                        turbine_meta=turbine_meta,
                        time_col=time_col,
                        inferred_curt_intervals=plant_inferred_intervals,
                    )
                    del _df_chunk
                    if _part is not None and not _part.empty:
                        parts.append(_part)

        if not _used_year_chunks and not parts:
            df_sc = pd.read_parquet(scada_path, columns=needed_cols, use_threads=False)
            if use_curtailment and _curt_intervals and not df_sc.empty:
                df_sc = filter_curtailment_scada(
                    df_sc, time_col=time_col, plant_name=plant_name, intervals=_curt_intervals
                )
            res = build_daily_summary(
                plant_name,
                df_sc,
                df_event=df_event,
                mapping=mapping,
                curves=curves,
                turbine_meta=turbine_meta,
                time_col=time_col,
                inferred_curt_intervals=plant_inferred_intervals,
            )
            del df_sc
            gc.collect()
            return res

    if not parts:
        return pd.DataFrame()

    df_daily = pd.concat(parts, ignore_index=True)
    del parts
    gc.collect()

    # Parçalar arası gün×türbin ızgarasını tamamla (örn. tüm ay/çeyrek SCADA'sı olmayan türbinler)
    _n_dates = df_daily['Date'].nunique(dropna=True)
    _n_turbs = df_daily['Turbine'].nunique(dropna=True)
    _needs_grid = len(df_daily) < (_n_dates * _n_turbs)
    df_daily = _complete_day_turbine_grid(df_daily)
    if _needs_grid:
        df_daily = _recompute_daily_event_totals(df_daily, df_event)
    if 'Has_Run_Counter' in df_daily.columns:
        df_daily['Has_Run_Counter'] = df_daily['Has_Run_Counter'].fillna(False).astype(bool)

    return df_daily


def get_or_load_daily_summary(plant_name, _df_scada=None, _df_event=None, _pc_mapping=None, _pc_curves=None, _turbine_meta=None, use_curtailment=False, range_key=None):
    """
    Günlük özet tablosunu 'data/daily_summary_{plant_name}.parquet' dosyasından yükler.
    Kısıntı (curtailment) filtresi aktifse 'data/daily_summary_{plant_name}_curtailed.parquet' dosyasından yükler.
    range_key verilirse (örn. '20260101-20260331') aralığa özel dosya kullanılır;
    böylece özel aralıklar da ilk hesap sonrası diskten gelir (sekme-tepesi azalır).
    Dosya yoksa veya kaynak SCADA/Event/eğri/meta dosyaları güncellenmişse yeniden üretip kaydeder.
    Her üretimde yanına sürüm damgası (provenance JSON) yazar.
    """
    import os
    from config.data_paths import oku_daily, oku_scada, oku_event, oku_provenance, oku_ortak
    safe_name = "".join([c if c.isalnum() or c in (' ', '-', '_') else '_' for c in str(plant_name)]).strip()
    suffix = "_curtailed" if use_curtailment else ""
    if range_key:
        suffix = "%s_rng%s" % (suffix, re.sub(r"[^0-9A-Za-z-]", "", str(range_key)))
    cache_path = str(oku_daily(plant_name, suffix))
    scada_path = str(oku_scada(plant_name))
    event_path = str(oku_event(plant_name))
    prov_path = str(oku_provenance(plant_name, suffix))
    # Eğri/meta kaynakları mtime ile izlenir; ortak curtailment/major dosyaları ise
    # santral-bazlı içerik imzasıyla (plant_curt_hash / plant_major_hash) izlenir ki
    # 1 santrale yeni kayıt girildiğinde diğer 9 santral gereksiz yeniden üretilmesin.
    dep_paths = [scada_path, event_path,
                 str(oku_ortak("power_curves.parquet")),
                 str(oku_ortak("pc_mapping.parquet")),
                 str(oku_ortak("turbine_metadata.json"))]
    shared_dep_paths = [
        str(oku_ortak("curtailment_intervals.parquet")),
        str(oku_ortak("major_downtimes.db")),
        str(oku_ortak("major_downtimes.db")) + "-wal",
    ]

    is_valid = False
    cache_mtime = 0.0
    if os.path.exists(cache_path):
        cache_mtime = os.path.getmtime(cache_path)
        dep_mtime = max([os.path.getmtime(p) for p in dep_paths if os.path.exists(p)] or [0])
        if cache_mtime >= dep_mtime:
            is_valid = True

    if is_valid:
        # mtime tek basina yeterli degil: hesaplama kodu, SCADA semasi veya
        # bu santrale ait YAT/Majör kayıtları degismisse onbellek bayattir.
        try:
            import json as _json
            _cached_prov = None
            if os.path.exists(prov_path):
                with open(prov_path, 'r', encoding='utf-8') as _pf:
                    _cached_prov = _json.load(_pf)
            _current_prov = daily_build_provenance(plant_name, _pc_mapping, _pc_curves, _turbine_meta)
            _reasons = provenance_mismatch(_cached_prov, _current_prov)
            _has_plant_shared_sigs = bool(
                _cached_prov
                and _cached_prov.get("plant_curt_hash") is not None
                and _cached_prov.get("plant_major_hash") is not None
            )
            if not _has_plant_shared_sigs:
                shared_mtime = max([os.path.getmtime(p) for p in shared_dep_paths if os.path.exists(p)] or [0])
                if cache_mtime < shared_mtime:
                    _reasons.append("shared_dep_mtime_legacy")
            # Override'sız/hatalı üretilmiş cache geçerli sayılmaz.
            if (_cached_prov or {}).get("major_override") == "hata":
                _reasons.append("major_override_hata")
            if _reasons:
                is_valid = False
                logger.info(
                    "Gunluk ozet bayat, yeniden uretilecek (%s): %s",
                    plant_name, ", ".join(_reasons),
                )
        except Exception as _ex_prov:
            logger.debug("Provenance dogrulamasi atlandi (%s): %s", plant_name, _ex_prov)

    if is_valid:
        try:
            df_daily = pd.read_parquet(cache_path, use_threads=False)
            if _daily_summary_df_is_poisoned(df_daily):
                _log_poisoned_daily_cache(plant_name)
                is_valid = False
            elif not df_daily.empty:
                return df_daily
        except Exception as ex_c:
            logger.debug(f"Günlük özet parquet okunamadı, yeniden üretilecek: {ex_c}")

    # Boş sözlük ({}) yerine None normalize et ki session_state boşken metadata/eğri yüklemesi atlanmasın
    if isinstance(_pc_mapping, dict) and not _pc_mapping:
        _pc_mapping = None
    if isinstance(_pc_curves, dict) and not _pc_curves:
        _pc_curves = None
    if isinstance(_turbine_meta, dict) and not _turbine_meta:
        _turbine_meta = None

    # Yeniden üret
    _read_from_disk = (_df_scada is None or _df_scada.empty)
    if _read_from_disk and not os.path.exists(scada_path):
        return pd.DataFrame()

    if _df_event is None:
        if os.path.exists(event_path):
            _df_event = pd.read_parquet(event_path, use_threads=False)

    # Majör duruş override'ı HER çağrı yolunda uygulanır. Önceden yalnızca
    # _df_event=None (diskten okuma) yolunda uygulanıyordu; _df_event veren
    # çağrılar override'sız özet üretiyor ve aynı santral/dönem için farklı
    # Down_Loss/Underperf/Down_Hours elde ediliyordu (WTG01, 5/9/10 Ağustos).
    _major_override_status = "event_yok"
    if _df_event is not None and not _df_event.empty:
        if _df_event.attrs.get("major_overrides_applied"):
            _major_override_status = "zaten_uygulanmis"
        else:
            try:
                from services.major_downtime_service import apply_major_downtime_overrides
                _df_event = apply_major_downtime_overrides(_df_event, plant_name)
                _df_event.attrs["major_overrides_applied"] = True
                _major_override_status = "uygulandi"
            except Exception as _ex_maj:
                # DEBUG'a sessizce düşmek yok: override'sız özet farklı KPI verir.
                # Bu durum görünür olmalı ve bozuk sonuç cache'e yazılmamalı.
                _major_override_status = "hata"
                logger.warning(
                    "Majör duruş override uygulanamadı (%s): %s — günlük özet cache'e yazılmayacak.",
                    plant_name, _ex_maj,
                )

    df_scada_input = None
    if _read_from_disk:
        # Düşük RAM yolu: yalnızca gerekli sütunları türbin/yıl parçalarıyla okur
        # (ArrowMemoryError koruması — anlık RAM ~2 GB -> ~60-150 MB).
        df_daily = _build_daily_summary_from_parquet_low_mem(
            plant_name,
            scada_path,
            df_event=_df_event,
            mapping=_pc_mapping,
            curves=_pc_curves,
            turbine_meta=_turbine_meta,
            use_curtailment=use_curtailment,
        )
    else:
        df_scada_input = _df_scada
        if use_curtailment and df_scada_input is not None and not df_scada_input.empty:
            df_scada_input = filter_curtailment_scada(df_scada_input, plant_name=plant_name)

        df_daily = build_daily_summary(
            plant_name,
            df_scada_input,
            df_event=_df_event,
            mapping=_pc_mapping,
            curves=_pc_curves,
            turbine_meta=_turbine_meta
        )

    # Önbellek zehirlenmesi koruması: filtreli (daraltılmış) girdiden global dosya
    # yazılmaz; bellek içi sonuç döndürülür. Sadece tam aralıklı kurulum dosyaya yazılır.
    # Aralık-özel dosyada (range_key) dar girdi beklenir ve yazım güvenlidir.
    # Majör override uygulanamadıysa da yazılmaz: override'sız özet farklı KPI üretir,
    # cache'e yazılırsa sonraki tüm çağrılar bozuk sayıyı miras alır.
    _write_ok = (_major_override_status != "hata")
    if not df_daily.empty and not range_key and not _read_from_disk and df_scada_input is not None:
        try:
            _tcols = [c for c in df_scada_input.columns if pd.api.types.is_datetime64_any_dtype(df_scada_input[c])]
            if _tcols and os.path.exists(scada_path):
                _tc = _tcols[0]
                try:
                    _disk = pd.read_parquet(scada_path, columns=[_tc], use_threads=False)
                except Exception:
                    _disk = None
                if _disk is not None and _tc in _disk.columns:
                    _dts = pd.to_datetime(_disk[_tc], errors='coerce').dropna()
                    _its = pd.to_datetime(df_scada_input[_tc], errors='coerce').dropna()
                    if not _dts.empty and not _its.empty:
                        if (_its.min() - _dts.min()).days > 1 or (_dts.max() - _its.max()).days > 1:
                            _write_ok = False
                            logger.debug("Daraltılmış girdiden günlük özet dosyası yazılmadı (yalnızca bellek).")
        except Exception as e_daily_guard:
            logger.debug("Günlük özet koruma bloğu atlandı: %s", e_daily_guard)
    if not df_daily.empty and _write_ok:
        try:
            if 'Has_Run_Counter' in df_daily.columns:
                df_daily['Has_Run_Counter'] = df_daily['Has_Run_Counter'].fillna(False).astype(bool)
            os.makedirs(os.path.dirname(os.path.abspath(cache_path)) or ".", exist_ok=True)
            df_daily.to_parquet(cache_path, index=False)
            import json as _json
            _prov = daily_build_provenance(plant_name, _pc_mapping, _pc_curves, _turbine_meta)
            # Override bayrağı: bu özetin majör duruş ezmeyle üretilip üretilmediği.
            # Okuma tarafında 'hata' görülürse cache bayat sayılır.
            _prov["major_override"] = _major_override_status
            _prov_tmp = prov_path + ".tmp"
            with open(_prov_tmp, 'w', encoding='utf-8') as _pf:
                _json.dump(_prov, _pf, ensure_ascii=False, indent=2)
            os.replace(_prov_tmp, prov_path)
        except Exception as ex_w:
            logger.debug(f"Günlük özet cache yazılamadı: {ex_w}")
        try:
            # Aralık dosyaları birikmesin: santral başına en yeni 5 aralık dosyası tutulur.
            import glob as _glob
            try:
                from config.data_paths import santral_dir as _sdir
                _pdir = str(_sdir(plant_name))
            except Exception:
                _pdir = os.path.dirname(os.path.abspath(cache_path)) or "."
            _rng_files = sorted(_glob.glob(os.path.join(_pdir, "daily_summary*_rng*.parquet")),
                                key=lambda p: os.path.getmtime(p), reverse=True)
            for _eski in _rng_files[5:]:
                try:
                    os.remove(_eski)
                    _prov_esk = _eski.replace(".parquet", "_provenance.json")
                    if os.path.exists(_prov_esk):
                        os.remove(_prov_esk)
                except Exception:
                    pass
        except Exception:
            pass
        try:
            # Ağır kurulum sonrası parçalanmış heap'i OS'e iade et.
            from utils.state_manager import release_os_memory
            release_os_memory()
        except Exception as e_mem_release:
            logger.debug("Bellek iadesi atlandı: %s", e_mem_release)

    return df_daily

