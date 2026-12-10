"""
Çoklu OEM Duruş Elleçleme Motoru Sekmesi (Faz 4).
Akış: Aktif Saha -> Sadece o sahadaki üreticiler -> Dinamik yükleyiciler ->
Tek butonla elleçleme & IEC kayıp & Excel/PDF -> Onaylı kapsamlı upsert.
"""

import hashlib
import io
import re
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd
import streamlit as st

from processing.downtime import (
    TurbineOwnershipError,
    get_engine,
    list_engines_for_plant,
)
from processing.downtime.engines.gamesa.engine import detect_has_ready
from processing.downtime.engines.gamesa.pipeline import consolidate_raw_file
from processing.downtime.upsert import apply_scoped_upsert, preview_scoped_upsert
from processing.loss import calculate_event_production_losses, consolidate_wind_sheets
from processing.reporting import (
    compute_executive_analytics,
    export_to_excel_bytes,
    generate_executive_pdf_report,
)

MAX_PREVIEW_ROWS = 1000


def _slug_key(val: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]", "_", str(val or ""))


@st.cache_data(show_spinner=False, max_entries=8)
def _cached_gamesa_precheck(alarm_sha: str, alarm_bytes: bytes) -> bool:
    """Gamesa dosyasında READY satırı olup olmadığını SHA-256 bazlı önbellekle kontrol eder."""
    cons = consolidate_raw_file(io.BytesIO(alarm_bytes))
    df_valid = cons[0]
    return detect_has_ready(df_valid)


@st.cache_data(show_spinner=False, max_entries=8)
def _cached_run_pipeline(
    cache_key: str,
    plant_name: str,
    oem: str,
    alarm_bytes: Any,
    alarm_name: str,
    wind_bytes: Optional[bytes],
    include_ready: Optional[bool],
    turbines_tuple: tuple,
) -> Dict[str, Any]:
    """
    Ağır elleçleme + rüzgar konsolidasyonu + IEC kayıp + Excel/PDF üretimini
    dosya SHA + motor versiyonu + parametre anahtarıyla önbellekler.
    """
    engine = get_engine(oem)
    alarm_payload = list(alarm_bytes) if isinstance(alarm_bytes, tuple) else alarm_bytes
    inputs: Dict[str, Any] = {"alarm_log": alarm_payload}
    if wind_bytes:
        inputs["wind_speed"] = wind_bytes

    res = engine.run(
        inputs,
        plant_name=plant_name,
        file_name=alarm_name,
        include_ready=include_ready,
        validate_ownership=True,
    )

    bundle: Dict[str, Any] = dict(res.audit or {})
    df_events = res.df_events.copy()
    bundle["df_net_audit"] = df_events
    bundle["oem"] = res.oem
    bundle["engine_version"] = res.engine_version
    bundle["quality_warnings"] = list(res.quality_warnings or [])

    if wind_bytes:
        wbun = consolidate_wind_sheets(wind_bytes, expected_turbines=list(turbines_tuple))
        if "error" in wbun:
            bundle["wind_error"] = wbun["error"]
        else:
            bundle["wind_bundle"] = wbun
            df_loss = calculate_event_production_losses(df_events, wbun, plant_name=plant_name)
            bundle["df_net_audit"] = df_loss
            bundle["wind_display"] = wbun.get("df_display", pd.DataFrame())
            bundle["saha_kesintileri"] = wbun.get("saha_kesintileri", [])
            missing_curves = df_loss.attrs.get("missing_curve_turbines", [])
            if missing_curves:
                bundle["missing_curve_turbines"] = missing_curves

            analytics = compute_executive_analytics(df_loss)
            bundle["analytics"] = analytics
            bundle["pdf_bytes"] = generate_executive_pdf_report(
                analytics,
                file_name=alarm_name,
                plant_name=plant_name,
            )

    bundle["excel_bytes"] = export_to_excel_bytes(bundle)
    return bundle


