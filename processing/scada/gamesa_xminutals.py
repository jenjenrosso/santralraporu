"""
Gamesa XMinutals (Report: XMinutals) 10 Dakikalık Çok Sekmeli SCADA Elleçleme Modülü.

Yapı ve Kurallar:
1. Dosya türü: Her türbin için ayrı sekme ('T01', 'T02', ..., 'T14') ve sayfaya
   sığmayan sütunların yatayda taşındığı devam sekmeleri ('T05 (2)', 'T09 (2)' vb.).
2. Başlık satırı sekmesine göre dinamik (genellikle satır 9 veya 10) olarak
   'Date' ve en az bir ölçüm sütunu ('Active Power', 'Wind Speed', 'Ambient Temp')
   aranarak tespit edilir.
3. 'T05' + 'T05 (2)' gibi aynı türbine ait parçalı sekmeler (Turbine, PCTimeStamp)
   anahtarı üzerinde ilk boş-olmayan değerler alınarak (groupby.first) tek satırda
   birleştirilir.
4. Türbin kodları normalize_turbine_code() ile WTG01..WTGn biçimine çevrilir ve
   tarihler DD.MM.YYYY (dayfirst=True) olarak ayrıştırılır.
"""

import io
import re
from typing import Any, List, Optional, Tuple

import numpy as np
import openpyxl
import pandas as pd

from loaders.event_processor import normalize_turbine_code


def _open_workbook(file_source: Any):
    if isinstance(file_source, (bytes, bytearray)):
        return openpyxl.load_workbook(io.BytesIO(file_source), read_only=True, data_only=True)
    if isinstance(file_source, io.BytesIO):
        file_source.seek(0)
        return openpyxl.load_workbook(file_source, read_only=True, data_only=True)
    if hasattr(file_source, "getvalue"):
        return openpyxl.load_workbook(io.BytesIO(file_source.getvalue()), read_only=True, data_only=True)
    return openpyxl.load_workbook(file_source, read_only=True, data_only=True)


def _strip_sheet_suffix(sheet_name: str) -> str:
    return re.sub(r"\s*\(\d+\)\s*$", "", str(sheet_name or "")).strip()


def _find_xminutals_header_row(rows: List[tuple]) -> Optional[int]:
    for idx, row in enumerate(rows[:20]):
        if not row:
            continue
        vals = [str(x).strip().lower() for x in row if x is not None]
        if not vals:
            continue
        has_date = any(v == "date" or v.startswith("date") or "tarih" in v for v in vals)
        has_metric = any(
            any(
                k in v
                for k in (
                    "active power",
                    "wind speed",
                    "ambient temp",
                    "nacelle position",
                    "pitch angle",
                    "pitch position",
                    "reactive power",
                    "wind dir",
                )
            )
            for v in vals
        )
        if has_date and has_metric:
            return idx
    return None


def is_gamesa_xminutals_excel(file_source: Any) -> bool:
    """Dosyanın Gamesa XMinutals (çok sekmeli 10 dk SCADA) formatında olup olmadığını tespit eder."""
    try:
        wb = _open_workbook(file_source)
    except Exception:
        return False

    try:
        candidate_sheets = [
            s for s in wb.sheetnames
            if s.lower() not in ("report parameters", "parameters", "summary")
        ][:3]
        for s in candidate_sheets:
            ws = wb[s]
            sample_rows = []
            has_xminutals_banner = False
            for idx, r in enumerate(ws.iter_rows(values_only=True)):
                sample_rows.append(r)
                if idx < 8 and r and any("xminutals" in str(c).lower() for c in r if c is not None):
                    has_xminutals_banner = True
                if idx >= 19:
                    break
            if has_xminutals_banner or _find_xminutals_header_row(sample_rows) is not None:
                return True
    except Exception:
        return False
    finally:
        wb.close()
    return False


