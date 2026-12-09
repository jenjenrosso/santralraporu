"""
Santral & Üretici (OEM) Bazlı Veri Varlığı ve Sağlık Matrisi Servisi.
Karma filolu sahalarda (Kıyıköy: Gamesa/Vestas, Balabanlı: Siemens/Nordex)
10 dk SCADA ve Event Log veri kapsamlarını (tarih aralığı, kayıt sayısı, son yükleme)
yalnızca gerekli sütunları okuyarak (düşük RAM) üretici bazında ayrı ayrı hesaplar.
"""

import datetime
import os
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import pyarrow.parquet as pq
from infrastructure.cache import safe_cache_data

from config.data_paths import oku_event, oku_scada
from config.plant_registry import list_plants
from loaders.event_processor import normalize_turbine_code
from loaders.metadata_loader import load_turbine_metadata, resolve_turbine_meta
from processing.downtime.registry import list_engines_for_plant


def _summarize_single_parquet_duckdb(
    path: str, candidate_time_cols: Tuple[str, ...]
) -> Dict[str, Tuple[int, Optional[pd.Timestamp], Optional[pd.Timestamp]]]:
    """
    Parquet dosyasını RAM'e açmadan DuckDB ile türbin bazlı (count, min_time, max_time)
    özetler; normalize_turbine_code yalnızca benzersiz ~30 türbin adına uygulanır.
    """
    try:
        schema_names = pq.ParquetFile(path).schema_arrow.names
    except Exception:
        return {}

    has_turb = "Turbine" in schema_names
    time_col = next((c for c in candidate_time_cols if c in schema_names), None)
    if time_col is None:
        time_col = next(
            (c for c in schema_names if any(k in c.lower() for k in ("timestamp", "time", "date", "tarih"))),
            None,
        )
    if not has_turb and not time_col:
        return {}

    agg_map: Dict[str, Tuple[int, Optional[pd.Timestamp], Optional[pd.Timestamp]]] = {}
    try:
        import duckdb

        safe_path = path.replace("'", "''")
        if has_turb and time_col:
            sql = (
                f'SELECT CAST("Turbine" AS VARCHAR), COUNT(*), '
                f'MIN(TRY_CAST("{time_col}" AS TIMESTAMP)), '
                f'MAX(TRY_CAST("{time_col}" AS TIMESTAMP)) '
                f"FROM read_parquet('{safe_path}') GROUP BY 1"
            )
            rows = duckdb.query(sql).fetchall()
            for raw_t, cnt, tmin, tmax in rows:
                nt = normalize_turbine_code(raw_t)
                ts_min = pd.to_datetime(tmin, errors="coerce") if tmin is not None else None
                ts_max = pd.to_datetime(tmax, errors="coerce") if tmax is not None else None
                prev_cnt, prev_min, prev_max = agg_map.get(nt, (0, None, None))
                new_cnt = prev_cnt + int(cnt or 0)
                new_min = min([x for x in (prev_min, ts_min) if x is not None and pd.notna(x)], default=None)
                new_max = max([x for x in (prev_max, ts_max) if x is not None and pd.notna(x)], default=None)
                agg_map[nt] = (new_cnt, new_min, new_max)
            return agg_map
    except Exception:
        pass

    # Fallback: sadece benzersiz türbin değerleri üzerinde normalize et
    cols_to_read = ([c for c in ("Turbine", time_col) if c])
    df = pd.read_parquet(path, columns=cols_to_read)
    if df.empty or "Turbine" not in df.columns:
        return {}
    uniq_map = {v: normalize_turbine_code(v) for v in df["Turbine"].dropna().unique()}
    df["_nt"] = df["Turbine"].map(uniq_map).fillna("")
    if time_col:
        df["_time"] = pd.to_datetime(df[time_col], errors="coerce")
        grp = df.groupby("_nt", sort=False)["_time"].agg(["size", "min", "max"])
        for nt, row in grp.iterrows():
            agg_map[str(nt)] = (
                int(row["size"]),
                row["min"] if pd.notna(row["min"]) else None,
                row["max"] if pd.notna(row["max"]) else None,
            )
    else:
        for nt, cnt in df["_nt"].value_counts().items():
            agg_map[str(nt)] = (int(cnt), None, None)
    return agg_map


