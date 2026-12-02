"""
Termal kamera servisi testleri.

Yerel sahte kamera (ISAPI benzeri) uzerinden dogrulama yapilir; disari
baglanilmaz.
"""

import json
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pandas as pd
import pytest

from services.thermal_camera_service import (
    QUALITY_EMPTY,
    QUALITY_GOOD,
    QUALITY_OFFLINE,
    QUALITY_UNSUPPORTED,
    CameraConfig,
    collect_all,
    collect_camera,
    load_camera_configs,
    quality_summary,
)


class _HikvisionHandler(BaseHTTPRequestHandler):
    def _json(self, code, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/ISAPI/System/deviceInfo":
            self._json(200, {"model": "DS-2T2A2020-DE", "serialNumber": "A1B2C3D4"})
        elif path == "/ISAPI/Thermal/channels/1/temperature/status":
            self._json(200, {
                "result": "OK",
                "data": {
                    "spotTemperature": 42.7,
                    "maxTemperature": 61.3,
                    "minTemperature": 18.4,
                    "ambientTemperature": 19.1,
                    "unit": "celsius",
                },
            })
        elif path == "/ISAPI/Thermal/channels/9/temperature/status":
            self._json(404, {"error": "not found"})
        else:
            self._json(404, {"error": "not found"})

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def cam_server():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = HTTPServer(("127.0.0.1", port), _HikvisionHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield port
    server.shutdown()


def _cfg(port, channel=1, **kwargs):
    return CameraConfig(
        plant_id="2 - Bandirma WPP",
        camera_id=f"TRM-{channel}",
        vendor="hikvision",
        host="127.0.0.1",
        port=port,
        channel=channel,
        target="Bakis (Bakuş)",
        timeout=3.0,
        **kwargs,
    )


def test_collect_camera_reads_nested_isapi_payload(cam_server):
    row = collect_camera(_cfg(cam_server))
    assert row["quality"] == QUALITY_GOOD
    assert row["spot_temp_c"] == pytest.approx(42.7, abs=0.05)
    assert row["max_temp_c"] == pytest.approx(61.3, abs=0.05)
    assert row["min_temp_c"] == pytest.approx(18.4, abs=0.05)
    assert row["ambient_temp_c"] == pytest.approx(19.1, abs=0.05)
    assert row["plant_id"] == "2 - Bandirma WPP"
    assert row["camera_id"] == "TRM-1"


def test_collect_camera_marks_unsupported_channel(cam_server):
    row = collect_camera(_cfg(cam_server, channel=9))
    assert row["quality"] == QUALITY_UNSUPPORTED
    assert row["spot_temp_c"] is None


def test_collect_camera_marks_offline_on_unreachable_host():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    row = collect_camera(_cfg(port))
    assert row["quality"] == QUALITY_OFFLINE
    assert row["device_status"] == "offline"


def test_collect_all_returns_schema(cam_server):
    df = collect_all([_cfg(cam_server), _cfg(cam_server, channel=9)])
    assert len(df) == 2
    assert set(df.columns) == {
        "timestamp", "plant_id", "camera_id", "target", "vendor",
        "spot_temp_c", "max_temp_c", "min_temp_c", "ambient_temp_c",
        "alarm_code", "alarm_level", "device_status", "quality",
    }
    assert df["timestamp"].dtype.kind == "M"
    assert quality_summary(df) == {QUALITY_GOOD: 1, QUALITY_UNSUPPORTED: 1}


def test_load_camera_configs_reads_yaml_and_resolves_env(tmp_path, monkeypatch):
    cfg_file = tmp_path / "thermal_cameras.yaml"
    cfg_file.write_text(
        "thermal:\n"
        "  enabled: true\n"
        "  cameras:\n"
        "    - plant_id: '2 - Bandirma WPP'\n"
        "      camera_id: 'TRM-01'\n"
        "      vendor: hikvision\n"
        "      host: '10.10.1.51'\n"
        "      port: 80\n"
        "      channel: 1\n"
        "      target: 'Bakis'\n"
        "      user_env: TEST_CAM_USER\n"
        "      password_env: TEST_CAM_PASS\n"
        "    - plant_id: 'X'\n"
        "      camera_id: 'OFF'\n"
        "      host: '10.10.1.52'\n"
        "      enabled: false\n"
        "    - plant_id: 'X'\n"
        "      camera_id: 'NOHOST'\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("TEST_CAM_USER", "operator")
    monkeypatch.setenv("TEST_CAM_PASS", "secret")
    configs = load_camera_configs(str(cfg_file))
    assert len(configs) == 1
    assert configs[0].camera_id == "TRM-01"
    assert configs[0].username == "operator"
    assert configs[0].password == "secret"
    assert configs[0].base_url == "http://10.10.1.51:80"


def test_load_camera_configs_missing_file_returns_empty(tmp_path):
    assert load_camera_configs(str(tmp_path / "yok.yaml")) == []


def test_thermal_repository_roundtrip(tmp_path, monkeypatch):
    from repositories.thermal_repo import ThermalRepository
    repo = ThermalRepository(data_dir=str(tmp_path))
    monkeypatch.setattr(repo, "resolve_path", lambda plant_id: str(tmp_path / "thermal.parquet"))
    df = pd.DataFrame([{
        "timestamp": pd.Timestamp("2026-10-21 10:00:00"),
        "plant_id": "2 - Bandirma WPP", "camera_id": "TRM-01", "target": "Bakis",
        "vendor": "hikvision", "spot_temp_c": 40.0, "max_temp_c": 50.0,
        "min_temp_c": 20.0, "ambient_temp_c": 19.0, "alarm_code": "", "alarm_level": 0,
        "device_status": "ok", "quality": "good",
    }])
    assert repo.append(df, "2 - Bandirma WPP") is True
    loaded = repo.load("2 - Bandirma WPP")
    assert loaded is not None and len(loaded) == 1
    assert float(loaded.iloc[0]["spot_temp_c"]) == pytest.approx(40.0)
    assert repo.append(df, "2 - Bandirma WPP") is True
    assert len(repo.load("2 - Bandirma WPP")) == 1
