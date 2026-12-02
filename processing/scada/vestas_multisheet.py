"""
Vestas Çok Sekmeli (Metrik Bazlı Wide Format) 10 Dakikalık SCADA Elleçleme Modülü.

Örnek yapı (örn. Koru 2026 veri.xlsx):
- Sekmeler: 'active power', 'active power limit', 'wind speed', 'ambient temp',
            'Internal derate state', 'Internal derate state time', 'run hour,'
- Her sekmede satır 1: 'PCTimeStamp', 'T01_<Tag> (1)', 'T02_<Tag> (2)', ..., 'T16_<Tag> (16)'
- Tüm sekmeler okunur, türbin kodları normalize_turbine_code() ile WTG01..WTGn biçimine
  çevrilir ve tek bir uzun (long) DataFrame'de (PCTimeStamp, Turbine, metrikler) birleştirilir.
"""
from __future__ import annotations

import io
import re
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
import pandas as pd

from loaders.event_processor import normalize_turbine_code


_SHEET_METRIC_MAP: List[Tuple[Tuple[str, ...], str]] = [
    (("active power limit", "power limit"), "Active power limit"),
    (("internal derate state time", "derate state time", "derate time"), "Grid Production Power InternalDerateTime"),
    (("internal derate state", "derate state"), "Grid Production Power InternalDerateState"),
    (("active power", "grid production power", "production power", "power avg", "aktif güç", "aktif guc", "üretim", "uretim"), "Grid Production Power Avg."),
    (("wind speed", "windspeed"), "Ambient WindSpeed Avg."),
    (("ambient temp", "temperature"), "Ambient Temp. Avg."),
    (("run hour", "run_hour", "hourcounter"), "HourCounters Average Run"),
]


def _open_workbook(file_source: Any):
    if isinstance(file_source, (bytes, bytearray)):
        return openpyxl.load_workbook(io.BytesIO(file_source), read_only=True, data_only=True)
    if isinstance(file_source, io.BytesIO):
        file_source.seek(0)
        return openpyxl.load_workbook(file_source, read_only=True, data_only=True)
    if hasattr(file_source, "getvalue"):
        return openpyxl.load_workbook(io.BytesIO(file_source.getvalue()), read_only=True, data_only=True)
    return openpyxl.load_workbook(file_source, read_only=True, data_only=True)


def _canonical_metric_for_sheet(sheet_name: str, headers: Optional[List[str]] = None) -> Optional[str]:
    s_low = str(sheet_name or "").strip().lower().rstrip(",")
    if s_low == "power":
        return "Grid Production Power Avg."
    for keywords, canonical in _SHEET_METRIC_MAP:
        if any(k in s_low for k in keywords):
            return canonical
    # Yedek: Sekme adı farklıysa (örn. 'Sayfa4', 'Güç') ilk satırdaki SCADA tag adından tespit et
    if headers:
        sample_hdr = " ".join(str(h or "").lower() for h in headers[1:5])
        if sample_hdr.strip():
            for keywords, canonical in _SHEET_METRIC_MAP:
                if any(k in sample_hdr for k in keywords):
                    return canonical
    return None


def _extract_turbine_from_col(col_name: str) -> Optional[str]:
    s = str(col_name or "").strip()
    m = re.match(r"^(?:WTG|T)[_\s-]*0*(\d+)\b", s, flags=re.IGNORECASE)
    if m:
        return normalize_turbine_code(f"WTG{int(m.group(1)):02d}")
    m2 = re.search(r"\((\d+)\)\s*$", s)
    if m2:
        return normalize_turbine_code(f"WTG{int(m2.group(1)):02d}")
    return None


def is_vestas_multisheet_excel(file_source: Any) -> bool:
    """Dosyanın metrik bazlı çok-sekmeli Vestas SCADA Excel'i olup olmadığını kontrol eder."""
    try:
        wb = _open_workbook(file_source)
    except Exception:
        return False

    try:
        sheets = list(wb.sheetnames)
        if len(sheets) < 2:
            return False
        matched_sheets = [s for s in sheets if _canonical_metric_for_sheet(s) is not None]
        if len(matched_sheets) < 2:
            return False

        # En az bir eşleşen sekmede PCTimeStamp + T01_... / WTG01_... yapısı olmalı
        ws = wb[matched_sheets[0]]
        first_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
        if not first_row:
            return False
        headers = [str(c or "").strip() for c in first_row if c is not None]
        has_ts = any("pctimestamp" in h.lower() or h.lower() == "timestamp" for h in headers)
        has_wide_turb = any(_extract_turbine_from_col(h) is not None for h in headers[1:])
        return bool(has_ts and has_wide_turb)
    finally:
        try:
            wb.close()
        except Exception:
            pass


