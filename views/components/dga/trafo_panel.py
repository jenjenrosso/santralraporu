"""
DGA Trafo Seçim ve Envanter Görünümü (Salt-Okunur — Tek Doğruluk Kaynağı: Varlık ve Ana Veri Merkezi)
Borusan EnBW Enerji — Santral İşletme & Operasyon
"""
from typing import Dict, Any, Optional
import pandas as pd
import streamlit as st
from services.dga_service import get_transformers_df


def render_trafo_panel(username: str = "İşletme Mühendisi", role: str = "admin") -> Optional[Dict[str, Any]]:
    """
    Trafo seçim ve salt-okunur envanter görünümünü çizer.
    Tüm trafo ekleme/güncelleme işlemleri merkezi 'Varlık ve Ana Veri Merkezi' üzerinden yapılır.
    """
    st.markdown("### ⚡ Trafo Seçimi ve Envanter Görünümü")

    df_tr = get_transformers_df()

    # 1. Filtreler (Tesis ve Trafo)
    plants = sorted(list({str(p) for p in df_tr["plant"].dropna().unique() if str(p).strip()}))
    plant_opts = ["Tüm Tesisler"] + plants

    c1, c2 = st.columns([1, 1.5])
    with c1:
        sel_plant = st.selectbox("🏭 Tesis Filtresi", options=plant_opts, index=0, key="dga_tr_plant_flt")

    if sel_plant != "Tüm Tesisler":
        filtered_df = df_tr[df_tr["plant"].str.lower() == sel_plant.lower()]
    else:
        filtered_df = df_tr

    ALL_TRAFO_LABEL = "🌐 Tüm Trafolar"
    trafo_options = [ALL_TRAFO_LABEL]
    trafo_map = {}
    if not filtered_df.empty:
        for _, row in filtered_df.iterrows():
            lbl = f"{row['plant']} — {row['name']} (Seri: {row.get('serial_no') or '—'})"
            trafo_options.append(lbl)
            trafo_map[lbl] = row.to_dict()

    with c2:
        if len(trafo_options) > 1:
            current_tid = st.session_state.get("dga_selected_trafo_id")
            def_idx = 0
            if current_tid:
                for idx, lbl in enumerate(trafo_options):
                    if lbl in trafo_map and trafo_map[lbl].get("trafo_id") == current_tid:
                        def_idx = idx
                        break

            sel_trafo_lbl = st.selectbox("🔌 Transformatör Seçiniz", options=trafo_options, index=def_idx, key="dga_trafo_panel_sel")
            if sel_trafo_lbl == ALL_TRAFO_LABEL:
                selected_trafo = None
            else:
                selected_trafo = trafo_map[sel_trafo_lbl]
                st.session_state["dga_selected_trafo_id"] = selected_trafo["trafo_id"]
        else:
            st.info("Kayıtlı trafo bulunamadı.")
            selected_trafo = None
            st.session_state["dga_selected_trafo_id"] = None

    # 2. Tüm Trafolar Tablosu veya Seçili Trafo Detay Kartı
    if selected_trafo is None and not filtered_df.empty:
        disp_cols = [c for c in ["plant", "name", "brand", "serial_no", "power_kva", "voltage_hv", "mfg_year", "vector_group", "cooling_type"] if c in filtered_df.columns]
        rename_map = {
            "plant": "Santral / Tesis",
            "name": "Trafo",
            "brand": "Marka",
            "serial_no": "Seri No",
            "power_kva": "Anma Gücü",
            "voltage_hv": "Gerilim",
            "mfg_year": "İmal Yılı",
            "vector_group": "Vektör Grubu",
            "cooling_type": "Soğutma",
        }
        df_disp = filtered_df[disp_cols].copy()
        if "mfg_year" in df_disp.columns:
            df_disp["mfg_year"] = df_disp["mfg_year"].replace({"nan": "—", "None": "—", "": "—"})
        st.caption(f"Listelenen transformatör sayısı: **{len(df_disp)}** *(Kaynak: 🏛️ Varlık ve Ana Veri Merkezi)*")
        st.dataframe(df_disp.rename(columns=rename_map), width="stretch", hide_index=True)
    elif selected_trafo:
        _p_raw = str(selected_trafo.get("power_kva") or "").strip()
        _p_disp = _p_raw if (not _p_raw or any(u in _p_raw.upper() for u in ("KVA", "MVA"))) else f"{_p_raw} kVA"
        _vh = str(selected_trafo.get("voltage_hv") or "").strip()
        _vl = str(selected_trafo.get("voltage_lv") or "").strip()
        if _vh and _vl:
            _v_disp = f"{_vh} / {_vl}" if ("kv" in _vh.lower() or "kv" in _vl.lower()) else f"{_vh} / {_vl} kV"
        elif _vh:
            _v_disp = _vh if "kv" in _vh.lower() else f"{_vh} kV"
        else:
            _v_disp = "—"
        st.markdown(
            f"""
            <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:15px; margin-top:10px;">
                <div style="display:flex; justify-content:space-between; align-items:center;">
                    <span style="font-size:17px; font-weight:700; color:#1e293b;">{selected_trafo.get('plant')} — {selected_trafo.get('name')}</span>
                    <span style="font-size:12px; background:#e0f2fe; color:#0369a1; padding:3px 10px; border-radius:12px; font-weight:600;">
                        Seri No: {selected_trafo.get('serial_no') or 'Belirtilmedi'}
                    </span>
                </div>
                <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:10px; margin-top:12px; font-size:13px; color:#475569;">
                    <div><b>Marka:</b> {selected_trafo.get('brand') or '—'}</div>
                    <div><b>Güç:</b> {_p_disp or '—'}</div>
                    <div><b>Gerilim:</b> {_v_disp}</div>
                    <div><b>İmal Yılı:</b> {selected_trafo.get('mfg_year') or '—'}</div>
                    <div><b>Bağlantı Grubu:</b> {selected_trafo.get('vector_group') or '—'}</div>
                    <div><b>Soğutma:</b> {selected_trafo.get('cooling_type') or '—'}</div>
                    <div><b>Kısa Devre Uk (%):</b> {selected_trafo.get('uk_percent') or '—'}</div>
                    <div><b>Kademe (OLTC):</b> {selected_trafo.get('oltc_type') or '—'} ({selected_trafo.get('oltc_tap_count') or '—'})</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # 3. Tek Doğruluk Kaynağı Yönlendirmesi
    st.markdown("<div style='margin-top:14px;'></div>", unsafe_allow_html=True)
    c_inf, c_btn = st.columns([2.6, 1.2])
    with c_inf:
        st.info(
            "🏛️ **Tek Doğruluk Kaynağı:** Yeni trafo ekleme ve etiket bilgilerini (Marka, Seri No, MVA, Gerilim, OLTC) güncelleme işlemleri "
            "yalnızca **Varlık ve Ana Veri Merkezi → Güç Trafoları** ekranından yapılır; değişiklikler bu ekrana anında yansır."
        )
    with c_btn:
        st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)
        if st.button("🏛️ Varlık Merkezinde Düzenle", type="primary", width="stretch", key="dga_goto_master_assets"):
            st.session_state["active_module"] = "inventory"
            st.session_state["assets_menu_radio"] = "⚡ Güç Trafoları & Şalt Ekipmanları"
            st.rerun()

    return selected_trafo
