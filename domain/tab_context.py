"""
Performans Analizi Sekmeleri Ortak Bağlam Modeli
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class PerformanceTabContext:
    """Performans & Güç Eğrisi sekmelerine aktarılan tipli bağlam nesnesi."""

    df_scada_filtered: Any = None
    df_scada_raw: Any = None
    df_event_raw: Any = None
    df_event_filtered: Any = None
    turbines: List[str] = field(default_factory=list)
    wind_col: Any = field(default_factory=list)
    power_col: Any = field(default_factory=list)
    temp_col: Any = field(default_factory=list)
    dir_col: Any = field(default_factory=list)
    time_col: Optional[str] = None
    start_date: Any = None
    end_date: Any = None
    plant_meta: Dict[str, Any] = field(default_factory=dict)
    use_density: bool = False
    active_plant: Optional[str] = None
    turb_dev_map: Dict[str, Any] = field(default_factory=dict)
    turb_net_map: Dict[str, Any] = field(default_factory=dict)
    turb_knee_dev_map: Dict[str, Any] = field(default_factory=dict)
    removed_abnormal_rows: int = 0
    model_champions: Dict[str, Any] = field(default_factory=dict)
    model_turb_map: Dict[str, Any] = field(default_factory=dict)
    all_champions: Dict[str, Any] = field(default_factory=dict)
    rated_kw_default: float = 2000.0
    rated_mw_default: float = 2.0
    period_hours: float = 1.0
    p_col: Optional[str] = None
    w_col: Optional[str] = None
    _mapping: Dict[str, Any] = field(default_factory=dict)
    _curves: Dict[str, Any] = field(default_factory=dict)
    pc_mapping: Dict[str, Any] = field(default_factory=dict)
    pc_curves: Dict[str, Any] = field(default_factory=dict)
    df_scada_period: Any = None
    df_daily_summary: Any = None

    @classmethod
    def from_kwargs(
        cls,
        ctx: Optional["PerformanceTabContext"] = None,
        *,
        default_rated_kw: float = 2000.0,
        default_rated_mw: float = 2.0,
        default_period_hours: float = 1.0,
        **kwargs: Any,
    ) -> "PerformanceTabContext":
        """Mevcut `render(**kwargs)` çağrılarıyla geriye dönük uyumlu kurucu."""
        if isinstance(ctx, cls):
            return ctx
        if isinstance(ctx, dict):
            kwargs = {**ctx, **kwargs}
        return cls(
            df_scada_filtered=kwargs.get("df_scada_filtered"),
            df_scada_raw=kwargs.get("df_scada_raw"),
            df_event_raw=kwargs.get("df_event_raw"),
            df_event_filtered=kwargs.get("df_event_filtered"),
            turbines=kwargs.get("turbines") if kwargs.get("turbines") is not None else [],
            wind_col=kwargs.get("wind_col") if kwargs.get("wind_col") is not None else [],
            power_col=kwargs.get("power_col") if kwargs.get("power_col") is not None else [],
            temp_col=kwargs.get("temp_col") if kwargs.get("temp_col") is not None else [],
            dir_col=kwargs.get("dir_col") if kwargs.get("dir_col") is not None else [],
            time_col=kwargs.get("time_col"),
            start_date=kwargs.get("start_date"),
            end_date=kwargs.get("end_date"),
            plant_meta=kwargs.get("plant_meta") if kwargs.get("plant_meta") is not None else {},
            use_density=bool(kwargs.get("use_density", False)),
            active_plant=kwargs.get("active_plant"),
            turb_dev_map=kwargs.get("turb_dev_map") if kwargs.get("turb_dev_map") is not None else {},
            turb_net_map=kwargs.get("turb_net_map") if kwargs.get("turb_net_map") is not None else {},
            turb_knee_dev_map=kwargs.get("turb_knee_dev_map") if kwargs.get("turb_knee_dev_map") is not None else {},
            removed_abnormal_rows=int(kwargs.get("removed_abnormal_rows") or 0),
            model_champions=kwargs.get("model_champions") if kwargs.get("model_champions") is not None else {},
            model_turb_map=kwargs.get("model_turb_map") if kwargs.get("model_turb_map") is not None else {},
            all_champions=kwargs.get("all_champions") if kwargs.get("all_champions") is not None else {},
            rated_kw_default=kwargs.get("rated_kw_default", default_rated_kw),
            rated_mw_default=kwargs.get("rated_mw_default", default_rated_mw),
            period_hours=kwargs.get("period_hours", default_period_hours),
            p_col=kwargs.get("p_col"),
            w_col=kwargs.get("w_col"),
            _mapping=kwargs.get("_mapping") if kwargs.get("_mapping") is not None else {},
            _curves=kwargs.get("_curves") if kwargs.get("_curves") is not None else {},
            pc_mapping=kwargs.get("pc_mapping") if kwargs.get("pc_mapping") is not None else {},
            pc_curves=kwargs.get("pc_curves") if kwargs.get("pc_curves") is not None else {},
            df_scada_period=kwargs.get("df_scada_period"),
            df_daily_summary=kwargs.get("df_daily_summary"),
        )
