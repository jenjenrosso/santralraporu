"""
Kurumsal Rapor Stüdyosu — Veri Toplama & Çoklu Format (PDF / İnteraktif HTML / Excel) Motoru.

Mimari İlkeler:
- Tek hesaplama geçişi (Single Pass): Seçili santral + tarih + bloklar için bir kez
  `ReportBundle` üretilir; PDF, İnteraktif HTML ve Excel çıktıları aynı veriden üretilir.
- Sunucu Güvenliği (Windows Server 2016 / 4 GB RAM):
  * PDF grafikleri Chrome/Kaleido yerine `matplotlib (Agg)` + `ReportLab` ile üretilir.
  * Ağır ham SCADA dosyaları yalnızca `tech_wind_rose` seçilirse kolon projeksiyonu ile
    okunur ve hemen `gc.collect()` ile bellekten serbest bırakılır.
  * Seçili dönemde verisi eksik olan santraller proaktif olarak `warnings` listesinde raporlanır.
"""
from __future__ import annotations

import datetime
import gc
import html as _html
import logging
import os
import re
from typing import Any, Callable, Dict, List, Optional
import dataclasses

import numpy as np
import pandas as pd

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import plotly.graph_objects as go
import plotly.io as pio

from config.data_paths import oku_event, oku_scada
from config.plant_registry import list_plants
from services.report_catalog import get_block_map

logger = logging.getLogger(__name__)

# Kurumsal Renk Paleti (Borusan EnBW)
NAVY = "#0F2D59"
BLUE = "#007BC0"
ORANGE = "#F47B20"
GREEN = "#10B981"
RED = "#DC2626"
AMBER = "#F59E0B"
SLATE = "#475569"

# Tek kaynak: kurulu güç sözlüğü services.kpi_engine içinde tutulur.
from services.kpi_engine import KNOWN_CAPACITIES_MW  # noqa: E402,F401


def _norm_tr(text: Any) -> str:
    s = str(text or "").strip().lower()
    for a, b in (("ı", "i"), ("ğ", "g"), ("ü", "u"), ("ş", "s"), ("ö", "o"), ("ç", "c")):
        s = s.replace(a, b)
    return s


def _plant_short_name(plant_id: str) -> str:
    s = re.sub(r"^\d+\s*-\s*", "", str(plant_id or "")).strip()
    s = re.sub(r"\s*(WPP|RES|HPP|HES)$", "", s, flags=re.IGNORECASE).strip()
    return s or str(plant_id)


def _plant_capacity_mw(plant_id: str) -> float:
    n = _norm_tr(plant_id)
    for k, v in KNOWN_CAPACITIES_MW.items():
        if k in n:
            return v
    try:
        for p in list_plants():
            if _norm_tr(p.get("id", "")) == n or _norm_tr(p.get("display_name", "")) == n:
                return float(p.get("capacity_mw") or 50.0)
    except Exception:
        pass
    return 50.0


def discover_report_plants() -> List[str]:
    """Raporlanabilir RES santrallerinin klasör adlarını düzenli sırada döner (test klasörleri hariç)."""
    from views.components.fleet_mode_loader import list_fleet_wind_plants
    return list_fleet_wind_plants(apply_auth=False)


def _safe_sum(df: pd.DataFrame, col: str) -> float:
    if df is None or df.empty or col not in df.columns:
        return 0.0
    return float(pd.to_numeric(df[col], errors="coerce").fillna(0.0).sum())


def _safe_mean(df: pd.DataFrame, col: str) -> float:
    if df is None or df.empty or col not in df.columns:
        return 0.0
    s = pd.to_numeric(df[col], errors="coerce").dropna()
    return float(s.mean()) if not s.empty else 0.0


def _load_daily_summary_slice(plant_id: str, start_date: datetime.date, end_date: datetime.date) -> pd.DataFrame:
    try:
        from loaders.event_processor import get_or_load_daily_summary
        df = get_or_load_daily_summary(plant_id)
        if df is None or df.empty or "Date" not in df.columns:
            return pd.DataFrame()
        df = df.copy()
        df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
        s_ts = pd.Timestamp(start_date)
        e_ts = pd.Timestamp(end_date)
        return df[(df["Date"] >= s_ts) & (df["Date"] <= e_ts)].copy()
    except Exception as exc:
        logger.warning("daily_summary okunamadı (%s): %s", plant_id, exc)
        return pd.DataFrame()


def _load_event_slice(plant_id: str, start_date: datetime.date, end_date: datetime.date,
                      use_density: bool = True) -> pd.DataFrame:
    fp = str(oku_event(plant_id))
    if not os.path.exists(fp):
        return pd.DataFrame()
    try:
        from services.kpi_engine import load_clipped_event_window
        return load_clipped_event_window(plant_id, start_date, end_date, use_density=use_density)
    except Exception as exc:
        logger.warning("event.parquet okunamadı (%s): %s", plant_id, exc)
        return pd.DataFrame()


def _dens_col(df: pd.DataFrame, base: str, use_density: bool) -> Optional[str]:
    """Yoğunluk moduna göre IEC/Standart kolon seçer (yoksa diğerini dener)."""
    pref = f"{base}_IEC" if use_density else base
    alt = base if use_density else f"{base}_IEC"
    if pref in df.columns:
        return pref
    if alt in df.columns:
        return alt
    return None


def _weighted_wind_mean(df: pd.DataFrame) -> float:
    """Türbin-gün ağırlıklı rüzgar ortalaması (ağırlık: Run_Hours, yoksa eşit)."""
    if df is None or df.empty or "Wind_Mean" not in df.columns:
        return 0.0
    w = pd.to_numeric(df["Wind_Mean"], errors="coerce")
    if "Run_Hours" in df.columns:
        h = pd.to_numeric(df["Run_Hours"], errors="coerce").fillna(0.0)
        tot = float(h.sum())
        if tot > 0:
            return round(float((w.fillna(0.0) * h).sum() / tot), 2)
    v = w.dropna()
    return round(float(v.mean()), 2) if not v.empty else 0.0


