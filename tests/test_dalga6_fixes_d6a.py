# -*- coding: utf-8 -*-
"""DALGA 6 (FAZ D6-A) — güvenlik, yetki fail-closed ve kayıt ezilme (ID çakışması) testleri.

Kapsam (5 madde):
1. utils/role_manager.py: `_company_allows` hata halinde False + warning;
   `filter_df_by_authorized_plants` kısıtlı kullanıcıda `plant_col` yoksa boş df;
   `can_update_financial_ptf` yalnızca owner / ALL_PLANTS_ROLES;
   `get_user_overrides` derin kopya döndürür.
2. auth/auth_manager.py: bilinmeyen OS kullanıcısı SSO'da `admin`e düşmez + hata;
   `users[st.session_state.username]` yerine `.get(...)` güvenli erişim.
3. utils/anomaly_manager.py: `MAN-YYYYMMDD-NNN` gün içi maksimum sıra + 1;
   silme `cur.rowcount > 0`; SQLite yazım hatasında sahte başarı yok (`None`).
4. utils/action_tracker.py: `ACT-YYYYMMDD-NNN` gün içi maksimum sıra + 1;
   baştaki `import datetime` gölgelemesi kaldırıldı.
5. teams_notifier.py: `enabled` yoksa kapalı (fail-closed); boş/geçersiz webhook
   URL'si `True`/simülasyon yerine `False` + açık "gönderilmedi" mesajı döner.
"""
from __future__ import annotations

import copy
import datetime as dt
import logging
import re
from pathlib import Path

import pandas as pd
import pytest

KOK = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# 1) utils/role_manager.py
# ---------------------------------------------------------------------------
def test_company_allows_fail_closed_on_exception(monkeypatch, caplog):
    from utils import role_manager as rm
    import config.company as company_mod

    monkeypatch.setattr(company_mod, "get_module_enabled", lambda _m: True)
    assert rm._company_allows("turbine") is True
    monkeypatch.setattr(company_mod, "get_module_enabled", lambda _m: False)
    assert rm._company_allows("turbine") is False

    def _boom(_m):
        raise RuntimeError("company.yaml okunamadi")

    monkeypatch.setattr(company_mod, "get_module_enabled", _boom)
    with caplog.at_level(logging.WARNING, logger="utils.role_manager"):
        assert rm._company_allows("turbine") is False
        assert rm.can_access_module("Sistem Yöneticisi", "turbine") is False
    assert any("fail-closed" in r.getMessage().lower() for r in caplog.records)


def test_filter_df_by_authorized_plants_missing_column_fail_closed(caplog):
    from utils import role_manager as rm

    df = pd.DataFrame({"x": [1, 2], "v": ["a", "b"]})
    with caplog.at_level(logging.WARNING, logger="utils.role_manager"):
        out = rm.filter_df_by_authorized_plants(
            df, "plant_id", "İşletme Teknisyeni", "9 - Saros WPP"
        )
    # Kısıtlı kullanıcıya kolon yok diye tüm satırlar dönmez (veri sızıntısı yok).
    assert out.empty
    assert list(out.columns) == list(df.columns)
    assert out is not df
    assert any(
        "plant_id" in r.getMessage() and "fail-closed" in r.getMessage().lower()
        for r in caplog.records
    )

    # Tüm-saha yetkisi olan kullanıcı için kolon gerekmez, çerçeve aynen döner.
    assert rm.filter_df_by_authorized_plants(df, "plant_id", "Sistem Yöneticisi", "") is df

    # Boş df / None aynen döner.
    bos = pd.DataFrame()
    assert rm.filter_df_by_authorized_plants(bos, "plant_id", "X", "Y") is bos
    assert rm.filter_df_by_authorized_plants(None, "plant_id", "X", "Y") is None

    # Kolon varken normal satır bazlı süzme korunur.
    df2 = pd.DataFrame({"plant_id": ["9 - Saros WPP", "2 - Bandirma WPP"], "v": [1, 2]})
    out2 = rm.filter_df_by_authorized_plants(df2, "plant_id", "İşletme Teknisyeni", "9 - Saros WPP")
    assert out2["v"].tolist() == [1]


