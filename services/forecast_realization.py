# -*- coding: utf-8 -*-
"""
Üretim Tahmini v2 Realizasyon & Buzlanma Kalibrasyon Motoru
===========================================================
`services/forecast_service.py` içinden ayrıştırılmış saha realizasyon ve
Düzey 2 (Rüzgâr × Buzlanma Riski) matris motoru.
"""
import os
import logging
import requests
import numpy as np
import pandas as pd
from infrastructure.cache import safe_cache_data
from loaders.column_resolver import resolve_scada_columns

logger = logging.getLogger(__name__)
DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")


def _resolve_scada_file_path(plant_id: str) -> str:
    try:
        from config.data_paths import oku_scada
        return str(oku_scada(plant_id))
    except Exception:
        return os.path.join(DATA_DIR, "santraller", plant_id, "scada.parquet")


def _resolve_icing_archive_path(plant_id: str) -> str:
    try:
        from config.data_paths import santral_dir
        return str(santral_dir(plant_id) / "icing_archive.parquet")
    except Exception:
        return os.path.join(DATA_DIR, "santraller", plant_id, "icing_archive.parquet")


def _resolve_event_file_path(plant_id: str) -> str:
    try:
        from config.data_paths import oku_event
        return str(oku_event(plant_id))
    except Exception:
        return os.path.join(DATA_DIR, "santraller", plant_id, "events.parquet")


def _resolve_aux_mtime(plant_id: str) -> float:
    """Event Log ve majör duruş kayıtlarının son değişiklik zamanını döndürür (cache tazeleme)."""
    mtimes = []
    ev_p = _resolve_event_file_path(plant_id)
    if ev_p and os.path.exists(ev_p):
        mtimes.append(os.path.getmtime(ev_p))
    try:
        from config.data_paths import santral_dir, oku_ortak
        maj_p = str(santral_dir(plant_id) / "major_downtimes.json")
        if os.path.exists(maj_p):
            mtimes.append(os.path.getmtime(maj_p))
        db_p = str(oku_ortak("major_downtimes.db"))
        if os.path.exists(db_p):
            mtimes.append(os.path.getmtime(db_p))
            if os.path.exists(db_p + "-wal"):
                mtimes.append(os.path.getmtime(db_p + "-wal"))
    except Exception:
        pass
    return max(mtimes) if mtimes else 0.0


_WEATHER_PRESERVE_KEYWORDS = (
    "swds",
    "high wind",
    "wind speed",
    "cut-out",
    "cutout",
    "storm",
    "fırtına",
    "firtina",
    "turbulence",
    "türbülans",
    "ice",
    "icing",
    "buz",
)


def filter_non_weather_events_for_realization(
    df: pd.DataFrame,
    df_events: pd.DataFrame,
    time_col: str,
    turb_col: str,
) -> pd.DataFrame:
    """
    Event Log'daki normal arıza/bakım/şebeke duruşlarını realizasyon eğitiminden çıkarır;
    yüksek rüzgâr (17–25 m/s) SWDS High Wind / fırtına cut-out ve buzlanma (Environmental)
    duruşlarını sahanın gerçek rüzgâr/iklim davranışını öğrenmek üzere KORUR.
    """
    if df is None or df.empty or df_events is None or df_events.empty:
        return df
    if time_col not in df.columns or turb_col not in df.columns:
        return df

    ev_turb_col = next((c for c in ("Turbine", "turb_id", "Turbine_Name") if c in df_events.columns), None)
    ev_start_col = next((c for c in ("Time from", "Start Time", "Start", "TimeStamp") if c in df_events.columns), None)
    ev_end_col = next((c for c in ("Time to", "End Time", "End") if c in df_events.columns), None)
    if not (ev_turb_col and ev_start_col and ev_end_col):
        return df

    ev = df_events.copy()
    ev["_s"] = pd.to_datetime(ev[ev_start_col], errors="coerce")
    ev["_e"] = pd.to_datetime(ev[ev_end_col], errors="coerce")
    ev = ev.dropna(subset=[ev_turb_col, "_s", "_e"])
    if ev.empty:
        return df

    cat_series = (
        ev["Category"].fillna("").astype(str).str.strip().str.lower()
        if "Category" in ev.columns
        else pd.Series("", index=ev.index)
    )
    txt_series = (
        ev["Event text"].fillna("").astype(str).str.lower()
        if "Event text" in ev.columns
        else pd.Series("", index=ev.index)
    )
    is_weather_cat = cat_series.isin({"environmental", "normal çalışma", "normal calisma"})
    is_weather_txt = pd.Series(False, index=ev.index)
    for kw in _WEATHER_PRESERVE_KEYWORDS:
        is_weather_txt |= txt_series.str.contains(kw, regex=False, na=False)

    # Korunacaklar: Environmental veya yüksek rüzgâr/SWDS/cut-out/fırtına/buzlanma olayları
    # Çıkarılacaklar: Manufacturer, Owner, Unscheduled/Scheduled maintenance, Utility vb.
    ev_exclude = ev.loc[~(is_weather_cat | is_weather_txt)].copy()
    if ev_exclude.empty:
        return df

    keep_mask = np.ones(len(df), dtype=bool)
    ts_ns = pd.to_datetime(df[time_col], errors="coerce").to_numpy(dtype="datetime64[ns]")
    turb_groups = df.groupby(turb_col, sort=False).indices

    for mt, ev_grp in ev_exclude.groupby(ev_turb_col, sort=False):
        idx_pos = turb_groups.get(str(mt).strip())
        if idx_pos is None:
            idx_pos = turb_groups.get(mt)
        if idx_pos is None or len(idx_pos) == 0:
            continue
        t_sub = ts_ns[idx_pos]
        valid_ts = ~np.isnat(t_sub)
        if not valid_ts.any():
            continue
        order = np.argsort(t_sub[valid_ts])
        t_sorted = t_sub[valid_ts][order]

        starts = ev_grp["_s"].to_numpy(dtype="datetime64[ns]")
        ends = ev_grp["_e"].to_numpy(dtype="datetime64[ns]")
        l_idx = np.searchsorted(t_sorted, starts, side="left")
        r_idx = np.searchsorted(t_sorted, ends, side="right")
        valid_ev = r_idx > l_idx
        if not valid_ev.any():
            continue

        diff_arr = np.zeros(len(t_sorted) + 1, dtype=np.int32)
        np.add.at(diff_arr, l_idx[valid_ev], 1)
        np.add.at(diff_arr, r_idx[valid_ev], -1)
        hit_sorted = np.cumsum(diff_arr[:-1]) > 0
        if hit_sorted.any():
            hit_valid = np.zeros(len(order), dtype=bool)
            hit_valid[order] = hit_sorted
            hit_pos = np.asarray(idx_pos)[valid_ts][hit_valid]
            keep_mask[hit_pos] = False

    return df.loc[keep_mask]


