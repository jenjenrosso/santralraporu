"""P3 (veri & hesap dogrulugu) paketi hedefli birim testleri.

Kapsam: cut-out referansi, run-sayaci SSOT kapisi, NaN-direncli metrikler,
mos rho_ref, Wh->kW medyan kurali, kapasite SSOT parity, tarih tek-yazici.
Ag cagrisi yok.
"""
import numpy as np
import pandas as pd


def test_p3_reference_power_cutout_is_zero():
    from calculators.root_cause import get_reference_power

    wind = np.arange(3.0, 25.5, 0.5)
    power = np.linspace(0.0, 3000.0, len(wind))
    curves = {"PC1": pd.DataFrame({"Wind": wind, "Power": power})}
    mapping = {"WTG01": "PC1"}
    p, pc_id, rated = get_reference_power(
        np.array([2.0, 10.0, 25.0, 30.0]), "WTG01", mapping, curves
    )
    assert pc_id == "PC1"
    assert rated == 3000.0
    assert p[0] == 0.0  # cut-in alti
    assert p[1] > 0.0
    assert p[2] == 3000.0  # egri ucu (interp dahil)
    assert p[3] == 0.0  # cut-out ustu firtina durusu -> 0 kW


def test_p3_run_counter_reliability_gate():
    from loaders.column_resolver import is_run_counter_reliable

    # Vestas-benzeri: %99-100 dolu, tamami >0 -> guvenilir (filtre korunur).
    assert is_run_counter_reliable(pd.Series([600.0] * 99 + [595.0])) is True
    # Gamesa all-zero: dolu ama pozitif yok -> guvenilmez.
    assert is_run_counter_reliable(pd.Series([0.0, 0.0, np.nan, 0.0])) is False
    # Saros-benzeri seyrek: %5 dolu -> guvenilmez.
    assert is_run_counter_reliable(pd.Series([600.0] + [np.nan] * 19)) is False
    # Kiyikoy-benzeri eksik donem: %61 dolu, hepsi >0 -> kapsam <%80 -> guvenilmez.
    assert is_run_counter_reliable(pd.Series([600.0] * 61 + [np.nan] * 39)) is False
    # Bos seri -> guvenilmez.
    assert is_run_counter_reliable(pd.Series([], dtype=float)) is False


def test_p3_kpi_uses_shared_reliability_gate_in_source():
    src = open("calculators/kpi_metrics.py", encoding="utf-8").read()
    assert "is_run_counter_reliable(df_tc_run[_run_col])" in src
    assert "if _run_col is not None and is_run_counter_reliable" in src
    # performace_pipeline da ayni yardimciya bagli (tek SSOT).
    pp = open("services/performance_pipeline.py", encoding="utf-8").read()
    assert "is_run_counter_reliable(" in pp


def test_p3_metrics_ignore_nan_pairs():
    from calculators.metrics import mae, rmse, wape, mape

    yt = np.array([100.0, np.nan, 300.0])
    yp = np.array([110.0, 999.0, 310.0])
    assert mae(yt, yp) == 10.0
    assert rmse(yt, yp) == 10.0
    assert wape(yt, yp) == (20.0 / 400.0) * 100.0
    assert mape(yt, yp) == ((10.0 / 100.0 + 10.0 / 300.0) / 2.0) * 100.0
    # Gecerli nokta kalmazsa 0.0 (NaN sizintisi yok).
    nan = np.array([np.nan, np.nan])
    assert mae(nan, nan) == 0.0
    assert rmse(nan, nan) == 0.0
    assert wape(nan, nan) == 0.0
    assert mape(nan, nan) == 0.0


def test_p3_metrics_clean_data_unchanged():
    from calculators.metrics import mae, rmse, wape

    yt = np.array([100.0, 200.0, 300.0, 400.0])
    yp = np.array([110.0, 190.0, 310.0, 390.0])
    assert mae(yt, yp) == 10.0
    assert rmse(yt, yp) == 10.0
    assert wape(yt, yp) == 4.0


def test_p3_mos_rho_ref_backward_compatible():
    from calculators.mos_calibrator import calculate_normalized_speed

    # Varsayilan davranis korunur.
    assert calculate_normalized_speed(10.0, 1.225) == 10.0
    # V112 Bandirma gercek referansi daha yuksek normalize hiz verir.
    v112 = calculate_normalized_speed(10.0, 1.225, rho_ref=1.150)
    assert v112 == 10.0 * ((1.225 / 1.150) ** (1.0 / 3.0))
    assert v112 > 10.0


