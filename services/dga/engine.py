"""
DGA Saf Matematiksel Hesaplama ve Teşhis Motoru
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu modül:
- Tamamen saf Python fonksiyonlarından oluşur (Streamlit bağımsızdır, yan etkisi yoktur).
- IEC 60599:2015, IEEE C57.104 (1991/2008/D11d) ve CIGRE TB 296/771 standartlarını uygular.
- Tüm oranlar güvenli (0/0 korumalı) matematiksel operatörlerle hesaplanır.
- Seviye kapısı (IEC 60599 §6.1) ve iki adımlı doğrulama kurallarını işletir.
"""

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Any

from services.dga.limits import LimitsConfig, DEFAULT_LIMITS, COMBUSTIBLE_GASES, ALL_GAS_KEYS, IEEE_2008_CONDITION_LIMITS, DORNENBURG_L1_LIMITS
from services.dga.duval import (
    classify_duval1,
    evaluate_extra_triangle,
    DuvalTriangleResult,
    DuvalPoint,
    ZONE_META,
)


# ==============================================================================
# GÜVENLİ MATEMATİK OPERATÖRLERİ (C1 DÜZELTMESİ)
# ==============================================================================

def safe_ratio(a: Optional[float], b: Optional[float]) -> Optional[float]:
    """
    Güvenli oran hesabı (0/0 durumunu tanımsız 'None' yapar).
    - b > 0 ise a / b
    - a > 0 ve b <= 0 ise math.inf
    - a <= 0 ve b <= 0 ise None (tanımsız — arıza yöntemlerini yanıltmaz)
    """
    if a is None or b is None:
        return None
    if b > 0:
        return a / b
    if a > 0:
        return math.inf
    return None


def lt(x: Optional[float], threshold: float) -> bool:
    """None güvenli küçüktür (<) operatörü. None asla eşik sağlamaz."""
    return x is not None and not math.isinf(x) and x < threshold


def gt(x: Optional[float], threshold: float) -> bool:
    """None güvenli büyüktür (>) operatörü."""
    return x is not None and x > threshold


def between(x: Optional[float], lo: float, hi: float) -> bool:
    """None güvenli aralık [lo, hi) operatörü."""
    return x is not None and not math.isinf(x) and lo <= x < hi


def between_inc(x: Optional[float], lo: float, hi: float) -> bool:
    """None güvenli kapalı aralık [lo, hi] operatörü."""
    return x is not None and not math.isinf(x) and lo <= x <= hi


def fmt_ratio(r: Optional[float], digits: int = 3) -> str:
    """Oran metin temsili."""
    if r is None:
        return "— (0/0)"
    if math.isinf(r):
        return "∞"
    return f"{r:.{digits}f}"


# ==============================================================================
# VERİ SINIFLARI (DATA CONTRACTS)
# ==============================================================================

@dataclass
class GasValue:
    val: Optional[float]
    below_dl: bool = False
    raw: str = ""


@dataclass
class RatioDiagnosis:
    code: str
    name: str
    color: str
    ratios: Dict[str, Optional[float]]
    is_applicable: bool
    status_note: str


@dataclass
class DgaResult:
    # Girdi & Temel Veriler
    gases: Dict[str, float]
    missing_gases: List[str]
    source: str
    treatment_stage: str

    # Seviye Kapısı (IEC 60599 §6.1 - C2)
    gate_passed: bool
    gate_exceeded_gases: List[str]

    # TDCG & Özet Durum
    tdcg: float
    tdcg_status: str           # "normal", "caution", "warning"
    overall_severity: int      # 1: Normal, 2: Dikkat, 3: Uyarı
    overall_status: str        # "normal", "caution", "warning"
    overall_label: str

    # Bireysel Tablolar
    ieee_table: Dict[str, Dict[str, Any]]
    iec_table: Dict[str, Dict[str, Any]]

    # Diagnostik Yöntemler
    iec60599: RatioDiagnosis
    rogers: RatioDiagnosis
    dornenburg: RatioDiagnosis
    cigre: List[Dict[str, Any]]
    co2co: Dict[str, Any]
    o2n2: Dict[str, Any]
    oltc: Dict[str, Any]
    key_gas: Dict[str, Any]
    ieee_2008_condition: Dict[str, Any]

    # Duval Üçgenleri
    duval1: DuvalTriangleResult
    duval2: DuvalTriangleResult
    duval4: DuvalTriangleResult
    duval5: DuvalTriangleResult


