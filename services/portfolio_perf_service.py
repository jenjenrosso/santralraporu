"""
Tüm Portföy Türbin Bazlı Performans Servisi (Ultra Hafif — Yalnızca daily_summary.parquet).
Borusan EnBW Enerji — Santral İşletme & Analiz Platformu

4 GB RAM Güvenliği:
- 10 santralin ağır 10 dakikalık scada.parquet dosyalarına DOKUNMAZ.
- Yalnızca her santralin ~50-150 KB boyutundaki `daily_summary.parquet` dosyasını okur
  (toplam < 3 MB RAM, < 0.2 sn).
"""
from __future__ import annotations

import datetime
import os
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pandas as pd
from infrastructure.cache import safe_cache_data

_SHORT_PLANT_LABELS: Dict[str, str] = {
    "1 - Balabanli WPP": "Balabanlı",
    "2 - Bandirma WPP": "Bandırma",
    "3 - Fuat WPP": "Fuat",
    "4 - Harmanlik WPP": "Harmanlık",
    "5 - Kartaldagi WPP": "Kartaldağı",
    "6 - Kiyikoy WPP": "Kıyıköy",
    "7 - Koru WPP": "Koru",
    "8 - Mut WPP": "Mut",
    "9 - Saros WPP": "Saros",
    "10 - Pelit WPP": "Pelit",
    "Aksu HPP": "Aksu",
    "Yedigol HPP": "Yedigöl",
}


def short_plant_name(plant_id: str) -> str:
    pid = str(plant_id or "").strip()
    if pid in _SHORT_PLANT_LABELS:
        return _SHORT_PLANT_LABELS[pid]
    # "11 - Ornek WPP" -> "Ornek"
    clean = pid.split(" - ", 1)[-1]
    for suf in (" WPP", " HPP", " SPP", " RES", " HES", " GES"):
        if clean.endswith(suf):
            clean = clean[: -len(suf)]
    return clean.strip() or pid


def _discover_daily_summaries() -> List[Tuple[str, str, float]]:
    base = Path("data") / "santraller"
    if not base.exists():
        return []
    from views.components.fleet_mode_loader import _is_excluded_plant_dir
    found: List[Tuple[str, str, float]] = []
    for p_dir in sorted(base.iterdir()):
        if not p_dir.is_dir() or _is_excluded_plant_dir(p_dir.name):
            continue
        ds = p_dir / "daily_summary.parquet"
        if ds.exists():
            try:
                mt = ds.stat().st_mtime
            except OSError:
                mt = 0.0
            found.append((p_dir.name, str(ds), mt))
    return found


def _resolve_rated_mw(
    plant_id: str,
    t_code: str,
    pc_mapping_all: Dict[str, Any],
    pc_curves: Dict[str, Any],
    turbine_meta_all: Dict[str, Any],
    default_mw: float = 3.45,
) -> float:
    pmap = (pc_mapping_all or {}).get(plant_id, {}) or {}
    cname = pmap.get(t_code)
    if cname and pc_curves and cname in pc_curves:
        df_c = pc_curves[cname]
        if hasattr(df_c, "columns") and len(df_c.columns) > 1:
            try:
                val = float(df_c[df_c.columns[1]].max()) / 1000.0
                if val > 0:
                    return val
            except Exception:
                pass
    pmeta = (turbine_meta_all or {}).get(plant_id, {}) or {}
    from loaders.metadata_loader import resolve_turbine_meta as _rtm_pf
    tmeta = (_rtm_pf(pmeta, t_code) or {}) or (pmeta.get(t_code) or {})
    try:
        cap_kw = float(tmeta.get("capacity_kw") or 0.0)
        if cap_kw > 0:
            return cap_kw / 1000.0
    except (TypeError, ValueError):
        pass
    return default_mw


