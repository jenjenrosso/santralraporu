"""
Cok Kriterli Anomali Tespit Modulu (Fault Detection)
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu

Power Curve, Yaw Misalignment, Blade Pitch ve Utility Availability
anomali tespit motorlarini koordine eder ve konsolide vaka listesi uretir.
"""

import logging
from services.anomaly_detection_service import evaluate_consolidated_anomalies

logger = logging.getLogger(__name__)

detect_consolidated_anomalies = evaluate_consolidated_anomalies

__all__ = [
    'evaluate_consolidated_anomalies',
    'detect_consolidated_anomalies'
]
