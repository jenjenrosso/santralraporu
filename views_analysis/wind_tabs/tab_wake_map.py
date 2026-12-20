"""
Tab 5: Topoğrafik Harita & Dinamik Wake Simülatörü [Deneysel Jensen Modeli]

Fiziksel hesaplama motoru `calculators/wake_simulator.py`, harita ve enkesit
grafikleri `views_analysis/wind_tabs/wake_map_charts.py` modüllerine ayrıştırılmıştır.
"""
import logging
import pandas as pd
import streamlit as st

from config.plant_registry import get_default_plant_id
from theme import render_metric_card
from calculators.wake_simulator import (
    C16_SHORT,
    build_turbine_geo_df,
    compass_sector_index,
    compute_dominant_wind_directions,
    compute_terrain_loss_by_turbine,
    run_jensen_wake_simulation,
)
from views_analysis.wind_tabs.wake_map_charts import (
    render_gis_wake_map,
    render_terrain_cross_section_and_radars,
    render_wake_methodology_expander,
)

logger = logging.getLogger(__name__)


def _wake_efficiency_pct(gross_power_kw, net_power_kw):
    """Santral wake verimi (%); brüt potansiyel 0/geçersizse NaN döner (yanıltıcı %100 değil)."""
    try:
        g = float(gross_power_kw)
        n = float(net_power_kw)
    except (TypeError, ValueError):
        return float("nan")
    if pd.isna(g) or pd.isna(n) or g <= 0:
        return float("nan")
    return (n / g) * 100.0


@st.dialog("🌪️ Filo Topoğrafik & Wake Etkisi [Deneysel Model]", width="large")
def _open_topo_wake_grid_dialog(
    df_scada: pd.DataFrame,
    plant_meta: dict,
    active_plant: str,
    wind_speed_col: list,
    dir_col: str,
) -> None:
    """Filo Topoğrafik & Wake Etkisi ızgarasını açılır pencere (pop-up) içinde açar."""
    from views_analysis.filo_tabs.tab_wake_grid import render_wake_grid
    render_wake_grid(
        df_scada_raw=df_scada,
        plant_meta=plant_meta,
        active_plant=active_plant,
        wind_col=wind_speed_col if isinstance(wind_speed_col, list) else ([wind_speed_col] if wind_speed_col else []),
        d_col=dir_col,
    )


