"""
Müdahale Öncesi / Sonrası Power Curve — Sunucu Tarafı Kompakt Kart Görseli
=========================================================================
Microsoft Teams Adaptive Card (~28 KB JSON sınırı) ve önizleme için
mevcut filtreyle hesaplanan Öncesi/Sonrası Power Curve + ΔP bar grafiğini
Chrome/Kaleido gerektirmeden saf matplotlib (Agg) ile üretir.
"""
from __future__ import annotations

import io
from typing import Any, Dict, Optional, Tuple

import numpy as np
import pandas as pd


def render_before_after_snapshot(
    curve_before: pd.DataFrame,
    curve_after: pd.DataFrame,
    plant_name: str,
    turbine: str,
    intervention_date_str: str,
    before_days: int,
    after_days: int,
    dev_before: float,
    dev_after: float,
    improvement: float,
    est_gain_mwh: float,
    pc_x: Optional[np.ndarray] = None,
    pc_y: Optional[np.ndarray] = None,
    use_density: bool = True,
    note: str = "",
    coverage_note: str = "",
    max_kb: int = 20,
) -> Tuple[bytes, str]:
    """
    Mevcut filtre sonuçlarından kompakt JPEG (Teams uyumlu <= max_kb) üretir.
    Dönüş: (image_bytes, mime_type)
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.gridspec import GridSpec

    fig = plt.figure(figsize=(8.4, 5.2), dpi=110, facecolor="#ffffff")
    gs = GridSpec(3, 1, height_ratios=[0.95, 3.0, 1.35], hspace=0.28, top=0.92, bottom=0.10, left=0.09, right=0.97)

    # ── ÜST BAŞLIK & 4 KPI KUTUSU ──
    ax_kpi = fig.add_subplot(gs[0])
    ax_kpi.axis("off")

    title_line = f"{plant_name}  |  {turbine}  —  Müdahale: {intervention_date_str}"
    if note:
        title_line += f"  ({note[:55]})"
    fig.suptitle(title_line, fontsize=10.5, fontweight="bold", color="#0f172a", y=0.98)

    def _fmt_pct(v):
        return f"{v:+.2f}%" if pd.notna(v) else "—"

    def _fmt_pp(v):
        return f"{v:+.2f} puan" if pd.notna(v) else "—"

    def _fmt_mwh(v):
        return f"{v:+.1f} MWh" if pd.notna(v) else "—"

    kpi_items = [
        ("Öncesi Sapma", _fmt_pct(dev_before), "#2563eb"),
        ("Sonrası Sapma", _fmt_pct(dev_after), "#ea580c"),
        ("Net İyileşme", _fmt_pp(improvement), "#059669" if (pd.notna(improvement) and improvement >= 0) else "#dc2626"),
        ("Tahmini Aylık Kazanç", _fmt_mwh(est_gain_mwh), "#0f172a"),
    ]
    for i, (lbl, val, col) in enumerate(kpi_items):
        x0 = i * 0.25 + 0.01
        ax_kpi.add_patch(
            plt.Rectangle((x0, 0.08), 0.23, 0.84, facecolor="#f8fafc", edgecolor="#cbd5e1", linewidth=0.9, transform=ax_kpi.transAxes)
        )
        ax_kpi.text(x0 + 0.015, 0.68, lbl, fontsize=7.5, color="#475569", fontweight="bold", transform=ax_kpi.transAxes)
        ax_kpi.text(x0 + 0.015, 0.22, val, fontsize=11.0, color=col, fontweight="bold", transform=ax_kpi.transAxes)

    # ── ORTA: POWER CURVE ──
    ax_pc = fig.add_subplot(gs[1])
    ax_pc.set_facecolor("#ffffff")
    if pc_x is not None and pc_y is not None and len(pc_x) > 0:
        ax_pc.plot(pc_x, pc_y, linestyle="--", color="#b91c1c", linewidth=1.2, label="Garanti (PC)", alpha=0.85)
    if curve_before is not None and not curve_before.empty:
        ax_pc.plot(
            curve_before["Wind_Bin"], curve_before["Power_kW"],
            marker="o", markersize=3.0, color="#2563eb", linewidth=1.6,
            label=f"Öncesi ({before_days}g)",
        )
    if curve_after is not None and not curve_after.empty:
        ax_pc.plot(
            curve_after["Wind_Bin"], curve_after["Power_kW"],
            marker="o", markersize=3.0, color="#ea580c", linewidth=1.8,
            label=f"Sonrası ({after_days}g)",
        )
    ax_pc.set_ylabel("Aktif Güç (kW)", fontsize=8.5, color="#334155")
    ax_pc.grid(True, linestyle=":", alpha=0.45, color="#94a3b8")
    ax_pc.legend(loc="lower right", fontsize=7.5, frameon=True, facecolor="#ffffff", framealpha=0.9)
    ax_pc.tick_params(labelsize=7.5)
    if use_density:
        ax_pc.text(0.01, 0.92, "IEC 61400-12-1 Yoğunluk Aktif", transform=ax_pc.transAxes, fontsize=7.0, color="#0284c7", fontweight="bold")
    if coverage_note:
        _cov_y = 0.83 if use_density else 0.92
        ax_pc.text(0.01, _cov_y, coverage_note, transform=ax_pc.transAxes, fontsize=6.8, color="#475569")

    # ── ALT: DELTA P BAR ──
    ax_dp = fig.add_subplot(gs[2], sharex=ax_pc)
    ax_dp.set_facecolor("#ffffff")
    if curve_before is not None and not curve_before.empty and curve_after is not None and not curve_after.empty:
        merged = curve_before[["Wind_Bin", "Power_kW"]].merge(
            curve_after[["Wind_Bin", "Power_kW"]],
            on="Wind_Bin", how="inner", suffixes=("_bef", "_aft"),
        )
        if not merged.empty:
            dp = merged["Power_kW_aft"] - merged["Power_kW_bef"]
            cols = ["#059669" if v >= 0 else "#dc2626" for v in dp]
            ax_dp.bar(merged["Wind_Bin"], dp, width=0.38, color=cols, alpha=0.9)
    ax_dp.axhline(0, color="#64748b", linewidth=0.8, linestyle="--")
    ax_dp.set_ylabel("ΔP (kW)", fontsize=8.5, color="#334155")
    ax_dp.set_xlabel("Rüzgar Hızı (m/s)", fontsize=8.5, color="#334155")
    ax_dp.grid(True, linestyle=":", alpha=0.4, color="#94a3b8")
    ax_dp.tick_params(labelsize=7.5)

    # PNG'ye çiz, ardından Teams 28 KB Adaptive Card sınırına sığacak kompakt JPEG'e çevir
    buf_png = io.BytesIO()
    fig.savefig(buf_png, format="png", dpi=110)
    plt.close(fig)
    buf_png.seek(0)

    try:
        from PIL import Image
        im = Image.open(buf_png).convert("RGB")
        target_bytes = max(8, int(max_kb)) * 1024
        for scale in (1.0, 0.85, 0.72, 0.60):
            w_new = max(480, int(im.width * scale))
            h_new = max(300, int(im.height * scale))
            im_r = im if scale == 1.0 else im.resize((w_new, h_new), Image.Resampling.LANCZOS)
            for q in (72, 60, 50, 40, 32):
                out = io.BytesIO()
                im_r.save(out, format="JPEG", quality=q, optimize=True)
                raw = out.getvalue()
                if len(raw) <= target_bytes:
                    return raw, "image/jpeg"
        # Son çare en küçük hali
        out = io.BytesIO()
        im.resize((520, 320), Image.Resampling.LANCZOS).save(out, format="JPEG", quality=30, optimize=True)
        return out.getvalue(), "image/jpeg"
    except Exception:
        return buf_png.getvalue(), "image/png"
