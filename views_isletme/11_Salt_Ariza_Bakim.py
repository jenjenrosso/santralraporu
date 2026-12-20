"""
İşletme Modülü — Şalt Arıza Bakım ve Duruş Listesi (154 kV / 30 kV & ENH)
Borusan EnBW Enerji — Santral İşletme & Operasyon Platformu

Yeni kayıt girişleri bu sayfadaki ➕ Yeni Şalt Kaydı Ekle sekmesinden veya
Operasyon Süreçleri -> İşlem Kaydı ekranından yapılır ve tabloya otomatik
senkronize edilir.
"""
from __future__ import annotations

import datetime
import logging
import pandas as pd
import streamlit as st

_logger = logging.getLogger(__name__)

from repositories.substation_outage_repo import (
    PLANNED_TYPES,
    SUBSTATION_CATEGORIES,
    VOLTAGE_LEVELS,
    delete_substation_outage,
    get_substation_outage,
    list_substation_outages,
    upsert_substation_outage,
)
from theme import inject_corporate_css, render_metric_card
from views.components.substation_outage_charts import enrich_substation_df, render_substation_analytics


def _format_duration(hours: float) -> str:
    total_min = int(round(max(0.0, float(hours)) * 60.0))
    d, rem_m = divmod(total_min, 1440)
    h, m = divmod(rem_m, 60)
    if d > 0:
        return f"{d}g {h:02d}:{m:02d}"
    return f"{h:02d}:{m:02d} sa"


def _guvenli_yetki_cercevesi():
    """Şalt sayfası yetki çerçevesini döndürür: (hepsini_gorebilir, df_filtre, ipa).

    Yetki servisi yüklenemezse fail-closed yedekler döndürür (P0-3):
    kimse her şeyi göremez, satır filtresi boş çerçeve verir, tekil yetki
    her zaman False döner. Mevcut kayıtlı kullanıcılar etkilenmez.
    """
    try:
        from utils.role_manager import (
            filter_df_by_authorized_plants as _fdf,
            has_all_plants_access as _haa,
            is_plant_authorized as _ipa,
        )
        return bool(_haa()), _fdf, _ipa, None
    except Exception as exc:
        _logger.error("Yetki servisi yüklenemedi, fail-closed moda geçildi: %s", exc)
        return False, lambda df, col: df.iloc[0:0], lambda _p: False, str(exc)


