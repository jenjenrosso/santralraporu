# -*- coding: utf-8 -*-
"""FAZ S-2 (Savant tam sistem denetimi) — güvenlik, RBAC, çapraz-saha izolasyonu ve oturum temizliği testleri.

Kapsam (6 madde):
1. navigation/sidebar_data_and_filters.py: site_list dışındaki kısıtlı saha (ör. 11 - Yedigol HPP)
   fail-closed; yetkisiz rüzgâr santrali açılmaz, kullanıcı uyarılır.
2. views/0_Veri_Yukleme.py + upload_widget.py: trial alıcı listesi yetki kararından çıkarıldı;
   is_editor_authorized / can_commit_active_plant rol + saha yetkisi; upload default False.
3. views/components/action_tracking_tab.py: manuel aksiyon formu yetkili sahalarla sınırlı,
   yetkisiz saha için kayıt reddedilir.
4. services/master_asset_excel.py + 5_Toplu_Excel_Aktarim.py: allowed_plants ile PII/varlık süzme,
   yetkisiz içe aktarma satırı reddi.
5. utils/state_manager.py::clear_user_session_state + sidebar logout + auth login overlay:
   rapor/Excel/önbellek/veri anahtarları temizlenir.
"""
from __future__ import annotations

import ast
import datetime as dt
import io
import logging
import types
from pathlib import Path

import pandas as pd
import pytest

KOK = Path(__file__).resolve().parent.parent

SITE_LIST = [
    "1 - Balabanli WPP",
    "2 - Bandirma WPP",
    "6 - Kiyikoy WPP",
    "9 - Saros WPP",
    "10 - Pelit WPP",
]


class _Ctx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# ---------------------------------------------------------------------------
# 1) Sidebar fail-closed (Yedigol HPP kısıtlı kullanıcı)
# ---------------------------------------------------------------------------
class _FakeStSidebar:
    def __init__(self, state):
        self.session_state = state
        self.warnings = []
        self.markdowns = []
        self.selectboxes = []
        self.buttons = []
        self.columns_called = 0

    def warning(self, msg, *a, **k):
        self.warnings.append(str(msg))

    def markdown(self, msg, *a, **k):
        self.markdowns.append(str(msg))

    def columns(self, *a, **k):
        self.columns_called += 1
        return [_Ctx(), _Ctx(), _Ctx()]

    def button(self, *a, **k):
        self.buttons.append(a)
        return False

    def selectbox(self, label, options, **k):
        self.selectboxes.append((label, list(options)))
        return options[0] if options else None

    def rerun(self):
        pass


def test_sidebar_restricted_non_wind_plant_fail_closed(monkeypatch):
    import navigation.sidebar_data_and_filters as sdf

    state = {
        "user": {"role": "İşletme Teknisyen", "plant": "11 - Yedigol HPP"},
        "selected_plant": "9 - Saros WPP",  # önceki/stale seçim
        "pc_site_list": list(SITE_LIST),
        "pc_mapping_all": {p: {} for p in SITE_LIST},
        "pc_curves": {"PC": pd.DataFrame()},
        "df_scada": pd.DataFrame({"x": [1]}),
        "df_event": pd.DataFrame({"x": [1]}),
    }
    fake = _FakeStSidebar(state)
    monkeypatch.setattr(sdf, "st", fake)

    ret = sdf.render_plant_selector_and_load_data("turb", load_data=True)
    assert ret is None
    assert state["selected_plant"] is None
    assert "df_scada" not in state and "df_event" not in state
    assert any("yetkili rüzgâr santrali bulunamadı" in w.lower() for w in fake.warnings)
    # Saros/Bandirma gibi başka saha seçiciye açılmadı
    assert fake.selectboxes == []

    # Header seçicisi de fail-closed: seçenek çizmez, Saros/Bandirma açılmaz
    state2 = {
        "user": {"role": "İşletme Teknisyen", "plant": "11 - Yedigol HPP"},
        "selected_plant": "9 - Saros WPP",
        "pc_site_list": list(SITE_LIST),
    }
    fake2 = _FakeStSidebar(state2)
    monkeypatch.setattr(sdf, "st", fake2)
    ret2 = sdf.render_header_plant_selector()
    assert ret2 is None
    assert state2["selected_plant"] is None
    assert fake2.selectboxes == []
    assert any("yetkili rüzgâr santrali bulunamadı" in w.lower() for w in fake2.warnings)

    # Yetkili sahası olan kısıtlı kullanıcı kendi santraline sabitlenir
    state3 = {
        "user": {"role": "İşletme Teknisyen", "plant": "2 - Bandirma WPP"},
        "selected_plant": "9 - Saros WPP",
        "pc_site_list": list(SITE_LIST),
    }
    fake3 = _FakeStSidebar(state3)
    monkeypatch.setattr(sdf, "st", fake3)
    assert sdf.render_header_plant_selector() == "2 - Bandirma WPP"
    assert state3["selected_plant"] == "2 - Bandirma WPP"


