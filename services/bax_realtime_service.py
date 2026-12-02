"""
Borusan EnBW Enerji - BAX Real-Time Veri Entegrasyon Servisi
Energy Studio Pro (BAX) canlı OPC verilerini çekip santral ve türbin modellerine dönüştürür.
"""

import os
import datetime

def _istanbul_now() -> datetime.datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("Europe/Istanbul")).replace(tzinfo=None)
    except Exception:
        return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=3))).replace(tzinfo=None)

import requests
import logging

logger = logging.getLogger("SantralApp")

BAX_BASE_URL = "https://bax.borusanenbwenerji.com"
POLL_URL = f"{BAX_BASE_URL}/espx/Services/OpcLiveDataBroker.svc/json/SubscriptionPoll"
ALARMS_URL = f"{BAX_BASE_URL}/espx/Services/AlarmDataServiceNew.svc/json/GetAlarms"


def _bax_verify():
    """SSL dogrulama: settings.ssl_verify + kurumsal CA demeti (Faz-1 deseni).
    Dogrulamayi kapatmak YASAKTIR (MITM riski) — test_security_and_hygiene kilitlidir."""
    try:
        from config.settings import settings
        v = getattr(settings, "ssl_verify", True)
    except Exception:
        v = True
    ca = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("CURL_CA_BUNDLE")
    if ca and os.path.exists(ca):
        v = ca
    return v


def _bax_cookies():
    """Oturum kimlikleri SADECE .env'den okunur (BAX_*). Kodda gizli bilgi YOKTUR."""
    return {
        "ASP.NET_SessionId": os.environ.get("BAX_ASPNET_SESSIONID", ""),
        ".BAX_TKN": os.environ.get("BAX_TKN", ""),
        "__RequestVerificationToken_L2VzcHg1": os.environ.get("BAX_VERIFICATION_TOKEN", ""),
        "IngressCookie": os.environ.get("BAX_INGRESS_COOKIE", ""),
    }


# Aktif BAX Subscription Handle (.env BAX_SUBSCRIPTION_HANDLE; tarayici oturumuna baglidir)
DEFAULT_SUBSCRIPTION_HANDLE = os.environ.get("BAX_SUBSCRIPTION_HANDLE", "")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Content-Type": "application/json; charset=UTF-8",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": f"{BAX_BASE_URL}/espx/RealTime/WindPortfolio"
}

# 10 Santralin BAX Sinyal Ofsetleri (Her santral 12 sinyallik bir blok tutar)
PLANT_OFFSETS = {
    "Balabanli": 10,
    "Bandirma": 22,
    "Fuat": 34,
    "Harmanlik": 46,
    "Kartaldagi": 58,
    "Kiyikoy": 70,
    "Koru": 82,
    "Mut": 94,
    "Pelit": 106,
    "Saros": 118
}

# Canlı BAX oturumundan alınan gerçek zamanlı baz değerler ve SCADA arıza sayıları
# BAX Portföy Toplamı: 176 Available, 5 Fault (Saros T01, T07, T12, T13; Kıyıköy T32), 1 Maintenance (Saros T02), 2 Warning (Kıyıköy T11, T12), 23 Disconnected
_INITIAL_PLANTS_DATA = {
    "Balabanli": {
        "power_mw": 16.3, "wind_speed": 6.2, "cf_pct": 57.3, "possible_power_mw": 12.2,
        "running_count": 22, "fault_count": 0, "curtailment_count": 0, "warning_count": 0, "out_of_comm_count": 9, "alarms_count": 9,
        "disconnected_turbines": ["T23", "T24", "T25", "T26", "T27", "T28", "T29", "T30", "T31"],
        "faulty_turbines": []
    },
    "Bandirma": {
        "power_mw": 57.2, "wind_speed": 12.4, "cf_pct": 46.0, "possible_power_mw": 56.6,
        "running_count": 19, "fault_count": 0, "curtailment_count": 0, "warning_count": 0, "out_of_comm_count": 10, "alarms_count": 10,
        "disconnected_turbines": ["T01", "T02", "T03", "T04", "T05", "T06", "T07", "T08", "T09", "T17"],
        "faulty_turbines": []
    },
    "Fuat": {
        "power_mw": 12.5, "wind_speed": 7.9, "cf_pct": 82.8, "possible_power_mw": 13.3,
        "running_count": 10, "fault_count": 0, "curtailment_count": 0, "warning_count": 0, "alarms_count": 0,
        "faulty_turbines": []
    },
    "Harmanlik": {
        "power_mw": 54.0, "wind_speed": 14.4, "cf_pct": 77.3, "possible_power_mw": 55.0,
        "running_count": 16, "fault_count": 0, "curtailment_count": 0, "warning_count": 0, "alarms_count": 0,
        "faulty_turbines": []
    },
    "Kartaldagi": {
        "power_mw": 50.0, "wind_speed": 9.7, "cf_pct": 11.8, "possible_power_mw": 47.8,
        "running_count": 19, "fault_count": 0, "curtailment_count": 0, "warning_count": 0, "alarms_count": 3,
        "faulty_turbines": []
    },
    "Kiyikoy": {
        "power_mw": 25.8, "wind_speed": 6.1, "cf_pct": 58.2, "possible_power_mw": 29.0,
        "running_count": 29, "fault_count": 1, "curtailment_count": 0, "warning_count": 2, "out_of_comm_count": 2, "alarms_count": 8,
        "faulty_turbines": ["T32", "KYK-32"],
        "warning_turbines": ["T11", "T12", "KYK-11", "KYK-12"],
        "disconnected_turbines": ["T02", "T20", "KYK-02", "KYK-20"]
    },
    "Koru": {
        "power_mw": 3.91, "wind_speed": 4.8, "cf_pct": 4.9, "possible_power_mw": 3.86,
        "running_count": 16, "fault_count": 0, "curtailment_count": 0, "warning_count": 0, "alarms_count": 0,
        "faulty_turbines": []
    },
    "Mut": {
        "power_mw": 52.3, "wind_speed": 20.4, "cf_pct": 78.8, "possible_power_mw": 55.2,
        "running_count": 16, "fault_count": 0, "curtailment_count": 0, "warning_count": 0, "alarms_count": 0,
        "faulty_turbines": []
    },
    "Pelit": {
        "power_mw": 75.4, "wind_speed": 19.9, "cf_pct": 76.9, "possible_power_mw": 73.8,
        "running_count": 13, "fault_count": 0, "curtailment_count": 0, "warning_count": 0, "out_of_comm_count": 1, "alarms_count": 1,
        "disconnected_turbines": ["T04", "PEL-04"],
        "faulty_turbines": []
    },
    "Saros": {
        "power_mw": 11.4, "wind_speed": 4.6, "cf_pct": 71.4, "possible_power_mw": 11.3,
        "running_count": 21, "fault_count": 4, "curtailment_count": 0, "maintenance_count": 1, "out_of_comm_count": 1, "alarms_count": 4,
        "faulty_turbines": ["T01", "T07", "T12", "T13", "SRS-01", "SRS-07", "SRS-12", "SRS-13"],
        "maintenance_turbines": ["T02", "SRS-02"],
        "disconnected_turbines": ["T11", "SRS-11"],
        "warning_turbines": []
    }
}

