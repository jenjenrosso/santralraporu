"""
Santral İşletme & Operasyon — Kısıntı ve Derate Talimat Yönetimi
Borusan EnBW Enerji — Rüzgar & Hibrit Santrali İşletme Platformu

Bu sayfa:
1. Teknisyenler için santral seçimini kilitler; teknisyenler yalnızca kendi santrallerini görür ve işlem yapar.
2. Form ve tablo sütunlarını birebir kullanıcının istediği sırada düzenler:
   Tarih | Talimat Tipi | Başlangıç Saati | Bitiş Saati | Talimat Süresi | Possible Power | KGÜP | OSOS Üretim | SAATLİK KAYIP | Açıklama
3. KGÜP her şartta zorunludur; yalnızca Açıklama opsiyoneldir, diğer tüm hücreler zorunludur.
4. Talimat Kaybı Hesabı: D - I serbest sapmadır ve talimat kaybı sayılmaz.
   Resmi YAT ve TEİAŞ Derate kısıntıları doğru algoritmalarla hesaplanır.
5. Parquet veritabanı ile eşzamanlı çift yönlü senkronizasyon sağlar.
"""
import datetime
import io
import logging
from typing import Optional
import numpy as np
import pandas as pd
import streamlit as st
from utils.role_manager import has_all_plants_access
from utils.state_manager import dataframe_content_hash

from theme import inject_corporate_css, render_page_header, render_section_header, render_metric_card
from services.curtailment_service import (
    load_reconciled_curtailment_dataframe,
    add_curtailment_entry,
    delete_curtailment_entry,
    duplicate_curtailment_entry,
    calculate_curtailment_loss_detailed,
    calculate_curtailment_loss_exact,
    fetch_auto_fill_for_curtailment_window,
    get_default_ska_limit_mw,
    is_hybrid_curtailment_plant,
    is_set_limit_talimat,
    normalize_curtailment_duration_hours,
    requires_mandatory_note,
    _norm_talimat_turu,
    VALID_TALIMAT_TURLERI,
)
from services.curtailment_major_reconciler import preview_single_interval_major_overlap
from utils.role_manager import filter_authorized_plants, is_plant_authorized
from views_isletme.components.talimat_edit_panel import render_talimat_edit_panel
from views_isletme.components.talimat_alert_banner import render_curtailment_alert_banner
from views_isletme.components.talimat_guide_panel import render_talimat_guide_panel

logger = logging.getLogger(__name__)

inject_corporate_css()

# ------------------------------------------------------------- Santral Listesi
SANTRAL_LISTESI = [
    "Balabanlı", "Bandırma", "Fuat", "Harmanlık", "Kartaldağı",
    "Koru", "Kıyıköy", "Mut", "Pelit", "Saros", "YAHES", "Aksu HES"
]

# ------------------------------------------------------------- Kullanıcı ve Santral Yetki İzolasyonu
logged_user = st.session_state.get('user', {})
user_role = logged_user.get('role', '')
user_plant_raw = logged_user.get('plant', 'Tümü')


def normalize_plant_name(raw: str) -> Optional[str]:
    """Kullanıcının profilindeki '2 - Bandirma WPP' gibi dizgileri temiz santral adına eşler."""
    if not raw or str(raw).strip().lower() in ("tümü", "tumu", "all", "none", "nan"):
        return None
    r_clean = str(raw).lower().replace("ı", "i").replace("ğ", "g").replace("ü", "u").replace("ş", "s").replace("ö", "o").replace("ç", "c")
    for s in SANTRAL_LISTESI:
        s_clean = s.lower().replace("ı", "i").replace("ğ", "g").replace("ü", "u").replace("ş", "s").replace("ö", "o").replace("ç", "c")
        if s_clean in r_clean or r_clean in s_clean:
            return s
    return None


def format_sure_insan(sure_saat: float) -> str:
    """Ondalıklı saati (örn: 0.9667 sa) '58 dk' veya '1:55 sa' şeklinde anlaşılır formata dönüştürür."""
    if pd.isna(sure_saat) or float(sure_saat) <= 0.0:
        return "0 dk"
    toplam_dakika = int(round(float(sure_saat) * 60.0))
    saat = toplam_dakika // 60
    dakika = toplam_dakika % 60
    if saat == 0:
        return f"{dakika} dk"
    elif dakika == 0:
        return f"{saat}:00 sa"
    else:
        return f"{saat}:{dakika:02d} sa"


assigned_plant = normalize_plant_name(user_plant_raw)
# Teknisyen veya sorumlu sahası belirli olan personel için santral seçimi kilitlidir;
# tüm yöneticiler (ALL_PLANTS_ROLES) tüm sahalar arasında geçiş yapabilir:
is_technician = (not has_all_plants_access(user_role, user_plant_raw) and assigned_plant is not None)

h_left, h_right = st.columns([7.2, 2.8])
with h_left:
    render_page_header(
        "Kısıntı & Derate Talimat Yönetimi",
        "Saha operasyonel talimat girişleri, santral bazlı yetkilendirme ve EPİAŞ / Raporlama senkronizasyonu",
        "⚡",
        border=False,
    )
with h_right:
    if is_technician:
        secili_santral = assigned_plant
        st.session_state["_val_santral"] = assigned_plant
        st.markdown(f"""
        <div style='background: #f0f9ff; border: 1.5px solid #0284c7; border-radius: 8px; padding: 8px 12px; margin-top: 6px; display: flex; align-items: center; justify-content: space-between; gap: 8px;'>
            <div style='display: flex; align-items: center; gap: 8px;'>
                <span style='font-size: 18px;'>🏭</span>
                <div>
                    <div style='font-size: 10px; font-weight: 700; color: #0284c7; text-transform: uppercase; letter-spacing: 0.4px;'>Yetkili Saha</div>
                    <div style='font-size: 14px; font-weight: 800; color: #0f172a;'>{assigned_plant}</div>
                </div>
            </div>
            <span style='background: #0284c7; color: white; padding: 3px 8px; border-radius: 5px; font-size: 10.5px; font-weight: 600;'>🔒 Kilitli</span>
        </div>
        """, unsafe_allow_html=True)
    else:
        # P0-6: Teknisyen olmayanlar için bile seçim kutusu yetkiye göre
        # filtrelenir; yetkisiz santral seçilemez ve düzenlenemez.
        _yetkili_santraller = filter_authorized_plants(SANTRAL_LISTESI, user_role, user_plant_raw)
        if not _yetkili_santraller:
            st.warning("⛔ Bu kullanıcı için yetkili santral bulunamadı. Talimat girişi yapılamaz; yöneticinizle görüşün.")
            st.stop()
        cur_sel = st.session_state.get("_val_santral", "Saros")
        if cur_sel not in _yetkili_santraller:
            cur_sel = _yetkili_santraller[0]
        def_s_idx = _yetkili_santraller.index(cur_sel)
        secili_santral = st.selectbox("🏭 İşlem Yapılacak Santral", _yetkili_santraller, index=def_s_idx, key="adm_santral_picker")
        st.session_state["_val_santral"] = secili_santral

