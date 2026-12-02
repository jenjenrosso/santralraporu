"""
Subcontractor Document & HSE Compliance Service
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Alt Taşeron İSG Evrak Geçerlilik Kuralları:
- EKAT Sertifikası: 5 Yıl geçerlilik
- GWO Sertifikası: 2 Yıl geçerlilik
- EK-2 İşe Giriş / Sağlık Raporu: 1 Yıl geçerlilik
Durum: Kalan Gün <= 0 (Geçersiz/Bloke), <= 90 (Yaklaşan Termin), > 90 (Geçerli)
Otomatik HTML bildirim ve onay/red e-posta bülteni derleyicisi.
"""

import os
import json
import logging
import datetime
from typing import List, Optional
from domain.models import SubcontractorDocument

logger = logging.getLogger(__name__)

try:
    from config.data_paths import oku_ortak as _dp_ortak
    DOC_STORAGE_FILE = str(_dp_ortak("subcontractor_docs.json"))
except Exception:
    DOC_STORAGE_FILE = "data/subcontractor_docs.json"

VALIDITY_YEARS = {
    "EKAT": 5,
    "GWO": 2,
    "EK-2": 1
}


def add_years_to_date(d: datetime.date, years: int) -> datetime.date:
    """Verilen tarihe artık yıl kontrollerini gözeterek yıl ekler."""
    try:
        return d.replace(year=d.year + years)
    except ValueError:
        # 29 Şubat durumu
        return d + (datetime.date(d.year + years, 1, 1) - datetime.date(d.year, 1, 1))


def evaluate_subcontractor_document(
    company_name: str,
    person_name: str,
    doc_type: str,
    issue_date_str: str,
    doc_id: Optional[str] = None
) -> SubcontractorDocument:
    """
    Belge türüne ve veriliş tarihine göre geçerlilik süresi ve durumunu hesaplar.
    """
    clean_type = doc_type.upper().strip()
    validity_years = VALIDITY_YEARS.get(clean_type, 1)

    try:
        issue_d = datetime.datetime.strptime(issue_date_str, "%Y-%m-%d").date()
    except Exception:
        try:
            issue_d = datetime.datetime.strptime(issue_date_str, "%d.%m.%Y").date()
        except Exception:
            issue_d = datetime.date.today()

    expiry_d = add_years_to_date(issue_d, validity_years)
    today_d = datetime.date.today()
    days_left = (expiry_d - today_d).days

    if days_left < 0:
        status = "Geçersiz / Bloke"
    elif days_left <= 90:
        status = "Yaklaşan Termin"
    else:
        status = "Geçerli"

    return SubcontractorDocument(
        id=doc_id or f"DOC-{clean_type}-{person_name.replace(' ', '_')}",
        company_name=company_name,
        person_name=person_name,
        doc_type=clean_type,
        issue_date=issue_d.strftime("%Y-%m-%d"),
        expiry_date=expiry_d.strftime("%Y-%m-%d"),
        days_remaining=days_left,
        status=status
    )


def load_subcontractor_documents() -> List[SubcontractorDocument]:
    """Kayıtlı alt taşeron evraklarını okur."""
    if not os.path.exists(DOC_STORAGE_FILE):
        return []
    try:
        with open(DOC_STORAGE_FILE, "r", encoding="utf-8") as f:
            raw_list = json.load(f)
        docs = []
        for item in raw_list:
            doc = evaluate_subcontractor_document(
                company_name=item.get("company_name", ""),
                person_name=item.get("person_name", ""),
                doc_type=item.get("doc_type", "EK-2"),
                issue_date_str=item.get("issue_date", datetime.date.today().strftime("%Y-%m-%d")),
                doc_id=item.get("id")
            )
            docs.append(doc)
        return docs
    except Exception as ex:
        logger.warning(f"Alt taşeron evrakları okunamadı: {ex}")
        return []


def save_subcontractor_documents(docs: List[SubcontractorDocument]) -> bool:
    """Alt taşeron evraklarını JSON dosyasına atomik kaydeder."""
    os.makedirs(os.path.dirname(DOC_STORAGE_FILE) or "data", exist_ok=True)
    tmp_path = f"{DOC_STORAGE_FILE}.tmp"
    try:
        data = [d.model_dump() for d in docs]
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, DOC_STORAGE_FILE)
        return True
    except Exception as ex:
        logger.error(f"Alt taşeron evrak kaydetme hatası: {ex}")
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return False


