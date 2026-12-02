"""
Trafo Termal İzleme Servisi (İçe Aktarma, Önbellek & Master Asset Eşleştirme)
Borusan EnBW Enerji — Santral İşletme Platformu
"""
from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

import numpy as np
import pandas as pd
from infrastructure.cache import safe_cache_data

from calculators.thermal_metrics import (
    ALL_THERMAL_POINTS,
    classify_quality_flags,
    compute_bushing_phase_spread,
    compute_daily_summary,
    stride_downsample,
)
from repositories import master_asset_repo as asset_repo
from repositories import thermal_repo as repo


def clear_thermal_cache() -> None:
    try:
        load_daily_cached.clear()
        get_fleet_matrix_cached.clear()
        get_fleet_peak_timestamps_cached.clear()
        load_plant_epias_hourly_cached.clear()
        load_plant_scada_ambient_hourly_cached.clear()
        load_plant_open_meteo_ambient_hourly_cached.clear()
    except Exception:
        pass


def ingest_thermal_csv(source: Union[str, bytes], commissioning_cutoff: str = "2026-08-01") -> Dict[str, Any]:
    """Termal_Ölcümler.csv (başlıksız, `;` ayraçlı, ondalık virgül) dosyasını okuyup
    15 dakikalık ve günlük Parquet tablolarına dönüştürür."""
    read_arg = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
    df = pd.read_csv(
        read_arg,
        sep=";",
        decimal=",",
        header=None,
        names=["thermal_key", "nokta", "ts_raw", "tag_id", "sicaklik_c"],
        encoding="utf-8-sig",
        dtype={
            "thermal_key": "string",
            "nokta": "string",
            "ts_raw": "string",
            "tag_id": "int32",
        },
    )
    df["thermal_key"] = df["thermal_key"].astype(str).str.strip()
    df["nokta"] = df["nokta"].astype(str).str.strip()
    df["ts"] = pd.to_datetime(df["ts_raw"], dayfirst=True, errors="coerce")
    df = df.dropna(subset=["ts"]).drop(columns=["ts_raw"])
    df["sicaklik_c"] = pd.to_numeric(df["sicaklik_c"], errors="coerce").astype("float32")
    df["kalite"] = classify_quality_flags(df["sicaklik_c"]).astype("category")
    df["thermal_key"] = df["thermal_key"].astype("category")
    df["nokta"] = df["nokta"].astype("category")

    # Tekrarlanan (thermal_key, nokta, ts) zaman damgalarını temizle (ilkini tut)
    df = df.drop_duplicates(subset=["thermal_key", "nokta", "ts"], keep="first").sort_values(["thermal_key", "nokta", "ts"])
    df_daily = compute_daily_summary(df)
    repo.write_thermal_datasets(df, df_daily)
    clear_thermal_cache()

    ok_pct = round(float((df["kalite"] == "OK").mean() * 100.0), 1) if len(df) else 0.0
    return {
        "rows_15m": int(len(df)),
        "rows_daily": int(len(df_daily)),
        "transformers": int(df["thermal_key"].nunique()),
        "ok_pct": ok_pct,
        "min_ts": str(df["ts"].min()),
        "max_ts": str(df["ts"].max()),
    }


@safe_cache_data(ttl=1800, max_entries=8, show_spinner=False)
def load_daily_cached() -> pd.DataFrame:
    return repo.read_thermal_daily()


