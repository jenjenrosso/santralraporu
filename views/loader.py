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

_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_ALLOWED_VIEW_DIRS = frozenset({
    "views",
    "views_analysis",
    "views_assets",
    "views_dashboard",
    "views_forecast",
    "views_isletme",
})


def _allowed_view_files() -> set:
    """route_targets.py içindeki tüm gerçek hedeflerin mutlak-normalize kümesi."""
    try:
        from navigation.route_targets import (
            TURBINE_VIEW_MAP,
            OPERATIONS_VIEW_MAP,
            FORECAST_VIEW_MAP,
            ANALYSIS_VIEW_MAP,
            ASSETS_VIEW_MAP,
        )
    except Exception:
        return set()
    out = set()
    for _m in (
        TURBINE_VIEW_MAP,
        OPERATIONS_VIEW_MAP,
        FORECAST_VIEW_MAP,
        ANALYSIS_VIEW_MAP,
        ASSETS_VIEW_MAP,
    ):
        try:
            for _v in _m.values():
                out.add(os.path.normpath(str(_v)))
        except Exception:
            continue
    return out


def _validate_view_path(relative_path) -> str:
    """P1-K12: path-traversal allowlist + exists + .py kontrolü.

    Kurallar:
    - yalnızca `.py` uzantısı kabul edilir (ValueError),
    - yol proje kökü altında olmalı, `..`/mutlak repo-dışı reddedilir (ValueError),
    - ilk dizin izinli görünüm dizinlerinden olmalı (ValueError),
    - dosya mevcut olmalı (FileNotFoundError).
    Döner: doğrulanmış mutlak gerçek yol.
    """
    if not isinstance(relative_path, (str, os.PathLike)):
        raise ValueError(f"Geçersiz görünüm yolu tipi: {type(relative_path).__name__}")
    rel_str = str(relative_path)
    if not rel_str.lower().endswith(".py"):
        raise ValueError(f"Yalnızca .py görünümleri yüklenebilir: {rel_str!r}")
    abs_path = os.path.abspath(rel_str)
    try:
        real_path = os.path.realpath(abs_path)
        root_real = os.path.realpath(_PROJECT_ROOT)
    except Exception:
        raise ValueError(f"Yol doğrulanamadı: {rel_str!r}")
    try:
        if os.path.commonpath([real_path, root_real]) != root_real:
            raise ValueError(f"Repo-dışı görünüm yolu reddedildi: {rel_str!r}")
    except ValueError:
        raise
    except Exception:
        raise ValueError(f"Yol doğrulanamadı: {rel_str!r}")
    rel_to_root = os.path.relpath(real_path, root_real)
    top = rel_to_root.split(os.sep)[0] if rel_to_root else ""
    if top not in _ALLOWED_VIEW_DIRS:
        raise ValueError(f"İzinli görünüm dizini dışında: {rel_str!r} (top={top!r})")
    if not os.path.exists(real_path):
        raise FileNotFoundError(f"Görünüm dosyası bulunamadı: {rel_str!r}")
    return real_path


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
    # P1-K12: allowlist + exists + .py kontrolü (traversal reddi).
    abs_path = _validate_view_path(relative_path)
    if len(_LOADED_MODULES) > 50:
        _LOADED_MODULES.clear()

    try:
        from utils.ram_tracker import current_rss_mb, log_page_ram
        _rss_before = current_rss_mb()
    except Exception:
        _rss_before = None

    # Güvenli namespace izolasyonu: Dosya mutlak yolunun hash'i ile benzersiz modül adı
    path_hash = hashlib.md5(abs_path.encode("utf-8")).hexdigest()[:10]
    base_name = "".join(c if c.isalnum() else "_" for c in os.path.splitext(os.path.basename(abs_path))[0])
    module_name = f"view_{base_name}_{path_hash}"

    current_mtime = os.path.getmtime(abs_path)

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
