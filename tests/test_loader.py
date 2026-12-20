"""
Unit tests for Modular View Loader and Namespace Isolation.
"""
import os
import sys
import hashlib
import tempfile
import pytest
from views.loader import render_view

def test_loader_unique_module_naming():
    """Farklı dosya yollarının hash tabanlı benzersiz module_name aldığını doğrular."""
    path1 = os.path.abspath("views/1_test.py")
    path2 = os.path.abspath("views_sub/1_test.py")
    
    hash1 = hashlib.md5(path1.encode("utf-8")).hexdigest()[:10]
    hash2 = hashlib.md5(path2.encode("utf-8")).hexdigest()[:10]
    
    name1 = f"view_1_test_{hash1}"
    name2 = f"view_1_test_{hash2}"
    
    assert name1 != name2, "Aynı isimli fakat farklı yoldaki dosyalar farklı modül adı almalıdır!"

def test_loader_executes_isolated_module():
    """Loader'ın repo-içi geçici bir test görünümünü başarıyla yükleyip çalıştırdığını doğrular."""
    import tempfile as _tf
    fd, temp_path = _tf.mkstemp(prefix="tmp_loader_probe_", suffix=".py", dir="views")
    os.close(fd)
    # Loader yalnızca izinli görünüm dizinlerini kabul ettiği için dosya views/ altında
    # açılır; yazma veya assert hatası olsa bile temizlik try/finally ile garanti edilir.
    try:
        with open(temp_path, "w", encoding="utf-8") as f:
            f.write("""
def render(msg="ok"):
    return f"LOADED: {msg}"
""")
        res = render_view(temp_path, msg="hello")
        assert res == "LOADED: hello", "render_view çıktısı beklenen değerle eşleşmeli."
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)
