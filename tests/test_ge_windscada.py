"""
GE WindSCADA (Saros) 10 Dakikalık Veri Elleçleme Testleri:
- Başlık satırı tespiti + System Name ffill + WTG01..WTG27 normalizasyonu
- Sabit 0 sıcaklık sütununun devre dışı bırakılması ve uyarı üretimi
- Lifetime System OK Time sayaç farkından çalışma/duruş ayrımı ve pencere birleştirme
- Gerçek Saros dosyası ile uçtan uca uyumluluk testi (mevcutsa)
"""

import io
from pathlib import Path
import openpyxl
import pandas as pd
import pytest

from loaders.event_processor import process_scada_data
from processing.scada import (
    extract_ge_downtime_windows,
    is_ge_windscada_excel,
    parse_ge_windscada_excel,
)


def _make_ge_excel_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "MeterReading_OperationalData_Wi"
    # İlk 10 satır GE üst bilgisi
    ws.cell(2, 1, "Meter Reading\\Operational Data - Wind Turbines")
    ws.cell(7, 1, "Selected Systems: ")
    ws.cell(9, 1, "T01")
    headers = [
        "System Name",
        "Time Stamp",
        "Power(kW)",
        "Electric power setpoint(kW)",
        "Estimated wind speed(m/s)",
        "Outside temperature 2 (CW)(°C)",
        "Internal generated power limit(kW)",
        "External generated power limit(kW)",
        "Lifetime System OK Time until this time stamp(s)",
        "Lifetime Downtime until this time stamp(s)",
    ]
    for c_i, h in enumerate(headers, start=1):
        ws.cell(11, c_i, h)

    # T01: 6 ardışık 10 dk dilimi
    rows = [
        ("T01", "2026-11-01 00:00:00", 2000.0, 2000.0, 8.0, 0, 5530, 6636, 100000, 5000),
        (None,  "2026-11-01 00:10:00", 2100.0, 2100.0, 8.2, 0, 5530, 6636, 100600, 5000),  # +600s OK
        (None,  "2026-11-01 00:20:00",  900.0, 1000.0, 7.5, 0, 5530, 6636, 100900, 5300),  # +300s Kısmi
        (None,  "2026-11-01 00:30:00",    0.0,    0.0, 7.0, 0, 5530, 6636, 100900, 5900),  # 0s NOT OK
        (None,  "2026-11-01 00:40:00",    0.0,    0.0, 6.8, 0, 5530, 6636, 100900, 6500),  # 0s NOT OK
        (None,  "2026-11-01 00:50:00", 1800.0, 1800.0, 7.9, 0, 5530, 6636, 101500, 6500),  # +600s OK
    ]
    for r_i, r in enumerate(rows, start=12):
        for c_i, v in enumerate(r, start=1):
            ws.cell(r_i, c_i, v)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_ge_windscada_counter_logic_and_zero_temp_guard():
    raw_bytes = _make_ge_excel_bytes()
    assert is_ge_windscada_excel(raw_bytes) is True

    df_std, warnings_list = parse_ge_windscada_excel(raw_bytes)
    assert len(df_std) == 6
    assert list(df_std["Turbine"].unique()) == ["WTG01"]

    # Sabit 0 sıcaklık devre dışı bırakılmalı ve uyarı dönmeli
    assert "Ambient Temp" not in df_std.columns
    assert any("sabit 0" in w for w in warnings_list)

    # Sayaç farkları: [600, 600, 300, 0, 0, 600]
    assert list(df_std["HourCounters Average Run"]) == [600.0, 600.0, 300.0, 0.0, 0.0, 600.0]
    assert list(df_std["GE_System_Status"]) == [
        "System OK (İlk Dilim)",
        "System OK",
        "Kısmi Duruş",
        "System NOT OK",
        "System NOT OK",
        "System OK",
    ]

    # Ardışık System NOT OK pencereleri (00:20 -> 00:40 = 00:20:00)
    df_win = extract_ge_downtime_windows(df_std)
    assert len(df_win) == 1
    assert df_win.iloc[0]["Duration"] == "00:20:00"
    assert pd.Timestamp(df_win.iloc[0]["Time from"]) == pd.Timestamp("2026-11-01 00:20:00")
    assert pd.Timestamp(df_win.iloc[0]["Time to"]) == pd.Timestamp("2026-11-01 00:40:00")

    # process_scada_data ile uyumluluk
    df_proc = process_scada_data(df_std)
    assert not df_proc.empty
    assert "Active Power" in df_proc.columns


