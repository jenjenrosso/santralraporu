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

VALID_TALIMAT_TURLERI = [
    "YAT TALİMATI",
    "Enerji Ticaret Curtailment",
    "Sistem Kullanım Anlaşması (SKA) Kısıntısı",
    "Bölge YTM Sözlü Talimat",
    "YAL TALİMATI",
    "Trafo / Şebeke Kısıtı",
    "Frekans Kısıntısı",
    "Gürültü Kısıntısı (NRO)",
    "Kuş / Çevre Kısıntısı",
    "Dahili Sıcaklık Derate",
    "Diğer Operasyonel Kısıntı",
]

# Lisans gücünden farklı SKA sözleşme tavanı bulunan santraller (Lisans − AK = SKA)
# Diğer santrallerde SKA kısıntısı seçilirse varsayılan olarak lisans gücü gelir; formda değiştirilebilir.
SKA_LIMITS_MW: Dict[str, float] = {
    "saros": 138.0,
    "pelit": 74.3,
    "harmanlik": 50.0,
    "koru": 50.0,
}

HYBRID_SOLAR_PLANTS = {"saros"}


def get_default_ska_limit_mw(santral_adi: str) -> float:
    """Santral için varsayılan SKA tavan gücünü (MW) döner; özel SKA yoksa lisans/kurulu gücü döner."""
    key = _norm_sheet_key(santral_adi)
    for k, val in SKA_LIMITS_MW.items():
        if k in key or key in k:
            return float(val)
    cap, _is_hes = _cap_and_hydro(santral_adi)
    return float(cap) if (cap is not None and cap > 0) else 0.0


def is_hybrid_curtailment_plant(santral_adi: str) -> bool:
    """Santralin RES+GES hibrit olup olmadığını döner (örn. Saros)."""
    key = _norm_sheet_key(santral_adi)
    return any(h in key for h in HYBRID_SOLAR_PLANTS)


def normalize_curtailment_duration_hours(start_dt: datetime.datetime, end_dt: datetime.datetime) -> float:
    """
    Talimat süresini saat cinsinden hesaplar.
    İş kuralı: Tam saatlik giriş `HH:00 -> HH:59` (59 dakika) yapılmışsa uyarı vermeden
    doğrudan `1.00 saat` (60 dk) olarak kabul edilir.
    """
    s_dt = pd.to_datetime(start_dt)
    e_dt = pd.to_datetime(end_dt)
    secs = max(0.0, float((e_dt - s_dt).total_seconds()))
    if s_dt.minute == 0 and s_dt.second == 0 and e_dt.minute == 59 and abs(secs - 3540.0) <= 60.0:
        return 1.0
    return secs / 3600.0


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
    # YAT içeriğine bağlı türetilmiş oturum önbellekleri (performans snapshot + rüzgar hazırlık)
    try:
        import streamlit as st

        _ss = getattr(st, "session_state", None)
        if _ss is not None:
            for _ck in ("_perf_snapshot_cache", "_wind_prep_cache"):
                try:
                    if _ck in _ss:
                        del _ss[_ck]
                except Exception:
                    pass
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
            mask_plant = df_ep["Plant_Key"].str.lower().str.replace("ı", "i").str.contains(p_clean, na=False, regex=False) | \
                         df_ep["EPIAS_Plant_Name"].str.lower().str.replace("ı", "i").str.contains(p_clean, na=False, regex=False)
            
            # [s_ts.floor("h"), e_ts) yarı-açık aralığı:
            # 12:00–13:00 talimatında 13:00 (sonraki saat) çift toplanmaz; 12:15–12:45 ise 12:00 saatini yakalar.
            s_floor = s_ts.floor("h")
            e_bound = e_ts if e_ts > s_ts else (s_floor + pd.Timedelta(hours=1))
            mask_date = (df_ep["Timestamp_naive"] >= s_floor) & (df_ep["Timestamp_naive"] < e_bound)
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
            end_eff = (end_dt - datetime.timedelta(seconds=1)) if end_dt > start_dt else end_dt
            e_iso = end_eff.strftime("%Y-%m-%dT%H:59:59+03:00")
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


def is_set_limit_talimat(talimat_turu: str) -> bool:
    """Verilen talimat türünün 'Max Set Değeri (MW)' tabanlı kısıntı olup olmadığını döner."""
    tur_n = _norm_talimat_turu(talimat_turu)
    if "yat" in tur_n or "yal" in tur_n:
        return False
    return any(
        k in tur_n
        for k in (
            "enerji ticaret",
            "curtailment",
            "ska",
            "sistem kullanim",
            "bolge ytm",
            "sozlu",
            "derate",
            "kisinti",
            "kisit",
            "kgup",
        )
    )


