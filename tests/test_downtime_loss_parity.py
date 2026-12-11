# -*- coding: utf-8 -*-
"""Arıza & Duruş Analizi ↔ Yönetici Özeti kayıp/kapsam tutarlılığı testleri."""
import datetime
import os

import pandas as pd
import pytest

from domain.enums import is_yat_dispatch_event_mask, split_utility_and_yat_categories
from loaders.event_processor import filter_and_clip_event_data, get_or_load_daily_summary
from services.kpi_engine import (
    classify_external_grid_events,
    compute_plant_kpis,
    filter_external_grid_events,
)


def test_classify_and_filter_external_grid_events():
    """YAT/RCS talimatları ayrıştırılırken, Utility altındaki gerçek şebeke/gerilim arızaları duruşta kalır."""
    df = pd.DataFrame({
        "Turbine": ["WTG01", "WTG01", "WTG02", "WTG03", "WTG04", "WTG05", "WTG06"],
        "Category": [
            "Manufacturer",
            "Utility",
            "Utility",
            "Utility",
            "Majör Komponent Hasarı",
            "Demand / Harici Kısıtlama (TEİAŞ/YAT)",
            "TEİAŞ Kaynaklı Duruşlar (YAT Talimatı)",
        ],
        "Event text": [
            "Yaw brake error",
            "Pause over RCS C=   1 (Utility)",
            "Grid volt above stop lim  125%",
            "Remote Pow=0,Reactive possible",
            "Şanzıman Değişimi",
            "Demand to stop by an external device Preprocessed",
            "FCIF WTG ExternalCutOut",
        ],
        "Duration (Min)": [120.0, 60.0, 90.0, 120.0, 300.0, 180.0, 60.0],
        "Calculated Lost kWh (Selected)": [2000.0, 1000.0, 1200.0, 2500.0, 5000.0, 3000.0, 1500.0],
    })

    mask = classify_external_grid_events(df)
    assert mask.tolist() == [False, True, False, True, False, True, True]
    assert is_yat_dispatch_event_mask(df).tolist() == mask.tolist()

    # Pasta grafiği kırılımında Utility ile YAT/RCS ayrı dilimler olmalı
    pie_cats = split_utility_and_yat_categories(df).tolist()
    assert pie_cats == [
        "Manufacturer",
        "YAT / RCS (Talimat)",
        "Utility",
        "YAT / RCS (Talimat)",
        "Majör Komponent Hasarı",
        "Demand / Harici Kısıtlama (TEİAŞ/YAT)",
        "TEİAŞ Kaynaklı Duruşlar (YAT Talimatı)",
    ]

    # Varsayılan: yalnızca YAT/RCS hariç; Utility (Grid volt) duruşta kalır
    df_faults, stats = filter_external_grid_events(df, include_external_grid=False)
    assert len(df_faults) == 3
    assert set(df_faults["Category"]) == {"Manufacturer", "Utility", "Majör Komponent Hasarı"}
    assert stats["grid_count"] == 4
    assert stats["grid_hours"] == 7.0
    assert stats["grid_loss_mwh"] == 8.0

    # Açık: YAT/RCS dahil
    df_all, stats_all = filter_external_grid_events(df, include_external_grid=True)
    assert len(df_all) == 7
    assert stats_all["grid_count"] == 4


def test_filter_and_clip_event_data_no_double_scaling():
    """Pencere sınırını aşan olayda (Selected kolonu yokken) çift kırpma (d/o)^2 yapılmamalı."""
    df_no_sel = pd.DataFrame({
        "Turbine": ["WTG01"],
        "Time from": [pd.Timestamp("2025-12-31 12:00:00")],
        "Time to": [pd.Timestamp("2026-01-01 12:00:00")],
        "Category": ["Manufacturer"],
        "Calculated Lost kWh (IEC)": [2400.0],
        "Calculated Lost kWh (Standart)": [2000.0],
    })
    clipped = filter_and_clip_event_data(
        df_no_sel,
        datetime.date(2026, 1, 1),
        datetime.date(2026, 1, 31),
        df_scada=None,
        use_density=True,
    )
    assert len(clipped) == 1
    assert abs(float(clipped.loc[0, "Duration (Min)"]) - 720.0) < 0.01
    # Tam yarısı pencere içinde -> 2400 * 0.5 = 1200.0 (600.0 değil!)
    assert abs(float(clipped.loc[0, "Calculated Lost kWh (IEC)"]) - 1200.0) < 0.2
    assert abs(float(clipped.loc[0, "Calculated Lost kWh (Selected)"]) - 1200.0) < 0.2


