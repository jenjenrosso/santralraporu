# -*- coding: utf-8 -*-
"""
Aksiyon Performans Analitiği & Hatırlatma E-Posta Servisi
=========================================================
`utils/action_tracker.py` içinden mikro-refaktör ile ayrıştırılmış
SLA / MTTR performans hesaplama ve kurumsal hatırlatma e-postası motoru.
"""

from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)
_IST_TZ = ZoneInfo("Europe/Istanbul")


def _now_ist_naive() -> datetime:
    return datetime.now(_IST_TZ).replace(tzinfo=None)


def parse_action_datetime(dt_str):
    """'YYYY-MM-DD HH:MM' veya 'YYYY-MM-DD' formatındaki tarihleri datetime objesine çevirir."""
    if not dt_str or str(dt_str).strip() in ("", "Belirtilmedi", "—"):
        return None
    s = str(dt_str).strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d.%m.%Y %H:%M", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _init_agg_entry(base_fields: dict) -> dict:
    entry = dict(base_fields)
    entry.update(
        {
            "total": 0,
            "closed": 0,
            "open": 0,
            "res_days_list": [],
            "open_days_list": [],
            "sla_met_count": 0,
            "overdue_count": 0,
            "risk_mwh": 0.0,
            "saved_mwh": 0.0,
            "total_reminders": 0,
        }
    )
    return entry


def _update_agg_entry(d: dict, is_closed: bool, impact: float, reminders: int, res_days, open_age, sla_met, is_overdue: bool):
    d["total"] += 1
    d["total_reminders"] += reminders
    if is_closed:
        d["closed"] += 1
        d["saved_mwh"] += impact
        if res_days is not None:
            d["res_days_list"].append(res_days)
        if sla_met:
            d["sla_met_count"] += 1
    else:
        d["open"] += 1
        d["risk_mwh"] += impact
        if open_age is not None:
            d["open_days_list"].append(open_age)
        if is_overdue:
            d["overdue_count"] += 1


