#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
YAT (Yük Atma Talimatı) / Kısıntı Kayıpları Excel -> Parquet dönüştürücü.

NEDEN BU VAR?
-------------
`data/ortak/Talimat Kaynaklı Üretim Kayıpları (2).xlsx` dosyası, TEİAŞ YAT ve
enerji ticareti kısıntılarının saatlik kayıplarını içerir. Mevcut
`curtailment_intervals.parquet` dosyası bu Excel'den YALNIZCA zaman aralıklarını
(sheet_name, start_dt, end_dt) alır; **kayıp değerleri (SAATLIK KAYIP, KGÜP,
YAT TALİMATI, YAL TALİMATI, OSOS ÜRETİM, Possible Power) düşer**.

Bu dönüştürücü:
  1. Excel'in TÜM sayfalarını (Konsolide + her santral sayfası) okur.
  2. Kayıp değerlerini de içeren zengin bir parquet üretir.
  3. `curtailment_intervals.parquet` formatı geriye dönük uyumlu kalır
     (sheet_name / start_dt / end_dt kolonları korunur) -> `load_curtailment_intervals`
     hot-path'i bozulmaz.

KULLANIM:
    python scripts/build_yat_parquet.py              # Excel -> Parquet (yedek alır)
    python scripts/build_yat_parquet.py --dry-run    # sadece önizleme
