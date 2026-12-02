"""
KPI Golden Lock: sessiz sayı kaymalarına karşı referans kilidi.

Kapsam: 2 - Bandirma WPP, Ağustos 2026 (02.08–31.08, 30 gün) günlük özet
değerleri. Yoğunluk-düzeltmesinden BAĞIMSIZ (standart) kolonlar kullanılır,
böylece kilit yalnızca gerçek girdi/hesap değişiminde atar.

Kilit ATMASI DURUMUNDA yapılacaklar (sırayla):
1. Önce daily_summary girdilerinin (eğri/metadata/plants.json) bilerek
   değişip değişmediğini bul (Admin → Config Geçmişi & Veri İzi sekmesi).
2. Değişim meşruysa (örn. eğri düzeltmesi) YENİ doğru değerleri buraya işle
   ve nedenini bu dosya üstüne tek cümleyle yaz.
3. Değişim meçhulse kodu değil veriyi sorgula; bulguyu audit'e düşür.
4. Güncelleme (30.11.2026): Tüm markalarda standart kayıp ayrıştırması (Micro_Down=0) ve majör duruş override sonrası Ağustos referans değerleri yenilendi.
5. Güncelleme (02.12.2026, kullanıcı onaylı): Down_Hours 775.3 -> 774.3.
   Güncel ve 26.11.2026 tarihli event yedeğinin Ağustos süreleri aynı; override'lı
   bağımsız yeniden üretim 774.277 saat veriyor. Down_Loss_MWh (942.1),
   Underperf_MWh (1204.3) ve diğer kilitler değişmedi. 30.11 kilidindeki 775.3
   mevcut kanıtlanabilir girdilerle üretilemediği için referans düzeltildi.
6. Güncelleme (02.12.2026, kullanıcı onaylı): Yeni yetkili Bandırma V90/V112
   SCADA ve Event dosyaları yüklendi. Kaynak doğrulamasında ActivePower_kW,
   WindSpeed_ms ve AmbientTemp_C Ağustos/Ekim/Kasım %100 dolu, sahte türbin yok,
   Missing_Power_Count=0. Yeni yetkili verinin Ağustos değerleri referans alındı:
   Prod 31700.5, Down_Loss 947.2, Derate 127.5, Underperf 1196.9,
   Overperf 1009.4, Down_Hours 779.2. Theo_MWh ve Run_Hours değişmedi.
"""
import datetime
import pandas as pd
from config.data_paths import oku_daily as _dp_gunluk_lock

SUMMARY = str(_dp_gunluk_lock("2 - Bandirma WPP"))
START = datetime.date(2026, 8, 2)
END = datetime.date(2026, 8, 31)
RATED_MW = 91.05  # plants.json Bandırma toplamı (20x3.0 + 9x3.45)

LOCK = {
    "days": 30,
    "turbines": 29,
    "Prod_MWh": 31700.5,
    "Theo_MWh": 32981.2,
    "Down_Loss_MWh": 947.2,
    "Micro_Down_Loss_MWh": 0.0,
    "Event_Curtail_Loss_MWh": 0.0,
    "Curtail_Derate_Loss_MWh": 0.0,
    "Derate_Loss_MWh": 127.5,
    "Underperf_MWh": 1196.9,
    "Overperf_MWh": 1009.4,
    "Run_Hours": 20105.0,
    "Down_Hours": 779.2,
    "CF_pct": 48.36,
}


def _august():
    df = pd.read_parquet(SUMMARY)
    sub = df[(df["Date"] >= START) & (df["Date"] <= END)]
    assert not sub.empty, "Ağustos dilimi boş — özet dosyasını kontrol edin."
    return sub


def test_golden_period_shape():
    sub = _august()
    assert sub["Date"].nunique() == LOCK["days"]
    assert sub["Turbine"].nunique() == LOCK["turbines"]


def test_golden_energy_buckets():
    sub = _august()
    for col in ["Prod_MWh", "Theo_MWh", "Down_Loss_MWh", "Micro_Down_Loss_MWh",
                "Event_Curtail_Loss_MWh", "Curtail_Derate_Loss_MWh",
                "Derate_Loss_MWh", "Underperf_MWh", "Overperf_MWh",
                "Run_Hours", "Down_Hours"]:
        assert round(float(sub[col].sum()), 1) == LOCK[col], f"Kilit sızıntısı: {col}"


def test_golden_capacity_factor():
    sub = _august()
    prod = float(sub["Prod_MWh"].sum())
    hours = LOCK["days"] * 24.0
    cf = round(prod / (RATED_MW * hours) * 100.0, 2)
    assert cf == LOCK["CF_pct"], f"CF kilidi: {cf} != {LOCK['CF_pct']}"
