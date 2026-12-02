# Uygulama Denetim Raporu — Santral_Raporu_Temiz

**Tarih:** 2 Aralık 2026
**Kapsam:** Veri yükleme · veri standardizasyonu · hesaplama · önbellek · arayüz/işleyiş · güvenlik · test
**Yöntem:** Statik analiz (`pyflakes`, `vulture`, `radon`, `pylint duplicate-code`, özel AST import grafiği) + **gerçek veriyle doğrulama** (parquet üzerinde yeniden hesaplama, golden-lock karşılaştırması)

> Önceki rapor: `KOD_TARAMA_RAPORU_2026-12-02.md` (ölü kod + spagetti envanteri).
> Bu rapor onu tekrarlamaz; **sistem ve işleyiş** bulgularına odaklanır.

---

## 0. Yönetici Özeti

| Alan | Durum | En kritik bulgu |
| :--- | :--- | :--- |
| Hesaplama çekirdeği | 🟡 Sağlam ama kırılgan girdi | Kolon adı heuristiği tek hata ile tüm KPI'ları çökertti |
| Veri yükleme | 🟡 İyi tasarlanmış, eksik koruma | Atomik yazım + kapsam doğrulaması var; **şema değişimi önbelleği geçersiz kılmıyor** |
| Veri standardizasyonu | 🔴 İki paralel dünya | Kanonik kolonlar var ama 11 dosya hâlâ ham OEM adlarıyla çalışıyor |
| Önbellek yaşam döngüsü | 🔴 En zayıf halka | Geçerlilik **yalnızca dosya tarihi**; kod/şema değişimi algılanmıyor |
| Arayüz | 🔴 Yüksek borç | 1.298 `session_state`, 155 `rerun`, çift yazılmış sekmeler |
| Kod hijyeni | 🟡 Ölçülebilir borç | 552 kullanılmayan import, 19 tanımsız isim, ~2.400 satır ölü kod |
| Test | 🟡 Az ama işe yaradı | 12 dosya / 51 test; **golden lock bug'ı yakaladı**, kapsam dar |

**En önemli ders:** Ekrandaki "değerler tamamen bozulmuş" sorunu bir hesaplama hatası değil, **değişen veri şemasına karşı korumasız kolon tespiti + bayat önbelleğin fark edilmemesi** sorunuydu. Aşağıdaki önerilerin çoğu bu iki kökü kalıcı olarak kapatmaya yönelik.

---

## 1. Çözülen Kritik Hata (kayıt altına alındı)

**Belirti:** Bandırma'da Possible Power 5,4 MWh, Overperformance 226.713,5 MWh, tüm kayıp kovaları ~0.

**Kök neden:** `daily_summary_builder` rüzgar kolonunu `next(...)` ile **kolon sırasına bağımlı** seçiyor; hariç tutma listesinde `std` yok. 8 Ekim'deki `wideclean` temizliği ham `Ambient WindSpeed Avg.` kolonunu kaldırınca seçim `Ambient WindSpeed StdDev`'e (rüzgar hızının standart sapması) kaydı.

**Zincir:** `Theo≈0` → `Overperf = Üretim` → kayıplar 0 → `kpi_engine.py:385` kırpması gerçek 3.552 MWh majör kaybı 1,2'ye indirdi.

**Yapılan:** `loaders/column_resolver.py` içine kanonik `resolve_wind_speed_col()` eklendi; `daily_summary_builder` (2 yer) ve `calculators/imputation.py` buna bağlandı. Bandırma + Harmanlık özetleri yeniden üretildi, yedekler `backups/pre_windfix_*`.

**Doğrulama (bağımsız, üç kanaldan):**
| Kanıt | Sonuç |
| :--- | :--- |
| OEM sayacı | Hesaplanan 243.777 MWh vs OEM 249.122 MWh → sapma **%2,15** |
| Golden lock (30.11.2026 referansı) | `Theo_MWh` 0,1 → **32.981,2** ve `Overperf_MWh` 31.720,1 → **1.012,9**: kilit değerleriyle **birebir** |
| Üretim / duruş / CF | 226.269,0 MWh, 11.500 sa, %35,10 → **değişmedi** (yalnızca teorik taraf düzeldi) |

