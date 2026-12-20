"""
Kurumsal Rapor Stüdyosu (Self-Servis Modüler Raporlama)
Borusan EnBW Enerji — Rüzgar & Hibrit Santrali İşletme Platformu

Özellikler:
- Tamamen sunucu uyumlu (Outlook / e-posta bağımlılığı yok).
- Tek santral, çoklu santral veya tüm filo + özel / hazır tarih aralığı seçimi.
- Uygulamadaki tüm modüllerin (Filo, Performans, Arıza, YAT, Rüzgar, Majör/Şalt/Termal)
  grafik ve tablolarını tek ekrandan seçerek PDF, İnteraktif HTML ve Excel indirme.
- Her kullanıcı için kişisel rapor taslağı (SQLite) kaydetme / yeniden kullanma.
"""
from __future__ import annotations

import datetime
import logging
import re
from typing import List

import streamlit as st

from theme import inject_corporate_css, render_page_header, render_section_header
from utils.role_manager import has_all_plants_access
from services.report_catalog import REPORT_GROUPS, BUILTIN_PRESETS, get_all_block_ids
from repositories.report_preset_repo import list_user_presets, save_user_preset, delete_user_preset
from services.report_builder_service import (
    discover_report_plants,
    build_report_bundle,
    export_bundle_to_pdf,
    export_bundle_to_html,
    export_bundle_to_excel,
    _plant_short_name,
)

logger = logging.getLogger(__name__)

inject_corporate_css()

render_page_header(
    "Rapor Oluşturucu",
    "İstediğiniz santralleri, tarih aralığını ve grafikleri seçin — PDF, İnteraktif HTML ve Excel olarak anında indirin",
    "📑",
)

# ------------------------------------------------------------------------------
# Kullanıcı ve Yetkili Santral Listesi
# ------------------------------------------------------------------------------
logged_user = st.session_state.get("user", {}) or {}
username = str(st.session_state.get("username") or logged_user.get("username") or "kullanici").strip()
display_name = str(logged_user.get("name") or logged_user.get("full_name") or username)
user_role = str(logged_user.get("role") or "")
user_plant_raw = str(logged_user.get("plant") or "Tümü")

all_plants = discover_report_plants()
if not all_plants:
    st.warning("Raporlanabilir santral klasörü bulunamadı.")
    st.stop()

all_access = has_all_plants_access(user_role, user_plant_raw)
if all_access:
    allowed_plants = all_plants
else:
    up_l = user_plant_raw.lower()
    matched = [p for p in all_plants if _plant_short_name(p).lower() in up_l or up_l in p.lower()]
    # Fail-closed: eşleşme yoksa tüm santralleri açma.
    allowed_plants = matched
    if not allowed_plants:
        logger.warning(
            "Rapor Oluşturucu: kullanıcı için yetkili santral eşleşmedi (rol=%s, saha=%s); erişim durduruldu.",
            user_role,
            user_plant_raw,
        )
        st.warning("Yetkili santral bulunamadı.")
        st.stop()

# ------------------------------------------------------------------------------
# Session State Başlatma
# ------------------------------------------------------------------------------
ALL_BLOCK_IDS = get_all_block_ids()
DEFAULT_BLOCKS = BUILTIN_PRESETS["Özet Performans Raporu"]["blocks"]

if "rs_selected_blocks" not in st.session_state:
    st.session_state["rs_selected_blocks"] = list(DEFAULT_BLOCKS)
if "rs_plant_mode" not in st.session_state:
    st.session_state["rs_plant_mode"] = "Tek Santral" if len(allowed_plants) == 1 else "Tüm Filo"
if "rs_selected_plants" not in st.session_state:
    cur_p = st.session_state.get("selected_plant")
    st.session_state["rs_selected_plants"] = [cur_p] if cur_p in allowed_plants else [allowed_plants[0]]
if "rs_formats" not in st.session_state:
    st.session_state["rs_formats"] = ["PDF", "HTML", "Excel"]
