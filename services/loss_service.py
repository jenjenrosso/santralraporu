"""
Loss Calculation & Orchestration Service
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Kayıp enerjilerin (Duruş, Kısıntı/Curtailment, Dahili Derate, Mikro Duruş)
hesaplanması, IEC hava yoğunluğu düzeltmesi ve Waterfall ayrıştırmasını yönetir.
"""

import logging
from typing import Optional, Dict, Any
import pandas as pd
from calculators.losses import calculate_event_losses as calc_losses_impl



logger = logging.getLogger(__name__)


class LossService:
    """Kayıp enerji hesaplamaları ve waterfall orkestrasyonu servisi."""

    @staticmethod
    def apply_density_mode(
        df_event: Optional[pd.DataFrame],
        use_density: bool = True
    ) -> Optional[pd.DataFrame]:
        """
        IEC hava yoğunluğu düzeltmesi bayrağına göre df_event üzerindeki
        'Calculated Lost kWh (Selected)' sütununu günceller.
        Tek kaynak: services.plant_data_service.apply_density_mode (birebir aynı mantık).
        """
        from services.plant_data_service import apply_density_mode as _apply_density
        return _apply_density(df_event, use_density=use_density)

    @staticmethod
    def calculate_event_losses(
        df_events: pd.DataFrame = None,
        df_scada: pd.DataFrame = None,
        curves_dict: Dict[str, Any] = None,
        mapping_dict: Dict[str, str] = None,
        cut_in: float = 3.0,
        cut_out: float = 25.0,
        # Yeni imza ile uyumluluk için alias'lar (hesap mantığı değişmez):
        df_event: pd.DataFrame = None,
        mapping: Dict[str, Any] = None,
        curves: Dict[str, Any] = None,
        use_density: bool = True,
        turbine_meta: Any = None,
    ) -> pd.DataFrame:
        """Olay loglarına karşılık gelen SCADA rüzgar hızlarını eşleyip kayıp kWh hesaplar."""
        _df = df_events if df_events is not None else df_event
        _mapping = mapping if mapping is not None else mapping_dict
        _curves = curves if curves is not None else curves_dict
        return calc_losses_impl(
            df_event=_df,
            df_scada=df_scada,
            mapping=_mapping,
            curves=_curves,
            use_density=use_density,
            turbine_meta=turbine_meta,
        )

    @staticmethod
    def decompose_operational_losses(
        df_scada: pd.DataFrame,
        df_events: Optional[pd.DataFrame] = None
    ) -> Dict[str, float]:
        """
        SCADA ve Olay verilerini kullanarak kayıp bileşenlerini MWh cinsinden ayrıştırır.
        - downtime_mwh: Plansız/Planlı Duruşlar
        - curtailment_mwh: Şebeke / YAT Kısıntısı
        - internal_derate_mwh: Teknik / Isıl Kısıntı
        - micro_down_mwh: Mikro Duruşlar
        """
        downtime_mwh = 0.0
        if df_events is not None and not df_events.empty:
            loss_col = 'Calculated Lost kWh (Selected)' if 'Calculated Lost kWh (Selected)' in df_events.columns else (
                'Calculated Lost kWh (IEC)' if 'Calculated Lost kWh (IEC)' in df_events.columns else None
            )
            if loss_col:
                downtime_mwh = float(df_events[loss_col].sum() / 1000.0)

        curtailment_mwh = 0.0
        internal_derate_mwh = 0.0
        micro_down_mwh = 0.0

        if df_scada is not None and not df_scada.empty:
            if 'Grid Production Curtailment MWh' in df_scada.columns:
                curtailment_mwh = float(df_scada['Grid Production Curtailment MWh'].sum())
            if 'Grid Production Internal Derate MWh' in df_scada.columns:
                internal_derate_mwh = float(df_scada['Grid Production Internal Derate MWh'].sum())
            if 'Micro Downtime MWh' in df_scada.columns:
                micro_down_mwh = float(df_scada['Micro Downtime MWh'].sum())

        return {
            "downtime_mwh": downtime_mwh,
            "curtailment_mwh": curtailment_mwh,
            "internal_derate_mwh": internal_derate_mwh,
            "micro_down_mwh": micro_down_mwh
        }


    @staticmethod
    def calculate_waterfall_summary(
        actual_production_mwh: float,
        downtime_loss_mwh: float,
        curtailment_loss_mwh: float,
        derate_loss_mwh: float,
        micro_down_loss_mwh: float = 0.0
    ) -> Dict[str, float]:
        """
        Waterfall enerji dengesi özet rakamlarını hesaplar:
        Teorik Üretim = Fiili Üretim + Toplam Kayıplar
        """
        total_losses = downtime_loss_mwh + curtailment_loss_mwh + derate_loss_mwh + micro_down_loss_mwh
        theoretical_mwh = actual_production_mwh + total_losses

        return {
            "theoretical_mwh": theoretical_mwh,
            "actual_mwh": actual_production_mwh,
            "downtime_loss_mwh": downtime_loss_mwh,
            "curtailment_loss_mwh": curtailment_loss_mwh,
            "derate_loss_mwh": derate_loss_mwh,
            "micro_down_loss_mwh": micro_down_loss_mwh,
            "total_loss_mwh": total_losses,
            "loss_percentage": (total_losses / theoretical_mwh * 100.0) if theoretical_mwh > 0 else 0.0
        }


_loss_service_instance = None

def get_loss_service() -> LossService:
    global _loss_service_instance
    if _loss_service_instance is None:
        _loss_service_instance = LossService()
    return _loss_service_instance
