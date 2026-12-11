import os
import json
import logging
import re
import numpy as np
import pandas as pd
from infrastructure.cache import safe_cache_data

logger = logging.getLogger(__name__)


def _norm_turb_alias(val):
    """Türbin kodunu normalize eder (T01 -> WTG01, '53197363.0' -> '53197363')."""
    x = str(val).strip().upper()
    x = re.sub(r'^(\d+)\.0+$', r'\1', x)
    if re.match(r'^(WTG|T)\s*\d+$', x):
        x = re.sub(r'^(WTG|T)\s*(\d+)$', r'WTG\2', x)
    return x


def _enrich_mapping_with_aliases(mapping_dict):
    """Seri numaralı mapping anahtarlarına (örn. 53197363 -> T01) WTGxx takma adları ekler."""
    if not isinstance(mapping_dict, dict):
        return mapping_dict
    meta_all = load_turbine_metadata()
    for plant_name, site_map in mapping_dict.items():
        if not isinstance(site_map, dict):
            continue
        p_meta = meta_all.get(plant_name, {}) if isinstance(meta_all, dict) else {}
        for raw_key, pc_name in list(site_map.items()):
            norm_k = _norm_turb_alias(raw_key)
            if norm_k:
                site_map.setdefault(norm_k, pc_name)
            entry = p_meta.get(raw_key) if isinstance(p_meta, dict) else None
            if isinstance(entry, dict):
                for field in ('designation', 'turbine'):
                    alias_raw = entry.get(field)
                    if alias_raw:
                        alias_k = _norm_turb_alias(alias_raw)
                        if alias_k:
                            site_map.setdefault(alias_k, pc_name)
    return mapping_dict


def resolve_turbine_meta(plant_meta, turbine_id):
    """Türbin meta verisini doğrudan anahtar veya designation/WTG takma adıyla bulur."""
    if not isinstance(plant_meta, dict) or not turbine_id:
        return {}
    direct = plant_meta.get(turbine_id)
    if isinstance(direct, dict):
        return direct
    target = _norm_turb_alias(turbine_id)
    for k, entry in plant_meta.items():
        if not isinstance(entry, dict):
            continue
        if _norm_turb_alias(k) == target:
            return entry
        for field in ("designation", "turbine"):
            val = entry.get(field)
            if val and _norm_turb_alias(val) == target:
                return entry
    return {}

