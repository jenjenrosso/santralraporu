import streamlit as st
import streamlit as st
import pandas as pd
import numpy as np
import json
import os
import datetime
from theme import inject_corporate_css, render_section_header, render_metric_card
from audit_logger import log_activity
from navigation.sidebar import render_page_header_with_plant


def _sonraki_termin_no(termin_data) -> int:
    """Silme sonrası çakışmayı önlemek için mevcut en büyük sayısal ID + 1.

    Kayıt ID biçimi `TRM-YYYY-NNN` olduğundan yalnızca sondaki sayıya bakılır;
    bozuk ID'ler atlanır. Liste boşsa 1 döner.
    """
    en_yuksek = 0
    for _k in (termin_data or []):
        try:
            _v = int(str((_k or {}).get("id", "")).split("-")[-1])
        except (TypeError, ValueError):
            continue
        if _v > en_yuksek:
            en_yuksek = _v
    return en_yuksek + 1


def _resolve_session_role(role) -> str:
    """Oturumda rol yoksa/boşsa en düşük salt-okunur rol döner (fail-safe)."""
    r = str(role or "").strip()
    return r or "İzleyici"


def _build_reminder_events(termin_data, df_tf, today):
    """≤60 gün kalan, planlanmamış termin hatırlatmalarını yalnızca `df_tf`
    kapsamındaki (yetki süzgecinden geçmiş) santraller için üretir.

    Kısıtlı kullanıcı başka sahaların temsilci adı/e-posta/termin bilgisini görmez.
    """
    if not termin_data:
        return []
    if df_tf is None or getattr(df_tf, "empty", True) or "santral" not in getattr(df_tf, "columns", []):
        return []
    allowed_plants = {str(p) for p in df_tf["santral"].dropna().astype(str).tolist()}
    if not allowed_plants:
        return []
    out = []
    for t in termin_data:
        if not isinstance(t, dict):
            continue
        if str(t.get("santral", "")) not in allowed_plants:
            continue
        if t.get("planlandi", False):
            continue
        dt = pd.to_datetime(t.get("termin_tarihi"), errors="coerce")
        if pd.isna(dt):
            continue
        if (dt.date() - today).days <= 60:
            out.append(t)
    return out


