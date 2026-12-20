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
    """Mapping anahtarlarını çift yönlü (WTGxx ↔ seri no / designation) takma adlarla zenginleştirir."""
    if not isinstance(mapping_dict, dict):
        return mapping_dict
    meta_all = load_turbine_metadata()
    for plant_name, site_map in mapping_dict.items():
        if not isinstance(site_map, dict):
            continue
        p_meta = meta_all.get(plant_name, {}) if isinstance(meta_all, dict) else {}

        # Çift yönlü indeksler:
        # 1) serial_number / serial_no / meta_k -> (meta_k, entry)
        # 2) kanonik WTGxx -> (meta_k, entry)  (WTGxx SSOT parquet'ten seri no sorguları için)
        serial_to_entry = {}
        wtg_to_entry = {}
        if isinstance(p_meta, dict):
            for meta_k, meta_v in p_meta.items():
                if not isinstance(meta_v, dict):
                    continue
                mk_norm = _norm_turb_alias(meta_k)
                if mk_norm:
                    serial_to_entry.setdefault(mk_norm, (meta_k, meta_v))
                for sf in ("serial_number", "serial_no"):
                    sv = meta_v.get(sf)
                    if sv and str(sv).strip().lower() not in ("nan", "none", ""):
                        sk = _norm_turb_alias(sv)
                        if sk:
                            serial_to_entry.setdefault(sk, (meta_k, meta_v))
                for field in ("designation", "turbine"):
                    av = meta_v.get(field)
                    if av and str(av).strip().lower() not in ("nan", "none", ""):
                        ak = _norm_turb_alias(av)
                        if ak:
                            wtg_to_entry.setdefault(ak, (meta_k, meta_v))
                if mk_norm:
                    wtg_to_entry.setdefault(mk_norm, (meta_k, meta_v))

        for raw_key, pc_name in list(site_map.items()):
            norm_k = _norm_turb_alias(raw_key)
            if norm_k:
                site_map.setdefault(norm_k, pc_name)
            meta_k = None
            entry = p_meta.get(raw_key) if isinstance(p_meta, dict) else None
            if entry is not None:
                meta_k = raw_key
            if entry is None and isinstance(p_meta, dict):
                entry = p_meta.get(norm_k)
                if entry is not None:
                    meta_k = norm_k
            if entry is None and norm_k in serial_to_entry:
                meta_k, entry = serial_to_entry[norm_k]
            if entry is None and norm_k in wtg_to_entry:
                meta_k, entry = wtg_to_entry[norm_k]

            if meta_k is not None:
                mk_norm = _norm_turb_alias(meta_k)
                if mk_norm:
                    site_map.setdefault(mk_norm, pc_name)
                site_map.setdefault(str(meta_k), pc_name)
            if isinstance(entry, dict):
                for field in ("designation", "turbine", "serial_number", "serial_no"):
                    alias_raw = entry.get(field)
                    if alias_raw and str(alias_raw).strip().lower() not in ("nan", "none", ""):
                        alias_k = _norm_turb_alias(alias_raw)
                        if alias_k:
                            site_map.setdefault(alias_k, pc_name)
    return mapping_dict


def resolve_turbine_meta(plant_meta, turbine_id):
    """Türbin meta verisini doğrudan anahtar, designation/WTG veya seri no takma adıyla bulur."""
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
        for field in ("designation", "turbine", "serial_number", "serial_no"):
            val = entry.get(field)
            if val and str(val).strip().lower() not in ("nan", "none", "") and _norm_turb_alias(val) == target:
                return entry
    return {}


def canonical_turbine_code(plant_meta, turbine_id) -> str:
    """Herhangi bir türbin kodunu (seri no, T01, WTG01) kanonik WTGxx koduna çevirir."""
    raw = str(turbine_id or "").strip()
    if not raw:
        return ""
    norm_raw = _norm_turb_alias(raw)
    if _WTG_RE.match(norm_raw):
        return norm_raw
    entry = resolve_turbine_meta(plant_meta, raw)
    if isinstance(entry, dict) and entry:
        for field in ("designation", "turbine"):
            val = entry.get(field)
            if val and str(val).strip().lower() not in ("nan", "none", ""):
                cand = _norm_turb_alias(val)
                if _WTG_RE.match(cand):
                    return cand
        # Anahtarın kendisi WTGxx ise onu bul
        for k, v in (plant_meta or {}).items():
            if v is entry:
                ck = _norm_turb_alias(k)
                if _WTG_RE.match(ck):
                    return ck
    return norm_raw or raw

_WTG_RE = re.compile(r'^WTG\d+$')


