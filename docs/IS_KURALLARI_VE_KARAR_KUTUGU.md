# Santral Raporu — İş Kuralları ve Karar Kütüğü

> **Amaç:** Projedeki tüm hesaplama, veri sınıflandırma, doğrulama ve mimari kararların tek resmi kaynağıdır. Yeni bir kural eklendiğinde veya mevcut bir kural değiştiğinde bu dosya aynı turda güncellenir.
>
> **Son Güncelleme:** 14.12.2026 | **Kapsam:** `master` (`20f5dc5` itibarıyla aktif kurallar + sıradaki İş C / İş D kararları)

---

## 1. Temel Hesaplama ve Veri İlkeleri

| # | Kural | Net Açıklama & Gerekçe | Kod / Kilit |
|---|---|---|---|
| **1.1** | **Utility Emre Amadelik** | Teknik değil **Utility Emre Amadelik** hesaplanır. Yalnızca gerçek dış şebeke / TEİAŞ / YAT talimatları arıza duruşundan düşülür. Yarasa, kuş göçü, hava/çevre ve türbin duruşlarının tamamı toplam duruşlara ve emre amadelik hesabına yansıtılır. | `domain/enums.py`, `loaders/daily_summary_builder.py` |
| **1.2** | **Ham OEM `Lost kWh` Yasağı** | Hiçbir KPI, grafik, tablo veya raporda ham SCADA/OEM `Lost kWh` kullanılmaz. Yalnızca fizik tabanlı hesaplanan `Calculated Lost kWh (IEC / Standart / Selected)` ve `Down_Loss_MWh_IEC / Standart` kullanılır. | `services/kpi_engine.py`, `GEMINI.md` |
| **1.3** | **Kod ve Canlı Veri Ayrımı** | **Kod akışı:** `Lokal → GitHub → Sunucu` (`guncelle_ve_yeniden_baslat.bat` her çalışmada `git reset --hard origin/master` yapar). **Canlı veri (`data/`):** Tek kaynak **Sunucu**dur, asla Git'e pushlanmaz (güvenlik + canlı girişleri ezme riski + 3,6 GB boyut). | `.gitignore`, `scripts/guncelle_ve_yeniden_baslat.bat` |
| **1.4** | **Golden Kilit Koruması** | Bandırma Ağustos 2026 referans KPI değerleri kilitlidir. Kullanıcı onayı olmadan kilit değerler değiştirilemez. | `tests/test_kpi_golden_lock.py` |

---

## 2. YAT ve Kısıntı (Curtailment) Kuralları

### 2.1 Tek Kaynak ve Giriş Noktası *(Aktif — `6291e33`, `44a6d33`)*
* **Kural:** YAT / kısıntı verisinin tek kaynağı `data/ortak/curtailment_intervals.parquet`, tek giriş/düzenleme ekranı `İşletme → Talimat Girişleri`dir (2 sekmeli yapı: Yeni Ekle / Kayıtlı Talimatlar & Düzenle).
* **Neden:** Excel ile kod bağı tamamen kesildi (`build_yat_parquet.py` ve yenileme butonları kaldırıldı). Eski yerel Excel `30.08.2026`'da biterken canlı parquet `07.12.2026`'ya kadar dolu olduğu için yenileme butonu veri silme riski taşıyordu.

### 2.2 KGÜP Satır Filtresi *(Aktif — `95c6046`)*
* **Kural:** `talimat_turu` alanında `"Talimat Yok"` yazsa bile satırda KGÜP / YAT / curtailment ifadesi veya `saatlik_kayip_mwh > 0` varsa aktif kısıntı olarak korunur; yalnızca gerçekten boş/sıfır satırlar elenir.
* **Neden:** Aksi hâlde ~3.030 gerçek KGÜP kısıntı satırı (~40.860 MWh) gözden kaçıyordu.
* **Kod:** `loaders/metadata_loader.py::is_active_curtailment_row_mask`