def test_can_update_financial_ptf_only_owner_or_all_plants_roles():
    from utils import role_manager as rm

    # Tek sahalı roller user_plant 'Tümü'/'Tüm Santraller' olsa bile global PTF güncelleyemez.
    for role in (
        "Şef Teknisyen",
        "Mühendis",
        "Saha Teknisyeni",
        "İşletme Teknisyeni",
        "Teknisyen",
        "Operatör",
        "Santral Yöneticisi",
    ):
        for up in ("9 - Saros WPP", "Tümü", "Tüm Santraller", ""):
            assert rm.can_update_financial_ptf(role, up, "kullanici1") is False, (role, up)

    # Owner her rol/sahada True.
    assert rm.can_update_financial_ptf("Şef Teknisyen", "9 - Saros WPP", "mskaraoglu") is True
    assert rm.can_update_financial_ptf("", "Tümü", "MSKARAOGLU") is True

    # ALL_PLANTS_ROLES True.
    for role in (
        "Sistem Yöneticisi",
        "Enerji Santralleri Genel Müdür Yardımcısı",
        "Santraller İşletme Müdürü",
        "Santraller İş Zekası ve Bölge Müdürü",
        "Santraller Elektrik Altyapı ve Bölge Müdürü",
    ):
        assert rm.can_update_financial_ptf(role, "9 - Saros WPP", "yonetici1") is True

    # Anonim fail-closed.
    assert rm.can_update_financial_ptf("", "", "") is False


def test_get_user_overrides_returns_deepcopy(monkeypatch):
    from utils import role_manager as rm

    cached = {
        "_user_overrides": {
            "alice": {"modules": ["turbine"], "pages": {"turbine": ["Sayfa A"]}},
        }
    }
    monkeypatch.setattr(rm, "_load_role_permissions_cached_ro", lambda: cached)

    ov1 = rm.get_user_overrides()
    assert ov1 == cached["_user_overrides"]
    assert ov1 is not cached["_user_overrides"]

    # Çağıranın mutasyonu süreç önbelleğini bozmaz.
    ov1["alice"]["modules"].append("analysis")
    ov1["alice"]["pages"]["turbine"].append("HACK")
    ov1["bob"] = {"modules": [], "pages": {}}

    ov2 = rm.get_user_overrides()
    assert ov2 == {"alice": {"modules": ["turbine"], "pages": {"turbine": ["Sayfa A"]}}}
    assert cached["_user_overrides"] == {
        "alice": {"modules": ["turbine"], "pages": {"turbine": ["Sayfa A"]}}
    }

    entry = rm.get_user_override("alice")
    entry["modules"].append("forecast")
    assert cached["_user_overrides"]["alice"]["modules"] == ["turbine"]


# ---------------------------------------------------------------------------
# 2) auth/auth_manager.py
# ---------------------------------------------------------------------------
def test_sso_unknown_os_user_is_not_mapped_to_admin():
    from auth import auth_manager as am

    users = {
        "can.yakut": {"name": "Can Yakut", "role": "Santral Yöneticisi", "plant": "Tümü"},
        "admin": {"name": "Admin", "role": "Sistem Yöneticisi", "plant": "Tümü"},
        "mskaraoglu": {"name": "MSK", "role": "Sistem Yöneticisi", "plant": "Tümü"},
    }
    # Kayıtlı olmayan OS kullanıcısı admin'e yönlendirilmez.
    assert am._resolve_sso_auto_login_user("bilinmeyen.os", users) is None
    assert am._resolve_sso_auto_login_user("", users) is None
    assert am._resolve_sso_auto_login_user(None, users) is None
    assert am._resolve_sso_auto_login_user("bilinmeyen.os", {}) is None
    # Kayıtlı kullanıcı kendi hesabına gider (küçük/büyük harf toleransı).
    assert am._resolve_sso_auto_login_user("can.yakut", users) == "can.yakut"
    assert am._resolve_sso_auto_login_user("CAN.YAKUT", users) == "can.yakut"
    # "admin" yalnızca gerçekten OS kullanıcısı olarak kayıtlıysa döner.
    assert am._resolve_sso_auto_login_user("admin", users) == "admin"

    src = (KOK / "auth" / "auth_manager.py").read_text(encoding="utf-8")
    assert 'detected_os_user if detected_os_user in users else "admin"' not in src
    assert "else \"admin\"" not in src
    assert "Kurumsal kullanıcı sistemde tanımlı değil." in src
    assert "_resolve_sso_auto_login_user(detected_os_user, users)" in src
    assert "if not target_auth_user:" in src
    # users[st.session_state.username] doğrudan indeksleme yerine .get koruması
    assert "users[st.session_state.username]" not in src
    assert "st.session_state.user = users.get(st.session_state.username, {})" in src


