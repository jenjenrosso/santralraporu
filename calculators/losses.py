import os
import gc
import numpy as np
import pandas as pd
from calculators.atmospheric import normalize_wind_speed_iec
from domain.operational_limits import resolve_reference_density
from loaders.metadata_loader import resolve_turbine_meta
import logging
logger = logging.getLogger(__name__)

def _fallback_plant() -> str:
    try:
        from config.plant_registry import get_default_plant_id
        return get_default_plant_id()
    except Exception:
        return ""

from infrastructure.cache import safe_cache_data
cache_decorator = safe_cache_data(show_spinner=False, ttl=1800, max_entries=15)


def integrate_power_series_kwh(power_kw, timestamps=None, default_dt_hours=10.0 / 60.0):
    """
    Zaman damgalı güç dizisini integrasyonla (Riemann toplamı: sum(P_i * dt_i)) kWh enerjisine çevirir.
    dt_i = t_i - t_{i-1} (saat), sınır kontrolleri [0.01, 1.0 saat].
    Zaman dizisi verilmezse veya tekilse default_dt_hours (10 dk) kullanılır.
    """
    kw_arr = np.asarray(power_kw, dtype=float)
    if len(kw_arr) == 0:
        return 0.0
    if timestamps is None or len(timestamps) != len(kw_arr) or len(kw_arr) < 2:
        return float(np.sum(kw_arr) * default_dt_hours)

    try:
        ts = pd.to_datetime(timestamps)
        dt_sec = np.diff(ts.values).astype('timedelta64[s]').astype(float)
        dt_hours = np.clip(dt_sec / 3600.0, 0.01, 1.0)
        dt_full = np.concatenate([[float(np.median(dt_hours))], dt_hours])
        return float(np.sum(kw_arr * dt_full))
    except Exception:
        return float(np.sum(kw_arr) * default_dt_hours)


def integrate_power_series_mwh(power_kw, timestamps=None, default_dt_hours=10.0 / 60.0):
    """Güç serisini MWh cinsinden integrasyonla hesaplar."""
    return integrate_power_series_kwh(power_kw, timestamps, default_dt_hours) / 1000.0


