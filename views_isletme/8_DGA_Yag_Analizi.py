"""
🔬 Trafo Yağ Analizi & DGA İzleme (Çözünmüş Gaz Analizi)
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu modül:
- IEC 60599:2015, IEEE C57.104 (1991/2008/D11d) ve CIGRE standartlarında saf Python motoruyla (Öneri A) çalışır.
- Modüler UI bileşenleri (trafo_panel, sample_form, results_panel, duval_charts, trend_panel, portfolio_panel, import_panel, settings_panel).
- H1–H20 ve P1–P9 hataları tamamen giderilmiş, güvenli Parquet veri tabanı entegrasyonu sunar.
"""

import json
from pathlib import Path
import streamlit as st
import streamlit.components.v1 as components
import pandas as pd

from services.dga_service import (
    get_transformers_df,
    get_samples_df,
    export_state_for_html,
)
from services.dga.engine import analyze_dga


def _load_html_asset_with_seed(username: str = "İşletme Mühendisi", role: str = "admin", selected_trafo: str = "") -> str:
    """assets/dga_app.html dosyasını salt-okunur klasik görünüm için tohumlar."""
    html_path = Path(__file__).resolve().parent.parent / "assets" / "dga_app.html"
    if not html_path.exists():
        return "<div style='color:red;padding:20px;'>Hata: assets/dga_app.html dosyası bulunamadı.</div>"

    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read()

    state = export_state_for_html()
    from utils.role_manager import has_all_plants_access as _haa_seed, is_plant_authorized as _ipa_seed
    if not bool(_haa_seed()):
        _trafos = state.get("dga_trafos_v1") or {}
        _keep_names = {str(k) for k, v in _trafos.items() if _ipa_seed((v or {}).get("m_tesis"))}
        state["dga_trafos_v1"] = {k: v for k, v in _trafos.items() if str(k) in _keep_names}
        _hist = state.get("dga_history_v2") or {}
        state["dga_history_v2"] = {k: v for k, v in _hist.items() if str(k) in _keep_names}
    seed_json = json.dumps(state, ensure_ascii=False)

    seed_tag = f"""
    <script id="dga-seed-data">
      window.ROLE = "{role}";
      window.CURRENT_USER = "{username}";
      window.SELECTED_TRAFO = "{selected_trafo}";
      window.DGA_INITIAL_DATA = {seed_json};
    </script>
    """

    if "<head>" in html:
        html = html.replace("<head>", f"<head>\n{seed_tag}")
    else:
        html = f"{seed_tag}\n{html}"

    return html


def _get_active_transformer(df_tr: pd.DataFrame) -> dict | None:
    """Session state'teki seçili trafoyu döner; yoksa taslak veya ilk trafoyu varsayılan yapar."""
    if df_tr.empty:
        return None

    sel_id = st.session_state.get("dga_selected_trafo_id")
    if sel_id:
        m = df_tr[df_tr["trafo_id"] == sel_id]
        if not m.empty:
            return m.iloc[0].to_dict()

    # Eğer taslak varsa ve eşleşen trafo bulunabiliyorsa
    draft = st.session_state.get("dga_draft_sample")
    if draft:
        s_no = str(draft.get("serial_no") or "").strip()
        p_name = str(draft.get("plant") or "").strip().lower()
        t_name = str(draft.get("trafo_name") or "").strip().lower()
        if s_no and "serial_no" in df_tr.columns:
            m = df_tr[df_tr["serial_no"].astype(str).str.strip() == s_no]
            if not m.empty:
                tr = m.iloc[0].to_dict()
                st.session_state["dga_selected_trafo_id"] = tr["trafo_id"]
                return tr
        if p_name and t_name:
            m = df_tr[(df_tr["plant"].astype(str).str.lower() == p_name) & (df_tr["name"].astype(str).str.lower() == t_name)]
            if not m.empty:
                tr = m.iloc[0].to_dict()
                st.session_state["dga_selected_trafo_id"] = tr["trafo_id"]
                return tr

    # Varsayılan ilk trafo
    first_tr = df_tr.iloc[0].to_dict()
    st.session_state["dga_selected_trafo_id"] = first_tr["trafo_id"]
    return first_tr


