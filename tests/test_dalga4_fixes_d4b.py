# -*- coding: utf-8 -*-
"""DALGA 4 (FAZ D4-B) — Canlı NameError, veri denetimi son gün hatası & bileşen düzeltmeleri testleri.

Kapsam (5 madde):
1. views/components/tab_before_after_pc.py: tanımsız `active_plant` NameError kalmadı
   (PC fallback + Teams paylaşımı `_active_plant_ba` kullanır).
2. views/0_Veri_Yukleme.py: veri denetimi aralığı bitiş gününü tam kapsar (1 gün = 144 dilim).
3. views/components/fault_notification/tab_pitch.py: meta çözümü fonksiyon parametresi
   active_plant + resolve_turbine_meta; 'pc1' tam token ('pc10'..'pc19' yanlış eşleşmez).
4. tab_perf_grid.py: önbellek imzası içerik temelli (id(df) yok);
   tab_consolidated.py: deleted_points içerik imzası (len yok).
5. tab_data_editor.py: 'Calculated Lost kWh (Selected)' parquet'e yazılmadan düşürülür;
   action_tracking_tab.py: manuel form e-posta ayırma virgül + noktalı virgül destekler.
"""
from __future__ import annotations

import ast
import datetime
import types
from pathlib import Path

import pandas as pd
import pytest

from views.components import tab_perf_grid as tpg
from views.components.fault_notification import tab_consolidated as tc
from views.components.fault_notification import tab_pitch as tp

KOK = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# 1) tab_before_after_pc.py: tanımsız active_plant kalmadı
# ---------------------------------------------------------------------------
def test_before_after_pc_has_no_undefined_active_plant_nameerror():
    rel = "views/components/tab_before_after_pc.py"
    src = (KOK / rel).read_text(encoding="utf-8")
    tree = ast.parse(src)

    # AST: çalıştırılabilir kodda çıplak `active_plant` Name düğümü olmamalı
    bare_names = [
        (getattr(n, "lineno", None), n.id)
        for n in ast.walk(tree)
        if isinstance(n, ast.Name) and n.id == "active_plant"
    ]
    assert bare_names == [], f"Tanımsız active_plant kullanımı kaldı: {bare_names}"

    # PC fallback ve Teams paylaşımı _active_plant_ba üzerinden çalışır
    assert "_ba_plant = _active_plant_ba or st.session_state.get('selected_plant', '')" in src
    assert "_plant_lbl = _active_plant_ba or str(st.session_state.get('selected_plant', '') or 'Santral')" in src
    assert "ensure_plant_power_curve_state(_ba_plant, st.session_state)" in src
    assert "active_plant or st.session_state.get('selected_plant'" not in src

    # Sözdizimi derlemesi temiz
    compile(src, rel, "exec")


# ---------------------------------------------------------------------------
# 2) views/0_Veri_Yukleme.py: veri denetimi son günü tam kapsar (1 gün = 144 dilim)
# ---------------------------------------------------------------------------
def _load_audit_helper():
    rel = "views/0_Veri_Yukleme.py"
    src = (KOK / rel).read_text(encoding="utf-8")
    tree = ast.parse(src)
    node = next(
        n for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "_audit_expected_slots_and_mask"
    )
    ns = {"pd": pd}
    exec(compile(ast.Module(body=[node], type_ignores=[]), rel, "exec"), ns)
    return ns["_audit_expected_slots_and_mask"], src


def test_veri_yukleme_audit_one_day_expects_144_slots():
    fn, _ = _load_audit_helper()
    ts_full = pd.date_range("2026-03-20 00:00:00", periods=144, freq="10min")
    slots, mask = fn(ts_full, datetime.date(2026, 3, 20), datetime.date(2026, 3, 20))
    assert slots == 144
    assert int(mask.sum()) == 144
    assert bool(mask.all())


