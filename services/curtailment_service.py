"""
Curtailment & Derate Instruction Service
Kısıntı ve Derate Talimatları Yönetim Servisi

Bu servis:
1. `data/ortak/curtailment_intervals.parquet` dosyasını okur, yazar ve günceller.
2. EPİAŞ Şeffaflık 2.0 API'sinden (Gerçekleşen Üretim ve YAT / Down Regulation siparişleri) verileri otomatik çeker.
3. SCADA ve EPİAŞ verilerini çaprazlayarak kısıntı kaybını (MWh) matematiksel olarak otomatik hesaplar.
4. Kullanıcının elle girmesi gereken yükü asgariye indirir (Minimum Manual Input).
"""
import os
import shutil
import datetime
import logging
from typing import Dict, Any, List, Optional, Tuple
import pandas as pd
from infrastructure.cache import safe_cache_data

from config.data_paths import oku_ortak
from config.plant_registry import list_plants

logger = logging.getLogger(__name__)

from utils.time_helpers import istanbul_now as _istanbul_now


PARQUET_FILE = "curtailment_intervals.parquet"
EXCEL_FILE = "Talimat Kaynaklı Üretim Kayıpları (2).xlsx"

VALID_TALIMAT_TURLERI = [
    "YAT TALİMATI",
    "Enerji Ticaret Curtailment",
    "YAL TALİMATI",
    "Sistem Kullanım Anlaşması Kapsamında Kısıntı",
    "Frekans Kısıntısı",
    "Dahili Sıcaklık Derate",
    "Gürültü Kısıntısı (NRO)",
    "Kuş / Çevre Kısıntısı",
    "Trafo / Şebeke Kısıtı",
    "Diğer Operasyonel Kısıntı"
]


def get_parquet_path() -> str:
    """Merkezi parquet dosya yolunu döner."""
    return str(oku_ortak(PARQUET_FILE))


@safe_cache_data(show_spinner=False, max_entries=2)
def _load_curtailment_parquet_cached(p_path: str, file_mtime: float) -> pd.DataFrame:
    """Parquet dosyasını mtime anahtarıyla önbellekleyerek okur (~0 ms cache hit)."""
    del file_mtime  # cache invalidation key
    df = pd.read_parquet(p_path)
    df["start_dt"] = pd.to_datetime(df["start_dt"], errors="coerce")
    df["end_dt"] = pd.to_datetime(df["end_dt"], errors="coerce")
    return df


def load_curtailment_dataframe() -> pd.DataFrame:
    """Parquet dosyasından tüm talimat kayıtlarını (mtime önbellekli) okur."""
    p_path = get_parquet_path()
    if not os.path.exists(p_path):
        return pd.DataFrame(columns=[
            "sheet_name", "start_dt", "end_dt", "tarih", "baslangic_saat", "bitis_saat",
            "possible_power_mwh", "kgup_mwh", "yat_talimati_mwh", "enerji_ticaret_curtailment_mwh",
            "yal_talimati_mwh", "osos_uretim_mwh", "talimat_suresi_saat", "saatlik_kayip_mwh",
            "yat_kgup_orani", "uyari", "talimat_turu", "kaynak"
        ])
    try:
        mtime = os.path.getmtime(p_path)
        return _load_curtailment_parquet_cached(p_path, mtime)
    except Exception as e:
        logger.error(f"curtailment_intervals.parquet okunamadı: {e}")
        return pd.DataFrame()


def _event_mtimes_sig() -> str:
    """İlgili rüzgâr santrallerinin event.parquet mtime parmak izi (önbellek anahtarı)."""
    import hashlib

    try:
        from config.plant_registry import list_plants
        from config.data_paths import oku_event
    except Exception:
        return ""
    parts = []
    try:
        for p in list_plants():
            pid = str((p or {}).get("id", "") or "").strip()
            if not pid:
                continue
            try:
                ep = str(oku_event(pid))
            except Exception:
                continue
            if os.path.exists(ep):
                try:
                    parts.append(f"{pid}={os.path.getmtime(ep):.0f}")
                except OSError:
                    continue
    except Exception:
        return ""
    if not parts:
        return ""
    return hashlib.sha1("|".join(sorted(parts)).encode("utf-8")).hexdigest()[:16]


