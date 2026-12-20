"""
Bölüm 10: Excel, UTF-8-BOM CSV ve Snappy Parquet Dışa Aktarım Modülü.
Kullanıcı Talebi: İndirilen Excel raporunda yalnızca 9 standart sütun ve tek sayfa yer alır:
[Turbine, Category, Event, Event text, Time from, Time to, Duration, Lost kWh, Açıklama]
Başka ek sayfa üretilmez.
"""
import io
import logging
from typing import Any, Dict
import numpy as np
import pandas as pd
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from processing.downtime.base import CANONICAL_COLUMNS as CORE_COLUMNS

logger = logging.getLogger(__name__)

TARGET_EXCEL_COLUMNS = [
    "Turbine",
    "Category",
    "Event",
    "Event text",
    "Time from",
    "Time to",
    "Duration",
    "Lost kWh",
    "Açıklama",
]


def _style_single_sheet_workbook(wb: openpyxl.Workbook) -> None:
    """Tek çalışma sayfasına kurumsal başlık (#1F4E79), auto-filter ve otomatik genişlik uygular."""
    navy_header = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")

    ws = wb.active
    if ws is None:
        return

    if ws.views.sheetView:
        ws.views.sheetView[0].showGridLines = True

    # Başlık satırı biçimlendirme
    for col_idx in range(1, ws.max_column + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = navy_header
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # Otomatik Filtre (AutoFilter) ekle
    if ws.max_row >= 1 and ws.max_column >= 1:
        ws.auto_filter.ref = ws.dimensions

    # Kolon genişliği ve Duration metin formatı garantisi
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        header_val = str(col[0].value or "")
        max_len = len(header_val)
        for cell in col[:100]:
            val_str = str(cell.value or "")
            if len(val_str) > max_len:
                max_len = len(val_str)
        ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 40)

        # Duration kolonunun Excel tarafından 24 saat ve üzeri kümülatif saat olarak gösterilmesi ve sayısal toplam alınması
        if header_val == "Duration":
            for cell in col[1:]:
                cell.number_format = "[hh]:mm:ss"


