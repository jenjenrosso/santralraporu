"""Unit tests for 2-tier Major Downtime <-> Curtailment reconciliation and Turkish matching."""
import datetime
import pandas as pd
import pytest

from services.curtailment_service import calculate_curtailment_loss_exact
from services.curtailment_major_reconciler import (
    reconcile_curtailment_with_major_downtimes,
    _merge_intervals_ns,
)


def test_calculate_curtailment_loss_exact_turkish_types():
    # Enerji Ticaret Curtailment (used to fail due to Python .upper() 'İ' mismatch)
    loss, label = calculate_curtailment_loss_exact(
        "Enerji Ticaret Curtailment",
        possible_mwh=69.14,
        kgup_mwh=64.1,
        talimat_mw=64.1,
        osos_mwh=60.01,
        sure_saat=1.0,
    )
    assert loss == pytest.approx(5.04, abs=0.01)

    # Trafo / Şebeke Kısıtı (used to fail due to missing 'kisit')
    loss_k, _ = calculate_curtailment_loss_exact(
        "Trafo / Şebeke Kısıtı",
        possible_mwh=50.0,
        kgup_mwh=50.0,
        talimat_mw=20.0,
        osos_mwh=19.5,
        sure_saat=0.5,
    )
    assert loss_k == pytest.approx(15.0, abs=0.01)

    # YAT TALİMATI
    loss_y, _ = calculate_curtailment_loss_exact(
        "YAT TALİMATI",
        possible_mwh=138.0,
        kgup_mwh=98.9,
        talimat_mw=78.0,
        osos_mwh=19.99,
        sure_saat=1.0,
    )
    assert loss_y == pytest.approx(117.1, abs=0.01)

    # YAL TALİMATI -> 0
    loss_yal, lbl_yal = calculate_curtailment_loss_exact(
        "YAL TALİMATI", 100.0, 80.0, 20.0, 80.0, 1.0
    )
    assert loss_yal == 0.0
    assert "YAL" in lbl_yal


def test_mw_ratio_deduction_saros_4_turbines():
    """Saros (27 x 5.5 MW = 148.5 MW): 4 major turbines -> 4/27 of gross possible deducted."""
    df_c = pd.DataFrame([{
        "sheet_name": "Saros",
        "start_dt": pd.Timestamp("2026-11-28 10:00:00"),
        "end_dt": pd.Timestamp("2026-11-28 11:00:00"),
        "talimat_turu": "YAT TALİMATI",
        "talimat_suresi_saat": 1.0,
        "possible_power_mwh": 100.0,
        "kgup_mwh": 100.0,
        "yat_talimati_mwh": 60.0,
        "osos_uretim_mwh": 40.0,
        "saatlik_kayip_mwh": 60.0,
    }])
    df_m = pd.DataFrame([
        {
            "plant_id": "9 - Saros WPP",
            "turbine": t,
            "event_type": "Tam Duruş",
            "power_limit_kw": None,
            "start_ts": "2026-11-20 00:00:00",
            "end_ts": None,
            "is_ongoing": 1,
            "status": "Aktif",
            "component": "Gearbox",
        }
        for t in ("WTG06", "WTG10", "WTG12", "WTG13")
    ])

    rec = reconcile_curtailment_with_major_downtimes(
        df_c, df_major=df_m, now_dt=datetime.datetime(2026, 11, 29, 15, 0), use_scada=False
    ).iloc[0]

    expected_deduct = 100.0 * (4 * 5.5 / 148.5)
    assert rec["major_aktif_turbin_sayisi"] == 4
    assert rec["major_hesap_yontemi"] == "MW Oranı"
    assert rec["major_cakisma_dusum_mwh"] == pytest.approx(expected_deduct, abs=0.15)
    assert rec["net_talimat_kayip_mwh"] == pytest.approx(60.0 - expected_deduct, abs=0.15)
    assert rec["emre_amade_possible_mw"] == pytest.approx(100.0 - expected_deduct, abs=0.15)


