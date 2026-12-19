# -*- coding: utf-8 -*-
"""
İşlem Kaydı Servisi (Operation Log Service)
===========================================
`data/islem_kayitlari.json` dosyasını güvenli ve önbellekli okuyarak
müdahale tarihlerini (Power Curve Öncesi/Sonrası) ve kapanış istatistiklerini
(Aksiyon Performans / SLA ekranı) servis katmanında sunar.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional

from infrastructure.cache import safe_cache_data

logger = logging.getLogger(__name__)


def get_operations_file() -> str:
    """`islem_kayitlari.json` dosyasının kanonik yolunu döndürür."""
    try:
        from config.data_paths import oku_ortak as _dp_ortak_op
        return str(_dp_ortak_op("islem_kayitlari.json"))
    except Exception:
        return os.path.join(
            os.path.dirname(os.path.dirname(__file__)), "data", "islem_kayitlari.json"
        )


@safe_cache_data(show_spinner=False, max_entries=4)
def _load_operations_cached(logs_file: str, file_mtime: float) -> List[Dict[str, Any]]:
    del file_mtime
    with open(logs_file, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, list) else []


def load_operation_logs(
    plant_name: Optional[str] = None,
    logs_file: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """İşlem kayıtlarını okur; `plant_name` verilirse yalnızca ilgili santrali döndürür."""
    path = logs_file or get_operations_file()
    if not path or not os.path.exists(path):
        return []
    try:
        mtime = os.path.getmtime(path)
        rows = [dict(item) for item in _load_operations_cached(path, mtime)]
    except Exception as ex:
        logger.warning("İşlem kayıtları okunamadı (%s): %s", path, ex)
        return []

    if plant_name and str(plant_name).strip() not in ("", "Tümü", "Tüm Santraller"):
        target = str(plant_name).strip().lower()
        rows = [r for r in rows if str(r.get("santral", "")).strip().lower() == target]
    return rows


def _parse_op_datetime(raw: Any) -> Optional[datetime.datetime]:
    """`YYYY-MM-DD HH:MM`, `DD.MM.YYYY HH:MM` veya ISO tarih metnini datetime'a çevirir."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%d.%m.%Y %H:%M:%S",
        "%d.%m.%Y %H:%M",
        "%d.%m.%Y",
    ):
        try:
            return datetime.datetime.strptime(s, fmt)
        except ValueError:
            continue
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return None


def _matches_turbine(record: Dict[str, Any], turbine: str) -> bool:
    """Kaydın verilen türbine (örn. WTG05) ait olup olmadığını kontrol eder."""
    if not turbine:
        return True
    t_norm = str(turbine).strip().upper()
    rec_turb = str(record.get("turbin", "") or "").strip().upper()
    if rec_turb:
        return rec_turb == t_norm
    haystack = f"{record.get('sistem', '')} {record.get('aciklama', '')}".upper()
    return bool(re.search(rf"\b{re.escape(t_norm)}\b", haystack))


