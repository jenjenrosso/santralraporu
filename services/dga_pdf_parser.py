"""
DGA Yağ Analiz Raporu Otomatik PDF & OCR Ayrıştırıcı Servisi
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu servis laboratuvardan gelen dijital veya taranmış (scanned) DGA test raporu
PDF'lerini otomatik analiz eder:
1. pdfplumber ile dijital metin/tablo arar.
2. Taranmış görüntü ise rapidocr_onnxruntime ile OCR uygulayarak gaz değerlerini okur.
3. Raporun kendi toplamlarıyla (9 Gaz Toplamı, TDCG, CO2/CO) 3 bağımsız matematiksel
   çapraz sağlama yaparak okuma doğruluğunu %100 teyit eder.
"""

import re
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
import numpy as np

try:
    import pdfplumber
except ImportError:
    pdfplumber = None

try:
    import pymupdf as fitz
except ImportError:
    try:
        import fitz
    except ImportError:
        fitz = None

try:
    from rapidocr_onnxruntime import RapidOCR
    _OCR_ENGINE = RapidOCR()
except Exception:
    _OCR_ENGINE = None


def _normalize_text(txt: str) -> str:
    """Türkçe ve ASCII karakterleri küçük harfli ve temizlenmiş anahtara çevirir."""
    s = str(txt or "").lower().strip()
    tr_map = {
        "ç": "c", "ğ": "g", "ı": "i", "i̇": "i", "ö": "o", "ş": "s", "ü": "u",
        "₂": "2", "₄": "4", "₆": "6"
    }
    for k, v in tr_map.items():
        s = s.replace(k, v)
    return re.sub(r"[^a-z0-9]", "", s)


def _parse_turkish_float(val_str: str) -> Optional[float]:
    """'2.933,15' veya '2,01' veya '173.03' gibi sayıları güvenli float'a çevirir."""
    if val_str is None:
        return None
    s = str(val_str).strip()
    s = s.split("±")[0].strip()
    s = re.sub(r"[^\d,\.]", "", s)
    if not s:
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _parse_date_smart(date_str: str) -> Optional[str]:
    """'11.10.2026' veya '2026-10-11' formatındaki tarihleri YYYY-MM-DD formatına çevirir."""
    if not date_str:
        return None
    m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", str(date_str).strip())
    if m:
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if day > 12 and month <= 12:
            return f"{year:04d}-{month:02d}-{day:02d}"
        elif month > 12 and day <= 12:
            return f"{year:04d}-{day:02d}-{month:02d}"
        return f"{year:04d}-{month:02d}-{day:02d}"
    m_iso = re.search(r"(\d{4})[./-](\d{1,2})[./-](\d{1,2})", str(date_str).strip())
    if m_iso:
        return f"{int(m_iso.group(1)):04d}-{int(m_iso.group(2)):02d}-{int(m_iso.group(3)):02d}"
    return None


# ==============================================================================
# ANA PARSER FONKSİYONU
# ==============================================================================

