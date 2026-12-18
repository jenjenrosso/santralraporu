"""
Test Suite: Blueprint Advanced Features
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu

1. LTTB Downsampling Motoru
2. optimize_dtypes SCADA Bellek Optimizasyonu
3. 360° Türbin Sağlık Skoru (100 - 10R - 5O) Motoru
4. Adaptive Bias Correction (MOS) & HSE Emniyet Kuralları
5. Arıza & Duruş Gantt Çizelgesi
6. Alt Taşeron Evrak Takibi & İSG Kuralları
"""

import datetime
import pytest
import numpy as np
import pandas as pd

# 1. LTTB Downsampling
from calculators.downsampling import lttb_downsample
from utils.lttb_downsampler import lttb_downsample as lttb_shim

# 2. Dtype & Memory Optimization
from infrastructure.memory import optimize_dtypes, get_object_memory_mb

# 3. 360 Health Scoring
from calculators.turbine_health import calculate_turbine_360_health
from services.fault_service import get_fault_service

# 5. Gantt Timeline
from ui.components.downtime_gantt import create_downtime_gantt_figure, natural_sort_key

# 6. Subcontractor Doc Service
from services.subcontractor_doc_service import (
    evaluate_subcontractor_document,
    generate_compliance_report_html,
    add_years_to_date
)


# ==============================================================================
# 1. LTTB Tests
# ==============================================================================
def test_lttb_downsampling_preserves_extrema_and_length():
    """LTTB algoritmasının hedef uzunluğu sağladığını ve pik değerleri koruduğunu doğrular."""
    n = 10000
    x = np.linspace(0, 100, n)
    y = np.sin(x)
    # Kritik anomalik pik ekle
    peak_idx = 4500
    y[peak_idx] = 99.0

    threshold = 500
    x_down, y_down = lttb_downsample(x, y, threshold=threshold)

    assert len(x_down) == threshold
    assert len(y_down) == threshold
    assert x_down[0] == x[0]
    assert x_down[-1] == x[-1]
    # Uç pik noktasının (99.0) downsampling sonrasında korunduğunu doğrula
    assert np.max(y_down) == 99.0

    # Shim testi
    x_s, y_s = lttb_shim(x, y, threshold=100)
    assert len(x_s) == 100


