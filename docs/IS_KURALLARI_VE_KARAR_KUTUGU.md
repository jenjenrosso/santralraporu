# Santral Raporu — İş Kuralları ve Karar Kütüğü

> **Amaç:** Projedeki tüm hesaplama, veri sınıflandırma, doğrulama ve mimari kararların tek resmi kaynağıdır. Yeni bir kural eklendiğinde veya mevcut bir kural değiştiğinde bu dosya aynı turda güncellenir.
>
> **Son Güncelleme:** 14.12.2026 | **Kapsam:** `master` (`2685f1f` + son cila itibarıyla tüm aktif kurallar)

---

## 1. Temel Hesaplama ve Veri İlkeleri

| # | Kural | Net Açıklama & Gerekçe | Kod / Kilit |
|---|---|---|---|
| **1.1** | **Hibrit Utility Emre Amadelik** | Teknik değil **Utility Emre Amadelik** hesaplanır. Yalnızca gerçek dış şebeke / TEİAŞ / YAT talimatları düşülür; yarasa, kuş göçü, hava/çevre ve tüm türbin duruşları hesaba yansır. Türbin sayacı (`Run/Alarm Hours`) güvenilirse sayaçtan, değilse Event Log'dan (`Down_Hours`, YAT hariç) hesaplanır; filo toplamında **türbin-saat ağırlıklı ortalama** alınır. | `services/kpi_engine.py`, `domain/enums.py` |
| **1.2** | **Enerji Bilançosu & Çakışma Önceliği** | Ana kapanma: `Possible Power = Brüt Üretim + Toplam Kayıp − Overperformance` *(Overperformance > %15 ise güç eğrisi uyarısı)*. **Öncelik:** Bir türbinin kendi arızası/bakımı/majörü varsa, aynı saatte santralde YAT olsa bile kayıp **Arıza** kovasına yazılır; yalnızca kendi arızası olmayan türbinlerin kaybı **YAT** kovasına girer. | `loaders/daily_summary_builder.py`, `services/kpi_engine.py` |
| **1.3** | **IEC 61400-12-1 Hava Yoğunluğu** | Varsayılan mod **IEC yoğunluk düzeltmeli**dir (`1,225 kg/m³` referansına normalize edilmiş rüzgâr hızı). Kısıt bayrakları sıcak/yüksek rakımda sahte kısıntı üretmemesi için `Theo_kW_IEC` üzerinden değerlendirilir. | `loaders/daily_summary_builder.py` |
| **1.4** | **Eksik Güç / `Gap_Filled` Koruması** | Aktif gücü ham `NaN` veya `Gap_Filled = True` olan ve aynı zamanda Event Log / YAT kapsamında da bulunmayan dilimler *"performans kaybı"* sayılmaz (`Theo_kW`, `Theo_kW_IEC` ve kayıplar sıfırlanır) — telemetri kopukluğu sahte düşük performans üretmez. | `loaders/daily_summary_builder.py` |
| **1.5** | **Ham OEM `Lost kWh` Yasağı** | Hiçbir KPI, grafik, tablo veya raporda ham SCADA/OEM `Lost kWh` kullanılmaz. Yalnızca fizik tabanlı `Calculated Lost kWh (IEC / Standart / Selected)` ve `Down_Loss_MWh_IEC / Standart` kullanılır. | `services/kpi_engine.py`, `GEMINI.md` |
| **1.6** | **Kod ve Canlı Veri Ayrımı** | **Kod akışı:** `Lokal → GitHub → Sunucu` (`guncelle_ve_yeniden_baslat.bat` her çalışmada `git reset --hard origin/master` yapar). **Canlı veri (`data/`):** Tek kaynak **Sunucu**dur, asla Git'e pushlanmaz (güvenlik + canlı girişleri ezme riski + 3,6 GB boyut). | `.gitignore`, `scripts/guncelle_ve_yeniden_baslat.bat` |
| **1.7** | **Golden Kilit Koruması** | Bandırma Ağustos 2026 referans KPI değerleri kilitlidir. Kullanıcı onayı olmadan kilit değerler değiştirilemez. | `tests/test_kpi_golden_lock.py` |

