"""
Merkezi Tek Gerçeklik Kaynağı (Single Source of Truth — SSOT) KPI Hesaplama Motoru.

Tüm modüller (Yönetici Özeti, Filo Özeti, Teknik İnceleme / Performans Tablosu,
Portföy Performans, Rapor Oluşturucu, Zamanlanmış E-posta Raporları, Rapor 1,
Arıza Bildirimi) Kapasite Faktörü, Emre Amadelik, Net Üretim ve Fiziksel Kayıp
metriklerini yalnızca bu modülden hesaplar.

Standart Kurallar:
1. Kurulu Güç: `turbine_metadata.json` (`capacity_kw`) → `plant_registry.py` → `KNOWN_CAPACITIES_MW`.
2. Üretim & CF: Her yerde Net Üretim (`Prod_MWh`) ve verisi bulunan gerçek gün sayısı (`covered_days * 24`).
   Eksik gün varsa `covered_days / requested_days` kapsam bilgisi birlikte döner.
3. Emre Amadelik: Her yerde tek motor — `compute_hybrid_turbine_availability()`
   (Vestas sayaçlı türbinler `Run_Hours`, diğer OEM'ler `1 - Down_Hours / period_hours`).
4. Kayıp Enerji: Yalnızca fiziksel hesaplanan sütunlar (`Down_Loss_MWh_IEC/Standart`,
   `Curtail_Loss_MWh_IEC`, `Calculated Lost kWh (Selected/IEC/Standart)`).
   Ham OEM `Lost kWh` veya boş `Lost_MWh` kesinlikle kullanılmaz.
"""
from __future__ import annotations

import json
import logging
import os
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

KNOWN_CAPACITIES_MW: Dict[str, float] = {
    "balabanli": 96.8,
    "bandirma": 91.05,
    "fuat": 33.9,
    "harmanlik": 55.2,
    "kartaldagi": 65.55,
    "kiyikoy": 100.0,
    "koru": 55.05,
    "mut": 55.2,
    "pelit": 82.6,
    "saros": 148.5,
}


@lru_cache(maxsize=2)
def _load_turbine_meta_cached(_mtime: float) -> Dict[str, Any]:
    from config.data_paths import oku_ortak
    p = str(oku_ortak("turbine_metadata.json"))
    if not os.path.exists(p):
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception as exc:
        logger.warning("turbine_metadata.json okunamadı: %s", exc)
        return {}


def get_all_turbine_metadata() -> Dict[str, Any]:
    from config.data_paths import oku_ortak
    p = str(oku_ortak("turbine_metadata.json"))
    mt = os.path.getmtime(p) if os.path.exists(p) else 0.0
    return _load_turbine_meta_cached(mt)


def get_turbine_rated_mw(
    plant_id: str,
    turbine_code: str,
    turbine_meta_all: Optional[Dict[str, Any]] = None,
    pc_mapping: Optional[Dict[str, Any]] = None,
    pc_curves: Optional[Dict[str, Any]] = None,
) -> float:
    """Tek bir türbinin resmi kurulu gücünü (MW) SSOT sırasıyla çözer."""
    meta_all = turbine_meta_all if turbine_meta_all is not None else get_all_turbine_metadata()
    pmeta = (meta_all or {}).get(plant_id, {}) or {}
    try:
        from loaders.metadata_loader import resolve_turbine_meta
        tmeta = resolve_turbine_meta(pmeta, turbine_code) or {}
    except Exception:
        tmeta = pmeta.get(str(turbine_code), {}) or {}
    try:
        cap_kw = float(tmeta.get("capacity_kw") or 0.0)
        if cap_kw > 0:
            return cap_kw / 1000.0
    except (TypeError, ValueError):
        pass

    if pc_mapping and pc_curves:
        pmap = pc_mapping.get(plant_id, pc_mapping) if isinstance(pc_mapping, dict) else {}
        cname = pmap.get(turbine_code) if isinstance(pmap, dict) else None
        if cname and cname in pc_curves:
            df_c = pc_curves[cname]
            if df_c is not None and not df_c.empty:
                try:
                    return float(df_c[df_c.columns[1]].max()) / 1000.0
                except Exception:
                    pass
    return 0.0


