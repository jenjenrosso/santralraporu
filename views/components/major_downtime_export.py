"""
Majör Duruş dışa aktarma yardımcıları (RAM-dostu).

Tablo satırı biçimlendirme + izlenebilirlik sütunları tek yerdedir:
`Major_Durus_Listesi` 1. sekme tablosu ve Excel çıktısı aynı yardımcıları kullanır.
Excel yalnızca çağrıldığında (`build_major_downtime_excel_bytes`) üretilir;
boşta RAM tüketmez.
"""
from __future__ import annotations

import io
from typing import Any, Dict

import pandas as pd


def format_created_display(value: Any) -> str:
    """`created_by` hücresi: boşsa '—'."""
    s = str(value or "").strip()
    return s if s else "—"


def format_created_at_display(value: Any) -> str:
    """`created_at` hücresi: `GG.AA.YYYY SS:DD`, boş/geçersizse '—'."""
    ts = pd.to_datetime(value, errors="coerce")
    if pd.isna(ts):
        return "—"
    return ts.strftime("%d.%m.%Y %H:%M")


def format_last_edit_display(record: Dict[str, Any]) -> str:
    """`Son Düzenleme` hücresi.

    - `updated_by` doluysa: `GG.AA.YYYY SS:DD · <updated_by>`
    - `updated_by` boş ama `updated_at != created_at` ise: `GG.AA.YYYY SS:DD`
    - Hiç düzenlenmemişse: `—`
    """
    try:
        upd_by = str((record or {}).get("updated_by") or "").strip()
        upd_at = pd.to_datetime((record or {}).get("updated_at"), errors="coerce")
        crt_at = pd.to_datetime((record or {}).get("created_at"), errors="coerce")
        upd_txt = "" if pd.isna(upd_at) else upd_at.strftime("%d.%m.%Y %H:%M")
        if upd_by:
            return f"{upd_txt} · {upd_by}" if upd_txt else upd_by
        if upd_txt and not pd.isna(crt_at) and upd_at != crt_at:
            return upd_txt
        if upd_txt and pd.isna(crt_at):
            return upd_txt
        return "—"
    except Exception:
        return "—"


def enrich_display_with_audit(df_disp: pd.DataFrame) -> pd.DataFrame:
    """Görüntü çerçevesine 3 izlenebilirlik sütunu ekler (kopya üzerinde çalışır)."""
    if df_disp is None or getattr(df_disp, "empty", True):
        return df_disp
    out = df_disp.copy()
    if "created_by" in out.columns:
        out["Kaydı Giren"] = out["created_by"].map(format_created_display)
    else:
        out["Kaydı Giren"] = "—"
    if "created_at" in out.columns:
        out["Giriş Tarihi / Saati"] = out["created_at"].map(format_created_at_display)
    else:
        out["Giriş Tarihi / Saati"] = "—"
    out["Son Düzenleme"] = [
        format_last_edit_display(r.to_dict() if hasattr(r, "to_dict") else dict(r))
        for _, r in out.iterrows()
    ]
    return out


def build_major_display_rows(df_view: pd.DataFrame, now_dt) -> list:
    """Filtrelenmiş majör duruş çerçevesini tablo satırlarına çevirir.

    1. sekme tablosu ve Düzenle sekmesi aynı satır biçimini kullanır;
    sonunda 3 izlenebilirlik sütunu bulunur.
    """
    from services.major_downtime_service import resolve_effective_end

    rows: list = []
    if df_view is None or getattr(df_view, "empty", True):
        return rows
    for _, r in df_view.iterrows():
        rd = r.to_dict()
        s_ts = pd.to_datetime(rd["start_ts"])
        e_ts = resolve_effective_end(rd, now_dt=now_dt)
        hrs = float(rd.get("duration_hours", max(0.0, (e_ts - s_ts).total_seconds() / 3600.0)))
        m_val = rd.get("manual_lost_kwh")
        lost_mwh = float(rd.get("lost_mwh", (float(m_val) if pd.notna(m_val) else float(rd.get("computed_lost_kwh") or 0.0)) / 1000.0))
        ev_type = str(rd.get("event_type") or "Tam Duruş")
        p_lim = rd.get("power_limit_kw")
        if ev_type != "Tam Duruş":
            tip_txt = f"⚡ Güç Kısıtı ({float(p_lim):g} kW)" if (p_lim is not None and pd.notna(p_lim)) else "⚡ Güç Kısıtı"
        else:
            tip_txt = "🛑 Tam Duruş"
        rows.append(
            {
                "ID": int(rd["id"]),
                "Santral": rd["plant_id"],
                "Türbin": rd["turbine"],
                "Model": rd.get("turbine_model", "—"),
                "Tip": tip_txt,
                "Müdahale Türü": rd.get("action_type_clean") or rd.get("action_type") or "Komponent Değişimi",
                "Komponent": rd["component"],
                "Kategori": rd["category"],
                "Hasar / Açıklama": rd["damage_reason"],
                "Başlangıç": s_ts.strftime("%d.%m.%Y %H:%M"),
                "Bitiş": "🔴 Devam Ediyor (Güncel)" if int(rd.get("is_ongoing") or 0) else e_ts.strftime("%d.%m.%Y %H:%M"),
                "Süre (Saat)": round(hrs, 1),
                "Süre (Gün)": round(hrs / 24.0, 1),
                "Kayıp (MWh)": round(lost_mwh, 1),
                "Hesap Kaynağı": "Manuel Giriş" if pd.notna(m_val) else (rd.get("loss_source") or "—"),
                "Kaydı Giren": format_created_display(rd.get("created_by")),
                "Giriş Tarihi / Saati": format_created_at_display(rd.get("created_at")),
                "Son Düzenleme": format_last_edit_display(rd),
            }
        )
    return rows