def _compute_plant_kpis(plant_id: str, df_ds: pd.DataFrame, period_days: int,
                        use_density: bool = True) -> Dict[str, Any]:
    from services.kpi_engine import compute_plant_kpis
    k = compute_plant_kpis(plant_id, df_ds, requested_days=period_days, use_density=use_density)
    down_tot = k["down_loss_mwh"]
    curt_tot = k["curtail_loss_mwh"]
    derate = k["derate_loss_mwh"]
    underperf = k["underperf_loss_mwh"]
    total_loss = down_tot + curt_tot + derate + underperf
    possible = k["theo_mwh"] if k["theo_mwh"] > 0 else (k["prod_mwh"] + total_loss)

    return {
        "plant_id": plant_id,
        "plant_short": _plant_short_name(plant_id),
        "capacity_mw": k["capacity_mw"],
        "days_covered": k["covered_days"],
        "period_days": period_days,
        "possible_mwh": round(possible, 1),
        "prod_mwh": round(k["prod_mwh"], 1),
        "net_prod_mwh": round(k["net_prod_mwh"], 1),
        "down_loss_mwh": round(down_tot, 1),
        "curtail_loss_mwh": round(curt_tot, 1),
        "derate_loss_mwh": round(derate, 1),
        "underperf_loss_mwh": round(underperf, 1),
        "overperf_mwh": round(k["overperf_mwh"], 1),
        "total_loss_mwh": round(total_loss, 1),
        "cf_pct": round(k["cf_pct"], 2),
        "avail_pct": round(k["availability_pct"], 2),
        "wind_mean": round(k["wind_mean"], 2),
    }


def _collect_wind_rose_16(plants: List[str], start_date: datetime.date, end_date: datetime.date) -> pd.DataFrame:
    """Seçili santrallerden yalnızca rüzgar hızı, yönü ve güç sütunlarını okuyup 16 sektör özeti çıkarır."""
    import pyarrow.parquet as pq
    from loaders.column_resolver import resolve_scada_schema

    labels = ["K", "KKD", "KD", "DKD", "D", "DGD", "GD", "GGD", "G", "GGB", "GB", "BGB", "B", "BKB", "KB", "KKB"]
    sector_cnt = np.zeros(16, dtype=np.float64)
    sector_mwh = np.zeros(16, dtype=np.float64)
    sector_ws_sum = np.zeros(16, dtype=np.float64)

    for pid in plants:
        fp = str(oku_scada(pid))
        if not os.path.exists(fp):
            continue
        try:
            pf = pq.ParquetFile(fp)
            dummy = pd.DataFrame([{c: 1 for c in pf.schema.names}])
            sc = resolve_scada_schema(dummy, plant_id=pid)
            if not sc.time_col or not sc.dir_col or not sc.wind_col:
                continue
            cols = list(dict.fromkeys([c for c in (sc.time_col, sc.wind_col, sc.dir_col, sc.power_col) if c and c in pf.schema.names]))
            df = pd.read_parquet(
                fp,
                columns=cols,
                filters=[
                    (sc.time_col, ">=", pd.Timestamp(start_date)),
                    (sc.time_col, "<", pd.Timestamp(end_date) + pd.Timedelta(days=1)),
                ],
            )
            if df.empty:
                continue
            d_vals = pd.to_numeric(df[sc.dir_col], errors="coerce").to_numpy(dtype=float)
            w_vals = pd.to_numeric(df[sc.wind_col], errors="coerce").to_numpy(dtype=float)
            p_vals = pd.to_numeric(df[sc.power_col], errors="coerce").fillna(0.0).to_numpy(dtype=float) if (sc.power_col and sc.power_col in df.columns) else np.zeros(len(df))
            valid = np.isfinite(d_vals) & np.isfinite(w_vals)
            if not np.any(valid):
                continue
            idx = (np.floor(((d_vals[valid] % 360.0) + 11.25) / 22.5).astype(int)) % 16
            np.add.at(sector_cnt, idx, 1.0)
            np.add.at(sector_ws_sum, idx, w_vals[valid])
            np.add.at(sector_mwh, idx, np.maximum(0.0, p_vals[valid]) * (10.0 / 60.0) / 1000.0)
            del df
            gc.collect()
        except Exception as exc:
            logger.debug("Rüzgar gülü okuma atlandı (%s): %s", pid, exc)

    tot_cnt = float(sector_cnt.sum())
    if tot_cnt <= 0:
        return pd.DataFrame()
    return pd.DataFrame({
        "Sektör": labels,
        "Frekans (%)": np.round((sector_cnt / tot_cnt) * 100.0, 2),
        "Ort. Rüzgar (m/s)": np.round(np.divide(sector_ws_sum, np.maximum(1.0, sector_cnt)), 2),
        "Üretim (MWh)": np.round(sector_mwh, 1),
    })


@dataclasses.dataclass
class _BundleCtx:
    """build_report_bundle bölüm üreticileri arası paylaşılan salt-okunur bağlam.

    Davranış birebir korunur: üreticiler yalnızca ctx.sections'a ekler,
    girdi çerçevelerini değiştirmez.
    """

    plants: List[str]
    start_date: datetime.date
    end_date: datetime.date
    sel_set: set
    period_days: int
    use_density: bool
    kpi_by_plant: Dict[str, Dict[str, Any]]
    ds_by_plant: Dict[str, pd.DataFrame]
    df_ds_all: pd.DataFrame
    df_ev_all: pd.DataFrame
    need_ev: bool
    warnings_list: list
    sections: list
    prog: Callable[[float, str], None]