def load_reconciled_curtailment_dataframe() -> pd.DataFrame:
    """
    Tüm talimat kayıtlarını aktif/geçmiş majör komponent duruşlarıyla 2 kademeli
    (SCADA + Güç Eğrisi → MW Ağırlıklı Oran) uzlaştırılmış olarak (mtime önbellekli) döner.
    Ham brüt sütunlar korunur; ek olarak `major_cakisma_dusum_mwh` ve `net_talimat_kayip_mwh` eklenir.
    Normal arıza/bakım düşümü (`include_routine_faults=True`) dahildir.
    """
    from services.curtailment_major_reconciler import load_reconciled_curtailment_cached

    p_path = get_parquet_path()
    if not os.path.exists(p_path):
        return load_curtailment_dataframe()
    try:
        c_mtime = os.path.getmtime(p_path)
        m_path = str(oku_ortak("major_downtimes.db"))
        m_mtime = os.path.getmtime(m_path) if os.path.exists(m_path) else 0.0
        wal_path = m_path + "-wal"
        if os.path.exists(wal_path):
            m_mtime = max(m_mtime, os.path.getmtime(wal_path))
        return load_reconciled_curtailment_cached(p_path, c_mtime, m_path, m_mtime, _event_mtimes_sig())
    except Exception as exc:
        logger.warning("Majör-talimat uzlaştırması atlandı, ham veri dönülüyor: %s", exc)
        return load_curtailment_dataframe()


def _backup_parquet(p_path: str):
    """Parquet dosyasının üzerine yazmadan önce zaman damgalı yedek alır."""
    if os.path.exists(p_path):
        try:
            backup_dir = os.path.join(os.path.dirname(p_path), "backups")
            os.makedirs(backup_dir, exist_ok=True)
            ts = _istanbul_now().strftime("%Y%m%d_%H%M%S")
            backup_file = os.path.join(backup_dir, f"curtailment_intervals_backup_{ts}.parquet")
            shutil.copy2(p_path, backup_file)
            logger.info(f"Yedek alındı: {backup_file}")
        except Exception as e:
            logger.warning(f"Yedek alınamadı: {e}")


def clear_curtailment_caches():
    """Yalnızca YAT/kısıntı ile ilişkili önbellekleri hedefli temizler."""
    for fn_name in ("_load_curtailment_parquet_cached", "fetch_epias_generation_for_window", "fetch_epias_yat_orders"):
        fn = globals().get(fn_name)
        if fn is not None and hasattr(fn, "clear"):
            try:
                fn.clear()
            except Exception:
                pass
    for mod_path, fn_name in (
        ("loaders.metadata_loader", "load_curtailment_intervals"),
        ("services.curtailment_major_reconciler", "load_reconciled_curtailment_cached"),
    ):
        try:
            mod = __import__(mod_path, fromlist=[fn_name])
            fn = getattr(mod, fn_name, None)
            if fn is not None and hasattr(fn, "clear"):
                fn.clear()
        except Exception:
            pass


def _find_borusan_plants(santral_adi: str) -> List[Dict[str, Any]]:
    """Santral adını BORUSAN_PLANTS içindeki tüm eşleşen EPİAŞ kayıtlarıyla eşleştirir (örn. Kıyıköy = Kırklareli + Tekirdağ)."""
    from services.epias_service import BORUSAN_PLANTS
    s_clean = santral_adi.lower().replace("ı", "i").replace("ğ", "g").replace("ü", "u").replace("ş", "s").replace("ö", "o").replace("ç", "c").strip()
    matches = []
    for p in BORUSAN_PLANTS:
        epias_name_clean = p["epias_name"].lower().replace("ı", "i").replace("ğ", "g").replace("ü", "u").replace("ş", "s").replace("ö", "o").replace("ç", "c")
        key_clean = p["plant_key"].lower().replace("ı", "i").replace("ğ", "g").replace("ü", "u").replace("ş", "s").replace("ö", "o").replace("ç", "c")
        if s_clean in epias_name_clean or s_clean in key_clean or key_clean in s_clean:
            matches.append(p)
    return matches


def _find_borusan_plant(santral_adi: str) -> Optional[Dict[str, Any]]:
    """Geriye uyumluluk için ilk eşleşen EPİAŞ santral kaydını döner."""
    matches = _find_borusan_plants(santral_adi)
    return matches[0] if matches else None


