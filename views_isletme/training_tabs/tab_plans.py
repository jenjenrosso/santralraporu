"""
Tab 2: Eğitim & Yenileme Planlama Takvimi (Training Plans Tab)
"""
import streamlit as st
import pandas as pd
import datetime
from theme import render_section_header, render_metric_card
from audit_logger import log_activity
from services.training_service import save_training_plans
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


def _calc_egitime_kalan_gun(start_dt: pd.Series, today_d: datetime.date) -> pd.Series:
    """Plan başlangıcına kalan gün; geçersiz tarihte NaN (belirsiz) döner."""
    vals = (start_dt.dt.date - today_d).apply(lambda d: d.days if pd.notna(d) else pd.NA)
    return pd.to_numeric(vals, errors="coerce")


def _format_plan_remaining(k_gun) -> str:
    """Eğitime kalan süre metni; geçersiz tarih 'Tarih Belirsiz' olarak gösterilir."""
    if pd.isna(k_gun):
        return "⚪ Tarih Belirsiz"
    k_int = int(k_gun)
    if k_int < 0:
        return f"Geçti ({abs(k_int)} gün önce)"
    if k_int <= 7:
        return f"🔴 {k_int} gün kaldı (1 Hafta Eşiği)"
    if k_int <= 15:
        return f"🟠 {k_int} gün kaldı"
    return f"🟢 {k_int} gün kaldı"


def _sonraki_plan_no(plan_data) -> int:
    """Silme sonrası çakışmayı önlemek için mevcut en büyük sayısal ID + 1.

    Kayıt ID biçimi `PLAN-YYYY-NNN` olduğundan yalnızca sondaki sayıya bakılır;
    bozuk ID'ler atlanır. Liste boşsa 1 döner.
    """
    en_yuksek = 0
    for _k in (plan_data or []):
        try:
            _v = int(str((_k or {}).get("id", "")).split("-")[-1])
        except (TypeError, ValueError):
            continue
        if _v > en_yuksek:
            en_yuksek = _v
    return en_yuksek + 1


def render_plan_tab(df_certs: pd.DataFrame, cert_data: list, plan_data: list) -> None:
    """Renders Training & Renewal Planning Calendar Tab."""
    render_section_header("📅 Planlanan Eğitimler ve 1 Hafta Kala Hatırlatma Listesi (otomatik e-posta bu ekranda gönderilmez)")

    df_plans = pd.DataFrame(plan_data) if plan_data else pd.DataFrame()

    if not df_plans.empty:
        today_d = datetime.date.today()
        df_plans['start_dt'] = pd.to_datetime(df_plans['planlanan_baslangic'], errors='coerce')
        df_plans['end_dt'] = pd.to_datetime(df_plans['planlanan_bitis'], errors='coerce')

        # Eğitime Kalan Gün Hesabı (geçersiz tarih NaN kalır; 1 hafta filtresine girmez)
        df_plans['egitime_kalan_gun'] = _calc_egitime_kalan_gun(df_plans['start_dt'], today_d)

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
                                ℹ️ 1 HAFTA KALA LİSTE TAKİBİ (OTOMATİK MAİL YOK)
                            </span>
                            <span style='color: #fde68a; font-size: 12px;'>Eğitim Başlangıcına ≤ 7 Gün Kalanlar</span>
                        </div>
                        <h3 style='color: #ffffff; margin: 4px 0 8px 0; font-size: 20px; font-weight: 800;'>
                            🔔 {len(one_week_plans)} Personelin Eğitimi Önümüzdeki 7 Gün İçinde Başlıyor!
                        </h3>
                        <p style='color: #fef3c7; font-size: 13px; margin: 0; line-height: 1.5;'>
                            Sistem kuralı gereğince, planlanan eğitim tarihine 1 hafta kala ilgili <strong>Şef Teknisyenlere</strong> ve <strong>Bölge Müdürlerine</strong> lojistik, izin ve hazırlık için bu listede izlenir (otomatik e-posta gönderimi sunucu modunda devre dışıdır).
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
            k_str = _format_plan_remaining(r['egitime_kalan_gun'])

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
                from utils.role_manager import filter_authorized_plants as _fap_plan, has_all_plants_access as _haa_plan
                _plan_all = [s for s in _plan_pids() if str(s).strip()]
                if bool(_haa_plan()):
                    saha_list = ["-- Saha Seçiniz --"] + _plan_all + ["Tümü / Merkez"]
                else:
                    saha_list = [s for s in _fap_plan(_plan_all) if str(s).strip()] or ["—"]
            except Exception as _exc_fap_plan:
                logger.error("Yetki filtresi yüklenemedi, saha listesi kısıtlandı: %s", _exc_fap_plan)
                saha_list = ["—"]
            if pers_plant_val and pers_plant_val in saha_list:
                saha_idx = saha_list.index(pers_plant_val)
            else:
                saha_idx = 0
            plan_saha = st.selectbox("🏭 Saha / Santral:", saha_list, index=saha_idx, disabled=(len(saha_list) == 1 and saha_list[0] not in ("-- Saha Seçiniz --", "Tümü / Merkez")), key="new_plan_saha_sel")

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
            _plan_saha_ok = _saha_yetkili_mi(plan_saha)
            if not plan_pers or plan_pers in ["-- Personel Seçiniz --", "-- Yaklaşan Eğitimi Olan Personel Yok --", "-- Kayıtlı Personel Yok --"]:
                st.error("Lütfen listeden eğitimi planlanacak bir personel seçiniz.")
            elif not _plan_saha_ok:
                st.error("Bu saha için kayıt yetkiniz yok.")
            elif plan_saha == "-- Saha Seçiniz --":
                st.error("Lütfen bir Saha / Santral seçiniz.")
            elif plan_cat == "-- Kategori Seçiniz --":
                st.error("Lütfen bir Eğitim Kategorisi seçiniz.")
            elif not plan_title or not plan_title.strip():
                st.error("Lütfen Planlanan Eğitim / Sertifika Adı alanını doldurunuz.")
            else:
                new_p_obj = {
                    "id": f"PLAN-2026-{_sonraki_plan_no(plan_data):03d}",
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
                    st.success(f"✅ **{plan_pers}** için **{plan_title}** eğitimi başarıyla planlandı!")
                    st.rerun()