**Açık iş:** Harmanlık'ta OEM sayacı yok (`OEM_Poss_MWh=0`); overperf %10,5 ve kısıntı-hariç kayıp −%1,78. Rüzgar kolonu artık doğru, ancak **güç eğrisi ataması** ayrıca incelenmeli. Sabunlama yapılmadı, olduğu gibi raporlanıyor.

---

## 2. Önbellek ve Veri Yaşam Döngüsü — EN ÖNCELİKLİ MİMARİ SORUN

### Bulgu 2.1 — Kod değişimi önbelleği geçersiz kılmıyor

`loaders/daily_summary_builder.py:get_or_load_daily_summary` geçerliliği yalnızca şuna bakarak karar veriyor:

```python
cache_mtime >= max(dep_mtime)   # sadece dosya değiştirme tarihleri
```

Oysa aynı fonksiyon `daily_build_provenance()` ile `code_hash`, `pc_map_hash`, `curves_hash`, `meta_hash` **üretip diske yazıyor ama okurken hiç karşılaştırmıyor.**

**Sonuç:** Dünkü hata düzeltmesi gibi her kod değişikliğinde eski (yanlış) özet, veri dosyaları güncel olduğu sürece **sonsuza kadar ekranda kalır**. Elle silmek/yeniden üretmek zorundasın — kullanıcı bunu bilemez.

**Öneri (P0, ~30 satır):**
- Okuma sırasında `provenance.json` içindeki `code_hash`'i güncel `build_daily_summary` kaynağıyla karşılaştır; farklıysa yeniden üret.
- Hash'e **bağımlı modülleri de dahil et**: `build_daily_summary` + `resolve_wind_speed_col` + `calculators/imputation.py`. Aksi halde yardımcı fonksiyondaki düzeltme yine yakalanmaz (bu hatada olduğu gibi).
- Hash'e **girdi şeması parmak izi** ekle: `scada.parquet` kolon listesi + satır sayısı. `wideclean` gibi kolon kaldırma işlemleri otomatik yeniden üretim tetiklesin.

### Bulgu 2.2 — Bozuk değerler ekranda sessizce gösteriliyor

`views/yonetici_ozeti/overview_widgets.py:334`:
```python
val_poss = metrics['total_possible_mwh'] if metrics.get('total_possible_mwh', 0.0) > 0 else (...)
```
Theo 5,4 MWh gibi **saçma ama sıfır olmayan** bir değer geldiğinde OEM yedeğine düşülmüyor; kart bozuk sayıyı basıyor.

**Öneri (P0):** KPI katmanına **fizik tutarlılık bekçisi** ekle, değer yerine uyarı bas:
- `Theo < 0.5 × Prod` → "teorik potansiyel üretimden küçük, hesap bozuk"
- `|Theo − OEM_Poss| / OEM_Poss > %5` (OEM varsa) → "hesaplanan potansiyel OEM sayacından sapıyor"
- `Overperf > 0.15 × Theo` → "referans eğri doğrulaması gerekli"
- Enerji bilançosu: `Theo − (Prod + Kayıp − Overperf) ≠ Internal_Cons` ise kırmızı uyarı.

Bu dört kontrol, dünkü bozukluğu **ilk gün** yakalardı.

### Bulgu 2.3 — Aynı verinin üç bayat kopyası

`data/santraller/2 - Bandirma WPP/` altında:
| Dosya | Tarih | Boyut |
| :--- | :--- | ---: |
| `imputed.parquet` | **10.09.2026** | 45,4 MB |
| `imputed_no_density.parquet` | 22.10.2026 | 50,5 MB |
| `imputed_with_density.parquet` | 22.10.2026 | 52,7 MB |

Hangisinin kanonik olduğu kodda isim dışında belirtilmemiş; `imputed.parquet` 3 ay bayat. Ayrıca `daily_summary_rng*.parquet` aralık önbellekleri ayrı yaşam döngüsüne sahip (dünkü hatada onlar da bozuktu).

**Öneri (P1):** Tek dosya + içinde `density_mode` ve `built_at`/`provenance` metadata'sı. Eski varyantları arşive taşı. Aralık önbelleklerini ana özetle **aynı provenance damgasına** bağla.

### Bulgu 2.4 — Veri klasörü yedek çöplüğüne dönüşmüş

