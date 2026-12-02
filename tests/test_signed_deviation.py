"""
Regresyon kilitleri: işaretli sapma yalnızca ÜRETEN dilimlerden.
- Rölanti (power=0) dilim sayısı sonucu değiştiremez.
- Hesap motoru Exp_Run/Act_Run kolonlarını üretir.
"""
import pandas as pd

from calculators.losses import calculate_power_curve_anomalies_cached


def _pc_curves():
    pc = pd.DataFrame({
        "Wind": [float(w) for w in range(0, 26)],
        "Power": [float(w) * 200.0 for w in range(0, 26)],
    })
    return {"PCX": pc}


def _frame(n_prod, n_idle):
    ts = pd.date_range("2026-01-01", periods=n_prod + n_idle, freq="10min")
    return pd.DataFrame({
        "PCTimeStamp": ts,
        "Turbine": ["T01"] * (n_prod + n_idle),
        "Wind": [8.0] * (n_prod + n_idle),
        "Power": [1500.0] * n_prod + [0.0] * n_idle,
    })


def _run(df):
    out = calculate_power_curve_anomalies_cached(
        df_filtered=df,
        wind_col="Wind",
        power_col="Power",
        wind_speed_range=(3.0, 25.0),
        pc_mapping={"T01": "PCX"},
        pc_curves=_pc_curves(),
        plant_meta={},
        use_density=False,
    )
    assert not out.empty
    return out.iloc[0]


def test_run_columns_emitted():
    row = _run(_frame(6, 2))
    assert row["Exp_Run_MWh"] > 0
    assert row["Act_Run_MWh"] > 0


def test_idle_slices_do_not_move_signed_deviation():
    """2 rölanti vs 5 rölanti: üreten dilim aynıysa işaretli sapma aynı."""
    a = _run(_frame(6, 2))
    b = _run(_frame(6, 5))

    def signed(exp, act):
        return (exp - act) / max(exp, 1e-9) * 100.0 if exp > 0 else 0.0

    sa = signed(a["Exp_Run_MWh"], a["Act_Run_MWh"])
    sb = signed(b["Exp_Run_MWh"], b["Act_Run_MWh"])
    # Üreten dilimde beklenen 1600, gerçekleşen 1500 -> %6.25; rölanti etkilemez
    assert abs(sa - 6.25) < 0.01
    assert abs(sb - 6.25) < 0.01
    assert abs(sa - sb) < 1e-9
