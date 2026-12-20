# -*- coding: utf-8 -*-
"""DALGA 3 (FAZ D3-A) — Depolama katmanı çekirdek SQLite güvenliği & yanlış dosya koruması testleri.

Kapsam (5 madde):
1. repositories/scada_repo.py & event_repo.py: `*WPP*` genel glob'u yerine santralin
   ayırıcı çekirdeği (örn. "9 - Saros WPP" → "saros") ile eşleşme; birden fazla farklı
   santral eşleşirse None; daily_summary filtresi case-insensitive; end_date gün sonu.
2. repositories/config_repository.py & audit_logger.py: SQLite bağlantıları close();
   config init hatası logger.warning; audit log ID 12 haneli hex.
3. repositories/report_preset_repo.py: busy_timeout PRAGMA; formats="PDF" → ["PDF"];
   ham SQLite hata metni kullanıcıya dönmez, logger.warning'e yazılır.
4. repositories/curtailment_alert_repo.py: _connect busy_timeout + synchronous=NORMAL.
5. repositories/action_repo.py: liste oku-değiştir-yaz işlemleri threading.Lock altında.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time

import pandas as pd
import pytest

from repositories import action_repo as ac
from repositories import config_repository as cr
from repositories import curtailment_alert_repo as car
from repositories import report_preset_repo as rpr
from repositories import scada_repo as sr
from repositories import event_repo as er
from repositories.base_repository import BaseSqliteRepository
from repositories.scada_repo import ScadaRepository
from repositories.event_repo import EventRepository


# ---------------------------------------------------------------------------
# 1) scada_repo / event_repo: yanlış santral dosyası eşleşmez, end_date gün sonu
# ---------------------------------------------------------------------------
def _touch(path, content=b"x"):
    path.write_bytes(content)
    return str(path)


def test_plant_core_token_strips_number_and_type_suffix(monkeypatch):
    assert sr._plant_core_token("9 - Saros WPP") == "saros"
    assert sr._plant_core_token("2 - Bandirma WPP") == "bandirma"
    assert sr._plant_core_token("10 - Pelit WPP") == "pelit"
    assert sr._plant_core_token("Test_WPP") == "test"
    assert er._plant_core_token("9 - Saros WPP") == "saros"


def test_scada_repo_does_not_match_other_plants_with_generic_wpp_glob(tmp_path):
    p_saros = _touch(tmp_path / "scada_9_-_Saros_WPP.parquet")
    _touch(tmp_path / "scada_2_-_Bandirma_WPP.parquet")
    _touch(tmp_path / "scada_3_-_Fuat_WPP.parquet")
    _touch(tmp_path / "scada_10_-_Pelit_WPP.parquet")
    _touch(tmp_path / "daily_summary_9_-_Saros_WPP.parquet")
    _touch(tmp_path / "events_9_-_Saros_WPP.parquet")

    repo = ScadaRepository(data_dir=str(tmp_path))
    got = repo.resolve_scada_path("9 - Saros WPP")
    assert got == p_saros
    assert "Bandirma" not in got and "Pelit" not in got and "Fuat" not in got


def test_scada_repo_never_picks_another_plant_when_requested_missing(tmp_path):
    _touch(tmp_path / "scada_2_-_Bandirma_WPP.parquet")
    _touch(tmp_path / "scada_10_-_Pelit_WPP.parquet")
    repo = ScadaRepository(data_dir=str(tmp_path))
    # Eski kod *WPP* glob'u ile Bandirma/Pelit dosyasını döndürürdü
    assert repo.resolve_scada_path("9 - Saros WPP") is None


def test_scada_repo_daily_summary_exclusion_is_case_insensitive(tmp_path):
    # Büyük harfli DAILY_SUMMARY dosyası SCADA aramasında dışlanmalı
    _touch(tmp_path / "scada_9_-_Saros_WPP_DAILY_SUMMARY.parquet")
    repo = ScadaRepository(data_dir=str(tmp_path))
    assert repo.resolve_scada_path("9 - Saros WPP") is None

    # daily_summary çözümleyici de aynı çekirdekle yalnızca ilgili santrali bulur
    p_daily = _touch(tmp_path / "daily_summary_9_-_Saros_WPP.parquet")
    _touch(tmp_path / "daily_summary_2_-_Bandirma_WPP.parquet")
    assert repo.resolve_daily_summary_path("9 - Saros WPP") == p_daily
    assert repo.resolve_daily_summary_path("3 - Fuat WPP") is None


def test_repo_glob_returns_none_when_matches_are_ambiguous_between_plants(tmp_path):
    # Aynı desene iki farklı santralin adı karışmışsa güvenli tarafta kal: None
    _touch(tmp_path / "scada_9_-_Saros_WPP.parquet")
    _touch(tmp_path / "scada_9_-_Saros_2_-_Bandirma_WPP.parquet")
    repo = ScadaRepository(data_dir=str(tmp_path))
    assert repo.resolve_scada_path("9 - Saros WPP") is None


def test_event_repo_does_not_match_other_plants_with_generic_wpp_glob(tmp_path):
    p_saros = _touch(tmp_path / "events_9_-_Saros_WPP.parquet")
    _touch(tmp_path / "events_2_-_Bandirma_WPP.parquet")
    _touch(tmp_path / "event_10_-_Pelit_WPP.parquet")

    repo = EventRepository(data_dir=str(tmp_path))
    assert repo.resolve_event_path("9 - Saros WPP") == p_saros

    # İstenen santralin dosyası yoksa başka santralin event dosyası dönmez
    (tmp_path / "events_9_-_Saros_WPP.parquet").unlink()
    assert repo.resolve_event_path("9 - Saros WPP") is None

    # Farklı santrallerle karışık/çoklu eşleşme → None
    _touch(tmp_path / "events_9_-_Saros_WPP.parquet")
    _touch(tmp_path / "events_9_-_Saros_2_-_Bandirma_WPP.parquet")
    assert repo.resolve_event_path("9 - Saros WPP") is None


def test_event_repo_filter_events_end_date_date_only_expands_to_end_of_day(tmp_path):
    repo = EventRepository(data_dir=str(tmp_path))
    df = pd.DataFrame(
        {
            "Start_Time": pd.to_datetime(
                [
                    "2026-01-05 08:00:00",
                    "2026-01-05 10:00:00",
                    "2026-01-05 23:30:00",
                    "2026-01-06 00:30:00",
                ]
            ),
            "Turbine": ["T01"] * 4,
            "Category": ["Downtime"] * 4,
        }
    )
    # Yalnızca tarih gelen end_date seçili günün tamamını kapsar (23:59:59.999999)
    out = repo.filter_events(df, start_date="2026-01-05", end_date="2026-01-05")
    assert len(out) == 3
    assert out["Start_Time"].max() == pd.Timestamp("2026-01-05 23:30:00")
    assert (out["Start_Time"].dt.date == pd.Timestamp("2026-01-05").date()).all()

    # Saat bileşeni olan end_date aynen sınır olarak kullanılır
    out2 = repo.filter_events(df, end_date="2026-01-05 10:00:00")
    assert len(out2) == 2
    assert out2["Start_Time"].max() == pd.Timestamp("2026-01-05 10:00:00")

    # YYYY-MM-DD + başka saat içermeyen Timestamp da gün sonuna genişler
    out3 = repo.filter_events(df, end_date=pd.Timestamp("2026-01-05"))
    assert len(out3) == 3


# ---------------------------------------------------------------------------
# 2) config_repository & audit_logger: bağlantı kapanır, init uyarısı, 12 hex ID
# ---------------------------------------------------------------------------
def _assert_closed(conn):
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")


def test_config_repository_closes_every_sqlite_connection(tmp_path, monkeypatch):
    created = []
    orig_get_conn = BaseSqliteRepository.get_connection

    def tracking_get_conn(self_):
        conn = orig_get_conn(self_)
        created.append(conn)
        return conn

    monkeypatch.setattr(BaseSqliteRepository, "get_connection", tracking_get_conn)
    # Canlı legacy JSON dosyalarına dokunma: izole yollar
    monkeypatch.setattr(cr, "LEGACY_TEAMS_JSON", str(tmp_path / "teams_config.json"))
    monkeypatch.setattr(cr, "LEGACY_AUTO_REPORTS_JSON", str(tmp_path / "auto_reports.json"))
    repo = cr.ConfigRepository(db_path=str(tmp_path / "config.db"))
    assert repo.set_config("k1", {"x": 1}) is True
    assert repo.get_config("k1") == {"x": 1}
    assert repo.get_config("yok", default={"d": 2}) == {"d": 2}

    # init + set + 2 get = en az 4 bağlantı açıldı ve TAMAMI kapatıldı
    assert len(created) >= 4
    for conn in created:
        _assert_closed(conn)


def test_config_repository_init_error_is_logged_as_warning(tmp_path, monkeypatch, caplog):
    # Geçerli bir dosya değil de mevcut bir klasör yolu verilince sqlite açılamaz
    bad_dir = tmp_path / "db_as_dir"
    bad_dir.mkdir()
    monkeypatch.setattr(
        cr.BaseSqliteRepository,
        "get_connection",
        lambda self_: sqlite3.connect(str(bad_dir)),  # OperationalError: unable to open database file
    )
    with caplog.at_level(logging.WARNING, logger="repositories.config_repository"):
        repo = cr.ConfigRepository(db_path=str(bad_dir))
    assert repo._initialized is False
    assert any(
        "ConfigRepository veritabanı başlatma hatası" in r.message and r.levelno >= logging.WARNING
        for r in caplog.records
    )


def test_audit_logger_closes_connections_and_uses_12_hex_uuid(tmp_path, monkeypatch):
    import audit_logger as al

    db_file = tmp_path / "audit.db"
    monkeypatch.setattr(al, "DB_FILE", str(db_file))
    monkeypatch.setattr(al, "LEGACY_JSON_FILE", str(tmp_path / "audit_logs.json"))
    monkeypatch.setattr(al, "_initialized", False)
    monkeypatch.setattr(al, "_last_legacy_sync", 0.0)

    created = []
    orig_get_connection = al.get_connection

    def tracking_get_connection():
        conn = orig_get_connection()
        created.append(conn)
        return conn

    monkeypatch.setattr(al, "get_connection", tracking_get_connection)

    assert al.log_activity("Modul", "Menu", "Sekme", "TEST", "DALGA3-D3A-KAPATMA-TESTI", saha="Test") is True
    logs = al.load_audit_logs(limit=20)
    mine = [l for l in logs if l.get("detay") == "DALGA3-D3A-KAPATMA-TESTI"]
    assert len(mine) == 1

    # Yeni ID formatı: LOG-YYYYMMDD-<12 haneli büyük hex>
    import re as _re

    log_id = str(mine[0]["id"])
    assert _re.match(r"^LOG-\d{8}-[0-9A-F]{12}$", log_id), log_id

    assert len(created) >= 3  # init_db + log_activity + load_audit_logs
    for conn in created:
        _assert_closed(conn)


# ---------------------------------------------------------------------------
# 3) report_preset_repo: busy_timeout, formats str sarmalama, ham hata sızmaz
# ---------------------------------------------------------------------------
def _patch_preset_db(monkeypatch, tmp_path):
    monkeypatch.setattr(rpr, "get_db_path", lambda: str(tmp_path / "report_presets.db"))


def test_report_preset_connect_sets_busy_timeout_and_wal(tmp_path, monkeypatch):
    _patch_preset_db(monkeypatch, tmp_path)
    conn = rpr._connect()
    try:
        busy = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        jmode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        sync = conn.execute("PRAGMA synchronous;").fetchone()[0]
    finally:
        conn.close()
    assert int(busy) == 5000
    assert str(jmode).lower() == "wal"
    assert int(sync) == 1  # NORMAL


def test_report_preset_formats_string_is_wrapped_not_split_into_chars(tmp_path, monkeypatch):
    _patch_preset_db(monkeypatch, tmp_path)
    ok, msg = rpr.save_user_preset(
        "User1", "PDF Taslagi", "single", ["9 - Saros WPP"], ["kpi_kartlari"], "PDF"
    )
    assert ok is True, msg
    rows = rpr.list_user_presets("user1")
    assert len(rows) == 1
    assert rows[0]["formats"] == ["PDF"]  # list("PDF") = ["P","D","F"] değil
    assert rows[0]["username"] == "user1"
    assert rows[0]["preset_name"] == "PDF Taslagi"

    # Listeyle gelen formats aynen korunur
    ok2, _ = rpr.save_user_preset(
        "User1", "Coklu", "all", ["9 - Saros WPP"], ["blok"], ["PDF", "HTML"]
    )
    assert ok2 is True
    rows2 = {r["preset_name"]: r for r in rpr.list_user_presets("user1")}
    assert rows2["Coklu"]["formats"] == ["PDF", "HTML"]


class _FailingConn:
    def __init__(self, exc):
        self.exc = exc
        self.closed = False

    def execute(self, *args, **kwargs):
        raise self.exc

    def commit(self):
        pass

    def close(self):
        self.closed = True


def test_report_preset_hides_raw_sqlite_error_and_logs_warning(tmp_path, monkeypatch, caplog):
    _patch_preset_db(monkeypatch, tmp_path)
    fc = _FailingConn(sqlite3.OperationalError("database is locked: RAW_SQLITE_SECRET"))
    monkeypatch.setattr(rpr, "_connect", lambda: fc)

    with caplog.at_level(logging.WARNING, logger="repositories.report_preset_repo"):
        ok, msg = rpr.save_user_preset("user1", "Taslak", "single", ["p"], ["b"], ["PDF"])
    assert ok is False
    assert "RAW_SQLITE_SECRET" not in msg
    assert "database is locked" not in msg.lower()
    assert "Taslak kaydedilemedi" in msg
    assert fc.closed is True
    assert any("RAW_SQLITE_SECRET" in r.message and r.levelno >= logging.WARNING for r in caplog.records)

    # _connect'in kendisi hata fırlatsa da ham istisna kullanıcıya dönmez, bağlantı akışı temiz
    fc2 = _FailingConn(sqlite3.OperationalError("disk I/O error RAW_DISK_ERR"))
    monkeypatch.setattr(rpr, "_connect", lambda: fc2)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="repositories.report_preset_repo"):
        ok2, msg2 = rpr.delete_user_preset("user1", "Taslak")
    assert ok2 is False
    assert "RAW_DISK_ERR" not in msg2
    assert "Taslak silinemedi" in msg2
    assert fc2.closed is True
    assert any("RAW_DISK_ERR" in r.message for r in caplog.records)

    # _connect hiç açılamazsa (ör. kilitli db) save yine sade Türkçe mesaj döner
    def _boom():
        raise sqlite3.OperationalError("unable to open database file RAW_OPEN_ERR")

    monkeypatch.setattr(rpr, "_connect", _boom)
    ok3, msg3 = rpr.save_user_preset("user1", "Taslak", "single", ["p"], ["b"], ["PDF"])
    assert ok3 is False
    assert "RAW_OPEN_ERR" not in msg3
    assert "Taslak kaydedilemedi" in msg3


# ---------------------------------------------------------------------------
# 4) curtailment_alert_repo: _connect PRAGMA'ları
# ---------------------------------------------------------------------------
def test_curtailment_alert_repo_connect_sets_busy_timeout_and_synchronous(tmp_path):
    conn = car._connect(str(tmp_path / "curtailment_alerts.db"))
    try:
        busy = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        sync = conn.execute("PRAGMA synchronous;").fetchone()[0]
        jmode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
    finally:
        conn.close()
    assert int(busy) == 5000
    assert int(sync) == 1  # NORMAL
    assert str(jmode).lower() == "wal"


# ---------------------------------------------------------------------------
# 5) action_repo: oku-değiştir-yaz işlemleri threading.Lock altında
# ---------------------------------------------------------------------------
def _patch_action_tracker(monkeypatch):
    state = {"store": [], "locked_in_load": [], "locked_in_save": []}

    def _fake_load():
        state["locked_in_load"].append(ac._ACTION_LOCK.locked())
        data = [dict(a) for a in state["store"]]
        time.sleep(0.02)
        return data

    def _fake_save(actions):
        state["locked_in_save"].append(ac._ACTION_LOCK.locked())
        time.sleep(0.02)
        state["store"] = [dict(a) for a in actions]
        return True

    monkeypatch.setattr(ac, "init_actions_storage", lambda: None)
    monkeypatch.setattr(ac, "tracker_load_actions", _fake_load)
    monkeypatch.setattr(ac, "tracker_save_actions", _fake_save)
    return state


def test_action_repo_has_process_wide_lock_and_uses_it(monkeypatch):
    state = _patch_action_tracker(monkeypatch)
    assert hasattr(ac._ACTION_LOCK, "acquire") and hasattr(ac._ACTION_LOCK, "release")
    assert ac._ACTION_LOCK.locked() is False

    repo = ac.ActionRepository()
    assert repo.save_action({"id": "a1", "plant": "P1", "status": "open"}) is True
    assert state["locked_in_load"] and all(state["locked_in_load"])
    assert state["locked_in_save"] and all(state["locked_in_save"])

    assert repo.delete_action("a1") is True
    assert all(state["locked_in_save"])

    repo.save_action({"id": "a2", "plant": "P1", "status": "open"})
    assert repo.update_action_status("a2", "closed", "not") is True
    assert state["store"][0]["status"] == "closed"
    assert state["store"][0]["closure_notes"] == "not"
    assert all(state["locked_in_load"]) and all(state["locked_in_save"])
    assert ac._ACTION_LOCK.locked() is False


def test_action_repo_concurrent_saves_do_not_lose_updates(monkeypatch):
    state = _patch_action_tracker(monkeypatch)
    repo = ac.ActionRepository()

    errors = []

    def _worker(action_id):
        try:
            repo.save_action({"id": action_id, "plant": "P1", "status": "open"})
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    t1 = threading.Thread(target=_worker, args=("c1",))
    t2 = threading.Thread(target=_worker, args=("c2",))
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert not errors
    ids = sorted(a["id"] for a in state["store"])
    assert ids == ["c1", "c2"]  # kilit olmasaydı son yazan diğerini ezer, tek kayıt kalırdı
