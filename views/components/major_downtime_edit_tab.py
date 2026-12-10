"""
Majör Duruş Düzenle & Yönet sekmesi (3. sekme).

Salt-okunur tablo + tek-satır seçim + kontrollü düzenleme formu.
Hesaplanan alanlar (üretim kaybı/MWh) formda YOKTUR; yalnızca kullanıcı
alanları düzenlenir. Kayıp yeniden hesabı akıllıdır: yalnızca kaybı
etkileyen alan değiştiyse SCADA okunur, yoksa mevcut değer korunur.
"""
from __future__ import annotations

import datetime
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import streamlit as st

from repositories.major_downtime_repo import (
    delete_major_downtime,
    get_major_downtime,
    list_major_downtimes,
    upsert_major_downtime,
)
from services.major_downtime_service import (
    MAJOR_ACTION_TYPES,
    MAJOR_CATEGORIES,
    MAJOR_COMPONENTS,
    MAJOR_EVENT_TYPES,
    compute_major_downtime_loss,
    resolve_effective_end,
)
from views.components.major_downtime_export import build_major_display_rows


def _as_ts(value: Any) -> Optional[pd.Timestamp]:
    try:
        ts = pd.to_datetime(value, errors="coerce")
        return None if pd.isna(ts) else ts
    except Exception:
        return None


def _as_float_or_none(value: Any) -> Optional[float]:
    try:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return None
        s = str(value).strip()
        if s == "" or s.lower() == "none":
            return None
        return float(s)
    except (TypeError, ValueError):
        return None


def needs_loss_recalc(old_rec: Dict[str, Any], new_vals: Dict[str, Any]) -> bool:
    """Kaybı etkileyen alan değiştiyse True (saf fonksiyon, test edilebilir).

    Tetikleyiciler: plant_id, turbine, event_type (kayıt tipi), power_limit_kw,
    is_ongoing, start_ts, end_ts. İkisi de devam ediyorsa bitiş (sürekli
    kayan 'şimdi') karşılaştırılmaz; yalnızca açıklama/komponent/müdahale/
    kategori/not değişimi False döndürür (gereksiz SCADA okuma yok).
    """
    old = old_rec or {}
    new = new_vals or {}
    if str(old.get("plant_id") or "").strip() != str(new.get("plant_id") or "").strip():
        return True
    if str(old.get("turbine") or "").strip() != str(new.get("turbine") or "").strip():
        return True
    if str(old.get("event_type") or "Tam Duruş").strip() != str(new.get("event_type") or "Tam Duruş").strip():
        return True
    if _as_float_or_none(old.get("power_limit_kw")) != _as_float_or_none(new.get("power_limit_kw")):
        return True
    try:
        old_ong = bool(int(old.get("is_ongoing") or 0))
    except (TypeError, ValueError):
        old_ong = False
    try:
        new_ong = bool(int(new.get("is_ongoing") or 0))
    except (TypeError, ValueError):
        new_ong = False
    if old_ong != new_ong:
        return True
    if _as_ts(old.get("start_ts")) != _as_ts(new.get("start_ts")):
        return True
    if old_ong and new_ong:
        return False
    return _as_ts(old.get("end_ts")) != _as_ts(new.get("end_ts"))


def resolve_end_from_inputs(
    end_date: Any,
    end_time: Any,
    now_dt: Any,
) -> Tuple[bool, pd.Timestamp, Optional[str]]:
    """Bitiş tarihi girdisinden devam-durumu + efektif bitiş + DB değeri türetir.

    - `end_date is None` ise: devam ediyor demektir → `(True, floor(now),
      None)`; DB `end_ts = None`, `status = "Aktif"`.
    - `end_date` doluysa: `(False, combine(end_date, end_time or 00:00),
      "%Y-%m-%d %H:%M:%S")`; `status = "Tamamlandı"`.
    Saf fonksiyondur (test edilebilir); takvim widget'ları aynen korunur.
    """
    import datetime as _dt

    _now = pd.to_datetime(now_dt, errors="coerce")
    if pd.isna(_now):
        _now = pd.Timestamp.now()
    if end_date is None:
        return True, pd.Timestamp(_now).floor("min"), None
    try:
        _t = end_time if end_time is not None else _dt.time(0, 0)
        _eff = pd.Timestamp(_dt.datetime.combine(
            pd.to_datetime(end_date).date(), _t,
        ))
    except Exception:
        return True, pd.Timestamp(_now).floor("min"), None
    return False, _eff, _eff.strftime("%Y-%m-%d %H:%M:%S")


