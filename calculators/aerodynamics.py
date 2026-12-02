from infrastructure.cache import safe_cache_data
import numpy as np
import pandas as pd

@safe_cache_data(show_spinner=False, ttl=1800, max_entries=15)
def calculate_iec_turbulence_metrics(df, wind_col, std_col, dir_col=None, turbine_col='Turbine', min_ws=3.0, max_ws=25.0):
    """
    IEC 61400-1 ed. 3/4 standardına göre Türbülans Şiddeti (TI) metriklerini ve
    Normal Türbülans Modeli (NTM) eğrilerini hesaplar.
    TI = (sigma_v / v_bar) * 100
    NTM Class A (16%), Class B (14%), Class C (12%)
    """
    if df is None or df.empty or wind_col not in df.columns or std_col not in df.columns:
        return {}

    # Geçerli üretim/rüzgar verilerini filtrele
    mask = (
        (df[wind_col] >= min_ws) & 
        (df[wind_col] <= max_ws) & 
        (df[std_col].notna()) & 
        (df[std_col] > 0)
    )
    df_ti = df[mask].copy()
    if df_ti.empty:
        return {}

    df_ti['TI'] = (df_ti[std_col] / df_ti[wind_col]) * 100.0

    # 1 m/s hız binleri oluştur (3-4, 4-5, ..., 24-25)
    bins = np.arange(min_ws, max_ws + 1, 1.0)
    bin_centers = bins[:-1] + 0.5
    df_ti['Wind_Bin'] = pd.cut(df_ti[wind_col], bins=bins, labels=bin_centers)

    # Bin bazlı istatistikler (Ortalama TI ve 90. persentil)
    bin_stats = df_ti.groupby('Wind_Bin', observed=False)['TI'].agg(
        mean='mean',
        std='std',
        p90=lambda x: np.percentile(x.dropna(), 90) if len(x.dropna()) >= 5 else np.nan,
        count='count'
    ).reset_index()
    bin_stats['Wind_Bin'] = bin_stats['Wind_Bin'].astype(float)

    # IEC 61400-1 NTM Referans Eğrileri
    # TI_char = I_ref * (0.75 + 5.6 / v) * 100
    v_arr = np.linspace(min_ws, max_ws, 100)
    ntm_curves = {
        'v': v_arr,
        'Class_A': 0.16 * (0.75 + 5.6 / v_arr) * 100.0,
        'Class_B': 0.14 * (0.75 + 5.6 / v_arr) * 100.0,
        'Class_C': 0.12 * (0.75 + 5.6 / v_arr) * 100.0
    }

    # Türbin bazlı özet matrisi (IEC 61400-1 NTM Eğri Uyumluluğu)
    turb_matrix = []
    if turbine_col in df_ti.columns:
        for t_name, t_group in df_ti.groupby(turbine_col):
            t_ti = t_group['TI']
            t_mean = float(t_ti.mean()) if not t_ti.empty else np.nan
            t_p90 = float(np.percentile(t_ti.dropna(), 90)) if len(t_ti.dropna()) >= 10 else np.nan
            
            # 15 m/s civarındaki TI (I15)
            near_15 = t_group[(t_group[wind_col] >= 14.0) & (t_group[wind_col] <= 16.0)]['TI']
            i15_val = float(near_15.mean()) if not near_15.empty else np.nan

            # Bin bazlı NTM kıyaslaması (4 m/s - 16 m/s arası kritik aralık)
            t_bins = t_group.groupby(
                pd.cut(t_group[wind_col], bins=np.arange(3.0, 20.0, 1.0)),
                observed=False
            )['TI'].agg(
                p90=lambda x: np.percentile(x.dropna(), 90) if len(x.dropna()) >= 5 else np.nan,
                count='count'
            ).reset_index()

            valid_bins = t_bins[t_bins['count'] >= 5].copy()
            if len(valid_bins) >= 3:
                # Her geçerli bin için gerçek bin merkez hızını (interval.mid) al
                cut_col = valid_bins.columns[0]
                v_eval = np.array([iv.mid if hasattr(iv, 'mid') else (iv.left + iv.right) / 2.0 for iv in valid_bins[cut_col]], dtype=float)
                # NTM sınırları
                lim_c = 0.12 * (0.75 + 5.6 / v_eval) * 100.0
                lim_b = 0.14 * (0.75 + 5.6 / v_eval) * 100.0
                lim_a = 0.16 * (0.75 + 5.6 / v_eval) * 100.0
                p90_vals = valid_bins['p90'].values

                if np.all(p90_vals <= lim_c):
                    ntm_category = "Gözlemsel NTM Sınıf C (Düşük)"
                elif np.all(p90_vals <= lim_b):
                    ntm_category = "Gözlemsel NTM Sınıf B (Orta)"
                elif np.all(p90_vals <= lim_a):
                    ntm_category = "Gözlemsel NTM Sınıf A (Yüksek)"
                else:
                    ntm_category = "Gözlemsel NTM Sınıf S (Aşırı / Wake Etkisi)"
            else:
                ntm_category = "Yetersiz Veri (Gözlem Sürüyor)"

            turb_matrix.append({
                'Turbine': t_name,
                'Ortalama TI (%)': t_mean,
                'Karakteristik TI90 (%)': t_p90,
                'I15 (15 m/s TI)': i15_val,
                'Gözlemsel NTM Uygunluğu': ntm_category,
                'IEC 61400-1 Sınıfı': ntm_category,  # Geriye dönük uyumluluk
                'Ölçüm Sayısı': len(t_group)
            })

    df_turb_matrix = pd.DataFrame(turb_matrix)
    if not df_turb_matrix.empty:
        df_turb_matrix = df_turb_matrix.sort_values(by='Karakteristik TI90 (%)', ascending=False)


    # Yönsel (Sektörel) Türbülans (Wake tespiti için 16 sektör)
    sector_ti = None
    if dir_col and dir_col in df_ti.columns:
        dir_labels = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
        norm_dir = (df_ti[dir_col] + 11.25) % 360.0
        df_ti['Sector_Idx'] = (norm_dir // 22.5).astype(int)
        
        sector_agg = df_ti.groupby('Sector_Idx')['TI'].agg(
            mean='mean',
            p90=lambda x: np.percentile(x.dropna(), 90) if len(x.dropna()) >= 5 else np.nan,
            count='count'
        ).reset_index()
        
        sector_agg['Sector'] = sector_agg['Sector_Idx'].apply(lambda idx: dir_labels[idx] if idx < len(dir_labels) else "N")
        sector_agg['Angle'] = sector_agg['Sector_Idx'] * 22.5
        sector_ti = sector_agg.sort_values('Angle')

    return {
        'df_ti': df_ti,
        'bin_stats': bin_stats,
        'ntm_curves': ntm_curves,
        'df_turb_matrix': df_turb_matrix,
        'sector_ti': sector_ti,
        'overall_mean_ti': df_ti['TI'].mean(),
        'overall_p90_ti': np.percentile(df_ti['TI'].dropna(), 90) if len(df_ti['TI'].dropna()) >= 10 else np.nan
    }



def circular_mean_deg(angles):
    """
    Dairesel (0-360°) açıların doğru ortalaması. Doğrusal .mean() 355° ile 5°'yi
    180° bulur; bu fonksiyon 0° bulur. Boş/geçersiz girdide NaN döner.
    """
    try:
        a = pd.to_numeric(pd.Series(np.asarray(angles, dtype=float).ravel()), errors='coerce').dropna().values
    except Exception:
        return float('nan')
    if a.size == 0:
        return float('nan')
    r = np.radians(a)
    return float((np.degrees(np.arctan2(np.sin(r).mean(), np.cos(r).mean())) + 360.0) % 360.0)


def haversine_distance_meters(lat1, lon1, lat2, lon2):
    """İki coğrafi koordinat (Enlem, Boylam) arasındaki mesafeyi metre cinsinden hesaplar."""
    R = 6371000.0  # Dünya yarıçapı (metre)
    phi1, phi2 = np.radians(lat1), np.radians(lat2)
    dphi = np.radians(lat2 - lat1)
    dlam = np.radians(lon2 - lon1)
    a = np.sin(dphi / 2.0)**2 + np.cos(phi1) * np.cos(phi2) * np.sin(dlam / 2.0)**2
    return float(2.0 * R * np.arctan2(np.sqrt(a), np.sqrt(1.0 - a)))


@safe_cache_data(show_spinner=False, ttl=1800, max_entries=10)
def calculate_fleet_spatial_yaw_misalignment(
    df_scada=None, plant_meta=None, wind_col="Ambient WindSpeed Avg.",
    power_col="Production LatestAverage Total Active Power Avg.",
    abs_dir_col=None, time_col="PCTimeStamp",
    w_min=4.0, w_max=12.0, p_min=50.0, k_neighbors=3,
    vane_col=None,
    **kwargs
):
    """
    Santraldeki tüm türbinlerin coğrafi koordinatlarını (Enlem/Boylam) kullanarak
    her türbini k adet en yakın komşusuyla (k-NN) eşleştirir.
    Aktif üretim saatlerinde (4-12 m/s, P>50 kW) zaman-senkron açısal farkları
    hesaplar ve komşuların medyanını alarak rüzgar sapmasını (Yaw Misalignment)
    en yüksekten en düşüğe doğru sıralar.
    """
    if df_scada is None:
        df_scada = kwargs.get('_df_scada')

    if df_scada is None or df_scada.empty or not abs_dir_col or abs_dir_col not in df_scada.columns:
        return pd.DataFrame(), {}

    if wind_col not in df_scada.columns or power_col not in df_scada.columns:
        from loaders.column_resolver import resolve_scada_schema
        _sch = resolve_scada_schema(df_scada)
        if wind_col not in df_scada.columns and _sch.wind_col:
            wind_col = _sch.wind_col
        if power_col not in df_scada.columns and _sch.power_col:
            power_col = _sch.power_col

    # Mühendislik Güvenliği: Sadece gerçek sensör verileri kullanılır
    if 'Data_Source' in df_scada.columns:
        df_scada = df_scada[df_scada['Data_Source'] == 'Orijinal']
        
    coords = {}
    if plant_meta:
        from loaders.metadata_loader import resolve_turbine_meta
        _sc_turbs = df_scada['Turbine'].dropna().astype(str).unique().tolist() if 'Turbine' in df_scada.columns else list(plant_meta.keys())
        for t in _sc_turbs:
            v = resolve_turbine_meta(plant_meta, t)
            if isinstance(v, dict) and 'latitude' in v and 'longitude' in v:
                try:
                    coords[t] = (float(v['latitude']), float(v['longitude']))
                except (ValueError, TypeError):
                    pass
                    
    if len(coords) < 2:
        return pd.DataFrame(), {}
        
    # Aktif üretim filtrelemesi (rüzgar gülü kapalı çevrim çalışma bölgesi)
    mask = (
        (df_scada[wind_col] >= w_min) & 
        (df_scada[wind_col] <= w_max) & 
        (df_scada[power_col] > p_min)
    )
    df_act = df_scada[mask]
    if df_act.empty:
        return pd.DataFrame(), {}
        
    # Zaman ve türbin bazlı mutlak rüzgar yönü pivot matrisi
    piv = df_act.pivot_table(index=time_col, columns='Turbine', values=abs_dir_col)
    
    # -------------------------------------------------------------
    # 1. AŞAMA: Dairesel Filo Konsensüsü (Circular Fleet Consensus)
    # ve Zehirli/Arızalı Komşuların Karantinaya Alınması
    # -------------------------------------------------------------
    # Her 10 dakikalık anda santralin çoğunluk rüzgar eksenini bul
    rads = np.radians(piv)
    sin_sum = np.sin(rads).sum(axis=1)
    cos_sum = np.cos(rads).sum(axis=1)
    farm_consensus = (np.degrees(np.arctan2(sin_sum, cos_sum)) + 360.0) % 360.0

    fleet_consensus_biases = {}
    for t_col in piv.columns:
        diff_c = (((piv[t_col] - farm_consensus + 180.0) % 360.0) - 180.0).dropna()
        if not diff_c.empty:
            fleet_consensus_biases[t_col] = diff_c.median()

    # Santral genelinden >15° sapanlar arızalı/enkoder kayması olan türbinlerdir; referans havuzundan çıkarılır!
    quarantined_turbines = set([t_k for t_k, b_val in fleet_consensus_biases.items() if abs(b_val) > 15.0])
    healthy_pool = [t_k for t_k in piv.columns if t_k not in quarantined_turbines]

    # Eğer santralin çoğunluğu arızalı görünüyorsa (imkansız senaryo güvenliği) tüm türbinleri tut
    if len(healthy_pool) < 2:
        healthy_pool = list(piv.columns)

    # -------------------------------------------------------------
    # 2. AŞAMA: Sadece Sağlıklı Komşularla k-NN Eşleştirme
    # -------------------------------------------------------------
    neighbors_map = {}
    edges = []
    for t1, (lat1, lon1) in coords.items():
        if t1 not in piv.columns:
            continue
        dists = []
        for t2 in healthy_pool:
            if t1 == t2:
                continue
            if t2 not in coords:
                continue
            lat2, lon2 = coords[t2]
            d = haversine_distance_meters(lat1, lon1, lat2, lon2)
            dists.append((d, t2))
        dists.sort()
        # En yakın k sağlıklı komşuyu al
        selected_neighbors = dists[:k_neighbors] if dists else []
        neighbors_map[t1] = selected_neighbors
        if selected_neighbors:
            edges.append({'from': t1, 'to': selected_neighbors[0][1], 'dist_m': selected_neighbors[0][0]})
            
    records = []
    _piv_p = None
    try:
        _piv_p = df_act.pivot_table(index=time_col, columns='Turbine', values=power_col, aggfunc='max')
    except Exception:
        _piv_p = None
    _vane_means = {}
    if vane_col and vane_col in df_act.columns:
        try:
            _vane_means = df_act.groupby('Turbine')[vane_col].mean().to_dict()
        except Exception:
            _vane_means = {}
    for t, n_list in neighbors_map.items():
        if t not in piv.columns or not n_list:
            continue
        biases = []
        n_detail_strs = []
        _wdiffs = []
        _ww = []
        if _piv_p is not None and t in _piv_p.columns:
            try:
                _tw = pd.to_numeric(_piv_p[t], errors='coerce').fillna(0.0).clip(lower=0.0)
            except Exception:
                _tw = None
        else:
            _tw = None

        for d, n in n_list:
            if n in piv.columns:
                diff = ((piv[t] - piv[n] + 180.0) % 360.0) - 180.0
                med = diff.dropna().median()
                if pd.notnull(med):
                    biases.append(med)
                    n_detail_strs.append(f"{n} ({d:.0f}m: {med:+.1f}°)")
                    if _tw is not None:
                        _al = diff.dropna()
                        _ww.append(_tw.reindex(_al.index).fillna(0.0).values)
                        _wdiffs.append(np.radians(_al.values))

        if not biases:
            continue

        cluster_bias = float(np.median(biases))
        abs_bias = abs(cluster_bias)
        spread = float(max(biases) - min(biases)) if len(biases) > 1 else 0.0
        # Güç ağırlıklı havuzlanmış bias (çok ürettiği saat baskın)
        w_bias = None
        if _wdiffs and _ww:
            try:
                _sa = np.concatenate(_wdiffs)
                _wa = np.concatenate(_ww)
                if float(_wa.sum()) > 0:
                    w_bias = float(np.degrees(np.arctan2(float((_wa * np.sin(_sa)).sum()),
                                                         float((_wa * np.cos(_sa)).sum()))))
            except Exception:
                w_bias = None
        vane_mean = None
        try:
            _vm = _vane_means.get(t)
            vane_mean = float(_vm) if _vm is not None and not pd.isna(_vm) else None
        except Exception:
            vane_mean = None
        # Sinyal kalitesi: komşular anlaşamıyorsa önce sinyal, sonra arıza konuşulur.
        # Gösterge kayması: bias büyük ama gül sıfırsa fizik değil ölçü sorunu.
        if spread > 10.0:
            signal_flag = 'sinyal-kalite'
        elif abs_bias >= 5.0 and vane_mean is not None and abs(vane_mean) < 1.0:
            signal_flag = 'gosterge-kaymasi'
        else:
            signal_flag = 'ok'
        
        # Fiziksel ve Aerodinamik Sınırlandırma:
        # Bir rüzgar türbini gerçekte 15°'den fazla yaw sapmasıyla çalışamaz (aşırı titreşim/durma).
        # > 15° farklar fiziksel aerodinamik kayıp değil, SCADA Enkoder / Gerçek Kuzey kalibrasyon ofsetidir.
        
        # 3 YENI EKLENEN MANTIGIN HESAPLARA BAGLANMASI:
        # Hangi bias degerini kullanacagiz? (Guc agirlikli varsa onu, yoksa duz medyani)
        kullanilacak_bias = abs(w_bias) if w_bias is not None else abs_bias
        
        t_sub = df_scada[df_scada['Turbine'] == t]
        t_prod_kwh = float(t_sub[power_col].sum() * (10.0 / 60.0))
        t_prod_mwh = round(t_prod_kwh / 1000.0, 1)

        if kullanilacak_bias > 15.0 or signal_flag == 'gosterge-kaymasi':
            power_loss_pct = None
            lost_mwh = None
            status = '🟣 SCADA/Kuzey Ofseti (Kayıp Yok)'
            status_order = 4
        elif signal_flag == 'sinyal-kalite':
            power_loss_pct = None
            lost_mwh = None
            status = '⚪ Çelişkili Veri (Gürültü)'
            status_order = 5
        else:
            eff_rad = np.radians(kullanilacak_bias)
            power_loss_pct = round(float((1.0 - (np.cos(eff_rad)**2)) * 100.0), 2) if kullanilacak_bias > 0 else 0.0
            
            denom = 1.0 - (power_loss_pct / 100.0)
            lost_mwh = round(float((t_prod_mwh / denom) * (power_loss_pct / 100.0)), 1) if denom > 0 and power_loss_pct > 0 else 0.0
            
            if kullanilacak_bias >= 5.0:
                status = '🔴 Kritik Aerodinamik Sapma'
                status_order = 3
            elif kullanilacak_bias >= 2.0:
                status = '🟡 Dikkat (Hafif Sapma)'
                status_order = 2
            else:
                status = '🟢 İdeal Hizalama'
                status_order = 1

        records.append({
            'Turbine': t,
            'Latitude': coords[t][0],
            'Longitude': coords[t][1],
            'Nearest_Turbine': n_list[0][1],
            'Nearest_Dist_m': round(n_list[0][0], 1),
            'Neighbors_Detail': ' | '.join(n_detail_strs),
            'Spatial_Yaw_Bias': round(cluster_bias, 2),
            'Abs_Yaw_Bias': round(abs_bias, 2),
            'Power_Loss_Pct': power_loss_pct,
            'Total_Prod_MWh': t_prod_mwh,
            'Lost_MWh': lost_mwh,
            'Rec_PLC_Offset': round(-1.0 * cluster_bias, 2),
            'Neighbor_Spread': round(spread, 2),
            'W_Bias': (round(w_bias, 2) if w_bias is not None else None),
            'Vane_Mean': (round(vane_mean, 2) if vane_mean is not None else None),
            'Signal_Flag': signal_flag,
            'Status': status,
            'Status_Order': status_order
        })
        
    if not records:
        return pd.DataFrame(), {'coords': coords, 'edges': edges}

    df_res = pd.DataFrame(records).sort_values('Abs_Yaw_Bias', ascending=False)
    df_res['Rank'] = range(1, len(df_res) + 1)
        
    return df_res, {'coords': coords, 'edges': edges}


