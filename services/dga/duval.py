"""
Duval Üçgenleri (1, 2, 4, 5) Geometrisi ve Tanı Modülü
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu modül:
- Duval Üçgeni 1 (IEC 60599 Ek B)
- Duval Üçgeni 2 (OLTC için — Duval 2008)
- Duval Üçgeni 4 (Düşük sıcaklık arızaları — Duval 2008 / CIGRE TB 771)
- Duval Üçgeni 5 (Termal arıza ve karbonlaşma — Duval 2008 / CIGRE TB 771)
geometrik poligonlarını ve nokta-içinde-poligon (ray-casting) algoritmalarını içerir.
"""

from dataclasses import dataclass
from typing import Dict, List, Tuple, Optional, Any


@dataclass
class DuvalPoint:
    pa: float
    pb: float
    pc: float


@dataclass
class DuvalTriangleResult:
    key: str
    title: str
    axes: Tuple[str, str, str]
    total_gas: float
    point: Optional[DuvalPoint]
    zone: str
    zone_name: str
    color: str
    is_applicable: bool
    status_note: str


# Bölge Tanım ve Renkleri
ZONE_META: Dict[str, Dict[str, str]] = {
    "PD": {"name": "PD — Kısmi Boşalma (Partial Discharge)", "col": "#8e44ad"},
    "D1": {"name": "D1 — Düşük Enerjili Deşarj (Kıvılcım)", "col": "#2980b9"},
    "D2": {"name": "D2 — Yüksek Enerjili Deşarj (Ark)", "col": "#c0392b"},
    "T1": {"name": "T1 — Termal Arıza <300°C", "col": "#27ae60"},
    "T2": {"name": "T2 — Termal Arıza 300–700°C", "col": "#16a085"},
    "T3": {"name": "T3 — Termal Arıza >700°C", "col": "#d35400"},
    "DT": {"name": "DT — Termal + Elektriksel Karışık", "col": "#7f8c8d"},
    "N":  {"name": "N — Normal Çalışma (Normal Operation)", "col": "#1c8c4a"},
    "X1": {"name": "X1 — D1 Arkı / Termal Gelişiyor", "col": "#e67e22"},
    "X3": {"name": "X3 — T2/T3 Gelişiyor (Koklaşma)", "col": "#9b59b6"},
    "O":  {"name": "O — Aşırı Isınma (Overheating)", "col": "#2e86c1"},
    "S":  {"name": "S — Gaz Salınımı (Stray Gassing)", "col": "#1abc9c"},
    "C":  {"name": "C — Selüloz Karbonizasyonu", "col": "#34495e"},
    "ND": {"name": "ND — Tanımsız / Eşleşme Yok", "col": "#95a5a6"},
}


# ==============================================================================
# 1. DUVAL ÜÇGENİ 1 SINIFLAMASI
# ==============================================================================

def classify_duval1(ch4: float, c2h4: float, c2h2: float) -> Optional[Tuple[str, float, float, float]]:
    """
    Duval 1 kural tabanlı arıza sınıflandırması (IEC 60599 Ek B).
    Dönüş: (zone_code, %CH4, %C2H4, %C2H2) veya None (toplam gaz <= 0 ise).
    """
    total = ch4 + c2h4 + c2h2
    if total <= 0:
        return None

    a = (ch4 / total) * 100.0   # % CH4
    b = (c2h4 / total) * 100.0  # % C2H4
    c = (c2h2 / total) * 100.0  # % C2H2

    if a >= 98.0:
        zone = "PD"
    elif c < 4.0:
        if b < 20.0:
            zone = "T1"
        elif b < 50.0:
            zone = "T2"
        else:
            zone = "T3"
    elif c < 13.0:
        if b >= 50.0:
            zone = "T3"
        else:
            zone = "DT"
    else:
        if b < 23.0:
            zone = "D1"
        elif c >= 29.0:
            zone = "D2"
        elif b < 40.0:
            zone = "D2"
        elif b < 50.0:
            zone = "DT"
        else:
            zone = "T3" if c < 15.0 else "DT"

    return zone, a, b, c


# Duval 1 Görselleştirme Poligonları (%CH4, %C2H4, %C2H2)
# Ternary düzlemde tam uyumlu koordinatlar
DUVAL1_POLYGONS: Dict[str, List[List[Tuple[float, float, float]]]] = {
    "PD": [
        [(100.0, 0.0, 0.0), (98.0, 2.0, 0.0), (98.0, 0.0, 2.0)]
    ],
    "T1": [
        [(98.0, 2.0, 0.0), (80.0, 20.0, 0.0), (76.0, 20.0, 4.0), (96.0, 0.0, 4.0), (98.0, 0.0, 2.0)]
    ],
    "T2": [
        [(80.0, 20.0, 0.0), (50.0, 50.0, 0.0), (46.0, 50.0, 4.0), (76.0, 20.0, 4.0)]
    ],
    "T3": [
        [(50.0, 50.0, 0.0), (0.0, 100.0, 0.0), (0.0, 85.0, 15.0), (35.0, 50.0, 15.0)]
    ],
    "D1": [
        [(87.0, 0.0, 13.0), (64.0, 23.0, 13.0), (0.0, 23.0, 77.0), (0.0, 0.0, 100.0)]
    ],
    "D2": [
        [(64.0, 23.0, 13.0), (47.0, 40.0, 13.0), (31.0, 40.0, 29.0), (0.0, 71.0, 29.0), (0.0, 23.0, 77.0)]
    ],
    "DT": [
        [(96.0, 0.0, 4.0), (87.0, 0.0, 13.0), (47.0, 40.0, 13.0), (31.0, 40.0, 29.0), (0.0, 71.0, 29.0), (0.0, 85.0, 15.0), (35.0, 50.0, 15.0), (46.0, 50.0, 4.0)]
    ]
}


