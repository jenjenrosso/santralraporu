"""
Anemometre & FT Sensör Hız Sapması (ΔV) Filo Histogram Izgarası
ve Power-Curve Tarzı Üretim Doğrulamalı Rüzgar Eğrisi Pop-up'ı.
-----------------------------------------------------------------
1. Sunucu tarafında vektörel np.histogram hesaplayıp tarayıcıya türbin başına
   yalnızca ~40 bin değeri gönderir (4 GB RAM dostu).
2. Aktif üretim verisini (`power_col`) türbinin resmi güç eğrisiyle tersine
   çevirerek (`v_güç = P_eğri⁻¹(P_fiili)`) her türbinin filo ortalamasından
   sapmasının "Gerçek Fiziksel Rüzgar" mı yoksa "Anemometre Sensör Hatası" mı
   olduğunu otomatik ayırt eder.
3. Yöneticinin istediği Power Curve tarzı 45° (y = x) Filo Rüzgar Eğrisi ve
   Üretim Doğrulama grafiğini açılır pop-up (`@st.dialog`) içinde sunar.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from theme import render_section_header


_BIN_EDGES = np.arange(-10.0, 10.5, 0.5)
_BIN_CENTERS = (_BIN_EDGES[:-1] + _BIN_EDGES[1:]) / 2.0
_BIN_WIDTH = 0.5


def _natural_turbine_key(name: str) -> tuple:
    digits = "".join(ch for ch in str(name) if ch.isdigit())
    return (int(digits) if digits else 10**9, str(name))


def _get_farm_median_wind(df_scada: pd.DataFrame, time_col: str, ws_col: str) -> pd.Series:
    """Reuses the single-slot farm median wind cache shared with tab_anemometer."""
    fmw_key = (
        int(len(df_scada)),
        str(time_col),
        str(ws_col),
        str(df_scada[time_col].iloc[0]) if not df_scada.empty else "",
        str(df_scada[time_col].iloc[-1]) if not df_scada.empty else "",
    )
    cached = st.session_state.get("_farm_median_wind_cache")
    if cached is not None and cached[0] == fmw_key:
        return cached[1]
    farm_median = df_scada.groupby(time_col)[ws_col].median().rename("Farm_Median_Wind")
    st.session_state["_farm_median_wind_cache"] = (fmw_key, farm_median)
    return farm_median


def _build_inverse_pc(df_curve: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, float] | None:
    """Güç eğrisinin monoton yükselen (3 m/s → nominal plato öncesi) ters interpolasyon tablolarını döner."""
    if df_curve is None or df_curve.empty or len(df_curve.columns) < 2:
        return None
    w = pd.to_numeric(df_curve[df_curve.columns[0]], errors="coerce").to_numpy(dtype=float)
    p = pd.to_numeric(df_curve[df_curve.columns[1]], errors="coerce").to_numpy(dtype=float)
    valid = np.isfinite(w) & np.isfinite(p) & (w >= 2.5)
    w, p = w[valid], p[valid]
    if len(w) < 3:
        return None
    order = np.argsort(w)
    w, p = w[order], p[order]
    rated_kw = float(np.max(p))
    if rated_kw <= 0:
        return None

    # Monoton artan bölgeyi al (nominal gücün %97'sine kadar)
    mono_w = [w[0]]
    mono_p = [p[0]]
    for wi, pi in zip(w[1:], p[1:]):
        if pi > mono_p[-1] + 1.0:
            mono_w.append(wi)
            mono_p.append(pi)
        if pi >= rated_kw * 0.98:
            break
    if len(mono_p) < 3:
        return None
    return np.asarray(mono_p, dtype=float), np.asarray(mono_w, dtype=float), rated_kw


def _classify_sensor_vs_physical(mean_delta: float, sensor_err: float | None) -> tuple[str, str, str]:
    """
    Üretim doğrulamasıyla fiziksel rüzgar vs sensör hatası teşhisi döner.
    Returns: (etiket, renk_hex, arkaplan_hex)
    """
    if sensor_err is None or not np.isfinite(sensor_err):
        return "ℹ️ Güç Doğrulaması Yok", "#475569", "#f8fafc"

    abs_farm = abs(mean_delta)
    if sensor_err >= 0.65:
        return f"🔴 Sensör Yüksek Ölçüyor ({sensor_err:+.2f} m/s)", "#dc2626", "#fef2f2"
    if sensor_err <= -0.65:
        return f"🟠 Sensör Düşük Ölçüyor ({sensor_err:+.2f} m/s)", "#d97706", "#fffbeb"
    if abs_farm >= 0.60:
        yon_txt = "Yüksek" if mean_delta > 0 else "Düşük"
        return f"✅ Gerçek Fiziksel {yon_txt} Rüzgar ({sensor_err:+.2f} m/s)", "#059669", "#ecfdf5"
    return f"✅ Sensör & Üretim Uyumlu ({sensor_err:+.2f} m/s)", "#059669", "#ecfdf5"


def compute_wind_delta_histograms(
    df_scada: pd.DataFrame,
    time_col: str,
    ws_col: str,
    dir_col: str | None,
    dir_range: tuple[int, int],
    invert_dir: bool,
    delta_threshold: float,
    power_col: str | None = None,
    pc_mapping: dict | None = None,
    pc_curves: dict | None = None,
) -> dict[str, dict]:
    """
    Sunucu tarafında vektörel olarak:
    - ΔV histogramları
    - 0.5 m/s binned Filo Rüzgar vs Türbin Rüzgarı eğrileri (Power Curve tarzı)
    - Üretimden geri hesaplanan eşdeğer rüzgar (v_güç) ve sensör/fiziksel teşhisi
    hesaplar ve tek-slot session önbelleğinde tutar.
    """
    has_pow = bool(power_col and power_col in df_scada.columns)
    cache_key = (
        int(len(df_scada)),
        str(df_scada[time_col].iloc[0]) if not df_scada.empty else "",
        str(df_scada[time_col].iloc[-1]) if not df_scada.empty else "",
        str(ws_col),
        str(power_col or ""),
        str(dir_col or ""),
        tuple(dir_range),
        bool(invert_dir),
        float(delta_threshold),
        len(pc_mapping or {}),
    )
    cached = st.session_state.get("_anem_hist_grid_cache")
    if cached is not None and cached[0] == cache_key:
        return cached[1]

    farm_median = _get_farm_median_wind(df_scada, time_col, ws_col)

    cols_needed = ["Turbine", time_col, ws_col]
    if has_pow and power_col not in cols_needed:
        cols_needed.append(power_col)
    use_dir = bool(dir_col and dir_col in df_scada.columns and dir_range != (0, 360))
    if use_dir and dir_col not in cols_needed:
        cols_needed.append(dir_col)

    df_work = df_scada[cols_needed].dropna(subset=["Turbine", ws_col])
    if use_dir:
        d_vals = pd.to_numeric(df_work[dir_col], errors="coerce")
        if invert_dir:
            df_work = df_work[(d_vals < dir_range[0]) | (d_vals > dir_range[1])]
        else:
            df_work = df_work[(d_vals >= dir_range[0]) & (d_vals <= dir_range[1])]

    if df_work.empty:
        st.session_state["_anem_hist_grid_cache"] = (cache_key, {})
        return {}

    med_mapped = pd.to_numeric(df_work[time_col].map(farm_median), errors="coerce").to_numpy(dtype=float)
    ws_arr = pd.to_numeric(df_work[ws_col], errors="coerce").to_numpy(dtype=float)
    delta_arr = ws_arr - med_mapped
    valid_mask = np.isfinite(delta_arr) & np.isfinite(med_mapped) & np.isfinite(ws_arr)

    if not valid_mask.any():
        st.session_state["_anem_hist_grid_cache"] = (cache_key, {})
        return {}

    tmp_dict = {
        "Turbine": df_work["Turbine"].to_numpy()[valid_mask],
        "Farm_W": med_mapped[valid_mask],
        "Turb_W": ws_arr[valid_mask],
        "Delta": delta_arr[valid_mask],
    }
    if has_pow:
        tmp_dict["Power_kW"] = pd.to_numeric(df_work[power_col], errors="coerce").to_numpy(dtype=float)[valid_mask]

    df_tmp = pd.DataFrame(tmp_dict)

    # Ters güç eğrisi önbelleği (PC kodu başına 1 kez)
    inv_pc_cache: dict[str, tuple[np.ndarray, np.ndarray, float] | None] = {}
    if pc_curves:
        for pc_code, df_c in pc_curves.items():
            inv_pc_cache[str(pc_code)] = _build_inverse_pc(df_c)

    results: dict[str, dict] = {}
    for t_name, grp in df_tmp.groupby("Turbine", sort=False):
        t_str = str(t_name)
        vals = grp["Delta"].to_numpy(dtype=float)
        fw = grp["Farm_W"].to_numpy(dtype=float)
        tw = grp["Turb_W"].to_numpy(dtype=float)
        n_total = int(len(vals))
        if n_total == 0:
            continue

        counts, _ = np.histogram(vals, bins=_BIN_EDGES)
        high_cnt = int(np.sum(vals >= delta_threshold))
        low_cnt = int(np.sum(vals <= -delta_threshold))
        exceed_pct = ((high_cnt + low_cnt) / n_total) * 100.0
        mean_delta = float(np.mean(vals))

        # 0.5 m/s Binned Rüzgar Eğrisi (Power Curve tarzı: X = Filo Medyan, Y = Türbin Ölçülen)
        fw_bin = np.round(fw * 2.0) / 2.0
        in_rng = (fw_bin >= 2.0) & (fw_bin <= 22.0)
        bin_x: list[float] = []
        bin_y_meas: list[float] = []
        bin_y_pow: list[float | None] = []
        sensor_err: float | None = None
        n_pow_valid = 0

        # Üretimden geri hesaplanan eşdeğer rüzgar (v_güç)
        v_equiv_arr = np.full(n_total, np.nan, dtype=float)
        if has_pow and pc_mapping and inv_pc_cache:
            pc_code = str(pc_mapping.get(t_str, ""))
            inv_tup = inv_pc_cache.get(pc_code)
            if inv_tup is not None:
                mono_p, mono_w, rated_kw = inv_tup
                pw = grp["Power_kW"].to_numpy(dtype=float)
                # Doğrusal güç bölgesi: >50 kW ve nominalin %92'sinin altı (plato hariç)
                lin_mask = np.isfinite(pw) & (pw >= 50.0) & (pw <= rated_kw * 0.92) & (tw >= 3.0) & (tw <= 14.0)
                if int(np.sum(lin_mask)) >= 20:
                    v_eq = np.interp(pw[lin_mask], mono_p, mono_w)
                    v_equiv_arr[lin_mask] = v_eq
                    n_pow_valid = int(np.sum(lin_mask))
                    sensor_err = float(np.median(tw[lin_mask] - v_eq))

        if in_rng.any():
            b_df = pd.DataFrame({
                "fw_bin": fw_bin[in_rng],
                "tw": tw[in_rng],
                "veq": v_equiv_arr[in_rng],
            })
            b_grp = b_df.groupby("fw_bin", sort=True).agg(
                cnt=("tw", "size"),
                tw_mean=("tw", "mean"),
                veq_mean=("veq", "mean"),
                veq_cnt=("veq", lambda s: int(s.notna().sum())),
            ).reset_index()
            b_grp = b_grp[b_grp["cnt"] >= 8]
            bin_x = b_grp["fw_bin"].round(2).tolist()
            bin_y_meas = b_grp["tw_mean"].round(2).tolist()
            bin_y_pow = [
                round(float(vm), 2) if (vc >= 5 and np.isfinite(vm)) else None
                for vm, vc in zip(b_grp["veq_mean"], b_grp["veq_cnt"])
            ]

        diag_label, diag_col, diag_bg = _classify_sensor_vs_physical(mean_delta, sensor_err)

        results[t_str] = {
            "counts": counts.tolist(),
            "n_total": n_total,
            "mean_delta": mean_delta,
            "median_delta": float(np.median(vals)),
            "std_delta": float(np.std(vals)),
            "high_cnt": high_cnt,
            "low_cnt": low_cnt,
            "exceed_pct": float(exceed_pct),
            "sensor_err": sensor_err,
            "n_pow_valid": n_pow_valid,
            "diag_label": diag_label,
            "diag_col": diag_col,
            "diag_bg": diag_bg,
            "bin_x": bin_x,
            "bin_y_meas": bin_y_meas,
            "bin_y_pow": bin_y_pow,
        }

    st.session_state["_anem_hist_grid_cache"] = (cache_key, results)
    return results


@st.dialog("📈 Filo Rüzgar Eğrisi & Üretim Doğrulama (Power Curve Tarzı)", width="large")
def _show_fleet_wind_curve_popup(
    hist_map: dict[str, dict],
    ordered_turbines: list[str],
    pc_mapping: dict,
    delta_threshold: float,
) -> None:
    st.markdown(
        "<div style='background:#f8fafc; border-left:4px solid #007BC0; padding:10px 14px; border-radius:6px; font-size:13px; color:#1e293b; margin-bottom:12px;'>"
        "<b>Nasıl Okunur?</b> Tıpkı Power Curve gibi <b>0.5 m/s rüzgar dilimlerinde</b> çizilir. "
        "<b>Kırmızı kesikli 45° çizgi (y = x)</b> filo medyanına tam uyumu gösterir. "
        "Bir türbinin çizgisi 45° üstünde/altındaysa, alttaki <b>Üretimden Eşdeğer Rüzgar (mavi)</b> eğrisine bakılır: "
        "<b>Turuncu ve Mavi çizgi üst üsteyse rüzgar farkı fizikseldir (sensör sağlıklı)</b>; birbirinden ayrılıyorsa <b>anemometre kalibrasyon hatası</b> vardır."
        "</div>",
        unsafe_allow_html=True,
    )

    # 1. Filo Geneli 45° Rüzgar Eğrisi (Tüm türbinler tek grafikte)
    fig_all = go.Figure()
    max_x = 18.0
    for t_name in ordered_turbines:
        info = hist_map[t_name]
        bx = info.get("bin_x") or []
        by = info.get("bin_y_meas") or []
        if not bx:
            continue
        max_x = max(max_x, max(bx), max(by))
        s_err = info.get("sensor_err")
        is_bad = (s_err is not None and abs(s_err) >= 0.65)
        fig_all.add_trace(go.Scatter(
            x=bx,
            y=by,
            mode="lines",
            name=f"{t_name} ({info['mean_delta']:+.2f})",
            line=dict(width=2.6 if is_bad else 1.5),
            opacity=0.95 if is_bad else 0.65,
            hovertemplate=(
                f"<b>{t_name}</b> ({info['diag_label']})<br>"
                "Filo Medyan: %{x:.1f} m/s<br>"
                "Türbin Ölçülen: <b>%{y:.2f} m/s</b><extra></extra>"
            ),
        ))

    fig_all.add_trace(go.Scatter(
        x=[2.0, max_x],
        y=[2.0, max_x],
        mode="lines",
        name="İdeal 45° (y = x)",
        line=dict(color="#dc2626", width=2.5, dash="dash"),
    ))
    fig_all.update_layout(
        title="<b>Filo Geneli Rüzgar Hızı Eğrisi (Filo Medyanı vs Türbin Anemometresi — 0.5 m/s Bin)</b>",
        xaxis_title="Filo Medyan Rüzgar Hızı (m/s)",
        yaxis_title="Türbin Ölçülen Rüzgar Hızı (m/s)",
        height=400,
        margin=dict(l=45, r=20, t=45, b=40),
        legend=dict(font=dict(size=10)),
        plot_bgcolor="#ffffff",
    )
    st.plotly_chart(fig_all, width="stretch")

    # 2. Tekil Türbin Üretim Doğrulama Eğrisi (Turuncu: Ölçülen vs Mavi: Üretimden Eşdeğer)
    st.markdown("#### 🔎 Türbin Bazlı Üretim Doğrulama (Ölçülen Rüzgar vs Üretimden Geri Hesaplanan Rüzgar)")
    # Sensör hatası en yüksek olanı varsayılan seç
    def _sort_err(t: str) -> float:
        se = hist_map[t].get("sensor_err")
        return abs(se) if se is not None else abs(hist_map[t]["mean_delta"])

    default_t = max(ordered_turbines, key=_sort_err)
    sel_t = st.selectbox(
        "Üretimle çapraz doğrulamak istediğiniz türbini seçin:",
        options=ordered_turbines,
        index=ordered_turbines.index(default_t),
        format_func=lambda t: f"{t} — ΔV̄ Filo: {hist_map[t]['mean_delta']:+.2f} m/s | {hist_map[t]['diag_label']}",
        key="anem_popup_single_turb",
    )
    info_t = hist_map[sel_t]
    bx = info_t.get("bin_x") or []
    by_m = info_t.get("bin_y_meas") or []
    by_p = info_t.get("bin_y_pow") or []

    fig_t = go.Figure()
    lim_max = max([16.0] + bx + by_m)
    fig_t.add_trace(go.Scatter(
        x=[2.0, lim_max], y=[2.0, lim_max],
        mode="lines", name="İdeal 45° (Filo Medyanı, y = x)",
        line=dict(color="#dc2626", width=2, dash="dash"),
    ))
    fig_t.add_trace(go.Scatter(
        x=bx, y=by_m,
        mode="lines+markers", name=f"{sel_t} Ölçülen Rüzgar (Anemometre)",
        line=dict(color="#F47B20", width=3), marker=dict(size=5),
        hovertemplate="Filo Medyan: %{x:.1f} m/s<br>Ölçülen: <b>%{y:.2f} m/s</b><extra></extra>",
    ))
    valid_p_pts = [(x, y) for x, y in zip(bx, by_p) if y is not None]
    if valid_p_pts:
        px_v, py_v = zip(*valid_p_pts)
        fig_t.add_trace(go.Scatter(
            x=list(px_v), y=list(py_v),
            mode="lines+markers", name=f"{sel_t} Üretimden Eşdeğer Rüzgar (P⁻¹)",
            line=dict(color="#007BC0", width=3), marker=dict(size=5, symbol="diamond"),
            hovertemplate="Filo Medyan: %{x:.1f} m/s<br>Üretimden Rüzgar: <b>%{y:.2f} m/s</b><extra></extra>",
        ))
    fig_t.update_layout(
        title=f"<b>{sel_t} ({pc_mapping.get(sel_t, '')}) — {info_t['diag_label']}</b>",
        xaxis_title="Filo Medyan Rüzgar Hızı (m/s)",
        yaxis_title="Rüzgar Hızı (m/s)",
        height=350,
        margin=dict(l=45, r=20, t=45, b=40),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1.0),
        plot_bgcolor="#ffffff",
    )
    st.plotly_chart(fig_t, width="stretch")

    # 3. Özet Teşhis Tablosu
    st.markdown("#### 📋 Filo Anemometre vs Üretim Doğrulama Tablosu")
    rows = []
    for t_name in ordered_turbines:
        inf = hist_map[t_name]
        rows.append({
            "Türbin": t_name,
            "Güç Eğrisi": pc_mapping.get(t_name, "-"),
            "Filo Farkı ΔV̄ (m/s)": round(inf["mean_delta"], 2),
            "Sensör Hatası v_ölç−v_güç (m/s)": round(inf["sensor_err"], 2) if inf["sensor_err"] is not None else None,
            "Eşik Aşımı (%)": round(inf["exceed_pct"], 1),
            "Üretim Doğrulama Teşhisi": inf["diag_label"],
        })
    df_diag = pd.DataFrame(rows)
    st.dataframe(df_diag, width="stretch", hide_index=True)


def render_anemometer_hist_grid(
    df_scada: pd.DataFrame,
    time_col: str,
    ws_col: str,
    dir_col: str | None,
    power_col: str | None = None,
) -> None:
    """Renders fleet-wide wind speed deviation (ΔV) histogram small multiples grid with power validation."""
    top_l, top_r = st.columns([7.2, 2.8])
    with top_l:
        st.markdown("""
        <div style='background: #f8fafc; border-left: 4px solid #0d9488; padding: 11px 16px; border-radius: 6px; margin-bottom: 10px; font-size: 13px; color: #1e293b;'>
            📊 <strong>Filo Hız Sapması (ΔV) Histogram Izgarası & Üretim Doğrulama:</strong>
            Her türbinin <code>Türbin Hızı − Santral Medyanı</code> dağılımı aktif üretimle (<code>v_güç = P_eğri⁻¹(P)</code>) çapraz doğrulanır;
            böylece <b>gerçek fiziksel rüzgar farkı</b> ile <b>anemometre sensör hatası</b> otomatik ayrıştırılır.
        </div>
        """, unsafe_allow_html=True)

    # Üst filtre şeridi
    c1, c2, c3, c4 = st.columns([1.2, 1.5, 1.3, 0.8])
    with c1:
        delta_threshold = st.slider(
            "⚡ Sapma Eşik (|ΔV| m/s):",
            min_value=2.0, max_value=8.0, value=4.0, step=0.5,
            key="anem_grid_delta_thr",
            help="Kırmızı (+eşik) ve turuncu (-eşik) referans çizgileri ile eşik aşım yüzdesini belirler."
        )
    with c2:
        dir_range = st.slider(
            "🧭 Rüzgar Yönü / Sektörü (°):",
            min_value=0, max_value=360, value=(0, 360), step=5,
            key="anem_grid_dir_range",
        )
        invert_dir = st.toggle(
            "🔄 Seçili Yön Haricini Göster",
            value=False,
            key="anem_grid_invert_dir",
        )
    with c3:
        sort_mode = st.selectbox(
            "🔢 Sıralama Ölçütü:",
            [
                "Türbin Koduna Göre",
                "En Yüksek Sensör Hatası (|v_ölç − v_güç|)",
                "En Yüksek Eşik Aşımı (%)",
                "En Yüksek |ΔV̄| Sapması",
            ],
            index=0,
            key="anem_grid_sort",
        )
    with c4:
        cols_choice = st.selectbox(
            "📐 Sütun Sayısı:",
            [3, 2, 4],
            index=0,
            key="anem_grid_cols",
        )

    pc_mapping = st.session_state.get("pc_mapping", {})
    pc_curves = st.session_state.get("pc_curves", {})
    if not pc_curves:
        try:
            from services.plant_data_service import get_power_curve_metadata
            _m_all, _c_all, _ = get_power_curve_metadata()
            _ap = st.session_state.get("selected_plant", "")
            pc_mapping = pc_mapping or _m_all.get(_ap, {})
            pc_curves = _c_all or {}
        except Exception:
            pass

    hist_map = compute_wind_delta_histograms(
        df_scada=df_scada,
        time_col=time_col,
        ws_col=ws_col,
        dir_col=dir_col,
        dir_range=dir_range,
        invert_dir=invert_dir,
        delta_threshold=delta_threshold,
        power_col=power_col,
        pc_mapping=pc_mapping,
        pc_curves=pc_curves,
    )

    if not hist_map:
        st.warning("Seçilen filtrelerde hız sapması (ΔV) hesaplanabilecek SCADA verisi bulunamadı.")
        return

    all_turbines = sorted(hist_map.keys(), key=_natural_turbine_key)
    _active_p = st.session_state.get("selected_plant", "default")
    sel_key = f"anem_grid_turb_selector_{_active_p}"
    if st.session_state.pop("_pending_reset_anem_grid", False):
        st.session_state[sel_key] = list(all_turbines)

    # Pop-up butonu (üst sağ köşe)
    with top_r:
        st.markdown("<div style='height: 4px;'></div>", unsafe_allow_html=True)
        if st.button(
            "📈 Filo Rüzgar Eğrisi & Üretim Doğrulama (Pop-up)",
            type="primary",
            width="stretch",
            key="btn_open_wind_curve_popup",
            help="Power Curve tarzında 45° Filo Rüzgar Eğrisini ve üretimle çapraz doğrulamayı açar.",
        ):
            _show_fleet_wind_curve_popup(hist_map, all_turbines, pc_mapping, delta_threshold)

    col_t1, col_t2 = st.columns([4, 1])
    with col_t1:
        selected_turbines = st.multiselect(
            "Görüntülenecek Türbinler:",
            options=all_turbines,
            default=all_turbines,
            key=sel_key,
        )
    with col_t2:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("Tümünü Seç / Sıfırla", key="anem_grid_reset_btn", width="stretch"):
            st.session_state["_pending_reset_anem_grid"] = True
            st.rerun()

    if not selected_turbines:
        st.warning("Lütfen en az bir türbin seçiniz.")
        return

    if sort_mode == "En Yüksek Sensör Hatası (|v_ölç − v_güç|)":
        ordered_turbines = sorted(
            selected_turbines,
            key=lambda t: abs(hist_map[t]["sensor_err"]) if hist_map[t]["sensor_err"] is not None else -1.0,
            reverse=True,
        )
    elif sort_mode == "En Yüksek Eşik Aşımı (%)":
        ordered_turbines = sorted(
            selected_turbines,
            key=lambda t: hist_map[t]["exceed_pct"],
            reverse=True,
        )
    elif sort_mode == "En Yüksek |ΔV̄| Sapması":
        ordered_turbines = sorted(
            selected_turbines,
            key=lambda t: abs(hist_map[t]["mean_delta"]),
            reverse=True,
        )
    else:
        ordered_turbines = sorted(selected_turbines, key=_natural_turbine_key)

    dir_note = ""
    if dir_range != (0, 360):
        dir_note = f" · 🧭 Yön: {dir_range[0]}°–{dir_range[1]}°" + (" (HARİÇ)" if invert_dir else "")
    render_section_header(f"📊 Hız Sapması (ΔV) Histogram Dağılımı — Filo Izgarası ({len(ordered_turbines)} Türbin){dir_note}")
    st.markdown(
        f"<div style='background:#f8fafc; border:1px solid #cbd5e1; border-radius:6px; padding:7px 12px; "
        f"margin:-4px 0 10px 0; font-size:12px; color:#334155;'>"
        f"<b>📖 Lejant:</b> "
        f"<b>Sağ Üst Kutu — Filo Sapması (ΔV̄):</b> <code>Türbin Rüzgarı − Santral Filo Medyanı</code> (konum/rüzgar farkı) &nbsp;|&nbsp; "
        f"<b>Alt Bant — Sensör Hatası (v_ölç − v_güç):</b> Ölçülen rüzgar ile üretimden geri hesaplanan rüzgar farkı "
        f"(<code>±0.65 m/s</code> altı: sensör sağlam / fiziksel fark, üstü: kalibrasyon hatası)"
        f"</div>",
        unsafe_allow_html=True,
    )

    n_cols = int(cols_choice)

    for row_start in range(0, len(ordered_turbines), n_cols):
        row_turbs = ordered_turbines[row_start : row_start + n_cols]
        cols = st.columns(n_cols)
        for idx, t_name in enumerate(row_turbs):
            with cols[idx]:
                st_info = hist_map[t_name]
                counts = st_info["counts"]
                mean_d = st_info["mean_delta"]
                exceed_pct = st_info["exceed_pct"]

                if exceed_pct >= 5.0 or abs(mean_d) >= 1.5:
                    badge_col, badge_bg = "#dc2626", "#fef2f2"
                elif exceed_pct >= 1.5 or abs(mean_d) >= 0.8:
                    badge_col, badge_bg = "#d97706", "#fffbeb"
                else:
                    badge_col, badge_bg = "#059669", "#ecfdf5"

                pc_lbl = pc_mapping.get(t_name, "")
                title_suffix = f" <span style='font-size:11px;color:#64748b;'>({pc_lbl})</span>" if pc_lbl else ""

                fig = go.Figure()
                fig.add_trace(go.Bar(
                    x=_BIN_CENTERS,
                    y=counts,
                    width=_BIN_WIDTH,
                    marker_color="#0d9488",
                    marker_line_width=0,
                    hovertemplate="Sapma: <b>%{x:+.2f} m/s</b><br>Frekans: <b>%{y:,} kayıt</b><extra></extra>",
                ))
                fig.add_vline(
                    x=delta_threshold,
                    line_dash="dash",
                    line_color="#dc2626",
                    line_width=1.5,
                    annotation_text=f"+{delta_threshold:g}",
                    annotation_position="top right",
                    annotation_font=dict(size=9, color="#dc2626"),
                )
                fig.add_vline(
                    x=-delta_threshold,
                    line_dash="dash",
                    line_color="#f97316",
                    line_width=1.5,
                    annotation_text=f"-{delta_threshold:g}",
                    annotation_position="top left",
                    annotation_font=dict(size=9, color="#f97316"),
                )
                fig.add_vline(x=0, line_dash="solid", line_color="#1e293b", line_width=1.3)

                fig.update_layout(
                    title=dict(
                        text=f"<b>{t_name}</b>{title_suffix}",
                        x=0.03,
                        y=0.95,
                        font=dict(size=13.5, color="#0f172a"),
                    ),
                    annotations=[
                        dict(
                            x=0.99,
                            y=1.13,
                            xref="paper",
                            yref="paper",
                            xanchor="right",
                            text=f"<b>Filo Sapması (Türbin − Filo): {mean_d:+.2f} m/s</b>",
                            showarrow=False,
                            font=dict(color=badge_col, size=10),
                            bgcolor=badge_bg,
                            bordercolor=badge_col,
                            borderwidth=1,
                            borderpad=3,
                        )
                    ],
                    xaxis=dict(
                        title=dict(text="Filo Sapması ΔV (m/s)", font=dict(size=10, color="#64748b")),
                        range=[-10, 10],
                        tickfont=dict(size=9, color="#475569"),
                        zeroline=False,
                    ),
                    yaxis=dict(
                        title=dict(text="Frekans", font=dict(size=10, color="#64748b")),
                        tickfont=dict(size=9, color="#475569"),
                        gridcolor="#e2e8f0",
                    ),
                    bargap=0,
                    height=255,
                    margin=dict(l=38, r=14, t=42, b=34),
                    showlegend=False,
                    plot_bgcolor="#ffffff",
                    paper_bgcolor="#ffffff",
                )
                st.plotly_chart(fig, width="stretch", key=f"anem_hist_grid_chart_{t_name}")

                # Üretim Doğrulama Teşhis Bandı
                st.markdown(
                    f"<div style='background:{st_info['diag_bg']}; border:1px solid {st_info['diag_col']}; "
                    f"border-radius:6px; padding:4px 8px; font-size:11px; font-weight:700; color:{st_info['diag_col']}; "
                    f"text-align:center; margin:-6px 0 6px 0;'>{st_info['diag_label']}</div>",
                    unsafe_allow_html=True,
                )

                if st.button(
                    f"🔍 {t_name} Detaylı Sensör Analizine Git ➔",
                    key=f"btn_anem_grid_detail_{t_name}",
                    width="stretch",
                ):
                    st.session_state["_pending_anem_view_sel"] = "🔍 Tekil Türbin Anemometre & Sensör Analizi"
                    st.session_state["_pending_sel_sens_turb"] = t_name
                    st.rerun()
