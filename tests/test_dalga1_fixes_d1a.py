# -*- coding: utf-8 -*-
"""DALGA 1 (FAZ D1-A) — domain/ ve loaders/ kritik veri bütünlüğü düzeltme testleri.

Kapsam (6 madde):
1. domain/operational_limits: registry eşleşmesinde spesifik model kodu (N163),
   genel üretici anahtarından (NORDEX) önce gelir.
2. loaders/daily_summary_builder: ayrışık limit yolunda b_curt_der tanımlı →
   Inferred_Curtail_* sıfır kalmıyor; NameError gizlemesi yok.
3. loaders/daily_summary_builder: eksik güç maskesi etkin kısıntı maskesi
   (in_curt_eff) kullanır; PPC ile açıklanan dilim telemetri kopuğu sayılmaz.
4. loaders/event_processor.parse_gamesa_aws_excel: Device yoksa Turbine korunur,
   Device NaN/boşsa mevcut Turbine kullanılır, ikisi de yoksa boş çerçeve döner.
5. loaders/metadata_loader.is_active_curtailment_row_mask: bozuk girdide
   tüm satırları True döndürmez; uyarı loglayıp yeniden fırlatır (çağıran boş
   aralık listesiyle döner).
6. loaders/metadata_loader.load_curtailment_intervals: aynı santralin tüm
   eşleşen sayfaları birleştirilir; provenance imzası da tüm eşleşen sayfaları
   kapsar.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest

from domain.operational_limits import get_turbine_operational_limits
from loaders import daily_summary_builder as dsb
from loaders.event_processor import parse_gamesa_aws_excel
from loaders.metadata_loader import (
    is_active_curtailment_row_mask,
    load_curtailment_intervals,
)


# ---------------------------------------------------------------------------
# 1) Registry: spesifik model kodu genel üretici kuralına ezilmez
# ---------------------------------------------------------------------------
def test_operational_limits_specific_model_beats_generic_manufacturer():
    n163 = get_turbine_operational_limits("Nordex N163/5.X")
    assert n163.turbine_model == "Nordex N163/5.X"
    assert n163.rated_rotor_rpm == pytest.approx(11.8)
    assert get_turbine_operational_limits("N163/5.X").turbine_model == "Nordex N163/5.X"
    assert get_turbine_operational_limits("N163 5.x mod0.a").rated_rotor_rpm == pytest.approx(11.8)

    # Genel üretici kuralı hâlâ çalışır (N163 içermeyen Nordex modelleri)
    assert get_turbine_operational_limits("Nordex N117").turbine_model == "Nordex N117/N131/N163"
    assert get_turbine_operational_limits("NORDEX N131").rated_rotor_rpm == pytest.approx(13.5)

    # Diğer spesifik modeller genel kurala ezilmez / geriye dönük uyum korunur
    assert get_turbine_operational_limits("GE 5.5-158 Cypress").turbine_model == "GE 5.5-158 Cypress"
    assert get_turbine_operational_limits("Vestas V112").reference_air_density_kg_m3 == pytest.approx(1.150)
    assert get_turbine_operational_limits("Vestas V112B").turbine_model == "Vestas V112-3.0/3.3MW"
    assert get_turbine_operational_limits("Gamesa G114").turbine_model == "Siemens Gamesa G97/G114"
    assert get_turbine_operational_limits("UNKNOWN_MODEL_XYZ").turbine_model == "GENERIC_TURBINE"
    assert get_turbine_operational_limits(None).turbine_model == "GENERIC_TURBINE"


# ---------------------------------------------------------------------------
# Ortak yardımcılar (daily summary testleri için)
# ---------------------------------------------------------------------------
def _curves_and_meta(power_kw_at_rated: float = 3000.0):
    ws = np.linspace(0.0, 25.0, 26)
    # 10 m/s'de 2450 kW (3 kW/m/s eğim); 3000 kW'ta doyar.
    pw = np.clip((ws - 3.0) * 350.0, 0.0, power_kw_at_rated)
    pw[ws < 3.0] = 0.0
    mapping = {"WTG01": "C1"}
    curves = {"C1": pd.DataFrame({"WindSpeed": ws, "Power_kW": pw})}
    meta = {
        "WTG01": {
            "capacity_kw": power_kw_at_rated,
            "oem": "GE",
            "total_hub_altitude_m": 100.0,
        }
    }
    return mapping, curves, meta


# ---------------------------------------------------------------------------
# 2) Ayrışık limit yolu: b_curt_der tanımlı, Inferred_Curtail_* sıfır kalmaz
# ---------------------------------------------------------------------------
def test_split_limit_path_defines_b_curt_der_and_reports_inferred_curtail(monkeypatch):
    ts = pd.date_range("2026-03-20 00:00", periods=6, freq="10min")
    df = pd.DataFrame(
        {
            "PCTimeStamp": ts,
            "Turbine": "WTG01",
            "ActivePower_kW": 1200.0,
            "WindSpeed_ms": 10.0,
            "AmbientTemp_C": 15.0,
            # Ayrışık limit kolonları: dış limit 1200 kW üretimi kısıyor, dahili limit yok.
            "External Power Limit": 1200.0,
            "Internal Power Limit": np.nan,
        }
    )
    # Hiç resmi Excel YAT aralığı yok; otomatik PPC tespiti tüm 6 dilimi kapsıyor.
    monkeypatch.setattr(dsb, "load_curtailment_intervals", lambda _plant: [])
    mapping, curves, meta = _curves_and_meta()
    inf_iv = [(ts[0], ts[-1] + pd.Timedelta(minutes=10))]

    out = dsb.build_daily_summary(
        "TestPlant",
        df,
        mapping=mapping,
        curves=curves,
        turbine_meta=meta,
        inferred_curt_intervals=inf_iv,
    )
    assert len(out) == 1
    row = out.iloc[0]
    # Theo 10 m/s'de 2450 kW; dış limit 1200 kW → dilim başına 1250 kW kısıntı.
    expected_mwh = 1250.0 * (10.0 / 60.0) / 1000.0 * 6
    assert row["Curtail_Derate_Loss_MWh"] == pytest.approx(expected_mwh, rel=1e-3)
    assert row["Inferred_Curtail_MWh_Standart"] == pytest.approx(expected_mwh, rel=1e-3)
    assert row["Inferred_Curtail_MWh_IEC"] > 0
    assert row["Inferred_Curtail_MWh_IEC"] <= row["Curtail_Derate_Loss_MWh_IEC"] + 1e-9


def test_split_limit_path_inferred_curtail_not_counted_when_official_yat(monkeypatch):
    """Resmi Excel YAT aralığındaki dilim 'otomatik PPC kaynaklı' sayılmaz."""
    ts = pd.date_range("2026-03-20 00:00", periods=6, freq="10min")
    df = pd.DataFrame(
        {
            "PCTimeStamp": ts,
            "Turbine": "WTG01",
            "ActivePower_kW": 1200.0,
            "WindSpeed_ms": 10.0,
            "AmbientTemp_C": 15.0,
            "External Power Limit": 1200.0,
            "Internal Power Limit": np.nan,
        }
    )
    official = [(ts[0], ts[-1] + pd.Timedelta(minutes=10))]
    monkeypatch.setattr(dsb, "load_curtailment_intervals", lambda _plant: official)
    mapping, curves, meta = _curves_and_meta()

    out = dsb.build_daily_summary(
        "TestPlant",
        df,
        mapping=mapping,
        curves=curves,
        turbine_meta=meta,
        inferred_curt_intervals=official,
    )
    row = out.iloc[0]
    assert row["Curtail_Derate_Loss_MWh"] > 0
    assert row["Inferred_Curtail_MWh_Standart"] == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# 3) Eksik güç maskesi etkin kısıntı maskesi (in_curt_eff) kullanır
# ---------------------------------------------------------------------------
def test_missing_power_mask_uses_effective_curtailment_mask(monkeypatch):
    ts = pd.date_range("2026-03-20 00:00", periods=8, freq="10min")
    # İlk 3 dilim normal; 3-5 NaN+Gap_Filled ve PPC kapsamında; 6-7 NaN+Gap_Filled PPC dışı.
    power = [1500.0, 1500.0, 1500.0, np.nan, np.nan, np.nan, np.nan, np.nan]
    gap = [False, False, False, True, True, True, True, True]
    df = pd.DataFrame(
        {
            "PCTimeStamp": ts,
            "Turbine": "WTG01",
            "ActivePower_kW": power,
            "WindSpeed_ms": 10.0,
            "AmbientTemp_C": 15.0,
            "ActivePowerLimit_kW": 3000.0,
            "Gap_Filled": gap,
        }
    )
    monkeypatch.setattr(dsb, "load_curtailment_intervals", lambda _plant: [])
    mapping, curves, meta = _curves_and_meta()
    inf_iv = [(ts[3], ts[5] + pd.Timedelta(minutes=10))]

    out = dsb.build_daily_summary(
        "TestPlant",
        df,
        mapping=mapping,
        curves=curves,
        turbine_meta=meta,
        inferred_curt_intervals=inf_iv,
    )
    row = out.iloc[0]
    # Yalnızca PPC kapsamı dışındaki 2 dilim eksik güç sayılır; PPC kapsamındaki 3 dilim sayılmaz.
    assert int(row["Missing_Power_Count"]) == 2
    # Eksik sayılmayan 6 dilimin teorik gücü korunur (6 × 2450 kW × 10 dk).
    expected_theo_mwh = 2450.0 * (10.0 / 60.0) / 1000.0 * 6
    assert row["Theo_MWh"] == pytest.approx(expected_theo_mwh, rel=1e-3)


# ---------------------------------------------------------------------------
# 4) Gamesa AWS Event parser: Device / Turbine kolon güvenliği
# ---------------------------------------------------------------------------
def _gamesa_aws_header(include_device: bool, include_turbine: bool):
    cols = ["Start Date", "End Date"]
    if include_device:
        cols.append("Device")
    if include_turbine:
        cols.append("Turbine")
    cols += ["Event", "Category"]
    return cols


def test_gamesa_aws_keeps_existing_turbine_when_device_missing(tmp_path):
    cols = _gamesa_aws_header(include_device=False, include_turbine=True)
    df_in = pd.DataFrame(
        [
            ["01/03/2026 00:00", "01/03/2026 06:00", "WTG01", "RUNNING", "State"],
            ["01/03/2026 06:00", "01/03/2026 07:00", "WTG01", "10 Grid fault", "Alarm"],
        ],
        columns=cols,
    )
    path = tmp_path / "gamesa_no_device.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        df_in.to_excel(w, index=False, sheet_name="Events")

    out = parse_gamesa_aws_excel(path)
    assert not out.empty
    assert list(out["Turbine"].unique()) == ["WTG01"]
    assert float(out.iloc[0]["Event"]) == pytest.approx(10.0)


def test_gamesa_aws_nan_device_falls_back_to_turbine_column(tmp_path):
    cols = _gamesa_aws_header(include_device=True, include_turbine=True)
    df_in = pd.DataFrame(
        [
            # İlk satırda Device boş (NaN) ama Turbine dolu → satır kaybolmamalı.
            ["01/03/2026 00:00", "01/03/2026 01:00", None, "WTG05", "RUNNING", "State"],
            ["01/03/2026 05:00", "01/03/2026 06:00", "T02", "WTG02", "RUNNING", "State"],
        ],
        columns=cols,
    )
    # Kolon sırası: Start Date, End Date, Device, Turbine, Event, Category
    path = tmp_path / "gamesa_nan_device.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        df_in.to_excel(w, index=False, sheet_name="Events")

    out = parse_gamesa_aws_excel(path)
    assert not out.empty
    assert set(out["Turbine"].unique()) == {"WTG05", "WTG02"}


def test_gamesa_aws_without_device_or_turbine_returns_empty(tmp_path):
    cols = _gamesa_aws_header(include_device=False, include_turbine=False)
    df_in = pd.DataFrame(
        [["01/03/2026 00:00", "01/03/2026 01:00", "RUNNING", "State"]],
        columns=cols,
    )
    path = tmp_path / "gamesa_no_turbine.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        df_in.to_excel(w, index=False, sheet_name="Events")

    out = parse_gamesa_aws_excel(path)
    assert isinstance(out, pd.DataFrame)
    assert out.empty


def test_gamesa_aws_blank_device_only_returns_empty(tmp_path):
    cols = _gamesa_aws_header(include_device=True, include_turbine=False)
    df_in = pd.DataFrame(
        [["01/03/2026 00:00", "01/03/2026 01:00", "   ", "RUNNING", "State"]],
        columns=cols,
    )
    path = tmp_path / "gamesa_blank_device.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        df_in.to_excel(w, index=False, sheet_name="Events")

    out = parse_gamesa_aws_excel(path)
    assert isinstance(out, pd.DataFrame)
    assert out.empty


# ---------------------------------------------------------------------------
# 5) is_active_curtailment_row_mask: bozuk girdi "hepsi aktif" yalanı üretmez
# ---------------------------------------------------------------------------
class _BrokenFrame:
    index = [0, 1]

    @property
    def columns(self):
        raise RuntimeError("bozuk kolon yapısı")

    def __len__(self):
        return 2


def test_active_curtailment_mask_logs_and_reraises_on_broken_input(caplog):
    with caplog.at_level(logging.WARNING, logger="loaders.metadata_loader"):
        with pytest.raises(Exception):
            is_active_curtailment_row_mask(_BrokenFrame())
    assert "is_active_curtailment_row_mask" in caplog.text
    assert "bozuk kolon yapısı" in caplog.text


def test_load_curtailment_intervals_returns_empty_when_mask_fails(tmp_path, monkeypatch, caplog):
    import config.data_paths as dp
    from loaders import metadata_loader as ml

    pq = tmp_path / "curtailment_intervals.parquet"
    pd.DataFrame(
        [
            {
                "sheet_name": "Test Plant X",
                "start_dt": pd.Timestamp("2026-03-20 10:00"),
                "end_dt": pd.Timestamp("2026-03-20 11:00"),
                "talimat_turu": "YAT Talimatı",
            }
        ]
    ).to_parquet(pq, index=False)
    monkeypatch.setattr(dp, "oku_ortak", lambda ad: pq if ad == "curtailment_intervals.parquet" else tmp_path / ad)

    def _boom(_df):
        raise RuntimeError("kolon hatası")

    monkeypatch.setattr(ml, "is_active_curtailment_row_mask", _boom)
    ml.load_curtailment_intervals.clear()
    try:
        with caplog.at_level(logging.WARNING, logger="loaders.metadata_loader"):
            res = ml.load_curtailment_intervals("Test Plant X")
    finally:
        ml.load_curtailment_intervals.clear()
    assert res == []
    assert "Parquet curtailment okunamadı" in caplog.text


# ---------------------------------------------------------------------------
# 6) load_curtailment_intervals: tüm eşleşen sayfalar birleştirilir
# ---------------------------------------------------------------------------
def test_load_curtailment_intervals_merges_all_matching_sheets(tmp_path, monkeypatch):
    import config.data_paths as dp
    from loaders import metadata_loader as ml

    pq = tmp_path / "curtailment_intervals.parquet"
    base_rows = [
        {
            "sheet_name": "Saros",
            "start_dt": pd.Timestamp("2026-03-20 10:00"),
            "end_dt": pd.Timestamp("2026-03-20 11:00"),
            "talimat_turu": "YAT Talimatı",
        },
        {
            "sheet_name": "9 - Saros WPP",
            "start_dt": pd.Timestamp("2026-03-21 12:00"),
            "end_dt": pd.Timestamp("2026-03-21 13:00"),
            "talimat_turu": "YAT Talimatı",
        },
        {
            "sheet_name": "Pelit",
            "start_dt": pd.Timestamp("2026-03-22 08:00"),
            "end_dt": pd.Timestamp("2026-03-22 09:00"),
            "talimat_turu": "YAT Talimatı",
        },
    ]
    pd.DataFrame(base_rows).to_parquet(pq, index=False)
    monkeypatch.setattr(dp, "oku_ortak", lambda ad: pq if ad == "curtailment_intervals.parquet" else tmp_path / ad)

    ml.load_curtailment_intervals.clear()
    try:
        res = ml.load_curtailment_intervals("9 - Saros WPP")
    finally:
        ml.load_curtailment_intervals.clear()

    got = [(pd.Timestamp(s), pd.Timestamp(e)) for s, e in res]
    assert got == [
        (pd.Timestamp("2026-03-20 10:00"), pd.Timestamp("2026-03-20 11:00")),
        (pd.Timestamp("2026-03-21 12:00"), pd.Timestamp("2026-03-21 13:00")),
    ]
    # Başka santralin sayfası karışmaz
    assert all(s != pd.Timestamp("2026-03-22 08:00") for s, _ in got)


def test_curtailment_provenance_signature_covers_all_matching_sheets(tmp_path):
    from loaders.daily_summary_builder import _plant_curtailment_signature

    pq = tmp_path / "curtailment_intervals.parquet"
    rows = [
        {
            "sheet_name": "Saros",
            "start_dt": pd.Timestamp("2026-03-20 10:00"),
            "end_dt": pd.Timestamp("2026-03-20 11:00"),
            "talimat_turu": "YAT Talimatı",
            "saatlik_kayip_mwh": 10.0,
        },
        {
            "sheet_name": "9 - Saros WPP",
            "start_dt": pd.Timestamp("2026-03-21 12:00"),
            "end_dt": pd.Timestamp("2026-03-21 13:00"),
            "talimat_turu": "YAT Talimatı",
            "saatlik_kayip_mwh": 20.0,
        },
    ]
    pd.DataFrame(rows).to_parquet(pq, index=False)
    sig1 = _plant_curtailment_signature("9 - Saros WPP", str(pq))

    # İkinci eşleşen sayfaya yeni satır eklenince imza değişmeli (tüm eşleşen sayfalar hash'lenir)
    rows.append(
        {
            "sheet_name": "9 - Saros WPP",
            "start_dt": pd.Timestamp("2026-03-23 14:00"),
            "end_dt": pd.Timestamp("2026-03-23 15:00"),
            "talimat_turu": "YAT Talimatı",
            "saatlik_kayip_mwh": 30.0,
        }
    )
    pd.DataFrame(rows).to_parquet(pq, index=False)
    sig2 = _plant_curtailment_signature("9 - Saros WPP", str(pq))
    assert sig1 != "empty" and sig2 != "empty"
    assert sig1 != sig2
