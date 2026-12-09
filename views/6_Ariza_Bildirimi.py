import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import plotly.express as px
import logging
from datetime import datetime
import datetime as dt_module

logger = logging.getLogger(__name__)
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from theme import inject_corporate_css
from data_processor import resolve_scada_schema
from config.plant_registry import get_default_plant_id
from services.anomaly_detection_service import evaluate_consolidated_anomalies
from services.fault.notification import dispatch_anomaly_notification
from utils.action_tracker import load_actions
from navigation.sidebar import render_page_header_with_plant
try:
    from config.constants import (
        YAW_THRESHOLD_DEG_DEFAULT,
        PITCH_THRESHOLD_DEG_DEFAULT,
        AVAIL_THRESHOLD_PCT_DEFAULT,
        PC_THRESHOLD_PCT_DEFAULT,
    )
except Exception:
    YAW_THRESHOLD_DEG_DEFAULT = 5.0
    PITCH_THRESHOLD_DEG_DEFAULT = 2.5
    AVAIL_THRESHOLD_PCT_DEFAULT = 95.0
    PC_THRESHOLD_PCT_DEFAULT = 10.0

inject_corporate_css()

# Aktif seçili santral
active_plant = st.session_state.get('selected_plant') or get_default_plant_id()

# Anomali tespit zaman damgası kalıcı oturum kaydı
if '_anom_detection_timestamps' not in st.session_state:
    st.session_state['_anom_detection_timestamps'] = {}

# Mevcut açık aksiyonların oluşturulma tarihlerini zaman damgası önbelleğine bağla
try:
    _pre_acts = load_actions()
    for _pa in _pre_acts:
        if _pa.get('plant') == active_plant:
            for _t in _pa.get('turbines', []):
                _k = f"{active_plant}_{_t}_{_pa.get('anomaly_type')}"
                if _k not in st.session_state['_anom_detection_timestamps']:
                    st.session_state['_anom_detection_timestamps'][_k] = _pa.get('created_at', '')
except Exception as e:
    logger.warning("Açık aksiyon zaman damgaları yüklenemedi, boş başlatılıyor: %s", e)
    _pre_acts = []

def get_anomaly_timestamp(plant, turbine, category):
    """Türbin ve anomali kategorisi için anomali tespit anı zaman damgasını döndürür."""
    k = f"{plant}_{turbine}_{category}"
    if k not in st.session_state['_anom_detection_timestamps']:
        st.session_state['_anom_detection_timestamps'][k] = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
    return st.session_state['_anom_detection_timestamps'][k]

render_page_header_with_plant("Anomali Tespiti ve Bildirimi", f"Aktif Saha: {active_plant} — Çok Kriterli Türbin Anomali Tespiti ve Otomatik E-Posta Bildirim Yönetimi", "⚠️")

if 'df_scada' not in st.session_state or st.session_state['df_scada'] is None or st.session_state['df_scada'].empty:
    try:
        from services.plant_data_service import load_scada_for_plant, load_event_for_plant
        _df_s, _df_rec = load_scada_for_plant(active_plant)
        if _df_s is not None and not _df_s.empty:
            st.session_state['df_scada'] = _df_s
            st.session_state['_loaded_plant'] = active_plant
            if _df_rec is not None:
                st.session_state['df_scada_recent'] = _df_rec
        _df_e = load_event_for_plant(active_plant)
        if _df_e is not None and not _df_e.empty:
            st.session_state['df_event'] = _df_e
    except Exception as e:
        logger.warning("SCADA/Event parquet yüklenemedi (%s): %s", active_plant, e)
        st.session_state.pop('df_scada', None)
        st.session_state.pop('df_event', None)

if 'df_scada' not in st.session_state or st.session_state['df_scada'] is None or st.session_state['df_scada'].empty:
    st.warning(f"⚠️ '{active_plant}' sahası için SCADA verisi bulunamadı. Lütfen önce Veri Yükleme sayfasından veri yükleyiniz.")
    st.stop()


df_scada = st.session_state['df_scada']

# Merkezi deterministik şema çözümleyici ile sütun tespiti
schema = resolve_scada_schema(df_scada)
if not schema.wind_col or not schema.power_col:
    st.error("SCADA verisinde Rüzgar Hızı veya Aktif Güç sütunu tespit edilemedi.")
    st.stop()

wind_col = schema.wind_col
power_col = schema.power_col
time_col = schema.time_col or df_scada.columns[0]
if not pd.api.types.is_datetime64_any_dtype(df_scada[time_col]):
    df_scada[time_col] = pd.to_datetime(df_scada[time_col], errors='coerce')

