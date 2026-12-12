"""
Majör Komponent Duruşları — Yönetici Analitik & 2×2 Grafik Panosu
-----------------------------------------------------------------
`master_assets.db` (turbines tablosu) ile otomatik OEM/Model eşleştirmesi yapar,
yönetici filtreleri (Santral, Türbin, Türbin Modeli, Komponent, Kayıt Tipi, Durum, Yıl)
ile 2×2 Plotly grafiklerini ve altındaki tabloyu tek kaynak üzerinden senkronlar.
"""
from __future__ import annotations

import datetime
import math
from typing import Dict, List, Tuple

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from services.major_downtime_service import resolve_effective_end


def _infer_oem_from_model(model: str) -> str:
    m = str(model or "").strip().upper()
    if m.startswith("V") and any(ch.isdigit() for ch in m):
        return "Vestas"
    if m.startswith("GE"):
        return "GE"
    if m.startswith("N1") or "NORDEX" in m:
        return "Nordex"
    if m.startswith("SWT") or "SIEMENS" in m:
        return "Siemens"
    if m.startswith("G9") or "GAMESA" in m:
        return "Gamesa"
    return "Bilinmiyor"


@st.cache_data(ttl=600, show_spinner=False)
def _load_turbine_model_lookup() -> Tuple[
    Dict[Tuple[str, str], Tuple[str, str]],
    Dict[str, Tuple[str, str]],
    Dict[str, int],
    Dict[str, int],
]:
    """
    master_assets.db -> turbines tablosu + turbine_metadata üzerinden:
    1. (plant_id, turbine_code) -> (model, oem)
    2. Tek modelli santraller için plant_id -> (model, oem) fallback (örn. Saros GE5.5)
    3. model -> filodaki toplam türbin sayısı
    4. oem   -> filodaki toplam türbin sayısı
    haritalarını döner.
    """
    model_map: Dict[Tuple[str, str], Tuple[str, str]] = {}
    plant_models: Dict[str, set] = {}
    fleet_counts: Dict[str, int] = {}
    oem_fleet_counts: Dict[str, int] = {}
    try:
        from repositories import master_asset_repo as mrepo
        from services.master_asset_service import ensure_master_assets_seeded
        ensure_master_assets_seeded()
        df_t = mrepo.list_turbines()
        if not df_t.empty:
            for _, row in df_t.iterrows():
                pid = str(row.get("plant_id") or "").strip()
                tcode = str(row.get("turbine_code") or "").strip()
                mdl = str(row.get("model") or "").strip() or "Bilinmiyor"
                oem = str(row.get("oem") or "").strip() or _infer_oem_from_model(mdl)
                if pid and tcode:
                    model_map[(pid, tcode)] = (mdl, oem)
                if pid and mdl != "Bilinmiyor":
                    plant_models.setdefault(pid, set()).add((mdl, oem))
                fleet_counts[mdl] = fleet_counts.get(mdl, 0) + 1
                oem_fleet_counts[oem] = oem_fleet_counts.get(oem, 0) + 1
    except Exception:
        pass

    # Ayrıca turbine_metadata (WTG01..WTGxx) eşleşmesini ekle
    try:
        from data_processor import load_turbine_metadata
        meta_all = load_turbine_metadata() or {}
        for pid, t_dict in meta_all.items():
            if not isinstance(t_dict, dict):
                continue
            for tcode, info in t_dict.items():
                if not isinstance(info, dict):
                    continue
                mdl = str(info.get("model") or "").strip()
                oem = str(info.get("oem") or "").strip() or _infer_oem_from_model(mdl)
                if mdl and (str(pid), str(tcode)) not in model_map:
                    model_map[(str(pid), str(tcode))] = (mdl, oem)
    except Exception:
        pass

    # Tek modelli santraller için kesin fallback (örn. Saros'ta 27/27 GE5.5)
    single_model_plants: Dict[str, Tuple[str, str]] = {
        pid: next(iter(mset))
        for pid, mset in plant_models.items()
        if len(mset) == 1
    }
    return model_map, single_model_plants, fleet_counts, oem_fleet_counts


