"""
Kullanıcı Kişisel Yönetim Paneli (User Hub)
===========================================
Her modülde sol menünün en altında yer alan;
1. Profil bilgilerini görüntüleme ve güncelleme (Telefon, E-posta, Şifre)
2. Kullanıcıya atanan açık görevler ve aksiyonların takibi (data/action_records.json, data/islem_kayitlari.json)
3. Sertifikalar ve yetkinlikler (GWO, EKAT, İSG) geçerlilik ve bitiş uyarıları (data/personel_egitimler.json)
4. Eğitim ve termin takvimi (data/egitim_planlari.json, data/periyodik_terminler.json)
işlevlerini sunan merkezi bileşen.
"""

import os
import json
from datetime import datetime as dt
import streamlit as st
from werkzeug.security import generate_password_hash, check_password_hash

from audit_logger import log_activity
import logging
logger = logging.getLogger(__name__)

try:
    from config.data_paths import oku_ortak as _dp_ortak
    USERS_FILE = str(_dp_ortak('users.json'))
    ACTIONS_FILE = str(_dp_ortak('action_records.json'))
    CERTS_FILE = str(_dp_ortak('personel_egitimler.json'))
    PLANS_FILE = str(_dp_ortak('egitim_planlari.json'))
    TERMINS_FILE = str(_dp_ortak('periyodik_terminler.json'))
    ISLEMLER_FILE = str(_dp_ortak('islem_kayitlari.json'))
except Exception:
    _dp_base = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data')
    USERS_FILE = os.path.join(_dp_base, 'users.json')
    ACTIONS_FILE = os.path.join(_dp_base, 'action_records.json')
    CERTS_FILE = os.path.join(_dp_base, 'personel_egitimler.json')
    PLANS_FILE = os.path.join(_dp_base, 'egitim_planlari.json')
    TERMINS_FILE = os.path.join(_dp_base, 'periyodik_terminler.json')
    ISLEMLER_FILE = os.path.join(_dp_base, 'islem_kayitlari.json')


def _load_json_safe(filepath, default_val=None):
    if default_val is None:
        default_val = []
    if os.path.exists(filepath):
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return default_val
    return default_val


def render_html_block(html_str: str, sidebar: bool = False):
    clean_html = "\n".join(line.strip() for line in html_str.splitlines() if line.strip())
    target = st.sidebar if sidebar else st
    if hasattr(target, 'html'):
        target.html(clean_html)
    else:
        target.markdown(clean_html, unsafe_allow_html=True)



def _save_json_safe(filepath, data):
    try:
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
        return True
    except Exception as e:
        st.error(f"Veri kaydedilirken hata oluştu: {e}")
        return False


def get_current_user():
    """Oturumdaki aktif kullanıcı bilgilerini sözlük olarak döner."""
    user = st.session_state.get('user', {})
    if not isinstance(user, dict):
        user = {}
    
    # Eksik alanları tamamla
    username = st.session_state.get('username') or user.get('username', '')
    if username and not user.get('username'):
        user['username'] = username
    if not user.get('name'):
        user['name'] = "Kullanıcı"
    if not user.get('role'):
        # P0-4: STANDARD_ROLES dışı yedek yasaktır; en düşük yetkili geçerli rol kullanılır.
        user['role'] = "Operatör"
    return user


def normalize_tr_text(text):
    """Türkçe karakter ve boşluk duyarsız arama normalizasyonu."""
    if not text:
        return ""
    text = str(text).lower().strip()
    replacements = {
        'ı': 'i', 'ğ': 'g', 'ü': 'u', 'ş': 's', 'ö': 'o', 'ç': 'c',
        'İ': 'i', 'Ğ': 'g', 'Ü': 'u', 'Ş': 's', 'Ö': 'o', 'Ç': 'c'
    }
    for k, v in replacements.items():
        text = text.replace(k, v)
    return text


def is_user_match(query_name, target_field):
    """İki kullanıcı adının eşleşip eşleşmediğini esnek şekilde kontrol eder."""
    if not query_name or not target_field:
        return False
    q_norm = normalize_tr_text(query_name)
    t_norm = normalize_tr_text(target_field)
    if (q_norm in t_norm) or (t_norm in q_norm):
        return True
    # Kelime bazlı kesişim kontrolü (örn: 'Serkan Erçin Gültekin' vs 'Serkan Gültekin')
    q_words = set(w for w in q_norm.split() if len(w) > 1)
    t_words = set(w for w in t_norm.split() if len(w) > 1)
    if len(q_words & t_words) >= 2:
        return True
    return False