min_date = df_scada[time_col].min().date()
max_date = df_scada[time_col].max().date()
default_ab_dates = st.session_state.get('global_date_picker', (min_date, max_date))
all_turbines = sorted(df_scada['Turbine'].dropna().unique().tolist()) if 'Turbine' in df_scada.columns else []

# Global Master Mapping & Model Grupları
_mapping = st.session_state.get('pc_mapping', {})
_curves = st.session_state.get('pc_curves', {})
model_turb_map = {}
if _mapping:
    for t_n, m_n in _mapping.items():
        if not str(t_n).strip().isdigit():
            model_turb_map.setdefault(m_n, []).append(t_n)
# Pitch sekmesine guc egrisi sapmasi bu ekranda hesaplanmaz; bos harita
# bilerek gecilir (tab_pitch kaybi 0 gosterir ve bunu acikca yazar).
turb_dev_map = {}

# Kullanıcılar dosyasından ilgili sahadaki yönetici ve teknisyenleri çek
from utils.recipient_helper import load_notification_recipients
_rec_data = load_notification_recipients(active_plant)
plant_recipients = _rec_data["plant_recipients"]
cc_recipients = _rec_data["cc_recipients"]
all_user_options = _rec_data["all_user_options"]
default_selected_to = _rec_data["default_selected_to"]
default_selected_cc = _rec_data["default_selected_cc"]

logged_user = st.session_state.get('user', {})
current_user_name = logged_user.get('name') or st.session_state.get('username') or 'Sistem Kullanıcısı'
try:
    from config.settings import settings as _vs
    _vdef = _vs.default_sender_email
    from config.company import brand_text as _vbt
    _vbrand = _vbt()
except Exception:
    _vdef, _vbrand = 'scada.alerts@borusanenbw.com.tr', 'Portal'
current_user_email = logged_user.get('email') or _vdef
current_user_role = logged_user.get('role', 'Operasyon Yetkilisi')

sender_options = [
    f"{current_user_name} ({current_user_role}) — {current_user_email}",
    f"{_vbrand} SCADA İzleme Merkezi — {_vdef}",
]

def dispatch_outlook_mail(recipients, cc_list, subject, html_content, img_attachment_path=None, extra_attachment_paths=None, auto_send=True, action_metadata=None):
    """
    Sunucu modunda otomatik e-posta gönderimi devre dışıdır; varsa aksiyon kaydını services.fault.notification üzerinden oluşturur.
    """
    turb_id = (action_metadata or {}).get('turbine', 'Genel')
    return dispatch_anomaly_notification(
        plant_name=active_plant,
        turbine_id=turb_id,
        subject=subject,
        html_body=html_content,
        to_emails=recipients,
        cc_emails=cc_list,
        action_metadata=action_metadata,
    )

# =========================================================================
# ANA SEKMELER (KURUMSAL YATAY BUTONLAR)
# =========================================================================
from theme import render_horizontal_tabs

anom_tab_options = [
    "🌐 Genel Konsolide Bakış (Tüm Anomaliler)",
    "📈 Power Curve Anomalileri", 
    "🎯 Yaw Offset Hatası Anomalileri", 
    "📐 Pitch Dinamikleri Anomalileri", 
    "⏱️ Utility Availability Anomalileri",
    "📝 Manuel Arıza & Warning Bildirimi (Türbin Üreticisi)"
]

active_anom_tab = render_horizontal_tabs(
    anom_tab_options,
    key="anom_persisted_tab",
    default_tab=st.session_state.get('anom_active_tab_nav', anom_tab_options[0])
)
st.session_state['anom_active_tab_nav'] = active_anom_tab
st.markdown("<div style='margin-bottom: 16px;'></div>", unsafe_allow_html=True)