def filter_active_power_limit_mask(
    df: pd.DataFrame,
    limit_col: str,
    turb_col: str,
    rated_kw_by_turb: dict,
    min_active_limit_kw: float = 50.0,
    margin_kw: float = 25.0,
    theo_kw: np.ndarray = None,
) -> np.ndarray:
    """
    Aktif SCADA güç limiti (`ActivePowerLimit_kW`) bulunan ve türbinin o anki
    teorik gücünün (yoksa nominal gücünün) anlamlı biçimde altında olan kısıtlı
    dilimleri True olarak işaretler. Vestas'ta normal çalışmada gelen dinamik
    takip limitlerini (`ActivePower + ~300 kW`) kısıt saymaz.
    """
    n = len(df)
    if not limit_col or limit_col not in df.columns or n == 0:
        return np.zeros(n, dtype=bool)
    lim_arr = pd.to_numeric(df[limit_col], errors="coerce").to_numpy(dtype=float)
    if theo_kw is not None and len(theo_kw) == n:
        ref_arr = np.asarray(theo_kw, dtype=float)
    elif rated_kw_by_turb:
        ref_arr = df[turb_col].map(rated_kw_by_turb).to_numpy(dtype=float)
    else:
        return np.zeros(n, dtype=bool)
    return (
        np.isfinite(lim_arr)
        & np.isfinite(ref_arr)
        & (lim_arr > float(min_active_limit_kw))
        & (lim_arr < (ref_arr - float(margin_kw)))
    )


