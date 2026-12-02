"""
Database Infrastructure Module (SQLite WAL)
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Generator
from config.settings import settings

_db_lock = threading.Lock()

def get_sqlite_connection(db_path: str = None) -> sqlite3.Connection:
    """WAL modunda, optimize edilmiş ve satır eşleştirmeli SQLite bağlantısı döner."""
    path = db_path or str(settings.sqlite_db_path)
    os.makedirs(os.path.dirname(path) or "data", exist_ok=True)
    conn = sqlite3.connect(path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn

@contextmanager
def db_transaction(db_path: str = None) -> Generator[sqlite3.Connection, None, None]:
    """İşlem güvenliği (transaction) sağlayan context manager."""
    conn = get_sqlite_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
