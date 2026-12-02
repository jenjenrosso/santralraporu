import os
import sys
import glob
import time
import json
import logging

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import pandas as pd
import numpy as np

from infrastructure.parquet_store import save_parquet_atomic
from infrastructure.memory import optimize_dtypes
from loaders.event_processor import compute_pure_normal_mask, build_daily_summary
from loaders.metadata_loader import load_power_curve_master

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("ingest_balabanli_ytd")


def run():
    t_start = time.time()
    
    # 1. Dosya yollarını bul
    f_power = glob.glob(r"C:\Users\mskaraoglu\Downloads\*balabanl*active*power*_all.xlsx")[0]
    f_wind = glob.glob(r"C:\Users\mskaraoglu\Downloads\*balabanl*wind*speed*_all.xlsx")[0]
    f_dir = glob.glob(r"C:\Users\mskaraoglu\Downloads\*balabanl*wind*direction*_all.xlsx")[0]
    f_temp = glob.glob(r"C:\Users\mskaraoglu\Downloads\*balabanl*temp*_all.xlsx")[0]

    logger.info("4 dosya bulundu. Calamine motoru ile okunuyor...")

    # 2. Dosyaları Calamine ile hızlı oku
    t0 = time.time()
    df_p = pd.read_excel(f_power, engine="calamine")
    logger.info("Active power okundu: %s (%.2fs)", df_p.shape, time.time() - t0)

    t0 = time.time()
    df_w = pd.read_excel(f_wind, engine="calamine")
    logger.info("Wind speed okundu: %s (%.2fs)", df_w.shape, time.time() - t0)

    t0 = time.time()
    df_d = pd.read_excel(f_dir, engine="calamine")
    logger.info("Wind dir okundu: %s (%.2fs)", df_d.shape, time.time() - t0)

    t0 = time.time()
    df_t = pd.read_excel(f_temp, engine="calamine")
    logger.info("Temperature okundu: %s (%.2fs)", df_t.shape, time.time() - t0)

    # 3. Zaman damgası ayrıştırma (Vektörel & Hızlı)
    logger.info("Zaman damgası ayrıştırılıyor...")
    ts = pd.to_datetime(df_p["Timestamp"], format="%m/%d/%Y %I:%M:%S %p", errors="coerce")
    if ts.isna().any():
        ts = pd.to_datetime(df_p["Timestamp"], errors="coerce")
    n_ts = len(ts)
    logger.info("Zaman aralığı: %s -> %s (Toplam %d dilim)", ts.min(), ts.max(), n_ts)

    # 4. Sıcaklık: T26-T31 ortalaması ile park geneli sıcaklık serisi
    temp_sensor_cols = [c for c in df_t.columns if c != "Timestamp"]
    farm_mean_temp = df_t[temp_sensor_cols].mean(axis=1).to_numpy(dtype=np.float32)

    # Sıcaklık sözlüğü: T26..T31 için spesifik kolonlar
    temp_col_map = {}
    for c in temp_sensor_cols:
        for i in range(26, 32):
            if f"T{i:02d}" in str(c):
                temp_col_map[f"WTG{i:02d}"] = df_t[c].to_numpy(dtype=np.float32)

    # 5. Her türbin için eşleşen kolonları bul ve bloklar halinde topla
    logger.info("Türbin verileri uzun formata (long-format) dönüştürülüyor...")
    all_dfs = []

    for i in range(1, 32):
        t_tag = f"T{i:02d}"
        wtg_id = f"WTG{i:02d}"

        # Kolonları bul
        p_col = next((c for c in df_p.columns if f" - {t_tag}" in str(c) or f" - T{i}" in str(c)), None)
        w_col = next((c for c in df_w.columns if f" - {t_tag}" in str(c) or f" - T{i}" in str(c)), None)
        d_col = next((c for c in df_d.columns if f" - {t_tag}" in str(c) or f" - T{i}" in str(c)), None)

        if not p_col or not w_col:
            logger.warning("WTG%02d için güç veya rüzgar kolonu eksik!", i)
            continue

        p_vals = df_p[p_col].to_numpy(dtype=np.float32)
        w_vals = df_w[w_col].to_numpy(dtype=np.float32)
        d_vals = df_d[d_col].to_numpy(dtype=np.float32) if d_col else np.full(n_ts, np.nan, dtype=np.float32)

        if wtg_id in temp_col_map:
            t_vals = temp_col_map[wtg_id]
        else:
            t_vals = farm_mean_temp

        df_single = pd.DataFrame({
            "PCTimeStamp": ts,
            "Turbine": wtg_id,
            "Production LatestAverage Total Active Power Avg.": p_vals,
            "Ambient WindSpeed Avg.": w_vals,
            "Ambient WindDir Absolute Avg.": d_vals,
            "Ambient Temp. Avg.": t_vals,
            "Active_Power": p_vals,
            "Wind_Plot": w_vals,
            "Gap_Filled": False
        })
        all_dfs.append(df_single)

    del df_p, df_w, df_d, df_t
    import gc
    gc.collect()

    df_scada = pd.concat(all_dfs, ignore_index=True)
    logger.info("Birleşik SCADA boyutu: %s (Toplam satır: %d)", df_scada.shape, len(df_scada))

    # 6. Is_Pure_Normal Maskesini Hesapla
    logger.info("Is_Pure_Normal maskesi hesaplanıyor...")
    try:
        mask = compute_pure_normal_mask(df_scada, plant_name="1 - Balabanli WPP")
        df_scada["Is_Pure_Normal"] = mask
    except Exception as ex:
        logger.warning("compute_pure_normal_mask istisna (%s), fiziksel maske atanıyor.", ex)
        df_scada["Is_Pure_Normal"] = (
            (df_scada["Production LatestAverage Total Active Power Avg."] >= 0) &
            (df_scada["Ambient WindSpeed Avg."] >= 2.5)
        )

    # 7. Bellek & Veri Tipi Optimizasyonu
    df_scada = optimize_dtypes(df_scada, convert_categories=False)

    # 8. Eski SCADA dosyasını yedekle ve yeni YTD SCADA dosyasını kaydet
    target_dir = os.path.join("data", "santraller", "1 - Balabanli WPP")
    os.makedirs(target_dir, exist_ok=True)
    scada_target = os.path.join(target_dir, "scada.parquet")
    
    if os.path.exists(scada_target):
        backup_path = scada_target + ".bak_aug_only"
        if not os.path.exists(backup_path):
            import shutil
            shutil.copy2(scada_target, backup_path)
            logger.info("Eski Ağustos dosyası yedeklendi: %s", backup_path)

    save_parquet_atomic(df_scada, scada_target)
    logger.info("Yeni YTD SCADA parquet başarıyla kaydedildi: %s (%.2f MB)",
                scada_target, os.path.getsize(scada_target) / (1024 * 1024))

    # 9. Daily Summary Yeniden Hesaplama
    logger.info("Daily Summary yeniden hesaplanıyor...")
    _create_daily_summary(df_scada, target_dir)

    logger.info("Balabanlı WPP YTD 10-dakikalık SCADA aktarımı tamamlandı! Toplam süre: %.2fs", time.time() - t_start)


