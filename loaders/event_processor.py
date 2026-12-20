import re
import logging
import numpy as np
import pandas as pd
from loaders.parquet_loader import optimize_dtypes
from calculators.losses import calculate_event_losses

logger = logging.getLogger(__name__)

def normalize_turbine_code(val):
    """Türbin kod standardı (SCADA + Event ortak): T01 → WTG01, '53197363.0' → '53197363'.
    Seri numaraları ve bilinmeyen formatlar aynen korunur (büyük harf + kırpılmış)."""
    x = str(val).strip().upper()
    x = re.sub(r'^(\d+)\.0+$', r'\1', x)
    if re.match(r'^(WTG|T)\s*\d+$', x):
        x = re.sub(r'^(WTG|T)\s*(\d+)$', r'WTG\2', x)
    return x


_SCADA_NULL_SENTINELS = frozenset({
    "", "-", "--", "---", "n/a", "na", "nan", "null", "none",
    "#n/a", "#value!", "#ref!", "#div/0!", "#name?", "#num!",
    "no data", "nodata", "missing", "error", "err", "bad",
})


def is_wh_power_series(s, threshold: float = 25000.0) -> bool:
    """Aktif güç kolonu 10-dk Wh biriminde mi? (SSOT Wh→kW sezgiseli)

    Kural: pozitif değerlerin MEDYANI > eşik ise Wh kabul edilir.
    Ortalama yerine medyan kullanılır; tek bir patlak telemetri hücresi
    (örn. 1e9) tüm kolonun yanlışlıkla Wh sanılıp 6x küçültülmesini engeller.
    Eşik 25.000: 5-10 MW kW türbinlerini korur, 10-dk Wh (genelde >80.000) verisini yakalar.
    """
    try:
        vals = pd.to_numeric(s, errors="coerce").dropna()
        vals = vals[vals > 0]
        if vals.empty:
            return False
        return float(vals.median()) > float(threshold)
    except Exception:
        return False


def _coerce_scada_wide_column(series: pd.Series) -> tuple[pd.Series, bool]:
    """
    Wide SCADA kolonunu güvenli şekilde sayısal tipe çevirir.
    Döner: (temizlenmiş_seri, is_numeric).
    - Sayısal kolonlar sıfır kopya ile doğrudan döner.
    - Metin/object kolonlarda boşluk, '-', 'N/A', '#N/A' gibi geçersiz belirteçler
      NaN'a ve Türkçe/Avrupa ondalık virgülü ('12,5' / '1.234,5') noktaya çevrilir.
    - Gerçekten tamamen metin/durum etiketi taşıyan kolonlar (örn. 'RUN', 'STOP')
      is_numeric=False olarak işaretlenip sayısal pivot'u bozmaması için ayrılır.
    """
    if pd.api.types.is_bool_dtype(series):
        return series.astype("float64"), True
    if pd.api.types.is_numeric_dtype(series):
        return series, True

    s_str = series.astype(str).str.strip()
    is_null = series.isna() | s_str.str.lower().isin(_SCADA_NULL_SENTINELS)
    if is_null.all():
        return pd.Series(np.nan, index=series.index, dtype="float64"), True

    cleaned_str = s_str.where(~is_null, np.nan)
    parsed = pd.to_numeric(cleaned_str, errors="coerce")

    # Ondalık virgül desteği: ör. '12,45' veya '1.234,56'
    failed_mask = cleaned_str.notna() & parsed.isna()
    if failed_mask.any():
        cand = cleaned_str[failed_mask]
        # Binlik noktası + ondalık virgül ('1.234,56') veya düz ondalık virgül ('12,5')
        eu_mask = cand.str.match(r"^[+-]?\d{1,3}(?:\.\d{3})*,\d+$") | cand.str.match(r"^[+-]?\d+,\d+$")
        if eu_mask.any():
            fixed = (
                cand[eu_mask]
                .str.replace(".", "", regex=False)
                .str.replace(",", ".", regex=False)
            )
            parsed_eu = pd.to_numeric(fixed, errors="coerce")
            parsed.loc[parsed_eu.index] = parsed_eu

    if parsed.notna().any():
        return parsed, True

    return cleaned_str, False


