"""
Ingestion & Data Storage Service
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Bu servis, SCADA ve Event Log verilerinin Excel/CSV'den içeri aktarılmasını (ETL),
akıllı upsert ve birleştirme mantığını, fiziksel kayıp hesaplamalarını ve
diske atomik (atomic write: tempfile -> replace) parquet yazımını yönetir.
UI bileşenlerini (Veri Yükleme, Data Editor vb.) doğrudan dosya I/O ve bozulma (corruption) riskinden korur.
"""

import gc
import os
import logging
from typing import Optional, Dict, Any
import pandas as pd

from loaders.event_processor import process_scada_data, process_event_data, merge_consecutive_events
from calculators.losses import calculate_event_losses
from infrastructure.parquet_store import save_parquet_atomic as _store_parquet_atomic

logger = logging.getLogger("IngestionService")

# Son yüklemede doldurulan eksik dilim bilgisi {plant: (n_added, backup_path)}.
# Veri Yükleme ekranı bunu başarı mesajına ekler.
LAST_GAPFILL: Dict[str, Any] = {}

# Son yüklemede temizlenen sınır sızıntısı günleri {plant: [dict, ...]}.
LAST_BOUNDARY_TRIM: Dict[str, Any] = {}


def save_parquet_atomic(df: pd.DataFrame, target_path: str) -> None:
    """
    DataFrame'i diske atomik olarak yazar (önce geçici dosyaya yazar, ardından os.replace ile taşır).
    Kanonik implementasyon: infrastructure.parquet_store.save_parquet_atomic
    (varsayılan sıkıştırma: config.settings.parquet_compression = "snappy",
    pandas varsayılanıyla aynı). İmza korunur; mevcut çağrıcılar kırılmaz.
    """
    _store_parquet_atomic(df, target_path)


def _detect_time_col(df):
    """Birlestirme/siralama icin zaman sutunu: once datetime tipi, sonra ad eslesmesi."""
    try:
        for c in df.columns:
            if pd.api.types.is_datetime64_any_dtype(df[c]):
                return c
        for c in df.columns:
            cl = str(c).lower().strip()
            if cl in ('pctimestamp', 'timestamp', 'datetime', 'zaman', 'tarih', 'time', 'date') \
                    or 'timestamp' in cl or 'pctime' in cl or 'tarih_saat' in cl:
                return c
    except Exception as ex:
        logger.debug("sessiz gecildi [Exception/gec] ingestion._detect_time_col: %s", ex)
    return df.columns[0]


def _coalesce_canonical_scada_columns(df: pd.DataFrame) -> pd.DataFrame:
    """
    Karma OEM'li sahalarda (ör. Kıyıköy Gamesa+Vestas, Balabanlı Siemens+Nordex)
    farklı üretici şemalarından gelen zaman sütununu ('PCTimeStamp' / 'Timestamp' ->
    'PCTimeStamp') ve eşdeğer temel sütunları ('Active Power', 'Wind Speed',
    'Ambient Temp') tek kanonik sütunda birleştirir; böylece bir OEM'in satırları
    diğer OEM'in sütun adında NaT/NaN kalmaz.
    """
    if df is None or df.empty:
        return df

    # 1. Zaman sütunlarını kanonik 'PCTimeStamp' üzerinde birleştir
    time_matches = [
        c for c in df.columns
        if any(k in str(c).lower() for k in ("pctimestamp", "timestamp", "tarih"))
        and not any(ex in str(c).lower() for ex in ("derate", "lifetime", "update", "created"))
    ]
    if len(time_matches) > 1 or (len(time_matches) == 1 and time_matches[0] != "PCTimeStamp" and "PCTimeStamp" in df.columns):
        ordered_t = (["PCTimeStamp"] if "PCTimeStamp" in time_matches else []) + [c for c in time_matches if c != "PCTimeStamp"]
        merged_t = pd.to_datetime(df[ordered_t[0]], errors="coerce")
        for other_t in ordered_t[1:]:
            merged_t = merged_t.combine_first(pd.to_datetime(df[other_t], errors="coerce"))
        df["PCTimeStamp"] = merged_t
        for other_t in ordered_t:
            if other_t != "PCTimeStamp" and other_t in df.columns:
                df.drop(columns=[other_t], inplace=True)

    role_specs = [
        (
            "ActivePower_kW",
            lambda cl: ("activepower_kw" in cl or "active power" in cl or "active_power" in cl or "activepower" in cl or "grid production power" in cl or "power" in cl)
            and not any(ex in cl for ex in ("limit", "reactive", "possible", "theoretical", "theo_", "setpoint", "cos", "internal", "derate")),
        ),
        (
            "WindSpeed_ms",
            lambda cl: ("windspeed_ms" in cl or "wind speed" in cl or "windspeed" in cl or "wind_speed" in cl or "wind_plot" in cl or "rüzgar hız" in cl or "ruzgar hiz" in cl)
            and not any(ex in cl for ex in ("dir", "std", "turb", "gust", "iec", "sim", "orig", "estim", "calculated")),
        ),
        (
            "WindDir_deg",
            lambda cl: (
                "winddir_deg" in cl
                or "ambient winddir absolute" in cl
                or "winddir absolute" in cl
                or "wind direction absolute" in cl
                or "wind dir absolute" in cl
            )
            and "relative" not in cl and "pitch" not in cl,
        ),
        (
            "AmbientTemp_C",
            lambda cl: ("ambienttemp_c" in cl or "ambient temp" in cl or "dış ortam" in cl or "sicaklik" in cl or "temperature" in cl)
            and not any(ex in cl for ex in ("phase", "bearing", "gear", "gen", "oil", "nacelle", "hub", "transformer", "converter")),
        ),
        (
            "ActivePowerLimit_kW",
            lambda cl: ("activepowerlimit_kw" in cl or "active power limit" in cl),
        ),
        (
            "HourCounters Average Run Avg.",
            lambda cl: ("hourcounters average run" in cl or "run avg" in cl or "run_hours" in cl or "run hours" in cl),
        ),
        (
            "Grid Production Power InternalDerateState",
            lambda cl: ("internalderatestate" in cl or "internal derating state" in cl or "deratestate" in cl),
        ),
        (
            "Grid Production Power InternalDerateTime",
            lambda cl: ("internalderatetime" in cl or "internal derating time" in cl or "deratetime" in cl),
        ),
    ]

    for canonical, matcher in role_specs:
        matches = [c for c in df.columns if matcher(str(c).lower())]
        if not matches:
            continue
        if len(matches) == 1 and matches[0] == canonical:
            continue
        # Kanonik sütun önce gelsin, ardından diğer eşleşen sütunlarla boşluklar doldurulsun
        ordered = ([canonical] if canonical in matches else []) + [c for c in matches if c != canonical]
        merged_s = pd.to_numeric(df[ordered[0]], errors="coerce")
        for other in ordered[1:]:
            merged_s = merged_s.combine_first(pd.to_numeric(df[other], errors="coerce"))
        df[canonical] = merged_s
        for other in ordered:
            if other != canonical and other in df.columns:
                df.drop(columns=[other], inplace=True)

    # Ham OEM PossiblePower ve AlarmActive kolonlarını veritabanından düşür:
    # Tüm santrallerde teorik güç olarak kendi IEC/katalog hesabımız (Theo_kW),
    # duruş tespiti için ise Run/Power + Event Log kullanılır.
    _drop_oem_cols = [
        c for c in df.columns
        if any(
            k in str(c).lower()
            for k in (
                "possiblepower",
                "possible_power",
                "possible power",
                "alarmactive",
                "alarm_active",
                "alarm active",
            )
        )
    ]
    if _drop_oem_cols:
        df.drop(columns=_drop_oem_cols, inplace=True)
    return df


