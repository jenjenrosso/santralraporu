"""
GE WindSCADA Duruş Elleçleme Motoru (Faz 6 — Saros RES).
Referans: ARIZA_ELLECLEME_ALGORITMASI.md
- Dinamik başlık satırı tespiti (GE rapor üst bilgisini atlar) + dipnot temizliği
- Adım 1: Fault, Safety Critical fault ve EVENT_003 / Manual Stop filtreleme
- Adım 2: Pass 1 (Durum makinesi + EVENT_411 şebeke toparlanması),
          Pass 1.5 (Trailing OFFs), Pass 2 (5 sn sıçrama filtresi),
          Pass 3 (Kapanmamış arıza tespiti)
- Adım 3: Birincil START/END eşleştirme ve süre hesabı
"""

import io
import re
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
import pandas as pd

from loaders.event_processor import normalize_turbine_code
from processing.downtime.base import (
    EngineResult,
    InputSpec,
    TurbineOwnershipError,
    validate_turbine_ownership,
)

REQUIRED_COLUMNS: List[str] = ["System", "Timestamp", "Status", "Name", "Event Type"]
SHUTDOWN_EVENT_TYPES = {"Fault", "Safety Critical fault"}
# GE WindSCADA'da Event Type='Information' gelmesine rağmen gerçek duruş/bakım sayılan kodlar:
# Manual Stop (003), Bakım/Tamir (155, 156, 583, 3724), Fırtına (007, 713), Test/Güvenlik (383, 400, 1500, 1800)
# Harici şebeke / TEİAŞ / YAT durdurma talebi: teknik arızayla karışmaması için ayrı kategoride izlenir
EXTERNAL_DEMAND_CODES = {"EVENT_965"}
EXTERNAL_DEMAND_CATEGORY = "Demand / Harici Kısıtlama (TEİAŞ/YAT)"

INFO_DOWNTIME_CODES = {
    "EVENT_003",
    "EVENT_155",
    "EVENT_156",
    "EVENT_583",
    "EVENT_3724",
    "EVENT_319",
    "EVENT_007",
    "EVENT_713",
    "EVENT_383",
    "EVENT_400",
    "EVENT_1500",
    "EVENT_1800",
    "EVENT_965",
}


def _find_ge_event_header_row(raw_bytes: bytes) -> Optional[int]:
    """İlk 25 satır içinde 'System', 'Timestamp', 'Status', 'Name', 'Event Type' başlık satırını bulur."""
    wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        for idx, row in enumerate(ws.iter_rows(values_only=True)):
            if idx >= 25:
                break
            if not row:
                continue
            vals = {str(x).strip().lower() for x in row if x is not None}
            if {"system", "timestamp", "status", "name", "event type"}.issubset(vals):
                return idx
    finally:
        wb.close()
    return None


def read_ge_event_log_excel(raw_bytes: bytes) -> pd.DataFrame:
    """GE WindSCADA Event Log Excel dosyasını okuyup dipnot satırlarını temizler."""
    h_idx = _find_ge_event_header_row(raw_bytes)
    if h_idx is None:
        h_idx = 0
    df = pd.read_excel(io.BytesIO(raw_bytes), header=h_idx)
    df = df.dropna(how="all").copy()
    if "Timestamp" in df.columns and not pd.api.types.is_datetime64_any_dtype(df["Timestamp"]):
        s_ts = df["Timestamp"].astype(str).str.strip()
        is_iso = s_ts.str.match(r"^\d{4}-\d{2}-\d{2}")
        parsed = pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns]")
        if is_iso.any():
            parsed.loc[is_iso] = pd.to_datetime(s_ts.loc[is_iso], errors="coerce")
        if (~is_iso).any():
            parsed.loc[~is_iso] = pd.to_datetime(s_ts.loc[~is_iso], dayfirst=True, errors="coerce")
        df["Timestamp"] = parsed
    if "Timestamp" in df.columns:
        df = df.dropna(subset=["Timestamp"]).copy()
    return df.reset_index(drop=True)


