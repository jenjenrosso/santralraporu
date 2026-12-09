"""
Arka Plan Günlük Özet Önbellek Isıtıcı (Background Cache Pre-Warm)
=================================================================
Sunucu başlangıcında (run_app.py) kimsenin tarayıcı açmasını beklemeden
tüm rüzgar santrallerinin `daily_summary.parquet` dosyalarını seri olarak
denetler; yalnızca bayat (code_hash / veri değişmiş) olanları yeniler.
Güncel olanlara dokunmaz, her santral sonrası belleği serbest bırakır.
"""
from __future__ import annotations

import gc
import logging
import os
import time
from typing import List

logger = logging.getLogger(__name__)


def _discover_wind_plants() -> List[str]:
    try:
        from views.components.fleet_mode_loader import list_fleet_wind_plants
        plants = list_fleet_wind_plants()
        if plants:
            return plants
    except Exception as exc:
        logger.debug("list_fleet_wind_plants okunamadi: %s", exc)

    try:
        from config.data_paths import santraller_kok
        root = santraller_kok()
        if root.exists():
            return sorted(
                d.name
                for d in root.iterdir()
                if d.is_dir() and (d / "scada.parquet").exists()
            )
    except Exception as exc:
        logger.debug("santraller_kok taranamadi: %s", exc)
    return []


def prewarm_all_daily_summaries() -> int:
    """Tüm santrallerin daily_summary önbelleğini seri olarak doğrular/ısıtır."""
    from config.data_paths import oku_scada
    from loaders.event_processor import get_or_load_daily_summary

    plants = _discover_wind_plants()
    if not plants:
        print("[prewarm] Isitilacak santral bulunamadi.")
        return 0

    t0 = time.perf_counter()
    ok_count = 0
    for plant in plants:
        try:
            scada_p = str(oku_scada(plant))
            if not os.path.exists(scada_p):
                continue
            ts = time.perf_counter()
            df = get_or_load_daily_summary(plant)
            dt = time.perf_counter() - ts
            rows = len(df) if df is not None else 0
            ok_count += 1
            print(f"[prewarm] {plant}: {rows} satir ({dt:.1f}s)")
            del df
            gc.collect()
        except Exception as exc:
            print(f"[prewarm] {plant} atlandi: {exc}")

    print(f"[prewarm] Tamamlandi: {ok_count}/{len(plants)} santral ({time.perf_counter() - t0:.1f}s)")
    return ok_count


if __name__ == "__main__":
    prewarm_all_daily_summaries()
