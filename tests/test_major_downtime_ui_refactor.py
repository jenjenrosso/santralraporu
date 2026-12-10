"""Major Durus 3 sekmeli moduler yapi testleri.

Kapsam: updated_by gocu + preserve_audit dallari, Excel ureteci + 3 yeni sutun,
duzenlemede akilli yeniden-hesaplama karari. data/'ya yazilmaz (tmp_path).
"""
import pandas as pd

import repositories.major_downtime_repo as repo
from views.components.major_downtime_edit_tab import (
    needs_loss_recalc,
    resolve_end_from_inputs,
    _clear_date_key,
    can_delete_major_downtime,
    build_inline_edit_df,
    extract_inline_edit_changes,
    build_upsert_payload,
)
from views.components.upload_overlay import render_upload_overlay, set_action_result_modal
from views.components.major_downtime_export import (
    build_major_downtime_excel_bytes,
    format_created_at_display,
    format_created_display,
    format_last_edit_display,
)


def _fresh_db(tmp_path, monkeypatch):
    db = tmp_path / "major_ui_refactor.db"
    monkeypatch.setattr(repo, "MAJOR_DB_PATH", db)
    monkeypatch.setattr(repo, "_SCHEMA_READY", False)
    return db


def _payload(**kw):
    base = {
        "plant_id": "2 - Bandirma WPP",
        "turbine": "WTG01",
        "component": "Gearbox (Disli Kutusu)",
        "category": "Major Komponent Hasari",
        "damage_reason": "Rulman hasari",
        "start_ts": "2026-10-10 10:00:00",
        "end_ts": "2026-10-12 10:00:00",
        "is_ongoing": 0,
        "computed_lost_kwh": 5000.0,
        "loss_source": "SCADA + Guc Egrisi",
        "created_by": "operator_a",
    }
    base.update(kw)
    return base


def test_updated_by_migration_and_insert_defaults(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, monkeypatch)
    rid = repo.upsert_major_downtime(_payload(), db_path=db)
    rec = repo.get_major_downtime(rid, db_path=db)
    assert rec["created_by"] == "operator_a"
    assert rec["created_at"]
    assert rec["updated_at"]
    assert rec["updated_by"] == ""


def test_preserve_audit_false_updates_audit(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, monkeypatch)
    rid = repo.upsert_major_downtime(_payload(), db_path=db)
    before = repo.get_major_downtime(rid, db_path=db)
    repo.upsert_major_downtime(
        {"id": rid, **_payload(damage_reason="Guncellendi", updated_by="editor_b")},
        db_path=db,
    )
    after = repo.get_major_downtime(rid, db_path=db)
    assert after["damage_reason"] == "Guncellendi"
    # created korunur, updated yazilir.
    assert after["created_by"] == before["created_by"] == "operator_a"
    assert after["created_at"] == before["created_at"]
    assert after["updated_by"] == "editor_b"


def test_preserve_audit_true_keeps_audit_and_updates_values(tmp_path, monkeypatch):
    db = _fresh_db(tmp_path, monkeypatch)
    rid = repo.upsert_major_downtime(_payload(), db_path=db)
    repo.upsert_major_downtime(
        {"id": rid, **_payload(damage_reason="Sistem yeniledi", updated_by="editor_b")},
        db_path=db,
    )
    marked = repo.get_major_downtime(rid, db_path=db)
    assert marked["updated_by"] == "editor_b"
    # Sistem yenilemesi: deger degisir, denetim izi degismez.
    repo.upsert_major_downtime(
        {
            "id": rid,
            **_payload(
                damage_reason="Sistem yeniledi",
                computed_lost_kwh=7777.0,
                loss_source="Open-Meteo",
                updated_by="sistem",
            ),
        },
        db_path=db,
        preserve_audit=True,
    )
    after = repo.get_major_downtime(rid, db_path=db)
    assert float(after["computed_lost_kwh"]) == 7777.0
    assert after["loss_source"] == "Open-Meteo"
    assert after["updated_by"] == "editor_b"
    assert after["updated_at"] == marked["updated_at"]
    assert after["created_by"] == "operator_a"


