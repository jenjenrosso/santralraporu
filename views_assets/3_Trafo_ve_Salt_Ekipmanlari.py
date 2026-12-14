"""
Varlık ve Ana Veri Merkezi — 3. Güç Trafoları & Açık/Kapalı Şalt Ekipmanları
"""
import pandas as pd
import streamlit as st

from theme import inject_corporate_css, render_page_header
from services.master_asset_service import (
    ensure_master_assets_seeded,
    sync_transformer_to_dga,
    SUBSTATION_BAY_TYPES,
    SUBSTATION_ASSET_TYPES,
)
from repositories import master_asset_repo as repo
from utils.role_manager import can_edit_master_assets
from audit_logger import log_activity


_SUB_ASSET_PROFILES = {
    "Akım Trafosu (CT)": {
        "tag_ph": "Örn: 154-CT-R, H04-CT-S",
        "brand_ph": "Örn: ABB IMB 170, Arteche CA-170, Esitaş",
        "kv_ph": "Örn: 154 kV / 33 kV",
        "ratio_label": "Çevirme Oranı & Çekirdek Sınıfı",
        "ratio_ph": "Örn: 600-300/1-1-1 A (0.2S / 5P20)",
        "ins_label": "İzolasyon Tipi",
        "ins_options": ["Yağlı", "SF6 Gazlı", "Kuru / Epoksi", "Diğer"],
    },
    "Gerilim Trafosu (VT / CVT)": {
        "tag_ph": "Örn: 154-CVT-R, BARA-VT-T",
        "brand_ph": "Örn: ABB CPB 170, Trench, Esitaş",
        "kv_ph": "Örn: 154 kV / 33 kV",
        "ratio_label": "Çevirme Oranı & Doğruluk Sınıfı",
        "ratio_ph": "Örn: 154/√3 kV / 100/√3 V (0.2 / 3P)",
        "ins_label": "VT / İzolasyon Tipi",
        "ins_options": ["CVT (Kapasitif)", "Endüktif (Yağlı)", "SF6 Gazlı", "Kuru / Epoksi", "Diğer"],
    },
    "Kesici (SF6 / Vakum)": {
        "tag_ph": "Örn: 154-CB-TR1, H04-CB",
        "brand_ph": "Örn: ABB LTB 170D1/B, Siemens 3AP1FG, Schneider",
        "kv_ph": "Örn: 154 kV / 36 kV",
        "ratio_label": "Anma Akımı & Kesme Kapasitesi",
        "ratio_ph": "Örn: 2000 A / 40 kA (3 sn)",
        "ins_label": "Kesme Ortamı",
        "ins_options": ["SF6 Gazlı", "Vakum", "Hava", "Diğer"],
    },
    "Ayırıcı / Topraklama Bıçağı": {
        "tag_ph": "Örn: 154-DS-HAT, 154-ES-BARA",
        "brand_ph": "Örn: Hapam, Siemens, Elimsan",
        "kv_ph": "Örn: 154 kV / 36 kV",
        "ratio_label": "Anma Akımı & Kısa Süreli Akım",
        "ratio_ph": "Örn: 1250 A / 31.5 kA",
        "ins_label": "Tahrik / Mekanizma Tipi",
        "ins_options": ["Motorlu", "Manuel", "Pnömatik", "Diğer"],
    },
    "Parafudr (Surge Arrester)": {
        "tag_ph": "Örn: 154-LA-TR1-R, 33-LA-H02",
        "brand_ph": "Örn: ABB PEXLIM Q, Siemens 3EQ, Tridelta",
        "kv_ph": "Örn: 154 kV / 36 kV",
        "ratio_label": "MCOV / Ur & Deşarj Sınıfı",
        "ratio_ph": "Örn: Ur=144 kV, MCOV=115 kV, 10 kA Sınıf 3",
        "ins_label": "Gövde / İzolasyon Tipi",
        "ins_options": ["Polimer / Silikon (ZnO)", "Porselen (ZnO)", "GIS Metal Muhafazalı", "Diğer"],
    },
    "110V DC Akü & Redresör": {
        "tag_ph": "Örn: 110VDC-RED1, 110VDC-AKU1",
        "brand_ph": "Örn: Inform, Benning, Hoppecke, Mutlu",
        "kv_ph": "Örn: 110V DC / 48V DC",
        "ratio_label": "Kapasite (Ah) & Hücre / Çıkış Akımı",
        "ratio_ph": "Örn: 200 Ah / 86 Hücre / 50 A Redresör",
        "ins_label": "Akü / Sistem Tipi",
        "ins_options": ["VRLA (Bakımsız Kuru)", "Ni-Cd", "OPzS (Sulu)", "Redresör Ünitesi", "Diğer"],
    },
    "Koruma Rölesi": {
        "tag_ph": "Örn: RLY-87T-TR1, H04-REF615",
        "brand_ph": "Örn: ABB REL670 / REF615, Siemens Siprotec 7SJ82",
        "kv_ph": "Örn: 110V DC Besleme",
        "ratio_label": "ANSI Koruma Fonksiyon Kodları",
        "ratio_ph": "Örn: 87T / 50-51 / 50N-51N / 21 / 67",
        "ins_label": "Haberleşme Protokolü",
        "ins_options": ["IEC 61850", "Modbus RTU/TCP", "DNP3", "IEC 60870-5-104", "Bağımsız / Diğer"],
    },
    "İç İhtiyaç / Topraklama Trafosu": {
        "tag_ph": "Örn: 33-AUX-TR1, ZN-TOP-TR1",
        "brand_ph": "Örn: Astor, Best, Ulusoy, Beta",
        "kv_ph": "Örn: 33/0.4 kV veya 33 kV Zigzag",
        "ratio_label": "Anma Gücü (kVA) & Vektör Grubu",
        "ratio_ph": "Örn: 250 kVA (Dyn11) / ZNyn11",
        "ins_label": "İzolasyon Tipi",
        "ins_options": ["Yağlı (Hermetik)", "Yağlı (Genleşme Depolu)", "Kuru / Reçine Döküm", "Diğer"],
    },
    "Diğer Şalt Ekipmanı": {
        "tag_ph": "Örn: 154-WAVETRAP-1, BARA-MESNET",
        "brand_ph": "Örn: Marka / Model",
        "kv_ph": "Örn: 154 kV / 33 kV",
        "ratio_label": "Teknik Değer / Anma Kapasitesi",
        "ratio_ph": "Örn: Nominal akım / güç / kapasite",
        "ins_label": "İzolasyon / Yapı Tipi",
        "ins_options": ["SF6 Gazlı", "Yağlı", "Kuru / Epoksi", "Porselen / Polimer", "Diğer"],
    },
}


