import streamlit as st
import gc
import logging
logger = logging.getLogger(__name__)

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
PROTECTED_FRAMES = frozenset({'df_scada', 'df_event', 'df_scada_recent'})


def session_dataframes_mb() -> dict:
    """Oturumdaki çerçevelerin yakl. boyutu (MB, sığ ölçüm-hızlı)."""
    import pandas as pd
    sizes = {}
    for k, v in st.session_state.items():
        if isinstance(v, pd.DataFrame):
            try:
                sizes[k] = float(v.memory_usage(index=True, deep=False).sum()) / (1024 * 1024)
            except Exception:
                continue
    return sizes


def enforce_memory_budget_bytes(max_mb: float = None) -> dict:
    """
    Bayt bazlı bütçe: oturum çerçeveleri toplamı max_mb'ı aşarsa, taban
    çerçeveler korunarak en eski türetilmiş çerçeveler silinir.
    SERVER_MODE=true veya MAX_SESSION_RAM_MB tanımlıysa 4 GB sunucuya uygun sıkı bütçe (768 MB) uygular.
    Dönen değer: {'toplam_mb': ..., 'silinen': [...]}.
    """
    import os
    import pandas as pd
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
    for k in list(st.session_state.keys()):
        if sum(sizes.values()) <= max_mb:
            break
        if k in PROTECTED_FRAMES:
            continue
        v = st.session_state.get(k)
        if isinstance(v, pd.DataFrame):
            try:
                sizes.pop(k, None)
                del st.session_state[k]
                silinen.append(k)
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
    keys_to_delete = [k for k in st.session_state.keys() if k.startswith(prefixes)]
    for k in keys_to_delete:
        del st.session_state[k]
    release_os_memory()
