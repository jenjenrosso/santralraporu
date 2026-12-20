"""Tum santraller icin acilir akordeon (st.expander) yapisiyla aylik tag & event matrisi."""

import logging

import streamlit as st

from loaders.metadata_loader import load_turbine_metadata
from processing.downtime.tag_coverage import get_plant_month_drilldown, get_plant_monthly_tag_coverage
from theme import render_section_header

logger = logging.getLogger(__name__)


def _build_expander_title(plant_name: str, cov: dict) -> str:
    oem_summaries = cov.get("oem_summaries", {})
    if not cov.get("has_scada") and not cov.get("has_event"):
        oems_txt = " · ".join(f"{o} {s['turbines']}t" for o, s in oem_summaries.items())
        return f"⚪ {plant_name} ({oems_txt}) — Veri Yok"

    parts = []
    all_full = True
    for oem, s in oem_summaries.items():
        tag_str = f"{s['tags_present']}/{s['tags_total']} Tag" if s["has_scada"] else "SCADA Yok"
        ev_str = f"Event {s['ev_months']} Ay" if s["has_event"] else "Event Yok"
        if not s["has_scada"] or not s["has_event"] or s["tags_present"] < s["tags_total"]:
            all_full = False
        parts.append(f"{oem} ({s['turbines']}t): {tag_str}, {ev_str}")

    icon = "🟢" if all_full else "🟡"
    return f"{icon} {plant_name} — " + " | ".join(parts)


def render_plant_monthly_tag_matrix() -> None:
    """Veri Matrisi sekmesi altinda her santral icin acilir aylik tag/event detayini cizer."""
    render_section_header("📅 Santral & Tag Bazlı Aylık Veri Kapsama Detayı")
    st.caption(
        "Her santrale tıklayarak **Event Log** ve **SCADA etiketlerinin** ay bazlı doluluk oranlarını "
        "(dolu kayıt sayısı ve beklenen 10 dk dilime göre yüzdesi) tek tek inceleyebilirsiniz."
    )

    meta_all = load_turbine_metadata()
    plants = list(meta_all.keys()) if isinstance(meta_all, dict) else []
    try:
        from utils.role_manager import filter_authorized_plants
        plants = filter_authorized_plants(plants)
    except Exception as exc:
        # Fail-closed: yetki filtresi çalışamazsa diğer sahaların kapsamını gösterme.
        logger.warning(
            "Santral etiket matrisi yetki filtresi uygulanamadı (%s); boş liste ile devam ediliyor.",
            exc,
        )
        plants = []

    for plant_name in plants:
        cov = get_plant_monthly_tag_coverage(plant_name)
        title = _build_expander_title(plant_name, cov)
        with st.expander(title, expanded=False):
            oem_tables = cov.get("oem_tables", {})
            oem_summaries = cov.get("oem_summaries", {})
            if not cov.get("has_scada") and not cov.get("has_event"):
                st.info(f"'{plant_name}' için henüz SCADA veya Event Log verisi yüklenmemiş.")
                continue

            multi_oem = len(oem_tables) > 1
            for oem, df_m in oem_tables.items():
                summ = oem_summaries.get(oem, {})
                if multi_oem:
                    st.markdown(f"**🏭 {oem} ({summ.get('turbines', 0)} Türbin)**")
                missing = summ.get("missing_tags", [])
                if missing and summ.get("has_scada"):
                    st.caption(f"⚠️ Eksik SCADA Etiketleri: {', '.join(missing)}")
                if df_m.empty:
                    st.warning("Bu üretici grubu için aylık kayıt bulunamadı.")
                else:
                    st.dataframe(df_m, width="stretch", hide_index=True)

            if cov.get("has_scada"):
                ay_options = []
                for oem_df in oem_tables.values():
                    if not oem_df.empty and "Ay" in oem_df.columns:
                        for a in oem_df["Ay"].tolist():
                            if a not in ay_options:
                                ay_options.append(a)
                if ay_options:
                    with st.popover("🔍 Eksik Veri Kaynağını İncele (Ay / Tag / Türbin)", width="content"):
                        sel_col1, sel_col2 = st.columns([2, 2])
                        with sel_col1:
                            sel_ay = st.selectbox(
                                "Ay Seçin",
                                options=ay_options,
                                index=len(ay_options) - 1,
                                key=f"tag_drill_ay_{plant_name}",
                            )
                        oem_list = list(oem_tables.keys())
                        sel_oem = None
                        if len(oem_list) > 1:
                            with sel_col2:
                                sel_oem = st.selectbox(
                                    "Üretici (OEM)",
                                    options=oem_list,
                                    key=f"tag_drill_oem_{plant_name}",
                                )
                        else:
                            sel_oem = oem_list[0] if oem_list else None

                        ym_code = sel_ay.split(" ")[0].strip()
                        dd = get_plant_month_drilldown(plant_name, ym_code, oem_filter=sel_oem)
                        st.markdown(f"**📌 {plant_name} — {sel_ay} ({sel_oem or 'Tümü'}) Tag Tarih Aralığı**")
                        if not dd["df_tags"].empty:
                            st.dataframe(dd["df_tags"], width="stretch", hide_index=True)
                        st.markdown("**🌀 Türbin Bazlı Doluluk & Eksik Tag Dağılımı**")
                        if not dd["df_turbines"].empty:
                            st.dataframe(dd["df_turbines"], width="stretch", hide_index=True)
                        else:
                            st.info("Bu ayda SCADA satırı bulunamadı.")