# =========================================================================
# KONSOLİDE ANOMALİ TARAMA VE ZAMAN DAMGASI MOTORU
# =========================================================================
def build_consolidated_anomalies(df_scada, time_col, wind_col, power_col, active_plant, all_turbines):
    """Tüm 4 anomali kategorisini ve kayıtlı manuel anomalileri anomaly_detection_service üzerinden analiz eder."""
    default_d = st.session_state.get('global_date_picker', (min_date, max_date))
    start_d, end_d = (default_d[0], default_d[1]) if isinstance(default_d, (tuple, list)) and len(default_d) == 2 else (None, None)
    return evaluate_consolidated_anomalies(
        df_scada=df_scada,
        time_col=time_col,
        wind_col=wind_col,
        power_col=power_col,
        active_plant=active_plant,
        all_turbines=all_turbines,
        start_date=start_d,
        end_date=end_d,
        use_curtailment_filter=st.session_state.get('use_curtailment_filter', True),
        deleted_points=st.session_state.get('deleted_points', set()),
        pc_mapping=st.session_state.get('pc_mapping', {}),
        pc_curves=st.session_state.get('pc_curves', {}),
        plant_meta=st.session_state.get('turbine_metadata', {}).get(active_plant, {}),
        pc_threshold_pct=st.session_state.get('pc_threshold_pct', PC_THRESHOLD_PCT_DEFAULT),
        use_air_density=st.session_state.get('use_air_density_correction', True),
        yaw_threshold_deg=st.session_state.get('yaw_threshold_deg', YAW_THRESHOLD_DEG_DEFAULT),
        pitch_threshold_deg=st.session_state.get('pitch_threshold_deg', PITCH_THRESHOLD_DEG_DEFAULT),
        avail_threshold_pct=st.session_state.get('avail_threshold_pct', AVAIL_THRESHOLD_PCT_DEFAULT),
        existing_timestamps=st.session_state.get('_anom_detection_timestamps')
    )

# =========================================================================

# =========================================================================
# ANOMALİ SEKMELERİ ÇAĞRI ORCHESTRATOR'I
# =========================================================================
from views.components.fault_notification import (
    render_tab_consolidated,
    render_tab_power_curve,
    render_tab_yaw,
    render_tab_pitch,
    render_tab_availability,
    render_tab_manual
)

if active_anom_tab == anom_tab_options[0]:
    render_tab_consolidated(
        df_scada=df_scada,
        time_col=time_col,
        wind_col=wind_col,
        power_col=power_col,
        active_plant=active_plant,
        all_turbines=all_turbines,
        min_date=min_date,
        max_date=max_date,
        build_consolidated_anomalies=build_consolidated_anomalies
    )
elif active_anom_tab == anom_tab_options[1]:
    render_tab_power_curve(
        df_scada=df_scada,
        time_col=time_col,
        wind_col=wind_col,
        power_col=power_col,
        active_plant=active_plant,
        min_date=min_date,
        max_date=max_date,
        plant_recipients=plant_recipients,
        cc_recipients=cc_recipients,
        all_user_options=all_user_options,
        sender_options=sender_options,
        current_user_email=current_user_email,
        dispatch_outlook_mail=dispatch_outlook_mail,
        get_anomaly_timestamp=get_anomaly_timestamp
    )
elif active_anom_tab == anom_tab_options[2]:
    render_tab_yaw(
        df_scada=df_scada,
        time_col=time_col,
        wind_col=wind_col,
        power_col=power_col,
        active_plant=active_plant,
        all_turbines=all_turbines,
        min_date=min_date,
        max_date=max_date,
        default_ab_dates=default_ab_dates,
        plant_recipients=plant_recipients,
        cc_recipients=cc_recipients,
        all_user_options=all_user_options,
        dispatch_outlook_mail=dispatch_outlook_mail,
        get_anomaly_timestamp=get_anomaly_timestamp
    )
elif active_anom_tab == anom_tab_options[3]:
    render_tab_pitch(
        df_scada=df_scada,
        time_col=time_col,
        wind_col=wind_col,
        active_plant=active_plant,
        all_turbines=all_turbines,
        min_date=min_date,
        max_date=max_date,
        default_ab_dates=default_ab_dates,
        plant_recipients=plant_recipients,
        cc_recipients=cc_recipients,
        all_user_options=all_user_options,
        dispatch_outlook_mail=dispatch_outlook_mail,
        get_anomaly_timestamp=get_anomaly_timestamp,
        _mapping=_mapping,
        model_turb_map=model_turb_map,
        turb_dev_map=turb_dev_map
    )
elif active_anom_tab == anom_tab_options[4]:
    render_tab_availability(
        df_scada=df_scada,
        time_col=time_col,
        wind_col=wind_col,
        power_col=power_col,
        active_plant=active_plant,
        all_turbines=all_turbines,
        min_date=min_date,
        max_date=max_date,
        plant_recipients=plant_recipients,
        cc_recipients=cc_recipients,
        all_user_options=all_user_options,
        default_selected_to=default_selected_to,
        default_selected_cc=default_selected_cc,
        sender_options=sender_options,
        current_user_email=current_user_email,
        dispatch_outlook_mail=dispatch_outlook_mail,
        get_anomaly_timestamp=get_anomaly_timestamp
    )
