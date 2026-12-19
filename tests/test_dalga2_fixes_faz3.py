"""FAZ 3 — Dalga 2 kritik hesaplama ve veri bütünlüğü düzeltme kilitleri.

Her test izoledir: tmp_path / bellek-içi DataFrame / monkeypatch kullanır,
canlı `data/` dosyalarına yazmaz.
"""
from __future__ import annotations

import datetime
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest


# ---------------------------------------------------------------------------
# 1) master_asset_seed — OEM çıkarım sırası (GE, Gamesa'dan önce)
# ---------------------------------------------------------------------------
def test_master_asset_seed_ge_model_ge_before_gamesa(tmp_path, monkeypatch):
    import services.master_asset_seed as seed
    import services.plant_data_service as pds

    monkeypatch.chdir(tmp_path)
    meta_dir = tmp_path / "data" / "ortak"
    meta_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "Test WPP": {
            "T01": {"model": "GE 2.75-120", "oem": ""},
            "T02": {"model": "GE-1.5sle", "oem": ""},
            "T03": {"model": "G128-5.0MW", "oem": ""},
            "T04": {"model": "Gamesa G114-2.0MW", "oem": ""},
        }
    }
    (meta_dir / "turbine_metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    monkeypatch.setattr(pds, "get_power_curve_metadata", lambda: ({}, {}, None))

    captured = []
    monkeypatch.setattr(seed.repo, "upsert_turbine", lambda rec, **k: captured.append(rec))
    seed._seed_turbines(db_path=str(tmp_path / "dummy.db"))

    by_code = {r["turbine_code"]: r["oem"] for r in captured}
    assert by_code == {
        "T01": "GE",
        "T02": "GE",
        "T03": "Gamesa",
        "T04": "Gamesa",
    }


# ---------------------------------------------------------------------------
# 2) epias_service.run_full_sync — merkezi dosya mevcut veriyle birleşir
# ---------------------------------------------------------------------------
def test_epias_run_full_sync_merges_existing_central(tmp_path, monkeypatch):
    import services.epias_service as ep

    monkeypatch.setattr(ep, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(
        ep,
        "BORUSAN_PLANTS",
        [
            {"plant_key": "Calisan WPP", "epias_name": "CALISAN RES", "type": "WIND"},
            {"plant_key": "Hatali WPP", "epias_name": "HATALI RES", "type": "WIND"},
        ],
    )

    central = tmp_path / "data" / "ortak" / "epias_realtime_generation.parquet"
    central.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        [
            {"Timestamp": pd.Timestamp("2026-12-01 00:00"), "Plant_Key": "Calisan WPP",
             "EPIAS_Plant_Name": "CALISAN RES", "Generation_MWh": 10.0},
            {"Timestamp": pd.Timestamp("2026-12-01 00:00"), "Plant_Key": "Hatali WPP",
             "EPIAS_Plant_Name": "HATALI RES", "Generation_MWh": 20.0},
        ]
    ).to_parquet(central, index=False)

    class FakeClient:
        def fetch_plant_history(self, p, start_date=None, end_date=None):
            if p["plant_key"] == "Hatali WPP":
                raise RuntimeError("API hatası")
            return pd.DataFrame(
                [
                    {"Timestamp": pd.Timestamp("2026-12-01 00:00"), "Plant_Key": "Calisan WPP",
                     "EPIAS_Plant_Name": "CALISAN RES", "Generation_MWh": 15.0},
                    {"Timestamp": pd.Timestamp("2026-12-02 00:00"), "Plant_Key": "Calisan WPP",
                     "EPIAS_Plant_Name": "CALISAN RES", "Generation_MWh": 11.0},
                ]
            )

    monkeypatch.setattr(ep, "EpiasClient", FakeClient)
    out = ep.run_full_sync(2026, 12)
    assert out == central

    df = pd.read_parquet(central)
    # Hatalı santralin eski satırı kaybolmamalı; yeni satır aynı anahtarda eskiyi ezmeli.
    assert len(df) == 3
    keyed = {(r["Plant_Key"], str(r["Timestamp"])): r["Generation_MWh"] for _, r in df.iterrows()}
    assert keyed[("Hatali WPP", "2026-12-01 00:00:00")] == 20.0
    assert keyed[("Calisan WPP", "2026-12-01 00:00:00")] == 15.0
    assert keyed[("Calisan WPP", "2026-12-02 00:00:00")] == 11.0


# ---------------------------------------------------------------------------
# 3) curtailment_service — regex=False eşleşme + geçersiz talimat türü reddi
# ---------------------------------------------------------------------------
def test_curtailment_epias_plant_match_literal_regex_false(tmp_path, monkeypatch):
    import services.curtailment_service as cs

    pq = tmp_path / "epias_realtime_generation.parquet"
    pd.DataFrame(
        [
            {"Timestamp": pd.Timestamp("2026-12-12 15:00:00"), "Plant_Key": "Santral (RES)",
             "EPIAS_Plant_Name": "SANTRAL RES", "Generation_MWh": 42.5},
        ]
    ).to_parquet(pq, index=False)

    monkeypatch.setattr(cs, "oku_ortak",
                        lambda name: pq if name == "epias_realtime_generation.parquet" else tmp_path / name)
    if hasattr(cs.fetch_epias_generation_for_window, "clear"):
        cs.fetch_epias_generation_for_window.clear()

    res = cs.fetch_epias_generation_for_window(
        "Santral (RES)",
        datetime.datetime(2026, 12, 12, 15, 0),
        datetime.datetime(2026, 12, 12, 16, 0),
    )
    assert res["found"] is True
    assert res["total_mwh"] == 42.5


def _curt_seed_df():
    return pd.DataFrame([
        {
            "sheet_name": "Saros",
            "start_dt": pd.Timestamp("2026-03-20 14:00:00"),
            "end_dt": pd.Timestamp("2026-03-20 15:00:00"),
            "tarih": 0, "baslangic_saat": 14.0, "bitis_saat": 15.0,
            "possible_power_mwh": 45.0, "kgup_mwh": 40.0,
            "yat_talimati_mwh": 10.0, "enerji_ticaret_curtailment_mwh": None,
            "yal_talimati_mwh": None, "osos_uretim_mwh": 30.0,
            "talimat_suresi_saat": 1.0, "saatlik_kayip_mwh": 5.0,
            "yat_kgup_orani": "Talimat: 10.0 MW", "uyari": "ilk kayit",
            "talimat_turu": "YAT TALİMATI", "kaynak": "web_form (Test)",
        },
    ])


def test_curtailment_invalid_talimat_turu_rejected(tmp_path, monkeypatch):
    import services.curtailment_service as cs

    p = tmp_path / "curt_invalid.parquet"
    _curt_seed_df().to_parquet(p, index=False)
    monkeypatch.setattr(cs, "get_parquet_path", lambda: str(p))

    ok_add, msg_add = cs.add_curtailment_entry(
        santral_adi="Saros",
        start_dt=datetime.datetime(2026, 3, 20, 15, 0),
        end_dt=datetime.datetime(2026, 3, 20, 16, 0),
        talimat_turu="YAT TALIMATI",  # VALID_TALIMAT_TURLERI'nde yok (İ yerine I)
        kayip_mwh=5.0,
    )
    assert not ok_add
    assert "Geçerli" in msg_add

    ok_upd, msg_upd = cs.update_curtailment_entry(
        index=0,
        santral_adi="Saros",
        start_dt=datetime.datetime(2026, 3, 20, 14, 0),
        end_dt=datetime.datetime(2026, 3, 20, 15, 0),
        talimat_turu="Rastgele Geçersiz Tür",
        kayip_mwh=5.0,
        aciklama="deneme",
    )
    assert not ok_upd
    assert "Geçerli" in msg_upd
    assert len(pd.read_parquet(p)) == 1


# ---------------------------------------------------------------------------
# 4) ingestion_service.recalculate_missing_event_losses — 0.0 ve force_all
# ---------------------------------------------------------------------------
def test_recalculate_missing_event_losses_zero_and_force_all(tmp_path, monkeypatch):
    import config.data_paths as dp
    import services.ingestion_service as ing

    ev = tmp_path / "event.parquet"
    df_ev = pd.DataFrame([
        {
            "Turbine": "WTG01", "Event": "E1",
            "Time from": pd.Timestamp("2026-12-01 10:00:00"),
            "Time to": pd.Timestamp("2026-12-01 11:00:00"),
            "Calculated Lost kWh (IEC)": 500.0,
            "Calculated Lost kWh (Standart)": 480.0,
            "Calculated Lost kWh (Selected)": 500.0,
            "Veri Durumu": "ESKI",
        },
        {
            "Turbine": "WTG02", "Event": "E2",
            "Time from": pd.Timestamp("2026-12-01 10:00:00"),
            "Time to": pd.Timestamp("2026-12-01 11:00:00"),
            "Calculated Lost kWh (IEC)": np.nan,
            "Calculated Lost kWh (Standart)": np.nan,
            "Calculated Lost kWh (Selected)": np.nan,
            "Veri Durumu": "ESKI",
        },
    ])
    df_ev.to_parquet(ev, index=False)

    monkeypatch.setattr(dp, "oku_event", lambda plant: ev)
    monkeypatch.setattr(dp, "event_path", lambda plant: ev)
    monkeypatch.setattr(
        ing, "_resolve_pc_and_meta",
        lambda plant_name, pc_mapping=None, pc_curves=None: (
            {"WTG01": "PC1", "WTG02": "PC1"},
            {"PC1": [(0.0, 0.0), (10.0, 1000.0)]},
            {},
        ),
    )

    def fake_calc(df_sub, sc_use, pc_mapping, pc_curves, use_density=True,
                  turbine_meta=None, plant_name=None):
        out = df_sub.copy()
        out["Calculated Lost kWh (IEC)"] = 0.0
        out["Calculated Lost kWh (Standart)"] = 0.0
        out["Calculated Lost kWh (Selected)"] = 0.0
        out["Veri Durumu"] = "SCADA"
        return out

    monkeypatch.setattr(ing, "calculate_event_losses", fake_calc)
    scada = pd.DataFrame({
        "PCTimeStamp": [pd.Timestamp("2026-12-01 10:30:00")],
        "Turbine": ["WTG01"],
        "WindSpeed_ms": [5.0],
    })

    # Normal mod: eski pozitif satır hedef dışında; NaN satır 0.0 ile doldurulur.
    n1 = ing.recalculate_missing_event_losses("Test", df_scada=scada, force_all=False)
    assert n1 == 1
    df1 = pd.read_parquet(ev)
    by_t = df1.set_index("Turbine")
    assert by_t.loc["WTG01", "Calculated Lost kWh (IEC)"] == 500.0
    assert by_t.loc["WTG02", "Calculated Lost kWh (IEC)"] == 0.0
    assert by_t.loc["WTG02", "Calculated Lost kWh (Selected)"] == 0.0

    # force_all: yeni hesap 0.0 (notna) eski hatalı pozitifi de ezmeli.
    n2 = ing.recalculate_missing_event_losses("Test", df_scada=scada, force_all=True)
    assert n2 == 2
    df2 = pd.read_parquet(ev).set_index("Turbine")
    assert df2.loc["WTG01", "Calculated Lost kWh (IEC)"] == 0.0
    assert df2.loc["WTG01", "Calculated Lost kWh (Standart)"] == 0.0
    assert df2.loc["WTG01", "Calculated Lost kWh (Selected)"] == 0.0
    assert df2.loc["WTG02", "Calculated Lost kWh (IEC)"] == 0.0


# ---------------------------------------------------------------------------
# 5) major_downtime_service — sentetik satırda Selected = IEC
# ---------------------------------------------------------------------------
def test_major_synthetic_selected_uses_iec_and_fallback(tmp_path, monkeypatch):
    import repositories.major_downtime_repo as repo
    import services.major_downtime_service as svc

    test_db = tmp_path / "major_selected.db"
    monkeypatch.setattr(repo, "MAJOR_DB_PATH", test_db)
    monkeypatch.setattr(repo, "_SCHEMA_READY", False)
    repo.upsert_major_downtime(
        {
            "plant_id": "Test Plant",
            "turbine": "WTG01",
            "component": "Gearbox (Dişli Kutusu)",
            "category": "Majör Komponent Hasarı",
            "damage_reason": "test",
            "start_ts": "2026-10-10 10:00:00",
            "end_ts": "2026-10-10 12:00:00",
            "is_ongoing": 0,
            "event_type": "Tam Duruş",
            "computed_lost_kwh": 0.0,
            "loss_source": "",
        },
        db_path=test_db,
    )

    monkeypatch.setattr(
        svc, "compute_major_downtime_loss",
        lambda *a, **k: {"lost_kwh": 100.0, "lost_kwh_iec": 125.0, "source": "TEST"},
    )
    out = svc.apply_major_downtime_overrides(pd.DataFrame(), "Test Plant")
    row = out[out["Event"].astype(str).str.startswith("MAJÖR-")].iloc[0]
    assert float(row["Calculated Lost kWh (IEC)"]) == 125.0
    assert float(row["Calculated Lost kWh (Standart)"]) == 100.0
    assert float(row["Calculated Lost kWh (Selected)"]) == 125.0

    # lost_kwh_iec yoksa Selected = lost_kwh (Standart) olmalı.
    monkeypatch.setattr(
        svc, "_compute_effective_record_values",
        lambda row, now_dt=None: {
            "start_ts": pd.Timestamp("2026-10-10 10:00:00"),
            "end_ts": pd.Timestamp("2026-10-10 12:00:00"),
            "duration_min": 120.0,
            "lost_kwh": 75.0,
            "loss_source": "TEST",
            "event_type": "Tam Duruş",
            "is_derate": False,
            "power_limit_kw": None,
        },
    )
    out2 = svc.apply_major_downtime_overrides(pd.DataFrame(), "Test Plant")
    row2 = out2[out2["Event"].astype(str).str.startswith("MAJÖR-")].iloc[0]
    assert float(row2["Calculated Lost kWh (Selected)"]) == 75.0


# ---------------------------------------------------------------------------
# 6) kpi_engine — period_hours_single <= 0 -> NaN; güvenli Is_Derate bool
# ---------------------------------------------------------------------------
def test_hybrid_availability_unknown_period_is_nan():
    from services.kpi_engine import compute_hybrid_turbine_availability as hybrid

    df = pd.DataFrame({
        "Turbine": ["WTG01", "WTG01"],
        "Date": pd.to_datetime(["2026-11-01", "2026-11-02"]),
        "Run_Hours": [10.0, 10.0],
        "Down_Hours": [0.0, 0.0],
        "External_Grid_Hours": [0.0, 0.0],
        "Has_Run_Counter": [True, True],
    })
    for period in (0.0, -5.0):
        out, _ = hybrid(df, pd.DataFrame(), period, plant_name="TEST")
        assert out["Availability_Pct"].isna().all(), f"period={period} için NaN bekleniyordu"
        assert float(out["Effective_Avail_Hours"].sum()) == 0.0


@pytest.mark.parametrize(
    "val,expected",
    [
        (True, True), (False, False), ("True", True), ("true", True), ("1", True),
        ("False", False), ("false", False), ("0", False), (0, False), (1, True),
        (None, False), (np.nan, False), ("", False), ("nan", False),
    ],
)
def test_coerce_safe_bool(val, expected):
    from services.kpi_engine import _coerce_safe_bool
    assert _coerce_safe_bool(val) is expected


def test_major_is_derate_string_values_filtered_correctly(monkeypatch):
    import services.major_downtime_service as mds
    import services.kpi_engine as ke

    def _fake_summary():
        return pd.DataFrame([
            {"ID": 1, "Türbin": "WTG-A", "Tip": "🛑 Tam Duruş",
             "Dönem İçi Duruş (Saat)": 5.0, "Dönem İçi Kayıp (MWh)": 10.0,
             "Is_Derate": "False"},
            {"ID": 2, "Türbin": "WTG-B", "Tip": "🛑 Tam Duruş",
             "Dönem İçi Duruş (Saat)": 2.5, "Dönem İçi Kayıp (MWh)": 5.0,
             "Is_Derate": "0"},
            {"ID": 3, "Türbin": "WTG-C", "Tip": "⚡ Güç Kısıtı",
             "Dönem İçi Duruş (Saat)": 1.0, "Dönem İçi Kayıp (MWh)": 99.0,
             "Is_Derate": "True"},
        ])

    monkeypatch.setattr(mds, "get_major_downtimes_summary_for_period", lambda *a, **k: _fake_summary())
    dates = [datetime.datetime(2026, 8, 2) + datetime.timedelta(days=i) for i in range(5)]
    rows = []
    for d in dates:
        for turb in ("WTG-A", "WTG-B"):
            rows.append({"Date": d.date(), "Turbine": turb,
                         "Down_Loss_MWh": 10.0, "Down_Hours": 1.0})
    k = ke.compute_plant_kpis("Test Faz3 Majör", pd.DataFrame(rows), strip_boundary_tails=False)
    assert k["major_down_count"] == 2
    assert k["major_down_loss_mwh"] == pytest.approx(15.0)
    assert k["routine_down_loss_mwh"] == pytest.approx(85.0)