# Gamesa XMinutals opsiyonel ek metrik kolonları -> sistem kanonik kolon adları
_OPTIONAL_METRIC_CANONICAL = (
    ("wind_dir", "WindDir_deg"),
    ("pitch", "Blades PitchAngle Avg."),
    ("wind_std", "Ambient WindSpeed StdDev"),
    ("reactive", "Production LatestAverage Total Reactive Power Avg."),
    ("power_limit", "ActivePowerLimit_kW"),
    ("wind_dir_rel", "Ambient WindDir Relative Avg."),
)


def _map_columns(header: tuple) -> dict:
    cols = {}
    for idx, name in enumerate(header):
        if name is None:
            continue
        cn = re.sub(r"\s+", " ", str(name).strip().lower())
        if "date" in cn or "tarih" in cn:
            cols.setdefault("date", idx)
        elif "device" in cn or "turbine" in cn or "türbin" in cn:
            cols.setdefault("device", idx)
        elif "active power" in cn and "limit" not in cn and "reactive" not in cn and "bit" not in cn:
            cols.setdefault("power", idx)
        elif "reactive power" in cn:
            cols.setdefault("reactive", idx)
        elif ("power limit" in cn or "active power limit" in cn) and "bit" not in cn and "limited by" not in cn:
            cols.setdefault("power_limit", idx)
        elif ("ambient temp" in cn or "dış ortam" in cn or "temperature" in cn or "sıcaklık" in cn or "sicaklik" in cn) and not any(
            ex in cn for ex in ("phase", "bearing", "gear", "gen", "oil", "nacelle", "hub", "transformer", "converter")
        ):
            cols.setdefault("temp", idx)
        elif ("wind speed" in cn or "rüzgar hız" in cn or "ruzgar hiz" in cn) and any(
            sk in cn for sk in ("std", "stddev", "dev.", "standart")
        ):
            cols.setdefault("wind_std", idx)
        elif ("wind speed" in cn or "rüzgar hız" in cn or "ruzgar hiz" in cn) and not any(
            ex in cn for ex in ("dir", "std", "min", "max")
        ):
            cols.setdefault("wind", idx)
        elif ("nacelle position" in cn or "wind dir" in cn or "rüzgar yön" in cn or "ruzgar yon" in cn) and "relative" not in cn and "std" not in cn:
            cols.setdefault("wind_dir", idx)
        elif ("relative" in cn and ("wind dir" in cn or "nacelle" in cn or "vane" in cn)) or "wind vane" in cn:
            cols.setdefault("wind_dir_rel", idx)
        elif ("pitch angle" in cn or "pitch position" in cn) and "std" not in cn and "ref" not in cn and "setpoint" not in cn:
            cols.setdefault("pitch", idx)
    return cols


