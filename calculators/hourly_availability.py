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


def _subtract_intervals_sec(
    starts: np.ndarray,
    ends: np.ndarray,
    cut_starts: np.ndarray,
    cut_ends: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray]:
    """Birleştirilmiş [starts, ends] aralıklarından [cut_starts, cut_ends] kesim pencerelerini çıkarır."""
    if len(starts) == 0 or len(cut_starts) == 0:
        return starts, ends
    out_s: List[int] = []
    out_e: List[int] = []
    j = 0
    m = len(cut_starts)
    for s_raw, e_raw in zip(starts, ends):
        cur_s = int(s_raw)
        cur_e = int(e_raw)
        while j < m and int(cut_ends[j]) <= cur_s:
            j += 1
        k = j
        while k < m and int(cut_starts[k]) < cur_e:
            cs = int(cut_starts[k])
            ce = int(cut_ends[k])
            if cs > cur_s:
                out_s.append(cur_s)
                out_e.append(cs)
            cur_s = max(cur_s, ce)
            if cur_s >= cur_e:
                break
            k += 1
        if cur_s < cur_e:
            out_s.append(cur_s)
            out_e.append(cur_e)
    return np.asarray(out_s, dtype=np.int64), np.asarray(out_e, dtype=np.int64)


def _is_contextual_yat_candidate_mask(ev: pd.DataFrame) -> np.ndarray:
    """
    Resmi YAT zaman penceresi içindeyken YAT/kısıntı sayılması gereken, türbinin kendi teknik arızası
    olmayan uzaktan/şebeke durdurma olaylarını (örn. Gamesa Stop by OPC, Vestas Pause over RCS 13,
    Remote stop, Owner/Utility stop) işaretler. Teknik arıza ve majör duruşlar asla dahil edilmez.
    """
    n = len(ev)
    if n == 0:
        return np.zeros(0, dtype=bool)
    txt_parts = []
    for col in ("Category", "Event", "Event text"):
        if col in ev.columns:
            txt_parts.append(ev[col].fillna("").astype(str).str.lower())
    if not txt_parts:
        return np.zeros(n, dtype=bool)
    combined = txt_parts[0]
    for p in txt_parts[1:]:
        combined = combined + " " + p

    # Yalnızca uzaktan durdurma / harici kısıtlama / operasyonel durdurma imzaları
    pat = (
        r"stop by opc|pause over rcs|remote stop|remote pow|curtail|external|teias|teiaş|"
        r"demand to stop|utility|owner|dispatch|power limit|limiting active power|setpoint|"
        r"stop by operator|customer stop"
    )
    cand = combined.str.contains(pat, regex=True, na=False).to_numpy(dtype=bool)
    # Gerçek şebeke arızaları (voltaj/frekans hatası) veya yarasa/kuş hariç
    veto = combined.str.contains(
        r"volt|freq|bat shield|swds|gear|bearing|pitch|converter|generator|blade|temp|oil",
        regex=True,
        na=False,
    ).to_numpy(dtype=bool)
    return cand & (~veto)


