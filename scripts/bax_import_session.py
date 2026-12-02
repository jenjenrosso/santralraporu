"""
BAX tarayici oturumunu .env dosyasina aktarir (SALT-OKUNUR, tek seferlik).

Yontem:
  1) BAX sayfasinda F12 -> Network -> Fetch/XHR -> "SubscriptionPoll" istegine sag tikla
  2) "Copy as cURL (bash)" (veya "Copy as fetch") ile kopyala
  3) Kopyaladigin metni `bax_session.txt` dosyasina yapistir (proje kokune)
  4) Calistir:  python scripts/bax_import_session.py bax_session.txt

Betik; cURL/fetch metnindeki cookie'leri ve JSON govdesindeki subscription handle'i
(.env'deki BAX_* anahtarlari) otomatik gunceller. Gizli degerler ekrana yazilmaz.

Gereksinim: curl metninde mutlaka cookie basligi ve govde bulunmali.
"""

import argparse
import json
import os
import re
import sys

BAX_KEYS = [
    "BAX_SUBSCRIPTION_HANDLE",
    "BAX_ASPNET_SESSIONID",
    "BAX_TKN",
    "BAX_VERIFICATION_TOKEN",
    "BAX_INGRESS_COOKIE",
]


def parse_curl(text):
    """cURL / fetch metninden cookie'leri, handle'i ve URL'i cikarir."""
    out = {"cookies": {}, "handle": None, "url": None, "method": None}

    # --- URL ---
    m = re.search(r"https://bax\.[^\s'\"\\]+", text)
    if m:
        out["url"] = m.group(0)

    # --- Cookie basligi (curl -H 'cookie: a=1; b=2' veya fetch "cookie":"a=1; b=2") ---
    cookie_blob = None
    for pat in (r"cookie:\s*([^'\"\n]+)", r"['\"]cookie['\"]\s*:\s*['\"]([^'\"]+)['\"]",
                r"--cookie\s+['\"]?([^'\"\\\s]+)['\"]?", r"-b\s+['\"]?([^'\"\\\s]+)['\"]?"):
        m = re.search(pat, text, re.IGNORECASE)
        if m and "=" in m.group(1):
            cookie_blob = m.group(1)
            break
    if cookie_blob:
        cookie_blob = cookie_blob.replace("\\n", " ").replace('\\"', '"')
        for part in cookie_blob.split(";"):
            part = part.strip()
            if not part or "=" not in part:
                continue
            k, v = part.split("=", 1)
            out["cookies"][k.strip()] = v.strip()

    # --- Govde JSON: handle ---
    m = re.search(r'["\']H["\']\s*:\s*["\']([^"\']+)["\']', text)
    if m:
        out["handle"] = m.group(1)

    # Govdeyi JSON olarak da dene (bazi kopyalar body'yi tek satirda verir)
    if out["handle"] is None:
        for pat in (r"data:\s*'([^']+)'", r"data=\s*'([^']+)'", r"--data-raw\s+'([^']+)'",
                    r'body:\s*JSON\.stringify\((\{.*?\})\)'):
            m = re.search(pat, text, re.DOTALL)
            if m:
                try:
                    payload = json.loads(m.group(1))
                    out["handle"] = payload.get("request", {}).get("H")
                except Exception:
                    pass
            if out["handle"]:
                break

    return out


def map_cookies(cookies):
    """Tarayici cookie adlarini .env anahtarlarina esler."""
    env = {}
    for k, v in cookies.items():
        if k.lower() == "asp.net_sessionid":
            env["BAX_ASPNET_SESSIONID"] = v
        elif k.lower() == ".bax_tkn":
            env["BAX_TKN"] = v
        elif k.lower().startswith("__requestverificationtoken"):
            env["BAX_VERIFICATION_TOKEN"] = v
        elif k.lower() == "ingresscookie":
            env["BAX_INGRESS_COOKIE"] = v
    return env