def test_partial_overlap_and_duplicate_major_merge():
    """30-min overlap inside 1-hour slot + duplicate major record on same turbine -> no double deduction."""
    df_c = pd.DataFrame([{
        "sheet_name": "Saros",
        "start_dt": pd.Timestamp("2026-11-28 10:00:00"),
        "end_dt": pd.Timestamp("2026-11-28 11:00:00"),
        "talimat_turu": "YAT TALİMATI",
        "talimat_suresi_saat": 1.0,
        "possible_power_mwh": 148.5,
        "kgup_mwh": 148.5,
        "yat_talimati_mwh": 100.0,
        "osos_uretim_mwh": 48.5,
        "saatlik_kayip_mwh": 100.0,
    }])
    # Two overlapping major rows for the SAME turbine WTG06 covering 10:30-11:00
    df_m = pd.DataFrame([
        {
            "plant_id": "9 - Saros WPP",
            "turbine": "WTG06",
            "event_type": "Tam Duruş",
            "power_limit_kw": None,
            "start_ts": "2026-11-28 10:30:00",
            "end_ts": "2026-11-28 11:00:00",
            "is_ongoing": 0,
            "status": "Tamamlandı",
        },
        {
            "plant_id": "9 - Saros WPP",
            "turbine": "WTG06",
            "event_type": "Tam Duruş",
            "power_limit_kw": None,
            "start_ts": "2026-11-28 10:40:00",
            "end_ts": "2026-11-28 11:30:00",
            "is_ongoing": 0,
            "status": "Tamamlandı",
        },
    ])

    rec = reconcile_curtailment_with_major_downtimes(
        df_c, df_major=df_m, now_dt=datetime.datetime(2026, 11, 29, 15, 0), use_scada=False
    ).iloc[0]

    # 1 turbine (5.5 MW) at full 148.5 MW for 0.5 h = 2.75 MWh
    assert rec["major_aktif_turbin_sayisi"] == 1
    assert rec["major_cakisma_dusum_mwh"] == pytest.approx(2.75, abs=0.05)
    assert rec["net_talimat_kayip_mwh"] == pytest.approx(97.25, abs=0.05)


def test_net_loss_never_negative():
    """When major potential exceeds small gross curtailment loss, deduction caps at gross loss."""
    df_c = pd.DataFrame([{
        "sheet_name": "Saros",
        "start_dt": pd.Timestamp("2026-11-28 10:00:00"),
        "end_dt": pd.Timestamp("2026-11-28 11:00:00"),
        "talimat_turu": "YAT TALİMATI",
        "talimat_suresi_saat": 1.0,
        "possible_power_mwh": 100.0,
        "kgup_mwh": 98.0,
        "yat_talimati_mwh": 3.0,
        "osos_uretim_mwh": 95.0,
        "saatlik_kayip_mwh": 5.0,
    }])
    df_m = pd.DataFrame([
        {
            "plant_id": "9 - Saros WPP",
            "turbine": t,
            "event_type": "Tam Duruş",
            "power_limit_kw": None,
            "start_ts": "2026-11-20 00:00:00",
            "end_ts": None,
            "is_ongoing": 1,
            "status": "Aktif",
        }
        for t in ("WTG06", "WTG10", "WTG12", "WTG13")
    ])

    rec = reconcile_curtailment_with_major_downtimes(
        df_c, df_major=df_m, now_dt=datetime.datetime(2026, 11, 29, 15, 0), use_scada=False
    ).iloc[0]

    assert rec["major_cakisma_dusum_mwh"] == pytest.approx(5.0, abs=0.01)
    assert rec["net_talimat_kayip_mwh"] == pytest.approx(0.0, abs=0.01)


def _yat_slot(brut=60.0, possible=100.0, sheet="Saros"):
    return pd.DataFrame([{
        "sheet_name": sheet,
        "start_dt": pd.Timestamp("2026-11-28 10:00:00"),
        "end_dt": pd.Timestamp("2026-11-28 11:00:00"),
        "talimat_turu": "YAT TALİMATI",
        "talimat_suresi_saat": 1.0,
        "possible_power_mwh": possible,
        "kgup_mwh": possible,
        "yat_talimati_mwh": brut,
        "osos_uretim_mwh": possible - brut,
        "saatlik_kayip_mwh": brut,
    }])


