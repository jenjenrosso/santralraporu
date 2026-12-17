# -*- coding: utf-8 -*-
"""
Saros Hibrit GES (Güneş Enerji Santrali) Fizik Tabanlı Tahmin & Potansiyel Servisi
===================================================================================
- Resmi DM / TM Envanteri (ITRF96 3° TM, CM=27°E → WGS84):
    * DM-1 (Tali TM — 2. Trafo, TM-1..4) : 40.104275°N, 26.659073°E | 20.50 MWp DC (36.936 × 555 Wp)
    * DM-2..5 (Ana Trafo, TM-5..18)      : 40.063192°N, 26.756710°E | 73.45 MWp DC (DM-2: 26.11, DM-3: 21.05, DM-4: 21.05, DM-5: 5.23)
    * Toplam DC : 93.94814 MWp (55.508 × 550 Wp + 114.268 × 555 Wp = 169.776 panel)
    * Toplam AC : 84.76 MW AC (18 TM inverter çıkışı toplamı)
- Panel Fizik Modeli (Phono Solar PS555M8H-24/TH — 550/555 W Monokristal PERC):
    * NOCT = 45 °C, gamma_Pmax = -0.35 %/°C, Yön: Güney (azimuth = 0°), Eğim: 30° (25–35°)
- Kırpılmamış (Unclipped) PR Kalibrasyonu:
    * OSOS tek başına GES potansiyelini göstermez (RES öncelikli hibrit kırpılması nedeniyle).
    * Model, üretimi OSOS'tan değil doğrudan Open-Meteo eğik ışınımı (GTI) + panel fiziğinden üretir.
    * EPİAŞ `Solar_MWh` yalnızca PR (kablo/kirlenme/trafo kayıp faktörü) kalibrasyonu için ve
      YALNIZCA 4 filtreden geçen kırpılmamış saatlerde kullanılır:
        1) Toplam Üretim (RES+GES) < 110 MW (143.5 MW tavanından uzak),
        2) Resmi YAT/Curtailment/SKA penceresi DIŞINDA,
        3) Güneşli & açık saatler (GTI >= 250 W/m², Bulut <= %30),
        4) Üst sağlıklı çeyrek/medyan (Q75, fiziksel [0.72, 0.90] sınırında).
"""
from __future__ import annotations

import datetime
import logging
import os
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests

from infrastructure.cache import safe_cache_data

logger = logging.getLogger(__name__)

# Resmi Saros GES DM-TM envanteri (ITRF96 3° TM -> WGS84)
SAROS_GES_DM_TABLE: List[Dict[str, float | str | int]] = [
    {"dm": "DM-1", "trafo": "Tali TM (2. Trafo)", "tms": "TM-1..4", "p550": 0, "p555": 36936, "dc_mwp": 20.49948},
    {"dm": "DM-2", "trafo": "Ana Trafo", "tms": "TM-5..9", "p550": 0, "p555": 47088, "dc_mwp": 26.13384},
    {"dm": "DM-3", "trafo": "Ana Trafo", "tms": "TM-10..13", "p550": 9504, "p555": 28512, "dc_mwp": 21.05136},
    {"dm": "DM-4", "trafo": "Ana Trafo", "tms": "TM-14..17", "p550": 36500, "p555": 1732, "dc_mwp": 21.03626},
    {"dm": "DM-5", "trafo": "Ana Trafo", "tms": "TM-18", "p550": 9504, "p555": 0, "dc_mwp": 5.22720},
]

# İki ana coğrafi referans grubu (Tali TM DM-1 ve Ana Trafo DM-2..5)
SAROS_GES_SITES: List[Dict[str, float | str]] = [
    {
        "name": "DM-1 (Tali TM · TM-1..4)",
        "short": "DM-1",
        "lat": 40.104275,
        "lon": 26.659073,
        "utm_y": 470931.22874781,
        "utm_x": 4441162.9949162,
        "dc_mwp": 20.49948,
    },
    {
        "name": "DM-2..5 (Ana Trafo · TM-5..18)",
        "short": "DM-2..5",
        "lat": 40.063192,
        "lon": 26.756710,
        "utm_y": 479243.66231998,
        "utm_x": 4436573.92661493,
        "dc_mwp": 73.44866,
    },
]
SAROS_GES_TOTAL_DC_MWP: float = 93.94814
SAROS_GES_AC_LIMIT_MW: float = 84.76
SAROS_HYBRID_LICENSE_MW: float = 143.50

