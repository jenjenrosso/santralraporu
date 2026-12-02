"""
Alt Taşeron Personel Evrakları Otomatik İnceleme ve OCR/Kural Motoru
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Bu servis:
1. Gelen e-posta eklerindeki (PDF) personel belgelerini okur.
2. Belge türünü (Sağlık Raporu EK-2, Yüksekte Çalışma, GWO, EKAT, MYK vb.) tespit eder.
3. Personel Ad-Soyad, TC No, Belge Tarihi ve Son Geçerlilik Tarihini ayıklar.
4. Mevzuata ve kurumsal İSG standartlarına göre geçerlilik kararını verir.
"""

import os
import re
import datetime
import logging
from typing import Dict, Any, Optional, Tuple

logger = logging.getLogger(__name__)

# Standart Belge Geçerlilik Süreleri (Ay Cinsinden)
DEFAULT_VALIDITY_MONTHS = {
    "Sağlık Raporu (EK-2)": 12,                  # Tehlikeli/Çok Tehlikeli Sınıfta 1 Yıl
    "Yüksekte Çalışma Eğitimi": 24,              # Genelde 2 Yıl (Kuruma göre 1-2 Yıl)
    "GWO - BST (Temel Güvenlik Eğitimi)": 24,    # GWO BST 2 Yıl
    "EKAT Yüksek Gerilim İzin Belgesi": 60,      # TEİAŞ EKAT 5 Yıl
    "Temel İSG Eğitimi": 12,                     # Çok Tehlikeli Sınıfta 1 Yıl
    "Mesleki Yeterlilik Belgesi (MYK)": 60,      # MYK 5 Yıl
    "İlkyardımcı Sertifikası": 36,               # 3 Yıl
    "Yangın Eğitimi": 12                         # 1 Yıl
}


_ocr_engine = None


def get_ocr_engine():
    """RapidOCR motorunu tembel yükler ve önbelleğe alır (model ilk çağrıda yüklenir)."""
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr_engine = RapidOCR()
    return _ocr_engine


def _ocr_image_text(engine, arr) -> str:
    """Tek görüntü dizisini OCR'dan geçirip güven eşiğini geçen satırları döndürür."""
    texts = []
    result, _ = engine(arr)
    for _box, txt, conf in (result or []):
        try:
            keep = txt and float(conf) >= 0.3
        except (TypeError, ValueError):
            keep = bool(txt)
        if keep:
            texts.append(str(txt))
    return "\n".join(texts).strip()


def _preprocess_for_ocr(pil_img):
    """Kötü tarama için ön-işleme: gri + kontrast + 2x büyütme + tuz-biber temizliği."""
    from PIL import Image, ImageOps, ImageFilter
    g = pil_img.convert("L")
    g = ImageOps.autocontrast(g, cutoff=1)
    g = g.resize((g.width * 2, g.height * 2), Image.LANCZOS)
    g = g.filter(ImageFilter.MedianFilter(3))
    return g.convert("RGB")


def _normalize_ocr_text(clean: str) -> str:
    # OCR basamak gürültüsü: "15 09 2026" gibi boşlukla bölünmüş tarihleri birleştir.
    return re.sub(r"\b(\d{1,2})\s+(\d{1,2})\s+(\d{2,4})\b", r"\1.\2.\3", clean)