# ==============================================================================
# 2. Dtype Optimization Tests
# ==============================================================================
def test_optimize_dtypes_memory_reduction():
    """optimize_dtypes fonksiyonunun float64 ve int64 boyutlarını küçülttüğünü doğrular."""
    n = 50000
    df = pd.DataFrame({
        "Timestamp": pd.date_range("2026-01-01", periods=n, freq="10min"),
        "WindSpeed": np.random.randn(n).astype(np.float64),
        "ActivePower": np.random.randn(n).astype(np.float64),
        "StatusInt": np.random.randint(0, 100, size=n, dtype=np.int64),
        "Turbine": ["WTG01"] * (n // 2) + ["WTG02"] * (n // 2)
    })

    mem_before = get_object_memory_mb(df)
    df_opt = optimize_dtypes(df)
    mem_after = get_object_memory_mb(df_opt)

    assert df_opt["WindSpeed"].dtype == np.float32
    assert df_opt["ActivePower"].dtype == np.float32
    assert df_opt["StatusInt"].dtype == np.int16
    assert str(df_opt["Turbine"].dtype) == "category"
    assert pd.api.types.is_datetime64_any_dtype(df_opt["Timestamp"])
    # Bellek tüketiminde en az %40 tasarruf sağlanmalı
    assert mem_after < mem_before * 0.60


# ==============================================================================
# 3. 360° Health Scoring Tests
# ==============================================================================
def test_turbine_360_health_scoring():
    """Formül: Health_Score = 100 - (Red * 10 + Orange * 5)"""
    # 1. Kusursuz türbin (Tümü yeşil)
    h_perfect = calculate_turbine_360_health(
        turbine_id="WTG01",
        power_curve_dev_pct=1.0,
        yaw_bias_deg=1.5,
        pitch_dev_deg=0.5,
        wake_deficit_pct=5.0,
        rpm_dev_pct=2.0,
        thermal_phase_delta_c=4.0
    )
    assert h_perfect.score == 100.0
    assert h_perfect.status_badge == "🟢"
    assert h_perfect.red_count == 0
    assert h_perfect.orange_count == 0

    # 2. Orta sapmalı türbin (1 Kırmızı, 2 Turuncu)
    # Power Curve: 12% (>10 -> Red)
    # Yaw: 5° (>4 -> Orange)
    # Pitch: 2° (>1.5 -> Orange)
    # Beklenen skor: 100 - (1*10 + 2*5) = 80
    h_mid = calculate_turbine_360_health(
        turbine_id="WTG02",
        power_curve_dev_pct=12.0,
        yaw_bias_deg=5.0,
        pitch_dev_deg=2.0,
        wake_deficit_pct=5.0,
        rpm_dev_pct=2.0,
        thermal_phase_delta_c=5.0
    )
    assert h_mid.score == 80.0
    assert h_mid.status_badge == "🟡"
    assert h_mid.red_count == 1
    assert h_mid.orange_count == 2

    # 3. Kritik türbin (4 Kırmızı -> 100 - 40 = 60 -> 🔴)
    h_crit = calculate_turbine_360_health(
        turbine_id="WTG03",
        power_curve_dev_pct=15.0,  # Red
        yaw_bias_deg=8.0,          # Red
        pitch_dev_deg=4.0,         # Red
        thermal_phase_delta_c=18.0 # Red
    )
    assert h_crit.score == 60.0
    assert h_crit.status_badge == "🔴"

    # Facade entegrasyonu
    fault_svc = get_fault_service()
    h_facade = fault_svc.evaluate_360_health(turbine_id="WTG04", power_curve_dev_pct=2.0)
    assert h_facade.score == 100.0


# ==============================================================================
# 5. Gantt Timeline Tests
# ==============================================================================
def test_downtime_gantt_figure():
    """Arıza & duruş olaylarının Plotly Gantt çizelgesine dönüştürülmesi."""
    df_events = pd.DataFrame({
        "Start_Time": ["2026-03-01 08:00:00", "2026-03-01 12:00:00"],
        "End_Time": ["2026-03-01 10:30:00", "2026-03-01 16:00:00"],
        "Turbine": ["WTG02", "WTG01"],
        "Category": ["OEM Arıza", "Şebeke Kesintisi"]
    })

    fig = create_downtime_gantt_figure(df_events)
    assert fig is not None
    assert len(fig.data) >= 1
    # Natural sort testi
    assert natural_sort_key("WTG02") < natural_sort_key("WTG10")


# ==============================================================================
# 6. Subcontractor Document Tests
# ==============================================================================
def test_subcontractor_doc_rules():
    """EKAT (5 yıl), GWO (2 yıl), EK-2 (1 yıl) süre kuralları ve HTML çıktısı."""
    today = datetime.date.today()

    # 1. EKAT (5 Yıl) - 1 yıl önce verilmiş -> Geçerli (~4 yıl var)
    d1 = evaluate_subcontractor_document(
        company_name="Rüzgar Bakım A.Ş.",
        person_name="Ahmet Yılmaz",
        doc_type="EKAT",
        issue_date_str=(today - datetime.timedelta(days=365)).strftime("%Y-%m-%d")
    )
    assert d1.status == "Geçerli"
    assert d1.days_remaining > 365 * 3

    # 2. GWO (2 Yıl) - 1 yıl 11 ay önce verilmiş -> Yaklaşan Termin (<90 gün)
    d2 = evaluate_subcontractor_document(
        company_name="Kule Servis Ltd.",
        person_name="Mehmet Demir",
        doc_type="GWO",
        issue_date_str=(today - datetime.timedelta(days=700)).strftime("%Y-%m-%d")
    )
    assert d2.status == "Yaklaşan Termin"
    assert 0 <= d2.days_remaining <= 90

    # 3. EK-2 (1 Yıl) - 2 yıl önce verilmiş -> Geçersiz / Bloke (<0 gün)
    d3 = evaluate_subcontractor_document(
        company_name="Saha Taşeron",
        person_name="Ali Kaya",
        doc_type="EK-2",
        issue_date_str=(today - datetime.timedelta(days=730)).strftime("%Y-%m-%d")
    )
    assert d3.status == "Geçersiz / Bloke"
    assert d3.days_remaining < 0

    # HTML rapor derleme
    html_report = generate_compliance_report_html([d1, d2, d3], plant_name="Bandırma RES")
    assert "Ahmet Yılmaz" in html_report
    assert "GEÇERSİZ / BLOKE" in html_report
    assert "GÜN KALDI" in html_report