def test_legacy_db_gets_updated_by_column(tmp_path, monkeypatch):
    import sqlite3

    db = tmp_path / "legacy.db"
    with sqlite3.connect(str(db)) as conn:
        conn.execute(
            """CREATE TABLE major_downtimes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plant_id TEXT NOT NULL, turbine TEXT NOT NULL,
                component TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'x',
                damage_reason TEXT NOT NULL, start_ts TEXT NOT NULL, end_ts TEXT,
                is_ongoing INTEGER NOT NULL DEFAULT 0, event_type TEXT NOT NULL DEFAULT 'Tam Durus',
                action_type TEXT NOT NULL DEFAULT 'y', power_limit_kw REAL,
                manual_lost_kwh REAL, computed_lost_kwh REAL DEFAULT 0.0,
                loss_source TEXT DEFAULT '', notes TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Aktif', created_by TEXT DEFAULT '',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"""
        )
        conn.execute(
            "INSERT INTO major_downtimes (plant_id, turbine, component, damage_reason, start_ts, created_at, updated_at)"
            " VALUES ('P','WTG01','C','R','2026-01-01 00:00:00','2026-01-01 00:00:00','2026-01-01 00:00:00')"
        )
        conn.commit()
    monkeypatch.setattr(repo, "MAJOR_DB_PATH", db)
    monkeypatch.setattr(repo, "_SCHEMA_READY", False)
    repo.init_major_downtime_db(db)
    with sqlite3.connect(str(db)) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(major_downtimes)").fetchall()}
    assert "updated_by" in cols
    recs = repo.list_major_downtimes(db_path=db)
    assert len(recs) == 1


def test_excel_bytes_valid_xlsx_with_audit_cols():
    df = pd.DataFrame([
        {"ID": 1, "Santral": "P", "Kaydı Giren": "op", "Giriş Tarihi / Saati": "01.01.2026 10:00",
         "Son Düzenleme": "02.01.2026 11:00 · ed"},
    ])
    blob = build_major_downtime_excel_bytes(df)
    assert isinstance(blob, bytes) and len(blob) > 1000
    assert blob[:2] == b"PK"
    back = pd.read_excel(pd.io.common.BytesIO(blob))
    assert list(back.columns) == ["ID", "Santral", "Kaydı Giren", "Giriş Tarihi / Saati", "Son Düzenleme"]
    assert back.iloc[0]["Kaydı Giren"] == "op"


def test_audit_display_helpers():
    assert format_created_display("") == "—"
    assert format_created_display("op") == "op"
    assert format_created_at_display("2026-10-10 10:00:00") == "10.10.2026 10:00"
    assert format_created_at_display("bozuk") == "—"
    assert format_last_edit_display({}) == "—"
    assert format_last_edit_display(
        {"updated_by": "ed", "updated_at": "2026-10-12 10:00:00", "created_at": "2026-10-10 10:00:00"}
    ) == "12.10.2026 10:00 · ed"
    assert format_last_edit_display(
        {"updated_by": "", "updated_at": "2026-10-12 10:00:00", "created_at": "2026-10-10 10:00:00"}
    ) == "12.10.2026 10:00"
    assert format_last_edit_display(
        {"updated_by": "", "updated_at": "2026-10-10 10:00:00", "created_at": "2026-10-10 10:00:00"}
    ) == "—"


def test_resolve_end_from_inputs_empty_means_ongoing():
    import datetime as _dt

    now = pd.Timestamp("2026-11-10 12:34:56")
    is_ong, eff, db_v = resolve_end_from_inputs(None, _dt.time(0, 0), now)
    assert is_ong is True
    assert eff == pd.Timestamp("2026-11-10 12:34:00")
    assert db_v is None