class _SessionState(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __setattr__(self, name, value):
        self[name] = value

    def __delattr__(self, name):
        del self[name]


class _FakeStOverlay:
    def __init__(self, initial=None):
        self.session_state = _SessionState(initial or {})
        self.query_params = {}
        self.markdowns = []
        self.errors = []
        self.rerun_calls = 0

    def markdown(self, msg, *a, **k):
        self.markdowns.append(msg)

    def error(self, msg, *a, **k):
        self.errors.append(msg)

    def rerun(self):
        self.rerun_calls += 1


def test_render_login_overlay_missing_user_does_not_keyerror(monkeypatch):
    from auth import auth_manager as am
    import theme
    import data_processor
    import config.plant_registry as plant_registry

    fake = _FakeStOverlay({"username": "silinmis.kullanici", "show_overlay": True})
    monkeypatch.setattr(am, "st", fake)
    monkeypatch.setattr(am.time, "sleep", lambda *_a, **_k: None)
    monkeypatch.setattr(theme, "get_logo_base64", lambda: None)
    monkeypatch.setattr(am, "get_app_logo_base64", lambda: (None, None))
    monkeypatch.setattr(plant_registry, "get_default_plant_id", lambda: "2 - Bandirma WPP")
    monkeypatch.setattr(data_processor, "load_power_curve_master", lambda: ({}, {}))

    # Kullanıcı giriş ile splash arasında silinmiş olsa bile KeyError ile çökmemeli.
    am.render_login_overlay({"admin": {"name": "Admin", "plant": "Tümü"}})

    assert fake.rerun_calls == 1
    assert fake.session_state.logged_in is True
    assert fake.session_state.show_overlay is False
    assert fake.session_state.user == {"username": "silinmis.kullanici"}
    assert fake.query_params["u"] == "silinmis.kullanici"


# ---------------------------------------------------------------------------
# 3) utils/anomaly_manager.py
# ---------------------------------------------------------------------------
def _patch_anomaly_paths(monkeypatch, tmp_path):
    import utils.anomaly_manager as am

    monkeypatch.setattr(am, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(am, "ANOMALIES_DB_FILE", str(tmp_path / "manual_anomalies.db"))
    monkeypatch.setattr(am, "MANUAL_ANOMALIES_FILE", str(tmp_path / "manual_anomalies.json"))
    monkeypatch.setattr(am, "_initialized", False)
    return am


def test_manual_anomaly_id_helper_uses_max_sequence():
    from utils.anomaly_manager import _next_manual_anomaly_id

    now = dt.datetime(2026, 12, 20, 10, 0, 0)
    assert _next_manual_anomaly_id([], now) == "MAN-20261220-001"
    recs = [
        {"id": "MAN-20261220-001"},
        {"id": "MAN-20261220-003"},
        {"id": "MAN-20261219-099"},
        {"id": "MAN-20261220-abc"},
        {"id": "bozuk"},
        "bozuk-satir",
        {},
    ]
    assert _next_manual_anomaly_id(recs, now) == "MAN-20261220-004"
    assert _next_manual_anomaly_id([{"id": "MAN-20261220-009-ek"}], now) == "MAN-20261220-010"


def test_manual_anomaly_delete_middle_does_not_overwrite_existing(monkeypatch, tmp_path):
    am = _patch_anomaly_paths(monkeypatch, tmp_path)

    r1 = am.save_manual_anomaly("P1", "WTG01", "Kategori", "D1", "A1")
    r2 = am.save_manual_anomaly("P1", "WTG02", "Kategori", "D2", "A2")
    r3 = am.save_manual_anomaly("P1", "WTG03", "Kategori", "D3", "A3")
    assert r1 and r2 and r3
    assert [r["id"].rsplit("-", 1)[1] for r in (r1, r2, r3)] == ["001", "002", "003"]

    # Ortadaki kaydı sil: eski kod count_today+1 = 3 → 003'ü ezerdi.
    assert am.delete_manual_anomaly(r2["id"]) is True
    r4 = am.save_manual_anomaly("P1", "WTG04", "Kategori", "D4", "A4")
    assert r4 is not None
    assert r4["id"] != r3["id"]
    assert r4["id"].endswith("-004")

    loaded = {a["id"]: a for a in am.load_manual_anomalies()}
    assert set(loaded) == {r1["id"], r3["id"], r4["id"]}
    assert loaded[r3["id"]]["turbine"] == "WTG03"
    assert loaded[r3["id"]]["diagnosis"] == "D3"
    assert loaded[r4["id"]]["turbine"] == "WTG04"

    # Silme rowcount: olmayan / tekrar silinen ID False döner.
    assert am.delete_manual_anomaly(r2["id"]) is False
    assert am.delete_manual_anomaly("MAN-00000000-999") is False

    # SQLite yazım hatası: sahte başarı döndürmez (None) ve kayıt eklenmez.
    orig_get_db = am._get_db

    def _fail_get_db():
        raise RuntimeError("disk full")

    monkeypatch.setattr(am, "_get_db", _fail_get_db)
    assert am.save_manual_anomaly("P1", "WTG05", "Kategori", "D5", "A5") is None
    monkeypatch.setattr(am, "_get_db", orig_get_db)
    loaded2 = am.load_manual_anomalies()
    assert len(loaded2) == 3
    assert all(a["turbine"] != "WTG05" for a in loaded2)


# ---------------------------------------------------------------------------
# 4) utils/action_tracker.py
# ---------------------------------------------------------------------------
def test_action_id_helper_uses_max_sequence():
    from utils.action_tracker import _next_daily_action_id

    now = dt.datetime(2026, 12, 20, 10, 0, 0)
    assert _next_daily_action_id([], now) == "ACT-20261220-001"
    actions = [
        {"id": "ACT-20261220-001"},
        {"id": "ACT-20261220-003-WTG01"},
        {"id": "ACT-20261219-090"},
        {"id": "ACT-20261220-kotu"},
        {"id": "baska"},
        None,
    ]
    assert _next_daily_action_id(actions, now) == "ACT-20261220-004"
    assert _next_daily_action_id([{"id": "ACT-20261220-007"}], now) == "ACT-20261220-008"


def test_action_create_after_delete_does_not_overwrite_existing(monkeypatch):
    import utils.action_tracker as at

    store = []

    def _load():
        return copy.deepcopy(store)

    def _save(lst):
        store.clear()
        store.extend(copy.deepcopy(lst))

    monkeypatch.setattr(at, "load_actions", _load)
    monkeypatch.setattr(at, "save_actions", _save)
    monkeypatch.setattr(at, "resolve_target_entity", lambda _e: ("Test Firma", "Test Kişi"))

    today = dt.datetime.now().strftime("%Y%m%d")
    store.extend(
        [
            {
                "id": f"ACT-{today}-001",
                "plant": "P1",
                "turbines": ["T1"],
                "anomaly_type": "Eski-1",
                "status": "Çözüldü & Kapatıldı",
                "subject": "eski 001",
            },
            {
                "id": f"ACT-{today}-003",
                "plant": "P1",
                "turbines": ["T3"],
                "anomaly_type": "Eski-3",
                "status": "Çözüldü & Kapatıldı",
                "subject": "eski 003",
            },
        ]
    )

    # 002 silinmiş gibi: eski kod len(actions)+1 = 3 → 003'ü ezerdi.
    new_rec = at.create_action(
        plant="P1",
        turbines=["T9"],
        anomaly_type="Yeni",
        subject="yeni aksiyon",
        recipients=["test@borusan.com"],
        created_by="Test",
    )
    assert new_rec["id"] == f"ACT-{today}-004"
    ids = [a["id"] for a in store]
    assert len(ids) == 3 and len(set(ids)) == 3
    old3 = next(a for a in store if a["id"] == f"ACT-{today}-003")
    assert old3["subject"] == "eski 003"  # 003 ezilmemiş

    # Split batch ID de max+1'den gelir; mevcut kayıtları ezmez.
    batch = at.create_action(
        plant="P1",
        turbines=["T1", "T2"],
        anomaly_type="YeniSplit",
        subject="split",
        recipients=["test@borusan.com"],
        created_by="Test",
        split_by_turbine=True,
        per_turbine_details={"T1": {"impact_mwh": 5}, "T2": {"impact_mwh": 7}},
    )
    assert batch["id"] == f"ACT-{today}-005-T1"
    ids2 = [a["id"] for a in store]
    assert f"ACT-{today}-005-T1" in ids2 and f"ACT-{today}-005-T2" in ids2
    assert len(ids2) == len(set(ids2)) == 5
    assert next(a for a in store if a["id"] == f"ACT-{today}-003")["subject"] == "eski 003"

    src = (KOK / "utils" / "action_tracker.py").read_text(encoding="utf-8")
    lines = src.splitlines()
    assert not any(re.match(r"^\s*import datetime\s*$", ln) for ln in lines[:15])
    assert "from datetime import datetime, timedelta" in src
    assert "len(actions) + 1" not in src
    assert src.count("_next_daily_action_id(actions, now)") == 2


# ---------------------------------------------------------------------------
# 5) teams_notifier.py
# ---------------------------------------------------------------------------
def test_teams_notifier_missing_enabled_is_disabled_and_invalid_url_is_false(monkeypatch):
    import teams_notifier as tn

    posted = []
    logged = []

    def _fail_post(*a, **k):
        posted.append((a, k))
        raise AssertionError("Geçersiz URL için HTTP çağrısı yapılmamalı")

    monkeypatch.setattr(tn.requests, "post", _fail_post)
    monkeypatch.setattr(tn, "log_activity", lambda **k: logged.append(k))

    op = {
        "id": "ISL-1",
        "santral": "P1",
        "sistem": "Sistem",
        "olay": "Arıza",
        "durum": "Aktif",
        "baslangic_tarihi": "20.12.2026 10:00",
    }

    # enabled anahtarı yok → fail-closed kapalı.
    monkeypatch.setattr(
        tn,
        "get_teams_config",
        lambda: {"webhook_url": "https://example.webhook.office.com/webhookb2/abc"},
    )
    ok, msg = tn.send_teams_operation_notification(op, event_type="OPEN")
    assert ok is False
    assert "devre dışı" in msg
    assert posted == [] and logged == []

    # enabled False → kapalı.
    monkeypatch.setattr(
        tn,
        "get_teams_config",
        lambda: {"enabled": False, "webhook_url": "https://example.webhook.office.com/webhookb2/abc"},
    )
    ok, msg = tn.send_teams_operation_notification(op, event_type="OPEN")
    assert ok is False and "devre dışı" in msg

    # Boş / geçersiz / yanlış yazılmış URL → False + açık mesaj, HTTP yok, sahte başarı yok.
    for bad_url in ("", "http://localhost:8000/yanlis", "https://example.com/teams", "htp:/bozuk"):
        posted.clear()
        logged.clear()
        monkeypatch.setattr(
            tn,
            "get_teams_config",
            lambda u=bad_url: {"enabled": True, "webhook_url": u},
        )
        ok, msg = tn.send_teams_operation_notification(op, event_type="OPEN")
        assert ok is False, bad_url
        assert "gönderilmedi" in msg.lower()
        assert posted == [], f"Geçersiz URL için POST yapılmamalı: {bad_url}"
        assert len(logged) == 1
        assert "Gönderilmedi" in logged[0].get("detay", "")

    # Geçerli canlı URL yolu korunur (HTTP 200 → True).
    class _Resp:
        status_code = 200
        text = "ok"

    monkeypatch.setattr(tn.requests, "post", lambda *a, **k: _Resp())
    monkeypatch.setattr(
        tn,
        "get_teams_config",
        lambda: {"enabled": True, "webhook_url": "https://example.webhook.office.com/webhookb2/abc"},
    )
    ok, msg = tn.send_teams_operation_notification(op, event_type="OPEN")
    assert ok is True

    src = (KOK / "teams_notifier.py").read_text(encoding="utf-8")
    assert 'cfg.get("enabled", True)' not in src
    assert 'cfg.get("enabled", False)' in src
    assert "Teams bildirim kartı oluşturuldu ve loglandı" not in src
    assert "Teams bildirimi gönderilmedi" in src
    assert "Simülasyon Modu" not in src
