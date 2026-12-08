"""
Vestas Çok Sekmeli (Metrik Bazlı Wide Format) 10 Dakikalık SCADA Elleçleme Modülü.

Örnek yapı (örn. Koru / Bandırma çok sekmeli Vestas Excel):
- Sekmeler: 'active power', 'active power limit', 'wind speed', 'ambient temp',
            'Internal derate state', 'Internal derate state time', 'run hour',
            'pitch angle', 'pitch stddev', 'winddir relative', 'winddir absolute' vb.
- Her sekmede başlık satırı: 'PCTimeStamp', 'T01_<Tag> (1)', 'T02_<Tag> (2)', ...
- Eksik sekmeler, eksik türbinler, farklı tarih kapsamları veya tanınmayan
  sekmeler sistemin çökmesine yol açmaz; mevcut tüm sekmeler dış birleşim (outer)
  ile birleştirilir, eksik hücreler NaN kalır.
"""
from __future__ import annotations

import io
import itertools
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

import openpyxl
import pandas as pd

from loaders.event_processor import normalize_turbine_code


# Daha özgül anahtar kelimeler önce gelmelidir (ör. StdDev > Avg, Relative > Absolute, Possible/Reactive/Limit > Active Power).
_SHEET_METRIC_MAP: List[Tuple[Tuple[str, ...], str]] = [
    (("windspeed stddev", "wind speed stddev", "wind stddev"), "Ambient WindSpeed StdDev"),
    (("active power limit", "activepowerlimit", "power limit"), "Active power limit"),
    (("possible power", "possiblepower"), "Grid Production PossiblePower Avg."),
    (("reactive power", "reactivepower"), "Production LatestAverage Total Reactive Power Avg."),
    (("internal derate state time", "internalderatetime", "derate state time", "derate time"), "Grid Production Power InternalDerateTime"),
    (("internal derate state", "internalderatestate", "derate state"), "Grid Production Power InternalDerateState"),
    (("active power", "activepower", "grid production power", "production power", "power avg", "aktif güç", "aktif guc", "üretim", "uretim"), "Grid Production Power Avg."),
    (("wind speed", "windspeed", "rüzgar hız", "ruzgar hiz"), "Ambient WindSpeed Avg."),
    (
        (
            "winddir relative",
            "wind dir relative",
            "wind direction relative",
            "relative wind",
            "winddir rel",
            "bağıl rüzgar",
            "bagil ruzgar",
            "yaw error",
            "yaw misalignment",
            "misalignment",
            "yaw",
        ),
        "Ambient WindDir Relative Avg.",
    ),
    (
        (
            "winddir absolute",
            "wind dir absolute",
            "wind direction absolute",
            "winddir_deg",
            "wind direction",
            "wind dir",
            "winddir",
            "rüzgar yön",
            "ruzgar yon",
        ),
        "WindDir_deg",
    ),
    (("pitchangle stddev", "pitch angle stddev", "pitch stddev", "pitch_std"), "Blades PitchAngle StdDev"),
    (("pitchangle", "pitch angle", "blades pitch", "blade pitch", "kanat açısı", "kanat acisi", "pitch"), "Blades PitchAngle Avg."),
    (("ambient temp", "ambienttemp", "temperature", "dış ortam", "sicaklik", "sıcaklık"), "Ambient Temp. Avg."),
    (("alarm active", "alarmactive", "alarm hour", "alarm_hour"), "HourCounters Average AlarmActive Avg."),
    (("run hour", "run_hour", "run avg", "hourcounter"), "HourCounters Average Run"),
]

_TS_KEYS = ("pctimestamp", "pc timestamp", "timestamp", "tarih", "date/time", "datetime")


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
    # Yedek: Sekme adı farklıysa (örn. 'Sayfa4', 'Veri') başlıktaki SCADA tag adından tespit et
    if headers:
        non_ts = [
            str(h).strip().lower()
            for h in headers
            if h and not any(tk in str(h).strip().lower() for tk in _TS_KEYS)
        ]
        sample_hdr = " ".join(non_ts[:8])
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
    m_mid = re.search(r"(?:^|[_\s-])(?:WTG|T)[_\s-]*0*(\d+)(?:$|[_\s-])", s, flags=re.IGNORECASE)
    if m_mid:
        return normalize_turbine_code(f"WTG{int(m_mid.group(1)):02d}")
    m2 = re.search(r"\((\d+)\)\s*$", s)
    if m2:
        return normalize_turbine_code(f"WTG{int(m2.group(1)):02d}")
    return None


def _is_ts_header(cell_val: Any) -> bool:
    cl = str(cell_val or "").strip().lower()
    return bool(cl) and any(tk in cl for tk in _TS_KEYS)