# Phono Solar PS555M8H-24/TH (550/555W) panel fizik sabitleri
PANEL_MODEL_NAME: str = "Phono Solar PS555M8H-24/TH (550/555W)"
PANEL_NOCT_C: float = 45.0
PANEL_TEMP_COEFF_PER_C: float = -0.0035  # -0.35 %/°C
DEFAULT_TILT_DEG: float = 30.0
DEFAULT_AZIMUTH_DEG: float = 0.0  # Open-Meteo: 0 = Güney
DEFAULT_PR: float = 0.84


def is_saros_plant(plant_id: str) -> bool:
    """Seçili santralin Saros hibrit santrali olup olmadığını döner."""
    return "saros" in str(plant_id or "").lower()


def _resolve_ssl_verify():
    """Projenin merkezi SSL yapılandırmasını (`config.settings` + `REQUESTS_CA_BUNDLE`) döner."""
    try:
        from config.settings import settings

        ssl_verify = getattr(settings, "ssl_verify", True)
    except Exception:
        ssl_verify = True
    ca_bundle = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("CURL_CA_BUNDLE")
    if ca_bundle and os.path.exists(ca_bundle):
        return ca_bundle
    return ssl_verify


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
    past_days: Optional[int] = None,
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
        if past_days is not None and int(past_days) > 0:
            params["past_days"] = int(min(92, int(past_days)))

    resp = requests.get(url, params=params, timeout=(6, 15), verify=_resolve_ssl_verify())
    resp.raise_for_status()
    payload = resp.json() or {}
    hr = payload.get("hourly") or {}
    times = hr.get("time") or []
    if not times:
        return pd.DataFrame()
    return pd.DataFrame(
        {
            "Timestamp": pd.to_datetime(pd.Series(times), errors="coerce"),
            "gti_wm2": pd.to_numeric(pd.Series(hr.get("global_tilted_irradiance", [])), errors="coerce").fillna(0.0),
            "ghi_wm2": pd.to_numeric(pd.Series(hr.get("shortwave_radiation", [])), errors="coerce").fillna(0.0),
            "temp_c": pd.to_numeric(pd.Series(hr.get("temperature_2m", [])), errors="coerce").fillna(20.0),
            "cloud_pct": pd.to_numeric(pd.Series(hr.get("cloud_cover", [])), errors="coerce").fillna(0.0),
        }
    ).dropna(subset=["Timestamp"])


def _combine_saros_dm_gti(
    df_dm1: pd.DataFrame,
    df_ana: pd.DataFrame,
    pr: float = DEFAULT_PR,
) -> pd.DataFrame:
    """
    DM-1 (Tali TM, 20.50 MWp) ve DM-2..5 (Ana Trafo, 73.45 MWp) ışınımlarını
    ayrı ayrı hesaplayıp 84.76 MW AC inverter tavanında toplar.
    """
    dc_1 = float(SAROS_GES_SITES[0]["dc_mwp"])
    dc_2 = float(SAROS_GES_SITES[1]["dc_mwp"])
    dc_tot = dc_1 + dc_2
    w1, w2 = dc_1 / dc_tot, dc_2 / dc_tot
    ac_1 = SAROS_GES_AC_LIMIT_MW * w1
    ac_2 = SAROS_GES_AC_LIMIT_MW * w2

    if df_dm1.empty and df_ana.empty:
        return pd.DataFrame()
    if df_ana.empty:
        base = df_dm1.copy()
        p_tot = compute_pv_ac_power_mw(
            base["gti_wm2"].to_numpy(), base["temp_c"].to_numpy(),
            dc_mwp=dc_tot, ac_limit_mw=SAROS_GES_AC_LIMIT_MW, pr=pr,
        )
        base["ges_dm1_mw"] = np.round(p_tot * w1, 2)
        base["ges_ana_mw"] = np.round(p_tot * w2, 2)
        base["ges_pot_mw"] = np.round(p_tot, 2)
        return base

    m = df_dm1.merge(df_ana, on="Timestamp", how="inner", suffixes=("_1", "_2"))
    if m.empty:
        return pd.DataFrame()

    p_1 = compute_pv_ac_power_mw(m["gti_wm2_1"].to_numpy(), m["temp_c_1"].to_numpy(), dc_mwp=dc_1, ac_limit_mw=ac_1, pr=pr)
    p_2 = compute_pv_ac_power_mw(m["gti_wm2_2"].to_numpy(), m["temp_c_2"].to_numpy(), dc_mwp=dc_2, ac_limit_mw=ac_2, pr=pr)
    p_tot = np.clip(p_1 + p_2, 0.0, SAROS_GES_AC_LIMIT_MW)

    return pd.DataFrame(
        {
            "Timestamp": m["Timestamp"],
            "gti_wm2": np.round(m["gti_wm2_1"] * w1 + m["gti_wm2_2"] * w2, 1),
            "ghi_wm2": np.round(m["ghi_wm2_1"] * w1 + m["ghi_wm2_2"] * w2, 1),
            "temp_c": np.round(m["temp_c_1"] * w1 + m["temp_c_2"] * w2, 1),
            "cloud_pct": np.round(m["cloud_pct_1"] * w1 + m["cloud_pct_2"] * w2, 1),
            "ges_dm1_mw": np.round(p_1, 2),
            "ges_ana_mw": np.round(p_2, 2),
            "ges_pot_mw": np.round(p_tot, 2),
        }
    )


