import logging
logger = logging.getLogger(__name__)
"""
Oturum-içi hesap önbelleği (Performans/Hızlandırma).
YALNIZCA Sistem Yöneticisi + sidebar'daki 'perf_cache_toggle' açıkken çalışır.
Kapalıyken (varsayılan) compute_fn doğrudan çalışır, iz bırakmaz.
Bütçe: en fazla 512 MB ve 12 kayıt (FIFO); aşınca en eskiler atılır (4 GB sunucu koruması).
"""

PERF_CACHE_KEY = 'perf_cache_toggle'
STORE_KEY = '_perf_cache_store'
ORDER_KEY = '_perf_cache_order'
BUDGET_BYTES = 512 * 1024 * 1024
MAX_ENTRIES = 12


def _session():
    try:
        import streamlit as st
        return st.session_state
    except Exception:
        return None


def is_perf_cache_allowed():
    """Özellik yalnızca Sistem Yöneticisi'ne görünür/açıktır."""
    s = _session()
    if s is None:
        return False
    try:
        u = s.get('user', {}) or {}
        return u.get('role', '') == 'Sistem Yöneticisi'
    except Exception:
        return False


def is_perf_cache_on():
    if not is_perf_cache_allowed():
        return False
    s = _session()
    try:
        return bool(s.get(PERF_CACHE_KEY, False))
    except Exception:
        return False


def cache_status():
    """Oturumdaki önbellek doluluğu (bilgi amaçlı)."""
    s = _session()
    try:
        store = s.get(STORE_KEY, {}) if s is not None else {}
        total = 0
        for v in (store.values() if isinstance(store, dict) else []):
            total += _size_of(v)
        return {'entries': len(store) if isinstance(store, dict) else 0,
                'bytes': total,
                'budget_bytes': BUDGET_BYTES}
    except Exception:
        return {'entries': 0, 'bytes': 0, 'budget_bytes': BUDGET_BYTES}


def _size_of(obj):
    try:
        import pandas as pd
        if isinstance(obj, pd.DataFrame):
            return int(obj.memory_usage(deep=True).sum())
        if isinstance(obj, dict):
            return sum(_size_of(v) for v in obj.values()) + 1024
        if isinstance(obj, (list, tuple, set)):
            total = 512
            for v in obj:
                total += _size_of(v)
                if total > 512 * 1024 * 1024:
                    break
            return total
    except Exception as e:
        logger.debug("sessiz gecildi [Exception/gec] _size_of: %s", e)
    return 65536


def memo_compute(namespace, sig, compute_fn):
    """
    Toggle AÇIKSA: aynı imzada sonuç saklanır, tekrarı anında döner.
    Toggle KAPALIYSA (varsayılan): compute_fn() doğrudan çalışır.
    """
    if not is_perf_cache_on():
        return compute_fn()
    s = _session()
    try:
        store = s.get(STORE_KEY)
        order = s.get(ORDER_KEY)
        if not isinstance(store, dict) or not isinstance(order, list):
            store, order = {}, []
        key = "%s::%s" % (namespace, sig)
        if key in store:
            try:
                order.remove(key)
            except ValueError:
                pass
            order.append(key)
            s[STORE_KEY], s[ORDER_KEY] = store, order
            return store[key]
        val = compute_fn()
        store[key] = val
        order.append(key)
        while len(order) > MAX_ENTRIES:
            store.pop(order.pop(0), None)
        total = 0
        for v in store.values():
            total += _size_of(v)
            if total > BUDGET_BYTES:
                break
        while total > BUDGET_BYTES and order:
            store.pop(order.pop(0), None)
            total = sum(_size_of(v) for v in store.values())
        s[STORE_KEY], s[ORDER_KEY] = store, order
        return val
    except Exception:
        return compute_fn()
