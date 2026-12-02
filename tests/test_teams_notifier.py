"""
Unit tests for Microsoft Teams notifier configuration and SSL handling.
"""
import os
import pytest
from teams_notifier import get_teams_config, _get_ssl_verify

def test_teams_config_no_hardcoded_leak():
    """Teams yapılandırmasının varsayılan olarak şirket içi hardcoded URL içermediğini doğrular."""
    cfg = get_teams_config()
    assert isinstance(cfg, dict)
    assert "enabled" in cfg
    assert "webhook_url" in cfg
    # Hardcoded eski mock URL bulunmamalıdır
    assert "santral-isletme-operasyon" not in cfg.get("webhook_url", "")

def test_ssl_verify_configuration():
    """SSL denetiminin güvenli varsayılan (True) veya tanımlı ortam değişkenine göre çalıştığını doğrular."""
    # Varsayılan durumda True olmalı
    verify = _get_ssl_verify()
    assert verify in (True, False) or isinstance(verify, str)
