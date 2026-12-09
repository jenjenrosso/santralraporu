"""Paylaşımlı zaman yardımcıları (tek kaynak).

Buraya taşınanlar (birebir aynı gövdeyle):
- services/bax_realtime_service._istanbul_now
- services/curtailment_service._istanbul_now
- services/major_downtime_service._istanbul_now
"""
from __future__ import annotations

import datetime


def istanbul_now() -> datetime.datetime:
    """İstanbul duvar saatini (naive) döndürür."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("Europe/Istanbul")).replace(tzinfo=None)
    except Exception:
        return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=3))).replace(tzinfo=None)