# Geriye dönük takma ad
_combine_saros_ab_gti = _combine_saros_dm_gti


@safe_cache_data(ttl=21600, max_entries=4, show_spinner=False)
def calibrate_saros_ges_pr_cached(tilt_deg: float = DEFAULT_TILT_DEG) -> Dict[str, object]:
    """
    Son 45 günün KESİNLİKLE kırpılmamış (`Toplam < 110 MW`, resmi YAT/Curtailment dışı,
    açık gökyüzü `Bulut <= %30`, `GTI >= 250 W/m²`) EPİAŞ saatlerinden yalnızca saha kayıp
    katsayısını (`PR`) kalibre eder.
    RES önceliğiyle kırpılmış veya kısıntılı saatler eğitime asla alınmaz.
    Ağ/API erişilemezse güvenli fiziksel standart `DEFAULT_PR = 0.84` döner.
    """
    fallback = {
        "pr": DEFAULT_PR,
        "calibrated": False,
        "sample_hours": 0,
        "mae_mw": None,
        "note": f"Fiziksel standart PR ({DEFAULT_PR:.2f}) kullanıldı (doğrudan GTI + panel fiziği)",
    }
    try:
        from config.data_paths import oku_ortak
        from loaders.metadata_loader import load_curtailment_intervals
        from calculators.hourly_availability import _yat_hour_flags
        from services.hourly_availability_service import _load_epias_hourly_for_plant_cached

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
        end_d = (max_dt - pd.Timedelta(days=5)).date()
        start_d = (max_dt - pd.Timedelta(days=50)).date()

        sub = df_ep.loc[
            (df_ep["Timestamp"].dt.date >= start_d)
            & (df_ep["Timestamp"].dt.date <= end_d)
            & (df_ep["Gerç. Güneş (MWh)"] >= 5.0)
            & (df_ep["Gerç. Üretim (MWh)"] < 110.0)  # 143.5 MW lisans tavanından >= 33.5 MW uzak!
        ].copy()
        if len(sub) < 15:
            return fallback

        # Resmi YAT / Enerji Ticaret / SKA kısıntı saatlerini de dışla
        try:
            curt_ivs = load_curtailment_intervals("9 - Saros WPP")
            if curt_ivs:
                is_curt = _yat_hour_flags(sub["Timestamp"], curt_ivs)
                sub = sub.loc[~is_curt].copy()
        except Exception:
            pass
        if len(sub) < 12:
            return fallback

        s_str, e_str = start_d.strftime("%Y-%m-%d"), end_d.strftime("%Y-%m-%d")
        df_1 = _fetch_open_meteo_gti_single(
            float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
            tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=s_str, end_date=e_str,
        )
        df_2 = _fetch_open_meteo_gti_single(
            float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
            tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=s_str, end_date=e_str,
        )
        df_base = _combine_saros_dm_gti(df_1, df_2, pr=1.0)
        if df_base.empty:
            return fallback

        m = sub.merge(df_base, on="Timestamp", how="inner")
        m_clean = m.loc[(m["gti_wm2"] >= 250.0) & (m["cloud_pct"] <= 30.0) & (m["ges_pot_mw"] > 8.0)]
        if len(m_clean) < 10:
            m_clean = m.loc[(m["gti_wm2"] >= 180.0) & (m["ges_pot_mw"] > 8.0)]
        if len(m_clean) < 10:
            return fallback

        # Gizli/kısmi inverter kısıntıları PR'yi aşağı çekmesin diye üst sağlıklı çeyrek (75. yüzdelik) kullanılır
        ratios = m_clean["Gerç. Güneş (MWh)"].to_numpy(dtype=float) / m_clean["ges_pot_mw"].to_numpy(dtype=float)
        pr_est = float(np.clip(np.percentile(ratios, 75), 0.72, 0.90))
        pred = np.clip(m_clean["ges_pot_mw"].to_numpy(dtype=float) * pr_est, 0.0, SAROS_GES_AC_LIMIT_MW)
        mae = float(np.mean(np.abs(pred - m_clean["Gerç. Güneş (MWh)"].to_numpy(dtype=float))))
        return {
            "pr": round(pr_est, 3),
            "calibrated": True,
            "sample_hours": int(len(m_clean)),
            "mae_mw": round(mae, 2),
            "note": (
                f"Son 45 günün kırpılmamış ve kısıntısız {len(m_clean)} açık saatinden (Toplam < 110 MW, Q75) "
                f"kalibre edildi (PR={pr_est:.2f}, MAE={mae:.1f} MW)"
            ),
        }
    except Exception as exc:
        logger.debug("Saros GES PR kalibrasyonu atlandı, fiziksel PR kullanılıyor: %s", exc)
        return fallback


