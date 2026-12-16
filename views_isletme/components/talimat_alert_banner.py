# -*- coding: utf-8 -*-
"""
Etiketsiz YAT / Kısıntı Şüphesi Uyarı Bandı Bileşeni
====================================================
`views_isletme/7_Talimat_Girisleri.py` sayfasında KPI kartlarının altında
gösterilir. Mimari olarak `11_Salt_Ariza_Bakim.py::_render_substation_alerts`
ile paraleldir:
  - Fail-closed yetkili rüzgâr santralleri listesi üzerinden tarama yapar.
  - Talimat girildiğinde veya "YAT / Kısıntı Değil (Kapat)" tıklandığında kapanır.
  - "➕ Talimat Formuna Aktar" seçili aralığın ilk 1 saatlik dilimini yeni
    talimat formuna ön-doldurur.
  - Kapatılan uyarılar "🗂️ Kapatılan Uyarılar (↩️ Geri Al)" altından geri açılabilir.
"""
from __future__ import annotations

import datetime
import logging
import re
from typing import Callable, Optional, Sequence

import pandas as pd
import streamlit as st

logger = logging.getLogger(__name__)


def _norm_tr_slug(val: object) -> str:
    s = str(val or "").strip().lower()
    for a, b in (("ı", "i"), ("İ", "i"), ("ş", "s"), ("ğ", "g"), ("ü", "u"), ("ö", "o"), ("ç", "c")):
        s = s.replace(a, b)
    s = re.sub(r"^\d+\s*-\s*", "", s)
    s = re.sub(r"\b(wpp|hpp|hes|res)\b", "", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def resolve_authorized_wind_plant_ids(authorized_short_names: Optional[Sequence[str]]) -> list[str]:
    """Yetkili kısa santral adlarını (`Saros`, `Kıyıköy` vb.) `plant_registry` ID'lerine çevirir."""
    if not authorized_short_names:
        return []
    try:
        from config.plant_registry import list_plants

        all_wind = [
            str(p.get("id"))
            for p in (list_plants() or [])
            if p.get("id") and "hpp" not in str(p.get("id")).lower() and "hes" not in str(p.get("id")).lower()
        ]
    except Exception as exc:
        logger.error("YAT uyarı santral listesi okunamadı (fail-closed): %s", exc)
        return []

    auth_norms = {_norm_tr_slug(x) for x in authorized_short_names if str(x).strip()}
    if not auth_norms:
        return []

    matched = []
    for pid in all_wind:
        p_norm = _norm_tr_slug(pid)
        if any(a == p_norm or a in p_norm or p_norm in a for a in auth_norms):
            matched.append(pid)
    return matched


def _compute_hourly_prefill_window(
    start_dt: pd.Timestamp, end_dt: pd.Timestamp
) -> tuple[datetime.date, datetime.time, datetime.time, bool]:
    """
    Uyarı aralığından talimat formunun max 1 saat kuralına uygun ilk dilimi döndürür.
    Döner: (tarih, baslangic_saat, bitis_saat, kirpildi_mi)
    """
    s = pd.Timestamp(start_dt)
    e = pd.Timestamp(end_dt)
    b_slot = s.floor("1h")
    max_end = b_slot + pd.Timedelta(hours=1)
    was_clipped = e > max_end
    e_slot = min(e, max_end) if e > b_slot else max_end
    if e_slot <= b_slot:
        e_slot = max_end
    # 00:00:00 ertesi gün durumu formda Bitiş Saati = 00:00 olarak ifade edilir (edit_panel/ekleme mantığı)
    t_b = b_slot.time().replace(second=0, microsecond=0)
    t_e = e_slot.time().replace(second=0, microsecond=0)
    return b_slot.date(), t_b, t_e, bool(was_clipped)


def render_curtailment_alert_banner(
    authorized_short_names: Sequence[str],
    official_df: Optional[pd.DataFrame],
    normalize_plant_fn: Callable[[str], Optional[str]],
    is_technician: bool,
    tab_new_label: str,
) -> None:
    """Etiketsiz YAT / Kısıntı şüphesi uyarı bandını render eder."""
    _msg = st.session_state.pop("_yat_alert_prefill_msg", None)
    if _msg:
        st.info(_msg)

    auth_pids = resolve_authorized_wind_plant_ids(authorized_short_names)
    if not auth_pids:
        return

    try:
        from services.curtailment_alert_service import list_pending_curtailment_alerts

        pending_df, dismissed_df = list_pending_curtailment_alerts(
            authorized_plants=auth_pids,
            official_df=official_df,
        )
    except Exception as exc:
        logger.debug("YAT uyarı listesi alınamadı: %s", exc)
        return

    has_pending = pending_df is not None and not getattr(pending_df, "empty", True)
    has_dismissed = dismissed_df is not None and not getattr(dismissed_df, "empty", True)
    if not has_pending and not has_dismissed:
        return

    from repositories.curtailment_alert_repo import (
        dismiss_curtailment_alert,
        restore_curtailment_alert,
    )

    user_name = (
        st.session_state.get("username", "")
        or (st.session_state.get("user") or {}).get("username", "")
        or ""
    )

    def _safe_key(raw: str) -> str:
        return re.sub(r"[^A-Za-z0-9_]", "_", str(raw))[:80]

    if has_pending:
        st.warning(
            f"⚠️ **SCADA / Event Log, resmi talimat kaydı bulunmayan {len(pending_df)} olası YAT / kısıntı aralığı tespit etti.** "
            "Talimat girilince uyarı otomatik kapanır."
        )
        with st.expander(f"🔍 Etiketsiz YAT / Kısıntı Şüphesi — İnceleme Bekleyen {len(pending_df)} Aralık", expanded=False):
            st.caption(
                "ℹ️ **Kapsam Notu:** Nordex (Pelit/Balabanlı), Siemens (Balabanlı) ve Gamesa (Kıyıköy) SCADA verilerinde güç limiti etiketi "
                "bulunmadığından bu sahalarda yalnızca tam duruş YAT event'leri taranır; kısmi MW tavanları otomatik tespit edilemez."
            )
            for _, row in pending_df.iterrows():
                try:
                    s_ts = pd.to_datetime(row.get("start_dt"), errors="coerce")
                    e_ts = pd.to_datetime(row.get("end_dt"), errors="coerce")
                    plant_id = str(row.get("plant_id", ""))
                    akey = str(row.get("alert_key", ""))
                    dur_h = float(row.get("duration_hours") or 0.0)
                    src_type = str(row.get("source_type") or "")
                    note = str(row.get("note") or "")
                except Exception:
                    continue

                kk = _safe_key(akey or f"{plant_id}_{s_ts}")
                badge = f"`{src_type}`" if src_type else ""
                st.markdown(
                    f"**🏭 {plant_id}** · "
                    f"{s_ts.strftime('%d.%m.%Y %H:%M') if pd.notna(s_ts) else '—'} → "
                    f"{e_ts.strftime('%d.%m.%Y %H:%M') if pd.notna(e_ts) else '—'} · "
                    f"⏱️ {dur_h:.1f} saat"
                    + (f" · 📡 {badge}" if badge else "")
                    + (f" · 📝 {note}" if note else "")
                )

                b1, b2 = st.columns(2)
                with b1:
                    if st.button("➕ Talimat Formuna Aktar", key=f"curt_alert_pf_{kk}", width="stretch"):
                        short_p = normalize_plant_fn(plant_id)
                        if not short_p or short_p not in authorized_short_names:
                            st.error("⛔ Bu santral için form aktarımı yetkiniz bulunmuyor.")
                        elif pd.isna(s_ts) or pd.isna(e_ts):
                            st.error("❌ Uyarı zaman aralığı geçersiz.")
                        else:
                            d_val, t_b, t_e, clipped = _compute_hourly_prefill_window(s_ts, e_ts)
                            st.session_state["_val_santral"] = short_p
                            if not is_technician:
                                st.session_state["adm_santral_picker"] = short_p
                            st.session_state["_val_tarih"] = d_val
                            st.session_state["_val_b_saat"] = t_b
                            st.session_state["_val_e_saat"] = t_e
                            st.session_state["_val_tur"] = "YAT TALİMATI"
                            st.session_state["_val_aciklama"] = (
                                f"{src_type or 'SCADA/Event'} YAT şüphesinden aktarıldı "
                                f"({s_ts.strftime('%d.%m %H:%M')} → {e_ts.strftime('%d.%m %H:%M')})"
                            )
                            st.session_state["_form_ver"] = int(st.session_state.get("_form_ver", 0)) + 1
                            st.session_state["talimat_active_tab"] = tab_new_label
                            if clipped:
                                st.session_state["_yat_alert_prefill_msg"] = (
                                    f"ℹ️ **{short_p}** için ilk 1 saatlik dilim (`{t_b.strftime('%H:%M')}–{t_e.strftime('%H:%M')}`) "
                                    f"forma aktarıldı; kalan saatleri kaydettikten sonra **+1 Saat Kopyala** ile tamamlayabilirsiniz."
                                )
                            else:
                                st.session_state["_yat_alert_prefill_msg"] = (
                                    f"ℹ️ **{short_p}** (`{t_b.strftime('%H:%M')}–{t_e.strftime('%H:%M')}`) bilgileri yeni talimat formuna aktarıldı."
                                )
                            st.rerun()
                with b2:
                    if st.button("✖️ YAT / Kısıntı Değil (Kapat)", key=f"curt_alert_dis_{kk}", width="stretch"):
                        try:
                            dismiss_curtailment_alert(
                                plant_id=plant_id,
                                start_ts=s_ts.strftime("%Y-%m-%d %H:%M:%S"),
                                end_ts=e_ts.strftime("%Y-%m-%d %H:%M:%S"),
                                source_type=src_type,
                                dismissed_by=user_name,
                                reason="YAT / kısıntı değil (İşletme)",
                            )
                        except Exception as exc_dis:
                            logger.error("YAT uyarısı kapatılamadı (%s): %s", akey, exc_dis)
                            st.error(f"❌ Uyarı kapatılamadı: {exc_dis}")
                            st.rerun()
                        st.rerun()
                st.divider()

    if has_dismissed:
        with st.expander(f"🗂️ Kapatılan Uyarılar ({len(dismissed_df)})", expanded=False):
            for _, drow in dismissed_df.iterrows():
                try:
                    dk = str(drow.get("alert_key", ""))
                    dp = str(drow.get("plant_id", ""))
                    ds = pd.to_datetime(drow.get("start_ts"), errors="coerce")
                    de = pd.to_datetime(drow.get("end_ts"), errors="coerce")
                    dsrc = str(drow.get("source_type") or "")
                except Exception:
                    continue
                kk2 = _safe_key(dk or f"{dp}_{ds}")
                c_txt, c_btn = st.columns([3.2, 1.0])
                with c_txt:
                    st.caption(
                        f"🏭 {dp} · "
                        f"{ds.strftime('%d.%m.%Y %H:%M') if pd.notna(ds) else '—'} → "
                        f"{de.strftime('%d.%m.%Y %H:%M') if pd.notna(de) else '—'}"
                        + (f" · {dsrc}" if dsrc else "")
                    )
                with c_btn:
                    if st.button("↩️ Geri Al", key=f"curt_alert_undo_{kk2}"):
                        try:
                            restore_curtailment_alert(dk)
                        except Exception as exc_rst:
                            logger.error("YAT uyarısı geri alınamadı (%s): %s", dk, exc_rst)
                            st.error(f"❌ Geri alma başarısız: {exc_rst}")
                            st.rerun()
                        st.rerun()
