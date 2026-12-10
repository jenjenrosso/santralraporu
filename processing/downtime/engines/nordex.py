"""
Nordex WindSCADA Duruş Elleçleme Motoru (Pelit RES referanslı).
- Ham alarm logundan ('Ham data' sekmesi veya ilk sekme) çift kayıtları tekilleştirir.
- FM0 ('WTG System ok') OFF -> ON geçişleri arasındaki duruş pencerelerini kurar.
- FM0 OFF ile aynı anda veya hemen öncesinde (<=10 sn) düşen ilk FE*/FM* alarmını
  kök neden olarak seçer; pencere içindeki diğer alarmları ve sınır FM0 satırlarını eler.
- Excel'de 'Alarm List' sekmesi varsa kategori sözlüğünü oradan günceller, yoksa
  yerleşik Nordex kategori sözlüğünü (FE*/FM* eşdeğerliğiyle) uygular.
"""

import io
import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from loaders.event_processor import normalize_turbine_code
from loaders.metadata_loader import load_turbine_metadata
from processing.downtime.base import (
    EngineResult,
    InputSpec,
    TurbineOwnershipError,
    validate_turbine_ownership,
)

REQUIRED_COLUMNS: List[str] = ["index", "date", "name", "message", "status"]

# Pelit Ekim-2026 'Alarm List' sekmesinden türetilen temel Nordex kategori sözlüğü.
NORDEX_ALARM_CATEGORIES: Dict[str, str] = {
    "FM615": "TEİAŞ Kaynaklı Duruşlar (YAT Talimatı)",
    "FE615": "TEİAŞ Kaynaklı Duruşlar (YAT Talimatı)",
    "FM1003": "Türbin Operasyonel Kaynaklı Duruş",
    "FE1003": "Türbin Operasyonel Kaynaklı Duruş",
    "FE404": "Türbin Operasyonel Kaynaklı Duruş",
    "FM404": "Türbin Operasyonel Kaynaklı Duruş",
    "FM1577": "Türbin Arıza",
    "FM208": "Türbin Arıza",
    "FM299": "Türbin Arıza",
    "FM1836": "Buzlanma Kaynaklı Duruşlar",
    "FM1838": "Buzlanma Kaynaklı Duruşlar",
    "FM608": "Buzlanma Kaynaklı Duruşlar",
    "FM10002": "Buzlanma Kaynaklı Duruşlar",
    "FM505": "Buzlanma Kaynaklı Duruşlar",
    "FE411": "High Wind Speed, Extreme Yaw and Tower Acceleration",
    "FM411": "High Wind Speed, Extreme Yaw and Tower Acceleration",
    "FE542": "High Wind Speed, Extreme Yaw and Tower Acceleration",
    "FM602": "High Wind Speed, Extreme Yaw and Tower Acceleration",
    "FM1002": "Düşük rüzgar",
    "FE332": "Şalt sahası/Nakil hattı kaynaklı duruşlar",
    "FM332": "Türbin arıza kaynaklı kısa duruş",
    "FM6": "Manuel Duruş (HMI Manual Stop)",
    "FE6": "Manuel Duruş (HMI Manual Stop)",
    "FM826": "Türbin arıza kaynaklı kısa duruş",
    "FE826": "Türbin arıza kaynaklı kısa duruş",
    "FM1209": "Türbin arıza kaynaklı kısa duruş",
    "FE1209": "Türbin arıza kaynaklı kısa duruş",
    "FM1203": "Türbin arıza kaynaklı kısa duruş",
    "FE1203": "Türbin arıza kaynaklı kısa duruş",
    "FM1201": "Türbin arıza kaynaklı kısa duruş",
    "FE1201": "Türbin arıza kaynaklı kısa duruş",
    "FM1208": "Türbin arıza kaynaklı kısa duruş",
    "FE1208": "Türbin arıza kaynaklı kısa duruş",
    "FM10565": "Türbin arıza kaynaklı kısa duruş",
    "FE10565": "Türbin arıza kaynaklı kısa duruş",
    "FM1530": "Türbin arıza kaynaklı kısa duruş",
    "FM844": "Türbin arıza kaynaklı kısa duruş",
    "FM846": "Türbin arıza kaynaklı kısa duruş",
    "FM1403": "Türbin arıza kaynaklı kısa duruş",
    "FM5246": "Türbin arıza kaynaklı kısa duruş",
    "FM1760": "Türbin arıza kaynaklı kısa duruş",
    "FE1760": "Türbin arıza kaynaklı kısa duruş",
    "FM1214": "Türbin arıza kaynaklı kısa duruş",
    "FE824": "Türbin arıza kaynaklı kısa duruş",
    "FE5080": "Türbin arıza kaynaklı kısa duruş",
    "FE1090": "Türbin arıza kaynaklı kısa duruş",
    "FE5028": "Türbin arıza kaynaklı kısa duruş",
    "FE1116": "Türbin arıza kaynaklı kısa duruş",
    "FE300": "Türbin arıza kaynaklı kısa duruş",
    "FE1980": "Türbin arıza kaynaklı kısa duruş",
    "FE104": "Türbin arıza kaynaklı kısa duruş",
    "FE8": "Türbin arıza kaynaklı kısa duruş",
    "FE386": "Türbin arıza kaynaklı kısa duruş",
    "FE5029": "Türbin arıza kaynaklı kısa duruş",
    "FE2006": "Türbin arıza kaynaklı kısa duruş",
    "FE255": "Türbin arıza kaynaklı kısa duruş",
    "FE1404": "Türbin arıza kaynaklı kısa duruş",
    "FE1824": "Türbin arıza kaynaklı kısa duruş",
    "FE165": "Türbin arıza kaynaklı kısa duruş",
    "FE504": "Türbin arıza kaynaklı kısa duruş",
    "FE1084": "Türbin arıza kaynaklı kısa duruş",
    "FE5265": "Türbin arıza kaynaklı kısa duruş",
    "FE5222": "Türbin arıza kaynaklı kısa duruş",
    "FE1082": "Türbin arıza kaynaklı kısa duruş",
    "FE1083": "Türbin arıza kaynaklı kısa duruş",
    "FE110": "Türbin arıza kaynaklı kısa duruş",
    "FE208": "Türbin arıza kaynaklı kısa duruş",
    "FE1632": "Buzlanma Kaynaklı Duruşlar",
    "FM1632": "Buzlanma Kaynaklı Duruşlar",
    "FE400": "High Wind Speed, Extreme Yaw and Tower Acceleration",
    "FM400": "High Wind Speed, Extreme Yaw and Tower Acceleration",
    "FE1865": "High Wind Speed, Extreme Yaw and Tower Acceleration",
    "FM1865": "High Wind Speed, Extreme Yaw and Tower Acceleration",
    "FE3": "Şalt sahası/Nakil hattı kaynaklı duruşlar",
    "FM3": "Şalt sahası/Nakil hattı kaynaklı duruşlar",
    "FE7": "Manuel Duruş (HMI Manual Stop)",
    "FM7": "Manuel Duruş (HMI Manual Stop)",
}


