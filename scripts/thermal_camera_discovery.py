"""
Termal kamera keşif araci — SALT-OKUNUR (okuma, yazma yok).

Amac: Saha kameralarinin markasini, modelini, erisim yolunu ve termal veri
(olcum / alarm) API'lerini otomatik tespit etmek. Boylece "hangi protokol
kullanacagiz" sorusu saha ziyareti olmadan cevaplanir.

Kullanim:
    python scripts/thermal_camera_discovery.py --ip 10.10.1.50
    python scripts/thermal_camera_discovery.py --ip-file kameralar.txt
    python scripts/thermal_camera_discovery.py --cidr 10.10.1.0/24 --timeout 0.4
    python scripts/thermal_camera_discovery.py --ip 10.10.1.50 --user admin --pass xxx

Kimlik bilgisi: --user/--pass yerine ortam degiskenleri TERMAL_CAM_USER / THERMAL_CAM_PASS
veya .env dosyasindaki ayni anahtarlar kullanilir. Girdi argumanlarina yazilmasina
dikkat edin (shell gecmisi).
"""

import argparse
import ipaddress
import json
import os
import re
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

DEFAULT_PORTS = [80, 443, 554, 8080, 8000, 81]
PROBE_TIMEOUT = 4.0
SCAN_TIMEOUT = 0.5

# --- Vendor imza endpoint'leri (marka tespiti) ---
FINGERPRINTS = [
    ("Hikvision", "/ISAPI/System/deviceInfo"),
    ("Dahua", "/cgi-bin/magicbox.cgi?action=get_device_type"),
    ("Hanwha/Wisenet", "/W/api/v1/device"),
    ("Hanwha/Wisenet", "/W/RootPage.cgi"),
    ("FLIR", "/vmt/"),
    ("FLIR", "/api/v1/devices"),
    ("Axis", "/axis-cgi/mgc/param.cgi"),
    ("Bosch", "/Bosch-PSS-Protect-API/"),
    ("Dahua", "/cgi-bin/api.cgi?cmd=version"),
]

# --- Vendor termal/olcum endpoint adaylari ---
THERMAL_ENDPOINTS = {
    "Hikvision": [
        "/ISAPI/Thermal/channels/1/temperature/status",
        "/ISAPI/Thermal/channels/1/metadata",
        "/ISAPI/Thermal/channels/1/temperature/measurement",
        "/ISAPI/Event/notification/alertStream?channelID=1",
        "/ISAPI/Event/notification/alertInfo",
    ],
    "Dahua": [
        "/cgi-bin/eventManager.cgi?action=attach&codes=[All]",
        "/cgi-bin/hi3510/param.cgi?cmd=getSensorTemperature",
        "/cgi-bin/smart_iom.cgi?action=getSensorInfo",
    ],
    "Hanwha/Wisenet": [
        "/W/api/v1/thermal/channels/1/metadata",
        "/W/api/v1/thermal/channels/1/status",
        "/W/api/v1/events",
        "/W/api/v1/records",
    ],
    "FLIR": [
        "/vmt/measure",
        "/api/v1/measurement",
    ],
    "Axis": [
        "/axis-cgi/meas/param.cgi",
    ],
    "Bosch": [
        "/Bosch-PSS-Protect-API/VideoInputStreams",
    ],
}


def load_dotenv(path):
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


def tcp_alive(host, port, timeout=SCAN_TIMEOUT):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def http_base(host, port, https=False):
    return f"{'https' if https else 'http'}://{host}:{port}"


def make_session(user, password):
    s = requests.Session()
    s.verify = False
    if user:
        s.auth = requests.auth.HTTPDigestAuth(user, password or "")
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "*/*",
    })
    return s


def probe_path(session, base, path, timeout=PROBE_TIMEOUT):
    """Tek bir path'i dener. (status, content_type, body) dondurur."""
    try:
        r = session.get(base + path, timeout=timeout, allow_redirects=True)
    except Exception as e:
        return None, None, f"{type(e).__name__}: {str(e)[:80]}"
    ctype = r.headers.get("Content-Type", "")
    body = (r.text or "")[:1500]
    return r.status_code, ctype, body


def identify_vendor(session, base):
    """Marka tespiti: bilinen imza endpoint'lerini ve govde iceriklerini tarar."""
    hits = []
    for vendor, path in FINGERPRINTS:
        status, ctype, body = probe_path(session, base, path)
        if status is None:
            continue
        if status in (200, 401) and body and "Digest" not in body[:20]:
            hits.append((vendor, path, status, ctype, body))
        if status == 200 and ctype and "json" in ctype:
            hits.append((vendor, path, status, ctype, body))
    if hits:
        return hits[0][0], hits

    # Genel: ana sayfa govdesinden marka ipucu
    status, ctype, body = probe_path(session, base, "/")
    if body:
        blob = body.lower()
        for key, vendor in (("hikvision", "Hikvision"), ("dahua", "Dahua"), ("wisenet", "Hanwha/Wisenet"),
                            ("hanwha", "Hanwha/Wisenet"), ("flir", "FLIR"), ("axis", "Axis"), ("bosch", "Bosch")):
            if key in blob:
                return vendor, [("genel", "/", status, ctype, body)]
        srv = ""
        m = re.search(r"([A-Za-z0-9_\-]+/[0-9.]+)", body[:400])
        if m:
            srv = m.group(1)
        return srv or "bilinmiyor", [("genel", "/", status, ctype, body)]
    return "erisilemiyor", []