---

## 2. YAT ve Kısıntı (Curtailment) Kuralları

### 2.1 Tek Kaynak ve Giriş Noktası *(Aktif — `6291e33`, `44a6d33`)*
* **Kural:** YAT / kısıntı verisinin tek kaynağı `data/ortak/curtailment_intervals.parquet`, tek giriş/düzenleme ekranı `İşletme → Talimat Girişleri`dir (2 sekmeli yapı: Yeni Ekle / Kayıtlı Talimatlar & Düzenle).
* **Neden:** Excel ile kod bağı tamamen kesildi (`build_yat_parquet.py` ve yenileme butonları kaldırıldı). Eski yerel Excel `30.08.2026`'da biterken canlı parquet `07.12.2026`'ya kadar dolu olduğu için yenileme butonu veri silme riski taşıyordu.

### 2.2 Resmi Saatlik Talimat Kaybı Formülü *(Aktif)*
* **YAT Talimatı:** `Hedef = max(0, KGÜP − YAT)` → `Possible < Hedef` ise `0`, değilse `(Possible − Hedef) × Süre`.
* **Enerji Ticareti / Curtailment / Derate:** `Possible < Sınır` veya `Possible < OSOS` ise `0`, değilse `(Possible − Sınır) × Süre`.
* **YAL Talimatı ve Talimatsız Sapma (`Possible − OSOS`):** Her zaman **`0,0 MWh`** (talimatsız sapma talimat kaybı sayılmaz).
* **Kod:** `services/curtailment_service.py::calculate_curtailment_loss_exact`

### 2.3 KGÜP Satır Filtresi *(Aktif — `95c6046`)*
* **Kural:** `talimat_turu` alanında `"Talimat Yok"` yazsa bile satırda KGÜP / YAT / curtailment ifadesi veya `saatlik_kayip_mwh > 0` varsa aktif kısıntı olarak korunur; yalnızca gerçekten boş/sıfır satırlar elenir.
* **Neden:** Aksi hâlde ~3.030 gerçek KGÜP kısıntı satırı (~40.860 MWh) gözden kaçıyordu.
* **Kod:** `loaders/metadata_loader.py::is_active_curtailment_row_mask`

### 2.4 Etiketsiz Filo PPC Kısıntı Tespiti *(Aktif — `95c6046`, `7a30922`)*
* **Kural:** Talimat kaydı unutulmuş günlerde, aşağıdaki **4 fiziksel şart** birlikte sağlanıyorsa dilim otomatik dış kısıntı (`Inferred_Curtail_MWh_*`) sayılır:
  1. Güç limiti etkin (`ActivePowerLimit_kW` üretimi gerçekten kısıtlıyor),
  2. Filo eşzamanlılığı `≥ %70` türbin,
  3. Sabit tavan / düşük dağılım (IQR) veya derate durumu imzası,
  4. En az `2` ardışık 10 dk dilim süreklilik.
* **Sınır:** `Inferred_Curtail_MWh_*` yalnızca resmi kayıt dışı dilimleri sayar (`& ~in_curt`, çift sayım yok) ve duruş/emre amadelik kovasını bozmaz.
* **Saha Kanıtı:** Koru `20 Mart 2026` (~904 MWh) ve `4 Mayıs 2026` (~177 MWh) unutulmuş talimat günleri Dahili Derate'ten YAT'a taşındı; normal günlerde yanlış pozitif `0`.
* **Kod:** `calculators/unlabeled_curtailment.py` | **Test:** `tests/test_unlabeled_curtailment.py`