def parse_gamesa_xminutals_excel(file_source: Any) -> Tuple[pd.DataFrame, List[str]]:
    """
    Tek bir Gamesa XMinutals Excel dosyasındaki tüm türbin sekmelerini (T01..Tn ve
    yatay devam sekmeleri T05 (2) vb.) okuyup (Turbine, PCTimeStamp) bazında birleştirir.
    Temel metriklerin (Active Power, Wind Speed, Ambient Temp) yanı sıra dosyada
    mevcutsa Nacelle Position (WindDir_deg), Pitch Angle (Blades PitchAngle Avg.),
    Wind Speed StdDev, Reactive Power ve Power Limit kolonlarını da korur.
    """
    wb = _open_workbook(file_source)
    warnings_list: List[str] = []
    frames: List[pd.DataFrame] = []
    merged_split_sheets: List[str] = []

    try:
        for s_name in wb.sheetnames:
            if s_name.lower() in ("report parameters", "parameters", "summary"):
                continue
            ws = wb[s_name]
            rows = list(ws.iter_rows(values_only=True))
            if not rows:
                continue

            h_idx = _find_xminutals_header_row(rows)
            if h_idx is None:
                continue

            cmap = _map_columns(rows[h_idx])
            date_idx = cmap.get("date")
            if date_idx is None:
                continue

            base_sheet = _strip_sheet_suffix(s_name)
            if base_sheet != s_name.strip():
                merged_split_sheets.append(s_name)

            # Device sütununda ilk veri satırında türbin kodu varsa onu da kontrol et
            raw_t = base_sheet
            dev_idx = cmap.get("device")
            if dev_idx is not None:
                for r in rows[h_idx + 1:h_idx + 5]:
                    if len(r) > dev_idx and r[dev_idx] is not None and str(r[dev_idx]).strip():
                        raw_t = str(r[dev_idx]).strip()
                        break
            turb_code = normalize_turbine_code(raw_t)

            p_idx = cmap.get("power")
            t_idx = cmap.get("temp")
            w_idx = cmap.get("wind")
            opt_indices = [
                (canon_name, cmap[key])
                for key, canon_name in _OPTIONAL_METRIC_CANONICAL
                if key in cmap
            ]

            dates = []
            p_vals = []
            t_vals = []
            w_vals = []
            opt_vals = {canon_name: [] for canon_name, _ in opt_indices}

            for r in rows[h_idx + 1:]:
                if len(r) <= date_idx or r[date_idx] is None:
                    continue
                d_val = r[date_idx]
                if isinstance(d_val, str) and not d_val.strip():
                    continue
                dates.append(d_val)
                p_vals.append(r[p_idx] if p_idx is not None and len(r) > p_idx else None)
                t_vals.append(r[t_idx] if t_idx is not None and len(r) > t_idx else None)
                w_vals.append(r[w_idx] if w_idx is not None and len(r) > w_idx else None)
                for canon_name, o_idx in opt_indices:
                    opt_vals[canon_name].append(r[o_idx] if len(r) > o_idx else None)

            if not dates:
                continue

            data_dict = {
                "PCTimeStamp": pd.to_datetime(pd.Series(dates), dayfirst=True, errors="coerce"),
                "Turbine": turb_code,
                "Active Power": pd.to_numeric(pd.Series(p_vals), errors="coerce"),
                "Ambient Temp": pd.to_numeric(pd.Series(t_vals), errors="coerce"),
                "Wind Speed": pd.to_numeric(pd.Series(w_vals), errors="coerce"),
            }
            for canon_name, vals_list in opt_vals.items():
                data_dict[canon_name] = pd.to_numeric(pd.Series(vals_list), errors="coerce")

            df_s = pd.DataFrame(data_dict)
            df_s = df_s.dropna(subset=["PCTimeStamp"])
            if not df_s.empty:
                frames.append(df_s)
    finally:
        wb.close()

    if not frames:
        raise ValueError("Gamesa XMinutals dosyasında okunabilir türbin verisi bulunamadı.")

    df_all = pd.concat(frames, ignore_index=True)
    # Yatay taşan '(2)' sekmelerini ve aynı (Turbine, PCTimeStamp) kayıtlarını
    # ilk boş-olmayan değerlerle tek satırda birleştir.
    df_merged = (
        df_all.groupby(["Turbine", "PCTimeStamp"], as_index=False, sort=True)
        .first()
        .sort_values(["Turbine", "PCTimeStamp"])
        .reset_index(drop=True)
    )
    # Standart kolon sırası + dosyada bulunan opsiyonel kanonik kolonlar
    base_cols = ["PCTimeStamp", "Turbine", "Active Power", "Wind Speed", "Ambient Temp"]
    extra_cols = [
        canon_name
        for _, canon_name in _OPTIONAL_METRIC_CANONICAL
        if canon_name in df_merged.columns and df_merged[canon_name].notna().any()
    ]
    df_merged = df_merged[base_cols + extra_cols]

    if merged_split_sheets:
        warnings_list.append(
            f"Taşan devam sekmeleri otomatik birleştirildi: {', '.join(merged_split_sheets)}"
        )

    return df_merged, warnings_list
