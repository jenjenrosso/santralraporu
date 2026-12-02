"""
Bölüm 8: Gamesa AWS Elleçleme Ana Pipeline.
Referans:
- loaders/event_processor.py::parse_gamesa_aws_excel (satır 1220-1506)
- loaders/event_processor.py::process_event_data (satır 274-342)
"""
import datetime
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd

from .reader import consolidate_gamesa_raw_sheets
from .windows import compute_raw_downtime_intervals, split_bat_shield_intervals
from .root_cause import evaluate_downtime_window, fmt_hhmmss
from .audit import (
    build_parameters_dataframe,
    build_quality_warnings,
    compute_sha256,
)

CORE_COLUMNS = [
    "Turbine",
    "Category",
    "Event",
    "Event text",
    "Time from",
    "Time to",
    "Duration",
    "Lost kWh",
]


def consolidate_raw_file(
    xls_file: Any,
) -> Tuple[pd.DataFrame, pd.DataFrame, Optional[str], Dict[str, Any]]:
    """Yalnızca sekmeleri birleştirip konsolide arıza tablosunu hazırlar (1. Aşama)."""
    return consolidate_gamesa_raw_sheets(xls_file)


def run_gamesa_with_audit(
    xls_file: Any,
    file_name: str = "",
    file_bytes: Optional[bytes] = None,
    pre_consolidated: Optional[Tuple[pd.DataFrame, pd.DataFrame, Optional[str], Dict[str, Any]]] = None,
    include_ready: bool = True,
) -> Dict[str, Any]:
    """
    Gamesa AWS Excel dosyasını elleçler.
    include_ready:
      - True ('Run & Ready'): RUNNING ve READY satırları operasyonel kabul edilir.
      - False ('Sadece Run'): Yalnızca RUNNING satırları operasyonel kabul edilir.
    """
    if pre_consolidated:
        df_all, df_raw_concat, subev_col, quality_info = pre_consolidated
    else:
        df_all, df_raw_concat, subev_col, quality_info = consolidate_gamesa_raw_sheets(xls_file)

    if df_all.empty or quality_info.get("missing_required_columns"):
        empty_core = pd.DataFrame(columns=CORE_COLUMNS)
        warnings_list = build_quality_warnings(quality_info, [], [], [], 0, 0.0)
        return {
            "df_core": empty_core,
            "df_net_audit": pd.DataFrame(),
            "df_summary": pd.DataFrame(),
            "df_window_details": pd.DataFrame(),
            "df_skipped_comm": pd.DataFrame(),
            "df_raw": df_raw_concat,
            "df_params": build_parameters_dataframe(
                file_name, compute_sha256(file_bytes), pd.NaT, pd.NaT, subev_col, len(df_raw_concat), 0,
                calc_mode="Run & Ready" if include_ready else "Sadece Run"
            ),
            "warnings": warnings_list,
            "quality_info": quality_info,
        }

    t_report_start = df_all["Time from"].min()
    t_report_end = df_all["Time to"].max()

    consolidated_events: List[Dict[str, Any]] = []
    net_audit_events: List[Dict[str, Any]] = []
    window_detail_rows: List[Dict[str, Any]] = []
    skipped_comm_rows: List[Dict[str, Any]] = []
    summary_rows: List[Dict[str, Any]] = []
    no_running_turbines: List[Dict[str, Any]] = []
    boundary_gap_turbines: List[Dict[str, Any]] = []

    default_rc_count = 0
    default_rc_hours = 0.0

    for turb, df_t in df_all.groupby("Turbine"):
        df_t = df_t.sort_values(by=["Time from", "Time to"]).reset_index(drop=True)

        ev_series = df_t["Event"].astype(str).str.upper()
        if include_ready:
            # Run & Ready Modu: Hem RUNNING hem READY operasyoneldir
            running_mask = ev_series.str.contains("RUNNING", na=False) | ev_series.str.contains("READY", na=False)
        else:
            # Sadece Run Modu: Yalnızca RUNNING operasyoneldir
            running_mask = ev_series.str.contains("RUNNING", na=False)

        running_df = df_t[running_mask].sort_values(by=["Time from", "Time to"]).reset_index(drop=True)

        non_running_df = df_t[~running_mask].copy().reset_index(drop=True)
        if non_running_df.empty and running_df.empty:
            continue

        nr_times = non_running_df["Time from"].values
        nr_end_times = non_running_df["Time to"].values
        nr_cats = non_running_df["Category"].fillna("").astype(str).str.lower().values
        nr_events = non_running_df["Event"].fillna("").astype(str).values
        nr_subevs = (
            non_running_df[subev_col].fillna("").astype(str).values
            if subev_col
            else np.array([])
        )

        raw_intervals, had_no_running = compute_raw_downtime_intervals(
            running_df, t_report_start, t_report_end
        )

        if had_no_running:
            tot_h = (t_report_end - t_report_start) / np.timedelta64(1, "h")
            no_running_turbines.append({"Turbine": turb, "Hours": float(tot_h)})
        elif not running_df.empty:
            first_run_start = running_df["Time from"].min()
            last_run_end = running_df["Time to"].max()
            if (first_run_start - t_report_start) >= np.timedelta64(60, "s"):
                gap_h = float((first_run_start - t_report_start) / np.timedelta64(1, "h"))
                boundary_gap_turbines.append(
                    {"Turbine": turb, "Type": "Başlangıç Boşluğu", "Hours": gap_h}
                )
            if (t_report_end - last_run_end) >= np.timedelta64(60, "s"):
                gap_h = float((t_report_end - last_run_end) / np.timedelta64(1, "h"))
                boundary_gap_turbines.append(
                    {"Turbine": turb, "Type": "Bitiş Boşluğu", "Hours": gap_h}
                )

        downtime_intervals, is_bat_split_flags = split_bat_shield_intervals(
            raw_intervals, df_t, subev_col
        )

        turb_net_count = 0
        turb_net_sec = 0.0
        turb_comm_skipped_count = 0
        turb_comm_skipped_sec = 0.0
        turb_bat_splits = sum(1 for flag in is_bat_split_flags if flag)

        for (start_down, end_down), is_bat_split in zip(
            downtime_intervals, is_bat_split_flags
        ):
            dur_ns = end_down - start_down
            dur_sec = float(dur_ns / np.timedelta64(1, "s"))
            if dur_sec <= 0:
                continue

            is_no_comm, res_info, overlap_mask = evaluate_downtime_window(
                start_down,
                end_down,
                nr_times,
                nr_end_times,
                nr_cats,
                nr_events,
                nr_subevs,
                subev_col,
            )

            if is_no_comm:
                turb_comm_skipped_count += 1
                turb_comm_skipped_sec += dur_sec
                skipped_comm_rows.append({
                    "Turbine": turb,
                    "Time from": pd.to_datetime(start_down),
                    "Time to": pd.to_datetime(end_down),
                    "Duration": fmt_hhmmss(dur_sec),
                    "Duration_Hours": round(dur_sec / 3600.0, 4),
                    "Neden": "Saf NO COMMUNICATE (Alarm/Pause/Stop yok)",
                })
                continue

            if res_info is None:
                continue

            turb_net_count += 1
            turb_net_sec += dur_sec
            win_id = f"{turb}_D{turb_net_count}"

            if res_info["priority_level"] == "Varsayılan":
                default_rc_count += 1
                default_rc_hours += dur_sec / 3600.0

            core_row = {
                "Turbine": turb,
                "Category": res_info["Category"],
                "Event": res_info["Event"],
                "Event text": res_info["Event text"],
                "Time from": pd.to_datetime(start_down),
                "Time to": pd.to_datetime(end_down),
                "Duration": res_info["Duration"],
                "Lost kWh": res_info["Lost kWh"],
            }
            consolidated_events.append(core_row)

            audit_row = dict(core_row)
            audit_row["Pencere_ID"] = win_id
            audit_row["Kok_Neden_Onceligi"] = res_info["priority_level"]
            audit_row["Bat_Shield_Bolmesi"] = bool(is_bat_split)
            audit_row["Alt_Kayit_Sayisi"] = int(res_info["sub_record_count"])
            net_audit_events.append(audit_row)

            # Pencere içi tüm non_running kayıtları Pencere_Detay sayfasına ekle
            matched_nr = non_running_df[overlap_mask]
            for _, m_row in matched_nr.iterrows():
                window_detail_rows.append({
                    "Pencere_ID": win_id,
                    "Turbine": turb,
                    "Pencere_Baslangic": pd.to_datetime(start_down),
                    "Pencere_Bitis": pd.to_datetime(end_down),
                    "Secilen_Kok_Kod": res_info["Event"],
                    "Secilen_Kok_Metin": res_info["Event text"],
                    "Device": m_row.get("Device", ""),
                    "Event": m_row.get("Event", ""),
                    "SubEvent": m_row.get(subev_col, "") if subev_col else "",
                    "Category": m_row.get("Category", ""),
                    "Start Date": m_row.get("Time from", pd.NaT),
                    "End Date": m_row.get("Time to", pd.NaT),
                })

        summary_rows.append({
            "Türbin": turb,
            "Ham_Satır_Sayısı": len(df_t),
            "RUNNING_Satır_Sayısı": len(running_df),
            "Non_Running_Satır_Sayısı": len(non_running_df),
            "Net_Duruş_Sayısı": turb_net_count,
            "Toplam_Duruş_Saati": round(turb_net_sec / 3600.0, 2),
            "Elenen_NO_COMMUNICATE_Sayısı": turb_comm_skipped_count,
            "Elenen_NO_COMMUNICATE_Saati": round(turb_comm_skipped_sec / 3600.0, 2),
            "Bat_Shield_Bölme_Sayısı": turb_bat_splits,
        })

    df_core_raw = (
        pd.DataFrame(consolidated_events)
        if consolidated_events
        else pd.DataFrame(columns=CORE_COLUMNS)
    )
    df_core = process_event_data(df_core_raw, skip_merge=True)

    df_net_audit = pd.DataFrame(net_audit_events)
    if not df_net_audit.empty:
        df_net_audit = df_net_audit.sort_values(by=["Turbine", "Time from"]).reset_index(drop=True)

    df_summary = pd.DataFrame(summary_rows)
    df_window_details = pd.DataFrame(window_detail_rows)
    df_skipped_comm = pd.DataFrame(skipped_comm_rows)

    sha256_str = compute_sha256(file_bytes)
    df_params = build_parameters_dataframe(
        file_name=file_name,
        file_sha256=sha256_str,
        t_report_start=t_report_start,
        t_report_end=t_report_end,
        subev_col=subev_col,
        total_raw_rows=len(df_raw_concat),
        total_net_events=len(df_core),
        calc_mode="Run & Ready" if include_ready else "Sadece Run",
    )

    warnings_list = build_quality_warnings(
        quality_info=quality_info,
        no_running_turbines=no_running_turbines,
        boundary_gap_turbines=boundary_gap_turbines,
        skipped_comm_windows=skipped_comm_rows,
        default_root_cause_count=default_rc_count,
        default_root_cause_hours=default_rc_hours,
    )

    return {
        "df_core": df_core,
        "df_net_audit": df_net_audit,
        "df_summary": df_summary,
        "df_window_details": df_window_details,
        "df_skipped_comm": df_skipped_comm,
        "df_raw": df_raw_concat,
        "df_params": df_params,
        "warnings": warnings_list,
        "quality_info": quality_info,
        "t_report_start": t_report_start,
        "t_report_end": t_report_end,
    }


