"""
DGA Rapor ve Veri İçe Aktarma Paneli UI Bileşeni
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu bileşen:
- PDF / OCR motoru ile laboratuvar raporunu okuma (3 matematiksel çapraz sağlama ile).
- Metin / Excel tablosu yapıştırarak gaz verisi aktarma.
- Verileri doğrudan Parquet'e yazmak yerine forma ön-doldurma (kullanıcı onayı zorunluluğu — Bölüm 8).
"""

from typing import Dict
import re
import pandas as pd
import streamlit as st
from services.dga_pdf_parser import parse_dga_pdf
from services.dga_service import upsert_sample, get_transformers_df


def _parse_pasted_text(text: str) -> Dict[str, float]:
    """Yapıştırılan metinden gaz ve değer ikililerini akıllıca çıkarır."""
    gases = {"h2": 0.0, "ch4": 0.0, "co": 0.0, "co2": 0.0, "c2h6": 0.0, "c2h4": 0.0, "c2h2": 0.0, "o2": 0.0, "n2": 0.0, "h2o": 0.0}
    lines = text.strip().split("\n")

    for line in lines:
        parts = re.split(r"[\t;|,]+", line.strip())
        if len(parts) >= 2:
            key_candidate = parts[0].strip().lower().replace("₂", "2").replace("₄", "4").replace("₆", "6")
            val_candidate = parts[-1].strip()
            # Temizle
            val_candidate = val_candidate.replace(".", "").replace(",", ".") if "," in val_candidate else val_candidate
            try:
                val = float(re.findall(r"[-+]?\d*\.\d+|\d+", val_candidate)[0])
                for g in gases.keys():
                    if g in key_candidate or key_candidate in g:
                        gases[g] = val
                        break
            except Exception:
                continue
    return gases


