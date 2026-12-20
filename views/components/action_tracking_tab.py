"""
Canli Aksiyon Takibi ve Yonetim Bileseni
Borusan EnBW Enerji - Ruzgar Santrali Isletme Platformu

KPI ozet/grafikleri `action_kpi_summary.py`, secili aksiyon detay ve kapanis
paneli `action_detail_panel.py` bilesenlerine ayrilmistir.
"""

from datetime import datetime
import io
import json
import logging
import re
import pandas as pd
import streamlit as st

from theme import render_section_header
from utils.action_tracker import create_action
from services.fault.notification import is_action_open as _is_action_open
from views.components.action_kpi_summary import render_action_kpi_and_charts
from views.components.action_detail_panel import render_selected_action_card_and_panel

logger = logging.getLogger(__name__)


@st.cache_data(show_spinner=False, ttl=600, max_entries=5)
def _build_actions_excel_bytes(rows_json: str) -> bytes:
    """Excel dosyasını satır listesinden üretir; aynı içerik için önbellekten döner."""
    excel_rows = json.loads(rows_json)
    df_export = pd.DataFrame(excel_rows)
    excel_buffer = io.BytesIO()
    with pd.ExcelWriter(excel_buffer, engine='openpyxl') as writer:
        df_export.to_excel(writer, index=False, sheet_name='Açık_Aksiyonlar')
    return excel_buffer.getvalue()


def render_html(html_str: str):
    clean_html = "\n".join(line.strip() for line in html_str.splitlines())
    if hasattr(st, 'html'):
        st.html(clean_html)
    else:
        st.markdown(clean_html, unsafe_allow_html=True)


def _render_feedback_alerts():
    """Oturumda bekleyen aksiyon işlem bildirimlerini gösterir."""
    if 'just_closed_action_id' in st.session_state:
        cid = st.session_state.pop('just_closed_action_id')
        st.success(
            f"🎉 **{cid}** numaralı aksiyon başarıyla **Çözüldü & Kapatıldı**! "
            f"Kapatılan kaydı anında inceleyebilmeniz için durum filtresi otomatik olarak **'Tüm Kayıtlar (Kapalılar Dahil)'** moduna alındı. "
            f"Aşağıdaki yeşil çerçeveli karttan kapatma detaylarını görebilir veya gerektiğinde aksiyonu yeniden açabilirsiniz."
        )
    if 'just_reopened_action_id' in st.session_state:
        rid = st.session_state.pop('just_reopened_action_id')
        st.info(f"🔄 **{rid}** numaralı aksiyon yeniden **Açık** statüsüne alındı.")
    if 'just_updated_action_id' in st.session_state:
        uid = st.session_state.pop('just_updated_action_id')
        st.info(f"📝 **{uid}** numaralı aksiyonun durumu ve gelişme notu başarıyla kaydedildi.")
    if 'just_deleted_action_id' in st.session_state:
        did = st.session_state.pop('just_deleted_action_id')
        st.warning(f"🗑️ **{did}** numaralı aksiyon kaydı başarıyla silindi.")