@safe_cache_data(ttl=7200, max_entries=5)
def load_power_curve_master(file=None):
    """
    Power Curve Master verilerini ve santral-türbin eşleştirmelerini yükler.
    Öncelikle yüksek performanslı 'data/power_curves.parquet' ve 'data/pc_mapping.parquet'
    dosyalarını okur (<5 ms). Bulunamazsa Excel'den okuyup otomatik parquet oluşturur.
    """
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        from config.data_paths import oku_ortak as _dp_ortak
        pq_curves_path = str(_dp_ortak("power_curves.parquet"))
        pq_mapping_path = str(_dp_ortak("pc_mapping.parquet"))
    except Exception:
        pq_curves_path = os.path.join(base_dir, "data", "power_curves.parquet")
        pq_mapping_path = os.path.join(base_dir, "data", "pc_mapping.parquet")
    if file and os.path.isabs(file):
        excel_path = file
    elif file:
        excel_path = os.path.join(base_dir, file)
    else:
        try:
            from config.data_paths import oku_ortak as _dp_ortak2
            excel_path = str(_dp_ortak2("PowerCurveMaster.xlsx"))
        except Exception:
            excel_path = os.path.join(base_dir, "data", "PowerCurveMaster.xlsx")

    # 1. Parquet öncelikli okuma
    if os.path.exists(pq_curves_path) and os.path.exists(pq_mapping_path):
        try:
            df_c_all = pd.read_parquet(pq_curves_path)
            df_m_all = pd.read_parquet(pq_mapping_path)
            
            curves_dict = {}
            for pc_name, grp in df_c_all.groupby('Power_Curve'):
                df_sub = grp[['Wind_Speed', 'Active_Power_kW']].rename(
                    columns={'Wind_Speed': 'Wind Speed (m/s)', 'Active_Power_kW': 'Active Power (kW)'}
                ).sort_values('Wind Speed (m/s)').reset_index(drop=True)
                curves_dict[str(pc_name)] = df_sub
                
            mapping_dict = {}
            for plant_name, grp in df_m_all.groupby('Plant'):
                mapping_dict[str(plant_name)] = dict(zip(grp['Turbine'].astype(str), grp['Power_Curve'].astype(str)))
                
            return _enrich_mapping_with_aliases(mapping_dict), curves_dict
        except Exception as ex:
            print(f"Parquet okuma hatası, Excel'e dönülüyor: {ex}")

    # 2. Excel okuma ve otomatik Parquet oluşturma
    if not os.path.exists(excel_path):
        return {}, {}

    xls = pd.ExcelFile(excel_path)
    sheet_names = xls.sheet_names
    
    mapping_dict = {}
    curves_dict = {}
    curve_rows = []
    
    for sheet in sheet_names:
        if sheet.startswith('PC'):
            df_curve = pd.read_excel(xls, sheet_name=sheet, skiprows=12, header=None)
            df_curve = df_curve.dropna(subset=[0, 1]) 
            if not df_curve.empty:
                df_curve.columns = ['Wind Speed (m/s)', 'Active Power (kW)'] + list(df_curve.columns[2:])
                curves_dict[sheet] = df_curve[['Wind Speed (m/s)', 'Active Power (kW)']]
                # Vektörize kayıt üretimi (iterrows yok): sayısala çevir, kirli
                # satırda orijinaldeki gibi yüksek sesle patla (sessiz yutma yok).
                _ws_raw = df_curve['Wind Speed (m/s)']
                _pw_raw = df_curve['Active Power (kW)']
                if _ws_raw.dtype.kind == 'M' or _pw_raw.dtype.kind == 'M':
                    raise ValueError(f"{sheet}: eğri sütununda tarih/saat değeri var")
                _ws = pd.to_numeric(_ws_raw, errors='coerce')
                _pw = pd.to_numeric(_pw_raw, errors='coerce')
                if _ws.isna().any() or _pw.isna().any():
                    raise ValueError(f"{sheet}: sayısal olmayan eğri satırı var")
                curve_rows.extend(
                    {"Power_Curve": str(sheet), "Wind_Speed": float(w), "Active_Power_kW": float(p)}
                    for w, p in zip(_ws.tolist(), _pw.tolist())
                )
            
    mapping_rows = []
    for sheet in sheet_names:
        df_temp = pd.read_excel(xls, sheet_name=sheet, nrows=15, header=None)
        
        header_row_idx = None
        wtg_col_idx = None
        pc_col_idx = None
        
        # Vektörize başlık araması (satır döngüsü yok): önce normalleştir,
        # sonra ilk eşleşen satırın konumunu al (orijinal break ile aynı).
        _low = df_temp.astype(str)
        _low = _low.apply(lambda _col: _col.str.lower().str.strip())
        _hit_mask = ((_low == 'data source name').any(axis=1)
                     & _low.apply(lambda _col: _col.str.contains('power curve sheet', na=False, regex=False)).any(axis=1))
        if _hit_mask.any():
            _pos = int(np.argmax(_hit_mask.to_numpy()))
            header_row_idx = _low.index[_pos]
            _r0 = _low.iloc[_pos].tolist()
            for i, c in enumerate(_r0):
                if c == 'data source name':
                    wtg_col_idx = i
                if 'power curve sheet' in c:
                    pc_col_idx = i
                
        if header_row_idx is not None and wtg_col_idx is not None and pc_col_idx is not None:
            df_mapping = pd.read_excel(xls, sheet_name=sheet, skiprows=header_row_idx + 1, header=None)
            valid_mapping = df_mapping.dropna(subset=[wtg_col_idx, pc_col_idx])
            
            site_mapping = {}
            _wtg_s = valid_mapping[wtg_col_idx].astype(str).str.strip()
            _pc_s = valid_mapping[pc_col_idx].astype(str).str.strip()
            site_mapping.update(zip(_wtg_s.tolist(), _pc_s.tolist()))
            mapping_rows.extend(
                {'Plant': str(sheet), 'Turbine': w, 'Power_Curve': p}
                for w, p in zip(_wtg_s.tolist(), _pc_s.tolist())
            )
            
            mapping_dict[sheet] = site_mapping
            
    # Parquet olarak kaydet
    try:
        if curve_rows:
            pd.DataFrame(curve_rows).to_parquet(pq_curves_path, index=False)
        if mapping_rows:
            pd.DataFrame(mapping_rows).to_parquet(pq_mapping_path, index=False)
    except Exception as pe:
        logger.debug(f"Power curve parquet cache yazımı atlandı: {pe}")

    return _enrich_mapping_with_aliases(mapping_dict), curves_dict


# =========================================================================
# IEC 61400-12-1 HAVA YOĞUNLUĞU HESAPLAMA MOTORU
# =========================================================================
def load_turbine_metadata():
    """
    data/turbine_metadata.json dosyasından türbin koordinat ve rakım bilgilerini yükler.
    """
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        from config.data_paths import oku_ortak as _dp_ortak3
        json_path = str(_dp_ortak3("turbine_metadata.json"))
    except Exception:
        json_path = os.path.join(base_dir, "data", "turbine_metadata.json")
    if os.path.exists(json_path):
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError) as je:
            logger.debug(f"Turbine metadata json okuma atlandı: {je}")
    return {}