def _clear_date_key(k: str, _session=None) -> None:
    """Tarih anahtarını boşaltır (✖️ Temizle butonu geri-çağrısı; kayıt Devam Ediyor'a döner).

    `_session` yalnızca testler içindir; üretimde `st.session_state` kullanılır.
    """
    store = _session if _session is not None else st.session_state
    store[str(k)] = None


def _natural_turb_key(s: str):
    import re
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", str(s))]


def _edit_plant_turbines(plant_id: str) -> List[str]:
    """Düzenleme formu için türbin listesi (günlük özet öncelikli, WTG yedeği)."""
    try:
        import os
        from config.data_paths import oku_daily

        dp = str(oku_daily(plant_id))
        if os.path.exists(dp):
            df_d = pd.read_parquet(dp, columns=["Turbine"])
            turbs = [str(x).strip() for x in df_d["Turbine"].dropna().unique().tolist() if str(x).strip()]
            if turbs:
                return sorted(turbs, key=_natural_turb_key)
    except Exception:
        pass
    return [f"WTG{i:02d}" for i in range(1, 30)]


def render_major_edit_tab(
    all_plants: List[str],
    default_plant: str,
    curr_user: str,
    now_dt: datetime.datetime,
) -> None:
    st.markdown(
        "✏️ Düzenlenecek kaydı tablodan seçin; **yalnızca kullanıcı alanları** değişir. "
        "Üretim kaybı (MWh) uygulamanın hesapladığı değerdir ve formda yer almaz."
    )

    # ---------- Üst filtreler ----------
    f1, f2, f3, f4 = st.columns([1.4, 1.2, 1.2, 1.0])
    with f1:
        f_plants = ["Tümü"] + list(all_plants or [])
        f_plant = st.selectbox(
            "Santral (Saha)",
            f_plants,
            index=f_plants.index(default_plant) if default_plant in f_plants else 0,
            key="md_edit_f_plant",
        )
    _turb_pool = _edit_plant_turbines(f_plant) if f_plant != "Tümü" else []
    with f2:
        _turb_opts = ["Tümü"] + _turb_pool
        f_turb = st.selectbox("Ekipman (Türbin)", _turb_opts, index=0, key="md_edit_f_turb")
    with f3:
        f_comp = st.text_input("Komponent içerir", value="", placeholder="örn: Gearbox", key="md_edit_f_comp")
    with f4:
        f_status = st.selectbox("Durum", ["Tümü", "Devam Eden", "Tamamlandı"], index=0, key="md_edit_f_status")

    df_raw = list_major_downtimes(
        plant_id=None if f_plant == "Tümü" else f_plant,
        include_archived=False,
    )
    if not df_raw.empty:
        if f_turb != "Tümü":
            df_raw = df_raw[df_raw["turbine"].astype(str) == f_turb]
        if f_comp.strip():
            df_raw = df_raw[df_raw["component"].astype(str).str.contains(f_comp.strip(), case=False, na=False)]
        if f_status != "Tümü":
            want_open = 1 if f_status == "Devam Eden" else 0
            df_raw = df_raw[pd.to_numeric(df_raw["is_ongoing"], errors="coerce").fillna(0).astype(int) == want_open]

    _years = sorted(
        {pd.to_datetime(v, errors="coerce").year for v in (df_raw["start_ts"].tolist() if (not df_raw.empty and "start_ts" in df_raw.columns) else []) if pd.notna(pd.to_datetime(v, errors="coerce"))},
        reverse=True,
    )
    f_year = st.selectbox(
        "Yıl", ["Tümü"] + [str(y) for y in _years], index=0, key="md_edit_f_year",
        help="Başlangıç tarihinin yılına göre filtreler.",
    )
    if f_year != "Tümü" and not df_raw.empty:
        df_raw = df_raw[pd.to_datetime(df_raw["start_ts"], errors="coerce").dt.year == int(f_year)]

    if df_raw.empty:
        st.info("Seçili kriterlere uygun majör duruş kaydı bulunmuyor.")
        return

    disp_rows = build_major_display_rows(df_raw, now_dt)
    df_disp = pd.DataFrame(disp_rows)
    st.dataframe(
        df_disp,
        on_select="rerun",
        selection_mode="single-row",
        hide_index=True,
        width="stretch",
        key="md_edit_table",
    )

    sel_state = st.session_state.get("md_edit_table", {}) or {}
    sel_rows = ((sel_state.get("selection") or {}).get("rows")) or []
    if not sel_rows:
        st.caption("👆 Düzenlemek için tablodan tek satır seçin.")
        return
    try:
        rec_id = int(df_disp.iloc[int(sel_rows[0])]["ID"])
    except Exception:
        st.warning("Seçim okunamadı; tabloyu yeniden seçin.")
        return

    rec = get_major_downtime(rec_id)
    if not rec:
        st.warning(f"Kayıt #{rec_id} bulunamadı (silinmiş olabilir).")
        return

    # ---------- Salt-okunur özet şeridi ----------
    _drow = next((r for r in disp_rows if r.get("ID") == rec_id), None) or {}
    s1, s2, s3, s4 = st.columns(4)
    s1.metric("🆔 Kayıt ID", f"#{rec_id}")
    s2.metric("⏱️ Süre", f"{_drow.get('Süre (Saat)', '—')} sa ({_drow.get('Süre (Gün)', '—')} gün)")
    s3.metric("📉 Hesaplanan Kayıp", f"{_drow.get('Kayıp (MWh)', '—')} MWh")
    s4.metric("🧮 Hesap Kaynağı", str(_drow.get("Hesap Kaynağı", "—")))

    # ---------- Kontrollü düzenleme formu ----------
    _K = f"_{rec_id}"
    e_plants = list(all_plants or [])
    e_plant = st.selectbox(
        "Santral*",
        e_plants,
        index=e_plants.index(rec["plant_id"]) if rec["plant_id"] in e_plants else 0,
        key=f"md_edit_plant{_K}",
    )
    e_turbs = _edit_plant_turbines(e_plant)
    if rec["turbine"] not in e_turbs:
        e_turbs = [rec["turbine"]] + e_turbs
    e_turbine = st.selectbox(
        "Türbin*",
        e_turbs,
        index=e_turbs.index(rec["turbine"]) if rec["turbine"] in e_turbs else 0,
        key=f"md_edit_turbine{_K}_{e_plant}",
    )

    ec1, ec2, ec3, ec4 = st.columns([1.3, 1.1, 1.0, 1.1])
    with ec1:
        _raw_comp = str(rec.get("component") or "").strip()
        if _raw_comp in MAJOR_COMPONENTS:
            _comp_def, _custom_def = _raw_comp, ""
        elif _raw_comp:
            _comp_def = "Diğer Majör Komponent"
            _custom_def = _raw_comp.split(":", 1)[1].strip() if _raw_comp.startswith("Diğer Majör Komponent:") else _raw_comp
        else:
            _comp_def, _custom_def = MAJOR_COMPONENTS[0], ""
        e_comp = st.selectbox(
            "Majör Komponent*", MAJOR_COMPONENTS,
            index=MAJOR_COMPONENTS.index(_comp_def), key=f"md_edit_comp{_K}",
        )
    with ec2:
        _act = rec.get("action_type") or "Komponent Değişimi"
        if _act not in MAJOR_ACTION_TYPES:
            _act = MAJOR_ACTION_TYPES[0]
        e_action = st.selectbox(
            "Müdahale Türü*", MAJOR_ACTION_TYPES,
            index=MAJOR_ACTION_TYPES.index(_act), key=f"md_edit_atype{_K}",
        )
    with ec3:
        _cat = rec.get("category") if rec.get("category") in MAJOR_CATEGORIES else MAJOR_CATEGORIES[0]
        e_cat = st.selectbox(
            "Raporlama Kategorisi*", MAJOR_CATEGORIES,
            index=MAJOR_CATEGORIES.index(_cat), key=f"md_edit_cat{_K}",
        )
    with ec4:
        _et = rec.get("event_type") or "Tam Duruş"
        if _et not in MAJOR_EVENT_TYPES:
            _et = MAJOR_EVENT_TYPES[0]
        e_etype = st.selectbox(
            "Kayıt Tipi*", MAJOR_EVENT_TYPES,
            index=MAJOR_EVENT_TYPES.index(_et), key=f"md_edit_etype{_K}",
        )

    e_custom_desc = ""
    if e_comp == "Diğer Majör Komponent":
        e_custom_desc = st.text_input(
            "Diğer Majör Komponent Açıklaması*",
            value=_custom_def,
            placeholder="Örn: Hidrolik güç ünitesi, slip ring, soğutma pompası vb.",
            key=f"md_edit_custom{_K}",
        )

    e_derate = e_etype != "Tam Duruş"
    e_plimit = None
    if e_derate:
        try:
            _lim_def = float(rec.get("power_limit_kw")) if rec.get("power_limit_kw") is not None and pd.notna(rec.get("power_limit_kw")) else 2750.0
        except (TypeError, ValueError):
            _lim_def = 2750.0
        e_plimit = st.number_input(
            "⚡ Güç Kısıtı Limiti (kW)*",
            min_value=0.0, max_value=15000.0, value=_lim_def, step=50.0,
            key=f"md_edit_plimit{_K}",
        )

    _def_start = pd.to_datetime(rec.get("start_ts"), errors="coerce")
    if pd.isna(_def_start):
        _def_start = pd.Timestamp(now_dt) - pd.Timedelta(days=3)
    _def_end_raw = pd.to_datetime(rec.get("end_ts"), errors="coerce")
    _def_end = _def_end_raw if pd.notna(_def_end_raw) else pd.Timestamp(now_dt)
    _rec_ongoing = bool(int(rec.get("is_ongoing") or 0)) or not str(rec.get("end_ts") or "").strip()
    _def_end_date = None if _rec_ongoing else _def_end.date()
    _def_end_time = _def_end.time().replace(second=0, microsecond=0)
    _edate_key = f"md_edit_edate{_K}"
    if _edate_key not in st.session_state:
        st.session_state[_edate_key] = _def_end_date
    d1, d2 = st.columns(2)
    with d1:
        e_sdate = st.date_input("Başlangıç Tarihi*", value=_def_start.date(), format="DD.MM.YYYY", key=f"md_edit_sdate{_K}")
        e_stime = st.time_input("Başlangıç Saati*", value=_def_start.time().replace(second=0, microsecond=0), key=f"md_edit_stime{_K}")
    with d2:
        _ed_col, _clr_col = st.columns([4, 1], vertical_alignment="bottom")
        with _ed_col:
            e_edate = st.date_input("Bitiş Tarihi (Boş = Devam Ediyor)", value=None, format="DD.MM.YYYY", key=_edate_key)
        with _clr_col:
            st.button(
                "✖️ Temizle",
                key=f"md_edit_cleardate{_K}",
                disabled=(st.session_state.get(_edate_key) is None),
                on_click=_clear_date_key,
                args=(_edate_key,),
                width="stretch",
                help="Bitiş tarihini temizler; kayıt 'Devam Ediyor' durumuna geçer.",
            )
        e_etime = st.time_input("Bitiş Saati", value=_def_end_time, disabled=e_edate is None, key=f"md_edit_etime{_K}")
        if e_edate is None:
            st.caption("Bitiş tarihi boş bırakıldığında kayıt tabloda **🔴 Devam Ediyor (Güncel)** olarak görünür.")

    e_reason = st.text_input(
        "Hasar / Duruş Nedeni*",
        value=str(rec.get("damage_reason") or ""),
        key=f"md_edit_reason{_K}",
    )
    e_notes = st.text_area(
        "Operasyon Notları (Opsiyonel)",
        value=str(rec.get("notes") or ""),
        height=80,
        key=f"md_edit_notes{_K}",
    )

    e_start_ts = pd.Timestamp(datetime.datetime.combine(e_sdate, e_stime))
    e_ongoing, e_end_ts, e_db_end = resolve_end_from_inputs(e_edate, e_etime, now_dt)

    if st.button("💾 Değişiklikleri Kaydet", type="primary", width="stretch", key=f"md_edit_save{_K}"):
        if e_end_ts <= e_start_ts:
            st.error("Bitiş zamanı başlangıçtan sonra olmalıdır.")
        elif e_comp == "Diğer Majör Komponent" and not e_custom_desc.strip():
            st.error("Lütfen 'Diğer Majör Komponent' için komponent açıklamasını giriniz.")
        elif not e_reason.strip():
            st.error("Lütfen hasar / duruş nedenini giriniz.")
        else:
            final_comp = f"Diğer Majör Komponent: {e_custom_desc.strip()}" if e_comp == "Diğer Majör Komponent" else e_comp
            new_vals = {
                "plant_id": e_plant,
                "turbine": e_turbine,
                "event_type": e_etype,
                "power_limit_kw": float(e_plimit) if e_derate else None,
                "is_ongoing": e_ongoing,
                "start_ts": e_start_ts,
                "end_ts": None if e_ongoing else e_end_ts,
            }
            old_manual = rec.get("manual_lost_kwh")
            old_manual = None if (old_manual is None or (isinstance(old_manual, float) and pd.isna(old_manual))) else float(old_manual)
            _recalc_needed = needs_loss_recalc(rec, new_vals)
            overlay_slot = st.empty()
            try:
                if _recalc_needed:
                    from views.components.upload_overlay import render_upload_overlay as _ruo_edit

                    _ruo_edit(
                        overlay_slot,
                        "⏳ Üretim Kaybı Hesaplanıyor...",
                        f"#{rec_id} ({e_plant} / {e_turbine}) — SCADA → Komşu → Open-Meteo → Arşiv 4 kademeli motor çalışıyor...",
                    )
                    calc = compute_major_downtime_loss(
                        e_plant, e_turbine, e_start_ts, e_end_ts,
                        power_limit_kw=float(e_plimit) if e_derate else None,
                        allow_remote_fetch=True,
                    )
                    new_computed = float(calc["lost_kwh"])
                    new_source = "Manuel Giriş" if old_manual is not None else str(calc["source"])
                    _cov = calc.get("coverage_pct")
                else:
                    from views.components.upload_overlay import render_upload_overlay as _ruo_edit2

                    _ruo_edit2(
                        overlay_slot,
                        "⏳ Kayıt Güncelleniyor...",
                        "Yalnızca açıklama alanları değişti; mevcut hesaplanan değer korunuyor.",
                    )
                    new_computed = float(rec.get("computed_lost_kwh") or 0.0)
                    new_source = str(rec.get("loss_source") or ("Manuel Giriş" if old_manual is not None else ""))
                    _cov = None
                saved_id = upsert_major_downtime(
                {
                    "id": rec_id,
                    "plant_id": e_plant,
                    "turbine": e_turbine,
                    "component": final_comp,
                    "category": e_cat,
                    "event_type": e_etype,
                    "action_type": e_action,
                    "power_limit_kw": float(e_plimit) if e_derate else None,
                    "damage_reason": e_reason.strip(),
                    "start_ts": e_start_ts.strftime("%Y-%m-%d %H:%M:%S"),
                    "end_ts": e_db_end,
                    "is_ongoing": e_ongoing,
                    "manual_lost_kwh": old_manual,
                    "computed_lost_kwh": new_computed,
                    "loss_source": new_source,
                    "notes": e_notes.strip(),
                    "status": "Aktif" if e_ongoing else "Tamamlandı",
                    "updated_by": str(curr_user),
                }
                )
                st.session_state.pop("df_event", None)
                st.session_state.pop(_edate_key, None)
                try:
                    from audit_logger import log_activity
                    log_activity(
                        modul="Santral İşletme & Operasyon",
                        menu="Majör Komponent Duruş Listesi",
                        sekme="Kayıt Düzenleme",
                        islem_tipi="✏️ Güncelleme",
                        detay=f"Majör duruş #{saved_id} düzenlendi: {e_turbine} / {final_comp} — {e_reason.strip()}",
                        saha=e_plant,
                        etkilenen_alan=f"Majör Duruş ({e_turbine})",
                    )
                except Exception:
                    pass
                _cov_txt = f", Kapsama %{_cov:.0f}" if _cov is not None else ""
                _hrs = max(0.0, (e_end_ts - e_start_ts).total_seconds() / 3600.0)
                from views.components.upload_overlay import set_action_result_modal as _set_modal

                _set_modal(
                "_major_modal_result",
                "success",
                f"Kayıt #{saved_id} Başarıyla Güncellendi",
                detail=(
                    f"**Santral / Türbin:** {e_plant} / {e_turbine}\n\n"
                    f"**Durum / Tarih:** {'🔴 Devam Ediyor' if e_ongoing else 'Tamamlandı'} "
                    f"({e_start_ts:%d.%m.%Y %H:%M} → {'Güncel' if e_ongoing else e_end_ts.strftime('%d.%m.%Y %H:%M')})\n\n"
                    f"**Süre:** {_hrs:,.1f} saat\n\n"
                    f"**Hesaplanan Kayıp:** {new_computed/1000.0:,.1f} MWh "
                    f"(`{new_source}`{_cov_txt})"
                ),
                )
            except Exception as ex:
                from views.components.upload_overlay import set_action_result_modal as _set_modal_err

                _set_modal_err(
                    "_major_modal_result",
                    "error",
                    f"Kayıt #{rec_id} Güncellenemedi",
                    detail=f"Hata detayı: `{ex}`",
                )
            finally:
                overlay_slot.empty()
            st.rerun()

    # ---------- Seçili satır aksiyonları ----------
    st.markdown("#### ⚙️ Seçili Kayıt Aksiyonları")
    ac1, ac2 = st.columns(2)
    with ac1:
        if st.button("🔄 Kayıp MWh'yi Güncel Rüzgara Göre Yenile", width="stretch", key=f"md_edit_recalc{_K}"):
            from views.components.upload_overlay import (
                render_upload_overlay as _ruo_recalc,
                set_action_result_modal as _set_modal_recalc,
            )

            _ov = st.empty()
            try:
                _ruo_recalc(
                    _ov,
                    "⏳ Üretim Kaybı Hesaplanıyor...",
                    f"#{rec_id} — güncel rüzgarla yeniden hesaplama (SCADA → Komşu → Open-Meteo → Arşiv)...",
                )
                fresh = get_major_downtime(rec_id)
                if not fresh:
                    raise ValueError(f"Kayıt #{rec_id} bulunamadı.")
                _s = pd.to_datetime(fresh["start_ts"])
                _e = resolve_effective_end(fresh, now_dt=datetime.datetime.now())
                _is_der = str(fresh.get("event_type") or "Tam Duruş").strip() != "Tam Duruş"
                _lim = fresh.get("power_limit_kw") if _is_der else None
                try:
                    _lim = float(_lim) if (_lim is not None and pd.notna(_lim)) else None
                except (TypeError, ValueError):
                    _lim = None
                _calc = compute_major_downtime_loss(
                    fresh["plant_id"], fresh["turbine"], _s, _e,
                    power_limit_kw=_lim, allow_remote_fetch=True,
                )
                fresh["computed_lost_kwh"] = float(_calc["lost_kwh"])
                if fresh.get("manual_lost_kwh") is None or (isinstance(fresh.get("manual_lost_kwh"), float) and pd.isna(fresh.get("manual_lost_kwh"))):
                    fresh["loss_source"] = str(_calc["source"])
                # Sistem yenilemesi: insan düzenleme izi korunur.
                upsert_major_downtime(fresh, preserve_audit=True)
                st.session_state.pop("df_event", None)
                _set_modal_recalc(
                    "_major_modal_result",
                    "success",
                    f"Kayıt #{rec_id} Yenilendi",
                    detail=(
                        f"**Hesaplanan Kayıp:** {_calc['lost_kwh']/1000.0:,.1f} MWh "
                        f"(`{_calc['source']}`)"
                    ),
                )
            except Exception as ex:
                from views.components.upload_overlay import set_action_result_modal as _set_modal_recalc_err

                _set_modal_recalc_err(
                    "_major_modal_result",
                    "error",
                    f"Kayıt #{rec_id} Yenilenemedi",
                    detail=f"Hata detayı: `{ex}`",
                )
            finally:
                _ov.empty()
            st.rerun()
    with ac2:
        _confirm = st.checkbox(
            "Kaydın silineceğini onaylıyorum",
            value=False,
            key=f"md_edit_del_confirm{_K}",
        )
        if st.button("🗑️ Kaydı Sil (Orijinal Eventler Geri Gelir)", type="primary", width="stretch", disabled=not _confirm, key=f"md_edit_del{_K}"):
            if delete_major_downtime(rec_id):
                st.session_state.pop("df_event", None)
                st.session_state.pop("md_edit_table", None)
                st.success(f"Kayıt #{rec_id} silindi; bu aralıktaki ham event loglar tekrar aktif hale getirildi.")
                st.rerun()

    # ---------- Toplu işlemler ----------
    with st.expander("🔧 Toplu İşlemler", expanded=False):
        if st.button(
            "🔄 4 Kademeli Kayıp Motoru ile Toplu Yenile (SCADA → Komşu → Open-Meteo → Arşiv)",
            width="stretch",
            key="md_edit_btn_bulk_refresh",
            help="Manuel girilmiş kayıtlara dokunmaz; Open-Meteo, Komşu, Hibrit, Rüzgar Verisi Yok, %95 altı kapsamlı veya Devam Eden kayıtları 4 kademeli motorla yeniden hesaplar.",
        ):
            from services.major_downtime_service import refresh_major_downtimes_for_plant
            from views.components.upload_overlay import (
                render_upload_overlay as _ruo_bulk,
                set_action_result_modal as _set_modal_bulk,
            )

            _ovb = st.empty()
            try:
                _ruo_bulk(
                    _ovb,
                    "⏳ Üretim Kaybı Hesaplanıyor...",
                    "4 kademeli motor çalışıyor: SCADA → Komşu → Open-Meteo → ERA5 arşiv tamamlaması...",
                )
                res_ref = refresh_major_downtimes_for_plant(plant_id=None, force_all=True, allow_remote_fetch=True)
                st.session_state.pop("df_event", None)
                _set_modal_bulk(
                    "_major_modal_result",
                    "success",
                    "Toplu Yenileme Tamamlandı",
                    detail=(
                        f"**Taranan kayıt:** {res_ref['checked']}\n\n"
                        f"**Güncellenen kayıt:** {res_ref['updated']}\n\n"
                        f"**Gerçek SCADA'ya yükseltilen:** {res_ref['upgraded_to_scada']}"
                    ),
                )
            except Exception as ex:
                from views.components.upload_overlay import set_action_result_modal as _set_modal_bulk_err

                _set_modal_bulk_err(
                    "_major_modal_result",
                    "error",
                    "Toplu Yenileme Başarısız",
                    detail=f"Hata detayı: `{ex}`",
                )
            finally:
                _ovb.empty()
            st.rerun()
