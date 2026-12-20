"""
Varlık ve Ana Veri Merkezi — 7. Parametre & Açılır Liste Sözlüğü (Master Lookup Matrix)
Tüm modül ve formlardaki açılır listeleri (Temsilcilikler, Santraller, Roller, Türbin/Gearbox/Trafo Markaları vb.)
tek bir Excel benzeri çok sütunlu tablodan yönetin.
"""
from __future__ import annotations

import io
from typing import Dict, List

import pandas as pd
import streamlit as st

from theme import inject_corporate_css, render_page_header, render_section_header
from services.master_asset_service import ensure_master_assets_seeded
from repositories import master_asset_repo as repo
from utils.role_manager import can_edit_master_assets
from utils.state_manager import dataframe_content_hash
from audit_logger import log_activity


_CATEGORY_GROUPS: Dict[str, List[str]] = {
    "Tümü (Tüm Sütunlar)": [],
    "👷 Personel & İdari": ["Temsilcilikler", "Santraller", "Roller", "Unvanlar"],
    "🌀 Türbin & RES": ["Türbin Markaları", "Türbin Modelleri", "Türbin Kapasiteleri (kW)", "Hub Yükseklikleri (m)"],
    "⚙️ Alt Komponentler (Gearbox / Jeneratör / Kanat)": ["Gearbox Markaları", "Gearbox Modelleri", "Jeneratör Markaları", "Kanat Modelleri"],
    "⚡ Trafo & Şalt": ["Trafo Markaları", "Şalt Markaları"],
}