def requires_mandatory_note(talimat_turu: str) -> bool:
    """Sözlü/telefonla verilen talimatlarda denetim izi için açıklama zorunludur."""
    tur_n = _norm_talimat_turu(talimat_turu)
    return ("bolge ytm" in tur_n) or ("sozlu" in tur_n)


def calculate_curtailment_loss_detailed(
    talimat_turu: str,
    possible_mwh: float,
    kgup_mwh: float,
    talimat_mw: float,
    osos_mwh: float,
    sure_saat: float = 1.0,
    ges_possible_mw: float = 0.0,
) -> Dict[str, Any]:
    """
    Kilitli resmi Talimat Kaybı Motoru (Çift Çıktı + Birim Koruması + Limit Aşım Denetimi).

    Birimler:
      - `possible_mwh` (+ opsiyonel `ges_possible_mw`): Etkin/Emre Amade Potansiyel Güç `P_eff` (MW)
      - `kgup_mwh`, `talimat_mw`: Güç / saatlik hedef (MW)
      - `osos_mwh`: Fiili sayaç üretimi (MWh); ortalama güç `OSOS_ort = OSOS / Süre` (MW) ile kıyaslanır.
      - `sure_saat`: Talimat süresi (`0 < Süre ≤ 1.0`, `HH:00–HH:59` = `1.00 sa`)

    Döner:
      - `talimat_kayip_mwh`: Ana kilitli sütun = `max(0, P_eff − L_hedef) × Süre`
      - `fiili_kayip_mwh`: Denetim sütunu = `max(0, P_eff − max(L_hedef, OSOS_ort)) × Süre`
      - `hedef_mw`: Hesaplanan tavan güç `L_hedef` (MW) veya None
      - `osos_ort_mw`: Süreye normalize fiili ortalama güç (MW)
      - `limit_asildi`: Tam saatlik kayıtlarda (`Süre >= 0.98`) `OSOS > L_hedef × 1.02` ise True
      - `limit_asim_mwh`: Aşım miktarı (MWh)
      - `label`: Okunabilir sonuç etiketi
    """
    tur_n = _norm_talimat_turu(talimat_turu)
    sure = max(0.0, min(1.0, float(sure_saat or 0.0)))
    p_eff = max(0.0, float(possible_mwh or 0.0)) + max(0.0, float(ges_possible_mw or 0.0))
    kgup = max(0.0, float(kgup_mwh or 0.0))
    tmw = max(0.0, float(talimat_mw or 0.0))
    osos = max(0.0, float(osos_mwh or 0.0))
    osos_ort_mw = (osos / sure) if sure > 1e-6 else osos

    hedef_mw: Optional[float] = None
    if "yat" in tur_n:
        hedef_mw = max(0.0, kgup - tmw)
    elif "yal" in tur_n:
        return {
            "talimat_kayip_mwh": 0.0,
            "fiili_kayip_mwh": 0.0,
            "hedef_mw": None,
            "osos_ort_mw": round(osos_ort_mw, 2),
            "limit_asildi": False,
            "limit_asim_mwh": 0.0,
            "label": "YAL Talimatı Uygulanmıştır",
        }
    elif "kgup" in tur_n and ("uy" in tur_n or "talimat" in tur_n) and tmw <= 0.0:
        hedef_mw = kgup
    elif is_set_limit_talimat(talimat_turu):
        hedef_mw = tmw
    else:
        return {
            "talimat_kayip_mwh": 0.0,
            "fiili_kayip_mwh": 0.0,
            "hedef_mw": None,
            "osos_ort_mw": round(osos_ort_mw, 2),
            "limit_asildi": False,
            "limit_asim_mwh": 0.0,
            "label": "Üretim Kaybı Yoktur",
        }

    # Talimat Hedefi Kaybı (Ana kilitli formül)
    if p_eff <= hedef_mw or sure <= 0.0:
        talimat_kayip = 0.0
    else:
        talimat_kayip = round(max(0.0, (p_eff - hedef_mw) * sure), 2)

    # Fiili Kayıp (OSOS gerçekleşmesi hedefi aştıysa gerçekten kaybedilen enerji)
    l_fiili = max(hedef_mw, osos_ort_mw) if osos > 0.0 else hedef_mw
    if p_eff <= l_fiili or sure <= 0.0:
        fiili_kayip = 0.0
    else:
        fiili_kayip = round(max(0.0, (p_eff - l_fiili) * sure), 2)

    # Limit aşım denetimi: yalnızca tam saatlik (~1 sa) ve girdileri doldurulmuş kayıtlarda anlamlı kıyas yapılır
    is_full_hour = sure >= 0.98
    has_active_inputs = (p_eff > 0.0) and ((kgup > 0.0) if ("yat" in tur_n) else True)
    limit_asildi = False
    limit_asim_mwh = 0.0
    if is_full_hour and has_active_inputs and osos > 0.0 and hedef_mw is not None:
        tol = max(hedef_mw * 0.02, 0.5)
        if osos > (hedef_mw + tol):
            limit_asildi = True
            limit_asim_mwh = round(osos - hedef_mw, 2)

    label = f"{talimat_kayip:.2f}" if talimat_kayip > 0.0 else "Üretim Kaybı Yoktur"
    return {
        "talimat_kayip_mwh": talimat_kayip,
        "fiili_kayip_mwh": fiili_kayip,
        "hedef_mw": round(hedef_mw, 2),
        "osos_ort_mw": round(osos_ort_mw, 2),
        "limit_asildi": limit_asildi,
        "limit_asim_mwh": limit_asim_mwh,
        "label": label,
    }