def get_plant_capacity_mw(
    plant_id: str,
    turbines: Optional[Iterable[str]] = None,
    turbine_meta_all: Optional[Dict[str, Any]] = None,
) -> float:
    """Santralin (veya seçili türbin alt kümesinin) resmi kurulu gücünü (MW) döndürür."""
    meta_all = turbine_meta_all if turbine_meta_all is not None else get_all_turbine_metadata()
    pmeta = (meta_all or {}).get(plant_id, {}) or {}

    if turbines is not None:
        t_list = [str(t).strip() for t in turbines if pd.notna(t) and str(t).strip()]
        if t_list and pmeta:
            caps = [get_turbine_rated_mw(plant_id, t, turbine_meta_all=meta_all) for t in t_list]
            if caps and all(c > 0 for c in caps):
                return round(sum(caps), 4)

    if pmeta:
        vals = []
        for v in pmeta.values():
            if isinstance(v, dict):
                try:
                    kw = float(v.get("capacity_kw") or 0.0)
                    if kw > 0:
                        vals.append(kw)
                except (TypeError, ValueError):
                    pass
        if vals:
            return round(sum(vals) / 1000.0, 4)

    try:
        from config.plant_registry import list_plants
        for p in list_plants():
            if p.get("id") == plant_id and float(p.get("capacity_mw") or 0) > 0:
                return float(p["capacity_mw"])
    except Exception:
        pass

    pl = str(plant_id or "").lower().replace("ı", "i")
    for k, v in KNOWN_CAPACITIES_MW.items():
        if k in pl:
            return float(v)
    return 0.0


def _safe_sum(df: pd.DataFrame, col: str) -> float:
    if df is None or df.empty or col not in df.columns:
        return 0.0
    return float(pd.to_numeric(df[col], errors="coerce").fillna(0.0).sum())


def _safe_mean(df: pd.DataFrame, col: str) -> float:
    if df is None or df.empty or col not in df.columns:
        return 0.0
    s = pd.to_numeric(df[col], errors="coerce").dropna()
    return float(s.mean()) if not s.empty else 0.0


def _pick_col(df: pd.DataFrame, iec_col: str, std_col: str, use_density: bool, fallback_col: Optional[str] = None) -> Optional[str]:
    if df is None or df.empty:
        return None
    primary = iec_col if use_density else std_col
    secondary = std_col if use_density else iec_col
    for c in (primary, secondary, fallback_col):
        if c and c in df.columns:
            return c
    return None


def evaluate_kpi_sanity(k: Dict[str, Any]) -> List[Dict[str, str]]:
    """KPI sonucunun FIZIKSEL olarak makul olup olmadigini denetler.

    Amaç: hesap "çalıştı ama saçma üretti" durumunda bozuk sayıyı sessizce
    ekrana/rapora basmak yerine mühendislik uyarısı üretmek.
    (02.12.2026 vakası: yanlış rüzgar kolonu -> Possible Power 5,4 MWh,
    Overperformance 226.713,5 MWh ekranda uyarısız gösterildi.)

    Kural: bu fonksiyon YALNIZCA uyarır; hiçbir değeri değiştirmez/düzeltmez
    (no-fudging). Dönüş: [{'code', 'severity', 'message'}, ...]
    """
    issues: List[Dict[str, str]] = []

    def _f(key: str) -> float:
        try:
            v = float(k.get(key) or 0.0)
            return v if v == v else 0.0  # NaN koruması
        except (TypeError, ValueError):
            return 0.0

    prod = _f("prod_mwh")
    theo = _f("theo_mwh")
    over = _f("overperf_mwh")
    loss = _f("total_loss_mwh")
    oem = _f("oem_poss_mwh")
    cons = _f("internal_cons_mwh")

    if prod <= 0 and theo <= 0:
        return issues  # veri yok; eksik veri uyarısı bu bekçinin konusu değil

    # 1) Teorik potansiyel üretimin çok altında -> hesap çökmüş
    if prod > 0 and theo < 0.5 * prod:
        issues.append({
            "code": "THEO_COLLAPSED",
            "severity": "critical",
            "message": (
                f"HESAP HATASI: Possible Power ({theo:,.1f} MWh), net üretimin "
                f"({prod:,.1f} MWh) yarısından küçük. Teorik potansiyel üretimden "
                "küçük olamaz; rüzgar kolonu eşleşmesi ve güç eğrisi eşlemesini "
                "kontrol edin. Bu değerler rapora aktarılmamalı."
            ),
        })

    # 2) Bağımsız OEM sayacı varsa hesaplanan potansiyel onunla örtüşmeli
    if oem > 0 and theo > 0:
        dev = abs(theo - oem) / oem
        if dev > 0.05:
            issues.append({
                "code": "THEO_OEM_DIVERGENCE",
                "severity": "warning",
                "message": (
                    f"Possible Power, OEM Possible Power sayacından %{dev * 100:.1f} "
                    f"sapıyor (hesap {theo:,.1f} / OEM {oem:,.1f} MWh, eşik %5). "
                    "Güç eğrisi eşlemesi veya rüzgar kolonu doğrulanmalı."
                ),
            })

    # 3) Overperformance potansiyelin %15'ini aşarsa referans eğri şüpheli
    if theo > 0 and over > 0.15 * theo:
        issues.append({
            "code": "OVERPERF_EXCESSIVE",
            "severity": "warning",
            "message": (
                f"Overperformance Gain ({over:,.1f} MWh) teorik potansiyelin "
                f"%{100 * over / theo:.1f}'i. Referans güç eğrisi saha üretimini "
                "sistematik düşük gösteriyor olabilir; eğri kalibrasyonu gerekli."
            ),
        })

    # 4) Enerji bilançosu: Possible = Üretim + Kayıp - Overperf + İç Tüketim
    if theo > 0:
        expected = prod + loss - over + cons
        gap = theo - expected
        tol = max(0.02 * theo, 5.0)
        if abs(gap) > tol:
            issues.append({
                "code": "ENERGY_BALANCE_OPEN",
                "severity": "warning",
                "message": (
                    f"Enerji bilançosu kapanmıyor: Possible {theo:,.1f} MWh, "
                    f"Üretim+Kayıp-Overperf+İçTüketim {expected:,.1f} MWh "
                    f"(fark {gap:+,.1f} MWh, tolerans ±{tol:,.1f}). "
                    "Kayıp kovalarından biri eksik veya çift sayılıyor."
                ),
            })

    return issues