def _sec_fleet(ctx: _BundleCtx) -> None:
    """GRUP 1: Filo Özeti — SSOT kpi_by_plant'tan tablo + grafik."""
    if ctx.kpi_by_plant:
        df_fleet = pd.DataFrame([
            {
                "Santral": k["plant_short"],
                "Kurulu Güç (MW)": k["capacity_mw"],
                "Kapsanan Gün": f"{k['days_covered']}/{k['period_days']}",
                "Possible Power (MWh)": k["possible_mwh"],
                "Net Üretim (MWh)": k["net_prod_mwh"],
                "Brüt Üretim (MWh)": k["prod_mwh"],
                "Toplam Kayıp (MWh)": k["total_loss_mwh"],
                "Kapasite Faktörü (%)": k["cf_pct"],
                "Emre Amadelik (%)": k["avail_pct"],
                "Ort. Rüzgar (m/s)": k["wind_mean"],
            }
            for k in ctx.kpi_by_plant.values()
        ])
    else:
        df_fleet = pd.DataFrame()

    if "fleet_kpi_table" in ctx.sel_set and not df_fleet.empty:
        ctx.sections.append({
            "id": "fleet_kpi_table",
            "title": "Filo KPI Karşılaştırma Tablosu",
            "group": "Filo Özeti",
            "table_df": df_fleet,
            "chart_spec": None,
            "kpis": [],
        })

    if "fleet_prod_loss_chart" in ctx.sel_set and not df_fleet.empty:
        ctx.sections.append({
            "id": "fleet_prod_loss_chart",
            "title": "Santral Bazlı Üretim & Kayıp Karşılaştırması (MWh)",
            "group": "Filo Özeti",
            "table_df": df_fleet[["Santral", "Brüt Üretim (MWh)", "Toplam Kayıp (MWh)", "Kapasite Faktörü (%)"]],
            "chart_spec": {
                "type": "grouped_bar",
                "x": df_fleet["Santral"].tolist(),
                "series": [
                    {"name": "Brüt Üretim (MWh)", "y": df_fleet["Brüt Üretim (MWh)"].tolist(), "color": BLUE},
                    {"name": "Toplam Kayıp (MWh)", "y": df_fleet["Toplam Kayıp (MWh)"].tolist(), "color": ORANGE},
                ],
                "ylabel": "Enerji (MWh)",
            },
            "kpis": [],
        })


