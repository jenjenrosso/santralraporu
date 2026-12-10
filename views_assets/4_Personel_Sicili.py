"""
Varlık ve Ana Veri Merkezi — 4. Personel & Temsilcilik Sicili
"""
import pandas as pd
import streamlit as st

from theme import inject_corporate_css, render_page_header
from services.master_asset_service import ensure_master_assets_seeded
from repositories import master_asset_repo as repo
from utils.role_manager import can_edit_master_assets, STANDARD_ROLES
from audit_logger import log_activity


def render():
    inject_corporate_css()
    render_page_header(
        "Personel & Temsilcilik Sicili",
        "Saha ve merkez personel bilgileri, iletişim, görev/unvan ve İSG / Çevre / IT temsilcilik atamaları",
        "👷",
    )

    ensure_master_assets_seeded()
    user = st.session_state.get("user", {}) or {}
    username = user.get("username", "sistem")
    can_edit = can_edit_master_assets(user.get("role", ""), username=username)
    from utils.role_manager import filter_authorized_plants, filter_df_by_authorized_plants, has_all_plants_access, is_plant_authorized
    can_see_all = bool(has_all_plants_access())

    df_p = repo.list_plants()
    fallback_plants = df_p["plant_id"].tolist() if not df_p.empty else []
    lookup_plants = filter_authorized_plants(repo.get_lookup_options("Santraller", fallback=fallback_plants))
    plant_ids = (["Tümü"] + lookup_plants) if can_see_all else lookup_plants
    if not plant_ids:
        st.warning("Yetkili olduğunuz santral bulunamadı.")
        return
    rep_catalog = repo.get_lookup_options("Temsilcilikler", fallback=repo.list_representative_types())
    role_options = repo.get_lookup_options("Roller", fallback=STANDARD_ROLES)

    fc1, fc2 = st.columns(2)
    with fc1:
        sel_p = st.selectbox("Santral Filtresi:", plant_ids, key="ma_per_fp", disabled=(not can_see_all and len(plant_ids) <= 1))
    with fc2:
        q = st.text_input("Personel / E-Posta / Temsilcilik Ara:", placeholder="Ad, e-posta, İSG...", key="ma_per_q")

    df_per = filter_df_by_authorized_plants(repo.list_personnel(None if (can_see_all and sel_p == "Tümü") else sel_p), "plant_id")
    if q and not df_per.empty:
        ql = q.strip().lower()
        df_per = df_per[
            df_per["full_name"].astype(str).str.lower().str.contains(ql, na=False)
            | df_per["email"].astype(str).str.lower().str.contains(ql, na=False)
            | df_per["representatives"].astype(str).str.lower().str.contains(ql, na=False)
            | df_per["role"].astype(str).str.lower().str.contains(ql, na=False)
        ]

    st.caption(f"Listelenen personel sayısı: **{len(df_per)}**" + (" — *Tablodaki temsilcilik ve durum hücrelerine tıklayarak doğrudan düzenleyebilirsiniz.*" if can_edit else ""))

    if df_per.empty:
        st.info("Bu filtrede kayıtlı personel bulunamadı.")
    elif not can_edit:
        st.dataframe(df_per.drop(columns=["person_id"], errors="ignore"), width="stretch", hide_index=True)
    else:
        # Hücre içi doğrudan düzenleme: MultiselectColumn için temsilcilikleri listeye çevir
        df_ed = df_per.copy().reset_index(drop=True)
        existing_reps = set(rep_catalog)
        rep_lists = []
        for val in df_ed["representatives"].fillna("").astype(str):
            items = [x.strip() for x in val.split(",") if x.strip()]
            existing_reps.update(items)
            rep_lists.append(items)
        df_ed["representatives"] = rep_lists
        all_rep_options = sorted(existing_reps)

        visible_cols = [
            "full_name", "plant_id", "role", "title", "email", "phone",
            "representatives", "status", "notes", "updated_by", "updated_at",
        ]
        df_view = df_ed[visible_cols].copy()

        edited_df = st.data_editor(
            df_view,
            width="stretch",
            hide_index=True,
            key="ma_per_editor",
            disabled=["full_name", "updated_by", "updated_at"],
            column_config={
                "full_name": st.column_config.TextColumn("Ad Soyad"),
                "plant_id": st.column_config.SelectboxColumn("Sorumlu Saha", options=lookup_plants),
                "role": st.column_config.SelectboxColumn("Rol", options=role_options),
                "title": st.column_config.TextColumn("Unvan"),
                "email": st.column_config.TextColumn("E-Posta"),
                "phone": st.column_config.TextColumn("Telefon"),
                "representatives": st.column_config.MultiselectColumn(
                    "Temsilcilikler",
                    help="Hücreye tıklayıp listeden bir veya birden fazla temsilcilik seçin",
                    options=all_rep_options,
                ),
                "status": st.column_config.SelectboxColumn("Durum", options=["Aktif", "Pasif"]),
                "notes": st.column_config.TextColumn("Notlar"),
                "updated_by": st.column_config.TextColumn("Güncelleyen"),
                "updated_at": st.column_config.TextColumn("Güncelleme"),
            },
        )

        # Değişen satırları tespit et ve tek tıkla kaydet
        changed_indices = []
        for idx in range(len(df_view)):
            orig_row = df_view.iloc[idx]
            new_row = edited_df.iloc[idx]
            for col in ["plant_id", "role", "title", "email", "phone", "representatives", "status", "notes"]:
                v1 = orig_row[col]
                v2 = new_row[col]
                if col == "representatives":
                    if sorted(v1 or []) != sorted(v2 or []):
                        changed_indices.append(idx)
                        break
                elif str(v1 or "") != str(v2 or ""):
                    changed_indices.append(idx)
                    break

        if changed_indices:
            if st.button(f"💾 Değiştirilen {len(changed_indices)} Personel Kaydını Kaydet", type="primary", width="stretch", key="ma_per_save_edits"):
                _blocked_per = sorted({str(edited_df.iloc[idx]["plant_id"] or "") for idx in changed_indices if not is_plant_authorized(edited_df.iloc[idx]["plant_id"])})
                if _blocked_per:
                    st.error(f"Bu santraller için kayıt yetkiniz yok: {', '.join(_blocked_per)}")
                else:
                    for idx in changed_indices:
                        r_orig = df_ed.iloc[idx]
                        r_new = edited_df.iloc[idx]
                        reps_val = r_new["representatives"]
                        if isinstance(reps_val, list):
                            reps_str = ", ".join(str(x).strip() for x in reps_val if str(x).strip())
                        else:
                            reps_str = str(reps_val or "").strip()
                        if not is_plant_authorized(r_orig.get("plant_id")) or not is_plant_authorized(r_new["plant_id"]):
                            continue
                        repo.upsert_personnel(
                            {
                                "person_id": r_orig["person_id"],
                                "full_name": r_orig["full_name"],
                                "username": r_orig.get("username", ""),
                                "plant_id": r_new["plant_id"],
                                "title": r_new["title"],
                                "role": r_new["role"],
                                "email": r_new["email"],
                                "phone": r_new["phone"],
                                "representatives": reps_str,
                                "status": r_new["status"],
                                "notes": r_new["notes"],
                            },
                            username=username,
                        )
                    log_activity("Varlık ve Ana Veri Merkezi", "Personel Sicili", "Personel", "✏️ Tablo Güncelleme", f"{len(changed_indices)} personel kaydı tablo üzerinden güncellendi.")
                    st.success(f"✅ {len(changed_indices)} personel kaydı güncellendi.")
                    st.rerun()

    if can_edit:
        with st.expander("📋 Temsilcilik Listesini Yönet (Listeye Yeni Temsilcilik Ekle / Çıkar)", expanded=False):
            c_new1, c_new2 = st.columns([3, 1])
            with c_new1:
                new_rep = st.text_input("Yeni Temsilcilik Adı", placeholder="Örn: Yüksek Gerilim İşletme Sorumlusu", key="ma_new_rep_name")
            with c_new2:
                st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
                if st.button("➕ Listeye Ekle", type="primary", width="stretch", key="ma_add_rep_btn"):
                    try:
                        repo.add_representative_type(new_rep, username=username)
                        st.success(f"✅ `{new_rep}` listeye eklendi.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Hata: {exc}")

            if rep_catalog:
                d1, d2 = st.columns([3, 1])
                with d1:
                    del_rep = st.selectbox("Listeden Kaldırılacak Temsilcilik", rep_catalog, key="ma_del_rep_sel")
                with d2:
                    st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
                    _arm_del = st.checkbox("Silme işlemini onayla", key="ma_del_rep_confirm")
                    if st.button("🗑️ Kaldır", width="stretch", key="ma_del_rep_btn", disabled=not _arm_del):
                        try:
                            ok = repo.delete_representative_type(del_rep)
                        except Exception as exc:
                            st.error(f"Hata: {exc}")
                        else:
                            if ok:
                                st.warning(f"🗑️ `{del_rep}` listeden kaldırıldı.")
                                st.rerun()
                            else:
                                st.warning(f"`{del_rep}` bulunamadı; işlem yapılmadı.")

        with st.expander("➕ Yeni Personel Ekle", expanded=False):
            with st.form("ma_person_form"):
                c1, c2, c3 = st.columns(3)
                full_name = c1.text_input("Ad Soyad *")
                uname = c2.text_input("Kullanıcı Adı (Opsiyonel)")
                p_plant = c3.selectbox("Sorumlu Saha *", lookup_plants if lookup_plants else ["—"], disabled=(not can_see_all and len(lookup_plants) <= 1))

                c4, c5, c6 = st.columns(3)
                role = c4.selectbox("Rol / Pozisyon", role_options)
                title = c5.text_input("Unvan", placeholder="Örn: Şef Teknisyen, İşletme Mühendisi")
                status = c6.selectbox("Durum", ["Aktif", "Pasif"])

                c7, c8, c9 = st.columns(3)
                email = c7.text_input("Kurumsal E-Posta", placeholder="ad.soyad@borusanenbwenerji.com")
                phone = c8.text_input("Telefon", placeholder="05xx xxx xx xx")
                reps = c9.multiselect("Temsilcilikler", rep_catalog)

                notes = st.text_input("Notlar")
                if st.form_submit_button("💾 Personel Kaydını Kaydet", type="primary", width="stretch"):
                    if not is_plant_authorized(p_plant):
                        st.error("Bu santral için kayıt yetkiniz yok.")
                    else:
                        try:
                            repo.upsert_personnel({
                                "full_name": full_name,
                                "username": uname,
                                "plant_id": p_plant,
                                "title": title or role,
                                "role": role,
                                "email": email,
                                "phone": phone,
                                "representatives": ", ".join(reps),
                                "status": status,
                                "notes": notes,
                            }, username=username)
                            log_activity("Varlık ve Ana Veri Merkezi", "Personel Sicili", "Personel", "➕ Veri Ekleme", f"Personel kaydedildi: {full_name} ({p_plant})", saha=p_plant)
                            st.success(f"✅ `{full_name}` kaydedildi.")
                            st.rerun()
                        except Exception as exc:
                            st.error(f"❌ Hata: {exc}")


if __name__ == "__main__":
    render()
