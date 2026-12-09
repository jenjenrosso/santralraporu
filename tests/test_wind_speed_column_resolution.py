# -*- coding: utf-8 -*-
"""Rüzgar hızı kolonu seçim regresyon testleri.

Hata (02.12.2026): Ham `Ambient WindSpeed Avg.` kolonu wideclean ile kaldırılınca
`daily_summary_builder` rüzgar hızı yerine `Ambient WindSpeed StdDev`
(rüzgar hızının STANDART SAPMASI) kolonunu seçti. Theo ~0'a çöktü, Overperf
brüt üretime eşitlendi ve tüm kayıp kovaları sıfırlandı
(Bandırma: Possible 5,4 MWh / Overperf 226.713,5 MWh).
"""
import pandas as pd

from loaders.column_resolver import resolve_wind_speed_col


# Bandırma scada.parquet kolon sırasının birebir kopyası (wideclean sonrası)
BANDIRMA_COLS = [
    "PCTimeStamp", "Turbine",
    "Ambient WindDir Relative Avg.",
    "Ambient WindSpeed StdDev",           # <- eski kod bunu seçiyordu
    "Blades PitchAngle Avg.", "Blades PitchAngle StdDev",
    "Grid Production PossiblePower Avg.",
    "ActivePower_kW", "WindSpeed_ms", "WindDir_deg", "AmbientTemp_C",
]


def test_canonical_column_wins_regardless_of_order():
    assert resolve_wind_speed_col(BANDIRMA_COLS) == "WindSpeed_ms"


def test_stddev_never_selected_without_canonical():
    cols = [c for c in BANDIRMA_COLS if c != "WindSpeed_ms"]
    # Kanonik yok; ham Avg. de yok -> StdDev seçilmemeli.
    assert resolve_wind_speed_col(cols) is None


def test_raw_average_column_used_when_canonical_missing():
    cols = ["PCTimeStamp", "Ambient WindSpeed StdDev", "Ambient WindSpeed Avg."]
    assert resolve_wind_speed_col(cols) == "Ambient WindSpeed Avg."


def test_average_preferred_over_unlabelled_candidate():
    cols = ["Turbine", "Wind Speed", "Ambient WindSpeed StdDev"]
    assert resolve_wind_speed_col(cols) == "Wind Speed"


def test_direction_and_std_columns_excluded():
    cols = ["Ambient WindDir Relative Avg.", "Ambient WindSpeed StdDev", "WindDir_deg"]
    assert resolve_wind_speed_col(cols) is None


def test_empty_and_none_input_safe():
    assert resolve_wind_speed_col([]) is None
    assert resolve_wind_speed_col(None) is None


def test_pandas_index_input_supported():
    # pd.Index `or []` ile bool() hatası veriyordu; kabul edilmeli.
    assert resolve_wind_speed_col(pd.Index(BANDIRMA_COLS)) == "WindSpeed_ms"


def test_daginik_ruzgar_tespitleri_merkezi_cozumleyiciyi_kullanir():
    """Hiçbir modül kendi 'windspeed içeren ilk kolon' heuristiğini yazmasın.

    02.12.2026: daily_summary StdDev'i, forecast_service ise rüzgar YÖNÜNÜ
    ('Ambient WindDir Relative Avg.') rüzgar hızı sanıyordu.
    """
    from pathlib import Path

    kok = Path(__file__).resolve().parent.parent
    moduller = [
        "loaders/daily_summary_builder.py",
        "calculators/imputation.py",
        "services/forecast_service.py",
        "services/forecast_realization.py",
        "views_forecast/3_Tahmin_ve_Gerceklesen_Dogrulama.py",
        "views/components/tab_rca.py",
    ]
    for modul in moduller:
        kaynak = (kok / modul).read_text(encoding="utf-8")
        # PAKET 6: resolve_scada_columns, resolve_wind_speed_col'e delege eder
        # (loaders/column_resolver: wind_col = resolve_wind_speed_col(cols)).
        assert ("resolve_wind_speed_col" in kaynak or "resolve_scada_columns" in kaynak), f"{modul} merkezi çözümleyiciyi kullanmıyor"
        assert "wind_plot" not in kaynak, f"{modul} rüzgar yönünü hız sanan eski deseni içeriyor"


def test_theoretical_power_is_not_degenerate_with_selected_column():
    """Seçilen kolonla hesaplanan teorik güç, üretimle aynı büyüklükte olmalı.

    StdDev seçilirse bu oran ~0'a düşer; test tam da bu çökmeyi yakalar.
    """
    import numpy as np

    wind = pd.Series([4.0, 6.0, 8.0, 10.0, 12.0])
    df = pd.DataFrame({
        "Ambient WindSpeed StdDev": [0.4, 0.6, 0.8, 1.0, 1.2],
        "WindSpeed_ms": wind,
    })
    col = resolve_wind_speed_col(df.columns)
    curve_w = np.array([0.0, 3.0, 5.0, 8.0, 12.0, 25.0])
    curve_p = np.array([0.0, 0.0, 200.0, 900.0, 2000.0, 2000.0])
    theo = np.interp(df[col].to_numpy(), curve_w, curve_p)
    assert theo.sum() > 1000.0, f"Teorik güç dejenere: {theo.sum()} (kolon={col})"
