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


def can_delete_major_downtime(username=None) -> bool:
    """Majör duruş silme yetkisi: yalnızca owner (`mskaraoglu`).

    SSOT: `utils.role_manager.is_owner_user` (kullanıcı adı hardcode edilmez).
    """
    try:
        from utils.role_manager import is_owner_user

        return bool(is_owner_user(username))
    except Exception:
        return False


_INLINE_LOCKED_COLS = [
    "ID", "Santral", "Türbin", "Durum", "Süre (Saat)", "Kayıp (MWh)", "Hesap Kaynağı",
]


def build_inline_edit_df(records, now_dt):
    """Seçili kayıtları DB'den taze okunmuş halleriyle düzenlenebilir tabloya çevirir.

    Döner: (edit_df, meta). `meta["locked"]` kilitli sütunlar; `*_options`
    listeleri mevcut özel değerleri koruyacak şekilde genişletilmiştir.
    Kayıp/MWh hesap alanları tabloya girmez.
    """
    comp_options = list(MAJOR_COMPONENTS)
    action_options = list(MAJOR_ACTION_TYPES)
    cat_options = list(MAJOR_CATEGORIES)
    rows = []
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        ongoing = bool(int(rec.get("is_ongoing") or 0)) or not str(rec.get("end_ts") or "").strip()
        start = pd.to_datetime(rec.get("start_ts"), errors="coerce")
        end_raw = pd.to_datetime(rec.get("end_ts"), errors="coerce")
        end = None if (ongoing or pd.isna(end_raw)) else end_raw
        comp_raw = str(rec.get("component") or "").strip() or MAJOR_COMPONENTS[0]
        if comp_raw not in comp_options:
            comp_options.append(comp_raw)
        act = str(rec.get("action_type") or "Komponent Değişimi").strip() or "Komponent Değişimi"
        if act not in action_options:
            action_options.append(act)
        cat = str(rec.get("category") or MAJOR_CATEGORIES[0]).strip() or MAJOR_CATEGORIES[0]
        if cat not in cat_options:
            cat_options.append(cat)
        etype = str(rec.get("event_type") or "Tam Duruş").strip() or "Tam Duruş"
        lim = _as_float_or_none(rec.get("power_limit_kw"))
        man = _as_float_or_none(rec.get("manual_lost_kwh"))
        try:
            comp_mwh = float(rec.get("computed_lost_kwh") or 0.0)
        except (TypeError, ValueError):
            comp_mwh = 0.0
        loss_src = str(rec.get("loss_source") or ("Manuel Giriş" if man is not None else "") or "").strip() or "—"
        if pd.notna(start) and (ongoing or pd.notna(end)):
            _end_eff = pd.Timestamp(now_dt).floor("min") if ongoing else end
            _hrs = max(0.0, (_end_eff - start).total_seconds() / 3600.0)
        else:
            _hrs = None
        rows.append({
            "ID": int(rec.get("id")),
            "Santral": str(rec.get("plant_id") or ""),
            "Türbin": str(rec.get("turbine") or ""),
            "Durum": "🔴 Devam Ediyor" if ongoing else "Tamamlandı",
            "Süre (Saat)": round(_hrs, 1) if _hrs is not None else None,
            "Kayıp (MWh)": round((man if man is not None else comp_mwh) / 1000.0, 1),
            "Hesap Kaynağı": loss_src,
            "Başlangıç": start if pd.notna(start) else pd.NaT,
            "Bitiş (Boş=Devam)": end if end is not None else pd.NaT,
            "Majör Komponent": comp_raw,
            "Müdahale Türü": act,
            "Raporlama Kategorisi": cat,
            "Kayıt Tipi": etype if etype in MAJOR_EVENT_TYPES else "Tam Duruş",
            "Güç Limiti (kW)": lim,
            "Hasar / Duruş Nedeni": str(rec.get("damage_reason") or ""),
            "Operasyon Notları": str(rec.get("notes") or ""),
        })
    df = pd.DataFrame(rows, columns=[
        "ID", "Santral", "Türbin", "Durum", "Süre (Saat)", "Kayıp (MWh)", "Hesap Kaynağı",
        "Başlangıç", "Bitiş (Boş=Devam)", "Majör Komponent", "Müdahale Türü",
        "Raporlama Kategorisi", "Kayıt Tipi", "Güç Limiti (kW)",
        "Hasar / Duruş Nedeni", "Operasyon Notları",
    ])
    meta = {
        "locked": list(_INLINE_LOCKED_COLS),
        "comp_options": comp_options,
        "action_options": action_options,
        "cat_options": cat_options,
        "etype_options": list(MAJOR_EVENT_TYPES),
    }
    return df, meta


