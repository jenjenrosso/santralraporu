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
