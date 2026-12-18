# -*- coding: utf-8 -*-
"""
Saatlik Emre Amadelik (GÖP vs. Gerçekleşen) Birim & Sözleşme Testleri
"""
from __future__ import annotations

import datetime
from pathlib import Path

import pandas as pd
import pytest

from calculators.hourly_availability import (
    compute_hourly_availability,
    merge_hourly_with_gop,
    parse_gop_excel_dataframe,
)
from navigation.route_targets import OPERATIONS_VIEW_MAP
from services.hourly_availability_service import build_hourly_availability_excel_bytes
from utils.role_manager import ALL_MODULES


def test_hourly_availability_fractional_overlap_and_major_split():
    """
    25 türbinlik sahada:
      - WTG01: 00:00–00:45 + 00:30–01:15 örtüşen arıza -> birleşik [00:00, 01:15)
        => 00:00 saatinde 1,00 türbin duruş (asla >1,00 değil!), 01:00 saatinde 0,25 türbin duruş
      - WTG02: 00:00–02:00 Majör Duruş -> her iki saatte 1,00 Majör duruş
      - WTG03: 00:00–01:00 YAT talimatı -> Utility EA modunda DÜŞÜLMEZ, Tüm Duruşlarda düşülür
    """
    df_ev = pd.DataFrame(
        [
            {
                "Turbine": "WTG01",
                "Category": "Fault",
                "Event": "E1",
                "Event text": "Converter fault",
                "Time from": "2026-12-16 00:00:00",
                "Time to": "2026-12-16 00:45:00",
                "Is_Major_Override": False,
            },
            {
                "Turbine": "WTG01",
                "Category": "Fault",
                "Event": "E2",
                "Event text": "Pitch fault",
                "Time from": "2026-12-16 00:30:00",
                "Time to": "2026-12-16 01:15:00",
                "Is_Major_Override": False,
            },
            {
                "Turbine": "WTG02",
                "Category": "Majör Komponent Hasarı",
                "Event": "MAJÖR-1",
                "Event text": "Gearbox hasarı",
                "Time from": "2026-12-16 00:00:00",
                "Time to": "2026-12-16 02:00:00",
                "Is_Major_Override": True,
            },
            {
                "Turbine": "WTG03",
                "Category": "Demand / Harici Kısıtlama (TEİAŞ/YAT)",
                "Event": "EVENT_965",
                "Event text": "Demand to stop by an external device",
                "Time from": "2026-12-16 00:00:00",
                "Time to": "2026-12-16 01:00:00",
                "Is_Major_Override": False,
            },
        ]
    )

    d = datetime.date(2026, 12, 16)
    out_util = compute_hourly_availability(df_ev, total_turbines=25, start_date=d, end_date=d, include_yat_as_downtime=False)
    assert len(out_util) == 24

    # 00:00 saati: WTG01 (1.00) + WTG02 (1.00 majör) = 2.00 duruş -> 23.00 emreamade
    r0 = out_util.iloc[0]
    assert r0["PowerHour"] == "00:00:00"
    assert r0["Gerç. Emreamade Türbin"] == pytest.approx(23.00)
    assert r0["Duruşta Türbin Eşdeğeri"] == pytest.approx(2.00)
    assert r0["Majör Duruş Eşdeğeri"] == pytest.approx(1.00)
    assert r0["Diğer Arıza/Bakım Eşdeğeri"] == pytest.approx(1.00)
    assert r0["Gerç. EA (%)"] == pytest.approx(92.00)

    # 01:00 saati: WTG01 (0.25) + WTG02 (1.00 majör) = 1.25 duruş -> 23.75 emreamade
    r1 = out_util.iloc[1]
    assert r1["Gerç. Emreamade Türbin"] == pytest.approx(23.75)
    assert r1["Duruşta Türbin Eşdeğeri"] == pytest.approx(1.25)

    # 02:00 saati: duruş yok -> 25.00 emreamade
    assert out_util.iloc[2]["Gerç. Emreamade Türbin"] == pytest.approx(25.00)

    # YAT dahil modda 00:00 saatinde WTG03 de düşülür -> 22.00 emreamade
    out_all = compute_hourly_availability(df_ev, total_turbines=25, start_date=d, end_date=d, include_yat_as_downtime=True)
    assert out_all.iloc[0]["Gerç. Emreamade Türbin"] == pytest.approx(22.00)


def test_parse_turkish_powerbi_gop_excel_and_merge():
    """Ekran görüntüsündeki '16 Aralık 2026 Çarşamba' | '00:00:00' | 23 formatı tam ayrıştırılmalı."""
    df_raw = pd.DataFrame(
        {
            "PowerDate": [
                "16 Aralık 2026 Çarşamba",
                "16 Aralık 2026 Çarşamba",
                datetime.date(2026, 12, 16),
            ],
            "PowerHour": [
                "00:00:00",
                datetime.time(1, 0, 0),
                2,
            ],
            "GÖP Türbin Sayısı": [23, 23, 24],
            "Gerç SCADA Emreamade Türbin Sayısı": ["20,25", "20,00", "24,00"],
        }
    )
    df_gop, warns = parse_gop_excel_dataframe(df_raw)
    assert not warns
    assert len(df_gop) == 3
    assert df_gop.iloc[0]["Timestamp"] == pd.Timestamp("2026-12-16 00:00:00")
    assert df_gop.iloc[1]["Timestamp"] == pd.Timestamp("2026-12-16 01:00:00")
    assert df_gop.iloc[2]["Timestamp"] == pd.Timestamp("2026-12-16 02:00:00")
    assert df_gop.iloc[0]["GÖP Türbin Sayısı"] == pytest.approx(23.0)
    assert df_gop.iloc[0]["Power BI Gerç. Türbin"] == pytest.approx(20.25)

    d = datetime.date(2026, 12, 16)
    df_act = compute_hourly_availability(None, total_turbines=25, start_date=d, end_date=d)
    merged = merge_hourly_with_gop(df_act, df_gop, total_turbines=25, fallback_gop_turbines=None)
    assert merged.iloc[0]["GÖP Türbin Sayısı"] == pytest.approx(23.0)
    assert merged.iloc[0]["GÖP EA (%)"] == pytest.approx(92.0)
    assert merged.iloc[0]["Fark (Gerç. − GÖP Türbin)"] == pytest.approx(2.0)

    # Excel round-trip
    raw_xlsx = build_hourly_availability_excel_bytes(merged.head(5))
    assert len(raw_xlsx) > 1000


