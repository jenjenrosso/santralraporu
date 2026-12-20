# -*- coding: utf-8 -*-
"""DALGA 5 (FAZ D5-A) — İşletme ve varlık sayfalarında fail-open yetki & veri bütünlüğü testleri.

Kapsam (5 madde):
1. views_isletme/2_Yetkinlik_ve_Egitimler.py: yetki filtresi hatasında fail-closed boş liste/DF;
   geçersiz bitiş tarihinde kalan_gun 0 değil NaN, durum "Belirsiz Tarih".
2. training_tabs/tab_certificates.py & tab_plans.py: `_cert_see_all` hata halinde False;
   geçersiz plan tarihi 999 değil NaN / "Tarih Belirsiz", 1 hafta filtresine girmez.
3. views_isletme/4_Periyodik_Termin_Takibi.py: çok-saha yetkisi hatasında False; boş oturumda
   varsayılan rol Sistem Yöneticisi değil; hatırlatma listesi yetkisiz santral sızdırmaz.
4. views_isletme/3_Islem_Kaydi.py: boş oturumda varsayılan rol salt-okunur "İzleyici";
   views_isletme/11_Salt_Ariza_Bakim.py: kapatma hatasında st.rerun çağrılmaz (mesaj silinmez).
5. views_assets/1_Envanter_Ozeti.py: "Varlık Ağacı" kartı kısıtlı kullanıcıda yetkili
   santrallerle süzülmüş varlık sayısını gösterir.
"""
from __future__ import annotations

import ast
import datetime
import importlib.util
import logging
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

KOK = Path(__file__).resolve().parent.parent


