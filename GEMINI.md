# Architectural and Code Health Guidelines

* **Architectural Recommendation First (Önce En Sağlıklı Mimariyi Öner):** Kullanıcı yeni bir istekte bulunduğunda veya bir hatayı düzelteceğin zaman işlem yapmadan önce; kod mimarisi, bellek/performans verimliliği ve uygulama sağlığı açısından en faydalı, temiz ve ölçeklenebilir olan yöntemi açıkça öner ve gerekçelendir.
* **Proactive Architecture Setup:** Do not just append new code or features to existing files if it degrades system health. Always design and propose an appropriate, scalable architectural structure first.
* **Avoid Spaghetti Code:** Prevent monolithic files. Keep UI logic separate from data processing and mathematical calculations (e.g., using `data_processor.py`).
* **Modularity:** Ensure new UI components and tabs are created in separate modular files (e.g., inside `views/components/`) and imported cleanly. Avoid repeating code; extract reusable components and functions.
* **State Management Health:** Be extremely careful with Streamlit's `st.session_state`. Avoid unnecessary `st.rerun()` calls, overlapping widget keys, and inline state overrides that cause loop bugs.
* **System Health Check:** When receiving a feature request, explicitly state how it fits into the current architecture and warn the user if a refactoring step is recommended before adding the feature.

# Error Reporting and Debugging Workflow

* **Explain Before Coding on Errors:** Kullanıcı bir hata kodu, traceback veya hataya ilişkin ekran görüntüsü paylaştığında doğrudan kodlamaya ve dosyaları değiştirmeye başlama. Önce kullanıcıya hatanın kök nedenini ve nasıl çözeceğini açık, net maddelerle açıkla; ardından çözüm adımına geç.

# Performance and Caching Guidelines

* **Proactive Caching and Calculation Optimization (Hesaplama ve Önbellekleme Önceliği):** Bir kod yazıldığında veya güncellendiğinde; kodda ağır matematiksel hesaplamalar, döngüler (örn. filo/türbin taramaları, güç eğrisi interpolasyonları, veri filtrelemeleri) varsa veya herhangi bir sebeple kodun çalışması uygulamayı yavaşlatıyorsa, uygun olan her durumda önbellekleme (`@st.cache_data`, `st.session_state` veya vektörel NumPy/Pandas optimizasyonu) yap. Yeni veri yüklendiğinde önbelleğin taze kalması için otomatik temizleme mekanizmasını her zaman gözet.
* **Client-Side and Browser RAM Optimization (Tarayıcı ve Bellek / RAM Koruması):**
  * Plotly ve frontend grafiklerinde yüksek hacimli (on binlerce/yüz binlerce) ham SCADA scatter noktalarını doğrudan JSON payload olarak tarayıcıya gönderme.
  * Scatter noktaları gerektiğinde sunucu tarafında her zaman alt-örnekleme (*stride sampling, maks. 1.500-2.000 nokta*) uygula.
  * Tüm saha / filo seviyesinde çoklu grafikler veya grid görünümleri üretilirken ham scatter noktaları kesinlikle yüklenmemeli, yalnızca 0.5 m/s binned ortalamaları ve referans eğrileri çizdirilerek tarayıcı RAM tüketimi sıfıra yakın (ultra hafif) tutulmalıdır.
  * Büyük DataFrame işlemlerinde gereksiz kopyalardan (`.copy()`) kaçın, vektörel NumPy/Pandas fonksiyonlarını tercih et.

# Data Quality and Integrity Guidelines

* **Proactive Data Loss Warning (Veri Kaybı ve Eksiklik Uyarısı):** When performing any analysis or calculation (e.g., Yield, Power Curve, Availability), proactively check for data gaps, missing timestamps, or structural anomalies in the dataset. If any data loss or deficiency is detected that could negatively impact the accuracy of the results, explicitly warn the user before or alongside the results.
* **Never Use Raw SCADA/OEM `Lost kWh` (Ham `Lost kWh` Yasağı — Yalnızca Hesaplanan Kayıplar):** Never use raw SCADA/OEM `Lost kWh` (or empty legacy `Lost_MWh`) in any KPI, chart, table, report, or fallback calculation. Wherever production/downtime loss is required, always use our own physics-based calculated columns: `Calculated Lost kWh (Selected)` / `Calculated Lost kWh (IEC)` / `Calculated Lost kWh (Standart)` for event-level analysis and `Down_Loss_MWh_IEC` / `Down_Loss_MWh_Standart` for daily/plant summaries. If calculated loss values are missing, fix the root cause (bidirectional SCADA↔Event calculation in `ingestion_service.py`) rather than falling back to raw `Lost kWh`.

# Engineering Integrity and Honesty

* **No Fudging / Sabunlama Yok:** Never fake, artificially force, or 'fudge' (sabunlama) calculations, code logic, or data just to superficially satisfy a user request. If a requested command cannot be executed accurately due to missing data, mathematically unsound logic, or structural limitations, explicitly state the truth. Prioritize absolute engineering correctness, honesty, and data integrity over trying to 'look like' the task was completed.

# Living Business Rules & Decision Log (Bağlam Koruması)

* **Merkezi İş Kuralları Kütüğü (`docs/IS_KURALLARI_VE_KARAR_KUTUGU.md`):** Hesaplama, veri sınıflandırma (YAT, arıza, çevresel, şalt), doğrulama veya mimari sözleşme içeren her görevden önce `docs/IS_KURALLARI_VE_KARAR_KUTUGU.md` dosyasını oku. Yeni bir kural eklendiğinde veya mevcut bir kural değiştirildiğinde aynı turda bu dosyayı da kısa, net ve anlaşılır dille güncelle.
