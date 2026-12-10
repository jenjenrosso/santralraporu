"""4 kademeli majör duruş rüzgar kaskadı regresyon testleri (izole, tmp_path).

Kapsam DIŞI dokunulmazlar burada da geçerli: gerçek `data/` dizinine,
`major_downtimes.db`'ye ve ağa testler ASLA dokunmaz (gerekli yerler
monkeypatch ile taklit edilir).
"""
import numpy as np
import pandas as pd
import pytest


def _syn_curve():
    ws = np.arange(0.0, 26.0, 1.0)
    pw = np.clip((ws - 3.0) * 150.0, 0.0, 3000.0)
    return ws, pw


def _meta(plant="TEST_WPP"):
    return {
        plant: {
            "WTG01": {"turbine": "WTG01", "model": "V90", "latitude": 40.0, "longitude": 28.0,
                      "altitude_m": 400.0, "total_hub_altitude_m": 480.0, "capacity_kw": 3000.0},
            "WTG02": {"turbine": "WTG02", "model": "V90", "latitude": 40.001, "longitude": 28.001,
                      "altitude_m": 402.0, "total_hub_altitude_m": 482.0, "capacity_kw": 3000.0},
        }
    }


def _patch_base(monkeypatch, tmp_path, scada_rows=None, om_rows=None):
    """Disk okumalarını tmp_path'e yönlendirir; eğriyi sentetik verir."""
    import services.major_downtime_service as mds
    import config.data_paths as dp
    import loaders.metadata_loader as ml

    scada_p = tmp_path / "scada.parquet"
    if scada_rows is not None:
        pd.DataFrame(scada_rows).to_parquet(scada_p, index=False)
    om_p = tmp_path / "open_meteo_cache.parquet"
    if om_rows is not None:
        pd.DataFrame(om_rows).to_parquet(om_p, index=False)

    monkeypatch.setattr(dp, "oku_scada", lambda pid: str(scada_p))
    monkeypatch.setattr(dp, "oku_imputed", lambda pid: str(tmp_path / "yok_imputed.parquet"))
    monkeypatch.setattr(dp, "oku_ortak", lambda name: str(om_p) if "open_meteo" in str(name) else str(tmp_path / name))
    monkeypatch.setattr(ml, "load_turbine_metadata", lambda: _meta())
    monkeypatch.setattr(
        mds, "_resolve_turbine_power_curve",
        lambda pid, turb: (_syn_curve()[0].copy(), _syn_curve()[1].copy(), 3000.0),
    )
    # Sıcaklık doldurmayı hermetik tut (gerçek önbelleğe dokunmaz).
    import loaders.meteo_service as ms
    monkeypatch.setattr(
        ms, "fill_missing_temp_from_local_cache",
        lambda ts, vals, plant_name=None, fallback_c=15.0, cache_path=None: np.full(len(np.asarray(ts)), 15.0, dtype=float),
    )
    return mds


def _scada_10min(start, hours, turbines_wind):
    """turbines_wind: {turb: ws | callable(ts)->ws} -> satır listesi."""
    rows = []
    ts = pd.Timestamp(start)
    for i in range(int(hours * 6)):
        t = ts + pd.Timedelta(minutes=10 * i)
        for turb, w in turbines_wind.items():
            rows.append({"PCTimeStamp": t, "Turbine": turb,
                         "WindSpeed_ms": float(w(t)) if callable(w) else float(w)})
    return rows


def test_k1_k2_neighbor_gap_filled_with_own_curve(monkeypatch, tmp_path):
    """Hedef türbinde boşluk varken en yakın komşunun SCADA rüzgarı kullanılır;
    enerji HEP hedefin kendi eğrisiyle hesaplanır (`Komşu` kaynağı)."""
    mds = _patch_base(monkeypatch, tmp_path, scada_rows=_scada_10min(
        "2026-03-01 00:00", 6,
        {"WTG02": 10.0,
         "WTG01": lambda t: 10.0 if t < pd.Timestamp("2026-03-01 02:00") or t >= pd.Timestamp("2026-03-01 04:00") else np.nan},
    ))
    out = mds.compute_major_downtime_loss(
        "TEST_WPP", "WTG01",
        pd.Timestamp("2026-03-01 00:00"), pd.Timestamp("2026-03-01 06:00"),
    )
    assert "Komşu" in out["source"], out
    assert out["lost_kwh"] > 0
    # 6 saatin tamamı 10 m/s -> eğri ~1050 kW; 4 sa SCADA + 2 sa komşu ≈ 6300 kWh.
    assert 6000.0 < out["lost_kwh"] < 6600.0, out
    assert out["coverage_pct"] >= 95.0
    assert "kapsam)" not in out["source"]


