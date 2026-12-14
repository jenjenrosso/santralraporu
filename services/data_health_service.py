"""
services/data_health_service.py
Tüm santral ve ortak veri kaynaklarının tamlık, tarih kapsamı, boşluk ve tazelik
durumunu minimum RAM tüketimiyle (yalnızca PyArrow şema/zaman sütunu ve SQLite sorguları)
denetleyen merkezi servis katmanı.
"""
from __future__ import annotations

import datetime
import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd
import pyarrow.parquet as pq

from config.data_paths import (
    oku_daily,
    oku_event,
    oku_imputed,
    oku_ortak,
    oku_scada,
)
from infrastructure.cache import safe_cache_data
from loaders.metadata_loader import load_turbine_metadata

def _borusan_uyumlu_aktif_santraller() -> List[str]:
    """Sağlık raporu kapsama listesi — BORUSAN_PLANTS ile uyumlu tutulur.

    EPİAŞ'taki Kıyıköy iki parçası ("... (Kirklareli)" / "... (Tekirdag)")
    aynı klasöre ("6 - Kiyikoy WPP") yazıldığı için parantezli anahtarlar
    klasör adına indirgenir ve tekrarlar atılır. Yedigöl/Aksu HES dahil
    tüm BORUSAN_PLANTS kayıtları raporda görünür (P0-10).
    """
    try:
        from services.epias_service import BORUSAN_PLANTS as _EP_PLANTS
        _sirali: List[str] = []
        _gorulen = set()
        for _p in _EP_PLANTS:
            _k = str((_p or {}).get("plant_key", "")).strip()
            if not _k:
                continue
            _klasor = _k.split("(")[0].strip()
            if _klasor and _klasor not in _gorulen:
                _gorulen.add(_klasor)
                _sirali.append(_klasor)
        if _sirali:
            def _sira(a: str):
                import re as _re
                _m = _re.match(r"^\s*(\d+)\s*-\s*", a)
                return (0, int(_m.group(1)), a) if _m else (1, 0, a)
            return sorted(_sirali, key=_sira)
    except Exception:
        pass
    return [
        "1 - Balabanli WPP",
        "2 - Bandirma WPP",
        "3 - Fuat WPP",
        "4 - Harmanlik WPP",
        "5 - Kartaldagi WPP",
        "6 - Kiyikoy WPP",
        "7 - Koru WPP",
        "8 - Mut WPP",
        "9 - Saros WPP",
        "10 - Pelit WPP",
        "Yedigol HPP",
        "Aksu HPP",
    ]


ACTIVE_PLANTS: List[str] = _borusan_uyumlu_aktif_santraller()


def _istanbul_today() -> datetime.date:
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("Europe/Istanbul")).date()
    except Exception:
        return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=3))).date()


def _fmt_date(d: Any) -> str:
    if d is None or pd.isna(d):
        return "—"
    if isinstance(d, (datetime.datetime, pd.Timestamp)):
        return d.strftime("%d.%m.%Y")
    if isinstance(d, datetime.date):
        return d.strftime("%d.%m.%Y")
    return str(d)


