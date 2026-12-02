"""
DGA Sonuç ve Teşhis Paneli UI Bileşeni
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu bileşen:
- Genel durum özet banner'ı
- Bireysel gaz limit tablosu (IEEE D11d ve IEC 60599)
- Diagnostik yöntem kartları (IEC 60599, Rogers, Dörnenburg, CIGRE, CO2/CO, OLTC, Key Gas, IEEE 2008 Condition)
- Seviye kapısı ve veri eksikliği bildirimlerini sunar.
"""

from typing import Dict, Any, Optional
import pandas as pd
import streamlit as st
from services.dga.engine import DgaResult, fmt_ratio


from services.dga.oil_quality import evaluate_oil_quality_iec60422


def render_results_panel(res: DgaResult, oil_quality: Optional[Dict[str, Any]] = None):
    """Analiz sonuçlarını eksiksiz kartlar ve tablolar halinde çizer."""

    oil_eval = evaluate_oil_quality_iec60422(oil_quality)
    if oil_eval["criticals"]:
        st.error(
            "🚨 **KRİTİK YAĞ KALİTESİ ALARMI (IEC 60422):**\n- "
            + "\n- ".join(oil_eval["criticals"])
        )
    elif oil_eval["warnings"]:
        st.warning(
            "⚠️ **Yağ Kalitesi Uyarısı (IEC 60422):**\n- "
            + "\n- ".join(oil_eval["warnings"])
        )

    # 1. Eksik Veri Uyarısı (C19)
    if res.missing_gases:
        st.warning(
            f"⚠️ **Eksik Gaz Verisi:** `{', '.join(res.missing_gases)}` girilmedi veya okunamadı. "
            "Bu gazlara bağlı olan oran hesaplamaları güvenlik amacıyla işletilmemiştir."
        )

    # 2. Genel Durum Özeti Banner
    bg_colors = {"normal": "#ecfdf5", "caution": "#fffbeb", "warning": "#fef2f2"}
    border_colors = {"normal": "#10b981", "caution": "#f59e0b", "warning": "#ef4444"}
    text_colors = {"normal": "#065f46", "caution": "#92400e", "warning": "#991b1b"}

    bg = bg_colors.get(res.overall_status, "#f8fafc")
    border = border_colors.get(res.overall_status, "#64748b")
    text_col = text_colors.get(res.overall_status, "#1e293b")

    st.markdown(
        f"""
        <div style="background:{bg}; border:2px solid {border}; border-radius:10px; padding:18px 22px; margin-bottom:20px;">
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
                <div>
                    <div style="font-size:12px; font-weight:700; color:{border}; letter-spacing:1px; text-transform:uppercase;">
                        GENEL DGA DEĞERLENDİRMESİ
                    </div>
                    <div style="font-size:24px; font-weight:800; color:{text_col}; margin-top:2px;">
                        {res.overall_label}
                    </div>
                </div>
                <div style="text-align:right;">
                    <div style="font-size:13px; color:#64748b;">Toplam Yanıcı Gaz (TDCG)</div>
                    <div style="font-size:22px; font-weight:800; color:{border};">
                        {res.tdcg:,.2f} ppm
                    </div>
                    <div style="font-size:11px; color:#64748b; font-weight:600; text-transform:uppercase;">
                        Kaynak: {'Kademe Değiştirici (OLTC)' if res.source == 'oltc' else 'Ana Tank'} | Treatman: {res.treatment_stage}
                    </div>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True
    )

    # Seviye Kapısı Bildirimi (IEC 60599 §6.1)
    if not res.gate_passed:
        st.info(
            "ℹ️ **IEC 60599 §6.1 Seviye Kapısı Devrede:** "
            "Tüm yanıcı gaz konsantrasyonları IEC %90 tipik sınırlarının altındadır. "
            "Normal seviyedeki trafo yağlarında oran yöntemleri yanıltıcı olabileceğinden, arıza sınıflandırması yapılmamıştır."
        )
    else:
        st.markdown(
            f"⚡ **Seviye Kapısı Geçildi:** Tipik sınırları aşan gazlar: `{', '.join(res.gate_exceeded_gases)}`"
        )

    # 3. Gaz Limit Tablosu (IEEE & IEC)
    if oil_eval["rows"]:
        st.markdown("#### 🧪 Yağ Dielektrik & Fizikokimyasal Kalite Değerlendirmesi (IEC 60422)")
        st.dataframe(pd.DataFrame(oil_eval["rows"]), width="stretch", hide_index=True)

    st.markdown("#### 📊 Gaz Konsantrasyonları ve Standart Limitler")
    
    table_data = []
    gas_order = ["H2", "CH4", "CO", "C2H6", "C2H4", "C2H2", "CO2", "O2", "N2", "H2O"]

    for g_key in gas_order:
        val = res.gases.get(g_key, 0.0)
        ieee_item = res.ieee_table.get(g_key, {})
        iec_item = res.iec_table.get(g_key, {})

        ieee_lbl = ieee_item.get("label", "—")
        iec_lbl = iec_item.get("label", "—")

        table_data.append({
            "Gaz": g_key,
            "Değer (ppm)": f"{val:,.2f}",
            "IEEE D11d Durumu": ieee_lbl,
            "IEC 60599 Durumu": iec_lbl,
        })

    tdcg_str = f"{res.tdcg:,.2f}"
    tdcg_lbl = {"normal": "Normal (<700 ppm)", "caution": "Dikkat (700–1900 ppm)", "warning": "Uyarı (>1900 ppm)"}[res.tdcg_status]
    table_data.append({
        "Gaz": "TDCG (Toplam Yanıcı)",
        "Değer (ppm)": tdcg_str,
        "IEEE D11d Durumu": tdcg_lbl,
        "IEC 60599 Durumu": "—"
    })

    df_tab = pd.DataFrame(table_data)
    st.dataframe(df_tab, width="stretch", hide_index=True)

    st.markdown("---")
    st.markdown("#### 🔬 Diagnostik Oran ve Yöntem Kartları")

    col_a, col_b = st.columns(2)

    # Kart 1: IEC 60599 Oran Yöntemi
    with col_a:
        st.markdown(
            f"""
            <div style="background:#ffffff; border:1px solid #e2e8f0; border-top:4px solid {res.iec60599.color}; border-radius:8px; padding:15px; margin-bottom:15px;">
                <div style="display:flex; justify-content:space-between;">
                    <span style="font-size:12px; font-weight:700; color:#64748b;">IEC 60599 TABLO 1</span>
                    <span style="font-size:11px; background:#f1f5f9; padding:2px 8px; border-radius:4px; font-weight:600;">{res.iec60599.code}</span>
                </div>
                <div style="font-size:16px; font-weight:700; color:#1e293b; margin:6px 0;">{res.iec60599.name}</div>
                <div style="font-size:12px; color:#64748b; margin-bottom:10px;">{res.iec60599.status_note}</div>
                <div style="background:#f8fafc; padding:8px 12px; border-radius:6px; font-size:12px; font-family:monospace;">
                    C₂H₂/C₂H₄: <b>{fmt_ratio(res.iec60599.ratios.get('C2H2/C2H4'))}</b> | 
                    CH₄/H₂: <b>{fmt_ratio(res.iec60599.ratios.get('CH4/H2'))}</b> | 
                    C₂H₄/C₂H₆: <b>{fmt_ratio(res.iec60599.ratios.get('C2H4/C2H6'))}</b>
                </div>
            </div>
            """,
            unsafe_allow_html=True
        )

    # Kart 2: Rogers Oran Yöntemi (IEEE 1991 Tablo 5)
    with col_b:
        st.markdown(
            f"""
            <div style="background:#ffffff; border:1px solid #e2e8f0; border-top:4px solid {res.rogers.color}; border-radius:8px; padding:15px; margin-bottom:15px;">
                <div style="display:flex; justify-content:space-between;">
                    <span style="font-size:12px; font-weight:700; color:#64748b;">ROGERS (IEEE 1991 TABLO 5)</span>
                    <span style="font-size:11px; background:#fef3c7; color:#92400e; padding:2px 8px; border-radius:4px; font-weight:600;">{res.rogers.code}</span>
                </div>
                <div style="font-size:16px; font-weight:700; color:#1e293b; margin:6px 0;">{res.rogers.name}</div>
                <div style="font-size:12px; color:#64748b; margin-bottom:10px;">{res.rogers.status_note}</div>
                <div style="background:#f8fafc; padding:8px 12px; border-radius:6px; font-size:12px; font-family:monospace;">
                    CH₄/H₂: <b>{fmt_ratio(res.rogers.ratios.get('CH4/H2'))}</b> | 
                    C₂H₂/C₂H₄: <b>{fmt_ratio(res.rogers.ratios.get('C2H2/C2H4'))}</b> | 
                    C₂H₄/C₂H₆: <b>{fmt_ratio(res.rogers.ratios.get('C2H4/C2H6'))}</b>
                </div>
            </div>
            """,
            unsafe_allow_html=True
        )

    col_c, col_d = st.columns(2)

    # Kart 3: Dörnenburg Oran Yöntemi (IEEE 1991 Tablo 4)
    with col_c:
        st.markdown(
            f"""
            <div style="background:#ffffff; border:1px solid #e2e8f0; border-top:4px solid {res.dornenburg.color}; border-radius:8px; padding:15px; margin-bottom:15px;">
                <div style="display:flex; justify-content:space-between;">
                    <span style="font-size:12px; font-weight:700; color:#64748b;">DÖRNENBURG (IEEE 1991 TABLO 4)</span>
                    <span style="font-size:11px; background:#f1f5f9; padding:2px 8px; border-radius:4px; font-weight:600;">{res.dornenburg.code}</span>
                </div>
                <div style="font-size:16px; font-weight:700; color:#1e293b; margin:6px 0;">{res.dornenburg.name}</div>
                <div style="font-size:12px; color:#64748b; margin-bottom:10px;">{res.dornenburg.status_note}</div>
                <div style="background:#f8fafc; padding:8px 12px; border-radius:6px; font-size:12px; font-family:monospace;">
                    R1: <b>{fmt_ratio(res.dornenburg.ratios.get('CH4/H2'))}</b> | 
                    R2: <b>{fmt_ratio(res.dornenburg.ratios.get('C2H2/C2H4'))}</b> | 
                    R3: <b>{fmt_ratio(res.dornenburg.ratios.get('C2H2/CH4'))}</b> | 
                    R4: <b>{fmt_ratio(res.dornenburg.ratios.get('C2H6/C2H2'))}</b>
                </div>
            </div>
            """,
            unsafe_allow_html=True
        )

    # Kart 4: CO2/CO Selüloz Yaşlanma
    with col_d:
        c_res = res.co2co
        st.markdown(
            f"""
            <div style="background:#ffffff; border:1px solid #e2e8f0; border-top:4px solid {c_res['color']}; border-radius:8px; padding:15px; margin-bottom:15px;">
                <div style="display:flex; justify-content:space-between;">
                    <span style="font-size:12px; font-weight:700; color:#64748b;">CO₂/CO KAĞIT & SELÜLOZ ANALİZİ</span>
                    <span style="font-size:11px; background:#f1f5f9; padding:2px 8px; border-radius:4px; font-weight:600;">{c_res['ratio_str']}</span>
                </div>
                <div style="font-size:16px; font-weight:700; color:#1e293b; margin:6px 0;">{c_res['label']}</div>
                <div style="font-size:12px; color:#64748b;">{c_res['desc']}</div>
            </div>
            """,
            unsafe_allow_html=True
        )

    col_e, col_f = st.columns(2)

    # Kart 5: CIGRE TB 296 Anahtar Oranlar
    with col_e:
        flagged = [item for item in res.cigre if item["flag"]]
        flag_count = len(flagged)
        border_cg = "#ef4444" if flag_count > 0 else "#10b981"
        st.markdown(
            f"""
            <div style="background:#ffffff; border:1px solid #e2e8f0; border-top:4px solid {border_cg}; border-radius:8px; padding:15px; margin-bottom:15px;">
                <div style="display:flex; justify-content:space-between;">
                    <span style="font-size:12px; font-weight:700; color:#64748b;">CIGRE TB 296 ANAHTAR ORANLARI</span>
                    <span style="font-size:11px; background:{'#fee2e2' if flag_count > 0 else '#ecfdf5'}; color:{border_cg}; padding:2px 8px; border-radius:4px; font-weight:600;">
                        {flag_count} Bayrak Aktif
                    </span>
                </div>
                <div style="font-size:14px; color:#1e293b; margin-top:8px;">
            """,
            unsafe_allow_html=True
        )
        for item in res.cigre:
            f_icon = "🔴" if item["flag"] else "⚪"
            st.markdown(f"- {f_icon} **{item['ratio_name']} = {item['val_str']}**: {item['indicator']}")
        st.markdown("</div></div>", unsafe_allow_html=True)

    # Kart 6: IEEE C57.104-2008 Durum (Condition 1–4)
    with col_f:
        cond = res.ieee_2008_condition
        cond_cols = {1: "#10b981", 2: "#f59e0b", 3: "#ef4444", 4: "#7f1d1d"}
        b_col = cond_cols.get(cond["overall"], "#64748b")
        st.markdown(
            f"""
            <div style="background:#ffffff; border:1px solid #e2e8f0; border-top:4px solid {b_col}; border-radius:8px; padding:15px; margin-bottom:15px;">
                <div style="display:flex; justify-content:space-between;">
                    <span style="font-size:12px; font-weight:700; color:#64748b;">IEEE C57.104-2008 TABLO 1</span>
                    <span style="font-size:11px; background:#f1f5f9; padding:2px 8px; border-radius:4px; font-weight:600;">{cond['label']}</span>
                </div>
                <div style="font-size:16px; font-weight:700; color:#1e293b; margin:6px 0;">Genel Seviye: {cond['label']}</div>
                <div style="font-size:12px; color:#64748b; margin-bottom:8px;">
                    Bu durum seviyesini belirleyen gazlar: <b>{', '.join(cond['drivers'])}</b>
                </div>
                <div style="font-size:11px; color:#94a3b8;">
                    * Not: Bu tablo CO₂ gazını da içerir (CO₂ > 2500 ppm olduğunda en az Durum 2 tetiklenir).
                </div>
            </div>
            """,
            unsafe_allow_html=True
        )

    # Ek Göstergeler: OLTC Sızıntısı & Key Gas
    col_g, col_h = st.columns(2)
    with col_g:
        oltc = res.oltc
        oltc_col = "#ef4444" if oltc["flag"] else "#10b981"
        st.markdown(
            f"""
            <div style="background:#ffffff; border:1px solid #e2e8f0; border-top:4px solid {oltc_col}; border-radius:8px; padding:12px 15px;">
                <div style="font-size:11px; font-weight:700; color:#64748b;">OLTC SIZINTI GÖSTERGESİ (C₂H₂/H₂)</div>
                <div style="font-size:15px; font-weight:700; color:#1e293b; margin-top:4px;">{oltc['label']} (Oran: {oltc['ratio_str']})</div>
            </div>
            """,
            unsafe_allow_html=True
        )

    with col_h:
        kg = res.key_gas
        st.markdown(
            f"""
            <div style="background:#ffffff; border:1px solid #e2e8f0; border-top:4px solid #6366f1; border-radius:8px; padding:12px 15px;">
                <div style="font-size:11px; font-weight:700; color:#64748b;">KEY GAS (BASKIN GAZ TESPİTİ)</div>
                <div style="font-size:15px; font-weight:700; color:#1e293b; margin-top:4px;">Baskın Gaz: <b>{kg['dom'] or 'Yok'}</b> — {kg['interp']}</div>
            </div>
            """,
            unsafe_allow_html=True
        )