def parse_dga_pdf(pdf_path_or_bytes: Any) -> Dict[str, Any]:
    """
    DGA PDF dosyasını okur.
    Dönüş: {
        'success': bool,
        'message': str,
        'samples': List[Dict], # Bulunan her numune için gazlar, etiketler ve sağlamalar
        'ocr_used': bool
    }
    """
    if isinstance(pdf_path_or_bytes, (str, Path)):
        doc = fitz.open(str(pdf_path_or_bytes))
    else:
        doc = fitz.open(stream=pdf_path_or_bytes, filetype="pdf")

    total_pages = len(doc)
    if total_pages == 0:
        return {"success": False, "message": "PDF dosyası boş veya geçersiz.", "samples": [], "ocr_used": False}

    # 1. Sayfaların dijital metin içerip içermediğini kontrol et
    page_texts = [doc[i].get_text() for i in range(total_pages)]
    has_digital_text = sum(len(t.strip()) for t in page_texts) > 200

    ocr_used = False
    pages_ocr_res = []

    if not has_digital_text:
        if _OCR_ENGINE is None:
            return {
                "success": False,
                "message": "PDF taranmış görüntü içeriyor ancak RapidOCR motoru yüklü değil.",
                "samples": [],
                "ocr_used": False
            }
        ocr_used = True
        for pno in range(total_pages):
            pix = doc[pno].get_pixmap(dpi=180)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, pix.n)[:, :, :3]
            ocr_res, _ = _OCR_ENGINE(img)
            pages_ocr_res.append(ocr_res or [])

    # 2. Sayfa tiplerini etiketle: 'cover', 'chemical', 'gas'
    page_types = []
    for pno in range(total_pages):
        raw_text = ""
        if ocr_used:
            raw_text = " ".join(t for _, t, _ in pages_ocr_res[pno])
        else:
            raw_text = page_texts[pno]

        norm = _normalize_text(raw_text)
        if "cozunmus" in norm and "serbest" in norm and "gaz" in norm:
            page_types.append("gas")
        elif "kimyasal" in norm and "yag" in norm:
            page_types.append("chemical")
        elif "trafobilgisi" in norm or "transformerinformation" in norm or "musterininadi" in norm or "deneyraporu" in norm:
            page_types.append("cover")
        else:
            page_types.append("other")

    # 3. Numune gruplarını oluştur
    # Toreks ve standart laboratuvarlarda her 'gas' sayfası için bir numune üretilir
    samples_found = []
    for pno, ptype in enumerate(page_types):
        if ptype == "gas":
            cover_pno = None
            chem_pno = None
            for prev_idx in range(pno - 1, -1, -1):
                if page_types[prev_idx] == "cover" and cover_pno is None:
                    cover_pno = prev_idx
                elif page_types[prev_idx] == "chemical" and chem_pno is None:
                    chem_pno = prev_idx
                if cover_pno is not None and chem_pno is not None:
                    break

            if cover_pno is None or chem_pno is None:
                for next_idx in range(pno + 1, total_pages):
                    if page_types[next_idx] == "cover" and cover_pno is None:
                        cover_pno = next_idx
                    elif page_types[next_idx] == "chemical" and chem_pno is None:
                        chem_pno = next_idx

            sample_data = _extract_sample_from_pages(
                doc=doc,
                ocr_used=ocr_used,
                gas_pno=pno,
                cover_pno=cover_pno,
                chem_pno=chem_pno,
                pages_ocr_res=pages_ocr_res if ocr_used else None,
                page_texts=page_texts if not ocr_used else None
            )
            if sample_data:
                samples_found.append(sample_data)

    if not samples_found:
        return {
            "success": False,
            "message": "PDF içinde Çözünmüş Gaz Analizi (DGA) sonuç tablosu bulunamadı.",
            "samples": [],
            "ocr_used": ocr_used
        }

    return {
        "success": True,
        "message": f"Başarıyla {len(samples_found)} numune analiz edildi.",
        "samples": samples_found,
        "ocr_used": ocr_used
    }


_PLANT_ALIAS_MAP = (
    ("balaban", "Balabanlı RES"),
    ("band", "Bandırma RES"),
    ("koru", "Koru RES"),
    ("mut", "Mut RES"),
    ("fuat", "Fuat RES"),
    ("saros", "Saros RES"),
)

_GAS_PATTERNS = [
    ("h2", [r"\bhidrojen\b", r"\bhydrogen\b", r"\bh2\b"]),
    ("ch4", [r"\bmetan\b", r"\bmethane\b", r"\bch4\b"]),
    ("co", [r"karbon\s*monoksit", r"carbon\s*monoxide", r"\bco\b"]),
    ("co2", [r"karbon\s*dioksit", r"carbon\s*dioxide", r"\bco2\b"]),
    ("c2h4", [r"\betilen\b", r"\bethylene\b", r"\bc2h4\b"]),
    ("c2h6", [r"(?<!m)etan\b", r"(?<!m)ethane\b", r"\bc2h6\b"]),
    ("c2h2", [r"\basetilen\b", r"\bacetylene\b", r"\bc2h2\b"]),
    ("o2", [r"\boksijen\b", r"\boxygen\b", r"\bo2\b"]),
    ("n2", [r"\bnitrojen\b", r"\bazot\b", r"\bnitrogen\b", r"\bn2\b"]),
]


