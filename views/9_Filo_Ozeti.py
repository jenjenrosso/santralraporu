"""
Filo Özeti — Tüm Santraller (Executive Fleet Dashboard)
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Verisi yüklenmiş tüm sahaları tek ekranda toplar:
1) Filo KPI kartları (üretim, kapasite faktörü, availability, duruş kaybı)
2) Santral karşılaştırma tablosu
3) Anlık durum paneli (son rüzgar/güç + 24 saatlik rüzgar grafiği)
Verisi olmayan saha "—" ile gösterilir, tabloyu bozmaz.
"""
import os
import json
import logging

import streamlit as st
import pandas as pd
import numpy as np

from theme import inject_corporate_css, render_page_header, render_section_header, render_metric_card
from utils.config_manager import sort_plant_names
from services.plant_data_service import get_power_curve_metadata
from config.data_paths import oku_scada, oku_daily, oku_ortak

logger = logging.getLogger(__name__)

inject_corporate_css()

render_page_header(
    "Filo Özeti",
    "Tüm santrallerin üretim, performans ve anlık durumu — tek ekran",
    "🌍",
)

_DAILY_COLS = [
    'Date', 'Turbine', 'Prod_MWh', 'Prod_Clip_MWh', 'Internal_Cons_MWh', 'Scada_Count',
    'Run_Hours', 'Has_Run_Counter', 'External_Grid_Hours', 'Down_Hours', 'Fault_Count',
    'Wind_Mean', 'Theo_MWh', 'Theo_MWh_IEC', 'OEM_Poss_MWh',
    'Down_Loss_MWh', 'Down_Loss_MWh_IEC', 'Down_Loss_MWh_Standart',
    'Micro_Down_Loss_MWh', 'Micro_Down_Loss_MWh_IEC',
    'Curtail_Loss_MWh', 'Curtail_Loss_MWh_IEC',
    'Curtail_Down_Loss_MWh', 'Curtail_Down_Loss_MWh_IEC',
    'Curtail_Derate_Loss_MWh', 'Curtail_Derate_Loss_MWh_IEC',
    'Derate_Loss_MWh', 'Derate_Loss_MWh_IEC',
    'Underperf_MWh', 'Underperf_MWh_IEC',
    'Overperf_MWh', 'Overperf_MWh_IEC',
]


def _safe_plant(plant: str) -> str:
    return str(plant).replace("/", "_").replace("\\", "_").replace(":", "_")


def _find_col(columns, keywords, exclude=()):
    for c in columns:
        cl = str(c).lower()
        if any(k in cl for k in keywords) and not any(e in cl for e in exclude):
            return c
    return None


def _plant_capacity_mw(plant_meta: dict):
    vals = []
    for v in (plant_meta or {}).values():
        if isinstance(v, dict):
            try:
                kw = float(v.get('capacity_kw', 0) or 0)
                if kw > 0:
                    vals.append(kw)
            except (TypeError, ValueError):
                pass
    return sum(vals) / 1000.0, len(vals)