@safe_cache_data(ttl=300, max_entries=8, show_spinner=False)
def fetch_epias_generation_for_window(santral_adi: str, start_dt: datetime.datetime, end_dt: datetime.datetime) -> Dict[str, Any]:
    """
    EPİAŞ Şeffaflık platformundan seçilen santral ve zaman aralığı için gerçekleşen saatlik üretimleri çeker.
    Önce yerel `epias_realtime_generation.parquet` tablosuna bakar; yoksa veya yeniyse EPİAŞ API'sine canlı sorgu atar.
    """
    res = {
        "found": False,
        "total_mwh": 0.0,
        "hourly": [],
        "source": "None",
        "plant_name": santral_adi
    }

    # 1. Önce yerel parquet'ten ara
    local_pq = str(oku_ortak("epias_realtime_generation.parquet"))
    p_infos = _find_borusan_plants(santral_adi)
    p_info = p_infos[0] if p_infos else None
    p_key = p_info["plant_key"] if p_info else santral_adi

    if os.path.exists(local_pq):
        try:
            df_ep = pd.read_parquet(local_pq)
            # Zaman aralığı filtresi
            s_ts = pd.to_datetime(start_dt)
            e_ts = pd.to_datetime(end_dt)
            
            # Timezone uyumluluğu
            if df_ep["Timestamp"].dt.tz is not None and s_ts.tzinfo is None:
                df_ep["Timestamp_naive"] = df_ep["Timestamp"].dt.tz_localize(None)
            else:
                df_ep["Timestamp_naive"] = df_ep["Timestamp"]

            # Santral filtresi
            p_clean = santral_adi.lower().replace("ı", "i").replace("ğ", "g").replace("ü", "u").replace("ş", "s").replace("ö", "o").replace("ç", "c").strip()
            mask_plant = df_ep["Plant_Key"].str.lower().str.replace("ı", "i").str.contains(p_clean, na=False) | \
                         df_ep["EPIAS_Plant_Name"].str.lower().str.replace("ı", "i").str.contains(p_clean, na=False)
            
            mask_date = (df_ep["Timestamp_naive"] >= s_ts) & (df_ep["Timestamp_naive"] <= e_ts)
            sub = df_ep[mask_plant & mask_date]
            if not sub.empty:
                # Bölünmüş EPİAŞ santralleri (örn. Kıyıköy Kırklareli + Tekirdağ) için aynı saatleri topla
                sub_agg = sub.groupby("Timestamp_naive", as_index=False)["Generation_MWh"].sum().sort_values("Timestamp_naive")
                tot = float(sub_agg["Generation_MWh"].sum())
                hourly_list = [{"time": str(t), "mwh": float(m)} for t, m in zip(sub_agg["Timestamp_naive"], sub_agg["Generation_MWh"])]
                res["found"] = True
                res["total_mwh"] = round(tot, 2)
                res["hourly"] = hourly_list
                res["source"] = "EPİAŞ Arşivi (Parquet)"
                return res
        except Exception as e:
            logger.debug(f"Yerel EPİAŞ parquet sorgulanamadı: {e}")

    # 2. Yerelde yoksa veya çok yeniyse (bugün/dün) canlı EPİAŞ API'sine sor
    if p_infos:
        try:
            from services.epias_service import EpiasClient
            client = EpiasClient()
            s_iso = start_dt.strftime("%Y-%m-%dT%H:00:00+03:00")
            e_iso = end_dt.strftime("%Y-%m-%dT%H:59:59+03:00")
            hourly_map: Dict[str, float] = {}
            for p_rec in p_infos:
                items = client.fetch_chunk(p_rec["power_plant_id"], s_iso, e_iso) or []
                for it in items:
                    hr = str(it.get("hour", ""))
                    hourly_map[hr] = hourly_map.get(hr, 0.0) + float(it.get("total", 0.0) or 0.0)
            if hourly_map:
                tot = sum(hourly_map.values())
                res["found"] = True
                res["total_mwh"] = round(tot, 2)
                res["hourly"] = [{"time": hr, "mwh": val} for hr, val in sorted(hourly_map.items())]
                res["source"] = "EPİAŞ Şeffaflık (Canlı API)"
                return res
        except Exception as ex_live:
            logger.warning(f"EPİAŞ canlı üretim çekilemedi: {ex_live}")

    return res