def compute_hourly_availability(
    df_event: Optional[pd.DataFrame],
    total_turbines: int,
    start_date: datetime.date,
    end_date: datetime.date,
    include_yat_as_downtime: bool = False,
    curt_intervals: Optional[Iterable[Tuple[object, object]]] = None,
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

                    # Resmi YAT pencerelerini (saniye) hazırla (Utility EA modunda bağlama bağlı YAT olaylarını temizlemek için)
                    curt_ms = np.empty(0, dtype=np.int64)
                    curt_me = np.empty(0, dtype=np.int64)
                    if (not include_yat_as_downtime) and curt_intervals:
                        cs_list: List[int] = []
                        ce_list: List[int] = []
                        for iv_s, iv_e in curt_intervals:
                            try:
                                ts_s = pd.Timestamp(iv_s)
                                ts_e = pd.Timestamp(iv_e)
                                if ts_s.tzinfo is not None:
                                    ts_s = ts_s.tz_localize(None)
                                if ts_e.tzinfo is not None:
                                    ts_e = ts_e.tz_localize(None)
                                si = int(ts_s.value // 1_000_000_000)
                                ei = int(ts_e.value // 1_000_000_000)
                                if ei > si:
                                    cs_list.append(si)
                                    ce_list.append(ei)
                            except Exception:
                                continue
                        if cs_list:
                            curt_ms, curt_me = _merge_intervals_sec(
                                np.asarray(cs_list, dtype=np.int64),
                                np.asarray(ce_list, dtype=np.int64),
                            )

                    is_ctx_yat = (
                        _is_contextual_yat_candidate_mask(ev) & (~is_maj)
                        if len(curt_ms) > 0
                        else np.zeros(len(ev), dtype=bool)
                    )

                    for turb in np.unique(turbs):
                        m_t = turbs == turb
                        if len(curt_ms) > 0 and np.any(m_t & is_ctx_yat):
                            m_non_ctx = m_t & (~is_ctx_yat)
                            m_ctx = m_t & is_ctx_yat
                            ms_c, me_c = _merge_intervals_sec(s_sec[m_ctx], e_sec[m_ctx])
                            ms_c, me_c = _subtract_intervals_sec(ms_c, me_c, curt_ms, curt_me)
                            if np.any(m_non_ctx):
                                all_s = np.concatenate([s_sec[m_non_ctx], ms_c])
                                all_e = np.concatenate([e_sec[m_non_ctx], me_c])
                                ms_all, me_all = _merge_intervals_sec(all_s, all_e)
                            else:
                                ms_all, me_all = ms_c, me_c
                        else:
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

    raw_out = pd.DataFrame(rows)
    dup_cnt = int(raw_out.duplicated(subset=["Timestamp"], keep="last").sum())
    if dup_cnt > 0:
        warnings_out.append(f"{dup_cnt} yinelenen saat satırı tespit edildi (son satır kullanıldı).")
    out = raw_out.drop_duplicates(subset=["Timestamp"], keep="last").sort_values("Timestamp").reset_index(drop=True)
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


_TR_MONTH_NAMES = {
    1: "Ocak",
    2: "Şubat",
    3: "Mart",
    4: "Nisan",
    5: "Mayıs",
    6: "Haziran",
    7: "Temmuz",
    8: "Ağustos",
    9: "Eylül",
    10: "Ekim",
    11: "Kasım",
    12: "Aralık",
}


def apply_low_wind_downtime_exemption(
    df_hourly: pd.DataFrame,
    df_scada_wind: Optional[pd.DataFrame],
    total_turbines: int,
    wind_threshold_ms: float = 5.0,
) -> Tuple[pd.DataFrame, Dict[str, int]]:
    """Düşük rüzgâr (< wind_threshold_ms) saatlerinde rutin/bakım duruşlarını (`Diğer Arıza/Bakım`)
    hesaptan düşer; önceden bilinen `Majör Duruş` kayıtlarını GÖP tutarlılığı için korur.

    Rüzgâr kaynağı önceliği:
      1) `df_scada_wind` içindeki gerçek saatlik `SCADA Ort. Rüzgâr (m/s)`
      2) Eksik saatlerde (varsa) `df_hourly` içindeki `GÖP Rüzgâr (m/s)`
    Rüzgâr verisi olmayan saatlerde duruşlar muhafazakâr biçimde olduğu gibi bırakılır.
    """
    stats = {
        "total_hours": int(len(df_hourly)) if df_hourly is not None else 0,
        "low_wind_hours": 0,
        "affected_hours": 0,
        "missing_wind_hours": 0,
        "scada_wind_hours": 0,
        "gop_fallback_hours": 0,
    }
    if df_hourly is None or df_hourly.empty or "Timestamp" not in df_hourly.columns:
        return df_hourly, stats

    n_tot = max(1, int(total_turbines))
    out = df_hourly.copy()
    ts_key = pd.to_datetime(out["Timestamp"], errors="coerce")

    scada_ws = pd.Series(np.nan, index=out.index, dtype=float)
    if (
        df_scada_wind is not None
        and not df_scada_wind.empty
        and "Timestamp" in df_scada_wind.columns
        and "SCADA Ort. Rüzgâr (m/s)" in df_scada_wind.columns
    ):
        w_map = (
            df_scada_wind[["Timestamp", "SCADA Ort. Rüzgâr (m/s)"]]
            .dropna(subset=["Timestamp"])
            .assign(Timestamp=lambda d: pd.to_datetime(d["Timestamp"], errors="coerce"))
            .dropna(subset=["Timestamp"])
            .drop_duplicates(subset=["Timestamp"], keep="last")
            .set_index("Timestamp")["SCADA Ort. Rüzgâr (m/s)"]
        )
        scada_ws = pd.to_numeric(ts_key.map(w_map), errors="coerce")

    gop_ws = (
        pd.to_numeric(out["GÖP Rüzgâr (m/s)"], errors="coerce")
        if "GÖP Rüzgâr (m/s)" in out.columns
        else pd.Series(np.nan, index=out.index, dtype=float)
    )

    eff_ws = scada_ws.where(scada_ws.notna(), gop_ws)
    stats["scada_wind_hours"] = int(scada_ws.notna().sum())
    stats["gop_fallback_hours"] = int((scada_ws.isna() & gop_ws.notna()).sum())
    stats["missing_wind_hours"] = int(eff_ws.isna().sum())

    low_mask = eff_ws.notna() & (eff_ws < float(wind_threshold_ms))
    stats["low_wind_hours"] = int(low_mask.sum())

    out["Efektif Rüzgâr (m/s)"] = np.round(eff_ws, 2)
    if not low_mask.any():
        return out, stats

    maj_d = pd.to_numeric(out.get("Majör Duruş Eşdeğeri"), errors="coerce").fillna(0.0)
    oth_d = pd.to_numeric(out.get("Diğer Arıza/Bakım Eşdeğeri"), errors="coerce").fillna(0.0)
    affected = low_mask & (oth_d > 1e-6)
    stats["affected_hours"] = int(affected.sum())

    oth_adj = oth_d.where(~low_mask, 0.0)
    tot_down_adj = np.clip(maj_d + oth_adj, 0.0, float(n_tot))
    act_adj = np.clip(float(n_tot) - tot_down_adj, 0.0, float(n_tot))

    out["Diğer Arıza/Bakım Eşdeğeri"] = np.round(oth_adj, 3)
    out["Duruşta Türbin Eşdeğeri"] = np.round(tot_down_adj, 3)
    out["Gerç. Emreamade Türbin"] = np.round(act_adj, 2)
    out["Gerç. EA (%)"] = np.round((act_adj / float(n_tot)) * 100.0, 2)

    if "GÖP Türbin Sayısı" in out.columns:
        gop_t = pd.to_numeric(out["GÖP Türbin Sayısı"], errors="coerce")
        out["Fark (Gerç. − GÖP Türbin)"] = np.round(out["Gerç. Emreamade Türbin"] - gop_t, 2)
    if "GÖP EA (%)" in out.columns:
        gop_ea = pd.to_numeric(out["GÖP EA (%)"], errors="coerce")
        out["Fark (EA Puan %)"] = np.round(out["Gerç. EA (%)"] - gop_ea, 2)
    return out, stats


def build_monthly_kpi_summary_table(df_hourly: pd.DataFrame) -> pd.DataFrame:
    """Üstteki 5 KPI kartının birebir aylık özet tablosunu + GENEL/ORT. satırını üretir.

    - Mutlak Türbin Sapması (±) ve Mutlak EA Sapması (%): |Gerç. − GÖP| ortalaması (+ ve − birbirini götürmez).
    - Net Yön (Gerç.−GÖP): yönlü ortalama (iyimser/kötümser eğilim).
    - GÖP Altı Saat: Fark < -0.05 olan saat adedi ve oranı (%).
    """
    cols = [
        "Ay",
        "Saat",
        "Gerç. Emreamade Türbin",
        "Gerç. Saatlik EA (%)",
        "GÖP Planı (Türbin)",
        "GÖP EA (%)",
        "Mutlak Türbin Sapması (±)",
        "Mutlak EA Sapması (%)",
        "Net Yön (Gerç.−GÖP)",
        "GÖP Altı Saat",
        "GÖP Altı Oranı (%)",
    ]
    if df_hourly is None or df_hourly.empty or "Timestamp" not in df_hourly.columns:
        return pd.DataFrame(columns=cols)

    work = df_hourly.copy()
    ts = pd.to_datetime(work["Timestamp"], errors="coerce")
    work = work.loc[ts.notna()].copy()
    if work.empty:
        return pd.DataFrame(columns=cols)
    ts = pd.to_datetime(work["Timestamp"])
    work["_ym_sort"] = ts.dt.strftime("%Y-%m")
    work["_year"] = ts.dt.year
    work["_month"] = ts.dt.month

    def _agg_slice(g: pd.DataFrame, label: str) -> Dict[str, object]:
        n_h = int(len(g))
        act_t = pd.to_numeric(g["Gerç. Emreamade Türbin"], errors="coerce")
        act_ea = pd.to_numeric(g["Gerç. EA (%)"], errors="coerce")
        gop_t = pd.to_numeric(g.get("GÖP Türbin Sayısı"), errors="coerce") if "GÖP Türbin Sayısı" in g.columns else pd.Series(np.nan, index=g.index)
        gop_ea = pd.to_numeric(g.get("GÖP EA (%)"), errors="coerce") if "GÖP EA (%)" in g.columns else pd.Series(np.nan, index=g.index)
        diff_t = pd.to_numeric(g.get("Fark (Gerç. − GÖP Türbin)"), errors="coerce") if "Fark (Gerç. − GÖP Türbin)" in g.columns else (act_t - gop_t)
        diff_ea = pd.to_numeric(g.get("Fark (EA Puan %)"), errors="coerce") if "Fark (EA Puan %)" in g.columns else (act_ea - gop_ea)

        has_g = gop_t.notna().any()
        n_gop = int(diff_t.notna().sum()) if has_g else 0
        below_h = int((diff_t < -0.05).sum()) if has_g else 0
        below_pct = round((below_h / n_gop) * 100.0, 1) if n_gop > 0 else np.nan

        return {
            "Ay": label,
            "Saat": n_h,
            "Gerç. Emreamade Türbin": round(float(act_t.mean()), 2) if act_t.notna().any() else np.nan,
            "Gerç. Saatlik EA (%)": round(float(act_ea.mean()), 2) if act_ea.notna().any() else np.nan,
            "GÖP Planı (Türbin)": round(float(gop_t.mean()), 2) if has_g else np.nan,
            "GÖP EA (%)": round(float(gop_ea.mean()), 2) if (has_g and gop_ea.notna().any()) else np.nan,
            "Mutlak Türbin Sapması (±)": round(float(diff_t.abs().mean()), 2) if n_gop > 0 else np.nan,
            "Mutlak EA Sapması (%)": round(float(diff_ea.abs().mean()), 2) if (n_gop > 0 and diff_ea.notna().any()) else np.nan,
            "Net Yön (Gerç.−GÖP)": round(float(diff_t.mean()), 2) if n_gop > 0 else np.nan,
            "GÖP Altı Saat": below_h if n_gop > 0 else 0,
            "GÖP Altı Oranı (%)": below_pct,
        }

    rows = []
    for _ym, grp in work.groupby("_ym_sort", sort=True):
        y_i = int(grp["_year"].iloc[0])
        m_i = int(grp["_month"].iloc[0])
        lbl = f"{_TR_MONTH_NAMES.get(m_i, str(m_i))} {y_i}"
        rows.append(_agg_slice(grp, lbl))

    if len(rows) >= 2:
        rows.append(_agg_slice(work, "GENEL / ORT."))

    return pd.DataFrame(rows, columns=cols)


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
    wind_threshold_ms: float = 1.0,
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

    base_ea = gop_t.notna() & (gop_t > 0) & act_t.notna() & gop_fc.notna()
    if "Toplam Türbin" in df.columns:
        n_tot_s = pd.to_numeric(df["Toplam Türbin"], errors="coerce")
        anom_gop_mask = base_ea & n_tot_s.notna() & (n_tot_s > 0) & (gop_t > n_tot_s * 1.005)
    elif "GÖP EA (%)" in df.columns:
        gop_ea_s = pd.to_numeric(df["GÖP EA (%)"], errors="coerce")
        anom_gop_mask = base_ea & gop_ea_s.notna() & (gop_ea_s > 100.5)
    else:
        anom_gop_mask = pd.Series(False, index=df.index)
    anomalous_gop_ea_hours = int(anom_gop_mask.sum())
    valid_ea = base_ea & (~anom_gop_mask)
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

        thr_ms = max(0.1, float(wind_threshold_ms or 1.0))
        acc_m = w_scope["|Rüzgâr Hatası| (m/s)"] <= thr_ms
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
            "wind_threshold_ms": round(thr_ms, 2),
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

    # Hava hatasından bağımsız: EA sapmasının doğrudan tahmine etkisi (MWh/sa) ve En Çok Etkileyen İlk 10 Gün
    v_ea_scope = v_noyat if not v_noyat.empty else valid_df
    ea_direct_mwh = float(v_ea_scope["EA Etki Farkı (MWh)"].abs().mean()) if not v_ea_scope.empty else 0.0
    ea_direct_nmae = round((ea_direct_mwh / cap_mw) * 100.0, 2) if cap_mw else np.nan

    top_ea_days_rows = []
    if not v_ea_scope.empty:
        for d_key, dg in v_ea_scope.groupby("Gün", sort=True):
            top_ea_days_rows.append(
                {
                    "Gün": d_key,
                    "Saat": int(len(dg)),
                    "Ort. GÖP Türbin": round(float(dg["GÖP Türbin Sayısı"].mean()), 2),
                    "Ort. Gerç. Türbin": round(float(dg["Gerç. Emreamade Türbin"].mean()), 2),
                    "Mutlak Türbin Sapması": round(float((dg["Gerç. Emreamade Türbin"] - dg["GÖP Türbin Sayısı"]).abs().mean()), 2),
                    "Net Türbin Farkı": round(float((dg["Gerç. Emreamade Türbin"] - dg["GÖP Türbin Sayısı"]).mean()), 2),
                    "EA Doğrudan Etki (MWh/sa)": round(float(dg["EA Etki Farkı (MWh)"].abs().mean()), 2),
                    "Ham Hata (MWh/sa)": round(float(dg["|Ham Hata| (MWh)"].mean()), 2),
                    "EA-Düz. Hata (MWh/sa)": round(float(dg["|EA-Düz. Hata| (MWh)"].mean()), 2),
                    "EA Kusursuz Olsaydı Kazanç (MWh/sa)": round(float(dg["EA Hata Kazancı (MWh)"].mean()), 2),
                }
            )
    top_ea_days_df = (
        pd.DataFrame(top_ea_days_rows)
        .sort_values(["EA Kusursuz Olsaydı Kazanç (MWh/sa)", "EA Doğrudan Etki (MWh/sa)"], ascending=[False, False])
        .head(10)
        .reset_index(drop=True)
        if top_ea_days_rows
        else pd.DataFrame()
    )

    summary = {
        "valid_hours": int(len(valid_df)),
        "anomalous_gop_ea_hours": anomalous_gop_ea_hours,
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
        "ea_abs_gap_pp": round(float(valid_df["Fark (EA Puan %)"].abs().mean()), 2),
        "major_downtime_share_pct": round((maj_down_all / tot_down_all) * 100.0, 1) if tot_down_all > 0 else 0.0,
        "raw_mae_mwh": round(raw_mae_all, 2),
        "raw_mae_noyat_mwh": round(raw_mae_ny, 2),
        "adj_mae_mwh": round(adj_mae_all, 2),
        "model_only_mae_mwh": round(adj_mae_ny, 2),
        "raw_nmae_pct": round((raw_mae_all / cap_mw) * 100.0, 2) if cap_mw else np.nan,
        "adj_nmae_pct": round((adj_mae_all / cap_mw) * 100.0, 2) if cap_mw else np.nan,
        "model_only_nmae_pct": round((adj_mae_ny / cap_mw) * 100.0, 2) if cap_mw else np.nan,
        "ea_error_reduction_pct": (
            round(((raw_mae_ny - adj_mae_ny) / raw_mae_ny) * 100.0, 1) if raw_mae_ny > 1e-6 else 0.0
        ),
        "ea_direct_impact_mwh": round(ea_direct_mwh, 2),
        "ea_direct_impact_nmae_pct": ea_direct_nmae,
        "top_ea_impact_days_df": top_ea_days_df,
        "yat_error_mwh": round(float(valid_df.loc[valid_df["YAT Saati"], "|EA-Düz. Hata| (MWh)"].sum()), 1),
        "total_abs_error_mwh": round(float(valid_df["|Ham Hata| (MWh)"].sum()), 1),
        "daily_df": daily_df,
        **wind_summary,
    }
    return df, monthly_df, summary


def analyze_ea_schedule_profile(df_det: pd.DataFrame) -> Dict[str, object]:
    """
    Saatlik detay tablosundan Hafta İçi/Hafta Sonu ve Saat Blokları (Gece / Mesai / Akşam)
    bazında gerçekçi EA profili ve istatistiksel olarak anlamlıysa öneriler üretir.
    """
    empty_res: Dict[str, object] = {
        "weekday_df": pd.DataFrame(),
        "block_df": pd.DataFrame(),
        "insights": [],
        "anomalous_gop_ea_hours": 0,
        "valid_hours": 0,
    }
    if df_det is None or df_det.empty or "Timestamp" not in df_det.columns:
        return empty_res

    work = df_det.copy()
    work["Timestamp"] = pd.to_datetime(work["Timestamp"], errors="coerce")
    gop_ea = pd.to_numeric(work.get("GÖP EA (%)"), errors="coerce")
    act_ea = pd.to_numeric(work.get("Gerç. EA (%)"), errors="coerce")
    gop_t = pd.to_numeric(work.get("GÖP Türbin Sayısı"), errors="coerce")
    act_t = pd.to_numeric(work.get("Gerç. Emreamade Türbin"), errors="coerce")
    maj_d = (
        pd.to_numeric(work["Majör Duruş Eşdeğeri"], errors="coerce").fillna(0.0)
        if "Majör Duruş Eşdeğeri" in work.columns
        else pd.Series(0.0, index=work.index)
    )
    oth_d = (
        pd.to_numeric(work["Diğer Arıza/Bakım Eşdeğeri"], errors="coerce").fillna(0.0)
        if "Diğer Arıza/Bakım Eşdeğeri" in work.columns
        else pd.Series(0.0, index=work.index)
    )

    has_pair = work["Timestamp"].notna() & gop_ea.notna() & act_ea.notna() & gop_t.notna() & act_t.notna()
    anom_mask = has_pair & ((gop_ea > 100.5) | (gop_ea < 0.0))
    anom_hrs = int(anom_mask.sum())
    keep = has_pair & (~anom_mask)
    if not keep.any():
        empty_res["anomalous_gop_ea_hours"] = anom_hrs
        return empty_res

    sub = pd.DataFrame(
        {
            "Timestamp": work.loc[keep, "Timestamp"],
            "gop_ea": gop_ea.loc[keep].to_numpy(dtype=np.float64),
            "act_ea": act_ea.loc[keep].to_numpy(dtype=np.float64),
            "gop_t": gop_t.loc[keep].to_numpy(dtype=np.float64),
            "act_t": act_t.loc[keep].to_numpy(dtype=np.float64),
            "maj_d": maj_d.loc[keep].to_numpy(dtype=np.float64),
            "oth_d": oth_d.loc[keep].to_numpy(dtype=np.float64),
        }
    )
    sub["Gün Tipi"] = np.where(sub["Timestamp"].dt.dayofweek >= 5, "Hafta Sonu (Cmt–Paz)", "Hafta İçi (Pzt–Cum)")
    hr = sub["Timestamp"].dt.hour
    sub["Saat Dilimi"] = np.where(
        (hr >= 8) & (hr <= 17),
        "08:00–17:59 (Mesai)",
        np.where(hr >= 18, "18:00–23:59 (Akşam)", "00:00–07:59 (Gece)"),
    )

    def _agg(col: str, order: list[str]) -> pd.DataFrame:
        rows = []
        for lbl in order:
            g = sub.loc[sub[col] == lbl]
            if g.empty:
                continue
            rows.append(
                {
                    col: lbl,
                    "Saat": int(len(g)),
                    "Ort. GÖP EA (%)": round(float(g["gop_ea"].mean()), 2),
                    "Ort. Gerç. EA (%)": round(float(g["act_ea"].mean()), 2),
                    "EA Farkı (Gerç.−GÖP)": round(float((g["act_ea"] - g["gop_ea"]).mean()), 2),
                    "Ort. GÖP Türbin": round(float(g["gop_t"].mean()), 2),
                    "Ort. Gerç. Türbin": round(float(g["act_t"].mean()), 2),
                    "Mutlak Türbin Sapması": round(float((g["act_t"] - g["gop_t"]).abs().mean()), 2),
                    "Net Türbin Farkı": round(float((g["act_t"] - g["gop_t"]).mean()), 2),
                    "Majör Duruş (Adet)": round(float(g["maj_d"].mean()), 2),
                    "Rutin Arıza/Bakım (Adet)": round(float(g["oth_d"].mean()), 2),
                }
            )
        return pd.DataFrame(rows)

    wk_df = _agg("Gün Tipi", ["Hafta İçi (Pzt–Cum)", "Hafta Sonu (Cmt–Paz)"])
    blk_df = _agg("Saat Dilimi", ["00:00–07:59 (Gece)", "08:00–17:59 (Mesai)", "18:00–23:59 (Akşam)"])

    insights: list[str] = []
    if len(wk_df) == 2:
        wi = wk_df.loc[wk_df["Gün Tipi"].str.startswith("Hafta İçi")].iloc[0]
        ws = wk_df.loc[wk_df["Gün Tipi"].str.startswith("Hafta Sonu")].iloc[0]
        diff_wk = float(ws["Ort. Gerç. Türbin"]) - float(wi["Ort. Gerç. Türbin"])
        if abs(diff_wk) >= 0.30:
            yön = "daha fazla duruyor" if diff_wk < 0 else "daha az duruyor"
            insights.append(
                f"Hafta sonu sahada ortalama **{abs(diff_wk):.2f} türbin** {yön} "
                f"(Hafta içi `%{wi['Ort. Gerç. EA (%)']:.2f}` vs. Hafta sonu `%{ws['Ort. Gerç. EA (%)']:.2f}`)."
            )
        else:
            insights.append(
                f"Hafta içi (`%{wi['Ort. Gerç. EA (%)']:.2f}`) ile hafta sonu (`%{ws['Ort. Gerç. EA (%)']:.2f}`) "
                f"arasında anlamlı bir fark yok ({abs(diff_wk):.2f} türbin); ayrı bir hafta sonu kuralı önerilmez."
            )

    if len(blk_df) >= 2:
        worst_idx = blk_df["Rutin Arıza/Bakım (Adet)"].idxmax()
        best_idx = blk_df["Rutin Arıza/Bakım (Adet)"].idxmin()
        worst_row = blk_df.loc[worst_idx]
        best_row = blk_df.loc[best_idx]
        blk_diff = float(worst_row["Rutin Arıza/Bakım (Adet)"]) - float(best_row["Rutin Arıza/Bakım (Adet)"])
        if blk_diff >= 0.30:
            insights.append(
                f"**{worst_row['Saat Dilimi']}** diliminde rutin arıza/bakım duruşları `{worst_row['Rutin Arıza/Bakım (Adet)']:.2f}` türbin ile "
                f"en yüksek seviyede (**{best_row['Saat Dilimi']}** diliminden **`+{blk_diff:.2f}` türbin** daha fazla)."
            )
        else:
            insights.append(
                f"Gece, mesai ve akşam saatleri arasında rutin duruş farkı küçük (`{blk_diff:.2f}` türbin); "
                f"saat dilimine özel agresif düşüm önerilmez."
            )

    mean_gap_t = float((sub["act_t"] - sub["gop_t"]).mean())
    if mean_gap_t <= -0.30:
        insights.append(
            f"GÖP planı sahadaki gerçekleşmeye göre ortalama **`{abs(mean_gap_t):.2f}` türbin** iyimser kalmış. "
            f"Aşağıdaki simülatörde önce **Majör Duruşları Yansıt** seçeneğini, ardından küçük düşümleri test edin."
        )
    elif mean_gap_t >= 0.30:
        insights.append(
            f"GÖP planı sahadaki gerçekleşmeye göre ortalama **`{mean_gap_t:.2f}` türbin** daha temkinli kalmış "
            f"(sahada planlanandan fazla türbin çalışmış)."
        )

    return {
        "weekday_df": wk_df,
        "block_df": blk_df,
        "insights": insights,
        "anomalous_gop_ea_hours": anom_hrs,
        "valid_hours": int(len(sub)),
    }


def simulate_gop_ea_strategy(
    df_det: pd.DataFrame,
    global_delta_turbines: float = 0.0,
    workhours_delta_turbines: float = 0.0,
    night_delta_turbines: float = 0.0,
    weekend_delta_turbines: float = 0.0,
    reflect_major_downtimes: bool = False,
    rated_plant_mw: Optional[float] = None,
    exclude_yat: bool = True,
) -> Dict[str, object]:
    """
    Seçili GÖP EA kurallarını geçmiş saatlik veri üzerinde test eder (What-If Backtest).
    İlk yarı (Eğitim) / İkinci yarı (Doğrulama) ayrımıyla aşırı uydurmayı (overfitting) denetler,
    hem ortalama hatayı (MAE/NMAE) hem sapma yönünü (Bias) ve GÖP altı kalma oranını ölçer.
    """
    if df_det is None or df_det.empty:
        return {"valid_hours": 0}

    work = df_det.copy()
    work["Timestamp"] = pd.to_datetime(work["Timestamp"], errors="coerce")
    gop_t = pd.to_numeric(work.get("GÖP Türbin Sayısı"), errors="coerce")
    act_t = pd.to_numeric(work.get("Gerç. Emreamade Türbin"), errors="coerce")
    n_tot = pd.to_numeric(work.get("Toplam Türbin"), errors="coerce")
    maj_d = pd.to_numeric(work.get("Majör Duruş Eşdeğeri"), errors="coerce").fillna(0.0)
    gop_fc = pd.to_numeric(work.get("GÖP Tahmin (MWh)"), errors="coerce")
    act_gen = pd.to_numeric(work.get("Gerç. Üretim (MWh)"), errors="coerce")
    solar_mwh = pd.to_numeric(work.get("Gerç. Güneş (MWh)"), errors="coerce").fillna(0.0).clip(lower=0.0)
    yat_flag = work["YAT Saati"].fillna(False).astype(bool) if "YAT Saati" in work.columns else pd.Series(False, index=work.index)

    base_ok = (
        work["Timestamp"].notna()
        & gop_t.notna()
        & (gop_t > 0.0)
        & n_tot.notna()
        & (n_tot > 0.0)
        & gop_fc.notna()
        & act_gen.notna()
    )
    if exclude_yat:
        base_ok = base_ok & (~yat_flag)

    anom_mask = base_ok & (gop_t > n_tot * 1.005)
    anom_hrs = int(anom_mask.sum())
    keep = base_ok & (~anom_mask)
    if not keep.any():
        return {"valid_hours": 0, "anomalous_gop_ea_hours": anom_hrs}

    sub = work.loc[keep].sort_values("Timestamp").reset_index(drop=True)
    ts = sub["Timestamp"]
    g_t = pd.to_numeric(sub["GÖP Türbin Sayısı"], errors="coerce").to_numpy(dtype=np.float64)
    a_t = pd.to_numeric(sub["Gerç. Emreamade Türbin"], errors="coerce").to_numpy(dtype=np.float64)
    nt = pd.to_numeric(sub["Toplam Türbin"], errors="coerce").to_numpy(dtype=np.float64)
    mj = pd.to_numeric(sub["Majör Duruş Eşdeğeri"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)
    fc = pd.to_numeric(sub["GÖP Tahmin (MWh)"], errors="coerce").to_numpy(dtype=np.float64)
    gen = pd.to_numeric(sub["Gerç. Üretim (MWh)"], errors="coerce").to_numpy(dtype=np.float64)
    sol = pd.to_numeric(sub.get("Gerç. Güneş (MWh)"), errors="coerce").fillna(0.0).clip(lower=0.0).to_numpy(dtype=np.float64)

    sim_t = g_t.copy()
    if reflect_major_downtimes:
        # Majör arızalı türbinler GÖP'te tavan olarak düşülmüş olsaydı
        max_avail_with_major = np.maximum(0.0, nt - mj)
        sim_t = np.minimum(sim_t, max_avail_with_major)

    hr = ts.dt.hour.to_numpy()
    dow = ts.dt.dayofweek.to_numpy()
    delta = np.full(len(sub), float(global_delta_turbines), dtype=np.float64)
    if workhours_delta_turbines:
        delta = delta + np.where((hr >= 8) & (hr <= 17), float(workhours_delta_turbines), 0.0)
    if night_delta_turbines:
        delta = delta + np.where(hr <= 7, float(night_delta_turbines), 0.0)
    if weekend_delta_turbines:
        delta = delta + np.where(dow >= 5, float(weekend_delta_turbines), 0.0)

    sim_t = np.clip(sim_t + delta, 0.0, nt)

    # Hibrit santral koruması: ölçekleme yalnızca rüzgâr bileşenine uygulanır
    ges_active = sol > 0.1
    solar_base = np.where(ges_active, np.minimum(fc, sol), 0.0)
    wind_part = np.maximum(0.0, fc - solar_base)
    ratio = sim_t / g_t
    sim_fc = solar_base + wind_part * ratio

    raw_err = fc - gen
    sim_err = sim_fc - gen
    raw_abs = np.abs(raw_err)
    sim_abs = np.abs(sim_err)

    cap_mw = float(rated_plant_mw) if (rated_plant_mw and rated_plant_mw > 0) else None

    def _stats(r_e: np.ndarray, s_e: np.ndarray) -> Dict[str, float]:
        r_mae = float(np.mean(np.abs(r_e))) if len(r_e) else np.nan
        s_mae = float(np.mean(np.abs(s_e))) if len(s_e) else np.nan
        r_bias = float(np.mean(r_e)) if len(r_e) else np.nan
        s_bias = float(np.mean(s_e)) if len(s_e) else np.nan
        # Tahmin > Gerçek (GÖP altı üretim / negatif dengesizlik riski)
        r_under_pct = float(np.mean(r_e > 0.05) * 100.0) if len(r_e) else np.nan
        s_under_pct = float(np.mean(s_e > 0.05) * 100.0) if len(s_e) else np.nan
        red_pct = ((r_mae - s_mae) / r_mae * 100.0) if (pd.notna(r_mae) and r_mae > 1e-6) else 0.0
        return {
            "hours": int(len(r_e)),
            "raw_mae_mwh": round(r_mae, 2) if pd.notna(r_mae) else np.nan,
            "sim_mae_mwh": round(s_mae, 2) if pd.notna(s_mae) else np.nan,
            "raw_nmae_pct": round((r_mae / cap_mw) * 100.0, 2) if (cap_mw and pd.notna(r_mae)) else np.nan,
            "sim_nmae_pct": round((s_mae / cap_mw) * 100.0, 2) if (cap_mw and pd.notna(s_mae)) else np.nan,
            "reduction_pct": round(red_pct, 2),
            "raw_bias_mwh": round(r_bias, 2) if pd.notna(r_bias) else np.nan,
            "sim_bias_mwh": round(s_bias, 2) if pd.notna(s_bias) else np.nan,
            "raw_under_pct": round(r_under_pct, 1) if pd.notna(r_under_pct) else np.nan,
            "sim_under_pct": round(s_under_pct, 1) if pd.notna(s_under_pct) else np.nan,
        }

    overall = _stats(raw_err, sim_err)
    mid = len(sub) // 2
    first_half = _stats(raw_err[:mid], sim_err[:mid]) if mid >= 12 else None
    second_half = _stats(raw_err[mid:], sim_err[mid:]) if (len(sub) - mid) >= 12 else None

    # Normal vs. Kriz (büyük duruş sapması) günleri ayrımı
    ea_gap_pp = ((a_t - g_t) / nt) * 100.0
    daily_tmp = pd.DataFrame(
        {
            "Gün": ts.dt.strftime("%Y-%m-%d"),
            "raw_abs": raw_abs,
            "sim_abs": sim_abs,
            "raw_err": raw_err,
            "sim_err": sim_err,
            "ea_gap_pp": ea_gap_pp,
            "g_t": g_t,
            "sim_t": sim_t,
            "a_t": a_t,
        }
    )
    daily_agg = (
        daily_tmp.groupby("Gün", as_index=False)
        .agg(
            Saat=("raw_abs", "size"),
            Mevcut_MAE=("raw_abs", "mean"),
            Simule_MAE=("sim_abs", "mean"),
            Ort_GOP_Turbin=("g_t", "mean"),
            Simule_GOP_Turbin=("sim_t", "mean"),
            Ort_Gerc_Turbin=("a_t", "mean"),
            Ort_EA_Fark=("ea_gap_pp", "mean"),
        )
        .sort_values("Gün")
        .reset_index(drop=True)
    )
    daily_agg["Kazanç (MWh/sa)"] = (daily_agg["Mevcut_MAE"] - daily_agg["Simule_MAE"]).round(2)
    daily_agg = daily_agg.rename(
        columns={
            "Mevcut_MAE": "Mevcut Hata (MWh)",
            "Simule_MAE": "Simüle Hata (MWh)",
            "Ort_GOP_Turbin": "Mevcut GÖP Türbin",
            "Simule_GOP_Turbin": "Simüle GÖP Türbin",
            "Ort_Gerc_Turbin": "Gerç. Türbin",
            "Ort_EA_Fark": "EA Farkı (puan)",
        }
    )
    for c in ("Mevcut Hata (MWh)", "Simüle Hata (MWh)", "Mevcut GÖP Türbin", "Simüle GÖP Türbin", "Gerç. Türbin", "EA Farkı (puan)"):
        daily_agg[c] = daily_agg[c].round(2)

    crisis_days = set(daily_agg.loc[daily_agg["EA Farkı (puan)"].abs() >= 5.0, "Gün"])
    is_crisis_hr = daily_tmp["Gün"].isin(crisis_days).to_numpy()
    crisis_stats = _stats(raw_err[is_crisis_hr], sim_err[is_crisis_hr]) if is_crisis_hr.any() else None
    normal_stats = _stats(raw_err[~is_crisis_hr], sim_err[~is_crisis_hr]) if (~is_crisis_hr).any() else None

    consistency = "Yetersiz veri"
    if first_half and second_half:
        r1 = float(first_half["reduction_pct"])
        r2 = float(second_half["reduction_pct"])
        if r1 > 0.3 and r2 > 0.3:
            consistency = "Tutarlı İyileşme (Her iki dönemde de hatayı düşürdü)"
        elif r1 < -0.3 and r2 < -0.3:
            consistency = "Tutarlı Kötüleşme (Her iki dönemde de hatayı büyüttü)"
        elif abs(r1) <= 0.3 and abs(r2) <= 0.3:
            consistency = "Nötr (Anlamlı fark yaratmadı)"
        else:
            consistency = "Riskli / Döneme Özgü (Bir yarıda iyileştirirken diğerinde bozdu)"

    return {
        "valid_hours": int(len(sub)),
        "anomalous_gop_ea_hours": anom_hrs,
        "overall": overall,
        "first_half": first_half,
        "second_half": second_half,
        "crisis_stats": crisis_stats,
        "normal_stats": normal_stats,
        "crisis_day_count": int(len(crisis_days)),
        "consistency_label": consistency,
        "avg_sim_gop_turbines": round(float(np.mean(sim_t)), 2),
        "avg_raw_gop_turbines": round(float(np.mean(g_t)), 2),
        "avg_act_turbines": round(float(np.mean(a_t)), 2),
        "daily_df": daily_agg,
    }


def compute_daily_energy_balance(
    df_det: pd.DataFrame,
    df_daily_loss: pd.DataFrame,
    rated_plant_mw: Optional[float] = None,
    exclude_yat_days: bool = False,
    exclude_ges: bool = False,
    include_curtail_loss: bool = True,
) -> Tuple[pd.DataFrame, Dict[str, object]]:
    """
    Yol 1 (%100 Çalışırlık / Sıfır Arıza Seviyesi) Günlük Enerji Bilançosu:
      - Tümü (RES+GES):
          Sol Taraf = GÖP %100 Potansiyel = GES_taban + RES_tahmin / GÖP_EA
          Sağ Taraf = Gerç. Toplam Üretim (EPİAŞ RES+GES) + RES Arıza Kaybı (IEC) [+ YAT Kaybı (IEC)]
      - GES Hariç (Yaklaşık RES Bilançosu):
          Sol Taraf = max(0, GÖP_Tahmin - Gerç. GES) / GÖP_EA  (gündüz güneş bulutlanma sapması dahil!)
          Sağ Taraf = Gerç. Rüzgâr Üretimi (EPİAŞ Wind) + RES Arıza Kaybı (IEC) [+ YAT Kaybı (IEC)]

    Korumalar:
      * Yalnızca `df_daily_loss` (Down_Loss_MWh_IEC) ile ortak eşleşen günler alınır; eksik günler asla 0 sayılmaz.
      * `GÖP EA > %100.5` veya `< %10` olan bozuk saatler dışlanır ve raporlanır.
      * Günlük `Down_Loss_MWh_IEC` 24 saatlik olduğu için yalnızca en az 22 geçerli saati olan tam günler kıyaslanır.
    """
    empty_meta: Dict[str, object] = {
        "valid_days": 0,
        "anomalous_ea_hours": 0,
        "partial_days_excluded": 0,
        "missing_loss_days": 0,
        "loss_max_date": None,
        "yat_days_excluded": 0,
    }
    if df_det is None or df_det.empty or df_daily_loss is None or df_daily_loss.empty:
        return pd.DataFrame(), empty_meta

    work = df_det.copy()
    work["Timestamp"] = pd.to_datetime(work["Timestamp"], errors="coerce")
    gop_t = pd.to_numeric(work.get("GÖP Türbin Sayısı"), errors="coerce")
    n_tot = pd.to_numeric(work.get("Toplam Türbin"), errors="coerce")
    gop_fc = pd.to_numeric(work.get("GÖP Tahmin (MWh)"), errors="coerce")
    act_gen = pd.to_numeric(work.get("Gerç. Üretim (MWh)"), errors="coerce")
    act_sol = pd.to_numeric(work.get("Gerç. Güneş (MWh)"), errors="coerce").fillna(0.0).clip(lower=0.0)
    if "Gerç. Rüzgâr (MWh)" in work.columns:
        act_wnd = pd.to_numeric(work["Gerç. Rüzgâr (MWh)"], errors="coerce").fillna(np.maximum(0.0, act_gen - act_sol))
    else:
        act_wnd = np.maximum(0.0, act_gen - act_sol)
    yat_flag = work["YAT Saati"].fillna(False).astype(bool) if "YAT Saati" in work.columns else pd.Series(False, index=work.index)

    has_core = work["Timestamp"].notna() & gop_t.notna() & n_tot.notna() & (n_tot > 0.0) & gop_fc.notna() & act_gen.notna()
    ea_frac = np.where(has_core, gop_t / n_tot, np.nan)
    anom_mask = has_core & ((ea_frac > 1.005) | (ea_frac < 0.10) | (~np.isfinite(ea_frac)))
    anom_hrs = int(anom_mask.sum())
    keep = has_core & (~anom_mask)
    if not keep.any():
        empty_meta["anomalous_ea_hours"] = anom_hrs
        return pd.DataFrame(), empty_meta

    sub = pd.DataFrame(
        {
            "Gün": work.loc[keep, "Timestamp"].dt.strftime("%Y-%m-%d"),
            "gop_fc": gop_fc.loc[keep].to_numpy(dtype=np.float64),
            "act_gen": act_gen.loc[keep].to_numpy(dtype=np.float64),
            "act_wnd": act_wnd.loc[keep].to_numpy(dtype=np.float64),
            "act_sol": act_sol.loc[keep].to_numpy(dtype=np.float64),
            "ea_frac": ea_frac[keep],
            "yat": yat_flag.loc[keep].to_numpy(dtype=bool),
        }
    )
    ges_act = sub["act_sol"].to_numpy() > 0.1
    solar_base = np.where(ges_act, np.minimum(sub["gop_fc"].to_numpy(), sub["act_sol"].to_numpy()), 0.0)
    wind_fc_part = np.maximum(0.0, sub["gop_fc"].to_numpy() - solar_base)
    res_pot_100 = wind_fc_part / sub["ea_frac"].to_numpy()

    if exclude_ges:
        sub["gop_pot_100"] = res_pot_100
        sub["act_prod_scope"] = sub["act_wnd"]
    else:
        sub["gop_pot_100"] = solar_base + res_pot_100
        sub["act_prod_scope"] = sub["act_gen"]

    daily_h = (
        sub.groupby("Gün", as_index=False)
        .agg(
            Saat=("gop_fc", "size"),
            YAT_Saati=("yat", "sum"),
            Ham_GOP_MWh=("gop_fc", "sum"),
            GOP_100_Pot_MWh=("gop_pot_100", "sum"),
            Gerc_Uretim_MWh=("act_prod_scope", "sum"),
            Gerc_GES_MWh=("act_sol", "sum"),
            Ort_GOP_EA_Pct=("ea_frac", lambda s: float(s.mean() * 100.0)),
        )
        .sort_values("Gün")
        .reset_index(drop=True)
    )

    # Günlük kayıp tablosu (Down_Loss_MWh_IEC + Curtail_Loss_MWh_IEC)
    dl = df_daily_loss.copy()
    dl["Gün"] = pd.to_datetime(dl["Date"], errors="coerce").dt.strftime("%Y-%m-%d")
    dl = dl.dropna(subset=["Gün"])
    loss_max_date = pd.to_datetime(dl["Gün"]).max().date() if not dl.empty else None

    down_col = "Down_Loss_MWh_IEC" if "Down_Loss_MWh_IEC" in dl.columns else "Down_Loss_MWh_Standart"
    curt_col = "Curtail_Loss_MWh_IEC" if "Curtail_Loss_MWh_IEC" in dl.columns else None
    dl_agg = pd.DataFrame({"Gün": dl["Gün"]})
    dl_agg["RES_Ariza_Kaybi_MWh"] = pd.to_numeric(dl[down_col], errors="coerce").fillna(0.0) if down_col in dl.columns else 0.0
    dl_agg["YAT_Kaybi_MWh"] = pd.to_numeric(dl[curt_col], errors="coerce").fillna(0.0) if (curt_col and curt_col in dl.columns) else 0.0
    dl_agg = dl_agg.groupby("Gün", as_index=False)[["RES_Ariza_Kaybi_MWh", "YAT_Kaybi_MWh"]].sum()

    # Eksik saatli günleri ayır (24 saatlik Down_Loss ile adil kıyas için >=22 saat)
    full_mask = daily_h["Saat"] >= 22
    partial_excluded = int((~full_mask).sum())
    daily_full = daily_h.loc[full_mask].copy()

    matched_keys = set(dl_agg["Gün"])
    missing_loss_days = int((~daily_full["Gün"].isin(matched_keys)).sum())

    merged = daily_full.merge(dl_agg, on="Gün", how="inner")
    yat_days_excl = 0
    if exclude_yat_days and not merged.empty:
        ym = (merged["YAT_Saati"] > 0) | (merged["YAT_Kaybi_MWh"] > 0.5)
        yat_days_excl = int(ym.sum())
        merged = merged.loc[~ym].copy()

    if merged.empty:
        return pd.DataFrame(), {
            "valid_days": 0,
            "anomalous_ea_hours": anom_hrs,
            "partial_days_excluded": partial_excluded,
            "missing_loss_days": missing_loss_days,
            "loss_max_date": loss_max_date,
            "yat_days_excluded": yat_days_excl,
        }

    added_yat = merged["YAT_Kaybi_MWh"] if include_curtail_loss else 0.0
    merged["Gerc_Pot_100_MWh"] = merged["Gerc_Uretim_MWh"] + merged["RES_Ariza_Kaybi_MWh"] + added_yat
    merged["Fark_MWh"] = merged["GOP_100_Pot_MWh"] - merged["Gerc_Pot_100_MWh"]
    merged["|Fark|_MWh"] = merged["Fark_MWh"].abs()

    out_df = pd.DataFrame(
        {
            "Gün": merged["Gün"],
            "Saat": merged["Saat"].astype(int),
            "Ort. GÖP EA (%)": merged["Ort_GOP_EA_Pct"].round(2),
            "GÖP %100 Potansiyel (MWh)": merged["GOP_100_Pot_MWh"].round(2),
            "Gerç. Üretim (MWh)": merged["Gerc_Uretim_MWh"].round(2),
            "RES Arıza Kaybı (MWh)": merged["RES_Ariza_Kaybi_MWh"].round(2),
            "YAT Kaybı (MWh)": merged["YAT_Kaybi_MWh"].round(2),
            "Gerç. + Kayıp Toplamı (MWh)": merged["Gerc_Pot_100_MWh"].round(2),
            "Bilanço Farkı (MWh)": merged["Fark_MWh"].round(2),
            "Mutlak Sapma (MWh)": merged["|Fark|_MWh"].round(2),
        }
    ).sort_values("Gün").reset_index(drop=True)

    tot_gop_100 = float(out_df["GÖP %100 Potansiyel (MWh)"].sum())
    tot_gerc_100 = float(out_df["Gerç. + Kayıp Toplamı (MWh)"].sum())
    tot_ariza = float(out_df["RES Arıza Kaybı (MWh)"].sum())
    tot_yat_loss = float(out_df["YAT Kaybı (MWh)"].sum())
    tot_ges = float(merged["Gerc_GES_MWh"].sum())
    net_diff = tot_gop_100 - tot_gerc_100
    net_diff_pct = (net_diff / tot_gerc_100 * 100.0) if tot_gerc_100 > 1e-6 else np.nan
    daily_mae = float(out_df["Mutlak Sapma (MWh)"].mean())
    cap_mw = float(rated_plant_mw) if (rated_plant_mw and rated_plant_mw > 0) else None
    daily_nmae_pct = (daily_mae / (cap_mw * 24.0) * 100.0) if cap_mw else np.nan

    meta = {
        "valid_days": int(len(out_df)),
        "anomalous_ea_hours": anom_hrs,
        "partial_days_excluded": partial_excluded,
        "missing_loss_days": missing_loss_days,
        "loss_max_date": loss_max_date,
        "yat_days_excluded": yat_days_excl,
        "total_gop_pot_100_mwh": round(tot_gop_100, 1),
        "total_gerc_pot_100_mwh": round(tot_gerc_100, 1),
        "total_res_ariza_mwh": round(tot_ariza, 1),
        "total_yat_loss_mwh": round(tot_yat_loss, 1),
        "total_ges_mwh": round(tot_ges, 1),
        "net_diff_mwh": round(net_diff, 1),
        "net_diff_pct": round(net_diff_pct, 2) if pd.notna(net_diff_pct) else np.nan,
        "daily_mae_mwh": round(daily_mae, 1),
        "daily_nmae_pct": round(daily_nmae_pct, 2) if pd.notna(daily_nmae_pct) else np.nan,
        "has_ges_in_window": bool(tot_ges > 1.0),
    }
    return out_df, meta
