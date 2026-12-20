"""
Unit Tests for Fault Services Architecture (Separation of Concerns)
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu
"""

import os
import pytest
import pandas as pd
import numpy as np

from services.fault.diagnosis import classify_anomaly_severity, compute_fault_diagnosis_summary
from services.fault.mail_builder import (
    build_power_curve_email_html,
    build_yaw_email_html,
    build_pitch_email_html,
    build_availability_email_html,
    build_manual_fault_email_html
)
from services.fault.attachment_builder import (
    generate_power_curve_chart_images,
    generate_availability_chart_images
)
from services.fault.action_creator import create_fault_action_item
from services.fault.detection import detect_consolidated_anomalies
from services.fault.notification import send_fault_notification


def test_fault_diagnosis_severity_classification():
    """Anomali kategorisi ve parametrelerine gore siddet siniflandirmasini test eder."""
    # Power Curve
    sev, col = classify_anomaly_severity("Power Curve", deviation_pct=25.0, impact_mwh=60.0)
    assert sev == "Kritik"
    assert col == "#dc2626"

    sev_m, _ = classify_anomaly_severity("Power Curve", deviation_pct=12.0, impact_mwh=10.0)
    assert sev_m == "Yuksek"

    # Yaw
    sev_y, _ = classify_anomaly_severity("Yaw Misalignment", deviation_pct=11.5)
    assert sev_y == "Kritik"

    sev_y2, _ = classify_anomaly_severity("Yaw Misalignment", deviation_pct=5.0)
    assert sev_y2 == "Orta"

    # Pitch
    sev_p, _ = classify_anomaly_severity("Blade Pitch", deviation_pct=4.2)
    assert sev_p == "Kritik"

    sev_p2, _ = classify_anomaly_severity("Blade Pitch", deviation_pct=1.0)
    assert sev_p2 == "Dusuk"

    # Availability
    sev_a, _ = classify_anomaly_severity("Utility Availability", deviation_pct=80.0, downtime_hours=80.0)
    assert sev_a == "Kritik"


def test_fault_diagnosis_summary():
    """Anomali listesi teshis ozet metriklerini test eder."""
    sample_anomalies = [
        {"severity": "Kritik", "impact_mwh": 50.0},
        {"severity": "Yuksek", "impact_mwh": 25.0},
        {"severity": "Orta", "impact_mwh": 10.0}
    ]
    summary = compute_fault_diagnosis_summary(sample_anomalies)
    assert summary["total_anomalies"] == 3
    assert summary["total_loss_mwh"] == 85.0
    assert summary["severity_counts"]["Kritik"] == 1
    assert summary["critical_ratio_pct"] == 33.3


def test_mail_builder_all_templates():
    """Tum 5 anomali e-posta sablonunun HTML uretimini test eder."""
    # 1. Power Curve
    df_empty = pd.DataFrame()
    pc_html = build_power_curve_email_html(
        df_anomalies=df_empty,
        df_sub_threshold=df_empty,
        recipient_emails=["test@borusan.com"],
        cc_emails=[],
        plant_name="2 - Bandirma WPP",
        date_str="01.01.2026 – 10.01.2026",
        threshold_pct=10.0
    )
    assert "POWER CURVE ANOMALI BILDIRIMI" in pc_html
    assert "2 - Bandirma WPP" in pc_html

    # 2. Yaw
    yaw_html = build_yaw_email_html(
        anom_yaw_list=[{"Turbine": "T01", "Model": "V126", "Abs_Bias_Deg": 6.5, "Loss_Pct": 2.1, "Rec_Offset_Deg": -6.5, "Diagnosis": "🔴 Kritik Sapma", "Action": "PLC Kalibrasyonu"}],
        plant_name="2 - Bandirma WPP",
        notes="Lutfen sahada kontrol edilsin."
    )
    assert "Yaw Offset Hatası Bildirim Raporu" in yaw_html
    assert "T01" in yaw_html
    assert "Lutfen sahada kontrol edilsin." in yaw_html

    # 3. Pitch
    pitch_html = build_pitch_email_html(
        anom_pitch_list=[{"Turbine": "T02", "Model": "V126", "Pitch_Type": "Elektromekanik", "Base_Pitch_Deg": 3.2, "Model_Offset_Deg": 1.5, "PC_Loss_Pct": 4.0, "Diagnosis": "🔴 Erken Kapanma", "Action": "0 Noktasi Ayari"}],
        plant_name="2 - Bandirma WPP",
        notes="Pitch acisi kalibre edilmeli."
    )
    assert "Pitch 0 Kalibrasyon" in pitch_html
    assert "T02" in pitch_html

    # 4. Availability
    df_avail = pd.DataFrame([{"Turbine": "T03", "Availability_Pct": 88.5, "Downtime_Hours": 24.0, "Lost_MWh": 30.5, "Top_Reason": "Konverter Hatasi", "Action": "Modul Degisimi"}])
    avail_html = build_availability_email_html(
        df_avail_anomalies=df_avail,
        recipient_emails=["site.mgr@borusan.com"],
        cc_emails=[],
        plant_name="2 - Bandirma WPP",
        date_str="01.01.2026 – 05.01.2026",
        avail_threshold=95.0,
        site_mean_avail=92.0,
        total_downtime_hours=24.0,
        sender_name="Operasyon Ekibi",
        sender_email="scada@borusan.com"
    )
    assert "UTILITY AVAILABILITY ANOMALI BILDIRIMI" in avail_html
    assert "T03" in avail_html

    # 5. Manual
    manual_html = build_manual_fault_email_html(
        plant_name="2 - Bandirma WPP",
        target_company="Vestas",
        event_id="EVT_101",
        event_cat="Warning",
        event_label="Jenerator Asiri Isinma",
        row_count=1,
        tot_unproduced_kwh=5000.0,
        tot_unproduced_mwh=5.0,
        table_rows_html="<tr><td>T01</td><td>2026-01-01</td><td>2026-01-02</td><td>24 sa</td><td>W101</td><td>Isinma</td></tr>",
        sender_name="Muhendis",
        sender_role="Uzman",
        sender_email="eng@borusan.com",
        custom_intro="Acil mudahaale gerekiyor."
    )
    assert "Turbin Warning / Ariza Bildirimi" in manual_html
    assert "Vestas" in manual_html
    assert "EVT_101" in manual_html


