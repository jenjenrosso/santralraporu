# -*- coding: utf-8 -*-
"""Yarasa Koruması + Kuş Göçü çevresel kategori ayrımı testleri.

Sentetik DataFrame'ler kullanır; canlı `data/` okunmaz.
"""
import pandas as pd

from domain.enums import (
    BAT_SHIELD_CATEGORY,
    BIRD_MIGRATION_CATEGORY,
    is_bat_shield_event_mask,
    is_bird_migration_event_mask,
    is_yat_dispatch_event_mask,
    split_utility_and_yat_categories,
)


def _ev(rows):
    return pd.DataFrame(rows)


def _scada(rows):
    return pd.DataFrame(rows)


def test_bat_shield_gamesa_ve_vestas_ayni_kategori():
    df = _ev([
        {"Turbine": "WTG01", "Category": "State", "Event text": "WTG paused by Bat Shield",
         "Time from": pd.Timestamp("2026-04-10 22:10:00"), "Time to": pd.Timestamp("2026-04-10 22:40:00"),
         "Duration (Min)": 30.0},
        {"Turbine": "WTG15", "Category": "Manufacturer", "Event text": "SWDS Low Wind: 2.1m/s dir:180",
         "Time from": pd.Timestamp("2026-04-10 23:05:00"), "Time to": pd.Timestamp("2026-04-10 23:35:00"),
         "Duration (Min)": 30.0},
    ])
    assert is_bat_shield_event_mask(df).tolist() == [True, True]
    assert split_utility_and_yat_categories(df).tolist() == [BAT_SHIELD_CATEGORY] * 2


def test_bat_shield_negatif_high_wind_ve_ups():
    df = _ev([
        {"Turbine": "WTG02", "Category": "Manufacturer", "Event text": "SWDS High Wind: sector management active",
         "Time from": pd.Timestamp("2026-04-10 12:00:00"), "Time to": pd.Timestamp("2026-04-10 12:30:00"),
         "Duration (Min)": 30.0},
        {"Turbine": "WTG03", "Category": "Manufacturer", "Event text": "UPS Battery Error code 41",
         "Time from": pd.Timestamp("2026-04-10 12:00:00"), "Time to": pd.Timestamp("2026-04-10 12:30:00"),
         "Duration (Min)": 30.0},
    ])
    assert is_bat_shield_event_mask(df).tolist() == [False, False]
    assert is_yat_dispatch_event_mask(df).tolist() == [False, False]


def _kus_surusu(basla="2026-04-12 10:15:00", dur=25.0):
    t0 = pd.Timestamp(basla)
    t1 = t0 + pd.Timedelta(minutes=dur)
    rows = []
    for i in range(4):
        rows.append({
            "Turbine": f"WTG0{i + 1}", "Category": "State",
            "Event text": "Stop by OPC",
            "Time from": t0, "Time to": t1, "Duration (Min)": dur,
        })
    for i in range(5):
        rows.append({
            "Turbine": f"WTG{15 + i}", "Category": "Owner",
            "Event text": "Pause over RCS 13 (Remote pause by Owner)",
            "Time from": t0, "Time to": t1, "Duration (Min)": dur,
        })
    return _ev(rows), t0, t1


def _scada_duragan(turbs, t0, t1, power=-15.0, limit=None):
    rows = []
    for t in turbs:
        for ts in (t0 + pd.Timedelta(minutes=5), t0 + pd.Timedelta(minutes=15)):
            r = {"PCTimeStamp": ts, "Turbine": t, "ActivePower_kW": power}
            if limit is not None:
                r["ActivePowerLimit_kW"] = limit
            rows.append(r)
    return _scada(rows)


def test_kus_gocu_flock_scada_tam_durus_ile_true():
    df, t0, t1 = _kus_surusu()
    turbs = df["Turbine"].tolist()
    sc = _scada_duragan(turbs, t0, t1, power=-15.0)
    mask = is_bird_migration_event_mask(df, df_scada=sc)
    assert mask.tolist() == [True] * 9
    assert split_utility_and_yat_categories(df, df_scada=sc).tolist() == [BIRD_MIGRATION_CATEGORY] * 9
    # SCADA verilmezse de event-bazlı kural geriye dönük uyumlu çalışır
    assert is_bird_migration_event_mask(df, df_scada=None).tolist() == [True] * 9