def render():
    inject_corporate_css()
    render_page_header(
        "Güç Trafoları & Şalt Ekipmanları (AIS / GIS)",
        "Ana/tali güç trafoları etiket sicili (DGA & Termal ortak anahtarı) ve 154/33 kV CT, VT/CVT, Kesici, Parafudr, 110V DC envanteri",
        "⚡",
    )

    ensure_master_assets_seeded()
    user = st.session_state.get("user", {}) or {}
    username = user.get("username", "sistem")
    can_edit = can_edit_master_assets(user.get("role", ""), username=username)
    from utils.role_manager import filter_df_by_authorized_plants, has_all_plants_access, is_plant_authorized
    can_see_all = bool(has_all_plants_access())

    df_p = filter_df_by_authorized_plants(repo.list_plants(), "plant_id")
    plant_ids = df_p["plant_id"].tolist() if not df_p.empty else []

    from theme import render_horizontal_tabs as _trs_htabs
    _trs_tab_labels = ["⚡ Güç Trafoları Sicili", "🔌 Açık / Kapalı Şalt Ekipmanları (CT / VT / Kesici / DC)"]
    _active_trs_tab = _trs_htabs(_trs_tab_labels, key="assets_trafo_salt_tab")
    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    # ------------------------------------------------------------------
    # TAB 1: GÜÇ TRAFOLARI
    # ------------------------------------------------------------------
    if _active_trs_tab == _trs_tab_labels[0]:
        _tr_opts = (["Tümü"] + plant_ids) if can_see_all else plant_ids
        if not _tr_opts:
            st.warning("Yetkili olduğunuz santral bulunamadı.")
            return
        sel_p_tr = st.selectbox("Santral Filtresi:", _tr_opts, key="ma_tr_fp", disabled=(not can_see_all and len(_tr_opts) <= 1))
        df_tr = filter_df_by_authorized_plants(repo.list_transformers(None if (can_see_all and sel_p_tr == "Tümü") else sel_p_tr), "plant_id")
        st.caption(f"Kayıtlı trafo sayısı: **{len(df_tr)}** *(DGA ve Trafo Termal İzleme bu sicilden beslenir)*")
        st.dataframe(df_tr.drop(columns=["trafo_id"], errors="ignore"), width="stretch", hide_index=True)

        if can_edit:
            with st.expander("➕ Güç Trafosu Ekle / Etiket Bilgisi Güncelle", expanded=False):
                tr_opts = ["+ Yeni Trafo"] + [
                    f"{r['plant_id']} — {r['name']}" for _, r in df_tr.iterrows()
                ] if not df_tr.empty else ["+ Yeni Trafo"]
                sel_tr_lbl = st.selectbox("Düzenlenecek Trafo:", tr_opts, key="ma_tr_sel")
                cur = {}
                if sel_tr_lbl != "+ Yeni Trafo" and not df_tr.empty:
                    idx_m = tr_opts.index(sel_tr_lbl) - 1
                    cur = df_tr.iloc[idx_m].to_dict()

                with st.form("ma_trafo_form"):
                    c1, c2, c3 = st.columns(3)
                    p_idx = plant_ids.index(cur["plant_id"]) if cur.get("plant_id") in plant_ids else 0
                    tr_plant = c1.selectbox("Santral *", plant_ids or [""], index=p_idx if plant_ids else 0, disabled=(not can_see_all and len(plant_ids) <= 1))
                    tr_name = c2.text_input("Trafo Adı *", value=str(cur.get("name") or ""), placeholder="Örn: TR-1, TR-Ana")
                    roles = ["Ana Güç Trafosu", "Yardımcı / Tali Trafo", "İç İhtiyaç Trafosu", "Topraklama Trafosu"]
                    cur_r = str(cur.get("role") or roles[0])
                    tr_role = c3.selectbox("Görevi", roles, index=roles.index(cur_r) if cur_r in roles else 0)

                    c4, c5, c6 = st.columns(3)
                    tr_brand = c4.text_input("Marka / Üretici", value=str(cur.get("brand") or ""), placeholder="Örn: BEST, Astor, Siemens")
                    tr_serial = c5.text_input("Seri No", value=str(cur.get("serial_no") or ""))
                    tr_year = c6.number_input("İmalat Yılı", min_value=0, max_value=2035, value=int(cur["mfg_year"]) if pd.notna(cur.get("mfg_year")) else 0, step=1)

                    c7, c8, c9, c10 = st.columns(4)
                    tr_mva = c7.number_input("Anma Gücü (MVA)", min_value=0.0, max_value=500.0, value=float(cur["rated_mva"]) if pd.notna(cur.get("rated_mva")) else 0.0, step=1.0, format="%.2f")
                    tr_kv = c8.text_input("Gerilim (kV)", value=str(cur.get("voltage_kv") or "154/33 kV"))
                    tr_vec = c9.text_input("Vektör Grubu", value=str(cur.get("vector_group") or ""), placeholder="YNd11")
                    tr_cool = c10.text_input("Soğutma Sınıfı", value=str(cur.get("cooling_type") or ""), placeholder="ONAN/ONAF")

                    c11, c12, c13, c14 = st.columns(4)
                    tr_uk = c11.number_input("Kısa Devre %Uk", min_value=0.0, max_value=30.0, value=float(cur["uk_percent"]) if pd.notna(cur.get("uk_percent")) else 0.0, step=0.1)
                    tr_oltc = c12.text_input("OLTC Tipi", value=str(cur.get("oltc_type") or ""), placeholder="MR Vacutap")
                    tr_taps = c13.number_input("Kademe Sayısı", min_value=0, max_value=50, value=int(cur["oltc_taps"]) if pd.notna(cur.get("oltc_taps")) else 0, step=1)
                    tr_tkey = c14.text_input("Termal CSV Anahtarı", value=str(cur.get("thermal_plant_key") or ""), placeholder="Örn: Bandirma, Kiyikoy Tr1")

                    tr_notes = st.text_input("Notlar", value=str(cur.get("notes") or ""))
                    if st.form_submit_button("💾 Trafoyu Kaydet & DGA İle Senkronla", type="primary", width="stretch"):
                        if not is_plant_authorized(tr_plant):
                            st.error("Bu santral için kayıt yetkiniz yok.")
                        else:
                            try:
                                payload = {
                                    "trafo_id": cur.get("trafo_id") or "",
                                    "plant_id": tr_plant,
                                    "name": tr_name,
                                    "role": tr_role,
                                    "brand": tr_brand,
                                    "serial_no": tr_serial,
                                    "mfg_year": tr_year if tr_year > 1950 else None,
                                    "rated_mva": tr_mva if tr_mva > 0 else None,
                                    "voltage_kv": tr_kv,
                                    "vector_group": tr_vec,
                                    "cooling_type": tr_cool,
                                    "uk_percent": tr_uk if tr_uk > 0 else None,
                                    "oltc_type": tr_oltc,
                                    "oltc_taps": tr_taps if tr_taps > 0 else None,
                                    "thermal_plant_key": tr_tkey,
                                    "notes": tr_notes,
                                }
                                tid = repo.upsert_transformer(payload, username=username)
                                payload["trafo_id"] = tid
                                sync_transformer_to_dga(payload, username=username)
                                log_activity("Varlık ve Ana Veri Merkezi", "Güç Trafoları", "Trafo Sicili", "✏️ Kayıt Güncelleme", f"{tr_plant} / {tr_name} ({tr_mva} MVA) kaydedildi.", saha=tr_plant)
                                st.success(f"✅ `{tr_plant} — {tr_name}` kaydedildi ve DGA envanteriyle senkronlandı.")
                                st.rerun()
                            except Exception as exc:
                                st.error(f"❌ Hata: {exc}")

    # ------------------------------------------------------------------
    # TAB 2: ŞALT EKİPMANLARI (CT / VT / KESİCİ / PARAFUDR / 110V DC)
    # ------------------------------------------------------------------
    elif _active_trs_tab == _trs_tab_labels[1]:
        fc1, fc2 = st.columns(2)
        _sub_opts = (["Tümü"] + plant_ids) if can_see_all else plant_ids
        if not _sub_opts:
            st.warning("Yetkili olduğunuz santral bulunamadı.")
            return
        with fc1:
            sel_p_sub = st.selectbox("Santral Filtresi:", _sub_opts, key="ma_sub_fp", disabled=(not can_see_all and len(_sub_opts) <= 1))
        with fc2:
            sel_type_sub = st.selectbox("Ekipman Türü:", ["Tümü"] + SUBSTATION_ASSET_TYPES, key="ma_sub_ft")

        df_sub = filter_df_by_authorized_plants(repo.list_substation_assets(None if (can_see_all and sel_p_sub == "Tümü") else sel_p_sub), "plant_id")
        if sel_type_sub != "Tümü" and not df_sub.empty:
            df_sub = df_sub[df_sub["asset_type"] == sel_type_sub]

        st.caption(f"Kayıtlı şalt ekipmanı: **{len(df_sub)}**")
        if df_sub.empty:
            st.info("ℹ️ Bu filtrede kayıtlı şalt ekipmanı yok. Aşağıdan ekleyebilir veya **Toplu Excel Aktarım** sekmesinden yükleyebilirsiniz.")
        else:
            st.dataframe(df_sub.drop(columns=["asset_id"], errors="ignore"), width="stretch", hide_index=True)

        if can_edit:
            with st.expander("➕ Şalt Ekipmanı Ekle / Güncelle (CT, VT, Kesici, Parafudr, 110V DC)", expanded=False):
                c1, c2, c3 = st.columns(3)
                s_plant = c1.selectbox("Santral *", plant_ids or [""], key="ma_sub_add_plant", disabled=(not can_see_all and len(plant_ids) <= 1))
                s_bay = c2.selectbox("Şalt Bölümü *", SUBSTATION_BAY_TYPES, key="ma_sub_add_bay")
                s_type = c3.selectbox("Ekipman Türü *", SUBSTATION_ASSET_TYPES, key="ma_sub_add_type")

                prof = _SUB_ASSET_PROFILES.get(s_type, _SUB_ASSET_PROFILES["Diğer Şalt Ekipmanı"])
                with st.form(f"ma_sub_form_{s_type}"):
                    c4, c5, c6 = st.columns(3)
                    s_tag = c4.text_input("Ekipman / Fider Tag Kodu *", placeholder=prof["tag_ph"])
                    s_brand = c5.text_input("Marka / Model", placeholder=prof["brand_ph"])
                    s_serial = c6.text_input("Seri No")

                    c7, c8, c9, c10 = st.columns(4)
                    s_kv = c7.text_input("Gerilim Seviyesi", placeholder=prof["kv_ph"])
                    s_ratio = c8.text_input(prof["ratio_label"], placeholder=prof["ratio_ph"])
                    s_ins = c9.selectbox(prof["ins_label"], prof["ins_options"])
                    s_year = c10.number_input("İmalat Yılı", min_value=0, max_value=2035, value=0, step=1)

                    s_notes = st.text_input("Notlar", placeholder="Son test / kalibrasyon veya fider notu...")
                    if st.form_submit_button("💾 Şalt Ekipmanını Kaydet", type="primary", width="stretch"):
                        if not is_plant_authorized(s_plant):
                            st.error("Bu santral için kayıt yetkiniz yok.")
                        else:
                            try:
                                repo.upsert_substation_asset({
                                    "plant_id": s_plant,
                                    "bay_type": s_bay,
                                    "asset_type": s_type,
                                    "tag_code": s_tag,
                                    "brand_model": s_brand,
                                    "serial_no": s_serial,
                                    "voltage_kv": s_kv,
                                    "ratio_or_rating": s_ratio,
                                    "insulation_type": s_ins,
                                    "mfg_year": s_year if s_year > 1950 else None,
                                    "notes": s_notes,
                                }, username=username)
                                log_activity("Varlık ve Ana Veri Merkezi", "Şalt Ekipmanları", s_type, "➕ Veri Ekleme", f"{s_plant} / {s_tag} ({s_type}) kaydedildi.", saha=s_plant)
                                st.success(f"✅ `{s_plant} — {s_tag}` kaydedildi.")
                                st.rerun()
                            except Exception as exc:
                                st.error(f"❌ Hata: {exc}")


if __name__ == "__main__":
    render()
