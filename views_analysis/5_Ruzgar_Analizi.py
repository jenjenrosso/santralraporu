"""
Rüzgar Analizi Modülü (Wind Regime, Wake & Sensor Diagnostics)
Refactored into clean modular architecture using views_analysis.wind_tabs
"""
import streamlit as st
import pandas as pd
import numpy as np
from theme import inject_corporate_css, render_horizontal_tabs
from services.wind_prep_service import prepare_wind_scada_data
from config.plant_registry import get_default_plant_id
from navigation.sidebar import render_page_header_with_plant
from views_analysis.wind_tabs import (
    render_rose_tab,
    render_anemometer_tab,
    render_sector_matrix_tab,
    render_rca_diagnostic_tab,
    render_wake_map_tab
)


def render_wind_analysis() -> None:
    """Main rendering entrypoint for Wind Analysis view."""
    inject_corporate_css()
    render_page_header_with_plant("Rüzgar Analizi", "Türbin bazlı Wind Rose frekans ve üretim yön dağılımları", "💨")

    if 'df_scada' not in st.session_state:
        st.warning("Lütfen veri yükleme sayfasından SCADA verilerini yükleyin.")
        st.stop()

    active_plant = st.session_state.get('selected_plant') or get_default_plant_id()
    use_curt = st.session_state.get('use_curtailment_filter', True)
    _raw_df = st.session_state['df_scada']
    _raw_t0 = str(_raw_df.iloc[0, 0]) if not _raw_df.empty else ""
    _raw_t1 = str(_raw_df.iloc[-1, 0]) if not _raw_df.empty else ""
    scada_cache_key = f"_cache_ruzgar_scada_prep_{active_plant}_{use_curt}_{len(_raw_df)}_{_raw_t0}_{_raw_t1}_{len(_raw_df.columns)}"

    if scada_cache_key in st.session_state:
        df_scada, time_col, power_col, wind_speed_col, dir_col, temp_col, min_date, max_date, min_t, max_t = st.session_state[scada_cache_key]
    else:
        (
            df_scada, time_col, power_col, wind_speed_col, dir_col, temp_col,
            min_date, max_date, min_t, max_t, imp_dir, imp_temp
        ) = prepare_wind_scada_data(st.session_state['df_scada'], active_plant, use_curt=use_curt)
        if imp_dir:
            st.info(f"ℹ️ **Veri Tamamlama Bilgisi:** SCADA veri setinde eksik olan rüzgar yönü verileri **[{imp_dir}]** hiyerarşisiyle fiziksel olarak tamamlanmıştır.")
        if imp_temp:
            st.info(f"ℹ️ **Sıcaklık Veri Bilgisi:** Eksik ortam sıcaklığı kayıtları, sırasıyla **[{imp_temp}]** taranarak tamamlanmıştır.")
        st.session_state[scada_cache_key] = (df_scada, time_col, power_col, wind_speed_col, dir_col, temp_col, min_date, max_date, min_t, max_t)

    ruzgar_tab_options = [
        "🌸 Rüzgar ve Üretim Gülü",
        "🚨 Anemometre & FT Sensör Anomali Tespiti",
        "🧭 Sektörel Sapma Matrisi (Yön & Hız Isı Haritası)",
        "🧠 Otomatik Kök Neden Analizi",
        "🗺️ Topoğrafik Harita & Dinamik Wake Simülatörü [Deneysel Model]",
    ]

    # GEÇİCİ DONDURMA (kullanıcı talebi): sekme görünür ama gri/pasif (tıklanamaz).
    # Geri açmak için kümeden çıkarmak yeterli; dosya (`wind_tabs/tab_rca_diagnostic.py`)
    # ve yönlendirici dalı yerinde durur.
    DISABLED_RUZGAR_TABS = {
        "🧠 Otomatik Kök Neden Analizi",
    }
    _enabled_ruzgar_opts = [o for o in ruzgar_tab_options if o not in DISABLED_RUZGAR_TABS]

    if st.session_state.get('ruzgar_tab_target') == "🗺️ Topoğrafik Harita & Dinamik Wake Simülatörü [Ampirik Model]":
        st.session_state['ruzgar_tab_target'] = "🗺️ Topoğrafik Harita & Dinamik Wake Simülatörü [Deneysel Model]"

    if 'ruzgar_tab_target' in st.session_state:
        _target = st.session_state.pop('ruzgar_tab_target')
        if _target in _enabled_ruzgar_opts:
            st.session_state['ruzgar_active_tab_nav'] = _target

    saved_ruzgar_tab = st.session_state.get('ruzgar_active_tab_nav', _enabled_ruzgar_opts[0])
    if saved_ruzgar_tab not in _enabled_ruzgar_opts:
        saved_ruzgar_tab = _enabled_ruzgar_opts[0]

    active_ruzgar_tab = render_horizontal_tabs(
        ruzgar_tab_options,
        key="ruzgar_active_tab_nav",
        default_tab=saved_ruzgar_tab,
        disabled_tabs=DISABLED_RUZGAR_TABS,
    )

    st.markdown("<div style='margin-bottom: 12px;'></div>", unsafe_allow_html=True)

    # Dispatch to appropriate tab
    if active_ruzgar_tab == ruzgar_tab_options[0]:
        render_rose_tab(
            df_scada=df_scada,
            time_col=time_col,
            power_col=power_col,
            dir_col=dir_col,
            temp_col=temp_col,
            min_date=min_date,
            max_date=max_date,
            min_t=min_t,
            max_t=max_t
        )
    elif active_ruzgar_tab == ruzgar_tab_options[1]:
        render_anemometer_tab(
            df_scada=df_scada,
            time_col=time_col,
            power_col=power_col,
            wind_speed_col=wind_speed_col,
            dir_col=dir_col
        )
    elif active_ruzgar_tab == ruzgar_tab_options[2]:
        render_sector_matrix_tab(
            df_scada=df_scada,
            time_col=time_col,
            power_col=power_col,
            wind_speed_col=wind_speed_col,
            dir_col=dir_col
        )
    elif active_ruzgar_tab == ruzgar_tab_options[3]:
        render_rca_diagnostic_tab(
            df_scada=df_scada,
            time_col=time_col,
            power_col=power_col,
            wind_speed_col=wind_speed_col,
            dir_col=dir_col
        )
    elif active_ruzgar_tab == ruzgar_tab_options[4]:
        render_wake_map_tab(
            df_scada=df_scada,
            time_col=time_col,
            power_col=power_col,
            wind_speed_col=wind_speed_col,
            dir_col=dir_col
        )

    st.markdown("<br><hr style='border: 1px solid #e2e8f0;'>", unsafe_allow_html=True)
    with st.expander("📖 Metodoloji, Veri Kaynakları & Matematiksel Hesaplama Kılavuzu (Rüzgar Analizi)", expanded=False):
        st.markdown(r"""
### 1. 📊 Veri Kaynakları ve Sütun Eşleşmeleri
Bu sayfadaki rüzgar rejim analizleri, Weibull olasılık eğrileri ve rüzgar gülleri aşağıdaki SCADA parametrelerinden hesaplanır:
* **Rüzgar Hızı (`Ambient WindSpeed Avg.` - m/s):** Nacelle üzerindeki ultrasonik veya mekanik anemometre ölçümü.
* **Rüzgar Yönü (`Wind Direction` / `WindDir` - °):** Nacelle üstü rüzgar gülü açısı ($0^\circ - 360^\circ$, Kuzey = $0^\circ$, Doğu = $90^\circ$, Güney = $180^\circ$, Batı = $270^\circ$).
* **Aktif Güç (`Active Power Avg.` - kW):** Yöne bağlı enerji üretim potansiyelini bulmak için kullanılır.

---

### 2. 🧮 Matematiksel Modeller ve Fiziksel İlkeler

#### A. 2 Parametreli Weibull Rüzgar Dağılımı (Weibull PDF & CDF)
Rüzgar hızının sahada hangi sıklıkta estiğini modelleyen standart olasılık yoğunluk fonksiyonudur:
$$f(v) = \frac{k}{c} \left(\frac{v}{c}\right)^{k-1} \exp\left(-\left(\frac{v}{c}\right)^k\right) \quad (v \ge 0)$$
* **$k$ (Şekil Parametresi - Shape Factor):** Rüzgarın ne kadar düzenli estiğini gösterir ($k \approx 2$ Rayleigh dağılımıdır).
* **$c$ (Ölçek Parametresi - Scale Factor, m/s):** Sahanın ortalama rüzgar hızına orantılıdır ($c \approx 1.128 \times \bar{v}$).

#### B. Rüzgar Gülü (Wind Rose - Yön Frekans Dağılımı)
$360^\circ$'lik daire $16$ ana yöne ($22.5^\circ$'lik sektörler: *N, NNE, NE, ENE, E, ...*) bölünür:
$$f_{\text{yön}}(\theta_i) = \frac{N(\theta_i)}{N_{\text{toplam}}} \times 100 \quad [\%]$$

#### C. Enerji Gülü (Energy Rose - Yönsel Üretim Yoğunluğu)
Rüzgardaki kinetik enerji hızın küpü ($v^3$) ile orantılı olduğundan, rüzgarın sadece esme sıklığı değil, hangi yönden **yüksek enerji getirdiği** hesaplanır:
$$E_{\text{potansiyel}}(\theta_i) = \sum_{t \in \theta_i} \frac{1}{2} \rho A v(t)^3 \times \left(\frac{10}{60}\right)$$
""")

    # Sayfa sonu release_os_memory() menü/sekme geçişlerinde page-fault gecikmesine
    # yol açtığı için kaldırıldı; bellek temizliği santral/modül değişiminde yapılır.


if __name__ == "__main__" or "streamlit" in __name__ or True:
    render_wind_analysis()
