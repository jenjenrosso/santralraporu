"""
services/config_guard.py — Config ve kritik girdi dosyaları için otomatik
yedek + değişiklik günlüğü + tek tıkla geri yükleme.

Tasarım notları (neden böyle):
- İzleme DOSYA katmanındadır: uygulamadan, ajanlardan veya insandan gelen
  her değişikliği yakalar (uygulama-içi kanca tek başına yetmezdi).
- Yedekleme ANLIK değildir; zamanlayıcı her döngüde damga karşılaştırır,
  değişeni kopyalar. Maliyet: birkaç stat() çağrısı.
- Asla exception yükseltmez (bekçi, ana işleri bozamaz).
- Geri yükleme atomiktir (tmp+replace); işlem günlüğe "restore" olarak düşer.
"""

import os
import re
import json
import shutil
import hashlib
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

try:
    from config.data_paths import ORTAK_DIR as _dp_ortak_dir, CONFIG_HISTORY_DIR as _dp_hist
    DATA_DIR = str(_dp_ortak_dir)
    HISTORY_DIR = str(_dp_hist)
except Exception:
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
    HISTORY_DIR = os.path.join(DATA_DIR, "_config_history")
STATE_FILE = os.path.join(DATA_DIR, "config_guard_state.json")
CHANGE_LOG = os.path.join(DATA_DIR, "config_change_log.jsonl")

# İzlenen dosyalar: (dosya adı, tür). Türetilmiş kütükler (scada/event parquet)
# bilerek YOK — onlar büyük ve kendi yedek düzenleri var.
WATCH_FILES = [
    "plants.json",
    "turbine_metadata.json",
    "pc_mapping.parquet",
    "power_curves.parquet",
    "curtailment_intervals.parquet",
    "teams_config.json",
]

KEEP_PER_FILE = 20


def _now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _stamp():
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _sig(path):
    """Dosya kimliği: (mtime_ns, boyut). Yoksa None."""
    try:
        st = os.stat(path)
        return [st.st_mtime_ns, st.st_size]
    except OSError:
        return None


def _sha_short(path, limit_mb=8):
    """Küçük dosyalar için içerik karması (büyüklerde atlanır)."""
    try:
        if os.path.getsize(path) > limit_mb * 1024 * 1024:
            return None
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()[:12]
    except OSError:
        return None


def _load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            st = json.load(f)
            return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, STATE_FILE)
    except OSError as e:
        logger.debug("Bekçi durum dosyası yazılamadı: %s", e)