# ==============================================================================
# DIAGNOSTIK ALGORİTMALAR
# ==============================================================================

def evaluate_level_gate(gases: Dict[str, float], limits: LimitsConfig) -> Tuple[bool, List[str]]:
    """
    IEC 60599 §6.1 Seviye Kapısı:
    Oran yöntemleri ve diagnostik değerlendirmeler yalnızca en az bir gaz tipik sınırı
    (varsayılan IEC %90 tipik üst sınır) aştığında anlamlı bir arıza yorumu sunar.
    """
    exceeded = []
    for k in ["H2", "CH4", "C2H6", "C2H4", "C2H2"]:
        val = gases.get(k, 0.0)
        lim = limits.iec.get(k)
        if lim and val > lim.hi:
            exceeded.append(f"{k} ({val:.1f} > {lim.hi:.0f})")
    
    return len(exceeded) > 0, exceeded


def evaluate_iec60599(g: Dict[str, float], gate_passed: bool) -> RatioDiagnosis:
    """IEC 60599 Tablo 1 Oran Teşhisi."""
    r1 = safe_ratio(g.get("C2H2"), g.get("C2H4"))
    r2 = safe_ratio(g.get("CH4"), g.get("H2"))
    r3 = safe_ratio(g.get("C2H4"), g.get("C2H6"))

    ratios = {"C2H2/C2H4": r1, "CH4/H2": r2, "C2H4/C2H6": r3}

    if not gate_passed:
        return RatioDiagnosis(
            code="NORMAL",
            name="Normal Seviyelerde — Arıza Yorumu Anlamlı Değil (IEC 60599 §6.1)",
            color="#27ae60",
            ratios=ratios,
            is_applicable=False,
            status_note="Gaz konsantrasyonları tipik sınırların altında olduğundan oran yorumu yapılmaz."
        )

    code = "ND"
    name = "Tanımsız Bölge (Eşleşme Yok)"
    color = "#95a5a6"

    # Tablo 1 kuralları (sırayla)
    if lt(r2, 0.1) and lt(r3, 0.2):
        code = "PD"
        name = "Kısmi Boşalma (Partial Discharge)"
        color = "#8e44ad"
    elif gt(r1, 1.0) and between_inc(r2, 0.1, 0.5) and gt(r3, 1.0):
        code = "D1"
        name = "Düşük Enerjili Deşarj (Kıvılcım)"
        color = "#2980b9"
    elif between_inc(r1, 0.6, 2.5) and between_inc(r2, 0.1, 1.0) and gt(r3, 2.0):
        code = "D2"
        name = "Yüksek Enerjili Deşarj (Ark)"
        color = "#c0392b"
    elif gt(r2, 1.0) and lt(r3, 1.0):
        code = "T1"
        name = "Termal Arıza T1 (<300°C)"
        color = "#27ae60"
    elif lt(r1, 0.1) and gt(r2, 1.0) and between_inc(r3, 1.0, 4.0):
        code = "T2"
        name = "Termal Arıza T2 (300–700°C)"
        color = "#16a085"
    elif lt(r1, 0.2) and gt(r2, 1.0) and gt(r3, 4.0):
        code = "T3"
        name = "Termal Arıza T3 (>700°C)"
        color = "#d35400"

    return RatioDiagnosis(
        code=code,
        name=name,
        color=color,
        ratios=ratios,
        is_applicable=True,
        status_note="IEC 60599 Tablo 1 oran yöntemi değerlendirmesi."
    )


