"""
Application Constants and Physics Defaults
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

# Kurumsal Renk Paleti — beyaz-etiket: config/company.yaml > branding.
# Kod icine renk gomayin, buradan okuyun.
try:
    from config.company import get_branding as _brand
except Exception:  # pragma: no cover
    _brand = None

def _c(key: str, fallback: str) -> str:
    try:
        if _brand is not None:
            return _brand(key, fallback)
    except Exception:
        pass
    return fallback

COLOR_PRIMARY = _c("primary", "#007BC0")
COLOR_SECONDARY = _c("secondary", "#F47B20")
COLOR_DARK_NAVY = _c("dark_navy", "#0F2D59")
COLOR_BG_CARD = _c("bg_card", "#0d2240")
COLOR_TEXT_MUTED = _c("text_muted", "#94a3b8")
COLOR_SUCCESS = _c("success", "#10b981")
COLOR_WARNING = _c("warning", "#f59e0b")
COLOR_DANGER = _c("danger", "#ef4444")

# Fiziksel ve Meteorolojik Sabitler (IEC 61400-12-1)
RHO_REF = 1.225                 # Deniz seviyesi standart hava yoğunluğu (kg/m³)
TEMP_REF = 15.0                 # Standart sıcaklık (°C)
P0_REF = 1013.25                # Standart basınç (hPa)
AIR_GAS_CONSTANT = 287.058      # Kuru hava gaz sabiti (J/(kg·K))
GRAVITY = 9.80665               # Yerçekimi ivmesi (m/s²)
MOLAR_MASS_AIR = 0.0289644      # Kuru hava molar kütlesi (kg/mol)

# Operasyonel Eşikler & SLA
DEFAULT_SLA_DAYS = 7            # Aksiyon kapatma hedef SLA süresi (gün)
DEFAULT_WARNING_DAYS = 30       # Sertifika kritik uyarı eşiği (gün)
DEFAULT_UPCOMING_DAYS = 90      # Sertifika yaklaşma eşiği (gün)
CERT_THRESHOLD_DAYS = 90        # Sertifika uyarı eşiği (gün)
DEFAULT_OVERDUE_DAYS = 10       # Gecikmiş aksiyon eşiği (gün)

# Türbin ve Aerodinamik Varsayılanları (IEC 61400-1 / Jensen)
ROTOR_DIAMETER_DEFAULT = 117.0   # Rotor çapı (m)
HUB_HEIGHT_DEFAULT = 90.0        # Hub yüksekliği (m)
ALPHA_WAKE_DEFAULT = 0.05        # Wake sönümlenme katsayısı (k)
RATED_MW_DEFAULT = 3.45          # Nominal güç (MW)
PURE_RUN_THRESHOLD_SEC = 595.0   # 10 dakikalık normal çalışma eşiği (sn)
PURE_NORMAL_LIMIT_OFFSET_KW = 50.0
PURE_NORMAL_POSSIBLE_OFFSET_KW = 20.0

# Anomali Tespit Eşikleri (6_Ariza_Bildirimi + fault_notification sekmeleriyle ortak)
YAW_THRESHOLD_DEG_DEFAULT = 5.0
PITCH_THRESHOLD_DEG_DEFAULT = 2.5
AVAIL_THRESHOLD_PCT_DEFAULT = 95.0
PC_THRESHOLD_PCT_DEFAULT = 10.0

# Türbülans ve Omuz Bölgesi Kompanzasyon Sabitleri
TI_SHOULDER_CENTER_WS = 12.2
TI_SHOULDER_WIDTH = 1.8
TI_SHOULDER_AMP = 0.45
TI_TARGET_REF = 0.10

# 16 Yön Sektörü Etiketleri
SECTOR_NAMES_16 = [
    'K', 'KKY', 'KD', 'DKD', 'D', 'DGD', 'GD', 'GGD',
    'G', 'GGB', 'GB', 'BGB', 'B', 'BNB', 'NB', 'KNB'
]

