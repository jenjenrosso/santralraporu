"""Tahmin modülü yetki-tanım düzeltmesi regresyon testleri. data/'ya yazmaz."""
from utils import role_manager as rm
from utils.role_manager import (
    _normalize_legacy_forecast_pages,
    filter_menu_items,
)

REAL_PAGES = [
    "⚡ Türbin Mikro-Üretim Tahmini",
    "❄️ Buzlanma & İSG Emniyeti [Deneysel Model]",
    "🎯 Tahmin vs. Gerçekleşen Doğrulama",
    "📊 GÖP Tahmin Performans & KPI",
]


def test_forecast_menu_visible_for_manager_chief_operator():
    for role, username in [
        ("Enerji Santralleri Genel Müdür Yardımcısı", "evren.aktas"),
        ("Şef Teknisyen", "saros_sef"),
        ("Operatör", "operator1"),
    ]:
        got = filter_menu_items(role, "forecast", list(REAL_PAGES), username=username)
        assert got == REAL_PAGES, f"{role}: {got}"
        assert "Yetkisiz" not in got


def test_sentetik_era5_sayfasi_kaldirildi():
    assert rm.OWNER_ONLY_PAGES == ()
    assert rm.can_access_page("Operatör", "forecast", "ERA5 İklim & Rüzgar Sapma Haritası", username="operator1") is False


def test_legacy_forecast_pages_normalized():
    data = {
        "Enerji Santralleri Genel Müdür Yardımcısı": {
            "modules": ["forecast"],
            "pages": {"forecast": ["Tüm Hava ve Üretim Tahmin Analizleri"]},
        },
        "Teknisyen": {"modules": ["operations"], "pages": {"operations": []}},
        "Sistem Yöneticisi": {"modules": ["forecast"], "pages": {"forecast": ["özel"]}},
        "_user_overrides": {
            "kullanici1": {
                "modules": ["forecast"],
                "pages": {"forecast": ["Tüm Hava ve Üretim Tahmin Analizleri"]},
            }
        },
    }
    out = _normalize_legacy_forecast_pages(data)
    assert out["Enerji Santralleri Genel Müdür Yardımcısı"]["pages"]["forecast"] == REAL_PAGES
    assert out["_user_overrides"]["kullanici1"]["pages"]["forecast"] == REAL_PAGES
    # Dokunulmaması gerekenler aynen kalır.
    assert out["Teknisyen"]["pages"] == {"operations": []}
    assert out["Sistem Yöneticisi"]["pages"] == {"forecast": ["özel"]}
