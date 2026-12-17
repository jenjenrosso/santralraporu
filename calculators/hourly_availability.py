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
    gop_forecast_col = next(
        (
            orig
            for k, orig in col_map.items()
            if ("tahmin" in k or "forecast" in k or "goptahmin" in k)
            and "turbin" not in k
            and "wind" not in k
            and "ruzgar" not in k
        ),
        None,
    )
    gop_wind_col = next(
        (
            orig
            for k, orig in col_map.items()
            if (
                "windspeed" in k
                or "ruzgarhizi" in k
                or ("wind" in k and "mwh" not in k and "turbin" not in k)
                or ("ruzgar" in k and "mwh" not in k and "turbin" not in k)
            )
        ),
        None,
    )

    if not date_col:
        # Power BI dışa aktarımlarında A1 hücresi boş (Unnamed: 0) olabilir; değerlerden tarih desenini tanı
        matched_cols = {
            c for c in (hour_col, gop_turb_col, pbi_actual_col, gop_forecast_col, gop_wind_col) if c
        }
        cand_cols = [
            orig
            for k, orig in col_map.items()
            if orig not in matched_cols and (k == "" or k.startswith("unnamed"))
        ]
        if not cand_cols and len(df_raw.columns) > 0 and df_raw.columns[0] not in matched_cols:
            cand_cols = [df_raw.columns[0]]
        for cand in cand_cols:
            sample = [
                v
                for v in df_raw[cand].tolist()[:30]
                if v is not None and str(v).strip() not in ("", "nan", "None")
            ]
            if sample:
                ok_cnt = sum(1 for v in sample if _parse_single_date(v) is not None)
                if (ok_cnt / len(sample)) >= 0.6:
                    date_col = cand
                    break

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
    gop_fc_vals = (
        pd.to_numeric(
            df_raw[gop_forecast_col].astype(str).str.replace(",", ".", regex=False),
            errors="coerce",
        )
        if gop_forecast_col
        else None
    )
    gop_wind_vals = (
        pd.to_numeric(
            df_raw[gop_wind_col].astype(str).str.replace(",", ".", regex=False),
            errors="coerce",
        )
        if gop_wind_col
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
        if gop_fc_vals is not None and pd.notna(gop_fc_vals.iloc[idx]):
            rec["GÖP Tahmin (MWh)"] = round(float(gop_fc_vals.iloc[idx]), 4)
        if gop_wind_vals is not None and pd.notna(gop_wind_vals.iloc[idx]):
            w_v = float(gop_wind_vals.iloc[idx])
            if 0.0 <= w_v <= 60.0:
                rec["GÖP Rüzgâr (m/s)"] = round(w_v, 3)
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
        cols_keep = [
            c
            for c in (
                "Timestamp",
                "GÖP Türbin Sayısı",
                "GÖP Tahmin (MWh)",
                "GÖP Rüzgâr (m/s)",
                "Power BI Gerç. Türbin",
            )
            if c in df_gop.columns
        ]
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


def _yat_hour_flags(
    timestamps: pd.Series,
    curt_intervals: Optional[Iterable[Tuple[object, object]]],
) -> np.ndarray:
    """Her saatlik [ts, ts + 1h) penceresinin resmi YAT/kısıntı aralığıyla kesişip kesişmediğini döner."""
    n = len(timestamps)
    flags = np.zeros(n, dtype=bool)
    if n == 0 or not curt_intervals:
        return flags

    h_s = pd.to_datetime(timestamps).to_numpy(dtype="datetime64[ns]").astype("int64")
    h_e = h_s + 3_600_000_000_000
    s_list = []
    e_list = []
    for iv_s, iv_e in curt_intervals:
        try:
            ts_s = pd.Timestamp(iv_s)
            ts_e = pd.Timestamp(iv_e)
            if ts_s.tzinfo is not None:
                ts_s = ts_s.tz_localize(None)
            if ts_e.tzinfo is not None:
                ts_e = ts_e.tz_localize(None)
            s_i = int(ts_s.value)
            e_i = int(ts_e.value)
            if e_i > s_i:
                s_list.append(s_i)
                e_list.append(e_i)
        except Exception:
            continue
    if not s_list:
        return flags

    arr_s = np.asarray(s_list, dtype=np.int64)
    arr_e = np.asarray(e_list, dtype=np.int64)
    for i in range(n):
        if bool(((arr_s < h_e[i]) & (arr_e > h_s[i])).any()):
            flags[i] = True
    return flags


def decompose_gop_forecast_error(
    df_hourly: pd.DataFrame,
    df_epias: Optional[pd.DataFrame] = None,
    curt_intervals: Optional[Iterable[Tuple[object, object]]] = None,
    rated_plant_mw: Optional[float] = None,
    df_scada_wind: Optional[pd.DataFrame] = None,
    pure_wind_hours_only: bool = False,
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, object]]:
    """
    Saatlik GÖP Tahmini (`GÖP Tahmin (MWh)`), Gerçekleşen EPİAŞ/OSOS Üretimi,
    Resmi YAT Aralıkları, opsiyonel `GÖP Rüzgâr (m/s)` + SCADA Hub Rüzgârı ve
    Hesaplanan Saatlik EA verilerini birleştirerek tahmin hatasını:
      1) Availability (EA) kaynaklı sapma (hibrit santralde GES bileşeni korunarak),
      2) Resmi YAT/Kısıntı saatlerindeki sapma,
      3) YAT dışı Saf Model / Meteoroloji (rüzgâr hızı hatası vs. güç dönüşümü)
    olarak saatlik + aylık/günlük ayrıştırır.

    Döner: (saatlik_detay_df, aylik_ozet_df, genel_ozet_dict)
    """
    if df_hourly is None or df_hourly.empty:
        return pd.DataFrame(), pd.DataFrame(), {"valid_hours": 0}

    df = df_hourly.copy()
    if "GÖP Tahmin (MWh)" not in df.columns:
        return df, pd.DataFrame(), {"valid_hours": 0}

    df["Timestamp"] = pd.to_datetime(df["Timestamp"], errors="coerce")
    if isinstance(df["Timestamp"].dtype, pd.DatetimeTZDtype):
        df["Timestamp"] = df["Timestamp"].dt.tz_localize(None)

    if df_epias is not None and not df_epias.empty and "Timestamp" in df_epias.columns:
        gen_col = next(
            (c for c in ("Gerç. Üretim (MWh)", "Generation_MWh", "Wind_MWh") if c in df_epias.columns),
            None,
        )
        sol_col = next((c for c in ("Gerç. Güneş (MWh)", "Solar_MWh") if c in df_epias.columns), None)
        wnd_col = next((c for c in ("Gerç. Rüzgâr (MWh)", "Wind_MWh") if c in df_epias.columns), None)
        if gen_col:
            use_cols = ["Timestamp", gen_col]
            if sol_col and sol_col not in use_cols:
                use_cols.append(sol_col)
            if wnd_col and wnd_col not in use_cols:
                use_cols.append(wnd_col)
            ep = df_epias[use_cols].copy()
            ep["Timestamp"] = pd.to_datetime(ep["Timestamp"], errors="coerce")
            if isinstance(ep["Timestamp"].dtype, pd.DatetimeTZDtype):
                ep["Timestamp"] = ep["Timestamp"].dt.tz_localize(None)
            rename_map = {gen_col: "Gerç. Üretim (MWh)"}
            if sol_col and sol_col != gen_col:
                rename_map[sol_col] = "Gerç. Güneş (MWh)"
            if wnd_col and wnd_col != gen_col:
                rename_map[wnd_col] = "Gerç. Rüzgâr (MWh)"
            ep = ep.rename(columns=rename_map)
            agg_cols = [c for c in ("Gerç. Üretim (MWh)", "Gerç. Rüzgâr (MWh)", "Gerç. Güneş (MWh)") if c in ep.columns]
            ep = ep.groupby("Timestamp", as_index=False)[agg_cols].sum()
            df = df.merge(ep, on="Timestamp", how="left")

    if "Gerç. Üretim (MWh)" not in df.columns:
        df["Gerç. Üretim (MWh)"] = np.nan
    if "Gerç. Güneş (MWh)" not in df.columns:
        df["Gerç. Güneş (MWh)"] = 0.0

    # Opsiyonel SCADA saatlik hub-height rüzgâr birleştirmesi
    if df_scada_wind is not None and not df_scada_wind.empty and "Timestamp" in df_scada_wind.columns:
        sc_w_col = next(
            (c for c in ("SCADA Ort. Rüzgâr (m/s)", "WindSpeed_ms") if c in df_scada_wind.columns),
            None,
        )
        if sc_w_col:
            sw = df_scada_wind[["Timestamp", sc_w_col]].copy()
            sw["Timestamp"] = pd.to_datetime(sw["Timestamp"], errors="coerce")
            if isinstance(sw["Timestamp"].dtype, pd.DatetimeTZDtype):
                sw["Timestamp"] = sw["Timestamp"].dt.tz_localize(None)
            sw = sw.rename(columns={sc_w_col: "SCADA Ort. Rüzgâr (m/s)"})
            sw = sw.groupby("Timestamp", as_index=False)["SCADA Ort. Rüzgâr (m/s)"].mean()
            df = df.merge(sw, on="Timestamp", how="left")

    df["YAT Saati"] = _yat_hour_flags(df["Timestamp"], curt_intervals)
    solar_mwh = pd.to_numeric(df["Gerç. Güneş (MWh)"], errors="coerce").fillna(0.0).clip(lower=0.0)
    df["GES Aktif Saat"] = solar_mwh > 0.1
    is_hybrid_plant = bool(df["GES Aktif Saat"].any())

    gop_t = pd.to_numeric(df["GÖP Türbin Sayısı"], errors="coerce")
    act_t = pd.to_numeric(df["Gerç. Emreamade Türbin"], errors="coerce")
    gop_fc = pd.to_numeric(df["GÖP Tahmin (MWh)"], errors="coerce")
    act_gen = pd.to_numeric(df["Gerç. Üretim (MWh)"], errors="coerce")

    valid_ea = gop_t.notna() & (gop_t > 0) & act_t.notna() & gop_fc.notna()
    ea_ratio = np.where(valid_ea, act_t / gop_t, np.nan)
    # Hibrit santrallerde (GES > 0.1 MWh) rüzgâr türbini EA ölçeklemesi yalnızca rüzgâr bileşenine uygulanır; GES korunur.
    solar_base = np.where(df["GES Aktif Saat"], np.minimum(gop_fc, solar_mwh), 0.0)
    wind_part = np.maximum(0.0, gop_fc - solar_base)
    ea_adj_fc = np.where(valid_ea, solar_base + wind_part * ea_ratio, np.nan)
    df["EA-Düzeltilmiş Tahmin (MWh)"] = np.round(ea_adj_fc, 3)

    valid_cmp = valid_ea & act_gen.notna()
    raw_err = np.where(valid_cmp, gop_fc - act_gen, np.nan)
    adj_err = np.where(valid_cmp, df["EA-Düzeltilmiş Tahmin (MWh)"] - act_gen, np.nan)

    df["Ham Hata (GÖP − OSOS, MWh)"] = np.round(raw_err, 3)
    df["|Ham Hata| (MWh)"] = np.round(np.abs(raw_err), 3)
    df["EA-Düz. Hata (MWh)"] = np.round(adj_err, 3)
    df["|EA-Düz. Hata| (MWh)"] = np.round(np.abs(adj_err), 3)
    df["EA Etki Farkı (MWh)"] = np.round(np.where(valid_ea, gop_fc - df["EA-Düzeltilmiş Tahmin (MWh)"], np.nan), 3)
    df["EA Hata Kazancı (MWh)"] = np.round(np.abs(raw_err) - np.abs(adj_err), 3)

    # Opsiyonel hub-height rüzgâr hızı kıyaslaması
    has_wind_cols = ("GÖP Rüzgâr (m/s)" in df.columns) and ("SCADA Ort. Rüzgâr (m/s)" in df.columns)
    if has_wind_cols:
        gop_ws = pd.to_numeric(df["GÖP Rüzgâr (m/s)"], errors="coerce")
        sc_ws = pd.to_numeric(df["SCADA Ort. Rüzgâr (m/s)"], errors="coerce")
        valid_ws = gop_ws.notna() & sc_ws.notna()
        df["SCADA Ort. Rüzgâr (m/s)"] = np.round(sc_ws, 3)
        df["Rüzgâr Hatası (GÖP − SCADA, m/s)"] = np.round(np.where(valid_ws, gop_ws - sc_ws, np.nan), 3)
        df["|Rüzgâr Hatası| (m/s)"] = np.round(np.abs(df["Rüzgâr Hatası (GÖP − SCADA, m/s)"]), 3)

    total_solar_active = int((valid_cmp & df["GES Aktif Saat"]).sum())
    scope_mask = valid_cmp & (~df["GES Aktif Saat"]) if (pure_wind_hours_only and is_hybrid_plant) else valid_cmp
    valid_df = df.loc[scope_mask].copy()
    if valid_df.empty:
        return df, pd.DataFrame(), {
            "valid_hours": 0,
            "has_forecast": bool(gop_fc.notna().any()),
            "is_hybrid_plant": is_hybrid_plant,
            "solar_active_hours": total_solar_active,
            "pure_wind_hours_only": bool(pure_wind_hours_only and is_hybrid_plant),
        }

    valid_df["Ay"] = valid_df["Timestamp"].dt.strftime("%Y-%m")
    valid_df["Gün"] = valid_df["Timestamp"].dt.strftime("%Y-%m-%d")
    has_wind_data = has_wind_cols and bool(valid_df["|Rüzgâr Hatası| (m/s)"].notna().any())

    def _agg_period(sub: pd.DataFrame, group_col: str) -> pd.DataFrame:
        rows_out = []
        cap_mw = float(rated_plant_mw) if (rated_plant_mw and rated_plant_mw > 0) else None
        for key, g in sub.groupby(group_col, sort=True):
            n_h = len(g)
            g_noyat = g.loc[~g["YAT Saati"]]
            n_yat = int(g["YAT Saati"].sum())
            raw_mae = float(g["|Ham Hata| (MWh)"].mean())
            adj_mae = float(g["|EA-Düz. Hata| (MWh)"].mean())
            mod_mae = float(g_noyat["|EA-Düz. Hata| (MWh)"].mean()) if not g_noyat.empty else np.nan
            raw_noyat_mae = float(g_noyat["|Ham Hata| (MWh)"].mean()) if not g_noyat.empty else np.nan

            raw_nmae = (raw_mae / cap_mw) * 100.0 if cap_mw else np.nan
            adj_nmae = (adj_mae / cap_mw) * 100.0 if cap_mw else np.nan
            mod_nmae = (mod_mae / cap_mw) * 100.0 if (cap_mw and pd.notna(mod_mae)) else np.nan

            ea_share_pct = (
                ((raw_noyat_mae - mod_mae) / raw_noyat_mae) * 100.0
                if (pd.notna(raw_noyat_mae) and raw_noyat_mae > 1e-6 and pd.notna(mod_mae))
                else np.nan
            )
            tot_down = g["Duruşta Türbin Eşdeğeri"].sum()
            maj_share = (float(g["Majör Duruş Eşdeğeri"].sum()) / float(tot_down) * 100.0) if tot_down > 0 else 0.0
            gerc_down_mean = float(pd.to_numeric(g["Duruşta Türbin Eşdeğeri"], errors="coerce").mean())
            if "Toplam Türbin" in g.columns and "GÖP Türbin Sayısı" in g.columns:
                gop_down_s = pd.to_numeric(g["Toplam Türbin"], errors="coerce") - pd.to_numeric(
                    g["GÖP Türbin Sayısı"], errors="coerce"
                )
                gop_down_mean = float(gop_down_s.mean()) if gop_down_s.notna().any() else np.nan
            else:
                gop_down_mean = np.nan

            rec_out = {
                group_col: key,
                "Saat": int(n_h),
                "YAT Saati": n_yat,
                "Ort. GÖP EA (%)": round(float(g["GÖP EA (%)"].mean()), 2),
                "Ort. Gerç. EA (%)": round(float(g["Gerç. EA (%)"].mean()), 2),
                "EA Farkı (puan)": round(float(g["Fark (EA Puan %)"].mean()), 2),
                "Ort. GÖP Duran Türbin": round(gop_down_mean, 2) if pd.notna(gop_down_mean) else np.nan,
                "Ort. Gerç. Duran Türbin": round(gerc_down_mean, 2) if pd.notna(gerc_down_mean) else np.nan,
                "Majör Duruş Payı (%)": round(maj_share, 1),
                "Toplam GÖP (MWh)": round(float(g["GÖP Tahmin (MWh)"].sum()), 2),
                "Toplam OSOS (MWh)": round(float(g["Gerç. Üretim (MWh)"].sum()), 2),
                "Ham MAE (MWh)": round(raw_mae, 2),
                "EA-Düz. MAE (MWh)": round(adj_mae, 2),
                "Saf Model MAE (YAT Hariç, MWh)": round(mod_mae, 2) if pd.notna(mod_mae) else np.nan,
                "Ham NMAE (%)": round(raw_nmae, 2) if pd.notna(raw_nmae) else np.nan,
                "EA-Düz. NMAE (%)": round(adj_nmae, 2) if pd.notna(adj_nmae) else np.nan,
                "Saf Model NMAE (%)": round(mod_nmae, 2) if pd.notna(mod_nmae) else np.nan,
                "EA Hata Payı (YAT Hariç, %)": round(ea_share_pct, 1) if pd.notna(ea_share_pct) else np.nan,
            }
            if is_hybrid_plant and not pure_wind_hours_only:
                rec_out["GES Aktif Saat"] = int(g["GES Aktif Saat"].sum())
            if has_wind_data:
                gw = g.loc[g["|Rüzgâr Hatası| (m/s)"].notna()]
                if not gw.empty:
                    rec_out["Ort. GÖP Rüzgâr (m/s)"] = round(float(gw["GÖP Rüzgâr (m/s)"].mean()), 2)
                    rec_out["Ort. SCADA Rüzgâr (m/s)"] = round(float(gw["SCADA Ort. Rüzgâr (m/s)"].mean()), 2)
                    rec_out["Rüzgâr MAE (m/s)"] = round(float(gw["|Rüzgâr Hatası| (m/s)"].mean()), 2)
                    rec_out["Rüzgâr Bias (m/s)"] = round(float(gw["Rüzgâr Hatası (GÖP − SCADA, m/s)"].mean()), 2)
                else:
                    rec_out["Ort. GÖP Rüzgâr (m/s)"] = np.nan
                    rec_out["Ort. SCADA Rüzgâr (m/s)"] = np.nan
                    rec_out["Rüzgâr MAE (m/s)"] = np.nan
                    rec_out["Rüzgâr Bias (m/s)"] = np.nan
            rows_out.append(rec_out)
        return pd.DataFrame(rows_out)

    monthly_df = _agg_period(valid_df, "Ay")
    daily_df = _agg_period(valid_df, "Gün")

    # Genel özet (tüm eşleşen pencere)
    v_noyat = valid_df.loc[~valid_df["YAT Saati"]]
    raw_mae_all = float(valid_df["|Ham Hata| (MWh)"].mean())
    adj_mae_all = float(valid_df["|EA-Düz. Hata| (MWh)"].mean())
    raw_mae_ny = float(v_noyat["|Ham Hata| (MWh)"].mean()) if not v_noyat.empty else raw_mae_all
    adj_mae_ny = float(v_noyat["|EA-Düz. Hata| (MWh)"].mean()) if not v_noyat.empty else adj_mae_all

    cap_mw = float(rated_plant_mw) if (rated_plant_mw and rated_plant_mw > 0) else None
    tot_down_all = float(valid_df["Duruşta Türbin Eşdeğeri"].sum())
    maj_down_all = float(valid_df["Majör Duruş Eşdeğeri"].sum())

    # Hibrit santralde saf rüzgâr (GES=0, YAT hariç) özet referansı
    pw_sub = df.loc[valid_cmp & (~df["YAT Saati"]) & (~df["GES Aktif Saat"])]
    pw_raw_mae = round(float(pw_sub["|Ham Hata| (MWh)"].mean()), 2) if not pw_sub.empty else np.nan
    pw_adj_mae = round(float(pw_sub["|EA-Düz. Hata| (MWh)"].mean()), 2) if not pw_sub.empty else np.nan
    pw_red = (
        round(((pw_raw_mae - pw_adj_mae) / pw_raw_mae) * 100.0, 1)
        if (pd.notna(pw_raw_mae) and pw_raw_mae > 1e-6 and pd.notna(pw_adj_mae))
        else np.nan
    )

    # Rüzgâr hızı (hub-height) doğrulama & meteoroloji korelasyonu
    wind_summary: Dict[str, object] = {
        "has_wind_comparison": False,
        "wind_valid_hours": 0,
    }
    if has_wind_data:
        w_all = valid_df.loc[valid_df["|Rüzgâr Hatası| (m/s)"].notna()]
        # R² ve rejim ayrımını YAT & GES hariç saf rüzgâr saatlerinde kur (güneş bulutluluk hatasını karıştırma)
        w_pure = w_all.loc[(~w_all["YAT Saati"]) & (~w_all["GES Aktif Saat"])]
        if len(w_pure) >= 10:
            w_scope = w_pure
            w_scope_label = "YAT & GES Hariç Saf Rüzgâr"
        else:
            w_scope = w_all.loc[~w_all["YAT Saati"]] if not w_all.loc[~w_all["YAT Saati"]].empty else w_all
            w_scope_label = "YAT Hariç"

        w_err = w_all["Rüzgâr Hatası (GÖP − SCADA, m/s)"].to_numpy(dtype=np.float64)
        wind_mae = float(np.mean(np.abs(w_err)))
        wind_rmse = float(np.sqrt(np.mean(w_err ** 2)))
        wind_bias = float(np.mean(w_err))

        r_val = np.nan
        r2_pct = np.nan
        slope = np.nan
        intercept = np.nan
        if len(w_scope) >= 10:
            x_w = w_scope["Rüzgâr Hatası (GÖP − SCADA, m/s)"].to_numpy(dtype=np.float64)
            y_p = w_scope["EA-Düz. Hata (MWh)"].to_numpy(dtype=np.float64)
            sx = float(np.std(x_w))
            sy = float(np.std(y_p))
            if sx > 1e-9 and sy > 1e-9:
                r_val = float(np.corrcoef(x_w, y_p)[0, 1])
                r2_pct = round((r_val ** 2) * 100.0, 1)
                slope, intercept = np.polyfit(x_w, y_p, 1)
                slope = round(float(slope), 2)
                intercept = round(float(intercept), 2)

        acc_m = w_scope["|Rüzgâr Hatası| (m/s)"] <= 1.0
        w_acc = w_scope.loc[acc_m]
        w_miss = w_scope.loc[~acc_m]
        tot_scope_err = float(w_scope["|EA-Düz. Hata| (MWh)"].sum())
        miss_err_share = (
            round((float(w_miss["|EA-Düz. Hata| (MWh)"].sum()) / tot_scope_err) * 100.0, 1)
            if tot_scope_err > 1e-6
            else 0.0
        )

        wind_summary = {
            "has_wind_comparison": True,
            "wind_valid_hours": int(len(w_all)),
            "wind_scope_hours": int(len(w_scope)),
            "wind_r2_scope": w_scope_label,
            "wind_mae_ms": round(wind_mae, 2),
            "wind_rmse_ms": round(wind_rmse, 2),
            "wind_bias_ms": round(wind_bias, 2),
            "wind_err_corr": round(r_val, 3) if pd.notna(r_val) else np.nan,
            "wind_err_r2_pct": r2_pct,
            "wind_slope_mwh_per_ms": slope,
            "wind_intercept_mwh": intercept,
            "wind_acc_hours": int(len(w_acc)),
            "wind_acc_adj_mae_mwh": round(float(w_acc["|EA-Düz. Hata| (MWh)"].mean()), 2) if not w_acc.empty else np.nan,
            "wind_miss_hours": int(len(w_miss)),
            "wind_miss_adj_mae_mwh": round(float(w_miss["|EA-Düz. Hata| (MWh)"].mean()), 2) if not w_miss.empty else np.nan,
            "wind_miss_error_share_pct": miss_err_share,
        }

    summary = {
        "valid_hours": int(len(valid_df)),
        "yat_hours": int(valid_df["YAT Saati"].sum()),
        "is_hybrid_plant": is_hybrid_plant,
        "solar_active_hours": total_solar_active,
        "pure_wind_hours_only": bool(pure_wind_hours_only and is_hybrid_plant),
        "pure_wind_hours": int(len(pw_sub)),
        "pure_wind_raw_mae_mwh": pw_raw_mae,
        "pure_wind_adj_mae_mwh": pw_adj_mae,
        "pure_wind_ea_reduction_pct": pw_red,
        "avg_gop_ea_pct": round(float(valid_df["GÖP EA (%)"].mean()), 2),
        "avg_act_ea_pct": round(float(valid_df["Gerç. EA (%)"].mean()), 2),
        "ea_gap_pp": round(float(valid_df["Fark (EA Puan %)"].mean()), 2),
        "major_downtime_share_pct": round((maj_down_all / tot_down_all) * 100.0, 1) if tot_down_all > 0 else 0.0,
        "raw_mae_mwh": round(raw_mae_all, 2),
        "adj_mae_mwh": round(adj_mae_all, 2),
        "model_only_mae_mwh": round(adj_mae_ny, 2),
        "raw_nmae_pct": round((raw_mae_all / cap_mw) * 100.0, 2) if cap_mw else np.nan,
        "adj_nmae_pct": round((adj_mae_all / cap_mw) * 100.0, 2) if cap_mw else np.nan,
        "model_only_nmae_pct": round((adj_mae_ny / cap_mw) * 100.0, 2) if cap_mw else np.nan,
        "ea_error_reduction_pct": (
            round(((raw_mae_ny - adj_mae_ny) / raw_mae_ny) * 100.0, 1) if raw_mae_ny > 1e-6 else 0.0
        ),
        "yat_error_mwh": round(float(valid_df.loc[valid_df["YAT Saati"], "|EA-Düz. Hata| (MWh)"].sum()), 1),
        "total_abs_error_mwh": round(float(valid_df["|Ham Hata| (MWh)"].sum()), 1),
        "daily_df": daily_df,
        **wind_summary,
    }
    return df, monthly_df, summary