def calculate_curtailment_loss_exact(
    talimat_turu: str,
    possible_mwh: float,
    kgup_mwh: float,
    talimat_mw: float,
    osos_mwh: float,
    sure_saat: float = 1.0,
    ges_possible_mw: float = 0.0,
) -> Tuple[float, str]:
    """
    Kilitli resmi Talimat Kaybını (MWh) hesaplar (geriye uyumlu 2'li dönüş sarmalayıcısı).
    D - I (Possible - OSOS) talimatsız serbest sapmadır; TALİMAT KAYBI OLARAK SAYILMAZ (0.0 MWh).
    """
    det = calculate_curtailment_loss_detailed(
        talimat_turu=talimat_turu,
        possible_mwh=possible_mwh,
        kgup_mwh=kgup_mwh,
        talimat_mw=talimat_mw,
        osos_mwh=osos_mwh,
        sure_saat=sure_saat,
        ges_possible_mw=ges_possible_mw,
    )
    return float(det["talimat_kayip_mwh"]), str(det["label"])


def fetch_auto_fill_for_curtailment_window(
    santral_adi: str,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
) -> Dict[str, Any]:
    """
    Seçili santral ve 1 saatlik pencere için:
      1) EPİAŞ Şeffaflık / yerel parquet'ten gerçek `OSOS (MWh)` değerini,
      2) Santralin `scada.parquet` dosyasında o saat varsa dar okumayla `Emre Amade Possible (MW)`
         değerini hesaplayıp döner.
    SCADA verisi o tarih için henüz yüklenmemişse uydurma tahmin üretmez, şeffaf not döner.
    """
    out: Dict[str, Any] = {
        "osos_mwh": None,
        "osos_source": None,
        "scada_possible_mw": None,
        "scada_available": False,
        "ges_possible_mw": None,
        "note": "",
    }
    ep = fetch_epias_generation_for_window(santral_adi, start_dt, end_dt)
    if ep.get("found"):
        out["osos_mwh"] = round(float(ep.get("total_mwh") or 0.0), 2)
        out["osos_source"] = ep.get("source")

    # SCADA'da o pencere var mı (hafif dar okuma: yalnızca zaman + rüzgar + sıcaklık + ActivePower + türbin)
    try:
        from services.curtailment_major_reconciler import resolve_plant_identity
        from config.data_paths import oku_scada
        import pyarrow.parquet as pq
        import numpy as _np

        pid, _cap = resolve_plant_identity(santral_adi)
        sc_path = str(oku_scada(pid)) if pid else ""
        if sc_path and os.path.exists(sc_path):
            schema_names = list(pq.ParquetFile(sc_path).schema.names)
            t_col = next((c for c in ("PCTimeStamp", "Timestamp", "Time") if c in schema_names), None)
            w_col = next((c for c in ("WindSpeed_ms", "WindSpeed") if c in schema_names), None)
            p_col = next((c for c in ("ActivePower_kW", "Power_kW") if c in schema_names), None)
            tb_col = next((c for c in ("Turbine", "Turbine_ID") if c in schema_names), None)
            if t_col and w_col and tb_col:
                read_cols = [c for c in (t_col, tb_col, w_col, p_col, "Gap_Filled") if c and c in schema_names]
                s_ts = pd.Timestamp(start_dt)
                e_ts = pd.Timestamp(end_dt)
                # PyArrow predicate pushdown ile yalnızca o 1 saatlik dilimi oku (RAM dostu)
                try:
                    df_sc = pd.read_parquet(
                        sc_path,
                        columns=read_cols,
                        filters=[(t_col, ">=", s_ts - pd.Timedelta(minutes=10)), (t_col, "<", e_ts + pd.Timedelta(minutes=10))],
                        use_threads=False,
                    )
                except Exception:
                    df_sc = pd.read_parquet(sc_path, columns=read_cols, use_threads=False)
                if not df_sc.empty:
                    ts = pd.to_datetime(df_sc[t_col], errors="coerce")
                    if isinstance(ts.dtype, pd.DatetimeTZDtype):
                        ts = ts.dt.tz_localize(None)
                    m_win = (ts >= s_ts) & (ts < e_ts)
                    if "Gap_Filled" in df_sc.columns:
                        m_win &= ~df_sc["Gap_Filled"].fillna(False).astype(bool)
                    sub = df_sc.loc[m_win]
                    if not sub.empty:
                        from loaders.metadata_loader import load_power_curve_master

                        mapping_all, curves = load_power_curve_master()
                        plant_map = (mapping_all or {}).get(pid, {}) or {}
                        curves = curves or {}
                        default_curve = next(iter(curves.values()), None)

                        def _curve_xy(crv):
                            if isinstance(crv, pd.DataFrame) and len(crv.columns) >= 2 and not crv.empty:
                                return (
                                    pd.to_numeric(crv.iloc[:, 0], errors="coerce").to_numpy(dtype=float),
                                    pd.to_numeric(crv.iloc[:, 1], errors="coerce").to_numpy(dtype=float),
                                )
                            if isinstance(crv, dict) and crv.get("ws") is not None and crv.get("kw") is not None:
                                return _np.asarray(crv["ws"], dtype=float), _np.asarray(crv["kw"], dtype=float)
                            return None, None

                        sub_ts = pd.to_datetime(sub[t_col], errors="coerce")
                        tot_kw_per_slice = []
                        for _, grp in sub.groupby(sub_ts):
                            sl_kw = 0.0
                            for _, r in grp.iterrows():
                                ws_v = float(pd.to_numeric(r.get(w_col), errors="coerce") or 0.0)
                                tb_id = str(r.get(tb_col, "")).strip()
                                pc_key = plant_map.get(tb_id)
                                if not pc_key:
                                    digits = "".join(ch for ch in tb_id if ch.isdigit())
                                    if digits:
                                        for mk, mv in plant_map.items():
                                            if "".join(ch for ch in str(mk) if ch.isdigit()) == digits:
                                                pc_key = mv
                                                break
                                crv = curves.get(pc_key) if pc_key else default_curve
                                xs, ys = _curve_xy(crv)
                                if xs is not None and ys is not None and len(xs) >= 2:
                                    sl_kw += float(_np.interp(ws_v, xs, ys, left=0.0, right=0.0))
                            tot_kw_per_slice.append(sl_kw)
                        if tot_kw_per_slice and _np.mean(tot_kw_per_slice) > 0:
                            out["scada_possible_mw"] = round(float(_np.mean(tot_kw_per_slice)) / 1000.0, 2)
                            out["scada_available"] = True
    except Exception as exc:
        logger.debug("Otomatik SCADA possible okuması atlandı (%s): %s", santral_adi, exc)

    notes = []
    if out["osos_mwh"] is not None:
        notes.append(f"OSOS: {out['osos_mwh']:.2f} MWh ({out['osos_source']})")
    else:
        notes.append("EPİAŞ OSOS bulunamadı")
    if out["scada_available"]:
        notes.append(f"SCADA Brüt Possible: {out['scada_possible_mw']:.2f} MW (majör/arıza düşümü altta canlı hesaplanır)")
    else:
        notes.append("Bu saat için SCADA arşivi henüz yüklenmemiş — Possible Power değerini SCADA ekranınızdan giriniz")

    if is_hybrid_curtailment_plant(santral_adi):
        try:
            from services.solar_forecast_service import estimate_saros_ges_potential_for_hour

            ges_est = estimate_saros_ges_potential_for_hour(start_dt)
            if ges_est.get("found") and ges_est.get("ges_pot_mw") is not None:
                out["ges_possible_mw"] = float(ges_est["ges_pot_mw"])
                notes.append(str(ges_est.get("note") or ""))
        except Exception as exc:
            logger.debug("Saros GES otomatik öneri atlandı: %s", exc)

    out["note"] = " · ".join(notes)
    return out


