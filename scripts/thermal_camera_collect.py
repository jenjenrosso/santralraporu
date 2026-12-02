"""
Termal kamera veri toplama CLI'si.

Tek seferlik calistirma (test):
    python scripts/thermal_camera_collect.py --dry-run

Santiye bazli toplama + parquet yazimi:
    python scripts/thermal_camera_collect.py --write

Sadece belirli santral:
    python scripts/thermal_camera_collect.py --plant "2 - Bandirma WPP" --write

Sürekli calisma (scheduler yerine):
    python scripts/thermal_camera_collect.py --write --loop 600
"""

import argparse
import logging
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.thermal_camera_service import (  # noqa: E402
    collect_all,
    load_camera_configs,
    quality_summary,
)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None, help="kamera kayit dosyasi (varsayilan: config/thermal_cameras.yaml)")
    ap.add_argument("--plant", default=None, help="santral filtresi")
    ap.add_argument("--write", action="store_true", help="parquet'a yaz")
    ap.add_argument("--dry-run", action="store_true", help="yalnizca ekrana bas")
    ap.add_argument("--loop", type=int, default=0, help="periyodik calistirma (saniye), 0 = tek sefer")
    ap.add_argument("--csv", default=None, help="CSV cikti yolu")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logger = logging.getLogger("thermal")

    configs = load_camera_configs(args.config)
    if args.plant:
        configs = [c for c in configs if c.plant_id == args.plant]
    if not configs:
        print("Kamera kaydi yok. config/thermal_cameras.yaml dosyasini doldurun "
              "(envanter: config/TERMAL_KAMERA_ENVANTER.xlsx).")
        return 0

    print(f"{len(configs)} kamera | {datetime.now():%Y-%m-%d %H:%M:%S}")
    while True:
        df = collect_all(configs)
        if df.empty:
            print("Veri alinamadi.")
        else:
            cols = ["plant_id", "camera_id", "target", "spot_temp_c", "max_temp_c",
                    "min_temp_c", "device_status", "quality"]
            print(df[cols].to_string(index=False))
            print("Kalite:", quality_summary(df))
            if args.csv:
                df.to_csv(args.csv, index=False, encoding="utf-8-sig")
                print(f"CSV yazildi: {args.csv}")
            if args.write and not df.empty:
                from repositories.thermal_repo import get_thermal_repository
                repo = get_thermal_repository()
                for plant_id, group in df.groupby("plant_id"):
                    ok = repo.append(group.reset_index(drop=True), plant_id)
                    logger.info("Termal yazim %s: %s (%d satir)", plant_id, "ok" if ok else "hata", len(group))
        if args.loop <= 0:
            break
        time.sleep(args.loop)
    return 0


if __name__ == "__main__":
    sys.exit(main())
