import streamlit as st
"""
Modüler Görünüm Yükleyicisi (Modular View Loader)
Bu modül, Streamlit sayfalarını izole bir ModuleType ad alanında
compile(source, path, "exec") + exec(code, namespace) ile yükler ve
'render()' fonksiyonunu çağırır (doğrudan eval/kullanıcı girdisi yoktur).
Böylece tüm hata mesajlarında gerçek dosya adı ve satır numarası görünür.
"""

import types
import os
import sys
import hashlib
import logging
logger = logging.getLogger(__name__)

_LOADED_MODULES = {}
_COMPILED_CODE_CACHE = {}


def _get_compiled_code(abs_path: str, current_mtime: float):
    cached = _COMPILED_CODE_CACHE.get(abs_path)
    if cached is not None and cached[0] == current_mtime:
        return cached[1]
    with open(abs_path, "r", encoding="utf-8") as f:
        source = f.read()
    code_obj = compile(source, abs_path, "exec")
    if len(_COMPILED_CODE_CACHE) > 64:
        _COMPILED_CODE_CACHE.clear()
    _COMPILED_CODE_CACHE[abs_path] = (current_mtime, code_obj)
    return code_obj


def render_view(relative_path, *args, **kwargs):
    if len(_LOADED_MODULES) > 50:
        _LOADED_MODULES.clear()

    try:
        from utils.ram_tracker import current_rss_mb, log_page_ram
        _rss_before = current_rss_mb()
    except Exception:
        _rss_before = None

    abs_path = os.path.abspath(relative_path)
    # Güvenli namespace izolasyonu: Dosya mutlak yolunun hash'i ile benzersiz modül adı
    path_hash = hashlib.md5(abs_path.encode("utf-8")).hexdigest()[:10]
    base_name = "".join(c if c.isalnum() else "_" for c in os.path.splitext(os.path.basename(relative_path))[0])
    module_name = f"view_{base_name}_{path_hash}"

    current_mtime = os.path.getmtime(abs_path) if os.path.exists(abs_path) else 0

    if abs_path in _LOADED_MODULES:
        cached_mtime, cached_module = _LOADED_MODULES[abs_path]
        if cached_mtime == current_mtime and hasattr(cached_module, 'render'):
            try:
                return cached_module.render(*args, **kwargs)
            finally:
                try:
                    from utils.ram_tracker import log_page_ram
                    log_page_ram(relative_path, _rss_before)
                except Exception as e:
                    logger.debug("sessiz gecildi [Exception/gec] render_view: %s", e)

    code_obj = _get_compiled_code(abs_path, current_mtime)
    module = types.ModuleType(module_name)
    module.__file__ = abs_path
    module.__package__ = ""
    sys.modules[module_name] = module
    try:
        exec(code_obj, module.__dict__)
    finally:
        try:
            from utils.ram_tracker import log_page_ram
            log_page_ram(relative_path, _rss_before)
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] render_view: %s", e)

    if hasattr(module, 'render'):
        _LOADED_MODULES[abs_path] = (current_mtime, module)
        try:
            return module.render(*args, **kwargs)
        finally:
            try:
                from utils.state_manager import enforce_memory_budget_bytes
                enforce_memory_budget_bytes()
            except Exception as e:
                logger.debug("sessiz gecildi [Exception/gec] render_view cleanup: %s", e)
    else:
        # Sayfa sonu tek bütçe kontrolü: taban çerçeveler korunur, taşan türetilmiş kopyalar temizlenir.
        try:
            from utils.state_manager import enforce_memory_budget_bytes
            enforce_memory_budget_bytes()
        except Exception as e:
            logger.debug("sessiz gecildi [Exception/gec] render_view cleanup: %s", e)
    return None