def _append_log(entry):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(CHANGE_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as e:
        logger.debug("Bekçi günlüğü yazılamadı: %s", e)


def _history_name(filename, stamp=None):
    stem, ext = os.path.splitext(filename)
    return f"{stem}_{stamp or _stamp()}{ext}"


def _unique_backup_name(filename):
    """Aynı saniyede çakışmayı önler (-2, -3 sonekiyle tekilleştirir)."""
    stem, ext = os.path.splitext(filename)
    base = f"{stem}_{_stamp()}"
    cand = base + ext
    i = 2
    while os.path.exists(os.path.join(HISTORY_DIR, cand)):
        cand = f"{base}-{i}{ext}"
        i += 1
    return cand


def _prune(filename):
    """Dosya başına son KEEP_PER_FILE yedeği tutar."""
    try:
        stem, ext = os.path.splitext(filename)
        items = sorted(
            n for n in os.listdir(HISTORY_DIR)
            if n.startswith(stem + "_") and n.endswith(ext)
        )
        for old in items[:-KEEP_PER_FILE]:
            try:
                os.remove(os.path.join(HISTORY_DIR, old))
            except OSError:
                pass
    except OSError:
        pass


def _json_diff_summary(old_path, new_path, max_items=8):
    """İki JSON arasında insan cümlesi fark özeti (plants.json'a özel derinlik)."""
    notes = []
    try:
        with open(old_path, "r", encoding="utf-8") as f:
            old = json.load(f)
        with open(new_path, "r", encoding="utf-8") as f:
            new = json.load(f)
    except (OSError, ValueError):
        return ["(içerik okunamadı)"]
    if not isinstance(old, dict) or not isinstance(new, dict):
        return ["(yapı sözlük değil)"]
    for k in sorted(set(new) - set(old)):
        notes.append(f"+{k} eklendi")
    for k in sorted(set(old) - set(new)):
        n = len(old[k].get("turbines", [])) if isinstance(old[k], dict) else "?"
        notes.append(f"-{k} silindi ({n} türbinli kayıt)")
    for k in sorted(set(old) & set(new)):
        if old[k] == new[k]:
            continue
        notes.append(f"~{k} değişti")
        if len(notes) >= max_items:
            break
    return notes or ["(değer farkı)"]


def snapshot_configs(reason="daemon"):
    """Değişen izlenen dosyaları yedekler + günlüğe yazar. Olay listesi döndürür."""
    events = []
    try:
        os.makedirs(HISTORY_DIR, exist_ok=True)
    except OSError as e:
        logger.debug("Bekçi dizini açılamadı: %s", e)
        return events
    state = _load_state()
    for filename in WATCH_FILES:
        try:
            live = os.path.join(DATA_DIR, filename)
            sig = _sig(live)
            prev = state.get(filename)
            if sig == prev:
                continue
            stamp = _stamp()
            if sig is None:
                entry = {"ts": _now_str(), "file": filename, "event": "silindi",
                         "reason": reason, "backup": None, "detail": "dosya yok"}
            else:
                bname = _unique_backup_name(filename)
                shutil.copy2(live, os.path.join(HISTORY_DIR, bname))
                _prune(filename)
                detail = None
                if prev is None:
                    detail = "yeni dosya"
                elif filename.endswith(".json"):
                    # Fark için bir önceki yedeği bul
                    stem, ext = os.path.splitext(filename)
                    olds = sorted(n for n in os.listdir(HISTORY_DIR)
                                  if n.startswith(stem + "_") and n.endswith(ext) and n != bname)
                    if olds:
                        detail = "; ".join(_json_diff_summary(
                            os.path.join(HISTORY_DIR, olds[-1]), live))
                entry = {"ts": _now_str(), "file": filename, "event": "değişti",
                         "reason": reason, "backup": bname,
                         "detail": detail or f"boyut={sig[1]}",
                         "sha": _sha_short(live)}
            _append_log(entry)
            state[filename] = sig
            events.append(f"{filename}: {entry['event']}"
                          + (f" ({entry.get('detail')})" if entry.get("detail") else ""))
        except Exception as e:
            logger.debug("Bekçi %s atlandı: %s", filename, e)
    _save_state(state)
    return events


def read_change_log(limit=50):
    """Günlük kayıtlarını yeniden eskiye sıralı döndürür."""
    rows = []
    try:
        with open(CHANGE_LOG, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    rows.reverse()
    return rows[:limit]


def list_backups(filename):
    """Belirli dosyanın yedeklerini yeniden eskiye sıralı döndürür (zamana göre)."""
    try:
        stem, ext = os.path.splitext(filename)
        with_mtime = []
        for n in os.listdir(HISTORY_DIR):
            if n.startswith(stem + "_") and n.endswith(ext):
                try:
                    with_mtime.append((os.stat(os.path.join(HISTORY_DIR, n)).st_mtime_ns, n))
                except OSError:
                    continue
        with_mtime.sort(reverse=True)
        return [n for _, n in with_mtime]
    except OSError:
        return []


def restore_config(filename, backup_name):
    """Yedekten canlı dosyaya atomik geri yükleme + günlük kaydı."""
    if not re.fullmatch(r"[A-Za-z0-9_\-\.]+", backup_name or ""):
        return False, "Geçersiz yedek adı."
    if os.path.basename(backup_name) != backup_name:
        return False, "Geçersiz yedek adı."
    if backup_name not in list_backups(os.path.basename(filename)):
        return False, "Yedek seçili dosyaya ait değil."
    src = os.path.join(HISTORY_DIR, backup_name)
    dst = os.path.join(DATA_DIR, os.path.basename(filename))
    if not os.path.exists(src):
        return False, "Yedek bulunamadı."
    try:
        tmp = dst + ".restore.tmp"
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        state = _load_state()
        state[os.path.basename(filename)] = _sig(dst)
        _save_state(state)
        _append_log({"ts": _now_str(), "file": os.path.basename(filename),
                     "event": "geri-yüklendi", "reason": "admin-panel",
                     "backup": backup_name, "detail": f"{backup_name} dosyasından"})
        return True, f"{filename} ← {backup_name} geri yüklendi."
    except OSError as e:
        return False, f"Geri yükleme hatası: {e}"
