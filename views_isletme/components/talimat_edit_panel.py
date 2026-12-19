"""İşletme — Mevcut YAT / Kısıntı Talimat Kaydını Düzenleme Paneli.

`views_isletme/7_Talimat_Girisleri.py` şişirilmeden çağrılan modüler UI bileşeni:
`render_talimat_edit_panel(df_table, df_scope, secili_santral, current_user,
preselected_idx=None, use_expander=True)`.

`preselected_idx` verilirse (tablo satır seçiminden) seçim kutusu atlanır ve
doğrudan o kayıt açılır; verilmezse eski seçim kutusu davranışı korunur.
"""
import datetime

import pandas as pd
import streamlit as st

from services.curtailment_service import (
    VALID_TALIMAT_TURLERI,
    calculate_curtailment_loss_detailed,
    normalize_curtailment_duration_hours,
    requires_mandatory_note,
    update_curtailment_entry,
)

_MAKS_SECENEK = 500
_OK_FLAG = "_talimat_edit_ok_msg"
_WARN_FLAG = "_talimat_edit_warn_msgs"


def _f(x, nd=2):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return 0.0
    try:
        import math
        if not math.isfinite(v):
            return 0.0
    except Exception:
        pass
    return round(v, nd)


def _form_temizle(orig_idx):
    """Kaydet sonrası eski widget state'i yapışmasın diye form anahtarlarını temizle."""
    _sonek = f"_{orig_idx}"
    for _k in [k for k in list(st.session_state.keys())
               if k.startswith("edit_yat_") and k.endswith(_sonek)]:
        try:
            del st.session_state[_k]
        except Exception:
            pass


def _validate_guncelleme(df_scope, secili_santral, s_dt, e_dt,
                         kayip_yaz, e_pos, e_osos, orig_idx):
    """Düzenleme öncesi merkezi doğrulamayı çalıştırır; (errors, warnings) döner.

    Saf yardımcıdır (UI bağımlılığı yok); backend zaten aynı denetimi yapar,
    UI katmanı da hatayı kullanıcıya canlı gösterir (P0-2).
    """
    try:
        from services.curtailment_service import validate_curtailment_entry as _panel_validate
        return list(_panel_validate(
            df_scope, secili_santral, s_dt, e_dt,
            kayip_mwh=kayip_yaz, possible_power_mwh=e_pos, osos_uretim_mwh=e_osos,
            exclude_index=orig_idx,
        ))
    except Exception as _pre_exc:
        return ([f"Doğrulama çalıştırılamadı: {_pre_exc}"], [])


