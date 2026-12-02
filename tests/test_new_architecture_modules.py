"""
Tests for New Architecture Layers (Repositories, Services, and UI Components)
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

import os
import io
import datetime
import pytest
import pandas as pd
import numpy as np

# Domain & Config
from domain.enums import DerateState, UserRole, DensityCorrectionMode
from domain.models import ScadaRow, Event, TurbineMetadata

# Repositories
from repositories.scada_repo import get_scada_repository, ScadaRepository
from repositories.event_repo import get_event_repository, EventRepository
from repositories.action_repo import get_action_repository, ActionRepository
from repositories.user_repo import get_user_repository, load_users

# Services
from services.scada_service import get_scada_service, ScadaService
from services.loss_service import get_loss_service, LossService
from services.fault_service import get_fault_service, FaultService
from services.action_service import get_action_service, ActionService
from services.report_service import get_report_service, ReportService

# UI Components & Styles
from ui.components.loss_waterfall import create_waterfall_figure
from ui.components.power_curve_chart import create_power_curve_figure
from ui.styles.theme import get_all_local_ips, get_local_network_ip


def test_domain_additions():
    """DerateState enum ve ScadaRow / Event modellerinin çalıştığını doğrular."""
    assert DerateState.NORMAL == 0
    assert DerateState.CURTAILMENT == 1
    assert DerateState.INTERNAL_DERATE == 2

    row = ScadaRow(
        timestamp=datetime.datetime(2026, 1, 1, 12, 0),
        turbine_id="T01",
        wind_speed=8.5,
        active_power=1500.0
    )
    assert row.turbine_id == "T01"
    assert row.active_power == 1500.0

    ev = Event(
        turbine_id="T02",
        start_time=datetime.datetime(2026, 1, 1, 10, 0),
        duration_minutes=30.0,
        lost_kwh=500.0
    )
    assert ev.duration_minutes == 30.0
    assert ev.lost_kwh == 500.0


def test_scada_repository(tmp_path):
    """ScadaRepository dosya yolu çözümleme ve okuma/yazma işlevlerini test eder."""
    repo = ScadaRepository(data_dir=str(tmp_path))
    df_dummy = pd.DataFrame({
        "Timestamp": pd.date_range("2026-01-01", periods=10, freq="10min"),
        "ActivePower": np.random.rand(10) * 1000
    })
    
    plant_name = "Test_WPP"
    assert repo.save_scada(df_dummy, plant_name) is True
    
    loaded_df = repo.load_scada(plant_name)
    assert loaded_df is not None
    assert len(loaded_df) == 10
    assert "ActivePower" in loaded_df.columns


def test_event_repository(tmp_path):
    """EventRepository filtreleme ve I/O işlevlerini test eder."""
    repo = EventRepository(data_dir=str(tmp_path))
    df_dummy = pd.DataFrame({
        "Start_Time": pd.date_range("2026-01-01", periods=5, freq="1D"),
        "Turbine": ["T01", "T01", "T02", "T03", "T01"],
        "Category": ["Downtime", "Curtailment", "Downtime", "Downtime", "Micro"],
        "Lost_kWh": [100, 200, 300, 400, 500]
    })
    
    # Filtreleme testi
    filtered = repo.filter_events(df_dummy, turbine_ids=["T01", "T02"], categories=["Downtime"])
    assert len(filtered) == 2
    assert set(filtered["Turbine"]) == {"T01", "T02"}
    assert (filtered["Category"] == "Downtime").all()



def test_action_repository_and_service():
    """ActionRepository ve ActionService entegrasyonunu doğrular."""
    action_service = get_action_service()
    summary = action_service.get_action_summary()
    assert isinstance(summary, dict)
    assert "Power Curve" in summary["anom_type_counts"]


def test_loss_service_waterfall_and_density():
    """LossService IEC yoğunluk ve waterfall dengeleme hesaplamalarını test eder."""
    loss_svc = get_loss_service()

    # Density switch
    df_event = pd.DataFrame({
        "Calculated Lost kWh (IEC)": [120.0, 250.0],
        "Calculated Lost kWh (Standart)": [100.0, 200.0]
    })
    updated_iec = loss_svc.apply_density_mode(df_event.copy(), use_density=True)
    assert updated_iec["Calculated Lost kWh (Selected)"].tolist() == [120.0, 250.0]

    updated_std = loss_svc.apply_density_mode(df_event.copy(), use_density=False)
    assert updated_std["Calculated Lost kWh (Selected)"].tolist() == [100.0, 200.0]

    # Waterfall summary math
    wf = loss_svc.calculate_waterfall_summary(
        actual_production_mwh=1000.0,
        downtime_loss_mwh=50.0,
        curtailment_loss_mwh=30.0,
        derate_loss_mwh=20.0
    )
    assert wf["theoretical_mwh"] == 1100.0
    assert wf["total_loss_mwh"] == 100.0
    assert pytest.approx(wf["loss_percentage"], 0.01) == 9.09


def test_fault_service():
    """FaultService şiddet derecelendirme ve teşhis metinlerini test eder."""
    fault_svc = get_fault_service()
    
    crit_label, crit_col = fault_svc.classify_severity("Power Curve", deviation_pct=25.0)
    assert crit_label == "Kritik"
    assert crit_col == "#dc2626"

    diag = fault_svc.generate_diagnosis_summary([
        {"severity": "Kritik", "impact_mwh": 34.2},
        {"severity": "Orta", "impact_mwh": 10.0}
    ])
    assert diag["total_anomalies"] == 2
    assert diag["total_loss_mwh"] == 44.2
    assert diag["severity_counts"]["Kritik"] == 1



def test_report_service():
    """ReportService Excel ve CSV export akışlarını test eder."""
    report_svc = get_report_service()
    df1 = pd.DataFrame({"A": [1, 2], "B": [3, 4]})
    df2 = pd.DataFrame({"X": ["p", "q"], "Y": [10, 20]})

    excel_bytes = report_svc.export_to_excel({"Sayfa1": df1, "Sayfa2": df2})
    assert len(excel_bytes) > 0
    assert isinstance(excel_bytes, bytes)

    csv_bytes = report_svc.export_to_csv(df1)
    assert b"A,B" in csv_bytes


def test_ui_components_rendering():
    """UI görselleştirme bileşenlerinin figür üretimini test eder."""
    # Waterfall Figure
    metrics = {
        "total_possible_mwh": 1200.0,
        "total_production_mwh": 1000.0,
        "total_lost_mwh": 100.0,
        "total_curtail_mwh": 50.0,
        "total_derate_mwh": 30.0,
        "total_underperf_mwh": 20.0,
        "total_overperf_mwh": 0.0
    }
    wf_fig = create_waterfall_figure(metrics)
    assert wf_fig is not None
    assert len(wf_fig.data) == 1

    # Power Curve Figure
    df_scada = pd.DataFrame({
        "WindSpeed": np.linspace(3, 20, 50),
        "ActivePower": np.linspace(50, 3000, 50)
    })
    theoretical = {5.0: 250.0, 10.0: 2000.0, 15.0: 3450.0}
    pc_fig = create_power_curve_figure(df_scada, "WindSpeed", "ActivePower", theoretical, turbine_id="T01")
    assert pc_fig is not None
    assert len(pc_fig.data) >= 2
