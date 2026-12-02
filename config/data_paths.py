"""
Merkezi veri yolu cozumleyici (beyaz-etiket + klasor duzeni).

Yeni duzen:
    data/santraller/<slug>/   santral verisi (scada/event/daily/imputed/backups)
    data/ortak/               santral-bagimsiz tum dosyalar (json/db/xlsx/parquet/log)
    data/mail_ekleri/         giden/ test_giden/ gecici_gorseller/ gelen_belgeler/
    data/inventory/           yerinde (zaten klasorlu modul verisi)

Tum okuyucular YENI yolu once, ESKI yolu sonra dener (goc guvenligi);
tum yazicilar YENI yola yazar. Kodda ham "data/..." yazmayin.
Bu modul stdlib-only'dir (streamlit/pandas/yaml yok).
"""

import os
from pathlib import Path

DATA_ROOT = Path(__file__).resolve().parent.parent / "data"
SANTRALLER_DIR = DATA_ROOT / "santraller"
ORTAK_DIR = DATA_ROOT / "ortak"
MAIL_DIR = DATA_ROOT / "mail_ekleri"
GIDEN_DIR = MAIL_DIR / "giden"
TEST_GIDEN_DIR = MAIL_DIR / "test_giden"
GECICI_DIR = MAIL_DIR / "gecici_gorseller"
GELEN_DIR = MAIL_DIR / "gelen_belgeler"
INVENTORY_DIR = DATA_ROOT / "inventory"
CONFIG_HISTORY_DIR = ORTAK_DIR / "_config_history"
YEDEKLER_DIR = ORTAK_DIR / "_yedekler"


def slug(plant_id: str) -> str:
    """Dosya/klasor adinda kullanilan guvenli santral etiketi."""
    return str(plant_id or "").replace("/", "_").replace("\\", "_").replace(":", "_").strip()


def santral_dir(plant_id: str, mkdir: bool = False) -> Path:
    p = SANTRALLER_DIR / slug(plant_id)
    if mkdir:
        p.mkdir(parents=True, exist_ok=True)
    return p


def backups_dir(plant_id: str, mkdir: bool = False) -> Path:
    p = santral_dir(plant_id) / "backups"
    if mkdir:
        p.mkdir(parents=True, exist_ok=True)
    return p


def scada_path(plant_id: str) -> Path:
    return santral_dir(plant_id) / "scada.parquet"


def scada_10min_path(plant_id: str) -> Path:
    return santral_dir(plant_id) / "scada_10min.parquet"


def event_path(plant_id: str) -> Path:
    return santral_dir(plant_id) / "event.parquet"


def daily_path(plant_id: str, suffix: str = "") -> Path:
    return santral_dir(plant_id) / f"daily_summary{suffix}.parquet"


def provenance_path(plant_id: str, suffix: str = "") -> Path:
    return santral_dir(plant_id) / f"daily_summary{suffix}_provenance.json"


def imputed_path(plant_id: str, variant: str = "") -> Path:
    ad = "imputed.parquet" if not variant else f"imputed_{variant}.parquet"
    return santral_dir(plant_id) / ad


def spatial_path(plant_id: str) -> Path:
    return santral_dir(plant_id) / "spatial_ratios.parquet"


def thermal_path(plant_id: str) -> Path:
    """Termal kamera 10-dk olcum tablosu."""
    return santral_dir(plant_id) / "thermal.parquet"


def ortak(ad: str) -> Path:
    return ORTAK_DIR / ad


def mail_gecici(ad: str) -> Path:
    return GECICI_DIR / ad


def gelen_belge(*parcalar: str) -> Path:
    return GELEN_DIR.joinpath(*parcalar)


def ilk_varolan(*adaylar) -> Path:
    """Var olan ilk yolu dondurur; hicbiri yoksa ilk adayi (yazim icin)."""
    for a in adaylar:
        if a and os.path.exists(str(a)):
            return Path(a)
    return Path(adaylar[0])


def yazima_hazirla(yol) -> Path:
    """Yazim oncesi ust klasoru acar, Path dondurur."""
    p = Path(yol)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return p


# --- eski (duzen-oncesi) karsiliklar: okuyucular geriye donuk dener ---
def _eski(plant_id: str, kalip: str) -> Path:
    return DATA_ROOT / kalip.format(plant=plant_id)


def oku_scada(plant_id: str) -> Path:
    return ilk_varolan(scada_path(plant_id), _eski(plant_id, "scada_{plant}.parquet"))


def oku_scada_10min(plant_id: str) -> Path:
    return ilk_varolan(scada_10min_path(plant_id), _eski(plant_id, "scada_10min_{plant}.parquet"))


def oku_event(plant_id: str) -> Path:
    return ilk_varolan(event_path(plant_id), _eski(plant_id, "event_{plant}.parquet"))


def oku_daily(plant_id: str, suffix: str = "") -> Path:
    return ilk_varolan(daily_path(plant_id, suffix),
                       _eski(plant_id, "daily_summary_{plant}" + suffix + ".parquet"))


def oku_provenance(plant_id: str, suffix: str = "") -> Path:
    return ilk_varolan(provenance_path(plant_id, suffix),
                       _eski(plant_id, "daily_summary_{plant}" + suffix + "_provenance.json"))


def oku_imputed(plant_id: str, variant: str = "") -> Path:
    son = ".parquet" if not variant else f"_{variant}.parquet"
    return ilk_varolan(imputed_path(plant_id, variant),
                       _eski(plant_id, "imputed_scada_{plant}" + son))


def oku_spatial(plant_id: str) -> Path:
    return ilk_varolan(spatial_path(plant_id), _eski(plant_id, "spatial_ratios_{plant}.parquet"))


def oku_ortak(ad: str) -> Path:
    """Ortak dosya: once data/ortak/<ad>, yoksa eski data/<ad>."""
    return ilk_varolan(ortak(ad), DATA_ROOT / ad)