def test_demo_page_wired_into_routes_roles_and_lazy_excel():
    label = "⏱️ Saatlik Emre Amadelik [Demo]"
    assert OPERATIONS_VIEW_MAP.get(label) == "views_isletme/12_Saatlik_Emreamadelik.py"
    assert label in ALL_MODULES["operations"]["pages"]
    src = Path("views_isletme/12_Saatlik_Emreamadelik.py").read_text(encoding="utf-8")
    assert "_hourly_ea_xlsx_payload" in src
    assert "hea_prep_" in src and "hea_dl_" in src
    assert "p.get(\"id\")" in src


def test_list_plants_returns_dict_ids_handled_safely():
    from config.plant_registry import list_plants

    ps = list_plants()
    assert len(ps) > 0
    assert all(isinstance(p, dict) and p.get("id") for p in ps)


def test_saatlik_emreamadelik_page_renders_without_exception():
    """Uçtan uca Streamlit AppTest: sayfa canlı veride 0 hata ile açılmalı."""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file("views_isletme/12_Saatlik_Emreamadelik.py", default_timeout=30)
    at.session_state["user"] = {"username": "admin", "role": "Sistem Yöneticisi", "plant": "Tümü"}
    at.run()
    assert not at.exception, f"Sayfa render hatası: {at.exception}"


def test_parse_gop_excel_dataframe_parses_optional_forecast_comma_and_dot():
    """GÖP Excel/CSV yükleyici Türkçe virgüllü ve noktalı GÖP Tahmin (MWh) sütununu doğru okumalı."""
    import pandas as pd
    from calculators.hourly_availability import parse_gop_excel_dataframe

    df_raw = pd.DataFrame(
        {
            "PowerDate": ["16 Aralık 2026 Çarşamba", "16 Aralık 2026 Çarşamba"],
            "PowerHour": ["00:00:00", "01:00:00"],
            "GÖP Türbin Sayısı": [23, 22],
            "GÖP Tahmin (MWh)": ["120,69", "85.5"],
        }
    )
    parsed, warnings_out = parse_gop_excel_dataframe(df_raw)
    assert not warnings_out
    assert "GÖP Tahmin (MWh)" in parsed.columns
    assert parsed["GÖP Tahmin (MWh)"].tolist() == [120.69, 85.5]
    assert parsed["GÖP Türbin Sayısı"].tolist() == [23.0, 22.0]


def test_decompose_gop_forecast_error_math_ea_yat_and_pure_model():
    """EA ölçeklemesi, YAT saat izolasyonu, Ay/Gün NMAE ve majör duruş payı matematiği."""
    import datetime
    import pandas as pd
    from calculators.hourly_availability import (
        compute_hourly_availability,
        decompose_gop_forecast_error,
        merge_hourly_with_gop,
    )

    df_events = pd.DataFrame(
        [
            *[
                {
                    "Turbine": f"WTG0{i}",
                    "Category": "Fault",
                    "Event": "E1",
                    "Time from": "2026-09-10 10:00:00",
                    "Time to": "2026-09-10 11:00:00",
                }
                for i in range(1, 5)
            ],
            {
                "Turbine": "WTG05",
                "Category": "Majör Komponent Hasarı",
                "Event": "MAJÖR-1",
                "Time from": "2026-09-10 10:00:00",
                "Time to": "2026-09-10 11:00:00",
            },
        ]
    )
    df_act = compute_hourly_availability(
        df_events,
        total_turbines=20,
        start_date=datetime.date(2026, 9, 10),
        end_date=datetime.date(2026, 10, 5),
    )
    # Analizi yalnızca 3 test saatine daralt
    ts_sel = [
        pd.Timestamp("2026-09-10 10:00:00"),
        pd.Timestamp("2026-09-10 11:00:00"),
        pd.Timestamp("2026-10-05 12:00:00"),
    ]
    df_act = df_act[df_act["Timestamp"].isin(ts_sel)].reset_index(drop=True)
    df_gop = pd.DataFrame(
        {
            "Timestamp": ts_sel,
            "GÖP Türbin Sayısı": [20.0, 20.0, 20.0],
            "GÖP Tahmin (MWh)": [80.0, 70.0, 90.0],
        }
    )
    df_hourly = merge_hourly_with_gop(df_act, df_gop, total_turbines=20)
    df_epias = pd.DataFrame(
        {
            "Timestamp": ts_sel,
            "Generation_MWh": [60.0, 50.0, 30.0],
        }
    )
    curt_intervals = [
        (pd.Timestamp("2026-10-05 12:00:00"), pd.Timestamp("2026-10-05 13:00:00"))
    ]

    df_det, df_mon, summary = decompose_gop_forecast_error(
        df_hourly,
        df_epias=df_epias,
        curt_intervals=curt_intervals,
        rated_plant_mw=100.0,
    )

    assert summary["valid_hours"] == 3
    assert summary["yat_hours"] == 1
    assert summary["avg_gop_ea_pct"] == 100.0
    assert summary["avg_act_ea_pct"] == 91.67
    assert summary["ea_gap_pp"] == -8.33
    assert summary["major_downtime_share_pct"] == 20.0
    assert summary["raw_mae_mwh"] == 33.33
    assert summary["adj_mae_mwh"] == 26.67
    assert summary["model_only_mae_mwh"] == 10.0
    assert summary["model_only_nmae_pct"] == 10.0
    assert summary["ea_error_reduction_pct"] == 50.0
    assert summary["yat_error_mwh"] == 60.0

    # İlk saatte F_EA-adj = 80 * (15/20) = 60.0 -> EA-Düz. Hata = 0.0
    assert df_det.loc[0, "EA-Düzeltilmiş Tahmin (MWh)"] == 60.0
    assert df_det.loc[0, "|EA-Düz. Hata| (MWh)"] == 0.0
    assert df_det.loc[0, "EA Hata Kazancı (MWh)"] == 20.0
    assert bool(df_det.loc[2, "YAT Saati"]) is True
    assert df_mon["Ay"].tolist() == ["2026-09", "2026-10"]
    assert summary["daily_df"]["Gün"].tolist() == ["2026-09-10", "2026-10-05"]