def test_k2_k3_k4_remote_fetch_gating(monkeypatch, tmp_path):
    """SCADA yokken yerel Open-Meteo kullanılır; arşiv yalnızca izinliyken ve
    yalnızca `allow_remote_fetch=True` iken ağa çıkılır."""
    import loaders.meteo_service as ms
    calls = []
    mds = _patch_base(
        monkeypatch, tmp_path,
        scada_rows=[{"PCTimeStamp": pd.Timestamp("2026-03-01 00:00"), "Turbine": "WTG99", "WindSpeed_ms": 5.0}],
        om_rows=[{"Plant": "TEST_WPP", "PCTimeStamp": pd.Timestamp("2026-03-01 00:00") + pd.Timedelta(hours=h),
                  "WindSpeed": 8.0, "Temperature": 10.0, "WindDirection": 90.0} for h in range(6)],
    )

    def fake_fetch(plant_name, lat, lon, start_time, end_time):
        calls.append((plant_name, str(start_time), str(end_time)))
        df = pd.DataFrame({
            "Plant": [plant_name] * 6,
            "PCTimeStamp": [pd.Timestamp("2026-03-01 00:00") + pd.Timedelta(hours=h) for h in range(6)],
            "WindSpeed": [9.0] * 6, "Temperature": [10.0] * 6, "WindDirection": [90.0] * 6,
        })
        om_p = tmp_path / "open_meteo_cache.parquet"
        try:
            old = pd.read_parquet(om_p)
        except Exception:
            old = pd.DataFrame(columns=["Plant", "PCTimeStamp", "WindSpeed", "Temperature", "WindDirection"])
        pd.concat([old, df]).drop_duplicates(subset=["Plant", "PCTimeStamp"]).to_parquet(om_p, index=False)
        return df

    monkeypatch.setattr(ms, "get_open_meteo_data", fake_fetch)

    # K3: yerel OM yeterli -> ağa çıkılmaz, kaynak Open-Meteo olur.
    out_local = mds.compute_major_downtime_loss(
        "TEST_WPP", "WTG01",
        pd.Timestamp("2026-03-01 00:00"), pd.Timestamp("2026-03-01 06:00"),
        allow_remote_fetch=False,
    )
    assert calls == []
    assert out_local["source"] == "Open-Meteo + Güç Eğrisi", out_local
    assert out_local["lost_kwh"] > 0

    # K4: OM boş aralık + izin -> fetcher çağrılır.
    (tmp_path / "open_meteo_cache.parquet").unlink()
    mds2 = _patch_base(monkeypatch, tmp_path, scada_rows=[
        {"PCTimeStamp": pd.Timestamp("2026-03-01 00:00"), "Turbine": "WTG99", "WindSpeed_ms": 5.0},
    ])
    out_remote = mds2.compute_major_downtime_loss(
        "TEST_WPP", "WTG01",
        pd.Timestamp("2026-03-01 00:00"), pd.Timestamp("2026-03-01 06:00"),
        allow_remote_fetch=True,
    )
    assert len(calls) == 1 and calls[0][0] == "TEST_WPP", calls
    assert "Open-Meteo" in out_remote["source"] and "kapsam)" not in out_remote["source"], out_remote

    # Aynı boş aralık izinsiz -> fetcher çağrılmaz, kayıp 0 + 'Rüzgar Verisi Yok'.
    (tmp_path / "open_meteo_cache.parquet").unlink(missing_ok=True)
    out_nofetch = mds2.compute_major_downtime_loss(
        "TEST_WPP", "WTG01",
        pd.Timestamp("2026-03-01 00:00"), pd.Timestamp("2026-03-01 06:00"),
        allow_remote_fetch=False,
    )
    assert len(calls) == 1, calls
    assert out_nofetch["source"] == "Rüzgar Verisi Yok", out_nofetch
    assert out_nofetch["lost_kwh"] == 0.0


