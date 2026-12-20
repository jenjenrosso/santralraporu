"""
Anomali Tespit ve Hesaplama Servisi (Anomaly Detection Service)
Borusan EnBW Enerji — Rüzgar Santrali İşletme Platformu

UI katmanından bağımsız, yüksek performanslı ve test edilebilir türbin anomali hesaplama motoru.
"""

import logging
from datetime import datetime, timedelta
import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)

def _evaluate_consolidated_anomalies_impl(
    df_scada: pd.DataFrame,
    time_col: str,
    wind_col: str,
    power_col: str,
    active_plant: str,
    all_turbines: list,
    start_date=None,
    end_date=None,
    use_curtailment_filter: bool = True,
    deleted_points: set = None,
    pc_mapping: dict = None,
    pc_curves: dict = None,
    plant_meta: dict = None,
    pc_threshold_pct: float = 10.0,
    use_air_density: bool = False,
    yaw_threshold_deg: float = 5.0,
    pitch_threshold_deg: float = 2.5,
    avail_threshold_pct: float = 95.0,
    existing_timestamps: dict = None,
    yaw_power_loss_threshold_pct: float = 3.0,
) -> list:
    """
    Tüm 4 anomali kategorisini (Power Curve, Yaw, Blade Pitch, Utility Availability)
    ve kayıtlı manuel anomalileri tek bir konsolide listede analiz eder ve toplar.
    """
    if df_scada is None or df_scada.empty:
        return []

    # Tarih aralığı filtreleme
    if start_date and end_date:
        df_sub = df_scada[(df_scada[time_col].dt.date >= start_date) & (df_scada[time_col].dt.date <= end_date)]
    else:
        df_sub = df_scada

    # Yalnızca anomali analizi için gereken sütunları al (RAM tasarrufu)
    needed_cols = [c for c in [time_col, wind_col, power_col, 'Turbine'] if c in df_sub.columns]
    for c in df_sub.columns:
        cl = c.lower()
        if any(k in cl for k in ['ambient temp', 'dış ortam', 'sicaklik', 'temperature']) and not any(ex in cl for ex in ['phase', 'bearing', 'gear', 'gen']):
            if c not in needed_cols:
                needed_cols.append(c)
        elif any(k in cl for k in ['direction', 'yön', 'yon', 'nacelle', 'gövde']):
            if c not in needed_cols:
                needed_cols.append(c)
        elif any(k in cl for k in ['pitch angle', 'kanat acisi', 'pitch_angle', 'blade pitch']):
            if c not in needed_cols:
                needed_cols.append(c)
        elif any(k in cl for k in ['curtail', 'kısıntı', 'kisinti', 'derate', 'limit', 'stop', 'alarm']):
            if c not in needed_cols:
                needed_cols.append(c)

    df_f = df_sub[needed_cols].copy()

    # Kısıntı filtreleme
    if use_curtailment_filter:
        try:
            from data_processor import filter_curtailment_scada
            df_f = filter_curtailment_scada(df_f, time_col=time_col, plant_name=active_plant)
        except Exception as ex_filt:
            logger.warning("Curtailment filtresi uygulanamadı: %s", ex_filt)

    # Kullanıcı tarafından silinen noktalar
    if deleted_points:
        df_f = df_f[~df_f.index.isin(deleted_points)]

    consolidated = []
    ts_cache = existing_timestamps if existing_timestamps is not None else {}

    def _get_ts(cat, turb):
        k = f"{active_plant}_{turb}_{cat}"
        if k not in ts_cache:
            ts_cache[k] = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        return ts_cache[k]

    # 1. Power Curve Anomalileri
    try:
        from data_processor import calculate_power_curve_anomalies_cached
        temp_col = next((c for c in df_f.columns if any(k in c.lower() for k in ['ambient temp', 'dış ortam', 'sicaklik', 'temperature']) and not any(ex in c.lower() for ex in ['phase', 'bearing', 'gear', 'gen'])), None)

        df_pc_res = calculate_power_curve_anomalies_cached(
            df_filtered=df_f,
            wind_col=wind_col,
            power_col=power_col,
            wind_speed_range=(3.0, 25.0),
            pc_mapping=pc_mapping or {},
            pc_curves=pc_curves or {},
            plant_meta=plant_meta or {},
            use_density=use_air_density,
            temp_col=temp_col,
            threshold_pct=pc_threshold_pct
        )
        if not df_pc_res.empty:
            for _, r in df_pc_res[df_pc_res['Is_Anomaly']].iterrows():
                t = r['Turbine']
                l_val = float(r.get('Underperf_Loss_MWh', 0.0) or 0.0)
                d_val = float(r.get('Deviation_Pct', 0.0) or 0.0)
                sev = "🔴 Kritik" if d_val >= 15.0 or l_val >= 100 else ("🟠 Yüksek" if d_val >= 8.0 else "🟡 Orta")
                consolidated.append({
                    "id": f"PC_{t}",
                    "detection_timestamp": _get_ts("Power Curve", t),
                    "detection_type": "Otomatik Tespit",
                    "detection_method": "🤖 Otomatik (SCADA)",
                    "turbine": t,
                    "category": "Power Curve",
                    "severity": sev,
                    "impact_mwh": l_val,
                    "deviation_desc": f"%{d_val:.1f} Sapma",
                    "diagnosis": r.get('Diagnosis', 'Güç Eğrisi Altı Sapma'),
                    "action": r.get('Action_Note', 'Anemometre ve güç eğrisi kontrolü')
                })
    except Exception as ex_pc:
        logger.warning("Güç eğrisi anomali tespiti uyarısı: %s", ex_pc)

    # 2. Yaw Misalignment Anomalileri
    try:
        abs_dir_candidates = [col for col in df_f.columns if any(k in col.lower() for k in ['direction', 'yön', 'yon', 'nacelle', 'gövde'])]
        if abs_dir_candidates:
            from data_processor import calculate_fleet_spatial_yaw_misalignment
            yaw_cols = [c for c in [time_col, 'Turbine', abs_dir_candidates[0], wind_col, power_col] if c in df_f.columns]
            df_y_res, _ = calculate_fleet_spatial_yaw_misalignment(
                df_scada=df_f[yaw_cols],
                plant_meta=plant_meta or {},
                wind_col=wind_col,
                power_col=power_col,
                abs_dir_col=abs_dir_candidates[0],
                time_col=time_col
            )
            if not df_y_res.empty:
                for _, r in df_y_res.iterrows():
                    if str(r.get('Signal_Flag', 'ok') or 'ok').strip().lower() != 'ok':
                        continue
                    b_val = abs(float(r.get('Abs_Yaw_Bias', 0.0) or 0.0))
                    l_val = float(r.get('Lost_MWh', 0.0) or 0.0)
                    loss_pct = float(r.get('Power_Loss_Pct', 0.0) or 0.0)
                    if b_val >= yaw_threshold_deg or loss_pct >= yaw_power_loss_threshold_pct:
                        t = r['Turbine']
                        sev = "🔴 Kritik" if b_val >= 8.0 or l_val >= 50 else ("🟠 Yüksek" if b_val >= 5.0 else "🟡 Orta")
                        consolidated.append({
                            "id": f"YAW_{t}",
                            "detection_timestamp": _get_ts("Yaw Misalignment", t),
                            "detection_type": "Otomatik Tespit",
                            "detection_method": "🤖 Otomatik (SCADA)",
                            "turbine": t,
                            "category": "Yaw Misalignment",
                            "severity": sev,
                            "impact_mwh": l_val,
                            "deviation_desc": f"{b_val:+.1f}° Yaw Hatası",
                            "diagnosis": r.get('Status', 'Rüzgar Takip Sapması'),
                            "action": f"Önerilen PLC Ofseti: {float(r.get('Rec_PLC_Offset', 0.0) or 0.0):+.1f}°"
                        })
    except Exception as ex_y:
        logger.warning("Yaw misalignment anomali tespiti uyarısı: %s", ex_y)

    # 3. Blade Pitch Dinamikleri Anomalileri
    try:
        pitch_col_candidates = [c for c in df_f.columns if any(k in c.lower() for k in ['pitch angle', 'kanat acisi', 'pitch_angle', 'blade pitch'])]
        if pitch_col_candidates:
            pitch_c = pitch_col_candidates[0]
            turb_counts = df_f.groupby('Turbine')[pitch_c].count().to_dict()
            df_low_all = df_f[(df_f[wind_col] >= 4.0) & (df_f[wind_col] <= 9.0)]
            if not df_low_all.empty:
                low_grouped = df_low_all.groupby('Turbine')
                low_medians = low_grouped[pitch_c].median().to_dict()
                low_energies = (low_grouped[power_col].apply(lambda s: float(s.clip(lower=0).sum() * (10.0 / 60.0) / 1000.0))).to_dict() if power_col in df_low_all.columns else {}
                for t in all_turbines:
                    if turb_counts.get(t, 0) >= 50 and t in low_medians:
                        m_pitch = float(low_medians[t])
                        if m_pitch >= pitch_threshold_deg:
                            sev = "🔴 Kritik" if m_pitch >= 4.0 else "🟠 Yüksek"
                            total_low_energy = float(low_energies.get(t, 0.0))
                            pitch_loss_mwh = round(total_low_energy * min(0.35, max(0.01, m_pitch * 0.018)), 1)
                            consolidated.append({
                                "id": f"PITCH_{t}",
                                "detection_timestamp": _get_ts("Blade Pitch", t),
                                "detection_type": "Otomatik Tespit",
                                "detection_method": "🤖 Otomatik (SCADA)",
                                "turbine": t,
                                "category": "Blade Pitch",
                                "severity": sev,
                                "impact_mwh": pitch_loss_mwh if pitch_loss_mwh > 0 else 0.0,
                                "deviation_desc": f"{m_pitch:.1f}° Taban Açısı",
                                "diagnosis": "Erken Kanat Kapanması / Pitch 0 Hatası",
                                "action": "Pitch zero-point açı kalibrasyonu yapılmalıdır."
                            })
    except Exception as ex_p:
        logger.warning("Blade Pitch anomali hesaplama uyarısı: %s", ex_p)

    # 4. Utility Availability Anomalileri (SSOT: kpi_engine hibrit availability + Down_Loss)
    # Uydurma yasaktır: günlük özet yoksa/okunamazsa bu blok sessizce atlanır.
    # Eski `power > 0` oranı ve sabit kW çarpanı ile sentetik kayıp üretilmez.
    try:
        from services.kpi_engine import compute_turbine_kpis
        from loaders.event_processor import get_or_load_daily_summary
        df_daily = get_or_load_daily_summary(active_plant)
        t_kpi = pd.DataFrame()
        if df_daily is not None and not df_daily.empty and "Date" in df_daily.columns:
            _dd = pd.to_datetime(df_daily["Date"], errors="coerce")
            _amask = pd.Series(True, index=df_daily.index)
            if start_date is not None:
                _amask &= _dd >= pd.to_datetime(start_date)
            if end_date is not None:
                _amask &= _dd < (pd.to_datetime(end_date) + pd.Timedelta(days=1))
            df_sub = df_daily[_amask]
            if not df_sub.empty:
                t_kpi = compute_turbine_kpis(
                    active_plant,
                    df_sub,
                    use_density=bool(use_air_density),
                    df_scada=df_f,
                    pc_mapping=pc_mapping or {},
                    pc_curves=pc_curves or {},
                    strip_boundary_tails=False,
                )
        if t_kpi is None or t_kpi.empty:
            t_kpi = pd.DataFrame()
        _tset_av = set(all_turbines or [])
        _av_rows = t_kpi.to_dict("records") if not t_kpi.empty else []

        for kr in _av_rows:
            t = str(kr.get("Turbine", "") or "").strip()
            if not t or (_tset_av and t not in _tset_av):
                continue
            ua_pct = float(kr.get("Availability_Pct", 100.0) or 100.0)
            if ua_pct < avail_threshold_pct:
                down_h = float(kr.get("Downtime_Hours", 0.0) or 0.0)
                lost_mwh = round(float(kr.get("Down_Loss_MWh", 0.0) or 0.0), 1)
                sev = "🔴 Kritik" if ua_pct < 85.0 else "🟠 Yüksek"
                consolidated.append({
                    "id": f"AVAIL_{t}",
                    "detection_timestamp": _get_ts("Utility Availability", t),
                    "detection_type": "Otomatik Tespit",
                    "detection_method": "🤖 Otomatik (SCADA)",
                    "turbine": t,
                    "category": "Utility Availability",
                    "severity": sev,
                    "impact_mwh": lost_mwh,
                    "deviation_desc": f"%{ua_pct:.1f} UA ({down_h:,.1f} sa duruş)",
                    "diagnosis": "Düşük Emreamadelik ve Yüksek Duruş",
                    "action": "Duruş kök nedenleri ve servis logları incelenmelidir."
                })
    except Exception as ex_av:
        logger.warning("Utility Availability anomali hesaplama uyarısı: %s", ex_av)

    # 5. Kayıtlı Manuel Anomaliler
    try:
        from utils.anomaly_manager import load_manual_anomalies
        manual_list = load_manual_anomalies(active_plant)
        for m in manual_list:
            consolidated.append({
                "id": m.get('id'),
                "detection_timestamp": m.get('detection_timestamp', ''),
                "detection_type": "Manuel Tespit",
                "detection_method": m.get('detection_method', '👤 Manuel (Mühendis İncelemesi)'),
                "turbine": m.get('turbine'),
                "category": m.get('category', 'Manuel Tespit'),
                "severity": m.get('severity', 'Yüksek'),
                "impact_mwh": float(m.get('impact_mwh', 0.0) or 0.0),
                "deviation_desc": m.get('deviation_desc') or "Manuel Giriş",
                "diagnosis": m.get('diagnosis', ''),
                "action": m.get('action', ''),
                "is_manual": True
            })
    except Exception as ex_m:
        logger.warning("Manuel anomali yükleme uyarısı: %s", ex_m)

    # 6. Dinamik Aksiyon Durumu (Açık, İncelemede, Kapatıldı / Çözüldü)
    try:
        from utils.action_tracker import load_actions
        acts = load_actions()
        for item in consolidated:
            t_c = str(item.get('turbine', '')).strip().lower()
            item_cat = str(item.get('category', '')).strip().lower()
            item_id = str(item.get('id', '')).strip().lower()
            item_dev = str(item.get('deviation_desc', '')).strip().lower()

            candidates = []
            for a in acts:
                if a.get('plant') != active_plant:
                    continue
                a_turbs = [str(t).strip().lower() for t in a.get('turbines', [])]
                if t_c in a_turbs or 'tüm türbinler' in a_turbs or 'all' in a_turbs:
                    candidates.append(a)

            best_act = None
            if candidates:
                scored = []
                for a in candidates:
                    sc = 0
                    a_type = str(a.get('anomaly_type', '')).strip().lower()
                    a_subj = str(a.get('subject', '')).strip().lower()
                    a_dev = str(a.get('deviation_desc', '')).strip().lower()
                    a_notes = str(a.get('notes', '')).strip().lower()

                    if item_id and item_id in (a_notes + a_dev + a_subj):
                        sc += 50
                    if item_dev and item_dev in (a_dev + a_notes):
                        sc += 30

                    if 'yaw' in item_cat and 'yaw' in a_type:
                        sc += 25
                    elif 'pitch' in item_cat and 'pitch' in a_type:
                        sc += 25
                    elif ('avail' in item_cat or 'duruş' in item_cat) and ('avail' in a_type or 'duruş' in a_type or 'emre' in a_type):
                        sc += 25
                    elif 'power' in item_cat and 'power' in a_type:
                        sc += 25
                    elif any(k in item_cat for k in ['warning', 'arıza', 'event', 'manuel']) and any(k in a_type for k in ['warning', 'arıza', 'event', 'manuel']):
                        sc += 25

                    cat_words = [w for w in item_cat.replace('/', ' ').replace('_', ' ').split() if len(w) > 3]
                    for cw in cat_words:
                        if cw in a_type or cw in a_subj or cw in a_notes:
                            sc += 10

                    sc += 1
                    scored.append((sc, a))

                scored.sort(key=lambda x: (x[0], x[1].get('created_at', '')), reverse=True)
                best_act = scored[0][1]

            if best_act:
                act_stat_raw = str(best_act.get('status', 'Açık')).strip()
                item['action_id'] = best_act.get('id')
                item['action_record'] = best_act
                company = best_act.get('target_company', '')
                comp_str = f" ({company})" if company else ""

                if any(k in act_stat_raw.lower() for k in ['kapatıldı', 'çözüldü', 'tamamlandı', 'closed']):
                    c_date = best_act.get('closure_date', '')
                    c_short = c_date.split()[0] if c_date else ''
                    c_info = f" ({c_short})" if c_short else ""
                    item['action_status'] = f"🟣 Kapatıldı / Çözüldü: {best_act['id']}{c_info}"
                    item['action_state'] = "closed"
                elif any(k in act_stat_raw.lower() for k in ['inceleme', 'planlandı', 'parça']):
                    item['action_status'] = f"🟡 İncelemede: {best_act['id']}{comp_str}"
                    item['action_state'] = "in_progress"
                else:
                    item['action_status'] = f"🟢 Açık: {best_act['id']}{comp_str}"
                    item['action_state'] = "open"
            else:
                item['action_id'] = None
                item['action_record'] = None
                item['action_status'] = "⚪ Bildirilmedi"
                item['action_state'] = "none"
    except Exception as ex_act_match:
        logger.warning("Aksiyon eşleştirme sırasında hata: %s", ex_act_match)
        for item in consolidated:
            item['action_id'] = None
            item['action_record'] = None
            item['action_status'] = "⚪ Bildirilmedi"
            item['action_state'] = "none"

    try:
        del df_f
        if 'df_sub' in locals():
            del df_sub
        import gc
        gc.collect()
        from utils.state_manager import release_os_memory
        release_os_memory()
    except Exception:
        pass

    # 4. Trafo Termal İzleme Kritik Anomalileri (ACT-34)
    try:
        consolidated.extend(
            evaluate_thermal_anomalies(active_plant, start_date=start_date, end_date=end_date)
        )
    except Exception as exc_th:
        logger.warning("Termal anomali entegrasyonu atlandı (%s): %s", active_plant, exc_th, exc_info=True)

    return consolidated