@safe_cache_data(ttl=300, max_entries=8, show_spinner=False)
def fetch_epias_yat_orders(start_dt: datetime.datetime, end_dt: datetime.datetime) -> Dict[str, Any]:
    """
    EPİAŞ Şeffaflık'tan Dengeleme Güç Piyasası (DGP) Yük Atma (YAT) Talimat özetlerini çeker.
    Seçilen saat diliminde sistem genelinde YAT talimatı verilip verilmediğini doğrular.
    """
    res = {
        "yat_active": False,
        "total_down_mw": 0.0,
        "zero_coded_mw": 0.0,
        "active_hours": [],
        "details": ""
    }
    try:
        from services.epias_service import EpiasClient
        client = EpiasClient()
        tgt = client.get_tgt()
        headers = {
            "TGT": tgt,
            "Accept": "application/json",
            "Content-Type": "application/json"
        }
        payload = {
            "startDate": start_dt.strftime("%Y-%m-%dT00:00:00+03:00"),
            "endDate": end_dt.strftime("%Y-%m-%dT23:59:59+03:00")
        }
        url = "https://seffaflik.epias.com.tr/electricity-service/v1/markets/bpm/data/order-summary-down"
        resp = client.session.post(url, headers=headers, json=payload, timeout=10)
        if resp.status_code == 200:
            items = resp.json().get("items", [])
            _s_ts = pd.Timestamp(start_dt)
            _e_ts = pd.Timestamp(end_dt)
            active_list = []
            for it in items:
                try:
                    _parts = str(it.get("hour", "0")).split(":")
                    h_val = int(_parts[0])
                    m_val = int(_parts[1]) if len(_parts) > 1 else 0
                except Exception:
                    continue
                # Gece yarısını geçen pencerelerde tarih kaydırılır (22<=h<=2 boş dönmez).
                h_dt = _s_ts.replace(hour=h_val, minute=m_val, second=0, microsecond=0)
                if h_dt < _s_ts - pd.Timedelta(hours=12):
                    h_dt = h_dt + pd.Timedelta(days=1)
                if not (_s_ts <= h_dt < _e_ts):
                    continue
                zero_c = float(it.get("downRegulationZeroCoded", 0.0) or 0.0)
                one_c = float(it.get("downRegulationOneCoded", 0.0) or 0.0)
                two_c = float(it.get("downRegulationTwoCoded", 0.0) or 0.0)
                tot_down = zero_c + one_c + two_c
                if tot_down > 0:
                    active_list.append({
                        "hour": it.get("hour"),
                        "down_mw": tot_down,
                        "zero_coded": zero_c,
                        "delivered": float(it.get("downRegulationDelivered", 0.0) or 0.0)
                    })
            if active_list:
                res["yat_active"] = True
                res["total_down_mw"] = round(sum(a["down_mw"] for a in active_list), 1)
                res["zero_coded_mw"] = round(sum(a["zero_coded"] for a in active_list), 1)
                res["active_hours"] = active_list
                res["details"] = f"Seçili saatlerde TEİAŞ tarafından toplam {res['total_down_mw']:.1f} MW Yük Atma (YAT) talimatı yayınlanmıştır."
    except Exception as e:
        logger.warning(f"EPİAŞ YAT talimatı kontrol hatası: {e}")
    return res


def estimate_smart_curtailment(
    santral_adi: str,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
    limit_mw: float = 0.0,
    epias_gen_mwh: float = 0.0
) -> Dict[str, Any]:
    """
    Santralin nominal kapasitesi, süresi ve EPİAŞ üretimine göre teorik potansiyeli ve kaybı otomatik hesaplar.
    """
    duration_hours = max(0.1, (end_dt - start_dt).total_seconds() / 3600.0)
    
    # Santral kurulu gücü SSOT'tan (services.kpi_engine.KNOWN_CAPACITIES_MW) beslenir;
    # yerel kopya tutulmaz (HES ve RES kesin değerler).
    from services.kpi_engine import KNOWN_CAPACITIES_MW as _SSOT_CAPACITIES_MW
    KNOWN_CAPACITIES = dict(_SSOT_CAPACITIES_MW)
    s_clean = santral_adi.lower().replace("ı", "i").replace("ğ", "g").replace("ü", "u").replace("ş", "s").replace("ö", "o").replace("ç", "c").strip()
    cap_mw = None
    for k, v in KNOWN_CAPACITIES.items():
        if k in s_clean or s_clean in k:
            cap_mw = v
            break

    if cap_mw is None:
        plants_info = list_plants()
        for p in plants_info:
            p_name = p.get("display_name", p.get("id", "")).lower().replace("ı", "i").replace("ğ", "g").replace("ü", "u").replace("ş", "s").replace("ö", "o").replace("ç", "c")
            if s_clean in p_name or p_name in s_clean:
                cap_mw = float(p.get("capacity_mw", 50.0))
                break
    if cap_mw is None:
        cap_mw = 50.0

    # Possible Power Tahmini (uydurma çarpansız alt sınır):
    # - Üretim, fiziksel olarak limitli çalışmanın altına inemez:
    #   possible >= limit_mw * süre.
    # - Tam duruşta (limit 0) giriş anında EPİAŞ gerçekleşmesi baz alınır;
    #   gerçek kayıp, uzlaştırma hattında (SCADA + güç eğrisi) hesaplanır.
    possible_mwh = round(max(float(epias_gen_mwh), float(limit_mw or 0.0) * duration_hours), 2)

    # Otomatik Kayıp Hesabı:
    if limit_mw > 0:
        # Limitli çalışma: (Possible - Limitli Üretim)
        kayip_mwh = round(max(0.0, possible_mwh - (limit_mw * duration_hours)), 2)
    else:
        # Tam duruş veya şebeke kısıntısı: (Possible - Fiili Üretim)
        kayip_mwh = round(max(0.0, possible_mwh - epias_gen_mwh), 2)

    return {
        "capacity_mw": cap_mw,
        "duration_hours": round(duration_hours, 2),
        "possible_mwh": possible_mwh,
        "estimated_loss_mwh": kayip_mwh
    }


