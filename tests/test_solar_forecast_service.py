# -*- coding: utf-8 -*-
"""Saros Hibrit GES Fiziksel Tahmin & RES Öncelikli Dağıtım Birim Testleri."""
import numpy as np
import pandas as pd
import pytest

from services.solar_forecast_service import (
    SAROS_GES_AC_LIMIT_MW,
    SAROS_HYBRID_LICENSE_MW,
    _combine_saros_ab_gti,
    apply_hybrid_res_priority_dispatch,
    compute_pv_ac_power_mw,
)


def test_pv_ac_power_respects_night_cutoff_temp_derate_and_ac_cap():
    """Gece (<5 W/m²) 0 MW, yüksek sıcaklıkta termal düşüş ve 84.76 MW AC tavanı korunmalı."""
    gti = np.array([0.0, 4.0, 800.0, 800.0, 1200.0])
    temp = np.array([15.0, 15.0, 15.0, 40.0, 10.0])
    p = compute_pv_ac_power_mw(gti, temp)
    assert p[0] == 0.0
    assert p[1] == 0.0
    # Aynı ışınımda 40°C ortamda güç 15°C ortamdan daha düşük olmalı (NOCT=45, gamma=-0.35%/°C)
    assert p[3] < p[2]
    # AC inverter tavanı 84.76 MW asla aşılmamalı
    assert p[4] <= SAROS_GES_AC_LIMIT_MW + 1e-6


def test_hybrid_res_priority_dispatch_uses_license_143_5_mw():
    """RES öncelikli: 120 MW RES + 68 MW GES -> 23.5 MW GES şebekeye, 44.5 MW GES kırpılır, toplam 143.5 MW."""
    res = np.array([120.0, 50.0, 143.5])
    ges = np.array([68.0, 60.0, 40.0])
    out = apply_hybrid_res_priority_dispatch(res, ges, license_limit_mw=SAROS_HYBRID_LICENSE_MW)
    assert out["ges_export_mw"][0] == 23.5
    assert out["ges_clipped_mw"][0] == 44.5
    assert out["hybrid_total_mw"][0] == 143.5
    # Düşük rüzgarda kırpılma sıfır
    assert out["ges_export_mw"][1] == 60.0
    assert out["ges_clipped_mw"][1] == 0.0
    assert out["hybrid_total_mw"][1] == 110.0
    # Tam rüzgarda GES'in tamamı kırpılır
    assert out["ges_export_mw"][2] == 0.0
    assert out["ges_clipped_mw"][2] == 40.0


def test_combine_saros_ab_gti_weights_74_and_20_mwp():
    """DM-1 (Tali TM, 20.50 MWp) + DM-2..5 (Ana Trafo, 73.45 MWp) ayrı ışınımlar toplanıp 84.76 MW AC ile sınırlanmalı."""
    ts = pd.date_range("2026-07-15 12:00:00", periods=2, freq="h")
    df_dm1 = pd.DataFrame({"Timestamp": ts, "gti_wm2": [500.0, 0.0], "ghi_wm2": [450.0, 0.0], "temp_c": [25.0, 18.0], "cloud_pct": [40.0, 0.0]})
    df_ana = pd.DataFrame({"Timestamp": ts, "gti_wm2": [900.0, 0.0], "ghi_wm2": [850.0, 0.0], "temp_c": [25.0, 18.0], "cloud_pct": [5.0, 0.0]})
    out = _combine_saros_ab_gti(df_dm1, df_ana, pr=0.84)
    assert len(out) == 2
    # Ana Trafo (73.45 MWp) / Tali TM DM-1 (20.50 MWp) ağırlık oranı ışınım birleştirmede
    # gerçekten kullanılmalı (gevşek "> dm1 * 4" eşitsizliği yerine ağırlıklı ortalama).
    w_ana = 73.45 / (73.45 + 20.50)
    w_dm1 = 20.50 / (73.45 + 20.50)
    assert out.loc[0, "gti_wm2"] == pytest.approx(900.0 * w_ana + 500.0 * w_dm1, abs=0.1)
    assert out.loc[0, "ghi_wm2"] == pytest.approx(850.0 * w_ana + 450.0 * w_dm1, abs=0.1)
    assert abs(out.loc[0, "ges_pot_mw"] - (out.loc[0, "ges_ana_mw"] + out.loc[0, "ges_dm1_mw"])) < 0.05
    assert out.loc[1, "ges_pot_mw"] == 0.0