def test_kus_gocu_kisitli_calisma_gecis_elenir():
    # 2 dk'lık çapraz-OEM geçiş: olay dilimlerinde güç hiç <=50'ye inmezken
    # komşu dilimlerde sürekli kısmi limit → kısıtlı çalışma, tam duruş değil.
    df, t0, t1 = _kus_surusu(basla="2026-04-26 10:15:00", dur=2.0)
    turbs = df["Turbine"].tolist()
    rows = []
    for t in turbs:
        for ts, lim in (("2026-04-26 10:00:00", 414.0), ("2026-04-26 10:10:00", 415.0),
                        ("2026-04-26 10:20:00", 415.0), ("2026-04-26 10:30:00", 442.0)):
            rows.append({"PCTimeStamp": pd.Timestamp(ts), "Turbine": t,
                         "ActivePower_kW": 420.0, "ActivePowerLimit_kW": lim})
    sc = _scada(rows)
    mask = is_bird_migration_event_mask(df, df_scada=sc)
    assert mask.tolist() == [False] * 9
    assert BIRD_MIGRATION_CATEGORY not in split_utility_and_yat_categories(df, df_scada=sc).tolist()


def test_kus_gocu_uzun_durus_yuksek_guc_elenir():
    # 20 dk olay ama SCADA 600 kW üretiyor → tam durmamış → False
    df, t0, t1 = _kus_surusu(basla="2026-05-20 10:15:00", dur=20.0)
    turbs = df["Turbine"].tolist()
    sc = _scada_duragan(turbs, t0, t1, power=600.0)
    mask = is_bird_migration_event_mask(df, df_scada=sc)
    assert mask.tolist() == [False] * 9


def test_kus_gocu_kenar_dilim_korumasi_3_nisan():
    # 09:15–09:41 (26 dk) gerçek kuş duruşu: 09:20 geçiş dilimi (p=711, lim=1665)
    # yüzünden veto edilmemeli; tam iç dilimlerde (09:30/09:40) türbin duruktur.
    t0 = pd.Timestamp("2026-04-03 09:15:00")
    t1 = pd.Timestamp("2026-04-03 09:41:00")
    rows = []
    for i in range(4):
        rows.append({"Turbine": f"WTG0{i + 1}", "Category": "State", "Event text": "Stop by OPC",
                     "Time from": t0, "Time to": t1, "Duration (Min)": 26.0})
    for i in range(5):
        rows.append({"Turbine": f"WTG{15 + i}", "Category": "Owner",
                     "Event text": "Pause over RCS 13 (Remote pause by Owner)",
                     "Time from": t0, "Time to": t1, "Duration (Min)": 26.0})
    df = _ev(rows)
    sc_rows = []
    for t in df["Turbine"].tolist():
        is_v = t.startswith("WTG1")
        sc_rows += [
            {"PCTimeStamp": pd.Timestamp("2026-04-03 09:10:00"), "Turbine": t,
             "ActivePower_kW": 1500.0, "ActivePowerLimit_kW": 3600.0 if is_v else float("nan")},
            {"PCTimeStamp": pd.Timestamp("2026-04-03 09:20:00"), "Turbine": t,
             "ActivePower_kW": 711.0, "ActivePowerLimit_kW": 1665.0 if is_v else float("nan")},
            {"PCTimeStamp": pd.Timestamp("2026-04-03 09:30:00"), "Turbine": t,
             "ActivePower_kW": -25.0, "ActivePowerLimit_kW": 0.0 if is_v else float("nan")},
            {"PCTimeStamp": pd.Timestamp("2026-04-03 09:40:00"), "Turbine": t,
             "ActivePower_kW": -24.0, "ActivePowerLimit_kW": 0.0 if is_v else float("nan")},
            {"PCTimeStamp": pd.Timestamp("2026-04-03 09:50:00"), "Turbine": t,
             "ActivePower_kW": 1335.0, "ActivePowerLimit_kW": 2535.0 if is_v else float("nan")},
        ]
    sc = _scada(sc_rows)
    mask = is_bird_migration_event_mask(df, df_scada=sc)
    assert mask.tolist() == [True] * 9
    assert split_utility_and_yat_categories(df, df_scada=sc).tolist() == [BIRD_MIGRATION_CATEGORY] * 9


