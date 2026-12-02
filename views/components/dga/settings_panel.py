"""
DGA Sistem Ayarları ve Denetim (Audit) Paneli UI Bileşeni
Borusan EnBW Enerji — Santral İşletme & Operasyon

Bu bileşen:
- Standart limit konfigürasyonlarını gösterir.
- Sistem denetim (audit) loglarını listeler.
- Parquet veritabanının CSV yedeğini alma imkanı sağlar.
"""

import pandas as pd
import streamlit as st
from services.dga_service import get_audit_logs, get_transformers_df, get_samples_df
from services.dga.limits import IEEE_DEFAULT_THRESHOLDS, IEC_DEFAULT_THRESHOLDS, IEEE_2008_CONDITION_LIMITS


def render_settings_panel(username: str = "İşletme Mühendisi", role: str = "admin"):
    """Ayarlar ve denetim sekmesi görünümü."""
    st.markdown("### ⚙️ Sistem Ayarları ve Denetim Kayıtları")

    tab1, tab2, tab3 = st.tabs(["📋 Denetim (Audit) Logları", "📏 Standart Limit Referansları", "💾 Veri Tabanı Yedekleme"])

    with tab1:
        st.markdown("#### Sistem Denetim Logları")
        st.caption("Veritabanında yapılan tüm ekleme, silme ve güncelleme işlemleri kayıt altındadır.")

        df_audit = get_audit_logs()
        if df_audit.empty:
            st.info("Henüz kayıtlı denetim logu bulunmuyor.")
        else:
            df_disp = df_audit.sort_values(by="ts", ascending=False).head(200).reset_index(drop=True)
            st.dataframe(
                df_disp.rename(columns={
                    "ts": "Zaman",
                    "user": "Kullanıcı",
                    "role": "Rol",
                    "action": "İşlem",
                    "detail": "Açıklama"
                }),
                width="stretch",
                hide_index=True
            )

    with tab2:
        st.markdown("#### Yürürlükteki Standart Eşikleri")
        st.caption("Hesaplamalarda kullanılan standart eşik değerleri aşağıda özetlenmiştir:")

        st.markdown("**1. IEEE C57.104 D11d / IEC 60599 %90 Tipik Eşikler (ppm)**")
        ref_rows = []
        for g, lim in IEEE_DEFAULT_THRESHOLDS.items():
            iec_hi = IEC_DEFAULT_THRESHOLDS.get(g).hi if g in IEC_DEFAULT_THRESHOLDS else "—"
            ref_rows.append({
                "Gaz": g,
                "IEEE Normal (n)": lim.n,
                "IEEE Dikkat (c)": lim.c,
                "IEC %90 Tipik Üst Sınır": iec_hi
            })
        st.dataframe(pd.DataFrame(ref_rows), width="stretch", hide_index=True)

        st.markdown("**2. IEEE C57.104-2008 Tablo 1 Durum (Condition 1–4) Sınırları (ppm)**")
        cond_rows = []
        for g, lims in IEEE_2008_CONDITION_LIMITS.items():
            cond_rows.append({
                "Gaz": g,
                "Durum 1 (Normal)": f"≤ {lims[0]}",
                "Durum 2 (Dikkat)": f"{lims[0]+1} – {lims[1]}",
                "Durum 3 (Uyarı)": f"{lims[1]+1} – {lims[2]}",
                "Durum 4 (Tehlike)": f"> {lims[2]}"
            })
        st.dataframe(pd.DataFrame(cond_rows), width="stretch", hide_index=True)

    with tab3:
        st.markdown("#### Parquet Veri Tabanı Dışa Aktarma (Yedekleme)")
        st.caption("Tüm trafo envanterini ve numune geçmişini CSV formatında indirebilirsiniz.")

        df_tr = get_transformers_df()
        df_sm = get_samples_df()

        c1, c2 = st.columns(2)
        with c1:
            csv_tr = df_tr.to_csv(index=False).encode("utf-8")
            st.download_button(
                "📥 Trafolar Listesini İndir (CSV)",
                data=csv_tr,
                file_name="dga_transformers_backup.csv",
                mime="text/csv",
                width="stretch"
            )
        with c2:
            csv_sm = df_sm.to_csv(index=False).encode("utf-8")
            st.download_button(
                "📥 Numuneler Listesini İndir (CSV)",
                data=csv_sm,
                file_name="dga_samples_backup.csv",
                mime="text/csv",
                width="stretch"
            )
