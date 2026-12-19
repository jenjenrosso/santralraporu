"""
Faz 3 Doğrulama Testleri:
- Ortak IEC 61400-12 Kayıp Modülü (turbine_metadata.json + power_curves.parquet / pc_mapping.parquet)
- Standalone Gamesa portalı ile Kıyıköy paritesi (< 0.01 kWh fark)
- Vestas V136 (WTG15) desteği
- Eğrisi olmayan/tanınmayan türbin için sessiz 0 yazmama kuralı
- Ortak Excel (9 sütun, [hh]:mm:ss) ve PDF rapor üretimi
"""

import io
import sys
import openpyxl
import pandas as pd

from processing.loss import (
    calculate_event_production_losses,
    compute_air_density,
    consolidate_wind_sheets,
)
from processing.reporting import (
    compute_executive_analytics,
    export_to_excel_bytes,
    generate_executive_pdf_report,
)


def _make_wind_bundle(turbines, wind_val=8.0, temp_val=15.0):
    dates = pd.date_range("2026-10-14 10:00:00", periods=6, freq="10min")
    df_w = pd.DataFrame({t: [wind_val] * 6 for t in turbines}, index=dates)
    df_t = pd.DataFrame({t: [temp_val] * 6 for t in turbines}, index=dates)
    return {
        "df_wind": df_w,
        "df_temp": df_t,
        "has_temperature": True,
        "turbines": turbines,
    }


def test_common_iec_loss_parity_with_standalone_portal():
    import os, pytest
    sa_dir = r"C:\Users\mskaraoglu\Desktop\Elleçleme\gamesa elleçleme"
    if not os.path.isdir(sa_dir):
        pytest.skip("Standalone portal dizini yerel makinede mevcut değil")
    sys.path.insert(0, sa_dir)
    from core.wind_loss import calculate_event_production_losses as sa_calc

    wbun = _make_wind_bundle(["WTG01", "WTG13"], wind_val=8.5, temp_val=12.0)
    events = pd.DataFrame([
        {
            "Turbine": "WTG01",
            "Category": "State",
            "Event": 17576,
            "Event text": "WTG paused by Bat Shield",
            "Time from": pd.Timestamp("2026-10-14 10:00:00"),
            "Time to": pd.Timestamp("2026-10-14 10:30:00"),
            "Duration": "00:30:00",
        },
        {
            "Turbine": "WTG13",
            "Category": "Alarm",
            "Event": 501,
            "Event text": "Pitch Fault",
            "Time from": pd.Timestamp("2026-10-14 10:10:00"),
            "Time to": pd.Timestamp("2026-10-14 10:40:00"),
            "Duration": "00:30:00",
        },
    ])

    df_main = calculate_event_production_losses(events, wbun, plant_name="6 - Kiyikoy WPP")
    df_sa = sa_calc(events, wbun)

    for col in ["Lost kWh (Düzeltmesiz)", "Lost kWh (Hava Yoğunluğu Düzeltmeli)"]:
        diff = (df_main[col] - df_sa[col]).abs().max()
        assert diff < 0.01, f"{col} farkı çok yüksek: {diff}"


def test_common_iec_loss_supports_vestas_v136_and_warns_missing_turbine():
    wbun = _make_wind_bundle(["WTG15", "WTG99"], wind_val=9.0, temp_val=15.0)
    events = pd.DataFrame([
        {
            "Turbine": "WTG15",
            "Category": "Technical Fault",
            "Event": 102,
            "Event text": "Pitch error",
            "Time from": pd.Timestamp("2026-10-14 10:00:00"),
            "Time to": pd.Timestamp("2026-10-14 11:00:00"),
            "Duration": "01:00:00",
        },
        {
            "Turbine": "WTG99",
            "Category": "Technical Fault",
            "Event": 999,
            "Event text": "Unknown turbine",
            "Time from": pd.Timestamp("2026-10-14 10:00:00"),
            "Time to": pd.Timestamp("2026-10-14 11:00:00"),
            "Duration": "01:00:00",
        },
    ])

    df_res = calculate_event_production_losses(events, wbun, plant_name="6 - Kiyikoy WPP")
    # WTG15 (V136 PC7) -> 9 m/s'de 1 saatte ciddi kayıp üretmeli
    assert df_res.loc[0, "Guc_Egrisi"] == "PC7"
    assert float(df_res.loc[0, "Lost kWh (Düzeltmesiz)"]) > 2000.0
    assert float(df_res.loc[0, "Lost kWh (Hava Yoğunluğu Düzeltmeli)"]) > 2000.0

    # WTG99 -> sessiz 0 yazılmamalı, None/NaN kalmalı ve uyarı listesine girmeli
    assert pd.isna(df_res.loc[1, "Lost kWh (Düzeltmesiz)"])
    assert pd.isna(df_res.loc[1, "Lost kWh"])
    assert "WTG99" in df_res.attrs["missing_curve_turbines"]


def test_common_reporting_excel_9_cols_and_pdf():
    wbun = _make_wind_bundle(["WTG01"], wind_val=8.0, temp_val=15.0)
    events = pd.DataFrame([
        {
            "Turbine": "WTG01",
            "Category": "State",
            "Event": 17576,
            "Event text": "WTG paused by Bat Shield",
            "Time from": pd.Timestamp("2026-10-14 10:00:00"),
            "Time to": pd.Timestamp("2026-10-14 10:30:00"),
            "Duration": "00:30:00",
        }
    ])
    df_loss = calculate_event_production_losses(events, wbun, plant_name="6 - Kiyikoy WPP")

    excel_bytes = export_to_excel_bytes({"df_net_audit": df_loss})
    wb = openpyxl.load_workbook(io.BytesIO(excel_bytes))
    assert wb.sheetnames == ["Duruşlar"]
    ws = wb["Duruşlar"]
    headers = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]
    assert headers == ["Turbine", "Category", "Event", "Event text", "Time from", "Time to", "Duration", "Lost kWh", "Açıklama"]
    assert ws.cell(2, 7).number_format == "[hh]:mm:ss"

    analytics = compute_executive_analytics(df_loss)
    pdf_bytes = generate_executive_pdf_report(analytics, file_name="test.xlsx", plant_name="6 - Kiyikoy WPP")
    assert pdf_bytes.startswith(b"%PDF")
