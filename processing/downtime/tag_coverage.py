"""Santral, OEM/Model ve SCADA Tag bazlı aylık veri kapsama analizi (cache destekli)."""

import os
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import pyarrow.parquet as pq
from infrastructure.cache import safe_cache_data

from config.data_paths import oku_event, oku_scada
from loaders.column_resolver import resolve_wind_speed_col
from loaders.metadata_loader import load_turbine_metadata, resolve_turbine_meta

_TAG_COVERAGE_SCHEMA_VER = 2

TURKISH_MONTHS = {
    1: "Ocak",
    2: "Şubat",
    3: "Mart",
    4: "Nisan",
    5: "Mayıs",
    6: "Haziran",
    7: "Temmuz",
    8: "Ağustos",
    9: "Eylül",
    10: "Ekim",
    11: "Kasım",
    12: "Aralık",
}

TAG_SPECS: List[Tuple[str, Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]] = [
    (
        "Güç (Active Power)",
        ("ActivePower_kW", "active_power_kw", "Production LatestAverage Total Active Power Avg."),
        ("activepower", "active power", "aktif güç", "active_power", "total active power"),
        ("possible", "reactive", "reaktif", "limit"),
    ),
    (
        "Rüzgâr (Wind Speed)",
        ("WindSpeed_ms", "wind_speed_ms", "Ambient WindSpeed Avg."),
        ("windspeed", "wind speed", "wind_speed", "rüzgar hızı", "ruzgar hizi"),
        ("dir", "yön", "yon", "std", "stddev", "std_dev", "deviation", "min", "max"),
    ),
    (
        "Sıcaklık (Ambient Temp)",
        ("AmbientTemp_C", "ambient_temp_c", "Ambient Temp. Avg."),
        ("ambienttemp", "ambient temp", "dış ortam", "sicaklik", "temperature"),
        ("phase", "bearing", "gear", "gen"),
    ),
    (
        "Power Limit",
        ("ActivePowerLimit_kW", "active_power_limit_kw"),
        ("activepowerlimit", "active power limit", "power limit", "power_limit"),
        (),
    ),
    (
        "Derate State",
        ("Grid Production Power InternalDerateState",),
        ("internalderatestate", "deratestate", "derate_state"),
        (),
    ),
    (
        "Derate Time",
        ("Grid Production Power InternalDerateTime",),
        ("internalderatetime", "deratetime", "derate_time"),
        (),
    ),
    (
        "Run Hours",
        ("HourCounters Average Run Avg.",),
        ("hourcounters average run", "run avg", "run_hours"),
        (),
    ),
]


def _file_sig(path: str) -> Tuple[float, int]:
    if path and os.path.isfile(path):
        stt = os.stat(path)
        return (stt.st_mtime, stt.st_size)
    return (0.0, 0)


def _match_tag_columns(schema_names: List[str]) -> Dict[str, Optional[str]]:
    """Parquet şemasından kanonik SCADA tag sütunlarını deterministik eşleştirir."""
    matched: Dict[str, Optional[str]] = {}
    lower_map = {col: str(col).lower() for col in schema_names}
    for label, canon_exact, inc_keys, exc_keys in TAG_SPECS:
        if label == "Rüzgâr (Wind Speed)":
            matched[label] = resolve_wind_speed_col(schema_names)
            continue

        found = next((c for c in canon_exact if c in schema_names), None)
        if found is None:
            for col in schema_names:
                cl = lower_map[col]
                if any(k in cl for k in inc_keys) and not any(ex in cl for ex in exc_keys):
                    found = col
                    break
        matched[label] = found
    return matched


def _fmt_scada_cell(non_null_cnt: int, expected_cnt: int, col_exists: bool) -> str:
    if not col_exists:
        return "❌ Yok"
    if expected_cnt <= 0:
        return f"✅ {non_null_cnt:,}" if non_null_cnt > 0 else "❌ 0"
    pct = (non_null_cnt / expected_cnt) * 100.0
    if non_null_cnt == 0:
        return "❌ %0 (0)"
    if pct >= 99.5:
        return f"✅ %100 ({non_null_cnt:,})"
    if pct >= 85.0:
        return f"⚠️ %{pct:.0f} ({non_null_cnt:,})"
    return f"🔸 %{pct:.1f} ({non_null_cnt:,})"