def export_to_excel_bytes(audit_bundle: Dict[str, Any]) -> bytes:
    """
    Kullanıcının talep ettiği tek sayfalı ve yalnızca 9 sütun içeren Excel dosyasını üretir:
    [Turbine, Category, Event, Event text, Time from, Time to, Duration, Lost kWh, Açıklama]
    Başka ek sayfa içermez.
    """
    buf = io.BytesIO()

    # Net duruş tablosunu al (eğer yoksa df_core)
    df_net = audit_bundle.get("df_net_audit", pd.DataFrame())
    if df_net.empty:
        df_net = audit_bundle.get("df_core", pd.DataFrame())

    if df_net is None or df_net.empty:
        # Boş şablon oluştur
        df_out = pd.DataFrame(columns=TARGET_EXCEL_COLUMNS)
    else:
        df_work = df_net.copy()

        # 1. Turbine
        c_turb = df_work["Turbine"] if "Turbine" in df_work.columns else ""

        # 2. Category
        c_cat = df_work["Category"] if "Category" in df_work.columns else ""

        # 3. Event
        c_ev = df_work["Event"] if "Event" in df_work.columns else ""

        # 4. Event text
        c_txt = df_work["Event text"] if "Event text" in df_work.columns else ""

        # 5. Time from (Mikrosaniyesiz YYYY-MM-DD HH:MM:SS formatı)
        if "Time from" in df_work.columns:
            c_from = pd.to_datetime(df_work["Time from"]).dt.strftime("%Y-%m-%d %H:%M:%S")
        else:
            c_from = ""

        # 6. Time to (Mikrosaniyesiz YYYY-MM-DD HH:MM:SS formatı)
        if "Time to" in df_work.columns:
            c_to = pd.to_datetime(df_work["Time to"]).dt.strftime("%Y-%m-%d %H:%M:%S")
        else:
            c_to = ""

        # 7. Duration (Excel'de sayısal gün kesri: saniye / 86400.0)
        # Sayısal değer olduğunda Excel seçilen hücrelerin toplamını ve ortalamasını alt çubukta hesaplar.
        # Format '[hh]:mm:ss' uygulandığında 24 saat ve üzeri süreleri kümülatif saat olarak gösterir.
        if "Time to" in df_work.columns and "Time from" in df_work.columns:
            t_to = pd.to_datetime(df_work["Time to"])
            t_from = pd.to_datetime(df_work["Time from"])
            c_dur_sec = (t_to - t_from).dt.total_seconds().clip(lower=0)
            c_dur = c_dur_sec / 86400.0
        elif "Duration" in df_work.columns:
            td = pd.to_timedelta(df_work["Duration"], errors="coerce")
            c_dur = td.dt.total_seconds().fillna(0).clip(lower=0) / 86400.0
        else:
            c_dur = 0.0

        # 8. Kayıp kWh — YALNIZCA hesaplanmış kolonlar (hava yoğunluğu düzeltmeli, yoksa düzeltmesiz).
        # KIRMIZI ÇİZGİ: ham SCADA/OEM 'Lost kWh' sütununa fallback ASLA yapılmaz.
        loss_note = ""
        if "Lost kWh (Hava Yoğunluğu Düzeltmeli)" in df_work.columns and df_work["Lost kWh (Hava Yoğunluğu Düzeltmeli)"].notna().any():
            c_loss = df_work["Lost kWh (Hava Yoğunluğu Düzeltmeli)"]
            if "Lost kWh (Düzeltmesiz)" in df_work.columns:
                c_loss = c_loss.fillna(df_work["Lost kWh (Düzeltmesiz)"])
        elif "Lost kWh (Düzeltmesiz)" in df_work.columns:
            c_loss = df_work["Lost kWh (Düzeltmesiz)"]
        else:
            # Hesaplanmış kayıp kolonu yok: 0 kWh yazılır ve satır notunda açıkça belirtilir.
            c_loss = pd.Series(0.0, index=df_work.index)
            loss_note = "⚠ Hesaplanmış kayıp kolonu yok; Lost kWh 0 yazıldı (ham OEM Lost kWh kullanılmaz)."
            logger.warning(
                "Excel dışa aktarımı: hesaplanmış kayıp kolonu (Düzeltmeli/Düzeltmesiz) bulunamadı; "
                "ham 'Lost kWh' kullanılmadı, kayıp 0 kWh yazıldı."
            )

        # 9. Açıklama
        if "Açıklama" in df_work.columns:
            c_desc = df_work["Açıklama"].fillna("").astype(str)
        elif "Comment" in df_work.columns:
            c_desc = df_work["Comment"].fillna("").astype(str)
        else:
            c_desc = pd.Series("", index=df_work.index, dtype=object)
        if loss_note:
            c_desc = c_desc.map(lambda s: f"{s} | {loss_note}" if str(s).strip() else loss_note)

        df_out = pd.DataFrame({
            "Turbine": c_turb,
            "Category": c_cat,
            "Event": c_ev,
            "Event text": c_txt,
            "Time from": c_from,
            "Time to": c_to,
            "Duration": c_dur,
            "Lost kWh": c_loss,
            "Açıklama": c_desc,
        })

    # Tek bir sayfa (Duruşlar) olarak yaz
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df_out.to_excel(writer, sheet_name="Duruşlar", index=False)

    buf.seek(0)
    wb = openpyxl.load_workbook(buf)
    _style_single_sheet_workbook(wb)

    out_buf = io.BytesIO()
    wb.save(out_buf)
    return out_buf.getvalue()


def export_to_csv_bytes(df_net: pd.DataFrame, sep: str = ";") -> bytes:
    """
    Ellecilmis_Net tablosunu Excel'de Türkçe karakterlerin bozulmaması için
    UTF-8-BOM (utf-8-sig) kodlamasıyla CSV olarak döner.
    """
    if df_net is None or df_net.empty:
        return "".encode("utf-8-sig")
    csv_str = df_net.to_csv(index=False, sep=sep)
    return csv_str.encode("utf-8-sig")


def export_to_parquet_bytes(df_core: pd.DataFrame) -> bytes:
    """
    Ana uygulamanın event.parquet şemasıyla birebir uyumlu (yalnızca 9 ana kolon,
    denetim kolonları olmadan) snappy sıkıştırmalı Parquet baytlarını döner.
    """
    buf = io.BytesIO()
    if df_core is None or df_core.empty:
        empty_df = pd.DataFrame(columns=CORE_COLUMNS)
        empty_df.to_parquet(buf, compression="snappy", index=False)
        return buf.getvalue()

    cols = [c for c in CORE_COLUMNS if c in df_core.columns]
    df_out = df_core[cols].copy()
    if "Duration" in df_out.columns:
        df_out["Duration"] = df_out["Duration"].astype(str)

    df_out.to_parquet(buf, compression="snappy", index=False)
    return buf.getvalue()
