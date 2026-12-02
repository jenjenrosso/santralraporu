"""
services/code_auditor.py
Statik Kod Güvenliği, Performans & Mimari Denetçisi
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Python AST (Abstract Syntax Tree) ve kurumsal siber güvenlik kuralları
kullanılarak tüm kod tabanını nesnel olarak analiz eder.
Sahte oylama veya uydurma metrikler içermez; doğrudan AST sözdizimini ve güvenlik açıklarını denetler.
"""

import os
import re
import ast
import json
import time
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

try:
    from config.data_paths import oku_ortak as _dp_ortak
    SUGGESTIONS_FILE = str(_dp_ortak("ai_code_suggestions.json"))
    AUDIT_STATE_FILE = str(_dp_ortak("code_audit_schedule.json"))
except Exception:
    SUGGESTIONS_FILE = os.path.join("data", "ai_code_suggestions.json")
    AUDIT_STATE_FILE = os.path.join("data", "code_audit_schedule.json")

# Zamanlama: tam tarama haftada bir, değişen-dosya taraması saatte bir.
FULL_SCAN_INTERVAL_SEC = 7 * 24 * 3600
INCREMENTAL_INTERVAL_SEC = 1 * 3600


def _atomic_write_json(path: str, obj: dict):
    """Yarım yazmaya karşı tmp+replace ile atomik JSON yazımı (UI ile eşzamanlı okumaya güvenli)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)

# Gizli anahtar kalıpları (API Key, Token, Parola)
SECRET_PATTERNS = [
    (re.compile(r"nvapi-[A-Za-z0-9_-]{30,}", re.IGNORECASE), "NVIDIA API Anahtarı Sızıntısı"),
    (re.compile(r"sk-[A-Za-z0-9]{25,}", re.IGNORECASE), "OpenAI / Model API Anahtarı"),
    (re.compile(r"ghp_[A-Za-z0-9]{30,}", re.IGNORECASE), "GitHub Personal Access Token"),
    (re.compile(r"bearer\s+['\"][A-Za-z0-9_\-\.]{30,}['\"]", re.IGNORECASE), "Sabit Bearer Yetkilendirme Belirteci"),
]

# POL-D-32 eşleme katmanı: iç kural -> politika kontrolü.
# Yeni politika-kökenli kurallar rule_id olarak doğrudan kontrol ID'sini taşır.
POLICY_MAP = {
    "SEC-001": ("DATA-04", "POL-D-32 §9 (Secret Detection)"),
    "SEC-002": ("OUT-02", "POL-D-32 §12 (Kod Çalıştırma Yasağı)"),
    "SEC-003": ("ARCH-06", "POL-D-32 §6 (Fail-Secure Davranış)"),
    "SEC-004": ("OUT-01", "POL-D-32 §12 (Çıktı Sanitizasyonu)"),
    "NET-001": ("PLT-02", "POL-D-32 §17 (Şifreleme / TLS Doğrulama)"),
    "PERF-001": (None, "İç kalite kuralı (politika dışı)"),
    "STAB-001": (None, "İç kalite kuralı (politika dışı)"),
    "ARCH-001": (None, "İç kalite kuralı (politika dışı)"),
    "DATA-001": (None, "İç kalite kuralı (politika dışı)"),
}


def _apply_policy_mapping(issues: list) -> list:
    """Her bulguya policy_id / policy_ref ekler (kanıt formatı)."""
    for it in issues:
        pol = POLICY_MAP.get(it.get("rule_id", ""))
        if pol is None:
            # Politika-kökenli kural: rule_id zaten kontrol ID'sidir.
            it.setdefault("policy_id", it.get("rule_id", "—"))
            it.setdefault("policy_ref", "POL-D-32 (doğrudan kontrol)")
        else:
            pid, ref = pol
            it.setdefault("policy_id", pid or "—")
            it.setdefault("policy_ref", ref)
    return issues


class CodeSecurityASTVisitor(ast.NodeVisitor):
    """
    Python AST ağacını dolaşarak kritik güvenlik, kararlılık ve performans açıklarını yakalar.
    """
    def __init__(self, filepath: str, lines: list):
        self.filepath = filepath
        self.lines = lines
        self.issues = []

    def visit_Call(self, node):
        # 1. Tehlikeli exec() veya eval() çağrısı
        if isinstance(node.func, ast.Name):
            if node.func.id in ("exec", "eval"):
                self.issues.append({
                    "id": f"{self.filepath}_{node.lineno}_RCE",
                    "file": self.filepath,
                    "line": node.lineno,
                    "rule_id": "SEC-002",
                    "category": "Kritik Güvenlik (RCE)",
                    "severity": "Kritik",
                    "audit_type": "AST Kural Denetimi",
                    "title": f"Dinamik Kod Yürütme ({node.func.id})",
                    "reason": f"'{node.func.id}()' çağrısı kullanıcı veya ajan girdisini doğrudan işletim sistemi yetkisiyle çalıştırır; Uzaktan Kod Çalıştırma (RCE) açığı yaratır.",
                    "impact": "Sistem Ele Geçirme / Yetkisiz Dosya Erişimi",
                    "recommendation": "Dinamik kod yürütme yerine güvenli AST ayrıştırıcı, kısıtlı fonksiyon haritası (whitelist) veya SafeEval mimarisi kullanın."
                })
            elif node.func.id == "system" and isinstance(getattr(node, 'ctx', None), ast.Load):
                pass
        elif isinstance(node.func, ast.Attribute):
            # os.system(...)
            if node.func.attr == "system" and isinstance(node.func.value, ast.Name) and node.func.value.id == "os":
                self.issues.append({
                    "id": f"{self.filepath}_{node.lineno}_OS_SYSTEM",
                    "file": self.filepath,
                    "line": node.lineno,
                    "rule_id": "SEC-002",
                    "category": "Kritik Güvenlik (RCE)",
                    "severity": "Kritik",
                    "audit_type": "AST Kural Denetimi",
                    "title": "İşletim Sistemi Komut Çağrısı (os.system)",
                    "reason": "os.system doğrudan kabuk komutu çalıştırır. Komut enjeksiyonu riski taşır.",
                    "impact": "Komut Enjeksiyonu / Shell Ele Geçirme",
                    "recommendation": "subprocess.run([arg1, arg2], shell=False) kullanarak parametreleri liste olarak geçin."
                })
            # iterrows()
            elif node.func.attr == "iterrows":
                self.issues.append({
                    "id": f"{self.filepath}_{node.lineno}_ITERROWS",
                    "file": self.filepath,
                    "line": node.lineno,
                    "rule_id": "PERF-001",
                    "category": "Performans & CPU",
                    "severity": "Yüksek",
                    "audit_type": "AST Kural Denetimi",
                    "title": "Yavaş Pandas iterrows() Döngüsü",
                    "reason": "10 dakikalık SCADA veya Event loglarında satır satır Python Series nesnesi oluşturarak CPU darboğazına ve yavaşlığa yol açar.",
                    "impact": "Aşırı CPU Döngüsü & Arayüz Donması",
                    "recommendation": "Vektörize NumPy/Pandas metotları (apply, vectorized conditions) veya df.itertuples() kullanın."
                })

            self._check_requests_call(node)
            self._check_unsafe_html(node)

        self._check_upload_policy(node)
        self._check_schema_less_parse(node)
        self._check_secret_in_log(node)
        self._check_auto_send(node)

        self.generic_visit(node)

    def _emit(self, suffix, rule_id, category, severity, title, reason, impact, recommendation, line=None):
        ln = line if line is not None else getattr(getattr(self, '_cur_node', None), 'lineno', 0)
        self.issues.append({
            "id": f"{self.filepath}_{ln}_{suffix}",
            "file": self.filepath,
            "line": ln,
            "rule_id": rule_id,
            "category": category,
            "severity": severity,
            "audit_type": "AST Kural Denetimi (POL-D-32)",
            "title": title,
            "reason": reason,
            "impact": impact,
            "recommendation": recommendation,
        })

    def _check_upload_policy(self, node):
        """INP-05: tip kısıtsız dosya yükleme (uzantı/boyut politikasız)."""
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "file_uploader"):
            return
        if isinstance(func.value, ast.Name) and func.value.id == "st":
            has_type = any(kw.arg == "type" for kw in node.keywords)
            if not has_type:
                self._cur_node = node
                self._emit("UPLOAD", "INP-05", "Girdi Güvenliği (Dosya Yükleme)", "Orta",
                           "Tip Kısıtsız Dosya Yükleme (INP-05)",
                           "file_uploader çağrısında 'type' kısıtı yok; zararlı/yanlış dosya türü işlenebilir.",
                           "Zararlı Dosya Yükleme / Hatalı Veri İşleme",
                           "type=[...] ile uzantı kısıtı ve boyut kontrolü ekleyin.")

    def _check_schema_less_parse(self, node):
        """OUT-05: şemasız JSON okuma (beklenmeyen alan/komut riski)."""
        func = node.func
        if not isinstance(func, ast.Attribute):
            return
        mod = func.value.id if isinstance(func.value, ast.Name) else ""
        if not ((func.attr == "loads" and mod == "json")
                or (func.attr == "read_json" and mod in ("pd", "pandas"))
                or (func.attr == "safe_load" and mod in ("yaml", "yml"))):
            return
        if not node.args:
            return
        if isinstance(node.args[0], ast.Constant):
            return
        self._cur_node = node
        self._emit("SCHEMA", "OUT-05", "Çıktı/Girdi Doğrulama", "Orta",
                   "Şemasız Yapılandırılmış Veri Okuma (OUT-05)",
                   "Harici/dinamik metin şema doğrulamasız ayrıştırılıyor; beklenmeyen alan veya komut içeri girebilir.",
                   "Enjeksiyon / Bozuk Veri İşleme",
                   "jsonschema veya pydantic ile şema doğrulaması ekleyin.")

    _LOG_ATTRS = ("debug", "info", "warning", "error", "critical", "exception")
    _SECRET_WORDS = ("password", "passwd", "pwd", "secret", "token", "api_key", "apikey",
                     "private_key", "connection_string", "prompt")

    def _name_has_secret(self, n):
        if isinstance(n, ast.Name):
            nm = n.id.lower()
        elif isinstance(n, ast.Attribute):
            nm = (n.attr or "").lower()
        else:
            return False
        return any(w in nm for w in self._SECRET_WORDS)

    def _check_secret_in_log(self, node):
        """LOG-02: loga secret/PII basımı."""
        func = node.func
        is_logger = isinstance(func, ast.Attribute) and func.attr in self._LOG_ATTRS \
            and isinstance(func.value, ast.Name) and func.value.id in ("logger", "log", "logging")
        is_print = isinstance(func, ast.Name) and func.id == "print"
        if not (is_logger or is_print):
            return
        hit = False
        for a in node.args:
            if isinstance(a, ast.JoinedStr):
                for v in a.values:
                    if isinstance(v, ast.FormattedValue) and self._name_has_secret(v.value):
                        hit = True
            elif self._name_has_secret(a):
                hit = True
        if hit:
            self._cur_node = node
            self._emit("LOGSECRET", "LOG-02", "Log Mahremiyeti", "Yüksek",
                       "Loga Secret/Kimlik Bilgisi Basımı (LOG-02)",
                       "Parola/token/prompt log satırına gömülüyor; log sızıntısında kimlik bilgisi ifşa olur.",
                       "Kimlik Bilgisi İfşası (S1-Olay Sınıfı)",
                       "Hassas değeri loglamayın; ID/maskeleme kullanın, secret'ı revoke/rotate edin.")

    def _check_auto_send(self, node):
        """AGT-02: insan onaysız otomatik dış gönderim."""
        for kw in node.keywords:
            if kw.arg in ("auto_send", "is_auto_send") and isinstance(kw.value, ast.Constant) \
                    and kw.value.value is True:
                self._cur_node = node
                self._emit("AUTOSEND", "AGT-02", "Otomasyon / İnsan Onayı", "Yüksek",
                           "Onaysız Otomatik Dış Gönderim (AGT-02)",
                           "Kritik dış işlem (e-posta/gönderim) insan onayı olmadan otomatik tetikleniyor.",
                           "Yetkisiz Dış Etki / Yanlış Alıcı",
                           "Gönderim öncesi açık onay akışı (approval flow) zorunlu tutun.")
                break

    def visit_FunctionDef(self, node):
        """RET-01: saklama süresiz önbellek (sınırsız retention)."""
        for dec in node.decorator_list:
            d = dec.func if isinstance(dec, ast.Call) else dec
            if not isinstance(d, ast.Attribute):
                continue
            if not (isinstance(d.value, ast.Name) and d.value.id == "st"):
                continue
            if d.attr not in ("cache_data", "cache_resource"):
                continue
            kws = dec.keywords if isinstance(dec, ast.Call) else []
            if not any(kw.arg in ("ttl", "max_entries") for kw in kws):
                self._cur_node = node
                self._emit("CACHE", "RET-01", "Saklama / Retention", "Orta",
                           "Süresiz Önbellek (RET-01)",
                           "Önbellekte ttl/max_entries yok; veri sınıfına göre saklama süresi tanımsız.",
                           "Aşırı Saklama / Bayat Veri",
                           "ttl ve max_entries ekleyin; saklama matrisine işleyin.")
        self.generic_visit(node)

    def _check_requests_call(self, node):
        """SEC-003 (timeout yok) ve NET-001 (SSL doğrulamasız çağrı) AST denetimi.

        Not: SSL kontrolü bilerek dize araması DEĞİL, AST anahtar-kelime
        denetimidir; böylece denetçi kendi kendini tetiklemez ve güvenlik
        testindeki tripwire saf kalır.
        """
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr in ("get", "post", "put", "delete", "patch", "head")):
            return
        if not (isinstance(func.value, ast.Name) and func.value.id == "requests"):
            return
        has_timeout = False
        verify_off = False
        for kw in node.keywords:
            if kw.arg == "timeout":
                has_timeout = True
            if kw.arg == "verify" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                verify_off = True
        if verify_off:
            self.issues.append({
                "id": f"{self.filepath}_{node.lineno}_SSL",
                "file": self.filepath,
                "line": node.lineno,
                "rule_id": "NET-001",
                "category": "Ağ & İletişim Güvenliği",
                "severity": "Orta",
                "audit_type": "AST Kural Denetimi",
                "title": "SSL Doğrulama Atlaması (verify kapalı)",
                "reason": "SSL/TLS sertifika doğrulamasının kapatılması ağ trafiğinin üçüncü taraflarca dinlenebilmesine (Ortadaki Adam / MITM) yol açar.",
                "impact": "Ağ Trafiği Dinleme (MITM) Riski",
                "recommendation": "Doğrulamayı kapatmak yerine kurumsal CA sertifikasını certifi/truststore paketine tanıtın."
            })
        if not has_timeout:
            self.issues.append({
                "id": f"{self.filepath}_{node.lineno}_NO_TIMEOUT",
                "file": self.filepath,
                "line": node.lineno,
                "rule_id": "SEC-003",
                "category": "Ağ & Dayanıklılık",
                "severity": "Orta",
                "audit_type": "AST Kural Denetimi",
                "title": "Zaman Aşımsız HTTP Çağrısı (timeout yok)",
                "reason": "requests çağrısında timeout parametresi yok; karşı taraf yanıt vermezse uygulama süresiz donar ve tüm kullanıcılar kilitlenir.",
                "impact": "Arayüz Donması / Hizmet Kesintisi",
                "recommendation": "requests.get/post(..., timeout=15) parametresi ekleyin."
            })

    def _check_unsafe_html(self, node):
        """SEC-004: değişken gömülü unsafe_allow_html (XSS riski). Statik HTML'lere dokunmaz."""
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr in ("markdown", "write")):
            return
        unsafe = any(
            kw.arg == "unsafe_allow_html" and isinstance(kw.value, ast.Constant) and kw.value.value is True
            for kw in node.keywords
        )
        if not unsafe or not node.args:
            return
        html_arg = node.args[0]
        has_interp = isinstance(html_arg, ast.JoinedStr)
        if not has_interp and isinstance(html_arg, ast.Call):
            f = html_arg.func
            if isinstance(f, ast.Attribute) and f.attr == "format":
                has_interp = True
        if not has_interp and isinstance(html_arg, ast.BinOp) and isinstance(html_arg.op, ast.Mod):
            has_interp = True
        if not has_interp:
            return
        self.issues.append({
            "id": f"{self.filepath}_{node.lineno}_UNSAFE_HTML",
            "file": self.filepath,
            "line": node.lineno,
            "rule_id": "SEC-004",
            "category": "Arayüz & XSS",
            "severity": "Orta",
            "audit_type": "AST Kural Denetimi",
            "title": "Değişken İçeren unsafe_allow_html (XSS)",
            "reason": "HTML şablonuna değişken gömülüp unsafe_allow_html=True ile basılıyor; değişkende betik varsa kullanıcı tarayıcısında çalışır.",
            "impact": "Kötü Amaçlı Betik Çalışması (XSS)",
            "recommendation": "Değişkenleri html.escape() ile kaçışlayın veya metni bileşen (st.text/st.code) olarak basın."
        })

    def visit_ExceptHandler(self, node):
        # 2. Sessiz Hata Yutma (Bare except veya except Exception: pass)
        is_bare = node.type is None
        is_broad = False
        if node.type is not None and isinstance(node.type, ast.Name):
            if node.type.id in ("Exception", "BaseException"):
                is_broad = True

        # Gövdede sadece pass veya continue var mı?
        is_silent = False
        if len(node.body) == 1:
            first_stmt = node.body[0]
            if isinstance(first_stmt, (ast.Pass, ast.Continue)):
                is_silent = True
            elif isinstance(first_stmt, ast.Expr) and isinstance(first_stmt.value, ast.Constant):
                is_silent = True

        if is_bare or (is_broad and is_silent):
            kind = "Çıplak 'except:'" if is_bare else f"Sessiz '{node.type.id}: pass'"
            self.issues.append({
                "id": f"{self.filepath}_{node.lineno}_EXCEPT",
                "file": self.filepath,
                "line": node.lineno,
                "rule_id": "STAB-001",
                "category": "Kararlılık & Hata Yönetimi",
                "severity": "Yüksek" if is_bare else "Orta",
                "audit_type": "AST Kural Denetimi",
                "title": f"Sessiz Hata Yutma ({kind})",
                "reason": f"{kind} kullanımı, sistemdeki veri bozulmalarını, bağlantı kopmalarını ve kritik hataları geliştiriciden gizler.",
                "impact": "Sessiz Veri Bozulması & Hata Teşhis İmkansızlığı",
                "recommendation": "Özel hata türünü yakalayın (örn: FileNotFoundError, KeyError) ve logger.error(...) ile loglayın."
            })

        self.generic_visit(node)


