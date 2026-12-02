"""Tema kaydi: paletler + plotly yardimcisi (streamlit bagimlisi, session'siz kisimlar)."""
from ui.styles import themes as T


def test_kayitta_iki_tema():
    assert set(T.THEMES) == {"normal", "gece_operasyon", "orman", "yuksek_kontrast"}
    assert T.VARSAYILAN_TEMA == "normal"
    for anahtar, palet in T.THEMES.items():
        assert palet["etiket"] and palet["plotly_sablon"]
        assert len(palet["renkler"]) == 9, anahtar


def test_style_fig_sablon_uygular():
    import plotly.graph_objects as go
    fig = go.Figure(data=[go.Pie(labels=["A"], values=[1])])
    T.style_fig(fig)
    assert fig.layout.template is not None
    assert fig.layout.paper_bgcolor == "rgba(0,0,0,0)"


def test_plotly_varsayilan_seffaf_kagit():
    T.apply_plotly_defaults()
    import plotly.io as pio
    assert pio.templates.default == "kurumsal"
    assert pio.templates["kurumsal"].layout.paper_bgcolor == "rgba(0,0,0,0)"
