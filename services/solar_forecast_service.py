# -*- coding: utf-8 -*-
"""
Saros Hibrit GES (Güneş Enerji Santrali) Fizik Tabanlı Tahmin & Potansiyel Servisi
===================================================================================
- Resmi Saha Envanteri (Saros_A_GES + Saros_B_GES):
    * Saros_A_GES : 40.082116 N, 26.662755 E | 74.00 MWp DC
    * Saros_B_GES : 40.067410 N, 26.818182 E | 20.00 MWp DC
    * Toplam DC   : 94.00 MWp | Toplam İnverter AC Çıkışı: 84.76 MW AC
- Panel Fizik Modeli (Phono Solar PS555M8H-24/TH — 555 W Monokristal PERC):
    * NOCT = 45 °C, gamma_Pmax = -0.35 %/°C, Yön: Güney (azimuth = 0°), Eğim: 30°
- Hibrit Lisans Kuralı (RES Öncelikli):
    * Normal operasyon tavanı Lisans Gücü (143.5 MW)'dir (SKA 138 MW yalnızca arızi
      şebeke kısıntısı geldiğinde geçerlidir, sürekli tavan olarak alınmaz).
    * RES öncelikli olduğu için:
        GES_Verilebilir = min(GES_Potansiyel, max(0, 143.5 - RES_Tahmin))
        GES_Kirpilan    = GES_Potansiyel - GES_Verilebilir
"""
from __future__ import annotations

import datetime
import logging
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests

from infrastructure.cache import safe_cache_data

logger = logging.getLogger(__name__)

# Resmi Saros GES teknik parametreleri
SAROS_GES_SITES: List[Dict[str, float | str]] = [
    {"name": "Saros_A_GES", "lat": 40.082116, "lon": 26.662755, "dc_mwp": 74.00},
    {"name": "Saros_B_GES", "lat": 40.067410, "lon": 26.818182, "dc_mwp": 20.00},
]
SAROS_GES_TOTAL_DC_MWP: float = 94.00
SAROS_GES_AC_LIMIT_MW: float = 84.76
SAROS_HYBRID_LICENSE_MW: float = 143.50

# Phono Solar PS555M8H-24/TH panel fizik sabitleri
PANEL_MODEL_NAME: str = "Phono Solar PS555M8H-24/TH (555W)"
PANEL_NOCT_C: float = 45.0
PANEL_TEMP_COEFF_PER_C: float = -0.0035  # -0.35 %/°C
DEFAULT_TILT_DEG: float = 30.0
DEFAULT_AZIMUTH_DEG: float = 0.0  # Open-Meteo: 0 = Güney
DEFAULT_PR: float = 0.84


def is_saros_plant(plant_id: str) -> bool:
    """Seçili santralin Saros hibrit santrali olup olmadığını döner."""
    return "saros" in str(plant_id or "").lower()


def compute_pv_ac_power_mw(
    gti_wm2: np.ndarray,
    temp_amb_c: np.ndarray,
    dc_mwp: float = SAROS_GES_TOTAL_DC_MWP,
    ac_limit_mw: float = SAROS_GES_AC_LIMIT_MW,
    pr: float = DEFAULT_PR,
    noct_c: float = PANEL_NOCT_C,
    temp_coeff: float = PANEL_TEMP_COEFF_PER_C,
) -> np.ndarray:
    """
    Eğik yüzey ışınımı (GTI, W/m²) ve ortam sıcaklığından (`temp_amb_c`)
    Phono Solar PS555M8H-24/TH termal modeliyle saatlik inverter çıkışı AC gücünü (MW) hesaplar.
    """
    g = np.clip(np.asarray(gti_wm2, dtype=np.float64), 0.0, 1400.0)
    t_amb = np.where(np.isfinite(temp_amb_c), np.asarray(temp_amb_c, dtype=np.float64), 20.0)
    # Hücre sıcaklığı: T_cell = T_amb + ((NOCT - 20) / 800) * G_poa
    t_cell = t_amb + ((float(noct_c) - 20.0) / 800.0) * g
    temp_factor = np.clip(1.0 + float(temp_coeff) * (t_cell - 25.0), 0.70, 1.12)
    p_dc = float(dc_mwp) * (g / 1000.0) * temp_factor * float(pr)
    p_ac = np.clip(p_dc, 0.0, float(ac_limit_mw))
    # Gece / çok düşük ışınım eşiği (< 5 W/m² -> 0 MW inverter başlangıç eşiği)
    return np.where(g < 5.0, 0.0, p_ac)


