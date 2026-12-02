"""
Balabanlı WPP — Siemens (WTG01–WTG25) & Nordex (WTG26–WTG31)
Aylık Emre Amadelik / Duruş Excel Adaptörü.

Bu modül, Balabanlı sahasına ait farklı formatlardaki aylık Siemens (`Data`) ve
Nordex (`Duruşlar` / `Data` / `DATA`) Excel çalışma kitaplarını uygulamanın
standart `event.parquet` şemasına dönüştürür:
  - `T01..T22`, `T23DD..T25DD`, `T26..T31` → `WTG01..WTG31`
  - Nordex 4 şema varyantı + `HH:MM:SS:mmm` saat ayracı + gece yarısı geçişi (+1 gün)
  - Siemens gizli/filtreli satırlar (tamamı okunur) & sağ taraf özet tablo taşma temizliği
  - Kategori 1 standartlaştırması (`Category`), Kategori 2 (`Comment`), kök alarm (`Event text`)
"""
from __future__ import annotations

import logging
import os
import re
import warnings
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# Kategori 1 yazım varyantlarını standart kategorilere eşler
KATEGORI1_NORMALIZE_MAP: Dict[str, str] = {
    "arıza": "Türbin Arıza",
    "türbin arıza": "Türbin Arıza",
    "türbin arıza kaynaklı kısa duruş": "Türbin Arıza Kaynaklı Kısa Duruş",
    "türbin operasyonel kaynaklı duruş": "Türbin Operasyonel Kaynaklı Duruş",
    "türbin çevresel şartlar kaynaklı duruş": "Türbin Çevresel Şartlar Kaynaklı Duruş",
    "türbin iyileştirme, yazılım güncellemesi": "Türbin İyileştirme / Yazılım Güncellemesi",
    "türbin majör operasyon kaynaklı duruşlar": "Türbin Majör Operasyon Kaynaklı Duruşlar",
    "türbin kanat tamiri": "Türbin Kanat Tamiri",
    "diğer türbin duruşları": "Diğer Türbin Duruşları",
    "planlı bakım (türbin)": "Planlı Bakım (Türbin)",
    "planlı bakım (şalt)": "Planlı Bakım (Şalt-OG)",
    "planlı bakım (şalt-og)": "Planlı Bakım (Şalt-OG)",
    "şalt sahası/nakil hattı kaynaklı duruşlar": "Şalt Sahası / Nakil Hattı Kaynaklı Duruşlar",
    "teiaş kaynaklı duruşlar": "TEİAŞ Kaynaklı Duruşlar",
    "teiaş kaynaklı duruşlar (yat talimatı)": "TEİAŞ Kaynaklı Duruşlar (YAT Talimatı)",
    "yat talimatı": "TEİAŞ Kaynaklı Duruşlar (YAT Talimatı)",
    "curtailment": "TEİAŞ Kaynaklı Duruşlar (YAT Talimatı)",
    "banka kaynaklı duruşlar": "Banka Kaynaklı Duruşlar",
    "bee ziyaret": "BEE Ziyaret",
    "high wind speed, extreme yaw and tower acceleration": "Türbin Çevresel Şartlar Kaynaklı Duruş",
}


def normalize_balabanli_turbine(val: object) -> Optional[str]:
    """`T01`, `T23DD`, `WTG26` gibi Balabanlı kodlarını `WTG01..WTG31` biçimine çevirir."""
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    s = str(val).strip().upper()
    if not s or s in ("NAN", "NONE", "NAT"):
        return None
    # Direct Drive soneki (T23DD, T24DD, T25DD) ve boşluk temizliği
    m = re.match(r"^(?:WTG|T)\s*0*(\d{1,2})(?:\s*DD)?$", s)
    if m:
        num = int(m.group(1))
        return f"WTG{num:02d}"
    return s


def normalize_kategori1(val: object) -> str:
    """Kategori 1 metnini temizler ve yazım tutarsızlıklarını tek standarda indirger."""
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "Diğer Türbin Duruşları"
    s = re.sub(r"\s+", " ", str(val).strip())
    if not s or s.lower() in ("nan", "none"):
        return "Diğer Türbin Duruşları"
    return KATEGORI1_NORMALIZE_MAP.get(s.lower(), s)


def _clean_text(val: object) -> str:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return ""
    s = str(val).strip()
    return "" if s.lower() in ("nan", "none", "nat", "<na>") else s


