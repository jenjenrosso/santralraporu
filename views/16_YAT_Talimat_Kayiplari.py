"""
YAT Talimat Kayıpları — TEİAŞ Yük Atma Talimatı / Enerji Ticareti Kısıntı Takibi
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

Veri kaynağı: `data/ortak/Talimat Kaynaklı Üretim Kayıpları (2).xlsx`
Bu Excel, saatlik kısıntı kayıplarını taşır. Uygulama Excel'i doğrudan okumaz;
`scripts/build_yat_parquet.py` ile zengin bir parquet'a dönüştürülür
(`data/ortak/curtailment_intervals.parquet`) ve buradan okunur.

Sayfa gösterdiği içerik:
1) KPI kartları — toplam talimat kaybı (MWh), talimat süresi (saat), etkilenen santral
2) Aylık / santral bazlı kayıp grafikleri
3) Talimat türü dağılımı (YAT / YAL / Enerji Ticareti)
4) Saatlik kayıp detay tablosu + CSV/Excel dışa aktarım
5) "Excel'den Parquet'e Yenile" butonu (yeni talimat satırlarını sisteme alır)
"""
import datetime
import io
import logging
import os
import sys

import pandas as pd
import streamlit as st

from theme import inject_corporate_css, render_page_header, render_section_header, render_metric_card
from config.data_paths import oku_ortak
from services.curtailment_service import load_reconciled_curtailment_dataframe, clear_curtailment_caches

from utils.date_filter_store import resolve_global_date_range

logger = logging.getLogger(__name__)

inject_corporate_css()

render_page_header(
    "YAT Talimat Kayıpları",
    "TEİAŞ Yük Atma Talimatı ve enerji ticareti kısıntılarının saatlik kayıp takibi",
    "⚡",
)

PARQUET_AD = "curtailment_intervals.parquet"
EXCEL_AD = "Talimat Kaynaklı Üretim Kayıpları (2).xlsx"

# Parquet'te olması beklenen kanonik kolonlar (yeniden üretilmiş zengin sürüm).
ZENGIN_KOLONLAR = ["saatlik_kayip_mwh", "kgup_mwh", "talimat_turu", "talimat_suresi_saat"]


def _yat_verisi():
    """YAT parquet'ini majör duruş çakışma uzlaştırmasıyla (mtime önbellekli) okur."""
    yol = str(oku_ortak(PARQUET_AD))
    if not os.path.exists(yol):
        return None
    try:
        df = load_reconciled_curtailment_dataframe()
    except Exception as exc:
        logger.warning("YAT parquet okunamadı: %s", exc)
        return None
    if df is None or df.empty:
        return None
    from utils.role_manager import has_all_plants_access
    _u = st.session_state.get("user") or {}
    if not has_all_plants_access(_u.get("role", ""), _u.get("plant", "")) and "sheet_name" in df.columns:
        _up = str(_u.get("plant") or "").strip().lower()
        _short = _up.split(" - ")[-1].replace(" wpp", "").strip()
        if _short:
            df = df[df["sheet_name"].astype(str).str.lower().str.contains(_short, na=False)].copy()
    return df


def _excel_parquet_yenile():
    """Excel'i parquet'e dönüştürür (kullanıcı tetikler)."""
    kok = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = os.path.join(kok, "scripts", "build_yat_parquet.py")
    if not os.path.exists(script):
        return False, f"Dönüştürücü bulunamadı: {script}"
    if kok not in sys.path:
        sys.path.insert(0, kok)
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_yat_builder", script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        tum, _hedef = mod.excel_parquet_uret(mod.Path(oku_ortak(EXCEL_AD)), dry_run=False)
        clear_curtailment_caches()
        return True, f"{len(tum)} satır parquet'a aktarıldı."
    except Exception as exc:
        logger.exception("YAT parquet yenileme hatası")
        return False, f"Hata: {exc}"


df = _yat_verisi()

