"""
Borusan EnBW Enerji - Energy Studio Pro® (BAX) Canlı Veri Poller
Bu script, BAX portalının OpcLiveDataBroker servisini doğrudan sorgulayarak
santral ve türbinlerin anlık üretim, rüzgar ve durum verilerini JSON olarak çeker.
"""

import os
import time
import re
import datetime
import requests

# --- BAX kimlikleri: SADECE ortam degiskenleri (.env BAX_*). Kodda gizli bilgi YOKTUR. ---
BAX_BASE_URL = "https://bax.borusanenbwenerji.com"
POLL_URL = f"{BAX_BASE_URL}/espx/Services/OpcLiveDataBroker.svc/json/SubscriptionPoll"
ALARMS_URL = f"{BAX_BASE_URL}/espx/Services/AlarmDataServiceNew.svc/json/GetAlarms"

ACTIVE_SUBSCRIPTION_HANDLE = os.environ.get("BAX_SUBSCRIPTION_HANDLE", "")


def _bax_verify():
    ca = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("CURL_CA_BUNDLE")
    if ca and os.path.exists(ca):
        return ca
    return os.environ.get("BAX_SSL_VERIFY", "true").lower() not in ("0", "false", "no")


def _bax_cookies():
    return {
        "ASP.NET_SessionId": os.environ.get("BAX_ASPNET_SESSIONID", ""),
        ".BAX_TKN": os.environ.get("BAX_TKN", ""),
        "__RequestVerificationToken_L2VzcHg1": os.environ.get("BAX_VERIFICATION_TOKEN", ""),
        "IngressCookie": os.environ.get("BAX_INGRESS_COOKIE", ""),
    }

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Content-Type": "application/json; charset=UTF-8",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": f"{BAX_BASE_URL}/espx/RealTime/WindPortfolio"
}

def parse_dotnet_date(date_str):
    """/Date(1792243760016)/ formatındaki .NET tarihlerini okunabilir stringe çevirir."""
    if not date_str:
        return "-"
    match = re.search(r'\d+', str(date_str))
    if match:
        ts = int(match.group()) / 1000.0
        return datetime.datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S')
    return str(date_str)

def poll_bax_live_data(handle, return_all=False):
    """
    BAX canlı OPC veri broker'ından sinyal değerlerini çeker.
    return_all=True: O anki tüm sinyal değerlerini (yaklaşık 2000 tag) döner.
    return_all=False: Sadece son sorgudan bu yana değişen sinyalleri (delta) döner.
    """
    payload = {
        "request": {
            "H": handle,
            "R": return_all
        }
    }
    
    try:
        response = requests.post(POLL_URL, json=payload, headers=HEADERS, cookies=_bax_cookies(),
                                 verify=_bax_verify(), timeout=5)
        if response.status_code == 200:
            data = response.json()
            items = data.get("d", {}).get("I")
            if items:
                print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {len(items)} adet canlı veri noktası alındı:")
                for item in items[:8]:  # İlk 8 örneği konsola bas
                    t_str = parse_dotnet_date(item.get("T"))
                    # Q=192: OPC Good (Sağlıklı veri)
                    quality = "GOOD" if item.get("Q") == 192 else f"CODE_{item.get('Q')}"
                    print(f"  -> Tag Handle: {item.get('H'):<4} | Değer (V): {str(item.get('V')):<10} | Kalite: {quality:<5} | Zaman: {t_str}")
                if len(items) > 8:
                    print(f"  ... (+ {len(items) - 8} sinyal daha)")
                return items
            else:
                print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] Değişen sinyal yok (Delta boş)")
                return []
        else:
            print(f"Hata: HTTP {response.status_code} - {response.text}")
            return None
    except Exception as e:
        print(f"İstek Hatası: {e}")
        return None

def fetch_active_alarms():
    """Canlı alarm listesini sorgular."""
    try:
        response = requests.post(ALARMS_URL, json={}, headers=HEADERS, cookies=_bax_cookies(),
                                 verify=_bax_verify(), timeout=5)
        if response.status_code == 200:
            data = response.json()
            print(f"Aktif Alarm Yanıtı: {data.get('d', {}).keys() if isinstance(data.get('d'), dict) else 'OK'}")
            return data
    except Exception as e:
        print(f"Alarm Sorgu Hatası: {e}")
    return None

if __name__ == "__main__":
    print("=" * 70, flush=True)
    print("BAX (Energy Studio Pro®) Canlı Veri Akış Testi", flush=True)
    print(f"Hedef URL: {POLL_URL}", flush=True)
    print(f"Subscription Handle: {ACTIVE_SUBSCRIPTION_HANDLE}", flush=True)
    print("=" * 70, flush=True)
    
    print("\n1. Adım: Tüm Sinyallerin İlk Dökümünü Alma (R=True)...", flush=True)
    initial_data = poll_bax_live_data(ACTIVE_SUBSCRIPTION_HANDLE, return_all=True)
    
    print("\n2. Adım: Canlı Değişiklikleri Dinleme (3 Örnek Sorgu)...", flush=True)
    for i in range(1, 4):
        time.sleep(2)
        print(f"\n--- [Sorgu {i}/3] ---", flush=True)
        poll_bax_live_data(ACTIVE_SUBSCRIPTION_HANDLE, return_all=False)
    
    print("\nTest başarıyla tamamlandı.", flush=True)