def render(*args, **kwargs):
    inject_corporate_css()
    render_page_header_with_plant("Santral Periyodik Kontrol & Yasal Termin Takibi [Demo / Takip Şablonu]", "İSG, Çevre, IT, Yangın, Elektrik periyodik muayene ve yasal yükümlülüklerin liste takibi (Örnek Şablon Takvimi; otomatik e-posta bu ekranda g\u00f6nderilmez)", "⏱️")
    try:
        from config.data_paths import oku_ortak as _dp_ortak
        TERMIN_FILE = str(_dp_ortak("periyodik_terminler.json"))
        USER_FILE = str(_dp_ortak("users.json"))
    except Exception:
        TERMIN_FILE = "data/periyodik_terminler.json"
        USER_FILE = "data/users.json"
    def load_termin_data():
        if not os.path.exists(TERMIN_FILE):
            return []
        try:
            with open(TERMIN_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    def save_termin_data(data):
        try:
            from utils.file_lock import atomic_write_json
            atomic_write_json(TERMIN_FILE, data)
            return True
        except Exception:
            return False
    def load_users():
        if not os.path.exists(USER_FILE):
            return {}
        try:
            with open(USER_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    users_db = load_users()
    termin_data = load_termin_data()
    logged_user = st.session_state.get('user', {}) or {}
    user_name = logged_user.get('name', 'Mehmet Sait Karaoğlu')
    # Oturumda rol yoksa admin değil en düşük salt-okunur rol kullanılır (fail-safe).
    user_role = _resolve_session_role(logged_user.get('role'))
    user_plant = logged_user.get('plant', 'Tümü')
    try:
        from utils.role_manager import has_all_plants_access
        is_multi_plant_user = bool(has_all_plants_access(user_role, user_plant))
    except Exception as exc:
        # Fail-closed: yetki sorgusu çökerse kullanıcı çok sahalı sayılmaz.
        import logging as _logging
        _logging.getLogger(__name__).warning(
            "Periyodik termin çok-saha yetkisi denetlenemedi (%s); tek saha kapsamı uygulanıyor.", exc
        )
        is_multi_plant_user = False
    def find_plant_representative(plant_name, representative_role):
        """
        Belirli bir santraldeki ilgili temsilciyi (İSG, Çevre, IT vb.) users_db üzerinden bulur.
        """
        for uname, u in users_db.items():
            u_temsil = u.get("temsilcilik", "")
            u_plant = u.get("plant", "")
        
            # Temsilcilik türü eşleşmesi
            if u_temsil and representative_role and (representative_role.lower() in u_temsil.lower() or u_temsil.lower() in representative_role.lower()):
                if u_plant == plant_name or u_plant == "Tümü" or is_multi_plant_user:
                    return {
                        "username": uname,
                        "name": u.get("name", ""),
                        "email": u.get("email", ""),
                        "phone": u.get("phone", ""),
                        "role": u.get("role", ""),
                        "temsilcilik": u_temsil
                    }
        return None
    today = datetime.date.today()
    if termin_data:
        df_t = pd.DataFrame(termin_data)
        df_t['termin_dt'] = pd.to_datetime(df_t['termin_tarihi'], errors='coerce')
        df_t['kalan_gun'] = (df_t['termin_dt'].dt.date - today).apply(lambda d: d.days if pd.notna(d) else 0)
    
        def calc_termin_status(days):
            if pd.isna(days): return "Bilinmiyor"
            if days < 0:
                return "🔴 Süresi Geçti"
            elif days <= 60:
                return "🟠 Termin Yaklaşıyor (≤ 60 Gün)"
            else:
                return "🟢 Süre Geçerli"
            
        df_t['durum'] = df_t['kalan_gun'].apply(calc_termin_status)
    
        # Yetki kapsamı: yalnızca yetkili sahalar (SSOT; virgüllü çoklu saha dahil).
        try:
            from utils.role_manager import filter_df_by_authorized_plants as _fdf_term
            df_t = _fdf_term(df_t, "santral", user_role, user_plant)
        except Exception:
            if not is_multi_plant_user:
                df_t = df_t[df_t['santral'] == user_plant]
    else:
        df_t = pd.DataFrame()
    if not df_t.empty:
        total_t = len(df_t)
        expired_t = len(df_t[df_t['durum'] == "🔴 Süresi Geçti"])
        warning_t = len(df_t[df_t['durum'] == "🟠 Termin Yaklaşıyor (≤ 60 Gün)"])
        safe_t = len(df_t[df_t['durum'] == "🟢 Süre Geçerli"])
    
        k1, k2, k3, k4 = st.columns(4)
        with k1:
            render_metric_card("Toplam Periyodik Yükümlülük", f"{total_t}", "kontrol", "blue")
        with k2:
            render_metric_card("🔴 Süresi Dolan Muayeneler", f"{expired_t}", "acil aksiyon", "red" if expired_t > 0 else "green")
        with k3:
            render_metric_card("🟠 Yaklaşan Terminler (≤60G)", f"{warning_t}", "temsilciye bildirilecek", "orange" if warning_t > 0 else "green")
        with k4:
            render_metric_card("🟢 Geçerli Kontroller", f"{safe_t}", "yasal süre uygun", "green")
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("➕ Yeni Periyodik Muayene & Yasal Termin Kaydı Ekle")
    with st.expander("📝 Yeni Periyodik Yükümlülük Tanımla", expanded=False):
        try:
            from config.plant_registry import list_plant_ids as _t_pids
            plant_options = _t_pids() or [user_plant]
        except Exception:
            plant_options = [user_plant]
        try:
            from utils.role_manager import filter_authorized_plants as _fap_term
            plant_options = [p for p in _fap_term(plant_options, user_role, user_plant) if str(p).strip()] or plant_options
        except Exception:
            pass
    
        f_c1, f_c2 = st.columns(2)
        with f_c1:
            if is_multi_plant_user:
                new_t_plant = st.selectbox("1. Santral / Saha Seçimi:", plant_options, index=0, key="t_plant_sel")
            else:
                new_t_plant = user_plant
                st.text_input("1. Santral / Saha:", value=user_plant, disabled=True, key="t_plant_fix")
            
            t_categories = [
                "İSG & Yangın Güvenliği",
                "İSG & Elektrik Güvenliği",
                "İSG & Mekanik Güvenlik",
                "İSG & Sağlık",
                "Çevre & Sıfır Atık",
                "IT & Siber Güvenlik",
                "Enerji & Verimlilik",
                "Kalite & Yasal İzinler"
            ]
            new_t_cat = st.selectbox("2. Yükümlülük Kategorisi:", t_categories, key="t_cat_sel")
        
            t_roles = [
                "İSG Temsilcisi",
                "Çevre Temsilcisi",
                "IT & Siber Güvenlik Temsilcisi",
                "Yangın & Acil Durum Temsilcisi",
                "Kalite & Dokümantasyon Temsilcisi",
                "Enerji & Verimlilik Temsilcisi"
            ]
            new_t_rep_role = st.selectbox("3. İlgili Sorumlu Temsilcilik:", t_roles, key="t_rep_role_sel")
        
            # Seçilen santral ve temsilciliğe göre sorumlu kişiyi otomatik bul
            matched_rep = find_plant_representative(new_t_plant, new_t_rep_role)
            if matched_rep:
                st.success(f"🎯 **Atanan Temsilci:** {matched_rep['name']} ({matched_rep['email']})")
                default_rep_name = matched_rep['name']
                default_rep_email = matched_rep['email']
            else:
                st.info(f"ℹ️ {new_t_plant} için tanımlı {new_t_rep_role} bulunamadı. Genel santral yöneticisi atanacak.")
                default_rep_name = user_name
                default_rep_email = logged_user.get('email', 'mozsahin@borusanenbwenerji.com')
            
            new_t_title = st.text_input("4. Periyodik Kontrol / Yükümlülük Adı:", placeholder="Örn: Portatif Yangın Tüpleri Yıllık Basınç Testi", key="t_title_in")
        
        with f_c2:
            new_t_inst = st.text_input("5. Akredite Muayene Kuruluşu / Yetkili Merci:", placeholder="Örn: TSE / EMO / TÜRKAK Akredite Kuruluş", key="t_inst_in")
        
            t_col1, t_col2 = st.columns(2)
            with t_col1:
                new_last_date = st.date_input("6. Son Yapılış Tarihi:", value=(datetime.date.today() - datetime.timedelta(days=330)), key="t_last_date_in")
            with t_col2:
                new_period_months = st.number_input("7. Periyot (Ay):", min_value=1, max_value=60, value=12, key="t_period_in")
            
            # Termin tarihi hesabı
            calc_deadline_dt = new_last_date + datetime.timedelta(days=int(new_period_months * 30.4375))
            st.markdown(f"📅 **Hesaplanan Son Termin Tarihi:** `{calc_deadline_dt.strftime('%d.%m.%Y')}`")
        
            new_t_notes = st.text_area("8. Açıklama & Hazırlık Notları:", placeholder="Kontrol öncesi alınacak İSG izinleri, randevu detayları...", key="t_notes_in")
            new_t_doc = st.file_uploader("9. Muayene Raporu / Sertifika (PDF / Görsel — Opsiyonel):", type=["pdf", "png", "jpg", "jpeg"], key="t_new_doc_up")

        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("💾 Periyodik Yükümlülük Kaydını Oluştur", type="primary", width="stretch", key="save_new_termin_btn"):
            if not new_t_title or not new_t_title.strip():
                st.error("Lütfen Periyodik Kontrol / Yükümlülük Adı alanını doldurunuz.")
            else:
                new_tid = f"TRM-2026-{_sonraki_termin_no(termin_data):03d}"
                saved_doc = ""
                if new_t_doc is not None:
                    try:
                        doc_dir = os.path.join("data", "ortak", "muayene_raporlari")
                        os.makedirs(doc_dir, exist_ok=True)
                        doc_path = os.path.join(doc_dir, f"{new_tid}_{os.path.basename(new_t_doc.name).replace(' ', '_')}")
                        with open(doc_path, "wb") as _fd:
                            _fd.write(new_t_doc.getvalue())
                        saved_doc = doc_path
                    except Exception:
                        pass
                new_t_obj = {
                    "id": new_tid,
                    "santral": new_t_plant,
                    "olay_adi": new_t_title.strip(),
                    "kategori": new_t_cat,
                    "ilgili_temsilcilik": new_t_rep_role,
                    "sorumlu_temsilci": default_rep_name,
                    "sorumlu_email": default_rep_email,
                    "son_yapilis_tarihi": str(new_last_date),
                    "termin_tarihi": str(calc_deadline_dt),
                    "periyot_ay": int(new_period_months),
                    "akredite_kurum": new_t_inst.strip() if new_t_inst else "-",
                    "planlandi": False,
                    "notlar": new_t_notes.strip() if new_t_notes else "-",
                    "rapor_yolu": saved_doc,
                }
                termin_data.append(new_t_obj)
                if save_termin_data(termin_data):
                    log_activity(
                        modul="Santral İşletme Modülü",
                        menu="Periyodik Muayene & Termin Takibi",
                        sekme="Yeni Termin Ekleme",
                        islem_tipi="➕ Veri Ekleme",
                        detay=f"[{new_t_plant}] {new_t_title} periyodik kontrolü eklendi. Sorumlu: {default_rep_name} ({new_t_rep_role})",
                        saha=new_t_plant,
                        etkilenen_alan=f"Termin #{new_t_obj['id']}",
                        yeni_deger=f"{new_t_title} ({calc_deadline_dt})"
                    )
                    st.success(f"✅ **{new_t_title}** periyodik kontrolü başarıyla kaydedildi ve **{default_rep_name} ({new_t_rep_role})** ile eşleştirildi!")
                    st.rerun()
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("📋 Santral Periyodik Kontrol ve Yasal Termin Tablosu")
    fc1, fc2, fc3, fc4 = st.columns(4)
    with fc1:
        if is_multi_plant_user:
            f_saha = st.selectbox("🏭 Saha Filtresi:", ["Tüm Sahalar"] + plant_options, index=0, key="tf_saha")
        else:
            f_saha = user_plant
            st.selectbox("🏭 Saha Filtresi:", [user_plant], index=0, disabled=True, key="tf_saha_dis")
    with fc2:
        f_temsil = st.selectbox("👤 Temsilcilik Filtresi:", ["Tüm Temsilcilikler", "İSG Temsilcisi", "Çevre Temsilcisi", "IT & Siber Güvenlik Temsilcisi", "Yangın & Acil Durum", "Enerji & Verimlilik"], key="tf_temsil")
    with fc3:
        f_durum = st.selectbox("⏳ Durum Filtresi:", ["Tümü", "🔴 Süresi Geçti", "🟠 Termin Yaklaşıyor (≤ 60 Gün)", "🟢 Süre Geçerli", "⚠️ Dikkat Edilmesi Gerekenler (Kritik + Yaklaşan)"], index=0, key="tf_durum")
    with fc4:
        f_arama = st.text_input("🔍 Kontrol / Olay Ara:", placeholder="Yangın, Topraklama, Atık, SCADA...", key="tf_search")
    df_tf = df_t.copy() if not df_t.empty else pd.DataFrame()
    if not df_tf.empty:
        if f_saha != "Tüm Sahalar":
            df_tf = df_tf[df_tf['santral'] == f_saha]
        if f_temsil != "Tüm Temsilcilikler":
            clean_rep = f_temsil.split(" ")[0]
            df_tf = df_tf[df_tf['ilgili_temsilcilik'].str.contains(clean_rep, na=False, case=False)]
        if f_durum == "🔴 Süresi Geçti":
            df_tf = df_tf[df_tf['durum'] == "🔴 Süresi Geçti"]
        elif f_durum == "🟠 Termin Yaklaşıyor (≤ 60 Gün)":
            df_tf = df_tf[df_tf['durum'] == "🟠 Termin Yaklaşıyor (≤ 60 Gün)"]
        elif f_durum == "🟢 Süre Geçerli":
            df_tf = df_tf[df_tf['durum'] == "🟢 Süre Geçerli"]
        elif f_durum == "⚠️ Dikkat Edilmesi Gerekenler (Kritik + Yaklaşan)":
            df_tf = df_tf[df_tf['durum'].isin(["🔴 Süresi Geçti", "🟠 Termin Yaklaşıyor (≤ 60 Gün)"])]
        if f_arama and f_arama.strip():
            q = f_arama.strip().lower()
            df_tf = df_tf[
                df_tf['olay_adi'].str.lower().str.contains(q, na=False) |
                df_tf['kategori'].str.lower().str.contains(q, na=False) |
                df_tf['sorumlu_temsilci'].str.lower().str.contains(q, na=False)
            ]
    if df_tf.empty:
        st.info("Seçilen filtre kriterlerine uygun periyodik kontrol kaydı bulunamadı.")
    else:
        # Dinamik Temsilci Güncellemesi (users.json ile anlık senkronizasyon)
        table_rows = []
        for _, r in df_tf.iterrows():
            # users_db'den güncel temsilciyi doğrula
            plant_rep = find_plant_representative(r['santral'], r['ilgili_temsilcilik'])
            rep_name = plant_rep['name'] if plant_rep else r.get('sorumlu_temsilci', '-')
            rep_mail = plant_rep['email'] if plant_rep else r.get('sorumlu_email', '-')
        
            table_rows.append({
                "Kayıt No": r['id'],
                "Santral": r['santral'],
                "Periyodik Kontrol / Yasal Yükümlülük": r['olay_adi'],
                "Kategori": r['kategori'],
                "İlgili Temsilcilik": r['ilgili_temsilcilik'],
                "Sorumlu Temsilci": f"{rep_name} ({rep_mail})",
                "Son Yapılış": r.get('son_yapilis_tarihi', '-'),
                "Son Termin Tarihi": r.get('termin_tarihi', '-'),
                "Kalan Süre": f"{abs(r['kalan_gun'])} gün geçti" if r['kalan_gun'] < 0 else f"{r['kalan_gun']} gün kaldı",
                "Durum": r['durum'],
                "Akredite Merci": r.get('akredite_kurum', '-'),
                "Notlar": r.get('notlar', '-')
            })
        
        df_show_t = pd.DataFrame(table_rows)
    
        def highlight_termin_status(val):
            if "🔴" in str(val) or "Geçti" in str(val):
                return 'background-color: #fee2e2; color: #991b1b; font-weight: bold;'
            elif "🟠" in str(val) or "Yaklaşıyor" in str(val):
                return 'background-color: #fef3c7; color: #92400e; font-weight: bold;'
            elif "🟢" in str(val) or "Geçerli" in str(val):
                return 'background-color: #dcfce7; color: #166534; font-weight: bold;'
            return ''

        styled_df_t = df_show_t.style.map(highlight_termin_status, subset=['Durum']).set_properties(**{'border': '1px solid #e2e8f0'})
    
        st.dataframe(
            styled_df_t,
            width="stretch",
            hide_index=True,
            column_config={
                "Kayıt No": st.column_config.TextColumn("Kayıt No", width="small"),
                "Santral": st.column_config.TextColumn("Santral", width="small"),
                "Periyodik Kontrol / Yasal Yükümlülük": st.column_config.TextColumn("Kontrol / Yükümlülük", width="large"),
                "Kategori": st.column_config.TextColumn("Kategori", width="medium"),
                "İlgili Temsilcilik": st.column_config.TextColumn("Temsilcilik", width="medium"),
                "Sorumlu Temsilci": st.column_config.TextColumn("Sorumlu Temsilci & İletişim", width="large"),
                "Son Yapılış": st.column_config.TextColumn("Son Kontrol", width="small"),
                "Son Termin Tarihi": st.column_config.TextColumn("Son Termin", width="small"),
                "Kalan Süre": st.column_config.TextColumn("Kalan Süre", width="small"),
                "Durum": st.column_config.TextColumn("Durum", width="medium"),
                "Akredite Merci": st.column_config.TextColumn("Yetkili Kurum", width="medium"),
                "Notlar": st.column_config.TextColumn("Açıklama", width="medium")
            }
        )

        # Tek tıkla Muayene Tamamlandı & Yeni Termin Hesaplama Paneli
        with st.expander("✅ Muayene Tamamlandı — Termin Yenile & Rapor Yükle", expanded=False):
            _renew_opts = {
                f"[{r['id']}] {r['santral']} — {r['olay_adi']} (Termin: {r.get('termin_tarihi', '-')})": r['id']
                for _, r in df_tf.iterrows()
            }
            _sel_lbl = st.selectbox("Yenilenecek Periyodik Kontrolü Seçin:", list(_renew_opts.keys()), key="t_renew_sel")
            _sel_tid = _renew_opts[_sel_lbl]
            _target_rec = next((x for x in termin_data if x.get("id") == _sel_tid), None)
            if _target_rec is not None:
                rc1, rc2, rc3 = st.columns([1.2, 1.0, 1.8])
                with rc1:
                    _done_date = st.date_input("Muayene Yapılış Tarihi:", value=datetime.date.today(), key="t_renew_date")
                with rc2:
                    _p_mo = int(_target_rec.get("periyot_ay") or 12)
                    _next_dl = _done_date + datetime.timedelta(days=int(_p_mo * 30.4375))
                    st.markdown(f"<div style='margin-top:28px;'>📅 <b>Yeni Termin:</b> <code>{_next_dl.strftime('%d.%m.%Y')}</code> ({_p_mo} ay)</div>", unsafe_allow_html=True)
                with rc3:
                    _renew_doc = st.file_uploader("Yeni Muayene Raporu (PDF/Görsel — Opsiyonel):", type=["pdf", "png", "jpg", "jpeg"], key="t_renew_doc")
                if st.button("✅ Muayeneyi Tamamla ve Yeni Termini Kaydet", type="primary", width="stretch", key="t_renew_btn"):
                    _target_rec["son_yapilis_tarihi"] = str(_done_date)
                    _target_rec["termin_tarihi"] = str(_next_dl)
                    _target_rec["planlandi"] = False
                    if _renew_doc is not None:
                        try:
                            doc_dir = os.path.join("data", "ortak", "muayene_raporlari")
                            os.makedirs(doc_dir, exist_ok=True)
                            doc_path = os.path.join(doc_dir, f"{_sel_tid}_{_done_date}_{os.path.basename(_renew_doc.name).replace(' ', '_')}")
                            with open(doc_path, "wb") as _fd:
                                _fd.write(_renew_doc.getvalue())
                            _target_rec["rapor_yolu"] = doc_path
                        except Exception:
                            pass
                    if save_termin_data(termin_data):
                        st.success(f"✅ **{_target_rec['olay_adi']}** güncellendi — Yeni termin: **{_next_dl.strftime('%d.%m.%Y')}**")
                        st.rerun()
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("🔔 Yaklaşan Termin Hatırlatma Listesi (bu ekranda otomatik e-posta gönderilmez)")
    with st.expander("✉️ Sorumlu Temsilcilere (İSG, Çevre, IT) Hatırlatma Listesi — e-posta gönderimi bu ekrandan yapılmaz", expanded=True):
        st.markdown("""
<div style='background: #f8fafc; border-left: 4px solid #F47B20; padding: 12px 16px; border-radius: 6px; margin-bottom: 15px;'>
<div style='font-size: 13px; color: #1e293b;'>
<strong>🎯 Akıllı Temsilci Eşleme Prensibi:</strong> 
Bildirimler ilgisiz kişilere gönderilmez. Yangın veya İSG ile ilgili muayeneler doğrudan <strong>İSG Temsilcisine</strong> (Örn: Murat Özşahin), Çevre/Atık konuları <strong>Çevre Temsilcisine</strong> (Örn: Yakuphan Gündüz), IT/Siber güvenlik konuları ise <strong>IT Temsilcisine</strong> e-posta olarak iletilir.
</div>
</div>
""", unsafe_allow_html=True)
    
        # Süresi dolan veya yaklaşan kontroller — YALNIZCA df_tf kapsamındaki (yetkili) santraller
        crit_events = _build_reminder_events(termin_data, df_tf, today)
    
        if not crit_events:
            st.success("🎉 Harika! Önümüzdeki 60 gün içerisinde süresi dolacak acil bir periyodik kontrol veya yasal termin bulunmamaktadır.")
        else:
            # Temsilcilere göre grupla
            rep_groups = {}
            for ev in crit_events:
                p_rep = find_plant_representative(ev['santral'], ev['ilgili_temsilcilik'])
                r_name = p_rep['name'] if p_rep else ev.get('sorumlu_temsilci', 'Yetkili')
                r_mail = p_rep['email'] if p_rep else ev.get('sorumlu_email', 'mozsahin@borusanenbwenerji.com')
                r_temsil = ev.get('ilgili_temsilcilik', 'Temsilci')
            
                key = (r_name, r_mail, r_temsil, ev['santral'])
                if key not in rep_groups:
                    rep_groups[key] = []
                rep_groups[key].append(ev)
            
            st.markdown(f"##### 🔔 Hatırlatma Gönderilecek Temsilciler ({len(rep_groups)} Temsilci):")
        
            for (r_name, r_mail, r_temsil, r_plant), ev_list in rep_groups.items():
                with st.container():
                    c_rep1, c_rep2 = st.columns([3, 1])
                    with c_rep1:
                        st.markdown(f"**👤 {r_name}** — `{r_temsil}` · 🏭 **{r_plant}** · ✉️ `{r_mail}`")
                        for ev_item in ev_list:
                            ev_dt = pd.to_datetime(ev_item['termin_tarihi']).date()
                            ev_days = (ev_dt - today).days
                            durum_badge = f"🔴 {abs(ev_days)} gün geçti" if ev_days < 0 else f"🟠 {ev_days} gün kaldı"
                            st.markdown(f"- **{ev_item['olay_adi']}** (Son Termin: {ev_item['termin_tarihi']} — `{durum_badge}`)")
                    with c_rep2:
                        st.caption(f"ℹ️ {len(ev_list)} yaklaşan/gecikmiş termin")
                    st.markdown("---")
    st.markdown("<br>", unsafe_allow_html=True)
    if not df_tf.empty:
        csv_data = df_tf.to_csv(index=False).encode('utf-8-sig')
        st.download_button(
            "📥 Periyodik Kontrol & Termin Listesini CSV / Excel İndir",
            data=csv_data,
            file_name=f"Santral_Periyodik_Terminler_{datetime.date.today().strftime('%Y%m%d')}.csv",
            mime="text/csv",
            width="stretch"
        )