def apply_hybrid_res_priority_dispatch(
    res_mw: np.ndarray,
    ges_pot_mw: np.ndarray,
    license_limit_mw: float = SAROS_HYBRID_LICENSE_MW,
) -> Dict[str, np.ndarray]:
    """
    RES öncelikli hibrit santral lisans tavanı (143.5 MW) dağıtımı:
      - RES üretimi öncelikli olarak şebekeye verilir.
      - Kalan boşluk kadar GES şebekeye verilebilir (`ges_export_mw`).
      - Boşluk yetmezse fazla GES potansiyeli lisans kırpılmasına (`ges_clipped_mw`) gider.
    """
    r = np.clip(np.asarray(res_mw, dtype=np.float64), 0.0, None)
    g = np.clip(np.asarray(ges_pot_mw, dtype=np.float64), 0.0, None)
    cap = float(license_limit_mw)
    headroom = np.maximum(0.0, cap - r)
    ges_export = np.minimum(g, headroom)
    ges_clipped = np.maximum(0.0, g - ges_export)
    hybrid_total = np.minimum(cap, r + ges_export)
    return {
        "res_mw": np.round(r, 2),
        "ges_pot_mw": np.round(g, 2),
        "ges_export_mw": np.round(ges_export, 2),
        "ges_clipped_mw": np.round(ges_clipped, 2),
        "hybrid_total_mw": np.round(hybrid_total, 2),
    }


