"""
Dashboard pilot şablonu: Türbin Performansı (Aylık) — Faz A.
Sözleşme: hesap YOK (services/dashboard_agg), bu dosya seçer/çizer/listeler.
Kapsam: bilgi kartları, KPI kartları + göstergeler, kayıp pastası,
günlük yığılmış barlar, power curve, ay gezgini. Rozet/yön/pitch Faz B.
"""
import json
import html
import math

import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from theme import render_metric_card
from loaders.event_processor import get_or_load_daily_summary
from loaders.metadata_loader import load_turbine_metadata
from config.plant_registry import get_default_plant_id
from navigation.sidebar import render_page_header_with_plant
from services.dashboard_agg import (
    aggregate_monthly, daily_breakdown, pc_cut_speeds, parse_model,
    cf_effective, sector_summary, sector_index, expected_power,
    performance_ratio, binned_median, daily_kpis, oem_logo_datauri,
)


def _col(df, base, use_density):
    for cand in ([f"{base}_IEC"] if use_density else []) + [base]:
        if cand in df.columns:
            return cand
    return None


def _resolve_monthly_turbine_meta(active_plant, turb, meta_all=None, plant_turbines=None):
    """Aylık türbin görünümü için meta/kapasite/model çözümü.

    Seri-no anahtarlı Saros/Pelit metadata'sı `resolve_turbine_meta` ile WTGxx
    sorgusuna çözülür; envanterdeki seri-no adları da `canonical_turbine_code`
    ile eşleştirilir. Dönüş: `(tmeta, capacity_mw, model_raw, farm_mw)`.
    """
    from loaders.metadata_loader import resolve_turbine_meta, canonical_turbine_code

    if meta_all is None:
        try:
            meta_all = load_turbine_metadata()
        except Exception:
            meta_all = {}
    plant_meta = (meta_all or {}).get(active_plant, {}) if isinstance(meta_all, dict) else {}
    tmeta = resolve_turbine_meta(plant_meta, turb) or {}

    cap_mw = None
    if isinstance(tmeta, dict):
        for key in ("rated_kw", "rated_power_kw", "capacity_kw"):
            try:
                val = float(tmeta.get(key) or 0)
            except (TypeError, ValueError):
                val = 0.0
            if math.isfinite(val) and val > 0:
                cap_mw = val / 1000.0
                break
        if cap_mw is None:
            try:
                val = float(tmeta.get("capacity_mw") or 0)
            except (TypeError, ValueError):
                val = 0.0
            if math.isfinite(val) and val > 0:
                cap_mw = val

    model_raw = ""
    if isinstance(tmeta, dict):
        for key in ("model", "turbine_model"):
            val = tmeta.get(key)
            if val and str(val).strip().lower() not in ("nan", "none"):
                model_raw = str(val).strip()
                break

    farm_mw = None
    if plant_turbines is not None:
        try:
            farm_mw = round(sum(float(t.get("capacity_mw", 0) or 0) for t in plant_turbines), 1) or None
        except (TypeError, ValueError):
            farm_mw = None

    target_code = None
    if plant_meta:
        try:
            target_code = canonical_turbine_code(plant_meta, turb)
        except Exception:
            target_code = None

    for t in (plant_turbines or []):
        t_name = str(t.get("name", ""))
        matched = t_name.strip().lower() == str(turb).strip().lower()
        if not matched and target_code:
            try:
                matched = canonical_turbine_code(plant_meta, t_name) == target_code
            except Exception:
                matched = False
        if matched:
            if not model_raw and t.get("model"):
                model_raw = str(t.get("model"))
            if cap_mw is None:
                try:
                    cap_val = float(t.get("capacity_mw", 0) or 0)
                except (TypeError, ValueError):
                    cap_val = 0.0
                if math.isfinite(cap_val) and cap_val > 0:
                    cap_mw = cap_val
            break

    return tmeta, cap_mw, model_raw, farm_mw


