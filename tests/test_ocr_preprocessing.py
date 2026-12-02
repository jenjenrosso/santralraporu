import os
import cv2
import numpy as np
from services.doc_audit_service import preprocess_image_for_ocr
from pathlib import Path

def test_preprocess_image_for_ocr(tmp_path: Path):
    """
    OpenCV preprocess_image_for_ocr fonksiyonunun düzgün bir görüntü döndürdüğünü,
    gerekli dörtgeni yakalayıp veya yakalamadığında çökmediğini doğrulayan sentetik test.
    """
    # 1. Koyu arka plan (masa) — gercek diploma fotografindaki gibi
    img = np.ones((800, 1000, 3), dtype=np.uint8)
    img[:] = (70, 55, 40)
    
    # 2. Uzerine beyaz belge, biraz yamuk
    pts = np.array([[200, 150], [800, 200], [750, 700], [150, 650]], np.int32)
    pts = pts.reshape((-1, 1, 2))
    cv2.fillPoly(img, [pts], (255, 255, 255)) # Beyaz belge
    
    # İçine yazı benzeri çizgiler
    cv2.line(img, (250, 250), (600, 280), (0, 0, 0), 5)
    cv2.line(img, (240, 300), (600, 330), (0, 0, 0), 5)
    
    # Resmi kaydet
    test_img_path = str(tmp_path / "test_doc.jpg")
    cv2.imwrite(test_img_path, img)
    
    # Fonksiyonu çağır
    processed_arr = preprocess_image_for_ocr(test_img_path)
    
    # 1. Görüntü başarıyla döndürülmeli (None olmamalı)
    assert processed_arr is not None, "Preprocess fonksiyonu None döndürdü."
    
    # 2. Dizi numpy array olmalı
    assert isinstance(processed_arr, np.ndarray), "Preprocess sonucu numpy dizisi değil."
    
    # 3. Kırpma/Perspektif sonrası boyutları mantıklı olmalı (en azından 100x100)
    assert processed_arr.shape[0] > 100, f"Görüntü çok küçük: {processed_arr.shape}"
    assert processed_arr.shape[1] > 100, f"Görüntü çok küçük: {processed_arr.shape}"
    assert processed_arr.shape[2] == 3, "Görüntü 3 kanallı (RGB) olmalı"

    # 4. Kırpma GERÇEKTEN olmalı: cıktı orijinal boyutta (800x1000) olmamalı,
    #    belge dortgenine (~600x550) yakin olmali. Tespit calismazsa bu patlar.
    assert processed_arr.shape[:2] != (800, 1000), "Kırpma olmamis: orijinal boyut dondu."
    assert 400 < processed_arr.shape[0] < 700, f"Yukseklik beklenenden sasti: {processed_arr.shape}"
    assert 450 < processed_arr.shape[1] < 750, f"Genislik beklenenden sasti: {processed_arr.shape}"
    
def test_preprocess_image_for_ocr_no_document(tmp_path: Path):
    """
    Belge bulunamadığında orijinal resmin döndürülüp döndürülmediği testi.
    """
    # Tamamen beyaz (dörtgen içermeyen) resim
    img = np.ones((800, 800, 3), dtype=np.uint8) * 255
    test_img_path = str(tmp_path / "test_no_doc.jpg")
    cv2.imwrite(test_img_path, img)
    
    processed_arr = preprocess_image_for_ocr(test_img_path)
    
    assert processed_arr is not None
    assert processed_arr.shape == (800, 800, 3) # Orjinal boyutta dönmeli