def analyze_file_security_and_quality(filepath: str, apply_excludes: bool = True) -> list:
    """
    Belirtilen tek bir Python dosyasını AST ve regex ile denetler.
    apply_excludes=False: test-dizini dışlaması uygulanmaz (tamamlayıcı
    denetimler için); kendimiz (code_auditor) her durumda dışlanır.
    """
    issues = []
    rel_path = os.path.relpath(filepath).replace("\\", "/")
    parts = rel_path.split("/")

    # Kendi kendimizi veya test dosyalarını dışla (yol-bileseni bazli;
    # alt-string eslesmesi pytest tmp dizinlerini de yutuyordu).
    if "code_auditor.py" in rel_path:
        return []
    if apply_excludes and (any(p == "tests" for p in parts)
                           or parts[-1].startswith("test_")):
        return []

    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
            lines = content.splitlines()

        # 1. AST Ağacı Analizi
        try:
            tree = ast.parse(content, filename=filepath)
            visitor = CodeSecurityASTVisitor(rel_path, lines)
            visitor.visit(tree)
            issues.extend(visitor.issues)
        except SyntaxError:
            pass

        # 2. Satır Düzeyinde Güvenlik ve Mimari Kontrolleri
        for idx, line in enumerate(lines, 1):
            stripped = line.strip()
            
            # Yorum satırlarını atla
            if stripped.startswith("#"):
                continue

            # A. Sabit API Anahtarları (Hardcoded Secrets)
            for pat, secret_desc in SECRET_PATTERNS:
                if pat.search(line):
                    issues.append({
                        "id": f"{rel_path}_{idx}_SECRET",
                        "file": rel_path,
                        "line": idx,
                        "rule_id": "SEC-001",
                        "category": "Kritik Güvenlik (Sızıntı)",
                        "severity": "Kritik",
                        "audit_type": "Regex Güvenlik Denetimi",
                        "title": f"Sabit Kodlanmış Anahtar: {secret_desc}",
                        "reason": "API anahtarları ve belirteçler kaynak kod içine düz metin olarak gömülmemelidir. Kod tabanı paylaşıldığında kimlik bilgisi ifşa olur.",
                        "impact": "Kimlik Bilgisi Hırsızlığı & Yetkisiz API Tüketimi",
                        "recommendation": "Anahtarı koddan temizleyip os.getenv('API_KEY') veya .env dosyasından okuyun."
                    })

            # B. Sabit Windows Yolları (Hardcoded Absolute Path).
            # os.environ.get/getenv varsayılanları MEŞRU kalıptır (örn. WINDIR
            # yoksa C:\Windows), işaretlenmez.
            if (("C:\\" in stripped or "c:\\" in stripped) and not stripped.startswith("#")
                    and "os.environ.get" not in stripped and "os.getenv" not in stripped
                    and "getenv(" not in stripped):
                issues.append({
                    "id": f"{rel_path}_{idx}_PATH",
                    "file": rel_path,
                    "line": idx,
                    "rule_id": "ARCH-001",
                    "category": "Mimari & Taşınabilirlik",
                    "severity": "Düşük",
                    "audit_type": "Kural Denetimi",
                    "title": "Sabit (Hardcoded) Disk Yolu",
                    "reason": "Mutlak disk yolları projenin Linux, Docker konteynerleri veya başka bir sunucuda çalışmasını engeller.",
                    "impact": "Ortam Bağımlılığı & Taşınabilirlik Kaybı",
                    "recommendation": "os.path.join() ile göreceli (relative) dizin yolları veya pathlib kullanın."
                })

            # C. Eksik Santral Filtresi (Veri Bütünlüğü Riski)            # YALNIZCA ham oturum çerçeveleri (df_scada/df_event) hedeflenir:
            # süzülmüş türevler (df_*filtered, df_t, maske) normal kalıptır ve
            # işaretlenmez. Bu daraltma kural gürültüsünü bitirir.
            if ("['Turbine'] ==" in stripped or '["Turbine"] ==' in stripped
                    or "['turbin'] ==" in stripped or '["turbin"] ==' in stripped):
                _m_frame = re.search(r"(\w+)\s*\[", stripped)
                _frame = _m_frame.group(1).lower() if _m_frame else ""
                if _frame not in ("df_scada", "df_event"):
                    continue
                # Önceki 15 satırda plant filtresi aranır
                prev_chunk = "\n".join(lines[max(0, idx - 15):idx])
                if not any(k in prev_chunk.lower() for k in ["plant", "santral", "facility"]):
                    issues.append({
                        "id": f"{rel_path}_{idx}_NO_PLANT_FILTER",
                        "file": rel_path,
                        "line": idx,
                        "rule_id": "DATA-001",
                        "category": "Veri Bütünlüğü & İzolasyon",
                        "severity": "Orta",
                        "audit_type": "Kural Denetimi",
                        "title": "Eksik Santral Filtresi (Veri Sızıntısı Riski)",
                        "reason": "Türbin filtresi yapılırken aktif santral kontrol edilmiyor. Farklı santrallerdeki aynı adlı türbinlerin (örn. WTG01) verileri birbirine karışabilir.",
                        "impact": "Santraller Arası Veri Kirlenmesi & Hatalı Raporlama",
                        "recommendation": "Türbin sorgusundan önce 'df[df['Plant'] == active_plant]' filtresi uygulayın."
                    })

            # D. Sabit Varsayılan Parola (IAM-04 / DATA-04, POL-D-32 §10).
            # Degisken adi parola cagristirip degeri tirnakli sabit olan atamalar;
            # fonksiyon cagrilari (generate_password_hash(...)) ve type="password"
            # gibi HTML oznitelikleri eslesmez.
            if re.search(r"(?i)\b\w*(password|passwd|pwd|parola|sifre)\b\s*=\s*['\"][^'\"]+['\"]", stripped):
                issues.append({
                    "id": f"{rel_path}_{idx}_DEFPASS",
                    "file": rel_path,
                    "line": idx,
                    "rule_id": "IAM-04",
                    "category": "Kritik Güvenlik (Kimlik Bilgisi)",
                    "severity": "Kritik",
                    "audit_type": "Kural Denetimi (POL-D-32)",
                    "title": "Sabit Varsayılan Parola (IAM-04)",
                    "reason": "Parola değişkenine düz metin sabit atanmış; kod paylaşımında kimlik bilgisi ifşa olur, istisnası yoktur.",
                    "impact": "Yetkisiz Yönetici Erişimi",
                    "recommendation": "Kurumsal vault + rotasyon kullanın; tespitte revoke/rotate edip güvenlik olayı açın."
                })
            if "Borusan2026!" in stripped:
                issues.append({
                    "id": f"{rel_path}_{idx}_KNOWNSECRET",
                    "file": rel_path,
                    "line": idx,
                    "rule_id": "IAM-04",
                    "category": "Kritik Güvenlik (Kimlik Bilgisi)",
                    "severity": "Kritik",
                    "audit_type": "Kural Denetimi (POL-D-32)",
                    "title": "Bilinen Varsayılan Parola Kalıntısı (IAM-04)",
                    "reason": "Daha önce sızmış varsayılan parola metni kodda duruyor; istisnası yoktur.",
                    "impact": "Yetkisiz Yönetici Erişimi",
                    "recommendation": "Metni koddan tamamen temizleyip parolayı rotate edin."
                })

            # E. Denetim Kaydı Kurcalama (LOG-03, POL-D-32 §18).
            if re.search(r"(?i)\b(DELETE\s+FROM|DROP\s+TABLE)\b[^\n]*(audit|log)", stripped) \
                    or re.search(r"(os\.(remove|unlink)|Path\(.*\)\.unlink|unlink\(\))\s*\([^)]*(audit|log)", stripped):
                issues.append({
                    "id": f"{rel_path}_{idx}_AUDITTAMPER",
                    "file": rel_path,
                    "line": idx,
                    "rule_id": "LOG-03",
                    "category": "Denetim Bütünlüğü",
                    "severity": "Yüksek",
                    "audit_type": "Kural Denetimi (POL-D-32)",
                    "title": "Denetim Loguna Silme/Düşürme (LOG-03)",
                    "reason": "Audit/log kaydına silme veya düşürme işlemi; değişmezlik (tamper-evident) ihlali.",
                    "impact": "Kanıt Kaybı / Denetim Körlüğü",
                    "recommendation": "Logları append-only tutun; saklama-silme matrisine bağlayın."
                })

    except Exception as e:
        logger.warning("Dosya analiz edilirken hata: %s (%s)", filepath, e)

    _apply_policy_mapping(issues)
    return issues


