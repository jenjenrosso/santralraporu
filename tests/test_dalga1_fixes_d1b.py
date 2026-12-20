# -*- coding: utf-8 -*-
"""DALGA 1 (FAZ D1-B) — calculators/ ve processing/ kritik düzeltme testleri.

Kapsam (6 madde):
1. calculators/downsampling: boş kova atlanınca 0 indeksi tekrar etmez (dinamik seçim listesi).
2. calculators/kpi_metrics: period_hours/possible_mwh <= 0 → sessiz %100 yerine NaN.
3. processing/reporting/analytics: eksik kayıp kolonunda df.get(..., 0) skaler
   hatası yok; indeksli sıfır serisi kullanılır.
4. processing/reporting/exporter: ham OEM 'Lost kWh' fallback'i tamamen kaldırıldı;
   hesaplanmış kolon yoksa 0 kWh + açık Açıklama notu + uyarı logu.
5. processing/reporting/pdf_report: LOGO_PATH proje kökündeki assets/ altına düzeltildi.
6. processing/downtime/upsert + gamesa/reader: NaT kapsam zamanında logger.warning,
   yedek adında mikrosaniye; reader'da unreadable_sheets ve inverted_time_count dolu
   (audit.py uyarı dalları canlanır).
"""
from __future__ import annotations

import datetime as _dt
import io
import logging
import re
import types
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd
import pytest

from processing.reporting.analytics import compute_executive_analytics
from processing.reporting.exporter import export_to_excel_bytes
from processing.downtime.engines.gamesa.audit import build_quality_warnings
from processing.downtime.engines.gamesa.reader import consolidate_gamesa_raw_sheets


# ---------------------------------------------------------------------------
# 1) LTTB downsampling: boş kova 0 indeksini tekrar etmez
# ---------------------------------------------------------------------------
def test_lttb_empty_bucket_skips_without_duplicate_zero_index(monkeypatch):
    import calculators.downsampling as ds

    orig_floor = ds.np.floor
    hit = {"six": 0}

    def fake_floor(v):
        arr = np.asarray(v)
        # threshold=10, n=50 → bucket_size = 6.0. floor(6.0) çağrıları:
        # #1 i=0 curr_end, #2 i=0 next_start, #3 i=1 curr_start. Yalnızca #3'te
        # devasa döndürülerek i=1 kovası boş bırakılır (curr_start > curr_end).
        if arr.ndim == 0 and abs(float(arr) - 6.0) < 1e-12:
            hit["six"] += 1
            if hit["six"] == 3:
                return 1e9
        return orig_floor(v)

    monkeypatch.setattr(ds.np, "floor", fake_floor)
    x = np.arange(50, dtype=float)
    y = np.sin(x / 3.0) + x * 0.01
    idx = ds._lttb_indices(x, y, threshold=10)

    assert hit["six"] == 3  # 9 çağrıdan 3'ü floor(6.0); yalnızca i=1 curr_start boş kova üretti
    # Boş kova atlandı: 1 + 7 kova + son nokta = 9 (0 yuvası tekrarı yok)
    assert len(idx) == 9
    assert int((idx == 0).sum()) == 1
    assert len(set(idx.tolist())) == len(idx)
    assert bool((np.diff(idx) > 0).all())
    assert idx[0] == 0 and idx[-1] == 49

    # lttb_downsample çekirdeği de aynı boş kova senaryosunda aynı indeksleri üretir
    hit["six"] = 0
    xs, ys = ds.lttb_downsample(x, y, 10)
    assert len(xs) == len(idx) and len(ys) == len(idx)
    assert np.allclose(xs, x[idx]) and np.allclose(ys, y[idx])
    assert float(xs[0]) == 0.0 and float(xs[-1]) == 49.0


