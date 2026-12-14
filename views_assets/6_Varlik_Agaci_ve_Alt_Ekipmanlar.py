"""
Varlık ve Ana Veri Merkezi — 6. Hiyerarşik Varlık Ağacı, Alt Ekipmanlar & Dinamik Şablonlar
ISO 14224 / RDS-PP uyumlu sınırsız derinlikli ekipman veritabanı.
"""
from __future__ import annotations

import datetime
import json
from typing import Any, Dict, List, Tuple

import pandas as pd
import streamlit as st

from theme import inject_corporate_css, render_page_header, render_section_header
from repositories import master_asset_repo as repo
from services.master_asset_service import (
    ensure_master_assets_seeded,
    apply_component_template_to_plant_units,
    replace_asset_component,
)
from utils.role_manager import can_edit_master_assets
from audit_logger import log_activity


def _parse_json_safe(raw: Any, default: Any) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    try:
        val = json.loads(str(raw or ""))
        return val if isinstance(val, type(default)) else default
    except Exception:
        return default


def _build_flat_tree_options(
    df_assets: pd.DataFrame,
    tpl_map: Dict[str, Dict[str, Any]],
) -> List[Tuple[str, str, int, Dict[str, Any]]]:
    """Varlık tablosundan girintili (indented) ağaç listesi üretir: [(asset_id, label, depth, row_dict)]."""
    if df_assets.empty:
        return []
    by_parent: Dict[str, List[Dict[str, Any]]] = {}
    id_set = set(df_assets["asset_id"].astype(str).tolist())
    for _, row in df_assets.iterrows():
        rec = row.to_dict()
        pid = str(rec.get("parent_asset_id") or "")
        if pid and pid not in id_set:
            pid = ""
        by_parent.setdefault(pid, []).append(rec)

    for k in by_parent:
        by_parent[k].sort(key=lambda r: (str(r.get("asset_code") or ""), str(r.get("name") or "")))

    result: List[Tuple[str, str, int, Dict[str, Any]]] = []
    visited: set[str] = set()

    def _walk(parent_id: str, depth: int) -> None:
        for rec in by_parent.get(parent_id, []):
            aid = str(rec["asset_id"])
            if aid in visited:
                continue
            visited.add(aid)
            atype = str(rec.get("asset_type") or "")
            icon = (tpl_map.get(atype) or {}).get("icon", "⚙️")
            prefix = ("　" * depth) + ("└─ " if depth > 0 else "")
            status_tag = "" if rec.get("status") == "Aktif" else f" [{rec.get('status')}]"
            sn_tag = f" • SN:{rec['serial_no']}" if str(rec.get("serial_no") or "").strip() else ""
            label = f"{prefix}{icon} {rec['asset_code']} — {rec['name']}{sn_tag}{status_tag}"
            result.append((aid, label, depth, rec))
            _walk(aid, depth + 1)

    _walk("", 0)
    return result


def _render_dynamic_spec_inputs(
    schema: List[Dict[str, Any]],
    current_specs: Dict[str, Any],
    key_prefix: str,
    disabled: bool = False,
) -> Dict[str, Any]:
    """Şablon JSON'una göre dinamik teknik etiket alanlarını çizer ve güncel dict döner."""
    updated: Dict[str, Any] = {}
    schema_keys: set[str] = set()

    if schema:
        cols = st.columns(3)
        for i, field in enumerate(schema):
            fkey = str(field.get("key") or "").strip()
            if not fkey:
                continue
            schema_keys.add(fkey)
            flabel = str(field.get("label") or fkey)
            funit = str(field.get("unit") or "").strip()
            caption = f"{flabel} ({funit})" if funit else flabel
            ftype = str(field.get("field_type") or "text").lower()
            cur_val = current_specs.get(fkey, "")

            with cols[i % 3]:
                if ftype == "select" and field.get("options"):
                    opts = [""] + [str(o) for o in field["options"]]
                    cur_s = str(cur_val or "")
                    if cur_s and cur_s not in opts:
                        opts.append(cur_s)
                    val = st.selectbox(caption, opts, index=opts.index(cur_s) if cur_s in opts else 0, key=f"{key_prefix}_{fkey}", disabled=disabled)
                    if val != "":
                        updated[fkey] = val
                elif ftype == "number":
                    val_str = st.text_input(caption, value="" if cur_val in (None, "") else str(cur_val), key=f"{key_prefix}_{fkey}", disabled=disabled)
                    if val_str.strip() != "":
                        try:
                            updated[fkey] = float(val_str.replace(",", "."))
                        except ValueError:
                            updated[fkey] = val_str.strip()
                else:
                    val = st.text_input(caption, value="" if cur_val is None else str(cur_val), key=f"{key_prefix}_{fkey}", disabled=disabled)
                    if val.strip() != "":
                        updated[fkey] = val.strip()

    # Şablonda olmayan serbest ek teknik özellikler (esnek anahtar=değer)
    extras = {k: v for k, v in current_specs.items() if k not in schema_keys}
    extras_text_default = "\n".join(f"{k}={v}" for k, v in extras.items())
    extras_raw = st.text_area(
        "Serbest Ek Teknik Özellikler (İsteğe bağlı — her satıra `Özellik=Değer`)",
        value=extras_text_default,
        height=68,
        key=f"{key_prefix}_extra_specs",
        disabled=disabled,
        placeholder="Örn:\nRulman_Kodu=SKF 240/600\nYag_Basinci_Bar=4.5",
    )
    for line in extras_raw.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if k:
                updated[k] = v
    return updated