def scan_all_codebase(root_dir: str = "."):
    """
    Tüm Python dosyalarını tarayarak gerçek AST ve güvenlik bulgularını data/ai_code_suggestions.json dosyasına kaydeder.
    """
    all_suggestions = []
    file_mtimes = {}

    for fpath in _collect_py_files(root_dir):
        all_suggestions.extend(analyze_file_security_and_quality(fpath))
        try:
            rel = os.path.relpath(fpath).replace("\\", "/")
            file_mtimes[rel] = os.stat(fpath).st_mtime_ns
        except OSError:
            pass

    # Kritiklik sırasına göre sırala
    severity_weight = {"Kritik": 0, "Yüksek": 1, "Orta": 2, "Düşük": 3}
    all_suggestions.sort(key=lambda x: severity_weight.get(x.get("severity", "Orta"), 9))

    report = {
        "last_scan": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_issues_found": len(all_suggestions),
        "critical_count": sum(1 for s in all_suggestions if s.get("severity") == "Kritik"),
        "high_count": sum(1 for s in all_suggestions if s.get("severity") == "Yüksek"),
        "medium_count": sum(1 for s in all_suggestions if s.get("severity") == "Orta"),
        "low_count": sum(1 for s in all_suggestions if s.get("severity") == "Düşük"),
        "suggestions": all_suggestions,
        "scan_mode": "full",
        "file_mtimes": file_mtimes
    }

    _atomic_write_json(SUGGESTIONS_FILE, report)

    return report


