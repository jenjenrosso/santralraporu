# -*- coding: utf-8 -*-
"""
Etiketsiz YAT / Kısıntı Şüphesi Uyarı Sistemi Testleri
======================================================
Kapsam:
  1. Katman A (SCADA PPC Tavanı — Vestas & GE) tespiti
  2. Katman B (Event Log Filo YAT — >=3 türbin & >=20 dk eşzamanlılık; tek türbin gürültüsü elemesi)
  3. Katman A + B birleştirme ('SCADA + Event' etiketi)
  4. Resmi curtailment_intervals eklenince otomatik kapanma
  5. Dismiss + Restore tam turu (izole tmp_path DB üzerinde, data/'ya dokunmadan)
  6. Santral bazlı disk JSON önbellek mtime/size izolasyonu
  7. UI ön-doldurma penceresi (max 1 saat kırpması) ve sözleşme kontrolleri
"""
from __future__ import annotations

import datetime
from pathlib import Path

import pandas as pd
import pytest

from repositories.curtailment_alert_repo import (
    dismiss_curtailment_alert,
    list_dismissed_curtailment_alerts,
    make_curtailment_alert_key,
    restore_curtailment_alert,
)
from services.curtailment_alert_service import (
    _try_load_disk_cache,
    _try_save_disk_cache,
    detect_event_curtailment_candidates_from_df,
    detect_scada_curtailment_candidates_from_df,
    filter_candidates_against_official_and_dismissed,
    merge_candidate_layers,
)
from views_isletme.components.talimat_alert_banner import _compute_hourly_prefill_window


def test_layer_a_scada_ppc_cap_detection():
    """6 türbinli Vestas sahada tüm türbinler 500 kW tavanına çakılınca Katman A yakalamalı."""
    ts_list = pd.date_range("2026-06-10 12:00:00", periods=4, freq="10min")
    rows = []
    plant_meta = {}
    for i in range(1, 7):
        t = f"WTG{i:02d}"
        plant_meta[t] = {"capacity_kw": 3450.0}
        for ts in ts_list:
            rows.append(
                {
                    "PCTimeStamp": ts,
                    "Turbine": t,
                    "ActivePower_kW": 495.0,
                    "ActivePowerLimit_kW": 500.0,
                    "Grid Production Power InternalDerateState": 18.0,
                    "Grid Production Power InternalDerateTime": 0.0,
                }
            )
    df_sc = pd.DataFrame(rows)
    cands = detect_scada_curtailment_candidates_from_df(df_sc, "7 - Koru WPP", plant_meta=plant_meta)
    assert len(cands) == 1
    assert cands[0]["source_type"] == "SCADA PPC Tavanı"
    assert pd.Timestamp(cands[0]["start_dt"]) == pd.Timestamp("2026-06-10 12:00:00")
    assert pd.Timestamp(cands[0]["end_dt"]) == pd.Timestamp("2026-06-10 12:40:00")


def test_layer_b_event_fleet_yat_and_single_turbine_noise_filter():
    """
    10 türbinli sahada:
      - 4 türbin eşzamanlı 45 dk TEİAŞ YAT duruşu -> Katman B yakalar (>=3 & >=20 dk)
      - 1 türbin tekil 2 saatlik YAT -> elenir (tek türbin gürültüsü)
      - 4 türbin 5 dk kısa geçiş -> elenir (< 20 dk)
    """
    ev_rows = []
    # 4 türbin eşzamanlı 45 dk YAT
    for i in range(1, 5):
        ev_rows.append(
            {
                "Turbine": f"WTG{i:02d}",
                "Category": "Demand / Harici Kısıtlama (TEİAŞ/YAT)",
                "Event": "EVENT_965",
                "Event text": "Demand to stop by an external device",
                "Time from": "2026-08-10 14:00:00",
                "Time to": "2026-08-10 14:45:00",
            }
        )
    # Tek türbin gürültüsü (2 saat)
    ev_rows.append(
        {
            "Turbine": "WTG09",
            "Category": "Demand / Harici Kısıtlama (TEİAŞ/YAT)",
            "Event": "EVENT_965",
            "Event text": "Demand to stop by an external device",
            "Time from": "2026-08-11 08:00:00",
            "Time to": "2026-08-11 10:00:00",
        }
    )
    # Kısa 5 dk geçiş (4 türbin ama sadece 1 slot)
    for i in range(1, 5):
        ev_rows.append(
            {
                "Turbine": f"WTG{i:02d}",
                "Category": "Demand / Harici Kısıtlama (TEİAŞ/YAT)",
                "Event": "EVENT_965",
                "Event text": "Demand to stop by an external device",
                "Time from": "2026-08-12 11:02:00",
                "Time to": "2026-08-12 11:07:00",
            }
        )
    df_ev = pd.DataFrame(ev_rows)
    cands = detect_event_curtailment_candidates_from_df(df_ev, "10 - Pelit WPP", fleet_turbine_count=10, min_year=2026)
    assert len(cands) == 1
    assert cands[0]["source_type"] == "Event Log (Filo YAT)"
    assert pd.Timestamp(cands[0]["start_dt"]) == pd.Timestamp("2026-08-10 14:00:00")
    assert pd.Timestamp(cands[0]["end_dt"]) == pd.Timestamp("2026-08-10 14:50:00")