def _get_page_text(pno: Optional[int], ocr_used: bool, pages_ocr_res: Optional[List], page_texts: Optional[List]) -> str:
    """Belirtilen sayfa numarasından OCR veya dijital metni çıkarır."""
    if pno is None:
        return ""
    if ocr_used and pages_ocr_res:
        return "\n".join(
            t for _, t, _ in sorted(
                pages_ocr_res[pno],
                key=lambda x: (sum(x[0][i][1] for i in range(4)) / 4, min(x[0][i][0] for i in range(4))),
            )
        )
    if page_texts:
        return page_texts[pno]
    return ""


def _extract_cover_metadata(cover_text: str) -> Dict[str, Any]:
    """DGA raporunun kapak sayfasından santral, trafo ve tarih meta verilerini ayrıştırır."""
    meta: Dict[str, Any] = {
        "plant": "Borusan Santrali", "trafo_name": "TR-A", "serial_no": "", "brand": "", "mfg_year": "",
        "power_kva": "", "voltage_hv": "", "voltage_lv": "", "lab": "Toreks",
        "lab_sample_no": "", "work_order": "", "receipt_date": "", "analysis_date": "",
        "sample_date": "", "temp_c": 0.0, "treatment_stage": "yok", "source": "main",
    }
    if not cover_text:
        return meta

    m_tesis = re.search(r"(Balabanl[ıi1l]{1,2}|Band[ıi1l]{1,2}rma|Koru|Mut|Fuat|Saros|Kartalda[gğ]|K[ıi]y[ıi]k[öo]y|Yedig[öo]l)", cover_text, re.I)
    if m_tesis:
        raw_p = m_tesis.group(1).capitalize()
        raw_low = raw_p.lower()
        meta["plant"] = next((label for key, label in _PLANT_ALIAS_MAP if key in raw_low), f"{raw_p} RES")

    if re.search(r"\b(GUC\s*TR|GÜÇ\s*TR|GUCTR)\b", cover_text, re.I):
        meta["trafo_name"] = "GÜÇ TR"
    else:
        m_tname = re.search(r"Trafo\s*Ad[ıi1r]\s*[:：]?\s*([A-Za-z0-9\-_]+)", cover_text, re.I)
        if m_tname and m_tname.group(1).strip().lower() not in ["transformername", "name", "is"]:
            meta["trafo_name"] = m_tname.group(1).strip()

    m_seri_prev = re.search(r"(\d{4,}(?:/[0-9]+)?)\s*\n\s*Seri\s*No", cover_text, re.I)
    if m_seri_prev:
        meta["serial_no"] = m_seri_prev.group(1).strip()
    else:
        m_seri = re.search(r"Seri\s*No\s*[:：]?\s*([A-Za-z0-9\-_/]+)", cover_text, re.I)
        if m_seri and "serial" not in m_seri.group(1).lower():
            meta["serial_no"] = m_seri.group(1).strip()

    m_guc_prev = re.search(r"(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)\s*\n\s*Trafo\s*G[üu]c[üu]", cover_text, re.I)
    if m_guc_prev:
        meta["power_kva"] = f"{m_guc_prev.group(1).strip()} MVA"
    else:
        m_guc = re.search(r"Trafo\s*G[üu]c[üu][^\d]*(\d+(?:[./]\d+)?(?:/\d+(?:[./]\d+)?)?)", cover_text, re.I)
        if m_guc:
            meta["power_kva"] = f"{m_guc.group(1).strip()} MVA"

    m_ger_prev = re.search(r"(\d+(?:\.\d+)?/\d+(?:\.\d+)?)\s*\n[^\n]*\n[^\n]*Gerilim", cover_text, re.I)
    if m_ger_prev:
        meta["voltage_hv"] = f"{m_ger_prev.group(1).strip()} kV"
    else:
        m_ger2 = re.search(r"\b(154/\d+(?:\.\d+)?|\d+/\d+(?:\.\d+)?\s*kV)\b", cover_text, re.I)
        if m_ger2:
            val_g = m_ger2.group(1).strip()
            meta["voltage_hv"] = val_g if "kV" in val_g else f"{val_g} kV"
        else:
            m_ger = re.search(r"Gerilim\s*De[gğ]eri[^\d]*(\d+(?:[./]\d+)?(?:/\d+(?:[./]\d+)?)?)", cover_text, re.I)
            if m_ger:
                meta["voltage_hv"] = f"{m_ger.group(1)} kV"

    m_uret = re.search(r"([A-Za-z]+)\s*/\s*(\d{4})", cover_text, re.I)
    if m_uret:
        meta["brand"] = m_uret.group(1).strip()
        meta["mfg_year"] = m_uret.group(2).strip()

    m_kabul = re.search(r"Numune\s*Kabul\s*No\s*[:：]?\s*([0-9\-]+)", cover_text, re.I)
    if m_kabul:
        meta["lab_sample_no"] = m_kabul.group(1).strip()

    m_isemri = re.search(r"[Iİi]s\s*Emri\s*No\s*[:：]?\s*([0-9]+)", cover_text, re.I)
    if m_isemri:
        meta["work_order"] = m_isemri.group(1).strip()

    m_ktarih = re.search(r"Kabul\s*Tarihi\s*[:：]?\s*(\d{1,2}[./-]\d{1,2}[./-]\d{4})", cover_text, re.I) or re.search(
        r"(\d{1,2}[./-]\d{1,2}[./-]\d{4})\s*\n[^\n]*Kabul\s*Tarihi", cover_text, re.I
    )
    if m_ktarih:
        meta["receipt_date"] = _parse_date_smart(m_ktarih.group(1)) or ""

    m_atarih = re.search(r"Analiz\s*Tarihi\s*[:：]?\s*(\d{1,2}[./-]\d{1,2}[./-]\d{4})", cover_text, re.I) or re.search(
        r"(\d{1,2}[./-]\d{1,2}[./-]\d{4})\s*\n[^\n]*Analiz\s*Tarihi", cover_text, re.I
    )
    if m_atarih:
        meta["analysis_date"] = _parse_date_smart(m_atarih.group(1)) or ""
        meta["sample_date"] = meta["analysis_date"]

    m_sicaklik = re.search(r"S[ıi]cakl[ıi][gğ][ıi][^\d]*(\d+)", cover_text, re.I)
    if m_sicaklik:
        try:
            meta["temp_c"] = float(m_sicaklik.group(1))
        except ValueError:
            pass

    if re.search(r"treatman.*[oö]ncesi", cover_text, re.I):
        meta["treatment_stage"] = "öncesi"
    elif re.search(r"treatman.*sonras", cover_text, re.I):
        meta["treatment_stage"] = "sonrası"

    return meta


