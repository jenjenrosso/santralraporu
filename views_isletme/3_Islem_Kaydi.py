"""
Santral İşletme & Operasyon — Santral İşlem Kaydı & Olay Takip Portalı
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu
"""
from __future__ import annotations

import datetime
import logging
import os
from typing import Any, List

import pandas as pd
import streamlit as st

from audit_logger import log_activity
from navigation.sidebar import render_page_header_with_plant
from services.operation_log_service import (
    get_operations_file,
    load_operation_logs,
    save_operation_logs,
    sync_linked_records_on_create,
    sync_linked_records_on_update,
)
from teams_notifier import get_teams_config, save_teams_config, send_teams_operation_notification
from theme import inject_corporate_css, render_metric_card
from utils.role_manager import has_all_plants_access

logger = logging.getLogger(__name__)


def _sonraki_islem_no(op_data) -> int:
    """Silme sonrası çakışmayı önlemek için mevcut en büyük sayısal ID + 1.

    Kayıt ID biçimi `ISL-YYYY-NNN` olduğundan yalnızca sondaki sayıya bakılır;
    bozuk ID'ler atlanır. Liste boşsa 1 döner.
    """
    en_yuksek = 0
    for _k in (op_data or []):
        try:
            _v = int(str((_k or {}).get("id", "")).split("-")[-1])
        except (TypeError, ValueError):
            continue
        if _v > en_yuksek:
            en_yuksek = _v
    return en_yuksek + 1

DEFAULT_SYSTEM_CHOICES: List[str] = [
    "Termal Kamera Sistemi",
    "SCADA & Haberleşme Sistemi",
    "İnternet Altyapısı",
    "TEİAŞ Fider & Kesici",
    "Şalt Sahası",
    "Trafo & YG Dağıtım Sistemi",
    "Türbin Ana Kontrolör",
    "Meteoroloji Direği & Anemometre",
    "Yangın Algılama & Söndürme",
    "Çevre Güvenlik & CCTV",
    "İç İhtiyaç Jeneratörü & UPS",
    "Ölçü Hücresi & Sayaçlar",
]

DEFAULT_EVENT_CHOICES: List[str] = [
    "Arıza",
    "🛑 Majör Komponent Hasarı",
    "⚡ Şalt / ENH Kesintisi & Bakımı",
    "Periyodik Bakım",
    "Planlı Duruş",
    "Manevra & Şebeke Kesintisi",
    "Yazılım / Konfigürasyon Güncellemesi",
    "İSG / Emniyet Denetimi",
    "Test & Devreye Alma",
    "İnternet Yedeklilik Testi",
]


def _get_turbines_for_plant(plant_id: str) -> List[str]:
    """Seçili santralin WTG01..WTGxx türbin kodlarını döner."""
    try:
        meta = (st.session_state.get("turbine_metadata", {}) or {}).get(plant_id, {}) or {}
        if not meta:
            from data_processor import load_turbine_metadata
            meta = (load_turbine_metadata() or {}).get(plant_id, {}) or {}
        if meta:
            from loaders.metadata_loader import canonical_turbine_code
            codes = [canonical_turbine_code(meta, k) for k in meta.keys()]
            codes = [c for c in codes if c]
            if codes:
                return sorted(dict.fromkeys(codes))
            return sorted(meta.keys())
    except Exception:
        pass
    try:
        from repositories import master_asset_repo as mrepo
        from services.master_asset_service import ensure_master_assets_seeded
        ensure_master_assets_seeded()
        df_t = mrepo.list_turbines(plant_id=plant_id)
        if not df_t.empty and "turbine_code" in df_t.columns:
            return sorted(df_t["turbine_code"].astype(str).tolist())
    except Exception:
        pass
    return [f"WTG{i:02d}" for i in range(1, 30)]


def _save_operations_ui(logs_file: str, data: list) -> bool:
    try:
        return save_operation_logs(data, logs_file=logs_file)
    except Exception as ex:
        st.error(f"İşlem kayıtları kaydedilemedi: {ex}")
        return False


def _highlight_op_status(val: Any) -> str:
    s = str(val)
    if "🔴" in s or "Aktif" in s:
        return "background-color: #fee2e2; color: #991b1b; font-weight: bold;"
    if "🟡" in s or "Bekleniyor" in s or "Planlandı" in s:
        return "background-color: #fef3c7; color: #92400e; font-weight: bold;"
    if "🟢" in s or "Pasif" in s or "Tamamlandı" in s:
        return "background-color: #dcfce7; color: #166534; font-weight: bold;"
    return ""


def _resolve_session_role(role) -> str:
    """Oturumda rol yoksa/boşsa en düşük salt-okunur rol döner (fail-safe).

    Varsayılan 'Sistem Yöneticisi' olsaydı boş oturumda Teams yönetim sekmesi açılırdı.
    """
    r = str(role or "").strip()
    return r or "İzleyici"


