import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from utils.config_manager import config
from theme import render_horizontal_tabs
from config.plant_registry import get_default_plant_id
from views_forecast.forecast_service import (
    fetch_advanced_weather_forecast,
    format_weather_cache_time,
    get_weather_cache_fetch_time,
    apply_adaptive_bias_correction,
    compute_spatial_directional_ratios,
    log_forecast_prediction,
    get_or_create_bias_matrix
)
from services.forecast_service import (
    apply_forecast_v2_realization,
    compute_empirical_realization_profile,
    compute_icing_realization_matrix,
)


def _safe_reference_density(raw_value, fallback: float = 1.225) -> float:
    """Referans hava yoğunluğu: NaN/Inf/<=0/geçersiz değerlerde güvenli 1.225 döner."""
    try:
        val = float(raw_value)
    except (TypeError, ValueError):
        return fallback
    if not np.isfinite(val) or val <= 0:
        return fallback
    return val


def _apply_v2_plant_power_alignment(df_fc, df_v2_pre):
    """v2 gerçekçi üretim varsa Plant_Power_MWh ve Plant_Power_kW birlikte v2'ye hizalanır.

    v1 katalog üretimi `V1_Catalog_MWh` kolonunda ayrıca korunur; v2 yoksa v1 değerleri kalır.
    """
    if "V1_Catalog_MWh" not in df_fc.columns and "Plant_Power_MWh" in df_fc.columns:
        df_fc["V1_Catalog_MWh"] = pd.to_numeric(df_fc["Plant_Power_MWh"], errors="coerce").astype(float)
    if (
        df_v2_pre is not None
        and not getattr(df_v2_pre, "empty", True)
        and "V2_Realistic_MWh" in getattr(df_v2_pre, "columns", [])
    ):
        _v2 = pd.to_numeric(df_v2_pre["V2_Realistic_MWh"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        df_fc["Plant_Power_MWh"] = _v2
        df_fc["Plant_Power_kW"] = _v2 * 1000.0
    return df_fc


def render(**kwargs):
    _fh1, _fh2 = st.columns([7, 3])
    with _fh1:
        st.markdown("<h2 class='custom-header'>⚡ Türbin Bazlı Mikro-Üretim Tahmini</h2>", unsafe_allow_html=True)
    with _fh2:
        from navigation.sidebar import render_header_plant_selector as _hdr_sel_f1
        _hdr_sel_f1()
    st.markdown("Sistem, rüzgar yönü ve hızına göre geçmiş saha gerçekleşmelerini analiz eder; **16 Sektör x 25 Hız Bini** matrisinden sapmaları otomatik düzelterek (MOS) türbin bazlı üretim çıktısı üretir.")
    
    plant_id = st.session_state.get('selected_plant') or get_default_plant_id()
    if plant_id == "Tümü":
        st.warning("Lütfen tahmin analizi için sol menüden spesifik bir santral seçiniz.")
        return
        
    lat, lon, center_turb_name, center_turb_id = config.get_center_turbine_coordinates(plant_id)
    df_scada = st.session_state.get('df_scada')

    _fc_cache_ts = format_weather_cache_time(lat, lon)
    c_wx1, c_wx2 = st.columns([3.6, 1.0])
    with c_wx1:
        st.caption(
            f"📡 Meteoroloji verisi: {_fc_cache_ts or '—'} çekimi (Günde 1 kez 09:30 otomatik güncellenir)"
        )
    with c_wx2:
        if st.button("🔄 Hava Durumunu Manuel Yenile", width="stretch", key="fc_manual_weather_refresh_btn"):
            _wx_mtime_before = get_weather_cache_fetch_time(lat, lon)
            # Streamlit önbelleği çekimden ÖNCE temizlenir; aksi halde aynı oturumdaki
            # eski önbellek kaydı tazelenen veriyi maskeleyebilir.
            try:
                fetch_advanced_weather_forecast.clear()
            except Exception:
                pass
            with st.spinner("Open-Meteo hava durumu tahmini manuel yenileniyor..."):
                # Not: slider (forecast_days) bu bloktan sonra tanımlanıyor; manuel çekim
                # her zaman 7 günlük kanonik dosyayı tazeler, ekran sonra dilimler.
                _wx_refreshed = fetch_advanced_weather_forecast(
                    lat, lon, days=7, force_refresh=True
                )
            _wx_mtime_after = get_weather_cache_fetch_time(lat, lon)
            if _wx_mtime_after is not None and _wx_mtime_after != _wx_mtime_before:
                st.success(
                    "✅ Hava durumu önbelleği manuel yenilendi; ekrandaki güncel hava tahmini tazelendi. "
                    "Kilitli 09:30 GÖP (D+1) veritabanı kaydı değiştirilmedi."
                )
                st.rerun()
            elif _wx_refreshed is not None and not _wx_refreshed.empty:
                st.warning("⚠️ Canlı meteoroloji servisi yanıt vermedi; diskteki son kayıt kullanılıyor.")
            else:
                st.error("Meteoroloji verisi manuel yenilenemedi.")

    c_info1, c_info2 = st.columns([3, 1])
    with c_info1:
        st.success(f"🧠 **Yapay Zeka & MOS (Model Output Statistics / Model Çıktı İstatistikleri) Kalibrasyon Motoru Aktif:** İrtifa ve sektör seçimi gerekmeksizin; rüzgar yönü ve hızına göre geçmiş istatistiki sapmalar (+/- %) otomatik tespit edilip ham meteoroloji tahmini üzerine kalibre edilmektedir.")
    with c_info2:
        forecast_days = st.slider("Tahmin Süresi (Gün)", 1, 7, 7, key="fc_slider_days")

    with st.spinner("Meteoroloji Verisi Disk Önbelleğinden Okunuyor ve Otomatik MOS Kalibrasyonu Uygulanıyor..."):
        df_raw = fetch_advanced_weather_forecast(lat, lon, days=forecast_days, force_refresh=False)
        
    if df_raw.empty:
        st.error("Meteoroloji verisi temin edilemedi. Lütfen bağlantınızı kontrol ediniz.")
        return
        
    # AUTOMATIC BIAS CORRECTION (Engine handles altitude, sector, speed bins automatically!)
    df_fc = apply_adaptive_bias_correction(plant_id, df_raw, df_scada=df_scada)
    df_ratios = compute_spatial_directional_ratios(df_scada, plant_id, center_turbine=center_turb_name)
    
    cfg = config.get_plant_config(plant_id)
    turbine_count = cfg.get("turbine_count", 29) if cfg else 29
    
    mapping = st.session_state.get('pc_mapping', {})
    curves = st.session_state.get('pc_curves', {})

    # Kanonik türbin listesi: pc_mapping içinde seri-no + WTG alias'ları birlikte
    # bulunabildiğinden (örn. Saros 54, Pelit 28) doğrudan plant_registry envanterini kullan.
    from config.plant_registry import get_turbines as _get_reg_turbines
    from loaders.metadata_loader import (
        canonical_turbine_code as _canon_tc,
        load_turbine_metadata as _load_tmeta,
        resolve_turbine_meta as _resolve_tmeta,
    )
    _plant_meta_fc = (
        (st.session_state.get("turbine_metadata") or {}).get(plant_id)
        or (_load_tmeta() or {}).get(plant_id)
        or {}
    )
    _reg_ts = _get_reg_turbines(plant_id) or []
    _reg_codes = [
        _canon_tc(_plant_meta_fc, str(t.get("id") or t.get("designation") or t.get("name") or "").strip())
        for t in _reg_ts
        if isinstance(t, dict) and (t.get("id") or t.get("designation") or t.get("name"))
    ]
    _reg_codes = [c for c in _reg_codes if c]
    if _reg_codes:
        turbines = sorted(dict.fromkeys(_reg_codes))
    elif not df_ratios.empty:
        turbines = sorted(df_ratios["Turbine"].unique().tolist())
    elif mapping:
        _wtg_only = [k for k in mapping.keys() if not str(k).strip().isdigit()]
        turbines = sorted(_wtg_only) if _wtg_only else sorted(mapping.keys())
    else:
        turbines = [f"WTG{i:02d}" for i in range(1, turbine_count + 1)]

    sector_bins = np.arange(0, 361, 22.5)
    # NaN yon korunur: sonlu olmayan yonler sektor disi (-1) birakilir,
    # oran eslemesinde notr 1.0'e duser (Sektor 15'e zorlanmaz).
    _wd_raw = pd.to_numeric(df_fc["wind_direction_100m"], errors="coerce").to_numpy(dtype=float)
    sector_indices = np.full(len(df_fc), -1, dtype=int)
    _fin_wd = np.isfinite(_wd_raw)
    if _fin_wd.any():
        sector_indices[_fin_wd] = np.clip(
            np.digitize(((_wd_raw[_fin_wd] + 11.25) % 360), sector_bins) - 1, 0, 15)
    
    turb_wind_dict = {}
    turb_power_dict = {}
    turb_raw_power_dict = {}
    hourly_turb_power = {}
    
    # Base calibrated wind series
    base_calibrated_wind = df_fc["calibrated_wind_speed"]
    base_raw_wind = df_fc["wind_speed_100m"]
    
    from views_forecast.forecast_service import get_active_major_downtime_constraints
    major_constraints = get_active_major_downtime_constraints(plant_id)
    fc_times_ts = pd.to_datetime(df_fc["time"], errors="coerce")
    major_applied_notes = []

    missing_pc_turbines = []

    for t in turbines:
        t_curve = None
        pc_id = mapping.get(t)
        if not pc_id:
            _t_canon = _canon_tc(_plant_meta_fc, t)
            pc_id = mapping.get(_t_canon)
        if not pc_id:
            pc_id = (_resolve_tmeta(_plant_meta_fc, t) or {}).get("power_curve")
        if not pc_id:
            norm_num = ''.join(filter(str.isdigit, str(t)))
            for k_m, v_m in mapping.items():
                if ''.join(filter(str.isdigit, str(k_m))) == norm_num:
                    pc_id = v_m
                    break
        if pc_id and pc_id in curves:
            t_curve = curves[pc_id]
        else:
            missing_pc_turbines.append(t)
            t_curve = None
            
        t_ratios = []
        if not df_ratios.empty and t in df_ratios["Turbine"].values:
            sub_r = df_ratios[df_ratios["Turbine"] == t].sort_values("Sector_Idx")
            ratio_map = dict(zip(sub_r["Sector_Idx"], sub_r["Ratio"]))
            t_ratios = np.array([ratio_map.get(s_idx, 1.0) for s_idx in sector_indices])
        else:
            t_ratios = np.ones(len(df_fc))
            
        # Calibrated micro wind
        t_wind_cal = base_calibrated_wind * t_ratios
        turb_wind_dict[t] = t_wind_cal

        # Raw micro wind (for comparison)
        t_wind_raw = base_raw_wind * t_ratios

        # Turbin-bazli referans yogunlugu (v2 motoruyla ayni kural; yoksa/gecersizse 1.225).
        try:
            from domain.operational_limits import resolve_reference_density as _rrd_fc
            from loaders.metadata_loader import resolve_turbine_meta as _rtm_fc
            _pmeta_fc = (st.session_state.get('turbine_metadata', {}) or {}).get(plant_id, {}) or {}
            _rho_ref_t = _safe_reference_density(_rrd_fc((_rtm_fc(_pmeta_fc, str(t)) or {})))
        except Exception:
            _rho_ref_t = 1.225
        _air_d = pd.to_numeric(df_fc["air_density"], errors="coerce").fillna(1.225).to_numpy(dtype=float)
        v_norm_cal = np.asarray(t_wind_cal, dtype=float) * np.cbrt(_air_d / _rho_ref_t)
        v_norm_raw = np.asarray(t_wind_raw, dtype=float) * np.cbrt(_air_d / _rho_ref_t)

        if t_curve is not None and not t_curve.empty:
            p_kw_cal = np.interp(v_norm_cal, t_curve[t_curve.columns[0]], t_curve[t_curve.columns[1]], left=0.0, right=0.0)
            p_kw_raw = np.interp(v_norm_raw, t_curve[t_curve.columns[0]], t_curve[t_curve.columns[1]], left=0.0, right=0.0)
        else:
            # Otomatik sentetik doldurma yapılmaz; güç 0 bırakılır
            p_kw_cal = np.zeros(len(df_fc))
            p_kw_raw = np.zeros(len(df_fc))

        mc = major_constraints.get(t)
        if mc is not None:
            mc_end = mc.get("end_ts")
            mc_start = mc.get("start_ts")
            if mc.get("is_ongoing") or mc_end is None:
                active_mask = np.ones(len(df_fc), dtype=bool)
            elif mc_start is not None and pd.notna(mc_start):
                # Gelecekte baslayacak durus bugunku tahmini sifirlamaz (v2 ile ayni kural).
                active_mask = ((fc_times_ts >= mc_start) & (fc_times_ts <= mc_end)).to_numpy()
            else:
                active_mask = (fc_times_ts <= mc_end).to_numpy()
            if active_mask.any():
                if mc["mode"] == "stop":
                    p_kw_cal = np.where(active_mask, 0.0, p_kw_cal)
                    p_kw_raw = np.where(active_mask, 0.0, p_kw_raw)
                    major_applied_notes.append(f"{t} (Tam Duruş)")
                elif mc["mode"] == "derate" and mc.get("limit_kw") is not None:
                    lim_kw = float(mc["limit_kw"])
                    p_kw_cal = np.where(active_mask, np.minimum(p_kw_cal, lim_kw), p_kw_cal)
                    p_kw_raw = np.where(active_mask, np.minimum(p_kw_raw, lim_kw), p_kw_raw)
                    major_applied_notes.append(f"{t} (Kısıt: {lim_kw:g} kW)")

        turb_power_dict[t] = p_kw_cal
        turb_raw_power_dict[t] = p_kw_raw

    if major_applied_notes:
        st.info(f"🔧 **Devam Eden Majör Duruş / Güç Kısıtı Uygulandı:** {', '.join(sorted(set(major_applied_notes)))}")

    if missing_pc_turbines:
        st.warning(f"⚠️ **Eksik Resmi Güç Eğrisi:** `{', '.join(sorted(missing_pc_turbines))}` türbinleri için resmi güç eğrisi bulunamadı. Kullanıcı talimatı gereği yapay otomatik doldurma yapılmamış, üretimleri 0 olarak bırakılmıştır.")

    # Hourly total plant power
    df_power_all = pd.DataFrame(turb_power_dict, index=df_fc["time"])
    plant_power_mwh = df_power_all.sum(axis=1) / 1000.0
    df_fc["Plant_Power_MWh"] = plant_power_mwh.values
    df_fc["Plant_Power_kW"] = (plant_power_mwh * 1000.0).values
    
    # Raw plant power for comparison
    df_raw_all = pd.DataFrame(turb_raw_power_dict, index=df_fc["time"])
    plant_raw_mwh = df_raw_all.sum(axis=1) / 1000.0
    df_fc["Raw_Plant_Power_MWh"] = plant_raw_mwh.values
    
    # Üretim Tahmini v2 (saha gerçekleşme + buzlanma + cut-out korumalı) tek sefer hesapla
    v2_profile_df = compute_empirical_realization_profile(plant_id=plant_id, min_samples_per_bin=36)
    v2_icing_matrix_df = compute_icing_realization_matrix(plant_id=plant_id, min_samples_per_cell=36)
    df_v2_pre, v2_turb_power = apply_forecast_v2_realization(
        df_fc=df_fc,
        turbines=turbines,
        turb_wind_dict=turb_wind_dict,
        mapping=mapping,
        curves=curves,
        major_constraints=major_constraints,
        profile_df=v2_profile_df,
        min_apply_wind=0.0,
        icing_matrix_df=v2_icing_matrix_df,
        use_icing_calibration=True,
    )
    # v2 gerçekçi üretim varsa Plant_Power_MWh ve Plant_Power_kW birlikte v2'ye hizalanır;
    # v1 katalog üretimi V1_Catalog_MWh kolonunda ayrıca korunur.
    df_fc = _apply_v2_plant_power_alignment(df_fc, df_v2_pre)

    # Auto-log latest v2 forecast
    log_src_power = v2_turb_power if v2_turb_power else turb_power_dict
    for idx_row, dt_val in enumerate(df_fc["time"]):
        hourly_turb_power[dt_val] = {t: log_src_power[t][idx_row] for t in turbines if t in log_src_power}
    log_forecast_prediction(plant_id, df_fc, hourly_turb_power)

    # Top KPI Metrics — v2 gerçekçi üretim ile hizalı (v1 katalog çelişkisi giderildi)
    total_v1_mwh = float(df_fc["V1_Catalog_MWh"].sum())
    total_v2_mwh = float(df_fc["Plant_Power_MWh"].sum())
    total_raw_mwh = float(df_fc["Raw_Plant_Power_MWh"].sum())
    diff_v2_v1 = total_v2_mwh - total_v1_mwh
    diff_v2_pct = (diff_v2_v1 / total_v1_mwh * 100.0) if total_v1_mwh > 0 else 0.0
    avg_cal_speed = base_calibrated_wind.mean()
    avg_raw_speed = base_raw_wind.mean()
    
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("⚡ RES Üretim Tahmini (v2)", f"{total_v2_mwh:,.1f} MWh", delta=f"{diff_v2_v1:+,.1f} MWh ({diff_v2_pct:+.1f}% kataloga göre)")
    k2.metric("📘 Katalog (v1) / Ham NWP", f"{total_v1_mwh:,.1f} MWh", delta=f"Ham: {total_raw_mwh:,.1f} MWh", delta_color="off")
    k3.metric("Ortalama Düzeltilmiş Rüzgar", f"{avg_cal_speed:.2f} m/s", delta=f"{avg_cal_speed - avg_raw_speed:+.2f} m/s")
    k4.metric("Dinamik Hava Yoğunluğu", f"{df_fc['air_density'].mean():.3f} kg/m³")
    
    st.markdown("---")
    
    _is_saros = "saros" in str(plant_id or "").lower()
    _v2_tab_label = "🔬 RES v2 Duruş & Buzlanma Profili" if _is_saros else "⚡ Üretim Tahmini v2"
    if _is_saros:
        fc_tab_options = [
            "☀️ Hibrit GES Tahmini (RES + GES)",
            _v2_tab_label,
            "🎯 Türbin Bazlı Mikro-Kırılım",
            "🧠 Otomatik Düzeltme & Kalibrasyon Matrisi (MOS)",
            "🧭 Rüzgar Yönü & Sektör Dağılımı",
        ]
    else:
        fc_tab_options = [
            _v2_tab_label,
            "🎯 Türbin Bazlı Mikro-Kırılım",
            "🧠 Otomatik Düzeltme & Kalibrasyon Matrisi (MOS)",
            "🧭 Rüzgar Yönü & Sektör Dağılımı",
        ]
    if st.session_state.get("fc_micro_active_tab") not in fc_tab_options:
        st.session_state["fc_micro_active_tab"] = fc_tab_options[0]
    active_fc_tab = render_horizontal_tabs(
        fc_tab_options,
        key="fc_micro_active_tab"
    )
    st.markdown("<div style='margin-bottom: 14px;'></div>", unsafe_allow_html=True)

    if active_fc_tab == _v2_tab_label:
        from views_forecast.components.tab_forecast_v2 import render_forecast_v2_tab
        render_forecast_v2_tab(
            plant_id=plant_id,
            df_fc=df_fc,
            turbines=turbines,
            turb_wind_dict=turb_wind_dict,
            mapping=mapping,
            curves=curves,
            major_constraints=major_constraints,
            profile_df=v2_profile_df,
            icing_matrix_df=v2_icing_matrix_df,
            df_v2=df_v2_pre,
        )

    elif active_fc_tab == "🎯 Türbin Bazlı Mikro-Kırılım":
        c_sel1, c_sel2 = st.columns([1, 2])
        with c_sel1:
            sel_t = st.selectbox("İncelenecek Türbini Seçiniz:", turbines, key="sel_t_forecast")
        
        t_wind_s = turb_wind_dict[sel_t]
        t_pow_kw = turb_power_dict[sel_t]
        t_mwh = np.sum(t_pow_kw) / 1000.0
        
        with c_sel2:
            st.markdown(f"**{sel_t}** Türbini Toplam Kalibre Üretim: **{t_mwh:,.1f} MWh** | Ortalama Mikro-Rüzgar: **{t_wind_s.mean():.2f} m/s**")
            
        fig_t = make_subplots(specs=[[{"secondary_y": True}]])
        fig_t.add_trace(
            go.Scatter(
                x=df_fc["time"], y=t_pow_kw,
                mode="lines", name=f"{sel_t} Kalibre Güç (kW)",
                line=dict(color="#a855f7", width=2.5),
                hovertemplate="Güç: <b>%{y:,.0f} kW</b><extra></extra>"
            ),
            secondary_y=False
        )
        fig_t.add_trace(
            go.Scatter(
                x=df_fc["time"], y=t_wind_s,
                mode="lines", name=f"{sel_t} Mikro-Rüzgar (m/s)",
                line=dict(color="#38bdf8", width=2, dash="dot"),
                hovertemplate="Mikro-Rüzgar: <b>%{y:.2f} m/s</b><extra></extra>"
            ),
            secondary_y=True
        )
        fig_t.update_layout(
            title=f"{sel_t} Türbini Kalibre Edilmiş Mikro-Rüzgar ve Güç Eğrisi Çıktısı",
            template="plotly_dark",
            margin=dict(l=40, r=40, t=50, b=40),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
        )
        fig_t.update_yaxes(title_text="<b>Güç (kW)</b>", secondary_y=False)
        fig_t.update_yaxes(title_text="<b>Rüzgar Hızı (m/s)</b>", secondary_y=True, showgrid=False)
        st.plotly_chart(fig_t, width="stretch")
        
    elif active_fc_tab == "🧠 Otomatik Düzeltme & Kalibrasyon Matrisi (MOS)":
        st.markdown("#### 🧠 Otomatik Kalibrasyon Katsayıları Isı Haritası (16 Sektör x Hız Binleri)")
        st.caption("Yeşil tonlar geçmişte sahanın tahminden daha yüksek rüzgar aldığı sektörleri (+%), kırmızı tonlar ise daha düşük rüzgar aldığı sektörleri (-%) gösterir. Model bu matrisi kullanarak her saati otomatik düzeltir.")
        
        col_b3_1, col_b3_2 = st.columns([2, 4])
        with col_b3_1:
            if st.button("🔄 Kalibrasyon Matrisini SCADA ile Yeniden Hesapla", key="btn_recalc_bias_tab3", width="stretch"):
                with st.spinner("SCADA gerçekleşmeleri taranıyor ve 2D sapma matrisi güncelleniyor..."):
                    get_or_create_bias_matrix(plant_id, df_scada=df_scada, force_recalc=True)
                st.success("✅ Kalibrasyon matrisi başarıyla güncellendi!")
                st.rerun()
        with col_b3_2:
            st.info("⚡ **Otomatik Öğrenme Aktif:** Yeni SCADA verisi içeri aktarıldığında bu matris otomatik güncellenir. İhtiyaç halinde manuel yenilemek için bu butonu kullanabilirsiniz.")
        
        matrix = get_or_create_bias_matrix(plant_id, df_scada=df_scada)
        sector_names = [
            "K (N)", "K-KD (NNE)", "KD (NE)", "D-KD (ENE)",
            "D (E)", "D-GD (ESE)", "GD (SE)", "G-GD (SSE)",
            "G (S)", "G-GB (SSW)", "GB (SW)", "B-GB (WSW)",
            "B (W)", "B-KB (WNW)", "KB (NW)", "K-KB (NNW)"
        ]
        speed_labels = [f"{b}-{b+1} m/s" for b in range(25)]
        
        pct_matrix = (matrix - 1.0) * 100.0
        
        fig_heat = go.Figure(data=go.Heatmap(
            z=pct_matrix,
            x=speed_labels,
            y=sector_names,
            colorscale="RdYlGn",
            zmid=0,
            text=np.round(pct_matrix, 1),
            texttemplate="%{text:+,.1f}%",
            hovertemplate="Sektör: %{y}<br>Hız: %{x}<br>Düzeltme: <b>%{z:+,.1f}%%</b><extra></extra>"
        ))
        fig_heat.update_layout(
            title="Otomatik Sapma Düzeltme Katsayıları (%) (Sektör x Hız Bini)",
            xaxis_title="Tahmin Edilen Rüzgar Hız Bini (m/s)",
            yaxis_title="Rüzgar Yön Sektörü",
            template="plotly_dark",
            height=600,
            margin=dict(l=40, r=40, t=50, b=40)
        )
        st.plotly_chart(fig_heat, width="stretch")
        
    elif active_fc_tab == "🧭 Rüzgar Yönü & Sektör Dağılımı":
        c_rose1, c_rose2 = st.columns([1, 1])
        with c_rose1:
            fig_rose = go.Figure(go.Barpolar(
                r=df_fc["calibrated_wind_speed"],
                theta=df_fc["wind_direction_100m"],
                marker_color=df_fc["calibrated_wind_speed"],
                marker_colorscale="Turbo",
                opacity=0.8
            ))
            fig_rose.update_layout(
                title="Gelecek Dönem Rüzgar Gülü (Kalibre Edilmiş Hız Dağılımı)",
                template="plotly_dark",
                polar=dict(
                    radialaxis=dict(showticklabels=True, ticks=""),
                    angularaxis=dict(direction="clockwise", rotation=90)
                ),
                margin=dict(l=40, r=40, t=50, b=40)
            )
            st.plotly_chart(fig_rose, width="stretch")
            
        with c_rose2:
            st.markdown("#### 🧭 Saatlik Düzeltme Tablosu")
            df_table = df_fc[["time", "wind_speed_100m", "wind_direction_100m", "calibrated_wind_speed", "correction_pct", "Plant_Power_MWh"]].copy()
            df_table.columns = ["Tarih/Saat", "Ham Rüzgar (m/s)", "Yön (°)", "Kalibre Rüzgar (m/s)", "Düzeltme (%)", "Üretim (MWh)"]
            st.dataframe(
                df_table.set_index("Tarih/Saat").style.format({
                    "Ham Rüzgar (m/s)": "{:.2f}",
                    "Yön (°)": "{:.0f}",
                    "Kalibre Rüzgar (m/s)": "{:.2f}",
                    "Düzeltme (%)": "{:+.1f}%",
                    "Üretim (MWh)": "{:.1f}"
                }),
                width="stretch",
                height=380
            )

    elif active_fc_tab == "☀️ Hibrit GES Tahmini (RES + GES)":
        from views_forecast.components.saros_ges_panel import render_saros_ges_forecast_tab

        _res_arr = (
            df_v2_pre["V2_Realistic_MWh"].to_numpy(dtype=float)
            if (df_v2_pre is not None and not df_v2_pre.empty and "V2_Realistic_MWh" in df_v2_pre.columns)
            else df_fc["Plant_Power_MWh"].to_numpy(dtype=float)
        )
        render_saros_ges_forecast_tab(
            plant_id=plant_id,
            df_fc=df_fc,
            res_hourly_mw=_res_arr,
            forecast_days=forecast_days,
        )

    st.markdown("---")
    st.markdown("### 📘 Metodoloji & Çalışma Prensibi")
    st.caption("Bu sayfa, genel hava durumu tahminlerini doğrudan kullanmak yerine sahaya ve türbinlere özel 3 aşamalı fiziksel ve istatistiki bir süzgeçten geçirerek gerçekçi elektrik üretim projeksiyonu üretir:")

    m_col1, m_col2, m_col3 = st.columns(3)

    with m_col1:
        st.markdown(
            """
            <div style="background-color: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.1); border-radius: 8px; padding: 16px; height: 100%;">
                <h4 style="margin-top:0; color:#38bdf8;">1. Ham Meteoroloji (NWP)</h4>
                <p style="font-size: 0.9rem; line-height: 1.5; color: #cbd5e1;">
                    Küresel hava tahmin modelleri (ECMWF, GFS vb.) atmosferi 5–10 km'lik geniş ızgaralarla (grid) modeller.<br><br>
                    • Santral koordinatları ve 100m göbek yüksekliğindeki rüzgar hızı, yönü, sıcaklık ve basınç ham olarak çekilir.<br>
                    • Ancak bu geniş modeller sahanın yerel tepe, vadi, mikroklima ve pürüzlülük etkilerini tek başına çözemez.
                </p>
            </div>
            """,
            unsafe_allow_html=True
        )

    with m_col2:
        st.markdown(
            """
            <div style="background-color: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.1); border-radius: 8px; padding: 16px; height: 100%;">
                <h4 style="margin-top:0; color:#a855f7;">2. MOS & Bias Kalibrasyonu</h4>
                <p style="font-size: 0.9rem; line-height: 1.5; color: #cbd5e1;">
                    <b>MOS (Model Output Statistics)</b>, ham hava tahmini ile türbinlerin SCADA'da <b>gerçekte ölçtüğü rüzgar</b> arasındaki sistematik sapmaları giderir.<br><br>
                    • Santralin geçmiş SCADA hafızası taranarak 16 rüzgar yönü ve hız dilimlerinde modelin sapma eğilimleri (bias) belirlenir.<br>
                    • Ham tahmin, sahanın gerçek karakteristiğine göre otomatik olarak kalibre edilir (+/- %).
                </p>
            </div>
            """,
            unsafe_allow_html=True
        )

    with m_col3:
        st.markdown(
            """
            <div style="background-color: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.1); border-radius: 8px; padding: 16px; height: 100%;">
                <h4 style="margin-top:0; color:#22c55e;">3. Mikro Dağıtım & Üretim (MWh)</h4>
                <p style="font-size: 0.9rem; line-height: 1.5; color: #cbd5e1;">
                    Kalibre edilmiş santral rüzgarı, her bir türbin için ayrı ayrı elektrik enerjisine dönüştürülür.<br><br>
                    • <b>Wake (Gölgeleme) Etkisi:</b> Rüzgar yönüne göre öndeki türbinlerin arkadakilere verdiği hız kaybı konumsal oranlarla dağıtılır.<br>
                    • <b>Güç Eğrisi & Yoğunluk:</b> Her türbinin anlık hava yoğunluğuna göre düzeltilmiş üretici güç eğrisi üzerinden saatlik net üretim (MWh) hesaplanır.
                </p>
            </div>
            """,
            unsafe_allow_html=True
        )

    try:
        from utils.state_manager import release_os_memory
        release_os_memory()
    except Exception:
        pass

