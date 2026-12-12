"""Saha değişiminde tarih filtresi modunun korunması için birim testler."""

import datetime
from utils.date_filter_store import (
    compute_ytd_range,
    month_range,
    months_span,
    resolve_global_date_range,
    resolve_plant_switch_range,
)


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


def test_ytd_button_click_no_streamlit_exception(tmp_path):
    """YTD buton akışı (pending-anahtar + rerun) AppTest'te patlamaz ve yılı günceller."""
    import textwrap

    from streamlit.testing.v1 import AppTest

    (tmp_path / "ytd_repro.py").write_text(textwrap.dedent("""\
        import datetime
        import streamlit as st
        from utils.date_filter_store import compute_ytd_range

        _min_d = datetime.date(2025, 6, 1)
        _max_d = datetime.date(2026, 11, 27)
        _today = datetime.date(2026, 6, 15)
        _db_years = list(range(_min_d.year, _max_d.year + 1))
        _year_key = "date_year_sel_t"
        _pending_ykey = f"_pending_{_year_key}"
        _pend_y = st.session_state.pop(_pending_ykey, None)
        try:
            _pend_y = int(_pend_y)
        except (TypeError, ValueError):
            _pend_y = None
        if _pend_y in _db_years:
            st.session_state[_year_key] = _pend_y
        if _year_key not in st.session_state or st.session_state.get(_year_key) not in _db_years:
            st.session_state[_year_key] = _max_d.year
        _sel_year = st.selectbox("Yıl:", _db_years, key=_year_key)
        if st.button("Yıl Başı–Bugün", key="date_mon_ytd_t"):
            _ytd_s, _ytd_e = compute_ytd_range(_today, _min_d, _max_d)
            if _ytd_e.year in _db_years:
                st.session_state[_pending_ykey] = _ytd_e.year
            st.rerun()
        """), encoding="utf-8")
    at = AppTest.from_file(str(tmp_path / "ytd_repro.py"))
    at.session_state["date_year_sel_t"] = 2025
    at.run()
    assert not at.exception
    assert at.selectbox(key="date_year_sel_t").value == 2025
    at.button(key="date_mon_ytd_t").click().run()
    at.run()
    assert not at.exception
    assert at.selectbox(key="date_year_sel_t").value == 2026


# --- Global tarih SSOT okuyucu (`resolve_global_date_range`) birim testleri ---
# data/'ya dokunulmaz, view import edilmez (kaynak-sözleşme).


def test_global_start_end_guncellenince_yeni_aralik_doner():
    session = {
        "global_start_date": datetime.date(2026, 3, 1),
        "global_end_date": datetime.date(2026, 3, 31),
        "global_date_picker": (datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)),
    }
    assert resolve_global_date_range(session, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)) == (
        datetime.date(2026, 3, 1), datetime.date(2026, 3, 31),
    )
    # Sol menü değişince yeni aralık aynen yansır (kilitlenme yok).
    session["global_start_date"] = datetime.date(2026, 5, 10)
    session["global_end_date"] = datetime.date(2026, 5, 20)
    assert resolve_global_date_range(session, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)) == (
        datetime.date(2026, 5, 10), datetime.date(2026, 5, 20),
    )


def test_yalnizca_global_date_picker_varken_onu_dondurur():
    session = {"global_date_picker": (datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))}
    assert resolve_global_date_range(session, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)) == (
        datetime.date(2026, 2, 1), datetime.date(2026, 2, 28),
    )


def test_ikisi_de_yokken_fallback_doner():
    assert resolve_global_date_range({}, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)) == (
        datetime.date(2026, 1, 1), datetime.date(2026, 12, 31),
    )


def test_veri_disi_yil_kirpilmadan_aynen_doner():
    # 2025 seçildiğinde sessizce 2026'ya düşülmez (clamp yok).
    session = {
        "global_start_date": datetime.date(2025, 1, 1),
        "global_end_date": datetime.date(2025, 12, 31),
    }
    assert resolve_global_date_range(session, datetime.date(2026, 1, 1), datetime.date(2026, 11, 30)) == (
        datetime.date(2025, 1, 1), datetime.date(2025, 12, 31),
    )


def test_ters_aralik_normalize_edilir():
    session = {
        "global_start_date": datetime.date(2026, 4, 30),
        "global_end_date": datetime.date(2026, 4, 1),
    }
    assert resolve_global_date_range(session) == (datetime.date(2026, 4, 1), datetime.date(2026, 4, 30))


def test_yat_sayfasi_mukerrer_widget_kaldirilmis_global_ssot_kullanir():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "views" / "16_YAT_Talimat_Kayiplari.py").read_text(encoding="utf-8")
    assert "yat_sel_tarih" not in src
    assert "resolve_global_date_range" in src
    assert "global_date_picker" in src
    assert "Santal" not in src
    assert "uyan talimat kaydı bulunamadı" in src