def _inspect_scada_light(plant_name: str, expected_turbs: int) -> Dict[str, Any]:
    """SCADA parquet dosyasının tamamını açmadan yalnızca PCTimeStamp + Turbine okur."""
    sc_path = str(oku_scada(plant_name))
    res: Dict[str, Any] = {
        "exists": False,
        "min_date": None,
        "max_date": None,
        "covered_days": 0,
        "calendar_days": 0,
        "missing_days": 0,
        "missing_dates_sample": [],
        "completeness_pct": 0.0,
        "has_temp_col": False,
        "stale_imputed": False,
        "stale_daily": False,
        "mtime": None,
    }
    if not os.path.exists(sc_path):
        return res

    res["exists"] = True
    sc_mtime = os.path.getmtime(sc_path)
    res["mtime"] = datetime.datetime.fromtimestamp(sc_mtime)

    try:
        pf = pq.ParquetFile(sc_path)
        names = pf.schema_arrow.names
        t_col = next(
            (c for c in names if any(k in c.lower() for k in ("pctimestamp", "timestamp", "time", "tarih"))),
            names[0],
        )
        res["has_temp_col"] = any(
            ("temp" in c.lower() or "sıcaklık" in c.lower() or "sicaklik" in c.lower())
            and not any(ex in c.lower() for ex in ("bearing", "gear", "gen", "phase", "oil", "stator", "trafo"))
            for c in names
        )
        read_cols = [t_col] + (["Turbine"] if "Turbine" in names else [])
        df = pd.read_parquet(sc_path, columns=read_cols)
        if df.empty:
            return res
        ts = pd.to_datetime(df[t_col], errors="coerce").dropna()
        if ts.empty:
            return res
        d_series = ts.dt.date
        min_d, max_d = d_series.min(), d_series.max()
        unique_days = set(d_series.unique())
        cal_days = max(1, (max_d - min_d).days + 1)
        all_days = {min_d + datetime.timedelta(days=i) for i in range(cal_days)}
        miss_days = sorted(all_days - unique_days)

        n_turbs = expected_turbs or (int(df["Turbine"].nunique()) if "Turbine" in df.columns else 1)
        exp_slots = max(1, n_turbs * cal_days * 144)
        comp_pct = min(100.0, round((len(ts) / exp_slots) * 100.0, 1))

        imp_path = str(oku_imputed(plant_name, "with_density"))
        ds_path = str(oku_daily(plant_name, ""))
        ev_path = str(oku_event(plant_name))
        ev_mtime = os.path.getmtime(ev_path) if os.path.exists(ev_path) else 0.0

        res.update(
            {
                "min_date": min_d,
                "max_date": max_d,
                "covered_days": len(unique_days),
                "calendar_days": cal_days,
                "missing_days": len(miss_days),
                "missing_dates_sample": [d.strftime("%d.%m.%Y") for d in miss_days[:12]],
                "completeness_pct": comp_pct,
                "stale_imputed": (not os.path.exists(imp_path)) or (sc_mtime > os.path.getmtime(imp_path)),
                "stale_daily": (not os.path.exists(ds_path)) or (max(sc_mtime, ev_mtime) > os.path.getmtime(ds_path)),
            }
        )
    except Exception:
        pass
    return res


def _inspect_event_light(plant_name: str) -> Dict[str, Any]:
    ev_path = str(oku_event(plant_name))
    res: Dict[str, Any] = {"exists": False, "min_date": None, "max_date": None, "count": 0, "iec_null_pct": 0.0}
    if not os.path.exists(ev_path):
        return res
    res["exists"] = True
    try:
        pf = pq.ParquetFile(ev_path)
        names = pf.schema_arrow.names
        tf_col = next((c for c in names if "time from" in c.lower() or "start" in c.lower()), None)
        tt_col = next((c for c in names if "time to" in c.lower() or "end" in c.lower()), None)
        cols = [c for c in (tf_col, tt_col, "Calculated Lost kWh (IEC)") if c and c in names]
        df = pd.read_parquet(ev_path, columns=cols) if cols else pd.DataFrame()
        res["count"] = len(df)
        if not df.empty and tf_col:
            ts1 = pd.to_datetime(df[tf_col], errors="coerce").dropna()
            if not ts1.empty:
                res["min_date"] = ts1.min().date()
                res["max_date"] = ts1.max().date()
            if tt_col:
                ts2 = pd.to_datetime(df[tt_col], errors="coerce").dropna()
                if not ts2.empty and (res["max_date"] is None or ts2.max().date() > res["max_date"]):
                    res["max_date"] = ts2.max().date()
        if not df.empty:
            if "Calculated Lost kWh (IEC)" in df.columns:
                res["iec_null_pct"] = round(float(df["Calculated Lost kWh (IEC)"].isna().mean() * 100.0), 1)
            else:
                res["iec_null_pct"] = 100.0
    except Exception:
        pass
    return res