### 2.5 Kesin Harici Kısıntı Event Logları *(Aktif — `51ba1a9`, `7ffaff4`)*
Aşağıdaki SCADA olay logları **kesin YAT / dış kısıntı** olarak sınıflanır (`is_yat_dispatch_event_mask = True`):
1. **Doğrudan YAT Kategorileri (`YAT_EXPLICIT_CATEGORIES`):** GE / Siemens / Nordex'in açık TEİAŞ/YAT sınıfları (`"Demand / Harici Kısıtlama (TEİAŞ/YAT)"`, `"TEİAŞ Kaynaklı Duruşlar (YAT Talimatı)"`, `"TEİAŞ Kaynaklı Duruşlar"`).
2. **`Utility` / `Grid / Utility` Kategorisi (Metin Filtreli):** **`Utility` kategorisinin tamamı YAT değildir.** Yalnızca metninde `Pause over RCS`, `Remote Pow=0`, `ExternalCutOut`, `YAT`, `Curtailment`, `TEİAŞ` vb. geçenler YAT sayılır; **`Grid volt above stop lim`, `High voltage`, `Frequency error`** gibi gerçek şebeke arızaları **Arıza (`Down_Loss`)** kovasında kalır.
3. **`Owner` + `Remote Pow=0` veya `Pause over RCS ... Utility`:** Yalnızca metinde `utility` geçen veya `remote pow=0` olan kayıtlar. *(`Pause over RCS 13 / 2 / __` koşulsuz YAT sayılmaz — Bandırma `WTG29`, Harmanlık `WTG12` tekil duruşları ve Kıyıköy kuş duruşlarında da kullanıldığı doğrulandı.)*
4. **`FCIF WTG ExternalCutOut`:** Bakım / majör kategorisinde olmamak şartıyla.
5. **Gamesa `State | Stop due to Active-Frequency Regulator`:** %100 YAT/PPC kaynaklıdır *(Kıyıköy `2.325` satırın `0`'ı kuş duruşuyla çakışıyor; enerjisinin `%95,4`'ü doğrudan YAT saatlerinin içinde)*.
6. **Gamesa `State | Stop by OPC` — BİLEREK HARİÇ:** Kıyıköy 2026 Kuş Gözlem Excel'iyle saniyesine kadar çaprazlandı (`%67,6`'sı tutanaklı kuş duruşu). Yalnızca resmi YAT zaman penceresine denk gelenler (`in_curt`) zaman penceresi üzerinden YAT sayılır.
* **Kod:** `domain/enums.py::is_yat_dispatch_event_mask` | **Test:** `tests/test_downtime_loss_parity.py`

### 2.6 YAT Sayfasında Çift-Düşümsüz Majör + Normal Arıza Uzlaştırması *(Aktif — `9ad06c0`, `7f2f423`)*
* **Kural:** YAT saatinde aktif majör hasar veya normal arıza/bakım nedeniyle zaten duruk olan türbinlerin payı brüt YAT kaybından düşülerek **Net (Tam)** kayıp hesaplanır.
* **Koruma Kuralları:**
  * Çift düşüm yok: Aynı türbin hem majör hem normal arızadaysa majör süresi normal arızadan çıkarılır (`_subtract_intervals_ns`).
  * Kendini silme yok: YAT logları, `≤ 60 sn` mikro olaylar, `manual stop`, `bat shield` ve belirsiz metinler düşüme girmez.
  * Gerçek kesişim: YAT saatinden önce başlayıp o saate sarkan arızalar da yakalanır.
  * Fiziksel tavan: `Majör Düşüm + Arıza Düşüm ≤ Brüt Kayıp`, `Net ≥ 0`.
* **Kod:** `services/curtailment_major_reconciler.py` | **Test:** `tests/test_curtailment_major_reconciler.py`