def _derive_wtg_pc_map(meta_all, disk_map=None):
    """turbine_metadata.json'dan {santral: {WTGxx: power_curve}} tablosunu kurar.

    Her kayıt için türbin kodu `designation` -> `turbine` -> JSON anahtarı
    sırasıyla `_norm_turb_alias` ile WTGxx'e çevrilir. Güç eğrisi adı önce
    kaydın `power_curve` alanından, yoksa disk eşlemesindeki seri-no/alias
    karşılığından alınır.
    """
    derived = {}
    if not isinstance(meta_all, dict):
        return derived
    for plant_name, p_meta in meta_all.items():
        if not isinstance(p_meta, dict):
            continue
        site = disk_map.get(plant_name) if isinstance(disk_map, dict) else {}
        norm_site = {}
        if isinstance(site, dict):
            for dk, dv in site.items():
                nk = _norm_turb_alias(dk)
                if nk and nk not in norm_site:
                    norm_site[nk] = dv
        out = {}
        for meta_k, entry in p_meta.items():
            if not isinstance(entry, dict):
                continue
            wtg = _norm_turb_alias(entry.get('designation') or entry.get('turbine') or meta_k)
            if not wtg or not _WTG_RE.match(wtg):
                continue
            pc = entry.get('power_curve')
            if not pc:
                pc = norm_site.get(wtg) or norm_site.get(_norm_turb_alias(meta_k))
            if not pc:
                for sf in ('serial_number', 'serial_no'):
                    sv = entry.get(sf)
                    if sv:
                        pc = norm_site.get(_norm_turb_alias(sv))
                        if pc:
                            break
            if pc:
                out[wtg] = str(pc)
        if out:
            derived[str(plant_name)] = out
    return derived


def _sync_pc_mapping_parquet(df_m_all, pq_mapping_path, meta_all):
    """Diskteki pc_mapping.parquet'i idempotent olarak standart WTGxx'e göç ettirir.

    - Diskte WTGxx dışı (seri numaralı) satır varsa, metadata'daki bir WTGxx
      eksikse veya eğri eşleşmesi metadata ile farklıysa tüm santraller temiz
      ['Plant', 'Turbine', 'Power_Curve'] şemasıyla yalnızca WTGxx olarak
      atomik (tmp + os.replace) yazılır.
    - Disk zaten temiz WTGxx ise dosyaya dokunulmaz.
    Dönüş: {santral: {WTGxx: PC}} hedef eşlemesi (bellek içi kullanım için).
    """
    disk_map = {}
    for plant_name, grp in df_m_all.groupby('Plant'):
        disk_map[str(plant_name)] = {
            str(t): str(pc) for t, pc in zip(grp['Turbine'].astype(str), grp['Power_Curve'].astype(str))
        }

    target_map = {}
    derived = _derive_wtg_pc_map(meta_all, disk_map)
    for plant_name, wtg_map in derived.items():
        target_map[plant_name] = dict(wtg_map)
    for plant_name, site in disk_map.items():
        if plant_name in target_map:
            continue
        wtg_only = {str(t): str(pc) for t, pc in site.items() if _WTG_RE.match(str(t).strip().upper())}
        if wtg_only:
            target_map[plant_name] = wtg_only

    dirty = False
    for _p, site in disk_map.items():
        if any(not _WTG_RE.match(str(t).strip().upper()) for t in site):
            dirty = True
            break
    if not dirty:
        for p, site in target_map.items():
            disk_site = disk_map.get(p, {})
            for t, pc in site.items():
                if t not in disk_site or str(disk_site.get(t)) != str(pc):
                    dirty = True
                    break
            if dirty:
                break
    if not dirty:
        for p, site in disk_map.items():
            if p in target_map and (set(site) - set(target_map[p])):
                dirty = True
                break

    if dirty and target_map:
        rows = [
            {"Plant": p, "Turbine": t, "Power_Curve": pc}
            for p in sorted(target_map)
            for t, pc in sorted(target_map[p].items())
        ]
        try:
            out_df = pd.DataFrame(rows, columns=['Plant', 'Turbine', 'Power_Curve'])
            tmp_path = f"{pq_mapping_path}.tmp.{os.getpid()}"
            out_df.to_parquet(tmp_path, index=False)
            os.replace(tmp_path, pq_mapping_path)
            logger.info(
                "pc_mapping.parquet WTGxx formatina goc ettirildi: %d santral, %d turbin",
                len(target_map), len(rows),
            )
        except Exception as ex_mig:
            logger.warning("pc_mapping.parquet WTGxx gocu yazilamadi: %s", ex_mig)
    return target_map