def trim_scada_boundary_tails(
    df_scada: pd.DataFrame,
    time_col: Optional[str] = None,
    max_tail_slices: int = 6,
) -> tuple[pd.DataFrame, list[Dict[str, Any]]]:
    """Çok günlük SCADA yüklemesinde komşu aya taşan izole sınır kuyruklarını temizler.

    Örnekler:
    - 01.11–30.11 çekiminde gelen `01.12 00:00` (türbin başına 1 dilim)
    - Saat dilimi kaymasıyla gelen `31.12 23:00–23:50` (türbin başına 6 dilim)

    Güvenlik kuralları (sıfır gerçek veri kaybı):
    - En az 2 farklı takvim günü yoksa dokunmaz (tek günlük yüklemeler korunur).
    - Yalnızca en baştaki veya en sondaki takvim gününe bakar.
    - O uç gün kendi `YYYY-MM` ayında tek başına olmalı, türbin başına en fazla
      `max_tail_slices` (varsayılan 6 = ≤ 1 saat) satır içermeli VE diğer günlerin
      medyan dilim sayısı ≥ 24 (≥ 4 saat) olmalıdır.
    - Tam gün (örn. 144/144 dilim) veya > 1 saatlik gerçek veri asla kırpılmaz.
    """
    if df_scada is None or df_scada.empty:
        return df_scada, []
    tcol = time_col or _detect_time_col(df_scada)
    if tcol not in df_scada.columns:
        return df_scada, []

    ts = pd.to_datetime(df_scada[tcol], errors="coerce")
    valid_mask = ts.notna()
    if not valid_mask.any():
        return df_scada, []

    d_ser = ts.dt.date
    ym_ser = ts.dt.strftime("%Y-%m")
    unique_dates = sorted(d_ser[valid_mask].unique().tolist())
    if len(unique_dates) < 2:
        return df_scada, []

    month_day_counts = (
        pd.DataFrame({"d": d_ser[valid_mask], "ym": ym_ser[valid_mask]})
        .drop_duplicates()
        .groupby("ym")["d"]
        .nunique()
        .to_dict()
    )

    has_turb = "Turbine" in df_scada.columns
    if has_turb:
        counts_dt = (
            pd.DataFrame({"d": d_ser[valid_mask], "t": df_scada.loc[valid_mask, "Turbine"].astype(str)})
            .groupby(["d", "t"])
            .size()
        )
    else:
        counts_dt = pd.Series(d_ser[valid_mask]).value_counts()

    drop_dates = set()
    trimmed_info: list[Dict[str, Any]] = []

    for edge, b_date in (("start", unique_dates[0]), ("end", unique_dates[-1])):
        if b_date in drop_dates or (len(unique_dates) - len(drop_dates)) <= 1:
            continue
        b_ym = f"{b_date.year:04d}-{b_date.month:02d}"
        if month_day_counts.get(b_ym, 0) != 1:
            continue
        if has_turb:
            b_counts = counts_dt.loc[b_date] if b_date in counts_dt.index.get_level_values(0) else pd.Series(dtype=int)
            other_counts = counts_dt[counts_dt.index.get_level_values(0) != b_date]
        else:
            b_counts = pd.Series([int(counts_dt.get(b_date, 0))])
            other_counts = counts_dt[counts_dt.index != b_date]

        max_b = float(b_counts.max()) if not b_counts.empty else 0.0
        med_other = float(other_counts.median()) if not other_counts.empty else 0.0
        if 0 < max_b <= float(max_tail_slices) and med_other >= 24.0:
            drop_dates.add(b_date)
            row_mask = valid_mask & (d_ser == b_date)
            trimmed_info.append({
                "edge": edge,
                "date": b_date.isoformat(),
                "month": b_ym,
                "max_slices": int(round(max_b)),
                "rows": int(row_mask.sum()),
            })

    if not drop_dates:
        return df_scada, []

    keep_mask = ~(valid_mask & d_ser.isin(drop_dates))
    cleaned = df_scada.loc[keep_mask].reset_index(drop=True)
    if cleaned.empty:
        return df_scada, []
    return cleaned, trimmed_info


def validate_scada_turbine_scope(
    df_scada: pd.DataFrame,
    plant_name: str,
    selected_oem: str | None = None,
    expected_turbines: list[str] | None = None,
) -> None:
    """
    Seçilen OEM ile yüklenen SCADA dosyasındaki türbin kodlarının tutarlı olduğunu doğrular.
    """
    if df_scada is None or df_scada.empty or not expected_turbines or "Turbine" not in df_scada.columns:
        return
    from loaders.event_processor import normalize_turbine_code
    exp_set = {normalize_turbine_code(t) for t in expected_turbines}
    found = {normalize_turbine_code(t) for t in df_scada["Turbine"].dropna().unique()}
    unknown = sorted(found - exp_set)
    if unknown:
        oem_lbl = selected_oem or "Seçili üretici"
        raise ValueError(
            f"'{plant_name}' / {oem_lbl} için geçersiz türbin kodları tespit edildi: "
            f"{', '.join(unknown[:8])}. Lütfen seçili üreticiye ait SCADA dosyasını yükleyin."
        )