def test_lttb_normal_path_keeps_threshold_length_and_uniqueness():
    import calculators.downsampling as ds

    rng = np.random.default_rng(11)
    x = np.sort(rng.uniform(0, 60, 8000))
    y = rng.normal(0, 1, 8000)
    idx = ds._lttb_indices(x, y, threshold=1000)
    assert len(idx) == 1000
    assert idx[0] == 0 and idx[-1] == 7999
    assert len(np.unique(idx)) == 1000
    # Boş kova olmayan normal yolda 0 yalnızca ilk sırada
    assert int((idx == 0).sum()) == 1


# ---------------------------------------------------------------------------
# 2) Emre amadelik: sıfır/negatif paydada sessiz %100 yerine NaN
# ---------------------------------------------------------------------------
def test_availability_metrics_return_nan_for_nonpositive_denominators():
    from calculators import kpi_metrics as km
    from calculators.kpi import (
        calculate_energy_based_availability,
        calculate_time_based_availability,
    )

    assert calculate_time_based_availability is km.calculate_time_based_availability
    assert calculate_energy_based_availability is km.calculate_energy_based_availability

    assert np.isnan(km.calculate_time_based_availability(5.0, 0.0))
    assert np.isnan(km.calculate_time_based_availability(0.0, -3.0))
    assert np.isnan(km.calculate_time_based_availability(5.0, float("nan")))
    assert np.isnan(km.calculate_energy_based_availability(10.0, 0.0))
    assert np.isnan(km.calculate_energy_based_availability(0.0, -1.0))
    assert np.isnan(km.calculate_energy_based_availability(10.0, float("nan")))

    # Geçerli paydada formül ve %0-100 kırpma korunur
    assert km.calculate_time_based_availability(5.0, 10.0) == pytest.approx(50.0)
    assert km.calculate_time_based_availability(12.0, 10.0) == pytest.approx(100.0)
    assert km.calculate_time_based_availability(0.0, 10.0) == pytest.approx(0.0)
    assert km.calculate_energy_based_availability(80.0, 100.0) == pytest.approx(80.0)
    assert km.calculate_energy_based_availability(120.0, 100.0) == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# 3) Executive analytics: eksik kayıp kolonunda skaler df.get(..., 0) hatası yok
# ---------------------------------------------------------------------------
def _analytics_base_frame():
    return pd.DataFrame(
        {
            "Turbine": ["WTG01", "WTG02"],
            "Time from": pd.to_datetime(["2026-03-20 10:00", "2026-03-20 11:00"]),
            "Time to": pd.to_datetime(["2026-03-20 11:00", "2026-03-20 12:00"]),
            "Event": [1, 2],
            "Event text": ["Grid fault", "Gearbox fault"],
            "Category": ["Alarm", "Alarm"],
        }
    )


def test_executive_analytics_missing_loss_columns_uses_indexed_zero_series():
    df = _analytics_base_frame()
    res = compute_executive_analytics(df)  # önceden AttributeError: 'int' has no fillna
    assert res["has_data"] is True
    assert res["kpis"]["total_events"] == 2
    assert res["kpis"]["total_loss_uncorr_mwh"] == 0.0
    assert res["kpis"]["has_temperature"] is False
    assert res["kpis"]["total_loss_corr_mwh"] is None
    assert len(res["turbines_df"]) == 2
    assert float(res["turbines_df"]["Toplam_Kayıp_MWh"].sum()) == 0.0


def test_executive_analytics_all_nan_corr_column_is_not_temperature_data():
    df = _analytics_base_frame()
    df["Lost kWh (Hava Yoğunluğu Düzeltmeli)"] = np.nan
    res = compute_executive_analytics(df)
    assert res["kpis"]["has_temperature"] is False
    assert res["kpis"]["total_loss_corr_mwh"] is None
    assert res["kpis"]["total_loss_uncorr_mwh"] == 0.0


def test_executive_analytics_with_calculated_columns_still_works():
    df = _analytics_base_frame()
    df["Lost kWh (Düzeltmesiz)"] = [2000.0, 3000.0]
    df["Lost kWh (Hava Yoğunluğu Düzeltmeli)"] = [2100.0, 3100.0]
    res = compute_executive_analytics(df)
    assert res["kpis"]["total_loss_uncorr_mwh"] == pytest.approx(5.0)
    assert res["kpis"]["total_loss_corr_mwh"] == pytest.approx(5.2)
    assert res["kpis"]["has_temperature"] is True


