# Kod Sağlık Taraması — Santral_Raporu_Temiz

**Tarih:** 2 Aralık 2026
**Kapsam:** `Desktop\Santral_Raporu_Temiz` (353 Python dosyası)
**Amaç:** Spagetti kod, ölü kod ve kullanılmayan kod envanteri

> Bu rapor **salt okunurdur** — hiçbir kaynak dosya değiştirilmedi, silinmedi.

---

## 0. Yönetici Özeti

| Ölçüt | Değer |
| :--- | ---: |
| Python dosyası | **353** |
| Toplam satır (fiziksel) | **85.430** |
| Boş satırlar hariç | **75.447** |
| Fonksiyon / metot | **1.521** |
| Ortalama karmaşıklık (radon) | **11.73 → C sınıfı** |
| F sınıfı fonksiyon (ölçülemez derecede karmaşık) | **93** |
| E sınıfı | 34 |
| D sınıfı | 85 |
| 400 satırdan uzun dosya | **82** |
| Kullanılmayan import | **552** |
| Hiç çağrılmayan fonksiyon (testler hariç ~100) | **143** |
| Hiç import edilmeyen modül | **6** |
| Tanımsız isim (gizli hata) | **19** |
| `st.session_state` çağrısı | **1.298** (96 dosya) |
| `st.rerun()` | **155** (57 dosya) |
| `except Exception` | **709** (171 dosya — dosyaların %48'i) |

**Tek cümle:** Hesaplama çekirdeği sağlam duruyor; sorun **UI katmanının kopyalanmış mantığı, devasa `render()` fonksiyonları ve birikmiş ölü dosyalar**. En yüksek getirili 3 hamle: (1) 19 tanımsız ismi düzelt, (2) 2.400 satırlık hiç kullanılmayan dosyayı sil, (3) 3 adet çift `render_tab_*` dosyasını tekilleştir.

---

## 1. Yöntem

| Araç | Ne için |
| :--- | :--- |
| `pyflakes` | Kullanılmayan import/değişken, tanımsız isim |
| `vulture` | Hiç başvurulmayan fonksiyon/sınıf |
| `radon cc` | Siklotomik karmaşıklık |
| `pylint --enable=duplicate-code` | Kod tekrarı |
| Özel AST tarayıcı | Import grafiği, erişilemeyen modül, mükerrer dosya |

Tüm komutlar proje kökünde çalıştırıldı; `data/`, `assets/`, `logs/` hariç tutuldu.

---

## 2. Ölü Kod — Hiç Kullanılmayan Modüller

Import grafiği çıkarıldı: **hiçbir modül tarafından import edilmeyen ve doğrudan çalıştırılmayan** dosyalar:

| Dosya | Satır | Durum / Not |
| :--- | ---: | :--- |
| `services/doc_audit_service.py` | **796** | Projede `doc_audit` kelimesi **0 kez** geçiyor. Tamamen ölü. |
| `utils/oem_loss_engine.py` | **632** | Sıfır referans. Ancak `calculate_scada_possible_power` (31 ifade) içeriyor — silmeden önce `calculators/losses.py` ile mantık eşdeğerliği doğrulanmalı. |
| `calculators/mos_calibrator.py` | ~160 | Modül hiç import edilmiyor; 5 fonksiyonu da tanım yeri dışında geçmiyor. |
| `infrastructure/query_engine.py` | ~90 | `load_scada_data` hiç çağrılmıyor. |
| `repositories/event_repo.py` | ~80 | `load_events` / `save_events` / `filter_events` ölü; yerini `loaders/event_processor.py` almış. |
| `calculators/wake_model.py` | 14 | Sadece re-export; `calculators.wake` doğrudan kullanılıyor. |
| `src/` paketi (5 dosya) | ~430 | Yalnızca `calculators/metrics.py` üzerinden erişilebilir; o da hiç import edilmiyor. Yani zincir tamamen kopuk. |
| `views/components/downtime_report_component.py` | ~90 | `render_downtime_event_report` (60 ifade) hiç çağrılmıyor, dosya hiç import edilmiyor. |
| `views/components/tab_yaw.py.bak_freeze` | 63 KB | Yedek dosya, `.py` değil ama repo'da duruyor. |

**Toplam doğrudan silinebilir aday: ~2.400 satır** (oem_loss_engine ve doc_audit doğrulama sonrası).

### 2.1 `ui/` paketinin yarısı ölü

`ui/components/` altında tanımlı ama **hiçbir yerden çağrılmayan** render fonksiyonları:

| Fonksiyon | Dosya | Çağrı |
| :--- | :--- | ---: |
| `render_alert_banner` | `ui/components/alert_banner.py` | 0 |
| `create_styled_figure` | `ui/components/chart_factory.py` | 0 |
| `render_date_range_picker` | `ui/components/date_range_picker.py` | 0 |
| `render_downtime_gantt` | `ui/components/downtime_gantt.py` | 0 |
| `render_loss_waterfall_chart` | `ui/components/loss_waterfall.py` | 0 |
| `render_power_curve_chart` | `ui/components/power_curve_chart.py` | 0 |
| `render_turbine_selector` | `ui/components/turbine_selector.py` | 0 |
| `render_theme_selector`, `style_fig` | `ui/styles/themes.py` | 0 |

`ui/` içinde yalnızca `horizontal_nav` (26 kullanım) ve `ui.styles.theme` (tema CSS'i) gerçekten yaşıyor. Geri kalanı **yarım kalmış "ortak bileşen" refaktörünün artığı**.

---

## 3. Kullanılmayan Import / Değişken

`pyflakes` toplam **711 bulgu**:

| Tip | Adet |
| :--- | ---: |
| Kullanılmayan import | **552** |
| Atanan ama kullanılmayan değişken | **110** |
| Yeniden tanımlanan import | 14 |
| Yer tutucusuz f-string | 13 |
| **Tanımsız isim** | **19** |

### 3.1 Tanımsız isimler — bunlar gerçek hatalar, kozmetik değil

| Dosya:satır | İsim | Sonuç |
| :--- | :--- | :--- |
| `services/performance_pipeline.py:204, 273` | `st` | `import streamlit` yok → çalışma anında `NameError` |
| `views/components/tab_data_editor.py:381, 386` | `lost_kwh_sum` | PDF/CSV çıktısında `NameError` |
| `views/components/tab_data_editor.py:422` | `logger` | Hata yolunda ikinci hata |
| `views/components/fault_notification/tab_pitch.py:138` | `analysis_results` | Grafik/enkoder yolu |
| `views/components/fault_notification/tab_pitch.py:309` | `tot_p_loss` | — |
| `views/components/fault_notification/tab_power_curve.py:168` | `all_turbines` | — |
| `views/yonetici_ozeti/charts_and_tables.py:507` | `compute_hybrid_turbine_availability` | Silinmiş/taşınmış fonksiyon |
| `views_forecast/5_ERA5_Ruzgar_Sapma_Haritasi.py:534` | `m`, `u`, `v` | Birleştirilmiş satırda kaybolmuş değişkenler |

> `except Exception` yoğunluğu (%48 dosya) bu hataları **gizliyor**; kullanıcı boş grafik görüyor, log'da tek satır kalıyor.

### 3.2 Diğer hijyen bulguları

- `loaders/__init__.py` dosyası **UTF-8 BOM (U+FEFF)** ile başlıyor → `ast.parse` başarısız oluyor, bazı statik araçlar dosyayı atlıyor.
- 13 dosyada `sys.path.insert/append` hack'i (`scope` bağımlılıkları).
- 8 dosyada `from ... import *` (fault facade'ları) → statik analiz kör kalıyor.

---

## 4. Spagetti Kod — Karmaşıklık

`radon cc` ortalama **11.73 (C)**. 1.521 bloğun dağılımı: **93 F / 34 E / 85 D**.

### 4.1 En kötü 15 fonksiyon

| Skor | Fonksiyon | Dosya |
| ---: | :--- | :--- |
| **209** | `render` | `views/components/tab_rca.py` |
| **149** | `_extract_sample_from_pages` | `services/dga_pdf_parser.py` |
| **147** | `build_daily_summary` | `loaders/daily_summary_builder.py` |
| **140** | `calculate_line_by_line_losses` | `utils/oem_loss_engine.py` |
| **137** | `_evaluate_consolidated_anomalies_impl` | `services/anomaly_detection_service.py` |
| 128 | `render` | `views_dashboard/1_Turbine_Monthly.py` |
| 127 | `render_tab_power_curve` | `views/components/fault_notification/tab_power_curve.py` |
| 123 | `render_tab_manual` | `views/components/fault_notification/tab_manual.py` |
| 120 | `compute_pure_normal_mask` | `loaders/daily_summary_builder.py` |
| 117 | `render` | `views/components/tab_yaw.py` |
| 114 | `render` | `views/components/tab_perf_grid.py` |
| 113 | `render` | `views_isletme/2_Yetkinlik_ve_Egitimler.py` |
| 108 | `render` | `views/components/tab_power_curve.py` |
| 107 | `render` | `views/components/tab_data_editor.py` |
| 106 | `build_report_bundle` | `services/report_builder_service.py` |

**Yorum:** 209 skorlu tek bir fonksiyon ≈ 25–30 bağımsız karar dalı. Bu fonksiyonlar tek başına test edilemez; her değişiklik regresyon riski taşır.

### 4.2 God file'lar (>700 satır)

| Satır | Dosya |
| ---: | :--- |
| 941 | `loaders/daily_summary_builder.py` |
| 893 | `views/components/admin_tabs.py` |
| 878 | `auth/auth_manager.py` |
| 855 | `utils/action_tracker.py` |
| 839 | `processing/downtime/engines/ge.py` |
| 824 | `services/ingestion_service.py` |
| 806 | `services/major_downtime_service.py` |
| 803 | `views/components/all_reports_suite.py` |
| 800 | `services/report_builder_service.py` |
| 796 | `services/doc_audit_service.py` (ölü) |

---

## 5. Tekrarlanan Kod (gerçek spagetti)

### 5.1 Aynı özellik iki kez yazılmış: `tab_pitch` / `tab_power_curve` / `tab_yaw`

| Üst düzey sürüm | Paket sürümü | Benzerlik |
| :--- | :--- | ---: |
| `views/components/tab_pitch.py` (442) | `views/components/fault_notification/tab_pitch.py` (402) | %5 |
| `views/components/tab_power_curve.py` (398) | `views/components/fault_notification/tab_power_curve.py` (692) | %4 |
| `views/components/tab_yaw.py` (676) | `views/components/fault_notification/tab_yaw.py` (356) | %2 |

Her ikisi de **canlı**: `views/6_Ariza_Bildirimi.py` paket sürümünü, `views_analysis/*` üst düzey sürümü kullanıyor. Yani **aynı ekranın iki farklı, birbirinden ayrışmış uygulaması** var. Bugün birinde düzeltilen hata diğerinde kalıyor.

### 5.2 `render(**kwargs)` anti-pattern'i

`pylint` duplicate-code: `tab_pitch`, `tab_yaw`, `tab_power_curve`, `tab_perf_grid` dosyalarının **ilk 25 satırı birebir aynı**:

```python
df_scada_filtered = kwargs.get('df_scada_filtered')
df_scada_raw = kwargs.get('df_scada_raw')
df_event_raw = kwargs.get('df_event_raw')
...  # 25+ satır, her tab dosyasında tekrar
```

Bu, tiplenmemiş bir "context nesnesi" sözleşmesi; `kwargs` sözlüğüne yeni anahtar eklendiğinde 4+ dosya elle güncellenmeli, biri unutulduğunda sessizce `None` akıyor.

### 5.3 Kopyalanmış rapor altyapısı

`services/report_builder_service.py` ile `services/report_exporters.py` aynı renk paletini ve aynı `KNOWN_CAPACITIES_MW` sözlüğünü (12 santral, sabit kodlu MW değerleri) **iki kez** tanımlıyor. Bu veri `config/plant_registry.yaml`'da yaşıyor; iki kopya er geç ayrışır.

### 5.4 Tekrarlanan `except` blokları

`services/curtailment_major_reconciler.py` ve `services/major_downtime_service.py` içinde 27 satırlık **birebir aynı** parquet kolon keşif bloğu var.

### 5.5 Facade katmanı şişkinliği

`fault_detection.py`, `fault_diagnosis.py`, `fault_notification.py`, `mail_builder.py`, `action_creator.py`, `attachment_builder.py` → hepsi 2 satırlık `import *` cepheleri. `user_repo.py` → `user_repository.py` cephesi. `theme.py` → `ui.styles.theme` → `ui.styles.themes` üç katman. Her biri arama motorunu yanıltıyor (bir fonksiyonun gerçek sahibini bulmak için 3 dosya geziliyor).

---

## 6. State Kaosu (Streamlit borcu)

| Ölçüt | Değer |
| :--- | ---: |
| `st.session_state` | **1.298** / 96 dosya |
| `st.rerun()` | **155** / 57 dosya |

**En yoğun dosyalar:** `navigation/sidebar_data_and_filters.py` (163 kez!), `views/0_Veri_Yukleme.py` (78), `views_isletme/7_Talimat_Girisleri.py` (50), `views/7_Otomatik_Raporlama.py` (48), `app.py` (45).

> Tek bir dosyada 163 `session_state` erişimi = global değişken deposu olarak kullanılan bir dosya. Santral/tarih değişimindeki "ekranda eski veri kalması" şikâyetlerinin kaynağı burası.
>
> `admin_tabs.py` tek başına 15 `st.rerun()` çağırıyor.

---

## 7. Mimari Sızıntı: Çekirdek Streamlit'e Bağımlı

`YOL_HARITASI.md` "çekirdek %100 Streamlit-bağımsız" diyor; **ölçüm bunu doğrulamıyor**. `calculators/`, `domain/`, `processing/`, `loaders/`, `repositories/` içinde 8 dosya `streamlit` import ediyor ve `st.` kullanıyor:

| Dosya | `st.` kullanımı |
| :--- | ---: |
| `calculators/aerodynamics.py` | 2 (`@st.cache_data`) |
| `loaders/daily_summary_builder.py` | 1 |
| `loaders/metadata_loader.py` | 2 |
| `loaders/event_processor.py` | import |
| `loaders/meteo_service.py` | import |
| `processing/downtime/health_matrix.py` | 1 |
| `processing/downtime/tag_coverage.py` | 2 |
| `repositories/config_repository.py` | 2 |

**Sonuç:** `Santral_Raporu_v2`'nin FastAPI katmanı bu 8 dosyayı import ettiği anda Streamlit runtime'ı ister. Faz 0'ın "önbellek soyutlaması" işi hâlâ yapılmamış demektir.

---

## 8. Öncelikli Aksiyon Planı

### P0 — Güvenlik açığı olan gerçek hatalar (yarım gün)
1. 19 tanımsız ismi düzelt (§3.1). Özellikle `performance_pipeline.py` içindeki `st` — modül Streamlit'i import etmiyor.
2. `loaders/__init__.py` BOM'u kaldır.
3. `except Exception` yerine en azından `logger.exception` + daraltılmış istisna: `daily_summary_builder.py` (21), `auth_manager.py` (19), `action_tracker.py` (18).

### P1 — Ölü kod temizliği (1 gün, ~2.400 satır)
4. Sil: `services/doc_audit_service.py`, `repositories/event_repo.py`, `infrastructure/query_engine.py`, `calculators/wake_model.py`, `calculators/mos_calibrator.py`, `views/components/downtime_report_component.py`, `views/components/tab_yaw.py.bak_freeze`.
5. `utils/oem_loss_engine.py` ve `src/` için: içerik gerçekten başka yerde mi? Doğrula, sonra sil veya kanonik hale getir.
6. `ui/components/` altındaki 8 ölü bileşeni sil (veya gerçekten kullan).

### P2 — Tekrarı bitir (2–3 gün)
7. `fault_notification/tab_{pitch,power_curve,yaw}.py` ile üst düzey eşlerini **tek** dosyaya indir; iki çağrı yerini aynı modüle bağla.
8. `kwargs.get(...)` bloğunu tek bir `TabContext` dataclass'ına çevir (25 satır × 10 dosya → 1 sınıf).
9. `KNOWN_CAPACITIES_MW` ve renk paletini `config/` altına taşı; iki rapor modülü oradan okusun.
10. 552 kullanılmayan import'u `ruff --select F401 --fix` ile toplu temizle (davranış değişmez).

### P3 — Spagetti cerrahisi (sprint işi)
11. `tab_rca.render` (209) → en az 5 alt fonksiyona böl (veri hazırlığı / grafik / tablo / export / render).
12. `build_daily_summary` (147) ve `compute_pure_normal_mask` (120) → saf yardımcı fonksiyonlara ayır + birim test ekle.
13. `navigation/sidebar_data_and_filters.py` (163 `session_state`) → tek bir `FilterState` dataclass'ına indir.
14. Çekirdekteki 8 Streamlit bağımlılığını `safe_cache_data` adaptörüne çevir (§7) — v2 geçişinin ön koşulu.

---

## 9. Dokunmadan Önce Dikkat

- **`utils/oem_loss_engine.py` ve `doc_audit_service.py` "ölü" görünüyor ama iş mantığı içeriyor.** `GEMINI.md`'nin "ham `Lost kWh` kullanma, hesaplanmış kayıp kullan" kuralı gereği bu dosyalardaki fizik fonksiyonlarının `calculators/losses.py` ile aynı sonucu verdiğini **test ile** doğrulamadan silme.
- `tests/` altındaki 40 fonksiyon "hiç çağrılmıyor" listesinde görünüyor — **bunlar pytest tarafından toplanıyor, ölü değil.** P1 listesine dahil edilmedi.
- `scripts/` altındaki 20 dosya hiç import edilmiyor çünkü elle/`bat` ile çalıştırılan tek seferlik veri yükleme araçları. Bunlar ölü değil, **operasyonel araç**; silmeden önce hangi işin tekrar üretilebilir olduğunu sor.
- `data/` altındaki `*.bak_*`, `backups/` klasörleri (100+ dosya) kod değil veri; ayrı bir arşiv/temizlik kararı.

---

## Ek: Yeniden Üretim Komutları

```powershell
cd Desktop\Santral_Raporu_Temiz

# Kullanılmayan import/değişken + tanımsız isim
python -m pyflakes . | Select-String -NotMatch '__pycache__'

# Hiç çağrılmayan fonksiyonlar
python -m vulture . --min-confidence 60 --exclude "data,assets,scripts,tests,__pycache__"

# Karmaşıklık (F/E/D sınıfları)
python -m radon cc . -s -a -e "data/*,assets/*,tests/*"

# Kod tekrarı
python -m pylint --disable=all --enable=duplicate-code --min-similarity-lines=12 .
```