def _norm_sheet_key(s):
    """Santral adı normalizasyonu (büyük/küçük harf + TR karakter + boşluk duyarsız).

    "İ"/"I" dönüşümü .lower() ÖNCESİNDE yapılır; aksi halde "İ".lower()
    birleşik aksanlı 'i\u0307' üretir ve "i" ile eşleşmez ("KIYIKÖY" vakası).
    """
    t = str(s or "").strip()
    for _a, _b in (("İ", "i"), ("I", "i"), ("ı", "i")):
        t = t.replace(_a, _b)
    t = t.replace("\u0307", "")  # birlesik nokta artigi temizligi
    t = t.lower()
    for _a, _b in (("ş", "s"), ("ğ", "g"), ("ü", "u"), ("ö", "o"), ("ç", "c")):
        t = t.replace(_a, _b)
    return " ".join(t.split())


def _cap_and_hydro(santral_adi):
    """Kurulu güç (MW) + HES bayrağı; bilinmiyorsa (None, False)."""
    try:
        from services.curtailment_major_reconciler import resolve_plant_identity, _is_hydro_sheet
        pid, cap = resolve_plant_identity(santral_adi)
        if _is_hydro_sheet(santral_adi, pid):
            return None, True
        cap = float(cap or 0)
        return (cap if cap > 0 else None), False
    except Exception:
        return None, False