def _routine_df(rows):
    """Sentetik rutin event DataFrame'i (gerçek event.parquet şeması)."""
    return pd.DataFrame([{
        "Turbine": t,
        "Category": cat,
        "Event text": txt,
        "Time from": pd.Timestamp(s),
        "Time to": pd.Timestamp(e),
        "Duration (Min)": dur,
    } for t, cat, txt, s, e, dur in rows])


def test_subtract_intervals_ns_tam_kapsam_kirpma_bolme():
    from services.curtailment_major_reconciler import _subtract_intervals_ns
    # Tam kapsam
    assert _subtract_intervals_ns([(100, 200)], [(0, 300)]) == []
    # Kısmi kırpma (sol + sağ)
    assert _subtract_intervals_ns([(100, 200)], [(150, 300)]) == [(100, 150)]
    assert _subtract_intervals_ns([(100, 200)], [(0, 150)]) == [(150, 200)]
    # Ortadan bölme
    assert _subtract_intervals_ns([(100, 200)], [(130, 160)]) == [(100, 130), (160, 200)]
    # Ayrık aralıklar
    assert _subtract_intervals_ns([(100, 200)], [(0, 50), (300, 400)]) == [(100, 200)]
    assert _subtract_intervals_ns([(100, 200), (300, 400)], [(150, 350)]) == [(100, 150), (350, 400)]
    # Boş girdiler
    assert _subtract_intervals_ns([], [(0, 10)]) == []
    assert _subtract_intervals_ns([(100, 200)], []) == [(100, 200)]


def test_routine_fault_deduchurur_net_tam_duser():
    """Normal arıza (Manufacturer / Scheduled maintenance) YAT saatinde düşüm üretir."""
    from services.curtailment_major_reconciler import reconcile_curtailment_with_major_downtimes
    df_c = _yat_slot(brut=60.0, possible=100.0)
    rutin = _routine_df([
        ("WTG06", "Manufacturer", "Gearbox oil pump fault", "2026-11-28 10:00:00", "2026-11-28 11:00:00", 60.0),
        ("WTG10", "Scheduled maintenance", "Planlı bakım çalışması", "2026-11-28 10:00:00", "2026-11-28 11:00:00", 60.0),
    ])
    rec = reconcile_curtailment_with_major_downtimes(
        df_c, df_major=pd.DataFrame(), use_scada=False,
        routine_events_by_plant={"9 - Saros WPP": rutin},
    ).iloc[0]
    # 2 türbin x 5.5 MW / 148.5 MW x 100 MWh = 7.407 MWh
    assert rec["ariza_cakisma_dusum_mwh"] == pytest.approx(7.41, abs=0.05)
    assert rec["ariza_aktif_turbin_sayisi"] == 2
    assert rec["ariza_hesap_yontemi"] == "MW Oranı"
    assert rec["net_tam_talimat_kayip_mwh"] == pytest.approx(60.0 - 7.41, abs=0.05)
    assert rec["toplam_cakisma_dusum_mwh"] == pytest.approx(7.41, abs=0.05)
    # Eski sütunlar aynen korunur (majör yok)
    assert rec["major_cakisma_dusum_mwh"] == 0.0
    assert rec["net_talimat_kayip_mwh"] == pytest.approx(60.0, abs=0.01)


def test_cift_dusum_korumasi_major_kapsaminda_ariza_sifir():
    """Aynı türbinde majör + normal arıza çakışırsa majör kapsamı için arıza 0 kalır."""
    df_c = _yat_slot(brut=100.0, possible=148.5)
    df_m = pd.DataFrame([{
        "plant_id": "9 - Saros WPP", "turbine": "WTG06", "event_type": "Tam Duruş",
        "power_limit_kw": None, "start_ts": "2026-11-28 10:00:00",
        "end_ts": "2026-11-28 11:00:00", "is_ongoing": 0, "status": "Tamamlandı",
    }])
    rutin = _routine_df([
        ("WTG06", "Manufacturer", "Gearbox fault", "2026-11-28 10:00:00", "2026-11-28 11:00:00", 60.0),
    ])
    rec = reconcile_curtailment_with_major_downtimes(
        df_c, df_major=df_m, now_dt=datetime.datetime(2026, 11, 29, 15, 0),
        use_scada=False, routine_events_by_plant={"9 - Saros WPP": rutin},
    ).iloc[0]
    # Majör: 5.5/148.5 x 148.5 x 1.0 = 5.5 MWh; arıza aynı kapsamda 0 olmalı
    assert rec["major_cakisma_dusum_mwh"] == pytest.approx(5.5, abs=0.05)
    assert rec["ariza_cakisma_dusum_mwh"] == 0.0
    assert rec["toplam_cakisma_dusum_mwh"] == pytest.approx(5.5, abs=0.05)
    assert rec["net_tam_talimat_kayip_mwh"] == pytest.approx(94.5, abs=0.05)


