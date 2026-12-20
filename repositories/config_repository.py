import os
import json
import logging
from typing import Any, Dict, List
from .base_repository import BaseSqliteRepository

logger = logging.getLogger(__name__)

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
try:
    from config.data_paths import oku_ortak as _dp_ortak
    CONFIG_DB_FILE = str(_dp_ortak("config.db"))
    LEGACY_TEAMS_JSON = str(_dp_ortak("teams_config.json"))
    LEGACY_AUTO_REPORTS_JSON = str(_dp_ortak("auto_reports.json"))
except Exception:
    CONFIG_DB_FILE = os.path.join(PROJECT_ROOT, "data", "config.db")
    LEGACY_TEAMS_JSON = os.path.join(PROJECT_ROOT, "data", "teams_config.json")
    LEGACY_AUTO_REPORTS_JSON = os.path.join(PROJECT_ROOT, "data", "auto_reports.json")


class ConfigRepository(BaseSqliteRepository):
    """
    Sistem konfigürasyonlarını (Teams webhooks, Otomatik rapor tanımları vb.)
    ACID garantili SQLite veritabanında saklayan repository.
    """

    def __init__(self, db_path: str = CONFIG_DB_FILE):
        super().__init__(db_path)
        self._init_storage()

    @staticmethod
    def _close_quietly(conn) -> None:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _init_storage(self):
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            conn = None
            try:
                # sqlite3.Connection bağlam yöneticisi yalnızca commit/rollback yapar,
                # bağlantıyı kapatmaz; bağlantı her durumda finally'de kapatılır.
                conn = self.get_connection()
                with conn:
                    conn.execute("""
                        CREATE TABLE IF NOT EXISTS app_configs (
                            key TEXT PRIMARY KEY,
                            json_payload TEXT NOT NULL,
                            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        );
                    """)
                    conn.commit()

                    # Otomatik Migrasyon: legacy teams_config.json
                    cur = conn.execute("SELECT 1 FROM app_configs WHERE key = 'teams_config'")
                    if not cur.fetchone() and os.path.exists(LEGACY_TEAMS_JSON):
                        try:
                            with open(LEGACY_TEAMS_JSON, 'r', encoding='utf-8') as f:
                                t_data = json.load(f)
                            conn.execute(
                                "INSERT OR REPLACE INTO app_configs (key, json_payload) VALUES ('teams_config', ?)",
                                (json.dumps(t_data, ensure_ascii=False),)
                            )
                            conn.commit()
                            logger.info("Legacy teams_config.json SQLite config.db'ye taşındı.")
                        except Exception as te:
                            logger.warning(f"Teams JSON migrasyon uyarısı: {te}")

                    # Otomatik Migrasyon: legacy auto_reports.json
                    cur_rep = conn.execute("SELECT 1 FROM app_configs WHERE key = 'scheduled_reports'")
                    if not cur_rep.fetchone() and os.path.exists(LEGACY_AUTO_REPORTS_JSON):
                        try:
                            with open(LEGACY_AUTO_REPORTS_JSON, 'r', encoding='utf-8') as f:
                                r_data = json.load(f)
                            conn.execute(
                                "INSERT OR REPLACE INTO app_configs (key, json_payload) VALUES ('scheduled_reports', ?)",
                                (json.dumps(r_data, ensure_ascii=False),)
                            )
                            conn.commit()
                            logger.info("Legacy auto_reports.json SQLite config.db'ye taşındı.")
                        except Exception as re:
                            logger.warning(f"Auto reports JSON migrasyon uyarısı: {re}")

                self._initialized = True
            except Exception as e:
                # Sessiz yutma yok: başlatma hatası görünür şekilde loglanır, sonraki çağrı yeniden dener.
                logger.warning("ConfigRepository veritabanı başlatma hatası: %s", e, exc_info=True)
            finally:
                self._close_quietly(conn)

    def get_config(self, key: str, default: Any = None) -> Any:
        """Belirtilen anahtara ait konfigürasyonu döner."""
        self._init_storage()
        conn = None
        try:
            conn = self.get_connection()
            with conn:
                cur = conn.execute("SELECT json_payload FROM app_configs WHERE key = ?", (key,))
                row = cur.fetchone()
                if row:
                    return json.loads(row['json_payload'])
        except Exception as e:
            logger.error(f"Config okuma hatası ({key}): {e}")
        finally:
            self._close_quietly(conn)
        return default

    def set_config(self, key: str, value: Any) -> bool:
        """Konfigürasyonu atomik olarak kaydeder."""
        self._init_storage()
        conn = None
        try:
            payload = json.dumps(value, ensure_ascii=False)
            conn = self.get_connection()
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO app_configs (key, json_payload, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)",
                    (key, payload)
                )
                conn.commit()
            return True
        except Exception as e:
            logger.error(f"Config yazma hatası ({key}): {e}")
            return False
        finally:
            self._close_quietly(conn)

    def get_teams_config(self) -> Dict[str, Any]:
        """Teams Webhook yapılandırmasını ortam değişkenleri ve veritabanı önceliğiyle döner."""
        env_webhook = os.getenv("TEAMS_WEBHOOK_URL", "").strip()
        try:
            import streamlit as st
            if hasattr(st, "secrets") and "TEAMS_WEBHOOK_URL" in st.secrets:
                env_webhook = str(st.secrets["TEAMS_WEBHOOK_URL"]).strip()
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] get_teams_config: %s", e)

        default_cfg = {
            "enabled": True,
            "webhook_url": env_webhook,
            "channel_name": "Borusan EnBW - Santral İşletme & Operasyon Grubu",
            "notify_on_open": True,
            "notify_on_close": True
        }

        stored_cfg = self.get_config("teams_config", default={})
        merged = default_cfg.copy()
        if isinstance(stored_cfg, dict):
            merged.update(stored_cfg)

        if env_webhook:
            merged["webhook_url"] = env_webhook

        return merged

    def save_teams_config(self, cfg: Dict[str, Any]) -> bool:
        """Teams Webhook yapılandırmasını kaydeder."""
        ok = self.set_config("teams_config", cfg)
        # Geriye dönük uyumluluk için json yedeği
        try:
            with open(LEGACY_TEAMS_JSON, 'w', encoding='utf-8') as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] save_teams_config: %s", e)
        return ok

    def get_scheduled_reports(self) -> List[Dict[str, Any]]:
        """Zamanlanmış rapor yapılandırmalarını döner."""
        reports = self.get_config("scheduled_reports", default=None)
        if reports is None:
            if os.path.exists(LEGACY_AUTO_REPORTS_JSON):
                try:
                    with open(LEGACY_AUTO_REPORTS_JSON, 'r', encoding='utf-8') as f:
                        reports = json.load(f)
                except Exception:
                    reports = []
            else:
                reports = []
        return reports if isinstance(reports, list) else []

    def save_scheduled_reports(self, reports: List[Dict[str, Any]]) -> bool:
        """Zamanlanmış rapor yapılandırmalarını kaydeder."""
        ok = self.set_config("scheduled_reports", reports)
        try:
            with open(LEGACY_AUTO_REPORTS_JSON, 'w', encoding='utf-8') as f:
                json.dump(reports, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] save_scheduled_reports: %s", e)
        return ok


_config_repo_instance = None

def get_config_repository() -> ConfigRepository:
    global _config_repo_instance
    if _config_repo_instance is None:
        _config_repo_instance = ConfigRepository()
    return _config_repo_instance

def get_teams_config() -> Dict[str, Any]:
    return get_config_repository().get_teams_config()

def save_teams_config(cfg: Dict[str, Any]) -> bool:
    return get_config_repository().save_teams_config(cfg)

def get_scheduled_reports() -> List[Dict[str, Any]]:
    return get_config_repository().get_scheduled_reports()

def save_scheduled_reports(reports: List[Dict[str, Any]]) -> bool:
    return get_config_repository().save_scheduled_reports(reports)