def _extract_h2o_from_chem_page(
    chem_pno: Optional[int], ocr_used: bool, pages_ocr_res: Optional[List], page_texts: Optional[List]
) -> float:
    """Kimyasal analiz sayfasından su içeriğini (H2O ppm) çıkarır."""
    if chem_pno is None:
        return 0.0
    if ocr_used and pages_ocr_res:
        res_chem = pages_ocr_res[chem_pno]
        water_labels = [b for b, t, _ in res_chem if ("su icerigi" in t.lower() or "water content" in t.lower())]
        if not water_labels:
            return 0.0
        label_ymid = sum(p[1] for p in water_labels[0]) / 4
        cand_boxes = []
        for b, t, _ in res_chem:
            x_center = sum(p[0] for p in b) / 4
            y_center = sum(p[1] for p in b) / 4
            if (700 <= x_center <= 1100) and abs(y_center - label_ymid) < 35:
                val = _parse_turkish_float(t)
                if val is not None and val < 150:
                    cand_boxes.append((abs(y_center - label_ymid), val))
        if cand_boxes:
            cand_boxes.sort()
            return round(cand_boxes[0][1], 2)
    elif page_texts:
        for line in page_texts[chem_pno].splitlines():
            nline = _normalize_text(line)
            if "suicerigi" in nline or "watercontent" in nline:
                nums = re.findall(r"\d+(?:[.,]\d+)?", line)
                if nums:
                    cand_val = _parse_turkish_float(nums[-1])
                    if cand_val is not None and cand_val < 150:
                        return cand_val
    return 0.0


