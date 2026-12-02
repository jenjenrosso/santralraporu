"""
DGA (Dissolved Gas Analysis / Çözünmüş Gaz Analizi) Motoru
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu paket:
- limits: Standart limit ve eşik tanımları (IEEE, IEC, CIGRE)
- duval: Duval Üçgenleri (1, 2, 4, 5) poligon geometrileri ve bölge hesaplamaları
- engine: Saf matematiksel teşhis fonksiyonları (Streamlit bağımsız, yan etkisiz)
"""

from services.dga.limits import LimitsConfig, DEFAULT_LIMITS
from services.dga.engine import analyze_dga, DgaResult, GasValue
from services.dga.duval import DuvalPoint, DuvalTriangleResult

__all__ = [
    "LimitsConfig",
    "DEFAULT_LIMITS",
    "analyze_dga",
    "DgaResult",
    "GasValue",
    "DuvalPoint",
    "DuvalTriangleResult",
]