### 2.7 YAT Giriş Doğrulama ve Tutarsızlık Kalkanı *(Aktif — `a81fec7`, `20f5dc5`)*
Tüm ekleme, düzenleme ve `+1 saat` kopyalama işlemleri tek merkezden (`validate_curtailment_entry`) geçer:
* **Sert Engeller (Kaydı durdurur):**
  1. Süre `≤ 0` veya `> 1 saat` (60 dk).
  2. Aynı santralde zaman çakışması (`existing_start < new_end` ve `existing_end > new_start`; Türkçe büyük `İ/I` normalizasyonlu, düzenlemede satırın kendisi hariç).
  3. Kurulu güç tavanı aşımı *(kurulu gücü bilinen rüzgâr santralleri, HES hariç)*: `Saatlik Kayıp > Kurulu Güç × Süre × 1,05` *(Fuat `761 MWh` kW/MW hatası)*.
  4. **Fiziksel enerji toplamı aşımı** *(rüzgâr santralleri, HES hariç)*: `OSOS + Saatlik Kayıp > Kurulu Güç × Süre × 1,15` *(Bandırma `2 Mayıs 17:00`: `73,2 + 78,7 = 151,9 > 90 MW` vakasından doğdu; geçmişte 13 gizli hatayı daha yakaladı)*.
* **Yumuşak Uyarılar (Sarı uyarı, engellemez):**
  * Form girişinde **HES dahil tüm santrallerde** `Possible Power < OSOS × 0,98`; rüzgâr santrallerinde ek olarak `Possible / OSOS > Kurulu Güç × 1,05`.
  * Liste sekmesi denetim bandında (`audit_curtailment_dataframe`) normal `%2–4` SCADA↔OSOS farkları gürültü üretmez; yalnızca ciddi sapmalar (`Possible < OSOS × 0,80` ve fark `≥ 2 MWh`) veya kayıplı satırlarda `Possible < OSOS × 0,95` uyarılır.
* **Kod:** `services/curtailment_service.py` | **Test:** `tests/test_curtailment_service.py`

---

## 3. Çevresel Duruş ve Şalt Kesintisi Kuralları

### 3.1 Yarasa Koruması (`Yarasa Koruması (Bat Shield)`) *(Aktif — `29bfe1c`)*
* **Kural:** Aşağıdaki iki kesin SCADA logu `Arıza ve Duruş Analizi` (pasta grafik + Gantt) kırılımında tek kategori altında birleştirilir:
  1. **Gamesa (`WTG01–14`):** `WTG paused by Bat Shield` *(Kıyıköy 2026: `33.572` satır, `839,2 MWh`, gece `18:00–06:00`)*.
  2. **Vestas (`WTG15–34`):** `SWDS Low Wind` *(Kıyıköy 2026: `2.534` satır, `937,7 MWh`, `%99,96` gece `18:00–06:00`, rüzgâr `0,2–5,4 m/s`)*.
* **Kesin Sınır:** `SWDS High Wind` (Fuat yüksek rüzgâr / sektör yönetimi, `3.397 MWh`, 24 saat) ve `UPS Battery` / `HubSafetySystem Batt` logları **asla** Yarasa Koruması sayılmaz.
* **Utility İlkesi:** `is_yat_dispatch_event_mask = False` kalır; Utility Emre Amadelik ve toplam duruşlara aynen dahildir.
* **Kod:** `domain/enums.py::is_bat_shield_event_mask` | **Test:** `tests/test_environmental_categories.py`