# ---------------------------------------------------------------------------
# 4) Exporter: ham OEM 'Lost kWh' fallback'i TAMAMEN kaldırıldı
# ---------------------------------------------------------------------------
def _exporter_raw_frame():
    return pd.DataFrame(
        [
            {
                "Turbine": "WTG01",
                "Category": "State",
                "Event": 17576,
                "Event text": "WTG paused by Bat Shield",
                "Time from": pd.Timestamp("2026-10-14 10:00:00"),
                "Time to": pd.Timestamp("2026-10-14 10:30:00"),
                "Duration": "00:30:00",
                "Lost kWh": 9876.5,  # HAM OEM — asla dışa aktarılmamalı
                "Açıklama": "mevcut not",
            }
        ]
    )


def _read_excel_sheet(xlsx_bytes: bytes):
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.sheetnames == ["Duruşlar"]
    ws = wb["Duruşlar"]
    headers = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]
    return ws, headers


def test_excel_exporter_never_falls_back_to_raw_lost_kwh(caplog):
    df_raw = _exporter_raw_frame()
    with caplog.at_level(logging.WARNING, logger="processing.reporting.exporter"):
        xb = export_to_excel_bytes({"df_net_audit": df_raw})

    ws, headers = _read_excel_sheet(xb)
    assert headers == [
        "Turbine", "Category", "Event", "Event text", "Time from",
        "Time to", "Duration", "Lost kWh", "Açıklama",
    ]
    # Ham 9876.5 asla yazılmaz; hesaplanmış kolon yoksa 0.0 yazılır
    assert float(ws.cell(2, 8).value) == 0.0
    assert float(ws.cell(2, 8).value) != 9876.5
    desc = str(ws.cell(2, 9).value or "")
    assert "mevcut not" in desc
    assert "Hesaplanmış kayıp kolonu yok" in desc
    assert "ham OEM Lost kWh kullanılmaz" in desc
    assert any("hesaplanmış kayıp kolonu" in r.message.lower() for r in caplog.records)


def test_excel_exporter_uses_calculated_loss_and_adds_no_note(caplog):
    df_calc = _exporter_raw_frame()
    df_calc["Lost kWh (Düzeltmesiz)"] = 1500.0
    with caplog.at_level(logging.WARNING, logger="processing.reporting.exporter"):
        xb = export_to_excel_bytes({"df_net_audit": df_calc})

    ws, _ = _read_excel_sheet(xb)
    assert float(ws.cell(2, 8).value) == pytest.approx(1500.0)
    desc = str(ws.cell(2, 9).value or "")
    assert desc == "mevcut not"
    assert "Hesaplanmış kayıp kolonu yok" not in desc
    assert not [r for r in caplog.records if "hesaplanmış kayıp kolonu" in r.message.lower()]


def test_excel_exporter_raw_column_absent_still_zero_with_note():
    df_noloss = _exporter_raw_frame().drop(columns=["Lost kWh"])
    xb = export_to_excel_bytes({"df_net_audit": df_noloss})
    ws, _ = _read_excel_sheet(xb)
    assert float(ws.cell(2, 8).value) == 0.0
    desc = str(ws.cell(2, 9).value or "")
    assert "Hesaplanmış kayıp kolonu yok" in desc


# ---------------------------------------------------------------------------
# 5) PDF logo yolu proje kökü assets/ altında
# ---------------------------------------------------------------------------
def test_pdf_logo_path_points_to_project_root_asset():
    from processing.reporting import pdf_report

    expected = Path(pdf_report.__file__).resolve().parents[2] / "assets" / "borusan_enbw_logo.jpg"
    assert pdf_report.LOGO_PATH == expected
    assert pdf_report.LOGO_PATH.exists(), f"Logo bulunamadı: {pdf_report.LOGO_PATH}"
    assert pdf_report.LOGO_PATH.stat().st_size > 1000