def resolve_calculated_event_loss_col(df_event: Optional[pd.DataFrame], use_density: bool = True) -> Optional[str]:
    """Olay bazlı kayıp sütunu olarak YALNIZCA fiziksel hesaplanan sütunu döndürür (asla ham Lost kWh değil)."""
    if df_event is None or df_event.empty:
        return None
    if "Calculated Lost kWh (Selected)" in df_event.columns:
        return "Calculated Lost kWh (Selected)"
    return _pick_col(
        df_event,
        "Calculated Lost kWh (IEC)",
        "Calculated Lost kWh (Standart)",
        use_density=use_density,
    )


def compute_hybrid_turbine_availability(df_daily_sub, df_scada, period_hours_single, run_col=None, plant_name=None):
    """
    Her türbin için gerçek çalışma sayacı (`Has_Run_Counter`) olup olmadığına göre
    hibrit emre amadelik (Availability %) hesaplar.
    - Sayaçlı türbinler (örn. Vestas): `Run_Hours / period_hours_single * 100`
    - Sayaçsız türbinler (örn. Gamesa, Siemens, Nordex): `(1 - Down_Hours / period_hours_single) * 100`
    Karma OEM'li sahalarda (örn. Kıyıköy: Gamesa + Vestas) tek türbin sayaç kuralını
    tüm sahaya yayarak Gamesa rüzgarsız saatlerini duruş sayma hatasını önler.
    """
    if df_daily_sub is None or df_daily_sub.empty or 'Turbine' not in df_daily_sub.columns:
        return pd.DataFrame(columns=['Turbine', 'Effective_Avail_Hours', 'Availability_Pct', 'Uses_Counter']), 'event_log'

    agg_spec = {'Down_Hours': ('Down_Hours', 'sum')}
    if 'Run_Hours' in df_daily_sub.columns:
        agg_spec['Run_Hours'] = ('Run_Hours', 'sum')
    if 'External_Grid_Hours' in df_daily_sub.columns:
        agg_spec['External_Grid_Hours'] = ('External_Grid_Hours', 'sum')
    if 'Has_Run_Counter' in df_daily_sub.columns:
        agg_spec['Has_Run_Counter'] = ('Has_Run_Counter', 'any')
    if 'Fault_Count' in df_daily_sub.columns:
        agg_spec['Fault_Count'] = ('Fault_Count', 'sum')

    t_df = df_daily_sub.groupby('Turbine', as_index=False).agg(**agg_spec)
    if 'Run_Hours' not in t_df.columns:
        if run_col and df_scada is not None and not df_scada.empty and 'Turbine' in df_scada.columns and run_col in df_scada.columns:
            t_run = df_scada.groupby('Turbine')[run_col].sum() / 3600.0
            t_df['Run_Hours'] = t_df['Turbine'].map(t_run).fillna(0.0)
        else:
            t_df['Run_Hours'] = 0.0

    # Metadata üzerinden OEM kontrolü (Vestas dışı türbinlerde sahte Run_Hours sayacı kullanılmaz)
    active_p = plant_name
    if not active_p:
        try:
            import streamlit as _st_avail
            active_p = _st_avail.session_state.get('selected_plant')
        except Exception:
            active_p = None

    p_meta = {}
    if active_p:
        try:
            from loaders.metadata_loader import load_turbine_metadata
            p_meta = (load_turbine_metadata() or {}).get(active_p, {}) or {}
        except Exception:
            p_meta = {}

    has_rc_col = 'Has_Run_Counter' in t_df.columns
    has_scada_run_col = bool(
        run_col and df_scada is not None and not df_scada.empty and run_col in df_scada.columns
    )

    uses_counter = []
    for _, row in t_df.iterrows():
        t_code = str(row['Turbine'])
        if has_rc_col:
            rc_flag = bool(row['Has_Run_Counter'])
        else:
            rc_flag = has_scada_run_col

        if rc_flag and p_meta:
            try:
                from loaders.metadata_loader import resolve_turbine_meta
                meta = resolve_turbine_meta(p_meta, t_code) or {}
                oem = str(meta.get('oem') or meta.get('manufacturer') or '').strip().lower()
                if oem and oem != 'vestas':
                    rc_flag = False
            except Exception:
                pass
        uses_counter.append(rc_flag)

    t_df['Uses_Counter'] = uses_counter
    p_hrs = max(1e-6, float(period_hours_single)) if period_hours_single and period_hours_single > 0 else 0.0

    if p_hrs > 0:
        ext_grid_hrs = (
            pd.to_numeric(t_df['External_Grid_Hours'], errors='coerce').fillna(0.0)
            if 'External_Grid_Hours' in t_df.columns
            else 0.0
        )
        run_hrs_eff = pd.to_numeric(t_df['Run_Hours'], errors='coerce').fillna(0.0) + ext_grid_hrs
        avail_from_counter = np.clip((run_hrs_eff / p_hrs) * 100.0, 0.0, 100.0)
        avail_from_event = np.clip((1.0 - (pd.to_numeric(t_df['Down_Hours'], errors='coerce').fillna(0.0) / p_hrs)) * 100.0, 0.0, 100.0)
        t_df['Availability_Pct'] = np.where(t_df['Uses_Counter'], avail_from_counter, avail_from_event)
        t_df['Effective_Avail_Hours'] = (t_df['Availability_Pct'] / 100.0) * p_hrs
    else:
        t_df['Availability_Pct'] = 100.0
        t_df['Effective_Avail_Hours'] = 0.0

    n_counter = int(t_df['Uses_Counter'].sum())
    n_total = len(t_df)
    if n_counter == n_total and n_total > 0:
        src = 'scada_counter'
    elif n_counter == 0:
        src = 'event_log'
    else:
        src = 'hybrid_scada_event'

    return t_df[['Turbine', 'Effective_Avail_Hours', 'Availability_Pct', 'Uses_Counter']], src


