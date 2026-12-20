"""
Tab 1: Personel Yetkinlik & Sertifika Takibi (Certificates Tab)
"""
import streamlit as st
import pandas as pd
import os
import datetime
from theme import render_section_header, render_metric_card
from audit_logger import log_activity
from services.training_service import save_certificates
import logging
logger = logging.getLogger(__name__)


def _saha_yetkili_mi(saha: str) -> bool:
    """Kayıt öncesi saha yetkisi; servis yoksa fail-closed False döndürür."""
    try:
        from utils.role_manager import is_plant_authorized as _ipa
        return bool(_ipa(saha))
    except Exception as exc:
        logger.error("Yetki denetimi yapılamadı, kayıt engellendi: %s", exc)
        return False


def _cert_see_all_plants() -> bool:
    """Tüm-saha yetkisini güvenli okur; hata durumunda fail-closed False döner."""
    try:
        from utils.role_manager import has_all_plants_access as _haa_cert
        return bool(_haa_cert())
    except Exception as exc:
        logger.warning(
            "Sertifika sekmesi tüm-saha yetkisi denetlenemedi (%s); kısıtlı görünüm uygulanıyor.",
            exc,
        )
        return False


def _format_kalan_str(kalan) -> str:
    """Kalan gün metni; geçersiz/NaT tarih 'nan gün' diye gösterilmez."""
    if pd.isna(kalan):
        return "⚪ Belirsiz Tarih"
    if kalan < 0:
        return f"🔴 {abs(int(kalan))} gün geçti"
    if kalan <= 90:
        return f"🟠 {int(kalan)} gün kaldı"
    return f"🟢 {int(kalan)} gün kaldı"


def _sonraki_sertifika_no(cert_data) -> int:
    """Silme sonrası çakışmayı önlemek için mevcut en büyük sayısal ID + 1.

    Kayıt ID biçimi `CERT-<n>` olduğundan yalnızca sondaki sayıya bakılır;
    bozuk ID'ler atlanır. Liste boşsa 101 döner (tarihsel başlangıç).
    """
    en_yuksek = 100
    for _k in (cert_data or []):
        try:
            _v = int(str((_k or {}).get("id", "")).split("-")[-1])
        except (TypeError, ValueError):
            continue
        if _v > en_yuksek:
            en_yuksek = _v
    return en_yuksek + 1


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
    _cert_see_all = _cert_see_all_plants()
    with col_pop_saha:
        if _cert_see_all:
            selected_plant_filter = st.selectbox("🏭 1. Saha / Santral:", ["Tüm Sahalar"] + all_plants, key="t1_saha_sel")
        else:
            _cert_opts = all_plants if all_plants else ["—"]
            selected_plant_filter = st.selectbox("🏭 1. Saha / Santral:", _cert_opts, index=0, disabled=len(_cert_opts) <= 1, key="t1_saha_sel")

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
            kalan_str = _format_kalan_str(kalan)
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
                try:
                    from utils.role_manager import filter_authorized_plants as _fap_cert2, has_all_plants_access as _haa_cert2
                    if not bool(_haa_cert2()):
                        saha_list = [s for s in _fap_cert2([s for s in saha_list if s != "Tümü / Merkez"]) if str(s).strip()] or ["—"]
                except Exception as _exc_fap:
                    logger.error("Yetki filtresi yüklenemedi, saha listesi kısıtlandı: %s", _exc_fap)
                    saha_list = ["—"]
                new_saha_choice = st.selectbox("Sorumlu Saha / Santral:", saha_list, disabled=len(saha_list) <= 1)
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
                _saha_ok = _saha_yetkili_mi(new_saha_choice)
                if not new_person_name or not new_person_name.strip() or not new_cert_title or not new_cert_title.strip():
                    st.error("Lütfen zorunlu alanları doldurunuz.")
                elif not _saha_ok:
                    st.error("Bu saha için kayıt yetkiniz yok.")
                else:
                    saved_doc_rel = ""
                    if cert_doc_file is not None:
                        try:
                            doc_dir = os.path.join("data", "ortak", "sertifika_belgeleri")
                            os.makedirs(doc_dir, exist_ok=True)
                            safe_fn = f"CERT-{_sonraki_sertifika_no(cert_data)}_{os.path.basename(cert_doc_file.name).replace(' ', '_')}"
                            doc_path = os.path.join(doc_dir, safe_fn)
                            with open(doc_path, "wb") as _fd:
                                _fd.write(cert_doc_file.getvalue())
                            saved_doc_rel = doc_path
                        except Exception as _ex_doc:
                            logger.warning("Sertifika belgesi kaydedilemedi: %s", _ex_doc)
                    new_entry = {
                        "id": f"CERT-{_sonraki_sertifika_no(cert_data)}",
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
