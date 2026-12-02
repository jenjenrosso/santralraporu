"""
Kiyikoy WPP Gamesa Ekim 2026 Arıza ve Duruş Logları Entegrasyon Betiği
Borusan EnBW Enerji - Rüzgar Santrali İşletme Platformu
"""

import os
import sys
import shutil
import logging
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import pandas as pd
from loaders.event_processor import parse_gamesa_aws_excel
from infrastructure.parquet_store import save_parquet_atomic
from infrastructure.memory import optimize_dtypes

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("ingest_kiyikoy_gamesa_oct")


def run():
    t_start = time.time()
    source_file = r"C:\Users\mskaraoglu\Downloads\ekim gamesa.xlsx"
    target_dir = os.path.join(PROJECT_ROOT, "data", "santraller", "6 - Kiyikoy WPP")
    target_event = os.path.join(target_dir, "event.parquet")
    backup_event = os.path.join(target_dir, f"event.parquet.bak_{time.strftime('%Y%m%d_%H%M%S')}")

    if not os.path.exists(source_file):
        raise FileNotFoundError(f"Kaynak dosya bulunamadı: {source_file}")

    logger.info("Gamesa AWS Excel dosyası işleniyor: %s", source_file)
    df_oct = parse_gamesa_aws_excel(source_file)
    if df_oct is None or df_oct.empty:
        raise ValueError("Gamesa AWS Excel dosyasından hiçbir duruş/olay kaydı ayrıştırılamadı!")

    oct_start = df_oct["Time from"].min()
    oct_end = df_oct["Time to"].max()
    logger.info("Ayrıştırılan Ekim 2026 kayıt sayısı: %d", len(df_oct))
    logger.info("Ekim 2026 Tarih Aralığı: %s -> %s", oct_start, oct_end)
    logger.info("Etkilenen Türbinler: %s", sorted(df_oct["Turbine"].unique().tolist()))

    # Mevcut event.parquet ile birleştirme (Ekim ayı kayıtlarını temizleyip taze Ekim verisini ekle)
    if os.path.exists(target_event):
        logger.info("Mevcut event.parquet yedekleniyor: %s", backup_event)
        shutil.copy2(target_event, backup_event)
        df_exist = pd.read_parquet(target_event)
        logger.info("Mevcut toplam kayıt sayısı: %d", len(df_exist))
        df_clean_pre = df_exist[df_exist["Time from"] < oct_start].copy()
        logger.info("Ekim 2026 öncesi korunan kayıt sayısı: %d", len(df_clean_pre))
        df_combined = pd.concat([df_clean_pre, df_oct], ignore_index=True)
    else:
        df_combined = df_oct.copy()

    # Mükerrer temizliği ve sıralama
    before_dedup = len(df_combined)
    df_combined = df_combined.drop_duplicates(subset=["Turbine", "Time from"], keep="last")
    df_combined = df_combined.sort_values(by=["Turbine", "Time from"]).reset_index(drop=True)
    logger.info("Mükerrer temizliği sonrası kayıt sayısı: %d (Elenen tekil kopya: %d)",
                len(df_combined), before_dedup - len(df_combined))

    # Tip optimizasyonu ve atomik kayıt
    df_combined = optimize_dtypes(df_combined, convert_categories=False)
    save_parquet_atomic(df_combined, target_event)

    file_size_mb = os.path.getsize(target_event) / (1024 * 1024)
    logger.info("Yeni event.parquet başarıyla güncellendi: %s (%.2f MB, %d toplam kayıt)",
                target_event, file_size_mb, len(df_combined))
    logger.info("Genel Tarih Aralığı: %s -> %s", df_combined["Time from"].min(), df_combined["Time to"].max())
    logger.info("Toplam işlem süresi: %.2f saniye", time.time() - t_start)


if __name__ == "__main__":
    run()