def render_talimat_edit_panel(df_table, df_scope, secili_santral, current_user,
                              preselected_idx=None, use_expander=True):
    """Filtrelenmiş tablo satırlarından birini yerinde düzenlemeyi sağlar."""
    def _icerik():
        _ok = st.session_state.pop(_OK_FLAG, None)
        if _ok:
            st.success(f"✅ {_ok}")

        if df_scope is None or df_scope.empty or df_table is None or df_table.empty:
            st.info("Düzenlenecek talimat kaydı bulunmuyor.")
            return

        if preselected_idx is not None:
            try:
                orig_idx = int(preselected_idx)
                row = df_scope.loc[orig_idx]
            except Exception:
                st.warning("Seçili kayıt bulunamadı; tablodan yeniden seçin.")
                return
        else:
            # Seçim kutusu yedeği (tablo seçimi yoksa)
            secim_df = df_table.head(_MAKS_SECENEK)
            if len(df_table) > _MAKS_SECENEK:
                st.caption(
                    f"ℹ️ {len(df_table):,} kayıt var; ilk {_MAKS_SECENEK} gösteriliyor. "
                    "Aradığınız kayıt yoksa tarih/santral filtresini daraltın."
                )
            secim_ops = []
            for _i, r in secim_df.iterrows():
                try:
                    _oid = int(r["_Orig_Index"])
                except (TypeError, ValueError, KeyError):
                    continue
                secim_ops.append((
                    _oid,
                    f"{r.get('Tarih', '?')} {r.get('Başlangıç Saati', '?')}-{r.get('Bitiş Saati', '?')} | "
                    f"{r.get('Santral', r.get('sheet_name', secili_santral))} | "
                    f"{r.get('Talimat Tipi', '?')} | Kayıp: {r.get('Gerçek Net Kayıp (MWh)', r.get('Brüt Kayıp (MWh)', r.get('SAATLİK KAYIP', '?')))}",
                ))
            if not secim_ops:
                st.info("Düzenlenecek talimat kaydı bulunmuyor.")
                return

            secili_tup = st.selectbox(
                "Düzenlenecek Talimatı Seçin:",
                secim_ops,
                format_func=lambda x: x[1],
                key="sel_edit_row_scoped",
            )
            orig_idx = int(secili_tup[0])
            try:
                row = df_scope.loc[orig_idx]
            except Exception:
                st.error("Seçili kayıt bulunamadı; tabloyu yenileyip tekrar deneyin.")
                return

        _s0 = pd.to_datetime(row.get("start_dt"))
        _e0 = pd.to_datetime(row.get("end_dt"))
        _tur0 = str(row.get("talimat_turu", "") or "").strip()
        _tur_ops = list(VALID_TALIMAT_TURLERI)
        _tur_legacy = bool(_tur0 and _tur0 not in _tur_ops)
        if _tur_legacy:
            st.warning(
                f"Bu kayıttaki eski talimat türü '{_tur0}' geçerli listede yok; "
                "kaydetmek için geçerli bir talimat türü seçin."
            )

        with st.form(key=f"form_edit_yat_{orig_idx}"):
            c_tar, c_bsaat, c_esaat = st.columns([1.2, 1.0, 1.0])
            with c_tar:
                e_tarih = st.date_input(
                    "Tarih *", value=_s0.date(), format="DD.MM.YYYY",
                    key=f"edit_yat_tarih_{orig_idx}",
                )
            with c_bsaat:
                e_b_saat = st.time_input(
                    "Başlangıç Saati *", value=_s0.time().replace(second=0, microsecond=0),
                    step=60, key=f"edit_yat_bsaat_{orig_idx}",
                )
            with c_esaat:
                e_e_saat = st.time_input(
                    "Bitiş Saati *", value=_e0.time().replace(second=0, microsecond=0),
                    step=60, key=f"edit_yat_esaat_{orig_idx}",
                )
            e_tur = st.selectbox(
                "Talimat Tipi *", _tur_ops,
                index=_tur_ops.index(_tur0) if _tur0 in _tur_ops else 0,
                key=f"edit_yat_tur_{orig_idx}",
            )
            c_pos, c_kgup, c_tal, c_osos = st.columns(4)
            with c_pos:
                e_pos = st.number_input(
                    "Possible Power (MW) *", min_value=0.0,
                    value=_f(row.get("possible_power_mwh")), step=0.5, format="%.2f",
                    key=f"edit_yat_pos_{orig_idx}",
                )
            with c_kgup:
                e_kgup = st.number_input(
                    "KGÜP (MW) *", min_value=0.0,
                    value=_f(row.get("kgup_mwh")), step=0.5, format="%.2f",
                    key=f"edit_yat_kgup_{orig_idx}",
                )
            with c_tal:
                _sinir0 = 0.0
                for _ct in ("yat_talimati_mwh", "enerji_ticaret_curtailment_mwh", "yal_talimati_mwh"):
                    try:
                        if _ct in row and pd.notna(row[_ct]):
                            _sinir0 = float(row[_ct])
                            break
                    except (TypeError, ValueError):
                        continue
                e_tal = st.number_input(
                    "Talimat Miktarı (MW) *", min_value=0.0,
                    value=_f(_sinir0), step=0.5, format="%.2f",
                    key=f"edit_yat_tal_{orig_idx}",
                )
            with c_osos:
                e_osos = st.number_input(
                    "OSOS Üretim (MWh) *", min_value=0.0,
                    value=_f(row.get("osos_uretim_mwh")), step=0.5, format="%.2f",
                    key=f"edit_yat_osos_{orig_idx}",
                )
            _acik_raw = str(row.get("uyari", "") or "")
            if _acik_raw.strip().lower() in ("nan", "none"):
                _acik_raw = ""
            e_acik = st.text_input(
                "Açıklama", value=_acik_raw,
                key=f"edit_yat_acik_{orig_idx}",
            )
            st.caption(
                "🔒 **Kilitli Kayıp Hesabı:** Saatlik kayıp, kaydedildiğinde resmi formül üzerinden otomatik hesaplanır (elle değiştirilemez). "
                "`HH:00 → HH:59` girişleri doğrudan 1 saat (60 dk) sayılır."
            )
            btn_kaydet = st.form_submit_button("💾 Değişiklikleri Kaydet", type="primary")

        if btn_kaydet:
            s_dt = datetime.datetime.combine(e_tarih, e_b_saat)
            e_dt = datetime.datetime.combine(e_tarih, e_e_saat)
            if e_dt <= s_dt:
                e_dt += datetime.timedelta(days=1)
            sure_saat = normalize_curtailment_duration_hours(s_dt, e_dt)
            det = calculate_curtailment_loss_detailed(
                talimat_turu=e_tur, possible_mwh=e_pos, kgup_mwh=e_kgup,
                talimat_mw=e_tal, osos_mwh=e_osos, sure_saat=sure_saat,
            )
            kayip_yaz = float(det["talimat_kayip_mwh"])
            _pre_errs, _pre_warns = _validate_guncelleme(
                df_scope, secili_santral, s_dt, e_dt,
                kayip_yaz, e_pos, e_osos, orig_idx,
            )
            if requires_mandatory_note(e_tur) and not str(e_acik or "").strip():
                _pre_errs.append(f"'{e_tur}' için Açıklama / Telefon Kayıt Notu zorunludur.")
            if det.get("limit_asildi"):
                _pre_warns.append(
                    f"Talimat Limiti Aşıldı (+{det['limit_asim_mwh']:.2f} MWh) — Fiili Kayıp (OSOS): {det['fiili_kayip_mwh']:.2f} MWh"
                )
            if _pre_errs:
                for _ge in _pre_errs:
                    st.error(f"❌ {str(_ge)}")
                st.session_state[_WARN_FLAG] = [str(w) for w in (_pre_warns or [])]
                st.error("⛔ Kayıt güncellenmedi: yukarıdaki doğrulama hatalarını düzeltin.")
            else:
                st.session_state.pop(_WARN_FLAG, None)
                ok, msg = update_curtailment_entry(
                    index=orig_idx,
                    santral_adi=secili_santral,
                    start_dt=s_dt,
                    end_dt=e_dt,
                    talimat_turu=e_tur,
                    kayip_mwh=kayip_yaz,
                    kgup_mwh=e_kgup,
                    talimat_mwh=e_tal,
                    possible_power_mwh=e_pos,
                    osos_uretim_mwh=e_osos,
                    aciklama=e_acik,
                    duzenleyen_kullanici=current_user or "Saha Operatörü",
                    enforce_formula_lock=True,
                )
                if ok:
                    _form_temizle(orig_idx)
                    st.session_state[_OK_FLAG] = msg
                    st.session_state[_WARN_FLAG] = [str(w) for w in (_pre_warns or [])]
                    st.rerun()
                else:
                    st.error(f"❌ {msg}")

    if use_expander:
        with st.expander("✏️ Mevcut Talimat Kaydını Düzenle", expanded=False):
            _icerik()
    else:
        _icerik()
