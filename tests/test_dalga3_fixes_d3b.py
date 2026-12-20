# -*- coding: utf-8 -*-
"""DALGA 3 (FAZ D3-B) — Şalt, Majör Duruş ve Ana Varlık Sicili veri bütünlüğü testleri.

Kapsam (5 madde):
1. repositories/substation_outage_repo.py: `synchronous=NORMAL`; restore'da strip;
   TEİAŞ/AKÇALAR/TM ÇALIŞMA sınıflandırması genel ARIZA'dan önce; boş liste şeması
   created_at/updated_at içerir; end < start → ValueError (is_ongoing=False).
2. repositories/major_downtime_repo.py: var olmayan id ile UPDATE → ValueError.
3. repositories/master_asset_tree_repo.py: geçersiz specs_json → ValueError; çok adımlı
   ebeveyn döngüsü engeli; delete_asset_subtree UNION + asset_history temizliği;
   Temsilcilikler kaydı representative_types'ı toptan silmez (açıklama/özel kayıt korunur,
   yalnızca matristen çıkarılanlar düşer).
4. repositories/master_asset_repo.py: upsert_personnel username case-insensitive;
   get_table_counts sözlük tablolarını sayar.
5. repositories/master_asset_schema.py: _conn_ctx synchronous=NORMAL.
"""
from __future__ import annotations

import pandas as pd
import pytest

from repositories import substation_outage_repo as sub
from repositories import major_downtime_repo as maj
from repositories import master_asset_tree_repo as tree
from repositories import master_asset_repo as mar
from repositories import master_asset_schema as schema


# ---------------------------------------------------------------------------
# 1) substation_outage_repo
# ---------------------------------------------------------------------------
def test_substation_conn_ctx_sets_synchronous_normal(tmp_path):
    db = str(tmp_path / "sub.db")
    with sub._conn_ctx(db) as conn:
        sync = conn.execute("PRAGMA synchronous;").fetchone()[0]
        busy = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        jmode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
    assert int(sync) == 1  # NORMAL
    assert int(busy) == 8000
    assert str(jmode).lower() == "wal"


def test_restore_dismissed_substation_alert_strips_alert_key(tmp_path):
    db = str(tmp_path / "sub.db")
    key = sub.dismiss_substation_alert(
        "7 - Koru WPP", "2026-03-20 10:00:00", "2026-03-20 11:00:00",
        dismissed_by="operatör", reason="test", db_path=db,
    )
    assert len(sub.list_dismissed_substation_alerts("7 - Koru WPP", db_path=db)) == 1

    # Boşluklu anahtar da kalıcı olarak silinebilmeli (curtailment_alert_repo ile tutarlı)
    assert sub.restore_dismissed_substation_alert(f"  {key}  ", db_path=db) is True
    assert sub.list_dismissed_substation_alerts("7 - Koru WPP", db_path=db).empty
    assert sub.restore_dismissed_substation_alert(f"  {key}  ", db_path=db) is False