# ---------------------------------------------------------------- kaynak durumu
if df is None:
    st.error("❌ YAT talimat verisi bulunamadı. `data/ortak/" + PARQUET_AD + "` okunamadı.")
    st.info("Excel dosyasını parquet'a dönüştürmek için aşağıdaki butonu kullanın veya "
            "terminalden çalıştırın:\n\n"
            "```\npython scripts/build_yat_parquet.py\n```")
    if st.button("🔄 Excel'den Parquet'e Aktar", type="primary", key="btn_yat_ilk"):
        with st.spinner("Excel okunuyor ve parquet'a yazılıyor..."):
            basarili, mesaj = _excel_parquet_yenile()
        if basarili:
            st.success("✅ " + mesaj)
            st.cache_data.clear()
            st.rerun()
        else:
            st.error("❌ " + mesaj)
    st.stop()

zengin = all(k in df.columns for k in ZENGIN_KOLONLAR)
if not zengin:
    st.warning(
        "⚠️ Parquet'te kayıp değerleri (SAATLIK KAYIP, KGÜP) bulunmuyor — yalnızca zaman aralıkları var. "
        "Aşağıdaki butonla Excel'den yeniden üretin.",
        icon="⚠️",
    )

# ------------------------------------------------------------------- filtreler
# SSOT: tarih aralığı YALNIZCA sol menüdeki global filtreden gelir
# (`global_date_picker` veya `global_start_date`/`global_end_date`).
# Bu sayfada mükerrer `st.date_input` YOKTUR; global filtre değişince
# aşağıdaki aralık aynen uyar (veri sınırlarına kırpma yapılmaz).
min_t = df["start_dt"].min().date()
max_t = df["start_dt"].max().date()
start_d, end_d = resolve_global_date_range(st.session_state, min_t, max_t)
with st.expander("🔎 Filtreler", expanded=True):
    c1, c2, c3 = st.columns([2.6, 1.5, 1.7])

    santraller = sorted([s for s in df["sheet_name"].dropna().unique()])
    with c1:
        sec_santral = st.multiselect(
            "Santral:", santraller, default=santraller,
            key="yat_sel_santral",
        )
    with c2:
        turler = ["Tümü"]
        if "talimat_turu" in df.columns:
            turler += sorted([t for t in df["talimat_turu"].dropna().unique() if str(t).strip()])
        sec_tur = st.selectbox("Talimat Türü:", turler, key="yat_sel_tur")
    with c3:
        hesap_modu = st.selectbox(
            "Kayıp Hesap Modu:",
            ["Net (Majör + Normal Arıza Düşülmüş)", "Net (Yalnızca Majör Düşülmüş)", "Brüt (Ham Kayıt)"],
            index=0,
            key="yat_hesap_modu",
            help="Net mod: Aynı saatte aktif majör/normal arıza duruşundaki türbinlerin payını (SCADA → MW Oranı) düşerek mükerrer sayımı önler.",
        )

kaynak_yolu = str(oku_ortak(EXCEL_AD))
with st.expander("ℹ️ Veri Kaynağı"):
    st.markdown(
        f"- **Excel:** `{kaynak_yolu}`\n"
        f"- **Parquet:** `{oku_ortak(PARQUET_AD)}` "
        f"({os.path.getsize(str(oku_ortak(PARQUET_AD))) / 1024:.1f} KB)\n"
        f"- **Kapsam:** {df['start_dt'].min():%d.%m.%Y} → {df['start_dt'].max():%d.%m.%Y} | "
        f"{len(df)} saatlik kayıt | {df['sheet_name'].nunique()} santral\n"
        f"- Yenileme: `python scripts/build_yat_parquet.py` (yedek alır, geriye dönük uyumludur)"
    )
    if st.button("🔄 Excel'den Parquet'e Yenile", key="btn_yat_yenile"):
        with st.spinner("Excel okunuyor..."):
            basarili, mesaj = _excel_parquet_yenile()
        if basarili:
            st.success("✅ " + mesaj)
            st.cache_data.clear()
            st.rerun()
        else:
            st.error("❌ " + mesaj)

