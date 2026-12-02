"""
Tema Palet Kaydi (Theme Registry) — beyaz-etiket temalar.

Kullanim:
    - Yeni palet eklemek: THEMES sozlugune bir girdi (renkler + etiket).
    - Secim: sol menudeki "Tema" kutusu; session_state['ui_theme'] tutulur.
    - Uygulama: theme.inject_corporate_css paletin CSS degiskenlerini sayfaya basar.
    - Su an tek palet var (kurumsal_acik = mevcut gorunum, taban cizgisi).
      Siradaki: gece_operasyon, orman, yuksek_kontrast.
"""
import streamlit as st

VARSAYILAN_TEMA = "normal"

THEMES = {
    "normal": {
        "etiket": "🖥️ Normal",
        "aciklama": "Acik zemin: ustte celik mavisi, alta soft turuncu gecis.",
        "renkler": {
            "zemin": "#eef2f6",
            "kenar_cubugu": "#1a2f52",
            "metin": "#1e293b",
            "soluk_metin": "#64748b",
            "kart": "#ffffff",
            "birincil": "#007BC0",
            "vurgu": "#F47B20",
            "lacivert": "#0F2D59",
            "cizgi": "#e2e8f0",
        },
        "plotly_sablon": "plotly_white",
        "plotly_metin": "#31333f",
        "ekstra_css": """
        img[style*="mix-blend-mode"] { background: #ffffff !important; border-radius: 10px !important;
            padding: 6px 12px !important; mix-blend-mode: normal !important; }
        section[data-testid="stSidebar"] { background: linear-gradient(90deg, #0F2D59 0%, #162f5c 55%, #1e3f73 100%) !important;
            border-right: 1px solid rgba(255,255,255,0.08) !important; }
        section[data-testid="stSidebar"] details > summary { background: linear-gradient(90deg, #0f2440, #1e4a8a) !important;
            border-radius: 8px !important; padding: 8px 12px !important; border: 1px solid rgba(0,195,255,0.25) !important; }
        section[data-testid="stSidebar"] p, section[data-testid="stSidebar"] span,
        section[data-testid="stSidebar"] label, section[data-testid="stSidebar"] summary,
        section[data-testid="stSidebar"] h1, section[data-testid="stSidebar"] h2,
        section[data-testid="stSidebar"] h3, section[data-testid="stSidebar"] h4,
        section[data-testid="stSidebar"] .stCaption { color: #e2e8f0 !important; }
        section[data-testid="stSidebar"] button[kind="secondary"] p,
        section[data-testid="stSidebar"] button[kind="secondary"] span { color: #1e293b !important; }
        section[data-testid="stSidebar"] button[kind="primary"] p,
        section[data-testid="stSidebar"] button[kind="primary"] span { color: #ffffff !important; }
        .section-header { background: linear-gradient(135deg, #0f2440, #1e4a8a) !important; }
        """,
    },
    "gece_operasyon": {
        "etiket": "🌙 Gece Operasyon",
        "aciklama": "Kumanda merkezi gece vardiyasi (koyu lacivert zemin, acik metin).",
        "renkler": {
            "zemin": "#0b1526",
            "kenar_cubugu": "#0f1e36",
            "metin": "#e2e8f0",
            "soluk_metin": "#94a3b8",
            "kart": "#13233d",
            "birincil": "#38bdf8",
            "vurgu": "#fb923c",
            "lacivert": "#38bdf8",
            "cizgi": "#243656",
        },
        "plotly_sablon": "plotly_dark",
        "plotly_metin": "#e2e8f0",
        "ekstra_css": """
        [style*="#1e293b"] { color: #f1f5f9 !important; }
        [style*="#0f172a"] { color: #f1f5f9 !important; }
        [style*="#475569"] { color: #e2e8f0 !important; }
        [style*="#64748b"] { color: #cbd5e1 !important; }
        section[data-testid="stSidebar"] p, section[data-testid="stSidebar"] span,
        section[data-testid="stSidebar"] label, section[data-testid="stSidebar"] summary,
        section[data-testid="stSidebar"] h1, section[data-testid="stSidebar"] h2,
        section[data-testid="stSidebar"] h3, section[data-testid="stSidebar"] h4,
        section[data-testid="stSidebar"] .stCaption { color: #e2e8f0 !important; }
        section[data-testid="stSidebar"] button[kind="secondary"] p,
        section[data-testid="stSidebar"] button[kind="secondary"] span { color: #1e293b !important; }
        section[data-testid="stSidebar"] button[kind="primary"] p,
        section[data-testid="stSidebar"] button[kind="primary"] span { color: #ffffff !important; }
        section[data-testid="stSidebar"] details > summary { background: #0a1628 !important;
            border-radius: 8px !important; padding: 8px 12px !important; }
        section[data-testid="stSidebar"] details summary,
        section[data-testid="stSidebar"] details summary p,
        section[data-testid="stSidebar"] details summary span { color: #f1f5f9 !important; opacity: 1 !important; }
        img[style*="mix-blend-mode"] { background: #ffffff !important; border-radius: 10px !important;
            padding: 6px 12px !important; mix-blend-mode: normal !important; }
        .rt-kpi, .rt-sidecard, .rt-plant-card, .metric-card { background: #13233d !important; border-color: #243656 !important; }
        .rt-kpi-value, .metric-value { color: #f1f5f9 !important; }
        .rt-table { background: #13233d !important; border-color: #243656 !important; }
        .rt-table td { border-color: #243656 !important; color: #e2e8f0 !important; }
        .rt-table tr.zebra td { background: #0f1e36 !important; }
        .rt-table tr.has-fault td { background: #3a1620 !important; }
        .rt-table tr.no-fault td { background: #0f2e1f !important; }
        .section-header { background: linear-gradient(135deg, #0f1e36, #1e3a5f) !important; }
        """,
    },
    "orman": {
        "etiket": "🌲 Orman",
        "aciklama": "Doga esintili acik tema (koyu yesil vurgular, kirik beyaz zemin).",
        "renkler": {
            "zemin": "#fafdf8",
            "kenar_cubugu": "#e8f0e6",
            "metin": "#1c2b1f",
            "soluk_metin": "#5f7263",
            "kart": "#ffffff",
            "birincil": "#166534",
            "vurgu": "#d97706",
            "lacivert": "#14532d",
            "cizgi": "#d3e0d3",
        },
        "plotly_sablon": "plotly_white",
        "plotly_metin": "#1c2b1f",
        "ekstra_css": """
        .section-header { background: linear-gradient(135deg, #14532d, #166534) !important; }
        """,
    },
    "yuksek_kontrast": {
        "etiket": "🔆 Yuksek Kontrast",
        "aciklama": "Erisilebilirlik temasi (siyah zemin, sari vurgular, kalin cizgiler).",
        "renkler": {
            "zemin": "#1b1b1f",
            "kenar_cubugu": "#232329",
            "metin": "#ffffff",
            "soluk_metin": "#e5e5e5",
            "kart": "#26262c",
            "birincil": "#facc15",
            "vurgu": "#facc15",
            "lacivert": "#facc15",
            "cizgi": "#525252",
        },
        "plotly_sablon": "plotly_dark",
        "plotly_metin": "#ffffff",
        "ekstra_css": """
        div[data-testid="stAppViewContainer"] h1, div[data-testid="stAppViewContainer"] h2,
        div[data-testid="stAppViewContainer"] h3, div[data-testid="stAppViewContainer"] h4 { color: #ffffff !important; }
        [style*="#1e293b"] { color: #f1f5f9 !important; }
        [style*="#0f172a"] { color: #f1f5f9 !important; }
        [style*="#334155"] { color: #e2e8f0 !important; }
        [style*="#475569"] { color: #e2e8f0 !important; }
        [style*="#64748b"] { color: #cbd5e1 !important; }
        [style*="#6b7280"] { color: #d1d5db !important; }
        div[data-testid="stAppViewContainer"] label, div[data-testid="stAppViewContainer"] .stCaption,
        section[data-testid="stSidebar"] label, section[data-testid="stSidebar"] .stCaption { color: #f1f5f9 !important; }
        section[data-testid="stSidebar"] p, section[data-testid="stSidebar"] span,
        section[data-testid="stSidebar"] summary { color: #f1f5f9 !important; }
        section[data-testid="stSidebar"] h1, section[data-testid="stSidebar"] h2,
        section[data-testid="stSidebar"] h3, section[data-testid="stSidebar"] h4 { color: #ffffff !important; }
        section[data-testid="stSidebar"] details > summary { background: #0a1628 !important;
            border-radius: 8px !important; padding: 8px 12px !important; }
        section[data-testid="stSidebar"] details summary,
        section[data-testid="stSidebar"] details summary p,
        section[data-testid="stSidebar"] details summary span { color: #f1f5f9 !important; opacity: 1 !important; }
        section[data-testid="stSidebar"] button[kind="secondary"] p,
        section[data-testid="stSidebar"] button[kind="secondary"] span { color: #1e293b !important; }
        section[data-testid="stSidebar"] button[kind="primary"] p,
        section[data-testid="stSidebar"] button[kind="primary"] span { color: #ffffff !important; }
        img[style*="mix-blend-mode"] { background: #ffffff !important; border-radius: 10px !important;
            padding: 6px 12px !important; mix-blend-mode: normal !important; }
        .rt-kpi, .rt-sidecard, .rt-plant-card, .metric-card { background: #26262c !important; border: 2px solid #525252 !important; }
        .rt-kpi-value, .metric-value { color: #ffffff !important; }
        .rt-table { background: #26262c !important; border: 2px solid #525252 !important; }
        .rt-table th { background: #facc15 !important; color: #000000 !important; }
        .rt-table td { border-color: #525252 !important; color: #ffffff !important; }
        .rt-table tr.zebra td { background: #1a1a1a !important; }
        .rt-table tr.has-fault td { background: #450a0a !important; }
        .rt-table tr.no-fault td { background: #052e16 !important; }
        .section-header { background: #26262c !important; border: 2px solid #facc15 !important; color: #facc15 !important; }
        a { color: #facc15 !important; }
        """,
    },
}