def process_scada_data(df, version=2):
    if df is None or df.empty:
        raise ValueError("SCADA verisi boş veya okunamadı.")

    # 1. Zaman sütununu tespit et
    time_col = None
    for col in df.columns:
        c_lower = str(col).lower().strip()
        if 'timestamp' in c_lower or 'pctimestamp' in c_lower or c_lower == 'time' or 'tarih' in c_lower:
            time_col = col
            break
            
    if not time_col:
        for col in df.columns:
            if 'time' in str(col).lower():
                time_col = col
                break
                
    if time_col:
        df[time_col] = pd.to_datetime(df[time_col], errors='coerce')
    else:
        raise ValueError("Zaman sütunu (PC TimeStamp / Tarih vb.) bulunamadı.")

    # 2. Eğer veri ZATEN uzun (long) formatta ise (Turbine sütunu varsa)
    turb_col = next((c for c in df.columns if str(c).lower().strip() in ['turbine', 'türbin', 'turb', 'wtg', 'unit']), None)
    if turb_col:
        # Wide-artığı temizliği: 'X (N).1' kolonları (örn. Eylül 2026 Bandırma
        # dosyasında 145 adet) kopya veridir; kökü varsa atılır. Kökü yoksa
        # korunur (veri kaybı olmasın).
        try:
            _names = [str(c) for c in df.columns]
            _isimler = set(_names)
            _at = [c for c in df.columns
                   if re.search(r" \(\d+\)\.1$", str(c))
                   and re.sub(r" \(\d+\)\.1$", "", str(c)) in _isimler]
            if _at:
                df = df.drop(columns=_at)
                logger.info("Wide-artığı %d kolon atıldı: %s ...",
                            len(_at), [str(c)[:40] for c in _at[:3]])
        except Exception as ex_wide:
            logger.debug("Wide-artık temizliği atlandı: %s", ex_wide)
        df_long = df.copy()
        if turb_col != 'Turbine':
            df_long.rename(columns={turb_col: 'Turbine'}, inplace=True)
        # Türbin kodlarını standardize et
        df_long['Turbine'] = df_long['Turbine'].apply(normalize_turbine_code)
        for col in df_long.columns:
            cl = str(col).lower()
            # Yalnızca aktif güç üretim kolonlarında Wh -> kW dönüşümü uygula;
            # 'limit', 'setpoint', 'reactive' kolonlarına ASLA dokunma (5.5+ MW türbin
            # güç limitleri 5530 kW > 5000 olduğu için 0.006 ile çarpılıp 33.18'e bozuluyordu).
            # Eşik 25.000: 5-10 MW kW türbinlerini korur, 10-dk Wh (genellikle >80.000) verisini yakalar.
            if 'active power' in cl and not any(ex in cl for ex in ('limit', 'setpoint', 'reactive')):
                s_val = pd.to_numeric(df_long[col], errors='coerce')
                if is_wh_power_series(s_val):
                    df_long[col] = (s_val / 1000.0) * 6.0
        return optimize_dtypes(df_long)

    # 3. Geniş (wide) format: Türbin tag'li sütunları tespit et
    id_vars = [time_col]
    turb_pattern = re.compile(r'(?:^|[_\s-])(WTG\s*\d+|T\s*\d+)(?:$|[_\s-])', re.IGNORECASE)

    value_vars = []
    for c in df.columns:
        if c == time_col:
            continue
        c_str = str(c).strip()
        # Yalnızca açık türbin kodu taşıyan kolonlar eritilir. 'WindSpeed_ms',
        # 'AmbientTemp_C' gibi kanonik/tekil kolonlar türbin adı DEĞİLDİR;
        # metrik adına göre geniş yakalama bunları sahte türbine çevirir.
        if turb_pattern.search(c_str):
            value_vars.append(c)

    if not value_vars:
        raise ValueError(
            "SCADA sütunlarında türbin eşleşmesi (WTG01_... veya Turbine sütunu) bulunamadı. "
            "Kolon adındaki sensör/metrik adları türbin kodu olarak kabul edilmez. "
            f"Lütfen dosyanın SCADA sayfası olduğundan emin olun. (Mevcut sütunlar: {list(df.columns[:6])}...)"
        )

    def extract_turbine_metric(col_name):
        col_str = str(col_name).strip()
        m = turb_pattern.search(col_str) or re.search(r'(WTG\s*\d+|T\s*\d+)', col_str, re.IGNORECASE)
        if m:
            raw_turb = m.group(1).upper().replace(" ", "")
            if raw_turb.startswith('T') and not raw_turb.startswith('TURB'):
                turb_id = 'WTG' + raw_turb[1:].zfill(2)
            else:
                turb_id = raw_turb
            before = col_str[:m.start(1)].rstrip('_ -').strip()
            after = col_str[m.end(1):].lstrip('_ -').strip()
            metric = after if after else before
        else:
            # Savunma: value_vars zaten yalnızca turb_pattern eşleşenleri içerir.
            # Buraya düşen bir kolon asla '_' üzerinden rastgele parçalanmamalıdır.
            raise ValueError(
                f"Wide SCADA kolonunda geçerli türbin kodu yok: {col_str!r}. "
                "Beklenen örnek: 'WTG01_Active Power' veya 'Active Power_WTG01'."
            )

        metric = re.sub(r'\s*\(\d+\)$', '', metric).strip()
        return turb_id, metric

    # Kolon adlarını yalnızca 1 kez ayrıştır (O(col) — milyonlarca satırda regex tekrarı yok)
    col_meta = {c: extract_turbine_metric(c) for c in value_vars}

    # Sütun bazlı tip ayrımı: tek bir metin/bozuk hücrenin tüm sayısal Value kolonunu
    # object'e düşürüp pivot_table(aggfunc='mean') çökertmesini (dtype->object) engelle.
    num_data = {time_col: df[time_col]}
    num_cols = []
    txt_data = {time_col: df[time_col]}
    txt_cols = []
    for c in value_vars:
        coerced, is_num = _coerce_scada_wide_column(df[c])
        if is_num:
            num_data[c] = coerced
            num_cols.append(c)
        else:
            txt_data[c] = coerced
            txt_cols.append(c)

    turb_map = {c: col_meta[c][0] for c in value_vars}
    metric_map = {c: col_meta[c][1] for c in value_vars}

    df_final = None
    if num_cols:
        df_num_wide = pd.DataFrame(num_data)
        df_melted_num = pd.melt(
            df_num_wide, id_vars=id_vars, value_vars=num_cols,
            var_name='RawCol', value_name='Value',
        )
        if not df_melted_num.empty:
            df_melted_num['Value'] = pd.to_numeric(df_melted_num['Value'], errors='coerce')
            df_melted_num['Turbine'] = df_melted_num['RawCol'].map(turb_map)
            df_melted_num['Metric'] = df_melted_num['RawCol'].map(metric_map)
            df_melted_num.drop(columns=['RawCol'], inplace=True)
            df_final = df_melted_num.pivot_table(
                index=[time_col, 'Turbine'],
                columns='Metric',
                values='Value',
                aggfunc='mean',
            ).reset_index()

    if txt_cols:
        df_txt_wide = pd.DataFrame(txt_data)
        df_melted_txt = pd.melt(
            df_txt_wide, id_vars=id_vars, value_vars=txt_cols,
            var_name='RawCol', value_name='Value',
        )
        if not df_melted_txt.empty:
            df_melted_txt['Turbine'] = df_melted_txt['RawCol'].map(turb_map)
            df_melted_txt['Metric'] = df_melted_txt['RawCol'].map(metric_map)
            df_melted_txt.drop(columns=['RawCol'], inplace=True)
            df_txt_piv = df_melted_txt.pivot_table(
                index=[time_col, 'Turbine'],
                columns='Metric',
                values='Value',
                aggfunc='first',
            ).reset_index()
            if df_final is None or df_final.empty:
                df_final = df_txt_piv
            else:
                new_txt_metrics = [c for c in df_txt_piv.columns if c not in df_final.columns]
                if new_txt_metrics:
                    df_final = df_final.merge(
                        df_txt_piv[[time_col, 'Turbine'] + new_txt_metrics],
                        on=[time_col, 'Turbine'],
                        how='outer',
                    )

    if df_final is None or df_final.empty:
        raise ValueError("SCADA verisi sütunları eritilirken (melt) geçerli satır bulunamadı.")
    
    for col in df_final.columns:
        cl = str(col).lower()
        if 'active power' in cl and not any(ex in cl for ex in ('limit', 'setpoint', 'reactive')):
            col_series = pd.to_numeric(df_final[col], errors='coerce')
            if is_wh_power_series(col_series):
                df_final[col] = (col_series / 1000.0) * 6.0
            else:
                df_final[col] = col_series
        elif 'run' in cl and 'hour' in cl and ('%' in cl or 'percent' in cl):
            col_series = pd.to_numeric(df_final[col], errors='coerce')
            df_final[col] = col_series.clip(0.0, 100.0) * 6.0
            
    return optimize_dtypes(df_final)


