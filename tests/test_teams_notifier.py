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

def test_ssl_verify_configuration(monkeypatch):
    """SSL denetiminin güvenli varsayılan (True) veya mevcut CA sertifika yoluna göre çalıştığını doğrular."""
    orig_ca = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("CURL_CA_BUNDLE")
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("CURL_CA_BUNDLE", raising=False)

    # Varsayılan durumda SSL doğrulaması kapalı değil, True olmalı.
    assert _get_ssl_verify() is True

    # Kurumsal CA paketi tanımlıysa boş olmayan ve mevcut bir dosya yolu olmalı.
    if orig_ca:
        assert isinstance(orig_ca, str) and orig_ca.strip()
        assert os.path.isfile(orig_ca)
        monkeypatch.setenv("REQUESTS_CA_BUNDLE", orig_ca)
        assert _get_ssl_verify() == orig_ca
