"""
Ortak 10 Dakikalık SCADA Rüzgar Hızı ve Sıcaklık Konsolidasyon Modülü (OEM bağımsız).
Çok sekmeli SCADA Excel dosyasını (T01..Tn veya WTG01..WTGn) okuyup yan yana birleştirir,
boş hücreleri aynı andaki diğer türbinlerin ortalamasıyla tamamlar ve saha geneli kesintileri tespit eder.
"""

import io
from typing import Any, Dict, List, Optional

import numpy as np
import openpyxl
import pandas as pd

from loaders.event_processor import normalize_turbine_code


def consolidate_wind_sheets(
    file_source: Any,
    expected_turbines: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Çok sekmeli 10 dakikalık SCADA rüzgar/sıcaklık Excel dosyasını konsolide eder.
    """
    if isinstance(file_source, (bytes, bytearray)):
        bio = io.BytesIO(file_source)
        wb = openpyxl.load_workbook(bio, read_only=True)
    elif isinstance(file_source, io.BytesIO):
        file_source.seek(0)
        wb = openpyxl.load_workbook(file_source, read_only=True)
    else:
        wb = openpyxl.load_workbook(file_source, read_only=True)

    sheets = [
        s for s in wb.sheetnames
        if s != "Report Parameters" and (s.startswith("T") or s.startswith("WTG"))
    ]
    if not sheets:
        return {"error": "Geçerli türbin sekmesi (T01, T02...) bulunamadı."}

    dfs_wind = []
    dfs_temp = []
    sheet_info = []

    for s in sheets:
        ws = wb[s]
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue

        h_idx = None
        for i, r in enumerate(rows[:15]):
            if r and any(c and ("date" in str(c).lower() or "tarih" in str(c).lower()) for c in r):
                h_idx = i
                break

        if h_idx is None:
            h_idx = 10 if s in ("T01", "WTG01") else 9

        header = rows[h_idx]
        date_col, temp_col, wind_col = None, None, None

        for col_i, col_name in enumerate(header):
            if col_name is None:
                continue
            cn = str(col_name).lower()
            if "date" in cn or "tarih" in cn or "zaman" in cn:
                date_col = col_i
            elif "temp" in cn or "sıcaklık" in cn or "sicaklik" in cn:
                temp_col = col_i
            elif "wind" in cn or "rüzgar" in cn or "ruzgar" in cn:
                wind_col = col_i

        if date_col is None or wind_col is None:
            continue

        t_code = normalize_turbine_code(s)

        data_w = []
        data_t = []
        for r in rows[h_idx + 1:]:
            if len(r) > max(date_col, wind_col) and r[date_col] is not None:
                d_str = str(r[date_col]).strip()
                if d_str:
                    w_val = float(r[wind_col]) if r[wind_col] is not None and str(r[wind_col]).strip() != "" else np.nan
                    t_val = (
                        float(r[temp_col])
                        if temp_col is not None and len(r) > temp_col and r[temp_col] is not None and str(r[temp_col]).strip() != ""
                        else np.nan
                    )
                    data_w.append((d_str, w_val))
                    data_t.append((d_str, t_val))

        dw = pd.DataFrame(data_w, columns=["Date", t_code])
        dw["Date"] = pd.to_datetime(dw["Date"], format="%d.%m.%Y %H:%M:%S.%f", errors="coerce")
        if dw["Date"].isna().all() and data_w:
            dw["Date"] = pd.to_datetime([x[0] for x in data_w], dayfirst=True, errors="coerce")
        dw = dw.dropna(subset=["Date"]).drop_duplicates(subset=["Date"]).set_index("Date")
        dfs_wind.append(dw)

        dt = pd.DataFrame(data_t, columns=["Date", t_code])
        dt["Date"] = pd.to_datetime(dt["Date"], format="%d.%m.%Y %H:%M:%S.%f", errors="coerce")
        if dt["Date"].isna().all() and data_t:
            dt["Date"] = pd.to_datetime([x[0] for x in data_t], dayfirst=True, errors="coerce")
        dt = dt.dropna(subset=["Date"]).drop_duplicates(subset=["Date"]).set_index("Date")
        dfs_temp.append(dt)

        sheet_info.append({"Sayfa": s, "Turbine": t_code, "Baslik_Satiri": h_idx + 1, "Satir_Sayisi": len(dw)})

    if not dfs_wind:
        return {"error": "Rüzgar verisi içeren sekme bulunamadı."}

    df_wind_raw = pd.concat(dfs_wind, axis=1, sort=True)
    df_temp_raw = pd.concat(dfs_temp, axis=1, sort=True)

    if expected_turbines:
        exp_set = [normalize_turbine_code(t) for t in expected_turbines]
        ordered_cols = [c for c in exp_set if c in df_wind_raw.columns] + [
            c for c in sorted(df_wind_raw.columns) if c not in exp_set
        ]
    else:
        ordered_cols = sorted(df_wind_raw.columns)

    df_wind_raw = df_wind_raw.reindex(columns=ordered_cols)
    df_temp_raw = df_temp_raw.reindex(columns=ordered_cols)

    all_null_mask = df_wind_raw.isna().all(axis=1)
    saha_kesintileri: List[Dict[str, Any]] = []

    if all_null_mask.any():
        null_dates = df_wind_raw.index[all_null_mask]
        cur_start = null_dates[0]
        cur_end = null_dates[0]
        for nd in null_dates[1:]:
            if (nd - cur_end) <= pd.Timedelta(minutes=15):
                cur_end = nd
            else:
                saha_kesintileri.append({
                    "start": cur_start.strftime("%d.%m.%Y %H:%M"),
                    "end": (cur_end + pd.Timedelta(minutes=10)).strftime("%d.%m.%Y %H:%M"),
                    "text": f"{cur_start.strftime('%d.%m.%Y %H:%M')} - {(cur_end + pd.Timedelta(minutes=10)).strftime('%d.%m.%Y %H:%M')} tarihleri arası saha geneli enerji kesintisi olmuştur.",
                })
                cur_start = nd
                cur_end = nd
        saha_kesintileri.append({
            "start": cur_start.strftime("%d.%m.%Y %H:%M"),
            "end": (cur_end + pd.Timedelta(minutes=10)).strftime("%d.%m.%Y %H:%M"),
            "text": f"{cur_start.strftime('%d.%m.%Y %H:%M')} - {(cur_end + pd.Timedelta(minutes=10)).strftime('%d.%m.%Y %H:%M')} tarihleri arası saha geneli enerji kesintisi olmuştur.",
        })

    row_mean_wind = df_wind_raw.mean(axis=1)
    row_mean_temp = df_temp_raw.mean(axis=1)

    df_wind_imputed = df_wind_raw.apply(lambda col: col.fillna(row_mean_wind))
    df_temp_imputed = df_temp_raw.apply(lambda col: col.fillna(row_mean_temp))

    has_temp = not df_temp_imputed.isna().all().all()
    df_display = pd.DataFrame(index=df_wind_imputed.index)
    df_display.index.name = "Date"

    for col in df_wind_imputed.columns:
        df_display[f"{col}_Ruzgar (m/s)"] = df_wind_imputed[col].round(2)
        if has_temp and col in df_temp_imputed:
            df_display[f"{col}_Sicaklik (ºC)"] = df_temp_imputed[col].round(1)

    df_display["Saha_Ortalama_Ruzgar (m/s)"] = row_mean_wind.round(2)
    if has_temp:
        df_display["Saha_Ortalama_Sicaklik (ºC)"] = row_mean_temp.round(1)

    return {
        "df_wind": df_wind_imputed,
        "df_temp": df_temp_imputed,
        "df_wind_raw": df_wind_raw,
        "df_temp_raw": df_temp_raw,
        "df_display": df_display.reset_index(),
        "saha_kesintileri": saha_kesintileri,
        "all_null_dates": [d.strftime("%Y-%m-%d %H:%M:%S") for d in df_wind_raw.index[all_null_mask]],
        "imputed_count": int(df_wind_raw.isna().sum().sum()),
        "total_cells": int(df_wind_raw.size),
        "has_temperature": has_temp,
        "sheet_info": sheet_info,
        "turbines": ordered_cols,
    }