def validate_curtailment_entry(df_existing, santral_adi, start_dt, end_dt,
                               kayip_mwh=0.0, possible_power_mwh=0.0, osos_uretim_mwh=0.0,
                               exclude_index=None):
    """Talimat kaydını yazmadan önce merkezi tutarlılık denetimi yapar.

    Dönüş: (errors, warnings). `errors` doluysa kayıt/güncelleme/kopyalama
    reddedilmelidir; `warnings` yalnızca UI'da sarı uyarı olarak gösterilir.
    Saf fonksiyondur; dosyaya yazmaz, UI bağımlılığı yoktur.
    """
    errors, warnings = [], []
    try:
        s_dt = pd.to_datetime(start_dt)
        e_dt = pd.to_datetime(end_dt)
    except Exception:
        return (["Geçersiz tarih/saat aralığı."], [])
    if pd.isna(s_dt) or pd.isna(e_dt) or e_dt <= s_dt:
        return (["Bitiş zamanı başlangıç zamanından sonra olmalıdır."], [])
    sure_h = max(0.0, float((e_dt - s_dt).total_seconds()) / 3600.0)
    try:
        kayip = float(kayip_mwh or 0.0)
    except (TypeError, ValueError):
        kayip = 0.0
    try:
        poss = float(possible_power_mwh or 0.0)
    except (TypeError, ValueError):
        poss = 0.0
    try:
        osos = float(osos_uretim_mwh or 0.0)
    except (TypeError, ValueError):
        osos = 0.0

    # 1) Aynı santralde zaman çakışması (exclude_index hariç)
    try:
        if df_existing is not None and not getattr(df_existing, "empty", True) \
                and "sheet_name" in df_existing.columns:
            hedef = _norm_sheet_key(santral_adi)
            _s = pd.to_datetime(df_existing["start_dt"], errors="coerce")
            _e = pd.to_datetime(df_existing["end_dt"], errors="coerce")
            _sn = df_existing["sheet_name"].astype(str).map(_norm_sheet_key)
            _idx = df_existing.index.to_numpy()
            _m = (_sn == hedef).to_numpy() & _s.notna().to_numpy() & _e.notna().to_numpy() \
                & (_s.to_numpy(dtype="datetime64[ns]") < e_dt.to_datetime64()) \
                & (_e.to_numpy(dtype="datetime64[ns]") > s_dt.to_datetime64())
            if exclude_index is not None:
                try:
                    _m = _m & (_idx != int(exclude_index))
                except (TypeError, ValueError):
                    pass
            _hit = df_existing.loc[_m]
            if not _hit.empty:
                for _, _r in _hit.head(3).iterrows():
                    try:
                        _ks = pd.to_datetime(_r.get("start_dt"))
                        _ke = pd.to_datetime(_r.get("end_dt"))
                        _kk = float(_r.get("saatlik_kayip_mwh") or 0.0)
                    except (TypeError, ValueError):
                        _ks, _ke, _kk = _r.get("start_dt"), _r.get("end_dt"), 0.0
                    errors.append(
                        f"Aynı santralde çakışan talimat var: "
                        f"{_ks:%d.%m %H:%M}-{_ke:%H:%M} (mevcut kayıp: {_kk:.1f} MWh)"
                    )
                if len(_hit) > 3:
                    errors.append(f"... ve {len(_hit) - 3} çakışan kayıt daha.")
    except Exception:
        pass

    # 2) Fiziksel kurulu güç tavanı (kurulu gücü bilinen rüzgâr santralleri, HES hariç)
    cap_mw, _is_hes = _cap_and_hydro(santral_adi)
    if cap_mw is not None and not _is_hes:
        baz = cap_mw * max(sure_h, 1.0)
        if kayip > baz * 1.05:
            errors.append(
                f"Saatlik kayıp ({kayip:.1f} MWh) santral kurulu gücünü "
                f"({cap_mw:.1f} MW) aşıyor — kW/MW birim hatası olabilir."
            )
        if osos > 0 and kayip > 0 and (osos + kayip) > baz * 1.15:
            errors.append(
                f"OSOS ({osos:.1f}) + kayıp ({kayip:.1f}) toplamı "
                f"({osos + kayip:.1f} MWh) kurulu güç sınırını aşıyor "
                f"({baz * 1.15:.1f} MWh)."
            )
        if poss > cap_mw * 1.05:
            warnings.append(
                f"Possible Power ({poss:.1f} MW) kurulu gücü ({cap_mw:.1f} MW) aşıyor."
            )
        if osos > cap_mw * 1.05:
            warnings.append(
                f"OSOS üretim ({osos:.1f} MWh) kurulu gücü ({cap_mw:.1f} MW) aşıyor."
            )
    if poss > 0 and osos > 0 and poss < osos * 0.98:
        warnings.append(
            f"Possible Power ({poss:.1f} MW) gerçekleşen OSOS üretiminden "
            f"({osos:.1f} MWh) küçük — birim/virgül kontrolü önerilir."
        )
    return errors, warnings