def _build_serial_to_wtg_map(plant_name: Optional[str]) -> Dict[str, str]:
    """turbine_metadata.json içindeki serial_number -> WTGxx eşleşme haritasını kurar."""
    if not plant_name:
        return {}
    meta = load_turbine_metadata()
    plant_meta = meta.get(plant_name, {}) if isinstance(meta, dict) else {}
    serial_map: Dict[str, str] = {}
    for t_code, info in plant_meta.items():
        if not isinstance(info, dict):
            continue
        ser_raw = str(info.get("serial_number", "") or "").strip()
        ser_clean = re.sub(r"\.0+$", "", ser_raw)
        if not ser_clean or ser_clean.lower() == "nan":
            continue
        wtg_code = normalize_turbine_code(info.get("designation") or t_code)
        serial_map[ser_clean] = wtg_code
    return serial_map


def normalize_nordex_turbine(val: Any, serial_map: Optional[Dict[str, str]] = None) -> str:
    """
    Nordex türbin kodunu ('14WEA94989', '01/94976 N163d', '94469') önce
    turbine_metadata.json'daki serial_number üzerinden WTGxx'e çevirir;
    seri no eşleşmezse başlangıç numarasına (01..14 -> WTG01..WTG14) düşer.
    """
    raw = str(val or "").strip().upper()
    if serial_map:
        # 1) Doğrudan seri no ise (örn. '94989')
        raw_clean = re.sub(r"\.0+$", "", raw)
        if raw_clean in serial_map:
            return serial_map[raw_clean]
        # 2) '14WEA94989' veya '01/94976 N163d' içindeki seri numarayı ara
        m_ser = re.match(r"^\d{1,2}\s*(?:WEA|/)\s*(\d+)", raw)
        if m_ser and m_ser.group(1) in serial_map:
            return serial_map[m_ser.group(1)]

    m_wea = re.match(r"^(\d{1,2})\s*(?:WEA|/)\s*\d+", raw)
    if m_wea:
        return f"WTG{int(m_wea.group(1)):02d}"
    return normalize_turbine_code(raw)