def test_attachment_builder_headless(tmp_path):
    """Attachment builder modulu headless matplotlib grafik uretimini test eder."""
    # Test availability chart (geçici çıktı tmp_path içine yazılır, canlı data/ kirletilmez)
    df_sample_avail = pd.DataFrame([
        {"Turbine": "T01", "Availability_Pct": 98.0},
        {"Turbine": "T02", "Availability_Pct": 87.5}
    ])
    out_path, b64_str = generate_availability_chart_images(
        df_avail_res=df_sample_avail,
        avail_threshold=95.0,
        plant_name="Test Plant",
        chart_img_path=str(tmp_path / "test_temp_avail.png")
    )
    assert os.path.exists(out_path)
    assert os.path.dirname(os.path.abspath(out_path)) == os.path.abspath(str(tmp_path))
    assert len(b64_str) > 50


def test_action_creator_persistence(monkeypatch, tmp_path):
    """Action creator servisinin aksiyon karti uretimini izole tmp_path deposunda test eder."""
    import time
    import utils.action_tracker as at

    # Canlı aksiyon deposu/JSON aynası yerine tümüyle geçici dizin kullanılır.
    monkeypatch.setattr(at, "ACTIONS_DB_FILE", str(tmp_path / "actions.db"))
    monkeypatch.setattr(at, "ACTIONS_FILE", str(tmp_path / "action_records.json"))
    monkeypatch.setattr(at, "USERS_FILE", str(tmp_path / "users.json"))
    monkeypatch.setattr(at, "_actions_db_initialized", False)

    uniq = f"Test Anomali {int(time.time() * 1000) % 100000000}"
    new_act = None
    try:
        new_act = create_fault_action_item(
            plant="2 - Bandirma WPP",
            turbines=["T05"],
            anomaly_type=uniq,
            subject="Test Konusu",
            recipients=["test@borusan.com"],
            cc_list=["cc@borusan.com"],
            created_by="Test Runner",
            impact_mwh=12.5,
            deviation_desc="Test sapma",
            notes="Test notu",
            target_company="Nordex"
        )
        act_data = new_act[0] if isinstance(new_act, list) else new_act
        assert "id" in act_data
        assert act_data["plant"] == "2 - Bandirma WPP"
        assert act_data["impact_mwh"] == 12.5
        # Gerçekten izole geçici depoya kalıcı yazıldığını doğrula.
        persisted = [a for a in at.load_actions() if a.get("id") == act_data["id"]]
        assert len(persisted) == 1
        assert persisted[0]["target_company"] == "Nordex"
        assert persisted[0]["impact_mwh"] == 12.5
    finally:
        items = new_act if isinstance(new_act, list) else ([new_act] if new_act else [])
        for it in items:
            try:
                at.delete_action(it.get("id"))
            except Exception:
                pass


def test_fault_facade_aliases():
    """services.mail_builder, services.attachment_builder gibi alias'larin calistigini dogrular."""
    import services.mail_builder as mb
    import services.attachment_builder as ab
    import services.action_creator as ac
    import services.fault_detection as fd
    import services.fault_diagnosis as fdiag
    import services.fault_notification as fn

    assert hasattr(mb, 'build_power_curve_email_html')
    assert hasattr(ab, 'generate_power_curve_chart_images')
    assert hasattr(ac, 'create_fault_action_item')
    assert hasattr(fd, 'evaluate_consolidated_anomalies')
    assert hasattr(fdiag, 'classify_anomaly_severity')
    assert hasattr(fn, 'dispatch_anomaly_notification')
