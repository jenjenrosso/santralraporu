"""
Tab 2: Eğitim & Yenileme Planlama Takvimi (Training Plans Tab)
"""
import streamlit as st
import pandas as pd
import json
import os
import datetime
from theme import render_section_header, render_metric_card, get_logo_base64
from audit_logger import log_activity
from config.settings import settings
from services.training_service import save_training_plans
from views_isletme.training_tabs.mail_helper import dispatch_training_email
import logging
logger = logging.getLogger(__name__)


def render_plan_tab(df_certs: pd.DataFrame, cert_data: list, plan_data: list) -> None:
    """Renders Training & Renewal Planning Calendar Tab."""
    render_section_header("📅 Planlanan Eğitimler ve 1 Hafta Öncesi Otomatik Hatırlatma Takvimi")

    df_plans = pd.DataFrame(plan_data) if plan_data else pd.DataFrame()

    if not df_plans.empty:
        today_d = datetime.date.today()
        df_plans['start_dt'] = pd.to_datetime(df_plans['planlanan_baslangic'], errors='coerce')
        df_plans['end_dt'] = pd.to_datetime(df_plans['planlanan_bitis'], errors='coerce')

        # Eğitime Kalan Gün Hesabı
        df_plans['egitime_kalan_gun'] = (df_plans['start_dt'].dt.date - today_d).apply(lambda d: d.days if pd.notna(d) else 999)

        # 1 Hafta ve daha az kalanlar
        one_week_plans = df_plans[(df_plans['egitime_kalan_gun'] <= 7) & (df_plans['egitime_kalan_gun'] >= 0) & (df_plans['durum'] == '📅 Planlandı')]
        total_active_plans = len(df_plans[df_plans['durum'] == '📅 Planlandı'])
        completed_plans = len(df_plans[df_plans['durum'] == '✅ Tamamlandı'])

        # Üst Metrikler
        m1, m2, m3, m4 = st.columns(4)
        with m1:
            render_metric_card("Planlanan Eğitimler", f"{total_active_plans}", "aktif plan", "blue")
        with m2:
            render_metric_card("1 Hafta Kalanlar", f"{len(one_week_plans)}", "acil hatırlatma", "orange" if len(one_week_plans) > 0 else "green")
        with m3:
            render_metric_card("Planlanan Personel", f"{df_plans['personel'].nunique()}", "kişi", "blue")
        with m4:
            render_metric_card("Tamamlanan Eğitimler", f"{completed_plans}", "başarılı", "green")

        st.markdown("<br>", unsafe_allow_html=True)

        # 📢 1 HAFTA KALA BİLDİRİM & GERİ SAYIM KARTI
        if not one_week_plans.empty:
            st.markdown(f"""
            <div style='background: linear-gradient(135deg, #451a03, #78350f); border-radius: 14px; padding: 22px 26px; border-left: 6px solid #f59e0b; color: white; margin-bottom: 25px; box-shadow: 0 6px 20px rgba(0,0,0,0.15);'>
                <div style='display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 15px;'>
                    <div style='flex: 1; min-width: 320px;'>
                        <div style='display: flex; align-items: center; gap: 8px; margin-bottom: 6px;'>
                            <span style='background: #f59e0b; color: #000; padding: 3px 10px; border-radius: 12px; font-weight: 800; font-size: 11px;'>
                                ⚠️ 1 HAFTA KALA OTOMATİK HATIRLATMA DEVREDE
                            </span>
                            <span style='color: #fde68a; font-size: 12px;'>Eğitim Başlangıcına ≤ 7 Gün Kalanlar</span>
                        </div>
                        <h3 style='color: #ffffff; margin: 4px 0 8px 0; font-size: 20px; font-weight: 800;'>
                            🔔 {len(one_week_plans)} Personelin Eğitimi Önümüzdeki 7 Gün İçinde Başlıyor!
                        </h3>
                        <p style='color: #fef3c7; font-size: 13px; margin: 0; line-height: 1.5;'>
                            Sistem kuralı gereğince, planlanan eğitim tarihine 1 hafta kala ilgili <strong>Şef Teknisyenlere</strong> ve <strong>Bölge Müdürlerine</strong> lojistik, izin ve hazırlık amaçlı otomatik hatırlatma e-postası iletilecektir.
                        </p>
                    </div>
                    <div style='background: rgba(245, 158, 11, 0.2); border: 2px solid #f59e0b; padding: 14px 22px; border-radius: 12px; text-align: center; min-width: 220px;'>
                        <div style='color: #fde68a; font-size: 12px; font-weight: 700;'>YAKLAŞAN EĞİTİM</div>
                        <div style='font-size: 24px; font-weight: 900; color: #ffffff;'>{len(one_week_plans)} Adet</div>
                        <div style='color: #fed7aa; font-size: 12px; margin-top: 4px;'>≤ 7 Gün Kaldı</div>
                    </div>
                </div>
            </div>
            """, unsafe_allow_html=True)

        # PLANLANAN EĞİTİMLER TABLOSU
        plan_table_rows = []
        for idx, r in df_plans.iterrows():
            k_gun = r['egitime_kalan_gun']
            if k_gun < 0:
                k_str = f"Geçti ({abs(k_gun)} gün önce)"
            elif k_gun <= 7:
                k_str = f"🔴 {k_gun} gün kaldı (1 Hafta Eşiği)"
            elif k_gun <= 15:
                k_str = f"🟠 {k_gun} gün kaldı"
            else:
                k_str = f"🟢 {k_gun} gün kaldı"

            s_tar = r['start_dt'].strftime('%d.%m.%Y') if pd.notna(r['start_dt']) else str(r['planlanan_baslangic'])
            e_tar = r['end_dt'].strftime('%d.%m.%Y') if pd.notna(r['end_dt']) else str(r['planlanan_bitis'])

            plan_table_rows.append({
                "Plan ID": r['id'],
                "Personel Adı": r['personel'],
                "Saha": r.get('saha', '-'),
                "Eğitim / Sertifika": r['egitim_adi'],
                "Kategori": r.get('egitim_kategori', '-'),
                "Planlanan Başlangıç": s_tar,
                "Planlanan Bitiş": e_tar,
                "Eğitime Kalan Süre": k_str,
                "Eğitim Kurumu & Yeri": f"{r.get('egitim_kurumu', '-')}, {r.get('egitim_yeri', '')}",
                "Durum": r.get('durum', '📅 Planlandı'),
                "Notlar": r.get('notlar', '-')
            })

        df_plan_show = pd.DataFrame(plan_table_rows)

        def highlight_plan_status(val):
            if "🔴" in str(val): return 'background-color: #fee2e2; color: #991b1b; font-weight: bold;'
            elif "🟠" in str(val): return 'background-color: #fef3c7; color: #92400e; font-weight: bold;'
            elif "🟢" in str(val): return 'background-color: #dcfce7; color: #166534; font-weight: bold;'
            return ''

        styled_plan_df = df_plan_show.style.map(highlight_plan_status, subset=['Eğitime Kalan Süre']).set_properties(**{'border': '1px solid #e2e8f0'})
        st.dataframe(styled_plan_df, width="stretch", hide_index=True)

    else:
        st.info("Henüz oluşturulmuş bir eğitim planı bulunmamaktadır.")

    st.markdown("<br>", unsafe_allow_html=True)

    # ➕ YENİ EĞİTİM PLANI OLUŞTURMA FORMU
    render_section_header("➕ Yeni Personel Eğitim & Yenileme Planı Oluştur")
    with st.expander("📝 Yeni Eğitim Planlama Formu (Süresi Yaklaşanları Planla)", expanded=False):
        only_expiring_pers = st.checkbox(
            "☑️ **Sadece yaklaşan / süresi dolmuş (≤ 90 gün) ve henüz planlanmamış eğitimi olan personelleri listele**",
            value=True,
            help="İşaretlendiğinde, yalnızca yenilenmesi gereken veya süresi dolan eğitimi bulunan personeller listede gösterilir. Yaklaşan eğitimi olmayan personeller gizlenir.",
            key="filter_only_expiring_pers_check"
        )

        if not df_certs.empty:
            crit_unplanned_records = df_certs[
                (df_certs['durum'].isin(["🔴 Süresi Geçti", "🟠 Yenileme Zamanı Yaklaşıyor"])) & 
                (df_certs['planlandi'] == False)
            ]
            crit_pers_list = sorted(crit_unplanned_records['personel'].unique().tolist())
            all_unique_pers = sorted(df_certs['personel'].unique().tolist())
        else:
            crit_pers_list = []
            all_unique_pers = []
            crit_unplanned_records = pd.DataFrame()

        if only_expiring_pers:
            if crit_pers_list:
                selectable_personnel = ["-- Personel Seçiniz --"] + crit_pers_list
            else:
                selectable_personnel = ["-- Yaklaşan Eğitimi Olan Personel Yok --"]
        else:
            if all_unique_pers:
                selectable_personnel = ["-- Personel Seçiniz --"] + all_unique_pers
            else:
                selectable_personnel = ["-- Kayıtlı Personel Yok --"]

        p_c1, p_c2 = st.columns(2)
        with p_c1:
            plan_pers = st.selectbox(
                "👤 Eğitimi Planlanacak Personel:",
                options=selectable_personnel,
                index=0,
                key="new_plan_pers_sel"
            )

            pers_crit_certs = []
            pers_plant_val = None
            pers_cat_val = None
            default_title = ""

            if plan_pers and plan_pers not in ["-- Personel Seçiniz --", "-- Yaklaşan Eğitimi Olan Personel Yok --", "-- Kayıtlı Personel Yok --"]:
                pers_df = df_certs[df_certs['personel'] == plan_pers]
                if not pers_df.empty:
                    pers_plant_val = pers_df['saha'].iloc[0]

                pers_crit_df = df_certs[
                    (df_certs['personel'] == plan_pers) & 
                    (df_certs['durum'].isin(["🔴 Süresi Geçti", "🟠 Yenileme Zamanı Yaklaşıyor"])) & 
                    (df_certs['planlandi'] == False)
                ]
                for _, cr in pers_crit_df.iterrows():
                    pers_crit_certs.append({
                        "label": f"{cr['egitim_adi']} ({cr['durum']} — {cr['kalan_gun']} gün)",
                        "adi": cr['egitim_adi'],
                        "kategori": cr['egitim_kategori'],
                        "saha": cr.get('saha') or ""
                    })

            try:
                from config.plant_registry import list_plant_ids as _plan_pids
                saha_list = ["-- Saha Seçiniz --"] + _plan_pids() + ["Tümü / Merkez"]
            except Exception:
                saha_list = ["-- Saha Seçiniz --", "Tümü / Merkez"]
            if pers_plant_val and pers_plant_val in saha_list:
                saha_idx = saha_list.index(pers_plant_val)
            else:
                saha_idx = 0
            plan_saha = st.selectbox("🏭 Saha / Santral:", saha_list, index=saha_idx, key="new_plan_saha_sel")

            selected_cert_item = None
            if pers_crit_certs:
                cert_labels = ["-- Yenilenecek Eğitimi Seçiniz --"] + [c["label"] for c in pers_crit_certs] + ["-- Diğer / Özel Eğitim Başlığı Yaz --"]
                quick_cert_choice = st.selectbox("🎯 Yenilenmesi Gereken Sertifikayı Seçiniz:", cert_labels, index=1 if len(pers_crit_certs) == 1 else 0, key="quick_cert_choice_sel")
                if quick_cert_choice not in ["-- Yenilenecek Eğitimi Seçiniz --", "-- Diğer / Özel Eğitim Başlığı Yaz --"]:
                    selected_cert_item = next((c for c in pers_crit_certs if c["label"] == quick_cert_choice), None)
                    if selected_cert_item:
                        default_title = f"{selected_cert_item['adi']} Yenileme Eğitimi"
                        pers_cat_val = selected_cert_item['kategori']

            cat_list = ["-- Kategori Seçiniz --", "GWO Eğitimi", "EKAT Eğitimi", "Temel Elektrik", "İlk Yardım", "Yangın Eğitimi", "Özel Teknik Eğitim"]
            if pers_cat_val and pers_cat_val in cat_list:
                cat_idx = cat_list.index(pers_cat_val)
            else:
                cat_idx = 0
            plan_cat = st.selectbox("📜 Eğitim Kategorisi:", cat_list, index=cat_idx, key="new_plan_cat_sel")
            plan_title = st.text_input("Planlanan Eğitim / Sertifika Adı:", value=default_title, placeholder="Örn: GWO - BST Yenileme Eğitimi", key="new_plan_title_in")

        with p_c2:
            plan_inst = st.text_input("🏢 Eğitim Kurumu / Kuruluş:", placeholder="Örn: TEİAŞ / GWO Onaylı Merkez", key="new_plan_inst_in")
            plan_loc = st.text_input("📍 Eğitim Lokasyonu / Yeri:", placeholder="Örn: İzmir Rüzgar Eğitim Merkezi", key="new_plan_loc_in")
            pfd1, pfd2 = st.columns(2)
            with pfd1:
                p_start = st.date_input("📅 Planlanan Başlangıç Tarihi:", value=(datetime.date.today() + datetime.timedelta(days=7)), key="new_p_start_in")
            with pfd2:
                p_end = st.date_input("📅 Planlanan Bitiş Tarihi:", value=(datetime.date.today() + datetime.timedelta(days=10)), key="new_p_end_in")

            p_notes = st.text_area("📝 Lojistik & Hazırlık Notları:", placeholder="Konaklama, ulaşım, vardiya değişimi vb...", key="new_p_notes_in")

        st.markdown("<br>", unsafe_allow_html=True)
        sub_plan = st.button("💾 Yeni Eğitim Planını Kaydet ve Onayla", type="primary", width="stretch", key="save_new_plan_action_btn")
        if sub_plan:
            if not plan_pers or plan_pers in ["-- Personel Seçiniz --", "-- Yaklaşan Eğitimi Olan Personel Yok --", "-- Kayıtlı Personel Yok --"]:
                st.error("Lütfen listeden eğitimi planlanacak bir personel seçiniz.")
            elif plan_saha == "-- Saha Seçiniz --":
                st.error("Lütfen bir Saha / Santral seçiniz.")
            elif plan_cat == "-- Kategori Seçiniz --":
                st.error("Lütfen bir Eğitim Kategorisi seçiniz.")
            elif not plan_title or not plan_title.strip():
                st.error("Lütfen Planlanan Eğitim / Sertifika Adı alanını doldurunuz.")
            else:
                new_p_obj = {
                    "id": f"PLAN-2026-{len(plan_data) + 1:03d}",
                    "personel": plan_pers.strip(),
                    "saha": plan_saha,
                    "egitim_kategori": plan_cat,
                    "egitim_adi": plan_title.strip(),
                    "planlanan_baslangic": str(p_start),
                    "planlanan_bitis": str(p_end),
                    "egitim_kurumu": plan_inst.strip() if plan_inst else "-",
                    "egitim_yeri": plan_loc.strip() if plan_loc else "-",
                    "durum": "📅 Planlandı",
                    "hatirlatma_gonderildi": False,
                    "notlar": p_notes.strip() if p_notes else "-"
                }
                plan_data.append(new_p_obj)
                if save_training_plans(plan_data):
                    log_activity(
                        modul="Santral İşletme Modülü",
                        menu="Yetkinlik ve Eğitimler",
                        sekme="Eğitim & Yenileme Planlama Takvimi",
                        islem_tipi="➕ Veri Ekleme",
                        detay=f"{plan_pers} personeli için {plan_title} eğitimi planlandı ({p_start} - {p_end}) ve otomatik 90 gün mailinden muaf tutuldu.",
                        saha=plan_saha,
                        etkilenen_alan=f"Eğitim Planı ({plan_pers})",
                        yeni_deger=f"{plan_title} ({p_start})"
                    )
                    st.success(f"✅ **{plan_pers}** için **{plan_title}** eğitimi başarıyla planlandı ve otomatik 90 gün mailinden muaf tutuldu!")
                    st.rerun()

    st.markdown("<br>", unsafe_allow_html=True)

    # 1 HAFTA KALA ŞEF TEKNİSYEN & BÖLGE MÜDÜRLERİNE HATIRLATMA MAİLİ GÖNDERME PANELİ
    render_section_header("✉️ 1 Hafta Kala Yaklaşan Eğitimler İçin Şef Teknisyen & Bölge Yöneticilerine Hatırlatma")
    with st.expander("📬 1 Hafta Kalan Eğitimlerin Hatırlatma E-Postasını Gönder & İncele", expanded=True):
        try:
            from config.data_paths import oku_ortak as _dp_ortak
            users_file = str(_dp_ortak("users.json"))
        except Exception:
            users_file = "data/users.json"
        all_users_map_t2 = {}
        t2_to_emails = []
        t2_cc_emails = []

        if os.path.exists(users_file):
            try:
                with open(users_file, "r", encoding="utf-8") as f_u:
                    u_data = json.load(f_u)
                    for u_k, u_v in u_data.items():
                        u_plant = u_v.get("plant", "")
                        u_email = u_v.get("email", "")
                        u_name = u_v.get("name", u_k)
                        u_role = u_v.get("role", "Kullanıcı")
                        if u_email and "@" in u_email:
                            label = f"{u_name} ({u_role} - {u_plant}) — {u_email}"
                            all_users_map_t2[label] = u_email
                            if any(k in u_role.lower() for k in ["şef", "sef", "santral yöneticisi", "santral yoneticisi", "şef teknisyen"]):
                                t2_to_emails.append(label)
                            if any(k in u_role.lower() for k in ["müdür", "mudur", "sistem yöneticisi", "sistem yoneticisi"]) or u_plant == "Tümü":
                                t2_cc_emails.append(label)
            except Exception as e:
                logger.debug("sessiz gecildi [Exception/gec] render_plan_tab: %s", e)

        logged_user = st.session_state.get('user', {})
        cur_name = logged_user.get('name', 'Sistem Yöneticisi')
        cur_email = logged_user.get('email', settings.admin_email)
        cur_role = logged_user.get('role', 'Sistem Yöneticisi')

        c_m1, c_m2 = st.columns([3, 2])
        with c_m1:
            t2_sel_sender = st.selectbox("📤 Gönderici (From):", [f"{cur_name} ({cur_role}) — {cur_email}", "Borusan EnBW İSG & Eğitim Planlama — isg.egitim@borusanenbw.com.tr"], key="t2_sender_sel")
            t2_sel_to = st.multiselect("📬 Kime (To) — İlgili Şef Teknisyenler:", options=list(all_users_map_t2.keys()), default=t2_to_emails if t2_to_emails else list(all_users_map_t2.keys())[:2], key="t2_to_sel")
            t2_sel_cc = st.multiselect("📋 Bilgi (CC) — Santraller & Bölge Müdürleri:", options=list(all_users_map_t2.keys()), default=t2_cc_emails if t2_cc_emails else list(all_users_map_t2.keys())[2:5], key="t2_cc_sel")
            t2_subject = st.text_input("📌 E-Posta Konusu:", value="[Borusan EnBW] 📅 [1 HAFTA KALDI] Yaklaşan Personel Eğitim & Yenileme Hatırlatması", key="t2_subj")
            t2_notes = st.text_area("📝 Şef Teknisyen & Bölge Yöneticilerine Hazırlık Notu:", value="Sayın Şef Teknisyenlerimiz ve Bölge Müdürlerimiz,\nÖnümüzdeki 7 gün içerisinde başlayacak personel eğitimleri aşağıda listelenmiştir. Personellerin saha vardiya planlaması, ulaşım ve konaklama organizasyonlarının teyit edilmesi önemle rica olunur.", height=90, key="t2_notes")

        active_reminder_plans = [p for p in plan_data if p.get("durum") == "📅 Planlandı"]
        logo_b64 = get_logo_base64()
        try:
            from config.company import brand_text as _tpbt
            _tpb = _tpbt()
        except Exception:
            _tpb = ""
        logo_img = f"<img src='data:image/jpeg;base64,{logo_b64}' style='width: 170px; margin-bottom: 12px;' />" if logo_b64 else f"<h2 style='color:#007BC0; margin:0;'>{_tpb}</h2>"

        rem_rows_html = ""
        for p in active_reminder_plans:
            st_d = pd.to_datetime(p['planlanan_baslangic']).strftime('%d.%m.%Y')
            en_d = pd.to_datetime(p['planlanan_bitis']).strftime('%d.%m.%Y')
            rem_rows_html += f"""
            <tr style='border-bottom: 1px solid #e2e8f0; font-size: 12px;'>
                <td style='padding: 9px 10px; font-weight: bold; color: #0f172a;'>{p['personel']}</td>
                <td style='padding: 9px 10px; color: #475569;'>{p.get('saha', '-')}</td>
                <td style='padding: 9px 10px; font-weight: 600; color: #1e40af;'>{p['egitim_adi']}</td>
                <td style='padding: 9px 10px; font-weight: bold; color: #b45309;'>{st_d} — {en_d}</td>
                <td style='padding: 9px 10px; color: #334155;'>{p.get('egitim_kurumu', '-')}, {p.get('egitim_yeri', '')}</td>
                <td style='padding: 9px 10px;'><span style='background: #fef3c7; color: #92400e; border: 1px solid #fde68a; padding: 3px 8px; border-radius: 6px; font-weight: bold; font-size: 11px;'>1 Hafta Kaldı</span></td>
            </tr>
            """

        reminder_html_email = f"""
        <div style='font-family: Arial, sans-serif; background-color: #f8fafc; padding: 20px; color: #1e293b;'>
            <div style='max-width: 950px; margin: auto; background: #ffffff; border-radius: 10px; border: 1px solid #cbd5e1; padding: 24px; box-shadow: 0 4px 12px rgba(0,0,0,0.05);'>
                <div style='text-align: center; border-bottom: 2px solid #007BC0; padding-bottom: 14px; margin-bottom: 18px;'>
                    {logo_img}
                    <h3 style='color: #0f172a; margin: 4px 0 0 0; font-size: 18px;'>SANTRAL İŞLETME & İSG</h3>
                    <p style='color: #64748b; font-size: 13px; margin: 4px 0 0 0;'>📅 1 Hafta Öncesi Personel Eğitim ve Sertifika Yenileme Hatırlatması</p>
                </div>
                <div style='background: #fffbeb; border-left: 4px solid #f59e0b; padding: 12px 16px; border-radius: 6px; margin-bottom: 18px;'>
                    <div style='font-size: 13px; color: #78350f; line-height: 1.5;'>
                        <strong>Bilgilendirme:</strong> Aşağıda listelenen personellerin onaylanmış eğitim başlangıç tarihine <strong>7 gün kalmıştır</strong>.
                    </div>
                </div>
                <table style='width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 12px;'>
                    <thead>
                        <tr style='background-color: #007BC0; color: #ffffff; text-align: left;'>
                            <th style='padding: 8px 10px;'>Personel Adı</th>
                            <th style='padding: 8px 10px;'>Saha</th>
                            <th style='padding: 8px 10px;'>Planlanan Eğitim</th>
                            <th style='padding: 8px 10px;'>Eğitim Tarihi</th>
                            <th style='padding: 8px 10px;'>Eğitim Kurumu & Yeri</th>
                            <th style='padding: 8px 10px;'>Durum</th>
                        </tr>
                    </thead>
                    <tbody>{rem_rows_html}</tbody>
                </table>
                <div style='background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 14px; margin-top: 20px;'>
                    <strong style='color: #0f172a; font-size: 13px;'>📌 Şef Teknisyen & Bölge Yöneticisi Aksiyon Notu:</strong>
                    <p style='color: #334155; font-size: 12px; margin: 6px 0 0 0; line-height: 1.5;'>{t2_notes.replace(chr(10), '<br>')}</p>
                </div>
                <div style='margin-top: 22px; padding-top: 14px; border-top: 1px solid #e2e8f0; font-size: 12px; color: #475569;'>
                    <strong>Bildirimi İleten Yetkili:</strong><br>{cur_name} · <em>{cur_role}</em><br>
                    <span style='color: #007BC0;'>{cur_email}</span> · Borusan EnBW Enerji Santral İşletme Portalı
                </div>
            </div>
        </div>
        """

        with c_m2:
            st.markdown("##### 👁️ 1 Hafta Kala Hatırlatma E-Posta Önizlemesi")
            st.components.v1.html(reminder_html_email, height=430, scrolling=True)

        st.markdown("<br>", unsafe_allow_html=True)
        t2_b1, t2_b2 = st.columns(2)
        with t2_b1:
            t2_send_btn = st.button("🚀 Outlook Üzerinden Şef Teknisyen & Müdürlere Hatırlatma Gönder", type="primary", width="stretch", key="t2_send_mail_btn")
        with t2_b2:
            t2_open_btn = st.button("📩 Outlook Penceresinde Aç & İncele", width="stretch", key="t2_open_mail_btn")

        if t2_send_btn or t2_open_btn:
            t2_to_list = [all_users_map_t2[lbl] for lbl in t2_sel_to if lbl in all_users_map_t2]
            t2_cc_list = [all_users_map_t2[lbl] for lbl in t2_sel_cc if lbl in all_users_map_t2]
            if not t2_to_list:
                st.error("Lütfen en az bir alıcı (Şef Teknisyen) e-posta adresi seçiniz!")
            else:
                is_direct = bool(t2_send_btn)
                with st.spinner("1 Hafta kala hatırlatma e-postası Outlook üzerinden gönderiliyor..."):
                    success, msg = dispatch_training_email(t2_to_list, t2_cc_list, t2_subject, reminder_html_email, auto_send=is_direct)
                    if success:
                        st.success(f"✅ {msg}")
                        st.balloons()
                    else:
                        st.error(f"❌ {msg}")
