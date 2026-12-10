"""OEM Durus Ellecleme + Scoped Upsert sinir-durumu ve NaT korumalari.

Kapsam: upsert NaT zombi temizligi + 3-aylik orta kopru tekillestirme (a, b),
Nordex tam-donem 0-FM0 korumasi + durust uyari + acik rapor penceresi (c, d, e, f, h),
GE report_end=None max_ts fallback (g). data/'ya yazilmaz.
"""
import pandas as pd

from processing.downtime.engines.nordex import process_nordex_downtimes
from processing.downtime.engines.ge import process_ge_state_machine
from processing.downtime.upsert import (
    _compute_overlap_mask,
    _filter_already_stitched_boundary_rows,
    apply_scoped_upsert,
)


def _nraw(rows):
    return pd.DataFrame(rows, columns=["index", "date", "name", "message", "status"])


def _evrow(turb, start, end, open_start=False, open_end=False, event="FE300", cat="X"):
    return {
        "Turbine": turb,
        "Time from": start,
        "Time to": end,
        "open_at_start": open_start,
        "open_at_end": open_end,
        "Event": event,
        "Category": cat,
        "Event text": "t",
        "Duration": "00:00:00",
        "Lost kWh": 0.0,
    }


def test_upsert_purges_zombie_nat_rows_inside_window():
    old = pd.DataFrame([
        _evrow("WTG11", None, "2026-06-18 11:57:16"),
        _evrow("WTG10", "2026-11-02 11:30:14", None),
        _evrow("WTG99", "2026-06-10 00:00:00", "2026-06-10 06:00:00"),
        _evrow("WTG11", "2025-01-05 00:00:00", "2025-01-05 06:00:00"),
    ])
    new = pd.DataFrame([
        _evrow("WTG11", "2026-06-01 00:00:00", "2026-06-18 11:57:16", open_start=True),
        _evrow("WTG10", "2026-11-02 11:30:14", "2026-11-20 00:00:00", open_end=True),
    ])
    merged, summary = apply_scoped_upsert(
        "10 - Pelit WPP", new, "Nordex", "1.1.0", "sha-test",
        existing_df=old, save_to_disk=False,
    )
    left = merged[merged["Turbine"].isin(["WTG10", "WTG11"])]
    assert not left["Time from"].isna().any()
    assert not left["Time to"].isna().any()
    assert (merged["Turbine"] == "WTG99").sum() == 1
    assert ((merged["Turbine"] == "WTG11") & (merged["Time from"] == "2025-01-05 00:00:00")).sum() == 1
    assert summary["delete_count"] == 2


def test_upsert_3month_stitch_and_middle_month_reupload_no_duplicate():
    may = pd.DataFrame([_evrow("WTG01", "2026-05-10 10:00:00", "2026-05-31 23:59:00", open_end=True)])
    jun = pd.DataFrame([_evrow("WTG01", "2026-06-01 00:00:00", "2026-06-30 23:59:00", open_start=True, open_end=True)])
    jul = pd.DataFrame([_evrow("WTG01", "2026-07-01 00:00:00", "2026-07-10 10:00:00", open_start=True)])
    from processing.downtime.upsert import _stitch_cross_month_events

    stitched = _stitch_cross_month_events(
        pd.concat([may, jun, jul], ignore_index=True), max_gap_seconds=60.0
    )
    assert len(stitched) == 1
    assert pd.Timestamp(stitched.iloc[0]["Time from"]) == pd.Timestamp("2026-05-10 10:00:00")
    assert pd.Timestamp(stitched.iloc[0]["Time to"]) == pd.Timestamp("2026-07-10 10:00:00")
    redone = _filter_already_stitched_boundary_rows(stitched, jun)
    assert redone.empty


def test_nordex_full_period_outage_zero_fm0_with_fe_alarms():
    df_raw = _nraw([
        ("WTG01", pd.Timestamp("2026-06-01 00:00:00"), "FM0", "WTG System ok", "OFF"),
        ("WTG01", pd.Timestamp("2026-06-01 12:00:00"), "FM0", "WTG System ok", "ON"),
        ("WTG11", pd.Timestamp("2026-06-10 08:00:00"), "FE300", "MCV CirBreaker Open", "ON"),
        ("WTG11", pd.Timestamp("2026-06-11 09:00:00"), "FE6", "HMI WTG Manual Stop", "ON"),
    ])
    out, audit = process_nordex_downtimes(
        df_raw,
        report_start=pd.Timestamp("2026-06-01 00:00:00"),
        report_end=pd.Timestamp("2026-06-30 23:59:59"),
    )
    w11 = out[out["Turbine"] == "WTG11"]
    assert len(w11) == 1
    r = w11.iloc[0]
    assert r["Time from"] == pd.Timestamp("2026-06-01 00:00:00")
    assert r["Time to"] == pd.Timestamp("2026-06-30 23:59:59")
    assert bool(r["open_at_start"]) is True
    assert bool(r["open_at_end"]) is True
    assert r["Event"] == "FE300"
    assert "WTG11" in (audit.get("full_period_outage_turbines") or [])
    assert len(out[out["Turbine"] == "WTG01"]) == 1


