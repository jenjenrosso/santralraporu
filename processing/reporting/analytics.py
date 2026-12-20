"""
Bölüm 15: Santral Duruş ve Üretim Kaybı Yönetici Özeti (Executive Analytics) Analiz Motoru.
"""
from typing import Any, Dict
import numpy as np
import pandas as pd


def compute_executive_analytics(df_events: pd.DataFrame) -> Dict[str, Any]:
    """
    Kayıp hesaplanmış arıza tablosundan santral yönetici metriklerini üretir.
    """
    if df_events is None or df_events.empty:
        return {
            "has_data": False,
            "kpis": {},
            "bat_shield": {},
            "faults": {},
            "turbines_df": pd.DataFrame(),
            "top_root_causes": pd.DataFrame(),
            "worst_turbines": [],
        }

    df = df_events.copy()

    # Süre hesabı (saat)
    if "Time to" in df.columns and "Time from" in df.columns:
        dur_sec = (pd.to_datetime(df["Time to"]) - pd.to_datetime(df["Time from"])).dt.total_seconds().fillna(0)
        df["_hours"] = dur_sec / 3600.0
        df["_min"] = dur_sec / 60.0
    else:
        df["_hours"] = 0.0
        df["_min"] = 0.0

    # Kayıplar (MWh cinsine çevir). Eksik kolonda skaler 0 değil, indeksli
    # sıfır serisi kullanılır: aksi halde pd.to_numeric(0).fillna(...) AttributeError verir.
    uncorr_col = "Lost kWh (Düzeltmesiz)"
    if uncorr_col in df.columns:
        loss_uncorr_mwh = pd.to_numeric(df[uncorr_col], errors="coerce").fillna(0.0) / 1000.0
    else:
        loss_uncorr_mwh = pd.Series(0.0, index=df.index)
    df["_loss_uncorr_mwh"] = loss_uncorr_mwh

    corr_col = "Lost kWh (Hava Yoğunluğu Düzeltmeli)"
    has_corr = corr_col in df.columns and not df[corr_col].isna().all()
    if has_corr:
        loss_corr_mwh = pd.to_numeric(df[corr_col], errors="coerce").fillna(0.0) / 1000.0
        df["_loss_corr_mwh"] = loss_corr_mwh
    else:
        df["_loss_corr_mwh"] = None

    total_events = len(df)
    total_downtime_hours = float(df["_hours"].sum())
    total_loss_uncorr = float(df["_loss_uncorr_mwh"].sum())
    total_loss_corr = float(df["_loss_corr_mwh"].sum()) if has_corr else None
    avg_event_duration_min = float(df["_min"].mean()) if total_events > 0 else 0.0

    # Bat Shield (Yarasa Koruması Kısıntısı) ayrıştırması
    bat_col = df["Bat_Shield_Bolmesi"].astype(bool) if "Bat_Shield_Bolmesi" in df.columns else pd.Series(False, index=df.index)
    ev_col = df["Event"].astype(str) if "Event" in df.columns else pd.Series("", index=df.index)
    txt_col = df["Event text"].astype(str) if "Event text" in df.columns else pd.Series("", index=df.index)
    is_bat_series = (
        bat_col
        | ev_col.str.contains("17576", na=False)
        | txt_col.str.contains("bat shield", case=False, na=False)
    )
    df["_is_bat"] = is_bat_series

    df_bat = df[df["_is_bat"]]
    df_fault = df[~df["_is_bat"]]

    bat_hours = float(df_bat["_hours"].sum())
    bat_count = len(df_bat)
    bat_mwh = float(df_bat["_loss_uncorr_mwh"].sum())
    bat_corr_mwh = float(df_bat["_loss_corr_mwh"].sum()) if has_corr else None
    bat_pct = round((bat_mwh / total_loss_uncorr * 100.0), 1) if total_loss_uncorr > 0 else 0.0

    fault_hours = float(df_fault["_hours"].sum())
    fault_count = len(df_fault)
    fault_mwh = float(df_fault["_loss_uncorr_mwh"].sum())
    fault_corr_mwh = float(df_fault["_loss_corr_mwh"].sum()) if has_corr else None
    fault_pct = round((fault_mwh / total_loss_uncorr * 100.0), 1) if total_loss_uncorr > 0 else 0.0

    # Türbin bazında karşılaştırma tablosu
    turb_rows = []
    for turb, grp in df.groupby("Turbine"):
        grp_bat = grp[grp["_is_bat"]]
        grp_fault = grp[~grp["_is_bat"]]

        t_hours = float(grp["_hours"].sum())
        t_count = len(grp)
        t_bat_mwh = float(grp_bat["_loss_uncorr_mwh"].sum())
        t_fault_mwh = float(grp_fault["_loss_uncorr_mwh"].sum())
        t_tot_mwh = float(grp["_loss_uncorr_mwh"].sum())
        t_corr_mwh = float(grp["_loss_corr_mwh"].sum()) if has_corr else None
        t_share = round((t_tot_mwh / total_loss_uncorr * 100.0), 1) if total_loss_uncorr > 0 else 0.0

        turb_rows.append({
            "Turbine": turb,
            "Duruş_Saati": round(t_hours, 1),
            "Duruş_Adedi": t_count,
            "Bat_Shield_MWh": round(t_bat_mwh, 2),
            "Arıza_MWh": round(t_fault_mwh, 2),
            "Toplam_Kayıp_MWh": round(t_tot_mwh, 2),
            "Yoğunluk_Düzeltmeli_MWh": round(t_corr_mwh, 2) if t_corr_mwh is not None else None,
            "Santral_Payı_%": t_share,
        })

    turbines_df = pd.DataFrame(turb_rows)
    if not turbines_df.empty:
        turbines_df = turbines_df.sort_values(by="Toplam_Kayıp_MWh", ascending=False).reset_index(drop=True)

    # En çok kaybettiren ilk 3 türbin
    worst_turbines = []
    if not turbines_df.empty:
        for _, w_row in turbines_df.head(3).iterrows():
            worst_turbines.append({
                "turbine": w_row["Turbine"],
                "loss_mwh": w_row["Toplam_Kayıp_MWh"],
                "fault_mwh": w_row["Arıza_MWh"],
                "hours": w_row["Duruş_Saati"],
                "count": int(w_row["Duruş_Adedi"]),
                "share": w_row["Santral_Payı_%"],
            })

    # En çok kayba neden olan ilk 5 kök neden (Gerçek arızalar odaklı)
    rc_group = df_fault.groupby(["Event", "Event text"]).agg(
        Olay_Adedi=("_hours", "count"),
        Toplam_Saat=("_hours", "sum"),
        Toplam_Kayıp_MWh=("_loss_uncorr_mwh", "sum"),
    ).reset_index()

    if not rc_group.empty:
        rc_group["Toplam_Saat"] = rc_group["Toplam_Saat"].round(1)
        rc_group["Toplam_Kayıp_MWh"] = rc_group["Toplam_Kayıp_MWh"].round(2)
        rc_group["Kayıp_Payı_%"] = (
            (rc_group["Toplam_Kayıp_MWh"] / total_loss_uncorr * 100.0).round(1)
            if total_loss_uncorr > 0
            else 0.0
        )
        top_root_causes = rc_group.sort_values(by="Toplam_Kayıp_MWh", ascending=False).head(5).reset_index(drop=True)
    else:
        top_root_causes = pd.DataFrame(columns=["Event", "Event text", "Olay_Adedi", "Toplam_Saat", "Toplam_Kayıp_MWh", "Kayıp_Payı_%"])

    # Yoğunluk farkı
    density_diff_mwh = (total_loss_uncorr - total_loss_corr) if total_loss_corr is not None else None
    density_diff_pct = (
        round((density_diff_mwh / total_loss_uncorr * 100.0), 2)
        if (density_diff_mwh is not None and total_loss_uncorr > 0)
        else None
    )

    return {
        "has_data": True,
        "kpis": {
            "total_events": total_events,
            "total_downtime_hours": round(total_downtime_hours, 1),
            "avg_event_duration_min": round(avg_event_duration_min, 1),
            "total_loss_uncorr_mwh": round(total_loss_uncorr, 2),
            "total_loss_corr_mwh": round(total_loss_corr, 2) if total_loss_corr is not None else None,
            "density_diff_mwh": round(density_diff_mwh, 2) if density_diff_mwh is not None else None,
            "density_diff_pct": density_diff_pct,
            "has_temperature": has_corr,
        },
        "bat_shield": {
            "hours": round(bat_hours, 1),
            "count": bat_count,
            "mwh": round(bat_mwh, 2),
            "corr_mwh": round(bat_corr_mwh, 2) if bat_corr_mwh is not None else None,
            "pct": bat_pct,
        },
        "faults": {
            "hours": round(fault_hours, 1),
            "count": fault_count,
            "mwh": round(fault_mwh, 2),
            "corr_mwh": round(fault_corr_mwh, 2) if fault_corr_mwh is not None else None,
            "pct": fault_pct,
        },
        "turbines_df": turbines_df,
        "top_root_causes": top_root_causes,
        "worst_turbines": worst_turbines,
    }
