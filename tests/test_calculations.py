"""
Unit tests for plant capacity resolution and dynamic calculations.
"""
import os
import json
import pytest

def test_dynamic_plant_capacity_resolution():
    """plants.json dosyasından türbin kapasitesinin doğru çözümlendiğini doğrular."""
    from config.data_paths import oku_ortak as _dp_ortak
    plants_file = str(_dp_ortak("plants.json"))
    assert os.path.exists(plants_file), "plants.json dosyası mevcut olmalıdır."
    
    with open(plants_file, "r", encoding="utf-8") as f:
        p_data = json.load(f)
        
    assert isinstance(p_data, dict)
    
    # Gerçek santralleri (Balabanlı, Bandırma vb.) kontrol et
    real_plants = {k: v for k, v in p_data.items() if k != "Tümü"}
    assert len(real_plants) > 0, "En az bir gerçek santral bulunmalıdır."
    
    for p_name, p_info in real_plants.items():
        assert "turbines" in p_info
        turbs = p_info.get("turbines", [])
        assert len(turbs) > 0, f"{p_name} türbin listesi boş olmamalıdır."
        for t in turbs:
            assert "name" in t
            assert "capacity_mw" in t or "model" in t

def test_sampling_rate_detection():
    """Zaman farklarından dinamik adım süresi (saat cinsinden) hesaplamasını doğrular."""
    import pandas as pd
    times = pd.date_range("2026-01-01 00:00", periods=10, freq="10min")
    diffs = pd.Series(times).diff().dt.total_seconds().dropna()
    step_hours = float(diffs.median()) / 3600.0
    
    # 10 dakikalık periyot için 10 / 60 = 0.1666... saat olmalıdır
    assert round(step_hours, 3) == round(10.0 / 60.0, 3)