def test_p3_wh_heuristic_median_rule():
    from loaders.event_processor import is_wh_power_series

    # Normal kW (sifirli uretim dahil) -> Wh degil.
    assert is_wh_power_series(pd.Series([0.0, 1500.0, 2000.0, 0.0, 1800.0])) is False
    # Normal 10-dk Wh -> Wh.
    assert is_wh_power_series(pd.Series([90000.0, 120000.0, 0.0, 100000.0])) is True
    # Tek patlak hucre (1e9) kW kolonunu bozmaz (ortalama kurali bozardi).
    assert is_wh_power_series(pd.Series([1500.0] * 99 + [1e9])) is False
    # Tamamen sifir -> Wh degil.
    assert is_wh_power_series(pd.Series([0.0, 0.0, 0.0])) is False


def test_p3_wh_heuristic_single_helper_in_source():
    src = open("loaders/event_processor.py", encoding="utf-8").read()
    assert "def is_wh_power_series(" in src
    assert src.count("is_wh_power_series(") >= 3  # tanim + 2 cagri
    assert "mean()) > 25000" not in src  # kopya ortalama kurali kalmadi


_EXPECTED_MW = {
    "aksu": 11.62,
    "yedigol": 27.27,
    "yahes": 27.27,
    "saros": 148.5,
    "kiyikoy": 100.0,
    "balabanli": 96.8,
    "bandirma": 91.05,
    "pelit": 82.6,
    "kartaldagi": 65.55,
    "harmanlik": 55.2,
    "mut": 55.2,
    "koru": 55.05,
    "fuat": 33.9,
}


def test_p3_capacity_ssot_parity():
    from services.kpi_engine import KNOWN_CAPACITIES_MW
    from services.curtailment_major_reconciler import (
        _ssot_fallback_capacities,
        resolve_plant_identity,
    )
    from services import era5_service as era5

    # Merkezi sozluk degerleri birebir kilitli.
    assert dict(KNOWN_CAPACITIES_MW) == _EXPECTED_MW
    # Reconciler yedegi merkezin aynisi.
    assert dict(_ssot_fallback_capacities()) == _EXPECTED_MW
    # Kimlik cozucu her slug icin ayni MW'yi dondurur.
    for slug, mw in _EXPECTED_MW.items():
        _pid, cap = resolve_plant_identity(slug)
        assert cap == mw, (slug, cap)
    # ERA5 zengin haritasi mw degerleri merkezle esit.
    slug_of = {
        "1 - Balabanli WPP": "balabanli", "2 - Bandirma WPP": "bandirma",
        "3 - Fuat WPP": "fuat", "4 - Harmanlik WPP": "harmanlik",
        "5 - Kartaldagi WPP": "kartaldagi", "6 - Kiyikoy WPP": "kiyikoy",
        "7 - Koru WPP": "koru", "8 - Mut WPP": "mut",
        "9 - Saros WPP": "saros", "10 - Pelit WPP": "pelit",
    }
    for pname, slug in slug_of.items():
        assert era5.PLANT_PROVINCE_MAPPING[pname]["mw"] == _EXPECTED_MW[slug]


def test_p3_curtailment_uses_ssot_in_source():
    src = open("services/curtailment_service.py", encoding="utf-8").read()
    assert "KNOWN_CAPACITIES = {" not in src  # yerel kopya kalmadi
    assert "KNOWN_CAPACITIES_MW as _SSOT_CAPACITIES_MW" in src


def test_p3_date_single_writer_mirrors():
    from utils.date_filter_store import set_global_range, PRESET_KEYS_WIDGET, PRESET_KEYS_MIRROR

    session = {}
    out = set_global_range(session, "2026-01-01", "2026-01-31", "custom")
    assert out == ("2026-01-01", "2026-01-31")
    assert session["active_filter_mode"] == "custom"
    assert session["global_date_picker"] == ("2026-01-01", "2026-01-31")
    for k in list(PRESET_KEYS_WIDGET) + list(PRESET_KEYS_MIRROR):
        assert session[k] == ("2026-01-01", "2026-01-31"), k
    assert session["global_start_date"] == "2026-01-01"
    assert session["global_end_date"] == "2026-01-31"


def test_p3_date_single_writer_wired_in_source():
    app = open("app.py", encoding="utf-8").read()
    assert app.count("set_global_range as _sgr_") >= 2 or (
        "set_global_range as _sgr_other" in app and "set_global_range as _sgr_an" in app
    )
    sb = open("navigation/sidebar_data_and_filters.py", encoding="utf-8").read()
    assert "set_global_range as _sgr_custom" in sb
    assert "set_global_range as _sgr_plant" in sb
    perf = open("views_analysis/1_Performans_ve_Guc_Egrisi.py", encoding="utf-8").read()
    assert "df_scada_raw = df_scada_raw.copy()" in perf
