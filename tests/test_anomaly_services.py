"""
Unit tests for Anomaly Detection & Notification Services.
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu
"""

import os
import pytest
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from services.anomaly_detection_service import evaluate_consolidated_anomalies
from services.fault.notification import dispatch_anomaly_notification
from utils.action_tracker import load_actions, _get_actions_db_conn

def test_evaluate_consolidated_anomalies_empty():
    """Boş SCADA verisi verildiğinde güvenli şekilde boş liste döndüğünü test eder."""
    res = evaluate_consolidated_anomalies(
        df_scada=pd.DataFrame(),
        time_col="Timestamp",
        wind_col="WindSpeed",
        power_col="ActivePower",
        active_plant="2 - Bandirma WPP",
        all_turbines=[]
    )
    assert res == []

def test_evaluate_consolidated_anomalies_pitch_and_availability(monkeypatch):
    """Yapay SCADA verisiyle Pitch ve Availability anomali tespit servis mantığını doğrular."""
    # 60 adet 10 dakikalık kayıt üret
    base_time = datetime(2026, 1, 1, 0, 0, 0)
    times = [base_time + timedelta(minutes=10 * i) for i in range(60)]

    # T01: Düşük rüzgarda yüksek kanat açısı (Pitch anomalisi)
    # T02: Düşük çalışma oranı (Availability anomalisi)
    data = []
    for t in times:
        # T01 (Yüksek pitch 5.0 derece, rüzgar 6 m/s, güç 200 kW)
        data.append({
            "Timestamp": t,
            "Turbine": "T01",
            "WindSpeed": 6.0,
            "ActivePower": 200.0,
            "Pitch_Angle": 5.0
        })
        # T02 (Sıfır güç, duruşta)
        data.append({
            "Timestamp": t,
            "Turbine": "T02",
            "WindSpeed": 8.0,
            "ActivePower": 0.0,
            "Pitch_Angle": 0.0
        })

    df = pd.DataFrame(data)

    # Availability SSOT'tan okunur (günlük özet); sentetik SCADA oranından uydurulmaz.
    import services.kpi_engine as ke
    import loaders.event_processor as ep
    monkeypatch.setattr(ep, "get_or_load_daily_summary",
                        lambda *a, **k: pd.DataFrame([{"Date": "2026-01-01",
                                                       "Turbine": "T02"}]))
    monkeypatch.setattr(ke, "compute_turbine_kpis",
                        lambda *a, **k: pd.DataFrame(
                            [{"Turbine": "T02", "Availability_Pct": 80.0,
                              "Downtime_Hours": 4.0, "Down_Loss_MWh": 12.5}]))

    res = evaluate_consolidated_anomalies(
        df_scada=df,
        time_col="Timestamp",
        wind_col="WindSpeed",
        power_col="ActivePower",
        active_plant="2 - Bandirma WPP",
        all_turbines=["T01", "T02"],
        pitch_threshold_deg=2.5,
        avail_threshold_pct=95.0
    )

    assert isinstance(res, list)
    categories = [r["category"] for r in res]
    turbines = [r["turbine"] for r in res]

    assert "Blade Pitch" in categories
    assert "T01" in turbines
    assert "Utility Availability" in categories
    assert "T02" in turbines
    av = [r for r in res if r.get("category") == "Utility Availability"
          and r.get("turbine") == "T02"]
    assert len(av) == 1 and av[0]["impact_mwh"] == pytest.approx(12.5)

def test_dispatch_anomaly_notification_and_action_creation():
    """Platform bağımsız bildirim servisi ve otomatik aksiyon oluşturulmasını test eder."""
    recipients = ["test_eng@borusan.com"]
    cc_list = ["test_mgr@borusan.com"]
    subject = "Unit Test Anomali Bildirimi"
    html_content = "<p>Test anomali içeriği</p>"
    action_meta = {
        "plant": "2 - Bandirma WPP",
        "turbines": ["T01"],
        "anomaly_type": "Power Curve",
        "impact_mwh": 10.5,
        "deviation_desc": "%12 Sapma",
        "notes": "Birim test otomatik aksiyonu"
    }

    success, msg = dispatch_anomaly_notification(
        plant_name="2 - Bandirma WPP",
        turbine_id="T01",
        subject=subject,
        html_body=html_content,
        to_emails=recipients,
        cc_emails=cc_list,
        action_metadata=action_meta,
    )

    assert success is True
    assert "Açık Aksiyon Başlatıldı" in msg or "Açık Aksiyonlar Başlatıldı" in msg

    # Aksiyonun SQLite WAL veritabanına yazıldığını doğrula
    acts = load_actions()
    matching = [a for a in acts if a.get("subject") == subject and "T01" in a.get("turbines", [])]
    assert len(matching) >= 1
