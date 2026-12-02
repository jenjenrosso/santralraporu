"""
Navigation Sidebar CSS Styles
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Ortak kurumsal sidebar expander, buton ve aktif sekme CSS stillerini içerir.
"""

import streamlit as st


def render_sidebar_active_css():
    """Yalnızca SEÇİLİ menü butonunu turuncuya boyar (Borusan Turuncusu vurgusu).

    render_sidebar_nav_css()'in 5. bölümüyle aynıdır; geri kalan menü
    stillerine dokunmadan tek başına enjekte edilebilir.
    """
    st.markdown("""
    <style>
    section[data-testid="stSidebar"] div[data-testid="stExpanderDetails"] div[class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="_grp_btn"][class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="_leaf_btn"][class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="_standalone_btn"][class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="turb_"][class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="op_"][class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="an_"][class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="fc_"][class*="_on"] button {
        background: linear-gradient(90deg, #F47B20 0%, #E06000 100%) !important;
        background-color: #F47B20 !important;
        color: #ffffff !important;
        border: 1.5px solid #fed7aa !important;
        font-weight: 700 !important;
        font-size: 12.5px !important;
        border-radius: 8px !important;
        box-shadow: 0 3px 12px rgba(244, 123, 32, 0.45) !important;
        transform: translateX(4px) !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stExpanderDetails"] div[class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="_grp_btn"][class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="_leaf_btn"][class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="_standalone_btn"][class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="turb_"][class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="op_"][class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="an_"][class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="fc_"][class*="_on"] button p {
        color: #ffffff !important;
        font-weight: 700 !important;
        font-size: 12.5px !important;
    }
    /* Henüz canlı kullanıma alınmayan (tıklanabilir ama gri) menü öğeleri */
    section[data-testid="stSidebar"] div[class*="_muted_off"] button {
        background: #cbd5e1 !important;
        background-color: #cbd5e1 !important;
        color: #475569 !important;
        border: 1.5px dashed #94a3b8 !important;
        box-shadow: none !important;
        opacity: 0.85 !important;
    }
    section[data-testid="stSidebar"] div[class*="_muted_off"] button p {
        color: #475569 !important;
        font-weight: 600 !important;
    }
    section[data-testid="stSidebar"] div[class*="_muted_off"] button:hover {
        background: #e2e8f0 !important;
        background-color: #e2e8f0 !important;
        opacity: 1 !important;
    }
    section[data-testid="stSidebar"] div[class*="_muted_on"] button {
        background: linear-gradient(90deg, #64748b 0%, #475569 100%) !important;
        background-color: #64748b !important;
        color: #ffffff !important;
        border: 1.5px solid #cbd5e1 !important;
        box-shadow: 0 2px 8px rgba(71, 85, 105, 0.35) !important;
    }
    section[data-testid="stSidebar"] div[class*="_muted_on"] button p {
        color: #ffffff !important;
        font-weight: 700 !important;
    }
    section[data-testid="stSidebar"] div[class*="_purple_off"] button {
        background: #f5f3ff !important;
        border: 1.5px solid #a855f7 !important;
        color: #6b21a8 !important;
        border-radius: 8px !important;
    }
    section[data-testid="stSidebar"] div[class*="_purple_off"] button p {
        color: #6b21a8 !important;
        font-weight: 700 !important;
    }
    section[data-testid="stSidebar"] div[class*="_purple_off"] button:hover {
        background: #ede9fe !important;
        border-color: #9333ea !important;
    }
    section[data-testid="stSidebar"] div[class*="_purple_on"] button {
        background: linear-gradient(135deg, #7c3aed 0%, #6d28d9 100%) !important;
        border: 1.5px solid #c4b5fd !important;
        color: #ffffff !important;
        border-radius: 8px !important;
        box-shadow: 0 2px 8px rgba(124, 58, 237, 0.35) !important;
    }
    section[data-testid="stSidebar"] div[class*="_purple_on"] button p {
        color: #ffffff !important;
        font-weight: 700 !important;
    }
    </style>
    """, unsafe_allow_html=True)