def test_epias_plant_keys_for_id_sums_both_kiyikoy_halves():
    """Kıyıköy için EPİAŞ birleştirmesinde Kirklareli ve Tekirdag anahtarlarının ikisi de dahil edilmeli."""
    import pandas as pd
    from calculators.hourly_availability import decompose_gop_forecast_error
    from services.hourly_availability_service import _epias_plant_keys_for_id

    avail = ["6 - Kiyikoy WPP (Kirklareli)", "6 - Kiyikoy WPP (Tekirdag)", "9 - Saros WPP"]
    assert _epias_plant_keys_for_id("6 - Kiyikoy WPP", avail) == [
        "6 - Kiyikoy WPP (Kirklareli)",
        "6 - Kiyikoy WPP (Tekirdag)",
    ]
    assert _epias_plant_keys_for_id("9 - Saros WPP", avail) == ["9 - Saros WPP"]

    ts = pd.Timestamp("2026-09-10 10:00:00")
    df_h = pd.DataFrame(
        {
            "Timestamp": [ts],
            "GÖP Türbin Sayısı": [20.0],
            "Gerç. Emreamade Türbin": [20.0],
            "GÖP EA (%)": [100.0],
            "Gerç. EA (%)": [100.0],
            "Fark (EA Puan %)": [0.0],
            "Duruşta Türbin Eşdeğeri": [0.0],
            "Majör Duruş Eşdeğeri": [0.0],
            "GÖP Tahmin (MWh)": [50.0],
        }
    )
    df_ep = pd.DataFrame(
        {
            "Timestamp": [ts, ts],
            "Generation_MWh": [30.0, 20.0],
        }
    )
    df_det, _, _ = decompose_gop_forecast_error(df_h, df_epias=df_ep, rated_plant_mw=100.0)
    assert df_det.loc[0, "Gerç. Üretim (MWh)"] == 50.0
    assert df_det.loc[0, "|Ham Hata| (MWh)"] == 0.0


def test_error_decomposition_tab_contract_and_renders_cleanly():
    """Tab 2 sözleşmesi ve Streamlit AppTest üzerinden Sekme 2'ye geçiş hatasız çalışmalı."""
    from pathlib import Path
    from streamlit.testing.v1 import AppTest

    src = Path("views_isletme/12_Saatlik_Emreamadelik.py").read_text(encoding="utf-8")
    assert "_render_error_decomposition_tab" in src
    assert "_hourly_err_xlsx_payload" in src
    assert "herr_prep_" in src and "herr_dl_" in src

    at = AppTest.from_file("views_isletme/12_Saatlik_Emreamadelik.py", default_timeout=30)
    at.session_state["user"] = {"username": "admin", "role": "Sistem Yöneticisi", "plant": "Tümü"}
    at.run()
    assert not at.exception
    tab2_btns = [b for b in at.button if "Tahmin Hatası" in b.label]
    assert len(tab2_btns) == 1
    tab2_btns[0].click().run()
    assert not at.exception, f"Sekme 2 render hatası: {at.exception}"


def test_parse_gop_excel_unnamed_a1_and_windspeed():
    """Power BI çıktısında A1 hücresi boş (Unnamed: 0) olsa da tarih + GÖP WindSpeed okunmalı."""
    import pandas as pd
    from calculators.hourly_availability import parse_gop_excel_dataframe

    df_raw = pd.DataFrame(
        {
            "Unnamed: 0": ["1 Ocak 2026 Perşembe", "1 Ocak 2026 Perşembe", "2 Ocak 2026 Cuma"],
            "PowerHour": ["00:00:00", "01:00:00", "00:00:00"],
            "GÖP Türbin Sayısı": [25, 25, 25],
            "GÖP Tahmin (MWh)": ["9,637", "14,984", "7,533"],
            "GÖP WindSpeed": ["5,17", "5,43", "3,53"],
        }
    )
    parsed, warns = parse_gop_excel_dataframe(df_raw)
    assert not warns
    assert len(parsed) == 3
    assert parsed["GÖP Tahmin (MWh)"].tolist() == [9.637, 14.984, 7.533]
    assert parsed["GÖP Rüzgâr (m/s)"].tolist() == [5.17, 5.43, 3.53]
    assert parsed["Timestamp"].iloc[0] == pd.Timestamp("2026-01-01 00:00:00")
    assert parsed["Timestamp"].iloc[2] == pd.Timestamp("2026-01-02 00:00:00")


def test_decompose_hybrid_saros_protects_solar_and_supports_pure_wind_filter():
    """Hibrit santralde (Solar > 0.1) türbin EA ölçeklemesi GES üretimini düşürmemeli; saf rüzgâr filtresi çalışmalı."""
    import pandas as pd
    from calculators.hourly_availability import decompose_gop_forecast_error

    ts_list = [pd.Timestamp("2026-01-01 04:00:00"), pd.Timestamp("2026-01-01 15:00:00")]
    df_h = pd.DataFrame(
        {
            "Timestamp": ts_list,
            "GÖP Türbin Sayısı": [25.0, 25.0],
            "Gerç. Emreamade Türbin": [20.0, 20.0],  # 0.80 EA oranı
            "GÖP EA (%)": [92.59, 92.59],
            "Gerç. EA (%)": [74.07, 74.07],
            "Fark (EA Puan %)": [-18.52, -18.52],
            "Duruşta Türbin Eşdeğeri": [7.0, 7.0],
            "Majör Duruş Eşdeğeri": [2.0, 2.0],
            "GÖP Tahmin (MWh)": [100.0, 55.0],
        }
    )
    df_ep = pd.DataFrame(
        {
            "Timestamp": ts_list,
            "Gerç. Üretim (MWh)": [80.0, 48.5],
            "Gerç. Rüzgâr (MWh)": [80.0, 0.0],
            "Gerç. Güneş (MWh)": [0.0, 48.5],
        }
    )

    df_det, _, summ = decompose_gop_forecast_error(df_h, df_epias=df_ep, rated_plant_mw=148.5)
    assert summ["is_hybrid_plant"] is True
    assert summ["solar_active_hours"] == 1
    # 04:00 (GES=0): 100 * 0.8 = 80.0
    assert df_det.loc[0, "EA-Düzeltilmiş Tahmin (MWh)"] == 80.0
    # 15:00 (GES=48.5): 48.5 + (55.0 - 48.5) * 0.8 = 48.5 + 5.2 = 53.7 (GES 48.5 korunur!)
    assert df_det.loc[1, "EA-Düzeltilmiş Tahmin (MWh)"] == 53.7

    # Yalnızca saf rüzgâr saatleri filtresi (GES = 0) -> sadece 04:00 saati kalır
    _, _, summ_pw = decompose_gop_forecast_error(
        df_h, df_epias=df_ep, rated_plant_mw=148.5, pure_wind_hours_only=True
    )
    assert summ_pw["valid_hours"] == 1
    assert summ_pw["pure_wind_hours_only"] is True
    assert summ_pw["adj_mae_mwh"] == 0.0