@safe_cache_data(ttl=900, max_entries=8, show_spinner=False)
def _load_portfolio_perf_cached(
    start_iso: str,
    end_iso: str,
    file_sig: Tuple[Tuple[str, str, float], ...],
    use_density: bool = True,
) -> Tuple[pd.DataFrame, List[str]]:
    start_d = datetime.date.fromisoformat(start_iso)
    end_d = datetime.date.fromisoformat(end_iso)
    req_days = max(1, (end_d - start_d).days + 1)

    pc_mapping_all: Dict[str, Any] = {}
    pc_curves: Dict[str, Any] = {}
    turbine_meta_all: Dict[str, Any] = {}
    try:
        from config.data_paths import oku_ortak
        from loaders.metadata_loader import load_power_curve_master, load_turbine_metadata
        mx = str(oku_ortak("PowerCurveMaster.xlsx"))
        if not os.path.exists(mx):
            mx = "data/PowerCurveMaster.xlsx"
        pc_mapping_all, pc_curves = load_power_curve_master(mx)
        turbine_meta_all = load_turbine_metadata()
    except Exception:
        pass

    rows: List[Dict[str, Any]] = []
    coverage_notes: List[str] = []

    _DS_NEEDED_COLS = (
        "Date", "Turbine", "Prod_MWh", "Prod_Clip_MWh", "Internal_Cons_MWh",
        "Scada_Count", "Theo_MWh", "Theo_MWh_IEC", "Down_Hours", "Run_Hours",
        "Has_Run_Counter", "External_Grid_Hours", "Fault_Count", "Wind_Mean",
        "Down_Loss_MWh", "Down_Loss_MWh_IEC", "Down_Loss_MWh_Standart",
        "Event_Down_Loss_MWh", "Event_Down_Loss_MWh_IEC",
        "Micro_Down_Loss_MWh", "Micro_Down_Loss_MWh_IEC", "Curtail_Loss_MWh",
        "Curtail_Loss_MWh_IEC", "Underperf_MWh", "Underperf_MWh_IEC", "Overperf_MWh", "Overperf_MWh_IEC",
    )

    from loaders.daily_summary_builder import is_daily_summary_cache_fresh, get_or_load_daily_summary

    for plant_id, ds_path, _mt in file_sig:
        sname = short_plant_name(plant_id)
        try:
            if not is_daily_summary_cache_fresh(plant_id):
                get_or_load_daily_summary(plant_id)
            import pyarrow.parquet as _pq
            _avail = set(_pq.ParquetFile(ds_path).schema_arrow.names)
            _sel_cols = [c for c in _DS_NEEDED_COLS if c in _avail]
            try:
                import duckdb
                _col_sql = ", ".join(f'"{c}"' for c in _sel_cols)
                _ds_sql = str(ds_path).replace("\\", "/")
                sub = duckdb.query(
                    f"SELECT {_col_sql} FROM read_parquet('{_ds_sql}') "
                    f"WHERE CAST(\"Date\" AS DATE) >= DATE '{start_d.isoformat()}' "
                    f"AND CAST(\"Date\" AS DATE) <= DATE '{end_d.isoformat()}'"
                ).df()
                if not sub.empty:
                    sub["Date"] = pd.to_datetime(sub["Date"], errors="coerce").dt.date
                else:
                    _max_df = duckdb.query(f"SELECT MAX(CAST(\"Date\" AS DATE)) AS mx FROM read_parquet('{_ds_sql}')").df()
                    max_avail = _max_df["mx"].iloc[0] if not _max_df.empty else None
                    max_txt = pd.to_datetime(max_avail).strftime("%d.%m.%Y") if pd.notna(max_avail) else "—"
                    coverage_notes.append(f"{sname}: seçili aralıkta veri yok (son veri: {max_txt})")
                    continue
            except Exception:
                df_d = pd.read_parquet(ds_path, columns=_sel_cols if _sel_cols else None)
                if df_d.empty or "Date" not in df_d.columns or "Turbine" not in df_d.columns:
                    coverage_notes.append(f"{sname}: günlük özet boş")
                    continue
                df_d["Date"] = pd.to_datetime(df_d["Date"], errors="coerce").dt.date
                sub = df_d[(df_d["Date"] >= start_d) & (df_d["Date"] <= end_d)]
                if sub.empty:
                    max_avail = df_d["Date"].dropna().max()
                    max_txt = max_avail.strftime("%d.%m.%Y") if max_avail else "—"
                    coverage_notes.append(f"{sname}: seçili aralıkta veri yok (son veri: {max_txt})")
                    continue

            plant_days = int(sub["Date"].nunique())
            if plant_days < req_days:
                coverage_notes.append(f"{sname}: {plant_days}/{req_days} gün kapsama")

            from services.kpi_engine import compute_turbine_kpis
            t_ssot = compute_turbine_kpis(
                plant_id, sub, use_density=use_density,
                pc_mapping=pc_mapping_all, pc_curves=pc_curves,
            )
            for tr in t_ssot.to_dict("records"):
                t_str = str(tr["Turbine"]).strip()
                rows.append(
                    {
                        "Plant_ID": plant_id,
                        "Plant_Short": sname,
                        "Turbine": t_str,
                        "Display_Label": f"{t_str} - {sname}",
                        "Availability_Pct": float(tr["Availability_Pct"]),
                        "Downtime_Hours": float(tr["Downtime_Hours"]),
                        "Effective_Avail_Hours": float(tr.get("Effective_Avail_Hours", 0.0)),
                        "Period_Hours": float(tr.get("Period_Hours", float(tr["Covered_Days"]) * 24.0)),
                        "Capacity_Factor_Pct": float(tr["Capacity_Factor_Pct"]),
                        "Production_MWh": float(tr["Production_MWh"]),
                        "Mean_Wind": float(tr["Mean_Wind"]),
                        "Fault_Count": int(tr["Fault_Count"]),
                        "Rated_MW": float(tr["Rated_MW"]),
                        "Covered_Days": int(tr["Covered_Days"]),
                    }
                )
        except Exception as exc:
            coverage_notes.append(f"{sname}: okuma hatası ({exc})")

    return pd.DataFrame(rows), coverage_notes


def load_portfolio_turbine_perf(
    start_date: datetime.date,
    end_date: datetime.date,
    use_density: bool = True,
) -> Tuple[pd.DataFrame, List[str]]:
    file_sig = tuple(_discover_daily_summaries())
    if not file_sig:
        return pd.DataFrame(), ["Hiçbir santral için `daily_summary.parquet` bulunamadı."]
    return _load_portfolio_perf_cached(start_date.isoformat(), end_date.isoformat(), file_sig, use_density)
