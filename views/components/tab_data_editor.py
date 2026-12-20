import streamlit as st
import pandas as pd
import numpy as np
import os
import io
import datetime
import logging
from data_processor import load_parquet_cached, format_duration_hms
from audit_logger import log_activity
from services.ingestion_service import save_parquet_atomic
from config.plant_registry import get_default_plant_id
from utils.state_manager import dataframe_content_hash

logger = logging.getLogger(__name__)

# Turetilmis gorunum sutunu (kaydedilmez, birlestirmeye girmez).
_DUR_DISP_COL = "Duration"


def _format_dur_hms(mins):
    """Dakikayi 'ss:dd:ss' metnine cevirir (gorunum; veri degismez)."""
    try:
        v = float(mins)
    except (TypeError, ValueError):
        return "—"
    if pd.isna(v):
        return "—"
    return format_duration_hms(v / 60.0)


def _ensure_aciklama_column(df):
    """Açıklama sütununu (Comment varsa taşıyarak) yerinde garanti eder."""
    if 'Açıklama' not in df.columns:
        if 'Comment' in df.columns:
            df['Açıklama'] = df['Comment'].fillna("").astype(str)
        else:
            df['Açıklama'] = ""
    else:
        df['Açıklama'] = df['Açıklama'].fillna("").astype(str)
    return df