st.markdown(
    "<div style='height:3px; background: linear-gradient(90deg, #F47B20, #007BC0); "
    "border-radius:2px; margin: 2px 0 12px 0;'></div>",
    unsafe_allow_html=True,
)

# ------------------------------------------------------------- Form State Sürüm Yönetimi (StreamlitAPIException Koruması)
if "_form_ver" not in st.session_state:
    st.session_state["_form_ver"] = 0

ver = st.session_state["_form_ver"]

bugun = datetime.date.today()
simdi_time = datetime.datetime.now().time().replace(minute=0, second=0, microsecond=0)
varsayilan_bitis_time = (datetime.datetime.combine(bugun, simdi_time) + datetime.timedelta(hours=1)).time().replace(minute=0, second=0, microsecond=0)

if "_val_tarih" not in st.session_state:
    st.session_state["_val_tarih"] = bugun
if "_val_tur" not in st.session_state:
    st.session_state["_val_tur"] = "YAT TALİMATI"
if "_val_b_saat" not in st.session_state:
    st.session_state["_val_b_saat"] = simdi_time
if "_val_e_saat" not in st.session_state:
    st.session_state["_val_e_saat"] = varsayilan_bitis_time
if "_val_possible" not in st.session_state:
    st.session_state["_val_possible"] = 0.0
if "_val_kgup" not in st.session_state:
    st.session_state["_val_kgup"] = 0.0
if "_val_osos" not in st.session_state:
    st.session_state["_val_osos"] = 0.0
if "_val_kayip" not in st.session_state:
    st.session_state["_val_kayip"] = 0.0
if "_val_sinir" not in st.session_state:
    st.session_state["_val_sinir"] = 0.0
if "_val_aciklama" not in st.session_state:
    st.session_state["_val_aciklama"] = ""
if "_val_ges_pos" not in st.session_state:
    st.session_state["_val_ges_pos"] = 0.0

# ------------------------------------------------------------- Mevcut Veriyi Oku ve Yetkiye Göre Filtrele
df_all = load_reconciled_curtailment_dataframe()

if is_technician:
    df_scope = df_all[df_all["sheet_name"] == secili_santral].copy() if not df_all.empty else df_all
else:
    df_scope = df_all[df_all["sheet_name"] == secili_santral].copy() if not df_all.empty else df_all

# Canlı Özet KPI Metrikleri (Brüt / Majör Düşüm / Net)
toplam_kayit = len(df_scope)
toplam_brut_mwh = float(df_scope["saatlik_kayip_mwh"].fillna(0).sum()) if "saatlik_kayip_mwh" in df_scope.columns else 0.0
toplam_dusum_mwh = float(df_scope["major_cakisma_dusum_mwh"].fillna(0).sum()) if "major_cakisma_dusum_mwh" in df_scope.columns else 0.0
toplam_net_mwh = float(df_scope["net_talimat_kayip_mwh"].fillna(0).sum()) if "net_talimat_kayip_mwh" in df_scope.columns else toplam_brut_mwh
toplam_sure_saat = float(df_scope["talimat_suresi_saat"].fillna(0).sum()) if "talimat_suresi_saat" in df_scope.columns else 0.0

k1, k2, k3, k4 = st.columns(4)
with k1:
    render_metric_card(
        "Kayıtlı Talimat",
        f"{toplam_kayit:,}",
        f"adet • {toplam_sure_saat:,.0f} sa",
        "blue",
        info_text="Seçili santral için sistemde kayıtlı toplam kısıntı/derate talimat satırı ve toplam süresi.",
    )
with k2:
    render_metric_card(
        "Net Talimat Kaybı",
        f"{toplam_net_mwh:,.1f}",
        f"MWh (Brüt: {toplam_brut_mwh:,.1f})",
        "red" if toplam_net_mwh > 0 else "green",
        info_text="Talimat saatlerinde zaten arızada/majörde olan türbinlerin payı düşüldükten sonra kalan net talimat kaybıdır.",
    )
with k3:
    render_metric_card(
        "Majör Çakışma Düşümü",
        f"-{toplam_dusum_mwh:,.1f}",
        "MWh (Mükerrer Önlenen)",
        "orange" if toplam_dusum_mwh > 0 else "green",
        info_text="Talimat anında zaten arızalı olan türbinlerin hem arıza hem YAT kaybına çift yazılmasını önlemek için düşülen miktardır.",
    )
with k4:
    render_metric_card("Aktif Santral", f"{secili_santral}", "Saha", "purple")

render_talimat_guide_panel()

st.markdown("<div style='margin-bottom: 12px;'></div>", unsafe_allow_html=True)

# Son işlem özeti (tek satır kompakt bilgi)
if not df_scope.empty:
    _son_kayit = df_scope.iloc[-1]
    st.caption(
        f"⚡ Son İşlem: **{_son_kayit.get('sheet_name')}** | "
        f"{_son_kayit.get('start_dt'):%d.%m %H:%M} → {_son_kayit.get('end_dt'):%H:%M} | "
        f"Tür: **{_son_kayit.get('talimat_turu')}** | "
        f"Kayıp: **{_son_kayit.get('saatlik_kayip_mwh', 0.0):.1f} MWh**"
    )

# ==============================================================================
# YATAY SEKME YAPISI (yalnızca aktif sekme çalışır — gizli sekme yükü sıfır).
# ==============================================================================
_talimat_tab_labels = [
    "➕ Yeni Talimat Ekle",
    "📋 Kayıtlı Talimatlar & Düzenle",
]
_auth_short_for_alerts = [assigned_plant] if is_technician else list(_yetkili_santraller)
render_curtailment_alert_banner(
    authorized_short_names=_auth_short_for_alerts,
    official_df=df_all,
    normalize_plant_fn=normalize_plant_name,
    is_technician=bool(is_technician),
    tab_new_label=_talimat_tab_labels[0],
)

from theme import render_horizontal_tabs as _talimat_htabs
_active_talimat_tab = _talimat_htabs(_talimat_tab_labels, key="talimat_active_tab")
st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

