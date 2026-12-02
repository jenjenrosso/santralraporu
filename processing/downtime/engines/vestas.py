"""
Vestas Duruş Elleçleme Motoru (Faz 1: Mevcut process_event_data sarmalı).
Karar #1 gereği mevcut Vestas elleçleme davranışı birebir korunur;
ileride diğer üreticilere dokunmadan bu sınıf içinde revize edilebilir.
"""

import io
from typing import Any, Dict, List, Optional

import pandas as pd

from loaders.event_processor import process_event_data
from processing.downtime.base import (
    EngineResult,
    InputSpec,
    TurbineOwnershipError,
    validate_turbine_ownership,
)


_BIFF_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _open_vestas_excel(raw_bytes: bytes) -> pd.ExcelFile:
    """Ham baytlar BIFF .xls ise xlrd, değilse varsayılan motorla ExcelFile açar."""
    buf = io.BytesIO(raw_bytes)
    if raw_bytes[:8] == _BIFF_MAGIC:
        return pd.ExcelFile(buf, engine="xlrd")
    return pd.ExcelFile(buf)


def _detect_vestas_header_row(xls: pd.ExcelFile, sheet_name: str, max_scan: int = 10) -> int:
    """'Report generator' gibi üst başlık satırlı Vestas Event Excel'lerinde gerçek başlık satırını bulur."""
    try:
        preview = pd.read_excel(xls, sheet_name=sheet_name, header=None, nrows=max_scan)
        for idx, row in preview.iterrows():
            cols = {str(v).strip().lower() for v in row.values if pd.notna(v) and str(v).strip()}
            if "turbine" in cols and ("time from" in cols or "event" in cols):
                return int(idx)
    except Exception:
        pass
    return 0


def _resolve_vestas_sheet(xls: pd.ExcelFile) -> str:
    """Vestas Excel dosyasında olay sütunlarını ('Turbine', 'Time from'/'Event') içeren sekmeyi bulur."""
    for s in xls.sheet_names:
        try:
            preview = pd.read_excel(xls, sheet_name=s, header=None, nrows=10)
            for _, row in preview.iterrows():
                cols = {str(c).strip().lower() for c in row.values if pd.notna(c) and str(c).strip()}
                if "turbine" in cols and ("time from" in cols or "event" in cols):
                    return s
        except Exception:
            continue
    for s in xls.sheet_names:
        sl = s.lower()
        if any(k in sl for k in ("event", "olay", "ariza", "fault", "alarm", "log", "stop")):
            return s
    return xls.sheet_names[0]


class VestasEngine:
    """Mevcut process_event_data mantığını DowntimeEngine sözleşmesiyle sunan Vestas motoru."""

    oem: str = "Vestas"
    version: str = "1.0.0-legacy"
    ready: bool = True

    def required_inputs(self) -> List[InputSpec]:
        return [
            InputSpec(
                key="alarm_log",
                label="Vestas SCADA Event Log (.xlsx / .xls — Çoklu seçim destekli)",
                required=True,
                file_types=("xlsx", "xls"),
                help_text="Vestas SCADA sisteminden alınan bir veya birden fazla aylık olay/duruş Excel dosyasını (.xlsx / .xls) aynı anda yükleyebilirsiniz.",
                required_tags=("Turbine", "Time from", "Time to", "Category", "Event", "Event text"),
                recommended_tags=("Duration", "Lost kWh"),
            )
        ]

    def run_dataframe(
        self,
        df_raw: pd.DataFrame,
        plant_name: Optional[str] = None,
        skip_merge: bool = False,
        validate_ownership: bool = False,
    ) -> EngineResult:
        """Hazır okunmuş DataFrame üzerinden mevcut process_event_data mantığını çalıştırır."""
        if validate_ownership and plant_name:
            ok, invalid, msg = validate_turbine_ownership(df_raw, plant_name, self.oem)
            if not ok:
                raise TurbineOwnershipError(msg, invalid_turbines=invalid)

        df_processed = process_event_data(df_raw.copy(), skip_merge=skip_merge)
        return EngineResult(
            df_events=df_processed,
            oem=self.oem,
            engine_version=self.version,
            audit={"df_raw": df_raw},
        )

    def run(
        self,
        inputs: Dict[str, bytes],
        plant_name: Optional[str] = None,
        **options: Any,
    ) -> EngineResult:
        """Ham Excel baytlarından (veya options['df_raw'] üzerinden) Vestas elleçlemesini yürütür."""
        if "df_raw" in options and options["df_raw"] is not None:
            return self.run_dataframe(
                options["df_raw"],
                plant_name=plant_name,
                skip_merge=bool(options.get("skip_merge", False)),
                validate_ownership=bool(options.get("validate_ownership", True)),
            )

        raw_payload = inputs.get("alarm_log")
        if not raw_payload:
            raise ValueError("Vestas motoru için 'alarm_log' dosyası zorunludur.")

        if isinstance(raw_payload, (list, tuple)):
            items = [
                (item[0], item[1]) if isinstance(item, (list, tuple)) and len(item) >= 2 else (f"file_{i}", item)
                for i, item in enumerate(raw_payload)
            ]
        else:
            items = [("alarm_log", raw_payload)]

        frames = []
        for _fname, _fb in items:
            if not _fb:
                continue
            xls = _open_vestas_excel(_fb)
            sheet_name = options.get("sheet_name") or _resolve_vestas_sheet(xls)
            hdr_row = _detect_vestas_header_row(xls, sheet_name)
            df_part = pd.read_excel(xls, sheet_name=sheet_name, header=hdr_row)
            if not df_part.empty:
                frames.append(df_part)

        if not frames:
            raise ValueError("Yüklenen Vestas Event Log dosyalarında okunabilir veri bulunamadı.")

        df_raw = frames[0] if len(frames) == 1 else pd.concat(frames, ignore_index=True)

        return self.run_dataframe(
            df_raw,
            plant_name=plant_name,
            skip_merge=bool(options.get("skip_merge", False)),
            validate_ownership=bool(options.get("validate_ownership", True)),
        )