# ---------------------------------------------------------------------------
# 2) Veri Yükleme yetkisi + upload_widget fail-closed
# ---------------------------------------------------------------------------
def _extract_function(rel_path: str, func_name: str, extra_globals: dict):
    src = (KOK / rel_path).read_text(encoding="utf-8")
    tree = ast.parse(src)
    node = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == func_name
    )
    ns = dict(extra_globals)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(KOK / rel_path), "exec"), ns)
    return ns[func_name], ns


def test_upload_page_authorization_ignores_trial_and_is_role_plant_scoped():
    src = (KOK / "views" / "0_Veri_Yukleme.py").read_text(encoding="utf-8")
    assert "is_authorized_trial_email" not in src
    assert "can_commit_active_plant = _upload_commit_authorized(user_role, active_plant, user_data)" in src
    assert "is_editor_authorized = can_commit_active_plant" in src
    assert "is_editor_authorized=can_commit_active_plant" in src

    # _UPLOAD_COMMIT_ROLES + _upload_commit_authorized fonksiyonunu izole yükle
    tree = ast.parse(src)
    roles = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "_UPLOAD_COMMIT_ROLES" for t in node.targets
        ):
            roles = ast.literal_eval(node.value)
            break
    assert roles is not None
    fn, _ = _extract_function(
        "views/0_Veri_Yukleme.py",
        "_upload_commit_authorized",
        {"_UPLOAD_COMMIT_ROLES": roles, "logger": logging.getLogger("test_upload_s2")},
    )

    # TRIAL_MODE=false benzeri ortamda izleyici/yetkisiz kullanıcı editör değil
    assert fn("İzleyici", "9 - Saros WPP", {"role": "İzleyici", "plant": "9 - Saros WPP"}) is False
    assert fn("İşletme Teknisyeni", "9 - Saros WPP", {"role": "İşletme Teknisyeni", "plant": "9 - Saros WPP"}) is False
    # Kısıtlı rol başka sahadan yazamaz, kendi sahasından yazabilir
    assert fn("Mühendis", "2 - Bandirma WPP", {"role": "Mühendis", "plant": "9 - Saros WPP"}) is False
    assert fn("Mühendis", "9 - Saros WPP", {"role": "Mühendis", "plant": "9 - Saros WPP"}) is True
    assert fn("Sistem Yöneticisi", "9 - Saros WPP", {"role": "Sistem Yöneticisi", "plant": "Tümü"}) is True


