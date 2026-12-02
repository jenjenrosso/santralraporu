"""
User Repository Facade & Re-export
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu
"""

from repositories.user_repository import (
    UserRepository,
    get_user_repository,
    load_users,
    save_users
)

__all__ = ["UserRepository", "get_user_repository", "load_users", "save_users"]