def filter_shutdown_events(df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.Series]:
    """Fault, Safety Critical fault ve Manual Stop (EVENT_003) kayıtlarını filtreler."""
    missing = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        raise ValueError(f"GE Event Log eksik sütunlar: {', '.join(missing)}")

    df_work = df.copy()
    df_work["Timestamp"] = pd.to_datetime(df_work["Timestamp"], dayfirst=True, errors="coerce")
    df_work = df_work.dropna(subset=["Timestamp"]).copy()

    is_manual_stop = df_work["Name"].astype(str).str.strip().str.upper() == "EVENT_003"
    if "Description" in df_work.columns:
        is_manual_stop = is_manual_stop | (
            df_work["Description"].astype(str).str.strip().str.lower() == "manual stop"
        )

    fault_mask = df_work["Event Type"].isin(SHUTDOWN_EVENT_TYPES) | is_manual_stop
    return df_work[fault_mask].copy(), fault_mask


def detect_fault_roles(
    df_faults: pd.DataFrame,
    manual_ranges: Optional[List[Tuple[Any, Any]]] = None,
    merge_gap_seconds: int = 5,
    grid_recovery_timeout_seconds: int = 1800,
) -> pd.Series:
    """
    Arızaları START, END, SECONDARY ve *_UNCLOSED rollerine ayırır
    (Pass 1 + EVENT_411 + Pass 1.5 + Pass 2 + Pass 3).
    """
    manual_ranges = manual_ranges or []
    roles = pd.Series("UNKNOWN", index=df_faults.index)

    manual_starts, manual_ends, manual_betweens = set(), set(), set()
    for s_idx, e_idx in manual_ranges:
        if s_idx in df_faults.index and e_idx in df_faults.index:
            manual_starts.add(s_idx)
            manual_ends.add(e_idx)
            s_row = df_faults.loc[s_idx]
            e_row = df_faults.loc[e_idx]
            t = s_row["System"]
            mask = (
                (df_faults["System"] == t)
                & (df_faults["Timestamp"] > s_row["Timestamp"])
                & (df_faults["Timestamp"] < e_row["Timestamp"])
            )
            for i in df_faults[mask].index:
                if i != s_idx and i != e_idx:
                    manual_betweens.add(i)

    for _, group in df_faults.groupby("System"):
        sorted_group = group.sort_values("Timestamp", kind="mergesort")

        # --- PASS 1: Temel Durum Makinesi & EVENT_411 Toparlanması ---
        active_faults = set()
        in_grid_recovery = False
        last_recovery_off_idx = None
        last_event_time = None

        for idx, row in sorted_group.iterrows():
            status = str(row.get("Status", "")).strip().upper()
            event_name = str(row.get("Name", "")).strip()
            current_time = row["Timestamp"]

            if idx in manual_starts:
                if in_grid_recovery and last_recovery_off_idx is not None:
                    roles.at[last_recovery_off_idx] = "END"
                in_grid_recovery = False
                last_recovery_off_idx = None
                roles.at[idx] = "START_MANUAL"
                active_faults.clear()
                active_faults.add(event_name)
                last_event_time = current_time
                continue

            if idx in manual_ends:
                in_grid_recovery = False
                last_recovery_off_idx = None
                roles.at[idx] = "END_MANUAL"
                active_faults.clear()
                last_event_time = current_time
                continue

            if idx in manual_betweens:
                roles.at[idx] = "SECONDARY"
                last_event_time = current_time
                continue

            if in_grid_recovery:
                gap = (current_time - last_event_time).total_seconds() if last_event_time is not None else 0
                if gap > grid_recovery_timeout_seconds:
                    if last_recovery_off_idx is not None:
                        roles.at[last_recovery_off_idx] = "END"
                    in_grid_recovery = False
                    last_recovery_off_idx = None
                    active_faults.clear()

            if event_name == "EVENT_411" and status == "OFF":
                in_grid_recovery = True
                last_recovery_off_idx = idx
                roles.at[idx] = "SECONDARY"
                active_faults.clear()
                last_event_time = current_time
                continue

            if in_grid_recovery:
                if status == "ON":
                    roles.at[idx] = "SECONDARY"
                    active_faults.add(event_name)
                elif status == "OFF":
                    active_faults.discard(event_name)
                    roles.at[idx] = "SECONDARY"
                    last_recovery_off_idx = idx
                last_event_time = current_time
                continue

            if status == "ON":
                roles.at[idx] = "START" if len(active_faults) == 0 else "SECONDARY"
                active_faults.add(event_name)
            elif status == "OFF":
                was_in_block = len(active_faults) > 0
                active_faults.discard(event_name)
                roles.at[idx] = "END" if (was_in_block and len(active_faults) == 0) else "SECONDARY"

            last_event_time = current_time

        if in_grid_recovery and last_recovery_off_idx is not None:
            roles.at[last_recovery_off_idx] = "END"

        # --- PASS 1.5: Trailing OFFs ---
        rows_list = list(sorted_group.iterrows())
        n_rows = len(rows_list)
        i = 0
        while i < n_rows:
            idx, _ = rows_list[i]
            if roles.at[idx] == "END":
                last_off_idx = None
                j = i + 1
                while j < n_rows:
                    next_idx, next_row = rows_list[j]
                    next_status = str(next_row.get("Status", "")).strip().upper()
                    next_role = roles.at[next_idx]
                    if next_role in ("START_MANUAL", "END_MANUAL"):
                        break
                    if next_status == "OFF":
                        last_off_idx = next_idx
                        j += 1
                    else:
                        break
                if last_off_idx is not None:
                    roles.at[idx] = "SECONDARY"
                    roles.at[last_off_idx] = "END"
                    i = j - 1
            i += 1

        # --- PASS 2: Bounce Filtresi ---
        if merge_gap_seconds > 0:
            last_end_idx = None
            last_end_time = None
            for idx, row in sorted_group.iterrows():
                role = roles.at[idx]
                if role == "END":
                    last_end_idx = idx
                    last_end_time = row["Timestamp"]
                elif role == "START":
                    if last_end_idx is not None:
                        gap = (row["Timestamp"] - last_end_time).total_seconds()
                        if gap <= merge_gap_seconds:
                            roles.at[last_end_idx] = "SECONDARY"
                            roles.at[idx] = "SECONDARY"
                        last_end_idx = None
                elif role in ("START_MANUAL", "END_MANUAL"):
                    last_end_idx = None

        # --- PASS 3: Kapanmamış Arıza Tespiti ---
        current_block: List[Any] = []
        block_is_unclosed = False
        for idx, _ in sorted_group.iterrows():
            role = roles.at[idx]
            if role in ("START", "START_MANUAL"):
                current_block = [idx]
                block_is_unclosed = True
            elif role == "SECONDARY":
                if current_block:
                    current_block.append(idx)
            elif role in ("END", "END_MANUAL"):
                current_block = []
                block_is_unclosed = False

        if block_is_unclosed and current_block:
            for k in current_block:
                r = roles.at[k]
                if r == "START":
                    roles.at[k] = "START_UNCLOSED"
                elif r == "START_MANUAL":
                    roles.at[k] = "START_MANUAL_UNCLOSED"
                elif r == "SECONDARY":
                    roles.at[k] = "SECONDARY_UNCLOSED"

    return roles