def ingest_scada_dataframe(
    df_scada_raw: pd.DataFrame,
    plant_name: str,
    auto_fill_gaps: bool = True,
    selected_oem: str | None = None,
    expected_turbines: list[str] | None = None,
) -> pd.DataFrame:
    """
    Ham SCADA DataFrame'ini işler, varsa mevcut santral SCADA parquet dosyasıyla
    mükerrer kayıtları ayıklayarak birleştirir ve atomik olarak diske kaydeder.
    auto_fill_gaps=True ise eksik 10 dklık dilimler arıza kabullü satırlarla
    (Güç=0, Run=0, AlarmActive=600, rüzgar=komşu ortalaması) otomatik doldurulur;
    doldurmadan önce tarih damgalı yedek alınır, bilgi LAST_GAPFILL'e yazılır.
    """
    from config.data_paths import scada_path as _dp_scada_yeni, oku_scada as _dp_scada_oku, backups_dir as _dp_yedek
    scada_path = str(_dp_scada_yeni(plant_name))
    _scada_oku = str(_dp_scada_oku(plant_name))

    df_scada_new = process_scada_data(df_scada_raw, version=2)

    # Kapsam kontrolü wide -> long dönüşümden SONRA ve diskteki eski veriyle
    # birleştirmeden ÖNCE yapılır. Ham wide dosyada 'Turbine' kolonu olmadığı için
    # erken kontrol sessizce geçiyor; sahte/yanlış türbinler diske ulaşabiliyordu.
    validate_scada_turbine_scope(
        df_scada_new,
        plant_name,
        selected_oem=selected_oem,
        expected_turbines=expected_turbines,
    )

    # Sınır sızıntısı (boundary tail) koruması: çok günlük dışa aktarımlarda komşu aya
    # taşan tek `00:00` veya `23:00–23:50` (≤ 1 saat) artık satırlarını temizle.
    LAST_BOUNDARY_TRIM.pop(plant_name, None)
    try:
        df_scada_new, _trimmed_tails = trim_scada_boundary_tails(df_scada_new)
        if _trimmed_tails:
            LAST_BOUNDARY_TRIM[plant_name] = _trimmed_tails
            _t_summary = ", ".join(
                f"{item['date']} ({item['rows']} satır, maks {item['max_slices']} dilim/türbin)"
                for item in _trimmed_tails
            )
            logger.info("%s: Sınır sızıntısı otomatik temizlendi: %s", plant_name, _t_summary)
    except Exception as ex_trim:
        logger.debug("Sınır sızıntısı kontrolü atlandı (%s): %s", plant_name, ex_trim)

    if os.path.exists(_scada_oku):
        try:
            # RAM diyeti: eski çerçeve float32 daraltılmış okunur, birleşince
            # kaynaklar hemen bırakılır (yükleme tepesi ~3 çerçeveden ~2'ye iner).
            from infrastructure.memory import optimize_dtypes as _opt
            df_scada_old = _opt(pd.read_parquet(_scada_oku), convert_categories=False)
            df_scada_old = _coalesce_canonical_scada_columns(df_scada_old)
            df_scada_new = _coalesce_canonical_scada_columns(df_scada_new)
            time_col_old = _detect_time_col(df_scada_old)
            time_col_new = _detect_time_col(df_scada_new)
            if time_col_new != time_col_old:
                df_scada_new = df_scada_new.rename(columns={time_col_new: time_col_old})
            time_col = time_col_old

            # Sütun bazlı akıllı birleştirme (combine_first):
            # Yeni dosyada yalnızca kısmi sensör sütunları (örn. sadece Ambient Temp) varsa
            # mevcut Active Power / Wind Speed / Run Avg değerleri ASLA NaN ile ezilmez.
            # KRİTİK: Yeni yüklenen satırlar gerçek SCADA ölçümüdür; eski dosyadaki
            # Gap_Filled=True etiketini miras almamaları için Gap_Filled=False zorlanır.
            # Aksi halde fill_missing_scada_rows() yeni yüklenen dönemi sentetik boşluk sanıp siler.
            df_old_dedup = df_scada_old.drop_duplicates(subset=[time_col, 'Turbine'], keep='last').set_index([time_col, 'Turbine'])
            df_new_dedup = df_scada_new.drop_duplicates(subset=[time_col, 'Turbine'], keep='last').copy()
            if 'Gap_Filled' not in df_new_dedup.columns:
                df_new_dedup['Gap_Filled'] = False
            else:
                df_new_dedup['Gap_Filled'] = df_new_dedup['Gap_Filled'].fillna(False).astype(bool)
            df_new_dedup = df_new_dedup.set_index([time_col, 'Turbine'])
            # KRİTİK SIZINTI KORUMASI: Eski dosyadaki sentetik Gap_Filled=True satırlarına
            # (AlarmActive=600, PossiblePower=0, Run=0) karşılık yeni gerçek veri gelmişse,
            # combine_first öncesi bu eski sentetik satırlar tamamen düşürülür ki yeni dosyada
            # bulunmayan kolonlara sentetik değer sızmasın.
            if 'Gap_Filled' in df_old_dedup.columns:
                _old_is_gap = df_old_dedup['Gap_Filled'].fillna(False).astype(bool)
                _new_real_idx = df_new_dedup.index[~df_new_dedup['Gap_Filled'].fillna(False).astype(bool)]
                _drop_old_gap = _old_is_gap & df_old_dedup.index.isin(_new_real_idx)
                if _drop_old_gap.any():
                    df_old_dedup = df_old_dedup.loc[~_drop_old_gap]
            df_scada = df_new_dedup.combine_first(df_old_dedup).reset_index().sort_values(['Turbine', time_col])
            del df_scada_old, df_scada_new, df_old_dedup, df_new_dedup
            gc.collect()
        except Exception as ex:
            logger.warning(f"Eski SCADA okunamadı, yenisi üzerine yazılıyor: {ex}")
            df_scada = df_scada_new
    else:
        df_scada = df_scada_new

    LAST_GAPFILL.pop(plant_name, None)
    if auto_fill_gaps:
        try:
            df_filled, n_added = fill_missing_scada_rows(df_scada)
            if n_added > 0:
                import datetime as _dt
                _dp_yedek(plant_name, mkdir=True)
                bak = str(_dp_yedek(plant_name) / f"scada_backup_gapfill_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.parquet")
                if os.path.exists(_scada_oku):
                    import shutil
                    shutil.copyfile(_scada_oku, bak)
                else:
                    bak = "(ilk kayıt, yedek yok)"
                df_scada = df_filled
                LAST_GAPFILL[plant_name] = (n_added, bak)
                logger.info(f"{plant_name}: {n_added} eksik dilim arıza olarak dolduruldu (yedek: {bak}).")
        except Exception as ex_fill:
            logger.warning(f"Eksik dilim doldurma atlandı ({plant_name}): {ex_fill}")

    # Otomatik etiketleme: yeni eklenen / birleştirilen tüm satırlarda Is_Pure_Normal doğru hesaplansın.
    # Not: Eski kod yalnızca .isna() kontrolü yapıyordu; bool cast/concat sonrası NaN'lar False'a dönünce
    # yeni yüklenen aylar (örn. Ekim/Kasım) tamamen False kalıp güç eğrisinden eleniyordu.
    try:
        from loaders.event_processor import compute_pure_normal_mask as _pnm
        _mask = _pnm(df_scada, plant_name)
        if 'Gap_Filled' in df_scada.columns:
            _gf = df_scada['Gap_Filled'].fillna(False).astype(bool).to_numpy()
            _mask = _mask & (~_gf)
        df_scada['Is_Pure_Normal'] = _mask
        logger.info(f"{plant_name}: {int(_mask.sum()):,}/{len(_mask):,} satır Is_Pure_Normal=True olarak etiketlendi.")
    except Exception as ex_lbl:
        logger.warning(f"Otomatik etiketleme atlandı ({plant_name}): {ex_lbl}")

    save_parquet_atomic(df_scada, scada_path)
    gc.collect()

    # Çift Yönlü Kök Çözüm: Event önce yüklendiyse eksik IEC kayıplarını yeni SCADA ile otomatik hesapla
    try:
        _recalc_n = recalculate_missing_event_losses(plant_name, df_scada=df_scada)
        if _recalc_n > 0:
            logger.info(f"{plant_name}: Yeni SCADA ile {_recalc_n} adet eksik Event IEC kaybı otomatik hesaplandı.")
    except Exception as ex_ev_rec:
        logger.warning(f"SCADA sonrası otomatik Event kayıp hesaplama atlandı ({plant_name}): {ex_ev_rec}")

    # Otomatik MOS Eğitimi: Yeni SCADA verisiyle bias matrisini arka planda güncelle
    try:
        from services.forecast_service import get_or_create_bias_matrix
        get_or_create_bias_matrix(plant_name, df_scada=df_scada, force_recalc=True)
        logger.info(f"{plant_name}: MOS Bias matrisi yeni SCADA verileriyle otomatik güncellendi.")
    except Exception as ex_bias:
        logger.warning(f"MOS bias matrisi otomatik güncelleme atlandı ({plant_name}): {ex_bias}")

    return df_scada