# ==============================================================================
# ➕ YENİ TALİMAT EKLEME PANELİ — TÜM HÜCRELER TEK SATIRDA (SINGLE ROW ENTRY)
# Sütunlar: Tarih | Talimat Tipi | Başlangıç Saati | Bitiş Saati | Talimat Süresi | Possible Power | KGÜP | OSOS Üretim | SAATLİK KAYIP | Açıklama
# ==============================================================================
if _active_talimat_tab == _talimat_tab_labels[0]:
    st.caption("Yeni operasyonel talimat kaydını buradan girin; kayıtlı talimatlar diğer sekmede listelenir ve düzenlenir.")
    yeni_sinir = float(st.session_state.get("_val_sinir", 0.0))

    st.markdown("""
    <style>
    /* Tek satır form etiketlerinin dikey hizasını sabitle ve satır kırılmasını önle */
    div[data-testid="column"] label p {
        white-space: nowrap !important;
        font-size: 12.5px !important;
        font-weight: 600 !important;
        line-height: 22px !important;
        margin: 0 !important;
    }
    div[data-testid="column"] label {
        min-height: 24px !important;
        max-height: 24px !important;
        margin-bottom: 4px !important;
        display: flex !important;
        align-items: center !important;
    }
    </style>
    <div style='margin-top: 6px;'></div>
    """, unsafe_allow_html=True)

    # --------------------------------------------------------------------------
    # FERAH 3 SATIRLI FORM (Teknisyen Veri Girişi Ergonomisi)
    # Satır 1 (Zaman & Tür): Tarih | Talimat Tipi | Başlangıç | Bitiş | Süre
    # Satır 2 (Enerji): Possible Power | KGÜP | Talimat Miktarı | OSOS | Kayıp
    # Satır 3 (Kayıt): Açıklama | Kaydet
    # --------------------------------------------------------------------------
    c_tar, c_tur, c_bsaat, c_esaat, c_sure = st.columns([1.1, 1.8, 0.95, 0.95, 0.9])

    with c_tar:
        yeni_tarih = st.date_input(
            "Tarih *",
            value=st.session_state.get("_val_tarih", bugun),
            format="DD.MM.YYYY",
            key=f"k_tarih_{ver}"
        )

    with c_tur:
        cur_tur = st.session_state.get("_val_tur", "YAT TALİMATI")
        def_t_idx = VALID_TALIMAT_TURLERI.index(cur_tur) if cur_tur in VALID_TALIMAT_TURLERI else 0
        yeni_tur = st.selectbox(
            "Talimat Tipi *",
            VALID_TALIMAT_TURLERI,
            index=def_t_idx,
            key=f"k_tur_{ver}"
        )

    with c_bsaat:
        yeni_b_saat = st.time_input(
            "Başlangıç *",
            value=st.session_state.get("_val_b_saat", simdi_time),
            step=60,
            key=f"k_bsaat_{ver}"
        )

    with c_esaat:
        yeni_e_saat = st.time_input(
            "Bitiş *",
            value=st.session_state.get("_val_e_saat", varsayilan_bitis_time),
            step=60,
            key=f"k_esaat_{ver}"
        )

    with c_sure:
        # Otomatik ve Anlık Süre Hesabı (HH:00 -> HH:59 uyarısız 1.00 saat sayılır)
        dt_start_temp = datetime.datetime.combine(yeni_tarih, yeni_b_saat)
        dt_end_temp = datetime.datetime.combine(yeni_tarih, yeni_e_saat)
        if dt_end_temp <= dt_start_temp:
            dt_end_temp += datetime.timedelta(days=1)
        raw_secs = max(0.0, (dt_end_temp - dt_start_temp).total_seconds())
        hesaplanan_sure = normalize_curtailment_duration_hours(dt_start_temp, dt_end_temp)
        sure_asim = raw_secs > (3600.0 + 1e-6)
        insan_sure_label = format_sure_insan(hesaplanan_sure)

        _sure_bg = "#fef2f2" if sure_asim else "#f1f5f9"
        _sure_border = "#ef4444" if sure_asim else "#cbd5e1"
        _sure_color = "#dc2626" if sure_asim else "#0284c7"
        st.markdown("<label style='font-size:12.5px; font-weight:600; color:#1e293b; line-height:22px; height:24px; margin-bottom:4px; display:flex; align-items:center; white-space:nowrap;'>Talimat Süresi (Maks. 1 sa)</label>", unsafe_allow_html=True)
        st.markdown(f"""
        <div style='background: {_sure_bg}; border: 1.5px solid {_sure_border}; border-radius: 8px; height: 38px; display: flex; align-items: center; justify-content: center; font-size: 13.5px; font-weight: 700; color: {_sure_color};' title='{hesaplanan_sure:.4f} saat'>
            {insan_sure_label}{' ⚠️' if sure_asim else ''}
        </div>
        """, unsafe_allow_html=True)

    # SKA seçildiğinde santralin varsayılan SKA tavanını otomatik doldur (değiştirilebilir!)
    t_norm = _norm_talimat_turu(yeni_tur)
    _is_ska = ("ska" in t_norm) or ("sistem kullanim" in t_norm)
    _is_et = ("enerji ticaret" in t_norm)
    _is_yat = ("yat" in t_norm)
    _is_sozlu = requires_mandatory_note(yeni_tur)
    _is_hybrid_plant = is_hybrid_curtailment_plant(secili_santral)

    _ska_sig = f"{secili_santral}__{yeni_tur}"
    if st.session_state.get("_last_talimat_type_sig") != _ska_sig:
        st.session_state["_last_talimat_type_sig"] = _ska_sig
        if _is_ska:
            _def_ska = get_default_ska_limit_mw(secili_santral)
            if _def_ska > 0:
                st.session_state["_val_sinir"] = float(_def_ska)
                st.session_state[f"k_talimat_{ver}"] = float(_def_ska)

    # Tek tıkla OSOS & SCADA Otomatik Getir satırı
    _af_c1, _af_c2 = st.columns([1.8, 3.8])
    with _af_c1:
        if st.button(
            "📥 OSOS & SCADA Otomatik Getir",
            key=f"btn_autofill_{ver}",
            disabled=sure_asim,
            help="EPİAŞ'tan fiili OSOS'u ve varsa SCADA arşivinden rüzgar potansiyelini (Possible Power) getirir.",
        ):
            with st.spinner("EPİAŞ & SCADA sorgulanıyor..."):
                _af = fetch_auto_fill_for_curtailment_window(secili_santral, dt_start_temp, dt_end_temp)
            st.session_state["_val_tarih"] = yeni_tarih
            st.session_state["_val_tur"] = yeni_tur
            st.session_state["_val_b_saat"] = yeni_b_saat
            st.session_state["_val_e_saat"] = yeni_e_saat
            if _af.get("osos_mwh") is not None:
                st.session_state["_val_osos"] = float(_af["osos_mwh"])
            if _af.get("scada_possible_mw") is not None:
                st.session_state["_val_possible"] = float(_af["scada_possible_mw"])
            if _af.get("ges_possible_mw") is not None:
                st.session_state["_val_ges_pos"] = float(_af["ges_possible_mw"])
            st.session_state["_last_autofill_note"] = str(_af.get("note") or "")
            st.session_state["_form_ver"] += 1
            st.rerun()
    with _af_c2:
        _af_note = st.session_state.get("_last_autofill_note", "")
        if _af_note:
            st.caption(f"ℹ️ {_af_note}")

    if _is_hybrid_plant:
        c_pos, c_ges, c_kgup, c_talimat, c_osos, c_kay = st.columns([1.0, 0.9, 0.95, 1.15, 0.95, 1.05])
    else:
        c_pos, c_kgup, c_talimat, c_osos, c_kay = st.columns([1.0, 1.0, 1.15, 1.0, 1.1])
        c_ges = None

    with c_pos:
        yeni_possible = st.number_input(
            "Possible Power (Brüt MW) *",
            min_value=0.0,
            value=float(st.session_state.get("_val_possible", 0.0)),
            step=0.5,
            format="%.2f",
            key=f"k_pos_{ver}",
            help="Rüzgar santralinin brüt potansiyeli (MW). Aktif majör/arıza duruşları sistem tarafından düşülerek P_eff hesaplanır.",
        )

    yeni_ges_possible = 0.0
    if c_ges is not None:
        with c_ges:
            yeni_ges_possible = st.number_input(
                "GES Potansiyel (MW)",
                min_value=0.0,
                value=float(st.session_state.get("_val_ges_pos", 0.0)),
                step=0.5,
                format="%.2f",
                key=f"k_ges_pos_{ver}",
                help="Hibrit Saros için opsiyonel: Gündüz GES kısıntısı varsa GES'in o saatteki potansiyelini (MW) girin; yoksa 0 bırakın.",
            )

    with c_kgup:
        _kgup_req_star = " *" if _is_yat else ""
        yeni_kgup = st.number_input(
            f"KGÜP (MW){_kgup_req_star}",
            min_value=0.0,
            value=float(st.session_state.get("_val_kgup", 0.0)),
            step=0.5,
            format="%.2f",
            key=f"k_kgup_{ver}",
            help="Gün Öncesi Üretim Planı. YAT Talimatı ve 'KGÜP'e Uy' modunda zorunludur; diğer set kısıntılarında opsiyoneldir.",
        )

    # Talimat türüne göre dinamik etiket ve yardım metni
    if _is_yat:
        talimat_label = "YAT Miktarı (MW) *"
        talimat_help = "TEİAŞ Yük Atma (YAT) talimatı düşüş miktarı (MW). Hedef = KGÜP − YAT."
    elif _is_ska:
        talimat_label = "SKA Set Sınırı (MW) *"
        talimat_help = "Sistem Kullanım Anlaşması (SKA) tavan gücü (MW). Santralin varsayılan SKA sınırı otomatik gelir, gerekirse değiştirebilirsiniz."
    elif _is_sozlu:
        talimat_label = "YTM Max Set (MW) *"
        talimat_help = "Bölge YTM tarafından telefonla verilen maksimum üretim sınırı (MW). Tam duruş ise 0 giriniz."
    elif is_set_limit_talimat(yeni_tur):
        talimat_label = "Max Set Değeri (MW) *"
        talimat_help = "Santralin çalışmasına izin verilen maksimum tavan güç sınırı (MW). Tam duruş ise 0 giriniz."
    elif "yal" in t_norm:
        talimat_label = "YAL Miktarı (MW) *"
        talimat_help = "TEİAŞ Yük Alma (YAL) talimatı artış miktarı (MW)."
    else:
        talimat_label = "Talimat Miktarı (MW) *"
        talimat_help = "Talimat / Kısıntı miktarı (MW)."

    kgup_uy_checked = False
    with c_talimat:
        if _is_et:
            kgup_uy_checked = st.checkbox(
                "KGÜP'e Uy (Set = KGÜP)",
                value=False,
                key=f"k_kgup_uy_{ver}",
                help="İşaretlenirse Max Set Değeri otomatik olarak KGÜP değerine eşitlenir.",
            )
        if kgup_uy_checked:
            yeni_talimat_miktari = float(yeni_kgup)
            st.number_input(
                talimat_label,
                min_value=0.0,
                value=float(yeni_kgup),
                step=0.5,
                format="%.2f",
                disabled=True,
                key=f"k_talimat_locked_{ver}",
                help="KGÜP'e Uy seçili olduğu için Max Set Değeri KGÜP'e kilitlendi.",
            )
        else:
            yeni_talimat_miktari = st.number_input(
                talimat_label,
                min_value=0.0,
                value=float(st.session_state.get("_val_sinir", 0.0)),
                step=0.5,
                format="%.2f",
                key=f"k_talimat_{ver}",
                help=talimat_help,
            )

    with c_osos:
        yeni_osos = st.number_input(
            "OSOS Üretim (MWh) *",
            min_value=0.0,
            value=float(st.session_state.get("_val_osos", 0.0)),
            step=0.5,
            format="%.2f",
            key=f"k_osos_{ver}",
            help="EPİAŞ Şeffaflık / sayaç fiili üretimi (MWh). Limit aşım kontrolü için kullanılır.",
        )

    with c_kay:
        # KİLİTLİ Kayıp Motoru: Manuel değiştirilemez!
        _loss_det = calculate_curtailment_loss_detailed(
            talimat_turu=yeni_tur,
            possible_mwh=yeni_possible,
            kgup_mwh=yeni_kgup,
            talimat_mw=yeni_talimat_miktari,
            osos_mwh=yeni_osos,
            sure_saat=hesaplanan_sure,
            ges_possible_mw=yeni_ges_possible,
        )
        oto_kayip = float(_loss_det["talimat_kayip_mwh"])
        fiili_kayip = float(_loss_det["fiili_kayip_mwh"])
        oto_kayip_label = str(_loss_det["label"])
        yeni_kayip = oto_kayip

        st.number_input(
            "🔒 Brüt Talimat Kaybı (MWh)",
            min_value=0.0,
            value=float(oto_kayip),
            step=0.5,
            format="%.2f",
            disabled=True,
            key=f"k_kayip_locked_{ver}",
            help=f"Arızalı türbinler düşülmeden formülle hesaplanan kilitli brüt kayıp: {oto_kayip_label} MWh | Fiili (OSOS): {fiili_kayip:.2f} MWh",
        )

    c_acik, c_btn = st.columns([4.5, 1.1])

    with c_acik:
        raw_acik_val = str(st.session_state.get("_val_aciklama", ""))
        if raw_acik_val.lower() in ("nan", "none"):
            raw_acik_val = ""
        _acik_lbl = "Açıklama / Telefon Kayıt Notu *" if _is_sozlu else "Açıklama (Opsiyonel)"
        _acik_ph = (
            "Zorunlu: Örn. Trakya YTM — 14:10 telefon görüşmesi, görüşülen kişi, verilen set..."
            if _is_sozlu
            else "Opsiyonel saha / TEİAŞ talimat notu..."
        )
        yeni_aciklama = st.text_input(
            _acik_lbl,
            value=raw_acik_val,
            placeholder=_acik_ph,
            key=f"k_acik_{ver}",
            help="Bölge YTM Sözlü Talimat için telefon kayıt notu zorunludur." if _is_sozlu else "Opsiyonel not.",
        )

    # Limit Aşım Uyarısı (tam saatte OSOS > Hedef × 1.02)
    if _loss_det.get("limit_asildi"):
        st.warning(
            f"⚠️ **Talimat Limiti Aşıldı (+{_loss_det['limit_asim_mwh']:.2f} MWh):** "
            f"Hedef sınır `{_loss_det['hedef_mw']:.2f} MW` iken gerçekleşen OSOS `{yeni_osos:.2f} MWh`. "
            f"Ana Kayıp (Hedef Bazlı): **`{oto_kayip:.2f} MWh`** | Fiili Kayıp (OSOS Bazlı): **`{fiili_kayip:.2f} MWh`**."
        )

    # Merkezi tutarlılık kalkanı: canlı çakışma + fiziksel tavan denetimi
    try:
        from services.curtailment_service import validate_curtailment_entry as _vce
        _live_errs, _live_warns = _vce(
            df_scope, secili_santral, dt_start_temp, dt_end_temp,
            kayip_mwh=yeni_kayip,
            possible_power_mwh=yeni_possible + yeni_ges_possible,
            osos_uretim_mwh=yeni_osos,
        )
    except Exception:
        _live_errs, _live_warns = [], []
    for _we in _live_errs:
        st.error(f"⛔ {_we}")
    for _ww in _live_warns:
        st.warning(f"⚠️ {_ww}")

    with c_btn:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        btn_ekle = st.button("💾 Kaydet", type="primary", width="stretch", disabled=(sure_asim or bool(_live_errs)), key=f"btn_kaydet_direkt_{ver}")

    if sure_asim:
        st.error(f"⛔ Talimat süresi en fazla **1 saat (60 dk)** olabilir (seçili süre: **{insan_sure_label}**). 1 saati aşan talimatları saatlik dilimler halinde giriniz.")

    # Canlı Majör Duruş Çakışma Kontrolü (Operatöre Anlık Şeffaflık)
    _ov_prev = preview_single_interval_major_overlap(
        santral_adi=secili_santral,
        start_dt=dt_start_temp,
        end_dt=dt_end_temp,
        talimat_turu=yeni_tur,
        possible_mwh=yeni_possible + yeni_ges_possible,
        kgup_mwh=yeni_kgup,
        talimat_mwh=yeni_talimat_miktari,
        osos_mwh=yeni_osos,
        sure_saat=hesaplanan_sure,
        brut_kayip_mwh=yeni_kayip,
    )
    if _ov_prev["aktif_turbin_sayisi"] > 0:
        st.warning(
            f"⚠️ **Aktif Majör Duruş Çakışması ({_ov_prev['aktif_turbin_sayisi']} türbin: {_ov_prev['aktif_turbinler']})** — "
            f"Yöntem: **{_ov_prev['yontem']}** | "
            f"Emre Amade Possible: **{_ov_prev['emre_amade_possible_mw']:.2f} MW** | "
            f"Brüt Kayıp: **{yeni_kayip:.2f} MWh** − Arıza/Majör Düşümü: **{_ov_prev['major_cakisma_dusum_mwh']:.2f} MWh** "
            f"→ **Gerçek Net Kayıp: {_ov_prev['net_talimat_kayip_mwh']:.2f} MWh** "
            f"*(Ham brüt giriş korunur, mükerrerlik raporlamada otomatik düşülür.)*"
        )
    else:
        st.caption(
            f"🔒 **Kilitli Formül Hesabı (Brüt):** Hedef Kaybı **`{oto_kayip:.2f} MWh`** · "
            f"Fiili Kayıp (OSOS): **`{fiili_kayip:.2f} MWh`** | Seçili aralıkta çakışan aktif majör duruş yok."
        )

    # Aksiyon: Kaydet ve Tabloya Ekle
    if btn_ekle:
        # 1. Doğrulama Kuralları Kontrolü
        val_errors = []
        if not yeni_tarih:
            val_errors.append("Tarih seçimi zorunludur.")
        if not yeni_tur:
            val_errors.append("Talimat Tipi seçimi zorunludur.")
        if yeni_b_saat == yeni_e_saat:
            val_errors.append("Başlangıç saati ile Bitiş saati aynı olamaz.")
        if hesaplanan_sure <= 0:
            val_errors.append("Talimat süresi 0'dan büyük olmalıdır.")
        if sure_asim:
            val_errors.append("Talimat süresi en fazla 1 saat (60 dk) olabilir. Lütfen saatlik dilimler halinde giriniz.")
        if (_is_yat or kgup_uy_checked) and yeni_kgup <= 0:
            val_errors.append("YAT Talimatı ve 'KGÜP'e Uy' modunda KGÜP 0'dan büyük olmalıdır.")
        if (yeni_possible + yeni_ges_possible) <= 0:
            val_errors.append("Possible Power (Teorik Potansiyel) 0'dan büyük olmalıdır.")
        if _is_sozlu and not str(yeni_aciklama or "").strip():
            val_errors.append("Bölge YTM Sözlü Talimat için Açıklama / Telefon Kayıt Notu zorunludur.")
        if yeni_talimat_miktari < 0:
            val_errors.append("Talimat miktarı negatif olamaz.")
        if yeni_osos < 0:
            val_errors.append("OSOS Üretim değeri negatif olamaz.")

        if val_errors:
            for err in val_errors:
                st.error(f"❌ {err}")
        else:
            s_dt_save = datetime.datetime.combine(yeni_tarih, yeni_b_saat)
            e_dt_save = datetime.datetime.combine(yeni_tarih, yeni_e_saat)
            if e_dt_save <= s_dt_save:
                e_dt_save += datetime.timedelta(days=1)

            kullanici_adi = st.session_state.get("username", "Saha Operatörü")
            _acik_save = str(yeni_aciklama or "").strip()
            if kgup_uy_checked and "kgüp" not in _acik_save.lower():
                _acik_save = f"[KGÜP'e Uy] {_acik_save}".strip()
            with st.spinner(f"Talimat {secili_santral} santraline işleniyor..."):
                ok, msg = add_curtailment_entry(
                    santral_adi=secili_santral,
                    start_dt=s_dt_save,
                    end_dt=e_dt_save,
                    talimat_turu=yeni_tur,
                    kayip_mwh=yeni_kayip,
                    kgup_mwh=yeni_kgup,
                    talimat_mwh=yeni_talimat_miktari,
                    possible_power_mwh=yeni_possible,
                    osos_uretim_mwh=yeni_osos,
                    aciklama=_acik_save,
                    ekleyen_kullanici=kullanici_adi,
                    enforce_formula_lock=True,
                    ges_possible_mw=yeni_ges_possible,
                )
            if ok:
                st.success(f"✅ {msg}")
                # Formu bir sonraki saat için hazırla
                st.session_state["_val_b_saat"] = yeni_e_saat
                st.session_state["_val_e_saat"] = (e_dt_save + datetime.timedelta(hours=1)).time()
                st.session_state["_val_sinir"] = yeni_talimat_miktari
                st.session_state["_val_aciklama"] = ""
                st.session_state["_val_ges_pos"] = 0.0
                st.session_state.pop("_last_autofill_note", None)
                st.session_state["_form_ver"] += 1
                st.rerun()
            else:
                st.error(f"❌ {msg}")

