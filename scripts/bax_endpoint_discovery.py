"""
BAX (Energy Studio Pro) endpoint kesif araci — SALT-OKUNUR.

Amac: Tarayici (DevTools) kullanmadan BAX WCF/JSON servislerini ve opsiyonel
WSDL operasyonlarini kesif etmek. Boylece 10-dk tarihsel veri ve alarm logu
endpoint'i bulunabilir.

Gizli bilgiler SADECE .env dosyasindan okunur; hicbir deger ekrana yazilmaz
(uzunluk/ozet disinda) ve script sonuclarini diske sadece WSDL olarak yazar.

Kullanim:
    python scripts/bax_endpoint_discovery.py
    python scripts/bax_endpoint_discovery.py --verbose
"""

import argparse
import os
import re
import sys
import datetime
import urllib.parse

try:
    import requests
except ImportError:  # pragma: no cover
    print("requests gerekli: pip install requests")
    sys.exit(1)

try:
    import truststore
    truststore.inject_into_ssl()
except Exception:  # pragma: no cover
    pass


BASE = "https://bax.borusanenbwenerji.com"
SERVICES_DIR = f"{BASE}/espx/Services/"

# Bilinen servisler + tarihsel veri / trend / export ihtimali olan adaylar
CANDIDATE_SERVICES = [
    "OpcLiveDataBroker.svc",
    "AlarmDataServiceNew.svc",
    "AlarmDataService.svc",
    "OpcHistoryDataBroker.svc",
    "OpcHistoryBroker.svc",
    "HistoryDataBroker.svc",
    "OpcHistoricalDataService.svc",
    "HistoricalDataService.svc",
    "HistoryDataService.svc",
    "OpcTimeSeriesService.svc",
    "TimeSeriesDataService.svc",
    "TrendDataService.svc",
    "OpcTrendService.svc",
    "TrendService.svc",
    "DataExportService.svc",
    "OpcDataExportService.svc",
    "ExportDataService.svc",
    "ReportDataService.svc",
    "DataQueryService.svc",
    "OpcQueryService.svc",
    "OpcDataService.svc",
    "OpcTagDataService.svc",
    "PerformanceDataService.svc",
    "AvailabilityService.svc",
    "TurbineDataService.svc",
    "PortfolioService.svc",
    "WindPortfolioService.svc",
]

# JSON endpoint'ler icin aday operasyon adlari (opsiyonel parametreli)
CANDIDATE_OPS = [
    "GetAlarms",
    "GetAlarmHistory",
    "GetHistory",
    "GetHistoricalData",
    "GetTimeSeries",
    "GetTrend",
    "GetTrends",
    "GetData",
    "GetValues",
    "GetSeries",
    "Read",
    "ReadHistory",
    "ReadRaw",
    "Export",
    "ExportData",
    "GetArchive",
    "GetDataArchive",
]


def load_dotenv(path):
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def cookies():
    return {
        "ASP.NET_SessionId": os.environ.get("BAX_ASPNET_SESSIONID", ""),
        ".BAX_TKN": os.environ.get("BAX_TKN", ""),
        "__RequestVerificationToken_L2VzcHg1": os.environ.get("BAX_VERIFICATION_TOKEN", ""),
        "IngressCookie": os.environ.get("BAX_INGRESS_COOKIE", ""),
    }