`data/` toplam **1,36 GB**, bunun **0,57 GB'ı (%42)** `backups/`, `*.bak*`, `_yedekler/` içinde. `data/ortak/arastirma/` altında araştırma parçaları, `data/ortak/_yedekler/` altında santral scada kopyaları duruyor.

**Öneri (P1):** Yedekleri `data/` dışına (`archive/backups/YYYY-MM/`) taşı, 30 günden eski olanları sıkıştır. Üretim veri dizininde yalnızca canlı dosyalar kalsın — hem yedekleme hem disk hem de "hangi dosya gerçek?" karmaşası çözülür.

---

## 3. Veri Standardizasyonu

### Bulgu 3.1 — Kanonik şema var ama zorunlu değil

`ingestion_service._coalesce_canonical_scada_columns()` kanonik kolonları (`ActivePower_kW`, `WindSpeed_ms`, `WindDir_deg`, `AmbientTemp_C`, `ActivePowerLimit_kW`) üretiyor. **Doğru mimari.** Ancak ham OEM adları hâlâ 11 dosyada canlı:

`calculators/aerodynamics.py`, `calculators/imputation.py`, `calculators/losses.py`, `loaders/column_resolver.py`, `processing/scada/vestas_multisheet.py`, `views_analysis/1_Performans_ve_Guc_Egrisi.py`, `views_analysis/5_Ruzgar_Analizi.py` + 4 script.

Her dosya kendi `next(c for c in cols if 'windspeed' in c.lower() ...)` varyantını yazıyor. Kimi `std` eliyor (`utils/column_resolver.py`, `services/major_downtime_service.py`), kimi elemiyor (`daily_summary_builder`, `imputation`, `forecast_service`, `forecast_realization`, `tab_rca`). **Aynı işin 6 farklı uygulaması = dünkü hatanın gerçek kaynağı.**

**Öneri (P0):**
1. **Tek çözümleyici**: Tüm rüzgar/güç/sıcaklık kolon tespiti `loaders/column_resolver.py`'deki fonksiyonlara bağlansın. Kalan 4 riskli nokta: `services/forecast_service.py` (3), `services/forecast_realization.py` (2), `views_forecast/3_Tahmin_ve_Gerceklesen_Dogrulama.py`, `views/components/tab_rca.py`.
2. **Şema doğrulamasını yükleme anında zorunlu kıl**: kanonik kolon yoksa veri **kabul edilmesin** veya açık uyarıyla işaretlensin; heuristik tahmine sessizce düşülmesin.
3. **`plant_registry.yaml`'daki `scada_format.wind_speed_col` alanını tek gerçek kaynak yap** — `test_plant_registry_unified.py` zaten bunu bekliyor; heuristik yalnızca tanımsız santraller için fallback kalsın.

### Bulgu 3.2 — Santral kapasitesi iki yerde sabit kodlu

`services/report_builder_service.py` ve `services/report_exporters.py` içinde **birebir aynı** `KNOWN_CAPACITIES_MW` sözlüğü (12 santral) ve aynı renk paleti. `config/plant_registry.yaml` zaten bu bilgiyi tutuyor.

**Öneri (P1):** Tek kaynaktan oku; sözlükleri sil. Aksi halde kapasite değişiminde rapor ile dashboard ayrışır.

### Bulgu 3.3 — OEM Possible Power her santralde yok

Harmanlık'ta `OEM_Poss_MWh = 0`. Bağımsız doğrulama kanalı santral bazında eksik.

**Öneri (P2):** Yükleme sırasında "OEM possible power var mı?" alanını `coverage`/veri sağlığı raporuna ekle; yoksa KPI ekranında "bağımsız doğrulama yok" ibaresi göster.

---

## 4. Veri Yükleme (Ingestion)

`services/ingestion_service.py` (824 satır) iyi yapılandırılmış: atomik parquet yazımı, türbin kapsam doğrulaması (`validate_turbine_scope`), gap doldurma, çift yönlü kayıp hesabı, önbellek geçersizleştirme (`invalidate_plant_daily_caches`), ön-üretim (`prebuild_plant_summaries`).

### Bulgu 4.1 — Kolon kaldırma işlemi geriye dönük uyumluluk kontrolü yapmıyor

8 Ekim `wideclean` işlemi ham kolonu kaldırdı; hiçbir katman "bu kolonu kullanan hesaplar var" demedi.

