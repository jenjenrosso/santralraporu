# -*- coding: utf-8 -*-
"""
İşletme — Kısıntı & Derate Talimat Yönetimi: Terimler & Hesaplama Kılavuzu (Bilgi Köşesi)
=========================================================================================
Günlük sade dille tüm kısaltmaları ve kilitli kayıp hesaplama kurallarını açıklar.
"""
from __future__ import annotations

import streamlit as st


def render_talimat_guide_panel() -> None:
    """Kısaltmaları ve 4 talimat tipinin kilitli hesaplama mantığını gösteren açılır bilgi köşesi."""
    with st.expander("📘 Terimler & Hesaplama Kılavuzu (Bilgi Köşesi)", expanded=False):
        c1, c2 = st.columns(2)
        with c1:
            st.markdown(
                """
                **Temel Kısaltmalar (Günlük Dille)**
                * **Possible Power (`P_eff`):** O saatte sahadaki **sağlam (arızada olmayan) türbinlerin** o anki rüzgarda gerçekten üretebileceği güçtür (MW). *(Örn. 27 türbinin 4'ü majör arızadaysa 27'sinin değil, çalışan 23 türbinin gücüdür; sistem aktif majör/arıza düşümünü otomatik yapar.)*
                * **OSOS (Gerçekleşen Üretim):** EPİAŞ Şeffaflık / elektrik sayacından okunan fiili saatlik üretimdir (MWh).
                * **KGÜP:** Bir gün önceden piyasaya bildirilen saatlik üretim planıdır (MWh).
                * **YAT (Yük Atma Talimatı):** TEİAŞ'ın şebeke dengesi için *"planından şu kadar MW düş"* talimatıdır.
                * **SKA (Sistem Kullanım Anlaşması):** Şebekenin çok yüklü olduğu özel saatlerde TEİAŞ/Bölge YTM tarafından verilen sözleşme tavanı kısıntısıdır *(normalde lisans gücü geçerlidir; Saros `138.0 MW`, Pelit `74.3 MW`, Harmanlık `50.0 MW`, Koru `50.0 MW` varsayılan gelir ve değiştirilebilir)*.
                * **Bölge YTM Sözlü Talimat:** Yazılı belge olmadan Bölge Yük Tevzi Merkezi'nin telefonla verdiği tavan (max set) talimatıdır *(denetim izi için telefon/isim notu zorunludur)*.
                """
            )
        with c2:
            st.markdown(
                """
                **Kilitli Kayıp Hesabı Nasıl Çalışır?**
                * **YAT Talimatı:** Hedef Güç = `max(0, KGÜP − YAT)`.  
                  `Kayıp = max(0, P_eff − Hedef) × Süre`
                * **Enerji Ticaret / SKA / Bölge YTM:** Hedef Güç = `Max Set Değeri (MW)`.  
                  `Kayıp = max(0, P_eff − Max Set) × Süre`  
                  *(Enerji Ticaret'te **`KGÜP'e Uy`** işaretlenirse `Max Set = KGÜP` olur.)*
                * **Tam Saat Kuralı (`13:00 → 13:59`):** Başlangıç `:00` ve bitiş `:59` (59 dk) girilirse sistem bunu doğrudan **`1.00 saat` (60 dk)** kabul eder.
                * **Tablodaki 3 Kayıp Sütunu Ne Anlama Gelir?**
                  * **Brüt Kayıp (MWh):** O saatte arızalı türbinler düşülmeden, tüm santral üzerinden formülle hesaplanan ham talimat kaybıdır (`P_eff − Hedef`).
                  * **Arıza/Majör Düşümü (MWh):** Talimat anında zaten arızada/bakımda olduğu için elektrik üretemeyecek türbinlerin payıdır (aynı kaybın hem arıza hem talimat olarak iki kez sayılmasını önler).
                  * **Gerçek Net Kayıp (MWh):** Raporlamada esas alınan gerçek talimat kaybıdır (`Brüt Kayıp − Arıza/Majör Düşümü`).
                  * **Fiili Kayıp & Limit Durumu (Denetim):** Tam saatlik kayıtta santral hedefin üzerinde üretmişse (`OSOS > Hedef`), sistem **`⚠️ Talimat Limiti Aşıldı`** uyarısı verir ve gerçek kaybı (`P_eff − OSOS`) ayrıca gösterir.
                * **Hibrit Santral (Saros RES + GES):** Gündüz GES kısıntısı varsa `GES Potansiyeli (MW)` girildiğinde toplam potansiyele eklenir.
                """
            )