def test_yat_kendini_silme_korumasi_ariza_sifir():
    """YAT saatindeki RCS/OPC/operatör durdurmaları arıza düşümü üretmez."""
    df_c = _yat_slot(brut=60.0, possible=100.0)
    rutin = _routine_df([
        ("WTG01", "Owner", "Pause over RCS 13 (Remote pause by Owner)", "2026-11-28 10:00:00", "2026-11-28 11:00:00", 60.0),
        ("WTG02", "State", "Stop by OPC", "2026-11-28 10:00:00", "2026-11-28 11:00:00", 60.0),
        ("WTG03", "Manuel Duruş (HMI Manual Stop)", "HMI WTG Manual Stop", "2026-11-28 10:00:00", "2026-11-28 11:00:00", 60.0),
        ("WTG04", "Şalt Sahası / Nakil Hattı Kaynaklı Duruşlar", "Remote stop - Owner", "2026-11-28 10:00:00", "2026-11-28 11:00:00", 60.0),
        ("WTG05", "State", "Stop due to Active-Frequency Regulator", "2026-11-28 10:00:00", "2026-11-28 11:00:00", 60.0),
        ("WTG06", "Manufacturer", "Pause", "2026-11-28 10:00:00", "2026-11-28 11:00:00", 60.0),
        ("WTG07", "Utility", "Remote Pow=0,Reactive possible", "2026-11-28 10:00:00", "2026-11-28 11:00:00", 60.0),
    ])
    rec = reconcile_curtailment_with_major_downtimes(
        df_c, df_major=pd.DataFrame(), use_scada=False,
        routine_events_by_plant={"9 - Saros WPP": rutin},
    ).iloc[0]
    assert rec["ariza_cakisma_dusum_mwh"] == 0.0
    assert rec["ariza_aktif_turbin_sayisi"] == 0
    assert rec["net_tam_talimat_kayip_mwh"] == pytest.approx(60.0, abs=0.01)


def test_fiziksel_tavan_major_artı_ariza_brutu_asamaz():
    """major + arıza <= brüt ve net_tam >= 0 her zaman sağlanır."""
    df_c = _yat_slot(brut=5.0, possible=100.0)
    df_m = pd.DataFrame([{
        "plant_id": "9 - Saros WPP", "turbine": "WTG06", "event_type": "Tam Duruş",
        "power_limit_kw": None, "start_ts": "2026-11-20 00:00:00",
        "end_ts": None, "is_ongoing": 1, "status": "Aktif",
    }])
    rutin = _routine_df([
        ("WTG10", "Manufacturer", "Gearbox fault", "2026-11-28 10:00:00", "2026-11-28 11:00:00", 60.0),
    ])
    rec = reconcile_curtailment_with_major_downtimes(
        df_c, df_major=df_m, now_dt=datetime.datetime(2026, 11, 29, 15, 0),
        use_scada=False, routine_events_by_plant={"9 - Saros WPP": rutin},
    ).iloc[0]
    assert rec["major_cakisma_dusum_mwh"] + rec["ariza_cakisma_dusum_mwh"] <= 5.0 + 1e-9
    assert rec["toplam_cakisma_dusum_mwh"] <= 5.0 + 1e-9
    assert rec["net_tam_talimat_kayip_mwh"] >= 0.0


