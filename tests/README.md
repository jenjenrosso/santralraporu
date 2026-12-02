# 🧪 Kurumsal Test ve Kalite Güvence Sistemi (QA & Regression Test Suite)

Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Bu dizin, sistemin matematiksel hesaplama doğruluğunu, veri bütünlüğünü, güvenlik politikalarını, platform bağımsızlığını ve 3 katmanlı mimari uyumluluğunu denetleyen otomatik test paketlerini içerir.

---

## 📋 Test Dosyaları ve Kapsam Matrisi

| Test Dosyası | Test Sayısı | Kapsanan Alanlar ve Kurumsal Doğrulamalar |
| :--- | :---: | :--- |
| [`test_calculation_regression.py`](test_calculation_regression.py) | **5 Test** | **Matematiksel Regresyon:** Deterministik SCADA şema çözümleme, örnekleme frekansı (10dk/1saat), IEC 61400-12-1 güç eğrisi sapma formülleri, kanat açısı (pitch) medyan algoritması, emre amadelik formülü doğrulaması. |
| [`test_fault_architecture.py`](test_fault_architecture.py) | **6 Test** | **Separation of Concerns (SoC):** `fault_diagnosis` şiddet sınıflandırması, `mail_builder` 5 ayrı HTML şablon üretimi, `attachment_builder` headless grafik çizimi, `action_creator` aksiyon kaydı, facade import uyumluluğu. |
| [`test_anomaly_services.py`](test_anomaly_services.py) | **3 Test** | **Anomali Servisleri:** Çok kriterli konsolide anomali tespiti, otomatik e-posta gönderimi ve aksiyon bağlama orkestrasyonu. |
| [`test_repositories.py`](test_repositories.py) | **4 Test** | **Veri Tabanı & ACID:** Kullanıcı profilleri SQLite WAL depolaması, aksiyon takip SQLite WAL depolaması, manuel anomali SQLite WAL eşzamanlılığı, sıkı SSL sertifika zorunluluğu. |
| [`test_mail_provider.py`](test_mail_provider.py) | **2 Test** | **Platform Bağımsızlığı:** Microsoft Graph API, Outlook COM ve Local Outbox HTML taslak sağlayıcıları. |
| [`test_calculations.py`](test_calculations.py) | **2 Test** | **Dinamik Kapasite:** Santral bazlı kurulu güç ve örnekleme hızı tespiti. |
| [`test_loader.py`](test_loader.py) | **2 Test** | **Güvenli Yükleme:** Modül namespace yalıtımı ve dinamik modül derleme izolasyonu. |
| [`test_regression_suite.py`](test_regression_suite.py) | **2 Test** | **Hava Yoğunluğu & Şema:** IEC hava yoğunluğu düzeltmesi ($v_{\text{norm}}$) ve şema sağlamlığı. |
| [`test_teams_notifier.py`](test_teams_notifier.py) | **2 Test** | **Güvenlik & Sırlar:** Hardcoded token/URL sızıntısı olmaması, `verify=True` SSL zorunluluğu. |
| [`test_audit_logger.py`](test_audit_logger.py) | **2 Test** | **Denetim İzi:** SQLite WAL denetim izi tablosu, işlem loglama ve okuma doğrulaması. |
| **TOPLAM** | **30 Test** | **%100 Kapsamlı Otomatik Kalite Kapısı (QA Gate)** |

---

## 🚀 Testleri Çalıştırma

Tüm testleri tek komutla çalıştırmak için:
```bash
python run_tests.py
```

Bu komut:
1. Projedeki tüm Python kaynak dosyalarını bytecode düzeyinde sözdizimi denetiminden geçirir (`py_compile`).
2. Pytest test paketini icra eder.
3. Otomatik olarak `tests/TEST_REPORT.md` dosyasını oluşturur.
