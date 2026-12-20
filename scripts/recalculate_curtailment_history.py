# -*- coding: utf-8 -*-
"""
Geçmiş Talimat Kayıtlarını Kilitli Kayıp Motoru Kurallarıyla Standardize Etme & Yeniden Hesaplama
=================================================================================================
Kullanım:
    python scripts/recalculate_curtailment_history.py           # Varsayılan: DRY-RUN (dosyaya yazmaz!)
    python scripts/recalculate_curtailment_history.py --apply   # Yedek alarak canlı parquet'i günceller
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Dict, Tuple

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.curtailment_service import (
    SKA_LIMITS_MW,
    _backup_parquet,
    _norm_sheet_key,
    _norm_talimat_turu,
    calculate_curtailment_loss_detailed,
    clear_curtailment_caches,
    get_parquet_path,
    load_curtailment_dataframe,
    normalize_curtailment_duration_hours,
)


def _match_ska_limit(sheet_name: str, limit_mw: float) -> bool:
    """Verilen limitin santralin özel SKA sınırına (±0.5 MW) denk gelip gelmediğini döner."""
    if not np.isfinite(limit_mw) or limit_mw <= 0:
        return False
    sk = _norm_sheet_key(sheet_name)
    for k, ska_val in SKA_LIMITS_MW.items():
        if k in sk or sk in k:
            return abs(limit_mw - float(ska_val)) <= 0.5
    return False


def _safe_float(value, default: float = 0.0) -> float:
    """Sayısal değeri güvenli float'a çevirir; NaN/Inf/None/geçersizde `default` döner.

    `float(pd.to_numeric(...) or 0.0)` kalıbı NaN'ı yakalamaz (NaN truthy'dir);
    bu yardımcı açık `np.isfinite` kontrolüyle kilitli kayıp motoruna NaN
    girmesini engeller.
    """
    try:
        num = float(pd.to_numeric(value, errors="coerce"))
    except (TypeError, ValueError):
        return float(default)
    if not np.isfinite(num):
        return float(default)
    return num


def transform_curtailment_history(df_in: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[str, object]]:
    """
    Mevcut `curtailment_intervals.parquet` DataFrame'ini kilitli motor kurallarıyla dönüştürür.
    Saf fonksiyondur; disk I/O yapmaz.
    """
    df = df_in.copy()
    if df.empty:
        return df, {"total_rows": 0}

    old_total_mwh = float(pd.to_numeric(df["saatlik_kayip_mwh"], errors="coerce").fillna(0.0).sum())
    old_by_type = (
        df.groupby(df["talimat_turu"].fillna("Bilinmiyor").astype(str))["saatlik_kayip_mwh"]
        .agg(["size", "sum"])
        .to_dict("index")
    )

    stats = {
        "total_rows": int(len(df)),
        "old_total_mwh": round(old_total_mwh, 1),
        "reclassified_et_from_talimat_yok_limit": 0,
        "reclassified_et_from_talimat_yok_kgup": 0,
        "reclassified_et_from_talimat_yok_osos_proxy": 0,
        "reclassified_et_from_kgup_uy": 0,
        "reclassified_ska": 0,
        "hh59_normalized_to_1h": 0,
        "limit_exceeded_rows": 0,
    }

    new_turs = []
    new_et_lims = []
    new_sures = []
    new_kayips = []
    new_fiilis = []
    new_lim_flags = []
    new_uyaris = []

    for _, r in df.iterrows():
        sheet = str(r.get("sheet_name") or "").strip()
        tur_raw = str(r.get("talimat_turu") or "").strip()
        tur_n = _norm_talimat_turu(tur_raw)

        s_dt = pd.to_datetime(r.get("start_dt"), errors="coerce")
        e_dt = pd.to_datetime(r.get("end_dt"), errors="coerce")
        raw_sure = pd.to_numeric(r.get("talimat_suresi_saat"), errors="coerce")
        if pd.notna(s_dt) and pd.notna(e_dt) and e_dt > s_dt:
            sure = normalize_curtailment_duration_hours(s_dt.to_pydatetime(), e_dt.to_pydatetime())
            if pd.notna(raw_sure) and abs(float(raw_sure) - 59.0 / 60.0) < 0.01 and sure == 1.0:
                stats["hh59_normalized_to_1h"] += 1
        elif pd.notna(raw_sure) and float(raw_sure) > 0:
            sure = min(1.0, float(raw_sure))
        else:
            sure = 1.0

        pos = _safe_float(r.get("possible_power_mwh"), 0.0)
        kgup_raw = pd.to_numeric(r.get("kgup_mwh"), errors="coerce")
        kgup = float(kgup_raw) if pd.notna(kgup_raw) else np.nan
        yat_raw = pd.to_numeric(r.get("yat_talimati_mwh"), errors="coerce")
        yat = float(yat_raw) if pd.notna(yat_raw) else np.nan
        et_raw = pd.to_numeric(r.get("enerji_ticaret_curtailment_mwh"), errors="coerce")
        et = float(et_raw) if pd.notna(et_raw) else np.nan
        osos = _safe_float(r.get("osos_uretim_mwh"), 0.0)
        old_kay = _safe_float(r.get("saatlik_kayip_mwh"), 0.0)
        uyari = str(r.get("uyari") or "").strip()
        if uyari.lower() in ("nan", "none"):
            uyari = ""

        # 1. Kategori normalizasyonu
        new_tur = tur_raw
        new_et = et

        if "yat" in tur_n:
            new_tur = "YAT TALİMATI"
        elif "yal" in tur_n:
            new_tur = "YAL TALİMATI"
        elif "kgup" in tur_n and ("uy" in tur_n or "talimat" in tur_n):
            new_tur = "Enerji Ticaret Curtailment"
            if np.isnan(new_et) and np.isfinite(kgup):
                new_et = kgup
            if "kgüp" not in uyari.lower():
                uyari = f"[KGÜP'e Uy] {uyari}".strip()
            stats["reclassified_et_from_kgup_uy"] += 1
        elif "enerji ticaret" in tur_n:
            new_tur = "Enerji Ticaret Curtailment"
        elif tur_n in ("talimat yok", "", "nan"):
            if old_kay > 0:
                if np.isfinite(new_et):
                    new_tur = "Enerji Ticaret Curtailment"
                    stats["reclassified_et_from_talimat_yok_limit"] += 1
                elif np.isfinite(kgup) and kgup >= 0:
                    new_tur = "Enerji Ticaret Curtailment"
                    new_et = kgup
                    if "kgüp" not in uyari.lower():
                        uyari = f"[KGÜP'e Uy] {uyari}".strip()
                    stats["reclassified_et_from_talimat_yok_kgup"] += 1
                else:
                    # Alt Grup 3B: Hem KGÜP hem Limit boş -> Set = OSOS vekil + şeffaf denetim notu
                    new_tur = "Enerji Ticaret Curtailment"
                    new_et = osos
                    tag = "[Eski Excel: KGÜP boştu, Set=OSOS kabul edildi]"
                    if tag not in uyari:
                        uyari = f"{tag} {uyari}".strip()
                    stats["reclassified_et_from_talimat_yok_osos_proxy"] += 1

        # 2. SKA Tavanı eşleşmesi (Saros 138, Pelit 74.3, Harmanlık 50, Koru 50)
        if new_tur == "Enerji Ticaret Curtailment" and np.isfinite(new_et) and _match_ska_limit(sheet, new_et):
            new_tur = "Sistem Kullanım Anlaşması (SKA) Kısıntısı"
            stats["reclassified_ska"] += 1

        # 3. Kilitli Kayıp Hesabı
        tmw = (float(yat) if np.isfinite(yat) else 0.0) if new_tur == "YAT TALİMATI" else (float(new_et) if np.isfinite(new_et) else 0.0)
        det = calculate_curtailment_loss_detailed(
            talimat_turu=new_tur,
            possible_mwh=pos,
            kgup_mwh=float(kgup) if np.isfinite(kgup) else 0.0,
            talimat_mw=tmw,
            osos_mwh=osos,
            sure_saat=sure,
        )
        if det["limit_asildi"]:
            stats["limit_exceeded_rows"] += 1

        new_turs.append(new_tur)
        new_et_lims.append(new_et if np.isfinite(new_et) else np.nan)
        new_sures.append(round(sure, 4))
        new_kayips.append(float(det["talimat_kayip_mwh"]))
        new_fiilis.append(float(det["fiili_kayip_mwh"]))
        new_lim_flags.append(bool(det["limit_asildi"]))
        new_uyaris.append(uyari if uyari else np.nan)

    df["talimat_turu"] = new_turs
    df["enerji_ticaret_curtailment_mwh"] = new_et_lims
    df["talimat_suresi_saat"] = new_sures
    df["saatlik_kayip_mwh"] = new_kayips
    df["fiili_kayip_mwh"] = new_fiilis
    df["limit_asildi"] = new_lim_flags
    df["uyari"] = new_uyaris

    new_total_mwh = float(pd.to_numeric(df["saatlik_kayip_mwh"], errors="coerce").fillna(0.0).sum())
    new_fiili_mwh = float(pd.to_numeric(df["fiili_kayip_mwh"], errors="coerce").fillna(0.0).sum())
    stats["new_total_mwh"] = round(new_total_mwh, 1)
    stats["new_fiili_mwh"] = round(new_fiili_mwh, 1)
    stats["delta_mwh"] = round(new_total_mwh - old_total_mwh, 1)
    stats["old_by_type"] = old_by_type
    stats["new_by_type"] = (
        df.groupby(df["talimat_turu"].fillna("Bilinmiyor").astype(str))["saatlik_kayip_mwh"]
        .agg(["size", "sum"])
        .to_dict("index")
    )
    return df, stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Geçmiş talimat kayıtlarını kilitli kurallarla yeniden hesapla.")
    parser.add_argument("--apply", action="store_true", help="Değişiklikleri yedek alarak canlı parquet'e uygula.")
    args = parser.parse_args()

    p_path = get_parquet_path()
    df_orig = load_curtailment_dataframe()
    if df_orig.empty:
        print("Parquet boş veya bulunamadı:", p_path)
        return 1

    df_new, stats = transform_curtailment_history(df_orig)
    print("============================================================")
    print(f"MOD: {'UYGULAMA (--apply)' if args.apply else 'DRY-RUN (Salt Okunur Önizleme)'}")
    print(f"Dosya: {p_path} ({stats['total_rows']:,} satır)")
    print("------------------------------------------------------------")
    print(f"Eski Toplam Brüt Kayıp : {stats['old_total_mwh']:,.1f} MWh")
    print(f"Yeni Toplam Brüt Kayıp : {stats['new_total_mwh']:,.1f} MWh (Fark: {stats['delta_mwh']:+,.1f} MWh)")
    print(f"Yeni Fiili Kayıp (OSOS): {stats['new_fiili_mwh']:,.1f} MWh")
    print("------------------------------------------------------------")
    print("Dönüşüm Sayaçları:")
    print(f"  - Talimat Yok (Limit dolu) -> Enerji Ticaret : {stats['reclassified_et_from_talimat_yok_limit']:,}")
    print(f"  - Talimat Yok (KGÜP dolu)  -> Enerji Ticaret : {stats['reclassified_et_from_talimat_yok_kgup']:,}")
    print(f"  - Talimat Yok (OSOS vekil) -> Enerji Ticaret : {stats['reclassified_et_from_talimat_yok_osos_proxy']:,}")
    print(f"  - KGÜP'e Uy Talimatı       -> Enerji Ticaret : {stats['reclassified_et_from_kgup_uy']:,}")
    print(f"  - SKA Limit Eşleşmesi      -> SKA Kısıntısı  : {stats['reclassified_ska']:,}")
    print(f"  - HH:00->HH:59 (59 dk)     -> 1.00 saat      : {stats['hh59_normalized_to_1h']:,}")
    print(f"  - Limit Aşıldı Bayrağı (OSOS > Hedef)        : {stats['limit_exceeded_rows']:,}")
    print("------------------------------------------------------------")
    print("Yeni Kategori Dağılımı:")
    for k, v in sorted(stats["new_by_type"].items(), key=lambda kv: -kv[1]["sum"]):
        print(f"  {k:<45} | {int(v['size']):>5} satır | {float(v['sum']):>10,.1f} MWh")
    print("============================================================")

    if args.apply:
        _backup_parquet(p_path)
        from infrastructure.parquet_store import save_parquet_atomic

        save_parquet_atomic(df_new, p_path)
        clear_curtailment_caches()
        print("✅ Canlı parquet yedeklenerek güncellendi.")
    else:
        print("ℹ️ Dry-run tamamlandı; canlı dosyaya dokunulmadı. Uygulamak için `--apply` ile çalıştırın.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
