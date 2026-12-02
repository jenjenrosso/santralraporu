"""
Saf navigasyon hedef çözümleyici (Streamlit bağımlılığı yok).
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Sözleşme (Faz 2 kilidi):
- resolve_view: SADECE exact eşleşme. Etiket metni değişirse None döner
  (sessiz yanlış sayfa render edilmez).
- resolve_nav_target: önce exact, sonra TEK adaylı substring, yoksa None.
  Çok adaylı substring None döner (eskiden ilk adayı seçerdi).
"""
from typing import Dict, List, Optional

TURBINE_VIEW_MAP: Dict[str, str] = {
    "Veri Yükleme": "views/0_Veri_Yukleme.py",
    "⏱️ Gerçek Zamanlı İzleme": "views/10_Real_Time.py",
    "Gerçek Zamanlı İzleme": "views/10_Real_Time.py",
    "🌍 Filo Özeti": "views/9_Filo_Ozeti.py",
    "📊 Filo Özeti": "views/9_Filo_Ozeti.py",
    "Filo Özeti": "views/9_Filo_Ozeti.py",
    "📈 Performans & Üretim Özeti": "views/1_Yonetici_Ozeti.py",
    "Yönetici Özeti": "views/1_Yonetici_Ozeti.py",
    "🚨 Anomali & Arıza Teşhisi": "views/6_Ariza_Bildirimi.py",
    "🛠️ Anomali & Arıza Teşhisi": "views/6_Ariza_Bildirimi.py",
    "Anomali Tespiti ve Bildirimi": "views/6_Ariza_Bildirimi.py",
    "🛠️ Aksiyon Takibi": "views/14_Aksiyon_ve_Bildirim_Takibi.py",
    "🎯 Aksiyon Takibi": "views/14_Aksiyon_ve_Bildirim_Takibi.py",
    "🎯 Aksiyon & Bildirim Takibi": "views/14_Aksiyon_ve_Bildirim_Takibi.py",
    "Arıza ve Duruş Analizi": "views/3_Ariza_ve_Durus_Analizi.py",
    "⚡ YAT Talimat Kayıpları": "views/16_YAT_Talimat_Kayiplari.py",
    "YAT Talimat Kayıpları": "views/16_YAT_Talimat_Kayiplari.py",
    "Otomatik Raporlama": "views/7_Otomatik_Raporlama.py",
    "🧪 Rüzgar Senaryosu (Deneysel)": "views/15_Ruzgar_Senaryosu_Deneysel.py",
    "🌪️ Rüzgar Senaryosu (Deneysel)": "views/15_Ruzgar_Senaryosu_Deneysel.py",
    "🛡️ Değişiklik & Denetim Logları": "views/8_Degisiklik_Loglari.py",
    "Admin Paneli": "views/4_Admin_Paneli.py",
    "🩺 Veri Tamlığı & Sistem Sağlığı": "views/17_Veri_Tamligi_ve_Saglik.py",
    "Veri Tamlığı & Sistem Sağlığı": "views/17_Veri_Tamligi_ve_Saglik.py",
}

