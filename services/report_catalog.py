"""
Kurumsal Rapor Stüdyosu — Modüler Rapor & Grafik Kataloğu.

Uygulamadaki tüm seçilebilir sayfa/grafik bloklarını ve tek-tık hazır
şablonları merkezi bir kayıt defterinde tanımlar.
"""
from __future__ import annotations

from typing import Dict, List, Any


REPORT_GROUPS: List[Dict[str, Any]] = [
    {
        "group_id": "fleet",
        "title": "📊 Filo Özeti",
        "subtitle": "Çoklu veya tüm santral seçildiğinde karşılaştırmalı portföy görünümü",
        "blocks": [
            {
                "id": "fleet_kpi_table",
                "label": "Filo KPI Karşılaştırma Tablosu",
                "desc": "Santral bazlı Net Üretim, Possible Power, Kapasite Faktörü, Emre Amadelik ve Toplam Kayıp",
                "source": "daily_summary",
            },
            {
                "id": "fleet_prod_loss_chart",
                "label": "Santral Bazlı Üretim & Kayıp Grafiği",
                "desc": "Seçili santrallerin üretim ve kayıp MWh karşılaştırma çubuk grafiği",
                "source": "daily_summary",
            },
        ],
    },
    {
        "group_id": "performance",
        "title": "📈 Performans & Üretim Özeti",
        "subtitle": "Yönetici Özeti KPI'ları, enerji şelalesi, aylık trend ve türbin sıralaması",
        "blocks": [
            {
                "id": "perf_kpi_summary",
                "label": "Temel Performans KPI Özeti",
                "desc": "Possible Power, Net Üretim, Kapasite Faktörü, Emre Amadelik ve Kayıp Kartları",
                "source": "daily_summary",
            },
            {
                "id": "perf_waterfall",
                "label": "Enerji Kayıp Şelalesi (Waterfall)",
                "desc": "Possible Power → Arıza, YAT, Derate, Güç Eğrisi Kaybı → Net Üretim köprüsü",
                "source": "daily_summary",
            },
            {
                "id": "perf_monthly_trend",
                "label": "Aylık Üretim & Performans Trendi",
                "desc": "Seçili dönemdeki aylık üretim, teorik enerji ve rüzgar hızı grafiği + tablosu",
                "source": "daily_summary",
            },
            {
                "id": "perf_turbine_ranking",
                "label": "Türbin Bazlı Performans Sıralaması",
                "desc": "Türbin bazlı üretim, kayıp MWh ve verim karşılaştırma grafiği + tablosu",
                "source": "daily_summary",
            },
        ],
    },
    {
        "group_id": "downtime",
        "title": "🛑 Arıza & Duruş Analizi",
        "subtitle": "Event kayıtlarından kategori dağılımı, en çok duruş yapan türbinler ve kök nedenler",
        "blocks": [
            {
                "id": "dt_category_dist",
                "label": "Duruş Kategorileri Dağılımı (Saat & MWh)",
                "desc": "Kategori bazlı toplam duruş saati ve kayıp enerji pareto grafiği",
                "source": "event",
            },
            {
                "id": "dt_top_turbines",
                "label": "En Çok Duruş Yapan Türbinler",
                "desc": "Türbin bazlı toplam duruş saati sıralama grafiği",
                "source": "event",
            },
            {
                "id": "dt_top_alarms",
                "label": "En Sık / En Uzun Arıza Kök Nedenleri Tablosu",
                "desc": "En yüksek duruş süresine sahip ilk 15 alarm ve olay özeti",
                "source": "event",
            },
        ],
    },
    {
        "group_id": "curtailment",
        "title": "⚡ YAT & Kısıntı Talimat Kayıpları",
        "subtitle": "TEİAŞ YAT, Enerji Ticaret ve Derate talimat kaynaklı üretim kayıpları",
        "blocks": [
            {
                "id": "curt_summary_chart",
                "label": "YAT & Kısıntı Kayıp Özeti ve Aylık Grafik",
                "desc": "Talimat türü ve aya göre toplam kısıntı saati ve kayıp MWh grafiği",
                "source": "curtailment",
            },
            {
                "id": "curt_records_table",
                "label": "Dönem İçi Kısıntı Talimatları Tablosu",
                "desc": "Seçili dönemdeki talimat kayıtları özet listesi",
                "source": "curtailment",
            },
        ],
    },
    {
        "group_id": "wind_tech",
        "title": "💨 Rüzgar & Teknik Analiz",
        "subtitle": "SCADA tabanlı güç eğrisi sapması ve sektörel rüzgar/üretim gülü",
        "blocks": [
            {
                "id": "tech_power_curve_dev",
                "label": "Güç Eğrisi Performans Sapması Özeti",
                "desc": "Türbin bazlı güç eğrisi sapma (%) ve kayıp MWh özeti",
                "source": "daily_summary",
            },
            {
                "id": "tech_wind_rose",
                "label": "Hakim Rüzgar Yönü & Sektörel Üretim Dağılımı",
                "desc": "16 yönlü sektörel rüzgar frekansı ve üretim dağılımı (hafif özet)",
                "source": "scada",
            },
        ],
    },
    {
        "group_id": "operations",
        "title": "🏭 Operasyonel & Ekipman Kayıtları",
        "subtitle": "Majör komponent duruşları, şalt arıza/bakım ve trafo termal/DGA sağlık özeti",
        "blocks": [
            {
                "id": "ops_major_downtimes",
                "label": "Majör Komponent Duruşları Özeti",
                "desc": "Seçili santral ve dönemdeki majör arıza/derate kayıtları ve kayıp MWh",
                "source": "sqlite_major",
            },
            {
                "id": "ops_substation_outages",
                "label": "Şalt Arıza, Bakım & ENH Kesintileri",
                "desc": "154 kV / 34.5 kV şalt sahası ve ENH duruş kayıtları özeti",
                "source": "sqlite_substation",
            },
            {
                "id": "ops_transformer_health",
                "label": "Trafo Termal P95 & DGA Sağlık Özeti",
                "desc": "Trafo maksimum P95 sıcaklıkları ve son DGA yağ analizi özet tablosu",
                "source": "sqlite_thermal_dga",
            },
        ],
    },
]