def extract_inline_edit_changes(orig_by_id, edited_df, now_dt):
    """Satır diff + validasyon (saf fonksiyon; DB/IO yok).

    Döner: (changes, errors). `changes` girdileri:
    {id, new_vals (needs_loss_recalc girdisi), payload (upsert girdisi),
     recalc (bool), hours (float)}.
    Hata listesi boş değilse hiçbir satır döndürülmez (kısmi kayıt yok).
    """
    changes = []
    errors = []
    if edited_df is None or getattr(edited_df, "empty", True):
        return changes, errors
    for _, row in edited_df.iterrows():
        try:
            rid = int(row.get("ID"))
        except (TypeError, ValueError):
            errors.append("ID okunamayan bir satır atlandı.")
            continue
        old = (orig_by_id or {}).get(rid)
        if not isinstance(old, dict):
            errors.append(f"#{rid}: orijinal kayıt bulunamadı.")
            continue
        start = pd.to_datetime(row.get("Başlangıç"), errors="coerce")
        if pd.isna(start):
            errors.append(f"#{rid}: Başlangıç tarihi geçersiz.")
            continue
        end_raw = row.get("Bitiş (Boş=Devam)")
        end = pd.to_datetime(end_raw, errors="coerce") if pd.notna(end_raw) else pd.NaT
        ongoing = bool(pd.isna(end))
        if not ongoing and end <= start:
            errors.append(f"#{rid}: Bitiş zamanı başlangıçtan sonra olmalıdır.")
            continue
        reason = str(row.get("Hasar / Duruş Nedeni") or "").strip()
        if not reason:
            errors.append(f"#{rid}: Hasar / Duruş Nedeni boş olamaz.")
            continue
        etype = str(row.get("Kayıt Tipi") or "Tam Duruş").strip() or "Tam Duruş"
        lim = _as_float_or_none(row.get("Güç Limiti (kW)"))
        if etype != "Tam Duruş" and (lim is None or lim < 0):
            errors.append(f"#{rid}: Güç Kısıtı için geçerli Güç Limiti (kW) girin.")
            continue
        if etype == "Tam Duruş":
            lim = None
        comp = str(row.get("Majör Komponent") or "").strip()
        act = str(row.get("Müdahale Türü") or "Komponent Değişimi").strip() or "Komponent Değişimi"
        cat = str(row.get("Raporlama Kategorisi") or MAJOR_CATEGORIES[0]).strip() or MAJOR_CATEGORIES[0]
        notes = str(row.get("Operasyon Notları") or "")
        new_vals = {
            "plant_id": str(old.get("plant_id") or ""),
            "turbine": str(old.get("turbine") or ""),
            "event_type": etype,
            "power_limit_kw": lim,
            "is_ongoing": ongoing,
            "start_ts": pd.Timestamp(start),
            "end_ts": None if ongoing else pd.Timestamp(end),
        }
        old_norm = {
            "plant_id": str(old.get("plant_id") or ""),
            "turbine": str(old.get("turbine") or ""),
            "event_type": str(old.get("event_type") or "Tam Duruş"),
            "power_limit_kw": _as_float_or_none(old.get("power_limit_kw")),
            "is_ongoing": bool(int(old.get("is_ongoing") or 0)) or not str(old.get("end_ts") or "").strip(),
            "start_ts": _as_ts(old.get("start_ts")),
            "end_ts": None if (bool(int(old.get("is_ongoing") or 0)) or not str(old.get("end_ts") or "").strip()) else _as_ts(old.get("end_ts")),
        }
        changed = (
            (new_vals["event_type"] != (old_norm["event_type"] or "Tam Duruş"))
            or (new_vals["power_limit_kw"] != old_norm["power_limit_kw"])
            or (bool(new_vals["is_ongoing"]) != bool(old_norm["is_ongoing"]))
            or (pd.Timestamp(new_vals["start_ts"]) != (old_norm["start_ts"] if old_norm["start_ts"] is not None else pd.Timestamp(new_vals["start_ts"])))
            or ((new_vals["end_ts"] is None) != (old_norm["end_ts"] is None))
            or (new_vals["end_ts"] is not None and old_norm["end_ts"] is not None and pd.Timestamp(new_vals["end_ts"]) != pd.Timestamp(old_norm["end_ts"]))
            or (comp != str(old.get("component") or ""))
            or (act != str(old.get("action_type") or ""))
            or (cat != str(old.get("category") or ""))
            or (reason != str(old.get("damage_reason") or "").strip())
            or (notes != str(old.get("notes") or ""))
        )
        if not changed:
            continue
        _end_eff = pd.Timestamp(now_dt).floor("min") if ongoing else pd.Timestamp(end)
        hours = max(0.0, (_end_eff - pd.Timestamp(start)).total_seconds() / 3600.0)
        man = _as_float_or_none(old.get("manual_lost_kwh"))
        changes.append({
            "id": rid,
            "plant": str(old.get("plant_id") or ""),
            "turbine": str(old.get("turbine") or ""),
            "component": comp,
            "category": cat,
            "event_type": etype,
            "action_type": act,
            "power_limit_kw": lim,
            "damage_reason": reason,
            "notes": notes,
            "start": pd.Timestamp(start),
            "end_eff": _end_eff,
            "db_end": None if ongoing else pd.Timestamp(end).strftime("%Y-%m-%d %H:%M:%S"),
            "is_ongoing": ongoing,
            "manual": man,
            "old_computed": float(old.get("computed_lost_kwh") or 0.0),
            "old_source": str(old.get("loss_source") or ("Manuel Giriş" if man is not None else "")),
            "recalc": bool(needs_loss_recalc(old, new_vals)),
            "hours": hours,
        })
    if errors:
        return [], errors
    return changes, []


