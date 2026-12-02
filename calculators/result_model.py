"""
Calculation Result and Scientific Traceability Data Models.
IEC 61400 and Engineering Audit Compliance.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class MethodType(str, Enum):
    """Hesaplama ve analiz metodunun fiziksel/standart niteliği."""
    STANDARD = "STANDARD"                    # Resmî IEC / ISO standardı
    MEASURED = "MEASURED"                    # Doğrudan kalibre sensör ölçümü
    EMPIRICAL = "EMPIRICAL"                  # Gözlemsel deneysel korelasyon (Sertifikalı Değil)
    SYNTHETIC_DEMO = "SYNTHETIC_DEMO"        # Sentetik / Simüle edilmiş gösterim verisi


class RuleEvidenceLevel(str, Enum):
    """Kök Neden Analizi (RCA) kural kanıt güven düzeyi."""
    CONFIRMED_HIGH = "Yüksek Doğruluklu Kanıt (Doğrulanmış Sensör Aşımları)"
    PROBABLE_MODERATE = "Olası Neden (Dolaylı / Korelatif Belirteçler)"
    INSUFFICIENT_DATA_LOW = "Düşük Kanıt (Yetersiz Örneklem / Tekil Alarm)"


class QualityFlag(str, Enum):
    """Veri kalitesi ve fiziksel sınır bayrakları."""
    VALID = "VALID"
    ABOVE_BETZ_LIMIT = "ABOVE_BETZ_LIMIT"        # Cp > 0.5926 (Betz aşımı - anemometre hatası şüphesi)
    BELOW_CUT_IN = "BELOW_CUT_IN"                # Devreye alma hızı altı
    ABOVE_CUT_OUT = "ABOVE_CUT_OUT"              # Devreden çıkma hızı üstü
    NEGATIVE_POWER = "NEGATIVE_POWER"            # Negatif güç
    NEGATIVE_CP = "NEGATIVE_CP"                  # Negatif Cp
    INSUFFICIENT_SAMPLES = "INSUFFICIENT_SAMPLES"# İstatistiki yetersiz veri (N < 10)
    UNVERIFIED_STANDARD = "UNVERIFIED_STANDARD"  # Standart madde uygunluğu teyit edilmemiş


@dataclass
class CalculationResult:
    """
    Tüm fiziksel, aerodinamik ve enerji hesaplamalarının izlenebilirlik modelidir.
    GUM (Guide to the Expression of Uncertainty in Measurement) ve IEC ilkeleriyle uyumludur.
    """
    value: Any
    unit: str
    method_type: MethodType = MethodType.STANDARD
    standard_reference: Optional[str] = None
    standard_compliance: str = "VERIFIED"  # "VERIFIED", "NOT_VERIFIED", "APPROXIMATION"
    expanded_uncertainty: Optional[float] = None  # U = k * u_c
    coverage_factor_k: float = 2.0                # %95 güven aralığı için k=2
    quality_flags: List[QualityFlag] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def is_reliable(self) -> bool:
        """Kritik kalite engelleri yoksa sonucu güvenilir kabul eder."""
        critical_flags = {
            QualityFlag.ABOVE_BETZ_LIMIT,
            QualityFlag.NEGATIVE_CP,
            QualityFlag.INSUFFICIENT_SAMPLES
        }
        return not any(flag in critical_flags for flag in self.quality_flags)

    def summary(self) -> str:
        unc_str = f" ± {self.expanded_uncertainty:.2f} {self.unit}" if self.expanded_uncertainty else f" {self.unit}"
        return f"{self.value}{unc_str} [{self.method_type.value} | {self.standard_compliance}]"
