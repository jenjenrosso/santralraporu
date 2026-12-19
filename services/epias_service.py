"""
EPİAŞ Şeffaflık Platformu 2.0 - Gerçekleşen Üretim Verisi Çekim Servisi
Borusan EnBW Enerji Santralleri (2013 - Günümüz)

Bu servis:
1. EPİAŞ CAS servisinden TGT token alır ve süresi doldukça otomatik yeniler.
2. 3 aylık bloklar halinde (EPİAŞ limitine tam uyumlu) tüm santrallerin saatlik üretimlerini çeker.
3. Çekilen verileri tekil ve birleşik olarak data/ortak/epias_realtime_generation.parquet ve
   ilgili santral klasörlerine (data/santraller/<Santral>/epias_generation.parquet) kaydeder.
"""

import os
import sys
import time
import logging
from datetime import datetime, date, timedelta
from pathlib import Path
from typing import List, Dict, Any, Optional

import requests
import pandas as pd
from dotenv import load_dotenv

# Loglama ayarları
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger("EpiasService")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

CAS_TGT_URL = "https://giris.epias.com.tr/cas/v1/tickets"
BASE_SERVICE_URL = "https://seffaflik.epias.com.tr/electricity-service/v1/generation/data"
REALTIME_GEN_URL = f"{BASE_SERVICE_URL}/realtime-generation"

# Borusan EnBW Santralleri ve EPİAŞ PowerPlant ID Eşleşmeleri
BORUSAN_PLANTS: List[Dict[str, Any]] = [
    {
        "plant_key": "2 - Bandirma WPP",
        "power_plant_id": 672,
        "epias_name": "BANDIRMA RES (BORUSAN)",
        "eic": "40W100000000742N",
        "type": "WIND"
    },
    {
        "plant_key": "1 - Balabanli WPP",
        "power_plant_id": 1710,
        "epias_name": "BALABANLI RES",
        "eic": "40W000000007663Y",
        "type": "WIND"
    },
    {
        "plant_key": "3 - Fuat WPP",
        "power_plant_id": 1959,
        "epias_name": "FUATRES RES",
        "eic": "40W000000009644S",
        "type": "WIND"
    },
    {
        "plant_key": "4 - Harmanlik WPP",
        "power_plant_id": 1854,
        "epias_name": "HARMANLIK RES",
        "eic": "40W000000008780P",
        "type": "WIND"
    },
    {
        "plant_key": "5 - Kartaldagi WPP",
        "power_plant_id": 2161,
        "epias_name": "KARTALDAĞI RES",
        "eic": "40W000000011023K",
        "type": "WIND"
    },
    {
        "plant_key": "6 - Kiyikoy WPP (Kirklareli)",
        "power_plant_id": 1755,
        "epias_name": "KIYIKÖY RES (KIRKLARELİ)",
        "eic": "40W000000008138B",
        "type": "WIND"
    },
    {
        "plant_key": "6 - Kiyikoy WPP (Tekirdag)",
        "power_plant_id": 1910,
        "epias_name": "KIYIKÖY RES (TEKİRDAĞ)",
        "eic": "40W000000009201P",
        "type": "WIND"
    },
    {
        "plant_key": "7 - Koru WPP",
        "power_plant_id": 1878,
        "epias_name": "KORU RES",
        "eic": "40W0000000090835",
        "type": "WIND"
    },
    {
        "plant_key": "8 - Mut WPP",
        "power_plant_id": 1895,
        "epias_name": "MUT RES",
        "eic": "40W000000009221J",
        "type": "WIND"
    },
    {
        "plant_key": "9 - Saros WPP",
        "power_plant_id": 2596,
        "epias_name": "SAROS RES",
        "eic": "40W000000015163L",
        "type": "WIND"
    },
    {
        "plant_key": "10 - Pelit WPP",
        "power_plant_id": 3158,
        "epias_name": "PELİT RES",
        "eic": "40W000005012329P",
        "type": "WIND"
    },
    {
        "plant_key": "Yedigol HPP",
        "power_plant_id": 655,
        "epias_name": "YEDİGÖL HES",
        "eic": "40W000000004869T",
        "type": "HYDRO"
    },
    {
        "plant_key": "Aksu HPP",
        "power_plant_id": 1852,
        "epias_name": "AKSU HES MALATYA",
        "eic": "40W0000000072780",
        "type": "HYDRO"
    }
]


