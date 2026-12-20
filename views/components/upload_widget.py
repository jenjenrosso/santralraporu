"""
Ortak veri yukleme bileseni (SCADA + Event Log).

views/0_Veri_Yukleme.py sayfasiyla Hub menudeki "Veri Yukleme" expander'i
ayni fonksiyonlari kullanir; yukleme/isleme mantigi tek yerdedir.
"""
import logging
import pandas as pd
import streamlit as st

logger = logging.getLogger(__name__)


def detect_sheet(sheet_names, kind):
    """Sheet ismine göre varsayılan sayfayı bulur (SCADA vs Event Log)."""
    keys = (['10min', 'scada', '10 min', '10_min', 'üretim', 'uretim', 'raw', 'sensör', 'sensor', 'tag']
            if kind == 'scada'
            else ['event', 'olay', 'arıza', 'ariza', 'duruş', 'durus', 'log', 'alarm'])
    for s in sheet_names:
        if any(k in str(s).lower().strip() for k in keys):
            return s
    return sheet_names[0] if sheet_names else None


def resolve_sheet(xls, kind, file_name, ui, key_suffix=""):
    """Tek sayfaysa onu kullanır; çok sayfaysa kullanıcıya seçtirir (varsayılan: otomatik tespit)."""
    names = list(xls.sheet_names)
    if len(names) == 1:
        return names[0]
    default = detect_sheet(names, kind) or names[0]
    label = "SCADA sayfası seç" if kind == 'scada' else "Event sayfası seç"
    return ui.selectbox(label, names, index=names.index(default),
                        key=f"sheet_{kind}_{key_suffix}_{file_name}")


def clear_upload_caches(active_plant):
    """Yükleme sonrası tüm önbellekleri tek seferde temizler ve fiziksel RAM'i tahliye eder."""
    from loaders.parquet_loader import load_parquet_cached
    from services.ingestion_service import invalidate_plant_daily_caches
    from utils.state_manager import release_os_memory
    
    # Oturumdaki ağır tam yükleme çerçevelerini ve tarih/metadata önbelleklerini temizle
    for k in ('df_scada', 'df_event', 'df_scada_recent', '_plant_desc',
              'global_date_picker', 'global_start_date', 'global_end_date',
              'active_filter_mode', '_date_filter_plant'):
        st.session_state.pop(k, None)
    for k in [k for k in list(st.session_state.keys()) if str(k).startswith('global_date_picker_widget_')]:
        st.session_state.pop(k, None)

    getattr(load_parquet_cached, 'clear', lambda: None)()
    st.cache_data.clear()
    invalidate_plant_daily_caches(active_plant)
    try:
        from data_processor import get_or_load_daily_summary
        get_or_load_daily_summary.clear()
    except Exception as ex_clr:
        logger.debug(f"Streamlit cache clear çağrısı atlandı: {ex_clr}")

    try:
        import pyarrow as pa
        pa.default_memory_pool().release_unused()
    except Exception:
        pass
    release_os_memory()


_BIFF_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _is_biff_xls(file_obj) -> bool:
    """Dosyanın eski Excel 97-2003 BIFF (.xls) formatında olup olmadığını tespit eder."""
    name = str(getattr(file_obj, "name", "") or "").lower()
    if name.endswith(".xls") and not name.endswith(".xlsx"):
        return True
    try:
        if hasattr(file_obj, "seek") and hasattr(file_obj, "read"):
            pos = file_obj.tell()
            file_obj.seek(0)
            head = file_obj.read(8)
            file_obj.seek(pos)
            if head == _BIFF_MAGIC:
                return True
    except Exception:
        pass
    return False


def _open_excel_file(file_obj) -> pd.ExcelFile:
    """Streamlit UploadedFile veya dosya yolundan .xlsx/.xls uyumlu ExcelFile açar."""
    if hasattr(file_obj, "seek"):
        try:
            file_obj.seek(0)
        except Exception:
            pass
    if _is_biff_xls(file_obj):
        return pd.ExcelFile(file_obj, engine="xlrd")
    return pd.ExcelFile(file_obj)


