"""
Tab 1: Rüzgar ve Üretim Gülü (Production & Frequency Wind Rose)
"""
import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from theme import render_section_header


def render_rose_tab(
    df_scada: pd.DataFrame,
    time_col: str,
    power_col: list,
    dir_col: str,
    temp_col: str,
    min_date,
    max_date,
    min_t: float,
    max_t: float
) -> None:
    """Renders Wind Rose and Production Rose tab."""
    sector_angles = np.linspace(0, 337.5, 16)

    # ---------- ÜST KONTROL POP-UP / SEÇİM MENÜSÜ ----------
    col_ctrl1, col_ctrl2 = st.columns([1.2, 2.8])

    with col_ctrl1:
        with st.popover("⚙️ Wind Rose Tipi, Tarih ve Sıcaklık Filtreleri", width="stretch"):
            st.markdown("### 🌹 Grafikler Arası Geçiş")
            rose_type = st.radio(
                "Görüntülenecek Analiz Türü:",
                ["Production Rose (Üretim Dağılımı)", "Frequency Rose (Esiş Sıklığı)"],
                index=0
            )
            st.markdown("---")
            st.markdown("### 📅 Hızlı Ay Seçimi (Tek Tık)")
            months_tr = ["Tümü (Tüm Yıl)", "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
            selected_quick_month = st.selectbox("Aya Göre Hızlı Filtrele:", months_tr, index=0)
            
            from utils.date_filter_store import clamp_date_range
            default_rose_dates = clamp_date_range(
                (st.session_state.get('global_start_date', min_date), st.session_state.get('global_end_date', max_date)),
                min_date,
                max_date,
            )
            date_range = st.date_input(
                "Tarih Aralığı Seçiniz:",
                value=default_rose_dates,
                min_value=min_date,
                max_value=max_date
            )
            
            st.markdown("---")
            st.markdown("### 🌡️ Sıcaklık Aralığı Filtresi")
            temp_range = st.slider(
                "Sıcaklık Aralığı (°C):",
                min_value=min_t,
                max_value=max_t,
                value=(min_t, max_t),
                step=1.0
            )

    # 1. Hızlı Ay + Manuel Tarih + Sıcaklık Filtresi (Vektörel maske — gereksiz .copy() olmadan)
    _mask = pd.Series(True, index=df_scada.index)
    if selected_quick_month != "Tümü (Tüm Yıl)":
        m_idx = months_tr.index(selected_quick_month)
        _mask &= (df_scada[time_col].dt.month == m_idx)

    if isinstance(date_range, tuple) and len(date_range) == 2:
        start_d, end_d = date_range
        _ts_s = pd.Timestamp(start_d)
        _ts_e = pd.Timestamp(end_d) + pd.Timedelta(days=1)
        _mask &= (df_scada[time_col] >= _ts_s) & (df_scada[time_col] < _ts_e)
    else:
        start_d, end_d = min_date, max_date

    if temp_col and temp_col in df_scada.columns:
        _mask &= (df_scada[temp_col] >= temp_range[0]) & (df_scada[temp_col] <= temp_range[1])

    df_scada_rose = df_scada[_mask]

    with col_ctrl2:
        is_prod = "Production Rose" in rose_type
        current_label = "Sektörel Üretim (Radar) Izgarası (MWh)" if is_prod else "Sektörel Esiş Sıklığı (Radar) Izgarası (%)"
        st.markdown(f"#### 🧭 Şu an Aktif: **{current_label}**")
        st.caption(f"📅 Ay / Dönem: **{selected_quick_month}** ({start_d} - {end_d}) · 🌡️ Sıcaklık: **{temp_range[0]:.0f}°C — {temp_range[1]:.0f}°C** · Filtrelenen Veri: **{len(df_scada_rose):,} satır**")

    # ---------- TÜRBİN SEÇİMİ ----------
    all_turbines = sorted(df_scada_rose['Turbine'].dropna().unique().tolist()) if 'Turbine' in df_scada_rose.columns else []
    _sel_key = "rose_radar_turb_selector"
    if st.session_state.pop("_pending_reset_rose_radar", False):
        st.session_state[_sel_key] = list(all_turbines)
    elif _sel_key in st.session_state:
        _valid_prev = [t for t in st.session_state[_sel_key] if t in all_turbines]
        if len(_valid_prev) != len(st.session_state[_sel_key]):
            st.session_state[_sel_key] = _valid_prev if _valid_prev else list(all_turbines)

    col_t1, col_t2 = st.columns([4, 1])
    with col_t1:
        selected_turbines = st.multiselect(
            "Görüntülenecek Türbinler:",
            options=all_turbines,
            default=all_turbines,
            key=_sel_key
        )
    with col_t2:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("Tümünü Seç / Sıfırla", key="rose_radar_reset_btn", width="stretch"):
            st.session_state["_pending_reset_rose_radar"] = True
            st.rerun()

    if not selected_turbines or df_scada_rose.empty:
        if df_scada_rose.empty and st.session_state.get('active_filter_mode') == '24h':
            st.warning("⚠️ Son 24 saate ait veri bulunamamaktadır.")
        elif df_scada_rose.empty:
            st.warning("Seçilen filtrelerde SCADA verisi bulunamadı.")
        else:
            st.warning("Lütfen en az bir türbin seçiniz.")
        return

    if not dir_col or dir_col not in df_scada_rose.columns:
        st.warning("SCADA verisinde Rüzgar Yönü (Wind Direction) sütunu bulunamadı.")
        return

    render_section_header(f"🧭 {current_label}")
    st.markdown("""
    <div style="background: #f8fafc; border-left: 4px solid #10b981; padding: 10px 16px; border-radius: 6px; margin-bottom: 15px; font-size: 13px; color: #1e293b;">
        🧭 <strong>16 Sektör Polar Üretim & Wake Gölgeleme Izgarası:</strong>
        Her türbinin 16 pusula yönündeki üretim enerjisini (MWh) veya esiş sıklığını (%) yan yana polar radar diyagramlarıyla inceleyin.
        Önünde başka türbin olan veya tepe/vadi arkasında kalan yönlerdeki üretim daralmalarını anında kıyaslayın.
    </div>
    """, unsafe_allow_html=True)

    sectors_16_angles = np.linspace(0, 360, 16, endpoint=False)
    sectors_16_labels = ['K', 'KKY', 'KD', 'DKD', 'D', 'DGD', 'GD', 'GGD', 'G', 'GGB', 'GB', 'BGB', 'B', 'BNB', 'KB', 'KNB']
    _mapping = st.session_state.get('pc_mapping', {})

    # Tek geçişli vektörel 16-sektör agregasyonu (RAM dostu, döngüde filtreleme yok)
    p_col = power_col[0] if power_col else None
    if is_prod and p_col and p_col in df_scada_rose.columns:
        _df_valid = df_scada_rose[['Turbine', dir_col, p_col]].dropna(subset=[dir_col, p_col])
        if not _df_valid.empty:
            _sec_all = (np.floor((_df_valid[dir_col].to_numpy(dtype=float) % 360.0 + 11.25) / 22.5).astype(int) % 16)
            _val_all = (
                pd.DataFrame({
                    'Turbine': _df_valid['Turbine'].to_numpy(),
                    'Sec_Idx': _sec_all,
                    'Val': _df_valid[p_col].to_numpy(dtype=float),
                })
                .groupby(['Turbine', 'Sec_Idx'])['Val']
                .sum() * (10.0 / 60.0) / 1000.0
            )
        else:
            _val_all = pd.Series(dtype=float)
    else:
        _df_valid = df_scada_rose[['Turbine', dir_col]].dropna(subset=[dir_col])
        if not _df_valid.empty:
            _sec_all = (np.floor((_df_valid[dir_col].to_numpy(dtype=float) % 360.0 + 11.25) / 22.5).astype(int) % 16)
            _val_all = (
                pd.DataFrame({
                    'Turbine': _df_valid['Turbine'].to_numpy(),
                    'Sec_Idx': _sec_all,
                })
                .groupby(['Turbine', 'Sec_Idx'])
                .size()
            )
        else:
            _val_all = pd.Series(dtype=float)

    _has_turbines = set(_val_all.index.get_level_values(0).unique()) if not _val_all.empty else set()
    cols_wnd = st.columns(3)
    for idx, t_name in enumerate(selected_turbines):
        with cols_wnd[idx % 3]:
            if t_name not in _has_turbines:
                st.caption(f"{t_name} için yön verisi yok.")
                continue

            sec_series = _val_all.loc[t_name]
            raw_vals = [float(sec_series.get(i, 0.0)) for i in range(16)]

            if is_prod:
                total_mwh = sum(raw_vals)
                r_values = raw_vals
                fill_col = 'rgba(16, 185, 129, 0.25)'
                line_col = '#10b981'
                badge_text = f"<b>Top: {total_mwh:,.0f} MWh</b>"
                badge_bg = "#ecfdf5"
                hover_tpl = "%{theta}°: <b>%{r:,.1f} MWh</b><extra></extra>"
            else:
                total_recs = int(sum(raw_vals))
                r_values = [(v / total_recs * 100.0) if total_recs > 0 else 0.0 for v in raw_vals]
                fill_col = 'rgba(0, 123, 192, 0.22)'
                line_col = '#007BC0'
                badge_text = f"<b>{total_recs:,} kayıt</b>"
                badge_bg = "#eff6ff"
                hover_tpl = "%{theta}°: <b>%{r:.1f}%</b><extra></extra>"

            r_closed = r_values + [r_values[0]]
            theta_closed = list(sectors_16_angles) + [sectors_16_angles[0]]
            pc_label = _mapping.get(t_name, '')
            title_suffix = f" <span style='font-size:11px;color:#64748b;'>({pc_label})</span>" if pc_label else ""

            fig_wnd = go.Figure()
            fig_wnd.add_trace(go.Scatterpolar(
                r=r_closed,
                theta=theta_closed,
                mode='lines',
                fill='toself',
                fillcolor=fill_col,
                line=dict(color=line_col, width=2.5),
                hovertemplate=hover_tpl
            ))

            fig_wnd.update_layout(
                title=dict(
                    text=f"<b>{t_name}</b>{title_suffix}",
                    x=0.05, y=0.96
                ),
                annotations=[
                    dict(
                        x=0.98, y=1.12, xref="paper", yref="paper",
                        text=badge_text,
                        showarrow=False,
                        font=dict(color=line_col, size=11),
                        bgcolor=badge_bg, bordercolor=line_col, borderwidth=1, borderpad=3
                    )
                ],
                polar=dict(
                    radialaxis=dict(visible=True, showticklabels=False, autorange=True),
                    angularaxis=dict(
                        direction="clockwise",
                        rotation=90,
                        tickmode='array',
                        tickvals=sectors_16_angles,
                        ticktext=sectors_16_labels
                    )
                ),
                height=300,
                margin=dict(l=35, r=35, t=45, b=30),
                showlegend=False
            )
            st.plotly_chart(fig_wnd, width="stretch")

            if st.button(f"🔍 {t_name} Wake Simülatörüne Git ➔", key=f"btn_nav_rose_wake_{t_name}", width="stretch"):
                st.session_state['ruzgar_active_tab_nav'] = "🗺️ Topoğrafik Harita & Dinamik Wake Simülatörü [Deneysel Model]"
                st.session_state['sel_prof_turb'] = t_name
                st.session_state['sim_include_terrain'] = True
                st.rerun()