def _create_daily_summary(df_scada, target_dir):
    event_path = os.path.join(target_dir, "event.parquet")
    df_event = pd.read_parquet(event_path) if os.path.exists(event_path) else None

    _, curves_dict = load_power_curve_master()
    pc_map_path = os.path.join("data", "ortak", "pc_mapping.parquet")
    df_map = pd.read_parquet(pc_map_path)
    b_map = df_map[df_map["Plant"] == "1 - Balabanli WPP"].set_index("Turbine")["Power_Curve"].to_dict()

    meta_path = os.path.join("data", "ortak", "turbine_metadata.json")
    with open(meta_path, "r", encoding="utf-8") as f:
        meta = json.load(f)
    b_meta = meta.get("1 - Balabanli WPP", {})

    df_daily = build_daily_summary(
        plant_name="1 - Balabanli WPP",
        df_scada=df_scada,
        df_event=df_event,
        mapping=b_map,
        curves=curves_dict,
        turbine_meta=b_meta
    )

    if df_daily is not None and not df_daily.empty:
        daily_target = os.path.join(target_dir, "daily_summary.parquet")
        save_parquet_atomic(df_daily, daily_target)
        logger.info("daily_summary.parquet kaydedildi: %s (Boyut: %s, %.2f MB)",
                    daily_target, df_daily.shape, os.path.getsize(daily_target) / (1024 * 1024))


if __name__ == "__main__":
    run()