def _load_module(rel_path: str, mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, str(KOK / rel_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1) views_isletme/2_Yetkinlik_ve_Egitimler.py
# ---------------------------------------------------------------------------
def test_yetkinlik_filter_errors_are_fail_closed(monkeypatch, caplog):
    mod = _load_module("views_isletme/2_Yetkinlik_ve_Egitimler.py", "yetkinlik_d5a_mod")
    captured = {}

    monkeypatch.setattr(mod, "inject_corporate_css", lambda: None)
    monkeypatch.setattr(mod, "render_page_header_with_plant", lambda *a, **k: None)
    monkeypatch.setattr(mod, "render_horizontal_tabs", lambda options, key=None, **k: options[0])
    monkeypatch.setattr(
        mod, "load_certificates",
        lambda: [
            {
                "saha": "9 - Saros WPP", "personel": "Ali Veli", "egitim_adi": "GWO BST",
                "baslangic_tarihi": "2026-01-01", "bitis_tarihi": "2027-01-01",
            }
        ],
    )
    monkeypatch.setattr(
        mod, "load_training_plans",
        lambda: [{"saha": "9 - Saros WPP", "personel": "Ali Veli", "egitim_adi": "GWO BST", "durum": "📅 Planlandı"}],
    )

    def _render_cert(df_certs, cert_data, plan_data):
        captured["df_certs"] = df_certs
        captured["plan_data"] = plan_data

    monkeypatch.setattr(mod, "render_cert_tab", _render_cert)
    monkeypatch.setattr(mod, "render_plan_tab", lambda *a, **k: None)

    import utils.role_manager as rm

    def _boom(*a, **k):
        raise RuntimeError("rol servisi çöktü")

    monkeypatch.setattr(rm, "is_plant_authorized", _boom)
    monkeypatch.setattr(rm, "filter_df_by_authorized_plants", _boom)

    with caplog.at_level(logging.WARNING, logger="views_isletme.2_Yetkinlik_ve_Egitimler"):
        mod.render()

    assert captured["plan_data"] == []
    assert isinstance(captured["df_certs"], pd.DataFrame)
    assert captured["df_certs"].empty
    assert "eğitim planı yetki filtresi uygulanamadı" in caplog.text
    assert "sertifika yetki filtresi uygulanamadı" in caplog.text


def test_yetkinlik_nat_bitis_tarihi_belirsiz_tarih_not_zero(monkeypatch):
    mod = _load_module("views_isletme/2_Yetkinlik_ve_Egitimler.py", "yetkinlik_d5a_mod2")
    captured = {}

    monkeypatch.setattr(mod, "inject_corporate_css", lambda: None)
    monkeypatch.setattr(mod, "render_page_header_with_plant", lambda *a, **k: None)
    monkeypatch.setattr(mod, "render_horizontal_tabs", lambda options, key=None, **k: options[0])
    monkeypatch.setattr(
        mod, "load_certificates",
        lambda: [
            {
                "saha": "9 - Saros WPP", "personel": "Ali Veli", "egitim_adi": "GWO BST",
                "baslangic_tarihi": "2026-01-01", "bitis_tarihi": "2027-01-01",
            },
            {
                "saha": "9 - Saros WPP", "personel": "Ayşe Yılmaz", "egitim_adi": "İlkyardım",
                "baslangic_tarihi": "gecersiz", "bitis_tarihi": "bozuk-tarih",
            },
        ],
    )
    monkeypatch.setattr(mod, "load_training_plans", lambda: [])
    monkeypatch.setattr(mod, "render_cert_tab", lambda df_certs, *a, **k: captured.update(df_certs=df_certs))
    monkeypatch.setattr(mod, "render_plan_tab", lambda *a, **k: None)

    import utils.role_manager as rm

    monkeypatch.setattr(rm, "is_plant_authorized", lambda *a, **k: True)
    monkeypatch.setattr(rm, "filter_df_by_authorized_plants", lambda df, col, *a, **k: df)

    mod.render()
    df = captured["df_certs"]
    assert len(df) == 2
    bad = df[df["personel"] == "Ayşe Yılmaz"].iloc[0]
    assert pd.isna(bad["kalan_gun"]), "NaT bitiş tarihi 0 gün olmamalı (NaN/pd.NA kalmalı)"
    assert bad["durum"] == "Belirsiz Tarih"
    good = df[df["personel"] == "Ali Veli"].iloc[0]
    assert pd.notna(good["kalan_gun"]) and good["kalan_gun"] > 0
    assert good["durum"] != "Belirsiz Tarih"


# ---------------------------------------------------------------------------
# 2) tab_certificates.py & tab_plans.py
# ---------------------------------------------------------------------------
def test_cert_tab_see_all_helper_fail_closed(monkeypatch, caplog):
    mod = _load_module("views_isletme/training_tabs/tab_certificates.py", "tab_cert_d5a_mod")
    import utils.role_manager as rm

    def _boom(*a, **k):
        raise RuntimeError("rol modülü arızalı")

    monkeypatch.setattr(rm, "has_all_plants_access", _boom)
    with caplog.at_level(logging.WARNING, logger="views_isletme.training_tabs.tab_certificates"):
        assert mod._cert_see_all_plants() is False
    assert "kısıtlı görünüm" in caplog.text

    monkeypatch.setattr(rm, "has_all_plants_access", lambda *a, **k: True)
    assert mod._cert_see_all_plants() is True
    monkeypatch.setattr(rm, "has_all_plants_access", lambda *a, **k: False)
    assert mod._cert_see_all_plants() is False

    src = (KOK / "views_isletme/training_tabs/tab_certificates.py").read_text(encoding="utf-8")
    assert "_cert_see_all = True" not in src
    assert "_cert_see_all = _cert_see_all_plants()" in src


def test_cert_tab_remaining_days_text_handles_nan():
    mod = _load_module("views_isletme/training_tabs/tab_certificates.py", "tab_cert_d5a_mod2")
    assert mod._format_kalan_str(np.nan) == "⚪ Belirsiz Tarih"
    assert mod._format_kalan_str(None) == "⚪ Belirsiz Tarih"
    assert "nan" not in mod._format_kalan_str(np.nan).lower()
    assert mod._format_kalan_str(-5) == "🔴 5 gün geçti"
    assert mod._format_kalan_str(10) == "🟠 10 gün kaldı"
    assert mod._format_kalan_str(120) == "🟢 120 gün kaldı"


def test_plans_invalid_start_dt_is_nan_not_999_and_excluded_from_one_week():
    mod = _load_module("views_isletme/training_tabs/tab_plans.py", "tab_plan_d5a_mod")
    today = datetime.date(2026, 3, 20)
    starts = pd.Series(pd.to_datetime(["2026-03-25", "2026-04-20", None, "bozuk-tarih"], errors="coerce"))
    kalan = mod._calc_egitime_kalan_gun(starts, today)
    assert kalan.iloc[0] == pytest.approx(5.0)
    assert kalan.iloc[1] == pytest.approx(31.0)
    assert pd.isna(kalan.iloc[2]) and pd.isna(kalan.iloc[3])
    assert not bool((kalan.iloc[2:] == 999).any())

    # 1 hafta filtresi: NaN karşılaştırmaları False → belirsiz tarih listeye girmez
    durum = pd.Series(["📅 Planlandı"] * 4)
    one_week = kalan[(kalan <= 7) & (kalan >= 0) & (durum == "📅 Planlandı")]
    assert list(one_week.index) == [0]

    # Ekran metni: belirsiz tarih "Tarih Belirsiz"; 999 gün kaldı metni yok
    assert mod._format_plan_remaining(np.nan) == "⚪ Tarih Belirsiz"
    assert "999" not in mod._format_plan_remaining(np.nan)
    assert mod._format_plan_remaining(5) == "🔴 5 gün kaldı (1 Hafta Eşiği)"
    assert mod._format_plan_remaining(12) == "🟠 12 gün kaldı"
    assert mod._format_plan_remaining(30) == "🟢 30 gün kaldı"
    assert mod._format_plan_remaining(-3) == "Geçti (3 gün önce)"

    src = (KOK / "views_isletme/training_tabs/tab_plans.py").read_text(encoding="utf-8")
    assert "999" not in src
    assert "_calc_egitime_kalan_gun(df_plans['start_dt'], today_d)" in src
    assert "_format_plan_remaining(r['egitime_kalan_gun'])" in src


# ---------------------------------------------------------------------------
# 3) 4_Periyodik_Termin_Takibi.py
# ---------------------------------------------------------------------------
def _load_termin_mod():
    return _load_module("views_isletme/4_Periyodik_Termin_Takibi.py", "termin_d5a_mod")


def test_termin_default_role_and_fail_closed_multi_plant():
    mod = _load_termin_mod()
    assert mod._resolve_session_role(None) == "İzleyici"
    assert mod._resolve_session_role("") == "İzleyici"
    assert mod._resolve_session_role("   ") == "İzleyici"
    assert mod._resolve_session_role("Operatör") == "Operatör"
    assert mod._resolve_session_role("Sistem Yöneticisi") == "Sistem Yöneticisi"

    src = (KOK / "views_isletme/4_Periyodik_Termin_Takibi.py").read_text(encoding="utf-8")
    assert "logged_user.get('role', 'Sistem Yöneticisi')" not in src
    assert "user_role = _resolve_session_role(logged_user.get('role'))" in src
    assert "is_multi_plant_user = True" not in src
    assert "is_multi_plant_user = False" in src


def test_termin_reminder_events_scoped_to_authorized_plants():
    mod = _load_termin_mod()
    today = datetime.date(2026, 3, 20)
    termin_data = [
        # Yetkili saha (Saros) — yaklaşan, planlanmamış → hatırlatmaya girer
        {"id": "TRM-1", "santral": "9 - Saros WPP", "termin_tarihi": "2026-04-01",
         "planlandi": False, "sorumlu_temsilci": "Ali Saros", "sorumlu_email": "ali@saros.example"},
        # Yetkisiz saha (Bandirma) — aynı tarih, sızmamalı
        {"id": "TRM-2", "santral": "2 - Bandirma WPP", "termin_tarihi": "2026-04-01",
         "planlandi": False, "sorumlu_temsilci": "Veli Bandirma", "sorumlu_email": "veli@bandirma.example"},
        # Planlanmış → hariç
        {"id": "TRM-3", "santral": "9 - Saros WPP", "termin_tarihi": "2026-03-25", "planlandi": True},
        # 60 günden uzak → hariç
        {"id": "TRM-4", "santral": "9 - Saros WPP", "termin_tarihi": "2026-06-15", "planlandi": False},
        # Geçersiz tarih → hariç (çökmemeli)
        {"id": "TRM-5", "santral": "9 - Saros WPP", "termin_tarihi": "bozuk", "planlandi": False},
        # Süresi geçmiş yetkili kayıt → girer
        {"id": "TRM-6", "santral": "9 - Saros WPP", "termin_tarihi": "2026-03-01", "planlandi": False},
    ]

    df_tf_saros = pd.DataFrame([{"santral": "9 - Saros WPP"}])
    out = mod._build_reminder_events(termin_data, df_tf_saros, today)
    ids = [e["id"] for e in out]
    assert ids == ["TRM-1", "TRM-6"]
    joined = " | ".join(f"{e.get('sorumlu_temsilci')} {e.get('sorumlu_email')} {e.get('santral')}" for e in out)
    assert "Bandirma" not in joined and "Veli" not in joined

    # Tüm sahalara yetkili kullanıcı iki sahayı da görür
    df_tf_all = pd.DataFrame([{"santral": "9 - Saros WPP"}, {"santral": "2 - Bandirma WPP"}])
    out_all = mod._build_reminder_events(termin_data, df_tf_all, today)
    assert [e["id"] for e in out_all] == ["TRM-1", "TRM-2", "TRM-6"]

    # df_tf boşsa fail-closed: hiçbir hatırlatma üretilmez
    assert mod._build_reminder_events(termin_data, pd.DataFrame(), today) == []
    assert mod._build_reminder_events(termin_data, None, today) == []
    assert mod._build_reminder_events([], df_tf_saros, today) == []

    src = (KOK / "views_isletme/4_Periyodik_Termin_Takibi.py").read_text(encoding="utf-8")
    assert "crit_events = _build_reminder_events(termin_data, df_tf, today)" in src


# ---------------------------------------------------------------------------
# 4) 3_Islem_Kaydi.py & 11_Salt_Ariza_Bakim.py
# ---------------------------------------------------------------------------
def test_islem_kaydi_empty_user_default_role_is_readonly():
    mod = _load_module("views_isletme/3_Islem_Kaydi.py", "islem_d5a_mod")
    assert mod._resolve_session_role(None) == "İzleyici"
    assert mod._resolve_session_role("") == "İzleyici"
    assert mod._resolve_session_role("Operatör") == "Operatör"
    assert mod._resolve_session_role("Sistem Yöneticisi") == "Sistem Yöneticisi"

    src = (KOK / "views_isletme/3_Islem_Kaydi.py").read_text(encoding="utf-8")
    assert 'logged_user.get("role", "Sistem Yöneticisi")' not in src
    assert 'user_role = _resolve_session_role(logged_user.get("role"))' in src
    # Teams sekmesi kapısı hâlâ yalnızca gerçek Sistem Yöneticisi'ne açık
    assert 'is_sys_admin = (str(user_role).strip() == "Sistem Yöneticisi")' in src


def test_salt_ariza_close_error_does_not_rerun_immediately():
    rel = "views_isletme/11_Salt_Ariza_Bakim.py"
    src = (KOK / rel).read_text(encoding="utf-8")
    tree = ast.parse(src)

    try_nodes = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Try):
            seg = ast.get_source_segment(src, n) or ""
            if "dismiss_substation_alert" in seg:
                try_nodes.append(n)
    assert try_nodes, "dismiss_substation_alert try bloğu bulunamadı"
    node = try_nodes[0]
    assert node.handlers, "except handler yok"
    for handler in node.handlers:
        seg_h = ast.get_source_segment(src, handler) or ""
        assert "st.error" in seg_h, "Hata mesajı kullanıcıya gösterilmeli"
        rerun_calls = [
            c for c in ast.walk(handler)
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == "rerun"
        ]
        assert rerun_calls == [], "except içinde st.rerun() hata mesajını silmemeli"

    assert "_dis_ok = False" in src and "if _dis_ok:" in src
    # Başarılı kapanış hâlâ rerun eder
    assert "st.session_state.pop(\"sub_alert_prefill\", None)" in src