@safe_cache_data(ttl=1800, max_entries=8, show_spinner=False)
def get_fleet_peak_timestamps_cached(start_date: str, end_date: str) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Seçili tarih penceresinde her (thermal_key, nokta) için:
    - 15 dakikalık OK kayıtlarından maksimum sıcaklığın gerçekleştiği kesin Tarih & Saat (`DD.MM.YYYY HH:MM`)
    - Anlık Maksimum sıcaklık (°C)
    matrislerini döner.
    """
    df_15 = repo.read_thermal_15min(start_date=start_date, end_date=end_date)
    if df_15.empty:
        return pd.DataFrame(), pd.DataFrame()
    if "kalite" in df_15.columns:
        df_15 = df_15[df_15["kalite"].astype(str) == "OK"]
    df_15 = df_15.dropna(subset=["ts", "sicaklik_c"])
    if df_15.empty:
        return pd.DataFrame(), pd.DataFrame()

    idx_max = df_15.groupby(["thermal_key", "nokta"], observed=True)["sicaklik_c"].idxmax()
    peaks = df_15.loc[idx_max, ["thermal_key", "nokta", "ts", "sicaklik_c"]].copy()
    peaks["ts_str"] = pd.to_datetime(peaks["ts"], errors="coerce").dt.strftime("%d.%m.%Y %H:%M").fillna("—")
    peaks["max_str"] = peaks["sicaklik_c"].map(lambda v: f"{float(v):.1f} °C")

    piv_ts = peaks.pivot(index="thermal_key", columns="nokta", values="ts_str")
    piv_max = peaks.pivot(index="thermal_key", columns="nokta", values="max_str")
    return piv_ts, piv_max


@safe_cache_data(ttl=1800, max_entries=8, show_spinner=False)
def get_fleet_matrix_cached(start_date: str, end_date: str) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Seçili tarih penceresinde Filo Termal Matrisi (13 trafo × 9 nokta P95) ve özet kart tablosunu döner."""
    df_d = load_daily_cached()
    if df_d.empty:
        return pd.DataFrame(), pd.DataFrame()

    sub = df_d[(df_d["tarih"] >= start_date) & (df_d["tarih"] <= end_date)].copy()
    if sub.empty:
        return pd.DataFrame(), pd.DataFrame()

    # Trafo × Nokta bazında özet
    grp = sub.groupby(["thermal_key", "nokta"], observed=True).agg(
        toplam=("toplam_kayit", "sum"),
        gecerli=("gecerli_kayit", "sum"),
        t_ort=("t_ort", "mean"),
        t_p95=("t_p95", "max"),
        t_maks=("t_maks", "max"),
    ).reset_index()
    grp["gecerli_oran"] = (grp["gecerli"] / grp["toplam"] * 100.0).round(1)

    piv_p95 = grp.pivot(index="thermal_key", columns="nokta", values="t_p95")
    ordered_cols = [c for c in ALL_THERMAL_POINTS if c in piv_p95.columns]
    piv_p95 = piv_p95[ordered_cols].round(1)

    # Trafo özet satırları + master_assets.db etiket birleştirme
    df_tr_master = asset_repo.list_transformers()
    tr_map: Dict[str, Dict[str, Any]] = {}
    if not df_tr_master.empty:
        for _, r in df_tr_master.iterrows():
            tk = str(r.get("thermal_plant_key") or "").strip()
            if tk:
                tr_map[tk] = r.to_dict()

    summary_rows = []
    for tk, g_tk in grp.groupby("thermal_key", observed=True):
        tot = int(g_tk["toplam"].sum())
        ok = int(g_tk["gecerli"].sum())
        pct = round(ok / tot * 100.0, 1) if tot else 0.0
        b_p95 = g_tk[g_tk["nokta"].isin(["Bushing-A", "Bushing-B", "Bushing-C"])]["t_p95"]
        b_spread_est = round(float(b_p95.max() - b_p95.min()), 1) if b_p95.notna().sum() >= 2 else None
        m_info = tr_map.get(str(tk), {})
        summary_rows.append({
            "Termal Anahtar": str(tk),
            "Santral": m_info.get("plant_id", "-"),
            "Trafo": m_info.get("name", "-"),
            "Marka / MVA": f"{m_info.get('brand') or '-'} / {m_info.get('rated_mva') or '-'} MVA",
            "Geçerli Veri (%)": pct,
            "Maks Sıcaklık (°C)": round(float(g_tk["t_maks"].max()), 1) if g_tk["t_maks"].notna().any() else None,
            "Bushing P95 Farkı (°C)": b_spread_est,
            "Durum": "⚠️ Düşük Veri" if pct < 50 else ("🟠 Bushing İzle" if (b_spread_est or 0) >= 6.0 else "🟢 Normal"),
        })

    return pd.DataFrame(summary_rows), piv_p95