def build_major_downtime_excel_bytes(df_disp: pd.DataFrame) -> bytes:
    """Filtrelenmiş tabloyu `.xlsx` baytına çevirir (yalnızca çağrıldığında üretir).

    openpyxl bellekte tutulur; çağrı bitince serbest kalır.
    """
    bio = io.BytesIO()
    frame = df_disp.copy() if df_disp is not None else pd.DataFrame()
    with pd.ExcelWriter(bio, engine="openpyxl") as writer:
        frame.to_excel(writer, index=False, sheet_name="Major Duruslar")
    bio.seek(0)
    return bio.getvalue()


def compute_major_kpi_stats(df_scope: pd.DataFrame, now_dt) -> Dict[str, Any]:
    """Filtrelenmiş kapsam için 5 KPI sayısını saf şekilde hesaplar (UI yok)."""
    from services.major_downtime_service import resolve_effective_end

    stats: Dict[str, Any] = {
        "n_stop": 0,
        "n_derate": 0,
        "n_ongoing": 0,
        "n_ongoing_stop": 0,
        "n_ongoing_derate": 0,
        "stop_hours": 0.0,
        "derate_hours": 0.0,
        "tot_mwh": 0.0,
    }
    if df_scope is None or getattr(df_scope, "empty", True):
        return stats
    n_stop = 0
    n_derate = 0
    n_ongoing_stop = 0
    n_ongoing_derate = 0
    stop_hours = 0.0
    derate_hours = 0.0
    tot_mwh = 0.0
    for _, r in df_scope.iterrows():
        rd = r.to_dict() if hasattr(r, "to_dict") else dict(r)
        ev_type = str(rd.get("event_type") or "Tam Duruş").strip()
        is_derate = (ev_type == "Güç Kısıtı (Derate)")
        try:
            is_open = int(rd.get("is_ongoing") or 0) == 1
        except (TypeError, ValueError):
            is_open = False
        try:
            s_ts = pd.to_datetime(rd.get("start_ts"))
        except Exception:
            s_ts = pd.NaT
        try:
            e_ts = resolve_effective_end(rd, now_dt=now_dt)
        except Exception:
            e_ts = s_ts
        try:
            hrs = max(0.0, (e_ts - s_ts).total_seconds() / 3600.0) if pd.notna(s_ts) and pd.notna(e_ts) else 0.0
        except Exception:
            hrs = 0.0
        if is_derate:
            n_derate += 1
            derate_hours += hrs
            if is_open:
                n_ongoing_derate += 1
        else:
            n_stop += 1
            stop_hours += hrs
            if is_open:
                n_ongoing_stop += 1
        try:
            m_val = rd.get("manual_lost_kwh")
            if m_val is not None and pd.notna(m_val):
                tot_mwh += float(m_val) / 1000.0
            elif rd.get("computed_lost_kwh") is not None and pd.notna(rd.get("computed_lost_kwh")):
                tot_mwh += float(rd.get("computed_lost_kwh") or 0.0) / 1000.0
            elif "lost_mwh" in rd and rd.get("lost_mwh") is not None and pd.notna(rd.get("lost_mwh")):
                tot_mwh += float(rd.get("lost_mwh") or 0.0)
        except (TypeError, ValueError):
            continue
    stats.update({
        "n_stop": int(n_stop),
        "n_derate": int(n_derate),
        "n_ongoing": int(n_ongoing_stop + n_ongoing_derate),
        "n_ongoing_stop": int(n_ongoing_stop),
        "n_ongoing_derate": int(n_ongoing_derate),
        "stop_hours": float(stop_hours),
        "derate_hours": float(derate_hours),
        "tot_mwh": float(tot_mwh),
    })
    return stats