def test_decompose_wind_forensics_r2_and_threshold_split():
    """Hub-height rüzgâr hatası (GÖP - SCADA) ile EA-düzeltilmiş üretim hatası R² ve ±1 m/s ayrımı."""
    import numpy as np
    import pandas as pd
    from calculators.hourly_availability import decompose_gop_forecast_error

    n = 12
    ts_list = pd.date_range("2026-01-01 00:00:00", periods=n, freq="1h")
    # İlk 6 saat |ΔV| <= 0.5 m/s (isabetli), son 6 saat |ΔV| = 2.0..3.0 m/s (sapmalı)
    sc_ws = np.array([6.0, 6.5, 7.0, 7.5, 8.0, 8.5, 9.0, 9.5, 10.0, 8.5, 7.5, 6.5])
    dv = np.array([0.2, -0.3, 0.4, -0.2, 0.5, -0.4, -2.0, -2.5, -3.0, 2.0, 2.5, 3.0])
    gop_ws = sc_ws + dv
    # EA-düzeltilmiş hata doğrudan rüzgâr hatasıyla orantılı (10 MWh / (m/s))
    act_gen = np.full(n, 60.0)
    gop_fc = act_gen + dv * 10.0

    df_h = pd.DataFrame(
        {
            "Timestamp": ts_list,
            "GÖP Türbin Sayısı": np.full(n, 25.0),
            "Gerç. Emreamade Türbin": np.full(n, 25.0),
            "GÖP EA (%)": np.full(n, 100.0),
            "Gerç. EA (%)": np.full(n, 100.0),
            "Fark (EA Puan %)": np.zeros(n),
            "Duruşta Türbin Eşdeğeri": np.zeros(n),
            "Majör Duruş Eşdeğeri": np.zeros(n),
            "GÖP Tahmin (MWh)": gop_fc,
            "GÖP Rüzgâr (m/s)": gop_ws,
        }
    )
    df_ep = pd.DataFrame({"Timestamp": ts_list, "Generation_MWh": act_gen})
    df_sw = pd.DataFrame({"Timestamp": ts_list, "SCADA Ort. Rüzgâr (m/s)": sc_ws})

    df_det, df_mon, summ = decompose_gop_forecast_error(
        df_h, df_epias=df_ep, rated_plant_mw=148.5, df_scada_wind=df_sw
    )
    assert summ["has_wind_comparison"] is True
    assert summ["wind_valid_hours"] == 12
    assert summ["wind_err_r2_pct"] == 100.0
    assert summ["wind_slope_mwh_per_ms"] == 10.0
    assert summ["wind_acc_hours"] == 6
    assert summ["wind_miss_hours"] == 6
    assert summ["wind_acc_adj_mae_mwh"] < summ["wind_miss_adj_mae_mwh"]
    assert summ["wind_miss_error_share_pct"] > 85.0
    assert "Rüzgâr MAE (m/s)" in df_mon.columns
    assert "Rüzgâr Hatası (GÖP − SCADA, m/s)" in df_det.columns


def test_load_scada_hourly_wind_cached_excludes_gap_filled_and_resolves_schema(tmp_path):
    """Dar SCADA rüzgâr okuyucu ScadaSchema üzerinden WindSpeed_ms okumalı ve Gap_Filled=True satırlarını dışlamalı."""
    import os
    import pandas as pd
    from services.hourly_availability_service import _load_scada_hourly_wind_cached

    pq_file = tmp_path / "scada_test.parquet"
    df_sc = pd.DataFrame(
        {
            "PCTimeStamp": [
                "2026-01-01 00:00:00",
                "2026-01-01 00:10:00",
                "2026-01-01 00:20:00",
                "2026-01-01 01:00:00",
            ],
            "WindSpeed_ms": [6.0, 8.0, 25.0, 10.0],
            "Gap_Filled": [False, False, True, False],
        }
    )
    df_sc.to_parquet(pq_file, index=False)
    st_info = os.stat(pq_file)
    out = _load_scada_hourly_wind_cached("9 - Saros WPP", str(pq_file), int(st_info.st_mtime_ns), int(st_info.st_size))
    assert len(out) == 2
    # 00:00 -> (6.0 + 8.0)/2 = 7.0 (Gap_Filled=True 25.0 hariç!)
    assert out.loc[0, "SCADA Ort. Rüzgâr (m/s)"] == 7.0
    assert out.loc[1, "SCADA Ort. Rüzgâr (m/s)"] == 10.0


def test_analyze_ea_schedule_profile_and_anomaly_filter():
    """Profil analizi hafta içi/sonu ve saat bloklarını ayırmalı; GÖP EA > %100 satırlarını dışlamalı."""
    import pandas as pd
    from calculators.hourly_availability import analyze_ea_schedule_profile

    ts = pd.date_range("2026-08-03 00:00:00", periods=168, freq="h")  # 1 tam hafta (Pzt-Paz)
    gop_ea = [90.0] * 168
    gop_ea[0] = 155.0  # bozuk GÖP EA -> dışlanmalı
    act_ea = [85.0 if (8 <= t.hour <= 17) else 90.0 for t in ts]
    df_det = pd.DataFrame(
        {
            "Timestamp": ts,
            "GÖP EA (%)": gop_ea,
            "Gerç. EA (%)": act_ea,
            "GÖP Türbin Sayısı": [24.3] * 168,
            "Gerç. Emreamade Türbin": [22.95 if (8 <= t.hour <= 17) else 24.3 for t in ts],
            "Majör Duruş Eşdeğeri": [2.0] * 168,
            "Diğer Arıza/Bakım Eşdeğeri": [2.05 if (8 <= t.hour <= 17) else 0.7 for t in ts],
        }
    )
    prof = analyze_ea_schedule_profile(df_det)
    assert prof["anomalous_gop_ea_hours"] == 1
    assert prof["valid_hours"] == 167
    assert len(prof["weekday_df"]) == 2
    assert len(prof["block_df"]) == 3
    mesai_row = prof["block_df"].loc[prof["block_df"]["Saat Dilimi"].str.contains("Mesai")].iloc[0]
    assert mesai_row["Rutin Arıza/Bakım (Adet)"] > 2.0


