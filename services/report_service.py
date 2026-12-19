"""
Report & Export Service
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Kurumsal PDF, HTML bülten ve Excel dışa aktarma operasyonlarını yöneten servis katmanı.
"""

import io
import logging
import re
from typing import Dict
import pandas as pd

logger = logging.getLogger(__name__)


class ReportService:
    """Rapor üretimi ve Excel dışa aktarma servisi."""

    @staticmethod
    def export_to_excel(
        dataframes: Dict[str, pd.DataFrame]
    ) -> bytes:
        """
        Birden çok DataFrame'i tek bir Excel çalışma kitabına (sayfa sayfa) yazar
        ve bayt olarak döner.
        """
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            for sheet_name, df in dataframes.items():
                # openpyxl yasak karakterleri: : \ / ? * [ ]  (report_exporters ile aynı kural)
                clean_sheet = re.sub(r"[\[\]\*\?/\\:]", "_", str(sheet_name)).strip()[:31] or "Sayfa"
                if df is not None and not df.empty:
                    df.to_excel(writer, sheet_name=clean_sheet, index=False)
                else:
                    pd.DataFrame({"Bilgi": ["Veri bulunamadı"]}).to_excel(writer, sheet_name=clean_sheet, index=False)
        return output.getvalue()

    @staticmethod
    def export_to_csv(df: pd.DataFrame) -> bytes:
        """DataFrame'i UTF-8 BOM ile CSV baytı olarak döner."""
        if df is None or df.empty:
            return b""
        return df.to_csv(index=False).encode('utf-8-sig')


_report_service_instance = None

def get_report_service() -> ReportService:
    global _report_service_instance
    if _report_service_instance is None:
        _report_service_instance = ReportService()
    return _report_service_instance