def calculate_event_losses(df_event, df_scada, mapping, curves, use_density=True, turbine_meta=None, plant_name=None):
    if df_event is None or df_event.empty:
        return df_event

    has_event_precalc = (
        'Calculated Lost kWh (IEC)' in df_event.columns
        and 'Calculated Lost kWh (Standart)' in df_event.columns
        and df_event['Calculated Lost kWh (IEC)'].notna().any()
    )
    if has_event_precalc and (df_scada is None or df_scada.empty or not mapping or not curves):
        df_res = df_event.copy()
        df_res['Calculated Lost kWh (Selected)'] = df_res['Calculated Lost kWh (IEC)'] if use_density else df_res['Calculated Lost kWh (Standart)']
        if 'Veri Durumu' not in df_res.columns:
            df_res['Veri Durumu'] = 'SCADA'
        return df_res

    if df_scada is None or df_scada.empty:
        return df_event
    if not mapping or not curves:
        return df_event

    # Map flattening
    flat_map = {}
    if isinstance(mapping, dict):
        if any(isinstance(v, dict) for v in mapping.values()):
            for p_name, sub in mapping.items():
                if isinstance(sub, dict):
                    flat_map.update(sub)
        else:
            flat_map = mapping
    mapping = flat_map

    df = df_event.copy()
    time_col = 'PCTimeStamp'
    for c in df_scada.columns:
        if c.lower() in ['pctimestamp', 'timestamp', 'time', 'tarih']:
            time_col = c
            break

    SHORT_MAX_MIN = 15.0
    BRACKET_MAX_MIN = 30.0

    def _detect_wind_col(cols):
        for c in cols:
            cl = str(c).lower()
            if any(k in cl for k in ('windspeed', 'wind speed', 'wind_speed',
                                     'rüzgar hızı', 'ruzgar hizi')) \
                    and not any(e in cl for e in ('dir', 'yön', 'yon', 'dev',
                                                  'angle', 'setpoint', 'rotor')):
                return c
        return None

    def _detect_temp_col(cols):
        _ex = ('wind', 'rüzgar', 'ruzgar', 'dir', 'yön', 'yon', 'power', 'güç', 'guc', 'speed', 'hız', 'hiz')
        for c in cols:
            cl = str(c).lower()
            if any(k in cl for k in ('temp', 'sıcaklık', 'sicaklik')) and any(k in cl for k in ('ambient', 'ortam', 'outside', 'dış', 'dis')) and not any(e in cl for e in _ex):
                return c
        for c in cols:
            cl = str(c).lower()
            if any(k in cl for k in ('temp', 'sıcaklık', 'sicaklik')) and not any(e in cl for e in _ex + ('bearing', 'gear', 'gen', 'phase', 'oil', 'stator', 'trafo')):
                return c
        return None

    _curve_cache = {}

    def _curve_for(turb):
        if turb in _curve_cache:
            return _curve_cache[turb]
        arr = None
        try:
            name = mapping.get(turb)
            if name and curves and name in curves:
                d = curves[name]
                if d is not None and len(getattr(d, 'columns', [])) >= 2 and len(d):
                    w = pd.to_numeric(d[d.columns[0]], errors='coerce').to_numpy(dtype=float)
                    p = pd.to_numeric(d[d.columns[1]], errors='coerce').to_numpy(dtype=float)
                    ok = np.isfinite(w) & np.isfinite(p)
                    if int(ok.sum()) >= 1:
                        s = np.argsort(w[ok])
                        arr = (w[ok][s], p[ok][s])
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] losses._curve_for: %s", e)
        _curve_cache[turb] = arr
        return arr

    def _interp_short_loss(entry, t_start, t_end, cw_cp, density_mode=True):
        """Kisa olayda komsu ruzgarlardan ara-deger kayb (kWh) veya None.

        Kosullar: olay <= 15 dk; iki yanda ORIJINAL SCADA noktasi; komsu
        araligi <= 30 dk; ruzgarlar sonlu; turbin egrisi mevcut. Ruzgar
        olay-orta-noktasina dogrusal ara-degerlenir, density_mode=True ve
        sicaklik varsa IEC hava yogunlugu duzeltmesi uygulanir.
        """
        try:
            dur_min = float((np.datetime64(t_end) - np.datetime64(t_start)) / np.timedelta64(1, 'm'))
            if not (0.0 < dur_min <= SHORT_MAX_MIN) or cw_cp is None:
                return None
            times = entry['times']
            n = len(times)
            idx1 = int(np.searchsorted(times, np.datetime64(pd.to_datetime(t_start)), side='left'))
            idx2 = int(np.searchsorted(times, np.datetime64(pd.to_datetime(t_end)), side='right'))
            if idx1 < 1 or idx2 >= n:
                return None
            t_l, t_r = times[idx1 - 1], times[idx2]
            if float((t_r - t_l) / np.timedelta64(1, 'm')) > BRACKET_MAX_MIN:
                return None
            src = entry.get('src')
            if src is not None and (src[idx1 - 1] != 'Orijinal' or src[idx2] != 'Orijinal'):
                return None
            wind = entry.get('wind')
            if wind is None:
                return None
            w_l, w_r = float(wind[idx1 - 1]), float(wind[idx2])
            if not (np.isfinite(w_l) and np.isfinite(w_r)):
                return None
            t_s = np.datetime64(pd.to_datetime(t_start))
            t_e = np.datetime64(pd.to_datetime(t_end))
            t_m = t_s + (t_e - t_s) / 2
            span_s = float((t_r - t_l) / np.timedelta64(1, 's'))
            f = float((t_m - t_l) / np.timedelta64(1, 's')) / span_s if span_s > 0 else 0.5
            f = min(1.0, max(0.0, f))
            v_mid = w_l + (w_r - w_l) * f
            temp_arr = entry.get('temp')
            if density_mode and temp_arr is not None:
                tl, tr = float(temp_arr[idx1 - 1]), float(temp_arr[idx2])
                if np.isfinite(tl) and np.isfinite(tr):
                    t_mid = tl + (tr - tl) * f
                    v_mid = float(normalize_wind_speed_iec(v_mid, t_mid, hub_altitude_m=entry.get('h_alt', 550.0), rho_ref=entry.get('rho_ref', 1.225)))
            cw, cp = cw_cp
            p_kw = float(np.interp(v_mid, cw, cp, left=0.0, right=0.0))
            if not np.isfinite(p_kw) or p_kw < 0:
                return None
            return round(p_kw * (dur_min / 60.0), 1)
        except (TypeError, ValueError, IndexError, KeyError) as e:
            logger.debug("sessiz gecildi [Exception/gec] losses._interp_short_loss: %s", e)
            return None

    plant_name = plant_name or (df.iloc[0].get('Plant', _fallback_plant()) if 'Plant' in df.columns else _fallback_plant())

    # Olay zamanları vektör olarak bir kez parse edilir (döngü dışı).
    # NaT/NaN satırlar aşağıdaki pd.isna dalında elenir (eski davranışla aynı).
    if 'Time from' in df.columns:
        t1_arr = pd.to_datetime(df['Time from']).values
    else:
        t1_arr = np.array([np.datetime64('NaT')] * len(df))
    if 'Time to' in df.columns:
        t2_arr = pd.to_datetime(df['Time to']).values
    else:
        t2_arr = np.array([np.datetime64('NaT')] * len(df))
    turb_arr = df['Turbine'].values if 'Turbine' in df.columns else np.array([''] * len(df))

    def _build_lookup(df_scada_x, density_mode=True, precalc_mode=None):
        # Tek seferlik global sıralama; türbin grupları ayrıca kopyalanmaz.
        # Calculated_Possible_Power_kW ön-hesabı YALNIZCA üretildiği yoğunluk
        # moduyla (precalc_mode) istenen mod eşleşirse kullanılır; aksi halde
        # rüzgar/sıcaklık + güç eğrisinden yeniden hesaplanır (IEC sızıntısı yok).
        lk = {}
        if df_scada_x is not None and not df_scada_x.empty and 'Turbine' in df_scada_x.columns:
            _w_col = _detect_wind_col(list(df_scada_x.columns))
            _t_col = _detect_temp_col(list(df_scada_x.columns))
            _has_kw = 'Calculated_Possible_Power_kW' in df_scada_x.columns
            _precalc_ok = _has_kw and (precalc_mode is not None) and (bool(precalc_mode) == bool(density_mode))
            _pmeta = turbine_meta if isinstance(turbine_meta, dict) else {}
            if plant_name and plant_name in _pmeta and isinstance(_pmeta[plant_name], dict):
                _pmeta = _pmeta[plant_name]
            grp_sorted = df_scada_x.sort_values(['Turbine', time_col])
            for turb, grp in grp_sorted.groupby('Turbine', sort=False):
                w_arr = pd.to_numeric(grp[_w_col], errors='coerce').to_numpy(dtype=float) if _w_col else np.full(len(grp), np.nan)
                if _precalc_ok:
                    kw_arr = pd.to_numeric(grp['Calculated_Possible_Power_kW'], errors='coerce').fillna(0.0).to_numpy(dtype=float)
                else:
                    cw_cp = _curve_for(turb)
                    if cw_cp is not None and _w_col:
                        v_eff = w_arr
                        if density_mode and _t_col and _t_col in grp.columns:
                            t_vals = pd.to_numeric(grp[_t_col], errors='coerce').to_numpy(dtype=float)
                            valid_t = np.isfinite(t_vals)
                            if valid_t.any():
                                t_fill = np.where(valid_t, t_vals, float(np.nanmedian(t_vals)))
                                tm = resolve_turbine_meta(_pmeta, turb) if isinstance(_pmeta, dict) else {}
                                h_alt = float(tm.get('total_hub_altitude_m', 550.0) or 550.0)
                                rho_ref = resolve_reference_density(tm)
                                v_eff = normalize_wind_speed_iec(w_arr, t_fill, hub_altitude_m=h_alt, rho_ref=rho_ref)
                        cw, cp = cw_cp
                        kw_arr = np.where(np.isfinite(v_eff), np.interp(v_eff, cw, cp, left=0.0, right=0.0), 0.0)
                    else:
                        kw_arr = np.zeros(len(grp), dtype=float)
                t_arr = pd.to_numeric(grp[_t_col], errors='coerce').to_numpy(dtype=float) if (_t_col and _t_col in grp.columns) else None
                tm_entry = resolve_turbine_meta(_pmeta, turb) if isinstance(_pmeta, dict) else {}
                lk[turb] = {
                    'times': grp[time_col].values,
                    'kw': kw_arr,
                    'src': grp['Data_Source'].values if 'Data_Source' in grp.columns else np.array(['Orijinal'] * len(grp)),
                    'wind': w_arr,
                    'temp': t_arr,
                    'h_alt': float(tm_entry.get('total_hub_altitude_m', 550.0) or 550.0),
                    'rho_ref': resolve_reference_density(tm_entry),
                }
        return lk

    def _compute_losses(lookup, with_src, fallback=None, density_mode=True):
        # Eski tek-döngü ile birebir aynı sonuç: geçersiz/kısa süre dalları korunur.
        # fallback verilirse (Standart turda IEC sonucu) türbin-tabloda-yok dalında
        # eski davranış gibi fallback değeri yazılır, yoksa 0.0.
        losses = []
        statuses = []
        for k in range(len(df)):
            turb = turb_arr[k]
            t1 = t1_arr[k]
            t2 = t2_arr[k]

            if pd.isna(t1) or pd.isna(t2) or t2 <= t1 or turb not in lookup:
                losses.append(fallback[k] if fallback is not None else 0.0)
                statuses.append("Geçersiz / Veri Yok")
                continue

            t_start = np.datetime64(pd.to_datetime(t1))
            t_end = np.datetime64(pd.to_datetime(t2))

            entry = lookup[turb]
            idx1 = np.searchsorted(entry['times'], t_start, side='left')
            idx2 = np.searchsorted(entry['times'], t_end, side='right')

            if idx1 >= idx2:
                _interp = _interp_short_loss(entry, t_start, t_end, _curve_for(turb), density_mode=density_mode)
                if _interp is not None:
                    losses.append(_interp)
                    statuses.append("Kısa Süre (Enterpolasyon)")
                    continue
                losses.append(fallback[k] if fallback is not None else 0.0)
                statuses.append("Kısa Süre")
                continue

            # Kesin slot çakışma süresi: her örnek [t_i, t_{i+1}) dilimini temsil
            # eder; olayla kesişen kadar enerji sayılır (sınırda +1 slot yok).
            _ts_all = entry['times'].astype('datetime64[s]').astype('int64')
            _s0 = int(t_start.astype('datetime64[s]').astype('int64'))
            _s1 = int(t_end.astype('datetime64[s]').astype('int64'))
            _dd = np.diff(_ts_all)
            _pos = _dd[_dd > 0]
            _step = float(np.median(_pos)) if len(_pos) else 600.0
            _ends = np.append(_ts_all[1:], _ts_all[-1] + _step)
            # Tek örnek en fazla 1 saati temsil eder (boşluklar şişirilmez).
            _ends = np.minimum(_ends, _ts_all + 3600.0)
            _ov_h = np.maximum(0.0, (np.minimum(_s1, _ends) - np.maximum(_s0, _ts_all))) / 3600.0
            total_kwh = float(np.sum(entry['kw'][idx1:idx2] * _ov_h[idx1:idx2]))
            losses.append(round(total_kwh, 1))

            if with_src:
                sub_src = entry['src'][idx1:idx2]
                total_pts = len(sub_src)
                orig_pts = int(np.sum(sub_src == 'Orijinal'))
                meteo_pts = int(np.sum(sub_src == 'Open-Meteo'))
                missing_pts = int(np.sum(sub_src == 'Eksik'))
                neighbor_pts = total_pts - orig_pts - meteo_pts - missing_pts

                parts = []
                if orig_pts > 0:
                    parts.append(f"%{int(round(orig_pts/total_pts*100))} SCADA")
                if neighbor_pts > 0:
                    parts.append(f"%{int(round(neighbor_pts/total_pts*100))} Komşu")
                if meteo_pts > 0:
                    parts.append(f"%{int(round(meteo_pts/total_pts*100))} Open-Meteo")
                if missing_pts > 0:
                    parts.append(f"⚠️ %{int(round(missing_pts/total_pts*100))} Eksik")

                statuses.append(" | ".join(parts) if parts else "SCADA")
            else:
                statuses.append("")
        return losses, statuses

    # Yoğunluk varyantları sırayla işlenir: önce IEC (durum bilgisiyle), sonra Standart.
    # İki tablo aynı anda RAM'de tutulmaz; bellek tepesi yarıya iner. Sonuçlar birebir aynıdır.
    has_event_precalc = (
        'Calculated Lost kWh (IEC)' in df.columns
        and 'Calculated Lost kWh (Standart)' in df.columns
        and df['Calculated Lost kWh (IEC)'].notna().any()
    )
    if has_event_precalc and (df_scada is None or df_scada.empty):
        df['Calculated Lost kWh (Selected)'] = df['Calculated Lost kWh (IEC)'] if use_density else df['Calculated Lost kWh (Standart)']
        if 'Veri Durumu' not in df.columns:
            df['Veri Durumu'] = 'SCADA'
    # Eğer gelen df_scada zaten Calculated_Possible_Power_kW içeriyorsa doğrudan kullan
    has_precalc = (df_scada is not None and not df_scada.empty and 'Calculated_Possible_Power_kW' in df_scada.columns)

    if len(df) == 0:
        df['Calculated Lost kWh (IEC)'] = []
        df['Calculated Lost kWh (Standart)'] = []
        df['Calculated Lost kWh (Selected)'] = []
        df['Veri Durumu'] = []
        return df

    # Olayların kapsadığı tarih sınırları (tüm yılı değil sadece olay penceresini diskten çekmek için)
    _ev_start_iso, _ev_end_iso = None, None
    if not has_precalc:
        try:
            _valid_t1 = t1_arr[~pd.isna(t1_arr)]
            _valid_t2 = t2_arr[~pd.isna(t2_arr)]
            if len(_valid_t1) > 0 and len(_valid_t2) > 0:
                _t_min = pd.to_datetime(_valid_t1).min()
                _t_max = pd.to_datetime(_valid_t2).max()
                if pd.notna(_t_min) and pd.notna(_t_max):
                    _ev_start_iso = _t_min.date().isoformat()
                    _ev_end_iso = _t_max.date().isoformat()
        except Exception as _ex_range:
            logger.debug("sessiz gecildi [Exception/gec] calculate_event_losses date bounds: %s", _ex_range)

        if _ev_start_iso is None and len(df) == 0:
            df['Calculated Lost kWh (IEC)'] = []
            df['Calculated Lost kWh (Standart)'] = []
            df['Calculated Lost kWh (Selected)'] = []
            df['Veri Durumu'] = []
            return df

    def _pick_best_scada(imp_df, raw_df):
        if imp_df is None or imp_df.empty:
            return raw_df
        if raw_df is not None and not raw_df.empty and time_col in imp_df.columns and time_col in raw_df.columns:
            try:
                imp_max = pd.to_datetime(imp_df[time_col], errors='coerce').max()
                raw_max = pd.to_datetime(raw_df[time_col], errors='coerce').max()
                if pd.notna(raw_max) and (pd.isna(imp_max) or raw_max > imp_max + pd.Timedelta(hours=12)):
                    return raw_df
            except Exception:
                pass
        return imp_df

    if has_precalc:
        df_scada_iec = df_scada
    else:
        df_scada_iec = _pick_best_scada(
            get_imputed_scada_for_plant(plant_name, use_density=True, start_date=_ev_start_iso, end_date=_ev_end_iso),
            df_scada,
        )

    lookup_iec = _build_lookup(df_scada_iec, density_mode=True, precalc_mode=use_density)
    if not has_precalc:
        del df_scada_iec
    losses_iec, statuses = _compute_losses(lookup_iec, with_src=True, density_mode=True)
    del lookup_iec
    gc.collect()

    if has_precalc:
        df_scada_std = df_scada
    else:
        df_scada_std = _pick_best_scada(
            get_imputed_scada_for_plant(plant_name, use_density=False, start_date=_ev_start_iso, end_date=_ev_end_iso),
            df_scada,
        )

    lookup_std = _build_lookup(df_scada_std, density_mode=False, precalc_mode=use_density)
    if not has_precalc:
        del df_scada_std
    losses_std, _ = _compute_losses(lookup_std, with_src=False, fallback=losses_iec, density_mode=False)
    del lookup_std
    gc.collect()

    df['Calculated Lost kWh (IEC)'] = losses_iec
    df['Calculated Lost kWh (Standart)'] = losses_std
    df['Calculated Lost kWh (Selected)'] = losses_iec if use_density else losses_std
    df['Veri Durumu'] = statuses
    
    if 'Total kWh' in df.columns:
        df = df.drop(columns=['Total kWh'])

    try:
        # Ağır kayıp hesabı sonrası parçalanmış heap'i OS'e iade et.
        from utils.state_manager import release_os_memory
        release_os_memory()
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] calculate_event_losses: %s", e)

    return df



