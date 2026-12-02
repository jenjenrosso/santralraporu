"""
Balabanli WPP YTD Ariza ve Durus Loglari (Siemens & Nordex) Donusturucu ve Birlestirici
Borusan EnBW Enerji - Ruzgar Santrali Isletme Platformu
"""

import os
import sys
import glob
import re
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
from loaders.event_processor import build_daily_summary
from loaders.metadata_loader import load_power_curve_master

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("ingest_balabanli_events")


def run():
    t_start = time.time()
    
    # 1. Dosyalari Bul
    f_siemens = glob.glob(r"C:\Users\mskaraoglu\Downloads\*1448*EventOccurrences.xlsx")[0]
    f_nordex = glob.glob(r"C:\Users\mskaraoglu\Downloads\*1516*EventOccurrences.xlsx")[0]
    
    logger.info("Siemens Dosyasi: %s", f_siemens)
    logger.info("Nordex Dosyasi: %s", f_nordex)

    # 2. Siemens Okuma ve Filtreleme (Sütun Y: OperationalStatus == 'Fault')
    logger.info("Siemens logları okunuyor (Data sheet)...")
    t0 = time.time()
    df_siemens_raw = pd.read_excel(f_siemens, sheet_name="Data", engine="calamine")
    df_siemens_f = df_siemens_raw[df_siemens_raw["OperationalStatus"] == "Fault"].copy()
    logger.info("Siemens filtrelendi: %d kayit (%.2fs)", len(df_siemens_f), time.time() - t0)

    # 3. Nordex Okuma ve Filtreleme (Sütun S: OperationalStatus in ['Fault', 'External'])
    logger.info("Nordex logları okunuyor (Data sheet)...")
    t0 = time.time()
    df_nordex_raw = pd.read_excel(f_nordex, sheet_name="Data", engine="calamine")
    df_nordex_f = df_nordex_raw[df_nordex_raw["OperationalStatus"].isin(["Fault", "External"])].copy()
    logger.info("Nordex filtrelendi: %d kayit (%.2fs)", len(df_nordex_f), time.time() - t0)

    # 4. Standardizasyon Fonksiyonu
    def _standardize(df_raw, brand):
        t_list = []
        for d in df_raw["Device"]:
            m = re.search(r"T(\d+)", str(d))
            if m:
                t_list.append(f"WTG{int(m.group(1)):02d}")
            else:
                t_list.append(str(d))

        t_from = pd.to_datetime(df_raw["StartDate (Local)"], errors="coerce")
        t_to = pd.to_datetime(df_raw["EndDate (Local)"], errors="coerce")
        dur_min = (t_to - t_from).dt.total_seconds() / 60.0

        cat = df_raw["ManufacturerAvailabilityCategory"].fillna("Operational - NA") if "ManufacturerAvailabilityCategory" in df_raw.columns else "Operational - NA"

        res = pd.DataFrame({
            "Turbine": t_list,
            "Category": cat,
            "Duration": df_raw["Duration"].astype(str),
            "Total": dur_min,
            "Event": df_raw["Code"].astype(str),
            "Event text": df_raw["Description"].astype(str),
            "Lost kWh": np.nan,
            "Comment": df_raw["Comment"] if "Comment" in df_raw.columns else np.nan,
            "Parameter1": df_raw["Paramtere1"] if "Paramtere1" in df_raw.columns else np.nan,
            "Parameter2": np.nan,
            "ResponsibleSourceTitle": df_raw["OperationalStatus"].astype(str),
            "Time from": t_from,
            "Time to": t_to,
            "Duration (Min)": dur_min
        })
        return res

    e_siemens = _standardize(df_siemens_f, "Siemens")
    e_nordex = _standardize(df_nordex_f, "Nordex")

    # 5. Mevcut Ağustos Olaylarını da Koruyarak Birleştir
    target_dir = os.path.join("data", "santraller", "1 - Balabanli WPP")
    event_target = os.path.join(target_dir, "event.parquet")

    parts = [e_siemens, e_nordex]
    if os.path.exists(event_target):
        try:
            df_old = pd.read_parquet(event_target)
            logger.info("Mevcut event.parquet dosyası okundu: %d kayıt", len(df_old))
            parts.append(df_old)
        except Exception as ex:
            logger.warning("Mevcut event.parquet okunamadı: %s", ex)

    df_combined = pd.concat(parts, ignore_index=True)
    
    # Mükerrer kayıt temizliği (Aynı türbin, aynı başlama zamanı ve aynı kod)
    df_combined = df_combined.drop_duplicates(subset=["Turbine", "Time from", "Event"], keep="last")
    df_combined = df_combined.sort_values(["Turbine", "Time from"]).reset_index(drop=True)

    # String kolonlarının tip tutarlılığı
    for str_c in ["Turbine", "Category", "Duration", "Event", "Event text", "Comment", "Parameter1", "ResponsibleSourceTitle"]:
        if str_c in df_combined.columns:
            df_combined[str_c] = df_combined[str_c].astype(str).replace({"nan": None, "None": None, "<NA>": None})

    # Sayısal kolonlar
    for num_c in ["Total", "Lost kWh", "Duration (Min)"]:
        if num_c in df_combined.columns:
            df_combined[num_c] = pd.to_numeric(df_combined[num_c], errors="coerce").astype(np.float32)

    # Bellek optimizasyonu
    df_combined = optimize_dtypes(df_combined, convert_categories=False)

    # 6. event.parquet Olarak Atomik Kaydet
    save_parquet_atomic(df_combined, event_target)
    logger.info("Toplam birleşik event.parquet kaydedildi: %s (%d kayıt, %.2f MB)",
                event_target, len(df_combined), os.path.getsize(event_target) / (1024 * 1024))
    logger.info("Tarih Aralığı: %s -> %s | Türbin Sayısı: %d",
                df_combined["Time from"].min(), df_combined["Time to"].max(), df_combined["Turbine"].nunique())

    # 7. Günlük Özeti (Daily Summary) Tüm Arızalarla Yeniden Hesapla
    logger.info("Daily Summary (günlük üretim, arıza sayıları ve duruş saatleri) güncelleniyor...")
    _rebuild_daily_summary(df_combined, target_dir)

    logger.info("Balabanlı WPP arıza logları entegrasyonu tamamlandı! (Toplam süre: %.2fs)", time.time() - t_start)


def _rebuild_daily_summary(df_event, target_dir):
    scada_path = os.path.join(target_dir, "scada.parquet")
    if not os.path.exists(scada_path):
        logger.warning("SCADA dosyası bulunamadı, daily summary atlandı.")
        return

    df_scada = pd.read_parquet(scada_path)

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
        logger.info("daily_summary.parquet güncellendi: %s (%d kayıt, %.2f MB)",
                    daily_target, len(df_daily), os.path.getsize(daily_target) / (1024 * 1024))


if __name__ == "__main__":
    run()
