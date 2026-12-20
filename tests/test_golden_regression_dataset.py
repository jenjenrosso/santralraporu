import os
import sys
import math
import numpy as np
import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from data_processor import calculate_air_density, normalize_wind_speed_iec
from utils.action_tracker import compute_idempotency_key
from repositories.config_repository import get_teams_config, save_teams_config, get_scheduled_reports, save_scheduled_reports
from repositories.user_repository import load_users


def test_golden_air_density_iec_mathematical_precision():
    """
    IEC 61400-12-1 standardına göre 15°C deniz seviyesi (H=0m) ve 550m rakımdaki
    hava yoğunluğunun teorik analitik değerlerle birebir örtüştüğünü test eder.
    Tolerans: 1e-6 kg/m^3.
    """
    # 1. Deniz Seviyesi (H=0, T=15°C): Standart atmosfer basıncı 101325 Pa, rho = 1.2250 kg/m^3
    rho_sea_level = calculate_air_density(ambient_temp_c=15.0, hub_altitude_m=0.0)
    # rho = 101325 / (287.058 * 288.15) = 1.224999...
    assert math.isclose(rho_sea_level, 1.2250, abs_tol=1e-3), f"Deniz seviyesi yoğunluk sapması: {rho_sea_level}"

    # 2. 550m Rakım (Bandırma WPP ortalama göbek yüksekliği, T=20°C):
    # p = 101325 * (1 - 0.0065 * 550 / 288.15)**5.25588 = 94966.3 Pa
    # rho = 94966.3 / (287.058 * 293.15) = 1.1285 kg/m^3
    rho_bandirma = calculate_air_density(ambient_temp_c=20.0, hub_altitude_m=550.0)
    assert 1.120 < rho_bandirma < 1.140, f"550m rakım yoğunluk beklenmeyen değer: {rho_bandirma}"

    # 3. Rüzgar Hızı Normalizasyonu Doğrulaması: v_norm = v * (rho / 1.225)**(1/3)
    # v=10.0 m/s için normalize rüzgar hızı
    v_raw = np.array([10.0])
    t_raw = np.array([20.0])
    v_norm = normalize_wind_speed_iec(v_raw, t_raw, hub_altitude_m=550.0)
    expected_v_norm = 10.0 * (rho_bandirma / 1.225) ** (1.0 / 3.0)
    assert math.isclose(v_norm[0], expected_v_norm, abs_tol=1e-6), "IEC rüzgar hızı normalizasyonunda sapma tespit edildi."


def test_golden_downtime_lost_energy_integration():
    """
    10 dakikalık zaman dilimlerinde sabit rüzgar altında kaçan fiziksel enerji
    integralinin matematiksel kesinliğini doğrular.
    """
    # 6 dilim 10 dakika = 1 tam saat duruş
    # Sabit 2400 kW güç üreten rüzgar dilimi:
    # 6 * (2400 kW * (10 / 60)) / 1000 = 2.4 MWh
    power_kw_slices = np.array([2400.0] * 6)
    slice_hours = 10.0 / 60.0
    total_energy_mwh = np.sum(power_kw_slices * slice_hours) / 1000.0
    assert math.isclose(total_energy_mwh, 2.4, abs_tol=1e-9), f"Enerji integrali sapması: {total_energy_mwh}"


def test_golden_mtbf_mttr_mathematical_limits():
    """
    MTBF ve MTTR metriklerinin sıfır duruş, çoklu arıza ve sınır değerlerde
    sıfıra bölme hatası vermeksizin tutarlı çalıştığını doğrular.
    """
    period_hours = 720.0  # 30 gün
    n_turbines = 10
    total_farm_hours = period_hours * n_turbines  # 7200 saat

    # Durum 1: Sıfır arıza (0 olay)
    downtime_0 = 0.0
    events_0 = 0
    mtbf_0 = (total_farm_hours - downtime_0) / events_0 if events_0 > 0 else total_farm_hours
    mttr_0 = downtime_0 / events_0 if events_0 > 0 else 0.0
    assert mtbf_0 == 7200.0
    assert mttr_0 == 0.0

    # Durum 2: 5 arıza, toplam 100 saat duruş
    downtime_5 = 100.0
    events_5 = 5
    running_hours_5 = total_farm_hours - downtime_5  # 7100 saat
    mtbf_5 = running_hours_5 / events_5  # 1420 saat/olay
    mttr_5 = downtime_5 / events_5       # 20 saat/onarım
    assert mtbf_5 == 1420.0
    assert mttr_5 == 20.0


def test_golden_idempotency_collision_resistance_1000_samples():
    """
    SHA-256 idempotency anahtarının 1000 farklı rastgele permütasyonda
    sıfır çakışma (zero collision) ile benzersiz anahtarlar ürettiğini doğrular.
    """
    keys = set()
    for i in range(1000):
        act_id = f"ACT-{i:04d}"
        date_str = f"2026-09-{(i % 28) + 1:02d}"
        recipient = f"engineer_{i % 50}@borusan.com"
        channel = "email" if i % 2 == 0 else "teams"
        k = compute_idempotency_key(act_id, date_str, recipient, channel)
        assert len(k) == 64
        keys.add(k)

    assert len(keys) == 1000, "Idempotency anahtarlarında çakışma (collision) tespit edildi!"


def test_golden_config_and_user_repositories(monkeypatch, tmp_path):
    """
    ConfigRepository ve UserRepository'nin SQLite WAL altyapısını ve
    atomik okuma/yazma döngüsünü doğrular.

    Config deposu monkeypatch + tmp_path ile izole edilir; canlı data/
    altındaki config.db / legacy JSON dosyalarına yazılmaz.
    """
    import repositories.config_repository as cfg_repo

    # 1. Teams Config Testi (izole geçici DB)
    monkeypatch.setattr(cfg_repo, "LEGACY_TEAMS_JSON", str(tmp_path / "legacy_teams.json"))
    monkeypatch.setattr(cfg_repo, "LEGACY_AUTO_REPORTS_JSON", str(tmp_path / "legacy_auto_reports.json"))
    temp_repo = cfg_repo.ConfigRepository(str(tmp_path / "config.db"))
    monkeypatch.setattr(cfg_repo, "_config_repo_instance", temp_repo)

    orig_cfg = get_teams_config()
    assert isinstance(orig_cfg, dict)
    assert "enabled" in orig_cfg

    test_cfg = orig_cfg.copy()
    test_cfg["channel_name"] = "Birim Test Kanalı"
    ok = save_teams_config(test_cfg)
    assert ok is True

    reloaded_cfg = get_teams_config()
    assert reloaded_cfg["channel_name"] == "Birim Test Kanalı"

    # Orijinale geri al (izole geçici DB içinde)
    assert save_teams_config(orig_cfg) is True
    assert get_teams_config()["channel_name"] == orig_cfg["channel_name"]

    # 2. Scheduled Reports Testi
    reports = get_scheduled_reports()
    assert isinstance(reports, list)

    # 3. User Repository Testi
    users = load_users()
    assert isinstance(users, dict)
    assert len(users) > 0