def compute_plant_kpis(
    plant_id: str,
    df_daily_sub: pd.DataFrame,
    requested_days: Optional[int] = None,
    use_density: bool = True,
    df_scada: Optional[pd.DataFrame] = None,
    df_event: Optional[pd.DataFrame] = None,
    capacity_mw_override: Optional[float] = None,
) -> Dict[str, Any]:
    """Bir santral (veya seçili türbin alt kümesi) için SSOT KPI sözlüğü üretir."""

    if df_daily_sub is None or df_daily_sub.empty:
        cap_mw = float(capacity_mw_override) if capacity_mw_override else get_plant_capacity_mw(plant_id)
        return {
            "plant_id": plant_id,
            "capacity_mw": cap_mw,
            "turbine_count": 0,
            "covered_days": 0,
            "requested_days": int(requested_days or 0),
            "period_hours": 0.0,
            "prod_mwh": 0.0,
            "gross_prod_mwh": 0.0,
            "internal_cons_mwh": 0.0,
            "theo_mwh": 0.0,
            "down_loss_mwh": 0.0,
            "major_down_loss_mwh": 0.0,
            "major_down_hours": 0.0,
            "major_down_count": 0,
            "routine_down_loss_mwh": 0.0,
            "event_down_loss_mwh": 0.0,
            "micro_down_loss_mwh": 0.0,
            "curtail_loss_mwh": 0.0,
            "curtail_down_loss_mwh": 0.0,
            "curtail_derate_loss_mwh": 0.0,
            "derate_loss_mwh": 0.0,
            "underperf_loss_mwh": 0.0,
            "overperf_mwh": 0.0,
            "total_loss_mwh": 0.0,
            "net_loss_mwh": 0.0,
            "oem_poss_mwh": 0.0,
            "down_hours": 0.0,
            "eff_avail_hours": 0.0,
            "availability_pct": 0.0,
            "availability_source": "event_log",
            "cf_pct": 0.0,
            "wind_mean": 0.0,
            "missing_power_slices": 0,
            "missing_power_days": 0,
            "sanity_issues": [],
        }

    dt_ser = pd.to_datetime(df_daily_sub["Date"], errors="coerce")
    covered_days = max(1, int(dt_ser.dt.date.nunique()))
    req_days = int(requested_days) if requested_days and requested_days > 0 else covered_days
    period_hours = float(covered_days * 24.0)

    turbs = sorted(df_daily_sub["Turbine"].dropna().astype(str).unique().tolist()) if "Turbine" in df_daily_sub.columns else []
    turbine_count = max(1, len(turbs))
    cap_mw = float(capacity_mw_override) if (capacity_mw_override and capacity_mw_override > 0) else get_plant_capacity_mw(plant_id, turbines=turbs if turbs else None)

    prod_mwh = _safe_sum(df_daily_sub, "Prod_MWh")
    gross_prod_mwh = _safe_sum(df_daily_sub, "Prod_Clip_MWh") if "Prod_Clip_MWh" in df_daily_sub.columns else prod_mwh
    internal_cons_mwh = (
        _safe_sum(df_daily_sub, "Internal_Cons_MWh")
        if "Internal_Cons_MWh" in df_daily_sub.columns
        else max(0.0, gross_prod_mwh - prod_mwh)
    )
    down_hours = _safe_sum(df_daily_sub, "Down_Hours")

    # Fiziksel kayıplar (IEC / Standart)
    c_down = _pick_col(df_daily_sub, "Down_Loss_MWh_IEC", "Down_Loss_MWh_Standart", use_density, "Down_Loss_MWh")
    down_loss_mwh = _safe_sum(df_daily_sub, c_down) if c_down else 0.0

    c_micro = _pick_col(df_daily_sub, "Micro_Down_Loss_MWh_IEC", "Micro_Down_Loss_MWh", use_density)
    micro_down_loss_mwh = _safe_sum(df_daily_sub, c_micro) if c_micro else 0.0
    event_down_loss_mwh = max(0.0, down_loss_mwh - micro_down_loss_mwh)

    # Majör Komponent Hasarı ayrıştırması (mükerrer sayım olmadan event_down_loss_mwh içinden ayrılır)
    major_down_loss_mwh = 0.0
    major_down_hours = 0.0
    major_down_count = 0
    try:
        from services.major_downtime_service import get_major_downtimes_summary_for_period
        _d_min = dt_ser.dropna().min()
        _d_max = dt_ser.dropna().max()
        if pd.notna(_d_min) and pd.notna(_d_max):
            _s_d, _e_d = _d_min.date(), _d_max.date()
            if plant_id:
                df_maj = get_major_downtimes_summary_for_period(plant_id, _s_d, _e_d)
            else:
                df_maj = pd.DataFrame()
            if not df_maj.empty:
                if turbs and "Türbin" in df_maj.columns:
                    _tset = set(turbs)
                    _m_flt = df_maj[df_maj["Türbin"].astype(str).isin(_tset)]
                    if not _m_flt.empty:
                        df_maj = _m_flt
                major_down_count = int(len(df_maj))
                major_down_hours = float(pd.to_numeric(df_maj.get("Dönem İçi Duruş (Saat)", 0.0), errors="coerce").fillna(0.0).sum())
                raw_maj_mwh = float(pd.to_numeric(df_maj.get("Dönem İçi Kayıp (MWh)", 0.0), errors="coerce").fillna(0.0).sum())
                # Enerji dengesi kapanması için arıza kovasını aşmayacak şekilde kırp
                major_down_loss_mwh = min(event_down_loss_mwh, max(0.0, raw_maj_mwh))
    except Exception:
        pass
    routine_down_loss_mwh = max(0.0, event_down_loss_mwh - major_down_loss_mwh)

    c_curt = _pick_col(df_daily_sub, "Curtail_Loss_MWh_IEC", "Curtail_Loss_MWh", use_density)
    curtail_loss_mwh = _safe_sum(df_daily_sub, c_curt) if c_curt else 0.0

    c_curt_down = _pick_col(df_daily_sub, "Curtail_Down_Loss_MWh_IEC", "Curtail_Down_Loss_MWh", use_density)
    curtail_down_loss_mwh = _safe_sum(df_daily_sub, c_curt_down) if c_curt_down else 0.0

    c_curt_der = _pick_col(df_daily_sub, "Curtail_Derate_Loss_MWh_IEC", "Curtail_Derate_Loss_MWh", use_density)
    curtail_derate_loss_mwh = _safe_sum(df_daily_sub, c_curt_der) if c_curt_der else 0.0

    c_der = _pick_col(df_daily_sub, "Derate_Loss_MWh_IEC", "Derate_Loss_MWh", use_density)
    derate_loss_mwh = _safe_sum(df_daily_sub, c_der) if c_der else 0.0

    c_under = _pick_col(df_daily_sub, "Underperf_MWh_IEC", "Underperf_MWh", use_density)
    underperf_loss_mwh = _safe_sum(df_daily_sub, c_under) if c_under else 0.0

    c_over = _pick_col(df_daily_sub, "Overperf_MWh_IEC", "Overperf_MWh", use_density)
    overperf_mwh = _safe_sum(df_daily_sub, c_over) if c_over else 0.0

    c_theo = _pick_col(df_daily_sub, "Theo_MWh_IEC", "Theo_MWh", use_density)
    theo_mwh = _safe_sum(df_daily_sub, c_theo) if c_theo else 0.0

    oem_poss_mwh = _safe_sum(df_daily_sub, "OEM_Poss_MWh")
    wind_mean = _safe_mean(df_daily_sub, "Wind_Mean")

    # Ortak Hibrit Emre Amadelik
    total_possible_farm_hours = period_hours * turbine_count
    run_col = (
        next((c for c in df_scada.columns if any(k in c.lower() for k in ("hourcounters average run", "run avg", "run_hours"))), None)
        if (df_scada is not None and not df_scada.empty)
        else None
    )
    t_avail_df, hybrid_src = compute_hybrid_turbine_availability(
        df_daily_sub,
        df_scada if df_scada is not None else pd.DataFrame(),
        period_hours,
        run_col=run_col,
        plant_name=plant_id,
    )
    has_event_info = (
        (down_hours > 0)
        or (df_event is not None and not df_event.empty)
        or ("Fault_Count" in df_daily_sub.columns and _safe_sum(df_daily_sub, "Fault_Count") > 0)
    )
    if not t_avail_df.empty and total_possible_farm_hours > 0:
        eff_avail_hours = float(t_avail_df["Effective_Avail_Hours"].sum())
        availability_pct = max(0.0, min(100.0, (eff_avail_hours / total_possible_farm_hours) * 100.0))
        if (
            hybrid_src == "event_log"
            and (not has_event_info)
            and "Run_Hours" in df_daily_sub.columns
            and _safe_sum(df_daily_sub, "Run_Hours") > 0
        ):
            eff_avail_hours = _safe_sum(df_daily_sub, "Run_Hours")
            availability_pct = max(0.0, min(100.0, (eff_avail_hours / total_possible_farm_hours) * 100.0))
            availability_source = "active_power_fallback"
        else:
            availability_source = hybrid_src
    else:
        availability_pct = (
            max(0.0, min(100.0, (1.0 - (down_hours / total_possible_farm_hours)) * 100.0))
            if total_possible_farm_hours > 0
            else 100.0
        )
        eff_avail_hours = (availability_pct / 100.0) * total_possible_farm_hours
        availability_source = "event_log"

    denom = cap_mw * period_hours
    cf_pct = max(0.0, min(100.0, (prod_mwh / denom) * 100.0)) if denom > 0 else 0.0
    total_loss_mwh = down_loss_mwh + curtail_loss_mwh + derate_loss_mwh + underperf_loss_mwh
    net_loss_mwh = max(0.0, total_loss_mwh - overperf_mwh)

    if "Missing_Power_Count" in df_daily_sub.columns:
        _mp_ser = pd.to_numeric(df_daily_sub["Missing_Power_Count"], errors="coerce").fillna(0)
        missing_power_slices = int(_mp_ser.sum())
        missing_power_days = int(dt_ser[_mp_ser > 0].dt.date.nunique()) if missing_power_slices > 0 else 0
    else:
        missing_power_slices = 0
        missing_power_days = 0

    result = {
        "plant_id": plant_id,
        "capacity_mw": cap_mw,
        "turbine_count": turbine_count,
        "covered_days": covered_days,
        "requested_days": req_days,
        "period_hours": period_hours,
        "prod_mwh": prod_mwh,
        "gross_prod_mwh": gross_prod_mwh,
        "internal_cons_mwh": internal_cons_mwh,
        "theo_mwh": theo_mwh,
        "down_loss_mwh": down_loss_mwh,
        "major_down_loss_mwh": major_down_loss_mwh,
        "major_down_hours": major_down_hours,
        "major_down_count": major_down_count,
        "routine_down_loss_mwh": routine_down_loss_mwh,
        "event_down_loss_mwh": event_down_loss_mwh,
        "micro_down_loss_mwh": micro_down_loss_mwh,
        "curtail_loss_mwh": curtail_loss_mwh,
        "curtail_down_loss_mwh": curtail_down_loss_mwh,
        "curtail_derate_loss_mwh": curtail_derate_loss_mwh,
        "derate_loss_mwh": derate_loss_mwh,
        "underperf_loss_mwh": underperf_loss_mwh,
        "overperf_mwh": overperf_mwh,
        "total_loss_mwh": total_loss_mwh,
        "missing_power_slices": missing_power_slices,
        "missing_power_days": missing_power_days,
        "net_loss_mwh": net_loss_mwh,
        "oem_poss_mwh": oem_poss_mwh,
        "down_hours": down_hours,
        "eff_avail_hours": eff_avail_hours,
        "availability_pct": availability_pct,
        "availability_source": availability_source,
        "cf_pct": cf_pct,
        "wind_mean": wind_mean,
    }
    # Fizik bekçisi: bozuk sonucu sessizce döndürmek yerine uyarı üret.
    result["sanity_issues"] = evaluate_kpi_sanity(result)
    for _issue in result["sanity_issues"]:
        logger.warning("KPI fizik bekçisi [%s] %s: %s", plant_id, _issue["code"], _issue["message"])
    return result