def merge_fault_blocks(df_faults: pd.DataFrame, roles: pd.Series) -> pd.DataFrame:
    """Birincil başlangıç ve bitiş satırlarını tek satırda birleştirir, süre (saat) hesaplar."""
    primary_mask = roles.isin(
        ["START", "END", "START_MANUAL", "END_MANUAL", "START_UNCLOSED", "START_MANUAL_UNCLOSED"]
    )
    df_primary = df_faults[primary_mask].copy()
    df_primary["Role"] = roles[primary_mask]

    merged_rows: List[Dict[str, Any]] = []
    for _, group in df_primary.groupby("System"):
        sorted_group = group.sort_values("Timestamp", kind="mergesort")
        start_row = None

        for _, row in sorted_group.iterrows():
            role = row["Role"]
            if role in ("START", "START_MANUAL", "START_UNCLOSED", "START_MANUAL_UNCLOSED"):
                if start_row is not None:
                    new_row = start_row.to_dict()
                    new_row["Bitiş Zamanı"] = pd.NaT
                    new_row["Süre (Saat)"] = None
                    new_row["Sort_Time"] = start_row["Timestamp"]
                    merged_rows.append(new_row)
                start_row = row
            elif role in ("END", "END_MANUAL"):
                if start_row is not None:
                    new_row = start_row.to_dict()
                    new_row["Bitiş Zamanı"] = row["Timestamp"]
                    dur_sec = (row["Timestamp"] - start_row["Timestamp"]).total_seconds()
                    new_row["Süre (Saat)"] = round(dur_sec / 3600.0, 2)
                    new_row["Sort_Time"] = start_row["Timestamp"]
                    merged_rows.append(new_row)
                    start_row = None
                else:
                    new_row = row.to_dict()
                    new_row["Timestamp"] = pd.NaT
                    new_row["Bitiş Zamanı"] = row["Timestamp"]
                    new_row["Süre (Saat)"] = None
                    new_row["Sort_Time"] = row["Timestamp"]
                    merged_rows.append(new_row)

        if start_row is not None:
            new_row = start_row.to_dict()
            new_row["Bitiş Zamanı"] = pd.NaT
            new_row["Süre (Saat)"] = None
            new_row["Sort_Time"] = start_row["Timestamp"]
            merged_rows.append(new_row)

    if not merged_rows:
        return pd.DataFrame()

    final_df = pd.DataFrame(merged_rows)
    final_df = final_df.sort_values(by=["System", "Sort_Time"], kind="mergesort")
    final_df = final_df.drop(columns=["Role", "Sort_Time", "Satır No"], errors="ignore")

    cols = final_df.columns.tolist()
    if "Bitiş Zamanı" in cols and "Timestamp" in cols:
        cols.remove("Bitiş Zamanı")
        cols.remove("Süre (Saat)")
        ts_idx = cols.index("Timestamp")
        new_cols = cols[: ts_idx + 1] + ["Bitiş Zamanı", "Süre (Saat)"] + cols[ts_idx + 1 :]
        final_df = final_df[new_cols]

    return final_df.rename(columns={"Timestamp": "Başlangıç Zamanı"}).reset_index(drop=True)


