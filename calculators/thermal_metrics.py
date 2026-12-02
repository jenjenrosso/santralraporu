"""
Saf Python / NumPy / Pandas Trafo Termal Kamera Hesaplayıcısı (Streamlit bağımsız).
Borusan EnBW Enerji — Santral İşletme Platformu
"""
from __future__ import annotations

import numpy as np
import pandas as pd

BUSHING_POINTS = ("Bushing-A", "Bushing-B", "Bushing-C")
RADIATOR_POINTS = ("Radyator-1", "Radyator-2")
ALL_THERMAL_POINTS = (
    "Radyator-1",
    "Radyator-2",
    "Bushing-A",
    "Bushing-B",
    "Bushing-C",
    "Ust Govde",
    "Alt Govde",
    "Tank",
    "Baglanti Noktasi",
)


def classify_quality_flags(temps: pd.Series) -> pd.Series:
    """Ham sıcaklık değerlerinden veri kalitesi bayraklarını vektörel üretir (hiçbir değeri silmez).
    Bayraklar: SENSOR_GECERSIZ (-273.2 / NaN), DEVREYE_ALMA_ONCESI (tam 0.0), ARALIK_DIBI (tam -10.0), OK.
    """
    arr = pd.to_numeric(temps, errors="coerce").to_numpy(dtype="float64")
    flags = np.full(len(arr), "OK", dtype=object)
    flags[np.isnan(arr) | (arr <= -200.0)] = "SENSOR_GECERSIZ"
    flags[arr == 0.0] = "DEVREYE_ALMA_ONCESI"
    flags[arr == -10.0] = "ARALIK_DIBI"
    return pd.Series(flags, index=temps.index, dtype="object")


def compute_daily_summary(df_15m: pd.DataFrame) -> pd.DataFrame:
    """15 dakikalık uzun termal tablodan günlük özet (thermal_daily) üretir."""
    if df_15m.empty:
        return pd.DataFrame(
            columns=[
                "tarih", "thermal_key", "nokta", "toplam_kayit", "gecerli_kayit",
                "gecerli_oran_pct", "t_min", "t_ort", "t_p95", "t_maks",
            ]
        )

    df = df_15m.copy()
    df["tarih"] = pd.to_datetime(df["ts"]).dt.date.astype(str)
    df["is_ok"] = df["kalite"] == "OK"
    df["val_ok"] = np.where(df["is_ok"], df["sicaklik_c"].astype("float64"), np.nan)

    grp = df.groupby(["tarih", "thermal_key", "nokta"], observed=True)
    agg = grp.agg(
        toplam_kayit=("sicaklik_c", "size"),
        gecerli_kayit=("is_ok", "sum"),
        t_min=("val_ok", "min"),
        t_ort=("val_ok", "mean"),
        t_p95=("val_ok", lambda s: float(np.nanpercentile(s, 95)) if s.notna().any() else np.nan),
        t_maks=("val_ok", "max"),
    ).reset_index()
    agg["gecerli_oran_pct"] = (agg["gecerli_kayit"] / agg["toplam_kayit"] * 100.0).round(1)
    for c in ("t_min", "t_ort", "t_p95", "t_maks"):
        agg[c] = agg[c].round(2)
    return agg


def compute_bushing_phase_spread(df_15m: pd.DataFrame) -> pd.DataFrame:
    """Seçili tek bir trafo için Bushing A/B/C arası anlık max-min faz farkını ve R1-R2 farkını hesaplar."""
    if df_15m.empty:
        return pd.DataFrame()
    ok = df_15m[df_15m["kalite"] == "OK"]
    if ok.empty:
        return pd.DataFrame()
    piv = ok.pivot_table(index="ts", columns="nokta", values="sicaklik_c", aggfunc="mean")
    out = pd.DataFrame(index=piv.index)
    b_cols = [c for c in BUSHING_POINTS if c in piv.columns]
    if len(b_cols) >= 2:
        b_df = piv[b_cols]
        out["bushing_spread_c"] = (b_df.max(axis=1) - b_df.min(axis=1)).round(2)
        out["hottest_bushing"] = b_df.idxmax(axis=1)
    if "Radyator-1" in piv.columns and "Radyator-2" in piv.columns:
        out["rad_diff_c"] = (piv["Radyator-1"] - piv["Radyator-2"]).abs().round(2)
    return out.reset_index()


