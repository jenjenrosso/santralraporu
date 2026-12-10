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