def _format_duration_hhmmss(t_from: Any, t_to: Any) -> str:
    if pd.isna(t_from) or pd.isna(t_to):
        return ""
    sec = max(0, int(round((pd.Timestamp(t_to) - pd.Timestamp(t_from)).total_seconds())))
    return f"{sec // 3600:02d}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"


def _extract_ge_report_window(raw_bytes: bytes) -> Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]:
    """GE Event Log üst bilgisindeki 'Start Time' ve 'End Time' değerlerini okur."""
    start_ts: Optional[pd.Timestamp] = None
    end_ts: Optional[pd.Timestamp] = None
    wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        for idx, row in enumerate(ws.iter_rows(values_only=True)):
            if idx >= 12:
                break
            for cell in (row or ()):
                if cell is None:
                    continue
                txt = str(cell)
                m_s = re.search(r"Start Time\s*:\s*([0-9./-]+)", txt, re.IGNORECASE)
                if m_s and start_ts is None:
                    parsed = pd.to_datetime(m_s.group(1), errors="coerce")
                    if pd.notna(parsed):
                        start_ts = pd.Timestamp(parsed)
                m_e = re.search(r"End Time\s*:\s*([0-9./-]+)", txt, re.IGNORECASE)
                if m_e and end_ts is None:
                    parsed = pd.to_datetime(m_e.group(1), errors="coerce")
                    if pd.notna(parsed):
                        end_ts = pd.Timestamp(parsed)
    finally:
        wb.close()
    return start_ts, end_ts