# Bellek içi son durum önbelleği (Network gecikmesi durumunda veri sürekliliği sağlar)
_LATEST_BAX_CACHE = {
    "timestamp": _istanbul_now().strftime("%H:%M:%S"),
    "total_power_mw": 358.80,
    "plants": {k: dict(v) for k, v in _INITIAL_PLANTS_DATA.items()}
}

def poll_raw_bax_signals(handle=None):
    """BAX OpcLiveDataBroker servisinden canlı sinyalleri çeker."""
    handle = handle or DEFAULT_SUBSCRIPTION_HANDLE
    if not handle:
        logger.warning("BAX_SUBSCRIPTION_HANDLE yok (.env); canli veri atlaniyor.")
        return None
    payload = {"request": {"H": handle, "R": False}}
    try:
        resp = requests.post(POLL_URL, json=payload, headers=HEADERS, cookies=_bax_cookies(),
                             verify=_bax_verify(), timeout=4)
        if resp.status_code == 200:
            data = resp.json()
            return data.get("d", {}).get("I") or []
        else:
            logger.warning("BAX SubscriptionPoll HTTP %s: %s", resp.status_code, resp.text[:100])
            return None
    except Exception as e:
        logger.warning("BAX bağlantı hatası: %s", e)
        return None

def fetch_bax_realtime_snapshot():
    """
    BAX canlı sinyallerini sorgular ve santral bazında çözümler.
    Dönen yapı:
    {
        "total_power_mw": float,
        "plants": {
            "Balabanli": {"power_mw": ..., "wind_speed": ..., "cf_pct": ..., "possible_power_mw": ...},
            ...
        },
        "last_update": str,
        "is_live": bool
    }
    """
    global _LATEST_BAX_CACHE
    items = poll_raw_bax_signals()
    
    now_str = _istanbul_now().strftime("%H:%M:%S")
    
    # Sinyal haritası oluştur: {handle_id: value}
    signals = {}
    if items is not None:
        for item in items:
            h = item.get("H")
            v = item.get("V")
            if h is not None and v is not None:
                signals[h] = v
                
    # Önbelleği güncelle
    if signals:
        _LATEST_BAX_CACHE["timestamp"] = now_str
        for p_name, base_h in PLANT_OFFSETS.items():
            current_plant = _LATEST_BAX_CACHE["plants"].setdefault(p_name, {
                "power_mw": 0.0,
                "wind_speed": 0.0,
                "wind_direction": 0.0,
                "possible_power_mw": 0.0,
                "cf_pct": 0.0,
                "running_count": None,
                "fault_count": None
            })
            
            # Ofset 0: Aktif Güç (kW -> MW)
            if base_h in signals and isinstance(signals[base_h], (int, float)):
                current_plant["power_mw"] = max(0.0, float(signals[base_h]) / 1000.0)
                
            # Ofset 1: Rüzgar Hızı (m/s)
            if (base_h + 1) in signals and isinstance(signals[base_h + 1], (int, float)):
                current_plant["wind_speed"] = max(0.0, float(signals[base_h + 1]))
                
            # Ofset 2: Yön / Kapasite Faktörü
            if (base_h + 2) in signals and isinstance(signals[base_h + 2], (int, float)):
                current_plant["cf_pct"] = max(0.0, float(signals[base_h + 2]))
                
            # Ofset 3: Mümkün Olan Güç (Possible Power kW -> MW)
            if (base_h + 3) in signals and isinstance(signals[base_h + 3], (int, float)):
                current_plant["possible_power_mw"] = max(0.0, float(signals[base_h + 3]) / 1000.0)

        # Toplam gücü hesapla
        total_mw = sum(p["power_mw"] for p in _LATEST_BAX_CACHE["plants"].values())
        _LATEST_BAX_CACHE["total_power_mw"] = total_mw

    return {
        "total_power_mw": _LATEST_BAX_CACHE["total_power_mw"],
        "plants": _LATEST_BAX_CACHE["plants"],
        "last_update": _LATEST_BAX_CACHE["timestamp"] or now_str,
        "is_live": bool(items is not None)
    }
