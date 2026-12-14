"""
Gerçek Zamanlı İzleme (Real-time) Dashboard
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu
"""

import os
import json
import pandas as pd
import numpy as np
import streamlit as st
import plotly.graph_objects as go
from theme import inject_corporate_css

inject_corporate_css()

# Gerçek Zamanlı İzleme geçmiş SCADA verisine ihtiyaç duymaz.
# Bellekte kalan büyük çerçeveleri tahliye et ve OS RAM'ini rahatlat.
if 'df_scada' in st.session_state or 'df_event' in st.session_state:
    st.session_state.pop('df_scada', None)
    st.session_state.pop('df_event', None)
    st.session_state.pop('df_scada_recent', None)
    try:
        from utils.state_manager import clear_all_caches, release_os_memory
        clear_all_caches()
        release_os_memory()
    except Exception:
        pass

st.markdown("""
<style>
    div[data-testid="stMainBlockContainer"] { padding-top: 0.75rem !important; }
    div[data-testid="stVerticalBlock"] { gap: 0.6rem !important; }
    .rt-container { display: flex; flex-direction: column; gap: 15px; }
    .rt-plant-card {
        background-color: #ffffff; border: 1px solid #e2e8f0;
        border-radius: 6px; box-shadow: 0 1px 3px rgba(0,0,0,0.1);
    }
    .rt-plant-header {
        background-color: #4b80a6; color: white; padding: 6px 10px;
        font-weight: 600; font-size: 13px; display: flex; justify-content: space-between;
        border-top-left-radius: 5px; border-top-right-radius: 5px;
    }
    .rt-turbines-grid { display: grid; grid-template-columns: repeat(auto-fill, 52px); gap: 4px; padding: 8px; justify-content: start; }
    .rt-turbine-box {
        width: 52px; height: 30px; flex: none; display: flex; align-items: center;
        justify-content: center; color: white; font-size: 10.5px; font-weight: 700; cursor: pointer;
        border-radius: 4px; white-space: nowrap; overflow: hidden;
        transition: transform 0.15s ease, box-shadow 0.15s ease, filter 0.15s ease;
    }
    .rt-turbine-box:hover {
        transform: scale(1.15);
        box-shadow: 0 4px 10px rgba(0,0,0,0.3);
        z-index: 10;
        filter: brightness(1.12);
    }
    .rt-avail { background-color: #21b676; }
    .rt-fault { background-color: #e74b3c; }
    .rt-comm  { background-color: #66717d; }
    .rt-maint { background-color: #1b9dde; }
    .rt-warn  { background-color: #ee9a36; }
    .rt-curt  { background-color: #8e44ad; }
    .rt-tag { display: inline-block; min-width: 20px; text-align: center; font-weight: 700; padding: 2px 6px; border-radius: 4px; font-size: 11.5px; }
    .rt-tag.avail { background: #dcfce7; color: #15803d; }
    .rt-tag.fault { background: #fee2e2; color: #b91c1c; }
    .rt-tag.maint { background: #e0f2fe; color: #0369a1; }
    .rt-tag.warn  { background: #fef3c7; color: #b45309; }
    .rt-tag.comm  { background: #f1f5f9; color: #475569; }
    .rt-tag.curt  { background: #f3e8ff; color: #6b21a8; }
    .rt-tag.zero  { background: transparent; color: #cbd5e1; }
    .rt-kpi {
        background: #ffffff; border: 1px solid #e2e8f0; border-left: 4px solid #007BC0;
        border-radius: 10px; padding: 14px 18px; box-shadow: 0 2px 8px rgba(0,0,0,0.06);
    }
    .rt-kpi-label { font-size: 12px; color: #64748b; text-transform: uppercase; letter-spacing: 1px; font-weight: 700; }
    .rt-kpi-value { font-size: 30px; font-weight: 800; color: #1e293b; line-height: 1.2; }
    .rt-legend-dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 6px; }
    .rt-table { width: 100%; font-size: 12.5px; border-collapse: collapse; background: #ffffff;
        border: 1px solid #e2e8f0; border-radius: 10px; overflow: hidden;
        box-shadow: 0 2px 8px rgba(15,45,89,0.07); }
    .rt-table th { text-align: left; font-size: 11px; color: #ffffff; background: linear-gradient(90deg, #0F2D59, #1e4a8a);
        text-transform: uppercase; letter-spacing: 0.5px; padding: 10px 12px; }
    .rt-table th.num { text-align: right; }
    .rt-table td { padding: 9px 12px; border-bottom: 1px solid #f1f5f9; }
    .rt-table tr.zebra td { background: #f8fafc; }
    .rt-table tr.has-fault td { background: #fef2f2; }
    .rt-table tr.has-fault.zebra td { background: #fee2e2; }
    .rt-table tr.no-fault td { background: #f0fdf4; }
    .rt-table tr.no-fault.zebra td { background: #dcfce7; }
    .rt-table tr:hover td { filter: brightness(0.97); }
    .rt-table tr.has-fault td:first-child { border-left: 6px solid #dc2626; }
    .rt-table tr.no-fault td:first-child { border-left: 6px solid #21b676; }
    .rt-minibar { height: 6px; border-radius: 4px; background: #e2e8f0; margin-top: 4px; overflow: hidden; }
    .rt-minibar > div { height: 100%; border-radius: 4px; background: linear-gradient(90deg, #007BC0, #38bdf8); }
    .rt-sidecard { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 12px;
        padding: 16px 18px; box-shadow: 0 2px 10px rgba(15,45,89,0.08); }
    .rt-badge { display: inline-block; min-width: 26px; text-align: center; font-weight: 800;
        padding: 2px 8px; border-radius: 20px; font-size: 12px; }
    .rt-badge.ok { background: #dcfce7; color: #166534; }
    .rt-badge.bad { background: #fee2e2; color: #b91c1c; }
    div[data-testid="stRadio"] label {
        font-size: 13.5px !important;
        font-weight: 700 !important;
        color: #0f172a !important;
    }
    div[data-testid="stRadio"] div[role="radiogroup"] {
        justify-content: flex-end !important;
        gap: 16px !important;
    }
</style>
""", unsafe_allow_html=True)

