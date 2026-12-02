"""
Varlık ve Ana Veri Merkezi — 5. Toplu Excel Şablonu & İçe Aktarım
"""
import streamlit as st

from theme import inject_corporate_css, render_page_header, render_section_header
from services.master_asset_service import (
    ensure_master_assets_seeded,
    TEMPLATE_COLUMNS,
    build_excel_template,
    import_excel_bulk,
)
from utils.role_manager import can_edit_master_assets
from audit_logger import log_activity


def render():
    inject_corporate_css()
    render_page_header(
        "Toplu Excel Aktarım & Şablonlar",
        "Santral, türbin, güç trafosu, açık/kapalı şalt ekipmanları ve personel kayıtlarını Excel ile toplu dışa/içe aktarın",
        "📥",
    )

    ensure_master_assets_seeded()
    user = st.session_state.get("user", {}) or {}
    username = user.get("username", "sistem")
    can_edit = can_edit_master_assets(user.get("role", ""), username=username)

    entity_type = st.selectbox("Varlık Kategorisi Seçiniz:", list(TEMPLATE_COLUMNS.keys()), key="ma_bulk_entity")
    st.caption(f"Şablon sütunları: `{', '.join(TEMPLATE_COLUMNS[entity_type])}`")

    c1, c2 = st.columns(2)
    with c1:
        render_section_header("1️⃣ Excel Şablonu / Mevcut Veriyi İndir")
        inc_existing = st.checkbox("Mevcut kayıtları şablon içine doldur (toplu güncelleme için)", value=True, key="ma_inc_ex")
        xl_bytes = build_excel_template(entity_type, include_existing=inc_existing)
        st.download_button(
            label=f"📥 {entity_type} Excel Şablonunu İndir (.xlsx)",
            data=xl_bytes,
            file_name=f"AnaVeri_{entity_type.split()[0]}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
        )

    with c2:
        render_section_header("2️⃣ Doldurulmuş Excel'i Sisteme Aktar")
        if not can_edit:
            st.warning("🔒 Toplu içe aktarım için **Varlık & Ana Veri Düzenleme Yetkisi** gereklidir.")
        else:
            up_file = st.file_uploader(f"{entity_type} Excel Dosyasını Seçin (.xlsx)", type=["xlsx"], key="ma_bulk_up")
            if up_file is not None:
                if st.button(f"🚀 {entity_type} Verilerini Veritabanına İşle", type="primary", width="stretch", key="ma_bulk_commit"):
                    with st.spinner("Excel satırları doğrulanıyor ve kaydediliyor..."):
                        ok_n, errs = import_excel_bulk(entity_type, up_file.getvalue(), username=username)
                    if ok_n > 0:
                        log_activity("Varlık ve Ana Veri Merkezi", "Toplu Aktarım", entity_type, "📥 Toplu İçe Aktarım", f"{ok_n} adet {entity_type} kaydı Excel'den aktarıldı.")
                        st.success(f"✅ **{ok_n}** kayıt başarıyla eklendi / güncellendi!")
                    if errs:
                        st.error(f"⚠️ {len(errs)} satırda hata oluştu:")
                        for e in errs[:15]:
                            st.write(f"- {e}")


if __name__ == "__main__":
    render()
