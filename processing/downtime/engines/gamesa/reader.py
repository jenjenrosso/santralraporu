"""
Bölüm 3 Güncellemesi: Çok Sayfalı Gamesa AWS Excel Okuma, Konsolidasyon ve Dinamik Başlık Tespiti.
- 1. sayfada 11. satır (index 10) başlık, öncesi üst bilgiler silinir.
- 2, 3 ve sonraki sayfalarda başlık 10. satırda (index 9) olabilir, 11. satırdan (index 10) itibaren veri başlar.
- Report Parameters sayfası hariç tutulur.
- Device ve Power Plant kolonları sayfa bazında ffill yapılır.
- Tüm sekmelerdeki arıza logları tek bir konsolide DataFrame'de birleştirilir.
"""
import logging
import re
from typing import Any, Dict, List, Optional, Tuple
import pandas as pd

logger = logging.getLogger(__name__)

RE_CODE = re.compile(r"^(\d+)\s+(.*)")


def fix_dev(d: Any) -> str:
    """Türbin kodu normalizasyonu: T + 2 rakam -> WTG + 2 rakam."""
    d_str = str(d).strip()
    if d_str.startswith("T") and len(d_str) == 3 and d_str[1:].isdigit():
        return f"WTG{d_str[1:]}"
    return d_str