# Yenileme Kontrolü Ayarları (Session State)
if 'rt_auto_refresh' not in st.session_state:
    st.session_state['rt_auto_refresh'] = False  # Varsayılan kapalı (sayfanın kendi kendine yenilenmesini engeller)
if 'rt_refresh_interval' not in st.session_state:
    st.session_state['rt_refresh_interval'] = 30  # Açılırsa 30 saniye

_run_every = st.session_state['rt_refresh_interval'] if st.session_state['rt_auto_refresh'] else None

@st.fragment(run_every=_run_every)
def _rt_govde():
    # BAX Canlı Servisi
    from services.bax_realtime_service import fetch_bax_realtime_snapshot
    bax_snapshot = fetch_bax_realtime_snapshot()
    
    # Rozet: BAX Canlı Durumu
    last_up = bax_snapshot.get('last_update', '')
    if bax_snapshot.get("is_live"):
        _status_roz = (f"<span style='background:#21A080; color:#fff; font-size:12px; font-weight:800; "
                       f"padding:4px 14px; border-radius:20px; letter-spacing:1px; vertical-align:middle;'>"
                       f"● BAX CANLI SCADA ({last_up})</span>")
    else:
        _status_roz = (f"<span style='background:#007BC0; color:#fff; font-size:12px; font-weight:800; "
                       f"padding:4px 14px; border-radius:20px; letter-spacing:1px; vertical-align:middle;'>"
                       f"● BAX SCADA ÖNBELLEK ({last_up})</span>")
        
    c_hdr1, c_hdr2 = st.columns([6.8, 3.2])
    with c_hdr1:
        st.markdown(f"""<div style='background: linear-gradient(90deg, #0F2D59, #1e4a8a); border-radius:12px;
            padding:12px 20px; margin-bottom:10px; box-shadow: 0 2px 10px rgba(15,45,89,0.25);'>
            <span style='font-size:20px; font-weight:800; color:#ffffff;'>⏱️ Gerçek Zamanlı İzleme</span> {_status_roz}
        </div>""", unsafe_allow_html=True)
    with c_hdr2:
        c_rf1, c_rf2, c_rf3 = st.columns([3.0, 3.5, 3.5])
        with c_rf1:
            if st.button("🔄 Yenile", width="stretch", key="rt_btn_manual_refresh", help="Canlı SCADA verilerini anında güncelle"):
                st.rerun(scope="fragment")
        with c_rf2:
            auto_val = st.toggle("Oto-Yenile", value=st.session_state['rt_auto_refresh'], key="rt_toggle_auto_refresh")
            if auto_val != st.session_state['rt_auto_refresh']:
                st.session_state['rt_auto_refresh'] = auto_val
                st.rerun()
        with c_rf3:
            int_opts = [10, 30, 60]
            cur_idx = int_opts.index(st.session_state['rt_refresh_interval']) if st.session_state['rt_refresh_interval'] in int_opts else 1
            sec_int = st.selectbox("Süre", int_opts, index=cur_idx, format_func=lambda x: f"{x} sn", key="rt_sel_refresh_interval", label_visibility="collapsed")
            if sec_int != st.session_state['rt_refresh_interval']:
                st.session_state['rt_refresh_interval'] = sec_int
                st.rerun()

    def load_realtime_data():
        from config.data_paths import oku_ortak as _dp_ortak10, oku_scada as _dp_scada10
        meta_path = str(_dp_ortak10('turbine_metadata.json'))
        if not os.path.exists(meta_path):
            return [], {}, 0, 0, {}
        
        with open(meta_path, 'r', encoding='utf-8') as f:
            meta_all = json.load(f)
        
        plants_data, status_data = [], {}
        total_power, total_cap = 0, 0
        status_counts = {'AVAILABLE': 0, 'FAULT': 0, 'MAINTENANCE': 0, 'OUT_OF_COMM': 0, 'WARNING': 0, 'CURTAILMENT': 0, 'NO_DATA': 0}
        bax_plants = bax_snapshot.get("plants", {})
        from utils.role_manager import filter_authorized_plants
        _auth_keys = set(filter_authorized_plants(list(bax_plants.keys())))
        bax_plants = {k: v for k, v in bax_plants.items() if k in _auth_keys}
        _meta_shorts = [str(k).split(' - ')[-1].replace(' WPP', '').strip() for k in meta_all.keys()]
        _auth_shorts = set(filter_authorized_plants(_meta_shorts))
    
        for plant_name, turbines in meta_all.items():
            lats, lons = [], []
            plant_cap, plant_power = 0, 0
            status_data[plant_name] = []
            
            # Santral kısa adını çözümle (örn: '1 - Balabanli WPP' -> 'Balabanli')
            p_short = str(plant_name).split(' - ')[-1].replace(' WPP', '').strip()
            if p_short not in _auth_shorts:
                continue
            bax_info = bax_plants.get(p_short)
            
            # Santral kurulu gücünü hesapla
            for t_id, t_info in turbines.items():
                if isinstance(t_info, dict):
                    plant_cap += float(t_info.get('capacity_kw', 0)) / 1000.0
                    if t_info.get('latitude'): lats.append(float(t_info['latitude']))
                    if t_info.get('longitude'): lons.append(float(t_info['longitude']))

            # BAX Canlı SCADA Verisi
            if bax_info:
                plant_power = float(bax_info.get("power_mw", 0.0))
                num_trb = max(1, len(turbines))
                n_fault = int(bax_info.get("fault_count") or 0)
                n_curt = int(bax_info.get("curtailment_count") or 0)
                n_warn = int(bax_info.get("warning_count") or 0)
                
                faulty_names = [str(x).upper() for x in (bax_info.get("faulty_turbines") or [])]
                maint_names = [str(x).upper() for x in (bax_info.get("maintenance_turbines") or [])]
                curtailed_names = [str(x).upper() for x in (bax_info.get("curtailed_turbines") or [])]
                warning_names = [str(x).upper() for x in (bax_info.get("warning_turbines") or [])]
                disconnected_names = [str(x).upper() for x in (bax_info.get("disconnected_turbines") or [])]
                n_ooc = int(bax_info.get("out_of_comm_count") or 0)
                
                trb_list = list(turbines.items())
                assigned_faults = 0
                assigned_curts = 0
                assigned_warns = 0
                assigned_maint = 0
                assigned_ooc = 0
                
                # 1. Tur: Birebir spesifik türbin ismi eşleşmesi
                plant_assigned = []
                for idx, (t_id, t_info) in enumerate(trb_list):
                    if not isinstance(t_info, dict): continue
                    desig = t_info.get('designation', t_id)
                    cap_kw = float(t_info.get('capacity_kw', 0) or 0)
                    d_upper = str(desig).upper().strip()
                    t_upper = str(t_id).upper().strip()
                    
                    stat = None
                    if any(f == d_upper or f == t_upper or f in d_upper for f in faulty_names):
                        stat = 'FAULT'
                        assigned_faults += 1
                    elif any(m == d_upper or m == t_upper or m in d_upper for m in maint_names):
                        stat = 'MAINTENANCE'
                        assigned_maint += 1
                    elif any(c == d_upper or c == t_upper or c in d_upper for c in curtailed_names):
                        stat = 'CURTAILMENT'
                        assigned_curts += 1
                    elif any(w == d_upper or w == t_upper or w in d_upper for w in warning_names):
                        stat = 'WARNING'
                        assigned_warns += 1
                    elif any(d == d_upper or d == t_upper or d in d_upper for d in disconnected_names):
                        stat = 'OUT_OF_COMM'
                        assigned_ooc += 1
                    plant_assigned.append({'id': desig, 'status': stat, 'cap_kw': cap_kw})
                
                # 2. Tur: Eksik kalan kota sayılarını sırayla tamamla
                for item in plant_assigned:
                    stat = item['status']
                    if stat is None:
                        if assigned_faults < n_fault:
                            stat = 'FAULT'
                            assigned_faults += 1
                        elif assigned_curts < n_curt:
                            stat = 'CURTAILMENT'
                            assigned_curts += 1
                        elif assigned_warns < n_warn:
                            stat = 'WARNING'
                            assigned_warns += 1
                        elif assigned_ooc < n_ooc:
                            stat = 'OUT_OF_COMM'
                            assigned_ooc += 1
                        else:
                            stat = 'AVAILABLE'
                    item['status'] = stat
                    status_counts[stat] += 1

                # 3. Tur: Türbin bazında anlık üretim gücünü (kW) hesapla
                avail_items = [x for x in plant_assigned if x['status'] in ('AVAILABLE', 'WARNING', 'CURTAILMENT')]
                avail_cap_sum = sum(x['cap_kw'] for x in avail_items)
                total_prod_kw = plant_power * 1000.0
                wind_spd = float(bax_info.get('wind_speed', 0.0) or 0.0)

                for item in plant_assigned:
                    stat = item['status']
                    c_kw = item['cap_kw']
                    if stat in ('FAULT', 'MAINTENANCE'):
                        p_kw = 0.0
                    elif stat == 'OUT_OF_COMM':
                        p_kw = None
                    else:
                        if avail_cap_sum > 0:
                            p_kw = total_prod_kw * (c_kw / avail_cap_sum)
                        elif len(avail_items) > 0:
                            p_kw = total_prod_kw / len(avail_items)
                        else:
                            p_kw = 0.0

                    status_data[plant_name].append({
                        'id': item['id'],
                        'status': stat,
                        'power_kw': p_kw,
                        'capacity_kw': c_kw,
                        'wind_speed': wind_spd,
                        'plant': p_short
                    })
            else:
                for t_id, t_info in turbines.items():
                    if not isinstance(t_info, dict): continue
                    desig = t_info.get('designation', t_id)
                    cap_kw = float(t_info.get('capacity_kw', 0) or 0)
                    status_counts['NO_DATA'] += 1
                    status_data[plant_name].append({
                        'id': desig,
                        'status': 'NO_DATA',
                        'power_kw': None,
                        'capacity_kw': cap_kw,
                        'wind_speed': None,
                        'plant': p_short
                    })
            
            total_power += plant_power
            if bax_info:
                total_cap += plant_cap
        
            if lats and lons:
                plants_data.append({'name': plant_name, 'lat': np.mean(lats), 'lon': np.mean(lons), 'power': plant_power, 'generators': len(turbines)})
            
        return plants_data, status_data, total_power, total_cap, status_counts

    plants_data, status_data, total_power, total_cap, status_counts = load_realtime_data()

    # ---------- KPI SERIDI (tam genislik) ----------
    cap_pct = (total_power / total_cap * 100) if total_cap > 0 else 0
    if cap_pct >= 50:
        _cap_renk = "#21b676"
    elif cap_pct >= 20:
        _cap_renk = "#e58b19"
    else:
        _cap_renk = "#e74c3c"
    n_av = status_counts.get('AVAILABLE', 0)
    n_flt = status_counts.get('FAULT', 0)
    n_maint = status_counts.get('MAINTENANCE', 0)
    n_warn = status_counts.get('WARNING', 0)
    n_ooc = status_counts.get('OUT_OF_COMM', 0)
    n_curt = status_counts.get('CURTAILMENT', 0)
    n_no = status_counts.get('NO_DATA', 0)
    n_top = sum(status_counts.values())
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.markdown(f"""<div class='rt-kpi'>
            <div class='rt-kpi-label'>Nominal Guc</div>
            <div class='rt-kpi-value'>{total_cap:.1f} <span style='font-size:14px;'>MW</span></div>
        </div>""", unsafe_allow_html=True)
    with k2:
        st.markdown(f"""<div class='rt-kpi'>
            <div class='rt-kpi-label'>Anlik Uretim</div>
            <div class='rt-kpi-value' style='color:#3498db;'>{total_power:.2f} <span style='font-size:14px;'>MW</span></div>
        </div>""", unsafe_allow_html=True)
    with k3:
        st.markdown(f"""<div class='rt-kpi'>
            <div class='rt-kpi-label'>Kapasite Faktoru</div>
            <div class='rt-kpi-value' style='color:{_cap_renk};'>%{cap_pct:.1f}</div>
        </div>""", unsafe_allow_html=True)
    with k4:
        st.markdown(f"""<div class='rt-kpi'>
            <div class='rt-kpi-label'>Available / Ariza</div>
            <div class='rt-kpi-value'><span style='color:#21b676;'>{n_av}</span> / <span style='color:#e74b3c;'>{n_flt}</span></div>
        </div>""", unsafe_allow_html=True)
    
    # ---------- DURUM LEJANTI (RENKLER & SAYILAR) ----------
    _legend_html = f"""
    <div style='display:flex; flex-wrap:wrap; gap:14px; align-items:center; background:#ffffff; border:1px solid #e2e8f0; border-radius:8px; padding:8px 16px; margin: 10px 0 10px 0; font-size:12.5px; font-weight:700;'>
        <span style='color:#64748b; font-weight:800; text-transform:uppercase; font-size:11px; letter-spacing:0.5px;'>Durum Lejantı:</span>
        <span style='display:inline-flex; align-items:center;'><span style='width:12px; height:12px; border-radius:3px; background:#21b676; margin-right:6px;'></span>Çalışan (Available): <b style='margin-left:4px; color:#21b676;'>{n_av}</b></span>
        <span style='display:inline-flex; align-items:center;'><span style='width:12px; height:12px; border-radius:3px; background:#e74b3c; margin-right:6px;'></span>Arıza (Fault): <b style='margin-left:4px; color:#e74b3c;'>{n_flt}</b></span>
        <span style='display:inline-flex; align-items:center;'><span style='width:12px; height:12px; border-radius:3px; background:#1b9dde; margin-right:6px;'></span>Bakım (Maintenance): <b style='margin-left:4px; color:#1b9dde;'>{n_maint}</b></span>
        <span style='display:inline-flex; align-items:center;'><span style='width:12px; height:12px; border-radius:3px; background:#ee9a36; margin-right:6px;'></span>Uyarı (Warning): <b style='margin-left:4px; color:#ee9a36;'>{n_warn}</b></span>
        <span style='display:inline-flex; align-items:center;'><span style='width:12px; height:12px; border-radius:3px; background:#66717d; margin-right:6px;'></span>Haberleşme Yok: <b style='margin-left:4px; color:#66717d;'>{n_ooc}</b></span>
        <span style='display:inline-flex; align-items:center;'><span style='width:12px; height:12px; border-radius:3px; background:#8e44ad; margin-right:6px;'></span>Kısıntı (Curtailment): <b style='margin-left:4px; color:#8e44ad;'>{n_curt}</b></span>
        <span style='display:inline-flex; align-items:center;'><span style='width:12px; height:12px; border-radius:3px; background:#334155; margin-right:6px;'></span>Veri Yok (Çevrimdışı): <b style='margin-left:4px; color:#334155;'>{n_no}</b></span>
    </div>
    """
    st.markdown(_legend_html, unsafe_allow_html=True)

    with st.container():
        st.markdown("""<div style='display:flex; justify-content:space-between; align-items:center; margin:2px 0 6px 0;'>
            <h4 style='color:#1e293b; font-size:15px; font-weight:800; margin:0;'>🔲 Turbin Durum Izgarasi</h4>
            <span style='font-size:11.5px; color:#64748b; font-weight:600;'>💡 İpucu: Türbin üzerine gelerek anlık üretim (kW / MW) ve rüzgar detayını görebilirsiniz</span>
        </div>""", unsafe_allow_html=True)
        _cols = st.columns(3)
        _idx = 0
        _durum_tr = {
            'AVAILABLE': '🟢 Çalışıyor (Available)',
            'FAULT': '🔴 Arıza (Duruşta)',
            'MAINTENANCE': '🔵 Bakımda',
            'WARNING': '🟠 Uyarı',
            'OUT_OF_COMM': '⚪ Haberleşme Yok',
            'CURTAILMENT': '🟣 Kısıntı',
            'NO_DATA': '⚫ Veri Yok (Çevrimdışı)'
        }

        def _get_cls(s):
            if s == 'AVAILABLE': return 'rt-avail'
            if s == 'FAULT': return 'rt-fault'
            if s == 'OUT_OF_COMM': return 'rt-comm'
            if s == 'MAINTENANCE': return 'rt-maint'
            if s == 'WARNING': return 'rt-warn'
            if s == 'CURTAILMENT': return 'rt-curt'
            if s == 'NO_DATA': return 'rt-comm'
            return 'rt-comm'

        def _make_trb_box(t):
            s = t['status']
            cls = _get_cls(s)
            p_kw = t.get('power_kw')
            c_kw = t.get('capacity_kw', 0)
            w_spd = t.get('wind_speed') or 0.0
            pl_name = t.get('plant', '')
            
            if p_kw is not None:
                if s in ('FAULT', 'MAINTENANCE'):
                    prod_str = "0 kW (Duruşta)"
                elif p_kw >= 1000.0:
                    prod_str = f"{p_kw:,.0f} kW ({p_kw/1000.0:.2f} MW)"
                else:
                    prod_str = f"{p_kw:,.0f} kW"
            else:
                prod_str = "Veri Yok" if s == 'NO_DATA' else "Haberleşme Yok"
                
            d_label = _durum_tr.get(s, s)
            cap_str = f"{c_kw:,.0f} kW" if c_kw > 0 else "-"
            wind_str = f"{w_spd:.1f} m/s" if w_spd > 0 else "-"
            
            tooltip = (
                f"Santral: {pl_name}&#10;"
                f"Türbin: {t['id']}&#10;"
                f"Durum: {d_label}&#10;"
                f"⚡ Anlık Üretim: {prod_str}&#10;"
                f"⚡ Kurulu Güç: {cap_str}&#10;"
                f"💨 Rüzgar: {wind_str}"
            )
            return f"<div class='rt-turbine-box {cls}' title='{tooltip}'>{t['id']}</div>"

        for _pn in sorted(status_data.keys(), key=lambda x: str(x).split(' - ')[-1]):
                _turbinler = status_data[_pn]
                _boxes = "".join([_make_trb_box(t) for t in _turbinler])
                _ad = str(_pn).split(' - ')[-1].upper()
                with _cols[_idx % 3]:
                    st.markdown(f"""<div class="rt-plant-card" style="margin-bottom:12px;">
                        <div class="rt-plant-header"><span>{_ad}</span><span>{len(_turbinler)} TRB</span></div>
                        <div class="rt-turbines-grid">{_boxes}</div>
                    </div>""", unsafe_allow_html=True)
                _idx += 1

    # ---------- ALT: santral ozet tablosu (bos alani doldurur) ----------
        st.markdown("<h4 style='color:#1e293b; font-size:15px; font-weight:800; margin:18px 0 8px 0;'>🏭 Santral Bazinda Durum</h4>",
                    unsafe_allow_html=True)
        _guc = {p['name']: p['power'] for p in plants_data}
        _max_pw = max(_guc.values()) if _guc else 1.0
        _top_ariza = sum(1 for _tl in status_data.values()
                         for t in _tl if t['status'] == 'FAULT')
        _top_a_plant = sum(1 for _tl in status_data.values()
                           if any(t['status'] == 'FAULT' for t in _tl))
        if _top_ariza > 0:
            st.markdown(f"""<div style='background:#fef2f2; border:1px solid #fecaca; border-left:6px solid #dc2626;
                border-radius:8px; padding:10px 16px; margin-bottom:10px; font-size:13.5px; font-weight:700; color:#991b1b;'>
                ⚠️ {_top_a_plant} santralde toplam {_top_ariza} arızalı türbin</div>""", unsafe_allow_html=True)
        else:
            st.markdown("""<div style='background:#f0fdf4; border:1px solid #bbf7d0; border-left:6px solid #21b676;
                border-radius:8px; padding:10px 16px; margin-bottom:10px; font-size:13.5px; font-weight:700; color:#166534;'>
                ✅ Tüm santrallerde arızalı türbin yok</div>""", unsafe_allow_html=True)
        _satirlar = []
        for _i, _pn in enumerate(sorted(status_data.keys(), key=lambda x: str(x).split(' - ')[-1])):
            _tl = status_data[_pn]
            _a = sum(1 for t in _tl if t['status'] == 'AVAILABLE')
            _f = sum(1 for t in _tl if t['status'] == 'FAULT')
            _m = sum(1 for t in _tl if t['status'] == 'MAINTENANCE')
            _w = sum(1 for t in _tl if t['status'] == 'WARNING')
            _o = sum(1 for t in _tl if t['status'] == 'OUT_OF_COMM')
            _pw = _guc.get(_pn, 0.0)
            _kisa = str(_pn).split(' - ')[-1]
            _cls = "has-fault" if _f > 0 else "no-fault"
            if _i % 2 == 1:
                _cls += " zebra"
            _f_tag = f"<span class='rt-tag fault'>{_f}</span>" if _f > 0 else "<span class='rt-tag zero'>0</span>"
            _m_tag = f"<span class='rt-tag maint'>{_m}</span>" if _m > 0 else "<span class='rt-tag zero'>0</span>"
            _w_tag = f"<span class='rt-tag warn'>{_w}</span>" if _w > 0 else "<span class='rt-tag zero'>0</span>"
            _o_tag = f"<span class='rt-tag comm'>{_o}</span>" if _o > 0 else "<span class='rt-tag zero'>0</span>"
            _a_tag = f"<span class='rt-tag avail'>{_a}</span>"
            _bar = f"<div class='rt-minibar'><div style='width:{min(100.0, _pw / _max_pw * 100.0):.0f}%;'></div></div>" if _max_pw > 0 else ""
            _satirlar.append(
                f"<tr class='{_cls}'><td style='font-weight:700; font-size:13.5px;'>{_kisa}</td>"
                f"<td style='text-align:right;'><span class='rt-badge info'>{len(_tl)}</span></td>"
                f"<td style='text-align:right; font-weight:800; font-size:13.5px;'>{_pw:.1f} MW{_bar}</td>"
                f"<td style='text-align:right;'>{_a_tag}</td>"
                f"<td style='text-align:right;'>{_f_tag}</td>"
                f"<td style='text-align:right;'>{_m_tag}</td>"
                f"<td style='text-align:right;'>{_w_tag}</td>"
                f"<td style='text-align:right;'>{_o_tag}</td></tr>")
        st.markdown(f"""<table class='rt-table'>
            <tr><th>Santral</th><th class='num'>Turbin</th><th class='num'>Uretim</th>
            <th class='num' style='color:#21b676;'>Calisan</th><th class='num' style='color:#e74b3c;'>Ariza</th>
            <th class='num' style='color:#1b9dde;'>Bakim</th><th class='num' style='color:#ee9a36;'>Uyari</th>
            <th class='num' style='color:#66717d;'>Hab. Yok</th></tr>
            {"".join(_satirlar)}</table>""", unsafe_allow_html=True)

    # Canlı döngü @st.fragment(run_every=5) tarafından izole yönetilir (tam st.rerun yok)

_rt_govde()
