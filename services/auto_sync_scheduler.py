"""
Tekil Arka Plan Otomatik Veri Senkronizasyon Tetikleyicisi (EPİAŞ + Open-Meteo)
Borusan EnBW Enerji — Santral İşletme Platformu

Çift Periyotlu Mimari:
- EPİAŞ Şeffaflık (`--only-epias`): Her saat başından belirli dakika sonra
  (varsayılan :15 -> 00:15, 01:15, ..., 13:15, 14:15, ...) çalışır.
- Open-Meteo ERA5 (`--only-meteo`): Varsayılan 6 saatte bir çalışır.

Mimari Güvenceler (4 GB RAM / Windows Server 2016):
- @st.cache_resource + modül kilidi ile süreç başına YALNIZCA 1 daemon thread başlatılır.
- Ağır veri çekme işini Streamlit içinde değil, ayrı kısa ömürlü alt-süreçlerde
  (scripts/sync_external_data.py) sırayla çalıştırır; iş bitince RAM OS'e iade edilir.
- Hem lokalde hem sunucuda varsayılan olarak aktiftir (AUTO_SYNC_ENABLED=false ile kapatılabilir).
"""
from __future__ import annotations

import datetime
import json
import logging
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from infrastructure.cache import safe_cache_resource

logger = logging.getLogger("AutoSyncScheduler")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SYNC_SCRIPT = PROJECT_ROOT / "scripts" / "sync_external_data.py"
STATUS_FILE = PROJECT_ROOT / "data" / "ortak" / "last_sync_status.json"
LOCK_FILE = PROJECT_ROOT / "data" / "ortak" / ".auto_sync.lock"

_START_LOCK = threading.Lock()
_SCHEDULER_THREAD: Optional[threading.Thread] = None
_FAILURE_BACKOFF_SECONDS = 900.0  # Hata durumunda 15 dk bekleme (API spam koruması)


def is_auto_sync_enabled() -> bool:
    """Hem lokalde hem sunucuda varsayılan olarak aktiftir.
    Yalnızca AUTO_SYNC_ENABLED=false/0/no verildiğinde kapatılır."""
    explicit = os.environ.get("AUTO_SYNC_ENABLED", "").strip().lower()
    if explicit in ("0", "false", "no"):
        return False
    return True


def get_epias_sync_minute() -> int:
    """EPİAŞ saatlik senkronizasyonunun çalışacağı dakika (varsayılan :15)."""
    raw = os.environ.get("AUTO_SYNC_EPIAS_MINUTE", "15").strip()
    try:
        minute = int(raw)
    except ValueError:
        minute = 15
    return max(0, min(59, minute))


def get_meteo_interval_seconds() -> float:
    """Open-Meteo senkronizasyon aralığı (saniye, varsayılan 24 saat — günde 1 kez)."""
    raw = (
        os.environ.get("AUTO_SYNC_METEO_INTERVAL_HOURS", "").strip()
        or os.environ.get("AUTO_SYNC_INTERVAL_HOURS", "24").strip()
    )
    try:
        hours = max(1.0, float(raw))
    except ValueError:
        hours = 24.0
    return hours * 3600.0


def get_sync_interval_seconds() -> float:
    """Geriye dönük uyumluluk için Open-Meteo periyodunu (saniye) döner."""
    return get_meteo_interval_seconds()


def _read_status_json() -> Dict[str, Any]:
    if not STATUS_FILE.exists():
        return {}
    try:
        data = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _read_last_source_sync_dt(source: str) -> Optional[datetime.datetime]:
    """data/ortak/last_sync_status.json içinden belirli kaynak ('epias' | 'open_meteo') için
    son tamamlanma zamanını okur."""
    data = _read_status_json()
    if not data:
        return None

    ts_raw = data.get(f"{source}_finished_at") or data.get(f"{source}_started_at")
    if not ts_raw and source in data:
        ts_raw = data.get("finished_at") or data.get("started_at")
    if not ts_raw:
        return None
    try:
        return datetime.datetime.fromisoformat(str(ts_raw))
    except Exception:
        return None


def record_source_sync_timestamp(source: str, payload: Optional[Dict[str, Any]] = None) -> None:
    """Manuel buton gibi dış tetiklemelerden sonra ilgili kaynağın son çalışma zamanını
    mevcut durum dosyasındaki diğer alanları koruyarak atomik günceller."""
    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    status = _read_status_json()
    status[f"{source}_finished_at"] = now_iso
    status["finished_at"] = now_iso
    if payload is not None:
        status[source] = payload
    try:
        from utils.file_lock import atomic_write_json
        atomic_write_json(str(STATUS_FILE), status)
    except Exception:
        try:
            STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
            STATUS_FILE.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass


def get_next_epias_sync_time(now: Optional[datetime.datetime] = None) -> datetime.datetime:
    """Bir sonraki saatlik :15 (veya AUTO_SYNC_EPIAS_MINUTE) EPİAŞ çalışma zamanını döner."""
    now_dt = now or datetime.datetime.now()
    target_min = get_epias_sync_minute()
    candidate = now_dt.replace(minute=target_min, second=0, microsecond=0)
    if candidate <= now_dt:
        candidate = candidate + datetime.timedelta(hours=1)
    return candidate


def get_latest_epias_slot_time(now: Optional[datetime.datetime] = None) -> datetime.datetime:
    """İçinde bulunduğumuz saatin en son geçmiş :15 slotunu döner."""
    return get_next_epias_sync_time(now) - datetime.timedelta(hours=1)


def get_next_meteo_sync_time(now: Optional[datetime.datetime] = None) -> datetime.datetime:
    """Bir sonraki Open-Meteo çalışma zamanını (varsayılan 24 saatlik periyot) döner."""
    now_dt = now or datetime.datetime.now()
    interval_sec = get_meteo_interval_seconds()
    last_dt = _read_last_source_sync_dt("open_meteo")
    if last_dt is None:
        return now_dt
    candidate = last_dt + datetime.timedelta(seconds=interval_sec)
    return candidate if candidate > now_dt else now_dt


def format_remaining_duration_tr(seconds: float) -> str:
    """Kalan süreyi Türkçe okunaklı formata çevirir (örn. '48 dk', '1 saat', '5 saat 12 dk')."""
    total_min = max(1, int(math.ceil(max(0.0, seconds) / 60.0)))
    hours, mins = divmod(total_min, 60)
    if hours > 0 and mins > 0:
        return f"{hours} saat {mins} dk"
    if hours > 0:
        return f"{hours} saat"
    return f"{mins} dk"


def is_sync_subprocess_running() -> bool:
    """Aktif (stale olmayan) senkronizasyon kilidi var mı kontrol eder."""
    try:
        if LOCK_FILE.exists():
            age = time.time() - LOCK_FILE.stat().st_mtime
            return 0 <= age < 900
    except Exception:
        pass
    return False