def render(**kwargs):
    active_plant = kwargs.get('active_plant', st.session_state.get('selected_plant') or get_default_plant_id())
    safe_plant = active_plant.replace("/", "_").replace("\\", "_").replace(":", "_")
    from config.data_paths import oku_scada as _dp_oku_scadaE, oku_event as _dp_oku_eventE
    scada_path = str(_dp_oku_scadaE(active_plant))
    event_path = str(_dp_oku_eventE(active_plant))

    st.markdown("""
    <div style='background: #f8fafc; border: 1px solid #e2e8f0; border-left: 4px solid #007BC0; padding: 12px 16px; border-radius: 8px; font-size: 13.5px; color: #0f172a; margin-bottom: 18px;'>
        <b>✏️ Veri İnceleme & Nihai Veri Düzenleme Çalışma Alanı:</b><br>
        Bu sekmede yüklenen verileri inceleyebilir, hücrelere çift tıklayarak doğrudan düzenleme yapabilir ve en sağdaki <b>Açıklama</b> sütununa arıza/olay notlarınızı ekleyebilirsiniz. 
        <b>"💾 Değişiklikleri Kaydet & Nihai Veriyi Güncelle"</b> butonuna bastığınızda yapılan tüm düzenlemeler sistemin <b>nihai verisi (master dataset)</b> olarak kalıcı şekilde kaydedilecek ve tüm analiz sayfalarına anında yansıyacaktır.
    </div>
    """, unsafe_allow_html=True)


    # 1. Hangi Veri Seti Düzenlenecek?
    c_sel1, c_sel2 = st.columns([1.5, 2.5])
    with c_sel1:
        dataset_type = st.radio(
            "Düzenlenecek Veri Seti:",
            ["📋 Event Log (Arıza & Duruş Kayıtları)", "📊 SCADA Verisi (10 Dakikalık Ölçümler)"],
            horizontal=False,
            key="editor_dataset_type_sel"
        )

    is_event = "Event Log" in dataset_type

    use_density = st.session_state.get('use_air_density_correction', True)
    if is_event:
        # Event Log Verisi
        if 'df_event' not in st.session_state or st.session_state['df_event'] is None or st.session_state['df_event'].empty:
            st.warning(f"⚠️ '{active_plant}' için yüklü Event Log verisi bulunmuyor. Lütfen önce '📥 Veri Yükleme & Saha Özeti' sekmesinden dosya yükleyiniz.")
            return

        # Salt-okunur kaynak referansı: tam kopya yalnızca filtrelenmiş görünüm + kayıt anında alınır
        df_master = st.session_state['df_event']
        target_path = event_path
        session_key = 'df_event'
        time_from_col = 'Time from' if 'Time from' in df_master.columns else None
        time_to_col = 'Time to' if 'Time to' in df_master.columns else None
    else:
        # SCADA Verisi
        if 'df_scada' not in st.session_state or st.session_state['df_scada'] is None or st.session_state['df_scada'].empty:
            st.warning(f"⚠️ '{active_plant}' için yüklü SCADA verisi bulunmuyor. Lütfen önce '📥 Veri Yükleme & Saha Özeti' sekmesinden dosya yükleyiniz.")
            return

        df_master = st.session_state['df_scada']
        target_path = scada_path
        session_key = 'df_scada'
        time_from_col = df_master.columns[0]
        time_to_col = None

    # 2. Hızlı Filtreleme Kontrolleri
    st.markdown("##### 🔍 Hızlı Arama & Filtreleme")
    cf1, cf2, cf3 = st.columns([1.2, 1.6, 1.2])

    turbines = sorted([str(t) for t in df_master['Turbine'].dropna().unique().tolist()]) if 'Turbine' in df_master.columns else []
    
    with cf1:
        turb_filter = st.selectbox(
            "🎯 Türbin:",
            options=["Tümü"] + turbines,
            index=0,
            key="editor_turb_filter"
        )

    with cf2:
        if time_from_col and pd.api.types.is_datetime64_any_dtype(df_master[time_from_col]):
            min_d = df_master[time_from_col].min().date()
            max_d = df_master[time_from_col].max().date()
            date_filter = st.date_input(
                "📅 Tarih Aralığı:",
                value=(min_d, max_d),
                min_value=min_d,
                max_value=max_d,
                key="editor_date_filter"
            )
        else:
            date_filter = None

    with cf3:
        if is_event and 'Category' in df_master.columns:
            cats = sorted([str(c) for c in df_master['Category'].dropna().unique().tolist()])
            cat_filter = st.selectbox(
                "📂 Kategori:",
                options=["Tümü"] + cats,
                index=0,
                key="editor_cat_filter"
            )
        else:
            cat_filter = "Tümü"

    # Filtreleme Uygula (Orijinal index'i koruyarak)
    mask = pd.Series(True, index=df_master.index)

    if turb_filter != "Tümü" and 'Turbine' in df_master.columns:
        mask = mask & (df_master['Turbine'] == turb_filter)

    if date_filter and isinstance(date_filter, (tuple, list)) and len(date_filter) == 2 and time_from_col:
        t_start = pd.to_datetime(date_filter[0])
        t_end = pd.to_datetime(date_filter[1]) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
        mask = mask & (df_master[time_from_col] >= t_start) & (df_master[time_from_col] <= t_end)

    if is_event and cat_filter != "Tümü" and 'Category' in df_master.columns:
        mask = mask & (df_master['Category'] == cat_filter)

    # Boolean maske zaten yeni çerçeve döndürür; ek .copy() zinciri yok.
    df_subset = df_master[mask]
    # Türetilmiş görünüm sütunları yalnızca filtrelenmiş alt kümeye eklenir (kaynak df_master değişmez)
    _ensure_aciklama_column(df_subset)
    if is_event and 'Calculated Lost kWh (IEC)' in df_subset.columns and 'Calculated Lost kWh (Standart)' in df_subset.columns:
        df_subset['Calculated Lost kWh (Selected)'] = df_subset[
            'Calculated Lost kWh (IEC)' if use_density else 'Calculated Lost kWh (Standart)'
        ]

    # İstatistik Bilgisi
    st.markdown(f"""
    <div style='font-size: 13px; color: #475569; margin: 8px 0 12px 0;'>
        Gösterilen Kayıt Sayısı: <b>{len(df_subset):,}</b> / Toplam: <b>{len(df_master):,}</b> satır
    </div>
    """, unsafe_allow_html=True)

    # Şalt Kesintisi Uyarısı (Open-Meteo kullanıldıysa)
    if is_event and 'Veri Durumu' in df_subset.columns:
        if df_subset['Veri Durumu'].str.contains('Open-Meteo', na=False).any():
            st.error("🚨 **Dikkat:** Görüntülenen arızalardan bazılarında santral genelinde SCADA verisi eksikliği (Şalt kesintisi / Haberleşme kopukluğu) tespit edilmiştir. Bu satırların kayıp enerjisi otomatik olarak **Open-Meteo** hava durumu servisinden geçmiş rüzgar verisi çekilerek hesaplanmış ve veritabanına kaydedilmiştir.")


    # 3. İnteraktif Tablo Editörü (st.data_editor)
    # Column config
    col_config = {
        "Açıklama": st.column_config.TextColumn(
            "📝 Açıklama & Notlar",
            help="Bu satıra ait mühendislik veya bakım notunu giriniz",
            width="large",
            required=False
        )
    }
    if is_event:
        col_config['Seç'] = st.column_config.CheckboxColumn(
            "Seç",
            help="Birleştirmek veya işlem yapmak istediğiniz arızaları işaretleyiniz",
            default=False,
            width="small"
        )
    if 'Turbine' in df_subset.columns:
        col_config['Turbine'] = st.column_config.TextColumn("Türbin", width="small")
    col_config[_DUR_DISP_COL] = st.column_config.TextColumn(
        "Duration", disabled=True, width="small",
        help="Salt okunur; Time to - Time from damgalarından hesaplanır")
    if 'Category' in df_subset.columns:
        col_config['Category'] = st.column_config.TextColumn("Kategori", width="medium")

    editor_key = f"data_editor_widget_{safe_plant}_{'event' if is_event else 'scada'}"

    # Çok büyük SCADA tablolarında performans için sayfalama veya sınırlama.
    # Kolon sırası ve türetilmiş görünüm sütunları yalnızca <=5000 satırlık görüntü
    # dilimine uygulanır; tam df_master/df_subset kopyalanmaz.
    max_editor_rows = 5000
    if len(df_subset) > max_editor_rows:
        st.info(f"ℹ️ Performans optimizasyonu için ilk {max_editor_rows:,} satır düzenleyiciye yüklendi. Diğer satırlar için lütfen üstteki tarih veya türbin filtresini daraltınız.")
        df_display = df_subset.head(max_editor_rows).copy()
    else:
        df_display = df_subset.copy()
    _cols_order = [c for c in df_display.columns if c != 'Açıklama'] + ['Açıklama']
    df_display = df_display[_cols_order]

    # Tarih sütunlarını Streamlit'in desteklediği datetime formatına çevir (görüntü dilimi)
    for dt_col in [time_from_col, time_to_col]:
        if dt_col and dt_col in df_display.columns:
            if not pd.api.types.is_datetime64_any_dtype(df_display[dt_col]):
                df_display[dt_col] = pd.to_datetime(df_display[dt_col], errors='coerce')

    # Event Log için satır seçim kutusu (Seç) yalnızca editör görünümüne eklenir
    if is_event and 'Seç' not in df_display.columns:
        df_display.insert(0, 'Seç', False)

    # Duration gorunum sutunu (salt okunur): Time to - Time from damgalarindan
    # hesaplanir. Ham 'Duration (Min)' sutunu tabloda gosterilmez (veride korunur).
    if is_event:
        _tf = pd.to_datetime(df_display[time_from_col], errors='coerce') if time_from_col in df_display.columns else None
        _tt = pd.to_datetime(df_display[time_to_col], errors='coerce') if time_to_col in df_display.columns else None
        if _tf is not None and _tt is not None:
            _span_min = ((_tt - _tf).dt.total_seconds() / 60.0).where(lambda s: s >= 0)
            df_display = df_display.drop(columns=['Duration (Min)', _DUR_DISP_COL], errors='ignore')
            _loc = (list(df_display.columns).index(time_to_col) + 1
                    if time_to_col in df_display.columns else len(df_display.columns))
            df_display.insert(_loc, _DUR_DISP_COL, [_format_dur_hms(v) for v in _span_min])
    # Zaman gorunumu gun-ay-yil (veri datetime kalir, duzenleme bozulmaz).
    for _dtc in [c for c in (time_from_col, time_to_col) if c and c in df_display.columns]:
        col_config[_dtc] = st.column_config.DatetimeColumn(
            _dtc, format="DD.MM.YYYY HH:mm:ss", width="medium")

    edited_subset = st.data_editor(
        df_display,
        width="stretch",
        num_rows="dynamic" if is_event else "fixed",
        column_config=col_config,
        height=500,
        key=editor_key
    )

    # 4. Aksiyon Butonları (Kaydet, Arızaları Birleştir, Dışa Aktar, Sıfırla)
    st.markdown("<div style='margin-top: 15px;'></div>", unsafe_allow_html=True)
    
    if is_event:
        c_btn1, c_btn_merge, c_btn2, c_btn3 = st.columns([1.5, 1.5, 1.2, 1.0])
    else:
        c_btn1, c_btn2, c_btn3 = st.columns([2, 1.5, 1.5])
        c_btn_merge = None

    with c_btn1:
        if st.button("💾 Değişiklikleri Kaydet", type="primary", width="stretch", key="btn_save_final_data"):
            with st.spinner("Değişiklikler sisteme kaydediliyor ve nihai veri güncelleniyor..."):
                try:
                    # Düzenlenen alt kümeyi ana dataframe'e geri birleştir (tek kalıcı kopya)
                    updated_master = df_master.copy()
                    _ensure_aciklama_column(updated_master)
                    if 'Seç' in updated_master.columns:
                        updated_master = updated_master.drop(columns=['Seç'])
                    
                    # Düzenlenen indekslerdeki değerleri güncelle ('Seç' ve türetilmiş görünüm hariç)
                    save_cols = [c for c in edited_subset.columns if c in updated_master.columns and c not in ('Seç', _DUR_DISP_COL)]
                    updated_master.loc[edited_subset.index, save_cols] = edited_subset[save_cols]

                    # Eğer kullanıcı yeni satır eklediyse
                    new_rows = edited_subset[~edited_subset.index.isin(df_master.index)]
                    if not new_rows.empty:
                        new_rows_clean = new_rows[[c for c in new_rows.columns if c not in ('Seç', _DUR_DISP_COL)]]
                        updated_master = pd.concat([updated_master, new_rows_clean], ignore_index=True)

                    # Parquet dosyasına atomik ve güvenli olarak kaydet
                    # (yalnızca görünüm için üretilen 'Calculated Lost kWh (Selected)' diskte tutulmaz)
                    updated_master = updated_master.drop(columns=['Calculated Lost kWh (Selected)'], errors='ignore')
                    save_parquet_atomic(updated_master, target_path)

                    # Session state'i güncelle
                    st.session_state[session_key] = updated_master

                    # Önbelleği temizle (Tüm modüller anında güncel veriyi okusun)
                    getattr(load_parquet_cached, 'clear', lambda: None)()

                    # Denetim İzi (Audit Log) kaydet
                    log_activity(
                        modul="Veri Yükleme",
                        menu="Nihai Veri Düzenleme",
                        sekme="Veri İnceleme & Düzenleme",
                        islem_tipi="GÜNCELLEME",
                        detay=f"{active_plant} sahasına ait {'Event Log' if is_event else 'SCADA'} verisi düzenlendi ve {len(edited_subset)} satır güncellendi.",
                        saha=active_plant,
                        etkilenen_alan=f"{'df_event' if is_event else 'df_scada'} ({target_path})"
                    )

                    st.success(f"🎉 '{active_plant}' {'Event Log' if is_event else 'SCADA'} verisi başarıyla güncellendi! Tüm analiz sayfaları artık bu nihai veriyi kullanmaktadır.")
                    st.rerun()

                except Exception as e:
                    st.error(f"❌ Veri kaydedilirken hata oluştu: {e}")

    # Seçili Arızaları Birleştir Butonu
    if is_event and c_btn_merge is not None:
        with c_btn_merge:
            if st.button("🔗 Seçili Arızaları Birleştir", width="stretch", key="btn_merge_events", help="Tabloda seçilen arızaları; üsttekinin başlangıcı ve alttakinin bitişini alarak tek kayıtta birleştirir"):
                # Seçili satırları tespit et
                if 'Seç' in edited_subset.columns:
                    selected_mask = edited_subset['Seç'] == True
                    selected_indices = edited_subset[selected_mask].index.tolist()
                else:
                    selected_indices = []

                if len(selected_indices) < 2:
                    st.warning("⚠️ Lütfen birleştirmek istediğiniz **en az 2 arızayı** tablodaki **'Seç'** kutucuklarından işaretleyiniz.")
                else:
                    selected_rows = edited_subset.loc[selected_indices]
                    
                    # Türbin kontrolü
                    turbines_selected = selected_rows['Turbine'].dropna().unique() if 'Turbine' in selected_rows.columns else []
                    if len(turbines_selected) > 1:
                        st.error(f"❌ Birleştirilecek arızalar aynı türbine ait olmalıdır! Seçilen türbinler: {', '.join([str(t) for t in turbines_selected])}")
                    else:
                        try:
                            # 1. Başlangıç (üstteki / en erken arızanın Time from değeri)
                            # 2. Bitiş (alttaki / en geç arızanın Time to değeri)
                            start_time = selected_rows['Time from'].min()
                            end_time = selected_rows['Time to'].max()

                            # Süre farkı hesaplama
                            time_diff = pd.to_datetime(end_time) - pd.to_datetime(start_time)
                            total_seconds = max(0, int(time_diff.total_seconds()))
                            dur_hours = total_seconds // 3600
                            dur_mins = (total_seconds % 3600) // 60
                            dur_secs = total_seconds % 60
                            dur_str = f"{dur_hours:02d}:{dur_mins:02d}:{dur_secs:02d}"
                            dur_total_min = round(total_seconds / 60.0, 2)

                            # Kayıp enerji toplamı (yalnızca fiziksel hesaplanan sütunlar; ham OEM Lost kWh kullanılmaz)
                            calc_lost_iec = float(selected_rows['Calculated Lost kWh (IEC)'].fillna(0).sum()) if 'Calculated Lost kWh (IEC)' in selected_rows.columns else 0.0
                            calc_lost_std = float(selected_rows['Calculated Lost kWh (Standart)'].fillna(0).sum()) if 'Calculated Lost kWh (Standart)' in selected_rows.columns else calc_lost_iec
                            calc_lost_sum = float(selected_rows['Calculated Lost kWh (Selected)'].fillna(0).sum()) if 'Calculated Lost kWh (Selected)' in selected_rows.columns else calc_lost_iec

                            # Açıklamaları harmanla
                            existing_notes = [str(n).strip() for n in selected_rows['Açıklama'].dropna() if str(n).strip() and str(n).strip() != 'nan']
                            combined_note = f"Birleştirilmiş Arıza ({len(selected_indices)} kayıt: {str(start_time)[:19]} ➔ {str(end_time)[:19]})"
                            if existing_notes:
                                combined_note += " | Notlar: " + " ; ".join(dict.fromkeys(existing_notes))

                            # Ana dataframe'i güncelle (tek kalıcı kopya)
                            updated_master = df_master.copy()
                            _ensure_aciklama_column(updated_master)
                            if 'Seç' in updated_master.columns:
                                updated_master = updated_master.drop(columns=['Seç'])

                            primary_idx = selected_indices[0]
                            secondary_indices = selected_indices[1:]

                            # Birinci satırı yeni birleşik değerlerle güncelle
                            if 'Time from' in updated_master.columns:
                                updated_master.loc[primary_idx, 'Time from'] = start_time
                            if 'Time to' in updated_master.columns:
                                updated_master.loc[primary_idx, 'Time to'] = end_time
                            if 'Duration' in updated_master.columns:
                                updated_master.loc[primary_idx, 'Duration'] = dur_str
                            if 'Duration (Min)' in updated_master.columns:
                                updated_master.loc[primary_idx, 'Duration (Min)'] = dur_total_min
                            if 'Calculated Lost kWh (IEC)' in updated_master.columns:
                                updated_master.loc[primary_idx, 'Calculated Lost kWh (IEC)'] = round(calc_lost_iec, 1)
                            if 'Calculated Lost kWh (Standart)' in updated_master.columns:
                                updated_master.loc[primary_idx, 'Calculated Lost kWh (Standart)'] = round(calc_lost_std, 1)
                            if 'Calculated Lost kWh (Selected)' in updated_master.columns:
                                updated_master.loc[primary_idx, 'Calculated Lost kWh (Selected)'] = round(calc_lost_sum, 1)
                            if 'Açıklama' in updated_master.columns:
                                updated_master.loc[primary_idx, 'Açıklama'] = combined_note

                            # Diğer satırları sil ve indexleri sıfırla
                            updated_master = updated_master.drop(index=secondary_indices).reset_index(drop=True)

                            # Parquet dosyasına atomik ve güvenli kaydet
                            # (yalnızca görünüm için üretilen 'Calculated Lost kWh (Selected)' diskte tutulmaz)
                            updated_master = updated_master.drop(columns=['Calculated Lost kWh (Selected)'], errors='ignore')
                            save_parquet_atomic(updated_master, target_path)

                            # Session state ve önbelleği güncelle
                            st.session_state[session_key] = updated_master
                            getattr(load_parquet_cached, 'clear', lambda: None)()

                            # Denetim izi
                            turb_name = turbines_selected[0] if len(turbines_selected) > 0 else 'N/A'
                            log_activity(
                                modul="Veri Yükleme",
                                menu="Nihai Veri Düzenleme",
                                sekme="Veri İnceleme & Düzenleme",
                                islem_tipi="ARIZA_BIRLESTIRME",
                                detay=f"{active_plant} sahasında {turb_name} türbinine ait {len(selected_indices)} adet arıza kaydı birleştirildi. (Yeni Aralık: {str(start_time)[:19]} - {str(end_time)[:19]}, Toplam Süre: {dur_str}, Toplam Kayıp: {calc_lost_sum:,.1f} kWh)",
                                saha=active_plant,
                                etkilenen_alan=f"df_event ({target_path})"
                            )

                            st.success(f"🎉 **{len(selected_indices)} adet arıza başarıyla birleştirildi!**\n\n- **Başlangıç:** {str(start_time)[:19]}\n- **Bitiş:** {str(end_time)[:19]}\n- **Yeni Toplam Süre:** {dur_str} ({dur_total_min:,.1f} dk)\n- **Toplam Kayıp Enerji:** {calc_lost_sum:,.1f} kWh")
                            st.rerun()

                        except Exception as e:
                            st.error(f"❌ Arızalar birleştirilirken hata oluştu: {e}")

    with c_btn2:
        # Excel / CSV Olarak İndir Butonu (1.048.576 Excel Satır Sınırı Koruması)
        # Tam kopya yalnızca "Hazırla" tıklanınca üretilir; imza ucuz içerik hash'i içerir.
        file_tag = "EventLog" if is_event else "SCADA"
        excel_limit = 1_048_000
        _ed_export_cols = [c for c in df_subset.columns if c not in ('Seç', 'Açıklama')]
        if 'Açıklama' in df_subset.columns:
            _ed_export_cols.append('Açıklama')
        _ed_sig = (
            str(safe_plant),
            file_tag,
            int(len(df_subset)),
            tuple(_ed_export_cols),
            dataframe_content_hash(df_subset, columns=_ed_export_cols),
        )
        _ed_ready = st.session_state.get("_editor_export_payload")

        if _ed_ready is not None and _ed_ready[0] == _ed_sig:
            _ed_kind, _ed_bytes = _ed_ready[1], _ed_ready[2]
            if _ed_kind == "xlsx":
                st.download_button(
                    label="📥 Excel Olarak İndir",
                    data=_ed_bytes,
                    file_name=f"{safe_plant}_{file_tag}_NihaiVeri_{datetime.date.today().strftime('%Y%m%d')}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    width="stretch",
                    key="btn_download_edited_excel"
                )
            else:
                st.download_button(
                    label=f"📥 CSV Olarak İndir ({len(df_subset):,} satır)",
                    data=_ed_bytes,
                    file_name=f"{safe_plant}_{file_tag}_NihaiVeri_{datetime.date.today().strftime('%Y%m%d')}.csv",
                    mime="text/csv",
                    width="stretch",
                    key="btn_download_edited_csv"
                )
        elif st.button("📊 İndirme Dosyasını Hazırla", width="stretch", key="btn_prep_edited_export"):
            with st.spinner("İndirme dosyası hazırlanıyor..."):
                export_df = df_subset[_ed_export_cols]
                if len(export_df) > excel_limit or export_df.empty:
                    _b = export_df.to_csv(index=False).encode('utf-8-sig')
                    st.session_state["_editor_export_payload"] = (_ed_sig, "csv", _b)
                else:
                    try:
                        output_io = io.BytesIO()
                        with pd.ExcelWriter(output_io, engine='openpyxl') as writer:
                            export_df.to_excel(writer, index=False, sheet_name="Nihai_Veri")
                        st.session_state["_editor_export_payload"] = (_ed_sig, "xlsx", output_io.getvalue())
                    except Exception as ex_xl:
                        logger.warning(f"Excel export hatası, CSV yedeğe geçiliyor: {ex_xl}")
                        _b = export_df.to_csv(index=False).encode('utf-8-sig')
                        st.session_state["_editor_export_payload"] = (_ed_sig, "csv", _b)
            st.rerun()

    with c_btn3:
        if st.button("🔄 Orijinal Veriye Dön", width="stretch", key="btn_reset_editor_data"):
            if os.path.exists(target_path):
                st.session_state[session_key] = pd.read_parquet(target_path)
                st.info("Kayıtlı son veriler yeniden yüklendi.")
                st.rerun()