def test_veri_yukleme_audit_includes_whole_last_day_and_excludes_next_day():
    fn, _ = _load_audit_helper()
    # 19 Mart tam (144) + 20 Mart 23:50 (son dilim) → 2 günlük aralıkta 145 gelen
    last_slot = pd.Timestamp("2026-03-20 23:50:00")
    ts = pd.DatetimeIndex(list(pd.date_range("2026-03-19 00:00:00", periods=144, freq="10min")) + [last_slot])
    slots, mask = fn(ts, datetime.date(2026, 3, 19), datetime.date(2026, 3, 20))
    assert slots == 288
    assert int(mask.sum()) == 145
    assert bool(mask[-1]) is True

    # Son gün hiç gelmemişse eksik 144 olarak görünür (eski kod 1 gösteriyordu)
    ts_only_first = pd.date_range("2026-03-19 00:00:00", periods=144, freq="10min")
    slots2, mask2 = fn(ts_only_first, datetime.date(2026, 3, 19), datetime.date(2026, 3, 20))
    assert slots2 == 288
    actual2 = int(mask2.sum())
    assert actual2 == 144
    assert slots2 - actual2 == 144

    # Ertesi gün 00:00 ve NaT aralık dışında kalır
    ts_edge = pd.DatetimeIndex(
        [pd.Timestamp("2026-03-20 23:59:59"), pd.Timestamp("2026-03-21 00:00:00"), pd.NaT]
    )
    slots3, mask3 = fn(ts_edge, datetime.date(2026, 3, 20), datetime.date(2026, 3, 20))
    assert slots3 == 144
    assert mask3.tolist() == [True, False, False]


def test_veri_yukleme_audit_page_uses_fixed_helper():
    _, src = _load_audit_helper()
    assert "_audit_expected_slots_and_mask(_ts_a, _a_start, _a_end)" in src
    assert ".between(_s_dt, _e_dt)" not in src
    assert "pd.date_range(_s_dt, _e_dt, freq='10min')" not in src


# ---------------------------------------------------------------------------
# 3) tab_pitch.py: active_plant parametresi + resolve_turbine_meta + pc1 token
# ---------------------------------------------------------------------------
def test_pitch_active_plant_prefers_function_argument_then_session(monkeypatch):
    fake_st = types.SimpleNamespace(session_state={"selected_plant": "2 - Bandirma WPP"})
    monkeypatch.setattr(tp, "st", fake_st)
    assert tp._resolve_pitch_plant("9 - Saros WPP") == "9 - Saros WPP"
    assert tp._resolve_pitch_plant("") == "2 - Bandirma WPP"
    assert tp._resolve_pitch_plant(None) == "2 - Bandirma WPP"

    fake_st.session_state = {}
    assert tp._resolve_pitch_plant("") == ""


def test_pitch_meta_lookup_uses_resolve_turbine_meta_for_serial_keyed_plants():
    # Saros/Pelit gibi seri-no anahtarlı meta: WTG01 doğrudan anahtar değil, designation ile bulunur
    meta_all = {
        "9 - Saros WPP": {
            "53197350": {"designation": "WTG01", "model": "GE5.5", "serial_number": "53197350"},
        },
        "2 - Bandirma WPP": {
            "WTG01": {"model": "Vestas V112"},
        },
    }
    entry = tp._resolve_pitch_meta(meta_all, "9 - Saros WPP", "WTG01")
    assert entry.get("model") == "GE5.5"
    # Yanlış saha metası karışmaz
    assert tp._resolve_pitch_meta(meta_all, "2 - Bandirma WPP", "WTG01").get("model") == "Vestas V112"
    assert tp._resolve_pitch_meta(meta_all, "9 - Saros WPP", "WTG99") == {}
    assert tp._resolve_pitch_meta(None, "9 - Saros WPP", "WTG01") == {}


def test_pitch_pc1_matches_exact_token_not_pc10_pc19_substring():
    # Tam 'pc1' hidrolik; pc10..pc19 (pc18 hariç explicit listede) 'pc1' alt-metnine takılmaz
    assert tp._is_hydraulic_pitch_system("", "", "pc1") is True
    assert tp._is_hydraulic_pitch_system("", "", "PC1") is True
    assert tp._is_hydraulic_pitch_system("", "", "pc1 (vestas)") is True

    for code in ("pc10", "pc11", "pc12", "pc13", "pc14", "pc15", "pc16", "pc17", "pc19", "pc2"):
        assert tp._is_hydraulic_pitch_system("", "", code) is False, f"{code} yanlışlıkla hidrolik sayıldı"

    # Mevcut açık token kuralları korunur
    assert tp._is_hydraulic_pitch_system("", "", "pc18") is True
    assert tp._is_hydraulic_pitch_system("", "", "pc21") is True
    assert tp._is_hydraulic_pitch_system("", "", "genel") is False
    # Model / saha anahtarları da çalışmaya devam eder
    assert tp._is_hydraulic_pitch_system("vestas v112", "", "genel") is True
    assert tp._is_hydraulic_pitch_system("", "bandirma", "genel") is True
    assert tp._is_hydraulic_pitch_system("ge 5.5", "saros", "genel") is False


