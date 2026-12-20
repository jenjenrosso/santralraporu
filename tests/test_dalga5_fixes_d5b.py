# -*- coding: utf-8 -*-
"""DALGA 5 (FAZ D5-B) — Analiz, rüzgâr & tahmin sayfalarında çökme ve doğruluk testleri.

Kapsam (5 madde):
1. views_forecast/3_Tahmin_ve_Gerceklesen_Dogrulama.py: df_logs boş / "Plant" kolonu yoksa
   KeyError yok, st.info + erken dönüş; del locals() no-op temizliği yerine = None + gc.collect.
2. views_forecast/1_Turbin_Mikro_Uretim_Tahmini.py: v2 varsa Plant_Power_MWh + Plant_Power_kW
   birlikte v2 (v1 → V1_Catalog_MWh); rho_ref NaN/Inf/<=0 → 1.225.
3. views_analysis/wind_tabs/tab_rca_diagnostic.py: her türbinin kendi modeli; dinamik
   "(N Türbin)" başlığı; pitch eşiği tek sabit 2.5° (karar ağacı + kart).
4. views_analysis/filo_tabs/tab_wake_grid.py: en çok etkilenen türbin gerçek idxmax;
   tab_pitch_grid.py: 4-9 m/s veri yoksa "Optimum 0°" değil "Veri Yok".
5. views_analysis/wind_tabs/tab_wake_map.py: gross == 0 iken wake verimi %100 değil NaN/"—";
   hourly_ea_strategy_tab.py: "Önceki: %X saat" birim çelişkisi giderildi.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from views_analysis.wind_tabs import tab_rca_diagnostic as rca
from views_analysis.filo_tabs import tab_wake_grid as wg
from views_analysis.filo_tabs import tab_pitch_grid as pg
from views_analysis.wind_tabs import tab_wake_map as wm

KOK = Path(__file__).resolve().parent.parent


def _load_module(rel_path: str, mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, str(KOK / rel_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1) views_forecast/3_Tahmin_ve_Gerceklesen_Dogrulama.py
# ---------------------------------------------------------------------------
class _Ctx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeStForecast:
    def __init__(self, plant="2 - Bandirma WPP"):
        self.session_state = {"selected_plant": plant}
        self.infos = []
        self.errors = []
        self.warnings = []
        self.markdowns = []

    def columns(self, spec):
        n = len(spec) if isinstance(spec, (list, tuple)) else int(spec)
        return [_Ctx() for _ in range(n)]

    def markdown(self, msg, *a, **k):
        self.markdowns.append(msg)

    def info(self, msg, *a, **k):
        self.infos.append(msg)

    def error(self, msg, *a, **k):
        self.errors.append(msg)

    def warning(self, msg, *a, **k):
        self.warnings.append(msg)

    def caption(self, *a, **k):
        pass


def _run_log_verification_early(monkeypatch, tmp_path, fake_logs_df):
    mod = _load_module("views_forecast/3_Tahmin_ve_Gerceklesen_Dogrulama.py", "tahmin3_d5b_mod")
    logs_file = tmp_path / "forecast_logs.parquet"
    logs_file.write_bytes(b"x")
    monkeypatch.setattr(mod, "LOGS_FILE", str(logs_file))

    fake_st = _FakeStForecast("2 - Bandirma WPP")
    monkeypatch.setattr(mod, "st", fake_st)

    import navigation.sidebar as sb
    monkeypatch.setattr(sb, "render_header_plant_selector", lambda *a, **k: None)
    import theme
    monkeypatch.setattr(theme, "render_horizontal_tabs", lambda tabs, key=None, **k: tabs[-1])
    import loaders.parquet_loader as pl
    monkeypatch.setattr(pl, "load_parquet_cached", lambda path, copy=False: fake_logs_df)

    mod.render(**{})
    return fake_st, mod


def test_forecast_verification_empty_logs_returns_info_not_keyerror(monkeypatch, tmp_path):
    fake_st, _ = _run_log_verification_early(monkeypatch, tmp_path, pd.DataFrame())
    assert fake_st.errors == []
    assert any("tahmin geçmişi bulunmuyor" in m.lower() for m in fake_st.infos)


def test_forecast_verification_missing_plant_column_returns_info_not_keyerror(monkeypatch, tmp_path):
    # Plant kolonu yok: eski kod df_logs["Plant"] ile KeyError üretiyordu
    df_no_plant = pd.DataFrame({"Run_Time": ["2026-03-20 09:30"], "Target_Time": ["2026-03-21 00:00"]})
    fake_st, _ = _run_log_verification_early(monkeypatch, tmp_path, df_no_plant)
    assert fake_st.errors == []
    assert any("'Plant' kolonu bulunmuyor" in m for m in fake_st.infos)


def test_forecast_verification_cleanup_uses_none_assignments_and_gc():
    src = (KOK / "views_forecast/3_Tahmin_ve_Gerceklesen_Dogrulama.py").read_text(encoding="utf-8")
    assert "del locals()[_var]" not in src
    assert "for _var in ['df_eval_logs'" not in src
    for var in ("df_eval_logs", "df_plant_logs", "df_logs", "df_scada", "df_merged"):
        assert f"{var} = None" in src
    assert "gc.collect()" in src
    # 09:30 D+1 sekme yapısı ve günlük dil korunur
    assert "Günlük 09:30 GÖP (D+1) Tahmin vs. Gerçekleşen" in src
    assert "render_6slot_snapshot_verification_tab" in src


# ---------------------------------------------------------------------------
# 2) views_forecast/1_Turbin_Mikro_Uretim_Tahmini.py
# ---------------------------------------------------------------------------
def _load_micro_forecast_mod():
    return _load_module("views_forecast/1_Turbin_Mikro_Uretim_Tahmini.py", "tahmin1_d5b_mod")


def test_micro_forecast_v2_alignment_keeps_v1_catalog_separately():
    mod = _load_micro_forecast_mod()
    df_fc = pd.DataFrame(
        {
            "time": pd.date_range("2026-03-21 00:00", periods=3, freq="h"),
            "Plant_Power_MWh": [10.0, 20.0, 30.0],
            "Plant_Power_kW": [10000.0, 20000.0, 30000.0],
        }
    )
    df_v2 = pd.DataFrame({"V2_Realistic_MWh": [7.0, 15.0, 22.0]})
    out = mod._apply_v2_plant_power_alignment(df_fc, df_v2)

    # Plant_Power_MWh ve Plant_Power_kW aynı modelde (v2) hizalı
    assert out["Plant_Power_MWh"].tolist() == [7.0, 15.0, 22.0]
    assert out["Plant_Power_kW"].tolist() == [7000.0, 15000.0, 22000.0]
    # v1 katalog korunur
    assert out["V1_Catalog_MWh"].tolist() == [10.0, 20.0, 30.0]


def test_micro_forecast_v2_alignment_no_v2_keeps_v1_values():
    mod = _load_micro_forecast_mod()
    df_fc = pd.DataFrame(
        {
            "Plant_Power_MWh": [10.0, 20.0],
            "Plant_Power_kW": [10000.0, 20000.0],
        }
    )
    out = mod._apply_v2_plant_power_alignment(df_fc, None)
    assert out["Plant_Power_MWh"].tolist() == [10.0, 20.0]
    assert out["Plant_Power_kW"].tolist() == [10000.0, 20000.0]
    assert out["V1_Catalog_MWh"].tolist() == [10.0, 20.0]

    out_empty = mod._apply_v2_plant_power_alignment(df_fc.copy(), pd.DataFrame())
    assert out_empty["Plant_Power_MWh"].tolist() == [10.0, 20.0]


def test_micro_forecast_safe_reference_density_handles_nan_and_invalid():
    mod = _load_micro_forecast_mod()
    assert mod._safe_reference_density(float("nan")) == pytest.approx(1.225)
    assert mod._safe_reference_density(float("inf")) == pytest.approx(1.225)
    assert mod._safe_reference_density(0.0) == pytest.approx(1.225)
    assert mod._safe_reference_density(-1.15) == pytest.approx(1.225)
    assert mod._safe_reference_density(None) == pytest.approx(1.225)
    assert mod._safe_reference_density("gecersiz") == pytest.approx(1.225)
    assert mod._safe_reference_density(1.15) == pytest.approx(1.15)
    assert mod._safe_reference_density(1.225) == pytest.approx(1.225)

    src = (KOK / "views_forecast/1_Turbin_Mikro_Uretim_Tahmini.py").read_text(encoding="utf-8")
    assert "float(_rrd_fc((_rtm_fc(_pmeta_fc, str(t)) or {}))) or 1.225" not in src
    assert "_safe_reference_density(_rrd_fc((_rtm_fc(_pmeta_fc, str(t)) or {})))" in src
    assert "_apply_v2_plant_power_alignment(df_fc, df_v2_pre)" in src
    assert 'total_v1_mwh = float(df_fc["V1_Catalog_MWh"].sum())' in src
    assert 'total_v2_mwh = float(df_fc["Plant_Power_MWh"].sum())' in src
    # FAZ B manuel yenileme kilidi korunur
    assert "Hava Durumunu Manuel Yenile" in src
    assert "Meteoroloji verisi:" in src


# ---------------------------------------------------------------------------
# 3) tab_rca_diagnostic.py
# ---------------------------------------------------------------------------
def test_rca_diagnostic_turbine_model_is_per_turbine():
    plant_meta = {
        "53197350": {"designation": "WTG01", "model": "GE 5.5-158"},
        "WTG02": {"model": "Vestas V112"},
        "WTG03": {"model": ""},
    }
    # Seçili türbin modeli değil; her türbinin kendi modeli (seri-no/designation çözümü ile)
    assert rca._turbine_model_label(plant_meta, "WTG01") == "GE 5.5-158"
    assert rca._turbine_model_label(plant_meta, "WTG02") == "Vestas V112"
    assert rca._turbine_model_label(plant_meta, "WTG03") == "—"
    assert rca._turbine_model_label(plant_meta, "WTG99") == "—"
    assert rca._turbine_model_label(None, "WTG01") == "—"


def test_rca_diagnostic_source_dynamic_header_and_single_pitch_threshold():
    src = (KOK / "views_analysis/wind_tabs/tab_rca_diagnostic.py").read_text(encoding="utf-8")
    assert '"Model": model_cur' not in src
    assert '"Model": _turbine_model_label(plant_meta_rc, t_code)' in src
    assert "(29 Türbin)" not in src
    assert 'f"📋 Santral Geneli 360° Kök Neden Teşhis Matrisi ({len(df_diag_all)} Türbin)"' in src
    assert "_RCA_PITCH_OFFSET_THRESHOLD_DEG = 2.5" in src
    assert "cur_diag['Pitch_Offset'] >= 2.0" not in src
    assert "pitch_off >= 2.5" not in src
    # Karar ağacı + kart aynı sabiti kullanır
    assert src.count("_RCA_PITCH_OFFSET_THRESHOLD_DEG") >= 3


# ---------------------------------------------------------------------------
# 4) tab_wake_grid.py & tab_pitch_grid.py
# ---------------------------------------------------------------------------
def test_wake_grid_summary_uses_true_idxmax_regardless_of_sort_order():
    # Kullanıcı "En Düşük Wake" sıralaması seçmiş gibi artan sıralı tablo
    df_asc = pd.DataFrame(
        {
            "Turbine": ["WTG03", "WTG01", "WTG02"],
            "Wake_Deficit_Pct": [1.0, 8.5, 3.2],
        }
    ).reset_index(drop=True)
    assert wg._pick_max_wake_turbine(df_asc) == ("WTG01", pytest.approx(8.5))

    # Azalan sıralama / karışık sıra aynı sonucu verir
    df_desc = df_asc.sort_values("Wake_Deficit_Pct", ascending=False)
    assert wg._pick_max_wake_turbine(df_desc)[0] == "WTG01"
    df_shuf = df_asc.iloc[[1, 2, 0]]
    assert wg._pick_max_wake_turbine(df_shuf) == ("WTG01", pytest.approx(8.5))

    # Eşik altı (<=0.5) → "Yok"
    df_low = pd.DataFrame({"Turbine": ["WTG01", "WTG02"], "Wake_Deficit_Pct": [0.2, 0.4]})
    t_low, v_low = wg._pick_max_wake_turbine(df_low)
    assert t_low == "Yok" and v_low == pytest.approx(0.4)

    # NaN / boş / None güvenli
    df_nan = pd.DataFrame({"Turbine": ["WTG01", "WTG02"], "Wake_Deficit_Pct": [np.nan, 4.5]})
    assert wg._pick_max_wake_turbine(df_nan)[0] == "WTG02"
    assert wg._pick_max_wake_turbine(pd.DataFrame()) == ("Yok", 0.0)
    assert wg._pick_max_wake_turbine(None) == ("Yok", 0.0)

    src = (KOK / "views_analysis/filo_tabs/tab_wake_grid.py").read_text(encoding="utf-8")
    assert "max_wake_t, max_wake_val = _pick_max_wake_turbine(df_turb_geo)" in src
    assert "max_wake_t = df_turb_geo.iloc[0]['Turbine']" not in src


def test_pitch_grid_no_fine_data_shows_veri_yok_not_optimal():
    fine_cols = ["Turbine", "Wind_Bin", "Pitch_Avg"]
    # 4-9 m/s bölgesi tamamen boş
    val, stat, clr, bg = pg._pitch_grid_fine_summary(pd.DataFrame(columns=fine_cols), "Pitch_Avg")
    assert pd.isna(val)
    assert stat == "⚪ Veri Yok"
    assert "Optimal" not in stat

    # Satır var ama pitch değeri NaN → yine Veri Yok
    df_nan = pd.DataFrame({"Turbine": ["WTG01"], "Wind_Bin": [6.0], "Pitch_Avg": [np.nan]})
    val2, stat2, _, _ = pg._pitch_grid_fine_summary(df_nan, "Pitch_Avg")
    assert pd.isna(val2) and stat2 == "⚪ Veri Yok"

    # Veri varken mevcut eşik davranışı korunur
    df_ok = pd.DataFrame({"Turbine": ["WTG01"] * 3, "Wind_Bin": [5.0, 6.0, 7.0], "Pitch_Avg": [0.1, 0.3, 0.2]})
    val3, stat3, _, _ = pg._pitch_grid_fine_summary(df_ok, "Pitch_Avg")
    assert val3 == pytest.approx(0.2) and stat3 == "🟢 Optimal 0°"
    df_warn = pd.DataFrame({"Turbine": ["WTG01"], "Wind_Bin": [6.0], "Pitch_Avg": [1.8]})
    assert pg._pitch_grid_fine_summary(df_warn, "Pitch_Avg")[1] == "🟡 Hafif Sapma"
    df_bad = pd.DataFrame({"Turbine": ["WTG01"], "Wind_Bin": [6.0], "Pitch_Avg": [3.1]})
    assert pg._pitch_grid_fine_summary(df_bad, "Pitch_Avg")[1] == "🔴 Erken Açılma / Ofset"

    src = (KOK / "views_analysis/filo_tabs/tab_pitch_grid.py").read_text(encoding="utf-8")
    assert "else 0.0" not in src
    assert "_pitch_grid_fine_summary(fine_zone, pit_col_name)" in src
    assert "Pitch 0: Veri Yok" in src


# ---------------------------------------------------------------------------
# 5) tab_wake_map.py & hourly_ea_strategy_tab.py
# ---------------------------------------------------------------------------
def test_wake_map_efficiency_is_nan_when_gross_zero():
    assert np.isnan(wm._wake_efficiency_pct(0.0, 0.0))
    assert np.isnan(wm._wake_efficiency_pct(0, 120.0))
    assert np.isnan(wm._wake_efficiency_pct(-5.0, 10.0))
    assert np.isnan(wm._wake_efficiency_pct(float("nan"), 10.0))
    assert wm._wake_efficiency_pct(1000.0, 900.0) == pytest.approx(90.0)
    assert wm._wake_efficiency_pct(1000.0, 1000.0) == pytest.approx(100.0)

    src = (KOK / "views_analysis/wind_tabs/tab_wake_map.py").read_text(encoding="utf-8")
    assert "if gross_power_kw > 0 else 100.0" not in src
    assert "farm_wake_efficiency = _wake_efficiency_pct(gross_power_kw, net_power_kw)" in src
    assert 'f"%{farm_wake_efficiency:.1f}" if pd.notna(farm_wake_efficiency) else "—"' in src


def test_hourly_ea_strategy_previous_under_percent_unit_fixed():
    src = (KOK / "views_isletme/components/hourly_ea_strategy_tab.py").read_text(encoding="utf-8")
    assert 'f"Önceki: %{raw_under:.1f} saat"' not in src
    assert 'f"Önceki: %{raw_under:.1f}"' in src
    # Yüzde olan ana değer ile tutarlı birim (% işareti, "saat" yok)
    assert 'f"%{sim_under:.1f}"' in src