def enrich_major_downtimes_df(df_all: pd.DataFrame, now_dt: datetime.datetime) -> pd.DataFrame:
    """Majör duruş DataFrame'ini süre, MWh, yıl, türbin modeli ve OEM bilgileriyle zenginleştirir."""
    if df_all.empty:
        return df_all.copy()

    model_map, single_model_plants, _, _ = _load_turbine_model_lookup()
    df = df_all.copy()

    ev_types = []
    is_derate_list = []
    dur_hours = []
    lost_mwhs = []
    years = []
    models = []
    oems = []
    comp_groups = []

    for _, r in df.iterrows():
        ev_t = str(r.get("event_type") or "Tam Duruş").strip()
        is_der = (ev_t == "Güç Kısıtı (Derate)")
        ev_types.append(ev_t)
        is_derate_list.append(is_der)

        s_ts = pd.to_datetime(r["start_ts"], errors="coerce")
        e_ts = resolve_effective_end(r.to_dict(), now_dt=now_dt)
        hrs = max(0.0, (e_ts - s_ts).total_seconds() / 3600.0) if pd.notna(s_ts) else 0.0
        dur_hours.append(hrs)

        m_val = r.get("manual_lost_kwh")
        if pd.notna(m_val):
            lost_mwhs.append(float(m_val) / 1000.0)
        else:
            lost_mwhs.append(float(r.get("computed_lost_kwh") or 0.0) / 1000.0)

        years.append(int(s_ts.year) if pd.notna(s_ts) else 0)

        pid = str(r.get("plant_id") or "").strip()
        tcode = str(r.get("turbine") or "").strip()
        mdl, oem = model_map.get((pid, tcode)) or single_model_plants.get(pid) or ("Bilinmiyor", "Bilinmiyor")
        models.append(mdl)
        oems.append(oem)

        comp_raw = str(r.get("component") or "Diğer").strip()
        comp_groups.append(
            "Diğer Majör Komponent"
            if comp_raw.startswith("Diğer Majör Komponent:")
            else comp_raw
        )

    df["event_type_clean"] = ev_types
    df["is_derate"] = is_derate_list
    df["duration_hours"] = dur_hours
    df["lost_mwh"] = lost_mwhs
    df["year"] = years
    df["turbine_model"] = models
    df["turbine_oem"] = oems
    df["component_group"] = comp_groups
    if "action_type" in df.columns:
        df["action_type_clean"] = df["action_type"].fillna("").astype(str).str.strip()
        df.loc[df["action_type_clean"] == "", "action_type_clean"] = df.loc[df["action_type_clean"] == "", "is_derate"].map(
            {True: "Kısıtlı İşletme (Derate)", False: "Komponent Değişimi"}
        )
    else:
        df["action_type_clean"] = df["is_derate"].map({True: "Kısıtlı İşletme (Derate)", False: "Komponent Değişimi"})
    return df