if "rs_widget_ver" not in st.session_state:
    st.session_state["rs_widget_ver"] = 0


def _apply_preset_to_state(plant_mode: str, plants: List[str], blocks: List[str], formats: List[str]) -> None:
    valid_blocks = [b for b in blocks if b in ALL_BLOCK_IDS]
    st.session_state["rs_selected_blocks"] = valid_blocks or list(DEFAULT_BLOCKS)
    if plant_mode in ("Tek Santral", "Çoklu Seçim", "Tüm Filo"):
        st.session_state["rs_plant_mode"] = plant_mode
    valid_plants = [p for p in plants if p in allowed_plants]
    if valid_plants:
        st.session_state["rs_selected_plants"] = valid_plants
    valid_fmts = [f for f in formats if f in ("PDF", "HTML", "Excel")]
    st.session_state["rs_formats"] = valid_fmts or ["PDF", "HTML", "Excel"]
    st.session_state["rs_widget_ver"] += 1
    st.session_state.pop("rs_generated_files", None)


# ==============================================================================
# ÜST BAR: KAYITLI TASLAKLARIM & HAZIR ŞABLONLAR
# ==============================================================================
user_presets = list_user_presets(username)
preset_options = ["— Taslak / Şablon Seçin —"]
preset_lookup = {}

for p in user_presets:
    lbl = f"⭐ {p['preset_name']}  (Kayıtlı Taslağım)"
    preset_options.append(lbl)
    preset_lookup[lbl] = ("user", p)

for bname, bcfg in BUILTIN_PRESETS.items():
    lbl = f"📋 {bname}  (Hazır Şablon)"
    preset_options.append(lbl)
    preset_lookup[lbl] = ("builtin", bcfg)

c_pre_sel, c_pre_apply, c_pre_save = st.columns([0.52, 0.20, 0.28])
with c_pre_sel:
    chosen_preset_lbl = st.selectbox(
        "📌 Kayıtlı Taslaklarım & Hazır Şablonlar",
        preset_options,
        key="rs_preset_picker",
        help="Kendi kaydettiğiniz taslağı seçtiğinizde santral, grafik ve format seçimleriniz anında yüklenir; yalnızca tarihi değiştirip raporu indirebilirsiniz.",
    )
with c_pre_apply:
    st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
    if st.button(
        "📂 Taslağı Yükle",
        width="stretch",
        disabled=(chosen_preset_lbl not in preset_lookup),
        key="rs_btn_load_preset",
    ):
        kind, obj = preset_lookup[chosen_preset_lbl]
        if kind == "user":
            _apply_preset_to_state(obj["plant_mode"], obj["plants"], obj["blocks"], obj["formats"])
            st.toast(f"'{obj['preset_name']}' taslağı yüklendi.", icon="⭐")
        else:
            _apply_preset_to_state(st.session_state["rs_plant_mode"], st.session_state["rs_selected_plants"], obj["blocks"], obj["formats"])
            st.toast("Hazır şablon uygulandı.", icon="📋")
        st.rerun()
with c_pre_save:
    st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
    with st.popover("💾 Taslağı Kaydet / Sil", width="stretch"):
        st.markdown("**Mevcut Seçimi Kişisel Taslak Olarak Kaydet**")
        new_pname = st.text_input("Taslak Adı", placeholder="Örn: Aylık Balabanlı & Saros Paketim", key="rs_new_preset_name")
        if st.button("💾 Kaydet", type="primary", width="stretch", key="rs_btn_save_preset"):
            ok, msg = save_user_preset(
                username=username,
                preset_name=new_pname,
                plant_mode=st.session_state.get("rs_plant_mode", "Tüm Filo"),
                plants=st.session_state.get("rs_selected_plants", []),
                blocks=st.session_state.get("rs_selected_blocks", []),
                formats=st.session_state.get("rs_formats", ["PDF", "HTML", "Excel"]),
            )
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)
        if user_presets:
            st.divider()
            st.markdown("**Kayıtlı Taslaklarım**")
            del_name = st.selectbox("Silinecek Taslak", [p["preset_name"] for p in user_presets], key="rs_del_preset_sel")
            if st.button("🗑️ Seçili Taslağı Sil", width="stretch", key="rs_btn_del_preset"):
                ok_d, msg_d = delete_user_preset(username, del_name)
                if ok_d:
                    st.success(msg_d)
                    st.rerun()
                else:
                    st.error(msg_d)