def merge_consecutive_events(df_events, max_gap_seconds=600):
    """
    Aynı türbinde iki arızanın bitişi ile başlangıcı arasında 10 dakikadan (max_gap_seconds)
    daha az fark varsa arızaları tek bir olay (incident) bloğunda birleştirir.
    Süreleri (Duration, Duration (Min)) ve kayıp enerjiyi (Lost kWh) toplar.
    Bloktaki ilk/ana gerçek arıza kodunu ve açıklamasını muhafaza eder.
    """
    if df_events is None or df_events.empty:
        return df_events
        
    df = df_events.copy()
    # Türbin kod standardı (SCADA ile aynı: T01 → WTG01). Eşleşmeyen kod olay-SCADA
    # çakışmasını ve günlük özet birleştirmesini sessizce bozar.
    if 'Turbine' in df.columns:
        df['Turbine'] = df['Turbine'].apply(normalize_turbine_code)
    if 'Time from' in df.columns and not pd.api.types.is_datetime64_any_dtype(df['Time from']):
        df['Time from'] = pd.to_datetime(df['Time from'], errors='coerce')
    if 'Time to' in df.columns and not pd.api.types.is_datetime64_any_dtype(df['Time to']):
        df['Time to'] = pd.to_datetime(df['Time to'], errors='coerce')
    if 'Lost kWh' in df.columns:
        df['Lost kWh'] = pd.to_numeric(df['Lost kWh'], errors='coerce').fillna(0)
    if 'Duration (Min)' not in df.columns and 'Time from' in df.columns and 'Time to' in df.columns:
        df['Duration (Min)'] = (df['Time to'] - df['Time from']).dt.total_seconds() / 60.0
    else:
        df['Duration (Min)'] = pd.to_numeric(df['Duration (Min)'], errors='coerce').fillna(0)

    if 'Turbine' not in df.columns or 'Time from' not in df.columns or 'Time to' not in df.columns:
        return df

    # Geçerli zamanı olmayan satırları temizle ve sırala
    df = df.dropna(subset=['Time from', 'Time to']).sort_values(by=['Turbine', 'Time from', 'Time to']).reset_index(drop=True)
    
    def is_service(ev, cat, txt):
        s_ev = str(ev).strip()
        s_cat = str(cat).strip().lower()
        s_txt = str(txt).strip().lower()
        return s_ev in ['220', '220.0'] or 'new service state' in s_txt or ('unscheduled' in s_cat and s_ev in ['220', '220.0', ''])

    merged_records = []
    
    for turb, g in df.groupby('Turbine', sort=False):
        g = g.sort_values(by=['Time from', 'Time to']).reset_index(drop=True)
        turbine_records = g.to_dict('records')
        
        current_block = None
        
        for r in turbine_records:
            if current_block is None:
                current_block = dict(r)
                cal_span_min = max(0.0, (current_block['Time to'] - current_block['Time from']).total_seconds() / 60.0)
                if current_block.get('Duration (Min)', 0) <= 0 or current_block['Duration (Min)'] > cal_span_min:
                    current_block['Duration (Min)'] = cal_span_min
            else:
                gap_sec = (r['Time from'] - current_block['Time to']).total_seconds()
                
                # Gap <= max_gap_seconds (10 dakika) veya olaylar çakışıyorsa (gap <= 0)
                if gap_sec <= max_gap_seconds:
                    old_end = current_block['Time to']
                    new_end = max(old_end, r['Time to'])
                    current_block['Time to'] = new_end
                    
                    cal_span_min = max(0.0, (current_block['Time to'] - current_block['Time from']).total_seconds() / 60.0)
                    r_dur = float(r.get('Duration (Min)', 0))
                    r_loss = float(r.get('Lost kWh', 0))
                    
                    if gap_sec < 0:
                        # Çakışma durumu:
                        # r olayı mevcut bloğun tamamen içindeyse (mükerrer veya alt olay)
                        if r['Time to'] <= old_end:
                            # Tamamen mevcut blok içinde. Ekstra süre eklenmez.
                            pass
                        else:
                            # r olayı mevcut bloğu aşıyor: sadece aşan kısmı ekle
                            extra_min = (r['Time to'] - old_end).total_seconds() / 60.0
                            current_block['Duration (Min)'] = min(float(current_block.get('Duration (Min)', 0)) + extra_min, cal_span_min)
                            if r_dur > 0:
                                ratio = min(1.0, extra_min / r_dur)
                                current_block['Lost kWh'] = float(current_block.get('Lost kWh', 0)) + r_loss * ratio
                    else:
                        # gap_sec >= 0: Ardışık olaylar (0 ile 10 dk arası boşluk)
                        current_block['Duration (Min)'] = min(float(current_block.get('Duration (Min)', 0)) + r_dur, cal_span_min)
                        current_block['Lost kWh'] = float(current_block.get('Lost kWh', 0)) + r_loss
                    
                    # Kesin Fiziksel Üst Sınır: Duruş süresi takvim farkını asla aşamaz!
                    if current_block['Duration (Min)'] > cal_span_min:
                        current_block['Duration (Min)'] = cal_span_min
                    
                    # Eğer mevcut blok 220 servis kaydıysa ve yeni gelen gerçek arızaysa, arıza kodunu güncelle
                    cb_serv = is_service(current_block.get('Event'), current_block.get('Category'), current_block.get('Event text'))
                    r_serv = is_service(r.get('Event'), r.get('Category'), r.get('Event text'))
                    if cb_serv and not r_serv:
                        current_block['Event'] = r.get('Event')
                        current_block['Event text'] = r.get('Event text')
                        current_block['Category'] = r.get('Category')
                        
                    # Süre metnini kümülatif Saat:Dakika:Saniye (HH:MM:SS) formatında biçimlendir
                    tot_sec = int(round(current_block['Duration (Min)'] * 60))
                    tot_hours = tot_sec // 3600
                    m = (tot_sec % 3600) // 60
                    s = tot_sec % 60
                    if 'Duration' in current_block:
                        current_block['Duration'] = f"{tot_hours:02d}:{m:02d}:{s:02d}"
                else:
                    # 10 dakikadan fazla ara var: mevcut olayı kaydet, yeni olayı başlat
                    if 'Duration' in current_block and pd.notna(current_block.get('Duration (Min)')):
                        t_sec = int(round(current_block['Duration (Min)'] * 60))
                        t_h = t_sec // 3600
                        t_m = (t_sec % 3600) // 60
                        t_s = t_sec % 60
                        current_block['Duration'] = f"{t_h:02d}:{t_m:02d}:{t_s:02d}"
                    merged_records.append(current_block)
                    current_block = dict(r)
                    cal_span_min = max(0.0, (current_block['Time to'] - current_block['Time from']).total_seconds() / 60.0)
                    if current_block.get('Duration (Min)', 0) <= 0 or current_block['Duration (Min)'] > cal_span_min:
                        current_block['Duration (Min)'] = cal_span_min
                    
        if current_block is not None:
            if 'Duration' in current_block and pd.notna(current_block.get('Duration (Min)')):
                t_sec = int(round(current_block['Duration (Min)'] * 60))
                t_h = t_sec // 3600
                t_m = (t_sec % 3600) // 60
                t_s = t_sec % 60
                current_block['Duration'] = f"{t_h:02d}:{t_m:02d}:{t_s:02d}"
            merged_records.append(current_block)
            
    res_df = pd.DataFrame(merged_records)
    return res_df