def get_latest_suggestions():
    """
    Mevcut analiz raporunu getirir; yoksa yeni bir tarama başlatır.
    """
    if not os.path.exists(SUGGESTIONS_FILE):
        return scan_all_codebase()
        
    try:
        with open(SUGGESTIONS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return scan_all_codebase()


IGNORE_DIRS = {".git", "venv", ".venv", "env", "__pycache__", "archive",
               ".pytest_cache", "scratch", ".system_generated"}


def _collect_py_files(root_dir: str = ".") -> list:
    """Taranacak Python dosyalarını (yoksayılan klasörler hariç) sıralı liste olarak döndürür."""
    found = []
    for root, dirs, files in os.walk(root_dir):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS and not d.startswith(".")]
        for f in files:
            if f.endswith(".py"):
                found.append(os.path.join(root, f))
    return sorted(found)


def _split_changed(current_files: list, old_mtimes: dict):
    """
    Değişen/yeni dosyalar ile silinenleri ayırır.
    Döndürür: (changed_or_new_paths, deleted_rel_paths)
    """
    changed = []
    cur_rel = {}
    for fpath in current_files:
        rel = os.path.relpath(fpath).replace("\\", "/")
        cur_rel[rel] = fpath
        try:
            if os.stat(fpath).st_mtime_ns != old_mtimes.get(rel):
                changed.append(fpath)
        except OSError:
            continue
    deleted = [rel for rel in old_mtimes if rel not in cur_rel]
    return changed, deleted