def _prepare_realization_scada_frame(
    plant_id: str,
    scada_path: str,
    require_time: bool = False,
    icing_df_loader=None,
) -> pd.DataFrame:
    """
    Realizasyon profili ve Düzey 2 buzlanma matrisi için ortak SCADA yükleme,
    YAT/Majör/Gap_Filled filtreleme, sıcaklık yoğunluk normalizasyonu ve
    katalog teorik güç interpolasyonu adımlarını tek noktadan yürütür.
    """
    import pyarrow.parquet as pq
    from loaders.metadata_loader import (
        filter_curtailment_scada,
        load_power_curve_master,
        load_turbine_metadata,
        resolve_turbine_meta,
    )
    from calculators.atmospheric import normalize_wind_speed_iec
    from domain.operational_limits import resolve_reference_density

    schema_cols = pq.read_schema(scada_path).names
    schema = resolve_scada_columns(schema_cols, plant_id=plant_id)
    t_col = schema.time_col
    w_col = schema.wind_col
    p_col = schema.power_col
    tmp_col = schema.temp_col
    turb_col = schema.turbine_col or ("Turbine" if "Turbine" in schema_cols else None)

    if not (w_col and p_col and turb_col):
        return pd.DataFrame()
    if require_time and not t_col:
        return pd.DataFrame()

    limit_col = (
        "ActivePowerLimit_kW"
        if "ActivePowerLimit_kW" in schema_cols
        else next((c for c in schema_cols if "activepowerlimit" in str(c).lower()), None)
    )

    read_cols = [turb_col, w_col, p_col]
    if t_col and t_col not in read_cols:
        read_cols.append(t_col)
    if tmp_col and tmp_col not in read_cols:
        read_cols.append(tmp_col)
    if limit_col and limit_col not in read_cols:
        read_cols.append(limit_col)
    if "Gap_Filled" in schema_cols and "Gap_Filled" not in read_cols:
        read_cols.append("Gap_Filled")

    df = pd.read_parquet(scada_path, columns=read_cols)
    if df is None or df.empty:
        return pd.DataFrame()

    if "Gap_Filled" in df.columns:
        df = df.loc[~df["Gap_Filled"].fillna(False).astype(bool)]
        if df.empty:
            return pd.DataFrame()

    if t_col and t_col in df.columns:
        df[t_col] = pd.to_datetime(df[t_col], errors="coerce")
        if require_time:
            df = df.dropna(subset=[t_col])
            if df.empty:
                return pd.DataFrame()

    df_ice = None
    if icing_df_loader is not None and t_col:
        min_d = df[t_col].min().strftime("%Y-%m-%d")
        max_d = df[t_col].max().strftime("%Y-%m-%d")
        df_ice = icing_df_loader(plant_id, min_d, max_d)
        if df_ice is None or df_ice.empty:
            return pd.DataFrame()

    # 1. YAT / Curtailment aralıklarını çıkar (şebeke kısıntıları saha realizasyonunu bozmasın)
    if t_col and t_col in df.columns:
        try:
            df = filter_curtailment_scada(df, time_col=t_col, plant_name=plant_id)
        except Exception as ex_c:
            logger.debug("Realizasyon YAT filtresi atlandı (%s): %s", plant_id, ex_c)

        # 2. Uzun süreli Majör Komponent Hasarlarını çıkar
        try:
            from repositories.major_downtime_repo import list_major_downtimes
            df_maj = list_major_downtimes(plant_id=plant_id, include_archived=True)
            if df_maj is not None and not df_maj.empty:
                keep_mask = np.ones(len(df), dtype=bool)
                ts_vals = df[t_col].to_numpy()
                turb_vals = df[turb_col].astype(str).to_numpy()
                now_ts = pd.Timestamp.now()
                for _, mr in df_maj.iterrows():
                    mt = str(mr.get("turbine") or "").strip()
                    ms = pd.to_datetime(mr.get("start_ts"), errors="coerce")
                    me = pd.to_datetime(mr.get("end_ts"), errors="coerce")
                    if pd.isna(ms) or not mt:
                        continue
                    if pd.isna(me):
                        me = now_ts
                    in_maj = (turb_vals == mt) & (ts_vals >= ms.to_datetime64()) & (ts_vals <= me.to_datetime64())
                    keep_mask &= ~in_maj
                df = df.loc[keep_mask]
        except Exception as ex_m:
            logger.debug("Realizasyon majör filtresi atlandı (%s): %s", plant_id, ex_m)

        # 3. Event Log normal arıza / bakım / şebeke duruşlarını çıkar (SWDS High Wind / fırtına cut-out korunur)
        try:
            ev_path = _resolve_event_file_path(plant_id)
            if ev_path and os.path.exists(ev_path):
                import pyarrow.parquet as pq_ev
                ev_avail = set(pq_ev.read_schema(ev_path).names)
                ev_cols = [c for c in ("Turbine", "Category", "Event text", "Time from", "Time to") if c in ev_avail]
                if len(ev_cols) >= 3:
                    df_ev = pd.read_parquet(ev_path, columns=ev_cols)
                    df = filter_non_weather_events_for_realization(df, df_ev, time_col=t_col, turb_col=turb_col)
        except Exception as ex_ev:
            logger.debug("Realizasyon Event Log filtresi atlandı (%s): %s", plant_id, ex_ev)

    w_num = pd.to_numeric(df[w_col], errors="coerce").to_numpy(dtype=float)
    p_num = pd.to_numeric(df[p_col], errors="coerce").to_numpy(dtype=float)
    valid = np.isfinite(w_num) & np.isfinite(p_num) & (w_num >= 0.0) & (w_num <= 40.0)
    if not valid.any():
        return pd.DataFrame()

    df_v = df.loc[valid].copy()
    if df_ice is not None and t_col:
        df_v["_hour_ts"] = df_v[t_col].dt.floor("h")
        ice_map = df_ice.set_index("Hour_TS")["icing_risk_pct"]
        df_v["_icing_pct"] = df_v["_hour_ts"].map(ice_map)
        df_v = df_v.dropna(subset=["_icing_pct"])
        if df_v.empty:
            return pd.DataFrame()

    w_arr = pd.to_numeric(df_v[w_col], errors="coerce").to_numpy(dtype=float)
    p_arr = pd.to_numeric(df_v[p_col], errors="coerce").to_numpy(dtype=float)
    tmp_arr = (
        pd.to_numeric(df_v[tmp_col], errors="coerce").to_numpy(dtype=float)
        if (tmp_col and tmp_col in df_v.columns)
        else None
    )

    mapping_all, curves = load_power_curve_master()
    mapping = (mapping_all or {}).get(plant_id, {}) or {}
    meta_all = load_turbine_metadata() or {}
    plant_meta = meta_all.get(plant_id, {}) or {}

    theo_arr = np.full(len(df_v), np.nan, dtype=float)
    w_norm_arr = w_arr.copy()
    rated_kw_by_turb = {}

    for t_code, idx_pos in df_v.groupby(turb_col, sort=False).indices.items():
        pc_id = mapping.get(t_code)
        if not pc_id:
            digits = "".join(filter(str.isdigit, str(t_code)))
            for k_m, v_m in mapping.items():
                if "".join(filter(str.isdigit, str(k_m))) == digits and digits:
                    pc_id = v_m
                    break
        if not pc_id or pc_id not in curves:
            continue
        d_pc = curves[pc_id]
        cw = pd.to_numeric(d_pc[d_pc.columns[0]], errors="coerce").to_numpy(dtype=float)
        cp = pd.to_numeric(d_pc[d_pc.columns[1]], errors="coerce").to_numpy(dtype=float)
        ok_c = np.isfinite(cw) & np.isfinite(cp)
        cw, cp = cw[ok_c], cp[ok_c]
        if len(cw) == 0:
            continue
        ord_c = np.argsort(cw)
        cw, cp = cw[ord_c], cp[ord_c]
        rated_kw_by_turb[t_code] = float(np.max(cp))

        w_sub = w_arr[idx_pos]
        if tmp_arr is not None:
            t_meta = resolve_turbine_meta(plant_meta, t_code) or {}
            h_alt = float(t_meta.get("total_hub_altitude_m", 550.0))
            rho_ref = resolve_reference_density(t_meta)
            w_sub = normalize_wind_speed_iec(w_sub, tmp_arr[idx_pos], hub_altitude_m=h_alt, rho_ref=rho_ref)
            w_norm_arr[idx_pos] = w_sub

        theo_arr[idx_pos] = np.interp(w_sub, cw, cp, left=0.0, right=0.0)

    # 4. Aktif SCADA güç limiti (ActivePowerLimit_kW < Theo_kW - 25 kW) altındaki dilimleri çıkar
    lim_mask = filter_active_power_limit_mask(
        df_v,
        limit_col=limit_col,
        turb_col=turb_col,
        rated_kw_by_turb=rated_kw_by_turb,
        theo_kw=theo_arr,
    )
    ok_t = np.isfinite(theo_arr) & np.isfinite(w_norm_arr) & (~lim_mask)
    if not ok_t.any():
        return pd.DataFrame()

    out = pd.DataFrame(
        {
            "Wind_Bin": np.floor(w_norm_arr[ok_t] + 0.5).astype(int),
            "P_Act": np.maximum(0.0, p_arr[ok_t]),
            "P_Theo": theo_arr[ok_t],
            "Is_Stop": (p_arr[ok_t] <= 0.0).astype(float),
        }
    )
    if "_icing_pct" in df_v.columns:
        out["Icing_Band"] = icing_band_from_pct(df_v["_icing_pct"].to_numpy(dtype=float)[ok_t])
    return out