def _sec_perf(ctx: _BundleCtx) -> None:
    """GRUP 2: Performans & Üretim Özeti — SSOT filo motoru + trend + sıralama."""
    kpi_by_plant = ctx.kpi_by_plant
    ds_by_plant = ctx.ds_by_plant
    df_ds_all = ctx.df_ds_all
    plants = ctx.plants
    sel_set = ctx.sel_set
    period_days = ctx.period_days
    use_density = ctx.use_density
    sections = ctx.sections

    if kpi_by_plant:
        from services.kpi_engine import compute_fleet_kpis
        fk = compute_fleet_kpis(ds_by_plant, requested_days=period_days, use_density=use_density)
        tot_possible = round(fk["theo_mwh"], 1) if fk["theo_mwh"] > 0 else round(fk["prod_mwh"] + fk["total_loss_mwh"], 1)
        tot_prod = round(fk["prod_mwh"], 1)
        tot_net = round(fk["net_prod_mwh"], 1)
        tot_down = round(fk["down_loss_mwh"], 1)
        tot_curt = round(fk["curtail_loss_mwh"], 1)
        tot_derate = round(fk["derate_loss_mwh"], 1)
        tot_under = round(fk["underperf_loss_mwh"], 1)
        tot_over = round(fk["overperf_mwh"], 1)
        agg_cf = round(fk["cf_pct"], 2)
        agg_avail = round(fk["availability_pct"], 2)
        agg_wind = round(fk["wind_mean"], 2)

        if "perf_kpi_summary" in sel_set:
            sections.append({
                "id": "perf_kpi_summary",
                "title": "Temel Performans & Üretim KPI Özeti",
                "group": "Performans & Üretim Özeti",
                "kpis": [
                    ("Possible Power", f"{tot_possible:,.1f} MWh"),
                    ("Brüt Üretim", f"{tot_prod:,.1f} MWh"),
                    ("Net Üretim", f"{tot_net:,.1f} MWh"),
                    ("Kapasite Faktörü", f"%{agg_cf:.1f}"),
                    ("Emre Amadelik", f"%{agg_avail:.2f}"),
                    ("Arıza & Duruş Kaybı", f"{tot_down:,.1f} MWh"),
                    ("YAT / Kısıntı Kaybı", f"{tot_curt:,.1f} MWh"),
                    ("Güç Eğrisi Kaybı", f"{tot_under:,.1f} MWh"),
                    ("Ort. Rüzgar Hızı", f"{agg_wind:.2f} m/s"),
                ],
                "table_df": pd.DataFrame([
                    {"Metrik": "Possible Power (Teorik Potansiyel)", "Değer": f"{tot_possible:,.1f} MWh"},
                    {"Metrik": "Gerçekleşen Brüt Üretim", "Değer": f"{tot_prod:,.1f} MWh"},
                    {"Metrik": "Gerçekleşen Net Üretim", "Değer": f"{tot_net:,.1f} MWh"},
                    {"Metrik": "Kapasite Faktörü", "Değer": f"%{agg_cf:.1f}"},
                    {"Metrik": "SCADA Emre Amadelik", "Değer": f"%{agg_avail:.2f}"},
                    {"Metrik": "Arıza & Operasyonel Duruş Kaybı", "Değer": f"{tot_down:,.1f} MWh"},
                    {"Metrik": "YAT & Kısıntı Kaybı", "Değer": f"{tot_curt:,.1f} MWh"},
                    {"Metrik": "Dahili Derate Kaybı", "Değer": f"{tot_derate:,.1f} MWh"},
                    {"Metrik": "Güç Eğrisi Performans Kaybı", "Değer": f"{tot_under:,.1f} MWh"},
                    {"Metrik": "Overperformance Kazancı", "Değer": f"+{tot_over:,.1f} MWh"},
                    {"Metrik": "Ortalama Rüzgar Hızı", "Değer": f"{agg_wind:.2f} m/s"},
                ]),
                "chart_spec": None,
            })

        if "perf_waterfall" in sel_set:
            sections.append({
                "id": "perf_waterfall",
                "title": "Enerji Kayıp Şelalesi (Possible Power → Net Üretim)",
                "group": "Performans & Üretim Özeti",
                "kpis": [],
                "table_df": pd.DataFrame([
                    {"Kalem": "Possible Power", "MWh": round(tot_possible, 1)},
                    {"Kalem": "Arıza & Duruş Kaybı", "MWh": round(-tot_down, 1)},
                    {"Kalem": "YAT / Kısıntı Kaybı", "MWh": round(-tot_curt, 1)},
                    {"Kalem": "Dahili Derate Kaybı", "MWh": round(-tot_derate, 1)},
                    {"Kalem": "Güç Eğrisi Kaybı", "MWh": round(-tot_under, 1)},
                    {"Kalem": "Overperformance Kazancı", "MWh": round(tot_over, 1)},
                    {"Kalem": "Gerçekleşen Brüt Üretim", "MWh": round(tot_prod, 1)},
                ]),
                "chart_spec": {
                    "type": "waterfall",
                    "x": ["Possible Power", "Arıza & Duruş", "YAT / Kısıntı", "Derate", "Güç Eğrisi", "Overperf", "Brüt Üretim"],
                    "y": [round(tot_possible, 1), round(-tot_down, 1), round(-tot_curt, 1), round(-tot_derate, 1), round(-tot_under, 1), round(tot_over, 1), round(tot_prod, 1)],
                    "measure": ["absolute", "relative", "relative", "relative", "relative", "relative", "total"],
                    "ylabel": "Enerji (MWh)",
                },
            })

    if "perf_monthly_trend" in sel_set and not df_ds_all.empty:
        from services.kpi_engine import strip_boundary_tail_days as _strip_tails
        try:
            _tmp_ds, _ = _strip_tails(df_ds_all)
        except Exception:
            _tmp_ds = df_ds_all
        tmp = _tmp_ds.copy()
        tmp["Ay"] = tmp["Date"].dt.strftime("%Y-%m")
        theo_col = _dens_col(tmp, "Theo_MWh", use_density) or "Theo_MWh"
        prod_col = "Prod_MWh" if "Prod_MWh" in tmp.columns else "Prod_Clip_MWh"
        agg_m = tmp.groupby("Ay", as_index=False).agg(
            Net_MWh=(prod_col, "sum"),
            Theo_MWh=(theo_col, "sum"),
        ).sort_values("Ay")
        _wm = {_ay: _weighted_wind_mean(_g) for _ay, _g in tmp.groupby("Ay")}
        agg_m["Wind"] = agg_m["Ay"].map(_wm).fillna(0.0)
        agg_m.columns = ["Ay", "Net Üretim (MWh)", "Teorik Potansiyel (MWh)", "Ort. Rüzgar (m/s)"]
        agg_m["Net Üretim (MWh)"] = agg_m["Net Üretim (MWh)"].round(1)
        agg_m["Teorik Potansiyel (MWh)"] = agg_m["Teorik Potansiyel (MWh)"].round(1)
        agg_m["Ort. Rüzgar (m/s)"] = agg_m["Ort. Rüzgar (m/s)"].round(2)
        sections.append({
            "id": "perf_monthly_trend",
            "title": "Aylık Üretim & Teorik Potansiyel Trendi",
            "group": "Performans & Üretim Özeti",
            "kpis": [],
            "table_df": agg_m,
            "chart_spec": {
                "type": "grouped_bar",
                "x": agg_m["Ay"].tolist(),
                "series": [
                    {"name": "Teorik Potansiyel (MWh)", "y": agg_m["Teorik Potansiyel (MWh)"].tolist(), "color": "#94A3B8"},
                    {"name": "Net Üretim (MWh)", "y": agg_m["Net Üretim (MWh)"].tolist(), "color": BLUE},
                ],
                "ylabel": "Enerji (MWh)",
            },
        })

    if ("perf_turbine_ranking" in sel_set or "tech_power_curve_dev" in sel_set) and not df_ds_all.empty:
        from services.kpi_engine import strip_boundary_tail_days as _strip_tails2
        try:
            _tds, _ = _strip_tails2(df_ds_all)
        except Exception:
            _tds = df_ds_all
        theo_col = _dens_col(_tds, "Theo_MWh", use_density) or "Theo_MWh"
        und_col = _dens_col(_tds, "Underperf_MWh", use_density) or "Underperf_MWh"
        exp_col = _dens_col(_tds, "Underperf_Exp_MWh", use_density)
        prod_col_t = "Prod_MWh" if "Prod_MWh" in _tds.columns else "Prod_Clip_MWh"
        t_lbl = _tds["Plant"] + " - " + _tds["Turbine"].astype(str) if len(plants) > 1 else _tds["Turbine"].astype(str)
        df_t = _tds.assign(_T=t_lbl).groupby("_T", as_index=False).agg(
            Prod_MWh=(prod_col_t, "sum"),
            Theo_MWh=(theo_col, "sum"),
            Underperf_MWh=(und_col, "sum"),
            Wind=("Wind_Mean", "mean"),
        )
        _tw = {}
        for _tt, _g in _tds.assign(_T=t_lbl).groupby("_T"):
            _tw[str(_tt)] = _weighted_wind_mean(_g)
        df_t["Wind"] = df_t["_T"].astype(str).map(_tw).fillna(df_t["Wind"])
        df_t["Verim (%)"] = np.where(df_t["Theo_MWh"] > 0, (df_t["Prod_MWh"] / df_t["Theo_MWh"]) * 100.0, 0.0)
        if exp_col and (df_t["Theo_MWh"] > 0).any():
            _exp_sum = _tds.assign(_T=t_lbl).groupby("_T", as_index=False).agg(_E=(exp_col, "sum"))
            _exp_map = dict(zip(_exp_sum["_T"].astype(str), _exp_sum["_E"]))
            df_t["Sapma (%)"] = df_t.apply(
                lambda r: round(float(r["Underperf_MWh"]) / float(_exp_map.get(str(r["_T"]), 0.0)) * 100.0, 1)
                if float(_exp_map.get(str(r["_T"]), 0.0)) > 0 else 0.0, axis=1)
        else:
            df_t["Sapma (%)"] = np.where(df_t["Theo_MWh"] > 0, (df_t["Underperf_MWh"] / df_t["Theo_MWh"]) * 100.0, 0.0)
        df_t = df_t.rename(columns={"_T": "Türbin", "Prod_MWh": "Net Üretim (MWh)", "Theo_MWh": "Teorik (MWh)", "Underperf_MWh": "Güç Eğrisi Kaybı (MWh)", "Wind": "Ort. Rüzgar (m/s)"})
        for c in ("Net Üretim (MWh)", "Teorik (MWh)", "Güç Eğrisi Kaybı (MWh)", "Verim (%)", "Sapma (%)"):
            df_t[c] = df_t[c].round(1)
        df_t["Ort. Rüzgar (m/s)"] = df_t["Ort. Rüzgar (m/s)"].round(2)

        if "perf_turbine_ranking" in sel_set:
            df_rank = df_t.sort_values("Net Üretim (MWh)", ascending=False)
            top_plot = df_rank.head(20)
            sections.append({
                "id": "perf_turbine_ranking",
                "title": "Türbin Bazlı Performans Sıralaması",
                "group": "Performans & Üretim Özeti",
                "kpis": [],
                "table_df": df_rank.head(35),
                "chart_spec": {
                    "type": "bar",
                    "x": top_plot["Türbin"].tolist(),
                    "y": top_plot["Net Üretim (MWh)"].tolist(),
                    "name": "Net Üretim (MWh)",
                    "color": BLUE,
                    "ylabel": "Net Üretim (MWh)",
                },
            })

        if "tech_power_curve_dev" in sel_set:
            df_dev = df_t.sort_values("Güç Eğrisi Kaybı (MWh)", ascending=False)
            top_dev = df_dev.head(15)
            sections.append({
                "id": "tech_power_curve_dev",
                "title": "Güç Eğrisi Performans Sapması Özeti (En Yüksek Kayıp)",
                "group": "Rüzgar & Teknik Analiz",
                "kpis": [],
                "table_df": df_dev[["Türbin", "Güç Eğrisi Kaybı (MWh)", "Sapma (%)", "Ort. Rüzgar (m/s)"]].head(25),
                "chart_spec": {
                    "type": "hbar",
                    "y": top_dev["Türbin"].tolist()[::-1],
                    "x": top_dev["Güç Eğrisi Kaybı (MWh)"].tolist()[::-1],
                    "name": "Güç Eğrisi Kaybı (MWh)",
                    "color": AMBER,
                    "xlabel": "Kayıp Enerji (MWh)",
                },
            })


