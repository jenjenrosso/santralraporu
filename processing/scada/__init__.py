"""OEM'e özgü 10 dakikalık SCADA veri okuyucu ve elleçleme modülleri."""

from .ge_windscada import (
    extract_ge_downtime_windows,
    is_ge_windscada_excel,
    parse_ge_windscada_excel,
)

__all__ = [
    "extract_ge_downtime_windows",
    "is_ge_windscada_excel",
    "parse_ge_windscada_excel",
]
