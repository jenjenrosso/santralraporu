"""
Action Cards Repository
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Aksiyon kartları ve bildirim kayıtlarının SQLite WAL veritabanında
CRUD işlemlerini yöneten repository katmanı.
"""

import logging
from typing import List, Dict, Any, Optional
from config.settings import settings
from utils.action_tracker import (
    load_actions as tracker_load_actions,
    save_actions as tracker_save_actions,
    init_actions_storage
)


logger = logging.getLogger(__name__)


class ActionRepository:
    """Aksiyon kartları ve hatırlatma bildirimleri için SQLite CRUD deposu."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or settings.sqlite_db_path
        init_actions_storage()

    def get_all_actions(self, plant: Optional[str] = None) -> List[Dict[str, Any]]:
        """Tüm veya belirtilen santrale ait aksiyon kartlarını döner."""
        actions = tracker_load_actions()
        if plant and plant != "Tümü":
            return [a for a in actions if a.get("plant") == plant]
        return actions

    def get_action_by_id(self, action_id: str) -> Optional[Dict[str, Any]]:
        """ID'ye göre aksiyon kartını bulur."""
        actions = tracker_load_actions()
        for a in actions:
            if a.get("id") == action_id:
                return a
        return None

    def save_action(self, action_data: Dict[str, Any]) -> bool:
        """Yeni bir aksiyon kartını kaydeder veya günceller."""
        actions = tracker_load_actions()
        existing_idx = next((i for i, a in enumerate(actions) if a.get("id") == action_data.get("id")), None)
        if existing_idx is not None:
            actions[existing_idx] = action_data
        else:
            actions.append(action_data)
        return tracker_save_actions(actions)

    def delete_action(self, action_id: str) -> bool:
        """Aksiyon kartını siler."""
        actions = tracker_load_actions()
        filtered = [a for a in actions if a.get("id") != action_id]
        if len(filtered) != len(actions):
            return tracker_save_actions(filtered)
        return False

    def update_action_status(self, action_id: str, new_status: str, closure_notes: Optional[str] = None) -> bool:
        """Aksiyon durumunu günceller."""
        action = self.get_action_by_id(action_id)
        if not action:
            return False
        action["status"] = new_status
        if closure_notes:
            action["closure_notes"] = closure_notes
        return self.save_action(action)


_action_repo_instance = None

def get_action_repository() -> ActionRepository:
    global _action_repo_instance
    if _action_repo_instance is None:
        _action_repo_instance = ActionRepository()
    return _action_repo_instance
