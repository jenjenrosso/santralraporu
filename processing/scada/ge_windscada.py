"""
GE WindSCADA (MeterReading_OperationalData_WindTurbine) 10 Dakikalık Veri Elleçleme Modülü.

Kurallar:
1. Başlık satırını ('System Name' + 'Time Stamp') ilk 25 satır içinde dinamik tespit eder.
2. 'System Name' kolonunu ffill() ile doldurup WTG01..WTGn formatına normalize eder.
3. Sıcaklık kolonu tamamen 0 (sabit) ise sahte 0°C ile yoğunluk düzeltmesi yapmaz;
   sıcaklığı devre dışı bırakıp açık uyarı üretir.
4. 'Lifetime System OK Time' (s) kümülatif sayacının ardışık 10 dk farkını alır:
   - delta_ok > 0 -> Sistem OK (çalışma süresi = delta_ok, max 600 sn)
   - delta_ok == 0 -> Sistem OK değil (System NOT OK / duruş)
5. Ana uygulamanın scada.parquet şemasıyla birebir uyumlu kolonları üretir ve
   isteğe bağlı olarak ardışık 'System NOT OK' duruş pencerelerini çıkarır.
"""

import io
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import openpyxl
import pandas as pd

from loaders.event_processor import normalize_turbine_code


def _find_ge_header_row(file_source: Any) -> Optional[int]:
    """İlk 25 satırda 'System Name' ve 'Time Stamp' içeren başlık satırı indeksini (0-tabanlı) döner."""
    if isinstance(file_source, (bytes, bytearray)):
        bio = io.BytesIO(file_source)
        wb = openpyxl.load_workbook(bio, read_only=True, data_only=True)
    elif isinstance(file_source, io.BytesIO):
        file_source.seek(0)
        wb = openpyxl.load_workbook(file_source, read_only=True, data_only=True)
    elif hasattr(file_source, "getvalue"):
        wb = openpyxl.load_workbook(io.BytesIO(file_source.getvalue()), read_only=True, data_only=True)
    else:
        wb = openpyxl.load_workbook(file_source, read_only=True, data_only=True)

    try:
        ws = wb[wb.sheetnames[0]]
        for idx, row in enumerate(ws.iter_rows(values_only=True)):
            if idx >= 25:
                break
            if not row:
                continue
            vals = {str(x).strip().lower() for x in row if x is not None}
            if "system name" in vals and ("time stamp" in vals or "timestamp" in vals):
                return idx
    finally:
        wb.close()
    return None


def is_ge_windscada_excel(file_source: Any) -> bool:
    """Dosyanın GE WindSCADA (MeterReading_OperationalData) formatında olup olmadığını tespit eder."""
    try:
        return _find_ge_header_row(file_source) is not None
    except Exception:
        return False


def _find_col(
    cols: List[str],
    keywords: Tuple[str, ...],
    exclude: Tuple[str, ...] = (),
) -> Optional[str]:
    for c in cols:
        cl = str(c).lower()
        if all(k in cl for k in keywords) and not any(ex in cl for ex in exclude):
            return c
    return None