# ------------------------------------------------------------------- filtrele
k = df.copy()
if sec_santral:
    k = k[k["sheet_name"].isin(sec_santral)]
if start_d is not None and end_d is not None:
    _b = pd.Timestamp(start_d)
    _s = pd.Timestamp(end_d) + pd.Timedelta(days=1)
    k = k[(k["start_dt"] >= _b) & (k["start_dt"] < _s)]
if sec_tur != "Tümü" and "talimat_turu" in k.columns:
    k = k[k["talimat_turu"].astype(str) == sec_tur]

if k.empty:
    try:
        _aralik_bilgi = f" ({start_d:%d.%m.%Y} – {end_d:%d.%m.%Y})"
    except Exception:
        _aralik_bilgi = ""
    st.warning(f"Seçilen filtrelere ve tarih aralığına{_aralik_bilgi} uyan talimat kaydı bulunamadı.")
    st.stop()

# ------------------------------------------------------------------------ KPI
mode_net_tam = hesap_modu.startswith("Net (Majör + Normal")
mode_net_major = hesap_modu.startswith("Net (Yalnızca Majör")
has_reconciled = (
    ("net_talimat_kayip_mwh" in k.columns)
    and ("major_cakisma_dusum_mwh" in k.columns)
)
has_routine = "net_tam_talimat_kayip_mwh" in k.columns and "ariza_cakisma_dusum_mwh" in k.columns
if mode_net_tam and has_routine:
    kayip_col = "net_tam_talimat_kayip_mwh"
elif mode_net_major and has_reconciled:
    kayip_col = "net_talimat_kayip_mwh"
elif has_reconciled and "saatlik_kayip_mwh" in k.columns:
    kayip_col = "saatlik_kayip_mwh"
else:
    kayip_col = "saatlik_kayip_mwh" if "saatlik_kayip_mwh" in k.columns else None
sure_col = "talimat_suresi_saat" if "talimat_suresi_saat" in k.columns else None

toplam_brut = float(k["saatlik_kayip_mwh"].fillna(0).sum()) if "saatlik_kayip_mwh" in k.columns else 0.0
toplam_dusum = float(k["major_cakisma_dusum_mwh"].fillna(0).sum()) if has_reconciled else 0.0
toplam_ariza_dusum = float(k["ariza_cakisma_dusum_mwh"].fillna(0).sum()) if has_routine else 0.0
toplam_net_major = float(k["net_talimat_kayip_mwh"].fillna(0).sum()) if has_reconciled else toplam_brut
toplam_net_tam = float(k["net_tam_talimat_kayip_mwh"].fillna(0).sum()) if has_routine else toplam_net_major
if mode_net_tam and has_routine:
    toplam_kayip, _lbl = toplam_net_tam, "Net Talimat Kaybı (Tam)"
elif mode_net_major and has_reconciled:
    toplam_kayip, _lbl = toplam_net_major, "Net Talimat Kaybı (Majör)"
else:
    toplam_kayip, _lbl = toplam_brut, "Brüt Talimat Kaybı"
toplam_saat = float(k[sure_col].fillna(0).sum()) if sure_col else 0.0
etkilenen = int(k["sheet_name"].nunique())

# Fiziksel limit anomali uyarısı (veriyi gizlice değiştirmez; sadece uyarır)
try:
    from services.curtailment_major_reconciler import detect_curtailment_capacity_anomalies
    _anoms = detect_curtailment_capacity_anomalies(k)
except Exception:
    _anoms = None
if _anoms is not None and not _anoms.empty:
    _a_ornek = "; ".join(
        f"{r['sheet_name']} {pd.Timestamp(r['start_dt']):%d.%m.%Y %H:%M} "
        f"({r['saatlik_kayip_mwh']:,.1f} MWh > eşik {r['esik_mwh']:,.1f} MWh)"
        for _, r in _anoms.head(5).iterrows()
    )
    st.warning(
        f"⚠️ **Fiziksel Limit Uyarısı:** Seçili aralıkta kurulu gücü aşan **{len(_anoms)}** şüpheli "
        f"talimat kaydı var (örn. kWh→MWh birim hatası olabilir): {_a_ornek}. "
        f"Bu kayıtlar gizlenmedi; Excel kaynağını düzeltip parquet'i yenileyin."
    )

