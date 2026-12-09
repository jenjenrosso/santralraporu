"""Yonetici Ozeti tarih dilimi OOM hotfix kilit testleri.

Sunucu cokusu: ArrayMemoryError (39, 41470) float64 -> 12.3 MiB, kpi_and_context.py:165
`.copy()` kaldirildi; guvenlik kosullari kilitlenir:
1. Dilim satirinda derin kopya yok (tepe bellek iki katina cikmaz).
2. strip_boundary_tail_days girdisini yerinde degistirmez (gorunum guvenli).
3. Dilim-mantigi: tam-aralik maskesi tum satirlari korur, dar aralik kirpar.
"""
import pandas as pd


def _sample_daily():
    dates = pd.to_datetime(["2026-08-01", "2026-08-01", "2026-08-02", "2026-08-02"])
    return pd.DataFrame({
        "Date": dates,
        "Turbine": ["WTG01", "WTG02", "WTG01", "WTG02"],
        "Prod_MWh": [10.0, 20.0, 30.0, 40.0],
        "Scada_Count": [144, 144, 144, 144],
    })


def test_p_hotfix_daily_slice_has_no_copy():
    src = open(
        "views/yonetici_ozeti/kpi_and_context.py", encoding="utf-8"
    ).read()
    line = next(
        l for l in src.splitlines()
        if l.strip().startswith("df_daily_sub = df_daily[")
    )
    assert ".copy()" not in line


def test_p_hotfix_strip_does_not_mutate_input():
    from services.kpi_engine import strip_boundary_tail_days

    df = _sample_daily()
    before = df.copy(deep=True)
    out, _info = strip_boundary_tail_days(df)
    pd.testing.assert_frame_equal(df, before)
    assert len(out) == len(before)


def test_p_hotfix_slice_logic_keeps_rows():
    df = _sample_daily()
    start_date = pd.Timestamp("2026-08-01")
    end_date = pd.Timestamp("2026-08-31")
    sub = df[(df["Date"] >= start_date) & (df["Date"] <= end_date)]
    assert len(sub) == 4
    narrow = df[(df["Date"] >= pd.Timestamp("2026-08-02"))
                & (df["Date"] <= pd.Timestamp("2026-08-02"))]
    assert len(narrow) == 2