st.markdown("<div style='margin-bottom: 6px;'></div>", unsafe_allow_html=True)

# ==============================================================================
# ADIM 1: SANTRAL KAPSAMI & TARİH ARALIĞI
# ==============================================================================
ver = st.session_state["rs_widget_ver"]
render_section_header("1️⃣ Santral Kapsamı ve Tarih Aralığı")

c_scope, c_date = st.columns([0.52, 0.48])

with c_scope:
    mode_opts = ["Tüm Filo", "Tek Santral", "Çoklu Seçim"] if len(allowed_plants) > 1 else ["Tek Santral"]
    cur_mode = st.session_state["rs_plant_mode"]
    if cur_mode not in mode_opts:
        cur_mode = mode_opts[0]
    plant_mode = st.radio(
        "Santral Seçim Modu",
        mode_opts,
        index=mode_opts.index(cur_mode),
        horizontal=True,
        key=f"rs_mode_radio_{ver}",
    )
    st.session_state["rs_plant_mode"] = plant_mode

    if plant_mode == "Tüm Filo":
        selected_plants = list(allowed_plants)
        st.caption(f"✅ Seçili kapsam: **Tüm {len(selected_plants)} RES santrali** ({', '.join(_plant_short_name(p) for p in selected_plants)})")
    elif plant_mode == "Tek Santral":
        def_p = st.session_state["rs_selected_plants"][0] if st.session_state["rs_selected_plants"] and st.session_state["rs_selected_plants"][0] in allowed_plants else allowed_plants[0]
        p_one = st.selectbox(
            "Santral Seçin",
            allowed_plants,
            index=allowed_plants.index(def_p),
            key=f"rs_single_plant_{ver}",
        )
        selected_plants = [p_one]
    else:
        def_multi = [p for p in st.session_state["rs_selected_plants"] if p in allowed_plants] or allowed_plants[:2]
        selected_plants = st.multiselect(
            "Santralleri Seçin",
            allowed_plants,
            default=def_multi,
            key=f"rs_multi_plant_{ver}",
        )
    st.session_state["rs_selected_plants"] = list(selected_plants)

with c_date:
    today = datetime.date.today()
    period_preset = st.radio(
        "Hızlı Dönem Seçimi",
        ["YTD (Yılbaşı–Bugün)", "Geçen Ay", "Son 30 Gün", "Son 7 Gün", "Özel"],
        horizontal=True,
        key="rs_period_preset",
    )
    if period_preset == "Son 7 Gün":
        def_start, def_end = today - datetime.timedelta(days=6), today
    elif period_preset == "Son 30 Gün":
        def_start, def_end = today - datetime.timedelta(days=29), today
    elif period_preset == "Geçen Ay":
        first_this = today.replace(day=1)
        def_end = first_this - datetime.timedelta(days=1)
        def_start = def_end.replace(day=1)
    elif period_preset == "YTD (Yılbaşı–Bugün)":
        def_start, def_end = datetime.date(today.year, 1, 1), today
    else:
        def_start = st.session_state.get("rs_custom_start", datetime.date(today.year, 1, 1))
        def_end = st.session_state.get("rs_custom_end", today)

    cd1, cd2 = st.columns(2)
    with cd1:
        start_date = st.date_input(
            "Başlangıç Tarihi",
            value=def_start,
            format="DD.MM.YYYY",
            key=f"rs_start_{period_preset}",
        )
    with cd2:
        end_date = st.date_input(
            "Bitiş Tarihi",
            value=def_end,
            format="DD.MM.YYYY",
            key=f"rs_end_{period_preset}",
        )
    if period_preset == "Özel":
        st.session_state["rs_custom_start"] = start_date
        st.session_state["rs_custom_end"] = end_date

