"""P2 (RAM/OOM koruma) paketi hedefli birim testleri.

Kapsam: changepoint buton imzasi, lazy-grafik kapilari, upload boyut limiti,
ram_tracker ctypes RSS + throttle, perf_cache 512 MB butce, ingestion use_threads.
Ag cagrisi yok; Streamlit runtime gerektirmez.
"""
import os


def test_p2_changepoint_signature_and_stale():
    from views.components.tab_changepoint_pc import (
        _cp_scan_signature,
        _cp_cached_result,
    )

    sig = _cp_scan_signature("2 - Bandirma WPP", "absolute", 1.5, 25)
    assert _cp_cached_result({}, sig) is None
    # Ayni imza -> sonuc doner.
    assert _cp_cached_result({"cp_scan_sig": sig, "cp_scan_res": {"a": 1}}, sig) == {"a": 1}
    # Parametre degisince bayat sonuc gosterilmez.
    sig2 = _cp_scan_signature("2 - Bandirma WPP", "absolute", 2.0, 25)
    assert _cp_cached_result({"cp_scan_sig": sig, "cp_scan_res": {"a": 1}}, sig2) is None
    # Santral degisince bayat sonuc gosterilmez.
    sig3 = _cp_scan_signature("9 - Saros WPP", "absolute", 1.5, 25)
    assert _cp_cached_result({"cp_scan_sig": sig, "cp_scan_res": {"a": 1}}, sig3) is None


def test_p2_fleet_signature_and_stale():
    from views.components.tab_fleet_changepoint_alerts import (
        _cp_fleet_signature,
        _cp_fleet_cached_result,
    )

    sig = _cp_fleet_signature("2 - Bandirma WPP", "absolute", 1.5, 25, 2, 2, True)
    cached = {"cp_fleet_scan_sig": sig, "cp_fleet_scan_res": {"res_all": {}, "cluster_res": {}}}
    out = _cp_fleet_cached_result(cached, sig)
    assert out == {"res_all": {}, "cluster_res": {}}
    sig_ev = _cp_fleet_signature("2 - Bandirma WPP", "absolute", 1.5, 25, 2, 2, False)
    assert _cp_fleet_cached_result(cached, sig_ev) is None
    sig_win = _cp_fleet_signature("2 - Bandirma WPP", "absolute", 1.5, 25, 3, 2, True)
    assert _cp_fleet_cached_result(cached, sig_win) is None


def test_p2_changepoint_buttons_gated_in_source():
    for p in (
        os.path.join("views", "components", "tab_changepoint_pc.py"),
        os.path.join("views", "components", "tab_fleet_changepoint_alerts.py"),
    ):
        src = open(p, encoding="utf-8").read()
        assert "Taramayı Başlat" in src
        assert "cp_scan_sig" in src or "cp_fleet_scan_sig" in src
        # Sekme acilisinda kosulsuz tam tarama kalmamali (buton disi cagri yok).
        assert "res_all = analyze_plant_changepoints(" not in src


def test_p2_fault_lazy_chart_gates_in_source():
    pc = open(
        os.path.join("views", "components", "fault_notification", "tab_power_curve.py"),
        encoding="utf-8",
    ).read()
    assert "pc_mail_preview_toggle" in pc
    assert "if has_anomaly_chart and pc_mail_preview_on:" in pc
    assert "if has_anomaly_chart and not send_chart_b64:" in pc
    av = open(
        os.path.join("views", "components", "fault_notification", "tab_availability.py"),
        encoding="utf-8",
    ).read()
    assert "avail_mail_preview_toggle" in av
    assert "if _has_avail_chart and avail_mail_preview_on:" in av
    assert "if _has_avail_chart and not send_chart_b64_a:" in av


class _FakeUpload:
    def __init__(self, name, size):
        self.name = name
        self.size = size


class _StubUI:
    def __init__(self):
        self.errors = []

    def error(self, msg):
        self.errors.append(str(msg))


def test_p2_upload_single_file_limit(monkeypatch):
    from views.components import upload_widget as uw

    monkeypatch.setenv("UPLOAD_MAX_SINGLE_MB", "150")
    monkeypatch.setenv("UPLOAD_MAX_TOTAL_MB", "300")
    ui = _StubUI()
    big = _FakeUpload("scada.xlsx", int(151 * 1024 * 1024))
    assert uw._check_upload_size_limits([big], ui) is False
    assert ui.errors and "150" in ui.errors[0]


def test_p2_upload_total_limit(monkeypatch):
    from views.components import upload_widget as uw

    monkeypatch.setenv("UPLOAD_MAX_SINGLE_MB", "150")
    monkeypatch.setenv("UPLOAD_MAX_TOTAL_MB", "300")
    ui = _StubUI()
    files = [_FakeUpload(f"s{i}.xlsx", int(100 * 1024 * 1024)) for i in range(4)]
    assert uw._check_upload_size_limits(files, ui) is False
    assert ui.errors and "300" in ui.errors[0]


def test_p2_upload_under_limit_passes(monkeypatch):
    from views.components import upload_widget as uw

    monkeypatch.setenv("UPLOAD_MAX_SINGLE_MB", "150")
    monkeypatch.setenv("UPLOAD_MAX_TOTAL_MB", "300")
    ui = _StubUI()
    files = [_FakeUpload("s1.xlsx", int(100 * 1024 * 1024)),
             _FakeUpload("event.xlsx", int(10 * 1024 * 1024))]
    assert uw._check_upload_size_limits(files, ui) is True
    assert ui.errors == []


def test_p2_ram_tracker_ctypes_rss():
    from utils import ram_tracker as rt

    v = rt.current_rss_mb()
    assert isinstance(v, float)
    assert v > 0.0


def test_p2_ram_log_throttle_and_atomic(tmp_path, monkeypatch):
    import time as _time
    from utils import ram_tracker as rt

    target = tmp_path / "ram_log.json"
    monkeypatch.setattr(rt, "RAM_LOG_FILE", str(target))
    monkeypatch.setattr(rt, "RAM_LOG_THROTTLE_SEC", 3600.0)
    # Ilk cagri esigi asacak kadar eski bir son-yazimla baslar (uptime'dan bagimsiz).
    monkeypatch.setattr(rt, "_LAST_RAM_LOG_TS", _time.monotonic() - 100000.0)
    e1 = rt.log_page_ram("sayfa_a", rss_before=1.0)
    assert e1 is not None and target.exists()
    mtime1 = target.stat().st_mtime_ns
    e2 = rt.log_page_ram("sayfa_b", rss_before=1.0)
    assert e2 is not None
    # Throttle: ikinci cagri dosyayi yeniden yazmaz.
    assert target.stat().st_mtime_ns == mtime1
    import json
    rows = json.loads(target.read_text(encoding="utf-8"))
    assert len(rows) == 1 and rows[0]["page"] == "sayfa_a"


def test_p2_perf_cache_budget_512mb():
    from utils import perf_cache as pc

    assert pc.BUDGET_BYTES == 512 * 1024 * 1024
    assert pc.cache_status()["budget_bytes"] == 512 * 1024 * 1024


def test_p2_ingestion_slim_uses_single_thread_in_source():
    src = open(
        os.path.join("services", "ingestion_service.py"), encoding="utf-8"
    ).read()
    seg = src[src.find("def _load_slim_scada_for_event_losses"):]
    seg = seg[: seg.find("\ndef ", 1)]
    assert seg.count("use_threads=False") >= 2