def _detect_header_row(xls_s: pd.ExcelFile, sheet_name, max_scan: int = 10) -> int:
    """Vestas 'Collected Data Viewer' gibi üst başlık satırlı Excel'lerde gerçek kolon satırını bulur."""
    try:
        preview = pd.read_excel(xls_s, sheet_name=sheet_name, header=None, nrows=max_scan)
        for idx, row in preview.iterrows():
            cells = [str(v).strip().lower() for v in row.values[:10] if pd.notna(v) and str(v).strip()]
            if any(c in ("pctimestamp", "timestamp", "pc timestamp", "tarih", "date/time", "datetime") or "pctimestamp" in c for c in cells):
                return int(idx)
    except Exception:
        pass
    return 0


def read_scada_excel_smart(scada_file, sheet_name, ui=None):
    """
    Standart SCADA Excel (.xlsx / .xls), GE WindSCADA (MeterReading_OperationalData),
    Gamesa XMinutals (çok sekmeli) veya Nordex (.csv) dosyalarını otomatik tespit edip okur.
    """
    from processing.scada.ge_windscada import is_ge_windscada_excel, parse_ge_windscada_excel
    from processing.scada.gamesa_xminutals import is_gamesa_xminutals_excel, parse_gamesa_xminutals_excel
    from processing.scada.vestas_multisheet import is_vestas_multisheet_excel, parse_vestas_multisheet_excel
    from processing.scada.nordex_csv import is_nordex_scada_csv, parse_nordex_scada_csv

    if is_nordex_scada_csv(scada_file):
        df_nx, nx_warnings = parse_nordex_scada_csv(scada_file)
        if ui is not None:
            for w in nx_warnings:
                ui.info(f"ℹ️ {w}")
        return df_nx, "Nordex CSV (10 Dk)"

    if not _is_biff_xls(scada_file):
        if is_ge_windscada_excel(scada_file):
            df_ge, ge_warnings = parse_ge_windscada_excel(scada_file)
            if ui is not None:
                for w in ge_warnings:
                    ui.warning(f"⚠️ {w}")
            return df_ge, "GE WindSCADA"

        if is_gamesa_xminutals_excel(scada_file):
            df_gm, gm_warnings = parse_gamesa_xminutals_excel(scada_file)
            if ui is not None:
                for w in gm_warnings:
                    ui.info(f"ℹ️ {w}")
            return df_gm, "Gamesa XMinutals (Tüm Sekmeler)"

        if is_vestas_multisheet_excel(scada_file):
            df_vm, vm_warnings = parse_vestas_multisheet_excel(scada_file)
            if ui is not None:
                for w in vm_warnings:
                    ui.info(f"ℹ️ {w}")
            return df_vm, "Vestas Çok-Sekmeli SCADA (Tüm Metrikler)"

    xls_s = _open_excel_file(scada_file)
    hdr_row = _detect_header_row(xls_s, sheet_name)
    return pd.read_excel(xls_s, sheet_name=sheet_name, header=hdr_row), sheet_name


def _upload_size_limits_mb():
    """Tek dosya / toplam yükleme üst limiti (MB). Env ile ayarlanabilir."""
    import os as _os

    def _num(key, default):
        try:
            return float(_os.getenv(key, default))
        except Exception:
            return float(default)

    return _num("UPLOAD_MAX_SINGLE_MB", 150.0), _num("UPLOAD_MAX_TOTAL_MB", 300.0)


