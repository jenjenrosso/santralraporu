"""
Gamesa Autolog Duruş Elleçleme Motoru (Faz 2).
Standalone portaldan taşınan tüm elleçleme kurallarını (20 kural, Bat Shield bölme,
saf haberleşme filtresi, 4 kademeli kök neden seçimi) DowntimeEngine sözleşmesiyle sunar.
"""

import io
from typing import Any, Dict, List, Optional

from processing.downtime.base import (
    EngineResult,
    InputSpec,
    TurbineOwnershipError,
    validate_turbine_ownership,
)
from processing.downtime.engines.gamesa.pipeline import (
    consolidate_raw_file,
    run_gamesa_with_audit,
)


def detect_has_ready(df_valid) -> bool:
    """Konsolide alarm tablosunda READY durumunun bulunup bulunmadığını tespit eder."""
    if df_valid is None or df_valid.empty or "Event" not in df_valid.columns:
        return False
    return bool(df_valid["Event"].astype(str).str.contains(r"\bREADY\b", case=False, na=False).any())


class GamesaAutologEngine:
    """Siemens Gamesa Autolog SCADA alarm logları için duruş elleçleme motoru."""

    oem: str = "Gamesa"
    version: str = "2.0.0-autolog"
    ready: bool = True

    def required_inputs(self) -> List[InputSpec]:
        return [
            InputSpec(
                key="alarm_log",
                label="SCADA Gamesa Autolog Alarm Logu (.xlsx)",
                required=True,
                file_types=("xlsx", "xls"),
                help_text="Çok sekmeli (KIYIKOY, KIYIKOY (2)...) Gamesa Autolog raporunu yükleyin.",
                required_tags=("Device", "Start Date", "End Date", "Category", "Event"),
                recommended_tags=("Subevent",),
            ),
            InputSpec(
                key="wind_speed",
                label="10 Dakikalık Rüzgar Hızı ve Sıcaklık (.xlsx) [Opsiyonel]",
                required=False,
                file_types=("xlsx", "xls"),
                help_text="10 dakikalık SCADA rüzgar ve sıcaklık Excel dosyasını yükleyin (kayıp hesabı için).",
                required_tags=("Date / Tarih", "Wind / Rüzgar Hızı (m/s)"),
                recommended_tags=("Temp / Ortam Sıcaklığı (°C)",),
            ),
        ]

    def run(
        self,
        inputs: Dict[str, bytes],
        plant_name: Optional[str] = None,
        **options: Any,
    ) -> EngineResult:
        alarm_bytes = inputs.get("alarm_log")
        if not alarm_bytes:
            raise ValueError("Gamesa Autolog motoru için 'alarm_log' dosyası zorunludur.")

        pre_consolidated = options.get("pre_consolidated")
        if pre_consolidated is None:
            pre_consolidated = consolidate_raw_file(io.BytesIO(alarm_bytes))

        df_valid, _df_raw_concat, _subev_col, q_info = pre_consolidated
        if df_valid.empty or q_info.get("missing_required_columns"):
            raise ValueError(
                f"Dosyadaki sekmelerden geçerli arıza verisi okunamadı. Eksik kolonlar: {q_info.get('missing_required_columns')}"
            )

        if "include_ready" in options and options["include_ready"] is not None:
            include_ready = bool(options["include_ready"])
        else:
            include_ready = detect_has_ready(df_valid)

        bundle = run_gamesa_with_audit(
            io.BytesIO(alarm_bytes),
            file_name=str(options.get("file_name", "")),
            file_bytes=alarm_bytes,
            pre_consolidated=pre_consolidated,
            include_ready=include_ready,
        )
        bundle["cons_info"] = q_info
        bundle["include_ready"] = include_ready

        df_net = bundle.get("df_net_audit")
        if bool(options.get("validate_ownership", True)) and plant_name:
            ok, invalid, msg = validate_turbine_ownership(df_net, plant_name, self.oem)
            if not ok:
                raise TurbineOwnershipError(msg, invalid_turbines=invalid)

        warnings_list: List[str] = []
        raw_warnings = bundle.get("warnings") or []
        for w in raw_warnings:
            if isinstance(w, dict):
                warnings_list.append(str(w.get("mesaj") or w.get("message") or w))
            else:
                warnings_list.append(str(w))

        return EngineResult(
            df_events=df_net,
            oem=self.oem,
            engine_version=self.version,
            audit=bundle,
            quality_warnings=warnings_list,
        )