def render_downtime_engine_tab(
    active_plant: str,
    clear_upload_caches_fn=None,
    embedded: bool = False,
    can_commit: bool = True,
) -> None:
    """Çoklu OEM duruş elleçleme motoru bileşenini çizer."""
    safe_plant = _slug_key(active_plant)
    if not embedded:
        st.markdown(f"### ⚙️ OEM Duruş Elleçleme Motoru — `{active_plant}`")
    st.caption(
        "Seçili sahada yalnızca bu sahaya kayıtlı türbin üreticileri listelenir. "
        "Sisteme ekleme işlemi yalnızca seçilen üreticinin türbinlerini ve tarih aralığını günceller; "
        "diğer üreticilerin kayıtları korunur."
    )

    oem_items = list_engines_for_plant(active_plant)
    if not oem_items:
        st.warning(f"'{active_plant}' sahası için `turbine_metadata.json` içinde türbin tanımı bulunamadı.")
        return

    # 1. Üretici Seçimi (Sadece bu sahaya ait olanlar)
    by_label = {item["label"]: item for item in oem_items}
    labels = list(by_label.keys())

    if len(labels) == 1:
        selected_label = labels[0]
        st.selectbox(
            "Türbin Üreticisi (Sahada tek üretici bulunduğu için otomatik kilitli):",
            options=labels,
            index=0,
            disabled=True,
            key=f"oem_sel_single_{safe_plant}",
        )
    else:
        selected_label = st.selectbox(
            "1. Türbin Üreticisini Seçin:",
            options=labels,
            index=0,
            key=f"oem_sel_multi_{safe_plant}",
        )

    selected_item = by_label[selected_label]
    selected_oem = selected_item["oem"]
    safe_oem = _slug_key(selected_oem)

    if not selected_item["ready"]:
        st.info(
            f"⏳ **'{selected_oem}'** üreticisi için elleçleme kuralları ve golden doğrulama verisi henüz tanımlanmadı. "
            "Kurallar tanımlanana kadar bu üretici için otomatik elleçleme başlatılamaz."
        )
        return

    engine = get_engine(selected_oem)
    specs = engine.required_inputs()

    # 2. Seçilen Üreticiye Göre Dinamik Dosya Yükleyiciler & Minimum Tag Listesi
    st.markdown(f"**📂 `{selected_oem}` Ham Alarm / Event Log Yükle**")
    visible_specs = [s for s in specs if not (embedded and s.key == "wind_speed")]
    with st.expander(f"📋 {selected_oem} İçin Minimum Gerekli Tag / Sütun Listesi", expanded=not embedded):
        tag_lines = []
        for spec in visible_specs:
            req_str = ", ".join(f"`{t}`" for t in getattr(spec, "required_tags", ()) or ())
            rec_str = ", ".join(f"`{t}`" for t in getattr(spec, "recommended_tags", ()) or ())
            line = f"* **{spec.label}:**"
            if req_str:
                line += f" Zorunlu sütun/taglar → {req_str}"
            if rec_str:
                line += f" &nbsp;|&nbsp; Önerilen → {rec_str}"
            tag_lines.append(line)
        st.markdown("\n".join(tag_lines))

    cols = st.columns(len(visible_specs)) if len(visible_specs) > 1 else [st.container()]
    uploaded_files: Dict[str, Any] = {}
    for idx, spec in enumerate(visible_specs):
        with cols[idx]:
            allow_multi = (
                spec.key == "alarm_log"
                and (
                    "csv" in [str(ft).lower() for ft in spec.file_types]
                    or selected_oem.lower() == "vestas"
                )
            )
            uploaded_files[spec.key] = st.file_uploader(
                spec.label,
                type=list(spec.file_types),
                accept_multiple_files=allow_multi,
                key=f"oem_up_{safe_plant}_{safe_oem}_{spec.key}",
                help=spec.help_text,
            )
            if spec.key == "wind_speed":
                st.caption(
                    "💡 Bu kutu yalnızca soldaki arızaların MWh kaybını ve PDF raporunu hesaplamak içindir; "
                    "genel 10 dk SCADA yüklemesi **Veri Yükleme & Saha Özeti** sekmesinden yapılır."
                )

    alarm_file = uploaded_files.get("alarm_log")
    if not alarm_file:
        st.info(f"💡 Devam etmek için **{selected_oem}** alarm/olay dosyasını yükleyin.")
        return

    if isinstance(alarm_file, list):
        alarm_bytes: Any = tuple((f.name, f.getvalue()) for f in alarm_file)
        alarm_name = alarm_file[0].name if len(alarm_file) == 1 else f"{len(alarm_file)} dosya"
        h_all = hashlib.sha256()
        for fn, fb in alarm_bytes:
            h_all.update(fn.encode("utf-8", errors="ignore"))
            h_all.update(fb)
        alarm_sha = h_all.hexdigest()
    else:
        alarm_bytes = alarm_file.getvalue()
        alarm_name = alarm_file.name
        alarm_sha = hashlib.sha256(alarm_bytes).hexdigest()

    wind_file = uploaded_files.get("wind_speed")
    wind_bytes = wind_file.getvalue() if wind_file else None
    wind_sha = hashlib.sha256(wind_bytes).hexdigest() if wind_bytes else "none"

    # Gamesa için dinamik READY tespiti ve mod seçici
    include_ready: Optional[bool] = None
    if selected_oem.lower() == "gamesa":
        try:
            has_ready = _cached_gamesa_precheck(alarm_sha, alarm_bytes)
            opt_ready = "Run & Ready (Önerilen)" if has_ready else "Run & Ready"
            opt_run = "Sadece Run" if has_ready else "Sadece Run (Önerilen)"
            mode_choice = st.radio(
                "Hesaplama Modu Seçin:",
                options=[opt_ready, opt_run],
                index=0 if has_ready else 1,
                horizontal=True,
                key=f"oem_gamesa_mode_{safe_plant}_{alarm_sha[:12]}",
            )
            include_ready = mode_choice.startswith("Run & Ready")
        except Exception as e:
            st.error(f"Dosya ön kontrolünde hata: {e}")
            return

    # 3. Tek Butonla Elleçleme & Kayıp Hesabı
    cache_key = f"{safe_plant}|{selected_oem}|{engine.version}|{alarm_sha}|{wind_sha}|{include_ready}"
    state_slot = f"oem_bundle_{safe_plant}_{safe_oem}"

    btn_run = st.button(
        f"🚀 {selected_oem} Elleçleme ve Analizi Başlat",
        type="primary",
        width="stretch",
        key=f"oem_run_btn_{safe_plant}_{safe_oem}",
    )

    if btn_run:
        from views.components.upload_overlay import (
            render_pending_upload_result_modal,
            render_upload_overlay,
            set_upload_result_modal,
        )
        _ev_overlay = st.empty()
        render_upload_overlay(
            _ev_overlay,
            f"⏳ {selected_oem} Event Log İşleniyor...",
            "Alarm ve duruş kayıtları analiz ediliyor, lütfen bekleyin...",
        )
        with st.spinner(f"⏳ {selected_oem} motoru çalıştırılıyor ve sonuçlar hazırlanıyor..."):
            try:
                bundle = _cached_run_pipeline(
                    cache_key=cache_key,
                    plant_name=active_plant,
                    oem=selected_oem,
                    alarm_bytes=alarm_bytes,
                    alarm_name=alarm_name,
                    wind_bytes=wind_bytes,
                    include_ready=include_ready,
                    turbines_tuple=tuple(selected_item["turbines"]),
                )
                st.session_state[state_slot] = (cache_key, bundle)
                _ev_overlay.empty()
            except TurbineOwnershipError as own_err:
                _ev_overlay.empty()
                st.error(f"⛔ **Türbin Doğrulama Hatası:** {own_err}")
                set_upload_result_modal("error", "Türbin Doğrulama Hatası", str(own_err))
                render_pending_upload_result_modal()
                return
            except Exception as err:
                _ev_overlay.empty()
                st.error(f"❌ Elleçleme sırasında hata oluştu: {err}")
                set_upload_result_modal("error", "Event Log İşleme Başarısız", str(err))
                render_pending_upload_result_modal()
                return

    stored = st.session_state.get(state_slot)
    if not stored or stored[0] != cache_key:
        return

    bundle = stored[1]
    df_net: pd.DataFrame = bundle.get("df_net_audit", pd.DataFrame())
    excel_bytes: bytes = bundle.get("excel_bytes", b"")
    analytics = bundle.get("analytics")
    pdf_bytes = bundle.get("pdf_bytes")
    has_loss = analytics is not None and "Lost kWh (Düzeltmesiz)" in df_net.columns

    st.markdown("---")
    st.success(f"✅ **{selected_oem}** elleçlemesi tamamlandı: **{len(df_net):,} adet duruş kaydı** üretildi.")

    # Kalite ve kesinti uyarıları
    if bundle.get("wind_error"):
        st.error(f"⚠️ Rüzgar dosyası okunamadı: {bundle['wind_error']}")
    for sk in bundle.get("saha_kesintileri", []):
        st.error(f"⚠️ **Saha Geneli Kesinti:** {sk.get('text')}")
    if bundle.get("missing_curve_turbines"):
        st.warning(
            "⚠️ Güç eğrisi veya metadata eksik olduğu için kayıp hesaplanamayan türbinler (0 yazılmadı): "
            f"{', '.join(bundle['missing_curve_turbines'])}"
        )
    for qw in bundle.get("quality_warnings") or []:
        st.warning(f"⚠️ {qw}")

    # İndirme ve PDF önizleme
    c_dl1, c_dl2 = st.columns(2)
    with c_dl1:
        st.download_button(
            label="📥 ELLEÇLENMİŞ EXCEL'İ İNDİR (.xlsx - 9 Sütun)",
            data=excel_bytes,
            file_name=f"{Path(alarm_name).stem.replace(' ', '_')}_{selected_oem}_Ellecilmis.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
            key=f"oem_dl_xlsx_{safe_plant}_{safe_oem}",
        )
    with c_dl2:
        if has_loss and pdf_bytes:
            st.download_button(
                label="📄 YÖNETİCİ RAPORUNU İNDİR (.pdf)",
                data=pdf_bytes,
                file_name=f"{Path(alarm_name).stem.replace(' ', '_')}_{selected_oem}_Yonetici_Raporu.pdf",
                mime="application/pdf",
                width="stretch",
                key=f"oem_dl_pdf_{safe_plant}_{safe_oem}",
            )

    # Önizleme tablosu (≤ 1.000 satır)
    if len(df_net) > MAX_PREVIEW_ROWS:
        st.info(f"Önizleme: ilk {MAX_PREVIEW_ROWS:,} satır gösteriliyor (Toplam: {len(df_net):,}).")
    st.dataframe(df_net.head(MAX_PREVIEW_ROWS), width="stretch", hide_index=True)

    # 4. Onaylı Kapsamlı Upsert ("Sisteme Ekle")
    st.markdown("---")
    st.markdown("#### 💾 3. Sisteme Ekle (Kapsamlı Güncelleme)")
    try:
        prev = preview_scoped_upsert(active_plant, df_net, selected_oem)
        t_min_s = prev["time_min"].strftime("%d.%m.%Y %H:%M") if pd.notna(prev["time_min"]) else "-"
        t_max_s = prev["time_max"].strftime("%d.%m.%Y %H:%M") if pd.notna(prev["time_max"]) else "-"
        st.info(
            f"📌 **Ekleme Özeti ({active_plant} / {selected_oem}):** "
            f"**{prev['turbine_count']} türbin** (`{t_min_s}` – `{t_max_s}`) aralığında "
            f"**{prev['delete_count']:,} eski kayıt** yenilenecek, **{prev['insert_count']:,} yeni kayıt** eklenecek. "
            f"Diğer üretici/tarih kapsamındaki **{prev['preserved_count']:,} kayıt** dokunulmadan korunacaktır."
        )

        if not can_commit:
            st.info("ℹ️ Sisteme kalıcı ekleme işlemi sistem yöneticisi veya yetkili editör izni gerektirir.")
        elif st.button(
            f"✅ Onayla ve '{active_plant}' Sistemine Ekle",
            type="primary",
            key=f"oem_commit_btn_{safe_plant}_{safe_oem}",
        ):
            from views.components.upload_overlay import render_upload_overlay, set_upload_result_modal
            _commit_overlay = st.empty()
            render_upload_overlay(
                _commit_overlay,
                "⏳ Event Log Sisteme Ekleniyor...",
                "Yedek alınıyor, atomik kayıt yapılıyor ve günlük özetler hazırlanıyor...",
            )
            with st.spinner("Yedek alınıyor ve atomik olarak kaydediliyor..."):
                df_merged, summary = apply_scoped_upsert(
                    plant_name=active_plant,
                    df_new=df_net,
                    oem=selected_oem,
                    engine_version=engine.version,
                    source_sha=alarm_sha,
                    create_backup=True,
                    save_to_disk=True,
                )
                if clear_upload_caches_fn:
                    clear_upload_caches_fn(active_plant)
                try:
                    from services.ingestion_service import prebuild_plant_summaries
                    prebuild_plant_summaries(
                        active_plant,
                        use_density=st.session_state.get("use_air_density_correction", True),
                    )
                except Exception:
                    pass
                st.session_state["df_event"] = df_merged
                bak_note = f" (Yedek: {Path(summary['backup_path']).name})" if summary.get("backup_path") else ""
                _ok_ev = (
                    f"'{active_plant}' ({selected_oem}) olay kayıtları sisteme eklendi! "
                    f"Toplam {summary['total_after']:,} kayıt güncel.{bak_note}"
                )
                st.session_state["upload_success_banner"] = _ok_ev
                set_upload_result_modal("success", "Dosya Başarıyla Yüklendi!", _ok_ev)
                st.rerun()
    except Exception as e_up:
        from views.components.upload_overlay import render_pending_upload_result_modal, set_upload_result_modal
        st.error(f"Sisteme ekleme önizlemesi/kaydı başarısız: {e_up}")
        set_upload_result_modal("error", "Sisteme Ekleme Başarısız", str(e_up))
        render_pending_upload_result_modal()