def evaluate_rogers(g: Dict[str, float], gate_passed: bool) -> RatioDiagnosis:
    """
    Rogers Oran Teşhisi (IEEE C57.104-1991 Tablo 5 - Karar D1).
    R1: CH4/H2, R2: C2H2/C2H4, R3: C2H4/C2H6
    """
    r1 = safe_ratio(g.get("CH4"), g.get("H2"))
    r2 = safe_ratio(g.get("C2H2"), g.get("C2H4"))
    r3 = safe_ratio(g.get("C2H4"), g.get("C2H6"))

    ratios = {"CH4/H2": r1, "C2H2/C2H4": r2, "C2H4/C2H6": r3}

    if not gate_passed:
        return RatioDiagnosis(
            code="NORMAL",
            name="Normal Seviyelerde — Arıza Yorumu Anlamlı Değil (Kaynak Teyidi Bekliyor: IEEE 1991 Tablo 5)",
            color="#27ae60",
            ratios=ratios,
            is_applicable=False,
            status_note="Gaz konsantrasyonları tipik sınırların altında."
        )

    code = "ND"
    name = "Tanımsız (Rogers Tablosunda Karşılığı Yok)"
    color = "#95a5a6"

    # IEEE 1991 Tablo 5 kuralları
    if lt(r2, 0.1) and between_inc(r1, 0.1, 1.0) and lt(r3, 1.0):
        code = "Case 0"
        name = "Case 0 — Ünite Normal"
        color = "#27ae60"
    elif lt(r2, 0.1) and lt(r1, 0.1) and lt(r3, 1.0):
        code = "Case 1"
        name = "Case 1 — Düşük Enerji Yoğunluklu Ark / Kısmi Boşalma (PD)"
        color = "#8e44ad"
    elif between_inc(r2, 0.1, 3.0) and between_inc(r1, 0.1, 1.0) and gt(r3, 3.0):
        code = "Case 2"
        name = "Case 2 — Yüksek Enerjili Boşalma / Güç Arkı"
        color = "#c0392b"
    elif lt(r2, 0.1) and between_inc(r1, 0.1, 1.0) and between_inc(r3, 1.0, 3.0):
        code = "Case 3"
        name = "Case 3 — Düşük Sıcaklıklı Termal Arıza (<300°C)"
        color = "#27ae60"
    elif lt(r2, 0.1) and gt(r1, 1.0) and between_inc(r3, 1.0, 3.0):
        code = "Case 4"
        name = "Case 4 — Termal Arıza (300–700°C)"
        color = "#16a085"
    elif lt(r2, 0.1) and gt(r1, 1.0) and gt(r3, 3.0):
        code = "Case 5"
        name = "Case 5 — Termal Arıza (>700°C)"
        color = "#d35400"

    return RatioDiagnosis(
        code=code,
        name=name,
        color=color,
        ratios=ratios,
        is_applicable=True,
        status_note="IEEE C57.104-1991 Tablo 5 (Kaynak teyidi bekliyor)."
    )


