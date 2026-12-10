import streamlit as st
import pandas as pd
import numpy as np
import datetime
from theme import inject_corporate_css, render_section_header, render_metric_card
from audit_logger import load_audit_logs, log_activity
from navigation.sidebar import render_page_header_with_plant

inject_corporate_css()

# Rol ve Yetki Güvenlik Kontrolü
user_role = st.session_state.get('user', {}).get('role', '')
if user_role != "Sistem Yöneticisi":
    st.error("⛔ **Yetkisiz Erişim:** Değişiklik ve Denetim İzi (Audit Log) portalı yalnızca **Sistem Yöneticisi** yetkisine sahip kullanıcılara açıktır.")
    st.info("Erişim yetkisi talepleriniz için lütfen Borusan EnBW Sistem Yöneticisi ile iletişime geçiniz.")
    st.stop()

render_page_header_with_plant("Değişiklik & Denetim İzi (Audit Log) Portalı", "Tüm sistem sayfalarında, sekmelerinde ve veritabanında yapılan tüm veri ekleme, silme, güncelleme ve e-posta işlemlerinin izlenmesi", "🛡️")

# -----------------------------------------------------------------------------
# Sistem Modül & Menü & Sekme Hiyerarşisi
# -----------------------------------------------------------------------------
MODULE_HIERARCHY = {
    "Türbin Teknik Analiz Modülü": {
        "Veri Yükleme": ["Tüm Sekmeler", "SCADA 10-dk Veri Yükleme", "Event/Alarm Veri Yükleme", "Santral Seçimi"],
        "Yönetici Özeti": ["Tüm Sekmeler", "Genel Performans Özeti", "Kayıp Enerji Özeti", "Santral Haritası"],
        "Performans ve Güç Eğrisi": ["Tüm Sekmeler", "Türbin Bazlı Performans Tablosu", "Power Curve Analizi", "Karşılaştırmalı Power Curve Analizi"],
        "Karşılaştırmalı Pitch Analizi": ["Tüm Sekmeler", "Güç & Pitch Eğrisi Karşılaştırması", "Sıfır Kalibrasyon Sapması", "ΔPitch Analizi", "Santral Pitch Sağlık Matrisi"],
        "Anomali Tespiti": ["Tüm Sekmeler", "Sıcaklık Anomalileri", "Pitch/Yaw Sapmaları", "Dengesiz Yük Analizi"],
        "Arıza & Duruş Analizi": ["Tüm Sekmeler", "Duruş Süreleri Dağılımı", "Kayıp Enerji Analizi", "Alarm Dağılımı"],
        "Rüzgar Analizi": ["Tüm Sekmeler", "Rüzgar Gülü (Weibull)", "Yön Dağılımı", "Türbülans Yoğunluğu"],
        "Arıza Bildirimi": ["Tüm Sekmeler", "Yeni Arıza Girişi & Bildirim", "Açık Arızalar Listesi", "Şef Teknisyen Bildirimi"],
        "Otomatik Raporlama": ["Tüm Sekmeler", "Haftalık Yönetici Raporu", "Aylık İSG & Performans Raporu", "Otomatik E-Posta Dağıtımı"]
    },
    "Santral İşletme Modülü": {
        "Sistem ve Bağlantı İzleme": ["Tüm Sekmeler", "TEİAŞ Trafo Merkezi & İletim", "Hücre & Kesici Durumları", "Fider Dağılımı", "Genel İzleme"],
        "İşlem Kaydı": ["Tüm Sekmeler", "İşlem Kayıtları Tablosu", "İşlem Durumu Güncelleme", "Yeni İşlem Başlatma"],
        "Periyodik Muayene & Termin Takibi": ["Tüm Sekmeler", "Termin Tablosu", "Yeni Termin Ekleme", "Temsilci E-Posta Bildirimi"],
        "Yetkinlik ve Eğitimler": ["Tüm Sekmeler", "Personel Yetkinlik & Sertifika Takibi", "Eğitim & Yenileme Planlama Takvimi", "Şef Teknisyen E-Posta Bildirimi", "Otomatik 90 Gün Sayacı"]
    },
    "Admin & Sistem Yönetimi": {
        "Kullanıcı ve Rol Yönetimi": ["Tüm Sekmeler", "Kullanıcı Profilleri", "Yeni Kullanıcı Ekle / Sil", "Yetki ve Rol Atama"],
        "Sistem Ayarları & Entegrasyonlar": ["Tüm Sekmeler", "Outlook COM Entegrasyonu", "Otomatik Zamanlayıcı", "Günlük Otomatik Yedekleme", "Denetim İzi Yapılandırması"]
    }
}