def test_simulate_gop_ea_strategy_major_and_out_of_sample():
    """Majör duruşları yansıtan simülasyon hatayı düşürmeli ve ilk/ikinci yarı tutarlılığını raporlamalı."""
    import pandas as pd
    from calculators.hourly_availability import simulate_gop_ea_strategy

    ts = pd.date_range("2026-09-01 00:00:00", periods=96, freq="h")  # 4 tam gün
    # 27 türbin, 4 majör arıza var ama GÖP 27 türbin (100 MWh) varsaymış; gerçek üretim 23/27*100 = 85.185 MWh
    df_det = pd.DataFrame(
        {
            "Timestamp": ts,
            "Toplam Türbin": [27] * 96,
            "GÖP Türbin Sayısı": [27.0] * 96,
            "Gerç. Emreamade Türbin": [23.0] * 96,
            "Majör Duruş Eşdeğeri": [4.0] * 96,
            "GÖP Tahmin (MWh)": [100.0] * 96,
            "Gerç. Üretim (MWh)": [100.0 * (23.0 / 27.0)] * 96,
            "Gerç. Güneş (MWh)": [0.0] * 96,
            "YAT Saati": [False] * 96,
        }
    )
    res = simulate_gop_ea_strategy(
        df_det=df_det,
        reflect_major_downtimes=True,
        rated_plant_mw=148.5,
    )
    assert res["valid_hours"] == 96
    assert res["overall"]["raw_mae_mwh"] > 14.0
    assert res["overall"]["sim_mae_mwh"] < 0.05
    assert res["overall"]["reduction_pct"] > 99.0
    assert res["consistency_label"].startswith("Tutarlı İyileşme")
    assert res["overall"]["sim_under_pct"] == 0.0


def test_compute_daily_energy_balance_yol1_and_protections():
    """Yol 1 (%100 çalışırlık) bilançosu birebir kapanmalı; eksik kayıp günleri ve GÖP EA > %100 dışlanmalı."""
    import pandas as pd
    from calculators.hourly_availability import compute_daily_energy_balance

    # Gün 1 (tam 24 saat, sıfır hava hatası): GÖP 22.5/27 (%83.33) -> 83.333 MWh/sa -> %100 = 100 MWh/sa = 2400 MWh/gün
    # Gerçek: 21/27 -> 77.778 MWh/sa = 1866.67 MWh/gün; Arıza Kaybı = 533.33 MWh/gün -> Toplam = 2400 MWh/gün
    ts1 = pd.date_range("2026-11-01 00:00:00", periods=24, freq="h")
    # Gün 2: daily_summary'de yok (missing_loss_days = 1 olmalı, sıfır sayılmamalı!)
    ts2 = pd.date_range("2026-12-05 00:00:00", periods=24, freq="h")
    ts = ts1.append(ts2)
    df_det = pd.DataFrame(
        {
            "Timestamp": ts,
            "Toplam Türbin": [27] * 48,
            "GÖP Türbin Sayısı": [22.5] * 48,
            "GÖP Tahmin (MWh)": [100.0 * (22.5 / 27.0)] * 48,
            "Gerç. Üretim (MWh)": [100.0 * (21.0 / 27.0)] * 48,
            "Gerç. Rüzgâr (MWh)": [100.0 * (21.0 / 27.0)] * 48,
            "Gerç. Güneş (MWh)": [0.0] * 48,
            "YAT Saati": [False] * 48,
        }
    )
    df_loss = pd.DataFrame(
        {
            "Date": [pd.Timestamp("2026-11-01")],
            "Down_Loss_MWh_IEC": [2400.0 - 24.0 * 100.0 * (21.0 / 27.0)],
            "Curtail_Loss_MWh_IEC": [0.0],
        }
    )
    bal_df, meta = compute_daily_energy_balance(df_det, df_loss, rated_plant_mw=148.5)
    assert meta["valid_days"] == 1
    assert meta["missing_loss_days"] == 1
    assert abs(meta["net_diff_mwh"]) < 0.2
    assert abs(bal_df.loc[0, "GÖP %100 Potansiyel (MWh)"] - 2400.0) < 0.2
    assert abs(bal_df.loc[0, "Gerç. + Kayıp Toplamı (MWh)"] - 2400.0) < 0.2


def test_third_tab_strategy_and_balance_renders_cleanly():
    """3. Sekme (EA Strateji & Enerji Bilançosu) AppTest üzerinden hatasız render olmalı."""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file("views_isletme/12_Saatlik_Emreamadelik.py", default_timeout=30)
    at.session_state["user"] = {"username": "admin", "role": "Sistem Yöneticisi", "plant": "Tümü"}
    at.run()
    assert not at.exception
    tab3_btns = [b for b in at.button if "Strateji" in b.label]
    assert len(tab3_btns) == 1
    tab3_btns[0].click().run()
    assert not at.exception, f"Sekme 3 render hatası: {at.exception}"


def test_hourly_availability_excludes_contextual_yat_only_inside_curt_window():
    """Resmi YAT penceresinde Stop by OPC arıza sayılmamalı; pencere dışında ve gerçek teknik arızada duruş kalmalı."""
    import datetime
    import pandas as pd
    from calculators.hourly_availability import compute_hourly_availability

    df_ev = pd.DataFrame(
        [
            # T01: 01:00-02:00 resmi YAT içinde Stop by OPC -> arıza sayılmamalı!
            {
                "Turbine": "T01",
                "Category": "Owner",
                "Event": "State | Stop by OPC",
                "Event text": "Stop by OPC",
                "Time from": pd.Timestamp("2026-05-01 01:00:00"),
                "Time to": pd.Timestamp("2026-05-01 02:00:00"),
            },
            # T01: 03:00-04:00 YAT DIŞINDA Stop by OPC (örn. kuş göçü) -> arıza/duruş kalmalı!
            {
                "Turbine": "T01",
                "Category": "Owner",
                "Event": "State | Stop by OPC",
                "Event text": "Stop by OPC",
                "Time from": pd.Timestamp("2026-05-01 03:00:00"),
                "Time to": pd.Timestamp("2026-05-01 04:00:00"),
            },
            # T02: 01:00-02:00 resmi YAT içinde AMA gerçek teknik arıza -> duruş kalmalı!
            {
                "Turbine": "T02",
                "Category": "Forced Outage",
                "Event": "Gearbox oil temp high",
                "Event text": "Gearbox fault",
                "Time from": pd.Timestamp("2026-05-01 01:00:00"),
                "Time to": pd.Timestamp("2026-05-01 02:00:00"),
            },
        ]
    )
    curt = [(pd.Timestamp("2026-05-01 01:00:00"), pd.Timestamp("2026-05-01 02:00:00"))]
    out = compute_hourly_availability(
        df_event=df_ev,
        total_turbines=10,
        start_date=datetime.date(2026, 5, 1),
        end_date=datetime.date(2026, 5, 1),
        include_yat_as_downtime=False,
        curt_intervals=curt,
    )
    h1 = out.loc[out["PowerHour"] == "01:00:00"].iloc[0]
    h3 = out.loc[out["PowerHour"] == "03:00:00"].iloc[0]
    # 01:00'de sadece T02 teknik arızası duruş (1.0 türbin -> 9.0 emreamade)
    assert h1["Duruşta Türbin Eşdeğeri"] == 1.0
    assert h1["Gerç. Emreamade Türbin"] == 9.0
    # 03:00'de YAT dışındaki Stop by OPC duruş kalır (1.0 türbin -> 9.0 emreamade)
    assert h3["Duruşta Türbin Eşdeğeri"] == 1.0


