"""
Kurumsal Sunucu Otomatik Veri Senkronizasyon Motoru (EPİAŞ Şeffaflık + Open-Meteo ERA5)
Borusan EnBW Enerji — Santral İşletme Platformu

Kullanım:
  python scripts/sync_external_data.py               # Hem EPİAŞ hem Open-Meteo
  python scripts/sync_external_data.py --only-meteo  # Yalnızca Open-Meteo
  python scripts/sync_external_data.py --only-epias  # Yalnızca EPİAŞ

Windows Server 2016 Görev Zamanlayıcı (Task Scheduler) üzerinden her 6 saatte bir
Streamlit süreçlerinden bağımsız çalıştırılmak üzere tasarlanmıştır.
"""
from __future__ import annotations

import argparse
import datetime
import json
import logging
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
STATUS_FILE = PROJECT_ROOT / "data" / "ortak" / "last_sync_status.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_DIR / "auto_sync.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("AutoSync")


def _resolve_real_plant_coords(plant_row: Dict[str, Any]) -> Optional[Tuple[float, float, str]]:
    """Santral için gerçek (lat, lon) koordinatını döner.
    Varsayılan/uydurma koordinat ASLA dönmez (bulunamazsa None)."""
    pid = str(plant_row.get("plant_id") or "").strip()
    lat = plant_row.get("latitude")
    lon = plant_row.get("longitude")
    try:
        if lat is not None and lon is not None:
            fl, flo = float(lat), float(lon)
            if math.isfinite(fl) and math.isfinite(flo) and fl != 0 and flo != 0:
                return fl, flo, "master_assets.db"
    except (ValueError, TypeError):
        pass

    try:
        from utils.config_manager import config as plant_cfg
        c_lat, c_lon, desig, _tid = plant_cfg.get_center_turbine_coordinates(pid)
        if desig and desig != "Varsayılan" and c_lat is not None and c_lon is not None:
            fl, flo = float(c_lat), float(c_lon)
            if math.isfinite(fl) and math.isfinite(flo):
                return fl, flo, f"turbine_metadata ({desig})"
    except Exception:
        pass
    return None


def _load_existing_status() -> Dict[str, Any]:
    if not STATUS_FILE.exists():
        return {}
    try:
        data = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def sync_epias_all() -> Dict[str, Any]:
    res: Dict[str, Any] = {"ok": False, "message": "", "updated": False, "rows_added": 0}
    try:
        from scripts.sync_epias_recent import sync_recent
        r = sync_recent() or {}
        res["ok"] = len(r.get("errors") or []) == 0
        res["updated"] = bool(r.get("updated", False))
        res["rows_added"] = int(r.get("rows_added", 0) or 0)
        res["message"] = str(r.get("message") or "EPİAŞ senkronizasyonu tamamlandı.")
        if r.get("errors"):
            res["errors"] = list(r["errors"])
    except Exception as exc:
        logger.error("EPİAŞ senkronizasyon hatası: %s", exc)
        res["message"] = str(exc)
    return res


def sync_open_meteo_all(start_date: str = "2026-08-01") -> Dict[str, Any]:
    from repositories import master_asset_repo as repo
    from services.master_asset_service import ensure_master_assets_seeded
    from loaders.meteo_service import get_open_meteo_data

    ensure_master_assets_seeded()
    df_plants = repo.list_plants()
    end_dt = datetime.datetime.now().replace(minute=0, second=0, microsecond=0) - datetime.timedelta(days=1)
    start_dt = datetime.datetime.strptime(start_date, "%Y-%m-%d")

    updated: List[str] = []
    skipped_no_coords: List[str] = []
    errors: List[str] = []

    for _, row in df_plants.iterrows():
        pid = str(row["plant_id"])
        coords = _resolve_real_plant_coords(row.to_dict())
        if not coords:
            skipped_no_coords.append(pid)
            logger.info("Open-Meteo atlandı (koordinat tanımlı değil): %s", pid)
            continue
        lat, lon, src = coords
        try:
            df_om = get_open_meteo_data(pid, lat, lon, start_dt, end_dt)
            cnt = len(df_om) if df_om is not None else 0
            updated.append(f"{pid} ({cnt} satır, {src})")
            logger.info("Open-Meteo güncel: %s [%.4f, %.4f] -> %d satır", pid, lat, lon, cnt)
        except Exception as exc:
            errors.append(f"{pid}: {exc}")
            logger.error("Open-Meteo hatası (%s): %s", pid, exc)

    return {
        "ok": len(errors) == 0,
        "updated": updated,
        "skipped_no_coords": skipped_no_coords,
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="EPİAŞ + Open-Meteo Otomatik Sunucu Senkronizasyonu")
    parser.add_argument("--only-meteo", action="store_true", help="Yalnızca Open-Meteo önbelleğini güncelle")
    parser.add_argument("--only-epias", action="store_true", help="Yalnızca EPİAŞ üretim verisini güncelle")
    parser.add_argument("--meteo-start", default="2026-08-01", help="Open-Meteo başlangıç tarihi (YYYY-MM-DD)")
    args = parser.parse_args()

    run_started = datetime.datetime.now().isoformat(timespec="seconds")
    logger.info("=== Otomatik Veri Senkronizasyonu Başladı (%s) ===", run_started)

    # Mevcut durum dosyasini koru (read-merge-write): --only-epias open_meteo zamanini silmesin
    status: Dict[str, Any] = _load_existing_status()
    prev_finished = status.get("finished_at") or status.get("started_at")
    if prev_finished:
        if "open_meteo" in status and "open_meteo_finished_at" not in status:
            status["open_meteo_finished_at"] = prev_finished
        if "epias" in status and "epias_finished_at" not in status:
            status["epias_finished_at"] = prev_finished
    status["started_at"] = run_started

    if not args.only_meteo:
        status["epias_started_at"] = datetime.datetime.now().isoformat(timespec="seconds")
        status["epias"] = sync_epias_all()
        status["epias_finished_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    if not args.only_epias:
        status["open_meteo_started_at"] = datetime.datetime.now().isoformat(timespec="seconds")
        status["open_meteo"] = sync_open_meteo_all(start_date=args.meteo_start)
        status["open_meteo_finished_at"] = datetime.datetime.now().isoformat(timespec="seconds")

    status["finished_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    try:
        from utils.file_lock import atomic_write_json
        atomic_write_json(str(STATUS_FILE), status)
    except Exception:
        STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATUS_FILE.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")

    logger.info("=== Otomatik Veri Senkronizasyonu Tamamlandı (%s) ===", status["finished_at"])


if __name__ == "__main__":
    main()