def consolidate_gamesa_raw_sheets(
    xls_file: Any,
) -> Tuple[pd.DataFrame, pd.DataFrame, Optional[str], Dict[str, Any]]:
    """
    Kullanıcının tarif ettiği Gamesa AWS sekme yapısına göre arıza kayıtlarını konsolide eder:
    - 'Report Parameters' atlanır.
    - İlk sekmede başlık satırı dinamik tespit edilir (genelde 11. satır, öncesi temizlenir).
    - 2, 3 ve sonraki sekmelerde de başlık tespit edilip aynı şemayla 11. satırdan sonraki veriler birleştirilir.
    - 'Device' ve 'Power Plant' boşlukları sayfa bazında ffill ile doldurulur.
    
    Returns:
        df_valid: WTG filtrelenmiş, tarihleri doğrulanmış ve birleştirilmiş konsolide veri
        df_raw_concat: Ham birleştirilmiş hali (tüm kolonlarla)
        subev_col: SubEvent kolon adı (varsa)
        quality_info: Rapor ve sayfa istatistikleri
    """
    xls = (
        xls_file
        if isinstance(xls_file, pd.ExcelFile) or hasattr(xls_file, "sheet_names")
        else pd.ExcelFile(xls_file)
    )

    all_sheets: List[pd.DataFrame] = []
    sheet_stats: List[Dict[str, Any]] = []
    skipped_sheets: List[str] = []
    unreadable_sheets: List[Tuple[str, str]] = []

    standard_columns: Optional[List[str]] = None

    for sheet in xls.sheet_names:
        if sheet == "Report Parameters":
            skipped_sheets.append(f"{sheet} (Bilgi sayfası - atlandı)")
            continue

        try:
            df_raw = xls.parse(sheet, header=None)

            # Dinamik başlık satırı tespiti (ilk 15 satır içinde 'Start Date' veya 'Device' veya 'Event')
            h_idx = None
            for r in range(min(15, len(df_raw))):
                vals = [str(x) for x in df_raw.iloc[r].values if pd.notna(x)]
                if any("Start Date" in v for v in vals) or (any("Device" in v for v in vals) and any("Event" in v for v in vals)):
                    h_idx = r
                    break

            if h_idx is not None:
                # Başlık satırını al
                raw_cols = df_raw.iloc[h_idx].values
                clean_cols = [str(c).strip() if pd.notna(c) else f"Col_{i}" for i, c in enumerate(raw_cols)]

                # Veri satırları: Başlıktan hemen sonraki satırdan itibaren (11. satır ve sonrası)
                df_data = df_raw.iloc[h_idx + 1 :].copy()
                df_data.columns = clean_cols

                # İsimsiz gereksiz kolonları filtrele
                valid_cols = [
                    c for c in df_data.columns
                    if not str(c).startswith("Col_") and not str(c).startswith("Unnamed")
                ]
                df_data = df_data[valid_cols]

                # Device ve Power Plant ffill (sayfa bazında)
                for col_name in df_data.columns:
                    col_lower = col_name.lower()
                    if "device" in col_lower or "power plant" in col_lower:
                        df_data[col_name] = df_data[col_name].ffill()

                if standard_columns is None:
                    standard_columns = valid_cols

                sheet_stats.append({
                    "Sayfa": sheet,
                    "Baslik_Satiri": h_idx + 1,
                    "Satir_Sayisi": len(df_data)
                })
                all_sheets.append(df_data)
            else:
                skipped_sheets.append(f"{sheet} (Başlık bulunamadı)")
        except Exception as e:
            logger.warning(f"Sekme {sheet} okunamadı: {e}")
            # Okunamayan sekme başlık-yok sayfalarına değil kendi listesine yazılır;
            # audit.py 'Okunamayan Sayfalar' uyarı dalı bu listeden beslenir.
            unreadable_sheets.append((str(sheet), str(e)))

    quality_info: Dict[str, Any] = {
        "sheet_stats": sheet_stats,
        "skipped_sheets": skipped_sheets,
        "unreadable_sheets": unreadable_sheets,
        "missing_required_columns": [],
        "unparsed_date_count": 0,
        "unparsed_date_samples": [],
        "filtered_out_devices": {},
        "inverted_time_count": 0,
        "inverted_time_samples": [],
        "subev_col": None,
        "total_consolidated_rows": 0,
    }

    if not all_sheets:
        return pd.DataFrame(), pd.DataFrame(), None, quality_info

    df_all = pd.concat(all_sheets, ignore_index=True)
    df_raw_concat = df_all.copy()
    quality_info["total_consolidated_rows"] = len(df_all)

    # Kolon isimlerini eşleştirme
    dev_col = next((c for c in df_all.columns if "device" in c.lower()), "Device")
    start_col = next((c for c in df_all.columns if "start date" in c.lower() or "start" in c.lower()), "Start Date")
    end_col = next((c for c in df_all.columns if "end date" in c.lower() or "end" in c.lower()), "End Date")
    ev_col = next((c for c in df_all.columns if c.lower() == "event" or "event" in c.lower()), "Event")
    cat_col = next((c for c in df_all.columns if "category" in c.lower()), "Category")

    required = [dev_col, start_col, end_col, ev_col, cat_col]
    missing = [c for c in required if c not in df_all.columns]
    quality_info["missing_required_columns"] = missing

    df_all["Turbine"] = df_all[dev_col].apply(fix_dev) if dev_col in df_all.columns else ""
    df_all["Time from"] = pd.to_datetime(df_all[start_col], dayfirst=True, errors="coerce") if start_col in df_all.columns else pd.NaT
    df_all["Time to"] = pd.to_datetime(df_all[end_col], dayfirst=True, errors="coerce") if end_col in df_all.columns else pd.NaT

    # Ters zaman kontrolü (End Date < Start Date): sessizce yutulmaz; audit.py
    # 'Bitiş < Başlangıç Zamanlı Satırlar' uyarı dalı bu sayaç ve örneklerden beslenir.
    inv_mask = (
        df_all["Time from"].notna()
        & df_all["Time to"].notna()
        & (df_all["Time to"] < df_all["Time from"])
    )
    quality_info["inverted_time_count"] = int(inv_mask.sum())
    if quality_info["inverted_time_count"] > 0:
        quality_info["inverted_time_samples"] = [
            f"{row['Turbine']}: {row['Time from']} -> {row['Time to']}"
            for _, row in df_all.loc[inv_mask, ["Turbine", "Time from", "Time to"]].head(3).iterrows()
        ]

    na_mask = df_all["Time from"].isna() | df_all["Time to"].isna()
    quality_info["unparsed_date_count"] = int(na_mask.sum())
    df_all = df_all.dropna(subset=["Time from", "Time to"])

    wtg_mask = df_all["Turbine"].str.startswith("WTG")
    non_wtg = df_all[~wtg_mask]
    if not non_wtg.empty:
        quality_info["filtered_out_devices"] = non_wtg["Turbine"].value_counts().to_dict()

    df_all = df_all[wtg_mask].copy()

    subev_col = next((c for c in df_all.columns if "subevent" in str(c).lower()), None)
    quality_info["subev_col"] = subev_col

    return df_all, df_raw_concat, subev_col, quality_info