def calculate_performance_metrics(actions_list, sla_days=7):
    """
    Şirket ve kişi bazında ortalama çözülme/kapanma süresi (MTTR),
    hedef uyum oranı, açık kalma süresi ve gecikme metriklerini tek geçişte hesaplar.
    """
    now = _now_ist_naive()
    if not actions_list:
        return {
            "summary": {
                "total_actions": 0,
                "closed_actions": 0,
                "open_actions": 0,
                "global_resolution_rate": 0.0,
                "global_mttr_days": 0.0,
                "global_avg_open_days": 0.0,
                "global_sla_rate": 0.0,
                "sla_met_count": 0,
                "sla_eval_count": 0,
                "overdue_count": 0,
                "fastest_company": "—",
                "slowest_company": "—",
                "top_risk_mwh": 0.0,
            },
            "company_metrics": [],
            "person_metrics": [],
            "bottlenecks": [],
            "detailed_records": [],
        }

    company_agg = {}
    person_agg = {}
    detailed_records = []
    bottlenecks = []

    all_res_days = []
    all_open_days = []
    all_sla_met = 0
    all_closed_count = 0
    all_overdue_open = 0
    total_open_risk_mwh = 0.0

    for act in actions_list:
        comp = act.get("target_company", "Diğer")
        pers = act.get("target_person", "Belirtilmedi")
        status = act.get("status", "Açık")
        is_closed = ("Çözüldü" in status or "Kapatıldı" in status)

        c_dt = parse_action_datetime(act.get("created_at")) or now
        cls_dt = parse_action_datetime(act.get("closure_date")) if is_closed else None

        impact = float(act.get("impact_mwh", 0.0) or 0.0)
        reminders = int(act.get("reminder_count", 0) or 0)

        if is_closed and cls_dt:
            res_days = max(0.1, round((cls_dt - c_dt).total_seconds() / 86400.0, 1))
            open_age = None
            sla_met = res_days <= sla_days
            is_overdue = False
            all_res_days.append(res_days)
            all_closed_count += 1
            if sla_met:
                all_sla_met += 1
        else:
            res_days = None
            open_age = max(0.1, round((now - c_dt).total_seconds() / 86400.0, 1))
            sla_met = None
            is_overdue = open_age > sla_days
            if not is_closed:
                total_open_risk_mwh += impact
            if is_overdue:
                all_overdue_open += 1
            all_open_days.append(open_age)
            if is_overdue or open_age > 10.0:
                bottlenecks.append(
                    {
                        "id": act.get("id"),
                        "plant": act.get("plant"),
                        "turbines": act.get("turbines", []),
                        "company": comp,
                        "person": pers,
                        "subject": act.get("subject"),
                        "impact_mwh": impact,
                        "open_days": open_age,
                        "reminders": reminders,
                        "status": status,
                    }
                )

        detailed_records.append(
            {
                "id": act.get("id"),
                "plant": act.get("plant"),
                "company": comp,
                "person": pers,
                "subject": act.get("subject"),
                "status": status,
                "is_closed": is_closed,
                "res_days": res_days,
                "open_age": open_age,
                "sla_met": sla_met,
                "is_overdue": is_overdue,
                "impact_mwh": impact,
                "reminders": reminders,
                "created_at": act.get("created_at"),
                "closure_date": act.get("closure_date"),
            }
        )

        if comp not in company_agg:
            company_agg[comp] = _init_agg_entry({"company": comp})
        _update_agg_entry(company_agg[comp], is_closed, impact, reminders, res_days, open_age, sla_met, is_overdue)

        p_key = f"{pers} ({comp})"
        if p_key not in person_agg:
            person_agg[p_key] = _init_agg_entry({"person": pers, "company": comp})
        _update_agg_entry(person_agg[p_key], is_closed, impact, reminders, res_days, open_age, sla_met, is_overdue)

    company_metrics = []
    for comp, d in company_agg.items():
        tot = d["total"]
        cls = d["closed"]
        opn = d["open"]
        res_rate = round((cls / tot) * 100, 1) if tot > 0 else 0.0
        avg_res = round(sum(d["res_days_list"]) / len(d["res_days_list"]), 1) if d["res_days_list"] else None
        avg_opn = round(sum(d["open_days_list"]) / len(d["open_days_list"]), 1) if d["open_days_list"] else 0.0
        sla_eval = cls + d["overdue_count"]
        sla_rate = round((d["sla_met_count"] / sla_eval) * 100, 1) if sla_eval > 0 else 0.0

        if avg_res is not None and avg_res <= 5.0 and res_rate >= 70:
            badge = "🟢 Hızlı & Çözüm Odaklı"
            badge_type = "green"
        elif d["overdue_count"] > 1 or (avg_res is not None and avg_res > 12.0) or (avg_opn > 14.0):
            badge = "🔴 Kritik Gecikme & İhmal"
            badge_type = "red"
        else:
            badge = "🟡 Normal / İzlenmeli"
            badge_type = "yellow"

        company_metrics.append(
            {
                "company": comp,
                "total": tot,
                "closed": cls,
                "open": opn,
                "resolution_rate": res_rate,
                "avg_resolution_days": avg_res if avg_res is not None else 0.0,
                "has_closed": cls > 0,
                "avg_open_days": avg_opn,
                "sla_success_rate": sla_rate,
                "overdue_count": d["overdue_count"],
                "risk_mwh": round(d["risk_mwh"], 1),
                "saved_mwh": round(d["saved_mwh"], 1),
                "total_reminders": d["total_reminders"],
                "badge": badge,
                "badge_type": badge_type,
            }
        )

    company_metrics.sort(key=lambda x: x["total"], reverse=True)

    person_metrics = []
    for _, d in person_agg.items():
        tot = d["total"]
        cls = d["closed"]
        opn = d["open"]
        res_rate = round((cls / tot) * 100, 1) if tot > 0 else 0.0
        avg_res = round(sum(d["res_days_list"]) / len(d["res_days_list"]), 1) if d["res_days_list"] else None
        avg_opn = round(sum(d["open_days_list"]) / len(d["open_days_list"]), 1) if d["open_days_list"] else 0.0
        max_opn = round(max(d["open_days_list"]), 1) if d["open_days_list"] else 0.0
        sla_eval = cls + d["overdue_count"]
        sla_rate = round((d["sla_met_count"] / sla_eval) * 100, 1) if sla_eval > 0 else 0.0

        if avg_res is not None and avg_res <= 4.0:
            p_badge = "🟢 Yüksek Yanıt Hızı"
        elif d["overdue_count"] > 0 or max_opn > 10.0:
            p_badge = "🔴 Gecikmeli Muhatap"
        else:
            p_badge = "🟡 Standart Süreç"

        person_metrics.append(
            {
                "person": d["person"],
                "company": d["company"],
                "total": tot,
                "closed": cls,
                "open": opn,
                "resolution_rate": res_rate,
                "avg_resolution_days": avg_res if avg_res is not None else 0.0,
                "has_closed": cls > 0,
                "avg_open_days": avg_opn,
                "max_open_days": max_opn,
                "sla_success_rate": sla_rate,
                "overdue_count": d["overdue_count"],
                "total_reminders": d["total_reminders"],
                "risk_mwh": round(d["risk_mwh"], 1),
                "badge": p_badge,
            }
        )

    person_metrics.sort(key=lambda x: (x["overdue_count"], x["max_open_days"]), reverse=True)
    bottlenecks.sort(key=lambda x: (x["open_days"], x["impact_mwh"]), reverse=True)

    tot_actions = len(actions_list)
    cls_actions = all_closed_count
    opn_actions = tot_actions - cls_actions
    glob_res_rate = round((cls_actions / tot_actions) * 100, 1) if tot_actions > 0 else 0.0
    glob_mttr = round(sum(all_res_days) / len(all_res_days), 1) if all_res_days else 0.0
    glob_open = round(sum(all_open_days) / len(all_open_days), 1) if all_open_days else 0.0
    sla_eval_count = cls_actions + all_overdue_open
    glob_sla = round((all_sla_met / sla_eval_count) * 100, 1) if sla_eval_count > 0 else 0.0

    valid_closed_comps = [c for c in company_metrics if c["has_closed"]]
    fastest_c = min(valid_closed_comps, key=lambda x: x["avg_resolution_days"])["company"] if valid_closed_comps else "—"
    slowest_c = max(valid_closed_comps, key=lambda x: x["avg_resolution_days"])["company"] if valid_closed_comps else "—"

    summary = {
        "total_actions": tot_actions,
        "closed_actions": cls_actions,
        "open_actions": opn_actions,
        "global_resolution_rate": glob_res_rate,
        "global_mttr_days": glob_mttr,
        "global_avg_open_days": glob_open,
        "global_sla_rate": glob_sla,
        "sla_met_count": all_sla_met,
        "sla_eval_count": sla_eval_count,
        "overdue_count": all_overdue_open,
        "fastest_company": fastest_c,
        "slowest_company": slowest_c,
        "top_risk_mwh": round(total_open_risk_mwh, 1),
    }

    return {
        "summary": summary,
        "company_metrics": company_metrics,
        "person_metrics": person_metrics,
        "bottlenecks": bottlenecks,
        "detailed_records": detailed_records,
    }