@st.cache_data(show_spinner=False, ttl=600, max_entries=6)
def _load_fleet_rows(start_iso=None, end_iso=None, use_density=True):
    """Her saha için özet satırı üretir (günlük özet öncelikli, SCADA yedeği).
    Tarih aralığı verilirse (ISO 'YYYY-MM-DD') satırlar o aralığa kırpılır."""
    mapping_all, _curves, site_list = get_power_curve_metadata()
    plants = sort_plant_names(site_list)
    from utils.role_manager import filter_authorized_plants
    plants = filter_authorized_plants(plants)
    try:
        meta_path = str(oku_ortak('turbine_metadata.json'))
        with open(meta_path, 'r', encoding='utf-8') as f:
            meta_all = json.load(f)
    except Exception:
        meta_all = {}
    _s = pd.to_datetime(start_iso, errors='coerce') if start_iso else None
    _e = pd.to_datetime(end_iso, errors='coerce') if end_iso else None
    _s = _s if _s is not None and not pd.isna(_s) else None
    _e = _e if _e is not None and not pd.isna(_e) else None

    rows = []
    for plant in plants:
        safe = _safe_plant(plant)
        cap_mw, n_meta = _plant_capacity_mw(meta_all.get(plant, {}))
        d_path = str(oku_daily(plant))
        s_path = str(oku_scada(plant))
        row = {'Santral': plant, 'Kapasite_MW': cap_mw or None, 'Veri': False}

        if os.path.exists(d_path) or os.path.exists(s_path):
            try:
                from loaders.daily_summary_builder import is_daily_summary_cache_fresh, get_or_load_daily_summary
                _is_fresh = is_daily_summary_cache_fresh(plant)
                if _is_fresh:
                    import pyarrow.parquet as pq
                    _avail_cols = set(pq.ParquetFile(d_path).schema_arrow.names)
                    d = pd.read_parquet(d_path, columns=[c for c in _DAILY_COLS if c in _avail_cols])
                else:
                    _d_full = get_or_load_daily_summary(plant)
                    d = _d_full[[c for c in _DAILY_COLS if c in _d_full.columns]].copy() if (_d_full is not None and not _d_full.empty) else pd.DataFrame()
                if not d.empty:
                    d['Date'] = pd.to_datetime(d['Date'], errors='coerce')
                    if _s is not None:
                        d = d[d['Date'] >= _s]
                    if _e is not None:
                        d = d[d['Date'] < _e + pd.Timedelta(days=1)]
                    if d.empty:
                        rows.append(dict(row, **{'Veri': False}))
                        continue
                    from services.kpi_engine import compute_plant_kpis, strip_boundary_tail_days
                    k = compute_plant_kpis(plant, d, use_density=use_density, capacity_mw_override=cap_mw or None)
                    d_clean, _ = strip_boundary_tail_days(d)
                    row.update({
                        'Veri': True,
                        'Kapasite_MW': k['capacity_mw'] or cap_mw or None,
                        'Üretim_MWh': round(k['prod_mwh'], 1),
                        'Üretim_MWh_Exact': float(k['prod_mwh']),
                        'CF': round(k['cf_pct'], 2) if k['capacity_mw'] and k['period_hours'] else None,
                        'Availability': round(k['availability_pct'], 2) if k['turbine_count'] and k['period_hours'] else None,
                        'Duruş_Saati': round(k['down_hours'], 1),
                        'Türbin': k['turbine_count'],
                        'Gün': k['covered_days'],
                        'Saat': k['period_hours'],
                        'MW_Saat': float(k.get('total_possible_mw_hours') or (k['capacity_mw'] * k['period_hours'])),
                        'Turbin_Saat': float(k.get('total_possible_farm_hours') or (k['turbine_count'] * k['period_hours'])),
                        'Run_Saati': k['eff_avail_hours'],
                        'Dönem': f"{d_clean['Date'].min().date():%d.%m.%Y} – {d_clean['Date'].max().date():%d.%m.%Y}",
                    })
            except Exception as ex:
                logger.debug(f"Filo özeti günlük okuma atlandı ({plant}): {ex}")

        if not row['Veri'] and os.path.exists(s_path):
            try:
                import duckdb
                import pyarrow.parquet as pq
                schema = pq.read_schema(s_path).names
                tcol = next((c for c in schema if 'date' in c.lower() or 'time' in c.lower() or 'zaman' in c.lower()), schema[0])
                pcol = _find_col(schema, ['active power', 'aktif g', 'active_power', 'activepower'], ('possible', 'reactive', 'reaktif', 'limit', 'setpoint'))
                if pcol is not None:
                    q = f'SELECT "{tcol}", "{pcol}"'
                    if 'Turbine' in schema: q += ', "Turbine"'
                    s_path_sql = s_path.replace('\\', '/')
                    q += f' FROM read_parquet(\'{s_path_sql}\') WHERE "{tcol}" IS NOT NULL'
                    if _s is not None: q += f' AND "{tcol}" >= \'{_s.strftime("%Y-%m-%d")}\''
                    if _e is not None: q += f' AND "{tcol}" < \'{(_e + pd.Timedelta(days=1)).strftime("%Y-%m-%d")}\''
                    s_all = duckdb.query(q).df()
                    s_all[tcol] = pd.to_datetime(s_all[tcol], errors='coerce')
                    if s_all.empty:
                        continue
                    n_t = int(s_all['Turbine'].nunique()) if 'Turbine' in s_all.columns else n_meta
                    per_h = max(1.0, (s_all[tcol].max() - s_all[tcol].min()).total_seconds() / 3600.0)
                    prod = float(pd.to_numeric(s_all[pcol], errors='coerce').fillna(0).sum() / 6.0 / 1000.0)
                    row.update({
                        'Veri': True, 'Üretim_MWh': round(prod, 1),
                        'CF': round(100.0 * prod / (cap_mw * per_h), 2) if cap_mw else None,
                        'Availability': None, 'Duruş_Kaybı_MWh': None, 'Duruş_Saati': None,
                        'Türbin': n_t, 'Saat': per_h, 'Run_Saati': None,
                        'Dönem': f"{s_all[tcol].min():%d.%m.%Y} – {s_all[tcol].max():%d.%m.%Y}",
                    })
            except Exception as ex:
                logger.debug(f"Filo özeti SCADA okuma atlandı ({plant}): {ex}")

        rows.append(row)
    return rows


fleet_rows = None
_f_gs = st.session_state.get('global_start_date')
_f_ge = st.session_state.get('global_end_date')
if not _f_gs or not _f_ge:
    _gdp = st.session_state.get('global_date_picker')
    if isinstance(_gdp, (tuple, list)) and len(_gdp) >= 1:
        _f_gs = _f_gs or _gdp[0]
        _f_ge = _f_ge or (_gdp[1] if len(_gdp) > 1 else _gdp[0])