def render(*args, **kwargs) -> None:
    inject_corporate_css()
    render_page_header_with_plant(
        "Santral İşlem Kaydı & Olay Takip Portalı",
        "Santral sistemleri, arıza, bakım, planlı duruş ve operasyonel aksiyonların gerçek zamanlı takibi",
        "📝",
    )

    logs_file = get_operations_file()
    logged_user = st.session_state.get("user", {}) or {}
    user_name = logged_user.get("name", "Mehmet Sait Karaoğlu")
    user_role = _resolve_session_role(logged_user.get("role"))
    user_plant = logged_user.get("plant", "Tümü")
    is_multi_plant_user = has_all_plants_access(user_role, user_plant)

    try:
        from config.plant_registry import get_default_plant_id, list_plant_ids
        plant_list = list_plant_ids() or [get_default_plant_id()]
    except Exception:
        plant_list = [user_plant] if user_plant else ["2 - Bandirma WPP"]

    op_data = load_operation_logs(logs_file=logs_file)

    # 1. Üst KPI Şeridi
    if op_data:
        df_scope = pd.DataFrame(op_data)
        if not is_multi_plant_user:
            df_scope = df_scope[df_scope["santral"] == user_plant]
        total_ops = len(df_scope)
        active_ops = int(df_scope["durum"].astype(str).str.contains("Aktif", na=False).sum())
        pending_ops = int(df_scope["durum"].astype(str).str.contains("Bekleniyor|Planlandı", na=False).sum())
        passive_ops = int(df_scope["durum"].astype(str).str.contains("Pasif|Tamamlandı", na=False).sum())
    else:
        total_ops = active_ops = pending_ops = passive_ops = 0

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_metric_card("Toplam İşlem Kaydı", f"{total_ops}", "adet", "blue")
    with k2:
        render_metric_card("🔴 Aktif Olaylar", f"{active_ops}", "müdahale sürüyor", "red" if active_ops > 0 else "green")
    with k3:
        render_metric_card("🟡 İşlem Bekleyenler", f"{pending_ops}", "parça/ekip bekliyor", "orange" if pending_ops > 0 else "green")
    with k4:
        render_metric_card("🟢 Pasif / Tamamlanan", f"{passive_ops}", "çözüldü", "green")

    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    # 2. Yatay Sekmeler (yalnızca aktif sekme çalışır)
    from theme import render_horizontal_tabs as _op_htabs
    is_sys_admin = (str(user_role).strip() == "Sistem Yöneticisi")
    _op_tab_labels = [
        "📋 Aktif & Geçmiş İşlem Kayıtları",
        "➕ Yeni İşlem Ekle / Durum Güncelle",
    ]
    if is_sys_admin:
        _op_tab_labels.append("⚙️ Teams Bildirim Ayarları")
    _active_op_tab = _op_htabs(_op_tab_labels, key="islem_kaydi_active_tab")
    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    # SEKME 1: AKTİF & GEÇMİŞ İŞLEM KAYITLARI
    if _active_op_tab == _op_tab_labels[0]:
        extra_systems = sorted(
            {str(o.get("sistem", "")).strip() for o in op_data if str(o.get("sistem", "")).strip() and str(o.get("sistem", "")).strip() not in DEFAULT_SYSTEM_CHOICES}
        )
        c_f1, c_f2, c_f3, c_f4 = st.columns(4)
        with c_f1:
            if is_multi_plant_user:
                selected_santral = st.selectbox("🏭 Santral / Saha:", options=["Tüm Santraller"] + plant_list, index=0, key="op_flt_santral")
            else:
                selected_santral = user_plant
                st.selectbox("🏭 Santral / Saha:", options=[user_plant], index=0, disabled=True, key="op_flt_santral_locked")
        with c_f2:
            selected_sistem = st.selectbox("⚙️ Sistem / Ekipman:", ["Tüm Sistemler"] + DEFAULT_SYSTEM_CHOICES + extra_systems, index=0, key="op_flt_sistem")
        with c_f3:
            selected_olay = st.selectbox("⚡ Olay Türü:", ["Tüm Olay Türleri"] + DEFAULT_EVENT_CHOICES, index=0, key="op_flt_olay")
        with c_f4:
            selected_durum = st.selectbox("📌 İşlem Durumu:", ["Tüm Durumlar", "🔴 Aktif", "🟡 İşlem Bekleniyor", "🟢 Pasif (Tamamlandı)"], index=0, key="op_flt_durum")

        df_filtered = pd.DataFrame(op_data) if op_data else pd.DataFrame()
        if not df_filtered.empty:
            if not is_multi_plant_user:
                df_filtered = df_filtered[df_filtered["santral"] == user_plant]
            elif selected_santral != "Tüm Santraller":
                df_filtered = df_filtered[df_filtered["santral"] == selected_santral]
            if selected_sistem != "Tüm Sistemler":
                df_filtered = df_filtered[df_filtered["sistem"] == selected_sistem]
            if selected_olay != "Tüm Olay Türleri":
                df_filtered = df_filtered[df_filtered["olay"] == selected_olay]
            if selected_durum != "Tüm Durumlar":
                df_filtered = df_filtered[df_filtered["durum"].astype(str).str.contains(selected_durum.split(" ")[-1], na=False)]

        st.caption(f"Toplam **{len(df_filtered)}** işlem kaydı listeleniyor. *(Tabloda bir satıra tıklayarak tam açıklamayı ve çözüm raporunu hemen altta okuyabilirsiniz.)*")

        if df_filtered.empty:
            st.info("Seçilen kriterlere uygun işlem kaydı bulunmuyor. **➕ Yeni İşlem Ekle / Durum Güncelle** sekmesinden yeni kayıt başlatabilirsiniz.")
        else:
            table_rows = [
                {
                    "Kayıt No": r.get("id", "-"),
                    "Santral": r.get("santral", "-"),
                    "Sistem": r.get("sistem", "-"),
                    "Olay": r.get("olay", "-"),
                    "Başlangıç Zamanı": r.get("baslangic_tarihi", "-"),
                    "Bitiş Zamanı": r.get("bitis_tarihi") or "— Devam Ediyor —",
                    "Açıklama / İlk Tespit": r.get("aciklama", "-"),
                    "Durum": r.get("durum", "🔴 Aktif"),
                    "Alınan Aksiyon / Çözüm Raporu": r.get("kapanis_aksiyonu") or "— Henüz Kapanmadı —",
                    "Sorumlu": f"{r.get('kaydeden', '-')} / {r.get('kapatan', '-')}" if r.get("kapatan") else str(r.get("kaydeden", "-")),
                }
                for _, r in df_filtered.iterrows()
            ]
            df_show = pd.DataFrame(table_rows)

            clicked_qid = None
            styled_df = df_show.style.map(_highlight_op_status, subset=["Durum"]).set_properties(**{"border": "1px solid #e2e8f0"})
            sel_evt = st.dataframe(
                styled_df, width="stretch", hide_index=True, on_select="rerun", selection_mode="single-row", key="op_records_table",
                column_config={
                    "Kayıt No": st.column_config.TextColumn("Kayıt No", width="small"),
                    "Olay": st.column_config.TextColumn("Olay", width="small"),
                    "Açıklama / İlk Tespit": st.column_config.TextColumn("Açıklama / İlk Tespit", width="large"),
                    "Alınan Aksiyon / Çözüm Raporu": st.column_config.TextColumn("Alınan Aksiyon / Çözüm Raporu", width="large"),
                },
            )
            try:
                sel_rows = sel_evt.selection.rows if (sel_evt and sel_evt.selection) else []
                if sel_rows:
                    clicked_qid = table_rows[sel_rows[0]]["Kayıt No"]
            except Exception:
                clicked_qid = None

            st.markdown("#### 🔍 Seçili Kayıt Detayı & Hızlı İşlem")
            quick_ids = df_show["Kayıt No"].tolist()
            if clicked_qid and clicked_qid in quick_ids:
                st.session_state["op_quick_sel_id"] = clicked_qid
            elif "op_quick_sel_id" in st.session_state and st.session_state["op_quick_sel_id"] not in quick_ids:
                st.session_state["op_quick_sel_id"] = quick_ids[0]

            c_act1, c_act2, c_act3 = st.columns([2.6, 1.4, 1.3])
            with c_act1:
                sel_quick_id = st.selectbox(
                    "Güncellenecek / Kapatılacak Kayıt:",
                    options=quick_ids,
                    format_func=lambda qid: next(f"{row['Kayıt No']} · {row['Santral']} / {row['Sistem']} ({row['Durum']})" for row in table_rows if row["Kayıt No"] == qid),
                    key="op_quick_sel_id",
                    label_visibility="collapsed",
                )
            with c_act2:
                if st.button("🔄 Güncelleme Formuna Yükle", width="stretch", key="op_btn_load_update"):
                    st.session_state["_op_pending_manage_mode"] = "🔄 Mevcut İşlemi Güncelle / Kapat"
                    st.session_state["_op_pending_edit_id"] = sel_quick_id
                    st.session_state["islem_kaydi_active_tab"] = _op_tab_labels[1]
                    st.rerun()
            with c_act3:
                st.download_button(
                    "📥 CSV İndir",
                    data=df_show.to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"Santral_Islem_Kayitlari_{datetime.date.today().strftime('%Y%m%d')}.csv",
                    mime="text/csv",
                    width="stretch",
                    key="op_btn_dl_csv",
                )

            det_row = next((r for r in table_rows if r["Kayıt No"] == sel_quick_id), None)
            if det_row:
                st.markdown(
                    f"""
                    <div style='background:#ffffff; border:1px solid #cbd5e1; border-left:4px solid #007BC0; border-radius:8px; padding:12px 16px; margin-top:8px;'>
                        <div style='font-size:13px; font-weight:700; color:#0f172a; margin-bottom:6px;'>📄 {det_row['Kayıt No']} · {det_row['Santral']} — {det_row['Sistem']} ({det_row['Olay']}) · {det_row['Durum']}</div>
                        <div style='font-size:13px; color:#1e293b; line-height:1.55; white-space:pre-wrap; margin-bottom:8px;'><strong>📝 Açıklama / İlk Tespit:</strong> {det_row['Açıklama / İlk Tespit']}</div>
                        <div style='font-size:13px; color:#1e293b; line-height:1.55; white-space:pre-wrap;'><strong>✅ Alınan Aksiyon / Çözüm Raporu:</strong> {det_row['Alınan Aksiyon / Çözüm Raporu']}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

    # SEKME 2: YENİ İŞLEM EKLE / DURUM GÜNCELLE
    elif _active_op_tab == _op_tab_labels[1]:
        _pmode = st.session_state.pop("_op_pending_manage_mode", None)
        if _pmode in ("➕ Yeni İşlem Kaydı Başlat", "🔄 Mevcut İşlemi Güncelle / Kapat"):
            st.session_state["op_manage_mode_radio"] = _pmode

        manage_mode = st.radio(
            "İşlem Türü:",
            ["➕ Yeni İşlem Kaydı Başlat", "🔄 Mevcut İşlemi Güncelle / Kapat"],
            horizontal=True,
            key="op_manage_mode_radio",
        )
        st.markdown("<div style='margin-bottom: 8px;'></div>", unsafe_allow_html=True)

        if manage_mode == "➕ Yeni İşlem Kaydı Başlat":
            nver = st.session_state.setdefault("_op_new_ver", 0)
            f_c1, f_c2 = st.columns(2)
            with f_c1:
                if is_multi_plant_user:
                    active_sel_plant = st.session_state.get("selected_plant")
                    def_p_idx = plant_list.index(active_sel_plant) if active_sel_plant in plant_list else 0
                    new_op_santral = st.selectbox("🏭 Santral / Saha:", plant_list, index=def_p_idx, key=f"op_new_santral_{nver}")
                else:
                    new_op_santral = user_plant
                    st.text_input("🏭 Santral / Saha:", value=user_plant, disabled=True, key=f"op_new_santral_ro_{nver}")

                sistem_opts = DEFAULT_SYSTEM_CHOICES + ["-- Yeni / Diğer Sistem Yaz --"]
                sel_sistem_choice = st.selectbox("⚙️ Sistem / Ekipman:", sistem_opts, key=f"op_new_sys_{nver}")
                if sel_sistem_choice == "-- Yeni / Diğer Sistem Yaz --":
                    new_sistem_text = st.text_input("Yeni Sistem / Ekipman Adı*:", placeholder="Örn: Pitch Akü Grubu, Trafo Soğutma Fanı...", key=f"op_new_sys_custom_{nver}")
                else:
                    new_sistem_text = sel_sistem_choice

                new_olay_type = st.selectbox("⚡ Olay Türü:", DEFAULT_EVENT_CHOICES, key=f"op_new_olay_{nver}")
                init_status_choice = st.radio("📌 Başlangıç Durumu:", ["🔴 Aktif", "🟡 İşlem Bekleniyor"], horizontal=True, key=f"op_new_status_{nver}")

            with f_c2:
                now_dt = datetime.datetime.now()
                d_col1, d_col2 = st.columns(2)
                with d_col1:
                    start_date_val = st.date_input("📅 Başlangıç Tarihi:", value=now_dt.date(), format="DD.MM.YYYY", key=f"op_new_sdate_{nver}")
                with d_col2:
                    start_time_val = st.time_input("🕐 Başlangıç Saati:", value=now_dt.time().replace(second=0, microsecond=0), key=f"op_new_stime_{nver}")
                start_full_str = f"{start_date_val.strftime('%Y-%m-%d')} {start_time_val.strftime('%H:%M')}"

                new_op_notes = st.text_area("📝 Açıklama / Kök Neden & İlk Tespit*:", placeholder="Olayın nasıl meydana geldiği, alarm kodları, ilk belirtiler ve saha gözlemleri...", height=105, key=f"op_new_notes_{nver}")
                new_op_doc = st.file_uploader("📎 Fotoğraf / Belge Ekle (Opsiyonel):", type=["pdf", "png", "jpg", "jpeg"], key=f"op_new_doc_{nver}")

            is_major_damage = (new_olay_type == "🛑 Majör Komponent Hasarı")
            maj_turbine, maj_comp, maj_custom_comp = None, None, ""
            maj_event_type, maj_action_type, maj_power_limit_kw, maj_manual_mwh_str = "Tam Duruş", "", None, ""

            if is_major_damage:
                from services.major_downtime_service import MAJOR_ACTION_TYPES, MAJOR_COMPONENTS, MAJOR_EVENT_TYPES
                st.markdown("<div style='background:#fef2f2; border-left:4px solid #dc2626; padding:10px 14px; border-radius:6px; margin:8px 0 10px 0; font-size:13px; color:#7f1d1d;'>🛑 <strong>Majör Komponent Hasarı Senkronizasyonu Aktif:</strong> Bu kayıt hem İşlem Kaydı + Teams akışına hem de Majör Duruş Listesi / Yönetici Grafikleri veritabanına otomatik işlenecektir.</div>", unsafe_allow_html=True)
                mc1, mc2, mc3, mc_act = st.columns([0.9, 1.3, 1.0, 1.1])
                with mc1:
                    maj_turbine = st.selectbox("🌀 Türbin*:", _get_turbines_for_plant(new_op_santral), key=f"op_maj_turb_{nver}")
                with mc2:
                    maj_comp = st.selectbox("🔧 Majör Komponent*:", MAJOR_COMPONENTS, key=f"op_maj_comp_{nver}")
                with mc3:
                    maj_event_type = st.selectbox("⚡ Kayıt Tipi*:", MAJOR_EVENT_TYPES, key=f"op_maj_etype_{nver}")
                with mc_act:
                    maj_action_type = st.selectbox("🛠️ Müdahale Türü*:", MAJOR_ACTION_TYPES, key=f"op_maj_atype_{nver}")
                if maj_comp == "Diğer Majör Komponent":
                    maj_custom_comp = st.text_input("Diğer Majör Komponent Açıklaması*:", placeholder="Örn: Hidrolik güç ünitesi, slip ring...", key=f"op_maj_custom_comp_{nver}")
                mc4, mc5 = st.columns(2)
                with mc4:
                    if maj_event_type != "Tam Duruş":
                        maj_power_limit_kw = st.number_input("⚡ Güç Kısıtı Limiti (kW)*:", min_value=0.0, max_value=15000.0, value=2750.0, step=50.0, key=f"op_maj_plim_{nver}")
                with mc5:
                    maj_manual_mwh_str = st.text_input("📉 Manuel Kayıp MWh (Opsiyonel):", value="", help="Boş bırakırsanız SCADA / Open-Meteo rüzgarı + güç eğrisinden otomatik hesaplanır.", key=f"op_maj_man_mwh_{nver}")

            _salt_sys_match = sel_sistem_choice in ("Şalt Sahası", "TEİAŞ Fider & Kesici", "Trafo & YG Dağıtım Sistemi")
            _salt_evt_match = (new_olay_type == "⚡ Şalt / ENH Kesintisi & Bakımı")
            is_substation_sync, sub_volt, sub_cat, sub_planned = False, "154 kV", "ENH / Koruma Rölesi Açması", "Plansız Arıza / Açma"

            if (not is_major_damage) and (_salt_sys_match or _salt_evt_match):
                from repositories.substation_outage_repo import PLANNED_TYPES, SUBSTATION_CATEGORIES, VOLTAGE_LEVELS
                is_substation_sync = st.toggle("⚡ Şalt Arıza Bakım ve Duruş Listesine de İşle (Otomatik Senkron)", value=_salt_evt_match, key=f"op_sub_sync_tgl_{nver}")
                if is_substation_sync:
                    st.markdown("<div style='background:#eff6ff; border-left:4px solid #007BC0; padding:9px 14px; border-radius:6px; margin:6px 0 10px 0; font-size:13px; color:#1e3a8a;'>⚡ <strong>Şalt Arıza Bakım Senkronizasyonu Aktif:</strong> Bu kayıt Şalt Arıza Bakım ve Duruş Listesi arşivine de otomatik işlenecektir.</div>", unsafe_allow_html=True)
                    sc1, sc2, sc3 = st.columns(3)
                    with sc1:
                        sub_volt = st.selectbox("🔌 Gerilim Seviyesi:", VOLTAGE_LEVELS, index=0, key=f"op_sub_volt_{nver}")
                    with sc2:
                        sub_cat = st.selectbox("🏷️ Kesinti Kategorisi:", SUBSTATION_CATEGORIES, index=1, key=f"op_sub_cat_{nver}")
                    with sc3:
                        sub_planned = st.selectbox("⚡ Planlı / Plansız:", PLANNED_TYPES, index=0, key=f"op_sub_pl_{nver}")

            if st.button("💾 Yeni İşlem Kaydını Başlat", type="primary", width="stretch", key=f"op_btn_create_{nver}"):
                if not new_sistem_text or not new_sistem_text.strip():
                    st.error("Lütfen Sistem / Ekipman alanını doldurunuz.")
                elif not new_op_notes or not new_op_notes.strip():
                    st.error("Lütfen Açıklama / İlk Tespit alanını doldurunuz.")
                elif is_major_damage and maj_comp == "Diğer Majör Komponent" and not maj_custom_comp.strip():
                    st.error("Lütfen 'Diğer Majör Komponent' için komponent açıklamasını giriniz.")
                else:
                    manual_kwh_val = None
                    if is_major_damage and maj_manual_mwh_str.strip():
                        try:
                            manual_kwh_val = float(maj_manual_mwh_str.replace(",", ".")) * 1000.0
                        except ValueError:
                            st.error("Manuel Kayıp MWh geçerli bir sayı olmalıdır.")
                            return

                    new_op_id = f"ISL-{datetime.date.today().year}-{_sonraki_islem_no(op_data):03d}"
                    saved_op_doc = ""
                    if new_op_doc is not None:
                        try:
                            doc_dir = os.path.join("data", "ortak", "islem_ekleri")
                            os.makedirs(doc_dir, exist_ok=True)
                            doc_path = os.path.join(doc_dir, f"{new_op_id}_{os.path.basename(new_op_doc.name).replace(' ', '_')}")
                            with open(doc_path, "wb") as _fd:
                                _fd.write(new_op_doc.getvalue())
                            saved_op_doc = doc_path
                        except Exception as _ex_opd:
                            logger.warning("İşlem eki kaydedilemedi: %s", _ex_opd)

                    final_maj_comp = (f"Diğer Majör Komponent: {maj_custom_comp.strip()}" if maj_comp == "Diğer Majör Komponent" else str(maj_comp)) if is_major_damage else ""
                    linked_ids = sync_linked_records_on_create(
                        new_op_id=new_op_id, plant_id=new_op_santral, start_ts=datetime.datetime.combine(start_date_val, start_time_val),
                        notes=new_op_notes.strip(), user_name=str(user_name), is_major_damage=is_major_damage,
                        maj_turbine=maj_turbine, final_maj_comp=final_maj_comp, maj_event_type=maj_event_type,
                        maj_action_type=maj_action_type, maj_power_limit_kw=maj_power_limit_kw, manual_kwh_val=manual_kwh_val,
                        is_substation_sync=is_substation_sync, sub_volt=sub_volt, sub_cat=sub_cat, sub_planned=sub_planned,
                    )
                    linked_major_id = linked_ids["major_downtime_id"]
                    linked_sub_id = linked_ids["substation_outage_id"]
                    if linked_major_id:
                        st.session_state.pop("df_event", None)

                    sys_display = f"{new_sistem_text.strip()} · {maj_turbine} ({final_maj_comp})" if is_major_damage else new_sistem_text.strip()
                    new_record = {
                        "id": new_op_id, "santral": new_op_santral, "sistem": sys_display, "olay": new_olay_type,
                        "baslangic_tarihi": start_full_str, "bitis_tarihi": "", "aciklama": new_op_notes.strip(),
                        "durum": init_status_choice, "kapanis_aksiyonu": "", "kaydeden": f"{user_name} ({user_role})",
                        "kapatan": "", "kapanis_tarihi": "", "ek_belge": saved_op_doc,
                        "major_downtime_id": linked_major_id, "substation_outage_id": linked_sub_id,
                        "turbin": maj_turbine if is_major_damage else "",
                        "major_komponent": final_maj_comp if is_major_damage else "",
                        "major_kayit_tipi": maj_event_type if is_major_damage else "",
                    }
                    op_data.insert(0, new_record)
                    if _save_operations_ui(logs_file, op_data):
                        log_activity(
                            modul="Santral İşletme Modülü", menu="İşlem Kaydı", sekme="Yeni İşlem Başlatma", islem_tipi="➕ Veri Ekleme",
                            detay=f"[{new_op_santral}] {sys_display} ({new_olay_type}) için #{new_op_id} nolu yeni işlem kaydı oluşturuldu"
                            + (f" (Bağlı Majör Duruş #{linked_major_id})." if linked_major_id else (f" (Bağlı Şalt Kaydı #{linked_sub_id})." if linked_sub_id else ".")),
                            saha=new_op_santral, etkilenen_alan=f"İşlem Kaydı #{new_op_id}", yeni_deger=f"{sys_display} — {new_olay_type}",
                        )
                        send_teams_operation_notification(new_record, event_type="OPEN", user_str=f"{user_name} ({user_role})")
                        st.session_state["_op_new_ver"] = nver + 1
                        extra_msg = f" ve Majör Duruş #{linked_major_id} otomatik bağlandı" if linked_major_id else (f" ve Şalt Kaydı #{linked_sub_id} otomatik bağlandı" if linked_sub_id else "")
                        st.success(f"✅ **{new_op_id}** numaralı yeni işlem kaydı başlatıldı{extra_msg}!")
                        st.rerun()

        else:
            valid_ops_for_edit = [op for op in op_data if (is_multi_plant_user or op.get("santral") == user_plant)]
            if not valid_ops_for_edit:
                st.info("Güncellenebilecek bir işlem kaydı bulunmamaktadır.")
            else:
                op_choices_map = {
                    f"[{op['id']}] [{op.get('santral', '-')}] {op.get('sistem', '-')} — {op.get('olay', '-')} ({op.get('durum', '-')})": op["id"]
                    for op in valid_ops_for_edit
                }
                _pedit_id = st.session_state.pop("_op_pending_edit_id", None)
                if _pedit_id:
                    matched_lbl = next((lbl for lbl, oid in op_choices_map.items() if oid == _pedit_id), None)
                    if matched_lbl:
                        st.session_state["op_edit_sel_box"] = matched_lbl

                selected_op_label = st.selectbox("Güncellenecek İşlem Kaydını Seçiniz:", list(op_choices_map.keys()), key="op_edit_sel_box")
                selected_op_id = op_choices_map[selected_op_label]
                target_op = next((o for o in op_data if o["id"] == selected_op_id), None)

                if target_op:
                    linked_mid, linked_sid = target_op.get("major_downtime_id"), target_op.get("substation_outage_id")
                    if linked_mid:
                        st.info(f"🔗 **Bağlı Majör Duruş Kaydı: `#{linked_mid}`** — Kapatıldığında Majör Duruş Listesi ve kayıp MWh hesabı otomatik senkronize edilir.")
                    if linked_sid:
                        st.info(f"⚡ **Bağlı Şalt Arıza/Bakım Kaydı: `#{linked_sid}`** — Kapatıldığında Şalt Arıza Bakım Listesi otomatik güncellenir.")

                    col_u1, col_u2 = st.columns([2, 3])
                    with col_u1:
                        current_status = target_op.get("durum", "🔴 Aktif")
                        st.markdown(f"**Mevcut Durum:** `{current_status}`")
                        st.markdown(f"**Başlangıç Zamanı:** `{target_op.get('baslangic_tarihi', '-')}`")
                        st.markdown(f"**Açıklama:** *{target_op.get('aciklama', '-')}*")

                        status_choices = ["🔴 Aktif", "🟡 İşlem Bekleniyor", "🟢 Pasif (Tamamlandı)"]
                        def_status_idx = 1 if ("Bekleniyor" in current_status or "Planlandı" in current_status) else (2 if ("Pasif" in current_status or "Tamamlandı" in current_status) else 0)
                        new_selected_status = st.radio("Yeni Durumu Seçiniz:", status_choices, index=def_status_idx, key=f"new_status_radio_{selected_op_id}")

                        now_str_def = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
                        if new_selected_status == "🟢 Pasif (Tamamlandı)":
                            end_time_input = st.text_input("Bitiş Tarihi ve Saati:", value=target_op.get("bitis_tarihi") or now_str_def, key=f"end_time_in_{selected_op_id}")
                        else:
                            end_time_input = target_op.get("bitis_tarihi", "")

                    with col_u2:
                        if new_selected_status == "🟢 Pasif (Tamamlandı)":
                            st.markdown("<div style='background: #fef2f2; border-left: 4px solid #ef4444; padding: 10px 14px; border-radius: 6px; margin-bottom: 12px;'><strong style='color: #991b1b; font-size: 13px;'>⚠️ ZORUNLU KURAL:</strong><div style='color: #7f1d1d; font-size: 12px;'>İşlemi <strong>Pasif (Tamamlandı)</strong> durumuna çekebilmek için çözüm açıklamasını doldurmanız zorunludur.</div></div>", unsafe_allow_html=True)

                        action_solution_text = st.text_area("📝 Alınan Aksiyon / Çözüm Açıklaması:", value=target_op.get("kapanis_aksiyonu", ""), height=120, placeholder="Örn: Fiber optik dönüştürücü kart değiştirildi...", key=f"action_solution_area_{selected_op_id}")

                        if st.button("💾 Durumu ve Aksiyonu Kaydet", type="primary", width="stretch", key="save_op_status_btn"):
                            if new_selected_status == "🟢 Pasif (Tamamlandı)" and (not action_solution_text or not action_solution_text.strip()):
                                st.error("⛔ Bir olayı Pasif (Tamamlandı) durumuna çekmek için alınan aksiyonu açıklama alanına yazmanız zorunludur.")
                            else:
                                old_st = target_op.get("durum")
                                target_op["durum"] = new_selected_status
                                target_op["kapanis_aksiyonu"] = action_solution_text.strip() if action_solution_text else ""
                                if new_selected_status == "🟢 Pasif (Tamamlandı)":
                                    target_op["bitis_tarihi"] = end_time_input or now_str_def
                                    target_op["kapatan"] = f"{user_name} ({user_role})"
                                    target_op["kapanis_tarihi"] = now_str_def
                                else:
                                    target_op["bitis_tarihi"] = ""

                                if _save_operations_ui(logs_file, op_data):
                                    if sync_linked_records_on_update(target_op, new_selected_status, action_solution_text):
                                        st.session_state.pop("df_event", None)
                                    log_activity(
                                        modul="Santral İşletme Modülü", menu="İşlem Kaydı", sekme="İşlem Durumu Güncelleme", islem_tipi="✏️ Veri Güncelleme",
                                        detay=f"[{target_op['santral']}] {target_op['sistem']} ({target_op['olay']}) durumu '{old_st}' -> '{new_selected_status}' olarak güncellendi.",
                                        saha=target_op["santral"], etkilenen_alan=f"İşlem Kaydı #{target_op['id']}", eski_deger=old_st, yeni_deger=new_selected_status,
                                    )
                                    if new_selected_status == "🟢 Pasif (Tamamlandı)":
                                        send_teams_operation_notification(target_op, event_type="CLOSE", user_str=f"{user_name} ({user_role})")
                                        st.success(f"✅ **{target_op['id']}** nolu işlem tamamlandı ve çözüm aksiyonu Teams grubuna iletildi.")
                                    else:
                                        st.success(f"✅ **{target_op['id']}** nolu işlem kaydı güncellendi.")
                                    st.rerun()

    # SEKME 3: MICROSOFT TEAMS BİLDİRİM AYARLARI
    elif is_sys_admin and len(_op_tab_labels) > 2 and _active_op_tab == _op_tab_labels[2]:
        if True:
            teams_cfg = get_teams_config()
            st.markdown("<div style='background: #eff6ff; border-left: 4px solid #3b82f6; padding: 12px 16px; border-radius: 6px; margin-bottom: 14px; font-size: 13px; color: #1e3a8a;'><strong>📌 Microsoft Teams Otomasyonu:</strong> Yeni bir işletme kaydı açıldığında (🔴) veya tamamlandığında (🟢) Teams grubunuza otomatik bildirim kartı iletilir.</div>", unsafe_allow_html=True)
            tc1, tc2 = st.columns([3, 1])
            with tc1:
                current_webhook = st.text_input("🔗 Teams Incoming Webhook URL:", value=teams_cfg.get("webhook_url", ""), placeholder="https://borusanenbw.webhook.office.com/webhookb2/...", key="teams_hook_in")
                current_channel = st.text_input("📢 Hedef Kanal / Grup Adı:", value=teams_cfg.get("channel_name", "Borusan EnBW - Santral İşletme & Operasyon"), key="teams_chan_in")
            with tc2:
                teams_active = st.checkbox("✅ Teams Bildirimleri Aktif", value=teams_cfg.get("enabled", True), key="teams_active_check")
                st.markdown("<div style='margin-top: 18px;'></div>", unsafe_allow_html=True)
                if st.button("💾 Teams Ayarlarını Kaydet", type="secondary", width="stretch", key="save_teams_cfg_btn"):
                    teams_cfg["webhook_url"] = current_webhook.strip()
                    teams_cfg["channel_name"] = current_channel.strip()
                    teams_cfg["enabled"] = teams_active
                    if save_teams_config(teams_cfg):
                        st.success("Teams ayarları başarıyla kaydedildi!")
                        st.rerun()
            st.markdown("<div style='margin-top: 12px;'></div>", unsafe_allow_html=True)
            if st.button("🧪 Microsoft Teams'e Test Bildirim Kartı Gönder", type="primary", key="send_teams_test_btn"):
                sample_test_op = {
                    "id": "ISL-TEST-001", "santral": user_plant, "sistem": "Termal Kamera & SCADA Test",
                    "olay": "Test & Devreye Alma", "baslangic_tarihi": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
                    "durum": "🔴 Aktif", "aciklama": "Otomatik Teams entegrasyonu test bildirimi.", "kaydeden": f"{user_name} ({user_role})",
                }
                with st.spinner("Teams kanalına test bildirimi iletiliyor..."):
                    s_ok, s_msg = send_teams_operation_notification(sample_test_op, event_type="OPEN", user_str=f"{user_name} ({user_role})")
                    st.success(f"✅ {s_msg}") if s_ok else st.error(f"❌ {s_msg}")


if __name__ == "__main__":
    render()