def render_import_panel(username: str = "İşletme Mühendisi"):
    """İçe aktarma sekmesi görünümü."""
    st.markdown("### 📥 DGA Rapor ve Veri İçe Aktarma")

    tabs = st.tabs(["📄 PDF Laboratuvar Raporu (OCR)", "📋 Metin / Excel Yapıştır", "📦 Toplu CSV İçe Aktar"])

    # --------------------------------------------------------------------------
    # 1. PDF / OCR
    # --------------------------------------------------------------------------
    with tabs[0]:
        st.markdown("#### Laboratuvar Test Raporu PDF Yükleme")
        st.caption("PDF raporu otomatik taranır, 9 gaz konsantrasyonu ve 3 matematiksel sağlama kontrol edilir.")

        uploaded_pdf = st.file_uploader("DGA PDF Raporu Seçiniz (Toreks veya eşdeğer)", type=["pdf"], key="dga_pdf_uploader")

        if uploaded_pdf:
            pdf_bytes = uploaded_pdf.read()

            with st.spinner("PDF ayrıştırılıyor ve OCR motoru ile taranıyor..."):
                try:
                    parsed_res = parse_dga_pdf(pdf_bytes)
                except Exception as e:
                    st.error(f"PDF ayrıştırılırken hata oluştu: {str(e)}")
                    parsed_res = None

            if parsed_res:
                if not parsed_res.get("success", False):
                    st.error(f"❌ Rapor ayrıştırılamadı: {parsed_res.get('message', 'Bilinmeyen hata')}")
                else:
                    samples = parsed_res.get("samples", [])
                    if not samples:
                        st.warning("⚠️ PDF analiz edildi ancak raporda DGA gaz numunesi tespit edilemedi.")
                    else:
                        ocr_info = "🔎 RapidOCR Motoru Kullanıldı" if parsed_res.get("ocr_used") else "📄 Dijital PDF Metni Okundu"
                        st.success(f"✅ Başarıyla **{len(samples)} adet numune** tespit edildi. ({ocr_info})")

                        for idx, sample in enumerate(samples):
                            meta = sample.get("metadata", {})
                            gases = sample.get("gases", {})
                            checks = sample.get("checks", {})
                            all_ok = sample.get("all_checks_passed", False)
                            stage_name = meta.get("treatment_stage", "yok")
                            plant_name = meta.get("plant") or "Belirtilmedi"
                            trafo_name = meta.get("trafo_name") or "Belirtilmedi"
                            exp_title = f"📋 Numune {idx+1}: {plant_name} — {trafo_name} (Analiz: {meta.get('analysis_date', '—')} | Treatman: {stage_name.upper()})"

                            with st.expander(exp_title, expanded=True):
                                # Üst Sağlama Özeti
                                if all_ok:
                                    st.success("🎯 **3/3 Matematiksel Sağlama Başarılı:** Okunan gazlar rapor sağlama toplamları ve TDCG ile %100 örtüşüyor!")
                                else:
                                    st.warning("⚠️ **Bazı Sağlamalar Uyuşmadı:** Değerleri forma aktardıktan sonra gözle kontrol edebilirsiniz.")

                                # Sağlama Kartları
                                sc1, sc2, sc3 = st.columns(3)
                                sc1.metric(
                                    "TDCG Sağlaması",
                                    f"{sample.get('calculated_tdcg', 0):.2f} ppm",
                                    delta="Eşleşti" if checks.get("tdcg_verified") else "Fark Var"
                                )
                                sc2.metric(
                                    "9 Gaz Toplamı",
                                    f"{sample.get('reported_total_dissolved_gas') or '—'}",
                                    delta="Eşleşti" if checks.get("total_gas_verified") else "Fark Var"
                                )
                                sc3.metric(
                                    "CO₂/CO Oranı",
                                    f"{sample.get('calculated_co2_co') or '—'}",
                                    delta="Eşleşti" if checks.get("co2_co_verified") else "Fark Var"
                                )

                                # Meta Bilgiler
                                st.markdown("##### 🔍 Rapordan Okunan Üst Bilgiler")
                                m1, m2, m3, m4 = st.columns(4)
                                m1.text_input("Santral / Tesis", value=meta.get("plant") or "", disabled=True, key=f"pdf_plant_{idx}")
                                m2.text_input("Trafo Adı", value=meta.get("trafo_name") or "", disabled=True, key=f"pdf_trafo_{idx}")
                                m3.text_input("Seri No", value=meta.get("serial_no") or "", disabled=True, key=f"pdf_serial_{idx}")
                                m4.text_input("Rapor / Numune No", value=meta.get("lab_sample_no") or "", disabled=True, key=f"pdf_lab_no_{idx}")

                                # Gaz Değerleri Önizleme
                                st.markdown("##### 🧪 Okunan Gaz Değerleri (ppm)")
                                df_preview = pd.DataFrame([gases]).rename(columns={
                                    "h2": "H₂", "ch4": "CH₄", "co": "CO", "co2": "CO₂",
                                    "c2h4": "C₂H₄", "c2h6": "C₂H₆", "c2h2": "C₂H₂",
                                    "o2": "O₂", "n2": "N₂", "h2o": "H₂O"
                                })
                                st.dataframe(df_preview, width="stretch", hide_index=True)

                                st.markdown("---")
                                if st.button(f"📋 Numune {idx+1}'i Analiz Formuna Aktar ve Düzenle", width="stretch", type="primary", key=f"transfer_btn_{idx}"):
                                    draft_obj = {
                                        "plant": meta.get("plant") or "",
                                        "trafo_name": meta.get("trafo_name") or "",
                                        "serial_no": meta.get("serial_no") or "",
                                        "lab_sample_no": meta.get("lab_sample_no") or "",
                                        "sample_date": meta.get("sample_date") or meta.get("analysis_date") or "",
                                        "receipt_date": meta.get("receipt_date") or "",
                                        "analysis_date": meta.get("analysis_date") or "",
                                        "lab": meta.get("lab") or "Toreks",
                                        "source": "main",
                                        "treatment_stage": stage_name,
                                        **gases
                                    }

                                    # Eşleşen trafo kontrolü
                                    df_all_tr = get_transformers_df()
                                    matched_id = None
                                    if not df_all_tr.empty:
                                        s_no = str(meta.get("serial_no") or "").strip()
                                        p_name = str(meta.get("plant") or "").strip().lower()
                                        t_name = str(meta.get("trafo_name") or "").strip().lower()
                                        if s_no and "serial_no" in df_all_tr.columns:
                                            m = df_all_tr[df_all_tr["serial_no"].astype(str).str.strip() == s_no]
                                            if not m.empty:
                                                matched_id = m.iloc[0]["trafo_id"]
                                        if not matched_id and p_name and t_name:
                                            m = df_all_tr[(df_all_tr["plant"].astype(str).str.lower() == p_name) & (df_all_tr["name"].astype(str).str.lower() == t_name)]
                                            if not m.empty:
                                                matched_id = m.iloc[0]["trafo_id"]
                                        if not matched_id and t_name:
                                            m = df_all_tr[df_all_tr["name"].astype(str).str.lower() == t_name]
                                            if not m.empty:
                                                matched_id = m.iloc[0]["trafo_id"]

                                    if matched_id:
                                        st.session_state["dga_selected_trafo_id"] = matched_id
                                        draft_obj["trafo_id"] = matched_id

                                    st.session_state["dga_draft_sample"] = draft_obj
                                    st.session_state["dga_target_tab"] = "🔍 Analiz & Teşhis"
                                    st.success("Veriler forma yüklendi! Analiz sekmesine yönlendiriliyorsunuz...")
                                    st.rerun()

    # --------------------------------------------------------------------------
    # 2. Metin / Excel Yapıştır
    # --------------------------------------------------------------------------
    with tabs[1]:
        st.markdown("#### Tablo / Metin Yapıştırma")
        st.caption("Excel'den veya laboratuvar raporundan kopyaladığınız satırları buraya yapıştırabilirsiniz.")

        pasted = st.text_area(
            "Gaz Değerleri Metni (Örn: 'H2 15.2' veya 'CH4 \t 45.0')",
            height=160,
            placeholder="H2\t15.2\nCH4\t34.1\nCO\t150.0\nCO2\t2400.0\nC2H4\t12.0\nC2H6\t8.0\nC2H2\t0.0"
        )

        if st.button("📥 Metni Çözümle ve Forma Aktar", width="stretch"):
            if pasted.strip():
                parsed_g = _parse_pasted_text(pasted)
                draft_obj = st.session_state.get("dga_draft_sample", {})
                draft_obj.update(parsed_g)
                st.session_state["dga_draft_sample"] = draft_obj
                st.session_state["dga_target_tab"] = "🔍 Analiz & Teşhis"
                st.success("Değerler çözümlendi ve forma aktarıldı!")
                st.rerun()
            else:
                st.warning("Lütfen metin giriniz.")

    # --------------------------------------------------------------------------
    # 3. Toplu CSV İçe Aktarma
    # --------------------------------------------------------------------------
    with tabs[2]:
        st.markdown("#### Toplu Geçmiş Veri (CSV) İçe Aktarma")
        st.caption("Eski DGA portalından veya arşiv sisteminden aldığınız CSV dosyasını Parquet veritabanına aktarın.")

        csv_file = st.file_uploader("DGA CSV Dosyası Yükleyin", type=["csv"], key="dga_csv_uploader")
        if csv_file:
            try:
                df_csv = pd.read_csv(csv_file)
                st.write(f"Yüklenen Satır Sayısı: {len(df_csv)}")
                st.dataframe(df_csv.head(5), width="stretch")

                if st.button("🚀 Verileri Veritabanına Yaz", type="primary"):
                    imported_count = 0
                    for _, row in df_csv.iterrows():
                        r_dict = row.to_dict()
                        try:
                            upsert_sample(r_dict, username=username)
                            imported_count += 1
                        except Exception:
                            continue
                    st.success(f"{imported_count} adet numune başarıyla veritabanına eklendi!")
                    st.rerun()
            except Exception as e:
                st.error(f"CSV okunurken hata: {str(e)}")