def _render_manual_action_form(active_plant, plants_in_acts: list):
    """Manuel yeni aksiyon / bildirim kaydı açma formunu render eder."""
    from utils.role_manager import filter_authorized_plants as _fap_act, is_plant_authorized as _ipa_act
    with st.expander("➕ Manuel Yeni Aksiyon / Bildirim Kaydı Aç", expanded=False):
        with st.form("manual_new_action_form", clear_on_submit=True):
            col_m1, col_m2 = st.columns(2)
            with col_m1:
                try:
                    _u_act = st.session_state.get('user') or {}
                    _role_act = str(_u_act.get('role', '') or '')
                    _uplant_act = str(_u_act.get('plant', '') or '')
                    _raw_sites = sorted([
                        str(k) for k in (st.session_state.get('pc_mapping_all', {}) or {}).keys() if k
                    ])
                    if not _raw_sites:
                        _raw_sites = sorted([str(p) for p in (plants_in_acts or []) if p])
                    if active_plant and str(active_plant) not in _raw_sites:
                        _raw_sites.append(str(active_plant))
                    if _role_act or _uplant_act:
                        _site_opts = list(_fap_act(_raw_sites, role=_role_act, user_plant=_uplant_act) or [])
                    else:
                        _site_opts = []
                except Exception as exc_act_sites:
                    logger.warning(
                        "Manuel aksiyon santral listesi yetkisizleştirilemedi (%s); fail-closed boş liste.",
                        exc_act_sites,
                    )
                    _site_opts = []
                if not _site_opts:
                    try:
                        st.warning("Bu modül için yetkili santral bulunamadı.")
                    except Exception:
                        pass
                    return
                m_plant = st.selectbox(
                    "Santral / Saha*",
                    _site_opts,
                    index=_site_opts.index(active_plant) if active_plant in _site_opts else 0
                )
                m_turbs = st.text_input("İlgili Türbin(ler) (Örn: WTG01, WTG04)*", placeholder="WTG04")
                m_anom_type = st.selectbox(
                    "Kategori / Konu Türü*",
                    [
                        "Power Curve / Üretim Kaybı",
                        "Yaw Misalignment / Rüzgar Takip",
                        "Blade Pitch / Kanat Sıfırlama",
                        "Utility Availability / Duruş",
                        "Mekanik & Yatak Sıcaklığı",
                        "Şebeke & Trafo Arızası",
                        "Diğer",
                    ],
                )
                m_emails = st.text_input(
                    "Muhatap E-Posta(lar)* (Domain'den firma otomatik algılanır):",
                    placeholder="ahmet.yilmaz@vestas.com, servis@siemensgamesa.com",
                )
            with col_m2:
                m_subj = st.text_input("Aksiyon / Bildirim Konusu*", placeholder="[VESTAS] T04 Kanat Erken Kapanması Zero-Pin Kalibrasyon Talebi")
                m_impact = st.number_input("Tahmini Kayıp (MWh):", min_value=0.0, value=25.0, step=5.0)
                m_period = st.text_input("Kayıp / Analiz Dönemi:", placeholder="Örn: 01.01.2026 – 31.08.2026")
                m_rem = st.selectbox(
                    "Takip Periyodu:",
                    [("Hatırlatıcı Yok", 0), ("1 Hafta", 7), ("2 Hafta", 14), ("3 Gün", 3), ("1 Ay", 30)],
                    format_func=lambda x: x[0],
                    index=1,
                )
                m_notes = st.text_area("Açıklama / Aksiyon Detayı:", placeholder="Saha ekibi tarafından yapılan incelemede...")

            if st.form_submit_button("Aksiyonu Başlat & Kaydet", type="primary", width="stretch"):
                if not m_emails or not m_subj:
                    st.error("Lütfen zorunlu alanları (Muhatap e-posta ve Konu) doldurunuz.")
                else:
                    _u_act_sub = st.session_state.get('user') or {}
                    _role_act_sub = str(_u_act_sub.get('role', '') or '')
                    _uplant_act_sub = str(_u_act_sub.get('plant', '') or '')
                    try:
                        _m_ok = bool(_role_act_sub or _uplant_act_sub) and bool(
                            _ipa_act(str(m_plant), role=_role_act_sub, user_plant=_uplant_act_sub)
                        )
                    except Exception as exc_act_auth:
                        logger.warning("Manuel aksiyon saha yetkisi denetlenemedi (%s); reddedildi.", exc_act_auth)
                        _m_ok = False
                    if not _m_ok:
                        st.error("Bu santral için aksiyon oluşturma yetkiniz yok.")
                    else:
                        r_list = _split_email_recipients(m_emails)
                        t_list = [t.strip() for t in m_turbs.split(",") if t.strip()]
                        new_act = create_action(
                            plant=m_plant,
                            turbines=t_list,
                            anomaly_type=m_anom_type,
                            subject=m_subj,
                            recipients=r_list,
                            created_by=st.session_state.get('user', {}).get('name') or st.session_state.get('username') or 'Sistem Kullanıcısı',
                            impact_mwh=m_impact,
                            analysis_period=m_period,
                            notes=m_notes,
                            initial_reminder_days=m_rem[1],
                        )
                        st.success(f"✅ [{new_act['id']}] numaralı açık aksiyon '{new_act['target_company']}' ({new_act['target_person']}) için başarıyla oluşturuldu!")
                        st.rerun()


