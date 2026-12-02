"""
Termal kamera servisi — marka-agnostik termal okuma ve normalize.

Kapsam:
  * config/thermal_cameras.yaml -> kamera kayitlari
  * Hikvision (ISAPI), Dahua (CGI), Hanwha/Wisenet (W-API) okuyuculari
  * Tek kameradan normalize edilmis olcum satiri (10-dk tablo semasi)
  * Salt-okunur: yazma/PTZ komutu gonderilmez

Kimlik bilgileri yalnizca .env uzerinden gelir (THERMAL_CAM_USER / THERMAL_CAM_PASS /
THERMAL_CAM_TOKENS). Dosyada veya loglarda gizli bilgi tutulmaz.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

import pandas as pd
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

THERMAL_COLUMNS = [
    "timestamp", "plant_id", "camera_id", "target", "vendor",
    "spot_temp_c", "max_temp_c", "min_temp_c", "ambient_temp_c",
    "alarm_code", "alarm_level", "device_status", "quality",
]

QUALITY_GOOD = "good"
QUALITY_EMPTY = "no_data"
QUALITY_OFFLINE = "offline"
QUALITY_AUTH = "auth_error"
QUALITY_UNSUPPORTED = "unsupported"
QUALITY_ERROR = "error"

DEFAULT_TIMEOUT = 6.0


@dataclass
class CameraConfig:
    """Tek bir termal kameranin okuma tanimi."""
    plant_id: str
    camera_id: str
    vendor: str = "hikvision"
    host: str = ""
    port: int = 80
    scheme: str = "http"
    channel: int = 1
    target: str = ""
    username: str = ""
    password: str = ""
    token: str = ""
    timeout: float = DEFAULT_TIMEOUT
    enabled: bool = True
    collect_alarms: bool = False
    extras: Dict[str, Any] = field(default_factory=dict)

    @property
    def base_url(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port}"

    def label(self) -> str:
        return f"{self.plant_id}/{self.camera_id} ({self.vendor} {self.host})"


def _load_yaml(path: str) -> dict:
    try:
        import yaml
    except Exception:
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except Exception:
        logger.warning("Termal kamera kayit dosyasi okunamadi: %s", path)
        return {}


def _resolve_secret(entry: dict, key: str, env_key: str, default: str = "") -> str:
    env_name = entry.get(env_key) or ""
    if env_name:
        val = os.environ.get(env_name, "")
        if val:
            return val
    return os.environ.get(default, "") if default else ""


def load_camera_configs(path: Optional[str] = None) -> List[CameraConfig]:
    """config/thermal_cameras.yaml icindeki kamera kayitlarini okur."""
    if path is None:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(root, "config", "thermal_cameras.yaml")
    if not os.path.exists(path):
        return []

    raw = _load_yaml(path)
    block = raw.get("thermal") or {}
    entries = block.get("cameras") or []
    out: List[CameraConfig] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("enabled") is False:
            continue
        host = str(entry.get("host") or entry.get("ip") or "").strip()
        if not host:
            continue
        tokens_raw = os.environ.get("THERMAL_CAM_TOKENS", "")
        token = ""
        if tokens_raw:
            try:
                token = (json.loads(tokens_raw) or {}).get(host, "")
            except Exception:
                token = ""
        known = {"plant_id", "camera_id", "vendor", "host", "ip", "port", "scheme",
                 "channel", "target", "timeout", "enabled", "collect_alarms",
                 "user_env", "password_env", "token_env"}
        cfg = CameraConfig(
            plant_id=str(entry.get("plant_id") or "").strip(),
            camera_id=str(entry.get("camera_id") or "").strip(),
            vendor=str(entry.get("vendor") or "hikvision").strip().lower(),
            host=host,
            port=int(entry.get("port") or 80),
            scheme=str(entry.get("scheme") or "http").strip().lower(),
            channel=int(entry.get("channel") or 1),
            target=str(entry.get("target") or "").strip(),
            username=_resolve_secret(entry, "username", "user_env", "THERMAL_CAM_USER"),
            password=_resolve_secret(entry, "password", "password_env", "THERMAL_CAM_PASS"),
            token=token or _resolve_secret(entry, "token", "token_env"),
            timeout=float(entry.get("timeout") or DEFAULT_TIMEOUT),
            enabled=bool(entry.get("enabled", True)),
            collect_alarms=bool(entry.get("collect_alarms", False)),
            extras={k: v for k, v in entry.items() if k not in known},
        )
        out.append(cfg)
    return out


def _to_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _extract(payload: Any, keys: List[str]) -> Optional[float]:
    """Ic ice JSON yapisinda ilk eslesen sayisal degeri bulur."""
    if not isinstance(payload, dict):
        return None
    for key in keys:
        if key in payload:
            val = _to_float(payload.get(key))
            if val is not None:
                return val
    for value in payload.values():
        if isinstance(value, dict):
            found = _extract(value, keys)
            if found is not None:
                return found
    return None


def _extract_text(payload: Any, keys: List[str]) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in keys:
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


class ThermalClient:
    """Marka-agnostik termal kamera istemci tabani (salt-okunur)."""

    vendor = "generic"

    def __init__(self, cfg: CameraConfig, session: Optional[requests.Session] = None):
        self.cfg = cfg
        self.session = session or self._build_session(cfg)

    @staticmethod
    def _build_session(cfg: CameraConfig) -> requests.Session:
        s = requests.Session()
        s.verify = False
        s.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
        })
        if cfg.username:
            s.auth = requests.auth.HTTPDigestAuth(cfg.username, cfg.password or "")
        if cfg.token:
            s.headers["Authorization"] = f"Bearer {cfg.token}"
        return s

    def _get(self, path: str, timeout: Optional[float] = None) -> requests.Response:
        return self.session.get(
            f"{self.cfg.base_url}{path}",
            timeout=timeout or self.cfg.timeout,
        )

    def device_info(self) -> Dict[str, Any]:
        raise NotImplementedError

    def read_temperature(self) -> Dict[str, Any]:
        raise NotImplementedError

    def read_alarms(self) -> List[Dict[str, Any]]:
        return []


class HikvisionClient(ThermalClient):
    """Hikvision ISAPI: /ISAPI/Thermal/channels/<ch>/temperature/status"""

    vendor = "hikvision"

    def device_info(self) -> Dict[str, Any]:
        r = self._get("/ISAPI/System/deviceInfo")
        if r.status_code != 200:
            return {}
        try:
            return r.json()
        except Exception:
            return {}

    def read_temperature(self) -> Dict[str, Any]:
        path = f"/ISAPI/Thermal/channels/{self.cfg.channel}/temperature/status"
        r = self._get(path)
        if r.status_code != 200:
            return {"_status": r.status_code, "_error": r.text[:200]}
        try:
            payload = r.json()
        except Exception:
            return {"_error": "json_parse"}
        body = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        unit = _extract_text(body, ["unit"]) or "celsius"
        spot = _extract(body, ["spotTemperature", "spotTemp", "temperature"])
        maximum = _extract(body, ["maxTemperature", "maxTemp"])
        minimum = _extract(body, ["minTemperature", "minTemp"])
        ambient = _extract(body, ["ambientTemperature", "ambientTemp", "environmentTemperature"])
        if unit.lower().startswith("f"):
            spot = None if spot is None else (spot - 32) * 5.0 / 9.0
            maximum = None if maximum is None else (maximum - 32) * 5.0 / 9.0
            minimum = None if minimum is None else (minimum - 32) * 5.0 / 9.0
            ambient = None if ambient is None else (ambient - 32) * 5.0 / 9.0
        return {
            "spot_temp_c": spot, "max_temp_c": maximum, "min_temp_c": minimum,
            "ambient_temp_c": ambient, "raw": payload,
        }

    def read_alarms(self) -> List[Dict[str, Any]]:
        r = self._get(f"/ISAPI/Event/notification/alertStream?channelID={self.cfg.channel}", timeout=8)
        if r.status_code != 200:
            return []
        try:
            payload = r.json()
        except Exception:
            return []
        events = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(events, list):
            events = [events] if events else []
        out = []
        for ev in events:
            if not isinstance(ev, dict):
                continue
            out.append({
                "alarm_code": _extract_text(ev, ["eventType", "eventID", "stateID"]) or "thermal_alarm",
                "alarm_level": int(_extract(ev, ["eventLevel", "priority"]) or 0),
                "value": _extract(ev, ["temperature", "value"]),
                "text": _extract_text(ev, ["description", "eventDescription"]),
            })
        return out


class DahuaClient(ThermalClient):
    """Dahua CGI: /cgi-bin/hi3510/param.cgi?cmd=getSensorTemperature"""

    vendor = "dahua"

    def device_info(self) -> Dict[str, Any]:
        r = self._get("/cgi-bin/magicbox.cgi?action=get_device_type")
        if r.status_code != 200:
            return {}
        return {"raw": r.text[:300]}

    @staticmethod
    def _parse_kv(text: str) -> Dict[str, str]:
        out = {}
        for part in re_split_semicolons(text):
            if ":" in part:
                k, v = part.split(":", 1)
                out[k.strip().lower()] = v.strip()
        return out

    def read_temperature(self) -> Dict[str, Any]:
        r = self._get("/cgi-bin/hi3510/param.cgi?cmd=getSensorTemperature")
        if r.status_code != 200:
            return {"_status": r.status_code, "_error": r.text[:200]}
        kv = self._parse_kv(r.text or "")
        spot = _to_float(kv.get("sensor_temperature") or kv.get("temperature"))
        if spot is None:
            spot = _extract(kv, ["temperature"])
        return {"spot_temp_c": spot, "max_temp_c": None, "min_temp_c": None,
                "ambient_temp_c": None, "raw": kv}

    def read_alarms(self) -> List[Dict[str, Any]]:
        r = self._get("/cgi-bin/eventManager.cgi?action=attach&codes=[All]", timeout=8)
        if r.status_code != 200:
            return []
        out = []
        for line in (r.text or "").splitlines():
            if "Code=" in line:
                out.append({"alarm_code": line.split("Code=")[-1].split(";")[0].strip(),
                            "alarm_level": 0, "value": None, "text": line.strip()[:200]})
        return out


class HanwhaClient(ThermalClient):
    """Hanwha/Wisenet W-API: /W/api/v1/thermal/channels/<ch>/status"""

    vendor = "hanwha"

    def device_info(self) -> Dict[str, Any]:
        r = self._get("/W/api/v1/device")
        if r.status_code != 200:
            return {}
        try:
            return r.json()
        except Exception:
            return {}

    def read_temperature(self) -> Dict[str, Any]:
        path = f"/W/api/v1/thermal/channels/{self.cfg.channel}/status"
        r = self._get(path)
        if r.status_code != 200:
            return {"_status": r.status_code, "_error": r.text[:200]}
        try:
            payload = r.json()
        except Exception:
            return {"_error": "json_parse"}
        body = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else payload
        return {
            "spot_temp_c": _extract(body, ["spotTemperature", "temperature", "value"]),
            "max_temp_c": _extract(body, ["maxTemperature", "max"]),
            "min_temp_c": _extract(body, ["minTemperature", "min"]),
            "ambient_temp_c": _extract(body, ["ambientTemperature", "ambient"]),
            "raw": payload,
        }


class FlirClient(ThermalClient):
    """FLIR /vmt/measure (ölçüm paketi)."""

    vendor = "flir"

    def device_info(self) -> Dict[str, Any]:
        r = self._get("/vmt/")
        return {"status": r.status_code}

    def read_temperature(self) -> Dict[str, Any]:
        r = self._get("/vmt/measure")
        if r.status_code != 200:
            return {"_status": r.status_code, "_error": r.text[:200]}
        try:
            payload = r.json()
        except Exception:
            return {"_error": "json_parse"}
        return {
            "spot_temp_c": _extract(payload, ["spotTemperature", "value", "temperature"]),
            "max_temp_c": _extract(payload, ["maxTemperature", "max"]),
            "min_temp_c": _extract(payload, ["minTemperature", "min"]),
            "ambient_temp_c": _extract(payload, ["ambientTemperature", "ambient"]),
            "raw": payload,
        }


def re_split_semicolons(text: str) -> List[str]:
    return [p for p in (text or "").replace("\n", ";").split(";") if p.strip()]


CLIENTS = {
    "hikvision": HikvisionClient,
    "dahua": DahuaClient,
    "hanwha": HanwhaClient,
    "hanwha/wisenet": HanwhaClient,
    "wisenet": HanwhaClient,
    "flir": FlirClient,
}


def build_client(cfg: CameraConfig, session: Optional[requests.Session] = None) -> ThermalClient:
    cls = CLIENTS.get((cfg.vendor or "").lower(), HikvisionClient)
    return cls(cfg, session=session)


def collect_camera(cfg: CameraConfig, session: Optional[requests.Session] = None,
                   timestamp: Optional[datetime] = None) -> Dict[str, Any]:
    """Tek kameradan normalize edilmis bir olcum satiri dondurur."""
    ts = timestamp or datetime.now()
    row: Dict[str, Any] = {
        "timestamp": ts, "plant_id": cfg.plant_id, "camera_id": cfg.camera_id,
        "target": cfg.target, "vendor": cfg.vendor,
        "spot_temp_c": None, "max_temp_c": None, "min_temp_c": None, "ambient_temp_c": None,
        "alarm_code": "", "alarm_level": 0, "device_status": "unknown", "quality": QUALITY_GOOD,
    }
    try:
        client = build_client(cfg, session=session)
    except Exception as exc:
        row["quality"] = QUALITY_ERROR
        row["device_status"] = f"client_error: {type(exc).__name__}"
        return row

    try:
        result = client.read_temperature()
    except requests.exceptions.ConnectionError:
        row["quality"] = QUALITY_OFFLINE
        row["device_status"] = "offline"
        return row
    except requests.exceptions.Timeout:
        row["quality"] = QUALITY_OFFLINE
        row["device_status"] = "timeout"
        return row
    except Exception as exc:
        row["quality"] = QUALITY_ERROR
        row["device_status"] = f"error: {type(exc).__name__}"
        return row

    status = result.get("_status")
    if status in (401, 403):
        row["quality"] = QUALITY_AUTH
        row["device_status"] = "auth_error"
        return row
    if status == 404:
        row["quality"] = QUALITY_UNSUPPORTED
        row["device_status"] = "endpoint_not_found"
        return row
    if status is not None and status >= 400:
        row["quality"] = QUALITY_ERROR
        row["device_status"] = f"http_{status}"
        return row
    if result.get("_error"):
        row["quality"] = QUALITY_ERROR
        row["device_status"] = str(result["_error"])[:120]
        return row

    row["spot_temp_c"] = result.get("spot_temp_c")
    row["max_temp_c"] = result.get("max_temp_c")
    row["min_temp_c"] = result.get("min_temp_c")
    row["ambient_temp_c"] = result.get("ambient_temp_c")
    if row["spot_temp_c"] is None and row["max_temp_c"] is None and row["min_temp_c"] is None:
        row["quality"] = QUALITY_EMPTY
        row["device_status"] = "no_measurement"

    if cfg.collect_alarms:
        try:
            alarms = client.read_alarms()
        except Exception:
            alarms = []
        if alarms:
            first = alarms[0]
            row["alarm_code"] = str(first.get("alarm_code") or "")[:60]
            row["alarm_level"] = int(first.get("alarm_level") or 0)
            row["device_status"] = f"alarm:{row['alarm_code']}" if row["alarm_code"] else "alarm"
    return row


def collect_all(configs: List[CameraConfig], session: Optional[requests.Session] = None,
                timestamp: Optional[datetime] = None) -> pd.DataFrame:
    """Tum kameralardan olcum satirlari toplar (DataFrame)."""
    ts = timestamp or datetime.now()
    session = session or requests.Session()
    rows = [collect_camera(cfg, session=session, timestamp=ts) for cfg in configs]
    df = pd.DataFrame(rows, columns=THERMAL_COLUMNS)
    if not df.empty:
        for col in ("spot_temp_c", "max_temp_c", "min_temp_c", "ambient_temp_c"):
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("float32")
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        df["alarm_level"] = df["alarm_level"].astype("int32")
    return df


def quality_summary(df: pd.DataFrame) -> Dict[str, int]:
    """Kalite dagilimi (izleme ekrani ve loglar icin)."""
    if df is None or df.empty:
        return {}
    return {str(k): int(v) for k, v in df["quality"].value_counts().items()}
