# -*- coding: utf-8 -*-
"""
Müdahale Öncesi / Sonrası Güç Eğrisi (Power Curve) Karşılaştırma Hesaplayıcısı
==============================================================================
IEC 61400-12-1 uyumlu, enerji-ağırlıklı ve ortak rüzgâr binli ("elma-elma")
öncesi / sonrası performans kıyası:

1. Enerji-Ağırlıklı Sapma (%):
       dev = (Σ(P_i · w_i) − Σ(Theo_i · w_i)) / Σ(Theo_i · w_i) × 100
   - Küçük paydalı cut-in binlerinin (örn. 3,0 m/s, Garanti 19 kW) +300% oranıyla
     yüksek enerjili 8–12 m/s bölgesini bastırmasını tamamen engeller.
   - Change-Point ekranındaki (services/pc_changepoint_service.py) enerji-ağırlıklı
     sapma formülüyle birebir fiziksel tutarlılık sağlar.

2. Ortak Bin & Ortak Rüzgâr Ağırlığı (Elma-Elma):
   - Öncesi ve Sonrası dönemlerin her ikisinde de geçerli verisi olan (Theo > 0,
     P > 0, count > 0) ortak rüzgâr binleri seçilir.
   - Her iki dönem için aynı birleşik rüzgâr dağılımı ağırlığı kullanılır:
         w_i = N_öncesi,i + N_sonrası,i
   - Böylece rüzgâr rejimi farkından kaynaklanan yapay kaymalar elenir ve
     Net İyileşme (puan) = dev_after − dev_before cebirsel olarak tam
     (Σ((P_after − P_before) · w_i) / Σ(Theo · w_i) × 100) değerine eşittir.
   - Bir dönemde hiç görülmemiş rüzgâr binleri asla ekstrapole edilmez.

3. Muhafazakâr Tahmini Aylık Kazanç (MWh/ay, 720 saat):
   - Yalnızca ortak binlerde ΔP_i = P_after,i − P_before,i alınır.
   - Frekans paydası yalnızca ortak binlere değil, Öncesi döneminin TÜM geçerli
     binlerindeki toplam kayıt sayısına bölünür (freq_i = N_before,i / ΣN_before_all).
   - Sonrası'nda verisi olmayan yüksek rüzgâr binleri için ΔP = 0 kabul edilir;
     eksik aralık süre payı ortak binlere dağıtılarak kazanç şişirilmez.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np
import pandas as pd


_HOURS_PER_MONTH = 720.0


@dataclass(frozen=True)
class BeforeAfterMetrics:
    """Öncesi / Sonrası Power Curve kıyaslama metrik paketi."""

    # Ana KPI'lar (her iki dönemde ortak bin varsa ortak-bin + ortak-ağırlık; yoksa kendi eğrisi)
    dev_before: float = np.nan
    dev_after: float = np.nan
    improvement_pp: float = np.nan          # dev_after - dev_before (yüzde puan)
    relative_gain_pct: float = np.nan       # (ΣP_aft*w - ΣP_bef*w) / ΣP_bef*w * 100
    est_gain_mwh: float = np.nan            # Muhafazakâr aylık enerji kazancı (MWh/ay)

    # Şeffaflık için her dönemin kendi tüm binlerindeki enerji-ağırlıklı sapması
    dev_before_all: float = np.nan
    dev_after_all: float = np.nan

    # Kapsam ve ortak-bin teşhis alanları
    used_common_bins: bool = False
    has_no_overlap: bool = False
    common_bin_count: int = 0
    before_bin_count: int = 0
    after_bin_count: int = 0
    common_min_ws: Optional[float] = None
    common_max_ws: Optional[float] = None
    before_common_share_pct: float = np.nan   # Ortak binlerin Öncesi kayıtları içindeki payı (%)
    after_common_share_pct: float = np.nan    # Ortak binlerin Sonrası kayıtları içindeki payı (%)
    only_before_bins: Tuple[float, ...] = ()
    only_after_bins: Tuple[float, ...] = ()


def _valid_theo_frame(curve: Optional[pd.DataFrame]) -> pd.DataFrame:
    """Garanti kıyaslamasına girebilecek geçerli bin satırlarını döndürür."""
    if curve is None or curve.empty:
        return pd.DataFrame()
    req = {"Wind_Bin", "Power_kW", "count", "Theo_Power"}
    if not req.issubset(curve.columns):
        return pd.DataFrame()

    df = curve[["Wind_Bin", "Power_kW", "count", "Theo_Power"]].copy()
    for col in ("Wind_Bin", "Power_kW", "count", "Theo_Power"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    mask = (
        np.isfinite(df["Wind_Bin"].to_numpy(dtype=float))
        & np.isfinite(df["Power_kW"].to_numpy(dtype=float))
        & np.isfinite(df["count"].to_numpy(dtype=float))
        & np.isfinite(df["Theo_Power"].to_numpy(dtype=float))
        & (df["Theo_Power"] > 0)
        & (df["Power_kW"] > 0)
        & (df["count"] > 0)
    )
    return df.loc[mask]


def _valid_power_frame(curve: Optional[pd.DataFrame]) -> pd.DataFrame:
    """Aylık kazanç (ΔP) hesabına girebilecek geçerli bin satırlarını döndürür (Theo zorunlu değil)."""
    if curve is None or curve.empty:
        return pd.DataFrame()
    req = {"Wind_Bin", "Power_kW", "count"}
    if not req.issubset(curve.columns):
        return pd.DataFrame()

    df = curve[["Wind_Bin", "Power_kW", "count"]].copy()
    for col in ("Wind_Bin", "Power_kW", "count"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    mask = (
        np.isfinite(df["Wind_Bin"].to_numpy(dtype=float))
        & np.isfinite(df["Power_kW"].to_numpy(dtype=float))
        & np.isfinite(df["count"].to_numpy(dtype=float))
        & (df["Power_kW"] > 0)
        & (df["count"] > 0)
    )
    return df.loc[mask]


def compute_energy_weighted_deviation(curve: Optional[pd.DataFrame]) -> float:
    """
    Tek bir binned eğri için garanti güç eğrisine göre enerji-ağırlıklı sapma (%):
        (Σ(Power_kW · count) − Σ(Theo_Power · count)) / Σ(Theo_Power · count) × 100
    """
    v = _valid_theo_frame(curve)
    if v.empty:
        return np.nan

    p = v["Power_kW"].to_numpy(dtype=float)
    t = v["Theo_Power"].to_numpy(dtype=float)
    n = v["count"].to_numpy(dtype=float)

    theo_sum = float(np.sum(t * n))
    if theo_sum <= 0.0:
        return np.nan
    act_sum = float(np.sum(p * n))
    return ((act_sum - theo_sum) / theo_sum) * 100.0


def compute_before_after_metrics(
    curve_before: Optional[pd.DataFrame],
    curve_after: Optional[pd.DataFrame],
) -> BeforeAfterMetrics:
    """
    IEC 61400-12-1 uyumlu enerji-ağırlıklı, ortak-binli Öncesi/Sonrası metriklerini hesaplar.
    """
    bef_t = _valid_theo_frame(curve_before)
    aft_t = _valid_theo_frame(curve_after)

    dev_before_all = compute_energy_weighted_deviation(bef_t)
    dev_after_all = compute_energy_weighted_deviation(aft_t)

    dev_before = dev_before_all
    dev_after = dev_after_all
    improvement_pp = np.nan
    relative_gain_pct = np.nan

    used_common_bins = False
    has_no_overlap = False
    common_bin_count = 0
    before_bin_count = int(len(bef_t))
    after_bin_count = int(len(aft_t))
    common_min_ws: Optional[float] = None
    common_max_ws: Optional[float] = None
    before_common_share_pct = np.nan
    after_common_share_pct = np.nan
    only_before_bins: Tuple[float, ...] = ()
    only_after_bins: Tuple[float, ...] = ()

    if not bef_t.empty and not aft_t.empty:
        common_t = bef_t.merge(
            aft_t[["Wind_Bin", "Power_kW", "count"]],
            on="Wind_Bin",
            how="inner",
            suffixes=("_bef", "_aft"),
        ).sort_values("Wind_Bin")

        bef_ws = set(bef_t["Wind_Bin"].tolist())
        aft_ws = set(aft_t["Wind_Bin"].tolist())
        only_before_bins = tuple(sorted(bef_ws - aft_ws))
        only_after_bins = tuple(sorted(aft_ws - bef_ws))

        if not common_t.empty:
            used_common_bins = True
            common_bin_count = int(len(common_t))
            common_min_ws = float(common_t["Wind_Bin"].min())
            common_max_ws = float(common_t["Wind_Bin"].max())

            n_bef = common_t["count_bef"].to_numpy(dtype=float)
            n_aft = common_t["count_aft"].to_numpy(dtype=float)
            w_comb = n_bef + n_aft

            p_bef = common_t["Power_kW_bef"].to_numpy(dtype=float)
            p_aft = common_t["Power_kW_aft"].to_numpy(dtype=float)
            theo = common_t["Theo_Power"].to_numpy(dtype=float)

            theo_e = float(np.sum(theo * w_comb))
            bef_e = float(np.sum(p_bef * w_comb))
            aft_e = float(np.sum(p_aft * w_comb))

            if theo_e > 0.0:
                dev_before = ((bef_e - theo_e) / theo_e) * 100.0
                dev_after = ((aft_e - theo_e) / theo_e) * 100.0
                improvement_pp = dev_after - dev_before
            if bef_e > 0.0:
                relative_gain_pct = ((aft_e - bef_e) / bef_e) * 100.0

            tot_bef_n = float(bef_t["count"].sum())
            tot_aft_n = float(aft_t["count"].sum())
            if tot_bef_n > 0.0:
                before_common_share_pct = (float(np.sum(n_bef)) / tot_bef_n) * 100.0
            if tot_aft_n > 0.0:
                after_common_share_pct = (float(np.sum(n_aft)) / tot_aft_n) * 100.0
        else:
            has_no_overlap = True

    # ── MUHAFAZAKÂR TAHMİNİ AYLIK KAZANÇ (MWh/ay) ──
    # Garanti eğrisi olmasa bile gerçek kW farkından hesaplanır;
    # payda tüm Öncesi binlerinin toplam kayıt sayısıdır (verisi olmayan binlerde ΔP = 0).
    est_gain_mwh = np.nan
    bef_p = _valid_power_frame(curve_before)
    aft_p = _valid_power_frame(curve_after)
    if not bef_p.empty and not aft_p.empty:
        total_bef_all = float(bef_p["count"].sum())
        if total_bef_all > 0.0:
            merged_p = bef_p.merge(
                aft_p[["Wind_Bin", "Power_kW"]],
                on="Wind_Bin",
                how="inner",
                suffixes=("_bef", "_aft"),
            )
            if not merged_p.empty:
                freq = merged_p["count"].to_numpy(dtype=float) / total_bef_all
                delta_p = (
                    merged_p["Power_kW_aft"].to_numpy(dtype=float)
                    - merged_p["Power_kW_bef"].to_numpy(dtype=float)
                )
                est_gain_mwh = float(np.sum(delta_p * freq * _HOURS_PER_MONTH) / 1000.0)

    return BeforeAfterMetrics(
        dev_before=float(dev_before) if np.isfinite(dev_before) else np.nan,
        dev_after=float(dev_after) if np.isfinite(dev_after) else np.nan,
        improvement_pp=float(improvement_pp) if np.isfinite(improvement_pp) else np.nan,
        relative_gain_pct=float(relative_gain_pct) if np.isfinite(relative_gain_pct) else np.nan,
        est_gain_mwh=float(est_gain_mwh) if np.isfinite(est_gain_mwh) else np.nan,
        dev_before_all=float(dev_before_all) if np.isfinite(dev_before_all) else np.nan,
        dev_after_all=float(dev_after_all) if np.isfinite(dev_after_all) else np.nan,
        used_common_bins=used_common_bins,
        has_no_overlap=has_no_overlap,
        common_bin_count=common_bin_count,
        before_bin_count=before_bin_count,
        after_bin_count=after_bin_count,
        common_min_ws=common_min_ws,
        common_max_ws=common_max_ws,
        before_common_share_pct=(
            float(before_common_share_pct) if np.isfinite(before_common_share_pct) else np.nan
        ),
        after_common_share_pct=(
            float(after_common_share_pct) if np.isfinite(after_common_share_pct) else np.nan
        ),
        only_before_bins=only_before_bins,
        only_after_bins=only_after_bins,
    )


def _format_bin_span(bins: Tuple[float, ...]) -> str:
    """Bin listesini okunabilir aralığa çevirir (örn. '11,5–16,0 m/s' veya '14,5 m/s')."""
    if not bins:
        return ""
    if len(bins) == 1:
        return f"{bins[0]:.1f} m/s"
    # 0.5 m/s ardışık blokları grupla
    spans = []
    start = prev = bins[0]
    for b in bins[1:]:
        if abs((b - prev) - 0.5) <= 1e-6:
            prev = b
        else:
            spans.append(f"{start:.1f}" if abs(start - prev) < 1e-6 else f"{start:.1f}–{prev:.1f}")
            start = prev = b
    spans.append(f"{start:.1f}" if abs(start - prev) < 1e-6 else f"{start:.1f}–{prev:.1f}")
    return ", ".join(spans) + " m/s"


def format_coverage_notice(metrics: BeforeAfterMetrics) -> Tuple[str, str]:
    """
    Ortak rüzgâr kapsamı için kullanıcıya gösterilecek bilgi notunu döndürür.

    Dönüş: (seviye, mesaj)
      seviye ∈ {"none", "caption", "info", "warning"}
    """
    if metrics.has_no_overlap:
        return (
            "warning",
            "Öncesi ve Sonrası dönemlerde ortak rüzgâr bini (N ≥ 10) bulunamadığı için "
            "elma-elma Net İyileşme hesaplanamadı; sapmalar her dönemin kendi rüzgâr "
            "aralığına göre enerji-ağırlıklı olarak gösterilmektedir.",
        )

    if not metrics.used_common_bins or metrics.common_min_ws is None or metrics.common_max_ws is None:
        return ("none", "")

    span_common = f"{metrics.common_min_ws:.1f}–{metrics.common_max_ws:.1f} m/s"
    has_excluded = bool(metrics.only_before_bins or metrics.only_after_bins)

    if not has_excluded:
        return (
            "caption",
            f"📐 **IEC 61400-12-1 Elma-Elma Kıyas:** Enerji-ağırlıklı sapma ve Net İyileşme, "
            f"ortak rüzgâr bandında (**{span_common}**, %100 kapsam, {metrics.common_bin_count} bin) "
            f"ortak rüzgâr dağılımıyla hesaplandı.",
        )

    excl_parts = []
    if metrics.only_before_bins:
        excl_parts.append(
            f"**{_format_bin_span(metrics.only_before_bins)}** Sonrası döneminde görülmediği"
        )
    if metrics.only_after_bins:
        excl_parts.append(
            f"**{_format_bin_span(metrics.only_after_bins)}** Öncesi döneminde görülmediği"
        )
    excl_txt = " ve ".join(excl_parts)

    share_parts = []
    if np.isfinite(metrics.before_common_share_pct) and metrics.before_common_share_pct < 99.95:
        share_parts.append(f"Öncesi %{metrics.before_common_share_pct:.1f}")
    if np.isfinite(metrics.after_common_share_pct) and metrics.after_common_share_pct < 99.95:
        share_parts.append(f"Sonrası %{metrics.after_common_share_pct:.1f}")
    share_txt = f" · {', '.join(share_parts)}" if share_parts else ""

    return (
        "info",
        f"**Ortak Rüzgâr Kapsamı ({span_common}{share_txt}):** Enerji-ağırlıklı sapma ve "
        f"Net İyileşme, yalnızca her iki dönemde de N ≥ 10 olan ortak binlerde ortak rüzgâr "
        f"dağılımıyla hesaplandı. {excl_txt} için kıyasa katılmadı ve ekstrapole edilmedi "
        f"(Tahmini Aylık Kazanç hesabında eksik binler ΔP = 0 kabul edilir).",
    )


def format_compact_coverage_label(metrics: BeforeAfterMetrics) -> str:
    """Teams kart görseli gibi dar alanlar için tek satırlık kısa kapsam etiketi."""
    if not metrics.used_common_bins or metrics.common_min_ws is None or metrics.common_max_ws is None:
        return ""
    span = f"{metrics.common_min_ws:.1f}-{metrics.common_max_ws:.1f} m/s"
    if metrics.only_before_bins or metrics.only_after_bins:
        if np.isfinite(metrics.before_common_share_pct):
            return f"Ortak bin: {span} (Öncesi %{metrics.before_common_share_pct:.0f})"
        return f"Ortak bin: {span}"
    return f"Ortak bin: {span} (%100)"
