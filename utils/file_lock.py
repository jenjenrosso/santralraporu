"""
Eşzamanlı Çok Kullanıcılı Dosya Yazım Koruması (Thread-Safe Atomic JSON I/O)
Windows Server / çok kullanıcılı Streamlit süreçlerinde lost-update ve tmp dosya çakışmasını önler.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from typing import Any, Dict

_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: Dict[str, threading.RLock] = {}


def get_path_lock(filepath: str) -> threading.RLock:
    norm = os.path.abspath(filepath)
    with _LOCKS_GUARD:
        lock = _PATH_LOCKS.get(norm)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[norm] = lock
        return lock


def atomic_write_json(filepath: str, data: Any, indent: int = 4) -> None:
    """Hedef JSON dosyasını thread kilidi altında benzersiz temp dosya + os.replace ile atomik yazar."""
    lock = get_path_lock(filepath)
    parent = os.path.dirname(os.path.abspath(filepath))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_file = f"{filepath}.tmp_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    with lock:
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=indent)
            os.replace(tmp_file, filepath)
        except Exception:
            if os.path.exists(tmp_file):
                try:
                    os.remove(tmp_file)
                except Exception:
                    pass
            raise
