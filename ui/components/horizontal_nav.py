"""
Horizontal Button Navigation Component
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Provides a corporate horizontal button navigation bar that replaces default st.radio / st.tabs / st.segmented_control.
Buttons feature passive white/navy/blue-border styling and active navy-gradient/orange-border styling.
"""

import streamlit as st


def render_horizontal_tabs_css():
    """Injects high-specificity CSS for corporate horizontal navigation buttons."""
    st.markdown("""
    <style>
    /* =========================================================
       KURUMSAL YATAY GEZİNME BUTONLARI (HORIZONTAL TABS)
       ========================================================= */
    div[class*="st-key-hnav_btn_"] button,
    div[class*="hnav_btn_"] button {
        background: #ffffff !important;
        background-color: #ffffff !important;
        color: #0F2D59 !important;
        border: 1.5px solid #007BC0 !important;
        font-weight: 600 !important;
        border-radius: 12px !important;
        padding: 8px 10px !important;
        font-size: 13px !important;
        min-height: 48px !important;
        box-shadow: 0 2px 6px rgba(0, 123, 192, 0.08) !important;
        transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1) !important;
        display: flex !important;
        align-items: center !important;
        justify-content: center !important;
        text-align: center !important;
    }

    div[class*="st-key-hnav_btn_"] button p,
    div[class*="hnav_btn_"] button p,
    div[class*="st-key-hnav_btn_"] button span,
    div[class*="hnav_btn_"] button span {
        color: #0F2D59 !important;
        font-weight: 600 !important;
        font-size: 13px !important;
        line-height: 1.25 !important;
        margin: 0 !important;
        white-space: normal !important;
        word-break: break-word !important;
    }

    /* Hover Durumu */
    div[class*="st-key-hnav_btn_"] button:hover,
    div[class*="hnav_btn_"] button:hover {
        background: #e0f2fe !important;
        background-color: #e0f2fe !important;
        border-color: #0F2D59 !important;
        transform: translateY(-1px) !important;
        box-shadow: 0 4px 10px rgba(0, 123, 192, 0.15) !important;
    }

    div[class*="st-key-hnav_btn_"] button:hover p,
    div[class*="hnav_btn_"] button:hover p {
        color: #0F2D59 !important;
    }

    /* Aktif Sekme (Lacivert-Mavi Gradyan + Turuncu Çerçeve) */
    div[class*="st-key-hnav_btn_"][class*="_on"] button,
    div[class*="hnav_btn_"][class*="_on"] button,
    div[class*="st-key-hnav_btn_"][class*="_on"] [data-testid="stBaseButton-secondary"] {
        background: linear-gradient(90deg, #0F2D59 0%, #007BC0 100%) !important;
        background-color: #0F2D59 !important;
        color: #ffffff !important;
        border: 2px solid #F47B20 !important;
        font-weight: 700 !important;
        box-shadow: 0 4px 12px rgba(15, 45, 89, 0.25) !important;
        transform: translateY(-1px) !important;
    }

    div[class*="st-key-hnav_btn_"][class*="_on"] button p,
    div[class*="hnav_btn_"][class*="_on"] button p,
    div[class*="st-key-hnav_btn_"][class*="_on"] button span,
    div[class*="hnav_btn_"][class*="_on"] button span {
        color: #ffffff !important;
        font-weight: 700 !important;
        font-size: 13px !important;
    }

    /* Dondurulmuş / Pasif Sekme (Gri, Tıklanamaz) */
    div[class*="st-key-hnav_btn_"][class*="_dis"] button,
    div[class*="hnav_btn_"][class*="_dis"] button,
    div[class*="st-key-hnav_btn_"] button:disabled,
    div[class*="hnav_btn_"] button:disabled {
        background: #f1f5f9 !important;
        background-color: #f1f5f9 !important;
        color: #94a3b8 !important;
        border: 1.5px solid #cbd5e1 !important;
        box-shadow: none !important;
        transform: none !important;
        cursor: not-allowed !important;
        opacity: 0.78 !important;
    }

    div[class*="st-key-hnav_btn_"][class*="_dis"] button:hover,
    div[class*="hnav_btn_"][class*="_dis"] button:hover,
    div[class*="st-key-hnav_btn_"] button:disabled:hover,
    div[class*="hnav_btn_"] button:disabled:hover {
        background: #f1f5f9 !important;
        background-color: #f1f5f9 !important;
        border-color: #cbd5e1 !important;
        transform: none !important;
        box-shadow: none !important;
    }

    div[class*="st-key-hnav_btn_"][class*="_dis"] button p,
    div[class*="hnav_btn_"][class*="_dis"] button p,
    div[class*="st-key-hnav_btn_"][class*="_dis"] button span,
    div[class*="hnav_btn_"][class*="_dis"] button span,
    div[class*="st-key-hnav_btn_"] button:disabled p,
    div[class*="hnav_btn_"] button:disabled p,
    div[class*="st-key-hnav_btn_"] button:disabled span,
    div[class*="hnav_btn_"] button:disabled span {
        color: #94a3b8 !important;
        font-weight: 500 !important;
    }
    </style>
    """, unsafe_allow_html=True)


def render_horizontal_tabs(
    tab_labels: list[str],
    key: str,
    default_tab: str | None = None,
    use_container_width: bool = True,
    disabled_tabs: set[str] | list[str] | tuple[str, ...] | None = None,
    disabled_help: str = "Bu sekme geçici olarak dondurulmuştur.",
) -> str:
    """
    Renders a row of corporate buttons for in-page tab switching.
    Maintains active state in st.session_state[key].
    Disabled tabs remain visible in muted grey and cannot be selected.
    Returns the currently active tab label.
    """
    if not tab_labels:
        return ""

    render_horizontal_tabs_css()

    disabled_set = set(disabled_tabs) if disabled_tabs else set()
    enabled_labels = [lbl for lbl in tab_labels if lbl not in disabled_set]
    fallback_tab = (
        default_tab
        if (default_tab and default_tab in enabled_labels)
        else (enabled_labels[0] if enabled_labels else tab_labels[0])
    )

    if key not in st.session_state or st.session_state[key] not in enabled_labels:
        st.session_state[key] = fallback_tab

    active_tab = st.session_state[key]
    cols = st.columns(len(tab_labels))

    for idx, (col, label) in enumerate(zip(cols, tab_labels)):
        is_disabled = label in disabled_set
        is_active = (not is_disabled) and (label == active_tab)
        state_suffix = "dis" if is_disabled else ("on" if is_active else "off")
        btn_key = f"hnav_btn_{key}_{idx}_{state_suffix}"
        with col:
            prefix = "▶ " if is_active else ""
            if st.button(
                f"{prefix}{label}",
                key=btn_key,
                use_container_width=use_container_width,
                disabled=is_disabled,
                help=disabled_help if is_disabled else None,
            ):
                if not is_disabled:
                    st.session_state[key] = label
                    st.rerun()

    return st.session_state[key]
