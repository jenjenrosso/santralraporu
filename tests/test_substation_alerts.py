# -*- coding: utf-8 -*-
"""Şalt uyarı servisi testleri (sentetik DataFrame + tmp_path SQLite; canlı data/ yok)."""
import pandas as pd

from repositories.substation_outage_repo import (
    dismiss_substation_alert,
    list_dismissed_substation_alerts,
    make_substation_alert_key,
    restore_dismissed_substation_alert,
    upsert_substation_outage,
)
from services.substation_alert_service import (
    detect_plant_outage_candidates_from_df,
    list_pending_substation_alerts,
)


def _scada(turbs, stamps, power, wind=None, gap=False):
    rows = []
    for t in turbs:
        for ts in stamps:
            r = {"PCTimeStamp": pd.Timestamp(ts), "Turbine": t, "ActivePower_kW": power}
            if wind is not None:
                r["WindSpeed_ms"] = wind
            r["Gap_Filled"] = bool(gap)
            rows.append(r)
    return pd.DataFrame(rows)


def test_gercek_salt_kesintisi_tespit_edilir():
    turbs = [f"WTG{i:02d}" for i in range(1, 5)]
    stamps = pd.date_range("2026-04-10 10:00", periods=12, freq="10min")
    df = _scada(turbs, stamps, 0.0, wind=float("nan"), gap=True)
    out = detect_plant_outage_candidates_from_df(df, "9 - Test WPP")
    assert len(out) == 1
    assert abs(float(out.loc[0, "duration_hours"]) - 2.0) < 0.01
    assert list(out.columns) == [
        "alert_key", "plant_id", "start_dt", "end_dt",
        "duration_hours", "affected_ratio", "note",
    ]


def test_normal_sebekeli_durus_tespit_edilmez():
    # İç tüketim (-18 kW) + dolu rüzgar + telemetri sağlamsa şalt şüphesi yok.
    turbs = [f"WTG{i:02d}" for i in range(1, 5)]
    stamps = pd.date_range("2026-04-10 10:00", periods=12, freq="10min")
    df = _scada(turbs, stamps, -18.0, wind=8.5, gap=False)
    out = detect_plant_outage_candidates_from_df(df, "9 - Test WPP")
    assert out.empty


def test_saros_ay_sonu_export_boslugu_elenir():
    turbs = [f"WTG{i:02d}" for i in range(1, 5)]
    stamps = pd.date_range("2026-03-31 00:10", "2026-03-31 23:50", freq="10min")
    df = _scada(turbs, stamps, 0.0, wind=float("nan"), gap=True)
    out = detect_plant_outage_candidates_from_df(df, "9 - Test WPP")
    assert out.empty


def _aday_df():
    turbs = [f"WTG{i:02d}" for i in range(1, 5)]
    stamps = pd.date_range("2026-04-10 10:00", periods=12, freq="10min")
    df = _scada(turbs, stamps, 0.0, wind=float("nan"), gap=True)
    return detect_plant_outage_candidates_from_df(df, "9 - Test WPP")


def test_kayit_girilince_otomatik_kapanir(monkeypatch, tmp_path):
    import services.substation_alert_service as svc

    cand = _aday_df()
    assert len(cand) == 1
    db = str(tmp_path / "sub.db")
    upsert_substation_outage({
        "plant_id": "9 - Test WPP",
        "start_ts": "2026-04-10 10:30:00",
        "end_ts": "2026-04-10 11:30:00",
        "description": "Test kaydı",
    }, db_path=db)

    monkeypatch.setattr(
        svc, "_candidates_for_plant", lambda pid, min_year=2026: cand
    )
    pending, _ = list_pending_substation_alerts(
        authorized_plants=["9 - Test WPP"], db_path=db
    )
    assert pending.empty