# ==============================================================================
# 2. DUVAL 2 / 4 / 5 POLİGONLARI VE GEOMETRİSİ (HTML ile %100 Birebir)
# ==============================================================================

def _make_poly(a_list: List[float], b_list: List[float], c_list: List[float]) -> List[Tuple[float, float, float]]:
    return [(a_list[i], b_list[i], c_list[i]) for i in range(len(a_list))]


TRIANGLES_CONFIG: Dict[str, Any] = {
    "T2": {
        "title": "Duval Üçgeni 2 (OLTC Kademe Değiştirici)",
        "gases": ("CH4", "C2H2", "C2H4"),
        "axes": ("% CH₄", "% C₂H₂", "% C₂H₄"),
        "order": ["D1", "N", "X1", "X3", "T2", "T3"],
        "zones": {
            "D1": [_make_poly([0,19,19,2,2,0,0], [100,81,75,92,75,77,100], [0,0,6,6,23,23,0])],
            "N":  [_make_poly([19,19,2,2,19], [58,75,92,75,58], [23,6,6,23,23])],
            "X1": [_make_poly([77,19,19,100,77], [0,58,81,0,0], [23,23,0,0,23])],
            "X3": [_make_poly([0,0,62,0], [15,77,15,15], [85,23,23,85])],
            "T2": [_make_poly([77,62,35,50,77], [0,15,15,0,0], [23,23,50,50,23])],
            "T3": [_make_poly([50,35,0,0,50], [0,15,15,0,0], [50,50,85,100,50])]
        }
    },
    "T4": {
        "title": "Duval Üçgeni 4 (Düşük Sıcaklık / Stray Gassing)",
        "gases": ("H2", "C2H6", "CH4"),
        "axes": ("% H₂", "% C₂H₆", "% CH₄"),
        "order": ["PD", "O", "C", "S"],
        "zones": {
            "PD": [_make_poly([98,97,84,85,98], [0,1,1,0,0], [2,2,15,15,2])],
            "O":  [_make_poly([0,0,9,9,0], [100,30,30,91,100], [0,70,61,0,0])],
            "C":  [_make_poly([0,0,64,40,15,15,0], [30,0,0,24,24,30,30], [70,100,36,36,61,55,70])],
            "S":  [_make_poly([9,9,15,15,40,64,85,84,97,98,100,56,9], [44,30,30,24,24,0,0,1,1,0,0,44,44], [47,61,55,61,36,36,15,15,2,2,0,0,47])]
        }
    },
    "T5": {
        "title": "Duval Üçgeni 5 (Termal Arıza ve Karbonlaşma)",
        "gases": ("CH4", "C2H6", "C2H4"),
        "axes": ("% CH₄", "% C₂H₆", "% C₂H₄"),
        "order": ["O", "S", "PD", "T2", "C", "T3"],
        "zones": {
            "O":  [
                _make_poly([0,0,36,46,0], [100,90,54,54,100], [0,10,10,0,0]),
                _make_poly([85,76,90,100,98,97,85,85], [14,14,0,0,2,2,14,14], [1,10,10,0,0,1,1,1])
            ],
            "S":  [_make_poly([46,36,76,86,46], [54,54,14,14,54], [0,10,10,0,0])],
            "PD": [_make_poly([86,85,97,98,86], [14,14,2,2,14], [0,1,1,0,0])],
            "T2": [_make_poly([90,78,53,65,90], [0,12,12,0,0], [10,10,35,35,10])],
            "C":  [_make_poly([78,60,0,16,36,38,78], [12,30,30,14,14,12,12], [10,10,70,70,50,50,10])],
            "T3": [
                _make_poly([0,0,35,0], [65,30,30,65], [35,70,35,35]),
                _make_poly([0,0,65,53,38,36,16,0], [30,0,0,12,12,14,14,30], [70,100,35,35,50,50,70,70])
            ]
        }
    }
}


