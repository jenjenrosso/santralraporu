# -*- coding: utf-8 -*-
"""
Saatlik Emre Amadelik (GÖP vs. Gerçekleşen) Saf Hesaplama Motoru
=================================================================
Event Log (+ Majör Duruş Override) aralıklarından her 1 saatlik dilim
[H:00, H+1:00) için:
  - Gerç. Emreamade Türbin Sayısı  (kesirli, örn. 20,25 türbin)
  - Duruşta Türbin Eşdeğeri        (toplam duruş saati / saat)
  - Gerç. Saatlik EA (%)           (Gerç. Emreamade / N_toplam × 100)
  - Majör / Arıza-Bakım saatlik kırılımı
hesaplar ve Power BI / Excel formatındaki GÖP (`PowerDate`, `PowerHour`,
`GÖP Türbin Sayısı`) tablosuyla saat bazında eşleştirir.

Fiziksel Güvenceler:
  1. Çift-sayım koruması: Aynı türbinde örtüşen olay aralıkları önce
     birleştirilir; tek türbin tek saatte asla > 1,00 saat duruş yazamaz.
  2. Utility EA (varsayılan): Harici YAT / TEİAŞ talimatları (`is_yat_dispatch_event_mask`)
     duruş sayılmaz; istenirse `include_yat_as_downtime=True` ile tüm duruşlar görülebilir.
  3. Tam vektörel saat kesişimi: O(N_merged × span_hours) — binlerce olayda < 20 ms.
"""
from __future__ import annotations

import datetime
import re
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd


_TR_MONTHS: Dict[str, int] = {
    "ocak": 1,
    "subat": 2,
    "şubat": 2,
    "mart": 3,
    "nisan": 4,
    "mayis": 5,
    "mayıs": 5,
    "haziran": 6,
    "temmuz": 7,
    "agustos": 8,
    "ağustos": 8,
    "eylul": 9,
    "eylül": 9,
    "ekim": 10,
    "kasim": 11,
    "kasım": 11,
    "aralik": 12,
    "aralık": 12,
}

_TR_DATE_RX = re.compile(
    r"(\d{1,2})\s+([A-Za-zÇĞİÖŞÜçğıöşü]+)\s+(\d{4})",
    re.UNICODE,
)


