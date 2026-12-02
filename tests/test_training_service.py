"""
Unit tests for services.training_service
"""

import os
import tempfile
import pytest
from services.training_service import (
    load_certificates,
    save_certificates,
    load_training_plans,
    save_training_plans,
    get_schedule_config,
    save_schedule_config,
    calculate_next_run,
    determine_cert_status
)

def test_determine_cert_status():
    assert determine_cert_status(-5) == "🔴 Süresi Doldu"
    assert determine_cert_status(10) == "🟠 Kritik (<30 Gün)"
    assert determine_cert_status(45) == "🟡 Yaklaşıyor (<90 Gün)"
    assert determine_cert_status(120) == "🟢 Geçerli"

def test_cert_and_plan_roundtrip():
    with tempfile.TemporaryDirectory() as tmp_dir:
        c_file = os.path.join(tmp_dir, "certs.json")
        p_file = os.path.join(tmp_dir, "plans.json")

        assert load_certificates(c_file) == []
        data = [{"id": 1, "personel": "Ali Veli", "egitim_adi": "GWO BST"}]
        assert save_certificates(data, c_file) is True
        loaded = load_certificates(c_file)
        assert len(loaded) == 1
        assert loaded[0]["personel"] == "Ali Veli"

        assert load_training_plans(p_file) == []
        p_data = [{"id": 101, "personel": "Ali Veli", "durum": "📅 Planlandı"}]
        assert save_training_plans(p_data, p_file) is True
        loaded_p = load_training_plans(p_file)
        assert len(loaded_p) == 1
        assert loaded_p[0]["durum"] == "📅 Planlandı"

def test_schedule_config_roundtrip():
    with tempfile.TemporaryDirectory() as tmp_dir:
        s_file = os.path.join(tmp_dir, "sched.json")
        cfg = get_schedule_config(s_file)
        assert cfg["enabled"] is True
        cfg["hour"] = 10
        assert save_schedule_config(cfg, s_file) is True
        cfg2 = get_schedule_config(s_file)
        assert cfg2["hour"] == 10

        target, target_str, days, hours, mins, secs = calculate_next_run(cfg2)
        assert target is not None
        assert isinstance(target_str, str)