def render():
    from theme import inject_corporate_css as _icc_dash
    _icc_dash()
    st.markdown("""<style>
    div[data-testid="stMainBlockContainer"] { padding-top: 0.75rem !important; }
    div[data-testid="stVerticalBlock"] { gap: 0.5rem !important; }
    </style>""", unsafe_allow_html=True)
    render_page_header_with_plant("Türbin Performansı (Aylık)",
                       "Seçili türbinin aylık kartlar, KPI, kayıp ve güç eğrisi özeti", "📊")
    active_plant = (st.session_state.get("global_active_plant")
                    or st.session_state.get('selected_plant') or get_default_plant_id())
    use_density = bool(st.session_state.get("use_air_density_correction", True))

    df_daily = get_or_load_daily_summary(active_plant)
    if df_daily is None or df_daily.empty or "Date" not in df_daily.columns:
        st.info("Bu saha için günlük özet bulunamadı.")
        return
    df = df_daily.copy()
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce").dt.date
    df = df.dropna(subset=["Date"])
    if df.empty or "Turbine" not in df.columns:
        st.info("Seçili aralıkta veri yok.")
        return

    # Ay gezgini (widget yok: düz değişken + oklar, state tuzağı yok)
    months = sorted(pd.to_datetime(df["Date"]).dt.to_period("M").astype(str).unique().tolist())
    cur_m = st.session_state.get("dash_month")
    if cur_m not in months:
        cur_m = months[-1]
        st.session_state["dash_month"] = cur_m
    c_prev, c_cur, c_next = st.columns([1, 4, 1])
    with c_prev:
        if st.button("◀", key="dash_month_prev", width="stretch"):
            st.session_state["dash_month"] = months[max(0, months.index(cur_m) - 1)]
            st.rerun()
    with c_cur:
        st.subheader(cur_m)
    with c_next:
        if st.button("▶", key="dash_month_next", width="stretch"):
            st.session_state["dash_month"] = months[min(len(months) - 1, months.index(cur_m) + 1)]
            st.rerun()
    cur_m = st.session_state.get("dash_month", cur_m)
    df_m = df[pd.to_datetime(df["Date"]).dt.to_period("M").astype(str) == cur_m]
    if df_m.empty:
        st.info("Seçili ayda veri yok.")
        return

    turbs = sorted(df_m["Turbine"].dropna().astype(str).unique().tolist())
    turb = st.selectbox("Türbin:", turbs, key="dash_turb_monthly_sel")

    # Meta: kapasite + model + rakım (seri-no anahtarlı metadata destekli)
    try:
        meta_all = load_turbine_metadata()
    except Exception:
        meta_all = {}
    try:
        from config.data_paths import oku_ortak as _dp_ortak_d
        with open(str(_dp_ortak_d("plants.json")), "r", encoding="utf-8") as f:
            plist = json.load(f).get(active_plant, {}).get("turbines", [])
    except (OSError, ValueError):
        plist = []
    tmeta, cap_mw, model_raw, farm_mw = _resolve_monthly_turbine_meta(
        active_plant, turb, meta_all=meta_all, plant_turbines=plist
    )
    maker, model = parse_model(model_raw)
    _pc_map = st.session_state.get("pc_mapping", {})
    _pc_cur = st.session_state.get("pc_curves", {})
    _pc_name = (_pc_map or {}).get(turb)
    _pc_df = (_pc_cur or {}).get(_pc_name) if _pc_name else None
    _cut_in, _cut_out, _rated_kw = pc_cut_speeds(_pc_df)
    try:
        _alt = float(tmeta.get("altitude_m", 0) or 0) or None
    except (TypeError, ValueError):
        _alt = None
    try:
        _hub = float(tmeta.get("total_hub_altitude_m", 0) or 0) or None
    except (TypeError, ValueError):
        _hub = None

    # Aylık satır + günlük kırılım
    monthly = aggregate_monthly(df_m, turbine=turb, capacity_mw=cap_mw)
    if monthly.empty:
        st.info("Bu türbin için aylık kayıt oluşmadı.")
        return
    mrow = monthly.iloc[0].to_dict()
    days = daily_breakdown(df_m, turb)

    prod = float(mrow.get("Prod_MWh", 0.0) or 0.0)
    gross = float(mrow.get("Prod_Clip_MWh", 0.0) or 0.0) or prod
    theo_c = _col(monthly, "Theo_MWh", use_density)
    theo = float(mrow.get(theo_c, 0.0) or 0.0) if theo_c else 0.0

    def _m(base):
        c = _col(monthly, base, use_density)
        return float(mrow.get(c, 0.0) or 0.0) if c else 0.0

    # Down_Loss zaten Event_Down + Micro toplamıdır; Curtail_Loss zaten
    # Event_Curtail + Curtail_Derate toplamıdır (tekrar ekleme yok).
    down = _m("Down_Loss_MWh")
    curt = _m("Curtail_Loss_MWh")
    der = _m("Derate_Loss_MWh")
    under = _m("Underperf_MWh")
    over = _m("Overperf_MWh")
    run_h = float(mrow.get("Run_Hours", 0.0) or 0.0)
    down_h = float(mrow.get("Down_Hours", 0.0) or 0.0)
    cf = float(mrow.get("CF", 0.0) or 0.0)
    month_hours = pd.Period(cur_m, freq="M").days_in_month * 24.0
    # SSOT hibrit availability + CF (kpi_engine); düşerse aylık özet yedeği.
    # (SCADA sayacı yoksa event-log dalı çalışır; yine SSOT kuralıdır.)
    try:
        from services.kpi_engine import compute_turbine_kpis
        _df_ssot = df_m[df_m["Turbine"].astype(str) == str(turb)] if "Turbine" in df_m.columns else df_m
        _tk = compute_turbine_kpis(active_plant, _df_ssot, use_density=bool(use_density),
                                   strip_boundary_tails=False)
        _trow = _tk[_tk["Turbine"].astype(str) == str(turb)]
        if _trow.empty:
            raise ValueError("SSOT türbin satırı yok")
        avail = float(_trow.iloc[0].get("Availability_Pct", 0.0) or 0.0)
        cf = float(_trow.iloc[0].get("Capacity_Factor_Pct", cf) or 0.0)
    except Exception:
        avail = round(run_h / month_hours * 100.0, 1) if month_hours > 0 else 0.0
    cf_eff = cf_effective(gross, cap_mw, month_hours, down_h) if cap_mw else 0.0

    # Bilgi kartları
    st.markdown(f"## {active_plant} - {turb}")
    i1, i2, i3, i4 = st.columns(4)
    with i1:
        _logo = oem_logo_datauri(maker)
        _maker_esc = html.escape(str(maker), quote=True)
        # KABUL EDİLEN RİSK (SEC-004): src yalnızca [A-Za-z0-9+/=] base64
        # alfabesidir, alt kaçışlıdır; kural mekanik olarak işaretler.
        if _logo:
            st.markdown(f"<div class='metric-card blue'><div class='metric-label'>ÜRETİCİ</div>"
                        f"<div class='metric-value'><img src='{_logo}' alt='{_maker_esc}' "
                        f"style='height: 34px; max-width: 100%; object-fit: contain;' /></div></div>",
                        unsafe_allow_html=True)
        else:
            render_metric_card("Üretici", maker, "", "blue")
    with i2:
        render_metric_card("Model", model, "", "blue")
    with i3:
        render_metric_card("Nominal Güç", f"{cap_mw:.2f}" if cap_mw else "—", "MW", "blue")
    with i4:
        render_metric_card("Saha Kurulu Güç", f"{farm_mw:.1f}" if farm_mw else "—", "MW", "blue")

    j1, j2, j3, j4 = st.columns(4)
    with j1:
        render_metric_card("Cut-in", f"{_cut_in:.1f}" if _cut_in is not None else "—", "m/s", "blue")
    with j2:
        render_metric_card("Cut-out", f"{_cut_out:.1f}" if _cut_out is not None else "—", "m/s", "blue")
    with j3:
        render_metric_card("Rakım", f"{_alt:.0f}" if _alt else "—", "m", "blue")
    with j4:
        render_metric_card("Hub Yüksekliği", f"{_hub:.0f}" if _hub else "—", "m", "blue")

    # KPI kartları
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_metric_card("Üretim (Net)", f"{prod:,.1f}", "MWh", "green")
    with k2:
        render_metric_card("Beklenen", f"{theo:,.1f}", "MWh", "purple")
    with k3:
        render_metric_card("Kayıp", f"{down + curt + der + under:,.1f}", "MWh", "red")
    with k4:
        render_metric_card("Brüt Üretim", f"{gross:,.1f}", "MWh", "blue")
    g1, g2, g3, g4 = st.columns(4)
    for _col_i, _title, _val in (
        (g1, "Capacity Factor", cf), (g2, "CF Effective", cf_eff),
        (g3, "Availability", avail),
        (g4, "Run", round(run_h / month_hours * 100.0, 2) if month_hours > 0 else 0.0),
    ):
        with _col_i:
            _fig = go.Figure(go.Indicator(mode="gauge+number", value=float(_val),
                                          number={"suffix": " %"}, title={"text": _title},
                                          gauge={"axis": {"range": [0, 100]}}))
            _fig.update_layout(height=200, margin=dict(l=10, r=10, t=30, b=10))
            st.plotly_chart(_fig, width="stretch")

    # Kayıp pastası
    st.markdown("### Kayıplar")
    _pie_vals = [("Arıza", down), ("Kısıntı", curt), ("Derate", der), ("Performans", under)]
    _pie_vals = [(a, b) for a, b in _pie_vals if b > 0.05]
    if _pie_vals:
        _figp = go.Figure(go.Pie(labels=[a for a, _ in _pie_vals],
                                 values=[b for _, b in _pie_vals], hole=0.35))
        _figp.update_layout(height=300, margin=dict(l=10, r=10, t=30, b=10),
                            title=f"Toplam: {sum(b for _, b in _pie_vals):,.1f} MWh")
        st.plotly_chart(_figp, width="stretch")

    # Günlük yığılmış barlar
    st.markdown("### Günlük Üretim ve Kayıp")
    if not days.empty:
        _x = pd.to_datetime(days["Date"]).dt.strftime("%d.%m")
        _figb = go.Figure()
        _figb.add_bar(x=_x, y=days.get("Prod_MWh"), name="Üretim")
        for _c, _n in (("Down_Loss_MWh", "Arıza"), ("Underperf_MWh", "Performans"),
                       ("Curtail_Loss_MWh", "Kısıntı")):
            if _c in days.columns:
                _figb.add_bar(x=_x, y=days[_c], name=_n)
        _figb.update_layout(barmode="stack", height=300,
                            margin=dict(l=10, r=10, t=30, b=10))
        st.plotly_chart(_figb, width="stretch")
        st.dataframe(days, width="stretch", hide_index=True)
        _dk = daily_kpis(days, cap_mw)
        _x2 = pd.to_datetime(_dk["Date"]).dt.strftime("%d.%m")
        _fa, _fb = st.columns(2)
        with _fa:
            _ffa = go.Figure()
            _ffa.add_bar(x=_x2, y=_dk["Availability"], name="%")
            _ffa.update_layout(height=260, title="Günlük Availability",
                               margin=dict(l=10, r=10, t=30, b=10))
            st.plotly_chart(_ffa, width="stretch")
        with _fb:
            if cap_mw:
                _ffb = go.Figure()
                _ffb.add_bar(x=_x2, y=_dk["CF"], name="CF %")
                if "Loss_CF" in _dk.columns:
                    _ffb.add_bar(x=_x2, y=_dk["Loss_CF"], name="Kayıp CF %")
                _ffb.update_layout(barmode="stack", height=260, title="Günlük CF ve Kayıp",
                                   margin=dict(l=10, r=10, t=30, b=10))
                st.plotly_chart(_ffb, width="stretch")

    # SCADA ay dilimi (gül/yön/pitch/sıcaklık panellerinin ortak girdisi)
    st.markdown("### Power Curve")
    _s = pd.DataFrame()
    _w = _p = _dcol = _pitchcol = _tcol2 = None
    try:
        _sc = st.session_state.get("df_scada")
        if _sc is not None and not _sc.empty and "Turbine" in _sc.columns:
            from data_processor import resolve_scada_schema
            _sch = resolve_scada_schema(_sc)
            _w, _p = _sch.wind_col, _sch.power_col
            _tcol = _sch.time_col or "PCTimeStamp"
            if _w and _p and _tcol in _sc.columns:
                _s = _sc[_sc["Turbine"].astype(str) == str(turb)].copy()
                _s[_tcol] = pd.to_datetime(_s[_tcol], errors="coerce")
                _s = _s[_s[_tcol].dt.to_period("M").astype(str) == cur_m]
                _dcols = [c for c in _sc.columns if any(k in str(c).lower() for k in
                          ["winddir", "wind_dir", "direction", "vane", "nacelle"])]
                _dcol = _dcols[0] if _dcols else None
                _pcols = [c for c in _sc.columns if "pitch" in str(c).lower()
                          and not any(x in str(c).lower() for x in ["setpoint", "limit", "target", "demand"])]
                _pitchcol = _pcols[0] if _pcols else None
                _tcols = [c for c in _sc.columns if any(k in str(c).lower() for k in
                          ["ambient temp", "sicaklik", "temperature"])
                          and not any(x in str(c).lower() for x in ["phase", "bearing", "gear", "gen"])]
                _tcol2 = _tcols[0] if _tcols else None
    except Exception as ex_slice:
        st.caption(f"SCADA dilimi hazırlanamadı: {ex_slice}")
        _s = pd.DataFrame()
    try:
        if not _s.empty and _w and _p and _pc_df is not None and not _pc_df.empty:
            _s = _s[[_w, _p] + ([_dcol] if _dcol else []) + ([_pitchcol] if _pitchcol else []) + ([_tcol2] if _tcol2 else [])].dropna(subset=[_w, _p])
            if len(_s) > 2000:
                _s = _s.iloc[:: max(1, len(_s) // 2000)]
            _cw = _pc_df[_pc_df.columns[0]].to_numpy(dtype=float)
            _cp = _pc_df[_pc_df.columns[1]].to_numpy(dtype=float)
            _bc, _bm, _bn = binned_median(_s[_w], _s[_p])
            _figc = make_subplots(specs=[[{"secondary_y": True}]])
            _figc.add_trace(go.Scattergl(x=_s[_w], y=_s[_p], mode="markers",
                              marker=dict(size=3, opacity=0.4), name="SCADA"))
            _figc.add_scatter(x=_cw, y=_cp, mode="lines", name=f"Eğri {_pc_name}")
            _figc.add_scatter(x=_bc, y=_bm, mode="lines", name="Medyan PC",
                              line=dict(dash="dash"))
            _figc.add_bar(x=_bc, y=_bn, name="Örnek", secondary_y=True,
                          opacity=0.3)
            _figc.update_layout(height=380, margin=dict(l=10, r=10, t=30, b=10),
                                xaxis_title="m/s", yaxis_title="kW")
            st.plotly_chart(_figc, width="stretch")
        else:
            st.caption("Eğri veya SCADA dilimi yok.")
    except Exception as ex_pc:
        st.caption(f"Power curve çizilemedi: {ex_pc}")
    # Rüzgar/sıcaklık kartları + güller + yön + pitch (Faz B, SCADA dilimli)
    try:
        if not _s.empty and _w:
            _wnum = pd.to_numeric(_s[_w], errors="coerce")
            _wmean = float(_wnum.mean())
            _wmax = float(_wnum.max())
            _tmean = None
            if _tcol2 and _tcol2 in _s.columns:
                _tmean = float(pd.to_numeric(_s[_tcol2], errors="coerce").mean())
            w1, w2, w3, w4 = st.columns(4)
            with w1:
                render_metric_card("Rüzgar Ort", f"{_wmean:.1f}", "m/s", "blue")
            with w2:
                render_metric_card("Maks Rüzgar", f"{_wmax:.1f}", "m/s", "blue")
            with w3:
                render_metric_card("Sıcaklık Ort",
                                   f"{_tmean:.1f}" if _tmean is not None and _tmean == _tmean else "—",
                                   "°C", "blue")
            with w4:
                _rho = None
                if _tmean is not None and _tmean == _tmean:
                    try:
                        from calculators.atmospheric import calculate_air_density
                        _rho = float(calculate_air_density(
                            _tmean, hub_altitude_m=float(_alt or _hub or 500.0)))
                    except (TypeError, ValueError):
                        _rho = None
                render_metric_card("Hava Yoğunluğu", f"{_rho:.3f}" if _rho else "—", "kg/m³", "blue")

        if (not _s.empty and _w and _p and _dcol and _dcol in _s.columns
                and _pc_df is not None and not _pc_df.empty):
            _warr = pd.to_numeric(_s[_w], errors="coerce")
            _parr = pd.to_numeric(_s[_p], errors="coerce")
            _darr = pd.to_numeric(_s[_dcol], errors="coerce")
            _cw2 = _pc_df[_pc_df.columns[0]].to_numpy(dtype=float)
            _cp2 = _pc_df[_pc_df.columns[1]].to_numpy(dtype=float)
            _exp = pd.Series(expected_power(_warr.to_numpy(dtype=float), _cw2, _cp2),
                             index=_s.index)
            _loss = (_exp - _parr.fillna(0.0)).clip(lower=0.0)
            _sec = sector_summary(_warr, _darr, _parr, loss=_loss)
            if not _sec.empty:
                st.markdown("### Yön Gülleri")
                _r1c1, _r1c2 = st.columns(2)
                with _r1c1:
                    _f1 = go.Figure(go.Barpolar(r=_sec["energy_mwh"], theta=_sec["angle_deg"],
                                                name="Enerji (MWh)"))
                    _f1.update_layout(height=300, margin=dict(l=10, r=10, t=30, b=10),
                                      title="Energy Rose")
                    st.plotly_chart(_f1, width="stretch")
                with _r1c2:
                    _f2 = go.Figure(go.Barpolar(r=_sec["loss_mwh"], theta=_sec["angle_deg"],
                                                name="Kayıp (MWh)"))
                    _f2.update_layout(height=300, margin=dict(l=10, r=10, t=30, b=10),
                                      title="Production Loss Rose")
                    st.plotly_chart(_f2, width="stretch")
                _r2c1, _r2c2 = st.columns(2)
                with _r2c1:
                    _f3 = go.Figure(go.Barpolar(r=_sec["hours"], theta=_sec["angle_deg"],
                                                name="Saat"))
                    _f3.update_layout(height=300, margin=dict(l=10, r=10, t=30, b=10),
                                      title="Wind Rose (saat)")
                    st.plotly_chart(_f3, width="stretch")
                with _r2c2:
                    _f4 = go.Figure(go.Barpolar(r=_sec["mean_wind"], theta=_sec["angle_deg"],
                                                name="m/s"))
                    _f4.update_layout(height=300, margin=dict(l=10, r=10, t=30, b=10),
                                      title="Wind Speed by Sector")
                    st.plotly_chart(_f4, width="stretch")

                st.markdown("### Yöne Göre Güç ve Performans")
                _ratio = performance_ratio(_parr.to_numpy(dtype=float),
                                           _exp.to_numpy(dtype=float))
                _d1c1, _d1c2 = st.columns(2)
                with _d1c1:
                    _fd1 = go.Figure()
                    _fd1.add_trace(go.Scattergl(x=_darr, y=_parr, mode="markers",
                                     marker=dict(size=3, opacity=0.4), name="kW"))
                    _fd1.update_layout(height=280, title="Power by Wind Direction",
                                       xaxis_title="°", yaxis_title="kW")
                    st.plotly_chart(_fd1, width="stretch")
                with _d1c2:
                    _mask = pd.notna(_ratio)
                    _fd2 = go.Figure()
                    _fd2.add_trace(go.Scattergl(x=_darr[_mask], y=_ratio[_mask], mode="markers",
                                     marker=dict(size=3, opacity=0.4), name="%"))
                    _fd2.update_layout(height=280, title="Performance Score by Direction",
                                       xaxis_title="°", yaxis_title="%")
                    st.plotly_chart(_fd2, width="stretch")
                _d2c1, _d2c2 = st.columns(2)
                with _d2c1:
                    _f5 = go.Figure(go.Barpolar(r=_sec["max_power_kw"],
                                                theta=_sec["angle_deg"], name="kW"))
                    _f5.update_layout(height=300, title="Sectorwise Max Power")
                    st.plotly_chart(_f5, width="stretch")
                with _d2c2:
                    _tmp = pd.DataFrame({"sec": sector_index(_darr[_mask].to_numpy()),
                                         "r": _ratio[_mask]}).dropna()
                    if not _tmp.empty:
                        _maxr = _tmp.groupby("sec")["r"].max()
                        _f6 = go.Figure(go.Barpolar(
                            r=[float(_maxr.get(i, 0.0)) for i in range(16)],
                            theta=[i * 22.5 for i in range(16)], name="%"))
                        _f6.update_layout(height=300, title="Sectorwise Max Performance")
                        st.plotly_chart(_f6, width="stretch")

        if not _s.empty and _pitchcol and _pitchcol in _s.columns and _w:
            st.markdown("### Pitch Analizi")
            _pp = _s[[_w, _p, _pitchcol]].copy()
            if len(_pp) > 1500:
                _pp = _pp.iloc[:: max(1, len(_pp) // 1500)]
            _pc1, _pc2 = st.columns(2)
            with _pc1:
                _fp1 = go.Figure()
                _fp1.add_trace(go.Scattergl(x=_pp[_w], y=_pp[_pitchcol], mode="markers",
                                 marker=dict(size=3, opacity=0.4), name="°"))
                _fp1.update_layout(height=280, title="Pitch vs Wind Speed",
                                   xaxis_title="m/s", yaxis_title="°")
                st.plotly_chart(_fp1, width="stretch")
            with _pc2:
                _fp2 = go.Figure()
                _fp2.add_scatter(x=_pp[_p], y=_pp[_pitchcol], mode="markers",
                                 marker=dict(size=3, opacity=0.4), name="°")
                _fp2.update_layout(height=280, title="Pitch vs Power",
                                   xaxis_title="kW", yaxis_title="°")
                st.plotly_chart(_fp2, width="stretch")
    except Exception as ex_b:
        st.caption(f"Yön/pitch panelleri çizilemedi: {ex_b}")
    st.caption("Kaynak: günlük özet toplamlarıdır (aylık toplam = günlük toplam).")