# -----------------------------------------------------------------------------
# Log Verisini Yükle
# -----------------------------------------------------------------------------
raw_logs = load_audit_logs()

if not raw_logs:
    st.info("Henüz sistemde kayıtlı denetim izi logu bulunmamaktadır.")
    df_logs = pd.DataFrame()
else:
    df_logs = pd.DataFrame(raw_logs)
    df_logs['dt'] = pd.to_datetime(df_logs['timestamp'], errors='coerce')

from utils.role_manager import has_all_plants_access as _h_dl, filter_df_by_authorized_plants as _f_dl
_dl_see_all = bool(_h_dl())
if not _dl_see_all:
    df_logs = _f_dl(df_logs, "saha")

# =============================================================================
# 1. ÜST KPI METRİK KARTLARI
# =============================================================================
if not df_logs.empty:
    total_logs = len(df_logs)
    unique_users = df_logs['kullanici'].nunique()
    today_count = len(df_logs[df_logs['dt'].dt.date == datetime.date.today()])
    
    insert_count = len(df_logs[df_logs['islem_tipi'].str.contains('Ekleme|Yükleme', na=False)])
    update_count = len(df_logs[df_logs['islem_tipi'].str.contains('Güncelleme|Ayar', na=False)])
    mail_count = len(df_logs[df_logs['islem_tipi'].str.contains('E-Posta', na=False)])
    
    m1, m2, m3, m4, m5 = st.columns(5)
    with m1:
        render_metric_card("Toplam Denetim Kaydı", f"{total_logs}", "adet işlem", "blue")
    with m2:
        render_metric_card("Aktif Kullanıcı", f"{unique_users}", "kişi", "blue")
    with m3:
        render_metric_card("Bugün Yapılan İşlem", f"{today_count}", "işlem", "green" if today_count > 0 else "blue")
    with m4:
        render_metric_card("Veri Ekleme & Yükleme", f"{insert_count}", "kayıt", "green")
    with m5:
        render_metric_card("E-Posta & Bildirim", f"{mail_count}", "iletim", "orange" if mail_count > 0 else "blue")

st.markdown("<br>", unsafe_allow_html=True)

# =============================================================================
# 2. DİNAMİK HİYERARŞİK POP-UP / FİLTRELEME ÇUBUĞU
# =============================================================================
render_section_header("🔍 Dinamik Denetim İzi & Değişiklik Filtreleri")

col_f1, col_f2, col_f3, col_f4 = st.columns(4)

# -----------------------------------------------------------------------------
# 1. POP-UP: MODÜL SEÇİMİ
# -----------------------------------------------------------------------------
mod_options = ["Tüm Modüller"] + list(MODULE_HIERARCHY.keys())
with col_f1:
    selected_mod = st.selectbox(
        "🏭 1. Modül Seçimi:",
        options=mod_options,
        index=0,
        help="Türbin Teknik Analiz Modülü veya Santral İşletme Modülünü filtreler."
    )

# -----------------------------------------------------------------------------
# 2. POP-UP: MENÜ / SAYFA SEÇİMİ (1. MODÜLE GÖRE DİNAMİK)
# -----------------------------------------------------------------------------
if selected_mod == "Tüm Modüller":
    all_menus = []
    for mod_k, mod_v in MODULE_HIERARCHY.items():
        all_menus.extend(list(mod_v.keys()))
    menu_options = ["Tüm Menüler / Sayfalar"] + sorted(list(set(all_menus)))
else:
    menu_options = ["Tüm Menüler / Sayfalar"] + list(MODULE_HIERARCHY[selected_mod].keys())

with col_f2:
    selected_menu = st.selectbox(
        "📑 2. Menü / Sayfa Seçimi (Dinamik):",
        options=menu_options,
        index=0,
        help="Seçilen modüle bağlı sayfaları (Performans, Yetkinlik, Arıza vb.) dinamik listeler."
    )

# -----------------------------------------------------------------------------
# 3. POP-UP: SEKME / ALT ALAN SEÇİMİ (2. MENÜYE GÖRE DİNAMİK)
# -----------------------------------------------------------------------------
if selected_menu != "Tüm Menüler / Sayfalar":
    # İlgili menünün sekmelerini bul
    found_tabs = []
    for mod_k, mod_v in MODULE_HIERARCHY.items():
        if selected_menu in mod_v:
            found_tabs = mod_v[selected_menu]
            break
    tab_options = found_tabs if found_tabs else ["Tüm Sekmeler"]
else:
    tab_options = ["Tüm Sekmeler"]

with col_f3:
    selected_tab = st.selectbox(
        "🗂️ 3. Sekme / Alt Alan Seçimi (Dinamik):",
        options=tab_options,
        index=0,
        help="Seçilen sayfanın içindeki spesifik sekmeyi veya analiz görünümünü filtreler."
    )