def _norm_talimat_turu(talimat_turu: str) -> str:
    """Türkçe büyük/küçük harf (İ/I/ı, Ş/ş, Ğ/ğ...) güvenli ASCII normalizasyonu."""
    tr_map = str.maketrans({
        "İ": "i", "I": "i", "ı": "i",
        "Ğ": "g", "ğ": "g",
        "Ü": "u", "ü": "u",
        "Ş": "s", "ş": "s",
        "Ö": "o", "ö": "o",
        "Ç": "c", "ç": "c",
    })
    return str(talimat_turu or "").translate(tr_map).lower().strip()


def calculate_curtailment_loss_exact(
    talimat_turu: str,
    possible_mwh: float,
    kgup_mwh: float,
    talimat_mw: float,
    osos_mwh: float,
    sure_saat: float = 1.0
) -> Tuple[float, str]:
    """
    Excel K3 formülünün kuralına göre resmi Talimat Kaybını (MWh) hesaplar.
    D - I (Possible - OSOS) talimatsız serbest sapmadır; TALİMAT KAYBI OLARAK SAYILMAZ (0.0 MWh).
    """
    tur_n = _norm_talimat_turu(talimat_turu)

    # 1. YAT TALİMATI Durumu:
    if "yat" in tur_n:
        # F = talimat_mw (Yük Atma miktarı MW)
        # Hedef = KGÜP - YAT = (E - F)
        hedef = max(0.0, kgup_mwh - talimat_mw)
        if possible_mwh < hedef:
            return 0.0, "Üretim Kaybı Yoktur"
        else:
            kayip = (possible_mwh - hedef) * sure_saat
            return max(0.0, round(kayip, 2)), f"{kayip:.2f}"

    # 2. Enerji Ticareti / TEİAŞ Derate / Kısıntı / Trafo-Şebeke Kısıtı Durumu:
    elif any(k in tur_n for k in ("enerji ticaret", "curtailment", "derate", "kisinti", "kisit")):
        # G = talimat_mw (İzin verilen güç sınırı MW)
        g_sinir = talimat_mw
        if possible_mwh < g_sinir or (osos_mwh > 0 and possible_mwh < osos_mwh):
            return 0.0, "Üretim Kaybı Yoktur"
        else:
            kayip = (possible_mwh - g_sinir) * sure_saat
            return max(0.0, round(kayip, 2)), f"{kayip:.2f}"

    # 3. YAL TALİMATI Durumu:
    elif "yal" in tur_n:
        return 0.0, "YAL Talimatı Uygulanmıştır"

    # 4. Talimat Yok / Diğer Serbest Sapmalar (D - I talimat kaybı DEĞİLDİR!):
    else:
        return 0.0, "Üretim Kaybı Yoktur"


