"""
Balabanli WPP 10-Dakikalik SCADA ve Metadata Donusturucu ve Yukleyici
Borusan EnBW Enerji - Ruzgar Santrali Isletme Platformu
"""

import os
import sys
import glob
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
logger = logging.getLogger("ingest_balabanli")


def run_ingest():
    # 1. Dosya Bulma
    xlsx_files = glob.glob(r"C:\Users\mskaraoglu\Downloads\*balabanl*Trend*.xlsx")
    if not xlsx_files:
        raise FileNotFoundError("Balabanli trend Excel dosyasi Downloads klasorunde bulunamadi!")
    xlsx_path = xlsx_files[0]
    logger.info("Bulunan Trend Dosyasi: %s", xlsx_path)

    # 2. Excel Okuma
    logger.info("Excel okunuyor...")
    df_raw = pd.read_excel(xlsx_path)
    logger.info("Ham veri boyutu: %s", df_raw.shape)

    # 3. Zaman Damgasi Donusumu
    ts = pd.to_datetime(df_raw["Timestamp"], format="%m/%d/%Y %I:%M:%S %p", errors="coerce")
    if ts.isna().any():
        # Fallback
        ts = pd.to_datetime(df_raw["Timestamp"], errors="coerce")
    logger.info("Zaman araligi: %s -> %s (Toplam %d dilim)", ts.min(), ts.max(), len(ts))

    # 4. Sicaklik Kolonlari & Park Ortalamasi (WTG26-WTG31 Dis Hava Sicakliklari)
    temp_cols = [c for c in df_raw.columns if "temperature" in str(c).lower()]
    farm_mean_temp = df_raw[temp_cols].mean(axis=1).astype(np.float32)

    # 5. Turbin Bazli Kolon Haritalama ve Uzun Formata Donusum
    records = []
    
    # 31 Turbin Donusumu
    for i in range(1, 32):
        t_tag = f"T{i:02d}"
        wtg_id = f"WTG{i:02d}"

        # Sütunları tespit et
        p_col = None
        w_col = None
        d_col = None
        t_col = None

        for c in df_raw.columns:
            cs = str(c)
            if f"Balabanli - {t_tag}" in cs:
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
            logger.warning("%s icin guc veya ruzgar kolonu bulunamadi!", t_tag)
            continue

        p_series = pd.to_numeric(df_raw[p_col], errors="coerce").astype(np.float32)
        w_series = pd.to_numeric(df_raw[w_col], errors="coerce").astype(np.float32)
        d_series = pd.to_numeric(df_raw[d_col], errors="coerce").astype(np.float32) if d_col else np.full(len(ts), np.nan, dtype=np.float32)
        
        if t_col:
            temp_series = pd.to_numeric(df_raw[t_col], errors="coerce").astype(np.float32)
        else:
            temp_series = farm_mean_temp

        df_t = pd.DataFrame({
            "PCTimeStamp": ts,
            "Turbine": wtg_id,
            "Production LatestAverage Total Active Power Avg.": p_series,
            "Ambient WindSpeed Avg.": w_series,
            "Ambient WindDir Absolute Avg.": d_series,
            "Ambient Temp. Avg.": temp_series,
            "Active_Power": p_series,
            "Wind_Plot": w_series,
            "Gap_Filled": False
        })
        records.append(df_t)

    df_scada = pd.concat(records, ignore_index=True)
    logger.info("Uzun format SCADA olusturuldu: %s", df_scada.shape)

    # 6. Is_Pure_Normal Maskesini Hesapla
    logger.info("Is_Pure_Normal maskesi hesaplaniyor...")
    try:
        mask = compute_pure_normal_mask(df_scada, plant_name="1 - Balabanli WPP")
        df_scada["Is_Pure_Normal"] = mask
    except Exception as ex:
        logger.warning("compute_pure_normal_mask hatasi (%s), temel kural uygulaniyor.", ex)
        # Basit fiziksel filtre
        df_scada["Is_Pure_Normal"] = (
            (df_scada["Production LatestAverage Total Active Power Avg."] >= 0) &
            (df_scada["Ambient WindSpeed Avg."] >= 2.5)
        )

    # 7. Bellek ve Veri Tipleri Optimizasyonu
    df_scada = optimize_dtypes(df_scada, convert_categories=False)

    # 8. SCADA Parquet Kaydetme
    target_dir = os.path.join("data", "santraller", "1 - Balabanli WPP")
    os.makedirs(target_dir, exist_ok=True)
    scada_target = os.path.join(target_dir, "scada.parquet")
    save_parquet_atomic(df_scada, scada_target)
    logger.info("SCADA parquet basariyla kaydedildi: %s", scada_target)

    # 9. Master Metadata Senkronizasyonu (WTG01..WTG31)
    logger.info("Master metadata (plants.json, turbine_metadata.json, pc_mapping.parquet) guncelleniyor...")
    _sync_master_metadata()

    # 10. Daily Summary Olusturma
    logger.info("Daily Summary olusturuluyor...")
    _create_daily_summary(df_scada, target_dir)

    logger.info("Balabanli WPP 10-dakikalik SCADA aktarimi ve entegrasyonu tamamlandi!")


