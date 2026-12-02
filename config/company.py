"""
Beyaz-etiket sirket konfigurasyon yukleyicisi.

Tek kaynak: config/company.yaml ( + COMPANY_CONFIG_PATH override + .env ezmesi ).
Koda gomulu "Borusan"/renk/e-posta degerleri zamanla buraya baglanacak.
Bu modul config.constants / config.settings'e bagimli DEGILDIR (dongu yok).
"""

import os
from pathlib import Path
from functools import lru_cache

try:
    import yaml
except Exception:  # pragma: no cover
    yaml = None

_DEFAULTS = {
    "company": {
        "name": "Borusan EnBW Enerji",
        "short_name": "Borusan EnBW",
        "app_title": "Borusan EnBW Santral Raporlama ve Analiz Platformu",
        "domain": "borusanenbw.com.tr",
        "sender_email": "scada.alerts@borusanenbw.com.tr",
        "support_email": "scada.alerts@borusanenbw.com.tr",
        "logo_path": "assets/borusan_enbw_logo.jpg",
        "footer_text": "© 2026 Borusan EnBW Enerji — Tüm Hakları Saklıdır",
    },
    "branding": {
        "primary": "#007BC0",
        "secondary": "#F47B20",
        "dark_navy": "#0F2D59",
        "bg_card": "#0d2240",
        "text_muted": "#94a3b8",
        "success": "#10b981",
        "warning": "#f59e0b",
        "danger": "#ef4444",
    },
    "modules": {
        "turbine": True,
        "operations": True,
        "analysis": True,
        "inventory": True,
        "forecast": True,
        "oem_loss": True,
        "thermal": False,
    },
    "defaults": {
        "plant": "2 - Bandirma WPP",
        "language": "tr",
    },
}


def _config_path() -> Path:
    override = os.getenv("COMPANY_CONFIG_PATH", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parent / "company.yaml"


@lru_cache(maxsize=1)
def load_company_config() -> dict:
    """company.yaml'i okur, eksik anahtarlari varsayilanla doldurur."""
    merged = {k: dict(v) for k, v in _DEFAULTS.items()}
    path = _config_path()
    if yaml is None or not path.exists():
        return merged
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return merged
    for section, defaults in _DEFAULTS.items():
        block = raw.get(section) or {}
        if isinstance(block, dict):
            for key, fallback in defaults.items():
                val = block.get(key, fallback)
                merged[section][key] = fallback if val is None else val
    return merged


def reload_company_config() -> dict:
    load_company_config.cache_clear()
    return load_company_config()


def get_company(key: str, default: str = "") -> str:
    cfg = load_company_config()
    return str(cfg.get("company", {}).get(key, default or _DEFAULTS["company"].get(key, "")))


def get_branding(key: str, default: str = "") -> str:
    cfg = load_company_config()
    return str(cfg.get("branding", {}).get(key, default or _DEFAULTS["branding"].get(key, "")))


def get_module_enabled(name: str) -> bool:
    cfg = load_company_config()
    return bool(cfg.get("modules", {}).get(name, True))


def get_default_plant() -> str:
    cfg = load_company_config()
    return str(cfg.get("defaults", {}).get("plant", _DEFAULTS["defaults"]["plant"]))


def get_logo_path() -> str:
    return get_company("logo_path", _DEFAULTS["company"]["logo_path"])


def brand_text() -> str:
    return get_company("short_name", _DEFAULTS["company"]["short_name"])


def footer_text() -> str:
    return get_company("footer_text", _DEFAULTS["company"]["footer_text"])


def sender_email() -> str:
    return get_company("sender_email", _DEFAULTS["company"]["sender_email"])


def brand_span_html() -> str:
    """Mail/PDF basliklarinda kullanilan marka satiri (logo yoksa)."""
    return brand_text()


_BRAND_SRC = ("BORUSAN EnBW ENERJİ", "BORUSAN EnBW", "Borusan EnBW Enerji",
              "Borusan EnBW", "BORUSAN", "EnBW")


def apply_brand(text: str) -> str:
    """Giden iletisim metinlerindeki gomulu eski marka yazilarini aktif sirkete cevirir.
    Sablonlar tek tek duzeltilene kadar guvenlik agi olarak calisir; ayni sirketse degismez."""
    if not text or not isinstance(text, str):
        return text
    try:
        name = brand_text()
        full = get_company("name", "")
    except Exception:
        return text
    if name in ("Borusan EnBW", "") and full in ("Borusan EnBW Enerji", ""):
        return text
    out = text
    for src in _BRAND_SRC:
        if src in out:
            out = out.replace(src, name if src.isupper() else full or name)
    return out