def test_classify_substation_event_taias_before_generic_ariza():
    # TEİAŞ/AKÇALAR/TM ÇALIŞMA, genel ARIZA kelimesinden ÖNCE değerlendirilir
    assert sub.classify_substation_event("TEİAŞ ENH 154 kV hattında arıza") == (
        "TEİAŞ / Şebeke Kesintisi", "Planlı Bakım / Çalışma", "154 kV"
    )
    assert sub.classify_substation_event("Akçalar TM çalışması sonrası arıza") == (
        "TEİAŞ / Şebeke Kesintisi", "Planlı Bakım / Çalışma", "154 kV"
    )
    assert sub.classify_substation_event("TM ÇALIŞMA arıza giderildi") == (
        "TEİAŞ / Şebeke Kesintisi", "Planlı Bakım / Çalışma", "154 kV"
    )
    assert sub.classify_substation_event("TEİAŞ 154 kV 30 kV OG arıza") == (
        "TEİAŞ / Şebeke Kesintisi", "Planlı Bakım / Çalışma", "154 kV / 30 kV"
    )

    # Mevcut davranışlar korunur
    assert sub.classify_substation_event("154 kV ENH hattında arıza") == (
        "ENH / Koruma Rölesi Açması", "Plansız Arıza / Açma", "154 kV"
    )
    assert sub.classify_substation_event("Kablo başlığı arıza") == (
        "Şalt Ekipman Arıza / Değişim", "Plansız Arıza / Açma", "154 kV"
    )
    assert sub.classify_substation_event("MESAFE KOR açma") == (
        "ENH / Koruma Rölesi Açması", "Plansız Arıza / Açma", "154 kV"
    )
    assert sub.classify_substation_event("Şalt bakım çalışması") == (
        "Planlı Şalt Bakımı", "Planlı Bakım / Çalışma", "154 kV"
    )
    assert sub.classify_substation_event("ENH bakım") == (
        "ENH Bakım / Bağlantı", "Planlı Bakım / Çalışma", "154 kV"
    )
    assert sub.classify_substation_event("AKIM TRAFO MONTAJ") == (
        "Şalt Ekipman Arıza / Değişim", "Planlı Bakım / Çalışma", "154 kV"
    )
    assert sub.classify_substation_event("30 kV fider arıza") == (
        "ENH / Koruma Rölesi Açması", "Plansız Arıza / Açma", "30 kV / OG"
    )
    assert sub.classify_substation_event("bilinmeyen durum") == (
        "Diğer Şalt Kesintisi", "Plansız Arıza / Açma", "154 kV"
    )


def test_list_substation_outages_empty_template_matches_full_schema(tmp_path):
    db = str(tmp_path / "sub.db")
    empty = sub.list_substation_outages("P1", db_path=db)
    assert empty.empty
    assert "created_at" in empty.columns and "updated_at" in empty.columns

    sub.upsert_substation_outage(
        {
            "plant_id": "P1",
            "event_category": "TEİAŞ / Şebeke Kesintisi",
            "planned_type": "Planlı Bakım / Çalışma",
            "start_ts": "2026-03-20 10:00:00",
            "end_ts": "2026-03-20 12:30:00",
            "is_ongoing": False,
            "description": "test",
        },
        db_path=db,
    )
    full = sub.list_substation_outages("P1", db_path=db)
    assert len(full) == 1
    assert list(empty.columns) == list(full.columns)


def test_upsert_substation_outage_rejects_end_before_start_unless_ongoing(tmp_path):
    db = str(tmp_path / "sub.db")
    with pytest.raises(ValueError, match="Bitiş zamanı başlangıç zamanından önce olamaz."):
        sub.upsert_substation_outage(
            {
                "plant_id": "P1",
                "start_ts": "2026-03-20 10:00:00",
                "end_ts": "2026-03-20 09:00:00",
                "is_ongoing": False,
                "description": "ters zaman",
            },
            db_path=db,
        )
    assert sub.list_substation_outages("P1", db_path=db).empty

    # is_ongoing=True iken end_ts yok sayılır; eski/erken değer hata üretmez
    rid = sub.upsert_substation_outage(
        {
            "plant_id": "P1",
            "start_ts": "2026-03-20 10:00:00",
            "end_ts": "2026-03-20 09:00:00",
            "is_ongoing": True,
            "description": "devam ediyor",
        },
        db_path=db,
    )
    rec = sub.get_substation_outage(rid, db_path=db)
    assert rec is not None and rec["end_ts"] is None and int(rec["is_ongoing"]) == 1

    # Geçerli end > start süreyi doğru hesaplar
    rid2 = sub.upsert_substation_outage(
        {
            "plant_id": "P1",
            "start_ts": "2026-03-21 10:00:00",
            "end_ts": "2026-03-21 12:30:00",
            "is_ongoing": False,
            "description": "geçerli",
        },
        db_path=db,
    )
    rec2 = sub.get_substation_outage(rid2, db_path=db)
    assert float(rec2["duration_hours"]) == pytest.approx(2.5)