def generate_compliance_report_html(
    docs: List[SubcontractorDocument],
    plant_name: str = "Santral Sahası"
) -> str:
    """
    Alt taşeron İSG evrak denetim sonuçlarını kurumsal e-posta HTML tablosuna dönüştürür.
    """
    rows_html = ""
    for d in docs:
        if d.status == "Geçersiz / Bloke":
            badge_html = "<span style='background: #fee2e2; color: #dc2626; padding: 3px 8px; border-radius: 4px; font-weight: bold;'>🔴 GEÇERSİZ / BLOKE</span>"
        elif d.status == "Yaklaşan Termin":
            badge_html = f"<span style='background: #fef3c7; color: #b45309; padding: 3px 8px; border-radius: 4px; font-weight: bold;'>🟡 {d.days_remaining} GÜN KALDI</span>"
        else:
            badge_html = "<span style='background: #ecfdf5; color: #059669; padding: 3px 8px; border-radius: 4px; font-weight: bold;'>🟢 GEÇERLİ</span>"

        rows_html += f"""
        <tr>
            <td style='padding: 8px 12px; border-bottom: 1px solid #e2e8f0; font-weight: bold;'>{d.company_name}</td>
            <td style='padding: 8px 12px; border-bottom: 1px solid #e2e8f0;'>{d.person_name}</td>
            <td style='padding: 8px 12px; border-bottom: 1px solid #e2e8f0;'><b>{d.doc_type}</b></td>
            <td style='padding: 8px 12px; border-bottom: 1px solid #e2e8f0; text-align: center;'>{d.issue_date}</td>
            <td style='padding: 8px 12px; border-bottom: 1px solid #e2e8f0; text-align: center;'>{d.expiry_date}</td>
            <td style='padding: 8px 12px; border-bottom: 1px solid #e2e8f0; text-align: center;'>{badge_html}</td>
        </tr>
        """

    html = f"""
    <div style='font-family: Arial, sans-serif; color: #1e293b; max-width: 750px; margin: 0 auto; border: 1px solid #cbd5e1; border-radius: 8px; overflow: hidden;'>
        <div style='background: #0F2D59; color: white; padding: 18px 24px; border-bottom: 3px solid #F47B20;'>
            <div style='font-size: 11px; font-weight: bold; color: #F47B20; text-transform: uppercase;'>BORUSAN EnBW ENERJİ — İSG VE SAHA UYUMLULUK SİSTEMİ</div>
            <h2 style='margin: 6px 0 0 0; font-size: 18px;'>Alt Taşeron Personel Evrak Denetim Bülteni</h2>
            <div style='font-size: 12px; color: #94a3b8; margin-top: 4px;'>Saha: <b>{plant_name}</b> &nbsp;|&nbsp; Tarih: <b>{datetime.date.today().strftime('%d.%m.%Y')}</b></div>
        </div>
        <div style='padding: 20px; background: #ffffff;'>
            <p style='font-size: 13.5px; line-height: 1.5; color: #334155; margin-top: 0;'>
                Saha emniyet ve İSG standartları (EKAT, GWO, EK-2) kapsamında kayıtlı alt taşeron personel evraklarının güncel durum listesi aşağıda yer almaktadır:
            </p>
            <table style='width: 100%; border-collapse: collapse; font-size: 12px; margin-top: 15px;'>
                <thead>
                    <tr style='background: #f1f5f9; color: #0F2D59;'>
                        <th style='padding: 8px 12px; text-align: left;'>Firma</th>
                        <th style='padding: 8px 12px; text-align: left;'>Personel</th>
                        <th style='padding: 8px 12px; text-align: left;'>Belge</th>
                        <th style='padding: 8px 12px; text-align: center;'>Veriliş</th>
                        <th style='padding: 8px 12px; text-align: center;'>Bitiş</th>
                        <th style='padding: 8px 12px; text-align: center;'>Durum</th>
                    </tr>
                </thead>
                <tbody>
                    {rows_html}
                </tbody>
            </table>
            <div style='margin-top: 20px; padding: 12px; background: #f8fafc; border-left: 4px solid #007BC0; font-size: 11.5px; color: #475569;'>
                <strong>Önemli Not:</strong> Süresi dolan veya 90 günden az kalan personellerin saha giriş yetkileri sistem tarafından otomatik olarak kısıtlanabilir. Lütfen yenilenen belgeleri irtibat sorumlusuna iletiniz.
            </div>
        </div>
    </div>
    """
    return html
