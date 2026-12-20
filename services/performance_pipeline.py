# -*- coding: utf-8 -*-
"""
Merkezi Performans ve Güç Eğrisi Hesaplama Hattı (Single Source of Truth)
Borusan EnBW Enerji — Rüzgar Santrali İşletme ve Analiz Platformu

Bu modül; Performans & Güç Eğrisi, Karşılaştırmalı Filo Analizi (Small Multiples)
ve Otomatik Raporlama ekranlarının tamamında:
1. YAT / Curtailment talimat temizliğini,
2. IEC 61400-12-1 / 61400-26 Saf Normal Çalışma (Pure Normal) filtrelemesini,
3. IEC Hava Yoğunluğu düzeltmesi bayrağını (use_density),
4. Kırpılmış sapma (%), İşaretli net sapma (%), Knee bölgesi sapması (%) ve
   model şampiyonu hesaplamalarını
tek bir standart fonksiyon üzerinden yürüterek ekranlar arası %100 sayısal
tutarlılık (Golden Parity) sağlar.
"""

from dataclasses import dataclass, field
import hashlib
import json
import os
from typing import Any, Dict, List, Optional, Set, Tuple
import pandas as pd

from loaders.column_resolver import resolve_run_counter_col, is_run_counter_reliable

from data_processor import (
    calculate_plant_deviations_and_champions,
    calculate_net_deviations,
    filter_curtailment_scada,
    load_curtailment_intervals,
)


DEFAULT_USE_DENSITY: bool = True
DEFAULT_USE_CURTAILMENT: bool = True
DEFAULT_USE_PURE_NORMAL: bool = True
DEFAULT_MIN_RUN_SECONDS: float = 595.0


@dataclass
class FleetPerformanceSnapshot:
    """Tüm analiz sayfalarına ve raporlara dönen tek standart veri ve metrik paketi."""
    plant_name: str
    df_clean: pd.DataFrame
    df_before_pure_normal: pd.DataFrame
    turbines: List[str]
    wind_col: str
    power_col: str
    temp_col: Optional[str]
    use_density: bool
    use_curtailment: bool
    use_pure_normal: bool
    turb_dev_map: Dict[str, float] = field(default_factory=dict)
    turb_net_map: Dict[str, float] = field(default_factory=dict)
    turb_knee_dev_map: Dict[str, float] = field(default_factory=dict)
    model_champions: Dict[str, str] = field(default_factory=dict)
    model_turb_map: Dict[str, List[str]] = field(default_factory=dict)
    all_champions: Set[str] = field(default_factory=set)
    curtailment_intervals_count: int = 0
    removed_curtailment_rows: int = 0
    removed_abnormal_rows: int = 0
    suspected_curtailment_intervals_count: int = 0
    removed_suspected_curtailment_rows: int = 0


def _get_streamlit_session_state():
    """Streamlit runtime varsa st.session_state döner, aksi halde None."""
    try:
        import streamlit as st
        return st.session_state
    except Exception:
        return None


def resolve_session_flags(session_state: Optional[dict] = None) -> Tuple[bool, bool, bool]:
    """
    Streamlit session_state (veya verilen sözlük) üzerinden standart analiz
    bayraklarını tek bir varsayılan politikasıyla okur.
    Returns: (use_density, use_curtailment, use_pure_normal)
    """
    if session_state is None:
        session_state = _get_streamlit_session_state() or {}

    use_density = bool(session_state.get('use_air_density_correction', DEFAULT_USE_DENSITY))
    use_curtailment = bool(session_state.get('use_curtailment_filter', DEFAULT_USE_CURTAILMENT))
    use_pure_normal = bool(session_state.get('filter_pure_normal_operation', DEFAULT_USE_PURE_NORMAL))
    return use_density, use_curtailment, use_pure_normal