def render_wake_map_tab(
    df_scada: pd.DataFrame,
    time_col: str,
    power_col: list,
    wind_speed_col: list,
    dir_col: str,
) -> None:
    """Renders Interactive GIS Map & Dynamic Jensen Wake Simulator."""
    meta_all_gis = st.session_state.get('turbine_metadata', {})
    active_plant_gis = st.session_state.get('selected_plant') or get_default_plant_id()
    plant_meta_gis = meta_all_gis.get(active_plant_gis, {})

    c_intro, c_popup = st.columns([0.74, 0.26])
    with c_intro:
        st.markdown("""
        <div style='background: #f8fafc; border-left: 4px solid #10b981; padding: 12px 18px; border-radius: 6px; margin-bottom: 15px; font-size: 13.5px; color: #1e293b;'>
            🗺️ <strong>İnteraktif GIS Haritası & N.O. Jensen Dinamik Wake (İz Etkisi) Simülatörü:</strong><br>
            Santralin gerçek coğrafi koordinatları ve rakım bilgileri üzerinde <strong>rüzgar yönünü dinamik olarak çevirerek</strong>
            hangi türbinin arkasında <strong>wake (iz gölgesi)</strong> oluştuğunu, hangi komşu türbinin rüzgarını kestiğini ve santral bazındaki <strong>efektif hız & güç kayıplarını</strong> canlı simülasyonla izleyin.
        </div>
        """, unsafe_allow_html=True)
    with c_popup:
        st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
        if st.button(
            "🌪️ Topoğrafik & Wake Etkisi\n[Filo Izgarası Pop-up]",
            key="btn_open_topo_wake_grid_popup",
            width="stretch",
            type="primary",
            disabled=not bool(plant_meta_gis),
            help="Her türbinin arazi enkesiti, 360° çevre radar kotu ve sektörel türbülans gülünü açılır pencerede inceleyin.",
        ):
            _open_topo_wake_grid_dialog(
                df_scada=df_scada,
                plant_meta=plant_meta_gis,
                active_plant=active_plant_gis,
                wind_speed_col=wind_speed_col,
                dir_col=dir_col,
            )

    if not plant_meta_gis:
        st.warning(f"Seçili santral (`{active_plant_gis}`) için coğrafi koordinat verisi bulunamadı.")
        return

    pc_curves = st.session_state.get('pc_curves', {})
    pc_mapping = st.session_state.get('pc_mapping', {})
    if not pc_curves:
        try:
            from data_processor import load_power_curve_master
            m_all, c_all = load_power_curve_master()
            pc_curves = c_all
            if not pc_mapping and active_plant_gis in m_all:
                pc_mapping = m_all[active_plant_gis]
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] render_wake_map_tab: %s", e)

    df_turb_geo, center_lat, center_lon = build_turbine_geo_df(plant_meta_gis, active_plant_gis, pc_mapping)
    gis_turbs = df_turb_geo['Turbine'].tolist()

    p1_dir_deg, p2_dir_deg = compute_dominant_wind_directions(df_scada, dir_col, power_col)
    p1_label = f"🏔️ 1. Hakim ({p1_dir_deg}° {C16_SHORT[compass_sector_index(p1_dir_deg)]})"
    p2_label = f"🌊 2. Hakim ({p2_dir_deg}° {C16_SHORT[compass_sector_index(p2_dir_deg)]})"
    manual_label = "🎛️ Manuel Açı"

    c_sim1, c_sim2, c_sim3 = st.columns([1.8, 1.3, 1.1])
    with c_sim1:
        st.markdown("<p style='font-size: 13px; font-weight: 700; color: #1e293b; margin: 0 0 4px 0;'>🧭 Rüzgar Yönü Modu:</p>", unsafe_allow_html=True)
        dir_mode_sel = st.radio(
            "Yön Seçimi:", [p1_label, p2_label, manual_label],
            index=0, horizontal=True, key="radio_dominant_dir_mode", label_visibility="collapsed",
        )
        if dir_mode_sel == p1_label:
            sim_wind_dir = p1_dir_deg
            st.slider("Açı:", min_value=0, max_value=360, value=p1_dir_deg, step=5, disabled=True, key="sim_dir_locked_1", label_visibility="collapsed")
        elif dir_mode_sel == p2_label:
            sim_wind_dir = p2_dir_deg
            st.slider("Açı:", min_value=0, max_value=360, value=p2_dir_deg, step=5, disabled=True, key="sim_dir_locked_2", label_visibility="collapsed")
        else:
            sim_wind_dir = st.slider(
                "Açı:", min_value=0, max_value=360,
                value=st.session_state.get('sim_wind_dir_manual', p1_dir_deg),
                step=5, key="sim_wind_dir_slider_manual", label_visibility="collapsed",
                help="Rüzgarın geliş açısını elle serbestçe değiştirerek türbinlerin wake gölgelerini anlık çevirin.",
            )
            st.session_state['sim_wind_dir_manual'] = sim_wind_dir

        active_sector_str = C16_SHORT[compass_sector_index(sim_wind_dir)]
        dom_badge = ""
        if sim_wind_dir == p1_dir_deg:
            dom_badge = " <span style='color: #16a34a; font-weight: 700;'>(⚡ 1. Ana Üretim Yönü)</span>"
        elif sim_wind_dir == p2_dir_deg:
            dom_badge = " <span style='color: #0284c7; font-weight: 700;'>(🌊 2. Ana Üretim Yönü)</span>"
        st.markdown(f"<div style='font-size: 12px; color: #475569;'>🧭 Seçili Yön: <strong>{sim_wind_dir}° ({active_sector_str})</strong>{dom_badge}</div>", unsafe_allow_html=True)

    with c_sim2:
        sim_wind_speed = st.slider(
            "🌬️ Serbest Rüzgar Hızı (v₀ m/s):",
            min_value=3.0, max_value=25.0, value=10.0, step=0.5,
            key="sim_wind_speed_slider",
            help="Santralin dışından gelen engelsiz serbest rüzgar hızı.",
        )

    with c_sim3:
        show_wake_cones = st.checkbox("🔴 Wake Gölgelerini Göster", value=True, key="sim_show_cones")
        show_wake_lines = st.checkbox("⚡ Etkileşim Oklarını Göster", value=True, key="sim_show_lines")
        include_terrain = st.checkbox("🏔️ Topoğrafik Engeli Dahil Et", value=True, key="sim_include_terrain", help="Önünde türbin olmasa dahi vadi, çanak ve dağ sırtı kaynaklı topoğrafik rüzgar gölgelenmesini (Terrain Blockage) SCADA mikro-yerleşim verisiyle modeller.")

    terrain_loss_dict = compute_terrain_loss_by_turbine(df_scada, time_col, wind_speed_col, dir_col, sim_wind_dir) if include_terrain else {}
    df_sim, wake_interaction_lines, gross_power_kw, net_power_kw, missing_pc_warnings = run_jensen_wake_simulation(
        df_turb_geo=df_turb_geo,
        sim_wind_dir=sim_wind_dir,
        sim_wind_speed=sim_wind_speed,
        pc_curves=pc_curves,
        terrain_loss_dict=terrain_loss_dict,
        include_terrain=include_terrain,
    )

    if missing_pc_warnings:
        st.warning(f"⚠️ **Eksik Resmi Güç Eğrisi Uyarısı:** `{', '.join(sorted(missing_pc_warnings))}` için resmi üretici güç eğrisi bulunamadı. Kullanıcı talimatı gereğince otomatik yapay doldurma yapılmamış, üretim 0 kW olarak bırakılmıştır.")

    wake_loss_kw = max(0.0, gross_power_kw - net_power_kw)
    wake_loss_pct = (wake_loss_kw / gross_power_kw * 100.0) if gross_power_kw > 0 else 0.0
    farm_wake_efficiency = _wake_efficiency_pct(gross_power_kw, net_power_kw)

    st.markdown("<br>", unsafe_allow_html=True)
    col_wk1, col_wk2, col_wk3, col_wk4 = st.columns(4)
    with col_wk1:
        render_metric_card("Brüt Potansiyel (Wake Yok)", f"{gross_power_kw/1000.0:,.1f}", "MW", "blue")
    with col_wk2:
        render_metric_card("Net Üretim (Wake Dahil)", f"{net_power_kw/1000.0:,.1f}", "MW", "green")
    with col_wk3:
        render_metric_card("Santral Wake Kaybı", f"{wake_loss_kw/1000.0:,.1f} MW", f"%{wake_loss_pct:.1f} Kayıp", "red" if wake_loss_pct > 10 else "orange")
    with col_wk4:
        _eff_disp = f"%{farm_wake_efficiency:.1f}" if pd.notna(farm_wake_efficiency) else "—"
        render_metric_card("Santral Wake Verimi", _eff_disp, f"Etkilenen: {int((df_sim['Deficit_Pct'] > 2).sum())} Türbin", "purple")

    render_gis_wake_map(
        df_turb_geo=df_sim,
        wake_interaction_lines=wake_interaction_lines,
        center_lat=center_lat,
        center_lon=center_lon,
        sim_wind_dir=sim_wind_dir,
        sim_wind_speed=sim_wind_speed,
        active_sector_str=active_sector_str,
        active_plant_gis=active_plant_gis,
        show_wake_cones=show_wake_cones,
        show_wake_lines=show_wake_lines,
    )

    render_terrain_cross_section_and_radars(
        df_scada=df_scada,
        df_turb_geo=df_sim,
        wind_speed_col=wind_speed_col,
        dir_col=dir_col,
        sim_wind_dir=sim_wind_dir,
        active_sector_str=active_sector_str,
        gis_turbs=gis_turbs,
    )

    render_wake_methodology_expander()