def parse_vestas_multisheet_excel(file_source: Any) -> Tuple[pd.DataFrame, List[str]]:
    """
    Tüm metrik sekmelerini düşük RAM tüketimiyle (openpyxl read_only + wide->long)
    okuyup tek bir birleşik 10 dakikalık SCADA DataFrame'i döner.
    """
    warnings: List[str] = []
    wb = _open_workbook(file_source)
    try:
        sheets = list(wb.sheetnames)
        metric_frames: Dict[str, pd.DataFrame] = {}

        for sname in sheets:
            ws = wb[sname]
            rows_iter = ws.iter_rows(values_only=True)
            header_raw = next(rows_iter, None)
            if not header_raw:
                continue

            headers = [str(h).strip() if h is not None else "" for h in header_raw]
            canonical = _canonical_metric_for_sheet(sname, headers=headers)
            if not canonical:
                warnings.append(f"Tanınmayan sekme atlandı: '{sname}'")
                continue
            ts_idx = next(
                (i for i, h in enumerate(headers) if "pctimestamp" in h.lower() or "timestamp" in h.lower()),
                0,
            )

            turb_cols: List[Tuple[int, str]] = []
            for idx, h in enumerate(headers):
                if idx == ts_idx or not h:
                    continue
                t_code = _extract_turbine_from_col(h)
                if t_code:
                    turb_cols.append((idx, t_code))

            if not turb_cols:
                warnings.append(f"'{sname}' sekmesinde türbin sütunu bulunamadı.")
                continue

            # Sütun indekslerini sıralı al
            sel_indices = [ts_idx] + [idx for idx, _ in turb_cols]
            col_names = ["PCTimeStamp"] + [tc for _, tc in turb_cols]

            data_rows = []
            for row in rows_iter:
                if row is None:
                    continue
                ts_val = row[ts_idx] if ts_idx < len(row) else None
                if ts_val is None:
                    continue
                data_rows.append([row[i] if i < len(row) else None for i in sel_indices])

            if not data_rows:
                continue

            df_wide = pd.DataFrame(data_rows, columns=col_names)
            df_wide["PCTimeStamp"] = pd.to_datetime(df_wide["PCTimeStamp"], errors="coerce")
            df_wide = df_wide.dropna(subset=["PCTimeStamp"])
            if df_wide.empty:
                continue

            # Wide -> Long dönüşümü
            df_long = df_wide.melt(
                id_vars=["PCTimeStamp"],
                value_vars=[tc for _, tc in turb_cols],
                var_name="Turbine",
                value_name=canonical,
            )
            df_long[canonical] = pd.to_numeric(df_long[canonical], errors="coerce")
            df_long = df_long.drop_duplicates(subset=["PCTimeStamp", "Turbine"], keep="last")
            metric_frames[canonical] = df_long

        if not metric_frames:
            return pd.DataFrame(), warnings

        # En kapsamlı metrikten başlayarak outer merge yerine index birleşimi (hızlı & düşük RAM)
        ordered_metrics = sorted(metric_frames.keys(), key=lambda m: len(metric_frames[m]), reverse=True)
        merged = metric_frames[ordered_metrics[0]].set_index(["PCTimeStamp", "Turbine"])
        for m in ordered_metrics[1:]:
            s_col = metric_frames[m].set_index(["PCTimeStamp", "Turbine"])[m]
            merged[m] = s_col

        merged = merged.reset_index().sort_values(["Turbine", "PCTimeStamp"]).reset_index(drop=True)
        warnings.append(
            f"Vestas Çok-Sekmeli SCADA birleştirildi: {len(metric_frames)} metrik sekmesi "
            f"({', '.join(ordered_metrics)}), {merged['Turbine'].nunique()} türbin, {len(merged):,} satır."
        )
        return merged, warnings
    finally:
        try:
            wb.close()
        except Exception:
            pass
