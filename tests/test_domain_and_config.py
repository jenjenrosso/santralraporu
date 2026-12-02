"""
Unit tests for domain models, enums, exceptions, and settings
"""

import pytest
from config.settings import settings
from config.constants import RHO_REF, COLOR_PRIMARY
from config.plant_registry import load_plant_registry, get_plant_config, list_plant_ids
from domain.enums import UserRole, EventCategory, ActionStatus
from domain.models import TurbineMetadata, PlantDefinition, UserProfile, ActionCard
from domain.exceptions import WindFarmException, ScadaDataError

def test_settings_and_constants():
    assert settings.app_name != ""
    assert RHO_REF == 1.225
    assert COLOR_PRIMARY.startswith("#")

def test_plant_registry():
    plants = load_plant_registry()
    assert len(plants) >= 2
    ids = list_plant_ids()
    assert "2 - Bandirma WPP" in ids
    cfg = get_plant_config("2 - Bandirma WPP")
    assert cfg is not None
    # envanter dogrulamali kapasite (29 turbin: 20x3.0 + 9x3.45)
    assert cfg["capacity_mw"] == 91.05

def test_domain_models():
    user = UserProfile(username="testuser", name="Test User", email="test@borusan.com", role=UserRole.ADMIN)
    assert user.role == UserRole.ADMIN
    assert user.email == "test@borusan.com"

    t = TurbineMetadata(id="T01", rated_kw=3450.0)
    assert t.id == "T01"
    assert t.model == "V90"

    with pytest.raises(WindFarmException):
        raise ScadaDataError("Corrupt data")
