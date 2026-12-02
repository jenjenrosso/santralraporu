# -*- coding: utf-8 -*-
"""ACT-36 Entegrasyon Testleri: İşlem Kaydı Servisi & Bütçe Servisi."""

import datetime
import json

from services.operation_log_service import (
    get_turbine_interventions,
    summarize_operation_closure_stats,
)


def test_get_turbine_interventions_matches_and_orders(tmp_path):
    log_path = tmp_path / "islem_kayitlari.json"
    sample = [
        {
            "id": 101,
            "santral": "2 - Bandirma WPP",
            "sistem": "Türbin · WTG05 (Pitch)",
            "olay": "Bakım",
            "baslangic_tarihi": "2026-09-10 08:00",
            "kapanis_tarihi": "2026-09-12 14:00",
            "aciklama": "WTG05 pitch kalibrasyonu yapıldı",
            "durum": "🟢 Tamamlandı",
            "turbin": "WTG05",
        },
        {
            "id": 102,
            "santral": "2 - Bandirma WPP",
            "sistem": "Şalt Sahası",
            "olay": "Planlı Bakım",
            "baslangic_tarihi": "2026-10-01 09:00",
            "kapanis_tarihi": "",
            "aciklama": "Genel şalt bakımı",
            "durum": "🔴 Aktif",
            "turbin": "",
        },
        {
            "id": 103,
            "santral": "2 - Bandirma WPP",
            "sistem": "Türbin · WTG09",
            "olay": "Arıza",
            "baslangic_tarihi": "2026-10-05 10:00",
            "kapanis_tarihi": "2026-10-06 10:00",
            "aciklama": "Diğer türbin kaydı",
            "durum": "🟢 Tamamlandı",
            "turbin": "WTG09",
        },
        {
            "id": 104,
            "santral": "9 - Saros WPP",
            "sistem": "WTG05",
            "olay": "Bakım",
            "baslangic_tarihi": "2026-10-07 10:00",
            "kapanis_tarihi": "",
            "aciklama": "Farklı santral",
            "durum": "🔴 Aktif",
            "turbin": "WTG05",
        },
    ]
    log_path.write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")

    items = get_turbine_interventions("2 - Bandirma WPP", turbine="WTG05", logs_file=str(log_path))
    # WTG05 kaydı ilk sırada, genel santral kaydı ikinci sırada; WTG09 ve Saros hariç
    assert [it["id"] for it in items] == [101, 102]
    assert items[0]["turbine_matched"] is True
    assert items[0]["date"] == datetime.date(2026, 9, 12)
    assert items[1]["turbine_matched"] is False


def test_summarize_operation_closure_stats(tmp_path):
    log_path = tmp_path / "islem_kayitlari.json"
    sample = [
        {
            "id": 1,
            "santral": "2 - Bandirma WPP",
            "baslangic_tarihi": "2026-09-01 00:00",
            "kapanis_tarihi": "2026-09-03 00:00",
            "durum": "🟢 Tamamlandı",
        },
        {
            "id": 2,
            "santral": "2 - Bandirma WPP",
            "baslangic_tarihi": "2026-09-05 00:00",
            "kapanis_tarihi": "2026-09-09 00:00",
            "durum": "🟢 Pasif",
        },
        {
            "id": 3,
            "santral": "2 - Bandirma WPP",
            "baslangic_tarihi": "2026-09-10 00:00",
            "kapanis_tarihi": "",
            "durum": "🔴 Aktif",
        },
    ]
    log_path.write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")

    stats = summarize_operation_closure_stats(plant_name="2 - Bandirma WPP", logs_file=str(log_path))
    assert stats["total"] == 3
    assert stats["active"] == 1
    assert stats["closed"] == 2
    assert stats["measured_closures"] == 2
    assert stats["avg_closure_days"] == 3.0