def _load_realization_profile_cached_impl(
    plant_id: str,
    scada_path: str,
    scada_mtime: float,
    min_samples_per_bin: int = 36,
) -> pd.DataFrame:
    """
    Santralin geçmiş SCADA verisinden (YAT kısıntıları ve majör duruşlar hariç)
    1 m/s rüzgâr dilimi bazında saha realizasyon çarpanını (Fiili / Katalog) ve
    yüksek rüzgâr duruş oranını (%) hesaplar.
    """
    del scada_mtime
    cols_out = [
        "Wind_Bin",
        "Sample_Count",
        "Mean_Actual_kW",
        "Mean_Theo_kW",
        "Realization_Factor",
        "Stop_Rate_Pct",
        "Is_Empirical",
    ]
    if not scada_path or not os.path.exists(scada_path):
        return pd.DataFrame(columns=cols_out)

    try:
        agg_df = _prepare_realization_scada_frame(plant_id, scada_path, require_time=False)
        if agg_df.empty:
            return pd.DataFrame(columns=cols_out)

        g = (
            agg_df.groupby("Wind_Bin", as_index=False)
            .agg(
                Sample_Count=("P_Act", "size"),
                Sum_Act=("P_Act", "sum"),
                Sum_Theo=("P_Theo", "sum"),
                Mean_Actual_kW=("P_Act", "mean"),
                Mean_Theo_kW=("P_Theo", "mean"),
                Stop_Rate_Pct=("Is_Stop", lambda s: float(s.mean() * 100.0)),
            )
            .sort_values("Wind_Bin")
            .reset_index(drop=True)
        )
        g["Is_Empirical"] = (g["Sample_Count"] >= int(min_samples_per_bin)) & (g["Sum_Theo"] > 0.0)
        raw_ratio = np.where(g["Sum_Theo"] > 0.0, g["Sum_Act"] / g["Sum_Theo"], 1.0)
        g["Realization_Factor"] = np.where(
            g["Is_Empirical"],
            np.clip(raw_ratio, 0.0, 1.05),
            1.0,
        )
        return g[cols_out]
    except Exception as ex_rp:
        logger.warning("Realizasyon profili hesaplanamadı (%s): %s", plant_id, ex_rp)
        return pd.DataFrame(columns=cols_out)