@safe_cache_data(ttl=7200, max_entries=5)
def load_power_curve_master(file=None):
    """
    Power Curve Master verilerini ve santral-türbin eşleştirmelerini yükler.
    Tek gerçeklik kaynağı (SSOT) 'power_curves.parquet' + 'pc_mapping.parquet'
    dosyalarıdır (<5 ms). Excel okuma / Excel'den parquet ezme YOKTUR.
    `file` parametresi geriye dönük uyumluluk için kabul edilir, kullanılmaz.
    pc_mapping.parquet okunurken WTGxx dışı seri-numaralı satırlar veya eksik
    WTGxx kayıtları varsa dosya atomik olarak standart WTGxx'e normalize edilir.
    """
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        from config.data_paths import oku_ortak as _dp_ortak
        pq_curves_path = str(_dp_ortak("power_curves.parquet"))
        pq_mapping_path = str(_dp_ortak("pc_mapping.parquet"))
    except Exception:
        pq_curves_path = os.path.join(base_dir, "data", "power_curves.parquet")
        pq_mapping_path = os.path.join(base_dir, "data", "pc_mapping.parquet")

    if not (os.path.exists(pq_curves_path) and os.path.exists(pq_mapping_path)):
        return {}, {}

    try:
        df_c_all = pd.read_parquet(pq_curves_path)
        df_m_all = pd.read_parquet(pq_mapping_path)

        curves_dict = {}
        for pc_name, grp in df_c_all.groupby('Power_Curve'):
            df_sub = grp[['Wind_Speed', 'Active_Power_kW']].rename(
                columns={'Wind_Speed': 'Wind Speed (m/s)', 'Active_Power_kW': 'Active Power (kW)'}
            ).sort_values('Wind Speed (m/s)').reset_index(drop=True)
            curves_dict[str(pc_name)] = df_sub

        meta_all = load_turbine_metadata()
        target_map = _sync_pc_mapping_parquet(df_m_all, pq_mapping_path, meta_all)
        mapping_dict = {p: dict(site) for p, site in target_map.items() if site}
        return _enrich_mapping_with_aliases(mapping_dict), curves_dict
    except Exception as ex:
        logger.warning("Power curve parquet okuma hatasi: %s", ex)
        return {}, {}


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
    except Exception as exc:
        # Bozuk kolon yapısı gizlenmez: tüm satırları "aktif kısıntı" (True) saymak
        # sahte YAT aralıkları üretirdi. Görünür log + yeniden fırlat; çağıran
        # (load_curtailment_intervals) istisnayı uyarı loglayıp boş liste ile döner.
        logger.warning("is_active_curtailment_row_mask hesaplanamadı (bozuk kolon yapısı): %s", exc)
        raise


@safe_cache_data(ttl=3600, max_entries=64)
def _load_curtailment_intervals_cached(plant_name: str, parquet_path: str, mtime_ns: int, size: int):
    """Parquet YAT aralıklarını (yol, mtime_ns, size) imzalı önbellekten okur."""
    import pandas as pd

    _ = (plant_name, parquet_path, mtime_ns, size)
    try:
        df_p = pd.read_parquet(parquet_path)
        p_clean = plant_name.lower().replace('ı', 'i').replace('ğ', 'g').replace('ü', 'u').replace('ş', 's').replace('ö', 'o').replace('ç', 'c')

        # TÜM eşleşen sayfalar birleştirilir: aynı santralin eski kısa adlı sayfası
        # (örn. "Saros") ile yeni kayıtların yazıldığı uzun adlı sayfası (örn.
        # "9 - Saros WPP") aynı anda bulunabilir. İlk eşleşen sayfada durmak yeni
        # talimatları atlatırdı; provenance imzası (_plant_curtailment_signature)
        # ve uyarı servisi (_plant_matches_sheet) da tüm eşleşen sayfaları kapsar.
        matched_sheets = []
        all_sheets = df_p['sheet_name'].unique()
        for s in all_sheets:
            s_low = str(s).lower().replace('ı', 'i').replace('ğ', 'g').replace('ü', 'u').replace('ş', 's').replace('ö', 'o').replace('ç', 'c')
            if p_clean and (s_low in p_clean or p_clean in s_low):
                matched_sheets.append(s)
        if not matched_sheets:
            return []

        sub_df = df_p[df_p['sheet_name'].isin(matched_sheets)]
        if 'talimat_turu' in sub_df.columns:
            sub_df = sub_df[is_active_curtailment_row_mask(sub_df).values]
        return list(zip(pd.to_datetime(sub_df['start_dt']), pd.to_datetime(sub_df['end_dt'])))
    except Exception as e:
        logger.warning("Parquet curtailment okunamadı, boş dönülüyor: %s", e)
        return []


def load_curtailment_intervals(plant_name=None):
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

    # TEK KAYNAK: yalnızca `curtailment_intervals.parquet` okunur.
    # Parquet yoksa veya okunamazsa Excel'e düşülmez; temizce [] dönülür.
    if not os.path.exists(parquet_path):
        return []
    try:
        st_p = os.stat(parquet_path)
        mtime_ns, size = int(st_p.st_mtime_ns), int(st_p.st_size)
    except OSError:
        mtime_ns, size = 0, 0
    return _load_curtailment_intervals_cached(str(plant_name or ""), parquet_path, mtime_ns, size)


# Dış çağıranlar / clear_curtailment_caches `.clear()` API'sini kullanmaya devam eder.
load_curtailment_intervals.clear = _load_curtailment_intervals_cached.clear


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
        expected = set()
        for k, entry in plant_meta.items():
            ks = str(k).strip().upper()
            if ks:
                expected.add(ks)
                nk = _norm_turb_alias(k)
                if nk:
                    expected.add(nk)
            if isinstance(entry, dict):
                for field in ("designation", "turbine"):
                    fv = entry.get(field)
                    if fv and str(fv).strip().lower() not in ("nan", "none", ""):
                        expected.add(str(fv).strip().upper())
                        nf = _norm_turb_alias(fv)
                        if nf:
                            expected.add(nf)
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