"""
from __future__ import annotations

import argparse
import datetime
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.data_paths import oku_ortak, yazima_hazirla  # noqa: E402 (betik + import uyumluluğu)

EXCEL_AD = "Talimat Kaynaklı Üretim Kayıpları (2).xlsx"
PARQUET_AD = "curtailment_intervals.parquet"

# --- Excel kolon adı -> kanonik parquet kolon adı --------------------------
# Anahtarlar NORMALIZE EDILMIS haldedir (asagidaki _norm). Boylece Excel'deki
# "SAATLİK KAYIP" (Turkce noktali I, U+0130) ile kod içindeki "SAATLIK KAYIP"
# farki ortaya cikmasin.
COL_MAP = {
    "tarih": "tarih",
    "baslangic saati": "baslangic_saat",
    "bitis saati": "bitis_saat",
    "possible power": "possible_power_mwh",
    "kgup": "kgup_mwh",
    "yat talimati": "yat_talimati_mwh",
    "enerji ticaret curtailment": "enerji_ticaret_curtailment_mwh",
    "yal talimati": "yal_talimati_mwh",
    "osos uretim": "osos_uretim_mwh",
    "talimat suresi": "talimat_suresi_saat",
    "saatlik kayip": "saatlik_kayip_mwh",
    "yat/kgup": "yat_kgup_orani",
    "uyari": "uyari",
    "talimat turu": "talimat_turu",
    "saha": "saha",
}

# Konsolide sayfasinda 'Talimat Türü' yok; bitişik kolonlardan türetilir.
KONSOLIDE_TUR_DERLEME = {
    "yat talimati": "YAT TALİMATI",
    "yal talimati": "YAL TALİMATI",
    "enerji ticaret curtailment": "Enerji Ticaret Curtailment",
}

# Sayfa adı -> santral adı.
# DIKKAT: "Konsolide" sayfası, santral sayfalarinin birlestirilmis halidir; ikisini
# birlikte kullanmak SATIR SAYISINI IKI KATINA cikarir (cift sayim). Bu yuzden
# yalnizca santral sayfalari kullanilir. "Konsolide" sayfasinda ayrica "Uyari"
# kolonu bulunmaz.
RAPOR_SAYFALARI = {"Dashboard", "Üretim Kayıpları Rapor Sayfası", "Konsolide"}


def _norm(baslik):
    """Excel basligini Turkce-duyarli normalize eder (buyuk/kucuk harf + bosluk)."""
    if baslik is None:
        return ""
    s = str(baslik).strip()
    for a, b in (("İ", "I"), ("ı", "i"), ("Ş", "S"), ("ş", "s"), ("Ğ", "G"),
                 ("ğ", "g"), ("Ü", "U"), ("ü", "u"), ("Ö", "O"), ("ö", "o"),
                 ("Ç", "C"), ("ç", "c"), (" ", " ")):
        s = s.replace(a, b)
    return " ".join(s.split()).lower()


def _sayfa_turu(df):
    """Satır bazında talimat türünü belirler (hangi talimat sütunu doluysa o)."""
    import pandas as pd

    tur = pd.Series("", index=df.index, dtype="object")
    baslik_map = {_norm(k): k for k in df.columns}
    for norm_ad, etiket in KONSOLIDE_TUR_DERLEME.items():
        gercek = baslik_map.get(norm_ad)
        if gercek is None:
            continue
        dolu = pd.to_numeric(df[gercek], errors="coerce").fillna(0) > 0
        tur = tur.mask((tur == "") & dolu, etiket)
    return tur.mask(tur == "", "Talimat Yok")


def _sayi(seri):
    import pandas as pd

    return pd.to_numeric(seri, errors="coerce")


def _saat_parca(seri, tarih_serisi, is_end=False):
    """'Bitiş Saati' 1900-01-01 gibi gelirse saat parçası korunur; yalnızca
    parça tam gece yarısı ("00:00:00") ve bitiş kolonuysa 24:00 kabul edilir
    (Excel kayması). Örn. '1900-01-03 13:00:00' -> 13:00 (ASLA 24:00 değil!)."""
    import pandas as pd

    ham = seri.astype(str).str.strip()
    # Önce 1900-kaymalı hücrelerden saat parçasını (HH:MM:SS) çıkar.
    mask_1900 = ham.str.startswith("1900")
    ham = ham.where(~mask_1900, ham.str[-8:])
    # YALNIZCA tam gece yarısı bitişi 24:00 olur.
    if is_end:
        ham = ham.where(ham != "00:00:00", "24:00:00")
    gun = pd.to_datetime(tarih_serisi, errors="coerce").dt.normalize()
    saat = pd.to_timedelta(ham.where(ham.str.len() >= 8, ham.str[-8:]), errors="coerce")
    return gun + saat


def excel_parquet_uret(excel_path: Path, dry_run: bool = False, preserve_web_entries: bool = True):
    import numpy as np
    import pandas as pd

    if not excel_path.exists():
        raise FileNotFoundError(f"Excel bulunamadı: {excel_path}")

    xl = pd.ExcelFile(excel_path)
    parcalar = []

    for sayfa in xl.sheet_names:
        if sayfa in RAPOR_SAYFALARI:
            continue
        try:
            df = pd.read_excel(xl, sheet_name=sayfa)
        except Exception as exc:
            print(f"  [!] Sayfa atlandı ({sayfa}): {exc}")
            continue
        if df is None or df.empty:
            continue

        # Basliklari normalize ederek eslestir (Turkce noktali I vb. sorunlari olmaz)
        baslik_map = {_norm(k): k for k in df.columns}
        norm_map = {_norm(k): v for k, v in COL_MAP.items()}

        def _kolon(norm_ad):
            gercek = baslik_map.get(norm_ad)
            return gercek if gercek is not None else None

        # Saha kolonu varsa konsolide; yoksa sayfa adı santral adıdır.
        _saha_kol = _kolon("saha")
        if _saha_kol:
            saha = df[_saha_kol].astype(str).str.strip()
        else:
            saha = pd.Series(sayfa, index=df.index, dtype="object")

        _tarih_kol = _kolon("tarih")
        tarih = pd.to_datetime(df[_tarih_kol], errors="coerce") if _tarih_kol else pd.NaT
        start_dt = _saat_parca(df.get(_kolon("baslangic saati"), pd.Series(index=df.index, dtype="object")), tarih)
        end_dt = _saat_parca(df.get(_kolon("bitis saati"), pd.Series(index=df.index, dtype="object")), tarih, is_end=True)
        # Gerçek gece yarısı geçişleri (örn. 23:00 -> 00:00 / 00:30): bitişe +1 gün.
        _gece = end_dt.notna() & start_dt.notna() & (end_dt <= start_dt)
        end_dt = end_dt.where(~_gece, end_dt + pd.Timedelta(days=1))

        kayit = pd.DataFrame({
            "sheet_name": saha,
            "start_dt": start_dt,
            "end_dt": end_dt,
        })
        for norm_ad, hedef in norm_map.items():
            if norm_ad == "saha":
                continue
            gercek = _kolon(norm_ad)
            if gercek is None:
                continue
            if hedef in ("talimat_turu", "yat_kgup_orani", "uyari"):
                kayit[hedef] = df[gercek]
            else:
                kayit[hedef] = _sayi(df[gercek])

        # Talimat turu: acik kolon yoksa hangi talimat sutunu doluysa o
        if "talimat_turu" not in kayit.columns or kayit["talimat_turu"].isna().all():
            kayit["talimat_turu"] = _sayfa_turu(df)
        else:
            kayit["talimat_turu"] = kayit["talimat_turu"].fillna(_sayfa_turu(df))
            kayit.loc[kayit["talimat_turu"].astype(str).str.strip() == "", "talimat_turu"] = _sayfa_turu(df)

        # Geçersiz satırları at (tarih/saat yoksa)
        gecerli = kayit["start_dt"].notna() & kayit["end_dt"].notna()
        kayit = kayit[gecerli].copy()

        # Talimat süresi (saat) yoksa zaman aralığından türet
        if "talimat_suresi_saat" not in kayit.columns:
            kayit["talimat_suresi_saat"] = np.nan
        hesap = kayit["talimat_suresi_saat"].isna()
        kayit.loc[hesap, "talimat_suresi_saat"] = (
            (kayit.loc[hesap, "end_dt"] - kayit.loc[hesap, "start_dt"]).dt.total_seconds() / 3600.0
        )

        parcalar.append(kayit)
        print(f"  [+] {sayfa:<16} -> {len(kayit):>5} satır")

    if not parcalar:
        raise RuntimeError("Excel'ten okunabilir satır bulunamadı.")

    tum = pd.concat(parcalar, ignore_index=True)
    tum = tum.sort_values(["sheet_name", "start_dt"]).reset_index(drop=True)
    tum["kaynak"] = "excel"

    print(f"\n  TOPLAM: {len(tum)} satır | {tum['sheet_name'].nunique()} santral | "
          f"{tum['start_dt'].min()} -> {tum['end_dt'].max()}")
    print(f"  Kolonlar: {list(tum.columns)}")

    if dry_run:
        return tum, None

    hedef = yazima_hazirla(oku_ortak(PARQUET_AD))
    if hedef.exists():
        yedek = hedef.with_name(hedef.stem + "_backup_" +
                                datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + ".parquet")
        shutil.copy2(hedef, yedek)
        print(f"  [i] Yedek alındı: {yedek.name}")

    # Web kalkanı: mevcut parquet'teki web_form / web_form_edit satırları korunur.
    # Excel yenilemesi bu kayıtları EZEMEZ; çakışan eski Excel satırları çıkarılır.
    if preserve_web_entries and hedef.exists():
        try:
            mevcut = pd.read_parquet(hedef)
            if "kaynak" in mevcut.columns and not mevcut.empty:
                web = mevcut[mevcut["kaynak"].astype(str).str.startswith("web_form")].copy()
                if not web.empty:
                    web["start_dt"] = pd.to_datetime(web["start_dt"], errors="coerce")
                    web = web.dropna(subset=["start_dt"])
                    tum["start_dt"] = pd.to_datetime(tum["start_dt"], errors="coerce")
                    web_anahtar = set(
                        zip(web["sheet_name"].astype(str).str.strip(),
                            web["start_dt"].astype(str))
                    )
                    tum_anahtar = (
                        tum["sheet_name"].astype(str).str.strip() + "|" +
                        tum["start_dt"].astype(str)
                    )
                    cakisan = tum_anahtar.isin({f"{s}|{t}" for s, t in web_anahtar}).sum()
                    tum = tum[~tum_anahtar.isin({f"{s}|{t}" for s, t in web_anahtar})]
                    web = web.reindex(columns=tum.columns)
                    tum = pd.concat([tum, web], ignore_index=True)
                    tum = tum.sort_values(["sheet_name", "start_dt"]).reset_index(drop=True)
                    print(f"  [web-koruma] {len(web)} web kaydı korundu, {cakisan} çakışan Excel satırı çıkarıldı.")
        except Exception as exc:
            print(f"  [!] Web koruma atlandı (Excel çıktısı aynen yazılır): {exc}")

    from infrastructure.parquet_store import save_parquet_atomic
    save_parquet_atomic(tum, str(hedef))
    print(f"  [OK] Yazildi: {hedef} ({hedef.stat().st_size / 1024:.1f} KB)")
    return tum, hedef


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="YAT Talimat Kayıpları Excel -> Parquet")
    ap.add_argument("--excel", default=None, help="Excel yolu (varsayılan: data/ortak)")
    ap.add_argument("--dry-run", action="store_true", help="Sadece önizleme, yazma")
    args = ap.parse_args()

    if args.excel:
        excel_yol = Path(args.excel)
    else:
        excel_yol = Path(oku_ortak(EXCEL_AD))

    print(f"Excel: {excel_yol}")
    excel_parquet_uret(excel_yol, dry_run=args.dry_run)