def test_detect_curtailment_capacity_anomalies_fuat():
    """Fuat 761 MWh/saat yakalanır, 25 MWh/saat normal satır yakalanmaz."""
    from services.curtailment_major_reconciler import detect_curtailment_capacity_anomalies
    df = pd.DataFrame([
        {"sheet_name": "Fuat", "start_dt": pd.Timestamp("2026-05-16 10:00:00"),
         "saatlik_kayip_mwh": 761.0, "talimat_suresi_saat": 1.0},
        {"sheet_name": "Fuat", "start_dt": pd.Timestamp("2026-05-16 11:00:00"),
         "saatlik_kayip_mwh": 25.0, "talimat_suresi_saat": 1.0},
    ])
    anoms = detect_curtailment_capacity_anomalies(df)
    assert len(anoms) == 1
    assert anoms.iloc[0]["sheet_name"] == "Fuat"
    assert anoms.iloc[0]["saatlik_kayip_mwh"] == 761.0


def _routine_no_dur_df(rows):
    """Duration kolonu OLMAYAN rutin event DataFrame'i (dar parquet okuma hali)."""
    return pd.DataFrame([{
        "Turbine": t, "Category": cat, "Event text": txt,
        "Time from": pd.Timestamp(s), "Time to": pd.Timestamp(e),
    } for t, cat, txt, s, e in rows])


def test_duration_yokken_30sn_elenir_120sn_dusulur():
    """Duration kolonu yokken süre Time from/to farkından türetilir."""
    from services.curtailment_major_reconciler import reconcile_curtailment_with_major_downtimes
    df_c = _yat_slot(brut=60.0, possible=100.0)
    rutin = _routine_no_dur_df([
        ("WTG01", "Manufacturer", "Gearbox oil pump fault", "2026-11-28 10:00:00", "2026-11-28 10:00:30"),
        ("WTG02", "Manufacturer", "Gearbox oil pump fault", "2026-11-28 10:00:00", "2026-11-28 10:02:00"),
    ])
    rec = reconcile_curtailment_with_major_downtimes(
        df_c, df_major=pd.DataFrame(), use_scada=False,
        routine_events_by_plant={"9 - Saros WPP": rutin},
    ).iloc[0]
    # Yalnız 120 sn'lik WTG02 düşülür (enerji-orantılı):
    # 100 x (5.5/148.5) x (120/3600) = 0.1235 MWh; 30 sn'lik WTG01 elenir.
    assert rec["ariza_cakisma_dusum_mwh"] == pytest.approx(0.12, abs=0.01)
    assert rec["ariza_aktif_turbinler"] == "WTG02"
    assert rec["net_tam_talimat_kayip_mwh"] == pytest.approx(60.0 - 0.12, abs=0.05)


def test_pencereden_once_baslayan_uzun_ariza_kacirilmaz(monkeypatch, tmp_path):
    """3 gün önce başlayıp YAT saatine sarkan arıza kesişimle yakalanır."""
    import pandas as pd
    import config.data_paths as dp
    from services.curtailment_major_reconciler import _load_routine_fault_index

    ep = tmp_path / "event.parquet"
    pd.DataFrame([{
        "Turbine": "WTG06", "Category": "Manufacturer", "Event text": "Gearbox fault",
        "Time from": pd.Timestamp("2026-11-25 10:00:00"),
        "Time to": pd.Timestamp("2026-11-28 10:30:00"),
        "Duration (Min)": 4320.0,
    }]).to_parquet(ep, index=False)
    monkeypatch.setattr(dp, "oku_event", lambda pid: str(ep))

    idx = _load_routine_fault_index(
        ["9 - Saros WPP"],
        pd.Timestamp("2026-11-28 10:00:00"),
        pd.Timestamp("2026-11-28 11:00:00"),
    )
    assert "9 - Saros WPP" in idx
    assert len(idx["9 - Saros WPP"]) == 1
    assert idx["9 - Saros WPP"][0]["turbine"] == "WTG06"