def _normalize_event_parquet_types(df: pd.DataFrame) -> pd.DataFrame:
    """PyArrow Parquet yaziminda karisik object/bosluk tiplerinin cokmesini onler."""
    if df is None or df.empty:
        return df
    for c in ['Duration', 'Total']:
        if c in df.columns:
            df[c] = df[c].astype(str).replace({'NaT': '', 'nan': '', 'None': ''})
    if 'Event' in df.columns:
        def _clean_ev_code(v):
            if pd.isna(v):
                return ''
            s = str(v).strip()
            if s.lower() in ('nan', 'none', 'nat', ''):
                return ''
            if s.endswith('.0') and s[:-2].lstrip('-').isdigit():
                return s[:-2]
            return s
        df['Event'] = df['Event'].map(_clean_ev_code)
    for c in ['Turbine', 'Category', 'Event text', 'Comment', 'ResponsibleSourceTitle']:
        if c in df.columns:
            df[c] = df[c].fillna('').astype(str).replace({'nan': '', 'None': '', '<NA>': ''})
    for c in ['Lost kWh', 'Total kWh', 'Parameter1', 'Parameter2']:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors='coerce')
    for c in ['open_at_start', 'open_at_end']:
        if c in df.columns:
            df[c] = df[c].fillna(False).astype(bool)
    return df


def ingest_event_dataframe(
    df_event_raw: pd.DataFrame,
    plant_name: str,
    df_scada: Optional[pd.DataFrame] = None,
    pc_mapping: Optional[Dict[str, Any]] = None,
    pc_curves: Optional[Dict[str, Any]] = None,
    use_density: bool = True,
    skip_merge: bool = False,
) -> pd.DataFrame:
    """
    Ham Event Log DataFrame'ini işler, akıllı upsert ile mevcut veritabanıyla harmanlar,
    fiziksel kayıp enerjiyi hesaplar ve atomik olarak diske kaydeder.
    """
    from config.data_paths import event_path as _dp_event_yeni, oku_event as _dp_event_oku
    event_path = str(_dp_event_yeni(plant_name))
    _event_oku = str(_dp_event_oku(plant_name))

    df_event_new = _normalize_event_parquet_types(process_event_data(df_event_raw, skip_merge=skip_merge))

    if os.path.exists(_event_oku):
        try:
            from infrastructure.memory import optimize_dtypes as _opt2
            df_event_old = _normalize_event_parquet_types(
                _opt2(pd.read_parquet(_event_oku), convert_categories=False)
            )

            # Akıllı Upsert: Yeni gelen dosyanın tarih aralığındaki eski kayıtları temizle
            if not df_event_new.empty and 'Time from' in df_event_new.columns and 'Time to' in df_event_new.columns:
                new_min_t = df_event_new['Time from'].min()
                new_max_t = df_event_new['Time to'].max()
                turb_new = df_event_new['Turbine'].dropna().unique()

                overlap_mask = (
                    df_event_old['Turbine'].isin(turb_new) &
                    (df_event_old['Time from'] >= new_min_t) &
                    (df_event_old['Time to'] <= new_max_t)
                )
                df_event_retained = df_event_old[~overlap_mask]
                df_event = pd.concat([df_event_retained, df_event_new], ignore_index=True).drop_duplicates(
                    subset=['Turbine', 'Time from', 'Time to'], keep='last'
                ).sort_values(['Turbine', 'Time from'])
            else:
                df_event = pd.concat([df_event_old, df_event_new], ignore_index=True).drop_duplicates(
                    subset=['Turbine', 'Time from', 'Time to'], keep='last'
                ).sort_values(['Turbine', 'Time from'])
        except Exception as ex:
            logger.warning(f"Eski Event parquet okunamadı, yenisi üzerine yazılıyor: {ex}")
            df_event = df_event_new.copy()
    else:
        df_event = df_event_new.copy()

    if not skip_merge:
        df_event = merge_consecutive_events(df_event)

    # SCADA ve Power Curve mevcutsa (bellekte yoksa diskten otomatik yükleyerek) fiziksel kayıp enerji hesabı yap
    _scada_for_loss = df_scada
    _map_for_loss, _curves_for_loss, _meta_for_loss = _resolve_pc_and_meta(plant_name, pc_mapping, pc_curves)
    try:

        if (_scada_for_loss is None or _scada_for_loss.empty) and not df_event.empty:
            _t1 = pd.to_datetime(df_event.get('Time from'), errors='coerce').dropna() if 'Time from' in df_event.columns else pd.Series(dtype='datetime64[ns]')
            _t2 = pd.to_datetime(df_event.get('Time to'), errors='coerce').dropna() if 'Time to' in df_event.columns else _t1
            _min_dt = _t1.min() if not _t1.empty else None
            _max_dt = _t2.max() if not _t2.empty else None
            _scada_for_loss = _load_slim_scada_for_event_losses(plant_name, min_dt=_min_dt, max_dt=_max_dt)

        if _scada_for_loss is not None and not _scada_for_loss.empty and _map_for_loss and _curves_for_loss:
            df_event = calculate_event_losses(
                df_event,
                _scada_for_loss,
                _map_for_loss,
                _curves_for_loss,
                use_density=use_density,
                turbine_meta=_meta_for_loss,
                plant_name=plant_name,
            )
    except Exception as ex_loss:
        logger.warning(f"Kayıp hesaplama atlandı ({plant_name}): {ex_loss}")

    df_event = _normalize_event_parquet_types(df_event)

    save_parquet_atomic(df_event, event_path)
    gc.collect()
    return df_event


