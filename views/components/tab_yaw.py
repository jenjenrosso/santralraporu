import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import plotly.express as px
from plotly.subplots import make_subplots
import matplotlib.pyplot as plt
import datetime
import json
from theme import render_section_header, render_metric_card
from data_processor import calculate_fleet_spatial_yaw_misalignment
import logging
from config.plant_registry import get_default_plant_id
logger = logging.getLogger(__name__)

from domain.tab_context import PerformanceTabContext


@st.cache_data(ttl=600, max_entries=4, show_spinner=False)
def _yaw_direction_pivot_cached(df_act, t_col_name, abs_dir_col_name):
    """Türbin × zaman yön pivotu (pahalı pivot_table önbelleklidir)."""
    return df_act.pivot_table(index=t_col_name, columns='Turbine', values=abs_dir_col_name)


def render(**kwargs):
    ctx = PerformanceTabContext.from_kwargs(**kwargs)
    df_scada_filtered = ctx.df_scada_filtered
    df_scada_raw = ctx.df_scada_raw
    df_event_raw = ctx.df_event_raw
    df_event_filtered = ctx.df_event_filtered
    turbines = ctx.turbines
    wind_col = ctx.wind_col
    power_col = ctx.power_col
    temp_col = ctx.temp_col
    dir_col = ctx.dir_col
    time_col = ctx.time_col
    start_date = ctx.start_date
    end_date = ctx.end_date
    plant_meta = ctx.plant_meta
    use_density = ctx.use_density
    active_plant = ctx.active_plant
    turb_dev_map = ctx.turb_dev_map
    model_champions = ctx.model_champions
    model_turb_map = ctx.model_turb_map
    all_champions = ctx.all_champions
    rated_kw_default = ctx.rated_kw_default
    rated_mw_default = ctx.rated_mw_default
    period_hours = ctx.period_hours
    p_col = ctx.p_col
    w_col = ctx.w_col
    _mapping = ctx._mapping
    pc_mapping = ctx.pc_mapping

    # Bağıl ve Mutlak Rüzgar Yönü Sütunlarını Tespit Et
    rel_dir_cols = [c for c in df_scada_filtered.columns if 'relative' in c.lower() or 'bağıl' in c.lower() or 'yaw error' in c.lower() or 'misalignment' in c.lower()]
    rel_dir_col_name = rel_dir_cols[0] if rel_dir_cols else None

    abs_dir_cols = [c for c in df_scada_filtered.columns if 'absolute' in c.lower() or 'mutlak' in c.lower() or ('winddir' in c.lower() and 'rel' not in c.lower())]
    abs_dir_col_name = abs_dir_cols[0] if abs_dir_cols else (dir_col[0] if dir_col else None)

    if not rel_dir_col_name and not abs_dir_col_name:
        st.warning('⚠️ SCADA verisinde Rüzgar Yönü / Sapma (WindDir Relative veya Absolute) sütunları bulunamadı.')
        return

    _mapping = st.session_state.get('pc_mapping', {})
    active_p = active_plant or st.session_state.get('selected_plant') or get_default_plant_id()

    # Meta veriyi güvenceye al
    p_meta = plant_meta
    if not p_meta or not isinstance(p_meta, dict):
        p_meta = st.session_state.get('turbine_metadata', {}).get(active_p, {})
    if not p_meta:
        try:
            from config.data_paths import oku_ortak as _dp_ortak_y
            with open(str(_dp_ortak_y('turbine_metadata.json')), 'r', encoding='utf-8') as f_m:
                p_meta = json.load(f_m).get(active_p, {})
        except Exception:
            p_meta = {}

    from utils.column_resolver import resolve_columns
    _yaw_cols = resolve_columns(df_scada_filtered, active_p)
    w_col_name = w_col or (wind_col[0] if wind_col else (_yaw_cols['wind'][0] if _yaw_cols['wind'] else 'WindSpeed_ms'))
    p_col_name = p_col or (power_col[0] if power_col else (_yaw_cols['power'][0] if _yaw_cols['power'] else 'ActivePower_kW'))
    t_col_name = time_col or (_yaw_cols['time'][0] if _yaw_cols['time'] else 'PCTimeStamp')

    # TEK GÖRÜNÜM: filo sıralaması
    with st.container():
        st.markdown("""
        <div style='background: #f8fafc; border: 1px solid #e2e8f0; border-left: 4px solid #007BC0; padding: 12px 16px; border-radius: 8px; font-size: 13px; color: #0f172a; margin-bottom: 15px;'>
            <b>🗺️ Coğrafi En Yakın Komşu (k-NN) Kümeleme Metodolojisi:</b> 
            Rüzgar santrali arazisinde tepe sırtları ve vadi boğazları sebebiyle rüzgar yönü santralin bir ucundan diğerine doğal olarak 3°–6° dönebilir (Wind Veer). 
            Tüm türbinleri tek bir genel referans türbine göre kıyaslamak yerine; her türbin <b>enlem ve boylam koordinatlarına göre en yakın 3 komşusuyla (3-NN)</b> zaman-senkron olarak eşleştirilir. 
            Komşuların medyan açı sapması alınarak, tek bir komşunun arızalı olma riski filtrelenir ve türbinin <b>gerçek mekanik rüzgar gülü / pusula montaj kaçıklığı</b> nokta atışıyla tespit edilir.
        </div>
        """, unsafe_allow_html=True)

        # Kontroller
        c_f1, c_f2, c_f3, c_f4 = st.columns([1.8, 1.0, 1.0, 1.0])
        with c_f1:
            knn_choice = st.radio(
                "Komşuluk Yöntemi:",
                options=["🏆 3 En Yakın Komşunun Medyanı (Robust Kümeleme - Önerilen)", "📍 En Yakın 1 Komşu (1-NN)"],
                index=0,
                horizontal=True,
                key="fleet_yaw_knn_mode"
            )
            k_val = 3 if "3" in knn_choice else 1
        with c_f2:
            f_w_min = st.number_input("Min Rüzgar (m/s):", min_value=3.0, max_value=15.0, value=4.0, step=0.5, key="fleet_yaw_w_min")
        with c_f3:
            f_w_max = st.number_input("Max Rüzgar (m/s):", min_value=8.0, max_value=25.0, value=12.0, step=0.5, key="fleet_yaw_w_max")
        with c_f4:
            f_p_min = st.number_input("Min Güç (kW):", min_value=0.0, max_value=500.0, value=50.0, step=25.0, key="fleet_yaw_p_min")

        # Hesaplama
        df_fleet_yaw, extra_geo = calculate_fleet_spatial_yaw_misalignment(
            df_scada=df_scada_filtered,
            plant_meta=p_meta,
            wind_col=w_col_name,
            power_col=p_col_name,
            abs_dir_col=abs_dir_col_name,
            time_col=t_col_name,
            w_min=f_w_min,
            w_max=f_w_max,
            p_min=f_p_min,
            k_neighbors=k_val,
            vane_col=rel_dir_col_name
        )

        if df_fleet_yaw.empty:
            st.warning("⚠️ Seçilen filtrelerde veya koordinat meta verisinde yeterli aktif üretim verisi bulunamadı.")
        else:
            # KPI Metrik Kartları (>15° ofset sınıfı aerodinamik kritik sayılmaz:
            # fonksiyonun kendi kararı — ölçüm/pusula kayması, kayıp yazılmaz)
            n_critical = int(df_fleet_yaw['Status'].str.contains('🔴').sum())
            n_offset = int(df_fleet_yaw['Status'].str.contains('🟣').sum())
            n_warning = int(df_fleet_yaw['Status'].str.contains('🟡').sum())
            n_ideal = int(df_fleet_yaw['Status'].str.contains('🟢').sum())
            _phys = df_fleet_yaw[~df_fleet_yaw['Status'].str.contains('🟣|⚪', regex=True)]
            worst_row = _phys.iloc[0] if not _phys.empty else df_fleet_yaw.iloc[0]
            worst_is_offset = bool('🟣' in worst_row['Status'] or '⚪' in worst_row['Status'])

            render_section_header("📊 Filo Coğrafi Yaw Sapması Özet Göstergeleri")
            kpi1, kpi2, kpi3, kpi4 = st.columns(4)
            with kpi1:
                render_metric_card(
                    "Kritik Sapma (5° – 15°)",
                    f"{n_critical} Türbin",
                    f"Acil Kalibrasyon Gerektirir · Ofset sınıfı (>15°, ölçüm kayması): {n_offset} adet",
                    "red" if n_critical > 0 else "green"
                )
            with kpi2:
                render_metric_card(
                    "Hafif Sapma (2.0° - 5.0°)",
                    f"{n_warning} Türbin",
                    "İlk Bakımda Kontrol Edilmeli",
                    "orange" if n_warning > 0 else "green"
                )
            with kpi3:
                render_metric_card(
                    "İdeal Hizalama (<2.0°)",
                    f"{n_ideal} Türbin",
                    "Mükemmel Aerodinamik Uyum",
                    "green"
                )
            with kpi4:
                render_metric_card(
                    "En Yüksek Sapma (Lider)" if not worst_is_offset else "En Yüksek Ofset (Ölçüm)",
                    f"{worst_row['Turbine']}: {worst_row['Spatial_Yaw_Bias']:+.1f}°",
                    f"Önerilen PLC Ofseti: {worst_row['Rec_PLC_Offset']:+.1f}°" if not worst_is_offset else "Pusula/enkoder kayması — üretim kaybı yazılmaz",
                    "red" if worst_row['Abs_Yaw_Bias'] >= 5.0 and not worst_is_offset else "orange"
                )

            st.markdown("<br>", unsafe_allow_html=True)

            # İki Kolonlu Görselleştirme: Sıralama Çubuk Grafiği + Santral Haritası
            col_chart_left, col_chart_right = st.columns([1.1, 1.0])

            with col_chart_left:
                render_section_header("📈 Filo Yaw Sapması Liderlik Sıralaması (En Çoktan En Aza)")

                # Çubuk grafik için sıralama: Plotly yatayda alttan yukarı çizdiği için tersten sıralıyoruz
                df_bar = df_fleet_yaw.sort_values('Abs_Yaw_Bias', ascending=True).copy()
                def _get_color_from_status(s):
                    if '🔴' in str(s): return '#EF4444'
                    if '🟡' in str(s): return '#F59E0B'
                    if '🟣' in str(s): return '#a855f7'
                    if '⚪' in str(s): return '#9ca3af'
                    return '#10B981'
                
                bar_colors = [_get_color_from_status(s) for s in df_bar['Status']]

                fig_bar = go.Figure()
                fig_bar.add_trace(go.Bar(
                    x=df_bar['Spatial_Yaw_Bias'],
                    y=df_bar['Turbine'],
                    orientation='h',
                    marker_color=bar_colors,
                    customdata=np.stack((
                        df_bar['Nearest_Turbine'],
                        df_bar['Nearest_Dist_m'],
                        df_bar['Rec_PLC_Offset'],
                        df_bar['Neighbors_Detail']
                    ), axis=-1),
                    hovertemplate=(
                        "<b>%{y}</b><br>"
                        "Statik Yaw Sapması: <b>%{x:+.2f}°</b><br>"
                        "En Yakın Komşu: %{customdata[0]} (%{customdata[1]:.0f}m)<br>"
                        "Önerilen PLC Ofseti: <b>%{customdata[2]:+.2f}°</b><br>"
                        "<i>Komşuluk: %{customdata[3]}</i><extra></extra>"
                    )
                ))

                # Tolerans çizgileri (±2° ve ±5°)
                fig_bar.add_vline(x=0.0, line_width=2, line_color="#0F2D59", line_dash="solid")
                fig_bar.add_vline(x=2.0, line_width=1.5, line_color="#F59E0B", line_dash="dash")
                fig_bar.add_vline(x=-2.0, line_width=1.5, line_color="#F59E0B", line_dash="dash")
                fig_bar.add_vline(x=5.0, line_width=1.5, line_color="#EF4444", line_dash="dot")
                fig_bar.add_vline(x=-5.0, line_width=1.5, line_color="#EF4444", line_dash="dot")

                fig_bar.update_layout(
                    height=max(480, len(df_bar) * 22),
                    margin=dict(l=60, r=30, t=30, b=40),
                    xaxis=dict(
                        title="<b>Statik Yaw Sapması (Derece)</b><br><span style='font-size:10px; color:#64748b;'>🟢 &lt;2° İdeal | 🟡 2°–5° Hafif | 🔴 5°–15° Kritik | 🟣 &gt;15° Yön Sensörü Sapması | ⚪ Çelişkili / Gürültülü Veri</span>",
                        zeroline=True,
                        zerolinecolor="#94a3b8"
                    ),
                    yaxis=dict(
                        title="",
                        tickfont=dict(size=11, family="Arial-Bold")
                    ),
                    plot_bgcolor="#FFFFFF",
                    paper_bgcolor="#FFFFFF"
                )
                st.plotly_chart(fig_bar, width="stretch")

            with col_chart_right:
                render_section_header("🗺️ Santral Kuşbakışı Yerleşim & Komşuluk Haritası")

                fig_map = go.Figure()

                # Komşuluk bağlantı çizgileri (En yakın komşu bağı)
                coords_dict = extra_geo.get('coords', {})
                for edge in extra_geo.get('edges', []):
                    f_t, t_t = edge['from'], edge['to']
                    if f_t in coords_dict and t_t in coords_dict:
                        c1, c2 = coords_dict[f_t], coords_dict[t_t]
                        fig_map.add_trace(go.Scatter(
                            x=[c1[1], c2[1]],
                            y=[c1[0], c2[0]],
                            mode='lines',
                            line=dict(color='#cbd5e1', width=1.2, dash='dot'),
                            showlegend=False,
                            hoverinfo='none'
                        ))

                # Türbin Noktaları
                map_colors = [_get_color_from_status(s) for s in df_fleet_yaw['Status']]
                map_sizes = [
                    max(12, min(24, int(12 + x * 1.5))) for x in df_fleet_yaw['Abs_Yaw_Bias']
                ]

                fig_map.add_trace(go.Scatter(
                    x=df_fleet_yaw['Longitude'],
                    y=df_fleet_yaw['Latitude'],
                    mode='markers+text',
                    text=df_fleet_yaw['Turbine'],
                    textposition='top center',
                    textfont=dict(size=9.5, color='#0f172a'),
                    marker=dict(
                        size=map_sizes,
                        color=map_colors,
                        line=dict(color='#0f172a', width=1.5),
                        opacity=0.9
                    ),
                    customdata=np.stack((
                        df_fleet_yaw['Turbine'],
                        df_fleet_yaw['Spatial_Yaw_Bias'],
                        df_fleet_yaw['Nearest_Turbine'],
                        df_fleet_yaw['Nearest_Dist_m'],
                        df_fleet_yaw['Rec_PLC_Offset'],
                        df_fleet_yaw['Status']
                    ), axis=-1),
                    hovertemplate=(
                        "<b>%{customdata[0]}</b> [%{customdata[5]}]<br>"
                        "Statik Yaw Sapması: <b>%{customdata[1]:+.2f}°</b><br>"
                        "En Yakın Komşu: %{customdata[2]} (%{customdata[3]:.0f}m)<br>"
                        "Önerilen Ofset: <b>%{customdata[4]:+.2f}°</b><extra></extra>"
                    ),
                    showlegend=False
                ))

                # Renk lejantı (5 durum sınıfı — haritaya bakan herkes için açık açıklama)
                for _leg_name, _leg_col in [
                    ("İdeal (<2°)", "#10B981"),
                    ("Hafif (2°–5°)", "#F59E0B"),
                    ("Kritik (5°–15°)", "#EF4444"),
                    ("Yön Sensörü Sapması (>15°)", "#a855f7"),
                    ("Çelişkili / Gürültülü Veri", "#9ca3af"),
                ]:
                    fig_map.add_trace(go.Scatter(
                        x=[None], y=[None],
                        mode='markers',
                        marker=dict(size=10, color=_leg_col, line=dict(color='#0f172a', width=1)),
                        name=_leg_name,
                        hoverinfo='skip',
                        showlegend=True,
                    ))

                fig_map.update_layout(
                    height=max(480, len(df_bar) * 22),
                    margin=dict(l=30, r=30, t=55, b=40),
                    legend=dict(
                        orientation="h",
                        yanchor="bottom",
                        y=1.02,
                        xanchor="center",
                        x=0.5,
                        font=dict(size=10.5, color="#0f172a"),
                        bgcolor="rgba(255,255,255,0.85)",
                    ),
                    xaxis=dict(title="<b>Boylam (Longitude)</b>", showgrid=True, gridcolor="#f1f5f9"),
                    yaxis=dict(title="<b>Enlem (Latitude)</b>", showgrid=True, gridcolor="#f1f5f9"),
                    plot_bgcolor="#F8FAFC",
                    paper_bgcolor="#FFFFFF"
                )
                st.plotly_chart(fig_map, width="stretch")

            # Liderlik Sıralama Tablosu
            st.markdown("<br>", unsafe_allow_html=True)
            render_section_header("📋 Tüm Filo Coğrafi Yaw Sapması ve Düzeltme Ofsetleri Tablosu")

            # Otomatik teşhis: üretim ispatı + kalıcılık (üçlü kilit)
            _diag_map = {}
            try:
                _curves_d = st.session_state.get('pc_curves', {})
                _edge_map = {}
                for _e in (extra_geo.get('edges', []) if isinstance(extra_geo, dict) else []):
                    _edge_map.setdefault(_e.get('from'), _e.get('to'))
                for _t in df_fleet_yaw['Turbine'].tolist():
                    _diag_map[_t] = '—'
                    try:
                        _b = float(df_fleet_yaw.loc[df_fleet_yaw['Turbine'] == _t, 'Abs_Yaw_Bias'].iloc[0])
                    except Exception as e:
                        logger.debug("sessiz gecildi [Exception/continue] render: %s", e)
                        continue
                    if _b < 3.0:
                        continue
                    _n = _edge_map.get(_t)
                    _df_t = df_scada_filtered[df_scada_filtered['Turbine'] == _t]
                    _df_n = df_scada_filtered[df_scada_filtered['Turbine'] == _n] if _n else pd.DataFrame()
                    # 1) Üretim ispatı: rüzgar>=8 ve güç>0 dilimlerinde beklenen-fiili açığı
                    _short = None
                    try:
                        _pc = (_mapping or {}).get(_t)
                        if _pc and isinstance(_curves_d, dict) and _pc in _curves_d and not _df_t.empty:
                            _dc = _curves_d[_pc]
                            _mw = pd.to_numeric(_df_t[w_col_name], errors='coerce')
                            _mp = pd.to_numeric(_df_t[p_col_name], errors='coerce')
                            _m = (_mw >= 8.0) & (_mp > 0)
                            if int(_m.sum()) >= 20:
                                _e = np.interp(_mw[_m].values, _dc[_dc.columns[0]].values, _dc[_dc.columns[1]].values)
                                _a = _mp[_m].values
                                _es, _as = float(np.nansum(_e)), float(np.nansum(_a))
                                _short = max(0.0, (_es - _as) / _es * 100.0) if _es > 0 else 0.0
                    except Exception:
                        _short = None
                    # 2) Kalıcılık: en yakın komşuyla farkın iki yarı medyanı aynı işarette mi?
                    _pers = None
                    try:
                        if _n and not _df_t.empty and not _df_n.empty:
                            _tt = pd.to_datetime(_df_t[t_col_name], errors='coerce')
                            _nt = pd.to_datetime(_df_n[t_col_name], errors='coerce')
                            _ta = pd.to_numeric(_df_t[abs_dir_col_name], errors='coerce')
                            _na = pd.to_numeric(_df_n[abs_dir_col_name], errors='coerce')
                            _j = pd.DataFrame({'_ts': _tt.values, '_a': _ta.values}).dropna()
                            _k = pd.DataFrame({'_ts': _nt.values, '_a': _na.values}).dropna()
                            _jj = _j.merge(_k, on='_ts', suffixes=('', '_n'))
                            if len(_jj) >= 40:
                                _dd = ((_jj['_a'] - _jj['_a_n'] + 180.0) % 360.0) - 180.0
                                _cut = _jj['_ts'].median()
                                _m1 = float(_dd[_jj['_ts'] < _cut].median())
                                _m2 = float(_dd[_jj['_ts'] >= _cut].median())
                                _pers = (_m1 * _m2 > 0) and (min(abs(_m1), abs(_m2)) > 2.0)
                    except Exception:
                        _pers = None
                    if _short is not None and _short >= 5.0 and _pers:
                        _diag_map[_t] = '🔴 Gerçek sapma'
                    elif _short is not None and _short < 5.0:
                        _diag_map[_t] = '🔍 Gösterge kayması'
                    else:
                        _diag_map[_t] = '🟡 İzlemede'
            except Exception as e:
                logger.debug("sessiz gecildi [Exception/gec] render: %s", e)

            df_table = df_fleet_yaw[[
                'Rank', 'Turbine', 'Nearest_Turbine', 'Nearest_Dist_m',
                'Spatial_Yaw_Bias', 'W_Bias', 'Neighbor_Spread', 'Vane_Mean', 'Signal_Flag',
                'Rec_PLC_Offset', 'Status', 'Neighbors_Detail'
            ]].copy()
            df_table['Teşhis'] = df_table['Turbine'].map(_diag_map).fillna('—')

            _flag_tr = {'ok': '✅ Sağlıklı', 'sinyal-kalite': '⚠️ Komşu verileri çok sapıyor, güvensiz veri',
                        'guvensiz-veri': '⚠️ Komşu verileri çok sapıyor, güvensiz veri',
                        'gosterge-kaymasi': '🔍 Gösterge kayması şüphesi'}
            df_table['Signal_Flag'] = df_table['Signal_Flag'].map(_flag_tr).fillna(df_table['Signal_Flag'])

            df_table.columns = [
                'Sıra', 'Türbin', 'En Yakın Komşu', 'Mesafe (m)',
                'Statik Yaw Sapması', 'Güç-Ağ.Bias', 'Komşu Açıklığı', 'Gül Ort.', 'Sinyal',
                'Önerilen PLC Ofseti', 'Kalibrasyon Durumu', 'Komşu Detayları', 'Otomatik Teşhis'
            ]

            def _style_spatial_row(row):
                if '🔴' in str(row['Kalibrasyon Durumu']):
                    return ['background-color: #fef2f2; font-weight: bold;'] * len(row)
                elif '🟡' in str(row['Kalibrasyon Durumu']):
                    return ['background-color: #fffbeb;'] * len(row)
                elif '⚪' in str(row['Kalibrasyon Durumu']):
                    return ['color: #94a3b8; font-style: italic;'] * len(row)
                return [''] * len(row)

            def _color_spatial_badge(val):
                if '🔴' in str(val):
                    return 'background-color: #fee2e2; color: #991b1b; font-weight: bold;'
                elif '🟡' in str(val):
                    return 'background-color: #fef3c7; color: #92400e; font-weight: bold;'
                elif '🟢' in str(val):
                    return 'background-color: #dcfce7; color: #166534; font-weight: bold;'
                elif '🟣' in str(val):
                    return 'background-color: #f3e8ff; color: #6b21a8; font-weight: bold;'
                elif '⚪' in str(val):
                    return 'background-color: #f1f5f9; color: #64748b; font-weight: bold;'
                return ''

            fmt_spatial = {
                'Mesafe (m)': "{:.0f} m",
                'Statik Yaw Sapması': "{:+.2f}°",
                'Güç-Ağ.Bias': "{:+.2f}°",
                'Komşu Açıklığı': "{:.1f}°",
                'Gül Ort.': "{:+.2f}°",
                'Önerilen PLC Ofseti': "{:+.2f}°"
            }

            styled_spatial_table = df_table.style.format(fmt_spatial, na_rep="-").apply(
                _style_spatial_row, axis=1
            ).map(
                _color_spatial_badge, subset=['Kalibrasyon Durumu']
            )

            st.dataframe(styled_spatial_table, width="stretch", hide_index=True)

            # CSV İndirme Butonu
            csv_buf = df_table.to_csv(index=False).encode('utf-8-sig')
            st.download_button(
                label="📥 Filo Yaw Sıralama Tablosunu Excel/CSV Olarak İndir",
                data=csv_buf,
                file_name=f"{active_p}_Cografi_Yaw_Siralama_{datetime.date.today().strftime('%Y%m%d')}.csv",
                mime="text/csv",
                key="download_fleet_yaw_csv_btn"
            )

            st.markdown("<hr style='margin: 40px 0 20px 0; border-color: #e2e8f0;'>", unsafe_allow_html=True)
            render_section_header("📉 Zaman Serisi (Trend) Sürüklenme Analizi")
            st.markdown("Türbinin yaw sapmasının ay içerisinde sabit mi kaldığını yoksa ani bir müdahale ile mi değiştiğini (sensör kayması/değişimi) inceleyin.")
            
            c_sel1, c_sel2, c_sel3 = st.columns([2, 1, 1])
            with c_sel1:
                all_turbs = sorted(df_fleet_yaw['Turbine'].tolist())
                prev_turb = st.session_state.get('trend_turb_sel_val', all_turbs[0])
                if prev_turb not in all_turbs:
                    prev_turb = all_turbs[0]
                sel_idx = all_turbs.index(prev_turb)
                
                selected_trend_turbine = st.selectbox("Trend Analizi İçin Türbin Seçin:", all_turbs, index=sel_idx, key="trend_turb_sel_ui")
                st.session_state['trend_turb_sel_val'] = selected_trend_turbine
            with c_sel2:
                trend_window = st.selectbox("Analiz Hassasiyeti:", 
                                            options=['3h', '6h', '12h', '1d', '3d', '7d'],
                                            index=4,
                                            format_func=lambda x: {'3h': '3 Saat (Aşırı Dalgalı)', '6h': '6 Saat (Çok Hassas)', '12h': '12 Saat (Hassas)', '1d': '1 Gün (Dengeli)', '3d': '3 Gün (Uzun Dönem)', '7d': '7 Gün (Mevsimsel)'}[x],
                                            key="trend_window_sel")
            
            with st.expander("⚙️ Akıllı Sıçrama Dedektörü (Mekanik Kayma) Ayarları", expanded=False):
                st.markdown("Aşağıdaki parametreler, rüzgar sapması (yaw offset hatası) içindeki geçici rüzgar türbülanslarını eleyerek sadece **gerçek mekanik diş atlamalarını ve sensör kaymalarını** bulmak için kullanılır.")
                c_set1, c_set2 = st.columns(2)
                with c_set1:
                    jump_step_th = st.number_input("1. Ani Kopuş Şartı (°)", min_value=5.0, max_value=90.0, value=25.0, step=1.0, help="Ardışık 10 dakikalık iki veri arasında minimum kaç derece fark olmalı?")
                    jump_sustained_th = st.number_input("2. Kalıcılık Şartı (°)", min_value=5.0, max_value=90.0, value=20.0, step=1.0, help="Sıçramadan sonraki 30 dakika boyunca medyan sapma en az kaç derecede kalmalı?")
                with c_set2:
                    jump_wind_th = st.number_input("3. Düşük Rüzgar Filtresi (m/s)", min_value=2.0, max_value=12.0, value=4.0, step=0.5, help="Rüzgar hızı bu değerden düşükse meydana gelen sapmalar doğal (türbülans) kabul edilir.")
                    jump_dir_shift_th = st.number_input("4. Rüzgar Yönü Stabilite (°)", min_value=5.0, max_value=90.0, value=20.0, step=1.0, help="Son 1 saatte santral rüzgar yönü bu değerden fazla değişmişse, sapmalar doğal gecikme kabul edilir.")
            
            df_act = df_scada_filtered[
                (df_scada_filtered[w_col_name] >= f_w_min) & 
                (df_scada_filtered[w_col_name] <= f_w_max) & 
                (df_scada_filtered[p_col_name] > f_p_min)
            ]
            if not df_act.empty and abs_dir_col_name in df_act.columns:
                piv = _yaw_direction_pivot_cached(df_act, t_col_name, abs_dir_col_name)
                
                my_neighbors = []
                for edge in extra_geo.get('edges', []):
                    if edge['from'] == selected_trend_turbine:
                        my_neighbors.append(edge['to'])
                        
                if my_neighbors and selected_trend_turbine in piv.columns:
                    diffs = []
                    for n in my_neighbors:
                        if n in piv.columns:
                            diff = ((piv[selected_trend_turbine] - piv[n] + 180.0) % 360.0) - 180.0
                            diffs.append(diff)
                    
                    if diffs:
                        df_diff = pd.concat(diffs, axis=1).median(axis=1).dropna()
                        if not df_diff.empty:
                            # Series'i güvenli bir DatetimeIndex ile yeniden oluşturalım ve sıralayalım
                            df_diff = pd.Series(df_diff.values, index=pd.to_datetime(df_diff.index)).sort_index()
                            
                            # Pandas 2.2+ uyumluluğu için küçük harfli frekanslar (h, d) kullanalım
                            df_roll = df_diff.rolling(trend_window).median()
                            
                            fig_trend = make_subplots(
                                rows=2, cols=1, shared_xaxes=True,
                                specs=[[{}], [{"secondary_y": True}]],
                                row_heights=[0.62, 0.38], vertical_spacing=0.08,
                                subplot_titles=(f"<b>{selected_trend_turbine} — Yaw Sapması Zaman Serisi</b>",
                                                "<b>Rüzgar Hızı ve Yönü (aynı dönem)</b>")
                            )
                            # Sunucu tarafı stride: işaretçiler en fazla 2000 nokta (trend çizgisi tam).
                            _PLOT_MAX = 2000
                            _dd_idx = df_diff.index
                            _dd_vals = df_diff.values
                            if len(_dd_idx) > _PLOT_MAX:
                                _st = max(1, len(_dd_idx) // _PLOT_MAX)
                                _dd_idx, _dd_vals = _dd_idx[::_st], _dd_vals[::_st]
                            fig_trend.add_trace(go.Scattergl(x=_dd_idx, y=_dd_vals, mode='markers', name='Anlık Sapma (10-dk)', marker=dict(size=4, color='#cbd5e1', opacity=0.4)), row=1, col=1)
                            # Hedef türbin rüzgarı + filo rüzgar yönü (dairel ortalama)
                            _t_wind = df_act[df_act['Turbine'] == selected_trend_turbine].copy()
                            _t_wind = _t_wind.sort_values(t_col_name)
                            _wx = pd.to_datetime(_t_wind[t_col_name], errors='coerce')
                            _wv = pd.to_numeric(_t_wind[w_col_name], errors='coerce')
                            if len(_wx) > _PLOT_MAX:
                                _stx = max(1, len(_wx) // _PLOT_MAX)
                                _wx, _wv = _wx.iloc[::_stx], _wv.iloc[::_stx]
                            _rads_all = np.radians(piv.values.astype(float))
                            with np.errstate(invalid='ignore'):
                                _fleet_dir = (np.degrees(np.arctan2(
                                    np.nanmean(np.sin(_rads_all), axis=1),
                                    np.nanmean(np.cos(_rads_all), axis=1))) + 360.0) % 360.0
                            _fleet_ts = pd.to_datetime(piv.index, errors='coerce')
                            fig_trend.add_trace(go.Scattergl(x=_wx, y=_wv, mode='lines', name='Rüzgar Hızı (m/s)', line=dict(color='#0284c7', width=1.5)), row=2, col=1, secondary_y=False)
                            _fdx = _fleet_ts
                            _fdy = _fleet_dir
                            if len(_fdx) > _PLOT_MAX:
                                _stf = max(1, len(_fdx) // _PLOT_MAX)
                                _fdx, _fdy = _fdx[::_stf], _fdy[::_stf]
                            fig_trend.add_trace(go.Scattergl(x=_fdx, y=_fdy, mode='markers', name='Filo Rüzgar Yönü (°)', marker=dict(size=4, color='#16a34a', opacity=0.6)), row=2, col=1, secondary_y=True)
                            
                            row_stat = df_fleet_yaw[df_fleet_yaw['Turbine'] == selected_trend_turbine].iloc[0]['Status']
                            line_color = '#EF4444' if '🔴' in row_stat else ('#F59E0B' if '🟡' in row_stat else ('#a855f7' if '🟣' in row_stat else ('#9ca3af' if '⚪' in row_stat else '#10B981')))
                            
                            trend_label_tr = {'3h': '3-Saatlik', '6h': '6-Saatlik', '12h': '12-Saatlik', '1d': '1-Günlük', '3d': '3-Günlük', '7d': '7-Günlük'}
                            fig_trend.add_trace(go.Scatter(x=df_roll.index, y=df_roll.values, mode='lines', name=f'{trend_label_tr[trend_window]} Medyan Trendi', line=dict(color=line_color, width=3)), row=1, col=1)
                            
                            # --- Akıllı Sıçrama Tespiti ve 3 Senaryo Sınıflandırması ---
                            # Senaryo 1: Kırmızı X (🔴 Gizli Kayma - Alarmsız Diş Sıyırma)
                            # Senaryo 2: Yeşil X (🟢 Bakım / Kalibrasyon - Sıfıra Dönüş)
                            # Senaryo 3: Sarı X (🟡 SCADA Arızası - Olay/Alarm Mevcut)
                            
                            wv_s = pd.Series(_wv.values, index=_wx)
                            fleet_dir_s = pd.Series(_fleet_dir, index=_fleet_ts)
                            
                            # İlgili türbinin olay/alarm verisini hazırla
                            df_ev = df_event_raw if (df_event_raw is not None and not df_event_raw.empty) else df_event_filtered
                            df_ev_turb = None
                            if df_ev is not None and not df_ev.empty and 'Turbine' in df_ev.columns:
                                df_ev_turb = df_ev[df_ev['Turbine'] == selected_trend_turbine].copy()
                                if 'Time from' in df_ev_turb.columns:
                                    df_ev_turb['Time from'] = pd.to_datetime(df_ev_turb['Time from'], errors='coerce')
                                if 'Time to' in df_ev_turb.columns:
                                    df_ev_turb['Time to'] = pd.to_datetime(df_ev_turb['Time to'], errors='coerce')
                            
                            s1_x, s1_y, s1_text = [], [], []
                            s2_x, s2_y, s2_text = [], [], []
                            s3_x, s3_y, s3_text = [], [], []
                            
                            # Vektörel ön eleme: ani sıçrama + kalıcılık + rüzgar şartları
                            # numpy ile hesaplanır; yalnızca adaylar tek tek sınıflanır.
                            _vals = df_diff.to_numpy(dtype=float)
                            _n = len(_vals)
                            times = df_diff.index
                            if _n > 4:
                                _step = np.abs(np.diff(_vals, prepend=_vals[0]))
                                _s = pd.Series(_vals, index=df_diff.index)
                                _before = _s.rolling(3, min_periods=1).median().shift(1).to_numpy()
                                _after = _s.iloc[::-1].rolling(3, min_periods=1).median().iloc[::-1].to_numpy()
                                _wv_arr = wv_s.reindex(df_diff.index).fillna(0).to_numpy(dtype=float)
                                _cand = np.where(
                                    (_step > jump_step_th)
                                    & ((np.abs(_after) > jump_sustained_th) | (np.abs(_after - _before) > jump_sustained_th))
                                    & (_wv_arr > jump_wind_th)
                                )[0]
                                _cand = _cand[(_cand >= 1) & (_cand < _n - 3)]
                            else:
                                _cand = np.array([], dtype=int)
                                _before = np.array([])
                                _after = np.array([])
                            for i in _cand:
                                t_curr = times[i]
                                before_med = float(_before[i])
                                after_med = float(_after[i])
                                # 4. Rüzgar Yönü Stabilite Filtresi (aday başına; adaylar azdır)
                                t_1h_ago = t_curr - pd.Timedelta(hours=1)
                                past_dirs = fleet_dir_s[(fleet_dir_s.index >= t_1h_ago) & (fleet_dir_s.index <= t_curr)]
                                if len(past_dirs) > 2:
                                    dir_shift = ((past_dirs.iloc[-1] - past_dirs.iloc[0] + 180) % 360) - 180
                                    if abs(dir_shift) < jump_dir_shift_th:
                                        # Tüm ön şartlar sağlandı! Şimdi 3 Senaryoyu sınıflandıralım:

                                        # SENARYO 2 (Yeşil X 🟢): İyileşme / Sıfırlama (Kalibrasyon)
                                        # Öncesinde hata büyüktü ve yeni değer sıfıra yaklaştı (veya en az 12° sıfıra doğru kapandı)
                                        is_recovery = (abs(before_med) >= 12.0 and abs(after_med) <= 8.0) or \
                                                      (abs(before_med) - abs(after_med) >= 12.0 and abs(after_med) <= 10.0)

                                        if is_recovery:
                                            s2_x.append(t_curr)
                                            s2_y.append(_vals[i])
                                            s2_text.append(f"<b>🟢 Senaryo 2: Bakım / Kalibrasyon</b><br>Zaman: {t_curr}<br>Önceki Sapma: {before_med:+.1f}°<br>Sonraki Sapma: {after_med:+.1f}°<br>Teşhis: Hata sıfırlandı (İyileşme)")
                                        else:
                                            # SENARYO 3 (Sarı X 🟡): SCADA Arızası / Alarm Mevcut
                                            matched_alarm = ""
                                            if df_ev_turb is not None and not df_ev_turb.empty and 'Time from' in df_ev_turb.columns and 'Time to' in df_ev_turb.columns:
                                                t_w_start = t_curr - pd.Timedelta(hours=1)
                                                t_w_end = t_curr + pd.Timedelta(hours=1)
                                                ev_matches = df_ev_turb[(df_ev_turb['Time from'] <= t_w_end) & (df_ev_turb['Time to'] >= t_w_start)]
                                                if not ev_matches.empty:
                                                    first_ev = ev_matches.iloc[0]
                                                    ev_txt = first_ev.get('Event text') or first_ev.get('Event') or 'SCADA Olayı'
                                                    matched_alarm = str(ev_txt)

                                            if matched_alarm:
                                                s3_x.append(t_curr)
                                                s3_y.append(_vals[i])
                                                s3_text.append(f"<b>🟡 Senaryo 3: SCADA Arızası</b><br>Zaman: {t_curr}<br>Sapma: {_vals[i]:+.1f}°<br>Kayıtlı Alarm: {matched_alarm}")
                                            else:
                                                # SENARYO 1 (Kırmızı X 🔴): Gizli Kayma (Mekanik Sıyırma)
                                                s1_x.append(t_curr)
                                                s1_y.append(_vals[i])
                                                s1_text.append(f"<b>🔴 Senaryo 1: GİZLİ MEKANİK KAYMA (Alarm Yok!)</b><br>Zaman: {t_curr}<br>Sapma: {_vals[i]:+.1f}°<br>Teşhis: SCADA fark etmedi, diş atlaması / mekanik sıyırma şüphesi!")
                            
                            # İzleri Grafiğe Ekle
                            if s1_x:
                                fig_trend.add_trace(go.Scatter(
                                    x=s1_x, y=s1_y, mode='markers',
                                    name='🔴 Senaryo 1: Gizli Kayma (Alarmsız Sıyırma)',
                                    marker=dict(size=11, color='#dc2626', symbol='x', line=dict(width=2.5, color='#7f1d1d')),
                                    text=s1_text, hoverinfo='text'
                                ), row=1, col=1)
                                
                            if s2_x:
                                fig_trend.add_trace(go.Scatter(
                                    x=s2_x, y=s2_y, mode='markers',
                                    name='🟢 Senaryo 2: Kalibrasyon (Sıfırlama)',
                                    marker=dict(size=11, color='#16a34a', symbol='x', line=dict(width=2.5, color='#14532d')),
                                    text=s2_text, hoverinfo='text'
                                ), row=1, col=1)
                                
                            if s3_x:
                                fig_trend.add_trace(go.Scatter(
                                    x=s3_x, y=s3_y, mode='markers',
                                    name='🟡 Senaryo 3: SCADA Arızası (Alarm Var)',
                                    marker=dict(size=11, color='#eab308', symbol='x', line=dict(width=2.5, color='#854d0e')),
                                    text=s3_text, hoverinfo='text'
                                ), row=1, col=1)
                            
                            fig_trend.update_layout(
                                height=560, margin=dict(t=60, b=30, l=40, r=40),
                                plot_bgcolor="#F8FAFC",
                                paper_bgcolor="#FFFFFF",
                                hovermode="x unified",
                                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
                            )
                            fig_trend.update_yaxes(title_text="Komşulara Göre Yaw Sapması (°)", row=1, col=1,
                                                   zeroline=True, zerolinecolor="#64748b", zerolinewidth=1.5)
                            fig_trend.update_yaxes(title_text="Rüzgar Hızı (m/s)", row=2, col=1, secondary_y=False)
                            fig_trend.update_yaxes(title_text="Yön (°)", row=2, col=1, secondary_y=True, range=[0, 360])
                            fig_trend.update_xaxes(title_text="Zaman", row=2, col=1)
                            st.plotly_chart(fig_trend, width="stretch")
                            
                            st.info("""💡 **Sıçrama Sınıflandırma Kılavuzu:**
* 🔴 **Kırmızı X (Senaryo 1 - Gizli Kayma):** Sistemde hiçbir SCADA arıza alarmı yokken türbin aniden eksenden sapmış ve orada kalmıştır. WTG17 benzeri dişli sıyırması (yaw slip) veya fiziksel enkoder kayması şüphesidir!
* 🟢 **Yeşil X (Senaryo 2 - Kalibrasyon / İyileşme):** Sapma aniden sıfır (0°) eksenine doğru oturmuştur. Bu, bakım ekibinin sensör/yaw kalibrasyonu yaptığını veya hatayı düzelttiğini gösterir.
* 🟡 **Sarı X (Senaryo 3 - SCADA Arızası):** Sıçrama anında SCADA'da kayıtlı bir arıza/olay mevcuttur. Türbin arızalanıp kendini korumaya almış veya sistem kontrollü şekilde durmuştur.""")
                        else:
                            st.warning("Bu türbin için yeterli eşzamanlı veri bulunamadı.")
            else:
                st.info('ℹ️ Seçilen tarih aralığında ve rüzgar/güç filtreleri dahilinde trend analizi için yeterli veri bulunamadı.')

    # KALDIRILAN SEKMELER (yedek: tab_yaw.py.bak_freeze):
    # - İkili Türbin Karşılaştırması & Dağılım Analizi
    # - Rüzgar vs. Yaw Sapması Scatter Saçılımı