def test_kus_gocu_yetim_gamesa_temizligi_20_mayis():
    # 2 dk'lık olayda Vestas komşu dilimlerde kısıtlı (lim=414/442, p=447) ile
    # veto edilince limiti NaN olan Gamesa satırları re-sync ile elenir.
    t0 = pd.Timestamp("2026-05-20 10:15:00")
    t1 = pd.Timestamp("2026-05-20 10:17:00")
    rows = []
    for i in range(4):
        rows.append({"Turbine": f"WTG0{i + 1}", "Category": "State", "Event text": "Stop by OPC",
                     "Time from": t0, "Time to": t1, "Duration (Min)": 2.0})
    for i in range(5):
        rows.append({"Turbine": f"WTG{15 + i}", "Category": "Owner",
                     "Event text": "Pause over RCS 13 (Remote pause by Owner)",
                     "Time from": t0, "Time to": t1, "Duration (Min)": 2.0})
    df = _ev(rows)
    sc_rows = []
    for t in df["Turbine"].tolist():
        is_v = t.startswith("WTG1")
        for ts, lim in (("2026-05-20 10:00:00", 414.0), ("2026-05-20 10:10:00", 415.0),
                        ("2026-05-20 10:20:00", 442.0), ("2026-05-20 10:30:00", 442.0)):
            sc_rows.append({"PCTimeStamp": pd.Timestamp(ts), "Turbine": t,
                            "ActivePower_kW": 447.0,
                            "ActivePowerLimit_kW": lim if is_v else float("nan")})
    sc = _scada(sc_rows)
    mask = is_bird_migration_event_mask(df, df_scada=sc)
    assert mask.tolist() == [False] * 9
    assert BIRD_MIGRATION_CATEGORY not in split_utility_and_yat_categories(df, df_scada=sc).tolist()


def test_kus_gocu_negatifler_haziran_gece_uzun_tek_oem():
    base = {"Time to": pd.Timestamp("2026-06-10 02:00:00") + pd.Timedelta(minutes=180),
            "Duration (Min)": 180.0, "Category": "State", "Event text": "Stop by OPC"}
    # Haziran + gece + 180 dk + tek OEM (yalnızca Gamesa)
    rows = []
    for i in range(4):
        rows.append({"Turbine": f"WTG0{i + 1}", "Time from": pd.Timestamp("2026-06-10 02:00:00"), **base})
    df = _ev(rows)
    assert is_bird_migration_event_mask(df).tolist() == [False] * 4

    # Tek başına gündüz+Nisan+25dk ama tek OEM → yine False
    rows2 = []
    for i in range(4):
        rows2.append({"Turbine": f"WTG0{i + 1}", "Category": "State", "Event text": "Stop by OPC",
                      "Time from": pd.Timestamp("2026-04-12 10:15:00"),
                      "Time to": pd.Timestamp("2026-04-12 10:40:00"), "Duration (Min)": 25.0})
    df2 = _ev(rows2)
    assert is_bird_migration_event_mask(df2).tolist() == [False] * 4


def test_utility_emre_amadelik_kilidi_bat_ve_kus_yat_degil():
    df_bat = _ev([{"Turbine": "WTG01", "Category": "Utility",
                    "Event text": "WTG paused by Bat Shield",
                    "Time from": pd.Timestamp("2026-04-10 22:10:00"),
                    "Time to": pd.Timestamp("2026-04-10 22:40:00"), "Duration (Min)": 30.0}])
    assert is_yat_dispatch_event_mask(df_bat).tolist() == [False]

    df_kus, _, _ = _kus_surusu()
    # Vestas adayları Utility kategorisinde bile olsa sürü kuş sayılır, YAT sayılmaz
    df_kus_u = df_kus.copy()
    df_kus_u.loc[df_kus_u["Event text"].str.contains("RCS 13"), "Category"] = "Utility"
    assert is_yat_dispatch_event_mask(df_kus_u).tolist() == [False] * 9