def _sec_downtime(ctx: _BundleCtx) -> None:
    """GRUP 3: Arıza & Duruş Analizi — event penceresi kategori/türbin/alarm dağılımı."""
    df_ev_all = ctx.df_ev_all
    plants = ctx.plants
    sel_set = ctx.sel_set
    need_ev = ctx.need_ev
    use_density = ctx.use_density
    sections = ctx.sections

    if need_ev and not df_ev_all.empty:
        from services.kpi_engine import resolve_calculated_event_loss_col
        dur_min = pd.to_numeric(df_ev_all.get("Duration (Min)", 0.0), errors="coerce").fillna(0.0)
        lost_col = resolve_calculated_event_loss_col(df_ev_all, use_density=use_density)
        lost_mwh = pd.to_numeric(df_ev_all[lost_col], errors="coerce").fillna(0.0) / 1000.0 if lost_col else 0.0
        ev_work = df_ev_all.assign(_Hours=dur_min / 60.0, _LostMWh=lost_mwh)

        if "dt_category_dist" in sel_set and "Category" in ev_work.columns:
            cat_df = ev_work.groupby("Category", as_index=False).agg(
                Kayıt=("_Hours", "count"),
                Saat=("_Hours", "sum"),
                Kayıp_MWh=("_LostMWh", "sum"),
            ).sort_values("Saat", ascending=False)
            cat_df.columns = ["Kategori", "Kayıt Adedi", "Toplam Duruş (Saat)", "Kayıp Enerji (MWh)"]
            cat_df["Toplam Duruş (Saat)"] = cat_df["Toplam Duruş (Saat)"].round(1)
            cat_df["Kayıp Enerji (MWh)"] = cat_df["Kayıp Enerji (MWh)"].round(1)
            top_c = cat_df.head(12)
            sections.append({
                "id": "dt_category_dist",
                "title": "Duruş Kategorileri Dağılımı (Saat & Kayıp MWh)",
                "group": "Arıza & Duruş Analizi",
                "kpis": [],
                "table_df": cat_df,
                "chart_spec": {
                    "type": "hbar",
                    "y": top_c["Kategori"].tolist()[::-1],
                    "x": top_c["Toplam Duruş (Saat)"].tolist()[::-1],
                    "name": "Duruş (Saat)",
                    "color": RED,
                    "xlabel": "Toplam Duruş (Saat)",
                },
            })

        if "dt_top_turbines" in sel_set and "Turbine" in ev_work.columns:
            t_lbl = ev_work["Plant"] + " - " + ev_work["Turbine"].astype(str) if len(plants) > 1 else ev_work["Turbine"].astype(str)
            td_df = ev_work.assign(_T=t_lbl).groupby("_T", as_index=False).agg(
                Kayıt=("_Hours", "count"),
                Saat=("_Hours", "sum"),
                Kayıp_MWh=("_LostMWh", "sum"),
            ).sort_values("Saat", ascending=False).head(15)
            td_df.columns = ["Türbin", "Kayıt Adedi", "Toplam Duruş (Saat)", "Kayıp Enerji (MWh)"]
            td_df["Toplam Duruş (Saat)"] = td_df["Toplam Duruş (Saat)"].round(1)
            td_df["Kayıp Enerji (MWh)"] = td_df["Kayıp Enerji (MWh)"].round(1)
            sections.append({
                "id": "dt_top_turbines",
                "title": "En Çok Duruş Yapan Türbinler (İlk 15)",
                "group": "Arıza & Duruş Analizi",
                "kpis": [],
                "table_df": td_df,
                "chart_spec": {
                    "type": "hbar",
                    "y": td_df["Türbin"].tolist()[::-1],
                    "x": td_df["Toplam Duruş (Saat)"].tolist()[::-1],
                    "name": "Duruş (Saat)",
                    "color": ORANGE,
                    "xlabel": "Toplam Duruş (Saat)",
                },
            })

        if "dt_top_alarms" in sel_set:
            ev_txt_col = "Event text" if "Event text" in ev_work.columns else "Category"
            al_df = ev_work.groupby(ev_txt_col, as_index=False).agg(
                Kayıt=("_Hours", "count"),
                Saat=("_Hours", "sum"),
                Kayıp_MWh=("_LostMWh", "sum"),
            ).sort_values("Saat", ascending=False).head(15)
            al_df.columns = ["Alarm / Olay Açıklaması", "Tekrar Adedi", "Toplam Duruş (Saat)", "Kayıp Enerji (MWh)"]
            al_df["Toplam Duruş (Saat)"] = al_df["Toplam Duruş (Saat)"].round(1)
            al_df["Kayıp Enerji (MWh)"] = al_df["Kayıp Enerji (MWh)"].round(1)
            sections.append({
                "id": "dt_top_alarms",
                "title": "En Yüksek Duruş Süreli İlk 15 Alarm / Kök Neden",
                "group": "Arıza & Duruş Analizi",
                "kpis": [],
                "table_df": al_df,
                "chart_spec": None,
            })