### 2.3 Etiketsiz Filo PPC Kısıntı Tespiti *(Aktif — `95c6046`, `7a30922`)*
* **Kural:** Talimat kaydı unutulmuş günlerde, aşağıdaki **4 fiziksel şart** birlikte sağlanıyorsa dilim otomatik dış kısıntı (`Inferred_Curtail_MWh_*`) sayılır:
  1. Güç limiti etkin (`ActivePowerLimit_kW` üretimi gerçekten kısıtlıyor),
  2. Filo eşzamanlılığı `≥ %70` türbin,
  3. Sabit tavan / düşük dağılım (IQR) veya derate durumu imzası,
  4. En az `2` ardışık 10 dk dilim süreklilik.
* **Sınır:** `Inferred_Curtail_MWh_*` yalnızca resmi kayıt dışı dilimleri sayar (`& ~in_curt`, çift sayım yok) ve duruş/emre amadelik kovasını bozmaz.
* **Saha Kanıtı:** Koru `20 Mart 2026` (~904 MWh) ve `4 Mayıs 2026` (~177 MWh) unutulmuş talimat günleri bu kuralla Dahili Derate'ten YAT'a taşındı; normal günlerde yanlış pozitif `0`.
* **Kod:** `calculators/unlabeled_curtailment.py` | **Test:** `tests/test_unlabeled_curtailment.py`

### 2.4 Kesin Harici Kısıntı Event Logları — Kademe 1 *(Aktif — `51ba1a9`, `7ffaff4`)*
Aşağıdaki SCADA olay logları **kesin YAT / dış kısıntı** olarak sınıflanır (`is_yat_dispatch_event_mask = True`):
1. **`Owner` + `Remote Pow=0` veya `Pause over RCS ... Utility`:** Yalnızca metinde `utility` geçen veya `remote pow=0` olan kayıtlar.
   * *Hariç tutulan:* `Pause over RCS 13 / 2 / __` koşulsuz YAT sayılmaz (Bandırma `WTG29` 50,4 sa / 112 MWh ve Harmanlık `WTG12` 2.708 sa tekil duruşları ile Kıyıköy kuş duruşlarında da kullanıldığı doğrulandı).
2. **`FCIF WTG ExternalCutOut`:** Bakım / majör kategorisinde olmamak şartıyla.
3. **Gamesa `State | Stop due to Active-Frequency Regulator`:** %100 YAT/PPC kaynaklıdır.
   * *Saha Kanıtı:* Kıyıköy `2.325` satırın (`341,5 MWh`) **`0`'ı** kuş duruşuyla çakışıyor; enerjisinin **`%95,4`'ü** doğrudan YAT saatlerinin içinde.
4. **Gamesa `State | Stop by OPC` — BİLEREK HARİÇ:**
   * *Saha Kanıtı:* Kıyıköy 2026 Kuş Gözlem Excel'iyle saniyesine kadar çaprazlandı. `445` satırın **`%67,6`'sı (`301` satır)** birebir tutanaklı manuel kuş göçü duruşu. Yalnızca resmi YAT zaman penceresine denk gelenler (`in_curt`) zaman penceresi üzerinden YAT sayılır.
* **Kod:** `domain/enums.py::is_yat_dispatch_event_mask` | **Test:** `tests/test_downtime_loss_parity.py`

### 2.5 YAT Sayfasında Çift-Düşümsüz Majör + Normal Arıza Uzlaştırması *(Aktif — `9ad06c0`, `7f2f423`)*
* **Kural:** YAT saatinde aktif majör hasar veya normal arıza/bakım nedeniyle zaten duruk olan türbinlerin payı brüt YAT kaybından düşülerek **Net (Tam)** kayıp hesaplanır.
* **Koruma Kuralları:**
  * Çift düşüm yok: Bir türbin aynı anda hem majör hem normal arıza kaydına sahipse majör süresi normal arızadan çıkarılır (`_subtract_intervals_ns`).
  * Kendini silme yok: YAT logları, `≤ 60 sn` mikro olaylar, `manual stop`, `bat shield` ve belirsiz metinler düşüme girmez.
  * Gerçek kesişim: YAT saatinden önce başlayıp o saate sarkan arızalar da yakalanır.
  * Fiziksel tavan: `Majör Düşüm + Arıza Düşüm ≤ Brüt Kayıp`, `Net ≥ 0`.
* **Kod:** `services/curtailment_major_reconciler.py` | **Test:** `tests/test_curtailment_major_reconciler.py`