def render():
    inject_corporate_css()
    render_page_header(
        "Parametre & Açılır Liste Sözlüğü",
        "Tüm formlar ve tablolardaki açılır liste seçeneklerini tek bir çok sütunlu ana tablodan yönetin",
        "📋",
    )

    ensure_master_assets_seeded()
    user = st.session_state.get("user", {}) or {}
    username = user.get("username", "sistem")
    can_edit = can_edit_master_assets(user.get("role", ""), username=username)

    if not can_edit:
        st.info("🔒 Salt-okunur moddasınız. Sözlük düzenleme yetkisi Admin Paneli üzerinden verilebilir.")

    all_cats = repo.list_lookup_categories()

    c_g1, c_g2 = st.columns([1.8, 1.2])
    with c_g1:
        sel_group = st.selectbox("Sütun Grubu / Görünüm", list(_CATEGORY_GROUPS.keys()), key="lkp_group_sel")
    with c_g2:
        if sel_group == "Tümü (Tüm Sütunlar)":
            visible_cats = all_cats
        else:
            preset = _CATEGORY_GROUPS[sel_group]
            visible_cats = [c for c in preset if c in all_cats] or all_cats
        custom_cats = st.multiselect(
            "Gösterilecek Sütunlar (İsteğe bağlı daralt)",
            options=all_cats,
            default=visible_cats,
            key=f"lkp_cols_{sel_group}",
        )

    active_cats = custom_cats or all_cats
    df_matrix = repo.get_lookup_matrix_df(categories=active_cats)

    render_section_header(
        "📊 Merkezi Açılır Liste Matrisi",
        f"{len(active_cats)} bağımsız parametre sütunu — her sütuna alt alta değer ekleyebilir, hücreleri düzenleyebilirsiniz",
    )

    if not can_edit:
        st.dataframe(df_matrix, width="stretch", hide_index=True, height=480)
    else:
        edited_matrix = st.data_editor(
            df_matrix,
            width="stretch",
            hide_index=True,
            num_rows="dynamic",
            height=480,
            key=f"lkp_editor_{'_'.join(active_cats[:4])}_{len(active_cats)}",
        )

        col_s1, col_s2 = st.columns([2, 1])
        with col_s1:
            if st.button("💾 Parametre Sözlüğünü Kaydet", type="primary", width="stretch", key="lkp_save_btn"):
                counts = repo.save_lookup_matrix_df(edited_matrix, username=username)
                log_activity(
                    "Varlık ve Ana Veri Merkezi",
                    "Parametre Sözlüğü",
                    "Sözlük",
                    "✏️ Sözlük Güncelleme",
                    f"{len(counts)} parametre sütunu güncellendi.",
                )
                st.success(f"✅ {len(counts)} sütun kaydedildi! Tüm ekranlardaki açılır listeler artık güncel değerlerden besleniyor.")
                st.rerun()
        with col_s2:
            _lkp_sig = (
                int(len(df_matrix)),
                tuple(df_matrix.columns.tolist()),
                dataframe_content_hash(df_matrix),
            )
            _lkp_ready = st.session_state.get("_lkp_xlsx_payload")
            if _lkp_ready is not None and _lkp_ready[0] == _lkp_sig:
                st.download_button(
                    "📥 Matrisi Excel İndir (.xlsx)",
                    data=_lkp_ready[1],
                    file_name="Parametre_Acilir_Liste_Sozlugu.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    width="stretch",
                    key="lkp_dl_xlsx",
                )
            elif st.button("📊 Matris Excel'ini Hazırla", width="stretch", key="lkp_prep_xlsx"):
                buf = io.BytesIO()
                with pd.ExcelWriter(buf, engine="openpyxl") as writer:
                    df_matrix.to_excel(writer, index=False, sheet_name="ParametreSozlugu")
                st.session_state["_lkp_xlsx_payload"] = (_lkp_sig, buf.getvalue())
                st.rerun()

        with st.expander("➕ Yeni Parametre Sütunu (Kategori) Ekle veya Excel'den Matris Yükle", expanded=False):
            nc1, nc2, nc3 = st.columns([1.5, 2.0, 1.0])
            with nc1:
                new_cat = st.text_input("Yeni Sütun Adı*", placeholder="Örn: Kanat Üreticileri", key="lkp_new_cat")
            with nc2:
                new_vals_raw = st.text_input("Başlangıç Değerleri (virgülle ayırın)", placeholder="LM Wind Power, TPI Composites, Vestas", key="lkp_new_vals")
            with nc3:
                st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
                if st.button("➕ Sütun Ekle", type="primary", width="stretch", key="lkp_add_cat_btn"):
                    vals = [v.strip() for v in new_vals_raw.split(",") if v.strip()]
                    if not new_cat.strip() or not vals:
                        st.warning("Sütun adı ve en az 1 başlangıç değeri girin.")
                    else:
                        added = repo.upsert_lookup_values(new_cat.strip(), vals, username=username)
                        log_activity("Varlık ve Ana Veri Merkezi", "Parametre Sözlüğü", new_cat.strip(), "➕ Yeni Sütun", f"{new_cat.strip()} ({added} değer)")
                        st.success(f"✅ `{new_cat.strip()}` sütunu {added} değerle eklendi.")
                        st.rerun()

            up_xl = st.file_uploader("Doldurulmuş Parametre Matrisi Excel Yükle (.xlsx)", type=["xlsx"], key="lkp_up_xl")
            if up_xl is not None:
                try:
                    df_up = pd.read_excel(io.BytesIO(up_xl.getvalue()))
                except Exception as exc:
                    st.error(f"❌ Excel okunamadı: {exc}")
                    df_up = None
                if df_up is not None:
                    if df_up.empty or len(df_up.columns) == 0:
                        st.warning("Yüklenen Excel boş veya sütun içermiyor; işlem yapılmadı.")
                    else:
                        st.caption(f"Önizleme: {len(df_up)} satır × {len(df_up.columns)} sütun — {', '.join([str(c) for c in df_up.columns[:12]])}")
                        st.dataframe(df_up.head(10), width="stretch", hide_index=True)
                        _confirm_xl = st.checkbox("Önizlemeyi kontrol ettim, sözlüğe işlemek istiyorum", key="lkp_confirm_xl")
                        if st.button("🚀 Excel Matrisini Sözlüğe İşle", width="stretch", key="lkp_commit_xl", disabled=not _confirm_xl):
                            try:
                                counts = repo.save_lookup_matrix_df(df_up, username=username)
                                log_activity("Varlık ve Ana Veri Merkezi", "Parametre Sözlüğü", "Excel", "📥 Sözlük Excel Yükleme", f"{len(counts)} sütun yüklendi.")
                                st.success(f"✅ Excel'den {len(counts)} parametre sütunu güncellendi.")
                                st.rerun()
                            except Exception as exc:
                                st.error(f"❌ Sözlüğe işlenemedi: {exc}")


if __name__ == "__main__":
    render()
