"""
Central Application Settings using Pydantic BaseSettings
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings

PROJECT_ROOT = Path(__file__).resolve().parent.parent

try:
    from config.company import get_company as _get_company
except Exception:  # pragma: no cover
    def _get_company(key: str, default: str = "") -> str:
        return default

_COMPANY_TITLE = _get_company("app_title", "Borusan EnBW Santral Raporlama ve Analiz Platformu")
_COMPANY_SENDER = _get_company("sender_email", "scada.alerts@borusanenbw.com.tr")

class AppSettings(BaseSettings):
    """Merkezi uygulama ayarları (Environment variables & .env desteğiyle)."""
    app_name: str = _COMPANY_TITLE
    environment: str = Field(default="production", env="APP_ENV")
    debug: bool = Field(default=False, env="APP_DEBUG")
    
    # Dizinler
    project_root: Path = PROJECT_ROOT
    data_dir: Path = PROJECT_ROOT / "data"
    archive_dir: Path = PROJECT_ROOT / "archive"
    assets_dir: Path = PROJECT_ROOT / "assets"
    
    # SQLite Veritabanı Yolları
    sqlite_db_path: Path = PROJECT_ROOT / "data" / "app_data.db"
    audit_db_path: Path = PROJECT_ROOT / "data" / "audit_log.db"
    users_file: Path = PROJECT_ROOT / "data" / "users.json"
    
    # E-posta & Bildirim Ayarları
    mail_sending_enabled: bool = Field(default=True, env="MAIL_SENDING_ENABLED")
    trial_mode: bool = Field(default=True, env="TRIAL_MODE")
    default_sender_email: str = Field(default=_COMPANY_SENDER, env="SCADA_SENDER_EMAIL")
    default_admin_email: str = Field(default="mskaraoglu@borusan.com", env="ADMIN_EMAIL")
    default_admin_name: str = Field(default="Mehmet Sait Karaoğlu", env="ADMIN_NAME")
    trial_recipients: list[str] = ["mskaraoglu", "mehmetsaidkaraoglu", "karaoglu", "zozmen"]

    @property
    def admin_email(self) -> str:
        return self.default_admin_email
    
    @property
    def admin_name(self) -> str:
        return self.default_admin_name
    
    # Veri & Önbellek Ayarları
    scada_cache_ttl_sec: int = 3600
    parquet_compression: str = "snappy"
    
    # Güvenlik, Kimlik Doğrulama & Webhook
    server_mode: bool = Field(default=False, env="SERVER_MODE")
    allow_local_sso: bool = Field(default=True, env="ALLOW_LOCAL_SSO")
    disable_outlook_com: bool = Field(default=False, env="DISABLE_OUTLOOK_COM")
    max_session_ram_mb: float = Field(default=0.0, env="MAX_SESSION_RAM_MB")
    smtp_host: str = Field(default="", env="SMTP_HOST")
    smtp_port: int = Field(default=25, env="SMTP_PORT")
    smtp_user: str = Field(default="", env="SMTP_USER")
    smtp_password: str = Field(default="", env="SMTP_PASSWORD")
    smtp_use_tls: bool = Field(default=False, env="SMTP_USE_TLS")
    teams_webhook_url: str = Field(default="", env="TEAMS_WEBHOOK_URL")
    ssl_verify: bool = Field(default=True, env="SSL_VERIFY")
    default_admin_password: str = Field(default="", env="DEFAULT_ADMIN_PASSWORD")
    allow_sso_auto_login: bool = Field(default=False, env="ALLOW_SSO_AUTO_LOGIN")

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "extra": "ignore"
    }

# Tekil (singleton) ayar nesnesi
settings = AppSettings()