### 2.6 YAT Giriş Doğrulama ve Tutarsızlık Kalkanı *(Aktif — `a81fec7`, `20f5dc5`)*
Tüm ekleme, düzenleme ve `+1 saat` kopyalama işlemleri tek merkezden (`validate_curtailment_entry`) geçer:
* **Sert Engeller (Kaydı durdurur):**
  1. Süre `≤ 0` veya `> 1 saat` (60 dk).
  2. Aynı santralde zaman çakışması (`existing_start < new_end` ve `existing_end > new_start`; Türkçe `İ/I` normalizasyonlu, düzenlemede satırın kendisi hariç).
  3. Kurulu güç tavanı aşımı: `Saatlik Kayıp > Kurulu Güç × Süre × 1,05` *(örn. Fuat `761 MWh` kW/MW hatası)*.
  4. **Fiziksel enerji toplamı aşımı:** `OSOS + Saatlik Kayıp > Kurulu Güç × Süre × 1,15` *(Bandırma `2 Mayıs 17:00`: `73,2 + 78,7 = 151,9 > 90 MW` vakasından doğdu; geçmişte 13 gizli hatayı daha yakaladı)*.
* **Yumuşak Uyarılar (Sarı uyarı, engellemez):**
  * Form girişinde `Possible Power < OSOS × 0,98` veya `Possible / OSOS > Kurulu Güç × 1,05`.
  * Liste sekmesi denetim bandında (`audit_curtailment_dataframe`) normal `%2–4` SCADA↔OSOS farkları gürültü üretmez; yalnızca ciddi sapmalar (`Possible < OSOS × 0,80` ve fark `≥ 2 MWh`) veya kayıplı satırlarda `Possible < OSOS × 0,95` uyarılır.
* **Kod:** `services/curtailment_service.py` | **Test:** `tests/test_curtailment_service.py`

---

## 3. Çevresel Duruş ve Şalt Kesintisi Kuralları

### 3.1 Yarasa Koruması (`Yarasa Koruması (Bat Shield)`) *(Sırada — İş C)*
* **Kural:** Aşağıdaki iki kesin SCADA logu `Arıza ve Duruş Analizi` kırılımında tek kategori altında birleştirilir:
  1. **Gamesa (`WTG01–14`):** `WTG paused by Bat Shield` *(Kıyıköy 2026: `33.572` satır, `839,2 MWh`, gece `18:00–06:00`)*.
  2. **Vestas (`WTG15–34`):** `SWDS Low Wind` *(Kıyıköy 2026: `2.534` satır, `937,7 MWh`, `%99,96` gece `18:00–06:00`, rüzgâr `0,2–5,4 m/s`)*.
* **Kesin Sınır:** `SWDS High Wind` (Fuat yüksek rüzgâr / sektör yönetimi, `3.397 MWh`, 24 saat) ve `UPS Battery` logları **asla** Yarasa Koruması sayılmaz.
* **Utility İlkesi:** Emre amadelik / toplam duruş hesabından çıkarılmaz, yalnızca görsel kırılımda ayrılır.

### 3.2 Manuel Kuş Göçü Duruşu (`Kuş Göçü Duruşu`) *(Sırada — İş C)*
* **Kural:** Kıyıköy gibi karma OEM sahada şu şartların tamamı birlikte sağlanırsa olay `Kuş Göçü Duruşu` olarak etiketlenir:
  1. Yalnızca tam duruş logları: Gamesa `Stop by OPC` ve Vestas `Pause over RCS 13`.
  2. Göç ayları (`Mart–Mayıs`, `Ağustos–Ekim`), gündüz (`07:00–19:00`), kısa süre (`≤ 120 dk`).
  3. Çapraz-OEM eşzamanlılık: `±2 dk` içinde en az `3` Gamesa + `3` Vestas birlikte durmuş.
  4. **Tam duruş şartı (SCADA mevcutsa):** Kuş duruşunda türbin kısıtlı çalışmaz, tamamen durur (`ActivePower_kW ≈ 0` / negatif iç tüketim). SCADA'da `ActivePower_kW > 50 kW` iken kısmi güç limiti (`50 < ActivePowerLimit_kW < 3000`) altında çalışılan curtailment geçişleri (`26 Nisan`, `20 Mayıs` vakaları) elenir.