def test_auto_close_by_official_and_dismiss_restore_lifecycle(tmp_path):
    """Resmi kayıt eklenince otomatik kapanmalı; dismiss/restore SQLite'ta tam döngü çalışmalı."""
    db_file = str(tmp_path / "curt_alerts.db")
    sc_c = [
        {
            "plant_id": "7 - Koru WPP",
            "start_dt": pd.Timestamp("2026-09-01 10:00:00"),
            "end_dt": pd.Timestamp("2026-09-01 12:00:00"),
            "source_type": "SCADA PPC Tavanı",
            "affected_ratio": 0.85,
            "note": "PPC cap",
        }
    ]
    ev_c = [
        {
            "plant_id": "7 - Koru WPP",
            "start_dt": pd.Timestamp("2026-09-01 10:30:00"),
            "end_dt": pd.Timestamp("2026-09-01 12:30:00"),
            "source_type": "Event Log (Filo YAT)",
            "affected_ratio": 0.90,
            "note": "Event YAT",
        },
        {
            "plant_id": "7 - Koru WPP",
            "start_dt": pd.Timestamp("2026-09-05 15:00:00"),
            "end_dt": pd.Timestamp("2026-09-05 16:00:00"),
            "source_type": "Event Log (Filo YAT)",
            "affected_ratio": 0.75,
            "note": "Event YAT 2",
        },
    ]
    merged = merge_candidate_layers(sc_c, ev_c, "7 - Koru WPP")
    assert len(merged) == 2
    assert merged.iloc[0]["source_type"] == "SCADA + Event"

    # 1. Resmi kayıt ilk aralığı kapatmalı, ikinci kalmalı
    official_df = pd.DataFrame(
        [
            {
                "sheet_name": "Koru",
                "start_dt": pd.Timestamp("2026-09-01 10:00:00"),
                "end_dt": pd.Timestamp("2026-09-01 11:00:00"),
            }
        ]
    )
    out1 = filter_candidates_against_official_and_dismissed(merged, official_df, pd.DataFrame())
    assert len(out1) == 1
    assert pd.Timestamp(out1.iloc[0]["start_dt"]) == pd.Timestamp("2026-09-05 15:00:00")

    # 2. Kalan aralık dismiss edilince kaybolmalı, restore edilince geri gelmeli
    akey = dismiss_curtailment_alert(
        plant_id="7 - Koru WPP",
        start_ts="2026-09-05 15:00:00",
        end_ts="2026-09-05 16:00:00",
        source_type="Event Log (Filo YAT)",
        dismissed_by="tester",
        reason="Yanlış pozitif",
        db_path=db_file,
    )
    assert akey == make_curtailment_alert_key("7 - Koru WPP", "2026-09-05 15:00:00", "2026-09-05 16:00:00")
    dis_df = list_dismissed_curtailment_alerts("7 - Koru WPP", db_path=db_file)
    assert len(dis_df) == 1

    out2 = filter_candidates_against_official_and_dismissed(merged, official_df, dis_df)
    assert out2.empty

    assert restore_curtailment_alert(akey, db_path=db_file) is True
    dis_after = list_dismissed_curtailment_alerts("7 - Koru WPP", db_path=db_file)
    assert dis_after.empty
    out3 = filter_candidates_against_official_and_dismissed(merged, official_df, dis_after)
    assert len(out3) == 1