elif _active_talimat_tab == _talimat_tab_labels[1]:
    # ==============================================================================
    # 📋 SİSTEMDE KAYITLI TALİMATLAR TABLOSU + TABLO ÜZERİNDEN DÜZENLEME
    # Sıralama: Tarih | Talimat Tipi | Başlangıç Saati | Bitiş Saati | Talimat Süresi | Possible Power | KGÜP | OSOS Üretim | SAATLİK KAYIP | Açıklama
    # ==============================================================================
    render_section_header(f"📑 {secili_santral} — Sistemde Kayıtlı Talimatlar")

    if df_scope.empty:
        st.info(f"{secili_santral} santraline ait henüz bir talimat kaydı bulunmuyor. Yukarıdaki satırdan yeni talimat ekleyebilirsiniz.")
    else:
        # Filtre Alanı
        _scope_start_all = pd.to_datetime(df_scope["start_dt"], errors="coerce").dropna()
        if not _scope_start_all.empty:
            min_d = _scope_start_all.min().date()
            max_d = _scope_start_all.max().date()
        else:
            min_d = max_d = datetime.date.today()
        f_col1, f_col2, f_col3 = st.columns([4.0, 4.0, 4.0])
        with f_col1:
            sec_tarih = st.date_input("📅 Tarih Aralığı", value=(min_d, max_d), min_value=min_d, max_value=max_d, format="DD.MM.YYYY", key=f"table_filt_tarih_{secili_santral}")
        with f_col2:
            mevcut_turler = ["Tümü"] + sorted([t for t in df_scope["talimat_turu"].dropna().unique().tolist() if str(t).strip()])
            sec_tur = st.selectbox("Talimat Türü Filtresi", mevcut_turler, index=0, key="table_filt_tur")
        with f_col3:
            st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
            sadece_fiili = st.checkbox("Sadece Fiili Kısıntıları Göster (Talimat Yok hariç)", value=False, key="table_filt_fiili")

        # Tarih aralığı normalizasyonu (tek gün seçimi dahil; d2 dahil)
        try:
            if isinstance(sec_tarih, (tuple, list)):
                _td = [d for d in sec_tarih if d is not None]
                if len(_td) >= 2:
                    d1, d2 = _td[0], _td[1]
                elif len(_td) == 1:
                    d1 = d2 = _td[0]
                else:
                    d1, d2 = min_d, max_d
            elif isinstance(sec_tarih, datetime.date):
                d1 = d2 = sec_tarih
            else:
                d1, d2 = min_d, max_d
        except Exception:
            d1, d2 = min_d, max_d
        if d1 > d2:
            d1, d2 = d2, d1

        df_f = df_scope.copy()
        _f_start = pd.to_datetime(df_f["start_dt"], errors="coerce")
        df_f = df_f[_f_start.notna() & (_f_start >= pd.Timestamp(d1)) & (_f_start < pd.Timestamp(d2) + pd.Timedelta(days=1))]
        if sec_tur != "Tümü" and "talimat_turu" in df_f.columns:
            df_f = df_f[df_f["talimat_turu"] == sec_tur]
        if sadece_fiili and "talimat_turu" in df_f.columns:
            df_f = df_f[df_f["talimat_turu"].astype(str).str.lower() != "talimat yok"]

        st.caption(f"{secili_santral} için toplam **{len(df_f):,}** kayıt listeleniyor.")

        if df_f.empty:
            st.info("Seçili filtrelerde talimat kaydı bulunamadı.")
        else:
            # Merkezi denetim bandı: çakışma + fiziksel tutarlılık (temizse yer kaplamaz)
            try:
                from services.curtailment_service import audit_curtailment_dataframe as _audit_df
                _audit_res = _audit_df(df_f)
            except Exception:
                _audit_res = None
            if _audit_res is not None and not _audit_res.empty:
                _a_cak = int((_audit_res["issue_type"] == "zaman_cakismasi").sum())
                _a_dgr = int((~_audit_res["issue_type"].isin(["zaman_cakismasi"])).sum())
                st.warning(
                    f"⚠️ **Tutarsız / Çakışan Kayıt Tespit Edildi:** "
                    f"{int(_audit_res['index'].nunique())} kayıtta toplam {_a_cak} çakışma, "
                    f"{_a_dgr} fiziksel tutarlılık bulgusu var. Detay için listeyi açın."
                )
                with st.expander(f"⚠️ Tutarsız / Çakışan Kayıtlar ({len(_audit_res)} bulgu)"):
                    _show_audit = _audit_res.copy()
                    try:
                        _show_audit["start_dt"] = pd.to_datetime(_show_audit["start_dt"], errors="coerce").dt.strftime("%d.%m.%Y %H:%M")
                        _show_audit["end_dt"] = pd.to_datetime(_show_audit["end_dt"], errors="coerce").dt.strftime("%d.%m.%Y %H:%M")
                    except Exception:
                        pass
                    st.dataframe(_show_audit, width="stretch", hide_index=True)

            # Vektörel Tablo Hazırlığı (Satır bazlı .apply(axis=1) olmadan)
            def _fmt_num_col(series: pd.Series) -> list[str]:
                vals = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)
                return [f"{v:.2f}" if np.isfinite(v) else "-" for v in vals]

            # Talimat Miktarı: ilk dolu sütunu vektörel al (yat -> enerji_ticaret -> yal)
            _tal_cols = [c for c in ("yat_talimati_mwh", "enerji_ticaret_curtailment_mwh", "yal_talimati_mwh") if c in df_f.columns]
            if _tal_cols:
                _tal_first = df_f[_tal_cols].apply(pd.to_numeric, errors="coerce").bfill(axis=1).iloc[:, 0]
                _tal_formatted = _fmt_num_col(_tal_first)
            else:
                _tal_formatted = ["-"] * len(df_f)

            # SAATLİK KAYIP Hücre Formatı (Vektörel)
            _tur_upper = df_f["talimat_turu"].fillna("").astype(str).str.upper().to_numpy()
            _kayip_num = pd.to_numeric(df_f["saatlik_kayip_mwh"], errors="coerce").to_numpy(dtype=float)
            _kayip_formatted = [
                "YAL Talimatı Uygulanmıştır"
                if "YAL" in t_u
                else ("Üretim Kaybı Yoktur" if (not np.isfinite(kv) or kv <= 0.0) else f"{kv:.2f}")
                for t_u, kv in zip(_tur_upper, _kayip_num)
            ]

            _start_dt_s = pd.to_datetime(df_f["start_dt"], errors="coerce")
            _end_dt_s = pd.to_datetime(df_f["end_dt"], errors="coerce")
            _sure_vals = pd.to_numeric(df_f["talimat_suresi_saat"], errors="coerce").to_numpy(dtype=float)
            _sure_formatted = [format_sure_insan(v) if np.isfinite(v) else "-" for v in _sure_vals]

            table_data = {"_Orig_Index": df_f.index.to_numpy()}
            if not is_technician:
                table_data["Santral"] = df_f["sheet_name"].to_numpy()

            table_data["Tarih"] = _start_dt_s.dt.strftime("%d.%m.%Y").to_numpy()
            table_data["Talimat Tipi"] = df_f["talimat_turu"].to_numpy()
            table_data["Başlangıç Saati"] = _start_dt_s.dt.strftime("%H:%M").to_numpy()
            table_data["Bitiş Saati"] = _end_dt_s.dt.strftime("%H:%M").to_numpy()
            table_data["Talimat Süresi"] = _sure_formatted
            table_data["Possible Power"] = _fmt_num_col(df_f["possible_power_mwh"])
            table_data["KGÜP"] = _fmt_num_col(df_f["kgup_mwh"])
            table_data["Talimat Miktarı"] = _tal_formatted
            table_data["OSOS Üretim"] = _fmt_num_col(df_f["osos_uretim_mwh"])
            table_data["Brüt Kayıp (MWh)"] = _kayip_formatted
            if "major_cakisma_dusum_mwh" in df_f.columns and "net_talimat_kayip_mwh" in df_f.columns:
                _dusum_vals = pd.to_numeric(df_f["major_cakisma_dusum_mwh"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
                _net_vals = pd.to_numeric(df_f["net_talimat_kayip_mwh"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
                table_data["Arıza/Majör Düşümü (MWh)"] = [f"-{v:.2f}" if v > 0 else "-" for v in _dusum_vals]
                table_data["Gerçek Net Kayıp (MWh)"] = [
                    "YAL Talimatı Uygulanmıştır"
                    if "YAL" in t_u
                    else ("Üretim Kaybı Yoktur" if (not np.isfinite(nv) or nv <= 0.0) else f"{nv:.2f}")
                    for t_u, nv in zip(_tur_upper, _net_vals)
                ]
                _m_turbs = df_f["major_aktif_turbinler"].fillna("").astype(str).to_numpy()
                _m_yontem = df_f["major_hesap_yontemi"].fillna("").astype(str).to_numpy()
                table_data["Çakışan Arızalı Türbinler"] = [
                    f"{tb} ({yn})" if tb else "-"
                    for tb, yn in zip(_m_turbs, _m_yontem)
                ]
            if "limit_asildi" in df_f.columns:
                _la_flags = df_f["limit_asildi"].fillna(False).astype(bool).to_numpy()
                table_data["Limit Durumu"] = ["⚠️ Aşıldı" if fl else "✅ Uygun" for fl in _la_flags]
            table_data["Açıklama"] = df_f["uyari"].fillna("").astype(str).replace({"None": "", "none": "", "nan": "", "NaN": ""}).to_numpy()
            table_data["_sort_dt"] = _start_dt_s.to_numpy()

            df_table = pd.DataFrame(table_data)

            # En yeni kayıt en üstte (kronolojik sıralama)
            df_table = df_table.sort_values(by="_sort_dt", ascending=False).drop(columns=["_sort_dt"]).reset_index(drop=True)
            df_export = df_table.drop(columns=["_Orig_Index"])

            st.caption(
                "ℹ️ **Tablo Okuma Rehberi:** **Brüt Kayıp** *(tüm santral hesabı)* − **Arıza/Majör Düşümü** "
                "*(o saatte zaten arızalı olan türbinlerin payı)* = **Gerçek Net Kayıp** *(raporlamada esas alınan net talimat kaybı)*."
            )
            _col_help = {
                "Brüt Kayıp (MWh)": st.column_config.Column(
                    help="Arızadaki türbinler düşülmeden, girilen Possible Power üzerinden formülle hesaplanan ham talimat kaybı."
                ),
                "Arıza/Majör Düşümü (MWh)": st.column_config.Column(
                    help="Talimat saatinde zaten arızada/majörde olduğu için üretmeyecek türbinlerin payı (çift sayımı önlemek için düşülür)."
                ),
                "Gerçek Net Kayıp (MWh)": st.column_config.Column(
                    help="Esas alınacak gerçek talimat kaybı = Brüt Kayıp − Arıza/Majör Düşümü."
                ),
                "Çakışan Arızalı Türbinler": st.column_config.Column(
                    help="Talimat saatinde aktif majör hasar veya arıza nedeniyle zaten duruk olan türbinler."
                ),
                "Limit Durumu": st.column_config.Column(
                    help="Tam saatlik kayıtlarda fiili OSOS üretiminin talimat hedef sınırını aşıp aşmadığını gösterir."
                ),
            }
            _tbl_key = f"talimat_list_table_{secili_santral}"
            st.dataframe(
                df_export,
                width="stretch",
                height=450,
                column_config=_col_help,
                on_select="rerun",
                selection_mode="single-row",
                key=_tbl_key,
            )
            _sec_state = st.session_state.get(_tbl_key, {}) or {}
            _sec_rows = ((_sec_state.get("selection") or {}).get("rows")) or []
            _sec_orig_idx = None
            if _sec_rows:
                try:
                    _sec_orig_idx = int(df_table.iloc[int(_sec_rows[0])]["_Orig_Index"])
                except Exception:
                    _sec_orig_idx = None

            # Dışa Aktarma Butonları (Lazy Excel — sayfa açılışında openpyxl çalışmaz!)
            c_down_csv, c_down_xl, c_space = st.columns([2.0, 2.2, 3.8])
            with c_down_csv:
                csv_bytes = df_export.to_csv(index=False).encode('utf-8-sig')
                st.download_button(
                    label="📥 Tabloyu CSV İndir",
                    data=csv_bytes,
                    file_name=f"talimatlar_{secili_santral}_{datetime.date.today()}.csv",
                    mime="text/csv",
                    width="stretch"
                )
            with c_down_xl:
                _xl_sig = (
                    secili_santral,
                    sec_tur,
                    bool(sadece_fiili),
                    (d1, d2),
                    int(len(df_export)),
                    str(df_export["Tarih"].iloc[0]) if not df_export.empty else "",
                    dataframe_content_hash(df_export),
                )
                _xl_ready = st.session_state.get("_talimat_xl_cache")
                if _xl_ready is not None and _xl_ready[0] == _xl_sig:
                    st.download_button(
                        label="📥 Excel Dosyasını İndir (.xlsx)",
                        data=_xl_ready[1],
                        file_name=f"talimatlar_{secili_santral}_{datetime.date.today()}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        width="stretch",
                        key="btn_dl_talimat_xl_ready",
                    )
                else:
                    if st.button("📊 Excel Dosyasını Hazırla (.xlsx)", width="stretch", key="btn_prep_talimat_xl"):
                        xl_buf = io.BytesIO()
                        with pd.ExcelWriter(xl_buf, engine='openpyxl') as writer:
                            df_export.to_excel(writer, index=False, sheet_name=secili_santral[:31])
                        st.session_state["_talimat_xl_cache"] = (_xl_sig, xl_buf.getvalue())
                        st.rerun()

            # Tablodan Seçerek Düzenleme (modüler bileşen; ekle/kopyala/sil akışlarına dokunmaz)
            st.markdown("<div style='margin-top: 15px;'></div>", unsafe_allow_html=True)
            _ok_msg = st.session_state.pop("_talimat_edit_ok_msg", None)
            if _ok_msg:
                st.success(f"✅ {_ok_msg}")
            _ok_warns = st.session_state.pop("_talimat_edit_warn_msgs", None) or []
            for _ow in _ok_warns:
                st.warning(f"⚠️ {_ow}")
            _duzenleyen = st.session_state.get("username") or logged_user.get("username") or "Saha Operatörü"
            if _sec_orig_idx is None:
                st.caption("👆 Düzenlemek için yukarıdaki tablodan bir satır seçin.")
            else:
                st.markdown("#### ✏️ Seçili Talimat Kaydını Düzenle")
                render_talimat_edit_panel(
                    df_table, df_scope, secili_santral, _duzenleyen,
                    preselected_idx=_sec_orig_idx, use_expander=False,
                )

            # Satır Seçerek Kopyalama ve Silme Panelleri
            st.markdown("<div style='margin-top: 15px;'></div>", unsafe_allow_html=True)
            c_pan_dup, c_pan_del = st.columns(2)

            with c_pan_dup:
                with st.expander(f"📋 {secili_santral} İçin Seçili Talimatı Sonraki Saate Kopyala (+1 Saat)"):
                    secim_ops = []
                    # P0-12: sabit ilk-30 dilimi kaldırıldı; aktif filtredeki TÜM kayıtlar
                    # (df_table zaten en-yeni-üstte sıralı) seçilebilir.
                    for i, r in df_table.iterrows():
                        _k_ozet = r.get("Gerçek Net Kayıp (MWh)", r.get("Brüt Kayıp (MWh)", "-"))
                        secim_ops.append((int(r["_Orig_Index"]), f"{r['Tarih']} {r['Başlangıç Saati']}-{r['Bitiş Saati']} | {r['Talimat Tipi']} | Net Kayıp: {_k_ozet}"))

                    if secim_ops:
                        secili_tup = st.selectbox(
                            "Kopyalanacak Talimatı Seçin:",
                            secim_ops,
                            format_func=lambda x: x[1],
                            key="sel_clone_row_scoped"
                        )
                        if st.button("🚀 Bu Talimatı Sonraki Saate Kopyala", type="secondary", width="stretch", key="btn_clone_selected_scoped"):
                            secili_orig_idx = secili_tup[0]
                            with st.spinner("Seçili talimat ertesi saate kopyalanıyor..."):
                                ok_c, msg_c = duplicate_curtailment_entry(secili_orig_idx)
                            if ok_c:
                                st.success(f"✅ {msg_c}")
                                st.rerun()
                            else:
                                st.error(f"❌ {msg_c}")

            with c_pan_del:
                with st.expander("🗑️ Hatalı Kaydı Sil"):
                    if not df_scope.empty:
                        # P0-12: sabit son-20 dilimi kaldırıldı; filtredeki TÜM kayıtlar
                        # en-yeni-üstte sıralı şekilde seçilebilir.
                        _silme_df = (
                            df_scope.sort_values(by="start_dt", ascending=False)
                            if "start_dt" in df_scope.columns
                            else df_scope
                        )
                        silme_ops = []
                        for idx_orig in _silme_df.index:
                            r_sil_candidate = df_scope.loc[idx_orig]
                            silme_ops.append((int(idx_orig), f"No: {idx_orig} | {r_sil_candidate['start_dt']:%d.%m %H:%M} | {r_sil_candidate['talimat_turu']}"))

                        sec_del = st.selectbox("Silinecek Talimatı Seçin:", silme_ops, format_func=lambda x: x[1], key="sel_del_row")
                        if st.button("🚨 Seçili Kaydı Kalıcı Olarak Sil", type="primary", key="btn_sil_direkt_scoped"):
                            del_orig_idx = sec_del[0]
                            ok_d, msg_d = delete_curtailment_entry(del_orig_idx)
                            if ok_d:
                                st.success(f"✅ {msg_d}")
                                st.rerun()
                            else:
                                st.error(f"❌ {msg_d}")
