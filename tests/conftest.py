"""
Pytest configuration and test environment setup.
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu
"""
import os
import sys
import warnings
import pytest

# Proje ana dizinini sys.path'e ekle
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

@pytest.fixture(scope="session", autouse=True)
def setup_test_env():
    """Test ortamı için gerekli dizin ve ortam değişkenlerini ayarlar."""
    os.makedirs(os.path.join(PROJECT_ROOT, "data"), exist_ok=True)
    os.makedirs(os.path.join(PROJECT_ROOT, "data", "mail_ekleri", "giden"), exist_ok=True)
    yield


def _clone_sqlite_db(src, dst):
    """Canlı DB'yi WAL-güvenli kopyalar (backup API; olmazsa dosya kopyası)."""
    import shutil
    import sqlite3
    if not os.path.exists(src):
        return False
    try:
        s = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=10)
        d = sqlite3.connect(dst, timeout=10)
        try:
            s.backup(d)
        finally:
            d.close()
            s.close()
        return True
    except Exception:
        try:
            shutil.copy2(src, dst)
            return True
        except Exception:
            return False


@pytest.fixture(autouse=True)
def isolated_prod_stores(tmp_path, monkeypatch):
    """Üretim SQLite/JSON depolarını testlerden yalıtır.

    Testler prod dosyaların KLONUYLA çalışır: mevcut veriler görünür
    (len(users) > 0 gibi iddialar korunur) ama tek bayt bile prod dosyaya
    yazılmaz. Bayraklar (…_initialized) çağrı anında okunduğu için
    monkeypatch tam etkilidir.
    """
    import shutil
    import audit_logger
    import auth.auth_manager as _auth
    import utils.action_tracker as _tracker
    import utils.anomaly_manager as _anom

    tmp = str(tmp_path)

    def _temp_db(mod, const_name, prod_path, clone=True):
        dst = os.path.join(tmp, os.path.basename(prod_path))
        if clone:
            _clone_sqlite_db(prod_path, dst)
        monkeypatch.setattr(mod, const_name, dst)

    def _temp_json(mod, const_name, prod_path):
        dst = os.path.join(tmp, os.path.basename(prod_path))
        if os.path.exists(prod_path):
            try:
                shutil.copy2(prod_path, dst)
            except OSError as e_copy:
                warnings.warn(f"test izolasyon kopyası atlandı: {e_copy}")
        monkeypatch.setattr(mod, const_name, dst)

    # Denetim izi: boş temp DB yeterli (test yalnızca kendi satırını arar).
    _temp_db(audit_logger, "DB_FILE", audit_logger.DB_FILE, clone=False)
    _temp_json(audit_logger, "LEGACY_JSON_FILE", audit_logger.LEGACY_JSON_FILE)
    monkeypatch.setattr(audit_logger, "_initialized", False)

    # Kullanıcılar: klonla (mevcut kullanıcılar testte görünmeli).
    _temp_db(_auth, "USER_DB_FILE", _auth.USER_DB_FILE)
    _temp_json(_auth, "USER_FILE", _auth.USER_FILE)
    monkeypatch.setattr(_auth, "_user_db_initialized", False)

    # Aksiyonlar: klonla.
    _temp_db(_tracker, "ACTIONS_DB_FILE", _tracker.ACTIONS_DB_FILE)
    _temp_json(_tracker, "ACTIONS_FILE", _tracker.ACTIONS_FILE)
    monkeypatch.setattr(_tracker, "_actions_db_initialized", False)

    # Manuel anomaliler: klonla (JSON aynası da izole edilir; canlı data/ yazılmaz).
    _temp_db(_anom, "ANOMALIES_DB_FILE", _anom.ANOMALIES_DB_FILE)
    _temp_json(_anom, "MANUAL_ANOMALIES_FILE", _anom.MANUAL_ANOMALIES_FILE)
    monkeypatch.setattr(_anom, "_initialized", False)

    yield
    # monkeypatch tüm sabit/bayrak değişikliklerini otomatik geri alır.