def _render_substation_alerts() -> None:
    """SCADA tüm saha kesinti şüphesi uyarı bandı (ince UI; mantık servistedir).

    Bekleyen uyarı yoksa hiçbir şey basılmaz. Kayıt girilince uyarı otomatik,
    "Şalt Kesintisi Değil" ile kalıcı kapanır (geri alınabilir).
    """
    try:
        from services.substation_alert_service import list_pending_substation_alerts
    except Exception as exc:
        import logging as _lg
        _lg.getLogger(__name__).debug("sessiz gecildi [Exception/gec] substation alerts import: %s", exc)
        return
    try:
        from views.components.fleet_mode_loader import list_fleet_wind_plants
        _auth_plants: list | None = list_fleet_wind_plants(apply_auth=True)
    except Exception:
        _auth_plants = None
    try:
        pending_df, dismissed_df = list_pending_substation_alerts(authorized_plants=_auth_plants)
    except Exception as exc:
        import logging as _lg2
        _lg2.getLogger(__name__).debug("sessiz gecildi [Exception/gec] substation alerts list: %s", exc)
        return
    _has_pending = pending_df is not None and not getattr(pending_df, "empty", True)
    _has_dismissed = dismissed_df is not None and not getattr(dismissed_df, "empty", True)
    if not _has_pending and not _has_dismissed:
        return

    from repositories.substation_outage_repo import (
        dismiss_substation_alert,
        restore_dismissed_substation_alert,
        upsert_substation_outage,
    )

    _user = (
        st.session_state.get("username", "")
        or (st.session_state.get("user") or {}).get("username", "")
        or ""
    )

    def _k(raw: str) -> str:
        return str(raw).replace("|", "_").replace(":", "").replace(" ", "_").replace("-", "_")[:80]

    if _has_pending:
        st.warning(
            f"⚠️ **SCADA, tüm sahada enerji kesintisi şüphesi taşıyan {len(pending_df)} aralık tespit etti.** "
            "Kayıt girilince uyarı otomatik kapanır."
        )
        with st.expander(f"🚨 Şalt Kesintisi Şüphesi — İnceleme Bekleyen {len(pending_df)} Aralık", expanded=False):
            for _, _r in pending_df.iterrows():
                try:
                    _s = pd.to_datetime(_r.get("start_dt"), errors="coerce")
                    _e = pd.to_datetime(_r.get("end_dt"), errors="coerce")
                    _plant = str(_r.get("plant_id", ""))
                    _akey = str(_r.get("alert_key", ""))
                    _dur = float(_r.get("duration_hours") or 0.0)
                    _note = str(_r.get("note") or "")
                except Exception:
                    continue
                _kk = _k(_akey or f"{_plant}_{_s}")
                st.markdown(
                    f"**🏭 {_plant}** · "
                    f"{_s.strftime('%d.%m.%Y %H:%M') if pd.notna(_s) else '—'} → "
                    f"{_e.strftime('%d.%m.%Y %H:%M') if pd.notna(_e) else '—'} · "
                    f"⏱️ {_dur:.1f} saat"
                    + (f" · 📝 {_note}" if _note else "")
                )
                b1, b2 = st.columns(2)
                with b1:
                    if st.button("➕ Şalt Kaydı Gir", key=f"sub_alert_add_{_kk}"):
                        st.session_state["sub_alert_prefill"] = _akey
                        st.rerun()
                with b2:
                    if st.button("✖️ Şalt Kesintisi Değil (Kapat)", key=f"sub_alert_dis_{_kk}"):
                        _dis_ok = False
                        try:
                            dismiss_substation_alert(
                                _plant,
                                _s.strftime("%Y-%m-%d %H:%M:%S"),
                                _e.strftime("%Y-%m-%d %H:%M:%S"),
                                dismissed_by=_user,
                                reason="Şalt kesintisi değil (İşletme)",
                            )
                            _dis_ok = True
                        except Exception as _exc_dis:
                            # Hata mesajı hemen st.rerun() ile silinmesin; kullanıcı hatayı görsün.
                            _logger.error("Şalt uyarısı kapatılamadı (%s): %s", _akey, _exc_dis)
                            st.error(f"❌ Uyarı kapatılamadı: {_exc_dis}")
                        if _dis_ok:
                            st.session_state.pop("sub_alert_prefill", None)
                            st.rerun()
                if st.session_state.get("sub_alert_prefill") == _akey:
                    with st.container(border=True):
                        st.caption("İsterseniz İşlem Kaydı ekranından Teams bildirimli de girebilirsiniz.")
                        st.text_input("Santral:", value=_plant, disabled=True, key=f"sub_pf_plant_{_kk}")
                        c1, c2 = st.columns(2)
                        with c1:
                            _d1 = st.date_input(
                                "Enerji Kesme Tarihi:",
                                value=_s.date() if pd.notna(_s) else datetime.date.today(),
                                format="DD.MM.YYYY", key=f"sub_pf_sd_{_kk}",
                            )
                            _t1 = st.time_input(
                                "Enerji Kesme Saati:",
                                value=_s.time().replace(second=0, microsecond=0) if pd.notna(_s) else datetime.datetime.now().time().replace(second=0, microsecond=0),
                                key=f"sub_pf_st_{_kk}",
                            )
                        with c2:
                            _d2 = st.date_input(
                                "Enerji Alma Tarihi:",
                                value=_e.date() if pd.notna(_e) else datetime.date.today(),
                                format="DD.MM.YYYY", key=f"sub_pf_ed_{_kk}",
                            )
                            _t2 = st.time_input(
                                "Enerji Alma Saati:",
                                value=_e.time().replace(second=0, microsecond=0) if pd.notna(_e) else datetime.datetime.now().time().replace(second=0, microsecond=0),
                                key=f"sub_pf_et_{_kk}",
                            )
                        _volt = st.selectbox("Gerilim:", VOLTAGE_LEVELS, index=0, key=f"sub_pf_volt_{_kk}")
                        _tip = st.selectbox("Tip:", PLANNED_TYPES, index=0, key=f"sub_pf_tip_{_kk}")
                        _cat = st.selectbox("Kategori:", SUBSTATION_CATEGORIES, index=0, key=f"sub_pf_cat_{_kk}")
                        _desc = st.text_input(
                            "Açıklama:",
                            value=f"SCADA tüm saha kesinti uyarısından açılan kayıt ({_s.strftime('%d.%m %H:%M')} → {_e.strftime('%d.%m %H:%M')})" if pd.notna(_s) and pd.notna(_e) else "",
                            key=f"sub_pf_desc_{_kk}",
                        )
                        if st.button("💾 Şalt Kaydını Kaydet", type="primary", width="stretch", key=f"sub_pf_save_{_kk}"):
                            _s_comb = datetime.datetime.combine(_d1, _t1)
                            _e_comb = datetime.datetime.combine(_d2, _t2)
                            if _e_comb < _s_comb:
                                st.error("Enerji alma zamanı enerji kesme zamanından önce olamaz.")
                            else:
                                upsert_substation_outage({
                                    "plant_id": _plant,
                                    "voltage_level": _volt,
                                    "event_category": _cat,
                                    "planned_type": _tip,
                                    "start_ts": _s_comb.strftime("%Y-%m-%d %H:%M:%S"),
                                    "end_ts": _e_comb.strftime("%Y-%m-%d %H:%M:%S"),
                                    "is_ongoing": False,
                                    "description": _desc.strip(),
                                    "source": "SCADA Uyarı",
                                    "created_by": _user,
                                })
                                st.session_state.pop("sub_alert_prefill", None)
                                st.success("✅ Şalt kaydı eklendi; uyarı otomatik kapandı.")
                                st.rerun()
                st.divider()

    if _has_dismissed:
        with st.expander(f"🗂️ Kapatılan Uyarılar ({len(dismissed_df)})", expanded=False):
            for _, _d in dismissed_df.iterrows():
                try:
                    _dk = str(_d.get("alert_key", ""))
                    _dp = str(_d.get("plant_id", ""))
                    _ds = pd.to_datetime(_d.get("start_ts"), errors="coerce")
                    _de = pd.to_datetime(_d.get("end_ts"), errors="coerce")
                except Exception:
                    continue
                _kk2 = _k(_dk or f"{_dp}_{_ds}")
                c_txt, c_btn = st.columns([3.2, 1.0])
                with c_txt:
                    st.caption(
                        f"🏭 {_dp} · "
                        f"{_ds.strftime('%d.%m.%Y %H:%M') if pd.notna(_ds) else '—'} → "
                        f"{_de.strftime('%d.%m.%Y %H:%M') if pd.notna(_de) else '—'}"
                    )
                with c_btn:
                    if st.button("↩️ Geri Al", key=f"sub_alert_undo_{_kk2}"):
                        try:
                            restore_dismissed_substation_alert(_dk)
                        except Exception as _exc_rst:
                            _logger.error("Şalt uyarısı geri alınamadı (%s): %s", _dk, _exc_rst)
                            st.error(f"❌ Geri alma başarısız: {_exc_rst}")
                            st.rerun()
                        st.rerun()


