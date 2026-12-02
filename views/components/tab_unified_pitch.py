"""
Pitch Analizi sekmesi: doğrudan Çift Eksenli Tekil Karşılaştırmalı Pitch Analizi görünümünü açar.
(Pitch Açısı 0°–90° Davranış Izgarası kullanıcı talebiyle kaldırıldı.)
"""
from __future__ import annotations


def render(**ctx) -> None:
    from views.components.tab_pitch import render as render_pitch_single
    render_pitch_single(**ctx)