def compute_turbine_kpis(
    plant_id: str,
    df_daily_sub: pd.DataFrame,
    use_density: bool = True,
    df_scada: Optional[pd.DataFrame] = None,
    pc_mapping: Optional[Dict[str, Any]] = None,
    pc_curves: Optional[Dict[str, Any]] = None,
) -> pd.DataFrame:
    """Türbin bazlı SSOT KPI tablosu (Net Prod_MWh, ortak covered_days*24, hibrit Availability)."""

    if df_daily_sub is None or df_daily_sub.empty or "Turbine" not in df_daily_sub.columns:
        return pd.DataFrame()

    dt_ser = pd.to_datetime(df_daily_sub["Date"], errors="coerce")
    covered_days = max(1, int(dt_ser.dt.date.nunique()))
    period_hours = float(covered_days * 24.0)

    t_avail_df, _ = compute_hybrid_turbine_availability(
        df_daily_sub,
        df_scada if df_scada is not None else pd.DataFrame(),
        period_hours,
        plant_name=plant_id,
    )
    avail_map = dict(zip(t_avail_df["Turbine"], t_avail_df["Availability_Pct"])) if not t_avail_df.empty else {}
    meta_all = get_all_turbine_metadata()

    c_down = _pick_col(df_daily_sub, "Down_Loss_MWh_IEC", "Down_Loss_MWh_Standart", use_density, "Down_Loss_MWh")

    rows: List[Dict[str, Any]] = []
    for t_code, grp in df_daily_sub.groupby("Turbine", sort=False):
        t_str = str(t_code).strip()
        prod_mwh = _safe_sum(grp, "Prod_MWh")
        gross_mwh = _safe_sum(grp, "Prod_Clip_MWh") if "Prod_Clip_MWh" in grp.columns else prod_mwh
        mean_wind = _safe_mean(grp, "Wind_Mean")
        down_hours = _safe_sum(grp, "Down_Hours")
        down_loss_mwh = _safe_sum(grp, c_down) if c_down else 0.0
        fault_cnt = int(_safe_sum(grp, "Fault_Count"))
        rated_mw = get_turbine_rated_mw(plant_id, t_str, turbine_meta_all=meta_all, pc_mapping=pc_mapping, pc_curves=pc_curves)
        avail_pct = float(avail_map.get(t_code, max(0.0, min(100.0, (1.0 - down_hours / period_hours) * 100.0))))
        denom = rated_mw * period_hours
        cf_pct = max(0.0, min(100.0, (prod_mwh / denom) * 100.0)) if denom > 0 else 0.0

        rows.append({
            "Turbine": t_str,
            "Production_MWh": prod_mwh,
            "Gross_Production_MWh": gross_mwh,
            "Down_Loss_MWh": down_loss_mwh,
            "Downtime_Hours": down_hours,
            "Availability_Pct": avail_pct,
            "Capacity_Factor_Pct": cf_pct,
            "Mean_Wind": mean_wind,
            "Fault_Count": fault_cnt,
            "Rated_MW": rated_mw,
            "Covered_Days": covered_days,
        })
    return pd.DataFrame(rows)