def _sec_curtail(ctx: _BundleCtx) -> None:
    """GRUP 4: YAT & Kısıntı Talimat Kayıpları — uzlaşmalı net kayıp."""
    plants = ctx.plants
    start_date = ctx.start_date
    end_date = ctx.end_date
    sel_set = ctx.sel_set
    sections = ctx.sections

    if "curt_summary_chart" in sel_set or "curt_records_table" in sel_set:
        try:
            from services.curtailment_service import load_reconciled_curtailment_dataframe
            df_c = load_reconciled_curtailment_dataframe()
            if not df_c.empty:
                sel_shorts = {_norm_tr(_plant_short_name(p)) for p in plants}
                c_norm = df_c["sheet_name"].astype(str).map(_norm_tr)
                mask_p = c_norm.apply(lambda x: any(s in x or x in s for s in sel_shorts))
                _s_dt = pd.to_datetime(df_c["start_dt"], errors="coerce")
                _e_dt = pd.to_datetime(df_c["end_dt"], errors="coerce") if "end_dt" in df_c.columns else _s_dt
                _p_s, _p_e = pd.Timestamp(start_date), pd.Timestamp(end_date) + pd.Timedelta(days=1)
                mask_d = (_s_dt < _p_e) & (_e_dt >= _p_s)
                # Uzlaşmalı net kayıp (majör çakışma düşülmüş); yoksa ham brüt.
                df_c = df_c.copy()
                if "net_talimat_kayip_mwh" in df_c.columns:
                    _net = pd.to_numeric(df_c["net_talimat_kayip_mwh"], errors="coerce")
                    _raw = pd.to_numeric(df_c["saatlik_kayip_mwh"], errors="coerce") if "saatlik_kayip_mwh" in df_c.columns else 0.0
                    df_c["_net_kayip"] = _net.fillna(_raw).fillna(0.0)
                else:
                    df_c["_net_kayip"] = pd.to_numeric(df_c["saatlik_kayip_mwh"], errors="coerce").fillna(0.0)
                sub_c = df_c[mask_p & mask_d].copy()
                if not sub_c.empty:
                    sub_c["talimat_suresi_saat"] = pd.to_numeric(sub_c["talimat_suresi_saat"], errors="coerce").fillna(0.0)
                    if "curt_summary_chart" in sel_set:
                        sub_c["Ay"] = pd.to_datetime(sub_c["start_dt"], errors="coerce").dt.strftime("%Y-%m")
                        cm = sub_c.groupby("Ay", as_index=False).agg(
                            Kayıt=("_net_kayip", "count"),
                            Saat=("talimat_suresi_saat", "sum"),
                            Kayıp_MWh=("_net_kayip", "sum"),
                        ).sort_values("Ay")
                        cm.columns = ["Ay", "Talimat Adedi", "Toplam Süre (Saat)", "Toplam Kayıp (MWh)"]
                        cm["Toplam Süre (Saat)"] = cm["Toplam Süre (Saat)"].round(1)
                        cm["Toplam Kayıp (MWh)"] = cm["Toplam Kayıp (MWh)"].round(1)
                        sections.append({
                            "id": "curt_summary_chart",
                            "title": "YAT & Kısıntı Talimat Kayıpları (Aylık Özet, Majör-Uzlaşmalı Net)",
                            "group": "YAT & Kısıntı Kayıpları",
                            "kpis": [],
                            "table_df": cm,
                            "chart_spec": {
                                "type": "bar",
                                "x": cm["Ay"].tolist(),
                                "y": cm["Toplam Kayıp (MWh)"].tolist(),
                                "name": "Kısıntı Kaybı (MWh, net)",
                                "color": ORANGE,
                                "ylabel": "Kayıp Enerji (MWh)",
                            },
                            "caption": "Kaynak: Talimat Excel (majör duruş çakışması düşülmüş net). SCADA 10-dk YAT kovası KPI kartlarındadır; iki kaynak farklı ölçer.",
                        })
                    if "curt_records_table" in sel_set:
                        ct = sub_c[["sheet_name", "start_dt", "talimat_turu", "talimat_suresi_saat", "_net_kayip"]].copy()
                        ct["start_dt"] = pd.to_datetime(ct["start_dt"], errors="coerce").dt.strftime("%d.%m.%Y %H:%M")
                        ct.columns = ["Santral", "Başlangıç", "Talimat Türü", "Süre (Saat)", "Net Kayıp (MWh)"]
                        ct["Süre (Saat)"] = ct["Süre (Saat)"].round(2)
                        ct["Net Kayıp (MWh)"] = ct["Net Kayıp (MWh)"].round(2)
                        sections.append({
                            "id": "curt_records_table",
                            "title": "Dönem İçi Kısıntı Talimatları Listesi (Son 50, net)",
                            "group": "YAT & Kısıntı Kayıpları",
                            "kpis": [],
                            "table_df": ct.tail(50),
                            "chart_spec": None,
                            "caption": "Net = brüt talimat kaybı − majör duruş çakışması.",
                        })
        except Exception as exc:
            logger.debug("Kısıntı verisi atlandı: %s", exc)


def _sec_windrose(ctx: _BundleCtx) -> None:
    """GRUP 5: Rüzgar Gülü (sektörel üretim dağılımı)."""
    if "tech_wind_rose" in ctx.sel_set:
        wr_df = _collect_wind_rose_16(ctx.plants, ctx.start_date, ctx.end_date)
        if not wr_df.empty:
            ctx.sections.append({
                "id": "tech_wind_rose",
                "title": "Hakim Rüzgar Yönü & Sektörel Üretim Dağılımı (16 Yön)",
                "group": "Rüzgar & Teknik Analiz",
                "kpis": [],
                "table_df": wr_df,
                "chart_spec": {
                    "type": "bar",
                    "x": wr_df["Sektör"].tolist(),
                    "y": wr_df["Üretim (MWh)"].tolist(),
                    "name": "Sektörel Üretim (MWh)",
                    "color": GREEN,
                    "ylabel": "Üretim (MWh)",
                },
            })


