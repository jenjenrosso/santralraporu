"""PAKET 4 regresyon kilitleri: tahmin maskesi + reconciler birleştirme.

Headless + izole; `data/` dizinine yazılmaz.
"""
import pandas as pd
import numpy as np


def test_merge_intervals_keeps_stop_and_derate_separate():
    from services.curtailment_major_reconciler import _merge_intervals_ns as m
    ns = 10 ** 9
    h = 3600 * ns
    # 30 dk tam duruş + 2 sa derate örtüşmesi: tür birleşmez.
    out = m([(0, 30 * 60 * ns, None), (0, 2 * h, 1500.0)])
    assert len(out) == 2
    kinds = sorted([lim is None for _, _, lim in out], reverse=True)
    assert kinds == [True, False]
    # Aynı tür iç içe aralıklar birleşir.
    out2 = m([(0, 2 * h, 1500.0), (30 * 60 * ns, 3 * h, 1200.0)])
    assert len(out2) == 1 and out2[0][2] == 1200.0
    out3 = m([(0, h, None), (30 * 60 * ns, 2 * h, None)])
    assert len(out3) == 1 and out3[0][2] is None


def _mini_fc(n=6, start="2026-03-01 00:00"):
    ts = pd.date_range(start, periods=n, freq="h")
    return pd.DataFrame({
        "time": ts,
        "calibrated_wind_speed": [8.0] * n,
        "air_density": [1.20] * n,
        "icing_risk_pct": [0.0] * n,
    })


def _mini_curve():
    return pd.DataFrame({"w": [0, 3, 4, 6, 8, 10, 12, 25],
                         "p": [0, 0, 200, 800, 1500, 3000, 3450, 3450]})


def test_future_major_downtime_does_not_zero_today():
    from services.forecast_realization import apply_forecast_v2_realization
    df_fc = _mini_fc()
    wind = {"T1": np.full(len(df_fc), 8.0)}
    base = dict(mapping={"T1": "c1"}, curves={"c1": _mini_curve()},
                profile_df=pd.DataFrame(), turb_wind_dict=wind)
    _, v2_free = apply_forecast_v2_realization(
        df_fc=df_fc, turbines=["T1"], major_constraints={}, **base)
    assert float(np.sum(v2_free["T1"])) > 0.0
    # 48 saat sonra başlayacak tam duruş bugünkü tahmini sıfırlamaz (eski kod sıfırlardı).
    s = pd.Timestamp(df_fc["time"].iloc[0]) + pd.Timedelta(hours=48)
    mc = {"T1": {"mode": "stop", "limit_kw": None, "start_ts": s,
                 "end_ts": s + pd.Timedelta(hours=2), "is_ongoing": False}}
    _, v2_fut = apply_forecast_v2_realization(
        df_fc=df_fc, turbines=["T1"], major_constraints=mc, **base)
    assert np.allclose(v2_fut["T1"], v2_free["T1"])
    # Hâlâ süren duruş tüm pencereyi sıfırlar.
    mc_now = {"T1": {"mode": "stop", "limit_kw": None,
                     "start_ts": pd.Timestamp(df_fc["time"].iloc[0]) - pd.Timedelta(hours=1),
                     "end_ts": pd.Timestamp(df_fc["time"].iloc[-1]) + pd.Timedelta(hours=1),
                     "is_ongoing": False}}
    _, v2_now = apply_forecast_v2_realization(
        df_fc=df_fc, turbines=["T1"], major_constraints=mc_now, **base)
    assert float(np.sum(v2_now["T1"])) == 0.0
