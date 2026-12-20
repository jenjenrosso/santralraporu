"""
LTTB (Largest Triangle Three Buckets) Downsampling Algorithm
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu

Büyük zaman serisi veya saçılım (scatter) verilerini, en uç değerleri, pikleri
ve eğri geometrisini kaybetmeden görselleştirme için optimize eder.
Saf Python / NumPy uygulaması — Sıfır UI kütüphanesi bağımlılığı.
"""

from typing import Tuple, Union
import numpy as np


def _lttb_indices(
    x_arr: np.ndarray,
    y_arr: np.ndarray,
    threshold: int = 3000,
) -> np.ndarray:
    """LTTB çekirdeği: seçilen noktaların indekslerini döndürür.

    Seçim mantığı lttb_downsample ile birebir aynıdır (aynı kova
    sınırları, aynı üçgen-alan kuralı); yalnızca değer yerine indeks
    biriktirir. Seçilen indeksler dinamik `selected` listesinde toplanır;
    boş kalan kova atlanır ve önceden sıfırla doldurulmuş bir yuva
    yüzünden 0 indeksi tekrar edilmez.
    """
    x_arr = np.asarray(x_arr, dtype=float)
    y_arr = np.asarray(y_arr, dtype=float)

    valid_mask = np.isfinite(x_arr) & np.isfinite(y_arr)
    if np.all(valid_mask):
        filt_idx = np.arange(len(x_arr))
    else:
        filt_idx = np.where(valid_mask)[0]
        x_arr = x_arr[valid_mask]
        y_arr = y_arr[valid_mask]

    n_points = len(x_arr)
    if n_points <= threshold or threshold < 3:
        return filt_idx

    # Seçilen indeksler dinamik listede biriktirilir; boş kova atlandığında
    # listenin uzunluğu kısaldığı için 0 indeksi tekrar etmez.
    selected = [0]  # İlk nokta doğrudan korunur

    # Kova (Bucket) boyutunu belirle
    bucket_size = (n_points - 2) / (threshold - 2)

    a_idx = 0  # Bir önceki kovada seçilen noktanın indeksi

    for i in range(threshold - 2):
        # 1. Mevcut kova sınırları
        curr_start = int(np.floor((i) * bucket_size)) + 1
        curr_end = int(np.floor((i + 1) * bucket_size)) + 1
        curr_end = min(curr_end, n_points - 1)

        b_slice_x = x_arr[curr_start:curr_end]
        b_slice_y = y_arr[curr_start:curr_end]
        if len(b_slice_x) == 0:
            # Boş kova: seçim yapılmaz, önceki A noktası korunur; 0 eklenmez.
            continue

        # 2. Bir sonraki kovanın ortalama noktası (C noktası)
        next_start = int(np.floor((i + 1) * bucket_size)) + 1
        next_end = int(np.floor((i + 2) * bucket_size)) + 1
        next_end = min(next_end, n_points)

        if next_start < next_end:
            avg_x = np.mean(x_arr[next_start:next_end])
            avg_y = np.mean(y_arr[next_start:next_end])
        else:
            avg_x = x_arr[-1]
            avg_y = y_arr[-1]

        # 3. Mevcut kovada üçgen alanını maksimize eden B noktasını bul
        # Üçgen alanı: 0.5 * |(A_x - C_x)(B_y - A_y) - (A_x - B_x)(C_y - A_y)|
        a_x = x_arr[a_idx]
        a_y = y_arr[a_idx]

        areas = 0.5 * np.abs(
            (a_x - avg_x) * (b_slice_y - a_y) - (a_x - b_slice_x) * (avg_y - a_y)
        )

        max_idx_within_slice = np.argmax(areas)
        best_point_idx = curr_start + max_idx_within_slice

        selected.append(int(best_point_idx))
        a_idx = best_point_idx

    # Son nokta doğrudan korunur (son kova onu içermez; tekrar oluşmaz).
    if selected[-1] != n_points - 1:
        selected.append(n_points - 1)

    return filt_idx[np.asarray(selected, dtype=np.int64)]


def downsample_lttb(df, x_col: str, y_col: str, threshold: int = 3000):
    """DataFrame sarmalayıcı: LTTB ile satır alt-örnekler, orijinal indeksi korur.

    Boş/kayıp kolon durumunda girdiyi aynen döndürür (görsel katman
    fail-open). Not: sonlu-olmayan (NaN/Inf) noktalar seçim dışı kalır.
    """
    if df is None or getattr(df, "empty", True):
        return df
    try:
        columns = list(df.columns)
    except Exception:
        return df
    if x_col not in columns or y_col not in columns:
        return df
    try:
        import pandas as pd

        x = pd.to_numeric(df[x_col], errors="coerce").to_numpy(dtype=float)
        y = pd.to_numeric(df[y_col], errors="coerce").to_numpy(dtype=float)
        idx = _lttb_indices(x, y, threshold)
        return df.iloc[np.asarray(idx)]
    except Exception:
        return df


def lttb_downsample(
    x: Union[np.ndarray, list],
    y: Union[np.ndarray, list],
    threshold: int = 3000
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Largest Triangle Three Buckets (LTTB) downsampling algoritması.

    Args:
        x: 1D sıralı veya monotonic dizi (örn. Rüzgar Hızı veya Zaman Damgası).
        y: 1D değer dizisi (örn. Aktif Güç kW).
        threshold: Çıktıdaki maksimum hedef nokta sayısı (>= 3).

    Returns:
        (x_downsampled, y_downsampled) NumPy dizileri.
    """
    x_arr = np.asarray(x, dtype=float)
    y_arr = np.asarray(y, dtype=float)

    n_points = len(x_arr)
    if n_points <= threshold or threshold < 3:
        return x_arr, y_arr

    # NaN / Inf temizliği
    valid_mask = np.isfinite(x_arr) & np.isfinite(y_arr)
    if not np.all(valid_mask):
        x_arr = x_arr[valid_mask]
        y_arr = y_arr[valid_mask]
        n_points = len(x_arr)
        if n_points <= threshold:
            return x_arr, y_arr

    idx = _lttb_indices(x_arr, y_arr, threshold)
    return x_arr[idx], y_arr[idx]
