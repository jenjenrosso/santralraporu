# -*- coding: utf-8 -*-
"""Saros Hibrit GES Fiziksel Tahmin & RES Öncelikli Dağıtım Birim Testleri."""
import numpy as np
import pandas as pd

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
    assert out.loc[0, "ges_ana_mw"] > out.loc[0, "ges_dm1_mw"] * 4.0
    assert abs(out.loc[0, "ges_pot_mw"] - (out.loc[0, "ges_ana_mw"] + out.loc[0, "ges_dm1_mw"])) < 0.05
    assert out.loc[1, "ges_pot_mw"] == 0.0