def _split_email_recipients(raw) -> list:
    """E-posta alıcılarını virgül (,) ve noktalı virgül (;) ile ayırır.

    `action_detail_panel` ile tutarlı: kullanıcılar Outlook alışkanlığıyla
    noktalı virgülle ayrılmış liste yapıştırabilir.
    """
    return [e.strip() for e in re.split(r"[;,]", str(raw or "")) if e.strip()]


def _tracking_see_all_plants() -> bool:
    """Tüm-saha yetkisini güvenli okur; hata durumunda fail-closed False döner."""
    try:
        from utils.role_manager import has_all_plants_access as _haa_trk
        return bool(_haa_trk())
    except Exception as exc:
        logger.warning(
            "Aksiyon takibi tüm-saha yetkisi denetlenemedi (%s); kısıtlı görünüm uygulanıyor.",
            exc,
        )
        return False


def render_action_tracking_tab(
    actions,
    active_plant=None,
    current_user_name="Bilinmeyen Kullanici",
    current_user_email="",
    current_user_role="Kullanici",
    current_user_phone="",
    all_users_dict=None,
    sender_profile_options=None,
    default_sender_idx=0
):
    """Canli aksiyon takibi, KPI kartlari, filtreler ve kart listesini render eder."""
    kpis = render_action_kpi_and_charts(actions, render_html)
    today_date = kpis["today_date"]
    closed_actions_all = kpis["closed_actions"]

    # Filtreler ve Arama
    render_section_header("🔍 Aksiyon Filtreleme ve Arama")
    col_fl1, col_fl2, col_fl3, col_fl4 = st.columns([2, 2, 2, 3])

    plants_in_acts = sorted(list({a.get('plant', '') for a in actions if a.get('plant')}))
    _trk_see_all = _tracking_see_all_plants()
    if active_plant and active_plant not in plants_in_acts:
        plants_in_acts = sorted(plants_in_acts + [active_plant])
    with col_fl1:
        if _trk_see_all:
            _plant_opts_trk = ["Tümü"] + plants_in_acts
            filter_plant = st.selectbox(
                "🏭 Santral:",
                _plant_opts_trk,
                index=_plant_opts_trk.index(active_plant) if active_plant in _plant_opts_trk else 0,
                key="act_filter_plant",
            )
        else:
            _plant_opts_trk = plants_in_acts if plants_in_acts else ([active_plant] if active_plant else ["—"])
            filter_plant = st.selectbox(
                "🏭 Santral:",
                _plant_opts_trk,
                index=_plant_opts_trk.index(active_plant) if active_plant in _plant_opts_trk else 0,
                disabled=len(_plant_opts_trk) <= 1,
                key="act_filter_plant",
            )

    all_companies = sorted(list({a.get('target_company', '') for a in actions if a.get('target_company')}))
    with col_fl2:
        filter_company = st.selectbox("🏢 Muhatap Firma / Taraf:", ["Tümü"] + all_companies, index=0, key="act_filter_comp")

    with col_fl3:
        filter_status = st.selectbox(
            "📌 Durum:",
            ["Tüm Aktifler (Açık)", "Tüm Kayıtlar (Kapalılar Dahil)", "Açık (Yanıt Bekleniyor)", "İncelemede / Müdahale Planlandı", "Çözüldü & Kapatıldı"],
            index=0,
            key="act_filter_stat",
        )

    with col_fl4:
        search_query = st.text_input("🔎 Arama (Konu, Kişi, Türbin, ID):", placeholder="Örn: Vestas, T04, Pitch, ACT-2026...", key="act_search_q")

    # Filtre uygulama
    filtered_actions = actions[:]
    if filter_plant != "Tümü":
        filtered_actions = [a for a in filtered_actions if a.get('plant') == filter_plant]
    if filter_company != "Tümü":
        filtered_actions = [a for a in filtered_actions if a.get('target_company') == filter_company]
    if filter_status == "Tüm Aktifler (Açık)":
        # P0-7: kapalı kontrolü merkezi yardımcıda (detay paneliyle birebir aynı).
        filtered_actions = [a for a in filtered_actions if _is_action_open(a.get("status", ""))]
    elif filter_status != "Tüm Kayıtlar (Kapalılar Dahil)":
        filtered_actions = [a for a in filtered_actions if a.get('status') == filter_status]
    if search_query:
        sq = search_query.lower()
        filtered_actions = [
            a for a in filtered_actions
            if sq in a.get('id', '').lower()
            or sq in a.get('subject', '').lower()
            or sq in a.get('target_person', '').lower()
            or sq in a.get('target_company', '').lower()
            or any(sq in str(t).lower() for t in a.get('turbines', []))
        ]

    # Kapalı arşiv bilgilendirmesi
    n_closed_acts = len(closed_actions_all)
    if n_closed_acts > 0:
        if filter_status == "Tüm Aktifler (Açık)":
            col_cinf1, col_cinf2 = st.columns([3.5, 1.2])
            with col_cinf1:
                rec_id = closed_actions_all[0].get('id', '')
                st.info(f"💡 Sistemde toplam **{n_closed_acts} adet kapatılmış aksiyon arşivi** bulunmaktadır (Örn: **{rec_id}**). Kapatılan kayıtları incelemek için yandaki butona tıklayabilirsiniz.")
            with col_cinf2:
                if st.button("📂 Kapatılanları Göster (Arşiv)", key="btn_show_closed_top", width="stretch"):
                    st.session_state['act_filter_stat'] = "Tüm Kayıtlar (Kapalılar Dahil)"
                    st.rerun()
        else:
            st.success(f"📂 **Arşiv Kayıtları Aktif:** Toplam **{n_closed_acts} adet kapatılmış aksiyon** listelenmektedir. Kapatılan kartlar yeşil bildirim bandı ile vurgulanmıştır.")

    # Liste özeti & Excel dışa aktarım
    col_act_bar1, col_act_bar2 = st.columns([3, 1])
    with col_act_bar1:
        st.caption(f"Toplam **{len(filtered_actions)} aksiyon kaydı** listeleniyor.")
    with col_act_bar2:
        if filtered_actions:
            excel_sig = json.dumps([a.get("id") for a in filtered_actions], sort_keys=True, default=str)
            if st.session_state.get('act_excel_sig') != excel_sig:
                st.session_state.pop('act_excel_bytes', None)
                st.session_state.pop('act_excel_name', None)
                st.session_state['act_excel_sig'] = excel_sig
            if st.button("📥 Excel'i Hazırla", key="btn_prep_excel", width="stretch"):
                excel_rows = [
                    {
                        "Aksiyon No": a.get("id"),
                        "Santral": a.get("plant"),
                        "Türbinler": ", ".join(a.get("turbines", [])),
                        "Anomali Türü": a.get("anomaly_type"),
                        "Muhatap Firma": a.get("target_company"),
                        "İlgili Kişi": a.get("target_person"),
                        "Konu": a.get("subject"),
                        "Kayıp (MWh)": a.get("impact_mwh"),
                        "Kayıp / Analiz Dönemi": a.get("analysis_period", "—"),
                        "Öncelik": a.get("priority"),
                        "Durum": a.get("status"),
                        "Oluşturulma": a.get("created_at"),
                        "Sonraki Hatırlatma": a.get("next_reminder_date", "—"),
                        "Hatırlatma Sayısı": a.get("reminder_count", 0),
                        "Kapatılma Tarihi": a.get("closure_date", "—"),
                    }
                    for a in filtered_actions
                ]
                st.session_state['act_excel_bytes'] = _build_actions_excel_bytes(
                    json.dumps(excel_rows, ensure_ascii=False, sort_keys=True, default=str)
                )
                st.session_state['act_excel_name'] = f"Aksiyon_Takip_Listesi_{datetime.now().strftime('%Y%m%d')}.xlsx"
                st.rerun()
            if st.session_state.get('act_excel_bytes'):
                st.download_button(
                    label="⬇️ Excel'i İndir",
                    data=st.session_state['act_excel_bytes'],
                    file_name=st.session_state.get('act_excel_name', "Aksiyon_Takip_Listesi.xlsx"),
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    width="stretch",
                )

    _render_manual_action_form(active_plant, plants_in_acts)
    st.markdown("<br>", unsafe_allow_html=True)
    _render_feedback_alerts()

    if not actions:
        st.info("ℹ️ **Sistemde henüz kayıtlı bir açık aksiyon bulunmuyor.**\n\nYukarıdaki **'➕ Manuel Yeni Aksiyon / Bildirim Kaydı Aç'** paneli ile yeni bir aksiyon kaydı başlattığınızda kayıtlar burada canlı olarak listelenecektir.")
    elif not filtered_actions:
        st.info("ℹ️ Belirtilen filtre kriterlerine uygun aksiyon kaydı bulunamadı.")
    else:
        filter_sig = (filter_plant, filter_company, filter_status, search_query or "")
        if st.session_state.get('act_filter_sig') != filter_sig:
            st.session_state['act_filter_sig'] = filter_sig
            st.session_state['act_page_no'] = 1
            st.session_state.pop('act_selected_id', None)
            st.session_state.pop('act_prev_selected_id', None)

        total_n = len(filtered_actions)
        pg_c1, pg_c2, pg_c3 = st.columns([1.4, 2.2, 1.6])
        with pg_c1:
            page_size = st.selectbox("Sayfa başına:", [25, 50, 100], index=0, key="act_page_size")
        n_pages = max(1, (total_n + page_size - 1) // page_size)
        cur_page = max(1, min(int(st.session_state.get('act_page_no', 1) or 1), n_pages))
        st.session_state['act_page_no'] = cur_page
        with pg_c2:
            st.caption(f"Sayfa **{cur_page}/{n_pages}** · Toplam **{total_n}** kayıt")
        with pg_c3:
            prev_c, next_c = st.columns(2)
            with prev_c:
                if st.button("◀ Önceki", key="act_page_prev", disabled=(cur_page <= 1), width="stretch"):
                    st.session_state['act_page_no'] = cur_page - 1
                    st.rerun()
            with next_c:
                if st.button("Sonraki ▶", key="act_page_next", disabled=(cur_page >= n_pages), width="stretch"):
                    st.session_state['act_page_no'] = cur_page + 1
                    st.rerun()

        page_actions = filtered_actions[(cur_page - 1) * page_size:cur_page * page_size]
        _tbl_rows = [
            {
                "ID": _a.get('id', ''),
                "Santral": _a.get('plant', ''),
                "Türbinler": ", ".join(_a.get('turbines', [])),
                "Konu": str(_a.get('subject', ''))[:80],
                "Muhatap": _a.get('target_company', ''),
                "Durum": _a.get('status', ''),
                "Kayıp (MWh)": round(float(_a.get('impact_mwh', 0) or 0), 1),
                "Hatırlatma": _a.get('next_reminder_date', '—') or '—',
            }
            for _a in page_actions
        ]
        _sel = st.dataframe(
            pd.DataFrame(_tbl_rows),
            width="stretch",
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key="act_table_sel",
        )
        try:
            _sel_rows = list((_sel.get('selection', {}) or {}).get('rows', []) or [])
        except Exception:
            _sel_rows = []
        _sel_ids = [page_actions[i].get('id') for i in _sel_rows if 0 <= i < len(page_actions)]
        if _sel_ids:
            st.session_state['act_selected_id'] = _sel_ids[0]

        _active_id = st.session_state.get('act_selected_id')
        _just_selected = (_active_id is not None and _active_id != st.session_state.get('act_prev_selected_id'))
        st.session_state['act_prev_selected_id'] = _active_id

        _active_acts = [a for a in page_actions if a.get('id') == _active_id]
        if not _active_acts:
            st.info("ℹ️ Yönetim panelini açmak için tablodan bir satır seçin.")
        for act in _active_acts:
            render_selected_action_card_and_panel(
                act=act,
                today_date=today_date,
                is_just_selected=_just_selected and act.get('id') == _active_id,
                current_user_name=current_user_name,
                render_html_fn=render_html,
            )