def parse_ge_windscada_excel(file_source: Any) -> Tuple[pd.DataFrame, List[str]]:
    """
    GE WindSCADA 10 dakikalık Excel dosyasını okur, sayaç farklarını hesaplar ve
    ana uygulamanın SCADA şemasına dönüştürür.

    Döner: (df_scada_std, quality_warnings)
    """
    h_idx = _find_ge_header_row(file_source)
    if h_idx is None:
        raise ValueError("GE WindSCADA başlık satırı ('System Name' + 'Time Stamp') ilk 25 satırda bulunamadı.")

    if isinstance(file_source, (bytes, bytearray)):
        src = io.BytesIO(file_source)
    elif hasattr(file_source, "getvalue"):
        src = io.BytesIO(file_source.getvalue())
    elif isinstance(file_source, io.BytesIO):
        file_source.seek(0)
        src = file_source
    else:
        src = file_source

    df_raw = pd.read_excel(src, header=h_idx)
    df_raw = df_raw.dropna(how="all").copy()

    cols = [str(c) for c in df_raw.columns]
    sys_col = _find_col(cols, ("system name",))
    ts_col = _find_col(cols, ("time stamp",)) or _find_col(cols, ("timestamp",))
    if not sys_col or not ts_col:
        raise ValueError("GE WindSCADA zorunlu 'System Name' veya 'Time Stamp' sütunu eksik.")

    df_raw[sys_col] = df_raw[sys_col].ffill()
    df_raw["Turbine"] = df_raw[sys_col].apply(normalize_turbine_code)
    df_raw["PCTimeStamp"] = pd.to_datetime(df_raw[ts_col], errors="coerce")
    df_raw = df_raw.dropna(subset=["PCTimeStamp", "Turbine"]).copy()
    df_raw = df_raw.drop_duplicates(subset=["Turbine", "PCTimeStamp"], keep="last")
    df_raw = df_raw.sort_values(["Turbine", "PCTimeStamp"]).reset_index(drop=True)

    warnings_list: List[str] = []

    p_col = _find_col(cols, ("power(kw)",), exclude=("limit", "setpoint", "reactive")) or _find_col(
        cols, ("power",), exclude=("limit", "setpoint", "reactive")
    )
    sp_col = _find_col(cols, ("setpoint",))
    w_col = _find_col(cols, ("wind speed",), exclude=("std", "dir", "min", "max"))
    dir_col = _find_col(cols, ("nacelle", "position"), exclude=("relative", "std")) or _find_col(
        cols, ("wind dir",), exclude=("relative", "std")
    )
    pitch_col = _find_col(cols, ("pitch",), exclude=("std", "ref", "setpoint"))
    t_col = (
        _find_col(cols, ("temp.", "ambient"), exclude=("phase", "bearing", "gear", "gen"))
        or _find_col(cols, ("ambient", "temp"), exclude=("phase", "bearing", "gear", "gen"))
        or _find_col(cols, ("temperature",), exclude=("phase", "bearing", "gear", "gen", "oil", "nacelle"))
    )
    int_lim_col = _find_col(cols, ("internal", "limit"))
    ext_lim_col = _find_col(cols, ("external", "limit"))
    ok_col = _find_col(cols, ("lifetime", "ok"))
    down_col = _find_col(cols, ("lifetime", "downtime"))

    df_out = pd.DataFrame(
        {
            "PCTimeStamp": df_raw["PCTimeStamp"],
            "Turbine": df_raw["Turbine"],
        }
    )

    p_vals = pd.to_numeric(df_raw[p_col], errors="coerce") if p_col else pd.Series(np.nan, index=df_raw.index)
    df_out["Active Power"] = p_vals

    if sp_col:
        df_out["Electric Power Setpoint"] = pd.to_numeric(df_raw[sp_col], errors="coerce")

    if w_col:
        df_out["Wind Speed"] = pd.to_numeric(df_raw[w_col], errors="coerce")

    if dir_col:
        df_out["WindDir_deg"] = pd.to_numeric(df_raw[dir_col], errors="coerce")

    if pitch_col:
        df_out["Blades PitchAngle Avg."] = pd.to_numeric(df_raw[pitch_col], errors="coerce")

    # Sıcaklık Koruması: Sabit 0 geliyorsa sensör yok kabul edilir, 0°C ile sahte yoğunluk hesaplanmaz
    if t_col:
        t_vals = pd.to_numeric(df_raw[t_col], errors="coerce")
        non_na = t_vals.dropna()
        if not non_na.empty and non_na.nunique() <= 1 and float(non_na.iloc[0]) == 0.0:
            warnings_list.append(
                f"GE SCADA '{t_col}' sütunu tüm satırlarda sabit 0 geldiği için devre dışı bırakıldı "
                "(hava yoğunluğu düzeltmesi yapılmayacaktır)."
            )
        else:
            df_out["Ambient Temp"] = t_vals

    # Güç limitleri:
    # - External Power Limit: Dış kaynaklı YAT / Curtailment setleri
    # - Internal Power Limit: Türbinin kendi dahili kısması (Internal Derate)
    # - Active Power Limit: Etkin tavan = min(External, Internal) (Is_Pure_Normal ve genel tüketiciler için)
    if int_lim_col or ext_lim_col:
        lim_cols = []
        if int_lim_col:
            v_int = pd.to_numeric(df_raw[int_lim_col], errors="coerce")
            df_out["Internal Power Limit"] = v_int
            lim_cols.append(v_int)
        if ext_lim_col:
            v_ext = pd.to_numeric(df_raw[ext_lim_col], errors="coerce")
            df_out["External Power Limit"] = v_ext
            lim_cols.append(v_ext)
        df_out["Active Power Limit"] = pd.concat(lim_cols, axis=1).min(axis=1)

    # Lifetime System OK Time sayaç farkı -> 10 dakikalık çalışma & duruş süreleri (0..600 sn)
    if ok_col:
        ok_cum = pd.to_numeric(df_raw[ok_col], errors="coerce")
        delta_ok = ok_cum.groupby(df_out["Turbine"]).diff()
        # Negatif sayaç sıfırlamalarını temizle, max 600 sn ile sınırla
        reset_cnt = int((delta_ok < 0).sum())
        if reset_cnt > 0:
            warnings_list.append(f"Lifetime System OK Time sayacında {reset_cnt} adet sayaç sıfırlanması tespit edildi.")
        delta_ok_clean = delta_ok.where(delta_ok >= 0, np.nan).clip(upper=600.0)

        # İlk satırda diff() NaN olur; ilk dilim için güç > 0 ise 600 sn, değilse 0 sn atanır
        first_mask = delta_ok.isna()
        run_sec = delta_ok_clean.copy()
        run_sec.loc[first_mask] = np.where(p_vals.loc[first_mask].fillna(0.0) > 0.0, 600.0, 0.0)

        df_out["GE_Delta_OK_Sec"] = delta_ok_clean
        df_out["HourCounters Average Run"] = run_sec

        if down_col:
            down_cum = pd.to_numeric(df_raw[down_col], errors="coerce")
            delta_down = down_cum.groupby(df_out["Turbine"]).diff()
            delta_down_clean = delta_down.where(delta_down >= 0, np.nan).clip(upper=600.0)
            alarm_sec = delta_down_clean.copy()
            alarm_sec.loc[first_mask] = np.where(p_vals.loc[first_mask].fillna(0.0) > 0.0, 0.0, 600.0)
            df_out["GE_Delta_Downtime_Sec"] = delta_down_clean
            df_out["HourCounters Average AlarmActive"] = alarm_sec
        else:
            df_out["HourCounters Average AlarmActive"] = (600.0 - run_sec).clip(lower=0.0, upper=600.0)

        # Açık durum etiketi
        status = np.where(
            first_mask,
            np.where(p_vals.fillna(0.0) > 0.0, "System OK (İlk Dilim)", "System NOT OK (İlk Dilim)"),
            np.where(
                delta_ok_clean == 0.0,
                "System NOT OK",
                np.where(delta_ok_clean < 600.0, "Kısmi Duruş", "System OK"),
            ),
        )
        df_out["GE_System_Status"] = status

    return df_out, warnings_list