def _load_pc_and_meta_for_plant(plant_name: str):
    """Santralin PowerCurve mapping, eğrileri ve turbine_metadata sözlüğünü diskten yükler."""
    from config.data_paths import oku_ortak
    from loaders.metadata_loader import load_power_curve_master, load_turbine_metadata
    mx = str(oku_ortak("PowerCurveMaster.xlsx"))
    if not os.path.exists(mx):
        mx = "data/PowerCurveMaster.xlsx"
    mapping_all, curves = load_power_curve_master(mx)
    meta_all = load_turbine_metadata()
    plant_map = mapping_all.get(plant_name, mapping_all) if isinstance(mapping_all, dict) else {}
    plant_meta = meta_all.get(plant_name, {}) if isinstance(meta_all, dict) else {}
    return plant_map, curves, plant_meta


def _resolve_pc_and_meta(plant_name: str, pc_mapping=None, pc_curves=None):
    """Eksikse PowerCurve mapping/eğrileri ve turbine_metadata sözlüğünü yükler."""
    auto_map, auto_curves, plant_meta = _load_pc_and_meta_for_plant(plant_name)
    return pc_mapping or auto_map, pc_curves or auto_curves, plant_meta


def _load_slim_scada_for_event_losses(plant_name: str, min_dt=None, max_dt=None) -> pd.DataFrame:
    """4 GB RAM dostu: scada.parquet'ten yalnızca zaman, türbin, rüzgar ve sıcaklık sütunlarını çeker."""
    import pyarrow.parquet as pq
    from config.data_paths import oku_scada as _dp_oku_scada
    sp = str(_dp_oku_scada(plant_name))
    if not os.path.exists(sp):
        return pd.DataFrame()
    cols = pq.ParquetFile(sp).schema.names
    time_c = next((c for c in cols if c.lower() in ('pctimestamp', 'timestamp', 'time', 'tarih')), cols[0])
    wind_c = next((c for c in cols if any(k in c.lower() for k in ('windspeed', 'wind speed', 'wind_speed', 'rüzgar hızı', 'ruzgar hizi')) and not any(e in c.lower() for e in ('dir', 'yön', 'yon', 'dev', 'angle', 'setpoint', 'rotor'))), None)
    _ex = ('wind', 'rüzgar', 'ruzgar', 'dir', 'yön', 'yon', 'power', 'güç', 'guc', 'speed', 'hız', 'hiz')
    temp_c = next((c for c in cols if any(k in c.lower() for k in ('temp', 'sıcaklık', 'sicaklik')) and any(k in c.lower() for k in ('ambient', 'ortam', 'outside', 'dış', 'dis')) and not any(e in c.lower() for e in _ex)), None)
    if not temp_c:
        temp_c = next((c for c in cols if any(k in c.lower() for k in ('temp', 'sıcaklık', 'sicaklik')) and not any(e in c.lower() for e in _ex + ('bearing', 'gear', 'gen', 'phase', 'oil', 'stator', 'trafo'))), None)
    want = list(dict.fromkeys(c for c in (time_c, 'Turbine', wind_c, temp_c) if c and c in cols))
    if not wind_c or 'Turbine' not in want:
        return pd.DataFrame()
    filters = []
    if min_dt is not None and pd.notna(min_dt):
        filters.append((time_c, '>=', pd.Timestamp(min_dt) - pd.Timedelta(hours=1)))
    if max_dt is not None and pd.notna(max_dt):
        filters.append((time_c, '<=', pd.Timestamp(max_dt) + pd.Timedelta(hours=1)))
    try:
        # P2-K9: tek seferde tek thread (4 GB sunucuda IO patlaması olmasın).
        df_s = pd.read_parquet(sp, columns=want, filters=filters if filters else None,
                               engine="pyarrow", use_threads=False)
    except Exception:
        df_s = pd.read_parquet(sp, columns=want, engine="pyarrow", use_threads=False)
    if not df_s.empty:
        df_s[time_c] = pd.to_datetime(df_s[time_c], errors='coerce')
    return df_s