def test_dismiss_ve_restore(monkeypatch, tmp_path):
    import services.substation_alert_service as svc

    cand = _aday_df()
    assert len(cand) == 1
    db = str(tmp_path / "sub.db")
    monkeypatch.setattr(
        svc, "_candidates_for_plant", lambda pid, min_year=2026: cand
    )
    pending, _ = list_pending_substation_alerts(
        authorized_plants=["9 - Test WPP"], db_path=db
    )
    assert len(pending) == 1

    key = make_substation_alert_key(
        "9 - Test WPP", cand.loc[0, "start_dt"], cand.loc[0, "end_dt"]
    )
    dismiss_substation_alert(
        "9 - Test WPP", cand.loc[0, "start_dt"], cand.loc[0, "end_dt"],
        dismissed_by="tester", db_path=db,
    )
    assert len(list_dismissed_substation_alerts(db_path=db)) == 1
    pending2, dismissed2 = list_pending_substation_alerts(
        authorized_plants=["9 - Test WPP"], db_path=db
    )
    assert pending2.empty
    assert len(dismissed2) == 1

    assert restore_dismissed_substation_alert(key, db_path=db) is True
    pending3, _ = list_pending_substation_alerts(
        authorized_plants=["9 - Test WPP"], db_path=db
    )
    assert len(pending3) == 1


def test_salt_uc_sekme_sozlesmesi():
    """11_Salt sayfası Majör ekranıyla paralel 3 sekme yapısındadır."""
    import os as _os
    _p = _os.path.join(_os.path.dirname(__file__), "..", "views_isletme", "11_Salt_Ariza_Bakim.py")
    src = open(_p, encoding="utf-8").read()
    assert '"📊 Şalt Analitik & Kesinti Listesi"' in src
    assert '"➕ Yeni Şalt Kaydı Ekle"' in src
    assert '"✏️ Şalt Kaydı Düzenle & Yönet"' in src
    assert src.index('"📊 Şalt Analitik & Kesinti Listesi"') < src.index('"➕ Yeni Şalt Kaydı Ekle"') < src.index('"✏️ Şalt Kaydı Düzenle & Yönet"')


def test_salt_yeni_kayit_kurallari():
    """➕ sekmesi: Şalt Ekranı kaynağı, end<start engeli, zorunlu açıklama, yetki filtresi."""
    import os as _os
    _p = _os.path.join(_os.path.dirname(__file__), "..", "views_isletme", "11_Salt_Ariza_Bakim.py")
    src = open(_p, encoding="utf-8").read()
    assert '"source": "Şalt Ekranı"' in src
    assert "sub_alert_prefill" in src  # uyarı bandındaki hızlı form korunur
    _add = src.split('"➕ Yeni Şalt Kaydı Ekle"')[1]
    assert "_e_comb < _s_comb" in _add
    assert "not add_desc.strip()" in _add
    assert "_s_ipa(sel_add_plant)" in _add
    assert "filter_authorized_plants" in _add
    assert "upsert_substation_outage({" in _add


def test_salt_ekrani_kaydi_repo_akis(tmp_path):
    """Şalt Ekranı kaynağıyla devam eden + tamamlanan kayıt turu (tmp DB)."""
    import os as _os
    db = str(tmp_path / "salt_ui.db")
    rid = upsert_substation_outage({
        "plant_id": "9 - Test WPP",
        "voltage_level": "154 kV",
        "event_category": "TEİAŞ / Şebeke Kesintisi",
        "planned_type": "Plansız Arıza / Açma",
        "start_ts": "2026-04-10 10:00:00",
        "end_ts": None,
        "is_ongoing": True,
        "description": "Aktif kesinti",
        "source": "Şalt Ekranı",
        "created_by": "tester",
    }, db_path=db)
    from repositories.substation_outage_repo import get_substation_outage
    rec = get_substation_outage(rid, db_path=db)
    assert rec["source"] == "Şalt Ekranı"
    assert int(rec["is_ongoing"]) == 1
    rid2 = upsert_substation_outage({
        "plant_id": "9 - Test WPP",
        "voltage_level": "154 kV",
        "event_category": "TEİAŞ / Şebeke Kesintisi",
        "planned_type": "Plansız Arıza / Açma",
        "start_ts": "2026-04-10 10:00:00",
        "end_ts": "2026-04-10 12:30:00",
        "is_ongoing": False,
        "description": "Tamamlanan kesinti",
        "source": "Şalt Ekranı",
        "created_by": "tester",
    }, db_path=db)
    rec2 = get_substation_outage(rid2, db_path=db)
    assert rec2["end_ts"] is not None
    assert float(rec2["duration_hours"]) == 2.5