def render_sidebar_nav_css():
    """Ortak kurumsal sidebar buton ve expander CSS stillerini enjekte eder."""
    st.markdown("""
    <style>
    /* =========================================================
       1. ANA EXPANDER BAŞLIĞI (Grup / Klasör Başlığı)
       ========================================================= */
    section[data-testid="stSidebar"] div[data-testid="stExpander"] > details > summary {
        background: linear-gradient(90deg, #102a4e 0%, #173865 100%) !important;
        border: 1px solid #204b7c !important;
        border-left: 4.5px solid #007BC0 !important;
        border-radius: 10px !important;
        padding: 7px 12px !important;
        margin-bottom: 4px !important;
        box-shadow: 0 2px 6px rgba(0, 0, 0, 0.18) !important;
        transition: all 0.2s ease !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stExpander"] > details > summary:hover {
        background: #194073 !important;
        border-color: #007BC0 !important;
        border-left-color: #38bdf8 !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stExpander"] > details > summary p {
        color: #f1f5f9 !important;
        font-weight: 700 !important;
        font-size: 13px !important;
        letter-spacing: 0.2px !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stExpander"] > details > summary svg {
        fill: #38bdf8 !important;
        color: #38bdf8 !important;
    }

    /* Açık Expander Başlığı (Aktif Grubu Temsil Eder) */
    section[data-testid="stSidebar"] div[data-testid="stExpander"] > details[open] > summary {
        background: linear-gradient(90deg, #12325c 0%, #1a447a 100%) !important;
        border: 1px solid #007BC0 !important;
        border-left: 4.5px solid #38bdf8 !important;
        border-radius: 10px 10px 4px 4px !important;
        box-shadow: 0 3px 8px rgba(0, 123, 192, 0.22) !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stExpander"] > details[open] > summary p {
        color: #ffffff !important;
        font-weight: 800 !important;
    }

    section[data-testid="stSidebar"] div[data-testid="stExpander"] > details {
        border: none !important;
        background: transparent !important;
    }

    /* =========================================================
       2. ALT MENÜ ALANI (Sağa Kaydırma + Sol Hiyerarşi Çizgisi)
       ========================================================= */
    section[data-testid="stSidebar"] div[data-testid="stExpander"] div[data-testid="stExpanderDetails"] {
        padding: 6px 2px 8px 14px !important;
        margin-left: 12px !important;
        border: none !important;
        border-left: 2.5px solid rgba(0, 123, 192, 0.45) !important;
        background: rgba(15, 45, 89, 0.12) !important;
        border-radius: 0 0 8px 8px !important;
        margin-bottom: 6px !important;
    }

    /* =========================================================
       3. BAĞIMSIZ / KÖK MENÜ BUTONLARI (Standalone)
       ========================================================= */
    section[data-testid="stSidebar"] div[class*="_standalone_btn"] button {
        background: #ffffff !important;
        background-color: #ffffff !important;
        color: #0F2D59 !important;
        border: 1.5px solid #007BC0 !important;
        font-weight: 600 !important;
        font-size: 13px !important;
        border-radius: 10px !important;
        padding: 7px 12px !important;
        min-height: 42px !important;
        margin-bottom: 6px !important;
        transition: all 0.15s ease !important;
        box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08) !important;
    }
    section[data-testid="stSidebar"] div[class*="_standalone_btn"] button p {
        color: #0F2D59 !important;
        font-weight: 600 !important;
        font-size: 13px !important;
    }

    /* =========================================================
       4. ALT MENÜ BUTONLARI (Expander İçi - Pasif Durum)
       ========================================================= */
    section[data-testid="stSidebar"] div[data-testid="stExpanderDetails"] button,
    section[data-testid="stSidebar"] div[class*="_grp_btn"] button,
    section[data-testid="stSidebar"] div[class*="_leaf_btn"] button {
        background: #ffffff !important;
        background-color: #ffffff !important;
        color: #0F2D59 !important;
        border: 1px solid #cbd5e1 !important;
        font-weight: 600 !important;
        font-size: 12.5px !important;
        border-radius: 8px !important;
        padding: 6px 10px !important;
        min-height: 38px !important;
        margin-bottom: 3px !important;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04) !important;
        transition: all 0.15s ease !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stExpanderDetails"] button p,
    section[data-testid="stSidebar"] div[class*="_grp_btn"] button p,
    section[data-testid="stSidebar"] div[class*="_leaf_btn"] button p {
        color: #0F2D59 !important;
        font-weight: 600 !important;
        font-size: 12.5px !important;
    }

    /* Alt Menü Hover Durumu */
    section[data-testid="stSidebar"] div[data-testid="stExpanderDetails"] button:hover,
    section[data-testid="stSidebar"] div[class*="_grp_btn"] button:hover,
    section[data-testid="stSidebar"] div[class*="_standalone_btn"] button:hover {
        background: #e0f2fe !important;
        background-color: #e0f2fe !important;
        border-color: #007BC0 !important;
        color: #007BC0 !important;
        transform: translateX(3px) !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stExpanderDetails"] button:hover p,
    section[data-testid="stSidebar"] div[class*="_grp_btn"] button:hover p,
    section[data-testid="stSidebar"] div[class*="_standalone_btn"] button:hover p {
        color: #007BC0 !important;
    }

    /* =========================================================
       5. AKTİF / SEÇİLİ ALT BAŞLIK (Borusan Turuncusu Vurgulu)
       ========================================================= */
    section[data-testid="stSidebar"] div[data-testid="stExpanderDetails"] div[class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="_grp_btn"][class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="_leaf_btn"][class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="_standalone_btn"][class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="turb_"][class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="op_"][class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="an_"][class*="_on"] button,
    section[data-testid="stSidebar"] div[class*="fc_"][class*="_on"] button {
        background: linear-gradient(90deg, #F47B20 0%, #E06000 100%) !important;
        background-color: #F47B20 !important;
        color: #ffffff !important;
        border: 1.5px solid #fed7aa !important;
        font-weight: 700 !important;
        font-size: 12.5px !important;
        border-radius: 8px !important;
        box-shadow: 0 3px 12px rgba(244, 123, 32, 0.45) !important;
        transform: translateX(4px) !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stExpanderDetails"] div[class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="_grp_btn"][class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="_leaf_btn"][class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="_standalone_btn"][class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="turb_"][class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="op_"][class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="an_"][class*="_on"] button p,
    section[data-testid="stSidebar"] div[class*="fc_"][class*="_on"] button p {
        color: #ffffff !important;
        font-weight: 700 !important;
        font-size: 12.5px !important;
    }
    /* Henüz canlı kullanıma alınmayan (tıklanabilir ama gri) menü öğeleri */
    section[data-testid="stSidebar"] div[class*="_muted_off"] button {
        background: #cbd5e1 !important;
        background-color: #cbd5e1 !important;
        color: #475569 !important;
        border: 1.5px dashed #94a3b8 !important;
        box-shadow: none !important;
        opacity: 0.85 !important;
    }
    section[data-testid="stSidebar"] div[class*="_muted_off"] button p {
        color: #475569 !important;
        font-weight: 600 !important;
    }
    section[data-testid="stSidebar"] div[class*="_muted_off"] button:hover {
        background: #e2e8f0 !important;
        background-color: #e2e8f0 !important;
        opacity: 1 !important;
    }
    section[data-testid="stSidebar"] div[class*="_muted_on"] button {
        background: linear-gradient(90deg, #64748b 0%, #475569 100%) !important;
        background-color: #64748b !important;
        color: #ffffff !important;
        border: 1.5px solid #cbd5e1 !important;
        box-shadow: 0 2px 8px rgba(71, 85, 105, 0.35) !important;
    }
    section[data-testid="stSidebar"] div[class*="_muted_on"] button p {
        color: #ffffff !important;
        font-weight: 700 !important;
    }
    section[data-testid="stSidebar"] div[class*="_purple_off"] button {
        background: #f5f3ff !important;
        border: 1.5px solid #a855f7 !important;
        color: #6b21a8 !important;
        border-radius: 8px !important;
    }
    section[data-testid="stSidebar"] div[class*="_purple_off"] button p {
        color: #6b21a8 !important;
        font-weight: 700 !important;
    }
    section[data-testid="stSidebar"] div[class*="_purple_off"] button:hover {
        background: #ede9fe !important;
        border-color: #9333ea !important;
    }
    section[data-testid="stSidebar"] div[class*="_purple_on"] button {
        background: linear-gradient(135deg, #7c3aed 0%, #6d28d9 100%) !important;
        border: 1.5px solid #c4b5fd !important;
        color: #ffffff !important;
        border-radius: 8px !important;
        box-shadow: 0 2px 8px rgba(124, 58, 237, 0.35) !important;
    }
    section[data-testid="stSidebar"] div[class*="_purple_on"] button p {
        color: #ffffff !important;
        font-weight: 700 !important;
    }
    </style>
    """, unsafe_allow_html=True)