def probe_thermal(session, base, vendor):
    out = []
    for path in THERMAL_ENDPOINTS.get(vendor, []):
        status, ctype, body = probe_path(session, base, path, timeout=6)
        if status is None:
            continue
        if status in (200, 401, 403):
            out.append({"path": path, "status": status, "ctype": ctype, "body": (body or "")[:400]})
    return out


def scan_host(args, host):
    rec = {"ip": host, "open_ports": [], "http": [], "vendor": None, "thermal": [], "errors": []}
    for port in args.ports:
        if tcp_alive(host, port, args.timeout):
            rec["open_ports"].append(port)
    if not rec["open_ports"]:
        rec["errors"].append("bilinen portlarda yanit yok")
        return rec

    session = make_session(args.user, args.password)
    for port in rec["open_ports"]:
        if port in (554, 5540, 1935):
            continue
        https = port == 443
        base = http_base(host, port, https)
        try:
            vendor, hits = identify_vendor(session, base)
        except Exception as e:
            rec["errors"].append(f"{base}: {type(e).__name__}")
            continue
        if vendor == "erisilemiyor":
            continue
        rec["vendor"] = rec["vendor"] or vendor
        rec["http"].append({
            "base": base,
            "vendor": vendor,
            "fingerprint": [{"path": p, "status": s, "ctype": c} for _, p, s, c, _ in hits],
            "device_info": next((b for _, _, _, _, b in hits), "")[:600],
        })
        for item in probe_thermal(session, base, vendor):
            item["base"] = base
            rec["thermal"].append(item)
    return rec


def parse_targets(args):
    targets = []
    if args.ip:
        targets.extend(args.ip)
    if args.ip_file:
        for line in open(args.ip_file, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#"):
                targets.append(line.split()[0])
    if args.cidr:
        net = ipaddress.ip_network(args.cidr, strict=False)
        if net.num_addresses > 1024:
            print(f"UYARI: {args.cidr} cok genis ({net.num_addresses} adres) — --timeout artirilabilir")
        targets.extend([str(ip) for ip in net.hosts()])
    seen, out = set(), []
    for t in targets:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", nargs="*", default=[])
    ap.add_argument("--ip-file")
    ap.add_argument("--cidr")
    ap.add_argument("--ports", nargs="*", type=int, default=DEFAULT_PORTS)
    ap.add_argument("--timeout", type=float, default=SCAN_TIMEOUT)
    ap.add_argument("--user", default=os.environ.get("THERMAL_CAM_USER", ""))
    ap.add_argument("--pass", dest="password", default=os.environ.get("THERMAL_CAM_PASS", ""))
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    load_dotenv(os.path.join(root, ".env"))
    if not args.password:
        args.password = os.environ.get("THERMAL_CAM_PASS", "")

    targets = parse_targets(args)
    if not targets:
        print("HATA: --ip / --ip-file / --cidr ile en az bir hedef verin.")
        sys.exit(2)

    print(f"Termal kamera kesif — {len(targets)} hedef, {datetime.now():%Y-%m-%d %H:%M:%S}")
    print(f"Kimlik: user={args.user or '-'} (digest destekli)")

    results = []
    with ThreadPoolExecutor(max_workers=16) as ex:
        for rec in ex.map(lambda h: scan_host(args, h), targets):
            results.append(rec)
            if rec["open_ports"]:
                th = " | ".join(f"{t['path']}={t['status']}" for t in rec["thermal"][:4]) or "-"
                print(f"  {rec['ip']:<16} port={rec['open_ports']} vendor={rec['vendor']}  termal[{th}]")
            else:
                print(f"  {rec['ip']:<16} yanit yok")

    out = args.out or os.path.join(root, "data", "ortak", "termal_kamera", "kesif",
                                   f"kesif_{datetime.now():%Y%m%d_%H%M%S}.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"created": datetime.now().isoformat(), "results": results}, f, ensure_ascii=False, indent=2)
    print(f"\nRapor: {out}")

    vendors = {}
    for r in results:
        if r["vendor"]:
            vendors[r["vendor"]] = vendors.get(r["vendor"], 0) + 1
    if vendors:
        print("Marka dagilimi:", vendors)
        print("Sonraki adim: 'thermal' bolumunde 200 donen endpoint'lerden veri kaynagi secilir.")


if __name__ == "__main__":
    main()