def _fetch_open_meteo_gti_single(
    lat: float,
    lon: float,
    tilt_deg: float,
    azimuth_deg: float,
    forecast_days: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> pd.DataFrame:
    """Open-Meteo Forecast veya Archive API'den saatlik GTI, GHI, bulutluluk ve sıcaklık çeker."""
    if start_date and end_date:
        url = "https://archive-api.open-meteo.com/v1/archive"
        params = {
            "latitude": lat,
            "longitude": lon,
            "start_date": start_date,
            "end_date": end_date,
            "hourly": "global_tilted_irradiance,shortwave_radiation,temperature_2m,cloud_cover",
            "tilt": tilt_deg,
            "azimuth": azimuth_deg,
            "timezone": "Europe/Istanbul",
        }
    else:
        url = "https://api.open-meteo.com/v1/forecast"
        params = {
            "latitude": lat,
            "longitude": lon,
            "forecast_days": int(max(1, min(16, forecast_days or 7))),
            "hourly": "global_tilted_irradiance,shortwave_radiation,temperature_2m,cloud_cover",
            "tilt": tilt_deg,
            "azimuth": azimuth_deg,
            "timezone": "Europe/Istanbul",
        }

    resp = requests.get(url, params=params, timeout=15)
    resp.raise_for_status()
    payload = resp.json() or {}
    hr = payload.get("hourly") or {}
    times = hr.get("time") or []
    if not times:
        return pd.DataFrame()
    return pd.DataFrame(
        {
            "Timestamp": pd.to_datetime(times, errors="coerce"),
            "gti_wm2": pd.to_numeric(hr.get("global_tilted_irradiance"), errors="coerce").fillna(0.0),
            "ghi_wm2": pd.to_numeric(hr.get("shortwave_radiation"), errors="coerce").fillna(0.0),
            "temp_c": pd.to_numeric(hr.get("temperature_2m"), errors="coerce").fillna(20.0),
            "cloud_pct": pd.to_numeric(hr.get("cloud_cover"), errors="coerce").fillna(0.0),
        }
    ).dropna(subset=["Timestamp"])


def _combine_saros_ab_gti(
    df_a: pd.DataFrame,
    df_b: pd.DataFrame,
    pr: float = DEFAULT_PR,
) -> pd.DataFrame:
    """Saros_A_GES (74 MWp) ve Saros_B_GES (20 MWp) ışınımlarını ayrı ayrı hesaplayıp AC tavanında toplar."""
    if df_a.empty and df_b.empty:
        return pd.DataFrame()
    if df_b.empty:
        base = df_a.copy()
        p_tot = compute_pv_ac_power_mw(
            base["gti_wm2"].to_numpy(), base["temp_c"].to_numpy(),
            dc_mwp=SAROS_GES_TOTAL_DC_MWP, ac_limit_mw=SAROS_GES_AC_LIMIT_MW, pr=pr,
        )
        base["ges_a_mw"] = np.round(p_tot * (74.0 / 94.0), 2)
        base["ges_b_mw"] = np.round(p_tot * (20.0 / 94.0), 2)
        base["ges_pot_mw"] = np.round(p_tot, 2)
        return base

    m = df_a.merge(df_b, on="Timestamp", how="inner", suffixes=("_a", "_b"))
    if m.empty:
        return pd.DataFrame()

    # Her alt sahanın kendi DC kapasitesi ve oransal AC çıkışı
    ac_a = SAROS_GES_AC_LIMIT_MW * (74.0 / 94.0)
    ac_b = SAROS_GES_AC_LIMIT_MW * (20.0 / 94.0)
    p_a = compute_pv_ac_power_mw(m["gti_wm2_a"].to_numpy(), m["temp_c_a"].to_numpy(), dc_mwp=74.0, ac_limit_mw=ac_a, pr=pr)
    p_b = compute_pv_ac_power_mw(m["gti_wm2_b"].to_numpy(), m["temp_c_b"].to_numpy(), dc_mwp=20.0, ac_limit_mw=ac_b, pr=pr)
    p_tot = np.clip(p_a + p_b, 0.0, SAROS_GES_AC_LIMIT_MW)

    w_a, w_b = 74.0 / 94.0, 20.0 / 94.0
    return pd.DataFrame(
        {
            "Timestamp": m["Timestamp"],
            "gti_wm2": np.round(m["gti_wm2_a"] * w_a + m["gti_wm2_b"] * w_b, 1),
            "ghi_wm2": np.round(m["ghi_wm2_a"] * w_a + m["ghi_wm2_b"] * w_b, 1),
            "temp_c": np.round(m["temp_c_a"] * w_a + m["temp_c_b"] * w_b, 1),
            "cloud_pct": np.round(m["cloud_pct_a"] * w_a + m["cloud_pct_b"] * w_b, 1),
            "ges_a_mw": np.round(p_a, 2),
            "ges_b_mw": np.round(p_b, 2),
            "ges_pot_mw": np.round(p_tot, 2),
        }
    )


@safe_cache_data(ttl=21600, max_entries=4, show_spinner=False)
def calibrate_saros_ges_pr_cached(tilt_deg: float = DEFAULT_TILT_DEG) -> Dict[str, object]:
    """
    Son 45 günün kırpılmamış (unclipped: `Generation_MWh < 115 MW` ve `Solar_MWh >= 5 MWh`)
    EPİAŞ Saros GES saatlerini Open-Meteo Archive GTI ile kıyaslayıp ampirik Performans Oranı (PR)
    kalibre eder. RES'in GES'i kıstığı saatler eğitime kesinlikle alınmaz.
    Ağ hatasında güvenli fiziksel sabit `DEFAULT_PR = 0.84` döner.
    """
    fallback = {
        "pr": DEFAULT_PR,
        "calibrated": False,
        "sample_hours": 0,
        "mae_mw": None,
        "note": f"Fiziksel standart PR ({DEFAULT_PR:.2f}) kullanıldı",
    }
    try:
        from config.data_paths import oku_ortak
        from services.hourly_availability_service import _load_epias_hourly_for_plant_cached
        import os

        ep_path = str(oku_ortak("epias_realtime_generation.parquet"))
        if not os.path.exists(ep_path):
            return fallback
        st_ep = os.stat(ep_path)
        df_ep = _load_epias_hourly_for_plant_cached("9 - Saros WPP", ep_path, int(st_ep.st_mtime_ns), int(st_ep.st_size))
        if df_ep is None or df_ep.empty or "Gerç. Güneş (MWh)" not in df_ep.columns:
            return fallback

        df_ep["Timestamp"] = pd.to_datetime(df_ep["Timestamp"], errors="coerce")
        max_dt = df_ep["Timestamp"].max()
        if pd.isna(max_dt):
            return fallback
        # Open-Meteo archive son 5 gün gecikmeli olabilir; güvenli pencere: [max-50d, max-5d]
        end_d = (max_dt - pd.Timedelta(days=5)).date()
        start_d = (max_dt - pd.Timedelta(days=50)).date()
        sub = df_ep.loc[
            (df_ep["Timestamp"].dt.date >= start_d)
            & (df_ep["Timestamp"].dt.date <= end_d)
            & (df_ep["Gerç. Güneş (MWh)"] >= 5.0)
            & (df_ep["Gerç. Üretim (MWh)"] < 115.0)  # RES öncelikli hibrit kırpılması olmayan saatler!
        ].copy()
        if len(sub) < 20:
            return fallback

        s_str, e_str = start_d.strftime("%Y-%m-%d"), end_d.strftime("%Y-%m-%d")
        df_a = _fetch_open_meteo_gti_single(
            float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
            tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=s_str, end_date=e_str,
        )
        df_b = _fetch_open_meteo_gti_single(
            float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
            tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=s_str, end_date=e_str,
        )
        df_base = _combine_saros_ab_gti(df_a, df_b, pr=1.0)
        if df_base.empty:
            return fallback

        m = sub.merge(df_base, on="Timestamp", how="inner")
        # Sadece açık/az bulutlu (cloud_pct <= 35) ve güçlü ışınımlı (gti >= 200) saatlerle temiz PR kalibrasyonu
        m_clean = m.loc[(m["gti_wm2"] >= 200.0) & (m["cloud_pct"] <= 35.0) & (m["ges_pot_mw"] > 5.0)]
        if len(m_clean) < 12:
            m_clean = m.loc[(m["gti_wm2"] >= 150.0) & (m["ges_pot_mw"] > 5.0)]
        if len(m_clean) < 10:
            return fallback

        ratios = m_clean["Gerç. Güneş (MWh)"].to_numpy(dtype=float) / m_clean["ges_pot_mw"].to_numpy(dtype=float)
        pr_est = float(np.clip(np.median(ratios), 0.70, 0.92))
        pred = np.clip(m_clean["ges_pot_mw"].to_numpy(dtype=float) * pr_est, 0.0, SAROS_GES_AC_LIMIT_MW)
        mae = float(np.mean(np.abs(pred - m_clean["Gerç. Güneş (MWh)"].to_numpy(dtype=float))))
        return {
            "pr": round(pr_est, 3),
            "calibrated": True,
            "sample_hours": int(len(m_clean)),
            "mae_mw": round(mae, 2),
            "note": f"Son 45 günün kırpılmamış {len(m_clean)} açık saatinden kalibre edildi (PR={pr_est:.2f}, MAE={mae:.1f} MW)",
        }
    except Exception as exc:
        logger.debug("Saros GES PR kalibrasyonu atlandı, fiziksel PR kullanılıyor: %s", exc)
        return fallback


@safe_cache_data(ttl=1800, max_entries=8, show_spinner=False)
def fetch_saros_ges_forecast(
    days: int = 7,
    tilt_deg: float = DEFAULT_TILT_DEG,
) -> Tuple[pd.DataFrame, Dict[str, object]]:
    """Saros_A_GES + Saros_B_GES için 1–7 günlük saatlik GES potansiyel tahminini döner."""
    cal = calibrate_saros_ges_pr_cached(tilt_deg=tilt_deg)
    pr = float(cal.get("pr") or DEFAULT_PR)
    try:
        df_a = _fetch_open_meteo_gti_single(
            float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
            tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, forecast_days=days,
        )
        df_b = _fetch_open_meteo_gti_single(
            float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
            tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, forecast_days=days,
        )
        df_out = _combine_saros_ab_gti(df_a, df_b, pr=pr)
        return df_out, cal
    except Exception as exc:
        logger.warning("Saros GES Open-Meteo tahmini çekilemedi: %s", exc)
        return pd.DataFrame(), cal


@safe_cache_data(ttl=3600, max_entries=32, show_spinner=False)
def estimate_saros_ges_potential_for_hour(
    target_dt: datetime.datetime,
    tilt_deg: float = DEFAULT_TILT_DEG,
) -> Dict[str, object]:
    """
    Talimat ekranındaki 'Otomatik Getir' butonu için tek bir saatlik pencerede
    Saros GES potansiyelini (MW) Open-Meteo Archive/Forecast GTI üzerinden öneri olarak döner.
    """
    t_ts = pd.Timestamp(target_dt).floor("h")
    today = datetime.date.today()
    d_str = t_ts.strftime("%Y-%m-%d")
    cal = calibrate_saros_ges_pr_cached(tilt_deg=tilt_deg)
    pr = float(cal.get("pr") or DEFAULT_PR)
    try:
        if t_ts.date() >= today - datetime.timedelta(days=5):
            # Son 5 gün ve ileri tarihler için forecast endpoint'i (past_days desteği yerine forecast + archive fallback)
            df_a = _fetch_open_meteo_gti_single(
                float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
                tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, forecast_days=3,
            )
            df_b = _fetch_open_meteo_gti_single(
                float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
                tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, forecast_days=3,
            )
            df_c = _combine_saros_ab_gti(df_a, df_b, pr=pr)
            hit = df_c.loc[df_c["Timestamp"] == t_ts] if not df_c.empty else pd.DataFrame()
            if hit.empty:
                df_a = _fetch_open_meteo_gti_single(
                    float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
                    tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=d_str, end_date=d_str,
                )
                df_b = _fetch_open_meteo_gti_single(
                    float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
                    tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=d_str, end_date=d_str,
                )
                df_c = _combine_saros_ab_gti(df_a, df_b, pr=pr)
                hit = df_c.loc[df_c["Timestamp"] == t_ts] if not df_c.empty else pd.DataFrame()
        else:
            df_a = _fetch_open_meteo_gti_single(
                float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
                tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=d_str, end_date=d_str,
            )
            df_b = _fetch_open_meteo_gti_single(
                float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
                tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=d_str, end_date=d_str,
            )
            df_c = _combine_saros_ab_gti(df_a, df_b, pr=pr)
            hit = df_c.loc[df_c["Timestamp"] == t_ts] if not df_c.empty else pd.DataFrame()

        if not hit.empty:
            r = hit.iloc[0]
            return {
                "found": True,
                "ges_pot_mw": round(float(r["ges_pot_mw"]), 2),
                "gti_wm2": round(float(r["gti_wm2"]), 1),
                "cloud_pct": round(float(r["cloud_pct"]), 0),
                "pr": pr,
                "note": (
                    f"Open-Meteo GTI Tahmini GES Potansiyeli: {float(r['ges_pot_mw']):.1f} MW "
                    f"(GTI={float(r['gti_wm2']):.0f} W/m², Bulut=%{float(r['cloud_pct']):.0f} — "
                    f"parçalı bulutlulukta ±10–20 MW sapabilir, SCADA'dan teyit ediniz)"
                ),
            }
    except Exception as exc:
        logger.debug("Tek saatlik Saros GES tahmini alınamadı: %s", exc)
    return {"found": False, "ges_pot_mw": None, "note": ""}
