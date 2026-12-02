"""
Regresyon kilitleri: anomalisiz maile grafik gömülmemeli.
"""
import pandas as pd

from services.fault.mail_builder import build_power_curve_email_html


def _empty_anoms():
    return pd.DataFrame(columns=[
        "Turbine", "PC_No", "Gross_Expected_MWh", "Actual_MWh",
        "Downtime_Loss_MWh", "Underperf_Loss_MWh", "Deviation_Pct", "Action_Note",
    ])


def test_no_chart_section_without_anomalies():
    """0 anomali + boş grafik -> mailde grafik bölümü ve <img> olmamalı."""
    html = build_power_curve_email_html(
        df_anomalies=_empty_anoms(),
        df_sub_threshold=pd.DataFrame(),
        recipient_emails=["a@b.com"],
        cc_emails=[],
        plant_name="Test",
        date_str="01.01.2026",
        threshold_pct=10.0,
        chart_base64="",
        for_outlook=False,
        tot_loss_mwh=0.0,
        tot_sub_loss=6026.0,
    )
    assert "Dagilim Grafigi" not in html
    assert "<img" not in html
    assert "bulunmamaktadir" in html


def test_chart_section_present_with_anomalies():
    """Anomali + grafik varsa bölüm basılmalı."""
    df = pd.DataFrame([{
        "Turbine": "WTG14", "PC_No": "PC22", "Gross_Expected_MWh": 100.0,
        "Actual_MWh": 90.0, "Downtime_Loss_MWh": 1.0, "Underperf_Loss_MWh": 9.0,
        "Deviation_Pct": 9.5, "Action_Note": "x",
    }])
    html = build_power_curve_email_html(
        df_anomalies=df,
        df_sub_threshold=pd.DataFrame(),
        recipient_emails=["a@b.com"],
        cc_emails=[],
        plant_name="Test",
        date_str="01.01.2026",
        threshold_pct=10.0,
        chart_base64="iVBORw0KGgo=",
        for_outlook=False,
        tot_loss_mwh=9.0,
        tot_sub_loss=0.0,
    )
    assert "Dagilim Grafigi" in html
    assert "iVBORw0KGgo=" in html


def test_sub_table_shows_signed_deviation_matching_chart():
    """Grafik-mektup tutarlılığı: eşik-altı tabloda grafikle aynı işaretli sapma."""
    sub = pd.DataFrame([{
        "Turbine": "WTG14", "PC_No": "PC22", "Gross_Expected_MWh": 100.0,
        "Actual_MWh": 85.5, "Downtime_Loss_MWh": 6.9, "Underperf_Loss_MWh": 7.6,
        "Deviation_Pct": 7.6, "PC_Deviation_Pct": 14.5, "Action_Note": "x",
    }])
    html = build_power_curve_email_html(
        df_anomalies=pd.DataFrame(columns=sub.columns),
        df_sub_threshold=sub,
        recipient_emails=["a@b.com"],
        cc_emails=[],
        plant_name="Test",
        date_str="01.01.2026",
        threshold_pct=10.0,
        chart_base64="",
        for_outlook=False,
        tot_loss_mwh=0.0,
        tot_sub_loss=7.6,
    )
    assert "%7.6" in html  # saf sütun (seçim kriteri)
    assert "%+14.5" in html  # grafik sütunu (işaretli)


def test_sub_table_falls_back_without_signed_column():
    """Eski çerçevelerde (PC_Deviation_Pct yok) saf değer kullanılır, patlamaz."""
    sub = pd.DataFrame([{
        "Turbine": "WTG14", "PC_No": "PC22", "Gross_Expected_MWh": 100.0,
        "Actual_MWh": 90.0, "Downtime_Loss_MWh": 1.0, "Underperf_Loss_MWh": 9.0,
        "Deviation_Pct": 9.5, "Action_Note": "x",
    }])
    html = build_power_curve_email_html(
        df_anomalies=pd.DataFrame(columns=sub.columns),
        df_sub_threshold=sub,
        recipient_emails=["a@b.com"],
        cc_emails=[],
        plant_name="Test",
        date_str="01.01.2026",
        threshold_pct=10.0,
        chart_base64="",
        for_outlook=False,
        tot_loss_mwh=0.0,
        tot_sub_loss=9.0,
    )
    assert "%9.5" in html