def filter_full_operation_slices(
    df: pd.DataFrame,
    run_col: Optional[str],
    min_run_seconds: float = 599.0,
    min_coverage: float = 0.80,
    min_positive_ratio: float = 0.50,
) -> pd.DataFrame:
    """Run sayacı güvenilirse yalnızca tam-çalışır dilimleri tutar.

    `HourCounters Average Run Avg.` her OEM'de aynı kalitede değildir:
    - Gamesa'da sayaç tamamen 0/NaN olabilir (Kıyıköy WTG01–14),
    - GE'de sayaç çok seyrek olabilir (Saros ~%5 dolu).
    Bu durumda `run >= 599` zorunlu tutulursa bütün güç eğrisi kaybolur.

    Kural türbin bazındadır:
    - Sayaç en az `min_coverage` oranında dolu ve satırların en az
      `min_positive_ratio` kadarında >0 ise güvenilirdir; `run >= min_run_seconds`
      uygulanır (NaN/0/kısmi dilimler elenir).
    - Aksi halde sayaç güvenilmezdir ve ek eleme YAPILMAZ. Çağıranın `p > 0`
      filtresi ve Saf-Normal kuralı geçerliliğini korur.

    Böylece gerçek duruşlar güvenilir sayaçta elenirken, sayaç yokluğu
    "türbin hiç çalışmamış" gibi yorumlanmaz.
    """
    if df is None or df.empty or run_col is None or run_col not in df.columns:
        return df

    run_num = pd.to_numeric(df[run_col], errors="coerce")
    full_mask = (run_num >= min_run_seconds).fillna(False)

    def _is_reliable(s: pd.Series) -> bool:
        return is_run_counter_reliable(
            s, min_coverage=min_coverage, min_positive_ratio=min_positive_ratio
        )

    if "Turbine" not in df.columns:
        return df[full_mask].copy() if _is_reliable(run_num) else df

    reliable_by_turbine = df.groupby("Turbine", sort=False)[run_col].apply(
        lambda s: _is_reliable(pd.to_numeric(s, errors="coerce"))
    )
    reliable_rows = df["Turbine"].map(reliable_by_turbine).fillna(False).astype(bool)
    return df[(~reliable_rows) | full_mask].copy()


def apply_pure_normal_filter(
    df: pd.DataFrame,
    enabled: bool = True,
    min_run_seconds: float = DEFAULT_MIN_RUN_SECONDS
) -> Tuple[pd.DataFrame, int]:
    """
    IEC 61400-12-1 / IEC 61400-26 Saf Normal Çalışma Filtresi.
    Arızalı, duruşlu veya kısıntılı dilimleri eleyerek (df_clean, elenen_satir_sayisi) döner.
    """
    if not enabled or df is None or df.empty:
        return df, 0

    n_before = len(df)
    if 'Is_Pure_Normal' in df.columns:
        df_pure = df[df['Is_Pure_Normal'] == True]
        if not df_pure.empty:
            return df_pure.copy(), int(n_before - len(df_pure))
        return df, 0

    run_col = resolve_run_counter_col(df.columns)
    limit_col = next(
        (c for c in df.columns if any(k in str(c).lower() for k in ['activepowerlimit', 'active power limit', 'power limit', 'power_limit'])),
        None
    )

    mask = pd.Series(True, index=df.index)
    if run_col:
        from calculators.kpi_metrics import normalize_run_counter_to_seconds as _nrc
        run_num = pd.Series(_nrc(df[run_col], run_col), index=df.index)
        mask &= (run_num >= min_run_seconds) | run_num.isna()
    if limit_col:
        lim_num = pd.to_numeric(df[limit_col], errors='coerce')
        # Karma kapasiteli sahalarda filo geneli max yerine türbin-bazlı tavan
        # kullanılır (küçük türbinlerin tamamı silinmez).
        _tcol = 'Turbine' if 'Turbine' in df.columns else None
        if _tcol is not None:
            _gmax = lim_num.groupby(df[_tcol]).transform('max')
            mask &= (lim_num >= _gmax - 50.0) | lim_num.isna()
        else:
            max_lim = lim_num.max()
            mask &= (lim_num >= max_lim - 50.0) | lim_num.isna()

    df_pure = df[mask]
    if not df_pure.empty:
        return df_pure.copy(), int(n_before - len(df_pure))
    return df, 0