def test_bozuk_end_dt_satiri_pencereye_kirpar():
    """sure=1.0 ama end-start=12h ise çakışma 12:00-13:00 ile sınırlanır."""
    from services.curtailment_major_reconciler import reconcile_curtailment_with_major_downtimes
    df_c = pd.DataFrame([{
        "sheet_name": "Saros",
        "start_dt": pd.Timestamp("2026-11-28 12:00:00"),
        "end_dt": pd.Timestamp("2026-11-29 00:00:00"),
        "talimat_turu": "YAT TALİMATI",
        "talimat_suresi_saat": 1.0,
        "possible_power_mwh": 100.0,
        "kgup_mwh": 100.0,
        "yat_talimati_mwh": 60.0,
        "osos_uretim_mwh": 40.0,
        "saatlik_kayip_mwh": 60.0,
    }])
    rutin = _routine_df([
        ("WTG06", "Manufacturer", "Gearbox fault", "2026-11-28 16:00:00", "2026-11-28 16:30:00", 30.0),
        ("WTG07", "Scheduled maintenance", "Planlı bakım", "2026-11-28 12:30:00", "2026-11-28 12:45:00", 15.0),
    ])
    rec = reconcile_curtailment_with_major_downtimes(
        df_c, df_major=pd.DataFrame(), use_scada=False,
        routine_events_by_plant={"9 - Saros WPP": rutin},
    ).iloc[0]
    # 16:00 arızası pencere dışı -> 0; 12:30 arızası 0.25h düşer
    assert "WTG06" not in rec["ariza_aktif_turbinler"]
    assert rec["ariza_aktif_turbinler"] == "WTG07"
    assert rec["ariza_cakisma_dusum_mwh"] == pytest.approx(100.0 * (5.5 / 148.5) * 0.25, abs=0.05)


def test_ge_information_manual_stop_dusmez():
    """GE `Information | Manual Stop` operatör durdurması düşüm üretmez."""
    from services.curtailment_major_reconciler import reconcile_curtailment_with_major_downtimes
    df_c = _yat_slot(brut=60.0, possible=100.0)
    rutin = _routine_df([
        ("WTG01", "Information", "Manual Stop", "2026-11-28 10:00:00", "2026-11-28 11:00:00", 60.0),
    ])
    rec = reconcile_curtailment_with_major_downtimes(
        df_c, df_major=pd.DataFrame(), use_scada=False,
        routine_events_by_plant={"9 - Saros WPP": rutin},
    ).iloc[0]
    assert rec["ariza_cakisma_dusum_mwh"] == 0.0
    assert rec["ariza_aktif_turbin_sayisi"] == 0
    assert rec["net_tam_talimat_kayip_mwh"] == pytest.approx(60.0, abs=0.01)