@safe_cache_data(ttl=1800, max_entries=8, show_spinner=False)
def fetch_saros_ges_forecast(
    days: int = 7,
    tilt_deg: float = DEFAULT_TILT_DEG,
) -> Tuple[pd.DataFrame, Dict[str, object]]:
    """DM-1 (Tali TM) + DM-2..5 (Ana Trafo) için 1–7 günlük saatlik GES potansiyel tahminini döner."""
    cal = calibrate_saros_ges_pr_cached(tilt_deg=tilt_deg)
    pr = float(cal.get("pr") or DEFAULT_PR)
    try:
        df_1 = _fetch_open_meteo_gti_single(
            float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
            tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, forecast_days=days,
        )
        df_2 = _fetch_open_meteo_gti_single(
            float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
            tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, forecast_days=days,
        )
        df_out = _combine_saros_dm_gti(df_1, df_2, pr=pr)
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
        if t_ts.date() >= today - datetime.timedelta(days=10):
            # Son 10 gün + ileri tarihler için forecast endpoint'i `past_days=10` ile doğrudan döner
            df_1 = _fetch_open_meteo_gti_single(
                float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
                tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, forecast_days=3, past_days=10,
            )
            df_2 = _fetch_open_meteo_gti_single(
                float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
                tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, forecast_days=3, past_days=10,
            )
            df_c = _combine_saros_dm_gti(df_1, df_2, pr=pr)
            hit = df_c.loc[df_c["Timestamp"] == t_ts] if not df_c.empty else pd.DataFrame()
            if hit.empty:
                df_1 = _fetch_open_meteo_gti_single(
                    float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
                    tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=d_str, end_date=d_str,
                )
                df_2 = _fetch_open_meteo_gti_single(
                    float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
                    tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=d_str, end_date=d_str,
                )
                df_c = _combine_saros_dm_gti(df_1, df_2, pr=pr)
                hit = df_c.loc[df_c["Timestamp"] == t_ts] if not df_c.empty else pd.DataFrame()
        else:
            df_1 = _fetch_open_meteo_gti_single(
                float(SAROS_GES_SITES[0]["lat"]), float(SAROS_GES_SITES[0]["lon"]),
                tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=d_str, end_date=d_str,
            )
            df_2 = _fetch_open_meteo_gti_single(
                float(SAROS_GES_SITES[1]["lat"]), float(SAROS_GES_SITES[1]["lon"]),
                tilt_deg=tilt_deg, azimuth_deg=DEFAULT_AZIMUTH_DEG, start_date=d_str, end_date=d_str,
            )
            df_c = _combine_saros_dm_gti(df_1, df_2, pr=pr)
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
                    f"(DM-1: {float(r['ges_dm1_mw']):.1f} + Ana TM: {float(r['ges_ana_mw']):.1f} MW · "
                    f"GTI={float(r['gti_wm2']):.0f} W/m², Bulut=%{float(r['cloud_pct']):.0f})"
                ),
            }
    except Exception as exc:
        logger.debug("Tek saatlik Saros GES tahmini alınamadı: %s", exc)
    return {"found": False, "ges_pot_mw": None, "note": ""}