# -----------------------------------------------------------------------------
# 4. POP-UP: İSİM / KULLANICI SEÇİMİ
# -----------------------------------------------------------------------------
all_log_users = sorted(df_logs['kullanici'].unique().tolist()) if not df_logs.empty else []
user_options = ["Tüm Kullanıcılar"] + all_log_users

with col_f4:
    selected_user = st.selectbox(
        "👤 4. Değişiklik Yapan İsim:",
        options=user_options,
        index=0,
        help="Değişikliği veya veri girişini yapan personeli/yöneticiyi filtreler."
    )

# İkinci Filtre Satırı: İşlem Tipi, Saha ve Tarih Aralığı
col_f5, col_f6, col_f7, col_f8 = st.columns(4)

with col_f5:
    action_types = ["Tüm İşlem Tipleri", "➕ Veri Ekleme", "✏️ Veri Güncelleme", "⚙️ Ayar Değişikliği", "✉️ E-Posta Gönderimi", "📥 Veri Yükleme", "🗑️ Veri Silme"]
    selected_action = st.selectbox("⚡ 5. İşlem Tipi:", options=action_types, index=0)

with col_f6:
    all_sahas = sorted(df_logs['saha'].unique().tolist()) if not df_logs.empty else []
    _saha_opts = (["Tüm Sahalar"] + all_sahas) if _dl_see_all else (all_sahas if all_sahas else ["—"])
    selected_saha = st.selectbox("📍 6. Saha / Santral Lokasyonu:", options=_saha_opts, index=0, disabled=(not _dl_see_all and len(_saha_opts) <= 1))

with col_f7:
    min_date = df_logs['dt'].min().date() if not df_logs.empty and pd.notna(df_logs['dt'].min()) else datetime.date.today() - datetime.timedelta(days=30)
    start_date = st.date_input("📅 7. Başlangıç Tarihi:", value=min_date)

with col_f8:
    max_date = df_logs['dt'].max().date() if not df_logs.empty and pd.notna(df_logs['dt'].max()) else datetime.date.today()
    end_date = st.date_input("📅 8. Bitiş Tarihi:", value=max_date)

# -----------------------------------------------------------------------------
# Filtreleme Mantığı Uygula
# -----------------------------------------------------------------------------
df_filtered = df_logs.copy() if not df_logs.empty else pd.DataFrame()

if not df_filtered.empty:
    # 1. Modül Filtresi
    if selected_mod != "Tüm Modüller":
        df_filtered = df_filtered[df_filtered['modul'] == selected_mod]
        
    # 2. Menü Filtresi
    if selected_menu != "Tüm Menüler / Sayfalar":
        df_filtered = df_filtered[df_filtered['menu'] == selected_menu]
        
    # 3. Sekme Filtresi
    if selected_tab != "Tüm Sekmeler":
        df_filtered = df_filtered[df_filtered['sekme'] == selected_tab]
        
    # 4. Kullanıcı Filtresi
    if selected_user != "Tüm Kullanıcılar":
        df_filtered = df_filtered[df_filtered['kullanici'] == selected_user]
        
    # 5. İşlem Tipi Filtresi
    if selected_action != "Tüm İşlem Tipleri":
        clean_act = selected_action.split(" ")[-1]
        df_filtered = df_filtered[df_filtered['islem_tipi'].str.contains(clean_act, na=False, case=False)]
        
    # 6. Saha Filtresi
    if selected_saha != "Tüm Sahalar":
        df_filtered = df_filtered[df_filtered['saha'] == selected_saha]
        
    # 7 & 8. Tarih Filtresi
    if pd.notna(start_date) and pd.notna(end_date):
        df_filtered = df_filtered[(df_filtered['dt'].dt.date >= start_date) & (df_filtered['dt'].dt.date <= end_date)]

st.markdown("<br>", unsafe_allow_html=True)

# =============================================================================
# 3. DENETİM İZİ & DEĞİŞİKLİK LOGLARI TABLOSU
# =============================================================================
render_section_header(f"📋 Denetim İzi & Değişiklik Kayıtları ({len(df_filtered)} Kayıt)")

if df_filtered.empty:
    st.warning("Seçilen filtre kriterlerine uygun denetim izi veya değişiklik kaydı bulunamadı.")
