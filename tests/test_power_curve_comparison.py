# -*- coding: utf-8 -*-
"""
Müdahale Öncesi / Sonrası Güç Eğrisi (IEC 61400-12-1) Birim & Sözleşme Testleri
===============================================================================
Kapsam:
  1. Cut-in (3,0 m/s, Garanti 19 kW) küçük payda patlamasına karşı bağışıklık (Pelit WTG01 vakası)
  2. Ortak bin & ortak rüzgâr ağırlığı (elma-elma) ve eksik yüksek-rüzgâr kapsam bildirimi
  3. Cebirsel özdeşlik ve ters-simetri (before ↔ after değişince işaret tersine döner)
  4. Muhafazakâr aylık kazanç (eksik yüksek rüzgârda ΔP = 0, %100 yeniden ölçekleme yok, Theo olmadan da çalışır)
  5. Sıfır ortak bin / tek dönem / kötüleşme (negatif) sınır durumları
  6. UI + Teams kart renderer entegrasyon sözleşmesi
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from calculators.power_curve_comparison import (
    compute_before_after_metrics,
    compute_energy_weighted_deviation,
    format_compact_coverage_label,
    format_coverage_notice,
)
from services.before_after_card_renderer import render_before_after_snapshot


def _pelit_like_curves():
    """Pelit WTG01 (12.09.2026 ± 30 Gün) bin yapısını birebir temsil eden sentetik veri."""
    bef = pd.DataFrame(
        [
            (3.0, 73.1, 34, 19.0),
            (3.5, 135.2, 74, 103.0),
            (4.0, 218.4, 93, 216.0),
            (6.0, 854.9, 238, 955.0),
            (8.0, 2061.5, 176, 2347.0),
            (9.0, 2778.9, 162, 3254.0),
            (10.0, 3499.0, 130, 4122.0),
            (11.0, 4149.0, 125, 4894.0),
            # Sonrası'nda hiç görülmemiş yüksek rüzgâr binleri:
            (12.0, 4823.9, 107, 5450.0),
            (13.0, 5381.2, 71, 5760.0),
            (15.0, 5828.4, 20, 5900.0),
        ],
        columns=["Wind_Bin", "Power_kW", "count", "Theo_Power"],
    )
    aft = pd.DataFrame(
        [
            # Cut-in'de +305% oran (76.9 vs 19.0 kW), yüksek enerjide garantinin altında!
            (3.0, 76.9, 135, 19.0),
            (3.5, 155.5, 139, 103.0),
            (4.0, 271.3, 156, 216.0),
            (6.0, 975.6, 235, 955.0),
            (8.0, 2310.4, 147, 2347.0),
            (9.0, 3110.6, 137, 3254.0),
            (10.0, 3828.2, 82, 4122.0),
            (11.0, 4736.5, 15, 4894.0),
        ],
        columns=["Wind_Bin", "Power_kW", "count", "Theo_Power"],
    )
    return bef, aft


def test_cut_in_ratio_does_not_explode_energy_weighted_deviation():
    """
    Pelit WTG01 regresyonu: 3,0 m/s cut-in bininde Garanti 19 kW, Fiili 76,9 kW (+305%)
    iken 8–11 m/s bandı garantinin altındaysa enerji-ağırlıklı sapma NEGATİF kalmalı
    (eski count-ağırlıklı oran formülü bunu sahte +22% civarına fırlatıyordu).
    """
    bef, aft = _pelit_like_curves()
    dev_aft_all = compute_energy_weighted_deviation(aft)
    assert dev_aft_all < 0.0, f"Cut-in oranı enerji-ağırlıklı sapmayı pozitife fırlatmamalı: {dev_aft_all}"

    m = compute_before_after_metrics(bef, aft)
    assert m.used_common_bins is True
    assert m.dev_after < 0.0
    assert m.dev_before < m.dev_after < 0.0
    assert 8.0 < m.improvement_pp < 15.0  # Fiziksel iyileşme (~11 puan), asla +29 puan değil


def test_missing_high_wind_bins_excluded_and_reported_transparently():
    """
    Sonrası'nda olmayan 12, 13, 15 m/s binleri:
    - Ortak bin sapmasını ve Net İyileşmeyi ASLA değiştirmemeli (elma-elma değişmezliği),
    - only_before_bins ve before_common_share_pct ile şeffaf raporlanmalı,
    - format_coverage_notice 'info' seviyesinde açık uyarı dönmeli.
    """
    bef_full, aft = _pelit_like_curves()
    bef_common_only = bef_full[bef_full["Wind_Bin"] <= 11.0].copy()

    m_full = compute_before_after_metrics(bef_full, aft)
    m_trim = compute_before_after_metrics(bef_common_only, aft)

    # Ortak bin metrikleri birebir aynı kalmalı
    assert m_full.dev_before == pytest.approx(m_trim.dev_before, abs=1e-9)
    assert m_full.dev_after == pytest.approx(m_trim.dev_after, abs=1e-9)
    assert m_full.improvement_pp == pytest.approx(m_trim.improvement_pp, abs=1e-9)
    assert m_full.relative_gain_pct == pytest.approx(m_trim.relative_gain_pct, abs=1e-9)

    # Kapsam ve dışlanan binler doğru raporlanmalı
    assert m_full.only_before_bins == (12.0, 13.0, 15.0)
    assert m_full.only_after_bins == ()
    assert m_full.common_min_ws == pytest.approx(3.0)
    assert m_full.common_max_ws == pytest.approx(11.0)
    assert 80.0 < m_full.before_common_share_pct < 86.0
    assert m_full.after_common_share_pct == pytest.approx(100.0)

    lvl, msg = format_coverage_notice(m_full)
    assert lvl == "info"
    assert "3.0–11.0 m/s" in msg
    assert "12.0" in msg and "15.0" in msg
    assert "ΔP = 0" in msg
    assert "((" not in msg and ":**" in msg

    lvl_trim, msg_trim = format_coverage_notice(m_trim)
    assert lvl_trim == "caption"
    assert "%100 kapsam" in msg_trim
    assert "Ortak bin: 3.0-11.0 m/s" in format_compact_coverage_label(m_full)


def test_algebraic_identity_and_antisymmetry():
    """
    Ortak rüzgâr ağırlığı w = N_bef + N_aft sayesinde:
      1. improvement_pp == dev_after - dev_before
      2. before ve after yer değiştirince improvement_pp tam ters işaretli olur
    """
    bef, aft = _pelit_like_curves()
    m_fwd = compute_before_after_metrics(bef, aft)
    m_rev = compute_before_after_metrics(aft, bef)

    assert m_fwd.improvement_pp == pytest.approx(m_fwd.dev_after - m_fwd.dev_before, abs=1e-12)
    assert m_fwd.dev_before == pytest.approx(m_rev.dev_after, abs=1e-12)
    assert m_fwd.dev_after == pytest.approx(m_rev.dev_before, abs=1e-12)
    assert m_fwd.improvement_pp == pytest.approx(-m_rev.improvement_pp, abs=1e-12)


def test_conservative_monthly_gain_does_not_inflate_missing_bins():
    """
    Öncesi'nde 50% ortak bin (+100 kW iyileşme), 50% ortak olmayan yüksek rüzgâr bini varsa:
    - Muhafazakâr aylık kazanç = 100 kW * 0.50 * 720 / 1000 = +36.0 MWh olmalı
      (eski yeniden ölçekli kod +72.0 MWh ile 2 kat şişiriyordu!).
    - Theo_Power sütunu olmasa bile est_gain_mwh doğru hesaplanmalı.
    """
    bef = pd.DataFrame(
        [
            (7.0, 1000.0, 100),
            (13.0, 5000.0, 100),  # Sonrası'nda yok -> ΔP = 0 kabul edilmeli
        ],
        columns=["Wind_Bin", "Power_kW", "count"],
    )
    aft = pd.DataFrame(
        [
            (7.0, 1100.0, 80),
        ],
        columns=["Wind_Bin", "Power_kW", "count"],
    )
    m = compute_before_after_metrics(bef, aft)
    assert np.isnan(m.dev_before)
    assert np.isnan(m.dev_after)
    assert m.est_gain_mwh == pytest.approx(36.0, abs=1e-9)


def test_zero_overlap_and_single_period_and_degradation_edge_cases():
    """Ortak bin yoksa uydurma yapılmaz; tek dönemde kendi sapması döner; kötüleşmede negatif olur."""
    bef = pd.DataFrame([(5.0, 500.0, 50, 500.0)], columns=["Wind_Bin", "Power_kW", "count", "Theo_Power"])
    aft_disjoint = pd.DataFrame([(11.0, 4500.0, 50, 5000.0)], columns=["Wind_Bin", "Power_kW", "count", "Theo_Power"])

    m_dis = compute_before_after_metrics(bef, aft_disjoint)
    assert m_dis.has_no_overlap is True
    assert m_dis.used_common_bins is False
    assert np.isnan(m_dis.improvement_pp)
    assert np.isnan(m_dis.est_gain_mwh)
    assert m_dis.dev_before == pytest.approx(0.0)
    assert m_dis.dev_after == pytest.approx(-10.0)
    lvl, _ = format_coverage_notice(m_dis)
    assert lvl == "warning"

    # Tek dönem (Sonrası boş)
    m_one = compute_before_after_metrics(bef, pd.DataFrame())
    assert m_one.dev_before == pytest.approx(0.0)
    assert np.isnan(m_one.dev_after)
    assert np.isnan(m_one.improvement_pp)

    # Kötüleşme (Sonrası daha düşük)
    aft_worse = pd.DataFrame([(5.0, 450.0, 50, 500.0)], columns=["Wind_Bin", "Power_kW", "count", "Theo_Power"])
    m_bad = compute_before_after_metrics(bef, aft_worse)
    assert m_bad.improvement_pp == pytest.approx(-10.0)
    assert m_bad.relative_gain_pct == pytest.approx(-10.0)
    assert m_bad.est_gain_mwh == pytest.approx(-36.0)


def test_ui_contract_and_card_renderer_with_coverage_note():
    """
    Sözleşme:
      - tab_before_after_pc.py eski kusurlu _weighted_dev fonksiyonunu barındırmamalı,
        compute_before_after_metrics kullanmalı.
      - render_before_after_snapshot coverage_note ile hatasız kompakt JPEG üretmeli.
    """
    repo_root = Path(__file__).resolve().parents[1]
    ui_src = (repo_root / "views" / "components" / "tab_before_after_pc.py").read_text(encoding="utf-8")
    assert "def _weighted_dev(" not in ui_src
    assert "compute_before_after_metrics(" in ui_src
    assert "format_coverage_notice(" in ui_src

    bef, aft = _pelit_like_curves()
    m = compute_before_after_metrics(bef, aft)
    img_bytes, mime = render_before_after_snapshot(
        curve_before=bef,
        curve_after=aft,
        plant_name="10 - Pelit WPP",
        turbine="WTG01",
        intervention_date_str="12.09.2026",
        before_days=30,
        after_days=30,
        dev_before=m.dev_before,
        dev_after=m.dev_after,
        improvement=m.improvement_pp,
        est_gain_mwh=m.est_gain_mwh,
        pc_x=bef["Wind_Bin"].to_numpy(dtype=float),
        pc_y=bef["Theo_Power"].to_numpy(dtype=float),
        use_density=True,
        note="Test",
        coverage_note=format_compact_coverage_label(m),
        max_kb=20,
    )
    assert len(img_bytes) > 500
    assert mime in ("image/jpeg", "image/png")


def test_ensure_plant_power_curve_state_recovers_empty_session_and_plant_switch(monkeypatch):
    """Oturumda pc_mapping/pc_curves boşken veya santral değiştiğinde merkezi eğriler yüklenmeli."""
    import services.plant_data_service as pds

    calls = {"n": 0}
    fake_all = {"1 - Balabanli WPP": {"WTG09": "PC16"}, "2 - Bandirma WPP": {"WTG09": "PC18"}}
    fake_curves = {"PC16": pd.DataFrame({"w": [3.0], "p": [32.0]}), "PC18": pd.DataFrame({"w": [3.0], "p": [45.0]})}

    def _fake_meta():
        calls["n"] += 1
        return fake_all, fake_curves, ["1 - Balabanli WPP", "2 - Bandirma WPP"]

    monkeypatch.setattr(pds, "get_power_curve_metadata", _fake_meta)
    ss = {}
    m1, c1 = pds.ensure_plant_power_curve_state("1 - Balabanli WPP", ss)
    assert m1["WTG09"] == "PC16"
    assert "PC16" in c1
    assert calls["n"] == 1

    # İkinci santrale geçişte disk okuması tekrarlanmaz (pc_mapping_all üzerinden güncellenir)
    m2, c2 = pds.ensure_plant_power_curve_state("2 - Bandirma WPP", ss)
    assert m2["WTG09"] == "PC18"
    assert ss["pc_mapping"] == {"WTG09": "PC18"}
    assert calls["n"] == 1


def test_enrich_mapping_resolves_balabanli_serial_numbers_to_wtg():
    """pc_mapping seri no (örn. 2307378) taşısa bile turbine_metadata.serial_number üzerinden WTG01/WTG09 çözülmeli."""
    from loaders.metadata_loader import _enrich_mapping_with_aliases

    # 2307386 -> Balabanlı WTG09 seri numarasıdır (turbine_metadata.json'da '2307386.0')
    enriched = _enrich_mapping_with_aliases({"1 - Balabanli WPP": {"2307378": "PC16", "2307386": "PC16"}})
    b_map = enriched["1 - Balabanli WPP"]
    assert b_map.get("WTG01") == "PC16"
    assert b_map.get("WTG09") == "PC16"