def _thermal_iso_date(value) -> str:
    """date/datetime/ISO metnini `YYYY-MM-DD` biçimine normalize eder."""
    if value is None:
        return ""
    try:
        if hasattr(value, "isoformat"):
            return str(value.isoformat())[:10]
    except Exception:
        pass
    return str(value).strip()[:10]


def evaluate_thermal_anomalies(active_plant: str, start_date=None, end_date=None) -> list:
    """Trafo Termal İzleme kritik/uyarı bulgularını konsolide anomali formatına dönüştürür (ACT-34).

    `get_fleet_matrix_cached(start_date, end_date)` gerçek imzasıyla çağrılır ve
    dönen `(summary_df, piv_p95)` tuple'ının özet tablosu (`summary_df`) üzerinden
    `Durum` ve `Maks Sıcaklık (°C)` eşiklerine göre anomali üretilir.
    """
    out = []
    today = datetime.now().date()
    end_iso = _thermal_iso_date(end_date) or today.isoformat()
    start_iso = _thermal_iso_date(start_date) or (today - timedelta(days=30)).isoformat()

    try:
        from services.thermal_service import get_fleet_matrix_cached
        summary_df, _ = get_fleet_matrix_cached(start_iso, end_iso)
        if (
            summary_df is None
            or getattr(summary_df, "empty", True)
            or "Santral" not in getattr(summary_df, "columns", [])
        ):
            return out

        sub_th = summary_df[summary_df["Santral"].astype(str) == str(active_plant)]
        for _, r in sub_th.iterrows():
            durum = str(r.get("Durum") or "").strip()
            durum_l = durum.lower()
            try:
                maks_c = float(pd.to_numeric(r.get("Maks Sıcaklık (°C)"), errors="coerce"))
            except (TypeError, ValueError):
                maks_c = float("nan")
            try:
                bush_c = float(pd.to_numeric(r.get("Bushing P95 Farkı (°C)"), errors="coerce"))
            except (TypeError, ValueError):
                bush_c = float("nan")

            alarm_status = any(
                k in durum_l
                for k in ("bushing", "kritik", "uyarı", "uyari", "düşük", "dusuk", "⚠", "🟠", "🔴")
            )
            normal_status = ("normal" in durum_l) and not alarm_status
            if normal_status:
                continue
            crit_temp = np.isfinite(maks_c) and maks_c >= 105.0
            warn_temp = np.isfinite(maks_c) and maks_c >= 85.0
            if not alarm_status and not crit_temp and not warn_temp:
                continue

            is_critical = ("kritik" in durum_l) or ("🔴" in durum) or crit_temp
            severity = "🔴 Kritik" if is_critical else "🟠 Yüksek"
            eq = str(r.get("Trafo") or r.get("Ekipman") or r.get("Termal Anahtar") or "Trafo Termal")
            det = []
            if durum:
                det.append(durum)
            if np.isfinite(maks_c):
                det.append(f"Maks {maks_c:.1f} °C")
            if np.isfinite(bush_c):
                det.append(f"Bushing farkı {bush_c:.1f} °C")
            desc = "Termal eşik aşımı (" + ", ".join(det) + ")" if det else "Termal eşik aşımı"
            out.append({
                "detection_timestamp": "",
                "detection_type": "Otomatik Tespit",
                "detection_method": "🤖 Otomatik (Termal)",
                "turbine": eq,
                "category": "Trafo Termal Anomali",
                "severity": severity,
                "impact_mwh": 0.0,
                "deviation_desc": desc,
                "diagnosis": desc,
                "action": "Trafo termal kamerası ve yük geçmişi incelenmelidir.",
                "action_status": "⚪ Bildirilmedi",
                "action_state": "none",
            })
    except Exception as exc:
        logger.warning(
            "Termal anomali değerlendirmesi başarısız (%s, %s..%s): %s",
            active_plant, start_iso, end_iso, exc, exc_info=True,
        )
    return out