def add_curtailment_entry(
    santral_adi: str,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
    talimat_turu: str,
    kayip_mwh: float = 0.0,
    kgup_mwh: float = 0.0,
    talimat_mwh: float = 0.0,
    possible_power_mwh: float = 0.0,
    osos_uretim_mwh: float = 0.0,
    aciklama: str = "",
    ekleyen_kullanici: str = "Saha Operatörü",
    tur_turu: str = "Tümü"
) -> Tuple[bool, str]:
    """Yeni bir kısıntı/derate kaydını parquet'e yazar ve önbellekleri temizler."""
    if not santral_adi:
        return False, "Santral adı boş olamaz."
    if start_dt >= end_dt:
        return False, "Bitiş zamanı başlangıç zamanından sonra olmalıdır."
    if (end_dt - start_dt).total_seconds() > 3600.0 + 1e-6:
        return False, "Talimat süresi en fazla 1 saat (60 dk) olabilir. 1 saati aşan talimatları saatlik dilimler halinde giriniz."
    if talimat_turu not in VALID_TALIMAT_TURLERI and not talimat_turu.strip():
        return False, "Geçerli bir talimat türü seçilmelidir."

    p_path = get_parquet_path()
    _backup_parquet(p_path)

    df = load_curtailment_dataframe()

    s_dt = pd.to_datetime(start_dt)
    e_dt = pd.to_datetime(end_dt)
    duration_hours = max(0.1, (e_dt - s_dt).total_seconds() / 3600.0)

    tur_n = _norm_talimat_turu(talimat_turu)
    yat_val = talimat_mwh if "yat" in tur_n else None
    enerji_val = talimat_mwh if any(k in tur_n for k in ("enerji ticaret", "curtailment", "derate", "kisinti", "kisit")) else None
    yal_val = talimat_mwh if "yal" in tur_n else None

    # Possible Power ve OSOS değerleri doğrudan kaydedilir
    pos_val = float(possible_power_mwh) if possible_power_mwh > 0 else (float(kgup_mwh + kayip_mwh) if (kgup_mwh > 0 or kayip_mwh > 0) else None)
    osos_val = float(osos_uretim_mwh) if osos_uretim_mwh > 0 else (float(max(0.0, kgup_mwh - kayip_mwh)) if (kgup_mwh > 0 and kayip_mwh > 0) else None)

    yeni_satir = {
        "sheet_name": str(santral_adi).strip(),
        "start_dt": s_dt,
        "end_dt": e_dt,
        "tarih": int(s_dt.timestamp() * 1_000_000),
        "baslangic_saat": float(s_dt.hour + s_dt.minute / 60.0),
        # 23:00-00:00 bitişi 0.0 değil 24.0 kaydedilir.
        "bitis_saat": float(24.0 if (e_dt.hour == 0 and e_dt.minute == 0 and e_dt.normalize() > s_dt.normalize()) else (e_dt.hour + e_dt.minute / 60.0)),
        "possible_power_mwh": pos_val,
        "kgup_mwh": float(kgup_mwh) if kgup_mwh > 0 else None,
        "yat_talimati_mwh": yat_val,
        "enerji_ticaret_curtailment_mwh": enerji_val,
        "yal_talimati_mwh": yal_val,
        "osos_uretim_mwh": osos_val,
        "talimat_suresi_saat": round(duration_hours, 2),
        "saatlik_kayip_mwh": float(kayip_mwh) if kayip_mwh > 0 else None,
        "yat_kgup_orani": f"Talimat: {talimat_mwh:.1f} MW" if talimat_mwh > 0 else "Manuel / EPİAŞ Otomasyon",
        "uyari": str(aciklama).strip() if aciklama else f"Ekleyen: {ekleyen_kullanici} | Türbin: {tur_turu}",
        "talimat_turu": str(talimat_turu).strip(),
        "kaynak": f"web_form ({ekleyen_kullanici})"
    }

    df_yeni = pd.DataFrame([yeni_satir])
    if df.empty:
        df_toplam = df_yeni
    else:
        df_toplam = pd.concat([df, df_yeni], ignore_index=True)

    df_toplam = df_toplam.sort_values(by=["start_dt", "sheet_name"]).reset_index(drop=True)
    os.makedirs(os.path.dirname(os.path.abspath(p_path)), exist_ok=True)
    from infrastructure.parquet_store import save_parquet_atomic
    save_parquet_atomic(df_toplam, p_path)

    clear_curtailment_caches()
    return True, f"'{santral_adi}' için {duration_hours:.1f} saatlik {talimat_turu} talimatı başarıyla kaydedildi."