k1, k2, k3, k4, k5 = st.columns(5)
with k1:
    _sub = f"MWh (Brüt: {toplam_brut:,.1f})" if (toplam_kayip != toplam_brut and (toplam_dusum > 0 or toplam_ariza_dusum > 0)) else "MWh"
    render_metric_card(_lbl, f"{toplam_kayip:,.1f}", _sub, "red" if toplam_kayip > 0 else "green")
with k2:
    _ov_cnt = int((k["major_cakisma_dusum_mwh"].fillna(0) > 0).sum()) if has_reconciled else 0
    render_metric_card("Majör Çakışma Düşümü", f"-{toplam_dusum:,.1f}", f"MWh ({_ov_cnt:,} saatlik kayıt)", "orange" if toplam_dusum > 0 else "green")
with k3:
    _ar_cnt = int((k["ariza_cakisma_dusum_mwh"].fillna(0) > 0).sum()) if has_routine else 0
    render_metric_card("Normal Arıza / Bakım Düşümü", f"-{toplam_ariza_dusum:,.1f}", f"MWh ({_ar_cnt:,} saatlik kayıt)", "orange" if toplam_ariza_dusum > 0 else "green")
with k4:
    render_metric_card("Toplam Talimat Süresi", f"{toplam_saat:,.0f}", "saat", "blue")
with k5:
    render_metric_card("Kapsam", f"{etkilenen} Santral", f"{len(k):,} saatlik kayıt", "purple")

if has_reconciled and (toplam_dusum > 0 or toplam_ariza_dusum > 0):
    _sc_cnt = int((k["major_hesap_yontemi"] == "SCADA").sum())
    _mw_cnt = int((k["major_hesap_yontemi"] == "MW Oranı").sum())
    _mx_cnt = int((k["major_hesap_yontemi"] == "SCADA + MW Oranı").sum())
    _ariza_bilgi = (
        f"Normal arıza/bakım çakışmasından **{toplam_ariza_dusum:,.1f} MWh** "
        f"({_ar_cnt:,} kayıt) düşüldü; "
        if has_routine and toplam_ariza_dusum > 0 else ""
    )
    st.info(
        f"🛡️ **Mükerrer Kayıp Koruması Aktif:** Seçili aralıkta **{_ov_cnt:,}** talimat kaydında aktif majör komponent duruşu tespit edildi. "
        f"Brüt **{toplam_brut:,.1f} MWh** talimat kaybından **{toplam_dusum:,.1f} MWh** majör çakışma payı düşülerek "
        f"**Net (Majör) {toplam_net_major:,.1f} MWh** hesaplandı {_ariza_bilgi}"
        f"**Net (Tam) {toplam_net_tam:,.1f} MWh** "
        f"*(Yöntem dağılımı — SCADA+Güç Eğrisi: {_sc_cnt:,}, MW Oranı: {_mw_cnt:,}, Hibrit: {_mx_cnt:,}). "
        f"Henüz `event.parquet` yüklenmemiş en güncel günlerde yalnızca Majör düşümü uygulanır.*"
    )

# --------------------------------------------------------------- santral kırılım
render_section_header("📊 Santral Bazlı Kayıp")
import plotly.express as px
import plotly.graph_objects as go