@safe_cache_data(show_spinner=False, max_entries=32)
def _summarize_plant_parquets(
    plant_id: str,
    scada_path: str,
    scada_mtime: float,
    event_path: str,
    event_mtime: float,
    oem_turbines_items: Tuple[Tuple[str, Tuple[str, ...]], ...],
) -> Dict[str, Dict[str, Any]]:
    """Dosya mtime'ına bağlı önbellekle üretici bazlı SCADA ve Event özetini çıkarır."""
    scada_agg = _summarize_single_parquet_duckdb(
        scada_path, ("PCTimeStamp", "Timestamp", "DateTime", "Date Time", "Date", "Time", "Tarih")
    ) if scada_mtime > 0 else {}
    event_agg = _summarize_single_parquet_duckdb(
        event_path, ("Time from", "Start Date", "Timestamp")
    ) if event_mtime > 0 else {}

    def _collect(agg: Dict[str, Tuple[int, Optional[pd.Timestamp], Optional[pd.Timestamp]]], turb_set: set):
        cnt = 0
        mins = []
        maxs = []
        for t in turb_set:
            if t in agg:
                c, tmin, tmax = agg[t]
                cnt += c
                if tmin is not None and pd.notna(tmin):
                    mins.append(tmin)
                if tmax is not None and pd.notna(tmax):
                    maxs.append(tmax)
        if cnt > 0 and mins and maxs:
            return cnt, f"{min(mins):%d.%m.%Y} – {max(maxs):%d.%m.%Y}"
        return cnt, "—"

    out: Dict[str, Dict[str, Any]] = {}
    for oem_name, turb_tuple in oem_turbines_items:
        turb_set = set(turb_tuple)
        s_cnt, s_range = _collect(scada_agg, turb_set)
        e_cnt, e_range = _collect(event_agg, turb_set)
        out[oem_name] = {
            "scada_rows": s_cnt,
            "scada_range": s_range,
            "event_rows": e_cnt,
            "event_range": e_range,
        }

    return out