def test_pitch_source_wiring_contract():
    src = (KOK / "views/components/fault_notification/tab_pitch.py").read_text(encoding="utf-8")
    assert "active_plant_p = _resolve_pitch_plant(active_plant)" in src
    assert "p_meta = _resolve_pitch_meta(meta_all_p, active_plant_p, t_item)" in src
    assert "resolve_turbine_meta(" in src
    # Eski alt-metin listesi ve doğrudan .get(t_item) kalmadı
    assert "'pc1', 'pc18'" not in src
    assert ".get(active_plant_p, {}).get(t_item, {})" not in src


# ---------------------------------------------------------------------------
# 4) tab_perf_grid içerik imzası + tab_consolidated deleted_points imzası
# ---------------------------------------------------------------------------
def test_perf_grid_content_signature_ignores_memory_address():
    df1 = pd.DataFrame(
        {
            "Turbine": ["WTG01", "WTG02"],
            "Date": pd.to_datetime(["2026-03-20", "2026-03-21"]),
            "Prod_MWh": [10.0, 20.0],
        }
    )
    df2 = df1.copy(deep=True)
    assert id(df1) != id(df2)
    s1 = tpg._df_content_sig(df1, time_col="Date")
    s2 = tpg._df_content_sig(df2, time_col="Date")
    assert s1 == s2
    # (satır, zaman min, zaman max, türbin sayısı, toplam güç)
    assert s1[0] == 2 and s1[3] == 2 and s1[4] == pytest.approx(30.0)
    assert "2026-03-20" in s1[1] and "2026-03-21" in s1[2]


def test_perf_grid_content_signature_changes_when_content_changes():
    base = pd.DataFrame(
        {
            "Turbine": ["WTG01", "WTG02"],
            "Date": pd.to_datetime(["2026-03-20", "2026-03-21"]),
            "Prod_MWh": [10.0, 20.0],
        }
    )
    s_base = tpg._df_content_sig(base, time_col="Date")

    # Aynı satır sayısı, farklı toplam güç → farklı imza
    df_power = base.copy()
    df_power.loc[1, "Prod_MWh"] = 25.0
    assert tpg._df_content_sig(df_power, time_col="Date") != s_base

    # Aynı satır sayısı ve toplam, farklı tarih → farklı imza
    df_dates = base.copy()
    df_dates["Date"] = pd.to_datetime(["2026-04-01", "2026-04-02"])
    assert tpg._df_content_sig(df_dates, time_col="Date") != s_base

    # Aynı satır sayısı, farklı türbin sayısı → farklı imza
    df_turb = base.copy()
    df_turb["Turbine"] = ["WTG01", "WTG01"]
    assert tpg._df_content_sig(df_turb, time_col="Date") != s_base

    # Boş / None / NaT güvenli
    assert tpg._df_content_sig(None) == (0, None, None, 0, 0.0)
    assert tpg._df_content_sig(pd.DataFrame()) == (0, None, None, 0, 0.0)
    df_nat = pd.DataFrame({"Date": [pd.NaT], "Turbine": ["WTG01"], "Prod_MWh": [1.0]})
    assert tpg._df_content_sig(df_nat, time_col="Date") == (1, None, None, 1, 1.0)