OPERATIONS_VIEW_MAP: Dict[str, str] = {
    "⚡ Kısıntı & Derate Talimat Girişleri [Test Aşamasında]": "views_isletme/7_Talimat_Girisleri.py",
    "⚡ Kısıntı & Derate Talimat Girişleri": "views_isletme/7_Talimat_Girisleri.py",
    "Kısıntı & Derate Talimat Girişleri": "views_isletme/7_Talimat_Girisleri.py",
    "Talimat Girişleri": "views_isletme/7_Talimat_Girisleri.py",
    "📝 İşlem Kaydı [Test Aşamasında]": "views_isletme/3_Islem_Kaydi.py",
    "📝 İşlem Kaydı": "views_isletme/3_Islem_Kaydi.py",
    "⏱️ Periyodik Muayene & Termin Takibi [Test Aşamasında]": "views_isletme/4_Periyodik_Termin_Takibi.py",
    "🎓 Yetkinlik ve Eğitimler [Test Aşamasında]": "views_isletme/2_Yetkinlik_ve_Egitimler.py",
    "⚡ EPİAŞ Gerçekleşen Üretim [Demo]": "views_isletme/6_Epias_Gerceklesen_Uretim.py",
    "🔬 DGA Yağ Analizi [Demo]": "views_isletme/8_DGA_Yag_Analizi.py",
    "DGA Yağ Analizi": "views_isletme/8_DGA_Yag_Analizi.py",
    "🌡️ Trafo Termal İzleme": "views_isletme/9_Trafo_Termal_Izleme.py",
    "🛑 Majör Duruş Listesi": "views_isletme/10_Major_Durus_Listesi.py",
    "Majör Duruş Listesi": "views_isletme/10_Major_Durus_Listesi.py",
    "⚡ Şalt Arıza Bakım ve Duruş Listesi": "views_isletme/11_Salt_Ariza_Bakim.py",
    "Şalt Arıza Bakım ve Duruş Listesi": "views_isletme/11_Salt_Ariza_Bakim.py",
    "🛡️ Değişiklik & Denetim Logları": "views/8_Degisiklik_Loglari.py",
}

FORECAST_VIEW_MAP: Dict[str, str] = {
    "⚡ Türbin Mikro-Üretim Tahmini": "views_forecast/1_Turbin_Mikro_Uretim_Tahmini.py",
    "❄️ Buzlanma & İSG Emniyeti [Deneysel Model]": "views_forecast/2_Buzlanma_ve_ISG_Bakim.py",
    "🎯 Tahmin vs. Gerçekleşen Doğrulama": "views_forecast/3_Tahmin_ve_Gerceklesen_Dogrulama.py",
    "🌐 NVIDIA FourCastNet (AI Global Tahmin)": "views_forecast/4_NVIDIA_FourCastNet_Tahmin.py",
    "🗺️ ERA5 İklim & Rüzgar Sapma Haritası": "views_forecast/5_ERA5_Ruzgar_Sapma_Haritasi.py",
}

ANALYSIS_VIEW_MAP: Dict[str, str] = {
    "📈 Performans ve Güç Eğrisi": "views_analysis/1_Performans_ve_Guc_Egrisi.py",
    "💨 Rüzgar Analizi": "views_analysis/5_Ruzgar_Analizi.py",
    "🛡️ Değişiklik & Denetim Logları": "views/8_Degisiklik_Loglari.py",
}

ASSETS_VIEW_MAP: Dict[str, str] = {
    "📊 Envanter Özeti & Veri Sağlığı": "views_assets/1_Envanter_Ozeti.py",
    "🌳 Varlık Ağacı & Alt Ekipmanlar": "views_assets/6_Varlik_Agaci_ve_Alt_Ekipmanlar.py",
    "🏭 Santraller & Türbin Envanteri": "views_assets/2_Santral_ve_Turbinler.py",
    "⚡ Güç Trafoları & Şalt Ekipmanları": "views_assets/3_Trafo_ve_Salt_Ekipmanlari.py",
    "👷 Personel & Temsilcilik Sicili": "views_assets/4_Personel_Sicili.py",
    "📋 Parametre & Açılır Liste Sözlüğü": "views_assets/7_Parametre_Sozlugu.py",
    "📥 Toplu Excel Aktarım & Şablonlar": "views_assets/5_Toplu_Excel_Aktarim.py",
}


def resolve_view(module_map: Dict[str, str], page: Optional[str]) -> Optional[str]:
    """Exact eşleşmede view yolu, yoksa None."""
    if not page:
        return None
    res = module_map.get(page)
    if res is not None:
        return res
    if "Ampirik" in page:
        return module_map.get(page.replace("Ampirik", "Deneysel"))
    return None


def resolve_nav_target(target: Optional[str], items: List[str]) -> Optional[str]:
    """Önce exact, sonra tek-aday substring, yoksa None."""
    if not target or not items:
        return None
    for it in items:
        if target == it:
            return it
    cands = [it for it in items if target.lower() in it.lower()]
    if len(cands) == 1:
        return cands[0]
    return None