def test_decompose_fixes_bug1_bug2_bug4_and_ea_direct_impact():
    """Bug #1 (raw_mae_noyat), Bug #2 (GÖP EA > %100), Bug #4 (dinamik eşik) ve EA doğrudan etki doğrulanmalı."""
    import pandas as pd
    from calculators.hourly_availability import decompose_gop_forecast_error

    ts = pd.date_range("2026-10-01 00:00:00", periods=4, freq="h")
    df_h = pd.DataFrame(
        {
            "Timestamp": ts,
            "Toplam Türbin": [27, 27, 27, 27],
            # Saat 0: normal; Saat 1: normal; Saat 2: YAT saati; Saat 3: bozuk GÖP (40 > 27 -> dışlanmalı!)
            "GÖP Türbin Sayısı": [27.0, 27.0, 27.0, 40.0],
            "Gerç. Emreamade Türbin": [20.0, 20.0, 27.0, 20.0],
            "GÖP EA (%)": [100.0, 100.0, 100.0, 148.15],
            "Gerç. EA (%)": [74.07, 74.07, 100.0, 74.07],
            "Fark (EA Puan %)": [-25.93, -25.93, 0.0, -74.08],
            "Duruşta Türbin Eşdeğeri": [7.0, 7.0, 0.0, 7.0],
            "Majör Duruş Eşdeğeri": [0.0, 0.0, 0.0, 0.0],
            "GÖP Tahmin (MWh)": [100.0, 100.0, 100.0, 100.0],
            "GÖP Rüzgâr (m/s)": [8.0, 9.5, 8.0, 8.0],
        }
    )
    df_ep = pd.DataFrame(
        {
            "Timestamp": ts,
            "Gerç. Üretim (MWh)": [74.07, 74.07, 10.0, 74.07],  # Saat 2 YAT nedeniyle 10 MWh
            "Gerç. Güneş (MWh)": [0.0, 0.0, 0.0, 0.0],
        }
    )
    df_scw = pd.DataFrame(
        {
            "Timestamp": ts,
            "SCADA Ort. Rüzgâr (m/s)": [7.5, 8.0, 8.0, 8.0],  # Saat 1 |ΔV| = 1.5 m/s
        }
    )
    curt = [(pd.Timestamp("2026-10-01 02:00:00"), pd.Timestamp("2026-10-01 03:00:00"))]
    _, _, summ = decompose_gop_forecast_error(
        df_hourly=df_h,
        df_epias=df_ep,
        curt_intervals=curt,
        rated_plant_mw=148.5,
        df_scada_wind=df_scw,
        wind_threshold_ms=2.0,
    )
    # Bug #2: Saat 3 (GÖP 40 > 27) dışlandı
    assert summ["anomalous_gop_ea_hours"] == 1
    assert summ["valid_hours"] == 3
    # Bug #1: raw_mae_noyat_mwh ile ea_error_reduction_pct birebir tutmalı
    expected_red = round(((summ["raw_mae_noyat_mwh"] - summ["model_only_mae_mwh"]) / summ["raw_mae_noyat_mwh"]) * 100.0, 1)
    assert abs(summ["ea_error_reduction_pct"] - expected_red) <= 0.1
    assert summ["raw_mae_mwh"] > summ["raw_mae_noyat_mwh"]  # YAT saati raw_mae_mwh'i büyütür
    # Bug #4: wind_threshold_ms=2.0 -> 1.5 m/s sapmalı Saat 1 isabetli sayılmalı
    assert summ["wind_threshold_ms"] == 2.0
    assert summ["wind_acc_hours"] == 2
    assert summ["wind_miss_hours"] == 0
    # Madde 5: Doğrudan EA etkisi ve ilk 10 gün tablosu dolu
    assert summ["ea_direct_impact_mwh"] > 20.0
    assert len(summ["top_ea_impact_days_df"]) == 1


def test_absolute_turbine_and_ea_deviation_does_not_cancel_signs():
    """+2 ve -2 türbin sapmalı saatlerde net fark 0.0 olsa bile Mutlak Sapma 2.0 türbin / 10.0 puan olmalı."""
    import pandas as pd
    from calculators.hourly_availability import analyze_ea_schedule_profile, decompose_gop_forecast_error

    ts = pd.to_datetime(["2026-11-10 10:00:00", "2026-11-10 11:00:00"])
    df_h = pd.DataFrame(
        {
            "Timestamp": ts,
            "Toplam Türbin": [20, 20],
            "GÖP Türbin Sayısı": [16.0, 16.0],
            "Gerç. Emreamade Türbin": [18.0, 14.0],  # +2 ve -2 türbin
            "GÖP EA (%)": [80.0, 80.0],
            "Gerç. EA (%)": [90.0, 70.0],
            "Fark (EA Puan %)": [10.0, -10.0],
            "Duruşta Türbin Eşdeğeri": [2.0, 6.0],
            "Majör Duruş Eşdeğeri": [0.0, 0.0],
            "GÖP Tahmin (MWh)": [50.0, 50.0],
        }
    )
    df_ep = pd.DataFrame(
        {
            "Timestamp": ts,
            "Gerç. Üretim (MWh)": [55.0, 45.0],
            "Gerç. Güneş (MWh)": [0.0, 0.0],
        }
    )
    _, _, summ = decompose_gop_forecast_error(df_hourly=df_h, df_epias=df_ep, curt_intervals=[], rated_plant_mw=100.0)
    assert summ["ea_gap_pp"] == 0.0
    assert summ["ea_abs_gap_pp"] == 10.0
    top_df = summ["top_ea_impact_days_df"]
    assert float(top_df.loc[0, "Mutlak Türbin Sapması"]) == 2.0
    assert float(top_df.loc[0, "Net Türbin Farkı"]) == 0.0

    prof = analyze_ea_schedule_profile(df_h)
    wk = prof["weekday_df"]
    assert float(wk.loc[0, "Mutlak Türbin Sapması"]) == 2.0
    assert float(wk.loc[0, "Net Türbin Farkı"]) == 0.0