def _sync_master_metadata():
    # A. turbine_metadata.json icindeki designation'lara gore WTG eslemesi
    meta_path = os.path.join("data", "ortak", "turbine_metadata.json")
    with open(meta_path, "r", encoding="utf-8") as f:
        meta = json.load(f)

    b_meta = meta.get("1 - Balabanli WPP", {})
    serial_to_wtg = {}
    for s, d in b_meta.items():
        des = d.get("designation", "")
        if des.startswith("T"):
            wtg = f"WTG{int(des[1:]):02d}"
            serial_to_wtg[s] = wtg

    # Her WTG icin de anahtar ekle (hem seri no hem WTG erisebilsin)
    updated_b_meta = dict(b_meta)
    for s, wtg in serial_to_wtg.items():
        d = dict(b_meta[s])
        d["turbine"] = wtg
        updated_b_meta[wtg] = d
    meta["1 - Balabanli WPP"] = updated_b_meta

    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    logger.info("turbine_metadata.json guncellendi.")

    # B. plants.json guncellemesi
    plants_path = os.path.join("data", "ortak", "plants.json")
    with open(plants_path, "r", encoding="utf-8") as f:
        plants = json.load(f)

    b_turbs = plants.get("1 - Balabanli WPP", {}).get("turbines", [])
    # 31 turbin listesini WTG01..WTG31 olarak sirala
    new_turbs = []
    for i in range(1, 32):
        wtg = f"WTG{i:02d}"
        des = f"T{i:02d}"
        # Bilgileri metadata'dan cek
        d = updated_b_meta.get(wtg, {})
        new_turbs.append({
            "name": wtg,
            "model": d.get("model", "Siemens"),
            "capacity_mw": d.get("capacity_mw", 2.3),
            "pc_no": d.get("power_curve", "PC16")
        })
    plants["1 - Balabanli WPP"]["turbines"] = new_turbs

    with open(plants_path, "w", encoding="utf-8") as f:
        json.dump(plants, f, indent=2, ensure_ascii=False)
    logger.info("plants.json guncellendi.")

    # C. pc_mapping.parquet guncellemesi
    pc_map_path = os.path.join("data", "ortak", "pc_mapping.parquet")
    df_map = pd.read_parquet(pc_map_path)
    
    # Mevcut Balabanli satirlarini cikar ve yeni WTG satirlarini ekle
    df_map_other = df_map[df_map["Plant"] != "1 - Balabanli WPP"]
    new_b_rows = []
    for t in new_turbs:
        new_b_rows.append({
            "Plant": "1 - Balabanli WPP",
            "Turbine": t["name"],
            "Power_Curve": t["pc_no"]
        })
    df_map_new = pd.concat([df_map_other, pd.DataFrame(new_b_rows)], ignore_index=True)
    save_parquet_atomic(df_map_new, pc_map_path)
    logger.info("pc_mapping.parquet guncellendi.")


def _create_daily_summary(df_scada, target_dir):
    event_path = os.path.join(target_dir, "event.parquet")
    df_event = pd.read_parquet(event_path) if os.path.exists(event_path) else None

    # Curve ve mapping yukle
    curves = load_power_curve_master()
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
        curves=curves,
        turbine_meta=b_meta
    )

    if df_daily is not None and not df_daily.empty:
        daily_target = os.path.join(target_dir, "daily_summary.parquet")
        save_parquet_atomic(df_daily, daily_target)
        logger.info("daily_summary.parquet kaydedildi: %s (Boyut: %s)", daily_target, df_daily.shape)


if __name__ == "__main__":
    run_ingest()