def headers():
    return {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json, text/xml, */*",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": f"{BASE}/espx/RealTime/WindPortfolio",
    }


def get(url, timeout=10):
    try:
        r = requests.get(url, headers=headers(), cookies=cookies(), timeout=timeout)
        return r
    except Exception as e:
        return e


def probe_services(verbose=False):
    print("=" * 78)
    print("1) SERVIS DIZINI TARAMASI  (GET Services/ ve ?wsdl / help)")
    print("=" * 78)
    alive = []
    for url in (SERVICES_DIR, f"{SERVICES_DIR}?wsdl"):
        r = get(url)
        if isinstance(r, Exception):
            print(f"  [ERR ] {url} -> {type(r).__name__}: {str(r)[:90]}")
            continue
        ctype = r.headers.get("Content-Type", "")
        print(f"  [{r.status_code:>3}] {url}  ({ctype})")
        if r.status_code == 200 and ("html" in ctype or "json" in ctype):
            body = r.text[:1500]
            found = sorted(set(re.findall(r"[A-Za-z0-9_]+Service[A-Za-z0-9_]*\.svc|[A-Za-z0-9_]+Broker[A-Za-z0-9_]*\.svc", body)))
            if found:
                print("        svc adaylari:", ", ".join(found))
            if verbose:
                print("        govde:", body[:400].replace("\n", " "))

    print()
    print("=" * 78)
    print("2) SERVIS KOK KONTROLU  (?wsdl / help)")
    print("=" * 78)
    for svc in CANDIDATE_SERVICES:
        root = f"{SERVICES_DIR}{svc}"
        row = []
        for suffix in ("?wsdl", "help"):
            r = get(f"{root}{suffix}")
            if isinstance(r, Exception):
                row.append(f"{suffix}->ERR")
                continue
            row.append(f"{suffix}->{r.status_code}")
            if r.status_code == 200 and suffix == "?wsdl":
                alive.append(svc)
        print(f"  {svc:<36} {'  '.join(row)}")

    return alive


def dump_wsdl(alive, out_dir):
    if not alive:
        print("\nWSDL donen servis yok.")
        return
    os.makedirs(out_dir, exist_ok=True)
    for svc in alive:
        r = get(f"{SERVICES_DIR}{svc}?wsdl")
        if isinstance(r, Exception) or r.status_code != 200:
            continue
        path = os.path.join(out_dir, f"{svc}.wsdl.xml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(r.text)
        ops = sorted(set(re.findall(r'name="([A-Za-z0-9_]+)"', r.text)))
        print(f"\n--- {svc}  ({len(r.text)} bayt) -> {path}")
        print("    operasyon/parametre adlari:", ", ".join(ops[:60]))


def probe_ops(services):
    print()
    print("=" * 78)
    print("3) JSON OPERASYON PROBU (POST /json/<Op>)")
    print("=" * 78)
    hits = []
    for svc in services:
        for op in CANDIDATE_OPS:
            url = f"{SERVICES_DIR}{svc}/json/{op}"
            payload = {"request": {"H": os.environ.get("BAX_SUBSCRIPTION_HANDLE", ""), "R": True}}
            try:
                r = requests.post(url, json=payload, headers=dict(headers(), **{"Content-Type": "application/json; charset=UTF-8"}),
                                  cookies=cookies(), timeout=8)
            except Exception as e:
                print(f"  [ERR ] {svc}/{op}: {type(e).__name__}")
                continue
            if r.status_code in (404, 405):
                continue
            body = (r.text or "")[:220].replace("\n", " ")
            print(f"  [{r.status_code:>3}] {svc}/json/{op}  -> {body}")
            if r.status_code == 200:
                hits.append((svc, op, r.text[:4000]))
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--out", default=os.path.join(os.environ.get("TEMP", "."), "bax_discovery"))
    args = ap.parse_args()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    load_dotenv(os.path.join(root, ".env"))

    print(f"BAX kesif araci — {datetime.datetime.now():%Y-%m-%d %H:%M:%S}")
    print(f"Kimlik: ASPNET_SessionId={len(os.environ.get('BAX_ASPNET_SESSIONID',''))} "
          f"karakter, handle={os.environ.get('BAX_SUBSCRIPTION_HANDLE','')[:8]}...")

    alive = probe_services(verbose=args.verbose)
    print()
    print("Yayin olan servisler:", ", ".join(alive) or "-")
    dump_wsdl(alive, args.out)
    hits = probe_ops(alive or ["OpcLiveDataBroker.svc", "AlarmDataServiceNew.svc"])
    if hits:
        os.makedirs(args.out, exist_ok=True)
        with open(os.path.join(args.out, "op_hits.txt"), "w", encoding="utf-8") as f:
            for svc, op, body in hits:
                f.write(f"### {svc}/json/{op}\n{body}\n\n")
        print(f"\n(1) HTTP 200 donen operasyonlar: {args.out}\\op_hits.txt")
    print("\nBitti.")


if __name__ == "__main__":
    main()
