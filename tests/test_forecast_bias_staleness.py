# -*- coding: utf-8 -*-
"""Bias matrisi bayatlık bekçisi (kaynak düzeyi sözleşme testi).

get_or_create_bias_matrix, SCADA/tahmin logu matristen yeniyse `is_outdated`
hesaplıyordu ancak erken dönüş bu bayrağı KULLANMIYORDU; bayat matris
(yanlış rüzgar kolonuyla eğitilmiş) süresiz servis ediliyordu.

Bu test, erken dönüşün bayatlık koşulunu kaybetmesini engeller.
"""
import inspect

from services import forecast_service


def test_bias_erken_donus_bayatliga_bakiyor():
    src = inspect.getsource(forecast_service.get_or_create_bias_matrix)
    # Bayatlık hesaplanıyor olmalı
    assert "is_outdated" in src
    # Erken dönüş (önbellekten servis) bayatlığı dikkate almalı
    assert "not force_recalc and not is_outdated and os.path.exists(bias_file)" in src, (
        "Önbellekten erken dönüş is_outdated'i yok sayıyor; "
        "bayat matris sonsuza kadar servis edilir."
    )


def test_bias_ruzgar_kolonu_merkezi_cozumleyici():
    src = inspect.getsource(forecast_service.get_or_create_bias_matrix)
    assert "resolve_wind_speed_col" in src