def _fmt_event_cell(ev_cnt: int, ev_turbs: int) -> str:
    if ev_cnt <= 0:
        return "❌ 0"
    return f"✅ {ev_cnt:,} ({ev_turbs}t)"


def _split_oems_by_model(plant_meta: Dict[str, Any]) -> Dict[str, bool]:
    """Aynı üretici altında birden fazla türbin modeli varsa (ör. Bandırma V90/V112) True döner."""
    oem_models: Dict[str, set] = {}
    if not isinstance(plant_meta, dict):
        return {}
    for v in plant_meta.values():
        if not isinstance(v, dict):
            continue
        oem = str(v.get("oem") or v.get("manufacturer") or "Diğer").strip() or "Diğer"
        mdl = str(v.get("model") or "").strip()
        if mdl:
            oem_models.setdefault(oem, set()).add(mdl)
    return {oem: len(mdls) > 1 for oem, mdls in oem_models.items()}


def _group_label_for_entry(entry: Optional[Dict[str, Any]], split_oems: Dict[str, bool], fallback: str = "Genel") -> str:
    if not isinstance(entry, dict):
        return fallback
    oem = str(entry.get("oem") or entry.get("manufacturer") or "").strip() or fallback
    mdl = str(entry.get("model") or "").strip()
    if split_oems.get(oem) and mdl:
        return f"{oem} — {mdl}"
    return oem


def _oem_turbine_counts(plant_meta: Dict[str, Any]) -> Dict[str, int]:
    """Türbin sayılarını OEM (çoklu model varsa 'OEM — Model') bazında döner."""
    counts: Dict[str, int] = {}
    if not isinstance(plant_meta, dict):
        return counts
    split_oems = _split_oems_by_model(plant_meta)
    for v in plant_meta.values():
        if not isinstance(v, dict):
            continue
        grp = _group_label_for_entry(v, split_oems, fallback="Diğer")
        counts[grp] = counts.get(grp, 0) + 1
    return dict(sorted(counts.items()))


