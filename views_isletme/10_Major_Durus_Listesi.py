"""
İşletme Modülü — Majör Komponent Duruş Listesi & Event Log Ezme Yönetimi
Borusan EnBW Enerji — Santral İşletme & Operasyon Modülü

Girilen majör duruşlar:
- Ham event.parquet dosyasını bozmadan Arıza/Duruş Analizi, Otomatik Raporlama ve
  Yönetici Özeti ekranlarında çakışan ham event logları otomatik ezer.
- Bitiş tarihi girilmemiş ("Devam Ediyor") kayıtlar otomatik güncel saate uzatılır.
- Kayıp üretim (MWh) SCADA 10-dk rüzgarı + güç eğrisi (yoksa Open-Meteo ERA5) ile hesaplanır.
"""
from __future__ import annotations

import datetime
from typing import List

import pandas as pd
import streamlit as st

from repositories.major_downtime_repo import (
    list_major_downtimes,
    upsert_major_downtime,
)
from services.major_downtime_service import (
    MAJOR_ACTION_TYPES,
    MAJOR_CATEGORIES,
    MAJOR_COMPONENTS,
    MAJOR_EVENT_TYPES,
    compute_major_downtime_loss,
    preview_overridden_events,
    resolve_effective_end,
)


def _normalize_wtg_label(raw: str) -> str:
    """'T01', 'T1', 'WTG1', 'WTG01' gibi etiketleri kanonik 'WTG01' biçimine çevirir."""
    import re
    s = str(raw or "").strip()
    m = re.match(r"^(?:WTG|T)[\s_\-]*0*(\d+)$", s, re.IGNORECASE)
    if m:
        return f"WTG{int(m.group(1)):02d}"
    return s


def _natural_turb_key(s: str):
    import re
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", str(s))]


def _get_plant_turbines(plant_id: str) -> List[str]:
    # 1. Öncelik: daily_summary.parquet içindeki kanonik SCADA/Event türbin adları (WTG01, WTG02, ...)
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

    # 2. Öncelik: turbine_metadata.json içindeki designation ('T01' -> 'WTG01', seri no yerine)
    try:
        from loaders.metadata_loader import load_turbine_metadata
        meta = (st.session_state.get("turbine_metadata") or {}).get(plant_id) or (load_turbine_metadata() or {}).get(plant_id) or {}
        if isinstance(meta, dict) and meta:
            out = []
            for k, v in meta.items():
                des = v.get("designation") if isinstance(v, dict) else None
                lbl = _normalize_wtg_label(des if des else k)
                if lbl and lbl not in out:
                    out.append(lbl)
            if out:
                return sorted(out, key=_natural_turb_key)
    except Exception:
        pass

    # 3. Yedek: master_asset_repo (seri no gelirse designation'a çevrilir)
    try:
        from repositories import master_asset_repo as mrepo
        from services.master_asset_service import ensure_master_assets_seeded
        ensure_master_assets_seeded()
        df_t = mrepo.list_turbines(plant_id=plant_id)
        if not df_t.empty and "turbine_code" in df_t.columns:
            codes = [_normalize_wtg_label(c) for c in df_t["turbine_code"].astype(str).tolist()]
            return sorted(dict.fromkeys(codes), key=_natural_turb_key)
    except Exception:
        pass
    return [f"WTG{i:02d}" for i in range(1, 30)]


def _get_all_plants() -> List[str]:
    try:
        from repositories import master_asset_repo as mrepo
        from services.master_asset_service import ensure_master_assets_seeded
        ensure_master_assets_seeded()
        df_p = mrepo.list_plants()
        if not df_p.empty:
            return df_p["plant_id"].astype(str).tolist()
    except Exception:
        pass
    return st.session_state.get("pc_site_list") or ["2 - Bandirma WPP"]