def _finite_num(value, default=0.0) -> float:
    """Tooltip/customdata için NaN-güvenli sayıya çevirir (NaN/None/inf -> default)."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return float(default)
    return f if math.isfinite(f) else float(default)


def build_oem_donut_payload(df_view: pd.DataFrame, m_col: str, oem_fleet_counts: Dict[str, int], normalize_wtg: bool):
    """OEM donut grafiği için (labels, values, customdata, center_text) üretir (saf, test edilebilir).

    customdata öğeleri her zaman sonlu sayılardır: filo eşleşmesi bulunamazsa
    (`fn <= 0`) grafikteki seçili türbin sayısına düşülür; NaN bilgi asla
    tooltip'e sızmaz.
    """
    s_oem_raw = _agg_series(df_view, "turbine_oem", m_col)
    items: List[Tuple[str, float, int, float]] = []
    for oem_name, raw_v in s_oem_raw.items():
        try:
            fn = int((oem_fleet_counts or {}).get(oem_name, 0) or 0)
        except (TypeError, ValueError):
            fn = 0
        if fn <= 0:
            try:
                fn = int(pd.unique(df_view.loc[df_view["turbine_oem"] == oem_name, "turbine"].astype(str)).size)
            except Exception:
                fn = 0
        rv = _finite_num(raw_v, 0.0)
        pw = (rv / fn) if fn > 0 else rv
        items.append((str(oem_name), rv, int(fn), float(pw)))
    items.sort(key=lambda x: x[3] if normalize_wtg else x[1], reverse=True)
    labels = [x[0] for x in items]
    values = [x[3] if normalize_wtg else x[1] for x in items]
    customdata = [(x[1], x[2], x[3]) for x in items]
    return labels, values, customdata


def build_oem_donut_hovertexts(labels, customdata, m_fmt, m_unit):
    """OEM donut için 1B önceden biçimlendirilmiş hovertext listesi üretir.

    Plotly.js `go.Pie` trace'leri Bar/Scatter'dan farklı olarak 2B
    `customdata[i]` indekslemesini desteklemez (`%{customdata[0]}` tüm diziyi
    alır, sayısal formatlayıcı `NaN` basar). Bu yüzden df02890 standardıyla
    aynı 1B `hovertext` yaklaşımı kullanılır.
    """
    import html as _html

    out = []
    for lbl, cd in zip(list(labels or []), list(customdata or [])):
        try:
            tot = _finite_num(cd[0], 0.0)
            fn = int(cd[1])
            pw = _finite_num(cd[2], 0.0)
        except (TypeError, ValueError, IndexError):
            tot, fn, pw = 0.0, 0, 0.0
        out.append(
            f"<b>{_html.escape(str(lbl))}</b><br>"
            f"Toplam: <b>{tot:{m_fmt}} {m_unit}</b><br>"
            f"Filodaki Türbin: <b>{fn} adet</b><br>"
            f"Türbin Başına: <b>{pw:.2f} {m_unit}/WTG</b>"
        )
    return out


def _metric_spec(metric_label: str) -> Tuple[str, str, str]:
    """(metric_col_or_count, unit_suffix, fmt_str)"""
    if metric_label == "Toplam Süre (Saat)":
        return ("duration_hours", "sa", ",.0f")
    if metric_label == "Kayıp Üretim (MWh)":
        return ("lost_mwh", "MWh", ",.1f")
    return ("_count", "adet", ",.0f")


def _agg_series(df: pd.DataFrame, group_col: str, metric_col: str) -> pd.Series:
    if metric_col == "_count":
        return df.groupby(group_col).size().astype(float)
    return df.groupby(group_col)[metric_col].sum().astype(float)


def _agg_stacked(df: pd.DataFrame, group_col: str, metric_col: str) -> pd.DataFrame:
    if metric_col == "_count":
        piv = df.pivot_table(
            index=group_col,
            columns="event_type_clean",
            values="id",
            aggfunc="count",
            fill_value=0.0,
        )
    else:
        piv = df.pivot_table(
            index=group_col,
            columns="event_type_clean",
            values=metric_col,
            aggfunc="sum",
            fill_value=0.0,
        )
    for col in ("Tam Duruş", "Güç Kısıtı (Derate)"):
        if col not in piv.columns:
            piv[col] = 0.0
    piv["_total"] = piv["Tam Duruş"] + piv["Güç Kısıtı (Derate)"]
    return piv


def render_major_filters_and_charts(df_all: pd.DataFrame, now_dt: datetime.datetime) -> pd.DataFrame:
    """
    Üst yönetici filtre şeridini ve 2×2 Plotly analiz grafiklerini çizer.
    Tablo ile tek kaynak senkronizasyonu için filtrelenmiş zengin DataFrame'i döner.
    """
    if df_all.empty:
        return df_all

    from utils.role_manager import filter_df_by_authorized_plants, has_all_plants_access
    _charts_see_all = bool(has_all_plants_access())
    df_all = filter_df_by_authorized_plants(df_all, "plant_id")

    df_enr = enrich_major_downtimes_df(df_all, now_dt=now_dt)
    if df_enr.empty:
        return df_enr
    _, _, model_fleet_counts, oem_fleet_counts = _load_turbine_model_lookup()

    # ---------- 1. YÖNETİCİ FİLTRE ŞERİDİ ----------
    plants_avail = sorted(df_enr["plant_id"].dropna().unique().tolist())
    models_avail = sorted([m for m in df_enr["turbine_model"].dropna().unique().tolist() if m])
    comps_avail = sorted(df_enr["component_group"].dropna().unique().tolist())
    years_avail = sorted([int(y) for y in df_enr["year"].dropna().unique().tolist() if int(y) > 0], reverse=True)

    f1, f2, f3, f4 = st.columns([1.2, 1.0, 1.2, 1.3])
    with f1:
        if not _charts_see_all and len(plants_avail) <= 1:
            sel_plants = list(plants_avail)
            st.selectbox(
                "🏭 Santral Filtresi:",
                options=plants_avail if plants_avail else ["—"],
                index=0,
                disabled=True,
                key="md_an_flt_plants_locked",
            )
        else:
            sel_plants = st.multiselect(
                "🏭 Santral Filtresi:",
                options=plants_avail,
                default=[],
                placeholder="Tüm Santraller",
                key="md_an_flt_plants",
            )
    with f2:
        # Türbin listesi seçili santrallere göre daralır (örn. Koru T6).
        _turb_base = df_enr
        if sel_plants:
            _turb_base = df_enr[df_enr["plant_id"].isin(sel_plants)]

        def _turb_key(t):
            import re as _re_t
            _m = _re_t.search(r"(\d+)\s*$", str(t))
            return (0, int(_m.group(1)), str(t)) if _m else (1, 0, str(t))

        turbs_avail = sorted(
            {str(t).strip() for t in _turb_base["turbine"].dropna().tolist() if str(t).strip()},
            key=_turb_key,
        )
        sel_turbs = st.multiselect(
            "🔢 Türbin:",
            options=turbs_avail,
            default=[],
            placeholder="Tüm Türbinler",
            key="md_an_flt_turbs",
            help="Örn. T6 (WTG06): yalnızca seçili türbinlerin majör duruşları listelenir.",
        )
        # Bayat seçim (santral değişince listede kalmayan türbin) sessizce düşer.
        sel_turbs = [t for t in (sel_turbs or []) if t in set(turbs_avail)]
    with f3:
        sel_models = st.multiselect(
            "🌀 Türbin Modeli:",
            options=models_avail,
            default=[],
            placeholder="Tüm Modeller",
            key="md_an_flt_models",
        )
    with f4:
        sel_comps = st.multiselect(
            "🔧 Komponent:",
            options=comps_avail,
            default=[],
            placeholder="Tüm Komponentler",
            key="md_an_flt_comps",
        )

    f4, f5, f6, f7 = st.columns([1.0, 1.15, 1.0, 1.0])
    with f4:
        sel_etype = st.selectbox(
            "⚡ Kayıt Tipi:",
            ["Tümü", "Sadece Tam Duruş", "Sadece Güç Kısıtı (Derate)"],
            index=0,
            key="md_an_flt_etype",
        )
    with f5:
        actions_avail = sorted([a for a in df_enr["action_type_clean"].dropna().unique().tolist() if a])
        sel_actions = st.multiselect(
            "🛠️ Müdahale Türü:",
            options=actions_avail,
            default=[],
            placeholder="Tüm Müdahaleler",
            key="md_an_flt_actions",
        )
    with f6:
        sel_status = st.selectbox(
            "📌 Durum:",
            ["Tümü", "Sadece Devam Edenler", "Sadece Tamamlananlar"],
            index=0,
            key="md_an_flt_status",
        )
    with f7:
        sel_years = st.multiselect(
            "📅 Yıl:",
            options=years_avail,
            default=[],
            placeholder="Tüm Yıllar",
            key="md_an_flt_years",
        )

    df_view = df_enr
    if sel_plants:
        df_view = df_view[df_view["plant_id"].isin(sel_plants)]
    if sel_turbs:
        df_view = df_view[df_view["turbine"].astype(str).str.strip().isin(sel_turbs)]
    if sel_models:
        df_view = df_view[df_view["turbine_model"].isin(sel_models)]
    if sel_comps:
        df_view = df_view[df_view["component_group"].isin(sel_comps)]
    if sel_etype == "Sadece Tam Duruş":
        df_view = df_view[~df_view["is_derate"]]
    elif sel_etype == "Sadece Güç Kısıtı (Derate)":
        df_view = df_view[df_view["is_derate"]]
    if sel_actions:
        df_view = df_view[df_view["action_type_clean"].isin(sel_actions)]
    if sel_status == "Sadece Devam Edenler":
        df_view = df_view[df_view["is_ongoing"] == 1]
    elif sel_status == "Sadece Tamamlananlar":
        df_view = df_view[df_view["is_ongoing"] == 0]
    if sel_years:
        df_view = df_view[df_view["year"].isin(sel_years)]

    is_filtered = len(df_view) != len(df_enr)
    if is_filtered:
        f_stop = int((~df_view["is_derate"]).sum())
        f_der = int(df_view["is_derate"].sum())
        f_hrs = float(df_view.loc[~df_view["is_derate"], "duration_hours"].sum())
        f_mwh = float(df_view["lost_mwh"].sum())
        st.caption(
            f"🔎 **Filtreli Özet:** **{len(df_view)}** kayıt "
            f"(🛑 {f_stop} duruş · ⚡ {f_der} kısıtlama) · "
            f"⏱️ Duruş: **{f_hrs:,.1f} sa** · 📉 Kayıp: **{f_mwh:,.1f} MWh**"
        )

    try:
        from views.components.major_downtime_export import render_major_kpi_strip as _render_kpi

        _render_kpi(df_view, now_dt)
    except Exception:
        pass

    if df_view.empty:
        return df_view

    # --- PTF (USD) finansal katman (fail-closed, yalnızca yetkili) ---
    _ptf_major_ok = False
    _df_major_ptf = None
    try:
        from utils.role_manager import can_view_financial_ptf as _cv_mj

        _ptf_major_ok = bool(_cv_mj())
    except Exception:
        _ptf_major_ok = False
    if _ptf_major_ok:
        try:
            from services.ptf_service import load_ptf_hourly as _lp_mj
            from calculators.financial_loss import compute_event_ptf_loss_usd as _ce_mj

            _pdf_mj = _lp_mj()
            if _pdf_mj is not None and not getattr(_pdf_mj, "empty", True):
                _tmp_mj = df_view.copy()
                try:
                    from services.major_downtime_service import resolve_effective_end as _ree_mj
                    import datetime as _dt_mj

                    _tmp_mj["_eff_end_mj"] = _tmp_mj.apply(lambda _r: _ree_mj(_r.to_dict(), now_dt=now_dt), axis=1)
                except Exception:
                    _tmp_mj["_eff_end_mj"] = _tmp_mj.get("start_ts")
                _tmp_mj = _ce_mj(_tmp_mj, _pdf_mj, "lost_mwh", start_col="start_ts", end_col="_eff_end_mj")
                _tmp_mj["PTF_Loss_USD"] = __import__("pandas").to_numeric(_tmp_mj["PTF_Loss_USD"], errors="coerce").fillna(0.0)
                _df_major_ptf = _tmp_mj
            else:
                _ptf_major_ok = False
        except Exception:
            _ptf_major_ok = False
            _df_major_ptf = None
    def _ptf_sum_by(_col):
        try:
            if not _ptf_major_ok or _df_major_ptf is None:
                return {}
            return _df_major_ptf.groupby(_col)["PTF_Loss_USD"].sum().to_dict()
        except Exception:
            return {}

    # ---------- 2. YÖNETİCİ GRAFİK PANOSU (2×2 BAR + 2 DONUT) ----------
    with st.expander("📊 Yönetici Analitik Panosu — Santral, Komponent, Marka/Model & Yıllık Trend", expanded=True):
        ctrl_m1, ctrl_m2 = st.columns([2.2, 1.5])
        with ctrl_m1:
            metric_label = st.radio(
                "Grafik Ölçütü:",
                ["Adet (Hasar Sayısı)", "Toplam Süre (Saat)", "Kayıp Üretim (MWh)"],
                horizontal=True,
                key="md_an_metric_radio",
            )
        with ctrl_m2:
            st.markdown("<div style='margin-top: 24px;'></div>", unsafe_allow_html=True)
            normalize_by_wtg = st.toggle(
                "⚖️ Türbin Sayısına Göre Oranla (Birim / WTG)",
                value=False,
                key="md_an_norm_wtg",
                help="Açıldığında Marka (OEM) ve Türbin Modeli grafikleri filodaki türbin sayısına bölünerek (Hasar/WTG) adil kıyaslanır.",
            )
        m_col, m_unit, m_fmt = _metric_spec(metric_label)

        if m_col == "lost_mwh":
            n_no_wind = int(
                (
                    (df_view["lost_mwh"] <= 0.0)
                    & df_view["loss_source"].fillna("").astype(str).str.contains("Rüzgar Verisi Yok", case=False)
                ).sum()
            )
            if n_no_wind > 0:
                st.info(
                    f"ℹ️ **Veri Kapsama Notu:** Filtrelenen **{len(df_view)}** kaydın **{n_no_wind}** tanesinde "
                    f"ilgili tarih için henüz rüzgar verisi bulunmadığından kayıp `0 MWh` görünmektedir."
                )

        row1_c1, row1_c2 = st.columns(2)

        # GRAFİK 1: Çoklu santralde Santral Bazlı, tek santralde otomatik Türbin Bazlı (Bad-Actor) Stacked Bar
        with row1_c1:
            unique_plants_view = df_view["plant_id"].dropna().unique().tolist()
            if len(unique_plants_view) == 1:
                only_plant = unique_plants_view[0]
                piv_turb = _agg_stacked(df_view, "turbine", m_col).sort_values("_total", ascending=False)
                _usd_turb = _ptf_sum_by("turbine") if _ptf_major_ok else {}
                _usd_arr_t = [float(_usd_turb.get(str(_ix), 0.0)) for _ix in piv_turb.index.tolist()]
                _has_usd_t = _ptf_major_ok and any(_v > 0 for _v in _usd_arr_t)
                fig_p = go.Figure()
                fig_p.add_trace(go.Bar(
                    x=piv_turb.index.tolist(),
                    y=piv_turb["Tam Duruş"].tolist(),
                    name="Tam Duruş",
                    marker_color="#dc2626",
                    customdata=_usd_arr_t if _has_usd_t else None,
                    hovertemplate=f"<b>%{{x}}</b> ({only_plant})<br>Tam Duruş: <b>%{{y:{m_fmt}}} {m_unit}</b>" + ("<br>PTF Kaybı: <b>$%{customdata:,.0f}</b>" if _has_usd_t else "") + "<extra></extra>",
                ))
                if float(piv_turb["Güç Kısıtı (Derate)"].sum()) > 0:
                    fig_p.add_trace(go.Bar(
                        x=piv_turb.index.tolist(),
                        y=piv_turb["Güç Kısıtı (Derate)"].tolist(),
                        name="Güç Kısıtı (Derate)",
                        marker_color="#f59e0b",
                        customdata=_usd_arr_t if _has_usd_t else None,
                        hovertemplate=f"<b>%{{x}}</b> ({only_plant})<br>Güç Kısıtı: <b>%{{y:{m_fmt}}} {m_unit}</b>" + ("<br>PTF Kaybı: <b>$%{customdata:,.0f}</b>" if _has_usd_t else "") + "<extra></extra>",
                    ))
                fig_p.update_layout(
                    title=dict(text=f"<b>🌀 Türbin Bazlı Dağılım — {only_plant} ({m_unit})</b>", font=dict(size=14, color="#0f172a")),
                    barmode="stack",
                    height=300,
                    margin=dict(l=10, r=15, t=42, b=45),
                    xaxis=dict(title="Türbin (En Yüksekten Düşüğe)", tickangle=-45, tickfont=dict(size=10)),
                    yaxis=dict(title=m_unit, gridcolor="#e2e8f0"),
                    legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1, font=dict(size=11)),
                    plot_bgcolor="#ffffff",
                    paper_bgcolor="#ffffff",
                )
            else:
                piv_plant = _agg_stacked(df_view, "plant_id", m_col).sort_values("_total", ascending=True)
                _usd_pl = _ptf_sum_by("plant_id") if _ptf_major_ok else {}
                _usd_arr_p = [float(_usd_pl.get(str(_ix), 0.0)) for _ix in piv_plant.index.tolist()]
                _has_usd_p = _ptf_major_ok and any(_v > 0 for _v in _usd_arr_p)
                fig_p = go.Figure()
                fig_p.add_trace(go.Bar(
                    y=piv_plant.index.tolist(),
                    x=piv_plant["Tam Duruş"].tolist(),
                    name="Tam Duruş",
                    orientation="h",
                    marker_color="#dc2626",
                    customdata=_usd_arr_p if _has_usd_p else None,
                    hovertemplate=f"<b>%{{y}}</b><br>Tam Duruş: <b>%{{x:{m_fmt}}} {m_unit}</b>" + ("<br>PTF Kaybı: <b>$%{customdata:,.0f}</b>" if _has_usd_p else "") + "<extra></extra>",
                ))
                if float(piv_plant["Güç Kısıtı (Derate)"].sum()) > 0:
                    fig_p.add_trace(go.Bar(
                        y=piv_plant.index.tolist(),
                        x=piv_plant["Güç Kısıtı (Derate)"].tolist(),
                        name="Güç Kısıtı (Derate)",
                        orientation="h",
                        marker_color="#f59e0b",
                        customdata=_usd_arr_p if _has_usd_p else None,
                        hovertemplate=f"<b>%{{y}}</b><br>Güç Kısıtı: <b>%{{x:{m_fmt}}} {m_unit}</b>" + ("<br>PTF Kaybı: <b>$%{customdata:,.0f}</b>" if _has_usd_p else "") + "<extra></extra>",
                    ))
                fig_p.update_layout(
                    title=dict(text=f"<b>🏭 Santral Bazlı Dağılım ({m_unit})</b>", font=dict(size=14, color="#0f172a")),
                    barmode="stack",
                    height=300,
                    margin=dict(l=10, r=20, t=42, b=30),
                    xaxis=dict(title=m_unit, gridcolor="#e2e8f0"),
                    yaxis=dict(automargin=True),
                    legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1, font=dict(size=11)),
                    plot_bgcolor="#ffffff",
                    paper_bgcolor="#ffffff",
                )
            st.plotly_chart(fig_p, width="stretch", key="md_chart_by_plant")

        # GRAFİK 2: Komponent Bazlı Pareto Dağılımı (Stacked: Tam Duruş vs. Güç Kısıtı)
        with row1_c2:
            piv_comp = _agg_stacked(df_view, "component_group", m_col).sort_values("_total", ascending=True)
            tot_comp = float(piv_comp["_total"].sum())
            has_comp_derate = float(piv_comp["Güç Kısıtı (Derate)"].sum()) > 0
            _usd_cp = _ptf_sum_by("component_group") if _ptf_major_ok else {}
            _usd_arr_c = [float(_usd_cp.get(str(_ix), 0.0)) for _ix in piv_comp.index.tolist()]
            _has_usd_c = _ptf_major_ok and any(_v > 0 for _v in _usd_arr_c)
            pct_labels = [
                f" {val:{m_fmt}} {m_unit} (%{(val / tot_comp * 100.0):.1f})" if tot_comp > 0 else f" {val:{m_fmt}}"
                for val in piv_comp["_total"].values
            ]
            fig_c = go.Figure()
            fig_c.add_trace(go.Bar(
                y=piv_comp.index.tolist(),
                x=piv_comp["Tam Duruş"].tolist(),
                name="Tam Duruş",
                orientation="h",
                marker_color="#0F2D59",
                text=None if has_comp_derate else pct_labels,
                textposition="outside",
                textfont=dict(size=10.5, color="#334155"),
                customdata=_usd_arr_c if _has_usd_c else None,
                hovertemplate=f"<b>%{{y}}</b><br>Tam Duruş: <b>%{{x:{m_fmt}}} {m_unit}</b>" + ("<br>PTF Kaybı: <b>$%{customdata:,.0f}</b>" if _has_usd_c else "") + "<extra></extra>",
            ))
            if has_comp_derate:
                fig_c.add_trace(go.Bar(
                    y=piv_comp.index.tolist(),
                    x=piv_comp["Güç Kısıtı (Derate)"].tolist(),
                    name="Güç Kısıtı (Derate)",
                    orientation="h",
                    marker_color="#f59e0b",
                    text=pct_labels,
                    textposition="outside",
                    textfont=dict(size=10.5, color="#334155"),
                    customdata=_usd_arr_c if _has_usd_c else None,
                    hovertemplate=f"<b>%{{y}}</b><br>Güç Kısıtı: <b>%{{x:{m_fmt}}} {m_unit}</b>" + ("<br>PTF Kaybı: <b>$%{customdata:,.0f}</b>" if _has_usd_c else "") + "<extra></extra>",
                ))
            max_x_c = float(piv_comp["_total"].max()) if not piv_comp.empty else 1.0
            fig_c.update_layout(
                title=dict(text=f"<b>🔧 Komponent Bazlı Dağılım ({m_unit})</b>", font=dict(size=14, color="#0f172a")),
                barmode="stack",
                height=300,
                margin=dict(l=10, r=25, t=42, b=30),
                xaxis=dict(title=m_unit, range=[0, max_x_c * 1.36 if max_x_c > 0 else 1.0], gridcolor="#e2e8f0"),
                yaxis=dict(automargin=True),
                legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1, font=dict(size=11)),
                showlegend=has_comp_derate,
                plot_bgcolor="#ffffff",
                paper_bgcolor="#ffffff",
            )
            st.plotly_chart(fig_c, width="stretch", key="md_chart_by_comp")

        row2_c1, row2_c2 = st.columns(2)

        # GRAFİK 3: Türbin Modeli Bazlı Hasar + Türbin Başına Oran
        with row2_c1:
            s_mdl_raw = _agg_series(df_view, "turbine_model", m_col)
            mdl_rows = []
            for m_name, raw_v in s_mdl_raw.items():
                fn = int(model_fleet_counts.get(m_name, 0))
                per_wtg = (float(raw_v) / fn) if fn > 0 else float(raw_v)
                mdl_rows.append((m_name, float(raw_v), fn, per_wtg))
            if normalize_by_wtg:
                mdl_rows.sort(key=lambda x: x[3])
                x_vals_m = [x[3] for x in mdl_rows]
                x_unit_m = f"{m_unit}/WTG"
                lbl_mdl = [f"{x[3]:.2f} {m_unit}/WTG (top: {x[1]:{m_fmt}})" for x in mdl_rows]
                title_m = f"<b>🌀 Türbin Modeli — Türbin Başına ({m_unit}/WTG)</b>"
            else:
                mdl_rows.sort(key=lambda x: x[1])
                x_vals_m = [x[1] for x in mdl_rows]
                x_unit_m = m_unit
                lbl_mdl = [
                    f"{x[1]:{m_fmt}} ({x[3]:.2f}/WTG)" if x[2] > 0 else f"{x[1]:{m_fmt}}"
                    for x in mdl_rows
                ]
                title_m = f"<b>🌀 Türbin Modeli Bazlı Dağılım ({m_unit})</b>"

            fig_m = go.Figure(go.Bar(
                y=[x[0] for x in mdl_rows],
                x=x_vals_m,
                orientation="h",
                marker_color="#007BC0",
                text=lbl_mdl,
                textposition="outside",
                textfont=dict(size=10.5, color="#334155"),
                customdata=[(x[1], x[2], x[3]) for x in mdl_rows],
                hovertemplate=(
                    f"<b>%{{y}}</b><br>"
                    f"Toplam: <b>%{{customdata[0]:{m_fmt}}} {m_unit}</b><br>"
                    f"Filodaki Türbin: <b>%{{customdata[1]}} adet</b><br>"
                    f"Türbin Başına: <b>%{{customdata[2]:.2f}} {m_unit}/WTG</b><extra></extra>"
                ),
            ))
            try:
                if _ptf_major_ok and _df_major_ptf is not None:
                    _usd_md = _df_major_ptf.groupby("turbine_model")["PTF_Loss_USD"].sum().to_dict()
                    _usd_mdl = [float(_usd_md.get(str(_x0), 0.0)) for _x0 in [x[0] for x in mdl_rows]]
                    if any(_v > 0 for _v in _usd_mdl):
                        fig_m.update_traces(
                            customdata=[[x[1], x[2], x[3], _u] for x, _u in zip(mdl_rows, _usd_mdl)],
                            hovertemplate=(
                                f"<b>%{{y}}</b><br>"
                                f"Toplam: <b>%{{customdata[0]:{m_fmt}}} {m_unit}</b><br>"
                                f"Filodaki Türbin: <b>%{{customdata[1]}} adet</b><br>"
                                f"Türbin Başına: <b>%{{customdata[2]:.2f}} {m_unit}/WTG</b><br>PTF Kaybı: <b>$%{{customdata[3]:,.0f}}</b><extra></extra>"
                            ),
                        )
            except Exception:
                pass
            max_x_m = max(x_vals_m) if x_vals_m else 1.0
            fig_m.update_layout(
                title=dict(text=title_m, font=dict(size=14, color="#0f172a")),
                height=300,
                margin=dict(l=10, r=25, t=42, b=30),
                xaxis=dict(title=x_unit_m, range=[0, max_x_m * 1.38 if max_x_m > 0 else 1.0], gridcolor="#e2e8f0"),
                yaxis=dict(automargin=True),
                showlegend=False,
                plot_bgcolor="#ffffff",
                paper_bgcolor="#ffffff",
            )
            st.plotly_chart(fig_m, width="stretch", key="md_chart_by_model")

        # GRAFİK 4: Yıllık Trend (Stacked Bar)
        with row2_c2:
            df_yr = df_view[df_view["year"] > 0]
            if df_yr.empty:
                st.caption("Yıllık trend için tarih verisi bulunamadı.")
            else:
                piv_yr = _agg_stacked(df_yr, "year", m_col).sort_index(ascending=True)
                yr_labels = [str(int(y)) for y in piv_yr.index]
                _usd_yr = _ptf_sum_by("year") if _ptf_major_ok else {}
                # year index int olabilir; hem int hem str eşleşmesini dene
                def _yr_usd(_yl):
                    try:
                        return float(_usd_yr.get(int(_yl), _usd_yr.get(str(_yl), 0.0)))
                    except Exception:
                        return 0.0
                _usd_arr_y = [_yr_usd(_yl) for _yl in yr_labels]
                _has_usd_y = _ptf_major_ok and any(_v > 0 for _v in _usd_arr_y)
                fig_y = go.Figure()
                fig_y.add_trace(go.Bar(
                    x=yr_labels,
                    y=piv_yr["Tam Duruş"].tolist(),
                    name="Tam Duruş",
                    marker_color="#dc2626",
                    customdata=_usd_arr_y if _has_usd_y else None,
                    hovertemplate=f"<b>%{{x}}</b><br>Tam Duruş: <b>%{{y:{m_fmt}}} {m_unit}</b>" + ("<br>PTF Kaybı: <b>$%{customdata:,.0f}</b>" if _has_usd_y else "") + "<extra></extra>",
                ))
                if float(piv_yr["Güç Kısıtı (Derate)"].sum()) > 0:
                    fig_y.add_trace(go.Bar(
                        x=yr_labels,
                        y=piv_yr["Güç Kısıtı (Derate)"].tolist(),
                        name="Güç Kısıtı (Derate)",
                        marker_color="#f59e0b",
                        customdata=_usd_arr_y if _has_usd_y else None,
                        hovertemplate=f"<b>%{{x}}</b><br>Güç Kısıtı: <b>%{{y:{m_fmt}}} {m_unit}</b>" + ("<br>PTF Kaybı: <b>$%{customdata:,.0f}</b>" if _has_usd_y else "") + "<extra></extra>",
                    ))
                fig_y.update_layout(
                    title=dict(text=f"<b>📈 Yıllık Majör Hasar Trendi ({m_unit})</b>", font=dict(size=14, color="#0f172a")),
                    barmode="stack",
                    height=300,
                    margin=dict(l=10, r=15, t=42, b=30),
                    xaxis=dict(title="Yıl", type="category"),
                    yaxis=dict(title=m_unit, gridcolor="#e2e8f0"),
                    legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1, font=dict(size=11)),
                    plot_bgcolor="#ffffff",
                    paper_bgcolor="#ffffff",
                )
                st.plotly_chart(fig_y, width="stretch", key="md_chart_by_year")

        # ---------- 3. SATIR: DONUT (PASTA) GRAFİKLER (MARKA & EKİPMAN) ----------
        row3_c1, row3_c2 = st.columns(2)
        _DONUT_PALETTE = [
            "#0F2D59", "#007BC0", "#F47B20", "#dc2626", "#10b981",
            "#7c3aed", "#0d9488", "#eab308", "#64748b", "#ec4899",
        ]

        # GRAFİK 5: Türbin Markasına (OEM) Göre Majör Hasarlar (Donut)
        with row3_c1:
            donut_lbls_oem, donut_vals_oem, _cd_oem = build_oem_donut_payload(
                df_view, m_col, oem_fleet_counts, normalize_by_wtg
            )
            _oem_hovertexts = build_oem_donut_hovertexts(donut_lbls_oem, _cd_oem, m_fmt, m_unit)
            oem_center_txt = (
                f"<b>{sum(donut_vals_oem):.2f}</b><br><span style='font-size:10px;color:#64748b;'>{m_unit}/WTG</span>"
                if normalize_by_wtg
                else f"<b>{sum(donut_vals_oem):{m_fmt}}</b><br><span style='font-size:10px;color:#64748b;'>{m_unit}</span>"
            )
            oem_title = (
                f"<b>🏷️ Marka (OEM) — Türbin Başına ({m_unit}/WTG)</b>"
                if normalize_by_wtg
                else f"<b>🏷️ Türbin Markasına (OEM) Göre Hasar Payı ({m_unit})</b>"
            )
            fig_oem = go.Figure(go.Pie(
                labels=donut_lbls_oem,
                values=donut_vals_oem,
                hole=0.52,
                marker=dict(colors=_DONUT_PALETTE[: len(donut_lbls_oem)]),
                textinfo="label+percent",
                textposition="outside",
                textfont=dict(size=11),
                hovertext=_oem_hovertexts,
                hovertemplate="%{hovertext}<br>Pasta Payı: <b>%{percent}</b><extra></extra>",
            ))
            fig_oem.update_layout(
                title=dict(text=oem_title, font=dict(size=14, color="#0f172a")),
                annotations=[dict(text=oem_center_txt, x=0.5, y=0.5, showarrow=False, font=dict(size=13, color="#0f172a"))],
                height=320,
                margin=dict(l=15, r=15, t=46, b=20),
                legend=dict(orientation="h", yanchor="top", y=-0.05, xanchor="center", x=0.5, font=dict(size=11)),
                paper_bgcolor="#ffffff",
            )
            st.plotly_chart(fig_oem, width="stretch", key="md_chart_donut_oem")

        # GRAFİK 6: Ekipmana (Komponente) Göre Arıza Dağılımı (Donut)
        with row3_c2:
            s_comp_pie = _agg_series(df_view, "component_group", m_col).sort_values(ascending=False)
            comp_lbls = s_comp_pie.index.tolist()
            comp_vals = [float(v) for v in s_comp_pie.values]
            comp_center_txt = f"<b>{sum(comp_vals):{m_fmt}}</b><br><span style='font-size:10px;color:#64748b;'>{m_unit}</span>"

            fig_cpie = go.Figure(go.Pie(
                labels=comp_lbls,
                values=comp_vals,
                hole=0.52,
                marker=dict(colors=_DONUT_PALETTE[: len(comp_lbls)]),
                textinfo="percent",
                textposition="inside",
                insidetextorientation="horizontal",
                textfont=dict(size=11, color="#ffffff"),
                hovertemplate=(
                    f"<b>%{{label}}</b><br>"
                    f"{metric_label}: <b>%{{value:{m_fmt}}} {m_unit}</b><br>"
                    f"Pay: <b>%{{percent}}</b><extra></extra>"
                ),
            ))
            fig_cpie.update_layout(
                title=dict(text=f"<b>🔧 Ekipmana Göre Arıza Dağılımı ({m_unit})</b>", font=dict(size=14, color="#0f172a")),
                annotations=[dict(text=comp_center_txt, x=0.5, y=0.5, showarrow=False, font=dict(size=13, color="#0f172a"))],
                height=320,
                margin=dict(l=15, r=15, t=46, b=20),
                legend=dict(orientation="v", yanchor="middle", y=0.5, xanchor="left", x=1.02, font=dict(size=10.5)),
                paper_bgcolor="#ffffff",
            )
            st.plotly_chart(fig_cpie, width="stretch", key="md_chart_donut_comp")

    return df_view
