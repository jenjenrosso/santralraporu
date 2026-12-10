"""PAKET 2 (SSOT) regresyon kilitleri: sayfalar arası tek KPI doğrusu.

Headless + izole; `data/` dizinine yazılmaz.
"""
import pandas as pd

from services.dashboard_agg import aggregate_monthly, daily_kpis, _SUM_COLS


def _sentetik():
    idx = pd.date_range("2026-08-01", periods=31, freq="D")
    rows = []
    for t, mult in (("WTG01", 10.0), ("WTG02", 5.0)):
        for i, d in enumerate(idx):
            rows.append({"Date": d.date(), "Turbine": t,
                         "Prod_MWh": float(i % 7 + 1) * mult,
                         "Down_Loss_MWh": 0.0, "Run_Hours": 20.0,
                         "External_Grid_Hours": 2.0})
    return pd.DataFrame(rows)


def test_sum_cols_kapsamli_ve_olu_sutun_yok():
    assert "Curtail_Loss_MWh" in _SUM_COLS
    assert "Curtail_Loss_MWh_IEC" in _SUM_COLS
    assert "External_Grid_Hours" in _SUM_COLS
    assert "Scada_Count" in _SUM_COLS
    assert "Lost_MWh" not in _SUM_COLS


def test_turbin_cf_kendi_rated_ve_gunluk_payda():
    df = _sentetik()
    rated = {"WTG01": 3.0, "WTG02": 3.45}
    m = aggregate_monthly(df, turbine=None, capacity_mw=6.45, rated_map=rated)
    aug = m[m["Ay"] == "Ağu 2026"]
    r1 = aug[aug["Turbine"] == "WTG01"].iloc[0]
    beklenen = round(r1["Prod_MWh"] / (3.0 * 31 * 24) * 100.0, 2)
    assert r1["CF"] == beklenen
    # Eski hata (tüm santral gücüne bölme) bu değeri ~%1-3 bandına çekerdi:
    assert r1["CF"] > 10.0


def test_daily_kpis_sebeke_saatini_katar():
    df = pd.DataFrame({"Date": ["2026-08-01", "2026-08-02"],
                       "Prod_MWh": [48.0, 24.0], "Run_Hours": [24.0, 12.0],
                       "External_Grid_Hours": [0.0, 12.0]})
    out = daily_kpis(df, 2.0)
    # UTILITY tanımı (P-Utility): harici şebeke saati sayaca eklenmez.
    # 1. gün Run=24 -> %100; 2. gün Run=12 -> %50 (eski teknik tanımda %100'dü).
    assert out["Availability"].tolist() == [100.0, 50.0]


def test_rapor_brut_net_etiketi_ve_density_parametresi():
    from pathlib import Path
    src = Path("services/report_builder_service.py").read_text(encoding="utf-8")
    assert '"Brüt Üretim (MWh)"' in src
    assert '"Gerçekleşen Net Üretim"' in src
    assert "use_density: bool = True" in src
    assert "net_prod_mwh" in src
    assert "load_reconciled_curtailment_dataframe" in src
    assert "list_downtimes" not in src
    assert "list_outages" not in src
    assert "get_major_downtimes_summary_for_period" in src
    assert "list_substation_outages" in src


def test_tab_availability_ssot_sozlesmesi():
    from pathlib import Path
    src = Path("views/components/fault_notification/tab_availability.py").read_text(encoding="utf-8")
    assert "(w-3.5)**2 * 30" not in src
    assert "compute_turbine_kpis" in src
    assert "df_avail_res['Availability_Pct'].mean()" not in src
    assert "Running_Hours'].sum() / _tot_h" in src


def test_dashboard_tekil_kartlar_cift_sayimsiz():
    from pathlib import Path
    src = Path("views_dashboard/1_Turbine_Monthly.py").read_text(encoding="utf-8")
    assert "down, micro = " not in src
    assert "down + micro" not in src
    assert "Event_Curtail_Loss_MWh\") +" not in src
    assert "Brüt Üretim" in src
    assert "max(0.0, prod - internal)" not in src


def test_filo_ve_ariza_varsayilanlari():
    from pathlib import Path
    assert "capacity_mw_override=cap_mw" not in Path(
        "views/9_Filo_Ozeti.py").read_text(encoding="utf-8")
    ariza = Path("views/3_Ariza_ve_Durus_Analizi.py").read_text(encoding="utf-8")
    # Kullanıcı talebi: YAT/RCS duruşları varsayılan olarak dahil
    assert 'downtime_include_external_grid_v2", True' in ariza
    assert "ssot_avail_map" in ariza
