"""
Action Card Lifecycle Service
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Aksiyon kartlarının yaşam döngüsü (oluşturma, güncelleme, hatırlatma,
çözümleme/kapatma) ve operasyonel SLA/KPI özetlerini yönetir.
"""

import logging
from typing import Dict, Any, List, Optional
from repositories.action_repo import get_action_repository
from services.action_view_service import compute_action_summary
from utils.action_tracker import create_action as tracker_create_action


logger = logging.getLogger(__name__)


class ActionService:
    """Aksiyon kartları yaşam döngüsü ve KPI hesaplama servisi."""

    def __init__(self):
        self.repo = get_action_repository()

    def get_actions(self, plant: Optional[str] = None) -> List[Dict[str, Any]]:
        """Aksiyon kartlarını filtreleyerek döner."""
        return self.repo.get_all_actions(plant=plant)

    def get_action_summary(self, plant: Optional[str] = None) -> Dict[str, Any]:
        """Aksiyon durum, gecikme ve toplam risk özetlerini hesaplar."""
        actions = self.get_actions(plant=plant)
        return compute_action_summary(actions)

    def create_action(
        self,
        plant: str,
        subject: str,
        target_company: str,
        target_person: str,
        turbines: List[str],
        impact_mwh: float = 0.0,
        notes: str = "",
        created_by: str = "Kullanıcı",
        anomaly_type: str = "Diğer"
    ) -> Dict[str, Any]:
        """Yeni bir aksiyon kartı oluşturur ve kalıcı depolar."""
        card = tracker_create_action(
            plant=plant,
            subject=subject,
            target_company=target_company,
            target_person=target_person,
            turbines=turbines,
            impact_mwh=impact_mwh,
            notes=notes,
            created_by=created_by,
            anomaly_type=anomaly_type
        )
        return card

    def update_action(self, action_id: str, updates: Dict[str, Any]) -> bool:
        """Mevcut bir aksiyon kartını günceller."""
        card = self.repo.get_action_by_id(action_id)
        if not card:
            return False
        card.update(updates)
        return self.repo.save_action(card)

    def close_action(self, action_id: str, closure_notes: str = "") -> bool:
        """Aksiyon kartını 'Çözüldü' statüsüne geçirir."""
        return self.repo.update_action_status(
            action_id=action_id,
            new_status="Çözüldü",
            closure_notes=closure_notes
        )

    def send_reminder(self, action_id: str, cc_emails: Optional[List[str]] = None) -> bool:
        """Sunucu modunda otomatik e-posta hatırlatması devre dışıdır."""
        return False


_action_service_instance = None

def get_action_service() -> ActionService:
    global _action_service_instance
    if _action_service_instance is None:
        _action_service_instance = ActionService()
    return _action_service_instance
