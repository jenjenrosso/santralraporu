# -*- coding: utf-8 -*-
"""domain.power_curve_rules — kurulum_kiti'nden taşınan eğri kuralları.

Amaç: kurulum sihirbazı kaldırılsa bile master_data_audit'in eğri denetimi
aynı kurallarla, sessiz yedek olmadan çalışmaya devam etsin.
"""
import pytest

from domain.power_curve_rules import (
    PowerCurveRuleError,
    validate_power_curve_points,
    validate_curve_coverage,
)
from services.master_data_audit import _kur_firma_egri_dogrula


def test_gecerli_egri_sirali_ve_gruplu():
    out = validate_power_curve_points([
        ("PC1", "5.0", "300"),
        ("PC1", "3,5", "65"),      # ondalık virgül kabul
        ("PC2", "4.0", "120"),
        ("PC2", "3.0", "18"),
    ], "test")
    assert out["PC1"] == [(3.5, 65.0), (5.0, 300.0)]
    assert out["PC2"] == [(3.0, 18.0), (4.0, 120.0)]


def test_sayi_olmayan_deger_hata_verir():
    with pytest.raises(PowerCurveRuleError, match="sayi olmali"):
        validate_power_curve_points([("PC1", "abc", "10"), ("PC1", "5", "20")], "test")


def test_negatif_deger_hata_verir():
    with pytest.raises(PowerCurveRuleError, match="negatif"):
        validate_power_curve_points([("PC1", "-1", "10"), ("PC1", "5", "20")], "test")


def test_tek_nokta_hata_verir():
    with pytest.raises(PowerCurveRuleError, match="en az 2 nokta"):
        validate_power_curve_points([("PC1", "3.0", "18")], "test")


def test_tekrar_eden_ruzgar_hata_verir():
    with pytest.raises(PowerCurveRuleError, match="tekrar eden ruzgar"):
        validate_power_curve_points([("PC1", "3.0", "18"), ("PC1", "3.0", "20")], "test")


def test_bos_girdi_hata_verir():
    with pytest.raises(PowerCurveRuleError, match="en az bir egri noktasi"):
        validate_power_curve_points([], "test")


def test_kapsam_dogurlamasi_eksik_kodu_yakalar():
    with pytest.raises(PowerCurveRuleError, match="egrisi yok"):
        validate_curve_coverage({"PC1": []}, {"PC1", "PC9"}, "test")
    validate_curve_coverage({"PC1": []}, {"PC1"}, "test")  # hata fırlatmamalı


def test_audit_yeni_kural_kaynagini_kullaniyor():
    dogrula = _kur_firma_egri_dogrula()
    # Sessiz yedek (None) yok; her zaman gerçek doğrulama döner.
    assert dogrula is validate_power_curve_points
    with pytest.raises(PowerCurveRuleError):
        dogrula([("PC1", "3.0", "18")], "denetim")
