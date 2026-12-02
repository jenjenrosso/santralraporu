"""
Sekme 5: Manuel Ariza & Warning Bildirimi (OEM)
Borusan EnBW Enerji — Ruzgar Santrali Isletme Platformu
"""
import streamlit as st
import pandas as pd
import numpy as np
import os
from datetime import datetime, timedelta
from theme import render_section_header

def render_tab_manual(
    active_plant,
    all_turbines,
    all_user_options,
    default_selected_cc,
    current_user_name,
    current_user_email,
    current_user_role,
    dispatch_outlook_mail
):
    """Manuel ariza ve warning bildirim sekmesini render eder."""
    render_section_header("📝 Manuel Türbin Arıza & Warning Bildirimi (Türbin Üreticisi / OEM)")
    st.markdown("""
    Bu ekrandan SCADA loglarındaki veya sahadaki uyarı/arıza (**Warning & Alarm**) olaylarını doğrudan seçerek veya manuel satırlar ekleyerek türbin üreticisine (**GE Vernova, Vestas, Nordex, Siemens Gamesa vb.**) kurumsal formatta e-posta tablosu ve otomatik açık aksiyon kaydı oluşturabilirsiniz.
    """)

    # 1. Varsayılan OEM ve Alıcı / CC Bilgilerini Tespit Et
    default_oem_map = {
        "GE Vernova": {
            "to": ["Kosar, Ozgur (GE Vernova, consultant) <ozgur.kosar@gevernova.com>", "berke.buzdemi@gevernova.com"],
            "cc_tags": ["Ali ÇAKMAK", "Tolga AYDIN", "Cihan SAĞDIÇ", "DBL_BENBW_Maintenance_Unit", "DBL_BENBW_Saros_Users"],
            "events_hint": "EVENT_1209 (HSSL / HSLA, Line converter), EVENT_1205 (Converter)"
        },
        "Vestas": {
            "to": ["vestas.service.tr@vestas.com", "burak.kaya@vestas.com"],
            "cc_tags": ["Can Yakut", "Murat Özşahin", "Serkan Erçin Gültekin", "Sefa Zengin", "DBL_BENBW_Maintenance_Unit"],
            "events_hint": "Event 144 (Extreme Wind / Anemometer), Event 212 (Pitch Axis Deviation)"
        },
        "Nordex": {
            "to": ["service-turkey@nordex-online.com"],
            "cc_tags": ["Serkan Erçin Gültekin", "Ali Rıza Yaman", "DBL_BENBW_Maintenance_Unit"],
            "events_hint": "E-042 (Generator Bearing Overheat), E-108 (Inverter Trip)"
        },
        "Siemens Gamesa": {
            "to": ["onshore.service.tr@siemensgamesa.com"],
            "cc_tags": ["Serkan Erçin Gültekin", "Sefa Zengin", "DBL_BENBW_Maintenance_Unit"],
            "events_hint": "Alarm 3012 (Pitch Cylinder Pressure), Alarm 4050 (Converter Fault)"
        }
    }

    # Aktif santralin türbin modeline göre OEM tahmin et
    detected_oem = "GE Vernova" if "Saros" in active_plant else ("Vestas" if any(p in active_plant for p in ["Bandirma", "Koru", "Fuat", "Harmanlik", "Kartaldagi", "Mut"]) else ("Siemens Gamesa" if "Balabanli" in active_plant or "Kiyikoy" in active_plant else "Nordex"))
    oem_keys = list(default_oem_map.keys())
    oem_idx = oem_keys.index(detected_oem) if detected_oem in oem_keys else 0

    with st.container():
        c_top1, c_top2, c_top3 = st.columns([1.8, 1.8, 2.4])
        with c_top1:
            sel_oem = st.selectbox("🏭 Muhatap Türbin Üreticisi (OEM):", oem_keys, index=oem_idx, key="man_oem_select")
        with c_top2:
            sel_plant = st.text_input("📍 Santral Adı:", value=active_plant, disabled=True, key="man_plant_disp")
        with c_top3:
            raw_turbs = all_turbines if all_turbines else [f"T{i:02d}" for i in range(1, 30)]
            avail_turbs = ["Tüm Türbinler"] + raw_turbs
            sel_turb = st.selectbox("🌪️ Bildirime Konu Türbin:", avail_turbs, index=0, key="man_turb_select")

    st.markdown("<br>", unsafe_allow_html=True)

    # 2. Üreticiye Özel Alıcı & CC Dağıtım Listesi (Otomatik Öneri & Arama Destekli)
    oem_info = default_oem_map.get(sel_oem, default_oem_map["GE Vernova"])
    
    with st.expander("📬 E-Posta Dağıtım & Muhatap Listesi (To & CC)", expanded=True):
        # Seçenek havuzlarını oluştur
        to_options = list(dict.fromkeys(oem_info["to"] + list(all_user_options.keys())))
        
        cc_options = list(all_user_options.keys())
        for cc_tag in oem_info.get("cc_tags", []):
            matched = False
            for u_lbl in all_user_options.keys():
                if any(part.lower() in u_lbl.lower() for part in cc_tag.split() if len(part) > 2):
                    matched = True
                    break
            if not matched and cc_tag not in cc_options:
                cc_options.append(cc_tag)

        default_to_sel = [x for x in oem_info["to"] if x in to_options]
        
        default_cc_sel = []
        for cc_tag in oem_info.get("cc_tags", []):
            for u_lbl in all_user_options.keys():
                if any(part.lower() in u_lbl.lower() for part in cc_tag.split() if len(part) > 2):
                    if u_lbl not in default_cc_sel:
                        default_cc_sel.append(u_lbl)
        if not default_cc_sel:
            default_cc_sel = default_selected_cc[:3] if default_selected_cc else []

        col_to, col_cc = st.columns(2)
        with col_to:
            selected_to = st.multiselect(
                "📥 Kime (To) — Otomatik Öneri & Arama:",
                options=to_options,
                default=default_to_sel,
                help="Yazmaya başlayarak muhatap adı veya e-posta arayabilir, listeden tek tıkla seçebilirsiniz.",
                key=f"man_to_multi_{sel_oem}"
            )
            extra_to_str = st.text_input(
                "➕ Listede Olmayan Harici Alıcı (To) Varsa:",
                placeholder="Örn: servis.sorumlusu@oem.com",
                key=f"man_extra_to_{sel_oem}",
                help="Listede bulunmayan yeni e-posta adreslerini aralarına noktalı virgül (;) koyarak ekleyebilirsiniz."
            )
        with col_cc:
            selected_cc = st.multiselect(
                "📋 Bilgi (CC) — Santral Şefi, Bakım & Üst Yönetim (Otomatik Öneri):",
                options=cc_options,
                default=default_cc_sel,
                help="Yazmaya başlayarak (Örn: 'Mehmet', 'Serkan', 'Bakım', 'Sefa') kişi veya birim arayabilir, listeden tek tıkla seçebilirsiniz.",
                key=f"man_cc_multi_{sel_oem}"
            )
            extra_cc_str = st.text_input(
                "➕ Listede Olmayan Harici Bilgi (CC) Varsa:",
                placeholder="Örn: mudurluk@borusan.com",
                key=f"man_extra_cc_{sel_oem}",
                help="Listede bulunmayan yeni bilgi e-postalarını aralarına noktalı virgül (;) koyarak ekleyebilirsiniz."
            )

    st.markdown("<br>", unsafe_allow_html=True)

    # 3. Arıza & Warning Olay Parametreleri
    render_section_header("⚠️ Arıza / Warning Olayı & Tanımlama")
    st.caption("Aşağıdaki alanları manuel doldurabilir veya tablonun altından SCADA olay kütüğünden otomatik çekebilirsiniz. (Default olarak boş bırakılmıştır)")
    
    col_w1, col_w2, col_w3 = st.columns([1.5, 1.8, 2.7])
    with col_w1:
        event_id_input = st.text_input("🏷️ Event / Hata Kodu:", value=st.session_state.get('man_event_id', ""), placeholder="Örn: 754.0, EVENT_1209, 144", key="man_event_id")
    with col_w2:
        category_options = ["", "Line converter", "Converter", "Pitch System", "Yaw System", "Generator", "Main Bearing", "Gearbox", "Grid / Trafo", "Anemometer / Sensör", "Manufacturer", "Diğer"]
        cur_cat = st.session_state.get('man_event_cat', "")
        cat_idx = category_options.index(cur_cat) if cur_cat in category_options else 0
        event_cat_raw = st.selectbox("📂 Alt Sistem / Kategori:", category_options, index=cat_idx, format_func=lambda x: "Seçiniz (Boş)" if x == "" else x, key="man_event_cat")
        event_cat_input = event_cat_raw if event_cat_raw != "" else ""
    with col_w3:
        event_desc_input = st.text_input("📝 Arıza / Warning Açıklaması:", value=st.session_state.get('man_event_desc', ""), placeholder="Örn: Sludge pitch hydr. station, HSSL / HSLA vb.", key="man_event_desc")

    st.markdown("<br>", unsafe_allow_html=True)

    # 4. Arıza Tablosu Oluşturucu
    render_section_header("📊 Arıza / Duruş Sıklık Tablosu")

    tab_data_mode = st.radio(
        "Veri Giriş Yöntemi:",
        ["✍️ Tabloyu Doğrudan Düzenle (Manuel Satırlar Ekle / Çıkar)", "📥 Santral Olay Günlüğünden (SCADA Event Parquet) Otomatik Çek"],
        horizontal=True,
        key="man_tab_data_mode"
    )

    if 'manual_warning_table' not in st.session_state or st.session_state.get('manual_warning_table_turb') != sel_turb:
        st.session_state['manual_warning_table'] = pd.DataFrame([
            {
                "System": str(sel_turb) if sel_turb != "Tüm Türbinler" else (raw_turbs[0] if raw_turbs else "WTG01"),
                "Start Time": (datetime.now() - timedelta(days=2, hours=4)).strftime('%Y-%m-%d %H:%M:%S'),
                "End Time": (datetime.now() - timedelta(days=2, hours=3)).strftime('%Y-%m-%d %H:%M:%S'),
                "Duration (hh:mm:ss)": "01:00:00",
                "Event ID": event_id_input or "",
                "Category": event_cat_input or "",
                "Description": event_desc_input or "",
                "Unproduced Energy (kWh)": 0.0
            }
        ])
        st.session_state['manual_warning_table_turb'] = sel_turb

    if tab_data_mode == "📥 Santral Olay Günlüğünden (SCADA Event Parquet) Otomatik Çek":
        from config.data_paths import oku_event as _dp_oku_m
        event_files = [str(_dp_oku_m(active_plant)), str(_dp_oku_m("Tümü"))]
        found_ev_file = next((f for f in event_files if os.path.exists(f)), None)
        
        if found_ev_file:
            try:
                from loaders.parquet_loader import load_parquet_cached
                df_ev_raw = load_parquet_cached(found_ev_file, copy=False)
                if sel_turb == "Tüm Türbinler":
                    df_ev_turb = df_ev_raw
                else:
                    df_ev_turb = df_ev_raw[df_ev_raw['Turbine'].astype(str).str.upper() == str(sel_turb).upper()]
                    if df_ev_turb.empty and 'Turbine' in df_ev_raw.columns:
                        turb_digits = "".join(filter(str.isdigit, str(sel_turb)))
                        if turb_digits:
                            df_ev_turb = df_ev_raw[df_ev_raw['Turbine'].astype(str).str.contains(turb_digits)]
                
                if not df_ev_turb.empty:
                    st.success(f"✅ `{found_ev_file}` dosyasından **{len(df_ev_turb)} adet** olay günlüğü bulundu.")
                    col_ev1, col_ev2 = st.columns([2, 3])
                    with col_ev1:
                        distinct_events = df_ev_turb['Event text'].dropna().unique().tolist() if 'Event text' in df_ev_turb.columns else []
                        sel_event_text = st.selectbox("Filtrelenecek Olay Tanımı:", ["Tümü"] + distinct_events[:20], key="ev_filter_text")
                    with col_ev2:
                        fetch_count = st.slider("Son Kaç Olayı Tabloya Yükle:", min_value=1, max_value=25, value=5, key="ev_fetch_count")
                        
                    if st.button("🔄 Olayları Tabloya Aktar", key="btn_load_events_to_table"):
                        df_to_load = df_ev_turb
                        if sel_event_text != "Tümü":
                            df_to_load = df_to_load[df_to_load['Event text'] == sel_event_text]
                        df_to_load = df_to_load.tail(fetch_count)
                        
                        new_rows = []
                        for _, ev_r in df_to_load.iterrows():
                            dur_str = str(ev_r.get('Duration', '00:10:00'))
                            _raw_calc_loss = ev_r.get('Calculated Lost kWh (Selected)', ev_r.get('Calculated Lost kWh (IEC)', ev_r.get('Calculated Lost kWh (Standart)', 0.0)))
                            loss_kwh = float(_raw_calc_loss) if pd.notna(_raw_calc_loss) else 0.0
                            ev_id = str(ev_r.get('Event') or ev_r.get('Event ID') or event_id_input)
                            ev_cat = str(ev_r.get('Category') or event_cat_input)
                            ev_desc = str(ev_r.get('Event text') or ev_r.get('Description') or event_desc_input)
                            st_time = str(ev_r.get('Time from', ''))
                            et_time = str(ev_r.get('Time to', ''))
                            
                            new_rows.append({
                                "System": str(ev_r.get('Turbine', sel_turb)),
                                "Start Time": st_time[:19],
                                "End Time": et_time[:19],
                                "Duration (hh:mm:ss)": dur_str,
                                "Event ID": ev_id,
                                "Category": ev_cat,
                                "Description": ev_desc,
                                "Unproduced Energy (kWh)": round(loss_kwh, 1)
                            })
                        if new_rows:
                            st.session_state['manual_warning_table'] = pd.DataFrame(new_rows)
                            first_ev = new_rows[0]
                            st.session_state['man_event_id'] = str(first_ev.get('Event ID', ''))
                            st.session_state['man_event_desc'] = str(first_ev.get('Description', ''))
                            c_cand = str(first_ev.get('Category', ''))
                            if c_cand in category_options:
                                st.session_state['man_event_cat'] = c_cand
                            st.session_state.pop('_man_email_fp', None)
                            st.session_state.pop('man_email_subj', None)
                            st.session_state.pop('man_email_intro', None)
                            st.success(f"✅ {len(new_rows)} adet olay başarıyla tabloya aktarıldı!")
                            st.rerun()
                else:
                    st.info(f"ℹ️ {sel_turb} için olay kütüğünde eşleşen kayıt bulunamadı. Tabloyu aşağıdan doğrudan düzenleyebilirsiniz.")
            except Exception as ev_err:
                st.warning(f"Olay günlüğü yüklenirken bir not oluştu: {ev_err}")
        else:
            st.info("ℹ️ Henüz bu santrale ait olay kütüğü parquet dosyası bulunmuyor. Aşağıdaki tablodan satırları doğrudan düzenleyebilirsiniz.")

    edited_df = st.data_editor(
        st.session_state['manual_warning_table'],
        num_rows="dynamic",
        width="stretch",
        key="man_warning_editor",
        column_config={
            "System": st.column_config.TextColumn("System / Türbin", required=True, width="medium"),
            "Start Time": st.column_config.TextColumn("Başlangıç Zamanı", required=True, width="medium"),
            "End Time": st.column_config.TextColumn("Bitiş Zamanı", required=True, width="medium"),
            "Duration (hh:mm:ss)": st.column_config.TextColumn("Süre (hh:mm:ss)", required=True, width="small"),
            "Event ID": st.column_config.TextColumn("Event ID / Kodu", required=True, width="small"),
            "Category": st.column_config.TextColumn("Alt Sistem / Kategori", required=True, width="medium"),
            "Description": st.column_config.TextColumn("Hata Açıklaması", required=True, width="large"),
            "Unproduced Energy (kWh)": st.column_config.NumberColumn("Kayıp (kWh)", format="%.1f", min_value=0.0)
        }
    )

    # Otomatik Toplam Hesaplama
    try:
        tot_unproduced_kwh = float(edited_df["Unproduced Energy (kWh)"].fillna(0).sum())
    except Exception:
        tot_unproduced_kwh = 0.0
    tot_unproduced_mwh = tot_unproduced_kwh / 1000.0
    row_count = len(edited_df)

    col_m1, col_m2, col_m3 = st.columns(3)
    with col_m1:
        st.metric("Toplam Olay Satırı", f"{row_count} Olay")
    with col_m2:
        st.metric("Toplam Üretilmeyen Enerji", f"{tot_unproduced_kwh:,.1f} kWh", delta=f"{tot_unproduced_mwh:,.2f} MWh", delta_color="inverse")
    with col_m3:
        st.metric("Bildirilen Türbin", "Tüm Türbinler" if sel_turb == "Tüm Türbinler" else str(sel_turb))

    st.markdown("<br>", unsafe_allow_html=True)

    # 5. E-Posta Önizleme ve HTML Şablon Oluşturucu
    render_section_header("📧 E-Posta Önizleme & Gönderim Paneli")

    # Tablodan ve inputlardan dinamik arıza bilgilerini tespit et
    table_event_ids = [str(x) for x in edited_df['Event ID'].dropna().unique() if str(x).strip() and str(x).strip() != "None"] if 'Event ID' in edited_df.columns else []
    table_descs = [str(x) for x in edited_df['Description'].dropna().unique() if str(x).strip() and str(x).strip() != "None"] if 'Description' in edited_df.columns else []
    table_cats = [str(x) for x in edited_df['Category'].dropna().unique() if str(x).strip() and str(x).strip() != "None"] if 'Category' in edited_df.columns else []

    eff_event_id = event_id_input.strip() or (table_event_ids[0] if table_event_ids else "")
    eff_event_desc = event_desc_input.strip() or (table_descs[0] if table_descs else "")
    eff_event_cat = event_cat_input.strip() or (table_cats[0] if table_cats else "")

    turb_label = "Tüm Türbinler" if sel_turb == "Tüm Türbinler" else sel_turb
    turb_str_intro = "tüm türbinler genelinde" if sel_turb == "Tüm Türbinler" else f"{sel_turb} türbininde"

    event_parts = [p for p in [eff_event_id, eff_event_desc] if p]
    event_label = " - ".join(event_parts) if event_parts else "arıza / warning"

    loss_stat_str = f" (Toplam {row_count} olayda yaklaşık {tot_unproduced_kwh:,.1f} kWh / {tot_unproduced_mwh:,.2f} MWh üretim kaybı)" if row_count > 0 else ""

    computed_subject = f"YNT: {turb_label} {event_label}".strip()
    computed_intro = f"Selamlar,\n\n{active_plant} sahasında {turb_str_intro} {event_label} arıza gelme sıklığı aşağıdaki tabloda görülmektedir.{loss_stat_str}\n\nGerekli kontrollerin yapılmasını rica ederim.\nSaygılarımla"

    # Dinamik Fingerprint: Türbin, Event, Açıklama veya Tablo Satır Sayısı değiştikçe otomatik güncelle
    current_fp = f"{sel_turb}_{eff_event_id}_{eff_event_desc}_{row_count}_{tot_unproduced_kwh:.0f}"
    if st.session_state.get('_man_email_fp') != current_fp:
        st.session_state['man_email_subj'] = computed_subject
        st.session_state['man_email_intro'] = computed_intro
        st.session_state['_man_email_fp'] = current_fp

    col_sub1, col_sub2 = st.columns([3.5, 1])
    with col_sub1:
        email_subject = st.text_input("📌 E-Posta Konusu (Subject):", value=st.session_state.get('man_email_subj', computed_subject), key="man_email_subj")
    with col_sub2:
        st.write("")
        st.write("")
        st.caption("✨ Konu ve açıklama tablodaki güncel verilere göre otomatik güncellenir.")

    custom_intro = st.text_area("✉️ E-Posta Açıklama / Giriş Metni:", value=st.session_state.get('man_email_intro', computed_intro), height=100, key="man_email_intro")

    table_rows_html = ""
    for _, row in edited_df.iterrows():
        table_rows_html += f"""
        <tr style='border-bottom: 1px solid #dbeafe;'>
            <td style='padding: 8px 12px; font-size: 12px; color: #1e293b; border: 1px solid #cbd5e1; text-align: center; font-weight: bold;'>{row.get('System', '')}</td>
            <td style='padding: 8px 12px; font-size: 12px; color: #1e293b; border: 1px solid #cbd5e1; text-align: center;'>{row.get('Start Time', '')}</td>
            <td style='padding: 8px 12px; font-size: 12px; color: #1e293b; border: 1px solid #cbd5e1; text-align: center;'>{row.get('End Time', '')}</td>
            <td style='padding: 8px 12px; font-size: 12px; color: #1e293b; border: 1px solid #cbd5e1; text-align: center;'>{row.get('Duration (hh:mm:ss)', '')}</td>
            <td style='padding: 8px 12px; font-size: 12px; color: #007BC0; border: 1px solid #cbd5e1; text-align: center; font-weight: bold;'>{row.get('Event ID', '')}</td>
            <td style='padding: 8px 12px; font-size: 12px; color: #1e293b; border: 1px solid #cbd5e1;'>{row.get('Category', '')}</td>
            <td style='padding: 8px 12px; font-size: 12px; color: #1e293b; border: 1px solid #cbd5e1;'>{row.get('Description', '')}</td>
            <td style='padding: 8px 12px; font-size: 12px; color: #dc2626; border: 1px solid #cbd5e1; text-align: right; font-weight: bold;'>{float(row.get('Unproduced Energy (kWh)', 0.0) or 0.0):,.1f}</td>
        </tr>
        """

    table_rows_html += f"""
    <tr style='background-color: #f1f5f9; font-weight: bold; border-top: 2px solid #007BC0;'>
        <td colspan='7' style='padding: 9px 12px; font-size: 12px; color: #0f172a; border: 1px solid #cbd5e1; text-align: right;'>TOPLAM ÜRETİLMEYEN ENERJİ KAYBI:</td>
        <td style='padding: 9px 12px; font-size: 12.5px; color: #dc2626; border: 1px solid #cbd5e1; text-align: right;'>{tot_unproduced_kwh:,.1f} kWh ({tot_unproduced_mwh:,.2f} MWh)</td>
    </tr>
    """

    intro_html = custom_intro.replace(chr(10), "<br>")
    full_html_email = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>
            body {{ font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; color: #1e293b; line-height: 1.6; margin: 0; padding: 15px; }}
            .email-container {{ max-width: 950px; background-color: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 25px; }}
            .header-banner {{ background: linear-gradient(135deg, #007BC0 0%, #004D7A 100%); color: white; padding: 14px 20px; border-radius: 6px; margin-bottom: 20px; }}
            .header-banner h3 {{ margin: 0; font-size: 16px; font-weight: 600; letter-spacing: 0.3px; }}
            .header-banner p {{ margin: 3px 0 0 0; font-size: 12px; opacity: 0.9; }}
            .intro-text {{ font-size: 13.5px; color: #1e293b; margin-bottom: 20px; }}
            .data-table {{ width: 100%; border-collapse: collapse; margin-top: 15px; font-size: 12px; }}
            .data-table th {{ background-color: #007BC0; color: #ffffff; padding: 9px 12px; text-align: center; border: 1px solid #006699; font-weight: 600; font-size: 12px; }}
            .closing-text {{ margin-top: 25px; font-size: 13.5px; color: #334155; }}
            .signature {{ margin-top: 20px; padding-top: 15px; border-top: 1.5px solid #e2e8f0; font-size: 12.5px; color: #64748b; }}
            .signature strong {{ color: #007BC0; }}
        </style>
    </head>
    <body>
        <div class="email-container">
            <div class="header-banner">
                <h3>⚡ BORUSAN EnBW ENERJİ — TÜRBİN ARIZA & WARNING BİLDİRİMİ</h3>
                <p>Santral: {active_plant} | Türbin: {sel_turb} | Muhatap: {sel_oem} | Tarih: {datetime.now().strftime('%d.%m.%Y %H:%M')}</p>
            </div>
            
            <div class="intro-text">
                {intro_html}
            </div>

            <table class="data-table">
                <thead>
                    <tr>
                        <th>System</th>
                        <th>Start Time</th>
                        <th>End Time</th>
                        <th>Duration (hh:mm:ss)</th>
                        <th>Event ID</th>
                        <th>Category</th>
                        <th>Description</th>
                        <th>Unproduced Energy (kWh)</th>
                    </tr>
                </thead>
                <tbody>
                    {table_rows_html}
                </tbody>
            </table>

            <div class="signature">
                <p><strong>{current_user_name}</strong><br>
                {current_user_role}<br>
                Borusan EnBW Enerji — {active_plant}<br>
                E-Posta: {current_user_email}</p>
            </div>
        </div>
    </body>
    </html>
    """

    with st.expander("👁️ Canlı E-Posta Önizlemesi (Outlook Görünümü)", expanded=True):
        st.components.v1.html(full_html_email, height=450, scrolling=True)

    # 6. Gönderim & Aksiyon Kayıt Butonları
    st.markdown("<br>", unsafe_allow_html=True)
    c_btn1, c_btn2 = st.columns([1.8, 1.8])

    with c_btn1:
        btn_direct_send = st.button("🚀 Doğrudan Mail Gönder", type="primary", width="stretch", help="Outlook üzerinden doğrudan muhataplara e-postayı iletir ve takip modülünde otomatik açık aksiyon kartı başlatır.")
    with c_btn2:
        btn_save_action_only = st.button("💾 Yalnızca Aksiyon Kaydı Aç (E-Postasız)", width="stretch", help="E-posta göndermeden takip listesine açık aksiyon kartı ekler.")

    def _parse_email_item(item_str):
        if not item_str:
            return ""
        if item_str in all_user_options:
            return all_user_options[item_str]
        if "<" in item_str and ">" in item_str:
            import re
            m = re.search(r'<([^>]+)>', item_str)
            if m:
                return m.group(1).strip()
        return item_str.strip()

    recipients_list = [_parse_email_item(x) for x in selected_to if x]
    if extra_to_str.strip():
        for extra_item in extra_to_str.replace(',', ';').split(';'):
            if extra_item.strip():
                recipients_list.append(_parse_email_item(extra_item))
    recipients_list = list(dict.fromkeys([r for r in recipients_list if r]))

    cc_list_clean = [_parse_email_item(x) for x in selected_cc if x]
    if extra_cc_str.strip():
        for extra_item in extra_cc_str.replace(',', ';').split(';'):
            if extra_item.strip():
                cc_list_clean.append(_parse_email_item(extra_item))
    cc_list_clean = list(dict.fromkeys([c for c in cc_list_clean if c]))

    is_all_turbs = (sel_turb == "Tüm Türbinler")
    turb_list_act = raw_turbs if is_all_turbs else [sel_turb]

    oem_t_details = []
    if is_all_turbs:
        # Hem 'System' hem 'Turbine' kolonlarını tanı (İngilizce/Türkçe esneklik)
        turb_col = 'Turbine' if 'Turbine' in edited_df.columns else ('System' if 'System' in edited_df.columns else None)
        loss_col = 'Unproduced Energy (kWh)' if 'Unproduced Energy (kWh)' in edited_df.columns else ('Üretilmeyen Enerji (kWh)' if 'Üretilmeyen Enerji (kWh)' in edited_df.columns else None)

        if turb_col and loss_col:
            for t_code in turb_list_act:
                df_sub_t = edited_df[edited_df[turb_col].astype(str) == str(t_code)]
                t_loss_kwh = pd.to_numeric(df_sub_t[loss_col], errors='coerce').fillna(0).sum() if not df_sub_t.empty else 0.0
                oem_t_details.append({
                    "turbine": str(t_code),
                    "impact_mwh": round(float(t_loss_kwh / 1000.0), 2)
                })

    act_meta = {
        "plant": active_plant,
        "turbines": turb_list_act,
        "anomaly_type": f"Türbin Warning / Arıza Bildirimi ({eff_event_id})" if eff_event_id else "Türbin Warning / Arıza Bildirimi",
        "impact_mwh": float(tot_unproduced_mwh),
        "analysis_period": f"{edited_df['Start Time'].min()} – {edited_df['End Time'].max()}" if row_count > 0 else datetime.now().strftime('%d.%m.%Y'),
        "deviation_desc": f"{'Tüm Türbinler' if is_all_turbs else sel_turb} - {event_label} - {row_count} Olay, {tot_unproduced_kwh:,.0f} kWh Kayıp",
        "notes": f"Muhatap OEM: {sel_oem}\nOlay ID: {eff_event_id}\nKategori: {eff_event_cat}\n{custom_intro}",
        "split_by_turbine": False,
        "per_turbine_details": oem_t_details if oem_t_details else None,
        "target_company": sel_oem
    }

    if btn_direct_send:
        if not recipients_list:
            st.error("Lütfen en az bir alıcı (To) e-posta adresi giriniz.")
        else:
            with st.spinner("Outlook üzerinden e-posta doğrudan gönderiliyor ve açık aksiyon kartı oluşturuluyor..."):
                success, msg = dispatch_outlook_mail(
                    recipients=recipients_list,
                    cc_list=cc_list_clean,
                    subject=email_subject,
                    html_content=full_html_email,
                    auto_send=True,
                    action_metadata=act_meta
                )
                if success:
                    st.markdown(f"<div style='background:#f0fdf4; border:1.5px solid #86efac; border-radius:10px; padding:18px; margin:15px 0; font-size:14px; color:#166534; box-shadow:0 2px 6px rgba(0,0,0,0.04);'><b>Başarılı:</b> {msg}</div>", unsafe_allow_html=True)
                    st.balloons()
                else:
                    st.error(f"❌ {msg}")

    elif btn_save_action_only:
        with st.spinner("Açık aksiyon kartı kaydediliyor..."):
            try:
                from services.fault.action_creator import create_fault_action_item
                new_act = create_fault_action_item(
                    plant=active_plant,
                    turbines=turb_list_act,
                    anomaly_type=f"Türbin Warning / Arıza Bildirimi ({eff_event_id})" if eff_event_id else "Türbin Warning / Arıza Bildirimi",
                    subject=email_subject,
                    recipients=recipients_list,
                    cc_list=cc_list_clean,
                    created_by=current_user_name,
                    impact_mwh=float(tot_unproduced_mwh),
                    deviation_desc=f"{'Tüm Türbinler' if is_all_turbs else sel_turb} - {event_label} - {row_count} Olay",
                    notes=f"Muhatap OEM: {sel_oem}\nOlay ID: {eff_event_id}\nKategori: {eff_event_cat}\n{custom_intro}",
                    analysis_period=act_meta["analysis_period"],
                    initial_reminder_days=7,
                    split_by_turbine=False
                )
                act_id_disp = new_act[0]['id'] if isinstance(new_act, list) else new_act.get('id', 'ACT')
                st.success(f"✅ [{act_id_disp}] numaralı açık aksiyon kartı '{sel_oem}' için başarıyla oluşturuldu ve 'Aksiyon & Bildirim Takibi' modülüne kaydedildi!")
            except Exception as ex_act:
                st.error(f"Aksiyon kaydedilirken hata: {ex_act}")