def get_transformer_detail_series(
    thermal_key: str,
    start_date: str,
    end_date: str,
    max_points_per_channel: int = 1800,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Seçili trafo için alt-örneklenmiş OK zaman serisi, faz/radyatör farkı ve kalite özetini döner."""
    df = repo.read_thermal_15min(thermal_key=thermal_key, start_date=start_date, end_date=end_date)
    if df.empty:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    qual_summary = (
        df.groupby(["nokta", "kalite"], observed=True)
        .size()
        .unstack(fill_value=0)
        .reset_index()
    )

    spread_df = compute_bushing_phase_spread(df)
    spread_df = stride_downsample(spread_df, max_points=max_points_per_channel)

    ok_df = df[df["kalite"] == "OK"][["ts", "nokta", "sicaklik_c"]].copy()
    sampled_parts = []
    for _n, grp in ok_df.groupby("nokta", observed=True):
        sampled_parts.append(stride_downsample(grp, max_points=max_points_per_channel))
    series_df = pd.concat(sampled_parts, ignore_index=True) if sampled_parts else pd.DataFrame()
    return series_df, spread_df, qual_summary


@safe_cache_data(ttl=1800, max_entries=8, show_spinner=False)
def load_plant_epias_hourly_cached(plant_id: str) -> pd.DataFrame:
    """Seçili santralin EPİAŞ saatlik gerçekleşen üretimini (Generation_MWh ≈ MW) yerel saatle döner."""
    ep_path = Path("data") / "santraller" / plant_id / "epias_generation.parquet"
    if not ep_path.exists():
        return pd.DataFrame(columns=["ts_hour", "generation_mw"])
    try:
        df = pd.read_parquet(ep_path, columns=["Timestamp", "Generation_MWh"])
        ts = pd.to_datetime(df["Timestamp"], utc=True, errors="coerce")
        df["ts_hour"] = ts.dt.tz_convert("Europe/Istanbul").dt.tz_localize(None).dt.floor("h")
        df["generation_mw"] = pd.to_numeric(df["Generation_MWh"], errors="coerce")
        out = (
            df.dropna(subset=["ts_hour", "generation_mw"])
            .groupby("ts_hour", as_index=False)["generation_mw"]
            .mean()
        )
        out["generation_mw"] = out["generation_mw"].astype("float32")
        return out
    except Exception:
        return pd.DataFrame(columns=["ts_hour", "generation_mw"])


@safe_cache_data(ttl=1800, max_entries=8, show_spinner=False)
def load_plant_scada_ambient_hourly_cached(plant_id: str) -> Tuple[pd.DataFrame, str]:
    """4 GB RAM sunucu dostu: scada.parquet'ten yalnızca [PCTimeStamp, Ambient Temp] 2 sütununu
    okuyup saatlik santral ortalama ortam sıcaklığını (°C) döner. Yoksa boş DataFrame döner."""
    sc_path = Path("data") / "santraller" / plant_id / "scada.parquet"
    if not sc_path.exists():
        return pd.DataFrame(columns=["ts_hour", "ambient_c"]), ""
    try:
        import pyarrow.parquet as pq
        cols = pq.ParquetFile(sc_path).schema.names
        ts_col = next((c for c in cols if c.lower() in ("pctimestamp", "timestamp", "datetime", "date", "time")), None)
        amb_col = next(
            (c for c in cols if "amb" in c.lower() and "temp" in c.lower()),
            None,
        )
        if not ts_col or not amb_col:
            return pd.DataFrame(columns=["ts_hour", "ambient_c"]), ""
        df = pd.read_parquet(sc_path, columns=[ts_col, amb_col])
        df["ts_hour"] = pd.to_datetime(df[ts_col], errors="coerce").dt.floor("h")
        df["ambient_c"] = pd.to_numeric(df[amb_col], errors="coerce")
        # Fiziksel mantık dışı sensör artifaktlarını (-50..+65 °C dışı) ayıkla
        df.loc[(df["ambient_c"] < -50.0) | (df["ambient_c"] > 65.0), "ambient_c"] = np.nan
        out = (
            df.dropna(subset=["ts_hour", "ambient_c"])
            .groupby("ts_hour", as_index=False)["ambient_c"]
            .mean()
        )
        out["ambient_c"] = out["ambient_c"].astype("float32")
        return out, amb_col
    except Exception:
        return pd.DataFrame(columns=["ts_hour", "ambient_c"]), ""


@safe_cache_data(ttl=1800, max_entries=8, show_spinner=False)
def load_plant_open_meteo_ambient_hourly_cached(plant_id: str) -> pd.DataFrame:
    """data/ortak/open_meteo_cache.parquet içinden seçili santralin saatlik Open-Meteo
    2m ortam sıcaklığını (°C) döner. Sayfa açılışında blocking HTTP isteği yapmaz."""
    try:
        from config.data_paths import oku_ortak as _dp_ortak
        cache_path = Path(str(_dp_ortak("open_meteo_cache.parquet")))
    except Exception:
        cache_path = Path("data") / "ortak" / "open_meteo_cache.parquet"
    if not cache_path.exists():
        return pd.DataFrame(columns=["ts_hour", "open_meteo_c"])
    try:
        df = pd.read_parquet(cache_path, columns=["Plant", "PCTimeStamp", "Temperature"])
        sub = df[df["Plant"].astype(str) == str(plant_id)].copy()
        if sub.empty:
            return pd.DataFrame(columns=["ts_hour", "open_meteo_c"])
        sub["ts_hour"] = pd.to_datetime(sub["PCTimeStamp"], errors="coerce").dt.floor("h")
        sub["open_meteo_c"] = pd.to_numeric(sub["Temperature"], errors="coerce")
        out = (
            sub.dropna(subset=["ts_hour", "open_meteo_c"])
            .groupby("ts_hour", as_index=False)["open_meteo_c"]
            .mean()
        )
        out["open_meteo_c"] = out["open_meteo_c"].astype("float32")
        return out
    except Exception:
        return pd.DataFrame(columns=["ts_hour", "open_meteo_c"])


def get_integrated_thermal_hourly(
    thermal_key: str,
    plant_id: str,
    start_date: str,
    end_date: str,
    rated_mva: Optional[float] = None,
    is_dual_trafo: bool = False,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Seçili trafonun saatlik OK sıcaklıklarını, santralin EPİAŞ üretimi (MW / Yük %)
    ve ortam sıcaklığı (1. SCADA sensörü, 2. Open-Meteo ERA5 2m önbelleği) ile birleştirir."""
    df_15m = repo.read_thermal_15min(thermal_key=thermal_key, start_date=start_date, end_date=end_date)
    meta: Dict[str, Any] = {
        "has_epias": False,
        "has_ambient": False,
        "ambient_source": "Yok",
        "ambient_col": "",
        "is_dual_trafo": is_dual_trafo,
        "scada_max_date": "",
        "open_meteo_max_date": "",
    }
    if df_15m.empty:
        return pd.DataFrame(), meta

    ok = df_15m[df_15m["kalite"] == "OK"].copy()
    if ok.empty:
        return pd.DataFrame(), meta

    ok["ts_hour"] = pd.to_datetime(ok["ts"]).dt.floor("h")
    hourly = (
        ok.groupby(["ts_hour", "nokta"], observed=True)["sicaklik_c"]
        .mean()
        .reset_index()
    )
    hourly["hour"] = hourly["ts_hour"].dt.hour
    hourly["is_night"] = (hourly["hour"] >= 21) | (hourly["hour"] <= 5)

    # 1) EPİAŞ Saatlik Üretim Birleştirme
    df_ep = load_plant_epias_hourly_cached(plant_id)
    if not df_ep.empty:
        hourly = hourly.merge(df_ep, on="ts_hour", how="left")
        meta["has_epias"] = bool(hourly["generation_mw"].notna().any())
        if rated_mva and rated_mva > 0 and not is_dual_trafo:
            hourly["load_pct"] = (hourly["generation_mw"] / float(rated_mva) * 100.0).round(1)
        else:
            hourly["load_pct"] = np.nan
    else:
        hourly["generation_mw"] = np.nan
        hourly["load_pct"] = np.nan

    # 2) Ortam Sıcaklığı Birleştirme (1. SCADA, 2. Open-Meteo ERA5 2m yedek)
    df_amb, amb_col = load_plant_scada_ambient_hourly_cached(plant_id)
    df_om = load_plant_open_meteo_ambient_hourly_cached(plant_id)

    has_scada_amb = False
    has_om_amb = False

    if not df_amb.empty:
        hourly = hourly.merge(df_amb, on="ts_hour", how="left")
        has_scada_amb = bool(hourly["ambient_c"].notna().any())
        meta["ambient_col"] = amb_col
        meta["scada_max_date"] = str(df_amb["ts_hour"].max())[:10]
    else:
        hourly["ambient_c"] = np.nan

    if not df_om.empty:
        hourly = hourly.merge(df_om, on="ts_hour", how="left")
        meta["open_meteo_max_date"] = str(df_om["ts_hour"].max())[:10]
        # Yalnızca SCADA ortam sıcaklığı boş olan saatleri Open-Meteo ile doldur
        filled_mask = hourly["ambient_c"].isna() & hourly["open_meteo_c"].notna()
        if filled_mask.any():
            hourly.loc[filled_mask, "ambient_c"] = hourly.loc[filled_mask, "open_meteo_c"]
            has_om_amb = True
        hourly = hourly.drop(columns=["open_meteo_c"], errors="ignore")

    meta["has_ambient"] = bool(hourly["ambient_c"].notna().any())
    if has_scada_amb and has_om_amb:
        meta["ambient_source"] = f"SCADA ({amb_col}) + Open-Meteo ERA5 2m"
    elif has_scada_amb:
        meta["ambient_source"] = f"SCADA ({amb_col})"
    elif has_om_amb:
        meta["ambient_source"] = "Open-Meteo ERA5 2m"
    else:
        meta["ambient_source"] = "Yok"

    if meta["has_ambient"]:
        hourly["delta_t_amb"] = (hourly["sicaklik_c"].astype("float64") - hourly["ambient_c"].astype("float64")).round(2)
    else:
        hourly["delta_t_amb"] = np.nan

    return hourly, meta
