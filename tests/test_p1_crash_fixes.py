"""P1 (crash) paketi hedefli birim testleri.

Kapsam: K1 theme subtitle, K7 YAT olu kod, K8 possible_mwh,
K12 loader allowlist, tab_rca Scattergl.
Salt-okunur davranis disinda degisiklik yapmaz; ag cagrisi yok (mock).
"""
import datetime
import os

import pandas as pd


def test_p1_theme_section_header_optional_subtitle():
    import ui.styles.theme as th

    calls = []
    import streamlit as st

    orig = st.markdown
    st.markdown = lambda *a, **k: calls.append((a, k))
    try:
        th.render_section_header("Baslik")
        th.render_section_header("Baslik", "Alt baslik")
        th.render_section_header("Baslik", None)
    finally:
        st.markdown = orig
    assert len(calls) == 3
    # 1-arg cagri alt-baslik div'i icermez, 2-arg icerir.
    assert "Alt baslik" not in str(calls[0])
    assert "Alt baslik" in str(calls[1])


def test_p1_fetch_epias_yat_orders_midnight_window(monkeypatch):
    import services.curtailment_service as cs
    import services.epias_service as ep

    class _Resp:
        status_code = 200

        def json(self):
            return {
                "items": [
                    {
                        "hour": "01:00",
                        "downRegulationZeroCoded": 5.0,
                        "downRegulationOneCoded": 3.0,
                        "downRegulationTwoCoded": 2.0,
                        "downRegulationDelivered": 9.0,
                    },
                    {"hour": "15:00", "downRegulationZeroCoded": 0.0,
                     "downRegulationOneCoded": 0.0, "downRegulationTwoCoded": 0.0,
                     "downRegulationDelivered": 0.0},
                ]
            }

    class _Sess:
        def post(self, *a, **k):
            return _Resp()

    class _Client:
        def __init__(self, *a, **k):
            self.session = _Sess()

        def get_tgt(self, *a, **k):
            return "TGT"

    monkeypatch.setattr(ep, "EpiasClient", _Client)
    # Gece yarisini gecen pencere: 22:00 -> ertesi gun 02:00, 01:00 dilimi iceride.
    start = datetime.datetime(2026, 11, 28, 22, 0, 0)
    end = datetime.datetime(2026, 11, 29, 2, 0, 0)
    res = cs.fetch_epias_yat_orders(start, end)
    assert res["yat_active"] is True
    assert res["total_down_mw"] == 10.0
    assert len(res["active_hours"]) == 1
    # Pencere disi saat ayiklanir.
    res2 = cs.fetch_epias_yat_orders(
        datetime.datetime(2026, 11, 28, 10, 0, 0),
        datetime.datetime(2026, 11, 28, 11, 0, 0),
    )
    assert res2["yat_active"] is False


def test_p1_preview_single_interval_nan_fallback(monkeypatch):
    import services.curtailment_major_reconciler as rec

    fake = pd.DataFrame([{
        "major_aktif_turbin_sayisi": 0,
        "major_aktif_turbinler": "",
        "major_potansiyel_mwh": 0.0,
        "emre_amade_possible_mw": float("nan"),
        "major_cakisma_dusum_mwh": 0.0,
        "net_talimat_kayip_mwh": 5.0,
        "major_hesap_yontemi": "TEST",
    }])
    monkeypatch.setattr(
        rec, "reconcile_curtailment_with_major_downtimes", lambda *a, **k: fake
    )
    out = rec.preview_single_interval_major_overlap(
        santral_adi="Saros",
        start_dt=datetime.datetime(2026, 11, 28, 10, 0, 0),
        end_dt=datetime.datetime(2026, 11, 28, 11, 0, 0),
        talimat_turu="YAT TALIMATI",
        possible_mwh=100.0,
        kgup_mwh=100.0,
        talimat_mwh=60.0,
        osos_mwh=40.0,
        sure_saat=1.0,
        brut_kayip_mwh=60.0,
    )
    # NameError vermeden possible_mwh'e dusmeli.
    assert out["emre_amade_possible_mw"] == 100.0


def test_p1_loader_allowlist():
    from views.loader import _validate_view_path

    ok = _validate_view_path("views/9_Filo_Ozeti.py")
    assert ok.lower().endswith("9_filo_ozeti.py")

    import pytest

    # Repo-disi / traversal reddedilir.
    with pytest.raises(ValueError):
        _validate_view_path("../disari.py")
    with pytest.raises(ValueError):
        _validate_view_path("C:/Windows/System32/x.py")
    # .py disi reddedilir.
    with pytest.raises(ValueError):
        _validate_view_path("views/veri.xlsx")
    # Olmayan dosya FileNotFoundError.
    with pytest.raises(FileNotFoundError):
        _validate_view_path("views/0_olmayan_sayfa_xyz.py")


def test_p1_loader_route_targets_dirs_allowed():
    from navigation import route_targets as rt
    from views.loader import _ALLOWED_VIEW_DIRS

    for m in (
        rt.TURBINE_VIEW_MAP,
        rt.OPERATIONS_VIEW_MAP,
        rt.FORECAST_VIEW_MAP,
        rt.ANALYSIS_VIEW_MAP,
        rt.ASSETS_VIEW_MAP,
    ):
        for v in m.values():
            top = os.path.normpath(str(v)).split(os.sep)[0]
            assert top in _ALLOWED_VIEW_DIRS, v


def test_p1_tab_rca_uses_scattergl_for_markers():
    p = os.path.join("views", "components", "tab_rca.py")
    src = open(p, encoding="utf-8").read()
    assert "go.Scattergl(" in src
    # isaretleyici izlerde ham SVG Scatter kalmamali.
    assert "x=df_norm_sample['ws_plot'], y=df_norm_sample[p_col], mode='markers'" in src
    assert "x=df_der_sample['ws_plot'], y=df_der_sample[p_col], mode='markers'" in src
    n_scatter_markers = src.count("go.Scatter(\n                x=df_")
    assert n_scatter_markers == 0
