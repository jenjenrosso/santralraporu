# -*- coding: utf-8 -*-
"""
IEC 60422 Yağ Dielektrik & Fizikokimyasal Kalite Değerlendirme Servisi
=====================================================================
Trafo yağ numunelerindeki delinme gerilimi (BDV), asitlik, yüzeylerarası gerilim (IFT),
dielektrik kayıp faktörü (Tan δ @ 90°C) ve Furan (2-FAL) ölçümlerini IEC 60422
eşiklerine göre saf Python olarak değerlendirir.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
import pandas as pd


def evaluate_oil_quality_iec60422(oil_quality: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """IEC 60422 Yağ Dielektrik & Fizikokimyasal Kalite eşik değerlendirmesi (saf Python)."""
    if not oil_quality:
        return {"rows": [], "criticals": [], "warnings": []}

    rows: List[Dict[str, Any]] = []
    criticals: List[str] = []
    warnings: List[str] = []

    def _f(key: str) -> Optional[float]:
        v = oil_quality.get(key)
        try:
            fv = float(v)
            return fv if (pd.notna(fv) and fv > 0.0) else None
        except (ValueError, TypeError):
            return None

    bdv = _f("bdv_kv")
    if bdv is not None:
        if bdv < 40.0:
            st_lbl = "🔴 Kritik (< 40 kV)"
            criticals.append(f"Delinme Gerilimi (BDV) = {bdv:.1f} kV (< 40 kV kritik)")
        elif bdv < 50.0:
            st_lbl = "🟠 Uyarı (40–50 kV)"
            warnings.append(f"Delinme Gerilimi (BDV) = {bdv:.1f} kV (< 50 kV uyarı)")
        else:
            st_lbl = "🟢 Normal (≥ 50 kV)"
        rows.append({"Parametre": "Delinme Gerilimi (BDV)", "Ölçülen": f"{bdv:.1f} kV", "IEC 60422 Normal": "≥ 50 kV", "Durum": st_lbl})

    acid = _f("acidity_mg_koh")
    if acid is not None:
        if acid > 0.20:
            st_lbl = "🔴 Kritik (> 0.20)"
            criticals.append(f"Yağ Asitliği = {acid:.4f} mg KOH/g (> 0.20 kritik — yağ yaşlanması / çamurlaşma riski)")
        elif acid > 0.10:
            st_lbl = "🟠 Uyarı (0.10–0.20)"
            warnings.append(f"Yağ Asitliği = {acid:.4f} mg KOH/g (> 0.10 uyarı)")
        else:
            st_lbl = "🟢 Normal (≤ 0.10)"
        rows.append({"Parametre": "Asitlik (Nötralizasyon)", "Ölçülen": f"{acid:.4f} mg KOH/g", "IEC 60422 Normal": "≤ 0.10 mg KOH/g", "Durum": st_lbl})

    ift = _f("ift_mn_m")
    if ift is not None:
        if ift < 22.0:
            st_lbl = "🔴 Kritik (< 22)"
            criticals.append(f"IFT = {ift:.1f} mN/m (< 22 kritik — çamurlaşma riski)")
        elif ift < 28.0:
            st_lbl = "🟠 Uyarı (22–28)"
            warnings.append(f"IFT = {ift:.1f} mN/m (< 28 uyarı)")
        else:
            st_lbl = "🟢 Normal (≥ 28)"
        rows.append({"Parametre": "Yüzeylerarası Gerilim (IFT)", "Ölçülen": f"{ift:.1f} mN/m", "IEC 60422 Normal": "≥ 28 mN/m", "Durum": st_lbl})

    td = _f("tan_delta_90c")
    if td is not None:
        if td > 0.20:
            st_lbl = "🔴 Kritik (> 0.20)"
            criticals.append(f"Yağ Tan δ @ 90°C = {td:.4f} (> 0.20 kritik)")
        elif td > 0.10:
            st_lbl = "🟠 Uyarı (0.10–0.20)"
            warnings.append(f"Yağ Tan δ @ 90°C = {td:.4f} (> 0.10 uyarı)")
        else:
            st_lbl = "🟢 Normal (≤ 0.10)"
        rows.append({"Parametre": "Yağ Tan δ @ 90°C", "Ölçülen": f"{td:.4f}", "IEC 60422 Normal": "≤ 0.10", "Durum": st_lbl})

    furan = _f("furan_2fal_ppb")
    if furan is not None:
        if furan > 1000.0:
            st_lbl = "🔴 Kritik (> 1000 ppb)"
            criticals.append(f"Furan (2-FAL) = {furan:.1f} ppb (> 1000 ppb kritik — selüloz yaşlanması)")
        elif furan > 250.0:
            st_lbl = "🟠 Uyarı (250–1000 ppb)"
            warnings.append(f"Furan (2-FAL) = {furan:.1f} ppb (> 250 ppb uyarı)")
        else:
            st_lbl = "🟢 Normal (≤ 250 ppb)"
        rows.append({"Parametre": "Furan (2-FAL)", "Ölçülen": f"{furan:.1f} ppb", "IEC 60422 Normal": "≤ 250 ppb", "Durum": st_lbl})

    return {"rows": rows, "criticals": criticals, "warnings": warnings}