def recalculate_missing_event_losses(
    plant_name: str,
    df_scada: Optional[pd.DataFrame] = None,
    pc_mapping: Optional[Dict[str, Any]] = None,
    pc_curves: Optional[Dict[str, Any]] = None,
    use_density: bool = True,
    force_all: bool = False,
) -> int:
    """SCADA sonradan yüklendiğinde veya eksik kaldığında event.parquet içindeki
    Calculated Lost kWh (IEC/Standart) değerlerini geriye dönük hesaplar ve kaydeder.
    Döndürür: yeni hesaplanan/güncellenen olay satırı sayısı.
    """
    from config.data_paths import oku_event as _dp_oku_event, event_path as _dp_yaz_event
    ev_oku = str(_dp_oku_event(plant_name))
    if not os.path.exists(ev_oku):
        return 0

    df_ev = _normalize_event_parquet_types(pd.read_parquet(ev_oku))
    if df_ev.empty or 'Time from' not in df_ev.columns or 'Time to' not in df_ev.columns:
        return 0

    t1 = pd.to_datetime(df_ev['Time from'], errors='coerce')
    t2 = pd.to_datetime(df_ev['Time to'], errors='coerce')
    valid_time = t1.notna() & t2.notna() & (t2 > t1)

    has_iec = 'Calculated Lost kWh (IEC)' in df_ev.columns
    has_std = 'Calculated Lost kWh (Standart)' in df_ev.columns

    if force_all or (not has_iec) or (not has_std):
        need_mask = valid_time.copy()
    else:
        iec_num = pd.to_numeric(df_ev['Calculated Lost kWh (IEC)'], errors='coerce')
        need_mask = valid_time & (iec_num.isna() | (iec_num <= 0.0))

    if df_scada is not None and not df_scada.empty:
        sc_tcol = next((c for c in df_scada.columns if c.lower() in ('pctimestamp', 'timestamp', 'time', 'tarih')), df_scada.columns[0])
        sc_ts = pd.to_datetime(df_scada[sc_tcol], errors='coerce').dropna()
        if not sc_ts.empty and not force_all:
            s_min = sc_ts.min() - pd.Timedelta(hours=1)
            s_max = sc_ts.max() + pd.Timedelta(hours=1)
            need_mask = need_mask & (t2 >= s_min) & (t1 <= s_max)

    target_idx = df_ev.index[need_mask]
    if len(target_idx) == 0:
        return 0

    pc_mapping, pc_curves, tmeta = _resolve_pc_and_meta(plant_name, pc_mapping, pc_curves)

    if not pc_mapping or not pc_curves:
        return 0

    sc_use = df_scada
    if sc_use is None or sc_use.empty:
        sc_use = _load_slim_scada_for_event_losses(
            plant_name,
            min_dt=t1.loc[target_idx].min(),
            max_dt=t2.loc[target_idx].max(),
        )
    if sc_use is None or sc_use.empty:
        return 0

    df_sub = df_ev.loc[target_idx].copy()
    df_calc = calculate_event_losses(
        df_sub,
        sc_use,
        pc_mapping,
        pc_curves,
        use_density=use_density,
        turbine_meta=tmeta,
        plant_name=plant_name,
    )

    for col in ('Calculated Lost kWh (IEC)', 'Calculated Lost kWh (Standart)', 'Calculated Lost kWh (Selected)'):
        if col not in df_ev.columns:
            df_ev[col] = float('nan')
    if 'Veri Durumu' not in df_ev.columns:
        df_ev['Veri Durumu'] = ''

    new_iec = pd.to_numeric(df_calc['Calculated Lost kWh (IEC)'], errors='coerce')
    new_std = pd.to_numeric(df_calc['Calculated Lost kWh (Standart)'], errors='coerce')
    old_iec = pd.to_numeric(df_ev.loc[target_idx, 'Calculated Lost kWh (IEC)'], errors='coerce')

    # Yeni hesaplanan pozitif değerleri veya daha önce NaN olanları yaz
    upd_mask = new_iec.notna() & ((old_iec.isna()) | (new_iec > 0.0) | force_all)
    upd_idx = target_idx[upd_mask.values]
    if len(upd_idx) == 0:
        return 0

    df_ev.loc[upd_idx, 'Calculated Lost kWh (IEC)'] = new_iec.loc[upd_mask].values
    df_ev.loc[upd_idx, 'Calculated Lost kWh (Standart)'] = new_std.loc[upd_mask].values
    df_ev.loc[upd_idx, 'Calculated Lost kWh (Selected)'] = (
        new_iec.loc[upd_mask].values if use_density else new_std.loc[upd_mask].values
    )
    if 'Veri Durumu' in df_calc.columns:
        df_ev.loc[upd_idx, 'Veri Durumu'] = df_calc.loc[upd_mask, 'Veri Durumu'].values

    df_ev = _normalize_event_parquet_types(df_ev)
    event_path = str(_dp_yaz_event(plant_name))
    save_parquet_atomic(df_ev, event_path)
    gc.collect()
    return int(len(upd_idx))


def _detect_scada_gap_roles(df: pd.DataFrame) -> Dict[str, Any]:
    """10 dklık SCADA kolonlarını rol eşleşmesiyle bulur (build_daily_summary ile aynı anahtarlar)."""
    lower = {c: str(c).lower() for c in df.columns}

    def find(keywords, exclude=()):
        for c, l in lower.items():
            if all(k in l for k in keywords) and not any(e in l for e in exclude):
                return c
        return None

    temp = next((c for c, l in lower.items()
                 if any(k in l for k in ['ambienttemp', 'ambient temp', 'dış ortam', 'sicaklik', 'temperature'])
                 and not any(ex in l for ex in ['phase', 'bearing', 'gear', 'gen'])), None)
    return {
        'time': df.columns[0],
        'power': find(['activepower_kw']) or find(['active power'], exclude=('reactive', 'possible', 'limit', 'derate')) or find(['activepower'], exclude=('reactive', 'possible', 'limit', 'derate')),
        'reactive': find(['reactive']),
        'possible': find(['possible', 'power']),
        'limit': find(['activepowerlimit']) or find(['power limit']),
        'wind': next((c for c, l in lower.items() if ('windspeed' in l or 'wind speed' in l) and not any(ex in l for ex in ('dir', 'std', 'turb'))), None),
        'temp': temp,
        'run': find(['hourcounters average run']) or find(['run avg']) or find(['run_hours']),
        'alarm': find(['hourcounters average alarmactive']) or find(['alarmactive']) or find(['alarm_hours']),
        'derate_state': find(['internalderatestate']) or find(['deratestate']) or find(['derate_state']),
        'derate_time': find(['internalderatetime']) or find(['deratetime']) or find(['derate_time']),
    }


