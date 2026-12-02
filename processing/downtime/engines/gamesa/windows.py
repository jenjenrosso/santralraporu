"""
Bölüm 4 ve 5: RUNNING Bloklarından Ham Duruş Pencerelerinin Çıkarılması ve Bat Shield Bölmesi.
Referans: loaders/event_processor.py satır 1288-1367
"""
from typing import Any, List, Optional, Tuple
import numpy as np
import pandas as pd


def compute_raw_downtime_intervals(
    running_df: pd.DataFrame,
    t_report_start: pd.Timestamp,
    t_report_end: pd.Timestamp,
) -> Tuple[List[Tuple[Any, Any]], bool]:
    """
    Operasyonel (RUNNING veya RUNNING & READY) satırlarını ≤ 1 sn toleransla birleştirir
    ve operasyonel bloklar arasındaki boşluklardan ham duruş aralıklarını üretir.

    Returns:
        raw_intervals: [(start_down, end_down), ...]
        had_no_running: Türbinde hiç operasyonel satır yoksa True
    """
    raw_intervals: List[Tuple[Any, Any]] = []
    if not running_df.empty:
        r_froms = running_df["Time from"].values
        r_tos = running_df["Time to"].values

        merged_r_from = [r_froms[0]]
        merged_r_to = [r_tos[0]]
        for rf, rt in zip(r_froms[1:], r_tos[1:]):
            if (rf - merged_r_to[-1]) <= np.timedelta64(1, "s"):
                if rt > merged_r_to[-1]:
                    merged_r_to[-1] = rt
            else:
                merged_r_from.append(rf)
                merged_r_to.append(rt)

        # 1. Başlangıç boşluğu (Rapor başlangıcından ilk çalışmaya kadar)
        if (merged_r_from[0] - t_report_start) >= np.timedelta64(60, "s"):
            raw_intervals.append((t_report_start, merged_r_from[0]))

        # 2. Çalışmalar arası duruşlar
        n_merg = len(merged_r_to) - 1
        for k in range(n_merg):
            start_down = merged_r_to[k]
            end_down = merged_r_from[k + 1]
            if (end_down - start_down) >= np.timedelta64(1, "s"):
                raw_intervals.append((start_down, end_down))

        # 3. Bitiş boşluğu (Son çalışmadan rapor bitişine kadar)
        if (t_report_end - merged_r_to[-1]) >= np.timedelta64(60, "s"):
            raw_intervals.append((merged_r_to[-1], t_report_end))

        return raw_intervals, False
    else:
        # Türbin rapor dönemi boyunca hiç operasyonel satıra sahip değilse:
        # Tüm dönemi kapsayan kesintisiz duruş tek bir kayıt olarak ele alınır
        raw_intervals.append((t_report_start, t_report_end))
        return raw_intervals, True


def split_bat_shield_intervals(
    raw_intervals: List[Tuple[Any, Any]],
    df_t: pd.DataFrame,
    subev_col: Optional[str],
) -> Tuple[List[Tuple[Any, Any]], List[bool]]:
    """
    Bat Shield / kısıt duruşu ardından gelen arıza geçişlerini ayırır (Split).
    Referans: loaders/event_processor.py satır 1338-1367

    Returns:
        downtime_intervals: [(start_down, end_down), ...]
        is_bat_split_flags: Her pencere için Bat Shield bölmesinden üretilip üretilmediği
    """
    downtime_intervals: List[Tuple[Any, Any]] = []
    is_bat_split_flags: List[bool] = []

    for s_down, e_down in raw_intervals:
        cur_start = s_down
        split_occurred_in_chain = False
        while True:
            mask_bat = (
                abs(df_t["Time from"] - cur_start) <= np.timedelta64(2, "s")
            ) & (
                df_t["Event"].astype(str).str.contains("Bat Shield", case=False, na=False)
                | (
                    df_t[subev_col]
                    .astype(str)
                    .str.contains("Bat Shield", case=False, na=False)
                    if subev_col
                    else False
                )
            )
            bat_matches = df_t[mask_bat]
            if not bat_matches.empty:
                b_end = bat_matches.iloc[0]["Time to"]
                dur_bat = (b_end - cur_start) / np.timedelta64(1, "s")
                rem_dur = (e_down - b_end) / np.timedelta64(1, "s")
                if dur_bat >= 1 and rem_dur >= 60:
                    after_mask = (
                        df_t["Time from"] >= b_end - np.timedelta64(5, "s")
                    ) & (df_t["Time from"] < e_down)
                    after_events = df_t[after_mask]
                    has_fault = after_events[
                        (
                            after_events["Category"]
                            .fillna("")
                            .astype(str)
                            .str.lower()
                            == "alarm"
                        )
                        | (
                            after_events["Event"]
                            .fillna("")
                            .astype(str)
                            .str.contains("EMERGENCY|TRIP", case=False, na=False)
                        )
                    ]
                    if not has_fault.empty:
                        downtime_intervals.append((cur_start, b_end))
                        is_bat_split_flags.append(True)
                        cur_start = b_end
                        split_occurred_in_chain = True
                        continue
            downtime_intervals.append((cur_start, e_down))
            is_bat_split_flags.append(split_occurred_in_chain)
            break

    return downtime_intervals, is_bat_split_flags