def test_perf_grid_content_signature_accepts_list_columns():
    # Regresyon (21.12.2026 Bandirma): ctx.power_col resolve_columns() nedeniyle
    # liste[] gelir; "power_col in df.columns" hash hatasi vermemeli, liste
    # sekli string haliyle ayni imzayi uretmeli.
    df = pd.DataFrame(
        {
            "Turbine": ["WTG01", "WTG02"],
            "PCTimeStamp": pd.to_datetime(["2026-11-01", "2026-11-02"]),
            "ActivePower_kW": [100.0, 200.0],
        }
    )
    s_str = tpg._df_content_sig(df, time_col="PCTimeStamp", power_col="ActivePower_kW")
    s_list = tpg._df_content_sig(df, time_col=["PCTimeStamp"], power_col=["ActivePower_kW"])
    assert s_str == s_list
    assert s_str[4] == pytest.approx(300.0)
    # Bos/uygunsiz liste ve None guvenli (p_col fallback'i bozulmaz)
    assert tpg._df_content_sig(df, time_col=[], power_col=[]) == tpg._df_content_sig(df, time_col=None, power_col=None)
    assert tpg._single_col_name(["", "ActivePower_kW"]) == "ActivePower_kW"
    assert tpg._single_col_name(None) is None
    assert tpg._single_col_name([]) is None


def test_perf_grid_source_uses_content_signature_not_memory_id():
    src = (KOK / "views/components/tab_perf_grid.py").read_text(encoding="utf-8")
    assert "id(df_daily)" not in src
    assert "id(df_scada_filtered)" not in src
    assert "id(df_event_filtered)" not in src
    assert "_df_content_sig(df_daily, time_col='Date')" in src
    assert "_df_content_sig(df_scada_filtered, time_col=time_col, power_col=power_col or p_col)" in src
    assert "_df_content_sig(df_event_filtered, time_col='Time from')" in src


def test_consolidated_deleted_points_signature_is_content_based():
    # Aynı sayıda farklı noktalar farklı imza üretir (eski len() aynı kalıyordu)
    assert tc._deleted_points_sig({"a", "b"}) != tc._deleted_points_sig({"a", "c"})
    # Sıra/tip farkı imzayı değiştirmez; deterministik
    assert tc._deleted_points_sig(["a", "b"]) == tc._deleted_points_sig(("b", "a"))
    assert tc._deleted_points_sig([10, 2]) == tc._deleted_points_sig([2, 10])
    # Boş / None güvenli
    assert tc._deleted_points_sig(None) == ()
    assert tc._deleted_points_sig(set()) == ()
    assert tc._deleted_points_sig([]) == ()

    src = (KOK / "views/components/fault_notification/tab_consolidated.py").read_text(encoding="utf-8")
    assert "len(st.session_state.get('deleted_points'" not in src
    assert "_deleted_points_sig(st.session_state.get('deleted_points', set()))" in src


# ---------------------------------------------------------------------------
# 5) tab_data_editor görünüm sütunu + action_tracking e-posta ayırma
# ---------------------------------------------------------------------------
def test_data_editor_drops_selected_loss_column_before_parquet_save():
    src = (KOK / "views/components/tab_data_editor.py").read_text(encoding="utf-8")
    drop_stmt = "updated_master = updated_master.drop(columns=['Calculated Lost kWh (Selected)'], errors='ignore')"
    assert src.count(drop_stmt) >= 2, "Her iki kaydetme yolunda da Selected sütunu düşürülmeli"
    save_call = "save_parquet_atomic(updated_master, target_path)"
    assert src.count(save_call) >= 2
    # Her parquet kaydından hemen önce drop satırı gelmeli
    pos = src.find(save_call)
    checked = 0
    while pos != -1:
        drop_pos = src.rfind(drop_stmt, 0, pos)
        assert drop_pos != -1 and (pos - drop_pos) < 220, f"drop eksik: konum {pos}"
        checked += 1
        pos = src.find(save_call, pos + len(save_call))
    assert checked >= 2


def test_action_tracking_email_split_supports_semicolon_and_comma():
    from views.components import action_tracking_tab as att

    assert att._split_email_recipients("a@x.com; b@y.com,c@z.com") == ["a@x.com", "b@y.com", "c@z.com"]
    assert att._split_email_recipients("a@x.com;b@y.com;") == ["a@x.com", "b@y.com"]
    assert att._split_email_recipients("  a@x.com ,  ; b@y.com ") == ["a@x.com", "b@y.com"]
    assert att._split_email_recipients("") == []
    assert att._split_email_recipients(None) == []

    src = (KOK / "views/components/action_tracking_tab.py").read_text(encoding="utf-8")
    assert "r_list = _split_email_recipients(m_emails)" in src
    assert "m_emails.split(\",\")" not in src
    assert "[;,]" in src
