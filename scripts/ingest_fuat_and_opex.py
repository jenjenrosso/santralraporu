"""
Fuat WPP 10-Dakikalık SCADA, Olay/Duruş Logbook ve OPEX 2027 Veri Entegrasyon Betiği
Borusan EnBW Enerji - Rüzgar Santrali İşletme Platformu
"""

import os
import sys
import shutil
import logging
import time
import numpy as np
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from infrastructure.parquet_store import save_parquet_atomic
from infrastructure.memory import optimize_dtypes
from loaders.event_processor import process_event_data, build_daily_summary
from loaders.metadata_loader import load_power_curve_master, load_turbine_metadata

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("ingest_fuat_and_opex")


def ingest_opex_2027():
    logger.info("=== 1. OPEX 2027 DOSYASI KOPYALANIYOR ===")
    src = r"C:\Users\mskaraoglu\Downloads\OPEX 2027 _Maintenance Cost Annual Service Fee.xlsx"
    dst = os.path.join(PROJECT_ROOT, "data", "ortak", "OPEX 2027 _Maintenance Cost Annual Service Fee.xlsx")
    
    if os.path.exists(src):
        shutil.copy2(src, dst)
        sz_mb = os.path.getsize(dst) / (1024 * 1024)
        logger.info("OPEX 2027 dosyası başarıyla kopyalandı: %s (%.2f MB)", dst, sz_mb)
    else:
        logger.warning("OPEX 2027 dosyası bulunamadı: %s", src)


def ingest_fuat_scada():
    logger.info("=== 2. FUAT WPP 10-DAKİKALIK SCADA VERİSİ İŞLENİYOR ===")
    fpath = r"C:\Users\mskaraoglu\Downloads\geçici\fuat_10dklık_Trend_2026-11-09_15_15_27.xlsx"
    if not os.path.exists(fpath):
        raise FileNotFoundError(f"Fuat trend dosyası bulunamadı: {fpath}")

    logger.info("Excel dosyası calamine motoruyla okunuyor: %s", fpath)
    t0 = time.time()
    df_raw = pd.read_excel(fpath, engine="calamine")
    logger.info("Ham veri okundu (%.2f sn), Boyut: %s", time.time() - t0, df_raw.shape)

    # Zaman damgası dönüşümü
    ts = pd.to_datetime(df_raw["Timestamp"], format="%m/%d/%Y %I:%M:%S %p", errors="coerce")
    if ts.isna().any():
        ts = pd.to_datetime(df_raw["Timestamp"], errors="coerce")
    logger.info("Tarih Aralığı: %s -> %s (Toplam %d zaman dilimi)", ts.min(), ts.max(), len(ts))

    # Sıcaklık kolonları park ortalaması (fallback için)
    temp_cols = [c for c in df_raw.columns if "temperature" in str(c).lower()]
    farm_mean_temp = df_raw[temp_cols].mean(axis=1).astype(np.float32)

    dfs_turbines = []
    for i in range(1, 11):
        t_tag = f"T{i:02d}"
        wtg_id = f"WTG{i:02d}"

        p_col = None
        w_col = None
        d_col = None
        t_col = None

        for c in df_raw.columns:
            cs = str(c)
            if f"Fuat - {t_tag}" in cs or f"Fuat - T{i}" in cs:
                cl = cs.lower()
                if "active power" in cl:
                    p_col = c
                elif "wind speed" in cl:
                    w_col = c
                elif "wind direction" in cl:
                    d_col = c
                elif "temperature" in cl:
                    t_col = c

        if not p_col or not w_col:
            logger.warning("%s için güç veya rüzgar kolonu bulunamadı!", t_tag)
            continue

        p_series = pd.to_numeric(df_raw[p_col], errors="coerce").astype(np.float32)
        w_series = pd.to_numeric(df_raw[w_col], errors="coerce").astype(np.float32)
        d_series = pd.to_numeric(df_raw[d_col], errors="coerce").astype(np.float32) if d_col else np.full(len(ts), np.nan, dtype=np.float32)
        temp_series = pd.to_numeric(df_raw[t_col], errors="coerce").astype(np.float32) if t_col else farm_mean_temp

        df_t = pd.DataFrame({
            "PCTimeStamp": ts,
            "Turbine": wtg_id,
            "Production LatestAverage Total Active Power Avg.": p_series,
            "Active_Power": p_series,
            "Ambient WindSpeed Avg.": w_series,
            "Wind_Plot": w_series,
            "Ambient WindDir Absolute Avg.": d_series,
            "Ambient Temp. Avg.": temp_series,
            "Gap_Filled": False,
            "Is_Pure_Normal": (p_series > 0) & (w_series >= 2.5) & (w_series <= 25.0)
        })
        dfs_turbines.append(df_t)

    df_scada_all = pd.concat(dfs_turbines, ignore_index=True)
    df_scada_all = df_scada_all.sort_values(by=["PCTimeStamp", "Turbine"]).reset_index(drop=True)
    logger.info("Uzun format SCADA oluşturuldu: %s satır, %s sütun", f"{len(df_scada_all):,}", len(df_scada_all.columns))

    # Optimizasyon ve kaydetme
    target_dir = os.path.join(PROJECT_ROOT, "data", "santraller", "3 - Fuat WPP")
    os.makedirs(target_dir, exist_ok=True)
    target_scada = os.path.join(target_dir, "scada.parquet")

    df_scada_all = optimize_dtypes(df_scada_all, convert_categories=False)
    save_parquet_atomic(df_scada_all, target_scada)
    sz_mb = os.path.getsize(target_scada) / (1024 * 1024)
    logger.info("Fuat scada.parquet kaydedildi: %s (%.2f MB)", target_scada, sz_mb)
    return df_scada_all


