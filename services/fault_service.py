"""
Fault & Anomaly Management Service
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Türbin arıza ve anomalilerinin (Güç eğrisi sapması, Yaw sapması, Kanat pitch anomalisi,
şebeke kesintisi) tespiti, şiddet sınıflandırması ve aksiyon oluşturulmasını yönetir.
"""

import logging
from typing import Dict, Any, List, Optional, Tuple
import pandas as pd
from services.fault.detection import detect_consolidated_anomalies
from services.fault.diagnosis import classify_anomaly_severity, compute_fault_diagnosis_summary
from services.fault.action_creator import create_fault_action_item
from services.fault.notification import send_fault_notification


logger = logging.getLogger(__name__)


class FaultService:
    """Anomali tespit, teşhis ve bildirim pipeline servisi."""

    @staticmethod
    def detect_faults(
        df_scada: pd.DataFrame,
        curves_dict: Optional[Dict[str, Any]] = None,
        mapping_dict: Optional[Dict[str, str]] = None
    ) -> Dict[str, Any]:
        """SCADA verisi üzerinde tüm kural tabanlı anomali algoritmalarını çalıştırır."""
        return detect_consolidated_anomalies(
            df_scada=df_scada,
            curves_dict=curves_dict,
            mapping_dict=mapping_dict
        )

    @staticmethod
    def classify_severity(
        category: str,
        deviation_pct: float = 0.0,
        impact_mwh: float = 0.0,
        downtime_hours: float = 0.0
    ) -> Tuple[str, str]:
        """Anomali ciddiyet derecesini ve renk kodunu hesaplar."""
        return classify_anomaly_severity(
            category=category,
            deviation_pct=deviation_pct,
            impact_mwh=impact_mwh,
            downtime_hours=downtime_hours
        )

    @staticmethod
    def generate_diagnosis_summary(anomalies_list: list) -> Dict[str, Any]:
        """Operatör veya mühendis için otomatik teşhis metni ve istatistikleri üretir."""
        return compute_fault_diagnosis_summary(anomalies_list)


    @staticmethod
    def evaluate_360_health(
        turbine_id: str,
        power_curve_dev_pct: float = 0.0,
        yaw_bias_deg: float = 0.0,
        pitch_dev_deg: float = 0.0,
        wake_deficit_pct: float = 0.0,
        rpm_dev_pct: float = 0.0,
        thermal_phase_delta_c: float = 0.0
    ):
        """Türbin için 6 eksenli kurumsal 360 sağlık skorunu hesaplar."""
        from calculators.turbine_health import calculate_turbine_360_health
        return calculate_turbine_360_health(
            turbine_id=turbine_id,
            power_curve_dev_pct=power_curve_dev_pct,
            yaw_bias_deg=yaw_bias_deg,
            pitch_dev_deg=pitch_dev_deg,
            wake_deficit_pct=wake_deficit_pct,
            rpm_dev_pct=rpm_dev_pct,
            thermal_phase_delta_c=thermal_phase_delta_c
        )

    @staticmethod
    def create_action_card(
        plant_name: str,

        anomaly_type: str,
        turbines: List[str],
        impact_mwh: float,
        deviation_pct: float = 0.0,
        notes: str = "",
        created_by: str = "Sistem",
        recipients: Optional[List[str]] = None
    ) -> Optional[Dict[str, Any]]:
        """Tespit edilen anomaliden otomatik kurumsal aksiyon kartı oluşturur."""
        return create_fault_action_item(
            plant=plant_name,
            turbines=turbines,
            anomaly_type=anomaly_type,
            subject=f"{anomaly_type} - {len(turbines)} Türbin",
            recipients=recipients or ["teknik@borusan.com"],
            impact_mwh=impact_mwh,
            deviation_desc=f"%{deviation_pct:.1f}",
            notes=notes,
            created_by=created_by
        )

    @staticmethod
    def notify_fault(
        plant_name: str,
        action_card: Dict[str, Any],
        recipients: Optional[List[str]] = None
    ) -> bool:
        """Kritik arıza/anomali tespit bildirim e-postasını gönderir."""
        return send_fault_notification(
            plant_name=plant_name,
            action_card=action_card,
            recipients=recipients
        )



_fault_service_instance = None

def get_fault_service() -> FaultService:
    global _fault_service_instance
    if _fault_service_instance is None:
        _fault_service_instance = FaultService()
    return _fault_service_instance
