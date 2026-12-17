# -*- coding: utf-8 -*-
"""
Saatlik Emre Amadelik — 3. Sekme: EA Strateji Simülatörü & Günlük Enerji Bilançosu
=================================================================================
- Modüler UI bileşeni: Hesaplama mantığı tamamen `calculators/hourly_availability.py`,
  veri yükleme ve önbellekleme ise `services/hourly_availability_service.py` içindedir.
- Sabunlama yok: Veri kapsamı eksikleri, `GÖP EA > %100` bozuk saatleri ve gündüz GES
  bulutlanma sızıntısı kullanıcıya şeffaf biçimde uyarılır.
"""
from __future__ import annotations

import datetime
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from calculators.hourly_availability import (
    analyze_ea_schedule_profile,
    compute_daily_energy_balance,
    simulate_gop_ea_strategy,
)
from services.hourly_availability_service import (
    build_forecast_error_analysis,
    load_daily_losses_for_plant,
)
from ui.styles.theme import render_metric_card, render_section_header


def render_strategy_and_balance_tab(
    sel_plant: str,
    df_hourly: pd.DataFrame,
    end_d: datetime.date,
) -> None:
    """3. Sekme: GÖP EA Strateji Simülatörü (Backtest) + Günlük %100 Potansiyel Enerji Bilançosu."""
    render_section_header("🎯 GÖP EA Strateji Simülatörü & Günlük Enerji Bilançosu")

    has_fc = (
        df_hourly is not None
        and not df_hourly.empty
        and "GÖP Tahmin (MWh)" in df_hourly.columns
        and pd.to_numeric(df_hourly["GÖP Tahmin (MWh)"], errors="coerce").notna().any()
    )
    if not has_fc:
        st.info(
            "📤 Bu sekmeyi kullanmak için yukarıdan içinde **`GÖP Tahmin (MWh)`** sütunu bulunan "
            "Excel/CSV dosyasını yükleyin."
        )
        return

    _safe_p = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in sel_plant).strip("_")

    df_det, _, summary, epias_max = build_forecast_error_analysis(
        sel_plant,
        df_hourly,
        pure_wind_hours_only=False,
    )
    if epias_max is not None and end_d > epias_max:
        st.warning(
            f"⚠️ `{sel_plant}` için EPİAŞ gerçekleşen üretim verisi **{epias_max.strftime('%d.%m.%Y')}** tarihinde bitiyor; "
            f"sonraki saatler değerlendirmeye alınmaz."
        )

    valid_hrs = int(summary.get("valid_hours") or 0)
    if valid_hrs == 0 or df_det is None or df_det.empty:
        st.warning(
            "⚠️ Yüklenen GÖP saatleriyle eşleşen EPİAŞ gerçekleşen üretim verisi bulunamadı."
        )
        return

    rated_mw = summary.get("rated_mw")

    # ═══════════════════════════════════════════════════════════════════════
    # BÖLÜM 1: GERÇEK DURUŞ PROFİLİ (HAFTA İÇİ / HAFTA SONU & SAAT DİLİMLERİ)
    # ═══════════════════════════════════════════════════════════════════════
    st.markdown("### 1️⃣ Gerçek Duruş Profili (Ne Zaman Daha Çok Türbin Duruyor?)")
    prof = analyze_ea_schedule_profile(df_det)
    anom_prof = int(prof.get("anomalous_gop_ea_hours") or 0)
    if anom_prof > 0:
        st.warning(
            f"⚠️ **Veri Koruması:** GÖP EA değeri `%100`'ün üzerinde (veya geçersiz) olan **{anom_prof:,} saat** "
            f"ortalamaları bozmasın diye profil ve simülasyondan dışlandı."
        )

    p1, p2 = st.columns(2)
    with p1:
        st.caption("**Hafta İçi vs. Hafta Sonu**")
        wk_df = prof.get("weekday_df")
        if wk_df is not None and not wk_df.empty:
            st.dataframe(wk_df, width="stretch", hide_index=True)
    with p2:
        st.caption("**Saat Dilimleri (Gece / Mesai / Akşam)**")
        blk_df = prof.get("block_df")
        if blk_df is not None and not blk_df.empty:
            st.dataframe(blk_df, width="stretch", hide_index=True)

    insights = prof.get("insights") or []
    if insights:
        st.info("📌 **Veriye Dayalı Gerçekçi Tespitler:**\n" + "\n".join(f"- {line}" for line in insights))

    st.markdown("---")

    # ═══════════════════════════════════════════════════════════════════════
    # BÖLÜM 2: GÖP EA STRATEJİ SİMÜLATÖRÜ ("YA ŞÖYLE GİRSEYDİK?")
    # ═══════════════════════════════════════════════════════════════════════
    st.markdown("### 2️⃣ GÖP EA Strateji Simülatörü (Ya Farklı Girseydik?)")
    st.caption(
        "Aşağıdaki ayarlarla GÖP'teki planlanan türbin sayısını değiştirip **geçmiş verin üzerinde** test edebilirsin. "
        "Eksi değer (`-0.5` gibi) GÖP'te fazladan türbin düşmek, artı değer (`+0.5`) ise artırmak demektir."
    )

    sc1, sc2, sc3, sc4 = st.columns(4)
    with sc1:
        sim_global = st.number_input(
            "Tüm Saatler (Türbin)",
            min_value=-5.0,
            max_value=3.0,
            value=0.0,
            step=0.25,
            key=f"hsim_glob_{_safe_p}",
            help="Örn. -0.50: Her saatte GÖP'teki türbin sayısından 0.5 türbin düş.",
        )
    with sc2:
        sim_work = st.number_input(
            "Mesai 08–17 Ek (Türbin)",
            min_value=-4.0,
            max_value=2.0,
            value=0.0,
            step=0.25,
            key=f"hsim_work_{_safe_p}",
            help="Sadece 08:00–17:59 mesai/bakım saatlerinde ek türbin düşümü.",
        )
    with sc3:
        sim_night = st.number_input(
            "Gece 00–07 Ek (Türbin)",
            min_value=-4.0,
            max_value=2.0,
            value=0.0,
            step=0.25,
            key=f"hsim_night_{_safe_p}",
            help="Sadece 00:00–07:59 gece saatlerinde ek türbin düşümü (örn. yarasa duruşu).",
        )
    with sc4:
        sim_wknd = st.number_input(
            "Hafta Sonu Ek (Türbin)",
            min_value=-4.0,
            max_value=2.0,
            value=0.0,
            step=0.25,
            key=f"hsim_wknd_{_safe_p}",
            help="Sadece Cumartesi ve Pazar günlerinde ek türbin düşümü.",
        )

    st1, st2 = st.columns([1.3, 1.3])
    with st1:
        sim_major = st.toggle(
            "🔧 Uzun Süreli (Majör) Arızalar GÖP'e Tam Yansıtılsaydı",
            value=False,
            key=f"hsim_maj_{_safe_p}",
            help="Majör arızalı türbinlerin GÖP'te gecikmeden düşüldüğü senaryoyu test eder.",
        )
    with st2:
        sim_excl_yat = st.checkbox(
            "YAT (şebeke kısıntısı) saatlerini simülasyondan dışla",
            value=True,
            key=f"hsim_yat_{_safe_p}",
        )

    sim_res = simulate_gop_ea_strategy(
        df_det=df_det,
        global_delta_turbines=sim_global,
        workhours_delta_turbines=sim_work,
        night_delta_turbines=sim_night,
        weekend_delta_turbines=sim_wknd,
        reflect_major_downtimes=sim_major,
        rated_plant_mw=rated_mw,
        exclude_yat=sim_excl_yat,
    )

    if int(sim_res.get("valid_hours") or 0) > 0:
        ov = sim_res["overall"]
        h1 = sim_res.get("first_half")
        h2 = sim_res.get("second_half")
        red = float(ov["reduction_pct"])
        raw_nmae = ov["raw_nmae_pct"]
        sim_nmae = ov["sim_nmae_pct"]
        raw_bias = float(ov["raw_bias_mwh"])
        sim_bias = float(ov["sim_bias_mwh"])
        raw_under = float(ov["raw_under_pct"])
        sim_under = float(ov["sim_under_pct"])

        m1, m2, m3, m4, m5 = st.columns(5)
        with m1:
            render_metric_card(
                "Mevcut Hata",
                f"%{raw_nmae:.2f}" if pd.notna(raw_nmae) else f"{ov['raw_mae_mwh']:.2f} MWh",
                f"Ort. {ov['raw_mae_mwh']:.2f} MWh/sa ({ov['hours']:,} sa)",
                "red",
                info_text="Hiçbir kural değiştirmeden mevcut GÖP girişleriyle oluşan ortalama tahmin hatasıdır.",
            )
        with m2:
            render_metric_card(
                "Simüle Edilen Hata",
                f"%{sim_nmae:.2f}" if pd.notna(sim_nmae) else f"{ov['sim_mae_mwh']:.2f} MWh",
                f"Ort. {ov['sim_mae_mwh']:.2f} MWh/sa ({red:+.2f}% değişim)",
                "green" if red > 0.3 else ("red" if red < -0.3 else "blue"),
                info_text="Seçtiğin kurallarla GÖP türbin sayısını değiştirseydin oluşacak yeni ortalama tahmin hatasıdır. Artı değişim iyileşmeyi, eksi değişim kötüleşmeyi gösterir.",
            )
        with m3:
            _bias_dir = "Tahmin yüksek (eksik üretim)" if sim_bias > 0.5 else ("Tahmin düşük (fazla üretim)" if sim_bias < -0.5 else "Dengeli")
            render_metric_card(
                "Sapma Yönü (Bias)",
                f"{sim_bias:+.2f} MWh",
                f"Önceki: {raw_bias:+.2f} MWh · {_bias_dir}",
                "orange" if abs(sim_bias) > abs(raw_bias) + 0.3 else "green",
                info_text="Tahmin ile gerçek üretim arasındaki yönlü ortalamadır. Artı (+) ise verdiğin tahminin altında kalıyorsun (eksik üretim), eksi (-) ise tahminin üstünde üretiyorsun demektir.",
            )
        with m4:
            render_metric_card(
                "GÖP Altı Kalan Saat",
                f"%{sim_under:.1f}",
                f"Önceki: %{raw_under:.1f} saat",
                "green" if sim_under < raw_under else "orange",
                info_text="Gerçekleşen üretimin GÖP tahmininin altında kaldığı saatlerin yüzdesidir. Düşük olması eksik üretim (negatif dengesizlik) riskinin azaldığını gösterir.",
            )
        with m5:
            _cons = str(sim_res.get("consistency_label") or "—")
            _split_sub = (
                f"İlk yarı: %{h1['reduction_pct']:+.1f} · İkinci yarı: %{h2['reduction_pct']:+.1f}"
                if (h1 and h2)
                else "Yetersiz dönem uzunluğu"
            )
            _cons_color = "green" if _cons.startswith("Tutarlı İyileşme") else ("red" if _cons.startswith("Tutarlı Kötüleşme") else "orange")
            render_metric_card(
                "Dönem Tutarlılığı",
                _cons.split("(")[0].strip(),
                _split_sub,
                _cons_color,
                info_text="Veri zaman olarak iki eşit yarıya bölünür. Kuralın hem ilk yarıda hem ikinci yarıda hatayı düşürmesi gerekir; sadece tek yarıda işe yarıyorsa tesadüfi (riskli) olabilir.",
            )

        # Normal günler vs. Kriz (büyük duruş) günleri karşılaştırması
        cr = sim_res.get("crisis_stats")
        nr = sim_res.get("normal_stats")
        if cr and nr:
            st.caption(
                f"🔍 **Normal Günler vs. Büyük Duruş Günleri (`|EA Farkı| ≥ 5 puan`, {sim_res['crisis_day_count']} gün):** "
                f"Büyük duruş günlerinde hata `{cr['raw_mae_mwh']:.2f} → {cr['sim_mae_mwh']:.2f} MWh` (**%{cr['reduction_pct']:+.1f}**), "
                f"normal günlerde `{nr['raw_mae_mwh']:.2f} → {nr['sim_mae_mwh']:.2f} MWh` (**%{nr['reduction_pct']:+.1f}**)."
            )

        sim_daily = sim_res.get("daily_df")
        if sim_daily is not None and not sim_daily.empty:
            fig_sim = go.Figure()
            fig_sim.add_trace(
                go.Scatter(
                    x=sim_daily["Gün"],
                    y=sim_daily["Mevcut Hata (MWh)"],
                    mode="lines+markers",
                    name="Mevcut Hata (MWh/sa)",
                    line=dict(color="#ef4444", width=2, dash="dash"),
                )
            )
            fig_sim.add_trace(
                go.Scatter(
                    x=sim_daily["Gün"],
                    y=sim_daily["Simüle Hata (MWh)"],
                    mode="lines+markers",
                    name="Simüle Hata (MWh/sa)",
                    line=dict(color="#16a34a", width=2.5),
                )
            )
            fig_sim.update_layout(
                title=f"{sel_plant} — Günlük Ortalama Hata: Mevcut vs. Simüle Strateji",
                height=340,
                hovermode="x unified",
                yaxis_title="Ortalama Sapma (MWh/sa)",
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
                margin=dict(l=40, r=20, t=55, b=30),
            )
            st.plotly_chart(fig_sim, width="stretch")

    st.markdown("---")

    # ═══════════════════════════════════════════════════════════════════════
    # BÖLÜM 3: GÜNLÜK ENERJİ BİLANÇOSU (YOL 1 — %100 ÇALIŞIRLIK SEVİYESİ)
    # ═══════════════════════════════════════════════════════════════════════
    st.markdown("### 3️⃣ Günlük Enerji Bilançosu (Hiç Arıza Olmasaydı: Tahmin vs. Üretim + Arıza Kaybı)")
    st.info(
        "⚖️ **Neden İki Tarafı %100 Çalışırlık Seviyesine Getiriyoruz?** "
        "GÖP tahmini zaten bazı duruşları baştan düşerek veriliyor (örn. %83 EA). "
        "Gerçekleşen üretime *tüm* arıza kaybını eklediğimizde %100 çalışırlık seviyesine çıktığı için, "
        "adil kıyaslama adına GÖP tahmininin rüzgar kısmını da `÷ GÖP EA` ile %100 seviyesine çekip yan yana koyuyoruz."
    )

    bc1, bc2, bc3 = st.columns([1.3, 1.0, 1.1])
    with bc1:
        bal_excl_ges = st.checkbox(
            "☀️ GES'i Hariç Tut (Yaklaşık RES Bilançosu)",
            value=False,
            key=f"hbal_ges_{_safe_p}",
            help="Sol tarafta (Toplam Tahmin − Gerç. GES) ÷ GÖP EA, sağ tarafta Gerç. RES + RES Arıza Kaybı kullanılır.",
        )
    with bc2:
        bal_excl_yat_days = st.checkbox(
            "YAT olan günleri dışla",
            value=False,
            key=f"hbal_yatd_{_safe_p}",
        )
    with bc3:
        bal_inc_curt = st.checkbox(
            "Sağ tarafa YAT kaybını da ekle",
            value=True,
            disabled=bal_excl_yat_days,
            key=f"hbal_curt_{_safe_p}",
            help="TEİAŞ kısıntısı (YAT) arıza değildir; bilançonun kapanması için sağ tarafa fizik tabanlı YAT kaybı eklenir.",
        )

    if bal_excl_ges:
        st.caption(
            "⚠️ **Şeffaf Not (GES Hariç Yaklaşımı):** GÖP dosyasında rüzgar ve güneş tahmini tek toplam olarak geldiği için, "
            "`Toplam Tahmin − Gerç. GES` formülünde gündüz saatlerindeki **güneş bulutlanma hatası** yaklaşık RES tahmininin içine yansır."
        )

    df_loss, loss_max_d = load_daily_losses_for_plant(sel_plant)
    if df_loss is None or df_loss.empty:
        st.warning(
            f"⚠️ `{sel_plant}` için günlük fizik tabanlı kayıp özeti (`daily_summary.parquet`) bulunamadı; "
            f"enerji bilançosu hesaplanamadı."
        )
        return

    bal_df, bal_meta = compute_daily_energy_balance(
        df_det=df_det,
        df_daily_loss=df_loss,
        rated_plant_mw=rated_mw,
        exclude_yat_days=bal_excl_yat_days,
        exclude_ges=bal_excl_ges,
        include_curtail_loss=bal_inc_curt and (not bal_excl_yat_days),
    )

    # Proaktif veri kapsama & kalite uyarıları
    warns: list[str] = []
    if int(bal_meta.get("missing_loss_days") or 0) > 0 and loss_max_d is not None:
        warns.append(
            f"Günlük arıza kaybı verisi (`daily_summary`) **{loss_max_d.strftime('%d.%m.%Y')}** tarihinde bitiyor; "
            f"sonraki **{bal_meta['missing_loss_days']} gün** sıfır sayılmadı, bilançodan dışlandı."
        )
    if int(bal_meta.get("anomalous_ea_hours") or 0) > 0:
        warns.append(
            f"GÖP EA değeri `%100`'ün üzerinde veya `%10`'un altında olan **{bal_meta['anomalous_ea_hours']:,} saat** "
            f"bölme işlemini bozmasın diye dışlandı."
        )
    if int(bal_meta.get("partial_days_excluded") or 0) > 0:
        warns.append(
            f"22 saatten az geçerli verisi olan **{bal_meta['partial_days_excluded']} eksik gün** 24 saatlik arıza kaybıyla adil kıyas için dışlandı."
        )
    if warns:
        st.warning("⚠️ **Veri Kapsamı & Kalite Notları:** " + " · ".join(warns))

    if bal_df is None or bal_df.empty:
        st.info("Seçili tarih aralığında günlük kayıp verisiyle ortak eşleşen tam gün bulunamadı.")
        return

    b1, b2, b3, b4 = st.columns(4)
    _scope_lbl = "Yaklaşık RES" if bal_excl_ges else "Toplam (RES+GES)"
    with b1:
        render_metric_card(
            f"GÖP %100 Potansiyel ({_scope_lbl})",
            f"{bal_meta['total_gop_pot_100_mwh']:,.0f} MWh",
            f"{bal_meta['valid_days']} ortak tam gün",
            "purple",
            info_text="Hiç türbin arızası olmasaydı (%100 çalışırlıkta) GÖP tahminine göre toplam kaç MWh üretim bekleniyordu?",
        )
    with b2:
        _sub_r = f"Arıza: {bal_meta['total_res_ariza_mwh']:,.0f} MWh"
        if bal_inc_curt and not bal_excl_yat_days:
            _sub_r += f" · YAT: {bal_meta['total_yat_loss_mwh']:,.0f} MWh"
        render_metric_card(
            "Gerç. Üretim + Kayıplar",
            f"{bal_meta['total_gerc_pot_100_mwh']:,.0f} MWh",
            _sub_r,
            "blue",
            info_text="Sahada gerçekleşen üretime o günlerdeki fizik tabanlı RES arıza kayıpları (ve seçiliyse YAT kaybı) eklenerek bulunan %100 çalışırlık toplamıdır.",
        )
    with b3:
        nd = float(bal_meta["net_diff_mwh"])
        nd_pct = bal_meta["net_diff_pct"]
        render_metric_card(
            "Net Bilanço Farkı",
            f"{nd:+,.0f} MWh",
            f"%{nd_pct:+.2f} (GÖP − Gerç.Pot.)" if pd.notna(nd_pct) else "—",
            "green" if (pd.notna(nd_pct) and abs(nd_pct) <= 3.0) else ("orange" if (pd.notna(nd_pct) and abs(nd_pct) <= 7.0) else "red"),
            info_text="İki taraf birbirine ne kadar örtüştü? Sıfıra yakınsa toplamda hava tahmini ile fiziksel enerji bilançosu birbirini tutuyor demektir.",
        )
    with b4:
        d_nmae = bal_meta["daily_nmae_pct"]
        render_metric_card(
            "Günlük Ort. Sapma",
            f"{bal_meta['daily_mae_mwh']:,.1f} MWh/gün",
            f"Günlük NMAE: %{d_nmae:.2f}" if pd.notna(d_nmae) else "—",
            "orange" if (pd.notna(d_nmae) and d_nmae >= 10.0) else "blue",
            info_text="Artı ve eksi günlerin birbirini götürmediği günlük mutlak ortalama farktır. Hava/güç modelinin gün bazındaki saf sapmasını gösterir.",
        )

    fig_bal = go.Figure()
    fig_bal.add_trace(
        go.Bar(
            x=bal_df["Gün"],
            y=bal_df["Gerç. Üretim (MWh)"],
            name="Gerç. Üretim (MWh)",
            marker_color="rgba(37, 99, 235, 0.72)",
        )
    )
    fig_bal.add_trace(
        go.Bar(
            x=bal_df["Gün"],
            y=bal_df["RES Arıza Kaybı (MWh)"],
            name="RES Arıza Kaybı (MWh)",
            marker_color="rgba(239, 68, 68, 0.72)",
        )
    )
    if bal_inc_curt and not bal_excl_yat_days and float(bal_df["YAT Kaybı (MWh)"].sum()) > 0.1:
        fig_bal.add_trace(
            go.Bar(
                x=bal_df["Gün"],
                y=bal_df["YAT Kaybı (MWh)"],
                name="YAT Kaybı (MWh)",
                marker_color="rgba(245, 158, 11, 0.78)",
            )
        )
    fig_bal.add_trace(
        go.Scatter(
            x=bal_df["Gün"],
            y=bal_df["GÖP %100 Potansiyel (MWh)"],
            mode="lines+markers",
            name="GÖP %100 Potansiyel (MWh)",
            line=dict(color="#0f172a", width=2.5),
            marker=dict(size=5),
        )
    )
    fig_bal.update_layout(
        barmode="stack",
        title=f"{sel_plant} — Günlük Enerji Bilançosu ({_scope_lbl})",
        height=390,
        hovermode="x unified",
        yaxis_title="Enerji (MWh/gün)",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
        margin=dict(l=40, r=20, t=55, b=30),
    )
    st.plotly_chart(fig_bal, width="stretch")

    with st.expander("📋 Günlük Enerji Bilançosu Detay Tablosu", expanded=False):
        st.dataframe(bal_df, width="stretch", hide_index=True)