def test_ge_windscada_real_saros_file():
    real_path = Path(r"C:\Users\mskaraoglu\Downloads\geçici\santral raporu final hedef\MeterReading_OperationalData_WindTurbine (3).xlsx")
    if not real_path.exists():
        pytest.skip("Gerçek Saros GE dosyası bulunamadı.")

    raw_bytes = real_path.read_bytes()
    assert is_ge_windscada_excel(raw_bytes) is True
    df_std, warnings_list = parse_ge_windscada_excel(raw_bytes)

    assert len(df_std) > 20000
    assert df_std["Turbine"].nunique() == 27
    assert "Ambient Temp" not in df_std.columns
    assert any("sabit 0" in w for w in warnings_list)

    df_win = extract_ge_downtime_windows(df_std)
    assert not df_win.empty

    df_proc = process_scada_data(df_std)
    assert len(df_proc) == len(df_std)


def test_ge_new_november_tag_schema_temp_nacelle_and_split_limits():
    """Yeni GE formatındaki 'Temp. Ambient(°C)', 'Nacelle position(°)', Internal/External limitler okunmalı."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "MeterReading_OperationalData_Wi"
    ws.cell(2, 1, "Meter Reading\\Operational Data - Wind Turbines")
    headers = [
        "System Name",
        "Time Stamp",
        "Power(kW)",
        "Wind speed(m/s)",
        "Nacelle position(°)",
        "Temp. Ambient(°C)",
        "Internal generated power limit(kW)",
        "External generated power limit(kW)",
    ]
    for c_i, h in enumerate(headers, start=1):
        ws.cell(11, c_i, h)
    rows = [
        ("T12", "2026-11-01 00:00:00", 2500.0, 10.0, 105.71, 9.7, 5530.0, 2500.0),
        (None,  "2026-11-01 00:10:00", 3500.0, 10.0, 109.92, 9.75, 3500.0, 6636.0),
    ]
    for r_i, r in enumerate(rows, start=12):
        for c_i, v in enumerate(r, start=1):
            ws.cell(r_i, c_i, v)
    buf = io.BytesIO()
    wb.save(buf)

    df_std, warns = parse_ge_windscada_excel(buf.getvalue())
    assert len(df_std) == 2
    assert list(df_std["Turbine"]) == ["WTG12", "WTG12"]
    assert "Ambient Temp" in df_std.columns
    assert "WindDir_deg" in df_std.columns
    assert "Internal Power Limit" in df_std.columns
    assert "External Power Limit" in df_std.columns
    assert "Active Power Limit" in df_std.columns
    assert pytest.approx(float(df_std["Ambient Temp"].iloc[0]), rel=1e-4) == 9.7
    assert pytest.approx(float(df_std["WindDir_deg"].iloc[0]), rel=1e-4) == 105.71
    assert list(df_std["External Power Limit"]) == [2500.0, 6636.0]
    assert list(df_std["Internal Power Limit"]) == [5530.0, 3500.0]
    assert list(df_std["Active Power Limit"]) == [2500.0, 3500.0]
    assert not any("sabit 0" in w for w in warns)


def test_ge_real_saros_november_file_if_present():
    fp = Path(r"C:\Users\mskaraoglu\Downloads\geçici\santral raporu final hedef\tüm sahalar data\Saros\kasım\MeterReading_OperationalData_WindTurbine (4).xlsx")
    if not fp.exists():
        pytest.skip("Gerçek Saros Kasım GE dosyası bulunamadı.")
    assert is_ge_windscada_excel(str(fp)) is True
    df_std, warns = parse_ge_windscada_excel(str(fp))
    assert len(df_std) > 50000
    assert df_std["Turbine"].nunique() == 27
    assert "Ambient Temp" in df_std.columns and df_std["Ambient Temp"].notna().all()
    assert "WindDir_deg" in df_std.columns and df_std["WindDir_deg"].notna().all()
    assert "Internal Power Limit" in df_std.columns
    assert "External Power Limit" in df_std.columns
    assert "Active Power Limit" in df_std.columns
    assert not any("sabit 0" in w for w in warns)