def render() -> None:
    st.markdown(
        """
        <div style="background: linear-gradient(135deg, #0F2D59 0%, #7f1d1d 100%);
                    padding: 20px 24px; border-radius: 12px; border-left: 5px solid #F47B20;
                    margin-bottom: 20px; box-shadow: 0 4px 16px rgba(15,45,89,0.14);">
            <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;">
                <div>
                    <h2 style="color: #ffffff; margin: 0; font-size: 22px; font-weight: 800;">
                        🛑 Majör Komponent Duruş Listesi
                    </h2>
                    <p style="color: #e2e8f0; margin: 4px 0 0 0; font-size: 13.5px;">
                        Gearbox, Ana Rulman, Jeneratör, Kanat vb. majör arıza duruşları · Seçili aralıktaki ham Event Logları otomatik ezer
                    </p>
                </div>
                <span style="background: rgba(248,113,113,0.22); color: #fecaca; border: 1px solid rgba(252,165,165,0.45);
                             padding: 5px 14px; border-radius: 20px; font-size: 12px; font-weight: 700;">
                    🔁 Raporlama & Event Override Aktif
                </span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    all_plants = _get_all_plants()
    try:
        from utils.role_manager import filter_authorized_plants, has_all_plants_access
    except Exception:
        def filter_authorized_plants(plants, role=None, user_plant=None):
            return list(plants or [])

        def has_all_plants_access(role=None, user_plant=None):
            return True
    all_plants = filter_authorized_plants(all_plants)
    can_see_all = has_all_plants_access()
    _sel_plant = st.session_state.get("selected_plant")
    default_plant = _sel_plant if _sel_plant in all_plants else (all_plants[0] if all_plants else "2 - Bandirma WPP")
    user_role = (st.session_state.get("user") or {}).get("role", "")
    curr_user = st.session_state.get("username") or (st.session_state.get("user") or {}).get("name", "")

    # Kalıcı işlem sonucu penceresi (rerun sonrası da görünür).
    from views.components.upload_overlay import (
        render_pending_action_result_modal,
        render_upload_overlay,
        set_action_result_modal,
    )

    render_pending_action_result_modal(
        "_major_modal_result",
        dialog_title="Majör Duruş İşlem Sonucu",
        close_key="btn_close_major_result_modal",
    )

    df_all = list_major_downtimes(plant_id=None, include_archived=False)
    try:
        from utils.role_manager import filter_df_by_authorized_plants
        df_all = filter_df_by_authorized_plants(df_all, "plant_id")
    except Exception:
        pass
    if not all_plants:
        st.warning("Yetkili olduğunuz santral bulunamadı.")
        st.stop()
    now_dt = datetime.datetime.now()

    # 1. Üst Özet KPI Şeridi (Majör Duruş ve Majör Kısıtlama ayrı)
    n_stop = 0
    n_derate = 0
    n_ongoing_stop = 0
    n_ongoing_derate = 0
    stop_hours = 0.0
    derate_hours = 0.0
    tot_mwh = 0.0
    if not df_all.empty:
        for _, r in df_all.iterrows():
            ev_type = str(r.get("event_type") or "Tam Duruş").strip()
            is_derate = (ev_type == "Güç Kısıtı (Derate)")
            is_open = int(r.get("is_ongoing") or 0) == 1
            s_ts = pd.to_datetime(r["start_ts"])
            e_ts = resolve_effective_end(r.to_dict(), now_dt=now_dt)
            hrs = max(0.0, (e_ts - s_ts).total_seconds() / 3600.0)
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
            m_val = r.get("manual_lost_kwh")
            if pd.notna(m_val):
                tot_mwh += float(m_val) / 1000.0
            else:
                tot_mwh += float(r.get("computed_lost_kwh") or 0.0) / 1000.0

    n_ongoing = n_ongoing_stop + n_ongoing_derate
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
    k5.metric("📉 Toplam Kayıp Üretim", f"{tot_mwh:,.1f} MWh")

    tab_list, tab_add, tab_edit = st.tabs(
        [
            "📋 Aktif & Geçmiş Majör Duruşlar",
            "➕ Yeni Majör Duruş Ekle",
            "✏️ Majör Duruş Düzenle & Yönet",
        ]
    )

    with tab_list:
        from views.components.major_downtime_charts import render_major_filters_and_charts

        df_view = render_major_filters_and_charts(df_all, now_dt=now_dt)

        if df_view.empty:
            st.info("Seçili kriterlere uygun majör duruş kaydı bulunmuyor. **➕ Yeni Majör Duruş Ekle** sekmesinden ekleyebilirsiniz.")
            st.session_state.pop("md_list_excel_buf", None)
            st.session_state.pop("md_list_excel_sig", None)
        else:
            from views.components.major_downtime_export import (
                build_major_display_rows,
                build_major_downtime_excel_bytes,
            )

            disp_rows = build_major_display_rows(df_view, now_dt)
            df_disp = pd.DataFrame(disp_rows)
            st.dataframe(df_disp, width="stretch", hide_index=True)

            # RAM korumalı lazy Excel: önce üret butonu, yalnızca basılınca üret + tamponla.
            _sig_src = ",".join(str(r.get("ID")) for r in disp_rows)
            import hashlib as _hl

            _sig = _hl.md5(_sig_src.encode("utf-8")).hexdigest()
            if st.session_state.get("md_list_excel_sig") != _sig:
                st.session_state.pop("md_list_excel_buf", None)
                st.session_state.pop("md_list_excel_sig", None)
            if st.button("📥 Excel Dosyası Oluştur", width="stretch", key="md_list_excel_build"):
                with st.spinner("Excel hazırlanıyor..."):
                    _buf = build_major_downtime_excel_bytes(df_disp)
                st.session_state["md_list_excel_buf"] = _buf
                st.session_state["md_list_excel_sig"] = _sig
            _buf_done = st.session_state.get("md_list_excel_buf")
            if _buf_done and st.session_state.get("md_list_excel_sig") == _sig:
                st.download_button(
                    "⬇️ Excel'i İndir (.xlsx)",
                    data=_buf_done,
                    file_name=f"major_durus_listesi_{datetime.datetime.now():%Y%m%d_%H%M}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    width="stretch",
                    key="md_list_excel_dl",
                )

    with tab_add:
        st.caption("Yeni majör duruş kaydı oluşturun. Kayıt sonrası kayıp, 4 kademeli motorla otomatik hesaplanır.")
        p_default = default_plant if default_plant in all_plants else all_plants[0]
        c_sel1, c_sel2 = st.columns(2)
        with c_sel1:
            sel_plant = st.selectbox(
                "Santral*",
                all_plants,
                index=all_plants.index(p_default) if p_default in all_plants else 0,
                disabled=len(all_plants) <= 1,
                key="md_form_plant",
            )
        plant_turbs = _get_plant_turbines(sel_plant)
        t_default = plant_turbs[0] if plant_turbs else "WTG01"
        with c_sel2:
            sel_turbine = st.selectbox(
                "Türbin*",
                plant_turbs,
                index=plant_turbs.index(t_default) if t_default in plant_turbs else 0,
                key=f"md_form_turbine_{sel_plant}",
            )

        c_comp1, c_comp2, c_comp3, c_comp4 = st.columns([1.3, 1.1, 1.0, 1.1])
        with c_comp1:
            comp_def = MAJOR_COMPONENTS[0]
            custom_comp_def = ""
            sel_comp = st.selectbox("Majör Komponent*", MAJOR_COMPONENTS, index=MAJOR_COMPONENTS.index(comp_def), key="md_form_comp")
        with c_comp2:
            act_def = "Komponent Değişimi"
            if act_def not in MAJOR_ACTION_TYPES:
                act_def = MAJOR_ACTION_TYPES[0]
            sel_action_type = st.selectbox("Müdahale Türü*", MAJOR_ACTION_TYPES, index=MAJOR_ACTION_TYPES.index(act_def), key="md_form_atype")
        with c_comp3:
            cat_def = MAJOR_CATEGORIES[0]
            sel_cat = st.selectbox("Raporlama Kategorisi*", MAJOR_CATEGORIES, index=MAJOR_CATEGORIES.index(cat_def), key="md_form_cat")
        with c_comp4:
            et_def = "Tam Duruş"
            if et_def not in MAJOR_EVENT_TYPES:
                et_def = MAJOR_EVENT_TYPES[0]
            sel_event_type = st.selectbox("Kayıt Tipi*", MAJOR_EVENT_TYPES, index=MAJOR_EVENT_TYPES.index(et_def), key="md_form_etype")

        custom_comp_desc = ""
        if sel_comp == "Diğer Majör Komponent":
            custom_comp_desc = st.text_input(
                "Diğer Majör Komponent Açıklaması*",
                value=custom_comp_def,
                placeholder="Örn: Hidrolik güç ünitesi, slip ring, soğutma pompası, rotor kilidi vb.",
                key="md_form_custom_comp",
            )

        is_derate_mode = sel_event_type != "Tam Duruş"
        power_limit_kw = None
        if is_derate_mode:
            lim_def = 2750.0
            power_limit_kw = st.number_input(
                "⚡ Güç Kısıtı Limiti (kW)*",
                min_value=0.0,
                max_value=15000.0,
                value=lim_def,
                step=50.0,
                help="Türbinin kısıtlandığı üst güç sınırı (örn. 2750 kW, 2000 kW). Kayıp = max(0, P_eğri - Limit) olarak hesaplanır; duruş saati ve Event Log ezilmez.",
                key="md_form_plimit_kw",
            )

        def_start_dt = (now_dt - datetime.timedelta(days=3)).replace(minute=0, second=0, microsecond=0)

        c_dt1, c_dt2, c_dt3 = st.columns([1.2, 1.2, 1.0])
        with c_dt1:
            s_date = st.date_input("Başlangıç Tarihi*", value=def_start_dt.date(), format="DD.MM.YYYY", key="md_form_sdate")
            s_time = st.time_input("Başlangıç Saati*", value=def_start_dt.time(), key="md_form_stime")
        _add_edate_key = "md_form_edate"
        if _add_edate_key not in st.session_state:
            st.session_state[_add_edate_key] = None
        with c_dt2:
            from views.components.major_downtime_edit_tab import _clear_date_key as _clear_add_date

            _add_ecol, _add_ccol = st.columns([4, 1], vertical_alignment="bottom")
            with _add_ecol:
                e_date = st.date_input("Bitiş Tarihi (Boş = Devam Ediyor)", value=None, format="DD.MM.YYYY", key=_add_edate_key)
            with _add_ccol:
                st.button(
                    "✖️ Temizle",
                    key="md_form_cleardate",
                    disabled=(st.session_state.get(_add_edate_key) is None),
                    on_click=_clear_add_date,
                    args=(_add_edate_key,),
                    width="stretch",
                    help="Bitiş tarihini temizler; kayıt 'Devam Ediyor' durumuna geçer.",
                )
            e_time = st.time_input("Bitiş Saati", value=datetime.time(0, 0), disabled=e_date is None, key="md_form_etime")
            if e_date is None:
                st.caption("Bitiş tarihi boş bırakıldığında kayıt tabloda **🔴 Devam Ediyor (Güncel)** olarak görünür.")
        with c_dt3:
            def_man = ""
            manual_mwh_str = st.text_input(
                "Manuel Kayıp MWh (Opsiyonel)",
                value=def_man,
                help="Boş bırakırsanız seçili aralıktaki SCADA / Open-Meteo rüzgarı + güç eğrisinden otomatik hesaplanır.",
                key="md_form_manual_mwh",
            )

        damage_reason = st.text_input(
            "Hasar / Duruş Nedeni (Raporlarda Görünecek Metin)*",
            value="",
            placeholder="Örn: Gearbox yüksek hızlı şaft rulman hasarı — vinç değişimi bekleniyor",
            key="md_form_reason",
        )
        notes = st.text_area(
            "Operasyon / Parça Tedarik Notları (Opsiyonel)",
            value="",
            height=80,
            key="md_form_notes",
        )

        from views.components.major_downtime_edit_tab import resolve_end_from_inputs as _resolve_end

        start_ts = pd.Timestamp(datetime.datetime.combine(s_date, s_time))
        is_ongoing, end_ts, db_end_str = _resolve_end(e_date, e_time, now_dt)

        # Kaydetmeden önce çakışan/ezilecek ham event önizlemesi + tahmini kayıp önizlemesi
        if end_ts > start_ts:
            calc_prev = compute_major_downtime_loss(
                sel_plant, sel_turbine, start_ts, end_ts, power_limit_kw=power_limit_kw if is_derate_mode else None,
                allow_remote_fetch=False,
            )
            if is_derate_mode:
                st.info(
                    f"⚡ **Güç Kısıtı Önizlemesi ({(end_ts - start_ts).total_seconds()/3600.0:,.1f} saat · Limit: {power_limit_kw:g} kW):** "
                    f"Otomatik Hesaplanan Derate Kaybı = **{calc_prev['lost_kwh']/1000.0:,.2f} MWh** (`{calc_prev['source']}`, kapsama %{calc_prev['coverage_pct']:.0f}). "
                    f"*(Türbin çalıştığı için ham duruş event logları ezilmez ve Availability bozulmaz.)*"
                )
            else:
                df_ov = preview_overridden_events(sel_plant, sel_turbine, start_ts, end_ts)
                ov_cnt = len(df_ov)
                ov_hours = (df_ov["Duration (Min)"].sum() / 60.0) if (not df_ov.empty and "Duration (Min)" in df_ov.columns) else 0.0
                st.info(
                    f"📊 **Tam Duruş Önizlemesi ({(end_ts - start_ts).total_seconds()/3600.0:,.1f} saat):** "
                    f"Otomatik Hesaplanan Kayıp = **{calc_prev['lost_kwh']/1000.0:,.2f} MWh** (`{calc_prev['source']}`, kapsama %{calc_prev['coverage_pct']:.0f}) · "
                    f"Ezilecek Ham Event Sayısı = **{ov_cnt}** ({ov_hours:,.1f} saat)."
                )
                if not df_ov.empty:
                    with st.expander(f"🔍 Bu aralıkta ezilecek {ov_cnt} adet ham Event Log kaydını gör", expanded=False):
                        show_cols = [c for c in ("Time from", "Time to", "Category", "Event", "Event text", "Duration (Min)", "Calculated Lost kWh (IEC)") if c in df_ov.columns]
                        st.dataframe(df_ov[show_cols], width="stretch", hide_index=True)
        else:
            st.warning("⚠️ Bitiş tarih/saati başlangıçtan büyük olmalıdır.")

        if st.button("💾 Majör Duruş Kaydını Kaydet", type="primary", width="stretch", key="md_btn_save"):
            try:
                from utils.role_manager import is_plant_authorized
                _allowed_save = bool(is_plant_authorized(sel_plant))
            except Exception:
                _allowed_save = False
            if not _allowed_save:
                st.error("Bu santral için kayıt yetkiniz yok.")
                st.stop()
            elif end_ts <= start_ts:
                st.error("Bitiş zamanı başlangıçtan sonra olmalıdır.")
            elif sel_comp == "Diğer Majör Komponent" and not custom_comp_desc.strip():
                st.error("Lütfen 'Diğer Majör Komponent' için komponent açıklamasını giriniz.")
            elif not damage_reason.strip():
                st.error("Lütfen hasar / duruş nedenini giriniz.")
            else:
                final_comp = (
                    f"Diğer Majör Komponent: {custom_comp_desc.strip()}"
                    if sel_comp == "Diğer Majör Komponent"
                    else sel_comp
                )
                manual_kwh = None
                if manual_mwh_str.strip():
                    try:
                        manual_kwh = float(manual_mwh_str.replace(",", ".")) * 1000.0
                    except ValueError:
                        st.error("Manuel Kayıp MWh geçerli bir sayı olmalıdır.")
                        return

                calc_hours = max(0.0, (end_ts - start_ts).total_seconds() / 3600.0)
                overlay_slot = st.empty()
                try:
                    render_upload_overlay(
                        overlay_slot,
                        "⏳ Üretim Kaybı Hesaplanıyor...",
                        f"{sel_plant} / {sel_turbine} — SCADA → Komşu → Open-Meteo → Arşiv 4 kademeli motor çalışıyor...",
                    )
                    calc_res = compute_major_downtime_loss(
                        sel_plant, sel_turbine, start_ts, end_ts, power_limit_kw=power_limit_kw if is_derate_mode else None,
                        allow_remote_fetch=True,
                    )
                    saved_id = upsert_major_downtime(
                        {
                            "id": None,
                            "plant_id": sel_plant,
                            "turbine": sel_turbine,
                            "component": final_comp,
                            "category": sel_cat,
                            "event_type": sel_event_type,
                            "action_type": sel_action_type,
                            "power_limit_kw": power_limit_kw if is_derate_mode else None,
                            "damage_reason": damage_reason.strip(),
                            "start_ts": start_ts.strftime("%Y-%m-%d %H:%M:%S"),
                            "end_ts": db_end_str,
                            "is_ongoing": is_ongoing,
                            "manual_lost_kwh": manual_kwh,
                            "computed_lost_kwh": calc_res["lost_kwh"],
                            "loss_source": "Manuel Giriş" if manual_kwh is not None else calc_res["source"],
                            "notes": notes.strip(),
                            "status": "Aktif" if is_ongoing else "Tamamlandı",
                            "created_by": str(curr_user),
                        }
                    )
                    st.session_state.pop("df_event", None)
                    st.session_state.pop(_add_edate_key, None)
                    try:
                        from audit_logger import log_activity
                        log_activity(
                            modul="Santral İşletme & Operasyon",
                            menu="Majör Komponent Duruş Listesi",
                            sekme="Duruş Kaydı",
                            islem_tipi="➕ Veri Ekleme",
                            detay=f"Majör duruş #{saved_id}: {sel_turbine} / {final_comp} — {damage_reason.strip()}",
                            saha=sel_plant,
                            etkilenen_alan=f"Majör Duruş ({sel_turbine})",
                        )
                    except Exception:
                        pass
                    _cov_txt = calc_res.get("coverage_pct")
                    _cov_txt = f", Kapsama %{_cov_txt:.0f}" if _cov_txt is not None else ""
                    set_action_result_modal(
                        "_major_modal_result",
                        "success",
                        f"Kayıt #{saved_id} Başarıyla Kaydedildi",
                        detail=(
                            f"**Santral / Türbin:** {sel_plant} / {sel_turbine}\n\n"
                            f"**Durum / Tarih:** {'🔴 Devam Ediyor' if is_ongoing else 'Tamamlandı'} "
                            f"({start_ts:%d.%m.%Y %H:%M} → {'Güncel' if is_ongoing else end_ts.strftime('%d.%m.%Y %H:%M')})\n\n"
                            f"**Süre:** {calc_hours:,.1f} saat\n\n"
                            f"**Hesaplanan Kayıp:** {calc_res['lost_kwh']/1000.0:,.1f} MWh "
                            f"(`{calc_res['source']}`{_cov_txt})"
                        ),
                    )
                except Exception as ex:
                    set_action_result_modal(
                        "_major_modal_result",
                        "error",
                        "Majör Duruş Kaydı Oluşturulamadı",
                        detail=f"Hata detayı: `{ex}`",
                    )
                finally:
                    overlay_slot.empty()
                st.rerun()


    with tab_edit:
        from views.components.major_downtime_edit_tab import render_major_edit_tab

        render_major_edit_tab(all_plants, default_plant, str(curr_user), now_dt)


if __name__ == "__main__":
    render()
