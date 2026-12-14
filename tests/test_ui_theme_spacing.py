# -*- coding: utf-8 -*-
"""Tema bosluk sozlesmesi: tek birlesik <style> blogu + kompakt ust bosluklar."""
import ui.styles.theme as TH


class _FakeSt:
    def __init__(self):
        self.session_state = {}
        self.markdown_calls = []

    def markdown(self, body, unsafe_allow_html=False):
        self.markdown_calls.append(str(body))


def _calistir(monkeypatch):
    fake = _FakeSt()
    monkeypatch.setattr(TH, "st", fake)
    TH.inject_corporate_css()
    return fake


def test_tek_birlesik_style_blogu(monkeypatch):
    fake = _calistir(monkeypatch)
    stiller = [c for c in fake.markdown_calls if "<style>" in c]
    assert len(stiller) == 1, f"beklenen 1 <style> blogu, bulunan: {len(stiller)}"
    assert stiller[0].count("<style>") == 1


def test_bosluk_ve_hayalet_kural_sozlesmesi(monkeypatch):
    fake = _calistir(monkeypatch)
    stiller = [c for c in fake.markdown_calls if "<style>" in c]
    assert stiller, "hic <style> blogu basilmadi"
    css = stiller[0]
    assert "style:only-child" in css
    assert "padding-top: 0.75rem" in css
    assert "stSidebarUserContent" in css
    assert "1.2rem" not in css