class EpiasClient:
    """EPİAŞ Şeffaflık Platformu CAS ve API istemcisi."""

    def __init__(self, username: Optional[str] = None, password: Optional[str] = None):
        self.username = username or os.getenv("EPIAS_USERNAME")
        self.password = password or os.getenv("EPIAS_PASSWORD")
        if not self.username or not self.password:
            raise ValueError("EPIAS_USERNAME ve EPIAS_PASSWORD .env içinde tanımlanmalıdır!")

        self.tgt: Optional[str] = None
        self.tgt_acquired_at: float = 0.0
        self.session = requests.Session()

    def get_tgt(self, force_refresh: bool = False) -> str:
        """Geçerli bir TGT bileti alır; 90 dakikayı geçmişse yeniler."""
        now = time.time()
        if self.tgt and not force_refresh and (now - self.tgt_acquired_at < 5400):
            return self.tgt

        logger.info("EPİAŞ CAS servisinden yeni TGT bileti alınıyor...")
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "text/plain"
        }
        data = {
            "username": self.username,
            "password": self.password
        }
        for attempt in range(1, 4):
            try:
                resp = self.session.post(CAS_TGT_URL, headers=headers, data=data, timeout=15)
                if resp.status_code == 201:
                    self.tgt = resp.text.strip()
                    self.tgt_acquired_at = now
                    logger.info("TGT başarıyla alındı: %s...", self.tgt[:25])
                    return self.tgt
                else:
                    logger.warning("CAS TGT hatası (Deneme %d/3): Status %d, %s", attempt, resp.status_code, resp.text[:120])
            except Exception as e:
                logger.warning("CAS TGT bağlantı hatası (Deneme %d/3): %s", attempt, e)
            time.sleep(2)

        raise RuntimeError("EPİAŞ CAS TGT bileti alınamadı! Lütfen kullanıcı adı ve şifrenizi kontrol edin.")

    def fetch_chunk(self, power_plant_id: int, start_str: str, end_str: str) -> List[Dict[str, Any]]:
        """3 aylık tek bir zaman bloğunu çeker; hata olursa TGT yenileyip tekrar dener."""
        tgt = self.get_tgt()
        headers = {
            "TGT": tgt,
            "Accept": "application/json",
            "Content-Type": "application/json"
        }
        payload = {
            "powerPlantId": power_plant_id,
            "startDate": start_str,
            "endDate": end_str
        }

        for attempt in range(1, 4):
            try:
                resp = self.session.post(REALTIME_GEN_URL, headers=headers, json=payload, timeout=30)
                if resp.status_code == 200:
                    data = resp.json()
                    return data.get("items", [])
                elif resp.status_code in (401, 403):
                    logger.warning("Yetki hatası (Status %d). TGT yenileniyor...", resp.status_code)
                    tgt = self.get_tgt(force_refresh=True)
                    headers["TGT"] = tgt
                elif resp.status_code == 429:
                    logger.warning("EPİAŞ Hız Sınırı (429 Too Many Requests). 65 saniye bekleniyor...")
                    time.sleep(65)
                    continue
                elif resp.status_code == 400:
                    # Tarih sınırı aşımı veya santralin o tarihte henüz kaydı olmaması durumu
                    return []
                else:
                    logger.warning("API yanıtı: %d - %s", resp.status_code, resp.text[:120])
            except Exception as e:
                logger.warning("İstek hatası (%s - %s) Deneme %d: %s", start_str[:10], end_str[:10], attempt, e)

            time.sleep(1)

        return []

    def fetch_plant_history(
        self,
        plant_info: Dict[str, Any],
        start_date: date = date(2013, 6, 1),
        end_date: Optional[date] = None
    ) -> pd.DataFrame:
        """Bir santralin belirtilen tarih aralığındaki tüm saatlik üretimini 85 günlük bloklarla çeker."""
        if end_date is None:
            end_date = date.today() - timedelta(days=1)

        plant_name = plant_info["epias_name"]
        plant_id = plant_info["power_plant_id"]
        plant_key = plant_info["plant_key"]

        logger.info(">>> [%s (ID: %d)] Veri çekimi başlıyor: %s -> %s", plant_name, plant_id, start_date, end_date)

        all_records: List[Dict[str, Any]] = []
        cur_start = start_date

        # EPİAŞ 3 aydan fazla aralığı kabul etmediği için 80 günlük güvenli adımlarla ilerlenir
        chunk_days = 80

        total_chunks = ((end_date - start_date).days // chunk_days) + 1
        chunk_idx = 0

        while cur_start <= end_date:
            chunk_idx += 1
            cur_end = min(cur_start + timedelta(days=chunk_days - 1), end_date)
            start_iso = f"{cur_start.strftime('%Y-%m-%d')}T00:00:00+03:00"
            end_iso = f"{cur_end.strftime('%Y-%m-%d')}T23:00:00+03:00"

            items = self.fetch_chunk(plant_id, start_iso, end_iso)
            if items:
                all_records.extend(items)

            # İlerleme günlüğü (her 4 chunk'ta bir veya son chunk)
            if chunk_idx % 4 == 0 or cur_end == end_date:
                logger.info(
                    "   [%s] İlerleme: %d/%d blok (Tarih: %s, Çekilen Kayıt: %d)",
                    plant_name, chunk_idx, total_chunks, cur_end.strftime('%Y-%m-%d'), len(all_records)
                )

            cur_start = cur_end + timedelta(days=1)
            time.sleep(0.35)  # EPİAŞ rate-limit (429) koruması

        if not all_records:
            logger.warning("[%s] Hiç veri bulunamadı (Santral bu dönemde henüz devrede olmayabilir).", plant_name)
            return pd.DataFrame()

        df = pd.DataFrame(all_records)
        df["Timestamp"] = pd.to_datetime(df["date"], utc=True).dt.tz_convert("Europe/Istanbul")
        df["Plant_Key"] = plant_key
        df["EPIAS_Plant_Id"] = plant_id
        df["EPIAS_Plant_Name"] = plant_name
        df["Plant_Type"] = plant_info.get("type", "WIND")

        # Üretim sütunları
        df["Generation_MWh"] = pd.to_numeric(df.get("total", 0.0), errors="coerce").fillna(0.0)
        df["Wind_MWh"] = pd.to_numeric(df.get("wind", 0.0), errors="coerce").fillna(0.0)
        df["Hydro_MWh"] = pd.to_numeric(df.get("river", 0.0), errors="coerce").fillna(0.0) + pd.to_numeric(df.get("dammedHydro", 0.0), errors="coerce").fillna(0.0)
        df["Solar_MWh"] = pd.to_numeric(df.get("sun", 0.0), errors="coerce").fillna(0.0)
        df["Fetched_At"] = datetime.now()

        keep_cols = [
            "Timestamp", "Plant_Key", "EPIAS_Plant_Id", "EPIAS_Plant_Name",
            "Plant_Type", "Generation_MWh", "Wind_MWh", "Hydro_MWh", "Solar_MWh", "Fetched_At"
        ]
        df = df[keep_cols].sort_values("Timestamp").drop_duplicates(subset=["Timestamp", "Plant_Key"]).reset_index(drop=True)

        logger.info("<<< [%s] Tamamlandı: Toplam %d saatlik üretim kaydı alındı.", plant_name, len(df))
        return df


def run_full_sync(start_year: int = 2013, start_month: int = 6):
    """Tüm Borusan EnBW santrallerinin verilerini çeker ve Parquet dosyalarına yazar."""
    client = EpiasClient()
    start_d = date(start_year, start_month, 1)
    end_d = date.today() - timedelta(days=1)

    logger.info("==================================================================")
    logger.info("BORUSAN ENBW EPİAŞ GERÇEKLEŞEN ÜRETİM SENKRONİZASYONU")
    logger.info("Tarih Aralığı: %s -> %s", start_d, end_d)
    logger.info("Toplam Santral Sayısı: %d", len(BORUSAN_PLANTS))
    logger.info("==================================================================")

    all_dfs: List[pd.DataFrame] = []

    # Klasörlerin hazırlandığından emin ol
    ortak_dir = PROJECT_ROOT / "data" / "ortak"
    ortak_dir.mkdir(parents=True, exist_ok=True)
    santraller_dir = PROJECT_ROOT / "data" / "santraller"
    santraller_dir.mkdir(parents=True, exist_ok=True)

    for p in BORUSAN_PLANTS:
        try:
            df_plant = client.fetch_plant_history(p, start_date=start_d, end_date=end_d)
            if not df_plant.empty:
                all_dfs.append(df_plant)

                # Santral özel klasörüne kaydet
                # Klasör adını temizle (Parantezleri kaldırarak ana santral klasörüne eşle)
                folder_name = p["plant_key"].split("(")[0].strip()
                p_dir = santraller_dir / folder_name
                p_dir.mkdir(parents=True, exist_ok=True)
                p_file = p_dir / "epias_generation.parquet"

                # Varsa birleştir
                if p_file.exists():
                    try:
                        df_old = pd.read_parquet(p_file)
                        df_merged = pd.concat([df_old, df_plant]).drop_duplicates(subset=["Timestamp", "Plant_Key"]).sort_values("Timestamp")
                        df_merged.to_parquet(p_file, compression="snappy", index=False)
                    except Exception:
                        df_plant.to_parquet(p_file, compression="snappy", index=False)
                else:
                    df_plant.to_parquet(p_file, compression="snappy", index=False)

                logger.info("   [Dosya Kaydedildi] -> %s (%d satır)", p_file.name, len(df_plant))
        except Exception as e:
            logger.error("[%s] Senkronizasyon hatası: %s", p['epias_name'], e, exc_info=True)

    # 2. Merkezi Birleşik Dosyayı Oluştur / Güncelle
    if all_dfs:
        central_file = ortak_dir / "epias_realtime_generation.parquet"
        df_all = pd.concat(all_dfs, ignore_index=True)
        # Bu koşuda hata alan santralin geçmiş verisi merkezi dosyadan silinmesin:
        # mevcut merkezi parquet varsa yeni verinin altına birleştir (yeni satır öncelikli).
        if central_file.exists():
            try:
                df_existing = pd.read_parquet(central_file)
                if not df_existing.empty:
                    df_all = pd.concat([df_existing, df_all], ignore_index=True)
            except Exception as e:
                logger.warning("Mevcut merkezi EPİAŞ dosyası okunamadı, yalnız yeni veri yazılacak: %s", e)
        # ÖNEMLİ: drop_duplicates, sort_values'tan ÖNCE yapılır. sort_values varsayılan
        # (kararsız) sıralama kullandığından eşit anahtarlarda satır sırası garanti değildir;
        # keep="last" ancak bu sırada yeni satırın kesin öncelikli kalmasını sağlar.
        df_all = (
            df_all.drop_duplicates(subset=["Timestamp", "Plant_Key"], keep="last")
            .sort_values(["Timestamp", "Plant_Key"])
            .reset_index(drop=True)
        )

        df_all.to_parquet(central_file, compression="snappy", index=False)
        file_size_mb = central_file.stat().st_size / (1024 * 1024)

        logger.info("==================================================================")
        logger.info("SENKRONİZASYON BAŞARIYLA TAMAMLANDI!")
        logger.info("Merkezi Dosya: %s", central_file)
        logger.info("Toplam Satır Sayısı: {:,}".format(len(df_all)))
        logger.info("Dosya Boyutu: {:.2f} MB".format(file_size_mb))
        logger.info("Santral Sayısı: %d", df_all['EPIAS_Plant_Name'].nunique())
        logger.info("Zaman Aralığı: %s -> %s", df_all['Timestamp'].min(), df_all['Timestamp'].max())
        logger.info("==================================================================")
        return central_file
    else:
        logger.warning("Hiçbir santralden veri alınamadı.")
        return None


def sync_epias_recent_data(progress_cb=None) -> Dict[str, Any]:
    """
    Son kayit tarihinden EPİAŞ API'nin izin verdigi en guncel tarihe (T-1 / dun 23:00 —
    EPİAŞ (BUS)SEF1149 santral bazli kisiti) kadar tum Borusan EnBW santrallerinin
    saatlik uretim verisini artirimli olarak ceker ve hem santral hem merkezi
    parquet dosyalarini atomik olarak gunceller.
    """
    project_root = Path(__file__).resolve().parent.parent
    central_file = project_root / "data" / "ortak" / "epias_realtime_generation.parquet"
    santraller_dir = project_root / "data" / "santraller"
    central_file.parent.mkdir(parents=True, exist_ok=True)

    end_d = date.today() - timedelta(days=1)

    if central_file.exists():
        df_existing = pd.read_parquet(central_file)
        ts_series = pd.to_datetime(df_existing["Timestamp"])
        max_ts = ts_series.max()
        # Santral bazinda en geri kalmis son saat kontrolu (yarim gun / eksik santral kacmasin)
        plant_max_map = df_existing.assign(_ts=ts_series).groupby("Plant_Key")["_ts"].max()
        expected_keys = [p["plant_key"] for p in BORUSAN_PLANTS]
        missing_any_plant = any(k not in plant_max_map.index for k in expected_keys)
        if missing_any_plant or plant_max_map.empty:
            min_plant_max_ts = None
            start_d = max_ts.date() if pd.notna(max_ts) else date(2026, 1, 1)
        else:
            min_plant_max_ts = plant_max_map.reindex(expected_keys).min()
            start_d = min_plant_max_ts.date() if pd.notna(min_plant_max_ts) else date(2026, 1, 1)
    else:
        df_existing = pd.DataFrame()
        max_ts = None
        min_plant_max_ts = None
        start_d = date(2026, 1, 1)

    # Tum santraller dun 23:00'e kadar tamamsa gereksiz API cagrisi yapmadan cik
    if min_plant_max_ts is not None and pd.notna(min_plant_max_ts):
        if min_plant_max_ts.date() > end_d or (min_plant_max_ts.date() == end_d and min_plant_max_ts.hour >= 23):
            return {
                "updated": False,
                "message": (
                    f"Veriler zaten güncel (Son tarih: {max_ts.strftime('%d.%m.%Y %H:%M')}; "
                    f"EPİAŞ santral bazlı resmi sınır: {end_d.strftime('%d.%m.%Y')} 23:00)."
                ),
                "rows_added": 0,
                "max_ts": max_ts,
                "errors": [],
            }

    if start_d > end_d:
        start_d = end_d

    client = EpiasClient()
    new_dfs: List[pd.DataFrame] = []
    errors: List[str] = []
    total_plants = len(BORUSAN_PLANTS)

    for idx, p in enumerate(BORUSAN_PLANTS, start=1):
        if progress_cb is not None:
            try:
                progress_cb(idx, total_plants, p["epias_name"])
            except Exception:
                pass
        try:
            df_plant = client.fetch_plant_history(p, start_date=start_d, end_date=end_d)
            if not df_plant.empty:
                new_dfs.append(df_plant)
                folder_name = p["plant_key"].split("(")[0].strip()
                p_file = santraller_dir / folder_name / "epias_generation.parquet"
                p_file.parent.mkdir(parents=True, exist_ok=True)
                p_tmp = p_file.with_suffix(".parquet.tmp")
                if p_file.exists():
                    try:
                        df_old = pd.read_parquet(p_file)
                        df_merged = (
                            pd.concat([df_old, df_plant], ignore_index=True)
                            .drop_duplicates(subset=["Timestamp", "Plant_Key"], keep="last")
                            .sort_values("Timestamp")
                            .reset_index(drop=True)
                        )
                        df_merged.to_parquet(p_tmp, compression="snappy", index=False)
                    except Exception:
                        df_plant.to_parquet(p_tmp, compression="snappy", index=False)
                else:
                    df_plant.to_parquet(p_tmp, compression="snappy", index=False)
                os.replace(p_tmp, p_file)
        except Exception as e:
            logger.error("[%s] EPİAŞ senkronizasyon hatası: %s", p["epias_name"], e)
            errors.append(f"{p['epias_name']}: {e}")

    if not new_dfs:
        return {
            "updated": False,
            "message": "EPİAŞ API'den yeni kayıt alınamadı." + (f" Hatalar: {'; '.join(errors[:3])}" if errors else ""),
            "rows_added": 0,
            "max_ts": max_ts,
            "errors": errors,
        }

    df_new_all = pd.concat(new_dfs, ignore_index=True)
    before_n = len(df_existing)
    if not df_existing.empty:
        df_final = (
            pd.concat([df_existing, df_new_all], ignore_index=True)
            .drop_duplicates(subset=["Timestamp", "Plant_Key"], keep="last")
            .sort_values(["Timestamp", "Plant_Key"])
            .reset_index(drop=True)
        )
    else:
        df_final = df_new_all.sort_values(["Timestamp", "Plant_Key"]).reset_index(drop=True)

    tmp_path = central_file.with_suffix(".parquet.tmp")
    df_final.to_parquet(tmp_path, compression="snappy", index=False)
    os.replace(tmp_path, central_file)

    new_max_ts = pd.to_datetime(df_final["Timestamp"]).max()
    rows_added = max(0, len(df_final) - before_n)
    return {
        "updated": True,
        "message": f"EPİAŞ verileri güncellendi ({start_d.strftime('%d.%m.%Y')} → {end_d.strftime('%d.%m.%Y')}): +{rows_added:,} yeni saatlik kayıt eklendi.",
        "rows_added": rows_added,
        "max_ts": new_max_ts,
        "errors": errors,
    }


if __name__ == "__main__":
    run_full_sync()