def _format_duration_hhmmss(t_from: Any, t_to: Any) -> str:
    """İki zaman damgası arasındaki süreyi HH:MM:SS metnine çevirir."""
    if pd.isna(t_from) or pd.isna(t_to):
        return ""
    secs = max(0, int((pd.Timestamp(t_to) - pd.Timestamp(t_from)).total_seconds()))
    return f"{secs // 3600:02d}:{(secs % 3600) // 60:02d}:{secs % 60:02d}"


_MANUAL_STOP_CODES = frozenset({"FM6", "FE6", "FM7", "FE7"})


def _is_real_fault_code(code: str, custom_map: Optional[Dict[str, str]] = None) -> bool:
    """Tam-dönem duruş kanıtı sayılabilecek gerçek arıza kodu mu?

    Manuel duruş kodları (FM6/FE6/FM7/FE7) bilerek hariçtir: yalnızca manuel
    stop alarmıyla tüm döneme duruş uydurulmaz (sabunlama yasağı).
    Bilinmeyen FE* kodları arıza ailesinden sayılır; FM* için kategori
    eşleşmesi aranır.
    """
    c = str(code or "").strip().upper()
    if not c or c in _MANUAL_STOP_CODES:
        return False
    merged = {**NORDEX_ALARM_CATEGORIES, **(custom_map or {})}
    if c in merged:
        return True
    return c.startswith("FE")


def _resolve_category(code: str, custom_map: Optional[Dict[str, str]] = None) -> str:
    c = str(code or "").strip().upper()
    merged = {**NORDEX_ALARM_CATEGORIES, **(custom_map or {})}
    if c in merged and merged[c] not in ("", "0", "nan", "None"):
        return merged[c]
    # FE* <-> FM* eşdeğer kodu dene
    alt = ("FM" + c[2:]) if c.startswith("FE") else (("FE" + c[2:]) if c.startswith("FM") else "")
    if alt and alt in merged and merged[alt] not in ("", "0", "nan", "None"):
        return merged[alt]
    if c in ("FE6", "FM6"):
        return "Manuel Duruş (HMI Manual Stop)"
    if c == "FM0":
        return "Sistem Durumu (Sebep Kodu Yok)"
    return "Türbin Arıza / Diğer"


def _is_excel_bytes(raw_bytes: bytes) -> bool:
    """ZIP (.xlsx) veya OLE2 (.xls) sihirli baytlarindan Excel dosyasini tanir."""
    return raw_bytes.startswith(b"PK\x03\x04") or raw_bytes.startswith(b"\xd0\xcf\x11\xe0")


def _extract_csv_turbine_id(first_line: str, filename: str = "") -> str:
    """'Alarm Log;01WEA94976;Generated ...' satirindan veya dosya adindan turbin kodunu cikarir."""
    parts = [p.strip().strip('"').strip("'") for p in str(first_line or "").split(";")]
    for p in parts:
        if re.match(r"^\d{1,2}\s*(?:WEA|/)\s*\d+", p, re.IGNORECASE) or re.match(r"^(?:WTG|T)\d+$", p, re.IGNORECASE):
            return p
    if filename:
        stem = re.sub(r"\.[^.]+$", "", filename.replace("\\", "/").split("/")[-1]).strip()
        if stem:
            return stem
    return ""