def stride_downsample(df: pd.DataFrame, max_points: int = 1800) -> pd.DataFrame:
    """Tarayıcı RAM koruması (GEMINI.md): zaman serisini max_points altına indirger."""
    if df.empty or len(df) <= max_points:
        return df
    step = max(1, len(df) // max_points)
    return df.iloc[::step].copy()


def compute_load_thermal_analysis(
    df_point_hourly: pd.DataFrame,
    y_col: str = "sicaklik_c",
    x_col: str = "generation_mw",
    anomaly_delta_c: float = 8.0,
) -> dict:
    """Seçili bir termal noktanın saatlik verisi üzerinde:
    - Yük (MW / %) vs Sıcaklık (veya ΔT_ortam) dilimli ortalama eğrisi
    - Her saat için beklenen sıcaklık ve sapma (residual = gerçek - beklenen)
    - Anormal ısınma saatleri (residual >= anomaly_delta_c)
    - Pearson korelasyonları (Yük ↔ Sıcaklık, Ortam ↔ Sıcaklık, Yük ↔ ΔT_ortam)
    hesaplar. Eksik sütunlarda None döner (sabunlama yok).
    """
    empty_res = {
        "binned": pd.DataFrame(),
        "anomalies": pd.DataFrame(),
        "points": pd.DataFrame(),
        "corr_load_temp": None,
        "corr_amb_temp": None,
        "corr_load_dt": None,
        "mean_dt_amb": None,
    }
    if df_point_hourly is None or df_point_hourly.empty or y_col not in df_point_hourly.columns:
        return empty_res

    df = df_point_hourly.copy()

    def _safe_corr(c1: str, c2: str):
        if c1 not in df.columns or c2 not in df.columns:
            return None
        sub = df[[c1, c2]].dropna()
        if len(sub) < 10 or sub[c1].std() == 0 or sub[c2].std() == 0:
            return None
        val = float(sub[c1].corr(sub[c2]))
        return round(val, 2) if np.isfinite(val) else None

    corr_load_temp = _safe_corr("generation_mw", "sicaklik_c")
    corr_amb_temp = _safe_corr("ambient_c", "sicaklik_c")
    corr_load_dt = _safe_corr("generation_mw", "delta_t_amb")
    mean_dt_amb = (
        round(float(df["delta_t_amb"].dropna().mean()), 1)
        if "delta_t_amb" in df.columns and df["delta_t_amb"].notna().any()
        else None
    )

    valid = df.dropna(subset=[x_col, y_col]).copy()
    if len(valid) < 12:
        return {
            **empty_res,
            "points": valid,
            "corr_load_temp": corr_load_temp,
            "corr_amb_temp": corr_amb_temp,
            "corr_load_dt": corr_load_dt,
            "mean_dt_amb": mean_dt_amb,
        }

    x_max = float(valid[x_col].max())
    if x_max <= 0:
        return {
            **empty_res,
            "points": valid,
            "corr_load_temp": corr_load_temp,
            "corr_amb_temp": corr_amb_temp,
            "corr_load_dt": corr_load_dt,
            "mean_dt_amb": mean_dt_amb,
        }

    # 10 eşit yük dilimi ile beklenen ısınma eğrisi
    bin_step = max(1.0, round(x_max / 10.0, 1))
    edges = np.arange(0.0, x_max + bin_step * 1.5, bin_step)
    if len(edges) < 3:
        edges = np.linspace(0.0, x_max + 0.1, 6)

    valid["_bin"] = pd.cut(valid[x_col], bins=edges, include_lowest=True)
    binned = (
        valid.groupby("_bin", observed=True)
        .agg(
            x_mid=(x_col, "mean"),
            y_mean=(y_col, "mean"),
            y_p90=(y_col, lambda s: float(np.nanpercentile(s, 90))),
            n=(y_col, "size"),
        )
        .reset_index()
    )
    binned = binned[binned["n"] >= 3].copy()

    if binned.empty:
        return {
            **empty_res,
            "points": valid,
            "corr_load_temp": corr_load_temp,
            "corr_amb_temp": corr_amb_temp,
            "corr_load_dt": corr_load_dt,
            "mean_dt_amb": mean_dt_amb,
        }

    # Her saat için yük dilimi ortalamasına göre beklenen değer & sapma
    bin_mean_map = dict(zip(binned["_bin"], binned["y_mean"]))
    valid["expected_y"] = valid["_bin"].map(bin_mean_map).astype("float64")
    valid["residual_c"] = (valid[y_col].astype("float64") - valid["expected_y"]).round(2)
    valid["is_anomaly"] = valid["residual_c"] >= float(anomaly_delta_c)

    anomalies = (
        valid[valid["is_anomaly"]]
        .sort_values("residual_c", ascending=False)
        .drop(columns=["_bin"], errors="ignore")
    )
    binned_out = binned.drop(columns=["_bin"], errors="ignore").round(2)
    points_out = valid.drop(columns=["_bin"], errors="ignore")

    return {
        "binned": binned_out,
        "anomalies": anomalies,
        "points": points_out,
        "corr_load_temp": corr_load_temp,
        "corr_amb_temp": corr_amb_temp,
        "corr_load_dt": corr_load_dt,
        "mean_dt_amb": mean_dt_amb,
    }
