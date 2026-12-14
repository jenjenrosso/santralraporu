"""
DGA Numune Giriş ve Düzenleme Formu UI Bileşeni
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu bileşen:
- st.form ile sarılarak gereksiz rerun döngülerini engeller.
- 10 gaz (H2, CH4, CO, CO2, C2H6, C2H4, C2H2, O2, N2, H2O) ve algılama sınırı (DL) ayarlarını alır.
- Kaynak (Ana Tank / OLTC) ve Treatman aşamasını (yok / öncesi / sonrası) net olarak kaydeder.
- Taslak (draft) veri varsa formu otomatik doldurur.
"""

import datetime
from typing import Dict, Any, Optional
import streamlit as st
from services.dga_service import upsert_sample


def render_sample_form(
    selected_trafo: Optional[Dict[str, Any]],
    username: str = "İşletme Mühendisi"
) -> Optional[Dict[str, Any]]:
    """
    Numune giriş formunu çizer.
    Dönen değer: Form gönderildiyse oluşturulan numune verisi dict, aksi halde None.
    """
    st.markdown("### 📝 Yeni Numune Girişi / Düzenleme")

    if not selected_trafo:
        st.warning("⚠️ Lütfen önce yukarıdan veya Trafolar sekmesinden bir trafo seçiniz.")
        return None

    # st.session_state içinde taslak numune var mı kontrol et (OCR veya düzenleme)
    draft = st.session_state.get("dga_draft_sample", {})

    trafo_id = selected_trafo.get("trafo_id", "")
    trafo_name = selected_trafo.get("name", "")
    plant = selected_trafo.get("plant", "")

    st.caption(f"Seçili Trafo: **{plant} — {trafo_name}**")

    # Form başlangıcı
    with st.form(key="dga_sample_input_form"):
        # Üst Bilgiler (Ferah 2 sütunlu düzen — dar ekranda kırpılma olmaz)
        default_date = datetime.date.today()
        draft_date_str = draft.get("sample_date")
        if draft_date_str:
            try:
                default_date = datetime.date.fromisoformat(str(draft_date_str)[:10])
            except Exception:
                pass

        c1, c2 = st.columns(2)
        with c1:
            sample_date = st.date_input("Numune Alma Tarihi *", value=default_date)
        with c2:
            lab = st.text_input("Analiz Laboratuvarı", value=draft.get("lab", "Toreks"))

        c3, c4 = st.columns(2)
        with c3:
            source_opts = ["main", "oltc"]
            source_labels = {"main": "Ana Tank (Trafo Gövdesi)", "oltc": "Kademe Değiştirici (OLTC)"}
            draft_src = str(draft.get("source", "main") or "main").lower()
            src_idx = source_opts.index(draft_src) if draft_src in source_opts else 0
            source = st.selectbox("Numune Kaynağı *", options=source_opts, index=src_idx, format_func=lambda x: source_labels[x])
        with c4:
            treat_opts = ["yok", "öncesi", "sonrası"]
            treat_labels = {"yok": "Normal İşletme (Treatmansız)", "öncesi": "Treatman Öncesi", "sonrası": "Treatman Sonrası (Degaze)"}
            draft_tr = str(draft.get("treatment_stage", "yok") or "yok").lower()
            tr_idx = treat_opts.index(draft_tr) if draft_tr in treat_opts else 0
            treatment_stage = st.selectbox("Treatman / Islah Durumu", options=treat_opts, index=tr_idx, format_func=lambda x: treat_labels[x])

        c5, c6 = st.columns(2)
        with c5:
            lab_sample_no = st.text_input("Lab Numune / Rapor No", value=draft.get("lab_sample_no", ""))
        with c6:
            temp_c = st.number_input("Yağ Sıcaklığı (°C)", value=float(draft.get("temp_c") or 20.0), step=1.0)

        c7, c8 = st.columns(2)
        with c7:
            receipt_date = st.text_input("Numune Kabul Tarihi", value=draft.get("receipt_date", ""), placeholder="YYYY-AA-GG")
        with c8:
            analysis_date = st.text_input("Analiz Tarihi", value=draft.get("analysis_date", ""), placeholder="YYYY-AA-GG")

        st.markdown("##### 💨 Gaz Konsantrasyonları (ppm)")
        st.caption("Tespit edilemeyen / algılama sınırı altı (BDL/ND) değerler için 0 giriniz.")

        # Ferah gaz giriş kutuları (3 sütunlu satırlar)
        g_r1 = st.columns(3)
        h2 = g_r1[0].number_input("H₂ (Hidrojen)", min_value=0.0, value=float(draft.get("h2") or 0.0), step=0.1, format="%.2f")
        ch4 = g_r1[1].number_input("CH₄ (Metan)", min_value=0.0, value=float(draft.get("ch4") or 0.0), step=0.1, format="%.2f")
        c2h6 = g_r1[2].number_input("C₂H₆ (Etan)", min_value=0.0, value=float(draft.get("c2h6") or 0.0), step=0.1, format="%.2f")

        g_r2 = st.columns(3)
        c2h4 = g_r2[0].number_input("C₂H₄ (Etilen)", min_value=0.0, value=float(draft.get("c2h4") or 0.0), step=0.1, format="%.2f")
        c2h2 = g_r2[1].number_input("C₂H₂ (Asetilen)", min_value=0.0, value=float(draft.get("c2h2") or 0.0), step=0.1, format="%.2f")
        co = g_r2[2].number_input("CO (Karbonmonoksit)", min_value=0.0, value=float(draft.get("co") or 0.0), step=1.0, format="%.2f")

        g_r3 = st.columns(3)
        co2 = g_r3[0].number_input("CO₂ (Karbondioksit)", min_value=0.0, value=float(draft.get("co2") or 0.0), step=10.0, format="%.2f")
        o2 = g_r3[1].number_input("O₂ (Oksijen)", min_value=0.0, value=float(draft.get("o2") or 0.0), step=50.0, format="%.2f")
        n2 = g_r3[2].number_input("N₂ (Azot)", min_value=0.0, value=float(draft.get("n2") or 0.0), step=100.0, format="%.2f")

        st.markdown("##### 🧪 Yağ Dielektrik & Fizikokimyasal Kalite (IEC 60422 — Opsiyonel)")
        q_r1 = st.columns(3)
        h2o = q_r1[0].number_input("Nem H₂O (ppm)", min_value=0.0, value=float(draft.get("h2o") or 0.0), step=1.0, format="%.2f", help="IEC 60422: 154 kV trafoda < 15 ppm iyi, > 25 ppm zayıf.")
        bdv_kv = q_r1[1].number_input("Delinme Gerilimi BDV (kV)", min_value=0.0, value=float(draft.get("bdv_kv") or 0.0), step=1.0, format="%.1f", help="IEC 60156: 154 kV trafoda > 50 kV iyi, < 40 kV kritik.")
        acidity_mg_koh = q_r1[2].number_input("Asitlik (mg KOH/g)", min_value=0.0, value=float(draft.get("acidity_mg_koh") or 0.0), step=0.01, format="%.3f", help="> 0.15 uyarı, > 0.30 filtrasyon/rejenerasyon gerekli.")

        q_r2 = st.columns(3)
        ift_mn_m = q_r2[0].number_input("IFT (mN/m)", min_value=0.0, value=float(draft.get("ift_mn_m") or 0.0), step=0.5, format="%.1f", help="Yüzeylerarası gerilim: < 28 uyarı, < 22 çamurlaşma riski.")
        tan_delta_90c = q_r2[1].number_input("Yağ Tan δ @ 90°C", min_value=0.0, value=float(draft.get("tan_delta_90c") or 0.0), step=0.005, format="%.4f", help="> 0.10 uyarı, > 0.20 kritik.")
        furan_2fal_ppb = q_r2[2].number_input("Furan 2-FAL (ppb)", min_value=0.0, value=float(draft.get("furan_2fal_ppb") or 0.0), step=5.0, format="%.1f", help="Kağıt (selüloz) yaşlanma göstergesi.")

        # Butonlar
        b1, b2 = st.columns([1, 1])
        with b1:
            submitted = st.form_submit_button("🔍 Analiz Et ve Sonuçları Göster", width="stretch")
        with b2:
            save_clicked = st.form_submit_button("💾 Veri Tabanına Kaydet", width="stretch")

    if submitted or save_clicked:
        sample_dict = {
            "trafo_id": trafo_id,
            "trafo_name": trafo_name,
            "plant": plant,
            "sample_date": sample_date.isoformat(),
            "receipt_date": receipt_date,
            "analysis_date": analysis_date,
            "source": source,
            "treatment_stage": treatment_stage,
            "lab": lab,
            "lab_sample_no": lab_sample_no,
            "temp_c": temp_c,
            "h2": h2,
            "ch4": ch4,
            "co": co,
            "co2": co2,
            "c2h6": c2h6,
            "c2h4": c2h4,
            "c2h2": c2h2,
            "o2": o2,
            "n2": n2,
            "h2o": h2o,
            "bdv_kv": bdv_kv,
            "acidity_mg_koh": acidity_mg_koh,
            "ift_mn_m": ift_mn_m,
            "tan_delta_90c": tan_delta_90c,
            "furan_2fal_ppb": furan_2fal_ppb,
            "dl_policy": "zero",
            # P0-5: form gönderimi açık kullanıcı onayıdır → doğrulanmış sayılır.
            "verified": True,
        }

        # Taslağı temizle veya güncelle
        st.session_state["dga_draft_sample"] = sample_dict

        if save_clicked:
            try:
                sid = upsert_sample(sample_dict, username=username)
                st.success(f"✅ Numune başarıyla kaydedildi! (ID: {sid[:8]}...)")
                # Taslağı temizle
                st.session_state.pop("dga_draft_sample", None)
                st.rerun()
            except Exception as e:
                st.error(f"❌ Numune kaydedilirken hata oluştu: {str(e)}")

        return sample_dict

    return draft if draft else None