def find_gap_intervals(df_scada: pd.DataFrame, freq: str = '10min') -> pd.DataFrame:
    """
    Eksik dilimleri tek tek aralık olarak döner:
    Turbine, gap_start, gap_end, gap_slots, gap_hours. Boşluk yoksa boş DataFrame.
    """
    if df_scada is None or df_scada.empty or 'Turbine' not in df_scada.columns:
        return pd.DataFrame(columns=['Turbine', 'gap_start', 'gap_end', 'gap_hours'])
    time_col = df_scada.columns[0]
    df = df_scada.copy()
    df[time_col] = pd.to_datetime(df[time_col], errors='coerce')
    df = df.dropna(subset=[time_col]).sort_values([time_col])

    rows = []
    for turb, grp in df.groupby('Turbine'):
        ts = grp[time_col].sort_values()
        if ts.empty:
            continue
        full = pd.date_range(ts.iloc[0].floor(freq), ts.iloc[-1].ceil(freq), freq=freq)
        have = set(ts.dt.floor(freq))
        miss = sorted([t for t in full if t not in have])
        if not miss:
            continue
        g_start = prev = miss[0]
        n = 1
        for t in miss[1:]:
            if t - prev > pd.Timedelta(freq):
                rows.append({'Turbine': turb, 'gap_start': g_start, 'gap_end': prev, 'gap_slots': n,
                             'gap_hours': round(((prev - g_start).total_seconds() / 3600.0 + 1 / 6.0), 1)})
                g_start = t
                n = 0
            prev = t
            n += 1
        rows.append({'Turbine': turb, 'gap_start': g_start, 'gap_end': prev, 'gap_slots': n,
                     'gap_hours': round(((prev - g_start).total_seconds() / 3600.0 + 1 / 6.0), 1)})
    out = pd.DataFrame(rows, columns=['Turbine', 'gap_start', 'gap_end', 'gap_slots', 'gap_hours'])
    if not out.empty:
        out = out.sort_values('gap_hours', ascending=False).reset_index(drop=True)
    return out


def find_missing_scada_slots(df_scada: pd.DataFrame, freq: str = '10min') -> pd.DataFrame:
    """
    Her türbin için 10 dklık zaman ızgarasındaki eksik satırları (hiç gelmemiş dilimler)
    türbin bazında özetler. Döner: Turbine, missing_count, missing_hours,
    n_gaps, biggest_gap_start, biggest_gap_end, biggest_gap_hours.
    """
    iv = find_gap_intervals(df_scada, freq=freq)
    if iv.empty:
        return pd.DataFrame()
    rows = []
    for turb, grp in iv.groupby('Turbine'):
        n_miss = int(grp['gap_slots'].sum())
        big = grp.iloc[0]
        rows.append({
            'Turbine': turb,
            'missing_count': n_miss,
            'missing_hours': round(n_miss / 6.0, 1),
            'n_gaps': len(grp),
            'biggest_gap_start': pd.to_datetime(big['gap_start']).strftime('%d.%m.%Y %H:%M'),
            'biggest_gap_end': pd.to_datetime(big['gap_end']).strftime('%d.%m.%Y %H:%M'),
            'biggest_gap_hours': round(float(big['gap_hours']), 1),
        })
    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values('missing_count', ascending=False).reset_index(drop=True)
    return out


def _make_gap_row(columns, time_col: str, t, turb: str, roles: Dict[str, Any]) -> Dict[str, Any]:
    """Arıza kabullü boş SCADA dilimi satırı oluşturur."""
    import numpy as np
    row = {c: np.nan for c in columns}
    row[time_col] = t
    row['Turbine'] = turb
    for role_key, val in (('power', 0.0), ('reactive', 0.0), ('possible', 0.0), ('run', 0.0), ('alarm', 600.0)):
        if roles.get(role_key):
            row[roles[role_key]] = val
    if 'Is_Pure_Normal' in columns:
        row['Is_Pure_Normal'] = False
    row['Gap_Filled'] = True
    return row


def _append_gap_rows_and_fill_peers(df: pd.DataFrame, new_rows: list, time_col: str, roles: Dict[str, Any]):
    """Eklenen satırları birleştirir ve aynı dilimdeki komşu türbinlerden rüzgar/sıcaklık tamamlar."""
    if 'Gap_Filled' not in df.columns:
        df['Gap_Filled'] = False
    df_add = pd.DataFrame(new_rows, columns=list(df.columns))
    df_filled = pd.concat([df, df_add], ignore_index=True)
    added_mask = df_filled[time_col].astype(str) + '|' + df_filled['Turbine'].astype(str)
    orig_keys = set(df[time_col].astype(str) + '|' + df['Turbine'].astype(str))
    is_added = ~added_mask.isin(orig_keys)
    for col in [c for c in (roles['wind'], roles['temp']) if c and c in df_filled.columns]:
        df_filled[col] = pd.to_numeric(df_filled[col], errors='coerce')
        peer_mean = df_filled.groupby(time_col)[col].transform('mean')
        df_filled.loc[is_added, col] = peer_mean[is_added]
    return df_filled.sort_values(['Turbine', time_col]).reset_index(drop=True), len(df_add)


def fill_missing_scada_rows(df_scada: pd.DataFrame, freq: str = '10min'):
    """
    Eksik 10 dklık dilimler için arıza kabullü satır üretir:
    Active/Reactive/PossiblePower = 0, Run = 0, AlarmActive = 600 (tam dilim arıza),
    Is_Pure_Normal = False, rüzgar/sıcaklık = aynı dilimdeki komşu türbinlerin ortalaması.
    Döner: (df_filled, n_added).
    """
    if df_scada is None or df_scada.empty or 'Turbine' not in df_scada.columns:
        return df_scada, 0
    roles = _detect_scada_gap_roles(df_scada)
    time_col = roles['time']
    df = df_scada.copy()
    df[time_col] = pd.to_datetime(df[time_col], errors='coerce')
    df = df.dropna(subset=[time_col])
    if 'Gap_Filled' in df.columns:
        df = df[~df['Gap_Filled'].fillna(False).astype(bool)].copy()
        if df.empty:
            return df_scada, 0

    new_rows = []
    for turb, grp in df.groupby('Turbine'):
        ts = grp[time_col].sort_values()
        if ts.empty:
            continue
        full = pd.date_range(ts.iloc[0].floor(freq), ts.iloc[-1].ceil(freq), freq=freq)
        have = set(ts.dt.floor(freq))
        for t in full:
            if t not in have:
                new_rows.append(_make_gap_row(df.columns, time_col, t, turb, roles))

    if not new_rows:
        if 'Gap_Filled' not in df.columns and 'Gap_Filled' not in df_scada.columns:
            return df_scada, 0
        df['Gap_Filled'] = df.get('Gap_Filled', False)
        return df, 0
    return _append_gap_rows_and_fill_peers(df, new_rows, time_col, roles)