### 3.2 Manuel Kuş Göçü Duruşu (`Kuş Göçü Duruşu`) *(Aktif — `29bfe1c`, `983be5a`)*
* **Kural:** Kıyıköy gibi karma OEM sahada şu şartların tamamı birlikte sağlanırsa olay `Kuş Göçü Duruşu` olarak etiketlenir:
  1. Yalnızca tam duruş logları: Gamesa `Stop by OPC` ve Vestas `Pause over RCS 13`.
  2. Göç ayları (`Mart–Mayıs`, `Ağustos–Ekim`), gündüz (`07:00–19:00`), kısa süre (`0 < süre ≤ 120 dk`).
  3. Çapraz-OEM eşzamanlılık: `±120 sn` penceresinde en az `3` Gamesa + `3` Vestas birlikte başlamış (`O(N log N)` vektörel `searchsorted`).
  4. **SCADA Tam-Duruş Doğrulaması (`df_scada` varsa):** Kuş duruşunda türbin kısıtlı çalışmaz, tamamen durur.
     * Uzun duruşlarda (`≥ 12 dk`): yalnızca tam iç 10 dk dilimlerde (`[s + 600s, e]`, kenar geçiş dilimleri hariç) güç hiç `≤ 50 kW`'a inmemişse veto edilir.
     * Kısa geçişlerde (`< 10 dk`): olayın kendi geçiş dilimine değil (`3600→0` ortalama tuzağı!), önceki ve sonraki komşu 10 dk dilimlere bakılır; ikisinde de sürekli kısmi güç limiti (`50 < lim < 3000`) varsa ve olayda güç `> 50 kW` kaldıysa veto edilir (`26 Nisan` / `20 Mayıs` vakaları).
     * Veto sonrası çapraz-OEM re-sync tekrar uygulanır (Vestas'ı elenen yetim Gamesa satırları da elenir).
* **Saha Kanıtı:** Canlı Kıyıköy verisinde 2026 Kuş Gözlem Excel'ine karşı **`441 / 441` (`%100,0` doğruluk, `0` yanlış pozitif, `144,2 MWh`)**. Tek türbinlik (`T30` vb.) duruşlar bu kurala girmez; Utility Emre Amadelik hesabından çıkarılmaz.
* **Kod:** `domain/enums.py::is_bird_migration_event_mask` | **Test:** `tests/test_environmental_categories.py`

### 3.3 Tüm Saha Şalt Kesintisi Uyarı Kuralı *(Aktif — `2685f1f` + geri-al cilası)*
* **Fiziksel İmza:** Şebeke enerjisi varken duran türbinler iç tüketimden dolayı **`-10` ile `-25 kW`** çeker. Tüm sahada şalt enerjisi kesildiğinde:
  1. Filonun `≥ %85`'i `ActivePower_kW == 0,0` veya `NaN` (veya eksik türbin),
  2. Toplam saha gücü `|ΣP| ≤ 5 kW`,
  3. Filonun `≥ %50`'sinde telemetri kesik (`ActivePower_kW NaN` / `WindSpeed_ms NaN` / `Gap_Filled = True`),
  4. Kesintisiz süre `≥ 30 dk` (`≥ 3` dilim, ardışık boşluk toleransı `≤ 20 dk`).
* **Gürültü Koruması:** Ayın son günü `00:00–00:10` → sonraki ayın 1'i `00:00` (`23,5–24,5 sa`) aylık export boşlukları (Saros vakası) elenir.
* **Kalıcı Olmama Kuralı:** `İşletme → Şalt Arıza, Bakım ve Duruş Listesi` sayfasındaki uyarı, kayıt girilince (`±2 sa` kesişim) **otomatik kapanır**; şalt kesintisi değilse kullanıcı **"Şalt Kesintisi Değil (Kapat)"** ile kalıcı kapatır (`substation_outages.db::substation_alert_dismissals`). Bekleyen `0` olsa bile kapatılan kayıt varsa alttaki **"🗂️ Kapatılan Uyarılar (↩️ Geri Al)"** panelinden geri alınabilir.
* **Kod:** `services/substation_alert_service.py`, `repositories/substation_outage_repo.py`, `views_isletme/11_Salt_Ariza_Bakim.py` | **Test:** `tests/test_substation_alerts.py`

---

## 4. Güç Eğrisi (Power Curve) Kırılma ve Öncesi / Sonrası Karşılaştırma Kuralları

### 4.1 Bozulma & İyileşme Tarihi Tespiti (Change-Point Analysis) *(Aktif)*
* **Referans:** IEC 61400-12-1 hava yoğunluğu düzeltmeli **Garanti Güç Eğrisi** (`PowerCurveMaster.xlsx`).
* **Veri Filtresi:** Yalnızca saf normal çalışma dilimleri (`Is_Pure_Normal == True`), `3,0 ≤ rüzgâr ≤ 25,0 m/s`, günlük en az `12` dilim ve `≥ 5,0 MWh` teorik üretim.
* **Formül (Enerji-Ağırlıklı Günlük Net Sapma):**
  $$\text{Günlük Net Sapma (\%)} = \frac{\sum P_{\text{fiili}} - \sum P_{\text{garanti}}}{\sum P_{\text{garanti}}} \times 100 \quad (\text{uç gürültü sınırı: } [-40\%, +40\%])$$
* **Kırılma Tespiti:** Binary Segmentation + Welch t-testi (`min_segment_days`, `min_delta_pct`, `t ≥ 3,0`).
* **Kod:** `services/pc_changepoint_service.py`

### 4.2 Müdahale Öncesi / Sonrası Power Curve Karşılaştırması *(Aktif — IEC 61400-12-1 Elma-Elma)*
* **Referans:** Hem **Öncesi Sapma** hem **Sonrası Sapma**, türbinin **Garanti Güç Eğrisine** (`PC25` vb., IEC yoğunluk düzeltmeli) göre hesaplanır (`P > 0`, `run ≥ 599 sn`, `Is_Pure_Normal == True`, YAT hariç, `0,5 m/s` bin, bin başına `N ≥ 10`).
* **Enerji-Ağırlıklı Sapma & Ortak Bin Kıyaslaması (`calculators/power_curve_comparison.py`):**
  1. **Enerji-ağırlıklı sapma (Cut-in Koruması):**
     $$\text{Sapma (\%)} = \frac{\sum_i (P_i - P_{\text{garanti},i}) \cdot w_i}{\sum_i P_{\text{garanti},i} \cdot w_i} \times 100$$
     Eski kayıt-sayısı (`count`) ağırlıklı yüzde oranı ortalaması kaldırılmıştır (Pelit WTG01 `3,0 m/s` `19 kW` vs `77 kW` = `+305%` vakasının sahte `+22,73%` üretmesini bitirir; Change-Point ekranıyla birebir fiziksel tutarlılık sağlar).
  2. **Ortak bin & ortak rüzgâr ağırlığı:** Her iki dönemde de `N ≥ 10` ve `P_garanti > 0` olan **ortak rüzgâr binleri** seçilir; her iki dönem aynı birleşik ağırlıkla (`w_i = N_öncesi,i + N_sonrası,i`) değerlendirilir. Böylece `Net İyileşme (puan) = Sonrası Sapma − Öncesi Sapma` elma-elma hesaplanır. Ortak bin yoksa Net İyileşme `NaN` döner (ekstrapolasyon yasaktır).
  3. **Şeffaf Kapsam Notu:** Bir dönemde görülüp diğerinde görülmeyen rüzgâr binleri (örn. `11,5–16,0 m/s`) kıyasa katılmaz; kullanıcıya *"Ortak Rüzgâr Kapsamı"* bilgi bandında ve detay tablonun `Kıyaslama` sütununda açıkça gösterilir.
  4. **Muhafazakâr Aylık Kazanç (`720 sa/ay`):** Ortak binlerdeki `ΔP_i = P_sonrası,i − P_öncesi,i` değerleri, Öncesi döneminin **tüm geçerli binlerindeki** toplam kayıt sayısına bölünen frekansla (`freq_i = N_öncesi,i / ΣN_tüm_öncesi`) çarpılır; Sonrası'nda görülmemiş binlerde `ΔP = 0` kabul edilir (şişirme yapılmaz).
* **Kod:** `calculators/power_curve_comparison.py`, `views/components/tab_before_after_pc.py`, `services/before_after_card_renderer.py` | **Test:** `tests/test_power_curve_comparison.py`

### 4.3 Türbin Meta Verisi (Rakım / Referans Yoğunluk / Rotor Çapı) Çözümleme Kuralı *(Aktif)*
* **Sorun Kaynağı:** `data/ortak/turbine_metadata.json` içinde `9 - Saros WPP` (`27` türbin) ve `10 - Pelit WPP` (`14` türbin) anahtarları seri numarasıyla (`53197363`, `designation: "T01"`) kayıtlıdır; SCADA verisinde ise `WTG01..WTGxx` kullanılır. Doğrudan `plant_meta.get(turbine)` çağrısı bu iki santralde `0` eşleşme döndürüp sessizce `550 m / 1,225 kg/m³` yedeğine düşer *(Pelit gerçek rakımı `2.268–2.423 m`, `ρ_ref = 0,975 kg/m³`; Saros `642–710 m`, `ρ_ref = 1,15 kg/m³`)*.
* **Zorunlu Sözleşme (SSOT):** Türbin meta verisi okuyan tüm ekran, rapor ve hesap modülleri doğrudan sözlük `.get()` yerine merkezi `loaders.metadata_loader.resolve_turbine_meta(plant_meta, turbine_id)` fonksiyonunu kullanmak zorundadır.
* **Şeffaflık:** Power Curve ve Öncesi/Sonrası IEC başlıkları yalnızca rakımı değil referans yoğunluğu da (`Toplam Rakım: X m · Referans Yoğunluk: Y kg/m³`) gösterir.
* **Test Kilidi:** `tests/test_turbine_meta_resolution.py`

---

## 5. UI, Grafik ve Yetki Sözleşmeleri

| Alan | Kural | Commit |
|---|---|---|
| **Plotly Pasta Grafiği** | `go.Pie` içinde 2B `customdata[i]` kullanımı **yasaktır** (Plotly.js `NaN` basar). Her zaman 1B `hovertext` + `%{hovertext}` kullanılır. | `df02890`, `0829e2c` |
| **Tarih Filtresi SSOT** | Sayfa içinde mükerrer `st.date_input` konmaz; tüm analiz sayfaları sol menüdeki global filtreden (`resolve_global_date_range`) beslenir. | `728a62f` |
| **Tahmin Yetkisi** | `ALL_MODULES['forecast']['pages']` listesi `FORECAST_VIEW_MAP` gerçek sayfa adlarıyla birebir eşleşir; eski jenerik izinler otomatik normalize edilir. | `9230118` |
| **PTF & İleri Mühendislik** | Şef Teknisyen kendi sahasında PTF görebilir; PTF güncelleme yalnız Owner + Yönetim'dedir. İleri Mühendislik paneli Owner kapılıdır. | `5e65280`, `2238f57` |
| **İşletme Sekme & State** | Kayıt ekranlarında 2 sekme (`Yeni Ekle` / `Kayıtlı & Düzenle`), santral bazlı tablo anahtarı (`..._{secili_santral}`) ve satır seçiminden bağımsız onay/uyarı bandı kullanılır. | `44a6d33`, `a81fec7` |

---

## 6. Açık Saha ve Veri Takip Notları

1. **Kıyıköy Vestas Ağustos Bat Shield:** 2026 Ağustos'ta Gamesa'da `8.096` Bat Shield kaydı varken Vestas'ta `SWDS Low Wind = 0` çıktı; saha teyidi alındı (Vestas Ağustos parametresini girmeyi unutmuş).
2. **Temizlenen `curtailment_intervals.parquet` Sunucu Eşitlemesi:** Lokaldeki dosyada `164` hayalet satır + Fuat `16 Mayıs` (`5.430 MWh`) + Bandırma `2 Mayıs 17:00–17:59` (`78,74 MWh`) temizlendi (`7.633 → 7.468` satır, `-9.013 MWh`). Sunucuya kopyalanırken önce sunucudaki dosyanın `.bak` yedeği alınmalı.
3. **İşletme Ekranından Elle Gözden Geçirilecekler:**
   * Fuat `16 Mayıs 2026 (06:00–17:00)` `12` satır (hayalet kayıp sıfırlandı, gerçek değerler İşletme ekranından girilecek),
   * Yeni denetim bandının yakaladığı `13` enerji toplamı aşımı (`Kıyıköy 4 May`, `Pelit 16 May`, `Saros 3 Eki`, `Fuat 1 May` vb.) ve `Mut 16 Mar` / `Pelit 22 Eyl` çakışmaları.
