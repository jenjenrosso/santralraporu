"""Butce servisi testleri (saf hesap; gercek dosyaya dokunulmaz)."""
import pandas as pd

import services.budget_service as bs


def _daily():
    rows = []
    for d in range(1, 32):
        rows.append({'Date': pd.Timestamp(f'2026-01-{d:02d}'), 'Turbine': 'T1',
                     'Prod_Clip_MWh': 10.0})
    for d in range(1, 29):
        rows.append({'Date': pd.Timestamp(f'2026-02-{d:02d}'), 'Turbine': 'T1',
                     'Prod_Clip_MWh': 20.0})
    return pd.DataFrame(rows)


def test_distribution_proportional_and_period_total(monkeypatch, tmp_path):
    monkeypatch.setattr(bs, 'BUDGET_FILE_PATH', str(tmp_path / 'b.json'))
    assert bs.save_budget_targets({'P': {'2026': 12000.0}})
    assert bs.get_annual_budget('P', 2026) == 12000.0
    dist, total = bs.get_monthly_budget_distribution('P', 2026, _daily())
    # Döngüsel dağıtım kaldırıldı (09.12.2026 kullanıcı onaylı): bütçe gerçekleşen
    # üretime ORANTILI DEĞİL, kapsanan gün / yıldaki gün oranıyla dağıtılır.
    # Ocak 31 gün -> 12000*31/365, Şubat 28 gün -> 12000*28/365.
    assert abs(dist['2026-01'] - 12000.0 * 31 / 365.0) < 1e-9
    assert abs(dist['2026-02'] - 12000.0 * 28 / 365.0) < 1e-9
    assert abs(total - 12000.0 * 59 / 365.0) < 1e-9
    assert abs(sum(dist.values()) - total) < 1e-9


def test_zero_budget_returns_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(bs, 'BUDGET_FILE_PATH', str(tmp_path / 'b.json'))
    assert bs.save_budget_targets({})
    assert bs.get_annual_budget('P', 2026) == 0.0
    dist, total = bs.get_monthly_budget_distribution('P', 2026, _daily())
    assert dist == {} and total == 0.0


def test_empty_daily_equal_split(monkeypatch, tmp_path):
    monkeypatch.setattr(bs, 'BUDGET_FILE_PATH', str(tmp_path / 'b.json'))
    assert bs.save_budget_targets({'P': {'2026': 12000.0}})
    dist, total = bs.get_monthly_budget_distribution('P', 2026, pd.DataFrame())
    assert len(dist) == 12
    assert abs(total - 12000.0) < 1e-9
    assert all(abs(v - 1000.0) < 1e-9 for v in dist.values())


def test_waterfall_bridge_identity():
    # Sayfadaki kopru kimligi: butce - durus - kisinti - under + over + kalinti == gerceklesen.
    budget, down, curt, under, over, actual = 2000.0, 120.0, 30.0, 200.0, 25.0, 1500.0
    residual = actual - (budget - down - curt - under + over)
    assert abs((budget - down - curt - under + over + residual) - actual) < 1e-9
    # Kalinti, olculmeyen ruzgar+model farkini tasir (isaretli olabilir).
    assert residual == actual - budget + down + curt + under - over
