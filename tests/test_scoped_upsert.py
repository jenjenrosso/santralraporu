"""
Faz 5 Doğrulama Testleri: Kapsamlı Upsert (Scoped Upsert)
- Kıyıköy'e Gamesa yüklendikten sonra Vestas WTG15-34 kayıtlarının bit düzeyinde korunması
- Aynı dosya iki kez yüklenince çift kayıt oluşmaması (idempotency)
- Onay özeti (preview) doğruluğu
"""

import pandas as pd

from processing.downtime.upsert import apply_scoped_upsert, preview_scoped_upsert


def test_scoped_upsert_preserves_vestas_and_is_idempotent():
    # Mevcut veride Vestas (WTG15, WTG16) ve eski Gamesa (WTG01) var
    df_existing = pd.DataFrame([
        {
            "Turbine": "WTG15",
            "Category": "Technical Fault",
            "Event": "102",
            "Event text": "Vestas Pitch Error",
            "Time from": pd.Timestamp("2026-10-14 08:00:00"),
            "Time to": pd.Timestamp("2026-10-14 09:00:00"),
            "Duration": "01:00:00",
            "Lost kWh": 500.0,
        },
        {
            "Turbine": "WTG16",
            "Category": "Curtailment",
            "Event": "200",
            "Event text": "Vestas Grid Curtailment",
            "Time from": pd.Timestamp("2026-10-14 10:00:00"),
            "Time to": pd.Timestamp("2026-10-14 11:00:00"),
            "Duration": "01:00:00",
            "Lost kWh": 450.0,
        },
        {
            "Turbine": "WTG01",
            "Category": "State",
            "Event": "0",
            "Event text": "Eski Gamesa kaydı",
            "Time from": pd.Timestamp("2026-10-14 10:00:00"),
            "Time to": pd.Timestamp("2026-10-14 10:30:00"),
            "Duration": "00:30:00",
            "Lost kWh": 100.0,
        },
    ])

    df_gamesa_new = pd.DataFrame([
        {
            "Turbine": "WTG01",
            "Category": "State",
            "Event": "17576",
            "Event text": "WTG paused by Bat Shield",
            "Time from": pd.Timestamp("2026-10-14 10:00:00"),
            "Time to": pd.Timestamp("2026-10-14 10:20:00"),
            "Duration": "00:20:00",
            "Lost kWh": 80.0,
        },
        {
            "Turbine": "WTG02",
            "Category": "Alarm",
            "Event": "501",
            "Event text": "Pitch Fault",
            "Time from": pd.Timestamp("2026-10-14 10:20:00"),
            "Time to": pd.Timestamp("2026-10-14 11:00:00"),
            "Duration": "00:40:00",
            "Lost kWh": 160.0,
        },
    ])

    prev = preview_scoped_upsert("6 - Kiyikoy WPP", df_gamesa_new, "Gamesa", existing_df=df_existing)
    assert prev["delete_count"] == 1
    assert prev["insert_count"] == 2
    assert prev["preserved_count"] == 2

    df_after_1, summary_1 = apply_scoped_upsert(
        "6 - Kiyikoy WPP",
        df_gamesa_new,
        oem="Gamesa",
        engine_version="2.0.0-autolog",
        source_sha="abc123",
        existing_df=df_existing,
        save_to_disk=False,
    )
    assert summary_1["delete_count"] == 1
    assert len(df_after_1) == 4

    # Vestas kayıtları bit düzeyinde aynı kalmalı
    vestas_before = df_existing[df_existing["Turbine"].isin(["WTG15", "WTG16"])].sort_values(["Turbine", "Time from"]).reset_index(drop=True)
    vestas_after = df_after_1[df_after_1["Turbine"].isin(["WTG15", "WTG16"])][vestas_before.columns].sort_values(["Turbine", "Time from"]).reset_index(drop=True)
    pd.testing.assert_frame_equal(vestas_before, vestas_after)

    # Aynı dosya 2. kez yüklenirse satır sayısı değişmemeli (idempotent)
    df_after_2, _ = apply_scoped_upsert(
        "6 - Kiyikoy WPP",
        df_gamesa_new,
        oem="Gamesa",
        engine_version="2.0.0-autolog",
        source_sha="abc123",
        existing_df=df_after_1,
        save_to_disk=False,
    )
    assert len(df_after_2) == len(df_after_1)


def test_scoped_upsert_bandirma_v90_preserves_v112_same_dates():
    df_existing = pd.DataFrame([
        {
            "Turbine": "WTG21",  # V112
            "Category": "Technical Fault",
            "Event": "102",
            "Event text": "V112 Pitch Error",
            "Time from": pd.Timestamp("2026-10-14 10:00:00"),
            "Time to": pd.Timestamp("2026-10-14 11:00:00"),
            "Duration": "01:00:00",
            "Lost kWh": 600.0,
        },
        {
            "Turbine": "WTG01",  # V90 eski
            "Category": "Technical Fault",
            "Event": "100",
            "Event text": "Eski V90 kaydı",
            "Time from": pd.Timestamp("2026-10-14 10:00:00"),
            "Time to": pd.Timestamp("2026-10-14 10:30:00"),
            "Duration": "00:30:00",
            "Lost kWh": 150.0,
        },
    ])
    df_v90_new = pd.DataFrame([
        {
            "Turbine": "WTG01",
            "Category": "Technical Fault",
            "Event": "101",
            "Event text": "Yeni V90 kaydı",
            "Time from": pd.Timestamp("2026-10-14 10:00:00"),
            "Time to": pd.Timestamp("2026-10-14 10:45:00"),
            "Duration": "00:45:00",
            "Lost kWh": 220.0,
        },
    ])

    prev = preview_scoped_upsert("2 - Bandirma WPP", df_v90_new, "Vestas", existing_df=df_existing)
    assert prev["delete_count"] == 1
    assert prev["preserved_count"] == 1

    df_merged, _ = apply_scoped_upsert(
        "2 - Bandirma WPP",
        df_v90_new,
        oem="Vestas",
        engine_version="1.0.0-legacy",
        source_sha="v90sha",
        existing_df=df_existing,
        save_to_disk=False,
    )
    assert "WTG21" in df_merged["Turbine"].values
    assert len(df_merged) == 2
