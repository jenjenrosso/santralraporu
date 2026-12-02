"""
EPİAŞ Artırımlı Güncelleme CLI Sarmalayıcısı.
Tek Gerçek Kaynak olarak `services.epias_service.sync_epias_recent_data()` fonksiyonunu çağırır.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.epias_service import logger, sync_epias_recent_data


def sync_recent() -> Dict[str, Any]:
    res = sync_epias_recent_data()
    logger.info("EPİAŞ artırımlı güncelleme sonucu: %s", res.get("message", ""))
    return res


if __name__ == "__main__":
    sync_recent()