def _filter_suspected_fleet_curtailment(
    df_clean: pd.DataFrame,
    time_col: Optional[str],
    wind_col: str,
    power_col: str,
    temp_col: Optional[str],
    pc_mapping: Dict[str, str],
    pc_curves: Dict[str, pd.DataFrame],
    plant_meta: Dict[str, dict],
    use_density: bool,
    plant_name: str = "",
) -> Tuple[pd.DataFrame, int, int]:
    """Power Curve görünümünden etiketsiz filo-çaplı kısıntı düşüşlerini temizler."""
    if (
        df_clean is None
        or df_clean.empty
        or not time_col
        or time_col not in df_clean.columns
        or "Turbine" not in df_clean.columns
        or not pc_mapping
        or not pc_curves
        or wind_col not in df_clean.columns
        or power_col not in df_clean.columns
    ):
        return df_clean, 0, 0

    import numpy as np
    from services.fleet_curtailment_detector import (
        curtailment_intervals_to_mask,
        detect_fleet_curtailment_intervals,
    )

    rated_map: Dict[str, float] = {}
    for t, pc_name in pc_mapping.items():
        if pc_name in pc_curves:
            cp = pd.to_numeric(pc_curves[pc_name].iloc[:, 1], errors="coerce")
            rmax = float(np.nanmax(cp.values)) if len(cp) else 0.0
            if rmax > 0:
                rated_map[t] = rmax

    if len(rated_map) < 2:
        return df_clean, 0, 0

    df_det = df_clean[[time_col, "Turbine", wind_col, power_col]].copy()
    df_det["Theo_kW"] = np.nan

    has_temp = bool(use_density and temp_col and temp_col in df_clean.columns)
    if has_temp:
        from calculators.atmospheric import normalize_wind_speed_iec
        from domain.operational_limits import resolve_reference_density
        from loaders.meteo_service import fill_missing_temp_from_local_cache
        from loaders.metadata_loader import resolve_turbine_meta
        temp_filled = pd.Series(
            fill_missing_temp_from_local_cache(
                df_clean[time_col].values,
                df_clean[temp_col].values,
                plant_name=plant_name,
                fallback_c=15.0,
            ),
            index=df_clean.index,
        )

    for t, pc_name in pc_mapping.items():
        if pc_name not in pc_curves:
            continue
        t_mask = df_det["Turbine"] == t
        if not bool(t_mask.any()):
            continue
        c_df = pc_curves[pc_name]
        cw = pd.to_numeric(c_df.iloc[:, 0], errors="coerce").values
        cp = pd.to_numeric(c_df.iloc[:, 1], errors="coerce").values
        s_idx = np.argsort(cw)
        w_vals = pd.to_numeric(df_det.loc[t_mask, wind_col], errors="coerce").values
        if has_temp:
            t_entry = resolve_turbine_meta(plant_meta, t)
            h_alt = float(t_entry.get("total_hub_altitude_m", 550.0))
            rho_ref = resolve_reference_density(t_entry)
            t_vals = temp_filled.loc[t_mask].values
            w_vals = normalize_wind_speed_iec(w_vals, t_vals, hub_altitude_m=h_alt, rho_ref=rho_ref)
        df_det.loc[t_mask, "Theo_kW"] = np.interp(w_vals, cw[s_idx], cp[s_idx], left=0.0, right=0.0)

    intervals = detect_fleet_curtailment_intervals(
        df_det,
        time_col=time_col,
        turbine_col="Turbine",
        actual_col=power_col,
        expected_col="Theo_kW",
        rated_by_turbine=rated_map,
    )
    if not intervals:
        return df_clean, 0, 0

    mask = curtailment_intervals_to_mask(df_clean[time_col], intervals)
    n_flagged = int(mask.sum())
    if n_flagged == 0:
        return df_clean, 0, 0

    df_out = df_clean[~mask].copy()
    if df_out.empty:
        return df_clean, 0, 0
    return df_out, len(intervals), n_flagged


def _perf_file_sig(path: str) -> Tuple[int, int]:
    try:
        if path and os.path.exists(path):
            st = os.stat(path)
            return int(st.st_mtime_ns), int(st.st_size)
    except OSError:
        pass
    return (0, 0)