if kayip_col:
    g = k.groupby("sheet_name").agg(
        kayip_mwh=(kayip_col, "sum"),
        sure_saat=(sure_col, "sum") if sure_col else (kayip_col, "size"),
        adet=(kayip_col, "size"),
    ).sort_values("kayip_mwh", ascending=False).reset_index()

    fig1 = px.bar(
        g, x="sheet_name", y="kayip_mwh",
        hover_data={"sure_saat": ":.0f", "adet": True},
        labels={"sheet_name": "Santral", "kayip_mwh": "Talimat Kaybı (MWh)"},
        color="kayip_mwh", color_continuous_scale="Reds",
    )
    fig1.update_layout(height=340, margin=dict(t=10, b=10, l=10, r=10),
                       xaxis_title=None, showlegend=False)
    st.plotly_chart(fig1, width="stretch")

    # Aylık dağılım (stacked: santral bazında)
    k2m = k.copy()
    k2m["ay"] = k2m["start_dt"].dt.to_period("M").astype(str)
    ay_g = k2m.pivot_table(index="ay", columns="sheet_name", values=kayip_col,
                            aggfunc="sum", fill_value=0).reset_index()
    if not ay_g.empty:
        fig2 = px.bar(ay_g, x="ay", y=[c for c in ay_g.columns if c != "ay"],
                      labels={"ay": "Ay", "value": "Kayıp (MWh)", "variable": "Santral"})
        fig2.update_layout(height=380, barmode="stack", margin=dict(t=10, b=10, l=10, r=10),
                            xaxis_title=None)
        st.plotly_chart(fig2, width="stretch")

    # Talimat türü dağılımı
    if "talimat_turu" in k.columns:
        tur_g = k.groupby("talimat_turu").agg(
            kayip_mwh=(kayip_col, "sum"), adet=(kayip_col, "size")
        ).sort_values("kayip_mwh", ascending=False).reset_index()
        if not tur_g.empty and tur_g["kayip_mwh"].sum() > 0:
            fig3 = px.pie(tur_g, names="talimat_turu", values="kayip_mwh",
                          hole=0.45,
                          labels={"talimat_turu": "Talimat Türü", "kayip_mwh": "Kayıp (MWh)"})
            fig3.update_layout(height=340, margin=dict(t=10, b=10, l=10, r=10))
            st.plotly_chart(fig3, width="stretch")

    # Günlük trend
    gun_g = k.copy()
    gun_g["gun"] = gun_g["start_dt"].dt.normalize()
    gun_df = gun_g.groupby("gun").agg(kayip_mwh=(kayip_col, "sum")).reset_index()
    if not gun_df.empty:
        fig4 = px.line(gun_df, x="gun", y="kayip_mwh",
                       labels={"gun": "Tarih", "kayip_mwh": "Günlük Talimat Kaybı (MWh)"},
                       markers=True)
        fig4.update_layout(height=300, margin=dict(t=10, b=10, l=10, r=10))
        st.plotly_chart(fig4, width="stretch")

# ------------------------------------------------------------------- detay tablo
render_section_header("📋 Saatlik Talimat Kayıp Detayı")

goster = k.copy()
goster["Tarih"] = goster["start_dt"].dt.strftime("%d.%m.%Y")
goster["Başlangıç"] = goster["start_dt"].dt.strftime("%H:%M")
goster["Bitiş"] = goster["end_dt"].dt.strftime("%H:%M")
kolonlar = ["sheet_name", "Tarih", "Başlangıç", "Bitiş"]
for kaynak, etiket in (("kgup_mwh", "KGÜP (MWh)"), ("yat_talimati_mwh", "YAT Talimatı (MWh)"),
                       ("yal_talimati_mwh", "YAL Talimatı (MWh)"),
                       ("enerji_ticaret_curtailment_mwh", "Enerji Ticareti (MWh)"),
                       ("possıble_power_mwh", "Possible Power Brüt (MW)"),
                       ("possible_power_mwh", "Possible Power Brüt (MW)"),
                       ("emre_amade_possible_mw", "Emre Amade Possible (MW)"),
                       ("talimat_suresi_saat", "Talimat Süresi (saat)"),
                       ("saatlik_kayip_mwh", "Brüt Kayıp (MWh)"),
                       ("major_cakisma_dusum_mwh", "Majör Düşüm (MWh)"),
                       ("net_talimat_kayip_mwh", "Net Kayıp (MWh)"),
                       ("ariza_cakisma_dusum_mwh", "Normal Arıza Düşüm (MWh)"),
                       ("net_tam_talimat_kayip_mwh", "Net Kayıp (Tam, MWh)"),
                       ("ariza_aktif_turbinler", "Çakışan Arıza Türbinleri"),
                       ("major_aktif_turbinler", "Çakışan Majör Türbinler"),
                       ("major_hesap_yontemi", "Hesap Yöntemi"),
                       ("talimat_turu", "Talimat Türü"),
                       ("yat_kgup_orani", "Yat/KGÜP"),
                       ("uyari", "Uyarı")):
    if kaynak in goster.columns and etiket not in goster.columns:
        goster[etiket] = goster[kaynak]