# ==============================================================================
# ADIM 2: MODÜLER RAPOR & GRAFİK KATALOĞU (SADE 2 SÜTUNLU KARTLAR)
# ==============================================================================
render_section_header("2️⃣ Rapor İçeriği ve Grafik Seçimi")

c_qa1, c_qa2, c_qa3 = st.columns([0.16, 0.16, 0.68])
with c_qa1:
    if st.button("✅ Tümünü Seç", width="stretch", key="rs_sel_all"):
        st.session_state["rs_selected_blocks"] = list(ALL_BLOCK_IDS)
        st.session_state["rs_widget_ver"] += 1
        st.rerun()
with c_qa2:
    if st.button("🧹 Temizle", width="stretch", key="rs_sel_none"):
        st.session_state["rs_selected_blocks"] = []
        st.session_state["rs_widget_ver"] += 1
        st.rerun()
with c_qa3:
    n_sel_now = len(st.session_state.get("rs_selected_blocks", []))
    st.markdown(
        f"<div style='padding-top: 8px; font-size: 13px; color: #475569;'>"
        f"Seçili bölüm sayısı: <strong>{n_sel_now} / {len(ALL_BLOCK_IDS)}</strong> "
        f"<em>(Yalnızca işaretlediğiniz grafik ve tablolar hesaplanır)</em></div>",
        unsafe_allow_html=True,
    )

cur_blocks_set = set(st.session_state.get("rs_selected_blocks", []))
new_blocks_selected: List[str] = []

left_col, right_col = st.columns(2)
for g_idx, grp in enumerate(REPORT_GROUPS):
    target_col = left_col if (g_idx % 2 == 0) else right_col
    grp_block_ids = [b["id"] for b in grp["blocks"]]
    n_grp_on = sum(1 for bid in grp_block_ids if bid in cur_blocks_set)
    with target_col:
        with st.expander(f"{grp['title']}  ({n_grp_on}/{len(grp_block_ids)})", expanded=(n_grp_on > 0)):
            st.caption(grp["subtitle"])
            for blk in grp["blocks"]:
                checked = st.checkbox(
                    blk["label"],
                    value=(blk["id"] in cur_blocks_set),
                    help=blk["desc"],
                    key=f"rs_blk_{blk['id']}_{ver}",
                )
                if checked:
                    new_blocks_selected.append(blk["id"])

st.session_state["rs_selected_blocks"] = new_blocks_selected

# ==============================================================================
# ADIM 3: ÇIKTI FORMATLARI & RAPOR OLUŞTURMA
# ==============================================================================
render_section_header("3️⃣ Çıktı Formatı ve Rapor İndirme")

cf1, cf2, cf3 = st.columns([0.42, 0.34, 0.24])
with cf1:
    selected_formats = st.multiselect(
        "İndirilecek Formatlar",
        ["PDF", "HTML", "Excel"],
        default=st.session_state.get("rs_formats", ["PDF", "HTML", "Excel"]),
        key=f"rs_fmt_sel_{ver}",
        help="PDF: Baskı/sunum raporu | HTML: Canlı Plotly grafikli tek dosya | Excel: Çok sekmeli veri paketi",
    )
    st.session_state["rs_formats"] = list(selected_formats)
with cf2:
    default_title = (
        f"{_plant_short_name(selected_plants[0])} Santrali Performans & Operasyon Raporu"
        if len(selected_plants) == 1
        else f"Borusan EnBW Filo Raporu ({len(selected_plants)} Santral)"
    )
    report_title = st.text_input("Rapor Başlığı (Opsiyonel)", value=default_title, key="rs_report_title")
