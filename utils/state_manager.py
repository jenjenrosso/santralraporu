import streamlit as st
import gc
import logging
logger = logging.getLogger(__name__)

# Çıkış / yeni giriş temizliğinde korunacak güvenli UI-altyapı anahtarları.
SESSION_PRESERVE_KEYS = frozenset({
    "show_overlay",
    "logged_in",
    "upload_widget_version",
})


def clear_user_session_state(preserve_keys=None, session_state=None) -> list:
    """Kullanıcı/saha/rapor/Excel/önbellek oturum anahtarlarını temizler.

    `rs_generated_files`, `*_xlsx_payload`, `*_excel_bytes`, `_perf_snapshot_cache`,
    `_wind_prep_cache`, `df_scada`, `df_event`, `selected_plant` vb. dâhil tüm
    anahtarlar silinir; yalnızca `SESSION_PRESERVE_KEYS` beyaz listesi (ve isteğe
    bağlı ek `preserve_keys`) korunur.
    """
    _ss = session_state if session_state is not None else st.session_state
    preserve = set(SESSION_PRESERVE_KEYS)
    if preserve_keys:
        preserve.update(str(k) for k in preserve_keys)
    removed = []
    try:
        keys = list(_ss.keys())
    except Exception as exc_sess:
        logger.debug("Oturum anahtarları listelenemedi: %s", exc_sess)
        return removed
    for k in keys:
        if k in preserve:
            continue
        try:
            del _ss[k]
            removed.append(k)
        except Exception as exc_del:
            logger.debug("Oturum anahtarı silinemedi (%s): %s", k, exc_del)
    try:
        gc.collect()
    except Exception as exc_gc:
        logger.debug("Oturum temizliği gc uyarısı: %s", exc_gc)
    return removed

def register_state(namespace: str, key: str, value):
    """
    Registers a variable in session_state bound to a specific namespace (e.g. page or plant).
    The actual key in session_state will be formatted as '{namespace}:{key}'.
    """
    namespaced_key = f"{namespace}:{key}"
    st.session_state[namespaced_key] = value

def get_state(namespace: str, key: str, default=None):
    """
    Retrieves a variable from session_state bound to a specific namespace.
    """
    namespaced_key = f"{namespace}:{key}"
    return st.session_state.get(namespaced_key, default)

def clear_namespace(namespace: str):
    """
    Clears all variables from session_state that belong to the given namespace.
    Should be called when leaving a page or switching plants.
    """
    keys_to_delete = [k for k in st.session_state.keys() if k.startswith(f"{namespace}:")]
    for k in keys_to_delete:
        del st.session_state[k]
    
    if keys_to_delete:
        # Force garbage collection if we deleted things
        gc.collect()

def enforce_memory_budget(max_dataframes=5):
    """
    Prevents Out-Of-Memory by ensuring we don't have too many large dataframes sitting in session_state.
    """
    import pandas as pd

    df_keys = []
    for k, v in st.session_state.items():
        if isinstance(v, pd.DataFrame):
            df_keys.append(k)

    # If we exceed the budget, delete the oldest/first dataframes
    # (Note: this is a simple heuristic, assuming dictionary insertion order tracks age somewhat)
    if len(df_keys) > max_dataframes:
        keys_to_remove = df_keys[:-max_dataframes]
        for k in keys_to_remove:
            del st.session_state[k]
        gc.collect()


# Taban çerçeveler bütçe dışı tutulur (silinirse her sayfada pahalı yeniden
# yükleme olur); türetilmiş/kopya çerçeveler önce atılır.
PROTECTED_FRAMES = frozenset({'df_scada', 'df_event'})


def _estimate_session_value_mb(value, _seen=None, _depth=0) -> float:
    """Bir oturum değerinin (sarmalanmış DataFrame, bytes/str, demet/sözlük) yakl. MB boyutu.

    `_perf_snapshot_cache` / `_wind_prep_cache` gibi demet/sözlük içine sarılmış
    çerçeveler ile `*_xlsx_payload` / `*_excel_bytes` bayt yükleri de ölçülür.
    Sığ (deep=False) ve döngü korumalıdır; hızlıdır.
    """
    import pandas as pd

    if value is None or _depth > 6:
        return 0.0
    if _seen is None:
        _seen = set()
    try:
        if isinstance(value, (pd.DataFrame, pd.Series)):
            oid = id(value)
            if oid in _seen:
                return 0.0
            _seen.add(oid)
            try:
                if isinstance(value, pd.DataFrame):
                    return float(value.memory_usage(index=True, deep=False).sum()) / (1024 * 1024)
                return float(value.memory_usage(index=True, deep=False)) / (1024 * 1024)
            except Exception:
                return 0.0
        if isinstance(value, (bytes, bytearray, memoryview)):
            return float(len(value)) / (1024 * 1024)
        if isinstance(value, str):
            return float(len(value)) / (1024 * 1024)
        if isinstance(value, dict):
            oid = id(value)
            if oid in _seen:
                return 0.0
            _seen.add(oid)
            return sum(_estimate_session_value_mb(v, _seen, _depth + 1) for v in value.values())
        if isinstance(value, (list, tuple, set, frozenset)):
            oid = id(value)
            if oid in _seen:
                return 0.0
            _seen.add(oid)
            return sum(_estimate_session_value_mb(v, _seen, _depth + 1) for v in value)
        if hasattr(value, "__dict__"):
            oid = id(value)
            if oid in _seen:
                return 0.0
            _seen.add(oid)
            return _estimate_session_value_mb(vars(value), _seen, _depth + 1)
    except Exception:
        return 0.0
    return 0.0


