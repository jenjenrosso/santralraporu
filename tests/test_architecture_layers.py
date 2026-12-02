"""
Comprehensive Integration Tests for Clean Architecture Layers
"""

import pytest
from config.settings import settings
from config.constants import COLOR_PRIMARY, RHO_REF
from config.plant_registry import load_plant_registry
from domain.enums import UserRole, EventCategory, ActionStatus
from domain.models import TurbineMetadata, UserProfile, ActionCard
from infrastructure.database import get_sqlite_connection
from infrastructure.parquet_store import save_parquet_atomic, read_parquet_safe
from infrastructure.cache import safe_cache_data
from infrastructure.memory import release_dataframes
from calculators.wake_model import calculate_jensen_wake_deficit
from calculators.kpi import calculate_capacity_factor
from calculators.root_cause import calculate_blockers
from ui.theme.colors import PRIMARY, SECONDARY
from ui.components.chart_factory import create_styled_figure, get_corporate_layout

def test_full_layer_imports_and_contracts():
    # 1. Config Layer
    assert settings.app_name is not None
    assert COLOR_PRIMARY == PRIMARY
    assert len(load_plant_registry()) >= 2

    # 2. Domain Layer
    assert UserRole.ADMIN.value == "Sistem Yöneticisi"
    assert EventCategory.DOWNTIME.value.startswith("Downtime")
    user = UserProfile(username="admin", name="Admin", email="admin@borusan.com", role=UserRole.ADMIN)
    assert user.role == UserRole.ADMIN

    # 3. Infrastructure Layer
    assert callable(get_sqlite_connection)
    assert callable(save_parquet_atomic)
    assert callable(safe_cache_data)
    assert callable(release_dataframes)

    # 4. Calculator Layer
    res = calculate_jensen_wake_deficit(distance_downwind_m=500.0, lateral_offset_m=10.0, rotor_diameter_m=90.0)
    assert res.value >= 0.0

    cf = calculate_capacity_factor(actual_energy_mwh=1000.0, rated_capacity_mw=10.0, hours=240.0)
    assert 0.0 <= cf <= 100.0

    # 5. UI Layer
    fig = create_styled_figure(title="Test Chart", xaxis_title="X", yaxis_title="Y")
    assert fig is not None
    layout = get_corporate_layout(title="Test")
    assert "plot_bgcolor" in layout
