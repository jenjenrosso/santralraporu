"""
Ortak Kurumsal Rapor Çıktı & SCADA Bağlam Yardımcıları
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu
"""
import pandas as pd
import streamlit as st

from theme import render_section_header
from services.pdf_builder import generate_corporate_pdf  # noqa: F401


def _ensure_scada_context(active_plant, df_scada=None, time_col=None, wind_col=None, power_col=None, start_date=None, end_date=None, columns=None):
    if df_scada is None:
        df_scada = st.session_state.get('df_scada', None)
        if df_scada is None or (isinstance(df_scada, pd.DataFrame) and df_scada.empty):
            try:
                from data_processor import get_imputed_scada_for_plant
                use_density = st.session_state.get('use_air_density_correction', True)
                g_start = start_date or st.session_state.get('global_start_date')
                g_end = end_date or st.session_state.get('global_end_date')
                s_str = g_start.strftime('%Y-%m-%d') if hasattr(g_start, 'strftime') else (str(g_start) if g_start else None)
                e_str = g_end.strftime('%Y-%m-%d') if hasattr(g_end, 'strftime') else (str(g_end) if g_end else None)
                df_scada = get_imputed_scada_for_plant(active_plant, use_density=use_density, start_date=s_str, end_date=e_str, columns=columns)
            except Exception:
                df_scada = None

    if df_scada is None or (isinstance(df_scada, pd.DataFrame) and df_scada.empty):
        return None, None, None, None

    from loaders.column_resolver import resolve_scada_schema
    schema = resolve_scada_schema(df_scada)

    time_col = time_col or schema.time_col or df_scada.columns[0]
    if not pd.api.types.is_datetime64_any_dtype(df_scada[time_col]):
        df_scada[time_col] = pd.to_datetime(df_scada[time_col], errors='coerce')

    wind_col = wind_col or schema.wind_col
    power_col = power_col or schema.power_col or (df_scada.columns[1] if len(df_scada.columns) > 1 else None)

    return df_scada, time_col, wind_col, power_col


def render_report_export_and_outlook_section(
    active_plant: str,
    report_title: str,
    report_key: str,
    pdf_bytes: bytes,
    pdf_filename: str,
    default_subject: str = "",
    default_note: str = "",
    kpi_cards: list = None,
    table_headers: list = None,
    table_rows: list = None,
    date_str: str = "",
    theme_hex: str = "#007BC0"
):
    """Tüm rapor ekranları için ortak Kurumsal PDF Rapor Çıktısı paneli (sunucu modunda mail gönderimi devre dışı)."""
    del default_subject, default_note, kpi_cards, table_headers, table_rows, theme_hex
    st.markdown("<br><hr style='border: 1px solid #e2e8f0;'><br>", unsafe_allow_html=True)
    render_section_header("📤 Kurumsal Rapor Çıktısı (PDF)")

    col_pdf_dl, col_info = st.columns([1, 2])
    with col_pdf_dl:
        st.markdown("""
        <div style='background: #0f172a; padding: 18px; border-radius: 10px; border: 1px solid #1e293b; text-align: center;'>
            <div style='font-size: 32px;'>📄</div>
            <div style='color: #ffffff; font-weight: bold; font-size: 15px; margin-top: 5px;'>Resmi PDF Raporu</div>
            <p style='color: #94a3b8; font-size: 12px; margin-top: 4px;'>Yönetici özetli, grafikli ve kurumsal formatta PDF raporunu tek tıkla indirebilirsiniz.</p>
        </div>
        """, unsafe_allow_html=True)
        st.markdown("<br>", unsafe_allow_html=True)
        st.download_button(
            label="📥 PDF Raporunu İndir",
            data=pdf_bytes,
            file_name=pdf_filename,
            mime="application/pdf",
            type="primary",
            key=f"dl_pdf_{report_key}",
            width="stretch",
        )
    with col_info:
        st.info(
            f"**📋 {active_plant} — {report_title}**"
            + (f"\n\n📅 **Dönem:** {date_str}" if date_str else "")
            + "\n\nℹ️ Sunucu modunda otomatik e-posta gönderimi devre dışıdır; raporu soldaki butondan PDF olarak indirebilirsiniz."
        )

    try:
        from utils.state_manager import release_os_memory
        release_os_memory()
    except Exception:
        pass