def _check_upload_size_limits(files, ui):
    """Boyut aşımında OOM yerine açık hata verip False döner (yükleme durur)."""
    single_mb, total_mb = _upload_size_limits_mb()
    total = 0.0
    for f in files:
        try:
            sz = float(getattr(f, "size", 0) or 0)
        except Exception:
            sz = 0.0
        total += sz
        if sz > single_mb * 1024 * 1024:
            (ui or st).error(
                f"⛔ Dosya boyutu limiti aşıldı: `{getattr(f, 'name', '?')}` "
                f"({sz / 1048576:.1f} MB > {single_mb:.0f} MB). "
                f"Dosyayı bölerek yükleyin (sunucu RAM koruması)."
            )
            return False
    if total > total_mb * 1024 * 1024:
        (ui or st).error(
            f"⛔ Toplam yükleme boyutu limiti aşıldı "
            f"({total / 1048576:.1f} MB > {total_mb:.0f} MB). "
            f"Dosyaları gruplar halinde yükleyin (sunucu RAM koruması)."
        )
        return False
    return True


def process_uploaded_files(
    active_plant,
    safe_plant,
    scada_file,
    event_file,
    ui,
    key_suffix="",
    selected_scada_oem=None,
    expected_scada_turbines=None,
    status_box=None,
    is_editor_authorized=True,
):
    """Yuklenen dosyalari isleyip parquet'a yazar. Islem yapildiysa True doner.

    Commit/yazma oncesi ikinci savunma hatti: saha yetkisi (`is_plant_authorized`)
    yoksa hicbir dosya yazilmadan hata doner ve warning loglanir.
    """
    try:
        from utils.role_manager import is_plant_authorized as _ipa_uw_proc
        _plant_ok = bool(_ipa_uw_proc(active_plant))
    except Exception as exc_uw_proc:
        logger.warning("process_uploaded_files saha yetkisi denetlenemedi (%s): %s", active_plant, exc_uw_proc)
        _plant_ok = False
    if not (bool(is_editor_authorized) and _plant_ok):
        logger.warning(
            "Yetkisiz veri yükleme/yazma denemesi engellendi (plant=%s, editor=%s, plant_ok=%s).",
            active_plant, is_editor_authorized, _plant_ok,
        )
        try:
            _err_ui = status_box or ui
            if _err_ui is not None:
                _err_ui.error("Bu santral için veri yükleme/yazma yetkiniz yok.")
        except Exception:
            pass
        return False

    from services.ingestion_service import (
        ingest_scada_dataframe,
        ingest_event_dataframe,
        validate_scada_turbine_scope,
    )
    from processing.scada.ge_windscada import is_ge_windscada_excel
    from processing.scada.gamesa_xminutals import is_gamesa_xminutals_excel
    from processing.scada.vestas_multisheet import is_vestas_multisheet_excel
    from processing.scada.nordex_csv import is_nordex_scada_csv

    from views.components.upload_overlay import (
        render_pending_upload_result_modal,
        render_upload_overlay,
        set_upload_result_modal,
    )
    overlay_slot = st.empty()

    processed_any = False
    scada_done = False
    parts_loaded = []
    target_ui = status_box or ui

    scada_list = scada_file if isinstance(scada_file, list) else ([scada_file] if scada_file else [])

    # P2-Y6: read_excel/concat öncesi boyut kapısı (OOM yerine açık hata).
    _size_files = list(scada_list)
    if event_file:
        _size_files.append(event_file)
    if not _check_upload_size_limits(_size_files, target_ui):
        overlay_slot.empty()
        return False

    if scada_list:
        try:
            label_title = f"'{scada_list[0].name}'" if len(scada_list) == 1 else f"{len(scada_list)} adet SCADA dosyası"
            with target_ui.status(f"⏳ {label_title} işleniyor...", expanded=True) as st_box:
                raw_frames = []
                labels_used = []
                for idx_f, sf in enumerate(scada_list, start=1):
                    st_box.write(f"1/3 Dosya okunuyor ({idx_f}/{len(scada_list)}): `{sf.name}`...")
                    if is_nordex_scada_csv(sf) or (
                        not _is_biff_xls(sf)
                        and (is_ge_windscada_excel(sf) or is_gamesa_xminutals_excel(sf) or is_vestas_multisheet_excel(sf))
                    ):
                        scada_sheet = "ALL_SHEETS"
                    else:
                        xls_s = _open_excel_file(sf)
                        scada_sheet = resolve_sheet(xls_s, 'scada', sf.name, ui, f"{key_suffix}{safe_plant}_{idx_f}")
                    df_part, resolved_lbl = read_scada_excel_smart(sf, scada_sheet, ui=ui)
                    validate_scada_turbine_scope(
                        df_part,
                        active_plant,
                        selected_oem=selected_scada_oem,
                        expected_turbines=expected_scada_turbines,
                    )
                    raw_frames.append(df_part)
                    labels_used.append(str(resolved_lbl))

                # Wide çerçeveleri yalnızca birleştir; kanonik kolon birleştirme
                # (coalesce) long veri içindir. Wide'a önceden uygulanırsa
                # 'WTG01_Active Power', 'WTG02_Active Power' gibi ayrı türbin
                # kolonları tek kanonik kolona indirilip silinir ve güç/rüzgar/
                # sıcaklık verisi kaybolur. Doğru sıra: concat -> process_scada_data
                # (wide->long) -> ingestion içinde kanonik coalesce.
                df_scada_raw = (
                    raw_frames[0]
                    if len(raw_frames) == 1
                    else pd.concat(raw_frames, ignore_index=True)
                )
                temp_candidates = [
                    c for c in df_scada_raw.columns
                    if any(k in str(c).lower() for k in ['ambient temp', 'dış ortam', 'sicaklik', 'temperature'])
                    and not any(ex in str(c).lower() for ex in ['phase', 'bearing', 'gear', 'gen'])
                ]
                has_valid_temp = False
                for tc in temp_candidates:
                    s_t = pd.to_numeric(df_scada_raw[tc], errors='coerce').dropna()
                    if not s_t.empty and (s_t.abs() > 1e-6).any():
                        has_valid_temp = True
                        break
                if not has_valid_temp:
                    st.session_state['upload_temp_warning'] = (
                        f"⚠️ '{active_plant}' SCADA dosyasında geçerli Dış Ortam Sıcaklığı (°C) bulunamadı veya tamamen sıfır. "
                        "IEC 61400-12-1 hava yoğunluğu düzeltmesi için sıcaklık verisi zorunludur."
                    )
                else:
                    st.session_state.pop('upload_temp_warning', None)
                st_box.write("2/3 SCADA birleştiriliyor ve diske yazılıyor...")
                render_upload_overlay(overlay_slot, "⏳ SCADA Verisi Yükleniyor...", "2/3 SCADA birleştiriliyor ve diske yazılıyor...")
                st.session_state['df_scada'] = ingest_scada_dataframe(
                    df_scada_raw,
                    active_plant,
                    selected_oem=selected_scada_oem,
                    expected_turbines=expected_scada_turbines,
                )
                st.session_state['last_uploaded_scada_key'] = f"{active_plant}_scada_{selected_scada_oem or 'AUTO'}_{len(scada_list)}"
                parts_loaded.append(f"SCADA ({', '.join(dict.fromkeys(labels_used))})")
                processed_any = True
                scada_done = True
                st_box.update(label="✅ SCADA verisi diske kaydedildi, özetler hazırlanıyor...", state="running")
        except Exception as e:
            overlay_slot.empty()
            target_ui.error(f"SCADA dosyası işlenirken hata oluştu: {e}")
            set_upload_result_modal("error", "SCADA Yükleme Başarısız", f"SCADA dosyası işlenirken hata oluştu:\n\n`{e}`")
            render_pending_upload_result_modal()

    if event_file:
        try:
            with st.spinner("Event Log dosyası işleniyor... Lütfen bekleyin."):
                is_gamesa_aws = 'AWS' in str(event_file.name).upper() or 'GAMESA' in str(event_file.name).upper()
                if is_gamesa_aws:
                    upload_key_e = f"{active_plant}_event_{event_file.name}_ALL_SHEETS"
                else:
                    xls_e = pd.ExcelFile(event_file)
                    event_sheet = resolve_sheet(xls_e, 'event', event_file.name, ui, f"{key_suffix}{safe_plant}")
                    upload_key_e = f"{active_plant}_event_{event_file.name}_{event_sheet}"

                if st.session_state.get('last_uploaded_event_key') != upload_key_e:
                    if is_gamesa_aws:
                        from loaders.event_processor import parse_gamesa_aws_excel
                        df_event_raw = parse_gamesa_aws_excel(event_file)
                        sheet_lbl = "Tüm Sayfalar (AWS)"
                    else:
                        df_event_raw = pd.read_excel(xls_e, sheet_name=event_sheet)
                        sheet_lbl = event_sheet

                    st.session_state['df_event'] = ingest_event_dataframe(
                        df_event_raw,
                        active_plant,
                        df_scada=st.session_state.get('df_scada'),
                        pc_mapping=st.session_state.get('pc_mapping', {}),
                        pc_curves=st.session_state.get('pc_curves', {}),
                        use_density=st.session_state.get('use_air_density_correction', True),
                        skip_merge=is_gamesa_aws,
                    )
                    st.session_state['last_uploaded_event_key'] = upload_key_e
                    parts_loaded.append(f"Event Log ({sheet_lbl})")
                    processed_any = True
        except Exception as e:
            ui.error(f"Event Log dosyası işlenirken hata oluştu: {e}")

    if processed_any:
        clear_upload_caches(active_plant)
        # Majör duruş kayıtları ÖNCE güncellenir; ardından günlük özetler güncel
        # majör DB ile tek seferde üretilir (bayat parquet önlenir).
        if scada_done:
            try:
                from services.major_downtime_service import refresh_major_downtimes_for_plant
                render_upload_overlay(overlay_slot, "⏳ Majör Kayıplar Güncelleniyor...", "2/3 Majör duruş kayıtları yeni SCADA rüzgarıyla güncelleniyor...")
                with st.spinner("Majör duruş kayıpları yeni SCADA rüzgarıyla güncelleniyor..."):
                    _md_ref = refresh_major_downtimes_for_plant(active_plant)
                if _md_ref.get("updated", 0) > 0:
                    st.toast(
                        f"🔄 {_md_ref['updated']} majör duruş kaydı yeni SCADA rüzgarıyla otomatik güncellendi."
                    )
            except Exception as _ex_mdr:
                logger.debug("Majör duruş otomatik yenileme atlandı: %s", _ex_mdr)
        try:
            from services.ingestion_service import prebuild_plant_summaries
            render_upload_overlay(overlay_slot, "⏳ Özetler Hazırlanıyor...", "3/3 Günlük özet ve yoğunluk dosyaları güncelleniyor...")
            with st.spinner("Günlük özet ve yoğunluk dosyaları önceden hazırlanıyor (sonraki sayfa geçişleri için)..."):
                prebuild_plant_summaries(
                    active_plant,
                    use_density=st.session_state.get('use_air_density_correction', True),
                )
        except Exception as _ex_pre:
            logger.debug("Özet ön-hazırlık atlandı: %s", _ex_pre)
        if scada_done:
            try:
                from services.ingestion_service import LAST_GAPFILL, LAST_BOUNDARY_TRIM
                _gap = LAST_GAPFILL.get(active_plant)
                if _gap:
                    parts_loaded.append(f"{_gap[0]:,} eksik dilim arıza olarak dolduruldu")
                _btrim = LAST_BOUNDARY_TRIM.get(active_plant)
                if _btrim:
                    _bt_desc = ", ".join(f"{x['date']} ({x['rows']} satır)" for x in _btrim)
                    parts_loaded.append(f"sınır sızıntısı temizlendi: {_bt_desc}")
            except Exception as e:
                logger.debug("sessiz gecildi [Exception/gec] <modul>: %s", e)
        
        # Ekranın ortasında kalıcı onay penceresi (teknisyen 'Tamam' diyene kadar ekranda kalır)
        _ok_msg = f"'{active_plant}' verileri başarıyla yüklendi ve sisteme işlendi!\n\n**Kapsam:** {', '.join(parts_loaded)}"
        st.session_state['upload_success_banner'] = f"'{active_plant}' verileri başarıyla yüklendi ve sisteme işlendi! [{', '.join(parts_loaded)}]"
        set_upload_result_modal("success", "Dosya Başarıyla Yüklendi!", _ok_msg)
        st.session_state['upload_widget_version'] = st.session_state.get('upload_widget_version', 0) + 1
        st.rerun()
    return processed_any