def compute_monthly_kpis(
    plant_id: str,
    df_daily_sub: pd.DataFrame,
    capacity_mw: Optional[float] = None,
    df_scada: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """Aylık SSOT tablosu — her ay için compute_hybrid_turbine_availability() ve Net Prod_MWh kullanır."""

    if df_daily_sub is None or df_daily_sub.empty:
        return pd.DataFrame()

    df_sub = df_daily_sub.copy()
    df_sub["Month_Str"] = pd.to_datetime(df_sub["Date"], errors="coerce").dt.strftime("%Y-%m")
    turbs = sorted(df_sub["Turbine"].dropna().astype(str).unique().tolist()) if "Turbine" in df_sub.columns else []
    n_t = max(1, len(turbs))
    cap_mw = float(capacity_mw) if (capacity_mw and capacity_mw > 0) else get_plant_capacity_mw(plant_id, turbines=turbs if turbs else None)

    rows: List[Dict[str, Any]] = []
    for m_str, m_df in df_sub.groupby("Month_Str", sort=True):
        m_days = max(1, int(pd.to_datetime(m_df["Date"], errors="coerce").dt.date.nunique()))
        m_hours = float(m_days * 24.0)
        m_prod = _safe_sum(m_df, "Prod_MWh")
        m_wind = _safe_mean(m_df, "Wind_Mean")
        m_cf = max(0.0, min(100.0, (m_prod / (cap_mw * m_hours)) * 100.0)) if (cap_mw * m_hours) > 0 else 0.0

        t_av, _ = compute_hybrid_turbine_availability(
            m_df,
            df_scada if df_scada is not None else pd.DataFrame(),
            m_hours,
            plant_name=plant_id,
        )
        m_turbs = max(1, int(m_df["Turbine"].nunique())) if "Turbine" in m_df.columns else n_t
        if not t_av.empty and (m_turbs * m_hours) > 0:
            m_avail = max(0.0, min(100.0, (float(t_av["Effective_Avail_Hours"].sum()) / (m_turbs * m_hours)) * 100.0))
        else:
            m_down = _safe_sum(m_df, "Down_Hours")
            m_avail = max(0.0, min(100.0, (1.0 - m_down / (m_turbs * m_hours)) * 100.0))

        m_missing_pw = int(_safe_sum(m_df, "Missing_Power_Count")) if "Missing_Power_Count" in m_df.columns else 0
        m_scada_cnt = int(_safe_sum(m_df, "Scada_Count")) if "Scada_Count" in m_df.columns else 0
        _exp_slices = max(1, m_days * m_turbs * 144)
        has_missing_data = bool(
            (m_missing_pw > 0)
            or ("Scada_Count" in m_df.columns and m_scada_cnt < int(0.90 * _exp_slices))
            or (m_prod <= 0.0 and m_hours >= 24.0)
        )

        rows.append({
            "Month_Str": m_str,
            "Hours": m_hours,
            "Capacity_MW": cap_mw,
            "Wind_Mean": m_wind,
            "Prod_MWh": m_prod,
            "Capacity_Factor_Pct": m_cf,
            "Availability_Pct": m_avail,
            "Has_Missing_Data": has_missing_data,
        })
    return pd.DataFrame(rows)
