"""
Birlesik Guc Egrileri sekmesi: dropdown ile gorunum secimi.
- Filo Guc Egrisi & Verim Izgarasi (filo sayfasindaki render yeniden kullanilir)
- Tekil Power Curve Analizi (mevcut tekil render)
Yeni egri eklemek: PC_UNIFIED_OPTS + asagidaki dal (kayit-defteri deseni).

SILME NOTU: kaldirma = 1_Performans dalini eski bilgi mesajina dondurmek.
Filo kaynagina dokunulmaz.
"""
import streamlit as st

PC_UNIFIED_OPTS = [
    "🗂️ Filo Güç Eğrisi & Verim Izgarası",
    "📈 Tekil Power Curve Analizi",
    "🔄 Müdahale Öncesi / Sonrası Karşılaştırması",
    "📅 Çoklu Dönem Power Curve Karşılaştırması",
]


def _sorted_turbines(turb_list, sort_mode_str, turb_dev_map):
    if "İyi Performanstan" in sort_mode_str:
        return sorted(turb_list, key=lambda t: (turb_dev_map or {}).get(t, 0.0))
    elif "Yüksek Sapmadan" in sort_mode_str or "Kötü" in sort_mode_str:
        return sorted(turb_list, key=lambda t: (turb_dev_map or {}).get(t, 0.0), reverse=True)
    return sorted(turb_list, key=lambda t: (int(''.join(filter(str.isdigit, t))) if any(c.isdigit() for c in t) else 0))


def render(**ctx):
    _pending_view = st.session_state.pop("_pending_unified_pc_view_sel", None)
    if _pending_view in PC_UNIFIED_OPTS:
        st.session_state["_saved_unified_pc_view"] = _pending_view
        st.session_state["unified_pc_view_sel"] = _pending_view
    _saved_view = st.session_state.get("_saved_unified_pc_view")
    if _saved_view not in PC_UNIFIED_OPTS:
        _w_val = st.session_state.get("unified_pc_view_sel")
        _saved_view = _w_val if _w_val in PC_UNIFIED_OPTS else PC_UNIFIED_OPTS[0]
        st.session_state["_saved_unified_pc_view"] = _saved_view
    if st.session_state.get("unified_pc_view_sel") != _saved_view:
        st.session_state["unified_pc_view_sel"] = _saved_view

    def _on_unified_pc_change():
        _v = st.session_state.get("unified_pc_view_sel")
        if _v in PC_UNIFIED_OPTS:
            st.session_state["_saved_unified_pc_view"] = _v

    _sel_idx = PC_UNIFIED_OPTS.index(_saved_view)
    st.markdown("""
    <style>
    div.st-key-unified_pc_view_sel label p {
        font-size: 12.5px !important;
        font-weight: 700 !important;
        color: #0F2D59 !important;
    }
    div.st-key-unified_pc_view_sel div[data-baseweb="select"] > div {
        background: #ffffff !important;
        border: 2px solid #007BC0 !important;
        border-radius: 10px !important;
        box-shadow: 0 3px 10px rgba(0, 123, 192, 0.14) !important;
        font-weight: 700 !important;
        color: #0f172a !important;
    }
    </style>
    """, unsafe_allow_html=True)

    c_sel, _ = st.columns([3.8, 6.2])
    with c_sel:
        sel = st.selectbox(
            "🔎 Güç Eğrisi Analizi Seçimi:",
            PC_UNIFIED_OPTS,
            index=_sel_idx,
            key="unified_pc_view_sel",
            on_change=_on_unified_pc_change,
        )
    st.session_state["_saved_unified_pc_view"] = sel
    st.markdown("<div style='margin-bottom: 8px;'></div>", unsafe_allow_html=True)
    if sel == PC_UNIFIED_OPTS[0]:
        from data_processor import calculate_net_deviations
        from views_analysis.filo_tabs.tab_power_grid import render_power_grid
        _tc = ctx.get('temp_col')
        _tc0 = _tc[0] if isinstance(_tc, list) and _tc else _tc
        _net = ctx.get('turb_net_map')
        if _net is None:
            _net = calculate_net_deviations(
                _df_scada_filtered=ctx['df_scada_filtered'],
                turbines=ctx['turbines'],
                wind_col=ctx['w_col'],
                power_col=ctx['p_col'],
                temp_col=_tc0,
                pc_mapping=ctx['_mapping'],
                pc_curves=ctx['_curves'],
                plant_meta=ctx.get('plant_meta', {}),
                use_density=ctx.get('use_density', True),
            )
        render_power_grid(
            df_scada_filtered=ctx['df_scada_filtered'],
            turbines=ctx['turbines'],
            w_col=ctx['w_col'],
            p_col=ctx['p_col'],
            temp_col=ctx.get('temp_col'),
            _mapping=ctx['_mapping'],
            _curves=ctx['_curves'],
            plant_meta=ctx.get('plant_meta', {}),
            turb_dev_map=ctx.get('turb_dev_map', {}),
            turb_knee_dev_map=ctx.get('turb_knee_dev_map', {}),
            get_sorted_turbines_fn=lambda tl, sm: _sorted_turbines(tl, sm, ctx.get('turb_dev_map', {})),
            turb_net_map=_net,
            use_density=ctx.get('use_density', True),
            removed_abnormal_rows=ctx.get('removed_abnormal_rows', 0),
        )
    elif sel == PC_UNIFIED_OPTS[1]:
        from views.components.tab_power_curve import render as render_single
        render_single(**ctx)
    elif sel == PC_UNIFIED_OPTS[2]:
        from views.components.tab_before_after_pc import render as render_ba
        render_ba(**ctx)
    elif sel == PC_UNIFIED_OPTS[3]:
        from views.components.tab_period_compare_pc import render as render_period_cmp
        render_period_cmp(**ctx)