def test_load_curtailment_intervals_for_window_merges_hh59_and_clips(monkeypatch):
    """Ardışık HH:00-HH:59 + sonraki saat YAT kayıtları tek temiz banda birleşmeli ve pencereye kırpılmalı."""
    import datetime
    import pandas as pd
    import loaders.metadata_loader as ml
    from services.hourly_availability_service import load_curtailment_intervals_for_window

    fake_ivs = [
        (pd.Timestamp("2026-10-01 23:00:00"), pd.Timestamp("2026-10-02 01:00:00")),  # t0'a kırpılmalı
        (pd.Timestamp("2026-10-02 12:00:00"), pd.Timestamp("2026-10-02 12:59:00")),  # 13:00'e tamamlanıp birleşmeli
        (pd.Timestamp("2026-10-02 13:00:00"), pd.Timestamp("2026-10-02 14:00:00")),
        (pd.Timestamp("2026-10-05 10:00:00"), pd.Timestamp("2026-10-05 11:00:00")),  # pencere dışı
    ]
    monkeypatch.setattr(ml, "load_curtailment_intervals", lambda _pid: fake_ivs)

    bands = load_curtailment_intervals_for_window("9 - Saros WPP", datetime.date(2026, 10, 2), datetime.date(2026, 10, 3))
    assert len(bands) == 2
    assert bands[0] == (pd.Timestamp("2026-10-02 00:00:00"), pd.Timestamp("2026-10-02 01:00:00"))
    assert bands[1] == (pd.Timestamp("2026-10-02 12:00:00"), pd.Timestamp("2026-10-02 14:00:00"))


def test_gantt_builder_respects_yat_min_duration_major_and_box_extract(monkeypatch):
    """Gantt veri hazırlayıcı YAT dışlama + min süre (Majör hariç) uygular; box seçimi noktasız çizgide de çalışır."""
    import datetime
    import importlib.util
    import pandas as pd
    import services.hourly_availability_service as hasvc

    fake_ev = pd.DataFrame(
        [
            # Kısa 3 dk arıza -> min_duration=15 dk altında elenmeli
            {
                "Turbine": "WTG01",
                "Time from": pd.Timestamp("2026-11-10 10:00:00"),
                "Time to": pd.Timestamp("2026-11-10 10:03:00"),
                "Category": "Fault",
                "Event": "EVENT_100",
                "Event text": "Short glitch",
                "Is_Major_Override": False,
            },
            # 45 dk arıza -> görünmeli
            {
                "Turbine": "WTG02",
                "Time from": pd.Timestamp("2026-11-10 11:00:00"),
                "Time to": pd.Timestamp("2026-11-10 11:45:00"),
                "Category": "Fault",
                "Event": "EVENT_201",
                "Event text": "IO Card fault",
                "Is_Major_Override": False,
            },
            # 5 dk ama Majör -> min_duration'dan muaf tutulmalı
            {
                "Turbine": "WTG03",
                "Time from": pd.Timestamp("2026-11-10 12:00:00"),
                "Time to": pd.Timestamp("2026-11-10 12:05:00"),
                "Category": "Majör Komponent Hasarı",
                "Event": "MAJÖR-1",
                "Event text": "Gearbox",
                "Is_Major_Override": True,
            },
            # YAT duruşu -> include_yat=False iken gizlenmeli
            {
                "Turbine": "WTG04",
                "Time from": pd.Timestamp("2026-11-10 13:00:00"),
                "Time to": pd.Timestamp("2026-11-10 14:00:00"),
                "Category": "Demand / Harici Kısıtlama (TEİAŞ/YAT)",
                "Event": "EVENT_965",
                "Event text": "Demand to stop by an external device",
                "Is_Major_Override": False,
            },
        ]
    )
    monkeypatch.setattr(hasvc, "_load_plant_events_for_hourly_cached", lambda **kw: fake_ev)
    monkeypatch.setattr(hasvc, "load_curtailment_intervals_for_window", lambda *a, **kw: [])

    df_ex, meta_ex = hasvc.build_hourly_gantt_events_for_window(
        "9 - Saros WPP", datetime.date(2026, 11, 10), datetime.date(2026, 11, 10),
        include_yat_as_downtime=False, min_duration_min=15.0,
    )
    assert set(df_ex["Türbin"]) == {"WTG02", "WTG03"}
    assert df_ex.loc[df_ex["Türbin"] == "WTG03", "Grup"].iloc[0] == "Majör Duruş"
    assert meta_ex["truncated"] is False

    df_in, _ = hasvc.build_hourly_gantt_events_for_window(
        "9 - Saros WPP", datetime.date(2026, 11, 10), datetime.date(2026, 11, 10),
        include_yat_as_downtime=True, min_duration_min=15.0,
    )
    assert "WTG04" in set(df_in["Türbin"])

    # Box Select yardımcısı: points boşken bile box tarih koordinatlarını yakalar; sayısal kategori indeksini 1970 yapmaz
    from views_isletme.components.hourly_ea_gantt import extract_box_selection_range

    s_b, e_b = extract_box_selection_range(
        {"selection": {"points": [], "box": [{"x": ["2026-10-23 14:30:00", "2026-10-23 15:45:00"]}]}}
    )
    assert s_b == pd.Timestamp("2026-10-23 14:30:00")
    assert e_b == pd.Timestamp("2026-10-23 15:45:00")

    s_c, e_c = extract_box_selection_range(
        {"selection": {"points": [{"x": "2026-10"}, {"x": "2026-11"}], "box": [{"x": [-0.2, 1.3]}]}}
    )
    assert s_c == pd.Timestamp("2026-10-01")
    assert e_c == pd.Timestamp("2026-11-01")


