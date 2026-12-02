# 🌬️ Borusan EnBW Enerji — Rüzgar Santrali İzleme, Analiz ve Raporlama Platformu

Modern, yüksek performanslı ve Clean Architecture prensipleriyle yapılandırılmış rüzgar türbini SCADA izleme, teknik analiz, kök neden teşhisi (RCA), operasyon ve otomatik raporlama platformu.

---

## 🏛️ Mimari Katmanlar (Clean Architecture)

Proje, katı katman ayrımı (Separation of Concerns) ve bağımlılık enjeksiyonu prensiplerine göre yapılandırılmıştır:

```text
┌────────────────────────────────────────────────────────┐
│                   UI / Views Katmanı                   │
│   (views/, views_analysis/, views_isletme/, ui/)       │
└───────────────────────────┬────────────────────────────┘
                            │ çağırır
┌───────────────────────────▼────────────────────────────┐
│                    Services Katmanı                    │
│   (services/: fault, loss, report, notification, rca)  │
└─────────────┬──────────────────────────────┬───────────┘
              │                              │
              ▼                              ▼
┌──────────────────────────┐   ┌─────────────────────────┐
│   Calculators Katmanı    │   │  Repositories & Loaders │
│ (calculators/: losses,   │   │  (repositories/,        │
│  aerodynamics, metrics,  │   │   loaders/: scada,      │
│  root_cause, atmospheric)│   │   event, metadata)      │
└─────────────┬────────────┘   └─────────────┬───────────┘
              │                              │
              ▼                              ▼
┌────────────────────────────────────────────────────────┐
│             Domain & Infrastructure Katmanı            │
│   (domain/: models, enums, operational_limits)         │
│   (infrastructure/: query_engine, cache, memory, db)   │
└────────────────────────────────────────────────────────┘
```

1. **Domain (`domain/`)**: Saf iş modelleri, pydantic modelleri, veri tipleri (`TurbineMetadata`, `PlantDefinition`, `ActionCard`) ve OEM operasyonel limit katalogları (`TurbineOperationalLimits`).
2. **Infrastructure (`infrastructure/`)**: DuckDB sorgu motoru (`QueryEngine`), bellek optimizasyonu (`optimize_dtypes`), merkezi önbellekleme ve SQLite WAL veritabanı sürücüleri.
3. **Calculators (`calculators/`)**: Saf matematiksel ve fiziksel hesaplama motorları. UI ve servis bağımlılığı içermez; NumPy/Pandas girdi-çıktılarıyla çalışır.
   - IEC 61400-12-1 hava yoğunluğu normalizasyonu (`atmospheric.py`)
   - Run Hours ve SCADA bazlı kayıp ayrıştırma (`losses.py`)
   - Jensen wake modeli, 3D arazi taraması ve türbülans düzeltmeleri (`root_cause.py`)
   - WAPE, MAPE, NRMSE, Pinball loss metrikleri (`metrics.py`)
4. **Services (`services/`)**: İş kurallarını orkestre eden, bildirimleri yöneten ve arka plan görevlerini yürüten katman.
5. **Repositories & Loaders (`repositories/`, `loaders/`)**: Parquet ve SQLite tabanlı veri erişim ve olay eşleştirme katmanı.
6. **Views & UI (`views/`, `views_analysis/`, `views_isletme/`, `ui/`)**: Streamlit arayüzleri, Plotly grafikleri, interaktif haritalar ve kurumsal tasarım bileşenleri.

---

## 🚀 Temel Fonksiyonel Modüller