@safe_cache_data(ttl=3600, max_entries=16, show_spinner=False)
def _compute_empirical_realization_profile_cached(
    plant_id: str,
    scada_path: str,
    scada_mtime: float,
    min_samples_per_bin: int = 36,
    aux_mtime: float = 0.0,
) -> pd.DataFrame:
    del aux_mtime
    return _load_realization_profile_cached_impl(
        plant_id=plant_id,
        scada_path=scada_path,
        scada_mtime=scada_mtime,
        min_samples_per_bin=min_samples_per_bin,
    )


def compute_empirical_realization_profile(
    plant_id: str,
    min_samples_per_bin: int = 36,
) -> pd.DataFrame:
    """Santral için önbellekli (mtime duyarlı) 1 m/s saha realizasyon profilini döndürür."""
    scada_path = _resolve_scada_file_path(plant_id)
    mtime = os.path.getmtime(scada_path) if os.path.exists(scada_path) else 0.0
    aux_mt = _resolve_aux_mtime(plant_id)
    return _compute_empirical_realization_profile_cached(
        plant_id=plant_id,
        scada_path=scada_path,
        scada_mtime=mtime,
        min_samples_per_bin=int(min_samples_per_bin),
        aux_mtime=aux_mt,
    )


def compute_icing_risk_pct(temp_2m, rh_2m, dew_point_2m) -> np.ndarray:
    """
    Kanonik buzlanma riski (%) formülü (tahmin ve geçmiş arşivde birebir aynı):
    - Sıcaklık (T <= 2°C): %40 ağırlık
    - Bağıl Nem (RH >= %75): %40 ağırlık
    - Çiy Noktası Farkı (T - Td <= 2.5°C): %20 ağırlık
    """
    t = np.asarray(temp_2m, dtype=float)
    rh = np.asarray(rh_2m, dtype=float)
    td = np.asarray(dew_point_2m, dtype=float)
    temp_risk = np.clip((2.0 - t) / 5.0, 0.0, 1.0)
    hum_risk = np.clip((rh - 75.0) / 25.0, 0.0, 1.0)
    dew_spread = np.maximum(0.0, t - td)
    dew_risk = np.clip((2.5 - dew_spread) / 2.5, 0.0, 1.0)
    return np.clip((temp_risk * 0.4 + hum_risk * 0.4 + dew_risk * 0.2) * 100.0, 0.0, 100.0)


ICING_BAND_LABELS = {0: "Normal (<%45)", 1: "Orta (%45–%70)", 2: "Yüksek (≥%70)"}


def icing_band_from_pct(pct_vals) -> np.ndarray:
    """
    Buzlanma riskini 3 kanonik rejime ayırır:
    0=Normal (<45 — kuru ayaz %40 sınırını aşmaz), 1=Orta (45-70), 2=Yüksek (>=70).
    """
    arr = np.asarray(pct_vals, dtype=float)
    return np.where(arr >= 70.0, 2, np.where(arr >= 45.0, 1, 0)).astype(int)


def _resolve_plant_lat_lon(plant_id: str) -> tuple:
    """Santral ortalama enlem/boylamını turbine_metadata üzerinden çözer."""
    try:
        from loaders.metadata_loader import load_turbine_metadata
        meta = (load_turbine_metadata() or {}).get(plant_id, {}) or {}
        lats, lons = [], []
        for info in meta.values():
            if not isinstance(info, dict):
                continue
            la = info.get("lat") if info.get("lat") is not None else info.get("latitude")
            lo = info.get("lon") if info.get("lon") is not None else info.get("longitude")
            if la is not None and lo is not None:
                try:
                    lats.append(float(la))
                    lons.append(float(lo))
                except (TypeError, ValueError):
                    pass
        if lats and lons:
            return float(np.mean(lats)), float(np.mean(lons))
    except Exception as ex:
        logger.debug("Santral koordinatı çözülemedi (%s): %s", plant_id, ex)
    return None, None


