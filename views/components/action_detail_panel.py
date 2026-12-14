"""
Seçili Aksiyon Kartı ve Yönetim Paneli Bileşeni
Borusan EnBW Enerji - Rüzgar Santrali İşletme Platformu
"""

from datetime import datetime
import logging
import streamlit as st

from utils.action_tracker import (
    add_action_note,
    close_action,
    delete_action,
    reopen_action,
    split_action_by_turbines,
    update_action_recipients,
)
from services.fault.notification import is_action_closed as _is_action_closed

logger = logging.getLogger(__name__)


def _parse_email_field(raw_val) -> list[str]:
    if isinstance(raw_val, str):
        return [r.strip() for r in raw_val.replace(',', ';').split(';') if r.strip()]
    return list(raw_val or [])


def render_selected_action_card_and_panel(
    act: dict,
    today_date,
    is_just_selected: bool,
    current_user_name: str,
    render_html_fn,
):
    """Seçilen tekil aksiyon kartını ve altındaki yönetim/kapanış panelini render eder."""
    a_id = act.get('id', 'ACT-000')
    a_status = act.get('status', 'Açık')
    # P0-7: kapalı kontrolü merkezi yardımcıda (tracking sekmesiyle birebir aynı).
    is_closed = _is_action_closed(a_status)

    r_str = act.get("next_reminder_date")
    is_due = False
    if r_str and not is_closed:
        try:
            if datetime.strptime(r_str, "%d.%m.%Y").date() <= today_date:
                is_due = True
        except Exception as ex_due:
            logger.debug(f"Vade tarihi ayrıştırma uyarısı: {ex_due}")

    card_border = "#dc2626" if is_due else ("#16a34a" if is_closed else "#007BC0")
    card_bg = "#fef2f2" if is_due else ("#f0fdf4" if is_closed else "#ffffff")

    with st.container():
        due_badge = "<span style='background: #fee2e2; color: #dc2626; border: 1px solid #fca5a5; font-size: 11.5px; font-weight: bold; padding: 3px 10px; border-radius: 6px;'>⏰ TAKİP VADESİ DOLDU</span>" if is_due else ""
        status_bg = "#dcfce7" if is_closed else "#eff6ff"
        status_col = "#15803d" if is_closed else "#1d4ed8"
        turb_str = ", ".join(act.get('turbines', []))
        rem_str = act.get('next_reminder_date') or 'Kapalı'
        period_val = act.get('analysis_period')
        period_str = f" <span style='color: #64748b; font-size: 11.5px; font-weight: normal;'>({period_val})</span>" if period_val and period_val != 'Belirtilmedi' else ""

        closed_banner_html = ""
        if is_closed:
            c_date_val = act.get('closure_date', '—')
            c_note_val = act.get('closure_notes') or 'Aksiyon çözüldü olarak işaretlendi ve başarıyla kapatıldı.'
            closed_banner_html = f"""
            <div style='margin-top: 12px; background: #ecfdf5; border: 1.5px solid #10b981; border-left: 6px solid #10b981; border-radius: 8px; padding: 12px 16px; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; box-shadow: 0 1px 3px rgba(16, 185, 129, 0.1);'>
                <div style='flex: 1; min-width: 260px;'>
                    <div style='color: #065f46; font-weight: 800; font-size: 14px; display: flex; align-items: center; gap: 8px;'>
                        <span style='font-size: 16px;'>✅</span> <span>BU AKSİYON ÇÖZÜLDÜ VE BAŞARIYLA KAPATILDI</span>
                    </div>
                    <div style='color: #047857; font-size: 12.5px; margin-top: 5px; line-height: 1.5;'>
                        📅 <strong>Kapatılma Tarihi:</strong> {c_date_val} &nbsp;|&nbsp;
                        📝 <strong>Çözüm Notu:</strong> <em>{c_note_val}</em>
                    </div>
                </div>
                <div>
                    <span style='background: #10b981; color: white; padding: 5px 12px; border-radius: 6px; font-weight: 800; font-size: 11.5px; letter-spacing: 0.5px;'>ARŞİVDE / KAPALI</span>
                </div>
            </div>
            """

        render_html_fn(f"""
        <div style='background: {card_bg}; border: 1.5px solid {card_border}; border-left: 6px solid {card_border}; border-radius: 12px; padding: 16px 20px; margin-bottom: 15px; box-shadow: 0 2px 8px rgba(0,0,0,0.04);'>
            <div style='display: flex; justify-content: space-between; align-items: flex-start; flex-wrap: wrap; gap: 8px;'>
                <div>
                    <span style='background: #0f172a; color: #ffffff; font-size: 11px; font-weight: bold; padding: 3px 8px; border-radius: 5px;'>{a_id}</span>
                    <span style='background: #e2e8f0; color: #334155; font-size: 11px; font-weight: 600; padding: 3px 8px; border-radius: 5px; margin-left: 6px;'>📍 {act.get('plant')}</span>
                    <span style='background: #e0f2fe; color: #0369a1; font-size: 11px; font-weight: 600; padding: 3px 8px; border-radius: 5px; margin-left: 6px;'>🌪️ Türbinler: {turb_str}</span>
                    <span style='background: #fef3c7; color: #b45309; font-size: 11px; font-weight: 600; padding: 3px 8px; border-radius: 5px; margin-left: 6px;'>⚡ {act.get('anomaly_type')}</span>
                </div>
                <div>
                    {due_badge}
                    <span style='background: {status_bg}; color: {status_col}; font-size: 12px; font-weight: bold; padding: 4px 10px; border-radius: 6px; margin-left: 6px;'>{a_status}</span>
                </div>
            </div>
            <div style='color: #0f172a; margin: 12px 0 6px 0; font-size: 16px; font-weight: bold;'>{act.get('subject')}</div>
            <div style='display: flex; flex-wrap: wrap; gap: 18px; font-size: 13px; color: #475569; margin-top: 8px; padding: 10px 0; border-top: 1px solid #f1f5f9; border-bottom: 1px solid #f1f5f9;'>
                <div>🏢 <strong>Muhatap Firma:</strong> <span style='color: #F47B20; font-weight: bold;'>{act.get('target_company')}</span></div>
                <div>👤 <strong>İlgili Kişi:</strong> <span style='color: #007BC0; font-weight: bold;'>{act.get('target_person')}</span></div>
                <div>📅 <strong>Açılış Tarihi:</strong> {act.get('created_at')}</div>
                <div>⚡ <strong>Kayıp:</strong> <span style='color: #dc2626; font-weight: bold;'>{act.get('impact_mwh', 0):,.1f} MWh</span>{period_str}</div>
                <div>⏰ <strong>Sonraki Takip:</strong> <span style='font-weight: bold;'>{rem_str}</span> (Hatırlatma: {act.get('reminder_count', 0)} kez)</div>
            </div>
            {closed_banner_html}
        </div>
        """)

        with st.expander(f"⚙️ Aksiyon Yönetimi, Tarihçe & Kapanış: {a_id}", expanded=bool(is_just_selected)):
            if is_closed:
                st.success(f"✅ **Aksiyon Kapatıldı Bildirimi:** Bu kayıt **{act.get('closure_date', '—')}** tarihinde çözülerek başarıyla kapatılmıştır.\n\n**Çözüm Notu:** *{act.get('closure_notes') or 'Belirtilmedi'}*")

            turbs_in_act = act.get('turbines', [])
            if isinstance(turbs_in_act, list) and len(turbs_in_act) > 1:
                col_sp1, col_sp2 = st.columns([2.5, 1.2])
                with col_sp1:
                    st.info(f"💡 Bu bildirim **{len(turbs_in_act)} adet türbin** ({', '.join(turbs_in_act[:6])}{'...' if len(turbs_in_act) > 6 else ''}) içermektedir. Her türbini bağımsız takip edip ayrı ayrı kapatabilmek için tekil aksiyonlara ayrıştırabilirsiniz.")
                with col_sp2:
                    if st.button(f"🔀 Türbin Türbin Ayrıştır ({len(turbs_in_act)} Aksiyon)", key=f"btn_split_{a_id}", type="primary", width="stretch"):
                        ok_sp, msg_sp = split_action_by_turbines(a_id, user_name=current_user_name)
                        if ok_sp:
                            st.success(msg_sp)
                            st.rerun()
                        else:
                            st.error(msg_sp)
                st.markdown("---")

            col_sub1, col_sub2 = st.columns([1.5, 1])

            with col_sub1:
                st.markdown("##### 📜 Aksiyon Geçmişi & Notlar")
                history = act.get('history', [])
                if history:
                    for h in history:
                        render_html_fn(f"""
                        <div style='border-left: 2px solid #94a3b8; padding-left: 10px; margin-bottom: 8px; font-size: 12px;'>
                            <span style='color: #64748b;'>{h.get('date')}</span> · <strong>{h.get('user')}</strong> ({h.get('action', 'İşlem')}):<br>
                            <span style='color: #1e293b;'>{h.get('note')}</span>
                        </div>
                        """)
                else:
                    st.caption("Henüz bir işlem geçmişi bulunmuyor.")

                st.markdown("<br>", unsafe_allow_html=True)
                with st.form(f"form_note_{a_id}"):
                    new_note_txt = st.text_input("Yeni Not / Gelişme Ekle:", placeholder="Örn: Vestas servis ekibi 16.09 tarihinde sahaya gelecek.")
                    new_stat_sel = st.selectbox("Durumu Güncelle:", [act.get('status'), "Açık (Yanıt Bekleniyor)", "İncelemede / Müdahale Planlandı", "Beklemede (Yedek Parça vb.)"], index=0)
                    if st.form_submit_button("Notu Kaydet", width="stretch"):
                        stat_changed = (new_stat_sel != act.get('status'))
                        note_entered = bool(new_note_txt.strip())
                        if note_entered or stat_changed:
                            final_note = new_note_txt.strip() if note_entered else f"Aksiyon durumu '{new_stat_sel}' olarak güncellendi."
                            add_action_note(
                                a_id,
                                user_name=current_user_name,
                                note_text=final_note,
                                new_status=new_stat_sel
                            )
                            st.session_state['just_updated_action_id'] = a_id
                            st.toast(f"✅ {a_id} başarıyla güncellendi!", icon="📝")
                            st.rerun()
                        else:
                            st.warning("Lütfen yeni bir not yazın veya durumu değiştirin.")

            with col_sub2:
                st.markdown("##### 👥 Muhatap & Takip Bilgileri")
                to_list = _parse_email_field(act.get('recipients', []))
                raw_cc = _parse_email_field(act.get('cc_list', []))

                to_badges = "".join([
                    f"<span style='background: #eff6ff; color: #1e40af; border: 1px solid #bfdbfe; font-size: 11.5px; font-weight: 700; padding: 3px 8px; border-radius: 6px; margin: 2px 4px 2px 0; display: inline-block;'>📬 {t_m}</span>"
                    for t_m in to_list
                ]) if to_list else "<span style='color: #64748b;'>Belirtilmedi</span>"

                cc_badges = "".join([
                    f"<span style='background: #f8fafc; color: #334155; border: 1px solid #cbd5e1; font-size: 11.5px; font-weight: 600; padding: 3px 8px; border-radius: 6px; margin: 2px 4px 2px 0; display: inline-block;'>📋 {c_m}</span>"
                    for c_m in raw_cc
                ]) if raw_cc else "<span style='color: #94a3b8; font-style: italic; font-size: 11.5px;'>Belirtilmedi</span>"

                render_html_fn(f"""
                <div style='background: #f8fafc; border: 1.5px solid #cbd5e1; border-left: 5px solid #007BC0; border-radius: 8px; padding: 12px 14px; margin-bottom: 12px;'>
                    <div style='font-size: 11.5px; color: #64748b; margin-bottom: 6px;'>
                        👤 İlgili Kişi: <b>{act.get('target_person')}</b> · 🏢 Firma: <b style='color: #F47B20;'>{act.get('target_company')}</b>
                    </div>
                    <div style='margin-bottom: 6px;'>
                        <div style='font-size: 11px; font-weight: 700; color: #475569; margin-bottom: 2px;'>Kime (To):</div>
                        <div>{to_badges}</div>
                    </div>
                    <div>
                        <div style='font-size: 11px; font-weight: 700; color: #475569; margin-bottom: 2px;'>Bilgi (CC):</div>
                        <div>{cc_badges}</div>
                    </div>
                </div>
                """)

                with st.expander("✏️ Alıcı (To) ve CC Listesini Düzenle", expanded=False):
                    new_to_inp = st.text_input("Kime (To) E-Posta Adresleri (noktalı virgülle ayırınız):", value="; ".join(to_list), key=f"inp_to_{a_id}")
                    new_cc_inp = st.text_input("Bilgi (CC) E-Posta Adresleri (noktalı virgülle ayırınız):", value="; ".join(raw_cc), key=f"inp_cc_{a_id}")
                    if st.button("💾 Alıcı & CC Listesini Kaydet", key=f"btn_save_recipients_{a_id}", width="stretch"):
                        if update_action_recipients(a_id, new_to_inp, new_cc_inp, updated_by=current_user_name):
                            st.success("Alıcı ve CC listesi başarıyla güncellendi.")
                            st.rerun()

                st.markdown("---")
                if not is_closed:
                    st.markdown("##### 🟢 Aksiyonu Çöz & Kapat")
                    with st.form(f"form_close_{a_id}"):
                        close_note_txt = st.text_area("Çözüm Açıklaması / Son Durum:", placeholder="Örn: Vestas saha ekibi sensör sıfırlaması yaptı, türbin nominal güce döndü.")
                        if st.form_submit_button("✅ Aksiyonu Kapat", type="primary", width="stretch"):
                            close_note_final = close_note_txt.strip() if close_note_txt else "Aksiyon çözüldü olarak işaretlendi ve kapatıldı."
                            close_action(a_id, user_name=current_user_name, closure_notes=close_note_final)
                            st.session_state['act_filter_stat'] = "Tüm Kayıtlar (Kapalılar Dahil)"
                            st.session_state['just_closed_action_id'] = a_id
                            st.toast(f"✅ {a_id} başarıyla kapatıldı!", icon="✅")
                            st.rerun()
                else:
                    c_date = act.get('closure_date', '-')
                    c_note = act.get('closure_notes', '')
                    st.success(f"✅ Bu aksiyon **{c_date}** tarihinde çözülerek kapatılmıştır.\n\n**Çözüm Açıklaması:** *{c_note or 'Belirtilmedi'}*")
                    col_reopen, col_del = st.columns([1, 1])
                    with col_reopen:
                        if st.button("🔄 Aksiyonu Yeniden Aç", key=f"btn_reopen_{a_id}", width="stretch"):
                            reopen_action(a_id, user_name=current_user_name, reopen_notes="Aksiyon tekrar aktif duruma getirildi.")
                            st.session_state['just_reopened_action_id'] = a_id
                            st.toast(f"🔄 {a_id} yeniden açıldı!", icon="🔄")
                            st.rerun()
                    with col_del:
                        if st.button("🗑️ Aksiyon Kaydını Sil", key=f"btn_del_{a_id}", width="stretch"):
                            delete_action(a_id)
                            st.session_state['just_deleted_action_id'] = a_id
                            st.toast(f"🗑️ {a_id} silindi!", icon="🗑️")
                            st.rerun()