def get_plant_fleet_groups(
    plant_id: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """
    Santralin üretici (OEM) veya farklı kapasiteli alt-filo gruplarını döner.
    Örn:
      - Kıyıköy -> Gamesa (WTG01–WTG14), Vestas (WTG15–WTG34)
      - Balabanlı -> Siemens (...), Nordex (...)
      - Bandırma -> Vestas — V90 (WTG01–WTG20), Vestas — V112 (WTG21–WTG29)
      - Tek üreticili / tek model sahalar -> tek grup
    """
    meta = metadata if metadata is not None else load_turbine_metadata()
    oem_items = list_engines_for_plant(plant_id, metadata=meta)
    if not oem_items:
        return []

    plant_meta = meta.get(plant_id, {}) if isinstance(meta, dict) else {}
    def _me(_t):
        _e = resolve_turbine_meta(plant_meta, _t)
        if isinstance(_e, dict) and _e:
            return _e
        _d = plant_meta.get(_t) if isinstance(plant_meta, dict) else None
        return _d if isinstance(_d, dict) else {}
    expanded_groups: List[Dict[str, Any]] = []
    for item in oem_items:
        oem_name = item["oem"]
        turbs = sorted(item["turbines"])
        _entries = {t: _me(t) for t in turbs}
        caps = {
            _entries[t].get("capacity_kw")
            for t in turbs
            if _entries[t].get("capacity_kw")
        }
        if oem_name == "Vestas" and len(caps) > 1:
            by_mdl: Dict[str, List[str]] = {}
            for t in turbs:
                mdl = str(_entries[t].get("model", "")).strip() or "Diğer"
                by_mdl.setdefault(mdl, []).append(t)
            for mdl in sorted(by_mdl.keys()):
                m_turbs = sorted(by_mdl[mdl])
                t_r = f"{m_turbs[0]}–{m_turbs[-1]}" if len(m_turbs) > 1 else m_turbs[0]
                expanded_groups.append({
                    "group_key": f"{oem_name} — {mdl}",
                    "short_label": f"{oem_name} {mdl}",
                    "label": f"{oem_name} — {mdl} ({t_r})",
                    "turbine_range": t_r,
                    "oem": oem_name,
                    "turbines": m_turbs,
                })
        else:
            t_r = f"{turbs[0]}–{turbs[-1]}" if len(turbs) > 1 else (turbs[0] if turbs else "")
            lbl = f"{oem_name} ({t_r})" if len(oem_items) > 1 and t_r else oem_name
            expanded_groups.append({
                "group_key": oem_name,
                "short_label": oem_name,
                "label": lbl,
                "turbine_range": t_r,
                "oem": oem_name,
                "turbines": turbs,
            })
    return expanded_groups


def _query_parquet_turbine_stats(
    path: str,
    start_time_candidates: Tuple[str, ...],
    end_time_candidates: Optional[Tuple[str, ...]] = None,
    include_tag_counts: bool = False,
) -> Tuple[Dict[str, Tuple[int, Optional[pd.Timestamp], Optional[pd.Timestamp], Dict[str, int]]], List[str]]:
    """
    Parquet dosyasını RAM'e açmadan DuckDB ile tek taramada türbin bazlı
    (satır sayısı, min_zaman, max_zaman, dolu_tag_sayıları) özetler.
    """
    try:
        schema_names = pq.ParquetFile(path).schema_arrow.names
    except Exception:
        return {}, []

    has_turb = "Turbine" in schema_names
    start_col = next((c for c in start_time_candidates if c in schema_names), None)
    if start_col is None:
        start_col = next(
            (c for c in schema_names if any(k in c.lower() for k in ("timestamp", "time from", "time", "date", "tarih"))),
            None,
        )
    end_col = None
    if end_time_candidates:
        end_col = next((c for c in end_time_candidates if c in schema_names), None)
    if end_col is None:
        end_col = start_col

    exclude_cols = {c for c in (start_col, end_col, "Turbine") if c}
    tag_cols = sorted([c for c in schema_names if c not in exclude_cols]) if include_tag_counts else []

    if not has_turb and not start_col:
        return {}, tag_cols

    def _qident(name: str) -> str:
        return '"' + str(name).replace('"', '""') + '"'

    agg_map: Dict[str, Tuple[int, Optional[pd.Timestamp], Optional[pd.Timestamp], Dict[str, int]]] = {}
    try:
        import duckdb

        safe_path = path.replace("'", "''")
        if has_turb and start_col:
            max_expr = (
                f'MAX(COALESCE(TRY_CAST({_qident(end_col)} AS TIMESTAMP), TRY_CAST({_qident(start_col)} AS TIMESTAMP)))'
                if end_col and end_col != start_col
                else f'MAX(TRY_CAST({_qident(start_col)} AS TIMESTAMP))'
            )
            tag_exprs = [f'COUNT({_qident(tc)})' for tc in tag_cols]
            select_parts = [
                'CAST("Turbine" AS VARCHAR)',
                'COUNT(*)',
                f'MIN(TRY_CAST({_qident(start_col)} AS TIMESTAMP))',
                max_expr,
            ] + tag_exprs
            sql = f"SELECT {', '.join(select_parts)} FROM read_parquet('{safe_path}') GROUP BY 1"
            rows = duckdb.query(sql).fetchall()
            for row in rows:
                raw_t, cnt, tmin, tmax = row[0], row[1], row[2], row[3]
                nt = normalize_turbine_code(raw_t)
                ts_min = pd.to_datetime(tmin, errors="coerce") if tmin is not None else None
                ts_max = pd.to_datetime(tmax, errors="coerce") if tmax is not None else None
                prev_cnt, prev_min, prev_max, prev_tags = agg_map.get(nt, (0, None, None, {}))
                new_cnt = prev_cnt + int(cnt or 0)
                new_min = min([x for x in (prev_min, ts_min) if x is not None and pd.notna(x)], default=None)
                new_max = max([x for x in (prev_max, ts_max) if x is not None and pd.notna(x)], default=None)
                merged_tags = dict(prev_tags)
                for idx_t, tc in enumerate(tag_cols):
                    tc_cnt = int(row[4 + idx_t] or 0)
                    if tc_cnt > 0:
                        merged_tags[tc] = merged_tags.get(tc, 0) + tc_cnt
                agg_map[nt] = (new_cnt, new_min, new_max, merged_tags)
            return agg_map, tag_cols
    except Exception:
        pass

    # Pandas fallback (yalnızca gerekli sütunları okur)
    cols_to_read = list(dict.fromkeys([c for c in ("Turbine", start_col, end_col) if c] + tag_cols))
    df = pd.read_parquet(path, columns=cols_to_read)
    if df.empty or "Turbine" not in df.columns:
        return {}, tag_cols
    uniq_map = {v: normalize_turbine_code(v) for v in df["Turbine"].dropna().unique()}
    df["_nt"] = df["Turbine"].map(uniq_map).fillna("")
    if start_col:
        df["_t_start"] = pd.to_datetime(df[start_col], errors="coerce")
        if end_col and end_col != start_col:
            df["_t_end"] = pd.to_datetime(df[end_col], errors="coerce").combine_first(df["_t_start"])
        else:
            df["_t_end"] = df["_t_start"]
    for nt, grp in df.groupby("_nt", sort=False):
        t_min = grp["_t_start"].min() if start_col else None
        t_max = grp["_t_end"].max() if start_col else None
        t_counts = {tc: int(grp[tc].notna().sum()) for tc in tag_cols if int(grp[tc].notna().sum()) > 0}
        agg_map[str(nt)] = (
            int(len(grp)),
            t_min if pd.notna(t_min) else None,
            t_max if pd.notna(t_max) else None,
            t_counts,
        )
    return agg_map, tag_cols


@safe_cache_data(show_spinner=False, max_entries=32)
def _cached_plant_data_summary_by_group(
    plant_id: str,
    scada_path: str,
    scada_mtime: float,
    event_path: str,
    event_mtime: float,
    groups_tuple: Tuple[Tuple[str, str, str, str, Tuple[str, ...]], ...],
) -> Dict[str, Any]:
    """mtime bazlı önbellekli, tek taramalı OEM/alt-filo SCADA + Event detay özeti."""
    scada_stats, all_scada_tags = (
        _query_parquet_turbine_stats(
            scada_path,
            ("PCTimeStamp", "Timestamp", "DateTime", "Date Time", "Date", "Time", "Tarih"),
            include_tag_counts=True,
        )
        if scada_mtime > 0
        else ({}, [])
    )
    event_stats, _ = (
        _query_parquet_turbine_stats(
            event_path,
            ("Time from", "Start Date", "Timestamp"),
            end_time_candidates=("Time to", "End Date", "Time from"),
            include_tag_counts=False,
        )
        if event_mtime > 0
        else ({}, [])
    )

    def _agg_for_turbines(
        stats_map: Dict[str, Tuple[int, Optional[pd.Timestamp], Optional[pd.Timestamp], Dict[str, int]]],
        allowed: Optional[set],
    ) -> Dict[str, Any]:
        rows = 0
        mins: List[pd.Timestamp] = []
        maxs: List[pd.Timestamp] = []
        present_turbs: List[str] = []
        tag_totals: Dict[str, int] = {}
        for t_code, (cnt, tmin, tmax, t_tags) in stats_map.items():
            if not t_code:
                continue
            if allowed is not None and t_code not in allowed:
                continue
            rows += cnt
            if cnt > 0:
                present_turbs.append(t_code)
            if tmin is not None and pd.notna(tmin):
                mins.append(tmin)
            if tmax is not None and pd.notna(tmax):
                maxs.append(tmax)
            for tc, tc_cnt in t_tags.items():
                if tc_cnt > 0:
                    tag_totals[tc] = tag_totals.get(tc, 0) + tc_cnt
        return {
            "rows": rows,
            "min_date": min(mins) if mins else None,
            "max_date": max(maxs) if maxs else None,
            "turbines": sorted(set(present_turbs)),
            "tags": sorted(tag_totals.keys()),
        }

    all_scada = _agg_for_turbines(scada_stats, None)
    all_event = _agg_for_turbines(event_stats, None)
    if not all_scada["tags"] and all_scada["rows"] > 0:
        all_scada["tags"] = list(all_scada_tags)

    groups_out: List[Dict[str, Any]] = []
    by_key: Dict[str, Dict[str, Any]] = {}
    for g_key, short_label, label, t_range, turbs in groups_tuple:
        t_set = set(turbs)
        g_scada = _agg_for_turbines(scada_stats, t_set)
        g_event = _agg_for_turbines(event_stats, t_set)
        entry = {
            "group_key": g_key,
            "short_label": short_label,
            "label": label,
            "turbine_range": t_range,
            "expected_turbines": list(turbs),
            "scada": g_scada,
            "event": g_event,
        }
        groups_out.append(entry)
        by_key[g_key] = entry

    return {
        "all": {
            "group_key": "ALL",
            "short_label": "Tümü",
            "label": "Tümü",
            "expected_turbines": sorted({t for _, _, _, _, ts in groups_tuple for t in ts}),
            "scada": all_scada,
            "event": all_event,
        },
        "groups": groups_out,
        "by_key": by_key,
        "all_schema_tags": list(all_scada_tags),
    }


def get_plant_data_summary_by_group(
    plant_id: str,
    scada_path: str,
    event_path: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Seçili santralin tüm saha + üretici/alt-filo kırılımlı SCADA & Event özetini döner.
    Dosya mtime'ı değişmedikçe önbellekten milisaniyeler içinde yanıt verir.
    """
    s_mtime = os.path.getmtime(scada_path) if (scada_path and os.path.exists(scada_path)) else 0.0
    e_mtime = os.path.getmtime(event_path) if (event_path and os.path.exists(event_path)) else 0.0
    groups = get_plant_fleet_groups(plant_id, metadata=metadata)
    groups_tuple = tuple(
        (g["group_key"], g["short_label"], g["label"], g["turbine_range"], tuple(g["turbines"]))
        for g in groups
    )
    return _cached_plant_data_summary_by_group(
        plant_id,
        str(scada_path or ""),
        float(s_mtime),
        str(event_path or ""),
        float(e_mtime),
        groups_tuple,
    )


def build_plant_oem_health_matrix(
    plants: Optional[List[Dict[str, Any]]] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> pd.DataFrame:
    """
    Tüm santraller için üretici (OEM) kırılımlı veri varlığı ve tarih aralığı matrisini döner.
    Karma sahalar (Kıyıköy, Balabanlı) üretici başına ayrı satır olarak gösterilir.
    """
    all_p = plants if plants is not None else list_plants()
    meta = metadata if metadata is not None else load_turbine_metadata()
    rows: List[Dict[str, Any]] = []

    for p in all_p:
        pid = p.get("id", "")
        p_name = p.get("display_name", pid)
        cap = p.get("capacity_mw", "-")

        s_p = str(oku_scada(pid))
        e_p = str(oku_event(pid))
        has_s_file = os.path.exists(s_p)
        has_e_file = os.path.exists(e_p)
        s_mtime = os.path.getmtime(s_p) if has_s_file else 0.0
        e_mtime = os.path.getmtime(e_p) if has_e_file else 0.0
        s_sz = f"{os.path.getsize(s_p)/(1024*1024):.1f} MB" if has_s_file else "—"
        e_sz = f"{os.path.getsize(e_p)/(1024*1024):.1f} MB" if has_e_file else "—"
        s_file_date = datetime.datetime.fromtimestamp(s_mtime).strftime("%d.%m.%Y %H:%M") if has_s_file else "—"
        e_file_date = datetime.datetime.fromtimestamp(e_mtime).strftime("%d.%m.%Y %H:%M") if has_e_file else "—"

        expanded_groups = get_plant_fleet_groups(pid, metadata=meta)
        if not expanded_groups:
            t_cnt = p.get("turbine_count", "-")
            status_badge = "🟢 Hazır" if (has_s_file and has_e_file) else ("🟡 Kısmi" if (has_s_file or has_e_file) else "⚪ Veri Yok")
            rows.append({
                "Santral": p_name,
                "Üretici (OEM)": "—",
                "Türbin Sayısı": t_cnt,
                "Kapasite (MW)": cap,
                "SCADA (10dk)": "✅ Yüklü" if has_s_file else "❌ Yok",
                "SCADA Veri Tarihleri": "—",
                "Son SCADA Yükleme": s_file_date,
                "SCADA Boyut": s_sz,
                "Event Log": "✅ Yüklü" if has_e_file else "❌ Yok",
                "Event Veri Tarihleri": "—",
                "Son Event Yükleme": e_file_date,
                "Event Boyut": e_sz,
                "Sistem Durumu": status_badge,
            })
            continue

        oem_tuple = tuple((g["group_key"], tuple(g["turbines"])) for g in expanded_groups)
        summary_by_oem = _summarize_plant_parquets(pid, s_p, s_mtime, e_p, e_mtime, oem_tuple)

        for grp in expanded_groups:
            g_key = grp["group_key"]
            st_oem = summary_by_oem.get(g_key, {})
            has_s_oem = st_oem.get("scada_rows", 0) > 0
            has_e_oem = st_oem.get("event_rows", 0) > 0

            status_badge = "🟢 Hazır" if (has_s_oem and has_e_oem) else ("🟡 Kısmi" if (has_s_oem or has_e_oem) else "⚪ Veri Yok")

            rows.append({
                "Santral": p_name,
                "Üretici (OEM)": grp["label"],
                "Türbin Sayısı": len(grp["turbines"]),
                "Kapasite (MW)": cap if len(expanded_groups) == 1 else "—",
                "SCADA (10dk)": f"✅ Yüklü ({st_oem.get('scada_rows', 0):,})" if has_s_oem else "❌ Yok",
                "SCADA Veri Tarihleri": st_oem.get("scada_range", "—"),
                "Son SCADA Yükleme": s_file_date if has_s_oem else "—",
                "SCADA Boyut": s_sz if has_s_oem else "—",
                "Event Log": f"✅ Yüklü ({st_oem.get('event_rows', 0):,})" if has_e_oem else "❌ Yok",
                "Event Veri Tarihleri": st_oem.get("event_range", "—"),
                "Son Event Yükleme": e_file_date if has_e_oem else "—",
                "Event Boyut": e_sz if has_e_oem else "—",
                "Sistem Durumu": status_badge,
            })

    return pd.DataFrame(rows)