def get_turbine_interventions(
    plant_name: str,
    turbine: Optional[str] = None,
    logs_file: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Power Curve Öncesi/Sonrası karşılaştırması için tarihli işlem kayıtlarını döndürür.
    Türbin eşleşen kayıtlar önce, genel santral kayıtları sonra (yeniden eskiye) sıralanır.
    """
    rows = load_operation_logs(plant_name=plant_name, logs_file=logs_file)
    matched: List[Dict[str, Any]] = []
    plant_wide: List[Dict[str, Any]] = []

    for r in rows:
        dt = (
            _parse_op_datetime(r.get("kapanis_tarihi"))
            or _parse_op_datetime(r.get("bitis_tarihi"))
            or _parse_op_datetime(r.get("baslangic_tarihi"))
        )
        if dt is None:
            continue
        op_id = r.get("id", "")
        olay = str(r.get("olay", "") or "").strip()
        sistem = str(r.get("sistem", "") or "").strip()
        aciklama = str(r.get("aciklama", "") or "").strip()
        durum = str(r.get("durum", "") or "").strip()
        rec_turb = str(r.get("turbin", "") or "").strip()
        date_str = dt.strftime("%Y-%m-%d")

        short_desc = aciklama[:55] + ("…" if len(aciklama) > 55 else "")
        parts = [date_str]
        if op_id != "":
            parts.append(f"#{op_id}")
        if sistem:
            parts.append(sistem)
        if olay:
            parts.append(f"({olay})")
        if short_desc:
            parts.append(f"— {short_desc}")
        label = " ".join(parts)

        item = {
            "id": op_id,
            "date": dt.date(),
            "datetime": dt,
            "label": label,
            "note": f"İşlem #{op_id} · {sistem} ({olay}): {aciklama}".strip(": "),
            "status": durum,
            "olay": olay,
            "sistem": sistem,
            "turbin": rec_turb,
            "turbine_matched": bool(turbine and _matches_turbine(r, turbine)),
        }
        if turbine and item["turbine_matched"]:
            matched.append(item)
        elif not turbine or not rec_turb:
            plant_wide.append(item)

    matched.sort(key=lambda x: x["datetime"], reverse=True)
    plant_wide.sort(key=lambda x: x["datetime"], reverse=True)
    return matched + plant_wide


_CLOSED_OP_STATUS_MARKERS = ("Pasif", "Tamamlandı", "Kapandı", "Kapatıldı", "Çözüldü")


def _is_closed_operation_status(status: Any) -> bool:
    """İşlem kaydı durumunun kapalı sayılıp sayılmadığı (büyük/küçük harf duyarsız)."""
    s = str(status or "").strip().lower()
    return any(k.lower() in s for k in _CLOSED_OP_STATUS_MARKERS)


def summarize_operation_closure_stats(
    plant_name: Optional[str] = None,
    logs_file: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Aksiyon Performans / SLA sekmesi için Saha İşlem Kayıtlarının
    aktif/tamamlanan sayılarını ve ortalama kapanış süresini (gün) özetler.
    """
    rows = load_operation_logs(plant_name=plant_name, logs_file=logs_file)
    total = len(rows)
    active_count = 0
    closed_count = 0
    closure_days: List[float] = []

    for r in rows:
        durum = str(r.get("durum", "") or "")
        is_closed = _is_closed_operation_status(durum) or ("🟢" in durum)
        if is_closed:
            closed_count += 1
        else:
            active_count += 1

        dt_start = _parse_op_datetime(r.get("baslangic_tarihi"))
        dt_end = _parse_op_datetime(r.get("kapanis_tarihi")) or _parse_op_datetime(r.get("bitis_tarihi"))
        if is_closed and dt_start and dt_end and dt_end >= dt_start:
            closure_days.append((dt_end - dt_start).total_seconds() / 86400.0)

    avg_days = round(sum(closure_days) / len(closure_days), 1) if closure_days else 0.0
    return {
        "total": total,
        "active": active_count,
        "closed": closed_count,
        "avg_closure_days": avg_days,
        "measured_closures": len(closure_days),
    }


def save_operation_logs(data: List[Dict[str, Any]], logs_file: Optional[str] = None) -> bool:
    """İşlem kayıtlarını atomik olarak yazar ve önbelleği temizler."""
    path = logs_file or get_operations_file()
    from utils.file_lock import atomic_write_json
    atomic_write_json(path, data)
    _load_operations_cached.clear()
    return True


def sync_linked_records_on_create(
    new_op_id: str,
    plant_id: str,
    start_ts: Any,
    notes: str,
    user_name: str,
    is_major_damage: bool = False,
    maj_turbine: Optional[str] = None,
    final_maj_comp: str = "",
    maj_event_type: str = "Tam Duruş",
    maj_action_type: str = "",
    maj_power_limit_kw: Optional[float] = None,
    manual_kwh_val: Optional[float] = None,
    is_substation_sync: bool = False,
    sub_volt: str = "154 kV",
    sub_cat: str = "",
    sub_planned: str = "",
) -> Dict[str, Optional[int]]:
    """Yeni işlem kaydı açılışında bağlı Majör Duruş veya Şalt Arıza kaydını oluşturur."""
    import pandas as pd

    linked_major_id = None
    linked_sub_id = None
    if is_major_damage:
        from repositories.major_downtime_repo import upsert_major_downtime
        from services.major_downtime_service import compute_major_downtime_loss

        s_ts = pd.Timestamp(start_ts)
        now_ts = pd.Timestamp(datetime.datetime.now()).floor("min")
        calc_end = now_ts if now_ts > s_ts else (s_ts + pd.Timedelta(minutes=10))
        p_lim = maj_power_limit_kw if maj_event_type != "Tam Duruş" else None
        calc_res = compute_major_downtime_loss(plant_id, str(maj_turbine), s_ts, calc_end, power_limit_kw=p_lim, allow_remote_fetch=True)
        linked_major_id = upsert_major_downtime({
            "plant_id": plant_id,
            "turbine": str(maj_turbine),
            "component": final_maj_comp,
            "category": "Majör Komponent Hasarı",
            "event_type": maj_event_type,
            "action_type": maj_action_type,
            "power_limit_kw": p_lim,
            "damage_reason": notes,
            "start_ts": s_ts.strftime("%Y-%m-%d %H:%M:%S"),
            "end_ts": None,
            "is_ongoing": True,
            "manual_lost_kwh": manual_kwh_val,
            "computed_lost_kwh": calc_res["lost_kwh"],
            "loss_source": "Manuel Giriş" if manual_kwh_val is not None else calc_res["source"],
            "notes": f"İşlem Kaydı #{new_op_id} üzerinden oluşturuldu.",
            "status": "Aktif",
            "created_by": str(user_name),
        })
    if is_substation_sync:
        from repositories.substation_outage_repo import upsert_substation_outage

        s_ts = pd.Timestamp(start_ts)
        linked_sub_id = upsert_substation_outage({
            "plant_id": plant_id,
            "voltage_level": sub_volt,
            "event_category": sub_cat,
            "planned_type": sub_planned,
            "status": "Aktif",
            "start_ts": s_ts.strftime("%Y-%m-%d %H:%M:%S"),
            "end_ts": None,
            "is_ongoing": True,
            "description": notes,
            "action_taken": "",
            "source": f"İşlem Kaydı #{new_op_id}",
            "islem_kaydi_id": new_op_id,
            "created_by": str(user_name),
        })
    return {"major_downtime_id": linked_major_id, "substation_outage_id": linked_sub_id}


def sync_linked_records_on_update(
    target_op: Dict[str, Any],
    new_status: str,
    action_solution_text: str,
) -> bool:
    """İşlem kaydı güncellendiğinde bağlı Majör Duruş ve Şalt kayıtlarını senkronize eder.
    Dönüş: `df_event` önbelleğinin temizlenmesi gerekiyorsa True."""
    import pandas as pd

    invalidate_event = False
    is_done = _is_closed_operation_status(new_status)
    linked_mid = target_op.get("major_downtime_id")
    linked_sid = target_op.get("substation_outage_id")

    if linked_mid:
        try:
            from repositories.major_downtime_repo import get_major_downtime, upsert_major_downtime
            from services.major_downtime_service import compute_major_downtime_loss

            mrec = get_major_downtime(int(linked_mid))
            if mrec:
                s_ts_m = pd.to_datetime(mrec["start_ts"])
                p_lim_m = mrec.get("power_limit_kw")
                is_der_m = str(mrec.get("event_type") or "Tam Duruş") != "Tam Duruş"
                if is_done:
                    e_ts_m = pd.to_datetime(target_op.get("bitis_tarihi"), errors="coerce")
                    if pd.isna(e_ts_m) or e_ts_m <= s_ts_m:
                        e_ts_m = pd.Timestamp(datetime.datetime.now()).floor("min")
                    mrec["end_ts"] = e_ts_m.strftime("%Y-%m-%d %H:%M:%S")
                    mrec["is_ongoing"] = False
                    mrec["status"] = "Tamamlandı"
                    if action_solution_text and action_solution_text.strip():
                        prev_n = str(mrec.get("notes") or "").strip()
                        mrec["notes"] = (prev_n + "\n" if prev_n else "") + f"Çözüm: {action_solution_text.strip()}"
                    calc_c = compute_major_downtime_loss(
                        mrec["plant_id"], mrec["turbine"], s_ts_m, e_ts_m,
                        power_limit_kw=float(p_lim_m) if (is_der_m and p_lim_m is not None and pd.notna(p_lim_m)) else None,
                        allow_remote_fetch=True,
                    )
                    mrec["computed_lost_kwh"] = calc_c["lost_kwh"]
                    if mrec.get("manual_lost_kwh") is None or pd.isna(mrec.get("manual_lost_kwh")):
                        mrec["loss_source"] = calc_c["source"]
                else:
                    mrec["end_ts"] = None
                    mrec["is_ongoing"] = True
                    mrec["status"] = "Aktif"
                upsert_major_downtime(mrec)
                invalidate_event = True
        except Exception as exc:
            logger.warning("Bağlı majör duruş senkronize edilemedi: %s", exc)

    if linked_sid:
        try:
            from repositories.substation_outage_repo import get_substation_outage, upsert_substation_outage

            srec = get_substation_outage(int(linked_sid))
            if srec:
                if is_done:
                    e_ts_s = pd.to_datetime(target_op.get("bitis_tarihi"), errors="coerce")
                    if pd.isna(e_ts_s):
                        e_ts_s = pd.Timestamp(datetime.datetime.now()).floor("min")
                    srec["end_ts"] = e_ts_s.strftime("%Y-%m-%d %H:%M:%S")
                    srec["is_ongoing"] = False
                    srec["status"] = "Tamamlandı"
                    srec["action_taken"] = action_solution_text.strip() if action_solution_text else ""
                else:
                    srec["end_ts"] = None
                    srec["is_ongoing"] = True
                    srec["status"] = "Aktif"
                upsert_substation_outage(srec)
        except Exception as exc:
            logger.warning("Bağlı şalt kaydı senkronize edilemedi: %s", exc)

    return invalidate_event