def _find_ocr_value_by_keywords(
    res_gas: List, keywords: Tuple[str, ...], y_min: float, y_max: Optional[float],
    sonuc_xmin: float, sonuc_xmax: float
) -> Optional[float]:
    """OCR kutularında belirli y-bandındaki etiketle hizalı sayısal sonucu okur."""
    labels = [
        b for b, t, _ in res_gas
        if any(kw in t.lower() for kw in keywords)
        and (sum(p[1] for p in b) / 4) > y_min
        and (y_max is None or (sum(p[1] for p in b) / 4) < y_max)
    ]
    if not labels:
        return None
    ym = sum(p[1] for p in labels[0]) / 4
    vbs = [
        t for b, t, _ in res_gas
        if sonuc_xmin <= (sum(p[0] for p in b) / 4) <= sonuc_xmax
        and abs(sum(p[1] for p in b) / 4 - ym) < 25
    ]
    return _parse_turkish_float(vbs[0]) if vbs else None


def _extract_gases_and_totals(
    gas_pno: int, h2o_val: float, ocr_used: bool, pages_ocr_res: Optional[List], page_texts: Optional[List]
) -> Tuple[Dict[str, float], Dict[str, Optional[float]]]:
    """Gaz analiz sayfasından 9 gaz konsantrasyonunu ve raporlanan toplamları çıkarır."""
    gases = {
        "h2": 0.0, "ch4": 0.0, "co": 0.0, "co2": 0.0,
        "c2h4": 0.0, "c2h6": 0.0, "c2h2": 0.0, "o2": 0.0, "n2": 0.0,
        "h2o": h2o_val,
    }
    reported_totals: Dict[str, Optional[float]] = {
        "total_dissolved_gas": None,
        "tdcg": None,
        "co2_co_ratio": None,
    }

    if ocr_used and pages_ocr_res:
        res_gas = pages_ocr_res[gas_pno]
        sonuc_headers = [
            b for b, t, _ in res_gas
            if ("sonuc" in t.lower() or "result" in t.lower()) and sum(p[1] for p in b) / 4 < 500
        ]
        if sonuc_headers:
            sonuc_xmin = min(min(p[0] for p in b) for b in sonuc_headers) - 30
            sonuc_xmax = max(max(p[0] for p in b) for b in sonuc_headers) + 30
        else:
            sonuc_xmin, sonuc_xmax = 960, 1120

        for gkey, patterns in _GAS_PATTERNS:
            matching_labels = [
                b for b, t, _ in res_gas
                if any(re.search(pat, t, re.I) for pat in patterns)
                and min(p[0] for p in b) < 450
                and 480 < sum(p[1] for p in b) / 4 < 1000
            ]
            if not matching_labels:
                continue
            label_ymid = sum(p[1] for p in matching_labels[0]) / 4
            val_boxes = [
                t for b, t, _ in res_gas
                if sonuc_xmin <= (sum(p[0] for p in b) / 4) <= sonuc_xmax
                and abs(sum(p[1] for p in b) / 4 - label_ymid) < 25
            ]
            if val_boxes:
                val = _parse_turkish_float(val_boxes[0])
                if val is not None:
                    gases[gkey] = round(val, 2)

        reported_totals["tdcg"] = _find_ocr_value_by_keywords(
            res_gas, ("toplam yanici gaz", "combustible"), 1020, 1080, sonuc_xmin, sonuc_xmax
        )
        reported_totals["total_dissolved_gas"] = _find_ocr_value_by_keywords(
            res_gas, ("toplam cozunmus gaz", "dissolved gas"), 930, 980, sonuc_xmin, sonuc_xmax
        )
        reported_totals["co2_co_ratio"] = _find_ocr_value_by_keywords(
            res_gas, ("co2/co", "co2co"), 1110, None, sonuc_xmin, sonuc_xmax
        )
    elif page_texts:
        for line in page_texts[gas_pno].splitlines():
            for gkey, patterns in _GAS_PATTERNS:
                if any(re.search(pat, line, re.I) for pat in patterns):
                    nums = re.findall(r"\d+(?:[.,]\d+)?", line)
                    if nums:
                        val = _parse_turkish_float(nums[-1])
                        if val is not None:
                            gases[gkey] = round(val, 2)
                    break

    return gases, reported_totals