def test_resolve_end_from_inputs_filled_means_completed():
    import datetime as _dt

    now = pd.Timestamp("2026-11-10 12:00:00")
    is_ong, eff, db_v = resolve_end_from_inputs(_dt.date(2026, 11, 9), _dt.time(15, 30), now)
    assert is_ong is False
    assert eff == pd.Timestamp("2026-11-09 15:30:00")
    assert db_v == "2026-11-09 15:30:00"


def test_resolve_end_from_inputs_missing_time_defaults_midnight():
    import datetime as _dt

    now = pd.Timestamp("2026-11-10 12:00:00")
    is_ong, eff, db_v = resolve_end_from_inputs(_dt.date(2026, 11, 9), None, now)
    assert is_ong is False
    assert eff == pd.Timestamp("2026-11-09 00:00:00")
    assert db_v == "2026-11-09 00:00:00"


def test_clear_date_key_empties_and_stays_ongoing():
    import datetime as _dt

    session = {"md_edit_edate_1": _dt.date(2026, 11, 9)}
    _clear_date_key("md_edit_edate_1", _session=session)
    assert session["md_edit_edate_1"] is None
    is_ong, eff, db_v = resolve_end_from_inputs(
        session["md_edit_edate_1"], _dt.time(15, 30), pd.Timestamp("2026-11-10 12:00:00")
    )
    assert is_ong is True
    assert db_v is None
    assert eff == pd.Timestamp("2026-11-10 12:00:00")


def test_clear_date_pattern_wired_in_tab2():
    src = open("views_isletme/10_Major_Durus_Listesi.py", encoding="utf-8").read()
    assert "✖️ Temizle" in src
    assert "on_click=_clear_add_date" in src
    assert 'value=None, format="DD.MM.YYYY"' in src
    assert "Duruş Halen Devam Ediyor" not in src


def test_can_delete_major_downtime_only_owner():
    assert can_delete_major_downtime("mskaraoglu") is True
    assert can_delete_major_downtime("MSKaraoglu") is True
    assert can_delete_major_downtime("MSKARAOĞLU") is False
    assert can_delete_major_downtime("admin") is False
    assert can_delete_major_downtime("operator_a") is False
    assert can_delete_major_downtime("") is False
    assert can_delete_major_downtime(None) is False


def _sample_rec(**kw):
    base = {
        "id": 7,
        "plant_id": "2 - Bandirma WPP",
        "turbine": "WTG01",
        "component": "Diğer Majör Komponent: Hidrolik ünite",
        "category": "Majör Komponent Hasarı",
        "event_type": "Tam Duruş",
        "action_type": "Komponent Değişimi",
        "power_limit_kw": None,
        "damage_reason": "Rulman hasarı",
        "notes": "Not",
        "start_ts": "2026-10-10 10:00:00",
        "end_ts": "2026-10-12 10:00:00",
        "is_ongoing": 0,
        "manual_lost_kwh": None,
        "computed_lost_kwh": 5000.0,
        "loss_source": "SCADA",
    }
    base.update(kw)
    return base


def test_build_inline_edit_df_preserves_custom_component_and_nat():
    import datetime as _dt

    rec_done = _sample_rec()
    rec_open = _sample_rec(id=9, end_ts=None, is_ongoing=1)
    df, meta = build_inline_edit_df([rec_done, rec_open], pd.Timestamp("2026-11-10 12:00:00"))
    assert "Diğer Majör Komponent: Hidrolik ünite" in meta["comp_options"]
    r_open = df[df["ID"] == 9].iloc[0]
    assert pd.isna(r_open["Bitiş (Boş=Devam)"])
    r_done = df[df["ID"] == 7].iloc[0]
    assert pd.Timestamp(r_done["Bitiş (Boş=Devam)"]) == pd.Timestamp("2026-10-12 10:00:00")
    assert set(meta["locked"]) >= {"ID", "Santral", "Türbin", "Hesap Kaynağı"}


def _edited_row(df, rid, **kw):
    row = df[df["ID"] == rid].iloc[0].to_dict()
    row.update(kw)
    return row


