"""
Bölüm 10.2 ve 12: Denetim İzi (Audit Trail) ve Veri Kalitesi Uyarılarının Üretilmesi.
Ana algoritmanın çıktısını kesinlikle değiştirmez; yalnızca şeffaflık ve Excel sayfaları için ara verileri derler.
"""
from datetime import datetime
import hashlib
from typing import Any, Dict, List, Optional
import pandas as pd


APP_VERSION = "1.0.0"
REF_SOURCE = "loaders/event_processor.py::parse_gamesa_aws_excel (L1220-1506)"


def build_parameters_dataframe(
    file_name: str,
    file_sha256: str,
    t_report_start: Any,
    t_report_end: Any,
    subev_col: Optional[str],
    total_raw_rows: int,
    total_net_events: int,
    calc_mode: str = "Run & Ready",
) -> pd.DataFrame:
    """Parametreler sayfası için anahtar-değer tablosu üretir."""
    rows = [
        ("Uygulama Sürümü", APP_VERSION),
        ("Referans Kural Kaynağı", REF_SOURCE),
        ("Hesaplama Modu", calc_mode),
        ("Kaynak Dosya Adı", file_name or "Bilinmiyor"),
        ("Kaynak Dosya SHA-256", file_sha256 or "Hesaplanmadı"),
        ("İşlem Zamanı", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("Rapor Başlangıç Sınırı (t_report_start)", str(t_report_start) if pd.notna(t_report_start) else "-"),
        ("Rapor Bitiş Sınırı (t_report_end)", str(t_report_end) if pd.notna(t_report_end) else "-"),
        ("Tespit Edilen SubEvent Kolonu", subev_col if subev_col else "Yok (Öncelik 1 ve 3 devre dışı)"),
        ("10 Dakika Ardışık Birleştirme", "Devre Dışı (skip_merge=True - Gamesa Kuralı)"),
        ("Toplam Okunan Ham Satır", str(total_raw_rows)),
        ("Üretilen Net Fiziksel Duruş Sayısı", str(total_net_events)),
    ]
    return pd.DataFrame(rows, columns=["Parametre", "Değer"])


def compute_sha256(file_bytes: Optional[bytes]) -> str:
    if not file_bytes:
        return ""
    return hashlib.sha256(file_bytes).hexdigest()


def build_quality_warnings(
    quality_info: Dict[str, Any],
    no_running_turbines: List[Dict[str, Any]],
    boundary_gap_turbines: List[Dict[str, Any]],
    skipped_comm_windows: List[Dict[str, Any]],
    default_root_cause_count: int,
    default_root_cause_hours: float,
) -> List[Dict[str, str]]:
    """
    Bölüm 12'de tanımlanan tüm veri kalitesi kontrollerini derler ve
    UI'da gösterilecek yapılandırılmış uyarı listesi döner.
    """
    warnings_list: List[Dict[str, str]] = []

    if quality_info.get("missing_required_columns"):
        warnings_list.append({
            "level": "error",
            "title": "Eksik Zorunlu Kolonlar",
            "message": f"Dosyada zorunlu kolonlar bulunamadı: {', '.join(quality_info['missing_required_columns'])}",
        })

    if quality_info.get("skipped_sheets"):
        warnings_list.append({
            "level": "warning",
            "title": "Başlığı Bulunamayan Sayfalar",
            "message": f"İlk 15 satırında 'Start Date' veya 'Event' bulunamadığı için atlanan sayfalar: {', '.join(quality_info['skipped_sheets'])}",
        })

    if quality_info.get("unreadable_sheets"):
        desc = "; ".join(f"{s} ({err})" for s, err in quality_info["unreadable_sheets"])
        warnings_list.append({
            "level": "warning",
            "title": "Okunamayan Sayfalar",
            "message": f"Hata nedeniyle atlanan sayfalar: {desc}",
        })

    unparsed_cnt = quality_info.get("unparsed_date_count", 0)
    if unparsed_cnt > 0:
        samples = quality_info.get("unparsed_date_samples", [])
        warnings_list.append({
            "level": "warning",
            "title": "Tarihi Parse Edilemeyen Satırlar",
            "message": f"{unparsed_cnt} satırda Start Date / End Date okunamadı ve elendi. Örnek: {samples[:3]}",
        })

    filt_devs = quality_info.get("filtered_out_devices", {})
    if filt_devs:
        dev_str = ", ".join(f"{k} ({v} satır)" for k, v in filt_devs.items())
        warnings_list.append({
            "level": "info",
            "title": "WTG Filtresiyle Elenen Cihazlar",
            "message": f"'WTG' ile başlamadığı için kapsam dışı bırakılan cihaz/istasyon kayıtları: {dev_str}",
        })

    inv_cnt = quality_info.get("inverted_time_count", 0)
    if inv_cnt > 0:
        warnings_list.append({
            "level": "warning",
            "title": "Bitiş < Başlangıç Zamanlı Satırlar",
            "message": f"{inv_cnt} satırda End Date < Start Date tespit edildi. Örnek: {quality_info.get('inverted_time_samples', [])[:3]}",
        })

    if no_running_turbines:
        t_desc = ", ".join(f"{item['Turbine']} ({item['Hours']:.1f} saat)" for item in no_running_turbines)
        warnings_list.append({
            "level": "warning",
            "title": "Hiç RUNNING Kaydı Olmayan Türbinler",
            "message": f"Rapor dönemi boyunca hiç RUNNING kaydı bulunmayan türbinler tüm dönem boyunca tek duruş sayıldı: {t_desc}",
        })

    if boundary_gap_turbines:
        b_desc = ", ".join(
            f"{item['Turbine']} ({item['Type']}: {item['Hours']:.2f} saat)"
            for item in boundary_gap_turbines
        )
        warnings_list.append({
            "level": "info",
            "title": "Rapor Sınırı Boşluk Duruşları",
            "message": f"Dosya geneli rapor sınırları nedeniyle başlangıç/bitiş boşluğu duruşu oluşan türbinler: {b_desc}",
        })

    if skipped_comm_windows:
        tot_comm_h = sum(w.get("Duration_Hours", 0.0) for w in skipped_comm_windows)
        warnings_list.append({
            "level": "info",
            "title": "Saf Haberleşme Kopması (NO COMMUNICATE) Pencereleri Elendi",
            "message": f"İçinde hiçbir alarm/pause/stop olmayan {len(skipped_comm_windows)} adet saf haberleşme kopması penceresi (toplam {tot_comm_h:.2f} saat) duruş sayılmadı.",
        })

    if quality_info.get("subev_col") is None:
        warnings_list.append({
            "level": "warning",
            "title": "SubEvent Kolonu Bulunamadı",
            "message": "Dosyada 'SubEvent' kolonu yer almadığı için Kök Neden Öncelik 1 ve Öncelik 3 kuralları devre dışı kaldı.",
        })

    if default_root_cause_count > 0:
        warnings_list.append({
            "level": "info",
            "title": "Varsayılan Kök Nedene Düşen Pencereler",
            "message": f"{default_root_cause_count} adet duruş penceresinde (toplam {default_root_cause_hours:.2f} saat) spesifik kod bulunamadığı için varsayılan 'Windturbine STOP / State / 0' atandı.",
        })

    return warnings_list