def process_event_data(df, version=2, skip_merge=False):
    if 'Time from' in df.columns:
        df['Time from'] = pd.to_datetime(df['Time from'], errors='coerce')
    if 'Time to' in df.columns:
        df['Time to'] = pd.to_datetime(df['Time to'], errors='coerce')
        
    if 'Time from' in df.columns and 'Time to' in df.columns:
        df['Duration (Min)'] = (df['Time to'] - df['Time from']).dt.total_seconds() / 60.0
        
    # Parquet formatına kaydederken hata verebilecek tüm 'datetime.time' sütunlarını (Örn: Duration, Total vb.) stringe çevir
    import datetime
    for col in df.columns:
        if df[col].dtype == 'O' or df[col].dtype == 'object':
            if df[col].apply(lambda x: isinstance(x, datetime.time)).any():
                df[col] = df[col].astype(str)
                
    if 'Lost kWh' in df.columns:
        df['Lost kWh'] = pd.to_numeric(df['Lost kWh'], errors='coerce').fillna(0)
        
    if 'Category' in df.columns and 'Turbine' in df.columns and 'Time from' in df.columns and 'Time to' in df.columns:
        df = df.sort_values(by=['Turbine', 'Time from']).reset_index(drop=True)
        
        cat_str = df['Category'].astype(str).str.strip().str.lower()
        is_empty_mask = df['Category'].isna() | cat_str.isin(['none', 'nan', 'null', ''])
        
        # 1. Aşama: Önceki kayıttan tamamlama (Aynı türbin, dolu kategori, gap <= 30 dk)
        turb_same_prev = df['Turbine'] == df['Turbine'].shift(1)
        prev_cat = df['Category'].shift(1)
        prev_cat_str = prev_cat.astype(str).str.strip().str.lower()
        prev_not_empty = (~prev_cat.isna()) & (~prev_cat_str.isin(['none', 'nan', 'null', '']))
        gap_prev_mins = (df['Time from'] - df['Time to'].shift(1)).dt.total_seconds() / 60.0
        
        mask_prev = is_empty_mask & turb_same_prev & prev_not_empty & (gap_prev_mins >= 0) & (gap_prev_mins <= 30)
        
        for col in ['Category', 'Event', 'Event text']:
            if col in df.columns:
                df.loc[mask_prev, col] = df[col].shift(1)[mask_prev]
                
        # 2. Aşama: Kalan boşlukları sonraki kayıttan tamamlama
        cat_str_rem = df['Category'].astype(str).str.strip().str.lower()
        is_empty_rem = df['Category'].isna() | cat_str_rem.isin(['none', 'nan', 'null', ''])
        
        turb_same_next = df['Turbine'] == df['Turbine'].shift(-1)
        next_cat = df['Category'].shift(-1)
        next_cat_str = next_cat.astype(str).str.strip().str.lower()
        next_not_empty = (~next_cat.isna()) & (~next_cat_str.isin(['none', 'nan', 'null', '']))
        gap_next_mins = (df['Time from'].shift(-1) - df['Time to']).dt.total_seconds() / 60.0
        
        mask_next = is_empty_rem & turb_same_next & next_not_empty & (gap_next_mins >= 0) & (gap_next_mins <= 30)
        
        for col in ['Category', 'Event', 'Event text']:
            if col in df.columns:
                df.loc[mask_next, col] = df[col].shift(-1)[mask_next]

        cat_final = df['Category'].astype(str).str.strip().str.lower()
        is_still_empty = df['Category'].isna() | cat_final.isin(['none', 'nan', 'null', ''])
        # Kategorisi None olan gerçek duruşları (örn: WTG17 515 saatlik duruş) ASLA SİLME!
        # Onları 'Kategorisiz Duruş' olarak koru.
        if is_still_empty.any():
            df.loc[is_still_empty, 'Category'] = 'Kategorisiz Duruş'
            if 'Event text' in df.columns:
                no_txt = df['Event text'].isna() | df['Event text'].astype(str).str.strip().str.lower().isin(['none', 'nan', 'null', ''])
                df.loc[is_still_empty & no_txt, 'Event text'] = 'Duruş (Kategori Yok / None)'
        
        # 10 Dakikadan Az Aralıklı Ardışık Arıza Birleştirme Kuralını İşlet
        if not skip_merge:
            df = merge_consecutive_events(df, max_gap_seconds=600)
        
    return df