def test_fetch_saros_ges_forecast_persists_disk_cache_and_recovers_on_api_error(tmp_path, monkeypatch):
    """Canlı GES verisi diske kaydedilmeli; API çökerse boş dönmek yerine disk önbelleğini kurtarmalı;
    ilk hata boş döndüyse bir sonraki canlı deneme kilitlenmemeli."""
    import os
    import time
    import services.solar_forecast_service as sfs

    cache_p = tmp_path / "ges_cache.parquet"
    monkeypatch.setattr(sfs, "_saros_ges_cache_path", lambda d, t, m: str(cache_p))
    monkeypatch.setattr(
        sfs,
        "calibrate_saros_ges_pr_cached",
        lambda tilt_deg=30.0: {"pr": 0.84, "calibrated": False, "note": "test"},
    )
    monkeypatch.setattr(sfs, "get_saros_solar_mos_calibration", lambda: (pd.DataFrame(), {}))

    call_cnt = {"n": 0}
    ts = pd.date_range("2026-12-18 10:00:00", periods=4, freq="h")

    def _mock_fetch(lat, lon, tilt_deg, azimuth_deg, forecast_days=None, **kw):
        call_cnt["n"] += 1
        if call_cnt["n"] == 1:
            raise RuntimeError("Simulated Open-Meteo 429")
        if call_cnt["n"] >= 4:
            raise RuntimeError("Simulated Open-Meteo outage")
        return pd.DataFrame(
            {"Timestamp": ts, "gti_wm2": [0.0, 500.0, 600.0, 400.0], "ghi_wm2": [0.0, 450.0, 550.0, 350.0], "temp_c": [15.0] * 4, "cloud_pct": [10.0] * 4}
        )

    monkeypatch.setattr(sfs, "_fetch_open_meteo_gti_single", _mock_fetch)

    # 1) İlk hata + disk yok -> boş döner ama kilitlenmez
    df0, c0 = sfs.fetch_saros_ges_forecast(days=7, tilt_deg=30.0, apply_snapshot_mos=True)
    assert df0.empty and c0["cache_fallback"] is False

    # 2) İkinci deneme -> canlı başarı + diske yazar
    df1, c1 = sfs.fetch_saros_ges_forecast(days=7, tilt_deg=30.0, apply_snapshot_mos=True)
    assert len(df1) == 4 and cache_p.exists()
    assert c1["from_cache"] is False and c1["cache_fallback"] is False

    # 3) Taze (<24 saat) çağrıda Open-Meteo hiç çağrılmaz — 24 saat kota kilidi
    n_before = call_cnt["n"]
    df2, c2 = sfs.fetch_saros_ges_forecast(days=7, tilt_deg=30.0, apply_snapshot_mos=True)
    assert len(df2) == 4 and call_cnt["n"] == n_before and c2["from_cache"] is True and c2["cache_fallback"] is False

    # 3b) 7 günlük disk önbelleği daha kısa istekleri (days=3) tek dosyadan karşılar; 0 HTTP
    df2b, c2b = sfs.fetch_saros_ges_forecast(days=3, tilt_deg=30.0, apply_snapshot_mos=True)
    assert len(df2b) == 4 and call_cnt["n"] == n_before and c2b["from_cache"] is True

    # 4) Cache 24 saati aşsın + API çöksün -> disk yedeğinden kurtarır (boş ekrana düşmez!)
    old_t = time.time() - 90000
    os.utime(cache_p, (old_t, old_t))
    df3, c3 = sfs.fetch_saros_ges_forecast(days=7, tilt_deg=30.0, apply_snapshot_mos=True)
    assert len(df3) == 4 and c3["cache_fallback"] is True and c3["cache_ts"] is not None