def get_imputed_scada_for_plant(
    plant_name: str,
    use_density: bool = True,
    start_date=None,
    end_date=None,
    columns=None,
    parquet_loader_fn=None,
) -> pd.DataFrame:
    """
    Belirtilen santral için SCADA verisini okur, eksik rüzgar/sıcaklık verilerini
    tamamlar ve Possible Power serisini üretir.
    Tarih aralığı verilmişse sadece ilgili dönemi disk seviyesinde filtreleyerek (Pushdown) getirir.
    """
    if parquet_loader_fn is None:
        from loaders.parquet_loader import load_parquet_cached as parquet_loader_fn
    from calculators.imputation import get_imputed_scada_with_possible_power

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    from config.data_paths import oku_scada, oku_imputed, imputed_path
    safe_plant = str(plant_name).replace("/", "_").replace("\\", "_").replace(":", "_")
    scada_path = str(oku_scada(plant_name))

    # Cache path artık hava yoğunluğu düzeltmesi durumuna göre değişecek (Bu sayede toggle alır)
    density_str = "with_density" if use_density else "no_density"
    imputed_path = str(imputed_path(plant_name, density_str))
    if not os.path.exists(scada_path):
        # eski duzen yedegi (goc sirasinda)
        _legacy = os.path.join(base_dir, "data", f"scada_{safe_plant}.parquet")
        if os.path.exists(_legacy):
            scada_path = _legacy
        else:
            return pd.DataFrame()
        
    # Eğer önceden hesaplanmış imputed parquet varsa ve orijinal SCADA'dan yeniyse onu filtreleyerek oku
    _imp_oku = str(oku_imputed(plant_name, density_str))
    if os.path.exists(_imp_oku) and os.path.getmtime(_imp_oku) >= os.path.getmtime(scada_path):
        from infrastructure.memory import prune_dead_scada_cols
        try:
            return prune_dead_scada_cols(
                parquet_loader_fn(_imp_oku, start_date=start_date, end_date=end_date, columns=columns))
        except Exception as exc_imp:
            logger.warning(
                "Bozuk/yarım imputed parquet okunamadı; silinip ham SCADA'dan yeniden üretilecek (%s): %s",
                _imp_oku, exc_imp,
            )
            try:
                os.remove(_imp_oku)
            except OSError as exc_rm:
                logger.warning("Bozuk imputed parquet silinemedi (%s): %s", _imp_oku, exc_rm)
        
    # Bellek koruması: 24 sütunun tamamını (1+ GiB) okumak yerine yalnızca
    # imputasyonun kullandığı 4 sütunu (zaman, Türbin, rüzgar, sıcaklık) oku.
    _read_cols = None
    try:
        import pyarrow.parquet as _pq_imp
        from loaders.column_resolver import resolve_scada_columns as _rsc_imp
        _all_names = _pq_imp.ParquetFile(scada_path).schema.names
        _sch_imp = _rsc_imp(_all_names, plant_id=plant_name)
        _cands = [_sch_imp.time_col, "Turbine", _sch_imp.wind_col, _sch_imp.temp_col]
        _sel = [c for c in _cands if c and c in _all_names]
        if _sch_imp.time_col in _sel and _sch_imp.wind_col in _sel:
            _read_cols = list(dict.fromkeys(_sel))
    except Exception:
        _read_cols = None
    df_scada = pd.read_parquet(scada_path, columns=_read_cols) if _read_cols else pd.read_parquet(scada_path)
    res = get_imputed_scada_with_possible_power(df_scada, plant_name, use_density=use_density)
    
    # Disk cache'e atomik kaydet (gelecekteki çağrılar anında yüklensin; yarım dosya oluşmaz)
    os.makedirs(os.path.dirname(os.path.abspath(imputed_path)) or ".", exist_ok=True)
    _write_ok = False
    try:
        from infrastructure.parquet_store import save_parquet_atomic
        save_parquet_atomic(res, imputed_path, row_group_size=50000)
        _write_ok = True
    except Exception as exc_write:
        logger.warning("imputed parquet atomik yazılamadı (%s): %s", imputed_path, exc_write)

    del df_scada
    gc.collect()

    if not _write_ok:
        from infrastructure.memory import prune_dead_scada_cols as _prune_fail
        return _prune_fail(res)
    if start_date or end_date:
        from infrastructure.memory import prune_dead_scada_cols as _prune2
        return _prune2(parquet_loader_fn(imputed_path, start_date=start_date, end_date=end_date))
    from infrastructure.memory import prune_dead_scada_cols as _prune3
    return _prune3(res)