# ---------------------------------------------------------------------------
# 5) views_assets/1_Envanter_Ozeti.py: Varlık Ağacı kartı yetki süzgeci
# ---------------------------------------------------------------------------
class _Ctx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeStInv:
    def __init__(self, user):
        self.session_state = {"user": user}

    def columns(self, n):
        return [_Ctx() for _ in range(n)]

    def markdown(self, *a, **k):
        pass

    def success(self, *a, **k):
        pass

    def info(self, *a, **k):
        pass

    def warning(self, *a, **k):
        pass

    def dataframe(self, *a, **k):
        pass


def _run_inventory(monkeypatch, see_all: bool):
    mod = _load_module("views_assets/1_Envanter_Ozeti.py", f"envanter_d5a_{see_all}")
    cards = []
    monkeypatch.setattr(mod, "inject_corporate_css", lambda: None)
    monkeypatch.setattr(mod, "render_page_header", lambda *a, **k: None)
    monkeypatch.setattr(mod, "render_section_header", lambda *a, **k: None)
    monkeypatch.setattr(mod, "render_metric_card", lambda title, value, sub="", color="": cards.append((title, value)))
    monkeypatch.setattr(
        mod, "ensure_master_assets_seeded",
        lambda: {
            "plants": 10, "turbines": 100, "transformers": 20, "substation_assets": 30,
            "personnel": 40, "assets": 99, "asset_type_templates": 7,
        },
    )
    monkeypatch.setattr(mod, "get_data_health_report", lambda: [])
    monkeypatch.setattr(mod, "can_edit_master_assets", lambda *a, **k: False)
    monkeypatch.setattr(mod, "st", _FakeStInv({"role": "Teknisyen", "username": "tek1"}))

    # repo yardımcıları: Saros yetkili, Bandirma yetkisiz
    monkeypatch.setattr(
        mod.repo, "list_plants",
        lambda *a, **k: pd.DataFrame(
            {
                "plant_id": ["9 - Saros WPP"],
                "display_name": ["Saros WPP"],
                "plant_type": ["RES"],
                "capacity_mw": [143.5],
            }
        ),
    )
    monkeypatch.setattr(mod.repo, "list_turbines", lambda *a, **k: pd.DataFrame({"plant_id": ["9 - Saros WPP", "2 - Bandirma WPP"]}))
    monkeypatch.setattr(mod.repo, "list_transformers", lambda *a, **k: pd.DataFrame({"plant_id": ["9 - Saros WPP"]}))
    monkeypatch.setattr(mod.repo, "list_substation_assets", lambda *a, **k: pd.DataFrame({"plant_id": ["9 - Saros WPP"]}))
    monkeypatch.setattr(mod.repo, "list_personnel", lambda *a, **k: pd.DataFrame({"plant_id": ["9 - Saros WPP"]}))
    monkeypatch.setattr(
        mod.repo, "list_assets",
        lambda *a, **k: pd.DataFrame(
            {"asset_id": ["a1", "a2", "a3"], "plant_id": ["9 - Saros WPP", "9 - Saros WPP", "2 - Bandirma WPP"]}
        ),
    )

    import utils.role_manager as rm

    monkeypatch.setattr(rm, "has_all_plants_access", lambda *a, **k: see_all)
    monkeypatch.setattr(
        rm, "filter_df_by_authorized_plants",
        lambda df, col, *a, **k: df if see_all else df[df[col] == "9 - Saros WPP"],
    )
    monkeypatch.setattr(rm, "is_plant_authorized", lambda *a, **k: see_all or (a and a[0] == "9 - Saros WPP"))

    mod.render()
    return dict(cards), mod


def test_envanter_ozeti_asset_tree_card_filters_assets_for_restricted_user(monkeypatch):
    restricted, _ = _run_inventory(monkeypatch, see_all=False)
    # 3 varlıktan yalnız Saros'un 2 varlığı; global counts['assets']=99 gösterilmez
    assert restricted["Varlık Ağacı"] == "2"
    assert restricted["Varlık Ağacı"] != "99"

    full, _ = _run_inventory(monkeypatch, see_all=True)
    assert full["Varlık Ağacı"] == "99"

    src = (KOK / "views_assets/1_Envanter_Ozeti.py").read_text(encoding="utf-8")
    assert 'df_a = filter_df_by_authorized_plants(repo.list_assets(), "plant_id")' in src
    assert 'n_assets = counts.get("assets", 0) if can_see_all_inv else len(df_a)' in src
    assert 'render_metric_card("Varlık Ağacı", f"{n_assets}"' in src
