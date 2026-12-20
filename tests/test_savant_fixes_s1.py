# -*- coding: utf-8 -*-
"""FAZ S-1 (Savant tam sistem denetimi) regresyon testleri.

Kapsam (9 madde):
1. daily_summary_builder: seri-no anahtarlı metadata (Saros/Pelit) `resolve_turbine_meta`
   ile çözülür; anma gücü 3000 kW yedeğine düşmez, Curtail_Loss_MWh şişmez.
2. master_data_audit / case_pdf_generator / 1_Turbine_Monthly seri-no sızıntıları.
3. curtailment_major_reconciler: aynı türbinde Stop + Derate çakışmasında Stop baskın,
   saat/enerji çift sayılmaz.
4. anomaly_detection_service.evaluate_thermal_anomalies: get_fleet_matrix_cached(start, end)
   doğru çağrılır, summary_df'ten anomali üretir, hata warning+exc_info ile loglanır.
5. report_builder_service termal bölümü get_fleet_matrix_cached üzerinden gerçek veri üretir.
6. scripts/thermal_camera_collect.py ThermalRepository kullanır.
7. views/yonetici_ozeti/kpi_and_context.py list_substation_outages bağlantısı çalışır.
8. calculators/losses.py bozuk/yarım imputed parquet'i silip ham SCADA'dan atomik yeniden üretir.
9. services/action_service.py::create_action action_tracker.create_action imzasıyla uyumludur.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import inspect
import logging
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

KOK = Path(__file__).resolve().parent.parent


def _load_module(rel_path: str, mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, str(KOK / rel_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1) loaders/daily_summary_builder.py
# ---------------------------------------------------------------------------
def test_daily_summary_serial_keyed_metadata_uses_rated_kw_not_3000_fallback():
    from loaders.daily_summary_builder import (
        build_daily_summary,
        compute_pure_normal_mask,
        _rated_kw_from_meta,
        _rated_map_for_turbines,
    )

    meta = {
        "53197363": {
            "turbine": "53197363",
            "designation": "T01",
            "rated_kw": 5530.0,
        }
    }
    assert _rated_kw_from_meta(meta, "WTG01") == pytest.approx(5530.0)
    assert _rated_map_for_turbines(meta, ["WTG01"], 3000.0)["WTG01"] == pytest.approx(5530.0)

    ts = pd.date_range("2026-03-20 00:00", periods=6, freq="10min")
    df = pd.DataFrame(
        {
            "PCTimeStamp": ts,
            "Turbine": "WTG01",
            "ActivePower_kW": 4000.0,
            # Saros'ta External Power Limit kolonu var ama tümü NaN
            "External Power Limit": np.nan,
            "WindSpeed_ms": 10.0,
        }
    )
    curve = pd.DataFrame(
        {
            "Wind Speed (m/s)": [0.0, 10.0, 25.0],
            "Active Power (kW)": [0.0, 5000.0, 5000.0],
        }
    )
    kwargs = dict(
        mapping={"WTG01": "PCX"},
        curves={"PCX": curve},
        turbine_meta=meta,
    )

    # Saf-normal maskesi: 4000 kW < 5530 kW anma → kısıntı sayılmamalı (eski 3000 kW yedeğinde False olurdu)
    mask = compute_pure_normal_mask(df, "Test Serial Plant", **kwargs)
    assert list(mask) == [True] * len(df)

    out = build_daily_summary("Test Serial Plant", df, df_event=None, **kwargs)
    assert not out.empty
    row = out.iloc[0]
    assert float(row["Prod_MWh"]) == pytest.approx(4.0)
    assert float(row["Theo_MWh"]) == pytest.approx(5.0)
    # 5530 kW anma ile limit 3000'e düşmediği için sahte Curtail_Loss_MWh oluşmaz
    assert float(row["Curtail_Loss_MWh"]) == pytest.approx(0.0)
    assert float(row["Underperf_MWh"]) == pytest.approx(1.0)
    assert float(row["Down_Loss_MWh"]) == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# 2) master_data_audit / case_pdf_generator / 1_Turbine_Monthly
# ---------------------------------------------------------------------------
def test_master_data_audit_canonical_mapping_no_false_warnings_for_serial_keys():
    from services.master_data_audit import denetle

    meta = {
        "53197363": {"designation": "T01", "serial_number": "53197363"},
        "53197364": {"designation": "T02", "serial_number": "53197364"},
    }
    plants = {
        "9 - Saros WPP": {
            "turbines": [
                {"name": "53197363", "model": "GE5.5", "capacity_mw": 5.5, "pc_no": "PC9"},
                {"name": "53197364", "model": "GE5.5", "capacity_mw": 5.5, "pc_no": "PC9"},
            ]
        }
    }
    registry = [{"id": "9 - Saros WPP", "turbine_count": 2, "capacity_mw": 11.0}]
    curves = {"PC9": [(3.0, 10.0), (4.0, 100.0)]}
    mapping = [
        ("9 - Saros WPP", "WTG01", "PC9"),
        ("9 - Saros WPP", "WTG02", "PC9"),
    ]
    dosya = {"9 - Saros WPP": {"scada": True, "event": True, "daily": True}}

    bulgular = denetle(registry, plants, {"9 - Saros WPP": meta}, curves, mapping, dosya, "9 - Saros WPP")
    ilgili = [b for b in bulgular if b["alan"] in ("Eslesme Tablosu", "Metadata Kapsami")]
    assert ilgili == [], f"Seri-no anahtarlı Saros için sahte uyarı: {ilgili}"

    # Gerçekten eksik mapping satırı hâlâ yakalanmalı
    eksik = denetle(
        registry, plants, {"9 - Saros WPP": meta}, curves,
        [("9 - Saros WPP", "WTG01", "PC9")], dosya, "9 - Saros WPP",
    )
    assert any(b["alan"] == "Eslesme Tablosu" and "53197364" in b["mesaj"] for b in eksik)


def test_case_pdf_generator_turbine_specs_resolves_serial_metadata(monkeypatch):
    import loaders.metadata_loader as ml
    from utils import case_pdf_generator as cpg

    meta = {
        "9 - Saros WPP": {
            "53197363": {
                "turbine": "53197363",
                "designation": "T01",
                "model": "GE5.5",
                "manufacturer": "GE",
                "capacity_kw": 5500.0,
                "power_curve": "PC9",
            }
        }
    }
    monkeypatch.setattr(ml, "load_turbine_metadata", lambda: meta)
    specs = cpg._get_turbine_specs("9 - Saros WPP", "WTG01")
    assert specs["model"] == "GE5.5"
    assert specs["capacity_mw"] == pytest.approx(5.5)
    assert specs["pc_no"] == "PC9"
    assert "Siemens" not in str(specs["model"])

    # Eşleşmeyen santral/türbin: sahte Siemens 2.3 MW / PC16 yerine Bilinmiyor / —
    bos = cpg._get_turbine_specs("Bilinmeyen Santral ZZ", "WTG99")
    assert bos["model"] == "Bilinmiyor"
    assert bos["capacity_mw"] == "—"
    assert bos["pc_no"] == "—"


def test_turbine_monthly_resolves_serial_keyed_metadata():
    mod = _load_module("views_dashboard/1_Turbine_Monthly.py", "monthly_s1_mod")
    meta_all = {
        "9 - Saros WPP": {
            "53197363": {
                "turbine": "53197363",
                "designation": "T01",
                "model": "GE5.5",
                "capacity_kw": 5500.0,
            }
        }
    }
    plant_turbines = [
        {"name": "53197363", "model": "GE 5.5-158", "capacity_mw": 5.5},
        {"name": "53197364", "model": "GE 5.5-158", "capacity_mw": 5.5},
    ]
    tmeta, cap_mw, model_raw, farm_mw = mod._resolve_monthly_turbine_meta(
        "9 - Saros WPP", "WTG01", meta_all=meta_all, plant_turbines=plant_turbines
    )
    assert tmeta.get("designation") == "T01"
    assert cap_mw == pytest.approx(5.5)
    assert model_raw == "GE5.5"
    assert farm_mw == pytest.approx(11.0)


# ---------------------------------------------------------------------------
# 3) curtailment_major_reconciler Stop + Derate çakışması
# ---------------------------------------------------------------------------
def test_merge_intervals_stop_dominates_overlapping_derate_no_double_count():
    from services.curtailment_major_reconciler import _merge_intervals_ns

    h = 3600 * 10**9

    # 1 saat stop (0..1h) + 2 saat derate (0.5..2.5h): çakışan 0.5 saat derate'ten düşülür
    merged = _merge_intervals_ns([(0, 1 * h, None), (h // 2, int(2.5 * h), 2000.0)])
    stops = [(s, e) for s, e, lim in merged if lim is None]
    derates = [(s, e, lim) for s, e, lim in merged if lim is not None]
    assert stops == [(0, 1 * h)]
    assert len(derates) == 1
    assert derates[0][0] == 1 * h and derates[0][1] == int(2.5 * h)
    assert derates[0][2] == 2000.0
    total_h = sum(e - s for s, e, _ in merged) / h
    assert total_h == pytest.approx(2.5)  # 1h stop + 1.5h kalan derate; 0.5h çift sayım yok

    # 1 saat stop + 1.5 saat derate (stop içinde kalan kısım tamamen çıkar) → toplam 1.5 saat
    merged2 = _merge_intervals_ns([(0, 1 * h, None), (0, int(1.5 * h), 1500.0)])
    total_h2 = sum(e - s for s, e, _ in merged2) / h
    assert total_h2 == pytest.approx(1.5)

    # Ayrık stop/derate parçaları ve aynı-tür birleşme korunur
    merged3 = _merge_intervals_ns(
        [(0, h // 2, None), (h, 3 * h, 2000.0), (h + h // 2, 4 * h, 1800.0)]
    )
    stops3 = [(s, e) for s, e, lim in merged3 if lim is None]
    derates3 = [(s, e, lim) for s, e, lim in merged3 if lim is not None]
    assert stops3 == [(0, h // 2)]
    assert derates3 == [(h, 4 * h, 1800.0)]


# ---------------------------------------------------------------------------
# 4) anomaly_detection_service.evaluate_thermal_anomalies
# ---------------------------------------------------------------------------
def test_evaluate_thermal_anomalies_uses_fleet_matrix_and_emits_real_data(monkeypatch):
    import services.thermal_service as ts
    import services.anomaly_detection_service as ads

    seen = {}
    summary_df = pd.DataFrame(
        [
            {
                "Termal Anahtar": "SAROS_ANA",
                "Santral": "9 - Saros WPP",
                "Trafo": "Ana Trafo",
                "Maks Sıcaklık (°C)": 96.0,
                "Bushing P95 Farkı (°C)": 7.0,
                "Durum": "🟠 Bushing İzle",
            },
            {
                "Termal Anahtar": "SAROS_NORMAL",
                "Santral": "9 - Saros WPP",
                "Trafo": "Normal Trafo",
                "Maks Sıcaklık (°C)": 65.0,
                "Bushing P95 Farkı (°C)": 1.0,
                "Durum": "🟢 Normal",
            },
        ]
    )

    def _fake(start_date, end_date):
        seen["args"] = (start_date, end_date)
        return summary_df, pd.DataFrame({"Bushing-A": [96.0]})

    monkeypatch.setattr(ts, "get_fleet_matrix_cached", _fake)
    out = ads.evaluate_thermal_anomalies("9 - Saros WPP", start_date="2026-12-01", end_date="2026-12-07")

    assert seen["args"] == ("2026-12-01", "2026-12-07")
    assert len(out) == 1
    assert out[0]["turbine"] == "Ana Trafo"
    assert out[0]["category"] == "Trafo Termal Anomali"
    assert out[0]["severity"] == "🟠 Yüksek"
    assert "Termal" in out[0]["deviation_desc"]


def test_evaluate_thermal_anomalies_logs_error_with_exc_info(monkeypatch, caplog):
    import services.thermal_service as ts
    import services.anomaly_detection_service as ads

    def _boom(start_date, end_date):
        raise RuntimeError("termal db erisilemedi")

    monkeypatch.setattr(ts, "get_fleet_matrix_cached", _boom)
    with caplog.at_level(logging.WARNING, logger="services.anomaly_detection_service"):
        out = ads.evaluate_thermal_anomalies("9 - Saros WPP")
    assert out == []
    recs = [r for r in caplog.records if "Termal anomali değerlendirmesi başarısız" in r.getMessage()]
    assert recs and recs[0].exc_info is not None


# ---------------------------------------------------------------------------
# 5) report_builder_service termal bölümü
# ---------------------------------------------------------------------------
def test_report_builder_thermal_section_uses_get_fleet_matrix_cached(monkeypatch):
    import services.thermal_service as ts
    import services.report_builder_service as rbs

    seen = {}
    piv = pd.DataFrame(
        [[95.24, 88.11]],
        index=pd.Index(["Saros Ana"], name="thermal_key"),
        columns=["Bushing-A", "Bushing-B"],
    )

    def _fake(start_date, end_date):
        seen["args"] = (start_date, end_date)
        return pd.DataFrame(), piv

    monkeypatch.setattr(ts, "get_fleet_matrix_cached", _fake)
    ctx = rbs._BundleCtx(
        plants=["9 - Saros WPP"],
        start_date=dt.date(2026, 12, 1),
        end_date=dt.date(2026, 12, 7),
        sel_set={"ops_transformer_health"},
        period_days=7,
        use_density=True,
        kpi_by_plant={},
        ds_by_plant={},
        df_ds_all=pd.DataFrame(),
        df_ev_all=pd.DataFrame(),
        need_ev=False,
        warnings_list=[],
        sections=[],
        prog=lambda *a, **k: None,
    )
    rbs._sec_ops(ctx)

    assert seen["args"] == ("2026-12-01", "2026-12-07")
    secs = [s for s in ctx.sections if s.get("id") == "ops_transformer_health"]
    assert len(secs) == 1
    tbl = secs[0]["table_df"]
    assert "Trafo" in tbl.columns
    assert "Bushing-A" in tbl.columns
    assert float(tbl.iloc[0]["Bushing-A"]) == pytest.approx(95.2)
    src = (KOK / "services" / "report_builder_service.py").read_text(encoding="utf-8")
    assert "get_fleet_heatmap_cached" not in src
    assert "_, hm = get_fleet_matrix_cached(start_date.isoformat(), end_date.isoformat())" in src


# ---------------------------------------------------------------------------
# 6) scripts/thermal_camera_collect.py
# ---------------------------------------------------------------------------
def test_thermal_camera_collect_write_uses_thermal_repository(monkeypatch):
    import repositories.thermal_repo as tr

    script = _load_module("scripts/thermal_camera_collect.py", "thermal_camera_collect_s1")
    appended = []

    class _FakeRepo:
        def append(self, df, plant_id):
            appended.append((plant_id, len(df)))
            return True

    class _Cfg:
        plant_id = "9 - Saros WPP"

    monkeypatch.setattr(tr, "ThermalRepository", _FakeRepo)
    monkeypatch.setattr(script, "load_camera_configs", lambda cfg=None: [_Cfg()])
    monkeypatch.setattr(
        script,
        "collect_all",
        lambda cfgs: pd.DataFrame(
            {
                "plant_id": ["9 - Saros WPP", "9 - Saros WPP"],
                "camera_id": ["C1", "C1"],
                "target": ["Bushing-A", "Bushing-B"],
                "spot_temp_c": [40.0, 41.0],
                "max_temp_c": [42.0, 43.0],
                "min_temp_c": [38.0, 39.0],
                "device_status": ["ok", "ok"],
                "quality": ["OK", "OK"],
            }
        ),
    )
    monkeypatch.setattr(script, "quality_summary", lambda df: "OK")
    monkeypatch.setattr(sys, "argv", ["thermal_camera_collect.py", "--write"])

    assert script.main() == 0
    assert appended == [("9 - Saros WPP", 2)]
    src = (KOK / "scripts" / "thermal_camera_collect.py").read_text(encoding="utf-8")
    assert "get_thermal_repository" not in src
    assert "from repositories.thermal_repo import ThermalRepository" in src


# ---------------------------------------------------------------------------
# 7) views/yonetici_ozeti/kpi_and_context.py
# ---------------------------------------------------------------------------
class _FakeStCoverage:
    def __init__(self):
        self.session_state = {"selected_plant": "9 - Saros WPP"}
        self.markdowns = []

    def markdown(self, msg, *a, **k):
        self.markdowns.append(str(msg))


def test_kpi_and_context_substation_outage_note_uses_list_substation_outages(monkeypatch, caplog):
    import repositories.substation_outage_repo as so_repo
    import views.yonetici_ozeti.kpi_and_context as kc

    called = {}

    def _fake_list(plant_id=None, **kw):
        called["plant_id"] = plant_id
        return pd.DataFrame(
            [
                {
                    "plant_id": "9 - Saros WPP",
                    "start_time": "2026-12-03 10:00:00",
                    "end_time": "2026-12-03 12:00:00",
                }
            ]
        )

    monkeypatch.setattr(so_repo, "list_substation_outages", _fake_list)
    fake_st = _FakeStCoverage()
    monkeypatch.setattr(kc, "st", fake_st)

    res = kc.check_scada_coverage(
        pd.DataFrame(),
        "PCTimeStamp",
        dt.date(2026, 12, 1),
        dt.date(2026, 12, 7),
        pd.DataFrame(),
        None,
    )
    assert res is False
    assert called.get("plant_id") == "9 - Saros WPP"
    assert any("İlişkili Şalt Arıza" in m for m in fake_st.markdowns)

    # Hata sessiz yutulmamalı, warning loglanmalı
    def _boom(plant_id=None, **kw):
        raise RuntimeError("salt db kilitli")

    monkeypatch.setattr(so_repo, "list_substation_outages", _boom)
    fake_st2 = _FakeStCoverage()
    monkeypatch.setattr(kc, "st", fake_st2)
    with caplog.at_level(logging.WARNING, logger="views.yonetici_ozeti.kpi_and_context"):
        kc.check_scada_coverage(
            pd.DataFrame(), "PCTimeStamp", dt.date(2026, 12, 1), dt.date(2026, 12, 7),
            pd.DataFrame(), None,
        )
    assert any("Şalt kesintisi notu hazırlanamadı" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------
# 8) calculators/losses.py bozuk imputed parquet kurtarma & atomik yazım
# ---------------------------------------------------------------------------
def test_get_imputed_scada_recovers_from_corrupt_cache_with_atomic_write(tmp_path, monkeypatch, caplog):
    import config.data_paths as dp
    import calculators.imputation as imp
    import calculators.losses as losses
    import infrastructure.parquet_store as ps

    scada_file = tmp_path / "scada.parquet"
    pd.DataFrame(
        {
            "PCTimeStamp": pd.date_range("2026-12-01 00:00", periods=3, freq="10min"),
            "Turbine": ["WTG01"] * 3,
            "WindSpeed_ms": [6.0, 7.0, 8.0],
            "AmbientTemp_C": [10.0, 10.0, 10.0],
        }
    ).to_parquet(scada_file, index=False)

    imputed_file = tmp_path / "imputed_with_density.parquet"
    # Yarım/bozuk parquet: mtime SCADA'dan yeni (eski kod doğrudan okumaya çalışıp çökerdi)
    imputed_file.write_bytes(b"PAR1-yarim-bozuk-dosya")
    os.utime(imputed_file, (scada_file.stat().st_mtime + 10, scada_file.stat().st_mtime + 10))

    monkeypatch.setattr(dp, "oku_scada", lambda plant_name: str(scada_file))
    monkeypatch.setattr(dp, "oku_imputed", lambda plant_name, density_str=None: str(imputed_file))
    monkeypatch.setattr(dp, "imputed_path", lambda plant_name, density_str=None: str(imputed_file))

    def _fake_impute(df_scada, plant_name, use_density=True):
        return pd.DataFrame(
            {
                "PCTimeStamp": df_scada["PCTimeStamp"].tolist(),
                "Turbine": df_scada["Turbine"].tolist(),
                "WindSpeed_ms": df_scada["WindSpeed_ms"].tolist(),
                "Imputed_Possible_kW": [1200.0, 1400.0, 1600.0],
            }
        )

    monkeypatch.setattr(imp, "get_imputed_scada_with_possible_power", _fake_impute)

    save_calls = []
    orig_save = ps.save_parquet_atomic

    def _rec_save(df, target_path, **kw):
        save_calls.append(str(target_path))
        return orig_save(df, target_path, **kw)

    monkeypatch.setattr(ps, "save_parquet_atomic", _rec_save)

    def _loader(path, start_date=None, end_date=None, columns=None):
        return pd.read_parquet(path)

    with caplog.at_level(logging.WARNING, logger="calculators.losses"):
        out = losses.get_imputed_scada_for_plant(
            "Test Plant", use_density=True, parquet_loader_fn=_loader
        )

    assert not out.empty
    assert "Imputed_Possible_kW" in out.columns
    assert any("Bozuk/yarım imputed parquet okunamadı" in r.getMessage() for r in caplog.records)
    # Bozuk dosya silinip ham SCADA'dan atomik yazımla yeniden üretildi
    assert save_calls == [str(imputed_file)]
    assert imputed_file.exists() and imputed_file.stat().st_size > 0
    rebuilt = pd.read_parquet(imputed_file)
    assert len(rebuilt) == 3
    assert list(tmp_path.glob("*.tmp.parquet")) == []


# ---------------------------------------------------------------------------
# 9) services/action_service.py create_action imza uyumu
# ---------------------------------------------------------------------------
def test_action_service_create_action_signature_matches_action_tracker(monkeypatch):
    import services.action_service as svc_mod

    sig = inspect.signature(svc_mod.ActionService.create_action)
    params = sig.parameters
    assert "recipients" in params
    assert "target_company" not in params
    assert "target_person" not in params

    captured = {}

    def _fake_tracker(**kwargs):
        captured.update(kwargs)
        return {"id": "ACT-S1-TEST", **kwargs}

    monkeypatch.setattr(svc_mod, "tracker_create_action", _fake_tracker)
    svc = svc_mod.ActionService.__new__(svc_mod.ActionService)
    svc.repo = None
    res = svc.create_action(
        plant="2 - Bandirma WPP",
        turbines=["WTG01"],
        anomaly_type="Power Curve",
        subject="Test",
        recipients=["saha@borusan.com"],
        cc_list=["cc@borusan.com"],
        impact_mwh=5.0,
        notes="not",
    )
    assert res["id"] == "ACT-S1-TEST"
    assert captured["recipients"] == ["saha@borusan.com"]
    assert captured["plant"] == "2 - Bandirma WPP"
    assert captured["turbines"] == ["WTG01"]
    assert "target_company" not in captured and "target_person" not in captured