def test_extract_inline_edit_changes_diff_and_recalc_flag():
    import datetime as _dt

    old = {7: _sample_rec()}
    df, _meta = build_inline_edit_df([_sample_rec()], pd.Timestamp("2026-11-10 12:00:00"))
    # 1) değişmeyen satır atlanır
    edited_same = pd.DataFrame([_edited_row(df, 7)])
    ch, err = extract_inline_edit_changes(old, edited_same, pd.Timestamp("2026-11-10 12:00:00"))
    assert err == [] and ch == []
    # 2) sadece açıklama değişti -> recalc False
    edited_note = pd.DataFrame([_edited_row(df, 7, **{"Operasyon Notları": "yeni not"})])
    ch, err = extract_inline_edit_changes(old, edited_note, pd.Timestamp("2026-11-10 12:00:00"))
    assert err == [] and len(ch) == 1 and ch[0]["recalc"] is False
    # 3) bitiş değişti -> recalc True
    edited_end = pd.DataFrame([_edited_row(df, 7, **{"Bitiş (Boş=Devam)": pd.Timestamp("2026-10-13 10:00:00")})])
    ch, err = extract_inline_edit_changes(old, edited_end, pd.Timestamp("2026-11-10 12:00:00"))
    assert err == [] and len(ch) == 1 and ch[0]["recalc"] is True
    # 4) bitiş silindi (NaT) -> ongoing True
    edited_nat = pd.DataFrame([_edited_row(df, 7, **{"Bitiş (Boş=Devam)": pd.NaT})])
    ch, err = extract_inline_edit_changes(old, edited_nat, pd.Timestamp("2026-11-10 12:00:00"))
    assert err == [] and len(ch) == 1 and ch[0]["is_ongoing"] is True
    # 5) bitis <= baslangic -> hata, kayit yok
    edited_bad = pd.DataFrame([_edited_row(df, 7, **{"Bitiş (Boş=Devam)": pd.Timestamp("2026-10-09 10:00:00")})])
    ch, err = extract_inline_edit_changes(old, edited_bad, pd.Timestamp("2026-11-10 12:00:00"))
    assert ch == [] and any("Bitiş" in e for e in err)
    # 6) boş neden -> hata
    edited_noreason = pd.DataFrame([_edited_row(df, 7, **{"Hasar / Duruş Nedeni": "  "})])
    ch, err = extract_inline_edit_changes(old, edited_noreason, pd.Timestamp("2026-11-10 12:00:00"))
    assert ch == [] and any("Nedeni" in e for e in err)
    # 7) derate tip + eksik limit -> hata; derate + limit -> recalc True
    et_col = "Kayıt Tipi"
    edited_derate_nolim = pd.DataFrame([_edited_row(df, 7, **{et_col: "Güç Kısıtı (Derate)", "Güç Limiti (kW)": None})])
    ch, err = extract_inline_edit_changes(old, edited_derate_nolim, pd.Timestamp("2026-11-10 12:00:00"))
    assert ch == [] and any("Güç Limiti" in e for e in err)


def test_build_upsert_payload_matches_extract_output():
    old = {7: _sample_rec()}
    df, _meta = build_inline_edit_df([_sample_rec()], pd.Timestamp("2026-11-10 12:00:00"))
    edited = pd.DataFrame([_edited_row(df, 7, **{"Bitiş (Boş=Devam)": pd.Timestamp("2026-10-13 10:00:00")})])
    ch, err = extract_inline_edit_changes(old, edited, pd.Timestamp("2026-11-10 12:00:00"))
    assert err == [] and len(ch) == 1
    p = build_upsert_payload(ch[0], "mskaraoglu", 1234.5, "SCADA")
    for k in ("id", "plant_id", "turbine", "component", "category", "event_type",
              "action_type", "power_limit_kw", "damage_reason", "start_ts", "end_ts",
              "is_ongoing", "manual_lost_kwh", "computed_lost_kwh", "loss_source",
              "notes", "status", "updated_by"):
        assert k in p, k
    assert p["action_type"] == "Komponent Değişimi"
    assert p["event_type"] == "Tam Duruş"
    assert p["updated_by"] == "mskaraoglu"
    assert p["computed_lost_kwh"] == 1234.5


