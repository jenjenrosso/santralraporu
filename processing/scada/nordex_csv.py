"""Nordex 10 dakikalik turbin bazli CSV SCADA okuyucusu (Pelit RES referansli)."""

import io
import re
from typing import Any, List, Tuple

import pandas as pd


def _read_raw_bytes(file_obj: Any) -> bytes:
    if isinstance(file_obj, (bytes, bytearray)):
        return bytes(file_obj)
    if hasattr(file_obj, "getvalue"):
        return file_obj.getvalue()
    pos = file_obj.tell() if hasattr(file_obj, "tell") else None
    data = file_obj.read()
    if pos is not None and hasattr(file_obj, "seek"):
        file_obj.seek(pos)
    return data


def _decode_csv_text(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "cp1254", "latin-1"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def is_nordex_scada_csv(file_obj: Any) -> bool:
    """Dosyanin Nordex 10 dklık (; ayracli) CSV SCADA formatinda olup olmadigini kontrol eder."""
    name = str(getattr(file_obj, "name", "") or "").lower()
    if name.endswith(".xlsx") or name.endswith(".xls"):
        return False
    try:
        raw = _read_raw_bytes(file_obj)
        head = _decode_csv_text(raw[:1024]).lower()
        return (
            "10 minutes time series" in head
            or ("activepower" in head and ";" in head)
            or ("wea" in head and "wind speed" in head and ";" in head)
        )
    except Exception:
        return name.endswith(".csv")


def _extract_turbine_from_cols_or_name(cols: List[str], filename: str = "") -> str:
    for c in cols:
        m = re.match(r"^(\d{1,2})\s*(?:WEA|/)\s*\d+", str(c).strip(), re.IGNORECASE)
        if m:
            return f"WTG{int(m.group(1)):02d}"
    if filename:
        stem = re.sub(r"\.[^.]+$", "", filename.replace("\\", "/").split("/")[-1]).strip()
        m_f = re.match(r"^(?:WTG|T)(\d+)$", stem, re.IGNORECASE)
        if m_f:
            return f"WTG{int(m_f.group(1)):02d}"
    return ""


def parse_nordex_scada_csv(file_obj: Any) -> Tuple[pd.DataFrame, List[str]]:
    """
    Nordex 10 dakikalik CSV dosyasini okuyup kanonik uzun SCADA DataFrame'ine cevirir:
    ['PCTimeStamp', 'Turbine', 'Active Power', 'Wind Speed', 'Ambient Temp', ...]
    """
    filename = str(getattr(file_obj, "name", "") or "")
    raw = _read_raw_bytes(file_obj)
    text = _decode_csv_text(raw)
    lines = text.splitlines()
    if not lines:
        return pd.DataFrame(), [f"{filename or 'CSV'}: Dosya boş."]

    first_low = lines[0].lower()
    skiprows = 0 if ("date;" in first_low or "pctimestamp;" in first_low) else 1

    df = pd.read_csv(io.StringIO(text), sep=";", skiprows=skiprows, dtype=str)
    df = df.dropna(how="all").copy()
    if df.empty:
        return pd.DataFrame(), [f"{filename or 'CSV'}: Veri satırı bulunamadı."]

    turb_code = _extract_turbine_from_cols_or_name(list(df.columns), filename)
    if not turb_code:
        raise ValueError(f"Nordex CSV dosyasında türbin kodu tespit edilemedi: {filename}")

    rename_map = {}
    for col in df.columns:
        cl = str(col).strip().lower()
        if cl in ("date", "pctimestamp", "timestamp", "tarih", "zaman"):
            rename_map[col] = "PCTimeStamp"
        elif "activepower" in cl or "active power" in cl:
            if "limit" not in cl and "possible" not in cl and "reactive" not in cl:
                rename_map[col] = "Active Power"
        elif "wind speed" in cl or "windspeed" in cl:
            if "dir" not in cl:
                rename_map[col] = "Wind Speed"
        elif "air temp" in cl or "ambient temp" in cl or "outside" in cl:
            if not any(ex in cl for ex in ("phase", "bearing", "gear", "gen")):
                rename_map[col] = "Ambient Temp"
        elif "power limit" in cl or "power_limit" in cl:
            rename_map[col] = "Active Power Limit"

    df = df.rename(columns=rename_map)
    if "PCTimeStamp" not in df.columns:
        raise ValueError(f"Nordex CSV dosyasında 'Date' sütunu bulunamadı: {filename}")

    df["PCTimeStamp"] = pd.to_datetime(df["PCTimeStamp"].astype(str).str.strip(), dayfirst=True, errors="coerce")
    df = df.dropna(subset=["PCTimeStamp"]).copy()
    df["Turbine"] = turb_code

    keep_cols = ["PCTimeStamp", "Turbine"]
    for c in ("Active Power", "Wind Speed", "Ambient Temp", "Active Power Limit"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c].astype(str).str.strip().str.replace(",", ".", regex=False), errors="coerce")
            keep_cols.append(c)

    out = df[keep_cols].drop_duplicates(subset=["PCTimeStamp", "Turbine"], keep="last").reset_index(drop=True)
    return out, []