def evaluate_consolidated_anomalies(
    df_scada: pd.DataFrame,
    time_col: str,
    wind_col: str,
    power_col: str,
    active_plant: str,
    all_turbines: list,
    start_date=None,
    end_date=None,
    use_curtailment_filter: bool = True,
    deleted_points: set = None,
    pc_mapping: dict = None,
    pc_curves: dict = None,
    plant_meta: dict = None,
    pc_threshold_pct: float = 10.0,
    use_air_density: bool = False,
    yaw_threshold_deg: float = 5.0,
    pitch_threshold_deg: float = 2.5,
    avail_threshold_pct: float = 95.0,
    existing_timestamps: dict = None,
    yaw_power_loss_threshold_pct: float = 3.0,
) -> list:
    """Konsolide anomali değerlendirmesi (yönetici hızlandırma önbelleği destekli)."""
    if df_scada is None or df_scada.empty:
        return []
    try:
        _t = pd.to_datetime(df_scada[time_col], errors='coerce')
        _sig = (active_plant, str(start_date), str(end_date), pc_threshold_pct,
                use_air_density, yaw_threshold_deg, pitch_threshold_deg,
                avail_threshold_pct, yaw_power_loss_threshold_pct, use_curtailment_filter,
                tuple(all_turbines or []), len(df_scada),
                str(_t.min()), str(_t.max()), len(deleted_points or []))
    except Exception:
        _sig = None
    if _sig is None:
        return _evaluate_consolidated_anomalies_impl(
            df_scada, time_col, wind_col, power_col, active_plant, all_turbines,
            start_date, end_date, use_curtailment_filter, deleted_points,
            pc_mapping, pc_curves, plant_meta, pc_threshold_pct, use_air_density,
            yaw_threshold_deg, pitch_threshold_deg, avail_threshold_pct,
            existing_timestamps, yaw_power_loss_threshold_pct)
    from utils.perf_cache import memo_compute
    return memo_compute(
        'anomali', _sig,
        lambda: _evaluate_consolidated_anomalies_impl(
            df_scada, time_col, wind_col, power_col, active_plant, all_turbines,
            start_date, end_date, use_curtailment_filter, deleted_points,
            pc_mapping, pc_curves, plant_meta, pc_threshold_pct, use_air_density,
            yaw_threshold_deg, pitch_threshold_deg, avail_threshold_pct,
            existing_timestamps, yaw_power_loss_threshold_pct))