def _perf_curtailment_sig() -> Tuple[int, int]:
    """YAT/kısıntı parquet dosya imzası (mtime_ns, size) — içerik değişince önbellek anahtarı değişir."""
    try:
        from config.data_paths import oku_ortak

        return _perf_file_sig(str(oku_ortak("curtailment_intervals.parquet")))
    except Exception:
        return (0, 0)


def _perf_pc_mapping_sig(pc_mapping) -> Tuple[Tuple[str, str], ...]:
    if not isinstance(pc_mapping, dict) or not pc_mapping:
        return ()
    try:
        return tuple(sorted((str(k), str(v)) for k, v in pc_mapping.items()))
    except Exception:
        return ()


def _perf_pc_curves_sig(pc_curves) -> Tuple[Any, ...]:
    if not isinstance(pc_curves, dict) or not pc_curves:
        return ()
    out = []
    try:
        for k in sorted(pc_curves.keys(), key=lambda x: str(x)):
            dfc = pc_curves[k]
            try:
                if isinstance(dfc, pd.DataFrame) and not dfc.empty:
                    h = int(pd.util.hash_pandas_object(dfc, index=False).sum())
                    out.append((str(k), tuple(str(c) for c in dfc.columns), int(len(dfc)), h))
                else:
                    out.append((str(k), repr(dfc)[:200]))
            except Exception:
                out.append((str(k), repr(dfc)[:200]))
    except Exception:
        return ()
    return tuple(out)