with cf3:
    st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
    generate_clicked = st.button(
        "⚡ Seçili Raporu Oluştur",
        type="primary",
        width="stretch",
        key="rs_btn_generate",
    )

if generate_clicked:
    if not selected_plants:
        st.error("Lütfen en az bir santral seçin.")
    elif start_date > end_date:
        st.error("Başlangıç tarihi bitiş tarihinden sonra olamaz.")
    elif not new_blocks_selected:
        st.error("Lütfen en az bir rapor/grafik bloğu işaretleyin.")
    elif not selected_formats:
        st.error("Lütfen en az bir çıktı formatı (PDF, HTML veya Excel) seçin.")
    else:
        prog_bar = st.progress(0.0, text="Rapor motoru başlatılıyor...")
        bundle = build_report_bundle(
            plants=selected_plants,
            start_date=start_date,
            end_date=end_date,
            selected_blocks=new_blocks_selected,
            generated_by=display_name,
            report_title=report_title.strip() or default_title,
            progress_cb=lambda p, m: prog_bar.progress(p, text=m),
        )

        out_files = {}
        slug_p = _plant_short_name(selected_plants[0]) if len(selected_plants) == 1 else f"Filo_{len(selected_plants)}Santral"
        slug_p = re.sub(r"[^A-Za-z0-9_-]+", "_", slug_p)
        fname_base = f"BorusanEnBW_{slug_p}_{start_date:%Y%m%d}_{end_date:%Y%m%d}"

        if "PDF" in selected_formats:
            prog_bar.progress(0.92, text="Kurumsal PDF oluşturuluyor...")
            out_files["PDF"] = (f"{fname_base}.pdf", export_bundle_to_pdf(bundle), "application/pdf")
        if "HTML" in selected_formats:
            prog_bar.progress(0.96, text="İnteraktif HTML oluşturuluyor...")
            out_files["HTML"] = (f"{fname_base}.html", export_bundle_to_html(bundle), "text/html")
        if "Excel" in selected_formats:
            prog_bar.progress(0.99, text="Excel veri paketi oluşturuluyor...")
            out_files["Excel"] = (f"{fname_base}.xlsx", export_bundle_to_excel(bundle), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

        prog_bar.empty()
        st.session_state["rs_generated_files"] = {
            "files": out_files,
            "sections_count": len(bundle.get("sections", [])),
            "warnings": bundle.get("warnings", []),
            "meta": bundle.get("meta", {}),
        }

# ------------------------------------------------------------------------------
# İndirme Paneli (Son Üretilen Rapor)
# ------------------------------------------------------------------------------
gen = st.session_state.get("rs_generated_files")
if gen and gen.get("files"):
    st.success(
        f"✅ Rapor hazır! **{gen['sections_count']} bölüm** oluşturuldu "
        f"({gen['meta'].get('start_date')} – {gen['meta'].get('end_date')})."
    )
    if gen.get("warnings"):
        with st.expander(f"⚠️ Veri Kapsamı Notları ({len(gen['warnings'])} uyarı)", expanded=False):
            for w in gen["warnings"]:
                st.warning(w)

    files_dict = gen["files"]
    dl_cols = st.columns(len(files_dict))
    icons = {"PDF": "📄 Kurumsal PDF İndir", "HTML": "🌐 İnteraktif HTML İndir", "Excel": "📊 Excel (.xlsx) İndir"}
    for col_box, (fmt, (fname, fbytes, mime)) in zip(dl_cols, files_dict.items()):
        with col_box:
            st.download_button(
                label=f"{icons.get(fmt, fmt)}  ({len(fbytes)/1024:.0f} KB)",
                data=fbytes,
                file_name=fname,
                mime=mime,
                width="stretch",
                type="primary" if fmt == "PDF" else "secondary",
                key=f"rs_dl_{fmt}_{fname}",
            )
