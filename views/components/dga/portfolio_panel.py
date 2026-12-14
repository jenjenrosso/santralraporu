"""
DGA Portföy ve Filo Durumu Paneli UI Bileşeni
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu bileşen:
- Filo seviyesinde tüm trafoların en güncel Ana Tank (H5) DGA durumunu özetler.
- Üst KPI metrik kartları (Normal, Dikkat, Alarm sayıları).
- Tesis ve durum bazlı filtreleme.
- İlgili trafoya tek tıkla geçiş yapıp detaylı analiz sekmesine yönlendirme.
"""

import pandas as pd
import streamlit as st
from services.dga_service import get_transformers_df, get_samples_df
from services.dga.engine import analyze_dga


def render_portfolio_panel():
    """Tüm santraller ve trafolar filo genel durumu."""
    st.markdown("### 🌐 Trafo Filosu DGA Genel Durum Portföyü")

    df_tr = get_transformers_df()
    df_samples = get_samples_df()
    from utils.role_manager import has_all_plants_access as _haa_port, is_plant_authorized as _ipa_port, filter_df_by_authorized_plants as _fpf
    _port_see_all = bool(_haa_port())
    if not _port_see_all:
        _pcol = "plant" if "plant" in getattr(df_tr, "columns", []) else ("plant_id" if "plant_id" in getattr(df_tr, "columns", []) else None)
        df_tr = _fpf(df_tr, _pcol) if _pcol else df_tr.iloc[0:0]
        _ptids = set(df_tr["trafo_id"].astype(str).tolist()) if (df_tr is not None and not df_tr.empty and "trafo_id" in df_tr.columns) else set()
        if not df_samples.empty and "trafo_id" in df_samples.columns:
            _keep = df_samples["trafo_id"].astype(str).isin(_ptids)
            if "plant" in df_samples.columns:
                _keep = _keep | df_samples["plant"].apply(lambda v: bool(_ipa_port(v)))
            df_samples = df_samples[_keep]

    if df_tr.empty:
        st.info("Henüz kayıtlı trafo bulunmuyor.")
        return

    # Her trafo için en güncel Ana Tank numunesini bul
    portfolio_rows = []
    normal_count = 0
    caution_count = 0
    warning_count = 0

    for _, tr in df_tr.iterrows():
        tid = str(tr["trafo_id"])
        tname = str(tr["name"])
        plant = str(tr["plant"])

        # Bu trafoya ait numuneler
        tr_samples = df_samples[df_samples["trafo_id"] == tid]
        if tr_samples.empty:
            # Numunesi yok
            portfolio_rows.append({
                "trafo_id": tid,
                "plant": plant,
                "name": tname,
                "last_date": "Numune Yok",
                "status_code": "unknown",
                "status_lbl": "⚪ Veri Yok",
                "tdcg": 0.0,
                "duval": "—",
                "gate": "—"
            })
            continue

        # Ana tank numunesi varsa onu tercih et (H5 kuralı)
        main_samples = tr_samples[tr_samples["source"] == "main"]
        sample_subset = main_samples if not main_samples.empty else tr_samples
        latest_sample = sample_subset.sort_values(by="sample_date", ascending=False).iloc[0]

        # Analiz motorunu çalıştır (P0-5: NaN motorca eksik sayılır;
        # grafik/JSON dışı akış ham değeri korur)
        g_dict = {
            "H2": float(latest_sample.get("h2", 0.0)),
            "CH4": float(latest_sample.get("ch4", 0.0)),
            "CO": float(latest_sample.get("co", 0.0)),
            "CO2": float(latest_sample.get("co2", 0.0)),
            "C2H6": float(latest_sample.get("c2h6", 0.0)),
            "C2H4": float(latest_sample.get("c2h4", 0.0)),
            "C2H2": float(latest_sample.get("c2h2", 0.0)),
            "O2": float(latest_sample.get("o2", 0.0)),
            "N2": float(latest_sample.get("n2", 0.0)),
            "H2O": float(latest_sample.get("h2o", 0.0)),
        }

        res = analyze_dga(
            g_dict,
            source=str(latest_sample.get("source", "main")),
            treatment_stage=str(latest_sample.get("treatment_stage", "yok"))
        )

        if res.overall_status == "normal":
            normal_count += 1
            st_lbl = "🟢 Normal"
        elif res.overall_status == "caution":
            caution_count += 1
            st_lbl = "🟡 Dikkat"
        else:
            warning_count += 1
            st_lbl = "🔴 Alarm / Uyarı"

        portfolio_rows.append({
            "trafo_id": tid,
            "plant": plant,
            "name": tname,
            "last_date": str(latest_sample.get("sample_date", ""))[:10],
            "status_code": res.overall_status,
            "status_lbl": st_lbl,
            "tdcg": res.tdcg,
            "duval": res.duval1.zone if res.duval1.is_applicable else f"{res.duval1.zone} (Gri)",
            "gate": "Geçti" if res.gate_passed else "Normal (Geçmedi)"
        })

    # KPI Metrik Kartları
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Toplam Trafo", len(df_tr))
    k2.metric("🟢 Normal", normal_count)
    k3.metric("🟡 Dikkat / İzleme", caution_count)
    k4.metric("🔴 Alarm / Uyarı", warning_count)

    st.markdown("---")

    # Filtreleme
    c_p, c_s = st.columns([1, 1])
    plants = sorted(list(set([r["plant"] for r in portfolio_rows if r["plant"]])))
    with c_p:
        if _port_see_all:
            sel_plant = st.selectbox("Tesis Filtresi", options=["Tümü"] + plants, key="port_plant_filter")
        else:
            _popts = plants if plants else ["—"]
            sel_plant = st.selectbox("Tesis Filtresi", options=_popts, index=0, disabled=len(_popts) <= 1, key="port_plant_filter")
    with c_s:
        status_opts = ["Tümü", "Normal", "Dikkat", "Alarm"]
        sel_stat = st.selectbox("Durum Filtresi", options=status_opts, key="port_stat_filter")

    filtered_rows = portfolio_rows
    if sel_plant != "Tümü":
        filtered_rows = [r for r in filtered_rows if r["plant"].lower() == sel_plant.lower()]
    if sel_stat == "Normal":
        filtered_rows = [r for r in filtered_rows if r["status_code"] == "normal"]
    elif sel_stat == "Dikkat":
        filtered_rows = [r for r in filtered_rows if r["status_code"] == "caution"]
    elif sel_stat == "Alarm":
        filtered_rows = [r for r in filtered_rows if r["status_code"] == "warning"]

    if not filtered_rows:
        st.warning("Seçilen filtrelere uygun trafo bulunamadı.")
        return

    df_port = pd.DataFrame(filtered_rows)
    st.dataframe(
        df_port[["plant", "name", "last_date", "status_lbl", "tdcg", "duval", "gate"]].rename(columns={
            "plant": "Santral / Tesis",
            "name": "Trafo Adı",
            "last_date": "Son Numune Tarihi",
            "status_lbl": "DGA Durumu",
            "tdcg": "TDCG (ppm)",
            "duval": "Duval 1 Bölgesi",
            "gate": "Seviye Kapısı"
        }),
        width="stretch",
        hide_index=True
    )

    # Trafoya Git Butonu
    st.markdown("##### 🔍 Detaylı İnceleme İçin Trafo Seç")
    tid_map = {r["trafo_id"]: f"{r['plant']} — {r['name']}" for r in filtered_rows}
    c_sel, c_btn = st.columns([3, 1])
    with c_sel:
        target_tid = st.selectbox("İncelemek İstediğiniz Trafoyu Seçiniz", options=list(tid_map.keys()), format_func=lambda x: tid_map[x], key="port_target_tid")
    with c_btn:
        st.write("") # hizalama
        st.write("")
        if st.button("🚀 Trafoya Git", width="stretch", key="port_goto_btn"):
            st.session_state["dga_selected_trafo_id"] = target_tid
            st.session_state["dga_target_tab"] = "🔍 Analiz & Teşhis"
            st.rerun()
