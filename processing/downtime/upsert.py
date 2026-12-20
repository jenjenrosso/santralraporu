"""
Kapsamlı (Scoped) Event Parquet Upsert Modülü (Faz 5).
Kıyıköy / Balabanlı gibi karma filolu sahalarda bir üreticinin verisi yüklenirken
diğer üreticilerin verilerini bit düzeyinde korur, aynı dosya iki kez yüklenirse
çift kayıt üretmez (idempotent) ve yazmadan önce mevcut yedekleme mekanizmasıyla yedek alır.
"""

import datetime
import logging
import os
import shutil
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from config.data_paths import backups_dir as _dp_yedek
from config.data_paths import event_path as _dp_event_yeni
from config.data_paths import oku_event as _dp_event_oku
from infrastructure.parquet_store import save_parquet_atomic
from loaders.event_processor import normalize_turbine_code
from loaders.metadata_loader import load_turbine_metadata

logger = logging.getLogger(__name__)


def _get_oem_turbines(
    plant_name: str,
    oem: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> List[str]:
    meta = metadata if metadata is not None else load_turbine_metadata()
    plant_meta = meta.get(plant_name, {}) if isinstance(meta, dict) else {}
    oem_low = str(oem or "").strip().lower()
    return sorted(
        {
            normalize_turbine_code(t_code)
            for t_code, info in plant_meta.items()
            if isinstance(info, dict) and str(info.get("manufacturer", "")).strip().lower() == oem_low
        }
    )


def _compute_overlap_mask(
    df_old: pd.DataFrame,
    scoped_turbines: List[str],
    time_min: pd.Timestamp,
    time_max: pd.Timestamp,
) -> pd.Series:
    if df_old is None or df_old.empty:
        return pd.Series(False, index=df_old.index if df_old is not None else [])

    if pd.isna(time_min) or pd.isna(time_max):
        # Sessiz "hiçbir eski kayıt silinmedi" yerine görünür uyarı: kapsam zamanı
        # çözülemediğinde mevcut kayıtlar korunur, kapsam temizliği yapılmaz.
        logger.warning(
            "Kapsam zamanı geçersiz (time_min=%s, time_max=%s); mevcut kayıtlar korunuyor, "
            "kapsam temizliği atlandı (silme yapılmadı).",
            time_min,
            time_max,
        )
        return pd.Series(False, index=df_old.index)

    t_col = df_old["Turbine"].apply(normalize_turbine_code)
    t_from = pd.to_datetime(df_old["Time from"], errors="coerce")
    t_to = pd.to_datetime(df_old["Time to"], errors="coerce")

    in_scope = t_col.isin(scoped_turbines)
    # Normal: iki ucu da aralık içinde.
    normal = in_scope & (t_from >= time_min) & (t_to <= time_max)
    # Zombi NaT temizliği: tek ucu NaT olan satırlardan geçerli ucu aralığa
    # düşenler de kapsama girer (iki ucu birden NaT olanlara dokunulmaz).
    zombie_from = in_scope & t_from.isna() & t_to.notna() & (t_to >= time_min) & (t_to <= time_max)
    zombie_to = in_scope & t_to.isna() & t_from.notna() & (t_from >= time_min) & (t_from <= time_max)
    return normal | zombie_from | zombie_to


def _format_hhmmss(t_from: pd.Timestamp, t_to: pd.Timestamp) -> str:
    if pd.isna(t_from) or pd.isna(t_to):
        return ""
    secs = max(0, int((t_to - t_from).total_seconds()))
    return f"{secs // 3600:02d}:{(secs % 3600) // 60:02d}:{secs % 60:02d}"


def _filter_already_stitched_boundary_rows(
    df_retained: pd.DataFrame,
    df_ins: pd.DataFrame,
    tol_sec: float = 60.0,
) -> pd.DataFrame:
    """
    Karar 1 (Tekrar Yuklemede Cift Sayim Korumasi):
    Onceki birlestirmeyle DB'de tam blok olarak duran (t_from_old < t_from_new) bir olay,
    sonradan sadece sonraki ay tekrar yuklendiginde gelen open_at_start=True (ay basi)
    kaydiyla cift sayilmasin diye yeni sinir parcasini eler (tam olayi korur).
    """
    if df_retained is None or df_retained.empty or df_ins is None or df_ins.empty:
        return df_ins
    if "open_at_start" not in df_ins.columns and "open_at_end" not in df_ins.columns:
        return df_ins

    ret_t = df_retained["Turbine"].apply(normalize_turbine_code)
    ret_s = pd.to_datetime(df_retained["Time from"], errors="coerce")
    ret_e = pd.to_datetime(df_retained["Time to"], errors="coerce")

    keep_mask = []
    for rec in df_ins.to_dict(orient="records"):
        t_norm = normalize_turbine_code(rec.get("Turbine", ""))
        s_new = pd.to_datetime(rec.get("Time from"), errors="coerce")
        e_new = pd.to_datetime(rec.get("Time to"), errors="coerce")
        v_start = rec.get("open_at_start", False)
        v_end = rec.get("open_at_end", False)
        is_start_open = bool(v_start) if not pd.isna(v_start) else False
        is_end_open = bool(v_end) if not pd.isna(v_end) else False

        drop_row = False
        tol = pd.Timedelta(seconds=tol_sec)
        if is_start_open and is_end_open and pd.notna(s_new) and pd.notna(e_new):
            # Tam-dönem orta ay köprüsü (örn. Mayıs+Haziran+Temmuz birleşmişken yalnızca
            # Haziran tekrar yüklenir): kapsayıcı kayıt zaten varsa yeni köprü satırı elenir.
            dup_mid = (
                (ret_t == t_norm)
                & (ret_s <= (s_new + tol))
                & (ret_e >= (e_new - tol))
            )
            if bool(dup_mid.any()):
                drop_row = True
        elif is_start_open and pd.notna(s_new) and pd.notna(e_new):
            dup_s = (
                (ret_t == t_norm)
                & (ret_s < s_new)
                & (ret_e >= (e_new - pd.Timedelta(seconds=tol_sec)))
                & (ret_e <= (e_new + pd.Timedelta(seconds=tol_sec)))
            )
            if bool(dup_s.any()):
                drop_row = True
        elif is_end_open and pd.notna(s_new) and pd.notna(e_new):
            dup_e = (
                (ret_t == t_norm)
                & (ret_s >= (s_new - pd.Timedelta(seconds=tol_sec)))
                & (ret_s <= (s_new + pd.Timedelta(seconds=tol_sec)))
                & (ret_e > e_new)
            )
            if bool(dup_e.any()):
                drop_row = True
        keep_mask.append(not drop_row)

    return df_ins.loc[keep_mask].reset_index(drop=True)


def _stitch_cross_month_events(df: pd.DataFrame, max_gap_seconds: float = 60.0) -> pd.DataFrame:
    """
    Karar 2 & 4 (Sinir Birlestirme + Kok Neden Mirasi + <=60 sn Tolerans):
    Ayni turbinde open_at_end=True bitisi ile open_at_start=True baslangici <= 60 sn icinde
    uc uca geliyorsa tek kesintisiz olaya birlestirir; Event/Category/Event text onceki
    gercek kok nedenden (open_at_end) miras alinir.
    """
    if df is None or df.empty:
        return df
    if "open_at_start" not in df.columns or "open_at_end" not in df.columns:
        return df

    work = df.copy()
    work["_s"] = pd.to_datetime(work["Time from"], errors="coerce")
    work["_e"] = pd.to_datetime(work["Time to"], errors="coerce")
    work = work.sort_values(["Turbine", "_s", "_e"], na_position="last").reset_index(drop=True)

    cols = [c for c in work.columns if c not in ("_s", "_e")]
    records = work.to_dict(orient="records")
    stitched: List[Dict[str, Any]] = []

    for rec in records:
        if stitched:
            prev = stitched[-1]
            same_turb = normalize_turbine_code(prev.get("Turbine")) == normalize_turbine_code(rec.get("Turbine"))
            prev_end_open = bool(prev.get("open_at_end", False)) if not pd.isna(prev.get("open_at_end", False)) else False
            curr_start_open = bool(rec.get("open_at_start", False)) if not pd.isna(rec.get("open_at_start", False)) else False
            p_e = prev.get("_e")
            c_s = rec.get("_s")
            c_e = rec.get("_e")
            if same_turb and prev_end_open and curr_start_open and pd.notna(p_e) and pd.notna(c_s) and pd.notna(c_e):
                gap_sec = (c_s - p_e).total_seconds()
                if -max_gap_seconds <= gap_sec <= max_gap_seconds:
                    prev["Time to"] = rec["Time to"]
                    prev["_e"] = c_e
                    prev["Duration"] = _format_hhmmss(prev.get("_s"), c_e)
                    prev["open_at_end"] = bool(rec.get("open_at_end", False)) if not pd.isna(rec.get("open_at_end", False)) else False
                    # Kok neden (Event, Event text, Category) onceki open_at_end kaydindan korunur (Karar 2).
                    continue
        stitched.append(rec)

    out = pd.DataFrame(stitched)
    for drop_c in ("_s", "_e"):
        if drop_c in out.columns:
            out = out.drop(columns=[drop_c])
    return out[cols] if not out.empty else pd.DataFrame(columns=cols)


def preview_scoped_upsert(
    plant_name: str,
    df_new: pd.DataFrame,
    oem: str,
    metadata: Optional[Dict[str, Any]] = None,
    existing_df: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """
    Sisteme ekleme öncesi kullanıcıya gösterilecek onay özetini hesaplar; diske yazmaz.
    """
    if df_new is None or df_new.empty:
        return {
            "turbine_count": 0,
            "turbines": [],
            "time_min": None,
            "time_max": None,
            "delete_count": 0,
            "insert_count": 0,
            "preserved_count": len(existing_df) if existing_df is not None else 0,
        }

    if existing_df is None:
        oku_path = str(_dp_event_oku(plant_name))
        if os.path.exists(oku_path):
            existing_df = pd.read_parquet(oku_path)
        else:
            existing_df = pd.DataFrame()

    t_from_new = pd.to_datetime(df_new["Time from"], errors="coerce")
    t_to_new = pd.to_datetime(df_new["Time to"], errors="coerce")
    time_min = t_from_new.min()
    time_max = t_to_new.max()

    file_turbines = sorted({normalize_turbine_code(t) for t in df_new["Turbine"].dropna().tolist()})
    # Kapsam yalnızca dosyada gerçekten gelen türbinlerle sınırlanır (örn. Bandırma V90 yüklenirken V112 korunur)
    scoped_turbines = file_turbines

    overlap_mask = _compute_overlap_mask(existing_df, scoped_turbines, time_min, time_max)
    delete_count = int(overlap_mask.sum()) if len(overlap_mask) > 0 else 0
    preserved_count = int(len(existing_df) - delete_count)
    df_ret_prev = existing_df[~overlap_mask] if not existing_df.empty else existing_df
    df_new_prev = _filter_already_stitched_boundary_rows(df_ret_prev, df_new)

    return {
        "plant_name": plant_name,
        "oem": oem,
        "turbine_count": len(file_turbines),
        "turbines": file_turbines,
        "time_min": time_min,
        "time_max": time_max,
        "delete_count": delete_count,
        "insert_count": len(df_new_prev),
        "preserved_count": preserved_count,
    }


def apply_scoped_upsert(
    plant_name: str,
    df_new: pd.DataFrame,
    oem: str,
    engine_version: str,
    source_sha: str,
    metadata: Optional[Dict[str, Any]] = None,
    create_backup: bool = True,
    existing_df: Optional[pd.DataFrame] = None,
    save_to_disk: bool = True,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """
    Kapsam = (saha) x (seçilen üreticinin türbinleri) x [min(Time from)..max(Time to)].
    Bu kapsamdaki eski kayıtları siler, yeni kayıtları provenance alanlarıyla ekler;
    kapsam dışındaki diğer üretici kayıtlarını korur.
    """
    if df_new is None or df_new.empty:
        raise ValueError("Sisteme eklenecek kayıt bulunamadı (boş tablo).")

    df_ins = df_new.copy()
    df_ins["Time from"] = pd.to_datetime(df_ins["Time from"], errors="coerce")
    df_ins["Time to"] = pd.to_datetime(df_ins["Time to"], errors="coerce")
    df_ins["Turbine"] = df_ins["Turbine"].apply(normalize_turbine_code)
    for col in ("Duration", "Total"):
        if col in df_ins.columns:
            df_ins[col] = df_ins[col].astype(str).replace("NaT", "")

    # Kaynak izi (Provenance)
    df_ins["oem"] = str(oem)
    df_ins["engine_version"] = str(engine_version)
    df_ins["source_sha"] = str(source_sha)

    oku_path = str(_dp_event_oku(plant_name))
    out_path = str(_dp_event_yeni(plant_name))

    if existing_df is None:
        if os.path.exists(oku_path):
            df_old = pd.read_parquet(oku_path)
        else:
            df_old = pd.DataFrame()
    else:
        df_old = existing_df.copy()

    backup_path = ""
    if save_to_disk and create_backup and os.path.exists(oku_path):
        _dp_yedek(plant_name, mkdir=True)
        # Mikrosaniye dahil: aynı saniyedeki iki upsert birbirinin yedeğini ezmesin.
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup_path = str(_dp_yedek(plant_name) / f"event_backup_upsert_{oem.lower()}_{ts}.parquet")
        shutil.copyfile(oku_path, backup_path)

    file_turbines = sorted({t for t in df_ins["Turbine"].dropna().tolist()})
    # Kapsam yalnızca dosyada gerçekten gelen türbinlerle sınırlanır (örn. Bandırma V90 yüklenirken V112 korunur)
    scoped_turbines = file_turbines

    time_min = df_ins["Time from"].min()
    time_max = df_ins["Time to"].max()

    if not df_old.empty:
        for col in ("Duration", "Total"):
            if col in df_old.columns:
                df_old[col] = df_old[col].astype(str).replace("NaT", "")
        overlap_mask = _compute_overlap_mask(df_old, scoped_turbines, time_min, time_max)
        delete_count = int(overlap_mask.sum())
        df_retained = df_old[~overlap_mask]
        df_ins_clean = _filter_already_stitched_boundary_rows(df_retained, df_ins)
        df_merged = (
            pd.concat([df_retained, df_ins_clean], ignore_index=True)
            .drop_duplicates(subset=["Turbine", "Time from", "Time to"], keep="last")
            .sort_values(["Turbine", "Time from"])
            .reset_index(drop=True)
        )
        df_merged = _stitch_cross_month_events(df_merged, max_gap_seconds=60.0)
    else:
        delete_count = 0
        df_merged = (
            df_ins.drop_duplicates(subset=["Turbine", "Time from", "Time to"], keep="last")
            .sort_values(["Turbine", "Time from"])
            .reset_index(drop=True)
        )
        df_merged = _stitch_cross_month_events(df_merged, max_gap_seconds=60.0)

    from services.ingestion_service import _normalize_event_parquet_types
    df_merged = _normalize_event_parquet_types(df_merged)

    if save_to_disk:
        save_parquet_atomic(df_merged, out_path)

    summary = {
        "plant_name": plant_name,
        "oem": oem,
        "delete_count": delete_count,
        "insert_count": len(df_ins),
        "total_after": len(df_merged),
        "backup_path": backup_path,
        "time_min": time_min,
        "time_max": time_max,
    }
    return df_merged, summary
