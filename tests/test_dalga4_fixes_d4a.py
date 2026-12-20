# -*- coding: utf-8 -*-
"""DALGA 4 (FAZ D4-A) — Sayfa ve bileşenlerde fail-open yetki açıklarının kapatılması testleri.

Kapsam (5 madde):
1. views/9_Filo_Ozeti.py + views/components/fleet_mode_loader.py:
   `filter_authorized_plants` hata verirse tüm santralleri döndürme (logger.warning + []).
2. views/7_Otomatik_Raporlama.py: yetkili santral eşleşmezse tüm santralleri açma;
   `st.warning("Yetkili santral bulunamadı.")` + `st.stop()`.
3. views/16_YAT_Talimat_Kayiplari.py: kısıtlı kullanıcıda `sheet_name` yok / `_short` boşsa
   boş DataFrame + logger.warning; alt-dize araması `regex=False`.
4. views/components/action_tracking_tab.py + action_performance_tab.py:
   `has_all_plants_access` hata verirse `_see_all = False` (fail-closed) + logger.warning.
5. views/components/plant_tag_matrix.py: metadata santral listesi
   `filter_authorized_plants` ile süzülür; hata durumunda boş liste.
"""
from __future__ import annotations

import ast
import logging
import types
from pathlib import Path

import pandas as pd
import pytest

from views.components import fleet_mode_loader as fml
from views.components import plant_tag_matrix as ptm
from views.components import action_tracking_tab as att
from views.components import action_performance_tab as apt

KOK = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Yardımcı: sayfa dosyasından tek fonksiyonu AST ile izole yükle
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


# ---------------------------------------------------------------------------
# 1a) views/9_Filo_Ozeti.py: fail-closed filo santral listesi
# ---------------------------------------------------------------------------
def _load_filo_auth_helper():
    ns_extra = {
        "logger": logging.getLogger("test_filo_ozeti"),
        "get_power_curve_metadata": lambda: ({}, {}, ["9 - Saros WPP", "2 - Bandirma WPP", "6 - Kiyikoy WPP"]),
        "sort_plant_names": lambda xs: sorted(xs),
        "_fleet_stat_mtime_ns": lambda path: 0,
        "oku_daily": lambda p: f"daily_{p}.parquet",
        "oku_scada": lambda p: f"scada_{p}.parquet",
        "oku_event": lambda p: f"event_{p}.parquet",
        "oku_ortak": lambda name: f"ortak_{name}",
    }
    fn, ns = _extract_function("views/9_Filo_Ozeti.py", "_fleet_authorized_plants_and_sig", ns_extra)
    return fn, ns


def test_filo_ozeti_filter_error_returns_empty_plants_fail_closed(monkeypatch, caplog):
    fn, _ = _load_filo_auth_helper()
    import utils.role_manager as rm

    def _boom(*a, **k):
        raise RuntimeError("yetki servisi çöktü")

    monkeypatch.setattr(rm, "filter_authorized_plants", _boom)
    with caplog.at_level(logging.WARNING, logger="test_filo_ozeti"):
        plants_tuple, sig_parts = fn()

    # Fail-open olsaydı 3 santral dönerdi; fail-closed boş tuple döner.
    assert plants_tuple == ()
    # Yalnızca ortak dosya imzası kalır; santral başına imza yoktur.
    assert len(sig_parts) == 1 and sig_parts[0][0] == "__shared__"
    assert "Filo Özeti yetkili santral filtresi uygulanamadı" in caplog.text


def test_filo_ozeti_restricted_user_sees_only_authorized_plants(monkeypatch):
    fn, _ = _load_filo_auth_helper()
    import utils.role_manager as rm

    monkeypatch.setattr(rm, "filter_authorized_plants", lambda plants, *a, **k: ["9 - Saros WPP"])
    plants_tuple, sig_parts = fn()
    assert plants_tuple == ("9 - Saros WPP",)
    # 1 santral + ortak imza
    assert len(sig_parts) == 2