def session_dataframes_mb() -> dict:
    """Oturumdaki çerçeve, sarmalanmış çerçeve ve büyük bayt yüklerinin yakl. boyutu (MB)."""
    sizes = {}
    for k, v in st.session_state.items():
        try:
            mb = _estimate_session_value_mb(v)
        except Exception:
            continue
        if mb > 0.0:
            sizes[k] = mb
    return sizes


def dataframe_content_hash(df, columns=None) -> str:
    """İndirme önbellek imzaları için satır sayısı/kolonlardan bağımsız içerik özeti (MD5).

    Küçük/orta çerçevelerde tüm değerleri kapsar; kolon seçimi kopya üretmeden
    kolon kolon hash'lenir. Boş/None için 'empty' döner.
    """
    import hashlib
    import pandas as pd

    if df is None or getattr(df, "empty", True):
        return "empty"
    try:
        cols = list(columns) if columns is not None else list(df.columns)
        h = hashlib.md5()
        h.update(str(len(df)).encode("utf-8"))
        h.update(str(tuple(str(c) for c in cols)).encode("utf-8"))
        for c in cols:
            if c not in df.columns:
                continue
            vals = pd.util.hash_pandas_object(df[c], index=False).values
            h.update(vals.tobytes())
        return h.hexdigest()
    except Exception:
        try:
            return hashlib.md5(repr(df).encode("utf-8", errors="replace")).hexdigest()
        except Exception:
            return ""


def enforce_memory_budget_bytes(max_mb: float = None) -> dict:
    """
    Bayt bazlı bütçe: oturumdaki çerçeveler + demet/sözlük içindeki çerçeveler +
    büyük bayt yükleri (`*_xlsx_payload`, `*_excel_bytes`) toplamı max_mb'ı aşarsa,
    taban çerçeveler (`df_scada`, `df_event`) korunarak en eski türetilmiş değerler silinir.
    SERVER_MODE=true veya MAX_SESSION_RAM_MB tanımlıysa 4 GB sunucuya uygun sıkı bütçe (768 MB) uygular.
    Dönen değer: {'toplam_mb': ..., 'silinen': [...]}.
    """
    import os
    if max_mb is None:
        env_mb = os.environ.get("MAX_SESSION_RAM_MB", "").strip()
        if env_mb:
            try:
                max_mb = float(env_mb)
            except ValueError:
                max_mb = 0.0
        if not max_mb or max_mb <= 0:
            is_srv = os.environ.get("SERVER_MODE", "false").strip().lower() in ("1", "true", "yes")
            max_mb = 768.0 if is_srv else 2560.0
    sizes = session_dataframes_mb()
    total = sum(sizes.values())
    if total <= max_mb:
        return {'toplam_mb': round(total, 1), 'silinen': []}
    silinen = []
    remaining = total
    for k in list(st.session_state.keys()):
        if remaining <= max_mb:
            break
        if k in PROTECTED_FRAMES:
            continue
        mb_k = sizes.get(k, 0.0)
        if mb_k <= 0.0:
            continue
        try:
            del st.session_state[k]
            silinen.append(k)
            remaining -= mb_k
        except Exception:
            continue
    gc.collect()
    try:
        release_os_memory()
    except Exception:
        pass
    if silinen:
        logger.debug(f"Bellek bütçesi aşıldı ({total:.0f} MB) — atılan: {silinen}")
    return {'toplam_mb': round(sum(session_dataframes_mb().values()), 1), 'silinen': silinen}

def release_os_memory():
    """
    Python'ın gc.collect() yaptıktan sonra dahi işletim sistemine (Windows)
    geri iade etmediği boşta kalan bellek havuzunu Windows Kernel API aracılığıyla
    fiziksel RAM'den tahliye eder (Trim Working Set).
    """
    gc.collect()
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        handle = k32.GetCurrentProcess()
        k32.SetProcessWorkingSetSize.argtypes = [wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t]
        k32.SetProcessWorkingSetSize.restype = wintypes.BOOL
        size_t_max = (1 << (ctypes.sizeof(ctypes.c_size_t) * 8)) - 1
        k32.SetProcessWorkingSetSize(handle, size_t_max, size_t_max)
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] release_os_memory: %s", e)

def clear_all_caches():
    """
    Aggressively clears all known cache prefixes to completely reset memory.
    """
    prefixes = ('_cache_', 'scada_cache_', 'filtered_', 'selected_turbine', 'plant_ctx:', 'page_ctx:')
    explicit_keys = {
        '_perf_snapshot_cache',
        '_wind_prep_cache',
        '_editor_export_payload',
        '_talimat_xl_cache',
        '_lkp_xlsx_payload',
        '_action_perf_xlsx_payload',
        '_hourly_ea_xlsx_payload',
        '_hourly_err_xlsx_payload',
    }
    keys_to_delete = [
        k
        for k in st.session_state.keys()
        if str(k).startswith(prefixes)
        or k in explicit_keys
        or str(k).endswith('_xlsx_payload')
        or str(k).endswith('_excel_bytes')
    ]
    for k in keys_to_delete:
        del st.session_state[k]
    release_os_memory()