def render():
    inject_corporate_css()
    render_page_header(
        "Hiyerarşik Varlık Ağacı & Alt Ekipmanlar",
        "Santral (RES / HES / GES) → Şalt & Üretim Üniteleri → Ana ve Alt Komponentler (Sınırsız Derinlik & Dinamik Şablon)",
        "🌳",
    )

    ensure_master_assets_seeded()
    user = st.session_state.get("user", {}) or {}
    username = user.get("username", "sistem")
    can_edit = can_edit_master_assets(user.get("role", ""), username=username)
    from utils.role_manager import filter_df_by_authorized_plants, has_all_plants_access, is_plant_authorized
    can_see_all = bool(has_all_plants_access())

    if not can_edit:
        st.info("🔒 Salt-okunur moddasınız. Düzenleme yetkisi Admin Paneli üzerinden verilebilir.")

    df_plants = filter_df_by_authorized_plants(repo.list_plants(), "plant_id")
    df_tpls = repo.list_asset_templates()
    tpl_map: Dict[str, Dict[str, Any]] = {
        str(r["type_code"]): r.to_dict() for _, r in df_tpls.iterrows()
    } if not df_tpls.empty else {}

    from theme import render_horizontal_tabs as _va_htabs
    _va_tab_labels = [
        "🌳 Varlık Ağacı & Alt Ekipmanlar",
        "⚡ Filoya Şablon Uygula (Toplu İskelet)",
        "⚙️ Ekipman Tipi & Şablon Yöneticisi",
    ]
    _active_va_tab = _va_htabs(_va_tab_labels, key="assets_tree_active_tab")
    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    # ==================================================================
    # TAB 1: HİYERARŞİK VARLIK AĞACI & ETİKETLER
    # ==================================================================
    if _active_va_tab == _va_tab_labels[0]:
        if df_plants.empty:
            st.warning("Henüz tanımlı santral yok.")
        else:
            c_p1, c_p2, c_p3 = st.columns([2.2, 1.5, 1.3])
            plant_ids = df_plants["plant_id"].tolist()
            plant_labels = {
                str(r["plant_id"]): f"{r['plant_id']} [{r.get('plant_type') or 'RES'}]"
                for _, r in df_plants.iterrows()
            }
            with c_p1:
                sel_plant = st.selectbox(
                    "Santral Seçin",
                    plant_ids,
                    format_func=lambda x: plant_labels.get(x, x),
                    key="ast_tree_plant",
                )
            with c_p2:
                search_q = st.text_input("Ağaçta Ara (Kod / Ad / Seri No / Marka)", key="ast_tree_search")
            with c_p3:
                show_archived = st.checkbox("Değiştirilen/Demonte kayıtları göster", value=False, key="ast_tree_show_arch")

            df_assets = repo.list_assets(plant_id=sel_plant, include_inactive=show_archived)
            tree_opts = _build_flat_tree_options(df_assets, tpl_map)

            if search_q.strip():
                q = search_q.strip().lower()
                tree_opts = [
                    t for t in tree_opts
                    if q in t[1].lower()
                    or q in str(t[3].get("manufacturer") or "").lower()
                    or q in str(t[3].get("model") or "").lower()
                    or q in str(t[3].get("asset_type") or "").lower()
                ]

            if not tree_opts:
                st.info("Bu santral/filtre için varlık kaydı bulunamadı.")
            else:
                opt_ids = [t[0] for t in tree_opts]
                opt_labels = {t[0]: t[1] for t in tree_opts}
                opt_recs = {t[0]: t[3] for t in tree_opts}

                col_left, col_right = st.columns([1.25, 1.75])

                with col_left:
                    render_section_header("Varlık Ağacı", f"{len(tree_opts)} düğüm")
                    sel_aid = st.selectbox(
                        "İncelenecek / Altına Ekipman Eklenecek Varlık",
                        opt_ids,
                        format_func=lambda x: opt_labels.get(x, x),
                        key="ast_tree_selected_node",
                    )
                    # Ağacın kompakt tablo önizlemesi
                    preview_rows = [
                        {
                            "Varlık Ağacı": t[1],
                            "Tip": (tpl_map.get(str(t[3].get("asset_type")), {}) or {}).get("display_name", t[3].get("asset_type")),
                            "Marka / Model": f"{t[3].get('manufacturer') or ''} {t[3].get('model') or ''}".strip(),
                            "Durum": t[3].get("status", "Aktif"),
                        }
                        for t in tree_opts
                    ]
                    st.dataframe(pd.DataFrame(preview_rows), width="stretch", hide_index=True, height=430)

                with col_right:
                    rec = opt_recs[sel_aid]
                    atype = str(rec.get("asset_type") or "")
                    tpl = tpl_map.get(atype) or {}
                    tpl_name = tpl.get("display_name", atype)
                    tpl_icon = tpl.get("icon", "⚙️")
                    schema = _parse_json_safe(tpl.get("spec_schema_json"), [])
                    cur_specs = _parse_json_safe(rec.get("specs_json"), {})

                    render_section_header(f"{tpl_icon} {rec['asset_code']} — {rec['name']}", f"Tip: {tpl_name} | Durum: {rec.get('status')}")

                    # Doğrudan alt ekipmanlar
                    children = df_assets[df_assets["parent_asset_id"] == sel_aid]
                    st.caption(f"Doğrudan alt ekipman sayısı: **{len(children)}**")
                    if not children.empty:
                        ch_disp = children[["asset_code", "name", "asset_type", "manufacturer", "model", "serial_no", "status"]].copy()
                        ch_disp.columns = ["Kod", "Ad", "Tip", "Marka", "Model", "Seri No", "Durum"]
                        st.dataframe(ch_disp, width="stretch", hide_index=True, height=min(200, 42 + 35 * len(ch_disp)))

                    # Seçili varlığın etiket bilgileri (Düzenleme Formu)
                    with st.expander("📝 Seçili Varlık Etiket & Teknik Bilgilerini Düzenle", expanded=True):
                        c1, c2, c3 = st.columns(3)
                        with c1:
                            ed_name = st.text_input("Varlık Adı", value=str(rec.get("name") or ""), key=f"ed_name_{sel_aid}", disabled=not can_edit)
                            ed_mfg = st.text_input("Marka / Üretici", value=str(rec.get("manufacturer") or ""), key=f"ed_mfg_{sel_aid}", disabled=not can_edit)
                        with c2:
                            ed_model = st.text_input("Model", value=str(rec.get("model") or ""), key=f"ed_mod_{sel_aid}", disabled=not can_edit)
                            ed_sn = st.text_input("Seri No", value=str(rec.get("serial_no") or ""), key=f"ed_sn_{sel_aid}", disabled=not can_edit)
                        with c3:
                            ed_yr = st.text_input("Üretim Yılı", value="" if pd.isna(rec.get("mfg_year")) or rec.get("mfg_year") is None else str(int(rec["mfg_year"])), key=f"ed_yr_{sel_aid}", disabled=not can_edit)
                            status_opts = ["Aktif", "Arızalı", "Bakımda", "Yedek Depoda", "Değiştirildi / Demonte"]
                            cur_st = str(rec.get("status") or "Aktif")
                            ed_status = st.selectbox("Durum", status_opts, index=status_opts.index(cur_st) if cur_st in status_opts else 0, key=f"ed_st_{sel_aid}", disabled=not can_edit)

                        c4, c5 = st.columns(2)
                        with c4:
                            ed_comm = st.text_input("Devreye Alma Tarihi", value=str(rec.get("commissioning_date") or ""), key=f"ed_comm_{sel_aid}", disabled=not can_edit, placeholder="YYYY-AA-GG")
                        with c5:
                            ed_war = st.text_input("Garanti Bitiş Tarihi", value=str(rec.get("warranty_end_date") or ""), key=f"ed_war_{sel_aid}", disabled=not can_edit, placeholder="YYYY-AA-GG")

                        st.markdown("**Teknik Etiket Alanları (Şablona Göre Dinamik)**")
                        new_specs = _render_dynamic_spec_inputs(schema, cur_specs, key_prefix=f"sp_{sel_aid}", disabled=not can_edit)
                        ed_notes = st.text_area("Notlar", value=str(rec.get("notes") or ""), height=60, key=f"ed_not_{sel_aid}", disabled=not can_edit)

                        if can_edit:
                            b1, b2 = st.columns([2, 1])
                            with b1:
                                if st.button("💾 Varlık Bilgilerini Güncelle", type="primary", width="stretch", key=f"btn_save_{sel_aid}"):
                                    if not is_plant_authorized(rec.get("plant_id")):
                                        st.error("Bu santral için kayıt yetkiniz yok.")
                                    else:
                                        repo.upsert_asset(
                                            {
                                                "asset_id": sel_aid,
                                                "plant_id": rec["plant_id"],
                                                "parent_asset_id": rec.get("parent_asset_id") or "",
                                                "asset_code": rec["asset_code"],
                                                "name": ed_name,
                                                "asset_type": atype,
                                                "manufacturer": ed_mfg,
                                                "model": ed_model,
                                                "serial_no": ed_sn,
                                                "mfg_year": ed_yr,
                                                "commissioning_date": ed_comm,
                                                "warranty_end_date": ed_war,
                                                "status": ed_status,
                                                "specs_json": new_specs,
                                                "linked_entity_table": rec.get("linked_entity_table") or "",
                                                "linked_entity_id": rec.get("linked_entity_id") or "",
                                                "notes": ed_notes,
                                            },
                                            username=username,
                                        )
                                        log_activity("Varlık ve Ana Veri Merkezi", "Varlık Ağacı", rec["plant_id"], "✏️ Varlık Güncellendi", f"{rec['plant_id']} / {rec['asset_code']}")
                                        st.success("✅ Varlık etiket bilgileri güncellendi.")
                                        st.rerun()
                            with b2:
                                if atype not in ("SYSTEM_SALT", "SYSTEM_GEN", "SYSTEM_AUX"):
                                    if st.button("🗑️ Alt Ağacıyla Sil", width="stretch", key=f"btn_del_{sel_aid}"):
                                        if not is_plant_authorized(rec.get("plant_id")):
                                            st.error("Bu santral için silme yetkiniz yok.")
                                        else:
                                            cnt = repo.delete_asset_subtree(sel_aid)
                                            log_activity("Varlık ve Ana Veri Merkezi", "Varlık Ağacı", rec["plant_id"], "🗑️ Varlık Silindi", f"{rec['plant_id']} / {rec['asset_code']} ({cnt} kayıt)")
                                            st.warning(f"🗑️ {cnt} kayıt silindi.")
                                            st.rerun()

                    # ALT EKİPMAN / KOMPONENT EKLE (Sınırsız Derinlik)
                    if can_edit:
                        with st.expander(f"➕ '{rec['asset_code']}' Altına Yeni Alt Ekipman / Komponent Ekle"):
                            all_type_codes = [c for c in tpl_map.keys() if c not in ("SYSTEM_SALT", "SYSTEM_GEN", "SYSTEM_AUX")]
                            # Önerilen tipleri üste sırala
                            preferred = []
                            others = []
                            for tc in all_type_codes:
                                ap = str((tpl_map[tc] or {}).get("allowed_parent_types") or "*")
                                ap_list = [x.strip() for x in ap.split(",")]
                                if atype in ap_list:
                                    preferred.append(tc)
                                else:
                                    others.append(tc)
                            ordered_types = preferred + others

                            new_type = st.selectbox(
                                "Alt Ekipman Tipi",
                                ordered_types,
                                format_func=lambda tc: f"{tpl_map[tc].get('icon', '⚙️')} {tpl_map[tc].get('display_name', tc)} ({tpl_map[tc].get('category', '')})",
                                key=f"add_type_{sel_aid}",
                            )
                            ntpl = tpl_map.get(new_type) or {}
                            nschema = _parse_json_safe(ntpl.get("spec_schema_json"), [])

                            ac1, ac2, ac3 = st.columns(3)
                            with ac1:
                                default_code = f"{rec['asset_code']}-{new_type[:4]}"
                                n_code = st.text_input("Varlık Kodu*", value=default_code, key=f"add_code_{sel_aid}")
                                n_mfg = st.text_input("Marka", key=f"add_mfg_{sel_aid}")
                            with ac2:
                                n_name = st.text_input("Ekipman Adı*", value=ntpl.get("display_name", new_type), key=f"add_name_{sel_aid}")
                                n_mod = st.text_input("Model", key=f"add_mod_{sel_aid}")
                            with ac3:
                                n_sn = st.text_input("Seri No", key=f"add_sn_{sel_aid}")
                                n_yr = st.text_input("Üretim Yılı", key=f"add_yr_{sel_aid}")

                            n_specs = _render_dynamic_spec_inputs(nschema, {}, key_prefix=f"addsp_{sel_aid}_{new_type}")
                            if st.button("➕ Alt Ekipmanı Kaydet", type="primary", width="stretch", key=f"btn_add_ch_{sel_aid}"):
                                if not is_plant_authorized(sel_plant):
                                    st.error("Bu santral için kayıt yetkiniz yok.")
                                else:
                                    try:
                                        if not str(n_code or "").strip() or not str(n_name or "").strip():
                                            raise ValueError("Varlık Kodu ve Ekipman Adı zorunludur.")
                                        repo.upsert_asset(
                                            {
                                                "plant_id": sel_plant,
                                                "parent_asset_id": sel_aid,
                                                "asset_code": n_code,
                                                "name": n_name,
                                                "asset_type": new_type,
                                                "manufacturer": n_mfg,
                                                "model": n_mod,
                                                "serial_no": n_sn,
                                                "mfg_year": n_yr,
                                                "status": "Aktif",
                                                "specs_json": n_specs,
                                            },
                                            username=username,
                                        )
                                        log_activity("Varlık ve Ana Veri Merkezi", "Varlık Ağacı", sel_plant, "➕ Alt Ekipman Eklendi", f"{sel_plant} / {rec['asset_code']} -> {n_code} ({new_type})")
                                        st.success(f"✅ `{n_code}` başarıyla `{rec['asset_code']}` altına eklendi.")
                                        st.rerun()
                                    except Exception as exc:
                                        st.error(f"Hata: {exc}")

                        # KOMPONENT DEĞİŞİMİ (Arşivle + Yeni Seri No Tak)
                        if atype not in ("SYSTEM_SALT", "SYSTEM_GEN", "SYSTEM_AUX") and rec.get("status") != "Değiştirildi / Demonte":
                            with st.expander("🔄 Komponent Değişimi Kaydet (Eskiyi Arşivle + Yeni Seri No Tak)"):
                                st.caption("Mevcut kayıt silinmez; 'Değiştirildi / Demonte' durumuna alınır ve aynı koda yeni aktif komponent bağlanır.")
                                rc1, rc2, rc3 = st.columns(3)
                                with rc1:
                                    r_mfg = st.text_input("Yeni Marka", value=str(rec.get("manufacturer") or ""), key=f"rep_mfg_{sel_aid}")
                                    r_date = st.date_input("Değişim Tarihi", value=datetime.date.today(), key=f"rep_dt_{sel_aid}")
                                with rc2:
                                    r_mod = st.text_input("Yeni Model", value=str(rec.get("model") or ""), key=f"rep_mod_{sel_aid}")
                                    r_yr = st.text_input("Yeni Üretim Yılı", key=f"rep_yr_{sel_aid}")
                                with rc3:
                                    r_sn = st.text_input("Yeni Seri No*", key=f"rep_sn_{sel_aid}")
                                    r_reason = st.text_input("Değişim Nedeni*", placeholder="Örn: HSS rulman hasarı / Garanti değişimi", key=f"rep_rsn_{sel_aid}")
                                if st.button("🔄 Değişimi Onayla ve Kaydet", type="primary", width="stretch", key=f"btn_rep_{sel_aid}"):
                                    if not is_plant_authorized(rec.get("plant_id")):
                                        st.error("Bu santral için kayıt yetkiniz yok.")
                                    else:
                                        try:
                                            if not str(r_sn or "").strip() or not str(r_reason or "").strip():
                                                raise ValueError("Yeni Seri No ve Değişim Nedeni zorunludur.")
                                            replace_asset_component(
                                                old_asset_id=sel_aid,
                                                new_manufacturer=r_mfg,
                                                new_model=r_mod,
                                                new_serial_no=r_sn,
                                                new_mfg_year=repo._to_int(r_yr),
                                                event_date=r_date.isoformat(),
                                                reason=r_reason,
                                                username=username,
                                            )
                                            log_activity("Varlık ve Ana Veri Merkezi", "Varlık Ağacı", sel_plant, "🔄 Komponent Değişimi", f"{sel_plant} / {rec['asset_code']} -> Yeni SN:{r_sn}")
                                            st.success("✅ Eski komponent arşivlendi ve yeni seri numaralı komponent aktif edildi.")
                                            st.rerun()
                                        except Exception as exc:
                                            st.error(f"Hata: {exc}")

                    # Değişim / Yaşam Döngüsü Geçmişi
                    df_hist = repo.list_asset_history(asset_id=sel_aid)
                    if not df_hist.empty:
                        with st.expander(f"📜 Yaşam Döngüsü & Değişim Geçmişi ({len(df_hist)})"):
                            st.dataframe(
                                df_hist[["event_date", "event_type", "old_serial_no", "new_serial_no", "description", "recorded_by"]],
                                width="stretch",
                                hide_index=True,
                            )

    # ==================================================================
    # TAB 2: FİLOYA ŞABLON UYGULA (TOPLU ALT KOMPONENT İSKELETİ)
    # ==================================================================
    elif _active_va_tab == _va_tab_labels[1]:
        render_section_header(
            "Santral Ünitelerine Toplu Alt Komponent İskeleti Uygula",
            "Örn: Bir RES'teki tüm türbinlerin altına Gearbox, Jeneratör, Kanat A/B/C ve Türbin Trafosu kayıtlarını tek tıkla açın (mevcut seri noları ezmez).",
        )
        if not can_edit:
            st.warning("🔒 Bu işlem için düzenleme yetkisi gereklidir.")
        elif df_plants.empty:
            st.warning("Tanımlı santral yok.")
        else:
            bc1, bc2 = st.columns(2)
            with bc1:
                b_plant = st.selectbox("Hedef Santral", df_plants["plant_id"].tolist(), key="bulk_tpl_plant")
            with bc2:
                parent_type_opts = ["TURBINE", "GEARBOX", "HYDRO_UNIT", "GES_BLOCK", "SOLAR_INVERTER", "POWER_TRAFO"]
                for tc in tpl_map:
                    if tc not in parent_type_opts and tc not in ("SYSTEM_SALT", "SYSTEM_GEN", "SYSTEM_AUX"):
                        parent_type_opts.append(tc)
                b_parent_type = st.selectbox(
                    "Hangi Üst Ekipmanların Altına Uygulanacak?",
                    parent_type_opts,
                    format_func=lambda tc: f"{(tpl_map.get(tc) or {}).get('icon', '⚙️')} {(tpl_map.get(tc) or {}).get('display_name', tc)} ({tc})",
                    key="bulk_tpl_ptype",
                )

            target_units = repo.list_assets(plant_id=b_plant, asset_type=b_parent_type, include_inactive=False)
            st.info(f"Seçili santralde **{len(target_units)}** adet aktif `{b_parent_type}` bulundu.")

            preset_choices = {
                "RES Standart Türbin Komponent Paketi (Gearbox, Jeneratör, Kanat A/B/C, Ana Rulman, Türbin Trafosu)": [
                    {"asset_type": "GEARBOX", "code_suffix": "GBX", "name": "Dişli Kutusu (Gearbox)"},
                    {"asset_type": "GENERATOR", "code_suffix": "GEN", "name": "Jeneratör"},
                    {"asset_type": "BLADE", "code_suffix": "BLD-A", "name": "Kanat A", "specs_json": {"position": "Kanat A"}},
                    {"asset_type": "BLADE", "code_suffix": "BLD-B", "name": "Kanat B", "specs_json": {"position": "Kanat B"}},
                    {"asset_type": "BLADE", "code_suffix": "BLD-C", "name": "Kanat C", "specs_json": {"position": "Kanat C"}},
                    {"asset_type": "MAIN_BEARING", "code_suffix": "MBRG", "name": "Ana Rulman"},
                    {"asset_type": "TURBINE_TRAFO", "code_suffix": "TRF", "name": "Türbin Trafosu"},
                ],
                "HES Standart Ünite Paketi (Türbin Çarkı, Senkron Jeneratör, Governor)": [
                    {"asset_type": "HYDRO_RUNNER", "code_suffix": "RUN", "name": "Türbin Çarkı"},
                    {"asset_type": "SYNC_GENERATOR", "code_suffix": "SGEN", "name": "Senkron Jeneratör"},
                    {"asset_type": "GOVERNOR", "code_suffix": "GOV", "name": "Hız Regülatörü (Governor)"},
                ],
                "GES Standart Blok Paketi (İnverter, PV Panel Dizisi, Tracker)": [
                    {"asset_type": "SOLAR_INVERTER", "code_suffix": "INV", "name": "GES İnverter"},
                    {"asset_type": "PV_PANEL_ARRAY", "code_suffix": "PV", "name": "PV Panel Dizisi"},
                    {"asset_type": "SOLAR_TRACKER", "code_suffix": "TRK", "name": "Solar Tracker"},
                ],
                "Özel Tekil Alt Komponent Ekle": [],
            }
            sel_preset = st.selectbox("Hazır Paket veya Özel Seçim", list(preset_choices.keys()), key="bulk_preset_sel")
            comp_defs: List[Dict[str, Any]] = []

            if sel_preset == "Özel Tekil Alt Komponent Ekle":
                oc1, oc2, oc3, oc4 = st.columns(4)
                avail_t = [c for c in tpl_map if c not in ("SYSTEM_SALT", "SYSTEM_GEN", "SYSTEM_AUX")]
                with oc1:
                    o_type = st.selectbox("Komponent Tipi", avail_t, format_func=lambda x: tpl_map[x].get("display_name", x), key="bulk_cust_type")
                with oc2:
                    o_suf = st.text_input("Kod Eki*", value=o_type[:4], key="bulk_cust_suf")
                with oc3:
                    o_name = st.text_input("Görünen Ad*", value=tpl_map[o_type].get("display_name", o_type), key="bulk_cust_name")
                with oc4:
                    o_mfg = st.text_input("Ortak Marka (Ops.)", key="bulk_cust_mfg")
                o_mod = st.text_input("Ortak Model (Opsiyonel)", key="bulk_cust_mod")
                comp_defs = [{
                    "asset_type": o_type,
                    "code_suffix": o_suf,
                    "name": o_name,
                    "manufacturer": o_mfg,
                    "model": o_mod,
                }]
            else:
                comp_defs = preset_choices[sel_preset]
                st.dataframe(pd.DataFrame(comp_defs)[["asset_type", "code_suffix", "name"]], width="stretch", hide_index=True)

            if st.button("🚀 Seçili Şablonu Tüm Ünitelere Uygula", type="primary", width="stretch", disabled=target_units.empty, key="btn_apply_bulk_tpl"):
                if not is_plant_authorized(b_plant):
                    st.error("Bu santral için kayıt yetkiniz yok.")
                else:
                    created, skipped = apply_component_template_to_plant_units(
                        plant_id=b_plant,
                        parent_asset_type=b_parent_type,
                        component_defs=comp_defs,
                        username=username,
                    )
                    log_activity("Varlık ve Ana Veri Merkezi", "Filo Şablonu", b_plant, "⚡ Filoya Alt Komponent Şablonu", f"{b_plant} ({b_parent_type}): +{created} yeni, {skipped} mevcut")
                    st.success(f"✅ Tamamlandı: **{created}** yeni alt komponent oluşturuldu, **{skipped}** mevcut kayıt korundu.")
                    st.rerun()

    # ==================================================================
    # TAB 3: EKİPMAN TİPİ & ŞABLON YÖNETİCİSİ (ESNEK ŞEMA)
    # ==================================================================
    elif _active_va_tab == _va_tab_labels[2]:
        render_section_header(
            "Ekipman Tipi & Dinamik Etiket Şablon Yöneticisi",
            "Gearbox alt komponentleri veya yeni GES/BESS ekipmanları netleştiğinde kod değiştirmeden buradan yeni ekipman tipi ve etiket alanları tanımlayabilirsiniz.",
        )
        if not df_tpls.empty:
            disp_t = df_tpls[["icon", "type_code", "display_name", "category", "allowed_parent_types"]].copy()
            disp_t.columns = ["İkon", "Tip Kodu", "Görünen Ad", "Kategori", "Önerilen Üst Tipler"]
            st.dataframe(disp_t, width="stretch", hide_index=True, height=260)

        if can_edit:
            st.markdown("#### ➕ Yeni Ekipman Tipi Tanımla veya Mevcut Şablonu Düzenle")
            edit_choice = st.selectbox(
                "Düzenlenecek Şablon",
                ["+ Yeni Ekipman Tipi Oluştur"] + (df_tpls["type_code"].tolist() if not df_tpls.empty else []),
                key="tpl_mgr_select",
            )
            cur_t = tpl_map.get(edit_choice, {}) if edit_choice != "+ Yeni Ekipman Tipi Oluştur" else {}
            cur_schema = _parse_json_safe(cur_t.get("spec_schema_json"), [])

            tc1, tc2, tc3, tc4 = st.columns([1.3, 1.7, 0.8, 1.2])
            with tc1:
                t_code = st.text_input("Tip Kodu*", value=str(cur_t.get("type_code") or ""), placeholder="Örn: GEARBOX_BEARING", key="tpl_code_in", disabled=edit_choice != "+ Yeni Ekipman Tipi Oluştur")
            with tc2:
                t_name = st.text_input("Görünen Ad*", value=str(cur_t.get("display_name") or ""), placeholder="Örn: Gearbox HSS Rulmanı", key="tpl_name_in")
            with tc3:
                t_icon = st.text_input("İkon", value=str(cur_t.get("icon") or "🧩"), key="tpl_icon_in")
            with tc4:
                cat_opts = ["RES", "HES", "GES", "SALT", "YARDIMCI", "GENEL"]
                cur_cat = str(cur_t.get("category") or "RES")
                t_cat = st.selectbox("Kategori", cat_opts, index=cat_opts.index(cur_cat) if cur_cat in cat_opts else 0, key="tpl_cat_in")

            t_parents = st.text_input(
                "Önerilen Üst Ekipman Tipleri (virgülle ayırın veya sınırsız için `*`)",
                value=str(cur_t.get("allowed_parent_types") or "*"),
                placeholder="Örn: GEARBOX,*",
                key="tpl_parents_in",
            )

            st.markdown("**Bu Ekipman Tipine Özel Teknik Etiket Alanları:**")
            schema_df_init = pd.DataFrame(
                [
                    {
                        "key": f.get("key", ""),
                        "label": f.get("label", ""),
                        "unit": f.get("unit", ""),
                        "field_type": f.get("field_type", "text"),
                        "options": ",".join(f.get("options", [])) if isinstance(f.get("options"), list) else "",
                    }
                    for f in cur_schema
                ]
                if cur_schema
                else [{"key": "", "label": "", "unit": "", "field_type": "text", "options": ""}]
            )
            edited_schema_df = st.data_editor(
                schema_df_init,
                num_rows="dynamic",
                width="stretch",
                key=f"tpl_schema_ed_{edit_choice}",
                column_config={
                    "key": st.column_config.TextColumn("Alan Anahtarı (İng. kod)", help="Örn: bearing_code"),
                    "label": st.column_config.TextColumn("Ekranda Görünen Etiket", help="Örn: Rulman Kodu"),
                    "unit": st.column_config.TextColumn("Birim", help="Örn: mm, bar, kW"),
                    "field_type": st.column_config.SelectboxColumn("Alan Tipi", options=["text", "number", "select"]),
                    "options": st.column_config.TextColumn("Seçenekler (select için virgüllü)"),
                },
            )

            if st.button("💾 Ekipman Şablonunu Kaydet", type="primary", width="stretch", key="btn_save_tpl"):
                new_schema_list: List[Dict[str, Any]] = []
                for _, sr in edited_schema_df.iterrows():
                    k = str(sr.get("key") or "").strip()
                    lb = str(sr.get("label") or "").strip()
                    if not k and not lb:
                        continue
                    entry: Dict[str, Any] = {
                        "key": k or lb.lower().replace(" ", "_"),
                        "label": lb or k,
                        "unit": str(sr.get("unit") or "").strip(),
                        "field_type": str(sr.get("field_type") or "text").strip(),
                    }
                    opts_s = str(sr.get("options") or "").strip()
                    if entry["field_type"] == "select" and opts_s:
                        entry["options"] = [o.strip() for o in opts_s.split(",") if o.strip()]
                    new_schema_list.append(entry)
                try:
                    saved_code = repo.upsert_asset_template(
                        {
                            "type_code": t_code,
                            "display_name": t_name,
                            "icon": t_icon,
                            "category": t_cat,
                            "allowed_parent_types": t_parents or "*",
                            "spec_schema_json": new_schema_list,
                        },
                        username=username,
                    )
                    log_activity("Varlık ve Ana Veri Merkezi", "Şablon Yöneticisi", saved_code, "⚙️ Ekipman Şablonu Kaydedildi", f"{saved_code} ({len(new_schema_list)} alan)")
                    st.success(f"✅ `{saved_code}` şablonu kaydedildi.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Hata: {exc}")


if __name__ == "__main__":
    render()
