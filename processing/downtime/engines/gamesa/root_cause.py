"""
Bölüm 6 ve 7: Pencere İçi Kayıt Seçimi, NO COMMUNICATE Filtresi ve 4 Kademeli Kök Neden Seçimi.
Referans: loaders/event_processor.py satır 1368-1502
"""
import re
from typing import Any, Dict, Optional, Tuple
import numpy as np

RE_CODE = re.compile(r"^(\d+)\s+(.*)")


def fmt_hhmmss(sec: float) -> str:
    """Toplam saniyeyi HH:MM:SS (saat 24'ü aşabilir) metnine çevirir."""
    tot_sec = int(round(sec))
    tot_hours = tot_sec // 3600
    mm = (tot_sec % 3600) // 60
    ss = tot_sec % 60
    return f"{tot_hours:02d}:{mm:02d}:{ss:02d}"


def evaluate_downtime_window(
    start_down: Any,
    end_down: Any,
    nr_times: np.ndarray,
    nr_end_times: np.ndarray,
    nr_cats: np.ndarray,
    nr_events: np.ndarray,
    nr_subevs: np.ndarray,
    subev_col: Optional[str],
) -> Tuple[bool, Optional[Dict[str, Any]], np.ndarray]:
    """
    Tek bir duruş penceresini ([start_down, end_down]) değerlendirir.

    Returns:
        is_no_comm_skipped: Saf NO COMMUNICATE nedeniyle pencere elendiyse True
        result_info: Pencere geçerliyse kök neden ve süre bilgilerini içeren sözlük, elendiyse None
        overlap_mask: non_running dizisi üzerinde bu pencereye düşen kayıtların boolean maskesi
    """
    dur_ns = end_down - start_down
    dur_sec = float(dur_ns / np.timedelta64(1, "s"))
    if dur_sec <= 0:
        return False, None, np.zeros(len(nr_times), dtype=bool)

    t_min = start_down - np.timedelta64(2, "s")
    t_max = end_down

    overlap_mask = (nr_times < t_max) & (nr_end_times > t_min)
    c_times = nr_times[overlap_mask]
    c_cats = nr_cats[overlap_mask]
    c_events = nr_events[overlap_mask]
    c_subevs = nr_subevs[overlap_mask] if subev_col else []
    c_len = len(c_times)

    # Kural: Saf haberleşme kopması
    if c_len > 0:
        has_alarm_or_pause = False
        for ci in range(c_len):
            cev = c_events[ci].upper()
            ccat = c_cats[ci]
            csub = c_subevs[ci] if subev_col else ""
            if ccat == "alarm" or any(
                w in cev for w in ["PAUSE", "STOP", "EMERGENCY", "TRIP"]
            ):
                has_alarm_or_pause = True
                break
            if csub and csub.lower() != "nan" and csub[0].isdigit():
                has_alarm_or_pause = True
                break
        if not has_alarm_or_pause:
            if all("NO COMMUNICATE" in c_events[ci].upper() for ci in range(c_len)):
                return True, None, overlap_mask

    picked_code = "0"
    picked_text = "Windturbine STOP"
    picked_cat = "State"
    found_root_cause = False
    priority_level = "Varsayılan"

    # 1. Öncelik: Tam duruşun başlangıç zamanıyla (±2 saniye) eşleşen sayısal kodlu SubEvent
    if subev_col and c_len > 0:
        for ci in range(c_len):
            if abs(c_times[ci] - start_down) <= np.timedelta64(2, "s"):
                stxt = c_subevs[ci].strip()
                if stxt and stxt.lower() != "nan":
                    m = RE_CODE.match(stxt)
                    if m:
                        picked_code = m.group(1)
                        picked_text = m.group(2).strip()
                        picked_cat = c_cats[ci].capitalize() or "State"
                        found_root_cause = True
                        priority_level = "Öncelik 1 (Başlangıç ±2sn SubEvent)"
                        break

    # 2. Öncelik: Duruş aralığında aktif Category == 'alarm' olan kayıtlar
    if not found_root_cause and c_len > 0:
        alarm_indices = [ci for ci in range(c_len) if c_cats[ci] == "alarm"]
        specific_alarms = [
            ci
            for ci in alarm_indices
            if not (
                "693" in c_events[ci]
                or (subev_col and "693" in str(c_subevs[ci]))
            )
        ]
        candidates = specific_alarms if specific_alarms else alarm_indices
        for ci in candidates:
            cev = c_events[ci].strip()
            csub = c_subevs[ci].strip() if subev_col else ""
            m = RE_CODE.match(cev)
            if m:
                picked_code = m.group(1)
                picked_text = m.group(2).strip()
                picked_cat = "Alarm"
                found_root_cause = True
                priority_level = "Öncelik 2 (Alarm Kategorisi)"
                break
            elif csub and csub.lower() != "nan":
                m2 = RE_CODE.match(csub)
                if m2:
                    picked_code = m2.group(1)
                    picked_text = m2.group(2).strip()
                    picked_cat = "Alarm"
                    found_root_cause = True
                    priority_level = "Öncelik 2 (Alarm Kategorisi - SubEvent)"
                    break
            else:
                picked_code = "0"
                picked_text = cev
                picked_cat = "Alarm"
                found_root_cause = True
                priority_level = "Öncelik 2 (Alarm Kategorisi - Ham)"
                break

    # 3. Öncelik: Duruş penceresi içinde herhangi bir zamanda başlayan sayısal kodlu SubEvent
    if not found_root_cause and subev_col and c_len > 0:
        for ci in range(c_len):
            stxt = c_subevs[ci].strip()
            if stxt and stxt.lower() != "nan":
                m = RE_CODE.match(stxt)
                if m:
                    picked_code = m.group(1)
                    picked_text = m.group(2).strip()
                    picked_cat = c_cats[ci].capitalize() or "State"
                    found_root_cause = True
                    priority_level = "Öncelik 3 (Pencere İçi SubEvent)"
                    break

    # 4. Öncelik: PAUSE / STOP / EMERGENCY
    if not found_root_cause and c_len > 0:
        for ci in range(c_len):
            cev = c_events[ci].upper()
            if "EMERGENCY" in cev:
                picked_code = "0"
                picked_text = "Windturbine EMERGENCY"
                picked_cat = "State"
                priority_level = "Öncelik 4 (EMERGENCY)"
                break
            elif "PAUSE" in cev:
                picked_code = "0"
                picked_text = "Windturbine PAUSE"
                picked_cat = "State"
                priority_level = "Öncelik 4 (PAUSE)"
                break
            elif "STOP" in cev:
                picked_code = "0"
                picked_text = "Windturbine STOP"
                picked_cat = "State"
                priority_level = "Öncelik 4 (STOP)"
                break

    dur_min = dur_sec / 60.0
    dur_str = fmt_hhmmss(dur_sec)

    return (
        False,
        {
            "Category": picked_cat,
            "Event": float(picked_code) if picked_code.isdigit() else 0.0,
            "Event text": picked_text,
            "Duration": dur_str,
            "Duration (Min)": dur_min,
            "Lost kWh": 0.0,
            "priority_level": priority_level,
            "sub_record_count": c_len,
        },
        overlap_mask,
    )