def evaluate_dornenburg(g: Dict[str, float]) -> RatioDiagnosis:
    """
    Dörnenburg Oran Teşhisi (IEEE C57.104-1991 Tablo 4 — Karar D3: İki Adımlı Doğrulama).
    """
    r1 = safe_ratio(g.get("CH4"), g.get("H2"))
    r2 = safe_ratio(g.get("C2H2"), g.get("C2H4"))
    r3 = safe_ratio(g.get("C2H2"), g.get("CH4"))
    r4 = safe_ratio(g.get("C2H6"), g.get("C2H2"))

    ratios = {"CH4/H2": r1, "C2H2/C2H4": r2, "C2H2/CH4": r3, "C2H6/C2H2": r4}

    # Adım 1: H2, CH4, C2H4, C2H2'den en az biri 2*L1'i aşmalı
    step1_passed = any(g.get(k, 0.0) > 2.0 * DORNENBURG_L1_LIMITS[k] for k in ["H2", "CH4", "C2H4", "C2H2"])

    if not step1_passed:
        return RatioDiagnosis(
            code="UYGULANAMAZ",
            name="Yöntem Uygulanamaz — Gaz Seviyeleri 2×L1 Eşiğinin Altında",
            color="#95a5a6",
            ratios=ratios,
            is_applicable=False,
            status_note="Dörnenburg ön koşulu: H₂, CH₄, C₂H₄ veya C₂H₂ gazlarından biri 2×L1 eşiğini aşmalıdır."
        )

    # Adım 2: Dörnenburg oran tablosu
    code = "ND"
    name = "Tanımsız / Karışık Durum"
    color = "#95a5a6"

    if gt(r1, 1.0) and lt(r2, 0.75) and lt(r3, 0.3) and gt(r4, 0.4):
        code = "TERMAL"
        name = "Termal Bozunma / Aşırı Isınma"
        color = "#d35400"
    elif lt(r1, 0.1) and lt(r3, 0.3) and gt(r4, 0.4):
        code = "PD"
        name = "Kısmi Boşalma / Korona"
        color = "#8e44ad"
    elif between(r1, 0.1, 1.0) and gt(r2, 0.75) and gt(r3, 0.3) and lt(r4, 0.4):
        code = "ARK"
        name = "Elektriksel Deşarj / Ark"
        color = "#c0392b"

    return RatioDiagnosis(
        code=code,
        name=name,
        color=color,
        ratios=ratios,
        is_applicable=True,
        status_note="IEEE C57.104-1991 Tablo 4 uyarınca hesaplanmıştır."
    )


def evaluate_co2co(g: Dict[str, float]) -> Dict[str, Any]:
    """
    CO2/CO Oranı ve Selüloz Yaşlanma Analizi (IEC 60599 §5.5).
    Geçerlilik şartı: CO > 500 ppm VE CO2 > 5000 ppm.
    """
    co = g.get("CO", 0.0)
    co2 = g.get("CO2", 0.0)
    r = safe_ratio(co2, co)
    valid = (co > 500.0 and co2 > 5000.0)

    if not valid:
        return {
            "ratio": r,
            "ratio_str": fmt_ratio(r, 2),
            "valid": False,
            "status": "na",
            "label": "Yetersiz Seviye (CO ≤ 500 veya CO₂ ≤ 5000)",
            "desc": "CO ve CO₂ konsantrasyonları yeterli seviyede olmadığından oran anlamlı bir selüloz teşhisi üretmez.",
            "color": "#64748b"
        }

    if r is not None and r < 3.0:
        return {
            "ratio": r,
            "ratio_str": fmt_ratio(r, 2),
            "valid": True,
            "status": "warning",
            "label": "Uyarı — CO₂/CO < 3 (Selüloz Aşırı Isınması)",
            "desc": "Kağıt yalıtımı aşırı ısınmaya ve termal bozulmaya maruz kalmaktadır (katı izolasyon arızası).",
            "color": "#c0392b"
        }
    elif r is not None and r > 10.0:
        return {
            "ratio": r,
            "ratio_str": fmt_ratio(r, 2),
            "valid": True,
            "status": "caution",
            "label": "Dikkat — CO₂/CO > 10 (Ilımlı Yaşlanma)",
            "desc": "Düşük sıcaklıkta uzun süreli ılımlı ısınma veya normal kağıt yaşlanması.",
            "color": "#e67e22"
        }
    elif r is not None and r >= 7.0:
        return {
            "ratio": r,
            "ratio_str": fmt_ratio(r, 2),
            "valid": True,
            "status": "normal",
            "label": "Normal — 7 ≤ CO₂/CO ≤ 10",
            "desc": "Katı yalıtımda anormal termal gerilme gözlenmemektedir.",
            "color": "#27ae60"
        }
    else:
        return {
            "ratio": r,
            "ratio_str": fmt_ratio(r, 2),
            "valid": True,
            "status": "caution",
            "label": "Dikkat — 3–7 (Doğrulanmamış Alt Bant)",
            "desc": "Orta düzey kağıt yaşlanması şüphesi.",
            "color": "#e67e22"
        }


