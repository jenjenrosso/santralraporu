"""M3 sifir-fark dogrulamasi: Bandirma YTD, full vs dar profil.

Salt-okunur: `data/` yazilmaz, yalnizca `load_scada_for_plant` ile YTD
penceresi okunur (uretimdekiyle ayni kod yolu). Her sayfa icin once full,
sonra sayfanin profiliyle yuklenir; sayfanin gercekten dokundugu
hesaplar iki cercevede de calistirilir ve sonuclar karsilastirilir.

Kural: en kucuk sayisal sapmada sayfa "full"da kalir (cikista FAIL).
Basarili sayfalar sidebar haritasinda darda acilabilir.

Kullanim (proje kokunden):
    python scripts/verify_scada_column_profiles_bandirma.py
"""
import gc
import math
import sys
import pathlib

KOK = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KOK))

PLANT = sys.argv[1] if len(sys.argv) > 1 else "2 - Bandirma WPP"

SAYFALAR = [
    # (key_suffix, etiket, profil, istatistik-kapsami)
    # Kapsam = sayfanin ETKIN sekmelerinin gercekten dokundugu gruplar.
    # Ruzgar Analizi'nde "Otomatik Kok Neden" sekmesi donduruldugu icin
    # pitch/limit burada YOK (acilirsa profil pitch_yaw ile genisletilecek).
    # Senaryo sayfasi kendi 5-kolon slim okumasini yapar (time/turbine/
    # wind/power/[temp]); sidebar cercevesi core_pc ile ayni kumeyi verir.
    ("turb", "Anomali & Ariza Teshisi", ["core_pc", "pitch_yaw",
                                         "availability_fault", "wind_dir"],
     {"base", "pitch", "dir", "limits"}),
    ("an", "Performans ve Guc Egrisi", ["core_pc", "pitch_yaw",
                                        "availability_fault", "wind_dir"],
     {"base", "pitch", "dir", "limits"}),
    ("an", "Ruzgar Analizi", ["core_pc", "wind_dir"],
     {"base", "dir"}),
    ("turb", "Ruzgar Senaryosu (Deneysel)", "core_pc",
     {"base"}),
]


def _mb(df) -> float:
    try:
        return float(df.memory_usage(index=True, deep=False).sum()) / 1e6
    except Exception:
        return float("nan")


def _roller(df):
    """Gorunumlerin gercekten kullandigi kolonlari coz (gorunum mantigiyla)."""
    from loaders.column_resolver import resolve_scada_columns
    sema = resolve_scada_columns(list(df.columns))
    cols = {c for c in df.columns}
    out = {
        "time": sema.time_col if sema.time_col in cols else None,
        "turbine": sema.turbine_col if sema.turbine_col in cols else None,
        "wind": sema.wind_col if sema.wind_col in cols else None,
        "power": sema.power_col if sema.power_col in cols else None,
        "temp": sema.temp_col if sema.temp_col in cols else None,
        "dir": sema.dir_col if sema.dir_col in cols else None,
    }
    pitch_cands = [c for c in df.columns
                   if ("pitch" in str(c).lower()
                       or "pitchangle" in str(c).lower())]
    avg = [c for c in pitch_cands
           if all(k not in str(c).lower() for k in ("std", "min", "max"))]
    out["pitch"] = (avg[0] if avg else
                    (pitch_cands[0] if pitch_cands else None))
    try:
        from config.scada_column_profiles import (_is_limit_col,
                                                  _is_derate_col,
                                                  _is_possible_col)
        from config.scada_column_profiles import _m_run as _run
        out["limits"] = sorted(c for c in df.columns if _is_limit_col(c))
        out["derates"] = sorted(c for c in df.columns if _is_derate_col(c))
        out["possibles"] = sorted(c for c in df.columns if _is_possible_col(c))
        out["run"] = _run(list(df.columns))
    except Exception:
        out["limits"] = sorted(
            c for c in df.columns if "limit" in str(c).lower())
        out["derates"] = sorted(
            c for c in df.columns if "derate" in str(c).lower())
        out["possibles"] = []
        out["run"] = None
    if out["run"] is not None and out["run"] not in cols:
        out["run"] = None
    return out


def _r(x, nd=9):
    if x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return x
    if math.isnan(f):
        return None
    return round(f, nd)