def is_active_curtailment_row_mask(df):
    """Talimat Excel'i satırlarından gerçek kısıntı satırlarını seçen saf vektörel maske.

    - `talimat_turu` boş/NaN/`"talimat yok"` değilse -> aktif kısıntı (True).
    - `talimat_turu == "talimat yok"` olsa bile `yat_kgup_orani` içinde
      (Türkçe küçük harfe normalize edilerek) `"kgup"`, `"curtail"`, `"yat"`
      geçiyorsa VEYA `saatlik_kayip_mwh > 0` ise -> aktif kısıntı (True).
    - Yalnızca her ikisi de kısıntı belirtmiyorsa elenir (False).
    """
    import pandas as pd
    try:
        if df is None or len(df) == 0:
            return pd.Series([], dtype=bool)
        idx = df.index
        if "talimat_turu" in df.columns:
            _tt = df["talimat_turu"]
            _isna = _tt.isna()
            _norm = (
                _tt.astype(str).str.strip().str.lower()
                .str.replace("ı", "i", regex=False).str.replace("ş", "s", regex=False)
                .str.replace("ğ", "g", regex=False).str.replace("ü", "u", regex=False)
                .str.replace("ö", "o", regex=False).str.replace("ç", "c", regex=False)
            )
            explicit = (~_isna) & (_norm != "") & (_norm != "talimat yok")
        else:
            explicit = pd.Series(True, index=idx)
        if "yat_kgup_orani" in df.columns:
            _kg = (
                df["yat_kgup_orani"].astype(str)
                .str.lower()
                .str.replace("ı", "i", regex=False).str.replace("ş", "s", regex=False)
                .str.replace("ğ", "g", regex=False).str.replace("ü", "u", regex=False)
                .str.replace("ö", "o", regex=False).str.replace("ç", "c", regex=False)
            )
            kgup_hit = _kg.str.contains("kgup", na=False) | _kg.str.contains("curtail", na=False) | _kg.str.contains("yat", na=False)
        else:
            kgup_hit = pd.Series(False, index=idx)
        if "saatlik_kayip_mwh" in df.columns:
            loss_hit = pd.to_numeric(df["saatlik_kayip_mwh"], errors="coerce").fillna(0.0) > 0
        else:
            loss_hit = pd.Series(False, index=idx)
        out = (explicit | kgup_hit | loss_hit).astype(bool)
        out.index = idx
        return out
    except Exception:
        try:
            return pd.Series(True, index=df.index)
        except Exception:
            return pd.Series([], dtype=bool)


@safe_cache_data(ttl=3600, max_entries=10)
def load_curtailment_intervals(plant_name=None):
    import pandas as pd
    import os
    if not plant_name:
        try:
            from config.plant_registry import get_default_plant_id
            plant_name = get_default_plant_id()
        except Exception:
            plant_name = ""
    
    try:
        from config.data_paths import oku_ortak as _dp_ortak4
        parquet_path = str(_dp_ortak4("curtailment_intervals.parquet"))
    except Exception:
        parquet_path = os.path.join("data", "curtailment_intervals.parquet")
    try:
        from config.data_paths import oku_ortak as _dp_ortak5
        excel_path = str(_dp_ortak5("Talimat Kaynaklı Üretim Kayıpları (2).xlsx"))
    except Exception:
        excel_path = os.path.join("data", "Talimat Kaynaklı Üretim Kayıpları (2).xlsx")
    
    # 1. ÖNCELİK: ULTRA HIZLI VE DÜŞÜK RAM TÜKETİMLİ PARQUET OKUMASI (< 5ms)
    if os.path.exists(parquet_path):
        try:
            df_p = pd.read_parquet(parquet_path)
            p_clean = plant_name.lower().replace('ı', 'i').replace('ğ', 'g').replace('ü', 'u').replace('ş', 's').replace('ö', 'o').replace('ç', 'c')
            
            target_sheet = None
            all_sheets = df_p['sheet_name'].unique()
            for s in all_sheets:
                s_low = str(s).lower().replace('ı', 'i').replace('ğ', 'g').replace('ü', 'u').replace('ş', 's').replace('ö', 'o').replace('ç', 'c')
                if p_clean and (s_low in p_clean or p_clean in s_low):
                    target_sheet = s
                    break
            if not target_sheet:
                return []
                
            sub_df = df_p[df_p['sheet_name'] == target_sheet]
            if 'talimat_turu' in sub_df.columns:
                sub_df = sub_df[is_active_curtailment_row_mask(sub_df).values]
            return list(zip(pd.to_datetime(sub_df['start_dt']), pd.to_datetime(sub_df['end_dt'])))
        except Exception as e:
            print(f"Parquet curtailment read error, fallback to excel: {e}")

    # 2. YEDEK: PARQUET YOKSA EXCEL'DEN OKUMA
    if not os.path.exists(excel_path):
        return []
    try:
        xl = pd.ExcelFile(excel_path)
        sheet_target = None
        p_clean = plant_name.lower()
        for s in xl.sheet_names:
            s_low = s.lower().replace('ı', 'i').replace('ğ', 'g').replace('ü', 'u').replace('ş', 's').replace('ö', 'o').replace('ç', 'c')
            p_check = p_clean.replace('ı', 'i').replace('ğ', 'g').replace('ü', 'u').replace('ş', 's').replace('ö', 'o').replace('ç', 'c')
            if p_check and (s_low in p_check or p_check in s_low):
                sheet_target = s
                break
        if not sheet_target:
            return []
            
        df = pd.read_excel(excel_path, sheet_name=sheet_target)
        intervals = []
        for idx, row in df.iterrows():
            if pd.isna(row.get('Tarih')) or pd.isna(row.get('Başlangıç Saati')) or pd.isna(row.get('Bitiş Saati')):
                continue
            try:
                date_val = pd.to_datetime(row['Tarih']).date()
                start_str = str(row['Başlangıç Saati']).strip()
                if len(start_str) >= 8: start_str = start_str[-8:]
                start_time = pd.to_timedelta(start_str)
                
                end_str = str(row['Bitiş Saati']).strip()
                if '1900' in end_str or '00:00:00' == end_str[-8:]:
                    end_time = pd.to_timedelta('24:00:00')
                else:
                    if len(end_str) >= 8: end_str = end_str[-8:]
                    end_time = pd.to_timedelta(end_str)
                    
                start_dt = pd.to_datetime(date_val) + start_time
                end_dt = pd.to_datetime(date_val) + end_time
                intervals.append((start_dt, end_dt))
            except Exception as e_curt_row:
                logger.debug("Kısıntı satırı atlandı: %s", e_curt_row)
                continue
        return intervals
    except Exception as e:
        print(f"Error loading curtailment: {e}")
        return []