def evaluate_cigre(g: Dict[str, float], gate_passed: bool, co2co_res: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    CIGRE TB 296 Anahtar Oranları (C6 iç tutarlılık kapısı ile).
    """
    kr1 = safe_ratio(g.get("C2H2"), g.get("C2H6"))
    kr2 = safe_ratio(g.get("H2"), g.get("CH4"))
    kr3 = safe_ratio(g.get("C2H4"), g.get("C2H6"))
    kr4 = safe_ratio(g.get("CO2"), g.get("CO"))
    kr5 = safe_ratio(g.get("C2H2"), g.get("H2"))

    c2h2_val = g.get("C2H2", 0.0)

    # kr4 yalnızca co2co_res['valid'] ise bayrak yakar
    kr4_flag = bool(co2co_res.get("valid", False) and kr4 is not None and (kr4 > 10.0 or kr4 < 3.0))

    # Diğer gaz oranları seviye kapısı geçtiyse bayrak yakabilir
    kr1_flag = bool(gate_passed and kr1 is not None and kr1 > 1.0)
    kr2_flag = bool(gate_passed and kr2 is not None and kr2 > 10.0)
    kr3_flag = bool(gate_passed and kr3 is not None and kr3 > 1.0)
    kr5_flag = bool(gate_passed and kr5 is not None and kr5 > 2.0 and c2h2_val > 30.0)

    return [
        {
            "num": 1,
            "ratio_name": "C₂H₂/C₂H₆",
            "val_str": fmt_ratio(kr1),
            "flag": kr1_flag,
            "indicator": "Deşarj / Ark Belirtisi",
            "detail": "C₂H₂/C₂H₆ > 1 olması elektriksel ark aktivitesine işaret eder."
        },
        {
            "num": 2,
            "ratio_name": "H₂/CH₄",
            "val_str": fmt_ratio(kr2),
            "flag": kr2_flag,
            "indicator": "Kısmi Boşalma (PD)",
            "detail": "H₂/CH₄ > 10 olması korona veya kısmi boşalmaya işaret eder."
        },
        {
            "num": 3,
            "ratio_name": "C₂H₄/C₂H₆",
            "val_str": fmt_ratio(kr3),
            "flag": kr3_flag,
            "indicator": "Yağda Termal Arıza",
            "detail": "C₂H₄/C₂H₆ > 1 olması yüksek sıcaklıklı yağ ısınmasına işaret eder."
        },
        {
            "num": 4,
            "ratio_name": "CO₂/CO",
            "val_str": fmt_ratio(kr4),
            "flag": kr4_flag,
            "indicator": "Selüloz Yaşlanması / Karbonlaşma",
            "detail": "CO₂/CO > 10 veya < 3 olması kağıt izolasyonu bozulmasını gösterir."
        },
        {
            "num": 5,
            "ratio_name": "C₂H₂/H₂",
            "val_str": fmt_ratio(kr5),
            "flag": kr5_flag,
            "indicator": "OLTC Bölmesinden Yağ Sızıntısı",
            "detail": "C₂H₂/H₂ > 2 ve C₂H₂ > 30 ppm olması kademe değiştiriciden ana tanka sızıntı şüphesidir."
        }
    ]


# ==============================================================================
# ANA ANALİZ FONKSİYONU (analyze_dga)
# ==============================================================================

def analyze_dga(
    gases_input: Dict[str, Any],
    source: str = "main",
    treatment_stage: str = "yok",
    limits: Optional[LimitsConfig] = None
) -> DgaResult:
    """
    DGA Saf Hesaplama ve Teşhis Fonksiyonu.
    Streamlit bağımsızdır. Girdileri değerlendirip eksiksiz DgaResult döndürür.
    """
    if limits is None:
        limits = DEFAULT_LIMITS

    # 1. Gaz Değerlerini Parse Et ve Eksikleri Belirle
    clean_gases: Dict[str, float] = {}
    missing_gases: List[str] = []

    for k in ALL_GAS_KEYS:
        val = gases_input.get(k)
        if val is None or val == "":
            missing_gases.append(k)
            clean_gases[k] = 0.0
            continue
        try:
            fval = float(val)
        except (ValueError, TypeError):
            missing_gases.append(k)
            clean_gases[k] = 0.0
            continue
        # P0-5: NaN ölçülmemiş sayılır (sessiz 0.0 gömülmez; kayıp izi korunur).
        if isinstance(fval, float) and math.isnan(fval):
            missing_gases.append(k)
            clean_gases[k] = 0.0
            continue
        clean_gases[k] = fval

    # 2. TDCG (Yanıcı Gazlar Toplamı)
    tdcg = sum(clean_gases.get(k, 0.0) for k in COMBUSTIBLE_GASES)
    tdcg = round(tdcg, 2)

    if tdcg < 700.0:
        tdcg_status = "normal"
    elif tdcg <= 1900.0:
        tdcg_status = "caution"
    else:
        tdcg_status = "warning"

    # 3. Seviye Kapısı Kontrolü (IEC 60599 §6.1)
    gate_passed, gate_exceeded = evaluate_level_gate(clean_gases, limits)

    # 4. Bireysel Gaz Limit Kontrolleri (IEEE D11d & IEC)
    ieee_table: Dict[str, Dict[str, Any]] = {}
    iec_table: Dict[str, Dict[str, Any]] = {}

    worst_sev = 1 # 1: normal, 2: caution, 3: warning

    for k in ["H2", "CH4", "CO", "C2H6", "C2H4", "C2H2"]:
        v = clean_gases.get(k, 0.0)
        lim_ieee = limits.ieee.get(k)
        if lim_ieee:
            if v < lim_ieee.n:
                st_code, st_lbl = "normal", "Normal"
                sev = 1
            elif v <= lim_ieee.c:
                st_code, st_lbl = "caution", "Dikkat"
                sev = 2
            else:
                st_code, st_lbl = "warning", "Uyarı"
                sev = 3
            if sev > worst_sev:
                worst_sev = sev
            ieee_table[k] = {"val": v, "status": st_code, "label": st_lbl, "n": lim_ieee.n, "c": lim_ieee.c}

    for k in ["H2", "CH4", "CO", "C2H6", "C2H4", "C2H2", "CO2"]:
        v = clean_gases.get(k, 0.0)
        lim_iec = limits.iec.get(k)
        if lim_iec:
            if v <= lim_iec.hi:
                st_code, st_lbl = "normal", f"Normal (≤ {lim_iec.hi:.0f})"
                sev = 1
            else:
                st_code, st_lbl = "caution", f"Yüksek (> {lim_iec.hi:.0f})"
                sev = 2
            if sev > worst_sev:
                worst_sev = sev
            iec_table[k] = {"val": v, "status": st_code, "label": st_lbl, "hi": lim_iec.hi}

    # TDCG ciddiyeti
    tdcg_sev = {"normal": 1, "caution": 2, "warning": 3}[tdcg_status]
    if tdcg_sev > worst_sev:
        worst_sev = tdcg_sev

    # CO2/CO
    co2co_res = evaluate_co2co(clean_gases)
    if co2co_res["valid"]:
        c_sev = {"normal": 1, "caution": 2, "warning": 3, "na": 1}.get(co2co_res["status"], 1)
        if c_sev > worst_sev:
            worst_sev = c_sev

    # O2/N2
    n2_val = clean_gases.get("N2", 0.0)
    o2_val = clean_gases.get("O2", 0.0)
    o2n2_r = safe_ratio(o2_val, n2_val)
    if n2_val <= 0:
        o2n2_res = {"ratio": None, "ratio_str": "—", "status": "na", "label": "Tanımsız"}
    elif o2n2_r is not None and o2n2_r < 0.3:
        o2n2_res = {"ratio": o2n2_r, "ratio_str": fmt_ratio(o2n2_r, 2), "status": "caution", "label": "Düşük (<0.3)"}
        if 2 > worst_sev:
            worst_sev = 2
    else:
        o2n2_res = {"ratio": o2n2_r, "ratio_str": fmt_ratio(o2n2_r, 2), "status": "normal", "label": "Normal (≥0.3)"}

    # OLTC
    h2_val = clean_gases.get("H2", 0.0)
    c2h2_val = clean_gases.get("C2H2", 0.0)
    oltc_r = safe_ratio(c2h2_val, h2_val)
    oltc_flag = (oltc_r is not None and oltc_r >= 3.0)
    oltc_res = {
        "ratio": oltc_r,
        "ratio_str": fmt_ratio(oltc_r, 2),
        "flag": oltc_flag,
        "label": "Olası Sızıntı (C₂H₂/H₂ ≥ 3)" if oltc_flag else "Sızıntı Belirtisi Yok"
    }

    # Key Gas
    comb_dict = {k: clean_gases.get(k, 0.0) for k in COMBUSTIBLE_GASES}
    dom_gas = max(comb_dict, key=comb_dict.get) if any(comb_dict.values()) else None
    dom_val = comb_dict.get(dom_gas, 0.0) if dom_gas else 0.0
    kg_interp = "Belirgin arıza gazı yok"
    if tdcg > 0:
        if c2h2_val > 0 and clean_gases.get("H2", 0.0) >= dom_val * 0.6 and c2h2_val >= clean_gases.get("C2H4", 0.0) * 0.3:
            kg_interp = "Yüksek enerjili elektriksel ark"
        elif dom_gas == "C2H4":
            kg_interp = "Aşırı ısınmış trafo yağı"
        elif dom_gas == "CO":
            kg_interp = "Aşırı ısınmış selüloz (kağıt yalıtımı)"
        elif dom_gas == "H2":
            kg_interp = "Korona veya kısmi deşarj"
        elif dom_gas == "CH4":
            kg_interp = "Düşük sıcaklıklı termal yağ arızası"
        elif dom_gas == "C2H6":
            kg_interp = "Ilımlı termal ısınma"
    key_gas_res = {"dom": dom_gas, "interp": kg_interp, "total_comb": tdcg}

    # IEEE C57.104-2008 Condition Sınıflaması
    cond_overall = 1
    cond_per = {}
    for k in ["H2", "CH4", "C2H2", "C2H4", "C2H6", "CO", "CO2"]:
        v = clean_gases.get(k, 0.0)
        lims = IEEE_2008_CONDITION_LIMITS[k]
        if v <= lims[0]:   c_val = 1
        elif v <= lims[1]: c_val = 2
        elif v <= lims[2]: c_val = 3
        else:              c_val = 4
        cond_per[k] = c_val
        if c_val > cond_overall: cond_overall = c_val
    
    tdcg_lims = IEEE_2008_CONDITION_LIMITS["TDCG"]
    if tdcg <= tdcg_lims[0]:   tdcg_cond_val = 1
    elif tdcg <= tdcg_lims[1]: tdcg_cond_val = 2
    elif tdcg <= tdcg_lims[2]: tdcg_cond_val = 3
    else:                      tdcg_cond_val = 4
    cond_per["TDCG"] = tdcg_cond_val
    if tdcg_cond_val > cond_overall: cond_overall = tdcg_cond_val

    drivers = [k for k, val in cond_per.items() if val == cond_overall]
    ieee_cond_res = {
        "overall": cond_overall,
        "per_gas": cond_per,
        "drivers": drivers,
        "label": f"Durum {cond_overall} (" + {1: "Normal", 2: "Dikkat", 3: "Uyarı", 4: "Aşırı Tehlike"}[cond_overall] + ")"
    }

    # Diagnostik Yöntemler
    iec_res = evaluate_iec60599(clean_gases, gate_passed)
    rogers_res = evaluate_rogers(clean_gases, gate_passed)
    dorn_res = evaluate_dornenburg(clean_gases)
    cigre_res = evaluate_cigre(clean_gases, gate_passed, co2co_res)

    # Duval Üçgeni 1
    ch4_v = clean_gases.get("CH4", 0.0)
    c2h4_v = clean_gases.get("C2H4", 0.0)
    c2h2_v = clean_gases.get("C2H2", 0.0)
    d1_cls = classify_duval1(ch4_v, c2h4_v, c2h2_v)

    if d1_cls is None:
        duval1_res = DuvalTriangleResult(
            key="T1",
            title="Duval Üçgeni 1 (Klasik)",
            axes=("% CH₄", "% C₂H₄", "% C₂H₂"),
            total_gas=0.0,
            point=None,
            zone="ND",
            zone_name="Yetersiz Gaz (0 ppm)",
            color="#95a5a6",
            is_applicable=False,
            status_note="İlgili 3 gazın toplamı sıfır."
        )
        t1_zone = None
    else:
        z_code, pa, pb, pc = d1_cls
        z_meta = ZONE_META.get(z_code, {"name": z_code, "col": "#95a5a6"})
        is_app = gate_passed
        note = "IEC 60599 Ek B uyarınca hesaplanmıştır." if is_app else "Normal seviyelerde — IEC 60599 §6.1 uyarınca arıza yorumu anlamlı değil."
        duval1_res = DuvalTriangleResult(
            key="T1",
            title="Duval Üçgeni 1 (Klasik)",
            axes=("% CH₄", "% C₂H₄", "% C₂H₂"),
            total_gas=ch4_v + c2h4_v + c2h2_v,
            point=DuvalPoint(pa=pa, pb=pb, pc=pc),
            zone=z_code,
            zone_name=z_meta["name"],
            color=z_meta["col"] if is_app else "#95a5a6",
            is_applicable=is_app,
            status_note=note
        )
        t1_zone = z_code

    # Ek Duval Üçgenleri (2, 4, 5)
    duval2_res = evaluate_extra_triangle("T2", clean_gases, source=source, t1_zone=t1_zone, gate_passed=gate_passed)
    duval4_res = evaluate_extra_triangle("T4", clean_gases, source=source, t1_zone=t1_zone, gate_passed=gate_passed)
    duval5_res = evaluate_extra_triangle("T5", clean_gases, source=source, t1_zone=t1_zone, gate_passed=gate_passed)

    # Genel Durum Etiketi
    status_map = {1: ("normal", "Normal (Olumsuz Durum Yok)"), 2: ("caution", "Dikkat (İzleme Önerilir)"), 3: ("warning", "Uyarı (Aktif Gazlanma / Alarm)")}
    st_code, st_lbl = status_map[worst_sev]

    return DgaResult(
        gases=clean_gases,
        missing_gases=missing_gases,
        source=source,
        treatment_stage=treatment_stage,
        gate_passed=gate_passed,
        gate_exceeded_gases=gate_exceeded,
        tdcg=tdcg,
        tdcg_status=tdcg_status,
        overall_severity=worst_sev,
        overall_status=st_code,
        overall_label=st_lbl,
        ieee_table=ieee_table,
        iec_table=iec_table,
        iec60599=iec_res,
        rogers=rogers_res,
        dornenburg=dorn_res,
        cigre=cigre_res,
        co2co=co2co_res,
        o2n2=o2n2_res,
        oltc=oltc_res,
        key_gas=key_gas_res,
        ieee_2008_condition=ieee_cond_res,
        duval1=duval1_res,
        duval2=duval2_res,
        duval4=duval4_res,
        duval5=duval5_res
    )