def update_env(env_path, updates):
    lines = []
    if os.path.exists(env_path):
        lines = open(env_path, encoding="utf-8").read().splitlines()

    seen = set()
    for i, line in enumerate(lines):
        stripped = line.strip()
        if "=" in stripped and not stripped.startswith("#"):
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                lines[i] = f"{key}={updates[key]}"
                seen.add(key)
    for key, val in updates.items():
        if key not in seen:
            lines.append(f"{key}={val}")
    with open(env_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).rstrip() + "\n")
    return env_path


def verify(root):
    """Guncel oturumla canli sinyal sayisini dogrular."""
    sys.path.insert(0, root)
    for line in open(os.path.join(root, ".env"), encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ[k.strip()] = v.strip()
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:
        pass
    import requests

    base = "https://bax.borusanenbwenerji.com"
    cookies = {
        "ASP.NET_SessionId": os.environ.get("BAX_ASPNET_SESSIONID", ""),
        ".BAX_TKN": os.environ.get("BAX_TKN", ""),
        "__RequestVerificationToken_L2VzcHg1": os.environ.get("BAX_VERIFICATION_TOKEN", ""),
        "IngressCookie": os.environ.get("BAX_INGRESS_COOKIE", ""),
    }
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": f"{base}/espx/RealTime/WindPortfolio",
    }
    payload = {"request": {"H": os.environ.get("BAX_SUBSCRIPTION_HANDLE", ""), "R": True}}
    url = f"{base}/espx/Services/OpcLiveDataBroker.svc/json/SubscriptionPoll"
    try:
        r = requests.post(url, json=payload, headers=headers, cookies=cookies, timeout=15)
    except Exception as e:
        print(f"  Dogrulama hatasi: {type(e).__name__}: {str(e)[:120]}")
        return
    print(f"  SubscriptionPoll -> HTTP {r.status_code}")
    if r.status_code != 200:
        print("  govde:", (r.text or "")[:200])
        return
    try:
        items = (r.json().get("d") or {}).get("I") or []
    except Exception:
        print("  JSON parse edilemedi:", (r.text or "")[:200])
        return
    print(f"  Gelen sinyal noktasi: {len(items)}")
    for it in items[:5]:
        print(f"    H={it.get('H')} V={it.get('V')} Q={it.get('Q')}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("curl_file", nargs="?", default="bax_session.txt")
    ap.add_argument("--env", default=None)
    ap.add_argument("--no-verify", action="store_true")
    args = ap.parse_args()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env_path = args.env or os.path.join(root, ".env")

    if not os.path.exists(args.curl_file):
        print(f"HATA: {args.curl_file} bulunamadi.\n"
              f"Tarayicida SubscriptionPoll istegini 'Copy as cURL (bash)' ile kopyalayip\n"
              f"bu dosyaya yapistir.")
        sys.exit(2)

    text = open(args.curl_file, encoding="utf-8", errors="replace").read()
    parsed = parse_curl(text)

    print("--- Cozumlenen istek ---")
    print("  URL   :", parsed["url"] or "-")
    print("  Handle:", parsed["handle"] or "-")
    print("  Cookie adlari:", ", ".join(sorted(parsed["cookies"])) or "-")

    if not parsed["cookies"]:
        print("HATA: curl metninde cookie bulunamadi. 'Copy as cURL (bash)' kullandigindan emin ol.")
        sys.exit(3)

    updates = map_cookies(parsed["cookies"])
    if parsed["handle"]:
        updates["BAX_SUBSCRIPTION_HANDLE"] = parsed["handle"]
    if not updates:
        print("HATA: eslesen BAX cookie bulunamadi (ASP.NET_SessionId / .BAX_TKN / IngressToken bekleniyor).")
        sys.exit(4)

    for k, v in updates.items():
        print(f"  {k}: {len(v)} karakter")
    update_env(env_path, updates)
    print(f"\n.env guncellendi: {env_path}")

    if not args.no_verify:
        print("\n--- Dogrulama ---")
        verify(root)


if __name__ == "__main__":
    main()
