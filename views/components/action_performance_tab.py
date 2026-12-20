"""
Aksiyon Cozum Performansi ve SLA Analitigi Bileseni
Borusan EnBW Enerji - Ruzgar Santrali Isletme Platformu
"""
import logging
import streamlit as st
import pandas as pd
import numpy as np
import datetime
from datetime import datetime
import io
import plotly.express as px
import plotly.graph_objects as go
from theme import render_section_header
from utils.action_tracker import calculate_performance_metrics
from utils.state_manager import dataframe_content_hash

logger = logging.getLogger(__name__)


def _performance_see_all_plants() -> bool:
    """Tüm-saha yetkisini güvenli okur; hata durumunda fail-closed False döner."""
    try:
        from utils.role_manager import has_all_plants_access as _haa_perf
        return bool(_haa_perf())
    except Exception as exc:
        logger.warning(
            "Aksiyon performansı tüm-saha yetkisi denetlenemedi (%s); kısıtlı görünüm uygulanıyor.",
            exc,
        )
        return False

def render_html(html_str: str):
    clean_html = "\n".join(line.strip() for line in html_str.splitlines())
    if hasattr(st, 'html'):
        st.html(clean_html)
    else:
        st.markdown(clean_html, unsafe_allow_html=True)

def render_action_performance_tab(actions, plants_in_acts=None, all_companies=None, active_plant=None):
    """Cozum hizi, yanit disiplini ve SLA analitigi sekmesini render eder."""
    if plants_in_acts is None:
        plants_in_acts = sorted(list(set([a.get('plant', '') for a in actions if a.get('plant')])))
    if all_companies is None:
        all_companies = sorted(list(set([a.get('target_company', '') for a in actions if a.get('target_company')])))
    render_section_header("🎯 Çözüm Hızı, Yanıt Disiplini ve Hedef Uyum Analitiği")
    st.markdown("""
    <div style='color: #475569; font-size: 13.5px; margin-bottom: 15px;'>
        Bu analiz ekranı; türbin OEM üreticileri, taşeronlar, şebeke işletmecisi ve iç teknik ekiplerin iletilen anomali bildirimlerine
        <strong>ortalama geri dönüş / kapanma sürelerini</strong>, <strong>hedef uyum oranlarını</strong> ve <strong>gecikme eğilimlerini</strong> hem kurum hem de kişi bazında ölçümler.
        Hedef uyum oranı: hedef sürede kapatılanlar / (kapatılanlar + hedefi aşmış açıklar). Hedefi aşmış açık iş kapanmadıkça oran düşer.
    </div>
    """, unsafe_allow_html=True)

    # 1. KONTROL VE HEDEF PARAMETRE AYARLARI
    col_p_ctl1, col_p_ctl2, col_p_ctl3 = st.columns([2, 2, 2])
    with col_p_ctl1:
        sla_target_days = st.slider("🎯 Hedef Çözüm Süresi (Gün):", min_value=3, max_value=30, value=7, step=1, help="Aksiyonların bu gün sayısının altında çözülmesi hedeflenir.")
    _perf_see_all = _performance_see_all_plants()
    if _perf_see_all:
        _p_opts = ["Tümü"] + plants_in_acts
    else:
        _p_opts = plants_in_acts if plants_in_acts else ([active_plant] if active_plant else ["—"])
    with col_p_ctl2:
        perf_plant_filter = st.selectbox("🏭 Santral Kapsamı:", _p_opts,
                                         index=_p_opts.index(active_plant) if active_plant in _p_opts else 0,
                                         disabled=(not _perf_see_all and len(_p_opts) <= 1),
                                         key="perf_plant_sel")
    with col_p_ctl3:
        perf_comp_filter = st.selectbox("🏢 Firma Filtresi:", ["Tüm Firmalar"] + all_companies, key="perf_comp_sel")

    # Filtrelenmiş aksiyon listesi analize verilir
    perf_base_actions = actions[:]
    if perf_plant_filter != "Tümü":
        perf_base_actions = [a for a in perf_base_actions if a.get('plant') == perf_plant_filter]
    if perf_comp_filter != "Tüm Firmalar":
        perf_base_actions = [a for a in perf_base_actions if a.get('target_company') == perf_comp_filter]

    # Metrikleri hesapla
    perf_data = calculate_performance_metrics(perf_base_actions, sla_days=sla_target_days)
    psum = perf_data['summary']
    comp_list = perf_data['company_metrics']
    pers_list = perf_data['person_metrics']
    bottlenecks = perf_data['bottlenecks']
    
    c_table_rows = []
    p_table_rows = []
    bn_rows = []

    # 2. ÜST YÖNETİCİ KPI KARTLARI
    st.markdown("<br>", unsafe_allow_html=True)
    col_kpi1, col_kpi2, col_kpi3, col_kpi4 = st.columns(4)
    with col_kpi1:
        render_html(f"""
        <div class='metric-card blue'>
            <div class='metric-label'>MTTR (Ortalama Onarım Süresi)</div>
            <div class='metric-value'>{psum['global_mttr_days']} <span class='metric-unit'>Gün</span></div>
            <div style='font-size: 11.5px; color: #64748b; margin-top: 4px;'>Hedef: ≤ {sla_target_days} Gün</div>
        </div>
        """)
    with col_kpi2:
        sla_col = "green" if psum['global_sla_rate'] >= 75 else ("orange" if psum['global_sla_rate'] >= 50 else "red")
        render_html(f"""
        <div class='metric-card {sla_col}'>
            <div class='metric-label'>Hedef Uyum Oranı</div>
            <div class='metric-value'>%{psum['global_sla_rate']:.1f}</div>
            <div style='font-size: 11.5px; color: #64748b; margin-top: 4px;'>Hedefi tutan: {psum.get('sla_met_count', 0)} / Değerlendirilen: {psum.get('sla_eval_count', 0)}</div>
        </div>
        """)
    with col_kpi3:
        crit_col = "red" if psum['overdue_count'] > 0 else "green"
        render_html(f"""
        <div class='metric-card {crit_col}'>
            <div class='metric-label'>Kritik Gecikmiş Açık İş</div>
            <div class='metric-value'>{psum['overdue_count']} <span class='metric-unit'>Adet</span></div>
            <div style='font-size: 11.5px; color: #64748b; margin-top: 4px;'>Bekleme Süresi > {sla_target_days} Gün</div>
        </div>
        """)
    with col_kpi4:
        render_html(f"""
        <div class='metric-card purple'>
            <div class='metric-label'>En Hızlı Çözüm Sağlayan</div>
            <div class='metric-value' style='font-size: 19px; line-height: 1.3;'>{psum['fastest_company']}</div>
            <div style='font-size: 11.5px; color: #64748b; margin-top: 4px;'>En Yavaş: {psum['slowest_company']}</div>
        </div>
        """)

    # =========================================================================
    # 2.1 BÖLÜM: ÇÖZÜM DAĞILIMI & ANOMALİ KATEGORİ DONUT GRAFİKLERİ
    # =========================================================================
    st.markdown("<br>", unsafe_allow_html=True)
    render_section_header("🍩 Aksiyon Hacmi, Çözüm Durumu & Anomali Türü Dağılımı")

    # Tab 2 için anomali ve statü sayımları
    t2_total = len(perf_base_actions)
    t2_closed = psum['closed_actions']
    t2_open = psum['open_actions']
    t2_overdue = psum['overdue_count']

    t2_anom_counts = {
        "Power Curve": 0,
        "Yaw Misalignment": 0,
        "Blade Pitch": 0,
        "Utility Availability": 0,
        "Diğer": 0
    }
    for a in perf_base_actions:
        at = a.get("anomaly_type", "").lower()
        if "power curve" in at or "üretim" in at:
            t2_anom_counts["Power Curve"] += 1
        elif "yaw" in at or "rüzgar takip" in at:
            t2_anom_counts["Yaw Misalignment"] += 1
        elif "pitch" in at or "kanat" in at:
            t2_anom_counts["Blade Pitch"] += 1
        elif "availability" in at or "duruş" in at or "emre amadelik" in at:
            t2_anom_counts["Utility Availability"] += 1
        else:
            t2_anom_counts["Diğer"] += 1

    col_t2_g1, col_t2_g2 = st.columns(2)

    with col_t2_g1:
        t2_stat_labels = ["Zamanında / Çözüldü", "Açık (Normal Süreçte)", "Hedef Aşımı (Gecikmiş Açık)"]
        t2_stat_vals = [t2_closed, max(0, t2_open - t2_overdue), t2_overdue]
        t2_stat_cols = ["#10b981", "#3b82f6", "#ef4444"]

        # 0 olanları temizle
        filtered_stat = [(l, v, c) for l, v, c in zip(t2_stat_labels, t2_stat_vals, t2_stat_cols) if v > 0]
        if not filtered_stat:
            filtered_stat = [("Veri Yok", 1, "#cbd5e1")]

        fig_t2_stat = go.Figure(data=[go.Pie(
            labels=[x[0] for x in filtered_stat],
            values=[x[1] for x in filtered_stat],
            hole=0.55,
            marker=dict(colors=[x[2] for x in filtered_stat]),
            textinfo='label+percent+value',
            texttemplate='<b>%{label}</b><br>%{value} adet (%{percent})',
            hoverinfo='label+value+percent'
        )])
        fig_t2_stat.update_layout(
            title="<b>Aksiyon Çözüm & Hedef Statü Dağılımı</b>",
            annotations=[dict(text=f"<b>{t2_total}</b><br>Aksiyon", x=0.5, y=0.5, font_size=16, showarrow=False)],
            template='plotly_white',
            height=320,
            margin=dict(l=20, r=20, t=50, b=20),
            showlegend=False
        )
        st.plotly_chart(fig_t2_stat, width="stretch")

    with col_t2_g2:
        anom_color_map = {
            "Power Curve": "#007BC0",
            "Yaw Misalignment": "#8b5cf6",
            "Blade Pitch": "#f59e0b",
            "Utility Availability": "#dc2626",
            "Diğer": "#64748b"
        }
        filtered_anom = [(k, v, anom_color_map.get(k, "#64748b")) for k, v in t2_anom_counts.items() if v > 0]
        if not filtered_anom:
            filtered_anom = [("Veri Yok", 1, "#cbd5e1")]

        fig_t2_anom = go.Figure(data=[go.Pie(
            labels=[x[0] for x in filtered_anom],
            values=[x[1] for x in filtered_anom],
            hole=0.55,
            marker=dict(colors=[x[2] for x in filtered_anom]),
            textinfo='label+percent+value',
            texttemplate='<b>%{label}</b><br>%{value} adet (%{percent})',
            hoverinfo='label+value+percent'
        )])
        fig_t2_anom.update_layout(
            title="<b>Anomali Dinamikleri Dağılımı (Kategori Bazında)</b>",
            annotations=[dict(text=f"<b>{t2_total}</b><br>Kayıt", x=0.5, y=0.5, font_size=16, showarrow=False)],
            template='plotly_white',
            height=320,
            margin=dict(l=20, r=20, t=50, b=20),
            showlegend=False
        )
        st.plotly_chart(fig_t2_anom, width="stretch")

    # 3. 🚨 KIRMIZI LİSTE / EN ÇOK GECİKENLER (TOP BOTTLENECKS)
    st.markdown("<br>", unsafe_allow_html=True)
    if bottlenecks:
        render_html(f"""
        <div style='background: #fff1f2; border: 1.5px solid #fecdd3; border-left: 5px solid #e11d48; border-radius: 10px; padding: 16px 20px; margin-bottom: 20px;'>
            <div style='display: flex; align-items: center; gap: 8px;'>
                <span style='font-size: 22px;'>🚨</span>
                <strong style='color: #9f1239; font-size: 15px;'>Kırmızı Liste: Çözümü En Çok Geciktiren / Yanıt Vermeyen Muhataplar ({len(bottlenecks)} Aksiyon)</strong>
            </div>
            <div style='color: #881337; font-size: 12.5px; margin-top: 4px;'>
                Aşağıdaki aksiyonlar belirlenen hedef süreyi ({sla_target_days} gün) aşmış olup sahada üretim kaybı riskini artırmaktadır.
            </div>
        </div>
        """)

        # Tablo halinde darboğazlar
        for b in bottlenecks:
            bn_rows.append({
                "Aksiyon": b['id'],
                "Muhatap Kurum": b['company'],
                "Sorumlu Kişi": b['person'],
                "Konu": b['subject'],
                "Türbin": ", ".join(b['turbines']),
                "Açık Kalma (Gün)": f"🔴 {b['open_days']} Gün",
                "Kayıp Riski (MWh)": f"{b['impact_mwh']:,.1f} MWh",
                "Hatırlatma Sayısı": f"{b['reminders']} Kez",
                "Durum": b['status']
            })
        st.dataframe(pd.DataFrame(bn_rows), width="stretch", hide_index=True)
    elif psum['total_actions'] > 0:
        st.success(f"👏 Tebrikler! Belirlenen hedef süreyi ({sla_target_days} gün) aşan gecikmiş açık aksiyon bulunmuyor.")
    else:
        st.info("ℹ️ Henüz incelenecek gecikmiş açık aksiyon kaydı bulunmuyor.")

    st.markdown("---")

    # 4. ŞİRKET BAZLI ÇÖZÜM SÜRESİ VE PERFORMANS KARNESİ
    render_section_header("🏢 Şirket / Partner Bazlı Çözüm Performansı (MTTR & Hedef Dağılımı)")
    
    if comp_list:
        n_comps = len(comp_list)
        # Tek veya az sayıda şirket olduğunda devasa barlar oluşmasını engelleyen dinamik genişlik ayarı
        col_bar_width = 0.35 if n_comps == 1 else (0.45 if n_comps == 2 else 0.6)
        
        col_cg1, col_cg2 = st.columns(2)
        with col_cg1:
            df_comp_chart = pd.DataFrame(comp_list)
            fig_mttr = go.Figure()
            
            # Kapananların MTTR'si
            fig_mttr.add_trace(go.Bar(
                x=df_comp_chart['company'],
                y=df_comp_chart['avg_resolution_days'],
                name='Ortalama Kapanma (MTTR - Gün)',
                marker_color='#007BC0',
                width=col_bar_width if n_comps <= 2 else None,
                text=[f"{v:.1f}g" if v > 0 else "-" for v in df_comp_chart['avg_resolution_days']],
                textposition='auto'
            ))
            
            # Açık Bekleyenlerin Ortalama Yaşı
            fig_mttr.add_trace(go.Bar(
                x=df_comp_chart['company'],
                y=df_comp_chart['avg_open_days'],
                name='Açık Bekleme Süresi (Ort. Gün)',
                marker_color='#F47B20',
                width=col_bar_width if n_comps <= 2 else None,
                text=[f"{v:.1f}g" if v > 0 else "-" for v in df_comp_chart['avg_open_days']],
                textposition='auto'
            ))
            
            # Hedef Çizgisi
            fig_mttr.add_hline(
                y=sla_target_days,
                line_dash="dash",
                line_color="#dc2626",
                annotation_text=f"Hedef ({sla_target_days} Gün)",
                annotation_position="top right"
            )
            
            fig_mttr.update_layout(
                title="Şirketlere Göre Ortalama Çözüm & Bekleme Süreleri",
                barmode='group',
                bargap=0.6 if n_comps == 1 else (0.4 if n_comps <= 3 else 0.2),
                xaxis=dict(title="Firma / Kurum", tickfont=dict(size=12)),
                yaxis=dict(title="Gün", range=[0, max(sla_target_days * 1.3, df_comp_chart['avg_open_days'].max() * 1.5 if not df_comp_chart.empty else 10)]),
                template='plotly_white',
                height=340,
                margin=dict(l=20, r=20, t=40, b=20),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
            )
            st.plotly_chart(fig_mttr, width="stretch")
            
        with col_cg2:
            fig_dist = go.Figure()
            fig_dist.add_trace(go.Bar(
                x=df_comp_chart['company'],
                y=df_comp_chart['closed'],
                name='Zamanında / Çözüldü',
                marker_color='#16a34a',
                width=col_bar_width if n_comps <= 2 else None
            ))
            fig_dist.add_trace(go.Bar(
                x=df_comp_chart['company'],
                y=df_comp_chart['open'],
                name='Açık (Süreçte)',
                marker_color='#3b82f6',
                width=col_bar_width if n_comps <= 2 else None
            ))
            fig_dist.add_trace(go.Bar(
                x=df_comp_chart['company'],
                y=df_comp_chart['overdue_count'],
                name='Hedef Aşımı (Gecikmiş)',
                marker_color='#dc2626',
                width=col_bar_width if n_comps <= 2 else None
            ))
            fig_dist.update_layout(
                title="Şirket Bazında Aksiyon Hacmi ve Çözüm Statüsü",
                barmode='stack',
                bargap=0.6 if n_comps == 1 else (0.4 if n_comps <= 3 else 0.2),
                xaxis=dict(title="Firma / Kurum", tickfont=dict(size=12)),
                yaxis_title="Aksiyon Adedi",
                template='plotly_white',
                height=340,
                margin=dict(l=20, r=20, t=40, b=20),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
            )
            st.plotly_chart(fig_dist, width="stretch")

        # Şirket Performans Tablosu
        st.markdown("##### 📋 Şirket Performans Karnesi Detay Tablosu")
        for c in comp_list:
            c_table_rows.append({
                "Firma / Kurum": c['company'],
                "Toplam Aksiyon": c['total'],
                "Çözülen": c['closed'],
                "Açık Bekleyen": c['open'],
                "Çözüm Oranı (%)": f"%{c['resolution_rate']:.1f}",
                "Ort. Çözülme (MTTR - Gün)": f"{c['avg_resolution_days']:.1f} Gün" if c['has_closed'] else "—",
                "Ort. Açık Bekleme (Gün)": f"{c['avg_open_days']:.1f} Gün" if c['open'] > 0 else "—",
                "SLA Uyum Oranı": f"%{c['sla_success_rate']:.1f}",
                "Gecikmiş İş Sayısı": f"🔴 {c['overdue_count']}" if c['overdue_count'] > 0 else "0",
                "Risk Altındaki Kayıp": f"{c['risk_mwh']:,.1f} MWh",
                "Performans Durumu": c['badge']
            })
        st.dataframe(pd.DataFrame(c_table_rows), width="stretch", hide_index=True)
    else:
        st.info("ℹ️ Henüz listelenecek şirket / partner bazlı aksiyon ve çözüm performansı verisi bulunmuyor.")

    st.markdown("---")

    # 5. KİŞİ (MUHATAP) BAZLI ÇÖZÜM HIZI VE YANIT KARNESİ
    render_section_header("👤 Kişi / Sorumlu Muhatap Çözüm & Yanıt Hızı Karnesi")
    
    if pers_list:
        st.markdown("""
        <div style='color: #64748b; font-size: 13px; margin-bottom: 12px;'>
            Aşağıdaki karne, bildirim yapılan ilgili kişilerin aksiyonları kapatma çevikliğini, ortalama yanıt günlerini ve aldıkları hatırlatma sayılarını listeler.
        </div>
        """, unsafe_allow_html=True)

        for p in pers_list:
            p_table_rows.append({
                "Muhatap Kişi": p['person'],
                "Firma / Kurum": p['company'],
                "Toplam İş": p['total'],
                "Çözülen": p['closed'],
                "Açık": p['open'],
                "Ort. Çözüm (Gün)": f"{p['avg_resolution_days']:.1f}g" if p['has_closed'] else "—",
                "Ort. Açık Bekleme": f"{p['avg_open_days']:.1f} Gün" if p['open'] > 0 else "—",
                "En Yaşlı Açık İş": f"⚠️ {p['max_open_days']:.0f} Gün" if p['open'] > 0 else "—",
                "Hatırlatılma Sayısı": f"{p['total_reminders']} Kez",
                "Gecikmiş İş": f"🔴 {p['overdue_count']}" if p['overdue_count'] > 0 else "0",
                "Değerlendirme": p['badge']
            })
        st.dataframe(pd.DataFrame(p_table_rows), width="stretch", hide_index=True)
    else:
        st.info("ℹ️ Henüz listelenecek sorumlu kişi / muhatap yanıt performansı verisi bulunmuyor.")

    st.markdown("---")

    # 6. MWh ÜRETİM KAYBI & GECİKME KORELASYONU VE YÖNETİM ÇIKTISI
    render_section_header("⚡ Üretim Kaybı (MWh) - Çözüm Gecikmesi Etki Analizi & Excel Raporu")
    
    col_mwh1, col_mwh2 = st.columns([2, 1])
    with col_mwh1:
        # Kayıp MWh vs Bekleme Süresi Dağılımı
        records = perf_data['detailed_records']
        if records:
            df_rec = pd.DataFrame(records)
            df_rec['sure'] = df_rec.apply(lambda r: r['res_days'] if r['is_closed'] else r['open_age'], axis=1)
            df_rec['stat_label'] = df_rec['is_closed'].apply(lambda x: 'Çözüldü' if x else 'Halen Açık (Risk)')
            
            fig_scatter = px.scatter(
                df_rec,
                x='sure',
                y='impact_mwh',
                color='company',
                symbol='stat_label',
                size='impact_mwh',
                hover_data=['id', 'person', 'subject'],
                title="Aksiyon Çözüm Süresi (Gün) vs. Üretim Kaybı Etkisi (MWh)",
                labels={'sure': 'Süre (Kapanma veya Açık Kalma Günü)', 'impact_mwh': 'Etkilenen MWh Kaybı'},
                template='plotly_white',
                height=320
            )
            fig_scatter.update_layout(margin=dict(l=20, r=20, t=40, b=20))
            st.plotly_chart(fig_scatter, width="stretch")
        else:
            st.info("ℹ️ Henüz üretim kaybı korelasyon grafiği için aksiyon kaydı bulunmuyor.")

    with col_mwh2:
        st.markdown(f"""
        <div style='background: #f8fafc; border: 1.5px solid #e2e8f0; border-radius: 10px; padding: 18px 20px; height: 100%;'>
            <h5 style='color: #0f172a; margin-top: 0;'>📌 Yönetici İçgörüsü & Özet</h5>
            <ul style='color: #334155; font-size: 13px; line-height: 1.6; padding-left: 18px;'>
                <li>Santral genelinde ortalama aksiyon kapatma süresi <strong>{psum['global_mttr_days']} gün</strong> seviyesindedir.</li>
                <li>Toplam <strong>{psum['closed_actions']} aksiyon başarıyla çözülmüş</strong>, <strong>{psum['open_actions']} aksiyon</strong> ise halen takiptedir.</li>
                <li>Mevcut açık aksiyonların toplam üretim riski: <strong style='color: #dc2626;'>{psum['top_risk_mwh']:,.1f} MWh</strong></li>
                <li>SLA hedef süresini ({sla_target_days} gün) aşan <strong>{psum['overdue_count']} adet kritik gecikmiş</strong> aksiyon bulunmaktadır.</li>
            </ul>
        </div>
        """, unsafe_allow_html=True)

    # 6B. SAHA İŞLEM KAYDI (3_Islem_Kaydi.py) MÜDAHALE & KAPANIŞ ÖZETİ
    try:
        from services.operation_log_service import summarize_operation_closure_stats
        _op_stats = summarize_operation_closure_stats(plant_name=active_plant)
        if _op_stats.get("total", 0) > 0:
            st.markdown("<br>", unsafe_allow_html=True)
            render_section_header("📝 Saha İşlem Kaydı Müdahale & Kapanış Özeti")
            oc1, oc2, oc3, oc4 = st.columns(4)
            oc1.metric("Toplam İşlem Kaydı", f"{_op_stats['total']} adet")
            oc2.metric("Aktif / Açık İşlem", f"{_op_stats['active']} adet")
            oc3.metric("Tamamlanan İşlem", f"{_op_stats['closed']} adet")
            oc4.metric(
                "Ort. İşlem Kapanış Süresi",
                f"{_op_stats['avg_closure_days']:.1f} gün" if _op_stats['measured_closures'] > 0 else "—",
                help="İşlem Kaydı (3_Islem_Kaydi) ekranında başlangıç ve kapanış tarihi girilmiş kayıtların ortalaması",
            )
    except Exception:
        pass

    # 7. EXCEL ÇIKTISI (YÖNETİM KURULU & MÜDÜRİYET RAPORU)
    st.markdown("<br>", unsafe_allow_html=True)
    col_rep_btn, _ = st.columns([2, 2])
    with col_rep_btn:
        if comp_list or pers_list:
            _ap_sig = (
                len(c_table_rows),
                len(p_table_rows),
                len(bn_rows),
                dataframe_content_hash(pd.DataFrame(c_table_rows)) if c_table_rows else "empty",
                dataframe_content_hash(pd.DataFrame(p_table_rows)) if p_table_rows else "empty",
                dataframe_content_hash(pd.DataFrame(bn_rows)) if bn_rows else "empty",
            )
            _ap_ready = st.session_state.get("_action_perf_xlsx_payload")
            if _ap_ready is not None and _ap_ready[0] == _ap_sig:
                st.download_button(
                    label="📊 Çözüm & SLA Performans Raporunu İndir (Excel Çıktısı)",
                    data=_ap_ready[1],
                    file_name=f"Santral_Cozum_Performansi_SLA_Raporu_{datetime.now().strftime('%Y%m%d')}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    width="stretch",
                    type="primary",
                    key="btn_action_perf_xlsx_dl",
                )
            elif st.button("📊 Çözüm & SLA Excel Raporunu Hazırla", width="stretch", type="primary", key="btn_action_perf_xlsx_prep"):
                perf_buffer = io.BytesIO()
                with pd.ExcelWriter(perf_buffer, engine='openpyxl') as writer:
                    if c_table_rows:
                        pd.DataFrame(c_table_rows).to_excel(writer, index=False, sheet_name='Sirket_Performans_Karnesi')
                    if p_table_rows:
                        pd.DataFrame(p_table_rows).to_excel(writer, index=False, sheet_name='Kisi_Performans_Karnesi')
                    if bn_rows:
                        pd.DataFrame(bn_rows).to_excel(writer, index=False, sheet_name='Geciken_Kritik_Aksiyonlar')
                st.session_state["_action_perf_xlsx_payload"] = (_ap_sig, perf_buffer.getvalue())
                st.rerun()
        else:
            st.caption("Excel çıktısı oluşturmak için sistemde kayıtlı aksiyon verisi bulunmalıdır.")