def load_bandirma_curtailment_intervals():
    try:
        from config.plant_registry import get_default_plant_id
        return load_curtailment_intervals(get_default_plant_id())
    except Exception:
        return load_curtailment_intervals()


def filter_curtailment_scada(df, time_col=None, plant_name=None, intervals=None):
    if df is None or df.empty:
        return df
    if intervals is None:
        intervals = load_curtailment_intervals(plant_name)
    if not intervals:
        return df
    
    if time_col is None:
        for c in df.columns:
            if pd.api.types.is_datetime64_any_dtype(df[c]):
                time_col = c
                break
        if not time_col:
            time_col = df.columns[0]
            
    t_vals = df[time_col].values
    
    # Kısıntı aralıklarını sıralayıp çakışanları birleştirerek O(N log M) searchsorted ile vektörel filtreleme
    s_list = [s.to_datetime64() for s, e in intervals]
    e_list = [e.to_datetime64() for s, e in intervals]
    order = np.argsort(s_list)
    s_sorted = np.array(s_list)[order]
    e_sorted = np.array(e_list)[order]
    
    merged_s = [s_sorted[0]]
    merged_e = [e_sorted[0]]
    for s, e in zip(s_sorted[1:], e_sorted[1:]):
        if s <= merged_e[-1]:
            if e > merged_e[-1]:
                merged_e[-1] = e
        else:
            merged_s.append(s)
            merged_e.append(e)
            
    arr_s = np.array(merged_s)
    arr_e = np.array(merged_e)
    
    idx = np.searchsorted(arr_s, t_vals, side='right') - 1
    in_interval = (idx >= 0) & (t_vals < arr_e[idx])
    return df[~in_interval]


def log_unknown_turbines(turbine_series, plant_meta, context=""):
    """Saha metadata'sında olmayan türbin kodlarını debug loguna yazar.

    DATA-001 sınıfı sızıntılara karşı kaynakta erken uyarı: çerçeve zaten
    tek-sahalı olmalı; yabancı kod görülürse sessizce yutulmaz, iz bırakır.
    Salt gözlemdir (filtrelemez, hesap değiştirmez); meta boşsa susar.
    Döndürür: bilinmeyen kod sayısı.
    """
    try:
        if not plant_meta or not isinstance(plant_meta, dict):
            return 0
        expected = {str(k).strip().upper() for k in plant_meta.keys()}
        if not expected:
            return 0
        seen = {str(t).strip().upper()
                for t in pd.Series(turbine_series).dropna().unique().tolist()}
        unknown = sorted(seen - expected)
        if unknown:
            logger.debug("Saha-dışı türbin kodu (%s): %s", context, ", ".join(unknown[:10]))
        return len(unknown)
    except Exception as e_guard:
        logger.debug("Türbin kapsam denetimi atlandı (%s): %s", context, e_guard)
        return 0


