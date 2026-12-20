"""
Unit tests for ACID SQLite WAL Repositories (Users & Actions) and Strict Security.
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu
"""
import os
import json
import uuid
import pytest
from auth.auth_manager import load_users, save_users, _get_user_db_conn
from utils.action_tracker import load_actions, save_actions, _get_actions_db_conn
from teams_notifier import _get_ssl_verify

def test_users_sqlite_wal_storage():
    """Kullanıcı veritabanının SQLite WAL modunda çalıştığını ve atomik yazıldığını doğrular."""
    with _get_user_db_conn() as conn:
        cursor = conn.execute("PRAGMA journal_mode;")
        mode = cursor.fetchone()[0]
        assert str(mode).lower() == "wal", f"Users journal mode WAL olmalı, mevcut: {mode}"

    users = load_users()
    assert isinstance(users, dict)
    assert len(users) > 0

    # Geçici test kullanıcısı ekle
    test_user_id = f"test_user_{uuid.uuid4().hex[:6]}"
    users[test_user_id] = {
        "name": "Birim Test Kullanıcısı",
        "password_hash": "hash123",
        "plant": "2 - Bandirma WPP",
        "email": "test@borusan.com",
        "phone": "-",
        "role": "Mühendis"
    }
    save_users(users)

    # SQLite'tan tekrar oku ve doğrula
    reloaded = load_users()
    assert test_user_id in reloaded
    assert reloaded[test_user_id]["name"] == "Birim Test Kullanıcısı"

    # Temizlik
    del users[test_user_id]
    save_users(users)
    assert test_user_id not in load_users()

def test_actions_sqlite_wal_storage():
    """Aksiyon veritabanının SQLite WAL modunda çalıştığını ve atomik yazıldığını doğrular."""
    with _get_actions_db_conn() as conn:
        cursor = conn.execute("PRAGMA journal_mode;")
        mode = cursor.fetchone()[0]
        assert str(mode).lower() == "wal", f"Actions journal mode WAL olmalı, mevcut: {mode}"

    actions = load_actions()
    assert isinstance(actions, list)

    # Geçici test aksiyonu ekle
    test_act_id = f"ACT-TEST-{uuid.uuid4().hex[:6].upper()}"
    test_act = {
        "id": test_act_id,
        "plant": "2 - Bandirma WPP",
        "turbines": ["T01"],
        "target_company": "Vestas (OEM)",
        "target_person": "Ahmet Yılmaz",
        "subject": "Birim Test Aksiyonu",
        "anomaly_type": "Power Curve",
        "status": "Açık",
        "impact_mwh": 12.5,
        "created_at": "2026-09-17 12:00"
    }
    actions.append(test_act)
    save_actions(actions)

    reloaded_actions = load_actions()
    found = any(a.get("id") == test_act_id for a in reloaded_actions)
    assert found is True, f"Eklenen aksiyon ({test_act_id}) SQLite'ta bulunmalıdır."

    # Temizlik
    actions = [a for a in actions if a.get("id") != test_act_id]
    save_actions(actions)
    assert not any(a.get("id") == test_act_id for a in load_actions())

def test_strict_ssl_enforcement(monkeypatch):
    """Teams bildirimlerinde güvensiz bypass'ın reddedildiğini ve strict SSL uygulandığını doğrular."""
    # Ortam değişkeni verilse dahi strict SSL False dönmemelidir; varsayılan doğrulama açık (True).
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("CURL_CA_BUNDLE", raising=False)
    monkeypatch.setenv("TEAMS_INSECURE_SKIP_VERIFY", "true")
    verify = _get_ssl_verify()
    assert verify is True, f"Strict SSL varsayılanı True olmalı, mevcut: {verify!r}"
    assert verify is not False

def test_manual_anomalies_sqlite_wal_storage():
    """Manuel anomali deposunun SQLite WAL modunda çalıştığını ve atomik yazıldığını doğrular."""
    from utils.anomaly_manager import load_manual_anomalies, save_manual_anomaly, delete_manual_anomaly, _get_db

    with _get_db() as conn:
        cursor = conn.execute("PRAGMA journal_mode;")
        mode = cursor.fetchone()[0]
        assert str(mode).lower() == "wal", f"Anomalies journal mode WAL olmalı, mevcut: {mode}"

    # Yeni anomali kaydet
    rec = save_manual_anomaly(
        plant="2 - Bandirma WPP",
        turbine="WTG99",
        category="Blade Pitch",
        diagnosis="Test Tanı",
        action="Test Aksiyon",
        impact_mwh=15.2,
        deviation_desc="3.5° Test Sapma",
        severity="Yüksek",
        detected_by="Birim Test"
    )
    rec_id = rec["id"]
    assert rec_id.startswith("MAN-")

    # SQLite'tan oku ve doğrula
    loaded = load_manual_anomalies("2 - Bandirma WPP")
    found = [a for a in loaded if a.get("id") == rec_id]
    assert len(found) == 1
    assert found[0]["turbine"] == "WTG99"
    assert found[0]["impact_mwh"] == 15.2

    # Silme ve temizlik
    deleted = delete_manual_anomaly(rec_id)
    assert deleted is True
    assert not any(a.get("id") == rec_id for a in load_manual_anomalies("2 - Bandirma WPP"))

