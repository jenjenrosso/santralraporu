"""
Sekme 0: Genel Konsolide Bakis (Tum Anomaliler)
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu
"""
import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go
import base64
from theme import render_section_header, render_metric_card
from utils.case_pdf_generator import generate_case_dossier_pdf


def _deleted_points_sig(deleted_points) -> tuple:
    """Önbellek imzası için silinen noktaların deterministik içerik özeti.

    `len(...)` yerine içerik kullanılır: aynı sayıda farklı nokta silindiğinde
    (ör. {1,2} -> {1,3}) imza değişir ve sonuç bayat kalmaz.
    """
    try:
        return tuple(sorted(map(str, deleted_points or ())))
    except Exception:
        return ()

def render_tab_consolidated(
    df_scada,
    time_col,
    wind_col,
    power_col,
    active_plant,
    all_turbines,
    min_date,
    max_date,
    build_consolidated_anomalies
):
    """Genel konsolide anomali ozeti ve cok kriterli izleme sekmesini render eder."""
    render_section_header("🌐 Genel Konsolide Anomali Özeti & Çok Kriterli İzleme")
    
    # Tarih aralığı metni
    default_ab_dates = st.session_state.get('global_date_picker', (min_date, max_date))
    if isinstance(default_ab_dates, (tuple, list)) and len(default_ab_dates) == 2:
        date_str_cons = f"{default_ab_dates[0].strftime('%d.%m.%Y')} – {default_ab_dates[1].strftime('%d.%m.%Y')}"
        pass
    elif isinstance(default_ab_dates, (tuple, list)) and len(default_ab_dates) == 1:
        date_str_cons = f"{default_ab_dates[0].strftime('%d.%m.%Y')}"
        pass
    else:
        date_str_cons = "Tüm Veritabanı Dönemi"
        pass
        
    st.markdown(f"""
    <div style='background: #f8fafc; border-left: 4px solid #007BC0; padding: 12px 18px; border-radius: 6px; margin-bottom: 18px; font-size: 13.5px; color: #334155;'>
        📍 <strong>Aktif Santral:</strong> <span style='color: #007BC0; font-weight: bold;'>{active_plant}</span> &nbsp;|&nbsp; 
        📅 <strong>Analiz Dönemi:</strong> <strong>{date_str_cons}</strong> &nbsp;|&nbsp; 
        ⚡ <strong>Kapsam:</strong> Power Curve, Yaw Offset Hatası, Pitch Dinamikleri, Utility Availability ve Saha Manuel Tespitleri
    </div>
    """, unsafe_allow_html=True)
    
    with st.spinner("Tüm anomali motorları ve kayıtlar taranıyor..."):
        # Satır seçimi gibi masum etkileşimlerde tespiti tekrar koşturma:
        # filtre imzası değişmedikçe oturumdaki sonucu kullan.
        _cons_sig = None
        try:
            _ct = df_scada[time_col]
            _cons_sig = (
                str(active_plant), str(default_ab_dates),
                str(st.session_state.get('use_curtailment_filter', True)),
                str(st.session_state.get('pc_threshold_pct', 10.0)),
                str(st.session_state.get('use_air_density_correction', False)),
                str(st.session_state.get('yaw_threshold_deg', 5.0)),
                str(st.session_state.get('pitch_threshold_deg', 2.5)),
                str(st.session_state.get('avail_threshold_pct', 95.0)),
                _deleted_points_sig(st.session_state.get('deleted_points', set())),
                len(df_scada), str(_ct.min()), str(_ct.max()),
            )
        except Exception:
            _cons_sig = None
        if _cons_sig is not None and st.session_state.get('_cons_sig') == _cons_sig and 'all_cons_list' in st.session_state:
            all_cons_list = st.session_state['all_cons_list']
        else:
            all_cons_list = build_consolidated_anomalies(df_scada, time_col, wind_col, power_col, active_plant, all_turbines)
            st.session_state['_cons_sig'] = _cons_sig
            st.session_state['all_cons_list'] = all_cons_list
            try:
                import gc
                gc.collect()
                from utils.state_manager import release_os_memory
                release_os_memory()
            except Exception:
                pass

    # 1. KPI Metrik Kartları
    tot_cnt = len(all_cons_list)
    auto_cnt = sum(1 for x in all_cons_list if "Otomatik" in x.get('detection_type', ''))
    man_cnt = sum(1 for x in all_cons_list if "Manuel" in x.get('detection_type', ''))
    tot_loss_mwh = sum(float(x.get('impact_mwh', 0.0) or 0.0) for x in all_cons_list)
    crit_cnt = sum(1 for x in all_cons_list if "Kritik" in str(x.get('severity', '')))
    
    ck1, ck2, ck3, ck4, ck5 = st.columns(5)
    with ck1:
        render_metric_card("Toplam Anomali", f"{tot_cnt}", "tespit", "red" if tot_cnt > 0 else "green")
    with ck2:
        render_metric_card("Otomatik SCADA", f"{auto_cnt}", "algoritma tespiti", "blue")
    with ck3:
        render_metric_card("Manuel Tespit", f"{man_cnt}", "mühendis/saha kaydı", "orange" if man_cnt > 0 else "blue")
    with ck4:
        render_metric_card("Kümülatif Kayıp", f"{tot_loss_mwh:,.1f}", "MWh", "red" if tot_loss_mwh > 0 else "green")
    with ck5:
        render_metric_card("Kritik Müdahale", f"{crit_cnt}", "acil türbin", "red" if crit_cnt > 0 else "green")

    # 2. Filtre ve Arama Çubuğu
    st.markdown("<br>", unsafe_allow_html=True)
    cf1, cf2, cf3, cf4, cf5 = st.columns([1.8, 1.6, 1.4, 1.8, 1.8])
    with cf1:
        cat_fil = st.selectbox("🏷️ Kategori:", ["Tümü", "Power Curve", "Yaw Misalignment", "Blade Pitch", "Utility Availability", "Manuel Tespit"], key="cons_cat_sel")
    with cf2:
        type_fil = st.selectbox("⚙️ Tespit Türü:", ["Tümü", "🤖 Otomatik (SCADA)", "👤 Manuel (Mühendis)"], key="cons_type_sel")
    with cf3:
        sev_fil = st.selectbox("🚨 Öncelik Derecesi:", ["Tümü", "🔴 Kritik", "🟠 Yüksek", "🟡 Orta"], key="cons_sev_sel")
    with cf4:
        act_fil = st.selectbox("📌 Aksiyon Durumu:", ["Tümü", "🟢 Açık Olanlar", "🟣 Kapatılan / Çözülenler", "⚪ Bildirilmeyenler"], key="cons_act_stat_fil")
    with cf5:
        all_plant_turbs = sorted(list(set([str(t).strip() for t in all_turbines] + [str(x.get('turbine', '')).strip() for x in all_cons_list if x.get('turbine')])))
        turb_fil = st.selectbox("🔍 Türbin Seçimi:", ["Tümü"] + all_plant_turbs, key="cons_turb_sel")

    # Filtreleme
    filtered_cons = all_cons_list[:]
    if cat_fil != "Tümü":
        filtered_cons = [x for x in filtered_cons if cat_fil.lower() in x.get('category', '').lower()]
    if type_fil != "Tümü":
        if "Otomatik" in type_fil:
            filtered_cons = [x for x in filtered_cons if "Otomatik" in x.get('detection_type', '')]
        else:
            filtered_cons = [x for x in filtered_cons if "Manuel" in x.get('detection_type', '')]
    if sev_fil != "Tümü":
        filtered_cons = [x for x in filtered_cons if sev_fil.split()[-1].lower() in str(x.get('severity', '')).lower()]
    if act_fil != "Tümü":
        if "Açık" in act_fil:
            filtered_cons = [x for x in filtered_cons if x.get('action_state') == 'open']
        elif "Kapatılan" in act_fil or "Çözülen" in act_fil:
            filtered_cons = [x for x in filtered_cons if x.get('action_state') == 'closed']
        elif "Bildirilmeyenler" in act_fil:
            filtered_cons = [x for x in filtered_cons if x.get('action_state') == 'none']
    if turb_fil != "Tümü":
        filtered_cons = [x for x in filtered_cons if str(x.get('turbine', '')).strip().lower() == turb_fil.lower()]

    # 3. Konsolide Anomali Tablosu & PDF Detay İnceleme Modu
    render_section_header(f"📋 Santral Geneli Konsolide Anomali Listesi ({len(filtered_cons)} Kayıt)")
    if filtered_cons:
        # PDF Modal Diyaloğu
        @st.dialog("📄 Teknik Anomali & Vaka Detay Dosyası (PDF)", width="large")
        def _render_case_pdf_dialog(target_item):
            pdf_bytes = generate_case_dossier_pdf(
                item=target_item,
                plant_name=active_plant,
                df_scada=df_scada[df_scada['Turbine'] == target_item.get('turbine')] if 'Turbine' in df_scada.columns else df_scada,
                time_col=time_col,
                wind_col=wind_col,
                power_col=power_col
            )
            b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
            
            d_col1, d_col2 = st.columns([3, 1])
            with d_col1:
                st.markdown(f"#### 📑 {target_item['turbine']} — {target_item['category']}")
                act_info_txt = f" | Aksiyon: **{target_item.get('action_status', '')}**" if target_item.get('action_status') else ""
                st.caption(f"Santral: **{active_plant}** | Tespit: **{target_item.get('detection_timestamp', '-')}** | Önem: **{target_item.get('severity', '-')}** | Kayıp: **{target_item.get('impact_mwh', 0.0):,.1f} MWh**{act_info_txt}")
            with d_col2:
                safe_t = str(target_item['turbine']).replace(' ', '_')
                safe_c = str(target_item['category']).replace(' ', '_')
                st.download_button(
                    label="📥 PDF Dosyasını İndir",
                    data=pdf_bytes,
                    file_name=f"Anomali_Case_{safe_t}_{safe_c}.pdf",
                    mime="application/pdf",
                    type="primary",
                    width="stretch"
                )
            
            st.markdown(
                f'<iframe src="data:application/pdf;base64,{b64_pdf}#toolbar=1&navpanes=0&view=FitH" width="100%" height="760px" type="application/pdf" style="border: 1px solid #cbd5e1; border-radius: 8px; box-shadow: 0 4px 12px rgba(0,0,0,0.08);"></iframe>',
                unsafe_allow_html=True
            )

        render_section_header("📊 Toplu Veri Grid Görünümü")

        df_cons_table = pd.DataFrame([
            {
                "Tespit Tarih & Saati": item["detection_timestamp"],
                "Tespit Türü": item["detection_method"],
                "Türbin Kodu": item["turbine"],
                "Anomali Kategorisi": item["category"],
                "Önem / Şiddet": item["severity"],
                "Kayıp (MWh)": f"{item['impact_mwh']:,.1f} MWh",
                "Sapma / Durum": item["deviation_desc"],
                "Teşhis / Kök Neden": item["diagnosis"],
                "Önerilen Aksiyon": item["action"],
                "Aksiyon Takibi": item["action_status"]
            }
            for item in filtered_cons
        ])
        st.dataframe(df_cons_table, width="stretch", hide_index=True,
                       on_select="rerun", selection_mode="single-row", key="cons_table_sel")

        # Hızlı seçim ve aksiyon paneli (tabloda tıklanan satır PDF'i besler)
        st.markdown("<br>", unsafe_allow_html=True)
        _sel_rows = []
        try:
            _sel_rows = list((st.session_state.get('cons_table_sel', {}).get('selection', {}) or {}).get('rows', []) or [])
        except Exception:
            _sel_rows = []
        _sel_idx = _sel_rows[0] if _sel_rows and 0 <= _sel_rows[0] < len(filtered_cons) else 0
        col_qc2, col_qc3 = st.columns([1.2, 1.2])
        active_target_item = filtered_cons[_sel_idx]
        st.caption(f"Seçili vaka: **{active_target_item['turbine']} — {active_target_item['category']}** ({active_target_item['detection_timestamp']})")

        with col_qc2:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            btn_open_modal = st.button("📄 Detay PDF Aç (Demo)", type="primary", width="stretch", key="btn_open_pdf_modal")
            
        with col_qc3:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            toggle_inline = st.checkbox("👁️ PDF Önizleme Paneli", value=False, key="toggle_pdf_preview_mode")

        if btn_open_modal:
            _render_case_pdf_dialog(active_target_item)

        # PDF Görüntüleme Modu Paneli
        if toggle_inline:
            st.markdown(
                f"<div style='margin-top: 14px; margin-bottom: 8px; padding: 10px 14px; background: #F8FAFC; border-left: 4px solid #007BC0; border-radius: 6px;'>"
                f"<span style='font-weight: 700; color: #0F2D59; font-size: 14px;'>📄 Canlı PDF Önizleme: {active_target_item['turbine']} — {active_target_item['category']}</span>"
                f"<span style='color: #64748B; font-size: 12px; margin-left: 12px;'>Aksiyon Durumu: <b>{active_target_item.get('action_status', 'Bildirilmedi')}</b></span>"
                f"</div>",
                unsafe_allow_html=True
            )
            
            inline_pdf = generate_case_dossier_pdf(
                item=active_target_item,
                plant_name=active_plant,
                df_scada=df_scada[df_scada['Turbine'] == active_target_item.get('turbine')] if 'Turbine' in df_scada.columns else df_scada,
                time_col=time_col,
                wind_col=wind_col,
                power_col=power_col
            )
            b64_inline = base64.b64encode(inline_pdf).decode("utf-8")
            
            ci1, ci2, ci3 = st.columns([2.5, 1.2, 1.3])
            with ci1:
                st.markdown(
                    f"**Vaka:** `{active_target_item['turbine']}` &nbsp;|&nbsp; **Kategori:** `{active_target_item['category']}` &nbsp;|&nbsp; "
                    f"**Önem:** {active_target_item['severity']} &nbsp;|&nbsp; **Kayıp:** `{active_target_item['impact_mwh']:,.1f} MWh`"
                )
            with ci2:
                st.download_button(
                    label="📥 PDF Dosyasını İndir",
                    data=inline_pdf,
                    file_name=f"Case_{active_target_item['turbine']}_{active_target_item['category'].replace(' ', '_')}.pdf",
                    mime="application/pdf",
                    key=f"dl_inline_pdf_{_sel_idx}",
                    width="stretch"
                )
            with ci3:
                btn_fullscreen = st.button("🗖 Tam Ekran Modal Aç (Demo)", width="stretch", key=f"btn_fs_modal_{_sel_idx}")
                if btn_fullscreen:
                    _render_case_pdf_dialog(active_target_item)
            
            st.markdown(
                f'<iframe src="data:application/pdf;base64,{b64_inline}#toolbar=1&navpanes=0&view=FitH" width="100%" height="780px" type="application/pdf" style="border: 1px solid #cbd5e1; border-radius: 8px; box-shadow: 0 4px 12px rgba(0,0,0,0.08);"></iframe>',
                unsafe_allow_html=True
            )
    else:
        st.success("🎉 Harika! Seçilen filtreleme kriterlerine uygun herhangi bir anomali bulunmuyor.")

    # 6. Sekme Yönlendirme Bilgi Kutusu
    st.markdown("<br>", unsafe_allow_html=True)
    st.info("💡 **Detaylı Analiz & Aksiyon İpuçları:**\n\nYukarıdaki **Power Curve**, **Pitch Dinamikleri** veya **Utility Availability** sekmelerine tıklayarak türbin bazlı tekil eğrileri, scatter kıyaslamalarını inceleyebilir ve **açık aksiyon takibi** başlatabilirsiniz.")