def filter_and_clip_event_data(df_event, start_date, end_date, df_scada=None, mapping=None, curves=None, max_gap_seconds=600, use_density=True, turbine_meta=None):
    """
    Event Log verisini verilen tarih aralığına (start_date, end_date) göre filtreler ve
    aralığın dışına taşan başlangıç/bitiş saatlerini tam pencere sınırlarına kırpar (clip).
    Süreleri (Duration, Duration (Min)) yeniden hesaplar.
    """
    if df_event is None or df_event.empty:
        return pd.DataFrame()
    df = df_event.copy()
    time_col = 'Time from'
    if time_col not in df.columns:
        for col in df.columns:
            if any(k in col.lower() for k in ['start', 'from', 'zaman', 'tarih', 'time']):
                time_col = col
                break
                
    if not pd.api.types.is_datetime64_any_dtype(df[time_col]):
        df[time_col] = pd.to_datetime(df[time_col], errors='coerce')
        
    w_start = pd.to_datetime(start_date)
    w_end = pd.to_datetime(end_date) + pd.Timedelta(days=1) - pd.Timedelta(nanoseconds=1)
    
    end_col = 'Time to' if 'Time to' in df.columns else time_col
    if not pd.api.types.is_datetime64_any_dtype(df[end_col]):
        df[end_col] = pd.to_datetime(df[end_col], errors='coerce')
        
    mask = (df[time_col] <= w_end) & (df[end_col] >= w_start)
    df_filtered = df[mask].copy()
    
    if df_filtered.empty:
        return df_filtered
        
    orig_dur = (df_filtered[end_col] - df_filtered[time_col]).dt.total_seconds() / 60.0
    orig_dur = orig_dur.replace(0, 1)

    df_filtered[time_col] = df_filtered[time_col].clip(lower=w_start)
    df_filtered[end_col] = df_filtered[end_col].clip(upper=w_end)
    df_filtered['Duration (Min)'] = (df_filtered[end_col] - df_filtered[time_col]).dt.total_seconds() / 60.0

    # Lost kWh: doğrusal orantı (fallback)
    # Faz 3: apply(axis=1) yerine hizalı dizi + Python round (semantik birebir;
    # bkz. golden test: round() ile .round() aynı DEĞİLDİR, o yüzden .round() yasak).
    if 'Lost kWh' in df_filtered.columns:
        _lost = [float(v) for v in df_filtered['Lost kWh'].to_numpy()]
        _dur = df_filtered['Duration (Min)'].to_numpy(dtype=float)
        _od = orig_dur.to_numpy(dtype=float)
        df_filtered['Lost kWh'] = np.array(
            [round(l * (d / o)) if o > 0 else l for l, d, o in zip(_lost, _dur, _od)],
            dtype=float,
        )

    # Calculated Lost kWh: SCADA + Power Curve tabanlı fiziksel rüzgar integrali (kırpılmış aralık)
    # Majör Komponent Hasarı kayıtları önceden major_downtime_service üzerinden hesaplandığı için
    # yeniden SCADA hesabıyla ezilmez; yalnızca kırpılma oranında orantılanır.
    if df_scada is not None and mapping is not None and curves is not None and not df_scada.empty:
        _maj_mask = (
            df_filtered['Category'].astype(str).eq('Majör Komponent Hasarı')
            if 'Category' in df_filtered.columns else pd.Series(False, index=df_filtered.index)
        )
        _maj_saved = None
        if _maj_mask.any():
            _maj_saved = df_filtered.loc[_maj_mask].copy()
            _dur_m = _maj_saved['Duration (Min)'].to_numpy(dtype=float)
            _od_m = orig_dur.loc[_maj_mask].to_numpy(dtype=float)
            for _mc in ('Calculated Lost kWh (IEC)', 'Calculated Lost kWh (Standart)', 'Calculated Lost kWh (Selected)', 'Calculated Lost kWh'):
                if _mc in _maj_saved.columns:
                    _mv = [float(v) for v in _maj_saved[_mc].fillna(0).to_numpy()]
                    _maj_saved[_mc] = np.array([round(c * (d / o), 1) if o > 0 else c for c, d, o in zip(_mv, _dur_m, _od_m)], dtype=float)
        # Hızlı binary search fonksiyonunu kullanarak 15 dakikalık loop'u 0.3 saniyeye düşürüyoruz!
        df_filtered = calculate_event_losses(df_filtered, df_scada, mapping, curves, use_density=use_density, turbine_meta=turbine_meta)
        if _maj_saved is not None and not _maj_saved.empty:
            for _mc in ('Calculated Lost kWh (IEC)', 'Calculated Lost kWh (Standart)', 'Calculated Lost kWh (Selected)', 'Calculated Lost kWh'):
                if _mc in _maj_saved.columns and _mc in df_filtered.columns:
                    df_filtered.loc[_maj_saved.index, _mc] = _maj_saved[_mc]
    else:
        # Eğer SCADA yoksa, 'Calculated Lost kWh (Selected)' veya mevcut ön-hesaplı sütunları doğrusal orantı ile kırp
        # (round(x, 1) Python semantiği korunur; .round(1) KULLANILMAZ — golden test).
        _dur2 = df_filtered['Duration (Min)'].to_numpy(dtype=float)
        _od2 = orig_dur.to_numpy(dtype=float)

        for col_name in ['Calculated Lost kWh (IEC)', 'Calculated Lost kWh (Standart)', 'Calculated Lost kWh']:
            if col_name in df_filtered.columns:
                _c_vals = [float(v) for v in df_filtered[col_name].fillna(0).to_numpy()]
                df_filtered[col_name] = np.array(
                    [round(c * (d / o), 1) if o > 0 else c for c, d, o in zip(_c_vals, _dur2, _od2)],
                    dtype=float,
                )

        # 'Calculated Lost kWh (Selected)' HER ZAMAN use_density bayrağına göre
        # kırpılmış (IEC) veya (Standart) sütundan üretilir; eski seçim korunmaz.
        if 'Calculated Lost kWh (Selected)' in df_filtered.columns:
            _calc = [float(v) for v in df_filtered['Calculated Lost kWh (Selected)'].fillna(0).to_numpy()]
            df_filtered['Calculated Lost kWh (Selected)'] = np.array(
                [round(c * (d / o), 1) if o > 0 else c for c, d, o in zip(_calc, _dur2, _od2)],
                dtype=float,
            )
        # Kaynak (IEC/Standart) sütun varsa yukarıdaki oranlanmış eski değerin
        # üzerine yazılır (use_density bayrağına göre).
        _sel_src = None
        if use_density and 'Calculated Lost kWh (IEC)' in df_filtered.columns:
            _sel_src = 'Calculated Lost kWh (IEC)'
        elif not use_density and 'Calculated Lost kWh (Standart)' in df_filtered.columns:
            _sel_src = 'Calculated Lost kWh (Standart)'
        elif 'Calculated Lost kWh' in df_filtered.columns:
            _sel_src = 'Calculated Lost kWh'

        if _sel_src is not None:
            df_filtered['Calculated Lost kWh (Selected)'] = df_filtered[_sel_src].to_numpy(dtype=float)

    def fmt_dur_str(m):
        tot_sec = int(round(m * 60))
        h = tot_sec // 3600
        mins = (tot_sec % 3600) // 60
        secs = tot_sec % 60
        return f"{h:02d}:{mins:02d}:{secs:02d}"

    df_filtered['Duration'] = df_filtered['Duration (Min)'].apply(fmt_dur_str)
    return df_filtered.reset_index(drop=True)

