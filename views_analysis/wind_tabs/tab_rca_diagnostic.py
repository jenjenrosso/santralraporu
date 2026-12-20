"""
Tab 4: Otomatik Kök Neden Analizi (Root-Cause Diagnostic Engine)
"""
import streamlit as st
import pandas as pd
import numpy as np
from theme import render_section_header, render_metric_card
from loaders.metadata_loader import resolve_turbine_meta

# Pitch sapması karar ağacı ve kart eşiği tek sabit (derece)
_RCA_PITCH_OFFSET_THRESHOLD_DEG = 2.5


def _turbine_model_label(plant_meta, t_code) -> str:
    """Türbinin kendi model etiketi; bilinmiyorsa '—' döner."""
    try:
        meta = resolve_turbine_meta(plant_meta, t_code) or {}
        raw = meta.get("model")
        if raw is None or pd.isna(raw):
            return "—"
        s = str(raw).strip()
        return s or "—"
    except Exception:
        return "—"


def render_rca_diagnostic_tab(
    df_scada: pd.DataFrame,
    time_col: str,
    power_col: list,
    wind_speed_col: list,
    dir_col: str
) -> None:
    """Renders automated root cause diagnosis panel."""
    st.markdown("""
    <div style='background: #f8fafc; border-left: 4px solid #8b5cf6; padding: 12px 18px; border-radius: 6px; margin-bottom: 15px; font-size: 13.5px; color: #1e293b;'>
        🧠 <strong>Otomatik Kök Neden Analizi (Root-Cause Diagnostic Engine):</strong><br>
        Sistem; <strong>Sektörel Sapma Matrisi</strong>, <strong>Pitch Dinamiği & Sıfır Açısı (Tab 4)</strong>, <strong>Yaw Misalignment (Tab 6)</strong>, 
        <strong>Anemometre Çapraz Doğrulaması</strong> ve <strong>Wake (İz Etkisi)</strong> modellerini eşzamanlı çalıştırarak kayıpların 
        <em>doğal bir konumsal durum mu</em> yoksa <em>müdahale gerektiren bir donanım arızası mı</em> olduğunu otomatik olarak teşhis eder.
    </div>
    """, unsafe_allow_html=True)
    
    ws_col = wind_speed_col[0] if wind_speed_col else None
    act_pow_col = power_col[0] if power_col else None
    pitch_col_name = next((c for c in df_scada.columns if 'pitch' in c.lower() and 'avg' in c.lower()), None)
    
    if not ws_col:
        st.warning("SCADA verisinde rüzgar hızı sütunu bulunamadı.")
        return

    # 1. Genel Santral Medyanları ve Veri Hazırlığı
    farm_med_wind_rc = df_scada.groupby(time_col)[ws_col].median().rename('Farm_Med_Wind')
    df_rc_all = df_scada.merge(farm_med_wind_rc, on=time_col, how='left')
    df_rc_all['Wind_Delta'] = df_rc_all[ws_col] - df_rc_all['Farm_Med_Wind']
    
    if act_pow_col and act_pow_col in df_scada.columns:
        farm_med_pow_rc = df_scada.groupby(time_col)[act_pow_col].median().rename('Farm_Med_Power')
        df_rc_all = df_rc_all.merge(farm_med_pow_rc, on=time_col, how='left')
        df_rc_all['Power_Delta_kW'] = df_rc_all[act_pow_col] - df_rc_all['Farm_Med_Power']
    else:
        df_rc_all['Power_Delta_kW'] = 0.0

    # Model ve Donanım Bilgileri
    meta_all_rc = st.session_state.get('turbine_metadata', {})
    active_plant_rc = st.session_state.get('selected_plant', '')
    plant_meta_rc = meta_all_rc.get(active_plant_rc, {})
    
    # 16 Sektör Tanımla
    sectors_16_names = [
        'K (0°)', 'KKY (22.5°)', 'KD (45°)', 'DKD (67.5°)', 
        'D (90°)', 'DGD (112.5°)', 'GD (135°)', 'GGD (157.5°)', 
        'G (180°)', 'GGB (202.5°)', 'GB (225°)', 'BGB (247.5°)', 
        'B (270°)', 'BNB (292.5°)', 'KB (315°)', 'KNB (337.5°)'
    ]
    def assign_sec_rc(deg):
        if pd.isna(deg): return 'Genel'
        idx = int(np.floor((float(deg) % 360 + 11.25) / 22.5)) % 16
        return sectors_16_names[idx]
        
    if dir_col and dir_col in df_rc_all.columns:
        df_rc_all['Sector_Name'] = df_rc_all[dir_col].apply(assign_sec_rc)
    else:
        df_rc_all['Sector_Name'] = 'Genel'

    # Türbin Listesi ve Filtre Kontrolleri (Türbin, Rüzgar Hızı, Aktif Güç)
    all_rc_turbines = sorted(df_rc_all['Turbine'].unique().tolist()) if 'Turbine' in df_rc_all.columns else []
    max_p_val = float(np.ceil(df_rc_all[act_pow_col].max())) if (act_pow_col and act_pow_col in df_rc_all.columns) else 3500.0
    if max_p_val <= 0: max_p_val = 3500.0
    
    col_rc1, col_rc2, col_rc3 = st.columns([1.2, 1.4, 1.4])
    with col_rc1:
        sel_diag_turb = st.selectbox(
            "🔍 Analiz Edilecek Türbin:",
            options=all_rc_turbines,
            index=all_rc_turbines.index("WTG14") if "WTG14" in all_rc_turbines else 0,
            key="sel_rc_turb"
        )
    with col_rc2:
        rc_wind_range = st.slider(
            "🌬️ Rüzgar Hızı Aralığı (m/s):",
            min_value=0.0, max_value=30.0, value=(3.0, 25.0), step=0.5,
            key="rc_wind_slider",
            help="Belirli bir rüzgar hızı rejimindeki (örn: 4-10 m/s kısmi yük veya 12-16 m/s tam güç) anomalileri incelemek için filtreleyin."
        )
    with col_rc3:
        rc_pow_range = st.slider(
            "⚡ Aktif Güç Aralığı (kW):",
            min_value=0.0, max_value=max_p_val, value=(0.0, max_p_val), step=50.0,
            key="rc_pow_slider",
            help="Belirli bir güç üretim bandındaki anomalileri izole etmek için filtreleyin."
        )

    # Filtreleri Uygula
    df_rc_filtered = df_rc_all[
        (df_rc_all[ws_col] >= rc_wind_range[0]) & 
        (df_rc_all[ws_col] <= rc_wind_range[1])
    ].copy()
    
    if act_pow_col and act_pow_col in df_rc_filtered.columns:
        df_rc_filtered = df_rc_filtered[
            (df_rc_filtered[act_pow_col] >= rc_pow_range[0]) & 
            (df_rc_filtered[act_pow_col] <= rc_pow_range[1])
        ].copy()

    t_meta_cur = resolve_turbine_meta(plant_meta_rc, sel_diag_turb)
    model_cur = t_meta_cur.get('model', 'Bilinmiyor')
    hub_h_cur = float(t_meta_cur.get('total_hub_altitude_m', 550.0))
    
    # Filtre Bilgi Şeridi
    st.caption(f"⚙️ **Model:** `{model_cur}` · 🏔️ **Rakım:** `{hub_h_cur:.0f} m` · 💧 **Pitch:** `Hidrolik (LVDT)` · 📊 **Filtrelenen Veri:** `{len(df_rc_filtered):,} kayıt`")

    # -------------------------------------------------------------
    # OTOMATİK KÖK NEDEN MOTORU (TÜM TÜRBİNLER İÇİN HESAPLA)
    # -------------------------------------------------------------
    # Model Grubu Taban Pitch Medyanı
    pc_mapping_rc = st.session_state.get('pc_mapping', {})
    model_turb_map_rc = {}
    if isinstance(pc_mapping_rc, dict):
        for t_k, pc_v in pc_mapping_rc.items():
            model_turb_map_rc.setdefault(pc_v, []).append(t_k)

    f_sub_rc = df_rc_filtered[(df_rc_filtered[ws_col] >= max(4.0, rc_wind_range[0])) & (df_rc_filtered[ws_col] <= min(9.0, rc_wind_range[1]))]
    if f_sub_rc.empty:
        f_sub_rc = df_rc_filtered

    model_fine_pitch_medians = {}
    if pitch_col_name and not f_sub_rc.empty:
        for pc_name, pc_t_list in model_turb_map_rc.items():
            s_t = f_sub_rc[f_sub_rc['Turbine'].isin(pc_t_list)]
            if not s_t.empty:
                model_fine_pitch_medians[pc_name] = s_t[pitch_col_name].median()
        overall_med_pitch = f_sub_rc[pitch_col_name].median()
    else:
        overall_med_pitch = 2.0

    all_diagnostics = []
    for t_code in all_rc_turbines:
        df_tc = df_rc_filtered[df_rc_filtered['Turbine'] == t_code]
        t_m_grp = st.session_state.get('pc_mapping', {}).get(t_code, "Genel")
        
        # 1. Pitch Taban Açısı (4-9 m/s)
        t_fine = df_tc[(df_tc[ws_col] >= 4.0) & (df_tc[ws_col] <= 9.0)]
        base_p = t_fine[pitch_col_name].mean() if (pitch_col_name and not t_fine.empty) else np.nan
        ref_p = model_fine_pitch_medians.get(t_m_grp, overall_med_pitch)
        pitch_off = (base_p - ref_p) if (pd.notna(base_p) and pd.notna(ref_p)) else 0.0
        
        # 2. Rüzgar Hızı ve Sensör Sapması
        w_delta = float(df_tc['Wind_Delta'].mean()) if not df_tc.empty else 0.0
        n_high_spikes = int((df_tc['Wind_Delta'] >= 4.0).sum())
        n_low_spikes = int((df_tc['Wind_Delta'] <= -4.0).sum())
        
        # 3. Güç Sapması ve Sektörel Yayılım
        p_delta = float(df_tc['Power_Delta_kW'].mean()) if (act_pow_col and not df_tc.empty) else 0.0
        sec_p_deltas = df_tc.groupby('Sector_Name')['Power_Delta_kW'].mean() if act_pow_col else pd.Series()
        neg_sec_count = int((sec_p_deltas < -50).sum()) if not sec_p_deltas.empty else 0
        
        # 4. Derating Platosu (12-16 m/s)
        t_high_w = df_tc[(df_tc[ws_col] >= 12.0) & (df_tc[ws_col] <= 16.0)]
        max_p_reach = t_high_w[act_pow_col].mean() if (act_pow_col and not t_high_w.empty) else np.nan
        
        # TEŞHİS KARAR AĞACI
        root_cause_tag = ""
        root_cause_type = ""
        rec_action = ""
        confidence_pct = 90
        status_color = "green"
        
        if pitch_off >= _RCA_PITCH_OFFSET_THRESHOLD_DEG or (pd.notna(base_p) and base_p >= 5.5):
            root_cause_tag = "🔴 Pitch 0 Kalibrasyon Hatası (Erken Kapanma)"
            root_cause_type = "Donanım / Sensör Hatası (Aksiyon Gerekli)"
            rec_action = "Vestas hidrolik silindir Zero-Pin (0 pimi) ve LVDT sensör sıfır kalibrasyonu yapılmalıdır."
            confidence_pct = 98
            status_color = "red"
        elif n_high_spikes >= 50 or w_delta >= 0.70:
            root_cause_tag = "🔴 Anemometre Fazla Okuma (Sahte Cut-Off Riski)"
            root_cause_type = "Sensör Kalibrasyon Hatası"
            rec_action = "Ultrasonik FT sensör kirlilik kontrolü ve anemometre kalibrasyonu yapılmalıdır."
            confidence_pct = 94
            status_color = "red"
        elif n_low_spikes >= 80 or w_delta <= -0.70:
            root_cause_tag = "🟠 Anemometre Eksik Okuma / Donma Şüphesi"
            root_cause_type = "Sensör / Isıtıcı Hatası"
            rec_action = "Anemometre ısıtıcı rezistansı ve ultrasonik sensör transdüser yüzeyleri temizlenmelidir."
            confidence_pct = 88
            status_color = "orange"
        elif neg_sec_count in [1, 2, 3] and p_delta < -30:
            root_cause_tag = "🟢 Doğal Wake Gölgelemesi (Konum Kaynaklı)"
            root_cause_type = "Doğal Fiziksel Durum (Arıza Yok)"
            rec_action = "Donanım arızası yoktur. Kayıp yalnızca komşu türbin doğrultusundaki rüzgarlarda yaşanan doğal iz etkisidir."
            confidence_pct = 95
            status_color = "green"
        elif pd.notna(max_p_reach) and max_p_reach < 2300 and p_delta < -80:
            root_cause_tag = "🟡 Güç Kısıtlaması / Derating Platosu"
            root_cause_type = "Kontrolör / Şebeke Kısıtı"
            rec_action = "SCADA parametrelerindeki ses (noise) veya trafo/şebeke güç kısıtlaması kontrol edilmelidir."
            confidence_pct = 90
            status_color = "orange"
        else:
            root_cause_tag = "🟢 Nominal & Sağlıklı Çalışma"
            root_cause_type = "Doğal & Sağlıklı Durum"
            rec_action = "Türbin güç eğrisi ve aerodinamik tepkileri nominal sınırlar içindedir."
            confidence_pct = 99
            status_color = "green"
            
        all_diagnostics.append({
            "Turbine": t_code,
            "Model": _turbine_model_label(plant_meta_rc, t_code),
            "Base_Pitch": base_p,
            "Pitch_Offset": pitch_off,
            "Wind_Delta": w_delta,
            "High_Spikes": n_high_spikes,
            "Low_Spikes": n_low_spikes,
            "Power_Delta_kW": p_delta,
            "Neg_Sectors": neg_sec_count,
            "Root_Cause": root_cause_tag,
            "Type": root_cause_type,
            "Action": rec_action,
            "Confidence": confidence_pct,
            "Color": status_color
        })

    df_diag_all = pd.DataFrame(all_diagnostics)

    # Seçilen Türbin Teşhis Kartı
    cur_diag_rows = df_diag_all[df_diag_all['Turbine'] == sel_diag_turb]
    if cur_diag_rows.empty:
        st.warning(f"Seçilen türbin ({sel_diag_turb}) için teşhis verisi bulunamadı.")
        return
    cur_diag = cur_diag_rows.iloc[0]
    
    # -------------------------------------------------------------
    # 1. BÜYÜK KÖK NEDEN KARAR KARTI
    # -------------------------------------------------------------
    st.markdown("<br>", unsafe_allow_html=True)
    c_bg = "#fef2f2" if cur_diag['Color'] == 'red' else ("#fffbeb" if cur_diag['Color'] == 'orange' else "#f0fdf4")
    c_border = "#dc2626" if cur_diag['Color'] == 'red' else ("#f59e0b" if cur_diag['Color'] == 'orange' else "#16a34a")
    
    st.markdown(f"""
    <div style='background: {c_bg}; border: 2px solid {c_border}; border-radius: 10px; padding: 20px 24px; margin-bottom: 20px;'>
        <div style='display: flex; justify-content: space-between; align-items: center;'>
            <div>
                <span style='font-size: 13px; font-weight: 700; color: #64748b; text-transform: uppercase;'>Akıllı Kök Neden Teşhisi ({sel_diag_turb})</span>
                <h2 style='margin: 4px 0; color: #0f172a;'>{cur_diag['Root_Cause']}</h2>
                <span style='font-size: 14px; font-weight: 600; color: {c_border};'>📌 Kategori: {cur_diag['Type']} (Güven Skoru: %{cur_diag['Confidence']})</span>
            </div>
        </div>
        <hr style='border: 0.5px solid #cbd5e1; margin: 14px 0;'>
        <div style='font-size: 14px; color: #1e293b; line-height: 1.6;'>
            <strong>🛠️ Önerilen Mühendislik Aksiyonu:</strong><br>
            {cur_diag['Action']}
        </div>
    </div>
    """, unsafe_allow_html=True)

    # -------------------------------------------------------------
    # 2. ÇAPRAZ MODÜL KANIT VE PARAMETRE KONTROL KARTLARI
    # -------------------------------------------------------------
    st.markdown("#### 🔬 Çapraz Modül Kanıt ve Parametre Göstergeleri")
    c_e1, c_e2, c_e3, c_e4 = st.columns(4)
    
    with c_e1:
        p_val_str = f"{cur_diag['Base_Pitch']:.2f}°" if pd.notna(cur_diag['Base_Pitch']) else "—"
        p_off_str = f"{cur_diag['Pitch_Offset']:+.2f}°"
        c_p_card = "red" if cur_diag['Pitch_Offset'] >= _RCA_PITCH_OFFSET_THRESHOLD_DEG else "green"
        render_metric_card("Taban Pitch Açısı (4-9 m/s)", p_val_str, f"Sapma: {p_off_str}", c_p_card)
        
    with c_e2:
        w_d_str = f"{cur_diag['Wind_Delta']:+.2f} m/s"
        c_w_card = "red" if abs(cur_diag['Wind_Delta']) >= 0.7 else "green"
        render_metric_card("Anemometre Sapması", w_d_str, f"+Spike: {cur_diag['High_Spikes']} / -Spike: {cur_diag['Low_Spikes']}", c_w_card)
        
    with c_e3:
        p_d_str = f"{cur_diag['Power_Delta_kW']:+,.0f} kW" if act_pow_col else "—"
        c_pw_card = "red" if cur_diag['Power_Delta_kW'] <= -80 else ("green" if cur_diag['Power_Delta_kW'] >= 0 else "blue")
        render_metric_card("Aktif Güç Sapması", p_d_str, "Santral Medyanına Göre", c_pw_card)
        
    with c_e4:
        sec_wake_str = f"{cur_diag['Neg_Sectors']} Sektör"
        c_wk_card = "green" if cur_diag['Neg_Sectors'] in [1, 2] else ("orange" if cur_diag['Neg_Sectors'] > 4 else "blue")
        render_metric_card("Negatif Sektör Sayısı", sec_wake_str, "Düşük Üretim Olan Yönler", c_wk_card)

    # -------------------------------------------------------------
    # 3. TÜM SANTRAL TÜRBİN OTOMATİK TEŞHİS TABLOSU
    # -------------------------------------------------------------
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header(f"📋 Santral Geneli 360° Kök Neden Teşhis Matrisi ({len(df_diag_all)} Türbin)")
    
    df_disp_diag = df_diag_all[['Turbine', 'Model', 'Base_Pitch', 'Pitch_Offset', 'Wind_Delta', 'High_Spikes', 'Power_Delta_kW', 'Root_Cause', 'Action']].copy()
    df_disp_diag.columns = ['Türbin', 'Model', 'Taban Pitch (°)', 'Pitch Sapması (Δ°)', 'Rüzgar Sapması (ΔV)', 'Yüksek Hız Spike', 'Güç Sapması (kW)', 'Otomatik Kök Neden Teşhisi', 'Önerilen Aksiyon']
    
    st.dataframe(
        df_disp_diag.style.format({
            'Taban Pitch (°)': "{:.2f}°",
            'Pitch Sapması (Δ°)': "{:+.2f}°",
            'Rüzgar Sapması (ΔV)': "{:+.2f} m/s",
            'Yüksek Hız Spike': "{:,} adet",
            'Güç Sapması (kW)': "{:+,.0f} kW"
        }).set_properties(**{'border': '1px solid #e2e8f0'}),
        width="stretch",
        hide_index=True
    )