def _find_header_and_peek(rows_iter: Iterable[Any], max_scan: int = 10) -> Tuple[Optional[List[str]], List[Any]]:
    """İlk max_scan satır içinde zaman damgası başlık satırını bulur; yoksa ilk boş olmayan satıra döner."""
    buffered: List[Tuple[Any, ...]] = []
    for _ in range(max_scan):
        row = next(rows_iter, None)  # type: ignore[arg-type]
        if row is None:
            break
        if not any(v is not None and str(v).strip() != "" for v in row):
            continue
        cells = [str(v).strip() if v is not None else "" for v in row]
        if any(_is_ts_header(c) for c in cells):
            return cells, []
        buffered.append(tuple(row))
    if not buffered:
        return None, []
    first = [str(v).strip() if v is not None else "" for v in buffered[0]]
    return first, buffered[1:]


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

        matched_sheets: List[Tuple[str, List[str]]] = []
        for sname in sheets:
            ws = wb[sname]
            rows_iter = ws.iter_rows(values_only=True)
            headers, _ = _find_header_and_peek(rows_iter, max_scan=10)
            if not headers:
                continue
            if _canonical_metric_for_sheet(sname, headers=headers) is not None:
                matched_sheets.append((sname, headers))

        if len(matched_sheets) < 2:
            return False

        for _, headers in matched_sheets:
            ts_idx = next((i for i, h in enumerate(headers) if _is_ts_header(h)), None)
            if ts_idx is None:
                continue
            has_wide_turb = any(
                _extract_turbine_from_col(h) is not None
                for i, h in enumerate(headers)
                if i != ts_idx and h
            )
            if has_wide_turb:
                return True
        return False
    except Exception:
        return False
    finally:
        try:
            wb.close()
        except Exception:
            pass


def parse_vestas_multisheet_excel(file_source: Any) -> Tuple[pd.DataFrame, List[str]]:
    """
    Tüm metrik sekmelerini düşük RAM tüketimiyle (openpyxl read_only + wide->long)
    okuyup tek bir birleşik 10 dakikalık SCADA DataFrame'i döner.
    Bazı sekmeler, tag'ler veya türbinler eksikse hata vermeden uyarı üretir ve
    mevcut verileri dış birleşim (outer join) ile korur.
    """
    warnings: List[str] = []
    wb = _open_workbook(file_source)
    try:
        sheets = list(wb.sheetnames)
        metric_frames: Dict[str, pd.DataFrame] = {}

        for sname in sheets:
            ws = wb[sname]
            rows_iter = ws.iter_rows(values_only=True)
            headers, trailing_buf = _find_header_and_peek(rows_iter, max_scan=10)
            if not headers:
                warnings.append(f"Boş sekme atlandı: '{sname}'")
                continue

            canonical = _canonical_metric_for_sheet(sname, headers=headers)
            if not canonical:
                warnings.append(f"Tanınmayan sekme atlandı: '{sname}'")
                continue

            ts_idx = next((i for i, h in enumerate(headers) if _is_ts_header(h)), 0)

            turb_cols: List[Tuple[int, str]] = []
            seen_turbs: set[str] = set()
            for idx, h in enumerate(headers):
                if idx == ts_idx or not h:
                    continue
                t_code = _extract_turbine_from_col(h)
                if t_code:
                    # Aynı sekmede aynı türbin kolonu tekrar ediyorsa sonuncusunu veya ilkini çakışmasız tut
                    if t_code in seen_turbs:
                        turb_cols = [(i2, t2) for i2, t2 in turb_cols if t2 != t_code]
                    seen_turbs.add(t_code)
                    turb_cols.append((idx, t_code))

            if not turb_cols:
                warnings.append(f"'{sname}' sekmesinde türbin sütunu bulunamadı (atlandı).")
                continue

            sel_indices = [ts_idx] + [idx for idx, _ in turb_cols]
            col_names = ["PCTimeStamp"] + [tc for _, tc in turb_cols]

            data_rows = []
            for row in itertools.chain(trailing_buf, rows_iter):
                if row is None:
                    continue
                ts_val = row[ts_idx] if ts_idx < len(row) else None
                if ts_val is None or str(ts_val).strip() == "":
                    continue
                data_rows.append([row[i] if i < len(row) else None for i in sel_indices])

            if not data_rows:
                warnings.append(f"'{sname}' sekmesinde veri satırı bulunamadı (atlandı).")
                continue

            df_wide = pd.DataFrame(data_rows, columns=col_names)
            df_wide["PCTimeStamp"] = pd.to_datetime(df_wide["PCTimeStamp"], errors="coerce")
            df_wide = df_wide.dropna(subset=["PCTimeStamp"])
            if df_wide.empty:
                warnings.append(f"'{sname}' sekmesinde geçerli tarih bulunamadı (atlandı).")
                continue

            df_long = df_wide.melt(
                id_vars=["PCTimeStamp"],
                value_vars=[tc for _, tc in turb_cols],
                var_name="Turbine",
                value_name=canonical,
            )
            df_long[canonical] = pd.to_numeric(df_long[canonical], errors="coerce").astype("float32")
            df_long = df_long.drop_duplicates(subset=["PCTimeStamp", "Turbine"], keep="last")

            if canonical in metric_frames:
                prev_s = metric_frames[canonical].set_index(["PCTimeStamp", "Turbine"])[canonical]
                curr_s = df_long.set_index(["PCTimeStamp", "Turbine"])[canonical]
                df_long = curr_s.combine_first(prev_s).reset_index()
            metric_frames[canonical] = df_long

        if not metric_frames:
            warnings.append("Geçerli SCADA metrik sekmesi bulunamadı.")
            return pd.DataFrame(), warnings

        # Outer index concat: farklı sekmelerde farklı türbin/tarih kapsamı olsa bile hiçbir satır kaybolmaz
        ordered_metrics = sorted(metric_frames.keys(), key=lambda m: len(metric_frames[m]), reverse=True)
        series_list = [
            metric_frames[m].set_index(["PCTimeStamp", "Turbine"])[m]
            for m in ordered_metrics
        ]
        merged = pd.concat(series_list, axis=1)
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