def tema_listesi():
    return [(anahtar, THEMES[anahtar]["etiket"]) for anahtar in THEMES]


def aktif_tema_anahtari():
    anahtar = st.session_state.get("ui_theme", VARSAYILAN_TEMA)
    if anahtar not in THEMES:
        anahtar = VARSAYILAN_TEMA
    return anahtar


def aktif_tema():
    return THEMES[aktif_tema_anahtari()]


def tema_css():
    """Palet degiskenleri + uygulama/kenar cubugu zemini (tum sayfalara basilir)."""
    tema = aktif_tema()
    r = tema["renkler"]
    return f"""
    :root {{
        --tm-zemin: {r['zemin']};
        --tm-kenar-cubugu: {r['kenar_cubugu']};
        --tm-metin: {r['metin']};
        --tm-soluk-metin: {r['soluk_metin']};
        --tm-kart: {r['kart']};
        --tm-birincil: {r['birincil']};
        --tm-vurgu: {r['vurgu']};
        --tm-lacivert: {r['lacivert']};
        --tm-cizgi: {r['cizgi']};
    }}
    section[data-testid="stSidebar"] {{
        background: {r['kenar_cubugu']} !important;
    }}
    div[data-testid="stAppViewContainer"] {{
        background-color: {r['zemin']} !important;
        color: {r['metin']} !important;
    }}
    {tema.get('ekstra_css', '')}
    """