def extract_ge_downtime_windows(df_ge: pd.DataFrame) -> pd.DataFrame:
    """
    GE 10 dakikalık tablodaki ardışık 'System NOT OK' (delta_ok == 0) dilimlerini
    [Turbine, Category, Event, Event text, Time from, Time to, Duration] pencerelerine dönüştürür.
    """
    cols = ["Turbine", "Category", "Event", "Event text", "Time from", "Time to", "Duration"]
    if df_ge is None or df_ge.empty or "GE_Delta_OK_Sec" not in df_ge.columns:
        return pd.DataFrame(columns=cols)

    df = df_ge.sort_values(["Turbine", "PCTimeStamp"]).reset_index(drop=True)
    records: List[Dict[str, Any]] = []

    for turb, grp in df.groupby("Turbine", sort=True):
        not_ok = (grp["GE_Delta_OK_Sec"] == 0.0).values
        times = grp["PCTimeStamp"].values
        n = len(grp)
        i = 0
        while i < n:
            if not not_ok[i]:
                i += 1
                continue
            start_ts = pd.Timestamp(times[i]) - pd.Timedelta(minutes=10)
            j = i
            while j + 1 < n and not_ok[j + 1] and (pd.Timestamp(times[j + 1]) - pd.Timestamp(times[j])) <= pd.Timedelta(minutes=10):
                j += 1
            end_ts = pd.Timestamp(times[j])
            dur_sec = int((end_ts - start_ts).total_seconds())
            records.append(
                {
                    "Turbine": turb,
                    "Category": "State",
                    "Event": "",
                    "Event text": "System NOT OK (Lifetime Counter Sabit)",
                    "Time from": start_ts,
                    "Time to": end_ts,
                    "Duration": f"{dur_sec // 3600:02d}:{(dur_sec % 3600) // 60:02d}:{dur_sec % 60:02d}",
                }
            )
            i = j + 1

    return pd.DataFrame(records, columns=cols)
