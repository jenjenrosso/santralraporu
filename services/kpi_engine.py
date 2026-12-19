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
   UTILITY tanımı (YAT/TEİAŞ/harici şebeke dahil TÜM duruşlar düşürür):
   sayaçlıda `Run_Hours / period_hours`, sayaçsızda satır-bazı 24sa-tavanlı
   `(Down_Hours + External_Grid_Hours)` toplamı.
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

from loaders.column_resolver import resolve_run_counter_col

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
    "aksu": 11.62,
    "yedigol": 27.27,
    "yahes": 27.27,  # HES (plant_registry dışı); curtailment/reconciler yedekleriyle aynı değer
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


def _coerce_safe_bool(val: Any) -> bool:
    """String `"False"` / `"0"` değerlerini de doğru bool'a çevirir (pandas astype(bool) tuzağı)."""
    if val is None:
        return False
    if isinstance(val, (bool, np.bool_)):
        return bool(val)
    if isinstance(val, (int, float, np.integer, np.floating)):
        try:
            if pd.isna(val):
                return False
            return float(val) != 0.0
        except (TypeError, ValueError):
            return False
    s = str(val).strip().lower()
    if s in ("true", "1", "1.0", "yes", "evet", "t", "y"):
        return True
    if s in ("false", "0", "0.0", "no", "hayir", "hayır", "f", "n", "", "none", "nan", "nat", "<na>"):
        return False
    try:
        return float(s) != 0.0
    except (TypeError, ValueError):
        return False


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

    # 4) Enerji bilançosu: Possible = Brüt Üretim + Kayıp - Overperf
    # (prod_mwh zaten Brüt Prod_Clip_MWh değeridir; iç tüketim bunun içindedir.)
    # (SCADA verisi olmayan event_open_meteo fallback dönemlerinde atlanır.)
    if theo > 1.0 and k.get("loss_source") != "event_open_meteo":
        expected = prod + loss - over
        gap = theo - expected
        tol = max(0.02 * theo, 5.0)
        if abs(gap) > tol:
            issues.append({
                "code": "ENERGY_BALANCE_OPEN",
                "severity": "warning",
                "message": (
                    f"Enerji bilançosu kapanmıyor: Possible {theo:,.1f} MWh, "
                    f"Brüt Üretim+Kayıp-Overperf {expected:,.1f} MWh "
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


def strip_boundary_tail_days(
    df_daily: Optional[pd.DataFrame],
    max_tail_slices: int = 6,
) -> tuple[pd.DataFrame, List[Dict[str, Any]]]:
    """Çok günlük günlük özet çerçevesinin ilk/son ucundaki izole sınır sızıntısı günlerini ayıklar.

    Kural (sıfır gerçek veri kaybı):
    - Veri seti en az 2 farklı takvim günü içermiyorsa dokunmaz (tek gün / 'Son 24 Saat' korunur).
    - Yalnızca en baştaki veya en sondaki takvim gününe bakar.
    - Bu uç gün kendi takvim ayında (`YYYY-MM`) tek başına duruyorsa VE `Scada_Count`
      kolonunda türbin başına en fazla `max_tail_slices` dilim (varsayılan 6 = ≤ 1 saat,
      örn. `00:00` tek dilim veya `23:00–23:50` 1 saat) varsa sınır sızıntısı olarak ayıklar.
    - Tam gün (örn. 144/144 dilim) veya > 1 saatlik gerçek veri asla elenmez.
    """
    if df_daily is None or df_daily.empty or "Date" not in df_daily.columns or "Scada_Count" not in df_daily.columns:
        return df_daily, []

    dt_ser = pd.to_datetime(df_daily["Date"], errors="coerce")
    valid_dates = sorted(dt_ser.dropna().dt.date.unique().tolist())
    if len(valid_dates) < 2:
        return df_daily, []

    sc_num = pd.to_numeric(df_daily["Scada_Count"], errors="coerce").fillna(0.0)
    date_col = dt_ser.dt.date
    ym_col = dt_ser.dt.strftime("%Y-%m")

    # Her aydaki benzersiz gün sayısı
    month_day_counts = (
        pd.DataFrame({"d": date_col, "ym": ym_col})
        .dropna()
        .drop_duplicates()
        .groupby("ym")["d"]
        .nunique()
        .to_dict()
    )

    drop_dates = set()
    dropped_info: List[Dict[str, Any]] = []

    for edge, b_date in (("start", valid_dates[0]), ("end", valid_dates[-1])):
        if b_date in drop_dates:
            continue
        # En az 1 geçerli gün kalmasını garanti et
        if len(valid_dates) - len(drop_dates) <= 1:
            break
        b_ym = f"{b_date.year:04d}-{b_date.month:02d}"
        if month_day_counts.get(b_ym, 0) != 1:
            continue
        mask_b = (date_col == b_date)
        max_sc = float(sc_num[mask_b].max()) if mask_b.any() else 0.0
        other_sc = sc_num[~mask_b]
        med_other_sc = float(other_sc.median()) if not other_sc.empty else 0.0
        # Scada_Count > 0 ve diğer günlerin gerçek veri taşıması (medyan >= 24 dilim = >= 4 sa):
        # hem Event-only (SCADA=0) hem de küçük sentetik test çerçevelerini korur.
        if 0 < max_sc <= float(max_tail_slices) and med_other_sc >= 24.0:
            drop_dates.add(b_date)
            dropped_info.append({
                "edge": edge,
                "date": b_date.isoformat(),
                "month": b_ym,
                "max_slices": int(round(max_sc)),
                "rows": int(mask_b.sum()),
            })

    if not drop_dates:
        return df_daily, []

    cleaned = df_daily.loc[~date_col.isin(drop_dates)].copy()
    if cleaned.empty:
        return df_daily, []
    return cleaned, dropped_info


def compute_hybrid_turbine_availability(df_daily_sub, df_scada, period_hours_single, run_col=None, plant_name=None,
                                         include_yat_as_downtime: bool = True):
    """
    Her türbin için gerçek çalışma sayacı (`Has_Run_Counter`) olup olmadığına göre
    hibrit emre amadelik (Availability %) hesaplar — UTILITY tanımı (varsayılan):
    YAT / TEİAŞ / harici şebeke dahil TÜM duruşlar emreamadeliği düşürür.
    - Sayaçlı türbinler (örn. Vestas): `Run_Hours / period_hours_t * 100`
      (`External_Grid_Hours` sayaca EKLENMEZ).
    - Sayaçsız türbinler (örn. Gamesa, Siemens, Nordex): satır bazında
      `min(24, Down_Hours + External_Grid_Hours)` toplanıp
      `(1 - toplam / period_hours_t) * 100` (günlük çakışma taşması 24 sa tavanlıdır).
    `include_yat_as_downtime=False` geçilirse eski davranış (YAT hariç: sayaçlıda
    `Run_Hours + External_Grid_Hours`, sayaçsızda yalnızca `Down_Hours`) çalışır.
    Karma OEM'li sahalarda (örn. Kıyıköy: Gamesa + Vestas) tek türbin sayaç kuralını
    tüm sahaya yayarak Gamesa rüzgarsız saatlerini duruş sayma hatasını önler.
    """
    if df_daily_sub is None or df_daily_sub.empty or 'Turbine' not in df_daily_sub.columns:
        return pd.DataFrame(columns=['Turbine', 'Effective_Avail_Hours', 'Availability_Pct', 'Uses_Counter', 'Period_Hours']), 'event_log'

    agg_spec = {'Down_Hours': ('Down_Hours', 'sum')}
    if 'Date' in df_daily_sub.columns:
        agg_spec['_Turb_Days'] = ('Date', lambda s: int(pd.to_datetime(s, errors='coerce').dt.date.nunique()))
    if 'Run_Hours' in df_daily_sub.columns:
        agg_spec['Run_Hours'] = ('Run_Hours', 'sum')
    if 'External_Grid_Hours' in df_daily_sub.columns:
        agg_spec['External_Grid_Hours'] = ('External_Grid_Hours', 'sum')
    if 'Has_Run_Counter' in df_daily_sub.columns:
        agg_spec['Has_Run_Counter'] = ('Has_Run_Counter', 'any')
    if 'Fault_Count' in df_daily_sub.columns:
        agg_spec['Fault_Count'] = ('Fault_Count', 'sum')
    if 'Prod_Clip_MWh' in df_daily_sub.columns:
        agg_spec['Prod_Clip_MWh'] = ('Prod_Clip_MWh', 'sum')
    if 'Theo_MWh_IEC' in df_daily_sub.columns:
        agg_spec['Theo_MWh_IEC'] = ('Theo_MWh_IEC', 'sum')
    elif 'Theo_MWh' in df_daily_sub.columns:
        agg_spec['Theo_MWh'] = ('Theo_MWh', 'sum')

    t_df = df_daily_sub.groupby('Turbine', as_index=False).agg(**agg_spec)
    if 'Run_Hours' not in t_df.columns:
        if run_col and df_scada is not None and not df_scada.empty and 'Turbine' in df_scada.columns and run_col in df_scada.columns:
            from calculators.kpi_metrics import normalize_run_counter_to_seconds as _nrc
            _run_s = pd.Series(_nrc(df_scada[run_col], run_col), index=df_scada.index)
            t_run = _run_s.groupby(df_scada['Turbine']).sum() / 3600.0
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
    p_hrs_fallback = max(1e-6, float(period_hours_single)) if period_hours_single and period_hours_single > 0 else 0.0
    # Türbin bazında eşit olmayan veri kapsama koruması (örn. sonradan devreye alınan türbin):
    # Tüm türbinler aynı kapsanan gün sayısındaysa period_hours_single aynen korunur.
    if '_Turb_Days' in t_df.columns and p_hrs_fallback > 0 and t_df['_Turb_Days'].nunique() > 1:
        t_period_arr = np.maximum(24.0, pd.to_numeric(t_df['_Turb_Days'], errors='coerce').fillna(1.0).to_numpy(dtype=float) * 24.0)
    else:
        t_period_arr = np.full(len(t_df), p_hrs_fallback, dtype=float)
    t_df['Period_Hours'] = t_period_arr

    _theo_agg_col = 'Theo_MWh_IEC' if 'Theo_MWh_IEC' in t_df.columns else ('Theo_MWh' if 'Theo_MWh' in t_df.columns else None)

    uses_counter = []
    for idx_r, row in t_df.iterrows():
        t_code = str(row['Turbine'])
        row_p_hrs = float(row['Period_Hours'])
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
        # SCADA verisi olmayan (Gap_Filled sıfırlı) dönemde sayaç ~0 iken %0.02 göstermemek için
        # gerçek SCADA verisi bulunmayan türbinlerde Event Log emre amadeliğine düş.
        if rc_flag and row_p_hrs > 0 and 'Prod_Clip_MWh' in t_df.columns and _theo_agg_col:
            _p_clip = float(row.get('Prod_Clip_MWh') or 0.0)
            _t_mwh = float(row.get(_theo_agg_col) or 0.0)
            _r_hrs = float(row.get('Run_Hours') or 0.0)
            if _p_clip <= 0.01 and _t_mwh <= 0.01 and _r_hrs <= (0.05 * row_p_hrs):
                rc_flag = False
        uses_counter.append(rc_flag)

    t_df['Uses_Counter'] = uses_counter

    if p_hrs_fallback > 0:
        run_hrs = pd.to_numeric(t_df['Run_Hours'], errors='coerce').fillna(0.0)
        ext_grid_hrs = (
            pd.to_numeric(t_df['External_Grid_Hours'], errors='coerce').fillna(0.0)
            if 'External_Grid_Hours' in t_df.columns
            else 0.0
        )
        p_vec = np.maximum(1e-6, t_period_arr)
        if include_yat_as_downtime:
            # UTILITY: harici şebeke/YAT duruş sayılır (sayaca eklenmez, olaya eklenir).
            avail_from_counter = np.clip((run_hrs / p_vec) * 100.0, 0.0, 100.0)
            if 'Turbine' in df_daily_sub.columns:
                # Günlük çakışma taşmasını önlemek için satır bazında 24 sa tavan.
                _down_r = pd.to_numeric(df_daily_sub['Down_Hours'], errors='coerce').fillna(0.0) if 'Down_Hours' in df_daily_sub.columns else pd.Series(0.0, index=df_daily_sub.index)
                _ext_r = pd.to_numeric(df_daily_sub['External_Grid_Hours'], errors='coerce').fillna(0.0) if 'External_Grid_Hours' in df_daily_sub.columns else pd.Series(0.0, index=df_daily_sub.index)
                _eff_r = np.minimum(24.0, _down_r.to_numpy(dtype=float) + _ext_r.to_numpy(dtype=float))
                _eff_t = pd.Series(_eff_r, index=df_daily_sub.index).groupby(df_daily_sub['Turbine'].astype(str)).sum()
                _eff_down_sum = t_df['Turbine'].astype(str).map(_eff_t).fillna(0.0).to_numpy(dtype=float)
            else:
                _ext_arr = np.full(len(t_df), float(ext_grid_hrs)) if isinstance(ext_grid_hrs, float) else ext_grid_hrs.to_numpy(dtype=float)
                _eff_down_sum = (pd.to_numeric(t_df['Down_Hours'], errors='coerce').fillna(0.0).to_numpy(dtype=float) + _ext_arr) if 'Down_Hours' in t_df.columns else _ext_arr
            avail_from_event = np.clip((1.0 - _eff_down_sum / p_vec) * 100.0, 0.0, 100.0)
        else:
            run_hrs_eff = run_hrs + ext_grid_hrs
            avail_from_counter = np.clip((run_hrs_eff / p_vec) * 100.0, 0.0, 100.0)
            avail_from_event = np.clip((1.0 - (pd.to_numeric(t_df['Down_Hours'], errors='coerce').fillna(0.0) / p_vec)) * 100.0, 0.0, 100.0)
        t_df['Availability_Pct'] = np.where(t_df['Uses_Counter'], avail_from_counter, avail_from_event)
        t_df['Effective_Avail_Hours'] = (t_df['Availability_Pct'] / 100.0) * p_vec
    else:
        # Dönem saati bilinmiyorsa/<=0 ise emre amadelik tanımsızdır; sessizce %100 yazma.
        t_df['Availability_Pct'] = np.nan
        t_df['Effective_Avail_Hours'] = 0.0

    n_counter = int(t_df['Uses_Counter'].sum())
    n_total = len(t_df)
    if n_counter == n_total and n_total > 0:
        src = 'scada_counter'
    elif n_counter == 0:
        src = 'event_log'
    else:
        src = 'hybrid_scada_event'

    return t_df[['Turbine', 'Effective_Avail_Hours', 'Availability_Pct', 'Uses_Counter', 'Period_Hours']], src


def load_clipped_event_window(
    plant_id: str,
    start_date,
    end_date,
    turbines: Optional[Iterable[str]] = None,
    use_density: bool = True,
    df_event: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """Seçili dönem ve türbinler için kırpılmış + majör override'lı olay DataFrame'i döner."""
    from loaders.event_processor import filter_and_clip_event_data
    from services.plant_data_service import apply_density_mode

    src_ev = df_event
    if src_ev is None or getattr(src_ev, "empty", True):
        if not plant_id:
            return pd.DataFrame()
        from config.data_paths import oku_event
        ep = str(oku_event(plant_id))
        if not os.path.exists(ep):
            return pd.DataFrame()
        src_ev = pd.read_parquet(ep)
    if src_ev is None or src_ev.empty:
        return pd.DataFrame()

    ev = apply_density_mode(src_ev.copy(), use_density=use_density)
    if plant_id:
        try:
            from services.major_downtime_service import apply_major_downtime_overrides
            ev = apply_major_downtime_overrides(ev, plant_id)
        except Exception as _ex_m:
            logger.debug("Olay penceresinde majör override atlandı (%s): %s", plant_id, _ex_m)

    clipped = filter_and_clip_event_data(ev, start_date, end_date, df_scada=None, use_density=use_density)
    if clipped.empty:
        return clipped
    if turbines is not None and "Turbine" in clipped.columns:
        t_set = {str(t).strip() for t in turbines if pd.notna(t) and str(t).strip()}
        if t_set:
            clipped = clipped[clipped["Turbine"].astype(str).str.strip().isin(t_set)].reset_index(drop=True)
    return clipped


def compute_plant_kpis(
    plant_id: str,
    df_daily_sub: pd.DataFrame,
    requested_days: Optional[int] = None,
    use_density: bool = True,
    df_scada: Optional[pd.DataFrame] = None,
    df_event: Optional[pd.DataFrame] = None,
    capacity_mw_override: Optional[float] = None,
    strip_boundary_tails: bool = True,
) -> Dict[str, Any]:
    """Bir santral (veya seçili türbin alt kümesi) için SSOT KPI sözlüğü üretir."""

    dropped_tail_days: List[Dict[str, Any]] = []
    if strip_boundary_tails and df_daily_sub is not None and not df_daily_sub.empty:
        df_daily_sub, dropped_tail_days = strip_boundary_tail_days(df_daily_sub)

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
            "net_prod_mwh": 0.0,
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
            "external_grid_hours": 0.0,
            "eff_avail_hours": 0.0,
            "total_possible_farm_hours": 0.0,
            "total_possible_mw_hours": 0.0,
            "availability_pct": 0.0,
            "availability_source": "event_log",
            "cf_pct": 0.0,
            "wind_mean": 0.0,
            "missing_power_slices": 0,
            "missing_power_days": 0,
            "loss_source": "scada_slice",
            "dropped_tail_days": dropped_tail_days,
            "sanity_issues": [],
        }

    dt_ser = pd.to_datetime(df_daily_sub["Date"], errors="coerce")
    covered_days = max(1, int(dt_ser.dt.date.nunique()))
    req_days = int(requested_days) if requested_days and requested_days > 0 else covered_days
    period_hours = float(covered_days * 24.0)

    turbs = sorted(df_daily_sub["Turbine"].dropna().astype(str).unique().tolist()) if "Turbine" in df_daily_sub.columns else []
    turbine_count = max(1, len(turbs))
    cap_mw = float(capacity_mw_override) if (capacity_mw_override and capacity_mw_override > 0) else get_plant_capacity_mw(plant_id, turbines=turbs if turbs else None)

    net_prod_mwh = _safe_sum(df_daily_sub, "Prod_MWh")
    gross_prod_mwh = _safe_sum(df_daily_sub, "Prod_Clip_MWh") if "Prod_Clip_MWh" in df_daily_sub.columns else net_prod_mwh
    # Standart KPI üretimi: Türbin brüt üretimi (P >= 0, Waterfall ile birebir uyumlu)
    prod_mwh = gross_prod_mwh
    internal_cons_mwh = (
        _safe_sum(df_daily_sub, "Internal_Cons_MWh")
        if "Internal_Cons_MWh" in df_daily_sub.columns
        else max(0.0, gross_prod_mwh - net_prod_mwh)
    )
    down_hours = _safe_sum(df_daily_sub, "Down_Hours")
    external_grid_hours = _safe_sum(df_daily_sub, "External_Grid_Hours")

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
    raw_maj_mwh = 0.0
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
                    df_maj = df_maj[df_maj["Türbin"].astype(str).isin(_tset)].copy()
                if "Is_Derate" in df_maj.columns:
                    df_maj = df_maj[~df_maj["Is_Derate"].map(_coerce_safe_bool).astype(bool)].copy()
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

    # SCADA verisi olmayan dönem (örn. Gap_Filled 0 kW + Event Log + Open-Meteo):
    # daily_summary kayıpları 0 döndüğünde kendi Event Log + Open-Meteo hesabımızdan doldur (ham Lost kWh asla kullanılmaz).
    loss_source = "scada_slice"
    if prod_mwh <= 0.01 and theo_mwh <= 0.01 and down_loss_mwh <= 0.01 and (down_hours > 0 or external_grid_hours > 0 or raw_maj_mwh > 0):
        _d_min_fb = dt_ser.dropna().min()
        _d_max_fb = dt_ser.dropna().max()
        if pd.notna(_d_min_fb) and pd.notna(_d_max_fb):
            _ev_clip = load_clipped_event_window(
                plant_id,
                _d_min_fb.date(),
                _d_max_fb.date(),
                turbines=turbs if turbs else None,
                use_density=use_density,
                df_event=df_event,
            )
            _lcol = resolve_calculated_event_loss_col(_ev_clip, use_density=use_density)
            if _lcol and not _ev_clip.empty:
                _is_yat = classify_external_grid_events(_ev_clip)
                _ev_faults = _ev_clip.loc[~_is_yat]
                _ev_yat = _ev_clip.loc[_is_yat]
                _fault_mwh = float(pd.to_numeric(_ev_faults[_lcol], errors="coerce").fillna(0.0).sum() / 1000.0)
                _yat_mwh = float(pd.to_numeric(_ev_yat[_lcol], errors="coerce").fillna(0.0).sum() / 1000.0)
                if _fault_mwh > 0.01 or _yat_mwh > 0.01:
                    down_loss_mwh = _fault_mwh
                    event_down_loss_mwh = _fault_mwh
                    major_down_loss_mwh = min(event_down_loss_mwh, max(0.0, raw_maj_mwh))
                    routine_down_loss_mwh = max(0.0, event_down_loss_mwh - major_down_loss_mwh)
                    if curtail_down_loss_mwh <= 0.01 and _yat_mwh > 0.01:
                        curtail_down_loss_mwh = _yat_mwh
                        curtail_loss_mwh = _yat_mwh
                    loss_source = "event_open_meteo"

    oem_poss_mwh = _safe_sum(df_daily_sub, "OEM_Poss_MWh")
    wind_mean = _safe_mean(df_daily_sub, "Wind_Mean")

    # Ortak Hibrit Emre Amadelik
    run_col = (
        resolve_run_counter_col(df_scada.columns)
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
    if not t_avail_df.empty and "Period_Hours" in t_avail_df.columns and float(t_avail_df["Period_Hours"].sum()) > 0:
        total_possible_farm_hours = float(t_avail_df["Period_Hours"].sum())
    else:
        total_possible_farm_hours = period_hours * turbine_count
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
            eff_avail_hours = _safe_sum(df_daily_sub, "Run_Hours") + _safe_sum(
                df_daily_sub, "External_Grid_Hours"
            )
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

    # Türbin bazında eşit olmayan kapsama varsa CF paydası da türbin-MW-saat toplamından hesaplanır
    if (
        not t_avail_df.empty
        and "Period_Hours" in t_avail_df.columns
        and t_avail_df["Period_Hours"].nunique() > 1
        and not capacity_mw_override
    ):
        _meta_cf = get_all_turbine_metadata()
        _t_mw_hrs = 0.0
        _all_mw_ok = True
        for _, _tr_cf in t_avail_df.iterrows():
            _tmw = get_turbine_rated_mw(plant_id, str(_tr_cf["Turbine"]), turbine_meta_all=_meta_cf)
            if _tmw <= 0:
                _all_mw_ok = False
                break
            _t_mw_hrs += _tmw * float(_tr_cf["Period_Hours"])
        denom = _t_mw_hrs if (_all_mw_ok and _t_mw_hrs > 0) else (cap_mw * period_hours)
    else:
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
        "net_prod_mwh": net_prod_mwh,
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
        "loss_source": loss_source,
        "net_loss_mwh": net_loss_mwh,
        "oem_poss_mwh": oem_poss_mwh,
        "down_hours": down_hours,
        "external_grid_hours": external_grid_hours,
        "eff_avail_hours": eff_avail_hours,
        "total_possible_farm_hours": total_possible_farm_hours,
        "total_possible_mw_hours": denom,
        "availability_pct": availability_pct,
        "availability_source": availability_source,
        "cf_pct": cf_pct,
        "wind_mean": wind_mean,
        "dropped_tail_days": dropped_tail_days,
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
    strip_boundary_tails: bool = True,
) -> pd.DataFrame:
    """Türbin bazlı SSOT KPI tablosu (Brüt Prod_Clip_MWh, türbin gerçek covered_days*24, hibrit Availability)."""

    if strip_boundary_tails and df_daily_sub is not None and not df_daily_sub.empty:
        df_daily_sub, _ = strip_boundary_tail_days(df_daily_sub)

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
    eff_h_map = dict(zip(t_avail_df["Turbine"], t_avail_df["Effective_Avail_Hours"])) if not t_avail_df.empty else {}
    per_h_map = dict(zip(t_avail_df["Turbine"], t_avail_df["Period_Hours"])) if (not t_avail_df.empty and "Period_Hours" in t_avail_df.columns) else {}
    meta_all = get_all_turbine_metadata()

    c_down = _pick_col(df_daily_sub, "Down_Loss_MWh_IEC", "Down_Loss_MWh_Standart", use_density, "Down_Loss_MWh")

    rows: List[Dict[str, Any]] = []
    for t_code, grp in df_daily_sub.groupby("Turbine", sort=False):
        t_str = str(t_code).strip()
        net_mwh = _safe_sum(grp, "Prod_MWh")
        gross_mwh = _safe_sum(grp, "Prod_Clip_MWh") if "Prod_Clip_MWh" in grp.columns else net_mwh
        prod_mwh = gross_mwh
        mean_wind = _safe_mean(grp, "Wind_Mean")
        down_hours = _safe_sum(grp, "Down_Hours")
        down_loss_mwh = _safe_sum(grp, c_down) if c_down else 0.0
        fault_cnt = int(_safe_sum(grp, "Fault_Count"))
        rated_mw = get_turbine_rated_mw(plant_id, t_str, turbine_meta_all=meta_all, pc_mapping=pc_mapping, pc_curves=pc_curves)
        t_period_h = float(per_h_map.get(t_code, period_hours))
        t_cov_days = max(1, int(round(t_period_h / 24.0)))
        avail_pct = float(avail_map.get(t_code, max(0.0, min(100.0, (1.0 - down_hours / max(1e-6, t_period_h)) * 100.0))))
        eff_avail_h = float(eff_h_map.get(t_code, (avail_pct / 100.0) * t_period_h))
        denom = rated_mw * t_period_h
        cf_pct = max(0.0, min(100.0, (prod_mwh / denom) * 100.0)) if denom > 0 else 0.0

        rows.append({
            "Turbine": t_str,
            "Production_MWh": prod_mwh,
            "Gross_Production_MWh": gross_mwh,
            "Down_Loss_MWh": down_loss_mwh,
            "Downtime_Hours": down_hours,
            "Effective_Avail_Hours": eff_avail_h,
            "Period_Hours": t_period_h,
            "Availability_Pct": avail_pct,
            "Capacity_Factor_Pct": cf_pct,
            "Mean_Wind": mean_wind,
            "Fault_Count": fault_cnt,
            "Rated_MW": rated_mw,
            "Covered_Days": t_cov_days,
        })
    return pd.DataFrame(rows)


def compute_monthly_kpis(
    plant_id: str,
    df_daily_sub: pd.DataFrame,
    capacity_mw: Optional[float] = None,
    df_scada: Optional[pd.DataFrame] = None,
    strip_boundary_tails: bool = True,
) -> pd.DataFrame:
    """Aylık SSOT tablosu — her ay için compute_hybrid_turbine_availability() ve Brüt Prod_Clip_MWh kullanır."""

    if strip_boundary_tails and df_daily_sub is not None and not df_daily_sub.empty:
        df_daily_sub, _ = strip_boundary_tail_days(df_daily_sub)

    if df_daily_sub is None or df_daily_sub.empty:
        return pd.DataFrame()

    df_sub = df_daily_sub.copy()
    df_sub["Month_Str"] = pd.to_datetime(df_sub["Date"], errors="coerce").dt.strftime("%Y-%m")
    turbs = sorted(df_sub["Turbine"].dropna().astype(str).unique().tolist()) if "Turbine" in df_sub.columns else []
    n_t = max(1, len(turbs))
    cap_mw = float(capacity_mw) if (capacity_mw and capacity_mw > 0) else get_plant_capacity_mw(plant_id, turbines=turbs if turbs else None)
    # Ayın aktif türbin kümesine göre rated toplamı (devreye alma/kısmi aylar
    # için global payda yerine ayın kendi MW-saat paydası kullanılır).
    _rated_all = {}
    try:
        _meta_all_m = get_all_turbine_metadata()
        for _tt in turbs:
            _rated_all[_tt] = float(get_turbine_rated_mw(plant_id, _tt, turbine_meta_all=_meta_all_m) or 0.0)
    except Exception:
        _rated_all = {}

    rows: List[Dict[str, Any]] = []
    for m_str, m_df in df_sub.groupby("Month_Str", sort=True):
        m_days = max(1, int(pd.to_datetime(m_df["Date"], errors="coerce").dt.date.nunique()))
        m_hours = float(m_days * 24.0)
        m_turbs_list = sorted(m_df["Turbine"].dropna().astype(str).unique().tolist()) if "Turbine" in m_df.columns else list(turbs)
        _m_known = [_rated_all.get(_t, 0.0) or 0.0 for _t in m_turbs_list]
        if _m_known and all(_v > 0 for _v in _m_known):
            m_cap_mw = float(sum(_m_known))
        elif _m_known and any(_v > 0 for _v in _m_known):
            _eq = cap_mw / max(1, n_t)
            m_cap_mw = float(sum(_v if _v > 0 else _eq for _v in _m_known))
        else:
            m_cap_mw = float(cap_mw)
        m_prod = _safe_sum(m_df, "Prod_Clip_MWh") if "Prod_Clip_MWh" in m_df.columns else _safe_sum(m_df, "Prod_MWh")
        m_wind = _safe_mean(m_df, "Wind_Mean")
        m_cf = max(0.0, min(100.0, (m_prod / (m_cap_mw * m_hours)) * 100.0)) if (m_cap_mw * m_hours) > 0 else 0.0

        t_av, _ = compute_hybrid_turbine_availability(
            m_df,
            df_scada if df_scada is not None else pd.DataFrame(),
            m_hours,
            plant_name=plant_id,
        )
        m_turbs = max(1, int(m_df["Turbine"].nunique())) if "Turbine" in m_df.columns else n_t
        m_poss_farm_h = float(t_av["Period_Hours"].sum()) if (not t_av.empty and "Period_Hours" in t_av.columns and float(t_av["Period_Hours"].sum()) > 0) else float(m_turbs * m_hours)
        if not t_av.empty and m_poss_farm_h > 0:
            m_eff_avail_h = float(t_av["Effective_Avail_Hours"].sum())
            m_avail = max(0.0, min(100.0, (m_eff_avail_h / m_poss_farm_h) * 100.0))
        else:
            m_down = _safe_sum(m_df, "Down_Hours")
            m_avail = max(0.0, min(100.0, (1.0 - m_down / max(1e-6, m_poss_farm_h)) * 100.0))
            m_eff_avail_h = (m_avail / 100.0) * m_poss_farm_h

        m_missing_pw = int(_safe_sum(m_df, "Missing_Power_Count")) if "Missing_Power_Count" in m_df.columns else 0
        m_scada_cnt = int(_safe_sum(m_df, "Scada_Count")) if "Scada_Count" in m_df.columns else 0
        _exp_slices = max(1, m_days * m_turbs * 144)
        # Tekil 10-dk boşluklar (örn. ayda %0.01) tüm ayı hatalı sarıya boyamasın;
        # yalnızca anlamlı (> %5) eksik veri varsa sarı uyarı işareti yakılır.
        has_missing_data = bool(
            (m_missing_pw > int(0.05 * _exp_slices))
            or ("Scada_Count" in m_df.columns and m_scada_cnt < int(0.90 * _exp_slices))
            or (m_prod <= 0.0 and m_hours >= 24.0)
        )

        rows.append({
            "Month_Str": m_str,
            "Hours": m_hours,
            "Capacity_MW": round(m_cap_mw, 2),
            "Turbine_Count": m_turbs,
            "Effective_Avail_Hours": m_eff_avail_h,
            "Possible_Farm_Hours": m_poss_farm_h,
            "Possible_MW_Hours": m_cap_mw * m_hours,
            "Wind_Mean": m_wind,
            "Prod_MWh": m_prod,
            "Capacity_Factor_Pct": m_cf,
            "Availability_Pct": m_avail,
            "Has_Missing_Data": has_missing_data,
        })
    return pd.DataFrame(rows)


def _short_plant_label(plant_id: str) -> str:
    import re as _re
    s = _re.sub(r"^\d+\s*-\s*", "", str(plant_id or "")).strip()
    return _re.sub(r"\s*(WPP|RES|HPP|HES)$", "", s, flags=_re.IGNORECASE).strip() or str(plant_id)


def flag_incomplete_plant_coverage(
    per_plant_ranges: Optional[List[Dict[str, Any]]],
    requested_days: Optional[int],
) -> List[Dict[str, Any]]:
    """Seçili aralıkta eksik günlü santralleri bayraklar (dinamik filo bildirimi).

    `compute_fleet_kpis` çıktısındaki `per_plant_ranges` girdisini alır; tam
    kapsamlı santralleri atlayıp eksikleri kapsama yüzdesine göre sıralı döndürür.
    Saf fonksiyondur (hesap değiştirmez, yalnızca raporlar).
    """
    try:
        req = int(requested_days or 0)
    except (TypeError, ValueError):
        req = 0
    if req <= 0:
        return []
    flags: List[Dict[str, Any]] = []
    for r in per_plant_ranges or []:
        if not isinstance(r, dict):
            continue
        try:
            cov = int(r.get("covered_days") or 0)
        except (TypeError, ValueError):
            continue
        if cov >= req:
            continue
        missing = req - cov
        flags.append({
            "plant_id": r.get("plant_id"),
            "plant_short": r.get("plant_short") or r.get("plant_id"),
            "covered_days": cov,
            "requested_days": req,
            "missing_days": missing,
            "coverage_pct": round((cov / req) * 100.0, 1),
        })
    flags.sort(key=lambda f: (f["coverage_pct"], str(f["plant_short"] or "")))
    return flags


def compute_fleet_kpis(
    plant_daily_map: Dict[str, pd.DataFrame],
    requested_days: Optional[int] = None,
    use_density: bool = True,
    plant_event_map: Optional[Dict[str, pd.DataFrame]] = None,
    strip_boundary_tails: bool = True,
) -> Dict[str, Any]:
    """Çoklu santral (Filo) SSOT KPI motoru.

    Her santrali kendi `plant_id`, OEM metadatası, majör hasar kayıtları ve gerçek
    `covered_days` süresiyle `compute_plant_kpis()` üzerinden hesaplar; ardından:
    - Kapasite Faktörü: MW-saat ağırlıklı (`Σ Prod_p / Σ(Cap_p * Hours_p)`)
    - Utility Availability: Türbin-saat ağırlıklı (`Σ EffAvailH_p / Σ(Turbs_p * Hours_p)`)
    - Majör Hasar & Arıza Kaybı: Tüm santrallerin bireysel toplamı (hiçbir santral atlanmaz)
    - Ort. Rüzgar: Türbin-saat ağırlıklı
    """
    per_plant: List[Dict[str, Any]] = []
    per_plant_ranges: List[Dict[str, Any]] = []
    dropped_tails_all: List[Dict[str, Any]] = []
    ev_map = plant_event_map or {}

    for pid, df_p in (plant_daily_map or {}).items():
        if df_p is None or df_p.empty:
            continue
        k = compute_plant_kpis(
            pid,
            df_p,
            requested_days=requested_days,
            use_density=use_density,
            df_event=ev_map.get(pid),
            strip_boundary_tails=strip_boundary_tails,
        )
        if k.get("dropped_tail_days"):
            for item in k["dropped_tail_days"]:
                dropped_tails_all.append(dict(item, plant_id=pid, plant_short=_short_plant_label(pid)))
        if k["covered_days"] <= 0 and k["prod_mwh"] <= 0 and k["theo_mwh"] <= 0:
            continue

        # Temizlenmiş tarih aralığını kaydet
        df_clean = df_p
        if strip_boundary_tails:
            df_clean, _ = strip_boundary_tail_days(df_p)
        dt_s = pd.to_datetime(df_clean["Date"], errors="coerce").dropna() if "Date" in df_clean.columns else pd.Series(dtype="datetime64[ns]")
        d_min = dt_s.min().date() if not dt_s.empty else None
        d_max = dt_s.max().date() if not dt_s.empty else None
        per_plant.append(k)
        per_plant_ranges.append({
            "plant_id": pid,
            "plant_short": _short_plant_label(pid),
            "min_date": d_min,
            "max_date": d_max,
            "covered_days": int(k["covered_days"]),
            "capacity_mw": float(k["capacity_mw"]),
            "turbine_count": int(k["turbine_count"]),
        })

    if not per_plant:
        empty = compute_plant_kpis("", pd.DataFrame(), requested_days=requested_days, use_density=use_density)
        empty.update({
            "plant_count": 0,
            "mw_weighted_availability_pct": 0.0,
            "per_plant_kpis": [],
            "coverage_summary": {
                "min_covered_days": 0,
                "max_covered_days": 0,
                "has_unequal_coverage": False,
                "common_start_date": None,
                "common_end_date": None,
                "per_plant_ranges": [],
            },
            "dropped_tail_days": dropped_tails_all,
        })
        return empty

    def _fsum(key: str) -> float:
        return float(sum(float(p.get(key) or 0.0) for p in per_plant))

    def _isum(key: str) -> int:
        return int(sum(int(p.get(key) or 0) for p in per_plant))

    prod_mwh = _fsum("prod_mwh")
    net_prod_mwh = _fsum("net_prod_mwh")
    gross_prod_mwh = _fsum("gross_prod_mwh")
    internal_cons_mwh = _fsum("internal_cons_mwh")
    theo_mwh = _fsum("theo_mwh")
    down_loss_mwh = _fsum("down_loss_mwh")
    major_down_loss_mwh = _fsum("major_down_loss_mwh")
    major_down_hours = _fsum("major_down_hours")
    major_down_count = _isum("major_down_count")
    routine_down_loss_mwh = _fsum("routine_down_loss_mwh")
    event_down_loss_mwh = _fsum("event_down_loss_mwh")
    micro_down_loss_mwh = _fsum("micro_down_loss_mwh")
    curtail_loss_mwh = _fsum("curtail_loss_mwh")
    curtail_down_loss_mwh = _fsum("curtail_down_loss_mwh")
    curtail_derate_loss_mwh = _fsum("curtail_derate_loss_mwh")
    derate_loss_mwh = _fsum("derate_loss_mwh")
    underperf_loss_mwh = _fsum("underperf_loss_mwh")
    overperf_mwh = _fsum("overperf_mwh")
    oem_poss_mwh = _fsum("oem_poss_mwh")
    down_hours = _fsum("down_hours")
    external_grid_hours = _fsum("external_grid_hours")
    eff_avail_hours = _fsum("eff_avail_hours")

    tot_cap_mw = round(_fsum("capacity_mw"), 4)
    tot_turbs = _isum("turbine_count")
    tot_mw_hours = float(sum(
        float(p.get("total_possible_mw_hours") or (float(p.get("capacity_mw") or 0.0) * float(p.get("period_hours") or 0.0)))
        for p in per_plant
    ))
    tot_farm_hours = float(sum(
        float(p.get("total_possible_farm_hours") or (int(p.get("turbine_count") or 0) * float(p.get("period_hours") or 0.0)))
        for p in per_plant
    ))

    cf_pct = max(0.0, min(100.0, (prod_mwh / tot_mw_hours) * 100.0)) if tot_mw_hours > 0 else 0.0
    availability_pct = max(0.0, min(100.0, (eff_avail_hours / tot_farm_hours) * 100.0)) if tot_farm_hours > 0 else 0.0
    mw_avail_num = float(sum(
        (float(p.get("availability_pct") or 0.0) / 100.0)
        * float(p.get("total_possible_mw_hours") or (float(p.get("capacity_mw") or 0.0) * float(p.get("period_hours") or 0.0)))
        for p in per_plant
    ))
    mw_weighted_avail_pct = max(0.0, min(100.0, (mw_avail_num / tot_mw_hours) * 100.0)) if tot_mw_hours > 0 else 0.0

    # Türbin-saat ağırlıklı rüzgar ortalaması
    wind_num = 0.0
    wind_den = 0.0
    for p in per_plant:
        w = float(p.get("wind_mean") or 0.0)
        if w > 0:
            wt = float(p.get("total_possible_farm_hours") or (int(p.get("turbine_count") or 0) * float(p.get("period_hours") or 0.0)))
            wind_num += w * wt
            wind_den += wt
    wind_mean = (wind_num / wind_den) if wind_den > 0 else 0.0

    av_sources = {str(p.get("availability_source") or "event_log") for p in per_plant}
    if av_sources == {"scada_counter"}:
        availability_source = "scada_counter"
    elif av_sources == {"event_log"}:
        availability_source = "event_log"
    elif av_sources == {"active_power_fallback"}:
        availability_source = "active_power_fallback"
    else:
        availability_source = "hybrid_scada_event"

    days_list = [int(p["covered_days"]) for p in per_plant if int(p["covered_days"]) > 0]
    min_cov_days = min(days_list) if days_list else 0
    max_cov_days = max(days_list) if days_list else 0
    valid_mins = [r["min_date"] for r in per_plant_ranges if r["min_date"] is not None]
    valid_maxs = [r["max_date"] for r in per_plant_ranges if r["max_date"] is not None]
    common_start = max(valid_mins) if valid_mins else None
    common_end = min(valid_maxs) if valid_maxs else None
    if common_start and common_end and common_start > common_end:
        common_start, common_end = None, None

    eff_period_hours = (tot_mw_hours / tot_cap_mw) if tot_cap_mw > 0 else float(max_cov_days * 24.0)
    total_loss_mwh = down_loss_mwh + curtail_loss_mwh + derate_loss_mwh + underperf_loss_mwh
    net_loss_mwh = max(0.0, total_loss_mwh - overperf_mwh)

    result = {
        "plant_id": "FLEET",
        "plant_count": len(per_plant),
        "capacity_mw": tot_cap_mw,
        "turbine_count": tot_turbs,
        "covered_days": max_cov_days,
        "requested_days": int(requested_days or max_cov_days),
        "period_hours": eff_period_hours,
        "prod_mwh": prod_mwh,
        "net_prod_mwh": net_prod_mwh,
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
        "net_loss_mwh": net_loss_mwh,
        "oem_poss_mwh": oem_poss_mwh,
        "down_hours": down_hours,
        "external_grid_hours": external_grid_hours,
        "eff_avail_hours": eff_avail_hours,
        "total_possible_farm_hours": tot_farm_hours,
        "total_possible_mw_hours": tot_mw_hours,
        "availability_pct": availability_pct,
        "mw_weighted_availability_pct": mw_weighted_avail_pct,
        "availability_source": availability_source,
        "cf_pct": cf_pct,
        "wind_mean": wind_mean,
        "missing_power_slices": _isum("missing_power_slices"),
        "missing_power_days": max((int(p.get("missing_power_days") or 0) for p in per_plant), default=0),
        "loss_source": "scada_slice",
        "per_plant_kpis": per_plant,
        "coverage_summary": {
            "min_covered_days": min_cov_days,
            "max_covered_days": max_cov_days,
            "has_unequal_coverage": bool(len(days_list) >= 2 and min_cov_days != max_cov_days),
            "common_start_date": common_start,
            "common_end_date": common_end,
            "per_plant_ranges": per_plant_ranges,
        },
        "dropped_tail_days": dropped_tails_all,
    }
    result["sanity_issues"] = evaluate_kpi_sanity(result)
    return result


def compute_fleet_monthly_kpis(
    plant_daily_map: Dict[str, pd.DataFrame],
    strip_boundary_tails: bool = True,
) -> pd.DataFrame:
    """Çoklu santral (Filo) aylık SSOT tablosu.

    Her ay için yalnızca o ayda verisi bulunan santrallerin aktif kapasitesini,
    gerçek saatlerini ve türbin sayılarını paydaya koyar.
    """
    plant_monthly_frames: List[pd.DataFrame] = []
    for pid, df_p in (plant_daily_map or {}).items():
        if df_p is None or df_p.empty:
            continue
        m_df = compute_monthly_kpis(pid, df_p, strip_boundary_tails=strip_boundary_tails)
        if not m_df.empty:
            m_df = m_df.copy()
            m_df["Plant_ID"] = pid
            plant_monthly_frames.append(m_df)

    if not plant_monthly_frames:
        return pd.DataFrame()

    all_m = pd.concat(plant_monthly_frames, ignore_index=True)
    rows: List[Dict[str, Any]] = []
    for m_str, grp in all_m.groupby("Month_Str", sort=True):
        m_prod = float(grp["Prod_MWh"].sum())
        m_cap_active = float(grp["Capacity_MW"].sum())
        m_mw_hours = float(grp["Possible_MW_Hours"].sum())
        m_eff_avail_h = float(grp["Effective_Avail_Hours"].sum())
        m_poss_farm_h = float(grp["Possible_Farm_Hours"].sum())
        m_hours_disp = float(grp["Hours"].max())
        m_cf = max(0.0, min(100.0, (m_prod / m_mw_hours) * 100.0)) if m_mw_hours > 0 else 0.0
        m_avail = max(0.0, min(100.0, (m_eff_avail_h / m_poss_farm_h) * 100.0)) if m_poss_farm_h > 0 else 0.0

        w_valid = grp[grp["Wind_Mean"] > 0]
        if not w_valid.empty and float(w_valid["Possible_Farm_Hours"].sum()) > 0:
            m_wind = float((w_valid["Wind_Mean"] * w_valid["Possible_Farm_Hours"]).sum() / w_valid["Possible_Farm_Hours"].sum())
        else:
            m_wind = float(grp["Wind_Mean"].mean()) if not grp.empty else 0.0

        rows.append({
            "Month_Str": m_str,
            "Hours": m_hours_disp,
            "Capacity_MW": round(m_cap_active, 2),
            "Active_Plants": int(grp["Plant_ID"].nunique()),
            "Turbine_Count": int(grp["Turbine_Count"].sum()),
            "Wind_Mean": m_wind,
            "Prod_MWh": m_prod,
            "Capacity_Factor_Pct": m_cf,
            "Availability_Pct": m_avail,
            "Has_Missing_Data": bool(grp["Has_Missing_Data"].any()),
        })
    return pd.DataFrame(rows)


def compute_fleet_turbine_kpis(
    plant_daily_map: Dict[str, pd.DataFrame],
    use_density: bool = True,
    pc_mapping_all: Optional[Dict[str, Any]] = None,
    pc_curves: Optional[Dict[str, Any]] = None,
    strip_boundary_tails: bool = True,
) -> pd.DataFrame:
    """Çoklu santral (Filo) türbin bazlı SSOT KPI tablosu.

    Her türbinin `Rated_MW`, `Capacity_Factor_Pct`, `Availability_Pct` ve `Model`
    değerlerini kendi santralinin metadatası ve kendi kapsanan gün sayısıyla üretir.
    """
    meta_all = get_all_turbine_metadata()
    frames: List[pd.DataFrame] = []
    for pid, df_p in (plant_daily_map or {}).items():
        if df_p is None or df_p.empty:
            continue
        t_df = compute_turbine_kpis(
            pid,
            df_p,
            use_density=use_density,
            pc_mapping=pc_mapping_all,
            pc_curves=pc_curves,
            strip_boundary_tails=strip_boundary_tails,
        )
        if t_df.empty:
            continue
        sp = _short_plant_label(pid)
        pmeta = (meta_all or {}).get(pid, {}) or {}
        models: List[str] = []
        for tc in t_df["Turbine"].astype(str):
            try:
                from loaders.metadata_loader import resolve_turbine_meta
                m_entry = resolve_turbine_meta(pmeta, tc) or {}
                models.append(str(m_entry.get("model") or "").strip())
            except Exception:
                models.append("")
        t_df = t_df.copy()
        t_df["Plant_ID"] = pid
        t_df["Plant_Short"] = sp
        t_df["Raw_Turbine"] = t_df["Turbine"].astype(str)
        t_df["Turbine"] = sp + " - " + t_df["Raw_Turbine"]
        t_df["Model"] = models
        frames.append(t_df)

    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def classify_external_grid_events(df_event: Optional[pd.DataFrame]) -> np.ndarray:
    """Yalnızca gerçek YAT / RCS / TEİAŞ talimatı duruş olaylarını işaretleyen boolean maske.

    `loaders/daily_summary_builder.py` ile birebir aynı kanonik kuralı
    (`domain.enums.is_yat_dispatch_event_mask`) kullanır; `Utility` altındaki
    şebeke gerilim/frekans ve diğer arıza olayları False döner (Toplam Duruş'ta kalır).
    """
    from domain.enums import is_yat_dispatch_event_mask
    return is_yat_dispatch_event_mask(df_event)


def filter_external_grid_events(
    df_event: Optional[pd.DataFrame],
    include_external_grid: bool = False,
    loss_col: Optional[str] = None,
    dur_col: str = "Duration (Min)",
) -> tuple[pd.DataFrame, Dict[str, Any]]:
    """YAT / Şebeke (`EXTERNAL_GRID_CATEGORIES`) olaylarını isteğe bağlı olarak ayırır.

    Args:
        df_event: Kırpılmış olay DataFrame'i.
        include_external_grid: False ise harici şebeke olayları hariç tutulur.
        loss_col: İstatistik için hesaplanan kayıp kolonu (yoksa otomatik çözülür).
        dur_col: Dakika cinsinden süre kolonu.

    Returns:
        (filtered_df, stats) — `stats` hariç tutulan (veya dahil edilen) şebeke olaylarının
        `grid_count`, `grid_hours`, `grid_loss_mwh` özetini içerir.
    """
    if df_event is None or getattr(df_event, "empty", True):
        return pd.DataFrame() if df_event is None else df_event, {
            "grid_count": 0,
            "grid_hours": 0.0,
            "grid_loss_mwh": 0.0,
        }

    is_grid = classify_external_grid_events(df_event)
    grid_count = int(is_grid.sum())
    if grid_count > 0:
        grid_slice = df_event.loc[is_grid]
        grid_hours = (
            float(pd.to_numeric(grid_slice[dur_col], errors="coerce").fillna(0.0).sum() / 60.0)
            if dur_col in grid_slice.columns
            else 0.0
        )
        _lcol = loss_col or resolve_calculated_event_loss_col(df_event)
        grid_loss_mwh = (
            float(pd.to_numeric(grid_slice[_lcol], errors="coerce").fillna(0.0).sum() / 1000.0)
            if (_lcol and _lcol in grid_slice.columns)
            else 0.0
        )
    else:
        grid_hours = 0.0
        grid_loss_mwh = 0.0

    stats = {
        "grid_count": grid_count,
        "grid_hours": round(grid_hours, 2),
        "grid_loss_mwh": round(grid_loss_mwh, 2),
    }
    if include_external_grid or grid_count == 0:
        return df_event, stats
    return df_event.loc[~is_grid].reset_index(drop=True), stats
