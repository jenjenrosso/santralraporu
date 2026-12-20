"""
EPİAŞ Şeffaflık — Gerçekleşen Üretim Analiz Portalı
Borusan EnBW Enerji — Santral İşletme & Operasyon Modülü

2013'ten günümüze kadar EPİAŞ Şeffaflık Platformu'ndan çekilen resmi saatlik üretim verilerini
tablo, etkileşimli grafikler, hibrit santral (Saros RES+GES) ayrışımı ve Excel/CSV dışa aktarım ile sunar.
"""

import io
import math
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CENTRAL_PARQUET_FILE = PROJECT_ROOT / "data" / "ortak" / "epias_realtime_generation.parquet"


@st.cache_resource(max_entries=1, ttl=3600, show_spinner=False)
def _load_epias_data_cached(file_mtime: float) -> pd.DataFrame:
    """Merkezi EPİAŞ Parquet dosyasını kopyasız salt-okunur önbelleğe alarak anında yükler.
    file_mtime değiştiğinde (arka plan :15 güncellemesi sonrası) max_entries=1 sayesinde eski
    DataFrame RAM'den düşürülerek yeni veri anında yüklenir."""
    _ = file_mtime
    if not CENTRAL_PARQUET_FILE.exists():
        return pd.DataFrame()
    try:
        df = pd.read_parquet(CENTRAL_PARQUET_FILE)
        df["Timestamp"] = pd.to_datetime(df["Timestamp"])
        df["Date"] = df["Timestamp"].dt.date
        df["Year"] = df["Timestamp"].dt.year
        df["Month"] = df["Timestamp"].dt.month
        df["Hour"] = df["Timestamp"].dt.hour
        return df
    except Exception as e:
        st.error(f"EPİAŞ veri dosyası okunamadı: {e}")
        return pd.DataFrame()


def _get_central_parquet_mtime() -> float:
    if not CENTRAL_PARQUET_FILE.exists():
        return 0.0
    try:
        return CENTRAL_PARQUET_FILE.stat().st_mtime
    except OSError:
        return 0.0


def load_epias_data() -> pd.DataFrame:
    if not CENTRAL_PARQUET_FILE.exists():
        return pd.DataFrame()
    return _load_epias_data_cached(_get_central_parquet_mtime())


@st.fragment(run_every="60s")
def _render_epias_sync_status_strip(last_ts_str: Optional[str], row_count: int, loaded_mtime: float) -> None:
    """Yalnızca durum satırını 60 sn'de bir hafifçe günceller; arka plan :15 sync yeni
    Parquet yazdığında sayfayı tek seferlik tazeleyerek yeni veriyi ekrana getirir."""
    from services.auto_sync_scheduler import get_next_epias_sync_info

    cur_mtime = _get_central_parquet_mtime()
    if loaded_mtime > 0 and cur_mtime > 0 and abs(cur_mtime - loaded_mtime) > 1e-3:
        st.rerun(scope="app")

    sync_info = get_next_epias_sync_info()
    next_sync_txt = sync_info.get("caption_text", "")
    if last_ts_str:
        st.caption(
            f"🕒 Son kayıtlı EPİAŞ verisi: **{last_ts_str}** · "
            f"Toplam **{row_count:,}** saatlik kayıt · {next_sync_txt}"
        )
    else:
        st.caption(f"🕒 Henüz EPİAŞ verisi indirilmemiş. · {next_sync_txt}")


def render_metric_card(title: str, value: str, subtext: str, badge: str = "", border_color: str = "#007BC0"):
    """Kurumsal şık KPI kartı üretir."""
    badge_html = (
        f'<span style="background: #f1f5f9; color: #334155; font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 12px;">{badge}</span>'
        if badge
        else ""
    )
    html = (
        f'<div style="background: #ffffff; border: 1px solid #e2e8f0; border-top: 4px solid {border_color}; '
        f'border-radius: 10px; padding: 14px 18px; box-shadow: 0 2px 8px rgba(0,0,0,0.04); height: 100%;">'
        f'<div style="display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 6px;">'
        f'<span style="font-size: 12px; font-weight: 700; color: #64748b; text-transform: uppercase; letter-spacing: 0.5px;">{title}</span>'
        f'{badge_html}'
        f'</div>'
        f'<div style="font-size: 24px; font-weight: 800; color: #0f172a; margin-bottom: 4px;">{value}</div>'
        f'<div style="font-size: 12px; color: #64748b;">{subtext}</div>'
        f'</div>'
    )
    st.markdown(html, unsafe_allow_html=True)


def format_mwh(val: float) -> str:
    if abs(val) >= 1_000_000:
        return f"{val / 1_000_000:,.2f} TWh".replace(",", "X").replace(".", ",").replace("X", ".")
    elif abs(val) >= 1_000:
        return f"{val / 1_000:,.1f} GWh".replace(",", "X").replace(".", ",").replace("X", ".")
    else:
        return f"{val:,.1f} MWh".replace(",", "X").replace(".", ",").replace("X", ".")