def test_anomali_taramasi_vektorel_hizli_ve_dogru():
    """7.500 satırda doğru anomaliler yakalanır, HES/normal elenir, < 0.5 sn sürer."""
    import time
    from services.curtailment_major_reconciler import (
        detect_curtailment_capacity_anomalies,
        resolve_plant_identity,
    )
    _beklenen_vurus = set()
    rows = []
    for i in range(7500):
        _mod = i % 125
        _t0 = pd.Timestamp("2026-04-01") + pd.Timedelta(minutes=10 * i)
        if _mod == 0:
            rows.append({"sheet_name": "Saros", "start_dt": _t0,
                         "end_dt": _t0 + pd.Timedelta(hours=1),
                         "saatlik_kayip_mwh": 50000.0, "talimat_suresi_saat": 1.0})
            _beklenen_vurus.add(("Saros", _t0))
        elif _mod == 1:
            rows.append({"sheet_name": "Bandırma", "start_dt": _t0,
                         "end_dt": _t0 + pd.Timedelta(minutes=30),
                         "saatlik_kayip_mwh": 20000.0, "talimat_suresi_saat": float("nan")})
            _beklenen_vurus.add(("Bandırma", _t0))
        elif _mod == 2:
            rows.append({"sheet_name": "Deneme HES", "start_dt": _t0,
                         "end_dt": _t0 + pd.Timedelta(hours=1),
                         "saatlik_kayip_mwh": 50000.0, "talimat_suresi_saat": 1.0})
        elif _mod == 3:
            rows.append({"sheet_name": "QZX Test", "start_dt": _t0,
                         "end_dt": _t0 + pd.Timedelta(hours=1),
                         "saatlik_kayip_mwh": 50000.0, "talimat_suresi_saat": 1.0})
        elif _mod == 4:
            rows.append({"sheet_name": "Kıyıköy", "start_dt": _t0,
                         "end_dt": _t0 + pd.Timedelta(hours=1),
                         "saatlik_kayip_mwh": 3.5, "talimat_suresi_saat": 1.0})
        elif _mod == 5:
            rows.append({"sheet_name": "Fuat", "start_dt": _t0,
                         "end_dt": pd.NaT,
                         "saatlik_kayip_mwh": 761.0, "talimat_suresi_saat": float("nan")})
            _beklenen_vurus.add(("Fuat", _t0))
        elif _mod == 6:
            rows.append({"sheet_name": "Saros", "start_dt": _t0,
                         "end_dt": _t0 + pd.Timedelta(hours=1),
                         "saatlik_kayip_mwh": "bozuk", "talimat_suresi_saat": 1.0})
        elif _mod == 7:
            rows.append({"sheet_name": "Saros", "start_dt": _t0,
                         "end_dt": _t0 + pd.Timedelta(hours=1),
                         "saatlik_kayip_mwh": 0.0, "talimat_suresi_saat": 1.0})
        else:
            _s = ["Saros", "Bandırma", "Kıyıköy", "Fuat", "Mut"][(i % 5)]
            rows.append({"sheet_name": _s, "start_dt": _t0,
                         "end_dt": _t0 + pd.Timedelta(hours=1),
                         "saatlik_kayip_mwh": 2.0, "talimat_suresi_saat": 1.0})
    df = pd.DataFrame(rows)
    _t_basla = time.perf_counter()
    anoms = detect_curtailment_capacity_anomalies(df)
    _sure = time.perf_counter() - _t_basla
    assert list(anoms.columns) == ["sheet_name", "plant_id", "start_dt", "saatlik_kayip_mwh",
                                   "talimat_suresi_saat", "cap_mw", "esik_mwh"]
    assert _sure < 0.5, f"vektor tarama yavas: {_sure:.2f} sn"
    _bulunan = set(zip(anoms["sheet_name"].tolist(), pd.to_datetime(anoms["start_dt"]).tolist()))
    assert _bulunan == _beklenen_vurus
    # Orneksel satir dogrulugu: esik formulu ve yuvarlama birebir
    _ornek = anoms[(anoms["sheet_name"] == "Saros")].iloc[0]
    _pid, _cap = resolve_plant_identity("Saros")
    assert _ornek["plant_id"] == _pid
    assert _ornek["talimat_suresi_saat"] == pytest.approx(1.0)
    assert _ornek["cap_mw"] == pytest.approx(round(float(_cap), 2))
    assert _ornek["esik_mwh"] == pytest.approx(round(float(_cap) * 1.0 * 1.15, 2))
    # HES / bilinmeyen / normal satirlar elenmistir
    assert "Deneme HES" not in set(anoms["sheet_name"])
    assert "QZX Test" not in set(anoms["sheet_name"])
    assert (anoms["saatlik_kayip_mwh"] <= 3.5).sum() == 0


def test_plant_registry_mtime_onbellegi(tmp_path, monkeypatch):
    """Arka arkaya cagri tutarli doner, mutasyon onbellegi bozmaz, dosya degisince tazelenir."""
    import config.plant_registry as reg
    a = reg.list_plants()
    b = reg.list_plants()
    assert len(a) > 0
    assert a == b
    a[0]["id"] = "BOZUK"
    assert reg.list_plants()[0]["id"] != "BOZUK"
    assert "BOZUK" not in [p["id"] for p in reg.list_plants()]

    y = tmp_path / "plant_registry.yaml"
    y.write_text("plants:\n  - id: TMP-1\n    display_name: TMP Bir\n", encoding="utf-8")
    j = tmp_path / "plants.json"
    j.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(reg, "REGISTRY_PATH", y)
    monkeypatch.setattr(reg, "PLANTS_JSON", j)
    c = reg.list_plants()
    assert [p["id"] for p in c] == ["TMP-1"]
    assert reg.list_plants() == c
