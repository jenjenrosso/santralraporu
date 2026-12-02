import logging
from typing import Dict, Any, Optional
from .base_repository import BaseSqliteRepository
from auth.auth_manager import load_users as auth_load_users, save_users as auth_save_users, USER_DB_FILE

logger = logging.getLogger(__name__)


class UserRepository(BaseSqliteRepository):
    """Kullanıcı hesaplarını ve yetkilerini ACID SQLite WAL altyapısıyla yöneten repository."""

    def __init__(self, db_path: str = USER_DB_FILE):
        super().__init__(db_path)

    def load_users(self) -> Dict[str, Any]:
        """Tüm kullanıcıları döner."""
        return auth_load_users()

    def save_users(self, users: Dict[str, Any]) -> bool:
        """Kullanıcıları atomik olarak kaydeder."""
        return auth_save_users(users)

    def get_user(self, username: str) -> Optional[Dict[str, Any]]:
        """Belirtilen kullanıcıyı döner."""
        users = self.load_users()
        return users.get(username)


_user_repo_instance = None

def get_user_repository() -> UserRepository:
    global _user_repo_instance
    if _user_repo_instance is None:
        _user_repo_instance = UserRepository()
    return _user_repo_instance

def load_users() -> Dict[str, Any]:
    return get_user_repository().load_users()

def save_users(users: Dict[str, Any]) -> bool:
    return get_user_repository().save_users(users)
