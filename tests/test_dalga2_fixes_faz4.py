"""FAZ 4 — Dalga 2 operasyonel/yardımcı servis düzeltme kilitleri.

Her test izoledir: tmp_path / bellek-içi DataFrame / monkeypatch kullanır,
canlı `data/` dosyalarına yazmaz.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd
import pytest


# ---------------------------------------------------------------------------
# 1) anomaly_detection_service — yaw tetiklemesinde yüzde ve derece ayrı eşik
# ---------------------------------------------------------------------------
def _yaw_scada_df():
    base = datetime(2026, 1, 1, 0, 0, 0)
    rows = []
    for i in range(60):
        ts = base + timedelta(minutes=10 * i)
        rows.append({"Timestamp": ts, "Turbine": "T01", "WindSpeed": 6.0,
                     "ActivePower": 200.0, "WindDirection": 180.0})
    return pd.DataFrame(rows)


def _patch_yaw_env(monkeypatch, yaw_rows):
    import data_processor
    import loaders.event_processor as ep
    import services.kpi_engine as ke
    import utils.anomaly_manager as am
    import utils.action_tracker as at
    import utils.state_manager as sm
    import services.anomaly_detection_service as ads

    monkeypatch.setattr(data_processor, "calculate_power_curve_anomalies_cached",
                        lambda *a, **k: pd.DataFrame())
    monkeypatch.setattr(data_processor, "calculate_fleet_spatial_yaw_misalignment",
                        lambda *a, **k: (pd.DataFrame(yaw_rows), {}))
    monkeypatch.setattr(ep, "get_or_load_daily_summary", lambda *a, **k: pd.DataFrame())
    monkeypatch.setattr(ke, "compute_turbine_kpis", lambda *a, **k: pd.DataFrame())
    monkeypatch.setattr(am, "load_manual_anomalies", lambda *a, **k: [])
    monkeypatch.setattr(at, "load_actions", lambda *a, **k: [])
    monkeypatch.setattr(ads, "evaluate_thermal_anomalies", lambda *a, **k: [])
    monkeypatch.setattr(sm, "release_os_memory", lambda: None)


def test_yaw_trigger_uses_separate_pct_threshold(monkeypatch):
    from services.anomaly_detection_service import evaluate_consolidated_anomalies

    yaw_rows = [
        # Derece eşiğinin altında (2° < 5°) ama yüzde eşiğinin üstünde (%4 >= %3)
        {"Turbine": "T01", "Signal_Flag": "ok", "Abs_Yaw_Bias": 2.0,
         "Power_Loss_Pct": 4.0, "Lost_MWh": 5.0, "Status": "Rüzgar Takip Sapması",
         "Rec_PLC_Offset": 1.0},
        # İkisi de eşik altında → tetiklenmemeli
        {"Turbine": "T02", "Signal_Flag": "ok", "Abs_Yaw_Bias": 2.0,
         "Power_Loss_Pct": 2.0, "Lost_MWh": 1.0, "Status": "Rüzgar Takip Sapması",
         "Rec_PLC_Offset": 0.5},
        # Derece eşiğiyle tetiklenen (%0 güç kaybı)
        {"Turbine": "T03", "Signal_Flag": "ok", "Abs_Yaw_Bias": 6.0,
         "Power_Loss_Pct": 0.0, "Lost_MWh": 2.0, "Status": "Rüzgar Takip Sapması",
         "Rec_PLC_Offset": -2.0},
    ]
    _patch_yaw_env(monkeypatch, yaw_rows)

    res = evaluate_consolidated_anomalies(
        df_scada=_yaw_scada_df(), time_col="Timestamp", wind_col="WindSpeed",
        power_col="ActivePower", active_plant="Test Yaw WPP",
        all_turbines=["T01", "T02", "T03"], use_curtailment_filter=False,
        yaw_threshold_deg=5.0,
    )
    yaw_turbs = {r["turbine"] for r in res if r.get("category") == "Yaw Misalignment"}
    assert yaw_turbs == {"T01", "T03"}

    # Özel yüzde eşiği parametresi geriye dönük uyumlu: %10 iken T01 tetiklenmez.
    res2 = evaluate_consolidated_anomalies(
        df_scada=_yaw_scada_df(), time_col="Timestamp", wind_col="WindSpeed",
        power_col="ActivePower", active_plant="Test Yaw WPP 2",
        all_turbines=["T01", "T02", "T03"], use_curtailment_filter=False,
        yaw_threshold_deg=5.0, yaw_power_loss_threshold_pct=10.0,
    )
    yaw_turbs2 = {r["turbine"] for r in res2 if r.get("category") == "Yaw Misalignment"}
    assert yaw_turbs2 == {"T03"}


# ---------------------------------------------------------------------------
# 2) fault.diagnosis — Türkçe karakterli kategoriler doğru dala düşer
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "cat,kwargs,expected",
    [
        ("Güç Eğrisi", {"deviation_pct": 25.0}, "Kritik"),
        ("güç", {"deviation_pct": 6.0}, "Orta"),
        ("GUC", {"impact_mwh": 55.0}, "Kritik"),
        ("Duruş", {"deviation_pct": 80.0}, "Kritik"),
        ("durus", {"deviation_pct": 97.0, "downtime_hours": 9.0}, "Orta"),
        ("Emre Amadelik", {"deviation_pct": 90.0}, "Yuksek"),
        ("Sapma", {"deviation_pct": 8.0}, "Yuksek"),
        ("Kanat Açısı", {"deviation_pct": 1.0}, "Dusuk"),
        ("Pitch", {"deviation_pct": 4.5}, "Kritik"),
    ],
)
def test_diagnosis_turkish_category_normalization(cat, kwargs, expected):
    from services.fault.diagnosis import classify_anomaly_severity
    sev, color = classify_anomaly_severity(cat, **kwargs)
    assert sev == expected
    assert color.startswith("#")


def test_diagnosis_durus_variants_same_inputs_same_severity():
    """'Duruş' ve 'durus' aynı giriş değerleriyle aynı şiddet etiketi ve rengini döndürmeli."""
    from services.fault.diagnosis import classify_anomaly_severity

    same_inputs = [
        {"deviation_pct": 80.0},
        {"deviation_pct": 90.0},
        {"deviation_pct": 93.0},
        {"deviation_pct": 97.0, "downtime_hours": 9.0},
        {"deviation_pct": 96.0},
        {"deviation_pct": 99.0, "impact_mwh": 45.0},
    ]
    for kwargs in same_inputs:
        sev_tr, color_tr = classify_anomaly_severity("Duruş", **kwargs)
        sev_ascii, color_ascii = classify_anomaly_severity("durus", **kwargs)
        assert sev_tr == sev_ascii, f"Duruş/durus şiddet farkı: {kwargs} → {sev_tr} vs {sev_ascii}"
        assert color_tr == color_ascii, f"Duruş/durus renk farkı: {kwargs} → {color_tr} vs {color_ascii}"


# ---------------------------------------------------------------------------
# 3) operation_log_service — kapalı statüler birebir string'e bağlı değil
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "status,expected_done",
    [
        ("🟢 Pasif (Tamamlandı)", True),
        ("Pasif", True),
        ("Tamamlandı", True),
        ("Kapandı", True),
        ("Kapatıldı", True),
        ("Çözüldü", True),
        ("🔴 Aktif", False),
        ("🟡 İşlem Bekleniyor", False),
        ("", False),
    ],
)
def test_sync_linked_records_closed_status_markers(monkeypatch, status, expected_done):
    import repositories.major_downtime_repo as mrepo
    import services.major_downtime_service as msvc
    import services.operation_log_service as ols

    rec = {
        "id": 7, "plant_id": "Test WPP", "turbine": "T01",
        "start_ts": "2026-10-10 10:00:00", "end_ts": None, "is_ongoing": 1,
        "event_type": "Tam Duruş", "power_limit_kw": None,
        "manual_lost_kwh": None, "computed_lost_kwh": 0.0,
        "loss_source": "SCADA", "notes": "", "status": "Aktif",
    }
    captured = {}
    monkeypatch.setattr(mrepo, "get_major_downtime", lambda _id: dict(rec))
    monkeypatch.setattr(mrepo, "upsert_major_downtime", lambda m, **k: captured.update(m))
    monkeypatch.setattr(msvc, "compute_major_downtime_loss",
                        lambda *a, **k: {"lost_kwh": 12.0, "source": "TEST"})

    target_op = {
        "major_downtime_id": 7,
        "bitis_tarihi": "2026-10-10 12:00:00",
    }
    invalidate = ols.sync_linked_records_on_update(target_op, status, "Çözüm notu")
    assert invalidate is True
    if expected_done:
        assert captured["status"] == "Tamamlandı"
        assert captured["is_ongoing"] is False
        assert captured["end_ts"] == "2026-10-10 12:00:00"
        assert captured["computed_lost_kwh"] == 12.0
    else:
        assert captured["status"] == "Aktif"
        assert captured["is_ongoing"] is True
        assert captured["end_ts"] is None


# ---------------------------------------------------------------------------
# 4) report_service — Excel sayfa adında tüm openpyxl yasak karakterleri temiz
# ---------------------------------------------------------------------------
def test_report_service_excel_sheet_names_sanitized():
    import openpyxl
    from services.report_service import ReportService

    data = {"A:B/C[D]*E?F\\G": pd.DataFrame({"x": [1, 2]})}
    raw = ReportService.export_to_excel(data)
    wb = openpyxl.load_workbook(__import__("io").BytesIO(raw))
    names = wb.sheetnames
    assert len(names) == 1
    assert names[0] == "A_B_C_D__E_F_G"
    assert not any(ch in names[0] for ch in "[]*?/\\:")


# ---------------------------------------------------------------------------
# 5) config_guard.restore_config — yedek hedef dosyaya ait olmalı
# ---------------------------------------------------------------------------
def test_restore_config_rejects_backup_of_other_file(tmp_path, monkeypatch):
    import services.config_guard as cg

    data_dir = tmp_path / "ortak"
    hist_dir = tmp_path / "_config_history"
    hist_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)
    monkeypatch.setattr(cg, "DATA_DIR", str(data_dir))
    monkeypatch.setattr(cg, "HISTORY_DIR", str(hist_dir))
    monkeypatch.setattr(cg, "STATE_FILE", str(data_dir / "config_guard_state.json"))
    monkeypatch.setattr(cg, "CHANGE_LOG", str(data_dir / "config_change_log.jsonl"))

    (data_dir / "plants.json").write_text('{"canli": 1}', encoding="utf-8")
    plants_bk = hist_dir / "plants_20260101_000000.json"
    plants_bk.write_text('{"eski": 2}', encoding="utf-8")
    other_bk = hist_dir / "teams_config_20260101_000000.json"
    other_bk.write_text('{"team": 3}', encoding="utf-8")

    ok, msg = cg.restore_config("plants.json", other_bk.name)
    assert ok is False
    assert msg == "Yedek seçili dosyaya ait değil."
    assert (data_dir / "plants.json").read_text(encoding="utf-8") == '{"canli": 1}'

    ok2, msg2 = cg.restore_config("plants.json", plants_bk.name)
    assert ok2 is True
    assert (data_dir / "plants.json").read_text(encoding="utf-8") == '{"eski": 2}'


# ---------------------------------------------------------------------------
# 6) data_health_service._inspect_epias_light — merkezi data_paths çözümleyici
# ---------------------------------------------------------------------------
def test_inspect_epias_light_uses_central_resolver(tmp_path, monkeypatch):
    import config.data_paths as dp
    from services.data_health_service import _inspect_epias_light

    monkeypatch.chdir(tmp_path)  # göreli Path("data") burada olmayacak
    monkeypatch.setattr(dp, "SANTRALLER_DIR", tmp_path / "merkez")
    sdir = tmp_path / "merkez" / "Test WPP"
    sdir.mkdir(parents=True)
    pd.DataFrame({
        "Timestamp": pd.to_datetime(["2026-12-01 00:00", "2026-12-02 00:00", "2026-12-03 00:00"]),
        "Generation_MWh": [1.0, 2.0, 3.0],
    }).to_parquet(sdir / "epias_generation.parquet", index=False)

    res = _inspect_epias_light("Test WPP")
    assert res["exists"] is True
    assert res["rows"] == 3
    assert str(res["min_date"]) == "2026-12-01"
    assert str(res["max_date"]) == "2026-12-03"

    res_missing = _inspect_epias_light("Olmayan WPP")
    assert res_missing["exists"] is False
