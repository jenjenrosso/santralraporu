# -*- coding: utf-8 -*-
"""Crash clamp + fiziksel changepoint sınıflandırma testleri.

- `_clamp_date_range` (sayfa takma adı; gerçek mantık
  `utils.date_filter_store.clamp_page_dates` içindedir): santral geçişinde
  `2026-11-30 > max_value 2026-11-01` senaryosu dahil tüm giriş şekilleri.
- `sync_page_date_widget`: santral değişiminde sıfırlama, aynı santralde koruma.
- `classify_changepoint_regime`: Pelit toparlanması, Bandırma anormal
  kayma/normalizasyon, gerçek bozulma ve bağıl mod.
"""
import datetime
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from utils.date_filter_store import (  # noqa: E402
    clamp_page_dates as _clamp_date_range,
    sync_page_date_widget,
)

from services.pc_changepoint_service import (  # noqa: E402
    REGIME_ABNORMAL_SHIFT,
    REGIME_DEGRADATION,
    REGIME_FLAT,
    REGIME_IMPROVEMENT,
    REGIME_NORMALIZATION,
    classify_changepoint_regime,
)


def _d(y, m, d):
    return datetime.date(y, m, d)


# ------------------------------------------------ date clamp
def test_clamp_iki_tarih_araligi_korunur():
    assert _clamp_date_range((_d(2026, 1, 1), _d(2026, 1, 31)),
                             _d(2026, 1, 1), _d(2026, 12, 31)) == \
        (_d(2026, 1, 1), _d(2026, 1, 31))


def test_clamp_santral_gecisi_ust_tasma_kirpilir():
    """Crash senaryosu: eski aralık yeni max_value'yu aşamaz."""
    got = _clamp_date_range((_d(2026, 11, 1), _d(2026, 11, 30)),
                            _d(2026, 1, 1), _d(2026, 11, 1))
    assert got == (_d(2026, 11, 1), _d(2026, 11, 1))


def test_clamp_tek_tarih_ve_ters_sira():
    assert _clamp_date_range(_d(2026, 5, 10), _d(2026, 1, 1),
                             _d(2026, 12, 31)) == \
        (_d(2026, 5, 10), _d(2026, 5, 10))
    assert _clamp_date_range((_d(2026, 3, 5), _d(2026, 2, 5)),
                             _d(2026, 1, 1), _d(2026, 12, 31)) == \
        (_d(2026, 2, 5), _d(2026, 3, 5))


def test_clamp_none_bos_ve_tasma_asagi():
    lo, hi = _d(2026, 1, 1), _d(2026, 11, 1)
    assert _clamp_date_range(None, lo, hi) == (lo, hi)
    assert _clamp_date_range([], lo, hi) == (lo, hi)
    assert _clamp_date_range((_d(2025, 12, 1), _d(2026, 1, 5)),
                             lo, hi) == (lo, _d(2026, 1, 5))
    assert _clamp_date_range([_d(2027, 1, 1)], lo, hi) == (hi, hi)


def test_clamp_str_datetime_ve_ters_sinir():
    got = _clamp_date_range(("2026-11-01", "2026-11-30"),
                            "2026-01-01", "2026-11-01")
    assert got == (_d(2026, 11, 1), _d(2026, 11, 1))
    got = _clamp_date_range((datetime.datetime(2026, 11, 1, 10, 0),
                             datetime.datetime(2026, 11, 30, 10, 0)),
                            _d(2026, 11, 1), _d(2026, 1, 1))
    assert got == (_d(2026, 11, 1), _d(2026, 11, 1))


def test_sync_widget_santral_degisiminde_sifirlar():
    session = {
        "pc_page_date_picker_widget": (_d(2026, 11, 1), _d(2026, 11, 30)),
        "_pc_date_widget_plant": "2 - Bandirma WPP",
        "global_date_picker": (_d(2026, 1, 1), _d(2026, 11, 1)),
    }
    got = sync_page_date_widget(session, "pc_page_date_picker_widget",
                                "_pc_date_widget_plant", "10 - Pelit WPP",
                                session["global_date_picker"],
                                _d(2026, 1, 1), _d(2026, 11, 1))
    assert got == (_d(2026, 1, 1), _d(2026, 11, 1))
    assert session["_pc_date_widget_plant"] == "10 - Pelit WPP"


def test_sync_widget_ayni_santralde_korur_kirpar():
    session = {
        "pc_page_date_picker_widget": (_d(2026, 1, 1), _d(2026, 12, 31)),
        "_pc_date_widget_plant": "2 - Bandirma WPP",
    }
    got = sync_page_date_widget(session, "pc_page_date_picker_widget",
                                "_pc_date_widget_plant", "2 - Bandirma WPP",
                                (_d(2026, 6, 1), _d(2026, 6, 30)),
                                _d(2026, 1, 1), _d(2026, 11, 1))
    assert got == (_d(2026, 1, 1), _d(2026, 11, 1))


# ------------------------------------------------ changepoint sınıflandırma
def test_pelit_gercek_toparlanma_iyilesme():
    assert classify_changepoint_regime(-17.2, -12.0) == REGIME_IMPROVEMENT
    assert classify_changepoint_regime(-12.0, -1.0) == REGIME_IMPROVEMENT


def test_bandirma_anormal_pozitif_kayma():
    assert classify_changepoint_regime(7.3, 10.2) == REGIME_ABNORMAL_SHIFT
    assert classify_changepoint_regime(6.0, 12.0) == REGIME_ABNORMAL_SHIFT


def test_bandirma_normalizasyon_borulma_degil():
    assert classify_changepoint_regime(12.0, 7.6) == REGIME_NORMALIZATION


def test_gercek_bozulma_hala_bozulma():
    assert classify_changepoint_regime(-1.0, -8.5) == REGIME_DEGRADATION
    assert classify_changepoint_regime(3.0, -3.5) == REGIME_DEGRADATION


def test_bant_sinirlari():
    assert classify_changepoint_regime(1.9, 6.0) == REGIME_IMPROVEMENT
    assert classify_changepoint_regime(-2.0, 5.0) == REGIME_IMPROVEMENT
    assert classify_changepoint_regime(2.0, 3.0) == REGIME_ABNORMAL_SHIFT
    assert classify_changepoint_regime(0.0, 6.01) == REGIME_ABNORMAL_SHIFT
    assert classify_changepoint_regime(6.01, 2.0) == REGIME_NORMALIZATION
    assert classify_changepoint_regime(6.0, 1.0) == REGIME_DEGRADATION
    assert classify_changepoint_regime(6.5, 1.9) == REGIME_DEGRADATION


def test_bagil_modda_tavan_yok():
    assert classify_changepoint_regime(7.3, 10.2, "peer_relative") == \
        REGIME_IMPROVEMENT
    assert classify_changepoint_regime(12.0, 7.6, "peer_relative") == \
        REGIME_DEGRADATION
    assert classify_changepoint_regime(-1.0, -8.5, "peer_relative") == \
        REGIME_DEGRADATION


def test_sifir_ve_gecersiz_girdi():
    assert classify_changepoint_regime(3.0, 3.0) == REGIME_FLAT
    assert classify_changepoint_regime(None, 5.0) == REGIME_FLAT
    assert classify_changepoint_regime(float("nan"), 5.0) == REGIME_FLAT
    assert classify_changepoint_regime(7.3, 10.2, "bilinmeyen_mod") == \
        REGIME_ABNORMAL_SHIFT