def scan_changed_only(root_dir: str = ".") -> dict:
    """
    SAATLİK artımlı tarama: yalnızca değişen/yeni dosyaları analiz eder,
    silinenlerin bulgularını düşürür, raporu birleştirip yazar.
    Değişiklik yoksa diske dokunmadan mevcut raporu döndürür.
    """
    try:
        with open(SUGGESTIONS_FILE, "r", encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        return scan_all_codebase(root_dir)
    old_mtimes = old.get("file_mtimes") or {}
    if not old_mtimes:
        return scan_all_codebase(root_dir)

    current = _collect_py_files(root_dir)
    changed, deleted = _split_changed(current, old_mtimes)
    if not changed and not deleted:
        return old

    changed_rel = {os.path.relpath(p).replace("\\", "/") for p in changed}
    kept = [s for s in old.get("suggestions", [])
            if s.get("file") not in changed_rel and s.get("file") not in set(deleted)]
    for fpath in changed:
        kept.extend(analyze_file_security_and_quality(fpath))

    severity_weight = {"Kritik": 0, "Yüksek": 1, "Orta": 2, "Düşük": 3}
    kept.sort(key=lambda x: severity_weight.get(x.get("severity", "Orta"), 9))

    new_mtimes = {rel: mt for rel, mt in old_mtimes.items() if rel not in set(deleted)}
    for fpath in changed:
        try:
            rel = os.path.relpath(fpath).replace("\\", "/")
            new_mtimes[rel] = os.stat(fpath).st_mtime_ns
        except OSError:
            pass

    report = {
        "last_scan": old.get("last_scan", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        "last_incremental": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_issues_found": len(kept),
        "critical_count": sum(1 for s in kept if s.get("severity") == "Kritik"),
        "high_count": sum(1 for s in kept if s.get("severity") == "Yüksek"),
        "medium_count": sum(1 for s in kept if s.get("severity") == "Orta"),
        "low_count": sum(1 for s in kept if s.get("severity") == "Düşük"),
        "suggestions": kept,
        "scan_mode": "incremental",
        "files_rescanned": len(changed),
        "file_mtimes": new_mtimes
    }
    _atomic_write_json(SUGGESTIONS_FILE, report)
    return report


def _load_audit_state() -> dict:
    try:
        with open(AUDIT_STATE_FILE, "r", encoding="utf-8") as f:
            st = json.load(f)
            return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def run_due_audits(now: float = None) -> tuple:
    """
    Zamanlayıcının her döngüde çağıracağı kapı: zamanı gelen taramayı çalıştırır.
    Haftada bir tam tarama, saatte bir artımlı tarama.
    Döndürür: ("full"|"incremental"|None, rapor_veya_None). Asla exception yükseltmez.
    """
    try:
        now = time.time() if now is None else float(now)
        state = _load_audit_state()
        last_full = float(state.get("last_full", 0) or 0)
        last_incr = float(state.get("last_incremental", 0) or 0)

        if now - last_full >= FULL_SCAN_INTERVAL_SEC:
            report = scan_all_codebase()
            state["last_full"] = now
            state["last_incremental"] = now
            _atomic_write_json(AUDIT_STATE_FILE, state)
            return ("full", report)
        if now - last_incr >= INCREMENTAL_INTERVAL_SEC:
            report = scan_changed_only()
            state["last_incremental"] = now
            _atomic_write_json(AUDIT_STATE_FILE, state)
            return ("incremental", report)
        return (None, None)
    except Exception as exc:
        logger.warning("Zamanlanmış kod denetimi atlandı: %s", exc)
        return (None, None)
