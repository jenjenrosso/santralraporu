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
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent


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
    streamlit_cmd = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        "app.py",
        "--server.address",
        os.environ.get("STREAMLIT_SERVER_ADDRESS", "0.0.0.0"),
        "--server.port",
        os.environ.get("STREAMLIT_SERVER_PORT", "8501"),
        "--server.headless",
        "true",
    ]

    kwargs = {"cwd": str(PROJECT_ROOT)}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    snap_proc = subprocess.Popen(snapshot_cmd, **kwargs)
    prewarm_proc = subprocess.Popen(prewarm_cmd, **kwargs) if "--prewarm" in sys.argv else None
    st_proc = subprocess.Popen(streamlit_cmd, cwd=str(PROJECT_ROOT))
    _pw_pid = prewarm_proc.pid if prewarm_proc is not None else "off"
    print(f"[run_app] Snapshot PID={snap_proc.pid} | PreWarm={_pw_pid} | Streamlit PID={st_proc.pid}")

    def _shutdown(*_args):
        for p in (st_proc, snap_proc, prewarm_proc):
            if p is not None and p.poll() is None:
                p.terminate()
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _shutdown)

    try:
        while True:
            if snap_proc.poll() is not None:
                snap_proc = subprocess.Popen(snapshot_cmd, **kwargs)
                print(f"[run_app] Snapshot daemon yeniden başlatıldı PID={snap_proc.pid}")
            if st_proc.poll() is not None:
                rc = st_proc.returncode
                if snap_proc.poll() is None:
                    snap_proc.terminate()
                sys.exit(rc or 0)
            time.sleep(10)
    except KeyboardInterrupt:
        _shutdown()


if __name__ == "__main__":
    main()
