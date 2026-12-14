"""Filo Ozeti aylik matris testleri.

Kapsam: month_window_from_max (12 ay sinirlari + etiketler), paint_missing_red,
Filo Ozeti kablolamasi (filtre kapali, sabit pencere, matris bolumu).
Hesap degistirmez; yalnizca sunum + pencere mantigi.
"""
import numpy as np
import pandas as pd


def _load_mod():
    import importlib.util as _ilu
    import os as _os
    _p = _os.path.join("views", "9_Filo_Ozeti.py")
    _spec = _ilu.spec_from_loader("filo_mod_probe", loader=None)
    _mod = _ilu.module_from_spec(_spec)
    _src = open(_p, encoding="utf-8").read()
    # Sayfa govdesi Streamlit gerektirir; yalnizca yardimci bloklari calistir.
    _cut = _src.find('\ndef _load_fleet_rows_impl(')
    if _cut < 0:
        _cut = _src.find('\ndef _load_fleet_rows(')
    assert _cut > 0
    _prev_nl = _src.rfind('\n', 0, _cut)
    if _prev_nl >= 0 and _src[_prev_nl + 1:_cut].lstrip().startswith('@'):
        _cut = _prev_nl
    _helpers = _src[:_cut]
    import streamlit as _st

    class _FakeCache:
        def __call__(self, *a, **k):
            def _wrap(fn):
                return fn
            return _wrap

    _st.cache_data = _FakeCache()
    exec(compile(_helpers, _p, "exec"), _mod.__dict__)
    return _mod


def test_p_filo_month_window_november():
    m = _load_mod()
    months = m.month_window_from_max(pd.Timestamp("2026-11-15"))
    assert len(months) == 12
    assert (months[0][0], months[0][1]) == (2025, 12)
    assert (months[-1][0], months[-1][1]) == (2026, 11)
    assert months[0][2] == "Ara 25"
    assert months[-1][2] == "Kas 26"
    # Ay sinirlari: ilk ay basi Dahil, sonraki ay basi Haric.
    assert months[0][3] == pd.Timestamp("2025-12-01")
    assert months[0][4] == pd.Timestamp("2026-01-01")
    assert months[-1][4] == pd.Timestamp("2026-12-01")


def test_p_filo_month_window_january_boundary():
    m = _load_mod()
    months = m.month_window_from_max(pd.Timestamp("2026-01-20"))
    assert len(months) == 12
    assert (months[0][0], months[0][1]) == (2025, 2)
    assert (months[-1][0], months[-1][1]) == (2026, 1)
    assert months[0][2] == "Şub 25"


def test_p_filo_paint_missing_red():
    m = _load_mod()
    assert m.paint_missing_red(np.nan) == "background-color: #fecaca"
    assert m.paint_missing_red(None) == "background-color: #fecaca"
    assert m.paint_missing_red(float("nan")) == "background-color: #fecaca"
    assert m.paint_missing_red(0.0) == ""
    assert m.paint_missing_red(31.5) == ""
    assert m.paint_missing_red("—") == ""


def test_p_filo_format_month_value_and_styler_chain():
    m = _load_mod()
    assert m.format_month_value(31.456, 1) == "31.5"
    assert m.format_month_value(92.804, 2) == "92.80"
    assert m.format_month_value(None, 1) == "—"
    assert m.format_month_value(float("nan"), 2) == "—"
    assert m.format_month_value(0.0, 1) == "0.0"
    import pandas as _pd

    _df = _pd.DataFrame({"Santral": ["A", "B"], "Oca 26": [31.456, None]})
    _sty = _df.style.map(m.paint_missing_red).format(
        lambda v: m.format_month_value(v, 1),
        na_rep="—",
        subset=["Oca 26"],
    )
    _html = _sty.to_html()
    assert "%." not in _html  # literal format dizgesi sizmamali
    assert "31.5" in _html
    assert "#fecaca" in _html


def test_p_filo_wiring_in_source():
    src = open("views/9_Filo_Ozeti.py", encoding="utf-8").read()
    # Filtre kalkmis, sabit pencere + matris var; oturum araligina bagimlilik yok.
    assert "'global_date_picker'" not in src
    assert "fleet_month_window()" in src
    assert "_load_fleet_monthly_matrix(" in src
    assert "12 Ay" in src
    assert "filo_monthly_metric" in src
    assert "show_date_badge=False" in src
    nav = open("navigation/sidebar.py", encoding="utf-8").read()
    assert "'📊 Filo Özeti'" in nav.split("_NO_DATE_FILTER_PAGES")[1].split("}")[0]
