"""
Dashboard görünümleri: yaprak etiketleri + dağıtım sözleşmesi.

Sözleşme: ağaç butonları YALNIZCA `dash_active_leaf` + `dash_nav_active`
anahtarlarını yazar; yönlendirici bayrak kalkıkken yaprağı çizer.
Radyo seçimi bayrağı indirir (sidebar on_change), derin bağlantılar
router'a aynen düşer. Bilinmeyen yaprak = bilgi kutusu (kırık link yok).
"""
DASH_LEAVES = [
    "🌀 Türbin Performansı (Günlük)",
    "🌀 Türbin Performansı (Aylık)",
    "🌀 Türbin Performansı (Yıllık)",
    "🏭 Santral Performansı (Günlük)",
    "🏭 Santral Performansı (Aylık)",
    "🏭 Santral Performansı (Yıllık)",
    "🌍 Filo Performansı (Günlük)",
    "🌍 Filo Performansı (Aylık)",
    "🌍 Filo Performansı (Yıllık)",
]

LIVE_DASH_LEAVES = {"🌀 Türbin Performansı (Aylık)"}

# GES yaprakları YALNIZCA Saros seçiliyken menüde görünür (sidebar koşulu).
# Veri kaynağı bağlanana dek bilgi kutusu gösterir (kırık link yok).
GES_DASH_LEAVES = [
    "☀️ GES Performansı (Günlük)",
    "☀️ GES Performansı (Aylık)",
    "☀️ GES Performansı (Yıllık)",
]
GES_PLANT = "9 - Saros WPP"


def render_dashboard_leaf(leaf):
    """Pilot: yalnızca canlı yaprak şablonu; diğerleri bilgi kutusu."""
    if leaf == "🌀 Türbin Performansı (Aylık)":
        from views.loader import render_view
        render_view("views_dashboard/1_Turbine_Monthly.py")
    elif leaf in GES_DASH_LEAVES:
        import streamlit as st
        st.info(f"ℹ️ **{leaf}** yakında: GES veri kaynağı bağlanınca açılacak.")
    else:
        import streamlit as st
        st.info(f"ℹ️ **{leaf}** yakında: pilot fazda yalnızca Türbin-Aylık açık.")
