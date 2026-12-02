"""
Centralized Session State Keys Configuration
Ensures single source of truth for all st.session_state keys across the platform.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class StateKeys:
    """Namespace for standardized st.session_state keys."""
    # Data & Context
    DF_SCADA: str = "df_scada"
    DF_DAILY: str = "df_daily"
    DF_EVENTS: str = "df_events"
    SELECTED_PLANT: str = "selected_plant"
    TURBINE_METADATA: str = "turbine_metadata"
    PC_CURVES: str = "pc_curves"
    PC_MAPPING: str = "pc_mapping"

    # Global Filter Controls
    GLOBAL_START_DATE: str = "global_start_date"
    GLOBAL_END_DATE: str = "global_end_date"
    ACTIVE_FILTER_MODE: str = "active_filter_mode"
    USE_CURTAILMENT_FILTER: str = "use_curtailment_filter"
    SHOW_SCATTER_PLOTS: str = "show_scatter_plots"

    # User & Authentication
    USERNAME: str = "username"
    USER_ROLE: str = "user_role"
    IS_AUTHENTICATED: str = "is_authenticated"

    # Navigation & Deep Linking
    CURRENT_VIEW: str = "current_view"
    RUZGAR_TAB_TARGET: str = "ruzgar_tab_target"
    RUZGAR_ACTIVE_TAB: str = "ruzgar_active_tab_nav"
    FILO_TAB_TARGET: str = "filo_tab_target"
    FILO_ACTIVE_TAB: str = "filo_active_tab_nav"


state_keys = StateKeys()