elif active_anom_tab == anom_tab_options[5]:
    render_tab_manual(
        active_plant=active_plant,
        all_turbines=all_turbines,
        all_user_options=all_user_options,
        default_selected_cc=default_selected_cc,
        current_user_name=current_user_name,
        current_user_email=current_user_email,
        current_user_role=current_user_role,
        dispatch_outlook_mail=dispatch_outlook_mail
    )
# Not: 3'lü AI Heyeti sekmesi kaldırıldı. 3 ajanlı arka plan kod taraması
# services/code_auditor.py üzerinden sürüyor; sonuçlar Admin Paneli'ndeki
# "AI Kod & Mimari Denetimi" sekmesinde görüntüleniyor.
# =========================================================================
# METODOLOJİ, VERİ KAYNAKLARI VE MATEMATİKSEL HESAPLAMA KILAVUZU
# =========================================================================
st.markdown("<br><hr style='border: 1px solid #e2e8f0;'>", unsafe_allow_html=True)
with st.expander("📖 Metodoloji, Veri Kaynakları & Matematiksel Hesaplama Kılavuzu (Anomali Tespiti ve Bildirimi)", expanded=False):
    st.markdown(r"""
### 1. 📊 Veri Kaynakları ve Anomali Parametreleri
Bu sayfadaki otomatik anomali tespit algoritmaları, çoklu alt sistem SCADA verisini ve katalog güç eğrilerini çapraz sorgular:
* **Güç Eğrisi Sapması:** `Active Power Avg. (kW)` vs `PowerCurve(v_norm)`
* **Kanat Açısı Anomalisı:** `Blade Pitch Angle (A/B/C) Avg. (°)` vs `WindSpeed`
* **Rotor ve Jeneratör Devri:** `Rotor Speed (RPM)` vs `Generator Speed (RPM)`
* **Termal Isınma Sınırları:** Yatak ve sargı sıcaklıkları ($T_{\text{gen}} > 90^\circ\text{C}$, $T_{\text{gear}} > 75^\circ\text{C}$)
* **Katalog Eğrileri:** `PowerCurveMaster.xlsx` ($PC_1 - PC_{25}$)

---

### 2. 🧮 4 Temel Anomali Tespit Kuralı ve Kriterleri

#### A. Güç Eğrisi Altı Sapma Anomalisi (Underperformance Detection)
Türbin şebekeye bağlıyken ve rüzgar $3.5\text{ m/s} \le v \le 15\text{ m/s}$ bandındayken, ortalama gerçekleşen gücün teorik katalog gücünün tolerans sınırının (varsayılan $\%5 - \%10$) altında kalmasıdır:
$$\text{Sapma Oranı} = \frac{\sum P_{\text{Teorik}}(v_{\text{norm}}) - \sum P_{\text{Fiili}}}{\sum P_{\text{Teorik}}(v_{\text{norm}})} \times 100 > \text{Eşik (\%5)}$$

#### B. Erken Kanat Kapatma / Pitch 0 Hatası (Early Feathering)
$v < 10.0\text{ m/s}$ rüzgar hızlarında kanatlar tam açık konumda ($0^\circ \le \beta \le 2.0^\circ$) kalmalıdır.
Eğer kontrolör kanatları erken kapatırsa ($\beta_{\text{ortalama}} > 2.5^\circ$):
$$\text{Pitch Hatası} = \text{Mean}(\beta_{v < 10\text{ m/s}}) > 2.5^\circ \implies \text{🔴 Aerodinamik Boğulma Alarmı}$$

#### C. Güç Doyumu ve Kısıtlama Anomalisi (Derating / Noise & Thermal Constraint)
Nominal rüzgar hızında ($v \ge 11.5\text{ m/s}$) türbinin jeneratör nominal gücüne (örn. 3.0 MW veya 3.45 MW) ulaşamayıp daha düşük bir güçte plato yapmasıdır ($P_{\text{plato}} < P_{\text{nominal}} - 150\text{ kW}$).

#### D. Düşük Utility Availability ve Kronik Arıza Tespiti
İncelenen dönemde türbinin çalışma süresinin belirlenen santral hedefinin (örn. $\%95$) altında kalması ve en çok duruş üreten ilk 3 arıza kodunun otomatik sınıflandırılmasıdır:
$$A_{\text{türbin}} = \left(\frac{T_{\text{çalışma}}}{T_{\text{dönem}}}\right) \times 100 < \text{Hedef (\%95)}$$
""")

try:
    from utils.state_manager import release_os_memory
    release_os_memory()
except Exception:
    pass
