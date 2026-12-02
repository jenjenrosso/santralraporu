"""
Saf Python Trafo Sağlık Endeksi (CIGRE TB 761 Kısmi/Şeffaf) & DGA Gaz Üretim Hızı Motoru.
Borusan EnBW Enerji — Santral İşletme Platformu

Mühendislik Dürüstlüğü Kuralları:
- Eksik veriler (örn. numune sıcaklığı temp_c, Bushing Tan δ, OLTC testi) ASLA varsayımla doldurulmaz.
- Tek numuneli trafolarda Δppm/ay hesaplanmaz (None döner).
- Sağlık Endeksi yalnızca gerçekten mevcut bileşenlerin ağırlıkları üzerinden hesaplanır ve
  yanında açıkça 'Veri Kapsamı (%)' ile 'Eksik Bileşenler' raporlanır.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

GAS_COLS = ("h2", "ch4", "c2h6", "c2h4", "c2h2", "co", "co2", "tdcg")

# IEEE C57.104-2019 / IEC 60599 normal üst eşikleri (90. persentil referans, ppm)
GAS_NORMAL_LIMITS = {
    "h2": 150.0,
    "ch4": 130.0,
    "c2h6": 90.0,
    "c2h4": 280.0,
    "c2h2": 20.0,
    "co": 600.0,
    "co2": 14000.0,
    "tdcg": 720.0,
}

# Aylık gaz artış hızı dikkat/uyarı eşikleri (ppm/ay, IEC 60599 / IEEE C57.104 referans)
GAS_RATE_WARN_MONTHLY = {
    "h2": 10.0,
    "ch4": 8.0,
    "c2h6": 8.0,
    "c2h4": 10.0,
    "c2h2": 0.5,
    "co": 50.0,
    "co2": 500.0,
    "tdcg": 30.0,
}


def compute_moisture_rs_pct(h2o_ppm: Optional[float], temp_c: Optional[float]) -> Optional[float]:
    """Mineral yağda sıcaklığa bağlı % Bağıl Nem Doygunluğu (%RS — Oommen / IEC 60422).
    temp_c <= 0 veya h2o_ppm <= 0 ise None döner (asla 20°C varsaymaz).
    """
    if h2o_ppm is None or temp_c is None:
        return None
    try:
        w = float(h2o_ppm)
        t = float(temp_c)
    except (ValueError, TypeError):
        return None
    if not (math.isfinite(w) and math.isfinite(t)) or w <= 0.0 or t <= 0.0:
        return None
    tk = t + 273.15
    ws = 10.0 ** (7.0895 - 1567.0 / tk)
    if ws <= 0.0:
        return None
    return round(min(100.0, (w / ws) * 100.0), 1)


def compute_gas_rates_for_transformer(df_tr_samples: pd.DataFrame) -> Dict[str, Any]:
    """Tek bir trafonun zaman sıralı DGA numunelerinden son iki farklı tarih arasındaki
    Δppm/ay ve Δppm/yıl hızlarını hesaplar. ≥2 farklı tarih yoksa available=False döner."""
    if df_tr_samples is None or df_tr_samples.empty:
        return {"available": False, "reason": "DGA numunesi yok", "rates": []}

    df = df_tr_samples.copy()
    df["_dt"] = pd.to_datetime(df["sample_date"], errors="coerce")
    df = df.dropna(subset=["_dt"]).sort_values("_dt")
    # Aynı gün birden fazla kayıt varsa son kaydı al
    df = df.drop_duplicates(subset=["_dt"], keep="last")
    if len(df) < 2:
        return {"available": False, "reason": "Tek numune — trend için ≥2 farklı tarihli numune gerekli", "rates": []}

    prev_row = df.iloc[-2]
    curr_row = df.iloc[-1]
    dt_days = float((curr_row["_dt"] - prev_row["_dt"]).days)
    if dt_days < 1.0:
        return {"available": False, "reason": "Numuneler arası süre < 1 gün", "rates": []}

    rates: List[Dict[str, Any]] = []
    max_flag = "🟢 Normal"
    for g in GAS_COLS:
        v1 = float(pd.to_numeric(prev_row.get(g), errors="coerce") or 0.0)
        v2 = float(pd.to_numeric(curr_row.get(g), errors="coerce") or 0.0)
        delta = round(v2 - v1, 2)
        per_month = round(delta * (30.4375 / dt_days), 2)
        per_year = round(delta * (365.25 / dt_days), 1)
        warn_lim = GAS_RATE_WARN_MONTHLY[g]
        if per_month >= warn_lim * 2.0:
            flag = "🔴 Hızlı Artış"
            max_flag = "🔴 Hızlı Artış"
        elif per_month >= warn_lim:
            flag = "🟠 Artış İzle"
            if max_flag == "🟢 Normal":
                max_flag = "🟠 Artış İzle"
        elif per_month < 0:
            flag = "🟢 Azalma"
        else:
            flag = "🟢 Stabil"
        rates.append({
            "Gaz": g.upper(),
            "Önceki (ppm)": round(v1, 2),
            "Son (ppm)": round(v2, 2),
            "Δ (ppm)": delta,
            "Δppm / Ay": per_month,
            "Δppm / Yıl": per_year,
            "Durum": flag,
        })

    return {
        "available": True,
        "prev_date": str(prev_row["_dt"].date()),
        "curr_date": str(curr_row["_dt"].date()),
        "dt_days": int(dt_days),
        "overall_flag": max_flag,
        "rates": rates,
    }


def score_dga_component(row: Dict[str, Any]) -> Optional[float]:
    """Son DGA numunesine göre 0–100 arası DGA skoru (IEC 60599 / IEEE C57.104)."""
    if not row:
        return None
    penalties = 0.0
    any_gas = False
    for g, lim in GAS_NORMAL_LIMITS.items():
        val = pd.to_numeric(row.get(g), errors="coerce")
        if pd.isna(val):
            continue
        any_gas = True
        v = float(val)
        if v <= 0:
            continue
        ratio = v / lim
        if g == "c2h2" and v >= 2.0:
            penalties += min(45.0, 15.0 + v * 3.0)
        elif ratio >= 1.5:
            penalties += 25.0
        elif ratio >= 1.0:
            penalties += 14.0
        elif ratio >= 0.7:
            penalties += 6.0
    if not any_gas:
        return None
    return round(max(0.0, 100.0 - penalties), 1)


def score_oil_quality_component(row: Dict[str, Any]) -> Optional[float]:
    """IEC 60422 Yağ Kalitesi (BDV, Asitlik, IFT, Tan δ, Furan 2-FAL) üzerinden 0–100 skor.
    Yalnızca >0 (gerçekten ölçülmüş) alanlar değerlendirilir; hiçbiri yoksa None döner."""
    if not row:
        return None
    scores: List[float] = []

    bdv = pd.to_numeric(row.get("bdv_kv"), errors="coerce")
    if pd.notna(bdv) and float(bdv) > 0:
        b = float(bdv)
        scores.append(100.0 if b >= 60 else (85.0 if b >= 50 else (60.0 if b >= 40 else 25.0)))

    acid = pd.to_numeric(row.get("acidity_mg_koh"), errors="coerce")
    if pd.notna(acid) and float(acid) > 0:
        a = float(acid)
        scores.append(100.0 if a <= 0.10 else (80.0 if a <= 0.15 else (55.0 if a <= 0.25 else 25.0)))

    ift = pd.to_numeric(row.get("ift_mn_m"), errors="coerce")
    if pd.notna(ift) and float(ift) > 0:
        i = float(ift)
        scores.append(100.0 if i >= 35 else (85.0 if i >= 28 else (55.0 if i >= 22 else 25.0)))

    td = pd.to_numeric(row.get("tan_delta_90c"), errors="coerce")
    if pd.notna(td) and float(td) > 0:
        t = float(td)
        scores.append(100.0 if t <= 0.05 else (80.0 if t <= 0.10 else (55.0 if t <= 0.20 else 25.0)))

    furan = pd.to_numeric(row.get("furan_2fal_ppb"), errors="coerce")
    if pd.notna(furan) and float(furan) > 0:
        f = float(furan)
        scores.append(100.0 if f <= 100 else (80.0 if f <= 500 else (50.0 if f <= 1500 else 20.0)))

    if not scores:
        return None
    return round(float(np.mean(scores)), 1)


def score_thermal_component(valid_pct: Optional[float], bushing_p95_spread: Optional[float]) -> Optional[float]:
    """Termal kamera 01.08.2026 sonrası verisinden 0–100 skor.
    Geçerli veri < %50 veya bushing farkı yoksa None döner (sahte skor üretmez)."""
    if valid_pct is None or pd.isna(valid_pct) or float(valid_pct) < 50.0:
        return None
    if bushing_p95_spread is None or pd.isna(bushing_p95_spread):
        return None
    sp = float(bushing_p95_spread)
    if sp <= 3.0:
        return 100.0
    if sp <= 5.0:
        return 85.0
    if sp <= 10.0:
        return 65.0
    if sp <= 15.0:
        return 45.0
    return 25.0


def build_portfolio_health_matrix(
    df_master_transformers: pd.DataFrame,
    df_dga_samples: pd.DataFrame,
    df_thermal_summary: pd.DataFrame,
) -> pd.DataFrame:
    """Tüm portföy trafoları için dürüst, veri kapsamlı CIGRE TB 761 Ön Sağlık Matrisi üretir."""
    if df_master_transformers is None or df_master_transformers.empty:
        return pd.DataFrame()

    th_map: Dict[str, Dict[str, Any]] = {}
    if df_thermal_summary is not None and not df_thermal_summary.empty:
        for _, r in df_thermal_summary.iterrows():
            th_map[str(r.get("Termal Anahtar") or "").strip()] = r.to_dict()

    rows: List[Dict[str, Any]] = []
    for _, tr in df_master_transformers.iterrows():
        pid = str(tr["plant_id"])
        tname = str(tr["name"])
        tkey = str(tr.get("thermal_plant_key") or "").strip()

        # Eşleşen DGA numuneleri
        sub_s = pd.DataFrame()
        if df_dga_samples is not None and not df_dga_samples.empty:
            sub_s = df_dga_samples[
                (df_dga_samples["plant"].astype(str) == pid)
                & (df_dga_samples["trafo_name"].astype(str) == tname)
            ].copy()
            if not sub_s.empty:
                sub_s["_dt"] = pd.to_datetime(sub_s["sample_date"], errors="coerce")
                sub_s = sub_s.sort_values("_dt")

        last_s = sub_s.iloc[-1].to_dict() if not sub_s.empty else None
        rate_info = compute_gas_rates_for_transformer(sub_s)
        rs_pct = compute_moisture_rs_pct(
            last_s.get("h2o") if last_s else None,
            last_s.get("temp_c") if last_s else None,
        )

        sc_dga = score_dga_component(last_s) if last_s else None
        sc_oil = score_oil_quality_component(last_s) if last_s else None
        th_rec = th_map.get(tkey) if tkey else None
        sc_thm = score_thermal_component(
            th_rec.get("Geçerli Veri (%)") if th_rec else None,
            th_rec.get("Bushing P95 Farkı (°C)") if th_rec else None,
        )

        # Ağırlıklar (CIGRE TB 761): DGA 40, Yağ 20, Termal 10, Bushing Tan δ 15 (eksik), OLTC 15 (eksik)
        weighted_sum = 0.0
        avail_weight = 0
        missing: List[str] = ["Bushing Tan δ (%15)", "OLTC/Mekanik (%15)"]

        if sc_dga is not None:
            weighted_sum += sc_dga * 40
            avail_weight += 40
        else:
            missing.insert(0, "DGA (%40)")

        if sc_oil is not None:
            weighted_sum += sc_oil * 20
            avail_weight += 20
        else:
            missing.insert(1, "Yağ Kalitesi (%20)")

        if sc_thm is not None:
            weighted_sum += sc_thm * 10
            avail_weight += 10
        else:
            missing.append("Termal (%10)")

        hi_score = round(weighted_sum / avail_weight, 1) if avail_weight > 0 else None
        if hi_score is None:
            status = "⚪ Veri Eksik"
        elif hi_score >= 85:
            status = "🟢 Çok İyi"
        elif hi_score >= 70:
            status = "🟡 İyi / İzle"
        elif hi_score >= 50:
            status = "🟠 Riskli"
        else:
            status = "🔴 Kritik"

        rows.append({
            "Santral": pid,
            "Trafo": tname,
            "Marka / MVA": f"{tr.get('brand') or '-'} / {tr.get('rated_mva') or '-'} MVA",
            "DGA Numune": int(len(sub_s)),
            "Son DGA Tarihi": str(last_s.get("sample_date") or "-")[:10] if last_s else "-",
            "DGA Skoru": sc_dga,
            "Yağ Kalitesi": sc_oil,
            "Termal Skoru": sc_thm,
            "Gaz Hızı": rate_info["overall_flag"] if rate_info["available"] else "— (Tek/Yok)",
            "%RS (Nem)": f"%{rs_pct}" if rs_pct is not None else "— (Sıcaklık yok)",
            "Ön Sağlık Endeksi": hi_score,
            "Veri Kapsamı (%)": avail_weight,
            "Durum": status,
            "Eksik Bileşenler": ", ".join(missing),
        })

    return pd.DataFrame(rows)