def _bulk_refresh_losses(selected_ids, curr_user, now_dt):
    """Seçili kayıtları 4 kademeli motorla yeniler (preserve_audit=True)."""
    from views.components.upload_overlay import (
        render_upload_overlay as _ruo,
        set_action_result_modal as _set_modal,
    )

    _ov = st.empty()
    try:
        from utils.role_manager import is_plant_authorized as _ipa_ref

        _recs = []
        for _rid in selected_ids:
            _fr = get_major_downtime(int(_rid))
            if _fr:
                _recs.append(_fr)
        _blocked_ref = sorted({str(r.get("plant_id") or "") for r in _recs if not _ipa_ref(r.get("plant_id"))})
        if _blocked_ref:
            from views.components.upload_overlay import set_action_result_modal as _set_modal_blocked2

            _set_modal_blocked2(
                "_major_modal_result",
                "error",
                "Yetkisiz Santral Kaydı",
                detail=f"Şu santraller için yetkiniz yok, hiçbir kayıt yenilenmedi: {', '.join(_blocked_ref)}",
            )
            st.rerun()
            return
        _ruo(
            _ov,
            "⏳ Üretim Kaybı Hesaplanıyor...",
            f"{len(_recs)} kayıt 4 kademeli motorla yenileniyor (SCADA → Komşu → Open-Meteo → Arşiv)...",
        )
        _tot = 0.0
        _ok = []
        for fresh in _recs:
            _rid = int(fresh["id"])
            _s = pd.to_datetime(fresh["start_ts"])
            _e = resolve_effective_end(fresh, now_dt=datetime.datetime.now())
            _der = str(fresh.get("event_type") or "Tam Duruş").strip() != "Tam Duruş"
            _lim = fresh.get("power_limit_kw") if _der else None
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
            upsert_major_downtime(fresh, preserve_audit=True)
            _tot += float(_calc["lost_kwh"]) / 1000.0
            _ok.append(int(fresh["id"]))
        st.session_state.pop("df_event", None)
        _set_modal(
            "_major_modal_result",
            "success",
            f"{len(_ok)} Kayıt Yenilendi",
            detail=f"**Kayıtlar:** {', '.join('#' + str(i) for i in _ok)}\n\n**Toplam Hesaplanan Kayıp:** {_tot:,.1f} MWh",
        )
    except Exception as ex:
        from views.components.upload_overlay import set_action_result_modal as _set_modal_err

        _set_modal_err(
            "_major_modal_result",
            "error",
            "Kayıp Yenileme Başarısız",
            detail=f"Hata detayı: `{ex}`",
        )
    finally:
        _ov.empty()
    st.rerun()