# ---------------------------------------------------------------------------
# 1b) views/components/fleet_mode_loader.py
# ---------------------------------------------------------------------------
def _make_fleet_dirs(tmp_path):
    root = tmp_path / "data" / "santraller"
    (root / "2 - Bandirma WPP").mkdir(parents=True)
    (root / "9 - Saros WPP").mkdir(parents=True)
    return root


def test_fleet_mode_loader_filter_error_returns_empty_list_fail_closed(tmp_path, monkeypatch, caplog):
    _make_fleet_dirs(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(fml, "list_plants", lambda: [{"id": "2 - Bandirma WPP"}, {"id": "9 - Saros WPP"}])
    import utils.role_manager as rm

    def _boom(*a, **k):
        raise RuntimeError("rol servisi yok")

    monkeypatch.setattr(rm, "filter_authorized_plants", _boom)

    without_auth = fml.list_fleet_wind_plants(apply_auth=False)
    assert without_auth == ["2 - Bandirma WPP", "9 - Saros WPP"]

    with caplog.at_level(logging.WARNING, logger="views.components.fleet_mode_loader"):
        out = fml.list_fleet_wind_plants(apply_auth=True)
    assert out == []
    assert "Filo modu yetkili santral filtresi uygulanamadı" in caplog.text


def test_fleet_mode_loader_restricted_user_gets_filtered_list(tmp_path, monkeypatch):
    _make_fleet_dirs(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(fml, "list_plants", lambda: [{"id": "2 - Bandirma WPP"}, {"id": "9 - Saros WPP"}])
    import utils.role_manager as rm

    monkeypatch.setattr(rm, "filter_authorized_plants", lambda plants, *a, **k: ["9 - Saros WPP"])
    assert fml.list_fleet_wind_plants(apply_auth=True) == ["9 - Saros WPP"]


# ---------------------------------------------------------------------------
# 2) views/7_Otomatik_Raporlama.py: yetkili santral eşleşmezse dur
# ---------------------------------------------------------------------------
class _StopPage(Exception):
    pass


class _FakeSt:
    def __init__(self, user):
        self.session_state = {"user": user, "username": user.get("username", "u")}
        self.warnings = []

    def warning(self, msg, *a, **k):
        self.warnings.append(msg)

    def stop(self):
        raise _StopPage()


def _run_report_scope_block(monkeypatch, user, all_plants, all_access):
    from services.report_builder_service import _plant_short_name

    src = (KOK / "views" / "7_Otomatik_Raporlama.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    nodes = []
    started = False
    for n in tree.body:
        seg = ast.get_source_segment(src, n) or ""
        if seg.startswith("logged_user ="):
            started = True
        if started:
            nodes.append(n)
        if started and "allowed_plants = matched" in seg:
            break
    assert started and nodes, "Rapor kapsam bloğu bulunamadı"
    fake_st = _FakeSt(user)
    ns = {
        "st": fake_st,
        "has_all_plants_access": lambda role, plant: all_access,
        "discover_report_plants": lambda: list(all_plants),
        "_plant_short_name": _plant_short_name,
        "logger": logging.getLogger("test_rapor_studyo"),
    }
    stopped = False
    try:
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "<rapor_kapsam>", "exec"), ns)
    except _StopPage:
        stopped = True
    return ns, fake_st, stopped


def test_otomatik_raporlama_no_plant_match_stops_fail_closed():
    user = {"username": "teknisyen1", "role": "Teknisyen", "plant": "Yetkisiz Saha"}
    ns, fake_st, stopped = _run_report_scope_block(
        None, user, ["2 - Bandirma WPP", "9 - Saros WPP"], all_access=False
    )
    assert stopped is True
    assert ns["allowed_plants"] == []
    assert fake_st.warnings == ["Yetkili santral bulunamadı."]


def test_otomatik_raporlama_restricted_match_and_all_access():
    user = {"username": "teknisyen1", "role": "Teknisyen", "plant": "9 - Saros WPP"}
    ns, fake_st, stopped = _run_report_scope_block(
        None, user, ["2 - Bandirma WPP", "9 - Saros WPP"], all_access=False
    )
    assert stopped is False
    assert ns["allowed_plants"] == ["9 - Saros WPP"]
    assert fake_st.warnings == []

    user_all = {"username": "admin", "role": "Sistem Yöneticisi", "plant": "Tümü"}
    ns2, _, stopped2 = _run_report_scope_block(
        None, user_all, ["2 - Bandirma WPP", "9 - Saros WPP"], all_access=True
    )
    assert stopped2 is False
    assert ns2["allowed_plants"] == ["2 - Bandirma WPP", "9 - Saros WPP"]


def test_otomatik_raporlama_source_has_no_fail_open_fallback():
    src = (KOK / "views" / "7_Otomatik_Raporlama.py").read_text(encoding="utf-8")
    assert "matched if matched else all_plants" not in src
    assert "allowed_plants = matched" in src
    assert "Yetkili santral bulunamadı." in src
    assert "st.stop()" in src


# ---------------------------------------------------------------------------
# 3) views/16_YAT_Talimat_Kayiplari.py: _yat_verisi fail-closed
# ---------------------------------------------------------------------------
def _load_yat_helper(tmp_path, df_fake, user):
    pq = tmp_path / "curtailment_intervals.parquet"
    pq.write_bytes(b"x")  # yalnızca os.path.exists kontrolü için
    fake_st = types.SimpleNamespace(session_state={"user": user})
    ns_extra = {
        "os": __import__("os"),
        "st": fake_st,
        "logger": logging.getLogger("test_yat_sayfa"),
        "PARQUET_AD": "curtailment_intervals.parquet",
        "oku_ortak": lambda name: str(pq),
        "load_reconciled_curtailment_dataframe": lambda: df_fake.copy(),
    }
    fn, _ = _extract_function("views/16_YAT_Talimat_Kayiplari.py", "_yat_verisi", ns_extra)
    return fn


def test_yat_page_missing_sheet_name_returns_empty_for_restricted_user(tmp_path, monkeypatch, caplog):
    import utils.role_manager as rm

    monkeypatch.setattr(rm, "has_all_plants_access", lambda role=None, plant=None: False)
    df_no_sheet = pd.DataFrame(
        {"talimat_turu": ["YAT Talimatı", "Enerji Ticaret Curtailment"], "saatlik_kayip_mwh": [10.0, 5.0]}
    )
    fn = _load_yat_helper(tmp_path, df_no_sheet, {"role": "Teknisyen", "plant": "9 - Saros WPP"})
    with caplog.at_level(logging.WARNING, logger="test_yat_sayfa"):
        out = fn()
    assert len(out) == 0
    assert list(out.columns) == list(df_no_sheet.columns)
    assert "sheet_name" in caplog.text

    # Tüm saha yetkisi olan kullanıcı aynı veriyi eksiksiz görür
    monkeypatch.setattr(rm, "has_all_plants_access", lambda role=None, plant=None: True)
    fn_all = _load_yat_helper(tmp_path, df_no_sheet, {"role": "Sistem Yöneticisi", "plant": "Tümü"})
    out_all = fn_all()
    assert len(out_all) == 2


def test_yat_page_empty_short_plant_name_returns_empty_for_restricted_user(tmp_path, monkeypatch, caplog):
    import utils.role_manager as rm

    monkeypatch.setattr(rm, "has_all_plants_access", lambda role=None, plant=None: False)
    df = pd.DataFrame({"sheet_name": ["Saros", "Bandirma"], "talimat_turu": ["YAT", "YAT"]})
    # "9 -  WPP" -> split(" - ")[-1] = " wpp" -> " wpp".replace(" wpp","") = "" (kısa ad boş)
    fn = _load_yat_helper(tmp_path, df, {"role": "Teknisyen", "plant": "9 -  WPP"})
    with caplog.at_level(logging.WARNING, logger="test_yat_sayfa"):
        out = fn()
    assert len(out) == 0
    assert "kısa adı boş" in caplog.text


def test_yat_page_restricted_user_literal_substring_filter(tmp_path, monkeypatch):
    import utils.role_manager as rm

    monkeypatch.setattr(rm, "has_all_plants_access", lambda role=None, plant=None: False)
    df = pd.DataFrame(
        {
            "sheet_name": ["Saros", "Bandirma", "SAROS yeni", "Sarosx"],
            "talimat_turu": ["YAT"] * 4,
        }
    )
    # "9 - Saros WPP" -> _short = "saros" (lower) -> "saros" içeren Satırlar
    fn = _load_yat_helper(tmp_path, df, {"role": "Teknisyen", "plant": "9 - Saros WPP"})
    out = fn()
    assert out["sheet_name"].tolist() == ["Saros", "SAROS yeni", "Sarosx"]

    # Nokta içeren saha adı regex olarak yorumlanmaz (regex=False): "A.B" yalnız "A.B" ile eşleşir
    df2 = pd.DataFrame({"sheet_name": ["A.B", "AxB", "a.b yeni"], "talimat_turu": ["YAT"] * 3})
    fn2 = _load_yat_helper(tmp_path, df2, {"role": "Teknisyen", "plant": "9 - A.B WPP"})
    out2 = fn2()
    assert out2["sheet_name"].tolist() == ["A.B", "a.b yeni"]


def test_yat_page_auth_check_exception_returns_empty(tmp_path, monkeypatch, caplog):
    import utils.role_manager as rm

    def _boom(*a, **k):
        raise RuntimeError("rol servisi yok")

    monkeypatch.setattr(rm, "has_all_plants_access", _boom)
    df = pd.DataFrame({"sheet_name": ["Saros"], "talimat_turu": ["YAT"]})
    fn = _load_yat_helper(tmp_path, df, {"role": "Teknisyen", "plant": "9 - Saros WPP"})
    with caplog.at_level(logging.WARNING, logger="test_yat_sayfa"):
        out = fn()
    assert len(out) == 0
    assert "YAT saha yetkisi denetlenemedi" in caplog.text


# ---------------------------------------------------------------------------
# 4) Aksiyon sekmeleri: has_all_plants_access hatasında fail-closed
# ---------------------------------------------------------------------------
def test_action_tracking_tab_permission_helper_fail_closed(monkeypatch, caplog):
    import utils.role_manager as rm

    def _boom(*a, **k):
        raise RuntimeError("rol modülü arızalı")

    monkeypatch.setattr(rm, "has_all_plants_access", _boom)
    with caplog.at_level(logging.WARNING, logger="views.components.action_tracking_tab"):
        assert att._tracking_see_all_plants() is False
    assert "Aksiyon takibi tüm-saha yetkisi denetlenemedi" in caplog.text

    monkeypatch.setattr(rm, "has_all_plants_access", lambda *a, **k: True)
    assert att._tracking_see_all_plants() is True
    monkeypatch.setattr(rm, "has_all_plants_access", lambda *a, **k: False)
    assert att._tracking_see_all_plants() is False


def test_action_performance_tab_permission_helper_fail_closed(monkeypatch, caplog):
    import utils.role_manager as rm

    def _boom(*a, **k):
        raise RuntimeError("rol modülü arızalı")

    monkeypatch.setattr(rm, "has_all_plants_access", _boom)
    with caplog.at_level(logging.WARNING, logger="views.components.action_performance_tab"):
        assert apt._performance_see_all_plants() is False
    assert "Aksiyon performansı tüm-saha yetkisi denetlenemedi" in caplog.text

    monkeypatch.setattr(rm, "has_all_plants_access", lambda *a, **k: True)
    assert apt._performance_see_all_plants() is True
    monkeypatch.setattr(rm, "has_all_plants_access", lambda *a, **k: False)
    assert apt._performance_see_all_plants() is False


def test_action_tabs_source_no_fail_open_see_all_true():
    src_trk = (KOK / "views" / "components" / "action_tracking_tab.py").read_text(encoding="utf-8")
    src_perf = (KOK / "views" / "components" / "action_performance_tab.py").read_text(encoding="utf-8")
    assert "_trk_see_all = True" not in src_trk
    assert "_perf_see_all = True" not in src_perf
    assert "_trk_see_all = _tracking_see_all_plants()" in src_trk
    assert "_perf_see_all = _performance_see_all_plants()" in src_perf


# ---------------------------------------------------------------------------
# 5) views/components/plant_tag_matrix.py: yetkili santral süzgeci
# ---------------------------------------------------------------------------
class _FakeExpander:
    def __init__(self, title, sink):
        self.title = title
        self.sink = sink

    def __enter__(self):
        self.sink.append(self.title)
        return self

    def __exit__(self, *a):
        return False


class _FakeStMatrix:
    def __init__(self):
        self.captions = []
        self.expanders = []
        self.infos = []

    def caption(self, *a, **k):
        self.captions.append(a[0] if a else "")

    def expander(self, title, expanded=False):
        return _FakeExpander(title, self.expanders)

    def info(self, msg, *a, **k):
        self.infos.append(msg)


def test_plant_tag_matrix_filters_plants_by_authorization(monkeypatch):
    import utils.role_manager as rm

    fake_st = _FakeStMatrix()
    called = []

    def _fake_cov(plant_name):
        called.append(plant_name)
        return {"has_scada": False, "has_event": False, "oem_tables": {}, "oem_summaries": {}}

    monkeypatch.setattr(ptm, "st", fake_st)
    monkeypatch.setattr(ptm, "render_section_header", lambda *a, **k: None)
    monkeypatch.setattr(
        ptm, "load_turbine_metadata",
        lambda: {"9 - Saros WPP": {}, "2 - Bandirma WPP": {}, "6 - Kiyikoy WPP": {}},
    )
    monkeypatch.setattr(ptm, "get_plant_monthly_tag_coverage", _fake_cov)
    monkeypatch.setattr(rm, "filter_authorized_plants", lambda plants, *a, **k: ["9 - Saros WPP"])

    ptm.render_plant_monthly_tag_matrix()
    assert called == ["9 - Saros WPP"]
    assert len(fake_st.expanders) == 1 and "9 - Saros WPP" in fake_st.expanders[0]


def test_plant_tag_matrix_filter_error_hides_all_plants_fail_closed(monkeypatch, caplog):
    import utils.role_manager as rm

    fake_st = _FakeStMatrix()
    called = []

    def _fake_cov(plant_name):
        called.append(plant_name)
        return {"has_scada": False, "has_event": False, "oem_tables": {}, "oem_summaries": {}}

    def _boom(*a, **k):
        raise RuntimeError("yetki filtresi çöktü")

    monkeypatch.setattr(ptm, "st", fake_st)
    monkeypatch.setattr(ptm, "render_section_header", lambda *a, **k: None)
    monkeypatch.setattr(
        ptm, "load_turbine_metadata",
        lambda: {"9 - Saros WPP": {}, "2 - Bandirma WPP": {}, "6 - Kiyikoy WPP": {}},
    )
    monkeypatch.setattr(ptm, "get_plant_monthly_tag_coverage", _fake_cov)
    monkeypatch.setattr(rm, "filter_authorized_plants", _boom)

    with caplog.at_level(logging.WARNING, logger="views.components.plant_tag_matrix"):
        ptm.render_plant_monthly_tag_matrix()
    assert called == []
    assert fake_st.expanders == []
    assert "Santral etiket matrisi yetki filtresi uygulanamadı" in caplog.text
