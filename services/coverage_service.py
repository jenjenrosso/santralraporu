"""
OEM grup kapsama raporu (DENEYSEL DEGIL, kalici gorunum).
Saf hesap katmani; Streamlit bagimliligi yok.

Amac: karisik filolu sahalarda (orn. Kiyikoy: Gamesa + Vestas) hangi uretici
grubunun hangi donemde ne kadar veri getirdigini gostermek; eksik veri
sessizce sifira gomulmeden grup etiketiyle gorunur olur.

SILME NOTU: kaldirma = bu dosya + testi sil, 0_Veri_Yukleme.py
bolumunu geri al. Baska dosya import etmez.
"""
import logging

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

ROLE_DEFS = [
    ('Guc', ['active power', 'activepower', 'aktif güç', 'aktif guc', 'aktifguc',
             'power_kw', 'power_mw', 'power', 'guc', 'güç'],
     ['possible', 'reactive', 'reaktif', 'limit', 'setpoint', 'temp', 'bearing',
      'target', 'order', 'loss', 'kayip', 'theoretical', 'teorik']),
    ('Ruzgar', ['windspeed', 'wind speed', 'wind_speed', 'rüzgar hızı', 'ruzgar hizi'],
     ['dir', 'yön', 'yon', 'dev', 'angle', 'setpoint', 'rotor']),
    ('Yon', ['winddir absolute', 'winddir', 'nacelle position', 'yaw position',
             'direction', 'yön', 'yon', 'vane', 'dir'],
     ['pitch']),
    ('Sicaklik', ['ambient temp', 'dış ortam', 'sicaklik', 'temperature', 'density',
                 'yoğunluk', 'yogunluk', 'airdensity'],
     ['gear', 'bearing', 'gen', 'oil', 'inverter', 'phase']),
    ('Pitch', ['pitch angle', 'blade pitch', 'pitch_angle', 'kanat açısı', 'kanat acisi'],
     []),
    ('Calisma sayaci', ['hourcounters average run', 'run avg', 'run_hours'],
     []),
    ('Uretilebilecek guc', ['possible power', 'possiblepower', 'possible_power',
                            'oem_poss', 'theoretical', 'teorik'],
     ['calculated']),
]


def _norm_turb(t):
    return str(t).upper().replace(' ', '')


def oem_map_for_plant(plant_meta):
    """{turbin: uretici}; uretici yoksa 'Bilinmiyor'."""
    out = {}
    try:
        items = plant_meta.items() if isinstance(plant_meta, dict) else []
        for t, m in items:
            oem = (m or {}).get('manufacturer') if isinstance(m, dict) else None
            out[_norm_turb(t)] = str(oem).strip() if oem else 'Bilinmiyor'
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] coverage.oem_map_for_plant: %s", e)
    return out


def find_role_col(columns, inc, exc=()):
    """Rol eslesmesi: ilk tam-eslesen baslik, yoksa None."""
    for c in columns:
        cl = str(c).lower().strip()
        if any(k in cl for k in inc) and not any(e in cl for e in exc):
            return c
    return None


def key_tags_present(df_scada):
    """{rol: sutun-adi-veya-None} — tum cerceve icin."""
    cols = list(df_scada.columns) if df_scada is not None else []
    return {role: find_role_col(cols, inc, exc) for role, inc, exc in ROLE_DEFS}


def oem_coverage(df_scada, time_col, oem_map, start_date, end_date, freq='10min'):
    """OEM grubu bazinda kapsama tablosu (DataFrame).

    Beklenen = denetim penceresindeki dilim sayisi x grup turbin sayisi.
    Eksik gun = grupta HIC satir olmayan gun sayisi.
    """
    cols_out = ['Grup', 'Turbin Sayisi', 'Turbinler', 'Ilk Veri', 'Son Veri',
                'Beklenen Satir', 'Gelen Satir', 'Eksik Satir', 'Kapsama %',
                'Eksik Gun']
    empty = pd.DataFrame(columns=cols_out)
    if df_scada is None or df_scada.empty or time_col not in df_scada.columns:
        return empty
    try:
        ts = pd.to_datetime(df_scada[time_col], errors='coerce')
        s_dt = pd.Timestamp(start_date).normalize()
        e_next = pd.Timestamp(end_date).normalize() + pd.Timedelta(days=1)
        if e_next <= s_dt:
            return empty
        slots = int((e_next - s_dt).total_seconds() // 600)
        turbs = sorted(df_scada['Turbine'].astype(str).unique().tolist()) \
            if 'Turbine' in df_scada.columns else []
        if not turbs:
            return empty
        groups = {}
        for t in turbs:
            g = oem_map.get(_norm_turb(t), 'Bilinmiyor')
            groups.setdefault(g, []).append(t)
        rows = []
        for g in sorted(groups):
            gt = groups[g]
            m = (ts >= s_dt) & (ts < e_next) & df_scada['Turbine'].astype(str).isin(gt)
            sub = ts[m]
            exp = slots * len(gt)
            got = int(m.sum())
            miss = max(0, exp - got)
            cov = (100.0 * got / exp) if exp else 0.0
            if not sub.empty:
                first = sub.min().strftime('%d.%m.%Y')
                last = sub.max().strftime('%d.%m.%Y')
                have_days = set(sub.dt.date.tolist())
            else:
                first, last, have_days = '—', '—', set()
            win_days = set(pd.date_range(s_dt, e_next, freq='D', inclusive='left').date.tolist())
            miss_days = len(win_days - have_days)
            rows.append({'Grup': g, 'Turbin Sayisi': len(gt),
                         'Turbinler': ', '.join(gt), 'Ilk Veri': first, 'Son Veri': last,
                         'Beklenen Satir': exp, 'Gelen Satir': got, 'Eksik Satir': miss,
                         'Kapsama %': round(cov, 1), 'Eksik Gun': miss_days})
        return pd.DataFrame(rows, columns=cols_out)
    except Exception:
        return empty


def group_tag_matrix(df_scada, time_col, oem_map):
    """{grup: {rol: True/False}} — grup satirlarinda en az bir dolu hucre."""
    out = {}
    try:
        if df_scada is None or df_scada.empty or 'Turbine' not in df_scada.columns:
            return out
        roles = key_tags_present(df_scada)
        for t in df_scada['Turbine'].astype(str).unique().tolist():
            g = oem_map.get(_norm_turb(t), 'Bilinmiyor')
            out.setdefault(g, {})
        for g in out:
            gt = [t for t in df_scada['Turbine'].astype(str).unique().tolist()
                  if oem_map.get(_norm_turb(t), 'Bilinmiyor') == g]
            sub = df_scada[df_scada['Turbine'].astype(str).isin(gt)]
            for role, col in roles.items():
                out[g][role] = bool(col is not None and not sub.empty
                                    and int(sub[col].notna().sum()) > 0)
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] coverage.group_tag_matrix: %s", e)
    return out
