# -*- coding: utf-8 -*-
"""
Türbin Meta Verisi Çözümleme (Rakım / Referans Yoğunluk / Rotor Çapı) Sözleşme Testleri
=======================================================================================
Saros (27 türbin) ve Pelit (14 türbin) `turbine_metadata.json` içinde seri numarası
anahtarlarıyla (`53197363`, `designation: "T01"`) kayıtlıdır; SCADA verisinde ise
`WTG01..WTGxx` kodları kullanılır. Doğrudan `plant_meta.get(turbine)` çağrısı bu iki
sahada 0 eşleşme döndürüp sessizce `550 m / 1.225 kg/m³` yedeğine düşer.

Bu test paketi:
  1. `resolve_turbine_meta`'nın seri-no anahtarlı Pelit/Saros sözlüklerini `WTGxx` ile
     doğru çözdüğünü,
  2. `tab_before_after_pc._apply_density_norm`'un Pelit seri-no sözlüğünde `2268 m / 0.975`
     gerçek değerini kullandığını (asla `550 m / 1.225` yedeğine düşmediğini),
  3. Kod tabanında `total_hub_altitude_m` okuyan 7 düzeltilmiş modülün artık doğrudan
     `plant_meta.get(...)` kullanmadığını,
  4. Canlı `turbine_metadata.json` varsa Pelit (`14/14`) ve Saros (`27/27`) tüm türbinlerinin
     gerçek rakım ve referans yoğunlukla çözüldüğünü kilitler.
"""
from __future__ import annotations

from pathlib import Path
import re

import numpy as np
import pandas as pd
import pytest

from calculators.atmospheric import normalize_wind_speed_iec
from loaders.metadata_loader import load_turbine_metadata, resolve_turbine_meta
from views.components.tab_before_after_pc import _apply_density_norm


def _pelit_serial_plant_meta():
    return {
        "53197363": {
            "turbine": "53197363",
            "designation": "T01",
            "model": "N163/5.X",
            "manufacturer": "Nordex",
            "capacity_kw": 5900.0,
            "altitude_m": 2160.0,
            "hub_height_m": 108.0,
            "total_hub_altitude_m": 2268.0,
            "rotor_diameter_m": 163.0,
            "power_curve": "PC25",
            "reference_air_density_kg_m3": 0.975,
        }
    }


def test_resolve_turbine_meta_handles_serial_keyed_pelit_and_saros():
    pmeta = _pelit_serial_plant_meta()
    for query in ("WTG01", "wtg01", "T01", "53197363"):
        resolved = resolve_turbine_meta(pmeta, query)
        assert resolved["total_hub_altitude_m"] == pytest.approx(2268.0)
        assert resolved["reference_air_density_kg_m3"] == pytest.approx(0.975)
        assert resolved["rotor_diameter_m"] == pytest.approx(163.0)


def test_before_after_density_norm_uses_real_pelit_altitude_not_550m_fallback():
    """
    Pelit WTG01 seri-no anahtarlı sözlükte bile 2268 m ve 0.975 kg/m³ kullanmalı;
    eski `plant_meta.get('WTG01', {})` hatasındaki gibi 550 m / 1.225'e düşmemeli.
    """
    pmeta = _pelit_serial_plant_meta()
    df = pd.DataFrame(
        {
            "WindSpeed_ms": [6.0, 8.0, 10.0, 12.0],
            "AmbientTemp_C": [10.0, 12.0, 15.0, 18.0],
        }
    )
    got = _apply_density_norm(df, "WindSpeed_ms", "AmbientTemp_C", pmeta, "WTG01", use_density=True)
    expected_real = normalize_wind_speed_iec(
        df["WindSpeed_ms"].values,
        df["AmbientTemp_C"].values,
        hub_altitude_m=2268.0,
        rho_ref=0.975,
    )
    wrong_fallback = normalize_wind_speed_iec(
        df["WindSpeed_ms"].values,
        df["AmbientTemp_C"].values,
        hub_altitude_m=550.0,
        rho_ref=1.225,
    )
    assert np.allclose(got, expected_real, rtol=1e-9, atol=1e-9)
    assert not np.allclose(got, wrong_fallback, rtol=1e-3)


def test_all_fixed_altitude_consumers_use_resolve_turbine_meta():
    """Sözleşme: 7 modülün hiçbiri doğrudan `plant_meta.get(t)` ile rakım aramamalı."""
    repo_root = Path(__file__).resolve().parents[1]
    targets = [
        "views/components/tab_before_after_pc.py",
        "views/components/tab_power_curve.py",
        "views/components/performance_loss_report.py",
        "views_analysis/filo_tabs/tab_power_grid.py",
        "views_analysis/wind_tabs/tab_rca_diagnostic.py",
        "processing/loss/iec_loss.py",
        "processing/reporting/pdf_report.py",
    ]
    bad_direct_lookup = re.compile(
        r"(?:plant_meta|plant_meta_rc)\s*\.get\(\s*(?:turbine|selected_turbine|t_name|turb|sel_diag_turb)\b"
    )
    for rel in targets:
        src = (repo_root / rel).read_text(encoding="utf-8")
        assert "resolve_turbine_meta(" in src, f"{rel} must call resolve_turbine_meta()"
        assert not bad_direct_lookup.search(src), f"{rel} still contains direct plant_meta.get(turbine)"


def test_live_metadata_resolves_all_pelit_and_saros_wtg_codes():
    """Canlı turbine_metadata.json mevcutsa Pelit (14/14) ve Saros (27/27) tam çözülmeli."""
    meta_all = load_turbine_metadata()
    if not meta_all or "10 - Pelit WPP" not in meta_all or "9 - Saros WPP" not in meta_all:
        pytest.skip("Canlı turbine_metadata.json bu ortamda mevcut değil.")

    pelit = meta_all["10 - Pelit WPP"]
    for i in range(1, 15):
        m = resolve_turbine_meta(pelit, f"WTG{i:02d}")
        assert m, f"Pelit WTG{i:02d} çözülemedi"
        assert float(m["total_hub_altitude_m"]) >= 2200.0
        assert float(m["reference_air_density_kg_m3"]) == pytest.approx(0.975)

    saros = meta_all["9 - Saros WPP"]
    for i in range(1, 28):
        m = resolve_turbine_meta(saros, f"WTG{i:02d}")
        assert m, f"Saros WTG{i:02d} çözülemedi"
        assert float(m["total_hub_altitude_m"]) >= 400.0
        assert float(m["reference_air_density_kg_m3"]) == pytest.approx(1.15)
