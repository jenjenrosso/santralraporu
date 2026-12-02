"""
Domain Exception Hierarchy
Borusan EnBW Enerji — Rüzgar Santrali İzleme ve Analiz Platformu
"""

class WindFarmException(Exception):
    """Platform genel temel istisna sınıfı."""
    pass

class ScadaDataError(WindFarmException):
    """SCADA verisi okuma, format veya zaman serisi bütünlük hatası."""
    pass

class SchemaResolutionError(WindFarmException):
    """SCADA veya Event kolon şeması çözümlenemediğinde fırlatılır."""
    pass

class CalculationError(WindFarmException):
    """Fizik veya matematiksel hesaplama sırasında oluşan aykırılık."""
    pass

class StorageError(WindFarmException):
    """Dosya I/O, SQLite veya Parquet yazma hatası."""
    pass

class AuthenticationError(WindFarmException):
    """Kimlik doğrulama veya yetkilendirme hatası."""
    pass