def test_filter_and_clip_event_data_with_existing_selected():
    """Selected kolonu önceden varsa da tek sefer doğrusal orantılanmalı."""
    df_with_sel = pd.DataFrame({
        "Turbine": ["WTG01"],
        "Time from": [pd.Timestamp("2025-12-31 18:00:00")],
        "Time to": [pd.Timestamp("2026-01-01 18:00:00")],
        "Category": ["Manufacturer"],
        "Calculated Lost kWh (IEC)": [4000.0],
        "Calculated Lost kWh (Selected)": [4000.0],
    })
    clipped = filter_and_clip_event_data(
        df_with_sel,
        datetime.date(2026, 1, 1),
        datetime.date(2026, 1, 31),
        df_scada=None,
        use_density=True,
    )
    # 18/24 = 0.75 -> 4000 * 0.75 = 3000.0
    assert abs(float(clipped.loc[0, "Calculated Lost kWh (Selected)"]) - 3000.0) < 0.2


def test_bandirma_2026_ssot_major_plus_routine_equals_down_loss():
    """Bandırma 2026 günlük özetinde Majör + Rutin = Toplam Arıza Kaybı (Down_Loss_MWh_IEC)."""
    from config.data_paths import oku_daily
    if not os.path.exists(str(oku_daily("2 - Bandirma WPP"))):
        pytest.skip("Bandirma daily_summary mevcut değil")
    df_daily = get_or_load_daily_summary("2 - Bandirma WPP")
    dates = pd.to_datetime(df_daily["Date"], errors="coerce").dt.date
    sub = df_daily[(dates >= datetime.date(2026, 1, 1)) & (dates <= datetime.date(2026, 12, 2))]
    if sub.empty:
        pytest.skip("Bandirma 2026 aralığı boş")
    k = compute_plant_kpis("2 - Bandirma WPP", sub, use_density=True)
    assert k["down_loss_mwh"] > 0
    assert k["external_grid_hours"] > 0
    assert abs((k["major_down_loss_mwh"] + k["routine_down_loss_mwh"] + k["micro_down_loss_mwh"]) - k["down_loss_mwh"]) < 0.1


def test_kadem1_owner_rcs_ve_remote_pow_true():
    """Kademe 1a (daraltılmış): Owner + `remote pow=0` veya metinde `utility`
    geçen RCS True; tekil türbin RCS durdurmaları False (regresyon kilidi)."""
    from domain.enums import YAT_EXPLICIT_CATEGORIES
    assert "TEİAŞ Kaynaklı Duruşlar" in YAT_EXPLICIT_CATEGORIES
    df = pd.DataFrame({
        "Turbine": ["WTG01"] * 5,
        "Category": ["Owner"] * 5,
        "Event text": [
            "Pause over RCS 13 (Remote pause by Owner)",
            "Pause over RCS  2 (Owner)",
            "Pause over RCS __",
            "Pause over RCS  1 (Utility)",
            "Remote Pow=0,Reactive possible",
        ],
    })
    assert is_yat_dispatch_event_mask(df).tolist() == [False, False, False, True, True]
    assert split_utility_and_yat_categories(df).tolist() == [
        "Owner",
        "Owner",
        "Owner",
        "YAT / RCS (Talimat)",
        "YAT / RCS (Talimat)",
    ]


def test_kadem1_fcif_external_cutout_bakim_haric_true():
    """Kademe 1b: FCIF ExternalCutOut bakım/majör dışı kategorilerde True."""
    df = pd.DataFrame({
        "Turbine": ["WTG01", "WTG02", "WTG03"],
        "Category": [
            "TEİAŞ Kaynaklı Duruşlar",
            "Diğer Türbin Duruşları",
            "Planlı Bakım (Şalt-OG)",
        ],
        "Event text": ["FCIF WTG ExternalCutOut"] * 3,
    })
    assert is_yat_dispatch_event_mask(df).tolist() == [True, True, False]
    assert split_utility_and_yat_categories(df).tolist() == [
        "TEİAŞ Kaynaklı Duruşlar",
        "YAT / RCS (Talimat)",
        "Planlı Bakım (Şalt-OG)",
    ]