def process_event_data(df: pd.DataFrame, version: int = 2, skip_merge: bool = True) -> pd.DataFrame:
    """
    Ana uygulamadaki process_event_data(skip_merge=True) fonksiyonunun birebir karşılığı.
    Referans: loaders/event_processor.py satır 274-342.
    Gamesa için skip_merge her zaman True olmalıdır (10 dk birleştirme uygulanmaz).
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=CORE_COLUMNS) if df is not None else pd.DataFrame()

    df = df.copy()
    if "Time from" in df.columns:
        df["Time from"] = pd.to_datetime(df["Time from"], errors="coerce")
    if "Time to" in df.columns:
        df["Time to"] = pd.to_datetime(df["Time to"], errors="coerce")

    if "Time from" in df.columns and "Time to" in df.columns:
        pass

    if "Duration (Min)" in df.columns:
        df = df.drop(columns=["Duration (Min)"])

    for col in df.columns:
        if df[col].dtype == "O" or df[col].dtype == "object":
            if df[col].apply(lambda x: isinstance(x, datetime.time)).any():
                df[col] = df[col].astype(str)

    if "Lost kWh" in df.columns:
        df["Lost kWh"] = pd.to_numeric(df["Lost kWh"], errors="coerce").fillna(0)

    if (
        "Category" in df.columns
        and "Turbine" in df.columns
        and "Time from" in df.columns
        and "Time to" in df.columns
    ):
        df = df.sort_values(by=["Turbine", "Time from"]).reset_index(drop=True)

        cat_str = df["Category"].astype(str).str.strip().str.lower()
        is_empty_mask = df["Category"].isna() | cat_str.isin(["none", "nan", "null", ""])

        turb_same_prev = df["Turbine"] == df["Turbine"].shift(1)
        prev_cat = df["Category"].shift(1)
        prev_cat_str = prev_cat.astype(str).str.strip().str.lower()
        prev_not_empty = (~prev_cat.isna()) & (~prev_cat_str.isin(["none", "nan", "null", ""]))
        gap_prev_mins = (df["Time from"] - df["Time to"].shift(1)).dt.total_seconds() / 60.0

        mask_prev = (
            is_empty_mask
            & turb_same_prev
            & prev_not_empty
            & (gap_prev_mins >= 0)
            & (gap_prev_mins <= 30)
        )

        for col in ["Category", "Event", "Event text"]:
            if col in df.columns:
                df.loc[mask_prev, col] = df[col].shift(1)[mask_prev]

        cat_str_rem = df["Category"].astype(str).str.strip().str.lower()
        is_empty_rem = df["Category"].isna() | cat_str_rem.isin(["none", "nan", "null", ""])

        turb_same_next = df["Turbine"] == df["Turbine"].shift(-1)
        next_cat = df["Category"].shift(-1)
        next_cat_str = next_cat.astype(str).str.strip().str.lower()
        next_not_empty = (~next_cat.isna()) & (~next_cat_str.isin(["none", "nan", "null", ""]))
        gap_next_mins = (df["Time from"].shift(-1) - df["Time to"]).dt.total_seconds() / 60.0

        mask_next = (
            is_empty_rem
            & turb_same_next
            & next_not_empty
            & (gap_next_mins >= 0)
            & (gap_next_mins <= 30)
        )

        for col in ["Category", "Event", "Event text"]:
            if col in df.columns:
                df.loc[mask_next, col] = df[col].shift(-1)[mask_next]

        cat_final = df["Category"].astype(str).str.strip().str.lower()
        is_still_empty = df["Category"].isna() | cat_final.isin(["none", "nan", "null", ""])
        if is_still_empty.any():
            df.loc[is_still_empty, "Category"] = "Kategorisiz Duruş"
            if "Event text" in df.columns:
                no_txt = df["Event text"].isna() | df["Event text"].astype(str).str.strip().str.lower().isin(
                    ["none", "nan", "null", ""]
                )
                df.loc[is_still_empty & no_txt, "Event text"] = "Duruş (Kategori Yok / None)"

    return df


def parse_gamesa_aws_excel(xls_file: Any) -> pd.DataFrame:
    """
    Ana uygulamadaki parse_gamesa_aws_excel(xls_file) ile birebir aynı imzaya ve çıktıya sahip fonksiyon.
    """
    df_all, _, subev_col, _ = consolidate_gamesa_raw_sheets(xls_file)
    if df_all.empty:
        return pd.DataFrame()

    t_report_start = df_all["Time from"].min()
    t_report_end = df_all["Time to"].max()
    consolidated_events: List[Dict[str, Any]] = []

    for turb, df_t in df_all.groupby("Turbine"):
        df_t = df_t.sort_values(by=["Time from", "Time to"]).reset_index(drop=True)

        ev_series = df_t["Event"].astype(str).str.upper()
        running_mask = ev_series.str.contains("RUNNING", na=False)
        running_df = df_t[running_mask].sort_values(by=["Time from", "Time to"]).reset_index(drop=True)

        non_running_df = df_t[~running_mask].copy()
        if non_running_df.empty and running_df.empty:
            continue

        nr_times = non_running_df["Time from"].values
        nr_end_times = non_running_df["Time to"].values
        nr_cats = non_running_df["Category"].fillna("").astype(str).str.lower().values
        nr_events = non_running_df["Event"].fillna("").astype(str).values
        nr_subevs = (
            non_running_df[subev_col].fillna("").astype(str).values
            if subev_col
            else np.array([])
        )

        raw_intervals, _ = compute_raw_downtime_intervals(
            running_df, t_report_start, t_report_end
        )
        downtime_intervals, _ = split_bat_shield_intervals(
            raw_intervals, df_t, subev_col
        )

        for start_down, end_down in downtime_intervals:
            is_no_comm, res_info, _ = evaluate_downtime_window(
                start_down,
                end_down,
                nr_times,
                nr_end_times,
                nr_cats,
                nr_events,
                nr_subevs,
                subev_col,
            )
            if is_no_comm or res_info is None:
                continue

            consolidated_events.append({
                "Turbine": turb,
                "Category": res_info["Category"],
                "Event": res_info["Event"],
                "Event text": res_info["Event text"],
                "Time from": pd.to_datetime(start_down),
                "Time to": pd.to_datetime(end_down),
                "Duration": res_info["Duration"],
                "Lost kWh": res_info["Lost kWh"],
            })

    if not consolidated_events:
        return pd.DataFrame()
    return pd.DataFrame(consolidated_events)


def run_gamesa(xls_file: Any) -> pd.DataFrame:
    """
    Golden test ve doğrudan kullanım için uçtan uca Gamesa elleçleme:
    parse_gamesa_aws_excel + process_event_data(skip_merge=True).
    """
    df_parsed = parse_gamesa_aws_excel(xls_file)
    if df_parsed.empty:
        return df_parsed
    return process_event_data(df_parsed, skip_merge=True)