def get_user_metrics(user):
    """
    Kullanıcıya ait aksiyon, sertifika, eğitim planı ve termin verilerini toplar ve özetler.
    """
    user_name = user.get('name', '')
    user_email = user.get('email', '').strip().lower()
    user_plant = user.get('plant', '')

    today = dt.now().date()

    # 1. Aksiyonlar (data/action_records.json)
    all_actions = _load_json_safe(ACTIONS_FILE, [])
    user_actions = []
    open_actions = []
    completed_actions = []

    for act in all_actions:
        target_person = act.get('target_person', '')
        created_by = act.get('created_by', '')
        recipients = act.get('recipients', [])
        
        is_relevant = (
            is_user_match(user_name, target_person) or
            is_user_match(user_name, created_by) or
            any(user_email and user_email in str(r).lower() for r in recipients)
        )
        if is_relevant:
            user_actions.append(act)
            status = act.get('status', 'Açık')
            if status in ['Tamamlandı', 'Kapatıldı', 'İptal Edildi']:
                completed_actions.append(act)
            else:
                open_actions.append(act)

    # 2. İşlem Kayıtları (data/islem_kayitlari.json)
    all_islemler = _load_json_safe(ISLEMLER_FILE, [])
    user_islemler = []
    for isl in all_islemler:
        kaydeden = isl.get('kaydeden', '')
        kapatan = isl.get('kapatan', '')
        if is_user_match(user_name, kaydeden) or is_user_match(user_name, kapatan):
            user_islemler.append(isl)

    # 3. Sertifikalar (data/personel_egitimler.json)
    all_certs = _load_json_safe(CERTS_FILE, [])
    user_certs = []
    expired_certs = []
    warning_certs = []
    valid_certs = []

    for cert in all_certs:
        personel = cert.get('personel', '')
        if is_user_match(user_name, personel):
            end_date_str = cert.get('bitis_tarihi', '')
            days_left = None
            status_tag = "Bilinmiyor"
            status_color = "#64748b"

            if end_date_str:
                try:
                    end_date = dt.strptime(end_date_str, '%Y-%m-%d').date()
                    days_left = (end_date - today).days
                    if days_left < 0:
                        status_tag = "🔴 Süresi Doldu"
                        status_color = "#ef4444"
                        expired_certs.append(cert)
                    elif days_left <= 60:
                        status_tag = f"🟡 {days_left} Gün Kaldı"
                        status_color = "#f59e0b"
                        warning_certs.append(cert)
                    else:
                        status_tag = f"🟢 Geçerli ({days_left} gün)"
                        status_color = "#10b981"
                        valid_certs.append(cert)
                except Exception as e:
                    logger.debug("sessiz gecildi [Exception/gec] get_user_metrics: %s", e)

            cert_with_meta = dict(cert)
            cert_with_meta['_days_left'] = days_left
            cert_with_meta['_status_tag'] = status_tag
            cert_with_meta['_status_color'] = status_color
            user_certs.append(cert_with_meta)

    user_certs.sort(key=lambda x: x.get('_days_left') if x.get('_days_left') is not None else 99999)

    # 4. Eğitim Planları (data/egitim_planlari.json)
    all_plans = _load_json_safe(PLANS_FILE, [])
    user_plans = []
    for plan in all_plans:
        personel = plan.get('personel', '')
        if is_user_match(user_name, personel):
            start_str = plan.get('planlanan_baslangic', '')
            days_to_start = None
            if start_str:
                try:
                    start_date = dt.strptime(start_str, '%Y-%m-%d').date()
                    days_to_start = (start_date - today).days
                except Exception as e:
                    logger.debug("sessiz gecildi [Exception/gec] get_user_metrics: %s", e)
            p_meta = dict(plan)
            p_meta['_days_to_start'] = days_to_start
            user_plans.append(p_meta)

    user_plans.sort(key=lambda x: x.get('_days_to_start') if x.get('_days_to_start') is not None else 99999)

    # 5. Periyodik Terminler (data/periyodik_terminler.json)
    all_termins = _load_json_safe(TERMINS_FILE, [])
    user_termins = []
    for t in all_termins:
        sorumlu = t.get('sorumlu_temsilci', '')
        s_email = t.get('sorumlu_email', '').strip().lower()
        t_santral = t.get('santral', '')

        is_resp = (
            is_user_match(user_name, sorumlu) or
            (user_email and user_email == s_email) or
            (user_plant and user_plant != 'Tümü' and user_plant == t_santral)
        )
        if is_resp:
            term_date_str = t.get('termin_tarihi', '')
            days_left = None
            if term_date_str:
                try:
                    term_date = dt.strptime(term_date_str, '%Y-%m-%d').date()
                    days_left = (term_date - today).days
                except Exception as e:
                    logger.debug("sessiz gecildi [Exception/gec] get_user_metrics: %s", e)
            t_meta = dict(t)
            t_meta['_days_left'] = days_left
            user_termins.append(t_meta)

    user_termins.sort(key=lambda x: x.get('_days_left') if x.get('_days_left') is not None else 99999)

    return {
        "user_actions": user_actions,
        "open_actions": open_actions,
        "completed_actions": completed_actions,
        "user_islemler": user_islemler,
        "user_certs": user_certs,
        "expired_certs": expired_certs,
        "warning_certs": warning_certs,
        "valid_certs": valid_certs,
        "user_plans": user_plans,
        "user_termins": user_termins
    }