def render():
    """Sayfa ana render fonksiyonu."""
    # 1. Başlık Banner
    st.markdown("""
    <div style="background: linear-gradient(135deg, #0F2D59 0%, #1e3a8a 100%); padding: 20px 24px; border-radius: 12px; border-left: 5px solid #F47B20; margin-bottom: 22px; box-shadow: 0 4px 16px rgba(15,45,89,0.12);">
        <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;">
            <div>
                <h2 style="color: #ffffff; margin: 0; font-size: 22px; font-weight: 800; display: flex; align-items: center; gap: 8px;">
                    ⚡ EPİAŞ Şeffaflık — Gerçekleşen Üretim Portalı
                </h2>
                <p style="color: #cbd5e1; margin: 4px 0 0 0; font-size: 13.5px;">
                    EPİAŞ Şeffaflık Platformu 2.0 üzerinden çekilen saatlik gerçekleşen üretim verileri (2013 – Günümüz)
                </p>
            </div>
            <div style="display: flex; align-items: center; gap: 8px;">
                <span style="background: rgba(16, 185, 129, 0.18); color: #34d399; border: 1px solid rgba(52, 211, 153, 0.4); padding: 5px 14px; border-radius: 20px; font-size: 12px; font-weight: 700;">
                    🟢 EPİAŞ Şeffaflık Verisi (Saatlik)
                </span>
            </div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    df_raw = load_epias_data()
    from utils.role_manager import (
        filter_df_by_authorized_plants as _f_epias,
        has_all_plants_access as _haa_epias,
    )
    can_see_all = bool(_haa_epias())
    df_raw = _f_epias(df_raw, "Plant_Key")

    try:
        from utils.role_manager import can_view_financial_ptf as _cv_epias

        if bool(_cv_epias()):
            from views.components.upload_overlay import render_pending_action_result_modal as _render_ptf_epias

            _render_ptf_epias("_ptf_fetch_modal_result", dialog_title="PTF & Döviz Kuru Veri Güncelleme", close_key="btn_close_ptf_fetch_modal")
    except Exception:
        pass

    # Tek tıkla EPİAŞ Artırımlı Güncelleme Barı
    sync_notice = st.session_state.pop("epias_sync_notice", None)
    if sync_notice:
        n_level, n_msg = sync_notice
        if n_level == "success":
            st.success(f"✅ {n_msg}")
        elif n_level == "info":
            st.info(f"ℹ️ {n_msg}")
        else:
            st.warning(f"⚠️ {n_msg}")

    from services.auto_sync_scheduler import record_source_sync_timestamp
    _loaded_mtime = _get_central_parquet_mtime()
    _last_ts_str = df_raw["Timestamp"].max().strftime("%d.%m.%Y %H:%M") if not df_raw.empty else None

    c_sync_info, c_sync_btn = st.columns([3.8, 1.2])
    with c_sync_info:
        _render_epias_sync_status_strip(_last_ts_str, len(df_raw), _loaded_mtime)
    with c_sync_btn:
        if st.button("🔄 EPİAŞ Verilerini Güncelle", type="primary", width="stretch", key="btn_epias_sync_recent"):
            from services.epias_service import sync_epias_recent_data
            with st.status("⏳ EPİAŞ Şeffaflık API'den güncel veriler çekiliyor...", expanded=True) as status_box:
                def _on_prog(i, tot, pname):
                    status_box.write(f"📡 ({i}/{tot}) `{pname}` verileri çekiliyor...")
                try:
                    res = sync_epias_recent_data(progress_cb=_on_prog)
                    _load_epias_data_cached.clear()
                    try:
                        from utils.role_manager import can_update_financial_ptf as _cu_ptf_step

                        if bool(_cu_ptf_step()):
                            from views.components.upload_overlay import render_upload_overlay as _ru_ptf_s, set_action_result_modal as _set_ptf_s
                            from services.ptf_service import format_ptf_update_modal_payload as _fmt_s, update_ptf_incremental as _upd_s

                            _ov_s = st.empty()
                            try:
                                _ru_ptf_s(
                                    _ov_s,
                                    "⏳ PTF ve Döviz Kuru Verileri Çekiliyor...",
                                    "EPİAŞ Şeffaflık Platformu üzerinden saatlik PTF (TL / USD / EUR) verileri çekiliyor ve veritabanına kaydediliyor...",
                                )
                                _r_s = _upd_s()
                                _a, _b, _c = _fmt_s(_r_s)
                                _set_ptf_s("_ptf_fetch_modal_result", _a, _b, detail=_c)
                            except Exception as _ex_s:
                                _set_ptf_s(
                                    "_ptf_fetch_modal_result",
                                    "error",
                                    "PTF ve Kur Verileri Çekilemedi",
                                    detail=f"Beklenmeyen hata: `{_ex_s}`",
                                )
                            finally:
                                try:
                                    _ov_s.empty()
                                except Exception:
                                    pass
                    except Exception:
                        pass
                    record_source_sync_timestamp(
                        "epias",
                        {
                            "ok": len(res.get("errors") or []) == 0,
                            "updated": bool(res.get("updated")),
                            "rows_added": int(res.get("rows_added", 0) or 0),
                            "message": str(res.get("message", "")),
                        },
                    )
                    if res.get("updated"):
                        status_box.update(label="✅ EPİAŞ verileri güncellendi!", state="complete", expanded=False)
                        st.session_state["epias_sync_notice"] = ("success", res.get("message", "Güncellendi."))
                    else:
                        status_box.update(label="ℹ️ Güncelleme tamamlandı", state="complete", expanded=False)
                        st.session_state["epias_sync_notice"] = ("info", res.get("message", "Veriler zaten güncel."))
                    st.rerun()
                except Exception as exc:
                    status_box.update(label="❌ EPİAŞ güncellemesi başarısız", state="error", expanded=True)
                    st.error(f"EPİAŞ senkronizasyon hatası: {exc}")

    try:
        from utils.role_manager import can_update_financial_ptf as _cu_ptf_btn

        if bool(_cu_ptf_btn()):
            try:
                from services.ptf_service import load_ptf_hourly as _lp_btn

                _dfp_btn = _lp_btn()
                _last_btn = (str(__import__("pandas").to_datetime(_dfp_btn["ts"]).max())[:10] if _dfp_btn is not None and not getattr(_dfp_btn, "empty", True) else None)
            except Exception:
                _last_btn = None
            _tip_btn = f"Son PTF verisi: {_last_btn}" if _last_btn else "Saatlik PTF verisini günceller"
            if st.button("💲 PTF & Kur Güncelle", key="epias_ptf_fetch_btn", help=_tip_btn):
                _ov_b = st.empty()
                try:
                    from views.components.upload_overlay import render_upload_overlay as _ru_b, set_action_result_modal as _set_b
                    from services.ptf_service import format_ptf_update_modal_payload as _fmt_b, update_ptf_incremental as _upd_b

                    _ru_b(
                        _ov_b,
                        "⏳ PTF ve Döviz Kuru Verileri Çekiliyor...",
                        "EPİAŞ Şeffaflık Platformu üzerinden saatlik PTF (TL / USD / EUR) verileri çekiliyor ve veritabanına kaydediliyor...",
                    )
                    _r_b = _upd_b()
                    _a_b, _b_b, _c_b = _fmt_b(_r_b)
                    _set_b("_ptf_fetch_modal_result", _a_b, _b_b, detail=_c_b)
                except Exception as _ex_b:
                    try:
                        from views.components.upload_overlay import set_action_result_modal as _set_be

                        _set_be(
                            "_ptf_fetch_modal_result",
                            "error",
                            "PTF ve Kur Verileri Çekilemedi",
                            detail=f"Beklenmeyen hata: `{_ex_b}`",
                        )
                    except Exception:
                        pass
                finally:
                    try:
                        _ov_b.empty()
                    except Exception:
                        pass
                st.rerun()
    except Exception:
        pass

    if df_raw.empty:
        st.warning("⚠️ Henüz EPİAŞ gerçekleşen üretim verisi bulunamadı veya `data/ortak/epias_realtime_generation.parquet` dosyası mevcut değil.")
        st.info("Yukarıdaki **🔄 EPİAŞ Verilerini Güncelle** butonuna basarak verileri çekebilirsiniz.")
        return

    # 2. Üst Kontrol & Filtreleme Barı
    with st.container():
        col_f1, col_f2, col_f3, col_f4 = st.columns([2.5, 2.5, 1.8, 1.8])

        # Santral Listesi
        all_plants = sorted(df_raw["Plant_Key"].unique().tolist())
        with col_f1:
            plant_options = ["Tüm Borusan EnBW Portföyü"] + all_plants if can_see_all else all_plants
            if not plant_options:
                st.warning("Yetkili olduğunuz santral bulunamadı.")
                return
            selected_plant_option = st.selectbox(
                "🏢 Santral Seçimi:",
                options=plant_options,
                index=0,
                disabled=(not can_see_all and len(plant_options) <= 1),
                key="epias_filter_plant"
            )

        # Tarih Aralığı Ön Ayarları
        min_date_available = df_raw["Date"].min()
        max_date_available = df_raw["Date"].max()

        with col_f2:
            preset = st.selectbox(
                "📅 Tarih Hızlı Filtresi:",
                options=[
                    "Son 30 Gün",
                    "Son 7 Gün",
                    "Bu Yıl (2026)",
                    "Son 1 Yıl",
                    "Son 3 Yıl (2024-2026)",
                    "Tüm Geçmiş (2013-2026)",
                    "Özel Tarih Aralığı..."
                ],
                index=0,
                key="epias_date_preset"
            )

        # Hızlı filtreye göre başlangıç/bitiş belirle
        today = max_date_available
        if preset == "Son 7 Gün":
            def_start = max(min_date_available, today - timedelta(days=7))
            def_end = today
        elif preset == "Son 30 Gün":
            def_start = max(min_date_available, today - timedelta(days=30))
            def_end = today
        elif preset == "Bu Yıl (2026)":
            def_start = date(2026, 1, 1)
            def_end = today
        elif preset == "Son 1 Yıl":
            def_start = max(min_date_available, today - timedelta(days=365))
            def_end = today
        elif preset == "Son 3 Yıl (2024-2026)":
            def_start = date(2024, 1, 1)
            def_end = today
        elif preset == "Tüm Geçmiş (2013-2026)":
            def_start = min_date_available
            def_end = today
        else:
            def_start = max(min_date_available, today - timedelta(days=30))
            def_end = today

        # Hızlı filtre veya mevcut en yeni EPİAŞ tarihi değiştiğinde tarih kutularını senkronize et
        _range_sig = (preset, max_date_available)
        if preset != "Özel Tarih Aralığı..." and st.session_state.get("_epias_range_sig") != _range_sig:
            st.session_state["epias_start_date"] = def_start
            st.session_state["epias_end_date"] = def_end
            st.session_state["_epias_range_sig"] = _range_sig
        else:
            if "epias_start_date" not in st.session_state:
                st.session_state["epias_start_date"] = def_start
            if "epias_end_date" not in st.session_state:
                st.session_state["epias_end_date"] = def_end
            # Sınır dışına taşma koruması
            if st.session_state["epias_start_date"] < min_date_available or st.session_state["epias_start_date"] > max_date_available:
                st.session_state["epias_start_date"] = def_start
            if st.session_state["epias_end_date"] < min_date_available or st.session_state["epias_end_date"] > max_date_available:
                st.session_state["epias_end_date"] = def_end

        with col_f3:
            start_date_input = st.date_input(
                "Başlangıç Tarihi:",
                min_value=min_date_available,
                max_value=max_date_available,
                key="epias_start_date"
            )

        with col_f4:
            end_date_input = st.date_input(
                "Bitiş Tarihi:",
                min_value=min_date_available,
                max_value=max_date_available,
                key="epias_end_date"
            )

    # 3. Veri Filtreleme (1.4M satırı tam kopyalamadan doğrudan dilimleme)
    df_filtered = df_raw
    if selected_plant_option != "Tüm Borusan EnBW Portföyü":
        df_filtered = df_filtered[df_filtered["Plant_Key"] == selected_plant_option]

    df_filtered = df_filtered[
        (df_filtered["Date"] >= start_date_input) &
        (df_filtered["Date"] <= end_date_input)
    ]

    if df_filtered.empty:
        st.warning("Seçilen tarih ve santral kriterlerine uygun veri bulunamadı.")
        return

    # 4. KPI Metrik Kartları
    tot_gen = df_filtered["Generation_MWh"].sum()
    tot_wind = df_filtered["Wind_MWh"].sum()
    tot_solar = df_filtered["Solar_MWh"].sum()
    tot_hydro = df_filtered["Hydro_MWh"].sum()
    days_count = max(1, (end_date_input - start_date_input).days + 1)
    avg_daily = tot_gen / days_count

    max_hourly_val = df_filtered["Generation_MWh"].max()
    max_hourly_row = df_filtered[df_filtered["Generation_MWh"] == max_hourly_val].iloc[0] if max_hourly_val > 0 else None

    wind_pct = (tot_wind / tot_gen * 100) if tot_gen > 0 else 0
    solar_pct = (tot_solar / tot_gen * 100) if tot_gen > 0 else 0
    hydro_pct = (tot_hydro / tot_gen * 100) if tot_gen > 0 else 0

    col_m1, col_m2, col_m3, col_m4 = st.columns(4)
    with col_m1:
        render_metric_card(
            title="Toplam Gerçekleşen Üretim",
            value=format_mwh(tot_gen),
            subtext=f"{days_count:,} günlük seçili dönem",
            badge=f"{len(df_filtered):,} saat kaydı",
            border_color="#007BC0"
        )
    with col_m2:
        render_metric_card(
            title="Günlük Ortalama Üretim",
            value=f"{avg_daily:,.1f} MWh/gün",
            subtext=f"Ortalama saatlik: {tot_gen / max(1, len(df_filtered)):,.1f} MWh",
            badge="Günlük Verim",
            border_color="#10b981"
        )
    with col_m3:
        render_metric_card(
            title="Kaynak Kırılım Oranı",
            value=f"💨 %{wind_pct:.1f} Rüzgar",
            subtext=f"☀️ %{solar_pct:.1f} Güneş | 💧 %{hydro_pct:.1f} Hidro",
            badge=f"{format_mwh(tot_solar)} GES" if tot_solar > 0 else "Portföy Dağılımı",
            border_color="#F47B20"
        )
    with col_m4:
        if max_hourly_row is not None:
            peak_time_str = max_hourly_row['Timestamp'].strftime('%d.%m.%Y %H:00')
            peak_plant_str = max_hourly_row['EPIAS_Plant_Name']
            render_metric_card(
                title="Pik Saatlik Üretim",
                value=f"{max_hourly_val:,.1f} MWh/s",
                subtext=f"{peak_time_str} ({peak_plant_str})",
                badge="Maksimum Saat",
                border_color="#7e22ce"
            )
        else:
            render_metric_card("Pik Saatlik Üretim", "0 MWh", "Kayıt yok", border_color="#7e22ce")

    st.markdown("<div style='margin-bottom: 20px;'></div>", unsafe_allow_html=True)

    # 5. Yatay Sekmeli Detay Görünümü (yalnızca aktif sekme çalışır)
    from theme import render_horizontal_tabs as _epias_htabs
    _epias_tab_labels = [
        "📈 Üretim Zaman Serisi & Kırılım",
        "🏢 Santral Karşılaştırma Matrisi",
        "⏰ 24 Saatlik Üretim Profili",
        "☀️ Saros Hibrit (RES + GES) Analizi",
        "📋 Veri Tablosu & Excel Aktarımı",
    ]
    _active_epias_tab = _epias_htabs(_epias_tab_labels, key="epias_active_tab")
    st.markdown("<div style='margin-bottom: 10px;'></div>", unsafe_allow_html=True)

    # -------------------------------------------------------------
    # SEKME 1: Zaman Serisi Üretim Grafiği
    # -------------------------------------------------------------
    if _active_epias_tab == _epias_tab_labels[0]:
        st.markdown("#### 📊 Gerçekleşen Üretim Akışı")
        col_t1, col_t2 = st.columns([1.4, 2.6])
        with col_t2:
            agg_type = st.radio(
                "Gruplama / Çözünürlük:",
                options=["Günlük Toplam", "Saatlik Detay", "Aylık Toplam"],
                index=0,
                horizontal=True,
                key="epias_agg_radio"
            )

        # Gruplama Mantığı
        _plot_downsample_note = None
        if agg_type == "Saatlik Detay":
            _detail_n = len(df_filtered)
            _detail_step = int(math.ceil(_detail_n / 5000.0)) if _detail_n > 5000 else 1
            if _detail_step > 1:
                # Yalnızca Plotly grafiği için seyreltme; tablo ve Excel indirmeleri tam df_filtered kullanır
                df_plot = df_filtered.iloc[::_detail_step].copy()
                _plot_downsample_note = (
                    f"ℹ️ Grafik performansı için saatlik detay serisi **{_detail_n:,}** satırdan "
                    f"**{len(df_plot):,}** noktaya seyreltildi (her {_detail_step}. kayıt gösteriliyor; "
                    "veri tablosu ve Excel/CSV indirmeleri tam veriyi içerir)."
                )
            else:
                df_plot = df_filtered.copy()
            df_plot["Plot_Time"] = df_plot["Timestamp"]
            x_title = "Saat"
        elif agg_type == "Aylık Toplam":
            df_plot = df_filtered.copy()
            df_plot["Plot_Time"] = df_plot["Timestamp"].dt.to_period("M").dt.to_timestamp()
            df_plot = df_plot.groupby(["Plot_Time", "Plant_Key"])[["Generation_MWh", "Wind_MWh", "Solar_MWh", "Hydro_MWh"]].sum().reset_index()
            x_title = "Ay"
        else:  # Günlük
            df_plot = df_filtered.copy()
            df_plot["Plot_Time"] = pd.to_datetime(df_plot["Date"])
            df_plot = df_plot.groupby(["Plot_Time", "Plant_Key"])[["Generation_MWh", "Wind_MWh", "Solar_MWh", "Hydro_MWh"]].sum().reset_index()
            x_title = "Gün"

        fig_ts = go.Figure()

        if selected_plant_option == "Tüm Borusan EnBW Portföyü":
            # Kaynak bazlı Yığılmış Alan (Stacked Area) Grafiği
            df_source = df_plot.groupby("Plot_Time")[["Wind_MWh", "Solar_MWh", "Hydro_MWh", "Generation_MWh"]].sum().reset_index()

            fig_ts.add_trace(go.Scatter(
                x=df_source["Plot_Time"],
                y=df_source["Wind_MWh"],
                name="Rüzgar (RES)",
                mode="lines",
                stackgroup="one",
                line=dict(width=0.5, color="#007BC0"),
                fillcolor="rgba(0, 123, 192, 0.65)",
                hovertemplate="<b>Rüzgar:</b> %{y:,.1f} MWh<extra></extra>"
            ))
            if df_source["Solar_MWh"].sum() > 0:
                fig_ts.add_trace(go.Scatter(
                    x=df_source["Plot_Time"],
                    y=df_source["Solar_MWh"],
                    name="Güneş (Saros GES)",
                    mode="lines",
                    stackgroup="one",
                    line=dict(width=0.5, color="#F47B20"),
                    fillcolor="rgba(244, 123, 32, 0.75)",
                    hovertemplate="<b>Güneş (GES):</b> %{y:,.1f} MWh<extra></extra>"
                ))
            if df_source["Hydro_MWh"].sum() > 0:
                fig_ts.add_trace(go.Scatter(
                    x=df_source["Plot_Time"],
                    y=df_source["Hydro_MWh"],
                    name="Hidro (HES)",
                    mode="lines",
                    stackgroup="one",
                    line=dict(width=0.5, color="#06B6D4"),
                    fillcolor="rgba(6, 182, 212, 0.65)",
                    hovertemplate="<b>Hidro (HES):</b> %{y:,.1f} MWh<extra></extra>"
                ))
            # Toplam çizgi göstergesi
            fig_ts.add_trace(go.Scatter(
                x=df_source["Plot_Time"],
                y=df_source["Generation_MWh"],
                name="Toplam Gerçekleşen",
                mode="lines",
                line=dict(width=2, color="#0F2D59", dash="solid"),
                hovertemplate="<b>Toplam:</b> %{y:,.1f} MWh<extra></extra>"
            ))
        else:
            # Tek santral seçiliyse: Kaynak kırılımı
            if df_plot["Solar_MWh"].sum() > 0:
                # Hibrit ise
                fig_ts.add_trace(go.Scatter(
                    x=df_plot["Plot_Time"],
                    y=df_plot["Wind_MWh"],
                    name="Rüzgar (RES)",
                    mode="lines",
                    stackgroup="one",
                    fillcolor="rgba(0, 123, 192, 0.65)",
                    line=dict(width=1, color="#007BC0"),
                    hovertemplate="<b>Rüzgar:</b> %{y:,.1f} MWh<extra></extra>"
                ))
                fig_ts.add_trace(go.Scatter(
                    x=df_plot["Plot_Time"],
                    y=df_plot["Solar_MWh"],
                    name="Güneş (GES)",
                    mode="lines",
                    stackgroup="one",
                    fillcolor="rgba(244, 123, 32, 0.75)",
                    line=dict(width=1, color="#F47B20"),
                    hovertemplate="<b>Güneş:</b> %{y:,.1f} MWh<extra></extra>"
                ))
            else:
                fig_ts.add_trace(go.Scatter(
                    x=df_plot["Plot_Time"],
                    y=df_plot["Generation_MWh"],
                    name="Üretim (MWh)",
                    mode="lines",
                    fill="tozeroy",
                    fillcolor="rgba(0, 123, 192, 0.2)",
                    line=dict(width=2, color="#007BC0"),
                    hovertemplate="<b>Üretim:</b> %{y:,.1f} MWh<extra></extra>"
                ))

        fig_ts.update_layout(
            height=430,
            margin=dict(l=20, r=20, t=30, b=20),
            hovermode="x unified",
            xaxis=dict(title=x_title, showgrid=True, gridcolor="#f1f5f9"),
            yaxis=dict(title="Üretim (MWh)", showgrid=True, gridcolor="#f1f5f9"),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            plot_bgcolor="#ffffff",
            paper_bgcolor="#ffffff"
        )
        st.plotly_chart(fig_ts, width="stretch")
        if _plot_downsample_note:
            st.info(_plot_downsample_note)

    # -------------------------------------------------------------
    # SEKME 2: Santral Karşılaştırma Matrisi
    # -------------------------------------------------------------
    elif _active_epias_tab == _epias_tab_labels[1]:
        st.markdown("#### 🏢 Santral Bazlı Toplam Üretim Sıralaması")
        plant_summary = df_filtered.groupby("Plant_Key").agg(
            Toplam_GWh=("Generation_MWh", lambda s: s.sum() / 1000),
            Ruzgar_GWh=("Wind_MWh", lambda s: s.sum() / 1000),
            Gunes_GWh=("Solar_MWh", lambda s: s.sum() / 1000),
            Hidro_GWh=("Hydro_MWh", lambda s: s.sum() / 1000),
            Saat_Sayisi=("Generation_MWh", "count")
        ).reset_index().sort_values("Toplam_GWh", ascending=True)

        fig_bar = go.Figure()
        fig_bar.add_trace(go.Bar(
            y=plant_summary["Plant_Key"],
            x=plant_summary["Ruzgar_GWh"],
            name="Rüzgar (RES)",
            orientation="h",
            marker=dict(color="#007BC0"),
            hovertemplate="%{y}<br>Rüzgar: %{x:,.1f} GWh<extra></extra>"
        ))
        if plant_summary["Gunes_GWh"].sum() > 0:
            fig_bar.add_trace(go.Bar(
                y=plant_summary["Plant_Key"],
                x=plant_summary["Gunes_GWh"],
                name="Güneş (GES)",
                orientation="h",
                marker=dict(color="#F47B20"),
                hovertemplate="%{y}<br>Güneş: %{x:,.1f} GWh<extra></extra>"
            ))
        if plant_summary["Hidro_GWh"].sum() > 0:
            fig_bar.add_trace(go.Bar(
                y=plant_summary["Plant_Key"],
                x=plant_summary["Hidro_GWh"],
                name="Hidro (HES)",
                orientation="h",
                marker=dict(color="#06B6D4"),
                hovertemplate="%{y}<br>Hidro: %{x:,.1f} GWh<extra></extra>"
            ))

        fig_bar.update_layout(
            barmode="stack",
            height=480,
            margin=dict(l=20, r=20, t=30, b=20),
            xaxis=dict(title="Toplam Üretim (GWh)", showgrid=True, gridcolor="#f1f5f9"),
            yaxis=dict(title=""),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            plot_bgcolor="#ffffff",
            paper_bgcolor="#ffffff"
        )
        st.plotly_chart(fig_bar, width="stretch")

    # -------------------------------------------------------------
    # SEKME 3: 24 Saatlik Üretim Profili
    # -------------------------------------------------------------
    elif _active_epias_tab == _epias_tab_labels[2]:
        st.markdown("#### ⏰ Gün İçi 24 Saatlik Ortalama Üretim Deseni (00:00 - 23:00)")
        st.caption("Bu grafik, günün hangi saatlerinde rüzgar ve güneş üretiminin yoğunlaştığını ortaya koyar.")

        diurnal = df_filtered.groupby("Hour").agg(
            Ortalama_Toplam=("Generation_MWh", "mean"),
            Ortalama_Ruzgar=("Wind_MWh", "mean"),
            Ortalama_Gunes=("Solar_MWh", "mean"),
            Ortalama_Hidro=("Hydro_MWh", "mean")
        ).reset_index()

        fig_diurnal = go.Figure()
        fig_diurnal.add_trace(go.Scatter(
            x=diurnal["Hour"],
            y=diurnal["Ortalama_Ruzgar"],
            name="Ortalama Rüzgar (MWh)",
            mode="lines+markers",
            line=dict(color="#007BC0", width=2.5),
            marker=dict(size=6),
            hovertemplate="Saat %{x}:00<br>Rüzgar: %{y:.2f} MWh<extra></extra>"
        ))
        if diurnal["Ortalama_Gunes"].sum() > 0:
            fig_diurnal.add_trace(go.Scatter(
                x=diurnal["Hour"],
                y=diurnal["Ortalama_Gunes"],
                name="Ortalama Güneş (MWh)",
                mode="lines+markers",
                line=dict(color="#F47B20", width=2.5),
                marker=dict(size=6),
                hovertemplate="Saat %{x}:00<br>Güneş: %{y:.2f} MWh<extra></extra>"
            ))
        if diurnal["Ortalama_Hidro"].sum() > 0:
            fig_diurnal.add_trace(go.Scatter(
                x=diurnal["Hour"],
                y=diurnal["Ortalama_Hidro"],
                name="Ortalama Hidro (MWh)",
                mode="lines+markers",
                line=dict(color="#06B6D4", width=2.5),
                marker=dict(size=6),
                hovertemplate="Saat %{x}:00<br>Hidro: %{y:.2f} MWh<extra></extra>"
            ))
        fig_diurnal.add_trace(go.Scatter(
            x=diurnal["Hour"],
            y=diurnal["Ortalama_Toplam"],
            name="Toplam Ortalama",
            mode="lines",
            line=dict(color="#0F2D59", width=3, dash="dot"),
            hovertemplate="Saat %{x}:00<br>Toplam: %{y:.2f} MWh<extra></extra>"
        ))

        fig_diurnal.update_layout(
            height=400,
            margin=dict(l=20, r=20, t=30, b=20),
            xaxis=dict(
                title="Günün Saati (00:00 - 23:00)",
                tickmode="linear",
                tick0=0,
                dtick=1,
                showgrid=True,
                gridcolor="#f1f5f9"
            ),
            yaxis=dict(title="Ortalama Saatlik Üretim (MWh)", showgrid=True, gridcolor="#f1f5f9"),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            plot_bgcolor="#ffffff",
            paper_bgcolor="#ffffff"
        )
        st.plotly_chart(fig_diurnal, width="stretch")

    # -------------------------------------------------------------
    # SEKME 4: Saros Hibrit RES + GES Özel İnceleme
    # -------------------------------------------------------------
    elif _active_epias_tab == _epias_tab_labels[3]:
        st.markdown("#### ☀️ Saros Hibrit Santrali (RES + Yardımcı Kaynak GES) Analizi")
        df_saros = df_raw[df_raw["Plant_Key"] == "9 - Saros WPP"].copy()

        if df_saros.empty:
            st.info("Saros santraline ait veri bulunamadı.")
        else:
            df_saros_period = df_saros[
                (df_saros["Date"] >= start_date_input) &
                (df_saros["Date"] <= end_date_input)
            ]
            s_wind = df_saros_period["Wind_MWh"].sum()
            s_solar = df_saros_period["Solar_MWh"].sum()
            s_tot = df_saros_period["Generation_MWh"].sum()

            col_s1, col_s2, col_s3 = st.columns(3)
            with col_s1:
                render_metric_card("Saros Rüzgar (RES)", format_mwh(s_wind), f"Pay: %{(s_wind/max(1, s_tot))*100:.1f}", border_color="#007BC0")
            with col_s2:
                render_metric_card("Saros Güneş (GES)", format_mwh(s_solar), f"Pay: %{(s_solar/max(1, s_tot))*100:.1f}", border_color="#F47B20")
            with col_s3:
                render_metric_card("Saros Toplam Üretim", format_mwh(s_tot), f"{len(df_saros_period):,} saatlik kayıt", border_color="#10b981")

            st.markdown("<div style='margin-bottom: 15px;'></div>", unsafe_allow_html=True)

            # Saros Günlük Yığılmış Bar
            df_saros_daily = df_saros_period.groupby("Date")[["Wind_MWh", "Solar_MWh"]].sum().reset_index()
            fig_saros = go.Figure()
            fig_saros.add_trace(go.Bar(
                x=df_saros_daily["Date"],
                y=df_saros_daily["Wind_MWh"],
                name="Rüzgar (RES)",
                marker=dict(color="#007BC0"),
                hovertemplate="%{x}<br>Rüzgar: %{y:,.1f} MWh<extra></extra>"
            ))
            fig_saros.add_trace(go.Bar(
                x=df_saros_daily["Date"],
                y=df_saros_daily["Solar_MWh"],
                name="Güneş (GES)",
                marker=dict(color="#F47B20"),
                hovertemplate="%{x}<br>Güneş: %{y:,.1f} MWh<extra></extra>"
            ))
            fig_saros.update_layout(
                barmode="stack",
                height=400,
                title=dict(text="Saros Günlük RES vs GES Üretim Paylaşımı (MWh)", y=0.96, x=0.0, xanchor="left"),
                margin=dict(l=20, r=20, t=72, b=20),
                xaxis=dict(title="Tarih", showgrid=True, gridcolor="#f1f5f9"),
                yaxis=dict(title="Günlük Üretim (MWh)", showgrid=True, gridcolor="#f1f5f9"),
                legend=dict(orientation="h", yanchor="bottom", y=1.03, xanchor="right", x=1),
                plot_bgcolor="#ffffff",
                paper_bgcolor="#ffffff"
            )
            st.plotly_chart(fig_saros, width="stretch")

    # -------------------------------------------------------------
    # SEKME 5: Veri Tablosu & Excel/CSV Dışa Aktarımı
    # -------------------------------------------------------------
    elif _active_epias_tab == _epias_tab_labels[4]:
        st.markdown("#### 📋 Saatlik Kayıtlar ve Dışa Aktarım")
        st.caption(f"Seçilen kriterlere göre filtrelenmiş toplam **{len(df_filtered):,}** kayıt listelenmektedir.")

        # Tablo Gösterimi İçin Formatlı DataFrame
        df_table = df_filtered[[
            "Timestamp", "Plant_Key", "EPIAS_Plant_Name", "Plant_Type",
            "Generation_MWh", "Wind_MWh", "Solar_MWh", "Hydro_MWh"
        ]].copy().sort_values("Timestamp", ascending=False)

        col_d1, col_d2, col_d3 = st.columns([2, 1, 1])

        # CSV İndirme (yalnızca bu sekme açıkken)
        with col_d2:
            csv_data = df_table.to_csv(index=False).encode('utf-8-sig')
            st.download_button(
                label="📥 CSV Olarak İndir (.csv)",
                data=csv_data,
                file_name=f"epias_uretim_{start_date_input}_{end_date_input}.csv",
                mime="text/csv",
                width="stretch"
            )

        # Excel İndirme (İsteğe bağlı / Lazy — her yenilemede 100k satır openpyxl yazılmaz)
        with col_d3:
            _ep_xl_sig = (
                int(len(df_table)),
                str(start_date_input),
                str(end_date_input),
                round(float(df_table["Generation_MWh"].sum()), 2) if not df_table.empty else 0.0,
            )
            _ep_xl_ready = st.session_state.get("_epias_xlsx_payload")
            if _ep_xl_ready is not None and _ep_xl_ready[0] == _ep_xl_sig:
                st.download_button(
                    label="📊 Excel Olarak İndir (.xlsx)",
                    data=_ep_xl_ready[1],
                    file_name=f"epias_uretim_{start_date_input}_{end_date_input}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    width="stretch",
                    key="btn_epias_xlsx_dl",
                )
            elif st.button("📊 Excel Dosyasını Hazırla", width="stretch", key="btn_epias_xlsx_prep"):
                with st.spinner("Excel dosyası hazırlanıyor..."):
                    excel_buffer = io.BytesIO()
                    df_export = df_table.head(100_000).copy()
                    for col in df_export.select_dtypes(include=["datetimetz"]).columns:
                        df_export[col] = df_export[col].dt.tz_localize(None)
                    with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
                        df_export.to_excel(writer, index=False, sheet_name="EPİAŞ_Üretim")
                    st.session_state["_epias_xlsx_payload"] = (_ep_xl_sig, excel_buffer.getvalue())
                st.rerun()

        # Ekranda Gösterilen Tablo
        st.dataframe(
            df_table.head(1000),
            width="stretch",
            height=450,
            column_config={
                "Timestamp": st.column_config.DatetimeColumn("Tarih & Saat", format="DD.MM.YYYY HH:00"),
                "Plant_Key": st.column_config.TextColumn("Santral Kodu"),
                "EPIAS_Plant_Name": st.column_config.TextColumn("EPİAŞ Santral Adı"),
                "Plant_Type": st.column_config.TextColumn("Tip"),
                "Generation_MWh": st.column_config.NumberColumn("Toplam Üretim (MWh)", format="%.2f"),
                "Wind_MWh": st.column_config.NumberColumn("Rüzgar (MWh)", format="%.2f"),
                "Solar_MWh": st.column_config.NumberColumn("Güneş (MWh)", format="%.2f"),
                "Hydro_MWh": st.column_config.NumberColumn("Hidro (MWh)", format="%.2f")
            }
        )
        if len(df_table) > 1000:
            st.caption(f"*(Performans koruması için ilk 1.000 satır gösterilmektedir. Tüm {len(df_table):,} satırı Excel veya CSV olarak indirebilirsiniz).*")