def sayfa_istatistikleri(df, kapsam=frozenset({"base", "pitch", "dir", "limits"})):
    """Sayfa hesaplarinin dokundugu tum girdilerin ozeti (deterministik).

    `kapsam` sayfanin ETKIN sekmelerinin kullandigi gruplarla sinirlidir;
    sayfanin acmadigi kolonlar karsilastirmaya girmez (örn. Ruzgar Analizi
    pitch/limit okumaz — darda olmamasi fark degil, beklenen daralmadir).
    """
    import pandas as pd
    r = _roller(df)
    st = {"n_rows": int(len(df))}
    tcol, bcol = r["time"], r["turbine"]
    st["time_min"] = str(pd.to_datetime(df[tcol]).min()) if tcol else None
    st["time_max"] = str(pd.to_datetime(df[tcol]).max()) if tcol else None
    st["turbines"] = sorted(map(str, df[bcol].dropna().unique())) if bcol else None
    if r["power"] and bcol:
        g = df.groupby(bcol)[r["power"]].sum(min_count=1)
        st["energy_per_turbine_kwh"] = {str(k): _r(v) for k, v in
                                       sorted(g.items(), key=lambda kv: str(kv[0]))}
        st["power_sum"] = _r(df[r["power"]].sum())
        st["power_mean"] = _r(df[r["power"]].mean())
    else:
        st["energy_per_turbine_kwh"] = None
        st["power_sum"] = _r(df[r["power"]].sum()) if r["power"] else None
        st["power_mean"] = None
    st["wind_mean"] = _r(df[r["wind"]].mean()) if r["wind"] else None
    if r["temp"]:
        s = pd.to_numeric(df[r["temp"]], errors="coerce")
        st["temp_q_low"] = _r(s.quantile(0.0005))
        st["temp_q_high"] = _r(s.quantile(0.9995))
    else:
        st["temp_q_low"] = st["temp_q_high"] = None
    st["run_sum"] = _r(pd.to_numeric(df[r["run"]], errors="coerce").sum()) if r["run"] else None
    st["pure_rate"] = (_r(df["Is_Pure_Normal"].mean())
                       if "Is_Pure_Normal" in df.columns else None)
    if "pitch" in kapsam and r["pitch"] and r["wind"] and bcol:
        sub = df[[bcol, r["wind"], r["pitch"]]].dropna()
        w = pd.to_numeric(sub[r["wind"]], errors="coerce")
        bins = (w / 0.5).round() * 0.5
        gb = pd.to_numeric(sub[r["pitch"]], errors="coerce").groupby(bins).mean()
        st["pitch_per_halfms_bin"] = {str(k): _r(v) for k, v in
                                     sorted(gb.items())}
        gp = pd.to_numeric(sub[r["pitch"]], errors="coerce").groupby(
            sub[bcol].astype(str)).mean()
        st["pitch_per_turbine"] = {str(k): _r(v) for k, v in
                                  sorted(gp.items())}
    else:
        st["pitch_per_halfms_bin"] = None
        st["pitch_per_turbine"] = None
    if "dir" in kapsam and r["dir"]:
        d = pd.to_numeric(df[r["dir"]], errors="coerce").dropna()
        sec = ((d % 360.0) // 22.5).astype(int)
        st["dir_sector_counts"] = {str(k): int(v) for k, v in
                                  sorted(sec.value_counts().items())}
        st["dir_mean"] = _r(d.mean())
    else:
        st["dir_sector_counts"] = None
        st["dir_mean"] = None
    for anahtar in ("limits", "derates", "possibles"):
        if "limits" not in kapsam:
            st[f"{anahtar}_sum"] = None
            continue
        toplam = {}
        for c in r[anahtar]:
            toplam[str(c)] = _r(pd.to_numeric(df[c], errors="coerce").sum())
        st[f"{anahtar}_sum"] = toplam or None
    return st


def karsilastir(a, b, yol=""):
    """Iki istatistik sozlugunu karsilastir; fark listesi doner."""
    farklar = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            farklar += karsilastir(a.get(k), b.get(k),
                                  f"{yol}.{k}" if yol else str(k))
        return farklar
    if a != b:
        farklar.append(f"{yol}: full={str(a)[:120]} dar={str(b)[:120]}")
    return farklar


def main():
    from services.plant_data_service import load_scada_for_plant
    from loaders import parquet_loader as _pq
    from config.data_paths import oku_scada as _oku
    import pyarrow.parquet as pq

    print(f"[m3-dogrulama] santral: {PLANT}")
    schema = pq.ParquetFile(str(_oku(PLANT))).schema_arrow.names
    print(f"[m3-dogrulama] sema: {len(schema)} kolon")
    genel_basari = True
    for _ks, etiket, profil, kapsam in SAYFALAR:
        _pq.load_parquet_cached.clear()
        gc.collect()
        df_full, _ = load_scada_for_plant(PLANT)
        assert df_full is not None and not df_full.empty, "full yuklenemedi"
        n_full, mb_full = len(df_full), _mb(df_full)
        c_full = list(df_full.columns)
        st_full = sayfa_istatistikleri(df_full, kapsam)
        del df_full
        _pq.load_parquet_cached.clear()
        gc.collect()
        df_dar, _ = load_scada_for_plant(PLANT, column_profile=profil)
        assert df_dar is not None and not df_dar.empty, "dar yuklenemedi"
        n_dar, mb_dar = len(df_dar), _mb(df_dar)
        c_dar = list(df_dar.columns)
        st_dar = sayfa_istatistikleri(df_dar, kapsam)
        del df_dar
        _pq.load_parquet_cached.clear()
        gc.collect()
        farklar = []
        if set(c_dar) - set(c_full):
            farklar.append(f"kolon-fazlasi: {sorted(set(c_dar) - set(c_full))}")
        if n_full != n_dar:
            farklar.append(f"satir: full={n_full} dar={n_dar}")
        farklar += karsilastir(st_full, st_dar)
        durum = "GECTI" if not farklar else "KALDI(full)"
        if farklar:
            genel_basari = False
        print(f"[{durum}] {etiket}: profil={profil} "
              f"kolon full={len(c_full)} dar={len(c_dar)} "
              f"ram full={mb_full:.0f}MB dar={mb_dar:.0f}MB satir={n_full}")
        for f in farklar[:10]:
            print(f"    - {f}")
    print("[m3-dogrulama] SONUC:", "TUMU GECTI" if genel_basari else "KALAN VAR")
    return 0 if genel_basari else 1


if __name__ == "__main__":
    raise SystemExit(main())
