# -*- coding: utf-8 -*-
"""Filo çaplı olası kısıntı (curtailment) dedektörü.

Tek türbindeki düşüş arıza olabilir; geçerli türbinlerin çoğunluğundaki
eşzamanlı düşüş ise talimat/şebeke kısıntısı için güçlü sinyaldir. Bu modül
yalnızca matematiksel bir ŞÜPHE üretir; EPİAŞ/YAT kaydı varlığında kesinlik
iddia etmez. Kayıp kovası "YAT / Curtailment" olarak sınıflandırılırken
"Auto/Suspected" bayrağıyla iz bırakılır.

Kurallar (varsayılanlar):
- Beklenen güç, türbin anma gücünün en az %20'si olmalı (düşük rüzgar gürültüsü
  oran üretmesin).
- Geçerli türbinlerin en az %70'i veri sağlamalı ve en az 2 türbin olmalı.
- Geçerli türbinlerin en az %70'inde Gerçekleşen/Beklenen < 0.90 olmalı.
- Filo toplamında da enerji-ağırlıklı oran < 0.90 olmalı.
- En az 3 ardışık 10-dk dilim (30 dk) bir dönem sayılır.

Power Curve'den çıkarma yalnızca görünümü temizler; üretim ve kayıp toplamları
değiştirilmez.
"""
from __future__ import annotations

from typing import Iterable, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd


def detect_fleet_curtailment_intervals(
    df: pd.DataFrame,
    time_col: str,
    turbine_col: str = "Turbine",
    actual_col: str = "ActivePower_kW",
    expected_col: str = "Theo_kW",
    rated_by_turbine: Optional[dict] = None,
    ratio_threshold: float = 0.90,
    min_data_coverage: float = 0.70,
    min_low_turbine_ratio: float = 0.70,
    min_expected_fraction: float = 0.20,
    min_consecutive_slices: int = 3,
) -> List[Tuple[pd.Timestamp, pd.Timestamp]]:
    """Olası filo kısıntısı dönemlerini `(start, end)` olarak döner.

    `end`, son dilimin bitişidir (son dilim zamanı + 10 dk). Boş liste, şüpheli
    dönem olmadığı anlamına gelir. Türbin başına anma gücü verilmezse her
    türbinin beklenen güç maksimumu anma gücü olarak kullanılır.
    """
    if df is None or df.empty or not {time_col, turbine_col, actual_col, expected_col}.issubset(df.columns):
        return []

    work = df[[time_col, turbine_col, actual_col, expected_col]].copy()
    work[time_col] = pd.to_datetime(work[time_col], errors="coerce")
    work[actual_col] = pd.to_numeric(work[actual_col], errors="coerce")
    work[expected_col] = pd.to_numeric(work[expected_col], errors="coerce")
    work = work.dropna(subset=[time_col])
    if work.empty:
        return []

    # Kapsam, filtre sonrası kalan türbinlere değil, girdideki TÜM türbinlere
    # (ve verilmişse anma gücü haritasındaki filo büyüklüğüne) göre ölçülür;
    # aksi halde veri eksikliği kendini gizler.
    total_turbines = int(work[turbine_col].nunique())
    if rated_by_turbine:
        total_turbines = max(total_turbines, len(rated_by_turbine))
    if total_turbines < 2:
        return []

    if rated_by_turbine is None:
        rated = work.groupby(turbine_col)[expected_col].max().to_dict()
    else:
        rated = dict(rated_by_turbine)

    work["rated_kw"] = work[turbine_col].map(rated).astype(float)
    # Anma gücü bilinmeyen türbinler oran analizine girmez; güvenli taraf.
    valid = (
        work["rated_kw"].notna()
        & (work["rated_kw"] > 0)
        & work[expected_col].notna()
        & (work[expected_col] >= work["rated_kw"] * min_expected_fraction)
        & work[actual_col].notna()
    )
    work = work[valid]
    if work.empty:
        return []

    work["is_low"] = work[actual_col] < work[expected_col] * ratio_threshold

    grouped = work.groupby(time_col, sort=True)
    stats = grouped.agg(
        n_valid=(turbine_col, "nunique"),
        n_low=("is_low", "sum"),
        actual_sum=(actual_col, "sum"),
        expected_sum=(expected_col, "sum"),
    ).reset_index()
    stats["coverage"] = stats["n_valid"] / float(total_turbines)
    stats["low_ratio"] = stats["n_low"] / stats["n_valid"].clip(lower=1)
    stats["fleet_ratio"] = stats["actual_sum"] / stats["expected_sum"].clip(lower=1e-9)

    min_valid = max(2, int(np.ceil(total_turbines * min_data_coverage)))
    stats["flag"] = (
        (stats["n_valid"] >= min_valid)
        & (stats["low_ratio"] >= min_low_turbine_ratio)
        & (stats["fleet_ratio"] < ratio_threshold)
    )

    intervals: List[Tuple[pd.Timestamp, pd.Timestamp]] = []
    run_start: Optional[pd.Timestamp] = None
    prev_ts: Optional[pd.Timestamp] = None
    run_count = 0

    def _close_run(end_ts: Optional[pd.Timestamp]) -> None:
        nonlocal run_start, prev_ts, run_count
        if run_start is not None and end_ts is not None and run_count >= min_consecutive_slices:
            intervals.append((run_start, end_ts + pd.Timedelta(minutes=10)))
        run_start = None
        run_count = 0

    for row in stats.itertuples(index=False):
        ts = pd.Timestamp(getattr(row, time_col))
        is_contiguous = prev_ts is not None and (ts - prev_ts) <= pd.Timedelta(minutes=10)
        if bool(row.flag):
            if run_start is None or not is_contiguous:
                _close_run(prev_ts)
                run_start = ts
                run_count = 0
            run_count += 1
        else:
            _close_run(prev_ts)
        prev_ts = ts
    _close_run(prev_ts)
    return intervals


def curtailment_intervals_to_mask(
    timestamps: Iterable,
    intervals: Sequence[Tuple[pd.Timestamp, pd.Timestamp]],
) -> np.ndarray:
    """`(start, end)` dönemlerini satır bazlı bool maskeye çevirir."""
    ts = pd.to_datetime(pd.Series(list(timestamps)), errors="coerce")
    mask = np.zeros(len(ts), dtype=bool)
    for start, end in intervals or []:
        mask |= ((ts >= pd.Timestamp(start)) & (ts < pd.Timestamp(end))).to_numpy()
    return mask