def _inspect_epias_light(plant_name: str) -> Dict[str, Any]:
    local_p = Path("data") / "santraller" / plant_name / "epias_generation.parquet"
    res: Dict[str, Any] = {"exists": False, "min_date": None, "max_date": None, "rows": 0}
    if local_p.exists():
        try:
            df = pd.read_parquet(local_p, columns=["Timestamp"])
            if not df.empty:
                ts = pd.to_datetime(df["Timestamp"], errors="coerce").dropna()
                if not ts.empty:
                    res.update({"exists": True, "min_date": ts.min().date(), "max_date": ts.max().date(), "rows": len(ts)})
                    return res
        except Exception:
            pass
    return res


def _load_shared_tables() -> Dict[str, Any]:
    """Ortak Open-Meteo, Curtailment, Thermal, DGA, Major, Substation özetlerini tek seferde okur."""
    shared: Dict[str, Any] = {}

    # 1. Open-Meteo cache
    om_p = Path(str(oku_ortak("open_meteo_cache.parquet")))
    if om_p.exists():
        try:
            shared["open_meteo"] = pd.read_parquet(om_p, columns=["Plant", "PCTimeStamp"])
        except Exception:
            shared["open_meteo"] = pd.DataFrame()
    else:
        shared["open_meteo"] = pd.DataFrame()

    # 2. Curtailment
    curt_p = Path(str(oku_ortak("curtailment_intervals.parquet")))
    if curt_p.exists():
        try:
            pf = pq.ParquetFile(curt_p)
            cols = [c for c in ("sheet_name", "start_dt", "end_dt") if c in pf.schema_arrow.names]
            shared["curtailment"] = pd.read_parquet(curt_p, columns=cols)
        except Exception:
            shared["curtailment"] = pd.DataFrame()
    else:
        shared["curtailment"] = pd.DataFrame()

    # 3. Thermal daily
    th_p = Path(str(oku_ortak("termal"))) / "thermal_daily.parquet"
    if th_p.exists():
        try:
            pf = pq.ParquetFile(th_p)
            cols = [c for c in ("plant_id", "date", "Date", "timestamp") if c in pf.schema_arrow.names]
            shared["thermal"] = pd.read_parquet(th_p, columns=cols) if cols else pd.read_parquet(th_p)
        except Exception:
            shared["thermal"] = pd.DataFrame()
    else:
        shared["thermal"] = pd.DataFrame()

    # 4. DGA samples
    dga_p = Path("data") / "ortak" / "dga" / "dga_samples.parquet"
    if not dga_p.exists():
        dga_p = Path(str(oku_ortak("dga"))) / "dga_samples.parquet"
    if dga_p.exists():
        try:
            pf = pq.ParquetFile(dga_p)
            cols = [c for c in ("plant", "plant_id", "sample_date", "tarih") if c in pf.schema_arrow.names]
            shared["dga"] = pd.read_parquet(dga_p, columns=cols) if cols else pd.read_parquet(dga_p)
        except Exception:
            shared["dga"] = pd.DataFrame()
    else:
        shared["dga"] = pd.DataFrame()

    # 5. Major downtimes SQLite
    maj_db = Path(str(oku_ortak("major_downtimes.db")))
    shared["major"] = {}
    if maj_db.exists():
        try:
            conn = sqlite3.connect(str(maj_db), timeout=5.0)
            rows = conn.execute(
                "SELECT plant_id, COUNT(*), SUM(CASE WHEN is_ongoing=1 THEN 1 ELSE 0 END) "
                "FROM major_downtimes WHERE COALESCE(is_archived,0)=0 GROUP BY plant_id"
            ).fetchall()
            conn.close()
            for pid, cnt, ong in rows:
                shared["major"][str(pid)] = {"count": int(cnt or 0), "ongoing": int(ong or 0)}
        except Exception:
            pass

    # 6. Substation outages SQLite
    sub_db = Path(str(oku_ortak("substation_outages.db")))
    shared["substation"] = {}
    if sub_db.exists():
        try:
            conn = sqlite3.connect(str(sub_db), timeout=5.0)
            tbl = conn.execute("SELECT name FROM sqlite_master WHERE type='table' LIMIT 1").fetchone()
            if tbl:
                rows = conn.execute(f"SELECT plant_id, COUNT(*), MAX(start_time) FROM {tbl[0]} GROUP BY plant_id").fetchall()
                for pid, cnt, mx in rows:
                    shared["substation"][str(pid)] = {"count": int(cnt or 0), "max_date": str(mx or "")[:10]}
            conn.close()
        except Exception:
            pass

    return shared


