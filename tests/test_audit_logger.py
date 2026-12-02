"""
Unit tests for ACID SQLite WAL Audit Logger.
"""
import os
import uuid
import pytest
from audit_logger import init_db, log_activity, load_audit_logs, get_connection

def test_audit_db_initialization():
    """Veritabanı bağlantısının WAL modunda ve doğru şemayla açıldığını doğrular."""
    init_db()
    with get_connection() as conn:
        cursor = conn.execute("PRAGMA journal_mode;")
        mode = cursor.fetchone()[0]
        assert str(mode).lower() == "wal", f"Journal mode WAL olmalı, mevcut: {mode}"

def test_log_activity_and_retrieval():
    """Yeni log ekleme ve benzersiz ID ile geri okuma doğrulaması."""
    test_id_token = uuid.uuid4().hex[:8]
    test_detay = f"Otomatik test kaydı {test_id_token}"
    
    success = log_activity(
        modul="Test Modülü",
        menu="Test Menü",
        sekme="Birim Testi",
        islem_tipi="TEST_INSERT",
        detay=test_detay,
        saha="Test Santrali",
        custom_user="Test Koşucusu"
    )
    assert success is True, "log_activity başarılı (True) dönmelidir."

    logs = load_audit_logs(limit=50)
    found = any(l.get("detay") == test_detay for l in logs)
    assert found is True, f"Eklenen test logu ({test_detay}) listelenen loglar içinde bulunmalıdır."
