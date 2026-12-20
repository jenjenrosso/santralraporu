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
from config.data_paths import oku_scada, oku_daily, oku_event, oku_ortak

logger = logging.getLogger(__name__)

inject_corporate_css()

render_page_header(
    "Filo Özeti",
    "Tüm santrallerin üretim, performans ve anlık durumu — tek ekran",
    "🌍",
    show_date_badge=False,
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


_AY_KISA = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]
_MISSING_RED = "background-color: #fecaca"


def paint_missing_red(val) -> str:
    """Verisi olmayan hücreler için hafif açık kırmızı zemin (NaN/None → kırmızı, diğerleri boş)."""
    try:
        if val is None or (isinstance(val, float) and np.isnan(val)) or pd.isna(val):
            return _MISSING_RED
    except Exception:
        return ""
    return ""


def format_month_value(value, decimals: int = 1) -> str:
    """Matris hücresi metni (pandas 3 Styler.format %-dizelerini literal bıraktığı için callable gerekir)."""
    try:
        if value is None or (isinstance(value, float) and np.isnan(value)) or pd.isna(value):
            return "—"
        return f"{float(value):.{int(decimals)}f}"
    except Exception:
        return "—"


def month_window_from_max(max_date) -> list:
    """Global maksimum tarihten geriye son 12 takvim ayı.

    Döner: [(yil, ay, etiket, ay_basi_ts, sonraki_ay_basi_ts), ...] kronolojik.
    Saf fonksiyondur (test edilebilir).
    """
    import calendar as _cal
    import datetime as _dt

    max_d = pd.to_datetime(max_date, errors="coerce")
    if pd.isna(max_d):
        today = _dt.date.today()
        max_d = pd.Timestamp(today.year, today.month, 1)
    y, m = int(max_d.year), int(max_d.month)
    # 11 ay geri git (toplam 12 ay)
    sy, sm = y, m - 11
    while sm <= 0:
        sm += 12
        sy -= 1
    out = []
    cy, cm = sy, sm
    for _ in range(12):
        _first = pd.Timestamp(cy, cm, 1)
        nm, ny = (cm % 12) + 1, cy + (1 if cm == 12 else 0)
        _next = pd.Timestamp(ny, nm, 1)
        out.append((cy, cm, f"{_AY_KISA[cm - 1]} {str(cy)[-2:]}", _first, _next))
        cy, cm = ny, nm
    return out


def fleet_month_window():
    """Filo günlük özetlerinin global maksimum tarihinden sabit 12-ay penceresi.

    Döner: (baslangic_iso, bitis_iso_kapsayici, aylar_listesi, pencere_etiketi).
    Tarih filtresi UI'ına bağlı değildir (Filo Özeti'nde filtre gizlidir).
    """
    import datetime as _dt

    _max_d = None
    try:
        from loaders.parquet_loader import get_parquet_date_bounds
        mapping_all, _curves, site_list = get_power_curve_metadata()
        for plant in sort_plant_names(site_list):
            try:
                _mn, _mx = get_parquet_date_bounds(str(oku_daily(plant)))
            except Exception:
                _mn, _mx = None, None
            if _mx is not None and (_max_d is None or _mx > _max_d):
                _max_d = _mx
    except Exception as ex:
        logger.debug("Filo pencere sınırı okunamadı: %s", ex)
    if _max_d is None:
        _max_d = _dt.date.today()
    months = month_window_from_max(_max_d)
    _s = months[0][3].date().isoformat()
    _e = (months[-1][4] - pd.Timedelta(days=1)).date().isoformat()
    _label = f"{months[0][2]} – {months[-1][2]}"
    return _s, _e, months, _label


def _read_plant_daily_frame(plant, start_ts=None, end_excl_ts=None):
    """Tek santralin günlük özet çerçevesini okur (taze önbellekse doğrudan parquet).

    start_ts / end_excl_ts verilirse [start, end) aralığına kırpılır; yoksa tam çerçeve döner.
    """
    from loaders.daily_summary_builder import is_daily_summary_cache_fresh, get_or_load_daily_summary
    d_path = str(oku_daily(plant))
    d = pd.DataFrame()
    if os.path.exists(d_path):
        _is_fresh = is_daily_summary_cache_fresh(plant)
        if _is_fresh:
            import pyarrow.parquet as pq
            _avail_cols = set(pq.ParquetFile(d_path).schema_arrow.names)
            d = pd.read_parquet(d_path, columns=[c for c in _DAILY_COLS if c in _avail_cols])
        else:
            _d_full = get_or_load_daily_summary(plant)
            d = _d_full[[c for c in _DAILY_COLS if c in _d_full.columns]].copy() if (_d_full is not None and not _d_full.empty) else pd.DataFrame()
    if d.empty:
        return d
    d['Date'] = pd.to_datetime(d['Date'], errors='coerce')
    if start_ts is not None:
        d = d[d['Date'] >= start_ts]
    if end_excl_ts is not None:
        d = d[d['Date'] < end_excl_ts]
    return d


def _fleet_stat_mtime_ns(path: str) -> int:
    try:
        return int(os.stat(path).st_mtime_ns) if path and os.path.exists(path) else 0
    except OSError:
        return 0


def _fleet_authorized_plants_and_sig():
    """Yetkili santral listesini ve dosya mtime imzasını önbellek anahtarı olarak döndürür.

    Böylece:
    1) Farklı yetkiye sahip kullanıcılar aynı cache girdisini asla paylaşmaz (yetki izolasyonu).
    2) Sabit süre sonu yerine yalnızca gerçek dosya değişikliğinde önbellek tazelenir.
    """
    _, _, site_list = get_power_curve_metadata()
    plants = sort_plant_names(site_list)
    try:
        from utils.role_manager import filter_authorized_plants
        plants = filter_authorized_plants(plants)
    except Exception as exc:
        # Fail-closed: yetki filtresi çalışamazsa TÜM santralleri gösterme.
        logger.warning(
            "Filo Özeti yetkili santral filtresi uygulanamadı (%s); boş liste ile devam ediliyor.",
            exc,
        )
        plants = []
    plants_tuple = tuple(plants)
    sig_parts = [
        (
            p,
            _fleet_stat_mtime_ns(str(oku_daily(p))),
            _fleet_stat_mtime_ns(str(oku_scada(p))),
            _fleet_stat_mtime_ns(str(oku_event(p))),
        )
        for p in plants_tuple
    ]
    sig_parts.append((
        "__shared__",
        _fleet_stat_mtime_ns(str(oku_ortak('turbine_metadata.json'))),
        _fleet_stat_mtime_ns(str(oku_ortak('curtailment_intervals.parquet'))),
        _fleet_stat_mtime_ns(str(oku_ortak('major_downtimes.db'))),
        _fleet_stat_mtime_ns(str(oku_ortak('major_downtimes.db')) + "-wal"),
    ))
    return plants_tuple, tuple(sig_parts)


@st.cache_data(show_spinner=False, max_entries=12)
def _load_fleet_monthly_matrix_impl(months_tuple, use_density, plants_tuple, mtimes_sig):
    del mtimes_sig  # cache invalidation key
    from services.kpi_engine import compute_plant_kpis

    matrix = {}
    for plant in plants_tuple:
        try:
            df = _read_plant_daily_frame(plant)
        except Exception as ex:
            logger.debug(f"Filo aylık matris okuma atlandı ({plant}): {ex}")
            df = pd.DataFrame()
        cells = []
        for (yy, mm) in months_tuple:
            _ms = pd.Timestamp(yy, mm, 1)
            _nm = pd.Timestamp(yy + (1 if mm == 12 else 0), (mm % 12) + 1, 1)
            if df.empty:
                cells.append(None)
                continue
            sub = df[(df['Date'] >= _ms) & (df['Date'] < _nm)]
            if sub.empty:
                cells.append(None)
                continue
            try:
                k = compute_plant_kpis(plant, sub, use_density=use_density)
                cells.append({
                    'prod': float(k.get('prod_mwh') or 0.0),
                    'cf': float(k.get('cf_pct')) if k.get('cf_pct') is not None else None,
                    'av': float(k.get('availability_pct')) if k.get('availability_pct') is not None else None,
                })
            except Exception as ex:
                logger.debug(f"Filo aylık KPI atlandı ({plant} {yy}-{mm:02d}): {ex}")
                cells.append(None)
        matrix[plant] = cells
    return matrix


def _load_fleet_monthly_matrix(months_tuple, use_density=True):
    """Her santral × 12 ay için (üretim, CF, availability) — yetki + mtime önbellekli."""
    plants_tuple, mtimes_sig = _fleet_authorized_plants_and_sig()
    return _load_fleet_monthly_matrix_impl(months_tuple, use_density, plants_tuple, mtimes_sig)


if hasattr(_load_fleet_monthly_matrix_impl, "clear"):
    _load_fleet_monthly_matrix.clear = _load_fleet_monthly_matrix_impl.clear


@st.cache_data(show_spinner=False, max_entries=12)
def _load_fleet_rows_impl(start_iso, end_iso, use_density, plants_tuple, mtimes_sig):
    del mtimes_sig  # cache invalidation key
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
    for plant in plants_tuple:
        safe = _safe_plant(plant)
        cap_mw, n_meta = _plant_capacity_mw(meta_all.get(plant, {}))
        d_path = str(oku_daily(plant))
        s_path = str(oku_scada(plant))
        row = {'Santral': plant, 'Kapasite_MW': cap_mw or None, 'Veri': False}

        if os.path.exists(d_path) or os.path.exists(s_path):
            try:
                d = _read_plant_daily_frame(
                    plant,
                    start_ts=_s,
                    end_excl_ts=(_e + pd.Timedelta(days=1)) if _e is not None else None,
                )
                if not d.empty:
                    from services.kpi_engine import compute_plant_kpis, strip_boundary_tail_days
                    k = compute_plant_kpis(plant, d, use_density=use_density)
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


def _load_fleet_rows(start_iso=None, end_iso=None, use_density=True):
    """Her saha için özet satırı üretir — yetki + mtime önbellekli."""
    plants_tuple, mtimes_sig = _fleet_authorized_plants_and_sig()
    return _load_fleet_rows_impl(start_iso, end_iso, use_density, plants_tuple, mtimes_sig)


if hasattr(_load_fleet_rows_impl, "clear"):
    _load_fleet_rows.clear = _load_fleet_rows_impl.clear


# Filo Özeti sabit 12-ay pencere kullanır (tarih filtresi UI'ı bu sayfada gizlidir).
_win_start_iso, _win_end_iso, _win_months, _win_label = fleet_month_window()
_win_month_keys = tuple((y, m) for (y, m, _lbl, _s, _e) in _win_months)
_fleet_range_txt = f" · Son 12 ay: {_win_label}"
_use_dens_fleet = bool(st.session_state.get('use_air_density_correction', True))
fleet_rows = _load_fleet_rows(
    start_iso=_win_start_iso,
    end_iso=_win_end_iso,
    use_density=_use_dens_fleet,
)
with_data = [r for r in fleet_rows if r.get('Veri')]

# ---------- 1) FİLO KPI KARTLARI ----------
render_section_header("⚡ Filo Performans Özeti")
if _fleet_range_txt:
    st.caption(f"📅 Bu sayfada tarih filtresi yoktur — tüm kartlar ve tablolar sabit pencereye göre hesaplanır{_fleet_range_txt}.")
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

# ---------- 3) AYLIK METRİK MATRİSİ (12 AY) ----------
st.markdown("<br>", unsafe_allow_html=True)
render_section_header("📅 Aylık Üretim / Kapasite Faktörü / Availability Matrisi (Son 12 Ay)")
st.caption(
    f"Satırlar santraller, sütunlar aylar{_fleet_range_txt}. Verisi olmayan aylar açık kırmızı ile gösterilir."
)
_met_choice = st.radio(
    "Metrik:",
    ["⚡ Üretim (MWh)", "📊 Kapasite Faktörü (%)", "🎯 Availability (%)"],
    horizontal=True,
    key="filo_monthly_metric",
)
_met_key = {"⚡": "prod", "📊": "cf", "🎯": "av"}[_met_choice[0]]
_met_prec = {"prod": 1, "cf": 1, "av": 2}[_met_key]
_matrix = _load_fleet_monthly_matrix(_win_month_keys, use_density=_use_dens_fleet)
_month_labels = [_lbl for (_y, _m, _lbl, _s, _e) in _win_months]
_row_by_plant = {r["Santral"]: r for r in fleet_rows}
_mat_rows = []
for _plant in [r["Santral"] for r in fleet_rows]:
    _cells = (_matrix or {}).get(_plant) or [None] * len(_win_months)
    _vals = [(c or {}).get(_met_key) if isinstance(c, dict) else None for c in _cells]
    _wrow = _row_by_plant.get(_plant, {})
    if _met_key == "prod":
        _summary = _wrow.get("Üretim_MWh")
    elif _met_key == "cf":
        _summary = _wrow.get("CF")
    else:
        _summary = _wrow.get("Availability")
    _summary = float(_summary) if _summary is not None and not (isinstance(_summary, float) and np.isnan(_summary)) else np.nan
    _mat_rows.append({"Santral": _plant, **{lbl: v for lbl, v in zip(_month_labels, _vals)}, "12 Ay": _summary})
_df_mat = pd.DataFrame(_mat_rows)
_styler = _df_mat.style.map(paint_missing_red).format(
    lambda v, _p=_met_prec: format_month_value(v, _p),
    na_rep="—",
    subset=[c for c in _df_mat.columns if c != "Santral"],
)
try:
    st.dataframe(_styler, width="stretch", hide_index=True)
except Exception:
    st.dataframe(_df_mat.fillna("—"), width="stretch", hide_index=True)