def audit_curtailment_dataframe(df):
    """Talimat tablosundaki çakışma ve fiziksel tutarsızlıkları tarar.

    Döner: ["index", "sheet_name", "start_dt", "end_dt", "issue_type", "detail"]
    issue_type: zaman_cakismasi | kapasite_asimi | enerji_toplam_asimi |
    possible_osos_tutarsizligi. Vektörel/sıralı tarama; saf fonksiyondur.
    """
    cols = ["index", "sheet_name", "start_dt", "end_dt", "issue_type", "detail"]
    try:
        import numpy as _np
    except Exception:
        return pd.DataFrame(columns=cols)
    if df is None or getattr(df, "empty", True) or "sheet_name" not in df.columns:
        return pd.DataFrame(columns=cols)
    try:
        work = df.copy()
        s_arr = pd.to_datetime(work.get("start_dt"), errors="coerce")
        e_arr = pd.to_datetime(work.get("end_dt"), errors="coerce")
        ok = s_arr.notna() & e_arr.notna() & (e_arr > s_arr)
        kayip = pd.to_numeric(work.get("saatlik_kayip_mwh"), errors="coerce").fillna(0.0).to_numpy(dtype=float)
        poss = pd.to_numeric(work.get("possible_power_mwh"), errors="coerce").fillna(0.0).to_numpy(dtype=float)
        osos = pd.to_numeric(work.get("osos_uretim_mwh"), errors="coerce").fillna(0.0).to_numpy(dtype=float)
        sure = pd.to_numeric(work.get("talimat_suresi_saat"), errors="coerce").to_numpy(dtype=float)
        calc = ((e_arr - s_arr).dt.total_seconds() / 3600.0).to_numpy(dtype=float)
        sure = _np.where(_np.isfinite(sure) & (sure > 0), sure, _np.where(_np.isfinite(calc) & (calc > 0), calc, 1.0))
        sheets = work["sheet_name"].astype(str).to_numpy()
        norms = _np.array([_norm_sheet_key(s) for s in sheets])
        s_ns = s_arr.to_numpy(dtype="datetime64[ns]").astype("int64")
        e_ns = e_arr.to_numpy(dtype="datetime64[ns]").astype("int64")
        cap_by_sheet = {}
        for sn in pd.unique(sheets):
            cap, is_hes = _cap_and_hydro(sn)
            cap_by_sheet[sn] = None if (cap is None or is_hes) else float(cap)
        caps = _np.array([cap_by_sheet.get(sn) if cap_by_sheet.get(sn) is not None else _np.nan for sn in sheets], dtype=float)

        recs = []

        def _push(i, itype, detail):
            try:
                recs.append({
                    "index": work.index[i],
                    "sheet_name": sheets[i],
                    "start_dt": s_arr.iloc[i],
                    "end_dt": e_arr.iloc[i],
                    "issue_type": itype,
                    "detail": detail,
                })
            except Exception:
                pass

        # A) Aynı santralde kesişen aralıklar (sıralı süpürme, santral başına)
        for _sn in pd.unique(norms[ok.to_numpy()]):
            _sel = _np.flatnonzero((norms == _sn) & ok.to_numpy())
            if len(_sel) < 2:
                continue
            _ord = _sel[_np.argsort(s_ns[_sel], kind="mergesort")]
            _ss, _ee = s_ns[_ord], e_ns[_ord]
            _seen_pairs = set()
            for _k in range(len(_ord)):
                _r = int(_np.searchsorted(_ss, _ee[_k], side="left"))
                for _j in range(_k + 1, min(_r, len(_ord))):
                    _a, _b = int(_ord[_k]), int(_ord[_j])
                    if (_a, _b) in _seen_pairs:
                        continue
                    _seen_pairs.add((_a, _b))
                    _push(_a, "zaman_cakismasi",
                          f"{sheets[_b]} {s_arr.iloc[_b]:%d.%m %H:%M}-{e_arr.iloc[_b]:%H:%M} ile çakışıyor")
                    _push(_b, "zaman_cakismasi",
                          f"{sheets[_a]} {s_arr.iloc[_a]:%d.%m %H:%M}-{e_arr.iloc[_a]:%H:%M} ile çakışıyor")

        # B) Kapasite / enerji toplamı / possible-osos tutarlılığı (vektörel)
        _baz = caps * _np.maximum(sure, 1.0)
        _okc = ok.to_numpy() & _np.isfinite(caps)
        _m1 = _okc & (kayip > _baz * 1.05)
        for _i in _np.flatnonzero(_m1):
            _push(_i, "kapasite_asimi",
                  f"Saatlik kayıp {kayip[_i]:.1f} MWh > {caps[_i]:.1f} MW x {max(sure[_i], 1.0):.2f} sa x 1.05")
        _m2 = _okc & (osos > 0) & (kayip > 0) & ((osos + kayip) > _baz * 1.15)
        for _i in _np.flatnonzero(_m2):
            _push(_i, "enerji_toplam_asimi",
                  f"OSOS {osos[_i]:.1f} + kayıp {kayip[_i]:.1f} = {osos[_i] + kayip[_i]:.1f} MWh "
                  f"> {_baz[_i] * 1.15:.1f} MWh")
        _m3 = ok.to_numpy() & (poss > 0) & (osos > 0) & (
            ((poss < osos * 0.80) & ((osos - poss) >= 2.0))
            | ((kayip > 0) & (poss < osos * 0.95))
        )
        for _i in _np.flatnonzero(_m3):
            _push(_i, "possible_osos_tutarsizligi",
                  f"Possible Power {poss[_i]:.1f} MW < OSOS {osos[_i]:.1f} MWh "
                  f"(kural: OSOS x 0.80 ve fark >= 2.0 MWh, veya kayıplı satırda OSOS x 0.95)")
        return pd.DataFrame(recs, columns=cols)
    except Exception as exc:
        logger.debug("Talimat denetimi atlandı: %s", exc)
        return pd.DataFrame(columns=cols)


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
    tur_turu: str = "Tümü",
    enforce_formula_lock: bool = False,
    ges_possible_mw: float = 0.0,
) -> Tuple[bool, str]:
    """Yeni bir kısıntı/derate kaydını parquet'e yazar ve önbellekleri temizler."""
    if not santral_adi:
        return False, "Santral adı boş olamaz."
    if start_dt >= end_dt:
        return False, "Bitiş zamanı başlangıç zamanından sonra olmalıdır."
    if (end_dt - start_dt).total_seconds() > 3600.0 + 1e-6:
        return False, "Talimat süresi en fazla 1 saat (60 dk) olabilir. 1 saati aşan talimatları saatlik dilimler halinde giriniz."
    if not str(talimat_turu or "").strip() or talimat_turu not in VALID_TALIMAT_TURLERI:
        return False, "Geçerli bir talimat türü seçilmelidir."
    if requires_mandatory_note(talimat_turu) and not str(aciklama or "").strip():
        return False, f"'{talimat_turu}' için Açıklama / Telefon Kayıt Notu zorunludur (arayan YTM, saat, isim vb.)."

    s_dt = pd.to_datetime(start_dt)
    e_dt = pd.to_datetime(end_dt)
    duration_hours = normalize_curtailment_duration_hours(start_dt, end_dt)

    det_loss = calculate_curtailment_loss_detailed(
        talimat_turu=talimat_turu,
        possible_mwh=possible_power_mwh,
        kgup_mwh=kgup_mwh,
        talimat_mw=talimat_mwh,
        osos_mwh=osos_uretim_mwh,
        sure_saat=duration_hours,
        ges_possible_mw=ges_possible_mw,
    )
    eff_kayip = float(det_loss["talimat_kayip_mwh"]) if enforce_formula_lock else float(kayip_mwh)

    p_path = get_parquet_path()
    df = load_curtailment_dataframe()

    _v_errs, _ = validate_curtailment_entry(
        df, santral_adi, start_dt, end_dt,
        kayip_mwh=eff_kayip, possible_power_mwh=float(possible_power_mwh or 0.0) + max(0.0, float(ges_possible_mw or 0.0)),
        osos_uretim_mwh=osos_uretim_mwh,
    )
    if _v_errs:
        return False, " | ".join(_v_errs)

    _backup_parquet(p_path)

    tur_n = _norm_talimat_turu(talimat_turu)
    yat_val = talimat_mwh if "yat" in tur_n else None
    enerji_val = talimat_mwh if is_set_limit_talimat(talimat_turu) else None
    yal_val = talimat_mwh if "yal" in tur_n else None

    # Possible Power ve OSOS değerleri doğrudan kaydedilir (hibrit GES potansiyeli varsa toplam possible'a eklenir)
    tot_pos_in = float(possible_power_mwh or 0.0) + max(0.0, float(ges_possible_mw or 0.0))
    pos_val = tot_pos_in if tot_pos_in > 0 else (float(kgup_mwh + eff_kayip) if (kgup_mwh > 0 or eff_kayip > 0) else None)
    osos_val = float(osos_uretim_mwh) if osos_uretim_mwh > 0 else (float(max(0.0, kgup_mwh - eff_kayip)) if (kgup_mwh > 0 and eff_kayip > 0) else None)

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
        "saatlik_kayip_mwh": float(eff_kayip) if eff_kayip > 0 else 0.0,
        "fiili_kayip_mwh": float(det_loss["fiili_kayip_mwh"]),
        "limit_asildi": bool(det_loss["limit_asildi"]),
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
    duzenleyen_kullanici: str = "Saha Operatörü",
    enforce_formula_lock: bool = False,
    ges_possible_mw: float = 0.0,
) -> Tuple[bool, str]:
    """Mevcut bir kısıntı/derate kaydını yerinde günceller (satır sayısı değişmez).

    Doğrulamalar `add_curtailment_entry` ile birebir aynıdır; satır aynı kanonik
    sütun şemasıyla yazılır ve `kaynak` alanı `web_form_edit (...)` damgalanır.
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
    if not str(talimat_turu or "").strip() or talimat_turu not in VALID_TALIMAT_TURLERI:
        return False, "Geçerli bir talimat türü seçilmelidir."
    if requires_mandatory_note(talimat_turu) and not str(aciklama or "").strip():
        return False, f"'{talimat_turu}' için Açıklama / Telefon Kayıt Notu zorunludur."

    s_dt = pd.to_datetime(start_dt)
    e_dt = pd.to_datetime(end_dt)
    duration_hours = normalize_curtailment_duration_hours(start_dt, end_dt)

    det_loss = calculate_curtailment_loss_detailed(
        talimat_turu=talimat_turu,
        possible_mwh=possible_power_mwh,
        kgup_mwh=kgup_mwh,
        talimat_mw=talimat_mwh,
        osos_mwh=osos_uretim_mwh,
        sure_saat=duration_hours,
        ges_possible_mw=ges_possible_mw,
    )
    eff_kayip = float(det_loss["talimat_kayip_mwh"]) if enforce_formula_lock else float(kayip_mwh)

    _v_errs, _ = validate_curtailment_entry(
        df, santral_adi, start_dt, end_dt,
        kayip_mwh=eff_kayip,
        possible_power_mwh=float(possible_power_mwh or 0.0) + max(0.0, float(ges_possible_mw or 0.0)),
        osos_uretim_mwh=osos_uretim_mwh,
        exclude_index=index,
    )
    if _v_errs:
        return False, " | ".join(_v_errs)

    _backup_parquet(p_path)

    tur_n = _norm_talimat_turu(talimat_turu)
    yat_val = talimat_mwh if "yat" in tur_n else None
    enerji_val = talimat_mwh if is_set_limit_talimat(talimat_turu) else None
    yal_val = talimat_mwh if "yal" in tur_n else None

    tot_pos_in = float(possible_power_mwh or 0.0) + max(0.0, float(ges_possible_mw or 0.0))
    pos_val = tot_pos_in if tot_pos_in > 0 else (float(kgup_mwh + eff_kayip) if (kgup_mwh > 0 or eff_kayip > 0) else None)
    osos_val = float(osos_uretim_mwh) if osos_uretim_mwh > 0 else (float(max(0.0, kgup_mwh - eff_kayip)) if (kgup_mwh > 0 and eff_kayip > 0) else None)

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
    df.loc[index, "saatlik_kayip_mwh"] = float(eff_kayip) if eff_kayip > 0 else 0.0
    df.loc[index, "fiili_kayip_mwh"] = float(det_loss["fiili_kayip_mwh"])
    df.loc[index, "limit_asildi"] = bool(det_loss["limit_asildi"])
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