def style_fig(fig):
    """Plotly grafigini aktif temaya uydurur (izler/dilim renklerine dokunmaz)."""
    tema = aktif_tema()
    try:
        koyu = "dark" in str(tema.get("plotly_sablon", ""))
        fig.update_layout(
            template=tema.get("plotly_sablon", "plotly_white"),
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0.25)" if koyu else "rgba(255,255,255,0.88)",
            font=dict(color=tema.get("plotly_metin", "#1e293b")),
        )
    except Exception:
        pass
    return fig


def apply_plotly_defaults():
    """Varsayilan Plotly sablonunu aktif temaya baglar (sayfa sayfa duzenleme gerekmez).

    Kagit (paper) seffaf olur — sayfa gradyani gorunur; cizim alani yari-beyaz
    kalir ki izgara/etiket okunurlugu bozulmasin. Iz renklerine dokunulmaz.
    """
    try:
        import plotly.io as pio
        import plotly.graph_objects as go
        tema = aktif_tema()
        koyu = "dark" in str(tema.get("plotly_sablon", ""))
        yazi = tema.get("plotly_metin", "#1e293b")
        cizgi = "rgba(255,255,255,0.15)" if koyu else "rgba(15,45,89,0.12)"
        sablon = go.layout.Template(
            layout=dict(
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(255,255,255,0.88)" if not koyu else "rgba(0,0,0,0.25)",
                font=dict(color=yazi),
                xaxis=dict(gridcolor=cizgi, linecolor=cizgi, tickfont=dict(color=yazi),
                           title=dict(font=dict(color=yazi))),
                yaxis=dict(gridcolor=cizgi, linecolor=cizgi, tickfont=dict(color=yazi),
                           title=dict(font=dict(color=yazi))),
                legend=dict(font=dict(color=yazi)),
            )
        )
        pio.templates["kurumsal"] = sablon
        pio.templates.default = "kurumsal"
    except Exception:
        pass


def render_theme_selector():
    """Sol menuye tema secici (tum modullerde gorunur)."""
    secenekler = tema_listesi()
    etiketler = [e for _, e in secenekler]
    anahtarlar = [a for a, _ in secenekler]
    aktif = aktif_tema_anahtari()
    secim = st.sidebar.selectbox(
        "🎨 Tema",
        options=etiketler,
        index=anahtarlar.index(aktif),
        key="ui_theme_selector",
        help="Arayuz renk paleti (oturumluk gecerli)",
    )
    st.session_state["ui_theme"] = anahtarlar[etiketler.index(secim)]
