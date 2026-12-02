"""
Universal Cache Infrastructure Module
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

import functools
import sys
from typing import Callable
import logging
logger = logging.getLogger(__name__)

def safe_cache_data(**kwargs) -> Callable:
    """
    Streamlit çalışma zamanında @st.cache_data kullanır;
    Headless / pytest / CLI ortamlarında ise uyarı vermeden doğrudan çalışır.
    """
    def decorator(func: Callable) -> Callable:
        # Streamlit modülü yüklü ve runtime mevcut mu?
        if 'streamlit' in sys.modules:
            try:
                import streamlit as st
                from streamlit.runtime import exists as runtime_exists
                if runtime_exists():
                    return st.cache_data(**kwargs)(func)
            except Exception as e:
                logger.debug("sessiz gecildi [Exception/gec] decorator: %s", e)
        
        # Headless / pytest ortamında passthrough
        @functools.wraps(func)
        def wrapper(*args, **func_kwargs):
            return func(*args, **func_kwargs)
            
        # Streamlit cache API uyumluluğu için .clear() metodu ekle
        wrapper.clear = lambda: None
        return wrapper
        
    return decorator


def safe_cache_resource(**kwargs) -> Callable:
    """
    Streamlit çalışma zamanında @st.cache_resource kullanır;
    Headless / pytest / FastAPI ortamlarında ise passthrough çalışır.
    """
    def decorator(func: Callable) -> Callable:
        if 'streamlit' in sys.modules:
            try:
                import streamlit as st
                from streamlit.runtime import exists as runtime_exists
                if runtime_exists():
                    return st.cache_resource(**kwargs)(func)
            except Exception as e:
                logger.debug("sessiz gecildi [Exception/gec] resource decorator: %s", e)

        @functools.wraps(func)
        def wrapper(*args, **func_kwargs):
            return func(*args, **func_kwargs)

        wrapper.clear = lambda: None
        return wrapper

    return decorator