@safe_cache_data(show_spinner=False, ttl=3600)
def _compute_plant_tag_coverage_cached(
    plant_name: str,
    scada_sig: Tuple[float, int],
    event_sig: Tuple[float, int],
    schema_ver: int = _TAG_COVERAGE_SCHEMA_VER,
) -> Dict[str, Any]:
    del schema_ver
    meta_all = load_turbine_metadata()
    plant_meta = meta_all.get(plant_name, {})
    split_oems = _split_oems_by_model(plant_meta)
    oem_counts = _oem_turbine_counts(plant_meta)
    if not oem_counts:
        oem_counts = {"Genel": 0}

    scada_path = str(oku_scada(plant_name))
    event_path = str(oku_event(plant_name))

    has_scada = scada_sig[1] > 0 and os.path.isfile(scada_path)
    has_event = event_sig[1] > 0 and os.path.isfile(event_path)

    tag_cols: Dict[str, Optional[str]] = {lbl: None for lbl, _, _, _ in TAG_SPECS}
    sc_df = pd.DataFrame()
    if has_scada:
        schema_names = pq.read_schema(scada_path).names
        tag_cols = _match_tag_columns(schema_names)
        read_cols = [c for c in ["PCTimeStamp", "Turbine"] if c in schema_names]
        for c in tag_cols.values():
            if c and c not in read_cols:
                read_cols.append(c)
        sc_df = pd.read_parquet(scada_path, columns=read_cols)
        if not sc_df.empty and "PCTimeStamp" in sc_df.columns:
            sc_df["PCTimeStamp"] = pd.to_datetime(sc_df["PCTimeStamp"], errors="coerce")
            sc_df = sc_df.dropna(subset=["PCTimeStamp"])
            sc_df["YM"] = sc_df["PCTimeStamp"].dt.to_period("M")

    ev_df = pd.DataFrame()
    if has_event:
        ev_schema = pq.read_schema(event_path).names
        ev_cols = [c for c in ["Turbine", "Time from", "Time to"] if c in ev_schema]
        if len(ev_cols) == 3:
            ev_df = pd.read_parquet(event_path, columns=ev_cols)
            ev_df["Time from"] = pd.to_datetime(ev_df["Time from"], errors="coerce")
            ev_df["Time to"] = pd.to_datetime(ev_df["Time to"], errors="coerce")
            ev_df = ev_df.dropna(subset=["Time from", "Time to"])

    # Türbin -> OEM/Model grup eşleştirmesi
    all_turbs = set()
    if not sc_df.empty and "Turbine" in sc_df.columns:
        all_turbs |= set(sc_df["Turbine"].dropna().astype(str).unique())
    if not ev_df.empty and "Turbine" in ev_df.columns:
        all_turbs |= set(ev_df["Turbine"].dropna().astype(str).unique())

    fallback_grp = next(iter(oem_counts.keys()))
    turb_to_group: Dict[str, str] = {}
    for t in all_turbs:
        entry = resolve_turbine_meta(plant_meta, t)
        turb_to_group[t] = _group_label_for_entry(entry, split_oems, fallback=fallback_grp)

    if not sc_df.empty and "Turbine" in sc_df.columns:
        sc_df["OEM"] = sc_df["Turbine"].astype(str).map(turb_to_group)
    if not ev_df.empty and "Turbine" in ev_df.columns:
        ev_df["OEM"] = ev_df["Turbine"].astype(str).map(turb_to_group)

    # Tüm gözlenen aylar (santral genelinde)
    periods = set()
    if not sc_df.empty and "YM" in sc_df.columns:
        periods |= set(sc_df["YM"].dropna().unique())
    if not ev_df.empty:
        ev_min = ev_df["Time from"].min()
        ev_max = ev_df["Time to"].max()
        if pd.notna(ev_min) and pd.notna(ev_max) and ev_max >= ev_min:
            for p in pd.period_range(ev_min.to_period("M"), ev_max.to_period("M"), freq="M"):
                ms = p.to_timestamp()
                me = ms + pd.offsets.MonthBegin(1)
                if ((ev_df["Time from"] < me) & (ev_df["Time to"] > ms)).any():
                    periods.add(p)
    sorted_periods = sorted(periods)

    oem_tables: Dict[str, pd.DataFrame] = {}
    oem_summaries: Dict[str, Dict[str, Any]] = {}

    for oem, nturb in oem_counts.items():
        sc_o = sc_df[sc_df["OEM"] == oem] if (not sc_df.empty and "OEM" in sc_df.columns) else pd.DataFrame()
        ev_o = ev_df[ev_df["OEM"] == oem] if (not ev_df.empty and "OEM" in ev_df.columns) else pd.DataFrame()

        tag_month_counts: Dict[str, Dict[Any, int]] = {}
        for lbl, _, _, _ in TAG_SPECS:
            col = tag_cols.get(lbl)
            if col and not sc_o.empty and col in sc_o.columns:
                cnt_s = sc_o[col].notna().groupby(sc_o["YM"]).sum()
                tag_month_counts[lbl] = {k: int(v) for k, v in cnt_s.items()}
            else:
                tag_month_counts[lbl] = {}

        month_span_map: Dict[Any, str] = {}
        if not sc_o.empty and "PCTimeStamp" in sc_o.columns:
            sp_g = sc_o.groupby("YM").agg(
                d_min=("PCTimeStamp", lambda s: s.min().day),
                d_max=("PCTimeStamp", lambda s: s.max().day),
                n_t=("Turbine", "nunique"),
            )
            for p_k, r_v in sp_g.iterrows():
                month_span_map[p_k] = f"{int(r_v['d_min']):02d}–{int(r_v['d_max']):02d} ({int(r_v['n_t'])}t)"

        present_tags = [lbl for lbl, _, _, _ in TAG_SPECS if tag_cols.get(lbl) is not None]
        missing_tags = [lbl for lbl, _, _, _ in TAG_SPECS if tag_cols.get(lbl) is None]

        rows = []
        ev_months = 0
        sc_months = 0
        for p in sorted_periods:
            ms = p.to_timestamp()
            me = ms + pd.offsets.MonthBegin(1)
            expected = nturb * ms.days_in_month * 144 if nturb > 0 else 0

            if not ev_o.empty:
                ev_m = ev_o[(ev_o["Time from"] < me) & (ev_o["Time to"] > ms)]
                ev_cnt = len(ev_m)
                ev_t = int(ev_m["Turbine"].nunique()) if ev_cnt > 0 else 0
            else:
                ev_cnt = 0
                ev_t = 0
            if ev_cnt > 0:
                ev_months += 1

            ay_lbl = f"{p.year}-{p.month:02d} ({TURKISH_MONTHS.get(p.month, p.month)})"
            row: Dict[str, Any] = {
                "Ay": ay_lbl,
                "SCADA Gün / Türbin": month_span_map.get(p, "—"),
                "Beklenen Dilim": f"{expected:,}" if expected > 0 else "—",
                "Event Log": _fmt_event_cell(ev_cnt, ev_t),
            }
            month_has_scada = False
            for lbl, _, _, _ in TAG_SPECS:
                col_exists = tag_cols.get(lbl) is not None
                nn = tag_month_counts[lbl].get(p, 0)
                if nn > 0:
                    month_has_scada = True
                row[lbl] = _fmt_scada_cell(nn, expected, col_exists)
            if month_has_scada:
                sc_months += 1
            rows.append(row)

        oem_tables[oem] = pd.DataFrame(rows)
        oem_summaries[oem] = {
            "turbines": nturb,
            "has_scada": not sc_o.empty,
            "has_event": not ev_o.empty,
            "sc_months": sc_months,
            "ev_months": ev_months,
            "tags_present": len(present_tags),
            "tags_total": len(TAG_SPECS),
            "missing_tags": missing_tags,
        }

    return {
        "plant_name": plant_name,
        "has_scada": has_scada,
        "has_event": has_event,
        "oem_tables": oem_tables,
        "oem_summaries": oem_summaries,
        "tag_cols": tag_cols,
    }


