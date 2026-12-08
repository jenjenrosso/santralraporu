"""
Vektörleştirme Golden-Parity Testleri (Faz 0 kilidi)
----------------------------------------------------
Gelecekteki iterrows/apply -> numpy/pandas dönüşümlerinin SONUCU
değiştirmediğini kanıtlayacak taban çizgisi. Yalnızca MEVCUT
davranışı mühürler; üretim koduna dokunmaz.

Kapsanan dönüşüm hedefleri:
- services/wind_prep_service.py:177  (apply(get_sector_angle) -> numpy)
- calculators/losses.py:99-137      (iterrows + round(...,1))
- loaders/event_processor.py:347     (apply(axis=1) oranlama + round)
"""
import numpy as np
import pandas as pd
import pytest

from services.wind_prep_service import get_sector_angle
from calculators.losses import integrate_power_series_kwh, integrate_power_series_mwh


SECTOR_ANGLES = np.linspace(0, 337.5, 16)


def _vector_sector(deg_series: pd.Series) -> pd.Series:
    """Referans vektör formül (gelecekteki実装 ile birebir olmalı).

    NaN korunur (M6, 09.12.2026 kullanıcı onaylı); skaler yolla parite korunur.
    """
    out = pd.Series(np.full(len(deg_series), np.nan), index=deg_series.index, dtype=float)
    mask = deg_series.notna()
    d = deg_series[mask] % 360
    idx = (np.floor((d + 11.25) / 22.5) % 16).astype(int)
    out[mask] = SECTOR_ANGLES[idx.to_numpy()]
    return out


def test_sector_mapping_full_range_parity():
    """0-359 + negatif + 360-üstü + NaN: skaler ve vektör yol aynı sonucu vermeli."""
    degs = list(range(0, 360)) + [-10.0, -0.5, 360.0, 370.5, 720.25, float("nan"), None]
    s = pd.Series(degs, dtype="float64")
    expected = pd.Series([get_sector_angle(d, SECTOR_ANGLES) for d in s], dtype=float)
    got = _vector_sector(s)
    pd.testing.assert_series_equal(got, expected, check_names=False)
    # NaN/None korunur (Kuzey/0.0 uydurulmaz — M6, 09.12.2026 kullanıcı onaylı);
    # skaler ve vektör yol hâlâ birebir aynı sonucu verir.
    assert pd.isna(got.iloc[-2]) and pd.isna(got.iloc[-1])


def test_sector_mapping_boundaries():
    """Sektör sınırları (11.25 katları) golden değerler."""
    cases = {0.0: 0.0, 11.24: 0.0, 11.25: 22.5, 33.75: 45.0, 348.75: 0.0, 359.9: 0.0}
    for deg, want in cases.items():
        assert get_sector_angle(deg, SECTOR_ANGLES) == want


def test_energy_integral_regular_series():
    """Düzenli 10 dk seride Riemann toplamı = sum(P) * 10/60."""
    power = pd.Series([1000.0, 2000.0, 1500.0, 0.0])
    ts = pd.date_range("2026-01-01", periods=4, freq="10min")
    assert integrate_power_series_kwh(power, ts) == pytest.approx((4500.0) * (10.0 / 60.0))
    assert integrate_power_series_mwh(power, ts) == pytest.approx(4500.0 * (10.0 / 60.0) / 1000.0)


def test_energy_integral_irregular_dt_is_clipped():
    """dt [0.01, 1.0] saate kırpılır: 3 saat -> 1.0h tavanı; ilk dilim medyan dt alır."""
    power = pd.Series([600.0, 600.0, 600.0])
    ts = pd.to_datetime(["2026-01-01 00:00", "2026-01-01 00:05", "2026-01-01 03:05"])
    # dt ham: [5dk=0.0833h, 3h->1.0h]; ilk dilim = medyan(0.0833, 1.0) = 0.5417
    got = integrate_power_series_kwh(power, ts)
    assert got == pytest.approx(600.0 * (0.5416667 + 0.0833333 + 1.0))


def test_energy_integral_empty_and_single():
    """Boş seri 0; tekil/zamansız seri default dt kullanır."""
    assert integrate_power_series_kwh(pd.Series([], dtype=float)) == 0.0
    assert integrate_power_series_kwh(pd.Series([1000.0])) == pytest.approx(1000.0 * (10.0 / 60.0))


def test_round_half_even_documented():
    """KRİTİK: Python round() ile pandas .round() BİREBİR AYNI DEĞİLDİR.

    Golden bulgu: round(2.45, 1) == 2.5 iken pd.Series([2.45]).round(1) == 2.4.
    Sebep: ikili kayan-nokta temsili (2.45 -> 2.4500000000000001776).
    Sonuç: iterrows içindeki round(x, 1) -> vektör .round(1) dönüşümü
    KÖRÜ KÖRÜNE YAPILAMAZ; Faz 3'te her kolon için bu test genişletilecek.
    """
    assert round(2.45, 1) == 2.5
    assert float(pd.Series([2.45]).round(1).iloc[0]) == 2.4
    assert round(2.25, 1) == 2.2  # yarı-değer çifte yuvarlanır (bankacı kuralı)


def test_event_clip_proration_golden():
    """Kırpma oranlaması golden: tam/taşan/sıfır-süreli satırlar (df_scada yok)."""
    from loaders.event_processor import filter_and_clip_event_data

    df = pd.DataFrame({
        "Time from": pd.to_datetime(["2026-01-01 10:00", "2026-01-01 09:00", "2026-01-01 10:00"]),
        "Time to": pd.to_datetime(["2026-01-01 11:00", "2026-01-01 11:00", "2026-01-01 10:00"]),
        "Turbine": ["T01", "T01", "T01"],
        "Lost kWh": [600.0, 1200.0, 100.0],
        "Calculated Lost kWh (Selected)": [60.05, 120.05, 10.05],
    })
    out = filter_and_clip_event_data(df, "2026-01-01 10:00", "2026-01-01 10:00")
    out = out.reset_index(drop=True)
    # R1: 60dk->60dk aynen; R2: 120dk->60dk yarı; R3: 0dk->0
    assert list(out["Duration (Min)"]) == [60.0, 60.0, 0.0]
    assert list(out["Lost kWh"]) == [600.0, 600.0, 0.0]
    # round(x,1) Python semantiği: 60.05->60.1? değil: 60.05*1.0=60.05 -> round=60.1? float 60.04999.. -> 60.0
    assert list(out["Calculated Lost kWh (Selected)"]) == [
        round(60.05 * 1.0, 1), round(120.05 * 0.5, 1), round(10.05 * 0.0, 1),
    ]


def test_sector_mapping_production_helper_parity():
    """Üretimdeki vector_sector_angles, skaler get_sector_angle ile birebir aynı olmalı."""
    from services.wind_prep_service import vector_sector_angles, get_sector_angle as scalar

    sector_angles = np.linspace(0, 337.5, 16)
    degs = list(range(0, 360)) + [-10.0, 370.5, float("nan")]
    s = pd.Series(degs, dtype="float64")
    expected = pd.Series([scalar(d, sector_angles) for d in s], dtype=float)
    pd.testing.assert_series_equal(vector_sector_angles(s, sector_angles), expected, check_names=False)
    # Sayısal-olmayan girdiler NaN'e düşer ve NaN korunur (0.0 uydurulmaz).
    mixed = pd.to_numeric(pd.Series([45.0, "bozuk", None], dtype=object), errors="coerce")
    got = vector_sector_angles(mixed, sector_angles)
    assert got.iloc[0] == 45.0
    assert pd.isna(got.iloc[1]) and pd.isna(got.iloc[2])