_fleet_range_txt = ""
if _f_gs and _f_ge:
    try:
        _fleet_range_txt = f" · Seçili aralık: {pd.to_datetime(_f_gs):%d.%m.%Y} – {pd.to_datetime(_f_ge):%d.%m.%Y}"
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] <modul>: %s", e)
_use_dens_fleet = bool(st.session_state.get('use_air_density_correction', True))
fleet_rows = _load_fleet_rows(
    start_iso=str(_f_gs) if _f_gs else None,
    end_iso=str(_f_ge) if _f_ge else None,
    use_density=_use_dens_fleet,
)
with_data = [r for r in fleet_rows if r.get('Veri')]

# ---------- 1) FİLO KPI KARTLARI ----------
render_section_header("⚡ Filo Performans Özeti")
if _fleet_range_txt:
    st.caption(f"📅 Tarih filtresine bağlı — tüm kartlar ve tablo seçili aralığa göre hesaplanır{_fleet_range_txt}.")
if not with_data:
    st.info("Henüz hiçbir sahaya SCADA verisi yüklenmemiş. Veri Yükleme sayfasından başlayın.")
else:
    tot_prod = sum(float(r.get('Üretim_MWh_Exact', r['Üretim_MWh'])) for r in with_data)
    tot_cap = sum((r['Kapasite_MW'] or 0) for r in with_data)
    # Filo CF = toplam üretim / toplam (kapasite × saat): dönemleri farklı
    # sahalarda bile doğru kapanan enerji oranı. CF'lerin ortalaması DEĞİL.
    _den_cf = sum(float(r.get('MW_Saat') or ((r['Kapasite_MW'] or 0) * (r.get('Saat') or 0))) for r in with_data)
    fleet_cf = (100.0 * tot_prod / _den_cf) if _den_cf else None
    _run = sum((r.get('Run_Saati') or 0) for r in with_data if r.get('Run_Saati') is not None)
    _den_av = sum(float(r.get('Turbin_Saat') or ((r.get('Türbin') or 0) * (r.get('Saat') or 0))) for r in with_data if r.get('Run_Saati') is not None)
    fleet_av = (100.0 * _run / _den_av) if _den_av else None

    _days_vals = [int(r['Gün']) for r in with_data if r.get('Gün')]
    if len(_days_vals) >= 2 and min(_days_vals) != max(_days_vals):
        st.caption(
            f"ℹ️ Santral veri kapsamları farklılık göstermektedir ({min(_days_vals)} – {max(_days_vals)} gün); "
            "Filo Kapasite Faktörü MW-saat, Filo Availability ise türbin-saat ağırlıklı hesaplanmıştır."
        )

    k1, k2, k3 = st.columns(3)
    with k1:
        render_metric_card("Filo Üretimi", f"{tot_prod:,.1f}", "MWh", "blue")
    with k2:
        render_metric_card("Filo Kapasite Faktörü", f"% {fleet_cf:.2f}" if fleet_cf is not None else "—", f"{tot_cap:.1f} MW kurulu", "green")
    with k3:
        render_metric_card("Filo Availability", f"% {fleet_av:.2f}" if fleet_av is not None else "—", "çalışma saati oranı", "orange")

# ---------- 2) KARŞILAŞTIRMA TABLOSU ----------
st.markdown("<br>", unsafe_allow_html=True)
render_section_header("📊 Santral Karşılaştırma Tablosu")
tab_rows = []
for r in fleet_rows:
    if not r.get('Veri'):
        tab_rows.append({'Santral': r['Santral'], 'Üretim (MWh)': np.nan, 'Kapasite Faktörü (%)': np.nan,
                         'Availability (%)': np.nan, 'Durum': '🔴 Veri yok',
                         'Türbin': '—', 'Dönem': '—'})
        continue
    av = r.get('Availability')
    tab_rows.append({'Santral': r['Santral'], 'Üretim (MWh)': r['Üretim_MWh'],
                     'Kapasite Faktörü (%)': r.get('CF'), 'Availability (%)': av,
                     'Durum': '🟢 Normal' if av is None or av >= 90 else ('🟡 İzle' if av >= 80 else '🔴 Kritik'),
                     'Türbin': r.get('Türbin'), 'Dönem': r.get('Dönem')})
df_tab = pd.DataFrame(tab_rows)
st.dataframe(
    df_tab,
    width="stretch",
    hide_index=True,
    column_config={
        'Üretim (MWh)': st.column_config.NumberColumn(format="%.1f"),
        'Kapasite Faktörü (%)': st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.1f%%"),
        'Availability (%)': st.column_config.NumberColumn(format="%.2f%%"),
    },
)