# ---------------------------------------------------------------------------
# 2) major_downtime_repo: olmayan id ile UPDATE sessizce başarı dönmez
# ---------------------------------------------------------------------------
def _major_payload(**over):
    base = {
        "plant_id": "6 - Kiyikoy WPP",
        "turbine": "WTG01",
        "component": "Gearbox",
        "category": "Majör Komponent Hasarı",
        "damage_reason": "test",
        "start_ts": "2026-03-20 10:00:00",
        "end_ts": None,
        "is_ongoing": True,
        "event_type": "Tam Duruş",
        "status": "Aktif",
        "created_by": "tester",
    }
    base.update(over)
    return base


def test_upsert_major_downtime_raises_when_update_target_missing(tmp_path):
    db = tmp_path / "major.db"

    with pytest.raises(ValueError, match="Majör duruş kaydı bulunamadı: id=99999"):
        maj.upsert_major_downtime(_major_payload(id=99999), db_path=db)
    assert maj.get_major_downtime(99999, db_path=db) is None

    with pytest.raises(ValueError, match="Majör duruş kaydı bulunamadı: id=99999"):
        maj.upsert_major_downtime(_major_payload(id=99999), db_path=db, preserve_audit=True)

    # INSERT + mevcut id ile UPDATE normal çalışır
    new_id = maj.upsert_major_downtime(_major_payload(), db_path=db)
    assert isinstance(new_id, int) and new_id > 0
    same_id = maj.upsert_major_downtime(
        _major_payload(id=new_id, damage_reason="güncellendi", updated_by="editör"), db_path=db
    )
    assert same_id == new_id
    rec = maj.get_major_downtime(new_id, db_path=db)
    assert rec["damage_reason"] == "güncellendi"

    # preserve_audit=True ile de mevcut kayıt güncellenir ve denetim izi korunur
    same_id2 = maj.upsert_major_downtime(
        _major_payload(id=new_id, damage_reason="arka plan", preserve_audit=True),
        db_path=db, preserve_audit=True,
    )
    assert same_id2 == new_id
    assert maj.get_major_downtime(new_id, db_path=db)["damage_reason"] == "arka plan"


# ---------------------------------------------------------------------------
# 3) master_asset_tree_repo
# ---------------------------------------------------------------------------
def test_upsert_asset_rejects_invalid_specs_json_instead_of_silent_empty(tmp_path):
    db = str(tmp_path / "master.db")
    with pytest.raises(ValueError, match="specs_json"):
        tree.upsert_asset(
            {
                "plant_id": "P1", "asset_code": "A1", "asset_type": "WTG",
                "name": "A1", "specs_json": "{bozuk json",
            },
            db_path=db,
        )
    assert tree.get_asset_by_code("P1", "A1", db_path=db) is None

    # dict ve geçerli JSON metni normal kaydedilir
    tree.upsert_asset(
        {"plant_id": "P1", "asset_code": "A2", "asset_type": "WTG", "name": "A2", "specs_json": {"x": 1}},
        db_path=db,
    )
    tree.upsert_asset(
        {"plant_id": "P1", "asset_code": "A3", "asset_type": "WTG", "name": "A3", "specs_json": '{"y": 2}'},
        db_path=db,
    )
    assert tree.get_asset_by_code("P1", "A2", db_path=db)["specs_json"] == '{"x": 1}'
    assert tree.get_asset_by_code("P1", "A3", db_path=db)["specs_json"] == '{"y": 2}'