def _point_on_segment(
    pt: Tuple[float, float],
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    eps: float = 1e-7
) -> bool:
    """2B noktanın doğru parçası [p1, p2] üzerinde (köşeler dahil) olup olmadığını sınar."""
    px, py = pt
    x1, y1 = p1
    x2, y2 = p2
    cross = abs((px - x1) * (y2 - y1) - (py - y1) * (x2 - x1))
    if cross > eps:
        return False
    dot = (px - x1) * (px - x2) + (py - y1) * (py - y2)
    return dot <= eps


def _point_in_polygon(pt: Tuple[float, float], poly: List[Tuple[float, float]]) -> bool:
    """Ray-casting algoritması ile 2B noktanın poligon içinde veya sınırında olup olmadığını sınar."""
    n = len(poly)
    if n == 0:
        return False

    # Önce kenar / köşe üzerindelik kontrolü (0 ppm gaz sınır durumları için)
    for i in range(n):
        if _point_on_segment(pt, poly[i], poly[(i + 1) % n]):
            return True

    inside = False
    j = n - 1
    px, py = pt
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def _ternary_to_2d(a: float, b: float, c: float) -> Tuple[float, float]:
    """Ternary koordinatları (a, b, c) sınıflandırma amaçlı 2B düzleme izdüşürür."""
    return (a * 0.5 + c, a)


def classify_triangle_pip(tri_key: str, pa: float, pb: float, pc: float) -> str:
    """Duval 2/4/5 için poligon ray-casting ile bölge kodunu tespit eder."""
    if tri_key not in TRIANGLES_CONFIG:
        return "ND"

    cfg = TRIANGLES_CONFIG[tri_key]
    pt_2d = _ternary_to_2d(pa, pb, pc)

    for code in cfg["order"]:
        polys = cfg["zones"].get(code, [])
        for poly in polys:
            poly_2d = [_ternary_to_2d(v[0], v[1], v[2]) for v in poly]
            if _point_in_polygon(pt_2d, poly_2d):
                return code

    return "ND"


def evaluate_extra_triangle(
    tri_key: str,
    gases: Dict[str, float],
    source: str = "main",
    t1_zone: Optional[str] = None,
    gate_passed: bool = True
) -> DuvalTriangleResult:
    """Duval 2, 4 veya 5 üçgenini hesaplar ve uygulanabilirlik şartlarını denetler."""
    cfg = TRIANGLES_CONFIG[tri_key]
    g1, g2, g3 = cfg["gases"]
    v1 = gases.get(g1, 0.0)
    v2 = gases.get(g2, 0.0)
    v3 = gases.get(g3, 0.0)
    total = v1 + v2 + v3

    if total <= 0:
        return DuvalTriangleResult(
            key=tri_key,
            title=cfg["title"],
            axes=cfg["axes"],
            total_gas=0.0,
            point=None,
            zone="ND",
            zone_name="Yetersiz Gaz (0 ppm)",
            color="#95a5a6",
            is_applicable=False,
            status_note="İlgili gazların toplamı sıfır olduğundan üçgen çizilemez."
        )

    pa = (v1 / total) * 100.0
    pb = (v2 / total) * 100.0
    pc = (v3 / total) * 100.0
    point = DuvalPoint(pa=pa, pb=pb, pc=pc)
    zone = classify_triangle_pip(tri_key, pa, pb, pc)
    meta = ZONE_META.get(zone, {"name": zone, "col": "#95a5a6"})

    # Uygulanabilirlik Şartları (Duval 2008 & CIGRE TB 771 & IEC 60599 §6.1)
    is_applicable = True
    status_note = ""

    if not gate_passed:
        is_applicable = False
        status_note = "Normal seviyelerde — IEC 60599 §6.1 uyarınca gazlar tipik sınırların altında olduğundan ek arıza üçgeni yorumlanamaz."
    elif tri_key == "T2":
        if source.lower() != "oltc":
            is_applicable = False
            status_note = "Bu yöntem (Üçgen 2) yalnızca OLTC kademe değiştirici yağı içindir. Numune kaynağı OLTC olduğunda yorumlanır."
        else:
            status_note = "OLTC yağı için geçerli analiz."

    elif tri_key == "T4":
        if t1_zone not in ["PD", "T1", "T2"]:
            is_applicable = False
            status_note = "Üçgen 4 yalnızca Üçgen 1 sonucu PD, T1 veya T2 olduğunda uygulanır."
        else:
            status_note = f"Üçgen 1 sonucu ({t1_zone}) ile uyumlu olarak uygulanabilir."

    elif tri_key == "T5":
        if t1_zone not in ["T2", "T3"]:
            is_applicable = False
            status_note = "Üçgen 5 yalnızca Üçgen 1 sonucu T2 veya T3 (yüksek sıcaklık) olduğunda önerilir."
        else:
            status_note = f"Üçgen 1 sonucu ({t1_zone}) ile uyumlu yüksek sıcaklık incelemesi."

    return DuvalTriangleResult(
        key=tri_key,
        title=cfg["title"],
        axes=cfg["axes"],
        total_gas=total,
        point=point,
        zone=zone,
        zone_name=meta["name"],
        color=meta["col"],
        is_applicable=is_applicable,
        status_note=status_note
    )