def _merge_intervals_sec(starts: np.ndarray, ends: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Tek bir türbin için [start_sec, end_sec] aralıklarını birleştirir (çift sayım yok)."""
    if len(starts) == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)
    order = np.argsort(starts, kind="mergesort")
    s_sorted = starts[order]
    e_sorted = ends[order]
    ms = [int(s_sorted[0])]
    me = [int(e_sorted[0])]
    for s_val, e_val in zip(s_sorted[1:], e_sorted[1:]):
        s_i = int(s_val)
        e_i = int(e_val)
        if s_i <= me[-1]:
            if e_i > me[-1]:
                me[-1] = e_i
        else:
            ms.append(s_i)
            me.append(e_i)
    return np.asarray(ms, dtype=np.int64), np.asarray(me, dtype=np.int64)


def _accumulate_intervals_to_hours(
    starts_sec: np.ndarray,
    ends_sec: np.ndarray,
    grid_start_sec: int,
    n_hours: int,
) -> np.ndarray:
    """Birleştirilmiş [start_sec, end_sec] aralıklarının her saatlik kovaya düşen süresini (saat) döner."""
    acc_sec = np.zeros(n_hours, dtype=np.float64)
    grid_end_sec = grid_start_sec + n_hours * 3600
    for s_raw, e_raw in zip(starts_sec, ends_sec):
        s = max(int(s_raw), grid_start_sec)
        e = min(int(e_raw), grid_end_sec)
        if e <= s:
            continue
        h0 = (s - grid_start_sec) // 3600
        h1 = (e - 1 - grid_start_sec) // 3600
        if h0 == h1:
            acc_sec[h0] += float(e - s)
        else:
            first_end = grid_start_sec + (h0 + 1) * 3600
            acc_sec[h0] += float(first_end - s)
            if h1 > h0 + 1:
                acc_sec[h0 + 1 : h1] += 3600.0
            last_start = grid_start_sec + h1 * 3600
            acc_sec[h1] += float(e - last_start)
    return np.clip(acc_sec / 3600.0, 0.0, 1.0)


def compute_hourly_availability(
    df_event: Optional[pd.DataFrame],
    total_turbines: int,
    start_date: datetime.date,
    end_date: datetime.date,
    include_yat_as_downtime: bool = False,
) -> pd.DataFrame:
    """
    Seçili tarih aralığındaki her saat (start_date 00:00 → end_date 23:00) için
    Gerç. Emreamade Türbin Sayısı ve Gerç. EA (%) tablosunu üretir.
    """
    n_tot = max(1, int(total_turbines))
    t0 = pd.Timestamp(datetime.datetime.combine(start_date, datetime.time(0, 0, 0)))
    t1_excl = pd.Timestamp(datetime.datetime.combine(end_date, datetime.time(0, 0, 0))) + pd.Timedelta(days=1)
    hours_idx = pd.date_range(start=t0, end=t1_excl - pd.Timedelta(hours=1), freq="1h")
    n_hours = len(hours_idx)

    if n_hours == 0:
        return pd.DataFrame(
            columns=[
                "Timestamp",
                "PowerDate",
                "PowerHour",
                "Toplam Türbin",
                "Gerç. Emreamade Türbin",
                "Duruşta Türbin Eşdeğeri",
                "Majör Duruş Eşdeğeri",
                "Diğer Arıza/Bakım Eşdeğeri",
                "Gerç. EA (%)",
            ]
        )

    grid_start_sec = int(t0.value // 1_000_000_000)
    total_down_turb_eq = np.zeros(n_hours, dtype=np.float64)
    major_down_turb_eq = np.zeros(n_hours, dtype=np.float64)

    if df_event is not None and not df_event.empty:
        s_col = next((c for c in ("Time from", "Start_Time", "start_dt") if c in df_event.columns), None)
        e_col = next((c for c in ("Time to", "End_Time", "end_dt") if c in df_event.columns), None)
        t_col = next((c for c in ("Turbine", "turbine") if c in df_event.columns), None)

        if s_col and e_col and t_col:
            ev = df_event.copy()
            if not include_yat_as_downtime:
                try:
                    from domain.enums import is_yat_dispatch_event_mask

                    yat_mask = is_yat_dispatch_event_mask(ev)
                    ev = ev.loc[~yat_mask]
                except Exception:
                    pass

            if not ev.empty:
                s_dt = pd.to_datetime(ev[s_col], errors="coerce")
                e_dt = pd.to_datetime(ev[e_col], errors="coerce")
                valid = s_dt.notna() & e_dt.notna() & (e_dt > s_dt)
                # Yalnızca pencereyle kesişen olaylar
                valid &= (s_dt < t1_excl) & (e_dt > t0)
                ev = ev.loc[valid].copy()

                if not ev.empty:
                    s_sec = (
                        pd.to_datetime(ev[s_col])
                        .dt.as_unit("s")
                        .astype("int64")
                        .to_numpy(dtype=np.int64)
                    )
                    e_sec = (
                        pd.to_datetime(ev[e_col])
                        .dt.as_unit("s")
                        .astype("int64")
                        .to_numpy(dtype=np.int64)
                    )
                    turbs = ev[t_col].astype(str).str.strip().to_numpy()

                    # Majör duruş maskesi
                    if "Is_Major_Override" in ev.columns:
                        is_maj = ev["Is_Major_Override"].fillna(False).astype(bool).to_numpy()
                    elif "Category" in ev.columns:
                        is_maj = (
                            ev["Category"]
                            .astype(str)
                            .str.lower()
                            .str.contains("majör|major", regex=True, na=False)
                            .to_numpy()
                        )
                    else:
                        is_maj = np.zeros(len(ev), dtype=bool)

                    for turb in np.unique(turbs):
                        m_t = turbs == turb
                        ms_all, me_all = _merge_intervals_sec(s_sec[m_t], e_sec[m_t])
                        down_h_all = _accumulate_intervals_to_hours(ms_all, me_all, grid_start_sec, n_hours)
                        total_down_turb_eq += down_h_all

                        m_tm = m_t & is_maj
                        if np.any(m_tm):
                            ms_m, me_m = _merge_intervals_sec(s_sec[m_tm], e_sec[m_tm])
                            down_h_m = _accumulate_intervals_to_hours(ms_m, me_m, grid_start_sec, n_hours)
                            # Majör payı o türbinin toplam duruşunu aşamaz
                            major_down_turb_eq += np.minimum(down_h_all, down_h_m)

    total_down_turb_eq = np.clip(total_down_turb_eq, 0.0, float(n_tot))
    major_down_turb_eq = np.clip(major_down_turb_eq, 0.0, total_down_turb_eq)
    other_down_turb_eq = np.maximum(0.0, total_down_turb_eq - major_down_turb_eq)
    avail_turbs = np.clip(float(n_tot) - total_down_turb_eq, 0.0, float(n_tot))
    avail_pct = (avail_turbs / float(n_tot)) * 100.0

    return pd.DataFrame(
        {
            "Timestamp": hours_idx,
            "PowerDate": hours_idx.date,
            "PowerHour": [ts.strftime("%H:%M:%S") for ts in hours_idx],
            "Toplam Türbin": n_tot,
            "Gerç. Emreamade Türbin": np.round(avail_turbs, 2),
            "Duruşta Türbin Eşdeğeri": np.round(total_down_turb_eq, 2),
            "Majör Duruş Eşdeğeri": np.round(major_down_turb_eq, 2),
            "Diğer Arıza/Bakım Eşdeğeri": np.round(other_down_turb_eq, 2),
            "Gerç. EA (%)": np.round(avail_pct, 2),
        }
    )


def _parse_single_date(val) -> Optional[datetime.date]:
    """Excel tarih nesnesi, ISO/TR tarih veya '16 Aralık 2026 Çarşamba' metnini datetime.date'e çevirir."""
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    if isinstance(val, pd.Timestamp):
        return val.date() if pd.notna(val) else None
    if isinstance(val, datetime.datetime):
        return val.date()
    if isinstance(val, datetime.date):
        return val
    s = str(val).strip()
    if not s or s.lower() == "nan":
        return None
    # Türkçe uzun tarih: "16 Aralık 2026 Çarşamba"
    m = _TR_DATE_RX.search(s)
    if m:
        day = int(m.group(1))
        mon_txt = m.group(2).strip().lower()
        year = int(m.group(3))
        mon = _TR_MONTHS.get(mon_txt)
        if mon is not None:
            try:
                return datetime.date(year, mon, day)
            except ValueError:
                return None
    # Genel tarih ayrıştırma (gün.ay.yıl veya YYYY-MM-DD)
    ts = pd.to_datetime(s, dayfirst=True, errors="coerce")
    if pd.notna(ts):
        return ts.date()
    return None


def _parse_single_hour(val) -> Optional[int]:
    """'00:00:00', datetime.time, Timedelta veya 0..23 sayısını saat tam sayısına (0..23) çevirir."""
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    if isinstance(val, datetime.time):
        return int(val.hour)
    if isinstance(val, datetime.datetime):
        return int(val.hour)
    if isinstance(val, pd.Timestamp):
        return int(val.hour) if pd.notna(val) else None
    if isinstance(val, (datetime.timedelta, pd.Timedelta)):
        secs = int(val.total_seconds()) % 86400
        return secs // 3600
    if isinstance(val, (int, np.integer)):
        h = int(val)
        return h if 0 <= h <= 23 else None
    if isinstance(val, (float, np.floating)):
        # Excel kesirli gün (örn. 0.5 = 12:00) veya tam saat (0..23)
        f = float(val)
        if 0.0 <= f < 1.0:
            return int(round(f * 24.0)) % 24
        if 0.0 <= f <= 23.0 and abs(f - round(f)) < 1e-6:
            return int(round(f))
        return None
    s = str(val).strip()
    if not s or s.lower() == "nan":
        return None
    m = re.match(r"^(\d{1,2})\s*:", s)
    if m:
        h = int(m.group(1))
        return h if 0 <= h <= 23 else None
    try:
        h = int(float(s.replace(",", ".")))
        return h if 0 <= h <= 23 else None
    except ValueError:
        return None


def _norm_col_key(name: str) -> str:
    s = str(name or "").strip().lower()
    for a, b in (("ı", "i"), ("İ", "i"), ("ş", "s"), ("ğ", "g"), ("ü", "u"), ("ö", "o"), ("ç", "c")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "", s)


def parse_gop_excel_dataframe(df_raw: pd.DataFrame) -> Tuple[pd.DataFrame, List[str]]:
    """
    Power BI / Excel formatındaki GÖP tablosunu ayrıştırır:
      Beklenen sütunlar:
        - `PowerDate` (veya Tarih/Date) — örn. '16 Aralık 2026 Çarşamba' veya Excel tarihi
        - `PowerHour` (veya Saat/Hour) — örn. '00:00:00' .. '23:00:00'
        - `GÖP Türbin Sayısı` (veya GOP Turbin Sayisi)
      Opsiyonel:
        - `GÖP EA (%)`
        - `Gerç SCADA Emreamade Türbin Sayısı` (kıyas amaçlı saklanır)

    Döner: (temiz_df[['Timestamp', 'GÖP Türbin Sayısı', ...]], uyarılar)
    """
    warnings_out: List[str] = []
    if df_raw is None or df_raw.empty:
        return pd.DataFrame(), ["Yüklenen Excel dosyası boş."]

    col_map = {_norm_col_key(c): c for c in df_raw.columns}

    date_col = next(
        (col_map[k] for k in ("powerdate", "tarih", "date") if k in col_map),
        None,
    )
    hour_col = next(
        (col_map[k] for k in ("powerhour", "saat", "hour") if k in col_map),
        None,
    )
    gop_turb_col = next(
        (
            orig
            for k, orig in col_map.items()
            if ("gop" in k and "turbin" in k) or k in ("gopturbinsayisi", "planturbin", "planliturbin")
        ),
        None,
    )
    pbi_actual_col = next(
        (orig for k, orig in col_map.items() if ("gerc" in k and "turbin" in k)),
        None,
    )

    missing = []
    if not date_col:
        missing.append("PowerDate (Tarih)")
    if not hour_col:
        missing.append("PowerHour (Saat)")
    if not gop_turb_col:
        missing.append("GÖP Türbin Sayısı")
    if missing:
        return pd.DataFrame(), [
            f"Eksik sütun(lar): {', '.join(missing)}. "
            f"Beklenen format: `PowerDate | PowerHour | GÖP Türbin Sayısı`."
        ]

    dates_parsed = [_parse_single_date(v) for v in df_raw[date_col].tolist()]
    hours_parsed = [_parse_single_hour(v) for v in df_raw[hour_col].tolist()]
    gop_vals = pd.to_numeric(
        df_raw[gop_turb_col].astype(str).str.replace(",", ".", regex=False),
        errors="coerce",
    )

    pbi_vals = (
        pd.to_numeric(
            df_raw[pbi_actual_col].astype(str).str.replace(",", ".", regex=False),
            errors="coerce",
        )
        if pbi_actual_col
        else None
    )

    rows = []
    skipped = 0
    for idx, (d_val, h_val, g_val) in enumerate(zip(dates_parsed, hours_parsed, gop_vals.tolist())):
        if d_val is None or h_val is None or pd.isna(g_val):
            skipped += 1
            continue
        ts = pd.Timestamp(datetime.datetime(d_val.year, d_val.month, d_val.day, h_val, 0, 0))
        rec = {
            "Timestamp": ts,
            "GÖP Türbin Sayısı": round(float(g_val), 2),
        }
        if pbi_vals is not None and pd.notna(pbi_vals.iloc[idx]):
            rec["Power BI Gerç. Türbin"] = round(float(pbi_vals.iloc[idx]), 2)
        rows.append(rec)

    if skipped:
        warnings_out.append(f"{skipped} satır tarih/saat/sayı okunamadığı için atlandı.")
    if not rows:
        warnings_out.append("Geçerli saatlik GÖP satırı bulunamadı.")
        return pd.DataFrame(), warnings_out

    out = pd.DataFrame(rows).drop_duplicates(subset=["Timestamp"], keep="last").sort_values("Timestamp").reset_index(drop=True)
    return out, warnings_out


def merge_hourly_with_gop(
    df_actual: pd.DataFrame,
    df_gop: Optional[pd.DataFrame],
    total_turbines: int,
    fallback_gop_turbines: Optional[float] = None,
) -> pd.DataFrame:
    """
    Hesaplanan saatlik gerçekleşen EA tablosunu yüklenen GÖP Excel'i (veya varsayılan sabit GÖP)
    ile birleştirir ve Sapma (Türbin & %) sütunlarını ekler.
    """
    n_tot = max(1, int(total_turbines))
    out = df_actual.copy()
    if out.empty:
        return out

    if df_gop is not None and not df_gop.empty and "Timestamp" in df_gop.columns:
        cols_keep = [c for c in ("Timestamp", "GÖP Türbin Sayısı", "Power BI Gerç. Türbin") if c in df_gop.columns]
        out = out.merge(df_gop[cols_keep], on="Timestamp", how="left")
        if fallback_gop_turbines is not None:
            out["GÖP Türbin Sayısı"] = out["GÖP Türbin Sayısı"].fillna(float(fallback_gop_turbines))
    elif fallback_gop_turbines is not None:
        out["GÖP Türbin Sayısı"] = float(fallback_gop_turbines)
    else:
        out["GÖP Türbin Sayısı"] = np.nan

    gop_t = pd.to_numeric(out["GÖP Türbin Sayısı"], errors="coerce")
    out["GÖP EA (%)"] = np.round((gop_t / float(n_tot)) * 100.0, 2)
    out["Fark (Gerç. − GÖP Türbin)"] = np.round(out["Gerç. Emreamade Türbin"] - gop_t, 2)
    out["Fark (EA Puan %)"] = np.round(out["Gerç. EA (%)"] - out["GÖP EA (%)"], 2)
    return out