def test_upsert_asset_blocks_multi_step_parent_cycle(tmp_path):
    db = str(tmp_path / "master.db")
    aid_a = tree.upsert_asset({"plant_id": "P1", "asset_code": "A", "asset_type": "ROOT", "name": "A"}, db_path=db)
    aid_b = tree.upsert_asset(
        {"plant_id": "P1", "asset_code": "B", "asset_type": "SUB", "name": "B", "parent_asset_id": aid_a},
        db_path=db,
    )
    aid_c = tree.upsert_asset(
        {"plant_id": "P1", "asset_code": "C", "asset_type": "SUB", "name": "C", "parent_asset_id": aid_b},
        db_path=db,
    )
    aid_d = tree.upsert_asset({"plant_id": "P1", "asset_code": "D", "asset_type": "ROOT", "name": "D"}, db_path=db)

    # A -> C (C zaten A'nın torunu) reddedilir
    with pytest.raises(ValueError, match="döngü"):
        tree.upsert_asset(
            {"plant_id": "P1", "asset_code": "A", "asset_type": "ROOT", "name": "A", "parent_asset_id": aid_c},
            db_path=db,
        )
    # B -> C (doğrudan alt ekipmanı) reddedilir
    with pytest.raises(ValueError, match="döngü"):
        tree.upsert_asset(
            {"plant_id": "P1", "asset_code": "B", "asset_type": "SUB", "name": "B", "parent_asset_id": aid_c},
            db_path=db,
        )
    # Kendi kendine ebeveyn engeli korunur
    with pytest.raises(ValueError, match="kendi kendisinin"):
        tree.upsert_asset(
            {"plant_id": "P1", "asset_code": "A", "asset_type": "ROOT", "name": "A", "parent_asset_id": aid_a},
            db_path=db,
        )
    # Döngüsüz taşıma serbest: B'yi D'nin altına al
    tree.upsert_asset(
        {"plant_id": "P1", "asset_code": "B", "asset_type": "SUB", "name": "B", "parent_asset_id": aid_d},
        db_path=db,
    )
    assert tree.get_asset_by_code("P1", "B", db_path=db)["parent_asset_id"] == aid_d
    assert aid_c  # kullanılan değişken


def test_delete_asset_subtree_uses_union_and_cleans_asset_history(tmp_path):
    db = str(tmp_path / "master.db")
    aid_a = tree.upsert_asset({"plant_id": "P1", "asset_code": "A", "asset_type": "ROOT", "name": "A"}, db_path=db)
    aid_b = tree.upsert_asset(
        {"plant_id": "P1", "asset_code": "B", "asset_type": "SUB", "name": "B", "parent_asset_id": aid_a},
        db_path=db,
    )
    aid_c = tree.upsert_asset(
        {"plant_id": "P1", "asset_code": "C", "asset_type": "SUB", "name": "C", "parent_asset_id": aid_b},
        db_path=db,
    )
    aid_d = tree.upsert_asset({"plant_id": "P1", "asset_code": "D", "asset_type": "ROOT", "name": "D"}, db_path=db)

    for aid in (aid_a, aid_b, aid_c, aid_d):
        tree.add_asset_history(
            {"asset_id": aid, "plant_id": "P1", "event_type": "Revizyon", "description": f"kayıt {aid[-4:]}"},
            db_path=db,
        )
    assert len(tree.list_asset_history(plant_id="P1", db_path=db)) == 4

    deleted = tree.delete_asset_subtree(aid_a, db_path=db)
    assert deleted == 3
    assert tree.get_asset(aid_a, db_path=db) is None
    assert tree.get_asset(aid_b, db_path=db) is None
    assert tree.get_asset(aid_c, db_path=db) is None
    assert tree.get_asset(aid_d, db_path=db) is not None
    hist = tree.list_asset_history(plant_id="P1", db_path=db)
    assert list(hist["asset_id"]) == [aid_d]

    # Döngü senaryosu (X <-> Y doğrudan SQL ile bozulmuş): UNION sayesinde sonsuz döngü yok
    aid_x = tree.upsert_asset({"plant_id": "P1", "asset_code": "X", "asset_type": "ROOT", "name": "X"}, db_path=db)
    aid_y = tree.upsert_asset(
        {"plant_id": "P1", "asset_code": "Y", "asset_type": "SUB", "name": "Y", "parent_asset_id": aid_x},
        db_path=db,
    )
    with tree._conn_ctx(db) as conn:
        conn.execute("UPDATE assets SET parent_asset_id = ? WHERE asset_id = ?", (aid_y, aid_x))
    assert tree.delete_asset_subtree(aid_x, db_path=db) == 2
    assert tree.get_asset(aid_y, db_path=db) is None