def _sec_ops(ctx: _BundleCtx) -> None:
    """GRUP 6: Operasyonel & Ekipman Kayıtları (majör, şalt, trafo termal)."""
    plants = ctx.plants
    start_date = ctx.start_date
    end_date = ctx.end_date
    sel_set = ctx.sel_set
    sections = ctx.sections
    sel_shorts = {_norm_tr(_plant_short_name(p)) for p in plants}

    if "ops_major_downtimes" in sel_set:
        try:
            from services.major_downtime_service import get_major_downtimes_summary_for_period
            _mj_frames = []
            for _pid in plants:
                try:
                    _one = get_major_downtimes_summary_for_period(_pid, start_date, end_date)
                except Exception:
                    _one = pd.DataFrame()
                if _one is not None and not _one.empty:
                    _one = _one.copy()
                    _one["Santral"] = _plant_short_name(_pid)
                    _mj_frames.append(_one)
            if _mj_frames:
                t_mj = pd.concat(_mj_frames, ignore_index=True)
                _keep = [c for c in ("Santral", "Türbin", "Tip", "Komponent",
                                     "Hasar / Duruş Nedeni", "Başlangıç", "Bitiş",
                                     "Durum", "Dönem İçi Duruş (Saat)",
                                     "Dönem İçi Kısıt (Saat)",
                                     "Dönem İçi Kayıp (MWh)", "Hesap Kaynağı")
                         if c in t_mj.columns]
                t_mj = t_mj[_keep].head(40)
                if "Komponent" in t_mj.columns and "Dönem İçi Duruş (Saat)" in t_mj.columns:
                    by_comp = t_mj.groupby("Komponent", as_index=False)["Dönem İçi Duruş (Saat)"].sum().sort_values("Dönem İçi Duruş (Saat)", ascending=False).head(10)
                    _chart = {
                        "type": "hbar",
                        "y": by_comp["Komponent"].tolist()[::-1],
                        "x": by_comp["Dönem İçi Duruş (Saat)"].round(1).tolist()[::-1],
                        "name": "Duruş (Saat)",
                        "color": RED,
                        "xlabel": "Toplam Süre (Saat)",
                    }
                else:
                    _chart = None
                sections.append({
                    "id": "ops_major_downtimes",
                    "title": "Majör Komponent Duruşları Özeti",
                    "group": "Operasyonel Kayıtlar",
                    "kpis": [],
                    "table_df": t_mj,
                    "chart_spec": _chart,
                })
        except Exception as exc:
            logger.debug("Majör duruşlar atlandı: %s", exc)

    if "ops_substation_outages" in sel_set:
        try:
            from repositories.substation_outage_repo import list_substation_outages
            _so_frames = []
            for _pid in plants:
                try:
                    _one_so = list_substation_outages(plant_id=_pid)
                except Exception:
                    _one_so = pd.DataFrame()
                if _one_so is not None and not _one_so.empty:
                    _one_so = _one_so.copy()
                    _one_so["Santral"] = _plant_short_name(_pid)
                    _so_frames.append(_one_so)
            if _so_frames:
                df_so = pd.concat(_so_frames, ignore_index=True)
                _s_s = pd.to_datetime(df_so["start_ts"], errors="coerce")
                _s_e = pd.to_datetime(df_so["end_ts"], errors="coerce")
                _p_s, _p_e = pd.Timestamp(start_date), pd.Timestamp(end_date) + pd.Timedelta(days=1)
                sub_so = df_so[(_s_s < _p_e) & (_s_e.isna() | (_s_e >= _p_s))].copy()
                if not sub_so.empty:
                    sub_so["Süre (Saat)"] = pd.to_numeric(sub_so.get("duration_hours", 0.0), errors="coerce").fillna(0).round(2)
                    sub_so["Başlangıç"] = _s_s.dt.strftime("%d.%m.%Y %H:%M")
                    t_so = pd.DataFrame({
                        "Santral": sub_so["Santral"] if "Santral" in sub_so.columns else "",
                        "Kategori": sub_so.get("event_category", ""),
                        "Ekipman": sub_so.get("voltage_level", ""),
                        "Başlangıç": sub_so["Başlangıç"],
                        "Süre (Saat)": sub_so["Süre (Saat)"],
                        "Durum": sub_so.get("status", ""),
                        "Açıklama": sub_so.get("description", ""),
                    }).head(40)
                    sections.append({
                        "id": "ops_substation_outages",
                        "title": "Şalt Arıza, Bakım & ENH Kesintileri Özeti",
                        "group": "Operasyonel Kayıtlar",
                        "kpis": [],
                        "table_df": t_so,
                        "chart_spec": None,
                    })
        except Exception as exc:
            logger.debug("Şalt arızaları atlandı: %s", exc)

    if "ops_transformer_health" in sel_set:
        try:
            from services.thermal_service import get_fleet_matrix_cached
            _, hm = get_fleet_matrix_cached(start_date.isoformat(), end_date.isoformat())
            if hm is not None and not hm.empty:
                hm_reset = hm.reset_index().rename(columns={hm.index.name or "index": "Trafo"})
                # Seçili santral filtresi
                m_tr = hm_reset["Trafo"].astype(str).map(_norm_tr).apply(lambda x: any(s in x or x in s for s in sel_shorts))
                sub_tr = hm_reset[m_tr] if m_tr.any() else hm_reset
                for c in sub_tr.columns[1:]:
                    sub_tr[c] = pd.to_numeric(sub_tr[c], errors="coerce").round(1)
                sections.append({
                    "id": "ops_transformer_health",
                    "title": "Trafo Termal İzleme — Dönem Maksimum P95 Sıcaklıkları (°C)",
                    "group": "Operasyonel Kayıtlar",
                    "kpis": [],
                    "table_df": sub_tr,
                    "chart_spec": None,
                })
        except Exception as exc:
            logger.warning("Trafo termal bölümü atlandı: %s", exc)