def process_ge_state_machine(
    df_raw: pd.DataFrame,
    report_start: Optional[pd.Timestamp] = None,
    report_end: Optional[pd.Timestamp] = None,
    merge_gap_seconds: int = 60,
    major_power_threshold_kw: float = 10.0,
    failed_startup_bridge_hours: float = 4.5,
) -> Tuple[pd.DataFrame, int, List[str]]:
    """
    GE WindSCADA gerçek durum makinesi (EVENT_006 System OK + EVENT_181/182/183 + Fault/Safety/Bakım):
    - Yalnızca içinde en az 1 adet Fault, Safety Critical fault veya INFO_DOWNTIME_CODES
      bulunan duruş pencerelerini üretir (normal Information olaylarını dışlar).
    - Üçlü İmza (max Power < 10 kW, EVENT_183 Load operation = 0, Arıza > 0): Tüm dönem
      boyunca üretime hiç geçememiş majör arızalı türbinleri rapor aralığı (Start..End)
      boyunca tam dönem duruş olarak işler.
    - Arıza reseti sırasındaki kısa EVENT_006 ON sıçramalarını (<= merge_gap_seconds ve arada
      EVENT_181/182/183 olmadan) tek duruşta birleştirir.
    """
    ok_state_codes = {"EVENT_006", "EVENT_181", "EVENT_182", "EVENT_183"}
    prod_state_codes = {"EVENT_181", "EVENT_182", "EVENT_183"}

    df = df_raw.dropna(subset=["System", "Timestamp"]).copy()
    df["Timestamp"] = pd.to_datetime(df["Timestamp"], dayfirst=True, errors="coerce")
    df = df.dropna(subset=["Timestamp"]).copy()

    raw_rows: List[Dict[str, Any]] = []
    clipped_end_count = 0
    major_outage_turbines: List[str] = []

    has_power_col = "Power (kW)" in df.columns
    col_pwr = (
        pd.to_numeric(df["Power (kW)"], errors="coerce").tolist()
        if has_power_col
        else [float("nan")] * len(df)
    )

    # Sütun indekslerini doğrudan al (itertuples alan adı sorununu önler)
    col_sys = df["System"].astype(str).str.strip().tolist()
    col_ts = df["Timestamp"].tolist()
    col_st = df["Status"].astype(str).str.strip().str.upper().tolist()
    col_nm = df["Name"].astype(str).str.strip().str.upper().tolist()
    col_et = df["Event Type"].astype(str).str.strip().tolist()
    col_ds = (
        df["Description"].fillna("").astype(str).str.strip().tolist()
        if "Description" in df.columns
        else col_nm
    )

    # Türbin bazında indeksleri grupla
    by_turb: Dict[str, List[int]] = {}
    for idx, t in enumerate(col_sys):
        by_turb.setdefault(t, []).append(idx)

    for turb in sorted(by_turb.keys()):
        idxs = sorted(by_turb[turb], key=lambda i: col_ts[i])

        # Üçlü İmza kontrolü: max(Power) < 10 kW & EVENT_183 == 0 & Arıza > 0 -> Tam dönem majör duruş
        if report_start is not None and report_end is not None and has_power_col:
            pwr_vals = [col_pwr[i] for i in idxs if pd.notna(col_pwr[i])]
            has_load_op = any(col_nm[i] == "EVENT_183" for i in idxs)
            fault_idxs = [
                i
                for i in idxs
                if (col_et[i] in SHUTDOWN_EVENT_TYPES)
                or (col_nm[i] in INFO_DOWNTIME_CODES and col_nm[i] not in EXTERNAL_DEMAND_CODES)
            ]
            if pwr_vals and max(pwr_vals) < major_power_threshold_kw and (not has_load_op) and fault_idxs:
                first_f = fault_idxs[0]
                norm_t = normalize_turbine_code(turb)
                major_outage_turbines.append(norm_t)
                raw_rows.append(
                    {
                        "Turbine": norm_t,
                        "Category": col_et[first_f],
                        "Event": col_nm[first_f],
                        "Event text": col_ds[first_f] or col_nm[first_f],
                        "start": report_start,
                        "end": report_end,
                    }
                )
                continue

        win: Optional[Dict[str, Any]] = None
        turb_blocks: List[Dict[str, Any]] = []
        prod_seen_since_last = True
        saw_open_or_prod = False
        orphan_fault_off: Optional[Tuple[str, str, str]] = None

        for i in idxs:
            ts = col_ts[i]
            st = col_st[i]
            name = col_nm[i]
            etype = col_et[i]
            desc = col_ds[i] or name
            is_fault = (etype in SHUTDOWN_EVENT_TYPES) or (name == "EVENT_003")

            if name in ok_state_codes and st == "ON":
                if name in prod_state_codes:
                    prod_seen_since_last = True
                    saw_open_or_prod = True
                if win is not None:
                    if win["has_fault"]:
                        # Önceki blokla birleştirme kontrolü (arada gerçek üretim yoksa ve kısa reset boşluğuysa)
                        if (
                            turb_blocks
                            and not prod_seen_since_last
                            and turb_blocks[-1]["end"] is not None
                            and (win["start"] - turb_blocks[-1]["end"]).total_seconds() <= merge_gap_seconds
                        ):
                            turb_blocks[-1]["end"] = ts
                        else:
                            turb_blocks.append(
                                {
                                    "Turbine": normalize_turbine_code(turb),
                                    "Category": win["etype"],
                                    "Event": win["event"],
                                    "Event text": win["desc"],
                                    "start": win["start"],
                                    "end": ts,
                                }
                            )
                        prod_seen_since_last = name in prod_state_codes
                    win = None
                elif orphan_fault_off is not None and report_start is not None and ts > report_start:
                    # Önceki aydan devreden arıza ay içinde kapandı -> Start Time'dan ts'ye kadar duruş
                    o_nm, o_et, o_ds = orphan_fault_off
                    turb_blocks.append(
                        {
                            "Turbine": normalize_turbine_code(turb),
                            "Category": o_et,
                            "Event": o_nm,
                            "Event text": o_ds,
                            "start": report_start,
                            "end": ts,
                        }
                    )
                    orphan_fault_off = None
                    saw_open_or_prod = True
                continue

            if name == "EVENT_006" and st == "OFF":
                saw_open_or_prod = True
                if win is None:
                    win = {"start": ts, "event": "", "etype": "", "desc": "", "has_fault": False}
                continue

            if is_fault and st == "OFF" and win is None and not saw_open_or_prod:
                if orphan_fault_off is None:
                    orphan_fault_off = (name, etype, desc)
                continue

            if is_fault and st == "ON":
                saw_open_or_prod = True
                orphan_fault_off = None
                if win is None:
                    win = {"start": ts, "event": name, "etype": etype, "desc": desc, "has_fault": True}
                elif not win["has_fault"]:
                    win["event"] = name
                    win["etype"] = etype
                    win["desc"] = desc
                    win["has_fault"] = True

        if win is not None and win["has_fault"]:
            if report_end is not None and report_end >= win["start"]:
                end_ts = report_end
            else:
                # report_end yoksa sessiz NaT bırakma: dosyanın son zaman damgasına kırp.
                _max_ts = max(col_ts) if col_ts else pd.NaT
                if pd.notna(_max_ts) and _max_ts >= win["start"]:
                    end_ts = _max_ts
                else:
                    end_ts = pd.NaT
            if pd.notna(end_ts):
                clipped_end_count += 1
            if (
                turb_blocks
                and not prod_seen_since_last
                and turb_blocks[-1]["end"] is not None
                and (win["start"] - turb_blocks[-1]["end"]).total_seconds() <= merge_gap_seconds
            ):
                turb_blocks[-1]["end"] = end_ts
            else:
                turb_blocks.append(
                    {
                        "Turbine": normalize_turbine_code(turb),
                        "Category": win["etype"],
                        "Event": win["event"],
                        "Event text": win["desc"],
                        "start": win["start"],
                        "end": end_ts,
                    }
                )

        # Bakım / fırtına / test Information kodlarını (EVENT_003 hariç) kendi ON -> OFF aralığıyla ekle
        # (EVENT_006 penceresini tutmaz; mevcut arıza bloklarıyla çakışan kısımlar çift sayılmaz)
        info_other = INFO_DOWNTIME_CODES - {"EVENT_003"}
        active_info: Dict[str, Tuple[pd.Timestamp, str, str]] = {}
        info_raw_intervals: List[Tuple[pd.Timestamp, pd.Timestamp, str, str, str]] = []
        for i in idxs:
            nm = col_nm[i]
            ts = col_ts[i]
            st = col_st[i]
            if nm in ok_state_codes and st == "ON":
                for open_nm, (s_ts, et, ds) in list(active_info.items()):
                    if ts > s_ts:
                        info_raw_intervals.append((s_ts, ts, open_nm, et, ds))
                active_info.clear()
                continue
            if nm not in info_other:
                continue
            if st == "ON":
                cat_val = EXTERNAL_DEMAND_CATEGORY if nm in EXTERNAL_DEMAND_CODES else col_et[i]
                active_info.setdefault(nm, (ts, cat_val, col_ds[i] or nm))
            elif st == "OFF" and nm in active_info:
                s_ts, et, ds = active_info.pop(nm)
                if ts > s_ts:
                    info_raw_intervals.append((s_ts, ts, nm, et, ds))
        for nm, (s_ts, et, ds) in active_info.items():
            if report_end is not None and report_end > s_ts:
                info_raw_intervals.append((s_ts, report_end, nm, et, ds))
                clipped_end_count += 1

        fault_spans = sorted(
            (b["start"], b["end"])
            for b in turb_blocks
            if pd.notna(b["start"]) and pd.notna(b["end"])
        )
        norm_t = normalize_turbine_code(turb)
        for s_ts, e_ts, nm, et, ds in info_raw_intervals:
            segs = [(s_ts, e_ts)]
            for fs, fe in fault_spans:
                next_segs = []
                for ss, ee in segs:
                    if fe <= ss or fs >= ee:
                        next_segs.append((ss, ee))
                    else:
                        if fs > ss:
                            next_segs.append((ss, fs))
                        if fe < ee:
                            next_segs.append((fe, ee))
                segs = next_segs
            for ss, ee in segs:
                if (ee - ss).total_seconds() > 0:
                    turb_blocks.append(
                        {
                            "Turbine": norm_t,
                            "Category": et,
                            "Event": nm,
                            "Event text": ds,
                            "start": ss,
                            "end": ee,
                        }
                    )

        # Başarısız kalkış köprüsü: arada EVENT_183 (Load operation) veya EVENT_146 (Low wind)
        # olmadan <= failed_startup_bridge_hours içinde tekrar duruşa düşen blokları birleştir.
        if failed_startup_bridge_hours > 0 and len(turb_blocks) > 1:
            healthy_markers = [
                col_ts[i]
                for i in idxs
                if col_st[i] == "ON" and col_nm[i] in {"EVENT_183", "EVENT_146"}
            ]
            turb_blocks.sort(key=lambda b: b["start"])
            bridged_blocks: List[Dict[str, Any]] = []
            max_gap_sec = failed_startup_bridge_hours * 3600.0
            for blk in turb_blocks:
                if (
                    bridged_blocks
                    and bridged_blocks[-1]["Category"] != EXTERNAL_DEMAND_CATEGORY
                    and blk["Category"] != EXTERNAL_DEMAND_CATEGORY
                    and pd.notna(bridged_blocks[-1]["end"])
                    and pd.notna(blk["start"])
                ):
                    prev_end = bridged_blocks[-1]["end"]
                    gap_sec = (blk["start"] - prev_end).total_seconds()
                    if 0 <= gap_sec <= max_gap_sec:
                        has_healthy = any(prev_end < m < blk["start"] for m in healthy_markers)
                        if not has_healthy:
                            if pd.isna(blk["end"]) or blk["end"] > prev_end:
                                bridged_blocks[-1]["end"] = blk["end"]
                            continue
                bridged_blocks.append(blk)
            turb_blocks = bridged_blocks

        raw_rows.extend(turb_blocks)

    if not raw_rows:
        return pd.DataFrame(
            columns=["Turbine", "Category", "Event", "Event text", "Time from", "Time to", "Duration", "Lost kWh"]
        ), 0, []

    out = pd.DataFrame(raw_rows)
    out = out.rename(columns={"start": "Time from", "end": "Time to"})
    out["Duration"] = [_format_duration_hhmmss(tf, tt) for tf, tt in zip(out["Time from"], out["Time to"])]
    out["Lost kWh"] = 0.0
    out = out[["Turbine", "Category", "Event", "Event text", "Time from", "Time to", "Duration", "Lost kWh"]]
    return out.sort_values(["Turbine", "Time from"], kind="mergesort").reset_index(drop=True), clipped_end_count, major_outage_turbines


