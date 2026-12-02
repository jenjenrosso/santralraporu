"""
Dashboard toplama değişmezleri: aylık toplam == günlük toplam.
Kilit ATMASI DURUMUNDA: önce services/dashboard_agg.py'deki son değişikliği
incele; toplama mantığı değişmediyse test verisini değil kodu sorgula.
"""
import pandas as pd
import pytest
from services.dashboard_agg import aggregate_monthly


def _sentetik():
    idx = pd.date_range("2026-07-29", periods=45, freq="D")
    rows = []
    for t in ["WTG01", "WTG02"]:
        for i, d in enumerate(idx):
            rows.append({"Date": d.date(), "Turbine": t,
                         "Prod_MWh": float(i % 7 + 1) * (10.0 if t == "WTG01" else 5.0),
                         "Theo_MWh": 100.0,
                         "Down_Loss_MWh": float(i % 3),
                         "Run_Hours": 20.0})
    return pd.DataFrame(rows)


def test_monthly_sums_equal_daily():
    df = _sentetik()
    m = aggregate_monthly(df)
    for c in ["Prod_MWh", "Theo_MWh", "Down_Loss_MWh", "Run_Hours"]:
        assert round(float(m[c].sum()), 6) == round(float(df[c].sum()), 6), c
    assert set(m["Ay"].tolist()) == {"Tem 2026", "Ağu 2026", "Eyl 2026"}


def test_turbine_filter_and_cf():
    df = _sentetik()
    m = aggregate_monthly(df, turbine="WTG01", capacity_mw=3.0)
    assert (m["Turbine"] == "WTG01").all()
    assert "CF" in m.columns
    # Ağustos: 31 gün × 24 sa × 3.0 MW payda
    aug = m[m["Ay"] == "Ağu 2026"].iloc[0]
    beklenen = round(aug["Prod_MWh"] / (3.0 * 31 * 24) * 100.0, 2)
    assert aug["CF"] == beklenen


def test_empty_and_missing():
    assert aggregate_monthly(pd.DataFrame()).empty
    assert aggregate_monthly(pd.DataFrame([{"Date": "2026-08-01"}]), turbine="YOK").empty
    assert aggregate_monthly(None).empty


def test_dash_leaf_contract():
    from views_dashboard import DASH_LEAVES, LIVE_DASH_LEAVES, GES_DASH_LEAVES, GES_PLANT
    assert len(DASH_LEAVES) == 9
    assert len(GES_DASH_LEAVES) == 3
    assert len(set(DASH_LEAVES) | set(GES_DASH_LEAVES)) == 12
    assert set(LIVE_DASH_LEAVES) <= set(DASH_LEAVES)
    assert GES_PLANT == "9 - Saros WPP"


def test_pc_cut_speeds():
    from services.dashboard_agg import pc_cut_speeds
    df = pd.DataFrame([[0.0, 0.0], [3.0, 0.0], [4.0, 150.0], [25.0, 3000.0], [30.0, 0.0]])
    ci, co, rated = pc_cut_speeds(df)
    assert ci == 4.0 and co == 30.0 and rated == 3000.0
    assert pc_cut_speeds(pd.DataFrame()) == (None, None, 0.0)


def test_parse_model():
    from services.dashboard_agg import parse_model
    assert parse_model("Siemens SWT 2.3-108") == ("Siemens", "SWT 2.3-108")
    assert parse_model("Nordex N163-5.9 MW") == ("Nordex", "N163-5.9")
    assert parse_model("GE 5.5-158") == ("GE", "5.5-158")
    assert parse_model("") == ("—", "—")


def test_cf_effective():
    from services.dashboard_agg import cf_effective
    assert cf_effective(100.0, 2.0, 100.0, 0.0) == 50.0
    assert cf_effective(100.0, 2.0, 0.0, 0.0) == 0.0
    assert cf_effective(100.0, 0.0, 100.0, 0.0) == 0.0