def test_pdf_report_embeds_logo_image():
    from processing.reporting.pdf_report import generate_executive_pdf_report

    df = _analytics_base_frame()
    df["Lost kWh (Düzeltmesiz)"] = [1200.0, 800.0]
    df["Lost kWh (Hava Yoğunluğu Düzeltmeli)"] = [1250.0, 820.0]
    analytics = compute_executive_analytics(df)
    pdf_bytes = generate_executive_pdf_report(analytics, file_name="test.xlsx", plant_name="6 - Kiyikoy WPP")
    assert pdf_bytes.startswith(b"%PDF")
    # Logo artık gerçekten bulunuyor; PDF'e görsel XObject olarak gömülür
    assert b"/Subtype /Image" in pdf_bytes


# ---------------------------------------------------------------------------
# 6a) upsert: NaT kapsam zamanında uyarı + yedek adında mikrosaniye
# ---------------------------------------------------------------------------
def _upsert_row(turb="WTG01", start="2026-06-10 00:00:00", end="2026-06-10 06:00:00", open_start=False, open_end=False):
    return {
        "Turbine": turb,
        "Time from": start,
        "Time to": end,
        "open_at_start": open_start,
        "open_at_end": open_end,
        "Event": "FE300",
        "Category": "Fault",
        "Event text": "test",
        "Duration": "06:00:00",
        "Lost kWh": 0.0,
    }


def test_overlap_mask_nat_times_logs_warning_and_returns_empty_mask(caplog):
    from processing.downtime.upsert import _compute_overlap_mask

    old = pd.DataFrame([_upsert_row()])
    with caplog.at_level(logging.WARNING, logger="processing.downtime.upsert"):
        mask = _compute_overlap_mask(old, ["WTG01"], pd.NaT, pd.Timestamp("2026-06-30"))
    assert len(mask) == 1 and not bool(mask.any())
    assert "Kapsam zamanı geçersiz" in caplog.text

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="processing.downtime.upsert"):
        mask2 = _compute_overlap_mask(old, ["WTG01"], pd.Timestamp("2026-06-01"), pd.NaT)
    assert not bool(mask2.any())
    assert "Kapsam zamanı geçersiz" in caplog.text


def test_upsert_backup_filename_has_microseconds_and_no_same_second_collision(tmp_path, monkeypatch):
    import processing.downtime.upsert as up

    old = pd.DataFrame([_upsert_row("WTG01", "2026-06-01 00:00:00", "2026-06-01 06:00:00")])
    new = pd.DataFrame([_upsert_row("WTG02", "2026-06-01 00:00:00", "2026-06-01 06:00:00")])
    old_path = tmp_path / "event_old.parquet"
    old.to_parquet(old_path, index=False)
    backups_dir = tmp_path / "backups"

    class _FakeDateTime:
        calls = 0

        @classmethod
        def now(cls):
            cls.calls += 1
            base = _dt.datetime(2026, 12, 20, 10, 15, 30)
            # Aynı saniye, farklı mikrosaniye (eski ad saniye çözünürlüğünde çakışırdı)
            return base + _dt.timedelta(microseconds=123456 if cls.calls == 1 else 654321)

    monkeypatch.setattr(up, "datetime", types.SimpleNamespace(datetime=_FakeDateTime))
    monkeypatch.setattr(up, "_dp_event_oku", lambda plant: old_path)
    monkeypatch.setattr(up, "_dp_event_yeni", lambda plant: tmp_path / "event_out.parquet")
    # Bu test yalnızca yedek adı çakışmasını ölçer; disk yazımı stub'lanır.
    monkeypatch.setattr(up, "save_parquet_atomic", lambda df, path, *a, **k: None)

    def _fake_yedek(plant, mkdir=False):
        backups_dir.mkdir(exist_ok=True)
        return backups_dir

    monkeypatch.setattr(up, "_dp_yedek", _fake_yedek)

    _, s1 = up.apply_scoped_upsert(
        "Test WPP", new, "Nordex", "1.0.0", "sha", existing_df=old,
        create_backup=True, save_to_disk=True,
    )
    _, s2 = up.apply_scoped_upsert(
        "Test WPP", new, "Nordex", "1.0.0", "sha", existing_df=old,
        create_backup=True, save_to_disk=True,
    )
    p1, p2 = Path(s1["backup_path"]), Path(s2["backup_path"])
    assert p1 != p2
    assert re.match(r"^event_backup_upsert_nordex_\d{8}_\d{6}_\d{6}\.parquet$", p1.name), p1.name
    assert re.match(r"^event_backup_upsert_nordex_\d{8}_\d{6}_\d{6}\.parquet$", p2.name), p2.name
    assert p1.exists() and p2.exists()
    assert len(list(backups_dir.glob("*.parquet"))) == 2


