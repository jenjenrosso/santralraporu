"""
Quarantine Eşik Testleri (Faz 0 kilidi)
---------------------------------------
calculators/aerodynamics.py::calculate_fleet_spatial_yaw_misalignment
içindeki >15° karantina kuralını mühürler. Kural değişmeden
komşu seçimi / veri yolu değişemez.
"""
import pandas as pd
import numpy as np
import pytest

from calculators.aerodynamics import calculate_fleet_spatial_yaw_misalignment


def _fleet(directions: dict, n_hours: int = 12) -> pd.DataFrame:
    """Her türbin için sabit yönlü sentetik SCADA üretir."""
    ts = pd.date_range("2026-03-01 00:00", periods=n_hours, freq="10min")
    rows = []
    for turb, deg in directions.items():
        for t in ts:
            rows.append({
                "PCTimeStamp": t,
                "Turbine": turb,
                "Ambient WindSpeed Avg.": 8.0,
                "Production LatestAverage Total Active Power Avg.": 1500.0,
                "NacelleDir": float(deg),
            })
    return pd.DataFrame(rows)


def _meta(turbs):
    base_lat, base_lon = 40.36, 28.16
    return {t: {"latitude": base_lat + i * 0.005, "longitude": base_lon + i * 0.005}
            for i, t in enumerate(turbs)}


def test_biased_turbine_quarantined_and_flagged():
    """+18° sapmalı türbin filo konsensüsünden karantinaya alınır + Ofset işaretlenir.

    Not: karantina (1. aşama, konsensüs) ile satır statüsü (2. aşama, komşu
    medyanı) ayrı kurallardır; bu test ikisini birlikte mühürler.
    """
    dirs = {"T01": 180.0, "T02": 180.5, "T03": 179.5, "T04": 180.2, "T05": 202.0}
    df = _fleet(dirs)
    res, _ = calculate_fleet_spatial_yaw_misalignment(
        df_scada=df, plant_meta=_meta(list(dirs)),
        wind_col="Ambient WindSpeed Avg.",
        power_col="Production LatestAverage Total Active Power Avg.",
        abs_dir_col="NacelleDir", k_neighbors=2,
    )
    row05 = res[res["Turbine"] == "T05"].iloc[0]
    assert "Ofset" in row05["Status"]
    assert row05["Abs_Yaw_Bias"] > 15.0
    # Sağlıklı türbinlerin komşu listesinde karantinalı türbin olmamalı
    row01 = res[res["Turbine"] == "T01"].iloc[0]
    assert "T05" not in row01["Neighbors_Detail"]


def test_borderline_turbine_is_kept():
    """+14.9° sapma karantinaya girmez; Kritik sapma olarak raporlanır."""
    df = _fleet({"T01": 180.0, "T02": 180.5, "T03": 194.9})
    res, _ = calculate_fleet_spatial_yaw_misalignment(
        df_scada=df, plant_meta=_meta(["T01", "T02", "T03"]),
        wind_col="Ambient WindSpeed Avg.",
        power_col="Production LatestAverage Total Active Power Avg.",
        abs_dir_col="NacelleDir", k_neighbors=2,
    )
    row03 = res[res["Turbine"] == "T03"].iloc[0]
    assert "Kritik" in row03["Status"]
    row01 = res[res["Turbine"] == "T01"].iloc[0]
    assert "T03" in row01["Neighbors_Detail"]


def test_majority_biased_fallback_keeps_all():
    """Çoğunluk karantinaya düşerse (imkânsız senaryo) tüm türbinler tutulur."""
    df = _fleet({"T01": 196.0, "T02": 164.0, "T03": 180.0})
    res, _ = calculate_fleet_spatial_yaw_misalignment(
        df_scada=df, plant_meta=_meta(["T01", "T02", "T03"]),
        wind_col="Ambient WindSpeed Avg.",
        power_col="Production LatestAverage Total Active Power Avg.",
        abs_dir_col="NacelleDir", k_neighbors=2,
    )
    # healthy_pool<2 kuralı devreye girer: kimse dışlanmaz, 3 satır raporlanır
    assert len(res) == 3
    assert set(res["Turbine"]) == {"T01", "T02", "T03"}


def test_empty_and_single_coord_fail_closed():
    """Verisiz / tek koordinatlı çağrı boş döner (kilitlenme yok)."""
    df = _fleet({"T01": 180.0})
    res, _ = calculate_fleet_spatial_yaw_misalignment(
        df_scada=df, plant_meta={"T01": {"latitude": 40.0, "longitude": 28.0}},
        wind_col="Ambient WindSpeed Avg.",
        power_col="Production LatestAverage Total Active Power Avg.",
        abs_dir_col="NacelleDir",
    )
    assert res.empty
    res2, _ = calculate_fleet_spatial_yaw_misalignment(df_scada=pd.DataFrame())
    assert res2.empty


def pytest_approx(x, tol):
    return pytest.approx(x, abs=tol)