sira = ["sheet_name", "Tarih", "Başlangıç", "Bitiş", "Talimat Türü", "KGÜP (MWh)",
        "YAT Talimatı (MWh)", "YAL Talimatı (MWh)", "Enerji Ticareti (MWh)",
        "Possible Power Brüt (MW)", "Emre Amade Possible (MW)", "Talimat Süresi (saat)",
        "Brüt Kayıp (MWh)", "Majör Düşüm (MWh)", "Net Kayıp (MWh)",
        "Normal Arıza Düşüm (MWh)", "Net Kayıp (Tam, MWh)",
        "Çakışan Majör Türbinler", "Çakışan Arıza Türbinleri", "Hesap Yöntemi", "Yat/KGÜP", "Uyarı"]
var = [c for c in sira if c in goster.columns]
goster = goster[var].rename(columns={"sheet_name": "Santral"})

st.dataframe(
    goster, width="stretch", hide_index=True,
    column_config={
        "Brüt Kayıp (MWh)": st.column_config.NumberColumn(format="%.2f"),
        "Majör Düşüm (MWh)": st.column_config.NumberColumn(format="%.2f"),
        "Net Kayıp (MWh)": st.column_config.NumberColumn(format="%.2f"),
        "Normal Arıza Düşüm (MWh)": st.column_config.NumberColumn(format="%.2f"),
        "Net Kayıp (Tam, MWh)": st.column_config.NumberColumn(format="%.2f"),
        "KGÜP (MWh)": st.column_config.NumberColumn(format="%.2f"),
        "Talimat Süresi (saat)": st.column_config.NumberColumn(format="%.2f"),
        "Possible Power Brüt (MW)": st.column_config.NumberColumn(format="%.2f"),
        "Emre Amade Possible (MW)": st.column_config.NumberColumn(format="%.2f"),
    },
)

# ---------------------------------------------------------------------- dışa aktar
st.markdown("---")
c_e1, c_e2 = st.columns([1, 1])
with c_e1:
    st.download_button(
        "⬇️ CSV İndir", goster.to_csv(index=False).encode("utf-8-sig"),
        file_name=f"yat_talimat_kayiplari_{datetime.date.today():%Y%m%d}.csv",
        mime="text/csv", width="stretch", key="btn_yat_csv",
    )
with c_e2:
    try:
        _xl_buf = io.BytesIO()
        with pd.ExcelWriter(_xl_buf, engine="openpyxl") as _w:
            goster.to_excel(_w, index=False, sheet_name="YAT_Talimat_Kayiplari")
        st.download_button(
            "⬇️ Excel İndir", _xl_buf.getvalue(),
            file_name=f"yat_talimat_kayiplari_{datetime.date.today():%Y%m%d}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch", key="btn_yat_xlsx",
        )
    except Exception as exc:
        st.caption(f"Excel dışa aktarımı yapılamadı: {exc}")

st.caption(
    "ℹ️ Kaynak: TEİAŞ YAT / enerji ticareti kısıntı kayıpları Excel'i. "
    "Parquet yenilemesi yapıldığında `load_curtailment_intervals` hot-path'i de "
    "aynı dosyadan beslenir (geriye dönük uyumlu)."
)