def ingest_fuat_events():
    logger.info("=== 3. FUAT WPP LOGBOOK (EVENT) VERİSİ İŞLENİYOR ===")
    fpath = r"C:\Users\mskaraoglu\Downloads\geçici\fuat_Logbook_2026-11-09T12_34_17.280Z.xlsx"
    if not os.path.exists(fpath):
        logger.warning("Fuat Logbook dosyası bulunamadı: %s", fpath)
        return None

    logger.info("Logbook dosyası calamine motoruyla okunuyor: %s", fpath)
    df_lb = pd.read_excel(fpath, engine="calamine")
    logger.info("Ham Logbook satır sayısı: %d", len(df_lb))

    # Cihaz eşleştirme: "Fuat - T01" -> "WTG01"
    def map_dev(d):
        d_str = str(d).strip()
        for i in range(1, 11):
            if f"T{i:02d}" in d_str or f"T{i}" in d_str:
                return f"WTG{i:02d}"
        return d_str

    turb_series = df_lb["Devices"].apply(map_dev)
    t_from = pd.to_datetime(df_lb["StartLocal"], errors="coerce")
    t_to = pd.to_datetime(df_lb["EndLocal"], errors="coerce")
    dur_min = (t_to - t_from).dt.total_seconds() / 60.0

    # Kategori temizliği: "VE - Manufacturer" -> "Manufacturer"
    def clean_cat(c):
        c_str = str(c).strip()
        if c_str.startswith("VE - "):
            return c_str.replace("VE - ", "")
        return c_str

    cat_series = df_lb["ManufacturerAvailabilityCategory"].apply(clean_cat)
    code_series = df_lb["Code"].astype(str)
    desc_series = df_lb["Description"].fillna("").astype(str)
    fault_desc = df_lb["FaultDescription"].fillna("").astype(str) if "FaultDescription" in df_lb.columns else ""

    # Süre formatı HH:MM:SS
    def format_dur(m):
        if pd.isna(m) or m <= 0:
            return "00:00:00"
        tot_sec = int(round(m * 60))
        h = tot_sec // 3600
        rem_m = (tot_sec % 3600) // 60
        s = tot_sec % 60
        return f"{h:02d}:{rem_m:02d}:{s:02d}"

    dur_str = dur_min.apply(format_dur)

    df_event = pd.DataFrame({
        "Turbine": turb_series,
        "Category": cat_series,
        "Duration": dur_str,
        "Event": code_series,
        "Event text": desc_series,
        "Time from": t_from,
        "Time to": t_to,
        "Duration (Min)": dur_min,
        "Comment": fault_desc,
        "Lost kWh": 0.0
    })

    df_event = df_event.dropna(subset=["Time from", "Time to"])
    df_event = df_event[df_event["Duration (Min)"] > 0]
    df_event = df_event.sort_values(by=["Turbine", "Time from"]).reset_index(drop=True)

    # Merkezi event processor ile normalize et
    df_event = process_event_data(df_event)

    target_dir = os.path.join(PROJECT_ROOT, "data", "santraller", "3 - Fuat WPP")
    target_event = os.path.join(target_dir, "event.parquet")

    df_event = optimize_dtypes(df_event, convert_categories=False)
    save_parquet_atomic(df_event, target_event)
    sz_mb = os.path.getsize(target_event) / (1024 * 1024)
    logger.info("Fuat event.parquet kaydedildi: %s (%.2f MB, %d kayıt)", target_event, sz_mb, len(df_event))
    return df_event


def generate_daily_summary(df_scada, df_event):
    logger.info("=== 4. FUAT WPP DAILY SUMMARY DERLENİYOR ===")
    try:
        from services.plant_data_service import get_power_curve_metadata
        mapping_dict_all, curves_dict, site_list = get_power_curve_metadata()
        fuat_mapping = mapping_dict_all.get("3 - Fuat WPP", {})
        fuat_meta = (load_turbine_metadata() or {}).get("3 - Fuat WPP", {})

        # Günlük özet tablosunu oluştur
        df_daily = build_daily_summary(
            plant_name="3 - Fuat WPP",
            df_scada=df_scada,
            df_event=df_event,
            mapping=fuat_mapping,
            curves=curves_dict,
            turbine_meta=fuat_meta
        )
        if df_daily is not None and not df_daily.empty:
            target_daily = os.path.join(PROJECT_ROOT, "data", "santraller", "3 - Fuat WPP", "daily_summary.parquet")
            save_parquet_atomic(df_daily, target_daily)
            logger.info("Fuat daily_summary.parquet kaydedildi: %s (%d gün-türbin satırı)", target_daily, len(df_daily))
    except Exception as e:
        logger.warning("Daily summary oluşturulurken hata: %s", e)


def main():
    t_start = time.time()
    logger.info("Veri entegrasyon süreci başlatıldı.")
    ingest_opex_2027()
    df_scada = ingest_fuat_scada()
    df_event = ingest_fuat_events()
    if df_scada is not None and df_event is not None:
        generate_daily_summary(df_scada, df_event)
    logger.info("TÜM ENTEGRASYON İŞLEMLERİ BAŞARIYLA TAMAMLANDI! (Toplam Süre: %.2f sn)", time.time() - t_start)


if __name__ == "__main__":
    main()