**Öneri (P0):** Yükleme/temizleme sonrası **şema fark raporu** zorunlu olsun: kaldırılan kolonlar listelensin ve bunlara bağımlı hesaplar (`Theo`, `Possible Power`, `Overperf`, `Run_Hours`) için yeniden üretim tetiklensin.

### Bulgu 4.2 — Script'ler sabit yol içeriyor

12 sabit `C:\Users\...` yolu, 6 dosyada (`scripts/ingest_balabanli_*.py`, `ingest_fuat_and_opex.py`, `ingest_kiyikoy_gamesa_oct.py`, 1 test). Sunucuya taşındığında bu script'ler sessizce çalışmaz.

**Öneri (P1):** Tüm yollar `config/data_paths.py` üzerinden; script'lere `--plant` / `--root` parametresi.

### Bulgu 4.3 — İki depolama düzeni yan yana

`data/santraller/<santral>/scada.parquet` (santral başına tek dosya) ve `data/ortak/scada_bolumlu/plant_id=.../year=/month=` (partitioned) birlikte duruyor.

**Öneri (P2):** Tek düzene karar ver. 4 GB RAM hedefi ve DuckDB kullanımı göz önüne alındığında partitioned layout + `read_parquet(..., filters=)` daha doğru; tek dosya düzeni her sorguda tüm santrali okutuyor.

---

## 5. Kod Düzeltmeleri (öncelik sırasıyla)

### P0 — Gerçek hatalar (çalışma anında patlar)

| Yer | Sorun |
| :--- | :--- |
| `services/performance_pipeline.py:204, 273` | `st` kullanılıyor, `import streamlit` yok → `NameError` |
| `views/components/tab_data_editor.py:381, 386` | `lost_kwh_sum` tanımsız |
| `views/components/tab_data_editor.py:422` | `logger` tanımsız (hata yolunda ikinci hata) |
| `views/components/fault_notification/tab_pitch.py:138, 309` | `analysis_results`, `tot_p_loss` tanımsız |
| `views/components/fault_notification/tab_power_curve.py:168` | `all_turbines` tanımsız |
| `views/yonetici_ozeti/charts_and_tables.py:507` | `compute_hybrid_turbine_availability` tanımsız |
| `views_forecast/5_ERA5_Ruzgar_Sapma_Haritasi.py:534` | `m`, `u`, `v` tanımsız |
| `loaders/__init__.py` | UTF-8 BOM → `ast.parse` ve bazı araçlar dosyayı atlıyor |
| `requirements.txt` | `opencv-python-headless` satırı **bozuk ve mükerrer**: `o p e n c v - p y t h o n - h e a d l e s s` (harf aralarına boşluk girilmiş) |

> Bu hatalar `except Exception` ile yutulduğu için kullanıcıya "boş grafik" olarak yansıyor. 171 dosyada 709 `except Exception` var — önce bu 9 noktayı düzelt, sonra istisnaları daralt.

### P1 — Ölü kod ve tekrar (ayrıntı: önceki rapor)

- ~2.400 satır hiç kullanılmayan modül (`doc_audit_service.py` 796 satır, `oem_loss_engine.py` 632, `src/` paketi, `mos_calibrator.py`, `event_repo.py`, `query_engine.py`, `downtime_report_component.py`)
- `ui/components/` altında 8 render fonksiyonu hiç çağrılmıyor
- **Aynı ekran iki kez:** `tab_pitch` / `tab_power_curve` / `tab_yaw` hem `views/components/` hem `views/components/fault_notification/` altında, ikisi de canlı ve ayrışmış
- 552 kullanılmayan import, 110 kullanılmayan değişken → `ruff --select F401,F841 --fix`

### P2 — Karmaşıklık

93 F + 34 E sınıfı fonksiyon; zirve `tab_rca.render` (209), `dga_pdf_parser._extract_sample_from_pages` (149), `build_daily_summary` (147). 82 dosya 400 satır üstü.

**Öneri:** UI `render()` fonksiyonlarını `veri hazırlığı → hesap → grafik → tablo → export` adımlarına böl; hesap kısmını `services/`'e taşı ki Streamlit olmadan test edilebilsin.

---

## 6. Arayüz ve İşleyiş