def test_kadem1_state_frekans_true_opc_false():
    """Kademe 1c: State + frekans regülatörü True; `Stop by OPC` False
    (kuş göçü OPC durdurmaları yanlışlıkla YAT sayılmamalı — regresyon kilidi)."""
    df = pd.DataFrame({
        "Turbine": ["WTG01", "WTG02"],
        "Category": ["State", "State"],
        "Event text": ["Stop due to Active-Frequency Regulator", "Stop by OPC"],
    })
    assert is_yat_dispatch_event_mask(df).tolist() == [True, False]
    assert split_utility_and_yat_categories(df).tolist() == ["YAT / RCS (Talimat)", "State"]


def test_kadem1_koruma_kadem2_ve_arizalar_false():
    """Kademe 2 ve gerçek arızalar False kalmalı (Arıza/Duruş)."""
    df = pd.DataFrame({
        "Turbine": ["WTG%02d" % (i + 1) for i in range(9)],
        "Category": [
            "Manufacturer",
            "Planlı Bakım (Şalt-OG)",
            "Utility",
            "Owner",
            "Manuel Duruş (HMI Manual Stop)",
            "State",
            "State",
            "Manufacturer",
            "Şalt Sahası / Nakil Hattı Kaynaklı Duruşlar",
        ],
        "Event text": [
            "Pause over RCS 14 (Remote pause by Manufacturer)",
            "FCIF WTG ExternalCutOut",
            "Grid volt above stop lim  125%",
            "New SERVICE state: 0,    0",
            "HMI WTG Manual Stop",
            "Stop by operator",
            "Windturbine STOP",
            "Pause",
            "Remote stop - Owner",
        ],
    })
    assert is_yat_dispatch_event_mask(df).tolist() == [False] * 9
    assert split_utility_and_yat_categories(df).tolist() == df["Category"].tolist()


def test_cache_dep_paths_curtailment_intervals_parquet_izler():
    """İşletme YAT girişi <-> önbellek bağı: dep_paths gerçek dosyayı izlemeli."""
    import inspect
    import os
    from config.data_paths import oku_ortak
    from loaders import daily_summary_builder as b
    from domain.enums import is_yat_dispatch_event_mask as _yat_fn

    assert os.path.exists(str(oku_ortak("curtailment_intervals.parquet")))
    for _fn in (b.is_daily_summary_cache_fresh, b.get_or_load_daily_summary):
        _src = inspect.getsource(_fn)
        assert "curtailment_intervals.parquet" in _src
        assert 'oku_ortak("curtailment.parquet")' not in _src
    assert _yat_fn in b._ppc_provenance_deps()


def test_bandirma_jan_2025_scada_less_uses_event_open_meteo_and_event_availability():
    """SCADA verisi olmayan dönemde (sentetik 0 SCADA satırı) Majör + Arıza ve Availability sıfır/0.02 görünmemeli."""
    df_empty_daily = pd.DataFrame([
        {
            "Date": datetime.date(2025, 1, d),
            "Turbine": t,
            "Prod_Clip_MWh": 0.0,
            "Prod_MWh": 0.0,
            "Theo_MWh_IEC": 0.0,
            "Theo_MWh": 0.0,
            "Down_Loss_MWh_IEC": 0.0,
            "Down_Loss_MWh": 0.0,
            "Down_Hours": 0.0,
            "Run_Hours": 0.0,
            "External_Grid_Hours": 0.0,
        }
        for d in range(1, 32)
        for t in ["WTG01", "WTG02", "WTG03", "WTG04"]
    ])
    k = compute_plant_kpis("2 - Bandirma WPP", df_empty_daily, use_density=True)
    assert k["loss_source"] == "event_open_meteo"
    assert k["availability_source"] == "event_log"
    assert 0.0 < k["availability_pct"] <= 100.0
    # Enerji bilançosu uyarısı SCADA olmayan Open-Meteo döneminde tetiklenmemeli
    codes = {i.get("code") for i in k.get("sanity_issues", [])}
    assert "ENERGY_BALANCE_OPEN" not in codes
