# -*- coding: utf-8 -*-
"""Etiketsiz filo PPC kısıntı dedektörü + KGÜP satır filtresi testleri. data/'ya yazmaz."""
import numpy as np
import pandas as pd

from calculators.unlabeled_curtailment import (
    detect_unlabeled_fleet_curtailment_intervals as detect,
    intervals_to_bool_mask as to_mask,
)
from loaders.metadata_loader import is_active_curtailment_row_mask, load_curtailment_intervals


def _frame(n_turb=16, n_slots=6, base="2026-03-20 00:00", wind=12.0,
           limit=380.0, jitter=2.0, cap_kw=3450.0, dstates=None, seed=7):
    rng = np.random.default_rng(seed)
    ts = pd.date_range(base, periods=n_slots, freq="10min")
    rows = []
    for i in range(n_turb):
        t = f"WTG{i + 1:02d}"
        for tt in ts:
            p = limit + rng.normal(0, jitter) if limit else 3000.0
            rows.append({
                "ts": tt, "Turbine": t,
                "p": max(0.0, float(p)), "lim": limit,
                "ds": (dstates[i] if dstates else 18.0),
                "dtm": 0.0, "w": wind + float(rng.normal(0, 0.3)),
            })
    df = pd.DataFrame(rows)
    rated = {f"WTG{i + 1:02d}": cap_kw for i in range(n_turb)}
    return df, rated


def test_kgup_row_filter_keeps_active_curtailment_rows():
    df = pd.DataFrame({
        "talimat_turu": ["Talimat Yok", "Talimat Yok", "Talimat Yok", "YAT Talimatı", np.nan],
        "yat_kgup_orani": ["KGÜP'e Uy Talimatı", "talimat yok", "Curtailment", "x", ""],
        "saatlik_kayip_mwh": [5.0, 0.0, 0.0, 0.0, 0.0],
    })
    got = is_active_curtailment_row_mask(df).tolist()
    assert got == [True, False, True, True, False]


def test_positive_koru_like_fleet_cap_is_caught():
    df, rated = _frame()
    ivs = detect(df, "ts", "p", "lim", "ds", "dtm",
                 rated_by_turbine=rated, plant_rated_mw=55.2)
    assert len(ivs) == 1
    assert ivs[0][0] == pd.Timestamp("2026-03-20 00:00")
    assert ivs[0][1] == pd.Timestamp("2026-03-20 01:00")
    assert bool(to_mask(df["ts"].values, ivs).all())


def test_negative_no_binding_returns_empty():
    df, rated = _frame(limit=1400.0)
    df["p"] = 900.0
    assert detect(df, "ts", "p", "lim", "ds", "dtm",
                  rated_by_turbine=rated, plant_rated_mw=55.2) == []


def test_negative_single_turbine_internal_derate_not_caught():
    df, rated = _frame()
    keep = ["WTG01", "WTG02"]
    df.loc[~df["Turbine"].isin(keep), "lim"] = 3450.0
    df.loc[~df["Turbine"].isin(keep), "p"] = 3000.0
    assert detect(df, "ts", "p", "lim", "ds", "dtm",
                  rated_by_turbine=rated, plant_rated_mw=55.2) == []


def test_negative_single_slot_spike_not_caught():
    df, rated = _frame(n_slots=1)
    assert detect(df, "ts", "p", "lim", "ds", "dtm",
                  rated_by_turbine=rated, plant_rated_mw=55.2) == []


def test_mixed_oem_denominator_counts_only_limit_tagged():
    ts = pd.date_range("2026-06-01 00:00", periods=6, freq="10min")
    rows = []
    for i in range(10):
        for tt in ts:
            rows.append({"ts": tt, "Turbine": f"V{i + 1:02d}", "p": 2500.0,
                         "lim": 2500.0, "ds": 18.0, "dtm": 0.0})
    for i in range(8):
        for tt in ts:
            rows.append({"ts": tt, "Turbine": f"G{i + 1:02d}", "p": 2000.0,
                         "lim": np.nan, "ds": 0.0, "dtm": 0.0})
    df = pd.DataFrame(rows)
    rated = {f"V{i + 1:02d}": 3450.0 for i in range(10)}
    rated.update({f"G{i + 1:02d}": 2000.0 for i in range(8)})
    ivs = detect(df, "ts", "p", "lim", "ds", "dtm",
                 rated_by_turbine=rated, plant_rated_mw=50.0)
    assert len(ivs) == 1
    # lim sütunu yoksa sessizce boş döner
    assert detect(df, "ts", "p", None, "ds", "dtm", rated_by_turbine=rated) == []


