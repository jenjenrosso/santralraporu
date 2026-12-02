"""
Tab 1: Personel Yetkinlik & Sertifika Takibi (Certificates Tab)
"""
import streamlit as st
import pandas as pd
import json
import os
import datetime
from theme import render_section_header, render_metric_card, get_logo_base64
from audit_logger import log_activity
from utils.recipient_helper import is_authorized_trial_email
from config.settings import settings
from services.training_service import (
    save_certificates,
    get_schedule_config,
    calculate_next_run
)
from views_isletme.training_tabs.mail_helper import dispatch_training_email
import logging
logger = logging.getLogger(__name__)


def render_cert_tab(df_certs: pd.DataFrame, cert_data: list, plan_data: list) -> None:
    """Renders Personnel Qualifications & Certificate Tracking Tab."""
    if not df_certs.empty:
        total_certs = len(df_certs)
        total_persons = df_certs['personel'].nunique()
        total_plants = df_certs['saha'].nunique()
        valid_mask = df_certs['kalan_gun'] > 90
        expiring_mask = (df_certs['kalan_gun'] >= 0) & (df_certs['kalan_gun'] <= 90)
        expired_mask = df_certs['kalan_gun'] < 0
        valid_certs = int(valid_mask.sum())
        expiring_soon = int(expiring_mask.sum())
        expired_certs = int(expired_mask.sum())
        total_critical = expiring_soon + expired_certs
        planned_critical = int(((expiring_mask | expired_mask) & (df_certs['planlandi'] == True)).sum())
        unplanned_critical = total_critical - planned_critical

        r1_c1, r1_c2, r1_c3 = st.columns(3)
        with r1_c1:
            render_metric_card("Kayıtlı Personel", f"{total_persons}", "kişi", "blue")
        with r1_c2:
            render_metric_card("Toplam Sertifika", f"{total_certs}", f"{total_plants} saha", "blue")
        with r1_c3:
            render_metric_card("Geçerli Sertifikalar", f"{valid_certs}", f"%{(valid_certs/total_certs*100):.1f}", "green")

        st.markdown("<div style='margin-top: 8px;'></div>", unsafe_allow_html=True)
        r2_c1, r2_c2, r2_c3 = st.columns(3)
        with r2_c1:
            render_metric_card("Yenileme Yaklaşan", f"{expiring_soon}", "≤ 90 gün", "orange" if expiring_soon > 0 else "green")
        with r2_c2:
            render_metric_card("Süresi Dolanlar", f"{expired_certs}", "kritik", "red" if expired_certs > 0 else "green")
        with r2_c3:
            render_metric_card("Planlama Bekleyen", f"{unplanned_critical}", f"{planned_critical} planlandı", "red" if unplanned_critical > 0 else "green")

    st.markdown("<br>", unsafe_allow_html=True)

    # 4 ADET POP-UP / FİLTRELEME ÇUBUĞU
    render_section_header("🔍 Sertifika Filtreleri")
    col_pop_saha, col_pop1, col_pop2, col_pop3 = st.columns(4)

    all_plants = sorted(df_certs['saha'].unique().tolist()) if not df_certs.empty else []
    with col_pop_saha:
        selected_plant_filter = st.selectbox("🏭 1. Saha / Santral:", ["Tüm Sahalar"] + all_plants, key="t1_saha_sel")

    all_categories = sorted(df_certs['egitim_kategori'].unique().tolist()) if not df_certs.empty else []
    with col_pop1:
        selected_cert_filter = st.selectbox("📜 2. Eğitim Türü:", ["Tüm Eğitimler"] + all_categories, key="t1_cat_sel")

    df_plant_scoped = df_certs if selected_plant_filter == "Tüm Sahalar" else df_certs[df_certs['saha'] == selected_plant_filter]
    all_personnel = sorted(df_plant_scoped['personel'].unique().tolist()) if not df_plant_scoped.empty else []
    with col_pop2:
        selected_person_filter = st.selectbox("👤 3. Personel Seçimi:", ["Tüm Personeller"] + all_personnel, key="t1_pers_sel")

    with col_pop3:
        selected_status_filter = st.selectbox("⏳ 4. Geçerlilik Durumu:", [
            "Tüm Durumlar",
            "🟢 Sertifika Geçerli (> 90 Gün)",
            "🟠 Yenileme Zamanı Yaklaşıyor (≤ 90 Gün)",
            "🔴 Süresi Geçti (< 0 Gün)",
            "⚠️ Dikkat Edilmesi Gerekenler (Yaklaşan + Süresi Dolan)",
            "⏳ Planlama Bekleyenler (Mail Kapsamında)",
            "✅ Planlananlar (Mailden Muaf)"
        ], key="t1_stat_sel")

    # Filtre Uygula
    df_filtered = df_certs.copy() if not df_certs.empty else pd.DataFrame()
    if not df_filtered.empty:
        if selected_plant_filter != "Tüm Sahalar":
            df_filtered = df_filtered[df_filtered['saha'] == selected_plant_filter]
        if selected_cert_filter != "Tüm Eğitimler":
            df_filtered = df_filtered[df_filtered['egitim_kategori'] == selected_cert_filter]
        if selected_person_filter != "Tüm Personeller":
            df_filtered = df_filtered[df_filtered['personel'] == selected_person_filter]

        if selected_status_filter == "🟢 Sertifika Geçerli (> 90 Gün)":
            df_filtered = df_filtered[df_filtered['kalan_gun'] > 90]
        elif selected_status_filter == "🟠 Yenileme Zamanı Yaklaşıyor (≤ 90 Gün)":
            df_filtered = df_filtered[(df_filtered['kalan_gun'] >= 0) & (df_filtered['kalan_gun'] <= 90)]
        elif selected_status_filter == "🔴 Süresi Geçti (< 0 Gün)":
            df_filtered = df_filtered[df_filtered['kalan_gun'] < 0]
        elif selected_status_filter == "⚠️ Dikkat Edilmesi Gerekenler (Yaklaşan + Süresi Dolan)":
            df_filtered = df_filtered[df_filtered['kalan_gun'] <= 90]
        elif selected_status_filter == "⏳ Planlama Bekleyenler (Mail Kapsamında)":
            df_filtered = df_filtered[df_filtered['planlandi'] == False]
        elif selected_status_filter == "✅ Planlananlar (Mailden Muaf)":
            df_filtered = df_filtered[df_filtered['planlandi'] == True]

    st.markdown("<br>", unsafe_allow_html=True)

    # TABLO
    render_section_header("📋 Personel Yetkinlik & Sertifika Tablosu")
    if df_filtered.empty:
        st.warning("Seçilen kriterlere uygun eğitim veya sertifika kaydı bulunamadı.")
    else:
        table_rows = []
        for idx, r in df_filtered.iterrows():
            kalan = r['kalan_gun']
            durum = r['durum']
            is_plan = r.get('planlandi', False)
            plan_str = "✅ Planlandı (Muaf)" if is_plan else "⏳ Planlama Bekliyor"
            kalan_str = f"🔴 {abs(kalan)} gün geçti" if kalan < 0 else (f"🟠 {kalan} gün kaldı" if kalan <= 90 else f"🟢 {kalan} gün kaldı")
            b_tar = r['baslangic_dt'].strftime('%d.%m.%Y') if pd.notna(r['baslangic_dt']) else str(r['baslangic_tarihi'])
            son_tar = r['bitis_dt'].strftime('%d.%m.%Y') if pd.notna(r['bitis_dt']) else str(r['bitis_tarihi'])

            table_rows.append({
                "Personel Adı": r['personel'],
                "Saha / Santral": r.get('saha') or "",
                "Eğitim / Sertifika Adı": r['egitim_adi'],
                "Kategori": r['egitim_kategori'],
                "Veriliş Tarihi": b_tar,
                "Son Geçerlilik": son_tar,
                "Kalan Süre": kalan_str,
                "Durum": durum,
                "Planlama Durumu": plan_str,
                "Sertifika No": r.get('sertifika_no', '-'),
                "Eğitim Kurumu": r.get('kurum', '-'),
                "Notlar": r.get('notlar', '-')
            })

        df_show = pd.DataFrame(table_rows)

        def highlight_status(val):
            if "🔴" in str(val): return 'background-color: #fee2e2; color: #991b1b; font-weight: bold;'
            elif "🟠" in str(val): return 'background-color: #fef3c7; color: #92400e; font-weight: bold;'
            elif "🟢" in str(val) or "✅ Planlandı" in str(val): return 'background-color: #dcfce7; color: #166534; font-weight: bold;'
            elif "⏳ Planlama Bekliyor" in str(val): return 'background-color: #f1f5f9; color: #475569; font-weight: bold;'
            return ''

        styled_df = df_show.style.map(highlight_status, subset=['Kalan Süre', 'Durum', 'Planlama Durumu']).set_properties(**{'border': '1px solid #e2e8f0'})
        st.dataframe(
            styled_df,
            width="stretch",
            hide_index=True,
            column_config={
                "Personel Adı": st.column_config.TextColumn("Personel Adı", width="medium"),
                "Saha / Santral": st.column_config.TextColumn("Saha / Santral", width="medium"),
                "Eğitim / Sertifika Adı": st.column_config.TextColumn("Eğitim / Sertifika Adı", width="large"),
                "Kategori": st.column_config.TextColumn("Kategori", width="small"),
                "Veriliş Tarihi": st.column_config.TextColumn("Veriliş Tarihi", width="small"),
                "Son Geçerlilik": st.column_config.TextColumn("Son Geçerlilik", width="small"),
                "Kalan Süre": st.column_config.TextColumn("Kalan Süre", width="small"),
                "Durum": st.column_config.TextColumn("Durum", width="medium"),
                "Planlama Durumu": st.column_config.TextColumn("Planlama Durumu", width="medium"),
                "Sertifika No": st.column_config.TextColumn("Sertifika No", width="small"),
                "Eğitim Kurumu": st.column_config.TextColumn("Eğitim Kurumu", width="medium"),
                "Notlar": st.column_config.TextColumn("Açıklama / Kapsam", width="large")
            }
        )

    st.markdown("<br>", unsafe_allow_html=True)

    # YENİ SERTİFİKA EKLEME
    render_section_header("➕ Yeni Personel Eğitimi / Sertifikası Ekle")
    with st.expander("📝 Yeni Eğitim & Sertifika Giriş Formu", expanded=False):
        with st.form("add_cert_form_t1", clear_on_submit=True):
            f_c1, f_c2 = st.columns(2)
            with f_c1:
                p_existing = sorted(df_certs['personel'].unique().tolist()) if not df_certs.empty else []
                p_choice = st.selectbox("Personel Seçiniz veya Yeni İsim Yazınız:", ["-- Yeni Personel Ekle --"] + p_existing)
                new_person_name = st.text_input("Personel Adı Soyadı:", placeholder="Örn: Mehmet Sait Karaoğlu") if p_choice == "-- Yeni Personel Ekle --" else p_choice
                try:
                    from config.plant_registry import list_plant_ids as _cert_pids
                    saha_list = _cert_pids() + ["Tümü / Merkez"]
                except Exception:
                    saha_list = ["Tümü / Merkez"]
                new_saha_choice = st.selectbox("Sorumlu Saha / Santral:", saha_list)
                cat_existing = sorted(df_certs['egitim_kategori'].unique().tolist()) if not df_certs.empty else ["GWO Eğitimi", "EKAT Eğitimi", "Temel Elektrik", "İlk Yardım", "Yangın Eğitimi"]
                cat_choice = st.selectbox("Eğitim Kategorisi:", cat_existing + ["-- Yeni Kategori Ekle --"])
                new_cat_name = st.text_input("Yeni Kategori Adı:", placeholder="Örn: Yüksekte Çalışma & Kurtarma") if cat_choice == "-- Yeni Kategori Ekle --" else cat_choice
                new_cert_title = st.text_input("Sertifika / Eğitim Tam Adı:", placeholder="Örn: GWO - BST (Temel Güvenlik Eğitimi)")
                new_cert_no = st.text_input("Sertifika / Belge No:", placeholder="Örn: GWO-TR-2024-9988")

            with f_c2:
                new_provider = st.text_input("Eğitimi Veren Kurum / Kuruluş:", placeholder="Örn: TEİAŞ / GWO Onaylı Merkez")
                fd1, fd2 = st.columns(2)
                with fd1: new_start_date = st.date_input("Veriliş (Başlangıç) Tarihi:", value=datetime.date.today())
                with fd2: new_end_date = st.date_input("Son Geçerlilik (Bitiş) Tarihi:", value=(datetime.date.today() + datetime.timedelta(days=730)))
                new_notes = st.text_area("Açıklama / Kapsam Notları:", placeholder="Modüller, çalışma izin kapsamı ve özel notlar...")
                cert_doc_file = st.file_uploader("📎 Sertifika Belgesi (PDF / Görsel — Opsiyonel):", type=["pdf", "png", "jpg", "jpeg"], key="cert_doc_uploader_t1")

            submitted = st.form_submit_button("💾 Sertifikayı Sisteme Kaydet", width="stretch", type="primary")
            if submitted:
                if not new_person_name or not new_person_name.strip() or not new_cert_title or not new_cert_title.strip():
                    st.error("Lütfen zorunlu alanları doldurunuz.")
                else:
                    saved_doc_rel = ""
                    if cert_doc_file is not None:
                        try:
                            doc_dir = os.path.join("data", "ortak", "sertifika_belgeleri")
                            os.makedirs(doc_dir, exist_ok=True)
                            safe_fn = f"CERT-{len(cert_data) + 101}_{os.path.basename(cert_doc_file.name).replace(' ', '_')}"
                            doc_path = os.path.join(doc_dir, safe_fn)
                            with open(doc_path, "wb") as _fd:
                                _fd.write(cert_doc_file.getvalue())
                            saved_doc_rel = doc_path
                        except Exception as _ex_doc:
                            logger.warning("Sertifika belgesi kaydedilemedi: %s", _ex_doc)
                    new_entry = {
                        "id": f"CERT-{len(cert_data) + 101}",
                        "personel": new_person_name.strip(),
                        "saha": new_saha_choice,
                        "egitim_kategori": new_cat_name.strip() if new_cat_name else "Genel Eğitim",
                        "egitim_adi": new_cert_title.strip(),
                        "kurum": new_provider.strip() if new_provider else "-",
                        "sertifika_no": new_cert_no.strip() if new_cert_no else "-",
                        "baslangic_tarihi": str(new_start_date),
                        "bitis_tarihi": str(new_end_date),
                        "planlandi": False,
                        "notlar": new_notes.strip() if new_notes else "-",
                        "belge_yolu": saved_doc_rel,
                    }
                    cert_data.append(new_entry)
                    if save_certificates(cert_data):
                        log_activity(
                            modul="Santral İşletme Modülü",
                            menu="Yetkinlik ve Eğitimler",
                            sekme="Personel Yetkinlik & Sertifika Takibi",
                            islem_tipi="➕ Veri Ekleme",
                            detay=f"{new_person_name} personeli için {new_cert_title} sertifikası ({new_saha_choice}) sisteme eklendi.",
                            saha=new_saha_choice,
                            etkilenen_alan=f"Sertifika ({new_person_name})",
                            yeni_deger=new_cert_title
                        )
                        st.success(f"✅ **{new_person_name}** için **{new_cert_title}** sertifikası başarıyla kaydedildi!")
                        st.rerun()

    st.markdown("<br>", unsafe_allow_html=True)

    # ŞEF TEKNİSYENLERE E-POSTA BİLDİRİM PANELİ
    render_section_header("✉️ İlgili Santral Şef Teknisyenlerine E-Posta Bildirimi")
    with st.expander("📬 Filtrelenmiş Yetkinlik & Sertifika Listesini Şef Teknisyenlere İlet", expanded=True):
        try:
            from config.data_paths import oku_ortak as _dp_ortak
            users_file = str(_dp_ortak("users.json"))
        except Exception:
            users_file = "data/users.json"
        all_users_map = {}
        default_to_emails = []
        default_cc_emails = []

        if os.path.exists(users_file):
            try:
                with open(users_file, "r", encoding="utf-8") as f_u:
                    u_data = json.load(f_u)
                    for u_k, u_v in u_data.items():
                        u_plant = u_v.get("plant", "")
                        u_email = u_v.get("email", "")
                        u_name = u_v.get("name", u_k)
                        u_role = u_v.get("role", "Kullanıcı")
                        if u_email and "@" in u_email and (is_authorized_trial_email(u_email) or is_authorized_trial_email(u_name) or is_authorized_trial_email(u_k)):
                            label = f"{u_name} ({u_role} - {u_plant}) — {u_email}"
                            all_users_map[label] = u_email
                            default_to_emails.append(label)
            except Exception as e:
                logger.debug("sessiz gecildi [Exception/gec] render_cert_tab: %s", e)

        if not all_users_map:
            def_l = f"Sistem Yöneticisi — {settings.admin_email}"
            all_users_map[def_l] = settings.admin_email
            default_to_emails = [def_l]

        logged_user = st.session_state.get('user', {})
        current_user_name = logged_user.get('name', 'Sistem Yöneticisi')
        current_user_email = logged_user.get('email', settings.admin_email)
        current_user_role = logged_user.get('role', 'Sistem Yöneticisi')

        sender_options = [
            f"{current_user_name} ({current_user_role}) — {current_user_email}",
            "Borusan EnBW İSG ve Eğitim Yönetimi — isg.egitim@borusanenbw.com.tr",
            "Santral İşletme & Operasyon Koordinatörlüğü — operation@borusanenbwenerji.com"
        ]

        col_mail_cfg, col_mail_view = st.columns([3, 2])
        with col_mail_cfg:
            sel_sender = st.selectbox("📤 Gönderici (Kimden / From):", sender_options, key="t1_sender_sel")
            sel_recipients = st.multiselect("📬 Kime (To) — İlgili Şef Teknisyenler & Yöneticiler:", options=list(all_users_map.keys()), default=default_to_emails if default_to_emails else list(all_users_map.keys())[:2], key="t1_to_sel")
            sel_cc = st.multiselect("📋 Bilgi (CC) — Santraller İşletme & Bölge Müdürleri:", options=list(all_users_map.keys()), default=default_cc_emails if default_cc_emails else list(all_users_map.keys())[2:5], key="t1_cc_sel")
            extra_custom_emails = st.text_input("➕ Ek E-Posta Adresleri:", placeholder="ornek@borusan.com, ornek2@enbw.com", key="t1_extra_mail")
            try:
                from config.company import brand_text as _tcbt
                _tcb = _tcbt()
            except Exception:
                _tcb = ""
            mail_subj_default = f"[{_tcb}] Personel Yetkinlik, GWO & EKAT Eğitim Durumu ve Sertifika Raporu ({selected_plant_filter})"
            mail_subject = st.text_input("📌 E-Posta Konusu:", value=mail_subj_default, key="t1_mail_subj")
            mail_notes = st.text_area("📝 Şef Teknisyenlere Özel Talimat / Not:", value="Sayın Şef Teknisyenlerimiz,\nYukarıda listelenen personellerin yaklaşan (≤ 90 gün) ve süresi dolan sertifikalarının (GWO, EKAT vb.) yenileme eğitim planlamalarının yapılması ve saha emniyeti açısından aksiyon alınması önemle rica olunur.", height=90, key="t1_mail_notes")

        logo_b64 = get_logo_base64()
        try:
            from config.company import brand_text as _tcb2
            _tcb2v = _tcb2()
        except Exception:
            _tcb2v = ""
        logo_img_tag = f"<img src='data:image/jpeg;base64,{logo_b64}' style='width: 170px; margin-bottom: 12px;' />" if logo_b64 else f"<h2 style='color:#007BC0; margin:0;'>{_tcb2v}</h2>"

        email_rows_html = ""
        for idx, r in df_filtered.iterrows():
            kalan = r['kalan_gun']
            is_p = r.get('planlandi', False)
            p_badge = "<span style='background: #dcfce7; color: #166534; padding: 2px 6px; border-radius: 4px; font-weight: bold; font-size: 10px;'>✅ Planlandı (Muaf)</span>" if is_p else "<span style='background: #f1f5f9; color: #64748b; padding: 2px 6px; border-radius: 4px; font-size: 10px;'>⏳ Bekliyor</span>"
            row_bg = "#fef2f2" if kalan < 0 else ("#fffbeb" if kalan <= 90 else "#ffffff")
            status_badge = f"<span style='background: #fee2e2; color: #991b1b; padding: 3px 8px; border-radius: 6px; font-weight: bold; font-size: 11px;'>🔴 Süresi Geçti ({abs(kalan)} gün)</span>" if kalan < 0 else (f"<span style='background: #fef3c7; color: #92400e; padding: 3px 8px; border-radius: 6px; font-weight: bold; font-size: 11px;'>🟠 Yenileme Yaklaşıyor ({kalan} gün)</span>" if kalan <= 90 else f"<span style='background: #dcfce7; color: #166534; padding: 3px 8px; border-radius: 6px; font-weight: bold; font-size: 11px;'>🟢 Geçerli ({kalan} gün)</span>")
            b_tar = r['baslangic_dt'].strftime('%d.%m.%Y') if pd.notna(r['baslangic_dt']) else str(r['baslangic_tarihi'])
            son_tar = r['bitis_dt'].strftime('%d.%m.%Y') if pd.notna(r['bitis_dt']) else str(r['bitis_tarihi'])

            email_rows_html += f"""
            <tr style='background-color: {row_bg}; border-bottom: 1px solid #e2e8f0; font-size: 12px;'>
                <td style='padding: 8px 10px; font-weight: bold; color: #0f172a;'>{r['personel']}</td>
                <td style='padding: 8px 10px; color: #475569;'>{r.get('saha', '-')}</td>
                <td style='padding: 8px 10px; font-weight: 600; color: #1e40af;'>{r['egitim_adi']}</td>
                <td style='padding: 8px 10px; color: #475569;'>{r['egitim_kategori']}</td>
                <td style='padding: 8px 10px; color: #64748b;'>{b_tar}</td>
                <td style='padding: 8px 10px; font-weight: bold; color: #0f172a;'>{son_tar}</td>
                <td style='padding: 8px 10px;'>{status_badge}</td>
                <td style='padding: 8px 10px;'>{p_badge}</td>
            </tr>
            """

        email_html_content = f"""
        <div style='font-family: Arial, sans-serif; background-color: #f8fafc; padding: 20px; color: #1e293b;'>
            <div style='max-width: 950px; margin: auto; background: #ffffff; border-radius: 10px; border: 1px solid #cbd5e1; padding: 24px; box-shadow: 0 4px 12px rgba(0,0,0,0.05);'>
                <div style='text-align: center; border-bottom: 2px solid #007BC0; padding-bottom: 14px; margin-bottom: 18px;'>
                    {logo_img_tag}
                    <h3 style='color: #0f172a; margin: 4px 0 0 0; font-size: 18px;'>SANTRAL İŞLETME & İSG</h3>
                    <p style='color: #64748b; font-size: 13px; margin: 4px 0 0 0;'>Personel Yetkinlik, GWO & EKAT Sertifikasyon ve Yenileme Durum Bildirimi</p>
                </div>
                <div style='background: #eff6ff; border-left: 4px solid #007BC0; padding: 12px 16px; border-radius: 6px; margin-bottom: 18px;'>
                    <div style='font-size: 13px; color: #1e3a8a; line-height: 1.5;'>
                        <strong>Seçili Kapsam:</strong> {selected_plant_filter} &nbsp;|&nbsp; 
                        <strong>Filtrelenen Sertifika:</strong> {len(df_filtered)} Adet
                    </div>
                </div>
                <table style='width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 12px;'>
                    <thead>
                        <tr style='background-color: #007BC0; color: #ffffff; text-align: left;'>
                            <th style='padding: 8px 10px;'>Personel Adı</th>
                            <th style='padding: 8px 10px;'>Saha</th>
                            <th style='padding: 8px 10px;'>Eğitim / Sertifika</th>
                            <th style='padding: 8px 10px;'>Kategori</th>
                            <th style='padding: 8px 10px;'>Veriliş</th>
                            <th style='padding: 8px 10px;'>Son Geçerlilik</th>
                            <th style='padding: 8px 10px;'>Kalan Süre</th>
                            <th style='padding: 8px 10px;'>Planlama</th>
                        </tr>
                    </thead>
                    <tbody>{email_rows_html}</tbody>
                </table>
                <div style='background: #fffbeb; border: 1px solid #fde68a; border-radius: 6px; padding: 14px; margin-top: 20px;'>
                    <strong style='color: #b45309; font-size: 13px;'>📌 Şef Teknisyen Aksiyon ve Emniyet Notu:</strong>
                    <p style='color: #78350f; font-size: 12px; margin: 6px 0 0 0; line-height: 1.5;'>{mail_notes.replace(chr(10), '<br>')}</p>
                </div>
                <div style='margin-top: 22px; padding-top: 14px; border-top: 1px solid #e2e8f0; font-size: 12px; color: #475569;'>
                    <strong>Bildirimi İleten Yetkili:</strong><br>{current_user_name} · <em>{current_user_role}</em><br>
                    <span style='color: #007BC0;'>{current_user_email}</span> · Borusan EnBW Enerji Santral İşletme Portalı
                </div>
            </div>
        </div>
        """

        with col_mail_view:
            st.markdown("##### 👁️ Şef Teknisyen E-Posta Önizlemesi")
            st.components.v1.html(email_html_content, height=450, scrolling=True)

        st.markdown("<br>", unsafe_allow_html=True)
        b_col1, b_col2 = st.columns(2)
        with b_col1:
            send_cert_mail_btn = st.button("🚀 Outlook Üzerinden Şef Teknisyenlere Gönder", type="primary", width="stretch", key="t1_send_btn")
        with b_col2:
            open_cert_mail_btn = st.button("📩 Outlook Penceresinde Aç & Düzenle", width="stretch", key="t1_open_btn")

        if send_cert_mail_btn or open_cert_mail_btn:
            to_address_list = [all_users_map[lbl] for lbl in sel_recipients if lbl in all_users_map]
            cc_address_list = [all_users_map[lbl] for lbl in sel_cc if lbl in all_users_map]
            if extra_custom_emails and extra_custom_emails.strip():
                to_address_list.extend([e.strip() for e in extra_custom_emails.split(",") if "@" in e])

            if not to_address_list:
                st.error("Lütfen en az bir alıcı e-posta adresi seçiniz!")
            else:
                is_direct = bool(send_cert_mail_btn)
                with st.spinner("E-posta Outlook üzerinden iletiliyor..."):
                    success, msg = dispatch_training_email(to_address_list, cc_address_list, mail_subject, email_html_content, auto_send=is_direct)
                    if success:
                        log_activity(
                            modul="Santral İşletme Modülü",
                            menu="Yetkinlik ve Eğitimler",
                            sekme="Şef Teknisyen E-Posta Bildirimi",
                            islem_tipi="✉️ E-Posta Gönderimi",
                            detay=f"Şef Teknisyenlere ({len(to_address_list)} alıcı) ve Müdürlere ({len(cc_address_list)} CC) {len(df_filtered)} adetlik eğitim listesi iletildi.",
                            saha=selected_plant_filter,
                            etkilenen_alan="E-Posta Bildirim Listesi",
                            yeni_deger=f"TO: {len(to_address_list)} kişi, CC: {len(cc_address_list)} kişi"
                        )
                        st.success(f"✅ {msg}")
                        st.balloons()
                    else:
                        st.error(f"❌ {msg}")

    st.markdown("<br>", unsafe_allow_html=True)

    # ⏱️ OTOMATİK 90 GÜN BİLDİRİM SAYACI & OTOMASYON DURUMU
    render_section_header("⏱️ Otomatik Şef Teknisyen Bildirim Sayacı & Otomasyon Durumu")
    sched_cfg = get_schedule_config()
    target_dt, target_str, rem_days, rem_hours, rem_mins, rem_secs = calculate_next_run(sched_cfg)

    crit_unplanned = df_certs[(df_certs['durum'].isin(["🔴 Süresi Geçti", "🟠 Yenileme Zamanı Yaklaşıyor"])) & (df_certs['planlandi'] == False)]
    crit_planned = df_certs[(df_certs['durum'].isin(["🔴 Süresi Geçti", "🟠 Yenileme Zamanı Yaklaşıyor"])) & (df_certs['planlandi'] == True)]
    num_unplanned = len(crit_unplanned)
    num_planned = len(crit_planned)

    if num_unplanned == 0:
        st.markdown(f"""
        <div style='background: linear-gradient(135deg, #1e293b, #334155); border-radius: 14px; padding: 22px 26px; border-left: 6px solid #10b981; color: white; margin-bottom: 25px; box-shadow: 0 6px 20px rgba(0,0,0,0.15);'>
            <div style='display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 15px;'>
                <div style='flex: 1; min-width: 320px;'>
                    <div style='display: flex; align-items: center; gap: 8px; margin-bottom: 6px;'>
                        <span style='background: #10b981; color: #fff; padding: 3px 10px; border-radius: 12px; font-weight: 800; font-size: 11px;'>✅ TÜM KRİTİK EĞİTİMLER PLANLANMIŞTIR ({num_planned} Sertifika)</span>
                        <span style='color: #cbd5e1; font-size: 12px;'>Otomatik Mail Gönderimi Gerekli Değil</span>
                    </div>
                    <h3 style='color: #ffffff; margin: 4px 0 8px 0; font-size: 20px; font-weight: 800;'>⏸️ Otomatik Bildirim Sistemi Askıda (Eğitimler Planlandı)</h3>
                    <p style='color: #e2e8f0; font-size: 13px; margin: 0; line-height: 1.5;'>
                        Kritik durumdaki tüm personeller için ({num_planned} adet) eğitim planlaması yapıldığından sistem gereksiz mail trafiği oluşturmamak adına otomatik gönderimi askıya almıştır.
                    </p>
                </div>
                <div style='background: rgba(16, 185, 129, 0.15); border: 2px solid #10b981; padding: 14px 22px; border-radius: 12px; text-align: center; min-width: 240px;'>
                    <div style='color: #6ee7b7; font-size: 12px; font-weight: 700; text-transform: uppercase;'>SİSTEM DURUMU</div>
                    <div style='font-size: 22px; font-weight: 900; color: #ffffff;'>⏸️ ASKIYA ALINDI</div>
                    <div style='color: #a7f3d0; font-size: 12px; font-weight: 600; margin-top: 4px;'>{num_planned} Sertifika Planlandı</div>
                </div>
            </div>
        </div>
        """, unsafe_allow_html=True)
    else:
        st.markdown(f"""
        <div style='background: linear-gradient(135deg, #091a30, #14355a); border-radius: 14px; padding: 22px 26px; border-left: 6px solid #F47B20; color: white; margin-bottom: 25px; box-shadow: 0 6px 20px rgba(0,0,0,0.15);'>
            <div style='display: flex; justify-content: space-between; align-items: flex-start; flex-wrap: wrap; gap: 15px;'>
                <div style='flex: 1; min-width: 320px;'>
                    <div style='display: flex; align-items: center; gap: 8px; margin-bottom: 6px;'>
                        <span style='background: #F47B20; color: #fff; padding: 3px 10px; border-radius: 12px; font-weight: 800; font-size: 11px;'>⚡ Otomatik Bildirim Sistemi Aktif</span>
                        <span style='color: #94a3b8; font-size: 12px;'>Kriter: Kalan Süre ≤ 90 Gün & Henüz Planlanmamış Olanlar</span>
                    </div>
                    <h3 style='color: #ffffff; margin: 4px 0 8px 0; font-size: 20px; font-weight: 800;'>⏱️ Otomatik Şef Teknisyen Bildirim Sayacı</h3>
                    <p style='color: #cbd5e1; font-size: 13px; margin: 0; line-height: 1.5;'>
                        📅 <strong>Sonraki Planlı Otomatik Mail:</strong> <span style='color: #38bdf8; font-weight: bold;'>{target_str}</span><br>
                        📩 <strong>Kapsam:</strong> Kalan süresi 90 günün altına inen ve <u>henüz planlama yapılmamış</u> <strong>{num_unplanned} sertifika</strong> ({num_planned} tanesi planlandığı için muaf tutulmuştur), ilgili santral şef teknisyenlerine ve bölge müdürlerine otomatik olarak raporlanacaktır.
                    </p>
                </div>
                <div style='background: rgba(244, 123, 32, 0.15); border: 2px solid #F47B20; padding: 14px 22px; border-radius: 12px; text-align: center; min-width: 260px;'>
                    <div style='color: #fed7aa; font-size: 12px; font-weight: 700; text-transform: uppercase;'>⏳ Otomatik Maile Kalan Süre</div>
                    <div style='font-size: 24px; font-weight: 900; color: #ffffff;'>{rem_days} Gün, {rem_hours} Saat</div>
                    <div style='color: #cbd5e1; font-size: 12px; font-weight: 600; margin-top: 2px;'>{rem_mins} Dakika {rem_secs} Saniye Kaldı</div>
                    <div style='margin-top: 8px; font-size: 11px; color: #fdba74;'>Kapsam: {num_unplanned} Planlanmamış Sertifika</div>
                </div>
            </div>
        </div>
        """, unsafe_allow_html=True)