def test_save_lookup_matrix_df_preserves_representative_descriptions_and_custom_rows(tmp_path):
    db = str(tmp_path / "master.db")
    # İlk matris: iki temsilcilik lookup'ta ve representative_types'ta oluşur
    tree.save_lookup_matrix_df(
        pd.DataFrame({"Temsilcilikler": ["İSG Temsilcisi", "Eski Temsilci"]}), db_path=db
    )
    # Açıklama ekle + lookup dışı özel temsilcilik ekle
    tree.add_representative_type("İSG Temsilcisi", description="kalıcı açıklama", db_path=db)
    tree.add_representative_type("Özel Temsilci", description="özel açıklama", db_path=db)

    tree.save_lookup_matrix_df(
        pd.DataFrame({"Temsilcilikler": ["İSG Temsilcisi", "Yeni Temsilci"]}), db_path=db
    )

    with tree._conn_ctx(db) as conn:
        rows = {
            r["rep_name"]: r["description"]
            for r in conn.execute("SELECT rep_name, description FROM representative_types").fetchall()
        }
    # Mevcut kayıt ve açıklaması korunur
    assert rows.get("İSG Temsilcisi") == "kalıcı açıklama"
    # Yeni değer eklenir
    assert "Yeni Temsilci" in rows
    # Matristen çıkarılan (önceki lookup değeri olan) temsilcilik kontrollü düşer
    assert "Eski Temsilci" not in rows
    # Matriste hiç yer almamış özel temsilcilik toptan silinmez, açıklamasıyla korunur
    assert rows.get("Özel Temsilci") == "özel açıklama"

    mat = tree.get_lookup_matrix_df(db_path=db)
    assert mat["Temsilcilikler"].tolist() == ["İSG Temsilcisi", "Yeni Temsilci"]


# ---------------------------------------------------------------------------
# 4) master_asset_repo: username case-insensitive + get_table_counts sözlük tabloları
# ---------------------------------------------------------------------------
def test_upsert_personnel_username_case_insensitive(tmp_path):
    db = str(tmp_path / "master.db")
    pid1 = mar.upsert_personnel(
        {"full_name": "Ahmet Yılmaz", "username": "Ahmet.Yilmaz", "plant_id": "P1"}, db_path=db
    )
    pid2 = mar.upsert_personnel(
        {
            "full_name": "Ahmet Yılmaz",
            "username": "ahmet.yilmaz",
            "plant_id": "P1",
            "title": "Mühendis",
        },
        db_path=db,
    )
    assert pid2 == pid1
    df = mar.list_personnel(plant_id="P1", db_path=db)
    assert len(df) == 1
    assert df.iloc[0]["title"] == "Mühendis"
    assert df.iloc[0]["username"] == "ahmet.yilmaz"


def test_get_table_counts_includes_lookup_and_representative_tables(tmp_path):
    db = str(tmp_path / "master.db")
    schema.init_master_db(db)
    tree.save_lookup_matrix_df(pd.DataFrame({"Temsilcilikler": ["İSG Temsilcisi"]}), db_path=db)
    tree.upsert_lookup_values("Ekipman Tipleri", ["Trafo", "Kesici"], db_path=db)
    tree.add_representative_type("Özel Temsilci", db_path=db)

    counts = mar.get_table_counts(db_path=db)
    assert "representative_types" in counts
    assert "master_lookup_values" in counts
    assert counts["representative_types"] == 2          # İSG Temsilcisi + Özel Temsilci
    assert counts["master_lookup_values"] == 3          # 1 Temsilcilikler + 2 Ekipman Tipleri
    # Eski tablolar da sayılmaya devam eder
    for tbl in ("plants", "turbines", "transformers", "substation_assets", "personnel",
                "thermal_channels", "assets", "asset_type_templates", "asset_history"):
        assert tbl in counts


# ---------------------------------------------------------------------------
# 5) master_asset_schema._conn_ctx synchronous=NORMAL
# ---------------------------------------------------------------------------
def test_master_asset_conn_ctx_sets_synchronous_normal(tmp_path):
    db = str(tmp_path / "master.db")
    with schema._conn_ctx(db) as conn:
        sync = conn.execute("PRAGMA synchronous;").fetchone()[0]
        busy = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        jmode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
    assert int(sync) == 1  # NORMAL (§13 / §10.3 sözleşmesi)
    assert int(busy) == 8000
    assert int(fk) == 1
    assert str(jmode).lower() == "wal"