* **Sınır:** Tek türbinlik (`T30` vb.) manuel duruşlar SCADA'dan tekil bakım durdurmasından ayrılamadığı için bu kurala girmez; Utility Emre Amadelik hesabından çıkarılmaz.

### 3.3 Tüm Saha Şalt Kesintisi Uyarı Kuralı *(Sırada — İş D)*
* **Fiziksel İmza:** Şebeke enerjisi varken duran türbinler iç tüketimden dolayı **`-10` ile `-25 kW`** çeker. Tüm sahada şalt enerjisi kesildiğinde:
  1. Filonun `≥ %85`'i `ActivePower_kW == 0,0` veya `NaN` (veya eksik türbin),
  2. Toplam saha gücü `|ΣP| ≤ 5 kW`,
  3. Filonun `≥ %50`'sinde telemetri kesik (`ActivePower_kW NaN` / `WindSpeed_ms NaN` / `Gap_Filled = True`),
  4. Kesintisiz süre `≥ 30 dk` (`≥ 3` dilim).
* **Gürültü Koruması:** Ayın son günü `00:00–00:10` → sonraki ayın 1'i `00:00` (`~24 sa`) aylık export boşlukları (Saros vakası) elenir.
* **Kalıcı Olmama Kuralı:** `İşletme → Şalt Arıza, Bakım ve Duruş Listesi` sayfasındaki uyarı, kayıt girilince (`±2 sa` kesişim) **otomatik kapanır**; şalt kesintisi değilse kullanıcı **"Şalt Kesintisi Değil (Kapat)"** ile kalıcı olarak kapatır (`substation_outages.db::substation_alert_dismissals`, istenirse geri alınabilir).

---

## 4. UI, Grafik ve Yetki Sözleşmeleri

| Alan | Kural | Commit |
|---|---|---|
| **Plotly Pasta Grafiği** | `go.Pie` içinde 2B `customdata[i]` kullanımı **yasaktır** (Plotly.js `NaN` basar). Her zaman 1B `hovertext` + `%{hovertext}` kullanılır. | `df02890`, `0829e2c` |
| **Tarih Filtresi SSOT** | Sayfa içinde mükerrer `st.date_input` konmaz; tüm analiz sayfaları sol menüdeki global filtreden (`resolve_global_date_range`) beslenir. | `728a62f` |
| **Tahmin Yetkisi** | `ALL_MODULES['forecast']['pages']` listesi `FORECAST_VIEW_MAP` gerçek sayfa adlarıyla birebir eşleşir; eski jenerik izinler otomatik normalize edilir. | `9230118` |
| **İşletme Sekme & State** | Kayıt ekranlarında 2 sekme (`Yeni Ekle` / `Kayıtlı & Düzenle`), santral bazlı tablo anahtarı (`..._{secili_santral}`) ve satır seçiminden bağımsız onay/uyarı bandı kullanılır. | `44a6d33`, `a81fec7` |

---

## 5. Açık Saha ve Veri Takip Notları

1. **Kıyıköy Vestas Ağustos Bat Shield:** 2026 Ağustos'ta Gamesa'da `8.096` Bat Shield kaydı varken Vestas'ta `SWDS Low Wind = 0` çıktı; saha teyidi alındı (Vestas Ağustos parametresini girmeyi unutmuş).
2. **Temizlenen `curtailment_intervals.parquet` Sunucu Eşitlemesi:** Lokaldeki dosyada `164` hayalet satır + Fuat `16 Mayıs` (`5.430 MWh`) + Bandırma `2 Mayıs 17:00–17:59` (`78,74 MWh`) temizlendi (`7.633 → 7.468` satır, `-9.013 MWh`). Sunucuya kopyalanırken önce sunucudaki dosyanın `.bak` yedeği alınmalı.
3. **İşletme Ekranından Elle Gözden Geçirilecekler:**
   * Fuat `16 Mayıs 2026 (06:00–17:00)` `12` satır (hayalet kayıp sıfırlandı, gerçek değerler İşletme ekranından girilecek),
   * Yeni denetim bandının yakaladığı `13` enerji toplamı aşımı (`Kıyıköy 4 May`, `Pelit 16 May`, `Saros 3 Eki`, `Fuat 1 May` vb.) ve `Mut 16 Mar` / `Pelit 22 Eyl` çakışmaları.
