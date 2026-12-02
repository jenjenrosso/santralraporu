"""
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu
Anomali ve Ariza Yonetim Motoru (Fault Management Suite)

Bu paket; anomali tespit, teshis, bildirim, HTML uretimi, grafik ekleri
ve aksiyon karti uretimi sorumluluklarini moduler olarak sunar.
"""

from .detection import evaluate_consolidated_anomalies, detect_consolidated_anomalies
from .diagnosis import classify_anomaly_severity, compute_fault_diagnosis_summary
from .notification import dispatch_anomaly_notification, send_fault_notification
from .mail_builder import (
    build_power_curve_email_html,
    build_yaw_email_html,
    build_pitch_email_html,
    build_availability_email_html,
    build_manual_fault_email_html
)
from .attachment_builder import (
    generate_power_curve_chart_images,
    generate_availability_chart_images,
    generate_case_pdf_bytes
)
from .action_creator import create_fault_action_item

__all__ = [
    'evaluate_consolidated_anomalies',
    'detect_consolidated_anomalies',
    'classify_anomaly_severity',
    'compute_fault_diagnosis_summary',
    'dispatch_anomaly_notification',
    'send_fault_notification',
    'build_power_curve_email_html',
    'build_yaw_email_html',
    'build_pitch_email_html',
    'build_availability_email_html',
    'build_manual_fault_email_html',
    'generate_power_curve_chart_images',
    'generate_availability_chart_images',
    'generate_case_pdf_bytes',
    'create_fault_action_item'
]