def fetch_or_load_icing_archive(
    plant_id: str,
    min_date: str,
    max_date: str,
) -> pd.DataFrame:
    """
    Santralin geçmiş SCADA tarih aralığı için saatlik (temperature_2m, relative_humidity_2m,
    dew_point_2m, icing_risk_pct) verisini yerel `icing_archive.parquet` dosyasından okur;
    eksikse Open-Meteo Archive API'den tek seferde çekip atomik kaydeder.
    """
    cols_arc = ["Hour_TS", "temperature_2m", "relative_humidity_2m", "dew_point_2m", "icing_risk_pct"]
    arc_path = _resolve_icing_archive_path(plant_id)

    df_existing = pd.DataFrame(columns=cols_arc)
    if os.path.exists(arc_path):
        try:
            df_existing = pd.read_parquet(arc_path)
            if "Hour_TS" in df_existing.columns:
                df_existing["Hour_TS"] = pd.to_datetime(df_existing["Hour_TS"], errors="coerce")
                df_existing = df_existing.dropna(subset=["Hour_TS"])
        except Exception as ex_r:
            logger.debug("icing_archive okunamadı (%s): %s", arc_path, ex_r)
            df_existing = pd.DataFrame(columns=cols_arc)

    req_start = pd.to_datetime(min_date, errors="coerce")
    req_end = pd.to_datetime(max_date, errors="coerce")
    # Open-Meteo archive genelde düne kadar veri verir
    today_cap = pd.Timestamp.now().normalize() - pd.Timedelta(days=2)
    if pd.notna(req_end) and req_end > today_cap:
        req_end = today_cap

    need_fetch = True
    if not df_existing.empty and pd.notna(req_start) and pd.notna(req_end):
        ex_min = df_existing["Hour_TS"].min()
        ex_max = df_existing["Hour_TS"].max()
        if ex_min <= (req_start + pd.Timedelta(days=2)) and ex_max >= (req_end - pd.Timedelta(days=2)):
            need_fetch = False

    if not need_fetch or pd.isna(req_start) or pd.isna(req_end) or req_start > req_end:
        return df_existing

    lat, lon = _resolve_plant_lat_lon(plant_id)
    if lat is None or lon is None:
        return df_existing

    try:
        url = (
            "https://archive-api.open-meteo.com/v1/archive"
            f"?latitude={lat:.4f}&longitude={lon:.4f}"
            f"&start_date={req_start.strftime('%Y-%m-%d')}&end_date={req_end.strftime('%Y-%m-%d')}"
            "&hourly=temperature_2m,relative_humidity_2m,dew_point_2m"
            "&timezone=auto"
        )
        resp = requests.get(url, timeout=20)
        if resp.status_code == 200:
            h = resp.json().get("hourly", {}) or {}
            times = h.get("time", [])
            if times:
                df_new = pd.DataFrame(
                    {
                        "Hour_TS": pd.to_datetime(times, errors="coerce"),
                        "temperature_2m": pd.to_numeric(h.get("temperature_2m", []), errors="coerce"),
                        "relative_humidity_2m": pd.to_numeric(h.get("relative_humidity_2m", []), errors="coerce"),
                        "dew_point_2m": pd.to_numeric(h.get("dew_point_2m", []), errors="coerce"),
                    }
                ).dropna(subset=["Hour_TS"])
                df_new["icing_risk_pct"] = compute_icing_risk_pct(
                    df_new["temperature_2m"].fillna(15.0),
                    df_new["relative_humidity_2m"].fillna(50.0),
                    df_new["dew_point_2m"].fillna(5.0),
                )
                if not df_existing.empty:
                    df_merged = (
                        pd.concat([df_existing[cols_arc], df_new[cols_arc]], ignore_index=True)
                        .drop_duplicates(subset=["Hour_TS"], keep="last")
                        .sort_values("Hour_TS")
                        .reset_index(drop=True)
                    )
                else:
                    df_merged = df_new[cols_arc].sort_values("Hour_TS").reset_index(drop=True)
                try:
                    from infrastructure.parquet_store import save_parquet_atomic
                    save_parquet_atomic(df_merged, arc_path)
                except Exception:
                    os.makedirs(os.path.dirname(arc_path), exist_ok=True)
                    df_merged.to_parquet(arc_path, index=False)
                return df_merged
    except Exception as ex_f:
        logger.warning("Open-Meteo buzlanma arşivi çekilemedi (%s): %s", plant_id, ex_f)

    return df_existing


def _load_icing_realization_matrix_impl(
    plant_id: str,
    scada_path: str,
    scada_mtime: float,
    min_samples_per_cell: int = 36,
) -> pd.DataFrame:
    """
    Düzey 2 Buzlanma Matrisi:
    Geçmiş SCADA saatlerini (YAT ve majör hasar hariç) `icing_archive.parquet` içindeki
    saatlik `icing_risk_pct` ile eşleştirerek (Wind_Bin x Icing_Band) bazında
    gerçek `Fiili / Katalog` realizasyon oranlarını hesaplar.
    """
    del scada_mtime
    cols_out = [
        "Wind_Bin",
        "Icing_Band",
        "Icing_Label",
        "Sample_Count",
        "Mean_Actual_kW",
        "Mean_Theo_kW",
        "Realization_Factor",
        "Stop_Rate_Pct",
        "Is_Empirical",
    ]
    if not scada_path or not os.path.exists(scada_path):
        return pd.DataFrame(columns=cols_out)

    try:
        agg_df = _prepare_realization_scada_frame(
            plant_id,
            scada_path,
            require_time=True,
            icing_df_loader=fetch_or_load_icing_archive,
        )
        if agg_df.empty or "Icing_Band" not in agg_df.columns:
            return pd.DataFrame(columns=cols_out)

        g = (
            agg_df.groupby(["Wind_Bin", "Icing_Band"], as_index=False)
            .agg(
                Sample_Count=("P_Act", "size"),
                Sum_Act=("P_Act", "sum"),
                Sum_Theo=("P_Theo", "sum"),
                Mean_Actual_kW=("P_Act", "mean"),
                Mean_Theo_kW=("P_Theo", "mean"),
                Stop_Rate_Pct=("Is_Stop", lambda s: float(s.mean() * 100.0)),
            )
            .sort_values(["Wind_Bin", "Icing_Band"])
            .reset_index(drop=True)
        )
        g["Is_Empirical"] = (g["Sample_Count"] >= int(min_samples_per_cell)) & (g["Sum_Theo"] > 0.0)
        raw_ratio = np.where(g["Sum_Theo"] > 0.0, g["Sum_Act"] / g["Sum_Theo"], 1.0)
        g["Realization_Factor"] = np.where(g["Is_Empirical"], np.clip(raw_ratio, 0.0, 1.05), 1.0)
        g["Icing_Label"] = g["Icing_Band"].map(ICING_BAND_LABELS)
        return g[cols_out]
    except Exception as ex_im:
        logger.warning("Düzey 2 buzlanma matrisi hesaplanamadı (%s): %s", plant_id, ex_im)
        return pd.DataFrame(columns=cols_out)


