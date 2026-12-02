"""
Deneysel Power Curve Analizi (Unified Root Cause Analysis)
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Bu modül, views/components/tab_rca.py bileşenini çağırarak render eder.
1.500 satırlık kod kopyasını önlemek için arayüz ve fizik motoru
services/rca_engine.py ve views/components/tab_rca.py üzerinde birleştirilmiştir.
Geriye dönük uyumluluk ve testler için tüm semboller re-export edilmektedir.
"""

from views.components.tab_rca import render

# Fizik motoru calculators/root_cause.py altında birleştirildi; burada yalnızca
# geriye dönük uyumluluk ve testler için re-export edilir (mantık kopyası yok).
from calculators.root_cause import (
    calculate_empirical_terrain_screening,
    calculate_iec_annex_m_turbulence_compensation,
    empirical_turbulence_adjustment,
)


# Standalone sayfa olarak import edildiğinde veya loader ile çağrıldığında
def main(*args, **kwargs):
    return render(*args, **kwargs)


if __name__ == "__main__":
    render()
