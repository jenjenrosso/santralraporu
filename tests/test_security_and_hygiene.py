"""
Security and Hygiene Regression Test Suite
Verifies fixes for EKSIK_LISTESI.md findings.
"""
import os
import re
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_gitignore_exists_and_covers_artifacts():
    """Verify .gitignore exists and blocks crash dumps, environments, and caches."""
    gitignore_path = PROJECT_ROOT / ".gitignore"
    assert gitignore_path.exists(), ".gitignore file must exist"
    content = gitignore_path.read_text(encoding="utf-8")
    assert "__pycache__/" in content
    assert ".pytest_cache/" in content
    assert "*.dmp" in content
    assert ".env" in content


def test_no_hardcoded_credentials_in_auth_manager():
    """Verify auth/auth_manager.py does not contain plaintext personal passwords."""
    auth_path = PROJECT_ROOT / "auth" / "auth_manager.py"
    content = auth_path.read_text(encoding="utf-8")
    assert "Msk19961903." not in content, "Personal password must not be hardcoded in auth_manager"
    assert '"password_hash": generate_password_hash("123")' not in content


def test_no_live_teams_secret_in_config():
    """Verify teams_config.json does not leak live Power Automate sig tokens."""
    from config.data_paths import oku_ortak as _dp_ortak
    teams_path = PROJECT_ROOT / "data" / "ortak" / "teams_config.json"
    try:
        teams_path = Path(str(_dp_ortak("teams_config.json")))
    except Exception:
        pass
    if teams_path.exists():
        content = teams_path.read_text(encoding="utf-8")
        assert "sig=Kw2OeIb" not in content, "Live secret token leaked in teams_config.json"


def test_meteo_service_has_no_hardcoded_user_path():
    """Verify loaders/meteo_service.py does not hardcode local Windows path."""
    meteo_path = PROJECT_ROOT / "loaders" / "meteo_service.py"
    content = meteo_path.read_text(encoding="utf-8")
    assert r"c:\Users\mskaraoglu" not in content.lower()
    assert "verify=False" not in content


def test_metadata_loader_logger_defined():
    """Verify loaders/metadata_loader.py defines logger to avoid NameError."""
    import loaders.metadata_loader as ml
    assert hasattr(ml, "logger")
    assert ml.logger is not None


def test_requirements_contains_core_dependencies():
    """Verify requirements.txt includes pydantic, pydantic-settings, and pytest."""
    req_path = PROJECT_ROOT / "requirements.txt"
    content = req_path.read_text(encoding="utf-8")
    assert "pydantic" in content
    assert "pydantic-settings" in content
    assert "pytest" in content


def test_package_init_files_exist():
    """Verify critical directories have __init__.py files for package integrity."""
    dirs_to_check = [
        "config", "services", "auth", "utils", "views",
        "views_analysis", "views_isletme", "views_forecast", "views_assets"
    ]
    for d in dirs_to_check:
        init_file = PROJECT_ROOT / d / "__init__.py"
        assert init_file.exists(), f"{d}/__init__.py must exist for package integrity"


def test_requirements_lock_pins_core_dependencies():
    """Verify requirements.lock exists and pins streamlit/pandas/numpy/duckdb exactly."""
    lock_path = PROJECT_ROOT / "requirements.lock"
    assert lock_path.exists(), "requirements.lock must exist for reproducible installs"
    content = lock_path.read_text(encoding="utf-8")
    for pkg in ["streamlit==", "pandas==", "numpy==", "duckdb==", "requests=="]:
        assert pkg in content, f"{pkg} must be pinned in requirements.lock"


# Faz 1'de kapatıldı (forecast_service settings.ssl_verify'e bağlandı).
# Liste boştur: yeni verify=False eklenirse test kırmızıya döner.
_VERIFY_FALSE_ALLOWLIST = set()


def test_no_new_verify_false_usages():
    """Verify verify=False does not spread beyond the documented Faz-1 item."""
    offenders = []
    for root, _, files in os.walk(PROJECT_ROOT):
        if any(skip in root for skip in ("__pycache__", ".venv", ".git", "archive", "scratch", "tests")):
            continue
        for f in files:
            if not f.endswith(".py"):
                continue
            p = Path(root) / f
            try:
                text = p.read_text(encoding="utf-8")
            except OSError:
                continue
            if "verify=False" in text:
                rel = str(p.relative_to(PROJECT_ROOT)).replace(os.sep, "/")
                if rel not in _VERIFY_FALSE_ALLOWLIST:
                    offenders.append(rel)
    assert not offenders, f"New verify=False usages (MITM risk): {offenders}"


def test_archive_contains_no_live_tokens():
    """Verify archive/ holds no live bearer tokens / webhook sigs (only legacy weak hashes)."""
    token_patterns = ["sig=", "Bearer ", "x-api-key", "sk-"]
    hits = []
    for root, _, files in os.walk(PROJECT_ROOT / "archive"):
        for f in files:
            if not f.endswith((".py", ".bak", ".disabled")):
                continue
            try:
                text = (Path(root) / f).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            lowered = text.lower()
            for pat in token_patterns:
                if pat.lower() in lowered:
                    hits.append(f"{f}: {pat}")
                    break
    assert not hits, f"Live token pattern in archive/: {hits}"


def test_archive_legacy_password_count_does_not_grow():
    """Pin the known legacy weak-hash literals in archive/ (rotation is Faz 1, growth is forbidden)."""
    if not (PROJECT_ROOT / "archive").is_dir():
        pytest.skip("archive/ klasörü bu kopyada mevcut değil")
    from collections import Counter
    found = Counter()
    for root, _, files in os.walk(PROJECT_ROOT / "archive"):
        for f in files:
            if not f.endswith((".py", ".bak", ".disabled")):
                continue
            try:
                text = (Path(root) / f).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            n = len(re.findall(r'generate_password_hash\("([^"]+)"\)', text))
            if n:
                found[f] += n
    # Bilinen durum: app_backup.py'de 2 + app.py.bak'ta 2 adet. Artarsa/değişirse test kızarır.
    assert dict(found) == {"app_backup.py": 2, "app.py.bak": 2}, f"Archive legacy password map changed: {dict(found)}"
