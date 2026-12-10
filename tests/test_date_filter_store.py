"""Saha değişiminde tarih filtresi modunun korunması için birim testler."""

import datetime
from utils.date_filter_store import compute_ytd_range, month_range, months_span, resolve_plant_switch_range


def _presets(min_d, max_d):
    return {
        "all": (min_d, max_d),
        "30d": (max(min_d, max_d - datetime.timedelta(days=29)), max_d),
        "7d": (max(min_d, max_d - datetime.timedelta(days=6)), max_d),
        "24h": (max_d - datetime.timedelta(days=1), max_d),
    }


def test_tum_veri_modu_saha_degisiminde_korunur():
    session = {"active_filter_mode": "all", "global_date_picker": (datetime.date(2026, 1, 1), datetime.date(2026, 11, 1))}
    min_k, max_k = datetime.date(2026, 1, 1), datetime.date(2026, 11, 27)
    res = resolve_plant_switch_range(session, _presets(min_k, max_k), min_k, max_k)
    assert res == (min_k, max_k)
    assert session["active_filter_mode"] == "all"
    assert session["global_date_picker"] == (min_k, max_k)
    assert session["pc_page_date_picker_widget"] == (min_k, max_k)


def test_7d_modu_saha_degisiminde_korunur():
    session = {"active_filter_mode": "7d"}
    min_k, max_k = datetime.date(2026, 6, 1), datetime.date(2026, 11, 1)
    res = resolve_plant_switch_range(session, _presets(min_k, max_k), min_k, max_k)
    assert res == (datetime.date(2026, 10, 26), max_k)
    assert session["active_filter_mode"] == "7d"


def test_custom_aralik_kirpilir_veya_disindaysa_30d_doner():
    min_k, max_k = datetime.date(2026, 6, 1), datetime.date(2026, 11, 1)
    # Kısmen kesişiyor -> kırpılır
    session_in = {
        "active_filter_mode": "custom",
        "global_date_picker": (datetime.date(2026, 5, 1), datetime.date(2026, 8, 15)),
    }
    res_in = resolve_plant_switch_range(session_in, _presets(min_k, max_k), min_k, max_k)
    assert res_in == (datetime.date(2026, 6, 1), datetime.date(2026, 8, 15))
    assert session_in["active_filter_mode"] == "custom"

    # Tamamen aralık dışı -> 30d'ye güvenli dönüş
    session_out = {
        "active_filter_mode": "custom",
        "global_date_picker": (datetime.date(2026, 1, 1), datetime.date(2026, 3, 1)),
    }
    res_out = resolve_plant_switch_range(session_out, _presets(min_k, max_k), min_k, max_k)
    assert res_out == (datetime.date(2026, 10, 3), max_k)
    assert session_out["active_filter_mode"] == "30d"


def test_custom_aralik_global_date_picker_silinse_de_prev_yedekten_korunur():
    min_k, max_k = datetime.date(2026, 6, 1), datetime.date(2026, 11, 1)
    session = {
        "active_filter_mode": "custom",
        "_prev_date_picker_for_switch": (datetime.date(2026, 7, 1), datetime.date(2026, 8, 1)),
    }
    res = resolve_plant_switch_range(session, _presets(min_k, max_k), min_k, max_k)
    assert res == (datetime.date(2026, 7, 1), datetime.date(2026, 8, 1))
    assert session["active_filter_mode"] == "custom"
    assert "_prev_date_picker_for_switch" not in session


def test_month_range_veritabani_sinirlarina_kirpar():
    min_k, max_k = datetime.date(2026, 1, 1), datetime.date(2026, 11, 27)
    # Tam iç ay birebir döner
    assert month_range(2026, 3, min_k, max_k) == (datetime.date(2026, 3, 1), datetime.date(2026, 3, 31))
    # Şubat artık yıl değil
    assert month_range(2026, 2, min_k, max_k) == (datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
    # Sınır ayları kırpılır
    assert month_range(2026, 1, min_k, max_k) == (datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
    assert month_range(2026, 11, min_k, max_k) == (datetime.date(2026, 11, 1), datetime.date(2026, 11, 27))
    assert month_range(2026, 12, min_k, max_k) is None
    assert month_range(2025, 6, min_k, max_k) is None
    # Geçersiz ay reddedilir
    assert month_range(2026, 0, min_k, max_k) is None
    assert month_range(2026, 13, min_k, max_k) is None


def test_sidebar_ay_izgarasi_sozlesmesi():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "navigation" / "sidebar_data_and_filters.py").read_text(encoding="utf-8")
    assert "date_year_sel_" in src
    assert "date_mon_" in src
    assert "date_mon_clr_" in src
    assert "month_range" in src
    assert "months_span" in src


def test_months_span_coklu_ay_birlesik_aralik():
    min_k = datetime.date(2026, 1, 1)
    max_k = datetime.date(2026, 11, 27)
    # Tek ay = o ayin tamami (kirpilmis).
    assert months_span([[2026, 3]], min_k, max_k) == (datetime.date(2026, 3, 1), datetime.date(2026, 3, 31))
    # Coklu ay = ilk gun .. son gun.
    assert months_span([[2026, 1], [2026, 3]], min_k, max_k) == (datetime.date(2026, 1, 1), datetime.date(2026, 3, 31))
    assert months_span([[2026, 10], [2026, 11]], min_k, max_k) == (datetime.date(2026, 10, 1), datetime.date(2026, 11, 27))
    # Yil disi aylar kirpilir; tamamen disari tasarsa None.
    assert months_span([[2026, 12]], min_k, max_k) is None
    assert months_span([], min_k, max_k) is None
    assert months_span([[2026, 0]], min_k, max_k) is None


def test_compute_ytd_range_clamps_to_db_bounds_and_handles_past_year():
    # Normal yil: 1 Ocak'tan bugüne.
    assert compute_ytd_range(
        datetime.date(2026, 6, 15), datetime.date(2026, 1, 1), datetime.date(2026, 11, 27)
    ) == (datetime.date(2026, 1, 1), datetime.date(2026, 6, 15))
    # Veritabani sinirina kirpilir (gec baslangic / erken bitis).
    assert compute_ytd_range(
        datetime.date(2026, 6, 15), datetime.date(2026, 3, 1), datetime.date(2026, 5, 20)
    ) == (datetime.date(2026, 3, 1), datetime.date(2026, 5, 20))
    # Bugün veritabani sonundan ilerideyse max_d'ye kirpilir.
    assert compute_ytd_range(
        datetime.date(2026, 12, 10), datetime.date(2026, 1, 1), datetime.date(2026, 11, 27)
    ) == (datetime.date(2026, 1, 1), datetime.date(2026, 11, 27))
    # Bu yila ait veri yoksa en güncel yila düser.
    assert compute_ytd_range(
        datetime.date(2027, 5, 1), datetime.date(2026, 1, 1), datetime.date(2026, 11, 27)
    ) == (datetime.date(2026, 1, 1), datetime.date(2026, 11, 27))


def test_sidebar_has_ytd_button_wiring():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "navigation" / "sidebar_data_and_filters.py").read_text(encoding="utf-8")
    assert "date_mon_ytd_" in src
    assert "date_mon_clr_" in src
    assert "compute_ytd_range" in src
    assert "Yıl Başı" in src
    assert "Temizle" in src