def fill_edge_range(df_scada: pd.DataFrame, turbine: str, start, end, freq: str = '10min'):
    """
    Kenar boşluğu doldurur: türbinin verisi olmayan baştaki/sondaki aralığa
    arıza kabullü satır yazar. Döner: (df_filled, n_added).
    """
    if df_scada is None or df_scada.empty or 'Turbine' not in df_scada.columns:
        return df_scada, 0
    roles = _detect_scada_gap_roles(df_scada)
    time_col = roles['time']
    df = df_scada.copy()
    df[time_col] = pd.to_datetime(df[time_col], errors='coerce')
    df = df.dropna(subset=[time_col])
    start = pd.Timestamp(start).floor(freq)
    end = pd.Timestamp(end).floor(freq)
    if end < start:
        return df_scada, 0
    have = set(df.loc[df['Turbine'] == turbine, time_col].dt.floor(freq))
    new_rows = [
        _make_gap_row(df.columns, time_col, t, turbine, roles)
        for t in pd.date_range(start, end, freq=freq)
        if t not in have
    ]
    if not new_rows:
        return df_scada, 0
    return _append_gap_rows_and_fill_peers(df, new_rows, time_col, roles)


def invalidate_plant_daily_caches(plant_name: str) -> None:
    """
    Yeni veri yüklendiğinde veya güncellendiğinde santralin türetilmiş günlük özet önbelleklerini temizler.
    """
    from config.data_paths import daily_path as _dp_gunluk, provenance_path as _dp_prov
    for suffix in ["", "_curtailed"]:
        d_path = str(_dp_gunluk(plant_name, suffix))
        p_path = str(_dp_prov(plant_name, suffix))
        for _p in (d_path, p_path):
            if os.path.exists(_p):
                try:
                    os.remove(_p)
                except OSError as ex_rm:
                    logger.debug(f"Günlük özet önbellek dosyası silinemedi ({_p}): {ex_rm}")
    # Bellek içi önbellekleri hedefli temizle (ACT-15)
    try:
        from loaders.parquet_loader import load_parquet_cached
        if hasattr(load_parquet_cached, "clear"):
            load_parquet_cached.clear()
    except Exception:
        pass
    try:
        from services.plant_data_service import _PLANT_DESC_CACHE
        _PLANT_DESC_CACHE.clear()
    except Exception:
        pass
    try:
        from services.portfolio_perf_service import compute_portfolio_perf_table
        if hasattr(compute_portfolio_perf_table, "clear"):
            compute_portfolio_perf_table.clear()
    except Exception:
        pass


def prebuild_plant_summaries(plant_name: str, use_density: bool = True) -> bool:
    """
    Veri yükleme/güncelleme sonrası imputed_with_density.parquet ve daily_summary.parquet
    dosyalarını önceden diske yazar; böylece Performans & Üretim Özeti ve Filo Özeti
    ekranları ilk açılışta bekleme yapmaz.
    """
    from config.data_paths import oku_scada as _dp_oku_scada, oku_event as _dp_oku_event
    scada_p = str(_dp_oku_scada(plant_name))
    if not os.path.exists(scada_p):
        return False

    try:
        from data_processor import (
            get_imputed_scada_for_plant,
            get_or_load_daily_summary,
            load_parquet_cached,
            load_power_curve_master,
            load_turbine_metadata,
        )
        m_all, c_all = load_power_curve_master()
        t_meta_all = load_turbine_metadata()
        pc_mapping = (m_all or {}).get(plant_name, {})
        plant_meta = (t_meta_all or {}).get(plant_name, {})

        df_imp = get_imputed_scada_for_plant(plant_name, use_density=use_density)
        from config.data_paths import event_path as _dp_event_yeni
        event_p = str(_dp_oku_event(plant_name))
        df_ev = load_parquet_cached(event_p, copy=True) if os.path.exists(event_p) else None

        if df_ev is not None and not df_ev.empty:
            try:
                # Eksik Duration (Min) değerlerini Time from -> Time to farkından doldur
                if 'Time from' in df_ev.columns and 'Time to' in df_ev.columns:
                    _tf = pd.to_datetime(df_ev['Time from'], errors='coerce')
                    _tt = pd.to_datetime(df_ev['Time to'], errors='coerce')
                    _calc_dur = ((_tt - _tf).dt.total_seconds() / 60.0).clip(lower=0.0)
                    if 'Duration (Min)' not in df_ev.columns:
                        df_ev['Duration (Min)'] = _calc_dur
                    else:
                        _cur_dur = pd.to_numeric(df_ev['Duration (Min)'], errors='coerce')
                        df_ev['Duration (Min)'] = _cur_dur.fillna(_calc_dur)

                # OEM'in ham Lost kWh değeri yerine kendi fiziksel kayıp hesabımızı çalıştır
                if df_imp is not None and not df_imp.empty and pc_mapping and c_all:
                    df_ev = calculate_event_losses(
                        df_ev,
                        df_imp,
                        pc_mapping,
                        c_all,
                        use_density=use_density,
                        turbine_meta=plant_meta,
                        plant_name=plant_name,
                    )
                save_parquet_atomic(df_ev, str(_dp_event_yeni(plant_name)))
                getattr(load_parquet_cached, 'clear', lambda: None)()
            except Exception as ex_evl:
                logger.warning(f"Olay fiziksel kayıp hesabı atlandı ({plant_name}): {ex_evl}")

        get_or_load_daily_summary(
            plant_name,
            _df_scada=df_imp,
            _df_event=df_ev,
            _pc_mapping=pc_mapping,
            _pc_curves=c_all or {},
            _turbine_meta=plant_meta,
            use_curtailment=False,
        )
        logger.info(f"{plant_name}: Günlük özet ve yoğunluk ön-hesaplamaları diske hazırlandı.")
        return True
    except Exception as ex_pre:
        logger.warning(f"Özet ön-üretimi atlandı ({plant_name}): {ex_pre}")
        return False