def update_curtailment_entry(
    index: int,
    santral_adi: str,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
    talimat_turu: str,
    kayip_mwh: float = 0.0,
    kgup_mwh: float = 0.0,
    talimat_mwh: float = 0.0,
    possible_power_mwh: float = 0.0,
    osos_uretim_mwh: float = 0.0,
    aciklama: str = "",
    duzenleyen_kullanici: str = "Saha Operatörü"
) -> Tuple[bool, str]:
    """Mevcut bir kısıntı/derate kaydını yerinde günceller (satır sayısı değişmez).

    Doğrulamalar `add_curtailment_entry` ile birebir aynıdır; satır aynı kanonik
    sütun şemasıyla yazılır, `kaynak` alanı `web_form_edit (...)` damgalanır
    (Excel yenilemesinde `web_form*` koruma kalkanı korur).
    """
    p_path = get_parquet_path()
    df = load_curtailment_dataframe()
    if df.empty or index < 0 or index >= len(df):
        return False, "Düzenlenecek kayıt bulunamadı."
    if not santral_adi:
        return False, "Santral adı boş olamaz."
    if start_dt >= end_dt:
        return False, "Bitiş zamanı başlangıç zamanından sonra olmalıdır."
    if (end_dt - start_dt).total_seconds() > 3600.0 + 1e-6:
        return False, "Talimat süresi en fazla 1 saat (60 dk) olabilir. 1 saati aşan talimatları saatlik dilimler halinde giriniz."
    if talimat_turu not in VALID_TALIMAT_TURLERI and not talimat_turu.strip():
        return False, "Geçerli bir talimat türü seçilmelidir."

    _backup_parquet(p_path)

    s_dt = pd.to_datetime(start_dt)
    e_dt = pd.to_datetime(end_dt)
    duration_hours = max(0.1, (e_dt - s_dt).total_seconds() / 3600.0)

    tur_n = _norm_talimat_turu(talimat_turu)
    yat_val = talimat_mwh if "yat" in tur_n else None
    enerji_val = talimat_mwh if any(k in tur_n for k in ("enerji ticaret", "curtailment", "derate", "kisinti", "kisit")) else None
    yal_val = talimat_mwh if "yal" in tur_n else None

    pos_val = float(possible_power_mwh) if possible_power_mwh > 0 else (float(kgup_mwh + kayip_mwh) if (kgup_mwh > 0 or kayip_mwh > 0) else None)
    osos_val = float(osos_uretim_mwh) if osos_uretim_mwh > 0 else (float(max(0.0, kgup_mwh - kayip_mwh)) if (kgup_mwh > 0 and kayip_mwh > 0) else None)

    _eski_uyari = ""
    try:
        _eski_uyari = str(df.loc[index, "uyari"]) if "uyari" in df.columns and pd.notna(df.loc[index, "uyari"]) else ""
    except Exception:
        _eski_uyari = ""
    if _eski_uyari.lower() in ("nan", "none"):
        _eski_uyari = ""

    df.loc[index, "sheet_name"] = str(santral_adi).strip()
    df.loc[index, "start_dt"] = s_dt
    df.loc[index, "end_dt"] = e_dt
    df.loc[index, "tarih"] = int(s_dt.timestamp() * 1_000_000)
    df.loc[index, "baslangic_saat"] = float(s_dt.hour + s_dt.minute / 60.0)
    # 23:00-00:00 bitişi 0.0 değil 24.0 kaydedilir.
    df.loc[index, "bitis_saat"] = float(24.0 if (e_dt.hour == 0 and e_dt.minute == 0 and e_dt.normalize() > s_dt.normalize()) else (e_dt.hour + e_dt.minute / 60.0))
    df.loc[index, "possible_power_mwh"] = pos_val
    df.loc[index, "kgup_mwh"] = float(kgup_mwh) if kgup_mwh > 0 else None
    df.loc[index, "yat_talimati_mwh"] = yat_val
    df.loc[index, "enerji_ticaret_curtailment_mwh"] = enerji_val
    df.loc[index, "yal_talimati_mwh"] = yal_val
    df.loc[index, "osos_uretim_mwh"] = osos_val
    df.loc[index, "talimat_suresi_saat"] = round(duration_hours, 2)
    df.loc[index, "saatlik_kayip_mwh"] = float(kayip_mwh) if kayip_mwh > 0 else None
    df.loc[index, "yat_kgup_orani"] = f"Talimat: {talimat_mwh:.1f} MW" if talimat_mwh > 0 else "Manuel / EPİAŞ Otomasyon"
    df.loc[index, "uyari"] = str(aciklama).strip() if str(aciklama or "").strip() else (_eski_uyari or f"Düzenleyen: {duzenleyen_kullanici}")
    df.loc[index, "talimat_turu"] = str(talimat_turu).strip()
    df.loc[index, "kaynak"] = f"web_form_edit ({duzenleyen_kullanici})"

    df = df.sort_values(by=["start_dt", "sheet_name"]).reset_index(drop=True)
    from infrastructure.parquet_store import save_parquet_atomic
    save_parquet_atomic(df, p_path)

    clear_curtailment_caches()
    return True, f"'{santral_adi}' için {s_dt:%d.%m %H:%M}-{e_dt:%H:%M} talimatı güncellendi."