def _format_hms(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def _fix_colon_millis(series: pd.Series) -> pd.Series:
    """`04:09:53:320` -> `04:09:53.320` dönüşümü."""
    return (
        series.astype(str)
        .str.strip()
        .str.replace(r"^(\d{1,2}:\d{2}:\d{2}):(\d+)$", r"\1.\2", regex=True)
    )


def parse_siemens_excel(fpath: str) -> pd.DataFrame:
    """Balabanlı Siemens (`Data` sekmesi) Excel dosyasını standart event şemasına çevirir."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        xl = pd.ExcelFile(fpath)
        target_sheet = next((s for s in xl.sheet_names if s.strip().lower() == "data"), None)
        if not target_sheet:
            raise ValueError(f"Siemens dosyasında 'Data' sekmesi bulunamadı: {os.path.basename(fpath)}")
        df = pd.read_excel(xl, sheet_name=target_sheet)

    df.columns = [str(c).strip() for c in df.columns]
    cols_lower = {c.lower(): c for c in df.columns}

    c_name = cols_lower.get("name")
    c_start = cols_lower.get("start time")
    c_end = cols_lower.get("end time")
    if not (c_name and c_start and c_end):
        raise ValueError(f"Siemens zorunlu sütunlar eksik ({os.path.basename(fpath)}): {list(df.columns[:10])}")

    t_from = pd.to_datetime(df[c_start], errors="coerce", dayfirst=True)
    t_to = pd.to_datetime(df[c_end], errors="coerce", dayfirst=True)
    turb = df[c_name].map(normalize_balabanli_turbine)

    valid = turb.notna() & t_from.notna() & t_to.notna()
    df = df.loc[valid].copy()
    t_from = t_from.loc[valid]
    t_to = t_to.loc[valid]
    turb = turb.loc[valid]

    c_init = cols_lower.get("initial alarm")
    c_root = cols_lower.get("root alarm")
    c_k1 = cols_lower.get("kategori 1") or cols_lower.get("katagori 1")
    c_k2 = cols_lower.get("kategori 2") or cols_lower.get("katagori 2")

    dur_sec = (t_to - t_from).dt.total_seconds().clip(lower=0.0)
    dur_min = (dur_sec / 60.0).astype("float32")

    ev_text = df[c_root].map(_clean_text) if c_root else pd.Series("", index=df.index)
    init_alarm = df[c_init].map(_clean_text) if c_init else pd.Series("", index=df.index)
    # Root Alarm boşsa Initial Alarm kullan
    ev_text = ev_text.where(ev_text != "", init_alarm)

    out = pd.DataFrame({
        "Turbine": turb.values,
        "Category": (df[c_k1].map(normalize_kategori1).values if c_k1 else "Türbin Arıza"),
        "Duration": [ _format_hms(s) for s in dur_sec.values ],
        "Total": dur_min.values,
        "Event": init_alarm.values,
        "Event text": ev_text.values,
        "Lost kWh": np.float32(0.0),
        "Comment": (df[c_k2].map(_clean_text).values if c_k2 else ""),
        "Parameter1": np.nan,
        "Parameter2": np.nan,
        "ResponsibleSourceTitle": "Siemens",
        "Time from": t_from.values,
        "Time to": t_to.values,
        "Duration (Min)": dur_min.values,
    })
    return out[out["Duration (Min)"] > 0].reset_index(drop=True)


def parse_nordex_excel(fpath: str) -> pd.DataFrame:
    """Balabanlı Nordex (`Duruşlar` / `Data` / `DATA` sekmesi) Excel dosyasını standart event şemasına çevirir."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        xl = pd.ExcelFile(fpath)
        target_sheet = None
        for pref in ("duruşlar", "duruslar", "data"):
            target_sheet = next((s for s in xl.sheet_names if s.strip().lower() == pref), None)
            if target_sheet:
                break
        if not target_sheet:
            raise ValueError(f"Nordex dosyasında 'Duruşlar' veya 'Data' sekmesi bulunamadı: {os.path.basename(fpath)}")
        df = pd.read_excel(xl, sheet_name=target_sheet)

    df.columns = [str(c).strip() for c in df.columns]
    cols_lower = {c.lower(): c for c in df.columns}

    # Format A: Türkçe Duruşlar / Data ('Türbin', 'Başlangıç', 'Bitiş', ...)
    if "başlangıç" in cols_lower and "bitiş" in cols_lower:
        c_turb = cols_lower.get("türbin") or cols_lower.get("turbin")
        t_from = pd.to_datetime(df[cols_lower["başlangıç"]], errors="coerce", dayfirst=True)
        t_to = pd.to_datetime(df[cols_lower["bitiş"]], errors="coerce", dayfirst=True)
        c_code = cols_lower.get("alarm kodu")
        c_msg = cols_lower.get("alarm açıklaması") or cols_lower.get("alarm")
    # Format B: Ham Nordex DATA ('index', ['date'], 'time on', 'time off', 'name', 'message', ...)
    elif "time on" in cols_lower and "time off" in cols_lower:
        c_turb = cols_lower.get("index") or cols_lower.get("türbin")
        s_raw = df[cols_lower["time on"]]
        e_raw = df[cols_lower["time off"]]
        c_date = cols_lower.get("date")
        if c_date and df[c_date].notna().any():
            d_str = pd.to_datetime(df[c_date], errors="coerce").dt.strftime("%Y-%m-%d")
            t_from = pd.to_datetime(d_str + " " + _fix_colon_millis(s_raw), errors="coerce")
            t_to = pd.to_datetime(d_str + " " + _fix_colon_millis(e_raw), errors="coerce")
            # Gece yarısı geçişi: bitiş saati başlangıçtan küçükse +1 gün
            midnight_mask = t_from.notna() & t_to.notna() & (t_to < t_from)
            t_to = t_to.where(~midnight_mask, t_to + pd.Timedelta(days=1))
        else:
            t_from = pd.to_datetime(s_raw, errors="coerce")
            t_to = pd.to_datetime(e_raw, errors="coerce")
        c_code = cols_lower.get("name")
        c_msg = cols_lower.get("message")
    else:
        raise ValueError(f"Tanınmayan Nordex şeması ({os.path.basename(fpath)}): {list(df.columns)}")

    if not c_turb:
        raise ValueError(f"Nordex türbin sütunu bulunamadı ({os.path.basename(fpath)})")

    turb = df[c_turb].map(normalize_balabanli_turbine)
    valid = turb.notna() & t_from.notna() & t_to.notna()
    df = df.loc[valid].copy()
    t_from = t_from.loc[valid]
    t_to = t_to.loc[valid]
    turb = turb.loc[valid]

    c_k1 = cols_lower.get("kategori 1") or cols_lower.get("katagori 1")
    c_k2 = cols_lower.get("kategori 2") or cols_lower.get("katagori 2")

    dur_sec = (t_to - t_from).dt.total_seconds().clip(lower=0.0)
    dur_min = (dur_sec / 60.0).astype("float32")

    ev_code = df[c_code].map(_clean_text) if c_code else pd.Series("", index=df.index)
    ev_msg = df[c_msg].map(_clean_text) if c_msg else pd.Series("", index=df.index)
    ev_msg = ev_msg.where(ev_msg != "", ev_code)

    out = pd.DataFrame({
        "Turbine": turb.values,
        "Category": (df[c_k1].map(normalize_kategori1).values if c_k1 else "Türbin Arıza"),
        "Duration": [ _format_hms(s) for s in dur_sec.values ],
        "Total": dur_min.values,
        "Event": ev_code.values,
        "Event text": ev_msg.values,
        "Lost kWh": np.float32(0.0),
        "Comment": (df[c_k2].map(_clean_text).values if c_k2 else ""),
        "Parameter1": np.nan,
        "Parameter2": np.nan,
        "ResponsibleSourceTitle": "Nordex",
        "Time from": t_from.values,
        "Time to": t_to.values,
        "Duration (Min)": dur_min.values,
    })
    return out[out["Duration (Min)"] > 0].reset_index(drop=True)


def load_balabanli_excel_folder(folder_path: str) -> Tuple[pd.DataFrame, List[Dict[str, object]]]:
    """Klasördeki tüm Balabanlı Siemens + Nordex Excel dosyalarını birleştirir.

    Not: Eksik (1-20 Nisan) `Balabanlı & Balabanlı EXT_Nisan2026.xlsx` dosyası,
    klasörde tam Nisan (`nisan Balabanlı & Balabanlı EXT_Nisan2026_analiz.xlsx`)
    mevcutsa otomatik olarak atlanır.
    """
    all_xlsx = sorted(
        f for f in os.listdir(folder_path)
        if f.lower().endswith(".xlsx") and not f.startswith("~$")
    )
    has_full_nisan = any("nisan2026_analiz" in f.lower() for f in all_xlsx)

    frames: List[pd.DataFrame] = []
    report: List[Dict[str, object]] = []

    for fn in all_xlsx:
        if has_full_nisan and fn.lower() == "balabanlı & balabanlı ext_nisan2026.xlsx":
            report.append({"file": fn, "kind": "SKIPPED", "rows": 0, "reason": "Tam Nisan analiz dosyası kullanıldı"})
            continue

        fp = os.path.join(folder_path, fn)
        is_nordex = ("ext ii" in fn.lower()) or ("ext. ii" in fn.lower()) or ("nordex" in fn.lower())
        kind = "Nordex" if is_nordex else "Siemens"
        df_part = parse_nordex_excel(fp) if is_nordex else parse_siemens_excel(fp)
        frames.append(df_part)
        report.append({
            "file": fn,
            "kind": kind,
            "rows": len(df_part),
            "min_t": str(df_part["Time from"].min())[:16] if not df_part.empty else "-",
            "max_t": str(df_part["Time to"].max())[:16] if not df_part.empty else "-",
            "hours": round(float(df_part["Duration (Min)"].sum()) / 60.0, 1) if not df_part.empty else 0.0,
        })

    if not frames:
        return pd.DataFrame(), report

    combined = pd.concat(frames, ignore_index=True)
    combined = (
        combined
        .drop_duplicates(subset=["Turbine", "Time from", "Time to", "Event text"], keep="first")
        .sort_values(["Turbine", "Time from"])
        .reset_index(drop=True)
    )
    return combined, report