@safe_cache_data(ttl=3600, max_entries=16, show_spinner=False)
def _compute_icing_realization_matrix_cached(
    plant_id: str,
    scada_path: str,
    scada_mtime: float,
    min_samples_per_cell: int = 36,
    aux_mtime: float = 0.0,
) -> pd.DataFrame:
    del aux_mtime
    return _load_icing_realization_matrix_impl(
        plant_id=plant_id,
        scada_path=scada_path,
        scada_mtime=scada_mtime,
        min_samples_per_cell=min_samples_per_cell,
    )


def compute_icing_realization_matrix(
    plant_id: str,
    min_samples_per_cell: int = 36,
) -> pd.DataFrame:
    """Santral için önbellekli Düzey 2 (Rüzgâr × Buzlanma Riski) realizasyon matrisini döndürür."""
    scada_path = _resolve_scada_file_path(plant_id)
    mtime = os.path.getmtime(scada_path) if os.path.exists(scada_path) else 0.0
    aux_mt = _resolve_aux_mtime(plant_id)
    return _compute_icing_realization_matrix_cached(
        plant_id=plant_id,
        scada_path=scada_path,
        scada_mtime=mtime,
        min_samples_per_cell=int(min_samples_per_cell),
        aux_mtime=aux_mt,
    )