@cache_decorator
def calculate_power_curve_anomalies_cached(
    df_filtered=None,
    wind_col="Ambient WindSpeed Avg.",
    power_col="Production LatestAverage Total Active Power Avg.",
    wind_speed_range=(3.0, 25.0),
    pc_mapping=None,
    pc_curves=None,
    plant_meta=None,
    use_density=False,
    temp_col=None,
    threshold_pct=5.0,
    **kwargs
):
    if df_filtered is None:
        df_filtered = kwargs.get('_df_filtered')
    if df_filtered is None or df_filtered.empty:
        return []

    if wind_col not in df_filtered.columns or power_col not in df_filtered.columns:
        from loaders.column_resolver import resolve_scada_schema
        _sch = resolve_scada_schema(df_filtered)
        if wind_col not in df_filtered.columns and _sch.wind_col:
            wind_col = _sch.wind_col
        if power_col not in df_filtered.columns and _sch.power_col:
            power_col = _sch.power_col

    # 29 turbinin Power Curve sapma ve kayip ayristirma analizi (Possible, Actual, Downtime, Underperf, Overperf)
    all_turbines = sorted(df_filtered['Turbine'].unique().tolist())
    analysis_results = []

    for turb in all_turbines:
        df_t = df_filtered[df_filtered['Turbine'] == turb]
        if df_t.empty:
            continue
            
        pc_name = pc_mapping.get(turb, "—") if pc_mapping else "—"
        has_pc_curve = (pc_name in pc_curves) if (pc_curves and pc_name != "—") else False
        
        # Zaman damgası serisi tespiti ve süreklilik için sıralama — rüzgar
        # filtresinden ÖNCE tüm dilimlerde hesaplanır. Sakin rüzgar (cut-in altı)
        # ne sahte "SCADA Veri Boşluğu" üretir ne de enerjiyi 2x sayar.
        t_col_found = None
        for c in df_t.columns:
            if c.lower() in ['pctimestamp', 'timestamp', 'time', 'tarih']:
                t_col_found = c
                break

        if t_col_found:
            df_t = df_t.sort_values(t_col_found)
        ts_all = pd.to_datetime(df_t[t_col_found]).values if t_col_found else np.array([])

        missing_gap_hours = 0.0
        data_avail_pct = 100.0
        dt_full_all = None
        if t_col_found and len(ts_all) >= 2:
            dt_sec = np.diff(ts_all).astype('timedelta64[s]').astype(float)
            dt_sec = np.where(dt_sec <= 0, 600.0, dt_sec)
            # Nominal adım medyan dt'dir (örneğin 10 dk = 600s)
            med_sec = float(np.median(dt_sec[dt_sec > 0])) if np.any(dt_sec > 0) else 600.0
            # Veri boşluğu (gap): Eğer dt, medyan adımın 2.5 katından büyükse (örn. 76 saatlik boşluk),
            # bu nokta bir veri boşluğunun ardındaki ilk örnektir ve süresi boşluğu değil sadece kendi periyodunu (medyan) temsil eder
            is_large_gap = (dt_sec > 2.5 * med_sec)
            if np.any(is_large_gap):
                missing_gap_hours = float(np.sum(dt_sec[is_large_gap] - med_sec)) / 3600.0
            dt_sec = np.where(is_large_gap, med_sec, dt_sec)
            dt_hours = np.clip(dt_sec / 3600.0, 0.01, 1.0)
            dt_full_all = np.concatenate([[med_sec / 3600.0], dt_hours])

            # Veri tamlığı yüzdesi (% Availability)
            t_span_hours = float((ts_all[-1] - ts_all[0]).astype('timedelta64[s]').astype(float)) / 3600.0
            if t_span_hours > 0:
                data_avail_pct = round(max(0.0, min(100.0, 100.0 * (1.0 - (missing_gap_hours / (t_span_hours + med_sec / 3600.0))))), 1)
        elif t_col_found and len(ts_all) == 1:
            dt_full_all = np.array([10.0 / 60.0])
        else:
            dt_full_all = None

        if wind_speed_range is not None:
            _wmask = ((df_t[wind_col] >= wind_speed_range[0]) & (df_t[wind_col] <= wind_speed_range[1])).to_numpy()
            df_t_wind = df_t[_wmask].copy()
            if dt_full_all is not None and len(dt_full_all) == len(df_t):
                dt_full = dt_full_all[_wmask]
            else:
                dt_full = np.full(len(df_t_wind), 10.0 / 60.0)
        else:
            df_t_wind = df_t.copy()
            if dt_full_all is not None and len(dt_full_all) == len(df_t_wind):
                dt_full = dt_full_all
            else:
                dt_full = np.full(len(df_t_wind), 10.0 / 60.0)

        if df_t_wind.empty:
            continue

        if missing_gap_hours > 24.0 or data_avail_pct < 85.0:
            data_quality_flag = f"🔴 Veri Boşluğu ({missing_gap_hours:.1f} sa)"
        elif missing_gap_hours > 2.0 or data_avail_pct < 95.0:
            data_quality_flag = f"🟡 Kısmi Boşluk ({missing_gap_hours:.1f} sa)"
        else:
            data_quality_flag = "🟢 Kesintisiz Veri"

        # Gerçek güç vektörü (negatif değerler brüt üretimde 0'a çekilir)
        p_act_raw = pd.to_numeric(df_t_wind[power_col], errors='coerce').fillna(0.0).values
        p_act_kw = np.maximum(0.0, p_act_raw)
        e_act_mwh_series = (p_act_kw * dt_full) / 1000.0
        actual_mwh = float(np.sum(e_act_mwh_series))

        if has_pc_curve:
            d_pc = pc_curves[pc_name]
            pc_wind = d_pc[d_pc.columns[0]].values
            pc_pow = d_pc[d_pc.columns[1]].values
            
            t_meta = resolve_turbine_meta(plant_meta, turb) if plant_meta else {}
            h_alt = float(t_meta.get('total_hub_altitude_m', 550.0))
            rho_ref = resolve_reference_density(t_meta)

            _w_raw = pd.to_numeric(df_t_wind[wind_col], errors='coerce').to_numpy(dtype=float)
            if use_density and temp_col and temp_col in df_t_wind.columns:
                _t_raw = pd.to_numeric(df_t_wind[temp_col], errors='coerce').to_numpy(dtype=float)
                w_calc_all = normalize_wind_speed_iec(_w_raw, _t_raw, hub_altitude_m=h_alt, rho_ref=rho_ref)
            else:
                w_calc_all = _w_raw

            _cw = pd.to_numeric(pc_wind, errors='coerce')
            _cp = pd.to_numeric(pc_pow, errors='coerce')
            _ok_c = np.isfinite(_cw) & np.isfinite(_cp)
            _cw, _cp = _cw[_ok_c], _cp[_ok_c]
            _ord_c = np.argsort(_cw)
            _cw, _cp = _cw[_ord_c], _cp[_ord_c]

            # 1. Kesintisiz zaman serisi üzerinde satır satır beklenen güç ve enerji hesabı (NaN rüzgar hızı korumalı)
            p_exp_kw = np.where(np.isfinite(w_calc_all), np.interp(w_calc_all, _cw, _cp, left=0.0, right=0.0), 0.0) if len(_cw) else np.zeros(len(w_calc_all), dtype=float)
            e_exp_mwh_series = (p_exp_kw * dt_full) / 1000.0
            gross_expected_mwh = float(np.nansum(e_exp_mwh_series))

            # 2. Boolean Maskeleme: Duruş (P <= 0) ve Çalışma (P > 0)
            is_stop = (p_act_kw <= 0.0)
            is_run = (p_act_kw > 0.0)

            # 3. Duruş Kaybı (Downtime Loss): Duruş anında esen rüzgara göre üretilebilecek potansiyel enerji
            downtime_loss_mwh = float(np.sum(e_exp_mwh_series[is_stop])) if np.any(is_stop) else 0.0

            # 4. Çalışma Dilimleri Performansı (Operating Slices)
            exp_run_mwh = float(np.sum(e_exp_mwh_series[is_run])) if np.any(is_run) else 0.0
            act_run_mwh = float(np.sum(e_act_mwh_series[is_run])) if np.any(is_run) else 0.0

            # 5. Çalışan dilimlerde satır satır Underperformance ve Overperformance ayrıştırması
            p_diff_run = p_exp_kw[is_run] - p_act_kw[is_run]
            underperf_kw = np.maximum(0.0, p_diff_run)
            overperf_kw = np.maximum(0.0, -p_diff_run)

            underperf_loss_mwh = float(np.sum((underperf_kw * dt_full[is_run]) / 1000.0)) if np.any(is_run) else 0.0
            overperf_gain_mwh = float(np.sum((overperf_kw * dt_full[is_run]) / 1000.0)) if np.any(is_run) else 0.0

            # 6. Kapanan Enerji Muhasebesi Özdeşliği
            # Net Kayıp (MWh) = Downtime + Underperf - Overperf (Cebirsel olarak tam kapanır)
            net_loss_mwh = float(downtime_loss_mwh + underperf_loss_mwh - overperf_gain_mwh)
            gross_loss_mwh = float(downtime_loss_mwh + underperf_loss_mwh)
            total_loss_mwh = net_loss_mwh  # Alt kırılımların cebirsel toplamına tam özdeş
            deviation_pct = (underperf_loss_mwh / exp_run_mwh * 100.0) if exp_run_mwh > 0 else 0.0
            
            is_anomaly = (deviation_pct >= threshold_pct)
            if deviation_pct >= 20.0:
                diagnosis = "🔴 Kritik Güç Kaybı / Olası Donanım Hatası"
                action_note = "Acil Saha İncelemesi: Pitch 0 kalibrasyonu, Yaw sapması ve anemometre kontrolü gereklidir."
            elif deviation_pct >= threshold_pct:
                diagnosis = "🟠 Belirgin Güç Düşüklüğü (Derating Şüphesi)"
                action_note = "Pitch erken kapanma/0 kalibrasyonu, rüzgar takibi (Yaw misalignment) veya kanat kirliliği incelenmeli."
            else:
                diagnosis = "🟢 Normal Performans"
                action_note = "Beklenen toleranslar dahilinde çalışıyor."
        else:
            # Power Curve (PC) bulunamayan türbinler için dürüst ve tarafsız veri temsili (Uydurma %5 iptal)
            gross_expected_mwh = np.nan
            total_loss_mwh = np.nan
            net_loss_mwh = np.nan
            gross_loss_mwh = np.nan
            downtime_loss_mwh = np.nan
            underperf_loss_mwh = np.nan
            overperf_gain_mwh = np.nan
            exp_run_mwh = 0.0
            act_run_mwh = actual_mwh
            deviation_pct = np.nan
            is_anomaly = False
            diagnosis = "⚪ Güç Eğrisi (PC) Tanımsız"
            action_note = "Türbin modeli için Power Curve referans kataloğu yüklenmeli veya eşleştirilmelidir."

        analysis_results.append({
            "Turbine": turb,
            "PC_No": pc_name,
            "Gross_Expected_MWh": gross_expected_mwh,
            "Actual_MWh": actual_mwh,
            "Downtime_Loss_MWh": downtime_loss_mwh,
            "Underperf_Loss_MWh": underperf_loss_mwh,
            "Overperf_Gain_MWh": overperf_gain_mwh,
            "Total_Loss_MWh": total_loss_mwh,
            "Net_Loss_MWh": net_loss_mwh,
            "Gross_Loss_MWh": gross_loss_mwh,
            "Exp_Run_MWh": exp_run_mwh,
            "Act_Run_MWh": act_run_mwh,
            "Deviation_Pct": deviation_pct,
            "Is_Anomaly": is_anomaly,
            "Diagnosis": diagnosis,
            "Action_Note": action_note,
            "Record_Count": len(df_t_wind),
            "Missing_Data_Hours": round(missing_gap_hours, 1),
            "Data_Availability_Pct": data_avail_pct,
            "Data_Quality_Flag": data_quality_flag
        })

    df_results = pd.DataFrame(analysis_results)
    return df_results