def ocr_pdf_pages(pdf_path: str, max_pages: int = 6, dpi: int = 300) -> str:
    """
    Kademe 1 (yerel OCR): taranmış/görüntü PDF sayfalarını rasterleyip
    makinede çalışan OCR motoruyla metne çevirir. İnternet, API anahtarı ve
    harici servis gerekmez; belge verisi (TC, sağlık raporu) makineden çıkmaz.
    1. tur ham görüntü, tarih bulunamazsa 2. tur ön-işlemeli görüntü denenir.
    """
    import fitz  # pymupdf
    try:
        engine = get_ocr_engine()
    except Exception as e_eng:
        logger.debug("OCR motoru yüklenemedi: %s", e_eng)
        return ""
    try:
        import io
        import numpy as np
        from PIL import Image
        pages = []
        with fitz.open(pdf_path) as doc:
            # Not: doc.pages() üreteçtir, dilimlenemez; sayfa sayısıyla dönülür.
            for page_no in range(min(max_pages, doc.page_count)):
                pix = doc.load_page(page_no).get_pixmap(dpi=dpi)
                # PNG üzerinden geçirilir (adım/stride uyumsuzluklarına bağışık).
                pages.append(Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB"))
    except Exception as e_pages:
        logger.debug("OCR sayfa işleme hatası: %s", e_pages)
        return ""
    if not pages:
        return ""
    raw = "\n".join(_ocr_image_text(engine, np.array(p)) for p in pages).strip()
    if re.search(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", raw):
        return _normalize_ocr_text(raw)
    # 2. tur: kötü tarama/mühür/gölge için ön-işlemeli görüntüler.
    enh = "\n".join(
        _ocr_image_text(engine, np.array(_preprocess_for_ocr(p))) for p in pages
    ).strip()
    best = enh if len(enh) > len(raw) else raw
    return _normalize_ocr_text(best)


def preprocess_image_for_ocr(image_path: str):
    """
    OpenCV kullanarak yamuk çekilmiş belge fotoğraflarını (masayı kırparak) düzeltir.
    Eğer düzgün bir dörtgen (belge) bulamazsa orijinal resmi numpy dizisi olarak döndürür.
    """
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None

    img = cv2.imread(image_path)
    if img is None:
        return None
        
    orig = img.copy()
    ratio = img.shape[0] / 500.0
    resized = cv2.resize(img, (int(img.shape[1] / ratio), 500))
    
    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    edged = cv2.Canny(gray, 75, 200)
    
    cnts, _ = cv2.findContours(edged.copy(), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    cnts = sorted(cnts, key=cv2.contourArea, reverse=True)[:5]
    
    screenCnt = None
    for c in cnts:
        peri = cv2.arcLength(c, True)
        approx = cv2.approxPolyDP(c, 0.02 * peri, True)
        if len(approx) == 4:
            screenCnt = approx
            break
            
    if screenCnt is None:
        return cv2.cvtColor(orig, cv2.COLOR_BGR2RGB)
        
    pts = screenCnt.reshape(4, 2) * ratio
    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]
    rect[3] = pts[np.argmax(diff)]
    
    (tl, tr, br, bl) = rect
    widthA = np.sqrt(((br[0] - bl[0]) ** 2) + ((br[1] - bl[1]) ** 2))
    widthB = np.sqrt(((tr[0] - tl[0]) ** 2) + ((tr[1] - tl[1]) ** 2))
    maxWidth = max(int(widthA), int(widthB))
    
    heightA = np.sqrt(((tr[0] - br[0]) ** 2) + ((tr[1] - br[1]) ** 2))
    heightB = np.sqrt(((tl[0] - bl[0]) ** 2) + ((tl[1] - bl[1]) ** 2))
    maxHeight = max(int(heightA), int(heightB))
    
    dst = np.array([
        [0, 0],
        [maxWidth - 1, 0],
        [maxWidth - 1, maxHeight - 1],
        [0, maxHeight - 1]], dtype="float32")
        
    M = cv2.getPerspectiveTransform(rect, dst)
    warped = cv2.warpPerspective(orig, M, (maxWidth, maxHeight))
    
    return cv2.cvtColor(warped, cv2.COLOR_BGR2RGB)


def extract_text_from_file(file_path: str) -> str:
    """PDF veya görüntü dosyasından metin çıkarır (pdfplumber > pypdf > yerel OCR)."""
    if not os.path.exists(file_path):
        return ""

    ext = os.path.splitext(file_path)[1].lower()
    text = ""
    
    if ext in ['.png', '.jpg', '.jpeg']:
        try:
            arr = preprocess_image_for_ocr(file_path)
            if arr is None:
                import numpy as np
                from PIL import Image
                img = Image.open(file_path).convert('RGB')
                arr = np.array(img)
                
            engine = get_ocr_engine()
            text = _ocr_image_text(engine, arr)
            logger.info("Resim dosyası yerel OCR ile (gerekirse kırpılarak) okundu.")
        except Exception as e_img:
            logger.debug("Resim okuma hatası: %s", e_img)
        return text.strip()

    # 1. Dijital Metin Denemesi (pdfplumber)
    try:
        import pdfplumber
        with pdfplumber.open(file_path) as pdf:
            for page in pdf.pages[:6]:
                p_text = page.extract_text()
                if p_text:
                    text += p_text + "\n"
    except Exception as e_plumb:
        logger.debug("pdfplumber metin okuma hatası: %s", e_plumb)

    # 2. Dijital Fallback (pypdf)
    if not text.strip():
        try:
            import pypdf
            reader = pypdf.PdfReader(file_path)
            for page in reader.pages[:6]:
                p_text = page.extract_text()
                if p_text:
                    text += p_text + "\n"
        except Exception as e_pypdf:
            logger.debug("pypdf fallback metin okuma hatası: %s", e_pypdf)

    # 3. Yerel OCR - Taranmış PDF (tek görüntü okuma aşaması: ücretsiz,
    # gizli, anahtarsız). Yalnızca tarih kalıbı bulursa kabul edilir.
    if not text.strip() or len(text.strip()) < 50:
        try:
            _local_ocr_text = ocr_pdf_pages(file_path)
            if _local_ocr_text and re.search(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", _local_ocr_text):
                text = _local_ocr_text
                logger.info("Yerel OCR devreye girdi ve taranmış belgeyi makinede okudu.")
        except Exception as e_local_ocr:
            logger.debug("Yerel OCR hatası: %s", e_local_ocr)

    return text.strip()


def detect_document_type_and_issuer(text: str, filename: str = "") -> Tuple[str, str]:
    """Metin ve dosya adına göre belgenin kategorisini ve (varsa) veren kurumu belirler."""
    t = (text + " " + filename).lower()
    t_norm = t.replace('ı', 'i').replace('ğ', 'g').replace('ü', 'u').replace('ş', 's').replace('ö', 'o').replace('ç', 'c').replace('î', 'i')
    
    issuer = "-"
    # Kurum tespiti: kelime sinirli eslesme sart — yoksa "taahhutname" gibi
    # kelimelerin icindeki "tuv" parcasi kurumu TÜV saniyor.
    def _kelime(icerik: str, *adaylar: str) -> bool:
        return any(re.search(r"\b" + re.escape(a) + r"\b", icerik) for a in adaylar)

    if _kelime(t, "teiaş") or _kelime(t_norm, "teias"):
        issuer = "TEİAŞ"
    elif "milli egitim" in t_norm or _kelime(t_norm, "meb"):
        issuer = "Milli Eğitim Bakanlığı"
    elif re.search(r"\bt[üu][vw]\b", t_norm):
        issuer = "TÜV"
    elif _kelime(t_norm, "sgk") or "sosyal guvenlik" in t_norm:
        issuer = "SGK"
    elif "adalet bakan" in t_norm or "adli sicil" in t_norm or "e-devlet" in t_norm or "turkiye.gov.tr" in t_norm:
        issuer = "Adalet Bakanlığı / E-Devlet"
        
    # Üniversite veya Lise adını (Milli Eğitim olsa bile detaylı ad için) yakalamaya çalış
    if "üniversite" in t_norm or "universite" in t_norm or "yüksekokul" in t_norm or "yuksekokul" in t_norm or "lise" in t_norm:
        lines = text.splitlines()
        found_school = None
        for line in reversed(lines): # Aşağıdan yukarı ara ki "Daha önce mezun olduğu okul" yerine son mezuniyeti bulsun
            line_lower = line.lower()
            if "tarafından kimlik ve mezun" in line_lower or "bildirilen" in line_lower:
                continue
                
            if ("üniversitesi" in line_lower or "universitesi" in line_lower or 
                "yüksekokulu" in line_lower or "yuksekokulu" in line_lower or "lisesi" in line_lower):
                
                if "diploması" in line_lower or "diplomasi" in line_lower:
                    continue
                    
                m_okul = re.search(r"veren okul\s*[:\-]?\s*(.+)", line, re.IGNORECASE)
                m_prog = re.search(r"program\s*[:\-]?\s*(.+)", line, re.IGNORECASE)
                if m_okul:
                    found_school = m_okul.group(1).strip()
                elif m_prog:
                    found_school = m_prog.group(1).strip().split('/')[0] # Fakülte/Bölüm detayını atıp sadece üniversiteyi alabiliriz, ya da hepsini alalım
                    found_school = found_school.split('-')[0] if '-' in found_school else found_school
                else:
                    found_school = line.strip()
                    
                if len(found_school) > 60:
                    found_school = found_school[:60] + "..."
                break
                
        if found_school:
            if "YÜKSEKÖĞRETİM KURULU" in text or "YÖK" in text:
                issuer = f"YÖK - {found_school}"
            else:
                issuer = f"MEB - {found_school}" if issuer == "Milli Eğitim Bakanlığı" else found_school
        elif issuer == "-":
            issuer = "Lise / Üniversite / Yüksekokul"
        
    doc_type = "Genel Saha Yetkinlik Belgesi"
    
    # Özel sertifika adı tespiti (OCR hatalarına karşı esnek)
    m_egitim = re.search(r"e[ğg]i?ti?m program[ıi]?n[ıi]?n ad[ıi]\s*[:\-]?\s*(.+)", text, re.IGNORECASE)
    m_sertifika = re.search(r"sertifika ad[ıi]\s*[:\-]?\s*(.+)", text, re.IGNORECASE)
    
    if m_egitim:
        doc_type = f"Sertifika: {m_egitim.group(1).strip()}"
    elif m_sertifika:
        doc_type = f"Sertifika: {m_sertifika.group(1).strip()}"
    elif "adli sicil" in t_norm or "adli arşiv kaydı yoktur" in t_norm or "adli arsiv kaydi yoktur" in t_norm:
        doc_type = "Adli Sicil Kaydı"
    elif any(k in t_norm for k in ["sigortali ise giris", "sosyal guvenlik", "sgk"]):
        doc_type = "SGK İşe Giriş Bildirgesi"
    elif any(k in t_norm for k in ["ek-2", "ek 2", "ise giris", "periyodik muayene", "saglik raporu", "saglik kurulu", "hekim"]):
        doc_type = "Sağlık Raporu (EK-2)"
    elif any(k in t_norm for k in ["gwo", "global wind organisation", "winda", "bst", "basic safety training"]):
        doc_type = "GWO - BST (Temel Güvenlik Eğitimi)"
    elif any(k in t_norm for k in ["ekat", "kuvvetli akim", "manevra yetki"]):
        doc_type = "EKAT Yüksek Gerilim İzin Belgesi"
    elif any(k in t_norm for k in ["yuksekte calisma", "yuksekte guvenli", "working at heights", "dusme durdurma"]):
        doc_type = "Yüksekte Çalışma Eğitimi"
    elif any(k in t_norm for k in ["myk", "mesleki yeterlilik", "vocational qualification"]):
        doc_type = "Mesleki Yeterlilik Belgesi (MYK)"
    elif any(k in t_norm for k in ["ilkyardim", "ilk yardim", "first aid"]):
        doc_type = "İlkyardımcı Sertifikası"
    elif any(k in t_norm for k in ["isg egitimi", "is sagligi", "6331"]):
        doc_type = "Temel İSG Eğitimi"
    elif any(k in t_norm for k in ["diploma", "mezuniyet belgesi", "universite", "lise", "fakulte"]):
        doc_type = "Diploma / Mezuniyet Belgesi"

    return doc_type, issuer


def extract_person_name(text: str, filename: str = "") -> Optional[str]:
    """Metin içinden veya dosya adından personel adını yakalar."""
    # 0. GWO WINDA Özel Ayrıştırma (Course Participant Name)
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        if "course participant name" in line.lower() or "participant name" in line.lower():
            for next_line in lines[idx+1:idx+4]:
                nl = next_line.strip()
                if nl and not any(nl.lower().startswith(x) for x in ["current", "winda", "valid", "course", "date"]):
                    # Temiz ad kontrolü
                    w_parts = nl.split()
                    if len(w_parts) >= 2 and all(not w.isdigit() for w in w_parts):
                        return nl.title()

    # 0.1 SGK İşe Giriş Bildirgesi Özel Ayrıştırma
    if "SİGORTALI İŞE GİRİŞ BİLDİRGESİ" in text.upper() or "SOSYAL GÜVENLİK KURUMU" in text.upper():
        m_ad = re.search(r"(?:^|\n)\s*(?:1|2|3)?\s*[\-\.]?\s*Ad[ıi]?\s*[:\-\.]?\s*([A-ZÇĞİÖŞÜa-zçğıöşü]+)", text, re.IGNORECASE)
        m_soyad = re.search(r"(?:^|\n)\s*(?:2|3|4)?\s*[\-\.]?\s*Soyad[ıi]?\s*[:\-\.]?\s*([A-ZÇĞİÖŞÜa-zçğıöşü]+)", text, re.IGNORECASE)
        if m_ad and m_soyad:
            ad = m_ad.group(1).title()
            soyad = m_soyad.group(1).title()
            if ad.lower() not in ["nufusa", "nüfusa", "baba", "ana"]:
                return f"{ad} {soyad}"

    # 1. Metin içi etiketli kalıplar (uzun etiketler önce)
    # NOT: anahtar kelimeden sonra \b sart — yoksa "Calisanlarin" gibi
    # kelimeler "Calisan" sanilip mufredat satiri isim diye alinir.
    patterns = [
        r"(?:^|\n)[ \t]*(?:Personel[ \t]+Adı[ \t]+Soyadı|Personel[ \t]+Adi[ \t]+Soyadi|Çalışanın[ \t]+Adı[ \t]+Soyadı|Calisanin[ \t]+Adi[ \t]+Soyadi|Adı[ \t]+Soyadı|Adi[ \t]+Soyadi|Ad[ \t]+Soyad)\b[ \t]*[:\-]?[ \t]*([A-Za-zÇĞİÖŞÜçğıöşü]+(?:[ \t]+[A-Za-zÇĞİÖŞÜçğıöşü]+){1,3})",
        r"(?:^|\n)[ \t]*(?:Personel|Çalışan|Calisan)\b[ \t]*[:\-]?[ \t]*([A-Za-zÇĞİÖŞÜçğıöşü]+(?:[ \t]+[A-Za-zÇĞİÖŞÜçğıöşü]+){1,3})",
        r"(?:^|\n)[ \t]*(?:Name[ \t]*\/[ \t]*Surname|Full[ \t]+Name|Participant[ \t]+Name)\b[ \t]*[:\-]?[ \t]*([A-Za-zÇĞİÖŞÜçğıöşü]+(?:[ \t]+[A-Za-zÇĞİÖŞÜçğıöşü]+){1,3})"
    ]
    stopwords = ["tarih", "kurum", "rapor", "belge", "eğitim", "grup", "adi", "soyadi", "calisan", "personel", "ise", "giris", "tc", "kimlik", "no", "gorevi", "current", "winda", "ve", "yasal", "hak", "sorumluluk", "sorumluluklari"]
    metin_adayi = None
    for p in patterns:
        m = re.search(p, text, re.IGNORECASE)
        if m:
            cand = m.group(1).strip()
            cand_words = [w for w in cand.split() if w.lower() not in stopwords and not w.isdigit()]
            if len(cand_words) >= 2:
                metin_adayi = " ".join(cand_words).title()
                break

    # 2. Dosya adından çıkarma fallback'i (Örn: serkan_aydin_yuksekte_calisma.pdf)
    fn_clean = os.path.splitext(os.path.basename(filename))[0]
    fn_clean = re.sub(r"[\-_\.]+", " ", fn_clean)
    words = [w for w in fn_clean.split() if w.lower() not in ["ek", "2", "saglik", "raporu", "gwo", "ekat", "belge", "sertifika", "isg", "yuksekte", "calisma", "pdf", "test"]]
    # Asla saf rakam / zaman damgasını isim olarak alma (örn: 20260918 001852)
    words = [w for w in words if not w.isdigit() and len(w) > 1]
    dosya_adayi = " ".join(words[:2]).title() if len(words) >= 2 else None

    if metin_adayi and dosya_adayi:
        return _ad_uzlastir(metin_adayi, dosya_adayi)
    return metin_adayi or dosya_adayi


def _ad_uzlastir(metin_ad: str, dosya_ad: str) -> str:
    """OCR bozukluklarini dosya adiyla duzeltir (tutucu kural).

    Tum jetonlar eslesiyorsa metin aynen doner. Tek jeton farkliysa ve
    benzerlik yuksekse (>=0.60) dosya adindaki yazim tercih edilir
    (örn. 'Ahmet Aeslaa' -> 'Ahmet Arslan'). Aksi halde metin korunur.
    """
    import difflib
    mt = metin_ad.split()
    da = dosya_ad.split()
    if mt == da or len(mt) != len(da):
        if mt == da:
            return metin_ad
        return metin_ad
    fark = [i for i, (a, b) in enumerate(zip(mt, da)) if a.lower() != b.lower()]
    if len(fark) == 1:
        i = fark[0]
        if difflib.SequenceMatcher(None, mt[i].lower(), da[i].lower()).ratio() >= 0.60:
            mt[i] = da[i]
            return " ".join(mt)
    return metin_ad


def dosya_adindan_kisi(filename: str) -> Optional[str]:
    """Dosya adindaki kisi adayi (extract_person_name ile ayni temizlik)."""
    fn_clean = os.path.splitext(os.path.basename(filename or ""))[0]
    fn_clean = re.sub(r"[\-_\.]+", " ", fn_clean)
    words = [w for w in fn_clean.split() if w.lower() not in ["ek", "2", "saglik", "raporu", "gwo", "ekat", "belge", "sertifika", "isg", "yuksekte", "calisma", "pdf", "test", "adli", "sicil", "kaydi", "sgk", "ise", "giris", "bildirgesi", "diploma", "mezuniyet", "evraklari", "evraklar"]]
    words = [w for w in words if not w.isdigit() and len(w) > 1]
    if len(words) >= 2:
        return " ".join(words[:2]).title()
    return None


def kisi_dosya_uyarisi(filename: str, personel_adi: str) -> str:
    """Dosya adindaki kisi ile belgede okunan kisi farkliysa uyari metni doner.

    Örn. 'AHMET ARSLAN-ISG...' dosyasinda 'Ali Cali' okunmussa dosya
    yanlis kisiye ait ya da karisik demektir — sessizce gecilmez.
    """
    if not personel_adi:
        return ""
    dosya_kisi = dosya_adindan_kisi(filename)
    if not dosya_kisi:
        return ""
    if dosya_kisi.lower() == personel_adi.lower():
        return ""
    return (f"⚠️ Dosya adı farklı kişi belirtiyor ({dosya_kisi}) — "
            f"belgede okunan: {personel_adi}.")


def batch_tc_tamamla(sonuclar: list) -> int:
    """Ayni batch icinde ismi birebir eslesen kayitlardan TC'yi doldurur.

    Yalnizca checksum-gecerli TC'ler kaynak olur; eksik TC'li satirlara
    yazar. Doldurulan satir sayisini doner. Yanlis eslesme riski icin
    tam ad esitligi sarttir.
    """
    kaynak = {}
    for r in sonuclar or []:
        tc = (r or {}).get("tc_kimlik")
        ad = ((r or {}).get("personel_adi") or "").strip().lower()
        if tc and tc != "-" and ad and _tc_gecerli_mi(tc) and ad not in kaynak:
            kaynak[ad] = tc
    doldurulan = 0
    for r in sonuclar or []:
        if not r:
            continue
        tc = r.get("tc_kimlik")
        ad = (r.get("personel_adi") or "").strip().lower()
        if (not tc or tc == "-") and ad in kaynak:
            r["tc_kimlik"] = kaynak[ad]
            doldurulan += 1
    return doldurulan


def _tc_gecerli_mi(tc: str) -> bool:
    """T.C. Kimlik No checksum dogrulamasi (11 hane, mod10/mod11)."""
    if not tc or not re.fullmatch(r"[1-9][0-9]{10}", tc):
        return False
    d = [int(c) for c in tc]
    if sum(d[:10]) % 10 != d[10]:
        return False
    if ((sum(d[0:9:2]) * 7) - sum(d[1:8:2])) % 10 != d[9]:
        return False
    return True


def _tc_vergi_baglaminda_mi(text: str, baslangic: int) -> bool:
    """Sayinin onu vergi dairesi baglami mi? (örn. 'Meram V.D. 3292305586')."""
    once = text[max(0, baslangic - 25):baslangic]
    return re.search(r"v[\.\s]*d\b|vergi", once, re.IGNORECASE) is not None


def extract_tc_or_winda_id(text: str) -> Optional[str]:
    """11 haneli TC Kimlik veya GWO WINDA ID yakalar.

    Vergi dairesi numaralari elenir, checksum gecerliligi aranir;
    gecerli aday yoksa None doner (uydurma TC yazilmaz).
    """
    # WINDA ID kontrolü (Örn: MK974479TR)
    m_winda = re.search(r"\b([A-Z]{2}[0-9]{6}[A-Z]{2})\b", text)
    if m_winda:
        return f"WINDA: {m_winda.group(1)}"

    adaylar = []
    for m in re.finditer(r"\b([1-9](?:\s*[0-9]){10})\b", text):
        adaylar.append((re.sub(r"\s+", "", m.group(1)), m.start(1)))
    for m in re.finditer(r"\b([1-9][0-9]{10})\b", text):
        adaylar.append((m.group(1), m.start(1)))
    for aday, baslangic in adaylar:
        if _tc_vergi_baglaminda_mi(text, baslangic):
            continue
        if _tc_gecerli_mi(aday):
            return aday
    return None


def parse_date_str(d_str: str) -> Optional[datetime.date]:
    """Çeşitli formatlardaki tarih dizgilerini datetime.date nesnesine çevirir."""
    formats = ["%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y.%m.%d"]
    clean_d = re.sub(r"[^0-9\.\/\-]", "", d_str).strip()
    for fmt in formats:
        try:
            return datetime.datetime.strptime(clean_d, fmt).date()
        except ValueError:
            pass
    return None


def extract_dates(text: str) -> Tuple[Optional[datetime.date], Optional[datetime.date]]:
    """Metin içinden Belge Düzenleme Tarihi ve Son Geçerlilik Tarihini yakalar."""
    # 1. Gün-Ay-Yıl (TR formatı)
    tr_dates = re.findall(r"\b(0?[1-9]|[12][0-9]|3[01])[\.\/\-](0?[1-9]|1[012])[\.\/\-](202[0-9]|201[0-9]|203[0-9])\b", text)
    found_dates = []
    for d in tr_dates:
        pd_date = parse_date_str(f"{d[0]}.{d[1]}.{d[2]}")
        if pd_date:
            found_dates.append(pd_date)

    # 2. Yıl-Ay-Gün (ISO formatı - GWO WINDA ve uluslararası sertifikalar)
    iso_dates = re.findall(r"\b(20[0-9]{2}|2122)[\-\/\.](0?[1-9]|1[012])[\-\/\.](0?[1-9]|[12][0-9]|3[01])\b", text)
    for d in iso_dates:
        pd_date = parse_date_str(f"{d[0]}-{d[1]}-{d[2]}")
        if pd_date and pd_date.year < 2050:  # 2122 gibi kalıcı kayıtları tarih sıralamasını bozmasın diye hariç tut
            found_dates.append(pd_date)

    issue_date = None
    expiry_date = None

    # İleriye dönük etiketli aramalar
    expiry_patterns = [
        r"(?:Son\s+Geçerlilik|Geçerlilik\s+Bitiş|Bitiş\s+Tarihi|Geçerlilik\s+Süresi|Valid\s+Until|Expiry\s+Date)\s*[:\-]?\s*([0-9]{1,4}[\.\/\-][0-9]{1,2}[\.\/\-][0-9]{2,4})",
        r"(?:tarihine\s+kadar\s+geçerlidir|tarihine\s+kadar)\s*[:\-]?\s*([0-9]{1,4}[\.\/\-][0-9]{1,2}[\.\/\-][0-9]{2,4})"
    ]
    for ep in expiry_patterns:
        m = re.search(ep, text, re.IGNORECASE)
        if m:
            parsed = parse_date_str(m.group(1))
            if parsed:
                expiry_date = parsed
                break

    issue_patterns = [
        r"(?:Düzenleme\s+Tarihi|Veriliş\s+Tarihi|Tanzim\s+Tarihi|Eğitim\s+Tarihi|Muayene\s+Tarihi|Issue\s+Date|Date)\s*[:\-]?\s*([0-9]{1,4}[\.\/\-][0-9]{1,2}[\.\/\-][0-9]{2,4})"
    ]
    for ip in issue_patterns:
        m = re.search(ip, text, re.IGNORECASE)
        if m:
            parsed = parse_date_str(m.group(1))
            if parsed:
                issue_date = parsed
                break

    # Fallback: Bulunan tarihlerden mantıksal sıralama
    if found_dates:
        found_dates = sorted(list(set(found_dates)))
        if not issue_date and not expiry_date:
            if len(found_dates) == 1:
                issue_date = found_dates[0]
            elif len(found_dates) >= 2:
                issue_date = found_dates[0]
                expiry_date = found_dates[-1]
        elif issue_date and not expiry_date:
            candidates = [d for d in found_dates if d > issue_date]
            if candidates:
                expiry_date = candidates[-1]

    return issue_date, expiry_date


def audit_gwo_winda_transcript(raw_text: str, today: datetime.date, pdf_path: str = "") -> Optional[Dict[str, Any]]:
    """
    GWO WINDA çoklu modül sicil dökümünü (Transcript) detaylı analiz eder.
    Her modülün geçerlilik tarihini tek tek denetler.
    """
    if "winda" not in raw_text.lower() and "global wind organisation" not in raw_text.lower():
        return None

    module_names = {
        "WAHR": "Working at Heights (Yüksekte Çalışma)",
        "FAWR": "Fire Awareness (Yangın Bilinci)",
        "FAR": "First Aid (İlk Yardım)",
        "MHR": "Manual Handling (Elle Taşıma)",
        "ART-NR": "Advanced Rescue - Nacelle (İleri Kurtarma)",
        "ART-HR": "Advanced Rescue - Hub (İleri Kurtarma)",
        "SLS": "Slinger Signaler (Sapanlama)",
        "SART-N": "Singleton ART Nacelle",
        "SART-H": "Singleton ART Hub",
        "BTTM": "BTT Mechanical (Temel Teknik Mekanik)",
        "BTTE": "BTT Electrical (Temel Teknik Elektrik)",
        "BTTH": "BTT Hydraulics (Temel Teknik Hidrolik)"
    }

    modules = []
    expired_modules = []
    valid_modules = []
    earliest_valid_expiry = None

    # 1. PDF Tablosu üzerinden doğrudan ve kesin çıkarma (pdfplumber)
    if pdf_path and os.path.exists(pdf_path):
        try:
            import pdfplumber
            with pdfplumber.open(pdf_path) as pdf:
                for p in pdf.pages:
                    for t in p.extract_tables():
                        for row in t[1:]:
                            if len(row) >= 7:
                                code = (row[1] or "").replace("\n", "").strip()
                                provider = (row[2] or "").replace("\n", " ").strip()
                                v_until_raw = (row[6] or "").replace("\n", "").replace(" ", "").strip()
                                try:
                                    v_dt = datetime.datetime.strptime(v_until_raw, "%Y-%m-%d").date()
                                    kalan = (v_dt - today).days
                                    is_permanent = v_dt.year > 2050
                                    is_expired = v_dt < today and not is_permanent

                                    if is_permanent:
                                        kalan_text = "Kalıcı / 100 Yıl"
                                    elif kalan >= 0:
                                        kalan_text = f"{kalan} gün kaldı"
                                    else:
                                        kalan_text = f"{abs(kalan)} gün geçti"

                                    mod_info = {
                                        "code": code,
                                        "title": module_names.get(code, (row[0] or "").replace("\n", " ").strip()),
                                        "provider": provider,
                                        "valid_until": v_dt,
                                        "valid_until_str": v_dt.strftime("%d.%m.%Y"),
                                        "expired": is_expired,
                                        "is_permanent": is_permanent,
                                        "kalan_days": kalan,
                                        "kalan_text": kalan_text
                                    }
                                    modules.append(mod_info)
                                    if is_expired:
                                        expired_modules.append(mod_info)
                                    else:
                                        valid_modules.append(mod_info)
                                        if not is_permanent:
                                            if earliest_valid_expiry is None or v_dt < earliest_valid_expiry:
                                                earliest_valid_expiry = v_dt
                                except Exception as e_mod_win:
                                    logger.debug("WINDA modül satırı atlandı: %s", e_mod_win)
        except Exception as e_tb:
            logger.debug("PDF tablo okuma: %s", e_tb)

    # 2. Metin Satırları Üzerinden Fallback
    if not modules:
        lines = raw_text.splitlines()
        for line in lines:
            m_code = re.search(r"\b(ART-NR|ART-HR|WAHR|FAWR|MHR|FAR|SLS|SART-N|SART-H|BTTM|BTTE|BTTH)\b", line)
            if m_code:
                code = m_code.group(1)
                dates = re.findall(r"\b(20[0-9]{2}-[0-9]{2}-[0-9]{2}|2122-[0-9]{2}-[0-9]{2})\b", line)
                if dates:
                    v_str = dates[-1]
                    v_date = parse_date_str(v_str)
                    if v_date:
                        is_permanent = v_date.year > 2050
                        is_expired = v_date < today and not is_permanent
                        kalan = (v_date - today).days
                        kalan_text = "Kalıcı / 100 Yıl" if is_permanent else (f"{kalan} gün kaldı" if kalan >= 0 else f"{abs(kalan)} gün geçti")
                        mod_info = {
                            "code": code,
                            "title": module_names.get(code, code),
                            "provider": "Yetkili Eğitim Merkezi",
                            "valid_until": v_date,
                            "valid_until_str": v_date.strftime("%d.%m.%Y"),
                            "expired": is_expired,
                            "is_permanent": is_permanent,
                            "kalan_days": kalan,
                            "kalan_text": kalan_text
                        }
                        modules.append(mod_info)
                        if is_expired:
                            expired_modules.append(mod_info)
                        else:
                            valid_modules.append(mod_info)
                            if not is_permanent:
                                if earliest_valid_expiry is None or v_date < earliest_valid_expiry:
                                    earliest_valid_expiry = v_date

    if not modules:
        return None

    # Değerlendirme notu
    if expired_modules:
        exp_desc = ", ".join([f"{m['title']} ({m['valid_until_str']})" for m in expired_modules])
        note = f"⚠️ Bazı GWO modüllerinin süresi dolmuş: {exp_desc}."
        status = "SÜRESİ DOLMUŞ"
        rep_date = expired_modules[0]["valid_until"]
    else:
        status = "GEÇERLİ"
        note = f"Tüm GWO eğitim modülleri geçerli ({len(modules)} modül onaylı)."
        rep_date = earliest_valid_expiry or (today + datetime.timedelta(days=365))

    return {
        "doc_type": "GWO - WINDA Eğitim Sicil Dökümü",
        "status": status,
        "expiry_date": rep_date,
        "note": note,
        "modules": modules,
        "modules_count": len(modules),
        "expired_count": len(expired_modules),
        "valid_count": len(valid_modules)
    }


def audit_document_file(pdf_path: str, firma_hint: str = "", gonderen_email: str = "") -> Dict[str, Any]:
    """
    Tek bir PDF veya resim dosyasını uçtan uca inceler ve değerlendirme raporunu döner.
    """
    filename = os.path.basename(pdf_path)
    today = datetime.date.today()

    raw_text = extract_text_from_file(pdf_path)
    doc_type, veren_kurum = detect_document_type_and_issuer(raw_text, filename)
    person_name = extract_person_name(raw_text, filename)
    tc_kimlik = extract_tc_or_winda_id(raw_text)
    issue_date, expiry_date = extract_dates(raw_text)

    # 1. GWO WINDA Özel Denetimi
    gwo_audit = audit_gwo_winda_transcript(raw_text, today, pdf_path=pdf_path)
    modules_list = []
    if gwo_audit:
        doc_type = gwo_audit["doc_type"]
        status = gwo_audit["status"]
        expiry_date = gwo_audit["expiry_date"]
        rejection_reason = gwo_audit["note"] if status != "GEÇERLİ" else ""
        modules_list = gwo_audit.get("modules", [])
    else:
        # Standart Belge Değerlendirmesi
        # Kalıcı belgeler (Diploma vb.) için süresiz geçerlilik ayarı
        is_permanent = doc_type in ["Diploma / Mezuniyet Belgesi", "SGK İşe Giriş Bildirgesi"] or doc_type.startswith("Sertifika:")

        if is_permanent:
            expiry_date = None
            status = "GEÇERLİ"
            rejection_reason = "Belge ömür boyu geçerlidir."
        else:
            if issue_date and not expiry_date:
                add_months = DEFAULT_VALIDITY_MONTHS.get(doc_type, 12)
                expiry_date = issue_date + datetime.timedelta(days=int(add_months * 30.5))
    
            status = "GEÇERLİ"
            rejection_reason = ""
    
            if not person_name:
                person_name = "Tespit Edilemedi"
                status = "EKSİK BİLGİ"
                rejection_reason = "Belge üzerinde çalışan personel adı tespit edilemedi."
            elif not expiry_date:
                status = "EKSİK BİLGİ"
                rejection_reason = "Belgenin düzenleme veya son geçerlilik tarihi okunamadı."
            elif expiry_date < today:
                status = "SÜRESİ DOLMUŞ"
                days_expired = (today - expiry_date).days
                rejection_reason = f"Belge son geçerlilik tarihi ({expiry_date.strftime('%d.%m.%Y')}) üzerinden {days_expired} gün geçmiştir."
            else:
                status = "GEÇERLİ"
                rejection_reason = ""

    kalan_gun = (expiry_date - today).days if expiry_date else 0

    return {
        "success": True,
        "dosya_adi": filename,
        "personel_adi": person_name,
        "tc_kimlik": tc_kimlik or "-",
        "firma_adi": firma_hint or "Taşeron Firma",
        "gonderen_email": gonderen_email or "-",
        "belge_turu": doc_type,
        "veren_kurum": veren_kurum,
        "belge_tarihi": issue_date.strftime("%Y-%m-%d") if issue_date else "-",
        "son_gecerlilik_tarihi": expiry_date.strftime("%Y-%m-%d") if expiry_date else "-",
        "kalan_gun": kalan_gun,
        "durum": status,
        "red_nedeni": rejection_reason,
        "modules": modules_list,
        "raw_text_length": len(raw_text)
    }