def render_major_kpi_strip(df_scope: pd.DataFrame, now_dt) -> Dict[str, Any]:
    """Mevcut 5 `st.metric` kartını filtrelenmiş kapsamla çizer (PTF delta dahil)."""
    import streamlit as st

    stats = compute_major_kpi_stats(df_scope, now_dt)
    n_stop = stats["n_stop"]
    n_derate = stats["n_derate"]
    n_ongoing = stats["n_ongoing"]
    n_ongoing_stop = stats["n_ongoing_stop"]
    n_ongoing_derate = stats["n_ongoing_derate"]
    stop_hours = stats["stop_hours"]
    derate_hours = stats["derate_hours"]
    tot_mwh = stats["tot_mwh"]

    _ptf_delta = None
    try:
        from utils.role_manager import can_view_financial_ptf as _cv_kpi

        if bool(_cv_kpi()):
            from services.ptf_service import load_ptf_hourly as _lp_kpi
            from calculators.financial_loss import compute_event_ptf_loss_usd as _ce_kpi, format_usd as _fu_kpi

            _dfp = _lp_kpi()
            if _dfp is not None and not getattr(_dfp, "empty", True) and tot_mwh > 0 and df_scope is not None and not getattr(df_scope, "empty", True):
                try:
                    from services.major_downtime_service import resolve_effective_end as _ree_kpi

                    _tmp_k = df_scope.copy()
                    _tmp_k["_eff_end_kpi"] = _tmp_k.apply(lambda _r: _ree_kpi(_r.to_dict() if hasattr(_r, "to_dict") else dict(_r), now_dt=now_dt), axis=1)
                    _loss_col_k = None
                    for _cand_k in ["manual_lost_kwh", "computed_lost_kwh", "lost_mwh"]:
                        if _cand_k in getattr(_tmp_k, "columns", []):
                            _loss_col_k = _cand_k
                            break
                    if _loss_col_k:
                        if _loss_col_k in ("manual_lost_kwh", "computed_lost_kwh"):
                            _tmp_k["_mwh_kpi"] = __import__("pandas").to_numeric(_tmp_k[_loss_col_k], errors="coerce").fillna(0.0) / 1000.0
                        else:
                            _tmp_k["_mwh_kpi"] = __import__("pandas").to_numeric(_tmp_k[_loss_col_k], errors="coerce").fillna(0.0)
                        _ev_k = _ce_kpi(_tmp_k, _dfp, "_mwh_kpi", start_col="start_ts", end_col="_eff_end_kpi")
                        _usd_tot = float(__import__("pandas").to_numeric(_ev_k["PTF_Loss_USD"], errors="coerce").fillna(0.0).sum())
                        if _usd_tot > 0:
                            _ptf_delta = f"≈ {_fu_kpi(_usd_tot)} (PTF)"
                except Exception:
                    _ptf_delta = None
    except Exception:
        _ptf_delta = None

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("🛑 Majör Duruş", f"{n_stop}")
    k2.metric(
        "⚡ Majör Kısıtlama (Derate)",
        f"{n_derate}",
        delta=f"{derate_hours:,.1f} sa kısıtlı",
        delta_color="off",
    )
    k3.metric(
        "🔴 Devam Eden (Açık)",
        f"{n_ongoing}",
        delta=f"{n_ongoing_stop} duruş · {n_ongoing_derate} kısıtlama",
        delta_color="off",
    )
    k4.metric("⏱️ Majör Duruş Saati", f"{stop_hours:,.1f} sa")
    if _ptf_delta:
        k5.metric("📉 Toplam Kayıp Üretim", f"{tot_mwh:,.1f} MWh", delta=_ptf_delta, delta_color="off")
    else:
        k5.metric("📉 Toplam Kayıp Üretim", f"{tot_mwh:,.1f} MWh")
    return stats