def test_daily_breakdown_passthrough():
    from services.dashboard_agg import daily_breakdown
    df = pd.DataFrame({"Date": ["2026-08-01", "2026-08-02"],
                       "Turbine": ["T1", "T1"], "Prod_MWh": [10.0, 20.0]})
    out = daily_breakdown(df, "T1")
    assert out["Prod_MWh"].tolist() == [10.0, 20.0]
    assert daily_breakdown(df, "YOK").empty


def test_sector_index_cardinal():
    from services.dashboard_agg import sector_index
    import numpy as np
    idx = sector_index([0, 11.24, 11.26, 180, 359, 360, -10])
    assert idx.tolist() == [0, 0, 1, 8, 0, 0, 0]


def test_sector_summary_totals():
    from services.dashboard_agg import sector_summary
    import numpy as np
    w = [8.0, 8.0, 10.0, 10.0]
    d = [0.0, 0.0, 90.0, 90.0]
    p = [1000.0, 2000.0, 3000.0, 4000.0]
    out = sector_summary(w, d, p, loss=[100.0, 0.0, 50.0, 50.0], n_sectors=4)
    assert len(out) == 4
    assert float(out["energy_mwh"].sum()) == pytest.approx(10000.0 * 10.0 / 60000.0, abs=0.01)
    assert float(out["loss_mwh"].sum()) == pytest.approx(200.0 * 10.0 / 60000.0, abs=0.01)
    assert float(out.loc[out["sector"] == 0, "mean_wind"].iloc[0]) == 8.0
    assert sector_summary([], [], []).empty


def test_expected_and_ratio():
    from services.dashboard_agg import expected_power, performance_ratio
    import numpy as np
    exp = expected_power([5.0, 30.0], [0.0, 10.0], [0.0, 1000.0])
    assert list(exp) == [500.0, 0.0]
    r = performance_ratio([900.0, 100.0, 50.0], [1000.0, 1000.0, 10.0])
    assert r[0] == 90.0 and r[1] == 10.0
    assert np.isnan(r[2])


def test_binned_median_guards():
    from services.dashboard_agg import binned_median
    import numpy as np
    c, m, n = binned_median([1.0, 1.1, 1.2, 5.0], [10.0, 20.0, 30.0, 99.0],
                            bin_width=1.0, x_min=0.0, x_max=6.0, min_count=3)
    assert n[1] == 3 and m[1] == 20.0
    assert n[5] == 1 and np.isnan(m[5])
    assert binned_median([], [])[0].size > 0


def test_daily_kpis_math():
    from services.dashboard_agg import daily_kpis
    df = pd.DataFrame({"Date": ["2026-08-01", "2026-08-02"],
                       "Prod_MWh": [48.0, 24.0], "Run_Hours": [24.0, 12.0],
                       "Down_Loss_MWh": [0.0, 6.0]})
    out = daily_kpis(df, 2.0)
    assert out["Availability"].tolist() == [100.0, 50.0]
    assert out["CF"].tolist() == [100.0, 50.0]
    assert out["Loss_CF"].tolist() == [0.0, 12.5]
    assert daily_kpis(df, 0.0)["CF"].tolist() == [0.0, 0.0]


def test_oem_logo_datauri():
    import os as _os
    import tempfile as _tf
    from services.dashboard_agg import oem_logo_datauri
    assert oem_logo_datauri("") == ""
    assert oem_logo_datauri("BilinmeyenMarkaXYZ", assets_dir="/yok/boyle/yer") == ""
    with _tf.TemporaryDirectory() as tmp:
        with open(_os.path.join(tmp, "vestas.png"), "wb") as f:
            f.write(b"\x89PNG-fake-bytes")
        uri = oem_logo_datauri("Vestas", assets_dir=tmp)
        assert uri.startswith("data:image/png;base64,")
        assert oem_logo_datauri("../../etc", assets_dir=tmp) == ""
