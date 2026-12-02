# -*- coding: utf-8 -*-
"""KPI fizik bekçisi testleri.

Amaç: 02.12.2026'daki bozuk ekranın (Possible Power 5,4 MWh / Overperf
226.713,5 MWh) bir daha uyarısız basılamaması.
Bekçi yalnızca uyarır; hiçbir KPI değerini değiştirmez (no-fudging).
"""
from services.kpi_engine import evaluate_kpi_sanity


# 02.12.2026 Bandırma ekranındaki bozuk kombinasyon
BOZUK = {
    "prod_mwh": 226269.0,
    "theo_mwh": 5.4,
    "overperf_mwh": 226713.5,
    "total_loss_mwh": 1.7,
    "oem_poss_mwh": 249122.0,
    "internal_cons_mwh": 453.2,
}

# Rüzgar kolonu düzeltmesi sonrası aynı santralin sağlıklı değerleri
SAGLIKLI = {
    "prod_mwh": 226269.0,
    "theo_mwh": 243777.0,
    "overperf_mwh": 10480.8,
    "total_loss_mwh": 27540.6,
    "oem_poss_mwh": 249122.0,
    "internal_cons_mwh": 448.22,
}


def _codes(issues):
    return {i["code"] for i in issues}


def test_bozuk_ekran_kritik_uyari_uretir():
    issues = evaluate_kpi_sanity(BOZUK)
    assert "THEO_COLLAPSED" in _codes(issues)
    kritik = [i for i in issues if i["severity"] == "critical"]
    assert kritik, "Possible Power < 0.5 x Üretim kritik uyarı vermeli"


def test_bozuk_ekran_oem_ve_overperf_uyarilari():
    codes = _codes(evaluate_kpi_sanity(BOZUK))
    assert "THEO_OEM_DIVERGENCE" in codes   # 5,4 vs 249.122 -> %100 sapma
    assert "OVERPERF_EXCESSIVE" in codes    # overperf = brüt üretim


def test_saglikli_degerler_uyari_uretmez():
    issues = evaluate_kpi_sanity(SAGLIKLI)
    assert issues == [], f"Sağlıklı KPI'da yanlış alarm var: {issues}"


def test_veri_yoksa_alarm_uretilmez():
    assert evaluate_kpi_sanity({}) == []
    assert evaluate_kpi_sanity({"prod_mwh": 0, "theo_mwh": 0}) == []


def test_nan_ve_none_girdisi_guvenli():
    issues = evaluate_kpi_sanity({
        "prod_mwh": float("nan"), "theo_mwh": None,
        "overperf_mwh": "bozuk", "total_loss_mwh": None,
    })
    assert issues == []


def test_enerji_bilancosu_aciksa_uyarir():
    k = dict(SAGLIKLI)
    k["total_loss_mwh"] = 1000.0  # bir kova eksik kalmış gibi
    assert "ENERGY_BALANCE_OPEN" in _codes(evaluate_kpi_sanity(k))


def test_overperf_yuzde_15_ustu_uyarir():
    k = dict(SAGLIKLI)
    k["overperf_mwh"] = 0.20 * k["theo_mwh"]
    assert "OVERPERF_EXCESSIVE" in _codes(evaluate_kpi_sanity(k))


def test_bekci_degerleri_degistirmez():
    k = dict(BOZUK)
    kopya = dict(k)
    evaluate_kpi_sanity(k)
    assert k == kopya, "Bekçi girdi sözlüğünü değiştirmemeli (no-fudging)"