- **🌐 Modül 0: Hub Portalı (`app.py` & `navigation/router.py`)**: Tüm alt modüllere tek noktadan rol bazlı erişim sağlayan kurumsal karşılama paneli.
- **⚡ Modül 1: Türbin & Santral İzleme (`views/`)**: Yönetici Özeti, Enerji Dengesi Waterfall grafiği, arıza/duruş analizi, anomali tespiti ve otomatik raporlama.
- **🔬 Modül 2: Teknik Analiz & Arıza Teşhisi (`views_analysis/`)**:
  - Performans ve Güç Eğrisi (Power Curve) karşılaştırması
  - Bütünleşik Kök Neden Analizi (RCA Decision Tree)
  - 16 sektör x 25 hız aralığı sapma ısı haritası ve rüzgar gülü
  - 3D arazi enkesiti ve N.O. Jensen interaktif Wake simülatörü
  - 30 türbinlik Filo Karşılaştırma Izgaraları (Güç, Pitch, RPM, Sıcaklık)
- **🛠️ Modül 3: İşletme & Saha Operasyonları (`views_isletme/`)**: Sistem ve bağlantı izleme, işlem kaydı, periyodik termin takibi ve personel İSG/teknik yetkinlik sertifika yönetimi.
- **📦 Modül 4: Stok & Ekipman Yönetimi (`views_inventory/`)**: Kritik yedek parça ve sarf malzeme takibi.
- **🌤️ Modül 5: Meteoroloji & Üretim Tahmini (`views_forecast/`)**: Open-Meteo API tabanlı rüzgar ve üretim mikro-tahmini.

---

## ⚙️ Kurulum ve Çalıştırma

### 1. Gereksinimler
- Python 3.10, 3.11 veya 3.12 (64-bit önerilir)
- Git (isteğe bağlı)

### 2. Sanal Ortam Oluşturma ve Bağımlılıkların Yüklenmesi
```bash
# Proje dizinine geçiş yapın
cd "Santral Raporu"

# Sanal ortam oluşturun ve aktif edin
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Linux/macOS:
source .venv/bin/activate

# Gerekli kütüphaneleri yükleyin
pip install -r requirements.txt
```

### 3. Yapılandırma Dosyası (.env)
Proje kök dizinindeki `.env.example` dosyasını `.env` olarak kopyalayın ve ortam parametrelerinizi ayarlayın:
```bash
cp .env.example .env
```

### 4. Uygulamayı Başlatma
```bash
streamlit run app.py
```
Uygulama varsayılan olarak `http://localhost:8501` adresinde açılacaktır.

---

## 🧪 Testler ve Kalite Standartları

Proje, fiziksel hesaplamaların, güvenlik kontrollerinin ve mimari katmanların sıfır hata ile çalıştığını doğrulamak üzere geniş bir `pytest` test paketiyle donatılmıştır:

```powershell
# Tüm testleri çalıştırmak için (PowerShell):
python -m pytest (Get-ChildItem tests/test_*.py).FullName -o addopts="-q --no-cov"

# Standart Linux/macOS veya bash için:
pytest tests/ -q --no-cov
```

**Mevcut Test Durumu:**
- Toplam Test Sayısı: **105+ test**
- Başarı Oranı: **%100 PASSED**
- Kapsam: Güvenlik, şifreleme, SQLite WAL depolama, IEC aerodinamik dönüşümleri, WAPE/RMSE hata metrikleri, veri doğrulama ve mimari izolasyon.

---

## 🔒 Güvenlik ve Uyumluluk

- **Kimlik Doğrulama**: Parolalar açık metin olarak depolanmaz; güvenli `scrypt` hashing algoritması ile korunur.
- **Secret İzolasyonu**: API token'ları, e-posta şifreleri ve Webhook URL'leri kod içine gömülmez; `.env` ve `AppSettings` üzerinden dinamik yönetilir.
- **Veri Güvenliği**: Büyük veri dökümleri (`*.dmp`), ham veri yedekleri ve yerel SQLite veritabanları `.gitignore` ile repo dışı tutulur.
- **SSL Denetimi**: Dış ağ çağrılarında (Meteo API, Webhook vb.) SSL sertifika doğrulaması merkezi yapılandırmaya (`ssl_verify`) bağlıdır.

---
*Borusan EnBW Enerji Rüzgar Operasyonları ve Dijital Mühendislik Ekibi için geliştirilmiştir.*