def build_report_bundle(
    plants: List[str],
    start_date: datetime.date,
    end_date: datetime.date,
    selected_blocks: List[str],
    generated_by: str = "Kullanıcı",
    report_title: str = "Kurumsal Santral Performans ve Operasyon Raporu",
    progress_cb: Optional[Callable[[float, str], None]] = None,
    use_density: bool = True,
) -> Dict[str, Any]:
    """Seçilen kapsam ve bloklar için tek geçişli ReportBundle üretir."""
    block_map = get_block_map()
    sel_set = set(selected_blocks)
    period_days = max(1, (end_date - start_date).days + 1)

    def _prog(pct: float, msg: str):
        if progress_cb:
            try:
                progress_cb(min(1.0, max(0.0, pct)), msg)
            except Exception:
                pass

    warnings_list: List[str] = []
    sections: List[Dict[str, Any]] = []

    need_ds = any(block_map.get(b, {}).get("source") == "daily_summary" for b in sel_set)
    need_ev = any(block_map.get(b, {}).get("source") == "event" for b in sel_set)

    ds_by_plant: Dict[str, pd.DataFrame] = {}
    kpi_by_plant: Dict[str, Dict[str, Any]] = {}
    ev_by_plant: Dict[str, pd.DataFrame] = {}

    # 1. Günlük özet ve Event okuma
    total_p = max(1, len(plants))
    for i, pid in enumerate(plants):
        _prog(0.05 + 0.35 * (i / total_p), f"Veriler okunuyor: {_plant_short_name(pid)} ({i+1}/{total_p})")
        if need_ds:
            df_ds = _load_daily_summary_slice(pid, start_date, end_date)
            ds_by_plant[pid] = df_ds
            kpi = _compute_plant_kpis(pid, df_ds, period_days, use_density=use_density)
            kpi_by_plant[pid] = kpi
            if df_ds.empty:
                warnings_list.append(f"{_plant_short_name(pid)}: Seçili dönemde ({start_date:%d.%m.%Y}–{end_date:%d.%m.%Y}) SCADA / günlük özet verisi bulunamadı.")
            elif kpi["days_covered"] < period_days:
                miss = period_days - kpi["days_covered"]
                warnings_list.append(f"{_plant_short_name(pid)}: Dönemde {miss} gün SCADA verisi eksik ({kpi['days_covered']}/{period_days} gün mevcut).")
        if need_ev:
            df_ev = _load_event_slice(pid, start_date, end_date, use_density=use_density)
            ev_by_plant[pid] = df_ev
            if df_ev.empty:
                warnings_list.append(f"{_plant_short_name(pid)}: Seçili dönemde arıza/duruş (Event) kaydı bulunamadı.")

    ds_all_list = [d.assign(Plant=_plant_short_name(pid)) for pid, d in ds_by_plant.items() if not d.empty]
    df_ds_all = pd.concat(ds_all_list, ignore_index=True) if ds_all_list else pd.DataFrame()
    ev_all_list = [d.assign(Plant=_plant_short_name(pid)) for pid, d in ev_by_plant.items() if not d.empty]
    df_ev_all = pd.concat(ev_all_list, ignore_index=True) if ev_all_list else pd.DataFrame()

    ctx = _BundleCtx(
        plants=list(plants),
        start_date=start_date,
        end_date=end_date,
        sel_set=set(sel_set),
        period_days=period_days,
        use_density=use_density,
        kpi_by_plant=kpi_by_plant,
        ds_by_plant=ds_by_plant,
        df_ds_all=df_ds_all,
        df_ev_all=df_ev_all,
        need_ev=need_ev,
        warnings_list=warnings_list,
        sections=sections,
        prog=_prog,
    )

    # ------------------------------------------------------------------
    # GRUP 1: FİLO ÖZETİ
    # ------------------------------------------------------------------
    _prog(0.45, "Filo & Performans özetleri hazırlanıyor...")
    _sec_fleet(ctx)

    # ------------------------------------------------------------------
    # GRUP 2: PERFORMANS & ÜRETİM ÖZETİ (SSOT Filo Motoru ile birebir ağırlıklı)
    # ------------------------------------------------------------------
    _sec_perf(ctx)

    # ------------------------------------------------------------------
    # GRUP 3: ARIZA & DURUŞ ANALİZİ
    # ------------------------------------------------------------------
    _prog(0.60, "Arıza & duruş analizleri hazırlanıyor...")
    _sec_downtime(ctx)

    # ------------------------------------------------------------------
    # GRUP 4: YAT & KISINTI TALİMAT KAYIPLARI
    # ------------------------------------------------------------------
    _prog(0.72, "YAT & Kısıntı kayıtları hazırlanıyor...")
    _sec_curtail(ctx)

    # ------------------------------------------------------------------
    # GRUP 5: RÜZGAR GÜLÜ (SEKTÖREL)
    # ------------------------------------------------------------------
    _sec_windrose(ctx)

    # ------------------------------------------------------------------
    # GRUP 6: OPERASYONEL & EKİPMAN KAYITLARI
    # ------------------------------------------------------------------
    _prog(0.88, "Operasyonel kayıtlar (Majör, Şalt, Trafo) ekleniyor...")
    _sec_ops(ctx)

    _prog(1.0, "Rapor verisi hazırlandı.")
    return {
        "meta": {
            "title": report_title,
            "plants": [_plant_short_name(p) for p in plants],
            "plant_ids": list(plants),
            "start_date": start_date.strftime("%d.%m.%Y"),
            "end_date": end_date.strftime("%d.%m.%Y"),
            "period_days": period_days,
            "generated_at": datetime.datetime.now().strftime("%d.%m.%Y %H:%M"),
            "generated_by": generated_by,
        },
        "warnings": warnings_list,
        "sections": sections,
    }

# Geriye dönük uyumluluk re-export'ları (PDF / HTML / Excel dışa aktarım motoru)
from services.report_exporters import (  # noqa: E402, F401
    _render_matplotlib_png,
    _find_corporate_logo_path,
    export_bundle_to_pdf,
    _build_plotly_fig,
    export_bundle_to_html,
    export_bundle_to_excel,
)