def test_edit_mode_not_blocked_by_empty_filter():
    src = open("views/components/major_downtime_edit_tab.py", encoding="utf-8").read()
    assert "if df_raw.empty:\n" in src
    assert "if df_raw.empty and not active_ids" not in src
    assert src.index("if active_ids:") < src.index('selection_mode="multi-row"')
    assert src.count("build_major_display_rows(df_raw, now_dt)") == 1


def test_st_app_smoke_data_editor_form_cancel():
    from streamlit.testing.v1 import AppTest

    script = (
        "import datetime\n"
        "import pandas as pd\n"
        "import streamlit as st\n"
        "df = pd.DataFrame({\n"
        '    "ID": [1],\n'
        '    "Başlangıç": [pd.Timestamp("2026-10-10 10:00:00")],\n'
        '    "Bitiş (Boş=Devam)": [pd.NaT],\n'
        "})\n"
        'with st.form(key="probe_form", clear_on_submit=False):\n'
        "    edited = st.data_editor(\n"
        "        df,\n"
        "        column_config={\n"
        '            "Başlangıç": st.column_config.DatetimeColumn("Başlangıç", format="DD.MM.YYYY HH:mm"),\n'
        '            "Bitiş (Boş=Devam)": st.column_config.DatetimeColumn("Bitiş (Boş=Devam)", format="DD.MM.YYYY HH:mm"),\n'
        "        },\n"
        '        num_rows="fixed",\n'
        '        key="probe_editor",\n'
        "    )\n"
        "    c1, c2 = st.columns(2)\n"
        "    with c1:\n"
        '        do_save = st.form_submit_button("Kaydet")\n'
        "    with c2:\n"
        '        do_cancel = st.form_submit_button("İptal")\n'
        "if do_cancel:\n"
        '    st.session_state["_probe_cancelled"] = True\n'
    )
    at = AppTest.from_string(script)
    at.run()
    assert not at.exception
    cancel_btn = [b for b in at.button if b.label == "İptal"]
    assert cancel_btn, "İptal butonu bulunamadı"
    cancel_btn[0].click().run()
    assert not at.exception
    assert at.session_state["_probe_cancelled"] is True


def test_inline_edit_wiring_in_tab3():
    src = open("views/components/major_downtime_edit_tab.py", encoding="utf-8").read()
    assert "st.dataframe" in src and "selection_mode" in src and "multi-row" in src
    assert "st.data_editor" in src and "num_rows" in src and '"fixed"' in src
    assert "💾 Değişiklikleri Kaydet" in src
    assert "❌ İptal Et" in src
    assert "can_delete_major_downtime" in src
    assert "Duruş Halen Devam Ediyor" not in src


class _FakePlaceholder:
    def __init__(self):
        self.calls = []

    def markdown(self, html, unsafe_allow_html=False):
        self.calls.append((html, unsafe_allow_html))


def test_action_result_modal_payloads():
    store = {}
    set_action_result_modal("_k", "success", "T1", detail="D1", _session=store)
    assert store["_k"] == {"state": "success", "title": "T1", "detail": "D1"}
    set_action_result_modal("_k", "error", "T2", detail="Hata: `x`", _session=store)
    assert store["_k"]["state"] == "error"
    assert store["_k"]["title"] == "T2"
    assert "Hata" in store["_k"]["detail"]


def test_render_upload_overlay_escapes_and_nonempty():
    ph = _FakePlaceholder()
    render_upload_overlay(ph, 'Başlık <b>x</b>', 'detay "q" & <i>y</i>')
    assert len(ph.calls) == 1
    html, flag = ph.calls[0]
    assert flag is True
    assert len(html) > 500
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html
    assert "_agy_spin" in html
    ph2 = _FakePlaceholder()
    render_upload_overlay(ph2, "Sade Başlık")
    assert "Sade Başlık" in ph2.calls[0][0]


