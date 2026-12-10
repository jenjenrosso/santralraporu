"""
services/dashboard_agg.py — Dashboard toplama yardımcıları.

Tasarım sözleşmesi:
- SAF pandas: `import streamlit` YOK (headless + birim test dostu).
- Değişmez: aylık toplamlar, günlük toplamlara KURUŞU KURUŞUNA eşittir
  (tests/test_dashboard_agg.py kilidi).
- CF paydası TAKVİM ayıdır (eksik gün annualize edilmez).
- NaN: pandas sum varsayılanıyla atlanır (belgeli davranış).
"""
import numpy as np
import pandas as pd

AY_ADLARI_TR = ["Oca", "Şub", "Mar", "Nis", "May", "Haz",
                "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]

_SUM_COLS = [
    "Prod_MWh", "Prod_Clip_MWh", "Internal_Cons_MWh",
    "Theo_MWh", "Theo_MWh_IEC",
    "Underperf_MWh", "Underperf_MWh_IEC",
    "Curtail_Loss_MWh", "Curtail_Loss_MWh_IEC",
    "Curtail_Down_Loss_MWh", "Curtail_Down_Loss_MWh_IEC",
    "Curtail_Derate_Loss_MWh", "Curtail_Derate_Loss_MWh_IEC",
    "Event_Curtail_Loss_MWh", "Event_Curtail_Loss_MWh_IEC",
    "Derate_Loss_MWh", "Derate_Loss_MWh_IEC",
    "Micro_Down_Loss_MWh", "Micro_Down_Loss_MWh_IEC",
    "Event_Down_Loss_MWh", "Event_Down_Loss_MWh_IEC",
    "Down_Loss_MWh", "Down_Loss_MWh_IEC", "Down_Loss_MWh_Standart",
    "Overperf_MWh", "Overperf_MWh_IEC", "OEM_Poss_MWh",
    "Underperf_Exp_MWh", "Underperf_Exp_MWh_IEC",
    "Run_Hours", "Alarm_Hours", "Down_Hours", "External_Grid_Hours",
    "Scada_Count", "Fault_Count", "Missing_Power_Count",
]


def aggregate_monthly(df_daily, turbine=None, capacity_mw=None, rated_map=None):
    """Günlük özeti türbin-ay tanesine indirger.

    turbine verilirse yalnızca o türbin; None ise türbinler ayrı satırlarda.
    capacity_mw verilirse CF (%) kolonu eklenir:
    - tek türbin çağrısında payda takvim ayıdır (kilitli davranış);
    - türbin-ay satırlarında her türbin kendi rated gücü (rated_map) ve kendi
      kapsanan günü (Gun × 24 sa) ile bölünür; rated çözülemeyen satırda CF
      üretilmez (uydurma yok).
    Döndürür: [Turbine, Month, Ay, Gun, <toplamlar...>, (CF)].
    """
    cols = ["Turbine", "Month", "Ay", "Gun"]
    if df_daily is None or df_daily.empty or "Date" not in df_daily.columns:
        return pd.DataFrame(columns=cols)
    df = df_daily.copy()
    df["_dt"] = pd.to_datetime(df["Date"], errors="coerce")
    df = df.dropna(subset=["_dt"])
    if df.empty:
        return pd.DataFrame(columns=cols)
    if turbine is not None:
        if "Turbine" not in df.columns:
            return pd.DataFrame(columns=cols)
        df = df[df["Turbine"].astype(str) == str(turbine)]
        if df.empty:
            return pd.DataFrame(columns=cols)
    df["_month"] = df["_dt"].dt.to_period("M")
    keys = ["_month"] + (["Turbine"] if "Turbine" in df.columns else [])
    present = [c for c in _SUM_COLS if c in df.columns]
    agg = {c: "sum" for c in present}
    agg["_dt"] = "nunique"
    grouped = df.groupby(keys, observed=True).agg(agg).reset_index()
    grouped = grouped.rename(columns={"_month": "Month", "_dt": "Gun"})
    grouped["Ay"] = (grouped["Month"].dt.month.apply(lambda m: AY_ADLARI_TR[m - 1])
                     + " " + grouped["Month"].dt.year.astype(str))
    if capacity_mw and "Prod_MWh" in grouped.columns:
        if turbine is not None or "Turbine" not in grouped.columns:
            hours = grouped["Month"].dt.days_in_month * 24.0
            grouped["CF"] = (grouped["Prod_MWh"] / (float(capacity_mw) * hours) * 100.0).clip(lower=0.0, upper=100.0).round(2)
        else:
            _rm = dict(rated_map or {})
            _n_t = max(1, grouped["Turbine"].nunique())
            _cf_vals = []
            for _, _gr in grouped.iterrows():
                _t = str(_gr.get("Turbine", ""))
                _rated = float(_rm.get(_t, 0.0) or 0.0) if _t in _rm else (float(capacity_mw) / _n_t if _n_t else 0.0)
                _hrs = float(_gr.get("Gun", 0) or 0) * 24.0
                if _rated > 0 and _hrs > 0:
                    _cf_vals.append(round(max(0.0, min(100.0, float(_gr.get("Prod_MWh", 0.0) or 0.0) / (_rated * _hrs) * 100.0)), 2))
                else:
                    _cf_vals.append(float("nan"))
            grouped["CF"] = _cf_vals
        cols = cols + ["CF"]
    ordered = [c for c in (["Turbine", "Month", "Ay", "Gun"] + present + (["CF"] if "CF" in grouped.columns else []))
               if c in grouped.columns]
    out = grouped[ordered].sort_values(["Month"] + (["Turbine"] if "Turbine" in grouped.columns else []))
    return out.reset_index(drop=True)


def pc_cut_speeds(pc_df):
    """Güç eğrisi tablosundan (cut-in, cut-out, nominal kW) çıkarır.

    cut-in: gücü >0 olan ilk rüzgar hızı; cut-out: tablonun son hızı;
    nominal: güç kolonunun maksimumu. Boş/geçersizde (None, None, 0.0).
    """
    try:
        if pc_df is None or len(pc_df) == 0:
            return None, None, 0.0
        w = pd.to_numeric(pc_df.iloc[:, 0], errors="coerce")
        p = pd.to_numeric(pc_df.iloc[:, 1], errors="coerce")
        rated = float(p.max()) if not p.dropna().empty else 0.0
        pos = w[p.fillna(0.0) > 0.0]
        cut_in = float(pos.min()) if not pos.empty else None
        cut_out = float(w.dropna().max()) if not w.dropna().empty else None
        return cut_in, cut_out, rated
    except (ValueError, TypeError, IndexError, KeyError):
        return None, None, 0.0


def parse_model(model_str):
    """'Siemens SWT 2.3-108' -> ('Siemens', 'SWT 2.3-108'). Üretici ilk kelime."""
    s = str(model_str or "").strip()
    if not s:
        return "—", "—"
    if " " not in s:
        return s, s
    maker, rest = s.split(" ", 1)
    rest = rest.strip()
    if rest.upper().endswith(" MW"):
        rest = rest[:-3].strip()
    return maker, rest or maker


def cf_effective(prod_mwh, capacity_mw, hours, down_hours):
    """Duruş hariç paydada kapasite faktörü. Payda <= 0 ise 0.0."""
    try:
        denom = float(capacity_mw) * (float(hours) - float(down_hours))
        if denom <= 0:
            return 0.0
        return round(float(prod_mwh) / denom * 100.0, 2)
    except (ValueError, TypeError, ZeroDivisionError):
        return 0.0


def sector_index(direction_deg, n_sectors=16):
    """Rüzgar yönünü sektör indisine çevirir (0 = Kuzey merkezli)."""
    n = max(1, int(n_sectors))
    d = np.mod(np.asarray(direction_deg, dtype=float), 360.0)
    width = 360.0 / n
    return (np.floor((d + width / 2.0) / width).astype(int)) % n


def sector_summary(wind, direction, power, loss=None, n_sectors=16, minutes_per_row=10.0):
    """Sektör bazında saat, ortalama rüzgar, enerji, kayıp ve maks güç.

    NaN satırlar düşer; boş girdide boş çerçeve döner. Enerji birimi MWh
    (güç kW varsayımıyla). minutes_per_row örnekleme aralığıdır.
    """
    n = max(1, int(n_sectors))
    frame = pd.DataFrame({
        "w": pd.to_numeric(wind, errors="coerce"),
        "d": pd.to_numeric(direction, errors="coerce"),
        "p": pd.to_numeric(power, errors="coerce"),
    })
    if loss is not None:
        frame["l"] = pd.to_numeric(loss, errors="coerce")
    frame = frame.dropna(subset=["w", "d", "p"])
    cols = ["sector", "angle_deg", "hours", "mean_wind", "energy_mwh",
            "loss_mwh", "max_power_kw"]
    if frame.empty:
        return pd.DataFrame(columns=cols)
    frame["sector"] = sector_index(frame["d"].to_numpy(), n)
    hours = frame.groupby("sector").size().reindex(range(n), fill_value=0)
    energy = frame.groupby("sector")["p"].sum().reindex(range(n), fill_value=0.0)
    data = {
        "sector": list(range(n)),
        "angle_deg": [(i * 360.0 / n) for i in range(n)],
        "hours": (hours * float(minutes_per_row) / 60.0).round(2).tolist(),
        "mean_wind": frame.groupby("sector")["w"].mean().reindex(
            range(n)).round(2).tolist(),
        "energy_mwh": (energy * float(minutes_per_row) / 60000.0).round(2).tolist(),
        "max_power_kw": frame.groupby("sector")["p"].max().reindex(
            range(n)).round(1).tolist(),
    }
    if "l" in frame.columns:
        loss = frame.groupby("sector")["l"].sum().reindex(range(n), fill_value=0.0)
        data["loss_mwh"] = (loss * float(minutes_per_row) / 60000.0).round(2).tolist()
    else:
        data["loss_mwh"] = [0.0] * n
    return pd.DataFrame(data, columns=cols)


def expected_power(wind, pc_wind, pc_power):
    """Güç eğrisinden beklenen güç (enterpolasyon, dışta 0)."""
    return np.interp(np.asarray(wind, dtype=float),
                     np.asarray(pc_wind, dtype=float),
                     np.asarray(pc_power, dtype=float),
                     left=0.0, right=0.0)


def performance_ratio(power, expected, min_expected_kw=50.0):
    """Fiili/beklenen yüzde; eşik altı ve geçersizde NaN (sessiz yutma yok)."""
    act = np.asarray(power, dtype=float)
    exp = np.asarray(expected, dtype=float)
    out = np.full_like(act, np.nan, dtype=float)
    ok = np.isfinite(act) & np.isfinite(exp) & (exp >= float(min_expected_kw))
    out[ok] = act[ok] / exp[ok] * 100.0
    return out


def binned_median(x, y, bin_width=0.5, x_min=0.0, x_max=25.0, min_count=3):
    """x eksenini kutulara bölüp her kutunun y medyanını döndürür.

    Az örnekli kutular (< min_count) NaN döner (yanıltıcı medyan çizilmez).
    Döndürür: (kutu_merkezleri, medyanlar, sayımlar).
    """
    xv = pd.to_numeric(pd.Series(x), errors="coerce").to_numpy(dtype=float)
    yv = pd.to_numeric(pd.Series(y), errors="coerce").to_numpy(dtype=float)
    ok = np.isfinite(xv) & np.isfinite(yv)
    xv, yv = xv[ok], yv[ok]
    edges = np.arange(float(x_min), float(x_max) + float(bin_width), float(bin_width))
    centers = (edges[:-1] + edges[1:]) / 2.0
    medians = np.full(len(centers), np.nan)
    counts = np.zeros(len(centers), dtype=int)
    if len(xv):
        idx = np.clip(np.digitize(xv, edges) - 1, 0, len(centers) - 1)
        for b in range(len(centers)):
            vals = yv[idx == b]
            counts[b] = len(vals)
            if len(vals) >= min_count:
                medians[b] = float(np.median(vals))
    return centers, medians, counts


def daily_kpis(df_days, capacity_mw, include_yat_as_downtime: bool = True):
    """Günlük satırlara availability (%) ve CF (%) kolonları ekler.

    UTILITY tanımı (varsayılan): YAT/TEİAŞ/harici şebeke dahil tüm duruşlar düşürür.
    - Sayaçlı satır (`Has_Run_Counter` true, yoksa `Run_Hours > 0`): `Run_Hours / 24`
      (`External_Grid_Hours` sayaca EKLENMEZ).
    - Sayaçsız satır: `1 - min(24, Down_Hours + External_Grid_Hours) / 24`.
    `include_yat_as_downtime=False` ise eski davranış (sayaçlıda `Run + External`,
    sayaçsızda yalnızca `Down_Hours`).
    CF = Prod / (kapasite × 24); Kayıp CF = kayıp kolonları toplamı / (kapasite × 24).
    Girdi değişmez (kopya üzerinde çalışır).
    """
    out = df_days.copy()
    try:
        cap = float(capacity_mw)
    except (TypeError, ValueError):
        cap = 0.0
    hours = 24.0
    _run = pd.to_numeric(out["Run_Hours"], errors="coerce").fillna(0.0) if "Run_Hours" in out.columns else pd.Series(0.0, index=out.index)
    _ext = pd.to_numeric(out["External_Grid_Hours"], errors="coerce").fillna(0.0) if "External_Grid_Hours" in out.columns else pd.Series(0.0, index=out.index)
    _down = pd.to_numeric(out["Down_Hours"], errors="coerce").fillna(0.0) if "Down_Hours" in out.columns else pd.Series(0.0, index=out.index)
    if "Has_Run_Counter" in out.columns:
        _use_counter = out["Has_Run_Counter"].fillna(False).astype(bool)
    elif "Run_Hours" in out.columns:
        _use_counter = _run > 0
    else:
        _use_counter = pd.Series(False, index=out.index)
    if include_yat_as_downtime:
        _avail_c = (_run / hours * 100.0).clip(lower=0.0, upper=100.0)
        _eff_down = pd.concat([_down, _ext], axis=1).sum(axis=1).clip(upper=hours)
        _avail_e = ((1.0 - _eff_down / hours) * 100.0).clip(lower=0.0, upper=100.0)
    else:
        _avail_c = ((_run + _ext) / hours * 100.0).clip(lower=0.0, upper=100.0)
        _avail_e = ((1.0 - _down / hours) * 100.0).clip(lower=0.0, upper=100.0)
    if "Run_Hours" in out.columns or "Down_Hours" in out.columns:
        out["Availability"] = pd.Series(np.where(_use_counter, _avail_c, _avail_e), index=out.index).round(1)
    else:
        out["Availability"] = 100.0
    if cap > 0 and "Prod_MWh" in out.columns:
        prod = pd.to_numeric(out["Prod_MWh"], errors="coerce").fillna(0.0)
        out["CF"] = (prod / (cap * hours) * 100.0).round(1)
        loss_cols = [c for c in ("Down_Loss_MWh", "Micro_Down_Loss_MWh", "Curtail_Loss_MWh",
                                 "Derate_Loss_MWh", "Underperf_MWh") if c in out.columns]
        if loss_cols:
            loss = sum(pd.to_numeric(out[c], errors="coerce").fillna(0.0) for c in loss_cols)
            out["Loss_CF"] = (loss / (cap * hours) * 100.0).round(1)
        else:
            out["Loss_CF"] = 0.0
    else:
        out["CF"] = 0.0
        out["Loss_CF"] = 0.0
    return out


def daily_breakdown(df_daily, turbine):
    """Türbinin günlük satırlarını kronolojik döndürür (hesap yok, passthrough)."""
    cols = ["Date", "Prod_MWh", "Theo_MWh", "Down_Loss_MWh", "Micro_Down_Loss_MWh",
            "Curtail_Loss_MWh", "Derate_Loss_MWh", "Underperf_MWh", "Overperf_MWh",
            "Run_Hours", "Down_Hours"]
    if df_daily is None or df_daily.empty or "Date" not in df_daily.columns:
        return pd.DataFrame(columns=cols)
    df = df_daily.copy()
    if "Turbine" in df.columns and turbine is not None:
        df = df[df["Turbine"].astype(str) == str(turbine)]
    keep = [c for c in cols if c in df.columns]
    out = df[keep].sort_values("Date").reset_index(drop=True)
    return out


_OEM_LOGO_FILES = {
    "VESTAS": "vestas.png",
    "SIEMENS": "siemens.png",
    "GAMESA": "gamesa.png",
    "NORDEX": "nordex.png",
    "GE": "ge.png",
}


def oem_logo_datauri(maker, assets_dir="assets/oem"):
    """Üretici adına karşılık gelen logo dosyasını data-URI yapar.

    Dosya yoksa "" döner (çağıran metne düşer). assets_dir parametresi
    test edilebilirlik içindir. Tehlikeli yol öğeleri elenir.
    """
    import base64
    import os as _os
    key = str(maker or "").strip().upper()
    fname = _OEM_LOGO_FILES.get(key)
    if fname is None and key:
        safe = "".join(c for c in key.lower() if c.isalnum())
        fname = f"{safe}.png" if safe else None
    if not fname:
        return ""
    for ext in (fname, _os.path.splitext(fname)[0] + ".jpg",
                _os.path.splitext(fname)[0] + ".svg"):
        if _os.path.basename(ext) != ext:
            continue
        path = _os.path.join(str(assets_dir or ""), ext)
        try:
            with open(path, "rb") as f:
                raw = f.read(512 * 1024)
            if not raw:
                continue
            mime = "image/svg+xml" if ext.endswith(".svg") else (
                "image/jpeg" if ext.endswith(".jpg") else "image/png")
            return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
        except OSError:
            continue
    return ""