def get_plant_monthly_tag_coverage(plant_name: str) -> Dict[str, Any]:
    """Santralin aylık SCADA tag ve Event Log kapsamasını (cache'li) döndürür."""
    scada_sig = _file_sig(str(oku_scada(plant_name)))
    event_sig = _file_sig(str(oku_event(plant_name)))
    return _compute_plant_tag_coverage_cached(plant_name, scada_sig, event_sig, _TAG_COVERAGE_SCHEMA_VER)


@safe_cache_data(show_spinner=False, ttl=3600)
def _compute_month_drilldown_cached(
    plant_name: str,
    ym_str: str,
    oem_filter: Optional[str],
    scada_sig: Tuple[float, int],
    schema_ver: int = _TAG_COVERAGE_SCHEMA_VER,
) -> Dict[str, pd.DataFrame]:
    """Seçili ay için Tag bazlı tarih aralığı ve Türbin bazlı doluluk tablosu üretir."""
    del schema_ver
    scada_path = str(oku_scada(plant_name))
    if scada_sig[1] <= 0 or not os.path.isfile(scada_path):
        return {"df_tags": pd.DataFrame(), "df_turbines": pd.DataFrame()}

    meta_all = load_turbine_metadata()
    plant_meta = meta_all.get(plant_name, {})
    split_oems = _split_oems_by_model(plant_meta)
    oem_counts = _oem_turbine_counts(plant_meta)

    schema_names = pq.read_schema(scada_path).names
    tag_cols = _match_tag_columns(schema_names)
    read_cols = [c for c in ["PCTimeStamp", "Turbine"] if c in schema_names]
    for c in tag_cols.values():
        if c and c not in read_cols:
            read_cols.append(c)

    p_per = pd.Period(ym_str, freq="M")
    ms = p_per.to_timestamp()
    me = ms + pd.offsets.MonthBegin(1)

    df = pd.read_parquet(scada_path, columns=read_cols)
    df["PCTimeStamp"] = pd.to_datetime(df["PCTimeStamp"], errors="coerce")
    df = df[(df["PCTimeStamp"] >= ms) & (df["PCTimeStamp"] < me)].copy()

    if oem_filter and "Turbine" in df.columns:
        df = df[df["Turbine"].astype(str).map(
            lambda t: _group_label_for_entry(resolve_turbine_meta(plant_meta, t), split_oems, fallback="")
        ) == oem_filter]

    nturb = oem_counts.get(oem_filter, 0) if oem_filter else sum(oem_counts.values())
    if nturb <= 0 and "Turbine" in df.columns:
        nturb = int(df["Turbine"].nunique())
    exp_per_turb = ms.days_in_month * 144
    exp_total = nturb * exp_per_turb

    tag_rows = []
    for lbl, _, _, _ in TAG_SPECS:
        col = tag_cols.get(lbl)
        if not col or col not in df.columns or df.empty:
            tag_rows.append({"Etiket": lbl, "Dolu": "0", "Doluluk": "❌ Yok" if not col else "❌ %0", "İlk Veri": "—", "Son Veri": "—"})
            continue
        valid = df.loc[df[col].notna(), "PCTimeStamp"]
        nn = len(valid)
        pct = (nn / exp_total * 100.0) if exp_total > 0 else 0.0
        tag_rows.append({
            "Etiket": lbl,
            "Dolu": f"{nn:,} / {exp_total:,}" if exp_total > 0 else f"{nn:,}",
            "Doluluk": f"%{pct:.1f}",
            "İlk Veri": valid.min().strftime("%d.%m %H:%M") if nn > 0 else "—",
            "Son Veri": valid.max().strftime("%d.%m %H:%M") if nn > 0 else "—",
        })

    turb_rows = []
    if not df.empty and "Turbine" in df.columns:
        present_tag_items = [(lbl, c) for lbl, c in tag_cols.items() if c and c in df.columns]
        for turb, g_t in df.groupby("Turbine"):
            n_rows = len(g_t)
            pct_t = (n_rows / exp_per_turb * 100.0) if exp_per_turb > 0 else 0.0
            eksik_tags = []
            for lbl, c in present_tag_items:
                nn_t = int(g_t[c].notna().sum())
                if nn_t < exp_per_turb * 0.995:
                    eksik_tags.append(f"{lbl} (%{(nn_t / exp_per_turb * 100.0):.0f})")
            turb_rows.append({
                "Türbin": str(turb),
                "Satır": f"{n_rows:,} / {exp_per_turb:,}",
                "Doluluk": f"%{pct_t:.1f}",
                "İlk Veri": g_t["PCTimeStamp"].min().strftime("%d.%m %H:%M"),
                "Son Veri": g_t["PCTimeStamp"].max().strftime("%d.%m %H:%M"),
                "Eksik Tagler": ", ".join(eksik_tags) if eksik_tags else "✅ Tam",
            })

    return {
        "df_tags": pd.DataFrame(tag_rows),
        "df_turbines": pd.DataFrame(turb_rows),
    }


def get_plant_month_drilldown(
    plant_name: str,
    ym_str: str,
    oem_filter: Optional[str] = None,
) -> Dict[str, pd.DataFrame]:
    """Seçili santral + ay (+ isteğe bağlı OEM/Model) için eksik veri kaynağı detayını döndürür."""
    scada_sig = _file_sig(str(oku_scada(plant_name)))
    return _compute_month_drilldown_cached(plant_name, ym_str, oem_filter, scada_sig, _TAG_COVERAGE_SCHEMA_VER)
