"""
RAM Tracker: hangi sayfa açıldığında süreç belleği ne kadar — teşhis amaçlı.
Sunucu başına tek proses varsayımıyla sayfa ilişkilendirmesi yaklaşıktır
(çok kullanıcılı anda değerler üst üste binebilir). Asla render'ı bozmaz.
"""
import os
import json
import time
import logging

logger = logging.getLogger(__name__)

try:
    from config.data_paths import oku_ortak as _dp_ortak
    RAM_LOG_FILE = str(_dp_ortak("ram_log.json"))
except Exception:
    RAM_LOG_FILE = os.path.join("data", "ram_log.json")
MAX_ROWS = 500
# P2: ram_log.json yazımı throttle'ı (sn). Env ile ayarlanabilir.
try:
    RAM_LOG_THROTTLE_SEC = float(os.getenv("RAM_LOG_THROTTLE_SEC", "5"))
except Exception:
    RAM_LOG_THROTTLE_SEC = 5.0
_LAST_RAM_LOG_TS = 0.0


def _current_rss_mb_ctypes():
    """Windows: ctypes GetProcessMemoryInfo (WorkingSetSize). Sıfır subprocess, harici bağımlılık yok."""
    try:
        import ctypes
        from ctypes import wintypes

        class _PMC(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        try:
            _psapi = ctypes.WinDLL("psapi", use_last_error=True)
            _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        except Exception:
            return None
        try:
            _psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_PMC),
                wintypes.DWORD,
            ]
            _psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        except Exception:
            pass
        _pmc = _PMC()
        _pmc.cb = ctypes.sizeof(_PMC)
        try:
            _ok = _psapi.GetProcessMemoryInfo(
                _k32.GetCurrentProcess(), ctypes.byref(_pmc), _pmc.cb
            )
        except Exception:
            return None
        if _ok:
            return round(float(_pmc.WorkingSetSize) / 1048576.0, 1)
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] _current_rss_mb_ctypes: %s", e)
    return None


def current_rss_mb():
    """Süreç RSS (MB). Windows'ta ctypes (sıfır subprocess), yoksa resource modülü. psutil'e gerek yok."""
    try:
        if os.name == 'nt':
            _v = _current_rss_mb_ctypes()
            if _v is not None:
                return _v
            return 0.0
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] current_rss_mb: %s", e)
    try:
        import resource
        return round(float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) / 1024.0, 1)
    except Exception:
        return 0.0


def log_page_ram(page, rss_before=None):
    """Sayfa render sonu bellek kaydeder. Throttle'lı + atomik yazım; hata verirse sessizce vazgeçer."""
    try:
        global _LAST_RAM_LOG_TS
        rss_after = current_rss_mb()
        entry = {
            "ts": time.strftime('%d.%m.%Y %H:%M:%S'),
            "page": str(page)[-80:],
            "rss_before_mb": rss_before,
            "rss_after_mb": rss_after,
        }
        _now = time.monotonic()
        if (_now - _LAST_RAM_LOG_TS) < max(0.0, RAM_LOG_THROTTLE_SEC):
            return entry
        try:
            from utils.file_lock import atomic_write_json
        except Exception:
            atomic_write_json = None
        rows = []
        if os.path.exists(RAM_LOG_FILE):
            try:
                with open(RAM_LOG_FILE, 'r', encoding='utf-8') as f:
                    rows = json.load(f)
                    if not isinstance(rows, list):
                        rows = []
            except Exception:
                rows = []
        rows.append(entry)
        rows = rows[-MAX_ROWS:]
        if atomic_write_json is not None:
            atomic_write_json(RAM_LOG_FILE, rows)
        else:
            tmp = RAM_LOG_FILE + ".tmp"
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(rows, f, ensure_ascii=False)
            os.replace(tmp, RAM_LOG_FILE)
        _LAST_RAM_LOG_TS = _now
        return entry
    except Exception as ex_log:
        logger.debug("RAM log atlandı: %s", ex_log)
        return None


def read_ram_log(limit=100):
    try:
        if not os.path.exists(RAM_LOG_FILE):
            return []
        with open(RAM_LOG_FILE, 'r', encoding='utf-8') as f:
            rows = json.load(f)
        return rows[-limit:] if isinstance(rows, list) else []
    except Exception:
        return []


def ram_summary():
    """Sayfa bazında tepe/ortalama/son RSS."""
    try:
        import pandas as pd
        rows = read_ram_log(limit=MAX_ROWS)
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(rows)
        g = df.groupby('page')['rss_after_mb']
        out = pd.DataFrame({
            'Kayıt': g.count(),
            'Tepe (MB)': g.max().round(1),
            'Ortalama (MB)': g.mean().round(1),
            'Son (MB)': g.last(),
        }).reset_index().rename(columns={'page': 'Sayfa'})
        return out.sort_values('Tepe (MB)', ascending=False).reset_index(drop=True)
    except Exception:
        return []


def clear_ram_log():
    try:
        if os.path.exists(RAM_LOG_FILE):
            os.remove(RAM_LOG_FILE)
        return True
    except Exception:
        return False