def render_hub_upload_expander():
    """Hub sol menüsündeki 'Veri Yükleme' butonu — doğrudan Yüklü Veri Durumu & İnceleme sayfasına yönlendirir."""
    if st.sidebar.button("📤 Veri Yükleme", width="stretch", key="btn_hub_open_data_mgr"):
        st.session_state['hub_nav_data_manager'] = True
        st.session_state['hub_nav_admin'] = False
        st.rerun()


def render_upload_center(active_plant: str, safe_plant: str, is_editor_authorized: bool = False):
    """
    Ana ekran içi birleşik Veri Yükleme Merkezi (sol sidebar yerine tek kaynak).
    - Sol sütun: Zorunlu 10 Dk SCADA Verisi (Tarih, Türbin, Aktif Güç, Rüzgâr Hızı, Dış Ortam Sıcaklığı)
                 ve Opsiyonel Artılar (Sayaçlar, Limit/Derate, Yön/StdDev/Sağlık tagleri)
    - Sağ sütun: Doğrudan gömülü OEM Duruş Elleçleme Motoru + Opsiyonel Hazır Event Excel yükleyici
    """
    try:
        from utils.role_manager import is_plant_authorized as _ipa_uw_center
        can_commit = bool(is_editor_authorized) and bool(_ipa_uw_center(active_plant))
    except Exception as exc_uw_center:
        logger.warning("Yükleme merkezi saha yetkisi denetlenemedi (%s): %s", active_plant, exc_uw_center)
        can_commit = False

    from views.components.upload_overlay import render_pending_upload_result_modal
    render_pending_upload_result_modal()
    v_up = st.session_state.get('upload_widget_version', 0)

    col_scada, col_event = st.columns(2, gap="large")
    scada_file = None
    event_file = None

    selected_scada_oem = None
    expected_scada_turbines = None

    with col_scada:
        st.markdown("#### 📊 1. 10 Dakikalık SCADA Verisi *(Zorunlu)*")
        try:
            from processing.downtime import list_engines_for_plant
            _scada_oems = list_engines_for_plant(active_plant)
        except Exception:
            _scada_oems = []

        if _scada_oems:
            _by_lbl = {item["label"]: item for item in _scada_oems}
            _labels = list(_by_lbl.keys())
            if len(_labels) == 1:
                _sel_lbl = _labels[0]
                st.selectbox(
                    "Türbin Üreticisi (Sahada tek üretici bulunduğu için otomatik kilitli):",
                    options=_labels,
                    index=0,
                    disabled=True,
                    key=f"scada_oem_single_{safe_plant}",
                )
            else:
                _sel_lbl = st.selectbox(
                    "1. Türbin Üreticisini Seçin:",
                    options=_labels,
                    index=0,
                    key=f"scada_oem_multi_{safe_plant}",
                )
            _sel_item = _by_lbl[_sel_lbl]
            selected_scada_oem = _sel_item["oem"]
            expected_scada_turbines = _sel_item.get("turbines")
            st.caption(
                f"Seçili üretici kapsamı (**{selected_scada_oem}**) dışındaki türbinler engellenir; "
                "aynı sahadaki diğer üreticinin 10 dk verileri korunarak birleştirilir."
            )

        scada_file = st.file_uploader(
            f"{selected_scada_oem + ' ' if selected_scada_oem else ''}10 Dakikalık SCADA Dosyalarını Seçin (.xlsx / .xls / .csv — Çoklu seçim destekli)",
            type=["xlsx", "xls", "csv"],
            accept_multiple_files=True,
            key=f"center_scada_up_{safe_plant}_{selected_scada_oem or 'auto'}_{v_up}",
            help="Vestas (.xlsx / .xls), Gamesa, GE WindSCADA (.xlsx) ve Nordex (.csv) 10 dakikalık SCADA dosyalarını otomatik tanır. Birden fazla parça dosyayı aynı anda seçebilirsiniz.",
            disabled=not can_commit,
        )
        trigger_scada = False
        if scada_file and can_commit:
            _n_f = len(scada_file) if isinstance(scada_file, list) else 1
            _btn_lbl = (
                f"🚀 {_n_f} {selected_scada_oem + ' ' if selected_scada_oem else ''}SCADA Dosyasını Birleştir ve Sisteme Yükle"
                if _n_f > 1
                else f"🚀 {selected_scada_oem + ' ' if selected_scada_oem else ''}SCADA Verisini Sisteme Yükle"
            )
            trigger_scada = st.button(
                _btn_lbl,
                type="primary",
                width="stretch",
                key=f"btn_commit_scada_{safe_plant}_{selected_scada_oem or 'auto'}_{v_up}",
                disabled=not can_commit,
            )
        scada_status_box = st.container()

    with col_event:
        st.markdown("#### ⚙️ 2. Arıza / Duruş Verisi (OEM Elleçleme Motoru)")
        from views.components.downtime_engine_tab import render_downtime_engine_tab
        render_downtime_engine_tab(
            active_plant=active_plant,
            clear_upload_caches_fn=clear_upload_caches,
            embedded=True,
            can_commit=can_commit,
        )
        trigger_event = False
        with st.expander("📁 Hazır (Önceden Elleçlenmiş) Event Log Yükle [Opsiyonel]", expanded=False):
            st.caption("Zorunlu sütunlar: `Turbine`, `Time from`, `Time to`, `Category`, `Event`, `Event text`")
            event_file = st.file_uploader(
                "Hazır Event Log Excel Yükle (.xlsx)",
                type=["xlsx"],
                key=f"center_event_up_{safe_plant}_{v_up}",
                disabled=not can_commit,
            )
            if event_file is not None and can_commit:
                trigger_event = st.button(
                    "🚀 Hazır Event Logu Sisteme Yükle",
                    type="primary",
                    width="stretch",
                    key=f"btn_commit_event_{safe_plant}_{v_up}",
                    disabled=not can_commit,
                )
        st.caption(
            "💡 **YAT / TEİAŞ Talimat Dosyaları:** Sol menüdeki **⚡ YAT Talimat Kayıpları** "
            "sayfasından santral geneli veya dönemlik kısıntı aralıkları olarak yüklenir."
        )

    if can_commit and ((scada_file and trigger_scada) or (event_file and trigger_event)):
        process_uploaded_files(
            active_plant=active_plant,
            safe_plant=safe_plant,
            scada_file=scada_file if trigger_scada else None,
            event_file=event_file if trigger_event else None,
            ui=st,
            key_suffix="center_",
            selected_scada_oem=selected_scada_oem,
            expected_scada_turbines=expected_scada_turbines,
            status_box=scada_status_box if trigger_scada else None,
            is_editor_authorized=can_commit,
        )