class GEEngine:
    """GE WindSCADA (Saros) alarm/arıza logları için duruş elleçleme motoru."""

    oem: str = "GE"
    version: str = "2.0.1-ge-state-machine"
    ready: bool = True

    def required_inputs(self) -> List[InputSpec]:
        return [
            InputSpec(
                key="alarm_log",
                label="GE WindSCADA Event Log (.xlsx)",
                required=True,
                file_types=("xlsx", "xls"),
                help_text="GE WindSCADA sisteminden alınan Event Log Excel dosyasını yükleyin.",
                required_tags=("System", "Timestamp", "Status", "Name", "Event Type"),
                recommended_tags=("Description",),
            ),
            InputSpec(
                key="wind_speed",
                label="10 Dakikalık Rüzgar Hızı ve Sıcaklık (.xlsx) [Opsiyonel]",
                required=False,
                file_types=("xlsx", "xls"),
                help_text="10 dakikalık rüzgar/sıcaklık dosyası (kayıp hesabı için).",
                required_tags=("Date / Tarih", "Wind / Rüzgar Hızı (m/s)"),
                recommended_tags=("Temp / Ortam Sıcaklığı (°C)",),
            ),
        ]

    def run(
        self,
        inputs: Dict[str, bytes],
        plant_name: Optional[str] = None,
        **options: Any,
    ) -> EngineResult:
        raw_bytes = inputs.get("alarm_log")
        if not raw_bytes:
            raise ValueError("GE motoru için 'alarm_log' dosyası zorunludur.")

        df_raw = read_ge_event_log_excel(raw_bytes)
        report_start, report_end = _extract_ge_report_window(raw_bytes)
        has_state_events = (
            not df_raw.empty
            and "Name" in df_raw.columns
            and df_raw["Name"].astype(str).str.strip().str.upper().isin({"EVENT_006", "EVENT_181", "EVENT_182", "EVENT_183"}).any()
        )

        clipped_end_count = 0
        major_outage_turbines: List[str] = []
        if has_state_events:
            df_out, clipped_end_count, major_outage_turbines = process_ge_state_machine(
                df_raw,
                report_start=report_start,
                report_end=report_end,
                merge_gap_seconds=int(options.get("merge_gap_seconds", 60)),
            )
            audit_data: Dict[str, Any] = {
                "df_raw": df_raw,
                "mode": "state_machine",
                "report_start": report_start,
                "report_end": report_end,
                "major_outage_turbines": major_outage_turbines,
            }
            if df_out.empty:
                return EngineResult(
                    df_events=df_out,
                    oem=self.oem,
                    engine_version=self.version,
                    audit=audit_data,
                    quality_warnings=["Dosyada Fault, Safety Critical fault veya EVENT_003 duruş kaydı bulunamadı."],
                )
        else:
            df_faults, _ = filter_shutdown_events(df_raw)
            if df_faults.empty:
                df_empty = pd.DataFrame(
                    columns=["Turbine", "Category", "Event", "Event text", "Time from", "Time to", "Duration", "Lost kWh"]
                )
                return EngineResult(
                    df_events=df_empty,
                    oem=self.oem,
                    engine_version=self.version,
                    audit={"df_raw": df_raw, "df_faults": df_faults},
                    quality_warnings=["Dosyada Fault, Safety Critical fault veya EVENT_003 duruş kaydı bulunamadı."],
                )

            roles = detect_fault_roles(
                df_faults,
                manual_ranges=options.get("manual_ranges"),
                merge_gap_seconds=int(options.get("merge_gap_seconds", 5)),
                grid_recovery_timeout_seconds=int(options.get("grid_recovery_timeout_seconds", 1800)),
            )
            df_merged = merge_fault_blocks(df_faults, roles)

            # Kanonik şemaya dönüştür
            df_out = pd.DataFrame(
                {
                    "Turbine": df_merged["System"].apply(normalize_turbine_code),
                    "Category": df_merged["Event Type"].astype(str),
                    "Event": df_merged["Name"].astype(str),
                    "Event text": (
                        df_merged["Description"].fillna(df_merged["Name"]).astype(str)
                        if "Description" in df_merged.columns
                        else df_merged["Name"].astype(str)
                    ),
                    "Time from": pd.to_datetime(df_merged["Başlangıç Zamanı"], errors="coerce"),
                    "Time to": pd.to_datetime(df_merged["Bitiş Zamanı"], errors="coerce"),
                }
            )
            df_out["Duration"] = [
                _format_duration_hhmmss(tf, tt)
                for tf, tt in zip(df_out["Time from"], df_out["Time to"])
            ]
            df_out["Lost kWh"] = 0.0
            audit_data = {
                "df_raw": df_raw,
                "df_faults": df_faults,
                "roles": roles,
                "df_merged_ge": df_merged,
                "mode": "legacy_fault_only",
            }

        if bool(options.get("validate_ownership", True)) and plant_name:
            ok, invalid, msg = validate_turbine_ownership(df_out, plant_name, self.oem)
            if not ok:
                raise TurbineOwnershipError(msg, invalid_turbines=invalid)

        warnings_list: List[str] = []
        n_unclosed = int(df_out["Time to"].isna().sum())
        n_orphan_end = int(df_out["Time from"].isna().sum())
        if major_outage_turbines:
            warnings_list.append(
                f"{len(major_outage_turbines)} türbin ({', '.join(major_outage_turbines)}) Üçlü İmza "
                f"(max güç < 10 kW, EVENT_183=0, Arıza>0) ile tam dönem majör duruş olarak işlendi."
            )
        if clipped_end_count > 0 and report_end is not None:
            warnings_list.append(
                f"{clipped_end_count} adet ay sonuna kadar devam eden duruş rapor bitiş tarihine ({report_end}) kırpıldı."
            )
        elif clipped_end_count > 0:
            warnings_list.append(
                f"{clipped_end_count} adet kapanmamış duruş dosyanın son zaman damgasına kırpıldı "
                "(rapor sonu okunamadığı için Time to boş bırakılmadı)."
            )
        if n_unclosed > 0:
            warnings_list.append(
                f"{n_unclosed} adet kapanmamış arıza (OFF sinyali yok) tespit edildi; Bitiş Zamanı boş bırakıldı."
            )
        if n_orphan_end > 0:
            warnings_list.append(
                f"{n_orphan_end} adet başlangıcı olmayan bitiş (pencere öncesi başlamış) tespit edildi; Başlangıç Zamanı boş bırakıldı."
            )

        return EngineResult(
            df_events=df_out.reset_index(drop=True),
            oem=self.oem,
            engine_version=self.version,
            audit=audit_data,
            quality_warnings=warnings_list,
        )