else:
    # Tablo formatla
    table_rows = []
    for idx, r in df_filtered.iterrows():
        table_rows.append({
            "Log ID": r['id'],
            "Tarih & Saat": r['timestamp'],
            "Kullanıcı Adı": r['kullanici'],
            "Kullanıcı Rolü": r.get('rol', '-'),
            "Modül": r['modul'],
            "Menü / Sayfa": r['menu'],
            "Sekme / Alt Alan": r['sekme'],
            "İşlem Tipi": r['islem_tipi'],
            "Saha / Lokasyon": r.get('saha', '-'),
            "Etkilenen Veri / Alan": r.get('etkilenen_alan', '-'),
            "Eski Değer": r.get('eski_deger', '-'),
            "Yeni Değer": r.get('yeni_deger', '-'),
            "İşlem Detay Açıklaması": r.get('detay', '-')
        })
        
    df_show = pd.DataFrame(table_rows)
    
    def highlight_actions(val):
        if "Ekleme" in str(val) or "Yükleme" in str(val):
            return 'background-color: #dcfce7; color: #166534; font-weight: bold;'
        elif "Güncelleme" in str(val) or "Ayar" in str(val):
            return 'background-color: #fef3c7; color: #92400e; font-weight: bold;'
        elif "E-Posta" in str(val):
            return 'background-color: #e0f2fe; color: #0369a1; font-weight: bold;'
        elif "Silme" in str(val):
            return 'background-color: #fee2e2; color: #991b1b; font-weight: bold;'
        return ''

    styled_df = df_show.style.map(highlight_actions, subset=['İşlem Tipi']).set_properties(**{'border': '1px solid #e2e8f0'})
    
    st.dataframe(
        styled_df,
        width="stretch",
        hide_index=True,
        column_config={
            "Log ID": st.column_config.TextColumn("Log ID", width="small"),
            "Tarih & Saat": st.column_config.TextColumn("Tarih & Saat", width="medium"),
            "Kullanıcı Adı": st.column_config.TextColumn("Kullanıcı", width="medium"),
            "Kullanıcı Rolü": st.column_config.TextColumn("Rol", width="small"),
            "Modül": st.column_config.TextColumn("Modül", width="medium"),
            "Menü / Sayfa": st.column_config.TextColumn("Menü / Sayfa", width="medium"),
            "Sekme / Alt Alan": st.column_config.TextColumn("Sekme / Alt Alan", width="large"),
            "İşlem Tipi": st.column_config.TextColumn("İşlem Tipi", width="medium"),
            "Saha / Lokasyon": st.column_config.TextColumn("Saha", width="small"),
            "Etkilenen Veri / Alan": st.column_config.TextColumn("Etkilenen Veri/Alan", width="large"),
            "Eski Değer": st.column_config.TextColumn("Eski Değer", width="medium"),
            "Yeni Değer": st.column_config.TextColumn("Yeni Değer", width="medium"),
            "İşlem Detay Açıklaması": st.column_config.TextColumn("Açıklama / Detay", width="max")
        }
    )

st.markdown("<br>", unsafe_allow_html=True)

# =============================================================================
# 4. EXCEL / CSV DIŞA AKTARIM VE MANUEL DENETİM LOGU OLUŞTURMA
# =============================================================================
col_exp1, col_exp2 = st.columns([2, 2])

with col_exp1:
    if not df_filtered.empty:
        csv_data = df_filtered.to_csv(index=False).encode('utf-8-sig')
        st.download_button(
            "📥 Filtrelenmiş Logları CSV Olarak İndir",
            data=csv_data,
            file_name=f"Borusan_EnBW_Denetim_Loglari_{datetime.date.today().strftime('%Y%m%d')}.csv",
            mime="text/csv",
            width="stretch"
        )

with col_exp2:
    with st.expander("📝 Manuel Denetim İzi / Notu Ekle", expanded=False):
        with st.form("manual_log_form", clear_on_submit=True):
            m_mod = st.selectbox("Modül:", list(MODULE_HIERARCHY.keys()))
            m_menu = st.text_input("Menü / Sayfa:", value="Genel Denetim")
            m_tab = st.text_input("Sekme / Alt Alan:", value="Operasyonel Not")
            m_act = st.selectbox("İşlem Türü:", ["⚙️ Ayar Değişikliği", "✏️ Veri Güncelleme", "➕ Veri Ekleme"])
            m_field = st.text_input("Etkilenen Alan / Konu:", placeholder="Örn: Saha Güvenlik Prosedürü Revizyonu")
            m_detail = st.text_area("Detaylı Açıklama:")
            m_sub = st.form_submit_button("💾 Denetim Logunu Kaydet", type="primary", width="stretch")
            if m_sub:
                if not m_detail:
                    st.error("Lütfen detay açıklamasını doldurunuz.")
                else:
                    if log_activity(m_mod, m_menu, m_tab, m_act, m_detail, etkilenen_alan=m_field):
                        st.success("Denetim logu başarıyla sisteme kaydedildi!")
                        st.rerun()
