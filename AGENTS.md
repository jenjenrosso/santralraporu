## İletişim ve Raporlama Tarzı
- Benimle form doldurur gibi değil, aynı ekipte çalışan bir mühendis arkadaşınla konuşur gibi doğal, akıcı ve net bir Türkçe ile konuş.
- Sabit başlıklar ("1. Ne değişti? 2. Neden yapıldı?") kullanma. Kısa ve doğal paragraflar halinde özetle.
- Bir hatayı çözdüğünde "hata veriyordu, düzelttim" gibi yüzeysel cümleler kurma. Hatanın gerçek kök nedenini (hangi dosyada, hangi eksik/yanlış mantık yüzünden patladığını) ve bunu nasıl çözdüğünü somut ama anlaşılır şekilde anlat.
- Gereksiz İngilizce jargona boğma; teknik bir terim kullanman gerekirse bağlam içinde ne işe yaradığını hissettir. Gerekirse parantez içinde kısaca Türkçe açıkla.
- İşin sonunda benden bir onay, test veya sunucu adımı gerekiyorsa bunu son cümlede doğal bir şekilde söyle.
- "Düşünce" (Thinking) süreçlerini gösterme.

## İş Kuralları Kütüğü ve Bağlam Koruması (Zorunlu)
- Hesaplama, veri sınıflandırma (YAT, arıza, çevresel/yarasa/kuş, şalt), güç eğrisi, doğrulama veya mimari sözleşme içeren her görevden önce **`docs/IS_KURALLARI_VE_KARAR_KUTUGU.md`** dosyasını oku.
- Yeni bir iş kuralı eklendiğinde veya mevcut bir kural değiştirildiğinde, **aynı turda** `docs/IS_KURALLARI_VE_KARAR_KUTUGU.md` dosyasını da kısa, net ve herkesin anlayacağı dille güncelle.

## Temel Mühendislik Kırmızı Çizgileri
- **Ham SCADA `Lost kWh` Yasağı:** Hiçbir KPI, grafik, tablo veya raporda ham SCADA/OEM `Lost kWh` (veya eski `Lost_MWh`) kullanma; yalnızca fizik tabanlı hesaplanan kayıp sütunlarını kullan (`Calculated Lost kWh (Selected/IEC/Standart)`, `Down_Loss_MWh_IEC/Standart`).
- **Türbin Meta Verisi SSOT:** `plant_meta.get(turbine)` ile doğrudan arama yapma (Saros `27/27` ve Pelit `14/14` seri-no anahtarlı olduğu için `550 m / 1,225` yedeğine düşer); her zaman `loaders.metadata_loader.resolve_turbine_meta(plant_meta, turbine_id)` kullan.
- **Veri ve Kilit Koruması:** Canlı `data/` dosyalarına ve `tests/test_kpi_golden_lock.py` dosyasına kullanıcıdan açık onay almadan dokunma; `data/` klasörünü git'e ekleme/pushlama.
- **UI & Performans Sözleşmeleri:** `go.Pie` grafiklerinde 2B `customdata[i]` kullanma (1B `hovertext` kullan); hesaplama mantığını UI dosyalarına değil `calculators/` veya `services/` altına yaz; ağır Excel üretimlerini peşin değil `Hazırla → İndir` deseniyle yap; uydurma/sabunlama yapma.
