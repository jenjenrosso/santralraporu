"""OEM grup kapsama servisi testleri (saf hesap, UI yok)."""
import pandas as pd

from services.coverage_service import (
    find_role_col,
    group_tag_matrix,
    key_tags_present,
    oem_coverage,
    oem_map_for_plant,
)


def _frame():
    # Gamesa T1-T2: 1 Agustos tam; Vestas T3: 2 Agustos ilk yari (12 dilim).
    rows = []
    for h in range(0, 24):
        for m in (0, 10, 20, 30, 40, 50):
            for t in ('WTG01', 'WTG02'):
                rows.append({'PCTimeStamp': pd.Timestamp(f'2026-08-01 {h:02d}:{m:02d}'),
                             'Turbine': t, 'ActivePower': 800.0, 'WindSpeed': 6.0})
    for h in range(0, 12):
        for m in (0, 10, 20, 30, 40, 50):
            rows.append({'PCTimeStamp': pd.Timestamp(f'2026-08-02 {h:02d}:{m:02d}'),
                         'Turbine': 'WTG03', 'ActivePower': 900.0, 'WindSpeed': 7.0})
    return pd.DataFrame(rows)


def _omap():
    return {'WTG01': 'Gamesa', 'WTG02': 'Gamesa', 'WTG03': 'Vestas'}


def test_oem_map_unknown():
    assert oem_map_for_plant({'WTG01': {'manufacturer': 'Gamesa'},
                              'WTG09': {}}) == {'WTG01': 'Gamesa', 'WTG09': 'Bilinmiyor'}
    assert oem_map_for_plant(None) == {}


def test_role_detection():
    df = _frame()
    roles = key_tags_present(df)
    assert roles['Guc'] == 'ActivePower'
    assert roles['Ruzgar'] == 'WindSpeed'
    assert roles['Pitch'] is None
    assert find_role_col(['X', 'Possible Power'], ['possible power'], ['calculated']) == 'Possible Power'


def test_oem_coverage_counts():
    df = _frame()
    cov = oem_coverage(df, 'PCTimeStamp', _omap(),
                       pd.Timestamp('2026-08-01').date(), pd.Timestamp('2026-08-02').date())
    assert set(cov['Grup']) == {'Gamesa', 'Vestas'}
    g = cov.set_index('Grup').to_dict('index')
    assert g['Gamesa']['Turbin Sayisi'] == 2
    assert g['Vestas']['Turbin Sayisi'] == 1
    # Pencere: 2 gun x 144 dilim. Gamesa 1 gun tam (288), Vestas 72 dilim.
    assert g['Gamesa']['Gelen Satir'] == 288
    assert g['Vestas']['Gelen Satir'] == 72
    assert g['Gamesa']['Eksik Satir'] == 2 * 288 - 288
    assert g['Vestas']['Eksik Gun'] == 1  # 1 Agustos'ta hic Vestas satiri yok
    assert g['Gamesa']['Kapsama %'] == 50.0


def test_oem_coverage_empty_safe():
    assert oem_coverage(pd.DataFrame(), 'PCTimeStamp', {}, '2026-08-01', '2026-08-02').empty
    assert oem_coverage(_frame(), 'Yok', _omap(), '2026-08-01', '2026-08-02').empty


def test_group_tag_matrix():
    m = group_tag_matrix(_frame(), 'PCTimeStamp', _omap())
    assert m['Gamesa']['Guc'] is True
    assert m['Gamesa']['Ruzgar'] is True
    assert m['Vestas']['Pitch'] is False