def read_nordex_alarm_csv(raw_bytes: bytes, filename: str = "") -> pd.DataFrame:
    """Turbin bazli Nordex CSV alarm logunu (; ayracli, HH:MM:SS:mmm) kanonik ham formata cevirir."""
    text: Optional[str] = None
    for enc in ("utf-8-sig", "cp1254", "latin-1"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw_bytes.decode("utf-8", errors="replace")

    lines = text.splitlines()
    if not lines:
        return pd.DataFrame(columns=REQUIRED_COLUMNS)

    first_line = lines[0]
    first_low = first_line.lower()
    has_header_on_row0 = all(req in first_low for req in ("date", "name", "status"))
    skiprows = 0 if has_header_on_row0 else 1
    turb_hint = "" if has_header_on_row0 else _extract_csv_turbine_id(first_line, filename)

    df = pd.read_csv(io.StringIO(text), sep=";", skiprows=skiprows, dtype=str)
    df = df.dropna(how="all").copy()
    col_map = {str(c).strip().lower(): c for c in df.columns}
    missing = [req for req in ("date", "name", "message", "status") if req not in col_map]
    if missing:
        raise ValueError(f"Nordex CSV ({filename or 'dosya'}) eksik sütunlar: {', '.join(missing)}")

    rename_map = {col_map[k]: k for k in ("index", "date", "time", "name", "message", "status") if k in col_map}
    df = df.rename(columns=rename_map)

    if turb_hint:
        df["index"] = turb_hint
    elif "index" not in df.columns:
        df["index"] = _extract_csv_turbine_id("", filename)

    if "time" in df.columns:
        t_clean = df["time"].fillna("").astype(str).str.strip().str.replace(r":(\d{3})$", r".\1", regex=True)
        dt_str = df["date"].fillna("").astype(str).str.strip() + " " + t_clean
    else:
        dt_str = df["date"].fillna("").astype(str).str.strip()
    df["date"] = pd.to_datetime(dt_str.str.strip(), dayfirst=True, errors="coerce")

    df = df.dropna(subset=["date", "index", "name"]).copy()
    df["index"] = df["index"].astype(str).str.strip()
    df["name"] = df["name"].astype(str).str.strip().str.upper()
    df["status"] = df["status"].astype(str).str.strip().str.upper()
    df["message"] = df["message"].fillna("").astype(str).str.strip()

    return df.drop_duplicates(subset=["index", "date", "name", "status"], keep="first").reset_index(drop=True)


def read_nordex_alarm_excel(raw_bytes: bytes) -> Tuple[pd.DataFrame, Dict[str, str]]:
    """
    Nordex ham alarm Excel dosyasını ('Ham data' sekmesi öncelikli) ve varsa
    'Alarm List' kategori sözlüğünü okur, çift kayıtları tekilleştirir.
    """
    xl = pd.ExcelFile(io.BytesIO(raw_bytes))
    target_sheet = "Ham data" if "Ham data" in xl.sheet_names else xl.sheet_names[0]
    df = pd.read_excel(xl, sheet_name=target_sheet)
    df = df.dropna(how="all").copy()

    col_map = {str(c).strip().lower(): c for c in df.columns}
    missing = [req for req in REQUIRED_COLUMNS if req not in col_map]
    if missing:
        raise ValueError(f"Nordex Ham Data eksik sütunlar: {', '.join(missing)}")

    df = df.rename(columns={col_map[req]: req for req in REQUIRED_COLUMNS})
    if not pd.api.types.is_datetime64_any_dtype(df["date"]):
        s_date = df["date"].astype(str).str.strip()
        is_iso = s_date.str.match(r"^\d{4}-\d{2}-\d{2}")
        parsed = pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns]")
        if is_iso.any():
            parsed.loc[is_iso] = pd.to_datetime(s_date.loc[is_iso], errors="coerce")
        if (~is_iso).any():
            parsed.loc[~is_iso] = pd.to_datetime(s_date.loc[~is_iso], dayfirst=True, errors="coerce")
        df["date"] = parsed
    df = df.dropna(subset=["date", "index", "name"]).copy()

    df["index"] = df["index"].astype(str).str.strip()
    df["name"] = df["name"].astype(str).str.strip().str.upper()
    df["status"] = df["status"].astype(str).str.strip().str.upper()
    df["message"] = df["message"].fillna("").astype(str).str.strip()

    # Çift kayıtları tekilleştir (aynı türbin, zaman, kod, durum)
    df = df.drop_duplicates(subset=["index", "date", "name", "status"], keep="first").reset_index(drop=True)

    custom_cats: Dict[str, str] = {}
    if "Alarm List" in xl.sheet_names:
        df_al = pd.read_excel(xl, sheet_name="Alarm List")
        al_cols = {str(c).strip().lower(): c for c in df_al.columns}
        code_c = al_cols.get("code")
        cat_c = al_cols.get("katagori") or al_cols.get("kategori") or al_cols.get("category")
        if code_c and cat_c:
            for code_v, cat_v in zip(df_al[code_c], df_al[cat_c]):
                cs = str(code_v or "").strip().upper()
                ks = str(cat_v or "").strip()
                if cs and ks and ks not in ("0", "nan", "None"):
                    custom_cats[cs] = ks

    return df, custom_cats


