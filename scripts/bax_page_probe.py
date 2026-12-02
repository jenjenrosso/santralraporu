"""
BAX sayfa/probe kesfi — SALT-OKUNUR.
Portal HTML'ini ve statik JS dosyalarini listeleyerek servis adlarini/operasyon
adlarini bulmayi dener. Gizli bilgi yazmaz.
"""
import os
import re
import sys
import requests
import truststore

truststore.inject_into_ssl()

BASE = "https://bax.borusanenbwenerji.com"

def load_dotenv(path):
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(root, ".env"))

H = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,*/*",
}
C = {
    "ASP.NET_SessionId": os.environ.get("BAX_ASPNET_SESSIONID", ""),
    ".BAX_TKN": os.environ.get("BAX_TKN", ""),
    "__RequestVerificationToken_L2VzcHg1": os.environ.get("BAX_VERIFICATION_TOKEN", ""),
    "IngressCookie": os.environ.get("BAX_INGRESS_COOKIE", ""),
}

paths = [
    "/espx/",
    "/espx/RealTime/WindPortfolio",
    "/espx/Home/Index",
    "/espx/Account/Login",
    "/espx/Scripts/",
    "/espx/bundles/",
    "/espx/Content/",
]
for p in paths:
    try:
        r = requests.get(BASE + p, headers=H, cookies=C, timeout=12, allow_redirects=True)
    except Exception as e:
        print(f"[ERR ] {p} -> {type(e).__name__}: {str(e)[:80]}")
        continue
    print(f"[{r.status_code:>3}] {p}  final={r.url.replace(BASE,'')}  len={len(r.text)}  ct={r.headers.get('Content-Type','')[:40]}")
    if r.status_code == 200 and "html" in r.headers.get("Content-Type", ""):
        srcs = re.findall(r'(?:src|href)="([^"]+\.(?:js|css)(?:\?[^\"]*)?)"', r.text)
        for s in srcs[:25]:
            print("      ", s)
        svcs = sorted(set(re.findall(r"[A-Za-z0-9_]+\.svc", r.text)))
        if svcs:
            print("       svc:", svcs)