def render() -> None:
    inject_corporate_css()
    st.markdown(
        """
        <div style="background: linear-gradient(135deg, #0F2D59 0%, #0369a1 100%);
                    padding: 20px 24px; border-radius: 12px; border-left: 5px solid #F47B20;
                    margin-bottom: 18px; box-shadow: 0 4px 16px rgba(15,45,89,0.14);">
            <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;">
                <div>
                    <h2 style="color: #ffffff; margin: 0; font-size: 22px; font-weight: 800;">
                        ⚡ Şalt Arıza, Bakım ve Duruş Listesi (154 kV / 30 kV & ENH)
                    </h2>
                    <p style="color: #e0f2fe; margin: 4px 0 0 0; font-size: 13.5px;">
                        Şalt sahaları, 154 kV / 30 kV ENH açmaları, TEİAŞ şebeke kesintileri ve planlı şalt bakım arşivi
                    </p>
                </div>
                <span style="background: rgba(255,255,255,0.16); color: #ffffff; border: 1px solid rgba(255,255,255,0.35);
                             padding: 5px 14px; border-radius: 20px; font-size: 12px; font-weight: 700;">
                    ⚡ Doğrudan Giriş & İşlem Kaydı Senkronlu
                </span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    _sub_can_see_all, _s_fdf, _s_ipa, _yetki_hatasi = _guvenli_yetki_cercevesi()
    if _yetki_hatasi:
        st.warning("⚠️ Yetki servisine ulaşılamadı; güvenlik için salt-okunur kısıtlı mod açıldı.")

    df_raw = _s_fdf(list_substation_outages(plant_id=None), "plant_id")
    now_dt = datetime.datetime.now()
    df_enr = enrich_substation_df(df_raw, now_dt=now_dt)

    # Üst 5 KPI Kartı
    n_total = len(df_enr)
    n_unplanned = int((df_enr["planned_type"] == "Plansız Arıza / Açma").sum()) if not df_enr.empty else 0
    n_planned = int((df_enr["planned_type"] == "Planlı Bakım / Çalışma").sum()) if not df_enr.empty else 0
    n_active = int((df_enr["is_ongoing"] == 1).sum()) if not df_enr.empty else 0
    tot_hours = float(df_enr["eff_hours"].sum()) if not df_enr.empty else 0.0
    avg_hours = (tot_hours / n_total) if n_total > 0 else 0.0

    k1, k2, k3, k4, k5 = st.columns(5)
    with k1:
        render_metric_card("Toplam Şalt Kesintisi", f"{n_total}", f"{n_active} aktif" if n_active else "kayıt", "blue")
    with k2:
        render_metric_card("🔴 Plansız Arıza / Açma", f"{n_unplanned}", "adet", "red" if n_unplanned > 0 else "green")
    with k3:
        render_metric_card("🛠️ Planlı Bakım", f"{n_planned}", "adet", "purple")
    with k4:
        render_metric_card("⏱️ Toplam Kesinti Süresi", f"{tot_hours:,.1f}", "saat", "orange")
    with k5:
        render_metric_card("📊 Ort. Kesinti (MTTR)", f"{avg_hours:,.1f}", "saat / olay", "green")

    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    _render_substation_alerts()

    from theme import render_horizontal_tabs as _salt_htabs
    _salt_tab_labels = [
        "📊 Şalt Analitik & Kesinti Listesi",
        "➕ Yeni Şalt Kaydı Ekle",
        "✏️ Şalt Kaydı Düzenle & Yönet",
    ]
    _active_salt_tab = _salt_htabs(_salt_tab_labels, key="salt_active_tab")
    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    if _active_salt_tab == _salt_tab_labels[0]:
        if df_enr.empty:
            st.info("Henüz şalt arıza/bakım kaydı bulunmuyor. Bu sayfadaki **➕ Yeni Şalt Kaydı Ekle** sekmesinden veya **📝 İşlem Kaydı** menüsünden yeni şalt kaydı başlatabilirsiniz.")
        else:
            # Filtre Şeridi
            plants_avail = sorted(df_enr["plant_id"].dropna().unique().tolist())
            cats_avail = sorted(df_enr["event_category"].dropna().unique().tolist())
            years_avail = sorted([int(y) for y in df_enr["year"].dropna().unique().tolist() if int(y) > 0], reverse=True)

            f1, f2, f3 = st.columns([1.2, 1.3, 1.1])
            with f1:
                if not _sub_can_see_all and len(plants_avail) <= 1:
                    sel_plants = list(plants_avail)
                    st.selectbox(
                        "🏭 Santral:",
                        options=plants_avail if plants_avail else ["—"],
                        index=0,
                        disabled=True,
                        key="sub_flt_plant_locked",
                    )
                else:
                    sel_plants = st.multiselect("🏭 Santral:", plants_avail, default=[], placeholder="Tüm Santraller", key="sub_flt_plant")
            with f2:
                sel_cats = st.multiselect("🏷️ Kategori:", cats_avail, default=[], placeholder="Tüm Kategoriler", key="sub_flt_cat")
            with f3:
                sel_years = st.multiselect("📅 Yıl:", years_avail, default=[], placeholder="Tüm Yıllar", key="sub_flt_year")

            f4, f5, f6 = st.columns([1.1, 1.0, 1.5])
            with f4:
                sel_planned = st.selectbox("⚡ Tip:", ["Tümü"] + PLANNED_TYPES, index=0, key="sub_flt_planned")
            with f5:
                sel_volt = st.selectbox("🔌 Gerilim:", ["Tümü"] + VOLTAGE_LEVELS, index=0, key="sub_flt_volt")
            with f6:
                search_txt = st.text_input("🔎 Açıklamada Ara:", placeholder="Örn: mesafe, akçalar, fider, akım trafosu...", key="sub_flt_search")

            df_view = df_enr
            if sel_plants:
                df_view = df_view[df_view["plant_id"].isin(sel_plants)]
            if sel_cats:
                df_view = df_view[df_view["event_category"].isin(sel_cats)]
            if sel_years:
                df_view = df_view[df_view["year"].isin(sel_years)]
            if sel_planned != "Tümü":
                df_view = df_view[df_view["planned_type"] == sel_planned]
            if sel_volt != "Tümü":
                df_view = df_view[df_view["voltage_level"] == sel_volt]
            if search_txt.strip():
                q = search_txt.strip().lower()
                df_view = df_view[
                    df_view["description"].fillna("").astype(str).str.lower().str.contains(q, regex=False)
                    | df_view["action_taken"].fillna("").astype(str).str.lower().str.contains(q, regex=False)
                ]

            if len(df_view) != len(df_enr):
                st.caption(
                    f"🔎 **Filtreli Özet:** **{len(df_view)}** kayıt · "
                    f"⏱️ Toplam: **{df_view['eff_hours'].sum():,.1f} saat** · "
                    f"🔴 Plansız: **{(df_view['planned_type'] == 'Plansız Arıza / Açma').sum()}** · "
                    f"🛠️ Planlı: **{(df_view['planned_type'] == 'Planlı Bakım / Çalışma').sum()}**"
                )

            # 2×2 Analitik Grafikler
            render_substation_analytics(df_view)

            # Kayıt Tablosu + Detay Kartı
            if df_view.empty:
                st.warning("Seçilen filtrelerde şalt kesinti kaydı bulunamadı.")
            else:
                disp_rows = []
                for _, r in df_view.iterrows():
                    is_open = int(r.get("is_ongoing") or 0) == 1
                    is_unpl = str(r.get("planned_type", "")).startswith("Plansız")
                    disp_rows.append(
                        {
                            "ID": int(r["id"]),
                            "Santral": r["plant_id"],
                            "Gerilim": r["voltage_level"],
                            "Tip": "🔴 Plansız Arıza" if is_unpl else "🛠️ Planlı Bakım",
                            "Kategori": r["event_category"],
                            "Enerji Kesme": r["start_dt"].strftime("%d.%m.%Y %H:%M") if pd.notna(r["start_dt"]) else str(r["start_ts"]),
                            "Enerji Alma": "🔴 Kesinti Sürüyor" if is_open else (r["eff_end_dt"].strftime("%d.%m.%Y %H:%M") if pd.notna(r["eff_end_dt"]) else "—"),
                            "Süre": _format_duration(r["eff_hours"]),
                            "Süre (sa)": round(float(r["eff_hours"]), 2),
                            "Kesinti Açıklaması": r["description"],
                            "Kaynak": r["source"],
                        }
                    )
                df_disp = pd.DataFrame(disp_rows)
                st.dataframe(df_disp, width="stretch", hide_index=True, height=430)

                c_dl1, c_dl2, c_dl3 = st.columns([2.4, 1.4, 1.2])
                with c_dl1:
                    sel_action_id = st.selectbox(
                        "İşlem Yapılacak Kayıt:",
                        options=[r["ID"] for r in disp_rows],
                        format_func=lambda rid: next(
                            f"#{r['ID']} · {r['Enerji Kesme']} · {r['Kategori']} — {str(r['Kesinti Açıklaması'])[:55]}"
                            for r in disp_rows if r["ID"] == rid
                        ),
                        key="sub_quick_id",
                        label_visibility="collapsed",
                    )
                with c_dl2:
                    if st.button("✏️ Düzenleme Sekmesine Yükle", width="stretch", key="sub_btn_load_edit"):
                        st.session_state["sub_edit_record_id"] = int(sel_action_id)
                        st.session_state["salt_active_tab"] = _salt_tab_labels[2]
                        st.rerun()
                with c_dl3:
                    csv_bytes = df_disp.to_csv(index=False).encode("utf-8-sig")
                    st.download_button(
                        "📥 CSV İndir",
                        data=csv_bytes,
                        file_name=f"Salt_Ariza_Bakim_{datetime.date.today().strftime('%Y%m%d')}.csv",
                        mime="text/csv",
                        width="stretch",
                        key="sub_btn_csv",
                    )

    elif _active_salt_tab == _salt_tab_labels[1]:
        st.caption("Yeni şalt kesintisi / bakım kaydını doğrudan bu ekrandan oluşturun. Kayıt sonrası ilgili SCADA uyarısı (±2 saat kuralıyla) otomatik kapanır.")
        _add_ok = st.session_state.pop("_sub_add_ok_msg", None)
        if _add_ok:
            st.success(f"✅ {_add_ok}")
        # Yetkili santraller (fail-closed): kayıt ekranı, liste ve düzenleme ile aynı yetki filtresini kullanır.
        try:
            from utils.role_manager import filter_authorized_plants as _faf_add
            _cand_add = list(st.session_state.get("pc_site_list") or [])
            if not _cand_add and not df_raw.empty and "plant_id" in df_raw.columns:
                _cand_add = sorted(df_raw["plant_id"].dropna().astype(str).unique().tolist())
            _auth_add = [str(p) for p in _faf_add(_cand_add) if _s_ipa(p)]
        except Exception:
            _auth_add = []
        if not _auth_add:
            st.warning("Yetkili olduğunuz santral bulunamadı; yeni kayıt ekleyemezsiniz.")
        else:
            _def_add = st.session_state.get("selected_plant")
            if _def_add not in _auth_add:
                _def_add = _auth_add[0]
            c_a1, c_a2 = st.columns(2)
            with c_a1:
                sel_add_plant = st.selectbox(
                    "Santral*:",
                    _auth_add,
                    index=_auth_add.index(_def_add),
                    disabled=len(_auth_add) <= 1,
                    key="sub_add_plant",
                )
            with c_a2:
                add_volt = st.selectbox("Gerilim Seviyesi:", VOLTAGE_LEVELS, index=0, key="sub_add_volt")
            c_a3, c_a4 = st.columns(2)
            with c_a3:
                add_cat = st.selectbox("Kesinti Kategorisi:", SUBSTATION_CATEGORIES, index=0, key="sub_add_cat")
            with c_a4:
                add_pl = st.selectbox("Planlı / Plansız:", PLANNED_TYPES, index=0, key="sub_add_pl")
            d_a1, d_a2 = st.columns(2)
            with d_a1:
                add_sd = st.date_input("Enerji Kesme Tarihi:*", value=now_dt.date(), format="DD.MM.YYYY", key="sub_add_sd")
                add_st = st.time_input("Enerji Kesme Saati:*", value=now_dt.time().replace(second=0, microsecond=0), key="sub_add_st")
            with d_a2:
                add_ong = st.checkbox("🔴 Hâlâ Devam Ediyor (Aktif Kesinti)", value=False, key="sub_add_ong")
                add_ed = st.date_input("Enerji Alma Tarihi:", value=now_dt.date(), format="DD.MM.YYYY", disabled=add_ong, key="sub_add_ed")
                add_et = st.time_input("Enerji Alma Saati:", value=now_dt.time().replace(second=0, microsecond=0), disabled=add_ong, key="sub_add_et")
            add_desc = st.text_area(
                "Açıklama / Kök Neden:*",
                value="",
                placeholder="Örn: TEİAŞ TM çalışması — fider açması, koruma rölesi açma nedeni...",
                height=80,
                key="sub_add_desc",
            )
            if st.button("💾 Şalt Kaydını Kaydet", type="primary", width="stretch", key="sub_add_save"):
                if not _s_ipa(sel_add_plant):
                    st.error("Bu santral için kayıt yetkiniz yok.")
                    st.stop()
                _s_comb = datetime.datetime.combine(add_sd, add_st)
                _e_comb = datetime.datetime.combine(add_ed, add_et)
                if not add_ong and _e_comb < _s_comb:
                    st.error("Enerji alma zamanı enerji kesme zamanından önce olamaz.")
                elif not add_desc.strip():
                    st.error("Açıklama / kök neden boş bırakılamaz.")
                else:
                    _u_add = st.session_state.get("username") or (st.session_state.get("user") or {}).get("username", "")
                    _rid = upsert_substation_outage({
                        "plant_id": sel_add_plant,
                        "voltage_level": add_volt,
                        "event_category": add_cat,
                        "planned_type": add_pl,
                        "start_ts": _s_comb.strftime("%Y-%m-%d %H:%M:%S"),
                        "end_ts": None if add_ong else _e_comb.strftime("%Y-%m-%d %H:%M:%S"),
                        "is_ongoing": bool(add_ong),
                        "status": "Aktif" if add_ong else "Tamamlandı",
                        "description": add_desc.strip(),
                        "source": "Şalt Ekranı",
                        "created_by": str(_u_add or ""),
                    })
                    st.session_state["_sub_add_ok_msg"] = f"Şalt kaydı #{_rid} kaydedildi ({sel_add_plant})."
                    st.rerun()

    elif _active_salt_tab == _salt_tab_labels[2]:
        st.info(
            "📌 **Şalt kaydı düzenleme:** Bu sekmeden mevcut kayıtları düzenleyebilir veya kapatabilirsiniz. "
            "Yeni kayıtlar bu sayfadaki **➕ Yeni Şalt Kaydı Ekle** sekmesinden ya da **⚙️ Operasyon Süreçleri → 📝 İşlem Kaydı** "
            "ekranından girilir (İşlem Kaydı üzerinden girilenler otomatik Teams bildirimlidir)."
        )
        if df_raw.empty:
            st.caption("Düzenlenecek kayıt bulunmuyor.")
        else:
            all_ids = df_raw["id"].astype(int).tolist()
            def_eid = st.session_state.get("sub_edit_record_id")
            if def_eid not in all_ids:
                def_eid = all_ids[0]
            sel_eid = st.selectbox(
                "Düzenlenecek Kayıt ID:",
                options=all_ids,
                index=all_ids.index(def_eid),
                format_func=lambda rid: next(
                    f"#{int(r['id'])} · {r['plant_id']} · {str(r['start_ts'])[:16]} — {str(r['description'])[:60]}"
                    for _, r in df_raw.iterrows() if int(r["id"]) == rid
                ),
                key="sub_edit_sel",
            )
            rec = get_substation_outage(int(sel_eid))
            if rec is not None and not _s_ipa(rec.get("plant_id")):
                st.error("Bu santral için kayıt yetkiniz yok.")
                rec = None
            if rec:
                e1, e2, e3 = st.columns(3)
                with e1:
                    new_volt = st.selectbox(
                        "Gerilim Seviyesi:",
                        VOLTAGE_LEVELS,
                        index=VOLTAGE_LEVELS.index(rec["voltage_level"]) if rec["voltage_level"] in VOLTAGE_LEVELS else 0,
                        key=f"sub_e_volt_{sel_eid}",
                    )
                with e2:
                    new_cat = st.selectbox(
                        "Kesinti Kategorisi:",
                        SUBSTATION_CATEGORIES,
                        index=SUBSTATION_CATEGORIES.index(rec["event_category"]) if rec["event_category"] in SUBSTATION_CATEGORIES else 0,
                        key=f"sub_e_cat_{sel_eid}",
                    )
                with e3:
                    new_pl = st.selectbox(
                        "Planlı / Plansız:",
                        PLANNED_TYPES,
                        index=PLANNED_TYPES.index(rec["planned_type"]) if rec["planned_type"] in PLANNED_TYPES else 0,
                        key=f"sub_e_pl_{sel_eid}",
                    )

                s_dt_e = pd.to_datetime(rec["start_ts"], errors="coerce")
                e_dt_e = pd.to_datetime(rec["end_ts"], errors="coerce") if rec.get("end_ts") else pd.Timestamp(now_dt)
                d1, d2 = st.columns(2)
                with d1:
                    ns_date = st.date_input("Enerji Kesme Tarihi:", value=s_dt_e.date() if pd.notna(s_dt_e) else now_dt.date(), format="DD.MM.YYYY", key=f"sub_e_sd_{sel_eid}")
                    ns_time = st.time_input("Enerji Kesme Saati:", value=s_dt_e.time().replace(second=0, microsecond=0) if pd.notna(s_dt_e) else now_dt.time().replace(second=0, microsecond=0), key=f"sub_e_st_{sel_eid}")
                with d2:
                    n_ongoing = st.checkbox("🔴 Kesinti Halen Sürüyor", value=bool(int(rec.get("is_ongoing") or 0)), key=f"sub_e_ong_{sel_eid}")
                    ne_date = st.date_input("Enerji Alma Tarihi:", value=e_dt_e.date() if pd.notna(e_dt_e) else now_dt.date(), format="DD.MM.YYYY", disabled=n_ongoing, key=f"sub_e_ed_{sel_eid}")
                    ne_time = st.time_input("Enerji Alma Saati:", value=e_dt_e.time().replace(second=0, microsecond=0) if pd.notna(e_dt_e) else now_dt.time().replace(second=0, microsecond=0), disabled=n_ongoing, key=f"sub_e_et_{sel_eid}")

                new_desc = st.text_input("Kesinti Açıklaması:", value=rec.get("description", ""), key=f"sub_e_desc_{sel_eid}")
                new_act = st.text_area("Alınan Aksiyon / Not:", value=rec.get("action_taken", ""), height=80, key=f"sub_e_act_{sel_eid}")

                b1, b2 = st.columns([2, 1])
                with b1:
                    if st.button("💾 Değişiklikleri Kaydet", type="primary", width="stretch", key=f"sub_e_save_{sel_eid}"):
                        if not _s_ipa(rec.get("plant_id")):
                            st.error("Bu santral için kayıt yetkiniz yok.")
                            st.stop()
                        s_comb = datetime.datetime.combine(ns_date, ns_time)
                        e_comb = datetime.datetime.combine(ne_date, ne_time)
                        if not n_ongoing and e_comb < s_comb:
                            st.error("Enerji alma zamanı enerji kesme zamanından önce olamaz.")
                        else:
                            rec["voltage_level"] = new_volt
                            rec["event_category"] = new_cat
                            rec["planned_type"] = new_pl
                            rec["start_ts"] = s_comb.strftime("%Y-%m-%d %H:%M:%S")
                            rec["end_ts"] = None if n_ongoing else e_comb.strftime("%Y-%m-%d %H:%M:%S")
                            rec["is_ongoing"] = n_ongoing
                            rec["status"] = "Aktif" if n_ongoing else "Tamamlandı"
                            rec["description"] = new_desc.strip()
                            rec["action_taken"] = new_act.strip()
                            upsert_substation_outage(rec)
                            st.success(f"✅ Şalt kaydı #{sel_eid} güncellendi.")
                            st.rerun()
                with b2:
                    if st.button("🗑️ Kaydı Sil", width="stretch", key=f"sub_e_del_{sel_eid}"):
                        if not _s_ipa(rec.get("plant_id")):
                            st.error("Bu santral için kayıt yetkiniz yok.")
                            st.stop()
                        if delete_substation_outage(int(sel_eid)):
                            st.session_state.pop("sub_edit_record_id", None)
                            st.success(f"Kayıt #{sel_eid} silindi.")
                            st.rerun()


if __name__ == "__main__":
    render()