def get_next_epias_sync_info(now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """EPİAŞ ekranında gösterilecek sonraki otomatik güncelleme geri sayım bilgisini üretir."""
    now_dt = now or datetime.datetime.now()
    enabled = is_auto_sync_enabled()
    running = is_sync_subprocess_running()
    next_dt = get_next_epias_sync_time(now_dt)
    remaining_sec = max(0.0, (next_dt - now_dt).total_seconds())
    remaining_txt = format_remaining_duration_tr(remaining_sec)
    next_hhmm = next_dt.strftime("%H:%M")

    last_dt = _read_last_source_sync_dt("epias")
    last_check_prefix = ""
    if last_dt is not None:
        status_data = _read_status_json()
        ep_ok = (status_data.get("epias") or {}).get("ok", True) if isinstance(status_data.get("epias"), dict) else True
        last_hhmm = last_dt.strftime("%H:%M")
        if ep_ok:
            last_check_prefix = f"✅ Son kontrol: **{last_hhmm}** (EPİAŞ T-1 güncel) · "
        else:
            last_check_prefix = f"⚠️ Son kontrol: **{last_hhmm}** (tekrar denenecek) · "

    if not enabled:
        caption = f"{last_check_prefix}⏸️ Otomatik güncelleme kapalı"
    elif running:
        caption = f"{last_check_prefix}🔄 Veriler şu an arka planda güncelleniyor..."
    else:
        caption = f"{last_check_prefix}🔄 **{remaining_txt}** sonra (**{next_hhmm}**) kontrol edilecek"

    return {
        "enabled": enabled,
        "running": running,
        "next_run_at": next_dt if enabled else None,
        "next_run_hhmm": next_hhmm,
        "remaining_seconds": remaining_sec,
        "remaining_text": remaining_txt,
        "caption_text": caption,
    }


def get_next_meteo_sync_info(now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """Open-Meteo günlük otomatik güncelleme geri sayım bilgisini üretir."""
    now_dt = now or datetime.datetime.now()
    enabled = is_auto_sync_enabled()
    next_dt = get_next_meteo_sync_time(now_dt)
    remaining_sec = max(0.0, (next_dt - now_dt).total_seconds())
    remaining_txt = format_remaining_duration_tr(remaining_sec)
    next_hhmm = next_dt.strftime("%H:%M")

    if not enabled:
        caption = "⏸️ Otomatik meteoroloji güncellemesi kapalı"
    elif remaining_sec <= 60:
        caption = "🌤️ Meteoroloji verileri birazdan güncellenecektir"
    else:
        caption = f"🌤️ Meteoroloji verileri **{remaining_txt}** sonra (**{next_hhmm}**) güncellenecektir"

    return {
        "enabled": enabled,
        "next_run_at": next_dt if enabled else None,
        "next_run_hhmm": next_hhmm,
        "remaining_seconds": remaining_sec,
        "remaining_text": remaining_txt,
        "caption_text": caption,
    }


def _run_sync_subprocess(extra_args: Optional[List[str]] = None) -> bool:
    """sync_external_data.py betiğini ayrı, penceresiz bir alt-süreç olarak tekil çalıştırır."""
    if not SYNC_SCRIPT.exists():
        logger.warning("AutoSync betiği bulunamadı: %s", SYNC_SCRIPT)
        return False

    try:
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        if LOCK_FILE.exists():
            age = time.time() - LOCK_FILE.stat().st_mtime
            if age < 900:
                logger.info("AutoSync zaten başka bir süreçte çalışıyor, atlandı.")
                return False
        LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:
        pass

    cmd = [sys.executable, str(SYNC_SCRIPT)] + (extra_args or [])
    try:
        kwargs: Dict[str, Any] = {
            "cwd": str(PROJECT_ROOT),
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        proc = subprocess.Popen(cmd, **kwargs)
        try:
            rc = proc.wait(timeout=900)
            logger.info("AutoSync alt-süreci tamamlandı (cmd=%s, exit=%s).", extra_args, rc)
            return rc == 0
        except subprocess.TimeoutExpired:
            proc.kill()
            logger.warning("AutoSync alt-süreci zaman aşımına (900s) uğradı ve sonlandırıldı.")
            return False
    except Exception as exc:
        logger.error("AutoSync alt-süreci başlatılamadı: %s", exc)
        return False
    finally:
        try:
            if LOCK_FILE.exists():
                LOCK_FILE.unlink()
        except Exception:
            pass


def _maybe_capture_backup_snapshot(now_dt: Optional[datetime.datetime] = None) -> Optional[Dict[str, Any]]:
    """Harici snapshot daemon ölüyse 09:30 slotu için yedek çekimi tetikler.

    `forecast_snapshot_service.get_snapshot_capture_gate` ile aynı cooldown/backoff
    (10→30→60 dk) ve günlük retry limiti (3 telafi) kapısı paylaşılır; limit dolunca
    veya bekleme süresi dolmadan capture çağrılmaz.
    """
    try:
        from services.forecast_snapshot_service import (
            SNAPSHOT_SLOT_HOUR,
            SNAPSHOT_SLOT_LABEL,
            SNAPSHOT_SLOT_MINUTE,
            capture_all_plants_snapshot,
            get_snapshot_capture_gate,
            is_snapshot_daemon_alive,
        )
        from repositories.forecast_snapshot_repo import has_snapshot_run

        if is_snapshot_daemon_alive(max_age_seconds=240):
            return None
        now_snap = now_dt or datetime.datetime.now()
        today_slot_dt = now_snap.replace(
            hour=SNAPSHOT_SLOT_HOUR, minute=SNAPSHOT_SLOT_MINUTE, second=0, microsecond=0
        )
        if now_snap < today_slot_dt:
            return None
        s_date = now_snap.strftime("%Y-%m-%d")
        if has_snapshot_run(s_date, SNAPSHOT_SLOT_LABEL):
            return None
        gate = get_snapshot_capture_gate(s_date, SNAPSHOT_SLOT_LABEL)
        if not gate.get("allowed"):
            logger.debug(
                "Yedek snapshot ertelendi (%s %s): reason=%s attempts=%s retry_after=%.0fs",
                s_date,
                SNAPSHOT_SLOT_LABEL,
                gate.get("reason"),
                gate.get("attempts"),
                float(gate.get("retry_after_sec") or 0.0),
            )
            return {"skipped": True, "reason": gate.get("reason"), "run_date": s_date, "run_slot": SNAPSHOT_SLOT_LABEL}
        return capture_all_plants_snapshot(
            slot_date=s_date,
            slot_label=SNAPSHOT_SLOT_LABEL,
            slot_dt=today_slot_dt,
        )
    except Exception as ex_snap:
        logger.debug("Snapshot yedek kontrolü atlandı: %s", ex_snap)
        return None


def _scheduler_loop() -> None:
    # Uygulama ilk açılışını bloklamamak için 25 sn bekle
    time.sleep(25.0)
    last_epias_attempt: Optional[float] = None
    last_meteo_attempt: Optional[float] = None

    while True:
        try:
            now_dt = datetime.datetime.now()
            now_mono = time.monotonic()

            # 1) EPİAŞ Şeffaflık — Saatlik :15 (12:15, 13:15, 14:15, ...)
            latest_epias_slot = get_latest_epias_slot_time(now_dt)
            last_epias_dt = _read_last_source_sync_dt("epias")
            epias_due = (last_epias_dt is None) or (last_epias_dt < latest_epias_slot)
            epias_backoff_ok = (last_epias_attempt is None) or (now_mono - last_epias_attempt >= _FAILURE_BACKOFF_SECONDS)
            if epias_due and epias_backoff_ok:
                logger.info(
                    "AutoSync [EPİAŞ] zamanı geldi (slot=%s, son=%s). Başlatılıyor...",
                    latest_epias_slot.strftime("%H:%M"),
                    last_epias_dt.isoformat(timespec="seconds") if last_epias_dt else "yok",
                )
                last_epias_attempt = now_mono
                _run_sync_subprocess(["--only-epias"])

            # 2) Open-Meteo — günlük periyot (varsayılan 24 saat; günde 1 kez 09:30 çekimi)
            now_dt = datetime.datetime.now()
            now_mono = time.monotonic()
            meteo_interval = get_meteo_interval_seconds()
            last_meteo_dt = _read_last_source_sync_dt("open_meteo")
            meteo_elapsed = (
                (now_dt - last_meteo_dt).total_seconds() if last_meteo_dt is not None else None
            )
            meteo_due = (meteo_elapsed is None) or (meteo_elapsed >= meteo_interval)
            meteo_backoff_ok = (last_meteo_attempt is None) or (now_mono - last_meteo_attempt >= _FAILURE_BACKOFF_SECONDS)
            if meteo_due and meteo_backoff_ok:
                logger.info(
                    "AutoSync [Open-Meteo] zamanı geldi (son=%s). Başlatılıyor...",
                    last_meteo_dt.isoformat(timespec="seconds") if last_meteo_dt else "yok",
                )
                last_meteo_attempt = now_mono
                _run_sync_subprocess(["--only-meteo"])

            # 2b) Yedek Güvenlik: Harici snapshot daemon çalışmıyorsa ve now >= bugün 09:30 ise
            #     bugünün 09:30 slotu henüz OK değilse tek çekimi tetikle (09:30 öncesi geçmiş güne çekim yok).
            #     Aynı backoff (10→30→60 dk) ve günlük retry limiti kapısı burada da geçerlidir.
            _maybe_capture_backup_snapshot()

            # 3) Bir sonraki tetiklemeye kadar uyuma süresini hesapla
            now_dt = datetime.datetime.now()
            epias_wait = (get_next_epias_sync_time(now_dt) - now_dt).total_seconds() + 1.0
            last_meteo_dt = _read_last_source_sync_dt("open_meteo")
            if last_meteo_dt is None:
                meteo_wait = _FAILURE_BACKOFF_SECONDS
            else:
                meteo_rem = meteo_interval - max(0.0, (now_dt - last_meteo_dt).total_seconds())
                meteo_wait = max(60.0, meteo_rem)

            next_wait = min(epias_wait, meteo_wait)
            sleep_sec = max(2.0, min(next_wait, 300.0))
        except Exception as exc:
            logger.debug("AutoSync döngü hatası: %s", exc)
            sleep_sec = 300.0

        time.sleep(sleep_sec)


@safe_cache_resource(show_spinner=False)
def _init_singleton_scheduler() -> bool:
    global _SCHEDULER_THREAD
    if not is_auto_sync_enabled():
        return False
    with _START_LOCK:
        if _SCHEDULER_THREAD is not None and _SCHEDULER_THREAD.is_alive():
            return True
        t = threading.Thread(
            target=_scheduler_loop,
            name="SantralRaporu_AutoSync",
            daemon=True,
        )
        t.start()
        _SCHEDULER_THREAD = t
        logger.info(
            "AutoSync tekil zamanlayıcısı başlatıldı (EPİAŞ: saatlik :%02d, Open-Meteo: %.1f saat).",
            get_epias_sync_minute(),
            get_meteo_interval_seconds() / 3600.0,
        )
        return True


def ensure_auto_sync_scheduler_started() -> bool:
    """app.py başlangıcından çağrılır; tekil arka plan zamanlayıcısını güvenle başlatır."""
    try:
        return bool(_init_singleton_scheduler())
    except Exception as exc:
        logger.debug("AutoSync başlatma atlandı: %s", exc)
        return False