def render():
    user = st.session_state.get("user", {})
    username = user.get("username", "İşletme Mühendisi")
    user_role = user.get("role", "admin")

    # Üst Başlık
    st.markdown("""
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; border-bottom:1px solid #e2e8f0; padding-bottom:8px;">
      <div>
        <h2 style="margin:0; font-size:22px; color:#1e293b;">🔬 Trafo Yağ Analizi & DGA İzleme (Operasyon & Diagnostik)</h2>
        <p style="margin:2px 0 0 0; font-size:13px; color:#64748b;">
          IEC 60599 & IEEE C57.104 Standartları, Duval Üçgenleri (1, 2, 4, 5) ve Otomatik Laboratuvar PDF/OCR Ayrıştırıcı
        </p>
      </div>
    </div>
    """, unsafe_allow_html=True)

    df_tr = get_transformers_df()
    df_s = get_samples_df()
    from utils.role_manager import filter_df_by_authorized_plants as _f_dga, is_plant_authorized as _ipa_dga
    _tcol = "plant_id" if "plant_id" in getattr(df_tr, "columns", []) else "plant"
    df_tr = _f_dga(df_tr, _tcol) if _tcol else df_tr
    _auth_tids = set(df_tr["trafo_id"].dropna().astype(str).tolist()) if (df_tr is not None and not df_tr.empty and "trafo_id" in df_tr.columns) else set()
    if df_s is not None and not df_s.empty and "trafo_id" in df_s.columns:
        _keep = df_s["trafo_id"].astype(str).isin(_auth_tids)
        if "plant" in df_s.columns:
            _keep = _keep | df_s["plant"].apply(lambda v: bool(_ipa_dga(v)))
        df_s = df_s[_keep]

    # Özet İstatistik Kartları
    col1, col2, col3, col4 = st.columns([1.2, 1.2, 1.5, 2])
    with col1:
        st.metric("Kayıtlı Trafo Sayısı", f"{len(df_tr)} Adet")
    with col2:
        st.metric("Kayıtlı Numune Sayısı", f"{len(df_s)} Test")
    with col3:
        last_date = df_s["sample_date"].max() if not df_s.empty and "sample_date" in df_s.columns else "Yok"
        st.metric("Son Numune Tarihi", str(last_date)[:10] if pd.notna(last_date) else "Yok")
    with col4:
        st.success("🟢 **Yerel Streamlit & Parquet Motoru Aktif**\nTüm hesaplar IEC 60599 §6.1 seviye kapısı ve güvenli Python motoru ile çalışmaktadır.")

    # Sekme Seçenekleri (Kırık klasik HTML görünümü kaldırıldı)
    tab_options = [
        "🔍 Analiz & Teşhis",
        "📐 Duval Üçgenleri",
        "🩺 Sağlık Endeksi & Gaz Hızı",
        "📈 Trend & Geçmiş",
        "🌐 Portföy & Filo",
        "📥 Rapor İçe Aktar (PDF/OCR)",
        "⚡ Trafolar & Envanter",
        "⚙️ Sistem & Ayarlar"
    ]

    # Pre-Instantiation Hook: Hedef sekme talebi varsa widget oluşturulmadan önce aktar
    if "dga_target_tab" in st.session_state:
        st.session_state["dga_active_tab"] = st.session_state.pop("dga_target_tab")

    if "dga_active_tab" not in st.session_state or st.session_state["dga_active_tab"] not in tab_options:
        st.session_state["dga_active_tab"] = tab_options[0]

    active_tab = st.segmented_control(
        "DGA Modül Sekmeleri",
        options=tab_options,
        key="dga_active_tab",
        label_visibility="collapsed"
    )
    if not active_tab:
        active_tab = tab_options[0]

    st.markdown("<div style='margin-bottom:12px;'></div>", unsafe_allow_html=True)

    # Aktif trafoyu al
    selected_trafo = _get_active_transformer(df_tr)

    # --------------------------------------------------------------------------
    # TAB 1: ANALİZ & TEŞHİS
    # --------------------------------------------------------------------------
    if active_tab == tab_options[0]:
        # Trafo Hızlı Seçim Barı
        if not df_tr.empty:
            tr_choices = {r["trafo_id"]: f"{r['plant']} — {r['name']}" for _, r in df_tr.iterrows()}
            current_tid = selected_trafo["trafo_id"] if selected_trafo else list(tr_choices.keys())[0]

            c_tr_sel, c_tr_info = st.columns([1.5, 2.5])
            with c_tr_sel:
                new_tid = st.selectbox(
                    "Aktif Trafo",
                    options=list(tr_choices.keys()),
                    index=list(tr_choices.keys()).index(current_tid) if current_tid in tr_choices else 0,
                    format_func=lambda x: tr_choices[x],
                    key="quick_trafo_select"
                )
                if new_tid != current_tid:
                    st.session_state["dga_selected_trafo_id"] = new_tid
                    selected_trafo = df_tr[df_tr["trafo_id"] == new_tid].iloc[0].to_dict()
            with c_tr_info:
                if selected_trafo:
                    _p_raw = str(selected_trafo.get('power_kva') or '').strip()
                    _p_disp = _p_raw if (not _p_raw or any(u in _p_raw.upper() for u in ("KVA", "MVA"))) else f"{_p_raw} kVA"
                    _vh = str(selected_trafo.get('voltage_hv') or '').strip()
                    _vl = str(selected_trafo.get('voltage_lv') or '').strip()
                    if _vh and _vl:
                        _v_disp = f"{_vh}/{_vl}" if "kv" in _vh.lower() or "kv" in _vl.lower() else f"{_vh}/{_vl} kV"
                    elif _vh:
                        _v_disp = _vh if "kv" in _vh.lower() else f"{_vh} kV"
                    else:
                        _v_disp = "—"
                    st.caption(
                        f"**Marka:** {selected_trafo.get('brand') or '—'} | "
                        f"**Seri:** {selected_trafo.get('serial_no') or '—'} | "
                        f"**Güç:** {_p_disp or '—'} | "
                        f"**Gerilim:** {_v_disp}"
                    )

            # Seçili trafonun kayıtlı numunelerini tek tıkla forma yükleme barı
            if selected_trafo and not df_s.empty:
                _t_hist = df_s[df_s["trafo_id"] == selected_trafo["trafo_id"]].sort_values(by="sample_date", ascending=False)
                if not _t_hist.empty:
                    _h_cols = st.columns([2.2, 1.0])
                    _h_opts = {
                        r["sample_id"]: f"{str(r.get('sample_date', ''))[:10]} — {'OLTC' if str(r.get('source', '')).lower() == 'oltc' else 'Ana Tank'} (TDCG: {float(r.get('tdcg') or 0):.1f} ppm)"
                        for _, r in _t_hist.iterrows()
                    }
                    with _h_cols[0]:
                        _sel_hist_sid = st.selectbox(
                            "Kayıtlı Numuneden Hızlı Yükle:",
                            options=list(_h_opts.keys()),
                            format_func=lambda x: _h_opts[x],
                            key="dga_quick_hist_sel"
                        )
                    with _h_cols[1]:
                        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                        if st.button("📥 Numuneyi Forma Yükle", width="stretch", key="dga_quick_hist_btn"):
                            _rec = _t_hist[_t_hist["sample_id"] == _sel_hist_sid].iloc[0].to_dict()
                            st.session_state["dga_draft_sample"] = _rec
                            st.rerun()

        st.markdown("---")

        c_form, c_res = st.columns([1.1, 1.4])

        with c_form:
            from views.components.dga.sample_form import render_sample_form
            # Numune giriş formu
            current_sample_data = render_sample_form(selected_trafo, username=username)

        with c_res:
            if current_sample_data:
                from views.components.dga.results_panel import render_results_panel
                g_dict = {
                    "H2": float(current_sample_data.get("h2", 0.0)),
                    "CH4": float(current_sample_data.get("ch4", 0.0)),
                    "CO": float(current_sample_data.get("co", 0.0)),
                    "CO2": float(current_sample_data.get("co2", 0.0)),
                    "C2H6": float(current_sample_data.get("c2h6", 0.0)),
                    "C2H4": float(current_sample_data.get("c2h4", 0.0)),
                    "C2H2": float(current_sample_data.get("c2h2", 0.0)),
                    "O2": float(current_sample_data.get("o2", 0.0)),
                    "N2": float(current_sample_data.get("n2", 0.0)),
                    "H2O": float(current_sample_data.get("h2o", 0.0)),
                }

                # Analizi saf motor ile hesapla
                dga_result = analyze_dga(
                    g_dict,
                    source=str(current_sample_data.get("source", "main")),
                    treatment_stage=str(current_sample_data.get("treatment_stage", "yok"))
                )

                st.session_state["dga_last_result"] = dga_result

                # Sonuç paneli (DGA + IEC 60422 Yağ Kalitesi)
                render_results_panel(dga_result, oil_quality=current_sample_data)
            else:
                st.markdown(
                    """
                    <div style="background:#eff6ff; border:1px solid #bfdbfe; border-left:4px solid #0284c7; padding:16px; border-radius:8px; color:#0f172a; font-size:13.5px;">
                        <strong>👈 Analize Başlamak İçin:</strong><br/>
                        Sol taraftan gaz konsantrasyonlarını girip <strong>"🔍 Analiz Et ve Sonuçları Göster"</strong> butonuna basınız veya yukarıdan kayıtlı bir numuneyi forma yükleyiniz.
                    </div>
                    """,
                    unsafe_allow_html=True
                )

    # --------------------------------------------------------------------------
    # TAB 2: DUVAL ÜÇGENLERİ
    # --------------------------------------------------------------------------
    elif active_tab == tab_options[1]:
        # Duval sekmesi içinde bağımsız Trafo + Kayıtlı Numune seçicisi
        dga_res = None
        if not df_tr.empty:
            tr_choices_d = {r["trafo_id"]: f"{r['plant']} — {r['name']}" for _, r in df_tr.iterrows()}
            cur_tid_d = selected_trafo["trafo_id"] if selected_trafo and selected_trafo["trafo_id"] in tr_choices_d else list(tr_choices_d.keys())[0]
            dc1, dc2 = st.columns([1.4, 1.8])
            with dc1:
                sel_tid_d = st.selectbox(
                    "🔌 Trafo Seçiniz:",
                    options=list(tr_choices_d.keys()),
                    index=list(tr_choices_d.keys()).index(cur_tid_d),
                    format_func=lambda x: tr_choices_d[x],
                    key="duval_trafo_select",
                )
                st.session_state["dga_selected_trafo_id"] = sel_tid_d
                sel_tr_row = df_tr[df_tr["trafo_id"] == sel_tid_d].iloc[0].to_dict()

            # trafo_id veya (plant, trafo_name) ile eşleşen tüm numuneleri getir
            t_samples = df_s[
                (df_s["trafo_id"] == sel_tid_d)
                | (
                    (df_s["plant"].astype(str).str.lower() == str(sel_tr_row["plant"]).lower())
                    & (df_s["trafo_name"].astype(str).str.lower() == str(sel_tr_row["name"]).lower())
                )
            ].sort_values(by="sample_date", ascending=False) if not df_s.empty else pd.DataFrame()

            with dc2:
                if not t_samples.empty:
                    from services.dga_service import dga_sayi_guvenli as _dga_guvenli
                    s_opts = {
                        r["sample_id"]: f"{str(r.get('sample_date', ''))[:10]} — {'OLTC' if str(r.get('source', '')).lower() == 'oltc' else 'Ana Tank'} (TDCG: {_dga_guvenli(r.get('tdcg'), 1):.1f} ppm)"
                        for _, r in t_samples.iterrows()
                    }
                    sel_sid_d = st.selectbox(
                        "🧪 Kayıtlı Numune Seçiniz:",
                        options=list(s_opts.keys()),
                        format_func=lambda x: s_opts[x],
                        key=f"duval_sample_select_{sel_tid_d}",
                    )
                    s_row = t_samples[t_samples["sample_id"] == sel_sid_d].iloc[0]
                    g_d = {k.upper(): float(s_row.get(k, 0.0) or 0.0) for k in ["h2", "ch4", "co", "co2", "c2h6", "c2h4", "c2h2", "o2", "n2", "h2o"]}
                    dga_res = analyze_dga(g_d, source=str(s_row.get("source", "main")), treatment_stage=str(s_row.get("treatment_stage", "yok")))
                    st.session_state["dga_last_result"] = dga_res
                else:
                    st.info(f"ℹ️ `{sel_tr_row['plant']} — {sel_tr_row['name']}` için kayıtlı DGA numunesi bulunmuyor.")

        if dga_res is None:
            dga_res = st.session_state.get("dga_last_result")

        if dga_res:
            from views.components.dga.duval_charts import render_duval_section
            render_duval_section(dga_res)
        else:
            st.info("Bu trafo için henüz hesaplanmış bir numune bulunmuyor. Yukarıdan başka bir trafo seçebilir veya Analiz sekmesinden gaz değerlerini girebilirsiniz.")

    # --------------------------------------------------------------------------
    # TAB 3: SAĞLIK ENDEKSİ & GAZ HIZI (FAZ 2)
    # --------------------------------------------------------------------------
    elif active_tab == "🩺 Sağlık Endeksi & Gaz Hızı":
        from views.components.dga.health_dashboard import render_health_and_rates_tab
        render_health_and_rates_tab(df_s)

    # --------------------------------------------------------------------------
    # TAB 4: TREND & GEÇMİŞ
    # --------------------------------------------------------------------------
    elif active_tab == "📈 Trend & Geçmiş":
        from views.components.dga.trend_panel import render_trend_panel
        render_trend_panel(selected_trafo, username=username)

    # --------------------------------------------------------------------------
    # TAB 5: PORTFÖY & FİLO
    # --------------------------------------------------------------------------
    elif active_tab == "🌐 Portföy & Filo":
        from views.components.dga.portfolio_panel import render_portfolio_panel
        render_portfolio_panel()

    # --------------------------------------------------------------------------
    # TAB 6: RAPOR İÇE AKTAR (PDF/OCR)
    # --------------------------------------------------------------------------
    elif active_tab == "📥 Rapor İçe Aktar (PDF/OCR)":
        from views.components.dga.import_panel import render_import_panel
        render_import_panel(username=username)

    # --------------------------------------------------------------------------
    # TAB 7: TRAFOLAR & ENVANTER
    # --------------------------------------------------------------------------
    elif active_tab == "⚡ Trafolar & Envanter":
        from views.components.dga.trafo_panel import render_trafo_panel
        render_trafo_panel(username=username, role=user_role)

    # --------------------------------------------------------------------------
    # TAB 8: SİSTEM & AYARLAR
    # --------------------------------------------------------------------------
    elif active_tab == "⚙️ Sistem & Ayarlar":
        from views.components.dga.settings_panel import render_settings_panel
        render_settings_panel(username=username, role=user_role)


main = render