def _old():
    return {
        "plant_id": "2 - Bandirma WPP", "turbine": "WTG01",
        "event_type": "Tam Duruş", "power_limit_kw": None,
        "is_ongoing": 0, "start_ts": "2026-10-10 10:00:00",
        "end_ts": "2026-10-12 10:00:00",
    }


def test_needs_recalc_triggers():
    old = _old()
    assert needs_loss_recalc(old, {**old, "damage_reason": "yeni aciklama"}) is False
    assert needs_loss_recalc(old, {**old, "component": "Jenerator"}) is False
    assert needs_loss_recalc(old, {**old, "notes": "not"}) is False
    assert needs_loss_recalc(old, {**old, "turbine": "WTG02"}) is True
    assert needs_loss_recalc(old, {**old, "plant_id": "9 - Saros WPP"}) is True
    assert needs_loss_recalc(old, {**old, "start_ts": "2026-10-11 10:00:00"}) is True
    assert needs_loss_recalc(old, {**old, "end_ts": "2026-10-13 10:00:00"}) is True
    assert needs_loss_recalc(old, {**old, "is_ongoing": 1, "end_ts": None}) is True
    assert needs_loss_recalc(old, {**old, "event_type": "Güç Kısıtı (Derate)", "power_limit_kw": 2750.0}) is True
    # Devam eden kayitta 'simdi' kaymasi tek basina tetiklemez.
    ong = {**old, "is_ongoing": 1, "end_ts": None}
    assert needs_loss_recalc(ong, {**ong, "end_ts": "2026-11-01 00:00:00"}) is False
    assert needs_loss_recalc(ong, {**ong, "component": "X"}) is False


def _kpi_row(plant, etype, ongoing, start, end, lost_kwh):
    return {
        "plant_id": plant,
        "turbine": "WTG01",
        "component": "Gearbox",
        "category": "Major",
        "event_type": etype,
        "is_ongoing": ongoing,
        "start_ts": start,
        "end_ts": end,
        "manual_lost_kwh": None,
        "computed_lost_kwh": lost_kwh,
    }


def test_compute_major_kpi_stats_filtered_vs_portfolio():
    import datetime as _dt

    from views.components.major_downtime_export import compute_major_kpi_stats

    now = _dt.datetime(2026, 11, 1, 12, 0, 0)
    df_all = pd.DataFrame([
        _kpi_row("2 - Bandirma WPP", "Tam Duruş", 0, "2026-10-10 10:00:00", "2026-10-12 10:00:00", 5000.0),
        _kpi_row("2 - Bandirma WPP", "Güç Kısıtı (Derate)", 1, "2026-10-15 00:00:00", None, 2000.0),
        _kpi_row("9 - Saros WPP", "Tam Duruş", 0, "2026-10-11 00:00:00", "2026-10-11 12:00:00", 3000.0),
    ])
    full = compute_major_kpi_stats(df_all, now)
    assert full["n_stop"] == 2
    assert full["n_derate"] == 1
    assert full["n_ongoing"] == 1
    assert abs(full["tot_mwh"] - 10.0) < 1e-9
    assert abs(full["stop_hours"] - (48.0 + 12.0)) < 1e-6

    df_one = df_all[df_all["plant_id"] == "9 - Saros WPP"]
    one = compute_major_kpi_stats(df_one, now)
    assert one["n_stop"] == 1
    assert one["n_derate"] == 0
    assert one["n_ongoing"] == 0
    assert abs(one["tot_mwh"] - 3.0) < 1e-9
    assert one["tot_mwh"] < full["tot_mwh"]
    assert one["stop_hours"] < full["stop_hours"]

    empty = compute_major_kpi_stats(pd.DataFrame(), now)
    assert empty["n_stop"] == 0 and empty["tot_mwh"] == 0.0