### 6.1 State yönetimi — en büyük kullanıcı şikâyeti kaynağı

- **1.298 `st.session_state`** erişimi, 96 dosyada
- `navigation/sidebar_data_and_filters.py` tek başına **163** erişim
- **155 `st.rerun()`**, 57 dosyada; `admin_tabs.py` 15 kez

**Belirti olarak yaşadığın şeyler:** santral/tarih değişince eski özetin ekranda kalması, selectbox kayması, sekme sıfırlanması.

**Öneri (P1):**
- Filtre durumunu tek bir `FilterState` dataclass'ında topla; `session_state`'e doğrudan erişim yalnızca bu nesne üzerinden olsun.
- `st.rerun()` yerine widget `key` + `on_change` callback; zorunlu rerun'ları tek fonksiyonda topla.
- Orta vadede `YOL_HARITASI.md`'deki FastAPI + React geçişi bu sınıf hatanın kökünü kapatıyor — **ancak** çekirdekte hâlâ 8 dosya Streamlit import ediyor (`calculators/aerodynamics.py`, 4 `loaders`, 2 `processing/downtime`, `repositories/config_repository.py`). Geçişten önce bunlar `safe_cache_data` adaptörüne bağlanmalı, yoksa FastAPI çekirdeği import edemez.

### 6.2 Sekme sözleşmesi: `render(**kwargs)`

4+ sekme dosyasının ilk ~25 satırı birebir aynı `kwargs.get(...)` listesi. Yeni parametre eklenince tüm dosyalar elle güncelleniyor; unutulan `None` akıyor.

**Öneri (P1):** `TabContext` dataclass'ı + `render(ctx: TabContext)`. Tip kontrolü ve otomatik tamamlama kazanılır, 10 dosyadaki tekrar silinir.

### 6.3 Tarayıcı yükü

120 `go.Scatter` çağrısına karşılık yalnızca 59 örnekleme ifadesi var. `tab_rca.py` (17 scatter / 2 örnekleme), `6_Epias_Gerceklesen_Uretim.py` (11 / 0), `tab_yaw.py` (10 / 0), `tab_pitch.py` (5 / 0), `filo_tabs/tab_power_grid.py` (4 / 0) riskli.

**Öneri (P1):** `GEMINI.md`'deki kuralı koda çevir: merkezi `downsample_xy(df, max_points=1500)` yardımcısı ve çağrıldığında **ham nokta sayısını assert eden** test. Filo/grid görünümlerinde yalnızca 0,5 m/s binned ortalama.

### 6.4 Görsel tutarlılık

381 `unsafe_allow_html`, onlarca dosyada inline `<div style="...">` ile yazılmış kart/badge. `tab_perf_grid.py` ve `yonetici_ozeti/overview_widgets.py` arasında 195 satırlık aynı HTML bloğu var.

**Öneri (P2):** Kart/badge/KPI için tek bileşen (`render_metric_card` zaten var, her yer kullanmıyor) + CSS sınıfları `ui/styles` altında. Renkler `config` token'larından.

### 6.5 Hata görünürlüğü (işleyiş açısından en önemlisi)

Kullanıcı bozuk sayıyı haftalarca gördü çünkü sistem "hesapladı ama saçma" durumunu ayırt etmiyor.

**Öneri (P0):** Yönetici Özeti üstüne **veri sağlığı şeridi**: eksik telemetri gün sayısı, Theo/OEM sapması, bilanço kapanması, özetin üretim tarihi ve kod damgası. Kullanıcı "bu sayılar ne zaman, hangi kodla üretildi?" sorusunu ekrandan yanıtlayabilmeli.

---

## 7. Güvenlik ve Konfigürasyon

| Bulgu | Yer | Öneri |
| :--- | :--- | :--- |
| `verify=False` | `services/thermal_camera_service.py`, `scripts/thermal_camera_discovery.py` | Sertifika doğrulamasını kapatma; kurum CA'sını `truststore` ile ekle. Test dosyasındaki 5 kullanım bilinçli |
| `.env` | Repo kökünde mevcut, `.gitignore` kapsıyor ✓ | Sunucuda da aynı koruma; secrets rotasyonu |
| `default_admin_email`, `trial_recipients` sabit | `config/settings.py` | Kişisel veri/hesap kod içinde; `company.yaml`'a taşı |
| 20 Pydantic v2 deprecation uyarısı | `Field(..., env="X")` | Test edildi: env okuma **çalışıyor** (alan adından, case-insensitive). Yani hata değil ama Pydantic v3'te kırılacak → `validation_alias`'a geç veya `env=` parametresini kaldır |