BUILTIN_PRESETS: Dict[str, Dict[str, Any]] = {
    "Özet Performans Raporu": {
        "description": "Filo KPI, Performans Özeti, Enerji Şelalesi, Aylık Trend, Duruş Kategorileri ve YAT Özeti",
        "blocks": [
            "fleet_kpi_table",
            "fleet_prod_loss_chart",
            "perf_kpi_summary",
            "perf_waterfall",
            "perf_monthly_trend",
            "dt_category_dist",
            "curt_summary_chart",
        ],
        "formats": ["PDF", "HTML", "Excel"],
    },
    "Kapsamlı Santral Raporu": {
        "description": "Tüm performans, arıza, kısıntı ve operasyonel (Majör + Şalt + Trafo) özetler",
        "blocks": [
            "fleet_kpi_table",
            "fleet_prod_loss_chart",
            "perf_kpi_summary",
            "perf_waterfall",
            "perf_monthly_trend",
            "perf_turbine_ranking",
            "dt_category_dist",
            "dt_top_turbines",
            "curt_summary_chart",
            "ops_major_downtimes",
            "ops_substation_outages",
            "ops_transformer_health",
        ],
        "formats": ["PDF", "HTML", "Excel"],
    },
    "Arıza ve Bakım Raporu": {
        "description": "Türbin sıralaması, arıza/duruş kök nedenleri, performans sapması, majör ve şalt kayıtları",
        "blocks": [
            "perf_kpi_summary",
            "perf_turbine_ranking",
            "dt_category_dist",
            "dt_top_turbines",
            "dt_top_alarms",
            "tech_power_curve_dev",
            "ops_major_downtimes",
            "ops_substation_outages",
        ],
        "formats": ["PDF", "Excel"],
    },
}


def get_all_block_ids() -> List[str]:
    return [b["id"] for g in REPORT_GROUPS for b in g["blocks"]]


def get_block_map() -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for g in REPORT_GROUPS:
        for b in g["blocks"]:
            item = dict(b)
            item["group_id"] = g["group_id"]
            item["group_title"] = g["title"]
            out[b["id"]] = item
    return out