def _bulk_delete_records(selected_ids, curr_user):
    """Seçili kayıtları siler (çift katmanlı owner koruması).

    Yetki, oturumdaki giriş kullanıcı adına (`st.session_state["username"]`)
    bakılarak doğrulanır; ekran adı değişkeni (`curr_user`) yetki kararı vermez.
    """
    from views.components.upload_overlay import set_action_result_modal as _set_modal

    if not can_delete_major_downtime():
        st.error("⛔ Bu işlem için yetkiniz yok (yalnızca owner).")
        return
    try:
        from utils.role_manager import is_plant_authorized as _ipa_del
    except Exception:
        _ipa_del = lambda _p: False
    ok_ids = []
    for _rid in selected_ids:
        try:
            _chk = get_major_downtime(int(_rid))
            if _chk is not None and not _ipa_del(_chk.get("plant_id")):
                continue
            if delete_major_downtime(int(_rid)):
                ok_ids.append(int(_rid))
        except Exception:
            continue
    st.session_state.pop("df_event", None)
    st.session_state.pop("md_edit_table", None)
    try:
        from audit_logger import log_activity
        log_activity(
            modul="Santral İşletme & Operasyon",
            menu="Majör Komponent Duruş Listesi",
            sekme="Kayıt Silme",
            islem_tipi="🗑️ Silme",
            detay=f"Majör duruş silindi: {', '.join('#' + str(i) for i in ok_ids)}",
            saha="",
            etkilenen_alan="Majör Duruş",
        )
    except Exception:
        pass
    _set_modal(
        "_major_modal_result",
        "success" if ok_ids else "error",
        f"{len(ok_ids)} Kayıt Silindi" if ok_ids else "Silme Başarısız",
        detail=f"**Silinen kayıtlar:** {', '.join('#' + str(i) for i in ok_ids)}\n\nBu aralıktaki ham event loglar tekrar aktif hale getirildi." if ok_ids else "Hiçbir kayıt silinemedi.",
    )
    st.rerun()


def build_upsert_payload(ch: Dict[str, Any], curr_user: Any, new_computed: float, new_source: str) -> Dict[str, Any]:
    """Değişiklik kaydından upsert payload'u kurar (saf fonksiyon; anahtar sözleşmesi testli)."""
    return {
        "id": ch["id"],
        "plant_id": ch["plant"],
        "turbine": ch["turbine"],
        "component": ch["component"],
        "category": ch["category"],
        "event_type": ch["event_type"],
        "action_type": ch["action_type"],
        "power_limit_kw": ch["power_limit_kw"],
        "damage_reason": ch["damage_reason"],
        "start_ts": ch["start"].strftime("%Y-%m-%d %H:%M:%S"),
        "end_ts": ch["db_end"],
        "is_ongoing": ch["is_ongoing"],
        "manual_lost_kwh": ch["manual"],
        "computed_lost_kwh": float(new_computed),
        "loss_source": str(new_source),
        "notes": ch["notes"],
        "status": "Aktif" if ch["is_ongoing"] else "Tamamlandı",
        "updated_by": str(curr_user),
    }