def test_low_wind_exemption_preserves_major_and_monthly_kpi_table_math():
    """<5 m/s rutin duruşu muaf tutar ama Majör Duruşu korur; aylık KPI tablosu mutlak/net sapmayı doğru toplar."""
    import datetime
    import pandas as pd
    from calculators.hourly_availability import (
        apply_low_wind_downtime_exemption,
        build_monthly_kpi_summary_table,
    )
    from views_isletme.components.hourly_ea_monthly_table import resolve_dynamic_year_bounds

    df_h = pd.DataFrame(
        [
            # Saat 1: <5 m/s (SCADA=3.2), Majör=4, Diğer=3 -> Diğer 0 olur, Majör 4 korunur -> Gerç=23 (GÖP=23, Fark=0)
            {
                "Timestamp": pd.Timestamp("2026-10-10 10:00:00"),
                "Toplam Türbin": 27,
                "Gerç. Emreamade Türbin": 20.0,
                "Duruşta Türbin Eşdeğeri": 7.0,
                "Majör Duruş Eşdeğeri": 4.0,
                "Diğer Arıza/Bakım Eşdeğeri": 3.0,
                "Gerç. EA (%)": 74.07,
                "GÖP Türbin Sayısı": 23.0,
                "GÖP EA (%)": 85.19,
                "Fark (Gerç. − GÖP Türbin)": -3.0,
                "Fark (EA Puan %)": -11.12,
                "GÖP Rüzgâr (m/s)": 4.0,
            },
            # Saat 2: >=5 m/s (SCADA=7.5), Majör=4, Diğer=2 -> değişmemeli -> Gerç=21 (Fark=-2)
            {
                "Timestamp": pd.Timestamp("2026-10-10 11:00:00"),
                "Toplam Türbin": 27,
                "Gerç. Emreamade Türbin": 21.0,
                "Duruşta Türbin Eşdeğeri": 6.0,
                "Majör Duruş Eşdeğeri": 4.0,
                "Diğer Arıza/Bakım Eşdeğeri": 2.0,
                "Gerç. EA (%)": 77.78,
                "GÖP Türbin Sayısı": 23.0,
                "GÖP EA (%)": 85.19,
                "Fark (Gerç. − GÖP Türbin)": -2.0,
                "Fark (EA Puan %)": -7.41,
                "GÖP Rüzgâr (m/s)": 7.0,
            },
            # Saat 3: Kasım ayı, SCADA yok ama GÖP Rüzgâr=3.8 (<5 m/s) -> yedek çalışır, Gerç=25 (GÖP=23, Fark=+2)
            {
                "Timestamp": pd.Timestamp("2026-11-05 12:00:00"),
                "Toplam Türbin": 27,
                "Gerç. Emreamade Türbin": 22.0,
                "Duruşta Türbin Eşdeğeri": 5.0,
                "Majör Duruş Eşdeğeri": 2.0,
                "Diğer Arıza/Bakım Eşdeğeri": 3.0,
                "Gerç. EA (%)": 81.48,
                "GÖP Türbin Sayısı": 23.0,
                "GÖP EA (%)": 85.19,
                "Fark (Gerç. − GÖP Türbin)": -1.0,
                "Fark (EA Puan %)": -3.71,
                "GÖP Rüzgâr (m/s)": 3.8,
            },
        ]
    )
    df_sw = pd.DataFrame(
        {
            "Timestamp": [pd.Timestamp("2026-10-10 10:00:00"), pd.Timestamp("2026-10-10 11:00:00")],
            "SCADA Ort. Rüzgâr (m/s)": [3.2, 7.5],
        }
    )

    adj, st_w = apply_low_wind_downtime_exemption(df_h, df_sw, total_turbines=27, wind_threshold_ms=5.0)
    assert st_w["low_wind_hours"] == 2
    assert st_w["affected_hours"] == 2
    assert st_w["scada_wind_hours"] == 2
    assert st_w["gop_fallback_hours"] == 1
    assert st_w["missing_wind_hours"] == 0
    assert float(adj.loc[0, "Gerç. Emreamade Türbin"]) == 23.0
    assert float(adj.loc[0, "Fark (Gerç. − GÖP Türbin)"]) == 0.0
    assert float(adj.loc[1, "Gerç. Emreamade Türbin"]) == 21.0
    assert float(adj.loc[2, "Gerç. Emreamade Türbin"]) == 25.0
    assert float(adj.loc[2, "Fark (Gerç. − GÖP Türbin)"]) == 2.0

    # Aylık tablo: Ekim (0 ve -2) + Kasım (+2) + GENEL / ORT.
    tbl = build_monthly_kpi_summary_table(adj)
    assert list(tbl["Ay"]) == ["Ekim 2026", "Kasım 2026", "GENEL / ORT."]
    gen = tbl.iloc[-1]
    assert int(gen["Saat"]) == 3
    # Mutlak sapma = (|0| + |-2| + |+2|) / 3 = 1.33; Net yön = (0 - 2 + 2) / 3 = 0.0
    assert float(gen["Mutlak Türbin Sapması (±)"]) == 1.33
    assert float(gen["Net Yön (Gerç.−GÖP)"]) == 0.0
    assert int(gen["GÖP Altı Saat"]) == 1

    # Dinamik yıl sınırları: gelecek ayları uydurmamalı
    s_y, e_y = resolve_dynamic_year_bounds(
        2026,
        ev_min=datetime.date(2025, 6, 1),
        ev_max=datetime.date(2026, 11, 30),
        df_gop=None,
    )
    assert s_y == datetime.date(2026, 1, 1)
    assert e_y == datetime.date(2026, 11, 30)


def test_build_daily_cutoff_timestamps_1030_and_span_guard():
    """Her gün 10:30 GÖP giriş çizgisi üretir; >62 günlük uzun aralıklarda ekranı boğmamak için atlar."""
    import datetime
    import pandas as pd
    from views_isletme.components.hourly_ea_gantt import build_daily_cutoff_timestamps

    ts_30, skip_30 = build_daily_cutoff_timestamps(datetime.date(2026, 11, 1), datetime.date(2026, 11, 30))
    assert skip_30 is False
    assert len(ts_30) == 30
    assert ts_30[0] == pd.Timestamp("2026-11-01 10:30:00")
    assert ts_30[-1] == pd.Timestamp("2026-11-30 10:30:00")

    ts_long, skip_long = build_daily_cutoff_timestamps(datetime.date(2026, 1, 1), datetime.date(2026, 11, 30))
    assert skip_long is True
    assert ts_long == []