def test_disk_cache_mtime_isolation(tmp_path):
    """Disk JSON önbelleği imza eşleşince dönmeli, mtime/size değişince bayatlamalı."""
    cdir = str(tmp_path / "cache")
    df_c = merge_candidate_layers(
        [
            {
                "plant_id": "9 - Saros WPP",
                "start_dt": pd.Timestamp("2026-10-01 08:00:00"),
                "end_dt": pd.Timestamp("2026-10-01 09:00:00"),
                "source_type": "SCADA PPC Tavanı",
                "affected_ratio": 0.8,
                "note": "Test",
            }
        ],
        [],
        "9 - Saros WPP",
    )
    _try_save_disk_cache("9 - Saros WPP", 2026, (100, 200), (300, 400), df_c, cache_dir=cdir)

    hit = _try_load_disk_cache("9 - Saros WPP", 2026, (100, 200), (300, 400), cache_dir=cdir)
    assert hit is not None and len(hit) == 1

    # mtime değişti -> cache miss (None)
    miss = _try_load_disk_cache("9 - Saros WPP", 2026, (101, 200), (300, 400), cache_dir=cdir)
    assert miss is None


def test_prefill_window_and_ui_wiring_contract():
    """Uzun aralık ilk 1 saatlik dilime kırpılmalı ve Talimat sayfası uyarı bileşenini çağırmalı."""
    d_val, t_b, t_e, clipped = _compute_hourly_prefill_window(
        pd.Timestamp("2026-08-10 14:20:00"),
        pd.Timestamp("2026-08-10 17:10:00"),
    )
    assert d_val == datetime.date(2026, 8, 10)
    assert t_b == datetime.time(14, 0)
    assert t_e == datetime.time(15, 0)
    assert clipped is True

    src = Path("views_isletme/7_Talimat_Girisleri.py").read_text(encoding="utf-8")
    assert "render_curtailment_alert_banner(" in src


def test_ge_external_limit_candidates_catches_light_yat_and_avoids_false_scada_event_label():
    """GE External Power Limit <%97 düşüşü hafif YAT/Ticaret kısıntısını yakalamalı; merge'de sahte SCADA+Event basmamalı."""
    from services.curtailment_alert_service import (
        detect_ge_external_limit_candidates_from_df,
        merge_candidate_layers,
    )

    ts_list = pd.date_range("2026-11-18 10:00", periods=10, freq="10min")
    rows = []
    for idx, ts in enumerate(ts_list):
        is_curt = 3 <= idx <= 6  # 40 dk hafif YAT (~5.200 kW/türbin, normal 6.636 kW)
        for ti in range(1, 6):
            rows.append(
                {
                    "PCTimeStamp": ts,
                    "Turbine": f"WTG0{ti}",
                    "ActivePower_kW": 4100.0,
                    "External Power Limit": 5200.0 if is_curt else 6636.0,
                }
            )
    df_sc = pd.DataFrame(rows)
    ge_cands = detect_ge_external_limit_candidates_from_df(df_sc, "9 - Saros WPP")
    assert len(ge_cands) == 1
    assert ge_cands[0]["start_dt"] == pd.Timestamp("2026-11-18 10:30:00")
    assert ge_cands[0]["end_dt"] == pd.Timestamp("2026-11-18 11:10:00")
    assert ge_cands[0]["source_type"] == "GE Harici PPC Limiti"

    # İki SCADA katmanı birleştiğinde source_type 'SCADA + Event' olmamalı
    sc_other = [
        {
            "plant_id": "9 - Saros WPP",
            "start_dt": pd.Timestamp("2026-11-18 10:40:00"),
            "end_dt": pd.Timestamp("2026-11-18 11:00:00"),
            "duration_hours": 0.33,
            "source_type": "SCADA PPC Tavanı",
            "affected_ratio": 0.8,
            "note": "SCADA PPC limiti etkin",
        }
    ]
    merged = merge_candidate_layers(sc_other + ge_cands, [], "9 - Saros WPP")
    assert len(merged) == 1
    assert merged.loc[0, "source_type"] == "SCADA PPC Tavanı"
