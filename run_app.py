"""
Tek Çatı Sunucu Başlatıcısı (Streamlit + 4 Saatlik Tahmin Snapshot Daemon)
========================================================================
Sunucu açılışında / auto-restart sonrasında Windows Task Scheduler gerektirmeden:
1. Kimsenin tarayıcı açmasını beklemeden `services.forecast_snapshot_service --daemon`
   sürecini hemen başlatır (00:00, 04:00, 08:00, 12:00, 16:00, 20:00).
2. Aynı anda Streamlit uygulamasını `0.0.0.0:8501` üzerinde ayağa kaldırır.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent

_HEALTH_STARTUP_GRACE_SEC = 90.0
_HEALTH_CHECK_INTERVAL_SEC = 60.0
_HEALTH_TIMEOUT_SEC = 5.0
_HEALTH_MAX_STRIKES = 3
_RESTART_BACKOFF_NORMAL_SEC = 5.0
_RESTART_BACKOFF_RAPID_SEC = 30.0
_RAPID_WINDOW_SEC = 300.0
_RAPID_RESTART_LIMIT = 5
_SNAPSHOT_MAX_RAPID_RESTARTS = 10  # 5 dk içinde bu kadar çökmede yeniden başlatmayı durdur


def _check_streamlit_health(port: int, timeout: float = _HEALTH_TIMEOUT_SEC) -> bool:
    """Yerel Streamlit `/_stcore/health` ucunu proxy olmadan kontrol eder."""
    url = f"http://127.0.0.1:{int(port)}/_stcore/health"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            return int(getattr(resp, "status", 0) or resp.getcode() or 0) == 200
    except Exception:
        return False


def _terminate_proc(proc, grace_sec: float = 5.0) -> None:
    """Sureci once nazikce durdurur, cikmazsa zorla sonlandirir."""
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=grace_sec)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=3.0)
        except Exception:
            pass


def _compute_restart_delay(restart_timestamps: list[float], now: float) -> float:
    """Son 5 dakikada cok sik yeniden baslatma varsa backoff uygular."""
    recent = [t for t in restart_timestamps if (now - t) <= _RAPID_WINDOW_SEC]
    restart_timestamps[:] = recent
    return _RESTART_BACKOFF_RAPID_SEC if len(recent) >= _RAPID_RESTART_LIMIT else _RESTART_BACKOFF_NORMAL_SEC


def _plan_snapshot_restart(
    snap_restart_times: list[float],
    now: float,
) -> tuple[bool, float, int]:
    """Snapshot daemon için backoff + ust sinir plani dondurur.

    Streamlit ile ayni 5 dk / 5 restart hizli pencere backoff'u (5 sn -> 30 sn)
    uygulanir; 5 dakikada `_SNAPSHOT_MAX_RAPID_RESTARTS` cokme olursa yeniden
    baslatma tamamen durdurulur. Doner: (yeniden_baslatilsin_mi, gecikme_sn, recent_sayi).
    """
    recent = [t for t in snap_restart_times if (now - t) <= _RAPID_WINDOW_SEC]
    snap_restart_times[:] = recent
    if len(recent) >= _SNAPSHOT_MAX_RAPID_RESTARTS:
        return False, 0.0, len(recent)
    delay = _compute_restart_delay(snap_restart_times, now)
    return True, delay, len(recent)


def _should_kill_unhealthy(
    now: float,
    started_at: float,
    last_check_at: float,
    strikes: int,
    health_fn,
) -> tuple[bool, float, int]:
    """Baslangic toleransi sonrasi periyodik saglik kontrolu yapar.

    Doner: (kill_and_restart, new_last_check_at, new_strikes)
    """
    if (now - started_at) < _HEALTH_STARTUP_GRACE_SEC:
        return False, last_check_at, strikes
    if (now - last_check_at) < _HEALTH_CHECK_INTERVAL_SEC:
        return False, last_check_at, strikes
    if health_fn():
        return False, now, 0
    new_strikes = strikes + 1
    return (new_strikes >= _HEALTH_MAX_STRIKES), now, new_strikes


def main() -> None:
    os.chdir(PROJECT_ROOT)
    # Sunucuda coklu Python sureclerinin OpenBLAS sanal bellek havuzunu sisirmesini onle
    for _env_k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ.setdefault(_env_k, "1")
    try:
        from services.auto_sync_scheduler import ensure_auto_sync_scheduler_started

        if ensure_auto_sync_scheduler_started():
            print("[run_app] AutoSync (EPİAŞ + Open-Meteo) zamanlayıcısı başlatıldı.")
    except Exception as ex_as:
        print(f"[run_app] AutoSync başlatılamadı: {ex_as}")

    snapshot_cmd = [sys.executable, "-m", "services.forecast_snapshot_service", "--daemon"]
    prewarm_cmd = [sys.executable, "-m", "services.cache_prewarm_service"]
    st_port_str = os.environ.get("STREAMLIT_SERVER_PORT", "8501")
    st_port = int(st_port_str)
    streamlit_cmd = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        "app.py",
        "--server.address",
        os.environ.get("STREAMLIT_SERVER_ADDRESS", "0.0.0.0"),
        "--server.port",
        st_port_str,
        "--server.headless",
        "true",
    ]

    kwargs = {"cwd": str(PROJECT_ROOT)}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    snap_proc = subprocess.Popen(snapshot_cmd, **kwargs)
    prewarm_proc = subprocess.Popen(prewarm_cmd, **kwargs) if "--prewarm" in sys.argv else None
    st_proc = subprocess.Popen(streamlit_cmd, cwd=str(PROJECT_ROOT))
    st_started_at = time.monotonic()
    last_health_check = st_started_at
    unhealthy_strikes = 0
    st_restart_times: list[float] = []
    snap_restart_times: list[float] = []
    snap_restart_disabled = False
    _pw_pid = prewarm_proc.pid if prewarm_proc is not None else "off"
    print(f"[run_app] Snapshot PID={snap_proc.pid} | PreWarm={_pw_pid} | Streamlit PID={st_proc.pid}", flush=True)

    def _shutdown(*_args):
        for p in (st_proc, snap_proc, prewarm_proc):
            _terminate_proc(p)
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _shutdown)

    try:
        while True:
            if snap_proc is not None and snap_proc.poll() is not None:
                snap_rc = snap_proc.returncode
                if snap_rc == 0:
                    print(
                        "[run_app] Snapshot daemon temiz çıkış yaptı (rc=0; tek-örnek kilidi aktif olabilir) — yeniden başlatılmayacak.",
                        flush=True,
                    )
                    snap_proc = None
                else:
                    now_snap = time.monotonic()
                    should_restart, snap_delay, snap_recent = _plan_snapshot_restart(
                        snap_restart_times, now_snap
                    )
                    if not should_restart or snap_restart_disabled:
                        snap_restart_disabled = True
                        print(
                            f"[run_app] Snapshot daemon sonlandı (rc={snap_rc}); 5 dk içinde "
                            f"{snap_recent} hızlı çökme — otomatik yeniden başlatma durduruldu! "
                            f"Lütfen services/forecast_snapshot_service.log dosyasını kontrol edin.",
                            flush=True,
                        )
                        snap_proc = None
                    else:
                        snap_restart_times.append(now_snap)
                        print(
                            f"[run_app] Snapshot daemon sonlandı (rc={snap_rc}); "
                            f"{snap_delay:.0f} sn sonra yeniden başlatılıyor...",
                            flush=True,
                        )
                        time.sleep(snap_delay)
                        snap_proc = subprocess.Popen(snapshot_cmd, **kwargs)
                        print(f"[run_app] Snapshot daemon yeniden başlatıldı PID={snap_proc.pid}", flush=True)

            now = time.monotonic()
            if st_proc.poll() is not None:
                rc = st_proc.returncode
                delay = _compute_restart_delay(st_restart_times, now)
                st_restart_times.append(now)
                print(
                    f"[run_app] Streamlit sonlandı (rc={rc}); {delay:.0f} sn sonra yeniden başlatılıyor...",
                    flush=True,
                )
                time.sleep(delay)
                st_proc = subprocess.Popen(streamlit_cmd, cwd=str(PROJECT_ROOT))
                st_started_at = time.monotonic()
                last_health_check = st_started_at
                unhealthy_strikes = 0
                print(f"[run_app] Streamlit yeniden başlatıldı PID={st_proc.pid}", flush=True)
            else:
                prev_strikes = unhealthy_strikes
                should_kill, last_health_check, unhealthy_strikes = _should_kill_unhealthy(
                    now=now,
                    started_at=st_started_at,
                    last_check_at=last_health_check,
                    strikes=unhealthy_strikes,
                    health_fn=lambda: _check_streamlit_health(st_port),
                )
                if unhealthy_strikes > prev_strikes:
                    print(
                        f"[run_app] Streamlit sağlık kontrolü başarısız ({unhealthy_strikes}/{_HEALTH_MAX_STRIKES})",
                        flush=True,
                    )
                if should_kill:
                    delay = _compute_restart_delay(st_restart_times, now)
                    st_restart_times.append(now)
                    print(
                        f"[run_app] Streamlit donmuş görünüyor (PID={st_proc.pid}); kapatılıp {delay:.0f} sn sonra yeniden başlatılıyor...",
                        flush=True,
                    )
                    _terminate_proc(st_proc)
                    time.sleep(delay)
                    st_proc = subprocess.Popen(streamlit_cmd, cwd=str(PROJECT_ROOT))
                    st_started_at = time.monotonic()
                    last_health_check = st_started_at
                    unhealthy_strikes = 0
                    print(f"[run_app] Streamlit temiz yeniden başlatıldı PID={st_proc.pid}", flush=True)
            time.sleep(10)
    except KeyboardInterrupt:
        _shutdown()


if __name__ == "__main__":
    main()