@st.dialog("👤 Kişisel Panelim & Bireysel Takip", width="large")
def open_user_hub_dialog():
    """Kullanıcı Yönetim ve Bireysel Takip Modal Penceresi."""
    user = get_current_user()
    username = user.get('username') or st.session_state.get('username', 'kullanici')
    user_name = user.get('name', 'Kullanıcı')
    user_role = user.get('role') or 'Operatör'
    user_plant = user.get('plant', 'Tümü')
    user_email = user.get('email', '')
    user_phone = user.get('phone', '')

    metrics = get_user_metrics(user)

    try:
        from config.company import brand_text as _uhbt
        _uhb = _uhbt().upper()
    except Exception:
        _uhb = ""
    st.markdown(f"""
    <div style='background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%); border-radius: 12px; padding: 18px 22px; margin-bottom: 20px; border-left: 5px solid #F47B20; box-shadow: 0 4px 15px rgba(0,0,0,0.1);'>
        <div style='display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;'>
            <div>
                <div style='font-size: 11px; font-weight: 700; color: #38bdf8; text-transform: uppercase; letter-spacing: 1.5px;'>{_uhb} · KİŞİSEL PANEL</div>
                <h3 style='color: #ffffff; margin: 4px 0 2px 0; font-size: 22px; font-weight: 700;'>{user_name}</h3>
                <div style='color: #cbd5e1; font-size: 13px;'>
                    <span style='color: #F47B20; font-weight: 600;'>{user_role}</span> · 
                    <span>🏭 Santral: <strong>{user_plant}</strong></span> · 
                    <span>🔑 Kullanıcı: <code style='color: #93c5fd; background: rgba(255,255,255,0.08); padding: 1px 6px; border-radius: 4px;'>{username}</code></span>
                </div>
            </div>
            <div style='display: flex; gap: 12px;'>
                <div style='background: rgba(255,255,255,0.07); padding: 8px 14px; border-radius: 8px; text-align: center;'>
                    <div style='color: #38bdf8; font-size: 18px; font-weight: 800;'>{len(metrics["open_actions"])}</div>
                    <div style='color: #94a3b8; font-size: 10px; font-weight: 600; text-transform: uppercase;'>Açık Aksiyon</div>
                </div>
                <div style='background: rgba(255,255,255,0.07); padding: 8px 14px; border-radius: 8px; text-align: center;'>
                    <div style='color: {"#ef4444" if (len(metrics["expired_certs"]) + len(metrics["warning_certs"])) > 0 else "#10b981"}; font-size: 18px; font-weight: 800;'>
                        {len(metrics["expired_certs"]) + len(metrics["warning_certs"])}
                    </div>
                    <div style='color: #94a3b8; font-size: 10px; font-weight: 600; text-transform: uppercase;'>Kritik Sertifika</div>
                </div>
                <div style='background: rgba(255,255,255,0.07); padding: 8px 14px; border-radius: 8px; text-align: center;'>
                    <div style='color: #f59e0b; font-size: 18px; font-weight: 800;'>{len(metrics["user_plans"]) + len(metrics["user_termins"])}</div>
                    <div style='color: #94a3b8; font-size: 10px; font-weight: 600; text-transform: uppercase;'>Yaklaşan Plan</div>
                </div>
            </div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    from theme import render_horizontal_tabs as _uh_htabs
    _uh_tab_labels = [
        f"🎯 Görev & Aksiyonlarım ({len(metrics['open_actions'])})",
        f"📜 Sertifikalarım & GWO ({len(metrics['user_certs'])})",
        f"📅 Eğitim & Termin Takvimi ({len(metrics['user_plans']) + len(metrics['user_termins'])})",
        "👤 Profilim & Bilgi Güncelleme",
    ]
    _active_uh_tab = _uh_htabs(_uh_tab_labels, key="user_hub_active_tab")
    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    # =========================================================================
    # TAB 1: GÖREV & AKSİYONLARIM
    # =========================================================================
    if _active_uh_tab == _uh_tab_labels[0]:
        col_kpi1, col_kpi2, col_kpi3, col_kpi4 = st.columns(4)
        with col_kpi1:
            st.metric("Toplam Aksiyon Kaydı", len(metrics["user_actions"]))
        with col_kpi2:
            st.metric("Bekleyen / Açık Aksiyon", len(metrics["open_actions"]), delta=f"{len(metrics['open_actions'])} aktif", delta_color="inverse")
        with col_kpi3:
            high_pri = sum(1 for a in metrics["open_actions"] if a.get('priority') in ['Yüksek', 'Kritik'])
            st.metric("Yüksek Öncelikli", high_pri)
        with col_kpi4:
            total_mwh = sum(float(a.get('impact_mwh', 0) or 0) for a in metrics["open_actions"])
            st.metric("Etkilenen Kayıp (MWh)", f"{total_mwh:,.1f}")

        st.markdown("---")

        filter_status = st.radio("Aksiyon Filtresi:", ["Sadece Açık / Devam Edenler", "Tümü"], horizontal=True, key="hub_task_filter")
        target_list = metrics["open_actions"] if "Açık" in filter_status else metrics["user_actions"]

        if not target_list:
            st.info("🎉 Harika! Üzerinizde atanmış açık bir aksiyon veya görev bulunmuyor.")
        else:
            for idx, act in enumerate(target_list):
                act_id = act.get('id', f'ACT-{idx}')
                plant = act.get('plant', '-')
                turbs = act.get('turbines', [])
                turbs_str = ", ".join(turbs) if isinstance(turbs, list) else str(turbs)
                anomaly_type = act.get('anomaly_type', 'Genel Anomali')
                priority = act.get('priority', 'Normal')
                status = act.get('status', 'Açık')
                created_at = act.get('created_at', '-')
                impact = act.get('impact_mwh', 0.0)
                subject = act.get('subject', 'Aksiyon Kaydı')
                notes = act.get('notes', '')

                pri_color = "#ef4444" if priority in ['Kritik', 'Yüksek'] else "#3b82f6"
                status_color = "#10b981" if status in ['Tamamlandı', 'Kapatıldı'] else "#f59e0b"

                with st.container():
                    st.markdown(f"""
                    <div style='background: #ffffff; border: 1px solid #e2e8f0; border-left: 5px solid {pri_color}; border-radius: 8px; padding: 12px 16px; margin-bottom: 12px; box-shadow: 0 1px 3px rgba(0,0,0,0.05);'>
                        <div style='display: flex; justify-content: space-between; align-items: flex-start; flex-wrap: wrap;'>
                            <div>
                                <span style='font-size: 11px; font-weight: 700; color: #64748b;'>{act_id}</span> · 
                                <strong style='color: #0f172a; font-size: 14px;'>{subject}</strong>
                            </div>
                            <div style='display: flex; gap: 6px; margin-top: 4px;'>
                                <span style='background: {pri_color}22; color: {pri_color}; font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 4px;'>{priority}</span>
                                <span style='background: {status_color}22; color: {status_color}; font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 4px;'>{status}</span>
                            </div>
                        </div>
                        <div style='font-size: 12px; color: #475569; margin-top: 6px;'>
                            🏭 <strong>{plant}</strong> | 🌀 Türbin: <strong style='color: #007BC0;'>{turbs_str}</strong> | 📊 Anomali: <strong>{anomaly_type}</strong> | ⚡ Kayıp: <strong>{impact} MWh</strong> | 📅 Açılış: {created_at}
                        </div>
                    </div>
                    """, unsafe_allow_html=True)

                    with st.expander(f"📝 {act_id} Not Ekle veya Kapat"):
                        st.markdown(f"**Açıklama / Notlar:** {notes if notes else 'Detay not bulunmuyor.'}")
                        new_note = st.text_input("Gelişme / Müdahale Notu:", key=f"note_in_{act_id}")
                        c_act1, c_act2 = st.columns([1.5, 1.5])
                        with c_act1:
                            if st.button("💾 Notu Kaydet", key=f"btn_save_note_{act_id}"):
                                if new_note:
                                    all_acts = _load_json_safe(ACTIONS_FILE, [])
                                    for a in all_acts:
                                        if a.get('id') == act_id:
                                            hist = a.get('history', [])
                                            hist.append({
                                                "date": dt.now().strftime('%d.%m.%Y %H:%M'),
                                                "user": user_name,
                                                "action": "Kişisel Panelden Not Eklendi",
                                                "note": new_note
                                            })
                                            a['history'] = hist
                                            break
                                    _save_json_safe(ACTIONS_FILE, all_acts)
                                    log_activity("Kişisel Panel", "Görevler", "Aksiyon", "GÜNCELLEME", f"{act_id} aksiyonuna not eklendi", plant)
                                    st.success("Not başarıyla kaydedildi!")
                                    st.rerun()
                        with c_act2:
                            if status not in ['Tamamlandı', 'Kapatıldı']:
                                if st.button("✅ Aksiyonu Tamamla & Kapat", key=f"btn_close_act_{act_id}", type="primary"):
                                    all_acts = _load_json_safe(ACTIONS_FILE, [])
                                    for a in all_acts:
                                        if a.get('id') == act_id:
                                            a['status'] = 'Tamamlandı'
                                            a['closure_date'] = dt.now().strftime('%d.%m.%Y %H:%M')
                                            a['closure_notes'] = new_note or "Kişisel panel üzerinden kullanıcı tarafından tamamlandı."
                                            hist = a.get('history', [])
                                            hist.append({
                                                "date": dt.now().strftime('%d.%m.%Y %H:%M'),
                                                "user": user_name,
                                                "action": "Kişisel Panelden Tamamlandı",
                                                "note": new_note or "Aksiyon tamamlandı."
                                            })
                                            a['history'] = hist
                                            break
                                    _save_json_safe(ACTIONS_FILE, all_acts)
                                    log_activity("Kişisel Panel", "Görevler", "Aksiyon", "KAPATMA", f"{act_id} tamamlandı olarak kapatıldı", plant)
                                    st.success(f"{act_id} aksiyonu başarıyla tamamlandı!")
                                    st.rerun()

        if metrics["user_islemler"]:
            st.markdown("#### 🛠️ İlgili Olduğunuz Operasyonel İşlem Kayıtları")
            for isl in metrics["user_islemler"][:5]:
                st.markdown(f"""
                <div style='font-size: 12px; background: #f8fafc; border: 1px solid #e2e8f0; padding: 6px 12px; border-radius: 6px; margin-bottom: 6px;'>
                    <strong>{isl.get('id')}</strong>: {isl.get('santral')} - {isl.get('sistem')} ({isl.get('olay')}) · <em>{isl.get('durum')}</em>
                </div>
                """, unsafe_allow_html=True)

    # =========================================================================
    # TAB 2: SERTİFİKALARIM & GWO
    # =========================================================================
    elif _active_uh_tab == _uh_tab_labels[1]:
        c_kpi1, c_kpi2, c_kpi3, c_kpi4 = st.columns(4)
        with c_kpi1:
            st.metric("Kayıtlı Sertifikalar", len(metrics["user_certs"]))
        with c_kpi2:
            st.metric("Geçerli Sertifikalar", len(metrics["valid_certs"]))
        with c_kpi3:
            st.metric("Süresi Yaklaşan (<60 gün)", len(metrics["warning_certs"]), delta="Yenileme Gerekiyor" if metrics["warning_certs"] else None, delta_color="inverse")
        with c_kpi4:
            st.metric("Süresi Dolan", len(metrics["expired_certs"]), delta="Erişim Riski!" if metrics["expired_certs"] else None, delta_color="inverse")

        st.markdown("---")

        if not metrics["user_certs"]:
            st.info(f"'{user_name}' adına sistemde kayıtlı bir sertifika bulunmamaktadır.")
        else:
            if metrics["expired_certs"] or metrics["warning_certs"]:
                st.warning(f"⚠️ Dikkat: Toplam **{len(metrics['expired_certs'])}** adet süresi dolmuş, **{len(metrics['warning_certs'])}** adet süresi yaklaşan sertifikanız bulunmaktadır. Saha İSG ve operasyon emniyeti açısından lütfen yenileme planlamasını başlatınız.")

            for cert in metrics["user_certs"]:
                c_name = cert.get('egitim_adi', 'Eğitim')
                c_cat = cert.get('egitim_kategori', 'Genel')
                c_kurum = cert.get('kurum', '-')
                c_no = cert.get('sertifika_no', '-')
                c_start = cert.get('baslangic_tarihi', '-')
                c_end = cert.get('bitis_tarihi', '-')
                c_notes = cert.get('notlar', '')
                c_status = cert.get('_status_tag', 'Bilinmiyor')
                c_color = cert.get('_status_color', '#64748b')

                st.markdown(f"""
                <div style='background: #ffffff; border: 1px solid #e2e8f0; border-left: 5px solid {c_color}; border-radius: 8px; padding: 12px 16px; margin-bottom: 10px;'>
                    <div style='display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap;'>
                        <div>
                            <span style='font-size: 11px; font-weight: 700; color: #0284c7; background: #e0f2fe; padding: 2px 6px; border-radius: 4px;'>{c_cat}</span>
                            <strong style='color: #0f172a; font-size: 14px; margin-left: 6px;'>{c_name}</strong>
                        </div>
                        <div>
                            <span style='background: {c_color}22; color: {c_color}; font-size: 12px; font-weight: 700; padding: 3px 10px; border-radius: 6px;'>{c_status}</span>
                        </div>
                    </div>
                    <div style='display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 8px; margin-top: 8px; font-size: 12px; color: #475569;'>
                        <div>📜 <strong>No:</strong> <code>{c_no}</code></div>
                        <div>🏢 <strong>Kurum:</strong> {c_kurum}</div>
                        <div>📅 <strong>Başlangıç:</strong> {c_start}</div>
                        <div>⏳ <strong>Geçerlilik Bitiş:</strong> <strong style='color: {c_color};'>{c_end}</strong></div>
                    </div>
                    {f"<div style='font-size: 11px; color: #64748b; margin-top: 6px; background: #f8fafc; padding: 4px 8px; border-radius: 4px;'>ℹ️ {c_notes}</div>" if c_notes else ""}
                </div>
                """, unsafe_allow_html=True)

    # =========================================================================
    # TAB 3: EĞİTİM & TERMİN TAKVİMİ
    # =========================================================================
    elif _active_uh_tab == _uh_tab_labels[2]:
        st.markdown("#### 🎓 Planlanan Kişisel Eğitimleriniz")
        if not metrics["user_plans"]:
            st.info("Adınıza planlanmış yaklaşan bir eğitim oturumu bulunmuyor.")
        else:
            for plan in metrics["user_plans"]:
                p_name = plan.get('egitim_adi', '-')
                p_cat = plan.get('egitim_kategori', '-')
                p_kurum = plan.get('egitim_kurumu', '-')
                p_loc = plan.get('egitim_yeri', '-')
                p_start = plan.get('planlanan_baslangic', '-')
                p_end = plan.get('planlanan_bitis', '-')
                p_durum = plan.get('durum', 'Planlandı')
                days_to_start = plan.get('_days_to_start')

                badge_str = f"⏳ {days_to_start} Gün Kaldı" if days_to_start is not None and days_to_start >= 0 else "Tamamlandı / Geçti"

                st.markdown(f"""
                <div style='background: #ffffff; border: 1px solid #e2e8f0; border-left: 5px solid #007BC0; border-radius: 8px; padding: 12px 16px; margin-bottom: 10px;'>
                    <div style='display: flex; justify-content: space-between; align-items: center;'>
                        <div>
                            <strong style='color: #0f172a; font-size: 14px;'>{p_name}</strong>
                            <span style='font-size: 11px; color: #64748b;'>({p_cat})</span>
                        </div>
                        <span style='background: #007BC022; color: #007BC0; font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 4px;'>{p_durum}</span>
                    </div>
                    <div style='font-size: 12px; color: #475569; margin-top: 6px;'>
                        📅 <strong>Tarih:</strong> {p_start} – {p_end} ({badge_str}) | 🏢 <strong>Kurum/Yer:</strong> {p_kurum} ({p_loc})
                    </div>
                </div>
                """, unsafe_allow_html=True)

        st.markdown("---")
        st.markdown("#### ⚖️ Sorumlu Olduğunuz Santral / Yasal Periyodik Terminler")
        if not metrics["user_termins"]:
            st.info("Sorumluluğunuzda veya sahanızda yaklaşan yasal periyodik termin bulunmuyor.")
        else:
            for t in metrics["user_termins"]:
                t_santral = t.get('santral', '-')
                t_olay = t.get('olay_adi', '-')
                t_cat = t.get('kategori', '-')
                t_date = t.get('termin_tarihi', '-')
                t_kurum = t.get('akredite_kurum', '-')
                days_left = t.get('_days_left')

                t_color = "#ef4444" if (days_left is not None and days_left < 15) else ("#f59e0b" if (days_left is not None and days_left < 45) else "#10b981")

                st.markdown(f"""
                <div style='background: #ffffff; border: 1px solid #e2e8f0; border-left: 5px solid {t_color}; border-radius: 8px; padding: 10px 14px; margin-bottom: 8px;'>
                    <div style='display: flex; justify-content: space-between;'>
                        <strong style='color: #0f172a; font-size: 13px;'>{t_olay}</strong>
                        <span style='color: {t_color}; font-weight: 700; font-size: 11px;'>Termin: {t_date} ({days_left if days_left is not None else '-'} gün)</span>
                    </div>
                    <div style='font-size: 11px; color: #64748b; margin-top: 4px;'>
                        🏭 {t_santral} | 📂 {t_cat} | 🏢 Akredite Kurum: {t_kurum}
                    </div>
                </div>
                """, unsafe_allow_html=True)

    # =========================================================================
    # TAB 4: PROFİLİM & BİLGİ GÜNCELLEME
    # =========================================================================
    elif _active_uh_tab == _uh_tab_labels[3]:
        st.markdown("#### 👤 İletişim Bilgileri ve Hesap Güvenliği")
        st.markdown("Aşağıdaki alanlardan kurumsal telefon, e-posta adresinizi ve oturum açma şifrenizi güncelleyebilirsiniz.")

        from repositories.user_repository import load_users as repo_load_users, save_users as repo_save_users
        users_data = repo_load_users()
        user_record = users_data.get(username, {})

        with st.form("user_profile_edit_form", clear_on_submit=False):
            col_p1, col_p2 = st.columns(2)
            with col_p1:
                st.text_input("Ad Soyad", value=user_name, disabled=True, help="Ad soyad bilgisi kurumsal İK entegrasyonu ile yönetilmektedir.")
                st.text_input("Kullanıcı Adı", value=username, disabled=True)
                st.text_input("Görev / Rol", value=user_role, disabled=True)
            with col_p2:
                st.text_input("Sorumlu Saha / Santral", value=user_plant, disabled=True)
                new_phone = st.text_input("📞 Telefon Numarası", value=user_record.get('phone', user_phone))
                new_email = st.text_input("✉️ Kurumsal E-Posta", value=user_record.get('email', user_email))

            st.markdown("##### 🔒 Şifre Değiştirme (İsteğe Bağlı)")
            st.caption("Şifrenizi değiştirmek istemiyorsanız bu alanları boş bırakınız.")
            col_pwd1, col_pwd2, col_pwd3 = st.columns(3)
            with col_pwd1:
                curr_pwd = st.text_input("Mevcut Şifre", type="password", help="Şifrenizi değiştirmek için mevcut şifrenizi girmeniz zorunludur.")
            with col_pwd2:
                new_pwd = st.text_input("Yeni Şifre (En az 4 karakter)", type="password")
            with col_pwd3:
                confirm_pwd = st.text_input("Yeni Şifre (Tekrar)", type="password")

            btn_save = st.form_submit_button("💾 Profil Bilgilerini Güncelle", type="primary", use_container_width=True)

            if btn_save:
                if not new_email or '@' not in new_email:
                    st.error("Lütfen geçerli bir kurumsal e-posta adresi giriniz.")
                else:
                    pwd_changed = False
                    has_pwd_error = False
                    if new_pwd or confirm_pwd or curr_pwd:
                        if not curr_pwd:
                            st.error("Şifre değiştirebilmek için mevcut şifrenizi girmelisiniz.")
                            has_pwd_error = True
                        elif new_pwd != confirm_pwd:
                            st.error("Girdiğiniz yeni şifreler birbiriyle eşleşmiyor!")
                            has_pwd_error = True
                        elif len(new_pwd) < 4:
                            st.error("Yeni şifre en az 4 karakter olmalıdır.")
                            has_pwd_error = True
                        else:
                            stored_hash = user_record.get('password_hash', '')
                            stored_plain = user_record.get('password', '')
                            auth_ok = False
                            if stored_hash and check_password_hash(stored_hash, curr_pwd):
                                auth_ok = True
                            elif stored_plain and stored_plain == curr_pwd:
                                auth_ok = True

                            if not auth_ok:
                                st.error("Mevcut şifrenizi hatalı girdiniz! Bilgiler güncellenmedi.")
                                has_pwd_error = True
                            else:
                                pwd_changed = True

                    if not has_pwd_error:
                        if username in users_data:
                            users_data[username]['phone'] = new_phone
                            users_data[username]['email'] = new_email
                            if pwd_changed:
                                users_data[username]['password_hash'] = generate_password_hash(new_pwd)
                                users_data[username].pop('password', None)

                            if repo_save_users(users_data):
                                st.session_state.user['phone'] = new_phone
                                st.session_state.user['email'] = new_email
                                if pwd_changed:
                                    st.session_state.user['password_hash'] = users_data[username]['password_hash']

                                detail_msg = f"Kullanıcı profil bilgileri güncellendi (Tel: {new_phone}, E-posta: {new_email})"
                                if pwd_changed:
                                    detail_msg += " [Şifre Değiştirildi]"
                                log_activity("Kişisel Panel", "Profil Ayarları", "Profil", "GÜNCELLEME", detail_msg, user_plant)

                                st.success("✅ Profil bilgileriniz başarıyla güncellendi!")
                                st.toast("Profil güncellendi!", icon="✅")
                                st.rerun()
                        else:
                            st.error(f"Kullanıcı kaydı ('{username}') veritabanında bulunamadı.")


def render_sidebar_user_hub(module_key="general"):
    """
    Her modülde sol menünün en altında çağrılan kişisel alan bileşeni.
    - Kullanıcı özet bilgisi
    - Hızlı sayaç rozetleri (Aksiyon, Sertifika, Takvim)
    - Modal Açma Butonu
    - Hızlı Açılır Çekmece (Expander)
    """
    user = get_current_user()
    user_name = user.get('name', 'Kullanıcı')
    user_role = user.get('role') or 'Operatör'

    metrics = get_user_metrics(user)
    n_open = len(metrics["open_actions"])
    n_certs = len(metrics["user_certs"])
    n_crit_certs = len(metrics["expired_certs"]) + len(metrics["warning_certs"])
    n_upcoming = len(metrics["user_plans"]) + len(metrics["user_termins"])

    st.sidebar.markdown("---")

    crit_badge = f"<span style='background: #ef4444; color: #fff; font-size: 10px; font-weight: 700; padding: 1px 6px; border-radius: 8px; margin-left: 4px;'>{n_crit_certs} UYARI</span>" if n_crit_certs > 0 else ""

    open_color = "#f59e0b" if n_open > 0 else "#10b981"
    cert_color = "#ef4444" if n_crit_certs > 0 else "#38bdf8"

    card_html = f"""
    <div style='background: linear-gradient(180deg, #0f172a 0%, #1e293b 100%); border: 1px solid rgba(0, 195, 255, 0.25); border-radius: 10px; padding: 10px 12px; margin-bottom: 8px;'>
        <div style='display: flex; justify-content: space-between; align-items: center;'>
            <div style='font-size: 10px; font-weight: 800; color: #38bdf8; text-transform: uppercase; letter-spacing: 1px;'>
                👤 BİREYSEL YÖNETİM
            </div>
            {crit_badge}
        </div>
        <div style='color: #ffffff; font-weight: 700; font-size: 13px; margin: 3px 0 1px 0;'>{user_name}</div>
        <div style='color: #94a3b8; font-size: 11px;'>{user_role}</div>
        <div style='display: flex; justify-content: space-between; margin-top: 8px; padding-top: 6px; border-top: 1px solid rgba(255,255,255,0.08); font-size: 11px;'>
            <span title='Açık Görev & Aksiyon'>🎯 <strong style='color: {open_color};'>{n_open}</strong> Görev</span>
            <span title='Sertifikalarım'>📜 <strong style='color: {cert_color};'>{n_certs}</strong> Belge</span>
            <span title='Yaklaşan Plan & Termin'>📅 <strong style='color: #a78bfa;'>{n_upcoming}</strong> Plan</span>
        </div>
    </div>
    """
    render_html_block(card_html, sidebar=True)

    if st.sidebar.button("👤 Kişisel Paneli Aç (Detay & Düzenle)", key=f"btn_open_hub_{module_key}", use_container_width=True, type="primary"):
        open_user_hub_dialog()

    with st.sidebar.expander("⚡ Hızlı Bireysel Görünüm", expanded=False):
        if n_open > 0:
            st.markdown(f"**🎯 Açık Aksiyonlar ({n_open}):**")
            for a in metrics["open_actions"][:3]:
                a_subj = a.get('subject', 'Aksiyon')
                if len(a_subj) > 32:
                    a_subj = a_subj[:30] + "..."
                st.caption(f"• **{a.get('id')}**: {a_subj} ({a.get('priority', 'Normal')})")
        else:
            st.caption("✅ Bekleyen açık aksiyonunuz bulunmuyor.")

        if n_crit_certs > 0:
            st.markdown(f"**⚠️ Kritik Sertifikalar ({n_crit_certs}):**")
            for c in (metrics["expired_certs"] + metrics["warning_certs"])[:3]:
                st.caption(f"• **{c.get('egitim_adi', 'Sertifika')}**: {c.get('_status_tag')}")
        else:
            st.caption("✅ Tüm sertifikalarınız güncel.")

        if n_upcoming > 0:
            st.markdown(f"**📅 Yaklaşan İlk Plan:**")
            if metrics["user_plans"]:
                p = metrics["user_plans"][0]
                st.caption(f"• {p.get('egitim_adi')}: {p.get('planlanan_baslangic')}")
            elif metrics["user_termins"]:
                t = metrics["user_termins"][0]
                st.caption(f"• {t.get('olay_adi')}: {t.get('termin_tarihi')}")

    # Yalnizca Hub + yalnizca Sistem Yoneticisi: Admin Paneli girisi.
    # Yetkisiz kullaniciya dugme hic gosterilmez (sayfa kapisi da fail-closed).
    if module_key == "hub" and user_role == "Sistem Yöneticisi":
        st.sidebar.markdown("---")
        if st.sidebar.button("🛡️ Admin Paneli", key="btn_hub_admin_panel",
                             use_container_width=True,
                             help="Kullanici, santral, rol ve ana-veri yonetimi (yalnizca yonetici)"):
            st.session_state['hub_nav_admin'] = True
            st.rerun()