def delete_curtailment_entry(index: int) -> Tuple[bool, str]:
    """Belirtilen indeksteki talimat kaydını siler."""
    p_path = get_parquet_path()
    df = load_curtailment_dataframe()
    if df.empty or index < 0 or index >= len(df):
        return False, "Silinecek kayıt bulunamadı."

    _backup_parquet(p_path)
    silinen_bilgi = f"{df.iloc[index]['sheet_name']} ({df.iloc[index]['start_dt']} - {df.iloc[index]['talimat_turu']})"
    df = df.drop(index=index).reset_index(drop=True)
    from infrastructure.parquet_store import save_parquet_atomic
    save_parquet_atomic(df, p_path)

    clear_curtailment_caches()
    return True, f"Talimat kaydı silindi: {silinen_bilgi}"


def duplicate_curtailment_entry(index: int = -1, shift_hours: Optional[float] = None) -> Tuple[bool, str]:
    """
    Belirtilen indeksteki (varsayılan: son) talimatı bir sonraki zaman dilimine kopyalar.
    Örn: 14:00 - 15:00 arasındaki talimatı 15:00 - 16:00 olarak çoğaltır.
    """
    df = load_curtailment_dataframe()
    if df.empty:
        return False, "Kopyalanacak talimat bulunamadı."
    if index == -1 or index >= len(df):
        index = len(df) - 1
    if index < 0 or index >= len(df):
        return False, f"Geçersiz talimat indeksi: {index}"

    row = df.iloc[index]
    old_start = pd.to_datetime(row["start_dt"])
    old_end = pd.to_datetime(row["end_dt"])
    duration = old_end - old_start
    if duration.total_seconds() <= 0:
        duration = datetime.timedelta(hours=1)

    # Yeni başlangıç = eski bitiş
    new_start = old_end
    if shift_hours is not None and shift_hours > 0:
        new_end = new_start + datetime.timedelta(hours=shift_hours)
    else:
        new_end = new_start + duration

    santral = str(row["sheet_name"]).strip()
    tur = str(row["talimat_turu"]).strip()
    sinir = 0.0
    for col_t in ["yat_talimati_mwh", "enerji_ticaret_curtailment_mwh", "yal_talimati_mwh"]:
        if col_t in row and pd.notna(row[col_t]):
            sinir = float(row[col_t])
            break
    kgup = float(row["kgup_mwh"]) if ("kgup_mwh" in row and pd.notna(row["kgup_mwh"])) else 0.0
    pos = float(row["possible_power_mwh"]) if ("possible_power_mwh" in row and pd.notna(row["possible_power_mwh"])) else 0.0
    osos = float(row["osos_uretim_mwh"]) if ("osos_uretim_mwh" in row and pd.notna(row["osos_uretim_mwh"])) else 0.0
    kayip = float(row["saatlik_kayip_mwh"]) if ("saatlik_kayip_mwh" in row and pd.notna(row["saatlik_kayip_mwh"])) else 0.0
    
    eski_uyari = str(row.get("uyari", "")).strip() if pd.notna(row.get("uyari")) else ""
    aciklama = f"{eski_uyari} [Kopya: {new_start:%H:%M}-{new_end:%H:%M}]" if eski_uyari else f"Önceki Saatten Kopyalandı ({new_start:%H:%M}-{new_end:%H:%M})"

    return add_curtailment_entry(
        santral_adi=santral,
        start_dt=new_start.to_pydatetime(),
        end_dt=new_end.to_pydatetime(),
        talimat_turu=tur,
        kayip_mwh=kayip,
        kgup_mwh=kgup,
        talimat_mwh=sinir,
        possible_power_mwh=pos,
        osos_uretim_mwh=osos,
        aciklama=aciklama,
        ekleyen_kullanici="Talimat Kopyalama (+1 Saat)"
    )

