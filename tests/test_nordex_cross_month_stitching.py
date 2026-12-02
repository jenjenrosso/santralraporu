"""Nordex ay siniri (open_at_start / open_at_end) ve Cross-Month Stitching testleri (4 Karar)."""
import pandas as pd

from processing.downtime.engines.nordex import process_nordex_downtimes
from processing.downtime.upsert import (
    _filter_already_stitched_boundary_rows,
    _stitch_cross_month_events,
)


def _raw(rows):
    return pd.DataFrame(rows, columns=["index", "date", "name", "message", "status"])


def test_boundary_tagging_start_and_end_clipped():
    # Ayin 1'inden baslayan dosyada FM0 ON -> 01.03 00:00; ay ortasi biten dosyada max_ts'e kadar kapanir
    df_raw = _raw([
        ("WTG01", pd.Timestamp("2026-03-01 04:00:00"), "FM0", "WTG System ok", "ON"),
        ("WTG01", pd.Timestamp("2026-03-20 08:00:00"), "FE300", "MCV CirBreaker Open", "ON"),
        ("WTG01", pd.Timestamp("2026-03-20 08:00:01"), "FM0", "WTG System ok", "OFF"),
        ("WTG01", pd.Timestamp("2026-03-23 14:30:00"), "FE8", "Heartbeat", "ON"),
    ])
    df_out, _ = process_nordex_downtimes(df_raw)
    assert len(df_out) == 2

    first, last = df_out.iloc[0], df_out.iloc[1]
    assert bool(first["open_at_start"]) is True
    assert bool(first["open_at_end"]) is False
    assert first["Time from"] == pd.Timestamp("2026-03-01 00:00:00")
    assert first["Time to"] == pd.Timestamp("2026-03-01 04:00:00")

    assert bool(last["open_at_start"]) is False
    assert bool(last["open_at_end"]) is True
    assert last["Event"] == "FE300"
    assert last["Time to"] == pd.Timestamp("2026-03-23 14:30:00")


def test_mid_month_start_does_not_fabricate_day1():
    # 31.05 12:02'den baslayan dosyada 01.05 00:00 uretilmez, min_ts kullanilir
    df_raw = _raw([
        ("WTG11", pd.Timestamp("2026-05-31 12:02:00"), "FE8", "Heartbeat", "ON"),
        ("WTG11", pd.Timestamp("2026-06-18 11:57:00"), "FM0", "WTG System ok", "ON"),
    ])
    df_out, _ = process_nordex_downtimes(df_raw)
    assert len(df_out) == 1
    assert df_out.iloc[0]["Time from"] == pd.Timestamp("2026-05-31 12:02:00")
    assert df_out.iloc[0]["Time to"] == pd.Timestamp("2026-06-18 11:57:00")


def test_reverse_order_upload_stitches_and_inherits_root_cause():
    # 1) Once Mart yuklendi (01.03'ten baslayan dosyada FM0 ON @ 15.03)
    df_mar, _ = process_nordex_downtimes(_raw([
        ("WTG01", pd.Timestamp("2026-03-01 01:00:00"), "FE8", "Heartbeat", "ON"),
        ("WTG01", pd.Timestamp("2026-03-15 10:00:00"), "FM0", "WTG System ok", "ON"),
    ]))
    # 2) Sonra Subat yuklendi (10.02 FE300 + son alarm 28.02 22:15 -> tamamlanmis ay sonu 28.02 23:59:59'a kapanir)
    df_feb, _ = process_nordex_downtimes(_raw([
        ("WTG01", pd.Timestamp("2026-02-10 08:00:00"), "FE300", "MCV CirBreaker Open", "ON"),
        ("WTG01", pd.Timestamp("2026-02-10 08:00:01"), "FM0", "WTG System ok", "OFF"),
        ("WTG01", pd.Timestamp("2026-02-28 22:15:00"), "FE8", "Heartbeat", "ON"),
    ]))

    combined = pd.concat([df_mar, df_feb], ignore_index=True)
    stitched = _stitch_cross_month_events(combined, max_gap_seconds=60.0)
    assert len(stitched) == 1
    ev = stitched.iloc[0]
    assert ev["Time from"] == pd.Timestamp("2026-02-10 08:00:00")
    assert ev["Time to"] == pd.Timestamp("2026-03-15 10:00:00")
    # Karar 2: Kok neden Subat'taki FE300'den miras alinir.
    assert ev["Event"] == "FE300"
    assert bool(ev["open_at_end"]) is False

    # 3) Karar 1: Birlesmis olay DB'deyken sadece Mart tekrar yuklenirse cift sayilmaz!
    df_ins_clean = _filter_already_stitched_boundary_rows(stitched, df_mar, tol_sec=60.0)
    assert df_ins_clean.empty


def test_gap_over_60s_not_stitched():
    df_mar, _ = process_nordex_downtimes(_raw([
        ("WTG01", pd.Timestamp("2026-03-15 10:00:00"), "FM0", "WTG System ok", "ON"),
    ]))
    df_feb, _ = process_nordex_downtimes(_raw([
        ("WTG01", pd.Timestamp("2026-02-10 08:00:00"), "FE300", "MCV CirBreaker Open", "ON"),
        ("WTG01", pd.Timestamp("2026-02-10 08:00:01"), "FM0", "WTG System ok", "OFF"),
        ("WTG01", pd.Timestamp("2026-02-28 18:00:00"), "FE8", "Heartbeat", "ON"),
    ]))
    # 6 saatlik bosluk (> 60 sn) -> Karar 4 geregi birlestirilmez.
    stitched = _stitch_cross_month_events(pd.concat([df_mar, df_feb], ignore_index=True), max_gap_seconds=60.0)
    assert len(stitched) == 2
