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


def current_rss_mb():
    """Süreç RSS (MB). Windows'ta tasklist, yoksa resource modülü. psutil'e gerek yok."""
    try:
        import os
        import subprocess
        out = subprocess.check_output(
            ['tasklist', '/FI', 'PID eq %d' % os.getpid(), '/FO', 'CSV', '/NH'],
            stderr=subprocess.DEVNULL, timeout=8,
            creationflags=0x08000000 if os.name == 'nt' else 0,
        ).decode('utf-8', errors='replace')
        for line in out.splitlines():
            parts = [p.strip().strip('"') for p in line.split('","')]
            if len(parts) >= 5 and parts[1].isdigit() and int(parts[1]) == os.getpid():
                num, unit = parts[4].rsplit(' ', 1)
                val = float(num.replace('.', '').replace(',', '.'))
                mult = {'K': 1.0 / 1024.0, 'M': 1.0, 'G': 1024.0}.get(unit.strip().upper(), 1.0 / 1024.0)
                return round(val * mult, 1)
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] current_rss_mb: %s", e)
    try:
        import resource
        return round(float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) / 1024.0, 1)
    except Exception:
        return 0.0


def log_page_ram(page, rss_before=None):
    """Sayfa render sonu bellek kaydeder. Hata verirse sessizce vazgeçer."""
    try:
        rss_after = current_rss_mb()
        entry = {
            "ts": time.strftime('%d.%m.%Y %H:%M:%S'),
            "page": str(page)[-80:],
            "rss_before_mb": rss_before,
            "rss_after_mb": rss_after,
        }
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
        tmp = RAM_LOG_FILE + ".tmp"
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(rows, f, ensure_ascii=False)
        os.replace(tmp, RAM_LOG_FILE)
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