---

## 8. Test ve Kalite Güvencesi

Mevcut: 12 dosya, 51 test → **49 geçti, 2 başarısız (ikisi de önceden var)**:
- `test_golden_energy_buckets`: `Down_Hours` 774,3 vs kilit 775,3. **Eski dosyada da aynı** (dünkü değişiklikten bağımsız). Ağustos verisi/event kapsamı 30 Kasım'dan sonra değişmiş; kilidi bilinçli güncellemek veya veri değişimini açıklamak gerekiyor.
- `test_archive_legacy_password_count_does_not_grow`: `archive/` klasörü bu kopyada yok → ortam farkı. Test `archive` yoksa `skip` vermeli.

**Öneriler:**
1. Yeni `tests/test_wind_speed_column_resolution.py` (8 test) eklendi ve geçiyor — bu deseni diğer kanonik kolonlara (`ActivePower_kW`, `AmbientTemp_C`, `ActivePowerLimit_kW`) genişlet.
2. **Enerji bilançosu testi** ekle: sentetik veri için `Theo = Prod + Kayıp − Overperf + Internal_Cons` her zaman kapansın.
3. Santral bazlı **kilit kapsamını genişlet**: kilit şu an yalnızca Bandırma/Ağustos. Harmanlık gibi OEM sayacı olmayan santrallar için de kilit gerekli.
4. `radon`/`pyflakes`'i CI'a bağla: F sınıfı fonksiyon sayısı (93) ve tanımsız isim sayısı (19) **artmasın** diye tavan koy.

---

## 9. Öncelikli Yol Haritası

### Bugün–yarın (P0, düşük risk)
1. §5 P0'daki 9 hatayı düzelt (tanımsız isimler, BOM, `requirements.txt` bozuk satır)
2. §2.1 provenance `code_hash` + **şema parmak izi** karşılaştırması — bayat önbellek sorununun kalıcı çözümü
3. §2.2 fizik tutarlılık bekçisi (4 kontrol) — bozuk sayının ekrana basılmasını engeller
4. §3.1 kalan 4 riskli rüzgar kolonu tespitini merkezi fonksiyona bağla

### Bu hafta (P1)
5. Ölü kod temizliği (~2.400 satır) + 552 kullanılmayan import
6. Çift yazılmış `tab_pitch/power_curve/yaw` dosyalarını tekilleştir
7. `TabContext` dataclass'ı; `FilterState` ile `session_state` erişimini tek noktaya topla
8. `imputed*.parquet` varyantlarını tek dosyaya indir; yedekleri `data/` dışına taşı
9. Scatter downsampling'i merkezileştir + assert testi

### Bu sprint (P2)
10. `tab_rca.render` (209) ve `build_daily_summary` (147) bölünmesi
11. Harmanlık güç eğrisi atamasının saha verisiyle kalibrasyonu
12. Çekirdekteki 8 Streamlit bağımlılığının `safe_cache_data`'ya taşınması (v2 geçişinin ön koşulu)
13. Partitioned parquet + DuckDB filtresi ile bellek diyeti (4 GB hedef)

---

## Ek: Bu denetimde değiştirilen dosyalar

| Dosya | Değişiklik |
| :--- | :--- |
| `loaders/column_resolver.py` | `resolve_wind_speed_col()` eklendi (kanonik öncelik + std/dir eleme + uyarı) |
| `loaders/daily_summary_builder.py` | 2 `w_col` tespiti merkezi fonksiyona bağlandı |
| `calculators/imputation.py` | Aynı hata giderildi |
| `tests/test_wind_speed_column_resolution.py` | 8 regresyon testi (geçiyor) |
| `data/santraller/2 - Bandirma WPP/daily_summary*.parquet` | Yeniden üretildi, yedek `backups/pre_windfix_*` |
| `data/santraller/4 - Harmanlik WPP/daily_summary*.parquet` | Yeniden üretildi, yedek `backups/pre_windfix_*` |