def _perf_plant_meta_sig(plant_meta) -> str:
    if not plant_meta:
        return ""
    try:
        raw = json.dumps(plant_meta, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.md5(raw.encode("utf-8")).hexdigest()
    except Exception:
        try:
            return hashlib.md5(repr(plant_meta).encode("utf-8", errors="replace")).hexdigest()
        except Exception:
            return ""


def build_fleet_performance_snapshot(
    df_scada_period: pd.DataFrame,
    active_plant: str,
    turbines: List[str],
    wind_col: str,
    power_col: str,
    temp_col: Optional[str] = None,
    time_col: Optional[str] = None,
    pc_mapping: Optional[Dict[str, str]] = None,
    pc_curves: Optional[Dict[str, pd.DataFrame]] = None,
    plant_meta: Optional[Dict[str, dict]] = None,
    use_density: Optional[bool] = None,
    use_curtailment: Optional[bool] = None,
    use_pure_normal: Optional[bool] = None,
) -> FleetPerformanceSnapshot:
    """
    Verilen dönem SCADA verisi üzerinde tek merkezli filtreleme ve sapma
    hesaplamalarını çalıştırarak FleetPerformanceSnapshot döner.
    """
    s_dens, s_curt, s_pure = resolve_session_flags()
    if use_density is None:
        use_density = s_dens
    if use_curtailment is None:
        use_curtailment = s_curt
    if use_pure_normal is None:
        use_pure_normal = s_pure

    pc_mapping = pc_mapping or {}
    pc_curves = pc_curves or {}
    plant_meta = plant_meta or {}

    if df_scada_period is None or df_scada_period.empty:
        return FleetPerformanceSnapshot(
            plant_name=active_plant,
            df_clean=pd.DataFrame() if df_scada_period is None else df_scada_period,
            df_before_pure_normal=pd.DataFrame() if df_scada_period is None else df_scada_period,
            turbines=list(turbines or []),
            wind_col=wind_col,
            power_col=power_col,
            temp_col=temp_col,
            use_density=bool(use_density),
            use_curtailment=bool(use_curtailment),
            use_pure_normal=bool(use_pure_normal),
        )

    df_work = df_scada_period
    if time_col is None:
        time_col = next((c for c in df_work.columns if pd.api.types.is_datetime64_any_dtype(df_work[c])), None)

    # Tek-slot session_state onbellegi: ayni santral/tarih/bayrak kombinasyonunda
    # sekme ve sayfa gecislerinde (Performans <-> Filo Izgara) yeniden hesaplamayi onler, RAM biriktirmez.
    _cache_key = None
    try:
        _t_min = df_work[time_col].iloc[0] if (time_col and not df_work.empty) else None
        _t_max = df_work[time_col].iloc[-1] if (time_col and not df_work.empty) else None
        _cache_key = (
            str(active_plant),
            int(len(df_work)),
            str(_t_min),
            str(_t_max),
            str(wind_col),
            str(power_col),
            str(temp_col),
            str(time_col or ""),
            bool(use_density),
            bool(use_curtailment),
            bool(use_pure_normal),
            tuple(turbines or ()),
            _perf_curtailment_sig(),
            _perf_pc_mapping_sig(pc_mapping),
            _perf_pc_curves_sig(pc_curves),
            _perf_plant_meta_sig(plant_meta),
        )
        _ss = _get_streamlit_session_state()
        _cached = _ss.get("_perf_snapshot_cache") if _ss is not None else None
        if _cached is not None and _cached[0] == _cache_key:
            return _cached[1]
    except Exception:
        _cache_key = None

    curtailment_intervals_count = 0
    removed_curtailment_rows = 0
    if use_curtailment and time_col is not None:
        c_intervals = load_curtailment_intervals(active_plant) or []
        curtailment_intervals_count = len(c_intervals)
        n0 = len(df_work)
        df_work = filter_curtailment_scada(
            df_work, time_col=time_col, plant_name=active_plant, intervals=c_intervals
        )
        removed_curtailment_rows = max(0, int(n0 - len(df_work)))

    df_before_pure = df_work
    df_clean, removed_abnormal_rows = apply_pure_normal_filter(df_work, enabled=bool(use_pure_normal))

    suspected_curtailment_intervals_count = 0
    removed_suspected_curtailment_rows = 0
    if use_curtailment and time_col is not None:
        df_clean, suspected_curtailment_intervals_count, removed_suspected_curtailment_rows = (
            _filter_suspected_fleet_curtailment(
                df_clean=df_clean,
                time_col=time_col,
                wind_col=wind_col,
                power_col=power_col,
                temp_col=temp_col,
                pc_mapping=pc_mapping,
                pc_curves=pc_curves,
                plant_meta=plant_meta,
                use_density=bool(use_density),
                plant_name=active_plant,
            )
        )

    turb_dev_map, model_champions, model_turb_map, all_champions, turb_knee_dev_map = (
        calculate_plant_deviations_and_champions(
            _df_scada_filtered=df_clean,
            turbines=turbines,
            wind_col=wind_col,
            power_col=power_col,
            temp_col=temp_col,
            pc_mapping=pc_mapping,
            pc_curves=pc_curves,
            plant_meta=plant_meta,
            use_density=bool(use_density),
        )
    )

    turb_net_map = calculate_net_deviations(
        _df_scada_filtered=df_clean,
        turbines=turbines,
        wind_col=wind_col,
        power_col=power_col,
        temp_col=temp_col,
        pc_mapping=pc_mapping,
        pc_curves=pc_curves,
        plant_meta=plant_meta,
        use_density=bool(use_density),
    )

    _snap = FleetPerformanceSnapshot(
        plant_name=active_plant,
        df_clean=df_clean,
        df_before_pure_normal=df_before_pure,
        turbines=list(turbines or []),
        wind_col=wind_col,
        power_col=power_col,
        temp_col=temp_col,
        use_density=bool(use_density),
        use_curtailment=bool(use_curtailment),
        use_pure_normal=bool(use_pure_normal),
        turb_dev_map=turb_dev_map,
        turb_net_map=turb_net_map,
        turb_knee_dev_map=turb_knee_dev_map,
        model_champions=model_champions,
        model_turb_map=model_turb_map,
        all_champions=all_champions,
        curtailment_intervals_count=curtailment_intervals_count,
        removed_curtailment_rows=removed_curtailment_rows,
        removed_abnormal_rows=removed_abnormal_rows,
        suspected_curtailment_intervals_count=suspected_curtailment_intervals_count,
        removed_suspected_curtailment_rows=removed_suspected_curtailment_rows,
    )
    if _cache_key is not None:
        try:
            _ss = _get_streamlit_session_state()
            if _ss is not None:
                _ss["_perf_snapshot_cache"] = (_cache_key, _snap)
        except Exception:
            pass
    return _snap