def test_upload_widget_default_false_and_commit_helper_rejects_unauthorized(monkeypatch, caplog):
    import inspect
    import utils.role_manager as rm
    from views.components import upload_widget as uw

    sig = inspect.signature(uw.render_upload_center)
    assert sig.parameters["is_editor_authorized"].default is False

    called = {"ingest": 0}

    def _boom_ingest(*a, **k):
        called["ingest"] += 1
        raise AssertionError("Yetkisiz commit'te ingest çağrılmamalı")

    import services.ingestion_service as ing
    monkeypatch.setattr(ing, "ingest_scada_dataframe", _boom_ingest)
    monkeypatch.setattr(ing, "ingest_event_dataframe", _boom_ingest)
    monkeypatch.setattr(rm, "is_plant_authorized", lambda plant, *a, **k: False)

    class _UI:
        def __init__(self):
            self.errors = []

        def error(self, msg, *a, **k):
            self.errors.append(str(msg))

    ui = _UI()
    with caplog.at_level(logging.WARNING, logger="views.components.upload_widget"):
        ok = uw.process_uploaded_files(
            active_plant="9 - Saros WPP",
            safe_plant="9_Saros_WPP",
            scada_file=None,
            event_file=None,
            ui=ui,
            is_editor_authorized=True,
        )
    assert ok is False
    assert called["ingest"] == 0
    assert ui.errors and "yetkiniz yok" in ui.errors[0].lower()
    assert any("Yetkisiz veri yükleme/yazma denemesi engellendi" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------
# 3) Manuel aksiyon formu çapraz-saha yazımı
# ---------------------------------------------------------------------------
class _FakeStAction:
    def __init__(self, state, submit=False, select_override=None):
        self.session_state = state
        self.submit = submit
        self.select_override = select_override or {}
        self.errors = []
        self.warnings = []
        self.successes = []
        self.select_options = {}
        self.rerun_count = 0

    def expander(self, *a, **k):
        return _Ctx()

    def form(self, *a, **k):
        return _Ctx()

    def columns(self, n):
        return [_Ctx() for _ in range(n)]

    def selectbox(self, label, options, **k):
        opts = list(options)
        self.select_options[label] = opts
        for key, val in self.select_override.items():
            if key in label:
                return val
        return opts[0] if opts else None

    def text_input(self, label, **k):
        if "Türbin" in label:
            return "WTG01"
        if "Muhatap" in label:
            return "saha@borusan.com"
        if "Konu" in label:
            return "Test konusu"
        if "Dönem" in label:
            return "01.12.2026 – 07.12.2026"
        return ""

    def text_area(self, *a, **k):
        return "not"

    def number_input(self, *a, **k):
        return 10.0

    def form_submit_button(self, *a, **k):
        return self.submit

    def error(self, msg, *a, **k):
        self.errors.append(str(msg))

    def warning(self, msg, *a, **k):
        self.warnings.append(str(msg))

    def success(self, msg, *a, **k):
        self.successes.append(str(msg))

    def rerun(self):
        self.rerun_count += 1


def test_manual_action_form_restricts_options_and_rejects_unauthorized_plant(monkeypatch):
    from views.components import action_tracking_tab as att

    calls = []

    def _fake_create_action(**kwargs):
        calls.append(kwargs)
        return {"id": "ACT-S2-1", "target_company": "Test", "target_person": "Kisi"}

    monkeypatch.setattr(att, "create_action", _fake_create_action)

    state = {
        "user": {"role": "Şef Teknisyen", "plant": "9 - Saros WPP", "name": "Sef"},
        "pc_mapping_all": {p: {} for p in SITE_LIST},
    }
    fake = _FakeStAction(state, submit=True, select_override={"Santral / Saha": "2 - Bandirma WPP"})
    monkeypatch.setattr(att, "st", fake)
    att._render_manual_action_form("9 - Saros WPP", ["9 - Saros WPP", "2 - Bandirma WPP"])

    # Seçenekler yalnızca yetkili saha: Saros
    assert fake.select_options["Santral / Saha*"] == ["9 - Saros WPP"]
    # Formdan zorla başka saha gönderilse bile kayıt reddedilir
    assert calls == []
    assert any("Bu santral için aksiyon oluşturma yetkiniz yok." in e for e in fake.errors)
    assert fake.successes == []


def test_manual_action_form_allows_authorized_plant(monkeypatch):
    from views.components import action_tracking_tab as att

    calls = []

    def _fake_create_action(**kwargs):
        calls.append(kwargs)
        return {"id": "ACT-S2-2", "target_company": "Test", "target_person": "Kisi"}

    monkeypatch.setattr(att, "create_action", _fake_create_action)
    state = {
        "user": {"role": "Şef Teknisyen", "plant": "9 - Saros WPP", "name": "Sef"},
        "pc_mapping_all": {p: {} for p in SITE_LIST},
    }
    fake = _FakeStAction(state, submit=True)
    monkeypatch.setattr(att, "st", fake)
    att._render_manual_action_form("9 - Saros WPP", ["9 - Saros WPP"])
    assert len(calls) == 1
    assert calls[0]["plant"] == "9 - Saros WPP"
    assert fake.successes


# ---------------------------------------------------------------------------
# 4) Toplu Excel şablonu PII/varlık sızıntısı & yetkisiz içe aktarma
# ---------------------------------------------------------------------------
def _read_xlsx(data: bytes) -> pd.DataFrame:
    return pd.read_excel(io.BytesIO(data))


def test_build_excel_template_filters_plants_and_pii(monkeypatch):
    from services import master_asset_excel as mae

    fake_tables = {
        "list_plants": pd.DataFrame(
            [
                {"plant_id": "9 - Saros WPP", "display_name": "Saros", "capacity_mw": 148.5},
                {"plant_id": "2 - Bandirma WPP", "display_name": "Bandirma", "capacity_mw": 90.0},
            ]
        ),
        "list_turbines": pd.DataFrame(
            [
                {"plant_id": "9 - Saros WPP", "turbine_code": "WTG01", "model": "GE5.5", "rated_kw": 5500},
                {"plant_id": "2 - Bandirma WPP", "turbine_code": "WTG01", "model": "V90", "rated_kw": 3000},
            ]
        ),
        "list_transformers": pd.DataFrame(
            [
                {"plant_id": "9 - Saros WPP", "name": "Saros Ana", "brand": "ABB"},
                {"plant_id": "2 - Bandirma WPP", "name": "Bandirma Ana", "brand": "Siemens"},
            ]
        ),
        "list_substation_assets": pd.DataFrame(
            [
                {"plant_id": "9 - Saros WPP", "tag_code": "SAR-CT-1", "asset_type": "CT"},
                {"plant_id": "2 - Bandirma WPP", "tag_code": "BAN-CT-1", "asset_type": "CT"},
            ]
        ),
        "list_personnel": pd.DataFrame(
            [
                {
                    "full_name": "Saros Personel", "username": "saros.kisi", "plant_id": "9 - Saros WPP",
                    "title": "Teknisyen", "role": "Saha Teknisyen", "email": "saros@example.com",
                    "phone": "555-1111", "status": "Aktif",
                },
                {
                    "full_name": "Bandirma Gizli", "username": "bandirma.kisi", "plant_id": "2 - Bandirma WPP",
                    "title": "Müdür", "role": "Santral Yöneticisi", "email": "bandirma.gizli@example.com",
                    "phone": "555-9999", "status": "Aktif",
                },
            ]
        ),
        "list_assets": pd.DataFrame(
            [
                {"asset_id": "a1", "plant_id": "9 - Saros WPP", "asset_code": "A-SAR-1", "parent_asset_id": "", "name": "Saros Alt"},
                {"asset_id": "a2", "plant_id": "2 - Bandirma WPP", "asset_code": "A-BAN-1", "parent_asset_id": "", "name": "Bandirma Alt"},
            ]
        ),
    }
    for name, df in fake_tables.items():
        monkeypatch.setattr(mae.repo, name, lambda *a, _df=df, **k: _df.copy())

    # Personel PII: yalnız Saros satırı, Bandirma personeli/iletişim bilgisi sızmaz
    raw_personel = mae.build_excel_template(
        "Personel", include_existing=True, allowed_plants=["9 - Saros WPP"]
    )
    df_p = _read_xlsx(raw_personel)
    assert df_p["plant_id"].tolist() == ["9 - Saros WPP"]
    assert df_p["full_name"].tolist() == ["Saros Personel"]
    assert "bandirma.gizli@example.com" not in df_p.to_string()
    assert "555-9999" not in df_p.to_string()

    # Diğer varlık tabloları da süzülür
    for entity, col in (
        ("Santraller", "plant_id"),
        ("Türbinler", "plant_id"),
        ("Güç Trafoları", "plant_id"),
        ("Şalt Ekipmanları (CT/VT/Kesici)", "plant_id"),
        ("🌳 Hiyerarşik Varlık / Alt Ekipmanlar", "plant_id"),
    ):
        df_e = _read_xlsx(mae.build_excel_template(entity, include_existing=True, allowed_plants=["9 - Saros WPP"]))
        assert set(df_e[col].astype(str).tolist()) == {"9 - Saros WPP"}, entity

    # Boş yetkili liste: hiç veri satırı gelmez (sadece başlık şablonu)
    df_empty = _read_xlsx(mae.build_excel_template("Personel", include_existing=True, allowed_plants=[]))
    assert df_empty.empty

    # allowed_plants=None (tüm-saha çağrısı) tüm veriyi getirir + alias çalışır
    df_all = _read_xlsx(mae.build_master_excel_template("Personel", include_existing=True))
    assert set(df_all["plant_id"].tolist()) == {"9 - Saros WPP", "2 - Bandirma WPP"}


def test_import_excel_bulk_rejects_unauthorized_plant_rows(monkeypatch):
    from services import master_asset_excel as mae

    upserted = []

    def _fake_upsert_personnel(rec, username="sistem", db_path=None):
        upserted.append(str(rec.get("plant_id")))
        return "ok"

    monkeypatch.setattr(mae.repo, "upsert_personnel", _fake_upsert_personnel)

    df_in = pd.DataFrame(
        [
            {"full_name": "Izinli", "username": "i1", "plant_id": "9 - Saros WPP", "email": "i@x.com"},
            {"full_name": "Yasak", "username": "y1", "plant_id": "2 - Bandirma WPP", "email": "y@x.com"},
        ]
    )
    buf = io.BytesIO()
    df_in.to_excel(buf, index=False)
    ok_n, errs = mae.import_excel_bulk(
        "Personel", buf.getvalue(), username="tester", allowed_plants=["9 - Saros WPP"]
    )
    assert ok_n == 1
    assert upserted == ["9 - Saros WPP"]
    assert len(errs) == 1 and "yetkiniz yok" in errs[0].lower()


def test_excel_view_allowed_plants_helper_never_none_for_restricted(monkeypatch):
    fn, _ = _extract_function(
        "views_assets/5_Toplu_Excel_Aktarim.py",
        "_resolve_allowed_plants_for_excel",
        {"logger": logging.getLogger("test_excel_view_s2")},
    )
    all_ids = list(SITE_LIST)
    assert fn("Sistem Yöneticisi", "Tümü", all_ids) is None
    assert fn("Mühendis", "9 - Saros WPP", all_ids) == ["9 - Saros WPP"]
    assert fn("İşletme Teknisyeni", "11 - Yedigol HPP", all_ids) == []

    # Hata durumunda asla None dönmez (fail-closed boş liste)
    import utils.role_manager as rm
    monkeypatch.setattr(rm, "has_all_plants_access", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    out = fn("Mühendis", "9 - Saros WPP", all_ids)
    assert out == [] and out is not None


# ---------------------------------------------------------------------------
# 5) Oturum temizliği (clear_user_session_state + logout + login overlay)
# ---------------------------------------------------------------------------
def test_clear_user_session_state_removes_outputs_and_caches(monkeypatch):
    import utils.state_manager as sm

    state = {
        "rs_generated_files": {"pdf": b"x"},
        "_epias_xlsx_payload": b"x",
        "_action_perf_xlsx_payload": b"x",
        "_yat_xlsx_payload": b"x",
        "act_excel_bytes": b"x",
        "_perf_snapshot_cache": {"k": 1},
        "_wind_prep_cache": {"k": 2},
        "df_scada": pd.DataFrame({"a": [1]}),
        "df_event": pd.DataFrame({"a": [1]}),
        "selected_plant": "9 - Saros WPP",
        "user": {"role": "Mühendis"},
        "username": "eski.kullanici",
        "active_module": "turbine",
        "show_overlay": False,
        "logged_in": True,
        "upload_widget_version": 3,
    }
    fake = types.SimpleNamespace(session_state=state)
    monkeypatch.setattr(sm, "st", fake)

    removed = sm.clear_user_session_state()
    assert len(removed) > 0
    for key in (
        "rs_generated_files", "_epias_xlsx_payload", "_action_perf_xlsx_payload",
        "_yat_xlsx_payload", "act_excel_bytes", "_perf_snapshot_cache", "_wind_prep_cache",
        "df_scada", "df_event", "selected_plant", "user", "username", "active_module",
    ):
        assert key not in state, f"{key} temizlenmedi"
    # Güvenli UI/altyapı beyaz listesi korunur
    assert state["show_overlay"] is False
    assert state["logged_in"] is True
    assert state["upload_widget_version"] == 3


def test_logout_button_and_login_overlay_use_shared_session_clear(monkeypatch):
    import navigation.sidebar as sb
    import auth.auth_manager as am

    src_sidebar = (KOK / "navigation" / "sidebar.py").read_text(encoding="utf-8")
    src_auth = (KOK / "auth" / "auth_manager.py").read_text(encoding="utf-8")
    assert "clear_user_session_state" in src_sidebar
    assert "clear_user_session_state" in src_auth

    # Logout akışı: tüm kullanıcı/rapor anahtarları temizlenir, logged_in False, rerun
    state = {
        "user": {"role": "Mühendis"},
        "rs_generated_files": {"pdf": b"x"},
        "_epias_xlsx_payload": b"x",
        "df_scada": pd.DataFrame({"a": [1]}),
        "selected_plant": "9 - Saros WPP",
        "active_module": "turbine",
        "logged_in": True,
        "show_overlay": False,
    }
    qp = {"u": ["eski"]}

    class _QP(dict):
        def clear(self):
            super().clear()

    qp_obj = _QP(qp)

    class _FakeStLogout:
        def __init__(self):
            self.session_state = state
            self.query_params = qp_obj
            self.rerun_count = 0

        def button(self, *a, **k):
            return True

        def rerun(self):
            self.rerun_count += 1

    fake_logout = _FakeStLogout()
    monkeypatch.setattr(sb, "st", fake_logout)
    sb.render_logout_button("test")
    assert state.get("logged_in") is False
    assert "rs_generated_files" not in state and "_epias_xlsx_payload" not in state
    assert "df_scada" not in state and "selected_plant" not in state and "user" not in state
    assert qp_obj == {}
    assert fake_logout.rerun_count == 1

    # Login overlay: yeni girişte eski kullanıcı çıktıları temizlenir, hedef kullanıcı korunur
    overlay_state = {
        "username": "yeni.kullanici",
        "show_overlay": True,
        "rs_generated_files": {"pdf": b"eski"},
        "_yat_xlsx_payload": b"eski",
        "_perf_snapshot_cache": {"k": 1},
        "df_scada": pd.DataFrame({"a": [1]}),
        "selected_plant": "9 - Saros WPP",
    }

    class _OverlayState(dict):
        def __getattr__(self, name):
            try:
                return self[name]
            except KeyError as exc:
                raise AttributeError(name) from exc

        def __setattr__(self, name, value):
            self[name] = value

    overlay_state = _OverlayState(overlay_state)

    class _FakeStOverlay:
        def __init__(self):
            self.session_state = overlay_state
            self.query_params = {}
            self.rerun_count = 0

        def markdown(self, *a, **k):
            pass

        def error(self, *a, **k):
            pass

        def rerun(self):
            self.rerun_count += 1

    import theme
    import data_processor
    import config.plant_registry as plant_registry

    fake_overlay = _FakeStOverlay()
    monkeypatch.setattr(am, "st", fake_overlay)
    monkeypatch.setattr(am.time, "sleep", lambda *a, **k: None)
    monkeypatch.setattr(theme, "get_logo_base64", lambda: None)
    monkeypatch.setattr(am, "get_app_logo_base64", lambda: (None, None))
    monkeypatch.setattr(plant_registry, "get_default_plant_id", lambda: "2 - Bandirma WPP")
    monkeypatch.setattr(data_processor, "load_power_curve_master", lambda: ({}, {}))

    am.render_login_overlay({"yeni.kullanici": {"name": "Yeni", "plant": "9 - Saros WPP"}})
    assert "rs_generated_files" not in overlay_state
    assert "_yat_xlsx_payload" not in overlay_state
    assert "_perf_snapshot_cache" not in overlay_state
    assert overlay_state["logged_in"] is True
    assert overlay_state["user"]["username"] == "yeni.kullanici"