def apply_forecast_v2_realization(
    df_fc: pd.DataFrame,
    turbines: list,
    turb_wind_dict: dict,
    mapping: dict,
    curves: dict,
    major_constraints: dict,
    profile_df: pd.DataFrame,
    min_apply_wind: float = 0.0,
    icing_matrix_df: pd.DataFrame = None,
    use_icing_calibration: bool = True,
    plant_meta: dict = None,
) -> tuple:
    """
    Üretim Tahmini v2 motoru (Düzey 2 Buzlanma Destekli):
    - Cut-out korumalı (left=0.0, right=0.0) katalog güç eğrisi hesabı,
    - Geçmiş SCADA realizasyon çarpanı (yüksek rüzgâr duruşları & saha sapmaları dahil),
    - Düzey 2: Tahmin saatinde buzlanma riski varsa (Wind_Bin x Icing_Band) hücresinden
      empirik katsayı seçer; yetersiz gözlemde güvenle normal rejime düşer,
    - Devam eden majör duruş/kısıt uygulamaları.
    Dönüş: (df_v2, v2_turb_power_dict)
    """
    factor_map = {}
    if profile_df is not None and not profile_df.empty:
        for _, r in profile_df.iterrows():
            if bool(r.get("Is_Empirical", False)):
                factor_map[int(r["Wind_Bin"])] = float(r["Realization_Factor"])

    icing_cell_map = {}
    if use_icing_calibration and icing_matrix_df is not None and not icing_matrix_df.empty:
        for _, r in icing_matrix_df.iterrows():
            if bool(r.get("Is_Empirical", False)):
                icing_cell_map[(int(r["Wind_Bin"]), int(r["Icing_Band"]))] = float(r["Realization_Factor"])

    fc_times_ts = pd.to_datetime(df_fc["time"], errors="coerce")
    air_dens = pd.to_numeric(df_fc["air_density"], errors="coerce").fillna(1.225).to_numpy(dtype=float)
    # Yoğunluk ölçeği türbin-bazlı referansla hesaplanır (eğitimle aynı kural);
    # plant_meta yoksa güvenli varsayılan 1.225 kullanılır.
    from domain.operational_limits import resolve_reference_density as _rrd
    from loaders.metadata_loader import resolve_turbine_meta as _rtm
    _rho_ref_map = {}
    for _t in (turbines or []):
        try:
            _rho_ref_map[str(_t)] = float(_rrd((_rtm(plant_meta or {}, str(_t)) or {})))
        except Exception:
            _rho_ref_map[str(_t)] = 1.225
    fc_icing_pct = (
        pd.to_numeric(df_fc["icing_risk_pct"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        if "icing_risk_pct" in df_fc.columns
        else np.zeros(len(df_fc), dtype=float)
    )
    fc_icing_bands = icing_band_from_pct(fc_icing_pct)

    v2_turb_power: dict = {}
    v1_cutout_turb_power: dict = {}
    icing_applied_mask = np.zeros(len(df_fc), dtype=bool)

    for t in turbines:
        t_curve = None
        pc_id = (mapping or {}).get(t)
        if not pc_id:
            digits = "".join(filter(str.isdigit, str(t)))
            for k_m, v_m in (mapping or {}).items():
                if "".join(filter(str.isdigit, str(k_m))) == digits and digits:
                    pc_id = v_m
                    break
        if pc_id and pc_id in (curves or {}):
            t_curve = curves[pc_id]

        t_wind_cal = np.asarray(turb_wind_dict.get(t, np.zeros(len(df_fc))), dtype=float)
        _rho_t = float(_rho_ref_map.get(str(t), 1.225) or 1.225)
        dens_scale_t = np.cbrt(air_dens / _rho_t)
        v_norm = t_wind_cal * dens_scale_t

        if t_curve is not None and not t_curve.empty:
            cw = pd.to_numeric(t_curve[t_curve.columns[0]], errors="coerce").to_numpy(dtype=float)
            cp = pd.to_numeric(t_curve[t_curve.columns[1]], errors="coerce").to_numpy(dtype=float)
            ok_c = np.isfinite(cw) & np.isfinite(cp)
            cw, cp = cw[ok_c], cp[ok_c]
            ord_c = np.argsort(cw)
            cw, cp = cw[ord_c], cp[ord_c]
            p_base = np.interp(v_norm, cw, cp, left=0.0, right=0.0) if len(cw) else np.zeros(len(df_fc), dtype=float)
        else:
            p_base = np.zeros(len(df_fc), dtype=float)

        w_bins = np.floor(v_norm + 0.5).astype(int)
        factors = np.ones(len(df_fc), dtype=float)
        for i_h, (b_val, w_val, i_band) in enumerate(zip(w_bins, v_norm, fc_icing_bands)):
            b_int = int(b_val)
            ib_int = int(i_band)
            # Düzey 2: Orta/Yüksek buzlanma saatinde empirik hücre varsa öncelikle onu uygula
            if use_icing_calibration and ib_int > 0 and (b_int, ib_int) in icing_cell_map:
                factors[i_h] = icing_cell_map[(b_int, ib_int)]
                icing_applied_mask[i_h] = True
            elif w_val >= float(min_apply_wind):
                # Normal rejim: önce (b_int, 0) normal buzlanmasız hücre, yoksa genel profil
                if use_icing_calibration and (b_int, 0) in icing_cell_map:
                    factors[i_h] = icing_cell_map[(b_int, 0)]
                else:
                    factors[i_h] = factor_map.get(b_int, 1.0)

        p_v2 = p_base * factors

        mc = (major_constraints or {}).get(t)
        if mc is not None:
            mc_end = mc.get("end_ts")
            mc_start = mc.get("start_ts")
            if mc.get("is_ongoing") or mc_end is None:
                active_mask = np.ones(len(df_fc), dtype=bool)
            elif mc_start is not None and pd.notna(mc_start):
                # Gelecekte başlayacak duruş bugünü sıfırlamaz.
                active_mask = ((fc_times_ts >= mc_start) & (fc_times_ts <= mc_end)).to_numpy()
            else:
                active_mask = (fc_times_ts <= mc_end).to_numpy()
            if active_mask.any():
                if mc["mode"] == "stop":
                    p_base = np.where(active_mask, 0.0, p_base)
                    p_v2 = np.where(active_mask, 0.0, p_v2)
                elif mc["mode"] == "derate" and mc.get("limit_kw") is not None:
                    lim_kw = float(mc["limit_kw"])
                    p_base = np.where(active_mask, np.minimum(p_base, lim_kw), p_base)
                    p_v2 = np.where(active_mask, np.minimum(p_v2, lim_kw), p_v2)

        v1_cutout_turb_power[t] = p_base
        v2_turb_power[t] = p_v2

    v1_mwh = pd.DataFrame(v1_cutout_turb_power, index=df_fc["time"]).sum(axis=1).to_numpy(dtype=float) / 1000.0
    v2_mwh = pd.DataFrame(v2_turb_power, index=df_fc["time"]).sum(axis=1).to_numpy(dtype=float) / 1000.0

    df_v2 = pd.DataFrame(
        {
            "time": df_fc["time"].values,
            "calibrated_wind_speed": df_fc["calibrated_wind_speed"].values,
            "icing_risk_pct": fc_icing_pct,
            "icing_band": fc_icing_bands,
            "icing_calibrated": icing_applied_mask,
            "V1_Catalog_MWh": v1_mwh,
            "V2_Realistic_MWh": v2_mwh,
            "Diff_MWh": v2_mwh - v1_mwh,
        }
    )
    return df_v2, v2_turb_power