def test_build_daily_summary_moves_inferred_loss_to_curtail():
    from loaders.daily_summary_builder import build_daily_summary

    ts = pd.date_range("2026-03-20 00:00", periods=6, freq="10min")
    recs = []
    for i in range(16):
        for tt in ts:
            recs.append({
                "PCTimeStamp": tt, "Turbine": f"WTG{i + 1:02d}",
                "ActivePower_kW": 380.0, "ActivePowerLimit_kW": 380.0,
                "WindSpeed_ms": 12.0,
                "Grid Production Power InternalDerateState": 18.0,
                "Grid Production Power InternalDerateTime": 0.0,
            })
    df_sc = pd.DataFrame(recs)
    curve_df = pd.DataFrame({"WindSpeed": [0.0, 12.0, 25.0], "Power": [0.0, 3300.0, 3300.0]})
    curves = {"PCX": curve_df}
    mapping = {f"WTG{i + 1:02d}": "PCX" for i in range(16)}
    tmeta = {f"WTG{i + 1:02d}": {"capacity_kw": 3450.0} for i in range(16)}
    out = build_daily_summary("Test Plant", df_sc, df_event=None,
                              mapping=mapping, curves=curves, turbine_meta=tmeta)
    assert not out.empty
    row = out.iloc[0]
    assert row["Derate_Loss_MWh_IEC"] == 0.0
    assert row["Curtail_Loss_MWh_IEC"] > 0.0
    assert row["Inferred_Curtail_MWh_IEC"] > 0.0
    assert row["Inferred_Curtail_MWh_IEC"] == row["Curtail_Loss_MWh_IEC"]
    # Enerji bilançosu tam kapanır: Prod + Curtail + Derate + Underperf - Overperf == Theo
    lhs = (row["Prod_MWh"] + row["Curtail_Loss_MWh"] + row["Derate_Loss_MWh"]
           + row["Underperf_MWh"] - row["Overperf_MWh"])
    assert lhs == row["Theo_MWh"]
    lhs_iec = (row["Prod_MWh"] + row["Curtail_Loss_MWh_IEC"] + row["Derate_Loss_MWh_IEC"]
               + row["Underperf_MWh_IEC"] - row["Overperf_MWh_IEC"])
    assert lhs_iec == row["Theo_MWh_IEC"]


def test_cache_decorator_on_loader_not_mask():
    # Bulgu 1: @safe_cache_data load_curtailment_intervals'ta olmali;
    # saf vektorel maske fonksiyonu dekore edilmemeli.
    assert hasattr(load_curtailment_intervals, "clear")
    assert not hasattr(is_active_curtailment_row_mask, "clear")


def test_inferred_excludes_excel_registered_slices(monkeypatch):
    # Bulgu 2: Inferred_* yalnizca Excel-disi ek dilimleri saymali.
    import loaders.daily_summary_builder as b
    from loaders.daily_summary_builder import build_daily_summary

    ts = pd.date_range("2026-03-20 00:00", periods=6, freq="10min")
    recs = []
    for i in range(16):
        for tt in ts:
            recs.append({
                "PCTimeStamp": tt, "Turbine": f"WTG{i + 1:02d}",
                "ActivePower_kW": 380.0, "ActivePowerLimit_kW": 380.0,
                "WindSpeed_ms": 12.0,
                "Grid Production Power InternalDerateState": 18.0,
                "Grid Production Power InternalDerateTime": 0.0,
            })
    df_sc = pd.DataFrame(recs)
    curve_df = pd.DataFrame({"WindSpeed": [0.0, 12.0, 25.0], "Power": [0.0, 3300.0, 3300.0]})
    curves = {"PCX": curve_df}
    mapping = {f"WTG{i + 1:02d}": "PCX" for i in range(16)}
    tmeta = {f"WTG{i + 1:02d}": {"capacity_kw": 3450.0} for i in range(16)}
    # Excel ilk 3 dilimi kapsar; inferred 6 dilimin tamamini kapsar.
    _inf_end = ts[5] + pd.Timedelta(minutes=10)
    monkeypatch.setattr(b, "load_curtailment_intervals", lambda plant_name=None: [(ts[0], ts[3])])
    out = build_daily_summary(
        "Test Plant", df_sc, df_event=None, mapping=mapping, curves=curves,
        turbine_meta=tmeta, inferred_curt_intervals=[(ts[0], _inf_end)],
    )
    assert not out.empty
    row = out.iloc[0]
    assert row["Curtail_Loss_MWh_IEC"] > 0.0
    assert row["Inferred_Curtail_MWh_IEC"] > 0.0
    # Homojen veride 3/6 dilim Excel-disi -> inferred curtail'in yarisidir.
    assert row["Inferred_Curtail_MWh_IEC"] == row["Curtail_Loss_MWh_IEC"] / 2.0


def test_rated_alias_map_resolves_serial_keys():
    # Bulgu 4: Saros/Pelit tipi seri-no anahtarlar WTGxx adiyla cozulmeli.
    from loaders.daily_summary_builder import _resolve_ppc_rated_map

    meta = {
        "53197363": {"turbine": "53197363", "designation": "T01", "capacity_kw": 5500.0},
        "53197364": {"turbine": "53197364", "designation": "T02", "capacity_kw": 5900.0},
    }
    rated, mw = _resolve_ppc_rated_map(meta)
    assert rated["WTG01"] == 5500.0
    assert rated["WTG02"] == 5900.0
    assert rated["53197363"] == 5500.0
    assert mw == (5500.0 + 5900.0) / 1000.0


def test_serial_keyed_plant_detects_with_alias_map():
    from loaders.daily_summary_builder import _resolve_ppc_rated_map

    df, _ = _frame(n_turb=4, n_slots=4)
    meta = {
        f"SN{i}": {"turbine": f"SN{i}", "designation": f"T{i:02d}", "capacity_kw": 3450.0}
        for i in range(1, 5)
    }
    rated, mw = _resolve_ppc_rated_map(meta)
    ivs = detect(df, "ts", "p", "lim", "ds", "dtm",
                 rated_by_turbine=rated, plant_rated_mw=mw)
    assert len(ivs) == 1