def process_nordex_downtimes(
    df_raw: pd.DataFrame,
    custom_categories: Optional[Dict[str, str]] = None,
    pre_trigger_window_seconds: int = 10,
    plant_name: Optional[str] = None,
    report_start: Optional[pd.Timestamp] = None,
    report_end: Optional[pd.Timestamp] = None,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """
    FM0 ('WTG System ok') OFF -> ON pencereleri kurarak her duruş için ilk tetikleyici
    FE*/FM* alarmını kök neden olarak seçer.
    """
    if df_raw is None or df_raw.empty:
        return pd.DataFrame(), {"raw_rows": 0, "windows_total": 0, "fm0_only_windows": 0}

    serial_map = _build_serial_to_wtg_map(plant_name)
    df = df_raw.copy()
    df["_norm_turb"] = df["index"].apply(lambda x: normalize_nordex_turbine(x, serial_map=serial_map))
    min_ts = df["date"].min()
    max_ts = df["date"].max()
    if report_start is None:
        if pd.notna(min_ts):
            report_start = (
                min_ts.replace(hour=0, minute=0, second=0, microsecond=0)
                if min_ts.day == 1
                else min_ts
            )
        else:
            report_start = pd.NaT

    if report_end is None:
        if pd.notna(max_ts):
            month_end = (max_ts + pd.offsets.MonthBegin(1)).normalize() - pd.Timedelta(seconds=1)
            is_completed_month_tail = (month_end < pd.Timestamp.now()) and ((month_end - max_ts).total_seconds() <= 48 * 3600)
            report_end = month_end if is_completed_month_tail else max_ts
        else:
            report_end = pd.NaT

    # Sıralama: önce tarih, aynı saniyede FM0 OFF -> alarmlar -> FM0 ON
    df["_order_rank"] = 1
    df.loc[(df["name"] == "FM0") & (df["status"] == "OFF"), "_order_rank"] = 0
    df.loc[(df["name"] == "FM0") & (df["status"] == "ON"), "_order_rank"] = 2

    records: List[Dict[str, Any]] = []
    fm0_only_count = 0
    full_period_outage_turbines: List[str] = []

    for turb, grp in df.groupby("_norm_turb", sort=True):
        g = grp.sort_values(["date", "_order_rank"], kind="mergesort").reset_index(drop=True)

        open_win: Optional[Dict[str, Any]] = None
        last_closed_end: Optional[pd.Timestamp] = None
        recent_alarms: List[Tuple[pd.Timestamp, str, str]] = []
        saw_fm0 = False
        all_alarms: List[Tuple[pd.Timestamp, str, str]] = []

        for row in g.itertuples(index=False):
            ts: pd.Timestamp = row.date
            code: str = row.name
            msg: str = row.message
            st_val: str = row.status
            if code == "FM0":
                saw_fm0 = True

            if code == "FM0" and st_val == "OFF":
                if open_win is not None:
                    # Önceki FM0 OFF kapanmadan yeni FM0 OFF geldiyse aynı pencere devam ediyor sayılır
                    continue

                # FM0 OFF'tan hemen önce (<= pre_trigger_window_seconds) düşen tetikleyici var mı?
                trigger_ts = ts
                trigger_code = ""
                trigger_msg = ""
                cutoff = ts - pd.Timedelta(seconds=pre_trigger_window_seconds)
                valid_pre = [
                    a for a in recent_alarms
                    if a[0] >= cutoff and (last_closed_end is None or a[0] >= last_closed_end)
                ]
                if valid_pre:
                    trigger_ts, trigger_code, trigger_msg = valid_pre[0]

                open_win = {
                    "Turbine": turb,
                    "Time from": trigger_ts,
                    "fm0_off_ts": ts,
                    "Event": trigger_code,
                    "Event text": trigger_msg,
                    "alarm_count": 1 if trigger_code else 0,
                }
                recent_alarms.clear()

            elif code == "FM0" and st_val == "ON":
                if open_win is None:
                    # Başlangıcı olmayan FM0 ON (yalnızca türbinde henüz hiç kapalı/açık pencere görülmemişse dönem başından başlat)
                    if last_closed_end is None and pd.notna(report_start) and ts >= report_start:
                        ev_code = recent_alarms[0][1] if recent_alarms else "FM0"
                        ev_text = recent_alarms[0][2] if recent_alarms else (msg or "WTG System ok")
                        cat = _resolve_category(ev_code, custom_categories) if ev_code != "FM0" else "Sistem Durumu (Başlangıcı Eksik)"
                        records.append(
                            {
                                "Turbine": turb,
                                "Category": cat,
                                "Event": ev_code,
                                "Event text": ev_text,
                                "Time from": report_start,
                                "Time to": ts,
                                "Duration": _format_duration_hhmmss(report_start, ts),
                                "Lost kWh": 0.0,
                                "open_at_start": True,
                                "open_at_end": False,
                            }
                        )
                        last_closed_end = ts
                else:
                    ev_code = open_win["Event"] or "FM0"
                    ev_text = open_win["Event text"] or "WTG System ok"
                    if ev_code == "FM0":
                        fm0_only_count += 1
                    records.append(
                        {
                            "Turbine": turb,
                            "Category": _resolve_category(ev_code, custom_categories),
                            "Event": ev_code,
                            "Event text": ev_text,
                            "Time from": open_win["Time from"],
                            "Time to": ts,
                            "Duration": _format_duration_hhmmss(open_win["Time from"], ts),
                            "Lost kWh": 0.0,
                            "open_at_start": False,
                            "open_at_end": False,
                        }
                    )
                    last_closed_end = ts
                    open_win = None
                recent_alarms.clear()

            else:
                # FE* / FM* alarm kaydı (kök neden veya kaskad)
                all_alarms.append((ts, code, msg or code))
                if open_win is not None:
                    if not open_win["Event"]:
                        open_win["Event"] = code
                        open_win["Event text"] = msg or code
                    open_win["alarm_count"] += 1
                else:
                    recent_alarms.append((ts, code, msg or code))
                    if len(recent_alarms) > 20:
                        recent_alarms = recent_alarms[-20:]

        # Dosya sonunda kapanmamış açık pencere kaldıysa dosyanın son zaman damgasına (report_end) kadar kapat
        if open_win is not None:
            ev_code = open_win["Event"] or "FM0"
            ev_text = open_win["Event text"] or "WTG System ok"
            end_ts = report_end if (pd.notna(report_end) and report_end >= open_win["Time from"]) else open_win["Time from"]
            records.append(
                {
                    "Turbine": turb,
                    "Category": _resolve_category(ev_code, custom_categories),
                    "Event": ev_code,
                    "Event text": ev_text,
                    "Time from": open_win["Time from"],
                    "Time to": end_ts,
                    "Duration": _format_duration_hhmmss(open_win["Time from"], end_ts),
                    "Lost kWh": 0.0,
                    "open_at_start": False,
                    "open_at_end": True,
                }
            )

        # Tam-dönem 0-FM0 kör noktası koruması: türbinde hiç FM0 kaydı yoksa ve
        # gerçek bir arıza alarmı varsa, tüm dönemi tek duruş say (sessiz kayıp olmasın).
        # Alarmı olmayan veya yalnızca tanımsız/manuel kayıtlı türbine ASLA duruş uydurulmaz.
        if open_win is None and last_closed_end is None and not saw_fm0:
            if pd.notna(report_start) and pd.notna(report_end) and report_end > report_start:
                _fault_alarms = [
                    (a_ts, a_code, a_msg) for (a_ts, a_code, a_msg) in all_alarms
                    if _is_real_fault_code(a_code, custom_categories) and pd.notna(a_ts)
                ]
                if _fault_alarms:
                    _fault_alarms.sort(key=lambda a: a[0])
                    ev_ts, ev_code, ev_msg = _fault_alarms[0]
                    records.append(
                        {
                            "Turbine": turb,
                            "Category": _resolve_category(ev_code, custom_categories),
                            "Event": ev_code,
                            "Event text": ev_msg,
                            "Time from": report_start,
                            "Time to": report_end,
                            "Duration": _format_duration_hhmmss(report_start, report_end),
                            "Lost kWh": 0.0,
                            "open_at_start": True,
                            "open_at_end": True,
                        }
                    )
                    full_period_outage_turbines.append(str(turb))

    df_out = pd.DataFrame(records)
    if not df_out.empty:
        df_out = df_out.sort_values(["Turbine", "Time from", "Time to"], na_position="last").reset_index(drop=True)

    audit_info = {
        "raw_rows": int(len(df_raw)),
        "windows_total": int(len(df_out)),
        "fm0_only_windows": int(fm0_only_count),
        "report_start": report_start,
        "report_end": report_end,
        "full_period_outage_turbines": list(full_period_outage_turbines),
    }
    return df_out, audit_info


class NordexEngine:
    """Nordex WindSCADA Ham Alarm Logu Duruş Elleçleme Motoru."""

    oem: str = "Nordex"
    version: str = "1.1.0"
    ready: bool = True

    def required_inputs(self) -> List[InputSpec]:
        return [
            InputSpec(
                key="alarm_log",
                label="Nordex Ham Alarm Logu (.xlsx / .csv — Çoklu Seçim)",
                required=True,
                file_types=("xlsx", "xls", "csv"),
                help_text="Nordex ham alarm Excel dosyasını ('Ham data') veya türbin bazlı CSV dosyalarını (çoklu seçim) yükleyin.",
                required_tags=("index", "date", "name", "message", "status"),
                recommended_tags=("oper", "group", "Alarm List"),
            ),
            InputSpec(
                key="wind_speed",
                label="10 Dakikalık Rüzgar Hızı ve Sıcaklık (.xlsx) [Opsiyonel]",
                required=False,
                file_types=("xlsx", "xls"),
                help_text="10 dakikalık rüzgar/sıcaklık dosyası (kayıp hesabı için).",
                required_tags=("Date / Tarih", "Wind / Rüzgar Hızı (m/s)"),
                recommended_tags=("Temp / Ortam Sıcaklığı (°C)",),
            ),
        ]

    def run(
        self,
        inputs: Dict[str, Any],
        plant_name: Optional[str] = None,
        **options: Any,
    ) -> EngineResult:
        raw_input = inputs.get("alarm_log")
        if not raw_input:
            raise ValueError("Nordex motoru için 'alarm_log' dosyası zorunludur.")

        items = raw_input if isinstance(raw_input, list) else [raw_input]
        frames: List[pd.DataFrame] = []
        custom_cats: Dict[str, str] = {}
        for item in items:
            if isinstance(item, tuple) and len(item) == 2:
                fname, fbytes = str(item[0] or ""), item[1]
            else:
                fname, fbytes = "", item
            if _is_excel_bytes(fbytes):
                df_part, cats_part = read_nordex_alarm_excel(fbytes)
                custom_cats.update(cats_part)
            else:
                df_part = read_nordex_alarm_csv(fbytes, filename=fname)
            if df_part is not None and not df_part.empty:
                frames.append(df_part)

        df_raw = (
            pd.concat(frames, ignore_index=True)
            .drop_duplicates(subset=["index", "date", "name", "status"], keep="first")
            .reset_index(drop=True)
            if frames
            else pd.DataFrame(columns=REQUIRED_COLUMNS)
        )
        pre_win = int(options.get("pre_trigger_window_seconds", 10))
        _opt_start = options.get("report_start")
        _opt_end = options.get("report_end")
        df_out, audit_stats = process_nordex_downtimes(
            df_raw,
            custom_categories=custom_cats,
            pre_trigger_window_seconds=pre_win,
            plant_name=plant_name,
            report_start=pd.to_datetime(_opt_start) if _opt_start is not None else None,
            report_end=pd.to_datetime(_opt_end) if _opt_end is not None else None,
        )

        if df_out.empty:
            df_empty = pd.DataFrame(
                columns=["Turbine", "Category", "Event", "Event text", "Time from", "Time to", "Duration", "Lost kWh"]
            )
            return EngineResult(
                df_events=df_empty,
                oem=self.oem,
                engine_version=self.version,
                audit={"df_raw": df_raw, **audit_stats},
                quality_warnings=["Dosyada işlenebilir FM0 (OFF/ON) duruş penceresi bulunamadı."],
            )

        if bool(options.get("validate_ownership", True)) and plant_name:
            ok, invalid, msg = validate_turbine_ownership(df_out, plant_name, self.oem)
            if not ok:
                raise TurbineOwnershipError(msg, invalid_turbines=invalid)

        warnings_list: List[str] = []
        n_unclosed = int(df_out["open_at_end"].fillna(False).sum()) if "open_at_end" in df_out.columns else int(df_out["Time to"].isna().sum())
        n_orphan_end = int(df_out["open_at_start"].fillna(False).sum()) if "open_at_start" in df_out.columns else int(df_out["Time from"].isna().sum())
        n_fm0_only = int(audit_stats.get("fm0_only_windows", 0))
        _rep_start = pd.to_datetime(audit_stats.get("report_start"), errors="coerce")
        if n_unclosed > 0:
            warnings_list.append(
                f"{n_unclosed} adet dosya sonunda kapanmamış duruş (FM0 ON yok) son zaman damgasına kadar kapatıldı."
            )
        if n_orphan_end > 0:
            _rs_txt = _rep_start.strftime("%d.%m.%Y %H:%M") if pd.notna(_rep_start) else "dönem başı"
            warnings_list.append(
                f"{n_orphan_end} adet başlangıcı önceki dönemden devreden duruş {_rs_txt} itibarıyla başlatıldı."
            )
            if pd.notna(_rep_start) and (
                _rep_start.day != 1 or (_rep_start.hour, _rep_start.minute, _rep_start.second) != (0, 0, 0)
            ):
                warnings_list.append(
                    "Dosyanın ilk kaydı ay başından sonra başladığı için önceki dönemden devreden "
                    "duruşun başı kırpılmış olabilir; santraldeki tüm türbin CSV'lerini birlikte yükleyin."
                )
        if n_fm0_only > 0:
            warnings_list.append(
                f"{n_fm0_only} adet pencerede ara alarm kodu bulunmadığı için kök neden 'FM0' olarak bırakıldı."
            )
        _full_period = audit_stats.get("full_period_outage_turbines") or []
        if _full_period:
            warnings_list.append(
                f"{len(_full_period)} türbin ({', '.join(_full_period)}) tüm dönem boyunca "
                "FM0 kaydı olmadan arıza alarmı verdiği için tam-dönem duruş olarak işlendi."
            )

        return EngineResult(
            df_events=df_out,
            oem=self.oem,
            engine_version=self.version,
            audit={"df_raw": df_raw, "custom_categories": custom_cats, **audit_stats},
            quality_warnings=warnings_list,
        )