@safe_cache_data(ttl=300, max_entries=2, show_spinner=False)
def build_system_data_health_report() -> Dict[str, Any]:
    """
    Tüm santraller ve ortak veri kaynakları için uçtan uca veri tamlığı ve tazelik raporu üretir.
    """
    today = _istanbul_today()
    meta_all = load_turbine_metadata() or {}
    shared = _load_shared_tables()

    df_om = shared["open_meteo"]
    df_curt = shared["curtailment"]
    df_th = shared["thermal"]
    df_dga = shared["dga"]

    plant_rows: List[Dict[str, Any]] = []
    alerts: List[Dict[str, str]] = []

    for plant in ACTIVE_PLANTS:
        n_turbs = len(meta_all.get(plant, {})) if isinstance(meta_all.get(plant), dict) else 0
        sc = _inspect_scada_light(plant, n_turbs)
        ev = _inspect_event_light(plant)
        ep = _inspect_epias_light(plant)

        # Open-Meteo match
        om_min, om_max, om_days = None, None, 0
        if not df_om.empty and "Plant" in df_om.columns:
            sub_om = df_om[df_om["Plant"] == plant]
            if not sub_om.empty:
                ts_om = pd.to_datetime(sub_om["PCTimeStamp"], errors="coerce").dropna()
                if not ts_om.empty:
                    om_min, om_max = ts_om.min().date(), ts_om.max().date()
                    om_days = int(ts_om.dt.date.nunique())

        # Curtailment match
        curt_cnt, curt_max = 0, None
        if not df_curt.empty and "sheet_name" in df_curt.columns:
            p_short = plant.split(" - ")[-1].replace(" WPP", "").strip().lower()
            sub_c = df_curt[df_curt["sheet_name"].astype(str).str.lower().str.contains(p_short, na=False)]
            curt_cnt = len(sub_c)
            if curt_cnt and "start_dt" in sub_c.columns:
                tc = pd.to_datetime(sub_c["start_dt"], errors="coerce").dropna()
                if not tc.empty:
                    curt_max = tc.max().date()

        # Thermal match
        th_cnt, th_max = 0, None
        if not df_th.empty and "plant_id" in df_th.columns:
            sub_t = df_th[df_th["plant_id"].astype(str) == plant]
            th_cnt = len(sub_t)
            dcol = next((c for c in ("date", "Date", "timestamp") if c in sub_t.columns), None)
            if th_cnt and dcol:
                tt = pd.to_datetime(sub_t[dcol], errors="coerce").dropna()
                if not tt.empty:
                    th_max = tt.max().date()

        # DGA match
        dga_cnt, dga_max = 0, None
        if not df_dga.empty:
            pcol = "plant_id" if "plant_id" in df_dga.columns else ("plant" if "plant" in df_dga.columns else None)
            if pcol:
                sub_d = df_dga[df_dga[pcol].astype(str) == plant]
                dga_cnt = len(sub_d)
                dcol = "sample_date" if "sample_date" in sub_d.columns else ("tarih" if "tarih" in sub_d.columns else None)
                if dga_cnt and dcol:
                    td = pd.to_datetime(sub_d[dcol], errors="coerce").dropna()
                    if not td.empty:
                        dga_max = td.max().date()

        maj = shared["major"].get(plant, {"count": 0, "ongoing": 0})
        sub_out = shared["substation"].get(plant, {"count": 0, "max_date": "—"})

        # Uyarı üretimi
        plant_issues: List[str] = []
        if not sc["exists"]:
            plant_issues.append("SCADA dosyası yok")
            alerts.append({"Seviye": "🔴 Kritik", "Santral": plant, "Kaynak": "10 Dk SCADA", "Detay": "scada.parquet bulunamadı."})
        else:
            if sc["missing_days"] > 0:
                plant_issues.append(f"SCADA {sc['missing_days']} eksik gün")
                alerts.append({
                    "Seviye": "🔴 Kritik" if sc["missing_days"] >= 5 else "🟡 Uyarı",
                    "Santral": plant,
                    "Kaynak": "10 Dk SCADA",
                    "Detay": f"{sc['missing_days']} gün eksik (Örn: {', '.join(sc['missing_dates_sample'][:5])})",
                })
            if not sc["has_temp_col"]:
                plant_issues.append("Ortam Sıcaklığı kolonu yok")
                alerts.append({"Seviye": "🟡 Uyarı", "Santral": plant, "Kaynak": "SCADA Sıcaklık", "Detay": "Ambient Temp kolonu eksik."})
            if sc["stale_imputed"] or sc["stale_daily"]:
                plant_issues.append("Türev özet bayat")
                alerts.append({"Seviye": "🟡 Uyarı", "Santral": plant, "Kaynak": "Önbellek Tazeliği", "Detay": f"imputed_stale={sc['stale_imputed']}, daily_stale={sc['stale_daily']}"})

        if not ev["exists"] or ev["count"] == 0:
            plant_issues.append("Event log yok")
            alerts.append({"Seviye": "🔴 Kritik", "Santral": plant, "Kaynak": "Event Log", "Detay": "Olay kaydı bulunamadı."})
        elif ev["iec_null_pct"] > 0:
            plant_issues.append(f"Event IEC %{ev['iec_null_pct']} boş")
            alerts.append({"Seviye": "🟡 Uyarı", "Santral": plant, "Kaynak": "Event IEC Kayıp", "Detay": f"Kayıtların %{ev['iec_null_pct']}'inde hesaplanan kayıp boş."})

        if om_days == 0:
            plant_issues.append("Open-Meteo yok")
            alerts.append({"Seviye": "🟡 Uyarı", "Santral": plant, "Kaynak": "Open-Meteo", "Detay": "Önbellekte kayıt bulunamadı."})

        if not ep["exists"]:
            plant_issues.append("EPİAŞ yok")
            alerts.append({"Seviye": "🟡 Uyarı", "Santral": plant, "Kaynak": "EPİAŞ Üretim", "Detay": "epias_generation.parquet bulunamadı."})

        if dga_cnt == 0 or (dga_max and (today - dga_max).days > 365):
            alerts.append({
                "Seviye": "🔵 Bilgi" if dga_cnt > 0 else "🟡 Uyarı",
                "Santral": plant,
                "Kaynak": "DGA Yağ Analizi",
                "Detay": "Kayıt yok." if dga_cnt == 0 else f"Son numune 1 yıldan eski ({_fmt_date(dga_max)}).",
            })

        status_badge = "🟢 Tam" if not plant_issues else ("🔴 Kritik" if any("yok" in x.lower() or "eksik gün" in x.lower() for x in plant_issues) else "🟡 Dikkat")

        plant_rows.append(
            {
                "Durum": status_badge,
                "Santral": plant,
                "Türbin": n_turbs,
                "SCADA Aralık": f"{_fmt_date(sc['min_date'])} – {_fmt_date(sc['max_date'])}",
                "SCADA Doluluk (%)": sc["completeness_pct"],
                "Eksik Gün": sc["missing_days"],
                "Event Aralık": f"{_fmt_date(ev['min_date'])} – {_fmt_date(ev['max_date'])}",
                "Event Adet": ev["count"],
                "Open-Meteo": f"{_fmt_date(om_min)} – {_fmt_date(om_max)}" if om_days else "Yok",
                "EPİAŞ": f"{_fmt_date(ep['min_date'])} – {_fmt_date(ep['max_date'])}" if ep["exists"] else "Yok",
                "YAT Kayıt": curt_cnt,
                "Majör (Aktif)": f"{maj['count']} ({maj['ongoing']})",
                "Termal Son": _fmt_date(th_max) if th_cnt else "Yok",
                "DGA Numune": f"{dga_cnt} ({_fmt_date(dga_max)})" if dga_cnt else "Yok",
                "Şalt Arıza": sub_out["count"],
                "Eksik / Uyarılar": ", ".join(plant_issues) if plant_issues else "Sorunsuz",
                "_missing_dates": sc["missing_dates_sample"],
            }
        )

    # Ortak / Sistem-geneli kaynaklar
    global_sources: List[Dict[str, Any]] = []
    global_specs = [
        ("ERA5 Rüzgar Sapma", str(oku_ortak("era5_turkey_wind_anomalies.parquet")), "parquet"),
        ("EPİAŞ Merkezi Gerçekleşen", str(oku_ortak("epias_realtime_generation.parquet")), "parquet"),
        ("Open-Meteo Merkezi DB", str(oku_ortak("open_meteo_cache.parquet")), "parquet"),
        ("Tahmin Doğrulama Logları", str(oku_ortak("forecast_logs.parquet")), "parquet"),
        ("Güç Eğrisi Kataloğu (PC)", str(oku_ortak("power_curves.parquet")), "parquet"),
        ("Aksiyon Takip DB", str(oku_ortak("actions.db")), "file"),
        ("Varlık Envanteri DB", str(oku_ortak("master_assets.db")), "file"),
        ("Periyodik Terminler", str(oku_ortak("periyodik_terminler.json")), "json_len"),
        ("Personel Eğitimleri", str(oku_ortak("personel_egitimler.json")), "json_len"),
        ("Taşeron Evrakları", str(oku_ortak("taseron_personel_evraklar.json")), "json_len"),
        ("Son Otomatik Senkron", str(oku_ortak("last_sync_status.json")), "file"),
    ]
    for label, path_str, kind in global_specs:
        exists = os.path.exists(path_str)
        size_kb = round(os.path.getsize(path_str) / 1024.0, 1) if exists else 0.0
        mtime_str = datetime.datetime.fromtimestamp(os.path.getmtime(path_str)).strftime("%d.%m.%Y %H:%M") if exists else "—"
        detail = "—"
        if exists and kind == "parquet":
            try:
                pf = pq.ParquetFile(path_str)
                detail = f"{pf.metadata.num_rows:,} satır"
            except Exception:
                detail = "Okunamadı"
        elif exists and kind == "json_len":
            try:
                obj = json.loads(Path(path_str).read_text(encoding="utf-8"))
                detail = f"{len(obj)} kayıt"
            except Exception:
                detail = "—"
        global_sources.append(
            {
                "Durum": "🟢 Mevcut" if exists and size_kb > 0 else "🔴 Eksik/Boş",
                "Veri Kaynağı": label,
                "Boyut (KB)": size_kb,
                "Detay": detail,
                "Son Güncelleme": mtime_str,
            }
        )

    return {
        "generated_at": _istanbul_today().strftime("%d.%m.%Y"),
        "plant_rows": plant_rows,
        "alerts": alerts,
        "global_sources": global_sources,
    }
