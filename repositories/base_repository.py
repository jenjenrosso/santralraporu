import os
import sqlite3
import threading
import logging

logger = logging.getLogger(__name__)


class BaseSqliteRepository:
    """ACID SQLite WAL altyapısına sahip temel repository sınıfı."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._lock = threading.Lock()
        self._initialized = False

    def get_connection(self) -> sqlite3.Connection:
        """WAL modunda ve satır eşleştirmeli SQLite bağlantısı döner."""
        os.makedirs(os.path.dirname(self.db_path) or "data", exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn
