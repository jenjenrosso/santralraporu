# -*- coding: utf-8 -*-
"""Güç eğrisi nokta kuralları (saf iş kuralı, IO yok).

Kaynak: `kurulum_kiti/kur_firma.py::_egri_dogrula` — kurulum sihirbazı arşive
kaldırılırken tek kural kaynağı buraya taşındı. `services/master_data_audit.py`
bu fonksiyonu kullanır; kurulum kiti silinse bile denetim zayıflamaz.

Kurallar:
- her nokta sayısal olmalı (ondalık ayraç olarak ',' da kabul)
- negatif rüzgar/güç olamaz
- her eğri kodu en az 2 nokta içermeli
- aynı eğri kodunda tekrar eden rüzgar degeri olamaz
- sonuç rüzgar hızına göre sıralı döner
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Tuple


class PowerCurveRuleError(ValueError):
    """Güç eğrisi nokta kuralı ihlali."""


def _temizle(v) -> str:
    return (str(v) if v is not None else "").strip().strip('"').strip("'")


def validate_power_curve_points(
    ham_satirlar: Iterable[Tuple[str, object, object]],
    kaynak_adi: str,
) -> Dict[str, List[Tuple[float, float]]]:
    """(kod, ruzgar_ham, guc_ham) satırlarını doğrular.

    Dönüş: {kod: [(ws, kw), ...]} (rüzgara göre sıralı).
    Hata durumunda PowerCurveRuleError fırlatır; mesajlar kurulum kitindeki
    orijinal doğrulama ile aynı tutulur (denetim çıktısı değişmesin).
    """
    gruplanmis: Dict[str, List[Tuple[float, float]]] = {}
    for kod, ws_ham, kw_ham in ham_satirlar:
        kod = _temizle(kod)
        if not kod:
            continue
        try:
            ws = float(str(ws_ham).replace(",", "."))
            kw = float(str(kw_ham).replace(",", "."))
        except (ValueError, AttributeError):
            raise PowerCurveRuleError(
                f"{kaynak_adi}: sayi olmali ({kod!r}: {ws_ham!r} / {kw_ham!r})."
            )
        if ws < 0 or kw < 0:
            raise PowerCurveRuleError(f"{kaynak_adi}: negatif deger olmaz ({kod!r}: {ws} / {kw}).")
        gruplanmis.setdefault(kod, []).append((ws, kw))

    if not gruplanmis:
        raise PowerCurveRuleError(f"{kaynak_adi}: en az bir egri noktasi gerekli.")

    for kod, noktalar in gruplanmis.items():
        if len(noktalar) < 2:
            raise PowerCurveRuleError(f"{kaynak_adi}: {kod!r} en az 2 nokta olmali.")
        ruzgarlar = [w for w, _ in noktalar]
        if len(set(ruzgarlar)) != len(ruzgarlar):
            raise PowerCurveRuleError(f"{kaynak_adi}: {kod!r} tekrar eden ruzgar degeri var.")
        gruplanmis[kod] = sorted(noktalar)

    return gruplanmis


def validate_curve_coverage(egri_verileri: dict, turbin_kodlari: set, kaynak_adi: str) -> None:
    """Türbinlerde kullanılan her eğri kodunun noktası olmalı."""
    eksik = sorted(k for k in turbin_kodlari if k and k not in (egri_verileri or {}))
    if eksik:
        raise PowerCurveRuleError(
            f"{kaynak_adi}: TURBINLER'de gecen bu kodlarin egrisi yok: {', '.join(eksik)}"
        )