# Günlük özet ve saf-normal maske fonksiyonları `loaders/daily_summary_builder.py` modülünden dışa aktarılır.
from loaders.daily_summary_builder import (  # noqa: E402, F401
    _compute_event_coverage_masks,
    compute_pure_normal_mask,
    build_daily_summary,
    daily_build_provenance,
    _complete_day_turbine_grid,
    get_or_load_daily_summary,
)






def parse_gamesa_aws_excel(xls_file) -> pd.DataFrame:
    import pandas as pd
    import numpy as np
    import re
    
    xls = xls_file if isinstance(xls_file, pd.ExcelFile) or hasattr(xls_file, 'sheet_names') else pd.ExcelFile(xls_file)
    
    all_sheets = []
    for sheet in xls.sheet_names:
        if sheet == 'Report Parameters':
            continue
        try:
            df_raw = xls.parse(sheet, header=None)
            
            # Her sayfada dinamik başlık satırını hafızada anında tespit et (Sayfa 1'de 10, diğerlerinde 9. satır olabiliyor)
            h_idx = None
            for r in range(min(15, len(df_raw))):
                vals = [str(x) for x in df_raw.iloc[r].values if pd.notna(x)]
                if any('Start Date' in v for v in vals) or any('Event' in v for v in vals):
                    h_idx = r
                    break
                    
            if h_idx is not None:
                df_sheet = df_raw.iloc[h_idx+1:].copy()
                df_sheet.columns = df_raw.iloc[h_idx].values
                valid_cols = [c for c in df_sheet.columns if pd.notna(c) and not str(c).startswith('Unnamed')]
                df_sheet = df_sheet[valid_cols]
                if 'Device' in df_sheet.columns:
                    df_sheet['Device'] = df_sheet['Device'].ffill()
                if 'Power Plant' in df_sheet.columns:
                    df_sheet['Power Plant'] = df_sheet['Power Plant'].ffill()
                all_sheets.append(df_sheet)
        except Exception as e:
            logger.warning(f"Gamesa AWS sayfası {sheet} okunamadı: {e}")
            continue

    if not all_sheets:
        return pd.DataFrame()

    df_all = pd.concat(all_sheets, ignore_index=True)
    
    def fix_dev(d):
        if pd.isna(d):
            return None
        d = str(d).strip()
        if not d or d.lower() in ('nan', 'none', '<na>'):
            return None
        if d.startswith('T') and len(d) == 3 and d[1:].isdigit():
            return f'WTG{d[1:]}'
        return d

    def _clean_turb_series(s):
        out = s.astype('string').str.strip()
        low = out.str.lower()
        valid = out.notna() & (out != '') & (low != 'nan') & (low != 'none') & (low != '<na>')
        return out.where(valid)

    has_dev = 'Device' in df_all.columns
    has_turb = 'Turbine' in df_all.columns
    if has_dev:
        _dev_turb = df_all['Device'].map(fix_dev)
        if has_turb:
            # Device değeri boş/NaN olan satırlarda mevcut Turbine kolonu korunur.
            _old_turb = _clean_turb_series(df_all['Turbine'])
            df_all['Turbine'] = _dev_turb.where(_dev_turb.notna(), _old_turb)
        else:
            df_all['Turbine'] = _dev_turb
    elif has_turb:
        # Device kolonu yoksa mevcut Turbine kolonu olduğu gibi (temizlenerek) korunur.
        df_all['Turbine'] = _clean_turb_series(df_all['Turbine'])
    else:
        logger.warning(
            "Gamesa AWS Event raporunda 'Device' veya 'Turbine' kolonu bulunamadı; "
            "türbin eşlemesi yapılamadığı için boş çerçeve dönülüyor."
        )
        return pd.DataFrame()

    if 'Start Date' in df_all.columns:
        df_all['Time from'] = pd.to_datetime(df_all['Start Date'], dayfirst=True, errors='coerce')
    if 'End Date' in df_all.columns:
        df_all['Time to'] = pd.to_datetime(df_all['End Date'], dayfirst=True, errors='coerce')
    
    df_all = df_all.dropna(subset=['Time from', 'Time to'])
    if 'Turbine' not in df_all.columns:
        return pd.DataFrame()
    _turb_filled = df_all['Turbine'].fillna('').astype(str).str.strip()
    df_all = df_all[_turb_filled.str.startswith('WTG')].copy()
    
    subev_col = next((c for c in df_all.columns if 'subevent' in str(c).lower()), None)
    re_code = re.compile(r'^(\d+)\s+(.*)')
    
    t_report_start = df_all['Time from'].min()
    t_report_end = df_all['Time to'].max()
    consolidated_events = []
    
    for turb, df_t in df_all.groupby('Turbine'):
        df_t = df_t.sort_values(by=['Time from', 'Time to']).reset_index(drop=True)
        
        # RUNNING aralıklarını tespit et
        ev_series = df_t['Event'].astype(str).str.upper()
        running_mask = ev_series.str.contains('RUNNING', na=False)
        running_df = df_t[running_mask].sort_values(by=['Time from', 'Time to']).reset_index(drop=True)
        
        non_running_df = df_t[~running_mask].copy()
        if non_running_df.empty and running_df.empty:
            continue
            
        nr_times = non_running_df['Time from'].values
        nr_end_times = non_running_df['Time to'].values
        nr_cats = non_running_df['Category'].fillna('').astype(str).str.lower().values
        nr_events = non_running_df['Event'].fillna('').astype(str).values
        nr_subevs = non_running_df[subev_col].fillna('').astype(str).values if subev_col else np.array([])
        
        raw_intervals = []
        if not running_df.empty:
            r_froms = running_df['Time from'].values
            r_tos = running_df['Time to'].values
            
            merged_r_from = [r_froms[0]]
            merged_r_to = [r_tos[0]]
            for rf, rt in zip(r_froms[1:], r_tos[1:]):
                if (rf - merged_r_to[-1]) <= np.timedelta64(1, 's'):
                    if rt > merged_r_to[-1]:
                        merged_r_to[-1] = rt
                else:
                    merged_r_from.append(rf)
                    merged_r_to.append(rt)
                    
            # 1. Başlangıç boşluğu (Rapor başlangıcından ilk çalışmaya kadar)
            if (merged_r_from[0] - t_report_start) >= np.timedelta64(60, 's'):
                raw_intervals.append((t_report_start, merged_r_from[0]))
                
            # 2. Çalışmalar arası duruşlar
            n_merg = len(merged_r_to) - 1
            for k in range(n_merg):
                start_down = merged_r_to[k]
                end_down = merged_r_from[k+1]
                if (end_down - start_down) >= np.timedelta64(1, 's'):
                    raw_intervals.append((start_down, end_down))
                    
            # 3. Bitiş boşluğu (Son çalışmadan rapor bitişine kadar)
            if (t_report_end - merged_r_to[-1]) >= np.timedelta64(60, 's'):
                raw_intervals.append((merged_r_to[-1], t_report_end))
        else:
            # Turbin rapor donemi boyunca hic calismadiysa (orn. WTG02 arizasi):
            # Tum ayi kapsayan kesintisiz durus tek bir ariza kaydi (744 saat) olarak ele alinir
            raw_intervals.append((t_report_start, t_report_end))
        # Bat Shield / Kısıt duruşu ardından gelen arıza geçişlerini ayır (Split)
        downtime_intervals = []
        for s_down, e_down in raw_intervals:
            cur_start = s_down
            while True:
                mask_bat = (
                    (abs(df_t['Time from'] - cur_start) <= np.timedelta64(2, 's')) &
                    (
                        (df_t['Event'].astype(str).str.contains('Bat Shield', case=False, na=False)) |
                        (df_t[subev_col].astype(str).str.contains('Bat Shield', case=False, na=False) if subev_col else False)
                    )
                )
                bat_matches = df_t[mask_bat]
                if not bat_matches.empty:
                    b_end = bat_matches.iloc[0]['Time to']
                    dur_bat = (b_end - cur_start) / np.timedelta64(1, 's')
                    rem_dur = (e_down - b_end) / np.timedelta64(1, 's')
                    if dur_bat >= 1 and rem_dur >= 60:
                        after_mask = (df_t['Time from'] >= b_end - np.timedelta64(5, 's')) & (df_t['Time from'] < e_down)
                        after_events = df_t[after_mask]
                        has_fault = after_events[
                            (after_events['Category'].fillna('').astype(str).str.lower() == 'alarm') |
                            (after_events['Event'].fillna('').astype(str).str.contains('EMERGENCY|TRIP', case=False, na=False))
                        ]
                        if not has_fault.empty:
                            downtime_intervals.append((cur_start, b_end))
                            cur_start = b_end
                            continue
                downtime_intervals.append((cur_start, e_down))
                break
                
        for start_down, end_down in downtime_intervals:
            dur_ns = end_down - start_down
            dur_sec = dur_ns / np.timedelta64(1, 's')
            if dur_sec <= 0:
                continue
                
            t_min = start_down - np.timedelta64(2, 's')
            t_max = end_down
            
            # Duruş penceresi ile kesişen aktif kayıtları filtrele
            overlap_mask = (nr_times < t_max) & (nr_end_times > t_min)
            c_times = nr_times[overlap_mask]
            c_cats = nr_cats[overlap_mask]
            c_events = nr_events[overlap_mask]
            c_subevs = nr_subevs[overlap_mask] if subev_col else []
            c_len = len(c_times)
            
            # Kural: Saf haberleşme kopması (Aralıkta hiçbir alarm/pause/emergency/trip yoksa ve sadece NO COMMUNICATE varsa duruş sayma)
            if c_len > 0:
                has_alarm_or_pause = False
                for ci in range(c_len):
                    cev = c_events[ci].upper()
                    ccat = c_cats[ci]
                    csub = c_subevs[ci] if subev_col else ''
                    if ccat == 'alarm' or any(w in cev for w in ['PAUSE', 'STOP', 'EMERGENCY', 'TRIP']):
                        has_alarm_or_pause = True
                        break
                    if csub and csub.lower() != 'nan' and csub[0].isdigit():
                        has_alarm_or_pause = True
                        break
                if not has_alarm_or_pause:
                    if all('NO COMMUNICATE' in c_events[ci].upper() for ci in range(c_len)):
                        continue
                        
            picked_code = "0"
            picked_text = "Windturbine STOP"
            picked_cat = "State"
            found_root_cause = False
            
            # 1. Öncelik: Tam duruşun başlangıç zamanıyla (±2 saniye) eşleşen sayısal kodlu alt arıza (SubEvent)
            if subev_col and c_len > 0:
                for ci in range(c_len):
                    if abs(c_times[ci] - start_down) <= np.timedelta64(2, 's'):
                        stxt = c_subevs[ci].strip()
                        if stxt and stxt.lower() != 'nan':
                            m = re_code.match(stxt)
                            if m:
                                picked_code = m.group(1)
                                picked_text = m.group(2).strip()
                                picked_cat = c_cats[ci].capitalize() or "State"
                                found_root_cause = True
                                break
                                
            # 2. Öncelik: Duruş aralığında aktif Category == 'Alarm' olan kayıtlar
            if not found_root_cause and c_len > 0:
                alarm_indices = [ci for ci in range(c_len) if c_cats[ci] == 'alarm']
                # Genel durum/devreye girememe (693) yerine öncelikle spesifik ekipman arızalarını tercih et
                specific_alarms = [ci for ci in alarm_indices if not ('693' in c_events[ci] or (subev_col and '693' in str(c_subevs[ci])))]
                candidates = specific_alarms if specific_alarms else alarm_indices
                for ci in candidates:
                    cev = c_events[ci].strip()
                    csub = c_subevs[ci].strip() if subev_col else ''
                    m = re_code.match(cev)
                    if m:
                        picked_code = m.group(1)
                        picked_text = m.group(2).strip()
                        picked_cat = "Alarm"
                        found_root_cause = True
                        break
                    elif csub and csub.lower() != 'nan':
                        m2 = re_code.match(csub)
                        if m2:
                            picked_code = m2.group(1)
                            picked_text = m2.group(2).strip()
                            picked_cat = "Alarm"
                            found_root_cause = True
                            break
                    else:
                        picked_code = "0"
                        picked_text = cev
                        picked_cat = "Alarm"
                        found_root_cause = True
                        break
                        
            # 3. Öncelik: Duruş penceresi içinde herhangi bir zamanda başlayan sayısal kodlu SubEvent
            if not found_root_cause and subev_col and c_len > 0:
                for ci in range(c_len):
                    stxt = c_subevs[ci].strip()
                    if stxt and stxt.lower() != 'nan':
                        m = re_code.match(stxt)
                        if m:
                            picked_code = m.group(1)
                            picked_text = m.group(2).strip()
                            picked_cat = c_cats[ci].capitalize() or "State"
                            found_root_cause = True
                            break
                            
            # 4. Öncelik: PAUSE / STOP / EMERGENCY
            if not found_root_cause and c_len > 0:
                for ci in range(c_len):
                    cev = c_events[ci].upper()
                    if 'EMERGENCY' in cev:
                        picked_code = "0"
                        picked_text = "Windturbine EMERGENCY"
                        picked_cat = "State"
                        break
                    elif 'PAUSE' in cev:
                        picked_code = "0"
                        picked_text = "Windturbine PAUSE"
                        picked_cat = "State"
                        break
                    elif 'STOP' in cev:
                        picked_code = "0"
                        picked_text = "Windturbine STOP"
                        picked_cat = "State"
                        break
                        
            dur_min = dur_sec / 60.0
            tot_sec = int(round(dur_sec))
            tot_hours = tot_sec // 3600
            mm = (tot_sec % 3600) // 60
            ss = tot_sec % 60
            dur_str = f"{tot_hours:02d}:{mm:02d}:{ss:02d}"
            
            consolidated_events.append({
                'Turbine': turb,
                'Category': picked_cat,
                'Event': float(picked_code) if picked_code.isdigit() else 0.0,
                'Event text': picked_text,
                'Time from': pd.to_datetime(start_down),
                'Time to': pd.to_datetime(end_down),
                'Duration': dur_str,
                'Duration (Min)': dur_min,
                'Lost kWh': 0.0
            })
            
    if not consolidated_events:
        return pd.DataFrame()
    return pd.DataFrame(consolidated_events)