def _save_inline_changes(changes, curr_user, now_dt):
    """Değişen satırları akıllı yeniden hesap + upsert + audit + modal ile kaydeder."""
    from views.components.upload_overlay import (
        render_upload_overlay as _ruo,
        set_action_result_modal as _set_modal,
    )

    _ov = st.empty()
    try:
        from utils.role_manager import is_plant_authorized as _ipa_save

        _blocked = sorted({str(ch.get("plant") or "") for ch in changes if not _ipa_save(ch.get("plant"))})
        if _blocked:
            from views.components.upload_overlay import set_action_result_modal as _set_modal_blocked

            _set_modal_blocked(
                "_major_modal_result",
                "error",
                "Yetkisiz Santral Kaydı",
                detail=f"Şu santraller için yetkiniz yok, hiçbir kayıt güncellenmedi: {', '.join(_blocked)}",
            )
            st.rerun()
            return
        _need = [c for c in changes if c.get("recalc")]
        if _need:
            _ruo(
                _ov,
                "⏳ Üretim Kaybı Hesaplanıyor...",
                f"{len(_need)} kayıt 4 kademeli motorla hesaplanıyor (SCADA → Komşu → Open-Meteo → Arşiv)...",
            )
        else:
            _ruo(
                _ov,
                "⏳ Kayıtlar Güncelleniyor...",
                "Yalnızca açıklama alanları değişti; mevcut hesaplanan değerler korunuyor.",
            )
        _tot_mwh = 0.0
        _tot_h = 0.0
        _ids = []
        for ch in changes:
            if ch.get("recalc"):
                _calc = compute_major_downtime_loss(
                    ch["plant"], ch["turbine"], ch["start"], ch["end_eff"],
                    power_limit_kw=ch["power_limit_kw"], allow_remote_fetch=True,
                )
                new_computed = float(_calc["lost_kwh"])
                new_source = "Manuel Giriş" if ch["manual"] is not None else str(_calc["source"])
            else:
                new_computed = float(ch.get("old_computed") or 0.0)
                new_source = ch.get("old_source") or ""
            upsert_major_downtime(build_upsert_payload(ch, curr_user, new_computed, new_source))
            _tot_mwh += new_computed / 1000.0
            _tot_h += float(ch.get("hours") or 0.0)
            _ids.append(ch["id"])
        st.session_state.pop("df_event", None)
        st.session_state.pop("_md_edit_active_ids", None)
        try:
            from audit_logger import log_activity
            log_activity(
                modul="Santral İşletme & Operasyon",
                menu="Majör Komponent Duruş Listesi",
                sekme="Kayıt Düzenleme",
                islem_tipi="✏️ Güncelleme",
                detay=f"Majör duruşlar güncellendi ({len(_ids)} kayıt): {', '.join('#' + str(i) for i in _ids)}",
                saha="",
                etkilenen_alan="Majör Duruş",
            )
        except Exception:
            pass
        _set_modal(
            "_major_modal_result",
            "success",
            f"{len(_ids)} Kayıt Başarıyla Güncellendi",
            detail=(
                f"**Kayıtlar:** {', '.join('#' + str(i) for i in _ids)}\n\n"
                f"**Toplam Süre:** {_tot_h:,.1f} saat\n\n"
                f"**Toplam Hesaplanan Kayıp:** {_tot_mwh:,.1f} MWh"
            ),
        )
    except Exception as ex:
        from views.components.upload_overlay import set_action_result_modal as _set_modal_err

        _set_modal_err(
            "_major_modal_result",
            "error",
            "Kayıtlar Güncellenemedi",
            detail=f"Hata detayı: `{ex}`",
        )
    finally:
        _ov.empty()
    st.rerun()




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

    # Düzenleme Modu kararı filtrelerden ÖNCE verilir: filtre boş sonuç verse bile
    # İptal/Geri butonlarına ulaşılabilir (filtre kilitlenmesi olmaz).
    try:
        active_ids = [int(x) for x in (st.session_state.get("_md_edit_active_ids") or [])]
    except (TypeError, ValueError):
        active_ids = []

    _noop_msg = st.session_state.pop("_md_edit_info", None)
    if _noop_msg:
        st.info(_noop_msg)

    try:
        from utils.role_manager import has_all_plants_access as _haa_edit
        can_see_all = bool(_haa_edit())
    except Exception:
        can_see_all = True

    if active_ids:
        # ---------- B) Tablo İçi Düzenleme Modu ----------
        st.info(
            f"✏️ **Düzenleme Modu — {len(active_ids)} kayıt:** "
            "`ID`, `Santral`, `Türbin`, `Durum`, `Süre (Saat)`, `Kayıp (MWh)`, `Hesap Kaynağı` kilitlidir; "
            "diğer hücreler doğrudan tabloda düzenlenir. `Bitiş (Boş=Devam)` hücresini boş bırakmak "
            "kaydı **🔴 Devam Ediyor** yapar."
        )
        records = []
        skipped_ids = []
        try:
            from utils.role_manager import is_plant_authorized as _ipa_rec
        except Exception:
            _ipa_rec = lambda _p: True
        for _rid in active_ids:
            try:
                _r = get_major_downtime(int(_rid))
            except Exception:
                _r = None
            if _r is None:
                continue
            if not _ipa_rec(_r.get("plant_id")):
                skipped_ids.append(str(_rid))
                continue
            records.append(_r)
        if skipped_ids:
            st.warning(f"⛔ Yetkisiz santral kayıtları açılmaz: {', '.join('#' + s for s in skipped_ids)}.")
        if not records:
            st.warning("Seçili kayıtlar bulunamadı (silinmiş olabilir).")
            if st.button("⬅️ Listeye Dön", key="md_edit_back_empty"):
                st.session_state.pop("_md_edit_active_ids", None)
                st.rerun()
        else:
            edit_df, _meta = build_inline_edit_df(records, now_dt)
            _sig = "_".join(str(int(r["id"])) for r in records)
            _col_cfg = {
                "Başlangıç": st.column_config.DatetimeColumn("Başlangıç*", format="DD.MM.YYYY HH:mm", required=True),
                "Bitiş (Boş=Devam)": st.column_config.DatetimeColumn("Bitiş (Boş=Devam)", format="DD.MM.YYYY HH:mm", required=False),
                "Majör Komponent": st.column_config.SelectboxColumn("Majör Komponent*", options=_meta["comp_options"], required=True),
                "Müdahale Türü": st.column_config.SelectboxColumn("Müdahale Türü*", options=_meta["action_options"], required=True),
                "Raporlama Kategorisi": st.column_config.SelectboxColumn("Raporlama Kategorisi*", options=_meta["cat_options"], required=True),
                "Kayıt Tipi": st.column_config.SelectboxColumn("Kayıt Tipi*", options=list(MAJOR_EVENT_TYPES), required=True),
                "Güç Limiti (kW)": st.column_config.NumberColumn("Güç Limiti (kW)", min_value=0.0, max_value=15000.0, step=50.0),
                "Hasar / Duruş Nedeni": st.column_config.TextColumn("Hasar / Duruş Nedeni*", required=True),
                "Operasyon Notları": st.column_config.TextColumn("Operasyon Notları"),
            }
            with st.form(key=f"md_inline_form_{_sig}", clear_on_submit=False):
                edited = st.data_editor(
                    edit_df,
                    column_config=_col_cfg,
                    disabled=_meta["locked"],
                    hide_index=True,
                    num_rows="fixed",
                    width="stretch",
                    key=f"md_inline_editor_{_sig}",
                )
                _sc1, _sc2 = st.columns(2)
                with _sc1:
                    do_save = st.form_submit_button("💾 Değişiklikleri Kaydet", type="primary", width="stretch")
                with _sc2:
                    do_cancel = st.form_submit_button("❌ İptal Et", type="secondary", width="stretch")
            if do_cancel:
                st.session_state.pop("_md_edit_active_ids", None)
                st.rerun()
            if do_save:
                orig_by_id = {int(r["id"]): r for r in records}
                changes, errors = extract_inline_edit_changes(orig_by_id, edited, now_dt)
                if errors:
                    for _e in errors:
                        st.error(_e)
                elif not changes:
                    st.session_state["_md_edit_info"] = "ℹ️ Değişiklik yok — kayıtlar aynen bırakıldı."
                    st.session_state.pop("_md_edit_active_ids", None)
                    st.rerun()
                else:
                    _save_inline_changes(changes, curr_user, now_dt)

    else:
        # ---------- Üst filtreler (yalnızca Seçim Modu'nda) ----------
        try:
            from utils.role_manager import filter_authorized_plants as _fap_flt
            _auth_plants = [p for p in _fap_flt(list(all_plants or [])) if str(p).strip()]
        except Exception:
            _auth_plants = list(all_plants or [])
        if can_see_all:
            f_plants = ["Tümü"] + list(all_plants or [])
        else:
            f_plants = _auth_plants
        if not f_plants:
            st.warning("Yetkili olduğunuz santral bulunamadı.")
            return
        f1, f2, f3, f4 = st.columns([1.4, 1.2, 1.2, 1.0])
        with f1:
            f_plant = st.selectbox(
                "Santral (Saha)",
                f_plants,
                index=f_plants.index(default_plant) if default_plant in f_plants else 0,
                disabled=(not can_see_all and len(f_plants) <= 1),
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
            plant_id=None if (can_see_all and f_plant == "Tümü") else f_plant,
            include_archived=False,
        )
        try:
            from utils.role_manager import filter_df_by_authorized_plants as _fdf_edit
            df_raw = _fdf_edit(df_raw, "plant_id")
        except Exception:
            pass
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

        # ---------- A) Seçim Modu (salt-okunur, çoklu seçim) ----------
        st.dataframe(
            df_disp,
            on_select="rerun",
            selection_mode="multi-row",
            hide_index=True,
            width="stretch",
            key="md_edit_table",
        )
        sel_state = st.session_state.get("md_edit_table", {}) or {}
        sel_rows = ((sel_state.get("selection") or {}).get("rows")) or []
        if not sel_rows:
            st.caption("👆 Düzenlemek veya işlem yapmak için tablodan bir ya da birden fazla satır seçin.")
            return
        try:
            selected_ids = [int(df_disp.iloc[int(i)]["ID"]) for i in sel_rows]
        except Exception:
            st.warning("Seçim okunamadı; tabloyu yeniden seçin.")
            return
        n_sel = len(selected_ids)
        edit_label = "✏️ Seçili Kaydı Düzenle" if n_sel == 1 else f"✏️ Seçili {n_sel} Kaydı Düzenle"
        _can_del = can_delete_major_downtime()
        _cols = st.columns(3 if _can_del else 2)
        with _cols[0]:
            if st.button(edit_label, type="primary", width="stretch", key="md_edit_start"):
                st.session_state["_md_edit_active_ids"] = selected_ids
                st.rerun()
        with _cols[1]:
            if st.button("🔄 Kayıp MWh'yi Güncel Rüzgara Göre Yenile", width="stretch", key="md_edit_bulk_recalc"):
                _bulk_refresh_losses(selected_ids, curr_user, now_dt)
        if _can_del:
            with _cols[2]:
                _confirm = st.checkbox(
                    "Kaydın/Kayıtların silineceğini onaylıyorum",
                    value=False,
                    key="md_edit_del_confirm",
                )
                if st.button(
                    "🗑️ Seçili Kaydı/Kayıtları Sil (Orijinal Eventler Geri Gelir)",
                    type="primary",
                    width="stretch",
                    disabled=not _confirm,
                    key="md_edit_del",
                ):
                    _bulk_delete_records(selected_ids, curr_user)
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
                try:
                    from utils.role_manager import filter_authorized_plants as _fap_bulk

                    _bulk_targets = [None] if can_see_all else [p for p in _fap_bulk(list(all_plants or [])) if str(p).strip()]
                except Exception:
                    _bulk_targets = [None] if can_see_all else []
                if not _bulk_targets:
                    st.warning("Yetkili olduğunuz santral bulunamadı.")
                else:
                    _agg = {"checked": 0, "updated": 0, "upgraded_to_scada": 0}
                    for _tp in _bulk_targets:
                        _r = refresh_major_downtimes_for_plant(plant_id=_tp, force_all=True, allow_remote_fetch=True)
                        for _kk in _agg:
                            _agg[_kk] += int(_r.get(_kk) or 0)
                    res_ref = _agg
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