# ---------------------------------------------------------------------------
# 6b) Gamesa reader: unreadable_sheets + inverted_time_count audit uyarıları
# ---------------------------------------------------------------------------
class _FakeGamesaXls:
    sheet_names = ["Report Parameters", "Data1", "Bozuk", "Basliksiz"]

    def __init__(self):
        self._data = {
            "Report Parameters": pd.DataFrame([["info", "x"]]),
            "Data1": pd.DataFrame(
                [
                    ["Start Date", "End Date", "Device", "Event", "Category", "SubEvent"],
                    ["01/03/2026 00:00", "01/03/2026 01:00", "T01", "RUNNING", "State", ""],
                    # Ters zaman: End Date < Start Date
                    ["01/03/2026 08:00", "01/03/2026 07:00", "T01", "PAUSE", "State", ""],
                ]
            ),
            "Basliksiz": pd.DataFrame([["alakasiz", "veri"]]),
        }

    def parse(self, sheet, header=None):
        if sheet == "Bozuk":
            raise ValueError("bozuk sayfa")
        return self._data.get(sheet, pd.DataFrame()).copy()


def test_gamesa_reader_fills_unreadable_sheets_and_inverted_count_for_audit():
    df_all, df_raw, subev_col, quality_info = consolidate_gamesa_raw_sheets(_FakeGamesaXls())

    assert len(df_all) == 2
    assert list(df_all["Turbine"].unique()) == ["WTG01"]
    # Okunamayan sekme kendi listesine düştü, başlıksız sekme skipped_sheets'te kaldı
    assert quality_info["unreadable_sheets"] == [("Bozuk", "bozuk sayfa")]
    assert not any("Bozuk" in s for s in quality_info["skipped_sheets"])
    assert any("Basliksiz" in s for s in quality_info["skipped_sheets"])
    # Ters zaman sayacı ve örnekleri dolu
    assert quality_info["inverted_time_count"] == 1
    assert len(quality_info["inverted_time_samples"]) == 1
    assert "WTG01" in quality_info["inverted_time_samples"][0]

    warnings_list = build_quality_warnings(quality_info, [], [], [], 0, 0.0)
    by_title = {w["title"]: w for w in warnings_list}
    assert "Okunamayan Sayfalar" in by_title
    assert "Bozuk" in by_title["Okunamayan Sayfalar"]["message"]
    assert "bozuk sayfa" in by_title["Okunamayan Sayfalar"]["message"]
    assert "Bitiş < Başlangıç Zamanlı Satırlar" in by_title
    assert "1 satırda" in by_title["Bitiş < Başlangıç Zamanlı Satırlar"]["message"]
    # Başlığı bulunamayan sayfalar uyarısı yalnızca gerçek başlıksız sayfayı anar
    assert "Başlığı Bulunamayan Sayfalar" in by_title
    assert "Basliksiz" in by_title["Başlığı Bulunamayan Sayfalar"]["message"]
    assert "Bozuk" not in by_title["Başlığı Bulunamayan Sayfalar"]["message"]