def test_nordex_single_turbine_late_start_warns_truthfully():
    import io

    from processing.downtime.engines.nordex import NordexEngine

    csv_text = (
        "index;date;name;message;status\n"
        "T11;12.06.2026 09:55;FE300;MCV CirBreaker Open;ON\n"
        "T11;18.06.2026 11:57;FM0;WTG System ok;ON\n"
    )
    res = NordexEngine().run({"alarm_log": [("T11.csv", csv_text.encode("utf-8"))]}, plant_name=None)
    ev = res.df_events
    assert len(ev) == 1
    assert bool(ev.iloc[0]["open_at_start"]) is True
    assert ev.iloc[0]["Time from"] == pd.Timestamp("2026-06-12 09:55:00")
    joined = " | ".join(res.quality_warnings or [])
    assert "ay başından (00:00)" not in joined
    assert "12.06.2026 09:55" in joined
    assert "kırpılmış olabilir" in joined


def test_nordex_explicit_report_window_overrides_late_min_ts():
    df_raw = _nraw([
        ("WTG11", pd.Timestamp("2026-06-12 09:55:00"), "FE300", "MCV CirBreaker Open", "ON"),
        ("WTG11", pd.Timestamp("2026-06-18 11:57:16"), "FM0", "WTG System ok", "ON"),
    ])
    out, _ = process_nordex_downtimes(
        df_raw,
        report_start=pd.Timestamp("2026-06-01 00:00:00"),
        report_end=pd.Timestamp("2026-06-30 23:59:59"),
    )
    assert len(out) == 1
    r = out.iloc[0]
    assert r["Time from"] == pd.Timestamp("2026-06-01 00:00:00")
    assert r["Time to"] == pd.Timestamp("2026-06-18 11:57:16")
    assert r["Duration"] == "419:57:16"
    assert bool(r["open_at_start"]) is True


def test_nordex_healthy_turbine_starting_with_fm0_off_does_not_fabricate_open_at_start():
    df_raw = _nraw([
        ("WTG01", pd.Timestamp("2026-06-12 09:55:00"), "FM0", "WTG System ok", "OFF"),
        ("WTG01", pd.Timestamp("2026-06-13 09:55:00"), "FM0", "WTG System ok", "ON"),
    ])
    out, _ = process_nordex_downtimes(df_raw)
    assert len(out) == 1
    assert bool(out.iloc[0]["open_at_start"]) is False
    assert out.iloc[0]["Time from"] == pd.Timestamp("2026-06-12 09:55:00")


def test_nordex_manual_stop_only_does_not_fabricate_full_period():
    df_raw = _nraw([
        ("WTG01", pd.Timestamp("2026-06-01 00:00:00"), "FM0", "WTG System ok", "OFF"),
        ("WTG01", pd.Timestamp("2026-06-01 12:00:00"), "FM0", "WTG System ok", "ON"),
        ("WTG09", pd.Timestamp("2026-06-10 08:00:00"), "FE6", "HMI WTG Manual Stop", "ON"),
        ("WTG09", pd.Timestamp("2026-06-12 08:00:00"), "FE6", "HMI WTG Manual Stop", "ON"),
    ])
    out, audit = process_nordex_downtimes(
        df_raw,
        report_start=pd.Timestamp("2026-06-01 00:00:00"),
        report_end=pd.Timestamp("2026-06-30 23:59:59"),
    )
    assert out[out["Turbine"] == "WTG09"].empty
    assert (audit.get("full_period_outage_turbines") or []) == []


def test_ge_state_machine_unclosed_fault_without_report_end_uses_max_ts_not_nat():
    df_raw = pd.DataFrame([{
        "System": "WTG01",
        "Timestamp": pd.Timestamp("2026-11-02 11:30:14"),
        "Status": "ON",
        "Name": "ALM_X",
        "Event Type": "Fault",
        "Description": "Test fault",
    }])
    out, clipped, _maj = process_ge_state_machine(
        df_raw, report_start=None, report_end=None, merge_gap_seconds=60
    )
    assert len(out) == 1
    assert pd.notna(out.iloc[0]["Time to"])
    assert out.iloc[0]["Time to"] == pd.Timestamp("2026-11-02 11:30:14")
    assert clipped >= 1
