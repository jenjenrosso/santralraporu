"""
Domain Entities and Data Models
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

from typing import List, Optional, Dict
from datetime import datetime
from pydantic import BaseModel, Field
from domain.enums import UserRole, ActionStatus

def _default_saha() -> str:
    try:
        from config.plant_registry import get_default_plant_id
        return get_default_plant_id()
    except Exception:
        return ""

class Coordinates(BaseModel):
    lat: float
    lon: float
    altitude_m: Optional[float] = 0.0

class TurbineMetadata(BaseModel):
    id: str
    model: str = "V90"
    rated_kw: float = 3450.0
    hub_height_m: float = 80.0
    rotor_diameter_m: float = 90.0
    coordinates: Optional[Coordinates] = None

class PlantDefinition(BaseModel):
    id: str
    display_name: str
    turbine_count: int
    capacity_mw: float
    coordinates: Coordinates
    power_curve: Optional[str] = None

class UserProfile(BaseModel):
    username: str
    name: str
    email: str
    role: UserRole = UserRole.VIEWER
    plant: Optional[str] = "Tümü"
    phone: Optional[str] = ""

class ActionCard(BaseModel):
    id: str
    plant: str
    subject: str
    status: ActionStatus = ActionStatus.OPEN
    target_company: str = "Diğer"
    target_person: str = "Belirtilmedi"
    turbines: List[str] = Field(default_factory=list)
    impact_mwh: float = 0.0
    reminder_count: int = 0
    created_at: str
    closure_date: Optional[str] = None
    notes: Optional[str] = ""

class TrainingCertificate(BaseModel):
    id: Optional[int] = None
    personel: str
    egitim_adi: str
    saha: str = Field(default_factory=_default_saha)
    baslangic_tarihi: str
    bitis_tarihi: str
    kurum: Optional[str] = ""
    durum: Optional[str] = None

class ScadaRow(BaseModel):
    timestamp: datetime
    turbine_id: str
    wind_speed: Optional[float] = None
    active_power: Optional[float] = None
    pitch_angle: Optional[float] = None
    nacelle_position: Optional[float] = None
    air_density: Optional[float] = None
    ambient_temp: Optional[float] = None
    status: Optional[int] = None

class Event(BaseModel):
    id: Optional[str] = None
    turbine_id: str
    start_time: datetime
    end_time: Optional[datetime] = None
    duration_minutes: Optional[float] = 0.0
    category: str = "Downtime"
    code: Optional[int] = None
    description: Optional[str] = ""
    lost_kwh: Optional[float] = 0.0

class TurbineHealthScore(BaseModel):
    turbine_id: str
    score: float = 100.0
    status_badge: str = "🟢"
    red_count: int = 0
    orange_count: int = 0
    green_count: int = 6
    axis_status: Dict[str, str] = Field(default_factory=dict)
    diagnostics: List[str] = Field(default_factory=list)

class SubcontractorDocument(BaseModel):
    id: Optional[str] = None
    company_name: str
    person_name: str
    doc_type: str  # "EKAT", "GWO", "EK-2"
    issue_date: str  # YYYY-MM-DD
    expiry_date: str  # YYYY-MM-DD
    days_remaining: int
    status: str  # "Geçerli", "Yaklaşan Termin", "Geçersiz / Bloke"