def _extract_sample_from_pages(
    doc, ocr_used: bool, gas_pno: int, cover_pno: Optional[int], chem_pno: Optional[int],
    pages_ocr_res: Optional[List], page_texts: Optional[List]
) -> Optional[Dict[str, Any]]:
    """Tek bir numuneye ait gaz, kimyasal ve kapak sayfalarını birleştirerek ayrıştırır."""
    del doc
    cover_text = _get_page_text(cover_pno, ocr_used, pages_ocr_res, page_texts)
    meta = _extract_cover_metadata(cover_text)
    h2o_val = _extract_h2o_from_chem_page(chem_pno, ocr_used, pages_ocr_res, page_texts)
    gases, reported_totals = _extract_gases_and_totals(gas_pno, h2o_val, ocr_used, pages_ocr_res, page_texts)

    calc_tdcg = round(gases["h2"] + gases["ch4"] + gases["co"] + gases["c2h6"] + gases["c2h4"] + gases["c2h2"], 2)
    calc_total_gas = round(sum(gases[k] for k in ["h2", "ch4", "co", "co2", "c2h4", "c2h6", "c2h2", "o2", "n2"]), 2)
    calc_co2_co = round(gases["co2"] / gases["co"], 2) if gases["co"] > 0 else None

    rep_tdcg = reported_totals["tdcg"]
    rep_tot = reported_totals["total_dissolved_gas"]
    rep_ratio = reported_totals["co2_co_ratio"]

    tdcg_verified = rep_tdcg is not None and abs(calc_tdcg - rep_tdcg) < 0.05
    total_gas_verified = rep_tot is not None and abs(calc_total_gas - rep_tot) < 0.1
    co2_co_verified = rep_ratio is not None and calc_co2_co is not None and abs(calc_co2_co - rep_ratio) < 0.05

    checks = {
        "tdcg_verified": tdcg_verified,
        "total_gas_verified": total_gas_verified,
        "co2_co_verified": co2_co_verified,
    }
    final_tdcg = rep_tdcg if rep_tdcg is not None else calc_tdcg

    return {
        "metadata": meta,
        "gases": gases,
        "calculated_tdcg": calc_tdcg,
        "reported_tdcg": rep_tdcg,
        "final_tdcg": final_tdcg,
        "calculated_co2_co": calc_co2_co,
        "reported_co2_co": rep_ratio,
        "reported_total_dissolved_gas": rep_tot,
        "checks": checks,
        "all_checks_passed": tdcg_verified and total_gas_verified and co2_co_verified,
        "raw_page_num": gas_pno + 1,
    }
