"""
Domain Enumerations
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

from enum import Enum

class UserRole(str, Enum):
    ADMIN = "Sistem Yöneticisi"
    MANAGER = "Santral Müdürü"
    ENGINEER = "Mühendis / Uzman"
    OPERATOR = "Teknisyen / Operatör"
    VIEWER = "Kullanıcı"

class ModuleName(str, Enum):
    HUB = "hub"
    TURBINE = "turbine"
    OPERATIONS = "operations"
    ANALYSIS = "analysis"
    INVENTORY = "inventory"
    FORECAST = "forecast"
    OEM_LOSS = "oem_loss"

class EventCategory(str, Enum):
    DOWNTIME = "Downtime (Arıza/Duruş)"
    CURTAILMENT = "Curtailment (YAT/Kısıntı)"
    INTERNAL_DERATE = "Dahili Derate"
    MICRO_DOWN = "Mikro Duruş"
    NORMAL = "Normal Çalışma"

class ActionStatus(str, Enum):
    OPEN = "Açık"
    IN_PROGRESS = "İnceleniyor"
    RESOLVED = "Çözüldü"
    CLOSED = "Kapatıldı"

class AnomalySeverity(str, Enum):
    LOW = "Düşük"
    MEDIUM = "Orta"
    HIGH = "Yüksek"
    CRITICAL = "Kritik"

class DensityCorrectionMode(str, Enum):
    ACTIVE = "IEC_ACTIVE"
    STANDARD = "STANDARD_OFF"

class DerateState(int, Enum):
    NORMAL = 0
    CURTAILMENT = 1
    INTERNAL_DERATE = 2


# Kanonik harici şebeke / TEİAŞ / YAT duruş kategorileri (tüm OEM motorları: Vestas, GE, Nordex)
EXTERNAL_GRID_CATEGORIES = frozenset({
    "Utility",
    "Demand / Harici Kısıtlama (TEİAŞ/YAT)",
    "TEİAŞ Kaynaklı Duruşlar (YAT Talimatı)",
    "Grid / Utility",
})