def test_coverage_tag_and_refresh_skip_rule(monkeypatch, tmp_path):
    """Kısmi kapsam `%XX kapsam` etiketi alır ve refresh atlama kuralına takılmaz;
    tam SCADA kayıtlar atlanır, manuel kayıtlara dokunulmaz."""
    import services.major_downtime_service as mds
    _patch_base(monkeypatch, tmp_path, scada_rows=_scada_10min(
        "2026-03-01 00:00", 6, {"WTG01": 10.0},
    ))
    # Yalnızca ilk 3 saati kapsayan hedef dışı aralık -> %50 kapsam.
    out = mds.compute_major_downtime_loss(
        "TEST_WPP", "WTG01",
        pd.Timestamp("2026-03-01 00:00"), pd.Timestamp("2026-03-01 12:00"),
    )
    assert "(%50 kapsam)" in out["source"], out
    assert out["coverage_pct"] == pytest.approx(50.0)

    import repositories.major_downtime_repo as repo
    seen_calc = []

    def fake_list(plant_id=None, include_archived=False):
        return pd.DataFrame([
            {"id": 1, "plant_id": "TEST_WPP", "turbine": "WTG01", "component": "X",
             "start_ts": "2026-03-01 00:00:00", "end_ts": "2026-03-01 06:00:00",
             "is_ongoing": 0, "manual_lost_kwh": None, "computed_lost_kwh": 1.0,
             "loss_source": "SCADA + Güç Eğrisi", "event_type": "Tam Duruş", "power_limit_kw": None},
            {"id": 2, "plant_id": "TEST_WPP", "turbine": "WTG01", "component": "X",
             "start_ts": "2026-03-01 00:00:00", "end_ts": "2026-03-01 12:00:00",
             "is_ongoing": 0, "manual_lost_kwh": None, "computed_lost_kwh": 1.0,
             "loss_source": "SCADA + Güç Eğrisi (%50 kapsam)", "event_type": "Tam Duruş", "power_limit_kw": None},
            {"id": 3, "plant_id": "TEST_WPP", "turbine": "WTG01", "component": "X",
             "start_ts": "2026-03-01 00:00:00", "end_ts": "2026-03-01 06:00:00",
             "is_ongoing": 0, "manual_lost_kwh": 999.0, "computed_lost_kwh": 999.0,
             "loss_source": "Manuel Giriş", "event_type": "Tam Duruş", "power_limit_kw": None},
        ])

    saved = {}

    def fake_upsert(rec, db_path=None, preserve_audit=False):
        saved[int(rec["id"])] = dict(rec)
        return int(rec["id"])

    def fake_calc(pid, turb, s, e, power_limit_kw=None, allow_remote_fetch=False):
        seen_calc.append((pid, turb))
        return {"lost_kwh": 1234.5, "lost_kwh_iec": 1234.5, "source": "SCADA + Güç Eğrisi", "coverage_pct": 100.0}

    # refresh, list_major_downtimes'i modül-seviyesinde import eder; mds ad alanını yama.
    monkeypatch.setattr(mds, "list_major_downtimes", fake_list)
    monkeypatch.setattr(mds, "compute_major_downtime_loss", fake_calc)
    # upsert refresh içinde fonksiyondan import edilir; repo ad alanını yama.
    monkeypatch.setattr(repo, "upsert_major_downtime", fake_upsert)

    res = mds.refresh_major_downtimes_for_plant(plant_id="TEST_WPP", force_all=False, allow_remote_fetch=False)
    # id=1 tam SCADA -> atlanır; id=2 kapsam etiketli -> hesaplanır; id=3 manuel -> dokunulmaz.
    assert res["checked"] == 1, res
    assert 2 in saved and 1 not in saved and 3 not in saved, saved.keys()
    assert seen_calc == [("TEST_WPP", "WTG01")]

    # force_all=True manuel harici hepsini tarar (id=1 ve id=2), manuel yine korunur.
    saved.clear()
    seen_calc.clear()
    res2 = mds.refresh_major_downtimes_for_plant(plant_id="TEST_WPP", force_all=True, allow_remote_fetch=False)
    assert res2["checked"] == 2, res2
    assert 3 not in saved
